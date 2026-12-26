"""O stock por loja ou armazem, pelo COM contra a base real (KAM-391).

O dono declara os pontos e reparte um artigo pelas rotas do painel, e a encomenda reserva pelas do
AGR. O que so a base recusa esta em `db/tests_encomendas/test_pontos_de_stock.py`; aqui mede-se que o
COM lhe diz o ponto certo, e o que responde quando perde a corrida.
"""

from __future__ import annotations

import concurrent.futures
import unittest
import uuid

from tests_entrada.encomendas import SKU, EncomendasDoCom
from tests_entrada.test_pontos_de_levantamento import SEMPRE


class TestStockPorPonto(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({
            "COM_PONTOS_DE_LEVANTAMENTO": "1", "COM_STOCK_DO_DONO": "1", "COM_PONTOS_DE_STOCK": "1",
            "COM_PREPARACAO": "1", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.oferta(stock_quantidade=5)
        self.maianga, self.viana = (self.loja_de_levantamento(n) for n in ("Maianga", "Viana"))

    # ------------------------------------------------------------- passos

    def do_dono(self, rota: str, corpo: dict, codigo: int = 200) -> dict:
        lido, resposta = self.chamar(rota, corpo, actor="dono")
        self.assertEqual(lido, codigo, f"{resposta}{self.com.diagnostico()}")
        return resposta.get("valor") or resposta

    def loja_de_levantamento(self, nome: str) -> str:
        return self.do_dono("save-pickup-point", {
            "id": None, "versao": 0, "nome": nome, "endereco": f"Rua de ensaio, {nome}", "contacto_publico": None,
            "horario": SEMPRE, "preparacao_min": 0, "activo": True})["id"]

    def ponto(self, nome: str, loja: str | None = None, **campos) -> dict:
        return self.do_dono("save-stock-point", {
            "id": None, "versao": 0, "nome": nome, "levantamento_ponto_id": loja, "activo": True, **campos})

    def artigo(self) -> dict:
        return self.do_dono("stock-points", {"sku": SKU})["artigo"]

    def repartir(self, *partes: tuple[dict, int]) -> dict:
        pontos = [{"id": p["id"], "quantidade": q} for p, q in partes]
        return self.do_dono("split-stock", {"sku": SKU, "versao": self.artigo()["versao"], "pontos": pontos})

    def em_dois(self, na_loja: int, no_armazem: int) -> tuple[dict, dict]:
        """A loja da Maianga e um armazem de onde ninguem levanta."""
        loja, armazem = self.ponto("Loja", self.maianga), self.ponto("Armazem")
        self.assertEqual(self.repartir((loja, na_loja), (armazem, no_armazem))["desfecho"], "gravada")
        return loja, armazem

    def propor(self, qty: int = 1, **campos) -> tuple[dict, dict]:
        """`(o corpo do create-order, o levantamento)`, de um carrinho novo."""
        rascunho = {
            "contact_id": self.contacto, "draft_id": f"d-{uuid.uuid4().hex[:12]}", "draft_version": 1,
            "entrega_modo": "levantamento", "linhas": [{"sku": SKU, "qty": qty}]}
        codigo, resposta = self.chamar("propose-cart", {**rascunho, "com_ponto": True, **campos})
        self.assertEqual(codigo, 200, resposta)
        valor = resposta["valor"]
        corpo = {**rascunho, "cart_id": valor["cart_id"], "total_esperado_minor": valor["total_minor"]}
        return corpo, valor["levantamento"]

    def niveis(self) -> dict[str, tuple[int, int]]:
        self.cursor.execute(
            "SELECT p.nome, n.quantidade, n.reservada FROM platform.stock_levels n "
            "  JOIN platform.stock_points p ON p.id = n.ponto_id WHERE n.tenant_id = %s", (self.tenant,))
        return {nome: (int(q), int(r)) for nome, q, r in self.cursor.fetchall()}

    def total(self) -> tuple[int, int]:
        self.cursor.execute(
            "SELECT stock_quantidade, stock_reservada FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s",
            (self.tenant, SKU))
        return tuple(int(v) for v in self.cursor.fetchone())

    # ------------------------------------------------------------- ensaios

    def test_com_um_so_ponto_tudo_fica_como_antes(self) -> None:
        so = self.ponto("Loja", self.maianga)
        self.do_dono("split-stock", {
            "sku": SKU, "versao": self.artigo()["versao"], "pontos": [{"id": so["id"], "quantidade": 9}]})
        self.assertEqual((self.artigo()["pontos"], self.total()), ([], (5, 0)))
        corpo, falta = self.propor()
        # As duas lojas de levantamento continuam a escolha, tenha a loja declarado stock nelas ou nao.
        self.assertEqual([p["nome"] for p in falta["pontos"]], ["Maianga", "Viana"])
        self.criar({**corpo, "levantamento_ponto_id": self.viana})
        self.assertEqual((self.niveis(), self.total()), ({}, (5, 1)))

    def test_com_a_flag_e_sem_artigos_repartidos_o_agr_anterior_nao_ve_nada_de_novo(self) -> None:
        """Em `staging` o `com` e o `agr` trocam quase ao mesmo tempo, ja com a flag."""
        antes = [self.propor(qty)[1] for qty in (1, 5)] + [self.propor(levantamento_ponto_id=self.viana)[1]]
        # Declarar os pontos nao chega: so a reparticao de um artigo muda o que se responde.
        self.ponto("Loja", self.maianga), self.ponto("Armazem")
        depois = [self.propor(qty)[1] for qty in (1, 5)] + [self.propor(levantamento_ponto_id=self.viana)[1]]
        self.assertEqual(depois, antes)
        self.assertEqual([r.get("motivo") for r in depois], ["ponto_em_falta", "ponto_em_falta", None])
        corpo, _ = self.propor()
        self.criar({**corpo, "levantamento_ponto_id": self.viana})
        self.assertEqual((self.niveis(), self.total()), ({}, (5, 1)))

    def test_o_total_e_a_soma_e_a_reserva_sai_do_ponto_onde_se_levanta(self) -> None:
        self.em_dois(2, 7)
        self.assertEqual(self.total(), (9, 0))
        corpo, onde = self.propor(2)
        # So a Maianga se serve de um ponto com o artigo: nao se pergunta.
        self.assertEqual(onde["nome"], "Maianga")
        self.criar({**corpo, "levantamento_ponto_id": onde["id"]})
        self.assertEqual((self.niveis(), self.total()), ({"Loja": (2, 2), "Armazem": (7, 0)}, (9, 2)))
        # Ha sete no armazem, e ja nenhum onde o cliente o possa ir buscar.
        self.assertEqual(self.propor()[1], {"motivo": "ponto_sem_stock", "pontos": []})
        self.assertEqual(self.propor(levantamento_ponto_id=self.viana)[1], {"motivo": "ponto_sem_stock", "pontos": []})

    def test_o_ponto_sem_o_artigo_mostra_os_que_o_tem(self) -> None:
        loja, outra = self.ponto("Loja", self.maianga), self.ponto("Outra", self.viana)
        self.repartir((loja, 1), (outra, 3))
        self.assertEqual([p["nome"] for p in self.propor()[1]["pontos"]], ["Maianga", "Viana"])
        falta = self.propor(2, levantamento_ponto_id=self.maianga)[1]
        self.assertEqual((falta["motivo"], [p["nome"] for p in falta["pontos"]]), ("ponto_sem_stock", ["Viana"]))

    def test_a_ultima_unidade_de_um_ponto_so_se_vende_uma_vez(self) -> None:
        """KAM-045 por ponto: o total chegava para os dois, e o ponto nao."""
        self.em_dois(1, 9)
        corpos = []
        for _ in range(2):
            corpo, onde = self.propor()
            corpos.append({**corpo, "levantamento_ponto_id": onde["id"]})
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            respostas = list(fios.map(lambda c: self.chamar("create-order", c), corpos))
        self.assertEqual(sorted(c for c, _ in respostas)[0], 200, respostas)
        [perdeu] = [r for c, r in respostas if c != 200]
        self.assertIn(perdeu["erro"], ("VALIDATION_ERROR", "OUT_OF_STOCK"), perdeu)
        self.assertEqual((self.niveis(), self.total()), ({"Loja": (1, 1), "Armazem": (9, 0)}, (10, 1)))

    def test_sem_ponto_de_levantamento_a_linha_pode_sair_de_dois(self) -> None:
        self.em_dois(2, 3)
        corpo, _ = self.propor(4)
        encomenda = self.criar(corpo)["orderId"]
        self.assertEqual(self.total(), (5, 4))
        self.assertEqual(sum(r for _, r in self.niveis().values()), 4)
        self.cursor.execute(
            "WITH o AS (UPDATE platform.orders_mirror SET meio_pagamento = 'numerario_loja', "
            "  estado = 'aguarda_pagamento', version = version + 1 WHERE id = %s RETURNING tenant_id, id, version) "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, causa, actor_kind, actor_id, version) "
            "SELECT tenant_id, id, 'criada', 'aguarda_pagamento', 'ensaio', 'sistema', 'ensaio', version FROM o", (encomenda,))
        [lida] = self.do_dono("preparations", {})["encomendas"]
        self.assertEqual({s["ponto"]: s["qty"] for s in lida["saiDe"]}, {n: r for n, (_, r) in self.niveis().items()})

    def test_o_dono_nao_conta_menos_do_que_esta_reservado_nem_por_cima_de_uma_venda(self) -> None:
        loja, armazem = self.em_dois(2, 3)
        antiga = self.artigo()["versao"]
        corpo, onde = self.propor(2)
        self.criar({**corpo, "levantamento_ponto_id": onde["id"]})
        self.assertEqual(self.repartir((loja, 1), (armazem, 4)), {"desfecho": "abaixo_do_reservado"})
        pontos = [{"id": loja["id"], "quantidade": 8}, {"id": armazem["id"], "quantidade": 3}]
        conflito = self.do_dono("split-stock", {"sku": SKU, "versao": antiga, "pontos": pontos}, 409)
        self.assertEqual(conflito["desfecho"], "mudou")
        self.assertEqual(self.niveis(), {"Loja": (2, 2), "Armazem": (3, 0)})

    def test_desligar_o_penultimo_junta_e_a_encomenda_continua_a_valer(self) -> None:
        loja, armazem = self.em_dois(5, 0)
        corpo, onde = self.propor()
        self.criar({**corpo, "levantamento_ponto_id": onde["id"]})
        self.do_dono("save-stock-point", {
            "id": loja["id"], "versao": 1, "nome": "Loja", "levantamento_ponto_id": self.maianga, "activo": False}, 400)
        self.do_dono("save-stock-point", {
            "id": armazem["id"], "versao": 1, "nome": "Armazem", "levantamento_ponto_id": None, "activo": False})
        self.assertEqual((self.niveis(), self.total(), self.contar("stock_reservations")), ({}, (5, 1), 1))

    def test_o_total_de_um_artigo_repartido_nao_se_escreve(self) -> None:
        self.em_dois(2, 3)
        self.cursor.execute("SELECT preco_minor FROM platform.offer_terms WHERE tenant_id = %s", (self.tenant,))
        preco = str(self.cursor.fetchone()[0])
        codigo, resposta = self.chamar("update-offer", {
            "sku": SKU, "preco_tipo": "fixo", "preco_minor": preco, "versao": self.artigo()["versao"], "stock": 50},
            actor="dono")
        self.assertNotEqual(codigo, 200, resposta)
        self.assertEqual(self.total(), (5, 0))

    def test_so_o_dono_da_loja_le_e_reparte(self) -> None:
        loja, armazem = self.em_dois(2, 3)
        for rota, corpo in (
            ("stock-points", {"sku": SKU}),
            ("split-stock", {"sku": SKU, "versao": self.artigo()["versao"], "pontos": []}),
            ("save-stock-point", {"id": None, "versao": 0, "nome": "Outro", "levantamento_ponto_id": None, "activo": True}),
        ):
            codigo, resposta = self.chamar(rota, corpo, actor="agente")
            self.assertEqual((codigo, resposta.get("erro")), (400, "VALIDATION_ERROR"), (rota, resposta))
        self.assertEqual(self.niveis(), {"Loja": (2, 0), "Armazem": (3, 0)})
        super().nova_loja()  # a sessao passa a ser a de outra loja
        self.assertEqual(self.do_dono("stock-points", {"sku": SKU})["pontos"], [])
        pontos = [{"id": p["id"], "quantidade": 1} for p in (loja, armazem)]
        self.assertEqual(self.do_dono("split-stock", {
            "sku": SKU, "versao": self.artigo()["versao"], "pontos": pontos}), {"desfecho": "ponto_desligado"})


if __name__ == "__main__":
    unittest.main()
