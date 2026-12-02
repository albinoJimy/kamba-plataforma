"""As leituras da base (KAM-281): so leitura, e nada pessoal na saida."""

from __future__ import annotations

import datetime
import json
import re
import unittest
from pathlib import Path

from compra_real import base, evidencia

RAIZ = Path(__file__).resolve().parents[3]
T0 = datetime.datetime(2026, 12, 2, 13, 0, tzinfo=datetime.timezone.utc)
REF = "R" + "7" * 4  # a forma nao interessa: o que se mede e que nao sai


def em(segundos: float) -> datetime.datetime:
    return T0 + datetime.timedelta(seconds=segundos)


class Cursor:
    """Responde pela primeira constante `SQL_*` que o pedido for, e regista a ordem."""

    def __init__(self, respostas: dict[str, list]) -> None:
        self.respostas = respostas
        self.feitos: list[str] = []
        self._ultimo: list = []

    def execute(self, sql, args=()):
        nome = next((n for n in dir(base) if n.startswith("SQL_") and getattr(base, n) == sql), sql)
        self.feitos.append(nome)
        self._ultimo = self.respostas.get(nome, [])

    def fetchall(self):
        return self._ultimo


class Ligacao:
    def __init__(self, cursor):
        self.c = cursor
        self.fechada = self.desfeita = False

    def cursor(self):
        return self.c

    def rollback(self):
        self.desfeita = True

    def close(self):
        self.fechada = True


def respostas_de_uma_compra() -> dict[str, list]:
    linhas = [{"sku": "stg-cabo", "qty": 1}]
    return {
        "SQL_AGORA": [(em(90),)],
        "SQL_PRIMEIRA_ENTRADA": [(em(5), 4)],
        "SQL_PRIMEIRA_RESPOSTA": [(em(7), em(8.5), em(9.25))],
        "SQL_CONTACTOS": [(1,)],
        "SQL_ENCOMENDAS": [("o1", "contacto-1", "paga", em(20), em(63), "provider_autenticado", json.dumps(linhas))],
        "SQL_LLM": [(0,)],
        "SQL_SAIDAS": [("sent", 3, 0)],
        "SQL_AUDITORIA": [("order.transition", 2)],
        "SQL_STOCK": [("stg-cabo", 19, 0)],
        "SQL_TRANSFERENCIAS": [(0, 3)],
        "SQL_COBRANCAS": [("c1", REF, "paga", "proxypay_rps", "referencia", None)],
        "SQL_LEDGER": [("pagamento_recebido", "hmac", "informativo", 1, em(60)),
                       ("pagamento_confirmado", "hmac", "aceite", 1, em(60.5))],
        "SQL_CADEIA": [(0,)],
        "SQL_REFERENCIA_NA_MENSAGEM": [(1,)],
        "SQL_ORDER_PAID": [(1,)],
        "SQL_AVISOS_DE_PAGA": [(1,)],
    }


class TestLer(unittest.TestCase):
    def test_a_transaccao_e_so_de_leitura_e_fecha(self):
        cursor = Cursor({"SQL_AGORA": [(T0,)], "SQL_STOCK": []})
        ligacao = Ligacao(cursor)
        base.ler("inicio", [], ligar=lambda: ligacao)
        self.assertEqual(cursor.feitos[0], "SET TRANSACTION READ ONLY")
        self.assertTrue(ligacao.desfeita and ligacao.fechada)

    def test_um_passo_desconhecido_fecha_na_mesma(self):
        ligacao = Ligacao(Cursor({}))
        with self.assertRaises(SystemExit):
            base.ler("apagar", [], ligar=lambda: ligacao)
        self.assertTrue(ligacao.fechada)

    def test_so_num_pod_e_por_python_c(self):
        self.assertEqual(base.principal(["inicio"], {"KUBERNETES_SERVICE_HOST": "x", "KAMBA_DB_HOST": "postgres"}), 2)


class TestMedir(unittest.TestCase):
    def setUp(self):
        self.medido = base.medir(Cursor(respostas_de_uma_compra()), "2026-12-02T13:00:00.000000Z")

    def test_os_tempos(self):
        self.assertEqual(self.medido["resposta"]["aceite_pela_meta_s"], 3.5)
        self.assertEqual(self.medido["resposta"]["entregue_no_telemovel_s"], 4.25)
        self.assertEqual(self.medido["encomenda"]["paga_desde_o_pagamento_s"], 3.0)

    def test_as_contagens(self):
        e = self.medido["encomenda"]
        self.assertEqual((e["order_paid"], e["avisos_de_paga"], e["quantidades"]), (1, 1, {"stg-cabo": 1}))
        self.assertTrue(e["referencia_na_mensagem"])
        self.assertEqual(self.medido["v_transfer_audit"], {"na_janela": 0, "da_loja": 3})

    def test_a_referencia_nao_sai(self):
        texto = json.dumps(self.medido, default=str)
        self.assertNotIn(REF, texto)
        self.assertNotIn("contacto-1", texto)

    def test_sem_os_resumos_a_saida_passa_o_funil(self):
        self.medido["encomenda"].pop("referencias_sha256")
        self.assertEqual(evidencia.achados_em(json.loads(json.dumps(self.medido, default=str))), [])

    def test_sem_encomenda_nao_le_a_cobranca(self):
        respostas = respostas_de_uma_compra() | {"SQL_ENCOMENDAS": []}
        cursor = Cursor(respostas)
        medido = base.medir(cursor, "2026-12-02T13:00:00.000000Z")
        self.assertNotIn("encomenda", medido)
        self.assertNotIn("SQL_COBRANCAS", cursor.feitos)


class TestCruzamentos(unittest.TestCase):
    """Os valores que vivem noutro sitio, conferidos contra la, e nao copiados as cegas."""

    def test_o_tenant_e_o_da_loja(self):
        texto = (RAIZ / "db" / "loja_staging.py").read_text(encoding="utf-8")
        self.assertIn(f'TENANT = "{base.TENANT}"', texto)

    def test_o_aviso_de_paga_e_o_do_agr(self):
        texto = (RAIZ / "services" / "agr" / "src" / "kamba_agr" / "eventos" / "handlers.py").read_text(encoding="utf-8")
        self.assertIn(f'"{base.TEXTO_DE_PAGA}"', texto)

    def test_as_tabelas_existem_nas_revisoes(self):
        revisoes = "\n".join(p.read_text(encoding="utf-8") for p in (RAIZ / "db" / "migrations" / "versions").glob("*.py"))
        consultas = " ".join(getattr(base, n) for n in dir(base) if n.startswith("SQL_"))
        for tabela in sorted(set(re.findall(r"(?:platform|dat)\.[a-z_]+", consultas))):
            nome = tabela.split(".")[1]
            with self.subTest(tabela):
                self.assertRegex(revisoes, rf"(TABLE|VIEW|FUNCTION|create_table\(\s*\"|= \")[^\n]*{nome}")


if __name__ == "__main__":
    unittest.main()
