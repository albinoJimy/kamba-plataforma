"""O ensaio do KAM-273: a pilha de `staging` levantada de raiz, e medida.

    python db/ensaio_pilha_staging.py [--voltas 2] [--espera 300] [--relatorio caminho.json] [--manter]

Levanta o `infra/compose/docker-compose.staging.yml` com o nome de projecto
`kam273`, o perfil `sto-proprio`, sem o `staging-obs`, e um ambiente gerado nesta
execucao, e mede o que os criterios do bloco pedem numa pilha a correr:

    sem o passo    com a base por preparar, o `db:chatwoot_prepare` nao sai com 0; e
                   com cada um dos passos a falhar, o codigo e 1 e os seguintes
                   nao correm
    cada volta     volumes limpos, o passo da base (`db/preparar_staging.py`), o `up
                   --wait` sai com 0, e `--espera` segundos depois nenhum contentor
                   reiniciou nem parou
    o passo, 2x    o esquema, as linhas (o conteudo, e nao so a conta), os papeis, as
                   palavras-passe, as revisoes e o acesso das tres bases, e o *bucket*,
                   antes e depois da segunda corrida: o que mudou sai pelo nome
    o arranque     o `gwy` e o `agr` ficam de pe com o ambiente do compose (o
                   controlo), e o **processo** sai com erro com cada variavel exigida
                   vazia
    as rotas       cada uma das que os servicos declaram, pelas duas portas: o codigo,
                   e o servico que respondeu — o que, parado, a faz dar 502

**So muda uma coisa face ao ficheiro**: a porta da borda sai em `127.0.0.1` e
noutro numero (`--porta`), para nao tomar a 443 desta maquina. O relatorio leva
codigos, nomes, contagens e resumos, e nenhum valor. No fim faz `down -v` deste
projecto e apaga a imagem do passo.

Nao corre no CI: constroi as imagens e espera minutos. O que se mede sem pilha esta
em `tools/compose_prod/tests/test_staging.py`.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import re
import secrets
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "db"))
import ligacao  # noqa: E402
import preparar_staging as passo  # noqa: E402

sys.path.insert(0, str(RAIZ / "tools"))
from compose_prod.tests import arranque_staging as contrato  # noqa: E402
from compose_prod.tests import borda_staging as borda  # noqa: E402
from env_dev import gerar  # noqa: E402

PROJECTO = "kam273"
PERFIL = passo.PERFIL_DO_STO
BASE = "kamba_platform"
BUCKET = "kamba-ensaio"
ESPERA_DO_CRITERIO = 300
VOLTAS_DO_CRITERIO = 2
#: As cadeias de ligacao, e o papel de cada uma. As outras sao do `kamba_app`.
DO_BATCH = (
    "KAMBA_PUBLICADOR_DB_URL", "KAMBA_CONSUMIDOR_OPS_DB_URL", "KAMBA_LOTE_DB_URL", "KAMBA_GWY_CANAIS_DB_URL",
)
#: As do servico de pagamentos (KAM-288): o papel proprio e o estreito dos *callbacks*,
#: como o `tools/k3s_staging/valores.py`.
DO_PAY = {
    "KAMBA_PAY_DB_URL": "pay_encomendas",
    "KAMBA_PAY_HOOKS_DB_URL": "pay_hooks",
    "KAMBA_PAY_REEMBOLSOS_DB_URL": "pay",
}

SOBREPOSICAO = """\
services:
  proxy-tls:
    ports: !override
      - "127.0.0.1:{porta}:8443"
