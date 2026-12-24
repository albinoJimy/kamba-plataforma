"""As zonas de entrega em `staging` (KAM-396): o guiao sobre o do G2, o veredicto e as zonas desligadas, com um no falso."""

from __future__ import annotations

import base64
import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, entregas, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = entregas.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_as_zonas()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                entregas.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            entregas.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: um COM com zonas, que obedece (ou nao) a taxa e a zona desligada."""

    def __init__(self, *, flag="1", soma=True, repara=True, serve_desligada=False, adivinha=False) -> None:
        self.flag, self.soma, self.repara = flag, soma, repara
        self.serve_desligada, self.adivinha = serve_desligada, adivinha
        self.zonas: dict[str, dict] = {}
        self.pedidos, self.emitidos = 0, {}

    def activas(self) -> list[dict]:
        return [z for z in self.zonas.values() if z["activa"]]

    def destino(self, texto: str) -> dict:
        achadas = [z for z in self.activas() if texto.lower() in [x.lower() for x in (z["municipio"], *z["bairros"])]]
        if len(achadas) == 1 or (achadas and self.adivinha):
            return {"resultado": "uma", "zona": achadas[0], "por": "bairro"}
        return {"resultado": "varias", "zonas": achadas} if achadas else {"resultado": "nenhuma"}

    def com(self, rota: str, corpo: dict) -> tuple[int, dict]:
        if rota.endswith("save-delivery-zone"):
            ident = corpo["id"] or f"z{len(self.zonas)}"
            if corpo["versao"] != self.zonas.get(ident, {"versao": 0})["versao"]:
                return 409, {"tipo": "conflito"}
            campos = {k: corpo[k] for k in ("nome", "provincia", "municipio", "bairros", "currency", "activa")}
            self.zonas[ident] = {**campos, "id": ident, "precoMinor": corpo["preco_minor"], "versao": corpo["versao"] + 1}
            return 200, {"valor": self.zonas[ident]}
        if rota.endswith("delivery-zones"):
            zonas = list(self.zonas.values()) if corpo["todas"] else self.activas()
            return 200, {"valor": {"zonas": zonas, "destino": self.destino(corpo["destino"]) if "destino" in corpo else None}}
        zona = self.zonas[corpo["entrega_zona_id"]]
        if not zona["activa"] and not self.serve_desligada:
            return 400, {"erro": "VALIDATION_ERROR", "motivo": "zona_indisponivel", "zonas": self.activas()}
        taxa = zona["precoMinor"]
        if rota.endswith("propose-cart"):
            return 200, {"valor": {"cart_id": "c", "subtotal_minor": "250000", "entrega_minor": taxa,
                                   "entrega_zona": {"id": zona["id"], "nome": zona["nome"]},
                                   "total_minor": str(250_000 + int(taxa) * self.soma)}}
        if corpo["entrega_esperada_minor"] != taxa and self.repara:
            return 409, {"erro": "PRICE_CHANGED", "motivo": "taxa_mudada", "zonas": self.activas()}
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
                  "um": lambda _t: str(self.pedidos),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + stock.MEDICAO + entregas.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_as_zonas"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_nao_encomenda_e_desliga_as_zonas_e_a_segunda_corrida_reusa_as(self) -> None:
        no = No()
        for _ in range(2):
            no.emitidos.clear()
            self.assertTrue(no.correr(), no.emitidos)
            self.assertEqual(len(no.emitidos), 7)
            self.assertTrue(all(no.emitidos.values()), no.emitidos)
            self.assertEqual((no.pedidos, len(no.zonas), no.activas()), (0, 2, []))

    def test_cada_defeito_reprova_e_as_zonas_ficam_desligadas(self) -> None:
        for passo, no in (("o destino escrito", No(adivinha=True)), ("a taxa no carrinho", No(soma=False)),
                          ("a taxa que mudou", No(repara=False)), ("a zona desligada", No(serve_desligada=True))):
            with self.subTest(passo):
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo])
                self.assertEqual(no.activas(), [])

    def test_sem_a_flag_nao_escreve_nada(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(no.zonas, {})


if __name__ == "__main__":
    unittest.main()
