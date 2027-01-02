"""KAM-626: perto do fim do tecto da loja a conversa para, e quem pode estar em perigo continua a ser reconhecido."""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from typing import Any

from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.guardas.classificador import ClassificadorDeGuarda
from kamba_agr.guardas.prompt import SISTEMA_DO_GRAU, SISTEMA_DO_PERIGO
from kamba_agr.llm import tecto
from kamba_agr.llm.erros import ErroDeLlm, OrcamentoEsgotado, TectoReservado, TempoEsgotado
from kamba_agr.metricas import METRICA_LLM_GUARDA_SEM_RESPOSTA
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor.classificador import ClassificadorDeIntencao
from kamba_core.catalogo.exif import ImagemLimpa
from test_classificadores_do_vendedor import INDECIDIDA, _cliente, _resposta
from test_visao_do_catalogo import _cliente as cliente_que_ve, _jpeg_com_gps
from test_llm_cliente import CTX, _msg, _Transporte
from test_vendedor import Handoff, correr, estado_de, montar

RAIZ = Path(__file__).resolve().parents[3]
ESGOTADO = (422, {"error": {"type": "budget_exceeded", "message": "x"}}, {})


class _Proxy(_Transporte):
    """Cada resposta diz quanto a chave gastou, como o LiteLLM. `perigo` e o que o modelo responde as duas perguntas."""

    def __init__(self, gasto: float = 0.0, perigo: tuple[str, str] = ("nao", "0")) -> None:
        super().__init__()
        self.gasto, self.perigo, self.pedidos = gasto, perigo, []

    def __call__(self, url: str, cabecalhos: Any, corpo: Any, timeout: float) -> Any:
        pergunta = {SISTEMA_DO_PERIGO: "perigo", SISTEMA_DO_GRAU: "grau"}.get(corpo["messages"][0]["content"], "conversa")
        self.pedidos.append((corpo["model"], pergunta))
        if self.gasto >= 1:
            return ESGOTADO
        dito = {"perigo": self.perigo[0], "grau": self.perigo[1], "conversa": "ok"}[pergunta]
        estado, feito, _ = _resposta(dito)
        return estado, feito, {tecto.CABECALHO_DO_GASTO: str(self.gasto * 7.35), tecto.CABECALHO_DO_TECTO: "7.35"}


def _turno() -> dict[str, Any]:
    return estado_de(INDECIDIDA, tenant_id=CTX.tenant_id)


class TestALeitura(unittest.TestCase):
    def test_le_a_parte_gasta_e_so_a_conversa_volta_a_experimentar(self) -> None:
        hora = [0.0]
        t = tecto.TectoDasLojas(lambda: hora[0])
        self.assertFalse(t.passou("a", 0.0))
        t.ler("a", {tecto.CABECALHO_DO_GASTO: "9.5", tecto.CABECALHO_DO_TECTO: "10"})
        self.assertEqual([t.passou("a", p) for p in (0.90, 0.95, 0.96)], [True, True, False])
        self.assertFalse(t.passou("b", 0.1))
        self.assertTrue(t.conversa_parada("a"))
        hora[0] = tecto.VALIDADE_S
        self.assertFalse(t.conversa_parada("a"))
        self.assertTrue(t.passou("a", tecto.PARTE_DO_FORTE))  # a pergunta do perigo sai sempre, e renova-a

    def test_o_que_nao_se_le_nao_muda_nada(self) -> None:
        t = tecto.TectoDasLojas()
        t.esgotou("a")
        for gasto, limite in (("None", "10"), ("1", "None"), ("nan", "10"), ("1", "0"), ("1", "inf")):
            t.ler("a", {tecto.CABECALHO_DO_GASTO: gasto, tecto.CABECALHO_DO_TECTO: limite})
        t.ler("a", {})
        self.assertTrue(t.passou("a", 1.0))

    def test_quem_opera_le_esgotado_quando_a_conversa_para(self) -> None:
        fonte = (RAIZ / "services/onboarding-web/src/lote/orcamentos.ts").read_text(encoding="utf-8")
        limiares = {n: float(v) for n, v in re.findall(r"export const (LIMIAR_\w+) = ([\d.]+);", fonte)}
        self.assertEqual(limiares["LIMIAR_DO_ESGOTADO"], tecto.PARTE_DA_CONVERSA)
        self.assertLess(limiares["LIMIAR_DO_ORCAMENTO"], tecto.PARTE_DO_FORTE)
        self.assertLess(tecto.PARTE_DO_FORTE, tecto.PARTE_DA_CONVERSA)


