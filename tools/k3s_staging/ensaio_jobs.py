"""O ensaio do KAM-280 num k3s de um no, em contentor: o `CronJob` corre por si.

    python -m k3s_staging.ensaio_jobs --artefactos <volume> --relatorio <ficheiro.json> [--manter]

Nao corre no CI. Levanta o minimo para o *job* abrir a base, pelas pecas do `aplicar`
verdadeiro: o espaco, as politicas de rede, o resolvedor, o `postgres` e os passos
`bootstrap` e `alembic` do `db/preparar_staging.py`, a marca da base e os `CronJob` do
manifesto versionado. Os outros servicos nao sobem: a maquina de desenvolvimento nao tem
memoria para eles, e o *job* nao fala com nenhum. As imagens nossas sao as desta arvore,
construidas antes (`kam280-db:ensaio`, `kam280-com:ensaio`) e passadas ao no por `ctr`.

Mede, por esta ordem, e com dados ficticios (um tenant, um contacto e encomendas de ensaio):

1. **a linha vencida expira por si:** uma encomenda `pendente` ha 20 minutos, semeada antes
   de o `CronJob` existir, passa a `expirada` + `cancelada` sem comando nenhum, e quando;
2. **duas execucoes seguidas:** o codigo de saida de cada Pod, e o que cada uma fez (a
   segunda nao encontra nada);
3. **a falha fica visivel e nao repete:** com a cadeia do `kamba_app` estragada no Secret,
   a execucao seguinte fica `Failed`, com um Pod so, e fica no historico.

O relatorio leva codigos, nomes, contagens e instantes, e nenhum valor.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import uuid
from pathlib import Path

from . import aplicar, ensaio, fonte, gerar, jobs, lint, valores
from .ensaio import k3s

RAIZ = ensaio.RAIZ
JOB = "prazo-do-dono"
PROPRIAS = {
    "db/Dockerfile": "kam280-db:ensaio", "services/com/Dockerfile": "kam280-com:ensaio",
    "services/agr/Dockerfile": "kam280-agr:ensaio",
}
#: Os *jobs* diarios: corre-se cada um duas vezes a mao, a partir do `CronJob` versionado.
DIARIOS = ("retencao-e-purga", "verificacao-da-auditoria")

# Os nomes deste ensaio, para nao pisar o do KAM-272 no Docker partilhado.
ensaio.CONTENTOR = "kam280-k3s"
ensaio.VOLUME = "kam280-k3s"
ensaio.PORTA = 16480


def sem_pedidos(objecto: dict) -> dict:
    objecto = ensaio.sem_pedidos(objecto)
    if objecto["kind"] == "CronJob":
        for c in objecto["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]:
            c["resources"]["requests"] = {"cpu": "10m", "memory": "16Mi"}
    return objecto


class Ensaio:
    def __init__(self, cluster: aplicar.Cluster, configuracao: dict[str, str]) -> None:
        self.cluster = cluster
        #: So os literais versionados (`configuracao.yaml`): os segredos nasceram no no e nao saem de la.
        self.admin = configuracao["POSTGRES_USER"]
        self.base = configuracao["KAMBA_DB_NAME"]
        self.relatorio: dict[str, object] = {}
        self.vistas: dict[str, dict] = {}

    def psql(self, sql: str) -> str:
        return self.cluster.exigir(
            "exec", "deployment/postgres", "--", "psql", "-U", self.admin,
            "-d", self.base, "-v", "ON_ERROR_STOP=1", "-Atqc", sql,
        ).strip()

    def semear(self, minutos: int) -> tuple[str, str]:
        """Um tenant ficticio com uma encomenda `pendente` ha `minutos`. Devolve (tenant, encomenda)."""
        tenant = str(uuid.uuid4())
        linhas = json.dumps([{
            "sku": "arroz-5kg", "nome": "Arroz 5 kg", "qty": 1, "preco_minor": 1_250_000,
            "preco_tipo": "fixo", "origem_preco": "offer_terms",
        }])
        encomenda = self.psql(
            f"INSERT INTO platform.tenants (id, tipo, nome, medusa_merchant_id) "
            f"VALUES ('{tenant}', 'pme', 'Loja ficticia KAM-280', 'merchant-ficticio');"
            f"WITH c AS (INSERT INTO platform.contacts (tenant_id) VALUES ('{tenant}') RETURNING contact_id) "
            f"INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, "
            f"confirmacao_dono, atualizado_at) SELECT '{tenant}', contact_id, 'ik-kam280-{uuid.uuid4().hex[:12]}', "
            f"1250000, '{linhas}'::jsonb, 'pendente', now() - interval '{minutos} minutes' FROM c RETURNING id;"
        )
        return tenant, encomenda.splitlines()[-1]

    def estado(self, encomenda: str) -> str:
        return self.psql(f"SELECT estado || '/' || confirmacao_dono FROM platform.orders_mirror WHERE id = '{encomenda}'")

    def execucoes(self, cronjob: str = JOB) -> list[dict]:
        """Os `Job` do `CronJob`, pela ordem em que nasceram, com o desfecho e o codigo de cada Pod."""
        lista = json.loads(self.cluster.exigir("get", "jobs", "-o", "json"))["items"]
        dele = sorted(
            (j for j in lista if j["metadata"].get("ownerReferences", [{}])[0].get("name") == cronjob
             or j["metadata"]["name"].startswith(f"{cronjob}-mao-")),
            key=lambda j: j["metadata"]["creationTimestamp"],
        )
        pods = json.loads(self.cluster.exigir("get", "pods", "-o", "json"))["items"]
        resultado = []
        for j in dele:
            nome = j["metadata"]["name"]
            seus = [p for p in pods if p["metadata"].get("labels", {}).get("job-name") == nome]
            codigos = [
                s.get("state", {}).get("terminated", {}).get("exitCode")
                for p in seus for s in p.get("status", {}).get("containerStatuses", [])
            ]
            registo = self.cluster.correr("logs", f"job/{nome}").stdout if seus else ""
            resultado.append({
                "job": nome, "criado": j["metadata"]["creationTimestamp"],
                "sucesso": j.get("status", {}).get("succeeded", 0), "falhas": j.get("status", {}).get("failed", 0),
                "pods": len(seus), "codigos": codigos,
                "desfechos": sorted({
                    json.loads(x).get("outcome", "") for x in registo.splitlines() if x.startswith("{")
                } | {x.strip() for x in registo.splitlines() if x.startswith("auditoria:")}),
            })
        return resultado

    def esperar(self, condicao, segundos: float, o_que: str):
        fim = time.monotonic() + segundos
        while time.monotonic() < fim:
            valor = condicao()
            if valor:
                return valor
            time.sleep(5)
        raise RuntimeError(f"passou do tempo: {o_que}")

    # -- os criterios

    def expira_por_si(self, encomenda: str, semeada: float) -> None:
        # O `acabadas` em cada volta: a primeira execucao sai do historico quando a segunda acaba.
        self.esperar(lambda: self.acabadas() is not None and self.estado(encomenda).startswith("cancelada/"), 420,
                     "a encomenda vencida expirar")
        self.relatorio["1. a linha vencida expira por si"] = {
            "estado": self.estado(encomenda),
            "segundos desde o CronJob": round(time.monotonic() - semeada),
            "registo": self.psql(
                f"SELECT de || '>' || para || ' ' || causa || ' ' || actor_kind FROM platform.order_state_log "
                f"WHERE order_id = '{encomenda}'"
            ),
            "comandos dados a encomenda": 0,
        }

    def acabadas(self) -> list[dict]:
        """As execucoes acabadas que ja se viram: o historico do `CronJob` so guarda uma bem-sucedida."""
        for e in self.execucoes():
            if e["sucesso"] or e["falhas"]:
                self.vistas.setdefault(e["job"], e)
        return sorted(self.vistas.values(), key=lambda e: e["criado"])

    def duas_seguidas(self) -> None:
        self.esperar(lambda: len(self.acabadas()) >= 2, 720, "duas execucoes acabadas")
        self.relatorio["2. duas execucoes seguidas"] = self.acabadas()[:2]

    def falha_visivel(self) -> None:
        """A cadeia do `kamba_app` aponta para uma base que nao existe, no molde do *job* (KAM-294)."""
        nome = f"{JOB}-segredos"
        molde = json.loads(self.cluster.exigir("get", "configmap", nome, "-o", "json"))
        bom = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": nome, "namespace": gerar.ESPACO},
               "data": molde["data"]}
        texto = bom["data"]["segredos.env"]
        estragado = texto.replace("kamba_app:${KAMBA_SECRET_DB_APP_PASSWORD:?}@postgres:5432/" + self.base,
                                  "kamba_app:${KAMBA_SECRET_DB_APP_PASSWORD:?}@postgres:5432/nao_existe")
        if estragado == texto:
            raise RuntimeError("o molde do job ja nao tem a cadeia do kamba_app que o ensaio estraga")
        antes = len(self.execucoes())
        self.cluster.aplicar([bom | {"data": {"segredos.env": estragado}}])
        try:
            self.esperar(lambda: any(e["falhas"] for e in self.execucoes()[antes:]), 420, "uma execucao falhada")
            time.sleep(20)
            falhadas = [e for e in self.execucoes()[antes:] if e["falhas"]]
            cronjob = json.loads(self.cluster.exigir("get", "cronjob", JOB, "-o", "json"))
            self.relatorio["3. a falha fica visivel e nao repete"] = {
                "falhada": falhadas[0],
                "backoffLimit": cronjob["spec"]["jobTemplate"]["spec"]["backoffLimit"],
                "falhadas no historico": len(falhadas),
            }
        finally:
            self.cluster.aplicar([bom])

    def particoes(self) -> list[str]:
        """As particoes mensais que existem, das duas tabelas do `db/particoes.py`."""
        return self.psql(
            "SELECT string_agg(c.relname, ' ' ORDER BY c.relname) FROM pg_inherits i "
            "JOIN pg_class c ON c.oid = i.inhrelid JOIN pg_class p ON p.oid = i.inhparent "
            "WHERE p.relname IN ('events_log', 'llm_call_log') AND c.relname ~ '_[0-9]{4}_[0-9]{2}$'"
        ).split()

    def duas_a_mao(self) -> None:
        """Os diarios, duas vezes seguidas a partir do `CronJob` (o horario e de um dia)."""
        for nome in DIARIOS:
            antes = self.particoes()
            corridas = []
            for vez in (1, 2):
                self.cluster.exigir("create", "job", f"--from=cronjob/{nome}", f"{nome}-mao-{vez}")
                self.esperar(
                    lambda: any(e["job"] == f"{nome}-mao-{vez}" and (e["sucesso"] or e["falhas"])
                                for e in self.execucoes(nome)), 900, f"{nome}, vez {vez}",
                )
                corridas.append(next(e for e in self.execucoes(nome) if e["job"] == f"{nome}-mao-{vez}")
                                | {"particoes": len(self.particoes())})
            self.relatorio[f"4. {nome}, duas vezes"] = {"particoes antes": len(antes), "corridas": corridas,
                                                        "particoes depois": self.particoes()}


def _mes(avanco: int) -> str:
    """`AAAA_MM` do mes `avanco` meses a frente do de hoje, em UTC."""
    hoje = time.gmtime()
    total = hoje.tm_year * 12 + hoje.tm_mon - 1 + avanco
    return f"{total // 12:04d}_{total % 12 + 1:02d}"


def verificar(r: dict) -> list[str]:
    """O que o relatorio tem de dizer. Um ensaio que so grava nao prova nada (revisao adversarial)."""
    falhas = []
    um = r.get("1. a linha vencida expira por si", {})
    if um.get("estado") != "cancelada/expirada" or um.get("registo") != "criada>cancelada ttl sistema":
        falhas.append("1: a vencida nao ficou cancelada/expirada pelo sistema, com causa ttl")
    # Os primeiros cinco minutos cheios (`*/5` desde o KAM-421), mais o arranque do Pod e uma volta.
    if not isinstance(um.get("segundos desde o CronJob"), int) or um["segundos desde o CronJob"] > 390:
        falhas.append("1: a vencida nao expirou dentro dos primeiros cinco minutos do agendamento")
    duas = r.get("2. duas execucoes seguidas", [])
    if len(duas) != 2 or any((e["sucesso"], e["pods"], e["codigos"]) != (1, 1, [0]) for e in duas):
        falhas.append("2: as duas execucoes nao acabaram ambas com 0, num Pod cada")
    elif "prazo_do_dono_expirada" not in duas[0]["desfechos"] or duas[1]["desfechos"] != ["prazo_do_dono_ok"]:
        falhas.append("2: a primeira nao expirou, ou a segunda fez alguma coisa")
    tres = r.get("3. a falha fica visivel e nao repete", {})
    falhada = tres.get("falhada", {})
    if (falhada.get("falhas"), falhada.get("pods"), falhada.get("codigos"), tres.get("backoffLimit")) != (1, 1, [1], 0):
        falhas.append("3: a execucao estragada nao falhou com 1, num Pod so e sem nova tentativa")
    for nome in DIARIOS:
        corridas = r.get(f"4. {nome}, duas vezes", {}).get("corridas", [])
        if len(corridas) != 2 or any((e["sucesso"], e["pods"], e["codigos"]) != (1, 1, [0]) for e in corridas):
            falhas.append(f"4: {nome} nao correu duas vezes com 0, num Pod cada")
    retencao = r.get("4. retencao-e-purga, duas vezes", {})
    meses = [_mes(1), _mes(2)]
    if not all(f"events_log_{m}" in retencao.get("particoes depois", []) for m in meses):
        falhas.append("4: a retencao nao criou as particoes M+1 e M+2")
    corridas = retencao.get("corridas", [])
    if len(corridas) == 2 and corridas[0]["particoes"] != corridas[1]["particoes"]:
        falhas.append("4: a segunda volta da retencao mudou as particoes")
    auditoria = r.get("4. verificacao-da-auditoria, duas vezes", {}).get("corridas", [])
    if any("auditoria: cadeia intacta" not in e["desfechos"] for e in auditoria):
        falhas.append("4: a verificacao nao disse cadeia intacta")
    if r.get("a recente continua a espera") != "criada/pendente":
        falhas.append("a encomenda ainda no prazo nao continuou pendente")
    return falhas


def _correr(opcoes: argparse.Namespace, pasta: Path) -> int:
    kubeconfig = ensaio.levantar(opcoes.artefactos, pasta)
    servicos = fonte.ler(RAIZ)
    so_a_base = {"postgres": servicos["postgres"]}
    nomes = ensaio.importar([servicos["postgres"].imagem or "", *PROPRIAS.values()])
    imagens = {o: nomes[PROPRIAS.get(o, PROPRIAS[aplicar.DB])] for o in
               {s.dockerfile for s in servicos.values() if s.dockerfile} | {aplicar.DB}}
    cluster = aplicar.Cluster(kubeconfig, "default", 600)
    objectos = lint.ler(RAIZ)
    mapas = aplicar.configuracoes(RAIZ, so_a_base)
    configuracao = valores.Configuracao(RAIZ)
    classificacao = valores.Classificacao(RAIZ, servicos, configuracao)
    medida = Ensaio(cluster, configuracao.valores)
    try:
        # O resolvedor e a imagem que o k3s ja trouxe, com o nome por digest.
        ensaio.imagem_do_k3s(gerar.DNS_IMAGEM)
        # Os valores nascem no no, pelo guiao do comando `segredos` (KAM-294), e nao passam por aqui.
        k3s("kubectl", "-n", "kube-system", "create", "configmap", aplicar.IDENTIDADE, "--from-literal=ambiente=staging")
        cluster.aplicar(objectos["00-espaco.yaml"])
        if ensaio.segredos_no_no() != 0:
            raise aplicar.Falhou("o guiao dos segredos falhou no no")
        versao = aplicar.exigir_valores_no_cluster(cluster, classificacao)
        cluster.aplicar(objectos["10-rede.yaml"])
        cluster.aplicar(list(mapas.values()))
        cluster.aplicar([*(sem_pedidos(o) for o in objectos["20-dns.yaml"]), aplicar.api_do_cluster(cluster)])
        cluster.prontos([gerar.DNS])
        resolvedor = cluster.exigir("get", "service", gerar.DNS, "-o", "jsonpath={.spec.clusterIP}").strip()
        moldes = {o["metadata"]["name"]: o["data"] for f in objectos.values() for o in f if o["kind"] == "ConfigMap"}
        marcas = {
            n: aplicar.resumo(moldes.get(f"{n}-segredos"), mapas["lancador"]["data"], versao)
            for n in ("postgres", *(j.nome for j in jobs.agendados(jobs.ler(RAIZ))))
        }
        cluster.aplicar([sem_pedidos(aplicar.completar(o, imagens, resolvedor, marcas, servicos["postgres"].imagem)) for o in objectos["postgres.yaml"]])
        cluster.prontos(["postgres"])
        passo = aplicar.preparar_staging(RAIZ)
        pilha = aplicar.PilhaDoCluster(cluster, passo, classificacao, imagens, servicos, resolvedor)
        for nome in ("bootstrap", "alembic"):
            passo.PASSOS[nome](pilha)
        cluster.aplicar([aplicar._configuracao(gerar.MARCA, {"passos": "bootstrap alembic"})])
        _, encomenda = medida.semear(20)
        _, recente = medida.semear(1)
        medida.relatorio["antes"] = {"vencida": medida.estado(encomenda), "recente": medida.estado(recente)}
        agenda = [sem_pedidos(aplicar.completar(o, imagens, resolvedor, marcas, servicos["postgres"].imagem)) for o in objectos["30-jobs.yaml"]]
        cluster.aplicar(agenda)
        semeada = time.monotonic()
        for passo_do_ensaio in (
            lambda: medida.expira_por_si(encomenda, semeada), medida.duas_seguidas, medida.falha_visivel,
            medida.duas_a_mao,
        ):
            passo_do_ensaio()
            opcoes.relatorio.write_text(
                json.dumps(medida.relatorio, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n"
            )
        medida.relatorio["a recente continua a espera"] = medida.estado(recente)
        falhas = verificar(medida.relatorio)
        medida.relatorio["conforme"] = not falhas
        medida.relatorio["o que nao bateu"] = falhas
        return 1 if falhas else 0
    except aplicar.Falhou as erro:
        medida.relatorio["falhou"] = f"{erro}: {pilha.sem_valores(erro.saida)[-1500:] if 'pilha' in dir() else ''}"
        return 1
    finally:
        opcoes.relatorio.write_text(
            json.dumps(medida.relatorio, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n"
        )


def main() -> int:
    analisador = argparse.ArgumentParser(description="O ensaio do KAM-280")
    analisador.add_argument("--artefactos", required=True, help="o volume do Docker com o binario do k3s")
    analisador.add_argument("--relatorio", type=Path, required=True)
    analisador.add_argument("--manter", action="store_true")
    opcoes = analisador.parse_args()
    with tempfile.TemporaryDirectory() as bruta:
        try:
            return _correr(opcoes, Path(bruta))
        finally:
            if not opcoes.manter:
                ensaio.descer()


if __name__ == "__main__":
    sys.exit(main())
