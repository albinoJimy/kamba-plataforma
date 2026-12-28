"""O fim de uma medicao que compra (KAM-528): entrega o que pagou, com uma loja falsa. O SQL e o COM verdadeiros correm no G1."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, conversa, encomendas_de_ensaio, fecho, jornada, numerario, stock

AQUI = Path(jornada.__file__).parent
RAIZ = AQUI.parents[1]
CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
PASSOS = ["em_preparacao", "em_conferencia", "pronta"]


class Falhou(Exception):
    pass


class Loja:
    """As encomendas e as regras do COM que interessam: um passo de cada vez, com a versao certa."""

    def __init__(self, **encomendas: dict) -> None:
        base = {"estado": "paga", "modo": "levantamento", "preparada": "", "vp": 0, "entrega": "", "ve": 0, "recusa": None, "ficticia": "t", "falta": False}
        self.encomendas = {i: {**base, **e} for i, e in encomendas.items()}
        self.passos: list[tuple[str, str]] = []
        self.por_marcar = 0
        self.resolvidas: list[tuple] = []
        self.emitidos: dict[str, tuple[bool, dict]] = {}

    def sql(self, texto: str) -> list[list[str]]:
        rotulo = re.search(r"/\*q:(\w+)\*/", texto).group(1)
        if rotulo == "por_marcar_como_pagas":
            self.por_marcar -= 1
            return [[str(max(self.por_marcar, 0))]]
        if rotulo == "pagas_por_entregar":
            assert "'cliente'" in texto
            return [[i] for i, e in self.encomendas.items() if e["estado"] == "paga"]
        if rotulo == "por_resolver":
            return [["f1"]]
        if rotulo == "por_confirmar":
            return [[i, e["ficticia"]] for i, e in self.encomendas.items() if e["estado"] == "aguarda_pagamento"]
        if rotulo == "recusar_a_antiga":
            e = self.encomendas[re.search(r"c\.order_id = '(\w+)'", texto).group(1)]
            if e["recusa"] is None:
                e["estado"] = "recusada"
            return [["f" if e["recusa"] else "t"]]
        if rotulo == "antigas":
            return [[i, e["ficticia"]] for i, e in self.encomendas.items() if e["estado"] == "paga"]
        e = self.encomendas[re.search(r"o\.id = '(\w+)'", texto).group(1)]
        return [[str(e[c]) for c in ("estado", "modo", "preparada", "vp", "entrega", "ve")]]

    def no_pod(self, pod: str, _codigo: str, entrada: str) -> mock.Mock:
        pedido = json.loads(entrada)
        corpo = pedido["corpo"]
        assert pod == "onboarding-web"
        if pedido["rota"] != "/internal/transition":
            self.resolvidas.append((pedido["rota"], corpo.get("falta_id") or corpo["cancelamento_id"], corpo.get("aceite")))
            for e in self.encomendas.values():
                e["recusa"] = None if e["falta"] else e["recusa"]
            return self.dizer(200, {"valor": {"feito": True}})
        e = self.encomendas[corpo["order_id"]]
        if e["recusa"] == "nada":
            return mock.Mock(stdout="", returncode=1)
        if e["recusa"] == "conflito":
            return self.dizer(409, {})
        if e["recusa"]:
            return self.dizer(200, {"valor": {"feito": False, "motivo": e["recusa"]}})
        if "preparacao" in corpo:
            assert corpo["expected_version"] == e["vp"] and corpo["preparacao"] == PASSOS[e["vp"]]
            e.update(preparada=corpo["preparacao"], vp=e["vp"] + 1)
        else:
            assert corpo["expected_version"] == e["ve"] and e["preparada"] == "pronta"
            assert (corpo["entrega"] == "entregue") == ("recebido_por" in corpo) == (e["modo"] == "levantamento" or e["ve"] == 1)
            e.update(entrega=corpo["entrega"], ve=e["ve"] + 1, estado={"em_transito": "em_entrega"}.get(corpo["entrega"], "entregue"))
        self.passos.append((corpo["order_id"], corpo.get("preparacao") or corpo["entrega"]))
        return self.dizer(200, {"valor": {"feito": True}})

    @staticmethod
    def dizer(http: int, corpo: dict) -> mock.Mock:
        return mock.Mock(stdout=json.dumps({"http": http, "corpo": corpo}) + "\n", returncode=0)

    def espaco(self, medicao: str = fecho.ENTREGA, nascidos: tuple = ("cliente",)) -> dict:
        def esperar(condicao, _segundos=0):
            return any(condicao() for _ in range(5))

        espaco = {"json": json, "TENANT": "t", "TRACO": "x", "Falhou": Falhou, "nascidos": list(nascidos), "sql": self.sql,
                  "um": lambda t: self.sql(t)[0][0], "esperar": esperar, "no_pod": self.no_pod,
                  "ESPEC": {"recusas": ["100"], "aceites": ["sent"]},
                  "emitir": lambda passo, ok, **v: self.emitidos.__setitem__(passo, (ok, v))}
        exec(jornada.A_REPOR + medicao, espaco)  # noqa: S102 - o guiao e nosso
        return espaco


class TestEntregar(unittest.TestCase):
    def fechar(self, loja: Loja, **mais) -> bool:
        (passo,) = loja.espaco(**mais)["AO_FIM"]
        return passo()

    def test_um_levantamento_entrega_se_do_principio(self) -> None:
        loja = Loja(a={})
        self.assertTrue(self.fechar(loja))
        self.assertEqual([p for _, p in loja.passos], [*PASSOS, "entregue"])
        self.assertEqual(loja.emitidos["as encomendas pagas entregues"], (True, {"entregues": 1, "recusas": {}, "por_marcar_como_pagas": 0}))

    def test_uma_entrega_sai_e_entrega_se_do_ponto_em_que_ia(self) -> None:
        loja = Loja(a={"modo": "entrega", "preparada": "em_conferencia", "vp": 2})
        self.assertTrue(self.fechar(loja))
        self.assertEqual([p for _, p in loja.passos], ["pronta", "em_transito", "entregue"])

    def test_espera_pela_que_se_confirmou_e_ainda_nao_esta_paga(self) -> None:
        loja = Loja()
        loja.por_marcar = 3
        self.fechar(loja)
        self.assertLessEqual(loja.por_marcar, 0)
        self.assertEqual(loja.emitidos, {})

    def test_uma_que_nunca_chega_a_paga_reprova(self) -> None:
        loja = Loja()
        loja.por_marcar = 100
        self.assertFalse(self.fechar(loja))
        self.assertFalse(loja.emitidos["as encomendas pagas entregues"][0])

    def test_o_que_uma_medicao_deixou_a_meio_resolve_se(self) -> None:
        for recusa, rota, aceite in (("artigo_em_falta", "/internal/resolve-missing-item", None),
                                     ("cancelamento_pedido", "/internal/resolve-cancellation", False)):
            with self.subTest(recusa=recusa):
                loja = Loja(a={"recusa": recusa, "falta": True})
                self.assertTrue(self.fechar(loja))
                self.assertEqual(loja.resolvidas, [(rota, "f1", aceite)])
                self.assertEqual(loja.encomendas["a"]["estado"], "entregue")

    def test_uma_recusa_reprova_e_nao_para_as_outras(self) -> None:
        for recusa, motivo in (("artigo_em_falta", "artigo_em_falta"), ("conflito", "HTTP 409"), ("nada", "o painel nao respondeu")):
            with self.subTest(recusa=recusa):
                loja = Loja(a={"recusa": recusa}, b={})
                self.assertFalse(self.fechar(loja))
                self.assertEqual(loja.encomendas["b"]["estado"], "entregue")
                self.assertEqual(loja.emitidos["as encomendas pagas entregues"], (False, {"entregues": 1, "recusas": {"a": motivo}, "por_marcar_como_pagas": 0}))

    def test_sem_clientes_ou_sem_nada_pago_nao_diz_nada(self) -> None:
        self.assertTrue(self.fechar(Loja(a={}), nascidos=()))
        loja = Loja(a={"estado": "entregue"})
        self.assertTrue(self.fechar(loja))
        self.assertEqual((loja.passos, loja.emitidos), ([], {}))


class TestNoGuiao(unittest.TestCase):
    def test_o_g2_nao_ganha_passos(self) -> None:
        """Mudar o que um gate faz e decisao do fundador."""
        self.assertNotIn("AO_FIM.append", jornada.guiao("staging", ["k"], CONFIGURACAO))

    def test_corre_antes_da_limpeza_e_nada_a_impede(self) -> None:
        inicio = jornada.CORPO.index("    falhas = []\n    for passo in AO_FIM:")
        fim = jornada.CORPO[inicio:jornada.CORPO.index("    try:\n        limpeza = limpar()")]

        def certo():
            return True

        def recusada():
            return False

        def sem_ssh():
            raise BrokenPipeError("caiu")

        for passo, esperado in ((certo, ("passou", 0, [])), (recusada, ("falhou", 1, ["recusada"])), (sem_ssh, ("falhou", 1, ["sem_ssh: caiu"]))):
            espaco = {"AO_FIM": [passo], "resultado": "passou", "codigo": 0}
            exec("if True:\n" + fim, espaco)  # noqa: S102 - o guiao e nosso
            self.assertEqual((espaco["resultado"], espaco["codigo"], espaco["falhas"]), esperado)

    def test_o_pago_no_telefone_tambem_se_entrega(self) -> None:
        """O `numerario --telefone conferir` nao cria clientes: o dele nasceu no `preparar`."""
        espaco = {"nascidos": [], "TENANT": "t", "sql": lambda _t: [["cliente", "paga", "paga", "x"]], "exigir": lambda *_, **__: None}
        texto = numerario.MEDICAO
        exec(texto[texto.index("def conferir_o_telefone"):texto.index("def medir_o_numerario")], espaco)  # noqa: S102
        espaco["conferir_o_telefone"]()
        self.assertEqual(espaco["nascidos"], ["cliente"])

    def test_quem_confirma_da_tempo_a_encomenda(self) -> None:
        """A menos de 30 s da criacao, duas confirmacoes sao um sinal de burla da loja de ensaio."""
        confirma = re.compile(r"platform\.(manual_confirmar|numerario_receber|pagamento_manual_receber)\(|evt_emitir\('payment\.manual_confirmed'")
        vistas = 0
        for ficheiro in AQUI.glob("*.py"):
            for funcao in re.split(r"(?m)^def ", ficheiro.read_text(encoding="utf-8")):
                if confirma.search(funcao):
                    vistas += 1
                    self.assertIn("dar_tempo(", funcao[:confirma.search(funcao).start()], f"{ficheiro.name}: {funcao[:40]}")
        self.assertEqual(vistas, 7)
        regras = (RAIZ / "packages/core-ts/src/trust/regras.ts").read_text(encoding="utf-8")
        limiar = int(re.search(r"segundosDeConfirmacao: (\d+)", regras).group(1))
        self.assertGreater(int(re.search(r"(?m)^SEGUNDOS_ATE_CONFIRMAR = (\d+)$", stock.MEDICAO).group(1)), limiar)


class TestAsAntigas(unittest.TestCase):
    MEDICAO = fecho.ENTREGA + encomendas_de_ensaio.MEDICAO

    def test_so_fecha_as_ficticias_e_conta_as_outras(self) -> None:
        loja = Loja(a={}, b={"ficticia": "f"}, c={})
        loja.espaco(self.MEDICAO)["fechar_as_antigas"]()
        self.assertEqual([e["estado"] for e in loja.encomendas.values()], ["entregue", "paga", "entregue"])
        self.assertEqual(loja.emitidos["as antigas entregues"], (True, {"entregues": 2, "recusas": {}, "ficam_de_fora": 1}))

    def test_so_recusa_os_pagamentos_ficticios(self) -> None:
        loja = Loja(a={"estado": "aguarda_pagamento"}, b={"estado": "aguarda_pagamento", "ficticia": "f"}, c={})
        loja.espaco(self.MEDICAO)["recusar_as_antigas"]()
        self.assertEqual([e["estado"] for e in loja.encomendas.values()], ["recusada", "aguarda_pagamento", "paga"])
        self.assertEqual(loja.emitidos["as antigas por confirmar recusadas"], (True, {"recusadas": 1, "ficam_de_fora": 1}))

    def test_um_pagamento_que_nao_se_recusa_reprova(self) -> None:
        loja = Loja(a={"estado": "aguarda_pagamento", "recusa": "x"}, b={"estado": "aguarda_pagamento"})
        with self.assertRaisesRegex(Falhou, "1 pagamento"):
            loja.espaco(self.MEDICAO)["recusar_as_antigas"]()
        self.assertEqual(loja.encomendas["b"]["estado"], "recusada")

    def test_uma_que_o_com_recusa_reprova_depois_das_outras(self) -> None:
        loja = Loja(a={"recusa": "artigo_em_falta"}, b={})
        with self.assertRaisesRegex(Falhou, "1 encomenda"):
            loja.espaco(self.MEDICAO)["fechar_as_antigas"]()
        self.assertEqual(loja.encomendas["b"]["estado"], "entregue")

    def test_o_guiao_desvia_o_dono_e_so_corre_em_staging(self) -> None:
        texto = encomendas_de_ensaio.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertIn("    with dono_desviado():\n        recusar_as_antigas()\n        fechar_as_antigas()\n", texto)
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            encomendas_de_ensaio.guiao("staging", ["k"], CONFIGURACAO)
        with self.assertRaises(aplicar.Recusado):
            encomendas_de_ensaio.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


if __name__ == "__main__":
    unittest.main()
