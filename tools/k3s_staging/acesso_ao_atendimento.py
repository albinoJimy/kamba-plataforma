"""Uma pessoa entra no painel do atendimento de `staging`, com um acesso dado como em producao (KAM-590).

    python -m k3s_staging --root .. acesso-ao-atendimento --ambiente staging --ssh root@<no> --chave <ficheiro>

Ferramenta de medicao, nao gate. Corre no no, com o Ruby do `release prod dar-acesso` e do `tirar-acesso`, sem o copiar: o
que se mede e o que a producao vai correr. Os comandos do `release prod` continuam a recusar `staging`. Mede:

1. o painel abre pelo endereco publico, com o codigo dele;
2. a pessoa ficticia recebe um endereco, que deixa escolher a palavra-passe uma so vez, e entra;
3. ve so a loja de teste, le as conversas dela, nao e administradora e nao cria *webhooks*;
4. tirado o acesso, a sessao aberta acaba, ja nao entra, e quem atendia antes continua.

**Nao mexe em conversas nem escreve a clientes.** A pessoa tira-se no fim, tambem quando a medicao falha. Se a ligacao cair
a meio, corre-se outra vez: apanha a mesma pessoa e tira-a. Nao diz o endereco, a palavra-passe nem os nomes de quem atende.
Codigo de saida: 0 tudo certo, 1 alguma coisa falsa ou por acabar, 2 recusa.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

from . import aplicar, atendimento, fonte, gerar, valores

#: O dominio nao existe: ninguem recebe nada.
EMAIL = "medicao-kam-590@exemplo.invalid"

CORPO = r'''
import urllib.error, urllib.parse, urllib.request

espaco_nome = ESPEC["espaco"]["metadata"]["name"]
PESSOA = {"tenant": ESPEC["tenant"], "email": ESPEC["email"]}
certos, falsos = 0, 0


class Parou(Exception):
    pass


def ver(o_que, certo):
    global certos, falsos
    certos, falsos = certos + bool(certo), falsos + (not certo)
    print("acesso: %s  %s" % ("sim" if certo else "NAO", o_que), flush=True)
    return certo


def no_chatwoot(ruby, **mais):
    """O que sai pode levar o endereco de entrada: so se diz o nome do erro."""
    feito = kubectl("-n", espaco_nome, "exec", "-i", "deployment/chatwoot", "-c", "chatwoot", "--",
                    *(ESPEC["lancador"] + ["bundle", "exec", "rails", "runner", ESPEC[ruby]]),
                    entrada=json.dumps(dict(PESSOA, **mais)), tempo=300)
    for linha in reversed(feito.stdout.strip().splitlines()):
        try:
            r = json.loads(linha)
        except ValueError:
            continue
        if feito.returncode == 0 and isinstance(r, dict):
            if "erro" in r:
                raise Parou("o Chatwoot recusou o `%s`: %s" % (ruby, r["erro"]))
            return r
        break
    raise Parou("o Chatwoot nao fez o `%s` (codigo %d)" % (ruby, feito.returncode))


class SemSeguir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def pedir(verbo, caminho, corpo=None, sessao=None):
    pedido = urllib.request.Request(base + caminho, method=verbo, data=None if corpo is None else json.dumps(corpo).encode(),
                                    headers=dict({"Content-Type": "application/json"}, **(sessao or {})))
    try:
        r = urllib.request.build_opener(SemSeguir).open(pedido, timeout=60)
    except urllib.error.HTTPError as erro:
        r = erro
    except OSError as erro:
        raise Parou("o endereco publico nao respondeu (%s)" % type(erro).__name__)
    texto = r.read().decode("utf-8", "replace")
    try:
        lido = json.loads(texto)
    except ValueError:
        lido = None
    return r.getcode(), {n.lower(): v for n, v in r.headers.items()}, lido if isinstance(lido, dict) else {}, texto


def entrar(senha):
    estado, cabecalhos, _, _ = pedir("POST", "/auth/sign_in", {"email": ESPEC["email"], "password": senha})
    return estado, {n: cabecalhos.get(n, "") for n in ("access-token", "client", "uid", "token-type")}


def quem_atende():
    return sorted(p for p in no_chatwoot("acessos")["pessoas"] if p[1] != ESPEC["email"])


dado, sessao, senha = False, None, "Aa1!" + secrets.token_urlsafe(18)
try:
    antes = quem_atende()
    dado = True
    r = no_chatwoot("dar", nome="Medicao KAM-590", todas=False)
    endereco = urllib.parse.urlsplit(r.get("endereco", ""))
    if not ver("o acesso deu um endereco a pessoa", bool(endereco.netloc)):
        raise Parou("sem endereco: a pessoa ficticia atende outra loja?")
    base = "%s://%s" % (endereco.scheme, endereco.netloc)
    estado, _, _, pagina = pedir("GET", "/app/login")
    codigo = re.search(r'<script[^>]+src="(/[^"]+\.js)"', pagina)
    ver("o painel abre", estado == 200 and codigo is not None and pedir("GET", codigo.group(1))[0] == 200)
    ver("a pagina de escolher a palavra-passe abre", pedir("GET", endereco.path + "?" + endereco.query)[0] == 200)
    bilhete = urllib.parse.parse_qs(endereco.query).get("reset_password_token", [""])[0]
    escolha = {"reset_password_token": bilhete, "password": senha, "password_confirmation": senha}
    ver("a pessoa escolhe a palavra-passe", pedir("PUT", "/auth/password", escolha)[0] == 200)
    ver("o endereco so serve uma vez", pedir("PUT", "/auth/password", escolha)[0] == 422)
    estado, sessao = entrar(senha)
    if not ver("a pessoa entra", estado == 200):
        raise Parou("a entrada respondeu %d" % estado)
    contas = pedir("GET", "/api/v1/profile", sessao=sessao)[2].get("accounts", [])
    if not ver("ve uma so loja, e nao e administradora", [c.get("role") for c in contas] == ["agent"]):
        raise Parou("o perfil nao e o esperado")
    ver("e a loja de teste", str(contas[0].get("name")).endswith("kamba-" + ESPEC["tenant"]))
    loja = "/api/v1/accounts/%d" % contas[0]["id"]
    ver("le as conversas da loja", pedir("GET", loja + "/conversations?status=all", sessao=sessao)[0] == 200)
    ver("nao cria webhooks", pedir("POST", loja + "/webhooks", {"webhook": {"url": "https://exemplo.invalid"}}, sessao)[0] == 401)
except Parou as parou:
    ver("a medicao chegou ao fim: %s" % parou, False)
finally:
    if dado:
        try:
            ver("o acesso tirou-se, e a pessoa saiu do Chatwoot", no_chatwoot("tirar").get("pessoa") == "apagada")
            if sessao is not None:
                ver("a sessao aberta acabou", pedir("GET", "/api/v1/profile", sessao=sessao)[0] == 401)
                ver("e ja nao entra", entrar(senha)[0] == 401)
            ver("quem atendia antes continua (%d)" % len(antes), quem_atende() == antes)
        except Parou as parou:
            ver("a pessoa ficticia tirou-se; se nao, corra outra vez: %s" % parou, False)
print("acesso: fim, %d de %d" % (certos, certos + falsos))
sys.exit(1 if falsos else 0)
'''


def guiao(ambiente: str, kubectl: list[str]) -> str:
    # Aqui e nao no topo: o `release` importa este pacote.
    from release.atendimento import ACESSOS, DAR, TIRAR

    # As duas travas do `segredos`, e nada do que ele le ou escreve a seguir.
    preludio = valores.GUIAO[: valores.GUIAO.index("\nespaco = kubectl(")].replace('"segredos: "', '"acesso: "')
    especificacao = {
        "ambiente": ambiente, "kubectl": kubectl, "espaco": gerar.espaco(), "lancador": list(fonte.LANCADOR),
        "tenant": atendimento.TENANT, "email": EMAIL, "dar": DAR, "tirar": TIRAR, "acessos": ACESSOS,
    }
    codificada = base64.b64encode(json.dumps(especificacao).encode()).decode()
    return preludio.replace("@ESPEC@", codificada) + "\n" + CORPO


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    aplicar.exigir_staging(opcoes.ambiente, {})
    if transporte is None:
        transporte = valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"]), tempo=1200, em_directo=True)


def argumentos(analisador: argparse.ArgumentParser) -> None:
    atendimento.argumentos(analisador)
    # O `lote` passa-a a todas.
    analisador.add_argument("--reserva", help="o id de uma reserva que ja se tem (`reserva tomar`): mede dentro dela (KAM-468)")
