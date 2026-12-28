"""O *job* do cluster que puxa a release assinada e a implanta em `staging` (KAM-328, opção C).

    python -m release puxar --referencia ghcr.io/<dono>/kamba/release --identidade <I> [--emissor <E>]

O fundador escolheu, a 2026-12-09, que o deploy em `staging` se **puxa**: o CI constrói,
assina com `cosign` *keyless* e publica por *digest*; este *job*, dentro do cluster, lê o
que se publicou, confere-o e implanta. Nada de fora entra no nó, e o GitHub não guarda
segredo nenhum. Por isso tudo o que aqui se lê de fora se lê **pela assinatura**, e nada
mais: o registo de contentores é de terceiros, e uma etiqueta muda de dono a qualquer hora.

## O fluxo, e porque é por esta ordem

1. **A atestação.** `cosign verify-attestation --type <TIPO>` à etiqueta `staging` da
   imagem do *runner*, com a identidade do *workflow* de `main`. Do envelope DSSE tiram-se
   só o `subject[0].digest.sha256` (o `D`) e o `predicate` (o `release.json`): a etiqueta
   só serve para encontrar a atestação, e daqui para a frente tudo vai por `D`.
2. **O `release.json`**: `formato`, `commit` de 40, `corrida` (o `github.run_number` do
   *workflow*, inteiro e >= 1), cada imagem por *digest*, e o lock pelo `lock.ler` (o
   mesmo validador do gate 14), com o `commit` igual ao da release.
3. **O último.** Se `D` é o que o ConfigMap `kamba-release` diz, sai 0 sem escrever
   nada. Compara-se com a última **tentativa**, e não com o último `implantado`: uma
   release `revertida` não se volta a tentar sozinha (runbook §4.1), e um `reversao_falhou`
   não se corre outra vez por cima (§4.2). Repetir a mesma é apagar a chave `digest`.
   **A frescura:** um `D` diferente com `corrida` menor ou igual à gravada recusa sem
   escrever. Sem isto, quem tem escrita nos pacotes movia a etiqueta `staging` para um
   *runner* antigo, que está assinado, e o *job* implantava-o (achado da revisão).
   **A interrupção:** se o ConfigMap diz `em_curso`, a corrida anterior morreu a meio
   (o `activeDeadlineSeconds` do Job, um nó que caiu) e não gravou o desfecho. Não se
   repete: emite-se o alerta `reversao_falhou`, grava-se `interrompida`, e sai 1.
   O alerta é o `reversao_falhou`, e não um novo, porque o que se sabe é o mesmo: o
   estado do espaço é misto e ninguém o repôs, e o que fazer é o runbook §4.2 (não
   correr outra vez, repor à mão). Um nome novo pedia uma linha no runbook e uma rota no
   Alertmanager que ninguém decidiu; a causa vai na anotação `causa`.
4. **As assinaturas, antes de qualquer escrita.** O `cosign verify` de cada imagem do
   `imagens` e de cada `construidos()` do lock. Uma que falhe recusa, e nada se escreveu
   nem no cluster nem no disco que importe.
5. **A árvore de `D`**, pelo `crane export` por *digest*, só a pasta `kamba/`. Corre-se
   o código **da release**, e não o deste *job*: o deste é o da instalação, e fica velho.
   Depois, e antes da primeira escrita do `release staging`, grava-se `em_curso` com o
   `D` e a `corrida`: é o que o passo 3 lê se este Pod morrer a meio.
6. **O `release staging --sem-objectos-do-cluster`**, com um kubeconfig que aponta à API
   de dentro do cluster e lê o *token* da conta do ficheiro dela (`tokenFile`): o
   *token* não se copia para lado nenhum. As travas e a reversão são as do KAM-078.
   **A reserva** (KAM-468): entre o passo 3 e o 4 lê-se o ConfigMap `kamba-reserva`, e com
   uma medição a decorrer sai 0 sem escrever nada. Antes do `em_curso` toma-se a mesma
   reserva para a instalação, numa escrita que o cluster recusa se alguém a tomou
   entretanto (`tools/k3s_staging/reserva.py`), e liberta-se no fim.
7. **A guarda do *smoke***, se o staging ficou `implantado`. Sem as listas de produção
   **aborta**, e o desfecho é `abortado`, nunca `verde`. **O *pipeline* pára aqui:** o
   gate 16 é do *workflow* de `prod`, que não existe (decisão do fundador de 2026-12-09).
8. **O desfecho** (digest, corrida, commit, estado do staging, estado do *smoke*, hora UTC) no
   ConfigMap `kamba-release` de `kamba-staging`. É por aí que se vê o que o *job* fez,
   porque no modelo de puxar o resultado não volta ao CI.
9. **O alerta `reversao_falhou`** (runbook §4.2 e §7), se a reversão automática não ficou
   pronta: um POST à API v2 do Alertmanager de `staging`. Se o POST falha, o *job* sai
   com 2 na mesma, para que o `Job` falhado o diga a quem olhar.

## Códigos de saída

0 = nada a fazer (o mesmo `D`, ou `staging` reservado por uma medição); 1 = recusado, ou um desfecho que não é verde — e,
enquanto o gate 16 não correr, **nenhum deploy é verde**; 2 = erro (um `kubectl` que
falha, uma árvore que não se extrai, um alerta que não chega). Um 2 nunca é verde.

## O que é INDÍCIO aqui

O formato do envelope (`payload` em base64 com a declaração in-toto) e o predicado de um
`--type` em URI ir tal e qual, sem o invólucro `{Data, Timestamp}` do tipo `custom`, estão
lidos do código do `cosign` de memória, e não medidos contra uma atestação nossa: a
primeira corrida real confirma-os, e falha fechada se não forem assim. O mesmo para o
`tokenFile` do kubeconfig e para a rota `/api/v2/alerts` do Alertmanager.
"""