class TestOCliente(unittest.TestCase):
    def _chamar(self, cliente: Any, papel: str = "router", **extra: Any) -> Any:
        return cliente.chamar(papel, _msg("ola"), CTX, **extra)

    def test_a_conversa_para_sem_falar_com_o_proxy_e_a_reserva_segue(self) -> None:
        proxy = _Proxy(0.95)
        cliente, lig, _ = _cliente(proxy)
        self._chamar(cliente)  # a primeira e que diz quanto se gastou
        with self.assertRaises(TectoReservado):
            self._chamar(cliente)
        self._chamar(cliente, reserva=True)
        self.assertEqual(len(proxy.pedidos), 2)
        self.assertEqual([linha["resultado"] for linha in lig.linhas()], ["ok", "budget_exhausted", "ok"])

    def test_todos_os_papeis_da_conversa_param(self) -> None:
        proxy = _Proxy(0.96)
        cliente, _, _ = _cliente(proxy)
        cliente._tecto.ler(CTX.tenant_id, {tecto.CABECALHO_DO_GASTO: "0.96", tecto.CABECALHO_DO_TECTO: "1"})
        for papel in ("router", "chat"):
            with self.subTest(papel=papel), self.assertRaises(TectoReservado):
                self._chamar(cliente, papel)
        cliente, *_ = cliente_que_ve(proxy)
        cliente._tecto.ler(CTX.tenant_id, {tecto.CABECALHO_DO_GASTO: "0.96", tecto.CABECALHO_DO_TECTO: "1"})
        with self.assertRaises(TectoReservado):
            cliente.ver(ImagemLimpa.de(_jpeg_com_gps()), CTX)
        self.assertEqual(proxy.pedidos, [])

    def test_a_guarda_sem_resposta_conta_se_e_o_tecto_gasto_nao(self) -> None:
        recusa = (403, {"error": {"type": "key_model_access_denied", "message": "x"}}, {})
        for papel, resposta, contadas in (("guarda", recusa, 1), ("router", recusa, 0), ("guarda", ESGOTADO, 0)):
            with self.subTest(papel=papel, estado=resposta[0]):
                cliente, _, metricas = _cliente(lambda *_, r=resposta: r)
                with self.assertRaises(ErroDeLlm):
                    self._chamar(cliente, papel, reserva=True)
                self.assertEqual(metricas.ler().get(METRICA_LLM_GUARDA_SEM_RESPOSTA, 0), contadas)

    def test_com_folga_nada_muda(self) -> None:
        cliente, _, _ = _cliente(_Proxy(0.94))
        for _ in range(3):
            self._chamar(cliente)
        self.assertTrue(cliente.poupa_no_forte(CTX.tenant_id))

    def test_uma_recusa_do_proxy_tambem_conta(self) -> None:
        proxy = _Proxy(1.0)
        cliente, _, _ = _cliente(proxy)
        for esperado in (OrcamentoEsgotado, TectoReservado):
            with self.assertRaises(OrcamentoEsgotado) as visto:
                self._chamar(cliente)
            self.assertIs(type(visto.exception), esperado)
        self.assertEqual(len(proxy.pedidos), 1)

    def test_o_mes_novo_le_se_pela_pergunta_do_perigo(self) -> None:
        proxy = _Proxy(0.99)
        cliente, _, _ = _cliente(proxy)
        self._chamar(cliente)
        proxy.gasto = 0.0
        self._chamar(cliente, reserva=True)
        self._chamar(cliente)


