"""As contagens copiadas do §4, reescritas a partir dele (`make backlog-sync`).

O §4 do `specs/INDICE.md` e a fonte; tudo o resto que conta tickets e copia. Ate
ao KAM-419 cada PR que abria um ticket escrevia as copias a mao, e dois PRs em
paralelo escreviam o mesmo numero: o `git` fundia sem conflito e a contagem
ficava uma unidade abaixo (KAM-212). Aqui as copias reescrevem-se, e o gate 3c
diz «corre `make backlog-sync`» em vez de pedir que se corrija a mao.

As copias, e so estas (sao as que o gate 3c e o `lint_contagens` conferem com o
total ou com o epic):

- o §1: «**N tickets atómicos (KAM-a a KAM-b)**» e «**E epics**»;
- o §3.1: o intervalo e o «N.º tickets» de cada epic, e a linha do TOTAL;
- o `README.md`: «Backlog mestre (N tickets)»;
- o `specs/EPIC-07`: «O *backlog* tem N tickets».

**Reescreve so o que diverge.** O intervalo de um epic esta escrito a mao e em
mais de uma forma («KAM-376, KAM-377» sem compressao); um intervalo que ja
cobre exactamente os tickets do epic fica letra por letra. Um que nao cobre
ganha os que faltam no fim, e so se perder algum e que se regenera inteiro.
Logo correr isto duas vezes nao muda nada, e corre-lo sobre a `main` conforme
tambem nao.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import modelo

README = 'README.md'
EPIC_07 = 'specs/EPIC-07_Seguranca_Conformidade.md'

_README = re.compile(r'(Backlog mestre \()(\d+)( tickets\))')
_EPIC_07 = re.compile(r'(O \*backlog\* tem )(\d+)( tickets)')
_PROPOSITO = re.compile(
    r'(\*\*)(\d+)( tickets atómicos \(KAM-)(\d{3})( a KAM-)(\d{3})(\)\*\*)')
_EPICS = re.compile(r'(\*\*)(\d+)( epics\*\*)')


def _comprimir(numeros: list[int]) -> str:
    """`[1, 2, 3, 7]` -> `'KAM-001 – KAM-003, KAM-007'`."""
    partes: list[str] = []
    inicio = anterior = None
    for n in sorted(numeros) + [None]:
        if anterior is not None and n == anterior + 1:
            anterior = n
            continue
        if inicio is not None:
            partes.append(f'KAM-{inicio:03d}' if inicio == anterior
                          else f'KAM-{inicio:03d} – KAM-{anterior:03d}')
        inicio = anterior = n
    return ', '.join(partes)


def _intervalo(escrito: str, reais: set[int]) -> str:
    """O intervalo escrito, ou o mesmo com o que falta, ou um novo."""
    from .cli import _expandir  # a mesma leitura que o `check` usa
    cobertos = _expandir(escrito)
    if cobertos == reais:
        return escrito
    if cobertos < reais:
        return ', '.join([escrito, _comprimir(sorted(reais - cobertos))])
    return _comprimir(sorted(reais))


def _seccao(texto: str, inicio: str, fim: str) -> tuple[int, int]:
    a = texto.find(inicio)
    if a < 0:
        raise modelo.BacklogIlegivel(f'{modelo.INDICE}: falta «{inicio}»')
    b = texto.find(fim, a)
    return a, (len(texto) if b < 0 else b)


def _indice(texto: str, por_epic: dict[str, list[str]],
            epics: tuple[str, ...]) -> str:
    todos = sorted(int(x[4:]) for ids in por_epic.values() for x in ids)
    if not todos:
        raise modelo.BacklogIlegivel(f'{modelo.INDICE}: o §4 nao tem tickets')

    a, b = _seccao(texto, '## 1. Propósito', '\n## 2.')
    corpo = _PROPOSITO.sub(
        lambda m: (f'{m[1]}{len(todos)}{m[3]}{todos[0]:03d}{m[5]}'
                   f'{todos[-1]:03d}{m[7]}'), texto[a:b], count=1)
    corpo = _EPICS.sub(lambda m: f'{m[1]}{len(epics)}{m[3]}', corpo, count=1)
    texto = texto[:a] + corpo + texto[b:]

    a, b = _seccao(texto, '### 3.1 Por epic', '\n### 3.2')
    linhas = texto[a:b].split('\n')
    for i, linha in enumerate(linhas):
        m = modelo._LINHA_31.match(linha)
        if not m:
            continue
        if m['epic'] == 'TOTAL':
            # O TOTAL e sempre do primeiro ao ultimo: o gate recusa buracos.
            intervalo = f'KAM-{todos[0]:03d} – KAM-{todos[-1]:03d}'
            quantos = len(todos)
        elif m['epic'] in por_epic:
            reais = {int(x[4:]) for x in por_epic[m['epic']]}
            intervalo = _intervalo(m['intervalo'].strip(), reais)
            quantos = len(reais)
        else:
            continue  # epic sem sub-tabela: o `check` diz-o, aqui nao se inventa
        (ia, ib), (qa, qb) = m.span('intervalo'), m.span('quantos')
        escrito = m['intervalo']
        # O grupo apanha os espacos a volta; mantem-se o que estava a esquerda.
        esquerda = escrito[:len(escrito) - len(escrito.lstrip())]
        direita = escrito[len(escrito.rstrip()):]
        linhas[i] = (linha[:ia] + esquerda + intervalo + direita
                     + linha[ib:qa] + str(quantos) + linha[qb:])
    return texto[:a] + '\n'.join(linhas) + texto[b:]


def gerar(raiz: Path) -> dict[str, tuple[str, str]]:
    """`{ficheiro: (antes, depois)}` dos ficheiros cujas copias divergem.

    Um ficheiro ausente (as *fixtures* dos testes nao tem `README.md`) nao e
    copia que diverja: fica de fora.
    """
    _, por_epic, epics = modelo.ler_indice(raiz)
    total = sum(len(ids) for ids in por_epic.values())
    regras = {
        modelo.INDICE: lambda t: _indice(t, por_epic, epics),
        README: lambda t: _README.sub(lambda m: f'{m[1]}{total}{m[3]}', t),
        EPIC_07: lambda t: _EPIC_07.sub(lambda m: f'{m[1]}{total}{m[3]}', t),
    }
    mudancas: dict[str, tuple[str, str]] = {}
    for rel, regra in regras.items():
        caminho = raiz / rel
        if not caminho.is_file():
            continue
        antes = caminho.read_text(encoding='utf-8')
        depois = regra(antes)
        if depois != antes:
            mudancas[rel] = (antes, depois)
    return mudancas


def escrever(raiz: Path) -> list[str]:
    """Reescreve as copias que divergem; devolve os ficheiros tocados."""
    mudancas = gerar(raiz)
    for rel, (_, depois) in mudancas.items():
        # bytes, para o Windows nao trocar os fins de linha do ficheiro
        (raiz / rel).write_bytes(depois.encode('utf-8'))
    return sorted(mudancas)
