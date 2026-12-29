"""O STO pela borda, contra o servidor a correr (KAM-255).

    python tools/compose_prod/tests/ensaio_sto_publico.py [--relatorio FICHEIRO]

Levanta, numa rede Docker propria, o `seaweedfs` da imagem do compose de `prod`, pelo
*digest*, com o comando dele e um par de credenciais aleatorio, e as tres bordas (a de
`prod`, a de *staging* e a gerada para o k3s) na imagem do `proxy-tls`. A borda do k3s
confia nos cabecalhos de quem lhe fala de uma rede privada, como atras do Traefik. As
portas saem so em `127.0.0.1`.

Os objectos escrevem-se pelo servidor, com o par de administracao. Os URLs assinam-se
pela porta do STO (`criar_storage_s3(...).sign_url`), com o endpoint publico de um
nome reservado (`.invalid`), em `https`, como o AGR os assina (`assinador_publico`). O
pedido vai a borda com esse `Host` e os cabecalhos que o Traefik acrescenta. Mede, em
cada borda:

- **o positivo**: o URL assinado de um objecto da classe `arte` de A abre o objecto,
  com a CSP `sandbox` e o `nosniff`;
- **o isolamento, pela assinatura**: o URL de A com a chave de um objecto de B, com a
  de outro objecto de A, com a assinatura trocada, expirado, ou com outro `Host`, da
  403 do servidor, sem os bytes de B;
- **so leitura, pela borda**: uma escrita (`PUT`, `POST`, `DELETE`), uma listagem (a
  raiz, o *bucket*, o prefixo), uma consola, outra classe, um `HEAD`, um parametro a
  mais e uma credencial no `Authorization` dao o 404 da borda, sem chegar ao servidor;
- **o `Host`**: um `X-Forwarded-Host` forjado nao muda o que o servidor confere, e um
  URL assinado para o endpoint interno, com o `Host` dele, da o 404 da borda.

O corte do `Cookie` e do `Set-Cookie` **nao** se mede aqui: a 4.48 ignora um e nunca manda
o outro. Quem o prende e o leitor da borda (`borda_staging.STO_COMO`), que levanta com
qualquer linha a menos.

Sai 0 com todos os casos certos, 1 com algum errado, 2 sem Docker. O relatorio nao leva
enderecos, portas, chaves nem URLs assinados.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

RAIZ = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RAIZ / "tools"))
sys.path.insert(0, str(RAIZ / "libs/py-core/src"))
from compose_prod.tests import ensaio_borda_prod as borda_prod  # noqa: E402
from kamba_core.storage import (  # noqa: E402
    Ctx,
    DestinoDeArmazenamento,
    ObjectRef,
    StorageConfig,
    criar_storage_s3,
)
from kamba_core.storage import sigv4  # noqa: E402

COMPOSE = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")
BUCKET = "kamba-ensaio"
REGIAO = "ensaio"
#: O nome que o navegador ve. Reservado (RFC 2606): nunca resolve fora deste ensaio.
PUBLICO = "sto.kamba.invalid"
#: O que o Traefik acrescenta ao pedido, a frente da borda do k3s.
DO_TRAEFIK = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": PUBLICO, "X-Forwarded-Port": "443"}
#: O comando do `seaweedfs` do compose de `prod`, sem o mTLS do gRPC (KAM-257), que nao
#: toca no S3 da 8333: as *flags* que a borda ve sao estas. Desde o KAM-252, as
#: identidades vem do ficheiro que o `identidades.sh` escreve, pelo mesmo passo de `prod`:
#: a de administracao e a do painel, so de escrita na `media_imagem`.
COMANDO = (
    "server", "-dir=/data", "-s3", "-s3.port=8333", "-master.volumeSizeLimitMB=256",
    "-ip=127.0.0.1", "-ip.bind=127.0.0.1", "-s3.ip.bind=0.0.0.0", "-s3.port.iceberg=0", "-s3.port.lance=0",
    "-s3.config=/tmp/s3/identidades.json",
)
IDENTIDADES = RAIZ / "infra/compose/seaweedfs/identidades.sh"


def imagem_do_armazenamento() -> str:
    achado = re.search(r"(?ms)^  seaweedfs:\n.*?^    image: (\S+@sha256:[0-9a-f]{64})$", COMPOSE)
    if achado is None:
        raise SystemExit("ensaio_sto_publico: o seaweedfs do compose de prod nao tem imagem com digest")
    return achado[1]


def comando_confere() -> bool:
    """As *flags* acima sao as do compose de `prod`: uma que mude avermelha aqui."""
    bloco = re.search(r"(?ms)^  seaweedfs:\n.*?^    command:\n((?:      (?:- |# )[^\n]*\n)+)", COMPOSE)
    linhas = [x.strip() for x in bloco[1].splitlines()] if bloco else []
    lidas = tuple(x.removeprefix("- ").strip('"') for x in linhas if not x.startswith("#"))
    return lidas == COMANDO


class Cofre:
    def __init__(self, chave: str, segredo: str) -> None:
        self._valores = {"storage_access_key_id": chave, "storage_secret_access_key": segredo}

    def get(self, nome: str) -> str:
        return self._valores[nome]


def pedir(url: str, verbo: str = "GET", cabecalhos: dict[str, str] | None = None, corpo: bytes | None = None) -> dict:
    pedido = urllib.request.Request(url, headers=cabecalhos or {}, method=verbo, data=corpo)

    class SemSeguir(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args):
            return None

    try:
        with urllib.request.build_opener(SemSeguir).open(pedido, timeout=30) as r:
            return {"codigo": r.status, "corpo": r.read(), "cabecalhos": dict(r.headers)}
    except urllib.error.HTTPError as erro:
        return {"codigo": erro.code, "corpo": erro.read(), "cabecalhos": dict(erro.headers)}


def esperar(url: str) -> None:
    for _ in range(90):
        try:
            if pedir(url)["codigo"] in (200, 403, 404):
                return
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(1)
    raise RuntimeError("o servico nao respondeu")


def chave(tenant: str, classe: str) -> str:
    return f"t/{tenant}/{classe}/2026/12/{uuid.uuid4()}"


def correr() -> dict:
    caddy, armazenamento = borda_prod.imagem(), imagem_do_armazenamento()
    sufixo = secrets.token_hex(3)
    rede, nome_sto = f"kam255-{sufixo}", f"kam255-sto-{sufixo}"
    bordas = {b: f"kam255-{b}-{sufixo}" for b in borda_prod.BORDAS}
    acesso, segredo = "K" + secrets.token_hex(10).upper(), secrets.token_urlsafe(30)
    # O par do painel (KAM-252): a forma que o `contrato.py` gera.
    painel_acesso, painel_segredo = f"kamba-painel-{secrets.token_hex(4)}", secrets.token_hex(24)
    credenciais = sigv4.Credenciais(acesso, segredo)
    relatorio: dict = {"imagens": {"proxy-tls": caddy, "seaweedfs": armazenamento}, "comando_de_prod": comando_confere()}
    try:
        borda_prod.docker("network", "create", rede)
        borda_prod.docker(
            "run", "-d", "--name", nome_sto, "--network", rede, "--network-alias", "seaweedfs",
            "-p", "127.0.0.1::8333", "-e", f"AWS_ACCESS_KEY_ID={acesso}", "-e", f"AWS_SECRET_ACCESS_KEY={segredo}",
            "-e", f"KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID={painel_acesso}",
            "-e", f"KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY={painel_segredo}",
            "-e", f"WEED_S3_SSE_KEK={secrets.token_hex(32)}",
            "-e", f"KAMBA_STORAGE_BUCKET={BUCKET}", "--user", "1000:1000",
            "-v", f"{IDENTIDADES}:/opt/kamba/identidades.sh:ro",
            "--entrypoint", "/bin/sh", armazenamento, "/opt/kamba/identidades.sh", "/entrypoint.sh", *COMANDO,
        )
        for borda, nome in bordas.items():
            borda_prod.docker(
                "run", "-d", "--name", nome, "--network", rede, "-p", "127.0.0.1::8443",
                "-v", f"{borda_prod.BORDAS[borda]}:/etc/caddy/Caddyfile:ro", caddy,
            )

        def porta(nome: str, interna: str) -> int:
            return int(borda_prod.docker("port", nome, interna).stdout.strip().splitlines()[0].rsplit(":", 1)[1])

        directo = f"http://127.0.0.1:{porta(nome_sto, '8333/tcp')}"
        esperar(f"{directo}/healthz")

        def administrar(verbo: str, caminho: str, corpo: bytes = b"") -> int:
            url = f"{directo}{caminho}"
            assinados = sigv4.assinar_pedido(
                metodo=verbo, url=url, corpo=corpo, credenciais=credenciais, regiao=REGIAO,
                agora=datetime.datetime.now(datetime.UTC),
            )
            return pedir(url, verbo, {k: v for k, v in assinados.items() if k != "host"}, corpo)["codigo"]

        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        objectos = {
            "a": (a, chave(a, "arte"), b"JPEG-DE-A-" + secrets.token_bytes(16)),
            "a2": (a, chave(a, "arte"), b"JPEG-DE-A2-" + secrets.token_bytes(16)),
            "b": (b, chave(b, "arte"), b"JPEG-DE-B-" + secrets.token_bytes(16)),
            "a_outra_classe": (a, chave(a, "media_imagem"), b"FOTO-DE-A-" + secrets.token_bytes(16)),
        }
        relatorio["preparacao"] = {"bucket": administrar("PUT", f"/{BUCKET}")} | {
            nome: administrar("PUT", f"/{BUCKET}/{k}", dados) for nome, (_, k, dados) in objectos.items()
        }

        def assinador(agora: datetime.datetime | None = None, endpoint: str = f"https://{PUBLICO}", cofre=None):
            config = StorageConfig(
                endpoint=endpoint, bucket=BUCKET, regiao=REGIAO,
                destino=DestinoDeArmazenamento(country="AO", provider="seaweedfs", apd_ref=None),
            )
            return criar_storage_s3(
                config=config, secrets=cofre or Cofre(acesso, segredo), agora=(lambda: agora) if agora else None,
            )

        def url_de(
            nome: str, agora: datetime.datetime | None = None, endpoint: str = f"https://{PUBLICO}", cofre=None,
        ) -> str:
            tenant, k, _ = objectos[nome]
            return assinador(agora, endpoint, cofre).sign_url(Ctx(tenant), ObjectRef(k, 0), ttl_seconds=300)

        url_a = url_de("a")
        _, k_a, bytes_a = objectos["a"]
        caminho_a = urlsplit(url_a).path
        consulta_a = urlsplit(url_a).query
        trocada = re.sub(r"X-Amz-Signature=[0-9a-f]", lambda m: m[0][:-1] + ("0" if m[0][-1] != "0" else "1"), consulta_a)
        velho = datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=1)
        escrita = sigv4.assinar_pedido(
            metodo="PUT", url=f"https://{PUBLICO}{caminho_a}", corpo=b"x", credenciais=credenciais,
            regiao=REGIAO, agora=datetime.datetime.now(datetime.UTC),
        )
        listagem = sigv4.assinar_pedido(
            metodo="GET", url=f"https://{PUBLICO}/{BUCKET}?list-type=2&prefix=t%2F", credenciais=credenciais,
            regiao=REGIAO, agora=datetime.datetime.now(datetime.UTC),
        )
        sem_host = {k: v for k, v in escrita.items() if k != "host"}

        def de(url: str) -> str:
            partes = urlsplit(url)
            return partes.path + ("?" + partes.query if partes.query else "")

        #: nome: (verbo, caminho com a consulta, cabecalhos a mais, o esperado)
        #: o esperado: "objecto" (200 e os bytes de A), "servidor" (403 dele), "borda" (404 dela).
        casos: dict[str, tuple[str, str, dict[str, str], str]] = {
            "positivo: o URL assinado de A": ("GET", de(url_a), {}, "objecto"),
            "positivo: com um X-Forwarded-Host forjado": ("GET", de(url_a), {"X-Forwarded-Host": "outro.invalid"}, "objecto"),
            "positivo: com o cookie do painel": ("GET", de(url_a), {"Cookie": "sessao=x"}, "objecto"),
            "isolamento: o URL de A com a chave de B": ("GET", f"/{BUCKET}/{objectos['b'][1]}?{consulta_a}", {}, "servidor"),
            "isolamento: o URL de A com outro objecto de A": ("GET", f"/{BUCKET}/{objectos['a2'][1]}?{consulta_a}", {}, "servidor"),
            "isolamento: a assinatura trocada": ("GET", f"{caminho_a}?{trocada}", {}, "servidor"),
            "isolamento: expirado": ("GET", de(url_de("a", velho)), {}, "servidor"),
            "isolamento: outro Host": ("GET", de(url_a), {"Host": "outro.invalid"}, "servidor"),
            # O par do painel so escreve na `media_imagem` (KAM-252): a forma passa a borda e
            # o servidor recusa a leitura.
            "isolamento: o URL de A assinado com o par do painel": (
                "GET", de(url_de("a", cofre=Cofre(painel_acesso, painel_segredo))), {}, "servidor",
            ),
            # Um URL assinado para o endpoint interno, com o Host dele: nao se abre de fora.
            "interno: o URL assinado para o seaweedfs": (
                "GET", de(url_de("a", endpoint="http://seaweedfs:8333")), {"Host": "seaweedfs:8333"}, "borda",
            ),
            "escrita: PUT com o URL de leitura": ("PUT", de(url_a), {}, "borda"),
            "escrita: PUT com credencial": ("PUT", caminho_a, sem_host, "borda"),
            "escrita: POST de um multipart": ("POST", f"{caminho_a}?uploads", {}, "borda"),
            "escrita: DELETE com o URL de leitura": ("DELETE", de(url_a), {}, "borda"),
            "listagem: a raiz": ("GET", "/", {}, "borda"),
            "listagem: o bucket": ("GET", f"/{BUCKET}", {}, "borda"),
            "listagem: o bucket, com credencial": (
                "GET", f"/{BUCKET}?list-type=2&prefix=t%2F", {k: v for k, v in listagem.items() if k != "host"}, "borda",
            ),
            "listagem: o prefixo do tenant": ("GET", f"/{BUCKET}/t/{a}/", {}, "borda"),
            "listagem: o prefixo com a consulta de A": ("GET", f"/{BUCKET}/t/{a}/arte/2026/12/?{consulta_a}", {}, "borda"),
            "consola: o estado do servidor": ("GET", "/status", {}, "borda"),
            "consola: o cluster": ("GET", "/cluster/status", {}, "borda"),
            "consola: a interface": ("GET", "/ui/index.html", {}, "borda"),
            "outra classe: a foto de A, assinada": ("GET", de(url_de("a_outra_classe")), {}, "borda"),
            "metodo: HEAD com o URL de A": ("HEAD", de(url_a), {}, "borda"),
            "consulta: um parametro a mais": ("GET", de(url_a) + "&response-content-type=text%2Fhtml", {}, "borda"),
            "consulta: o acl": ("GET", f"{caminho_a}?acl&{consulta_a}", {}, "borda"),
            "consulta: sem assinatura": ("GET", caminho_a, {}, "borda"),
            "credencial: o URL de A com um Authorization": ("GET", de(url_a), {"Authorization": escrita["authorization"]}, "borda"),
        }
        assert all(not c.startswith("http") for _, c, _, _ in casos.values())

        medidas: dict[str, dict] = {}
        for borda, nome in bordas.items():
            base = f"http://127.0.0.1:{porta(nome, '8443/tcp')}"
            esperar(base + "/nao-existe")
            for caso, (verbo, caminho, extra, esperado) in casos.items():
                cabecalhos = {"Host": PUBLICO, **(DO_TRAEFIK if borda == "k3s" else {}), **extra}
                r = pedir(base + caminho, verbo, cabecalhos, b"x" if verbo in ("PUT", "POST") else None)
                corpo = r["corpo"]
                quem = "borda" if r["codigo"] == 404 and not corpo else (
                    "objecto" if r["codigo"] == 200 and corpo == bytes_a else (
                        "servidor" if r["codigo"] == 403 and b"<Error>" in corpo else "outro"
                    )
                )
                cab = {k.lower(): v for k, v in r["cabecalhos"].items()}
                medida = {"codigo": r["codigo"], "quem": quem, "certo": quem == esperado}
                if esperado == "objecto":
                    medida["csp_sandbox"] = cab.get("content-security-policy") == "default-src 'none'; sandbox"
                    medida["nosniff"] = cab.get("x-content-type-options") == "nosniff"
                    medida["sem_cookie"] = "set-cookie" not in cab
                    # A 4.48 diz a versao no `Server` e o dono no `Seaweed-X-Amz-Owner`.
                    medida["sem_servidor"] = "server" not in cab and not any(k.startswith("seaweed-") for k in cab)
                    medida["certo"] = medida["certo"] and all(
                        medida[k] for k in ("csp_sandbox", "nosniff", "sem_cookie", "sem_servidor")
                    )
                if esperado == "servidor":
                    medida["sem_bytes_de_b"] = objectos["b"][2] not in corpo
                    medida["certo"] = medida["certo"] and medida["sem_bytes_de_b"]
                medidas[f"{borda} | {caso}"] = medida
        relatorio["casos"] = medidas
        # O positivo directo, sem borda: o servidor confere o mesmo URL com o Host do navegador.
        relatorio["controlo_sem_borda"] = pedir(directo + de(url_a), cabecalhos={"Host": PUBLICO})["codigo"]
    finally:
        for nome in (*bordas.values(), nome_sto):
            borda_prod.docker("rm", "-f", nome, verificar=False)
        borda_prod.docker("network", "rm", rede, verificar=False)
    return relatorio


def avaliar(r: dict) -> dict[str, bool]:
    casos = r["casos"]

    def grupo(prefixo: str) -> bool:
        escolhidos = [m for n, m in casos.items() if n.split(" | ", 1)[1].startswith(prefixo)]
        return len(escolhidos) > 0 and all(m["certo"] for m in escolhidos)

    return {
        "preparacao": set(r["preparacao"].values()) == {200} and r["comando_de_prod"],
        "controlo_sem_borda": r["controlo_sem_borda"] == 200,
        "positivo": grupo("positivo"),
        "isolamento": grupo("isolamento"),
        "so_leitura": all(grupo(g) for g in (
            "escrita", "listagem", "consola", "outra classe", "metodo", "consulta", "credencial", "interno",
        )),
        "tres_bordas": {n.split(" | ", 1)[0] for n in casos} == set(borda_prod.BORDAS),
    }


def main() -> int:
    analisador = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    analisador.add_argument("--relatorio", type=Path, help="onde escrever o relatorio em JSON")
    argumentos = analisador.parse_args()
    if borda_prod.docker("version", verificar=False).returncode != 0:
        print("ensaio_sto_publico: sem Docker", file=sys.stderr)
        return 2
    relatorio = correr()
    relatorio["veredictos"] = avaliar(relatorio)
    if argumentos.relatorio:
        argumentos.relatorio.write_text(json.dumps(relatorio, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for nome, m in relatorio["casos"].items():
        print(f"ensaio_sto_publico: {'certo ' if m['certo'] else 'ERRADO'} {m['codigo']} {m['quem']:8} {nome}")
    print(f"ensaio_sto_publico: veredictos {json.dumps(relatorio['veredictos'])}")
    return 0 if all(relatorio["veredictos"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
