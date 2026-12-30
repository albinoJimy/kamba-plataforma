"""O lote de medicoes (KAM-470): de seguida, no mesmo codigo, e sem dar por verde o que nao correu."""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, cli, conversa, jornada, limite, lote, valores

CONHECIDAS = frozenset({"a", "b", "c"})
INSTALADO = {"commit": "c" * 40, "staging": "implantado", "imagens": "i"}
MUDADO = INSTALADO | {"imagens": "j"}
OK = {"ok": True, "instalado": INSTALADO, "ate": "h"}
PERDIDA = {"ok": False, "porque": "x"}
#: Uma saida com o que nunca pode ir para o relatorio.
SEGREDO = "999900000001"


def fim(limpeza: dict | None = None, **mais) -> str:
    linha = {"passo": "fim", "limpeza": {"contactos": 1, "contactos_restantes": 0} | (limpeza or {}), "reposto": True} | mais
    return json.dumps({"passo": "x", "numero": SEGREDO}) + "\nreserva: mantida\n" + json.dumps(linha) + "\n"


class TestLote(unittest.TestCase):
    def correr(self, corridas: dict, pedidos: dict | None = None, medicoes: str = "a,b,c", reposicoes: tuple = (), faltas: tuple = (),
               limitada: bool = False, prazo: int | None = None):
        """`corridas`: nome -> (codigo, saida) ou excepcao. `pedidos`: accao -> lista de respostas, a ultima repete-se."""
        respostas = {"tomar": [OK], "renovar": [OK], "libertar": [OK]} | (pedidos or {})
        self.accoes, self.corridas, self.ids, self.ordem = [], [], set(), []
        por_dizer, por_faltar = list(reposicoes), list(faltas)

        def falta(_raiz, _opcoes):
            self.ordem.append("limite")
            dito = por_faltar.pop(0)
            if isinstance(dito, BaseException):
                raise dito
            return dito

        def repor(_raiz, _opcoes):
            self.ordem.append("stock")
            dito = por_dizer.pop(0) if por_dizer else []
            if isinstance(dito, BaseException):
                raise dito
            return dito

        def pedir(_t, _k, accao, **dados):
            self.accoes.append(accao)
            self.ids.add(dados["id"])
            lista = respostas[accao]
            dito = lista.pop(0) if len(lista) > 1 else lista[0]
            if isinstance(dito, BaseException):
                raise dito
            return dito

        def uma(_raiz, _opcoes, nome, dono):
            self.corridas.append(nome)
            self.ordem.append(nome)
            self.ids.add(dono)
            dito = corridas.get(nome, (0, fim()))
            if isinstance(dito, BaseException):
                raise dito
            return dito

        with tempfile.TemporaryDirectory() as pasta:
            ficheiro = Path(pasta) / "r.md"
            opcoes = argparse.Namespace(medicoes=medicoes, ambiente="staging", ssh="no", chave=Path("k"), relatorio=ficheiro, prazo=prazo)
            saida = io.StringIO()
            try:
                with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
                    return lote.comando(Path("."), opcoes, CONHECIDAS, pedir, uma, iter(range(0, 1000, 10)).__next__, repor, falta,
                                        lambda *_: limitada)
            finally:
                self.texto = ficheiro.read_text(encoding="utf-8") if ficheiro.exists() else ""

    def resultados(self) -> dict[str, str]:
        linhas = [x.split("|") for x in self.texto.splitlines() if x.startswith("| `")]
        return {x[1].strip(" `"): x[2].strip() for x in linhas}

    def test_todas_no_mesmo_commit_com_uma_reserva_so(self) -> None:
        self.assertEqual(self.correr({}), 0)
        self.assertEqual(self.accoes, ["tomar", "renovar", "renovar", "renovar", "libertar"])
        self.assertEqual(len(self.ids), 1)
        self.assertEqual(self.resultados(), dict.fromkeys("abc", "passou"))
        self.assertIn("c" * 40, self.texto)
        self.assertIn("| 10 s | sim |", self.texto)
        self.assertNotIn(SEGREDO, self.texto)

    def test_o_relatorio_publico_nunca_leva_o_que_uma_medicao_imprime(self) -> None:
        """O relatorio sai numa issue publica (KAM-608): nada do que vem do guiao, de um erro ou da rede pode passar."""
        proibidos = (SEGREDO, "Maria Teste", "KMB-7Q4X", "203.0.113.9", "staging.exemplo.ao", "3f0c2f0e-1111", "Traceback", "rebentou")
        lixo = " ".join(proibidos)
        sujo = "\n".join([lixo, json.dumps({"passo": lixo, "ok": False, "contact_id": lixo}),
                          json.dumps({"passo": f"conversa com {SEGREDO}", "ok": False}), "Traceback (most recent call last):", lixo])
        erros = (aplicar.Recusado(lixo), OSError(lixo))
        casos = [({"a": (codigo, sujo + fecho)}, {}) for codigo in (0, 1, 2, 124, 143, 255, -9)
                 for fecho in ("", "\n" + fim(), "\n" + json.dumps({"passo": "fim", "ok": False, "limpeza": {"erro": lixo}, "reposto": False}))]
        casos += [({}, {"reposicoes": (erro,)}) for erro in erros]
        casos += [({}, {"pedidos": {accao: [erro]}}) for erro in erros for accao in ("renovar", "libertar")]
        for corridas, resto in casos:
            with self.subTest(corridas=corridas, resto=resto):
                self.correr(corridas, medicoes="a,b", **resto)
                self.assertIn("| `a` |", self.texto)
                for proibido in proibidos:
                    self.assertNotIn(proibido, self.texto)

    def test_uma_que_nao_cabe_no_prazo_nao_comeca(self) -> None:
        """O relogio do ensaio anda dez segundos por leitura."""
        self.assertEqual(self.correr({}, prazo=lote.TECTO_DE_UMA_S + 40), 1)
        self.assertEqual(self.resultados(), {"a": "passou", "b": "passou", "c": "não correu"})
        self.assertIn("`c` e as seguintes já não cabiam", self.texto)
        self.assertEqual(self.accoes[-1], "libertar")
        self.assertEqual(self.correr({}, prazo=lote.TECTO_DE_UMA_S + 900), 0)

    def test_mandado_parar_diz_se_e_nao_comeca_a_seguinte(self) -> None:
        for quando, corridas in ((iter([False, True]), ["a"]), (iter([True]), [])):
            with self.subTest(corridas=corridas), mock.patch.object(lote.valores, "parado", lambda q=quando: next(q, True)):
                self.assertEqual(self.correr({"a": (143, fim())}), 1)
                self.assertEqual((self.corridas, self.accoes[-1]), (corridas, "libertar"))
                self.assertIn(lote.PARADO, self.texto)

    def test_o_stock_repoe_se_antes_de_cada_medicao(self) -> None:
        self.assertEqual(self.correr({}, reposicoes=(["stg-cabo"],)), 0)
        self.assertEqual(self.ordem, ["stock", "a", "stock", "b", "stock", "c"])

    def test_o_stock_por_repor_para_o_lote_antes_de_medir(self) -> None:
        for erro in (aplicar.Recusado("x"), OSError("x")):
            with self.subTest(erro=erro):
                self.assertEqual(self.correr({}, reposicoes=([], erro)), 1)
                self.assertEqual(self.resultados(), {"a": "passou", "b": "não correu", "c": "não correu"})
                self.assertEqual((self.corridas, self.accoes[-1]), (["a"], "libertar"))
                self.assertIn("não ficou reposto antes de `b`", self.texto)
                self.assertNotIn(lote.TODAS, self.texto)

    def test_so_comeca_a_que_cabe_no_que_falta_para_o_limite(self) -> None:
        with mock.patch.object(limite, "GASTO_MINOR", {"a": 600_000, "b": 600_000}):
            self.assertEqual(self.correr({}, faltas=(600_001, 600_000)), 0)
            self.assertEqual(self.ordem, ["limite", "stock", "a", "limite", "stock", "b", "stock", "c"])
            self.assertEqual(self.correr({}, faltas=(599_999, 600_000)), 1)
        self.assertEqual(self.resultados(), {"a": "não correu", "b": "passou", "c": "passou"})
        self.assertIn("precisa de 6 000 Kz e faltam 5 999.99 Kz para o limite diário da loja; o dia muda às 23:00 UTC", self.texto)
        self.assertIn(lote.NEM_TODAS, self.texto)
        self.assertNotIn(lote.TODAS, self.texto)
        self.assertNotIn("Parou", self.texto)
        self.assertEqual((self.corridas, self.accoes[-1]), (["b", "c"], "libertar"))

    def test_sem_saber_o_que_falta_a_que_confirma_nao_comeca(self) -> None:
        for erro in (aplicar.Recusado("x"), OSError("x")):
            with self.subTest(erro=erro), mock.patch.object(limite, "GASTO_MINOR", {"b": 1}):
                self.assertEqual(self.correr({}, faltas=(erro,)), 1)
                self.assertEqual(self.resultados(), {"a": "passou", "b": "não correu", "c": "passou"})
                self.assertIn("não se soube quanto falta", self.texto)

    def test_uma_vermelha_no_meio_nao_esconde_as_outras(self) -> None:
        self.assertEqual(self.correr({"b": (1, fim())}), 1)
        self.assertEqual(self.resultados(), {"a": "passou", "b": "falhou", "c": "passou"})
        self.assertEqual(self.accoes[-1], "libertar")

    def test_uma_limpeza_que_falha_para_o_lote(self) -> None:
        for saida in (fim(reposto=False), fim({"erro": "x"}), fim({"contactos_restantes": 1}), fim({"chatwoot": {"erro": "x"}}), ""):
            for codigo in (0, 1) if saida else (2,):
                with self.subTest(saida=saida[-90:], codigo=codigo):
                    self.assertEqual(self.correr({"b": (codigo, saida)}), 1)
                    self.assertEqual(self.resultados(), {"a": "passou", "b": "falhou", "c": "não correu"})
                    self.assertEqual((self.corridas, self.accoes[-1]), (["a", "b"], "libertar"))
                    self.assertIn("a limpeza de `b` não se confirmou", self.texto)
                    self.assertNotIn(lote.TODAS, self.texto)

    def test_a_reserva_perdida_ou_outro_codigo_param_o_lote(self) -> None:
        for segunda in (PERDIDA, OK | {"instalado": MUDADO}, aplicar.Recusado("x")):
            with self.subTest(segunda=segunda):
                self.assertEqual(self.correr({}, {"renovar": [OK, segunda], "libertar": [PERDIDA | {"instalado": MUDADO}]}), 1)
                self.assertEqual(self.resultados(), {"a": "falhou", "b": "não correu", "c": "não correu"})

    def test_staging_que_muda_na_ultima_nao_a_deixa_verde(self) -> None:
        for ultimo in (PERDIDA | {"instalado": INSTALADO}, OK | {"instalado": MUDADO}):
            with self.subTest(ultimo=ultimo):
                self.assertEqual(self.correr({}, {"libertar": [ultimo]}), 1)
                self.assertEqual(self.resultados(), {"a": "passou", "b": "passou", "c": "falhou"})
        self.assertEqual(self.correr({}, {"libertar": [aplicar.Recusado("x")]}), 1)

    def test_sem_ver_o_fim_de_uma_para_e_nao_liberta(self) -> None:
        # O 1 e o 0xC000013A sem a linha `fim`: um filho morto em Windows.
        sem_fim = [(1, ""), (0xC000013A, ""), (0, ""), (1, fim() + fim()), (1, json.dumps({"passo": "fim", "limpeza": {}}))]
        for corrida in [(c, fim()) for c in (*valores.SEM_FIM_SABIDO, -9)] + sem_fim:
            with self.subTest(corrida=corrida):
                self.assertEqual(self.correr({"a": corrida}), 1)
                self.assertEqual(self.resultados(), {"a": "falhou", "b": "não correu", "c": "não correu"})
                self.assertNotIn("libertar", self.accoes)
        with self.assertRaises(KeyboardInterrupt):
            self.correr({"a": KeyboardInterrupt()})
        self.assertNotIn("libertar", self.accoes)
        self.assertIn("fica reservado até caducar", self.texto)

    def test_interrompido_entre_medicoes_nao_diz_que_correram_todas(self) -> None:
        with self.assertRaises(KeyboardInterrupt):
            self.correr({}, {"renovar": [OK, KeyboardInterrupt()]})
        self.assertEqual(self.resultados(), {"a": "passou", "b": "não correu", "c": "não correu"})
        self.assertIn("Parou: interrompido.", self.texto)
        self.assertEqual(self.accoes[-1], "libertar")

    def test_um_erro_do_sistema_nao_tira_o_relatorio(self) -> None:
        self.assertEqual(self.correr({}, {"renovar": [OK, OSError("x")], "libertar": [OSError("x")]}), 1)
        self.assertEqual(self.resultados()["b"], "não correu")

    def test_uma_lista_que_nao_serve_recusa_antes_de_reservar(self) -> None:
        for medicoes in ("", " , ", "a,z", "a,a"):
            with self.subTest(medicoes=medicoes), self.assertRaises(aplicar.Recusado):
                self.correr({}, medicoes=medicoes)
            self.assertEqual(self.accoes, [])

    def test_com_a_loja_limitada_so_param_as_que_criam_produtos(self) -> None:
        with mock.patch.object(limite, "CRIAM_PRODUTOS", frozenset({"b"})):
            self.assertEqual(self.correr({}, limitada=True), 1)
        self.assertEqual(self.corridas, ["a", "c"])
        self.assertEqual(self.resultados(), {"a": "passou", "b": "não correu", "c": "passou"})
        self.assertIn("limitada por Trust & Safety", self.texto)

    def test_ocupado_nao_mede(self) -> None:
        with self.assertRaisesRegex(aplicar.Recusado, "nao comecou, x"):
            self.correr({}, {"tomar": [PERDIDA]})
        self.assertEqual((self.accoes, self.corridas), (["tomar"], []))


