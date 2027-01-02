"""Os valores da pilha no cluster: os moldes que se versionam, e os segredos que nascem no no (KAM-294).

    python -m k3s_staging --root .. segredos --ambiente staging --ssh root@<no> --chave <ficheiro> --pais <XX>

Decisao reversivel da coordenacao de 2026-12-02: **os segredos internos de `staging` geram-se no proprio
no** e nunca passam por esta maquina. O comando manda ao no um guiao, pela entrada do `ssh`, e o guiao:

1. recusa um cluster que nao diga `staging` (`kube-system/kamba-ambiente`), e um pedido que nao o diga;
2. le o Secret `kamba-staging-valores`, se existir, e **guarda** o que la esta: uma segunda corrida nao
   muda nada, e as senhas da base continuam as que a base conhece;
3. gera o que falta, com a forma que o servico que o le exige;
4. deixa vazias as chaves de terceiros, a nao ser que venham do ambiente do no (a porta do Doppler:
   `doppler run -- python3 -`);
5. cifra os `cifrados` (KAM-296): o valor em claro vem do ambiente do no, pela mesma porta, e cifra-se
   **dentro do servico que o le**, com a KEK dele, pelo `kubectl exec` do proprio no; no Secret fica so o
   criptograma, e um criptograma que ja abre para o mesmo valor fica como esta;
6. escreve o Secret, e diz so nomes e contagens.

`--so NOME,NOME` (KAM-483) muda so essas chaves de terceiros, e nada mais: nem gera, nem cifra, nem actualiza as
outras, mesmo que o Doppler as tenha com outro valor. Recusa se uma delas nao vier, ou se o Secret ainda nao existir.

Do lado do cluster, cada servico monta um **molde** (um ConfigMap versionado, sem valores) e, do Secret,
so as chaves que o molde le. O lancador de `prod` carrega o molde; o molde le os valores dos ficheiros e
monta as variaveis como o compose as monta. Um `:?` do compose fica `:?` no molde: sem o valor, o arranque
recusa, e diz que variavel falta.
"""

from __future__ import annotations

import base64
import json
import re
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from compose_prod import segredos as segredos_de_prod
from env_dev import gerar as env_dev
from kamba_yaml import load_file

from . import fonte, versoes
from .ambiente import STAGING, Ambiente

CONFIGURACAO = STAGING.configuracao
SEGREDO = STAGING.segredo
#: Os nomes das chaves e uma versao que sobe quando um valor muda: tudo o que se le de fora do no.
#: Ler o Secret, mesmo so para os nomes, traz o objecto inteiro pela API (achado da revisao).
NOMES = STAGING.nomes_do_segredo
#: Onde os valores aparecem dentro do contentor, um ficheiro por chave.
PASTA = "/run/kamba/valores"
#: O `--pais` e um dado; o endereco publico le-o o guiao do `Ingress`.
COMO_DO_NO = {"entrada", "pais"}
#: O que a imagem ja traz gravado (KAM-446). O compose passa-o porque la quem instala o sabe; aqui o Secret ficava com
#: o commit do ultimo `segredos`, e o processo declarava-o por cima do da imagem. O molde nao lhe toca, e uma chave
#: antiga que continue no Secret nao chega ao Pod.
DA_IMAGEM = frozenset({"KAMBA_COMMIT_SHA"})

#: Os que o `segredos` gera e sem os quais a pilha se instala na mesma: as senhas da pagina dos gestores (KAM-653, KAM-654). O Pod que
#: as le arranca sem elas, e a pagina fica desligada. Os mesmos do `DO_BOOTSTRAP_SE_HOUVER`, e um ensaio compara-os.
OPCIONAIS = frozenset({"KAMBA_SECRET_" + "DB_GESTAO_PASSWORD", "KAMBA_SECRET_" + "DB_GESTAO_PORTEIRO_PASSWORD"})

#: As cadeias de ligacao do `kamba_batch` (as outras sao do papel que o nome diz, ou do `kamba_app`).
DO_BATCH = (
    "KAMBA_PUBLICADOR_DB_URL", "KAMBA_CONSUMIDOR_OPS_DB_URL", "KAMBA_LOTE_DB_URL", "KAMBA_GWY_CANAIS_DB_URL",
)
#: As do servico de pagamentos (KAM-288): o papel proprio dele (revisao `0097`) e o estreito
#: dos *callbacks* (`0029`). Ate aqui as duas caiam no `kamba_app`, e o *callback* em `staging`
#: nao corria com o papel estreito.
DO_PAY = {
    "KAMBA_PAY_DB_URL": "pay_encomendas",
    "KAMBA_PAY_HOOKS_DB_URL": "pay_hooks",
    "KAMBA_PAY_REEMBOLSOS_DB_URL": "pay",
}
#: O mapa e pelo nome que o compose interpola, e nao pelo que o contentor le: o `com-reembolsos`
#: le o seu `KAMBA_PAY_DB_URL` da `KAMBA_PAY_REEMBOLSOS_DB_URL`, como `kamba_pay` (KAM-404).

