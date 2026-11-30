"""O ensaio do KAM-264: a pilha de desenvolvimento levantada de raiz, e medida.

    python db/ensaio_pilha_dev.py [--espera 300] [--relatorio caminho.json] [--manter]

Levanta o `infra/compose/docker-compose.dev.yml` com o nome de projecto
`kam264-ensaio` e um `.env` gerado pelo `tools/env_dev/gerar.py` numa pasta
temporaria, e mede o que os criterios do bloco pedem numa pilha a correr:

    sem perfil     volumes limpos: o `up --wait` e o `healthz_check` saem com 0
    a base         `alembic current` igual a `alembic heads`; o segundo `up` sai com
                   0 e o passo nao aplica revisao nenhuma
    consumidores   o mesmo `up` com o perfil sai com 0, os servicos do perfil ficam
                   saudaveis, e `--espera` segundos depois nenhum contentor reiniciou
    as formas      cada valor que tem forma passa pelo validador do servico que o
                   le, **dentro da imagem dele** — e o placeholder nao passa nenhum
    a falha        com o passo da base a falhar, o `up` nao sai com 0 e nenhum
                   servico que depende da base arranca
    a copia crua   com o `.env.example` tal e qual, o COM sai com 2 e o
                   `onboarding-web` com 1, com a classe do erro no registo

Precisa das portas do `.env.example` livres em `127.0.0.1`. O relatorio leva
codigos, nomes e contagens, e nenhum valor. No fim faz `down -v` deste projecto.

Nao corre no CI: constroi as imagens e espera minutos. O que se mede sem pilha
esta em `tools/env_dev/tests`.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
COMPOSE = RAIZ / "infra" / "compose" / "docker-compose.dev.yml"
PROJECTO = "kam264-ensaio"
PASSO = "migracoes"
PERFIL = ("--profile", "consumidores")
SONDAS = ("gwy=3000", "worker-canal=3025", "com=3002", "onboarding-web=3003", "agr=8000")

sys.path.insert(0, str(RAIZ / "tools"))
from env_dev import gerar  # noqa: E402

#: Um modulo ESM por servico: o validador que o codigo dele chama, com o que o
#: compose lhe passa. Sai um JSON `nome -> "ok" | classe do erro`.
_NODE = """
const r = {};
const medir = async (nome, f) => {
  try { await f(); r[nome] = 'ok'; } catch (e) { r[nome] = e.constructor.name; }
};
%s
process.stdout.write(JSON.stringify(r));
"""
_COFRE = """
const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
const cofre = new EnvSecretProvider({ ambiente: 'dev' });
"""
_IDENTIDADE = """
const { EnvKeyProvider } = await import('@kamba/core-ts/identity');
const chaves = new EnvKeyProvider({ ambiente: 'dev' });
"""

VALIDADORES: dict[str, tuple[str, str, str]] = {
    # servico -> (interprete, pasta de trabalho, codigo)
    "com": ("node", "/app/services/com", _NODE % (_COFRE + """
const { lerSegredo } = await import('/app/services/com/src/orders/intents.ts');
await medir('SEGREDO_INTENTS', async () => lerSegredo((await cofre.getRing('segredo_intents'))[0]));
""")),
    "onboarding-web": ("node", "/app/services/onboarding-web", _NODE % (_COFRE + _IDENTIDADE + """
const i = await import('@kamba/core-ts/inscricao');
const s = await import('@kamba/core-ts/sms');
await medir('PEPPER_ONBOARDING_IDENT', () => i.anelDoPepper(cofre));
await medir('SEGREDO_ONBOARDING_ASSINATURA', () => i.anelDaAssinatura(cofre));
await medir('PEPPER_SMS_DESTINO', () => s.anelDoPepper(cofre));
await medir('KEK_TELEFONE_DO_CASO', () => i.lerAnelDoTelefone(cofre));
await medir('KEK_DADOS_DO_CASO', async () =>
  i.anelDosDados('kek_dados_do_caso', await cofre.getRing('kek_dados_do_caso')));
