"""Os valores de producao: do cofre para o Secret `kamba-prod-valores` (KAM-574).

    python -m k3s_staging --root .. valores-de-prod --ssh root@<no> --chave <ficheiro>

Corre na maquina de quem opera, com o CLI do Doppler autenticado para ler os dois cofres. O servidor nunca recebe
acesso ao cofre, e **nada se gera la**: ao contrario do `segredos`, que e so de `staging`, o que falta recusa.

1. Pergunta ao no se serve, sem lhe mandar nada: recusa um cluster que nao diga `prod`, um disco ou uma memoria de troca
   por cifrar (KAM-569), e um k3s que nao cifre os Secrets em repouso, com um Secret a fingir procurado na base dele.
2. Le `kamba`/`prd` e `kamba`/`stg` para a memoria. Um cofre que nao responde recusa, e nunca se le a copia que o CLI
   do Doppler guarda em disco (`--no-fallback`): servia valores velhos com o cofre em baixo.
3. Compara as chaves da Meta e dos meios de pagamento dos dois, com o `verificarSeparacaoDeAmbientes` do KAM-072. Uma
   igual recusa, pelo nome. Sem as da Meta em `staging` tambem: uma comparacao com nada dava verde.
   As que nos geramos (as senhas, as KEK) tambem nao se repetem.
4. Confere que nao falta nenhuma obrigatoria, e que as senhas tem 20 ou mais letras, algarismos, `-` e `_`: vao dentro de
   um endereco, e com outro caracter os servicos nao ligavam a base.
5. Manda os valores ao no, **pela entrada do `ssh`**, num guiao que repete as recusas do ponto 1 antes de escrever.

Escreve so nomes e contagens. Um valor nunca vai num argumento, num ficheiro nem num registo.
"""

from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
import re
import subprocess
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from . import aplicar, fonte, gerar, valores, versoes
from .ambiente import PROD

PROJECTO = "kamba"
#: O slug do Doppler, e nao o nome do ambiente (CONFIRMADO pelo fundador a 2026-12-11, KAM-342).
DE_PROD, DE_STAGING = "prd", "stg"
#: A que o cofre de `staging` tem de certeza: sem ela a comparacao era com nada. O `META_VERIFY_TOKEN` gera-se no no, e
#: pode nao estar no cofre: diz-se que ficou por comparar.
A_COMPARAR = ("KAMBA_SECRET_META_APP_SECRET",)
#: Um valor que vai dentro de um endereco, tal e qual.
DE_ENDERECO = re.compile(r"[A-Za-z0-9_-]+")
#: Uma senha: 20 ou mais, com letras e algarismos. E tambem o que o `aplicar.redigir` sabe tapar num registo de falha.
SENHA = re.compile(r"(?=.*[A-Za-z])(?=.*[0-9])[A-Za-z0-9_-]{20,}")
#: Onde o k3s guarda a base dele e os volumes.
PASTA_DOS_DADOS = "/var/lib/rancher/k3s"

Correr = Callable[..., subprocess.CompletedProcess]

#: Os dois cofres pela entrada. Sai 0 se nenhuma se repete, 3 com o nome da que se repete, 1 no resto.
SEPARACAO = """
import { ChavePartilhadaEntreAmbientesError, REFS_SEPARADAS_POR_AMBIENTE, verificarSeparacaoDeAmbientes } from '@kamba/core-ts/keyring';
import { EnvSecretProvider } from '@kamba/core-ts/secrets';
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
try {
  const { prod, staging } = JSON.parse(texto);
  await verificarSeparacaoDeAmbientes([
    new EnvSecretProvider({ ambiente: 'prod', env: prod }),
    new EnvSecretProvider({ ambiente: 'staging', env: staging }),
  ]);
  process.stdout.write('distintas ' + REFS_SEPARADAS_POR_AMBIENTE.join(','));
} catch (e) {
  if (e instanceof ChavePartilhadaEntreAmbientesError) {
    process.stdout.write(e.ref);
    process.exitCode = 3;
  } else {
    process.stdout.write((e && e.name) || 'Error');
    process.exitCode = 1;
  }
}
"""

