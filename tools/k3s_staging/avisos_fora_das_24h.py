"""O aviso do pedido fora das 24 horas, em `staging` (KAM-553): a mensagem-modelo dele, e o toque no botao.

Ferramenta de medicao, nao gate: reusa o guiao do G2, a compra da `pagamento` e as leituras da `gestao`.

1. a flag esta no `agr`;
2. a janela do cliente fecha-se na base, e a loja da mais uma hora a um pedido por pagar: escreve-se **uma** resposta com a
   mensagem `order_prazo_prolongado`, o numero do pedido e o prazo novo, e a conversa fica com o assistente;
3. enquanto a Meta nao aprovar a mensagem na conta da loja, nao sai nada e a encomenda mostra «Cliente por avisar»; se ja a
   aprovou, sai uma;
4. o toque em «Pagar o pedido», como a Meta o manda, mostra como se paga **esse** pedido;
5. o mesmo toque de outro cliente nao mostra nada dele;
6. a loja cancela o pedido com a janela outra vez fechada: `order_cancelled`, com o numero.

**Limites.** A janela fecha-se com um `UPDATE` na conversa ficticia, e nao esperando um dia. O toque e o corpo que a Meta
documenta, assinado por nos, e nao um telefone. Os outros onze avisos estao em `services/agr/tests/test_fora_da_janela.py`. Nada
se pede a Meta: a `KAMBA_TEMPLATES_DOS_AVISOS` continua desligada.

**O que muda em `staging`.** Fica **uma encomenda sintetica** cancelada do `stg-carregador`, com o contacto dela: a base nao
deixa apaga-la. Nao corras isto durante uma instalacao. Pode acender o alerta P3 `resposta_com_janela_fechada`, porque a janela se
fecha de proposito: durante a medicao e esperado.

`python -m k3s_staging --root .. avisos-fora-das-24h --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import (
    aplicar, cancelar_encomenda, carrinho, consulta, conversa, gestao, jornada, pagamento, preparacao, stock, valores,
)

TEMPO_S = 900

MEDICAO = r'''
ACTOR = "medicao-KAM-553"


def fechar_a_janela_de(cliente):
    sql("/*q:fechar*/ UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', "
        "window_expires_at = now() - interval '1 hour' WHERE tenant_id = '%s' AND contact_id = '%s';" % (TENANT, cliente.contacto))


def com_mensagem(cliente, desde):
    """`[(nome, parametros, estado do envio)]` das respostas escritas desde ai. Sem linha de envio, o estado vem vazio."""
    return [(n or "", json.loads(p or "[]"), e or "") for n, p, e in sql(
        "/*q:com-mensagem*/ SELECT r.template_nome, to_json(r.template_parametros)::text, (SELECT max(m.state) FROM platform.outbound_messages m "
        "WHERE m.tenant_id = r.tenant_id AND m.idempotency_key = r.chave) FROM platform.agent_replies r "
        "WHERE r.contact_id = '%s' AND r.criado_at > '%s' ORDER BY r.criado_at;" % (cliente.contacto, desde))]


def aprovada(nome):
    return bool(sql("/*q:aprovada*/ SELECT 1 FROM platform.message_templates WHERE tenant_id = '%s' AND name = '%s' "
                    "AND status = 'approved' AND bloqueado_em IS NULL;" % (TENANT, nome)))


def painel_por_avisar(encomenda):
    return no_com("/internal/get-order", order_id=encomenda).get("clientePorAvisar") is True


def saiu_a_mensagem(cliente, desde, encomenda, nome, numero, valores):
    vistas = esperar(lambda: [v for v in com_mensagem(cliente, desde) if v[0]], ESPERA_DO_EVENTO_S) or []
    exigir("a mensagem " + nome, len(vistas) == 1 and vistas[0][0] == nome and vistas[0][1][:1] == [numero]
           and len(vistas[0][1]) == valores and cliente.modo() == "bot",
           "nao se escreveu so uma, com o numero e os valores dela, ou a conversa mudou de maos",
           mensagens=[v[0] for v in vistas], valores=[len(v[1]) for v in vistas], modo=cliente.modo())
    if aprovada(nome):
        saiu = esperar(lambda: com_mensagem(cliente, desde)[0][2], 60)
        exigir("saiu " + nome, bool(saiu), "esta aprovada, e nao saiu")
        return
    exigir("por avisar " + nome, bool(esperar(lambda: painel_por_avisar(encomenda), 60)) and not com_mensagem(cliente, desde)[0][2],
           "sem a mensagem aprovada saiu alguma coisa, ou a loja nao o sabe", order_id=encomenda)


def tocar_no_aviso(cliente, payload):
    """O toque num botao de uma mensagem-modelo: `type: button`, e nao `interactive`."""
    return dizer(cliente, payload.split(":")[0], {"type": "button", "button": {"payload": payload, "text": "x"}})


def medir_os_avisos_fora_das_24h():
    flags = set(flags_dos_pods("KAMBA_AVISOS_FORA_DA_JANELA"))
    exigir("a flag", flags == {"ligada"}, "falta a flag no agr", flags=sorted(str(f) for f in flags))
    antes = definicoes()
    cliente, outro = Cliente(), Cliente()
    try:
        for chave, valor in DEFINICOES.items():
            no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=definicoes()[chave]["versao"])
        cliente.consentir("ola")
        outro.consentir("ola")
        desde = agora()
        encomenda, numero = encomenda_de(cliente, "transferencia")
        # Os dados para pagar vem num evento a parte: com a janela ja fechada, saiam tambem por mensagem.
        exigir("como se paga", bool(saida_com(cliente, "Valor a transferir:", desde)), "os dados para pagar nao chegaram")

        fechar_a_janela_de(cliente)
        desde = agora()
        [vista] = reserva_de(encomenda)
        fazer("a loja prolonga", "extend-reservation", order_id=encomenda, horas=1, prazo=vista["prazoAt"])
        saiu_a_mensagem(cliente, desde, encomenda, "order_prazo_prolongado", numero, 2)

        r = tocar_no_aviso(cliente, "pagar:" + numero)
        exigir("o toque mostra como se paga", numero in r["texto"] and "Valor a transferir:" in r["texto"], "nao mostrou esse pedido",
               reply_id=r["id"])
        r = tocar_no_aviso(outro, "enc:" + numero)
        exigir("o de outra pessoa nao se mostra", "nenhum pedido seu com esse" in r["texto"] and numero not in r["texto"],
               "mostrou o pedido de outro cliente",
               reply_id=r["id"])

        fechar_a_janela_de(cliente)
        desde = agora()
        fazer("a loja liberta", "release-reservation", order_id=encomenda)
        saiu_a_mensagem(cliente, desde, encomenda, "order_cancelled", numero, 1)
    finally:
        with a_repor():
            repor_as_definicoes(antes)
            # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza do outro.
            if cliente.contacto and encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("avisos-fora-das-24h: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_os_avisos_fora_das_24h()\n")
    # O ACTOR daqui fica por cima do da `gestao`.
    pecas = (stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + preparacao.MEDICAO
             + cancelar_encomenda.MEDICAO + gestao.MEDICAO + MEDICAO)
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
