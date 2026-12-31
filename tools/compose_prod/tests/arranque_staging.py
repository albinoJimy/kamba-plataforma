"""O que o arranque do `gwy` e do `agr` exige, lido do codigo deles (KAM-273).

Nada se copia: os nomes saem do `server.ts` e do `__main__.py`. Uma leitura do
ambiente por uma via que aqui nao se conhece **levanta**, para que uma exigencia
nova nao passe ao lado do ensaio.
"""

from __future__ import annotations

import ast
import contextlib
import re
from pathlib import Path

from supply_chain import arvore_yaml

RAIZ = Path(__file__).resolve().parents[3]
GWY = RAIZ / "services/gwy/src"
AGR = RAIZ / "services/agr/src/kamba_agr"
STORAGE = RAIZ / "libs/py-core/src/kamba_core/storage/config.py"


class ExigenciaPorLer(AssertionError):
    """O codigo le o ambiente de uma forma que este leitor nao conhece."""


def segredo(ref: str) -> str:
    return "KAMBA_SECRET_" + ref.upper()


def _constantes_ts(*ficheiros: Path) -> dict[str, str]:
    return {
        nome: valor
        for f in ficheiros
        for nome, valor in re.findall(
            r"(?m)^(?:export )?const ([A-Z_]+) = \"([^\"]+)\";", f.read_text(encoding="utf-8")
        )
    }


#: O que o `server.ts` do gwy le sem exigir. `nome` e o argumento do `exigir`.
OPCIONAIS_DO_GWY = {"nome", "HOST", "VARIAVEL_DA_PORTA_DAS_METRICAS"}


def exigido_pelo_gwy(texto: str | None = None) -> set[str]:
    texto = (GWY / "server.ts").read_text(encoding="utf-8") if texto is None else texto
    nomes = _constantes_ts(GWY / "server.ts", GWY / "segredos.ts")
    obrigatorios = re.search(r"obrigatorios: \[([^\]]+)\]", texto)
    if obrigatorios is None:
        raise ExigenciaPorLer("gwy: nao ha lista de obrigatorios")
    refs = {n.strip() for n in obrigatorios[1].split(",") if n.strip()}
    directos = {a or b for a, b in re.findall(r"process\.env(?:\.(\w+)|\[([^\]]+)\])", texto)}
    if directos != OPCIONAIS_DO_GWY:
        raise ExigenciaPorLer(f"gwy: process.env {sorted(directos ^ OPCIONAIS_DO_GWY)}")
    pedidos = set(re.findall(r"\bsecrets\.(?:get|getRing)\(([^)]*)\)", texto))
    if not pedidos <= refs:
        raise ExigenciaPorLer(f"gwy: segredo fora dos obrigatorios {sorted(pedidos - refs)}")
    exigidos = set(re.findall(r"\bexigir\(([^):]*)\)", texto))
    if not exigidos | refs <= set(nomes):
        raise ExigenciaPorLer(f"gwy: {sorted((exigidos | refs) - set(nomes))}")
    return {nomes[n] for n in exigidos} | {segredo(nomes[n]) for n in refs}


def constantes_py(ficheiro: Path) -> dict[str, object]:
    valores: dict[str, object] = {}
    for no in ast.parse(ficheiro.read_text(encoding="utf-8")).body:
        alvos = no.targets if isinstance(no, ast.Assign) else [no.target] if isinstance(no, ast.AnnAssign) else []
        for alvo in alvos:
            if isinstance(alvo, ast.Name) and no.value is not None:
                with contextlib.suppress(ValueError):
                    valores[alvo.id] = ast.literal_eval(no.value)
    return valores


