"""Os pontos de levantamento em `staging` (KAM-397): o guiao sobre o do G2, o veredicto e os pontos desligados, com um no falso."""

from __future__ import annotations

import base64
import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, entregas, jornada, levantamento, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = levantamento.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_pontos()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                levantamento.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            levantamento.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: um COM com um ponto da loja, que obedece (ou nao) a escolha e ao ponto desligado."""

    def __init__(self, *, flag="1", escolhe_sozinho=False, com_morada=True, serve_desligado=False) -> None:
        self.flag, self.escolhe_sozinho = flag, escolhe_sozinho
        self.com_morada, self.serve_desligado = com_morada, serve_desligado
        self.pontos: dict[str, dict] = {"loja": {"id": "loja", "versao": 1, "nome": "Maianga", "activo": True,
                                                 "endereco": "Rua da Samba, 12", "horario": ["08:00-12:00"] * 7}}
        self.pedidos, self.emitidos = 0, {}

    def activos(self) -> list[str]:
        return [p["nome"] for p in self.pontos.values() if p["activo"]]

    def com(self, rota: str, corpo: dict) -> tuple[int, dict]:
        lista = [p for p in self.pontos.values() if p["activo"]]
        if rota.endswith("save-pickup-point"):
            ident = corpo["id"] or f"p{len(self.pontos)}"
            if corpo["versao"] != self.pontos.get(ident, {"versao": 0})["versao"]:
                return 409, {"tipo": "conflito"}
            campos = {k: corpo[k] for k in ("nome", "endereco", "horario", "activo")}
            self.pontos[ident] = {**campos, "id": ident, "versao": corpo["versao"] + 1}
            return 200, {"valor": self.pontos[ident]}
        if rota.endswith("pickup-points"):
            return 200, {"valor": {"pontos": list(self.pontos.values()) if corpo["todos"] else lista}}
        escolhido = self.pontos.get(corpo.get("levantamento_ponto_id"), lista[0] if self.escolhe_sozinho else None)
        if rota.endswith("propose-cart"):
            onde = {"motivo": "ponto_em_falta", "pontos": lista}
            if escolhido:
                onde = {**escolhido, "prontoDesde": "2026-12-24T09:00:00Z"}
                if not self.com_morada:
                    onde["endereco"] = None
            return 200, {"valor": {"cart_id": "c", "total_minor": "250000", "levantamento": onde}}
        if not escolhido["activo"] and not self.serve_desligado:
            return 400, {"erro": "VALIDATION_ERROR", "motivo": "ponto_indisponivel", "pontos": lista}
        self.pedidos += 1
        return 200, {"valor": {}}

    def no_pod(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        http, corpo = self.com(pedido["rota"], pedido["corpo"])
        return mock.Mock(stdout=json.dumps({"http": http, "corpo": corpo}), returncode=0)

    def correr(self) -> bool:
        cliente = mock.Mock(contacto="c")
        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": "x", "Falhou": Falhou, "Cliente": lambda: cliente, "no_pod": self.no_pod,
                  "kubectl": lambda *_, **__: mock.Mock(stdout=self.flag, returncode=0),
                  "um": lambda t: ("" if self.activos() else "t") if "q:lojas_sem_ponto" in t else str(self.pedidos),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + stock.MEDICAO + entregas.MEDICAO + levantamento.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        try:
            espaco["medir_os_pontos"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_nao_encomenda_e_so_deixa_ligado_o_ponto_da_loja(self) -> None:
        no = No()
        for _ in range(2):
            no.emitidos.clear()
            self.assertTrue(no.correr(), no.emitidos)
            self.assertEqual(len(no.emitidos), 7)
            self.assertTrue(all(no.emitidos.values()), no.emitidos)
            self.assertEqual((no.pedidos, len(no.pontos), no.activos()), (0, 3, ["Maianga"]))

    def test_uma_loja_sem_pontos_fica_com_o_de_ensaio_e_so_um(self) -> None:
        no = No()
        no.pontos.clear()
        for _ in range(2):
            self.assertTrue(no.correr(), no.emitidos)
            self.assertEqual((no.activos(), len(no.pontos)), (["Loja de ensaio"], 3))

    def test_cada_defeito_reprova_e_os_pontos_ficam_desligados(self) -> None:
        for passo, no in (("falta escolher", No(escolhe_sozinho=True)), ("o ponto no carrinho", No(com_morada=False)),
                          ("o ponto desligado", No(serve_desligado=True))):
            with self.subTest(passo):
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo])
                self.assertEqual(no.activos(), ["Maianga"])

    def test_sem_a_flag_nao_escreve_nada(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(list(no.pontos), ["loja"])


if __name__ == "__main__":
    unittest.main()