from __future__ import annotations

import base64
import dataclasses
import datetime as _dt
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path

from k3s_staging import gerar, reserva

from . import imagem, lock, smoke

#: O `predicateType` da atestação que o *workflow* de *release* faz.
TIPO = "https://kamba.invalid/release/v1"
#: A etiqueta móvel que o *workflow* põe só em `push` para `main`.
ETIQUETA = "staging"
FORMATO = 1
#: O ConfigMap do desfecho, em `kamba-staging`, e o gestor dos campos dele.
REGISTO = "kamba-release"
ESPACO = gerar.ESPACO
AMBIENTE = "staging"
#: A conta de serviço montada no Pod: o *token* lê-se daqui, e nunca se copia.
CONTA = Path("/var/run/secrets/kubernetes.io/serviceaccount")
API = "https://kubernetes.default.svc"
CONTEXTO = "kamba-release"
#: O Serviço `alertmanager` de `kamba-staging` (sem `clusterIP`) e a porta em que escuta
#: (`--web.listen-address=0.0.0.0:9093`), lidos de `infra/k3s/staging/manifestos/alertmanager.yaml`.
ALERTMANAGER = f"http://alertmanager.{ESPACO}.svc.cluster.local:9093/api/v2/alerts"
RUNBOOK = "https://github.com/albinoJimy/kamba-plataforma/blob/main/docs/runbooks/deploy-e-reversao.md"
#: Quanto tempo o alerta fica activo sem se reenviar. *Proposta*: sem `endsAt`, o
#: Alertmanager resolve-o ao fim do `resolve_timeout` (5 min), e o *job* não o reenvia.
DURACAO_DO_ALERTA = _dt.timedelta(hours=24)
#: É por elas que o Alertmanager sabe que é o mesmo alerta: quem as mudar deixa por fechar o que a versão
#: instalada deste *job* acendeu (KAM-562).
ETIQUETAS_DO_ALERTA = {
    "alertname": "reversao_falhou", "severity": "P1", "componente": "release", "ambiente": AMBIENTE,
}
#: Os estados que o `release staging` imprime no `Desfecho`.
ESTADOS_DO_STAGING = ("implantado", "revertido", "reversao_falhou", "falhou_antes_dos_servicos", "prepull_falhou")
#: O que se grava antes da primeira escrita do `release staging`, e o que fica se o Pod morrer.
EM_CURSO = "em_curso"
#: Uma `em_curso` que a corrida seguinte encontrou: alertada, e não repetida.
INTERROMPIDA = "interrompida"

