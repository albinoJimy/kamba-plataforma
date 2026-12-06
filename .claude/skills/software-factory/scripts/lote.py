"""O proximo lote: N tickets que podem correr em paralelo sem se serializarem na fusao.

    python .claude/skills/software-factory/scripts/lote.py -n 5 --ocupados KAM-060,KAM-086

**«Um ticket por epic» nao evita colisoes.** Medido a 2026-11-08: cinco tickets em
cinco epics colidiram nas tres superficies do `superficies.py`, que atravessam os
epics, e fundiram um de cada vez. Este guiao escolhe pelas superficies:

1. **candidatos** — os da vaga 1 do `vagas.py`, lidos da `publico/main`;
2. **fora** os reclamados: titulo de PR aberto, ramo empurrado (`ls-remote`) e o
   `--ocupados`, que e onde entram as sessoes a correr — a lista de sessoes e um
   instrumento da aplicacao, e este guiao nao a ve (SKILL §0);
3. **a ler, e nao a escolher**, os que tem *commit* na `main` com o ID no assunto:
   a seccao de verificacao e o *commit* falham em direccoes opostas (o KAM-137
   estava fundido sem seccao, o KAM-051 tinha *commit* «sem entregar o ticket»), e
   quem decide e o assunto, que se le;
4. **no maximo uma migracao prevista** no lote, e zero se ja houver um PR aberto
   com revisao nova — a cadeia do alembic so aguenta uma por fundir.

**A previsao de migracao e INDICIO, e mede-se.** O texto do bloco (antes da seccao
de verificacao) que fala de `RLS` ou de `trigger`: dentro da amostra em que o
padrao foi escolhido (PRs #119 a #159) apanhou 8 de 9 migracoes, com 3 alarmes
falsos em 31; **fora dela** (PRs #58 a #118) apanhou 6 de 8, com 11 em 50. Falha
uma em quatro, e por isso a regra do *briefing* continua — «se precisares de esquema
novo, para e diz-me» — e o `fila.py` apanha o resto na fusao. O dicionario **nao**
entra no limite: o mesmo texto so previa 9 das 19 emendas fora da amostra, e as
colisoes dele custam uma renumeracao, que o `fila.py` da.

**E o DDL escrito no bloco tambem conta**, desde a primeira escolha a serio: o KAM-087
tem `CREATE TABLE platform.kyc_check` no bloco, nao fala de RLS nem de *trigger*, e
saiu no lote como «sem migracao» — so a leitura do bloco o apanhou. No historico, o
DDL nao acrescenta nenhuma migracao apanhada (re-medido em 2026-11-08: 9 de 10
dentro da amostra, 6 de 8 fora) e custa dois alarmes falsos fora dela (11 → 13 em
50); fica porque um bloco que escreve o `CREATE TABLE` diz o que vai fazer.

**O limite de componentes e quase inerte neste backlog**: os blocos nomeiam os
componentes por codigo (`AGR`, `PAY`, `OBS`) e quase nunca por caminho, e o
`componentes_de` le caminhos. Medido nos 22 prontos de 2026-11-08: zero componentes
lidos em todos os blocos olhados. A sobreposicao real desse dia (o KAM-083 e o KAM-084
a escreverem os mesmos *runbooks*) viu-se a ler, nao a contar.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fonte  # noqa: E402
import superficies as sup  # noqa: E402
import vagas  # noqa: E402

PREVE_MIGRACAO = re.compile(r"\bRLS\b|\btrigger|CREATE (TABLE|VIEW|FUNCTION)|ALTER TABLE")
ORDEM_DE_PRIORIDADE = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
ORDEM_DE_ESTIMATIVA = {"XS": 0, "S": 1, "M": 2, "L": 3, "XL": 4}


@dataclass
class Candidato:
    ticket: str
    dados: dict
    migracao: bool = False
    componentes: set[str] = field(default_factory=set)
    assuntos: list[str] = field(default_factory=list)
    motivo: str = ""

    def chave(self) -> tuple:
        d = self.dados
        return (ORDEM_DE_PRIORIDADE.get(d["prioridade"], 9), str(d["fase"]),
                ORDEM_DE_ESTIMATIVA.get(d["estimativa"], 9), self.ticket)


def antes_da_verificacao(bloco: str) -> str:
    """O texto do ticket sem a seccao de verificacao, que nomeia ficheiros que mudaram."""
    corte = bloco.find("### Verificação dos Critérios")
    return bloco[:corte] if corte >= 0 else bloco


def componentes_de(texto: str) -> set[str]:
    """Os componentes que o bloco nomeia: `services/x`, `packages/x`, `libs/x`, `tools/x`, `db`."""
    achados = set(re.findall(r"\b((?:services|packages|libs|tools)/[a-z0-9_-]+)", texto))
    if re.search(r"\bdb/", texto):
        achados.add("db")
    return achados


def prever(ticket: str, dados: dict, bloco: str | None) -> Candidato:
    texto = antes_da_verificacao(bloco or "")
    return Candidato(ticket, dados, migracao=bool(PREVE_MIGRACAO.search(texto)),
                     componentes=componentes_de(texto))


def escolher(candidatos: list[Candidato], n: int, migracoes_abertas: int) -> tuple[list[Candidato], list[Candidato]]:
    """Guloso pela prioridade, com o limite de uma migracao por fundir.

    Devolve `(lote, preteridos)`. Um preterido leva o motivo — o limite que o tirou —,
    para que quem le saiba que nao foi esquecido.
    """
    lote: list[Candidato] = []
    preteridos: list[Candidato] = []
    vaga_de_migracao = 1 - migracoes_abertas
    ocupados: set[str] = set()
    for c in sorted(candidatos, key=Candidato.chave):
        if len(lote) >= n:
            break
        if c.migracao and vaga_de_migracao <= 0:
            c.motivo = ("preve migracao, e a vaga esta tomada"
                        + (" por um PR aberto" if migracoes_abertas else " no lote"))
            preteridos.append(c)
            continue
        partilhados = c.componentes & ocupados
        if partilhados:
            c.motivo = f"partilha {', '.join(sorted(partilhados))} com o lote"
            preteridos.append(c)
            continue
        if c.migracao:
            vaga_de_migracao -= 1
        ocupados |= c.componentes
        lote.append(c)
    return lote, preteridos


# --- leitura da origem --------------------------------------------------------

def prs_abertos() -> list[dict]:
    """Os PR abertos. Uma falha (sem rede, sem `gh`) levanta e diz que fonte foi."""
    try:
        _, saida = fonte.correr("gh", "pr", "list", "--repo", fonte.REPO, "--state", "open",
                                "--limit", "200", "--json", "number,title,headRefName,files")
        return json.loads(saida)
    except (fonte.FalhaDoGit, OSError, ValueError) as erro:
        raise fonte.FalhaDoGit(f"titulos dos PR (gh pr list): {erro}") from erro


def ramos_remotos() -> list[str]:
    """Os ramos empurrados para a `publico`, pelo `ls-remote`, sem o `refs/heads/`."""
    try:
        saida = fonte.git("ls-remote", "--heads", fonte.REMOTO)
    except (fonte.FalhaDoGit, OSError) as erro:
        raise fonte.FalhaDoGit(f"ramos empurrados (ls-remote {fonte.REMOTO}): {erro}") from erro
    return [linha.split("\t", 1)[1].removeprefix("refs/heads/")
            for linha in saida.splitlines() if "\t" in linha]


INTERVALO = re.compile(r"KAM-(\d{3})\s*(?:a|até|–|—|\.\.|\s-)\s*(?:KAM-)?(\d{3})\b")
LISTA = re.compile(r"KAM-\d{3}((?:/\d{3})+)\b")
#: Marca, na origem, o numero que so um intervalo do titulo reclama.
DO_INTERVALO = "do intervalo no titulo"


def do_titulo(titulo: str) -> list[tuple[str, bool]]:
    """`(ticket, so_do_intervalo)` de um titulo, com as listas e os intervalos por extenso.

    O #351 chamava-se «... (KAM-313 a KAM-316)»: lido so pelos tokens, o 314 e o
    315 pareciam livres. Mas «passa de KAM-249 a KAM-251» (o KAM-241) e uma
    renumeracao, e o 250 nao e de ninguem: os do meio de um intervalo saem marcados.
    """
    tickets = {t: False for t in re.findall(r"KAM-\d{3}", titulo)}
    for resto in LISTA.findall(titulo):  # «KAM-145/146/147» (os #8 e #11)
        tickets.update((f"KAM-{n}", False) for n in resto.strip("/").split("/"))
    for de, ate in INTERVALO.findall(titulo):
        if 0 < int(ate) - int(de) <= 50:
            tickets.setdefault(f"KAM-{ate}", False)  # «KAM-314–316»: o fim esta escrito
            for n in range(int(de) + 1, int(ate)):
                tickets.setdefault(f"KAM-{n:03d}", True)
    return list(tickets.items())


def reclamacoes(prs: list[dict], ramos: list[str]) -> list[tuple[str, str]]:
    """`(ticket, origem)`: o `title` de cada PR, e o `ls-remote` so para os ramos sem PR.

    O nome do ramo de um PR mente depois de uma renumeracao (references/casos-medidos.md §0): conta-lo
    reclamava o numero antigo, que ficava por preencher, e o numero novo nunca
    ficava verde no `lint_refs`.
    """
    pares = [(t, f"PR #{pr['number']}" + (f" ({DO_INTERVALO})" if meio else ""))
             for pr in prs for t, meio in do_titulo(pr["title"])]
    cabecas = {pr.get("headRefName") for pr in prs}
    pares += [(t, f"ramo remoto {ramo}") for ramo in ramos if ramo not in cabecas
              for t in re.findall(r"KAM-\d{3}", ramo)]
    return pares


def reclamados() -> tuple[set[str], int, list[str]]:
    """`(tickets com PR ou ramo, PRs abertos com revisao nova, linhas para o relatorio)`."""
    prs = prs_abertos()
    tickets = {t for t, _ in reclamacoes(prs, ramos_remotos())}
    migracoes = 0
    linhas: list[str] = []
    for pr in prs:
        revisoes = [f["path"] for f in pr["files"] if sup.numero_de_revisao(f["path"])]
        if revisoes:
            migracoes += 1
            linhas.append(f"#{pr['number']} tem revisao nova: {', '.join(revisoes)}")
    return tickets, migracoes, linhas


def assuntos(ticket: str) -> list[str]:
    """Os *commits* da `main` com o ID **no assunto**.

    O `--grep` casa o corpo tambem, e um corpo cita tickets vizinhos: a primeira
    versao pos o KAM-033 «a ler» por um *commit* do KAM-032 que o nomeava no corpo.
    """
    saida = fonte.git("log", fonte.BASE, "-E", f"--grep={ticket}([^0-9]|$)",
                      "--format=%h %s")
    return no_assunto(ticket, saida.splitlines())


def no_assunto(ticket: str, linhas: list[str]) -> list[str]:
    """Das linhas `<sha> <assunto>`, as que tem o ID no assunto, e nao noutro numero."""
    padrao = re.compile(rf"\b{ticket}\b")
    return [linha for linha in linhas
            if " " in linha and padrao.search(linha.split(" ", 1)[1])]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-n", type=int, default=5, help="tamanho do lote")
    parser.add_argument("--ocupados", default="",
                        help="KAM-NNN separados por virgula: as sessoes a correr")
    parser.add_argument("--sem-fetch", action="store_true")
    args = parser.parse_args(argv)
    if not args.sem_fetch:
        fonte.actualizar_base()
    leitor = fonte.Arvore(fonte.BASE)
    tickets = vagas.backlog(leitor)
    feitos = vagas.fechados(leitor) & set(tickets)
    blocos = vagas.blocos(leitor)
    prontos = sorted(t for t in set(tickets) - feitos if tickets[t]["dependencias"] <= feitos)

    tomados, migracoes_abertas, notas = reclamados()
    tomados |= set(re.findall(r"KAM-\d{3}", args.ocupados))

    candidatos: list[Candidato] = []
    a_ler: list[Candidato] = []
    fora: list[str] = []
    for t in prontos:
        if t in tomados:
            fora.append(t)
            continue
        c = prever(t, tickets[t], blocos.get(t))
        c.assuntos = assuntos(t)
        (a_ler if c.assuntos else candidatos).append(c)

    lote, preteridos = escolher(candidatos, args.n, migracoes_abertas)

    print(f"base {fonte.git('rev-parse', '--short', fonte.BASE).strip()} — "
          f"{len(prontos)} prontos, {len(fora)} reclamados, {len(a_ler)} a ler, "
          f"{len(candidatos)} candidatos")
    for nota in notas:
        print(f"  {nota}")
    print(f"\nLOTE ({len(lote)}):")
    for c in lote:
        d = c.dados
        marca = "  MIGRACAO prevista: leva a vaga" if c.migracao else ""
        print(f"  {c.ticket}  {d['prioridade']} fase {d['fase']} {d['estimativa']:<2} "
              f"{d['titulo'][:60]}{marca}")
    if preteridos:
        print("\nPRETERIDOS (pelo limite, nao pela prioridade):")
        for c in preteridos:
            print(f"  {c.ticket}  {c.motivo}")
    if a_ler:
        print("\nA LER ANTES DE ESCOLHER — ja ha commit na main com o ID no assunto:")
        for c in a_ler:
            print(f"  {c.ticket}  {c.dados['titulo'][:60]}")
            for assunto in c.assuntos[:3]:
                print(f"      {assunto[:100]}")
    if fora:
        print(f"\nRECLAMADOS: {' '.join(fora)}")
    print("\nNo briefing de cada um: «se precisares de esquema novo e nao levas a vaga, "
          "para e diz-me». A previsao falha uma migracao em quatro.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