_INTERPOLACAO = re.compile(
    r"\$\$|\$\{(?P<nome>[A-Za-z_][A-Za-z0-9_]*)(?:(?P<op>:?[-?])(?P<resto>[^}]*))?\}"
)


def interpolados(modelo: str) -> list[tuple[str, str, str]]:
    """Cada nome que o compose interpola num valor, com o operador (`:?`, `:-` ou nenhum) e o que o segue."""
    return [(a["nome"], a["op"] or "", a["resto"] or "") for a in _INTERPOLACAO.finditer(modelo) if a.group(0) != "$$"]


#: O que um cifrado diz, e a forma de cada campo: o guiao poe-nos num comando do no.
_DO_CIFRADO = {
    # A variavel do ambiente do no com o valor em claro (a porta do Doppler).
    "de": re.compile(r"[A-Z][A-Z0-9_]*"),
    # O servico que o le e que tem a KEK: e la dentro que se cifra.
    "no": re.compile(r"[a-z][a-z0-9-]*"),
    # A pasta de onde o `@kamba/core-ts` se resolve nesse servico.
    "pasta": re.compile(r"/[A-Za-z0-9/_-]+"),
    # O tenant do contexto autenticado da cifra (`contextoDaCifra`).
    "tenant": re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
}


def _exigir_cifrado(nome: str, como: Mapping[str, str], configuracao: "Configuracao") -> None:
    if set(como) != set(_DO_CIFRADO):
        raise fonte.FormaDesconhecida(f"{CONFIGURACAO}: o cifrado `{nome}` pede {sorted(_DO_CIFRADO)}")
    for campo, forma_ in _DO_CIFRADO.items():
        if not forma_.fullmatch(como[campo]):
            raise fonte.FormaDesconhecida(f"{CONFIGURACAO}: o cifrado `{nome}` tem `{campo}` sem forma")
    outros = configuracao.terceiros | set(configuracao.valores) | set(configuracao.do_no) | set(configuracao.gerados)
    if nome in outros or como["de"] in outros:
        # Um cifrado que fosse tambem terceiro entrava em claro pelo ambiente do no.
        raise fonte.FormaDesconhecida(f"{CONFIGURACAO}: o cifrado `{nome}` esta noutra seccao")


class Configuracao:
    def __init__(self, raiz: Path, caminho: Path | None = None, amb: Ambiente = STAGING) -> None:
        dados = load_file(caminho or raiz / amb.configuracao)
        self.ambiente = amb
        self.valores: dict[str, str] = {str(k): str(v) for k, v in (dados.get("valores") or {}).items()}
        self.terceiros: set[str] = {str(x) for x in dados.get("terceiros") or []}
        self.do_no: dict[str, str] = {str(k): str(v) for k, v in (dados.get("do_no") or {}).items()}
        #: Os que o no gera e nenhum servico le, so um passo da base (o token do webhook do KAM-278).
        self.gerados: list[str] = [str(x) for x in dados.get("gerados") or []]
        #: So em `prod` (KAM-574): o que se le do cluster sem ler o Secret, e os que o compose tem por opcionais e
        #: sem os quais a pilha arranca e nao serve.
        self.publicos: set[str] = {str(x) for x in dados.get("publicos") or []}
        self.obrigatorios: set[str] = {str(x) for x in dados.get("obrigatorios") or []}
        #: Os que entram cifrados com a KEK da loja (KAM-296): nome -> {de, no, pasta, tenant}.
        cifrados = dados.get("cifrados") or {}
        if not isinstance(cifrados, dict) or not all(isinstance(c, dict) for c in cifrados.values()):
            raise fonte.FormaDesconhecida(f"{CONFIGURACAO}: `cifrados` e um mapa de nome para mapa")
        self.cifrados: dict[str, dict[str, str]] = {
            str(k): {str(c): str(v) for c, v in como.items()} for k, como in cifrados.items()
        }
        estranhos = set(self.do_no.values()) - COMO_DO_NO
        if estranhos:
            raise fonte.FormaDesconhecida(f"{CONFIGURACAO}: `do_no` com {sorted(estranhos)}")
        for nome, como in self.cifrados.items():
            _exigir_cifrado(nome, como, self)


def _papel(nome: str) -> str:
    if nome in DO_PAY:
        return DO_PAY[nome]
    return "resolver" if "RESOLVER" in nome else "identity" if "IDENTITY" in nome else (
        "batch" if nome in DO_BATCH else "app"
    )


def compostos(nome: str) -> str | None:
    """Uma cadeia de ligacao, montada da senha do papel: nunca um segredo a parte."""
    if not nome.endswith("_DB_URL"):
        return None
    papel = _papel(nome)
    senha = "KAMBA_SECRET_" + f"DB_{papel.upper()}_PASSWORD"
    return "postgresql://kamba_" + papel + ":${" + senha + ":?}@postgres:5432/${KAMBA_DB_NAME:?}"