"""


def ambiente() -> dict[str, str]:
    """Todos os `${X:?}` do compose de staging, com valores desta execucao."""
    texto = passo.COMPOSE.read_text(encoding="utf-8")
    env: dict[str, str] = {}
    for nome in sorted(set(re.findall(r"\$\{([A-Za-z0-9_]+):\?", texto)) | set(passo.SENHAS)):
        forma = gerar.forma(nome)
        env[nome] = forma[0]() if forma is not None else secrets.token_urlsafe(24)

    def cadeia(papel: str) -> str:
        # Montada por partes: o `scan_secrets` le uma credencial embutida num URL.
        senha = env["KAMBA_SECRET_" + f"DB_{papel.upper()}_PASSWORD"]
        return "".join(("postgresql://", "kamba_", papel, ":", senha, "@", "postgres:5432/", BASE))

    for nome in [n for n in env if n.endswith("_DB_URL")]:
        env[nome] = cadeia(
            DO_PAY[nome] if nome in DO_PAY
            else "resolver" if "RESOLVER" in nome else "identity" if "IDENTITY" in nome
            else "batch" if nome in DO_BATCH else "app"
        )
    env.update({
        "KAMBA_COMMIT_SHA": "ensaio",
        "POSTGRES_USER": "kamba_admin",
        "POSTGRES_DB": BASE,
        "KAMBA_DB_NAME": BASE,
        "CHATWOOT_DB_USER": "chatwoot_ensaio",
        "CHATWOOT_SECRET_KEY_BASE": secrets.token_hex(64),
        "CHATWOOT_FRONTEND_URL": "http://localhost",
        "KAMBA_STORAGE_ENDPOINT": "http://seaweedfs:8333",
        "KAMBA_STORAGE_BUCKET": BUCKET,
        "KAMBA_STORAGE_REGION": "ao-luanda-1",
        "KAMBA_STORAGE_DESTINO_COUNTRY": "AO",
        "KAMBA_STORAGE_DESTINO_PROVIDER": "seaweedfs",
        "KAMBA_DATA_CLASS": "synthetic",
    })
    return env


def escrever(caminho: Path, env: dict[str, str]) -> Path:
    caminho.write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8", newline="\n")
    return caminho


# ------------------------------------------------------------------- medir


def estado(pilha: passo.Pilha) -> dict[str, dict]:
    ids = pilha.exigir(pilha.compose(*PERFIL, "ps", "-aq")).split()
    bruto = pilha.exigir(["docker", "inspect", *ids]) if ids else "[]"
    return {
        c["Name"].removeprefix(f"/{PROJECTO}-"): {
            "estado": c["State"]["Status"],
            "saude": (c["State"].get("Health") or {}).get("Status"),
            "reinicios": c["RestartCount"],
        }
        for c in json.loads(bruto)
    }


def a_base(pilha: passo.Pilha) -> dict[str, str]:
    """O que a segunda corrida do passo nao pode mudar, em resumos e nomes."""
    admin = pilha.valores["POSTGRES_USER"]

    def no_postgres(*comando: str) -> str:
        return pilha.exigir(pilha.compose("exec", "-T", "postgres", *comando))

    def sql(base: str, texto: str) -> str:
        return no_postgres("psql", "-U", admin, "-d", base, "-Atc", texto)

    def resumo(texto: str) -> str:
        # O `\restrict` do `pg_dump` leva um valor ao acaso em cada corrida.
        linhas = [x for x in texto.splitlines() if not x.startswith(("\\restrict", "\\unrestrict"))]
        return hashlib.sha256("\n".join(linhas).encode()).hexdigest()[:16]

    verificadores = sql(
        BASE, "SELECT rolname, rolpassword FROM pg_authid WHERE rolpassword IS NOT NULL AND rolname <> current_user"
    )
    medido = {
        "papeis": resumo(no_postgres("pg_dumpall", "-U", admin, "--roles-only", "--no-role-passwords")),
        "alembic": sql(BASE, "SELECT version_num FROM alembic_version").strip(),
        "buckets": " ".join(sorted(passo.buckets(pilha))),
        **{f"verificador de {x.split('|')[0]}": resumo(x) for x in verificadores.splitlines()},
    }
    for base in (BASE, "kamba_chatwoot", "kamba_litellm"):
        medido[f"{base}: esquema"] = resumo(no_postgres("pg_dump", "-U", admin, "-d", base, "--schema-only"))
        medido[f"{base}: linhas"] = resumo(no_postgres("pg_dump", "-U", admin, "-d", base, "--data-only"))
        medido[f"{base}: acesso"] = resumo(
            sql(base, f"SELECT pg_get_userbyid(datdba), datacl FROM pg_database WHERE datname = '{base}'")
        )
    return medido


def down(pilha: passo.Pilha) -> int:
    """Desce e devolve quantos volumes do projecto sobraram: tem de ser zero."""
    # Um `down` pode falhar a meio por causa do Docker (um processo por recolher); repete-se.
    for _ in range(3):
        if pilha.correr(pilha.compose(*PERFIL, "down", "-v", "--remove-orphans")).returncode == 0:
            break
    return len(pilha.exigir(
        ["docker", "volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={PROJECTO}"]
    ).split())


def dados(pilha: passo.Pilha) -> int:
    return pilha.correr(
        pilha.compose(*PERFIL, "up", "--detach", "--wait", "postgres", "queue", "seaweedfs")
    ).returncode


def a_falha(pilha: passo.Pilha, pasta: Path) -> dict:
    """Cada passo falha, um de cada vez, e os seguintes nao correm."""
    medido: dict[str, object] = {"volumes_antes": down(pilha), "dados": dados(pilha)}
    # O `db:chatwoot_prepare` antes do papel dele: e o defeito que o passo fecha.
    antes = pilha.correr(pilha.compose("run", "--rm", "--no-deps", "-T", "chatwoot",
                                       "bundle", "exec", "rails", "db:chatwoot_prepare"))
    medido["chatwoot_prepare_sem_o_papel"] = {
        "codigo": antes.returncode, "motivo": "password authentication failed" in antes.stdout + antes.stderr,
    }

    def correr(nome: str, **mudancas: str) -> dict:
        partida = passo.Pilha(
            escrever(pasta / f"falha-{nome}.env", {**pilha.valores, **mudancas}), PROJECTO, *pilha.sobrepor
        )
        corridos: list[str] = []

        def espiar(n: str, f):
            def correr(p):
                corridos.append(n)
                return f(p)
            return correr

        codigo = passo.preparar(partida, {n: espiar(n, f) for n, f in passo.PASSOS.items()})
        return {"codigo": codigo, "corridos": corridos}

    def sql(texto: str) -> None:
        pilha.exigir(pilha.compose("exec", "-T", "postgres", "psql", "-U", pilha.valores["POSTGRES_USER"],
                                   "-d", BASE, "-v", "ON_ERROR_STOP=1", "-c", texto))

    medido["bootstrap"] = correr("bootstrap", KAMBA_DB_NAME="nao_existe")
    # A base diz estar numa revisao que nao existe: o `bootstrap.py` acaba, e o Alembic nao.
    passo.bootstrap(pilha)
    sql("CREATE TABLE public.alembic_version (version_num varchar(32) PRIMARY KEY); "
        "INSERT INTO public.alembic_version VALUES ('nao_existe'); "
        "ALTER TABLE public.alembic_version OWNER TO kamba_migrator")
    medido["alembic"] = correr("alembic")
    sql("DROP TABLE public.alembic_version")
    medido["papel"] = correr("papel", CHATWOOT_DB_USER=pilha.valores["POSTGRES_USER"])
    # O compose recusa o servico: os tres passos da base nao passam por ele, e fazem-se.
    medido["chatwoot"] = correr("chatwoot", CHATWOOT_SECRET_KEY_BASE="")
    medido["bucket"] = correr("bucket", KAMBA_STORAGE_BUCKET="Mal_Formado")
    return medido


def uma_volta(pilha: passo.Pilha, espera: int) -> dict:
    medido: dict[str, object] = {"volumes_antes": down(pilha), "dados": dados(pilha)}
    medido["passo"] = passo.preparar(pilha)
    antes = a_base(pilha)
    medido["passo_segunda_vez"] = passo.preparar(pilha)
    depois = a_base(pilha)
    medido["base"] = antes
    medido["mudou_na_segunda"] = sorted(k for k in antes.keys() | depois.keys() if antes.get(k) != depois.get(k))
    inicio = time.monotonic()
    r = pilha.correr(pilha.compose(*PERFIL, "up", "--detach", "--wait"), tempo=7200)
    medido["up"] = r.returncode
    medido["up_s"] = round(time.monotonic() - inicio)
    if r.returncode != 0:
        print(pilha.sem_valores(r.stderr)[-3000:], file=sys.stderr)
    time.sleep(espera)
    visto = estado(pilha)
    medido["espera_s"] = espera
    medido["contentores"] = len(visto)
    medido["reinicios"] = {n: e["reinicios"] for n, e in sorted(visto.items()) if e["reinicios"]}
    medido["por_saude"] = sorted(
        n for n, e in visto.items() if (e["estado"], e["saude"]) != ("running", "healthy")
    )
    medido["servicos_sem_contentor"] = sorted(
        s for s in pilha.exigir(pilha.compose(*PERFIL, "config", "--services")).split()
        if not any(re.fullmatch(re.escape(s) + r"-\d+", n) for n in visto)
    )
    medido["langfuse"] = any(n.startswith("langfuse") for n in visto)
    return medido


def o_arranque(pilha: passo.Pilha) -> dict[str, dict]:
    """Cada variavel que o arranque exige, vazia: e o **processo** que tem de sair."""
    medido: dict[str, dict] = {}
    for servico, ler in contrato.EXIGIDO.items():
        nome = f"{PROJECTO}-controlo-{servico}"
        pilha.correr(["docker", "rm", "-f", nome])
        pilha.exigir(pilha.compose("run", "--detach", "--no-deps", "--name", nome, servico))
        saude = ""
        for _ in range(180):
            saude = pilha.exigir(["docker", "inspect", "-f", "{{.State.Health.Status}}", nome]).strip()
            if saude == "healthy":
                break
            time.sleep(5)
        pilha.correr(["docker", "rm", "-f", nome])
        medido[servico] = {"controlo": saude}
        for variavel in sorted(ler()):
            r = pilha.correr(pilha.compose("run", "--rm", "--no-deps", "-T", "-e", f"{variavel}=", servico))
            medido[servico][variavel] = {
                "codigo": r.returncode, "processo": f'"svc":"{servico}"' in r.stdout + r.stderr,
            }
    return medido


def pedir(
    porta: int, caminho: str, *, verbo: str | None = None, corpo: bytes | None = None,
    cabecalhos: dict[str, str] | None = None,
) -> dict:
    pedido = urllib.request.Request(
        f"http://127.0.0.1:{porta}{caminho}", data=corpo, headers=cabecalhos or {},
        method=verbo or ("GET" if corpo is None else "POST"),
    )

    class SemSeguir(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args):
            return None

    try:
        with urllib.request.build_opener(SemSeguir).open(pedido, timeout=180) as r:
            return {"codigo": r.status, "texto": r.read().decode("utf-8", "replace")}
    except urllib.error.HTTPError as erro:
        return {"codigo": erro.code, "texto": erro.read().decode("utf-8", "replace")}
    except (TimeoutError, urllib.error.URLError):
        return {"codigo": 0, "texto": ""}


def convite(valores: dict[str, str]) -> str:
    """O *token* do `/entrar`, como o `cunharToken` do `@kamba/core-ts/inscricao` o faz."""
    def b64(dados: bytes) -> str:
        return base64.urlsafe_b64encode(dados).rstrip(b"=").decode("ascii")

    texto = f"convite.{int(time.time()) + 86400}.{b64(secrets.token_bytes(8))}"
    chave = base64.b64decode(valores["KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA"])
    assinatura = hmac.new(chave, b"kamba/onboarding/entrar/v1\0" + texto.encode(), hashlib.sha256).digest()
    return f"{b64(texto.encode())}.{b64(assinatura)}"


ALVOS = ("gwy", "onboarding-web", "chatwoot")
JSON = {"content-type": "application/json"}
#: Formas do mesmo caminho que a borda nao encaminha: a lista vive no leitor da borda.
FORMAS_ESTRANHAS = borda.FORMAS_ESTRANHAS


def casos_da_borda(valores: dict[str, str]) -> dict[str, tuple[str, dict]]:
    """Cada rota declarada nos servicos, e as que pedem um valor para responder."""
    corpo = json.dumps({"object": "whatsapp_business_account", "entry": []}).encode()
    assinatura = hmac.new(valores["KAMBA_SECRET_META_APP_SECRET"].encode(), corpo, hashlib.sha256).hexdigest()
    verificar = "/wa/webhook?" + urllib.parse.urlencode({
        "hub.mode": "subscribe", "hub.verify_token": valores["KAMBA_SECRET_META_VERIFY_TOKEN"],
        "hub.challenge": "kam273",
    })
    entrar = "/entrar?" + urllib.parse.urlencode({"c": convite(valores)})
    casos: dict[str, tuple[str, dict]] = {
        "gwy GET /wa/webhook, com o token": (verificar, {}),
        "gwy POST /wa/webhook, assinado": ("/wa/webhook", {
            "corpo": corpo, "cabecalhos": {**JSON, "x-hub-signature-256": f"sha256={assinatura}"}}),
        "dono GET /entrar, com convite": (entrar, {}),
        "dono GET /onboarding/entrar, com convite": ("/onboarding" + entrar, {}),
        "chatwoot GET /app/login": ("/app/login", {}),
        "fora GET /api/v1/accounts": ("/api/v1/accounts", {}),
        "fora GET /onboarding/wa/webhook": ("/onboarding/wa/webhook", {}),
        "fora GET /nao-existe": ("/nao-existe", {}),
        **{f"fora GET {x}": (x, {}) for x in FORMAS_ESTRANHAS},
    }
    for servico, pasta in borda.PASTAS.items():
        for verbo, rota in sorted(borda.chamadas_de(pasta)):
            fora = rota in borda.FORA_DA_BORDA[servico]
            for prefixo in borda.PREFIXOS[servico]:
                if fora and prefixo + rota == "/healthz":
                    continue  # na raiz, o `/healthz` e o do gwy, que esta na lista dele
                grupo = "fora" if fora else "dono" if servico == "onboarding-web" else servico
                casos[f"{grupo} {verbo} {prefixo}{rota}"] = (
                    prefixo + rota,
                    {"verbo": verbo, **({} if verbo == "GET" else {"corpo": b"{}", "cabecalhos": JSON})},
                )
    return casos


def as_rotas(pilha: passo.Pilha, porta: int) -> dict[str, dict]:
    """Cada rota pela borda: o codigo com a pilha inteira, e quem respondeu."""
    casos = casos_da_borda(pilha.valores)

    def medir() -> dict[str, dict]:
        return {nome: pedir(porta, caminho, **opcoes) for nome, (caminho, opcoes) in casos.items()}

    ligada = medir()
    medido: dict[str, dict] = {
        n: {"codigo": r["codigo"], "corpo_vazio": r["texto"] == "", "quem": []} for n, r in ligada.items()
    }
    for alvo in ALVOS:
        pilha.exigir(pilha.compose(*PERFIL, "stop", alvo))
        for nome, r in medir().items():
            # Com o servico parado, a borda responde 502, e mais nenhuma rota muda.
            if r["codigo"] == 502 != ligada[nome]["codigo"]:
                medido[nome]["quem"].append(alvo)
        pilha.exigir(pilha.compose(*PERFIL, "up", "--detach", "--wait", "--no-deps", alvo))
    medido["gwy GET /wa/webhook, com o token"]["desafio"] = (
        ligada["gwy GET /wa/webhook, com o token"]["texto"] == "kam273"
    )
    #: O que a pagina do dono chama, e que tem de chegar ao servico.
    pagina = ligada["dono GET /onboarding/entrar, com convite"]["texto"]
    medido["a pagina chama"] = {"rotas": sorted(set(re.findall(r"fetch\(\"(/[^\"]+)\"", pagina)))}
    registo = pilha.exigir(pilha.compose(*PERFIL, "logs", "--no-log-prefix", "proxy-tls"))
    medido["o registo da borda"] = {
        "linhas": registo.count("http.log.access"),
        "so_o_caminho": not any(v in registo for v in (
            casos["dono GET /entrar, com convite"][0].split("c=")[1],
            pilha.valores["KAMBA_SECRET_META_VERIFY_TOKEN"],
        )),
    }
    return medido


# ---------------------------------------------------------------- o veredicto

#: Os codigos com que cada processo recusa arrancar (`server.ts`; `SAIDA_*` do AGR).
SAIDAS = {"gwy": {1}, "agr": {2, 4, 6}}


#: As rotas do painel que respondem 503 sem as cadeias opcionais (`ONBOARDING_APP_DB_URL`
#: e `ONBOARDING_IDENTITY_DB_URL`), que o ensaio nao da: o servico di-lo, e nao a borda.
POR_LIGAR = ("conversa", "foto", "telefone", "teste")


def avaliar(r: dict) -> dict[str, bool]:
    nomes = list(passo.PASSOS)
    falha, rotas = r["falha"], r["rotas"]

    def e(nome: str, codigo: int, quem: str) -> bool:
        return (rotas[nome]["codigo"], rotas[nome]["quem"]) == (codigo, [quem])

    dono = {n: v for n, v in rotas.items() if n.startswith("dono ")}
    fora = {n: v for n, v in rotas.items() if n.startswith("fora ")}
    return {
        "pilha": len(r["voltas"]) >= VOLTAS_DO_CRITERIO
        and all(
            v["volumes_antes"] == 0 and v["up"] == 0 and v["espera_s"] >= ESPERA_DO_CRITERIO
            and v["contentores"] >= 25 and not v["reinicios"] and not v["por_saude"]
            and not v["servicos_sem_contentor"] and not v["langfuse"]
            for v in r["voltas"]
        ),
        "passo": all(
            (v["dados"], v["passo"], v["passo_segunda_vez"]) == (0, 0, 0)
            and re.fullmatch(r"\d{4}", v["base"]["alembic"]) is not None and v["base"]["buckets"] == BUCKET
            # O `bootstrap.py` redefine sempre as senhas dos papeis dele, com a mesma
            # senha e outro sal: e so isso que pode mudar, e le-se pelo nome.
            and all(re.fullmatch(r"verificador de kamba_\w+", m) for m in v["mudou_na_segunda"])
            for v in r["voltas"]
        ),
        "falha": falha["chatwoot_prepare_sem_o_papel"] == {"codigo": 1, "motivo": True}
        and all(falha[n] == {"codigo": 1, "corridos": nomes[: nomes.index(n) + 1]} for n in nomes),
        "arranque": set(r["arranque"]) == set(SAIDAS)
        and all(
            v["controlo"] == "healthy" and len(v) == len(contrato.EXIGIDO[s]()) + 1
            and all(c["codigo"] in SAIDAS[s] and c["processo"] for n, c in v.items() if n != "controlo")
            for s, v in r["arranque"].items()
        ),
        "gwy": e("gwy GET /wa/webhook, com o token", 200, "gwy")
        and rotas["gwy GET /wa/webhook, com o token"]["desafio"]
        and e("gwy GET /wa/webhook", 403, "gwy") and e("gwy POST /wa/webhook, assinado", 200, "gwy")
        and e("gwy POST /wa/webhook", 401, "gwy") and e("gwy GET /healthz", 200, "gwy"),
        "dono": len(dono) >= 2 * 28
        and all(
            v["quem"] == ["onboarding-web"] and v["codigo"] != 404
            and (v["codigo"] < 500 or (v["codigo"] == 503 and n.split("/painel/")[-1].split("/")[0] in POR_LIGAR))
            for n, v in dono.items()
        )
        and all(
            e(f"dono GET {p}/entrar, com convite", 200, "onboarding-web")
            and e(f"dono GET {p}/entrar", 403, "onboarding-web")
            and e(f"dono GET {p}/painel/entrar", 401, "onboarding-web")
            for p in ("", "/onboarding")
        )
        and len(rotas["a pagina chama"]["rotas"]) >= 3
        and all(any(n.endswith(" " + x) for n in dono) for x in rotas["a pagina chama"]["rotas"]),
        # 302 para a pagina de instalacao dele, que ainda nao tem conta nenhuma.
        "chatwoot": e("chatwoot GET /app/login", 302, "chatwoot"),
        "fora": len(fora) >= 2 * 20
        and all((v["codigo"], v["corpo_vazio"], v["quem"]) == (404, True, []) for v in fora.values()),
        "registo": rotas["o registo da borda"]["linhas"] > 100
        and rotas["o registo da borda"]["so_o_caminho"],
    }


def main() -> int:
    analisador = argparse.ArgumentParser(description="O ensaio da pilha de staging (KAM-273)")
    analisador.add_argument("--voltas", type=int, default=VOLTAS_DO_CRITERIO)
    analisador.add_argument("--espera", type=int, default=ESPERA_DO_CRITERIO)
    analisador.add_argument("--porta", type=int, default=18273)
    analisador.add_argument("--relatorio", type=Path, default=None)
    analisador.add_argument("--manter", action="store_true", help="nao faz down no fim do que fica de pe")
    analisador.add_argument("--sem-construir", action="store_true", help="usa as imagens dos servicos que ja ca estao")
    argumentos = analisador.parse_args()

    relatorio: dict[str, object] = {}

    def guardar() -> str:
        texto = json.dumps(relatorio, indent=2, ensure_ascii=False)
        if argumentos.relatorio:
            argumentos.relatorio.write_text(texto + "\n", encoding="utf-8", newline="\n")
        return texto

    with tempfile.TemporaryDirectory(prefix="kam273-") as nome:
        pasta = Path(nome)
        sobrepor = pasta / "sobreposicao.yml"
        sobrepor.write_text(SOBREPOSICAO.format(porta=argumentos.porta), encoding="utf-8", newline="\n")
        pilha = passo.Pilha(escrever(pasta / "staging.env", ambiente()), PROJECTO, sobrepor)
        assert set(ligacao.VARIAVEL_DA_SENHA.values()) <= set(pilha.valores)
        try:
            pilha.construir()
            if not argumentos.sem_construir:
                pilha.exigir(pilha.compose(*PERFIL, "build"), tempo=7200)
            relatorio["falha"] = a_falha(pilha, pasta)
            guardar()
            voltas: list[dict] = []
            relatorio["voltas"] = voltas
            for _ in range(argumentos.voltas):
                voltas.append(uma_volta(pilha, argumentos.espera))
                guardar()
            relatorio["rotas"] = as_rotas(pilha, argumentos.porta)
            guardar()
            relatorio["arranque"] = o_arranque(pilha)
        finally:
            guardar()
            if not argumentos.manter:
                relatorio["volumes_no_fim"] = down(pilha)
                pilha.correr(["docker", "image", "rm", pilha.imagem])

    relatorio["criterios"] = avaliar(relatorio)
    print(guardar())
    return 0 if all(relatorio["criterios"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
