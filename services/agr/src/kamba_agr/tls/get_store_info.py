"""A `get_store_info`: a primeira tool real da ToolLayer (`docs/tecnica/02` §6.2).

É a tool que o bloco do KAM-028 nomeia («aqui entra o *framework* e
`get_store_info` como primeira tool real»), e e das onze do catalogo a unica que
nao precisa do COM, do PAY nem do IDX: o que ela devolve esta na
`platform.tenants` desde a revisao `0001`.

**Isso e deliberado e vale mais do que um *fake*.** Os *Detalhes Tecnicos* do
bloco autorizam «*fakes* para os backends ainda inexistentes», e um *fake* teria
provado o pipeline contra um duplo. Esta tool corre contra a base a serio, com a
RLS a serio e o `SET LOCAL app.tenant_id` a serio — que e o passo 6 do §6.1 e a
razao pela qual o critero 8 (X-02) se consegue medir neste ticket em vez de
ficar a espera do KAM-031.

## O que devolve, e o que o §6.2 pede e nao existe

O §6.2 escreve «Horario, morada, Plus Code». A `platform.tenants` tem
`fuso_horario`, `zona` e `plus_code`, e **nao tem coluna de morada** — e
`morada` e um dos sete nomes que o *lint* de PII do `docs/tecnica/08` §7.3
proibe. A divergencia esta registada no dicionario §3.27.

**A morada, o horario e o contacto publicos vivem no ponto de levantamento** (KAM-397,
`platform.pickup_points`, dicionario §3.97), e nao em `tenants`: uma loja pode ter mais do que
um. O `executar_com_pontos` le-os a seguir e devolve-os em linhas, cada uma um *fact*
`store_line`. So o liga a `KAMBA_PONTOS_DE_LEVANTAMENTO`; sem ela corre o `executar`, que
devolve as tres colunas de `tenants`. O `fuso_horario` nao e «o horario da loja»: e o fuso.

## O `executar` nao devolve *facts*, e isso nao e esquecimento

O ADR-007 manda que **numeros** venham de tools com `fact_id`, e o §6.2 da
*facts* ao `get_price_stock` (`price`, `stock`), ao `propose_cart` (`total`) e ao
`get_availability` (`datetime`). O que esta tool devolve e texto de
configuracao: um `plus_code` nao e um numero que o modelo possa citar errado por
um algarismo, e os quatro `kind` do §6.2 nao tem onde o por. Uma lista de
*facts* vazia aqui e a resposta certa; a lista enche-se com as tools que
devolvem numeros, que sao do KAM-031 e do KAM-035.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict

from kamba_core import tenant_guard

from .erros import NOT_FOUND
from .especificacoes import ErroDeBackend, Pedido, Resposta
from .levantamento import factos_das_linhas, linhas_do_ponto

#: A consulta. **Um `%s` so**, e e o `id` — o `tenant_id` do contexto nao entra
#: no predicado alem disto porque a chave de `tenants` **e** o `id` (dicionario
#: §3.2, emenda 1.2) e a politica `tenant_iso` dela e sobre `id` (revisao
#: `0002`). Logo a RLS ja filtra a linha, e o `WHERE id = %s` e defesa em
#: profundidade: sem contexto, zero linhas; com o contexto de outro tenant,
#: zero linhas.
#:
#: O `deleted_at IS NULL` esta aqui e nao na RLS: um tenant apagado continua a
#: ser o tenant do contexto, e o que se recusa e **responder por ele**.
#: O nome do tecto de tempo do lado do servidor. E o `statement_timeout` do
#: PostgreSQL, e esta numa constante porque um teste confronta o SQL que sai com
#: o tecto que a camada calculou.
VARIAVEL_DE_TECTO = "statement_timeout"

#: O SQLSTATE com que o PostgreSQL cancela uma consulta que passou do
#: `statement_timeout`: `57014`, `query_canceled`.
SQLSTATE_CANCELADA = "57014"


def _e_cancelamento(erro: Exception) -> bool:
    """Se a excepcao e um `query_canceled` do servidor.

    Le o SQLSTATE do corpo do erro do `pg8000`, que e um `dict` com a chave
    `C` — a mesma leitura que o `sqlstate()` de `db/tests/base.py` faz. Nao se
    olha para o **texto** da mensagem: e localizavel, e um teste que dependesse
    dele passava a depender da locale do servidor.
    """
    for argumento in getattr(erro, "args", ()):
        if isinstance(argumento, dict) and argumento.get("C") == SQLSTATE_CANCELADA:
            return True
    return False


SQL_INFORMACAO_DA_LOJA = """
SELECT nome, zona, plus_code, fuso_horario
  FROM platform.tenants
 WHERE id = %s
   AND deleted_at IS NULL
"""


#: Os pontos activos da loja, pela ordem que o COM mostra (KAM-397).
SQL_PONTOS_DA_LOJA = """
SELECT nome, endereco, contacto_publico, horario, dias_marcados
  FROM platform.pickup_points
 WHERE tenant_id = %s
   AND activo
 ORDER BY lower(nome), id