def forma(nome: str) -> str:
    """A forma que o gerador do no usa: a mais estreita dos validadores que o leem."""
    if nome.endswith("LITELLM_MASTER_KEY"):
        # O LiteLLM so aceita chaves com o prefixo `sk-` (`infra/llm/chaves.py`).
        return "sk"
    escolhida = env_dev.forma(nome)
    for chave, objecto in (
        ("senha", env_dev.SENHA), ("versionada", env_dev.VERSIONADA), ("base64_32", env_dev.BASE64_32),
        ("opaco", env_dev.OPACO), ("longa", env_dev.LONGA), ("tls", env_dev.TLS),
    ):
        if escolhida is objecto:
            return chave
    # Sem forma declarada: hexadecimal, que vai num URL e entre aspas sem escapar (a da fila e assim).
    return "hex"


def _do_molde(servico: fonte.Servico) -> list[tuple[str, str]]:
    return sorted((chave, modelo) for chave, modelo in servico.do_deploy.items() if chave not in DA_IMAGEM)


class Classificacao:
    """Para cada nome que um molde le: de onde vem o valor."""

    def __init__(self, raiz: Path, servicos: Mapping[str, fonte.Servico], configuracao: Configuracao) -> None:
        from . import aplicar  # o que `prod` exige vale aqui (linha (v) do ADR-L013)

        self.configuracao = configuracao
        self.exigidas = {(s, v) for s, v in aplicar.exigidas_em_prod(raiz)}
        #: nome -> (tipo, argumento), so para os que vao ao Secret.
        self.base: dict[str, tuple[str, str]] = {}
        #: Os do cofre sem os quais algum servico ou passo nao arranca (KAM-574). So em `prod`.
        self.obrigatorios: set[str] = set(configuracao.obrigatorios)
        #: KAM-577: as chaves anteriores que algum servico le, fora da `base` porque o `segredos` nao as escreve.
        self.anteriores: set[str] = set()
        for servico in servicos.values():
            for chave, modelo in _do_molde(servico):
                for achado in _INTERPOLACAO.finditer(modelo):
                    if achado.group(0) != "$$":
                        self._classificar(achado["nome"], self._exigida(servico.nome, chave, achado))
        # E o que os passos da base pedem: as senhas de todos os papeis, mesmo os que nenhum
        # servico desta pilha usa (o `migrator`, o `audit`, os do pagamento, o de excepcao).
        passo = aplicar.preparar_staging(raiz)
        for nome in (*passo.DO_BOOTSTRAP, *passo.DO_ALEMBIC, *passo.DO_PAPEL, *configuracao.gerados):
            self._classificar(nome, True)
        # KAM-652: a senha da pagina dos gestores. Sem ela instala-se na mesma, e a pagina fica desligada.
        for nome in passo.DO_BOOTSTRAP_SE_HOUVER:
            self._classificar(nome, False)
        # Um cifrado que o servico dele nao le era um criptograma que ninguem abre (KAM-296).
        for nome, como in configuracao.cifrados.items():
            servico = servicos.get(como["no"])
            if servico is None or nome not in servico.do_deploy:
                raise fonte.FormaDesconhecida(f"{CONFIGURACAO}: o `{como['no']}` nao le o cifrado `{nome}`")

    def _exigida(self, servico: str, chave: str, achado: re.Match) -> bool:
        return (achado["op"] or "").endswith("?") or (servico, chave) in self.exigidas

    def _classificar(self, nome: str, exigida: bool) -> None:
        c = self.configuracao
        # Um valor do no vai ao Secret mesmo que o compose o tenha por opcional: o
        # `KAMBA_STORAGE_ENDPOINT_PUBLICO` (KAM-255) e `:-` no compose, e sem ele o painel fecha.
        if nome in c.valores:
            return
        if c.ambiente.tudo_do_cofre:
            self._do_cofre(nome, exigida)
            return
        if (
            not exigida and nome not in c.terceiros and nome not in c.cifrados and nome not in c.do_no
        ):
            if c.ambiente.vem_das_trocas(nome):
                self.anteriores.add(nome)
            return
        composto = compostos(nome)
        if composto is not None:
            for dentro in _INTERPOLACAO.finditer(composto):
                self._classificar(dentro["nome"], True)
        elif nome in c.terceiros:
            self.base[nome] = ("terceiro", "")
        elif nome in c.cifrados:
            self.base[nome] = ("cifrado", c.cifrados[nome]["no"])
        elif nome in c.do_no:
            self.base[nome] = ("do_no", c.do_no[nome])
        else:
            self.base[nome] = ("gerado", forma(nome))

    def _do_cofre(self, nome: str, exigida: bool) -> None:
        """Em `prod` nada se gera no no: o cofre da tudo, e o que e opcional vai vazio (ADR-L002 §10).

        Uma cadeia de ligacao opcional nao se monta da senha: montada, ligava sempre o que o compose
        deixa desligado ate alguem a dar.
        """
        composto = compostos(nome) if exigida else None
        if composto is None:
            self.base[nome] = ("cofre", "")
            if exigida:
                self.obrigatorios.add(nome)
            return
        for dentro in _INTERPOLACAO.finditer(composto):
            self._classificar(dentro["nome"], True)


