"""O ensaio do KAM-265: a resposta chega ao Graph falso, e o consumidor nao sai.

    python db/ensaio_graph_falso.py [--relatorio caminho.json] [--manter]

Levanta o `infra/compose/docker-compose.dev.yml` com o nome de projecto
`kam265-ensaio` e um `.env` gerado, com as portas publicadas a escolha do Docker, e
mede o que so uma pilha a correr mostra:

    o servico      o `up --wait` sem perfil sai com 0 e o Graph falso fica saudavel,
                   sem porta publicada e so com as variaveis da imagem e do compose
    a rede         a `compose config` da o consumidor so em redes internas; de dentro
                   dele, `graph.facebook.com:443` e um IP publico falham e o Graph
                   falso responde. O controlo e a mesma ligacao ao IP, de um servico
                   da rede `app`: se ela tambem falhar, a maquina esta sem rede e a
                   recusa do consumidor nao prova nada
    a recusa       o mesmo processo com `KAMBA_ENV` em `staging` e em `prod`, com o
                   valor do compose e com ele vazio: sai com 1 e nomeia a variavel
    a resposta     um canal com um *token* de ensaio cifrado, um contacto criado pela
                   identidade e um `agent.replied` emitido com o SQL do `saida.py`:
                   uma linha `sent` na `outbound_messages`, uma entrada no registo
                   com o mesmo `wamid`, e o *token* fora do registo

O ficheiro de sobreposicao acrescenta **uma** variavel ao consumidor: o criptograma
do *token* do canal, que em staging e prod vem do cofre. Os segredos sao desta
execucao, vivem numa pasta temporaria e nao se imprimem. O relatorio leva codigos,
nomes e contagens. No fim faz `down -v` deste projecto. Nao corre no CI.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
COMPOSE = RAIZ / "infra" / "compose" / "docker-compose.dev.yml"
SAIDA_DO_AGR = RAIZ / "services" / "agr" / "src" / "kamba_agr" / "saida.py"
PROJECTO = "kam265-ensaio"
PERFIL = ("--profile", "consumidores")
CONSUMIDOR, PUBLICADOR, ENTRADA, GRAPH = (
    "worker-canal-consumidor", "worker-canal-publicador", "worker-canal-entrada", "graph-falso",
)
VARIAVEL = "KAMBA_META_GRAPH_BASE"
#: Um resolvedor publico. O 1.1.1.1 nao serve: a rede onde isto se mediu bloqueia-o,
#: e o controlo apanhou-o.
IP_PUBLICO = "9.9.9.9"
PORTAS = ("GWY_PORT", "AGR_SHIM_PORT", "COM_PORT", "ONBOARDING_WEB_PORT", "AGR_PORT")

sys.path.insert(0, str(RAIZ / "tools"))
from env_dev import gerar  # noqa: E402

#: Uma ligacao TCP a cada alvo, sem enviar nada. `true` se abriu.
SONDA = """
const net = require('node:net');
const abrir = (host, port) => new Promise((r) => {
  const s = net.connect({ host, port, timeout: 5000 });
  const fim = (ok) => { s.destroy(); r(ok); };
  s.on('connect', () => fim(true)); s.on('error', () => fim(false)); s.on('timeout', () => fim(false));
});
(async () => {
  const r = {};
  for (const alvo of process.argv.slice(1)) {
    const [h, p] = alvo.split(':');
    r[alvo] = await abrir(h, Number(p));
  }
  process.stdout.write(JSON.stringify(r));
})();
"""

#: O *token* cifrado com a KEK do `.env`, pelo codigo que o onboarding usa.
CIFRAR = """
const { EnvSecretProvider, nomeDaVariavel } = await import('@kamba/core-ts/secrets');
const { cifrarToken, kekParaCifrar } = await import('@kamba/core-ts/onboarding');
const cofre = new EnvSecretProvider({ ambiente: 'dev' });
const kek = kekParaCifrar((await cofre.versions('kek_token_cliente'))[0], (await cofre.getRing('kek_token_cliente'))[0]);
process.stdout.write(JSON.stringify({
  variavel: nomeDaVariavel(process.env.ENSAIO_REF),
  valor: cifrarToken(kek.chave, kek.kid, process.env.ENSAIO_TENANT, process.env.ENSAIO_TOKEN),
}));
"""

#: O contacto, com o BSUID, pela identidade: e quem o consumidor vai ler.
CONTACTO = """
const { default: pg } = await import('pg');
const { EnvKeyProvider, Identidade } = await import('@kamba/core-ts/identity');
const chaves = new EnvKeyProvider({ ambiente: 'dev' });
const identidade = await Identidade.arrancar({ chaves, env: process.env });
const c = new pg.Client({ connectionString: process.env.KAMBA_CHR_IDENTITY_DB_URL });
await c.connect();
await identidade.iniciarRotacao(c, process.env.KAMBA_SECRET_PEPPER_CONTACT_HMAC.split(':')[0]).catch(() => {});
const { contactId } = await identidade.resolveContact(c, {
  tenantId: process.env.ENSAIO_TENANT, bsuid: process.env.ENSAIO_BSUID,
});
await c.end();
process.stdout.write(JSON.stringify(contactId));
"""


def _sql_do_agr(nome: str, *valores: str) -> str:
    """Uma constante de SQL do `saida.py`, lida do ficheiro, com os `%s` em literais."""
    for no in ast.parse(SAIDA_DO_AGR.read_text(encoding="utf-8")).body:
        alvo = no.target if isinstance(no, ast.AnnAssign) else None
        if isinstance(alvo, ast.Name) and alvo.id == nome and no.value is not None:
            sql = ast.literal_eval(no.value)
            assert sql.count("%s") == len(valores), nome
            for valor in valores:
                sql = sql.replace("%s", "'" + valor.replace("'", "''") + "'", 1)
            return sql
    raise AssertionError(f"o saida.py nao tem {nome}")


class Pilha:
    def __init__(self, pasta: Path) -> None:
        self.env = pasta / "dev.env"
        # `0`: o Docker escolhe a porta, e o ensaio corre ao lado de outra pilha.
        self.env.write_text("".join(f"{p}=0\n" for p in PORTAS), encoding="utf-8", newline="\n")
        assert gerar.main(["--saida", str(self.env)]) == 0
        self.segredos = gerar.ler(self.env.read_text(encoding="utf-8"))
        self.sobreposicao = pasta / "sobreposicao.yml"
        self.sobreposicao.write_text("services: {}\n", encoding="utf-8", newline="\n")

    def correr(
        self, *args: str, tempo: float = 5400, ambiente: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["docker", "compose", "-p", PROJECTO, "--env-file", str(self.env), "-f", str(COMPOSE),
             "-f", str(self.sobreposicao), *PERFIL, *args],
            cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=tempo,
            env={**os.environ, **(ambiente or {})},
        )

    def exigir(self, *args: str, ambiente: dict[str, str] | None = None) -> str:
        r = self.correr(*args, ambiente=ambiente)
        if r.returncode != 0:
            raise RuntimeError(f"compose {args[0]} saiu {r.returncode}: {r.stderr[-1500:]}")
        return r.stdout

    def up(self, *servicos: str) -> int:
        r = self.correr("up", "--build", "--detach", "--wait", *servicos)
        if r.returncode != 0:
            print(r.stderr[-1500:], file=sys.stderr)
        return r.returncode

    def node(self, servico: str, codigo: str, **env: str) -> str:
        """Um modulo ESM na imagem, com o ambiente e as redes de um servico."""
        # So o nome na linha de comando: o valor passa pelo ambiente do processo.
        pares = [x for nome in env for x in ("-e", nome)]
        saida = self.exigir(
            "run", "--rm", "--no-deps", "-T", "-w", "/app/services/worker-canal", *pares,
            "--entrypoint", "node", servico, "--input-type=module", "-e", codigo, ambiente=env,
        )
        return json.loads(saida.strip().splitlines()[-1])

    def sonda(self, servico: str, *alvos: str) -> dict[str, bool]:
        return json.loads(self.exigir("exec", "-T", servico, "node", "-e", SONDA, *alvos))

    def sql(self, consulta: str) -> str:
        return self.exigir(
            "exec", "-T", "postgres", "psql", "-U", self.segredos["POSTGRES_USER"],
            "-d", self.segredos["KAMBA_DB_NAME"], "-v", "ON_ERROR_STOP=1", "-qAt", "-c", consulta,
        ).strip()

    def registo(self) -> str:
        return self.exigir(
            "exec", "-T", GRAPH, "node", "-e",
            "fetch('http://127.0.0.1:3026/ensaio/registo').then(r=>r.text()).then(t=>process.stdout.write(t))",
        )


def o_servico(pilha: Pilha, codigo: int) -> dict:
    ident = pilha.exigir("ps", "-q", GRAPH).strip()
    bruto = json.loads(subprocess.run(
        ["docker", "inspect", ident], capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout)[0]
    return {
        "up": codigo,
        "saude": bruto["State"]["Health"]["Status"],
        "portas_publicadas": [p for p, donos in bruto["NetworkSettings"]["Ports"].items() if donos],
        "redes": sorted(bruto["NetworkSettings"]["Networks"]),
        "variaveis": sorted(x.split("=")[0] for x in bruto["Config"]["Env"]),
    }


def a_rede(pilha: Pilha) -> dict:
    config = json.loads(pilha.exigir("config", "--format", "json"))
    redes = sorted(config["services"][CONSUMIDOR]["networks"])
    return {
        "redes_do_consumidor": {r: config["networks"][r].get("internal", False) for r in redes},
        "consumidor": pilha.sonda(CONSUMIDOR, "graph.facebook.com:443", f"{IP_PUBLICO}:443", f"{GRAPH}:3026"),
        "controlo": {PUBLICADOR: pilha.sonda(PUBLICADOR, f"{IP_PUBLICO}:443")},
    }


def a_recusa(pilha: Pilha) -> dict:
    medido = {}
    for ambiente in ("staging", "prod"):
        for rotulo, extra in (("do_compose", ()), ("vazia", ("-e", f"{VARIAVEL}="))):
            r = pilha.correr(
                "run", "--rm", "--no-deps", "-T", "-e", f"KAMBA_ENV={ambiente}", *extra, CONSUMIDOR, tempo=180
            )
            medido[f"{ambiente}:{rotulo}"] = {
                "saida": r.returncode, "nomeia_a_variavel": VARIAVEL in r.stdout + r.stderr,
            }
    return medido


def a_resposta(pilha: Pilha, tenant: str, ref: str, token: str) -> dict:
    canal, conversa = str(uuid.uuid4()), str(uuid.uuid4())
    numero, bsuid = f"pnid-{uuid.uuid4()}", f"AO.ENSAIO{secrets.token_hex(6).upper()}"
    chave = f"wamid.ensaio265.{uuid.uuid4().hex}:0"
    pilha.sql(
        f"INSERT INTO platform.tenants (id, tipo, nome) VALUES ('{tenant}', 'pme', 'Loja de ensaio 265');"
        "INSERT INTO platform.tenant_channels "
        "(id, tenant_id, waba_id, phone_number_id, channel_mode, vertical, origem, estado, token_ref) VALUES "
        f"('{canal}', '{tenant}', 'waba-ensaio', '{numero}', 'coexistencia', 'vendedor', 'pme', 'ativo', '{ref}')"
    )
    contacto = pilha.node(ENTRADA, CONTACTO, ENSAIO_TENANT=tenant, ENSAIO_BSUID=bsuid)
    pilha.sql(
        "INSERT INTO platform.conversations "
        "(id, tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) VALUES "
        f"('{conversa}', '{tenant}', '{contacto}', '{canal}', 'bot', now(), now() + interval '24 hours')"
    )
    antes = len(json.loads(pilha.registo())["pedidos"])
    agora = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 2))
    reply = pilha.sql(_sql_do_agr("SQL_INSERIR", tenant, chave, contacto, conversa, "whatsapp", "Temos em stock.", "[]", agora))
    payload = {
        "reply_id": reply, "thread_id": f"{tenant}:{contacto}", "conversation_id": conversa,
        "contact_id": contacto, "canal": "whatsapp",
    }
    pilha.sql(_sql_do_agr("SQL_EMITIR", "agent.replied", tenant, conversa, json.dumps(payload, sort_keys=True)))

    def linhas() -> list[list[str]]:
        bruto = pilha.sql(
            f"SELECT idempotency_key, state, wamid FROM platform.outbound_messages WHERE tenant_id = '{tenant}'"
        )
        return [linha.split("|") for linha in bruto.splitlines()]

    fim = time.monotonic() + 120
    while time.monotonic() < fim and not any(linha[1] == "sent" for linha in linhas()):
        time.sleep(1)
    # Um segundo envio, ou a linha do consumo, chegariam depois do primeiro `sent`.
    time.sleep(15)
    enviadas = linhas()
    texto = pilha.registo()
    novas = json.loads(texto)["pedidos"][antes:]
    uma = len(enviadas) == 1 and len(novas) == 1
    return {
        "estados": [linha[1] for linha in enviadas],
        "chave_do_turno": [linha[0] for linha in enviadas] == [chave],
        "entradas_novas": len(novas),
        "chaves_da_entrada": sorted(novas[0]) if uma else None,
        "mesmo_wamid": uma and novas[0]["mensagem"] == enviadas[0][2] != "",
        "caminho": uma and novas[0]["metodo"] == "POST"
        and novas[0]["caminho"] == f"/{novas[0]['versao']}/{numero}/messages",
        "corpo": uma and novas[0]["corpo"].get("recipient") == bsuid
        and novas[0]["corpo"].get("text") == {"body": "Temos em stock."},
        "token_no_registo": token in texto,
        "authorization_no_registo": "authorization" in texto.lower() or "bearer" in texto.lower(),
        "consumido": int(pilha.sql(
            f"SELECT count(*) FROM platform.events_consumed WHERE tenant_id = '{tenant}' AND consumer = 'outbound'"
        )),
    }


def avaliar(r: dict) -> dict[str, bool]:
    s, rede, resposta = r["servico"], r["rede"], r["resposta"]
    return {
        "consumidores_up": r["consumidores_up"] == 0,
        "servico": s["up"] == 0 and s["saude"] == "healthy" and not s["portas_publicadas"]
        and s["redes"] == [f"{PROJECTO}_graph"]
        and not any(v.startswith(("KAMBA_", "POSTGRES_")) for v in s["variaveis"]),
        "rede": bool(rede["redes_do_consumidor"]) and all(rede["redes_do_consumidor"].values())
        and rede["consumidor"] == {
            "graph.facebook.com:443": False, f"{IP_PUBLICO}:443": False, f"{GRAPH}:3026": True,
        }
        and rede["controlo"] == {PUBLICADOR: {f"{IP_PUBLICO}:443": True}},
        "recusa": len(r["recusa"]) == 4
        and all(v == {"saida": 1, "nomeia_a_variavel": True} for v in r["recusa"].values()),
        "resposta": resposta == {
            "estados": ["sent"], "chave_do_turno": True, "entradas_novas": 1,
            "chaves_da_entrada": ["caminho", "corpo", "estado", "mensagem", "metodo", "versao"],
            "mesmo_wamid": True, "caminho": True, "corpo": True,
            "token_no_registo": False, "authorization_no_registo": False, "consumido": 1,
        },
    }


def main() -> int:
    analisador = argparse.ArgumentParser(description="O ensaio do Graph falso (KAM-265)")
    analisador.add_argument("--relatorio", type=Path, default=None)
    analisador.add_argument("--manter", action="store_true", help="nao faz down no fim")
    argumentos = analisador.parse_args()

    relatorio: dict[str, object] = {}
    with tempfile.TemporaryDirectory(prefix="kam265-") as nome:
        pilha = Pilha(Path(nome))
        pilha.correr("down", "-v", "--remove-orphans")
        try:
            # Sem perfil: os servicos que o `config --services` da sem ele.
            sem_perfil = subprocess.run(
                ["docker", "compose", "-p", PROJECTO, "--env-file", str(pilha.env), "-f", str(COMPOSE),
                 "config", "--services"],
                cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", check=True,
            ).stdout.split()
            relatorio["servico"] = o_servico(pilha, pilha.up(*sem_perfil))

            tenant = str(uuid.uuid4())
            ref = f"meta_client_token/{secrets.token_hex(16)}"
            token = f"ensaio-token-{secrets.token_hex(16)}"
            pilha.exigir("build", CONSUMIDOR, ENTRADA, PUBLICADOR)
            cifrado = pilha.node(CONSUMIDOR, CIFRAR, ENSAIO_TENANT=tenant, ENSAIO_REF=ref, ENSAIO_TOKEN=token)
            pilha.sobreposicao.write_text(
                f"services:\n  {CONSUMIDOR}:\n    environment:\n      {cifrado['variavel']}: \"{cifrado['valor']}\"\n",
                encoding="utf-8", newline="\n",
            )
            relatorio["consumidores_up"] = pilha.up(CONSUMIDOR, PUBLICADOR)
            relatorio["rede"] = a_rede(pilha)
            relatorio["resposta"] = a_resposta(pilha, tenant, ref, token)
            relatorio["recusa"] = a_recusa(pilha)
        finally:
            if not argumentos.manter:
                pilha.correr("down", "-v", "--remove-orphans")

    criterios = avaliar(relatorio)
    relatorio["criterios"] = criterios
    texto = json.dumps(relatorio, indent=2, ensure_ascii=False)
    print(texto)
    if argumentos.relatorio:
        argumentos.relatorio.write_text(texto + "\n", encoding="utf-8", newline="\n")
    return 0 if all(criterios.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
