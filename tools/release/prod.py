"""Instalar a producao, e repor a versao anterior, por um comando (KAM-574).

    python -m release --root .. prod instalar --kubeconfig F --contexto C --referencia ghcr.io/<dono>/kamba/release@sha256:<D>
        --versao vX.Y.Z [--sonda URL] [--reaplicar]
    python -m release --root .. prod repor --kubeconfig F --contexto C
    python -m release --root .. prod estado --kubeconfig F --contexto C

O `atendimento`, o `dar-acesso`, o `tirar-acesso` e o `acessos` estao no `atendimento.py` (KAM-590).

Corre na maquina de quem opera. Antes dele, uma vez por instalacao e sempre que um valor muda, corre o
`k3s_staging valores-de-prod`. **Nada disto liga nada**: o que esta desligado no compose de `prod` fica desligado.

## O que faz, por esta ordem

1. **O alvo.** O contexto vem num ficheiro proprio, e e o cluster que diz ser `prod` (`kube-system/kamba-ambiente`).
   Outro valor, ou nenhum, recusa sem escrever. O comando de `staging` recusa este da mesma maneira.
2. **A release.** Pelo *digest*, com a atestacao e a assinatura de cada imagem conferidas (as mesmas do `puxar`). Uma
   mais antiga do que a instalada recusa: para tras anda-se com o `repor`.
3. **As migracoes.** Compara as revisoes da versao instalada com as da nova. A base nao anda para tras, e por isso uma
   que tira o que a versao instalada ainda usa (`contract`) recusa, antes de escrever.
4. **A tranca** (`tranca.py`) e o registo: `em_curso`, com a versao de antes ao lado.
5. **A instalacao**, com o codigo **da release**: a base, as subscricoes, os servicos e as tarefas. Um servico que nao
   fica pronto reverte sozinho, com os moldes (`staging.implantar`, KAM-560).
6. **O desfecho.** Uma boa fica com a marca da versao: um ConfigMap imutavel `kamba-release-vX.Y.Z`, com o
   `release.lock`. Uma que reverte acende o alerta `release_revertida`, e uma que nao conseguiu, o `reversao_falhou`.

Repetir com a mesma release, os mesmos valores e tudo de pe nao escreve nada. Cortado a meio, repetir o comando acaba-o;
se essa repeticao falha, ja nao ha uma fotografia limpa para onde voltar, e reinstala-se a versao anterior inteira. O
mesmo quando a reversao nao chega: um servico que a versao nova trouxe, por exemplo, so sai com a anterior reposta.

Os Secrets nao sao versionados: um valor trocado pelo `valores-de-prod` fica o novo, tambem depois de uma reversao.

Codigos de saida: 0 = instalado, reposto, ou nada a mudar; 1 = recusado, ou reverteu; 2 = erro. So o 0 e verde.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import datetime as _dt
import functools
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import pagina_publica
from k3s_staging import aplicar, gerar, valores
from k3s_staging.ambiente import PROD

from . import atendimento, consola, imagem, migracoes, puxar, staging, tag, tranca

#: Quem assina: o *workflow* de release de `main`, como o `infra/k3s/release/puxar.yaml` o diz.
IDENTIDADE = "https://github.com/albinoJimy/kamba-plataforma/.github/workflows/release.yaml@refs/heads/main"
_REFERENCIA = re.compile(r"(?P<repositorio>[a-z0-9][a-z0-9.:/_-]*)@(?P<digest>sha256:[0-9a-f]{64})")

REGISTO = "kamba-release"
INSTALADO, EM_CURSO, A_REPOR, POR_ACABAR = "instalado", puxar.EM_CURSO, "a_repor", "por_acabar"
REPOSTO, REPOSICAO_FALHOU = "reposto", "reposicao_falhou"
#: Os estados em que o espaco pode estar misto: so se repete a mesma release, ou se repoe a anterior.
EM_ABERTO = (EM_CURSO, A_REPOR, "reversao_falhou")
#: O que identifica uma versao instalada.
DA_VERSAO = ("digest", "referencia", "corrida", "commit", "versao")
#: O codigo com que o processo de dentro diz que recusou antes da primeira escrita. Nenhum outro caminho o usa.
RECUSOU = 3
RUNBOOK = "https://github.com/albinoJimy/kamba-plataforma/blob/main/docs/runbooks/instalar-producao.md"

Recusado = aplicar.Recusado


# ------------------------------------------------------------- o cluster e o registo


def abrir(opcoes: argparse.Namespace, cluster_de: Callable[..., aplicar.Cluster] = aplicar.Cluster) -> aplicar.Cluster:
    """O cluster, ja conferido: e `prod`, e os valores estao la."""
    aplicar.exigir_ambiente(PROD.nome, dict(os.environ), PROD.nome)
    aplicar.exigir_ficheiro_proprio(opcoes.kubeconfig)
    cluster = cluster_de(opcoes.kubeconfig, opcoes.contexto, staging.ESPERA_S)
    cluster.amb = PROD
    aplicar.exigir_cluster_de(cluster, PROD.nome)
    return cluster


def versao_dos_valores(cluster: aplicar.Cluster) -> str:
    lida = cluster.exigir("get", "configmap", PROD.nomes_do_segredo, "--ignore-not-found", "-o",
                          "jsonpath={.data.versao}").strip()
    if not lida:
        raise Recusado("os valores de producao nao estao no cluster: corra antes o `k3s_staging valores-de-prod`")
    return lida


def _mapa(cluster: aplicar.Cluster, nome: str) -> dict[str, str]:
    lido = cluster.exigir("get", "configmap", nome, "--ignore-not-found", "-o", "json").strip()
    return (json.loads(lido).get("data") or {}) if lido else {}


def ler_registo(cluster: aplicar.Cluster) -> dict:
    """O registo da instalacao: a versao que la esta, e em `anterior` a de antes. Vazio num cluster novo."""
    dados = _mapa(cluster, REGISTO)
    return json.loads(dados["registo"]) if "registo" in dados else {}


def gravar(cluster: aplicar.Cluster, registo: Mapping) -> None:
    aplicar.Cluster.aplicar(cluster, [aplicar._configuracao(REGISTO, {
        "registo": json.dumps(registo, sort_keys=True), "hora": puxar._hora(puxar._agora()),
    }, PROD)])


def da_versao(registo: Mapping | None) -> dict | None:
    return {k: registo[k] for k in DA_VERSAO} if registo else None


def _numeros(versao: str) -> tuple[int, ...]:
    return tuple(int(n) for n in versao.removeprefix("v").split("."))


def nome_da_marca(versao: str) -> str:
    return f"{REGISTO}-{versao}"


def marcar(cluster: aplicar.Cluster, release: puxar.Release, versao: str) -> None:
    """A marca de uma instalacao boa (KAM-078, criterio 6). Imutavel: uma versao marca-se uma vez."""
    if _mapa(cluster, nome_da_marca(versao)):
        return
    marca = aplicar._configuracao(nome_da_marca(versao), {
        "digest": release.digest, "commit": release.commit, "corrida": str(release.corrida),
        "release.lock": release.lock.como_json(), "hora": puxar._hora(puxar._agora()),
    }, PROD) | {"immutable": True}
    cluster.exigir("create", "-f", "-", entrada=json.dumps(marca))


def avisar(cluster: aplicar.Cluster, nome: str, resumo: str, digest: str, aceso: bool = True) -> None:
    """O alerta, por dentro do Pod do Alertmanager: daqui nao ha caminho de rede ate ele. Nunca muda o desfecho."""
    agora = puxar._agora()
    fim = agora + puxar.DURACAO_DO_ALERTA if aceso else agora
    feito = cluster.tentar(
        "exec", "deployment/alertmanager", "--", "amtool", "--alertmanager.url=http://127.0.0.1:9093", "alert", "add",
        f"alertname={nome}", f"severity={'P1' if nome == 'reversao_falhou' else 'P2'}", "componente=release",
        "ambiente=prod", f"--annotation=resumo={resumo}", f"--annotation=digest={digest}",
        f"--annotation=runbook_url={RUNBOOK}",
        f"--start={puxar._hora(agora - _dt.timedelta(minutes=1))}", f"--end={puxar._hora(fim)}",
    )
    chegou = feito is not None and feito.returncode == 0
    if aceso or not chegou:
        print(f"alerta {nome}: {'aceso' if chegou and aceso else 'NAO chegou ao Alertmanager'}")


# ------------------------------------------------------------------------ a release


def conferir(referencia: str, assinatura: imagem.Assinatura, pasta: Path, correr: puxar.Correr) -> puxar.Release:
    """A release daquele *digest*, com a atestacao e todas as assinaturas conferidas."""
    partida = _REFERENCIA.fullmatch(referencia)
    if partida is None:
        raise Recusado("a --referencia e <repositorio>@sha256:<digest>: uma etiqueta muda de dono")
    # O mesmo material do `cosign verify`, trocando o verbo.
    verbo, *material = assinatura.comando(referencia)[1:]
    atestacao = correr(["cosign", f"{verbo}-attestation", "--type", puxar.TIPO, *material])
    if atestacao.returncode == 127:
        raise OSError(atestacao.stderr.strip() or "cosign ausente")
    if atestacao.returncode != 0:
        raise Recusado(f"a atestacao de {referencia} nao se verifica: {atestacao.stderr.strip()[-300:]}")
    digest, predicado = puxar.da_atestacao(atestacao.stdout)
    if digest != partida["digest"]:
        raise Recusado("a atestacao e de outra imagem")
    release = puxar.ler_release(digest, predicado, pasta)
    recusadas = [r for r in release.a_verificar() if correr(assinatura.comando(r)).returncode != 0]
    if recusadas:
        raise Recusado(f"{len(recusadas)} imagem(ns) sem assinatura desta identidade: " + ", ".join(recusadas))
    print(f"assinaturas: a da release e as de {len(release.a_verificar())} imagens conferidas, commit {release.commit}")
    return release


def _literais(ficheiro: Path) -> dict[str, object]:
    """Os nomes do modulo com um valor literal, sem o importar."""
    lidos: dict[str, object] = {}
    for no in ast.parse(ficheiro.read_bytes(), filename=ficheiro.name).body:
        alvos = no.targets if isinstance(no, ast.Assign) else [no.target] if isinstance(no, ast.AnnAssign) else []
        if isinstance(getattr(no, "value", None), ast.Constant):
            lidos |= {a.id: no.value.value for a in alvos if isinstance(a, ast.Name)}
    return lidos


#: O que uma `expand` nao pode fazer: a versao anterior ainda usa a coluna, a tabela ou o nome, ou escreve sem o valor.
_TIRA = re.compile(r"\bDROP\s+(COLUMN|TABLE)\b|\bRENAME\b|\bSET\s+NOT\s+NULL\b"
                   r"|\bop\s*\.\s*(drop_column|drop_table|rename_table|alter_column)\b", re.I)


def _que_tira(ficheiro: Path) -> str | None:
    """O que o `upgrade` tira, no texto dele e no das constantes do modulo que ele nomeia; `None` se nada se ve."""
    texto = ficheiro.read_text(encoding="utf-8")
    modulo = ast.parse(texto, filename=ficheiro.name)
    corpos = {n.name: n for n in modulo.body if isinstance(n, ast.FunctionDef)}
    corpos |= {a.id: n for n in modulo.body if isinstance(n, ast.Assign) for a in n.targets if isinstance(a, ast.Name)}
    por_ver, vistos = ["upgrade"], set()
    while por_ver:
        nome = por_ver.pop()
        if nome in vistos or nome not in corpos:
            continue
        vistos.add(nome)
        achado = _TIRA.search(ast.get_source_segment(texto, corpos[nome]) or "")
        if achado:
            return " ".join(achado[0].split())
        por_ver += [n.id for n in ast.walk(corpos[nome]) if isinstance(n, ast.Name)]
    return None


def _revisoes(arvore: Path) -> dict[str, Path]:
    return {f.name: f for f in sorted((arvore / migracoes.PASTA).glob("*.py"))}


def exigir_que_se_possa_voltar(instalada: Path, nova: Path) -> int:
    """Depois das migracoes da nova, a versao instalada tem de continuar a servir. Devolve quantas ha a mais.

    `expand` e `expand-only` so acrescentam, e uma que se veja a tirar recusa. Uma `contract` tira, e so passa se disser em `depois_de` a revisao a
    partir da qual ninguem usa o que ela tira, e a versao instalada ja a trouxer: e o «dois passos, em duas versoes»
    do `db/migrations/README.md`. Sem fase, ou sem `depois_de`, nao se sabe, e nao saber recusa.
    """
    antes, depois = _revisoes(instalada), _revisoes(nova)
    if not depois:
        raise Recusado("a release nao traz as revisoes da base: nao se sabe o que ela muda")
    if set(antes) - set(depois):
        raise Recusado("a release nao tem revisoes que a instalada tem: " + ", ".join(sorted(set(antes) - set(depois))))
    numeros = {n.partition("_")[0] for n in antes}
    queixas = []
    for nome in sorted(set(depois) - set(antes)):
        dados = _literais(depois[nome])
        fase, depois_de = dados.get("fase"), dados.get("depois_de")
        if fase not in migracoes.FASES:
            queixas.append(f"{nome} nao diz a fase")
        elif fase == "contract" and depois_de is None:
            queixas.append(f"{nome} tira da base, e nao diz `depois_de` que revisao")
        elif fase == "contract" and depois_de not in numeros:
            queixas.append(f"{nome} tira da base o que a versao instalada ainda usa (depois da {depois_de})")
        elif fase != "contract" and (tira := _que_tira(depois[nome])):
            queixas.append(f"{nome} diz `{fase}`, e faz `{tira}`")
    if queixas:
        raise Recusado("com esta release ja nao se voltava a versao instalada: " + "; ".join(queixas)
                       + ". Instale antes a versao do meio")
    return len(set(depois) - set(antes))


# ------------------------------------------------------- por dentro: o codigo da release


def _marca_da_base(cluster: aplicar.Cluster) -> dict[str, str]:
    return _mapa(cluster, gerar.MARCA)


class ClusterDeReposicao(aplicar.Cluster):
    """Puxa as imagens antes da primeira escrita: o no pode ja ter deitado fora as da versao anterior."""

    puxadas = False

    def aplicar(self, objectos: list[dict]) -> None:
        if not self.puxadas and self.imagens_da_release:
            self.puxadas = True
            try:
                segundos = staging.prepuxar(self, self.imagens_da_release, time.monotonic, time.sleep)
                print(f"pre-pull: {len(self.imagens_da_release)} imagens em {segundos:.0f} s")
            except staging.PrepullFalhou as erro:
                # Repor e a ultima saida: tenta-se na mesma, que as imagens podem estar no no.
                print(f"aviso: {erro}")
        super().aplicar(objectos)


def por_dentro(raiz: Path, opcoes: argparse.Namespace) -> int:
    """O que corre na arvore da release, chamado pelo `instalar` e pelo `repor`, e que so eles preparam.

    O registo do cluster tem de dizer que e esta release que esta a ser instalada ou reposta. Quem o chamar a mao
    recusa-se: sem as assinaturas, a tranca e o registo, ninguem sabia o que la ficou.
    """
    _morrer_com_quem_chamou()
    aplicar.exigir_ambiente(PROD.nome, dict(os.environ), PROD.nome)
    aplicar.exigir_ficheiro_proprio(opcoes.kubeconfig)
    configuracao = valores.Configuracao(raiz, amb=PROD)
    marca: dict[str, str] = {}
    abertos: list[aplicar.Cluster] = []

    def travar(cluster: aplicar.Cluster) -> None:
        registo = ler_registo(cluster)
        esperado = registo.get("anterior") if opcoes.repor else registo
        if (registo.get("estado") != (A_REPOR if opcoes.repor else EM_CURSO)
                or (esperado or {}).get("digest") != opcoes.digest):
            raise Recusado("o registo do cluster nao diz que e esta release: use o `prod instalar` ou o `prod repor`")
        abertos.append(cluster)
        marca.update(_marca_da_base(cluster))
        if opcoes.repor and not marca:
            # Um corte num passo da base deixou-a sem a marca, e sem ela nenhum Pod reinicia. A versao que se repoe nao
            # corre os passos, e a base so ganhou coisas: a marca volta antes dos servicos.
            aplicar.Cluster.aplicar(cluster, [aplicar._configuracao(gerar.MARCA, {"passos": "os de antes"}, PROD)])

    def correr(raiz: Path, opcoes: argparse.Namespace, cluster_de: Callable[..., aplicar.Cluster]) -> int:
        return aplicar.por_no_cluster(
            raiz, opcoes, cluster_de, configuracao, functools.partial(aplicar.exigir_da_release, raiz), travar,
            com_base=not opcoes.repor,
        )

    # KAM-593: diz o que a politica responde. Repor nunca pára por causa dela.
    try:
        politica, defeitos = pagina_publica.conferir(raiz)
    except pagina_publica.NaoSeLeu as erro:
        politica, defeitos = f"/privacidade: nao se conseguiu ler ({erro})", ["o texto da politica nao se le"]
    print("; ".join([politica, *defeitos]))
    if defeitos and not opcoes.repor:
        raise Recusado(f"a pagina da politica nao e a do texto aprovado: {defeitos[0]}")
    if opcoes.repor:
        registo: list[str] = []
        ok = correr(raiz, opcoes, ClusterDeReposicao) == 0
        ok = ok and _podar(raiz, abertos[0], registo) and staging.verificar(abertos[0], opcoes.sonda, registo)
        if ok:
            registo.append(consola.dizer(lambda: raiz, abertos[0]))
        desfecho = staging.Desfecho(REPOSTO if ok else REPOSICAO_FALHOU, registo)
    else:
        desfecho = staging.implantar(raiz, opcoes, correr)
        if desfecho.estado != "implantado" and marca:
            # Um passo da base que falha tira a marca, e a versao de antes ficava a correr sem poder reiniciar um Pod. A
            # base so ganhou coisas (`exigir_que_se_possa_voltar`): serve-lhe, e a marca volta com ela.
            try:
                aplicar.Cluster.aplicar(abertos[0], [aplicar._configuracao(gerar.MARCA, marca, PROD)])
            except (aplicar.Falhou, OSError, subprocess.SubprocessError):
                desfecho.registo.append("a marca da base nao se repos: nenhum Pod reinicia")
                desfecho = staging.Desfecho("reversao_falhou", desfecho.registo, desfecho.segundos_de_reversao)
    for linha in desfecho.registo:
        print(f"  - {linha}")
    print(desfecho.como_json())
    return 0 if desfecho.estado in ("implantado", REPOSTO) else 1


def _podar(raiz: Path, cluster: aplicar.Cluster, registo: list[str]) -> bool:
    """Ao repor, sai o que a versao reposta nao conhece: um servico novo ficava a correr contra ela."""
    from k3s_staging import lint

    conhecidos = {(o["kind"], o["metadata"]["name"]) for f in lint.ler(raiz, PROD).values() for o in f}
    for tipo in ("Deployment", "CronJob"):
        for objecto in json.loads(cluster.exigir("get", tipo.lower() + "s", "-o", "json"))["items"]:
            nome = objecto["metadata"]["name"]
            if (tipo, nome) not in conhecidos:
                registo.append(f"retirar {tipo.lower()}/{nome}, que esta versao nao tem")
                cluster.exigir("delete", tipo.lower(), nome, "--ignore-not-found")
    return True


def _morrer_com_quem_chamou() -> None:
    """O `prod instalar` segura a entrada deste processo; se ele morre, ela fecha, e ninguem fica a escrever sem tranca."""
    def esperar() -> None:
        # Do descritor, e nao do `sys.stdin`: a tranca dele, presa neste fio, rebentava a saida normal do Python.
        while os.read(0, 4096):
            pass
        if os.getpgrp() == os.getpid():
            os.killpg(0, signal.SIGKILL)  # com o `kubectl` que estiver a meio
        os._exit(1)

    threading.Thread(target=esperar, daemon=True).start()


# ------------------------------------------------------------------------ por fora


def na_arvore(arvore: Path, args: list[str], presa: tranca.Tranca) -> str:
    """Corre o codigo da release e devolve o estado que ele diz na ultima linha. A saida aparece enquanto corre."""
    ambiente = {**os.environ, "PYTHONPATH": str(arvore / "tools"), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    ultima = ""
    with subprocess.Popen(
        [sys.executable, "-m", "release", "--root", str(arvore), "prod", "por-dentro", *args],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        env=ambiente, cwd=arvore, start_new_session=True,
    ) as processo:
        def matar() -> None:
            # O grupo inteiro: morto so o Python, o `kubectl apply` dele acabava de escrever.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(processo.pid, signal.SIGKILL)

        presa.ao_perder = matar
        try:
            if presa.perdida:
                matar()
            for linha in processo.stdout:
                sys.stdout.write(linha)
                sys.stdout.flush()
                ultima = linha if linha.strip() else ultima
        except BaseException:
            matar()
            raise
        finally:
            presa.ao_perder = lambda: None
    try:
        dito = json.loads(ultima)
        estado = dito["estado"]
        presa.segundos_de_reversao = dito.get("segundos_de_reversao")
    except (ValueError, KeyError, TypeError):
        return "recusado" if processo.returncode == RECUSOU else "erro"
    # As duas coisas tem de concordar: um «implantado» com outro codigo nao e bom.
    return estado if (processo.returncode == 0) == (estado in ("implantado", REPOSTO)) else "erro"


class Operacao:
    """As pecas que o `instalar` e o `repor` partilham. O ensaio troca a assinatura; a linha de comandos nao."""

    def __init__(self, opcoes: argparse.Namespace, pasta: Path, assinatura: imagem.Assinatura | None = None,
                 correr: puxar.Correr = puxar.correr, extrair: Callable[[str, Path], Path] = puxar.extrair,
                 cluster_de: Callable[..., aplicar.Cluster] = aplicar.Cluster,
                 dentro: Callable[..., str] = na_arvore, sono: Callable[[float], None] | None = None) -> None:
        self.opcoes, self.pasta = opcoes, pasta
        self.assinatura = assinatura or imagem.Assinatura(identidade=IDENTIDADE, emissor=imagem.EMISSOR_DAS_ACTIONS)
        self.correr, self.extrair, self.dentro = correr, extrair, dentro
        self.cluster = abrir(opcoes, cluster_de)
        self.sono = {"sono": sono} if sono else {}
        self.arvores: dict[str, Path] = {}
        self.conferidas: dict[str, puxar.Release] = {}

    def conferir(self, referencia: str) -> puxar.Release:
        if referencia not in self.conferidas:
            self.conferidas[referencia] = conferir(referencia, self.assinatura, self.pasta, self.correr)
        return self.conferidas[referencia]

    def conferir_registada(self, versao: Mapping) -> puxar.Release:
        """Uma versao que se leu do cluster: a release assinada tem de dizer o mesmo que o registo e que a marca dela."""
        release = self.conferir(versao["referencia"])
        marca = _mapa(self.cluster, nome_da_marca(versao["versao"]))
        if ((release.digest, release.corrida, release.commit) != (versao["digest"], versao["corrida"], versao["commit"])
                or marca and marca.get("digest") != release.digest):
            raise Recusado(f"o registo da {versao['versao']} nao condiz com a release assinada: alguem lhe mexeu")
        return release

    def arvore(self, referencia: str) -> Path:
        if referencia not in self.arvores:
            self.arvores[referencia] = self.extrair(referencia, self.pasta / f"arvore-{len(self.arvores)}")
        return self.arvores[referencia]

    def trancar(self) -> tranca.Tranca:
        return tranca.Tranca(functools.partial(self.cluster.correr, tempo=tranca.PEDIDO_S), PROD.espaco, **self.sono)

    def exigir_o_mesmo_registo(self, lido: dict) -> None:
        if ler_registo(self.cluster) != lido:
            raise Recusado("o registo mudou enquanto se conferia: corra outra vez")

    def por(self, release: puxar.Release, referencia: str, presa: tranca.Tranca, repor: bool = False) -> str:
        imagens = self.pasta / f"imagens-{release.digest[7:19]}.json"
        imagens.write_text(json.dumps(release.imagens), encoding="utf-8")
        args = ["--kubeconfig", str(self.opcoes.kubeconfig.resolve()), "--contexto", self.opcoes.contexto,
                "--imagens", str(imagens), "--digest", release.digest, *(["--repor"] if repor else [])]
        if getattr(self.opcoes, "sonda", None):
            args += ["--sonda", self.opcoes.sonda]
        estado = self.dentro(self.arvore(referencia), args, presa)
        if presa.perdida:
            raise OSError("a tranca perdeu-se a meio (a rede?): nao se sabe o que ficou; repita o comando")
        return estado

    def reinstalar(self, alvo: Mapping, em_curso: Mapping, valores_de: str, presa: tranca.Tranca) -> int:
        """Poe a versao `alvo` inteira, sem tocar na base. O registo diz `a_repor` ate acabar."""
        estado = REPOSICAO_FALHOU
        try:
            release = self.conferir_registada(alvo)
            self.arvore(alvo["referencia"])
            gravar(self.cluster, {**em_curso, "estado": A_REPOR})
            estado = self.por(release, alvo["referencia"], presa, repor=True)
        finally:
            print(f"desfecho: {estado}, versao {alvo['versao']}")
            if estado != REPOSTO:
                avisar(self.cluster, "reversao_falhou", "A versao anterior nao ficou reposta em producao.", alvo["digest"])
        if estado != REPOSTO:
            return 1
        # Sem `anterior`: um segundo `repor` andava para a frente, para a versao que se acabou de tirar.
        gravar(self.cluster, {
            **alvo, "estado": INSTALADO, "valores": valores_de, "anterior": None,
            "ultima_tentativa": {"digest": em_curso["digest"], "estado": REPOSTO},
        })
        avisar(self.cluster, "reversao_falhou", "resolvido", alvo["digest"], aceso=False)
        return 0


def instalar(op: Operacao) -> int:
    opcoes, cluster = op.opcoes, op.cluster
    if not (opcoes.versao.startswith("v") and tag.SEMVER.match(opcoes.versao)):
        raise Recusado("a --versao tem a forma vX.Y.Z")
    valores_de = versao_dos_valores(cluster)
    antes = ler_registo(cluster)
    release = op.conferir(opcoes.referencia)
    nova = {"digest": release.digest, "referencia": opcoes.referencia, "corrida": release.corrida,
            "commit": release.commit, "versao": opcoes.versao}
    marca = _mapa(cluster, nome_da_marca(opcoes.versao))
    if marca and marca.get("digest") != release.digest:
        raise Recusado(f"a versao {opcoes.versao} ja e de outra release: escolha a seguinte")
    mesma = antes.get("digest") == release.digest
    aberto = antes.get("estado") in EM_ABERTO
    if mesma and antes["versao"] != opcoes.versao:
        raise Recusado(f"esta release e a {antes['versao']}, e nao a {opcoes.versao}")
    if (mesma and antes["estado"] == INSTALADO and antes["valores"] == valores_de and not opcoes.reaplicar
            and _marca_da_base(cluster) and staging.verificar(cluster, opcoes.sonda, [])):
        marcar(cluster, release, opcoes.versao)
        print(f"{opcoes.versao} ja esta instalada, com os mesmos valores e tudo de pe: nada a mudar")
        print(consola.dizer(lambda: op.arvore(opcoes.referencia), cluster))
        return 0
    if aberto and not mesma and antes.get("anterior"):
        raise Recusado(f"a instalacao da {antes['versao']} ficou a meio: repita-a, ou corra o `prod repor`")
    if antes and not mesma and release.corrida <= antes["corrida"]:
        raise Recusado(f"a corrida {release.corrida} nao e mais nova do que a {antes['corrida']}, que la esta: "
                       "para tras anda-se com o `prod repor`")
    # Uma primeira que nunca acabou nao gastou o numero dela.
    if antes and antes["estado"] != POR_ACABAR and not mesma and _numeros(opcoes.versao) <= _numeros(antes["versao"]):
        raise Recusado(f"a versao {opcoes.versao} nao vem depois da {antes['versao']}, que la esta")
    # A versao que ficou de pe por ultimo, e para onde se volta: a instalada, ou a de antes da que ficou a meio.
    # Numa reaplicacao da mesma, o «antes» continua a ser o dela.
    if not antes or antes["estado"] == POR_ACABAR or aberto or mesma:
        anterior = antes.get("anterior")
    else:
        anterior = da_versao(antes)
    base_de = anterior if (not mesma or aberto) else da_versao(antes)
    if base_de:
        op.conferir_registada(base_de)  # antes de a descarregar: quem escreve o registo nao escolhe o que aqui se abre
        a_mais = exigir_que_se_possa_voltar(op.arvore(base_de["referencia"]), op.arvore(opcoes.referencia))
        print(f"migracoes a mais: {a_mais}")
    with op.trancar() as presa:
        op.exigir_o_mesmo_registo(antes)
        em_curso = {**nova, "estado": EM_CURSO, "valores": valores_de, "anterior": anterior}
        # A mesma versao outra vez (um valor trocado): se falhar, a `anterior` e mais velha do que a que la estava.
        repetida = mesma and (antes["estado"] == INSTALADO or bool(antes.get("repetida")))
        gravar(cluster, em_curso | ({"repetida": True} if repetida else {}))
        estado = op.por(release, opcoes.referencia, presa)
        print(f"desfecho: {estado}, versao {opcoes.versao}")
        if estado == "implantado":
            gravar(cluster, {**em_curso, "estado": INSTALADO})
            marcar(cluster, release, opcoes.versao)
            for nome in ("reversao_falhou", "release_revertida"):
                avisar(cluster, nome, "resolvido", release.digest, aceso=False)
            print(f"marca: {nome_da_marca(opcoes.versao)}. No repositorio: git tag {opcoes.versao} {release.commit}")
            return 0
        if base_de is None:
            gravar(cluster, {**em_curso, "estado": POR_ACABAR})
            print("primeira instalacao por acabar: corrija a causa e repita o comando")
            return 1
        segundos = presa.segundos_de_reversao
        tentativa = {"digest": release.digest, "estado": estado} | ({"segundos_de_reversao": segundos} if segundos else {})
        if segundos and segundos > staging.PRAZO_DE_REVERSAO_S:
            print(f"aviso: a reversao levou {segundos:.0f} s, e o prazo e {staging.PRAZO_DE_REVERSAO_S} s")
        if not aberto and estado in ("revertido", "falhou_antes_dos_servicos", "prepull_falhou", "recusado"):
            # A fotografia era a de uma versao inteira: o que la esta e o que estava.
            gravar(cluster, {**antes, "ultima_tentativa": tentativa})
            avisar(cluster, "release_revertida", f"A {opcoes.versao} nao entrou em producao; continua a {base_de['versao']}.",
                   release.digest)
            return 1
        if anterior and not repetida:
            print(f"a reversao nao chegou ({estado}): reinstala-se a {anterior['versao']} inteira")
            feito = op.reinstalar(anterior, em_curso, valores_de, presa)
            if feito == 0:
                avisar(cluster, "release_revertida", f"A {opcoes.versao} nao entrou em producao; reposta a "
                       f"{anterior['versao']}.", release.digest)
            return 1
        gravar(cluster, {**em_curso, "estado": "reversao_falhou"} | ({"repetida": True} if repetida else {}))
        avisar(cluster, "reversao_falhou", "A reversao automatica em producao nao ficou pronta: corra o `prod repor`.",
               release.digest)
        return 1


def repor(op: Operacao) -> int:
    antes = ler_registo(op.cluster)
    alvo = antes.get("anterior")
    if not alvo:
        raise Recusado("nao ha uma versao anterior registada para repor")
    valores_de = versao_dos_valores(op.cluster)
    print(f"repoe-se a {alvo['versao']}, por cima da {antes['versao']} ({antes['estado']}); a base nao anda para tras")
    with op.trancar() as presa:
        op.exigir_o_mesmo_registo(antes)
        return op.reinstalar(alvo, antes, valores_de, presa)


def estado(cluster: aplicar.Cluster) -> int:
    registo = ler_registo(cluster)
    if not registo:
        print("producao: nada instalado")
        return 0
    print(f"producao: {registo['versao']} ({registo['estado']}), commit {registo['commit']}, {registo['digest']}")
    print(f"  valores: versao {registo['valores']}, no cluster a {versao_dos_valores(cluster)}")
    print(f"  anterior: {(registo.get('anterior') or {}).get('versao', 'nenhuma')}")
    if registo.get("ultima_tentativa"):
        ultima = registo["ultima_tentativa"]
        em = f" em {ultima['segundos_de_reversao']:.0f} s" if ultima.get("segundos_de_reversao") else ""
        print(f"  ultima tentativa: {ultima['estado']}{em}, {ultima['digest']}")
    por_dizer: list[str] = []
    staging.verificar(cluster, None, por_dizer)
    print("  " + ("; ".join(por_dizer) or "todos os servicos prontos"))
    return 0


def argumentos(analisador: argparse.ArgumentParser) -> None:
    accoes = analisador.add_subparsers(dest="accao", required=True, metavar="{instalar,repor,estado,atendimento,dar-acesso,tirar-acesso,acessos}")
    for nome, ajuda in (("instalar", "instala uma release assinada"), ("repor", "volta a versao anterior"),
                        ("estado", "o que la esta"), ("por-dentro", None),
                        ("atendimento", "prepara o Chatwoot de uma producao nova, uma vez"),
                        ("dar-acesso", "da a uma pessoa o atendimento de uma loja"),
                        ("tirar-acesso", "tira-lho"), ("acessos", "quem atende uma loja")):
        a = accoes.add_parser(nome, **({"help": ajuda} if ajuda else {}))
        a.add_argument("--kubeconfig", type=Path, required=True)
        a.add_argument("--contexto", required=True)
        if nome in atendimento.ACCOES:
            atendimento.argumentos(a, nome)
        if nome in ("instalar", "repor", "por-dentro"):
            a.add_argument("--sonda", help="um URL de fora, que tem de responder 200 no fim")
        if nome == "instalar":
            a.add_argument("--referencia", required=True, help="<repositorio>@sha256:<digest>")
            a.add_argument("--versao", required=True, help="vX.Y.Z")
            a.add_argument("--reaplicar", action="store_true", help="aplica mesmo que ja la esteja")
        if nome == "por-dentro":
            a.add_argument("--imagens", type=Path, required=True)
            a.add_argument("--digest", required=True)
            a.add_argument("--repor", action="store_true")
            a.set_defaults(espera=staging.ESPERA_S)


def comando(raiz: Path, opcoes: argparse.Namespace, **pecas) -> int:
    try:
        if opcoes.accao == "por-dentro":
            return por_dentro(raiz, opcoes)
        if opcoes.accao == "estado":
            return estado(abrir(opcoes, pecas.get("cluster_de", aplicar.Cluster)))
        if opcoes.accao in atendimento.ACCOES:
            return atendimento.ACCOES[opcoes.accao](abrir(opcoes, pecas.get("cluster_de", aplicar.Cluster)), opcoes)
        with tempfile.TemporaryDirectory(prefix="release-prod-") as pasta:
            op = Operacao(opcoes, Path(pasta), **pecas)
            return (instalar if opcoes.accao == "instalar" else repor)(op)
    except (Recusado, puxar.Recusado, tranca.Ocupada) as erro:
        print(f"RECUSADO: {erro}", file=sys.stderr)
        return RECUSOU if opcoes.accao == "por-dentro" else 1
    except aplicar.Falhou as erro:
        linhas = aplicar.redigir(erro.saida).strip().splitlines()
        print(f"erro: {erro}" + (f" ({linhas[-1][:200]})" if linhas else ""), file=sys.stderr)
        return 2
    except (OSError, subprocess.SubprocessError, tarfile.TarError) as erro:
        print(f"erro: {type(erro).__name__}: {str(erro)[:300]}", file=sys.stderr)
        return 2