def _aspas(texto: str) -> str:
    """Um literal dentro de aspas duplas do `sh`."""
    return re.sub(r'([\\"`$])', r"\\\1", texto)


def _converter(modelo: str, classificacao: Classificacao, exigida: bool, lidos: set[str]) -> str:
    """O texto do compose como o `sh` o expande, dentro de aspas duplas."""
    partes: list[str] = []
    fim = 0
    c = classificacao.configuracao
    for achado in _INTERPOLACAO.finditer(modelo):
        partes.append(_literal(modelo[fim:achado.start()], modelo))
        fim = achado.end()
        if achado.group(0) == "$$":
            partes.append("\\$")
            continue
        nome, op, resto = achado["nome"], achado["op"] or "", achado["resto"] or ""
        if "$" in resto:
            raise fonte.FormaDesconhecida(f"uma interpolacao dentro de outra, que o molde nao segue: `{modelo}`")
        if nome in c.valores:
            partes.append(_aspas(c.valores[nome]))
            continue
        if nome in classificacao.base or nome in classificacao.anteriores or nome in OPCIONAIS:
            lidos.add(nome)
        if (op.endswith("?") or exigida) and (nome in classificacao.base or compostos(nome) is not None):
            # A mensagem do compose nao vai: o `sh` ja diz o nome que falta.
            partes.append("${" + nome + ":?}")
        elif op in (":-", "-"):
            partes.append("${" + nome + op + _aspas(resto) + "}")
        else:
            partes.append("${" + nome + "}")
    partes.append(_literal(modelo[fim:], modelo))
    return "".join(partes)


def _literal(texto: str, modelo: str) -> str:
    """Um pedaco sem interpolacao. Um `$` que sobre e uma forma que nao se traduziu: levanta."""
    if "$" in texto:
        raise fonte.FormaDesconhecida(f"um `$` que o molde nao sabe traduzir em `{modelo}`")
    return _aspas(texto)


def molde(servico: fonte.Servico, classificacao: Classificacao) -> tuple[str, list[str]]:
    """(o texto que o lancador carrega, as chaves do Secret que ele le)."""
    lidos: set[str] = set()
    corpo: list[str] = []
    c = classificacao.configuracao
    for chave, modelo in _do_molde(servico):
        exigida = (servico.nome, chave) in classificacao.exigidas
        corpo.append(f'{chave}="{_converter(modelo, classificacao, exigida, lidos)}"')
    # As cadeias de ligacao montam-se antes de quem as usa, da senha do papel.
    montados: dict[str, str] = {}
    for linha in corpo:
        for nome in re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*):\?\}", linha):
            composto = compostos(nome)
            if composto is not None and nome not in montados:
                montados[nome] = _converter(composto, classificacao, True, lidos)
    cabeca = [
        "# Gerado por `python -m k3s_staging gerar` (KAM-294): o molde do lancador, sem nenhum valor.",
        f"# Os valores leem-se de {PASTA}, um ficheiro por chave, do Secret `{c.ambiente.segredo}`.",
    ]
    # Uma chave anterior so existe a meio de uma troca (KAM-577): sem ficheiro, fica por definir.
    leituras = [("[ ! -r %s ] || " % f"{PASTA}/{n}" if c.ambiente.vem_das_trocas(n) or n in OPCIONAIS else "")
                + f"IFS= read -r {n} < {PASTA}/{n} || :" for n in sorted(lidos)]
    sobra = sorted((lidos | set(montados)) - set(servico.do_deploy))
    fecho = [f"unset {' '.join(sobra)}"] if sobra else []
    linhas = [*cabeca, *leituras, *(f'{n}="{t}"' for n, t in montados.items()), *corpo, *fecho]
    return "\n".join(linhas) + "\n", sorted(lidos)


# ---------------------------------------------------------------- o no

#: KAM-296: o que corre dentro do servico que le um cifrado, com o ambiente dele (a KEK incluida). Pela
#: entrada, `{token, actual}`; pela saida, so `{criptograma, origem}` ou `{erro}`, com o nome do erro e
#: nunca a mensagem. Um criptograma da versao actual da KEK que ja abre para o mesmo valor fica: uma segunda
#: corrida nao muda nada. A cifra e a do KAM-016 (`onboarding/cifra.ts`), pela versao actual da KEK com `kid`
#: estavel; um criptograma da versao anterior re-cifra-se (achado da revisao adversarial).
CIFRAR = """
let r;
try {
  const o = await import('@kamba/core-ts/onboarding');
  const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
  let texto = '';
  for await (const pedaco of process.stdin) texto += pedaco;
  const { token, actual } = JSON.parse(texto);
  const [tenant] = process.argv.slice(1);
  const cofre = new EnvSecretProvider({ ambiente: 'staging' });
  const kids = await cofre.versions(o.REF_DA_KEK);
  const anel = await cofre.getRing(o.REF_DA_KEK);
  let abre = false;
  // So fica um criptograma da versao actual da KEK: um da anterior re-cifra-se, para a anterior poder sair.
  if (actual) {
    try {
      abre = o.kidDoCriptograma(actual) === kids[0]
        && o.decifrarToken(o.anelDaKek(anel, kids), tenant, actual) === token;
    } catch {
      abre = false;
    }
  }
  if (abre) {
    r = { criptograma: actual, origem: 'mantido' };
  } else {
    const kek = o.kekParaCifrar(kids[0], anel[0]);
    r = { criptograma: o.cifrarToken(kek.chave, kek.kid, tenant, token), origem: 'cifrado' };
  }
} catch (e) {
  r = { erro: (e && e.name) || 'Error' };
  process.exitCode = 1;
}
process.stdout.write(JSON.stringify(r));
"""


