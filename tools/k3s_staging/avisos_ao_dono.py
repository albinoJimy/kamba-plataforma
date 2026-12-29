"""Os avisos ao dono em `staging` (KAM-434): encomenda nova com a janela aberta, com ela fechada, e com a conversa num colega.

Ferramenta de medicao, nao gate: reusa o guiao do G2, as chamadas do painel da `stock` e a compra da `pagamento`.

1. a flag esta no `agr` e no `onboarding-web`; um contacto sintetico fica no lugar do dono, para nada chegar a uma pessoa;
2. encomenda nova com a janela do dono aberta: ele recebe um aviso, com o numero e o artigo, e sem o valor;
3. com o dono a responder ao primeiro cliente, chegam mais duas encomendas, uma delas com a conversa ja num colega: nada
   sai logo, e passados os cinco minutos sai **uma** mensagem com as duas;
4. com a janela do dono fechada, a encomenda nova nao sai pelo WhatsApp e fica por dar, com o motivo;
5. o dono escreve ao assistente e recebe-a, uma so vez, e sem o texto de recurso a seguir (KAM-380).

**Limites.** O dono e sintetico e o numero dele nao existe: mede-se o que o assistente lhe escreve, e nao a chegada a um
telefone. O WhatsApp recusa esses envios, e por isso um aviso escrito acaba em `por_avisar`. A pagina do painel nao se abre:
le-se a linha que ela mostra. O pagamento e o stock baixo nao se medem aqui.

**O que muda em `staging`.** O papel de dono volta ao contacto que o tinha, com a mesma hora de mudanca. Ficam **quatro
encomendas sinteticas** por pagar do `stg-carregador`, com os contactos delas: a base nao deixa apaga-las. Enquanto corre, o
dono verdadeiro da loja de ensaio e atendido como cliente. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. avisos-ao-dono --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, stock, valores

#: Quatro compras pela conversa e a espera de cinco minutos.
TEMPO_S = 1800

MEDICAO = r'''
ACTOR = "medicao-KAM-434"
# O `PERIODO_S` do `eventos/ao_dono.py`, com folga para a fila e para a escada.
JUNTAM_SE_EM_S = 300
FOLGA_S = 150
# O comeco do `MSG_FORA_DE_AMBITO` do dono, sem acentos.
RECURSO = "Por aqui trato da sua loja"


def quem_e_o_dono():
    linhas = sql("/*q:dono*/ SELECT contact_id, coalesce(papel_mudou_at::text, '') FROM platform.contacts "
                 "WHERE tenant_id = '%s' AND papel = 'dono';" % TENANT)
    return linhas[0] if linhas else ["", ""]


def dar_o_papel(contacto, mudou_at=""):
    """Tira o papel a quem o tem e da-o a este contacto, numa so transaccao."""
    dar = "UPDATE platform.contacts SET papel = 'dono', papel_mudou_at = %s WHERE tenant_id = '%s' AND contact_id = '%s'; " % (
        "'%s'" % mudou_at if mudou_at else "NULL", TENANT, contacto) if contacto else ""
    sql("/*q:papel*/ BEGIN; UPDATE platform.contacts SET papel = 'cliente' WHERE tenant_id = '%s' AND papel = 'dono'; %s"
        "UPDATE platform.tenants SET owner_contact_id = %s WHERE id = '%s'; %sCOMMIT;"
        % (TENANT, dar, "'%s'" % contacto if contacto else "NULL", TENANT, CONFIRMADOR_DO_DONO))


def por_o_modo(cliente, modo):
    sql("/*q:por_modo*/ UPDATE platform.conversations SET mode = '%s' WHERE tenant_id = '%s' AND contact_id = '%s';"
        % (modo, TENANT, cliente.contacto))


def fechar_a_janela(dono):
    sql("/*q:fechar*/ UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', "
        "window_expires_at = now() - interval '1 hour' WHERE tenant_id = '%s' AND contact_id = '%s';" % (TENANT, dono.contacto))


def agora():
    return um("/*q:relogio*/ SELECT clock_timestamp();")


def encomenda_nova(cliente):
    """A compra do cliente pela conversa. Devolve o id, o numero e o total."""
    r = ate_ao_resumo(cliente)
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    meios = [i for i in ids_de(r, "meio:") if i.split(":")[1] == "transferencia"]
    if meios:
        tocar_no_id(cliente, meios[0])
    linhas = esperar(lambda: sql("/*q:encomenda*/ SELECT id, numero_publico, total_minor FROM platform.orders_mirror "
                                 "WHERE contact_id = '%s';" % cliente.contacto), 60)
    exigir("a encomenda", len(linhas or []) == 1, "a compra nao deixou uma encomenda", encomendas=len(linhas or []))
    return linhas[0]


def textos_ao_dono(dono, desde):
    return [" ".join(bytes.fromhex(l[0]).decode().split()) for l in sql(
        "/*q:ao_dono*/ SELECT encode(convert_to(texto, 'UTF8'), 'hex') FROM platform.agent_replies "
        "WHERE contact_id = '%s' AND criado_at > '%s';" % (dono.contacto, desde))]


def avisado(rotulo, dono, desde, encomendas, segundos):
    """Um so aviso ao dono com todas estas encomendas."""
    def certos():
        return [t for t in textos_ao_dono(dono, desde) if any(numero in t for _i, numero, _t in encomendas)]
    vistos = esperar(certos, segundos) or []
    trechos = [p for _i, numero, _t in encomendas for p in ("Novo pedido: " + numero, "1 x ")]
    exigir(rotulo, len(vistos) == 1 and all(t in vistos[0] for t in trechos), "o dono nao recebeu um so aviso certo",
           avisos=len(vistos), falta=[n for n, t in enumerate(trechos) if not vistos or t not in vistos[0]])
    exigir(rotulo + ", sem o valor", " Kz" not in vistos[0], "o aviso diz o valor que o dono tem de ler no banco")


def linha_de(encomenda):
    linhas = sql("/*q:linha*/ SELECT estado, motivo FROM platform.held_notices WHERE tenant_id = '%s' AND order_id = '%s' "
                 "AND destinatario = 'dono' AND tipo = 'order.created';" % (TENANT, encomenda))
    return linhas[0] if linhas else None


def calar_os_ensaiados(da_loja):
    """Nenhum aviso destas compras fica por dar: saia ao dono verdadeiro, logo que ele volte ao papel.

    Diz se conseguiu, e nao levanta: o papel tem de voltar na mesma."""
    try:
        calar(da_loja)
    except Exception as erro:
        emitir("avisos calados", False, erro=type(erro).__name__)
        return False
    emitir("avisos calados", True)
    return True


def calar(da_loja):
    com_encomenda = [c for c in da_loja if c.contacto and encomendas(c)]
    ids = [l[0] for c in com_encomenda for l in sql(
        "/*q:ids*/ SELECT id FROM platform.orders_mirror WHERE contact_id = '%s';" % c.contacto)]
    # A linha grava-se quando o evento chega ao AGR: antes disso nao ha o que calar.
    if not esperar(lambda: all(linha_de(i) for i in ids), 60):
        raise Falhou("ha avisos por chegar ao AGR")
    for i in ids:
        sql("/*q:calar*/ UPDATE platform.held_notices SET estado = 'calado', motivo = 'ja_nao_e_verdade', mudado_at = now() "
            "WHERE tenant_id = '%s' AND destinatario = 'dono' AND estado = 'guardado' AND order_id = '%s';" % (TENANT, i))


def medir_com(dono, clientes_da_loja):
    primeiro, segundo, terceiro, quarto = clientes_da_loja
    desde = agora()
    avisado("com a janela aberta", dono, desde, [encomenda_nova(primeiro)], JUNTAM_SE_EM_S + FOLGA_S)

    por_o_modo(primeiro, "dono")
    desde = agora()
    uma = encomenda_nova(segundo)
    por_o_modo(segundo, "humano")
    outra = encomenda_nova(terceiro)
    exigir("com o dono ocupado espera", not [t for t in textos_ao_dono(dono, desde) if uma[1] in t or outra[1] in t],
           "o aviso saiu sem esperar pelos seguintes")
    avisado("as duas juntas, uma num colega", dono, desde, [uma, outra], JUNTAM_SE_EM_S + FOLGA_S)
    exigir("a conversa ainda no colega", segundo.modo() == "humano", "a conversa do cliente mudou a meio", modo=segundo.modo())
    por_o_modo(segundo, "bot")
    por_o_modo(primeiro, "bot")

    fechar_a_janela(dono)
    desde = agora()
    fechada = encomenda_nova(quarto)
    ficou = esperar(lambda: linha_de(fechada[0]) == ["guardado", "janela_fechada"], JUNTAM_SE_EM_S + FOLGA_S)
    exigir("com a janela fechada fica por dar", bool(ficou) and not textos_ao_dono(dono, desde),
           "saiu alguma coisa, ou nao ficou por dar", linha=linha_de(fechada[0]))
    escrever(dono, "ola")
    avisado("o dono volta e recebe", dono, desde, [fechada], 60)
    escrever(dono, "ola")
    avisado("e so uma vez", dono, desde, [fechada], 10)
    # KAM-380: a segunda saudacao, ja sem avisos, leva o texto de recurso; a primeira nao o pode ter levado.
    recursos = lambda: [t for t in textos_ao_dono(dono, desde) if RECURSO in t]
    esperar(recursos, 60)
    exigir("a saudacao que soltou os avisos nao leva mais nada", len(recursos()) == 1,
           "o texto de recurso devia sair uma vez, na segunda saudacao", recursos=len(recursos()))


def medir_os_avisos_ao_dono():
    flags = {s: flag_do_pod(s, "KAMBA_AVISOS_AO_DONO") for s in ("agr", "onboarding-web")}
    exigir("a flag", set(flags.values()) == {"ligada"}, "falta a flag num dos dois", flags=flags)
    recuperar_o_dono()
    antes = quem_e_o_dono()
    dono, da_loja = Cliente(), [Cliente() for _ in range(4)]
    try:
        for c in [dono] + da_loja:
            c.consentir("ola")
        if antes[0]:
            registar_o_desvio(antes[0], agora())
        dar_o_papel(dono.contacto)
        escrever(dono, "ola")
        medir_com(dono, da_loja)
    finally:
        with a_repor():
            calados = calar_os_ensaiados(da_loja)
            dar_o_papel(*antes)
            igual = quem_e_o_dono() == antes
            emitir("reposicao", igual)
            if not igual:
                raise Falhou("o papel de dono nao voltou a quem o tinha")
            if not calados:
                raise Falhou("ficaram avisos destas compras por dar ao dono da loja")
            esquecer_o_desvio()
            for c in [c for c in da_loja if c.contacto]:
                por_o_modo(c, "bot")
                # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza do outro.
                if encomendas(c):
                    clientes.remove(c)
                    emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("avisos-ao-dono: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_avisos_ao_dono()\n")
    # A compra e a da `pagamento`; o ACTOR daqui fica por cima.
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