Correr = Callable[..., subprocess.CompletedProcess]


class Recusado(ValueError):
    """A release não se implanta: a assinatura, a atestação ou o `release.json` não servem."""


def correr(comando: list[str], entrada: str | None = None, ambiente: dict | None = None,
           pasta: Path | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            comando, input=entrada, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=ambiente, cwd=pasta,
        )
    except OSError as erro:
        return subprocess.CompletedProcess(comando, 127, "", f"{comando[0]}: {erro}")


def extrair(referencia: str, destino: Path) -> Path:
    """`crane export <referencia> -`, e do que sai só a pasta `kamba/`. Devolve `destino/kamba`.

    O `tar` lê-se aqui, e não com o `tar -x` da imagem: o filtro `data` recusa caminhos
    absolutos, `..` e ligações para fora do destino, e uma imagem é de terceiros até prova
    em contrário (a prova vem antes, mas o filtro não custa nada).
    """
    with subprocess.Popen(["crane", "export", referencia, "-"], stdout=subprocess.PIPE) as processo:
        with tarfile.open(fileobj=processo.stdout, mode="r|") as arquivo:
            for membro in arquivo:
                if membro.name.removeprefix("./").startswith("kamba/"):
                    arquivo.extract(membro, destino, filter="data")
        # O que sobra depois do fim do arquivo, para o `crane` não morrer de um cano partido.
        while processo.stdout.read(1 << 16):
            pass
    if processo.returncode != 0:
        raise OSError(f"crane export saiu com {processo.returncode}")
    arvore = destino / "kamba"
    if not (arvore / "tools" / "release").is_dir():
        raise OSError("a árvore extraída não tem tools/release")
    return arvore


