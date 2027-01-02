"""O corredor da prova por mutacao, sem base de dados (KAM-142).

A prova por mutacao e o instrumento que mede os testes, e por isso **tem de
ser medido**. Ja falhou duas vezes pela razao errada: no KAM-004 dava dez
apanhadas em dez porque a copia nao importava (hoje ha linha de base
obrigatoria), e a revisao do KAM-142 mostrou que uma falha por carga da maquina
contaria como «apanhada» — que e o mesmo defeito, vestido de outra forma.

Estes testes nao levantam nada: exercitam a classificacao da saida e a escolha
pelo filtro, que sao as duas decisoes onde o instrumento pode mentir.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import mutacoes

#: Estamos no repositorio, e nao dentro de uma copia de mutacao?
#:
#: Esta bateria corre **tambem** dentro de uma copia: a suite `tests` e ela
#: mesma mutada, e lá a `RAIZ` do corredor e a raiz da copia — uma arvore
#: parcial, sem `tools/supply_chain`, sem `docs/tecnica/` e sem a maioria dos
#: 142 ficheiros que a lista altera. Os testes que afirmam coisas sobre o
#: **repositorio** nao tem lá o que medir, e saltam.
#:
#: O marcador e o `.git`: nenhuma receita o copia. Num *worktree* e um ficheiro
#: e nao uma pasta, e por isso `exists` e nao `is_dir`.
#: **Nao se usa `skipUnless`**: o `gate_bd` recusa testes saltados — «num gate,
#: saltar e falhar», e tem razao, porque um salto e uma verificacao que nao
#: aconteceu e que ninguem conta. Os testes desta classe **nao se definem** numa
#: arvore parcial, e assim nao ha salto nenhum para contar.
NO_REPOSITORIO = (mutacoes.RAIZ / ".git").exists()



def gate_bd_suites() -> tuple[str, ...]:
    """O `SUITES` do `gate_bd.py`, lido sem importar o modulo.

    Importa-lo aqui traria o `docker`, o `signal` e os efeitos de arranque dele
    para dentro desta bateria, que corre tambem numa copia de mutacao. O
    `SUITES` e uma tupla de literais no topo do ficheiro: le-se pelo AST, que e
    o mesmo caminho que o *gate* 3b usa para ler as revisoes sem as executar.
    """
    import ast

    fonte = (mutacoes.RAIZ / "db" / "gate_bd.py").read_text(encoding="utf-8")
    for no in ast.parse(fonte).body:
        if isinstance(no, ast.Assign) and any(
            isinstance(alvo, ast.Name) and alvo.id == "SUITES" for alvo in no.targets
        ):
            return tuple(ast.literal_eval(no.value))
    raise AssertionError("nao encontrei o SUITES no db/gate_bd.py")


class TestClassificar(unittest.TestCase):
    FALHA = "FAIL: test_a_politica_e_a_tenant_iso (tests_isolamento.test_x05.Catalogo)\n"
    ERRO = "ERROR: test_resolve_o_tenant (tests_isolamento.test_resolver.TestResolver)\n"

    def test_codigo_zero_e_sobrevivente(self) -> None:
        self.assertEqual(mutacoes.classificar(0, "Ran 64 tests\nOK\n")[0], "SOBREVIVEU")

    def test_codigo_zero_e_sobrevivente_mesmo_com_falhas_na_saida(self) -> None:
        """O codigo de saida decide. Um `FAIL:` com codigo 0 e o corredor a mentir."""
        self.assertEqual(mutacoes.classificar(0, self.FALHA)[0], "SOBREVIVEU")

    def test_falhas_contam_e_a_primeira_e_nomeada(self) -> None:
        estado, detalhe = mutacoes.classificar(1, self.FALHA + self.ERRO)
        self.assertEqual(estado, "apanhada (2)")
        self.assertIn("test_a_politica_e_a_tenant_iso", detalhe)

    def test_suite_que_nao_carrega_e_prova_invalida(self) -> None:
        """O defeito do KAM-004: quatro erros de importacao a passar por apanhadas."""
        saida = "ERROR: test_x05 (unittest.loader._FailedTest.test_x05)\n"
        estado, detalhe = mutacoes.classificar(1, saida)
        self.assertEqual(estado, "PROVA INVALIDA")
        self.assertIn("nao carregou", detalhe)

    def test_falhar_sem_uma_so_falha_nomeada_e_prova_invalida(self) -> None:
        estado, _ = mutacoes.classificar(1, "a base nao ficou disponivel em 90s\n")
        self.assertEqual(estado, "PROVA INVALIDA")

    def test_cada_sinal_de_carga_invalida_a_prova(self) -> None:
        """Com `ERROR:` presente: sem isto, cada um destes contava como apanhada."""
        for sinal in mutacoes.SINAIS_DE_CARGA:
            with self.subTest(sinal=sinal):
                estado, detalhe = mutacoes.classificar(1, self.ERRO + f"  {sinal}\n")
                self.assertEqual(estado, "PROVA INVALIDA")
                self.assertIn("carga", detalhe)
                self.assertIn("KAMBA_MUTACOES_PARALELO", detalhe)

    def test_o_sinal_de_carga_e_visto_em_qualquer_caixa(self) -> None:
        estado, _ = mutacoes.classificar(
            1, self.ERRO + "  FATAL:  Sorry, Too Many Clients Already\n"
        )
        self.assertEqual(estado, "PROVA INVALIDA")

    def test_os_sinais_de_carga_nao_sao_palavras_de_teste_comuns(self) -> None:
        """Um sinal largo invalida provas boas: `timeout` ou `error` sozinhos
        apareceriam numa mensagem de teste qualquer e punham a prova inteira a
        dizer «invalida». Cada sinal e uma frase do servidor, nao uma palavra."""
        for sinal in mutacoes.SINAIS_DE_CARGA:
            with self.subTest(sinal=sinal):
                self.assertGreaterEqual(len(sinal.split()), 2)
                self.assertNotIn(sinal, ("timeout", "error", "falhou", "cancelado"))

    def test_uma_mutacao_apanhada_sem_sinais_continua_apanhada(self) -> None:
        saida = self.FALHA + "AssertionError: 'lock' != 'trinco'\nRan 64 tests\n"
        self.assertEqual(mutacoes.classificar(1, saida)[0], "apanhada (1)")

    @staticmethod
    def _encravamento(*instrucoes: str, pid: int = 70) -> str:
        """Como o `gate_bd.py` o copia do registo do servidor."""
        de = f"2026-12-31 09:55:43.698 UTC [{pid}]"
        return (
            f"{de} ERROR:  deadlock detected\n"
            f"{de} DETAIL:  Process {pid} waits for AccessExclusiveLock on relation 1; blocked by process 71.\n"
            + "".join(f"\tProcess {pid + n}: {i}\n" for n, i in enumerate(instrucoes))
            + f"{de} HINT:  See server log for query details.\n{de} STATEMENT:  {instrucoes[0]}\n"
        )

    DO_ENSAIO = (
        "DROP TRIGGER screening_decision_humano_so_do_lote ON platform.screening_decision",
        "ANALYZE platform.screening_decision",
    )

    def test_o_encravamento_de_proposito_nao_invalida_a_prova(self) -> None:
        """As noites de 30/12 a 01/01: mutacoes apanhadas davam invalida, pelo ensaio das trancas."""
        de_proposito = self._encravamento(*self.DO_ENSAIO)
        self.assertEqual(mutacoes.classificar(1, self.FALHA + de_proposito)[0], "apanhada (1)")
        self.assertEqual(mutacoes._onde_cedeu(self.FALHA + de_proposito), "")

    def test_outro_encravamento_ao_lado_do_de_proposito_continua_a_invalidar(self) -> None:
        de_proposito = self._encravamento(*self.DO_ENSAIO)
        for outro in (
            self._encravamento("UPDATE platform.outbox SET x = 1", "DELETE FROM platform.outbox", pid=90),
            # Metade do de proposito nao e o de proposito.
            self._encravamento(self.DO_ENSAIO[0], "UPDATE platform.screening_decision SET x = 1", pid=90),
        ):
            for saida in (de_proposito + outro, outro + de_proposito):
                with self.subTest(saida=saida):
                    self.assertEqual(mutacoes.classificar(1, self.FALHA + saida)[0], "PROVA INVALIDA")
        self.assertEqual(
            mutacoes.classificar(1, self.FALHA + de_proposito + "connection refused\n")[0], "PROVA INVALIDA"
        )

    def test_a_mutacao_que_encrava_so_conta_com_o_ensaio_o_sinal_e_a_instrucao_dela(self) -> None:
        todas = {m[0] for m in mutacoes.MUTACOES}
        for nome, (ensaio, sinal, mostra) in mutacoes.PROVADAS_PELO_SINAL.items():
            self.assertIn(nome, todas)
            self.assertIn(sinal, mutacoes.SINAIS_DE_CARGA)
            falha = f"FAIL: {ensaio} (tests.test_x.TestX.{ensaio})\n"
            boa = f"{falha}  {sinal}\n\tProcess 1{mostra}\n"
            self.assertEqual(mutacoes.classificar(1, boa, nome)[0], "apanhada (1)", nome)
            for de_quem, saida in (
                ("outra mutacao", boa),
                (nome, boa.replace(mostra, "")),
                (nome, boa + self.ERRO),
                (nome, boa + "connection refused\n"),
            ):
                with self.subTest(nome=de_quem, saida=saida):
                    self.assertEqual(mutacoes.classificar(1, saida, de_quem)[0], "PROVA INVALIDA")


class TestRepetirAProvaInvalida(unittest.TestCase):
    """A noite de 2026-12-24: um `deadlock` passageiro em 1437 mutacoes."""

    CARGA = (
        1,
        "ERROR: test_a (tests.test_x.TestX.test_a)\nTraceback\n"
        "  'M': 'deadlock detected', 'D': 'Process 1 waits for ShareLock'\n",
    )
    APANHADA = (1, "FAIL: test_b (tests.test_x.TestX.test_b)\n")

    def _provar(self, *saidas):
        gate = unittest.mock.Mock(side_effect=saidas)
        registo = io.StringIO()
        with contextlib.redirect_stdout(registo):
            estado, _ = mutacoes._provar(gate, "a mutacao")
        return estado, gate.call_count, registo.getvalue()

    def test_a_carga_repete_uma_vez_e_diz_onde_foi(self) -> None:
        estado, vezes, registo = self._provar(self.CARGA, self.APANHADA)
        self.assertEqual((estado, vezes), ("apanhada (1)", 2))
        for esperado in ("a mutacao", "tests.test_x.TestX.test_a", "Process 1 waits"):
            self.assertIn(esperado, registo)

    def test_a_carga_duas_vezes_continua_invalida(self) -> None:
        self.assertEqual(self._provar(self.CARGA, self.CARGA)[:2], ("PROVA INVALIDA", 2))

    def test_uma_sobrevivente_na_repeticao_e_sobrevivente(self) -> None:
        self.assertEqual(self._provar(self.CARGA, (0, "OK\n"))[:2], ("SOBREVIVEU", 2))

    def test_so_a_carga_repete(self) -> None:
        for saida in (
            self.APANHADA,
            (0, "OK\n"),
            (0, "deadlock detected\nOK\n"),
            (1, "a base nao ficou disponivel em 90s\n"),
            (1, "ERROR: tests.x (unittest.loader._FailedTest.tests.x)\n"),
        ):
            with self.subTest(saida=saida):
                self.assertEqual(self._provar(saida, self.APANHADA)[1], 1)


class TestEscolha(unittest.TestCase):
    def test_sem_filtro_escolhe_tudo(self) -> None:
        self.assertEqual(len(mutacoes.escolhidas("")), len(mutacoes.MUTACOES))

    def test_o_filtro_por_suite_e_por_igualdade_exacta(self) -> None:
        """`tests` e um prefixo de `tests_isolamento`: nao se podem confundir."""
        de_tests = mutacoes.escolhidas("tests")
        de_isolamento = mutacoes.escolhidas("tests_isolamento")
        self.assertTrue(de_tests and de_isolamento)
        nomes = {m[0] for m in de_isolamento}
        for mutacao in de_tests:
            if mutacao[0] in nomes:
                # Só vale se o nome contiver o excerto: é o filtro por excerto.
                self.assertIn("tests", mutacao[0])

    def test_o_filtro_por_excerto_escolhe_um_grupo(self) -> None:
        escolhidas = mutacoes.escolhidas("guarda:")
        self.assertTrue(escolhidas)
        self.assertTrue(all("guarda:" in m[0] for m in escolhidas))

    def test_um_filtro_sem_correspondencia_nao_escolhe_nada(self) -> None:
        """E `main` sai com 2: um filtro vazio nao pode parecer uma prova limpa."""
        self.assertEqual(mutacoes.escolhidas("nao-existe-nenhuma-assim"), [])
        self.assertEqual(mutacoes.main(["python", "nao-existe-nenhuma-assim"]), 2)

    def test_cada_mutacao_tem_nome_unico(self) -> None:
        """Dois nomes iguais tornam o relatorio e o filtro ambiguos."""
        nomes = [m[0] for m in mutacoes.MUTACOES]
        self.assertEqual(len(nomes), len(set(nomes)))


def fatia_vazia() -> str:
    """Uma fatia que **nao pode** ter mutacoes, derivada do inventario.

    `--fatia n/n` com `n` acima do numero de mutacoes: ha mais fatias do que
    trabalho, e a reparticao enche primeiro as da frente, pelo que a ultima fica
    sem nenhuma.

    **Era o literal `999/999`, e deixou de ser verdade.** O KAM-060 levou a lista
    a **1005** mutacoes, pelo que a fatia 999 de 999 passou a ter trabalho e o
    `main` passou a devolver 0 — isto e, o ensaio que afirma «uma fatia vazia sai
    com 2» deixou de ter uma fatia vazia para medir. Levou um `ERROR` e um `FAIL`
    no *gate* 8.

    **E a emenda nao e subir o literal.** Um `9999/9999` adia o mesmo defeito
    para quem passar a fasquia seguinte, e o que o ensaio quer dizer e «acima do
    numero de mutacoes» e nao «novecentos e noventa e nove». Deriva-se da lista,
    e assim nao volta a envelhecer — **que e a mesma familia do inventario do
    `tests_isolamento/test_x05_catalogo.py`**: um tamanho fixo escondido num
    literal, longe da coisa que o decide.
    """
    return f"{len(mutacoes.MUTACOES) + 1}/{len(mutacoes.MUTACOES) + 1}"


class TestUltimaRevisao(unittest.TestCase):
    """Uma mutacao numa revisao que outra ja substituiu nao muda nada, e sobrevive."""

    def test_da_a_ultima_que_traz_a_marca(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            versoes = Path(tmp) / "db" / "migrations" / "versions"
            versoes.mkdir(parents=True)
            for nome, texto in (("0009_a.py", "MARCA"), ("0010_b.py", "MARCA"), ("0011_c.py", "outra")):
                (versoes / nome).write_text(texto, encoding="utf-8")
            with unittest.mock.patch.object(mutacoes, "RAIZ", Path(tmp)):
                self.assertEqual(mutacoes._ultima_revisao_com("MARCA"), "db/migrations/versions/0010_b.py")
                # Nenhuma: um caminho que nao existe, que o `--aplicaveis` acusa.
                self.assertFalse((Path(tmp) / mutacoes._ultima_revisao_com("NENHUMA")).exists())


class TestFatiar(unittest.TestCase):
    """`--fatia i/n` reparte a lista pelos *runners* da tarefa nocturna.

    O defeito que estes testes existem para apanhar: uma fatia que perca
    mutacoes faz a prova nocturna passar sem as ter corrido — a lista inteira
    estaria «verde» com parte dela nunca executada.
    """

    def test_as_fatias_cobrem_a_lista_sem_perder_nem_repetir(self) -> None:
        todas = mutacoes.escolhidas("")
        for n in (1, 2, 3, 6, 7, 97):
            with self.subTest(n=n):
                uniao = []
                for i in range(1, n + 1):
                    uniao += mutacoes.fatiar(todas, f"{i}/{n}")
                self.assertEqual(
                    [id(m) for m in sorted(uniao, key=id)],
                    [id(m) for m in sorted(todas, key=id)],
                )

    def test_a_fatia_mais_longa_fica_perto_da_media_e_longe_do_tecto(self) -> None:
        """Pelo tempo que se espera, e nao pelo numero: uma mutacao da entrada custa vinte das da saida.

        Quem decide quando a noite acaba e a fatia mais longa, e nenhuma reparticao a poe abaixo da
        media. Media-se a distancia dela a mais **curta**: subia a cada lote (367 s com 1997
        mutacoes) por uma fatia ter sobrado meio vazia, com a mais longa a 1% da media.
        """
        _, segundos = mutacoes.repartir(mutacoes.escolhidas(""), 22)
        self.assertLessEqual(max(segundos), 1.05 * sum(segundos) / len(segundos))
        # O tecto do `mutacoes.yaml` sao 150 min. Acima disto, medir outra vez ou abrir mais fatias.
        self.assertLessEqual(max(segundos) / 60, 125)

    def test_a_linha_de_base_cara_nao_corre_em_todas(self) -> None:
        """A noite de 2026-12-26 pagou-a dezasseis vezes, a dezassete minutos cada."""
        fatias, _ = mutacoes.repartir(mutacoes.escolhidas(""), 22)
        com_a_entrada = [f for f in fatias if any(mutacoes._suite(m) == "tests_entrada" for m in f)]
        self.assertLessEqual(len(com_a_entrada), 8)

    def test_a_reparticao_e_sempre_a_mesma(self) -> None:
        """Cada fatia calcula-a na sua maquina: se divergissem, perdiam-se mutacoes."""
        todas = mutacoes.escolhidas("")
        self.assertEqual(mutacoes.repartir(todas, 22), mutacoes.repartir(list(todas), 22))

    def test_o_modulo_a_frente_e_o_da_mutacao_antes_do_da_familia(self) -> None:
        tabela = {"tests": {"trust": "test_trust_schema", "trust: a outra": "test_outro"}}
        with unittest.mock.patch.object(mutacoes, "MODULO_A_FRENTE", tabela):
            self.assertEqual(mutacoes.modulo_a_frente("trust: uma", "tests"), "test_trust_schema")
            self.assertEqual(mutacoes.modulo_a_frente("trust: a outra", "tests"), "test_outro")
            self.assertEqual(mutacoes.modulo_a_frente("trust: uma", "tests_agr"), "")
            self.assertEqual(mutacoes.modulo_a_frente("familia nova: uma", "tests"), "")

    def test_aprender_le_o_modulo_de_cada_apanhada_e_guarda_o_que_os_registos_nao_trazem(self) -> None:
        lista = [(f"trust: {n}", "f", "v", "n", "tests") for n in ("a", "b", "c", "d")]
        registo = "".join(
            f"2027-01-01T09:55:52.27Z apanhada (1)           {nome}\n"
            f"2027-01-01T09:55:52.27Z                          FAIL: test_x (tests.{modulo}.TestX.test_x)\n"
            for nome, modulo in (("trust: a", "test_um"), ("trust: b", "test_um"), ("trust: c", "test_dois"))
        )
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "1.log").write_text(registo, encoding="utf-8")
            destino = Path(tmp) / "a_frente.json"
            with (
                unittest.mock.patch.object(mutacoes, "MUTACOES", lista),
                unittest.mock.patch.object(mutacoes, "A_FRENTE_JSON", destino),
                unittest.mock.patch.object(mutacoes, "MODULO_A_FRENTE", {"tests": {"trust: d": "test_tres"}}),
            ):
                self.assertEqual(mutacoes.main(["--aprender", tmp]), 0)
            self.assertEqual(
                json.loads(destino.read_text(encoding="utf-8"))["tests"],
                {"trust": "test_um", "trust: c": "test_dois", "trust: d": "test_tres"},
            )
        self.assertEqual(mutacoes.main(["--aprender"]), 2)

    def test_um_modulo_que_nao_corre_sozinho_nao_vai_a_frente_nem_para_a_fatia(self) -> None:
        """So a suite inteira vermelha para a fatia. O modulo que precisa dos outros corre pela ordem do alfabeto."""
        self.addCleanup(mutacoes.NAO_CORREM_SOZINHOS.clear)
        vistos: list[str] = []

        def copiar(copia, suite) -> None:
            (copia / "x.py").write_text("velho", encoding="utf-8")

        def provavel(copia, suite, a_frente):
            vistos.append(a_frente)
            return 1, "FAIL: test_x (tests.test_x.TestX.test_x)\n"

        with (
            unittest.mock.patch.object(mutacoes, "_copiar", copiar),
            unittest.mock.patch.object(mutacoes, "_gate", lambda *a, **k: (1, "FAIL: test_x\n")),
            unittest.mock.patch.object(mutacoes, "_gate_com_o_provavel", provavel),
            unittest.mock.patch.object(mutacoes, "modulo_a_frente", lambda nome, suite: "test_x"),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            mutacoes.correr("uma", "x.py", "velho", "novo")
            mutacoes.linha_de_base("tests", "test_x")
            mutacoes.correr("uma", "x.py", "velho", "novo")
            with self.assertRaises(SystemExit):
                mutacoes.linha_de_base("tests")
        self.assertEqual(vistos, ["test_x", ""])

    def test_as_suites_com_custo_existem(self) -> None:
        self.assertLessEqual(set(mutacoes.CUSTOS), {mutacoes._suite(m) for m in mutacoes.MUTACOES})

    def test_uma_fatia_malformada_e_recusada(self) -> None:
        todas = mutacoes.escolhidas("")
        # `１` (largura total) e `١` (arabe): `int()` aceita-os, e sem a
        # guarda `isascii` um `--fatia １/６` passava por valido.
        for fatia in ("0/3", "4/3", "a/3", "3", "3/0", "-1/3", "1/2/3", "", "1/", "/3",
                      "²/3", "1.0/3", " 1/3", "１/６", "١/٦",
                      "1/６", "１/6"):
            with self.subTest(fatia=fatia):
                with self.assertRaises(ValueError):
                    mutacoes.fatiar(todas, fatia)

    def test_uma_fatia_vazia_sai_com_dois(self) -> None:
        """Sem isto, mais fatias do que mutacoes davam uma fatia «limpa»."""
        self.assertEqual(mutacoes.main(["python", "", "--fatia", fatia_vazia()]), 2)

    def test_a_opcao_aceita_as_duas_formas_e_exige_valor(self) -> None:
        self.assertEqual(
            mutacoes._opcao(["py", "f", "--fatia", "2/3"], "--fatia"), (["py", "f"], "2/3")
        )
        self.assertEqual(
            mutacoes._opcao(["py", "--fatia=2/3", "f"], "--fatia"), (["py", "f"], "2/3")
        )
        self.assertEqual(mutacoes._opcao(["py", "f"], "--fatia"), (["py", "f"], None))
        with self.assertRaises(ValueError):
            mutacoes._opcao(["py", "--fatia"], "--fatia")

    def test_a_fatia_nao_e_confundida_com_o_filtro(self) -> None:
        """`--fatia` sai dos argumentos antes de o filtro ser lido."""
        argumentos, fatia = mutacoes._opcao(["py", "--fatia", "1/2", "guarda:"], "--fatia")
        self.assertEqual((argumentos, fatia), (["py", "guarda:"], "1/2"))


class TestCodigoDeSaida(unittest.TestCase):
    """O codigo de saida e a unica coisa que impede uma sobrevivente de passar calada.

    Nao tinha um teste. A revisao do KAM-143 mostrou o que isso deixava passar:
    `return 0` no fim do relatorio, ou contar como nao-apanhada so o
    `SOBREVIVEU` — que **reintroduz** o defeito que o seguimento do KAM-142
    corrigiu (uma `PROVA INVALIDA` a dar a prova por feita). Aqui o corredor
    corre inteiro, com o gate substituido: o que se mede e a decisao, nao a base.
    """

    def _com_resultado(self, *resultados):
        """Substitui o gate: cada mutacao devolve o resultado seguinte da lista."""
        fila = list(resultados)
        contador = {"n": 0}

        def correr_falso(nome, ficheiro, velho, novo, suite="tests"):
            indice = min(contador["n"], len(fila) - 1)
            contador["n"] += 1
            resultado = fila[indice]
            if isinstance(resultado, BaseException):
                raise resultado
            return resultado

        self.enterContext(unittest.mock.patch.object(mutacoes, "correr", correr_falso))
        self.enterContext(
            unittest.mock.patch.object(mutacoes, "linha_de_base", lambda suite, a_frente="": None)
        )
        # O relatorio vai para o ar: um teste que imprime cinco linhas suja o
        # registo do gate, onde se procuram as falhas de verdade.
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        return contador

    ARGUMENTOS = ["python", "catalogo:"]

    def test_todas_apanhadas_sai_com_zero(self) -> None:
        self._com_resultado(("apanhada (3)", "FAIL: test_x"))
        self.assertEqual(mutacoes.main(self.ARGUMENTOS), 0)

    def test_cada_resultado_que_nao_e_apanhada_sai_com_um(self) -> None:
        for resultado in (
            ("SOBREVIVEU", ""),
            ("PROVA INVALIDA", "a suite nao carregou"),
            ("PROVA INVALIDA", "a base cedeu a carga"),
            ("MUTACAO NAO APLICAVEL", ""),
        ):
            with self.subTest(estado=resultado[0], detalhe=resultado[1]):
                self._com_resultado(("apanhada (1)", ""), resultado)
                self.assertEqual(mutacoes.main(self.ARGUMENTOS), 1)

    def test_uma_excepcao_numa_execucao_sai_com_um_e_o_relatorio_chega_ao_fim(self) -> None:
        contador = self._com_resultado(RuntimeError("o Docker morreu"))
        self.assertEqual(mutacoes.main(self.ARGUMENTOS), 1)
        self.assertGreater(contador["n"], 1, "as mutacoes seguintes nao foram corridas")

    def test_os_argumentos_invalidos_saem_com_dois(self) -> None:
        casos = {
            "fatia malformada": ["python", "", "--fatia", "0/6"],
            "fatia sem valor": ["python", "", "--fatia"],
            "fatia vazia": ["python", "", "--fatia", fatia_vazia()],
            "filtro sem correspondencia": ["python", "nao-existe-nenhuma-assim"],
            "filtro com cara de opcao": ["python", "--aplicaveis", "--fatia", "1/6"],
            "opcao desconhecida como filtro": ["python", "--vai-correr-tudo"],
            "aplicaveis com mais argumentos": ["--aplicaveis", "python"],
        }
        for nome, argumentos in casos.items():
            with self.subTest(caso=nome):
                self._com_resultado(("apanhada (1)", ""))
                self.assertEqual(mutacoes.main(argumentos), 2)

    def test_o_filtro_aplicaveis_nao_faz_a_prova_passar_por_feita(self) -> None:
        """O achado maior da revisao: era o que a tarefa nocturna passava."""
        contador = self._com_resultado(("apanhada (1)", ""))
        self.assertEqual(mutacoes.main(["python", "--aplicaveis", "--fatia", "1/6"]), 2)
        self.assertEqual(contador["n"], 0, "nao podia ter corrido mutacao nenhuma")

    def test_aplicaveis_sai_com_um_quando_uma_mutacao_deixou_de_se_aplicar(self) -> None:
        for velho in ("texto-que-nao-existe-em-ficheiro-nenhum", "import"):
            with self.subTest(velho=velho):
                self.enterContext(
                    unittest.mock.patch.object(
                        mutacoes, "MUTACOES", [("inventada", "db/mutacoes.py", velho, "x")]
                    )
                )
                self.assertEqual(mutacoes.aplicaveis(), 1)
                self.assertEqual(mutacoes.main(["--aplicaveis"]), 1)



class TestCaminhoDoPython(unittest.TestCase):
    """O interpretador passado por argumento tem de ficar absoluto.

    `_gate_de_tools` corre com o directorio de trabalho **dentro da copia**, e
    um caminho relativo nao existe la. A tarefa nocturna do KAM-143 passava
    `.venv/bin/python` relativo, e as seis fatias morreram todas com
    `FileNotFoundError` sem correr uma mutacao — a prova nao falhou, nem
    sequer comecou.
    """

    def _com_gate(self):
        """Nao corre gate nenhum: so quer o valor de `PY` no fim."""
        self.enterContext(
            unittest.mock.patch.object(mutacoes, "linha_de_base", lambda suite, a_frente="": None)
        )
        self.enterContext(
            unittest.mock.patch.object(
                mutacoes, "correr", lambda *a, **k: ("apanhada (1)", "")
            )
        )
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_um_caminho_relativo_fica_absoluto(self) -> None:
        self._com_gate()
        mutacoes.main([".venv/bin/python", "catalogo:"])
        self.assertTrue(Path(mutacoes.PY).is_absolute(), mutacoes.PY)
        self.assertTrue(mutacoes.PY.endswith(("python", "python.exe")))

    def test_um_caminho_absoluto_nao_e_tocado(self) -> None:
        self._com_gate()
        absoluto = str(Path(sys.executable).resolve())
        mutacoes.main([absoluto, "catalogo:"])
        self.assertEqual(mutacoes.PY, absoluto)

    def test_um_nome_sem_barra_fica_como_esta(self) -> None:
        """`python` resolve-se pelo PATH; torna-lo absoluto seria adivinhar."""
        self._com_gate()
        mutacoes.main(["python3", "catalogo:"])
        self.assertEqual(mutacoes.PY, "python3")


class TestPorqueFalhou(unittest.TestCase):
    """O diagnostico de uma linha de base vermelha e o que fica no artefacto."""

    RUIDO = (
        "2026-10-12 09:14:01.709 UTC [53] LOG:  database system is shut down\n"
        " done\nserver stopped\nPostgreSQL init process complete; ready for start up.\n"
    )

    def test_a_causa_aparece_mesmo_enterrada_em_ruido_do_postgres(self) -> None:
        saida = (
            "Traceback (most recent call last):\n"
            "  File \"/tmp/x/db/tests/base.py\", line 3, in <module>\n"
            "ModuleNotFoundError: No module named 'kamba_yaml'\n" + self.RUIDO * 5
        )
        diagnostico = mutacoes._porque_falhou(saida)
        self.assertIn("ModuleNotFoundError", diagnostico)
        self.assertNotIn("database system is shut down", diagnostico)

    def test_sem_linha_reconhecida_diz_que_nao_reconheceu(self) -> None:
        diagnostico = mutacoes._porque_falhou(self.RUIDO)
        self.assertIn("nenhuma linha de falha reconhecida", diagnostico)
        self.assertIn("server stopped", diagnostico)

    def test_os_achados_enumerados_pelo_fail_entram(self) -> None:
        """KAM-312: o artefacto dizia «21 achado(s)» sem nenhum deles."""
        saida = (
            "FAIL: test_os_casos_que_precisam_de_node (tests_isolamento.x)\n"
            "AssertionError: 2 achado(s) de isolamento em ['node']:\n"
            "  - rota:com:app:GET:/a: nao executada\n"
            "  - rota:com:app:GET:/b: nao executada\n" + self.RUIDO
        )
        diagnostico = mutacoes._porque_falhou(saida)
        self.assertIn("rota:com:app:GET:/a", diagnostico)
        self.assertIn("rota:com:app:GET:/b", diagnostico)

    def test_o_diagnostico_tem_tecto(self) -> None:
        saida = "\n".join(f"FAIL: test_{n}" for n in range(200))
        self.assertEqual(len(mutacoes._porque_falhou(saida, maximo=20).splitlines()), 20)


class TestParalelo(unittest.TestCase):
    def test_a_omissao_e_oito(self) -> None:
        import os

        anterior = os.environ.pop("KAMBA_MUTACOES_PARALELO", None)
        try:
            self.assertEqual(mutacoes._paralelo(), 8)
        finally:
            if anterior is not None:
                os.environ["KAMBA_MUTACOES_PARALELO"] = anterior

    def test_um_valor_invalido_e_recusado_antes_de_tudo(self) -> None:
        import os

        anterior = os.environ.get("KAMBA_MUTACOES_PARALELO")
        try:
            for valor in ("0", "abc", "", "-1", "²", "2.5"):
                with self.subTest(valor=valor):
                    os.environ["KAMBA_MUTACOES_PARALELO"] = valor
                    with self.assertRaises(SystemExit) as capturado:
                        mutacoes._paralelo()
                    self.assertEqual(capturado.exception.code, 2)
        finally:
            if anterior is None:
                os.environ.pop("KAMBA_MUTACOES_PARALELO", None)
            else:
                os.environ["KAMBA_MUTACOES_PARALELO"] = anterior


#: Corre a suite de `tools/` na copia, com a arvore real fora do `sys.path`.
#:
#: E o mesmo `discover` que o `_gate_de_tools` do corredor faz — de proposito:
#: o que esta guarda mede e a **linha de base**, que e o que o corredor exige
#: antes de dar qualquer mutacao por apanhada.
#:
#: O `sys.path` tem de se limpar aqui dentro: um `.pth` no `site-packages`
#: entra no `sys.path` de qualquer processo e nao se tira com `PYTHONPATH` nem
#: com `-I`.
#:
#: Tira-se **a raiz inteira**, e nao so o `tools/`. A primeira versao tirava so
#: o `tools/`, e por isso nao viu que a receita do `llm_config` nao levava o
#: `services/agr/src`: o `kamba.pth` desta maquina aponta tres pastas, e bastava
#: uma de pe para a copia ir buscar fora o que lhe faltava.
_GUIAO_DA_LINHA_DE_BASE = """
import sys, os, unittest
raiz, pacote, padrao = sys.argv[1], sys.argv[2], sys.argv[3]
raiz = os.path.normcase(os.path.normpath(raiz)) + os.sep


