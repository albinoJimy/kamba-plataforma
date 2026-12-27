"""A aprovacao do mapa de tratamentos, e o que dela chega ao codigo (KAM-513).

O gate de go-live pede a referencia de um mapa **aprovado**. O mapa e gerado, e
um ficheiro gerado existe quer alguem o tenha aprovado quer nao; por isso a
aprovacao vive num ficheiro a parte, escrito a mao depois das assinaturas
(`docs/seguranca/mapa_aprovacao.yaml`), e e a unica fonte da referencia.

Daqui sai o `packages/core-ts/src/activacao/mapa.gerado.ts`, com a versao
aprovada e a versao viva. Vai compilado na imagem do `onboarding-web`, e nao ha
variavel de ambiente que o substitua.

**Falta de aprovacao nao e erro**: e o estado de hoje, e da referencia nula. Erro
e um ficheiro que nao se percebe, e esse sai com 2 como o inventario.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path

from kamba_yaml import YamlSubsetError, load_file

from .inventario import InventarioInvalido, exigir

#: Ao lado do mapa.
CAMINHO = "docs/seguranca/mapa_aprovacao.yaml"
CAMINHO_GERADO = "packages/core-ts/src/activacao/mapa.gerado.ts"

#: Os quatro papeis da tabela de aprovacao do `Mapa_Tratamentos_v1.md` (KAM-105).
#: **Fixos no codigo**: uma lista lida do proprio ficheiro aprovava-se a si mesma.
#: Mudar quem aprova e decisao do fundador.
PAPEIS = (
    "responsavel_de_seguranca",
    "arquitecto_de_plataforma",
    "responsavel_de_produto",
    "advogado_externo",
)

#: A do `FORMA_DO_MAPA` do `kamba_core.destinos.golive`.
FORMA_DO_MAPA = re.compile(r"[0-9]+\.[0-9]+\+[0-9a-f]{12}")
FORMA_DA_DATA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@dataclass(frozen=True)
class Aprovacao:
    versao: str | None
    #: Papel e data, pela ordem do ficheiro.
    assinaturas: tuple[tuple[str, dt.date], ...]

    @property
    def em_falta(self) -> tuple[str, ...]:
        dados = {papel for papel, _ in self.assinaturas}
        return tuple(p for p in PAPEIS if p not in dados)

    @property
    def referencia(self) -> str | None:
        """A versao aprovada, so com os quatro papeis. Uma aprovacao a meio nao e uma aprovacao."""
        return None if self.em_falta else self.versao


def ler(raiz: Path, hoje: dt.date | None = None) -> Aprovacao:
    """A aprovacao, lida e validada. Levanta `InventarioInvalido` se o ficheiro nao serve."""
    try:
        documento = load_file(raiz / CAMINHO)
    except YamlSubsetError as erro:
        raise InventarioInvalido(str(erro)) from erro
    exigir(
        set(documento) == {"version", "versao", "aprovacoes"} and documento["version"] == 1,
        f"{CAMINHO}: tem de ter `version: 1`, `versao` e `aprovacoes`, e mais nada",
    )
    versao, linhas = documento["versao"], documento["aprovacoes"]
    exigir(isinstance(linhas, list), f"{CAMINHO}: `aprovacoes` e uma lista")
    exigir(
        versao is None or (isinstance(versao, str) and FORMA_DO_MAPA.fullmatch(versao) is not None),
        f"{CAMINHO}: `versao` e `null` ou a que o `--versao` imprime, entre aspas",
    )
    exigir(
        (versao is None) == (linhas == []),
        f"{CAMINHO}: a versao e as aprovacoes escrevem-se juntas",
    )
    hoje = hoje or dt.datetime.now(dt.UTC).date()
    assinaturas: list[tuple[str, dt.date]] = []
    for indice, linha in enumerate(linhas):
        onde = f"{CAMINHO}: aprovacoes[{indice}]"
        exigir(isinstance(linha, dict) and set(linha) == {"papel", "data"}, f"{onde}: leva `papel` e `data`, e mais nada")
        papel, data = linha["papel"], linha["data"]
        exigir(papel in PAPEIS, f"{onde}: `papel` e um de {', '.join(PAPEIS)}")
        exigir(papel not in {p for p, _ in assinaturas}, f"{onde}: papel repetido")
        try:
            dia = dt.date.fromisoformat(data) if isinstance(data, str) and FORMA_DA_DATA.fullmatch(data) else None
        except ValueError:
            dia = None
        exigir(dia is not None, f"{onde}: `data` e `AAAA-MM-DD`, entre aspas")
        assert dia is not None
        exigir(dia <= hoje, f"{onde}: uma aprovacao com data futura ainda nao aconteceu")
        assinaturas.append((papel, dia))
    return Aprovacao(versao, tuple(assinaturas))


def gerado(aprovacao: Aprovacao, viva: str) -> str:
    """O modulo que a activacao importa."""
    referencia = "null" if aprovacao.referencia is None else f'"{aprovacao.referencia}"'
    return f"""/**
 * GERADO por `python -m subprocessadores` a partir de `{CAMINHO}`
 * e de `gov/subprocessadores.yaml` (KAM-513). Nao se edita: o gate 2 recusa um
 * gerado que nao corresponda as fontes.
 */

import type {{ MapaDeTratamentos }} from "./golive.ts";

export const MAPA_DE_TRATAMENTOS: MapaDeTratamentos = {{
  aprovada: {referencia},
  viva: "{viva}",
}};
"""


def estado(aprovacao: Aprovacao, viva: str) -> str:
    """Uma frase para a saida do gate."""
    if aprovacao.versao is None:
        return "mapa por aprovar: em prod nenhuma loja se activa"
    if aprovacao.em_falta:
        return f"mapa por aprovar, falta {', '.join(aprovacao.em_falta)}: em prod nenhuma loja se activa"
    if aprovacao.versao != viva:
        return f"a versao aprovada ({aprovacao.versao}) ja nao e a viva: em prod nenhuma loja se activa ate nova aprovacao"
    return "mapa aprovado"
