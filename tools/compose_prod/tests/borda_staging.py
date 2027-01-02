"""O leitor da borda e das rotas que os servicos declaram (KAM-273, KAM-285).

Le as duas bordas, a de *staging* e a de `prod`, que tem a mesma forma sem o `pay`.
So leitura, e nunca adivinha: uma forma que nao conhece **levanta**, no Caddyfile e
no codigo. Quem o usa e o `test_staging.py` e o `test_borda_prod.py`, ao lado, o
`ensaio_borda_prod.py` e o `db/ensaio_pilha_staging.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
GWY = RAIZ / "services/gwy/src"
ONBOARDING = RAIZ / "services/onboarding-web/src"
PAY = RAIZ / "services/pay/src"

# ------------------------------------------------------------- o Caddyfile


class BordaInesperada(AssertionError):
    """O Caddyfile tem uma coisa que este leitor nao conhece: nao se adivinha."""


def _exigir(condicao: bool, onde: str) -> None:
    if not condicao:
        raise BordaInesperada(onde)


def _arvore(texto: str) -> list[tuple[str, list]]:
    """Os blocos do Caddyfile: `(cabeca, filhos)`, pela ordem."""
    raiz: list[tuple[str, list]] = []
    pilha = [raiz]
    for linha in texto.splitlines():
        limpa = linha.strip()
        if not limpa or limpa.startswith("#"):
            continue
        if limpa == "}":
            pilha.pop()
            continue
        filhos: list = []
        pilha[-1].append((limpa.removesuffix("{").strip(), filhos))
        if limpa.endswith("{"):
            pilha.append(filhos)
    _exigir(len(pilha) == 1, "chavetas por fechar")
    return raiz


def _expandir(nos: list, fragmentos: dict[str, list]) -> list[tuple[str, list]]:
    saida: list[tuple[str, list]] = []
    for cabeca, filhos in nos:
        palavras = cabeca.split()
        if palavras[:1] == ["import"]:
            def trocar(ns: list, arg: str) -> list:
                return [(c.replace("{args[0]}", arg), trocar(f, arg)) for c, f in ns]
            saida += trocar(fragmentos[palavras[1]], palavras[2])
        else:
            saida.append((cabeca, _expandir(filhos, fragmentos)))
    return saida


#: Onde cada servico escuta: a borda so encaminha para esta porta.
PORTAS = {"gwy": "3000", "onboarding-web": "3003", "chatwoot": "3000", "pay": "3030", "privacidade": "8080"}
#: O bloco global e o registo do sitio, por inteiro: nenhum dos dois muda sem se ver.
REGISTO = [
    ("output stderr", []),
    ("format filter", [
        ("request>uri regexp \\?.*$ ?", []), ("request>headers>Referer delete", []),
        ("resp_headers>Location regexp \\?.*$ ?", []), ("wrap json", []),
    ]),
]
GLOBAL = [("auto_https off", []), ("admin 127.0.0.1:2019", []), ("log", REGISTO)]
FORMA = "vars_regexp {http.request.orig_uri} (?i)^[^?]*(%2f|%5c|%2e|\\\\|//|/\\.{1,2}(/|\\?|$))"
#: Formas do mesmo caminho que a borda nao encaminha (ver o Caddyfile). Os dois
#: ensaios que correm a imagem pedem-nas.
FORMAS_ESTRANHAS = (
    "/painel/produtos/x%2fy", "/painel/produtos/%2e%2e/entrar", "//entrar", "/painel/./entrar",
    "/painel/../entrar", "/onboarding/painel/produtos/x%5cy",
    "/painel/produtos/x%2Fy", "/painel/produtos/%2E%2E/entrar", "/painel/produtos/x\\..\\entrar",
    "/painel/produtos/.", "/painel/produtos/..", "/painel/produtos/..?a=b",
)
#: E as que passam: a consulta nao conta para a forma.
FORMAS_SIMPLES = ("/entrar?c=a%2fb/../c", "/wa/webhook?hub.mode=subscribe&x=%2E%5c", "/painel/produtos/x.y")
DENTRO_DO_PROXY = {"lb_policy round_robin", "header_up X-Forwarded-Proto {scheme}"}
#: O Chatwoot conta as entradas falhadas pelo `Forwarded`, se vier: a borda tira-o sempre (KAM-590).
DENTRO_DO_CHATWOOT = {"header_up -Forwarded"}

# ------------------------------------------------- o STO pela borda (KAM-255)

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
#: O pedido que a borda deixa chegar ao armazenamento, no `orig_uri`: um `GET` a um
#: objecto da classe `arte`, com a consulta do `presignar_get` por inteiro e por ordem.
STO_URI = (
    "^/[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]/t/" + _UUID + "/arte/[0-9]{4}/(0[1-9]|1[0-2])/" + _UUID
    + "\\?X-Amz-Algorithm=AWS4-HMAC-SHA256"
    "&X-Amz-Credential=(?:[A-Za-z0-9._~-]|%[0-9A-F]{2}){1,128}%2F[0-9]{8}%2F[a-z0-9-]{1,63}%2Fs3%2Faws4_request"
    "&X-Amz-Date=[0-9]{8}T[0-9]{6}Z&X-Amz-Expires=[0-9]{1,3}&X-Amz-SignedHeaders=host"
    "&X-Amz-Signature=[0-9a-f]{64}$"
)
#: O bloco por inteiro: nenhuma linha dele muda sem se ver, e nenhum outro sitio o tem.
STO_QUEM = [
    ("method GET", []),
    ("vars_regexp {http.request.orig_uri} " + STO_URI, []),
    ("not header Authorization *", []),
    ("not host seaweedfs", []),
]
STO_COMO = [
    ("reverse_proxy seaweedfs:8333", [
        ("header_up -Cookie", []), ("header_up -X-Forwarded-Host", []), ("header_down -Set-Cookie", []),
        ("header_down -Server", []), ("header_down -Seaweed-*", []),
        ("header_down Content-Security-Policy \"default-src 'none'; sandbox\"", []),
        ("header_down X-Content-Type-Options nosniff", []),
    ]),
]
#: A regra que o leitor devolve para ela: nao e um caminho, e nenhum caminho a casa.
STO = ("", "<objecto da classe arte por URL assinado>", "seaweedfs")

Regra = tuple[str, str, str]  # (prefixo que se corta, padrao, servico)


def regras(texto: str) -> list[Regra]:
    """O que a borda encaminha. So a forma que este ficheiro usa; outra levanta.

    Le-se o ficheiro **todo**: um segundo sitio, uma porta que nao e a do servico,
    uma directiva a mais dentro de um `handle` ou a falta do `respond 404` do fim
    levantam aqui, e nao passam caladas.
    """
    arvore = _arvore(texto)
    fragmentos = {c.strip("()"): f for c, f in arvore if c.startswith("(")}
    _exigir([c for c, _ in arvore] == ["", "(onboarding)", ":8443"], "os blocos de topo")
    _exigir(arvore[0][1] == GLOBAL, "o bloco global")
    sitio = _expandir(arvore[2][1], fragmentos)
    _exigir([c for c, _ in sitio] == ["log", "route"], "o sitio")
    _exigir(sitio[0][1] == REGISTO, "o registo do sitio")
    dentro = sitio[1][1]
    # A forma do caminho confere-se primeiro, e so depois se encaminha.
    _exigir(
        dentro[:2] == [(f"@forma_estranha {FORMA}", []), ("handle @forma_estranha", [("respond 404", [])])],
        "a recusa da forma estranha, e em primeiro lugar",
    )

    def ler(nos: list, prefixo: str) -> list[Regra]:
        # O que nao e nenhum dos acima nao existe, e vai no fim.
        _exigir(nos[-1:] == [("handle", [("respond 404", [])])], f"o 404 do fim de {prefixo or 'o sitio'}")
        nomes: dict[str, list[str]] = {}
        saida: list[Regra] = []
        for cabeca, filhos in nos[:-1]:
            directiva, *resto = cabeca.split()
            if cabeca == "@sto_publico":
                _exigir(prefixo == "" and filhos == STO_QUEM, "o pedido do STO")
            elif cabeca == "handle @sto_publico":
                _exigir(prefixo == "" and filhos == STO_COMO, "o encaminhamento do STO")
                saida.append(STO)
            elif cabeca == "handle /privacidade" and filhos == PRIVACIDADE_DA_BORDA:
                _exigir(prefixo == "", "a pagina da politica")
                saida.append(DA_BORDA)
            elif directiva.startswith("@"):
                _exigir(resto[:1] == ["path"] and len(resto) > 1 and not filhos, cabeca)
                nomes[directiva] = resto[1:]
            elif directiva == "handle_path":
                _exigir(prefixo == "" and len(resto) == 1 and resto[0].endswith("/*"), cabeca)
                saida += ler(filhos, resto[0].removesuffix("/*"))
            else:
                _exigir(directiva == "handle" and len(resto) == 1 and len(filhos) == 1, cabeca)
                ((accao, opcoes),) = filhos
                palavras = accao.split()
                _exigir(len(palavras) == 2 and palavras[0] == "reverse_proxy", accao)
                servico, _, porta = palavras[1].partition(":")
                ditas = {c for c, _ in opcoes}
                _exigir(ditas == DENTRO_DO_CHATWOOT if servico == "chatwoot" else ditas <= DENTRO_DO_PROXY, accao)
                _exigir(PORTAS.get(servico) == porta, accao)
                for padrao in nomes[resto[0]] if resto[0].startswith("@") else resto:
                    _exigir("*" not in padrao.removesuffix("/*"), padrao)
                    saida.append((prefixo, padrao, servico))
        return saida

    return ler(dentro[2:], "")


def casa(padrao: str, caminho: str) -> bool:
    if padrao.endswith("/*"):
        return caminho.startswith(padrao[:-1])
    return caminho == padrao


def destinos(lidas: list[Regra], caminho: str) -> list[str]:
    """Os servicos para onde um pedido a este caminho vai. Mais de um e ambiguo."""
    return [
        servico for prefixo, padrao, servico in lidas
        if caminho.startswith(prefixo) and casa(prefixo + padrao, caminho)
    ]


# ---------------------------------------------- as rotas, lidas do codigo


class RotaPorLer(AssertionError):
    """Uma chamada a uma aplicacao Hono que este leitor nao sabe ler. Nunca se ignora."""


#: Os processos que nao sao o `server.ts` do pacote: outro servico, outra porta.
OUTROS_PROCESSOS = {
    ONBOARDING: ("lote", "lote.ts", "provisionamento", "provisionamento.ts"),
    GWY: (),
    PAY: (),
}
VERBOS = ("get", "post", "put", "patch", "delete")
#: O que uma aplicacao Hono tem e nao declara rota.
SEM_ROTA = ("fetch", "onError", "notFound", "request")
_CHAMADA = re.compile(r"\b(\w+)\.(\w+)\(\s*([^\s,()]*)")


def _sem_comentarios(texto: str) -> str:
    return re.sub(r"(?m)^\s*(//|\*|/\*).*$", "", texto)


def _constante(nome: str, ficheiro: Path) -> str:
    texto = ficheiro.read_text(encoding="utf-8")
    achado = re.search(rf"(?m)^(?:export )?const {nome}(?:: \w+)? = \"([^\"]+)\"(?: as const)?;", texto)
    if achado is not None:
        return achado[1]
    origem = re.search(rf"import \{{[^}}]*\b{nome}\b[^}}]*\}} from \"(\.[^\"]+)\"", texto)
    if origem is None:
        raise RotaPorLer(f"{ficheiro.name}: nao sei o que e {nome}")
    return _constante(nome, (ficheiro.parent / origem[1]).resolve())


def rotas_do_texto(texto: str, ficheiro: Path) -> set[tuple[str, str]]:
    """`(verbo, caminho)` de cada rota, com `:id` trocado por `x`."""
    limpo = _sem_comentarios(texto)
    aplicacoes = set(re.findall(r"\b(?:const|let|var) (\w+)(?:: \w+)? = new Hono\b", limpo))
    aplicacoes |= set(re.findall(r"\b(\w+): Hono\b", limpo))
    if not aplicacoes and "new Hono" in limpo:
        raise RotaPorLer(f"{ficheiro.name}: uma aplicacao Hono sem nome")
    achadas: set[tuple[str, str]] = set()
    for receptor, verbo, primeiro in _CHAMADA.findall(limpo):
        if receptor not in aplicacoes or verbo in SEM_ROTA:
            continue
        if verbo == "route" and primeiro == '"/"':
            continue
        if verbo not in VERBOS:
            raise RotaPorLer(f"{ficheiro.name}: {receptor}.{verbo}(")
        literal = re.fullmatch(r"[\"'](/[^\"']*)[\"']", primeiro)
        if literal is not None:
            caminho = literal[1]
        elif re.fullmatch(r"[A-Z][A-Z0-9_]*", primeiro):
            caminho = _constante(primeiro, ficheiro)
        else:
            raise RotaPorLer(f"{ficheiro.name}: {receptor}.{verbo}({primeiro}")
        achadas.add((verbo.upper(), re.sub(r":\w+", "x", caminho)))
    return achadas


def chamadas_de(pasta: Path) -> set[tuple[str, str]]:
    return {
        rota
        for f in sorted(pasta.rglob("*.ts"))
        if f.relative_to(pasta).parts[0] not in OUTROS_PROCESSOS[pasta]
        for rota in rotas_do_texto(f.read_text(encoding="utf-8"), f)
    }


def rotas_de(pasta: Path) -> set[str]:
    return {caminho for _, caminho in chamadas_de(pasta)}


# ------------------------------------------------------ o que fica de fora

#: A pagina onde o dono liga o numero, e a lista de espera dela (KAM-557). Em `prod` a borda encaminha-as e o servico
#: da 404 enquanto estiver desligada (KAM-592).
DO_GUIA = ("/ligar", "/api/es/estado", "/api/es/preflight", "/api/es/iniciar", "/api/es/cancelar", "/api/es/concluir",
           "/api/es/pagamento", "/api/es/retoma", "/api/lista/posicao", "/api/lista/convite", "/api/lista/recusar",
           "/api/lista/desistir")

#: O que um servico serve e a borda **nao** encaminha, e porque. Fechada: uma rota
#: nova sem linha na borda nem aqui avermelha, e uma linha daqui sem rota tambem.
FORA_DA_BORDA: dict[str, dict[str, str]] = {
    "gwy": {
        "/metrics": "porta interna (3010), so para o Prometheus",
        "/internal/channels": "API interna, so para o onboarding-web, na porta interna",
    },
    "onboarding-web": {
        "/healthz": "a sonda e do compose; na borda, o `/healthz` e o do gwy",
        "/metrics": "so para o Prometheus, na rede `app`",
        "/alerta": "do `alertas-sms`: so o Alertmanager o chama, na rede `ops` (KAM-527)",
        "/interno/aviso-do-registo": "API interna, com credencial: so o onboarding-lote a chama, na rede `app` (KAM-531)",
        "/interno/certificado-da-saida": "API interna, com credencial: so o onboarding-lote a chama, na rede `app` (KAM-098)",
        "/": "a lista dos gestores da KAMBA: serve-a o `gestao.ts`, noutra porta, so pela rede privada (KAM-651)",
        "/caso/x/x": "um caso, na pagina dos gestores: o mesmo que a lista (KAM-651)",
        # O `/entrar` da pagina dos gestores tem o nome do do registo: a borda so chega a porta do registo.
        "/sair": "da pagina dos gestores (KAM-652)",
        "/inscrever": "preparar uma chave, na pagina dos gestores (KAM-652)",
        "/decidir/x/x/x": "responder a um caso, na pagina dos gestores (KAM-654)",
        "/ver/x/x": "pedir os documentos de um registo, na pagina dos gestores (KAM-656)",
        "/mensalidades": "o que as lojas pagam, na pagina dos gestores (KAM-657)",
        "/custos": "o que as lojas custam, na pagina dos gestores (KAM-657)",
        "/documento": "as paginas de um que a pessoa assinou para ver, na pagina dos gestores (KAM-656)",
        "/assinar": "a resposta assinada, na pagina dos gestores (KAM-654)",
        "/numero": "do `gestao-porteiro`: so a pagina dos gestores o chama (KAM-654)",
        "/decidir": "do `gestao-porteiro`: so a pagina dos gestores o chama (KAM-654)",
    },
    "pay": {
        "/healthz": "a sonda e do compose; na borda, o `/healthz` e o do gwy",
        "/metrics": "so para o Prometheus, na rede `app` (KAM-449)",
    },
}

#: Os servicos da pilha a que a borda nao leva pedido nenhum.
SERVICOS_FORA_DA_BORDA: dict[str, str] = {
    "agr": "API interna, com credencial, na rede `app`",
    "alertas-sms": "so o Alertmanager o chama, na rede `ops` (KAM-527)",
    "alertmanager": "consola de operacao: sem rota pela borda (criterio 5 do KAM-076)",
    "antivirus": "so o onboarding-lote lhe fala, por TCP (KAM-531)",
    "chatwoot-worker": "nao serve HTTP",
    "com": "API interna, com credencial; o callback do facilitador vai ao `pay` (KAM-278)",
    "com-pagamentos": "so a sonda e as metricas (o consumidor de pagamentos do COM, KAM-279)",
    "com-reembolsos": "so a sonda e as metricas (o consumidor de reembolsos do COM, KAM-404)",
    "conversor": "abre os documentos das lojas novas: so o onboarding-lote o chama, na rede `documentos` (KAM-531)",
    "gestao": "a pagina dos gestores: so pela rede privada das pessoas, com a entrada dela (KAM-653)",
    "gestao-porteiro": "confere as decisoes dessa pagina: so ela o chama, na rede `data` (KAM-654)",
    "gwy-canais": "liga o numero de uma loja: API interna, com credencial, na rede `app` (KAM-515)",
    "idx": "API interna, com credencial, na rede `app`",
    "langfuse": "so no perfil `staging-obs`, que nao arranca inteiro (cabecalho do compose)",
    "litellm": "so os servicos da rede `app` o chamam",
    "offboarding-dados": "so a sonda",
    "onboarding-lote": "so a sonda e as metricas",
    "onboarding-provisionamento": "so a sonda e as metricas",
    "postgres": "dados",
    "prometheus": "consola de operacao: sem rota pela borda (criterio 5 do KAM-076)",
    "proxy-saida": "a saida, e nao a entrada",
    "proxy-tls": "a propria borda",
    "queue": "dados",
    "registo-pg": "so as metricas",
    "worker-canal-agr-shim": "so a sonda e as metricas",
    "worker-canal-consumidor": "so a sonda e as metricas",
    "worker-canal-entrada": "so a sonda e as metricas",
    "worker-canal-hnd": "rede interna: o AGR, a entrada e o callback do Chatwoot (KAM-333)",
    "worker-canal-ponte-agr": "so a sonda e as metricas",
    "worker-canal-ponte-idx": "so a sonda e as metricas",
    "worker-canal-publicador": "so a sonda e as metricas",
}

#: KAM-428: em `prod` o `pay` corre sem facilitador, e o callback dele so entra na borda com a
#: ordem do fundador que o ligar. Em *staging* tem rota.
SO_SEM_ROTA_EM_PROD = {
    "pay": "sem facilitador ligado, ninguem de fora o chama (KAM-428)",
    "copia-base": "so a sonda e as metricas, e `staging` nao a tem (KAM-575)",
}

#: O Chatwoot e de terceiros e nao se le do codigo: a lista e fechada e escrita a mao.
#: E o minimo da UI do agente (KAM-333, medido nos pedidos da pagina de entrada): o painel, os
#: activos, a sessao, a API da conta, o *websocket* e os anexos. Nas duas bordas (KAM-590).
ICONES_DO_CHATWOOT = (
    "/favicon-16x16.png", "/favicon-32x32.png", "/favicon-96x96.png", "/android-icon-192x192.png",
    "/ms-icon-144x144.png", *(f"/apple-icon-{n}x{n}.png" for n in (57, 60, 72, 76, 114, 120, 144, 152, 180)),
)
DO_CHATWOOT = [
    ("", r, "chatwoot")
    for r in (
        "/app/*", "/auth/*", "/api/v1/*", "/cable", "/vite/*", "/brand-assets/*", "/rails/active_storage/*",
        "/manifest.json", *ICONES_DO_CHATWOOT,
    )
]
#: O que o Chatwoot tambem serve e nenhuma borda encaminha (KAM-590): a consola de administracao, a API de
#: plataforma e a publica, o registo de contas, a pagina que cria a
#: primeira conta, as caixas de terceiros, a fila e o que o Rails traz de seu.
DO_CHATWOOT_FORA = (
    "/super_admin", "/super_admin/sign_in", "/platform/api/v1/accounts", "/public/api/v1/inboxes/x/contacts",
    "/api/v2/accounts/1/reports", "/auth", "/widget", "/webhooks/whatsapp/x", "/monitoring/sidekiq",
    "/rails/action_mailbox/relay/inbound_emails", "/rails/conductor/action_mailbox/inbound_emails",
    "/installation/onboarding", "/swagger", "/api", "/health",
)

#: KAM-310: a pagina da politica de privacidade de *staging*. O `privacidade` e um nginx que
#: serve um ficheiro, e nao tem codigo de onde ler rotas: a borda leva-lhe **so** o caminho
#: exacto que a app de teste da Meta pede. Outra forma (`/privacidade/*`, um prefixo)
#: avermelha como rota que ninguem serve. So existe em *staging*.
DO_PRIVACIDADE = [("", "/privacidade", "privacidade")]
#: KAM-593: em `prod` serve-a a propria borda, de um ficheiro, e de mais nenhum.
DA_BORDA = ("", "/privacidade", "borda")
PRIVACIDADE_DA_BORDA = [
    ("root * /srv/publico", []),
    ("rewrite * /privacidade.html", []),
    ("header Content-Security-Policy \"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'\"", []),
    ("header X-Content-Type-Options nosniff", []),
    ("file_server", []),
]

PASTAS = {"gwy": GWY, "onboarding-web": ONBOARDING, "pay": PAY}
#: O `onboarding-web` tem duas portas para as mesmas rotas (ver o Caddyfile).
PREFIXOS = {"gwy": ("",), "onboarding-web": ("", "/onboarding"), "pay": ("",)}


def desacordos(borda: str, fora: dict[str, dict[str, str]], lidas_do_codigo: dict[str, set[str]]) -> list[str]:
    lidas = regras(borda)
    achados: list[str] = []
    usadas: set[Regra] = set()
    for servico, rotas in lidas_do_codigo.items():
        for rota in sorted(rotas):
            caminhos = [p + rota for p in PREFIXOS[servico]]
            chega = [destinos(lidas, c) == [servico] for c in caminhos]
            usadas |= {r for r in lidas for c in caminhos if r[2] == servico and casa(r[0] + r[1], c)}
            if rota in fora[servico]:
                if any(chega):
                    achados.append(f"{servico} {rota}: na lista fechada, e a borda encaminha-a")
            elif not all(chega):
                achados.append(f"{servico} {rota}: a borda nao a encaminha, e nao esta na lista")
        achados += [f"{servico} {r}: na lista fechada, e nao existe" for r in sorted(set(fora[servico]) - rotas)]
    achados += [
        f"{r[0]}{r[1]}: a borda encaminha o que ninguem serve"
        for r in lidas if r not in usadas and r not in DO_CHATWOOT + DO_PRIVACIDADE + [DA_BORDA, STO]
    ]
    return achados
