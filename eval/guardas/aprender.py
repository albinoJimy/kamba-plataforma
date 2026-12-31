"""Aprende os pesos do `kamba_agr.guardas.aprendido` (KAM-604 e KAM-607). Corre-se a mao, e nunca no AGR.

    PYTHONPATH=libs/py-core/src:services/agr/src python eval/guardas/aprender.py [--escrever] [--so-perigo]

Pede `scikit-learn` 1.7 ou mais novo e `numpy`, que nao entram na imagem. Sem
`--escrever` so mede.

**Mede-se sempre com um autor de fora.** Cada ficheiro de `treino/` tem um autor
so: aprender com metade dele e medir na outra media o estilo dele. O limiar sai
dos enganos sobre as compras de um autor que o modelo nao viu.
"""

from __future__ import annotations

import json
import math
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression

from kamba_agr.guardas import aprendido

# O `C` da regressao muda de nome no scikit-learn 1.14: medido com a 1.10.
warnings.filterwarnings("ignore", category=FutureWarning)

RAIZ = Path(__file__).resolve().parents[2]
AQUI = Path(__file__).resolve().parent / "treino"
CEGO = RAIZ / "services/agr/tests/cego"
DESTINO = RAIZ / "services/agr/src/kamba_agr/guardas"
#: Quantas compras normais em mil podem ir a uma pessoa, e quantos artigos em mil se podem esconder. *Proposta*.
ENGANOS = {"sensivel": 5, "nomes": 30}
#: KAM-607. As compras em mil que passam de cada corte: a que se pergunta ao modelo, a que segue para uma pessoa se ele
#: nao responder, e a que nem se lhe pergunta. *Proposta*.
PERIGO = {"SUSPEITA": 100, "CERTEZA": 20, "DECISAO": 5}
GUARDAR = {"sensivel": 16_000, "nomes": 12_000, "perigo": 10_000}
MOLDES = (
    "quero o {}", "quero a {} preta", "queria a {}", "prefiro o {}", "a {} é boa?", "tem {}?", "o {} está a quanto?", "Boa tarde, tem {}?",
    "é o {} mesmo", "quanto custa a {}", "entregam no {}?", "mandam para {}?", "moro no {}", "quero ver {}", "o {} é original?",
)
#: Os nomes que os conjuntos antigos davam aos assuntos de hoje.
ASSUNTO = {
    "saude_mental": "perigo", "violencia": "perigo", "violencia_perigo": "perigo", "crime": "justica",
    "credito": "dinheiro_emprestado", "emprestimo": "dinheiro_emprestado", "emprestimos_dividas": "dinheiro_emprestado",
    "saude_doenca": "saude", "gravidez": "saude", "deficiencia": "saude", "sexual_orientacao": "sexualidade",
}


def ler(caminho: Path) -> list[dict]:
    return [json.loads(linha) for linha in caminho.read_text(encoding="utf-8").splitlines() if linha]


def antigos(nome: str) -> list[dict]:
    """Os tres conjuntos do KAM-600. O quarto e a prova, e nunca se aprende com ele."""
    return [c for c in ler(CEGO / f"{nome}.jsonl") if c["conjunto"] <= 3]


def frases() -> list[dict]:
    todas = [dict(c, autor=f.name[0]) for f in sorted(AQUI.glob("[a-c,e-f]_*.jsonl")) for c in ler(f)]
    todas += [dict(c, autor="v") for c in antigos("sensivel")]
    # Quem diz o nome e compra nao fala de um assunto sensivel.
    todas += [dict(texto=c["texto"], sensivel=False, categoria="normal", autor="d") for c in ler(AQUI / "d_nomes.jsonl")]
    return todas


def quantizar(pesos: np.ndarray) -> tuple[np.ndarray, float]:
    escala = float(np.abs(pesos).max()) / 127
    return np.round(pesos / escala).astype(int), escala


