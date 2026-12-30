"""As quatro tools do modulo `catalogo` ligadas na ToolLayer (KAM-119, `docs/tecnica/02` §21.3).

O dominio e o pipeline do KAM-049 (`kamba_core.catalogo`), montado em
`catalogo/montagem.py`; o que este modulo acrescenta e o que a ToolLayer pede a
uma tool **ligada**: o modelo dos argumentos, com `extra="forbid"`, e o executor.
Cada uma passa pelos oito passos do §6.1 — o entitlement `catalogo` no passo 2,
os argumentos no 3, a `tool_audit` no 7.

| Tool | Classe | O que faz |
|---|---|---|
| `create_product_draft` | `write`, passo 4 dispensado | uma foto nova (`receber`), uma resposta do dono (`responder`), «e o mesmo produto?» (`mesmo_produto`), o nome novo de um publicado (`mudar_nome_publicado`, KAM-303) |
| `ask_missing_fields` | `read` | as perguntas em aberto de uma ingestao, sem as contar |
| `publish_product` | `write`, botao `confirm:{action_id}` | a etapa 9 do KAM-049 (`confirmar`), com o screening da publicacao e o `assertPublishable` do COM |
| `get_catalog_status` | `read` | as contagens, como *facts* `count`, os rascunhos a espera do dono e os publicados (KAM-303) |

## O que o modelo nunca escreve

**O preco e o stock.** O `create_product_draft` nao aceita `preco` nem `stock`
nas `respostas` (o modelo recusa-os no passo 3): entram so por
`preco_confirmado` e `stock_confirmado`, que **so o no do grafo** preenche, e so
a partir dos botoes `preco:{ingestao}:{centimos}` e `stock:{ingestao}:{n}` do
eco (`catalogo/regras.py`), com a pergunta deles ainda em aberto. Nenhum no deste
grafo pede argumentos a um modelo — o grafo do dono e deterministico —, mas a
barreira esta no esquema e nao na disciplina de quem chama.

**A declaracao «sintetica»** do KAM-049 tambem nao: e da composicao do processo
(`PortasDoCatalogo.sintetica`).

## O botao de publicar e o da `owner_actions`

Decisao do fundador (opcao A, como no KAM-123): o `publish_product` cita o
`action_id` de uma accao `aprovar_conteudo` da `owner_actions` do KAM-118, cujo
`ref` e `{ingestao}:{versao_texto}`. O `create_product_draft` propoe-na quando a
ingestao chega a `rascunho`; a versao do resumo vai no `ref`, pelo que uma
correccao depois do resumo pede botao novo (a `UNIQUE (tenant_id, tipo, ref)`
devolveria a accao antiga a um `ref` repetido — achado 7 do KAM-118). O passo 4
confere que o botao cita o `action_id` dos argumentos; o executor confere que a
accao esta `confirmada`, e deste contacto, e e do tipo certo.

## Os codigos

| Recusa | Codigo |
|---|---|
| ingestao ou accao inexistente neste tenant | `NOT_FOUND` |
| confirmacao fora de estado, de outra versao, com campos em falta | `VALIDATION_ERROR` (`confirmacao_recusada`) |
| o screening da publicacao nao permitiu | `VALIDATION_ERROR` (`categoria_bloqueada`, ou `revisao_pendente` quando espera por humano) |
| um botao de eco cuja pergunta ja nao esta em aberto | `VALIDATION_ERROR` (`botao_antigo`) |
| o screening nao respondeu | `UPSTREAM_DOWN` (`screening_indisponivel`) |
| a foto nao tem por onde entrar (porta por ligar) | `UPSTREAM_DOWN` (`foto_indisponivel`) |
| limitacao de T&S em vigor | `VALIDATION_ERROR` (`loja_limitada`) |
| accao de outro contacto | `TENANT_MISMATCH` |

O `detalhe` e o codigo do dominio, e nunca um valor nem o texto do dono.

## O nome de um publicado (KAM-303)

Escolha da coordenacao de 2026-12-05 (via b do bloco), reversivel. O dono
escreve «nome: ...» e a vertical manda-o como `respostas={"nome": ...}`, **o
mesmo modelo de argumentos** de sempre. Numa ingestao `publicada`, que e final,
o executor nao chama o `responder` (que a devolvia sem escrever): chama o
`mudar_nome_publicado` do KAM-049, que muda o nome **no Registo**, pelo
screening e pelo *trigger* do KAM-202, e so numa oferta que o Registo tem
`publicado`. A resposta diz o desfecho em `nome_mudado`. Para a vertical encontrar um publicado pela referencia `PRD-…`, o
`get_catalog_status` devolve tambem os publicados (`publicadas`).

## A tomada e o prazo (KAM-244)

O `create_product_draft` de uma foto tem 25 s (`TECTOS_POR_TOOL`), e corre o
pipeline do KAM-049 inteiro. **A visao e o screening correm sem a tomada da
ToolLayer** (`Pedido.sem_tomada`, como o `submit_quote` do KAM-230): o executor
da ao pipeline uma `TomadaDaInvocacao`, que o repositorio, a fonte e as
escritas do fim leem **na ligacao de agora** — a retomada, e nao a largada,
que ja pode estar noutra invocacao. **E o `Pedido.prazo` desce ao pipeline**:
cada etapa lenta recebe o que sobra dele menos o que as seguintes precisam
(`RESERVA_*` do `pipeline.py`), e o pior caso acaba antes dos 25 s.

Um screening que nao decide — sem tempo, ou com o COM ou o classificador em baixo — deixa a ingestao
`bloqueada_categoria` com uma das `REGRAS_RETOMAVEIS`. Nao e uma decisao: a
vista diz `retomavel`, o grafo oferece «Tentar outra vez», e o toque chega aqui
como uma ingestao sem respostas, que o executor passa ao `retomar` do KAM-049.
O `publish_product` larga a tomada, mas sem o prazo (ver a nota no executor).
"""

