"""Compras durante uma instalacao (KAM-459): o guiao sobre o do G2, e o veredicto com um no e um relogio falsos."""

from __future__ import annotations

import subprocess
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, instalacao, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
CARRINHO = "Carregador\nTotal: 6 000 Kz"
FALHA = "O sistema da loja não respondeu agora, e não consegui tratar do seu pedido."
PASSAGEM = "Vou passar a conversa a um colega da loja."


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = instalacao.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_instalacao()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                instalacao.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            instalacao.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """Uma instalacao falsa: o `com` para aos 100 s durante `parado` segundos, e troca de imagem com o `agr` aos 260."""

    def __init__(self, *, parado=92, na_queda=FALHA, gwy_em_baixo=False, muda=False, acaba=True) -> None:
        self.agora, self.parado, self.na_queda = 0.0, parado, na_queda
        self.gwy_em_baixo, self.muda, self.acaba = gwy_em_baixo, muda, acaba
        self.respostas: list[tuple[str, float, str]] = []
        self.toques: list[str] = []
        self.passagens = 0
        self.emitidos: dict[str, dict] = {}

    def em_baixo(self) -> bool:
        return 100 <= self.agora < 100 + self.parado

    def kubectl(self, *args, **_):
        nome, caminho = args[4], args[-1]
        if caminho == "jsonpath={.status.readyReplicas}":
            return mock.Mock(returncode=0, stdout="" if nome == "com" and self.em_baixo() else "1")
        imagem = "nova" if self.acaba and self.agora > 200 else "velha"
        # Entre os 200 e os 260 s o Pod antigo ainda la esta: a troca nao acabou.
        contas = "|2|2|1|1|1|1" if self.agora > 260 else "|2|2|1|2|1|1"
        if 200 < self.agora < 220:
            contas = "|2|1|1|1|1|1"  # o `apply` ja escreveu, e o controlador ainda nao viu
        return mock.Mock(returncode=0, stdout=imagem + (contas if "|" in caminho else ""))

    def correr(self) -> bool:
        no = self

        class Cliente:
            feitos = 0

            def __init__(self):
                Cliente.feitos += 1
                self.contacto, self.escritas = "c%d" % Cliente.feitos, []

            def consentir(self, _texto):
                pass

            def marca(self):
                no.agora += 1
                self.escritas.append("%09.1f" % no.agora)

            def escrever(self, _texto):
                self.marca()
                if no.gwy_em_baixo and no.em_baixo():
                    raise Falhou("gwy")
                texto = no.na_queda if no.em_baixo() else CARRINHO
                if no.muda and no.agora > 60:
                    return
                no.passagens += texto == PASSAGEM
                no.respostas.append((self.contacto, no.agora + 0.5, texto))

            def tocar(self, botao):
                self.marca()
                no.toques.append(botao)
                no.respostas.append((self.contacto, no.agora + 0.5, "Cancelado."))

        def sql(texto):
            contacto = texto.split("contact_id = '")[1].split("'")[0]
            desde = float(texto.split("criado_at > '")[1].split("'")[0])
            ate = float(texto.split("criado_at <= '")[1].split("'")[0]) if "<=" in texto else 1e9
            achadas = [t for c, q, t in no.respostas if c == contacto and desde < q <= ate]
            return [[achadas[0].encode().hex()]] if achadas else []

        def dormir(segundos):
            no.agora += segundos

        relogio = mock.Mock(monotonic=lambda: no.agora, sleep=dormir, strftime=lambda *_: "h", gmtime=lambda: 0)
        espaco = {"ESPACO": "e", "Falhou": Falhou, "Cliente": Cliente, "kubectl": self.kubectl, "sql": sql,
                  "subprocess": subprocess, "time": relogio, "um": lambda _t: str(self.passagens),
                  "esperar": lambda f, _s=0: f(),
                  "emitir": lambda passo, ok, **ids: self.emitidos.__setitem__(passo, dict(ids, ok=ok))}
        exec(instalacao.FUNCOES + instalacao.MEDICAO.replace("ESPEC_DURACAO", "3000"), espaco)  # noqa: S102
        try:
            espaco["medir_a_instalacao"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_a_queda_que_se_diz_reprova_porque_o_com_parou_e_conta_se(self) -> None:
        no = No()
        self.assertFalse(no.correr(), no.emitidos)
        final = no.emitidos["a instalacao"]
        self.assertIn("mas o com parou", final["porque"])
        self.assertGreater(final["desfechos"]["falha_de_momento"], 3)
        self.assertGreater(final["desfechos"]["carrinho"], 3)
        self.assertAlmostEqual(final["parados_s"]["com"][0], 92, delta=20)
        self.assertEqual(final["parados_s"]["chatwoot"], [])
        self.assertTrue(final["instalacao_completa"])
        self.assertGreater(no.agora, 260 + 120)
        self.assertEqual(set(no.toques), {"cancelar"})
        self.assertLess(no.agora, 600)

    def test_o_defeito_de_antes_reprova(self) -> None:
        no = No(na_queda=PASSAGEM)
        self.assertFalse(no.correr())
        self.assertIn("entregue a uma pessoa", no.emitidos["a instalacao"]["porque"])

    def test_um_pedido_sem_resposta_reprova(self) -> None:
        no = No(muda=True)
        self.assertFalse(no.correr())
        self.assertIn("sem resposta", no.emitidos["a instalacao"]["porque"])

    def test_uma_instalacao_que_nao_para_nada_passa(self) -> None:
        no = No(parado=0)
        self.assertTrue(no.correr(), no.emitidos)
        final = no.emitidos["a instalacao"]
        self.assertEqual(final["parados_s"], {"com": [], "idx": [], "chatwoot": [], "litellm": []})
        self.assertEqual(set(final["desfechos"]), {"carrinho"})

    def test_uma_instalacao_que_nao_acaba_e_inconclusiva(self) -> None:
        no = No(acaba=False)
        self.assertFalse(no.correr())
        self.assertIn("inconclusivo", no.emitidos["a instalacao"]["porque"])
        self.assertGreaterEqual(no.agora, 3000)

    def test_o_que_o_gwy_nao_aceitou_conta_se_a_parte(self) -> None:
        no = No(gwy_em_baixo=True)
        self.assertFalse(no.correr(), no.emitidos)
        self.assertIn("mas o com parou", no.emitidos["a instalacao"]["porque"])
        self.assertGreater(no.emitidos["a instalacao"]["nao_aceites_pelo_gwy"], 3)
        self.assertNotIn("sem_resposta", no.emitidos["a instalacao"]["desfechos"])

    def test_uma_loja_que_nao_vende_e_inconclusiva(self) -> None:
        espaco: dict = {}
        exec(instalacao.FUNCOES, espaco)  # noqa: S102
        for desfechos in ([], ["outra"] * 9, ["falha_de_momento"] * 9, ["carrinho", "outra", "carrinho"], ["carrinho", "falha_de_momento"]):
            with self.subTest(desfechos=desfechos):
                passou, porque = espaco["veredicto"](desfechos, 0, True, False)
                self.assertFalse(passou)
                self.assertIn("inconclusivo", porque)

    def test_uma_paragem_que_nao_acaba_fica_registada(self) -> None:
        no = No(parado=9999, acaba=False)
        self.assertFalse(no.correr())
        self.assertGreater(no.emitidos["a instalacao"]["parados_s"]["com"][0], 2000)


if __name__ == "__main__":
    unittest.main()