#: O guiao que corre no no, em Python 3.8, e so com a biblioteca padrao. Nao imprime valores.
GUIAO = r'''
import base64, json, os, re, secrets, subprocess, sys, tempfile

ESPEC = json.loads(base64.b64decode("@ESPEC@").decode())


def kubectl(*args, entrada=None, tempo=None):
    try:
        return subprocess.run(
            ESPEC["kubectl"] + list(args), input=entrada, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True, timeout=tempo,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", "")


def sair(codigo, mensagem):
    print("segredos: " + mensagem, file=sys.stderr)
    sys.exit(codigo)


if ESPEC["ambiente"] != "staging":
    sair(2, "o ambiente `%s` nao se aplica aqui: so `staging`" % ESPEC["ambiente"])
marca = kubectl("-n", "kube-system", "get", "configmap", "kamba-ambiente", "--ignore-not-found",
                "-o", "jsonpath={.data.ambiente}")
if marca.returncode != 0 or marca.stdout.strip() != "staging":
    sair(2, "o cluster diz ser `%s` (kube-system/kamba-ambiente): so `staging`" % (marca.stdout.strip() or "nenhum"))

espaco = kubectl("apply", "--server-side", "--field-manager", "kamba-staging", "-f", "-",
                 entrada=json.dumps(ESPEC["espaco"]))
if espaco.returncode != 0:
    sair(1, "o espaco nao se criou")
lido = kubectl("-n", ESPEC["espaco"]["metadata"]["name"], "get", "secret", ESPEC["segredo"],
               "--ignore-not-found", "-o", "json")
if lido.returncode != 0:
    sair(1, "o Secret nao se leu")
actuais, versao_lida = {}, None
if lido.stdout.strip():
    versao_lida = json.loads(lido.stdout).get("metadata", {}).get("resourceVersion")
    for chave, valor in (json.loads(lido.stdout).get("data") or {}).items():
        actuais[chave] = base64.b64decode(valor).decode()

@SUBIR@

def b64(octetos):
    return base64.b64encode(secrets.token_bytes(octetos)).decode()


def misto(gerar):
    # Com letras e algarismos: um `token_urlsafe(24)` sai sem algarismos em ~0,4% das vezes, e
    # o registo redigido do `aplicar` tapa so o que tem os dois (achado da revisao).
    while True:
        valor = gerar()
        if any(c.isdigit() for c in valor) and any(c.isalpha() for c in valor):
            return valor


def tls():
    # KAM-257: o certificado do gRPC do `seaweedfs`, pelo `openssl` do no, com os argumentos do
    # `tools/env_dev` (`OPENSSL_DO_GRPC`). Sem `openssl`, ou se falhar, nao se escreve nada.
    pasta = tempfile.mkdtemp()
    try:
        chave, certificado = os.path.join(pasta, "chave.pem"), os.path.join(pasta, "certificado.pem")
        feito = subprocess.run(["openssl"] + ESPEC["openssl"] + ["-keyout", chave, "-out", certificado],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if feito.returncode != 0:
            sair(1, "o `openssl` do no nao gerou o certificado do gRPC do armazenamento")
        with open(certificado, "rb") as c, open(chave, "rb") as k:
            return base64.b64encode(c.read() + k.read()).decode()
    except OSError:
        sair(1, "o certificado do gRPC do armazenamento gera-se com o `openssl`, e o no nao o tem")
    finally:
        for nome in os.listdir(pasta):
            os.remove(os.path.join(pasta, nome))
        os.rmdir(pasta)


GERAR = {
    "senha": lambda: misto(lambda: secrets.token_urlsafe(24)),
    "opaco": lambda: misto(lambda: secrets.token_urlsafe(32)),
    "versionada": lambda: "stg1:" + b64(32),
    "base64_32": lambda: misto(lambda: b64(32)),
    "longa": lambda: misto(lambda: secrets.token_urlsafe(48)),
    "hex": lambda: misto(lambda: secrets.token_hex(32)),
    "sk": lambda: "sk-" + misto(lambda: secrets.token_hex(32)),
    "tls": tls,
}


def do_no(como):
    if como == "entrada":
        # O Service da instalacao de hoje, e o Ingress da de antes do KAM-581 (os dois pedidos do `aplicar`).
        for pedido in ESPEC["nome_publico"]:
            lida = kubectl("-n", ESPEC["espaco"]["metadata"]["name"], *pedido)
            if lida.returncode != 0:
                sair(1, "a entrada nao se leu")
            nome = lida.stdout.strip()
            if nome:
                break
        if nome and not re.fullmatch(ESPEC["forma_do_nome"], nome):
            sair(1, "o nome publico nao tem forma de nome")
        return "https://" + nome if nome else ""
    return ESPEC["dados"].get(como, "")


# KAM-296: o `sh -c` do servico; a pasta e o tenant vao em argumento, e o valor pela entrada.
NA_PASTA = 'cd "$1" && shift && exec node --input-type=module -e "$0" "$@"'
CRIPTOGRAMA = re.compile(r"^[A-Za-z0-9+/]{16,}={0,2}$")


def criptograma_valido(texto, dado):
    # O formato do `cifra.ts`: versao(1) | comprimento do kid(1) | kid | IV(12) | etiqueta(16) | cifra. Um valor
    # em claro com forma de base64 (um token da Meta) nao passa: e a ultima porta antes do Secret.
    if not CRIPTOGRAMA.match(texto) or dado in texto:
        return False
    try:
        octetos = base64.b64decode(texto, validate=True)
    except ValueError:
        return False
    return len(octetos) > 2 and octetos[0] == 1 and octetos[1] > 0 and len(octetos) > 2 + octetos[1] + 28


def cifrar(como, actual):
    """(o valor que fica, o que aconteceu). O valor em claro so vai pela entrada do `exec`."""
    dado = os.environ.get(como["de"], "").strip()
    if not dado:
        return actual, None
    feito = kubectl("-n", ESPEC["espaco"]["metadata"]["name"], "exec", "-i", "deployment/" + como["no"],
                    "-c", como["no"], "--", *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA, ESPEC["cifrar"],
                    como["pasta"], como["tenant"]]), entrada=json.dumps({"token": dado, "actual": actual}), tempo=180)
    # O erro do `exec` nao se repete: so o nome do erro que o servico deu, ou o codigo.
    try:
        r = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        r = {}
    r = r if isinstance(r, dict) else {}
    criptograma = r.get("criptograma") or ""
    if feito.returncode != 0 or r.get("origem") not in ("cifrado", "mantido") or not criptograma_valido(criptograma, dado):
        erro = r.get("erro")
        if not isinstance(erro, str) or not re.match(r"^[A-Za-z]{1,40}$", erro):
            erro = "codigo %d" % feito.returncode
        return actual, "o `%s` nao o cifrou (%s)" % (como["no"], erro)
    return criptograma, r["origem"]


valores, contas, por_preencher = {}, {"geradas": 0, "mantidas": 0}, []
cifrados, por_cifrar = [], []
so = ESPEC["so"]
if so:
    if not actuais:
        sair(2, "com `--so`, o Secret tem de existir ja")
    de = {n: ESPEC["cifrados"].get(n, {}).get("de", n) for n in so}
    em_falta = [de[n] for n in so if not os.environ.get(de[n], "").strip()]
    if em_falta:
        sair(2, "nao vieram do ambiente do no: " + ", ".join(em_falta))
    valores = dict(actuais)
    for nome in so:
        if nome in ESPEC["cifrados"]:
            valores[nome], feito = cifrar(ESPEC["cifrados"][nome], actuais.get(nome, ""))
            (cifrados if feito in ("cifrado", "mantido") else por_cifrar).append("%s: %s" % (nome, feito))
        else:
            valores[nome] = os.environ[nome]
    contas["mantidas"] = len(set(actuais) - set(so))
    por_preencher = sorted(n for n in valores if not valores[n])
    print("segredos: mudam: " + (", ".join(n for n in so if actuais.get(n) != valores[n]) or "nenhuma"))
for nome, (tipo, argumento) in ([] if so else sorted(ESPEC["nomes"].items())):
    if tipo == "gerado":
        if actuais.get(nome):
            valores[nome] = actuais[nome]
            contas["mantidas"] += 1
        else:
            valores[nome] = GERAR[argumento]()
            contas["geradas"] += 1
    elif tipo == "terceiro":
        valores[nome] = os.environ.get(nome) or actuais.get(nome, "")
    elif tipo == "cifrado":
        valores[nome], feito = cifrar(ESPEC["cifrados"][nome], actuais.get(nome, ""))
        if feito in ("cifrado", "mantido"):
            cifrados.append("%s %s" % (nome, feito))
        elif feito:
            por_cifrar.append("%s: %s" % (nome, feito))
    else:
        # Um valor do no que hoje nao se le (a entrada a meio de uma reinstalacao) nao apaga o de ontem.
        valores[nome] = do_no(argumento) or actuais.get(nome, "")
    if not valores[nome]:
        por_preencher.append(nome)

objecto = {
    "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
    "metadata": {"name": ESPEC["segredo"], "namespace": ESPEC["espaco"]["metadata"]["name"]},
    "data": {n: base64.b64encode(v.encode()).decode() for n, v in valores.items()},
}
if versao_lida:
    # KAM-577: uma troca que la escreva entretanto ganha. Sem isto, este comando repunha a chave de antes dela.
    objecto["metadata"]["resourceVersion"] = versao_lida

# O que se le de fora: os nomes, e a versao de cada chave, que sobe quando o valor muda (KAM-610). Os Pods trocam-se
# por ela, e nenhum valor sai do no para se saber que mudou.
espaco_nome = ESPEC["espaco"]["metadata"]["name"]
mudaram = sorted(n for n in set(valores) | set(actuais) if valores.get(n) != actuais.get(n))
if mudaram and mudar_os_nomes(espaco_nome, ESPEC["nomes_cm"], lambda d: dict(d, **subir_as_versoes(d, mudaram, valores))) is None:
    # Antes dos valores: se o comando cair entre os dois, a repeticao ja nao via mudanca, e quem le a chave ficava com a antiga.
    sair(1, "a versao dos valores nao subiu, e nenhum valor mudou; repita")
escrito = kubectl("apply", "--server-side", "--field-manager", "kamba-staging", "-f", "-",
                  entrada=json.dumps(objecto))
if escrito.returncode != 0:
    sair(1, "o Secret nao se escreveu, ou mudou entretanto por outro comando; repita")
escritos = mudar_os_nomes(espaco_nome, ESPEC["nomes_cm"],
                          lambda d: dict(subir_as_versoes(d, [], valores), nomes=" ".join(sorted(valores))))
if escritos is None:
    sair(1, "os nomes nao se escreveram; repita")
print("segredos: %d chaves, %d geradas e %d mantidas; versao %d" % (
    len(valores), contas["geradas"], contas["mantidas"], int(escritos["versao"])))
print("segredos: por preencher: " + (", ".join(por_preencher) or "nenhuma"))
if cifrados:
    print("segredos: cifrados: " + ", ".join(cifrados))
if por_cifrar:
    # O resto ficou escrito; o que se deu em claro e nao se cifrou nao fica, nem em claro.
    sair(1, "por cifrar: " + "; ".join(por_cifrar) + ". Com o servico a correr (o `aplicar`), corra o "
         "`segredos` outra vez")
'''.replace("@SUBIR@", versoes.SUBIR)


