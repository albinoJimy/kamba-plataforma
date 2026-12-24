"""Os textos da compra em `staging` (KAM-471): o prazo do numerario, prazo passado, «Ver o carrinho» e «esvaziar».

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `consulta`, da `pagamento` e da `carrinho-guardado`.

1. com a leitura dos pontos presa, a compra responde com o botao «Ver o carrinho»; solta, o toque traz o ponto e o «Confirmar»;
2. o pedido por transferencia oferece «Ver como pagar»; com o prazo passado di-lo logo, so com o botao do colega, e o
   botao antigo responde o mesmo;
3. em numerario as instrucoes so dizem um prazo se ele fechar mesmo o pedido, isto e, com a `KAMBA_NUMERARIO` ligada
   (KAM-401); sem ela, a hora da cobranca passa e «Ver como pagar» continua a dizer como se paga. Confirmado pelo dono, o
   aviso diz que esta pago, e so diz que se prepara com a `COM_PREPARACAO` ligada (KAM-406);
4. depois do lembrete do carrinho, escrever so «esvaziar» larga-o, como o botao.

**Limites.** As horas empurram-se na base, so nas cobrancas destes clientes. A confirmacao do dono e a funcao da base que o
WhatsApp dele chama. O «Prazo de pagamento terminado» da lista nao se mede: pedia uma terceira encomenda. Com a `KAMBA_NUMERARIO` ligada, o numerario que passa do prazo mede-se
na `numerario`.

**O que muda em `staging`.** A tabela dos pontos fica presa enquanto o cliente compra, 90 s no maximo: nesse tempo nenhuma
outra compra le os pontos. A definicao do numerario volta ao que era. Ficam **duas encomendas sinteticas** do
`stg-carregador`, uma por pagar com o prazo passado (que o PAY expira, com a `KAMBA_NUMERARIO` ligada) e uma paga, com os contactos delas: a base nao deixa apaga-las. Nao
corras isto durante uma instalacao.

`python -m k3s_staging --root .. textos-da-compra --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, carrinho_guardado, consulta, conversa, jornada, pagamento, stock, valores

MEDICAO = r'''
import threading

ACTOR = "medicao-KAM-471"
PRAZO_PASSOU = "O prazo para pagar este pedido j\u00e1 passou."
NA_LOJA = "Pague em numer\u00e1rio na loja, quando for levantar o seu pedido."
COLEGA = "falar_com_humano"
PRENDE = "medicao-471-" + TRACO


class pontos_presos:
    """`with pontos_presos():` a leitura dos pontos espera, e o COM desiste dela no prazo dele. Solta-se sozinha aos 90 s."""

    def prender(self):
        kubectl("-n", ESPACO, "exec", "-i", "deployment/postgres", "--", "psql", "-U", ESPEC["admin"], "-d", ESPEC["base"],
                "-v", "ON_ERROR_STOP=1", "-q", tempo=120, entrada=(
                    "/*q:prender*/ SET application_name = '%s'; SET lock_timeout = '10s'; BEGIN; "
                    "LOCK TABLE platform.pickup_points IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(90); ROLLBACK;" % PRENDE))

    def presa(self):
        return um("/*q:presa*/ SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid WHERE l.granted "
                  "AND a.application_name = '%s' AND l.relation = 'platform.pickup_points'::regclass "
                  "AND l.mode = 'AccessExclusiveLock';" % PRENDE) == "1"

    def soltar(self):
        sql("/*q:soltar*/ SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = '%s';" % PRENDE)

    def __enter__(self):
        self.fio = threading.Thread(target=self.prender, daemon=True)
        self.fio.start()
        if not esperar(self.presa, 20):
            self.soltar()
            raise Falhou("inconclusivo: a tabela dos pontos nao ficou presa")

    def __exit__(self, *_):
        with a_repor():
            self.soltar()
            solta = bool(esperar(lambda: not self.presa(), 20))
            emitir("os pontos soltos", solta)
            if not solta:
                raise Falhou("a tabela dos pontos continua presa")
        return False


def passa_o_prazo(cliente):
    """A hora da cobranca empurra-se na base, so nas deste cliente."""
    sql("/*q:passa-o-prazo*/ UPDATE platform.payment_charges c SET valid_until = now() - interval '1 minute' "
        "FROM platform.orders_mirror o WHERE o.tenant_id = c.tenant_id AND o.id = c.order_id AND o.contact_id = '%s' "
        "AND c.estado = 'emitida';" % cliente.contacto)


def o_relogio():
    return um("/*q:relogio*/ SELECT clock_timestamp();")


def ver_o_carrinho(cliente):
    with pontos_presos():
        r = escrever(cliente, "quero comprar carregador")
        if ids_de(r, "qty:"):
            r = tocar_no_id(cliente, ids_de(r, "qty:")[0], "list_reply")
        abrir = r["opcoes"].get("Ver o carrinho", "")
        exigir("sem ler os pontos", abrir.startswith("cart:abrir:") and COLEGA in r["opcoes"].values() and
               not ids_de(r, "confirm:"), "nao deu o Ver o carrinho com o colega, ou deixou confirmar", reply_id=r["id"])
    r = tocar_no_id(cliente, abrir)
    exigir("Ver o carrinho", len(ids_de(r, "confirm:")) == 1 and "Levantar em: " in r["texto"],
           "nao trouxe o carrinho com o ponto e o Confirmar", reply_id=r["id"])
    return r


def com_o_prazo_passado(cliente, resumo):
    antes = o_relogio()
    tocar_no_id(cliente, ids_de(resumo, "confirm:")[0])
    esperar(lambda: len(cobrancas(cliente)) == 1, 60)
    exigir("o pedido por transferencia", encomendas(cliente) == 1 and len(cobrancas(cliente)) == 1 and
           bool(saida_com(cliente, "Valor a transferir:", antes)), "nao ficou um pedido com as instrucoes",
           encomendas=encomendas(cliente))
    pagar = "pagar:" + list(cobrancas(cliente))[0]
    r = escrever(cliente, PERGUNTA)
    exigir("por pagar", r["opcoes"].get("Ver como pagar") == pagar and PRAZO_PASSOU not in r["texto"],
           "nao ofereceu ver como pagar", reply_id=r["id"])
    passa_o_prazo(cliente)
    for passo, r in (("o prazo passado", escrever(cliente, PERGUNTA)), ("o botao antigo", tocar_no_id(cliente, pagar))):
        exigir(passo, PRAZO_PASSOU in r["texto"] and list(r["opcoes"].values()) == [COLEGA],
               "nao disse que o prazo passou, ou deu outro botao que nao o colega", reply_id=r["id"],
               opcoes=len(r["opcoes"]))


def numerario_com_prazo():
    """Com a flag do KAM-401 no PAY e no AGR, o pedido fecha mesmo na hora dita. So num dos dois, um deles mente."""
    flags = {flag_do_pod("pay", "KAMBA_NUMERARIO") or "", *flags_dos_pods("KAMBA_NUMERARIO")}
    exigir("a flag do prazo em numerario", len(flags) == 1, "o PAY e o AGR nao dizem o mesmo", flags=sorted(map(str, flags)))
    return flags == {"ligada"}


def sem_prazo(texto):
    return "Pode pagar at" not in texto and PRAZO_PASSOU not in texto and "24 h" not in texto


def em_numerario(cliente):
    com_prazo = numerario_com_prazo()

    def prazo_certo(texto):
        return PRAZO_PASSOU not in texto and "Pode pagar at" in texto if com_prazo else sem_prazo(texto)

    r = ate_ao_resumo(cliente)
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    toque = [i for i in ids_de(r, "meio:") if i.split(":")[1] == "numerario_loja"]
    exigir("a pergunta do meio", len(toque) == 1, "nao ofereceu o numerario", reply_id=r["id"])
    antes = o_relogio()
    tocar_no_id(cliente, toque[0])
    certo, feitas = esperar_por(cliente, "numerario_loja", [("cod", "emitida")])
    exigir("o pedido em numerario", certo, "nao ficou um pedido com uma cobranca em numerario", encomendas=feitas)
    ditas = saida_com(cliente, NA_LOJA, antes)
    exigir("o prazo em numerario", len(ditas) == 1 and prazo_certo(ditas[0]),
           "as instrucoes nao sairam, ou o prazo que dizem nao e o que o pedido tem", saidas=len(ditas), com_prazo=com_prazo)
    numero = feitas[0][0]
    if not com_prazo:
        passa_o_prazo(cliente)
    r = escrever(cliente, PERGUNTA)
    exigir("numerario por pagar", r["opcoes"].get("Ver como pagar") == "pagar:" + numero and PRAZO_PASSOU not in r["texto"],
           "deu o prazo por passado", reply_id=r["id"])
    r = tocar_no_id(cliente, "pagar:" + numero)
    exigir("ver como pagar em numerario", NA_LOJA in r["texto"] and numero in r["texto"] and prazo_certo(r["texto"]),
           "nao disse como se paga", reply_id=r["id"])
    escrever(cliente, "ja paguei")
    antes = o_relogio()
    confirmar_como_o_dono(cliente)
    pagos = saida_com(cliente, "Valor recebido:", antes)
    prepara = flag_do_pod("com-pagamentos", "COM_PREPARACAO") == "1"
    fim = "est\u00e1 pago, e j\u00e1 est\u00e1 a ser preparado." if prepara else "est\u00e1 pago."
    exigir("pago em numerario", len(pagos) == 1 and numero in pagos[0] and pagos[0].endswith(fim),
           "o aviso nao diz que esta pago, ou diz da preparacao o que a loja nao faz", avisos=len(pagos), prepara=prepara)


def esvaziar_escrito(cliente):
    while um("/*q:mudanca*/ " + NA_MUDANCA) == "t":
        time.sleep(30)
    escrever(cliente, "quero comprar carregador")
    primeiro = guardado(cliente)
    exigir("o carrinho guardado", primeiro is not None and primeiro[1] == "aberto" and primeiro[3] == "pendente",
           "nao guardou, ou nao marcou o lembrete", guardado=primeiro)
    # O carrinho da conversa vale 30 minutos e o lembrete sai ao fim de tres horas: com ela intacta, nao respondia a ele.
    esquecer_a_conversa(cliente)
    passam_tres_horas(cliente)
    esperar(lambda: guardado(cliente)[3:] != ["pendente", ""], ESPERA_DO_JOB)
    if guardado(cliente)[3:] == ["pendente", "HORAS_DE_SILENCIO"]:
        escrever_sem_silencio(cliente, primeiro[0])
    exigir("o lembrete", guardado(cliente)[3:] == ["emitido", ""], "o lembrete nao saiu", guardado=guardado(cliente))
    r = escrever(cliente, "esvaziar")
    visto = guardado(cliente)
    exigir("esvaziar escrito", visto[:2] == [primeiro[0], "largado"] and "esvaziei o carrinho" in r["texto"] and
           not ids_de(r, "confirm:"), "o carrinho ficou, ou nao o disse", reply_id=r["id"], guardado=visto)


def medir_os_textos():
    for flag in ("KAMBA_CONSULTA_DA_ENCOMENDA", "KAMBA_PONTOS_DE_LEVANTAMENTO", "KAMBA_MEIOS_DE_PAGAMENTO",
                 "KAMBA_CARRINHO_GUARDADO"):
        flags = flags_dos_pods(flag)
        exigir("a flag " + flag, bool(flags) and set(flags) == {"ligada"}, "nao esta ligada em todos", flags=flags)
    lembra = flag_do_pod("com", "KAMBA_LEMBRETE_DO_CARRINHO")
    exigir("a flag do lembrete", lembra == "ligada", "esta desligada no com", flag=lembra)
    activos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("a loja tem um ponto", len(activos) == 1, "a medicao pede um so ponto activo", activos=len(activos))
    antes = definicoes_de_pagamento()[NUMERARIO]
    vencido, numerario, guardador = Cliente(), Cliente(), Cliente()
    try:
        gravar_numerario(False)
        vencido.consentir("ola")
        com_o_prazo_passado(vencido, ver_o_carrinho(vencido))
        gravar_numerario(True)
        numerario.consentir("ola")
        em_numerario(numerario)
        guardador.consentir("ola")
        esvaziar_escrito(guardador)
    finally:
        with a_repor():
            try:
                repor_o_numerario(antes)
            finally:
                with a_repor():
                    # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza dos outros.
                    for c in [c for c in (vencido, numerario, guardador) if c.contacto and encomendas(c)]:
                        clientes.remove(c)
                        emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''

#: O que a medicao usa das outras, pela ordem em que se definem. O `ACTOR` que fica e o daqui.
PECAS = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + carrinho_guardado.MEDICAO + MEDICAO


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("textos-da-compra: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_textos()\n")
    return texto.replace(conversa.ANCORA, PECAS + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    # O tecto do G2, mais a espera pelo *job* dos lembretes e tres pelo que sai por evento.
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO + 1500)
