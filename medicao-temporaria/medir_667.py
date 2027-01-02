"""KAM-667 em STAGING: os nomes originais do catalogo TechMarket, com algarismos, chegam ao cliente, e um vende-se.

    python medir_667.py <raiz do repositorio na versao instalada> <piloto|medir|repor> --ssh <destino> --chave <chave>

piloto  muda o nome do TM-041 para o original e volta a po-lo
medir   poe os nomes originais nos que se vendem, poe a venda os 14 retidos pelo nome, pergunta por tres, vende um TM-041
        em numerario (17 000 Kz, cliente ficticio) e, no fim, volta a por o tipo nos nomes. Os 14 ficam a venda
repor   so volta a por o tipo nos nomes, se a `medir` tiver parado a meio

Toma a reserva da loja e larga-a. Nunca escreve num produto cujo codigo nao comece por TM-.
"""
import argparse, base64, sys
from pathlib import Path

import carregar

MEDICAO = r'''
#: O nome escrito pelo cliente, e o codigo do produto que tem de vir na resposta.
PERGUNTAS = [("quanto custa o Dell OptiPlex 7020?", "TM-012"), ("quanto custa a Epson EcoTank L3250?", "TM-031"),
             ("quanto custa o Teclado Logitech K120?", "TM-041")]
DO_CODIGO = {p["sku"]: p for p in CATALOGO}

def numeros():
    """Preco e stock de cada TM-, que a mudanca de nome nao pode mexer."""
    return {s: v[1:3] for s, v in nossos().items()}

def dar_nome(p, nome):
    lido = no_com("/internal/product-variants", sku=p["sku"])
    if lido["nome"] == nome:
        return "ja tinha"
    if not lido["combinacoes"]:
        return "sem versoes"
    feito = no_com("/internal/save-product-variants", sku=p["sku"], nome=nome, versao=lido["versao"],
                   eixos=[{"nome": e["nome"], "valores": [v["nome"] for v in e["valores"]]} for e in lido["eixos"]],
                   combinacoes=[{"valores": c["valores"], "stock": c["stockQuantidade"], "precoMinor": c["precoMinor"]}
                                for c in lido["combinacoes"]])
    return feito["desfecho"] if feito["desfecho"] == "gravada" else json.dumps({k: v for k, v in feito.items() if k != "variantes"})

def dar_nomes(campo, produtos):
    a_venda, mal = nossos(), []
    for p in produtos:
        if p["nome"] == p["original"] or a_venda.get(p["sku"], [""])[0] != "publicado":
            continue
        r = "falhou"
        for _ in range(2):
            try:
                r = dar_nome(p, p[campo])
            except Falhou as e:
                r = str(e)
            if r in ("gravada", "ja tinha"):
                break
            time.sleep(3)
        if r not in ("gravada", "ja tinha"):
            mal.append([p["sku"], r])
            if len(mal) == 5:
                break
    emitir("os nomes (%s)" % campo, not mal, recusados=mal)
    return mal

def publicar_os_retidos():
    retidos = [p for p in CATALOGO if p["porque"] == "nome"]
    tm = nossos()
    ficheiro([p for p in retidos if tm.get(p["sku"], [""])[0] != "publicado"], True, "dos retidos pelo nome")
    tm, mal = nossos(), []
    for p in retidos:
        estado = tm.get(p["sku"], ["nao entrou"])[0]
        r = variantes(p) if estado == "publicado" else estado
        if r not in ("gravada", "ja tinha"):
            mal.append([p["sku"], r])
    emitir("os retidos a venda", not mal, pedidos=len(retidos), ficaram_de_fora=mal)
    return mal

def pedir_o_carregador(cliente):
    """Uma unidade do TM-041, no lugar do carregador das outras medicoes."""
    r = tocar_no_id(cliente, "art:comprar:TM-041")
    for prefixo in ("var:", "qty:"):
        if ids_de(r, prefixo):
            r = tocar_no_id(cliente, ids_de(r, prefixo)[0], "list_reply" if prefixo == "qty:" else "button_reply")
    if not ids_de(r, "confirm:"):
        # Um artigo importado tem stock `indicativo`, e o assistente pede que se escreva a quantidade em vez de dar a lista.
        emitir("a quantidade escreve-se", "quero" in r["texto"], resposta=r["texto"][:300])
        r = escrever(cliente, "quero 1")
        emitir("o resumo lido", bool(ids_de(r, "confirm:")), resposta=r["texto"][:300])
    return r

def perguntar(cliente):
    certas = []
    for frase, sku in PERGUNTAS:
        r = escrever(cliente, frase)
        nome = DO_CODIGO[sku]["original"]
        certas.append(nome in r["texto"] and " Kz" in r["texto"])
        # O cliente e os artigos sao ficticios: a resposta pode ler-se.
        emitir(frase, certas[-1], reply_id=r["id"], resposta=r["texto"][:400])
    passagens = um("/*q:passagens*/ SELECT count(*) FROM platform.handoffs h JOIN platform.conversations c ON c.id = h.conversation_id "
                   "WHERE c.contact_id = '%s';" % cliente.contacto)
    emitir("nenhuma passou a uma pessoa", passagens == "0", passagens=passagens)
    return all(certas) and passagens == "0"

def vender(cliente):
    vista, _ = encomendar_em_numerario(cliente, 1)
    linha = sql("/*q:linha*/ SELECT DISTINCT r.sku LIKE 'TM-041-%%' FROM platform.stock_reservations r WHERE r.order_id = '%s';" % vista[0])
    emitir("a encomenda e do TM-041", linha == [["t"]], visto=linha)
    dado = confirmar_o_dinheiro(vista[3], int(vista[5]), 1)
    exigir("o dono confirma", dado == [["paga", "confirma", ""]], "a confirmacao foi recusada", decisao=dado)
    certa, vista = esperar_pela_ultima(cliente, lambda v: v[2] == "paga")
    exigir("vendido", certa, "o pagamento nao chegou a encomenda", encomenda=vista)

def medir():
    outros, antes_dos_numeros = os_outros(), numeros()
    escolhidos = [p for p in CATALOGO if MODO != "piloto" or p["sku"] == PILOTO]
    if MODO == "repor":
        if dar_nomes("nome", escolhidos):
            raise Falhou("ha nomes por repor")
        return
    certo = False
    try:
        mal = dar_nomes("original", escolhidos)
        if MODO == "medir":
            mal += publicar_os_retidos()
            time.sleep(60)  # a pesquisa le os nomes por evento
            meio = definicoes_de_pagamento()[NUMERARIO]
            cliente = Cliente()
            cliente.consentir("ola")
            try:
                respondeu = perguntar(cliente)
                gravar_numerario(True)
                vender(cliente)
                certo = respondeu and not mal
            finally:
                with a_repor():
                    repor_o_numerario(meio)
                    if encomendas(cliente):
                        clientes.remove(cliente)
                        emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
        else:
            certo = not mal
    finally:
        with a_repor():
            por_repor = dar_nomes("nome", escolhidos)
            emitir("os outros produtos ficaram iguais", outros == os_outros())
            agora = numeros()
            emitir("precos e stocks", True, mudaram=[[s, v, agora.get(s)] for s, v in antes_dos_numeros.items() if agora.get(s) != v])
    if not certo or por_repor:
        raise Falhou("o KAM-667 nao passou inteiro: ver acima")
'''


