"""CLI do gerador de configuracao do proxy (KAM-030).

    python -m llm_config --root . escrever    gera llm/litellm.config.yaml e o lock
    python -m llm_config --root . check       confirma que os dois estao em dia

O `check` e o que corre no *lint*: o passo `aliases` do `lint_arch` chama-o. O
`escrever` e o que uma pessoa corre depois de mexer nos aliases — e, por desenho,
**nao** sobe a versao sozinho: subir a versao e a decisao que o criterio 7
protege, e uma ferramenta que a tomasse tornava o *gate* um enfeite.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from . import (
    CONJUNTOS,
    PROD,
    AliasesInvalidos,
    BumpEmFalta,
    Conjunto,
    impressao,
    ler,
    render,
)


def _escrever_lf(caminho: Path, texto: str) -> None:
    """Escreve com LF. O `pathlib.write_text` poe CRLF em Windows."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(texto.encode("utf-8").replace(b"\r\n", b"\n"))


def _texto_do_lock(versao: str, hash_: str, conjunto: Conjunto = PROD) -> str:
    f_aliases = conjunto.aliases
    return (
        "# GERADO por `python -m llm_config --root . escrever`. NAO EDITAR A MAO.\n"
        "#\n"
        f"# Fixa o par (versao, hash do conteudo) de {f_aliases}. O hash **nao**\n"
        "# inclui a `versao`: e isso que torna «mudou o conteudo e nao a versao»\n"
        "# detectavel, que e o criterio 7 do KAM-030.\n"
        "#\n"
        "# Mudar o modelo atras de um alias e um *release*: sobe-se a `versao` em\n"
        f"# {f_aliases}, corre-se `escrever`, e os dois ficheiros gerados entram no\n"
        "# mesmo *commit*. O Gate 13 (eval golden PT-AO) e a outra metade do\n"
        "# criterio e nasce com o KAM-040.\n"
        "\n"
        "version: 1\n"
        f'versao: "{versao}"\n'
        f'sha256: "{hash_}"\n'
    )


def escrever(raiz: Path) -> int:
    """Gera a configuracao e o *lock*. **Recusa-se** se faltar o *bump*.

    **E aqui que o criterio 7 vive, e nao so no `check`.** A primeira versao
    desta funcao reescrevia o *lock* com a `versao` actual e o *hash* novo, pelo
    que o fluxo que a documentacao manda seguir — «mude o alias, corra
    `escrever`» — deixava o `check` conforme **sem *bump* nenhum**: o que o
    *lint* apanhava era «esqueceu-se de regenerar», que e outra coisa. Trocar
    `por_decidir` por um modelo a serio e correr `escrever` dava exit 0 com a
    versao em 1.0.0, e o proxy passava a servir um modelo que o artefacto
    versionado nunca nomeou. Encontrado pela revisao adversarial, medido.

    A guarda e simetrica a do `check` e **nao precisa do ramo base**: se existe
    um *lock* cuja `versao` e igual a dos aliases e cujo *hash* e **diferente**,
    entao o conteudo mudou depois de aquela versao ter sido fixada — e isso e
    exactamente o que o criterio proibe. Subir a versao e o que o autoriza.
    """
    for conjunto in _presentes(raiz):
        _escrever_um(raiz, conjunto)
    return 0


def _presentes(raiz: Path) -> tuple[Conjunto, ...]:
    """O de `prod` sempre; o de `staging` so se a fonte dele existir (KAM-275)."""
    return tuple(
        c for c in CONJUNTOS if c is PROD or (raiz / c.aliases).is_file()
    )