await medir('PEPPER_CONTACT_HMAC', () => chaves.carregar('pepper_contact_hmac'));
await medir('KEK_CONTACT_DEK', () => chaves.carregar('kek_contact_dek'));
""")),
    "worker-canal-entrada": ("node", "/app/services/worker-canal", _NODE % (_IDENTIDADE + """
await medir('PEPPER_CONTACT_HMAC', () => chaves.carregar('pepper_contact_hmac'));
await medir('KEK_CONTACT_DEK', () => chaves.carregar('kek_contact_dek'));
""")),
    "worker-canal-consumidor": ("node", "/app/services/worker-canal", _NODE % (_COFRE + _IDENTIDADE + """
const o = await import('@kamba/core-ts/onboarding');
await medir('KEK_TOKEN_CLIENTE', async () => {
  // O caminho inteiro do `onboarding.ts`: cifra com a versao actual, e o que o
  // consumidor faz, abrir com o anel.
  const kids = await cofre.versions('kek_token_cliente');
  const anel = await cofre.getRing('kek_token_cliente');
  const kek = o.kekParaCifrar(kids[0], anel[0]);
  const tenant = '00000000-0000-4000-8000-000000000001';
  const cripto = o.cifrarToken(kek.chave, kek.kid, tenant, 'ensaio');
  if (o.decifrarToken(o.anelDaKek(anel, kids), tenant, cripto) !== 'ensaio') throw new Error();
});
await medir('KEK_CONTACT_DEK', () => chaves.carregar('kek_contact_dek'));
""")),
    "offboarding-dados": ("python", "/app", """
import json, os
from kamba_core.offboarding.servico import chave_do_certificado
r = {}
try:
    chave_do_certificado(os.environ["KAMBA_SECRET_OFFBOARDING_CERTIFICATE_KEY"])
    r["OFFBOARDING_CERTIFICATE_KEY"] = "ok"
except Exception as e:
    r["OFFBOARDING_CERTIFICATE_KEY"] = type(e).__name__
print(json.dumps(r))
"""),
    "agr": ("python", "/app", """
import json, os
from kamba_agr.social.painel import anel_da_ligacao
r = {}
try:
    anel_da_ligacao(lambda: [os.environ["KAMBA_SECRET_CHAVE_DA_LIGACAO_DE_DESCARGA"]])()
    r["CHAVE_DA_LIGACAO_DE_DESCARGA"] = "ok"
except Exception as e:
    r["CHAVE_DA_LIGACAO_DE_DESCARGA"] = type(e).__name__
print(json.dumps(r))
"""),
    # O `tools/meta-sim` nao esta em imagem nenhuma: monta-se, so de leitura.
    "gwy": ("node", "/app/services/gwy", _NODE % """
