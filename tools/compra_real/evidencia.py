"""A evidencia do guiao da compra real: um so funil, e o varrimento que a recusa.

O telefone de quem testa nao aparece no guiao, na tabela, num registo nem na evidencia
(criterio 7 do bloco do KAM-281). As leituras da base ja nao o trazem (`base.py`), e isso
nao chega: e codigo que alguem pode alargar sem reparar. Por isso **tudo o que este pacote
grava passa por `gravar`**, e o `gravar` varre o texto antes de o escrever. A licao e a do
`gate_fase0` (KAM-108): uma guarda que vive num dos dois caminhos de saida nao e uma
guarda.

Os detectores sao os do `gate_fase0/traco.py`, importados e nao recopiados: o `+244`, o
E.164 entre aspas, o movel de nove digitos nu, o movel com separadores e o `wamid`; e um
sexto, so deste pacote, para o movel agrupado de outra forma (`MOVEL_AGRUPADO`). Mais a
regra do `docs/logs.md` §2, aplicada a cada valor e a cada chave: **sete ou mais digitos
recusam**, menos nos carimbos ISO e nos UUID, que sao de forma fechada. Um inteiro com sete
ou mais digitos tambem: nove digitos sao um carimbo Unix e um movel angolano.

O `varrer_ficheiros` e o ensaio sobre a evidencia **arquivada**: le os ficheiros que ja
estao no repositorio, e nao o que este processo acabou de produzir.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from gate_fase0.traco import CARIMBO, DIGITOS_DE_MAIS, UUID, detectar, digitos_de_mais


class EvidenciaRecusada(ValueError):
    """O texto tem forma de dado pessoal. Diz onde e que detector, nunca o valor."""


#: As formas fechadas, que tem os digitos que tiverem: o carimbo ISO-8601 em UTC com `Z`, o
#: UUID, e o *commit* da arvore (40 hexadecimais) que o `inicio` regista.
_COMMIT = re.compile(r"^[0-9a-f]{40}$")

#: Um movel angolano com os separadores onde calharem: nove digitos a comecar por 9, com um
#: espaco, um ponto ou um hifen entre quaisquer dois, e o indicativo opcional. Apanha o que os
#: detectores do `gate_fase0` nao apanham (achado da revisao do KAM-281): `923 45 67 89`,
#: `99912 3456`, `999123.456`, `+244 999-123456`. Uma data comeca por 2, e nao casa.
MOVEL_AGRUPADO = re.compile(r"(?<![\w+])(?:\+?244[ .\-]?)?9\d(?:[ .\-]?\d){7}(?![\w])")


def _fechado(texto: str) -> bool:
    return bool(CARIMBO.match(texto) or UUID.match(texto) or _COMMIT.match(texto))


def detectar_tudo(texto: str) -> list[str]:
    """Os detectores do `gate_fase0`, e o do movel agrupado."""
    return detectar(texto) + (["movel_agrupado"] if MOVEL_AGRUPADO.search(texto) else [])


def _valores(objecto: Any, caminho: str = "$") -> Iterable[tuple[str, Any]]:
    if isinstance(objecto, dict):
        for chave, valor in objecto.items():
            yield f"{caminho}.<chave>", chave
            yield from _valores(valor, f"{caminho}.{chave if digitos_de_mais(str(chave)) == 0 else '<chave>'}")
    elif isinstance(objecto, (list, tuple)):
        for i, valor in enumerate(objecto):
            yield from _valores(valor, f"{caminho}[{i}]")
    else:
        yield caminho, objecto


def achados_em(objecto: Any) -> list[str]:
    """Onde ha forma de dado pessoal, e porque. Vazio e «limpo»."""
    achados = []
    for caminho, valor in _valores(objecto):
        if isinstance(valor, bool) or valor is None:
            continue
        if isinstance(valor, int):
            if len(str(abs(valor))) >= DIGITOS_DE_MAIS:
                achados.append(f"{caminho}: inteiro com {len(str(abs(valor)))} digitos")
            continue
        if isinstance(valor, float):
            if abs(valor) >= 10 ** (DIGITOS_DE_MAIS - 1):
                achados.append(f"{caminho}: numero com sete ou mais digitos")
            continue
        texto = str(valor)
        for detector in detectar_tudo(texto):
            achados.append(f"{caminho}: {detector}")
        for palavra in _palavras(texto):
            if not _fechado(palavra) and digitos_de_mais(palavra):
                achados.append(f"{caminho}: uma palavra com {digitos_de_mais(palavra)} digitos")
    return achados


def _palavras(texto: str) -> list[str]:
    """A regra dos sete digitos vale por palavra, e nao pela frase inteira.

    Numa razao como «cobranca <uuid>: `provider_indisponivel`», a frase tem os digitos do
    UUID, que e de forma fechada; contados juntos, recusavam a razao. Por palavra, o UUID
    fica isento e um `923_456_789` colado a qualquer coisa continua apanhado. O movel com
    espacos e o dos detectores (`movel_com_separadores`).
    """
    return [p.strip("()[]{}<>`'\".,;:!?") for p in texto.split()]


def achados_no_texto(texto: str) -> list[str]:
    """Os detectores sobre um texto corrido (o anexo em Markdown), linha a linha."""
    return [f"linha {n}: {d}" for n, linha in enumerate(texto.splitlines(), 1) for d in detectar_tudo(linha)]


def gravar(objecto: Any, destino: Path) -> Path:
    """O unico caminho de escrita deste pacote. Recusa antes de abrir o ficheiro."""
    texto = json.dumps(objecto, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    achados = achados_em(objecto) + achados_no_texto(texto)
    if achados:
        raise EvidenciaRecusada("; ".join(sorted(set(achados))[:10]))
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(texto.encode("utf-8"))
    return destino


def ler(origem: Path) -> Any:
    return json.loads(origem.read_text(encoding="utf-8"))


def varrer_ficheiros(caminhos: Iterable[Path]) -> list[str]:
    """O ensaio sobre a evidencia arquivada: JSON pelos valores, o resto pelo texto."""
    achados = []
    for caminho in caminhos:
        texto = caminho.read_text(encoding="utf-8")
        if caminho.suffix == ".json":
            achados += [f"{caminho.name}: {a}" for a in achados_em(json.loads(texto))]
        achados += [f"{caminho.name}: {a}" for a in achados_no_texto(texto)]
    return achados
