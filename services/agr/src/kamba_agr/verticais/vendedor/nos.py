"""Os **vinte e quatro** nos do grafo do Vendedor (§7.3, §7.4) — e o §7.4 fixa
vinte e um, que continuam a ser vinte e um: os outros tres sao os dois do
KAM-114 e o do KAM-037, cada um com a sua `fonte` na tabela de arestas.

O codigo esta partido por etapa da venda desde o KAM-427, um ficheiro por etapa:
`pesquisa`, `escolha`, `carrinho`, `confirmacao`, `pagamento` e `pos_venda`; a
volta delas, `entrada`, `leitura`, `classificacao`, `orcamento`, `resposta`,
`envio` e `passagem`; e o comum em `apoio` e `textos`. Aqui fica a tabela que o
grafo percorre.

Cada no e uma fabrica: recebe as dependencias e devolve a funcao que o
LangGraph chama. E a forma do §7.4 (`g.add_node(name, fn(deps))`), e nao e
estilo — e o que permite construir dois grafos com portas diferentes no mesmo
processo, que e o que a bateria faz.

Todos devolvem **so o delta** do estado. Um no que devolvesse o estado inteiro
reescrevia campos que nao tocou, e com o redutor `add_messages` duplicava a
janela de mensagens a cada passagem.

**Os nomes reexportados sao so para os ensaios** que ja os liam daqui. O codigo do
servico importa do ficheiro da etapa. E trocar um nome **neste** modulo
(`mock.patch.object(nos, ...)`) nao chega a etapa que o usa: troca-se no ficheiro
dela.
"""

from __future__ import annotations

from typing import Final

from .apoio import (
    Dependencias,
    LIMIAR_IDX,
    MOTIVOS_DE_HANDOFF,
    MOTIVO_CITACAO,
    MOTIVO_DA_PAUSA_POR_ABUSO,
    MOTIVO_INJECCAO,
    MOTIVO_ORCAMENTO_ACEITE,
    MOTIVO_PEDIDO,
    MOTIVO_PERIGO,
    MOTIVO_SENSIVEL,
    MOTIVO_UPSTREAM,
    ORIGEM_SEM_DESTINO,
    SEQ_DO_ENVIO,
    TOOLS_DO_VENDEDOR,
    TTL_DO_CARRINHO_S,
    _admite_sempre,
    _avisos_com,
    _fora_do_ciclo,
    _invocar,
    _resposta_estatica,
    _sem_loja,
    _texto_do_cliente,
    chave_do_turno,
    contexto_de_tool,
    numero_do_pedido,
)
from .carrinho import cart_build
from .classificacao import classify
from .confirmacao import confirm_gate, create_order
from .encomendas import payment_resume
from .entrada import _recorte_da_janela, guard_in, ingest, stt, veredicto_de_entrada
from .envio import (
    _apresentacao,
    _fora_de_ambito_do_turno,
    ask_repeat,
    botoes_seguros_da_guarda,
    guard_out,
    safe_reply,
    send,
    texto_seguro_da_guarda,
    unknown_reply,
    validate,
    violacao_de_saida,
)
from .leitura import (
    _INTENCAO_COMPILADA,
    _texto_do_turno,
    aceitou_o_colega,
    e_saudacao,
    intencao_por_regras,
    nomeia_artigo,
    pediu_cancelamento,
)
from .orcamento import PREFIXO_DO_ACEITO_ORCAMENTO, _id_da_oferta, pediu_para_aceitar, quote_request
from .passagem import (
    _handoff_id,
    _nota,
    draft_prepare,
    draft_wait,
    handoff_close,
    handoff_prepare,
    handoff_wait,
)
from .pesquisa import _query_de, retrieve, tools_info, tools_read
from .pos_venda import order_status
from .resposta import _blocos_dos_dados, _jornada, _mostrar_de, compose
from .textos import (
    BOTAO_CANCELAR,
    BOTAO_CONFIRMAR,
    BOTAO_HUMANO,
    FRASE_COM_O_CARRINHO,
    FRASE_DO_AVISO,
    FRASE_DO_ESTADO,
    MSG_ABUSO,
    MSG_ALTERNATIVAS,
    MSG_CANCELADO,
    MSG_CARTAO,
    MSG_COOLDOWN,
    MSG_DEGRADADO,
    MSG_DIGA_O_QUE_PROCURA,
    MSG_FORA_DE_AMBITO,
    MSG_HUMANO_A_CAMINHO,
    MSG_NAO_ENTENDI,
    MSG_ORCAMENTO_OFERTA,
    MSG_PAUSADA,
    MSG_PEDIDO_REGISTADO,
    MSG_SAIDA_BLOQUEADA,
    TEXTOS_DA_ENCOMENDA,
    TEXTOS_DA_JORNADA,
    TEXTOS_DO_REGISTO,
)

#: Os vinte e cinco nos pelo nome. E a tabela que o `build_graph` percorre,
#: e e ela que faz «um no na tabela de arestas sem funcao» ser impossivel: o
#: `build_graph` levanta se as duas listas nao baterem.
NOS_DO_GRAFO: Final = {
    "ingest": ingest,
    "stt": stt,
    "guard_in": guard_in,
    "classify": classify,
    "retrieve": retrieve,
    "tools_read": tools_read,
    "cart_build": cart_build,
    "confirm_gate": confirm_gate,
    "create_order": create_order,
    "quote_request": quote_request,
    "order_status": order_status,
    "tools_info": tools_info,
    "compose": compose,
    "validate": validate,
    "guard_out": guard_out,
    "unknown_reply": unknown_reply,
    "ask_repeat": ask_repeat,
    "safe_reply": safe_reply,
    "send": send,
    "handoff_prepare": handoff_prepare,
    "handoff_wait": handoff_wait,
    "handoff_close": handoff_close,
    # KAM-114.
    "draft_prepare": draft_prepare,
    "draft_wait": draft_wait,
    # KAM-409.
    "payment_resume": payment_resume,
}