def guiao(classificacao: Classificacao, ambiente: str, dados: Mapping[str, str], kubectl: list[str],
          so: Sequence[str] = ()) -> str:
    from . import aplicar, gerar

    if fora := sorted(n for n in so if classificacao.base.get(n, ("",))[0] not in ("terceiro", "cifrado")):
        raise aplicar.Recusado("segredos: `--so` leva so o que vem de fora, e isto nao vem: " + ", ".join(fora))

    especificacao = {
        "ambiente": ambiente,
        "kubectl": kubectl,
        "segredo": SEGREDO,
        "nomes_cm": NOMES,
        "espaco": gerar.espaco(),
        "nome_publico": [list(aplicar.LER_O_NOME), list(aplicar.LER_O_NOME_ANTIGO)],
        "forma_do_nome": aplicar._NOME_PUBLICO.pattern,
        "dados": dict(dados),
        "so": sorted(set(so)),
        "nomes": {n: list(t) for n, t in sorted({**{n: ("gerado", forma(n)) for n in OPCIONAIS}, **classificacao.base}.items())},
        # KAM-296: os cifrados, o codigo que cifra no servico, e o lancador que lhe da o ambiente.
        "cifrados": {n: classificacao.configuracao.cifrados[n] for n, (t, _) in classificacao.base.items()
                     if t == "cifrado"},
        "cifrar": CIFRAR,
        "lancador": list(fonte.LANCADOR),
        # KAM-257: os argumentos do `openssl req` para o certificado do gRPC do armazenamento.
        "openssl": list(env_dev.OPENSSL_DO_GRPC),
    }
    # Em base64: o texto da especificacao nao se mistura com o do guiao.
    codificada = base64.b64encode(json.dumps(especificacao).encode()).decode()
    return GUIAO.replace("@ESPEC@", codificada)


