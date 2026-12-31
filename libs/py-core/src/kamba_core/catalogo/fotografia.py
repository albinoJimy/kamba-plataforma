"""A fotografia nova de um produto que ja existe (KAM-614): confere-se como a da ingestao, e copia-se.

As regras sao as do KAM-049 e do KAM-362, pelas mesmas funcoes do `pipeline`: sem metadados, com qualidade, com o
destino autorizado, sem preco escrito, e com o que se ve nela dentro do que a loja pode vender. Nao ha ingestao nem
produto novo, e nada do que a visao le chega ao Registo.

**A imagem do dono nao se guarda.** So fica a copia que o cliente ve, e so depois de tudo o resto passar. E a copia que a
visao le: o que se confere e o que sai.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final

from ..storage.chave import nova_chave
from ..storage.port import Ctx, ObjectMeta, StorageProvider
from .exif import FormatoNaoSuportado, ImagemInvalida, limpar_metadados
from .extraccao import ler_resposta_da_visao
from .imagem import Descodificador, ImagemIlegivel, analisar
from ..idx.normalizacao import Lexico
from .normalizacao import normalizar
from .pipeline import (
    CLASSE_DA_FOTO_DO_PRODUTO,
    FOTO_POR_LER,
    FOTO_SEM_PRECO,
    MOTIVO_CATEGORIA,
    MOTIVO_FORMATO,
    MOTIVO_ILEGIVEL,
    MOTIVO_SCREENING_INDISPONIVEL,
    MOTIVO_SEM_DESTINO,
    RETENCAO_DA_FOTO_DO_PRODUTO,
    ExtractorDeVisao,
    PortaDeDestinos,
    marca_da_etiqueta,
    motivo_do_destino,
    textos_do_screening,
)
from .screening import SCREENING_INDISPONIVEL, SEM_LEITURA, PortaDeScreening, categoria_restrita

#: A imagem tem um preco escrito, lido ou por ler. Os outros motivos sao os do `pipeline`.
MOTIVO_COM_PRECO: Final = "com_preco"
#: O armazenamento nao guardou a copia.
MOTIVO_SEM_ARMAZENAMENTO: Final = "sem_armazenamento"

#: Uma imagem de cada vez no processo: descodificar uma foto grande gasta dezenas de MB. Fila propria: a da ingestao so
#: espera segundos, e uma imagem lenta de uma loja tirava a fotografia ao produto que outra estivesse a publicar.
_CONFERENCIAS: Final = ThreadPoolExecutor(max_workers=1, thread_name_prefix="foto-do-painel")

#: *Proposta*. O tempo de cada etapa lenta: quem espera e o dono, com a pagina aberta.
TECTO_DA_VISAO_S: Final = 15.0
TECTO_DO_SCREENING_S: Final = 8.0


class FotoRecusada(ValueError):
    """Esta imagem nao serve, e repetir a mesma da o mesmo."""

    def __init__(self, motivo: str) -> None:
        super().__init__(motivo)
        self.motivo = motivo


class FotoPorConferir(RuntimeError):
    """Nao se conseguiu conferir ou guardar. A mesma imagem pode servir daqui a pouco."""

    def __init__(self, motivo: str) -> None:
        super().__init__(motivo)
        self.motivo = motivo


@dataclass(frozen=True)
class FotografiaDoProduto:
    """Confere a imagem que o dono enviou e guarda a copia que o cliente ve."""

    storage: StorageProvider
    descodificador: Descodificador
    destinos: PortaDeDestinos
    visao: ExtractorDeVisao
    lexico: Callable[[str], Lexico]
    screening: PortaDeScreening
    ambiente: str
    copia_da_foto: Callable[[bytes], bytes]
    #: `(loja, sku, regra)`: se uma pessoa aprovou o nome deste produto apesar da mesma regra (KAM-503).
    aprovada: Callable[[str, str, str], bool] = lambda _tenant, _sku, _regra: False
    agora: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    def preparar(self, tenant_id: str, corpo: bytes, envio: str, sku: str, *, sintetica: bool = False) -> str:
        """A chave da copia guardada, ou `FotoRecusada`, ou `FotoPorConferir`.

        `envio` e o UUID deste envio, e e ele que acaba a chave: o mesmo pedido repetido escreve por cima, e outro
        envio da mesma imagem tem outra chave.
        """
        try:
            limpo = limpar_metadados(corpo)
        except (FormatoNaoSuportado, ImagemInvalida):
            raise FotoRecusada(MOTIVO_FORMATO) from None
        try:
            # Antes da visao, que se paga.
            analise = _CONFERENCIAS.submit(lambda: analisar(self.descodificador.cinzento(limpo))).result()
            if analise.motivo_de_recusa is not None:
                raise FotoRecusada(analise.motivo_de_recusa)
            # Do `corpo`, e nao do `limpo`: a rotacao vem nos metadados, e sem ela uma foto ao alto saia deitada.
            copia = limpar_metadados(_CONFERENCIAS.submit(self.copia_da_foto, corpo).result())
        except (ImagemIlegivel, FormatoNaoSuportado, ImagemInvalida):
            raise FotoRecusada(MOTIVO_ILEGIVEL) from None
        self._conferir(tenant_id, copia, envio, sku, sintetica=sintetica)

        agora = self.agora()
        chave = nova_chave(Ctx(tenant_id), CLASSE_DA_FOTO_DO_PRODUTO, agora).rsplit("/", 1)[0] + "/" + envio
        try:
            self.storage.put(
                Ctx(tenant_id),
                chave,
                copia,
                ObjectMeta(
                    content_type="image/jpeg",
                    classe=CLASSE_DA_FOTO_DO_PRODUTO,
                    retain_until=agora + RETENCAO_DA_FOTO_DO_PRODUTO,
                ),
            )
        except Exception:  # noqa: BLE001 — a mensagem pode levar a chave
            raise FotoPorConferir(MOTIVO_SEM_ARMAZENAMENTO) from None
        return chave

    def _conferir(self, tenant_id: str, copia: bytes, envio: str, sku: str, *, sintetica: bool) -> None:
        motivo = motivo_do_destino(self.ambiente, self.visao, self.destinos, tenant_id, sintetica=sintetica)
        if motivo == MOTIVO_SEM_DESTINO:
            raise FotoPorConferir(motivo)
        if motivo is not None:
            raise FotoRecusada(motivo)
        try:
            resposta = self.visao.extrair(tenant_id, copia, tecto_s=TECTO_DA_VISAO_S)
            normalizada = normalizar(ler_resposta_da_visao(resposta.texto), self.lexico(tenant_id))
        except Exception:  # noqa: BLE001 — ninguem a leu, e por isso nao se sabe se tem um preco
            raise FotoPorConferir(FOTO_POR_LER) from None
        if marca_da_etiqueta(normalizada.preco_etiqueta) != FOTO_SEM_PRECO:
            raise FotoRecusada(MOTIVO_COM_PRECO)

        # O que se ve tem de ser vendavel, como na ingestao: senao bastava publicar uma coisa e trocar a imagem por outra.
        # O sujeito e o envio, e nao o `sku`: a decisao sobre o nome do produto fica como esta.
        campos = dict(normalizada.campos)
        textos = textos_do_screening(campos)
        if not textos:
            return
        categoria = campos.get("categoria")
        declarada = categoria.valor if categoria is not None and isinstance(categoria.valor, str) else ""
        try:
            resultado = self.screening.screen(tenant_id, envio, declarada, textos, tecto_s=TECTO_DO_SCREENING_S)
            restrita = categoria_restrita(resultado)
            # Uma pessoa ja aprovou este produto com a mesma duvida: a fotografia dele nao a volta a abrir.
            if restrita not in (None, SCREENING_INDISPONIVEL, SEM_LEITURA) and resultado.decisao == "condicional":
                restrita = None if self.aprovada(tenant_id, sku, restrita) else restrita
        except Exception:  # noqa: BLE001 — falha fechada
            restrita = SCREENING_INDISPONIVEL
        if restrita in (SCREENING_INDISPONIVEL, SEM_LEITURA):
            raise FotoPorConferir(MOTIVO_SCREENING_INDISPONIVEL)
        if restrita is not None:
            raise FotoRecusada(MOTIVO_CATEGORIA)


__all__ = [
    "MOTIVO_COM_PRECO",
    "MOTIVO_SEM_ARMAZENAMENTO",
    "FotoPorConferir",
    "FotoRecusada",
    "FotografiaDoProduto",
]