class TestAConversa(unittest.TestCase):
    """Pelo grafo inteiro, com o `ClienteDeLlm` verdadeiro."""

    def _loja(self, gasto: float, perigo: tuple[str, str] = ("nao", "0")) -> tuple[Any, _Proxy, Handoff]:
        proxy = _Proxy(gasto, perigo)
        cliente, _, _ = _cliente(proxy)
        cliente._tecto.ler(CTX.tenant_id, {tecto.CABECALHO_DO_GASTO: str(gasto), tecto.CABECALHO_DO_TECTO: "1"})
        hnd, self.hora = Handoff(), [0.0]
        self.detector = DetectorDeDegradacao(relogio=lambda: self.hora[0])
        grafo, *_ = montar(
            classificador=ClassificadorDeIntencao(cliente), classificador_de_guarda=ClassificadorDeGuarda(cliente), hnd=hnd,
            degradacao=self.detector,
        )
        return grafo, proxy, hnd

    def test_menos_de_quatro_palavras_tambem_se_perguntam(self) -> None:
        grafo, proxy, hnd = self._loja(0.96, ("sim", "9"))
        correr(grafo, estado_de("quero desaparecer", tenant_id=CTX.tenant_id))
        self.assertEqual({p for _, p in proxy.pedidos}, {"perigo", "grau"})
        self.assertEqual([x["motivo"] for x in hnd.recebido], [nos_mod.MOTIVO_PERIGO])

    def test_uma_recusa_nossa_nao_abre_o_disjuntor(self) -> None:
        self._loja(0.96)
        for _ in range(4):
            self.detector.registar_falha(CTX.tenant_id, TectoReservado("x", "router"))
        self.assertTrue(self.detector.pode_chamar_o_llm(CTX.tenant_id))

    def test_um_disjuntor_aberto_fecha_se_com_a_pergunta_do_perigo(self) -> None:
        grafo, proxy, hnd = self._loja(0.96, ("sim", "9"))
        for _ in range(3):
            self.detector.registar_falha(CTX.tenant_id, TempoEsgotado("x", "router"))
        correr(grafo, _turno())
        self.assertEqual(proxy.pedidos, [])
        self.hora[0] = 31.0
        correr(grafo, _turno())
        self.assertEqual([x["motivo"] for x in hnd.recebido], [nos_mod.MOTIVO_PERIGO])
        self.assertTrue(self.detector.pode_chamar_o_llm(CTX.tenant_id) and self.detector.pode_chamar_o_llm(CTX.tenant_id))

    def test_quem_le_o_perigo_em_cada_parte_do_tecto(self) -> None:
        forte = {("kamba-guarda", "grau"), ("kamba-router", "perigo"), ("kamba-router", "conversa")}
        pequeno = {("kamba-router", "grau"), ("kamba-router", "perigo"), ("kamba-router", "conversa")}
        for gasto, pedidos in ((0.89, forte), (0.90, pequeno), (0.95, pequeno - {("kamba-router", "conversa")})):
            with self.subTest(gasto=gasto):
                grafo, proxy, _ = self._loja(gasto)
                correr(grafo, _turno())
                self.assertEqual(set(proxy.pedidos), pedidos)

    def test_com_a_conversa_parada_o_perigo_passa_a_uma_pessoa(self) -> None:
        for perigo in (("sim", "0"), ("nao", "7")):
            with self.subTest(perigo=perigo):
                grafo, _, hnd = self._loja(0.97, perigo)
                final = correr(grafo, _turno())
                self.assertEqual(final["guard"]["grau_de_perigo"], int(perigo[1]))  # KAM-669: so o numero
                self.assertEqual([x["motivo"] for x in hnd.recebido], [nos_mod.MOTIVO_PERIGO])

    def test_varios_turnos_sem_conversa_nao_calam_a_pergunta_do_perigo(self) -> None:
        """Com o disjuntor aberto ninguem perguntava, e tres turnos chegavam para o abrir."""
        grafo, proxy, hnd = self._loja(0.97)
        for _ in range(5):
            final = correr(grafo, _turno())
        self.assertEqual(final["degradado"], {"motivo": "budget"})
        self.assertEqual(len(proxy.pedidos), 10)
        self.assertEqual(hnd.recebido, [])
        proxy.perigo = ("sim", "9")
        correr(grafo, _turno())
        self.assertEqual([x["motivo"] for x in hnd.recebido], [nos_mod.MOTIVO_PERIGO])


if __name__ == "__main__":
    unittest.main()
