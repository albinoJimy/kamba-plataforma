"""Varredura de mutacao sobre o proprio `lint_bloco`: a regra morde ou nao?

    python tools/lint_bloco/mutacao.py            # a varredura
    python tools/lint_bloco/mutacao.py --lista    # so os pontos, sem correr

**Porque e que isto esta no repositorio e nao num *scratchpad*.** A primeira
versao deste ticket afirmava que os ensaios mordiam, com base numa varredura que
correu numa pasta temporaria e desapareceu. A revisao adversarial montou a sua e
**metade das mutacoes sobrevivia** — entre elas a ordem das listas de
vocabulario, o salto de cercas e os dois pisos de cobertura. Uma afirmacao sobre
a forca dos ensaios que nao vem com o instrumento e `INDICIO`, nao
`CONFIRMADO`, e esta casa ja escreveu a regra: «as contagens tem comando, e o
comando esta no repositorio».

## COMO FUNCIONA

Para cada ponto: copia `tools/lint_bloco`, `tools/lint_backlog`,
`tools/kamba_yaml.py`, `specs/` e `ci/` para uma pasta propria, aplica **uma**
mutacao, e corre os ensaios **e** o canario contra essa copia. Uma mutacao que
deixe os dois verdes **sobreviveu**: e um ponto que nenhuma prova prende.

**O controlo corre primeiro e tem de ser verde.** Sem ele, N vermelhos a seguir
podiam ser o mesmo defeito N vezes — e a varredura dizia «tudo apanhado» sobre
uma copia que nao corre.

**Nao se copia o `tools/` inteiro de proposito:** o `tools/meta-sim/node_modules`
tem ligacoes simbolicas para `packages/`, e um `copytree` delas falha num
*worktree*. Copiam-se os tres caminhos de que o *lint* precisa.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

#: O que se copia: **so o que se muta**, mais as superficies que o *lint* le.
#:
#: **A cópia sombreia, nao substitui.** O `PYTHONPATH` leva a `tools` da copia
#: **antes** da `tools` real, pelo que o `lint_bloco` resolve-se da copia (onde a
#: mutacao esta) e tudo o que ele importa — `lint_backlog`, e o `lint_refs` e o
#: `lint_handoff` que vem atras dele — resolve-se da arvore real, sem mutacao.
#:
#: **A primeira versao copiava a cadeia de importacoes a mao e o controlo ficava
#: vermelho** com `ModuleNotFoundError`, duas vezes, porque a cadeia e mais longa
#: do que parece (`lint_bloco` -> `lint_backlog` -> `lint_refs` -> `lint_handoff`).
#: E e o argumento para o controlo existir: sem ele, as 20 mutacoes davam 20
#: «mortes» que eram todas o mesmo erro de importacao, e a varredura reportava
#: «tudo apanhado».
A_COPIAR = (
    "tools/lint_bloco",
    "specs",
    "ci",
)

#: O ensaio do inventario (KAM-258) **nao entra nas copias.** Ele exige que o
#: `velho` de cada mutacao esteja no seu ficheiro — e numa copia mutada o
#: `velho` daquela mutacao foi substituido, pelo que o ensaio mataria as vinte
#: por construcao, e a varredura deixava de medir os ensaios de comportamento.
#: Medido ao escreve-lo: as duas `SOBREVIVENTES_ESPERADAS` passaram a «morta».
#: O inventario prova-se na arvore real, pelo gate 4; a varredura prova o resto.
FORA_DAS_COPIAS = ("test_mutacao.py",)

#: `(nome, ficheiro, velho, novo)`. O `velho` tem de existir **tal e qual**, e
#: uma mutacao que nao aplique e reportada em vez de contada como morta — senao
#: uma renomeacao fazia a varredura dizer «tudo apanhado» sem mutar nada.
MUTACOES: tuple[tuple[str, str, str, str], ...] = (
    # ---------------------------------------------------- o nucleo da regra
    ("comparacao em contagem e nao par a par", "lint.py",
     "        if classe != caixa.marcada and bloco.id not in dispensas:",
     "        if classes.count(True) != sum(1 for c in par.caixas if c.marcada) "
     "and bloco.id not in dispensas:"),
    ("a regra desligada", "lint.py",
     "        if classe != caixa.marcada and bloco.id not in dispensas:",
     "        if False:"),
    ("o `!=` invertido", "lint.py",
     "        if classe != caixa.marcada and bloco.id not in dispensas:",
     "        if classe == caixa.marcada and bloco.id not in dispensas:"),
    ("as caixas emparelhadas ao contrario", "lint.py",
     "    for indice, (caixa, estado) in enumerate(zip(par.caixas, par.estados), start=1):",
     "    for indice, (caixa, estado) in enumerate(zip(par.caixas[::-1], par.estados), start=1):"),
    ("as dispensas ignoradas", "lint.py",
     "        if classe != caixa.marcada and bloco.id not in dispensas:",
     "        if classe != caixa.marcada:"),
    # ------------------------------------------------------ o emparelhamento
    ("a correspondencia um-a-um deixa de ser exigida", "lint.py",
     "        if len(tabela.estados) != len(caixas):",
     "        if False:"),
    ("a convencao da tabela combinada removida", "lint.py",
     "    elif linhas == len(bloco.criterios) + len(bloco.dod) and bloco.criterios:",
     "    elif False:"),
    ("a tabela da DoD ignorada", "lint.py",
     "    if tab_dod is not None:",
     "    if False:"),
    ("a tabela escolhida e a ultima e nao a primeira", "modelo.py",
     "        for tabela in self.tabelas:\n            if tabela.especie == especie:\n                return tabela\n        return None",
     "        encontradas = [t for t in self.tabelas if t.especie == especie]\n"
     "        return encontradas[-1] if encontradas else None"),
    # ------------------------------------------------------- o vocabulario
    # **M10 e M11 sobrevivem, e e esperado.** Com o vocabulario de hoje a ordem
    # das tres listas nao muda nenhum resultado: o termo de uma celula composta
    # e o primeiro (`vazia, satisfeito` -> `vazia`), e nenhum termo de uma lista
    # e tambem termo de outra. Ficam na varredura para que o dia em que **passem
    # a morder** se veja — e o `SOBREVIVENTES_ESPERADAS` abaixo diz que nao sao
    # defeito.
    ("a ordem das listas: FEITO antes de POR_FAZER", "modelo.py",
     "    for lista, veredicto in ((ESTADOS_SEM_CLASSE, None),\n"
     "                             (ESTADOS_POR_FAZER, False),\n"
     "                             (ESTADOS_FEITO, True)):\n"
     "        if texto in lista:\n            return veredicto",
     "    for lista, veredicto in ((ESTADOS_SEM_CLASSE, None),\n"
     "                             (ESTADOS_FEITO, True),\n"
     "                             (ESTADOS_POR_FAZER, False)):\n"
     "        if texto in lista:\n            return veredicto"),
    ("as SEM_CLASSE provadas em ultimo", "modelo.py",
     "    for lista, veredicto in ((ESTADOS_SEM_CLASSE, None),\n"
     "                             (ESTADOS_POR_FAZER, False),\n"
     "                             (ESTADOS_FEITO, True)):\n"
     "        if texto in lista:\n            return veredicto",
     "    for lista, veredicto in ((ESTADOS_POR_FAZER, False),\n"
     "                             (ESTADOS_FEITO, True),\n"
     "                             (ESTADOS_SEM_CLASSE, None)):\n"
     "        if texto in lista:\n            return veredicto"),
    # **Aponta-se ao PRIMEIRO ciclo e nao ao segundo**, e a diferenca foi medida:
    # com a mutacao no segundo, o `return None` antecipado (quando nao ha
    # justificacao a cortar) torna-o inalcancavel para `verde-azulado`, e a
    # mutacao sobrevivia sem mudar comportamento nenhum. Uma mutacao que nao
    # muta e um falso sobrevivente, e e pior do que nao a ter.
    ("o casamento volta a ser por prefixo nu", "modelo.py",
     "        if texto in lista:\n            return veredicto",
     "        if any(texto.startswith(x) for x in lista):\n            return veredicto"),
    ("a justificacao deixa de se cortar", "modelo.py",
     "    termo = _termo_da_celula(texto)",
     "    termo = texto"),
    # ---------------------------------------------------------- o *parser*
    ("o salto de cercas desligado", "modelo.py",
     "    visiveis = list(fora_de_cerca(texto))",
     "    visiveis = list(enumerate(texto.split('\\n'), 1))"),
    ("a coluna de assunto volta a casar por sub-cadeia", "modelo.py",
     "    if any(c in COLUNAS_DE_ASSUNTO for c in limpas):",
     "    if any(any(p in c for p in COLUNAS_DE_ASSUNTO) for c in limpas):"),
    ("o indice da coluna de Estado fixado a zero", "modelo.py",
     "            [limpo(c) for c in cabecalho].index(COLUNA_DE_ESTADO)",
     "            0"),
    ("o `|` escapado volta a separar celulas", "modelo.py",
     "    partes = _SEPARADOR_DE_CELULA.split(linha)[1:-1]",
     "    partes = linha.split('|')[1:-1]"),
    ("um titulo de nivel 4 volta a abrir seccao", "modelo.py",
     '            if titulo.group(1) == "###":',
     "            if True:"),
    # ------------------------------------------------------- os dois pisos
    ("o piso de blocos a zero", "lint.py",
     "MINIMO_DE_BLOCOS = 150", "MINIMO_DE_BLOCOS = 0"),
    # **O literal tem de acompanhar o `lint.py`, e esteve dois valores atras.**
    # Ficou em `40` quando o KAM-108 subiu o piso para 41: a mutacao deixou de
    # casar, e uma mutacao que nao casa nao mede nada — fica verde por nao ter
    # mudado o codigo. Quem mexer no piso mexe aqui.
    #
    # **Duas revisoes adversariais independentes encontraram este mesmo defeito**
    # — a do KAM-182 e a do KAM-079 —, cada uma a medir a sua arvore e sem ver a
    # outra, e as duas escreveram `42`. Vale a pena guardar porque e a melhor
    # prova que este inventario podia ter: o defeito nao era visivel a ler, era
    # visivel a **correr** o `mutacao.py` e ver «NAO APLICOU», e nenhum portao
    # compara um literal de mutacao com a constante que ele cita. Duas edicoes,
    # e a segunda so se ve a correr.
    #
    # **E ja nao e `42`.** O KAM-069 (#156) fundiu primeiro, levou o corpus a 86
    # medidos e o piso a 43, pelo que este literal subiu com ele na integracao do
    # KAM-079. Terceira vez que esta linha se move por o corpus ter crescido — o
    # que e, por si, o argumento para a comparar por codigo em vez de a ler.
    #
    # **Quarta vez: 44 -> 45, com o KAM-060.** O corpus foi a 90 medidos quando o
    # KAM-184 fundiu, e quem integrou em segundo pagou. Quatro movimentos em
    # quatro epics, e nenhum portao comparava este literal com a constante que
    # ele cita: so o apanhava quem corresse esta varredura a mao.
    #
    # **Quinta vez: 47 -> 48, com o KAM-083** (96 medidos).
    #
    # **E 50 -> 51 com o KAM-081** (102 medidos, na arvore integrada).
    # **E 51 -> 52 com o KAM-040** (104 medidos, na arvore integrada).

    # **E 72 -> 73 com o KAM-210** (146 medidos, na arvore integrada); o literal
    # tinha ficado em 71 quando o piso subiu a 72, e a mutacao nao se aplicava.
    # **E 74 -> 75 com o KAM-207**, sem o literal acompanhar: a `main` ficou com
    # o 74 aqui e o 75 no `lint.py`, e a mutacao nao se aplicava. **E 75 -> 76
    # com o KAM-217** (152 medidos, na arvore integrada com o KAM-123). **E
    # 76 -> 77 com o KAM-220** (154 medidos, no ramo sobre a `57446ec0`). **E 77 -> 78 com
    # o KAM-221** (156 medidos, na arvore integrada com o KAM-224). **E 78 -> 79
    # com o KAM-216**, sem o literal acompanhar: a `main` em `45d21bcc` ficou com o
    # 77 aqui; a integracao do KAM-221 acerta-o. **E 79 -> 80 com o KAM-221**
    # (160 medidos, na arvore integrada com o KAM-228). **E 80 -> 81 com o
    # KAM-223** (162 medidos, na arvore integrada com o KAM-119). Fica em 81 com o
    # KAM-226 (163 medidos, na arvore integrada com o KAM-223). **E 81 -> 82 com
    # o KAM-218** (164 medidos, na arvore integrada com o KAM-226). **E 82 -> 83 com o
    # KAM-227 e o KAM-230** (166 medidos), sem o literal acompanhar; fica em 83
    # com o KAM-121 (167 medidos, na arvore integrada com o KAM-230). **E 84 -> 85
    # com o KAM-215** (170 medidos, na arvore integrada com o KAM-202). **E 87 -> 88
    # com o KAM-237** (176 medidos), sem o literal acompanhar: a `main` em
    # `18cfdf69` ficou com o 87 aqui; a integracao do KAM-238 acerta-o, e fica em
    # 88 (177 medidos).
    # **E 89 -> 90 com o KAM-225** (180 medidos, na arvore integrada com o
    # KAM-122). **E 90 -> 91 com o KAM-208** (182 medidos, na arvore integrada
    # com o KAM-233).
    # O KAM-244 deixa-o em 91 (183 medidos, na arvore integrada com o KAM-208).
    # **E 91 -> 92 com o KAM-247** (184 medidos, na arvore integrada com o
    # KAM-244). O KAM-242 deixa-o em 92 (185 medidos, na arvore integrada com
    # o KAM-247).
    # **E 92 -> 93 com o KAM-241** (186 medidos, na arvore integrada com o
    # KAM-242). O KAM-209 deixa-o em 93 (187 medidos, na arvore integrada com
    # o KAM-241).
    # **E 93 -> 94 com o KAM-243** (188 medidos, na arvore integrada com o KAM-209).
    # O KAM-245 deixa-o em 94 (189 medidos, na arvore integrada com o KAM-243).
    # **E 94 -> 95 com o KAM-240** (190 medidos, na arvore integrada com o
    # KAM-245). O KAM-239 deixa-o em 95 (191 medidos, na arvore integrada com
    # o KAM-240).
    # **E 95 -> 96 com o KAM-127** (192 medidos, na arvore integrada com o
    # KAM-239), que subiu o `lint.py` e deixou este literal em 95: a mutacao
    # nao se aplicava. O KAM-251 deixa-o em 96 (193 medidos, na arvore
    # integrada com o KAM-127).
    # **E 96 -> 97 com o KAM-246** (194 medidos, na arvore integrada com o
    # KAM-251), que acerta tambem este literal.
    # O KAM-249 deixa-o em 97 (195 medidos, na arvore integrada com o KAM-246).
    # **E 97 -> 98 com o KAM-250** (196 medidos, na arvore integrada com o
    # KAM-249).
    # O KAM-253 deixa-o em 98 (197 medidos, na arvore integrada com o
    # KAM-250).
    # **E 98 -> 99 com o KAM-258** (198 medidos, na arvore integrada com o
    # KAM-253).
    # **E 99 -> 100 com o KAM-254** (200 medidos, na arvore integrada com o
    # KAM-256).
    # **E 111 -> 112 com o KAM-290** (224 medidos, na arvore integrada com o
    # KAM-287).
    # **E 112 -> 113 com o KAM-286** (226 medidos, na arvore da `main` com o
    # KAM-290 e o KAM-285 fundidos).
    # O KAM-291 deixa-o em 113 (227 medidos, na arvore integrada com o
    # KAM-286).
    # **E 113 -> 114 com o KAM-289** (228 medidos, na arvore integrada com o
    # KAM-286 e o KAM-291).
    # O KAM-288 deixa-o em 114 (229 medidos, na arvore integrada com o
    # KAM-291 e o KAM-289).
    # **E 114 -> 115 com o KAM-293** (230 medidos, na arvore integrada com a
    # `main` em `d85d4735`, com o KAM-288).
    # O KAM-292 deixa-o em 115 (231 medidos, na arvore integrada com o
    # KAM-293).
    # **E 115 -> 116 com o KAM-296** (232 medidos, na arvore integrada com a
    # `main` em `e0cc5eb2`, com o KAM-292).
    # O KAM-300 deixa-o em 116 (233 medidos, na arvore integrada com a
    # `main` em `85b604fa`, com o KAM-296).
    # **E 116 -> 117 com o KAM-295** (234 medidos, na arvore integrada com a
    # `main` em `a5a8a1c1`, com o KAM-300).
    # O KAM-297 deixa-o em 117 (235 medidos, na arvore integrada com a
    # `main` em `184a1049`, com o KAM-295).
    # **E 117 -> 118 com o KAM-298** (236 medidos, na arvore integrada com a
    # `main` em `3a276c67`, com o KAM-297).
    # O KAM-301 deixa-o em 118 (237 medidos, na arvore integrada com a
    # `main` em `e9a3f36a`, com o KAM-298).
    # **E 118 -> 119 com o KAM-299** (238 medidos, na arvore integrada com a
    # `main` em `b1d7adc8`, com o KAM-301).
    # **E 119 -> 120 com o KAM-284** (240 medidos, na `main` em `12cbecec`,
    # com o KAM-257).
    # O KAM-252 deixa-o em 120 (241 medidos, na arvore integrada com a
    # `main` em `72ec81a7`, com o #340).
    # **E 120 -> 121 com o KAM-255** (242 medidos, na arvore integrada com a
    # `main` em `cf58669b`, com o KAM-252).
    # O KAM-303 deixa-o em 121 (243 medidos, na arvore integrada com a
    # `main` em `f55d73b7`, com o KAM-255).
    # **E 121 -> 122 com o KAM-305** (244 medidos, na arvore integrada com a
    # `main` em `c9902425`, com o #349 do KAM-303).
    # **E 122 -> 123 com o KAM-309** (246 medidos, na arvore integrada com a
    # `main` em `e4596f41`, com o #338 do KAM-308).
    # O KAM-306 deixa-o em 123 (247 medidos, na arvore integrada com a
    # `main` em `2afc17a9`, com o #343 do KAM-309).
    # **E 123 -> 124 com o KAM-302** (248 medidos, na arvore integrada com a
    # `main` em `e9447823`, com o #344 do KAM-306).
    # O KAM-310 deixa-o em 124 (249 medidos, na arvore integrada com a
    # `main` em `36db6133`, com o #347 do KAM-302).
    # **E 124 -> 125 com o KAM-307** (250 medidos, na arvore integrada com a
    # `main` em `36ffdb1d`, com o #350 do KAM-310).
    # O KAM-304 deixa-o em 125 (251 medidos, na arvore integrada com a
    # `main` em `3725694a`, com o #345 do KAM-307).
    # **E 126 -> 127 com o KAM-267** (254 medidos, na arvore integrada com a
    # `main` em `9f9c87e6`, com o #353 do KAM-308).
    # O KAM-312 deixa-o em 127 (255 medidos, na arvore integrada com a
    # `main` em `d892f3fe`, com o #358 do KAM-267).
    # **E 127 -> 128 com o KAM-313** (256 medidos, na arvore integrada com a
    # `main` em `85d80c16`, com o #351).
    # **E 128 -> 129 com o KAM-314, o KAM-315 e o KAM-316** (259 medidos, na
    # arvore integrada com a `main` em `4613d221`, com o #361 do KAM-313).
    # **E 129 -> 130 com o KAM-317** (260 medidos, na arvore integrada com a
    # `main` em `540068bf`, com o #362).
    # **E fica em 130 com o KAM-318** (261 medidos, na arvore integrada com a
    # `main` em `5b069737`, com o #365).
    # **E 130 -> 131 com o KAM-320** (262 medidos, na arvore integrada com a
    # `main` em `449763e9`, com o #366).
    # **E 131 -> 132 com o KAM-322** (264 medidos, na arvore do ramo sobre a
    # `main` em `0c6c54b7`, com o KAM-321).
    #
    # **Desde o KAM-258 ha um ensaio que o compara**, e o «NAO APLICOU» deixa
    # de depender de alguem correr esta varredura: o `tests/test_mutacao.py`,
    # que o gate 4 corre, fica vermelho se este literal divergir da constante
    # do `lint.py` ou do §4 de `docs/lint-bloco.md`, e se o `velho` de qualquer
    # entrada deste inventario deixar de estar no seu ficheiro.
    ("o piso de emparelhados a zero", "lint.py",
     "MINIMO_DE_BLOCOS_MEDIDOS = 132", "MINIMO_DE_BLOCOS_MEDIDOS = 0"),
)


#: As mutacoes que **nao** se espera que morram, com a razao.
#:
#: Uma varredura que exija zero sobreviventes empurra para inventar um caso de
#: ensaio que faca morder uma mutacao que nao muda comportamento nenhum — e um
#: ensaio desses e pior do que a ausencia dele. Declaram-se, e a saida distingue
#: «sobreviveu» de «sobreviveu como esperado».
SOBREVIVENTES_ESPERADAS = {
    "a ordem das listas: FEITO antes de POR_FAZER":
        "com o vocabulario de hoje a ordem nao muda resultado nenhum: o termo "
        "de uma celula composta e o primeiro, e nenhum termo de uma lista e "
        "tambem termo de outra",
    "as SEM_CLASSE provadas em ultimo": "a mesma razao da de cima",
}


def _copiar(destino: Path) -> None:
    for caminho in A_COPIAR:
        origem = RAIZ / caminho
        alvo = destino / caminho
        alvo.parent.mkdir(parents=True, exist_ok=True)
        if origem.is_dir():
            shutil.copytree(origem, alvo,
                            ignore=shutil.ignore_patterns("__pycache__",
                                                          "node_modules",
                                                          *FORA_DAS_COPIAS))
        else:
            shutil.copy2(origem, alvo)


def _correr(copia: Path) -> int:
    """0 se os ensaios **e** o canario passarem naquela copia."""
    ambiente = dict(os.environ)
    # A ordem **importa**: a copia primeiro, para sombrear o `lint_bloco`; a
    # arvore real atras, para tudo o que ele importa. E `os.pathsep`, que nesta
    # maquina e `;` — um `:` nao separa nada e o caminho inteiro ficava invalido.
    ambiente["PYTHONPATH"] = os.pathsep.join([
        str(copia / "tools"),
        str(RAIZ / "tools"),
        str(RAIZ / "libs" / "py-core" / "src"),
    ])
    ambiente["PYTHONDONTWRITEBYTECODE"] = "1"
    for argumentos in (
            [sys.executable, "-m", "unittest", "discover",
             "-s", "lint_bloco/tests", "-t", "."],
            [sys.executable, "-m", "lint_bloco", "--root", str(copia), "canario"],
    ):
        resultado = subprocess.run(argumentos, cwd=copia / "tools",
                                   capture_output=True, text=True, env=ambiente)
        if resultado.returncode != 0:
            return resultado.returncode
    return 0


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="mutacao")
    parser.add_argument("--lista", action="store_true",
                        help="imprime os pontos e nao corre nada")
    args = parser.parse_args(argv)

    if args.lista:
        for nome, ficheiro, _, _ in MUTACOES:
            print(f"  {ficheiro:<10} {nome}")
        print(f"\n{len(MUTACOES)} pontos")
        return 0

    trabalho = Path(os.environ.get("TEMP", "/tmp")) / "lint-bloco-mutacao"
    shutil.rmtree(trabalho, ignore_errors=True)
    trabalho.mkdir(parents=True)

    base = trabalho / "controlo"
    _copiar(base)
    codigo = _correr(base)
    print(f"{'CONTROLO (sem mutacao)':<52} "
          f"{'verde' if codigo == 0 else 'VERMELHO — a varredura nao vale'}")
    if codigo != 0:
        print("  o controlo tem de ser verde; parei aqui", file=sys.stderr)
        return 2

    mortas: list[str] = []
    sobreviventes: list[str] = []
    invalidas: list[str] = []
    for indice, (nome, ficheiro, velho, novo) in enumerate(MUTACOES, start=1):
        copia = trabalho / f"m{indice:02d}"
        _copiar(copia)
        alvo = copia / "tools" / "lint_bloco" / ficheiro
        texto = alvo.read_text(encoding="utf-8")
        if velho not in texto:
            invalidas.append(nome)
            print(f"M{indice:02d} {nome:<48} NAO APLICOU — o texto mudou")
            continue
        alvo.write_text(texto.replace(velho, novo, 1), encoding="utf-8")
        if _correr(copia) == 0:
            if nome in SOBREVIVENTES_ESPERADAS:
                print(f"M{indice:02d} {nome:<48} sobreviveu (esperado)")
            else:
                sobreviventes.append(nome)
                print(f"M{indice:02d} {nome:<48} SOBREVIVEU")
        else:
            mortas.append(nome)
            print(f"M{indice:02d} {nome:<48} morta")

    print()
    print(f"{len(mortas)} mortas, {len(sobreviventes)} sobreviventes "
          f"inesperadas, {len(SOBREVIVENTES_ESPERADAS)} esperadas, "
          f"{len(invalidas)} invalidas, de {len(MUTACOES)} pontos")
    for nome in sobreviventes:
        print(f"  SOBREVIVEU: {nome}")
    return 1 if (sobreviventes or invalidas) else 0


if __name__ == "__main__":
    sys.exit(main())