#: Os codigos com que nao se sabe se o guiao acabou no no: passou do tempo aqui, ou o `ssh` caiu (KAM-468).
TEMPO_ESGOTADO = 124
SEM_FIM_SABIDO = (TEMPO_ESGOTADO, 255)


def correr_no_no(transporte: list[str], texto: str, tempo: float = 600, em_directo: bool = False) -> int:
    """Manda o guiao pela entrada. O que volta sao nomes e contagens; um erro do `ssh` passa redigido.

    `em_directo`: a saida aparece linha a linha, para uma medicao que espera muito tempo (KAM-459).
    """
    from .aplicar import Recusado, redigir

    if transporte == DAQUI:
        if parado():
            raise Recusado("o servidor mandou parar")
        return _correr_aqui(texto, tempo, em_directo)
    try:
        r = subprocess.run(
            transporte, input=texto, stdout=None if em_directo else subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", timeout=tempo,
        )
    except subprocess.TimeoutExpired:
        print("segredos: o no nao respondeu a tempo", file=sys.stderr)
        return TEMPO_ESGOTADO
    _dizer(r.stdout, r.stderr, redigir)
    return r.returncode


def _dizer(saida: str | None, erros: str, redigir) -> None:
    sys.stdout.write(saida or "")
    linhas = [x for x in erros.splitlines() if x.strip() and "post-quantum" not in x]
    sys.stderr.write("".join(redigir(x)[:300] + "\n" for x in linhas[-15:]))


