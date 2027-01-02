"""O nome e o numero do cliente antes da encomenda, em `staging` (KAM-394).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as chamadas da `carrinho`, e limpa o contacto sintetico no fim.
Demora dois a tres minutos, a qualquer hora. Nao muda nada na loja e nao cria encomendas: que uma encomenda nasce depois
dos dados mede-o a `pagamento`, que os da antes de comecar.

1. o carrinho aparece com o total e a pergunta do nome, e sem o «Confirmar» (KAM-673);
2. um nome so com numeros volta a ser perguntado, e nada se guarda;
3. o nome guarda-se cifrado, e pergunta-se pelo numero, com os dois botoes;
4. «Usar este número»: o carrinho volta com o botao dele, sem encomenda;
5. o nome nao esta na conversa guardada do AGR nem nos registos do `agr` e do `com`;
6. o COM diz que ja nao falta nada: na compra seguinte nao se pergunta outra vez;
7. «apaguem os meus dados», e o toque: o pedido fica registado e a ficha espera que a conversa pare (KAM-576). Que ela sai
   mede-o a `apagar-a-pedido`.

`python -m k3s_staging --root .. dados-do-cliente --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

MEDICAO = r'''
ACTOR = "medicao-KAM-394"
# Inventado, e diferente em cada corrida: procura-se nos registos sem achar o de outra.
APELIDO = "Ensaio" + "".join(chr(97 + b % 26) for b in secrets.token_bytes(8))


def ficha(cliente):
    """`[campo, estado, se esta cifrado]` de cada linha do cliente, pela ordem dos campos."""
    return sql("/*q:ficha*/ SELECT campo, estado, valor_enc IS NOT NULL FROM platform.contact_details "
               "WHERE contact_id = '%s' ORDER BY campo;" % cliente.contacto)


def na_conversa(cliente, segredo):
    """Em quantas linhas do *checkpoint* do cliente esta o texto."""
    fio = "%s:%s" % (TENANT, cliente.contacto)
    return int(um("/*q:conversa*/ SELECT (SELECT count(*) FROM lg.checkpoints WHERE thread_id = '%s' "
                  "AND position(convert_to('%s', 'UTF8') in checkpoint || metadata) > 0) + "
                  "(SELECT count(*) FROM lg.checkpoint_writes WHERE thread_id = '%s' "
                  "AND position(convert_to('%s', 'UTF8') in blob) > 0);" % (fio, segredo, fio, segredo)))


def nos_registos(segredo):
    """`{servico: vezes}`. So a contagem sai daqui, e nunca a linha."""
    vistos = {}
    for servico in ("agr", "com"):
        # Todos os Pods: com dois, o turno pode ter corrido no que nao se lia.
        vistos[servico] = 0
        for pod in pods_de(servico):
            feito = kubectl("-n", ESPACO, "logs", pod, "-c", servico, "--since=15m", tempo=60)
            if feito.returncode != 0:
                raise Falhou("inconclusivo: os registos do %s nao se leram" % servico)
            vistos[servico] += feito.stdout.count(segredo)
    return vistos


def medir_os_dados():
    for deployment in ("agr", "com", "onboarding-web"):
        valor = flag_do_pod(deployment, "KAMBA_IDENTIFICACAO_DO_CLIENTE")
        exigir("a flag no " + deployment, valor == "ligada", "esta desligada", flag=valor)
    cliente = Cliente()
    cliente.identificado = True  # aqui e o cliente que os da
    cliente.consentir("ola")
    r = escrever(cliente, "quero comprar carregador")
    # KAM-673: com o carrinho a vista, e antes de haver "Confirmar".
    exigir("pergunta o nome antes de encomendar", "Como se chama" in r["texto"] and "Total: " in r["texto"] and
           "Confirmar" not in r["opcoes"] and
           encomendas(cliente) == 0, "encomendou, ou nao perguntou", reply_id=r["id"], encomendas=encomendas(cliente))
    r = escrever(cliente, "12345")
    exigir("um nome so com numeros nao serve", "por letras" in r["texto"] and ficha(cliente) == [], "guardou, ou nao disse porque",
           reply_id=r["id"], ficha=ficha(cliente))
    r = escrever(cliente, "Teste " + APELIDO)
    exigir("guarda o nome cifrado e pergunta pelo numero", ficha(cliente) == [["nome", "dado", "t"]] and
           sorted(r["opcoes"]) == ["Outro n\u00famero", "Usar este n\u00famero"] and APELIDO not in r["texto"],
           "nao guardou, nao perguntou, ou repetiu o nome", reply_id=r["id"], ficha=ficha(cliente))
    r = tocar(cliente, r, "Usar este n\u00famero")
    exigir("o carrinho volta com o botao", ["numero", "whatsapp", "f"] in ficha(cliente) and "Confirmar" in r["opcoes"] and
           "Total: " in r["texto"] and encomendas(cliente) == 0, "nao voltou, ou encomendou sem o toque", reply_id=r["id"],
           ficha=ficha(cliente), encomendas=encomendas(cliente))
    exigir("o controlo: a conversa le-se", na_conversa(cliente, "[dados do cliente]") > 0, "a marca nao esta na conversa")
    vezes = na_conversa(cliente, APELIDO)
    exigir("o nome nao fica na conversa", vezes == 0, "o nome esta no checkpoint", linhas=vezes)
    vistos = nos_registos(APELIDO)
    exigir("o nome nao sai nos registos", not any(vistos.values()), "o nome esta nos registos", vezes=vistos)
    falta = no_com("/internal/customer-details", contact_id=cliente.contacto)["falta"]
    exigir("nao se pergunta outra vez", "nome" not in falta and "numero" not in falta, "ainda falta", falta=falta)
    escrever(cliente, "cancelar")
    r = escrever(cliente, "apaguem os meus dados")
    exigir("pergunta antes de apagar", "Apagar os dados" in r["opcoes"] and len(ficha(cliente)) == 2, "apagou, ou nao perguntou",
           reply_id=r["id"], opcoes=sorted(r["opcoes"]))
    r = tocar(cliente, r, "Apagar os dados")
    pedidos = int(um("/*q:direitos*/ SELECT count(*) FROM platform.dsar_requests WHERE contact_id = '%s';"
                     % cliente.contacto))
    exigir("regista o pedido", len(ficha(cliente)) == 2 and pedidos == 1, "apagou a meio da conversa, ou nao ha pedido",
           reply_id=r["id"], ficha=ficha(cliente), pedidos=pedidos)
    if encomendas(cliente):
        raise Falhou("a medicao criou uma encomenda, e ela fica na loja de ensaio")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("dados-do-cliente: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_dados()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