GUIAO = r'''
import base64, json, os, re, secrets, subprocess, sys

ESPEC = json.loads(base64.b64decode("@ESPEC@").decode())

@SUBIR@

def correr(comando, entrada=None):
    try:
        return subprocess.run(comando, input=entrada, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(comando, 124, "", "")


def kubectl(*args, entrada=None):
    return correr(ESPEC["kubectl"] + list(args), entrada)


def sair(codigo, mensagem):
    print("valores-de-prod: " + mensagem, file=sys.stderr)
    sys.exit(codigo)


marca = kubectl("-n", "kube-system", "get", "configmap", "kamba-ambiente", "--ignore-not-found",
                "-o", "jsonpath={.data.ambiente}")
if marca.returncode != 0 or marca.stdout.strip() != "prod":
    sair(2, "o cluster diz ser `%s` (kube-system/kamba-ambiente): so `prod`" % (marca.stdout.strip() or "nenhum"))
# shortcut: so se confere o disco deste no. Rever quando a producao tiver mais do que um servidor.
nos = kubectl("get", "nodes", "-o", "name")
if nos.returncode != 0 or len(nos.stdout.split()) != 1:
    sair(2, "o cluster tem de ter um no, e so se confere o disco deste")


def assenta_tudo_em_cifra(no):
    """Cada caminho do dispositivo ate ao disco passa por um `crypt`: metade em claro nao serve."""
    por_baixo = no.get("children") or []
    return no.get("type") == "crypt" or bool(por_baixo) and all(assenta_tudo_em_cifra(x) for x in por_baixo)


def cifrado(dispositivo):
    lido = correr(ESPEC["camadas_do_disco"] + [dispositivo])
    try:
        nos = json.loads(lido.stdout)["blockdevices"] if lido.returncode == 0 else []
        return bool(nos) and all(assenta_tudo_em_cifra(n) for n in nos)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def pasta_cifrada(pasta):
    pasta = os.path.realpath(pasta)
    while not os.path.exists(pasta):  # a dos volumes so nasce com o primeiro: fica no disco da de cima
        pasta = os.path.dirname(pasta)
    origem = correr(ESPEC["origem_do_disco"] + [pasta])
    # `btrfs` pode ter varios discos, e o `findmnt` so diz um: nao se sabe, e recusa.
    disco, _, sistema = origem.stdout.strip().partition(" ")
    disco = re.sub(r"\[.*\]$", "", disco)
    return origem.returncode == 0 and disco.startswith("/dev/") and sistema.strip() != "btrfs" and cifrado(disco)


for pasta in ESPEC["pastas"]:
    if not pasta_cifrada(pasta):
        sair(2, "o disco da pasta `%s` nao esta todo cifrado, ou nao se conseguiu saber (KAM-569)" % os.path.basename(pasta))
trocas = correr(ESPEC["trocas"])
linhas = trocas.stdout.splitlines()[1:]
if trocas.returncode != 0 or not all(
        cifrado(l.split()[0]) if l.startswith("/dev/") else pasta_cifrada(l.split()[0])
        for l in linhas if l.strip() and not l.startswith("/dev/zram")):
    sair(2, "a memoria de troca (swap) vai para um disco por cifrar, ou nao se conseguiu saber (KAM-569)")
cifra = correr(ESPEC["cifra_do_k3s"])
if cifra.returncode != 0 or not re.search(r"^Encryption Status:\s*Enabled\s*$", cifra.stdout, re.M) \
        or not re.search(r"All hashes match\s*$", cifra.stdout, re.M):
    sair(2, "o k3s nao cifra os Secrets em repouso: instala-se com `secrets-encryption: true`")


def cifra_a_serio():
    """O estado acima le um ficheiro. A prova e um Secret a fingir: na base ve-se o nome dele, e nao o valor."""
    nome, valor = "kamba-prova-" + secrets.token_hex(8), "a-fingir-" + secrets.token_hex(16)
    objecto = {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": nome, "namespace": "default"},
               "stringData": {"prova": valor}}
    vistos = set()
    try:
        if kubectl("create", "-f", "-", entrada=json.dumps(objecto)).returncode != 0:
            return False
        for pasta, _, ficheiros in os.walk(ESPEC["base_do_k3s"]):
            for ficheiro in ficheiros:
                try:
                    with open(os.path.join(pasta, ficheiro), "rb") as aberto:
                        resto = b""
                        while True:
                            pedaco = aberto.read(1 << 24)
                            if not pedaco:
                                break
                            vistos |= {t for t in (nome, valor) if t.encode() in resto + pedaco}
                            resto = pedaco[-100:]
                except OSError:
                    pass
    finally:
        kubectl("-n", "default", "delete", "secret", nome, "--ignore-not-found")
    return vistos == {nome}


if not cifra_a_serio():
    sair(2, "um Secret a fingir nao apareceu cifrado na base do k3s: nada se manda (`secrets-encryption: true`)")

if ESPEC["valores"] is None:
    sys.exit(0)

nome_do_espaco = ESPEC["espaco"]["metadata"]["name"]
valores = ESPEC["valores"]
gestor = ["--server-side", "--force-conflicts", "--field-manager", nome_do_espaco, "-f", "-"]
if kubectl("apply", *gestor, entrada=json.dumps(ESPEC["espaco"])).returncode != 0:
    sair(1, "o espaco nao se criou")
lido = kubectl("-n", nome_do_espaco, "get", "secret", ESPEC["segredo"], "--ignore-not-found", "-o", "json")
if lido.returncode != 0:
    sair(1, "o Secret nao se leu")
antes = json.loads(lido.stdout) if lido.stdout.strip() else {}
actuais = {k: base64.b64decode(v).decode() for k, v in (antes.get("data") or {}).items()}
mudam = sorted(n for n in set(valores) | set(actuais) if valores.get(n) != actuais.get(n))
anotadas = antes.get("metadata", {}).get("annotations") or {}


def subir(dados):
    """O maior dos dois registos: o do Secret, ou o dos nomes se uma corrida caiu depois de o subir e antes dos valores."""
    no_secret = {"versao": anotadas.get("kamba/versao"), "versoes": anotadas.get("kamba/versoes")}
    return subir_as_versoes(max(no_secret, dados, key=lambda r: int(r.get("versao") or "0")), mudam, valores)


versoes = {}


def primeiro_o_numero(dados):
    versoes.update(subir(dados))
    return dict(dados, **versoes)


# KAM-610: antes dos valores. Uma instalacao que apareca depois de um corte reinicia quem le a chave que mudou.
if mudar_os_nomes(nome_do_espaco, ESPEC["nomes_cm"], primeiro_o_numero) is None:
    sair(1, "o ConfigMap nao se escreveu, e nenhum valor mudou: corra outra vez")
sobram = sorted(set(actuais) - set(valores))
if sobram:
    # O `apply` do lado do servidor so tira as chaves de que este gestor e dono: uma posta a mao ficava.
    troca = json.dumps([{"op": "remove", "path": "/data/" + n.replace("~", "~0").replace("/", "~1")} for n in sobram])
    if kubectl("-n", nome_do_espaco, "patch", "secret", ESPEC["segredo"], "--type", "json", "-p", troca).returncode != 0:
        sair(1, "as chaves que sairam do cofre nao se tiraram: corra outra vez")
    print("valores-de-prod: saem: " + ", ".join(sobram))
# A versao vive no proprio Secret e muda na mesma escrita: um corte antes dos nomes nao a deixava para tras.
for objecto in (
    {"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
     "metadata": {"name": ESPEC["segredo"], "namespace": nome_do_espaco,
                  "annotations": {"kamba/versao": versoes["versao"], "kamba/versoes": versoes["versoes"]}},
     "data": {n: base64.b64encode(v.encode()).decode() for n, v in valores.items()}},
    # A versao de uma chave sobe quando o valor muda, e e por ela que se trocam os Pods que a leem (KAM-610).
    {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": ESPEC["nomes_cm"], "namespace": nome_do_espaco},
     "data": dict({n: valores[n] for n in ESPEC["publicos"] if valores.get(n)},
                  nomes=" ".join(sorted(valores)), **versoes)},
):
    if kubectl("apply", *gestor, entrada=json.dumps(objecto)).returncode != 0:
        sair(1, "o %s nao se escreveu: corra outra vez" % objecto["kind"])
print("valores-de-prod: %d chaves escritas, versao %s" % (len(valores), versoes["versao"]))
print("valores-de-prod: mudam: " + (", ".join(mudam) or "nenhuma"))
print("valores-de-prod: vazias: " + (", ".join(sorted(n for n in valores if not valores[n])) or "nenhuma"))
'''.replace("@SUBIR@", versoes.SUBIR)