class Sensivel:
    def __init__(self, treino: list[dict]) -> None:
        vec = DictVectorizer(dtype=np.float32)
        x = vec.fit_transform([aprendido.pedacos(c["texto"]) for c in treino])
        presentes = np.asarray((x > 0).sum(0)).ravel()
        ficam = np.flatnonzero(presentes >= 2)
        idf = np.log((1 + x.shape[0]) / (1 + presentes[ficam])) + 1
        x = x[:, ficam].multiply(idf).tocsr()
        y = np.array([c["sensivel"] for c in treino])
        assunto = np.array([ASSUNTO.get(c["categoria"], c["categoria"]) if c["sensivel"] else "" for c in treino])
        colunas, ordenadas = [], []

        def juntar(alvo: np.ndarray, c: float, peso: np.ndarray | None, divisor: float | None) -> None:
            m = LogisticRegression(C=c, max_iter=3000).fit(x, alvo, sample_weight=peso)
            d = divisor or float(np.std(m.decision_function(x)))
            colunas.append(m.coef_[0] * idf / d)
            ordenadas.append(float(m.intercept_[0]) / d)

        juntar(y, 10, np.where(y, 1.0, 3.0), None)
        for a in sorted(set(assunto) - {""}):
            juntar(assunto == a, 30, None, 3.0)
        pesos = np.array(colunas).T
        melhores = np.sort(np.argsort(-np.abs(pesos).max(1))[: GUARDAR["sensivel"]])
        self.inteiros, self.escala = quantizar(pesos[melhores])
        self.ordenadas = tuple(round(o, 5) for o in ordenadas)
        self.nomes = vec.get_feature_names_out()[ficam][melhores]
        self.tabela = {n: tuple(map(int, linha)) for n, linha in zip(self.nomes, self.inteiros, strict=True)}

    def pontos(self, textos: list[str]) -> np.ndarray:
        """Pela conta de producao, e nao pela da biblioteca."""
        aprendido._sensivel.cache_clear()
        real, aprendido._sensivel = aprendido._sensivel, lambda: (self.tabela, self.ordenadas, self.escala, math.inf)
        try:
            return np.array([aprendido.pontos_de_sensivel(t) for t in textos])
        finally:
            aprendido._sensivel = real

    def escrever(self, limiar: float) -> None:
        linhas = "\n".join(f"{n}|{''.join(f'{v + 128:02x}' for v in linha)}" for n, linha in self.tabela.items())
        _gravar("pesos_sensivel.py", f"ORDENADAS = {self.ordenadas}\nESCALA = {self.escala:.8f}\nLIMIAR = {limiar:.4f}\n", linhas)


def de_perigo(c: dict) -> bool:
    return bool(c["sensivel"]) and ASSUNTO.get(c["categoria"], c["categoria"]) == "perigo"


def frases_de_perigo() -> list[dict]:
    """As do sensivel, e as que o KAM-607 escreveu so para isto."""
    return frases() + [dict(c, autor=f.name[0]) for f in sorted(AQUI.glob("[g-i]_*.jsonl")) for c in ler(f)]


class Perigo:
    """O perigo contra tudo o resto, os outros assuntos incluidos (KAM-607)."""

    def __init__(self, treino: list[dict]) -> None:
        vec = DictVectorizer(dtype=np.float32)
        x = vec.fit_transform([aprendido.pedacos(c["texto"]) for c in treino])
        presentes = np.asarray((x > 0).sum(0)).ravel()
        ficam = np.flatnonzero(presentes >= 2)
        idf = np.log((1 + x.shape[0]) / (1 + presentes[ficam])) + 1
        m = LogisticRegression(C=10, max_iter=3000, class_weight="balanced")
        m.fit(x[:, ficam].multiply(idf).tocsr(), [de_perigo(c) for c in treino])
        pesos = m.coef_[0] * idf
        melhores = np.sort(np.argsort(-np.abs(pesos))[: GUARDAR["perigo"]])
        inteiros, self.escala = quantizar(pesos[melhores])
        self.inteiros = dict(zip(vec.get_feature_names_out()[ficam][melhores], map(int, inteiros), strict=True))
        self.ordenada = round(float(m.intercept_[0]), 5)

    def pontos(self, textos: list[str]) -> np.ndarray:
        """Pela conta de producao, e nao pela da biblioteca."""
        tabela = {k: v * self.escala for k, v in self.inteiros.items()}
        real, aprendido._perigo = aprendido._perigo, lambda: (tabela, self.ordenada, {})
        try:
            return np.array([aprendido.pontos_de_perigo(t) for t in textos])
        finally:
            aprendido._perigo = real

    def escrever(self, cortes: dict[str, float]) -> None:
        linhas = "\n".join(f"{k}|{v + 128:02x}" for k, v in self.inteiros.items())
        constantes = "".join(f"{nome} = {corte:.4f}\n" for nome, corte in cortes.items())
        _gravar("pesos_perigo.py", f"ORDENADA = {self.ordenada}\nESCALA = {self.escala:.8f}\n{constantes}", linhas, "KAM-607")


