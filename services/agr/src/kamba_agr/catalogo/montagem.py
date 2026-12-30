"""A montagem do pipeline do KAM-049 no AGR (KAM-119), e as portas que ainda nao tem adaptador.

## O que se liga aqui, e o que fica por ligar

O `ServicoDeIngestao` pede nove portas, todas obrigatorias. Este ticket liga
as que tem com quem falar:

| Porta | Aqui |
|---|---|
| `Repositorio` | `RepositorioDbapi` sobre a ligacao da ToolLayer (`kamba_app`, RLS `FORCE`) |
| `PortaDeScreening` | `ScreeningPeloCom` com o sujeito `produto` (`tls/screening.py`) |
| `PortaDoRegisto` | `RegistoPeloCom` (`tls/registo_com.py`) |
| `FonteDeMedia` | **por ligar** — o MED do KAM-020 nao esta montado em servico nenhum, e o `agent_invocation` nao leva a media |
| `Descodificador` | o `DescodificadorPillow` (KAM-231, `catalogo/descodificador.py`), que o processo passa; a omissao daqui continua a por ligar |
| `ExtractorDeVisao` | **por ligar** — o adaptador do alias `kamba-vision` pelo *gateway* |

As por ligar **levantam**, e o pipeline trata isso como falha fechada: uma
foto que chegue nao vira rascunho, e o dono e avisado. O credor e o ticket da
entrada real da foto, nomeado no bloco do KAM-119.

## A porta da foto (`ImageEnhancePort`, *proposta*)

O criterio 8 do bloco: depois do rascunho, com o entitlement `foto` activo,
oferece-se «melhorar foto» (KAM-120). A porta e uma pergunta so —
`disponivel(tenant)` — e o adaptador nulo diz que nao, sem erro. O trabalho em
si e o `enhance_image` do `kamba_core.foto`, que o dono pede pelo canal quando
o KAM-120 o ligar.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Protocol, runtime_checkable

from kamba_core.catalogo.imagem import Descodificador, ImagemIlegivel, Matriz
from kamba_core.catalogo.pipeline import (
    AMBIENTE_PROD,
    ErroDaVisao,
    ExtractorDeVisao,
    FonteDeMedia,
    PortaDeDestinos,
    PortaDoRegisto,
    RespostaDaVisao,
    ServicoDeIngestao,
)
from kamba_core.catalogo.repositorio import Repositorio, RepositorioDbapi
from kamba_core.catalogo.screening import PortaDeScreening
from kamba_core.idx.normalizacao import Lexico
from kamba_core.storage.port import StorageProvider

#: O credor da entrada real da foto (fonte, descodificador e visao). Ver o bloco.
CREDOR_DA_FOTO: Final = "KAM-231"


class FotoPorLigarError(RuntimeError):
    """Uma porta da entrada da foto que ainda nao tem adaptador."""


class FontePorLigar:
    """A `FonteDeMedia` enquanto o MED nao esta montado. **Levanta sempre.**"""

    def descarregar(self, tenant_id: str, media_id: str) -> bytes:
        raise FotoPorLigarError(f"a fonte de media do canal nao esta ligada (credor {CREDOR_DA_FOTO})")


class DescodificadorPorLigar:
    """O `Descodificador` enquanto nao ha biblioteca de imagem. Toda a imagem e ilegivel."""

    def cinzento(self, corpo: bytes) -> Matriz:
        raise ImagemIlegivel(f"sem descodificador de imagem (credor {CREDOR_DA_FOTO})")


@dataclass(frozen=True)
class VisaoPorLigar:
    """O `ExtractorDeVisao` sem adaptador: sem fornecedores, e o *gate* bloqueia antes."""

    fornecedores: tuple[str, ...] = ()

    def extrair(self, tenant_id: str, imagem: bytes, *, tecto_s: float | None = None) -> RespostaDaVisao:
        raise ErroDaVisao(f"sem adaptador de visao (credor {CREDOR_DA_FOTO})")


class StoragePorLigar:
    """O STO da ingestao sem adaptador. So a foto o usa, e a fonte ja levantou antes."""

    def __getattr__(self, nome: str) -> Any:
        raise FotoPorLigarError(f"o armazenamento da foto nao esta ligado (credor {CREDOR_DA_FOTO})")


class DestinosPorLigar:
    """A porta de destinos sem adaptador: **nada** esta autorizado."""

    def autorizar(self, tenant_id: str, fornecedor: str, finalidade: str) -> None:
        raise PermissionError("destino nao autorizado")


def _lexico_vazio(tenant_id: str) -> Lexico:
    """Sem termos: a marca e a unidade ficam como vieram. So a extraccao o le, e
    a extraccao precisa da visao, que esta por ligar."""
    return Lexico(tenant_id=tenant_id)


@runtime_checkable
class ImageEnhancePort(Protocol):
    """A oferta de «melhorar foto» do KAM-120, depois do rascunho (*proposta*)."""

    def disponivel(self, tenant_id: str) -> bool: ...


class EnhanceNulo:
    """Sem o modulo `foto`: nunca ha oferta, e o fluxo segue sem erro."""

    def disponivel(self, tenant_id: str) -> bool:
        return False


#: O modulo que abre a oferta de «melhorar foto» (`kamba_core.modulos.uso`).
MODULO_DA_FOTO: Final = "foto"


@dataclass(frozen=True)
class EnhancePorEntitlement:
    """A oferta de «melhorar foto» com o entitlement `foto` activo (KAM-231, criterio 4).

    `ler` e o `LeitorDeEntitlements.ler` do processo: `(tenant, modulo) ->
    Entitlement`, sob o `app.tenant_id` do tenant. **Falha fechada e calada**:
    uma leitura que levante e «sem oferta», e o resumo segue sem erro — a oferta
    e um extra, e nao vale um turno falhado. O trabalho de melhorar e o
    `enhance_image` do KAM-120, pedido pelo dono depois da oferta.
    """

    ler: Callable[[str, str], Any]
    #: KAM-127: o `foto` abatido no `registry/modulos_entrada.yaml`. Sem oferta
    #: a ninguem, e sem ler o entitlement.
    desligado: bool = False

    def disponivel(self, tenant_id: str) -> bool:
        if self.desligado:
            return False
        try:
            return bool(self.ler(tenant_id, MODULO_DA_FOTO).ativo)
        except Exception:  # noqa: BLE001 — na duvida, sem oferta
            return False


class _NaoFecha:
    """A ligacao da ToolLayer emprestada ao `RepositorioDbapi`, que fecha a sua.

    O repositorio do KAM-049 abre e fecha uma ligacao por chamada; a da ToolLayer
    e da vaga dela e volta a fila depois do turno. O `close` aqui e nada.

    O `__weakref__` e do `tenant_guard`, que regista a ligacao em uso numa
    `WeakSet` (apanhado no gate 8). Regista o **involucro**, e nao a tomada: a
    exclusividade vale entre transaccoes deste repositorio, e o executor nunca
    abre uma transaccao na tomada crua enquanto uma destas esta aberta — cada
    operacao do repositorio e uma transaccao inteira.
    """

    __slots__ = ("_ligacao", "__weakref__")

    def __init__(self, ligacao: Any) -> None:
        self._ligacao = ligacao

    def close(self) -> None:
        return None

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._ligacao, nome)


class TomadaDaInvocacao:
    """A ligacao **corrente** de uma invocacao, que o pipeline larga e retoma (KAM-244).

    O pipeline do KAM-049 corre a visao e o screening fora da ligacao
    (`ServicoDeIngestao.fora_da_ligacao`), e a ToolLayer pode devolver-lhe
    **outra** quando a retoma (`Pedido.sem_tomada`, KAM-230): a largada ja pode
    estar noutra invocacao. Este objecto e a ligacao que o repositorio, a fonte
    e o executor usam: cada operacao le o `ligacao` de agora, e nunca a do
    inicio. O `close` e nada, pela razao do `_NaoFecha`.

    Sem `largar` (um `Pedido` feito a mao, ou fora de um `invoke`), o trabalho
    corre com a ligacao, e ela nao muda.
    """

    __slots__ = ("ligacao", "_largar", "__weakref__")

    def __init__(
        self, ligacao: Any, largar: Callable[[Callable[[], Any]], tuple[Any, Any]] | None = None
    ) -> None:
        self.ligacao = ligacao
        self._largar = largar

    def fora_da_ligacao(self, trabalho: Callable[[], Any]) -> Any:
        """Corre `trabalho` sem a ligacao e fica com a retomada, **tambem quando ele levanta**.

        A ToolLayer retoma uma vaga no `finally` e volta a levantar, e o pipeline
        do KAM-049 apanha a falha da visao e do screening de proposito (falha
        fechada) e escreve a seguir. Se a excepcao passasse por cima desta
        atribuicao, a escrita ia pela ligacao **largada**, ja na fila e talvez
        noutra invocacao (achado 1 da revisao adversarial do KAM-244). Por isso
        a excepcao viaja como valor ate a ligacao estar guardada.
        """
        if self._largar is None:
            return trabalho()

        def protegido() -> tuple[bool, Any]:
            try:
                return True, trabalho()
            except Exception as erro:  # noqa: BLE001 — volta a subir abaixo
                return False, erro

        (correu, valor), self.ligacao = self._largar(protegido)
        if not correu:
            raise valor
        return valor

    def close(self) -> None:
        return None

    def __getattr__(self, nome: str) -> Any:
        return getattr(self.ligacao, nome)


def repositorio_sobre(ligacao: Any) -> Repositorio:
    """O `RepositorioDbapi` sobre a ligacao de uma invocacao, sem a fechar."""
    emprestada = _NaoFecha(ligacao)
    return RepositorioDbapi(lambda: emprestada)


@dataclass(frozen=True)
class PortasDoCatalogo:
    """As portas do pipeline que nao dependem da invocacao, e as duas do modulo.

    `sintetica` e a declaracao do KAM-049 de que as fotos sao sinteticas: **so
    quem compoe o processo a da**, e so fora de `prod` vale (o pipeline ignora-a
    em `prod`). Nenhum argumento de tool a expoe ao modelo.
    """

    screening: PortaDeScreening
    registo: PortaDoRegisto
    ambiente: str = AMBIENTE_PROD
    fonte: FonteDeMedia = field(default_factory=FontePorLigar)
    #: KAM-231. A fonte **por invocacao**, sobre a ligacao dela: a `FonteDoMed`
    #: le a `media_assets` no tenant da invocacao (`catalogo/fonte.py`). Com
    #: ela, o `fonte` acima nao se usa.
    fonte_sobre: Callable[[Any], FonteDeMedia] | None = None
    storage: StorageProvider = field(default_factory=StoragePorLigar)  # type: ignore[assignment]
    descodificador: Descodificador = field(default_factory=DescodificadorPorLigar)
    destinos: PortaDeDestinos = field(default_factory=DestinosPorLigar)
    visao: ExtractorDeVisao = field(default_factory=VisaoPorLigar)
    lexico: Callable[[str], Lexico] = _lexico_vazio
    enhance: ImageEnhancePort = field(default_factory=EnhanceNulo)
    sintetica: bool = False
    #: KAM-388: publicar leva a ficha ao Registo. So com a `KAMBA_FICHA_DO_PRODUTO` ligada.
    ficha: bool = False
    #: KAM-362: a copia da fotografia que o cliente ve. So com a `KAMBA_FOTO_DO_PRODUTO` ligada.
    copia_da_foto: Callable[[bytes], bytes] | None = None
    foto_falhou: Callable[[str, str], None] = field(default=lambda _tenant, _erro: None)
    repositorio: Callable[[Any], Repositorio] = repositorio_sobre
    agora: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    def servico(self, ligacao: Any, *, prazo: float | None = None) -> ServicoDeIngestao:
        """O pipeline para uma invocacao: o repositorio sobre a ligacao dela.

        Com uma `TomadaDaInvocacao` (KAM-244), a visao e o screening correm fora
        da ligacao, e o repositorio e a fonte leem a de agora. O `prazo` e o
        `Pedido.prazo`: cada etapa lenta recebe o que sobra dele.
        """
        extra: dict[str, Any] = {}
        if isinstance(ligacao, TomadaDaInvocacao):
            extra["fora_da_ligacao"] = ligacao.fora_da_ligacao
        return ServicoDeIngestao(
            prazo=prazo,
            ficha=self.ficha,
            copia_da_foto=self.copia_da_foto,
            foto_falhou=self.foto_falhou,
            **extra,
            repositorio=self.repositorio(ligacao),
            fonte=self.fonte if self.fonte_sobre is None else self.fonte_sobre(ligacao),
            storage=self.storage,
            descodificador=self.descodificador,
            destinos=self.destinos,
            visao=self.visao,
            lexico=self.lexico,
            screening=self.screening,
            registo=self.registo,
            ambiente=self.ambiente,
            agora=self.agora,
        )


__all__ = [
    "CREDOR_DA_FOTO",
    "DescodificadorPorLigar",
    "DestinosPorLigar",
    "EnhanceNulo",
    "EnhancePorEntitlement",
    "MODULO_DA_FOTO",
    "FontePorLigar",
    "FotoPorLigarError",
    "ImageEnhancePort",
    "PortasDoCatalogo",
    "StoragePorLigar",
    "TomadaDaInvocacao",
    "VisaoPorLigar",
    "repositorio_sobre",
]