def correr(comando: list[str], entrada: str | None = None, pasta: Path | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(comando, input=entrada, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", cwd=pasta, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(comando, 124, "", "")


def ler_o_cofre(configuracao: str, correr: Correr = correr) -> dict[str, str]:
    """Um cofre inteiro, para a memoria. O que o CLI escreveu nunca se repete: podia trazer valores."""
    lido = correr([
        "doppler", "secrets", "download", "--no-file", "--no-fallback", "--format", "json",
        "--project", PROJECTO, "--config", configuracao,
    ])
    try:
        dados = json.loads(lido.stdout) if lido.returncode == 0 else None
    except ValueError:
        dados = None
    if not isinstance(dados, dict) or not dados or not all(isinstance(v, str) for v in dados.values()):
        raise aplicar.Recusado(f"o cofre {PROJECTO}/{configuracao} nao respondeu: nada se escreveu")
    # O proprio cofre diz qual e; um CLI preso a outro projecto respondia na mesma.
    if (dados.get("DOPPLER_PROJECT"), dados.get("DOPPLER_CONFIG")) != (PROJECTO, configuracao):
        raise aplicar.Recusado(f"o cofre que respondeu nao diz ser o {PROJECTO}/{configuracao}: nada se escreveu")
    return dados


def exigir_chaves_separadas(raiz: Path, de_prod: Mapping[str, str], de_staging: Mapping[str, str],
                            correr: Correr = correr, geradas: Iterable[str] = ()) -> tuple[list[str], list[str]]:
    """Recusa uma chave igual nos dois. Devolve as da Meta e de pagamento que se compararam, e as que um dos dois nao tem.

    `geradas`: as que nos geramos, e que nenhum fornecedor obriga a repetir. Um cofre copiado do outro recusa por elas.
    """
    sem_par = [n for n in A_COMPARAR if not de_staging.get(n, "").strip()]
    if sem_par:
        raise aplicar.Recusado("o cofre de staging nao tem " + ", ".join(sem_par) + ": nao ha com que comparar")
    # So os `KAMBA_SECRET_*` atravessam o cano, e e a memoria do outro processo que os tem.
    entrada = json.dumps({
        lado: {k: v for k, v in cofre.items() if k.startswith("KAMBA_SECRET_") and v}
        for lado, cofre in (("prod", de_prod), ("staging", de_staging))
    })
    feito = correr(["node", "--input-type=module", "-e", SEPARACAO], entrada=entrada,
                   pasta=raiz / "services" / "onboarding-web")
    if feito.returncode == 3 and re.fullmatch(r"[a-z0-9_]{1,60}", feito.stdout):
        raise aplicar.Recusado(f"a chave `{feito.stdout}` e a mesma em producao e em staging: cada ambiente tem a sua")
    compararam = re.fullmatch(r"distintas ([a-z0-9_,]+)", feito.stdout)
    if feito.returncode != 0 or compararam is None:
        nome = feito.stdout if re.fullmatch(r"[A-Za-z]{1,60}", feito.stdout) else f"codigo {feito.returncode}"
        raise aplicar.Recusado(f"a comparacao das chaves dos dois ambientes nao correu ({nome})")
    iguais = [n for n in sorted(geradas) if de_prod.get(n, "").strip() and hmac.compare_digest(
        de_prod[n].encode(), de_staging.get(n, "").encode())]
    if iguais:
        raise aplicar.Recusado("sao iguais em producao e em staging, e geram-se uma vez por ambiente: " + ", ".join(iguais))
    refs = compararam[1].split(",")
    nos_dois = [r for r in refs if all(c.get(f"KAMBA_SECRET_{r.upper()}", "").strip() for c in (de_prod, de_staging))]
    return nos_dois, [r for r in refs if r not in nos_dois]


def geradas(raiz: Path) -> set[str]:
    """As que `staging` gera no no: nenhum fornecedor as da, e por isso cada ambiente tem as suas."""
    de_staging = valores.Classificacao(raiz, fonte.ler(raiz), valores.Configuracao(raiz))
    return {n for n, (origem, _) in de_staging.base.items() if origem == "gerado"}


def de_endereco(servicos: Mapping[str, fonte.Servico], nomes: set[str]) -> set[str]:
    """Os valores que vao dentro de um endereco: as senhas todas, e o que um molde junta a um `://`."""
    juntos = {
        nome for s in servicos.values() for modelo in s.do_deploy.values()
        if re.search(r"://[^$]*\$\{", modelo) for nome, _, _ in valores.interpolados(modelo)
    }
    return {n for n in nomes if n.endswith("_PASSWORD") or n in juntos}


def escolher(classificacao: valores.Classificacao, servicos: Mapping[str, fonte.Servico],
             cofre: Mapping[str, str]) -> dict[str, str]:
    """Os valores que vao ao Secret, uma chave por nome que os moldes leem. Recusa pelo nome, nunca pelo valor."""
    nomes = set(classificacao.base)
    enderecos = de_endereco(servicos, nomes)
    escolhidos = {n: cofre.get(n, "") for n in sorted(nomes)}
    em_falta = sorted(n for n in classificacao.obrigatorios if not escolhidos[n].strip())
    sem_forma = sorted(
        n for n, v in escolhidos.items()
        # O molde le uma linha por ficheiro: uma quebra cortava o valor calada.
        if v and (v != v.strip() or any(ord(c) < 32 or ord(c) == 127 for c in v))
        or v and n in enderecos and not (SENHA if n.endswith("_PASSWORD") or n.startswith("KAMBA_SECRET_")
                                         else DE_ENDERECO).fullmatch(v)
    )
    queixas = []
    if em_falta:
        queixas.append("faltam no cofre: " + ", ".join(em_falta))
    if sem_forma:
        queixas.append("com uma forma que nao serve (uma senha tem 20 ou mais letras, algarismos, `-` e `_`, com letras "
                       "e algarismos; nenhum valor leva quebras de linha nem espacos nas pontas): " + ", ".join(sem_forma))
    if queixas:
        raise aplicar.Recusado("; ".join(queixas) + ". Nada se escreveu")
    return escolhidos


def guiao_dos_valores(classificacao: valores.Classificacao, escolhidos: Mapping[str, str] | None, kubectl: list[str],
          sondas: Mapping[str, list[str]] | None = None) -> str:
    especificacao = {
        "kubectl": kubectl, "espaco": gerar.espaco(PROD), "segredo": PROD.segredo, "nomes_cm": PROD.nomes_do_segredo,
        "gestor": PROD.espaco,
        "publicos": sorted(classificacao.configuracao.publicos),
        "valores": None if escolhidos is None else dict(escolhidos),
        "cifra_do_k3s": ["k3s", "secrets-encrypt", "status"],
        "pastas": [PASTA_DOS_DADOS, f"{PASTA_DOS_DADOS}/server/db", f"{PASTA_DOS_DADOS}/server/cred", f"{PASTA_DOS_DADOS}/storage"],
        "base_do_k3s": f"{PASTA_DOS_DADOS}/server/db",
        "origem_do_disco": ["findmnt", "-n", "-r", "-o", "SOURCE,FSTYPE", "--target"],
        # `-s`: o disco e tudo aquilo em que ele assenta.
        "camadas_do_disco": ["lsblk", "-s", "-J", "-o", "NAME,TYPE"],
        "trocas": ["cat", "/proc/swaps"],
        **(sondas or {}),
    }
    return GUIAO.replace("@ESPEC@", base64.b64encode(json.dumps(especificacao).encode()).decode())


def comando(raiz: Path, opcoes: argparse.Namespace, correr: Correr = correr, transporte: list[str] | None = None,
            kubectl: list[str] | None = None, sondas: Mapping[str, list[str]] | None = None) -> int:
    """`transporte`, `kubectl` e `sondas` sao portas do ensaio: a linha de comandos nao os da."""
    aplicar.exigir_ambiente(PROD.nome, dict(os.environ), PROD.nome)
    servicos = fonte.ler(raiz, PROD)
    classificacao = valores.Classificacao(raiz, servicos, valores.Configuracao(raiz, amb=PROD))
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave, conhecido=True)
    kubectl = kubectl or ["k3s", "kubectl"]
    # Primeiro sem valores: um servidor errado recusa antes de receber um segredo, e antes de se ler o cofre.
    recusa = valores.correr_no_no(transporte, guiao_dos_valores(classificacao, None, kubectl, sondas))
    if recusa:
        return recusa
    de_prod, de_staging = ler_o_cofre(DE_PROD, correr), ler_o_cofre(DE_STAGING, correr)
    comparadas, sem_par = exigir_chaves_separadas(raiz, de_prod, de_staging, correr, geradas(raiz))
    escolhidos = escolher(classificacao, servicos, de_prod)
    print(f"valores-de-prod: {len(escolhidos)} chaves lidas do cofre. Distintas das de staging: {', '.join(comparadas)}")
    if sem_par:
        print(f"valores-de-prod: por comparar, porque um dos cofres nao as tem: {', '.join(sem_par)}")
    return valores.correr_no_no(transporte, guiao_dos_valores(classificacao, escolhidos, kubectl, sondas))


def argumentos(analisador: argparse.ArgumentParser) -> None:
    analisador.add_argument("--ssh", required=True, help="o destino do ssh; nao se versiona")
    analisador.add_argument("--chave", type=Path, required=True)