def main():
    a = argparse.ArgumentParser()
    a.add_argument("raiz", type=Path)
    a.add_argument("modo", choices=("piloto", "medir", "repor"))
    a.add_argument("--ssh", required=True)
    a.add_argument("--chave", type=Path, required=True)
    a.add_argument("--so-gerar", action="store_true")
    o = a.parse_args()
    sys.path.insert(0, str(o.raiz / "tools"))
    from k3s_staging import aplicar, carrinho, consulta, conversa, jornada, numerario, pagamento, reserva_cli, stock, valores

    aplicar.exigir_staging("staging", {})
    texto = jornada.guiao("staging", ["k3s", "kubectl"], valores.Configuracao(o.raiz).valores)
    assert texto.count(conversa.LACO_DO_G2) == 1 and texto.count(conversa.ANCORA) == 1, "o guiao do G2 mudou"
    catalogo = base64.b64encode((Path(__file__).parent / "catalogo.json").read_bytes()).decode()
    carga = carregar.GUIAO.replace("@MODO@", repr(o.modo)).replace("@CATALOGO@", repr(catalogo))
    pecas = (stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + "\nTELEFONE = None\n" + numerario.MEDICAO
             + carga + MEDICAO)
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir()\n").replace(
        conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)
    compile(texto, "<guiao>", "exec")
    if o.so_gerar:
        print("guiao gerado,", len(texto), "caracteres")
        return 0
    return reserva_cli.durante(
        o.raiz, argparse.Namespace(ambiente="staging", ssh=o.ssh, chave=o.chave, comando="medir-kam-667"),
        lambda: valores.correr_no_no(valores.transporte_ssh(o.ssh, o.chave), texto, tempo=2400, em_directo=True))


if __name__ == "__main__":
    sys.exit(main())