"""


# **Sem *docstring*, e isso e uma descoberta e nao arrumacao.** A *docstring* de
# um modelo Pydantic entra no `model_json_schema()` como `description`, e o
# esquema e **o que vai ao modelo de linguagem**. A primeira versao desta classe
# explicava aqui porque e que o `extra="forbid"` importa, e a frase mencionava
# `tenant_id` por extenso: o nome que o §6.1 diz que «o modelo nunca ve» ia no
# prompt, dentro da descricao da tool. Nao e um parametro — o critero 3 fala de
# parametros — mas ensinava ao modelo um nome que ele nao tem de conhecer, e e o
# teste `test_o_esquema_que_vai_ao_modelo_nao_tem_o_contexto` que o apanhou.
#
# A regra que fica: **o que se escreve numa classe de argumentos de tool, ou num
# `Field(description=…)`, e texto para o modelo.** A explicacao para quem le o
# codigo vive em comentario, que o esquema nao leva.
#
# E um modelo e nao um `None` porque o `extra="forbid"` e o que importa: sem ele,
# uma chamada com um argumento inventado era aceite e o argumento ignorado em
# silencio — pior do que ser recusada, porque o prompt que a produziu continuava
# a parecer valido.
class ArgumentosDeGetStoreInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")


def executar(pedido: Pedido) -> Resposta:
    """Le a informacao da loja do contexto, sob RLS.

    O `tenant_guard.tx` escreve o `app.tenant_id` e abre a transaccao; o
    `statement_timeout` e o tecto da classe `read` (2 s, §6.5) e e **do lado do
    servidor** — um tecto que so existisse no cliente deixava a consulta a
    correr na base depois de o turno desistir dela.
    """
    linhas = _ler(pedido, SQL_INFORMACAO_DA_LOJA)
    if not linhas:
        # Sem linha nao e «base vazia»: e o tenant do contexto a nao existir, a
        # estar apagado, ou o contexto a ser de outro. As tres dao a mesma
        # resposta ao grafo, e dizer qual delas foi era um oraculo sobre a
        # existencia de um tenant a quem perguntasse com o contexto errado.
        raise ErroDeBackend(NOT_FOUND, "a loja deste contexto nao existe ou esta apagada")
    nome, zona, plus_code, fuso_horario = linhas[0]
    return Resposta(
        data={
            "nome": nome,
            "zona": zona,
            "plus_code": plus_code,
            "fuso_horario": fuso_horario,
        }
    )


#: Ate quantos pontos se diz o horario da semana. Acima, so o de hoje.
PONTOS_COM_A_SEMANA = 4
#: E ate quantos caracteres, com os dias marcados (KAM-474): deixa espaco ao resto da mensagem.
CARACTERES_COM_A_SEMANA = 3_000


def executar_com_pontos(pedido: Pedido) -> Resposta:
    """A informacao da loja e onde ela se encontra: os pontos de levantamento activos (KAM-397).

    Com um so ponto, o nome dele nao se diz: e a loja.
    """
    loja = executar(pedido)
    pontos = [
        dict(zip(("nome", "endereco", "contactoPublico", "horario", "diasMarcados"), linha, strict=True))
        for linha in _ler(pedido, SQL_PONTOS_DA_LOJA)
    ]
    rotulo = "Ponto de levantamento" if len(pontos) > 1 else None
    agora = datetime.now(timezone.utc)

    def ditas(so_hoje: bool) -> list[str]:
        return [
            linha
            for ponto in pontos
            for linha in linhas_do_ponto(ponto, agora, rotulo=rotulo, com_contacto=True, so_hoje=so_hoje, se_esta_aberto=True)
        ]

    # A semana inteira de dez pontos passava dos 4 096 caracteres da Meta, e nada saia.
    linhas = ditas(len(pontos) > PONTOS_COM_A_SEMANA)
    if sum(map(len, linhas)) > CARACTERES_COM_A_SEMANA:
        linhas = ditas(so_hoje=True)
    ids = iter(range(1, len(linhas) + 1))
    lido_em = agora.isoformat().replace("+00:00", "Z")
    facts = factos_das_linhas(linhas, lambda: f"loja{next(ids)}", lido_em)
    return Resposta(data=loja.data, facts=facts)


def _ler(pedido: Pedido, sql: str) -> list[Any]:
    """As linhas de uma consulta com um `%s`, o tenant do contexto, sob a RLS e o tecto da tool."""
    if pedido.ligacao is None:
        raise RuntimeError(
            "a `get_store_info` le a `platform.tenants` e precisa de ligacao. "
            "Uma especificacao de backend `plataforma` sem tomada e defeito de "
            "registo, nao resposta de negocio"
        )
    try:
        with tenant_guard.tx(pedido.ligacao, pedido.ctx.tenant_id) as cursor:
            cursor.execute(f"SET LOCAL {VARIAVEL_DE_TECTO} = {int(pedido.timeout_ms)}")
            cursor.execute(sql, (pedido.ctx.tenant_id,))
            return list(cursor.fetchall())
    except Exception as erro:
        # **O tecto do servidor tem de voltar como `UPSTREAM_TIMEOUT`**, e sem
        # esta traducao voltava como `UPSTREAM_DOWN`: o `camada.py` so reconhece
        # `TimeoutError`, e o `pg8000` levanta `DatabaseError` com o SQLSTATE
        # `57014` (`query_canceled`). A diferenca nao e cosmetica — o §6.5 da aos
        # dois o mesmo tratamento no grafo, mas um painel que confunda «a base
        # esta em baixo» com «a consulta passou do tecto» manda olhar para o
        # sitio errado.
        if _e_cancelamento(erro):
            raise TimeoutError(
                f"a consulta passou do tecto de {pedido.timeout_ms} ms"
            ) from erro
        raise