const { exigirSegredoDeEnsaio } = await import('/meta-sim/assinatura.ts');
await medir('META_APP_SECRET', () => exigirSegredoDeEnsaio(process.env.KAMBA_SECRET_META_APP_SECRET, {}));
"""),
}


class Pilha:
    def __init__(self, env: Path) -> None:
        self.env = env

    def correr(self, *args: str, tempo: float = 1800) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["docker", "compose", "-p", PROJECTO, "--env-file", str(self.env), "-f", str(COMPOSE), *args],
            cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=tempo,
        )

    def up(self, *perfil: str) -> int:
        r = self.correr(*perfil, "up", "--build", "--detach", "--wait")
        if r.returncode != 0:
            print(r.stderr[-1500:], file=sys.stderr)
        return r.returncode

    def down(self) -> None:
        self.correr(*PERFIL, "down", "-v", "--remove-orphans")

    def servicos(self, *perfil: str) -> set[str]:
        return set(self.correr(*perfil, "config", "--services").stdout.split())

    def contentores(self) -> dict[str, dict]:
        """`servico -> o estado do contentor`, de todos, tambem os parados."""
        ids = self.correr(*PERFIL, "ps", "-aq").stdout.split()
        if not ids:
            return {}
        bruto = subprocess.run(
            ["docker", "inspect", *ids], capture_output=True, text=True, encoding="utf-8", check=True
        ).stdout
        return {
            c["Config"]["Labels"]["com.docker.compose.service"]: {
                "estado": c["State"]["Status"],
                "saude": (c["State"].get("Health") or {}).get("Status"),
                "saida": c["State"]["ExitCode"],
                "reinicios": c["RestartCount"],
                "arrancou": not c["State"]["StartedAt"].startswith("0001"),
                "id": c["Id"],
            }
            for c in json.loads(bruto)
        }


def sem_perfil(pilha: Pilha) -> dict:
    sonda = None
    codigo = pilha.up()
    if codigo == 0:
        sonda = subprocess.run(
            [sys.executable, str(RAIZ / "tools/healthz_check.py"), "--retries", "8", "--delay", "1.5", *SONDAS],
            cwd=RAIZ,
        ).returncode
    return {"up": codigo, "healthz_check": sonda}


def a_base(pilha: Pilha) -> dict:
    def alembic(comando: str) -> str:
        r = pilha.correr(
            "run", "--rm", "--no-deps", "-T", "--entrypoint", "python", PASSO,
            "-m", "alembic", "-c", "db/migrations/alembic.ini", comando,
        )
        return r.stdout.split()[0] if r.returncode == 0 and r.stdout.split() else f"saiu {r.returncode}"

    antes = pilha.contentores()[PASSO]["id"]
    primeiro = subprocess.run(["docker", "logs", antes], capture_output=True, text=True, encoding="utf-8")
    marca = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    segundo = pilha.up()
    passo = pilha.contentores()[PASSO]
    registo = subprocess.run(
        ["docker", "logs", "--since", marca, passo["id"]], capture_output=True, text=True, encoding="utf-8"
    )
    return {
        "current": alembic("current"),
        "heads": alembic("heads"),
        "revisoes_do_primeiro_up": primeiro.stderr.count("Running upgrade"),
        "segundo_up": segundo,
        # O passo correu outra vez (repos os papeis) e nao subiu nada.
        "segundo_up_papeis_repostos": registo.stdout.count("atributos repostos"),
        "segundo_up_revisoes": registo.stderr.count("Running upgrade"),
    }


def consumidores(pilha: Pilha, espera: int) -> dict:
    do_perfil = sorted(pilha.servicos(*PERFIL) - pilha.servicos())
    codigo = pilha.up(*PERFIL)
    time.sleep(espera)
    estado = pilha.contentores()
    return {
        "up": codigo,
        "servicos_do_perfil": do_perfil,
        "saudaveis": [s for s in do_perfil if estado.get(s, {}).get("saude") == "healthy"],
        "espera_s": espera,
        "reinicios": {s: e["reinicios"] for s, e in sorted(estado.items())},
        "parados": sorted(s for s, e in estado.items() if e["estado"] != "running" and s != PASSO),
    }


def validadores(pilha: Pilha) -> dict:
    resultado: dict[str, dict] = {}
    for servico, (interprete, pasta, codigo) in VALIDADORES.items():
        opcoes = ["--input-type=module", "-e"] if interprete == "node" else ["-c"]
        montar = (
            ["-v", f"{(RAIZ / 'tools/meta-sim/src').as_posix()}:/meta-sim:ro"] if servico == "gwy" else []
        )
        r = pilha.correr(
            *PERFIL, "run", "--rm", "--no-deps", "-T", "-w", pasta, *montar,
            "--entrypoint", interprete, servico, *opcoes, codigo, tempo=180,
        )
        try:
            resultado[servico] = json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            resultado[servico] = {"_": f"nao mediu: saiu {r.returncode}"}
    return resultado


def a_falha(pilha: Pilha, pasta: Path) -> dict:
    """O passo falha (a base pedida nao existe), e ninguem que dependa dele arranca."""
    pilha.down()
    partido = Pilha(pasta / "falha.env")
    partido.env.write_text(
        pilha.env.read_text(encoding="utf-8") + "\nKAMBA_DB_NAME=nao_existe\n", encoding="utf-8", newline="\n"
    )
    config = json.loads(partido.correr(*PERFIL, "config", "--format", "json").stdout)
    dependentes = sorted(s for s, d in config["services"].items() if PASSO in (d.get("depends_on") or {}))
    codigo = partido.up(*PERFIL)
    estado = partido.contentores()
    partido.down()
    return {
        "up": codigo,
        "saida_do_passo": estado[PASSO]["saida"],
        "dependentes": dependentes,
        "dependentes_que_arrancaram": [s for s in dependentes if estado.get(s, {}).get("arrancou")],
    }


def a_copia_crua(pasta: Path) -> dict:
    crua = Pilha(pasta / "crua.env")
    crua.env.write_bytes((RAIZ / ".env.example").read_bytes())
    crua.down()
    codigo = crua.up()
    medido: dict[str, object] = {"up": codigo}
    for servico, classe in (("com", "SegredoMalFormadoError"), ("onboarding-web", "ChaveMalFormadaError")):
        # Em ciclo de reinicio o codigo de saida ve-se entre duas tentativas, e por
        # isso corre-se o servico uma vez, com a configuracao dele e a base de pe.
        r = crua.correr("run", "--rm", "--no-deps", "-T", servico, tempo=180)
        registo = r.stdout + r.stderr
        medido[servico] = {
            "saida": r.returncode,
            "classe_no_registo": classe in registo,
            "nomeia_a_variavel": "KAMBA_SECRET_" in registo,
        }
    medido["validadores"] = validadores(crua)
    crua.down()
    return medido


def main() -> int:
    analisador = argparse.ArgumentParser(description="O ensaio da pilha de dev (KAM-264)")
    analisador.add_argument("--espera", type=int, default=300, help="segundos antes de contar os reinicios")
    analisador.add_argument("--relatorio", type=Path, default=None)
    analisador.add_argument("--manter", action="store_true", help="nao faz down no fim do que fica de pe")
    argumentos = analisador.parse_args()

    relatorio: dict[str, object] = {}
    with tempfile.TemporaryDirectory(prefix="kam264-") as nome:
        pasta = Path(nome)
        pilha = Pilha(pasta / "dev.env")
        assert gerar.main(["--saida", str(pilha.env)]) == 0
        pilha.down()
        try:
            relatorio["falha"] = a_falha(pilha, pasta)
            relatorio["copia_crua"] = a_copia_crua(pasta)
            relatorio["sem_perfil"] = sem_perfil(pilha)
            relatorio["base"] = a_base(pilha)
            relatorio["consumidores"] = consumidores(pilha, argumentos.espera)
            relatorio["validadores"] = validadores(pilha)
        finally:
            if not argumentos.manter:
                pilha.down()

    falha, crua, base, cons = (relatorio[c] for c in ("falha", "copia_crua", "base", "consumidores"))
    criterios = {
        "sem_perfil": relatorio["sem_perfil"] == {"up": 0, "healthz_check": 0},
        "consumidores": cons["up"] == 0 and cons["saudaveis"] == cons["servicos_do_perfil"]
        and len(cons["servicos_do_perfil"]) > 0 and not any(cons["reinicios"].values()) and not cons["parados"],
        "base": base["current"] == base["heads"] and base["revisoes_do_primeiro_up"] > 0
        and base["segundo_up"] == 0 and base["segundo_up_revisoes"] == 0
        and base["segundo_up_papeis_repostos"] > 0,
        "falha": falha["up"] != 0 and falha["saida_do_passo"] != 0 and len(falha["dependentes"]) > 0
        and not falha["dependentes_que_arrancaram"],
        "copia_crua": crua["com"] == {"saida": 2, "classe_no_registo": True, "nomeia_a_variavel": False}
        and crua["onboarding-web"] == {"saida": 1, "classe_no_registo": True, "nomeia_a_variavel": False},
        "formas": all(v == "ok" for s in relatorio["validadores"].values() for v in s.values()),
        "formas_mordem": all(
            v not in ("ok", "TypeError", "Error", "ReferenceError") and not v.startswith("nao mediu")
            for s in crua["validadores"].values() for v in s.values()
        ),
    }
    relatorio["criterios"] = criterios
    texto = json.dumps(relatorio, indent=2, ensure_ascii=False)
    print(texto)
    if argumentos.relatorio:
        argumentos.relatorio.write_text(texto + "\n", encoding="utf-8", newline="\n")
    return 0 if all(criterios.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