#: O que o `__main__.py` do agr le do ambiente, com valor por omissao ou recusa propria.
LIDAS_PELO_AGR = {
    "VARIAVEL_DO_COM", "llm_aliases.VARIAVEL_DA_PASTA", "VARIAVEL_DO_PROXY", "VARIAVEL_DE_AMBIENTE",
    # KAM-329: o `KAMBA_HND_URL`, opcional (sem ele fica o `ProvedorPorLigar`).
    "VARIAVEL_DO_HND",
    # KAM-358: o `KAMBA_JORNADA_DO_VENDEDOR`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DA_JORNADA",
    # KAM-356: o `KAMBA_PAGINACAO_DO_VENDEDOR`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DA_PAGINACAO",
    # KAM-392: o `KAMBA_CARRINHO_DE_VARIAS_LINHAS`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DAS_VARIAS_LINHAS",
    # KAM-393: o `KAMBA_CARRINHO_GUARDADO`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DO_CARRINHO_GUARDADO",
    # KAM-394: o `KAMBA_IDENTIFICACAO_DO_CLIENTE`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DA_IDENTIFICACAO",
    # KAM-576: a `KAMBA_COPIA_DOS_DADOS`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DA_COPIA",
    # KAM-395: o `KAMBA_ENTREGA_AO_DOMICILIO`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DA_ENTREGA",
    # KAM-458: o `KAMBA_TRADUTOR_DE_ESCOLHAS`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DO_TRADUTOR",
    # KAM-409: o `KAMBA_CONSULTA_DA_ENCOMENDA`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DA_CONSULTA_DA_ENCOMENDA",
    # KAM-397: o `KAMBA_PONTOS_DE_LEVANTAMENTO`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DOS_PONTOS",
    # KAM-400: o `KAMBA_MEIOS_DE_PAGAMENTO`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DOS_MEIOS",
    # KAM-401: o `KAMBA_NUMERARIO`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DO_NUMERARIO",
    # KAM-434: o `KAMBA_AVISOS_AO_DONO`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DOS_AVISOS_AO_DONO",
    # KAM-403: a `KAMBA_PAGAMENTOS_INCOMPLETOS`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DOS_INCOMPLETOS",
    # KAM-553: a `KAMBA_AVISOS_FORA_DA_JANELA`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DOS_AVISOS_FORA_DA_JANELA",
    # KAM-407: a `KAMBA_COMPROVATIVO_DA_VENDA`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DO_COMPROVATIVO",
    # KAM-398: o `KAMBA_REVISAO_DA_ENCOMENDA`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DA_REVISAO",
    # KAM-433: a `KAMBA_SEGUNDA_PESSOA`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DA_SEGUNDA_PESSOA",
    # KAM-410: a `KAMBA_CONFIRMAR_NO_PAINEL`, opcional (sem ela a flag fica desligada).
    "pagamento_no_painel.VARIAVEL_DE_CONFIRMAR_NO_PAINEL",
    # KAM-416: o `KAMBA_ESTADO_DA_VENDA`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DO_ESTADO_DA_VENDA",
    # KAM-383: o `KAMBA_MENU_DE_ENTRADA`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DO_MENU_DE_ENTRADA",
    # KAM-388: o `KAMBA_FICHA_DO_PRODUTO`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DA_FICHA",
    # KAM-362: a `KAMBA_FOTO_DO_PRODUTO`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DA_FOTO",
    # KAM-402: a `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DO_COMPROVATIVO_DE_TRANSFERENCIA",
    # KAM-412: a `KAMBA_INDICADORES`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DOS_INDICADORES",
    # KAM-390: o `KAMBA_ESGOTADOS_NO_FIM`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DOS_ESGOTADOS_NO_FIM",
    # KAM-386: a `KAMBA_FILTROS_DA_PESQUISA`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DOS_FILTROS",
    # KAM-387: a `KAMBA_AJUDA_NA_PESQUISA`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DA_AJUDA",
    # KAM-440: a `KAMBA_ENCOMENDA_INCERTA`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DA_ENCOMENDA_INCERTA",
    # KAM-385: a `KAMBA_CODIGO_DO_ARTIGO`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DO_CODIGO_DO_ARTIGO",
    # KAM-415: a `KAMBA_PESQUISA_POR_DESCRICAO`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DA_DESCRICAO",
    # KAM-587: a `KAMBA_ESTADO_DA_CONVERSA`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DO_ESTADO_DA_CONVERSA",
    # KAM-612: a `KAMBA_PASSOS_DO_TURNO`, opcional (sem ela nada se mede).
    "VARIAVEL_DOS_PASSOS",
    # KAM-389: a `KAMBA_VARIANTES`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DAS_VARIANTES",
    # KAM-413: a `KAMBA_SUGESTOES`, opcional (sem ela a flag fica desligada).
    "VARIAVEL_DAS_SUGESTOES",
    # KAM-361: o `KAMBA_PAGAMENTO_DEPOIS_DO_REGISTO`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DO_PAGAMENTO_DEPOIS_DO_REGISTO",
    # Emenda ao KAM-318: o `KAMBA_PAGUEI_ESCOLHE_O_PEDIDO`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DO_PAGUEI_ESCOLHE_O_PEDIDO",
    # KAM-368: o `KAMBA_AVISO_AO_DONO_QUANDO_VOLTA`, opcional (sem ele a flag fica desligada).
    "VARIAVEL_DO_AVISO_QUANDO_VOLTA",
    # KAM-359: o `KAMBA_CLASSIFICADORES_DO_VENDEDOR`, opcional (sem ele ficam por ligar).
    "VARIAVEL_DOS_CLASSIFICADORES",
}