#: O destino de quem ja esta no servidor: o guiao corre aqui, sem `ssh` (o *job* `medir`, KAM-608).
AQUI = "aqui"
#: Um `SIGTERM` tem de chegar ao guiao como uma saida, para ele repor o que mudou: sem isto o Python morre sem `finally`.
#: So o primeiro conta: outro a meio da reposicao cortava-a.
_LANCADOR = """import signal, sys
def _parar(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    sys.exit(143)
signal.signal(signal.SIGTERM, _parar)
exec(compile(sys.stdin.read(), "<guiao>", "exec"), {"__name__": "__main__"})
"""
DAQUI = [sys.executable, "-c", _LANCADOR]
#: *Proposta*: quanto se espera que um guiao mandado parar acabe de repor. O Pod da mais do que isto (`medir.yaml`).
ESPERA_DA_REPOSICAO_S = 480
_parado = False


def parado() -> bool:
    return _parado


def esperar_pelo_guiao() -> None:
    """Quem esta acima de um guiao que corre aqui nao morre com o `SIGTERM`: toma nota, e espera que ele reponha."""
    def nota(*_: object) -> None:
        global _parado
        _parado = True

    signal.signal(signal.SIGTERM, nota)


def _correr_aqui(texto: str, tempo: float, em_directo: bool) -> int:
    """Por `ssh`, um guiao que passa do tempo continua no no e acaba de repor. Aqui era morto: manda-se parar, e espera-se."""
    from .aplicar import redigir

    codigo = None
    with subprocess.Popen(DAQUI, stdin=subprocess.PIPE, stdout=None if em_directo else subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace") as processo:
        try:
            saida, erros = processo.communicate(texto, timeout=tempo)
        except subprocess.TimeoutExpired:
            print("segredos: o guiao passou do tempo", file=sys.stderr)
            codigo = TEMPO_ESGOTADO
            processo.terminate()
            try:
                saida, erros = processo.communicate(timeout=ESPERA_DA_REPOSICAO_S)
            except subprocess.TimeoutExpired:
                processo.kill()
                saida, erros = processo.communicate()
    _dizer(saida, erros, redigir)
    return processo.returncode if codigo is None else codigo


def transporte_ssh(destino: str, chave: Path, doppler: bool = False, conhecido: bool = False) -> list[str]:
    """`conhecido`: so um servidor cuja chave ja esta no `known_hosts`, diga o que disser o `~/.ssh/config` (KAM-574)."""
    if destino == AQUI and not doppler and not conhecido:
        return DAQUI
    if destino.startswith("-"):
        from .aplicar import Recusado

        raise Recusado("o destino do ssh nao comeca por `-`")
    # Com o Doppler, as chaves de terceiros chegam ao guiao pelo ambiente do no.
    remoto = "doppler run -- python3 -" if doppler else "python3 -"
    return ["ssh", "-i", str(chave), "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30",
            *(["-o", "StrictHostKeyChecking=yes"] if conhecido else []), destino, remoto]


def comando(raiz: Path, opcoes, servicos: Mapping[str, fonte.Servico] | None = None,
            transporte: list[str] | None = None) -> int:
    from . import aplicar

    aplicar.exigir_staging(opcoes.ambiente, {})
    servicos = servicos if servicos is not None else fonte.ler(raiz)
    classificacao = Classificacao(raiz, servicos, Configuracao(raiz, getattr(opcoes, "configuracao", None)))
    dados = {"pais": opcoes.pais}
    if transporte is None:
        transporte = transporte_ssh(opcoes.ssh, opcoes.chave, getattr(opcoes, "doppler", False))
    # `--so` vazio (uma variavel por preencher) recusa: correr sem ele mudava o resto.
    pedido = getattr(opcoes, "so", None)
    so = [n for n in re.split(r"[\s,]+", pedido or "") if n]
    if pedido is not None and not so:
        raise aplicar.Recusado("segredos: `--so` sem nenhum nome")
    print(f"segredos: {len(classificacao.base)} chaves no Secret `{SEGREDO}`")
    return correr_no_no(transporte, guiao(classificacao, opcoes.ambiente, dados, ["k3s", "kubectl"], so))


def argumentos(analisador) -> None:
    analisador.add_argument("--ambiente", required=True)
    analisador.add_argument("--ssh", required=True, help="o destino do ssh; nao se versiona")
    analisador.add_argument("--chave", type=Path, required=True)
    analisador.add_argument("--pais", required=True, help="o pais do armazenamento (ADR-008)")
    analisador.add_argument("--configuracao", type=Path)
    analisador.add_argument("--doppler", action="store_true", help="corre o guiao no no com `doppler run --`")
    analisador.add_argument("--so", metavar="NOMES", help="muda so estas chaves de fora, separadas por virgulas")


__all__ = ["Classificacao", "Configuracao", "molde", "guiao", "comando", "segredos_de_prod"]