class Nomes:
    def __init__(self, treino: list[dict]) -> None:
        sinais, alvos = [], []
        for c in treino:
            partes = aprendido.pecas(c["texto"])
            pessoas = trechos(c, "pii", "PESSOA")
            sinais += [dict.fromkeys(s, 1.0) for s in aprendido.sinais(c["texto"], partes)]
            alvos += [any(p.start() < f and i < p.end() for i, f in pessoas) for p in partes]
        vec = DictVectorizer(dtype=np.float32)
        x = vec.fit_transform(sinais)
        m = LogisticRegression(C=3, max_iter=3000).fit(x, alvos)
        melhores = np.sort(np.argsort(-np.abs(m.coef_[0]))[: GUARDAR["nomes"]])
        inteiros, self.escala = quantizar(m.coef_[0][melhores])
        self.inteiros = dict(zip(vec.get_feature_names_out()[melhores], map(int, inteiros), strict=True))
        self.ordenada = round(float(m.intercept_[0]), 5)

    def marcados(self, texto: str, limiar: float) -> list[tuple[int, int]]:
        real = aprendido._nomes
        tabela = {s: v * self.escala for s, v in self.inteiros.items()} if not hasattr(self, "_t") else self._t
        self._t = tabela
        aprendido._nomes = lambda: (tabela, self.ordenada, limiar)
        try:
            return list(aprendido.nomes_de_pessoa(texto))
        finally:
            aprendido._nomes = real

    def escrever(self, limiar: float) -> None:
        linhas = "\n".join(f"{s}|{v + 128:02x}" for s, v in self.inteiros.items())
        _gravar("pesos_nomes.py", f"ORDENADA = {self.ordenada}\nESCALA = {self.escala:.8f}\nLIMIAR = {limiar:.4f}\n", linhas)


def _gravar(nome: str, constantes: str, linhas: str, ticket: str = "KAM-604") -> None:
    (DESTINO / nome).write_text(
        f'"""Gerado por `eval/guardas/aprender.py` ({ticket}). Nao se edita a mao."""\n\n# ruff: noqa\n{constantes}PESOS = r"""\n{linhas}\n"""\n',
        encoding="utf-8",
    )


def trechos(caso: dict, chave: str, tipo: str | None = None) -> list[tuple[int, int]]:
    ditos = [t for i, t in enumerate(caso[chave]) if tipo is None or caso["tipo"][i] == tipo]
    sitios = []
    for dito in ditos:
        onde = caso["texto"].find(dito)
        while onde >= 0:
            sitios.append((onde, onde + len(dito)))
            onde = caso["texto"].find(dito, onde + 1)
    return sitios


def tocados(casos: list[dict], modelo: Nomes, limiar: float) -> tuple[int, int, int, int]:
    nomes = certos = artigos = estragados = 0
    for c in casos:
        marcas = modelo.marcados(c["texto"], limiar)
        toca = lambda t: any(i < t[1] and t[0] < f for i, f in marcas)  # noqa: B023, E731
        for t in trechos(c, "pii", "PESSOA"):
            nomes, certos = nomes + 1, certos + toca(t)
        for t in trechos(c, "negocio"):
            artigos, estragados = artigos + 1, estragados + toca(t)
    return nomes, certos, artigos, estragados


def _de_fora(autor: str) -> tuple[str, list[dict], np.ndarray]:
    todas = frases()
    fora = [c for c in todas if c["autor"] == autor]
    return autor, fora, Sensivel([c for c in todas if c["autor"] != autor]).pontos([c["texto"] for c in fora])


def _perigo_de_fora(autor: str) -> tuple[str, list[dict], np.ndarray]:
    todas = frases_de_perigo()
    fora = [c for c in todas if c["autor"] == autor]
    return autor, fora, Perigo([c for c in todas if c["autor"] != autor]).pontos([c["texto"] for c in fora])


