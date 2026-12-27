"""A segunda pessoa em `staging` (KAM-433, KAM-495 e KAM-497): acima do limiar, o dono confirma e so a outra pessoa da loja fecha o pagamento.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `numerario`.

1. as flags estao no COM e em cada Pod do AGR;
2. sem segunda pessoa, uma compra acima do limiar recusa-se antes de haver encomenda;
3. ela regista-se como a loja a regista: um codigo escrito no WhatsApp, o aviso ao dono, e o lote. Com ela, a mesma compra fica registada em numerario;
4. o dono confirma: o pedido **nao** fica pago, e a segunda pessoa recebe o pedido, sem o valor;
5. ela escreve um valor errado e nada muda;
6. a KAMBA para as confirmacoes da loja (KAM-495): ela escreve o valor certo, ouve que estao paradas, e nada muda. Duas
   pessoas levantam, com as funcoes que o acesso de excepcao chama;
7. a loja muda de dono (KAM-497), para outro contacto ficticio: a confirmacao do anterior deixa de contar, o novo ouve que
   tem de esperar um dia, e passado esse dia (encurtado na base) confirma ele. Com `--com-o-telefone` este passo nao corre;
8. ela escreve o certo, e so entao esta pago. O cliente recebe o aviso.

**Com `--com-o-telefone`**, o aviso do registo chega ao WhatsApp do dono verdadeiro, e o passo 4 e uma mensagem do dono verdadeiro: a medicao diz o numero e o valor, espera ate
meia hora, e depois confere que o dono recebeu o desfecho. Sem ela, o dono e um contacto ficticio do principio ao fim: o
aviso «Uma pessoa escreveu o codigo» parecia um ataque a quem tem o telefone da loja de ensaio. A Meta recusa esse numero,
e por isso a entrega do aviso marca-se na base. A confirmacao do dono e a funcao da base que o
WhatsApp dele chama, com o confirmador da loja de ensaio.

**Limites.** A segunda pessoa e um numero ficticio: o que escreve entra pelo webhook, e o que ouve so se ve ser escrito,
porque a Meta recusa o numero. O pedido do codigo escreve-se na base, e nao no painel; as 72 h encurtam-se, tambem na base.

**O que muda em `staging`.** A definicao do numerario volta ao que era, numa versao nova, e a segunda pessoa deixa de o
ser. Uma suspensao desta medicao fica levantada, tambem se falhar. Ficam **uma encomenda sintetica** paga do `stg-carregador` e os dois contactos: a base nao deixa apaga-los. Se
falhar a meio dos passos 5 a 8, a encomenda fica a espera de confirmacao e nao expira. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. segunda-pessoa --ambiente staging --ssh <destino> --chave <chave> [--com-o-telefone]`.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, numerario, pagamento, stock, valores

TEMPO_S = 1500
#: O que se espera por uma mensagem do dono verdadeiro.
ESPERA_DO_DONO_S = 1800

MEDICAO = r'''
ACTOR = "medicao-KAM-433"
CARREGADOR = "stg-carregador"


def quantas_passam_o_limiar():
    limiar = um("/*q:limiar*/ SELECT platform.ten_tecto('%s', 'manual_dupla_acima_minor');" % TENANT)
    if not limiar:
        raise Falhou("inconclusivo: a loja nao declara o limiar das duas pessoas")
    return int(limiar) // int(oferta(CARREGADOR)["precoMinor"]) + 1


def pedir_varias(cliente):
    return escrever(cliente, "quero %d carregadores de parede" % quantas_passam_o_limiar())


def ate_ao_resumo(cliente):
    """A da `pagamento` compra uma unidade; aqui a compra passa o limiar. E por aqui que a `numerario` encomenda."""
    r = pedir_varias(cliente)
    exigir("o resumo", len(ids_de(r, "confirm:")) == 1, "nao chegou ao Confirmar", reply_id=r["id"])
    return r


def segundas_pessoas():
    return int(um("/*q:segundas*/ SELECT count(*) FROM platform.payment_confirmers WHERE tenant_id = '%s' AND ativo "
                  "AND pode_segunda_aprovacao AND papel <> 'dono';" % TENANT) or 0)


def pedido_de_registo():
    linhas = sql("/*q:pedido*/ SELECT id, estado, coalesce(contact_id::text, ''), "
                 "coalesce(round(extract(epoch FROM prazo - now()) / 3600)::text, '') "
                 "FROM platform.payment_confirmer_requests WHERE tenant_id = '%s' ORDER BY criado_at DESC LIMIT 1;" % TENANT)
    return linhas[0] if linhas else None


def largar_o_registo(pedido):
    """So o desta medicao: a loja pode ter um verdadeiro."""
    sql("/*q:largar*/ UPDATE platform.payment_confirmer_requests SET estado = 'cancelado', decidido_at = now() "
        "WHERE id = '%s' AND estado IN ('pedido', 'provado', 'em_espera') RETURNING id;" % pedido)


def registar_a_segunda(pessoa):
    """O codigo, a prova, o aviso ao dono e o lote. So o codigo e as 72 h passam pela base."""
    import hashlib, secrets
    codigo = "".join(secrets.choice("23456789ABCDEFGHJKMNPQRSTUVWXYZ") for _ in range(7)) + secrets.choice("23456789")
    resumo = hashlib.sha256(codigo.encode()).hexdigest()
    novo = sql("/*q:pedir*/ INSERT INTO platform.payment_confirmer_requests (tenant_id, codigo_resumo, prazo) "
               "VALUES ('%s', '%s', now() + interval '1 hour') ON CONFLICT DO NOTHING RETURNING id;" % (TENANT, resumo))
    if not novo:
        raise Falhou("inconclusivo: a loja de ensaio ja tem um registo em curso")
    pessoa.registo = novo[0][0]
    desde = um("/*q:relogio*/ SELECT clock_timestamp();")
    r = escrever(pessoa, "equipa %s-%s" % (codigo[:4], codigo[4:]))
    feito = pedido_de_registo()
    exigir("o codigo prova o telefone", "digo est\u00e1 certo" in r["texto"] and feito[2] == pessoa.contacto,
           "o codigo nao serviu", reply_id=r["id"], pedido=feito)
    avisos = int(um("/*q:aviso_ao_dono*/ SELECT count(*) FROM platform.agent_replies WHERE tenant_id = '%s' "
                    "AND texto LIKE 'Uma pessoa escreveu o c_digo%%' AND criado_at >= '%s';" % (TENANT, desde)) or 0)
    # Com a janela do dono fechada o aviso espera por ele, e as 72 h tambem.
    exigir("a espera so comeca com o aviso ao dono", (feito[1], feito[3], avisos) in (("em_espera", "72", 1), ("provado", "1", 0)),
           "a espera nao bate com o aviso", estado=feito[1], horas=feito[3], avisos=avisos)
    if segundas_pessoas():
        raise Falhou("a pessoa ja conta antes das 72 h")
    if feito[1] == "provado":
        # Ninguem pode avisar o dono, e sem aviso o lote nao regista: o resto mede-se com ela escrita na base.
        emitir("o lote fica por medir: a janela do dono esta fechada", True, estado=feito[1])
        sql("/*q:registar*/ INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel, pode_segunda_aprovacao) "
            "VALUES ('%s', '%s', 'funcionario', true) RETURNING contact_id;" % (TENANT, pessoa.contacto))
        return
    if not COM_O_TELEFONE:
        # O numero ficticio recusa o aviso, e o reenvio torna a recusa-lo: marca-se ate o lote passar.
        exigir("o lote regista-a", bool(esperar(lambda: entregar_o_aviso(novo[0][0]) and segundas_pessoas(), 180)),
               "tres minutos depois ainda nao conta", pedido=pedido_de_registo())
        return
    exigir("o aviso saiu", bool(esperar(lambda: int(um(
        "/*q:aviso_enviado*/ SELECT count(*) FROM platform.outbound_messages WHERE tenant_id = '%s' AND state IN "
        "('sent', 'delivered', 'read') AND starts_with(idempotency_key, 'segunda_pessoa:%s:');" % (TENANT, novo[0][0])) or 0),
        ESPERA_DO_EVENTO_S)), "o WhatsApp nao aceitou o aviso ao dono")
    sql("/*q:encurtar*/ UPDATE platform.payment_confirmer_requests SET prazo = now() "
        "WHERE id = '%s' AND estado = 'em_espera' RETURNING id;" % novo[0][0])
    exigir("o lote regista-a", bool(esperar(segundas_pessoas, 180)), "tres minutos depois ainda nao conta",
           pedido=pedido_de_registo())


def entregar_o_aviso(pedido):
    """Como se o WhatsApp do dono o tivesse aceitado, e as 72 h tivessem passado. Verdade se ha um aviso."""
    return bool(int(um("/*q:entregar_o_aviso*/ BEGIN; UPDATE platform.payment_confirmer_requests SET estado = 'em_espera', "
                       "prazo = now() WHERE id = '%s' AND estado IN ('em_espera', 'provado'); "
                       "UPDATE platform.outbound_messages SET state = 'sent' WHERE tenant_id = '%s' "
                       "AND starts_with(idempotency_key, 'segunda_pessoa:%s:') AND state NOT IN ('sent', 'delivered', 'read'); "
                       "COMMIT; SELECT count(*) FROM platform.outbound_messages WHERE tenant_id = '%s' "
                       "AND starts_with(idempotency_key, 'segunda_pessoa:%s:');" % (pedido, TENANT, pedido, TENANT, pedido)) or 0))


def retirar_a_segunda(pessoa):
    if getattr(pessoa, "registo", None):
        largar_o_registo(pessoa.registo)
    sql("/*q:retirar*/ DELETE FROM platform.payment_confirmers WHERE tenant_id = '%s' AND contact_id = '%s' "
        "AND papel = 'funcionario' RETURNING contact_id;" % (TENANT, pessoa.contacto))
    emitir("reposicao da segunda pessoa", segundas_pessoas() == 0, segundas=segundas_pessoas())
    if segundas_pessoas():
        raise Falhou("a segunda pessoa de ensaio continua registada")


def suspensa():
    """A suspensao viva da loja toda, ou vazio."""
    return um("/*q:suspensa*/ SELECT id FROM platform.payment_confirmation_suspensions WHERE tenant_id = '%s' "
              "AND contact_id IS NULL AND levantado_at IS NULL;" % TENANT)


def suspender():
    return um("/*q:suspender*/ SET app.tenant_id = '%s'; SELECT platform.confirmacoes_suspender("
              "NULL, 'medicao em staging', '%s');" % (TENANT, ACTOR))


def levantar(quem):
    return um("/*q:levantar*/ SET app.tenant_id = '%s'; SELECT platform.confirmacoes_levantar("
              "'%s', 'medicao em staging', 'documento', '%s');" % (TENANT, suspensa(), quem))


def com_as_confirmacoes_paradas(cliente, segunda, certo):
    """O valor certo, com a loja parada, nao fecha nada."""
    desfecho = suspender()
    exigir("a KAMBA para as confirmacoes", desfecho == "loja_suspensa", "a base nao as parou", desfecho=desfecho)
    r = escrever(segunda, certo)
    exigir("parada, a confirmacao recusa-se", "parou as confirma" in r["texto"] and a_ultima(cliente)[4] == "pendente_confirmacao",
           "mexeu na cobranca, ou nao o disse", reply_id=r["id"], encomenda=a_ultima(cliente))
    passos = [levantar(ACTOR), levantar(ACTOR), levantar(ACTOR + "-b")]
    exigir("levantar pede duas pessoas", passos == ["falta_outra_pessoa", "falta_outra_pessoa", "levantada"] and not suspensa(),
           "levantou-se com uma, ou ficou parada", passos=passos)


def com_outro_dono(cliente, segunda, numero, certo):
    """O que esperava pelo dono anterior e do novo, e a confirmacao do anterior ja nao fecha nada. O papel volta com o `dono_desviado`."""
    novo = Cliente()
    novo.consentir("ola")
    clientes.remove(novo)
    sql("/*q:trocar_o_dono*/ SET app.tenant_id = '%s'; SELECT platform.definir_dono('%s', 'troca_de_telefone', true);"
        % (TENANT, novo.contacto))
    r = escrever(segunda, certo)
    exigir("a confirmacao do dono anterior deixa de contar",
           "espera da sua confirma" in r["texto"] and a_ultima(cliente)[4] == "pendente_confirmacao",
           "a segunda pessoa fechou o pagamento com ela", reply_id=r["id"], encomenda=a_ultima(cliente))
    r = escrever(novo, certo)
    exigir("no primeiro dia o dono novo espera", "espera um dia" in r["texto"] and a_ultima(cliente)[4] == "pendente_confirmacao",
           "mexeu na cobranca, ou nao lho disse", reply_id=r["id"], encomenda=a_ultima(cliente))
    sql("/*q:passa-o-dia*/ BEGIN; UPDATE platform.contacts SET papel_mudou_at = papel_mudou_at - interval '25 hours' "
        "WHERE tenant_id = '%s' AND contact_id = '%s'; %sCOMMIT;" % (TENANT, novo.contacto, CONFIRMADOR_DO_DONO))
    r = escrever(novo, certo)
    exigir("depois, o dono novo confirma", numero in r["texto"] and "pessoa" in r["texto"] and a_ultima(cliente)[4] == "pendente_confirmacao",
           "a confirmacao dele nao entrou", reply_id=r["id"], encomenda=a_ultima(cliente))


def o_que_o_dono_fez(cobranca):
    """`[contacto, decisao]` da primeira aprovacao desta cobranca."""
    linhas = sql("/*q:primeira*/ SELECT actor_contact_id, decisao FROM platform.manual_confirmations "
                 "WHERE charge_id = '%s' AND fase = 'confirmacao' ORDER BY criado_at LIMIT 1;" % cobranca)
    return linhas[0] if linhas else None


def pelo_dono(numero, cobranca, valor):
    """Devolve o contacto do dono, se foi ele a escrever do telefone."""
    if not COM_O_TELEFONE:
        dado = confirmar_o_dinheiro(cobranca, valor, 1)
        exigir("o dono confirma", dado == [["pendente_confirmacao", "exige_segunda", ""]],
               "uma so pessoa chegou, ou a loja nao tem confirmador", decisao=dado)
        return None
    emitir("a espera do dono", True, escrever="%s %d" % (numero, valor // 100), minutos=ESPERA_DO_DONO_S // 60)
    feito = esperar(lambda: o_que_o_dono_fez(cobranca), ESPERA_DO_DONO_S)
    exigir("o dono confirma", bool(feito) and feito[1] == "exige_segunda", "o dono nao confirmou, ou chegou uma so pessoa",
           decisao=feito[1] if feito else None)
    return feito[0]


def as_duas_pessoas(cliente, segunda):
    vista, _ = encomendar_em_numerario(cliente, 1)
    numero, cobranca, valor = vista[1], vista[3], int(vista[5])
    desde = um("/*q:relogio*/ SELECT clock_timestamp();")
    dono = pelo_dono(numero, cobranca, valor)
    exigir("com uma pessoa nao esta pago", a_ultima(cliente)[4] == "pendente_confirmacao", "a cobranca nao ficou a espera",
           encomenda=a_ultima(cliente))
    if dono is None:
        # Ninguem escreveu no telefone do dono, e por isso o pedido so sai quando ela fala com a loja.
        segunda.escrever("ola")
    pedidos = saida_com(segunda, "falta a sua", desde)
    exigir("o pedido a segunda pessoa", len(pedidos) == 1 and numero in pedidos[0] and kz(valor) not in pedidos[0],
           "nao recebeu o pedido, ou ele diz o valor", pedidos=len(pedidos))
    segunda.exigir_saida("a segunda pessoa ouve")

    r = escrever(segunda, "%s %d" % (numero, valor // 100 + 1))
    exigir("o valor errado dela", "valor n" in r["texto"] and a_ultima(cliente)[4] == "pendente_confirmacao",
           "mexeu na cobranca, ou nao o disse", reply_id=r["id"])
    com_as_confirmacoes_paradas(cliente, segunda, "%s %d" % (numero, valor // 100))
    if dono is None:
        com_outro_dono(cliente, segunda, numero, "%s %d" % (numero, valor // 100))
    desde = um("/*q:relogio*/ SELECT clock_timestamp();")
    r = escrever(segunda, "%s %d" % (numero, valor // 100))
    exigir("a segunda pessoa confirma", "ficou confirmado" in r["texto"], "nao lho disse", reply_id=r["id"])
    certa, vista = esperar_pela_ultima(cliente, lambda v: (v[2], v[4]) == ("paga", "paga"))
    exigir("so com as duas esta pago", certa, "a encomenda nao ficou paga", encomenda=vista)
    pagos = saida_com(cliente, "Valor recebido:", desde)
    exigir("o aviso de pago", len(pagos) == 1 and numero in pagos[0] and kz(valor) in pagos[0],
           "o aviso nao traz o pedido e o valor", avisos=len(pagos))
    if dono is not None:
        class DoDono:
            contacto = dono
        disse = saida_com(DoDono, "A outra pessoa da loja", desde)
        exigir("o dono sabe", len(disse) == 1 and numero in disse[0], "o dono nao recebeu o desfecho", avisos=len(disse))


def medir_a_segunda_pessoa():
    no_com_, no_agr = flag_do_pod("com", "COM_SEGUNDA_PESSOA"), flags_dos_pods("KAMBA_SEGUNDA_PESSOA")
    exigir("as flags", no_com_ == "1" and bool(no_agr) and set(no_agr) == {"ligada"}, "falta uma flag",
           com=no_com_, agr=no_agr)
    recuperar_o_dono()
    if segundas_pessoas():
        raise Falhou("inconclusivo: a loja de ensaio ja tem uma segunda pessoa")
    if suspensa():
        raise Falhou("inconclusivo: as confirmacoes da loja de ensaio estao paradas")
    antes = definicoes_de_pagamento()[NUMERARIO]
    cliente, segunda = Cliente(), Cliente()
    cliente.consentir("ola")
    segunda.consentir("ola")
    try:
        gravar_numerario(True)
        r = pedir_varias(cliente)
        exigir("sem segunda pessoa recusa antes", not ids_de(r, "confirm:") and encomendas(cliente) == 0,
               "deixou comprar o que ninguem pode confirmar", reply_id=r["id"], encomendas=encomendas(cliente))
        try:
            if COM_O_TELEFONE:
                registar_a_segunda(segunda)
                as_duas_pessoas(cliente, segunda)
            else:
                with dono_desviado():
                    registar_a_segunda(segunda)
                    as_duas_pessoas(cliente, segunda)
        finally:
            with a_repor():
                # Primeiro a suspensao: a que ficasse parava a loja de ensaio para toda a gente.
                if suspensa():
                    levantar(ACTOR)
                    levantar(ACTOR + "-b")
                    emitir("reposicao das confirmacoes", not suspensa())
                retirar_a_segunda(segunda)
    finally:
        with a_repor():
            # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
            repor_o_numerario(antes)
            # Quem encomendou ou confirmou nao se apaga (chaves estrangeiras).
            if encomendas(cliente):
                for quem in (cliente, segunda):
                    clientes.remove(quem)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str], *, com_o_telefone: bool = False) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("segunda-pessoa: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_segunda_pessoa()\n")
    opcoes = f"\nCOM_O_TELEFONE = {com_o_telefone}\nESPERA_DO_DONO_S = {ESPERA_DO_DONO_S}\n"
    # A `numerario` antes: o `ate_ao_resumo` daqui fica por cima do da `pagamento`.
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + numerario.MEDICAO + opcoes + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def argumentos(analisador: argparse.ArgumentParser) -> None:
    jornada.argumentos(analisador)
    analisador.add_argument("--com-o-telefone", action="store_true",
                            help="espera que o dono verdadeiro confirme do telefone dele, em vez de chamar a base")


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    texto = guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao, com_o_telefone=opcoes.com_o_telefone)
    # A espera pelo dono imprime o pedido e o valor que ele tem de escrever: no fim ja nao servem.
    return valores.correr_no_no(transporte, texto, tempo=TEMPO_S + ESPERA_DO_DONO_S * opcoes.com_o_telefone,
                                em_directo=opcoes.com_o_telefone)