from __future__ import annotations

import datetime
import re
import uuid
from collections.abc import Callable, Mapping
from typing import Any, Final

from kamba_core import tenant_guard
from kamba_core.catalogo import estados
from kamba_core.catalogo.extraccao import DONO_TEXTO, DONO_VOZ
from kamba_core.catalogo.pipeline import (
    MOTIVO_CATEGORIA,
    NOME_FORA_DO_CATALOGO,
    NOME_PUBLICADO,
    NOME_RECUSADO,
    REGRAS_RETOMAVEIS,
    FOTO_POR_LER,
    foto_vai_ao_cliente,
    SUGESTAO,
    ConfirmacaoDoDono,
    ConfirmacaoRecusada,
    IngestaoInexistente,
    MudancaDeNome,
    PublicacaoRecusada,
    Resultado,
    ServicoDeIngestao,
    resumo,
    versao_do_texto,
)
from kamba_core.catalogo.repositorio import ConflitoDeEstado, Ingestao, LojaLimitada
from kamba_core.catalogo.screening import REGRA_REVISAO_PENDENTE, REGRAS_DO_CLASSIFICADOR, SEM_LEITURA
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..catalogo import regras
from ..catalogo.fonte import ler_asset
from ..catalogo.montagem import FotoPorLigarError, PortasDoCatalogo, TomadaDaInvocacao
from ..catalogo.nome_na_saida import nome_nao_sai
from ..dono import accoes
from .erros import NOT_FOUND, TENANT_MISMATCH, UPSTREAM_DOWN, UPSTREAM_TIMEOUT, VALIDATION_ERROR, Fact
from .especificacoes import ErroDeBackend, Executor, Pedido, Resposta

#: O tipo da accao sensivel que publica um produto (`owner_actions.tipo`, §21.2).
TIPO_DA_ACCAO: Final = "aprovar_conteudo"

#: Os campos que uma resposta do dono pode ter. **Sem `preco`**: ver o cabecalho.
_CAMPO: Final = r"^(?!preco$|stock$)[a-z_]{2,20}$"

#: As regras que querem dizer «a espera de um humano do T&S» e nao «categoria
#: proibida»: o classificador parcial, ou que subiu a decisao, e a `condicional`
#: anterior do mesmo texto (achado 8 da revisao adversarial). O dono le outra frase.
#: O classificador em baixo nao espera por ninguem: retoma-se (KAM-500).
REGRAS_DE_REVISAO: Final = (*(r for r in REGRAS_DO_CLASSIFICADOR if r != SEM_LEITURA), REGRA_REVISAO_PENDENTE)

#: Quantas accoes de publicar se tentam para a mesma versao do resumo, quando a
#: anterior expirou ou e de outro contacto. *Proposta*: um dono que deixa
#: expirar cinquenta botoes seguidos tem outra conversa a ter.
TENTATIVAS_DO_BOTAO: Final = 50

_UUID: Final = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

#: Quantos rascunhos a espera do dono o `get_catalog_status` devolve. *Proposta*:
#: cobre o lote de dez fotos do criterio 4 com folga, e e com esta lista que o
#: grafo resolve uma referencia `PRD-…` (a mensagem ao dono mostra so cinco).
LIMITE_DE_PENDENTES: Final = 20

#: Quantos publicados o `get_catalog_status` devolve, os mais recentes primeiro
#: (KAM-303). *Proposta*: e por esta lista que o grafo resolve a referencia
#: `PRD-…` de um publicado, para lhe mudar o nome; um publicado mais antigo do
#: que estes nao se encontra pelo chat.
LIMITE_DE_PUBLICADAS: Final = 200

