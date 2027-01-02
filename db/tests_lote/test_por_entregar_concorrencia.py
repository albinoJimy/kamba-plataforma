"""Duas compras ao mesmo tempo, com um so lugar no que a loja pode ter por entregar (KAM-676, revisao `0234`).

Cada compra confere e grava na mesma transaccao, como o `concluirIntencao` do COM. Sem a tranca, as duas liam o mesmo espaco
livre e cabiam as duas. Esta aqui, e nao na suite `tests`, porque medir a corrida pede *commit*.
"""

from __future__ import annotations

import uuid

import ligacao
from tests import factories
from tests.base import ComBase
from tests_lote.test_confianca_concorrencia import ESPERA, EmFundo, Ligacao

LIMITE, TOTAL = 25_000_000, 5_000_000


class TestDuasComprasAoMesmoTempo(ComBase):
    def setUp(self) -> None:
        super().setUp()
        admin = ligacao.ligar("admin")
        admin.autocommit = True
        self.addCleanup(admin.close)
        self.semente = admin.cursor()
        self.loja, self.outra = self.nova_loja(), self.nova_loja()
        for _ in range(4):
            self.assertEqual(self.comprar(self.semente, self.loja), "cabe")

    def nova_loja(self) -> str:
        loja = factories.tenant(self.semente)
        factories.confianca(self.semente, loja)
        self.semente.execute("UPDATE platform.trust_level SET por_entregar_max_minor = %s WHERE tenant_id = %s", (LIMITE, loja))
        return loja

    def comprar(self, cursor, loja: str) -> str:
        """Confere com a loja trancada e, se couber, grava a encomenda."""
        cursor.execute("SELECT set_config('app.tenant_id', %s, false)", (loja,))
        cursor.execute("SELECT platform.por_entregar_cabe(%s, NULL, NULL, true)", (TOTAL,))
        resposta = cursor.fetchone()[0]
        if resposta == "cabe":
            cursor.execute(
                "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, meio_pagamento) "
                "VALUES (%s, %s, %s, %s, '[]'::jsonb, 'transferencia')",
                (loja, self.contacto[loja] if cursor is not self.semente else self.semear_contacto(loja), uuid.uuid4().hex, TOTAL))
        return resposta

    def semear_contacto(self, loja: str) -> str:
        self.contacto = {**getattr(self, "contacto", {}), loja: factories.contacto(self.semente, loja)}
        return self.contacto[loja]

    def corrida(self, loja: str, acabar: str) -> tuple[bool, str | None, object]:
        """A primeira compra fica a meio. Diz se a segunda esperou, e o que lhe responderam depois de a primeira acabar."""
        self.semear_contacto(loja)
        primeira, segunda = Ligacao("app", self.loja), Ligacao("app", loja)
        try:
            self.assertEqual(self.comprar(primeira.cursor, self.loja), "cabe")
            fundo = EmFundo(lambda: self.comprar(segunda.cursor, loja))
            fundo.start()
            fundo.join(ESPERA)
            esperou = fundo.is_alive()
            getattr(primeira.conexao, acabar)()
            fundo.join(30)
            return esperou, fundo.erro, fundo.resultado
        finally:
            segunda.fechar()
            primeira.fechar()

    def test_a_segunda_espera_e_ja_ve_a_primeira(self) -> None:
        self.assertEqual(self.corrida(self.loja, "commit"), (True, None, "acima_do_limite"))

    def test_se_a_primeira_desiste_a_segunda_cabe(self) -> None:
        self.assertEqual(self.corrida(self.loja, "rollback"), (True, None, "cabe"))

    def test_uma_loja_nao_espera_pela_outra(self) -> None:
        self.assertEqual(self.corrida(self.outra, "commit"), (False, None, "cabe"))