def de_fora(p):
    # Tira as arvores de codigo do repositorio e **nao** o ambiente instalado:
    # o `.venv` vive dentro da raiz, e cortar o `site-packages` com ele levava
    # o `jsonschema` e o resto do fecho — a copia falhava por nao ter
    # dependencias, que nao e o que esta guarda mede.
    p = os.path.normcase(os.path.normpath(p))
    return not (p + os.sep).startswith(raiz) or "site-packages" in p


sys.path[:] = ["tools"] + [p for p in sys.path if p and de_fora(p)]
testes = unittest.defaultTestLoader.discover(
    "tools/%s/tests" % pacote, pattern=padrao, top_level_dir="tools"
)
resultado = unittest.TextTestRunner(verbosity=0).run(testes)
sys.exit(0 if resultado.wasSuccessful() else 1)
"""


class TestOQueSoORepositorioPodeAfirmar(unittest.TestCase):
    """O que se afirma sobre o **repositorio**, e nao sobre uma copia parcial.

    Esta bateria corre tambem **dentro** de uma copia de mutacao, onde a `RAIZ`
    do corredor e a raiz da copia. Estes dois testes nao tem lá o que medir, e
    por isso a classe e apagada do modulo quando nao ha `.git` — ver o fim do
    modulo.

    A linha de base de cada suite de `tools/`, medida num PR e nao as 02:10.

    **Terceira vez que o instrumento falha pela razao errada**, e a primeira em
    que falha sem se notar. Duas receitas estavam atras do que a sua suite abre:
    a do `cosign` (KAM-030) copiava o `supply_chain` e nao o `lint_arch`, o
    `sbom` e o `ci_waivers`, que ele importa no topo do modulo; a dos
    `contratos` nao levava o `registry/`, onde entretanto entraram quatro YAML
    que o `test_catalogo_e_cli.py` conta. Nos dois casos a copia nao corria
    verde, o corredor recusava-se a medir — e bem — e a fatia morria em segundos.
    Onze noites assim, nenhuma mutacao medida (issue #3).

    **Nesta maquina as duas passavam**, porque o `.venv` tinha um `kamba.pth`
    — feito a mao, que nenhum ficheiro do projecto cria — a por o `tools/`
    **real** no `sys.path`: a copia ia buscar a arvore verdadeira o que lhe
    faltava, e a linha de base nao podia ficar vermelha por falta de copia.

    Mede-se correndo a suite, e nao lendo os `import`: a primeira versao desta
    guarda so importava o pacote, e teria deixado passar o `registry/` — que
    nao e um `import`, e um ficheiro que o teste abre.
    """

    def test_aplicaveis_sai_com_zero_sobre_a_lista_real(self) -> None:
        """Estava no `TestCodigoDeSaida`, e vem para aqui.

        Corre `aplicaveis()` sobre a lista inteira, e numa copia quase nenhum
        dos 142 ficheiros-alvo existe: punha a linha de base da **propria**
        suite `tests` vermelha, e com ela as suas 174 mutacoes fora de alcance.
        Nunca se notou porque nenhuma noite chegava tao longe. Nenhuma mutacao
        depende dele — nenhuma das 783 altera o `db/mutacoes.py`.
        """
        self.assertEqual(mutacoes.aplicaveis(), 0)

    def test_cada_suite_de_tools_corre_verde_so_com_o_que_a_receita_copia(self) -> None:
        raiz = str(mutacoes.RAIZ.resolve())
        ignorar = shutil.ignore_patterns("__pycache__", "*.pyc")
        for suite, (pacote, padrao) in sorted(mutacoes.SUITES_DE_TOOLS.items()):
            with self.subTest(suite=suite):
                destino = Path(tempfile.mkdtemp(prefix="kamba-copia-"))
                try:
                    mutacoes.COPIA_DE_TOOLS[suite](destino, ignorar)
                    corrida = subprocess.run(
                        [
                            sys.executable, "-c", _GUIAO_DA_LINHA_DE_BASE,
                            raiz, pacote, padrao,
                        ],
                        cwd=destino,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                finally:
                    shutil.rmtree(destino, ignore_errors=True)
                self.assertEqual(
                    corrida.returncode,
                    0,
                    f"a linha de base da suite {suite!r} nao corre verde so com o "
                    f"que a sua receita copia; a receita esta atras do que a suite "
                    f"abre:\n{corrida.stdout}\n{corrida.stderr}",
                )

    def test_toda_a_suite_de_tools_tem_receita(self) -> None:
        """Sem isto, uma suite nova corre sobre a copia de outra."""
        self.assertEqual(
            sorted(mutacoes.SUITES_DE_TOOLS), sorted(mutacoes.COPIA_DE_TOOLS)
        )

    def test_toda_a_bateria_do_agr_esta_numa_das_listas(self) -> None:
        """KAM-143: uma bateria esquecida fora do `MODULOS_DO_AGR_UNIT` deixava vivas as mutacoes dela."""
        corre, fora = set(mutacoes.MODULOS_DO_AGR_UNIT), set(mutacoes.FORA_DO_AGR_UNIT)
        ha = {f.stem for f in (mutacoes.RAIZ / "services" / "agr" / "tests").glob("test_*.py")}
        self.assertEqual(corre & fora, set())
        self.assertEqual(ha - corre - fora, set(), "por decidir: a prova por mutacao corre-as ou nao?")
        self.assertEqual((corre | fora) - ha, set(), "ja nao existem")

    def test_cada_modulo_a_frente_existe_e_o_nome_que_o_chama_tambem(self) -> None:
        """Um nome velho so custa tempo, e e isso que o esconde: a noite volta a passar do tecto.

        Corrige-se com `python db/mutacoes.py --aprender <registos de uma noite>`, que larga o que ja nao existe.
        """
        self.assertEqual(set(mutacoes.MODULO_A_FRENTE), set(mutacoes.SUITES_COM_A_FRENTE))
        for suite, tabela in mutacoes.MODULO_A_FRENTE.items():
            nomes = {m[0] for m in mutacoes.MUTACOES if mutacoes._suite(m) == suite}
            self.assertLessEqual(set(tabela), nomes | {n.partition(":")[0] for n in nomes}, suite)
            pasta = mutacoes.RAIZ / ("services/agr/tests" if suite == mutacoes.AGR_UNIT else f"db/{suite}")
            for modulo in set(tabela.values()):
                with self.subTest(suite=suite, modulo=modulo):
                    self.assertTrue((pasta / f"{modulo}.py").is_file())

    def test_as_novas_sao_as_que_a_base_nao_tem_iguais(self) -> None:
        """Uma acrescentada e uma mudada contam; uma igual e uma retirada, nao."""
        base = 'MUTACOES = [("fica", "f", "a", "b"), ("muda", "f", "a", "b"), ("sai", "f", "a", "b")]\n'
        agora = [("fica", "f", "a", "b"), ("muda", "f", "a", "c"), ("entra", "f", "a", "b", "tests_chr")]
        feito = unittest.mock.Mock(stdout=base)
        with (
            unittest.mock.patch.object(mutacoes, "MUTACOES", agora),
            unittest.mock.patch.object(mutacoes.subprocess, "run", return_value=feito),
        ):
            self.assertEqual([m[0] for m in mutacoes.novas("main")], ["muda", "entra"])

    def test_as_novas_correm_primeiro_o_ensaio_que_o_pr_mais_mudou(self) -> None:
        """So as que a tabela nao conhece, e so com um modulo que a prova corra: outro escondia que ele esta de fora."""
        fora = mutacoes.FORA_DO_AGR_UNIT[0]
        numeros = unittest.mock.Mock(stdout=(
            "3\t0\tdb/tests/test_trust_schema.py\n40\t2\tdb/tests/test_mutacoes.py\n9\t9\tdb/tests/test_ja_apagado.py\n"
            f"80\t0\tservices/agr/tests/{fora}.py\n5\t0\tservices/agr/tests/test_guardas.py\n"
        ))
        with unittest.mock.patch.object(mutacoes.subprocess, "run", return_value=numeros):
            mudados = mutacoes.ensaios_mudados("main")
        self.assertEqual(
            mudados, {"tests": ["test_mutacoes", "test_trust_schema"], mutacoes.AGR_UNIT: [fora, "test_guardas"]}
        )
        novas = [("nova: a", "f", "a", "b"), ("velha: a", "f", "a", "b"), ("nova: b", "f", "a", "b", mutacoes.AGR_UNIT)]
        with unittest.mock.patch.object(mutacoes, "MODULO_A_FRENTE", {"tests": {"velha": "test_x"}}):
            mutacoes.por_a_frente_os_mudados(novas, mudados)
            self.assertEqual(
                [mutacoes.modulo_a_frente(m[0], mutacoes._suite(m)) for m in novas], ["test_mutacoes", "test_x", "test_guardas"]
            )

    def test_uma_familia_por_aprender_tenta_o_modulo_com_o_nome_dela(self) -> None:
        with unittest.mock.patch.object(mutacoes, "MODULO_A_FRENTE", {}):
            self.assertEqual(mutacoes.modulo_a_frente("valor maximo: x", "tests_entrada"), "test_valor_maximo")
            self.assertEqual(mutacoes.modulo_a_frente("valor maximo: x", mutacoes.AGR_UNIT), "test_valor_maximo")
            self.assertEqual(mutacoes.modulo_a_frente("arranque: x", mutacoes.AGR_UNIT), "", "esta de fora")
            self.assertEqual(mutacoes.modulo_a_frente("valor maximo: x", "tests_chr"), "")

    def test_novas_sem_nenhuma_sai_com_zero_e_com_uma_base_que_nao_existe_sai_com_dois(self) -> None:
        """Sem a base nao se sabe o que e novo: «nenhuma» seria um aviso que nunca avisa."""
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with unittest.mock.patch.object(mutacoes, "novas", return_value=[]):
                self.assertEqual(mutacoes.main(["python", "--novas", "main"]), 0)
                self.assertEqual(mutacoes.main(["python", "trust", "--novas", "main"]), 2)
            self.assertEqual(mutacoes.main(["python", "--novas", "commit-que-nao-existe"]), 2)

    def test_cada_ensaio_de_base_do_node_e_lancado_por_uma_suite(self) -> None:
        """Os `tests_bd/*.bd.test.ts` correm pelo nome, e um que ninguem nomeie nao corre: nem no CI, nem na noite.

        O `pagamento.bd.test.ts` (KAM-544) esteve assim desde que nasceu, com as mutacoes dele a sobreviver.
        """
        lancadores = "\n".join(
            f.read_text(encoding="utf-8") for f in (mutacoes.RAIZ / "db").glob("tests*/*.py")
        )
        ensaios = [
            f for padrao in ("packages/*/tests_bd/*.bd.test.ts", "services/*/tests_bd/*.bd.test.ts")
            for f in mutacoes.RAIZ.glob(padrao)
        ]
        self.assertGreater(len(ensaios), 20)
        self.assertEqual([f.name for f in ensaios if f.name not in lancadores], [])

    def test_toda_a_suite_de_base_de_dados_e_invocada_por_um_gate(self) -> None:
        """Uma suite declarada e **corrivel**; uma suite invocada e **corrida**.

        O `gate_bd.py` tem a lista fechada do que ele **sabe** correr, e o
        `Makefile` tem as invocacoes, uma a uma, por nome. Nao sao a mesma coisa,
        e a diferenca e silenciosa: uma suite no `SUITES` que nenhum alvo invoque
        nunca corre no CI, com o *gate* 8 verde e sem aviso nenhum.

        **Medido, e no pior sitio possivel.** O KAM-047 acrescentou a
        `tests_servicos` ao `SUITES` e ao `correr_suite.py`, correu-a a mao, e
        **esqueceu-se do alvo** — ficou a um `git push` de ter as mil tentativas
        concorrentes que provam o criterio 1 do ticket a valer so na maquina de
        quem as escreveu. O *gate* 8 estava verde, a suite existia, e o que ela
        prova nao entrava em lado nenhum.

        E a mesma classe do `PACOTES_NODE` do `Makefile` e do `ci/thresholds.yaml`
        — «um ficheiro que nenhum estrato classifique falha o gate 4 de
        proposito» —, com a diferenca de que aqui nao falhava: passava.

        **O `tests_isolamento` e do *gate* 6 e nao do 8**, e o `tests_integracao`
        e do 5 (KAM-335), pelo que a asercao e sobre a uniao dos tres alvos. Repartir as suites por outros gates no
        futuro continua a passar por aqui; acrescentar uma suite que nenhum gate
        invoque, nao.
        """
        import re

        caminho = mutacoes.RAIZ / "Makefile"
        texto = caminho.read_text(encoding="utf-8")

        def invocadas(alvo: str) -> set[str]:
            """As suites que um alvo do `Makefile` invoca por nome."""
            inicio = texto.index(f"\n{alvo}:")
            resto = texto[inicio + 1 :]
            # O alvo acaba na primeira linha que comece na coluna zero e nao
            # seja uma receita (as receitas comecam por tabulacao ou `@`).
            fim = len(resto)
            for achado in re.finditer(r"\n(?=[^\t\n#])", resto):
                if achado.start() > 0:
                    fim = achado.start()
                    break
            return set(re.findall(r"--suite ([a-z_]+)", resto[:fim]))

        declaradas = set(gate_bd_suites())
        # KAM-335: o gate 5 invoca a sua, e so a sua. Nenhuma suite do 8 entra
        # no 5 (o criterio do ticket): tira-la do 8 mudava o criterio de um
        # gate que bloqueia, e corre-la nos dois e pagar duas vezes o mesmo.
        no_5 = invocadas("ci-5")
        self.assertEqual(
            no_5 & invocadas("ci-8"),
            set(),
            "o gate 5 invoca uma suite que o gate 8 ja corre",
        )
        # KAM-346: as jornadas do cliente sao do G1 (`ci-g1`, so aviso, ADR-L016).
        no_ci = invocadas("ci-8") | invocadas("ci-6") | no_5 | invocadas("ci-g1")
        self.assertEqual(
            declaradas - no_ci,
            set(),
            "suites declaradas no `gate_bd.SUITES` que nenhum alvo do Makefile "
            "invoca: existem, correm a mao, e **nao correm no CI**",
        )
        self.assertEqual(
            no_ci - declaradas,
            set(),
            "o Makefile invoca uma suite que o `gate_bd.SUITES` nao declara: "
            "o `gate_bd.py` recusa-a com `invalid choice` e o gate fica vermelho",
        )


# Numa copia de mutacao esta classe nao tem o que medir, e **apaga-se**.
#
# Apaga-se, e nao se salta: o `gate_bd` recusa testes saltados — «num gate,
# saltar e falhar», e tem razao, porque um salto e uma verificacao que nao
# aconteceu e que ninguem conta.
#
# E apaga-se do modulo, nao basta dar-lhe um nome com `_` a frente: o
# `unittest` descobre as baterias por serem subclasses de `TestCase`, e o nome
# da classe nao conta para nada. Medido — a primeira versao usava o `_` e as
# seis fatias continuaram vermelhas exactamente na mesma.
if not NO_REPOSITORIO:
    del TestOQueSoORepositorioPodeAfirmar


class TestModuloAFrente(unittest.TestCase):
    """O `KAMBA_MODULO_A_FRENTE` muda a ordem, e um pedaco da suite nunca sai com 0."""

    def _correr(self, *, a_frente: str, so_ele: bool = False, falha: str = "") -> tuple[int, list[str]]:
        import correr_suite

        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp) / "tests_ten"
            pasta.mkdir()
            (pasta / "__init__.py").write_text("", encoding="utf-8")
            for letra in "abc":
                corpo = "self.fail()" if letra == falha else "pass"
                (pasta / f"test_mod_{letra}.py").write_text(
                    "import unittest\n\n\nclass T(unittest.TestCase):\n"
                    f"    def test_x(self):\n        {corpo}\n",
                    encoding="utf-8",
                )
            processo = subprocess.run(
                [sys.executable, "-c",
                 "import sys, pathlib, correr_suite; correr_suite.DB = pathlib.Path(sys.argv[1]); "
                 "sys.argv = ['correr_suite.py', 'tests_ten']; sys.exit(correr_suite.main())", tmp],
                cwd=Path(correr_suite.__file__).parent,
                env={**os.environ, "KAMBA_MODULO_A_FRENTE": a_frente,
                     "KAMBA_SO_O_DA_FRENTE": "1" if so_ele else "", "KAMBA_PARAR_NA_PRIMEIRA": ""},
                capture_output=True, text=True, encoding="utf-8",
            )
        return processo.returncode, re.findall(r"^test_x \(tests_ten\.test_mod_(\w)", processo.stderr, re.M)

    def test_corre_primeiro_e_os_outros_a_seguir(self) -> None:
        self.assertEqual(self._correr(a_frente="test_mod_c"), (0, ["c", "a", "b"]))

    def test_uma_falha_fora_dele_conta_na_mesma(self) -> None:
        codigo, ordem = self._correr(a_frente="test_mod_c", falha="b")
        self.assertEqual((codigo, ordem), (1, ["c", "a", "b"]))

    def test_so_ele_verde_nao_passa_por_uma_suite_verde(self) -> None:
        self.assertEqual(self._correr(a_frente="test_mod_b", so_ele=True), (mutacoes.SO_UM_MODULO, ["b"]))
        self.assertEqual(self._correr(a_frente="test_mod_b", so_ele=True, falha="b")[0], 1)

    def test_so_uma_falha_do_modulo_da_frente_vale_nessa_ordem(self) -> None:
        """O que ele deixa na base podia fazer cair outro, e uma sobrevivente saia «apanhada»."""
        dele = "FAIL: test_x (tests_entrada.test_entrega.T.test_x)"
        de_outro = "FAIL: test_x (tests_entrada.test_aprovacao.T.test_x)"
        for primeira, esperado, corridas in (
            ((1, dele), (1, dele), 1), ((0, ""), (0, ""), 1), ((1, de_outro), (0, "alfabeto"), 2),
        ):
            with self.subTest(primeira=primeira):
                gate = unittest.mock.Mock(side_effect=[primeira, (0, "alfabeto")])
                with unittest.mock.patch.object(mutacoes, "_gate", gate):
                    obtido = mutacoes._gate_com_o_provavel(Path("x"), "tests_entrada", "test_entrega")
                self.assertEqual((obtido, gate.call_count), (esperado, corridas))
                self.assertEqual(gate.call_args_list[-1].args[2:], ("test_entrega",) if corridas == 1 else ())

    def test_um_modulo_que_nao_existe_recusa_se(self) -> None:
        self.assertEqual(self._correr(a_frente="test_mod_z"), (2, []))

if __name__ == "__main__":
    unittest.main()