def alertar(url: str, corpo: bytes) -> None:
    """Um POST à API v2 do Alertmanager. Levanta `OSError` se não ficar aceite."""
    pedido = urllib.request.Request(url, data=corpo, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(pedido, timeout=30) as resposta:  # noqa: S310 — o URL é a constante acima
        if resposta.status != 200:
            raise OSError(f"o Alertmanager respondeu {resposta.status}")


def _agora() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _hora(momento: _dt.datetime) -> str:
    return momento.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------- o que se lê


@dataclasses.dataclass(frozen=True)
class Release:
    #: `sha256:<64>` da imagem do *runner*, tirado do `subject` da atestação.
    digest: str
    commit: str
    #: O `github.run_number` do *workflow* que a fez: só cresce, e é o que prova a frescura.
    corrida: int
    lock: lock.Lock
    #: {Dockerfile: referência por *digest*}, a forma do `infra/k3s/imagens.local.json`.
    imagens: dict[str, str]

    def a_verificar(self) -> list[str]:
        """Cada imagem que se vai implantar, uma vez: as do `imagens` e as construídas do lock."""
        return sorted(set(self.imagens.values()) | {e.imagem for e in self.lock.construidos().values()})


def da_atestacao(saida: str) -> tuple[str, dict]:
    """(`sha256:<D>`, predicado) dos envelopes DSSE que o `cosign verify-attestation` imprime.

    Uma linha por atestação. A mesma imagem atestada duas vezes (um *workflow* repetido)
    dá duas linhas; se dizem coisas diferentes, recusa-se: não se escolhe entre duas
    releases assinadas.
    """
    lidas: set[tuple[str, str]] = set()
    for linha in (x for x in saida.splitlines() if x.strip()):
        try:
            envelope = json.loads(linha)
            declaracao = json.loads(base64.b64decode(envelope["payload"], validate=True))
            tipo = declaracao["predicateType"]
            digest = declaracao["subject"][0]["digest"]["sha256"]
            predicado = declaracao["predicate"]
        except (ValueError, KeyError, IndexError, TypeError) as erro:
            raise Recusado(f"um envelope da atestação não se lê ({type(erro).__name__})") from None
        if tipo != TIPO:
            raise Recusado(f"a atestação é do tipo {tipo!r}, e não {TIPO}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise Recusado("o subject da atestação não tem um sha256 de 64 hexadecimais")
        lidas.add((digest, json.dumps(predicado, sort_keys=True)))
    if not lidas:
        raise Recusado("o cosign não devolveu atestação nenhuma")
    if len(lidas) > 1:
        raise Recusado(f"{len(lidas)} atestações diferentes na mesma etiqueta: não se escolhe")
    digest, predicado = lidas.pop()
    return f"sha256:{digest}", json.loads(predicado)


def ler_release(digest: str, predicado: object, pasta: Path) -> Release:
    """O `release.json` do predicado, validado. Levanta `Recusado`."""
    if not isinstance(predicado, dict) or predicado.get("formato") != FORMATO:
        raise Recusado(f"o release.json não tem `formato: {FORMATO}`")
    commit = predicado.get("commit")
    if not isinstance(commit, str) or not lock.COMMIT.match(commit):
        raise Recusado("o release.json não tem um commit de 40 hexadecimais")
    corrida = predicado.get("corrida")
    if not isinstance(corrida, int) or isinstance(corrida, bool) or corrida < 1:
        raise Recusado("o release.json não tem uma `corrida` inteira e >= 1")
    imagens = predicado.get("imagens")
    if not isinstance(imagens, dict) or not imagens:
        raise Recusado("o release.json não tem `imagens`")
    for origem, referencia in imagens.items():
        if not isinstance(referencia, str) or not lock.REFERENCIA_POR_DIGEST.match(referencia):
            raise Recusado(f"imagens: `{origem}` não é uma referência por @sha256")
    # Pelo `lock.ler`, que é o validador do gate 14, e não por uma cópia dele.
    ficheiro = pasta / "release.lock"
    ficheiro.write_text(json.dumps(predicado.get("lock")), encoding="utf-8")
    try:
        lido = lock.ler(ficheiro)
    except lock.LockInvalido as erro:
        raise Recusado(f"o lock: {erro}") from None
    if lido.commit != commit:
        raise Recusado(f"o lock é do commit {lido.commit[:12]}, e a release do {commit[:12]}")
    return Release(digest, commit, corrida, lido, dict(imagens))


def kubeconfig(pasta: Path, conta: Path = CONTA) -> Path:
    """Um kubeconfig para a API de dentro do cluster, com o *token* lido do ficheiro da conta.

    Em JSON, que o `kubectl` lê como YAML. O ficheiro diz **onde** está o *token*, e não o
    *token*: um registo ou uma cópia da pasta não o levam.
    """
    ficheiro = pasta / "kubeconfig"
    ficheiro.write_text(json.dumps({
        "apiVersion": "v1", "kind": "Config",
        "clusters": [{"name": "kamba", "cluster": {"server": API, "certificate-authority": str(conta / "ca.crt")}}],
        "users": [{"name": "puxador", "user": {"tokenFile": str(conta / "token")}}],
        "contexts": [{"name": CONTEXTO, "context": {"cluster": "kamba", "user": "puxador", "namespace": ESPACO}}],
        "current-context": CONTEXTO,
    }, indent=2), encoding="utf-8")
    return ficheiro


def estado_do_staging(resultado: subprocess.CompletedProcess) -> str:
    """O `estado` do `Desfecho` que o `release staging` imprime na última linha.

    Sem essa linha: `recusado` se saiu com 2 (uma trava, antes de escrever), e `erro` no
    resto. Um `implantado` com um código diferente de 0 também é `erro`: as duas coisas
    tinham de concordar.
    """
    linhas = [x for x in resultado.stdout.splitlines() if x.strip()]
    try:
        estado = json.loads(linhas[-1])["estado"]
    except (IndexError, ValueError, KeyError, TypeError):
        estado = None
    if estado in ESTADOS_DO_STAGING and (estado != "implantado" or resultado.returncode == 0):
        return estado
    return "recusado" if resultado.returncode == 2 and estado is None else "erro"


def alerta(digest: str, commit: str, momento: _dt.datetime, causa: str) -> bytes:
    """O corpo do POST: o alerta `reversao_falhou`, P1 como o runbook §4.2 o diz."""
    return json.dumps([{
        "labels": ETIQUETAS_DO_ALERTA,
        "annotations": {
            "resumo": "A reversão automática do deploy em staging não ficou pronta: runbook §4.2, agora.",
            "digest": digest, "commit": commit, "causa": causa, "runbook_url": RUNBOOK,
        },
        "startsAt": _hora(momento),
        "endsAt": _hora(momento + DURACAO_DO_ALERTA),
    }], ensure_ascii=False).encode("utf-8")


def fecho(momento: _dt.datetime) -> bytes:
    """O mesmo alerta, já acabado: o Alertmanager dá-o por resolvido. Sem nenhum aceso, não faz nada."""
    return json.dumps([{
        "labels": ETIQUETAS_DO_ALERTA,
        "startsAt": _hora(momento - _dt.timedelta(minutes=1)), "endsAt": _hora(momento),
    }]).encode("utf-8")


# ------------------------------------------------------------------ correr


def puxar(
    opcoes,
    correr: Correr = correr,
    extrair: Callable[[str, Path], Path] = extrair,
    alertar: Callable[[str, bytes], None] = alertar,
    agora: Callable[[], _dt.datetime] = _agora,
    conta: Path = CONTA,
) -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="puxar-") as temporaria:
            return _puxar(opcoes, Path(temporaria), correr, extrair, alertar, agora, conta)
    except Recusado as erro:
        print(f"RECUSADO: {erro}")
        return 1
    except (OSError, tarfile.TarError) as erro:
        print(f"erro: {type(erro).__name__}: {erro}", file=sys.stderr)
        return 2


def _puxar(opcoes, pasta: Path, correr: Correr, extrair, alertar, agora, conta: Path) -> int:
    assinatura = imagem.Assinatura(identidade=opcoes.identidade, emissor=opcoes.emissor)
    referencia = opcoes.referencia

    atestacao = correr([
        "cosign", "verify-attestation", "--type", TIPO,
        "--certificate-identity", opcoes.identidade, "--certificate-oidc-issuer", opcoes.emissor,
        f"{referencia}:{ETIQUETA}",
    ])
    if atestacao.returncode == 127:
        raise OSError(atestacao.stderr.strip() or "cosign ausente")
    if atestacao.returncode != 0:
        raise Recusado(f"a atestação de {referencia}:{ETIQUETA} não se verifica: {atestacao.stderr.strip()[-500:]}")
    digest, predicado = da_atestacao(atestacao.stdout)
    release = ler_release(digest, predicado, pasta)
    print(f"atestação: {referencia}@{digest}, commit {release.commit}")

    configuracao = kubeconfig(pasta, conta)

    def kubectl(*args: str, entrada: str | None = None) -> subprocess.CompletedProcess:
        return correr(
            ["kubectl", "--kubeconfig", str(configuracao), "--context", CONTEXTO, "-n", ESPACO, *args], entrada=entrada,
        )

    def gravar(dados: dict[str, str]) -> bool:
        feito = kubectl("apply", "--server-side", "--field-manager", REGISTO, "-f", "-", entrada=json.dumps({
            "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": REGISTO, "namespace": ESPACO},
            "data": {**dados, "hora": _hora(agora())},
        }))
        if feito.returncode != 0:
            print(f"erro: o desfecho não se gravou em {ESPACO}/{REGISTO} ({feito.returncode})", file=sys.stderr)
        return feito.returncode == 0

    lido = kubectl("get", "configmap", REGISTO, "--ignore-not-found", "-o", "json")
    if lido.returncode != 0:
        raise OSError(f"kubectl get configmap/{REGISTO} saiu com {lido.returncode}")
    ultimo = (json.loads(lido.stdout).get("data") or {}) if lido.stdout.strip() else {}
    if ultimo.get("staging") == EM_CURSO:
        # A corrida anterior morreu a meio: não se repete, e alguém tem de olhar (runbook §4.2).
        try:
            alertar(ALERTMANAGER, alerta(
                ultimo.get("digest", ""), ultimo.get("commit", ""), agora(), "o job morreu a meio (em_curso)",
            ))
        except OSError as erro:
            print(f"erro: o alerta reversao_falhou não chegou ao Alertmanager: {erro}", file=sys.stderr)
            return 2
        print(f"{ultimo.get('digest')} ficou em_curso: interrompida, alerta reversao_falhou emitido")
        # A reserva da corrida morta fica, até caducar: o espaço pode estar misto, e não se mede sobre ele.
        return 1 if gravar({**ultimo, "staging": INTERROMPIDA}) else 2
    if ultimo.get("digest") == digest:
        print(f"{digest} já foi tentado ({ESPACO}/{REGISTO}): nada a fazer")
        # Uma instalação que acabou e não conseguiu libertar: sem isto, ninguém media durante duas horas.
        sobra = reserva.ler(kubectl)
        if ultimo.get("staging") != INTERROMPIDA and sobra.get("tipo") == reserva.INSTALACAO and sobra.get("id"):
            reserva.libertar(kubectl, sobra["id"], agora())
        return 0
    if "corrida" in ultimo:
        if not ultimo["corrida"].isdigit():
            raise OSError(f"{ESPACO}/{REGISTO}: a `corrida` gravada não é um inteiro")
        if release.corrida <= int(ultimo["corrida"]):
            raise Recusado(
                f"a corrida {release.corrida} não é mais nova do que a {ultimo['corrida']} já tentada: "
                "a etiqueta aponta para um runner antigo"
            )
    # Só ler, para não verificar as imagens de cinco em cinco minutos enquanto se mede. Quem decide é o `tomar`, abaixo.
    tida = reserva.ler(kubectl)
    if not reserva.deixa_instalar(tida, agora(), release.commit):
        print(f"staging está reservado: {reserva.descrever(tida)}. Nada se escreveu; tenta-se na corrida seguinte")
        return 0

    # Antes de qualquer escrita: uma imagem que não se verifica e nada se escreve.
    recusadas = [r for r in release.a_verificar() if correr(assinatura.comando(r)).returncode != 0]
    if recusadas:
        raise Recusado(f"{len(recusadas)} imagem(ns) sem assinatura desta identidade: " + ", ".join(recusadas))
    print(f"assinaturas: {len(release.a_verificar())} imagens verificadas")

    arvore = extrair(f"{referencia}@{digest}", pasta / "arvore")
    ficheiro_de_imagens = pasta / "imagens.json"
    ficheiro_de_imagens.write_text(json.dumps(release.imagens), encoding="utf-8")
    dono, tida = reserva.tomar(kubectl, reserva.INSTALACAO, "puxar", f"commit {release.commit[:12]}", agora(),
                              commit=release.commit)
    if dono is None:
        print(f"staging ficou reservado entretanto: {reserva.descrever(tida)}. Nada se instalou; tenta-se na corrida seguinte")
        return 0
    try:
        return _instalar(release, arvore, ficheiro_de_imagens, configuracao, gravar, correr, alertar, agora)
    finally:
        # Se não se conseguir, liberta-a a corrida seguinte.
        try:
            reserva.libertar(kubectl, dono, agora())
        except OSError as erro:
            print(f"erro: a reserva da instalação não se libertou: {erro}", file=sys.stderr)