#: O desfecho de um nome novo **recusado** pelo screening a espera de um humano
#: (o classificador em baixo, ou a `condicional` anterior do mesmo texto): o dono
#: le que o nome fica para revisao, e nao que o nome nao serve.
NOME_EM_REVISAO: Final = "em_revisao"

#: Os estados de cada contagem do criterio 9.
RASCUNHOS: Final = (estados.A_PERGUNTAR, estados.RASCUNHO)
PUBLICADOS: Final = (estados.PUBLICADA,)
BLOQUEADOS: Final = (estados.BLOQUEADA_CATEGORIA, estados.BLOQUEADA_GATE)

SQL_CONTAGENS: Final = (
    "SELECT estado, count(*) FROM platform.catalog_ingestions "
    "WHERE tenant_id = %s::uuid GROUP BY estado"
)

#: Uma ingestao parada num nome que entretanto se pode publicar: uma pessoa da KAMBA
#: aprovou-o (KAM-503). Pergunta-se a base, que e quem publica.
_COM_O_NOME_APROVADO: Final = (
    "i.estado = 'bloqueada_categoria' AND EXISTS (SELECT 1 FROM platform.offer_terms o "
    "WHERE o.tenant_id = i.tenant_id AND o.sku = i.sku AND o.deleted_at IS NULL "
    "AND o.estado IN ('rascunho', 'pausado') AND o.nome = i.extraido -> 'nome' ->> 'valor' "
    "AND platform.oferta_publicavel(o.tenant_id, o.sku, o.nome) IS NULL)"
)

#: Os rascunhos a espera do dono, os mais recentes primeiro. **E as bloqueadas
#: que o screening nao decidiu** (KAM-244, `REGRAS_RETOMAVEIS`): esperam pelo
#: toque «tentar outra vez», e a referencia `PRD-…` delas leva-o ao dono depois
#: de a camada cortar a foto. As bloqueadas por decisao so entram quando uma pessoa
#: aprova o nome (KAM-503).
SQL_PENDENTES: Final = (
    "SELECT i.id::text, i.estado FROM platform.catalog_ingestions i "
    "WHERE i.tenant_id = %s::uuid AND (i.estado IN ('a_perguntar', 'rascunho') "
    "OR (i.estado = 'bloqueada_categoria' AND i.categoria_restrita = ANY(%s::text[])) "
    f"OR ({_COM_O_NOME_APROVADO})) "
    "ORDER BY i.atualizado_at DESC, i.id LIMIT %s"
)

SQL_NOME_APROVADO: Final = (
    "SELECT 1 FROM platform.catalog_ingestions i "
    f"WHERE i.tenant_id = %s::uuid AND i.id = %s::uuid AND {_COM_O_NOME_APROVADO}"
)

#: Os publicados do tenant, os mais recentes primeiro (KAM-303).
SQL_PUBLICADAS: Final = (
    "SELECT id::text FROM platform.catalog_ingestions "
    "WHERE tenant_id = %s::uuid AND estado = 'publicada' "
    "ORDER BY atualizado_at DESC, id LIMIT %s"
)

#: A accao do botao de publicar, lida no tenant da invocacao.
SQL_ACCAO: Final = (
    "SELECT tipo, ref, estado, contact_id::text, confirmada_at, expira_at FROM platform.owner_actions "
    "WHERE tenant_id = %s::uuid AND action_id = %s::uuid"
)


# Sem *docstrings*: a de um modelo Pydantic vai ao esquema e, por ele, ao modelo
# de linguagem (a licao do `get_store_info.py`).
class ArgumentosDeCreateProductDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    asset_id: str | None = Field(default=None, pattern=_UUID)
    ingestao: str | None = Field(default=None, pattern=_UUID)
    respostas: dict[str, str] | None = Field(default=None, max_length=3)
    preco_confirmado: int | None = Field(default=None, ge=100, le=10**14)
    stock_confirmado: int | None = Field(default=None, ge=0, le=regras.STOCK_MAXIMO)
    mesmo_produto: bool | None = None
    voz: bool = False

    @model_validator(mode="after")
    def _uma_operacao(self) -> ArgumentosDeCreateProductDraft:
        if sum(x is not None for x in (self.media_id, self.asset_id, self.ingestao)) != 1:
            raise ValueError("ou uma foto, ou uma ingestao")
        operacoes = [
            x
            for x in (self.respostas, self.preco_confirmado, self.stock_confirmado, self.mesmo_produto)
            if x is not None
        ]
        if (self.media_id is not None or self.asset_id is not None) and operacoes:
            raise ValueError("uma foto nova nao leva respostas")
        if self.ingestao is not None and len(operacoes) != 1:
            raise ValueError("uma ingestao leva uma operacao so")
        for campo, texto in (self.respostas or {}).items():
            if not re.fullmatch(_CAMPO, campo) or not texto or len(texto) > 500:
                raise ValueError("resposta fora da forma")
        return self


class ArgumentosDeAskMissingFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ingestao: str = Field(pattern=_UUID)


class ArgumentosDePublishProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_id: str = Field(pattern=_UUID)


class ArgumentosDeGetCatalogStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------ a vista


def _produto(linha: Ingestao) -> dict[str, Any]:
    return {n: c for n, c in linha.campos.items() if n != SUGESTAO}


def _sugestao(linha: Ingestao) -> str | None:
    c = linha.campos.get(SUGESTAO)
    return c.valor if c is not None and isinstance(c.valor, str) else None


def _iso(instante: datetime.datetime) -> str:
    return instante.astimezone(datetime.UTC).isoformat()


def _retomavel(linha: Ingestao | None) -> bool:
    """Se a ingestao esta `bloqueada_categoria` sem decisao do screening (KAM-244).

    E a que ficou assim por o screening nao ter respondido — sem tempo no prazo
    da invocacao, ou em baixo (`REGRAS_RETOMAVEIS` do KAM-049). O dono pode
    pedir outra vez; uma decisao restritiva nao se retoma por aqui.
    """
    return (
        linha is not None
        and linha.estado == estados.BLOQUEADA_CATEGORIA
        and linha.categoria_restrita in REGRAS_RETOMAVEIS
    )


def nome_aprovado(ligacao: Any, linha: Ingestao | None) -> bool:
    """Se a ingestao parou num nome que uma pessoa entretanto aprovou (KAM-503): ja se pode retomar."""
    if linha is None or linha.estado != estados.BLOQUEADA_CATEGORIA:
        return False
    with tenant_guard.tx(ligacao, linha.tenant_id) as cursor:
        cursor.execute(SQL_NOME_APROVADO, (linha.tenant_id, linha.id))
        return cursor.fetchone() is not None


def _publicada(linha: Ingestao | None) -> bool:
    """Se a ingestao esta `publicada` (KAM-303): o nome dela muda no Registo."""
    return linha is not None and linha.estado == estados.PUBLICADA


def vista(linha: Ingestao, *, motivo: str | None = None, mesmo_produto_que: str | None = None) -> dict[str, Any]:
    """O que o grafo precisa de uma ingestao para falar com o dono. Sem texto da foto em registos."""
    dados: dict[str, Any] = {
        "ingestao": linha.id,
        "referencia": regras.referencia_do_produto(linha.id),
        "estado": linha.estado,
        "motivo": motivo,
        "mesmo_produto_que": mesmo_produto_que,
        "perguntas": [],
        "resumo": None,
        "versao_texto": None,
        # KAM-244: bloqueada porque o screening nao decidiu, e nao por decisao.
        "retomavel": _retomavel(linha),
    }
    if linha.estado == estados.A_PERGUNTAR:
        dados["perguntas"] = [
            {"campo": p.campo, "texto": p.texto, "sugestao": p.sugestao}
            for p in regras.perguntas_em_aberto(_produto(linha), linha.perguntas_feitas, _sugestao(linha))
        ]
    if linha.estado in (estados.RASCUNHO, estados.PUBLICADA):
        texto = resumo(_produto(linha))
        dados["resumo"] = texto
        dados["versao_texto"] = versao_do_texto(texto)
    return dados


def _facts_do_produto(linha: Ingestao, agora: datetime.datetime) -> tuple[Fact, ...]:
    """O preco e o stock que o resumo mostra, como *facts*: os numeros sao do dono."""
    produto = _produto(linha)
    facts: list[Fact] = []
    preco = produto.get("preco")
    if preco is not None and isinstance(preco.valor, str) and preco.valor.isdigit():
        facts.append(Fact(str(uuid.uuid4()), "price", int(preco.valor), _iso(agora), linha.sku))
    stock = produto.get("stock")
    if stock is not None and isinstance(stock.valor, str) and stock.valor.isdigit():
        facts.append(Fact(str(uuid.uuid4()), "stock", int(stock.valor), _iso(agora), linha.sku))
    return tuple(facts)


def _inteiro(produto: Mapping[str, Any], campo: str) -> int | None:
    c = produto.get(campo)
    return int(c.valor) if c is not None and isinstance(c.valor, str) and c.valor.isdigit() else None


