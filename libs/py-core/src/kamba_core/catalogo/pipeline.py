"""O pipeline foto -> rascunho de produto do Catalogo AI (KAM-049; `docs/tecnica/03` §8.2).

As nove etapas, e quem faz cada uma:

| Etapa | Aqui | Estado de saida |
|---|---|---|
| 1. Captura | `FonteDeMedia.descarregar` (bytes, nunca a URL da Meta), `exif.limpar_metadados`, STO | `recebida` |
| 2. Qualidade | `Descodificador` + `imagem.analisar` | `rejeitada_qualidade` |
| 2b. Duplicado | `Repositorio.com_phash` | fica `recebida`, pergunta «e o mesmo produto?» |
| 3. *Gate* de transferencia | `PortaDeDestinos.autorizar`, finalidade `visao`, todos os fornecedores do alias | `bloqueada_gate` |
| 4. Extraccao | `ExtractorDeVisao.extrair` + `extraccao.ler_resposta_da_visao` | `em_extraccao` |
| 5. Normalizacao PT-AO | `normalizacao.normalizar` (o lexico do KAM-062) | — |
| 6. Screening | `PortaDeScreening.screen` (o do KAM-088) | `bloqueada_categoria` |
| 7. Completude | `completude.proximas_perguntas` | `a_perguntar` |
| 8. Rascunho | `PortaDoRegisto.rascunho` | `rascunho` |
| 9. Confirmacao | `confirmar` com `ConfirmacaoDoDono` | `publicada` |

## Onde corre, e porque e uma biblioteca

Corre na **ingestao**, nunca no atendimento: nada aqui e chamado por um no do
Vendedor, e o custo de visao so se paga quando o dono manda uma foto. O bloco
pede que se decida entre um grafo registado e um servico do COM com API
interna. **A decisao, registada no bloco: nenhum dos dois neste ticket.** E uma
biblioteca do `kamba-core` com tres entradas (`receber`, `responder`,
`confirmar`) e duas de operacao (`retomar`, `descartar`), porque as tres
dependencias que a fazem — a normalizacao do KAM-062, a porta de destinos do
KAM-069 e o cliente de LLM com o papel `vision` — sao Python; e porque o canal
do dono nao esta fixado (D10). A rota que a expoe e do canal: a API interna do
AGR e «minima» por desenho (`api_interna.py`) e uma rota «para depois» e o que
ela recusa por escrito.

## Texto em imagens e dado

Nenhum valor que venha da visao decide nada: nem o estado, nem o preco, nem o
`stock`, nem a confirmacao. O preco de uma etiqueta e `preco_sugerido` e vai
**dentro** da pergunta do preco; o estado so muda pelas transicoes deste
modulo; e a `publicada` exige `ConfirmacaoDoDono` com a versao do resumo que o
dono viu (criterio 8, ADR-007).

## Sem conteudo em registos

Este modulo **nao regista nada** (ADR-010): os campos de um produto e o texto
de uma resposta do dono nao saem para um *logger*. O que se mede vive na
propria linha — `custo_llm_usd`, o estado, os campos com `corrigido` — e le-se
pelo `indicadores.py`.

## O prazo e a ligacao (KAM-244)

Quem chama pode dar ao servico o **prazo absoluto** da invocacao (`prazo`, em
`time.monotonic()`: o `Pedido.prazo` da ToolLayer) e uma forma de correr um
trabalho de rede **sem segurar a ligacao da base** (`fora_da_ligacao`: o
`Pedido.sem_tomada` do KAM-230). Com o prazo, cada etapa lenta recebe o que
sobra dele menos o que as seguintes precisam (`tecto_s`, nas portas da visao,
do screening e do Registo), e a soma no pior caso cabe no prazo com a reserva
das escritas. A visao e o screening correm fora da ligacao; o repositorio le a
ligacao **corrente** em cada operacao, e por isso a retomada e a que escreve.
Sem prazo (um ensaio, a `retomar` de operacao), cada porta usa o seu tecto.

## O nome de um produto publicado (KAM-303)

A `publicada` e final, e continua a ser: e metade do «nada publica sem
`OwnerConfirmation»`. O nome de um publicado muda **no Registo**, pelo caminho
do COM do KAM-202 (`mudar_nome_publicado`), e **a fonte do nome passa a ser a
oferta do Registo** (`offer_terms.nome`), que e o que o Vendedor e a re-analise
leem. A ingestao fica com o nome que o dono confirmou ao publicar. Escolha da
coordenacao de 2026-12-05 (via b), reversivel.

O nome so muda numa oferta que o Registo tem `publicado` (achado 2 da
revisao). Uma oferta em `rascunho` e uma publicacao que ainda nao chegou ao
Registo, ou um nome novo que a base tirou do catalogo. Mudar-lhe o nome
confundia-se, na recuperacao do `confirmar`, com um Registo atrasado. Com esta
regra, um nome do Registo diferente do da ingestao, numa oferta `publicado`, so
pode vir do chat. Por isso a recuperacao do `confirmar` le a oferta antes de
reenviar o rascunho: reenvia-lo com o nome da ingestao desfazia a mudanca. Numa
oferta em `rascunho` reenvia, como antes, porque e o Registo que esta atrasado.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Protocol, TypeVar, runtime_checkable

from ..destinos.porta import FINALIDADE_VISAO
from ..idx.normalizacao import Lexico, passo_1
from ..idx.numeros import por_extenso
from ..storage.port import Ctx, ObjectMeta, ObjectRef, StorageProvider
from ..storage.chave import nova_chave
from . import completude, estados
from .categorias import categoria_de_produto
from .exif import FormatoNaoSuportado, ImagemInvalida, limpar_metadados, tem_metadados
from .extraccao import (
    CAMPOS_DA_VISAO,
    DONO_TEXTO,
    DONO_VOZ,
    Campo,
    ExtraccaoInvalida,
    confirmar as confirmar_campo,
    limpar_texto,
    do_dono,
    ler_resposta_da_visao,
)
from .imagem import Descodificador, ImagemIlegivel, analisar
from .normalizacao import ler_preco, normalizar
from .repositorio import Ingestao, LojaLimitada, Repositorio, novo_id
from .screening import (
    DECISOES,
    SCREENING_INDISPONIVEL,
    SEM_LEITURA,
    PortaDeScreening,
    ResultadoDoScreen,
    categoria_restrita,
)

_T = TypeVar("_T")

#: A classe da chave no STO (`t/{tenant}/{classe}/…`).
CLASSE_STO: Final = "catalogo"

#: *Proposta*: quanto tempo a foto limpa fica no STO. A foto de um produto
#: publicado passa a ser do Registo (KAM-120); esta e a copia da ingestao.
RETENCAO_DA_FOTO: Final = timedelta(days=90)

#: KAM-362: a classe da copia que o cliente pode ver. A do `CLASSE_STO` nunca sai para um cliente.
CLASSE_DA_FOTO_DO_PRODUTO: Final = "produto"
#: Dura enquanto o produto se vende, e sai com a loja (*proposta*: dez anos, porque o STO pede um instante).
RETENCAO_DA_FOTO_DO_PRODUTO: Final = timedelta(days=3650)

#: A validade da URL interna assinada. *Proposta*.
TTL_DA_URL_INTERNA: Final = 300

#: Os ambientes em que so entram imagens sinteticas (criterio 3).
AMBIENTE_PROD: Final = "prod"

#: Os campos que o screening le: os que dizem o que o produto e.
CAMPOS_DO_SCREENING: Final = ("nome", "marca", "categoria", "material", "variantes")

#: Os motivos que o resultado leva, para quem compoe a mensagem ao dono.
MOTIVO_FORMATO: Final = "formato"
MOTIVO_ILEGIVEL: Final = "ilegivel"
MOTIVO_SEM_DESTINO: Final = "sem_destino"
MOTIVO_SO_SINTETICAS: Final = "so_sinteticas"
MOTIVO_METADADOS: Final = "metadados"
MOTIVO_LIMITE_DE_PERGUNTAS: Final = "limite_de_perguntas"

#: O orcamento de tempo das etapas lentas, quando ha prazo (KAM-244). Em
#: milissegundos, e *proposta*: nenhum se mediu com o fornecedor real (o
#: `kamba-vision` esta `por_decidir`). Cada etapa recebe o que sobra do prazo
#: menos a reserva das que vem depois dela, e por isso o pior caso acaba antes
#: do prazo com a reserva das escritas, seja qual for a ordem em que as portas
#: se atrasam.
#:
#: * as escritas do fim: a linha da ingestao, a accao do botao e a sua leitura
#:   (a mesma reserva do `submit_quote`, KAM-230);
#: * o Registo: o `upsert-product-draft` e uma escrita curta no COM;
#: * o screening: o minimo do classificador da rota (`MINIMO_PARA_CHAMAR_S`,
#:   3 s), a margem de resposta dela (1 s) e a gravacao da decisao no COM.
RESERVA_DAS_ESCRITAS_MS: Final = 1_000
RESERVA_DO_REGISTO_MS: Final = 2_000
RESERVA_DO_SCREENING_MS: Final = 6_000
#: O que a visao deixa ao resto: o screening, o Registo e as escritas (9 s).
RESERVA_DEPOIS_DA_VISAO_MS: Final = RESERVA_DO_SCREENING_MS + RESERVA_DO_REGISTO_MS + RESERVA_DAS_ESCRITAS_MS
#: O que o screening deixa ao resto: o Registo e as escritas (3 s).
RESERVA_DEPOIS_DO_SCREENING_MS: Final = RESERVA_DO_REGISTO_MS + RESERVA_DAS_ESCRITAS_MS
#: KAM-388: quanto se espera pela ficha, com o produto ja publicado (*proposta*). Curto porque a
#: `publish_product` e cortada aos 8,5 s; o COM acaba de a gravar, e regista o que aconteceu.
TECTO_DA_FICHA_S: Final = 2.0
#: KAM-362, *proposta*. Quanto o dono espera, no maximo, pela copia da fotografia de um produto que ja esta a venda.
TECTO_DA_FOTO_S: Final = 3.0
#: Uma copia de cada vez em cada processo: descodificar uma foto grande gasta dezenas de MB, e o AGR responde a clientes ao lado.
_COPIAS: Final = ThreadPoolExecutor(max_workers=1, thread_name_prefix="copia-da-foto")

#: As regras de uma `bloqueada_categoria` que **nao** sao uma decisao sobre o
#: produto, e sim o screening que nao chegou a decidir: a porta em baixo ou sem
#: tempo (KAM-244). Uma ingestao assim retoma-se (`retomar`), que pergunta outra
#: vez ao screening e so sai se ele agora permitir. As outras sao decisoes, e so
#: o T&S as levanta.
#:
#: O `classificador_indisponivel` entra desde o KAM-500. Ficou de fora no KAM-244
#: porque o COM o lia como uma decisao por rever, e o botao nunca resultava; agora
#: nao o le como decisao nenhuma, e a leitura seguinte e que decide.
REGRAS_RETOMAVEIS: Final = (SCREENING_INDISPONIVEL, SEM_LEITURA)

#: A chave da sugestao de preco dentro do `extraido`. Nao e um campo do
#: produto: nunca entra no Registo, no resumo, na completude nem na
#: confirmacao — e o «vi 45 mil na etiqueta» que a pergunta do preco mostra.
SUGESTAO: Final = "preco_sugerido"

#: KAM-362: no lugar do preco sugerido, quando nao se sabe qual e mas a fotografia nao pode ir ao cliente: a etiqueta esta
#: la e nao se leu, ou a visao falhou e ninguem viu se ha uma. Sem algarismos, e por isso nunca se sugerem ao dono.
ETIQUETA_POR_LER: Final = "etiqueta_por_ler"
FOTO_POR_LER: Final = "foto_por_ler"
#: Escreve-se, em vez de se deixar o campo por preencher: uma ingestao anterior ao KAM-362 nao o tem, e nao se sabe se a foto
#: dela tem um preco. So com esta marca a foto vai ao cliente.
FOTO_SEM_PRECO: Final = "foto_sem_preco"


# ---------------------------------------------------------------- portas


@runtime_checkable
class FonteDeMedia(Protocol):
    """Descarrega uma media da Meta pelo `media_id`. Devolve bytes, nunca a URL.

    A URL da Meta expira e e de um terceiro: quem a resolve e esta porta, e ela
    nao sai daqui — nem para a linha, nem para o STO, nem para o resultado.
    """

    def descarregar(self, tenant_id: str, media_id: str) -> bytes: ...


@dataclass(frozen=True)
class RespostaDaVisao:
    texto: str
    custo_usd: Decimal


class ErroDaVisao(RuntimeError):
    """A visao falhou. Leva o custo que ja se pagou, para a soma do criterio 9."""

    def __init__(self, mensagem: str, custo_usd: Decimal = Decimal(0)) -> None:
        super().__init__(mensagem)
        self.custo_usd = custo_usd


@runtime_checkable
class ExtractorDeVisao(Protocol):
    """O modelo de visao (alias `kamba-vision`).

    `fornecedores` sao todos os que o alias pode alcancar, com o *fallback*:
    o *gate* autoriza-os a todos, pela razao do cliente do AGR.

    `tecto_s` e o que sobra do prazo da invocacao a esta chamada (KAM-244), ou
    `None` sem prazo: a porta usa o menor dos dois tectos, e com zero ou menos
    nao chama o modelo e levanta `ErroDaVisao`.
    """

    fornecedores: tuple[str, ...]

    def extrair(self, tenant_id: str, imagem: bytes, *, tecto_s: float | None = None) -> RespostaDaVisao: ...


@runtime_checkable
class PortaDeDestinos(Protocol):
    """O `autorizar` do KAM-069: levanta se o destino nao estiver autorizado."""

    def autorizar(self, tenant_id: str, fornecedor: str, finalidade: str) -> None: ...


@dataclass(frozen=True)
class ConfirmacaoDoDono:
    """A `OwnerConfirmation` do §8.2 etapa 9: quem, quando, e que texto viu."""

    actor: str
    em: datetime
    versao_texto: str


@runtime_checkable
class PortaDoRegisto(Protocol):
    """O produto no Registo e a `offer_terms` (o `upsertProductDraft` e o `publishProduct`).

    `tecto_s` tem o sentido do da visao (KAM-244): o que sobra do prazo, ou
    `None`; com zero ou menos a porta nao chama o COM e levanta como uma falha.
    """

    def rascunho(
        self, tenant_id: str, sku: str, campos: Mapping[str, Campo], *, tecto_s: float | None = None
    ) -> None: ...

    def publicar(
        self,
        tenant_id: str,
        sku: str,
        confirmacao: ConfirmacaoDoDono,
        *,
        stock: int | None = None,
        foto_ref: str | None = None,
        tecto_s: float | None = None,
    ) -> None:
        """Publica. `stock` e a quantidade que o dono deu (KAM-231), ou `None`.

        `foto_ref` e a chave da fotografia que o cliente ve (KAM-362), ou `None` para nao lhe mexer.
        """
        ...

    def oferta(self, tenant_id: str, sku: str, *, tecto_s: float | None = None) -> OfertaNoRegisto | None:
        """A oferta deste `sku` como o Registo a tem agora, ou `None` se nao a ha (KAM-303).

        Levanta quando o Registo nao responde: quem chama nao pode ler «nao ha»
        de uma falha.
        """
        ...

    def ficha(
        self, tenant_id: str, sku: str, campos: Mapping[str, Campo], *, tecto_s: float | None = None
    ) -> None:
        """O que o cliente le do produto alem do nome e do preco (KAM-388). Nunca por cima do dono."""
        ...


@dataclass(frozen=True)
class OfertaNoRegisto:
    """O que o Registo tem de uma oferta: o nome, o estado e os termos (KAM-303).

    Os termos sao os de agora, e nao os da ingestao: o painel muda o preco e o
    stock de um publicado (`alterarOferta`), e um rascunho reenviado com os da
    ingestao desfazia-o.
    """

    nome: str
    estado: str
    preco_tipo: str
    preco_minor: str | None
    stock_modo: str | None


#: O estado de uma oferta publicada no Registo (`offer_terms.estado`).
ESTADO_PUBLICADO_NO_REGISTO: Final = "publicado"

#: O que aconteceu ao nome novo de um publicado (KAM-303, `mudar_nome_publicado`).
NOME_PUBLICADO: Final = "publicado"
#: Escrito, mas a base tirou o produto de `publicado`: espera por uma decisao.
NOME_FORA_DO_CATALOGO: Final = "fora_do_catalogo"
#: O screening nao permitiu: nada se escreveu.
NOME_RECUSADO: Final = "recusado"
#: O screening nao respondeu, ou o Registo nao confirmou a escrita: repetir.
NOME_POR_CONFIRMAR: Final = "por_confirmar"
#: A oferta do Registo nao esta `publicado`: nada se escreveu.
NOME_FORA_DO_PUBLICADO: Final = "fora_do_publicado"


@dataclass(frozen=True)
class MudancaDeNome:
    """O resultado de `mudar_nome_publicado`: a ingestao (sem mudar), o desfecho e o nome lido."""

    ingestao: Ingestao
    desfecho: str
    nome: str
    #: A `categoria_restrita` da decisao, quando o screening nao permitiu.
    regra: str | None = None
    #: A oferta relida depois da escrita, quando a ha.
    oferta: OfertaNoRegisto | None = None


class ConfirmacaoRecusada(ValueError):
    """A confirmacao nao vale: estado, texto ou campos por confirmar."""


#: Os dois motivos de uma publicacao que o screening recusou (KAM-119).
MOTIVO_CATEGORIA: Final = "categoria"
MOTIVO_SCREENING_INDISPONIVEL: Final = "screening_indisponivel"


class PublicacaoRecusada(ConfirmacaoRecusada):
    """O screening da publicacao nao deu `permitida` (KAM-119).

    `motivo` e `categoria` quando a decisao foi restritiva — a ingestao passou a
    `bloqueada_categoria` — ou `screening_indisponivel` quando a porta nao
    respondeu, e entao nada mudou e a mesma confirmacao pode repetir-se.
    """

    def __init__(self, motivo: str, regra: str | None = None) -> None:
        super().__init__(f"publicacao recusada pelo screening: {motivo}")
        self.motivo = motivo
        #: A `categoria_restrita` da decisao, quando foi restritiva. Nao e texto
        #: do produto: e o `id` da politica ou uma regra sintetica.
        self.regra = regra


class IngestaoInexistente(LookupError):
    """Nao ha ingestao com esse `id` **neste** tenant."""


# ---------------------------------------------------------------- resultado


@dataclass(frozen=True)
class Resultado:
    """O que o canal precisa para responder ao dono."""

    ingestao: Ingestao
    perguntas: tuple[completude.Pergunta, ...] = ()
    motivo: str | None = None
    mesmo_produto_que: str | None = None
    resumo: str | None = None
    versao_texto: str | None = None

    @property
    def estado(self) -> str:
        return self.ingestao.estado


# ---------------------------------------------------------------- respostas do dono


def _ler_preco_tipo(texto: str) -> str | None:
    tokens = passo_1(texto)
    frase = " ".join(tokens)
    if "consulta" in tokens:
        return "sob_consulta"
    if "partir" in tokens or "apartir" in tokens or frase.startswith("desde"):
        return "a_partir_de"
    if "fixo" in tokens:
        return "fixo"
    return None


def _ler_stock_modo(texto: str) -> str | None:
    tokens = set(passo_1(texto))
    if tokens & {"garantido", "garantida"}:
        return "garantido"
    if tokens & {"indicativo", "aproximado"}:
        return "indicativo"
    if tokens & {"confirmo", "confirmar", "pedido", "cada"}:
        return "confirmar_dono"
    return None


def _ler_inteiro(texto: str, fonte: str) -> int | None:
    tokens = passo_1(texto)
    if fonte == DONO_VOZ:
        tokens = por_extenso(tokens)
    numeros = [t for t in tokens if t.isdigit()]
    if len(numeros) != 1:
        return None
    valor = int(numeros[0])
    return valor if 0 <= valor <= 1_000_000 else None


def interpretar(campo: str, texto: str, fonte: str) -> str | tuple[str, ...] | None:
    """A resposta do dono a uma pergunta, no valor do campo; `None` se nao se le."""
    if campo == "preco_tipo":
        return _ler_preco_tipo(texto)
    if campo == "stock_modo":
        return _ler_stock_modo(texto)
    if campo == "preco":
        preco = ler_preco(texto, origem=fonte)
        return str(preco.minor) if preco else None
    if campo == "stock":
        valor = _ler_inteiro(texto, fonte)
        return str(valor) if valor is not None else None
    # O texto livre do dono passa pela mesma limpeza da visao: sem caracteres
    # de controlo nem de formatacao (`Cf`), cortado ao mesmo tecto.
    limpo = limpar_texto(texto)
    if not limpo:
        return None
    if campo == "variantes":
        partes = [p.strip() for p in limpo.replace(" e ", ",").split(",")]
        return tuple(p for p in partes if p) or None
    return limpo


# ---------------------------------------------------------------- resumo


def _kz(minor: str) -> str:
    inteiro = int(minor) // 100
    return f"{inteiro:,}".replace(",", " ") + " Kz"


#: Os campos que o resumo mostra com rotulo, por esta ordem. **Todos** os campos
#: do produto entram no resumo, e e essa a condicao para a confirmacao valer
#: por eles: a primeira versao mostrava cinco e confirmava todos, e uma `cor` ou
#: um `material` da visao abaixo do limiar saiam visiveis ao cliente sem o dono
#: os ter visto (achado da revisao adversarial). Um campo que nao esteja aqui
#: entra a seguir, pelo nome, e tambem e mostrado.
ROTULOS_DO_RESUMO: Final = (
    ("categoria", "categoria"),
    ("cor", "cor"),
    ("tamanho", "tamanho"),
    ("material", "material"),
    ("unidade", "unidade"),
    ("variantes", "variantes"),
    ("entrega", "entrega"),
    ("garantia", "garantia"),
    ("duracao", "duração"),
    ("local", "local"),
    ("pre_aviso", "pré-aviso"),
)
_FORA_DOS_ROTULOS: Final = frozenset(
    {"nome", "marca", "preco_tipo", "preco", "stock_modo", "stock", SUGESTAO}
    | {nome for nome, _ in ROTULOS_DO_RESUMO}
)


def resumo(campos: Mapping[str, Campo]) -> str:
    """O resumo da etapa 9, com **todos** os campos do produto.

    «Camisa polo nike, categoria vestuario, cor azul, variantes M e L,
    12 000 Kz, 5 em stock» — e a versao deste texto que a confirmacao leva.
    """
    partes: list[str] = []

    def valor(nome: str) -> str | None:
        c = campos.get(nome)
        if c is None:
            return None
        return " e ".join(c.valor) if isinstance(c.valor, tuple) else c.valor

    cabeca = " ".join(v for v in (valor("nome"), valor("marca")) if v)
    if cabeca:
        partes.append(cabeca)
    for nome, rotulo in ROTULOS_DO_RESUMO:
        if valor(nome):
            texto = valor(nome)
            if nome == "categoria":
                # KAM-209: a categoria da lista fechada que a oferta vai levar,
                # para que a confirmacao do dono a cubra (`categorias.py`).
                fechada = categoria_de_produto(texto)
                if fechada is not None and fechada != texto:
                    texto = f"{texto} ({fechada})"
            partes.append(f"{rotulo} {texto}")
    for nome in sorted(set(campos) - _FORA_DOS_ROTULOS):
        if valor(nome):
            partes.append(f"{nome} {valor(nome)}")
    tipo = valor("preco_tipo")
    preco = valor("preco")
    if tipo == "sob_consulta":
        partes.append("preço sob consulta")
    elif preco and preco.isdigit():
        partes.append(("a partir de " if tipo == "a_partir_de" else "") + _kz(preco))
    stock = valor("stock")
    if stock is not None:
        partes.append(f"{stock} em stock")
    elif valor("stock_modo") == "confirmar_dono":
        partes.append("stock a confirmar a cada pedido")
    elif valor("stock_modo"):
        partes.append(f"stock {valor('stock_modo')}")
    return ", ".join(partes)


def versao_do_texto(texto: str) -> str:
    """A versao do resumo que o dono confirma: os primeiros 16 hex do sha256."""
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- o servico


@dataclass
class ServicoDeIngestao:
    """O pipeline. Todas as portas sao obrigatorias: nao ha omissao que deixe passar."""

    repositorio: Repositorio
    fonte: FonteDeMedia
    storage: StorageProvider
    descodificador: Descodificador
    destinos: PortaDeDestinos
    visao: ExtractorDeVisao
    lexico: Callable[[str], Lexico]
    screening: PortaDeScreening
    registo: PortaDoRegisto
    ambiente: str
    agora: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    #: O prazo absoluto da invocacao, em `relogio()` (KAM-244), ou `None`.
    prazo: float | None = None
    #: O relogio do prazo. O de um ensaio avanca quando uma porta «espera».
    relogio: Callable[[], float] = time.monotonic
    #: Corre um trabalho de rede sem segurar a ligacao da base (KAM-244): o
    #: `Pedido.sem_tomada` da ToolLayer. A omissao corre-o com ela.
    fora_da_ligacao: Callable[[Callable[[], Any]], Any] = field(default=lambda trabalho: trabalho())
    #: KAM-388: publicar leva ao Registo a ficha, com o que a ingestao ja sabe do produto.
    ficha: bool = False
    #: KAM-362: faz a copia da fotografia que o cliente ve, ou `None` com a capacidade desligada.
    copia_da_foto: Callable[[bytes], bytes] | None = None
    #: `(tenant, tipo do erro)` de uma copia que nao ficou: este modulo nao tem registo.
    foto_falhou: Callable[[str, str], None] = field(default=lambda _tenant, _erro: None)

    # ------------------------------------------------------------ entradas

    def receber(self, tenant_id: str, media_id: str, *, sintetica: bool = False) -> Resultado:
        """Etapas 1 a 8 para uma foto nova. Reprocessar o mesmo `media_id` e *no-op*."""
        existente = self.repositorio.por_media(tenant_id, media_id)
        if existente is not None:
            return Resultado(existente)

        bruto = self.fonte.descarregar(tenant_id, media_id)
        ingestao_id = novo_id()
        try:
            limpo = limpar_metadados(bruto)
        except (FormatoNaoSuportado, ImagemInvalida):
            # Nao se guarda nem se envia o que nao se sabe limpar. A linha fica,
            # para a idempotencia e para a metrica, com uma chave que nunca foi
            # escrita: `media_ref` e o sitio onde estaria.
            linha = self.repositorio.inserir(
                Ingestao(
                    id=ingestao_id,
                    tenant_id=tenant_id,
                    media_ref=nova_chave(Ctx(tenant_id), CLASSE_STO, self.agora()),
                    media_id_meta=media_id,
                )
            )
            if linha.id != ingestao_id:
                return Resultado(linha)
            return self._mudar(linha, replace(linha, estado=estados.REJEITADA_QUALIDADE), motivo=MOTIVO_FORMATO)

        chave = nova_chave(Ctx(tenant_id), CLASSE_STO, self.agora())
        self.storage.put(
            Ctx(tenant_id),
            chave,
            limpo,
            ObjectMeta(
                content_type="image/png" if limpo.startswith(b"\x89PNG") else "image/jpeg",
                classe=CLASSE_STO,
                retain_until=self.agora() + RETENCAO_DA_FOTO,
            ),
        )
        linha = self.repositorio.inserir(
            Ingestao(id=ingestao_id, tenant_id=tenant_id, media_ref=chave, media_id_meta=media_id)
        )
        if linha.id != ingestao_id:
            # Outro processo inseriu o mesmo `media_id` entretanto: e dele.
            return Resultado(linha)
        return self._depois_da_captura(linha, limpo, sintetica=sintetica, verificar_duplicado=True)

    def mesmo_produto(self, tenant_id: str, ingestao_id: str, *, e_o_mesmo: bool, sintetica: bool = False) -> Resultado:
        """A resposta a «e o mesmo produto?». Sim descarta; nao segue o pipeline."""
        linha = self._ler(tenant_id, ingestao_id)
        if linha.estado != estados.RECEBIDA:
            return Resultado(linha)
        if e_o_mesmo:
            return self._mudar(linha, replace(linha, estado=estados.DESCARTADA))
        return self._depois_da_captura(linha, self._imagem(linha), sintetica=sintetica, verificar_duplicado=False)

    def retomar(
        self, tenant_id: str, ingestao_id: str, *, sintetica: bool = False, nome_aprovado: bool = False
    ) -> Resultado:
        """Depois de uma decisao humana: o *gate* autorizado, ou o T&S a levantar a categoria.

        Tambem tira de `em_extraccao` uma ingestao que la ficou por um processo
        que morreu a meio: volta a passar pelo *gate* antes de voltar a sair.
        **Nunca levanta um bloqueio por si**: a `bloqueada_categoria` volta a
        perguntar ao screening, e so sai se ele agora permitir. Com o
        `nome_aprovado` por uma pessoa (KAM-503), uma duvida do classificador ja nao
        a prende: ninguem a ia ver, e o dono leu que o nome foi aprovado. Uma
        proibicao das regras continua a prender.
        """
        linha = self._ler(tenant_id, ingestao_id)
        if linha.estado in (estados.BLOQUEADA_GATE, estados.EM_EXTRACCAO):
            return self._gate_e_extraccao(linha, sintetica=sintetica)
        if linha.estado == estados.BLOQUEADA_CATEGORIA:
            return self._screening_e_completude(
                linha, linha.campos, preco_sugerido=None, custo=Decimal(0), nome_aprovado=nome_aprovado
            )
        return Resultado(linha)

    def descartar(self, tenant_id: str, ingestao_id: str) -> Resultado:
        linha = self._ler(tenant_id, ingestao_id)
        if linha.estado in estados.FINAIS:
            return Resultado(linha)
        return self._mudar(linha, replace(linha, estado=estados.DESCARTADA))

    def responder(
        self,
        tenant_id: str,
        ingestao_id: str,
        respostas: Mapping[str, str],
        *,
        mensagem_id: str,
        fonte: str = DONO_TEXTO,
    ) -> Resultado:
        """As respostas do dono (ou uma correccao ao rascunho). Etapas 5 a 8 outra vez.

        **Idempotente por `mensagem_id`.** A entrega do WhatsApp e «pelo menos uma
        vez»: a mesma mensagem entregue duas vezes nao volta a contar perguntas
        nem a reescrever o rascunho — devolve o estado de agora.
        """
        if not mensagem_id:
            raise ValueError("uma resposta do dono leva o id da mensagem")
        linha = self._ler(tenant_id, ingestao_id)
        if linha.estado not in (estados.A_PERGUNTAR, estados.RASCUNHO):
            return Resultado(linha)
        if linha.ultima_mensagem_id == mensagem_id:
            return self._sem_escrever(linha)
        linha = replace(linha, ultima_mensagem_id=mensagem_id)
        aceites = set(CAMPOS_DA_VISAO).union(*completude.PERFIS.values())
        campos = dict(linha.campos)
        for nome, texto in respostas.items():
            if nome not in aceites or not isinstance(texto, str):
                continue
            valor = interpretar(nome, texto, fonte)
            if valor is None:
                continue
            campos[nome] = do_dono(valor, fonte, anterior=campos.get(nome))
        # A resposta pode ter mudado a categoria, e com ela o perfil.
        preco_sugerido = self._preco_sugerido(linha)
        mudou = textos_do_screening(campos) != textos_do_screening(linha.campos)
        if mudou:
            return self._screening_e_completude(linha, campos, preco_sugerido=preco_sugerido, custo=Decimal(0))
        return self._completude(linha, campos, preco_sugerido=preco_sugerido)

    def confirmar(self, tenant_id: str, ingestao_id: str, confirmacao: ConfirmacaoDoDono) -> Resultado:
        """Etapa 9. Sem confirmacao valida nao ha `publicada`.

        **A ordem e a garantia.** Primeiro grava-se a `publicada` contra a
        versao lida: uma correccao do dono que chegue entre a leitura e a
        escrita muda a versao, e esta escrita sai em `ConflitoDeEstado`; depois
        dela nenhuma correccao entra, porque a linha e final. **So entao** o
        Registo recebe o rascunho confirmado e a publicacao. A primeira versao
        publicava antes de gravar, e a revisao adversarial mediu o resultado:
        um preco corrigido para 1 Kz a meio era publicado com a confirmacao dos
        12 000.

        Se o Registo falhar depois da escrita, a linha ja diz `publicada` e o
        Registo nao: **repetir a mesma confirmacao** volta a sincroniza-lo (e
        idempotente pelo `sku`), e e esse o caminho de recuperacao.
        """
        linha = self._ler(tenant_id, ingestao_id)
        if not confirmacao.actor or confirmacao.em.tzinfo is None:
            raise ConfirmacaoRecusada("a confirmacao leva quem confirmou e um instante com fuso")
        produto = {n: c for n, c in linha.campos.items() if n != SUGESTAO}
        texto = resumo(produto)
        if confirmacao.versao_texto != versao_do_texto(texto):
            # O dono confirmou um texto que ja nao e este: um campo mudou depois.
            raise ConfirmacaoRecusada("a confirmacao e de outra versao do resumo")
        if linha.estado == estados.PUBLICADA and linha.sku and linha.confirmado_por == confirmacao.actor:
            # **KAM-303: o nome do Registo manda.** Se o dono mudou o nome deste
            # publicado pelo chat, o Registo tem outro, e reenviar o rascunho com
            # o da ingestao desfazia a mudanca. So a publicacao se repete: o
            # `assertPublishable` do COM confere o nome que la esta. Uma leitura
            # que falha levanta, e nada se reenvia (fechado). **So numa oferta
            # `publicado`**: o chat nao muda o nome de outra, e numa em
            # `rascunho` um nome diferente e o Registo atrasado (um upsert do
            # `responder` que falhou), que o reenvio corrige como antes.
            no_registo = self.registo.oferta(
                linha.tenant_id, linha.sku, tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS)
            )
            if (
                no_registo is not None
                and no_registo.estado == ESTADO_PUBLICADO_NO_REGISTO
                and no_registo.nome != self._texto(produto, "nome")
            ):
                self._publicar_no_registo(linha, confirmacao)
                return Resultado(linha)
            # **A recuperacao confere outra vez** (KAM-119, achado 1 da revisao):
            # o COM so publica com uma decisao da versao corrente da politica e
            # da categoria do tenant de agora, e qualquer das duas pode ter
            # mudado desde a primeira tentativa. Sem um `screen` novo, uma
            # recusa do COM repetia-se para sempre sobre uma linha final.
            self._screening_da_publicacao(linha, produto, recuperacao=True)
            self._sincronizar_registo(linha, confirmacao)
            return Resultado(linha)
        if linha.estado != estados.RASCUNHO:
            raise ConfirmacaoRecusada(f"so um rascunho se confirma (estado `{linha.estado}`)")
        if completude.campos_em_falta(produto, completude.perfil_dos_campos(produto)):
            raise ConfirmacaoRecusada("ha campos em falta: o rascunho nao esta completo")
        if linha.categoria_restrita is not None or not linha.sku:
            raise ConfirmacaoRecusada("categoria restrita ou sem sku")
        linha = self._screening_da_publicacao(linha, produto)
        # Confirma-se o que o resumo mostrou, que e **todos** os campos do
        # produto. A sugestao de preco nao e um campo do produto: nao se confirma.
        confirmados = {
            nome: c if nome == SUGESTAO else confirmar_campo(c) for nome, c in linha.campos.items()
        }
        try:
            publicada = self._mudar(
                linha,
                replace(
                    linha,
                    estado=estados.PUBLICADA,
                    campos=confirmados,
                    confirmado_at=confirmacao.em,
                    confirmado_por=confirmacao.actor,
                ),
            )
        except LojaLimitada as erro:
            # KAM-200: a limitacao de T&S em vigor recusa a publicacao na base. E
            # a mesma recusa de dominio das outras: a linha fica em `rascunho`.
            raise ConfirmacaoRecusada("a loja tem uma limitacao de T&S em vigor") from erro
        self._sincronizar_registo(publicada.ingestao, confirmacao)
        return publicada

    def mudar_nome_publicado(
        self, tenant_id: str, ingestao_id: str, texto: str, *, fonte: str = DONO_TEXTO
    ) -> MudancaDeNome:
        """O nome novo de um produto publicado, no Registo (KAM-303, via b do bloco).

        ```text
        1. le o nome                     interpretar("nome", ...): a limpeza da visao
        2. le a oferta do Registo        os termos de agora, e nao os da ingestao
           nao `publicado`               nada se escreve: `fora_do_publicado`
           o mesmo nome                  nada se escreve: `publicado` (repetir e seguro)
        3. screening do nome novo        a entrada do `_screening_da_publicacao`:
                                         o sku, a categoria do tenant, e so o nome
           sem `permitida`               nada se escreve: `recusado` ou `por_confirmar`
        4. o rascunho no Registo         o COM repete o screen; o *trigger* da `0080`
                                         decide se o produto continua publicado
        5. rele a oferta                 `publicado` ou `fora_do_catalogo`
        ```

        **A ingestao nao muda** (e final): a fonte do nome passa a ser o Registo.
        O screening do passo 2 e o que impede que um nome recusado tire o
        produto do catalogo: sem ele, o COM escrevia o nome e a base despublicava.
        Uma falha depois do passo 2 devolve `por_confirmar`, e repetir e seguro:
        o mesmo nome outra vez nao muda nada no COM.
        """
        linha = self._ler(tenant_id, ingestao_id)
        if linha.estado != estados.PUBLICADA or not linha.sku:
            raise ConfirmacaoRecusada(f"so o nome de um publicado muda por aqui (estado `{linha.estado}`)")
        lido = interpretar("nome", texto, fonte)
        nome = lido if isinstance(lido, str) else ""
        if not nome:
            raise ConfirmacaoRecusada("sem nome novo")
        sku = linha.sku
        try:
            antes = self.registo.oferta(tenant_id, sku, tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS))
        except Exception:  # noqa: BLE001 — sem os termos de agora nao se escreve
            return MudancaDeNome(linha, NOME_POR_CONFIRMAR, nome)
        if antes is None:
            # O Registo nao tem a oferta (foi arquivada): nao ha onde mudar o nome.
            return MudancaDeNome(linha, NOME_POR_CONFIRMAR, nome)
        if antes.estado != ESTADO_PUBLICADO_NO_REGISTO:
            # Achado 2 da revisao: so o nome de uma oferta publicada muda por aqui.
            return MudancaDeNome(linha, NOME_FORA_DO_PUBLICADO, nome, oferta=antes)
        if antes.nome == nome:
            # Achado 6: a mesma mensagem outra vez nao repete o screening.
            return MudancaDeNome(linha, NOME_PUBLICADO, nome, oferta=antes)
        try:
            resultado: ResultadoDoScreen | None = self._fora(
                lambda: self.screening.screen(
                    tenant_id, sku, None, (nome,), tecto_s=self._tecto_s(RESERVA_DEPOIS_DO_SCREENING_MS)
                )
            )
        except Exception:  # noqa: BLE001 — falha fechada: nada se escreve
            return MudancaDeNome(linha, NOME_POR_CONFIRMAR, nome)
        if resultado is None or resultado.decisao not in DECISOES:
            return MudancaDeNome(linha, NOME_POR_CONFIRMAR, nome)
        restrita = categoria_restrita(resultado)
        if restrita == SEM_LEITURA:
            return MudancaDeNome(linha, NOME_POR_CONFIRMAR, nome)
        if restrita is not None:
            return MudancaDeNome(linha, NOME_RECUSADO, nome, regra=restrita)
        campos = self._campos_da_oferta(linha, antes, nome, fonte)
        try:
            self.registo.rascunho(tenant_id, sku, campos, tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS))
        except Exception:  # noqa: BLE001 — a releitura diz o que ficou
            pass
        try:
            depois = self.registo.oferta(tenant_id, sku, tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS))
        except Exception:  # noqa: BLE001
            return MudancaDeNome(linha, NOME_POR_CONFIRMAR, nome)
        if depois is None or depois.nome != nome:
            return MudancaDeNome(linha, NOME_POR_CONFIRMAR, nome, oferta=depois)
        desfecho = NOME_PUBLICADO if depois.estado == ESTADO_PUBLICADO_NO_REGISTO else NOME_FORA_DO_CATALOGO
        return MudancaDeNome(linha, desfecho, nome, oferta=depois)

    @staticmethod
    def _campos_da_oferta(linha: Ingestao, oferta: OfertaNoRegisto, nome: str, fonte: str) -> dict[str, Campo]:
        """Os campos do rascunho que muda o nome: o nome novo e os termos de agora do Registo.

        A categoria e a da ingestao (a oferta do painel nao a devolve, e o
        painel nao a muda); o preco e o modo do stock sao os do Registo, que o
        painel pode ter mudado depois da publicacao.
        """
        campos: dict[str, Campo] = {"nome": do_dono(nome, fonte, anterior=linha.campos.get("nome"))}
        categoria = linha.campos.get("categoria")
        if categoria is not None:
            campos["categoria"] = categoria
        campos["preco_tipo"] = do_dono(oferta.preco_tipo, fonte)
        if oferta.preco_minor is not None:
            campos["preco"] = do_dono(oferta.preco_minor, fonte)
        if oferta.stock_modo is not None:
            campos["stock_modo"] = do_dono(oferta.stock_modo, fonte)
        return campos

    def url_interna(self, tenant_id: str, ingestao_id: str) -> str:
        """A URL interna assinada da foto limpa. Outro tenant nao a obtem (ISO-47..50)."""
        linha = self._ler(tenant_id, ingestao_id)
        return self.storage.sign_url(
            Ctx(tenant_id), ObjectRef(key=linha.media_ref, tamanho=0), ttl_seconds=TTL_DA_URL_INTERNA
        )

    # ------------------------------------------------------------ etapas

    def _depois_da_captura(self, linha: Ingestao, limpo: bytes, *, sintetica: bool, verificar_duplicado: bool) -> Resultado:
        # Etapa 2: qualidade, antes de qualquer custo de LLM.
        try:
            analise = analisar(self.descodificador.cinzento(limpo))
        except ImagemIlegivel:
            return self._mudar(linha, replace(linha, estado=estados.REJEITADA_QUALIDADE), motivo=MOTIVO_ILEGIVEL)
        motivo = analise.motivo_de_recusa
        if motivo is not None:
            return self._mudar(linha, replace(linha, estado=estados.REJEITADA_QUALIDADE, phash=analise.phash), motivo=motivo)
        if linha.phash != analise.phash:
            linha = self._mudar(linha, replace(linha, phash=analise.phash)).ingestao
        if verificar_duplicado:
            anterior = self.repositorio.com_phash(linha.tenant_id, analise.phash, linha.id)
            if anterior is not None:
                return Resultado(linha, mesmo_produto_que=anterior.id)
        return self._gate_e_extraccao(linha, sintetica=sintetica)

    def _gate_e_extraccao(self, linha: Ingestao, *, sintetica: bool) -> Resultado:
        # Etapa 3: o *gate*. A imagem que sai e a que esta no STO, relida, e verifica-se outra vez.
        motivo = motivo_do_destino(self.ambiente, self.visao, self.destinos, linha.tenant_id, sintetica=sintetica)
        if motivo is not None:
            return self._bloquear_gate(linha, motivo)
        imagem = self._imagem(linha)
        if tem_metadados(imagem):
            return self._bloquear_gate(linha, MOTIVO_METADADOS)

        # Etapa 4: extraccao.
        linha = self._mudar(linha, replace(linha, estado=estados.EM_EXTRACCAO)).ingestao
        custo = Decimal(0)
        try:
            # Fora da ligacao, com o que sobra do prazo menos o que o screening,
            # o Registo e as escritas precisam (KAM-244).
            tenant = linha.tenant_id
            resposta = self._fora(
                lambda: self.visao.extrair(tenant, imagem, tecto_s=self._tecto_s(RESERVA_DEPOIS_DA_VISAO_MS))
            )
            custo = resposta.custo_usd
            extraccao = ler_resposta_da_visao(resposta.texto)
        except ErroDaVisao as erro:
            custo = erro.custo_usd
            extraccao = None
        except ExtraccaoInvalida:
            extraccao = None
        except Exception:  # noqa: BLE001 — um `TimeoutError` nao prende a linha
            # Qualquer outra falha da porta segue como «sem extraccao», e nao
            # deixa a linha presa em `em_extraccao` (achado da revisao
            # adversarial). O custo, se o houve, nao se sabe.
            extraccao = None
        if extraccao is None:
            # Sem extraccao, pergunta-se tudo ao dono: a foto continua a servir.
            return self._screening_e_completude(linha, {}, preco_sugerido=FOTO_POR_LER, custo=custo)

        # Etapa 5: normalizacao PT-AO.
        normalizada = normalizar(extraccao, self.lexico(linha.tenant_id))
        return self._screening_e_completude(
            linha,
            dict(normalizada.campos),
            preco_sugerido=marca_da_etiqueta(normalizada.preco_etiqueta),
            custo=custo,
        )

    def _screening_e_completude(
        self,
        linha: Ingestao,
        campos: Mapping[str, Campo],
        *,
        preco_sugerido: str | None,
        custo: Decimal,
        nome_aprovado: bool = False,
    ) -> Resultado:
        # Etapa 6: screening. Qualquer falha e restritiva. Fora da ligacao, com o
        # que sobra do prazo menos o Registo e as escritas (KAM-244).
        categoria, textos = self._texto(campos, "categoria") or "", textos_do_screening(campos)
        try:
            resultado: ResultadoDoScreen | None = None if not textos else self._fora(
                lambda: self.screening.screen(
                    linha.tenant_id,
                    linha.id,
                    categoria,
                    textos,
                    tecto_s=self._tecto_s(RESERVA_DEPOIS_DO_SCREENING_MS),
                )
            )
        except Exception:  # noqa: BLE001 — falha fechada
            resultado = None
        # KAM-526: uma foto de que a visao nao leu nada ainda nao tem o que classificar, e o COM recusa um pedido
        # sem textos: a ingestao ficava bloqueada para sempre, em vez de se perguntar tudo ao dono. O nome dele
        # classifica-se quando chega (`responder`), e outra vez antes de publicar.
        restrita = categoria_restrita(resultado) if textos else None
        if nome_aprovado and resultado is not None and resultado.decisao == "condicional":
            restrita = None
        campos_com_sugestao = dict(campos)
        if preco_sugerido is not None:
            campos_com_sugestao[SUGESTAO] = Campo(valor=preco_sugerido, confianca=Decimal(0), fonte="ia_visao")
        nova = replace(linha, campos=campos_com_sugestao, custo_llm_usd=linha.custo_llm_usd + custo)
        if restrita is not None:
            return self._mudar(linha, replace(nova, estado=estados.BLOQUEADA_CATEGORIA, categoria_restrita=restrita))
        nova = replace(nova, categoria_restrita=None)
        return self._completude(linha, nova.campos, preco_sugerido=self._preco_sugerido(nova), base=nova)

    def _completude(
        self,
        linha: Ingestao,
        campos: Mapping[str, Campo],
        *,
        preco_sugerido: str | None,
        base: Ingestao | None = None,
    ) -> Resultado:
        # Etapa 7: completude e perguntas.
        nova = replace(base or linha, campos=dict(campos))
        produto = {n: c for n, c in campos.items() if n != SUGESTAO}
        perfil = completude.perfil_dos_campos(produto)
        falta = completude.campos_em_falta(produto, perfil)
        perguntas = completude.proximas_perguntas(
            produto, perfil, nova.perguntas_feitas, preco_sugerido=_preco_legivel(preco_sugerido)
        )
        if falta:
            motivo = None if perguntas else MOTIVO_LIMITE_DE_PERGUNTAS
            alvo = replace(
                nova,
                estado=estados.A_PERGUNTAR,
                campos_em_falta=falta,
                perguntas_feitas=nova.perguntas_feitas + len(perguntas),
            )
            return self._mudar(linha, alvo, perguntas=perguntas, motivo=motivo)

        # Etapa 8: rascunho, inactivo no Registo.
        # **Grava-se primeiro**: o Registo so recebe o rascunho de uma escrita
        # que ganhou a versao, e uma que a perdeu nao lhe toca. O `sku` e o da
        # ingestao, sempre o mesmo: uma correccao reescreve o mesmo rascunho.
        sku = nova.sku or f"cat-{nova.id.replace('-', '')[:16]}"
        texto = resumo(produto)
        alvo = replace(nova, estado=estados.RASCUNHO, campos_em_falta=(), sku=sku)
        resultado = self._mudar(linha, alvo, resumo=texto, versao_texto=versao_do_texto(texto))
        self.registo.rascunho(nova.tenant_id, sku, produto, tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS))
        return resultado

    # ------------------------------------------------------------ apoio

    def _screening_da_publicacao(
        self, linha: Ingestao, produto: Mapping[str, Campo], *, recuperacao: bool = False
    ) -> Ingestao:
        """O `screen` do KAM-088 sobre **o que vai ser publicado** (KAM-119).

        O da etapa 6 decide sobre a ingestao (`sujeito_ref` = o `id` dela, os
        cinco campos do `CAMPOS_DO_SCREENING`), e e conselho: diz cedo ao dono
        que a categoria nao passa. **O que decide a publicacao e este.** O
        sujeito e o `sku` que o Registo publica, a categoria e a do tenant
        (`None`), e os textos sao so o `nome` — a mesma entrada que a
        re-analise do KAM-088 le de um produto publicado (`SQL_POR_REANALISAR`),
        e a mesma que o `assertPublishable` do COM confere antes de publicar.
        Assim o `conteudo_sha256` da decisao gravada e o do conteudo publicado,
        e nao outro.

        Uma decisao restritiva leva a ingestao a `bloqueada_categoria`, com a
        regra; uma porta que falha, ou um classificador que nao responde, recusa **sem** mudar nada, e a mesma
        confirmacao tenta outra vez. Na `recuperacao` (a linha ja e `publicada`,
        que e final) uma decisao restritiva recusa sem transicao.
        """
        nome = self._texto(produto, "nome")
        if not nome or not linha.sku:
            raise ConfirmacaoRecusada("sem nome ou sem sku")
        sku = linha.sku
        try:
            resultado: ResultadoDoScreen | None = self._fora(
                lambda: self.screening.screen(
                    linha.tenant_id, sku, None, (nome,), tecto_s=self._tecto_s(RESERVA_DEPOIS_DO_SCREENING_MS)
                )
            )
        except Exception:  # noqa: BLE001 — falha fechada, sem mudar o estado
            raise PublicacaoRecusada(MOTIVO_SCREENING_INDISPONIVEL) from None
        if resultado is None or resultado.decisao not in DECISOES:
            raise PublicacaoRecusada(MOTIVO_SCREENING_INDISPONIVEL)
        restrita = categoria_restrita(resultado)
        if restrita is None:
            return linha
        if restrita == SEM_LEITURA:
            # Ninguem leu o nome: o rascunho fica, e o mesmo botao serve daqui a pouco (KAM-500).
            raise PublicacaoRecusada(MOTIVO_SCREENING_INDISPONIVEL)
        if not recuperacao:
            if resultado.decisao == "condicional":
                # Uma pessoa vai ver o nome que o Registo tiver (KAM-503). Se o rascunho la nao
                # chegou, vai agora; sem Registo nada muda, e o mesmo botao tenta outra vez.
                try:
                    self.registo.rascunho(
                        linha.tenant_id, sku, produto, tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS)
                    )
                except Exception:  # noqa: BLE001 — falha fechada, sem mudar o estado
                    raise PublicacaoRecusada(MOTIVO_SCREENING_INDISPONIVEL) from None
            self._mudar(linha, replace(linha, estado=estados.BLOQUEADA_CATEGORIA, categoria_restrita=restrita))
        raise PublicacaoRecusada(MOTIVO_CATEGORIA, restrita)

    def _mudar(self, lido: Ingestao, nova: Ingestao, **resultado: object) -> Resultado:
        gravada = self.repositorio.gravar(lido, nova)
        return Resultado(gravada, **resultado)  # type: ignore[arg-type]

    def _sincronizar_registo(self, linha: Ingestao, confirmacao: ConfirmacaoDoDono) -> None:
        """O rascunho confirmado e a publicacao no Registo. Idempotente pelo `sku`."""
        if not linha.sku:
            raise ConfirmacaoRecusada("sem sku")
        produto = {n: c for n, c in linha.campos.items() if n != SUGESTAO}
        self.registo.rascunho(linha.tenant_id, linha.sku, produto, tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS))
        self._publicar_no_registo(linha, confirmacao)

    def _publicar_no_registo(self, linha: Ingestao, confirmacao: ConfirmacaoDoDono) -> None:
        """A publicacao no Registo, sem o rascunho (KAM-303: a recuperacao de um nome mudado)."""
        if not linha.sku:
            raise ConfirmacaoRecusada("sem sku")
        produto = {n: c for n, c in linha.campos.items() if n != SUGESTAO}
        # KAM-231: a quantidade que o dono deu vai ao Registo **com** a
        # publicacao, e nao fica so na ingestao e no resumo. So quando a ha: um
        # produto sem quantidade (stock por confirmar, ilimitado) publica sem ela.
        stock = produto.get("stock")
        quantidade = stock.valor if stock is not None and isinstance(stock.valor, str) else None
        if quantidade is not None and quantidade.isdigit():
            self.registo.publicar(
                linha.tenant_id,
                linha.sku,
                confirmacao,
                stock=int(quantidade),
                tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS),
            )
        else:
            self.registo.publicar(
                linha.tenant_id, linha.sku, confirmacao, tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS)
            )
        if self.ficha:
            self._fora(lambda: self._ficha_no_registo(linha.tenant_id, linha.sku or "", produto))
        if self.copia_da_foto is not None and foto_vai_ao_cliente(linha):
            self._fora(lambda: self._foto_no_registo(linha, confirmacao))

    def _foto_no_registo(self, linha: Ingestao, confirmacao: ConfirmacaoDoDono) -> None:
        """A fotografia que o cliente ve (KAM-362): a copia no STO, e a chave dela na oferta.

        Como a ficha, e um extra de um produto ja publicado: uma falha nao desfaz a publicacao, e o mesmo botao
        repete-a. A chave deriva da da ingestao, e repetir escreve por cima sem deixar ficheiros soltos.

        **O dono nao espera pelo armazenamento** mais do que `TECTO_DA_FOTO_S`: vem depois da ficha, e fora da *thread* do
        turno. Uma copia que acabe tarde fica no STO sem ninguem a apontar, e o mesmo botao usa-a.
        """
        resta = self._tecto_s(RESERVA_DAS_ESCRITAS_MS)
        copia = _COPIAS.submit(self._copiar_a_foto, linha)
        try:
            chave = copia.result(timeout=TECTO_DA_FOTO_S if resta is None else max(0.0, min(resta, TECTO_DA_FOTO_S)))
            self.registo.publicar(
                linha.tenant_id,
                linha.sku or "",
                confirmacao,
                foto_ref=chave,
                tecto_s=self._tecto_s(RESERVA_DAS_ESCRITAS_MS),
            )
        except Exception as erro:  # noqa: BLE001 — ver acima
            copia.cancel()
            self.foto_falhou(linha.tenant_id, type(erro).__name__)

    def _copiar_a_foto(self, linha: Ingestao) -> str:
        assert self.copia_da_foto is not None
        chave = chave_da_foto_do_produto(linha.media_ref)
        self.storage.put(
            Ctx(linha.tenant_id),
            chave,
            self.copia_da_foto(self._imagem(linha)),
            ObjectMeta(
                content_type="image/jpeg",
                classe=CLASSE_DA_FOTO_DO_PRODUTO,
                retain_until=self.agora() + RETENCAO_DA_FOTO_DO_PRODUTO,
            ),
        )
        return chave

    def _ficha_no_registo(self, tenant_id: str, sku: str, produto: Mapping[str, Campo]) -> None:
        """A ficha e um extra de um produto ja publicado: sem ela ele vende-se na mesma.

        Uma falha (o texto recusado, o COM em baixo, sem tempo) nao desfaz a publicacao nem
        se diz ao dono, que a escreve no painel. Fora da ligacao: o COM chama o classificador.
        O rasto fica no registo do COM (`ficha_da_importacao`).
        """
        resta = self._tecto_s(RESERVA_DAS_ESCRITAS_MS)
        try:
            self.registo.ficha(
                tenant_id, sku, produto, tecto_s=TECTO_DA_FICHA_S if resta is None else min(resta, TECTO_DA_FICHA_S)
            )
        except Exception:  # noqa: BLE001 — ver acima
            return

    def _tecto_s(self, reserva_ms: int) -> float | None:
        """O que sobra do prazo a uma etapa, menos o que as seguintes precisam (KAM-244).

        `None` sem prazo: a porta usa o seu tecto. Pode ser zero ou negativo, e
        entao a porta nao chama e levanta, e o pipeline segue pelo caminho da
        falha dela, que ja existe em cada etapa.
        """
        if self.prazo is None:
            return None
        return self.prazo - self.relogio() - reserva_ms / 1000

    def _fora(self, trabalho: Callable[[], _T]) -> _T:
        """`trabalho` sem segurar a ligacao da base (KAM-244). So para rede."""
        return self.fora_da_ligacao(trabalho)  # type: ignore[no-any-return]

    def _sem_escrever(self, linha: Ingestao) -> Resultado:
        """O estado de agora, sem gravar nada: a resposta a uma mensagem repetida."""
        produto = {n: c for n, c in linha.campos.items() if n != SUGESTAO}
        if linha.estado == estados.RASCUNHO:
            texto = resumo(produto)
            return Resultado(linha, resumo=texto, versao_texto=versao_do_texto(texto))
        return Resultado(linha)

    def _bloquear_gate(self, linha: Ingestao, motivo: str) -> Resultado:
        if linha.estado == estados.BLOQUEADA_GATE:
            return Resultado(linha, motivo=motivo)
        return self._mudar(linha, replace(linha, estado=estados.BLOQUEADA_GATE), motivo=motivo)

    def _ler(self, tenant_id: str, ingestao_id: str) -> Ingestao:
        linha = self.repositorio.ler(tenant_id, ingestao_id)
        if linha is None:
            raise IngestaoInexistente("nao ha essa ingestao neste tenant")
        return linha

    def _imagem(self, linha: Ingestao) -> bytes:
        return b"".join(self.storage.get(Ctx(linha.tenant_id), ObjectRef(key=linha.media_ref, tamanho=0)))

    @staticmethod
    def _texto(campos: Mapping[str, Campo], nome: str) -> str | None:
        c = campos.get(nome)
        return c.valor if c is not None and isinstance(c.valor, str) else None

    @staticmethod
    def _preco_sugerido(linha: Ingestao) -> str | None:
        c = linha.campos.get(SUGESTAO)
        return c.valor if c is not None and isinstance(c.valor, str) else None


def motivo_do_destino(
    ambiente: str, visao: ExtractorDeVisao, destinos: PortaDeDestinos, tenant_id: str, *, sintetica: bool
) -> str | None:
    """Porque e que uma imagem desta loja nao pode ir a visao, ou `None`. Fora de `prod`, so imagens sinteticas."""
    if ambiente != AMBIENTE_PROD and not sintetica:
        return MOTIVO_SO_SINTETICAS
    fornecedores = tuple(visao.fornecedores)
    if not fornecedores:
        return MOTIVO_SEM_DESTINO
    try:
        for fornecedor in fornecedores:
            destinos.autorizar(tenant_id, fornecedor, FINALIDADE_VISAO)
    except Exception:  # noqa: BLE001 — falha fechada: qualquer erro e «nao autorizado»
        return MOTIVO_SEM_DESTINO
    return None


def marca_da_etiqueta(etiqueta: str | None) -> str:
    """O que a etiqueta da foto diz do preco: os centimos, que nao se leu, ou que nao ha nenhum (KAM-362)."""
    sugestao = ler_preco(etiqueta) if etiqueta else None
    return str(sugestao.minor) if sugestao else ETIQUETA_POR_LER if etiqueta else FOTO_SEM_PRECO


def textos_do_screening(campos: Mapping[str, Campo]) -> tuple[str, ...]:
    """Os textos que dizem o que o produto e, dos `CAMPOS_DO_SCREENING`."""
    textos: list[str] = []
    for nome in CAMPOS_DO_SCREENING:
        c = campos.get(nome)
        if c is not None:
            textos.extend(c.valor if isinstance(c.valor, tuple) else (c.valor,))
    return tuple(textos)


def foto_vai_ao_cliente(linha: Ingestao) -> bool:
    """Se a visao leu a foto e nao viu nela preco nenhum (KAM-362).

    A etiqueta ficava a vista do cliente a dizer um preco que o dono pode ter mudado, e o preco vem do Registo (ADR-007).
    """
    marca = linha.campos.get(SUGESTAO)
    return marca is not None and marca.valor == FOTO_SEM_PRECO


def chave_da_foto_do_produto(media_ref: str) -> str:
    """A chave da copia que o cliente ve, a partir da da foto do dono: o mesmo id, noutra classe (KAM-362)."""
    partes = media_ref.split("/")
    if len(partes) != 6 or partes[2] != CLASSE_STO:
        raise ValueError("a foto do dono nao tem a chave da classe dela")
    return "/".join((*partes[:2], CLASSE_DA_FOTO_DO_PRODUTO, *partes[3:]))


def _preco_legivel(minor: str | None) -> str | None:
    return _kz(minor) if minor and minor.isdigit() else None
