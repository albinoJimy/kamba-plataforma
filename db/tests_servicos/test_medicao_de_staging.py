"""O guiao da medicao dos lembretes (`tools/k3s_staging/lembretes.py`) contra a base, com o COM e o *job* de producao.

O ensaio do guiao com um no falso (`tools/k3s_staging/tests/test_lembretes.py`) nao fala com a base, e deixou passar
que a loja de ensaio nao tem o limite `marcacoes_mes`: a primeira medicao em `staging` parou ai (2026-12-24, KAM-438).
Aqui a loja tem so o modulo `vendedor`, como a de la. O que se finge e o cluster e o envio, que e do consumidor.
"""

from __future__ import annotations

import base64
import json
import sys
import time
import types
from pathlib import Path

from tests import factories
from tests_servicos.test_lembretes import ComLembretes

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from k3s_staging import jornada, lembretes as medicao  # noqa: E402

LIMITES = {"msgs_ai_mes": 1000}


class Falhou(Exception):
    pass


class TestMedicaoDeStaging(ComLembretes):
    def setUp(self) -> None:
        super().setUp()
        self.semente.execute("DELETE FROM platform.entitlements WHERE tenant_id = %s", (self.tenant,))
        factories.entitlement(self.semente, self.tenant, modulo="vendedor", limites=LIMITES)
        self.passos: dict[str, bool] = {}
        self.pod = "pod/com-1"
        self.addCleanup(lambda: self.semente.execute("DELETE FROM platform.agent_messages WHERE tenant_id = %s", (self.tenant,)))
        self.entrega = "delivered"

    def _sql(self, texto: str) -> list[list[str]]:
        if "q:enviado" in texto:  # o consumidor `outbound` nao corre aqui
            return [[chave, self.entrega, ""] for chave, *_ in self.respostas()]
        for instrucao in filter(str.strip, texto.split(";")):  # o `psql` leva varias de uma vez, e o *driver* uma
            self.semente.execute(instrucao.replace("%", "%%"))
        if self.semente.description is None:
            return []
        return [["" if v is None else str(v) for v in linha] for linha in self.semente.fetchall()]

    def _kubectl(self, *args, **_):
        saida = ""
        if "exec" in args:
            processo = self.correr("tests/marcacoes_runner.ts", {"KAMBA_ENSAIO": args[-1]})
            saida = json.dumps(self.acabar(processo)[-1])
        elif "delete" in args:
            self.pod = "pod/com-2"
        return types.SimpleNamespace(stdout=saida, returncode=0)

    def _esperar(self, condicao, *_):
        if not condicao():
            self.volta()
        return condicao()

    def medir(self, telefone: bool | str = False) -> None:
        cliente = types.SimpleNamespace(contacto=self.contacto, consentir=lambda _t: None)
        espaco = {
            "json": json, "base64": base64, "time": time, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": self.tenant,
            "TRACO": "ensaio", "TELEFONE": telefone, "Falhou": Falhou, "Cliente": lambda: cliente, "kubectl": self._kubectl, "sql": self._sql,
            "um": lambda t: next((linha[0] for linha in self._sql(t)), ""), "pods_de": lambda _d: [self.pod],
            "esperar": self._esperar, "PRAZO": 60, "FINAIS": ("recusado",), "de": lambda _l: "recusado",
            "emitir": lambda passo, ok, **_: self.passos.__setitem__(passo, ok),
        }
        exec(jornada.A_REPOR + medicao.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        espaco["medir_os_lembretes"]()

    def assertReposta(self) -> None:
        self.semente.execute("SELECT modulo, limites FROM platform.entitlements WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [("vendedor", LIMITES)])
        for tabela in ("platform.reminders", "platform.usage_ledger", "platform.tenant_usage",
                       "servicos.bookings", "servicos.resources", "servicos.services"):
            # A loja deste ensaio traz um servico e um recurso dela, que ficam.
            dela = {"servicos.resources": 1, "servicos.services": 1}.get(tabela, 0)
            self.semente.execute(f"SELECT count(*) FROM {tabela} WHERE tenant_id = %s", (self.tenant,))
            self.assertEqual(self.semente.fetchone()[0], dela, tabela)

    def test_mede_inteira_numa_loja_que_so_tem_o_vendedor_e_repoe(self) -> None:
        self.medir()
        self.assertEqual(len(self.passos), 7, self.passos)
        self.assertTrue(all(self.passos.values()), self.passos)
        self.assertReposta()

    def _escreveu(self, contacto: str) -> None:
        self.semente.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) "
            "SELECT %s, %s, %s, 'bot', now(), now() + interval '24 hours' WHERE NOT EXISTS "
            "(SELECT 1 FROM platform.conversations WHERE contact_id = %s)", (self.tenant, contacto, self.canal, contacto))
        self.semente.execute(
            "INSERT INTO platform.agent_messages (tenant_id, contact_id, conversation_id, canal, texto) "
            "SELECT tenant_id, contact_id, id, 'whatsapp', 'ola' FROM platform.conversations WHERE contact_id = %s", (contacto,))

    def test_no_telefone_exige_a_entrega_e_so_apaga_o_que_escreveu(self) -> None:
        """Quem escreveu a loja traz um lembrete dele, de outra coisa: tem de ficar."""
        self._escreveu(self.contacto)
        self.semente.execute(
            "INSERT INTO platform.reminders (tenant_id, contact_id, tipo, referencia_id, enviar_at, proxima_at, validade_ate) "
            "VALUES (%s, %s, 'carrinho', gen_random_uuid(), now() + interval '2 hours', now() + interval '2 hours', "
            " now() + interval '9 hours')", (self.tenant, self.contacto))
        self.entrega = "sent"
        with self.assertRaises(Falhou):
            self.medir(telefone=True)
        self.assertIs(self.passos["entregue no telefone, uma vez"], False)
        self.semente.execute("SELECT tipo, estado FROM platform.reminders WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [("carrinho", "pendente")])

    def test_no_telefone_com_duas_pessoas_recusa(self) -> None:
        self._escreveu(self.contacto)
        self._escreveu(factories.contacto(self.semente, self.tenant))
        with self.assertRaises(Falhou):
            self.medir(telefone=True)
        self.assertReposta()

    def test_no_telefone_com_o_contacto_dito_as_outras_pessoas_nao_contam(self) -> None:
        self._escreveu(self.contacto)
        self._escreveu(factories.contacto(self.semente, self.tenant))
        self.medir(telefone=self.contacto)
        self.assertTrue(self.passos["entregue no telefone, uma vez"])
        self.assertReposta()

    def test_o_contacto_dito_tem_de_ter_escrito_e_nao_pode_ser_o_dono(self) -> None:
        self._escreveu(factories.contacto(self.semente, self.tenant))
        with self.assertRaises(Falhou):
            self.medir(telefone=self.contacto)
        self._escreveu(self.contacto)
        self.semente.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (self.contacto,))
        with self.assertRaises(Falhou):
            self.medir(telefone=self.contacto)
        self.assertReposta()

    def test_se_falhar_a_meio_repoe_na_mesma(self) -> None:
        self.definir("lembretes.marcacao", False)
        with self.assertRaises(Falhou):
            self.medir()
        self.assertReposta()

    def test_um_limite_que_a_loja_ja_tem_nao_se_toca(self) -> None:
        self.semente.execute("UPDATE platform.entitlements SET limites = limites || '{\"marcacoes_mes\": 9}' WHERE tenant_id = %s",
                             (self.tenant,))
        with self.assertRaises(Falhou):
            self.medir()
        self.semente.execute("SELECT limites->>'marcacoes_mes' FROM platform.entitlements WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.semente.fetchone()[0], "9")