def _nome_nao_sai(linha: Ingestao) -> bool:
    """Se a linha de artigo deste rascunho nao sairia: a `Oferta` ou a guarda de saida (KAM-301).

    So avisa: o rascunho grava-se e publica-se como antes (decisao da
    coordenacao de 2026-12-04, a proposta do bloco).
    """
    produto = _produto(linha)
    nome, tipo = produto.get("nome"), produto.get("preco_tipo")
    if not linha.sku or nome is None or tipo is None or not isinstance(nome.valor, str):
        return False
    return nome_nao_sai(
        linha.sku,
        nome.valor,
        str(tipo.valor),
        preco_minor=_inteiro(produto, "preco"),
        stock=_inteiro(produto, "stock"),
    )


def _do_nome_novo(mudanca: MudancaDeNome) -> dict[str, Any]:
    """A vista de um publicado depois do nome novo (KAM-303): o desfecho, e o aviso do KAM-301.

    O aviso pergunta-se com o nome novo e com os termos que o Registo tem agora
    (o painel pode ter mudado o preco); o stock e o da ingestao, como no
    rascunho. A pergunta continua a ser a `Oferta` e a guarda, sem copia.
    """
    linha = mudanca.ingestao
    dados = vista(linha)
    desfecho = mudanca.desfecho
    if desfecho == NOME_RECUSADO and mudanca.regra in REGRAS_DE_REVISAO:
        desfecho = NOME_EM_REVISAO
    dados["nome_mudado"] = desfecho
    dados["nome_nao_sai"] = False
    oferta = mudanca.oferta
    if desfecho in (NOME_PUBLICADO, NOME_FORA_DO_CATALOGO) and oferta is not None and linha.sku:
        preco = int(oferta.preco_minor) if oferta.preco_minor and oferta.preco_minor.isdigit() else None
        dados["nome_nao_sai"] = nome_nao_sai(
            linha.sku, mudanca.nome, oferta.preco_tipo, preco_minor=preco, stock=_inteiro(_produto(linha), "stock")
        )
    return dados


# ------------------------------------------------------------------ os executores


def _exigir_ligacao(pedido: Pedido) -> None:
    if pedido.ligacao is None:
        raise RuntimeError(
            "as tools do catalogo escrevem na `platform.catalog_ingestions` e precisam "
            "de ligacao: uma especificacao `plataforma` sem tomada e defeito de registo"
        )


def ler_accao(ligacao: Any, tenant_id: str, action_id: str) -> tuple[str, str, str, str, Any, Any] | None:
    """`(tipo, ref, estado, contact_id, confirmada_at, expira_at)` de uma accao **deste** tenant, ou `None`."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_ACCAO, (tenant_id, action_id))
        linha = cursor.fetchone()
    if linha is None:
        return None
    tipo, ref, estado, contacto, confirmada_at, expira_at = linha
    return str(tipo), str(ref), str(estado), str(contacto).lower(), confirmada_at, expira_at


def ler_estado(ligacao: Any, tenant_id: str) -> tuple[dict[str, int], list[tuple[str, str]]]:
    """As contagens por estado e os rascunhos a espera do dono, numa transaccao so."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_CONTAGENS, (tenant_id,))
        por_estado = {str(e): int(n) for e, n in cursor.fetchall()}
        cursor.execute(SQL_PENDENTES, (tenant_id, list(REGRAS_RETOMAVEIS), LIMITE_DE_PENDENTES))
        pendentes = [(str(i), str(e)) for i, e in cursor.fetchall()]
    return por_estado, pendentes


