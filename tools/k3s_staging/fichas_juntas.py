"""Um pedido depois de a ficha do cliente se fundir com outra, em `staging` (KAM-482).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `numerario`.

1. um telefone escreve sem o identificador da Meta, e fica com uma ficha so de telefone;
2. outra ficha, com identificador e outro numero, encomenda em numerario;
3. a segunda passa a escrever do primeiro numero: a entrada funde as duas, e fica a mais antiga, **que nao e a do pedido**;
4. a loja confirma o dinheiro: o aviso de pago sai uma vez, na conversa da ficha que ficou, e nenhum na antiga;
5. o cliente pergunta pelo pedido, e ve-o.

**Limites.** Uma fusao so, com conversa dos dois lados. Que a loja le o telefone e os dados de entrega nao se mede aqui. A
confirmacao e a funcao da base que o WhatsApp do dono chama. O aviso so se ve ser escrito: a Meta recusa o numero ficticio.

**O que muda em `staging`.** A definicao do numerario volta ao que era. Fica **uma encomenda sintetica** paga do
`stg-carregador`, com as duas fichas: a base nao deixa apaga-las. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. fichas-juntas --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, numerario, pagamento, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
ACTOR = "medicao-KAM-482"


class SoTelefone(Cliente):
    """Um cliente que a Meta mandou sem BSUID. A ficha dele acha-se por ter nascido agora e nao ter nenhum."""

    def __init__(self):
        super().__init__()
        self.bsuid = None

    def _novo(self):
        linhas = sql("/*q:so-telefone*/ SELECT c.contact_id FROM platform.contacts c WHERE c.tenant_id = '%s' "
                     "AND c.criado_at > '%s' AND c.phone_hmac IS NOT NULL AND c.merged_into IS NULL "
                     "AND EXISTS (SELECT 1 FROM platform.conversations v WHERE v.contact_id = c.contact_id) "
                     "AND NOT EXISTS (SELECT 1 FROM platform.contact_endpoints e WHERE e.contact_id = c.contact_id "
                     "AND e.tipo = 'bsuid');" % (TENANT, self.escritas[0]))
        if len(linhas) > 1:
            raise Falhou("inconclusivo: nasceram %d fichas so com telefone" % len(linhas))
        return linhas[0][0] if linhas else None

    def aceitar(self):
        """O consentimento, sem esperar pela saida: sem BSUID nao ha para onde responder."""
        self.escrever("ola")
        time.sleep(5)  # a pergunta do consentimento regista-se antes de a resposta contar
        self.tocar("continuar")
        aceitou = esperar(lambda: um("/*q:consentiu*/ SELECT count(*) FROM platform.consent_event "
                                     "WHERE contact_id = '%s' AND accepted;" % self.contacto) not in ("", "0"))
        exigir("a ficha antiga aceita", bool(aceitou), "o 'Continuar' nao registou o consentimento")


def ficou_em(contacto):
    return um("/*q:ficou-em*/ SELECT coalesce(merged_into::text, '') FROM platform.contacts WHERE tenant_id = '%s' "
              "AND contact_id = '%s';" % (TENANT, contacto))


def da_ficha(contacto):
    """Um `Cliente` so para ler: o pedido continua a dizer a ficha com que se fez."""
    lida = object.__new__(Cliente)
    lida.contacto = contacto
    return lida


def juntar(cliente, antigo):
    """A segunda ficha passa a escrever do numero da primeira. Devolve a que deixou de valer."""
    deixou = cliente.contacto
    cliente.numero = antigo.numero
    cliente.enviar({"type": "text", "text": {"body": "ola"}})
    ficou = esperar(lambda: ficou_em(deixou), 60)
    exigir("as fichas juntam-se", ficou == antigo.contacto, "nao se fundiram, ou ficou a do pedido", ficou=ficou or None)
    cliente.contacto = ficou
    cliente.exigir_saida("a resposta depois de juntas")
    return deixou


def medir_as_fichas_juntas():
    flags = flags_dos_pods("KAMBA_NUMERARIO")
    exigir("as flags", flag_do_pod("pay", "KAMBA_NUMERARIO") == "ligada" and bool(flags) and set(flags) == {"ligada"},
           "falta uma flag", agr=flags)
    antes = definicoes_de_pagamento()[NUMERARIO]
    antigo, cliente = SoTelefone(), Cliente()
    antigo.aceitar()
    cliente.consentir("ola")
    do_pedido = cliente.contacto
    try:
        gravar_numerario(True)
        vista, _ = encomendar_em_numerario(cliente, 1)
        juntar(cliente, antigo)
        exigir("o pedido diz a ficha antiga", encomendas(da_ficha(do_pedido)) == 1 and encomendas(cliente) == 0,
               "a encomenda mudou de ficha: isto ja nao mede a fusao")
        desde = um("/*q:relogio*/ SELECT clock_timestamp();")
        dado = confirmar_o_dinheiro(vista[3], int(vista[5]), 1)
        exigir("o dono confirma", dado == [["paga", "confirma", ""]], "a confirmacao foi recusada", decisao=dado)
        pagos = saida_com(cliente, "Valor recebido:", desde)
        exigir("o aviso na conversa de agora", len(pagos) == 1 and vista[1] in pagos[0],
               "o aviso nao chegou a ficha que ficou", avisos=len(pagos))
        na_antiga = um("/*q:na-antiga*/ SELECT count(*) FROM platform.agent_replies WHERE contact_id = '%s' "
                       "AND criado_at > '%s';" % (do_pedido, desde))
        exigir("nada na conversa antiga", na_antiga == "0", "escreveu na conversa que deixou de valer", mensagens=na_antiga)
        r = escrever(cliente, "a minha encomenda?")
        exigir("o cliente ve o pedido", vista[1] in r["texto"], "nao ve o pedido da ficha antiga", reply_id=r["id"])
    finally:
        with a_repor():
            # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
            repor_o_numerario(antes)
            # Uma ficha com encomenda nao se apaga, nem a que a absorveu (chaves estrangeiras).
            if encomendas(da_ficha(do_pedido)):
                clientes.remove(cliente)
                if ficou_em(do_pedido):
                    clientes.remove(antigo)
                emitir("fica na loja de ensaio", True, contact_id=do_pedido, ficou_em=ficou_em(do_pedido) or None)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("fichas-juntas: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_as_fichas_juntas()\n")
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + numerario.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