def exigido_pelo_agr(texto: str | None = None) -> set[str]:
    """Os segredos do `Secrets.arrancar`, as variaveis da base e as do armazenamento."""
    texto = (AGR / "__main__.py").read_text(encoding="utf-8") if texto is None else texto
    arvore = ast.parse(texto)
    #: `nome local -> (modulo, nome la)`; nome la a `None` e o modulo inteiro.
    origem: dict[str, tuple[Path, str | None]] = {}
    lidas: set[str] = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.ImportFrom) and no.level == 1:
            pasta = AGR.joinpath(*(no.module or "").split("."))
            for a in no.names:
                modulo = pasta / f"{a.name}.py"
                origem[a.asname or a.name] = (
                    (modulo, None) if modulo.is_file() else (pasta.with_suffix(".py"), a.name)
                )
        if isinstance(no, ast.Subscript) and "environ" in ast.unparse(no.value):
            raise ExigenciaPorLer(f"agr: {ast.unparse(no)}")
        # `os.environ.get(...)`, tambem com `(x if ... else os.environ)` por receptor.
        if (
            isinstance(no, ast.Call) and isinstance(no.func, ast.Attribute)
            and not isinstance(no.func.value, ast.Call) and "os.environ" in ast.unparse(no.func.value)
        ):
            if no.func.attr != "get":
                raise ExigenciaPorLer(f"agr: {ast.unparse(no)}")
            lidas.add(ast.unparse(no.args[0]))
        if isinstance(no, ast.Call) and ast.unparse(no.func) in ("os.getenv", "getenv"):
            raise ExigenciaPorLer(f"agr: {ast.unparse(no)}")
    if lidas != LIDAS_PELO_AGR:
        raise ExigenciaPorLer(f"agr: {sorted(lidas ^ LIDAS_PELO_AGR)}")
    chamada = next(
        no for no in ast.walk(arvore)
        if isinstance(no, ast.Call) and ast.unparse(no.func) == "Secrets.arrancar"
    )
    lista = next(k.value for k in chamada.keywords if k.arg == "obrigatorios")
    refs: set[str] = set()
    for no in ast.walk(lista):
        if isinstance(no, ast.Attribute) and isinstance(no.value, ast.Name):
            modulo, nome = origem[no.value.id][0], no.attr
        elif isinstance(no, ast.Name) and no.id.isupper():
            modulo, nome = origem[no.id]
        elif isinstance(no, ast.Constant) and no.value != "dev":
            raise ExigenciaPorLer(f"agr: um obrigatorio por literal, {no.value!r}")
        else:
            continue
        valor = constantes_py(modulo)[nome]
        refs |= {valor} if isinstance(valor, str) else set(valor)
    da_base = {v for n, v in constantes_py(AGR / "ligacao.py").items() if n.startswith("VAR_")}
    sto = constantes_py(STORAGE)
    do_sto = {v for n, v in sto.items() if n.startswith("VAR_")} - {sto["VAR_APD_REF"]}
    return {segredo(r) for r in refs} | da_base | do_sto | {constantes_py(AGR / "__main__.py")["VARIAVEL_DE_AMBIENTE"]}


def ambiente_de(compose: str, servico: str) -> dict[str, str]:
    documento = arvore_yaml.ler(compose)
    servicos = documento.mapa(documento.mapa(documento.raiz)["services"])
    return {
        nome: no.texto() for nome, no in documento.mapa(documento.mapa(servicos[servico])["environment"]).items()
    }


def por_dar(compose: str, servico: str, exigido: set[str]) -> list[str]:
    """O que o servico exige e o compose nao da, ou da com valor por omissao.

    Um segredo e a propria variavel, obrigatoria: trocar dois segredos, ou dar um
    valor por omissao, e o que aqui nao passa.
    """
    dado = ambiente_de(compose, servico)
    achados = []
    for nome in sorted(exigido):
        valor = dado.get(nome, "")
        if nome.startswith("KAMBA_SECRET_"):
            serve = re.fullmatch(r"\$\{" + nome + r":\?[^}]+\}", valor) is not None
        else:
            serve = valor != "" and re.search(r"\$\{\w+(?!\w|:\?)", valor) is None
        if not serve:
            achados.append(nome)
    return achados


EXIGIDO = {"gwy": exigido_pelo_gwy, "agr": exigido_pelo_agr}
