"""O apagamento a pedido em `staging` (KAM-576): o guiao sobre o do G2, e que para antes de pedir se houver outro pedido.

O SQL do apagamento corre contra o PostgreSQL no `db/tests_lote/test_apagamentos.py`.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import apagar_a_pedido, aplicar, conversa, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


def jornada_repeticao() -> str:
    """O padrao que o guiao do G2 traz, lido dele."""
    return re.search(r'^REPETICAO = "(.+)"$', jornada.guiao("staging", ["k"], CONFIGURACAO), re.M)[1]


class Falhou(Exception):
    pass


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = apagar_a_pedido.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_apagamento()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                apagar_a_pedido.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            apagar_a_pedido.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    @unittest.skipUnless(shutil.which("node"), "sem node")
    def test_o_programa_do_pod_e_node_valido(self) -> None:
        feito = subprocess.run(["node", "--check", "--input-type=module", "-"], input=apagar_a_pedido.NODE, text=True,
                               encoding="utf-8", capture_output=True)
        self.assertEqual(feito.returncode, 0, feito.stderr)


class TestMedicao(unittest.TestCase):
    def test_para_antes_de_criar_clientes(self) -> None:
        """Com o interruptor desligado, ou com o pedido de outra pessoa por fechar."""
        for flag, outros in (("desligada", "0"), ("ligada", "1")):
            with self.subTest(flag=flag, outros=outros):
                cliente = mock.Mock(side_effect=AssertionError("criou um cliente"))

                def exigir(_rotulo, ok, motivo, **_visto):
                    if not ok:
                        raise Falhou(motivo)

                espaco = {"secrets": mock.Mock(token_bytes=bytes), "Falhou": Falhou, "Cliente": cliente, "exigir": exigir,
                          "flag_do_pod": lambda *_: flag, "um": lambda _t: outros}
                exec(apagar_a_pedido.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
                with self.assertRaises(Falhou):
                    espaco["medir_o_apagamento"]()

    def test_so_o_controlo_deixa_de_fora_os_avisos_repetidos(self) -> None:
        """De quem se apaga contam-se todas as linhas; do outro, as que o HND nao repete sozinho."""
        pedidos = []
        espaco = {"secrets": mock.Mock(token_bytes=bytes), "TENANT": "t", "REPETICAO": jornada_repeticao(),
                  "sql": lambda texto: pedidos.append(texto) or []}
        exec(apagar_a_pedido.MEDICAO, espaco)  # noqa: S102
        for sem in (False, True):
            espaco["linhas_de"](mock.Mock(contacto="c"), sem_repeticoes=sem)
        self.assertEqual([p.count("!~") for p in pedidos], [0, 1])
        self.assertIn("FROM platform.outbound_messages WHERE contact_id = 'c' AND idempotency_key !~ ':r[0-9]+(:pausa)?$'", pedidos[1])

    def test_recua_tudo_o_que_faz_a_volta_esperar(self) -> None:
        """Cada data que o `SQL_SITUACAO` compara com o sossego: uma que falte, e a medicao desiste antes da volta."""
        lote = (Path(__file__).resolve().parents[3] / "services/onboarding-web/src/lote/apagamentos.ts").read_text(encoding="utf-8")
        situacao = lote.split("export const SQL_SITUACAO = `")[1].split("AS em_conversa")[0].split("AS da_loja")[1]
        datas = set(re.findall(r"\b[cr]\.(\w+_at)\b", situacao))
        self.assertEqual(datas, {"last_inbound_at", "last_human_activity_at", "criado_at"})
        recuar = apagar_a_pedido.MEDICAO.split("/*q:recuar*/")[1].split("COMMIT;")[0]
        for data in datas | {"recebido_at"}:
            self.assertIn("%s = %s - interval" % (data, data), recuar)

    def test_a_prova_do_pedido_sai_antes_dele(self) -> None:
        """A `erasure_ledger` aponta para a `dsar_requests`: ao contrario, a limpeza de qualquer medicao falhava."""
        self.assertLess(jornada.LIMPEZA.index("erasure_ledger"), jornada.LIMPEZA.index("dsar_requests"))


if __name__ == "__main__":
    unittest.main()