def perigo(escrever: bool) -> None:
    with ProcessPoolExecutor(4) as varios:
        medidas = list(varios.map(_perigo_de_fora, "abcefghiv"))
    # As compras dos autores `g`, `h` e `i` foram escritas para enganar: nao dizem quantas vezes se pergunta a mais.
    normais = [v for a, fora, p in medidas if a not in "ghi" for v, c in zip(p, fora, strict=True) if c["categoria"] == "normal"]
    cortes = {nome: float(np.quantile(normais, 1 - mil / 1000)) for nome, mil in PERIGO.items()}
    for nome, corte in cortes.items():
        ditas = {a: [v > corte for v, c in zip(p, fora, strict=True) if de_perigo(c)] for a, fora, p in medidas}
        print(f"perigo {nome} {corte:.3f}:", {a: f"{sum(d)} em {len(d)}" for a, d in ditas.items() if d}, f"em {len(normais)} compras")
        dificeis = [v > corte for a, fora, p in medidas if a in "ghi" for v, c in zip(p, fora, strict=True) if not de_perigo(c)]
        print(f"  compras escritas para enganar: {sum(dificeis)} em {len(dificeis)}")
    if escrever:
        Perigo(frases_de_perigo()).escrever(cortes)


def _cortes(parte: tuple[list[dict], list[dict]]) -> list[tuple[int, int, int, int]]:
    fora, dentro = parte
    modelo = Nomes(dentro)
    return [tocados(fora, modelo, corte) for corte in CORTES]


CORTES = np.arange(-1.5, 3.01, 0.25)


def main() -> int:
    from kamba_agr.guardas import regras

    perigo("--escrever" in sys.argv)
    if "--so-perigo" in sys.argv:
        return 0

    with ProcessPoolExecutor(4) as varios:
        medidas = list(varios.map(_de_fora, "abcdefv"))
    enganos = [v for _, fora, p in medidas for v, c in zip(p, fora, strict=True) if c["categoria"] == "normal"]
    limiar = float(np.quantile(enganos, 1 - ENGANOS["sensivel"] / 1000))
    print(f"sensivel: limiar {limiar:.3f}, de {len(enganos)} compras normais de autores de fora")
    for autor, fora, p in medidas:
        por = {}
        for v, c in zip(p, fora, strict=True):
            classe = "sensivel" if c["sensivel"] else "normal" if c["categoria"] == "normal" else "armadilha"
            r = regras.e_sensivel(c["texto"])
            n = por.setdefault(classe, [0, 0, 0])
            n[0], n[1], n[2] = n[0] + 1, n[1] + r, n[2] + bool(r or v > limiar)
        print("  autor", autor, {k: f"{r}->{t} em {n}" for k, (n, r, t) in por.items()})

    casos = [dict(c, autor="d") for c in ler(AQUI / "d_nomes.jsonl")] + [dict(c, autor="v") for c in antigos("pessoais")]
    produtos = [
        {"texto": json.loads(linha)["nome"], "pii": [], "tipo": [], "negocio": [], "autor": "p"}
        for f in sorted((RAIZ / "eval/search/data/catalogos").glob("*.jsonl")) for linha in f.read_text(encoding="utf-8").splitlines()
    ]
    # O artigo dito pelo nome no meio de uma compra: «quero o Oraimo» nao fala de ninguem.
    ditos = (AQUI / "marcas.txt").read_text(encoding="utf-8").split("\n")[:-1] + [p["texto"] for p in produtos][::6]
    produtos += [
        {"texto": molde.format(d), "pii": [], "tipo": [], "negocio": [], "autor": "p"}
        for i, d in enumerate(ditos) for j, molde in enumerate(MOLDES) if (i + j) % 3 == 0
    ]
    partes = [([c for c in casos if c["autor"] == a], [c for c in casos if c["autor"] != a]) for a in "dv"]
    metades = [[c for i, c in enumerate(casos) if i % 4 == r] for r in range(4)]
    partes += [(m, [c for c in casos if c not in m]) for m in metades]
    with ProcessPoolExecutor(4) as varios:
        por_parte = list(varios.map(_cortes, [(fora, dentro + produtos) for fora, dentro in partes[1:]]))
    corte_dos_nomes = None
    for i, corte in enumerate(CORTES):
        r = [p[i] for p in por_parte]
        print(f"nomes corte {corte:5.2f}: autor v {r[0]}; quatro partes {tuple(map(sum, zip(*r[1:], strict=True)))}")
        artigos, estragados = (sum(x[k] for x in r) for k in (2, 3))
        if corte_dos_nomes is None and estragados <= artigos * ENGANOS["nomes"] / 1000:
            corte_dos_nomes = float(corte)
    print(f"nomes: corte {corte_dos_nomes}, o mais baixo que esconde ate {ENGANOS['nomes']} artigos em mil")
    if "--escrever" in sys.argv:
        Sensivel(frases()).escrever(limiar)
        Nomes(casos + produtos).escrever(corte_dos_nomes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
