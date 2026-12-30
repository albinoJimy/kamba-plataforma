"""As opcoes da ultima pergunta que **chegou** ao cliente, lidas da `agent_replies` (KAM-458).

A linha da resposta ja guarda os botoes e a lista que sairam, escrita na transaccao do envio.
Le-se dela, e nao de um campo do *checkpoint*, por estas razoes:

* uma mensagem que nasce **fora** de um turno (um evento, um *job*) escreve a mesma linha, e
  nao tem *checkpoint* para onde escrever;
* so conta uma resposta com `entregue_at`: uma lista que nao saiu nao foi vista, e uma resposta
  escrita nao se pode ligar a ela. Se a ultima esta por entregar, nao ha nenhuma: a de antes
  tambem ja nao e «essa»;
* as instrucoes de pagamento (KAM-402) saltam-se: o «Já paguei» delas nao fecha uma lista;
* a resposta a uma imagem (KAM-384) salta-se: quem manda uma foto a meio de uma lista e depois
  escreve «o segundo» responde a lista, e nao aos dois botoes da imagem;
* um ecra so de saidas (KAM-599) salta-se, pela mesma razao: nao perguntava nada (`saidas_do_ecra.so_de_saida`);
* o turno que se repete nao le a resposta que ele proprio deu (a chave leva o `turn_id`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from kamba_core import tenant_guard

from .escolhas import Aberta, aberta_de
from .saida import BOTAO_PROCURAR, OPCAO_VER_O_MENU, PREFIXO_DE_ABRIR, PREFIXO_DE_PAGUEI, PREFIXO_DO_ANEXO
from .saidas_do_ecra import COLEGA, O_PEDIDO

#: As opcoes de uma linha: com um texto comprido, os botoes gravam-se como lista (`saida.accao_que_cabe`).
_ECRA: Final = "coalesce(lista, botoes)"
#: Vai pelo indice `agent_replies_conversa_idx (tenant_id, conversation_id, criado_at)`.
SQL_OPCOES_ABERTAS: Final = (
    "SELECT botoes, lista, entregue_at IS NOT NULL FROM platform.agent_replies "
    "WHERE tenant_id = %s AND conversation_id = %s "
    "AND criado_at > now() - make_interval(secs => %s) "
    "AND template_nome IS NULL "
    "AND (jsonb_array_length(botoes) > 0 OR lista IS NOT NULL) "
    f"AND NOT botoes @> '[{{\"id\": \"{BOTAO_PROCURAR}\"}}]'::jsonb "
    f"AND NOT starts_with(coalesce(botoes->0->>'id', ''), '{PREFIXO_DE_PAGUEI}') "
    f"AND NOT starts_with(coalesce(botoes->0->>'id', ''), '{PREFIXO_DO_ANEXO}') "
    f"AND NOT (jsonb_array_length({_ECRA}) = 2 AND coalesce({_ECRA}->1->>'id', '') = '{COLEGA}' "
    f"AND (starts_with(coalesce({_ECRA}->0->>'id', ''), '{PREFIXO_DE_ABRIR}') "
    f"OR {_ECRA}->0->>'id' IN ('{O_PEDIDO}', '{OPCAO_VER_O_MENU}'))) "
    "AND NOT starts_with(chave, %s) "
    "ORDER BY criado_at DESC LIMIT 1"
)


#: KAM-399. A ultima resposta que saiu nesta conversa, **com ou sem opcoes**, e se ninguem da loja
#: escreveu depois dela. O «sim» escrito so confirma um cancelamento em resposta a essa.
SQL_ULTIMA_RESPOSTA: Final = (
    "SELECT r.botoes, r.entregue_at IS NOT NULL "
    "AND coalesce(c.last_human_activity_at < r.criado_at, true) "
    "FROM platform.agent_replies r JOIN platform.conversations c "
    "ON c.tenant_id = r.tenant_id AND c.id = r.conversation_id "
    "WHERE r.tenant_id = %s AND r.conversation_id = %s "
    "AND r.criado_at > now() - make_interval(secs => %s) "
    "AND NOT starts_with(r.chave, %s) "
    "ORDER BY r.criado_at DESC LIMIT 1"
)


def _ler(abrir_ligacao: Callable[[], Any], sql: str, estado: Mapping[str, Any], prazo_s: float) -> Any:
    ligacao = abrir_ligacao()
    try:
        with tenant_guard.tx(ligacao, estado["tenant_id"]) as cursor:
            cursor.execute(
                sql,
                (estado["tenant_id"], estado["conversation_id"], prazo_s, f"{estado['turn_id']}:"),
            )
            return cursor.fetchone()
    finally:
        ligacao.close()


def leitor_da_ultima_resposta(
    abrir_ligacao: Callable[[], Any], *, prazo_s: float
) -> Callable[[Mapping[str, Any]], tuple[str, ...]]:
    """A porta `ultima_resposta`: os ids dos botoes da ultima resposta, ou nenhum se ja nao e «essa».

    Uma falha sobe: quem chama volta a perguntar.
    """

    def ler(estado: Mapping[str, Any]) -> tuple[str, ...]:
        linha = _ler(abrir_ligacao, SQL_ULTIMA_RESPOSTA, estado, prazo_s)
        return () if linha is None or not linha[1] else tuple(str(b["id"]) for b in linha[0] or ())

    return ler


def leitor_de_opcoes(
    abrir_ligacao: Callable[[], Any],
    *,
    prazo_s: float,
    aviso: Callable[[], None] | None = None,
) -> Callable[[Mapping[str, Any]], Aberta | None]:
    """A porta `opcoes_abertas` das `Dependencias`. Sincrona: quem chama tira-a do ciclo.

    `prazo_s` e o do carrinho: uma lista mais velha ja nao e «essa». Uma falha avisa e sobe.
    """

    def ler(estado: Mapping[str, Any]) -> Aberta | None:
        try:
            linha = _ler(abrir_ligacao, SQL_OPCOES_ABERTAS, estado, prazo_s)
        except Exception:
            if aviso is not None:
                aviso()
            raise
        return None if linha is None or not linha[2] else aberta_de(linha[0] or (), linha[1])

    return ler


__all__ = [
    "SQL_OPCOES_ABERTAS",
    "SQL_ULTIMA_RESPOSTA",
    "leitor_da_ultima_resposta",
    "leitor_de_opcoes",
]
