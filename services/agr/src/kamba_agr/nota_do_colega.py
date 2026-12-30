"""O que a nota da passagem diz a quem atende na loja, em palavras de todos os dias (KAM-509).

Sai na nota privada do Chatwoot, que so a loja ve. O `motivo` em codigo continua a ir a parte, para a
tabela `handoffs` e as metricas: aqui so ficam as frases. **Nunca o texto do cliente** (§6.4).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

#: *Proposta*, todas. As chaves sao os `MOTIVOS_DE_HANDOFF` do Vendedor e as duas passagens dos eventos.
FRASE_DO_MOTIVO: Final[Mapping[str, str]] = {
    "pedido_humano": "O cliente pediu para falar com uma pessoa.",
    "reclamacao_grave": "O cliente fez uma reclamação.",
    # Apesar do nome, o motivo cobre tudo o que a `politica` nao deixa responder: saude, alcool, apostas, credito.
    "saude": "O cliente falou de um assunto a que o assistente não pode responder.",
    "perigo": "ATENÇÃO: o cliente, ou alguém ao pé dele, pode estar em perigo. Leia a conversa já. Se for preciso, ligue para o 111.",
    "citacao": "O assistente não conseguiu dar uma resposta segura ao cliente.",
    "upstream": "O assistente não conseguiu continuar, por uma falha no sistema.",
    "injeccao_repetida": "O cliente insistiu em mensagens que o assistente não aceita.",
    "orcamento_aceite": "O cliente deu o sim a um orçamento. Falta a loja fechar a venda.",
    "artigo_em_falta": "Falta um artigo neste pedido. Combine com o cliente o que fazer.",
    "entrega_falhada": "A entrega deste pedido falhou. Combine com o cliente como fazer.",
}
#: Um motivo novo sem frase nao deixa a nota em codigo.
FRASE_SEM_MOTIVO: Final = "O assistente passou a conversa à loja."


def frase_do_motivo(motivo: str) -> str:
    return FRASE_DO_MOTIVO.get(motivo, FRASE_SEM_MOTIVO)


def nota_do_pedido(motivo: str, numero_publico: str) -> str:
    """A nota de uma passagem que um evento de um pedido abriu."""
    return f"{frase_do_motivo(motivo)}\nPedido {numero_publico}."
