"""Compras durante uma instalacao (KAM-459): o guiao sobre o do G2, e o veredicto com um no e um relogio falsos."""

from __future__ import annotations

import json
import re
import subprocess
import time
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

    def __init__(self, *, parado=92, na_queda=FALHA, gwy_em_baixo=False, muda=False, acaba=True, proxy="sobreposto", perigo=0) -> None:
        self.agora, self.parado, self.na_queda = 0.0, parado, na_queda
        self.gwy_em_baixo, self.muda, self.acaba = gwy_em_baixo, muda, acaba
        self.respostas: list[tuple[str, float, str]] = []
        self.toques: list[str] = []
        #: O litellm: `sobreposto` (novo dos 100 aos 250 s, antigo ate aos 270), `parado` (sem nenhum nesse tempo) ou `quieto`.
        self.proxy = proxy
        self.chamadas: list[tuple[float, str]] = []
        self.sem_gasto = False
        #: A hora em que o cliente do modelo passa a uma pessoa: o assistente cala-se com ele.
        self.perigo, self.calado = perigo, ""
        self.passagens = 0
        self.emitidos: dict[str, dict] = {}

    def em_baixo(self) -> bool:
        return 100 <= self.agora < 100 + self.parado

    def pods(self) -> list[dict]:
        def pod(nome, criado, pronto, sai=None):
            meta = {"name": nome, "creationTimestamp": f"{criado:09.1f}", **({"deletionTimestamp": "2026-12-31T13:10:37Z", "deletionGracePeriodSeconds": 60} if sai else {})}
            estado = [{"type": "Ready", "status": "True" if pronto else "False", "lastTransitionTime": "h"}]
            return {"metadata": meta, "status": {"phase": "Running", "conditions": estado}}

        vivos = []
        if self.proxy == "quieto" or self.agora < (100 if self.proxy == "parado" else 270):
            vivos.append(pod("velho", 0, True, 250 if self.agora > 250 else None))
        if self.proxy != "quieto" and self.agora >= 100:
            vivos.append(pod("novo", 100, self.agora > 250))
        return vivos

    def kubectl(self, *args, **_):
        if "psql" in args:
            return mock.Mock(returncode=0, stdout="" if self.sem_gasto else str(len(self.chamadas) * 0.00005))
        if args[3] == "pods":
            return mock.Mock(returncode=0, stdout=json.dumps({"items": self.pods()}))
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

            def escrever(self, texto):
                self.marca()
                if texto != "quero comprar carregador":
                    if no.perigo and no.agora >= no.perigo and not no.calado:
                        no.calado, no.passou_as = self.contacto, no.agora
                    if self.contacto == no.calado:
                        return
                    em_baixo = no.proxy == "parado" and 100 <= no.agora < 250
                    no.chamadas.append((no.agora, "erro_fornecedor" if em_baixo else "ok"))
                    no.respostas.append((self.contacto, no.agora + 0.5, "Nao tem nenhum pedido por concluir."))
                    return
                if no.gwy_em_baixo and no.em_baixo():
                    raise Falhou("gwy")
                texto = no.na_queda if no.em_baixo() else CARRINHO
                if no.muda and no.agora > 60:
                    return
                no.passagens += texto == PASSAGEM
                no.respostas.append((self.contacto, no.agora + 0.5, texto))

            def modo(self):
                return "humano" if self.contacto == no.calado else "bot"

            def tocar(self, botao):
                self.marca()
                no.toques.append(botao)
                no.respostas.append((self.contacto, no.agora + 0.5, "Cancelado."))

        def um(texto):
            if "q:relogio" in texto:
                return "%09.1f" % no.agora
            if "q:custo" in texto:
                return str(len(no.chamadas) * 0.00005)
            if "q:frases" in texto:
                desde = float(re.search(r"hora >= '([0-9.]+)'", texto)[1])
                contacto = re.search(r"contact_id IN \((.*?)\)", texto)[1]
                pedidas = sum(float(h) >= desde for h in re.findall(r"\('([0-9.]+)'::", texto))
                return str(pedidas - sum(f"'{c}'" in contacto and q >= desde for c, q, _t in no.respostas))
            if no.calado and f"'{no.calado}'" in texto:
                desde = re.search(r">= '([0-9.]+)'", texto)
                return str(int(desde is None or no.passou_as >= float(desde[1])))
            return str(no.passagens)

        def sql(texto):
            if "q:proxy" in texto:
                desde, ate = (float(x) for x in re.findall(r"ts [<>]= '([0-9.]+)'", texto))
                nomes = [r for q, r in no.chamadas if desde <= q <= ate]
                return [[n, str(nomes.count(n))] for n in sorted(set(nomes))]
            contacto = texto.split("contact_id = '")[1].split("'")[0]
            desde = float(texto.split("criado_at > '")[1].split("'")[0])
            ate = float(texto.split("criado_at <= '")[1].split("'")[0]) if "<=" in texto else 1e9
            achadas = [t for c, q, t in no.respostas if c == contacto and desde < q <= ate]
            return [[achadas[0].encode().hex()]] if achadas else []

        def dormir(segundos):
            no.agora += segundos

        relogio = mock.Mock(
            monotonic=lambda: no.agora, sleep=dormir, strptime=time.strptime,
            strftime=lambda forma, quando: time.strftime(forma, quando) if quando else "h", gmtime=lambda s=None: time.gmtime(s) if s else 0,
        )
        espaco = {"ESPACO": "e", "Falhou": Falhou, "Cliente": Cliente, "kubectl": self.kubectl, "sql": sql,
                  "subprocess": subprocess, "time": relogio, "um": um, "json": json, "TENANT": "t", "ESPEC": {"admin": "a"},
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

    def test_o_proxy_que_se_sobrepoe_passa_com_as_chamadas_da_troca(self) -> None:
        no = No(parado=0)
        self.assertTrue(no.correr(), no.emitidos)
        final = no.emitidos["o proxy do modelo"]
        self.assertIs(final["provado"], True, final)
        self.assertGreater(final["chamadas_na_troca"]["ok"], 3)
        self.assertLess(final["chamadas_na_troca"]["ok"], len(no.chamadas))
        self.assertEqual(final["gasto"]["proxy_usd"], final["gasto"]["registo_usd"])
        self.assertGreater(final["gasto"]["proxy_usd"], 0)

    def test_um_cliente_que_passou_a_uma_pessoa_antes_da_troca_da_lugar_a_outro(self) -> None:
        no = No(parado=0, perigo=50)
        self.assertTrue(no.correr(), no.emitidos)
        self.assertIs(no.emitidos["o proxy do modelo"]["provado"], True, no.emitidos)
        self.assertIn("o cliente do modelo passou a uma pessoa", no.emitidos)

    def test_a_meio_da_troca_nao_culpa_o_proxy(self) -> None:
        no = No(parado=0, perigo=150)
        self.assertTrue(no.correr(), no.emitidos)
        self.assertIsNone(no.emitidos["o proxy do modelo"]["provado"], no.emitidos)

    def test_a_ordem_de_parar_e_antes_do_fim_do_prazo(self) -> None:
        no = No(parado=0)
        no.correr()
        self.assertEqual(no.emitidos["o proxy do modelo"]["pods"]["velho"]["a_parar"], "2026-12-31T13:09:37Z")

    def test_um_gasto_que_nao_se_le_nao_rebenta_a_medicao(self) -> None:
        no = No(parado=0)
        no.sem_gasto = True
        self.assertTrue(no.correr(), no.emitidos)
        self.assertIsNone(no.emitidos["o proxy do modelo"]["gasto"])

    def test_o_proxy_que_para_reprova_a_medicao(self) -> None:
        no = No(parado=0, proxy="parado")
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["o proxy do modelo"]["ok"])
        self.assertTrue(no.emitidos["a instalacao"]["ok"])

    def test_sem_troca_do_proxy_nao_se_diz_provado(self) -> None:
        no = No(parado=0, proxy="quieto")
        self.assertTrue(no.correr(), no.emitidos)
        self.assertIsNone(no.emitidos["o proxy do modelo"]["provado"])

    def test_o_veredicto_do_proxy(self) -> None:
        espaco: dict = {}
        exec(instalacao.FUNCOES, espaco)  # noqa: S102
        for argumentos, esperado in (
            ((True, True, {"ok": 3}, 0, True), True), ((True, True, {"ok": 2}, 0, True), None),
            ((True, False, {"ok": 9}, 0, True), None), ((True, True, {"ok": 9, "timeout": 1}, 0, True), False),
            ((True, True, {"ok": 9}, 2, True), None), ((True, True, {"ok": 9}, 1, False), False),
            ((True, True, {"ok": 9}, 5, False, 1), None), ((True, True, {"timeout": 1}, 5, False, 1), False),
            ((True, True, {"ok": 9, "budget_exhausted": 1}, 0, True), None), ((False, True, {}, 0, True), None),
        ):
            with self.subTest(argumentos=argumentos):
                self.assertIs(espaco["veredicto_do_proxy"](*argumentos)[0], esperado)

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
