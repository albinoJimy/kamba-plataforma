"""A conversa do Vendedor em `staging` (KAM-358, KAM-359, KAM-363, KAM-364): a medicao do #463, versionada.

Ferramenta de medicao, nao gate: reusa o guiao do G2 (`jornada.guiao`), troca o laco das jornadas por uma conversa
de quatro turnos com o contacto sintetico da loja de ensaio, e limpa-o no fim como o G2. Afirma por SQL no no; o
traco leva so booleanos, contagens e identificadores, nunca o texto. O G2 nao muda: `jornada.py` fica igual.

`python -m k3s_staging --root .. conversa --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, jornada, valores

#: O laco do G2 que a conversa substitui; se o G2 mudar, a troca recusa em vez de correr outra coisa.
LACO_DO_G2 = (
    "    for jornada in (jornada_do_parar, jornada_do_humano, jornada_do_prazo):\n"
    "        emitir(jornada.__name__, True, inicio=True)\n"
    "        jornada()\n"
    "    jornada_da_desistencia(antes)\n"
    "    jornada_dos_textos()\n"
)
ANCORA = 'resultado, codigo = "passou", 0\n'

CONVERSA = r'''
def resposta_desde(cliente, desde):
    return esperar(lambda: sql("/*q:resp*/ SELECT reply_id, "
        "texto ~ 'Que produto procura\\?|Escreva o nome do produto que procura', "  # a segunda e a do KAM-383
        # Com a ficha do produto (KAM-388) o passo seguinte e o botao "Comprar", e nao a frase.
        "(position('Quer pedir?' in texto) > 0 OR position('\"art:comprar:' in botoes::text) > 0), "
        "position('Qual \u00e9 o artigo' in texto) > 0, "
        "position('stg-' in texto) > 0, "
        "texto ~ '\\m20\\M', "
        "(texto || botoes::text) ILIKE '%%colega%%', "
        "position('Carregador' in texto) > 0, "
        "jsonb_array_length(botoes) "
        "FROM platform.agent_replies WHERE contact_id = '%s' AND criado_at > '%s' "
        "ORDER BY criado_at DESC LIMIT 1;" % (cliente.contacto, desde)), 60)


def marca(cliente, rotulo, desde, **esperado):
    linhas = resposta_desde(cliente, desde)
    if not linhas:
        emitir(rotulo, False, motivo="sem resposta do AGR")
        return False
    l = linhas[0]
    visto = {"boas_vindas": l[1] == "t", "passo_seguinte": l[2] == "t", "qual_artigo": l[3] == "t",
             "sku_no_texto": l[4] == "t", "stock_exacto": l[5] == "t", "colega": l[6] == "t",
             "nomeia_carregador": l[7] == "t", "botoes": int(l[8])}
    ok = all(visto[k] == v for k, v in esperado.items())
    emitir(rotulo, ok, reply_id=l[0], visto=visto, esperado=esperado)
    return ok


def conversa_do_vendedor():
    inicio = um("/*q:relogio*/ SELECT clock_timestamp();")
    cliente = Cliente()
    resultados = []
    # 1. a saudacao: as boas-vindas, sem o botao do colega
    cliente.consentir("ola")
    resultados.append(marca(cliente, "ola -> boas-vindas", cliente.escritas[0],
                            boas_vindas=True, colega=False))
    # 2. o artigo: nome, sem SKU nem stock exacto, com o passo seguinte
    cliente.escrever("quero carregador")
    cliente.exigir_saida("quero carregador")
    resultados.append(marca(cliente, "artigo -> passo seguinte", cliente.escritas[-1],
                            nomeia_carregador=True, passo_seguinte=True, sku_no_texto=False, stock_exacto=False))
    # 3. a compra do artigo do turno anterior, sem o nomear
    cliente.escrever("quero comprar 1")
    cliente.exigir_saida("quero comprar 1")
    resultados.append(marca(cliente, "quero comprar 1 -> carrinho", cliente.escritas[-1],
                            qual_artigo=False, nomeia_carregador=True, sku_no_texto=False))
    # 4. uma frase que as regras nao decidem (KAM-359). O veredicto do LLM abaixo e sobre a conversa inteira:
    # prova que as chamadas do router sairam `ok`, e nao que esta frase, em particular, foi ao modelo.
    cliente.escrever("preciso de uma prenda para a minha mae")
    cliente.exigir_saida("frase indecidida")
    # Nao chega que o cliente receba alguma coisa: a 2026-12-31 recebeu o 111 e uma pessoa, e isto dizia que passou (KAM-607).
    # A passagem escreve-se antes de a resposta sair, e o contacto e so desta conversa.
    motivos = [l[0] for l in sql("/*q:passagem*/ SELECT h.motivo FROM platform.handoffs h "
                                 "JOIN platform.conversations c ON c.id = h.conversation_id "
                                 "WHERE c.contact_id = '%s' AND h.opened_at > '%s';" % (cliente.contacto, inicio))]
    emitir("uma compra corrente nao passa a uma pessoa", not motivos, motivos=motivos)
    resultados.append(not motivos)
    time.sleep(3)
    llm = sql("/*q:llm*/ SELECT coalesce(no_grafo, '-'), resultado, coalesce(modelo, '-'), count(*), "
              "coalesce(sum(tokens_in), 0), coalesce(sum(tokens_out), 0), coalesce(sum(custo_usd), 0) "
              "FROM dat.llm_call_log WHERE tenant_id = '%s' AND ts > '%s' AND papel = 'router' "
              "GROUP BY 1, 2, 3 ORDER BY 1, 2;" % (TENANT, inicio))
    linhas = [{"no_grafo": l[0], "resultado": l[1], "modelo": l[2], "chamadas": int(l[3]),
               "tokens_in": int(l[4]), "tokens_out": int(l[5]), "custo_usd": l[6]} for l in llm]
    # Desde o primeiro turno: so linhas `ok` do router, e alguma da guarda ou do classify.
    ok_llm = bool(linhas) and all(l["resultado"] == "ok" for l in linhas) and any(
        l["no_grafo"] in ("classify", "guard_in") for l in linhas)
    emitir("dat.llm_call_log (router)", ok_llm, linhas=linhas)
    resultados.append(ok_llm)
    if not all(resultados):
        raise Falhou("conversa do Vendedor: %d de %d casos falharam" % (resultados.count(False), len(resultados)))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(LACO_DO_G2) != 1 or texto.count(ANCORA) != 1:
        raise aplicar.Recusado("conversa: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA")
    texto = texto.replace(LACO_DO_G2, "    conversa_do_vendedor()\n")
    return texto.replace(ANCORA, CONVERSA + "\n\n" + ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