def ler_publicadas(ligacao: Any, tenant_id: str) -> list[str]:
    """Os `id` dos publicados deste tenant, os mais recentes primeiro (KAM-303)."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_PUBLICADAS, (tenant_id, LIMITE_DE_PUBLICADAS))
        return [str(i) for (i,) in cursor.fetchall()]


def _ref_da_accao(ingestao_id: str, versao_texto: str, tentativa: int = 1) -> str:
    """`{ingestao}:{versao}`, e `:{n}` a partir da segunda accao da mesma versao."""
    base = f"{ingestao_id}:{versao_texto}"
    return base if tentativa == 1 else f"{base}:{tentativa}"


def _ler_ref(ref: str) -> tuple[str, str] | None:
    casado = re.fullmatch(r"([0-9a-f-]{36}):([0-9a-f]{16})(?::[0-9]{1,3})?", ref)
    return (casado.group(1), casado.group(2)) if casado else None


def _serve(accao: tuple[str, str, str, str, Any, Any] | None, contacto: str, instante: datetime.datetime) -> bool:
    """Se a accao ainda serve ao dono deste turno: a dele, e pendente no prazo ou ja confirmada.

    Uma `confirmada` serve: e o botao com que a publicacao se repete quando o
    Registo nao a recebeu. Uma expirada, cancelada ou de outro contacto (depois
    de uma troca de telefone) nao serve, e o `propor` devolvia-a outra vez — a
    `UNIQUE (tenant_id, tipo, ref)` (achado 2 da revisao adversarial).
    """
    if accao is None:
        return False
    _tipo, _ref, estado, dono_da_accao, _confirmada_at, expira_at = accao
    if dono_da_accao != contacto.lower():
        return False
    if estado == "confirmada":
        return True
    return estado == "pendente" and expira_at is not None and expira_at > instante


def executores(
    portas: PortasDoCatalogo,
    relogio: Callable[[], datetime.datetime] | None = None,
) -> dict[str, Executor]:
    """Os quatro executores, sobre as portas do processo (ou as de um ensaio)."""
    agora = relogio or (lambda: datetime.datetime.now(datetime.UTC))

    def _depois(pedido: Pedido, ligacao: Any, resultado: Resultado) -> Resposta:
        """A resposta da ingestao. `ligacao` e a **corrente** (KAM-244), e nao a do `pedido`."""
        linha = resultado.ingestao
        dados = vista(linha, motivo=resultado.motivo, mesmo_produto_que=resultado.mesmo_produto_que)
        instante = agora()
        if linha.estado == estados.RASCUNHO and dados["versao_texto"]:
            # O botao de publicar nasce com o resumo (opcao A do fundador). Um
            # contacto que nao e o dono nao chega aqui (o grafo do dono so corre
            # para `papel='dono'`), e se chegasse o `propor` recusava.
            for tentativa in range(1, TENTATIVAS_DO_BOTAO + 1):
                action_id = accoes.propor(
                    ligacao,
                    pedido.ctx.tenant_id,
                    pedido.ctx.contact_id,
                    TIPO_DA_ACCAO,
                    _ref_da_accao(linha.id, dados["versao_texto"], tentativa),
                    instante,
                )
                lida = ler_accao(ligacao, pedido.ctx.tenant_id, action_id)
                if _serve(lida, pedido.ctx.contact_id, instante):
                    break
            else:
                raise ErroDeBackend(VALIDATION_ERROR, "botoes_esgotados")
            dados["action_id"] = action_id
            dados["melhorar_foto"] = bool(portas.enhance.disponivel(pedido.ctx.tenant_id))
            dados["nome_nao_sai"] = _nome_nao_sai(linha)
            if portas.copia_da_foto is not None:
                # KAM-362: o dono sabe, antes de confirmar, se o cliente vai ver a foto.
                sugestao = linha.campos.get(SUGESTAO)
                dados["foto_ao_cliente"] = (
                    "sim"
                    if foto_vai_ao_cliente(linha)
                    else "por_ler"
                    if sugestao is None or sugestao.valor == FOTO_POR_LER
                    else "com_preco"
                )
            return Resposta(data=dados, facts=_facts_do_produto(linha, instante))
        return Resposta(data=dados)

    def create_product_draft(pedido: Pedido) -> Resposta:
        _exigir_ligacao(pedido)
        args = pedido.args
        assert isinstance(args, ArgumentosDeCreateProductDraft)
        tenant = pedido.ctx.tenant_id
        # KAM-244: a visao e o screening correm sem a tomada da ToolLayer, e cada
        # etapa lenta recebe o que sobra do prazo da invocacao. Depois do
        # pipeline, a ligacao e a da `tomada`, e nao a do `pedido`.
        tomada = TomadaDaInvocacao(pedido.ligacao, pedido.sem_tomada)
        servico = portas.servico(tomada, prazo=pedido.prazo)
        respostas: dict[str, str] = dict(args.respostas or {})
        if args.preco_confirmado is not None:
            try:
                respostas = {"preco": regras.texto_canonico(args.preco_confirmado)}
            except ValueError:
                # A forma canonica nao se le de volta ao valor do eco: nada se grava.
                raise ErroDeBackend(VALIDATION_ERROR, "preco_recusado") from None
        if args.stock_confirmado is not None:
            respostas = {"stock": str(args.stock_confirmado)}
        if args.preco_confirmado is not None or args.stock_confirmado is not None:
            # **Um botao de eco so vale com a pergunta dele em aberto** (achado 4
            # da revisao adversarial): o «Sim» de um eco antigo reescrevia o
            # preco corrigido depois dele. Com o preco ja respondido, a pergunta
            # em aberto e outra, e o toque nao grava nada.
            assert args.ingestao is not None
            lida = servico.repositorio.ler(tenant, args.ingestao)
            if lida is None:
                raise ErroDeBackend(NOT_FOUND, "ingestao_desconhecida")
            esperado = ["preco"] if args.preco_confirmado is not None else ["stock"]
            abertas = regras.perguntas_em_aberto(_produto(lida), lida.perguntas_feitas, _sugestao(lida))
            if lida.estado != estados.A_PERGUNTAR or [p.campo for p in abertas] != esperado:
                raise ErroDeBackend(VALIDATION_ERROR, "botao_antigo")
        # KAM-231. A foto do dono chega pelo `asset_id` da invocacao, e o que o
        # pipeline recebe e o `media_id` da linha: e por ele que a mesma foto
        # entregue duas vezes da **uma** ingestao (`catalogo/fonte.py`).
        media_id = args.media_id
        try:
            if args.asset_id is not None:
                media_id = ler_asset(tomada.ligacao, tenant, args.asset_id).media_id
            if media_id is not None:
                resultado = servico.receber(tenant, media_id, sintetica=portas.sintetica)
            elif args.mesmo_produto is not None:
                assert args.ingestao is not None
                resultado = servico.mesmo_produto(
                    tenant, args.ingestao, e_o_mesmo=args.mesmo_produto, sintetica=portas.sintetica
                )
            elif set(respostas) == {"nome"} and _publicada(servico.repositorio.ler(tenant, args.ingestao or "")):
                # KAM-303: o nome novo de um publicado muda no Registo, e a
                # ingestao (final) fica como esta. Ver o cabecalho.
                assert args.ingestao is not None
                mudanca = servico.mudar_nome_publicado(
                    tenant, args.ingestao, respostas["nome"], fonte=DONO_VOZ if args.voz else DONO_TEXTO
                )
                return Resposta(data=_do_nome_novo(mudanca))
            elif not respostas and (
                (aprovado := nome_aprovado(
                    tomada.ligacao, parada := servico.repositorio.ler(tenant, args.ingestao or "")
                ))
                or _retomavel(parada)
            ):
                # KAM-244: o botao «tentar outra vez» de uma ingestao que o screening
                # nao chegou a decidir (sem tempo, ou em baixo), ou que parou num nome
                # que uma pessoa ja aprovou (KAM-503). O
                # `retomar` pergunta-lhe outra vez e so sai se ele agora permitir:
                # nao levanta bloqueio nenhum por si.
                assert args.ingestao is not None
                resultado = servico.retomar(
                    tenant, args.ingestao, sintetica=portas.sintetica, nome_aprovado=aprovado
                )
            else:
                assert args.ingestao is not None
                resultado = servico.responder(
                    tenant,
                    args.ingestao,
                    respostas,
                    # O `turn_id` e o `wamid`: a mesma mensagem entregue duas
                    # vezes nao conta duas respostas (KAM-049).
                    mensagem_id=pedido.ctx.turn_id,
                    fonte=DONO_VOZ if args.voz else DONO_TEXTO,
                )
        except IngestaoInexistente:
            raise ErroDeBackend(NOT_FOUND, "ingestao_desconhecida") from None
        except ConfirmacaoRecusada:
            # KAM-303: so o `mudar_nome_publicado` a levanta aqui — sem nome novo.
            raise ErroDeBackend(VALIDATION_ERROR, "nome_vazio") from None
        except FotoPorLigarError:
            raise ErroDeBackend(UPSTREAM_DOWN, "foto_indisponivel") from None
        except LojaLimitada:
            raise ErroDeBackend(VALIDATION_ERROR, "loja_limitada") from None
        except ConflitoDeEstado:
            raise ErroDeBackend(UPSTREAM_TIMEOUT, "ingestao_mudou") from None
        except ErroDeBackend:
            # O Registo recusou ou caiu **depois** de a ingestao ser gravada
            # (`rascunho` grava-se primeiro). A ingestao diz a verdade, e a
            # publicacao volta a sincronizar o Registo (`_sincronizar_registo`).
            assert args.ingestao is not None or media_id is not None
            linha = (
                servico.repositorio.ler(tenant, args.ingestao)
                if args.ingestao is not None
                else servico.repositorio.por_media(tenant, media_id or "")
            )
            if linha is None:
                raise
            return _depois(pedido, tomada.ligacao, Resultado(linha))
        return _depois(pedido, tomada.ligacao, resultado)

    def ask_missing_fields(pedido: Pedido) -> Resposta:
        _exigir_ligacao(pedido)
        args = pedido.args
        assert isinstance(args, ArgumentosDeAskMissingFields)
        linha = portas.repositorio(pedido.ligacao).ler(pedido.ctx.tenant_id, args.ingestao)
        if linha is None:
            raise ErroDeBackend(NOT_FOUND, "ingestao_desconhecida")
        return Resposta(data={**vista(linha), "nome_aprovado": nome_aprovado(pedido.ligacao, linha)})

    def publish_product(pedido: Pedido) -> Resposta:
        _exigir_ligacao(pedido)
        args = pedido.args
        assert isinstance(args, ArgumentosDePublishProduct)
        accao = ler_accao(pedido.ligacao, pedido.ctx.tenant_id, args.action_id)
        if accao is None:
            raise ErroDeBackend(NOT_FOUND, "accao_desconhecida")
        tipo, ref, estado, contacto, confirmada_at, _expira_at = accao
        if contacto != pedido.ctx.contact_id.lower():
            raise ErroDeBackend(TENANT_MISMATCH, "accao_de_outro_contacto")
        lido = _ler_ref(ref)
        if tipo != TIPO_DA_ACCAO or lido is None:
            raise ErroDeBackend(NOT_FOUND, "accao_nao_e_de_produto")
        if estado != "confirmada" or confirmada_at is None:
            raise ErroDeBackend(VALIDATION_ERROR, "accao_por_confirmar")
        ingestao_id, versao_texto = lido
        # KAM-244: o screening da publicacao tambem corre sem a tomada. **Sem o
        # prazo**: o tecto desta tool e o de uma `write` (8 s), e o screening da
        # publicacao continua com os 20 s dele; o corte da camada aos 8,5 s ja
        # tem frase (`MSG_PUBLICACAO_EM_CURSO`, achado 5 do KAM-119) e o toque
        # seguinte e idempotente.
        servico = portas.servico(TomadaDaInvocacao(pedido.ligacao, pedido.sem_tomada))
        confirmacao = ConfirmacaoDoDono(
            # O dono, e nao a mensagem: o `actor` tem de ser o mesmo quando o
            # mesmo botao repete uma publicacao que o Registo nao recebeu
            # (o caminho de recuperacao do `confirmar`).
            actor=pedido.ctx.contact_id,
            em=confirmada_at,
            versao_texto=versao_texto,
        )
        try:
            resultado = servico.confirmar(pedido.ctx.tenant_id, ingestao_id, confirmacao)
        except IngestaoInexistente:
            raise ErroDeBackend(NOT_FOUND, "ingestao_desconhecida") from None
        except PublicacaoRecusada as recusa:
            if recusa.motivo == MOTIVO_CATEGORIA and recusa.regra in REGRAS_DE_REVISAO:
                raise ErroDeBackend(VALIDATION_ERROR, "revisao_pendente") from None
            if recusa.motivo == MOTIVO_CATEGORIA:
                raise ErroDeBackend(VALIDATION_ERROR, "categoria_bloqueada") from None
            raise ErroDeBackend(UPSTREAM_DOWN, "screening_indisponivel") from None
        except ConfirmacaoRecusada:
            raise ErroDeBackend(VALIDATION_ERROR, "confirmacao_recusada") from None
        except LojaLimitada:
            raise ErroDeBackend(VALIDATION_ERROR, "loja_limitada") from None
        except ConflitoDeEstado:
            raise ErroDeBackend(UPSTREAM_TIMEOUT, "ingestao_mudou") from None
        linha = resultado.ingestao
        dados = vista(linha)
        # KAM-303: a mensagem de publicado leva a referencia quando o nome nao sai.
        dados["nome_nao_sai"] = _nome_nao_sai(linha)
        return Resposta(data=dados, facts=_facts_do_produto(linha, agora()))

    def get_catalog_status(pedido: Pedido) -> Resposta:
        _exigir_ligacao(pedido)
        por_estado, lidos = ler_estado(pedido.ligacao, pedido.ctx.tenant_id)
        pendentes = [
            {"ingestao": i, "referencia": regras.referencia_do_produto(i), "estado": e} for i, e in lidos
        ]
        # KAM-303: os publicados, para a referencia de um nome novo. Sem contagem
        # nem numero no texto: so a referencia, que e de letras.
        publicadas = [
            {"ingestao": i, "referencia": regras.referencia_do_produto(i), "estado": estados.PUBLICADA}
            for i in ler_publicadas(pedido.ligacao, pedido.ctx.tenant_id)
        ]
        contagens = {
            "rascunhos": sum(por_estado.get(e, 0) for e in RASCUNHOS),
            "publicados": sum(por_estado.get(e, 0) for e in PUBLICADOS),
            "bloqueados": sum(por_estado.get(e, 0) for e in BLOQUEADOS),
        }
        instante = _iso(agora())
        facts = tuple(Fact(str(uuid.uuid4()), "count", valor, instante) for valor in contagens.values())
        return Resposta(data={**contagens, "pendentes": pendentes, "publicadas": publicadas}, facts=facts)

    return {
        "create_product_draft": create_product_draft,
        "ask_missing_fields": ask_missing_fields,
        "publish_product": publish_product,
        "get_catalog_status": get_catalog_status,
    }


MODELOS: Final[Mapping[str, type[BaseModel]]] = {
    "create_product_draft": ArgumentosDeCreateProductDraft,
    "ask_missing_fields": ArgumentosDeAskMissingFields,
    "publish_product": ArgumentosDePublishProduct,
    "get_catalog_status": ArgumentosDeGetCatalogStatus,
}
