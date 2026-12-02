"""As leituras da base (KAM-281): so leitura, sem o dono, e nada pessoal na saida."""

from __future__ import annotations

import datetime
import io
import json
import re
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from compra_real import base, evidencia

RAIZ = Path(__file__).resolve().parents[3]
T0 = datetime.datetime(2026, 12, 2, 13, 0, tzinfo=datetime.timezone.utc)
REF = "R" + "7" * 4  # a forma nao interessa: o que se mede e que nao sai
SAL = "sal-de-ensaio"


def em(segundos: float) -> datetime.datetime:
    return T0 + datetime.timedelta(seconds=segundos)


class Cursor:
    """Responde pela constante `SQL_*` que o pedido for, e regista o nome e os argumentos."""

    def __init__(self, respostas: dict[str, list]) -> None:
        self.respostas = respostas
        self.feitos: list[str] = []
        self.argumentos: dict[str, tuple] = {}
        self._ultimo: list = []

    def execute(self, sql, args=()):
        nome = next((n for n in dir(base) if n.startswith("SQL_") and getattr(base, n) == sql), sql)
        self.feitos.append(nome)
        self.argumentos[nome] = tuple(args)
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
        "SQL_CONTACTOS": [(3,)],
        "SQL_ENCOMENDAS": [("o1", "contacto-1", "paga", em(20), em(63), "provider_autenticado", json.dumps(linhas))],
        "SQL_LLM": [(2,)],
        "SQL_SAIDAS": [("sent", 3, 0)],
        "SQL_AUDITORIA": [("order.transition", 2)],
        "SQL_STOCK": [("stg-cabo", 19, 0)],
        "SQL_TRANSFERENCIAS": [(0, 3)],
        "SQL_COBRANCAS": [("c0", "R0000", "falhada", "proxypay_rps", "referencia", "rejeitada_provider"),
                          ("c1", REF, "paga", "proxypay_rps", "referencia", None)],
        "SQL_LEDGER": [("pagamento_recebido", "hmac", "informativo", 1, em(60), em(58)),
                       ("pagamento_confirmado", "hmac", "aceite", 1, em(60.5), em(58))],
        "SQL_CADEIA": [(0,)],
        "SQL_REFERENCIA_NA_MENSAGEM": [(1,)],
        "SQL_ORDER_PAID": [(1,)],
        "SQL_AVISOS_DE_PAGA": [(1, 1)],
    }


class TestLer(unittest.TestCase):
    def test_dois_papeis_sem_o_dono_so_de_leitura_e_fecham(self):
        cursores, ligacoes = {}, {}

        def ligar(papel):
            cursores[papel] = Cursor({"SQL_AGORA": [(T0,)], "SQL_STOCK": []})
            ligacoes[papel] = Ligacao(cursores[papel])
            return ligacoes[papel]

        base.ler("inicio", [], ligar=ligar)
        self.assertEqual(sorted(ligacoes), ["app", "batch"])
        self.assertNotIn("admin", base.PAPEIS)
        for papel, c in cursores.items():
            self.assertEqual(c.feitos[0], "SET TRANSACTION READ ONLY", papel)
            self.assertTrue(ligacoes[papel].desfeita and ligacoes[papel].fechada, papel)

    def test_um_passo_desconhecido_fecha_na_mesma(self):
        ligacoes = []

        def ligar(papel):
            ligacoes.append(Ligacao(Cursor({})))
            return ligacoes[-1]

        with self.assertRaises(SystemExit):
            base.ler("apagar", [], ligar=ligar)
        self.assertTrue(all(lig.fechada for lig in ligacoes))

    def test_as_consultas_da_conversa_vao_pelo_app(self):
        batch, app = Cursor(respostas_de_uma_compra()), Cursor(respostas_de_uma_compra())
        base.medir(batch, "2026-12-02T13:00:00.000000Z", SAL, conversa=app)
        conversa = {"SQL_PRIMEIRA_RESPOSTA", "SQL_CONTACTOS", "SQL_REFERENCIA_NA_MENSAGEM", "SQL_AVISOS_DE_PAGA"}
        self.assertEqual(set(app.feitos), conversa)
        self.assertFalse(conversa & set(batch.feitos))


class TestPrincipal(unittest.TestCase):
    POD = {"KUBERNETES_SERVICE_HOST": "x", "KAMBA_DB_HOST": "postgres"}

    def correr(self, ambiente, por_ficheiro=False):
        saida = io.StringIO()
        with redirect_stdout(saida):
            codigo = base.principal(["inicio"], ambiente, por_ficheiro=por_ficheiro, ler_=lambda p, a: {"ok": p})
        return codigo, saida.getvalue()

    def test_dentro_de_um_pod_da_pilha(self):
        self.assertEqual(self.correr(self.POD), (0, '{"ok": "inicio"}\n'))

    def test_pelo_ficheiro_recusa(self):
        self.assertEqual(self.correr(self.POD, por_ficheiro=True)[0], 2)
        self.assertEqual(base.principal(["inicio"], self.POD), 2)  # importado, tem __file__

    def test_fora_de_um_pod_ou_noutra_base_recusa(self):
        self.assertEqual(self.correr({"KAMBA_DB_HOST": "postgres"})[0], 2)
        self.assertEqual(self.correr({"KUBERNETES_SERVICE_HOST": "x", "KAMBA_DB_HOST": "outra"})[0], 2)


