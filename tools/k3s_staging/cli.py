"""`python -m k3s_staging --root .. (gerar [--verificar] | check | aplicar ...)`.

Codigo de saida: 0 conforme, 1 achados ou um passo que falhou, 2 recusado.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kamba_yaml import YamlSubsetError

from . import (
    acesso_ao_atendimento, activacao_da_loja, ajuda_na_pesquisa, apagar_a_pedido, aplicar, aprovacao_do_dono, assistente_no_painel, atendimento, avisos_ao_dono, avisos_da_meta, avisos_fora_das_24h,
    avisos_guardados, avisos_por_sms,
    aviso_do_ritmo, canais, cartao_da_loja, catalogo_da_loja, cancelar, cancelar_encomenda, carrinho, carrinho_guardado, codigo_do_artigo, cofre, comprovativo_sem_modelo, conta_confirmada, consulta, conversa, copia_dos_dados, corrigir_telefone,
    dados_do_cliente, dados_ficticios, definicoes, dias_marcados, encomenda_incerta, encomendas_de_ensaio, entrega_ao_domicilio, entregas, escolhas, estado_da_venda,
    expirados_juntos, ficha, fichas_juntas, filtros, fonte, foto_do_produto, frases, frases_de_perigo, gerar, gestao, incompletos, instalacao, jobs, jornada, lembretes, levantamento,
    lint,
    loja_no_primeiro_passo, lote, menu, navegabilidade, no_servidor, numerario, numero_da_loja, pagamento, pagar_a_antiga, paguei_qual, passagem_com_motivo, passagem_falhada, passagem_por_configurar, perguntas_do_perigo, pesquisa_por_descricao, pontos_na_conversa, por_entregar, preparacao, purga_das_conversas, recebeu, reembolsos, registo_da_loja, registo_do_numero, registos_parados, releitura, reserva_cli, templates_da_loja,
    resposta_da_pessoa, resposta_no_painel, retidos, revisao,
    saida_e_entrega, segunda_pessoa, sincronizacao_da_loja, stock, stock_por_ponto, sugestoes, textos_da_compra, textos_do_codigo, textos_do_parar, trocar, trocar_a_fotografia, valores, variantes, varios_clientes, visita_a_loja, yaml_estrito,
)
from .ambiente import AMBIENTES


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="k3s_staging", description=__doc__)
    analisador.add_argument("--root", type=Path, default=Path("."))
    comandos = analisador.add_subparsers(dest="comando", required=True)
    g = comandos.add_parser("gerar", help="os manifestos dos dois ambientes, a partir do compose de cada um")
    g.add_argument("--verificar", action="store_true")
    comandos.add_parser("check", help="os manifestos versionados contra o compose")
    comandos.add_parser("jobs", help="o inventario dos jobs, com a linha de cada ponto de entrada (KAM-280)")
    a = comandos.add_parser("aplicar", help="prepara a base e aplica a pilha num cluster")
    aplicar.argumentos(a)
    s = comandos.add_parser("segredos", help="gera no no os segredos internos de staging, sem os trazer de la")
    valores.argumentos(s)
    dados_ficticios.argumentos(comandos.add_parser("dados-ficticios", help="em staging, o NIF e o telefone inventados pelas medicoes passam a abrir (KAM-618)"))
    trocar.argumentos(comandos.add_parser("trocar", help="troca no no um segredo de staging, sem o mostrar (KAM-577)"))
    cofre.argumentos(comandos.add_parser("valores-de-prod", help="os valores de producao, do cofre para o cluster (KAM-574)"))
    t = comandos.add_parser("atendimento", help="a platform app e a conta da loja no Chatwoot, no no (KAM-333)")
    atendimento.argumentos(t)
    acesso_ao_atendimento.argumentos(comandos.add_parser("acesso-ao-atendimento", help="uma pessoa ficticia entra no painel do atendimento, e sai, no no: medicao, nao gate (KAM-590)"))
    j = comandos.add_parser("jornada", help="a jornada do cliente contra o staging real, no no: o gate G2 (KAM-351)")
    jornada.argumentos(j)
    c = comandos.add_parser("conversa", help="a conversa do Vendedor em staging, no no: medicao, nao gate (KAM-363, KAM-364)")
    jornada.argumentos(c)
    d = comandos.add_parser("definicoes", help="o silencio do dono em staging, no no: medicao, nao gate (KAM-425)")
    jornada.argumentos(d)
    e = comandos.add_parser("stock", help="o stock escrito pelo dono em staging, no no: medicao, nao gate (KAM-390)")
    jornada.argumentos(e)
    f = comandos.add_parser("carrinho", help="remover pela lista e o preco que muda em staging, no no: medicao, nao gate (KAM-392)")
    jornada.argumentos(f)
    h = comandos.add_parser("escolhas", help="a compra so com toques e o modelo em baixo em staging, no no: medicao, nao gate (KAM-458)")
    jornada.argumentos(h)
    i = comandos.add_parser("instalacao", help="compras durante uma instalacao em staging, no no: medicao, nao gate (KAM-459)")
    jornada.argumentos(i)
    p = comandos.add_parser("passagem-falhada", help="o cliente volta ao assistente com o Chatwoot em baixo, no no: medicao, nao gate (KAM-459)")
    jornada.argumentos(p)
    pc = comandos.add_parser("passagem-por-configurar", help="uma pessoa pedida a uma loja sem o atendimento configurado, no no: medicao, nao gate (KAM-447)")
    jornada.argumentos(pc)
    pm = comandos.add_parser("passagem-com-motivo", help="um artigo em falta com o Chatwoot em baixo, no no: medicao, nao gate (KAM-476)")
    jornada.argumentos(pm)
    rp = comandos.add_parser("resposta-da-pessoa", help="o que uma pessoa escreve no Chatwoot chega ao cliente, no no: medicao, nao gate (KAM-448)")
    jornada.argumentos(rp)
    z = comandos.add_parser("entregas", help="as zonas de entrega e a taxa em staging, no no: medicao, nao gate (KAM-396)")
    jornada.argumentos(z)
    q = comandos.add_parser("consulta", help="as encomendas do cliente e o «paguei» em staging, no no: medicao, nao gate (KAM-409)")
    jornada.argumentos(q)
    m = comandos.add_parser("lembretes", help="um lembrete depois de um reinicio em staging, no no: medicao, nao gate (KAM-438)")
    lembretes.argumentos(m)
    x = comandos.add_parser("cancelar", help="o cancelar e o tirar ou manter em staging, no no: medicao, nao gate (KAM-460)")
    jornada.argumentos(x)
    x = comandos.add_parser("frases-de-perigo", help="o fim que tem, com o modelo verdadeiro, quem pode estar em perigo em staging, no no: medicao, nao gate (KAM-607)")
    frases_de_perigo.argumentos(x)
    x = comandos.add_parser("perguntas-do-perigo", help="so a pergunta do perigo, feita de varias maneiras ao modelo da guarda em staging, no no: medicao, nao gate (KAM-607)")
    perguntas_do_perigo.argumentos(x)
    x = comandos.add_parser("aviso-do-ritmo", help="o aviso a quem passa das 20 mensagens num minuto em staging, no no: medicao, nao gate (KAM-603)")
    jornada.argumentos(x)
    x = comandos.add_parser("varios-clientes", help="doze clientes a escrever ao mesmo tempo a mesma loja em staging, no no: medicao, nao gate (KAM-625)")
    jornada.argumentos(x)
    c = comandos.add_parser("cancelar-encomenda", help="o cliente cancela uma encomenda e a loja decide a paga em staging, no no: medicao, nao gate (KAM-399)")
    jornada.argumentos(c)
    c = comandos.add_parser("pagar-a-antiga", help="o dinheiro entra na cobranca que o cliente trocou, em staging, no no: medicao, nao gate (KAM-555)")
    jornada.argumentos(c)
    c = comandos.add_parser("aprovacao-do-dono", help="a loja aceita, recusa ou nao responde a um pedido em staging, no no: medicao, nao gate (KAM-432)")
    jornada.argumentos(c)
    c = comandos.add_parser("gestao", help="a loja prolonga, corrige e liberta uma encomenda em staging, no no: medicao, nao gate (KAM-411)")
    jornada.argumentos(c)
    c = comandos.add_parser("assistente-no-painel", help="o dono publica um produto pela conversa do painel em staging, no no: medicao, nao gate (KAM-526)")
    jornada.argumentos(c)
    c = comandos.add_parser("resposta-no-painel", help="um valor solto no WhatsApp depois de confirmar no painel em staging, no no: medicao, nao gate (KAM-525)")
    jornada.argumentos(c)
    c = comandos.add_parser("saida-e-entrega", help="a encomenda que sai, falha e se entrega em staging, no no: medicao, nao gate (KAM-408)")
    jornada.argumentos(c)
    c = comandos.add_parser("recebeu", help="o cliente que diz que nao recebeu em staging, no no: medicao, nao gate (KAM-675)")
    jornada.argumentos(c)
    c = comandos.add_parser("por-entregar", help="o limite do que esta pago e por entregar em staging, no no: medicao, nao gate (KAM-676)")
    jornada.argumentos(c)
    c = comandos.add_parser("visita-a-loja", help="a visita de duas pessoas e o nivel que ela abre em staging, no no: medicao, nao gate (KAM-677)")
    jornada.argumentos(c)
    p = comandos.add_parser("levantamento", help="os pontos de levantamento em staging, no no: medicao, nao gate (KAM-397)")
    jornada.argumentos(p)
    p = comandos.add_parser("pontos-na-conversa", help="o ponto na conversa do cliente em staging, no no: medicao, nao gate (KAM-397)")
    jornada.argumentos(p)
    p = comandos.add_parser("stock-por-ponto", help="o stock por loja ou armazem na conversa em staging, no no: medicao, nao gate (KAM-391)")
    jornada.argumentos(p)
    d = comandos.add_parser("dias-marcados", help="um dia que a loja fecha, na conversa em staging, no no: medicao, nao gate (KAM-474)")
    jornada.argumentos(d)
    f = comandos.add_parser("ficha", help="os botoes do artigo e a ficha dele em staging, no no: medicao, nao gate (KAM-388)")
    jornada.argumentos(f)
    f = comandos.add_parser("foto-do-produto", help="a fotografia do produto na conversa em staging, no no: medicao, nao gate (KAM-362)")
    jornada.argumentos(f)
    f = comandos.add_parser("trocar-a-fotografia", help="o dono troca a fotografia de um produto pelo painel em staging, no no: medicao, nao gate (KAM-614)")
    jornada.argumentos(f)
    f = comandos.add_parser("frases", help="as frases que o cliente escreve por palavras dele, com o modelo verdadeiro, em staging, no no: medicao, nao gate (KAM-583)")
    jornada.argumentos(f)
    f = comandos.add_parser("navegabilidade", help="as 40 frases e os percursos do cliente, com o modelo verdadeiro, em staging, no no: medicao, nao gate (KAM-665)")
    jornada.argumentos(f)
    m = comandos.add_parser("menu", help="o menu de entrada e a retoma do que ficou a meio em staging, no no: medicao, nao gate (KAM-383)")
    jornada.argumentos(m)
    c = comandos.add_parser("canais", help="a rota que liga o numero de uma loja, do onboarding-web ao gwy-canais, em staging, no no: medicao, nao gate (KAM-443)")
    jornada.argumentos(c)
    t = comandos.add_parser("templates-da-loja", help="as mensagens-modelo de uma loja nova e o aviso do guia ao dono, em staging, no no: medicao, nao gate (KAM-550)")
    jornada.argumentos(t)
    al = comandos.add_parser("activacao-da-loja", help="a loja de ensaio faz o teste do dono e activa-se sozinha, em staging, no no: medicao, nao gate (KAM-547)")
    jornada.argumentos(al)
    cc = comandos.add_parser("conta-confirmada", help="a conta bancaria que o dono confirma, numa loja propria, em staging, no no: medicao, nao gate (KAM-504)")
    jornada.argumentos(cc)
    n = comandos.add_parser("numero-da-loja", help="o numero ligado a uma loja comparado com o do dono, em staging, no no: medicao, nao gate (KAM-541)")
    jornada.argumentos(n)
    cl = comandos.add_parser("catalogo-da-loja", help="cinco produtos por ficheiro levam uma loja nova ao teste do dono, em staging, no no: medicao, nao gate (KAM-549)")
    jornada.argumentos(cl)
    si = comandos.add_parser("sincronizacao-da-loja", help="a sincronizacao do WhatsApp de uma loja, do pedido ao guia, em staging, no no: medicao, nao gate (KAM-543)")
    jornada.argumentos(si)
    pp = comandos.add_parser("loja-no-primeiro-passo", help="uma loja que parou antes de existir, vista, repetida e desfeita, em staging, no no: medicao, nao gate (KAM-537)")
    jornada.argumentos(pp)
    rp = comandos.add_parser("registos-parados", help="os recursos sem loja e os registos que o dono largou, em staging, no no: medicao, nao gate (KAM-537)")
    jornada.argumentos(rp)
    rn = comandos.add_parser("registo-do-numero", help="o registo na Meta de um numero novo, da ligacao ao PIN apagado, em staging, no no: medicao, nao gate (KAM-548)")
    jornada.argumentos(rn)
    rl = comandos.add_parser("registo-da-loja", help="o registo de uma loja nova, dos documentos a decisao e aos avisos, em staging, no no: medicao, nao gate (KAM-531, KAM-538)")
    registo_da_loja.argumentos(rl)
    cl = comandos.add_parser("cartao-da-loja", help="o pagamento de uma loja a Meta, da palavra do dono ao passo fechado, em staging, no no: medicao, nao gate (KAM-544)")
    jornada.argumentos(cl)
    f = comandos.add_parser("filtros", help="os filtros da pesquisa em staging, no no: medicao, nao gate (KAM-386)")
    jornada.argumentos(f)
    q = comandos.add_parser("ajuda-na-pesquisa", help="o que o cliente recebe quando a pesquisa falha em staging, no no: medicao, nao gate (KAM-387)")
    jornada.argumentos(q)
    pd = comandos.add_parser("pesquisa-por-descricao", help="os artigos achados pelo uso e por outro nome em staging, no no: medicao, nao gate (KAM-415)")
    jornada.argumentos(pd)
    i = comandos.add_parser("encomenda-incerta", help="a encomenda que ficou sem resposta em staging, no no: medicao, nao gate (KAM-440)")
    jornada.argumentos(i)
    b = comandos.add_parser("codigo-do-artigo", help="o codigo de barras e a referencia em staging, no no: medicao, nao gate (KAM-385)")
    jornada.argumentos(b)
    w = comandos.add_parser("variantes", help="um produto por cor e tamanho em staging, no no: medicao, nao gate (KAM-389)")
    jornada.argumentos(w)
    s = comandos.add_parser("sugestoes", help="o que se sugere a quem junta um artigo ao carrinho em staging, no no: medicao, nao gate (KAM-413)")
    jornada.argumentos(s)
    r = comandos.add_parser("reembolsos", help="as devolucoes e o extracto em staging, no no: medicao, nao gate (KAM-404)")
    jornada.argumentos(r)
    m = comandos.add_parser("pagamento", help="escolher e mudar o meio de pagamento em staging, no no: medicao, nao gate (KAM-400)")
    jornada.argumentos(m)
    n = comandos.add_parser("numerario", help="o pedido que expira e o dinheiro que o dono confirma em staging, no no: medicao, nao gate (KAM-401)")
    numerario.argumentos(n)
    y = comandos.add_parser("revisao", help="o resumo final, o prazo da loja e o pedido refeito em staging, no no: medicao, nao gate (KAM-398)")
    jornada.argumentos(y)
    p = comandos.add_parser("segunda-pessoa", help="as duas pessoas que confirmam acima do limiar em staging, no no: medicao, nao gate (KAM-433)")
    segunda_pessoa.argumentos(p)
    r = comandos.add_parser("retidos", help="dois pagamentos retidos, e quem os decide, em staging, no no: medicao, nao gate (KAM-484)")
    retidos.argumentos(r)
    i = comandos.add_parser("incompletos", help="o pagamento recusado, em parte ou sem resposta em staging, no no: medicao, nao gate (KAM-403)")
    jornada.argumentos(i)
    k = comandos.add_parser("carrinho-guardado", help="o carrinho que volta e o lembrete dele em staging, no no: medicao, nao gate (KAM-393)")
    jornada.argumentos(k)
    tp = comandos.add_parser("textos-do-parar", help="o «Saber mais» e a confirmacao do PARAR em staging, no no: medicao, nao gate (KAM-585)")
    jornada.argumentos(tp)
    x = comandos.add_parser("textos-da-compra", help="numerario, prazo passado, ver o carrinho e esvaziar em staging, no no: medicao, nao gate (KAM-471)")
    jornada.argumentos(x)
    d = comandos.add_parser("dados-do-cliente", help="o nome e o numero antes da encomenda em staging, no no: medicao, nao gate (KAM-394)")
    jornada.argumentos(d)
    p = comandos.add_parser("preparacao", help="a preparacao da encomenda e os avisos em staging, no no: medicao, nao gate (KAM-406)")
    jornada.argumentos(p)
    x = comandos.add_parser("entrega-ao-domicilio", help="a zona, a morada e uma encomenda de entrega em staging, no no: medicao, nao gate (KAM-395)")
    jornada.argumentos(x)
    g = comandos.add_parser("avisos-guardados", help="o aviso que espera pelo colega em staging, no no: medicao, nao gate (KAM-475)")
    jornada.argumentos(g)
    f = comandos.add_parser("avisos-fora-das-24h", help="o aviso do pedido com a janela fechada em staging, no no: medicao, nao gate (KAM-553)")
    jornada.argumentos(f)
    e = comandos.add_parser("expirados-juntos", help="varios pedidos que expiram dao um so aviso em staging, no no: medicao, nao gate (KAM-477)")
    expirados_juntos.argumentos(e)
    q = comandos.add_parser("paguei-qual", help="um ja paguei com dois pedidos possiveis pergunta qual em staging, no no: medicao, nao gate (KAM-584)")
    jornada.argumentos(q)
    q = comandos.add_parser("comprovativo-sem-modelo", help="o comprovativo pedido num turno em modo reduzido em staging, no no: medicao, nao gate (KAM-563)")
    jornada.argumentos(q)
    e = comandos.add_parser("fichas-juntas", help="um pedido depois de a ficha do cliente se fundir com outra em staging, no no: medicao, nao gate (KAM-482)")
    jornada.argumentos(e)
    r = comandos.add_parser("releitura", help="a tarefa que rele os conteudos, com o classificador verdadeiro, em staging, no no: medicao, nao gate (KAM-499)")
    jornada.argumentos(r)
    r = comandos.add_parser("apagar-a-pedido", help="o pedido de apagamento de um cliente, nos seis sitios, em staging, no no: medicao, nao gate; apaga (KAM-576)")
    jornada.argumentos(r)
    r = comandos.add_parser("copia-dos-dados", help="a copia dos dados que um cliente pede, em staging, no no: medicao, nao gate (KAM-576)")
    jornada.argumentos(r)
    r = comandos.add_parser("corrigir-telefone", help="a correccao do telefone que um cliente pede, em staging, no no: medicao, nao gate (KAM-576)")
    jornada.argumentos(r)
    r = comandos.add_parser("purga-das-conversas", help="o conteudo com mais de 90 dias sai, em staging, no no: medicao, nao gate; apaga (KAM-564)")
    purga_das_conversas.argumentos(r)
    w = comandos.add_parser("estado-da-venda", help="em que ponto esta a venda depois de cada turno em staging, no no: medicao, nao gate (KAM-416)")
    jornada.argumentos(w)
    t = comandos.add_parser("avisos-da-meta", help="os avisos da Meta sobre o numero, simulados em staging, no no: medicao, nao gate (KAM-441)")
    jornada.argumentos(t)
    w = comandos.add_parser("avisos-ao-dono", help="a encomenda nova dita ao dono em staging, no no: medicao, nao gate (KAM-434)")
    jornada.argumentos(w)
    w = comandos.add_parser("avisos-por-sms", help="o SMS ao dono em staging, com o fornecedor falso ou `--a-serio`, no no: medicao, nao gate (KAM-483)")
    avisos_por_sms.argumentos(w)
    e = comandos.add_parser("encomendas-de-ensaio", help="entrega as encomendas pagas que as medicoes antigas deixaram em staging, no no: nao mede (KAM-528)")
    jornada.argumentos(e)
    v = comandos.add_parser("reserva", help="de quem e staging: ver, tomar, renovar, libertar, urgente (KAM-468)")
    reserva_cli.argumentos(v)
    # O lote conhece as que se correm sozinhas, e mais nenhuma: uma medicao nova entra sem se escrever outra vez.
    medicoes = frozenset(n for n, sub in comandos.choices.items()
                         if "--ssh" in sub._option_string_actions and n not in reserva_cli.SEM_RESERVA)
    # Fora do lote de proposito: so diz alguma coisa com SMS pagos, e corre-se com quem tem o telefone na mao.
    c = comandos.add_parser("textos-do-codigo", help="que texto do codigo por SMS escapa a marca de spam, com `--a-serio`: medicao, nao gate (KAM-573)")
    textos_do_codigo.argumentos(c)
    w = comandos.add_parser("lote", help="varias medicoes de seguida, com staging reservado e um so relatorio (KAM-470)")
    lote.argumentos(w)
    w.set_defaults(conhecidas=medicoes)
    w = comandos.add_parser("pedido", help="o que o servidor tem para medir, em JSON, ou porque o ficheiro nao serve (KAM-608)")
    w.set_defaults(conhecidas=medicoes)
    opcoes = analisador.parse_args(argv)
    raiz = opcoes.root.resolve()
    if getattr(opcoes, "ssh", None) == valores.AQUI:
        valores.esperar_pelo_guiao()
    if reserva_cli.pede_reserva(opcoes):
        return reserva_cli.durante(raiz, opcoes, lambda: _correr(raiz, opcoes))
    return _correr(raiz, opcoes)


def _correr(raiz: Path, opcoes: argparse.Namespace) -> int:
    try:
        if opcoes.comando == "lote":
            return lote.comando(raiz, opcoes, opcoes.conhecidas)
        if opcoes.comando == "pedido":
            print(json.dumps(no_servidor.ler(raiz, opcoes.conhecidas)))
            return 0
        if opcoes.comando == "reserva":
            return reserva_cli.comando(raiz, opcoes)
        if opcoes.comando == "aplicar":
            return aplicar.correr(raiz, opcoes)
        if opcoes.comando == "jobs":
            for linha in jobs.tabela(raiz):
                print(linha)
            return 0
        if opcoes.comando == "segredos":
            return valores.comando(raiz, opcoes)
        if opcoes.comando == "dados-ficticios":
            return dados_ficticios.comando(raiz, opcoes)
        if opcoes.comando == "trocar":
            return trocar.comando(raiz, opcoes)
        if opcoes.comando == "valores-de-prod":
            return cofre.comando(raiz, opcoes)
        if opcoes.comando == "atendimento":
            return atendimento.comando(raiz, opcoes)
        if opcoes.comando == "acesso-ao-atendimento":
            return acesso_ao_atendimento.comando(raiz, opcoes)
        if opcoes.comando == "jornada":
            return jornada.comando(raiz, opcoes)
        if opcoes.comando == "conversa":
            return conversa.comando(raiz, opcoes)
        if opcoes.comando == "definicoes":
            return definicoes.comando(raiz, opcoes)
        if opcoes.comando == "consulta":
            return consulta.comando(raiz, opcoes)
        if opcoes.comando == "stock":
            return stock.comando(raiz, opcoes)
        if opcoes.comando == "carrinho":
            return carrinho.comando(raiz, opcoes)
        if opcoes.comando == "escolhas":
            return escolhas.comando(raiz, opcoes)
        if opcoes.comando == "instalacao":
            return instalacao.comando(raiz, opcoes)
        if opcoes.comando == "frases-de-perigo":
            return frases_de_perigo.comando(raiz, opcoes)
        if opcoes.comando == "perguntas-do-perigo":
            return perguntas_do_perigo.comando(raiz, opcoes)
        if opcoes.comando == "aviso-do-ritmo":
            return aviso_do_ritmo.comando(raiz, opcoes)
        if opcoes.comando == "varios-clientes":
            return varios_clientes.comando(raiz, opcoes)
        if opcoes.comando == "cancelar":
            return cancelar.comando(raiz, opcoes)
        if opcoes.comando == "pagar-a-antiga":
            return pagar_a_antiga.comando(raiz, opcoes)
        if opcoes.comando == "cancelar-encomenda":
            return cancelar_encomenda.comando(raiz, opcoes)
        if opcoes.comando == "aprovacao-do-dono":
            return aprovacao_do_dono.comando(raiz, opcoes)
        if opcoes.comando == "gestao":
            return gestao.comando(raiz, opcoes)
        if opcoes.comando == "assistente-no-painel":
            return assistente_no_painel.comando(raiz, opcoes)
        if opcoes.comando == "resposta-no-painel":
            return resposta_no_painel.comando(raiz, opcoes)
        if opcoes.comando == "por-entregar":
            return por_entregar.comando(raiz, opcoes)
        if opcoes.comando == "visita-a-loja":
            return visita_a_loja.comando(raiz, opcoes)
        if opcoes.comando == "recebeu":
            return recebeu.comando(raiz, opcoes)
        if opcoes.comando == "saida-e-entrega":
            return saida_e_entrega.comando(raiz, opcoes)
        if opcoes.comando == "passagem-falhada":
            return passagem_falhada.comando(raiz, opcoes)
        if opcoes.comando == "passagem-por-configurar":
            return passagem_por_configurar.comando(raiz, opcoes)
        if opcoes.comando == "passagem-com-motivo":
            return passagem_com_motivo.comando(raiz, opcoes)
        if opcoes.comando == "resposta-da-pessoa":
            return resposta_da_pessoa.comando(raiz, opcoes)
        if opcoes.comando == "entregas":
            return entregas.comando(raiz, opcoes)
        if opcoes.comando == "levantamento":
            return levantamento.comando(raiz, opcoes)
        if opcoes.comando == "pontos-na-conversa":
            return pontos_na_conversa.comando(raiz, opcoes)
        if opcoes.comando == "stock-por-ponto":
            return stock_por_ponto.comando(raiz, opcoes)
        if opcoes.comando == "ficha":
            return ficha.comando(raiz, opcoes)
        if opcoes.comando == "foto-do-produto":
            return foto_do_produto.comando(raiz, opcoes)
        if opcoes.comando == "trocar-a-fotografia":
            return trocar_a_fotografia.comando(raiz, opcoes)
        if opcoes.comando == "navegabilidade":
            return navegabilidade.comando(raiz, opcoes)
        if opcoes.comando == "frases":
            return frases.comando(raiz, opcoes)
        if opcoes.comando == "menu":
            return menu.comando(raiz, opcoes)
        if opcoes.comando == "templates-da-loja":
            return templates_da_loja.comando(raiz, opcoes)
        if opcoes.comando == "activacao-da-loja":
            return activacao_da_loja.comando(raiz, opcoes)
        if opcoes.comando == "conta-confirmada":
            return conta_confirmada.comando(raiz, opcoes)
        if opcoes.comando == "numero-da-loja":
            return numero_da_loja.comando(raiz, opcoes)
        if opcoes.comando == "catalogo-da-loja":
            return catalogo_da_loja.comando(raiz, opcoes)
        if opcoes.comando == "loja-no-primeiro-passo":
            return loja_no_primeiro_passo.comando(raiz, opcoes)
        if opcoes.comando == "registos-parados":
            return registos_parados.comando(raiz, opcoes)
        if opcoes.comando == "sincronizacao-da-loja":
            return sincronizacao_da_loja.comando(raiz, opcoes)
        if opcoes.comando == "registo-do-numero":
            return registo_do_numero.comando(raiz, opcoes)
        if opcoes.comando == "registo-da-loja":
            return registo_da_loja.comando(raiz, opcoes)
        if opcoes.comando == "cartao-da-loja":
            return cartao_da_loja.comando(raiz, opcoes)
        if opcoes.comando == "canais":
            return canais.comando(raiz, opcoes)
        if opcoes.comando == "filtros":
            return filtros.comando(raiz, opcoes)
        if opcoes.comando == "pesquisa-por-descricao":
            return pesquisa_por_descricao.comando(raiz, opcoes)
        if opcoes.comando == "ajuda-na-pesquisa":
            return ajuda_na_pesquisa.comando(raiz, opcoes)
        if opcoes.comando == "encomenda-incerta":
            return encomenda_incerta.comando(raiz, opcoes)
        if opcoes.comando == "codigo-do-artigo":
            return codigo_do_artigo.comando(raiz, opcoes)
        if opcoes.comando == "variantes":
            return variantes.comando(raiz, opcoes)
        if opcoes.comando == "sugestoes":
            return sugestoes.comando(raiz, opcoes)
        if opcoes.comando == "dias-marcados":
            return dias_marcados.comando(raiz, opcoes)
        if opcoes.comando == "reembolsos":
            return reembolsos.comando(raiz, opcoes)
        if opcoes.comando == "lembretes":
            return lembretes.comando(raiz, opcoes)
        if opcoes.comando == "pagamento":
            return pagamento.comando(raiz, opcoes)
        if opcoes.comando == "numerario":
            return numerario.comando(raiz, opcoes)
        if opcoes.comando == "incompletos":
            return incompletos.comando(raiz, opcoes)
        if opcoes.comando == "revisao":
            return revisao.comando(raiz, opcoes)
        if opcoes.comando == "segunda-pessoa":
            return segunda_pessoa.comando(raiz, opcoes)
        if opcoes.comando == "retidos":
            return retidos.comando(raiz, opcoes)
        if opcoes.comando == "carrinho-guardado":
            return carrinho_guardado.comando(raiz, opcoes)
        if opcoes.comando == "textos-do-codigo":
            return textos_do_codigo.comando(raiz, opcoes)
        if opcoes.comando == "textos-do-parar":
            return textos_do_parar.comando(raiz, opcoes)
        if opcoes.comando == "textos-da-compra":
            return textos_da_compra.comando(raiz, opcoes)
        if opcoes.comando == "dados-do-cliente":
            return dados_do_cliente.comando(raiz, opcoes)
        if opcoes.comando == "preparacao":
            return preparacao.comando(raiz, opcoes)
        if opcoes.comando == "entrega-ao-domicilio":
            return entrega_ao_domicilio.comando(raiz, opcoes)
        if opcoes.comando == "avisos-guardados":
            return avisos_guardados.comando(raiz, opcoes)
        if opcoes.comando == "avisos-fora-das-24h":
            return avisos_fora_das_24h.comando(raiz, opcoes)
        if opcoes.comando == "expirados-juntos":
            return expirados_juntos.comando(raiz, opcoes)
        if opcoes.comando == "comprovativo-sem-modelo":
            return comprovativo_sem_modelo.comando(raiz, opcoes)
        if opcoes.comando == "paguei-qual":
            return paguei_qual.comando(raiz, opcoes)
        if opcoes.comando == "releitura":
            return releitura.comando(raiz, opcoes)
        if opcoes.comando == "apagar-a-pedido":
            return apagar_a_pedido.comando(raiz, opcoes)
        if opcoes.comando == "copia-dos-dados":
            return copia_dos_dados.comando(raiz, opcoes)
        if opcoes.comando == "corrigir-telefone":
            return corrigir_telefone.comando(raiz, opcoes)
        if opcoes.comando == "purga-das-conversas":
            return purga_das_conversas.comando(raiz, opcoes)
        if opcoes.comando == "fichas-juntas":
            return fichas_juntas.comando(raiz, opcoes)
        if opcoes.comando == "estado-da-venda":
            return estado_da_venda.comando(raiz, opcoes)
        if opcoes.comando == "avisos-da-meta":
            return avisos_da_meta.comando(raiz, opcoes)
        if opcoes.comando == "avisos-ao-dono":
            return avisos_ao_dono.comando(raiz, opcoes)
        if opcoes.comando == "avisos-por-sms":
            return avisos_por_sms.comando(raiz, opcoes)
        if opcoes.comando == "encomendas-de-ensaio":
            return encomendas_de_ensaio.comando(raiz, opcoes)
        if opcoes.comando == "gerar":
            mudados = [f for a in AMBIENTES for f in gerar.gerar(raiz, escrever=not opcoes.verificar, amb=a)]
            for ficheiro in mudados:
                print(f"k3s_staging: {'desactualizado' if opcoes.verificar else 'escrito'}: {ficheiro}")
            return 1 if mudados and opcoes.verificar else 0
        achados = lint.varrer(raiz)
    except (
        fonte.FormaDesconhecida, lint.FormaDesconhecida, aplicar.Recusado, yaml_estrito.YamlRecusado,
        jobs.InventarioInvalido, YamlSubsetError, OSError,
    ) as erro:
        print(f"k3s_staging: {erro}", file=sys.stderr)
        return 2
    for achado in achados:
        print(f"  - {achado}")
    print(f"k3s_staging: {len(achados)} achado(s)" if achados else "k3s_staging: conforme")
    return 1 if achados else 0
