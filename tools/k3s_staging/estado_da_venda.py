"""Em que ponto esta a venda de uma conversa, em `staging` (KAM-416).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `carrinho`. O cliente nao ve nada disto; o que
se mede e o que a `platform.estado_da_venda` responde, com a conversa parada, depois de cada turno.

1. a flag esta ligada no AGR;
2. o cliente encomenda um passo de cada vez: o resumo, a encomenda, e a declaracao de que pagou;
3. no fim, as respostas dele guardam os passos por ordem, e nao so o ultimo (KAM-663);
4. uma pergunta sobre a loja e um «ola» a meio nao mudam o passo;
5. outro cliente chega ao resumo e escreve «cancelar»: a venda fica cancelada.

**Nao se mede aqui** o colega que toma a conversa nem os estados que so o dono muda: sao da funcao, e os ensaios
`db/tests_agr/test_passo_da_venda.py` passam-nos todos. Fica **uma encomenda sintetica** do `stg-carregador`, com uma
unidade presa e o pagamento declarado, e o contacto dela. O dono da loja de ensaio pode receber o aviso.

`python -m k3s_staging --root .. estado-da-venda --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

MEDICAO = r'''
# O `pagamento_pendente` nao se guarda: di-lo a encomenda.
PASSOS_DA_COMPRA = ["revisao_da_encomenda", "confirmacao_da_encomenda", "pagamento_em_verificacao"]

def estado_da_venda(cliente):
    return um("/*q:estado*/ SELECT coalesce(platform.estado_da_venda(id), 'nenhum') FROM platform.conversations "
              "WHERE contact_id = '%s';" % cliente.contacto)


def exigir_estado(cliente, rotulo, esperado):
    # O passo grava-se depois de a resposta sair.
    esperar(lambda: estado_da_venda(cliente) == esperado, 15)
    visto = estado_da_venda(cliente)
    exigir(rotulo, visto == esperado, "esperava-se " + esperado, estado=visto)


def fica(cliente, rotulo, esperado):
    """O que nao pode mudar: da-se tempo a escrita antes de olhar."""
    time.sleep(3)
    exigir_estado(cliente, rotulo, esperado)


def ate_ao_resumo(cliente):
    r = escrever(cliente, "quero comprar carregador")
    # KAM-388: com a flag, a quantidade so se pergunta depois do "Comprar".
    comprar = [t for t, i in r["opcoes"].items() if i.startswith("art:comprar:")]
    if comprar:
        r = tocar(cliente, r, comprar[0])
    quantas = [t for t, i in r["opcoes"].items() if i.startswith("qty:")]
    if quantas:
        r = tocar(cliente, r, quantas[0], "list_reply")
    exigir_estado(cliente, "o resumo da encomenda", "revisao_da_encomenda")
    return r


def comprar(cliente):
    resumo = ate_ao_resumo(cliente)
    escrever(cliente, "a que horas abrem?")
    fica(cliente, "uma pergunta sobre a loja nao mexe na venda", "revisao_da_encomenda")
    confirmar = [t for t, i in resumo["opcoes"].items() if i.startswith("confirm:")]
    exigir("o botao de confirmar", len(confirmar) == 1, "o resumo nao o traz", reply_id=resumo["id"])
    tocar(cliente, resumo, confirmar[0])
    esperar(lambda: encomendas(cliente) == 1, 60)
    exigir_estado(cliente, "a encomenda espera o pagamento", "pagamento_pendente")
    escrever(cliente, "ola")
    fica(cliente, "um ola nao apaga a encomenda", "pagamento_pendente")
    r = escrever(cliente, "ja paguei")
    qual = [t for t, i in r["opcoes"].items() if i.startswith("pago:")]
    if qual:
        tocar(cliente, r, qual[0], "list_reply")
    exigir_estado(cliente, "o cliente disse que pagou", "pagamento_em_verificacao")
    # A cobranca declarada ja chegava para a leitura: o passo guardado e que prova que o AGR escreveu.
    guardado = esperar(lambda: um("/*q:guardado*/ SELECT coalesce(max(estado_da_venda), '') FROM platform.conversations "
                                  "WHERE contact_id = '%s' AND estado_da_venda = 'pagamento_em_verificacao';"
                                  % cliente.contacto), 15)
    exigir("o AGR guardou a declaracao", bool(guardado), "so a cobranca o diz", guardado=guardado)
    def os_passos():
        return um("/*q:passos*/ SELECT coalesce(string_agg(passo_da_venda, ',' ORDER BY turno_iniciado_em), '') "
                  "FROM platform.agent_replies WHERE contact_id = '%s';" % cliente.contacto)

    def por_ordem():
        vistos = [p for p in os_passos().split(",") if p in PASSOS_DA_COMPRA]
        return [p for i, p in enumerate(vistos) if i == 0 or p != vistos[i - 1]] == PASSOS_DA_COMPRA

    # Enquanto a resposta se envia, a linha dela esta presa, e o AGR tenta outra vez depois.
    esperar(por_ordem, 20)
    passos = os_passos()
    exigir("os passos da compra por ordem", por_ordem(),
           "falta um passo, ou estao trocados", passos=passos)
    # Uma compra de agora so se conta amanha: aqui ve-se que a leitura existe e responde.
    linhas = um("/*q:abandono*/ SELECT count(*) FROM platform.abandono_por_passo(now() - interval '90 days', now());")
    exigir("a leitura do abandono responde", str(linhas).isdigit(), "nao respondeu", linhas=linhas)


def medir_o_estado():
    valor = flag_do_pod("agr", "KAMBA_ESTADO_DA_VENDA")
    exigir("a flag no agr", valor == "ligada", "esta desligada", flag=valor)
    desiste = Cliente()
    desiste.consentir("ola")
    ate_ao_resumo(desiste)
    escrever(desiste, "cancelar")
    exigir_estado(desiste, "a venda cancelada", "cancelamento")
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        comprar(cliente)
    finally:
        with a_repor():
            # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza do outro.
            if encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("estado-da-venda: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_estado()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
