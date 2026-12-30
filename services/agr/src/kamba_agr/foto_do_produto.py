"""A fotografia de um produto, lida na oferta viva (KAM-362).

A pesquisa ja a traz (`idx.pesquisa.CAMPOS_DO_CONTRATO`). Isto serve o artigo que o cliente escolheu numa lista: o turno
do toque nao pesquisa, e o que ficou guardado do anterior nao leva a imagem.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from kamba_core import tenant_guard

SQL_FOTO: Final = "SELECT media_ref FROM platform.v_oferta_viva WHERE tenant_id = %s AND sku = %s AND publicado"


class FotosDoProduto:
    """Uma ligacao por leitura, como o `conversa.leitor_da_loja`. Um erro de base sobe: quem chama segue sem ela."""

    def __init__(self, abrir_ligacao: Callable[[], Any]) -> None:
        self._abrir = abrir_ligacao

    def ler(self, *, tenant_id: str, sku: str) -> str | None:
        ligacao = self._abrir()
        try:
            with tenant_guard.tx(ligacao, tenant_id) as cursor:
                cursor.execute(SQL_FOTO, (tenant_id, sku))
                linha = cursor.fetchone()
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — a leitura ja aconteceu
                pass
        return None if linha is None or linha[0] is None else str(linha[0])


__all__ = ["FotosDoProduto", "SQL_FOTO"]