def _instalar(release: Release, arvore: Path, ficheiro_de_imagens: Path, configuracao: Path,
              gravar: Callable[[dict[str, str]], bool], correr: Correr, alertar, agora) -> int:
    """Com a reserva tomada: do `em_curso` ao desfecho."""
    digest = release.digest
    # O que o passo 3 lê se este Pod morrer a meio: a primeira escrita do `release staging` vem a seguir.
    if not gravar({"digest": digest, "corrida": str(release.corrida), "commit": release.commit,
                   "staging": EM_CURSO, "smoke": "nao_correu"}):
        return 2
    # O código que corre é o da release, e não o deste *job*.
    ambiente = {**os.environ, "PYTHONPATH": str(arvore / "tools")}

    def na_arvore(*args: str) -> subprocess.CompletedProcess:
        feito = correr([sys.executable, "-m", "release", "--root", str(arvore), *args], ambiente=ambiente, pasta=arvore)
        sys.stdout.write(feito.stdout)
        sys.stderr.write(feito.stderr)
        return feito

    estado = estado_do_staging(na_arvore(
        "staging", "--ambiente", AMBIENTE, "--kubeconfig", str(configuracao), "--contexto", CONTEXTO,
        "--imagens", str(ficheiro_de_imagens), "--sem-objectos-do-cluster",
    ))
    estado_do_smoke = "nao_correu"
    if estado == "implantado":
        # shortcut: a guarda corre sem número de teste nem listas de produção, e aborta sempre;
        # rever quando houver o número de teste e as listas de produção (KAM-102).
        # KAM-344: o par de segredos que o `env.yaml` da árvore da *release* declara
        # (`kamba`, `stg`); um par em falta passa vazio e a guarda aborta.
        segredos = (smoke._env_yaml(arvore, AMBIENTE) or {}).get("segredos") or {}
        guarda = na_arvore(
            "smoke-guarda", "--ambiente", AMBIENTE, "--numero", "",
            "--projecto", str(segredos.get("projecto") or ""),
            "--configuracao", str(segredos.get("configuracao") or ""),
            "--graph-base", f"https://{smoke.ANFITRIAO_DA_META}",
        )
        # A guarda que passa ainda não é um *smoke*: sem ele, `inconclusivo`, nunca `verde`.
        estado_do_smoke = {0: smoke.INCONCLUSIVO, 1: "abortado"}.get(guarda.returncode, "erro")
    # O *pipeline* pára aqui: o gate 16 é do *workflow* de `prod`, que não existe.
    print(f"desfecho: staging {estado}, smoke {estado_do_smoke}; o gate 16 não corre (prod não existe)")

    falhou = not gravar({
        "digest": digest, "corrida": str(release.corrida), "commit": release.commit,
        "staging": estado, "smoke": estado_do_smoke,
    })
    if estado == "reversao_falhou":
        try:
            alertar(ALERTMANAGER, alerta(release.digest, release.commit, agora(), "a reversão automática falhou"))
            print("alerta reversao_falhou emitido")
        except OSError as erro:
            print(f"erro: o alerta reversao_falhou não chegou ao Alertmanager: {erro}", file=sys.stderr)
            falhou = True
    # Nunca 0 depois de tentar: sem o gate 16 e sem o *smoke*, nenhum deploy é verde.
    return 2 if falhou else 1
