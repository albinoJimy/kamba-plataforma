"""Fragmentos de versao: uma emenda por ficheiro, sem numero (KAM-419).

Ate ao KAM-419 cada alteracao relevante acrescentava uma linha `| 1.N | … |` ao
«Controlo de versões» do documento, e todo o PR escrevia na mesma ponta da mesma
tabela: dois PRs em paralelo colidiam sempre, e quem fundia em segundo
renumerava a mao. Desde 2026-12-01, 95 dos 211 *commits* da `main` mexeram no
`specs/INDICE.md`.

Um documento que **congela** a tabela (`versoes.CONGELADA`) deixa de ganhar
linhas. Cada alteracao escreve um ficheiro novo:

    specs/versoes/<documento sem .md>/KAM-NNN-<slug>.md

por exemplo `specs/versoes/specs/INDICE/KAM-419-versoes-fragmentadas.md`, com
um cabecalho entre `---` e o texto da emenda:

    ---
    ticket: KAM-NNN
    data: AAAA-MM-DD
    aprovacao: quem aprovou, e quando
    ---

    O texto da emenda.

Dois ramos escrevem dois ficheiros com nomes diferentes, e o `git` junta-os sem
conflito. A ordem e a data e o nome; o numero deixou de existir.

O que se verifica (gate 3c): o caminho tem a forma acima e aponta para um
documento que existe e esta congelado; o nome comeca pelo ticket do campo
`ticket`, que existe no §4; a `data` e uma data ISO que nao esta no futuro; ha
`autor` ou `aprovacao`; nao ha campos desconhecidos; o texto nao e vazio.
"""

from __future__ import annotations

import datetime
import re
from pathlib import Path

RAIZ = 'specs/versoes'
#: `KAM-419-versoes-fragmentadas.md`
NOME = re.compile(r'^(KAM-\d{3})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$')
CAMPO = re.compile(r'^([a-z]+):\s*(.*?)\s*$')
OBRIGATORIOS = ('ticket', 'data')
UM_DE = ('autor', 'aprovacao')
CONHECIDOS = frozenset(OBRIGATORIOS + UM_DE)


def caminho_de(documento: str) -> str:
    """`specs/INDICE.md` -> `specs/versoes/specs/INDICE/`."""
    return f'{RAIZ}/{documento[:-3]}/'


def _cabecalho(texto: str) -> tuple[dict[str, str], str] | None:
    """`({campo: valor}, corpo)`, ou `None` se nao abrir com `---`."""
    linhas = texto.removeprefix('\ufeff').split('\n')
    if not linhas or linhas[0].strip() != '---':
        return None
    try:
        fim = next(i for i in range(1, len(linhas)) if linhas[i].strip() == '---')
    except StopIteration:
        return None
    campos: dict[str, str] = {}
    for linha in linhas[1:fim]:
        if not linha.strip():
            continue
        m = CAMPO.match(linha)
        if m is None:
            campos.setdefault('\0ilegivel', linha)
            continue
        if m[1] in campos:
            campos.setdefault('\0repetido', m[1])
        campos[m[1]] = m[2]
    return campos, '\n'.join(linhas[fim + 1:])


def verificar(raiz: Path, tickets: set[str], congelados: set[str],
              hoje: datetime.date) -> tuple[list[str], int]:
    """`(achados, quantos fragmentos)`.

    `tickets` sao os IDs do §4; `congelados`, os documentos com a tabela
    congelada (caminho relativo).
    """
    achados: list[str] = []
    base = raiz / RAIZ
    if not base.is_dir():
        return achados, 0
    quantos = 0
    for caminho in sorted(base.rglob('*')):
        if not caminho.is_file():
            continue
        quantos += 1
        rel = caminho.relative_to(raiz).as_posix()
        documento = caminho.parent.relative_to(base).as_posix() + '.md'
        nome = NOME.match(caminho.name)
        if nome is None:
            achados.append(
                f'{rel}: um fragmento de versao chama-se `KAM-NNN-<slug>.md`, '
                'com o slug em minusculas e hifens')
            continue
        if documento not in congelados:
            achados.append(
                f'{rel}: o fragmento e de `{documento}`, que '
                + ('nao existe' if not (raiz / documento).is_file()
                   else 'nao tem a tabela de versoes congelada')
                + '; a pasta repete o caminho do documento sem `.md`')
        lido = _cabecalho(caminho.read_text(encoding='utf-8'))
        if lido is None:
            achados.append(f'{rel}: falta o cabecalho entre linhas `---`')
            continue
        campos, corpo = lido
        if '\0ilegivel' in campos:
            achados.append(
                f'{rel}: linha de cabecalho ilegivel: '
                f'{campos.pop(chr(0) + "ilegivel")!r} (a forma e `campo: valor`)')
        if '\0repetido' in campos:
            achados.append(
                f'{rel}: o campo `{campos.pop(chr(0) + "repetido")}` aparece duas '
                'vezes no cabecalho; so o ultimo seria lido')
        for campo in sorted(set(campos) - CONHECIDOS):
            achados.append(
                f'{rel}: campo desconhecido `{campo}` (os campos sao '
                f'{", ".join(sorted(CONHECIDOS))})')
        for campo in OBRIGATORIOS:
            if not campos.get(campo):
                achados.append(f'{rel}: falta o campo `{campo}`')
        if not any(campos.get(c) for c in UM_DE):
            achados.append(f'{rel}: falta `autor` ou `aprovacao`')
        ticket = campos.get('ticket', '')
        if ticket:
            if ticket != nome.group(1):
                achados.append(
                    f'{rel}: o nome diz {nome.group(1)} e o campo `ticket` diz '
                    f'{ticket}')
            elif ticket not in tickets:
                achados.append(
                    f'{rel}: {ticket} nao existe no §4 do `specs/INDICE.md`')
        data = campos.get('data', '')
        if data:
            try:
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', data):
                    raise ValueError(data)
                dia = datetime.date.fromisoformat(data)
            except ValueError:
                achados.append(f'{rel}: `data: {data}` nao e uma data AAAA-MM-DD')
            else:
                if dia > hoje:
                    achados.append(
                        f'{rel}: `data: {data}` esta no futuro (hoje e '
                        f'{hoje.isoformat()})')
        if not corpo.strip():
            achados.append(f'{rel}: o fragmento nao tem texto de emenda')
    return achados, quantos
