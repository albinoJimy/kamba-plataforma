"""A medicao `conta-confirmada` (KAM-504) contra a base: o mesmo texto que corre em `staging`, com o ciclo instalado do lote."""

from __future__ import annotations

import json
import secrets

from tests_lote import test_numero_da_loja as numero
from k3s_staging import conta_confirmada

VOLTA = numero.VOLTA.replace(
    "processo.guia.ciclo.correr()", "[await processo.cicloDoTrust.correr(), await processo.cicloDaConfianca.correr(), await processo.ciclo.correr()]")
assert VOLTA != numero.VOLTA


class TestContaConfirmada(numero.ComLote):
    def contratos(self) -> None:
        self.sql("INSERT INTO platform.contract_document (tipo, versao, sha256, conteudo, vigente_desde, publicado_em) "
                 "SELECT t, '0.0.1', sha256(convert_to(t, 'UTF8')), t, '2000-01-01T00:00:00Z', '2000-01-01T00:00:00Z' "
                 "FROM unnest(ARRAY['dpa', 'privacidade', 'subprocessadores', 'tos']) t WHERE NOT EXISTS "
                 "(SELECT 1 FROM platform.contract_document d WHERE d.tipo = t AND d.vigente_desde <= now())")

    def medir(self, medicao: str = conta_confirmada.MEDICAO) -> None:
        espaco = {
            "json": json, "Falhou": numero.Falhou, "TRACO": secrets.token_hex(4), "sql": self.sql,
            "um": lambda t: (self.sql(t) or [[""]])[0][0], "emitir": lambda passo, ok, **_: self.passos.append((passo, ok)),
        }
        exec(medicao, espaco)  # noqa: S102 - o guiao e nosso
        espaco["medir_a_conta_confirmada"]()

    def volta(self) -> None:
        r = self.no_node("const raiz = process.cwd() + '/../..';\n" + VOLTA, "")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])

    def test_a_primeira_corrida_muda_a_conta_e_a_segunda_le(self) -> None:
        with self.assertRaisesRegex(numero.Falhou, "sem eles nenhuma loja"):
            self.medir()
        self.contratos()
        self.passos.clear()
        for _ in range(2):
            with self.assertRaisesRegex(numero.Falhou, "daqui a uma hora"):
                self.medir()
        self.volta()
        self.passos.clear()
        self.medir()
        self.assertEqual(len(self.passos), 5)
        self.volta()
        self.medir()
        # Nada mais fica por fazer: nem um aviso ao dono inventado, nem uma loja a vender.
        self.assertEqual(self.sql(
            "SELECT (SELECT count(*) FROM platform.onboarding_aviso WHERE tenant_id = t.id), t.estado, "
            "(SELECT count(*) FROM platform.payment_account_changes WHERE tenant_id = t.id) "
            "FROM platform.tenants t WHERE nome = 'Medicao KAM-504'"), [["0", "onboarding", "2"]])
        # E reprova se a conta mudar por fora das duas funcoes: e o sinal antigo, que pesa.
        self.sql("UPDATE platform.payment_accounts SET banco = 'BFA' WHERE provider = 'manual' AND tenant_id = "
                 "(SELECT id FROM platform.tenants WHERE nome = 'Medicao KAM-504')")
        with self.assertRaisesRegex(numero.Falhou, "outra coisa"):
            self.medir()
