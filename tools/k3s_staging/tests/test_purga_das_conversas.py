"""A purga das conversas em `staging` (KAM-564): o guiao sobre o do G2, e **quando para antes de apagar**, com um no falso.

O SQL dela e a tarefa correm contra o PostgreSQL no `db/tests/test_retencao_bd.py`.
"""

from __future__ import annotations

import json
import re
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, purga_das_conversas

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = purga_das_conversas.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        compile(purga_das_conversas.SO_CONTAR, "contagem", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_purga(com_a_base=True)\n", texto)
        self.assertIn("    medir_a_purga(com_a_base=False)\n", purga_das_conversas.guiao("staging", ["k"], CONFIGURACAO, True))

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                purga_das_conversas.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            purga_das_conversas.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


MOLDE = {"spec": {"activeDeadlineSeconds": 3600, "template": {"spec": {"containers": [{"args": ["python", "-m", "a.tarefa"]}]}}}}


REGISTO = """Traceback (most recent call last):
  File "/app/db/particoes.py", line 68, in <module>
    import ligacao  # noqa: E402
ModuleNotFoundError: segredo
{"outcome": "retencao_falhou", "error_code": "X", "mensagem": "segredo"}
"""


class No:
    """A tarefa apaga o que a contagem disse, e o Chatwoot apaga a conversa vencida."""

    def __init__(self, *, a_mais=0, retida=False, activa=False, tarefa="succeeded", apaga_tudo=False, outras=0, lote='["atendimento_purga_em_dia"]'):
        self.a_mais, self.retida, self.activa, self.tarefa = a_mais, retida, activa, tarefa
        self.apaga_tudo, self.outras, self.lote = apaga_tudo, outras, lote
        self.jobs: list[list[str]] = []
        self.apagados: list[str] = []
        self.lidos: list[tuple] = []
        self.visto: list[str] = []
        self.voltou_o_chatwoot = False
        self.emitidos: dict[str, bool] = {}

    @property
    def apagou(self) -> bool:
        return any(args[1] == "-m" for args in self.jobs)

    def kubectl(self, *args, entrada=None, **_):
        pedido, saida = args[2:], ""
        if pedido[:2] == ("get", "cronjob"):
            saida = json.dumps({"spec": {"jobTemplate": MOLDE}, "status": {"active": [{}] if self.activa else []}})
        elif pedido[0] == "create":
            job = json.loads(entrada)
            self.jobs.append(job["spec"]["template"]["spec"]["containers"][0]["args"])
        elif pedido[:2] == ("get", "job"):
            saida = json.dumps({"status": {self.tarefa: 1}})
        elif pedido[0] == "logs":
            self.lidos.append((pedido[1].split("/")[1], list(self.apagados)))
            saida = REGISTO
        elif pedido[0] == "delete":
            self.apagados.append(pedido[2])
        elif pedido[0] == "exec":
            ids = json.loads(entrada)["passagens"]
            saida = json.dumps({"ha": {i: int(not (self.voltou_o_chatwoot and dias > 91)) for i, dias in ids.items()}, "outras": self.outras})
        return SimpleNamespace(returncode=0, stdout=saida)

    def no_pod(self, *_):
        self.voltou_o_chatwoot = True
        return SimpleNamespace(returncode=0, stdout="\n" + self.lote + "\n")

    def emitir(self, passo, ok, **visto) -> None:
        self.emitidos[passo] = ok
        self.visto = visto.get("visto", self.visto) if passo == "o registo do Pod que falhou" else self.visto

    def linhas_de(self, cliente) -> dict:
        ficou = not self.apagou or (cliente.idade == "por_vencer" and not self.apaga_tudo)
        return {"agent_messages": 2 if ficou else 0}

    def no_purge_log(self, *_):
        return {"agent_messages": 2 + self.a_mais}, [["agent_messages", "retida", "hold_tenant"]] if self.retida else []

    def correr(self, com_a_base=True) -> bool:
        clientes = iter(("vencido", "por_vencer"))

        class Cliente:
            def __init__(self):
                self.idade = self.contacto = next(clientes)
                self.escritas, self.wamids = ["2026-12-29"], ["w"]

            def consentir(self, _texto):
                pass

        espaco = {"TENANT": "t", "TRACO": "x", "ESPACO": "e", "ESPEC": {"lancador": []}, "Falhou": Falhou, "Cliente": Cliente, "json": json,
                  "sql": lambda t: [["ok", "1"]] if "purge_do_chatwoot" in t else [], "um": lambda _t: "2026-12-29",
                  "time": mock.Mock(monotonic=time.monotonic, sleep=lambda _s: None), "esperar": lambda condicao, *_: condicao(),
                  "pedir_humano": lambda c: "p-" + c.idade, "esperar_pelos_avisos": lambda *_: None, "kubectl": self.kubectl,
                  "no_pod": self.no_pod, "SO_CONTAR": "conta", "NODE_DA_PURGA": "", "RUBY_DA_PURGA": "",
                  "emitir": self.emitir, "re": re}
        exec(jornada.A_REPOR + purga_das_conversas.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        espaco.update(envelhecer=lambda *_: None, linhas_de=self.linhas_de, no_purge_log=self.no_purge_log, com_as_de_outra_vez=dict)
        try:
            espaco["medir_a_purga"](com_a_base)
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_conta_apaga_e_leva_os_jobs_que_criou(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual(no.jobs, [["python", "-c", "conta"], ["python", "-m", "a.tarefa"]])
        self.assertEqual((len(no.apagados), len(set(no.apagados)), no.voltou_o_chatwoot), (2, 2, True))

    def test_para_antes_de_apagar(self) -> None:
        for porque, no in (("linhas que nao sao do ficticio", No(a_mais=1)), ("uma retencao legal", No(retida=True)),
                           ("a tarefa a correr", No(activa=True)), ("a contagem falhou", No(tarefa="failed"))):
            with self.subTest(porque):
                self.assertFalse(no.correr())
                self.assertFalse(no.apagou)
                self.assertFalse(no.voltou_o_chatwoot)
        no = No(outras=1)
        self.assertFalse(no.correr())
        self.assertFalse(no.voltou_o_chatwoot, "havia outra conversa vencida no Chatwoot")

    def test_so_o_chatwoot_nao_lanca_a_tarefa_da_base(self) -> None:
        no = No()
        self.assertTrue(no.correr(com_a_base=False), no.emitidos)
        self.assertEqual((no.jobs, no.voltou_o_chatwoot), ([], True))
        no = No(outras=1)
        self.assertFalse(no.correr(com_a_base=False))
        self.assertFalse(no.voltou_o_chatwoot, "havia outra conversa vencida no Chatwoot")

    def test_diz_porque_falhou_o_pod_antes_de_o_apagar_e_sem_a_mensagem(self) -> None:
        no = No(tarefa="failed")
        self.assertFalse(no.correr())
        self.assertEqual(no.visto, ["/app/db/particoes.py:68", "ModuleNotFoundError", "retencao_falhou X"])
        self.assertEqual(no.lidos, [(no.apagados[0], [])])

    def test_o_que_sai_a_mais_ou_nao_corre_reprova(self) -> None:
        for passo, no in (("o que falta meio dia para vencer ficou", No(apaga_tudo=True)),
                          ("a volta do Chatwoot corre", No(lote='["atendimento_purga_desligada"]'))):
            with self.subTest(passo):
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo])


if __name__ == "__main__":
    unittest.main()
