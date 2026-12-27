"""O que a pesquisa por descricao acerta, contra a mesma pesquisa sem ela (KAM-415).

Medicao e nao gate: semeia os catalogos dos tres conjuntos de `tools/eval_search/descricoes.py` numa base **descartavel**,
ja migrada, e imprime por grupo de perguntas o que cada pesquisa mostra. Os conjuntos «cegas» so foram cegos na primeira
corrida: os numeros dela estao em `docs/evidencia/KAM-415.md`.

`python medir_descricoes.py [--falhas]`, com o ambiente do gate 8 (`KAMBA_DB_*` e as palavras-passe locais).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
for pasta in ("tools", "libs/py-core/src"):
    sys.path.insert(0, str(RAIZ / pasta))

import golden_search  # noqa: E402
import ligacao  # noqa: E402

COLUNAS = ("perguntas", "responde", "algum certo", "primeiro certo", "primeiro errado", "errado e dado como certo")


def _semear(admin, app, conjunto: str, catalogos: dict[str, dict[str, str]]) -> dict[str, str]:
    from eval_search import dataset

    produtos = {
        f"{conjunto}:{loja}": [
            {"sku": ref, "product_ref": ref, "nome": nome, "preco_tipo": "fixo", "preco_minor": 1_000_000 + i * 1_000}
            for i, (ref, nome) in enumerate(artigos.items())
        ]
        for loja, artigos in catalogos.items()
    }
    de_sempre = dataset.ler_catalogo
    dataset.ler_catalogo = produtos.__getitem__  # o semeador do `golden_search`, com outros catalogos
    try:
        tenants, _ = golden_search._semear(admin, golden_search._Cliente(app), list(produtos))
    finally:
        dataset.ler_catalogo = de_sempre
    return {chave.partition(":")[2]: tenant for chave, tenant in tenants.items()}


def medir(app, tenants: dict[str, str], perguntas, falhas: bool) -> tuple[dict, list[float]]:
    from kamba_core.idx import descricao, pesquisa

    conta: dict[tuple[str, str], list[int]] = {}
    tempos: list[float] = []
    for q in perguntas:
        tenant = tenants[q.catalogo]
        antes = pesquisa.procurar(app, tenant, q.texto, com_filtros=True, esgotados_no_fim=True)
        inicio = time.perf_counter()
        depois = descricao.completar(app, tenant, q.texto, antes, tecto_ms=500)
        tempos.append((time.perf_counter() - inicio) * 1_000)
        for quando, procura in (("sem", antes), ("com", depois)):
            vistos = [linha["sku"] for linha, _ in procura.linhas]
            certo = bool(vistos) and vistos[0] in q.certos
            errado = bool(vistos) and not certo
            linha = conta.setdefault((q.grupo, quando), [0] * len(COLUNAS))
            valores = (True, bool(vistos), bool(set(vistos) & set(q.certos)), certo, errado, errado and not procura.so_parecidos)
            for i, valor in enumerate(valores):
                linha[i] += valor
            if falhas and quando == "com" and (errado or (q.certos and not certo)):
                print(f"  {q.qid} {q.texto!r}: {vistos}")
    return conta, sorted(tempos)


def main() -> int:
    opcoes = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    opcoes.add_argument("--falhas", action="store_true", help="imprime cada pergunta que falhou")
    falhas = opcoes.parse_args().falhas
    from eval_search import dataset, descricoes

    admin, app = ligacao.ligar("admin"), ligacao.ligar("app")
    admin.autocommit = app.autocommit = True
    minhas = descricoes.ler()
    conjuntos = {
        "proprias": (
            {c: {str(p["sku"]): str(p["nome"]) for p in dataset.ler_catalogo(c)} for c in {q.catalogo for q in minhas}}, minhas,
        ),
        **{f"cegas-{n}": descricoes.cegas(n) for n in (1, 2, 3)},
    }
    for conjunto, (catalogos, perguntas) in conjuntos.items():
        app.autocommit = True
        tenants = _semear(admin, app, conjunto, catalogos)
        app.autocommit = False
        conta, tempos = medir(app, tenants, perguntas, falhas)
        print(f"{conjunto}: a mais por pesquisa, p50 {tempos[len(tempos) // 2]:.0f} ms, p95 {tempos[int(len(tempos) * 0.95)]:.0f} ms")
        for (grupo, quando), linha in conta.items():
            print(f"  {grupo:9} {quando}: " + ", ".join(f"{c} {v}" for c, v in zip(COLUNAS, linha, strict=True)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