class TestMedir(unittest.TestCase):
    def setUp(self):
        self.cursor = Cursor(respostas_de_uma_compra())
        self.medido = base.medir(self.cursor, "2026-12-02T13:00:00.000000Z", SAL)

    def test_os_tempos(self):
        self.assertEqual(self.medido["resposta"]["aceite_pela_meta_s"], 3.5)
        self.assertEqual(self.medido["resposta"]["entregue_no_telemovel_s"], 4.25)
        self.assertEqual(self.medido["encomenda"]["paga_desde_o_pagamento_s"], 3.0)
        self.assertEqual(self.medido["encomenda"]["paga_desde_o_facilitador_s"], 5.0)

    def test_os_sinais_de_invalido_passam(self):
        self.assertEqual((self.medido["chamadas_a_modelos"], self.medido["contactos"]), (2, 3))
        self.assertEqual(self.cursor.argumentos["SQL_CONTACTOS"][1], base.DONO)

    def test_as_contagens(self):
        e = self.medido["encomenda"]
        self.assertEqual((e["order_paid"], e["avisos_de_paga"], e["avisos_de_paga_enviados"], e["quantidades"]),
                         (1, 1, 1, {"stg-cabo": 1}))
        self.assertTrue(e["referencia_na_mensagem"])
        self.assertEqual(self.medido["v_transfer_audit"], {"na_janela": 0, "da_loja": 3})

    def test_so_a_referencia_da_cobranca_paga(self):
        self.assertEqual(self.medido["encomenda"]["referencias_pagas"], [base.resumo(REF, SAL)])
        self.assertEqual(self.cursor.argumentos["SQL_REFERENCIA_NA_MENSAGEM"][3:], (REF, REF))

    def test_o_resumo_ignora_os_espacos_e_depende_do_sal(self):
        self.assertEqual(base.resumo("123 456 789", SAL), base.resumo("123456789", SAL))
        self.assertNotEqual(base.resumo("123456789", SAL), base.resumo("123456789", "outro"))

    def test_a_referencia_nao_sai(self):
        texto = json.dumps(self.medido, default=str)
        self.assertNotIn(REF, texto)
        self.assertNotIn("contacto-1", texto)

    def test_sem_os_resumos_a_saida_passa_o_funil(self):
        self.medido["encomenda"].pop("referencias_pagas")
        self.assertEqual(evidencia.achados_em(json.loads(json.dumps(self.medido, default=str))), [])

    def test_sem_encomenda_nao_le_a_cobranca(self):
        cursor = Cursor(respostas_de_uma_compra() | {"SQL_ENCOMENDAS": []})
        medido = base.medir(cursor, "2026-12-02T13:00:00.000000Z", SAL)
        self.assertNotIn("encomenda", medido)
        self.assertNotIn("SQL_COBRANCAS", cursor.feitos)


class TestPredicados(unittest.TestCase):
    """O que cada consulta tem de filtrar. A base vazia (anexo §3) so prova que executam."""

    CASOS = {
        "SQL_ORDER_PAID": ("tipo = 'order.paid'", "agregado_id = %s"),
        "SQL_AVISOS_DE_PAGA": ("r.contact_id = %s", "idempotency_key IN (r.chave, r.chave || %s)",
                               "state IN ('sent', 'delivered', 'read')"),
        "SQL_REFERENCIA_NA_MENSAGEM": ("contact_id = %s", "regexp_replace(coalesce(texto, ''), '\\s', '', 'g')",
                                       "regexp_replace(coalesce(template_parametros::text"),
        "SQL_CONTACTOS": ("canal = 'whatsapp'", "contact_id <> %s"),
        "SQL_PRIMEIRA_RESPOSTA": ("canal = 'whatsapp'", "delivered_at", "r.chave || %s"),
        "SQL_PRIMEIRA_ENTRADA": ("kind = 'message'",),
    }

    def test_cada_consulta_filtra_o_que_deve(self):
        for nome, pedacos in self.CASOS.items():
            for pedaco in pedacos:
                with self.subTest(nome, pedaco=pedaco):
                    self.assertIn(pedaco, getattr(base, nome))

    def test_os_estados_aceites_sao_os_da_constante(self):
        self.assertIn(", ".join(f"'{e}'" for e in base.ACEITES), base.SQL_AVISOS_DE_PAGA)


class TestCruzamentos(unittest.TestCase):
    """Os valores que vivem noutro sitio, conferidos contra la, e nao copiados as cegas."""

    def test_o_tenant_e_o_dono_sao_os_da_loja(self):
        texto = (RAIZ / "db" / "loja_staging.py").read_text(encoding="utf-8")
        self.assertIn(f'TENANT = "{base.TENANT}"', texto)
        self.assertIn(f'DONO = "{base.DONO}"', texto)

    def test_o_aviso_de_paga_e_o_do_agr(self):
        texto = (RAIZ / "services" / "agr" / "src" / "kamba_agr" / "eventos" / "handlers.py").read_text(encoding="utf-8")
        self.assertIn(f'"{base.TEXTO_DE_PAGA}"', texto)

    def test_o_reenvio_e_o_do_outbound(self):
        texto = (RAIZ / "packages" / "core-ts" / "src" / "resposta" / "efeito.ts").read_text(encoding="utf-8")
        self.assertIn(f'SUFIXO_DO_REENVIO = "{base.REENVIO}";', texto)

    def test_as_tabelas_existem_nas_revisoes(self):
        revisoes = "\n".join(p.read_text(encoding="utf-8") for p in (RAIZ / "db" / "migrations" / "versions").glob("*.py"))
        consultas = " ".join(getattr(base, n) for n in dir(base) if n.startswith("SQL_"))
        for tabela in sorted(set(re.findall(r"(?:platform|dat)\.[a-z_]+", consultas))):
            nome = tabela.split(".")[1]
            with self.subTest(tabela):
                self.assertRegex(revisoes, rf"(TABLE|VIEW|FUNCTION|create_table\(\s*\"|= \")[^\n]*{nome}")


if __name__ == "__main__":
    unittest.main()
