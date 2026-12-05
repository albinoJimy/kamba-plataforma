"""TEMPORARIO (KAM-306): aplica UMA mutacao e exige que cada ensaio-alvo fique vermelho.

    python kam306_mutacoes.py <id>        (de dentro de tools/ nao; da raiz)
    python kam306_mutacoes.py --ids       lista os ids em JSON

Sai antes do commit final.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
SC = "supply_chain.tests.test_canario_e_cli"
LR_CLI = "lint_refs.tests.test_cli"
LR_SEC = "lint_refs.tests.test_seccoes"
CP = "compose_prod.tests.test_canario"
LP = "log_policy.tests.test_lint.TestRepositorio"
CL = "canon_lint.tests.test_repositorio.TestRepositorioReal"
IS = "isolamento.tests.test_baterias.TestAsListasCoincidemComAEnumeracao"

MUTACOES = {
    "S1-cli-nao-chama-o-canario": (
        "supply_chain/cli.py", "            return canario.main(raiz)", "            return 0",
        [f"{SC}.TestCLISobreORepositorio.test_canario_pela_cli"]),
    "S2-imagem-sem-digest-passa": (
        "supply_chain/imagens.py", "        if partes.digest is None:", "        if False:",
        [f"{SC}.TestCanario.test_o_canario_passa_sobre_o_repositorio",
         f"{SC}.TestCLISobreORepositorio.test_canario_pela_cli"]),
    "R1-check-sai-1-sobre-o-repositorio": (
        "lint_refs/cli.py", "        achados, estatisticas = verificar(raiz)\n",
        "        achados, estatisticas = verificar(raiz)\n        achados = achados or ['mutante']\n",
        [f"{LR_SEC}.TestCanarios.test_o_conjunto_como_esta_faz_o_check_sair_0"]),
    "R1b-check-varre-outra-raiz": (
        "lint_refs/cli.py", "        achados, estatisticas = verificar(raiz)\n",
        "        achados, estatisticas = verificar(raiz / 'specs')\n",
        [f"{LR_SEC}.TestCanarios.test_o_conjunto_como_esta_faz_o_check_sair_0"]),
    "R2-por-serie-a-zero": (
        "lint_refs/cli.py", '        "por_serie": por_serie,', '        "por_serie": {"KAM": 0, "ADR": 0, "D": 0},',
        [f"{LR_CLI}.TestRepositorio.test_varre_uma_quantidade_plausivel"]),
    "R3-enderecaveis-a-zero": (
        "lint_refs/cli.py", "            enderecaveis += 1", "            enderecaveis += 0",
        [f"{LR_SEC}.TestCanarios.test_o_varrimento_cobre_uma_quantidade_plausivel"]),
    "R4-avisos-somem": (
        "lint_refs/cli.py", '        "avisos": avisos,', '        "avisos": [],',
        [f"{LR_CLI}.TestRepositorio.test_os_avisos_sao_so_prazos"]),
    "R5-excepcoes-ignoradas": (
        "lint_refs/cli.py",
        "            if excepcoes.permite(relativo, ocorrencia.identificador):\n                continue\n\n            # A serie",
        "            if False:\n                continue\n\n            # A serie",
        [f"{LR_CLI}.TestRepositorio.test_o_repositorio_passa_o_gate_3",
         f"{LR_SEC}.TestCanarios.test_o_conjunto_como_esta_faz_o_check_sair_0"]),
    "C1-cli-nao-chama-o-canario": (
        "compose_prod/cli.py", "        falhas, numeros = canario.correr(_raiz(argumentos))",
        '        falhas, numeros = [], {"cobertos": 34, "casos": 34, "regras_exercitadas": 9, "regras": 9}',
        [f"{CP}.TestCanario.test_a_cli_do_canario_sai_zero"]),
    "C2-imagem-por-etiqueta-passa": (
        "compose_prod/lint.py", '        if "@sha256:" not in valor:', "        if False:",
        [f"{CP}.TestCanario.test_todas_as_mutacoes_mordem",
         f"{CP}.TestCanario.test_a_cli_do_canario_sai_zero"]),
    "L1-console-deixa-de-ser-visto": (
        "log_policy/lint.py", "        (CONSOLE, _CONSOLE),\n", "",
        [f"{LP}.test_um_console_log_num_servico_fica_vermelho",
         f"{LP}.test_cada_regra_em_cada_sitio_do_ambito"]),
    "L2-print-deixa-de-ser-visto": (
        "log_policy/lint.py", "        if isinstance(no, ast.Name) and no.id in _NOMES_DE_PRINT:", "        if False:",
        [f"{LP}.test_um_print_no_agr_fica_vermelho",
         f"{LP}.test_cada_regra_em_cada_sitio_do_ambito"]),
    "K1-colunas-a-zero": (
        "canon_lint/ddl.py", "        self.colunas += outra.colunas", "        self.colunas += 0",
        [f"{CL}.test_e_passa_tendo_lido_o_ddl_real_e_nao_por_nao_o_ter_visto"]),
    "K2-extensoes-todas-por-usar": (
        "canon_lint/cli.py",
        "    por_usar = [e for e in saber.extensoes.entradas if (e.tipo, e.nome) not in saber.extensoes.usadas]",
        "    por_usar = list(saber.extensoes.entradas)",
        [f"{CL}.test_o_repositorio_passa"]),
}


def main(argv: list[str]) -> int:
    if argv[1] == "--ids":
        print(json.dumps([m for m in MUTACOES if MUTACOES[m][1] is not None]))
        return 0
    nome = argv[1]
    ficheiro, velho, novo, alvos = MUTACOES[nome]
    caminho = RAIZ / "tools" / ficheiro
    texto = caminho.read_text(encoding="utf-8")
    assert texto.count(velho) == 1, f"{nome}: o texto aparece {texto.count(velho)} vezes"
    caminho.write_text(texto.replace(velho, novo), encoding="utf-8")
    r = subprocess.run(
        [sys.executable, "-m", "unittest", *alvos], cwd=RAIZ / "tools",
        capture_output=True, text=True,
    )
    saida = r.stdout + r.stderr
    vermelhos = set(re.findall(r"^(?:FAIL|ERROR): (\w+) \(([\w.]+)\)", saida, re.M))
    vermelhos = {f"{classe}" if classe.endswith(teste) else f"{classe}.{teste}" for teste, classe in vermelhos}
    vivos = [a for a in alvos if a not in vermelhos]
    print(re.findall(r"^Ran .*$", saida, re.M))
    for alvo in alvos:
        print(f"KAM306-MUT {nome} {'MORTA ' if alvo in vermelhos else 'VIVA  '} {alvo}")
    if vivos:
        print(saida[-3000:])
    return 1 if vivos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
