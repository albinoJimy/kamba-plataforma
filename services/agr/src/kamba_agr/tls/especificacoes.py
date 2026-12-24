"""A especificacao de uma tool e o catalogo que as guarda.

O `kamba/tls/specs/` dos *Detalhes Tecnicos* do bloco pede «uma spec por tool:
nome, `klass`, versao, modelo Pydantic». Aqui esta a forma dela e o catalogo; as
especificacoes do Piloto estao em `catalogo.py`.

## Uma entrada tem dois estados, e e isso que fecha a validacao (1)

O bloco diz duas coisas que parecem nao caber juntas: «aqui entra o *framework*
e `get_store_info` como primeira tool real», e «nao expandas escopo: as
especificacoes das tools de cada vertical (KAM-031/035) sao tickets proprios».
Mas a validacao (1) do `docs/tecnica/02` §5.2 exige que **todas** as `tools[]`
de uma vertical existam no catalogo, e as duas verticais declaram onze nomes.

A distincao que resolve e entre **nome** e **especificacao**:

* o nome, a classe, a vertical e o botao de confirmacao sao canon desde a emenda
  **1.35** do dicionario, que os poe lá e escreve «o que entra aqui e o
  **nome**». Transcrever canon nao e desenhar;
* o modelo de argumentos e o executor que fala com o COM, o PAY ou o IDX sao do
  KAM-031 e do KAM-035.

Daí os dois estados de uma entrada:

| | `ligada` | `declarada` |
|---|---|---|
| nome, `klass`, `backend`, `versao` | sim | sim |
| `modelo` e `executor` | sim | **nao** |
| `credor` | nao — ja esta ligada | **obrigatorio** |
| visivel ao modelo (`for_context`) | sim | **nao** |
| `invoke` | corre | recusa com `TOOL_NOT_ALLOWED` |

E as consequencias, que e o que faz desta validacao uma verificacao e nao uma
passagem vazia:

1. uma entrada `declarada` **nao esta exposta ao modelo**, pelo que os
   `parametros_visiveis` dela sao vazios porque nada dela esta exposto — e nao
   porque nao se procurou. Ha teste a provar que o `for_context` nao a liga e
   que o `invoke` a recusa;
2. uma entrada sem executor **e sem `credor`** e recusada. E a disciplina que o
   KAM-027 impôs ao `registry/gates.yaml` — «um atalho sem o ticket que o fecha
   nao e atalho» — aplicada a mesma superficie;
3. no dia em que o KAM-031 registar o `search_catalog` com um `tenant_id` no
   modelo, a validacao **morde**, porque passou a `bloqueio` neste ticket.

## O `extra="forbid"` verifica-se aqui, e nao se confia no autor

O passo 3 do §6.1 pede argumentos validados «por Pydantic com
`extra="forbid"`», e o critero 2 do bloco pede que um argumento a mais devolva
`VALIDATION_ERROR`. Um modelo que o autor se esqueca de configurar aceita
argumentos a mais em silencio, e um argumento a mais produzido pelo modelo e
precisamente o vector do §4.3. Por isso o `__post_init__` **recusa** um modelo
sem `extra="forbid"`: e mais barato falhar no arranque do que descobrir pelo
lado de um carrinho com um campo que ninguem le.

Pela mesma razao recusa um modelo que exponha um dos quatro
`PARAMETROS_PROIBIDOS`. Isto nao substitui o *lint* de CI do critero 3 — que
falha o *build* e corre sobre a **fonte**, sem importar nada — mas fecha o
caminho em execucao: as duas verificacoes olham para a mesma regra por dois
lados, e a de CI apanha-a antes de alguem a correr.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

from pydantic import BaseModel

from ..registo.validar import PARAMETROS_PROIBIDOS
from .contexto import ToolContext
from .erros import Fact

#: As tres classes de tool (§6.1, dicionario §3.27). Lista **fechada**.
CLASSES: Final = ("read", "write", "money")

#: As classes que exigem confirmacao por botao (§6.1 passo 4, `08` §4.3).
CLASSES_DE_ESCRITA: Final = ("write", "money")

#: Os backends, que sao a unidade do *circuit breaker* (§6.5). Lista
#: **fechada**: os tres componentes do `docs/tecnica/00` §4 mais a nossa propria
#: base, que e o backend do `get_store_info`.
BACKENDS: Final = ("com", "pay", "idx", "plataforma")

#: A gramatica de um nome de tool. A mesma do `CHECK` da revisao `0021` e a
#: mesma de uma etiqueta de metrica — porque o nome **e** etiqueta de metrica.
NOME_DE_TOOL: Final = re.compile(r"^[a-z][a-z0-9_]{1,62}$")

#: As tools a quem o passo 4 se **dispensa**, e porque. Lista **fechada**, e a
#: unica (decisao do fundador de 2026-11-19, KAM-220, opcao C): uma `write`
#: ligada sem `campo_de_confirmacao` so se constroi se o nome estiver aqui **e**
#: a especificacao trouxer a razao por escrito. Acrescentar um nome e emendar o
#: §6.1 passo 4 do `docs/tecnica/02` e o §3.26 do dicionario, e nao uma linha de
#: codigo: e por isso que a lista vive aqui e nao na especificacao.
#:
#: * `submit_quote` — o dono fixa o valor de um orcamento. **So grava** a resposta
#:   e propoe o botao `confirm:{action_id}` da `owner_actions`; nada sai para o
#:   cliente sem esse botao, que e a confirmacao que o §21.3 pede ao envio.
#: * `create_product_draft` (KAM-119) — o dono manda uma foto ou responde a uma
#:   pergunta. **So grava** o rascunho na `platform.catalog_ingestions` e o do
#:   Registo, que nasce inactivo (`upsertProductDraft` nunca publica); o preco
#:   so entra pelo botao do eco, e publicar e o `publish_product`, com o botao
#:   `confirm:{action_id}`. O §21.3 da-lhe a classe `write` sem confirmacao.
#: * `update_brand_profile`, `generate_calendar` e `generate_caption` (KAM-121,
#:   pelos mesmos precedentes) — **so gravam** o perfil de marca e os itens do
#:   calendario em `rascunho`, no proprio tenant; nada se publica nem se envia
#:   (nao ha tool de publicacao, D13), e a aprovacao e a entrega sao do KAM-122,
#:   com o botao `confirm:{action_id}` da accao `aprovar_conteudo`.
#: * `generate_art`, `request_approval`, `reject_content` e `deliver_content`
#:   (KAM-122, pelos mesmos precedentes) — gravam a arte no STO do proprio
#:   tenant, o pedido de aprovacao, a rejeicao do dono e a marca de entregue de
#:   um item **ja aprovado pelo botao**; nada se publica nem se envia a terceiros
#:   (a entrega e a mensagem ao proprio dono, pelo `send`). A aprovacao e o
#:   `approve_content`, que corre com o botao `confirm:{action_id}`.
#: * `declarar_pagamento` (KAM-318, decisao 4 do fundador de 2026-12-07) — o
#:   cliente escreve «paguei». **So regista** a declaracao (`manual_declarar`,
#:   que nunca confirma: a imagem e o texto nao sao prova) e abre a accao do
#:   dono; quem paga e a `manual_confirmar`, com o valor que o dono escreve.
#: * `hold_slot` (KAM-436, decisao do fundador de 2026-12-23) — o cliente escolhe
#:   uma hora. **So a prende** por um prazo curto, uma por contacto, e propoe o
#:   botao `confirm:{hold_id}`; a marcacao e o `book_slot`, com esse botao.
DISPENSAS_DO_PASSO_4: Final = (
    "submit_quote",
    "create_product_draft",
    "update_brand_profile",
    "generate_calendar",
    "generate_caption",
    "generate_art",
    "request_approval",
    "reject_content",
    "deliver_content",
    "declarar_pagamento",
    "hold_slot",
)

#: A forma de um credor: um ticket do backlog mestre. O *gate* 3 (referencias
#: cruzadas) le os `KAM-NNN` deste ficheiro como le os de qualquer outro, pelo
#: que um credor inventado falha o CI sem precisar de verificacao propria.
CREDOR: Final = re.compile(r"^KAM-\d{3}$")


class EspecificacaoInvalidaError(ValueError):
    """Uma especificacao que o catalogo nao aceita.

    Levanta no arranque e nao em execucao: e um defeito de quem a escreveu, e
    uma tool mal declarada que so rebente a primeira vez que o modelo a chamar
    rebenta a meio de uma conversa de um cliente.
    """


@dataclass(frozen=True, slots=True)
class Pedido:
    """O que um executor recebe: o contexto, os argumentos ja validados e o tecto.

    O executor **nao** recebe o dicionario `args` cru: recebe o modelo Pydantic
    ja construido, pela razao que o `hook.py` do KAM-009 escreveu para o seu
    proprio contrato — «um argumento produzido pelo modelo nao tem por onde
    chegar aqui» sem passar pela validacao.

    A `ligacao` e a tomada DB-API para os backends que falam com a nossa base
    (o `plataforma`); e `None` para os outros, e um executor que a precise e nao
    a tenha levanta — o que e um defeito de registo, nao uma resposta.

    **A `chave` entrou pelo KAM-029, e sem ela o criterio 4 dele nao se podia
    cumprir.** Esse criterio diz, por extenso, que a repeticao de uma invocacao
    cujo resultado se perdeu «nao duplica o efeito (o backend e idempotente pela
    chave)» — e um backend nao pode ser idempotente por uma chave que nunca ve.
    E a chave do §6.3, a mesma de `tool_idempotency.key`. `None` numa tool
    `read`, que nao tem nenhuma.

    **O COM nao deriva nada desta chave**, e a primeira versao desta *docstring*
    dizia que sim — era falso nos dois sentidos. O `docs/tecnica/03` §6.3 define
    `intent_key = base32(HMAC-SHA256(segredo_intents, tenant_id || contact_id ||
    draft_id || draft_version))[:26]`, que nao tem esta chave dentro, e o
    Contexto do bloco KAM-029 diz por extenso que «nenhuma das duas depende da
    outra». Sao **duas barreiras independentes** da mesma intencao: esta fecha
    antes de o backend ser chamado, a do COM fecha dentro dele.

    **O que o executor faz com ela e contrato dele, e nao esta imposto por
    maquina.** O criterio 4 supoe que o backend e idempotente pela chave, e o
    que este campo garante e que ele a **recebe**; usa-la e do KAM-046 (para o
    `criar_pedido`) e do KAM-035 (para o `book_slot`). Enquanto nenhum executor
    real existir, a propriedade esta provada so contra o duplo de ensaio — esta
    escrito na secçao de verificaçao do bloco, e e o limite real do criterio 4.
    """

    ctx: ToolContext
    args: BaseModel
    timeout_ms: int
    ligacao: Any = None
    chave: str | None = None
    #: O **rascunho** do §6.3 do `docs/tecnica/03`, quando a tool o exige.
    #: Entrou pelo KAM-178, e a razao e da mesma familia da `chave` acima.
    #:
    #: Aquele documento escreve, por extenso, que «o grafo mantem no estado
    #: (checkpoint Postgres) um rascunho `{draft_id, draft_version, linhas,
    #: entrega}`; `draft_id` e gerado **uma vez**, num no anterior ao de
    #: confirmacao, e persiste no checkpoint». A `intent_key` do COM deriva-se
    #: dessas quatro partes — e o COM **recusa** uma chave do chamador —, pelo
    #: que um executor que nao receba o rascunho nao consegue chamar o
    #: `createOrder`: so tem o `cart_id`, que e derivado e nao guardado.
    #:
    #: **Nao vai nos `args`, e isso e a propriedade que importa.** O
    #: `ArgumentosDeCriarPedido` do §6.2 tem `cart_id` e mais nada, com
    #: `extra="forbid"`; por-lhe o `draft_id` punha a identidade da intencao no
    #: esquema que o modelo ve, e um modelo que a possa inventar pode criar duas
    #: encomendas de um toque. Vem por este campo, de quem constroi a invocacao
    #: — o no do grafo, que le o estado —, exactamente como a `chave`.
    #:
    #: `None` numa tool que nao o use, que sao todas menos duas.
    rascunho: Mapping[str, Any] | None = None
    #: A paginacao do §6.3 (KAM-356): `{"cursor": <opaco|None>, "limite": <int>}`.
    #: Vem de quem constroi a invocacao — o `retrieve` do grafo —, **fora dos
    #: `args`**, pela mesma razao do `rascunho`: o cursor e estado opaco do turno e
    #: o esquema que o modelo ve nao o leva. `None` fora da paginacao (o
    #: `search_catalog` responde as tres linhas de hoje).
    paginacao: Mapping[str, Any] | None = None
    #: O **prazo absoluto** da invocacao, em `time.monotonic()` (KAM-230): o
    #: inicio da espera da ToolLayer mais o `timeout_ms`. O `timeout_ms` diz
    #: quanto o executor tinha **ao inicio da ToolLayer**, e nao quando ele
    #: comeca: os passos 1 a 5 ja gastaram uma parte (achado 3 da revisao do
    #: KAM-228). `None` num `Pedido` feito a mao.
    prazo: float | None = None
    #: Quem larga a tomada durante um trabalho que nao a precisa e a retoma
    #: depois (KAM-230). Devolve o resultado e a ligacao retomada, que pode nao
    #: ser a mesma. `None` num `Pedido` feito a mao: o trabalho corre com ela.
    largar_tomada: Callable[[Callable[[], Any]], tuple[Any, Any]] | None = None

    def sem_tomada(self, trabalho: Callable[[], Any]) -> tuple[Any, Any]:
        """Corre `trabalho` sem segurar a tomada; devolve `(resultado, ligacao)`.

        **Depois disto, a ligacao e a devolvida**, e nao a `self.ligacao`: a
        outra pode estar ja noutra invocacao. Para um trabalho que espera pela
        rede sem tocar na base — o `screen` das condicoes, que espera pelo COM e
        pelo classificador ate seis segundos (achado 9 da revisao do KAM-228).
        """
        if self.largar_tomada is None:
            return trabalho(), self.ligacao
        return self.largar_tomada(trabalho)


@dataclass(frozen=True, slots=True)
class Resposta:
    """O que um executor devolve: os dados e os *facts* (ADR-007)."""

    data: dict[str, Any]
    facts: tuple[Fact, ...] = ()


class ErroDeBackend(Exception):
    """Um estado de negocio que o backend reportou, com o codigo do §6.5.

    E a unica excepcao que um executor levanta de proposito, e o `invoke`
    traduz-la no `ToolResult`. Qualquer outra excepcao e `UPSTREAM_DOWN`: um
    executor que rebente de maneira que nao previu nao e um estado de negocio.
    """

    def __init__(
        self, codigo: str, detalhe: str = "", motivo: str = "", *, respondeu: bool = False
    ) -> None:
        super().__init__(f"{codigo}: {detalhe}" if detalhe else codigo)
        self.codigo = codigo
        self.detalhe = detalhe
        self.motivo = motivo
        #: O backend respondeu, e a resposta nao serve: um `UPSTREAM_DOWN` destes nao e
        #: um servico em baixo (KAM-456). Nao muda o `ToolResult`.
        self.respondeu = respondeu


class Executor(Protocol):
    """O que liga uma especificacao a um backend."""

    def __call__(self, pedido: Pedido) -> Resposta: ...


@dataclass(frozen=True, slots=True)
class EspecificacaoDeTool:
    """Uma tool do catalogo (§6.2), ligada ou declarada."""

    nome: str
    klass: str
    backend: str
    versao: str = "1"
    #: O modelo dos argumentos, com `extra="forbid"`. `None` numa entrada
    #: `declarada`.
    modelo: type[BaseModel] | None = None
    #: Quem fala com o backend. `None` numa entrada `declarada`.
    executor: Executor | None = None
    #: O campo dos `args` cuja referencia o botao `confirm:{…}` tem de citar.
    #: Obrigatorio numa entrada `ligada` de classe `write` ou `money`.
    campo_de_confirmacao: str | None = None
    #: O ticket que liga esta entrada. Obrigatorio numa entrada `declarada`.
    credor: str | None = None
    #: A razao por escrito da dispensa do passo 4, ou `None`. So vale numa `write`
    #: ligada cujo nome esteja em `DISPENSAS_DO_PASSO_4` (KAM-220).
    confirmacao_dispensada: str | None = None
    #: O modulo cujo entitlement fecha esta tool no passo 2, ou `None` para o da
    #: vertical do turno (`ctx.vertical`). **Decisao do fundador (2026-11-18,
    #: KAM-118):** o Assistente do Dono atende qualquer dono, e cada tool fica
    #: fechada pelo entitlement do **seu** modulo — as quatro do catalogo pelo
    #: `catalogo`, e nao pelo modulo do canal por onde o dono escreve.
    modulo: str | None = None

    def __post_init__(self) -> None:
        if not NOME_DE_TOOL.match(self.nome):
            raise EspecificacaoInvalidaError(
                f"{self.nome!r} nao casa a gramatica de um nome de tool "
                f"({NOME_DE_TOOL.pattern}); e tambem etiqueta de metrica"
            )
        if self.klass not in CLASSES:
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` tem `klass` {self.klass!r}, que nao e uma das "
                f"tres de `docs/tecnica/02` §6.1: {list(CLASSES)}"
            )
        if self.modulo is not None and not NOME_DE_TOOL.match(self.modulo):
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` tem `modulo` {self.modulo!r}, que nao e um nome "
                f"de modulo ({NOME_DE_TOOL.pattern}); e a chave do entitlement do passo 2"
            )
        if self.backend not in BACKENDS:
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` tem `backend` {self.backend!r}, fora de "
                f"{list(BACKENDS)}; o backend e a unidade do disjuntor (§6.5)"
            )
        if (self.modelo is None) != (self.executor is None):
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` tem modelo sem executor ou executor sem modelo. "
                "Uma entrada esta `ligada` (os dois) ou `declarada` (nenhum): um "
                "esquema exposto ao modelo sem nada que o execute e uma tool que o "
                "modelo chama e que nao responde"
            )
        if self.ligada:
            self._validar_ligada()
        else:
            self._validar_declarada()

    @property
    def ligada(self) -> bool:
        """Se tem modelo e executor — e portanto se e visivel ao modelo."""
        return self.modelo is not None

    @property
    def exige_confirmacao(self) -> bool:
        """Se o §6.1 passo 4 se lhe aplica: a uma `write`/`money` sem dispensa."""
        return self.klass in CLASSES_DE_ESCRITA and self.confirmacao_dispensada is None

    def parametros_visiveis(self) -> frozenset[str]:
        """Os campos que o modelo ve. Vazio numa entrada `declarada`.

        **Vazio porque nada esta exposto**, e nao porque nao se procurou: uma
        entrada `declarada` nao entra no `for_context` nem passa o passo 1 do
        `invoke`, e ha teste a provar as duas coisas.
        """
        if self.modelo is None:
            return frozenset()
        return frozenset(self.modelo.model_fields)

    def esquema(self) -> dict[str, Any]:
        """O esquema JSON que vai ao modelo. Vazio numa entrada `declarada`."""
        if self.modelo is None:
            return {}
        return self.modelo.model_json_schema()

    def _validar_ligada(self) -> None:
        assert self.modelo is not None  # garantido pelo invariante acima
        if self.credor is not None:
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` esta ligada e tem `credor` {self.credor!r}. "
                "Um credor e o ticket que falta: numa entrada ligada ele e uma "
                "divida ja paga que ninguem vai riscar"
            )
        if self.modelo.model_config.get("extra") != "forbid":
            raise EspecificacaoInvalidaError(
                f"o modelo de `{self.nome}` nao tem `extra=\"forbid\"`. O passo 3 do "
                "§6.1 pede-o pelo nome, e sem ele um argumento a mais produzido pelo "
                "modelo entra em silencio — que e o vector do `docs/tecnica/08` §4.3"
            )
        expostos = sorted(self.parametros_visiveis() & set(PARAMETROS_PROIBIDOS))
        if expostos:
            raise EspecificacaoInvalidaError(
                f"o modelo de `{self.nome}` expoe {expostos} ao modelo. O modelo nunca "
                "ve nem fornece estes parametros (§6.1, ADR-015): vem do `ToolContext`"
            )
        if self.confirmacao_dispensada is not None:
            self._validar_dispensa()
        if self.exige_confirmacao:
            if self.campo_de_confirmacao is None:
                raise EspecificacaoInvalidaError(
                    f"a tool `{self.nome}` e de classe `{self.klass}` e nao diz que "
                    "argumento o botao `confirm:{…}` tem de citar. Sem isso, o passo 4 "
                    "so podia verificar que **existe** um botao — e um botao de outro "
                    "carrinho e um botao que existe"
                )
            if self.campo_de_confirmacao not in self.parametros_visiveis():
                raise EspecificacaoInvalidaError(
                    f"a tool `{self.nome}` manda o botao citar "
                    f"`{self.campo_de_confirmacao}`, que nao e argumento dela "
                    f"({sorted(self.parametros_visiveis())})"
                )
        elif self.campo_de_confirmacao is not None:
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` e `read` e declara campo de confirmacao. Uma "
                "leitura que exigisse botao punha o runtime a pedir confirmacao para "
                "responder ao horario da loja"
            )

    def _validar_dispensa(self) -> None:
        """A dispensa do passo 4 e **fechada**: nome na lista, `write`, razao, e sem campo."""
        if self.nome not in DISPENSAS_DO_PASSO_4:
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` declara dispensa do passo 4 e nao esta em "
                f"{list(DISPENSAS_DO_PASSO_4)}. A lista e fechada: acrescentar-lhe um "
                "nome e emendar o §6.1 passo 4, e nao escrever a especificacao"
            )
        if self.klass != "write":
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` e `{self.klass}` e declara dispensa do passo 4: "
                "so uma `write` a pode ter, e uma `money` nunca"
            )
        if not self.confirmacao_dispensada.strip():
            raise EspecificacaoInvalidaError(
                f"a dispensa do passo 4 da tool `{self.nome}` nao tem razao escrita"
            )
        if self.campo_de_confirmacao is not None:
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` dispensa o passo 4 e diz que campo o botao cita: "
                "e uma coisa ou a outra"
            )

    def _validar_declarada(self) -> None:
        if self.credor is None or not CREDOR.match(self.credor):
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` nao tem executor e o `credor` e "
                f"{self.credor!r}. Uma entrada sem executor tem de nomear o ticket "
                "que a liga, na forma `KAM-NNN` — um atalho sem o ticket que o fecha "
                "nao e atalho (a regra do `registry/gates.yaml`, KAM-027)"
            )
        if self.confirmacao_dispensada is not None:
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` esta declarada e dispensa o passo 4: a dispensa "
                "e de quem a liga, com o executor"
            )
        if self.campo_de_confirmacao is not None:
            raise EspecificacaoInvalidaError(
                f"a tool `{self.nome}` esta declarada e diz que campo o botao cita. "
                f"O campo e do modelo, e o modelo e do {self.credor}"
            )


class Catalogo:
    """O catalogo da ToolLayer, e a fonte da validacao (1) do §5.2.

    Satisfaz o `CatalogoDeTools` que o `registo/validar.py` do KAM-027 declarou
    — `nomes()` e `parametros_visiveis(tool)` — e e por isso que a linha
    `tools: { modo: aviso }` do `registry/gates.yaml` sai neste ticket.
    """

    def __init__(self, especificacoes: tuple[EspecificacaoDeTool, ...]) -> None:
        por_nome: dict[str, EspecificacaoDeTool] = {}
        for especificacao in especificacoes:
            if especificacao.nome in por_nome:
                raise EspecificacaoInvalidaError(
                    f"a tool `{especificacao.nome}` esta no catalogo duas vezes. A "
                    "segunda calava a primeira, e qual delas ficava dependia da ordem"
                )
            por_nome[especificacao.nome] = especificacao
        self._por_nome = por_nome

    def nomes(self) -> frozenset[str]:
        """Os nomes do catalogo — ligados **e** declarados.

        Os declarados entram porque a validacao (1) pergunta «esta tool
        existe?», e a resposta para uma tool do §6.2 que o KAM-031 ainda nao
        ligou e **sim, e falta liga-la**. Deixa-los de fora punha o arranque a
        recusar as duas verticais do Piloto por causa de dois tickets que ainda
        nao correram.
        """
        return frozenset(self._por_nome)

    def parametros_visiveis(self, tool: str) -> frozenset[str]:
        """Os parametros que o modelo ve, para uma tool do catalogo."""
        especificacao = self._por_nome.get(tool)
        if especificacao is None:
            return frozenset()
        return especificacao.parametros_visiveis()

    def __getitem__(self, nome: str) -> EspecificacaoDeTool:
        return self._por_nome[nome]

    def get(self, nome: str) -> EspecificacaoDeTool | None:
        return self._por_nome.get(nome)

    def ligadas(self) -> tuple[str, ...]:
        """Os nomes com executor, por ordem. Para o arranque e para os testes."""
        return tuple(
            sorted(nome for nome, e in self._por_nome.items() if e.ligada)
        )

    def declaradas(self) -> dict[str, str]:
        """`nome -> credor` das entradas sem executor.

        O arranque escreve-as no log: uma vertical cujas tools estao quase todas
        por ligar nao responde a nada, e isso tem de se ler num painel em vez de
        se descobrir pelo silencio.
        """
        return {
            nome: e.credor
            for nome, e in sorted(self._por_nome.items())
            if not e.ligada and e.credor is not None
        }
