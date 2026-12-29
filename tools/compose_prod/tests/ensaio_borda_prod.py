"""A borda de `prod` corre na imagem dela, pelo *digest* (KAM-285).

    python tools/compose_prod/tests/ensaio_borda_prod.py [--relatorio FICHEIRO]

Levanta, numa rede Docker propria, a imagem do `proxy-tls` do compose de `prod` com o
`caddy/Caddyfile`, e no lugar de cada servico um Caddy da mesma imagem que responde com
o nome dele e o caminho que recebeu. A porta da borda sai so em `127.0.0.1`. Mede:

- **a validacao** das quatro bordas pelo proprio servidor (`caddy validate`): a de `prod`,
  a de *staging* e as duas geradas para o k3s;
- **as rotas**, da lista fechada: cada rota que o `gwy` e o `onboarding-web` declaram no
  codigo, por cada porta da borda, chega ao servico certo e no caminho dele; o que a
  lista fechada deixa de fora, e o inexistente, da 404 da borda;
- **a forma**: as formas da lista do leitor, e as mesmas formas sobre o *webhook*, o
  painel e as paginas, dao 404 da borda;
- **a politica** (KAM-593): `/privacidade` da 404 sem o ficheiro, e serve-o, e so a ele, quando existe;
- **o registo**: um valor na consulta, outro no `Referer` e outro na consulta do `Location` que os servicos
  devolvem nao aparecem em linha nenhuma.

Sai 0 com todos os veredictos verdadeiros, 1 com algum falso, 2 sem Docker. O
relatorio nao leva enderecos, portas nem os valores do registo.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RAIZ / "tools"))
from compose_prod.tests import borda_staging as borda  # noqa: E402

PROD = RAIZ / "infra/compose/caddy/Caddyfile"
BORDAS = {
    "prod": PROD,
    "staging": RAIZ / "infra/compose/staging/Caddyfile",
    "k3s": RAIZ / "infra/k3s/staging/Caddyfile",
    "k3s de prod": RAIZ / "infra/k3s/prod/Caddyfile",
}
#: Os servicos que a borda de `prod` encaminha, e as portas do leitor.
SERVICOS = ("gwy", "chatwoot", "onboarding-web")
SIMULADO = """{
\tadmin off
\tauto_https off
}
:3000, :3003 {
\theader Location "/destino?v=VALOR_DO_LOCATION"
\trespond "{system.hostname} {http.request.orig_uri}" 200
}
"""
#: Um caminho servido por cada porta da borda, para as formas.
SERVIDOS = ("/wa/webhook", "/app/login", "/entrar", "/onboarding/entrar")

#: O painel do Chatwoot, um caminho por cada rota da lista (KAM-590).
DO_CHATWOOT = tuple(r.replace("*", "x") for _, r, _ in borda.DO_CHATWOOT)


def imagem() -> str:
    """A imagem do `proxy-tls` no compose de `prod`, com o *digest*."""
    compose = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")
    achado = re.search(r"(?ms)^  proxy-tls:\n.*?^    image: (\S+@sha256:[0-9a-f]{64})$", compose)
    if achado is None:
        raise SystemExit("ensaio_borda_prod: o proxy-tls do compose de prod nao tem imagem com digest")
    return achado[1]


def docker(*argumentos: str, verificar: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["docker", *argumentos], capture_output=True, text=True, encoding="utf-8")
    if verificar and r.returncode != 0:
        raise RuntimeError(f"docker {argumentos[0]}: {r.stderr.strip()}")
    return r


def validar(img: str) -> dict[str, int]:
    return {
        nome: docker(
            "run", "--rm", "-v", f"{caminho}:/etc/caddy/Caddyfile:ro", img,
            "caddy", "validate", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile",
            verificar=False,
        ).returncode
        for nome, caminho in BORDAS.items()
    }


def pedir(porta: int, caminho: str, verbo: str = "GET", cabecalhos: dict[str, str] | None = None) -> dict:
    pedido = urllib.request.Request(
        f"http://127.0.0.1:{porta}{caminho}", headers=cabecalhos or {}, method=verbo,
        data=b"{}" if verbo not in ("GET", "DELETE") else None,
    )

    class SemSeguir(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args):
            return None

    try:
        with urllib.request.build_opener(SemSeguir).open(pedido, timeout=30) as r:
            return {"codigo": r.status, "texto": r.read().decode("utf-8", "replace")}
    except urllib.error.HTTPError as erro:
        return {"codigo": erro.code, "texto": erro.read().decode("utf-8", "replace")}


def formas(caminho: str) -> list[str]:
    """As formas do mesmo caminho que a borda recusa: barra dupla, `.` e `..`, barra codificada."""
    cabeca, _, cauda = caminho.rpartition("/")
    return [
        "/" + caminho,
        f"{cabeca}/./{cauda}",
        f"{cabeca}/x/../{cauda}",
        f"{cabeca or '/x'}%2f{cauda}",
        f"{cabeca}/%2e/{cauda}",
    ]


def casos() -> dict[str, tuple[str, str, str | None]]:
    """`nome: (verbo, caminho, servico e caminho que o servico recebe | None para 404 da borda)`."""
    saida: dict[str, tuple[str, str, str | None]] = {
        **{f"chatwoot GET {c}": ("GET", c, f"chatwoot {c}") for c in DO_CHATWOOT},
        **{f"fora GET {c}": ("GET", c, None) for c in borda.DO_CHATWOOT_FORA},
        "fora GET /nao-existe": ("GET", "/nao-existe", None),
        "fora GET /onboarding/wa/webhook": ("GET", "/onboarding/wa/webhook", None),
    }
    for servico in ("gwy", "onboarding-web"):
        for verbo, rota in sorted(borda.chamadas_de(borda.PASTAS[servico])):
            # A pagina que liga o numero nao esta na borda de `prod` (KAM-557).
            fora = rota in borda.FORA_DA_BORDA[servico] or (servico == "onboarding-web" and rota in borda.DO_GUIA)
            for prefixo in borda.PREFIXOS[servico]:
                if fora and prefixo + rota == "/healthz":
                    continue  # na raiz, o `/healthz` e o do gwy, que esta na lista dele
                esperado = None if fora else f"{servico} {rota}"
                saida[f"{'fora' if fora else servico} {verbo} {prefixo}{rota}"] = (verbo, prefixo + rota, esperado)
    for forma in borda.FORMAS_ESTRANHAS + tuple(f for s in SERVIDOS for f in formas(s)):
        saida[f"forma GET {forma}"] = ("GET", forma, None)
    return saida


def correr() -> dict:
    img = imagem()
    sufixo = secrets.token_hex(3)
    rede = f"kam285-{sufixo}"
    nomes = [f"kam285-{s}-{sufixo}" for s in SERVICOS] + [f"kam285-borda-{sufixo}"]
    with tempfile.TemporaryDirectory() as pasta:
        simulado = Path(pasta) / "Caddyfile"
        publico = Path(pasta) / "publico"
        publico.mkdir()
        (publico / "LEIA-ME.md").write_text("nao se serve", encoding="utf-8")
        for caminho in (Path(pasta), publico):
            caminho.chmod(0o755)
        destino = secrets.token_urlsafe(12)
        simulado.write_text(SIMULADO.replace("VALOR_DO_LOCATION", destino), encoding="utf-8")
        relatorio: dict = {"imagem": img, "validacao": validar(img)}
        try:
            docker("network", "create", rede)
            for servico, nome in zip(SERVICOS, nomes):
                docker("run", "-d", "--name", nome, "--hostname", servico, "--network", rede,
                       "--network-alias", servico, "-v", f"{simulado}:/etc/caddy/Caddyfile:ro", img)
            docker("run", "-d", "--name", nomes[-1], "--network", rede, "-p", "127.0.0.1::8443",
                   "-v", f"{PROD}:/etc/caddy/Caddyfile:ro", "-v", f"{publico}:/srv/publico:ro", img)
            porta = int(docker("port", nomes[-1], "8443/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1])
            for _ in range(60):
                try:
                    if pedir(porta, "/healthz")["codigo"] == 200:
                        break
                except (urllib.error.URLError, ConnectionError, TimeoutError):
                    pass
                time.sleep(1)

            medidos: dict[str, dict] = {}
            for nome, (verbo, caminho, esperado) in casos().items():
                r = pedir(porta, caminho, verbo)
                quem = r["texto"] if r["texto"].split(" ", 1)[0] in SERVICOS else ""
                medidos[nome] = {
                    "codigo": r["codigo"], "quem": quem,
                    "certo": (r["codigo"], quem) == ((200, esperado) if esperado else (404, "")),
                }
            relatorio["casos"] = medidos

            # KAM-593: sem ficheiro, 404; com ele, e so ele, pelo caminho exacto.
            politica = {"sem_texto": pedir(porta, "/privacidade")["codigo"]}
            (publico / "privacidade.html").write_text("<p>POLITICA</p>", encoding="utf-8")
            politica["com_texto"] = [(r := pedir(porta, "/privacidade?c=1"))["codigo"], r["texto"]]
            politica["fora"] = sorted({pedir(porta, c)["codigo"] for c in (
                "/privacidade/", "/privacidade.html", "/privacidade/LEIA-ME.md", "/LEIA-ME.md", "/onboarding/privacidade")})
            relatorio["politica"] = politica

            consulta, referer = secrets.token_urlsafe(12), secrets.token_urlsafe(12)
            registada = pedir(porta, f"/entrar?c={consulta}", cabecalhos={"Referer": f"http://borda/entrar?c={referer}"})
            linhas = docker("logs", nomes[-1]).stderr
            acesso = [json.loads(x) for x in linhas.splitlines() if '"http.log.access' in x]
            relatorio["registo"] = {
                "pedido": registada["codigo"],
                "linhas_de_acesso": len(acesso),
                "sem_os_tres_valores": all(v not in linhas for v in (consulta, referer, destino)),
                "uri_do_pedido": acesso[-1]["request"]["uri"] if acesso else None,  # o ultimo pedido e este
                "com_referer": sum("Referer" in a["request"].get("headers", {}) for a in acesso),
                "location_do_pedido": (acesso[-1].get("resp_headers", {}).get("Location") if acesso else None),
            }
        finally:
            for nome in nomes:
                docker("rm", "-f", nome, verificar=False)
            docker("network", "rm", rede, verificar=False)
    return relatorio


def avaliar(r: dict) -> dict[str, bool]:
    def de(prefixo: str) -> list[dict]:
        return [m for n, m in r["casos"].items() if n.split(" ", 1)[0] in prefixo]

    registo = r["registo"]
    return {
        "validacao": set(r["validacao"].values()) == {0},
        "rotas": all(m["certo"] for m in de(("gwy", "onboarding-web", "chatwoot", "fora"))),
        "forma": len(de(("forma",))) > 0 and all(m["certo"] for m in de(("forma",))),
        "politica": r["politica"] == {"sem_texto": 404, "com_texto": [200, "<p>POLITICA</p>"], "fora": [404]},
        "registo": registo["linhas_de_acesso"] > 0 and registo["sem_os_tres_valores"]
        and registo["uri_do_pedido"] == "/entrar?" and registo["com_referer"] == 0
        and registo["location_do_pedido"] == ["/destino?"],
    }


def main() -> int:
    analisador = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    analisador.add_argument("--relatorio", type=Path, help="onde escrever o relatorio em JSON")
    argumentos = analisador.parse_args()
    if docker("version", verificar=False).returncode != 0:
        print("ensaio_borda_prod: sem Docker", file=sys.stderr)
        return 2
    relatorio = correr()
    relatorio["veredictos"] = avaliar(relatorio)
    if argumentos.relatorio:
        argumentos.relatorio.write_text(json.dumps(relatorio, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    grupos: dict[str, list[int]] = {}
    for nome, m in relatorio["casos"].items():
        grupos.setdefault(nome.split(" ", 1)[0], []).append(m["codigo"])
    print(f"ensaio_borda_prod: imagem {relatorio['imagem']}")
    print(f"ensaio_borda_prod: caddy validate {relatorio['validacao']}")
    for grupo, codigos in sorted(grupos.items()):
        print(f"ensaio_borda_prod: {grupo}: {len(codigos)} pedidos, codigos {sorted(set(codigos))}")
    print(f"ensaio_borda_prod: registo {json.dumps({k: v for k, v in relatorio['registo'].items()})}")
    print(f"ensaio_borda_prod: veredictos {json.dumps(relatorio['veredictos'])}")
    return 0 if all(relatorio["veredictos"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