def _escrever_um(raiz: Path, conjunto: Conjunto) -> None:
    from kamba_yaml import YamlSubsetError, load_file

    f_aliases, f_config, f_lock = conjunto.aliases, conjunto.config, conjunto.lock
    dados = ler(raiz, conjunto)
    versao = str(dados["versao"])
    agora = impressao(dados, conjunto)

    caminho_lock = raiz / f_lock
    if caminho_lock.is_file():
        try:
            lock = load_file(caminho_lock)
        except YamlSubsetError:
            lock = {}
        if str(lock.get("versao", "")) == versao and str(lock.get("sha256", "")) != agora:
            raise BumpEmFalta(
                f"o conteudo de {f_aliases} mudou e a `versao` continua em {versao}. "
                "Um alias e um artefacto comportamental: mudar o modelo atras dele "
                "exige *bump* SemVer (criterio 7 do KAM-030). Suba a `versao` em "
                f"{f_aliases} e volte a correr este comando"
            )

    _escrever_lf(raiz / f_config, render(dados, conjunto, _tarifas(raiz, conjunto)))
    _escrever_lf(raiz / f_lock, _texto_do_lock(versao, agora, conjunto))
    print(f"llm_config: {f_config} e {f_lock} escritos (versao {versao})")


def check(raiz: Path) -> list[str]:
    """Os achados dos conjuntos presentes. Lista vazia significa conforme."""
    achados: list[str] = []
    for conjunto in _presentes(raiz):
        achados += _check_um(raiz, conjunto)
    return achados


def _check_um(raiz: Path, conjunto: Conjunto) -> list[str]:
    from kamba_yaml import YamlSubsetError, load_file

    f_aliases, f_config, f_lock = conjunto.aliases, conjunto.config, conjunto.lock
    achados: list[str] = []
    dados = ler(raiz, conjunto)
    versao = str(dados["versao"])

    caminho_config = raiz / f_config
    try:
        tarifas = _tarifas(raiz, conjunto)
    except AliasesInvalidos as excepcao:
        return [str(excepcao)]
    esperado = render(dados, conjunto, tarifas)
    if not caminho_config.is_file():
        achados.append(
            f"{f_config} nao existe. Corra `python -m llm_config --root . escrever`"
        )
    elif caminho_config.read_text(encoding="utf-8") != esperado:
        achados.append(
            f"{f_config} nao corresponde a {f_aliases} e ao precos.yaml: o proxy serviria um modelo, ou "
            "contaria um gasto, que os dois nao dizem. Corra "
            "`python -m llm_config --root . escrever`"
        )

    caminho_lock = raiz / f_lock
    if not caminho_lock.is_file():
        achados.append(f"{f_lock} nao existe. Corra `python -m llm_config --root . escrever`")
        return achados
    try:
        lock = load_file(caminho_lock)
    except YamlSubsetError as excepcao:
        achados.append(f"{f_lock}: ilegivel: {excepcao}")
        return achados

    achados += _achados_dos_precos(raiz, conjunto, tarifas)

    agora = impressao(dados, conjunto)
    guardado = str(lock.get("sha256", ""))
    versao_guardada = str(lock.get("versao", ""))
    if guardado != agora:
        if versao_guardada == versao:
            achados.append(
                f"o conteudo de {f_aliases} mudou e a `versao` continua em {versao}. "
                "Um alias e um artefacto comportamental: mudar o modelo atras dele "
                "exige *bump* SemVer (criterio 7 do KAM-030). Suba a versao e corra "
                "`python -m llm_config --root . escrever`"
            )
        else:
            achados.append(
                f"{f_lock} fixa a versao {versao_guardada} e {f_aliases} diz {versao}: "
                "o *lock* ficou atras. Corra `python -m llm_config --root . escrever`"
            )
    elif versao_guardada != versao:
        achados.append(
            f"{f_lock} e {f_aliases} discordam na versao ({versao_guardada} contra "
            f"{versao}) com o mesmo conteudo: uma das duas foi editada a mao"
        )
    return achados


def _modulo_dos_precos() -> Any:
    """O calculo de precos do projecto, que o AGR tambem usa."""
    import sys as _sys

    # A partir da arvore onde **esta ferramenta** vive, e nao da arvore que ela
    # linta. O calculo de precos e codigo do projecto (`kamba_agr.llm.precos`,
    # a mesma implementacao que o AGR usa, de proposito); o `llm/precos.yaml` e
    # dado da arvore-alvo. Confundir os dois fazia o `raiz` de um teste — que e
    # uma arvore temporaria com `llm/` e mais nada — nao ter onde achar o
    # modulo: tres baterias so passavam onde o `services/agr/src` estivesse no
    # `sys.path` por outra via, e nesta maquina estava, por um `kamba.pth` do
    # `.venv` feito a mao. No *runner* nao estava.
    servicos = str(Path(__file__).resolve().parents[2] / "services" / "agr" / "src")
    if servicos not in _sys.path:
        _sys.path.insert(0, servicos)
    from kamba_agr.llm import precos

    return precos