class TestAsMedicoes(unittest.TestCase):
    def test_o_cli_da_todas_e_so_as_que_se_correm_sozinhas(self) -> None:
        with mock.patch.object(lote, "comando", return_value=0) as pedido:
            cli.main(["lote", "--medicoes", "carrinho", "--ambiente", "staging", "--ssh", "no", "--chave", "k"])
        conhecidas = pedido.call_args.args[2]
        self.assertLessEqual({"carrinho", "stock", "conversa", "passagem-falhada", "jornada"}, conhecidas)
        self.assertFalse(conhecidas & {"instalacao", "aplicar", "segredos", "atendimento", "reserva", "lote"})

    def test_cada_uma_que_o_cli_conhece_corre_mesmo(self) -> None:
        """Uma que se declare e nao se despache acaba no lint, e sai `conforme` sem ter medido nada (KAM-528)."""
        with mock.patch.object(lote, "comando", return_value=0) as pedido:
            cli.main(["lote", "--medicoes", "carrinho", "--ambiente", "staging", "--ssh", "no", "--chave", "k"])
        for nome in sorted(pedido.call_args.args[2]):
            with self.subTest(nome), mock.patch(f"k3s_staging.{nome.replace('-', '_')}.comando", return_value=7), \
                    mock.patch.object(cli.lint, "varrer", return_value=[]), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli._correr(Path("/r"), argparse.Namespace(comando=nome)), 7)

    def test_corre_o_mesmo_comando_com_a_reserva(self) -> None:
        opcoes = argparse.Namespace(ambiente="staging", ssh="no", chave=Path("/k"))
        with mock.patch.object(subprocess, "Popen") as popen, contextlib.redirect_stdout(io.StringIO()):
            popen.return_value.__enter__.return_value = mock.Mock(stdout=iter(["x\n"]), returncode=3)
            self.assertEqual(lote.correr_uma(Path("/r"), opcoes, "carrinho", "meu"), (3, "x\n"))
        self.assertEqual(popen.call_args.args[0], [
            sys.executable, "-m", "k3s_staging", "--root", "/r", "carrinho", "--ambiente", "staging", "--ssh", "no",
            "--chave", "/k", "--reserva", "meu"])

    def test_o_que_uma_medicao_repoe_diz_se_quando_falha(self) -> None:
        """Um `finally` sem `a_repor()` deixava o lote medir por cima de um preco ou de um servico por repor."""
        vistos = 0
        for ficheiro in sorted(Path(jornada.__file__).parent.glob("*.py")):
            if "conversa.ANCORA" not in ficheiro.read_text(encoding="utf-8") or ficheiro.name == Path(conversa.__file__).name:
                continue
            for no in ast.walk(ast.parse(ficheiro.read_text(encoding="utf-8"))):
                if not (isinstance(no, ast.Constant) and isinstance(no.value, str) and "finally:" in no.value):
                    continue
                for bloco in ast.walk(ast.parse(no.value)):
                    if isinstance(bloco, ast.Try) and bloco.finalbody:
                        vistos += 1
                        with self.subTest(ficheiro=ficheiro.name, linha=bloco.lineno):
                            self.assertEqual(len(bloco.finalbody), 1)
                            self.assertIsInstance(bloco.finalbody[0], ast.With)
                            self.assertEqual(ast.unparse(bloco.finalbody[0].items[0]), "a_repor()")
        self.assertGreaterEqual(vistos, 10)

    def test_a_repor_regista_e_deixa_passar_o_erro(self) -> None:
        espaco: dict = {}
        exec(jornada.A_REPOR, espaco)  # noqa: S102 - o texto e nosso
        with espaco["a_repor"]():
            pass
        self.assertEqual(espaco["POR_REPOR"], [])
        with self.assertRaises(KeyError), espaco["a_repor"]():
            raise KeyError("x")
        self.assertEqual(espaco["POR_REPOR"], ["KeyError"])


if __name__ == "__main__":
    unittest.main()
