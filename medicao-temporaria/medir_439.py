"""KAM-439 em STAGING: uma compra abaixo do tecto da loja passa, e uma acima dele e recusada sem deixar encomenda.

    python medir_439.py <raiz do repositorio na versao instalada> --ssh <destino> --chave <chave> [--so-gerar]

Com uma segunda pessoa ficticia, posta na base e tirada no fim: sem ela, acima de 20 000 Kz a loja recusa com o mesmo codigo.
Cliente 1: dois TM-041 em numerario (34 000 Kz), e as duas pessoas confirmam. Cliente 2: tres (51 000 Kz), e a loja recusa.
A mesma loja, o mesmo artigo, o mesmo meio e as mesmas pessoas: so muda o total. Toma a reserva da loja e larga-a. Nao muda o plano nem o nivel.
"""
import argparse, sys
from pathlib import Path


MEDICAO = r'''
QUANTAS = 2
_esperar_pela_ultima = esperar_pela_ultima

def dar_por_entregues(cliente):
    """A Meta recusa os clientes ficticios, e o AGR espera pela entrega antes das instrucoes (KAM-680)."""
    sql("/*q:entregues*/ UPDATE platform.outbound_messages SET state = 'delivered', error_code = NULL, delivered_at = now() "
        "WHERE contact_id = '%s' AND delivered_at IS NULL;" % cliente.contacto)

def esperar_pela_ultima(cliente, certa):
    r = _esperar_pela_ultima(cliente, certa)
    dar_por_entregues(cliente)
    return r

def pedir_varias(cliente):
    """`QUANTAS` unidades do TM-041, no lugar dos carregadores da `segunda_pessoa`."""
    r = tocar_no_id(cliente, "art:comprar:TM-041")
    if ids_de(r, "var:"):
        r = tocar_no_id(cliente, ids_de(r, "var:")[0])
    lista = [i for i in ids_de(r, "qty:") if i.endswith(":%d" % QUANTAS)]
    r = tocar_no_id(cliente, lista[0], "list_reply") if lista else escrever(cliente, "quero %d" % QUANTAS)
    emitir("o resumo de %d" % QUANTAS, bool(ids_de(r, "confirm:")), da_lista=bool(lista), resposta=r["texto"][:300])
    return r

def o_tecto():
    linha = sql("/*q:tecto*/ SELECT nivel, tecto_pedido_minor FROM platform.trust_level WHERE tenant_id = '%s';" % TENANT)
    emitir("o nivel e o tecto da loja", len(linha) == 1, nivel_e_tecto=linha)
    return int(linha[0][1])

def por_a_segunda(pessoa):
    sql("/*q:registar*/ INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel, pode_segunda_aprovacao) "
        "VALUES ('%s', '%s', 'funcionario', true) RETURNING contact_id;" % (TENANT, pessoa.contacto))
    exigir("a segunda pessoa conta", segundas_pessoas() == 1, "nao ficou registada")

def a_que_cabe(cliente, segunda):
    vista, _ = encomendar_em_numerario(cliente, 1)
    numero, valor = vista[1], int(vista[5])
    exigir("o valor da que cabe", valor == 3400000, "nao sao 34 000 Kz", encomenda=vista)
    dado = confirmar_o_dinheiro(vista[3], valor, 1)
    emitir("o dono confirma", a_ultima(cliente)[4] == "pendente_confirmacao", decisao=dado, encomenda=a_ultima(cliente))
    segunda.escrever("ola")
    r = escrever(segunda, "%s %d" % (numero, valor // 100))
    emitir("a segunda pessoa confirma", "ficou confirmado" in r["texto"], resposta=r["texto"][:200])
    certa, vista = esperar_pela_ultima(cliente, lambda v: (v[2], v[4]) == ("paga", "paga"))
    exigir("vendido", certa, "a encomenda nao ficou paga", encomenda=vista)

def a_que_passa(cliente, _segunda):
    global QUANTAS
    QUANTAS = 3
    r = ate_ao_resumo(cliente)
    exigir("sao 51 000 Kz", "51 000" in r["texto"].replace("\u00a0", " ") or "51.000" in r["texto"], "outro total", resposta=r["texto"][:300])
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    meio = [i for i in ids_de(r, "meio:") if i.split(":")[1] == "numerario_loja"]
    if meio:
        r = tocar_no_id(cliente, meio[0])
    time.sleep(20)  # uma encomenda que nascesse por evento ja ca estava
    exigir("recusada pelo limite da loja", "passa o limite da loja" in r["texto"] and encomendas(cliente) == 0,
           "nao recusou, ou deixou encomenda", perguntou_o_meio=bool(meio), resposta=r["texto"][:300], encomendas=encomendas(cliente))
    emitir("ha por onde seguir", "falar_com_humano" in ids_de(r, "falar_com_humano"), opcoes=sorted(r["opcoes"]))

def medir_439():
    exigir("o tecto fica entre as duas compras", 3400000 <= o_tecto() < 5100000, "esta loja nao serve para a medicao")
    exigir("nao ha outra segunda pessoa", segundas_pessoas() == 0 and not suspensa(), "a loja ja tem uma, ou esta parada")
    meio = definicoes_de_pagamento()[NUMERARIO]
    segunda, feitos = Cliente(), []
    segunda.consentir("ola")
    try:
        gravar_numerario(True)
        por_a_segunda(segunda)
        for passo in (a_que_cabe, a_que_passa):
            cliente = Cliente()
            feitos.append(cliente)
            cliente.consentir("ola")
            passo(cliente, segunda)
    finally:
        with a_repor():
            retirar_a_segunda(segunda)
            repor_o_numerario(meio)
            ficam = [c for c in feitos if encomendas(c)]
            # Quem encomendou ou confirmou nao se apaga (chaves estrangeiras).
            for quem in ficam + ([segunda] if ficam else []):
                clientes.remove(quem)
            for c in ficam:
                emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''


def main():
    a = argparse.ArgumentParser()
    a.add_argument("raiz", type=Path)
    a.add_argument("--ssh", required=True)
    a.add_argument("--chave", type=Path, required=True)
    a.add_argument("--so-gerar", action="store_true")
    o = a.parse_args()
    sys.path.insert(0, str(o.raiz / "tools"))
    from k3s_staging import aplicar, carrinho, consulta, conversa, jornada, numerario, pagamento, reserva_cli, segunda_pessoa, stock, valores

    aplicar.exigir_staging("staging", {})
    texto = jornada.guiao("staging", ["k3s", "kubectl"], valores.Configuracao(o.raiz).valores)
    assert texto.count(conversa.LACO_DO_G2) == 1 and texto.count(conversa.ANCORA) == 1, "o guiao do G2 mudou"
    pecas = (stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + "\nTELEFONE = None\n" + numerario.MEDICAO
             + "\nCOM_O_TELEFONE = False\nESPERA_DO_DONO_S = 0\n" + segunda_pessoa.MEDICAO + MEDICAO)
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_439()\n").replace(
        conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)
    compile(texto, "<guiao>", "exec")
    if o.so_gerar:
        print("guiao gerado,", len(texto), "caracteres")
        return 0
    return reserva_cli.durante(
        o.raiz, argparse.Namespace(ambiente="staging", ssh=o.ssh, chave=o.chave, comando="medir-kam-439"),
        lambda: valores.correr_no_no(valores.transporte_ssh(o.ssh, o.chave), texto, tempo=1800, em_directo=True))


if __name__ == "__main__":
    sys.exit(main())
