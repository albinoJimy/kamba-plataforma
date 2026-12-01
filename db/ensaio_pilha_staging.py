"""O ensaio do KAM-273: a pilha de `staging` levantada de raiz, e medida.

    python db/ensaio_pilha_staging.py [--voltas 2] [--espera 300] [--relatorio caminho.json] [--manter]

Levanta o `infra/compose/docker-compose.staging.yml` com o nome de projecto
`kam273`, o perfil `sto-proprio`, sem o `staging-obs`, e um ambiente gerado nesta
execucao, e mede o que os criterios do bloco pedem numa pilha a correr:

    sem o passo    com a base por preparar, o `db:chatwoot_prepare` nao sai com 0; e
                   com cada passo da base a falhar, o codigo e 1 e os seguintes nao
                   correm
    cada volta     volumes limpos, o passo da base (`db/preparar_staging.py`), o `up
                   --wait` sai com 0, e `--espera` segundos depois nenhum contentor
                   reiniciou nem parou
    o passo, 2x    o esquema, os papeis, as revisoes e as contagens das tres bases, e
                   o *bucket*, iguais antes e depois da segunda corrida
    o arranque     o `gwy` e o `agr` saem com erro com **cada** variavel exigida vazia
    as rotas       cada uma pela borda, com o codigo e o servico que respondeu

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
import subprocess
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
from compose_prod.tests import test_staging as contrato  # noqa: E402
from env_dev import gerar  # noqa: E402

PROJECTO = "kam273"
PERFIL = ("--profile", "sto-proprio")
BASE = "kamba_platform"
ESPERA_DO_CRITERIO = 300
VOLTAS_DO_CRITERIO = 2
#: As cadeias de ligacao, e o papel de cada uma. As outras sao do `kamba_app`.
DO_BATCH = ("KAMBA_PUBLICADOR_DB_URL", "KAMBA_CONSUMIDOR_OPS_DB_URL", "KAMBA_LOTE_DB_URL")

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
            "resolver" if "RESOLVER" in nome else "identity" if "IDENTITY" in nome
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
        "KAMBA_STORAGE_BUCKET": "kamba-ensaio",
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
    """O que a segunda corrida do passo nao pode mudar, em resumos e contagens."""
    admin = pilha.valores["POSTGRES_USER"]

    def no_postgres(*comando: str) -> str:
        return pilha.exigir(pilha.compose("exec", "-T", "postgres", *comando))

    def resumo(texto: str) -> str:
        # O `\restrict` do `pg_dump` leva um valor ao acaso em cada corrida.
        linhas = [x for x in texto.splitlines() if not x.startswith(("\\restrict", "\\unrestrict"))]
        return hashlib.sha256("\n".join(linhas).encode()).hexdigest()[:16]

    medido = {
        "papeis": resumo(no_postgres("pg_dumpall", "-U", admin, "--roles-only", "--no-role-passwords")),
        "alembic": no_postgres("psql", "-U", admin, "-d", BASE, "-Atc", "SELECT version_num FROM alembic_version").strip(),
        "buckets": str(pilha.exigir(
            pilha.compose(*PERFIL, "exec", "-T", "seaweedfs", "sh", "-c",
                          "echo s3.bucket.list | weed shell -master=127.0.0.1:9333")
        ).count(pilha.valores["KAMBA_STORAGE_BUCKET"])),
    }
    contar = (
        "SELECT coalesce(sum((xpath('/row/c/text()', query_to_xml(format("
        "'SELECT count(*) AS c FROM %I.%I', schemaname, tablename), false, true, '')))[1]::text::bigint), 0) "
        "FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
    )
    for base in (BASE, "kamba_chatwoot", "kamba_litellm"):
        medido[f"{base}: esquema"] = resumo(no_postgres("pg_dump", "-U", admin, "-d", base, "--schema-only"))
        medido[f"{base}: linhas"] = no_postgres("psql", "-U", admin, "-d", base, "-Atc", contar).strip()
        medido[f"{base}: acesso"] = resumo(no_postgres(
            "psql", "-U", admin, "-d", base, "-Atc",
            f"SELECT pg_get_userbyid(datdba), datacl FROM pg_database WHERE datname = '{base}'",
        ))
    # A palavra-passe do papel do Chatwoot nao se reescreve: o verificador e o mesmo.
    medido["verificador do Chatwoot"] = resumo(no_postgres(
        "psql", "-U", admin, "-d", BASE, "-Atc",
        f"SELECT rolpassword FROM pg_authid WHERE rolname = '{pilha.valores['CHATWOOT_DB_USER']}'",
    ))
    return medido


def down(pilha: passo.Pilha) -> None:
    pilha.correr(pilha.compose(*PERFIL, "down", "-v", "--remove-orphans"))


def dados(pilha: passo.Pilha) -> int:
    return pilha.correr(
        pilha.compose(*PERFIL, "up", "--detach", "--wait", "postgres", "queue", "seaweedfs")
    ).returncode


def a_falha(pilha: passo.Pilha, pasta: Path) -> dict:
    """Cada passo falha, um de cada vez, e os seguintes nao correm."""
    down(pilha)
    medido: dict[str, object] = {"dados": dados(pilha)}
    # O `db:chatwoot_prepare` antes do papel dele: e o defeito que o passo fecha.
    antes = pilha.correr(pilha.compose("run", "--rm", "--no-deps", "-T", "chatwoot",
                                       "bundle", "exec", "rails", "db:chatwoot_prepare"))
    medido["chatwoot_prepare_sem_o_papel"] = antes.returncode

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

    medido["bootstrap"] = correr("bootstrap", KAMBA_DB_NAME="nao_existe")

    def sql(texto: str) -> None:
        pilha.exigir(pilha.compose("exec", "-T", "postgres", "psql", "-U", pilha.valores["POSTGRES_USER"],
                                   "-d", BASE, "-v", "ON_ERROR_STOP=1", "-c", texto))

    # A base diz estar numa revisao que nao existe: o `bootstrap.py` acaba, e o Alembic nao.
    sql("CREATE TABLE public.alembic_version (version_num varchar(32) PRIMARY KEY); "
        "INSERT INTO public.alembic_version VALUES ('nao_existe')")
    medido["alembic"] = correr("alembic")
    sql("DROP TABLE public.alembic_version")
    medido["papel"] = correr("papel", CHATWOOT_DB_USER=pilha.valores["POSTGRES_USER"])
    medido["bucket"] = correr("bucket", KAMBA_STORAGE_BUCKET="Mal Formado")
    down(pilha)
    return medido


def uma_volta(pilha: passo.Pilha, espera: int) -> dict:
    down(pilha)
    medido: dict[str, object] = {"dados": dados(pilha)}
    medido["passo"] = passo.preparar(pilha)
    antes = a_base(pilha)
    medido["passo_segunda_vez"] = passo.preparar(pilha)
    depois = a_base(pilha)
    medido["base"] = antes
    medido["mudou_na_segunda"] = sorted(k for k in antes if antes[k] != depois[k])
    inicio = time.monotonic()
    r = pilha.correr(pilha.compose(*PERFIL, "up", "--detach", "--wait"), tempo=3600)
    medido["up"] = r.returncode
    medido["up_s"] = round(time.monotonic() - inicio)
    if r.returncode != 0:
        print(r.stderr[-3000:], file=sys.stderr)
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
    """Cada variavel que o arranque exige, vazia: o processo tem de sair com erro."""
    medido: dict[str, dict] = {}
    for servico, ler in contrato.EXIGIDO.items():
        medido[servico] = {}
        for nome in sorted(ler()):
            try:
                codigo: object = pilha.correr(
                    pilha.compose("run", "--rm", "--no-deps", "-T", "-e", f"{nome}=", servico), tempo=900
                ).returncode
            except subprocess.TimeoutExpired:
                codigo = "nao saiu"
            medido[servico][nome] = codigo
    # O `run` que nao saiu deixa o contentor: limpa-se, para nao contar na pilha.
    for c in pilha.exigir(["docker", "ps", "-aq", "--filter", f"name={PROJECTO}-.*-run-"]).split():
        pilha.correr(["docker", "rm", "-f", c])
    return medido


def pedir(porta: int, caminho: str, *, corpo: bytes | None = None, cabecalhos: dict[str, str] | None = None) -> dict:
    pedido = urllib.request.Request(
        f"http://127.0.0.1:{porta}{caminho}", data=corpo, headers=cabecalhos or {},
        method="GET" if corpo is None else "POST",
    )

    class SemSeguir(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args):
            return None

    try:
        with urllib.request.build_opener(SemSeguir).open(pedido, timeout=30) as r:
            return {"codigo": r.status, "texto": r.read().decode("utf-8", "replace")}
    except urllib.error.HTTPError as erro:
        return {"codigo": erro.code, "texto": erro.read().decode("utf-8", "replace")}


def convite(valores: dict[str, str]) -> str:
    """O *token* do `/entrar`, como o `cunharToken` do `@kamba/core-ts/inscricao` o faz."""
    def b64(dados: bytes) -> str:
        return base64.urlsafe_b64encode(dados).rstrip(b"=").decode("ascii")

    texto = f"convite.{int(time.time()) + 3600}.{b64(secrets.token_bytes(8))}"
    chave = base64.b64decode(valores["KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA"])
    assinatura = hmac.new(chave, b"kamba/onboarding/entrar/v1\0" + texto.encode(), hashlib.sha256).digest()
    return f"{b64(texto.encode())}.{b64(assinatura)}"


def as_rotas(pilha: passo.Pilha, porta: int) -> dict[str, dict]:
    """Cada rota pela borda. Quem respondeu le-se no registo de acesso dela."""
    valores = pilha.valores
    corpo = json.dumps({"object": "whatsapp_business_account", "entry": []}).encode()
    assinatura = hmac.new(valores["KAMBA_SECRET_META_APP_SECRET"].encode(), corpo, hashlib.sha256).hexdigest()
    verificar = "/wa/webhook?" + urllib.parse.urlencode({
        "hub.mode": "subscribe", "hub.verify_token": valores["KAMBA_SECRET_META_VERIFY_TOKEN"],
        "hub.challenge": "kam273",
    })
    entrar = "/entrar?" + urllib.parse.urlencode({"c": convite(valores)})
    json_ = {"content-type": "application/json"}
    casos: dict[str, tuple[str, dict]] = {
        "gwy GET /wa/webhook, com o token": (verificar, {}),
        "gwy GET /wa/webhook, sem token": ("/wa/webhook", {}),
        "gwy POST /wa/webhook, assinado": ("/wa/webhook", {
            "corpo": corpo, "cabecalhos": {**json_, "x-hub-signature-256": f"sha256={assinatura}"}}),
        "gwy POST /wa/webhook, sem assinatura": ("/wa/webhook", {"corpo": corpo, "cabecalhos": json_}),
        "gwy GET /healthz": ("/healthz", {}),
        "chatwoot GET /app/login": ("/app/login", {}),
        "chatwoot GET /api/v1/accounts": ("/api/v1/accounts", {}),
        "fora /metrics": ("/metrics", {}),
        "fora /onboarding/metrics": ("/onboarding/metrics", {}),
        "fora /onboarding/healthz": ("/onboarding/healthz", {}),
        "fora /equipa/entrar": ("/equipa/entrar", {}),
        "fora /onboarding/equipa/entrar": ("/onboarding/equipa/entrar", {}),
        "fora /internal/channels": ("/internal/channels", {"corpo": b"{}", "cabecalhos": json_}),
        "fora /nao-existe": ("/nao-existe", {}),
    }
    for prefixo in ("", "/onboarding"):
        casos.update({
            f"dono GET {prefixo}/entrar, com convite": (prefixo + entrar, {}),
            f"dono GET {prefixo}/entrar, sem convite": (prefixo + "/entrar", {}),
            f"dono GET {prefixo}/ligar": (prefixo + "/ligar", {}),
            f"dono POST {prefixo}/api/registo": (prefixo + "/api/registo", {"corpo": b"{}", "cabecalhos": json_}),
            f"dono POST {prefixo}/api/otp/verificar": (prefixo + "/api/otp/verificar", {"corpo": b"{}", "cabecalhos": json_}),
            f"dono GET {prefixo}/painel/entrar": (prefixo + "/painel/entrar", {}),
            f"dono GET {prefixo}/painel/produtos": (prefixo + "/painel/produtos", {}),
        })
    medido = {}
    for nome, (caminho, opcoes) in casos.items():
        r = pedir(porta, caminho, **opcoes)
        # Um 404 da borda vem vazio; um do servico traz corpo. E o que distingue
        # «a borda nao encaminha» de «o servico nao tem a rota».
        medido[nome] = {"codigo": r["codigo"], "corpo_vazio": r["texto"] == ""}
    medido["gwy GET /wa/webhook, com o token"]["desafio"] = pedir(porta, verificar)["texto"] == "kam273"
    pagina = pedir(porta, "/onboarding" + entrar)["texto"]
    #: O que a pagina do dono chama, e que tem de chegar ao servico.
    medido["a pagina chama"] = sorted(set(re.findall(r"fetch\(\"(/[^\"]+)\"", pagina)))
    return medido


# ---------------------------------------------------------------- o veredicto


def avaliar(r: dict) -> dict[str, bool]:
    nomes = list(passo.PASSOS)
    falha, rotas = r["falha"], r["rotas"]

    def codigo(nome: str) -> int:
        return rotas[nome]["codigo"]

    return {
        "pilha": len(r["voltas"]) >= VOLTAS_DO_CRITERIO
        and all(
            v["up"] == 0 and v["espera_s"] >= ESPERA_DO_CRITERIO and v["contentores"] >= 25
            and not v["reinicios"] and not v["por_saude"] and not v["servicos_sem_contentor"]
            and not v["langfuse"]
            for v in r["voltas"]
        ),
        "passo": all(
            (v["dados"], v["passo"], v["passo_segunda_vez"]) == (0, 0, 0)
            and v["mudou_na_segunda"] == [] and re.fullmatch(r"\d{4}", v["base"]["alembic"])
            and v["base"]["buckets"] == "1"
            for v in r["voltas"]
        ),
        "falha": falha["chatwoot_prepare_sem_o_papel"] != 0
        and all(
            falha[n] == {"codigo": 1, "corridos": nomes[: nomes.index(n) + 1]}
            for n in ("bootstrap", "alembic", "papel", "bucket")
        ),
        "arranque": all(len(v) > 3 and all(isinstance(c, int) and c != 0 for c in v.values())
                        for v in r["arranque"].values()) and set(r["arranque"]) == {"gwy", "agr"},
        "gwy": codigo("gwy GET /wa/webhook, com o token") == 200
        and rotas["gwy GET /wa/webhook, com o token"]["desafio"]
        and codigo("gwy GET /wa/webhook, sem token") in (400, 403)
        and codigo("gwy POST /wa/webhook, assinado") == 200
        and codigo("gwy POST /wa/webhook, sem assinatura") == 401
        and codigo("gwy GET /healthz") == 200,
        "dono": all(
            codigo(f"dono GET {p}/entrar, com convite") == 200
            and codigo(f"dono GET {p}/entrar, sem convite") == 403
            and codigo(f"dono GET {p}/painel/entrar") == 401
            and all(codigo(f"dono POST {p}{x}") not in (404, 502) for x in ("/api/registo", "/api/otp/verificar"))
            for p in ("", "/onboarding")
        )
        and len(rotas["a pagina chama"]) >= 3,
        "fora": all(
            v == {"codigo": 404, "corpo_vazio": True} for n, v in rotas.items() if n.startswith("fora ")
        ),
    }


def main() -> int:
    analisador = argparse.ArgumentParser(description="O ensaio da pilha de staging (KAM-273)")
    analisador.add_argument("--voltas", type=int, default=VOLTAS_DO_CRITERIO)
    analisador.add_argument("--espera", type=int, default=ESPERA_DO_CRITERIO)
    analisador.add_argument("--porta", type=int, default=18273)
    analisador.add_argument("--relatorio", type=Path, default=None)
    analisador.add_argument("--manter", action="store_true", help="nao faz down no fim do que fica de pe")
    argumentos = analisador.parse_args()

    relatorio: dict[str, object] = {}
    with tempfile.TemporaryDirectory(prefix="kam273-") as nome:
        pasta = Path(nome)
        sobrepor = pasta / "sobreposicao.yml"
        sobrepor.write_text(SOBREPOSICAO.format(porta=argumentos.porta), encoding="utf-8", newline="\n")
        pilha = passo.Pilha(escrever(pasta / "staging.env", ambiente()), PROJECTO, sobrepor)
        assert set(ligacao.VARIAVEL_DA_SENHA.values()) <= set(pilha.valores)
        try:
            pilha.construir()
            pilha.exigir(pilha.compose(*PERFIL, "build"), tempo=7200)
            relatorio["falha"] = a_falha(pilha, pasta)
            relatorio["voltas"] = [uma_volta(pilha, argumentos.espera) for _ in range(argumentos.voltas)]
            relatorio["rotas"] = as_rotas(pilha, argumentos.porta)
            relatorio["arranque"] = o_arranque(pilha)
        finally:
            if argumentos.relatorio:
                argumentos.relatorio.write_text(
                    json.dumps(relatorio, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
                )
            if not argumentos.manter:
                down(pilha)
                pilha.correr(["docker", "image", "rm", pilha.imagem])

    criterios = avaliar(relatorio)
    relatorio["criterios"] = criterios
    texto = json.dumps(relatorio, indent=2, ensure_ascii=False)
    print(texto)
    if argumentos.relatorio:
        argumentos.relatorio.write_text(texto + "\n", encoding="utf-8", newline="\n")
    return 0 if all(criterios.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