def _tarifas(raiz: Path, conjunto: Conjunto) -> dict[tuple[str, str], Any]:
    """O `precos.yaml` do conjunto. `AliasesInvalidos` com o caminho se nao se conseguir ler."""
    precos_mod = _modulo_dos_precos()
    ficheiro = f"{conjunto.pasta}/{precos_mod.FICHEIRO}"
    if not (raiz / ficheiro).is_file():
        raise AliasesInvalidos(f"{ficheiro} nao existe")
    try:
        return precos_mod.carregar(raiz / conjunto.pasta)
    except Exception as excepcao:  # noqa: BLE001 — a razao vai na mensagem
        raise AliasesInvalidos(f"{ficheiro}: {excepcao}") from excepcao


def _achados_dos_precos(
    raiz: Path, conjunto: Conjunto, tabela: dict[tuple[str, str], Any]
) -> list[str]:
    """O `llm/precos.yaml` tambem passa por maquina antes do arranque.

    **Nao passava, e e o ficheiro que decide o `custo_usd` de toda a linha de
    `dat.llm_call_log`** (achado 14 da revisao adversarial). Duas consequencias
    reais: um `entrada: "O.10"` com a letra O passava todos os *gates* e punha o
    AGR a sair com **7** no arranque seguinte, em producao; e baixar uma tarifa
    reescrevia o custo registado de todas as chamadas futuras sem *bump*, sem
    *lock* e sem rasto — e o DoD de custo apoia-se nesse numero.

    O ficheiro **nao** entra no *lock*: ele e um catalogo de candidatos (KAM-040)
    e muda quando um fornecedor muda a tarifa, que nao e um *release* do produto.
    O que se verifica e que se le, que as linhas estao completas, e que nenhuma
    tarifa **que um alias usa** esta expirada.
    """
    precos_mod = _modulo_dos_precos()
    dados = ler(raiz, conjunto)
    em_uso = {
        (str(f["fornecedor"]), str(f["modelo"])) for f in dados["fornecedores"]
    }
    try:
        precos_mod.sem_expirados(tabela, em_uso)
    except Exception as excepcao:  # noqa: BLE001 — a razao vai na mensagem
        return [str(excepcao)]
    # KAM-565: uma regiao custa mais, e sem o factor o custo registado ficava abaixo do pago.
    return [
        f"{conjunto.pasta}/{precos_mod.FICHEIRO}: {f['fornecedor']}/{f['modelo']} pede a regiao "
        f"{f['regiao']!r} e a linha dele nao diz o 'factor_us'"
        for f in dados["fornecedores"]
        if f.get("regiao") and (preco := tabela.get((str(f["fornecedor"]), str(f["modelo"])))) and preco.factor_us == 1
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="llm_config", description="Gerador da configuracao do proxy LiteLLM"
    )
    parser.add_argument("--root", type=Path, default=Path("."), help="raiz do repositorio")
    parser.add_argument("comando", choices=("escrever", "check"))
    args = parser.parse_args(argv)
    raiz = args.root.resolve()

    try:
        if args.comando == "escrever":
            return escrever(raiz)
        achados = check(raiz)
    except BumpEmFalta as excepcao:
        print(f"llm_config: {excepcao}", file=sys.stderr)
        return 1
    except AliasesInvalidos as excepcao:
        print(f"llm_config: aliases invalidos: {excepcao}", file=sys.stderr)
        return 2
    except OSError as excepcao:
        print(f"llm_config: erro de ficheiro: {excepcao}", file=sys.stderr)
        return 2

    if not achados:
        print("llm_config: aliases: conforme")
        return 0
    print(f"llm_config: aliases: {len(achados)} achado(s)", file=sys.stderr)
    for achado in achados:
        print(f"  - {achado}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
