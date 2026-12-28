"""KAM-553: fora das 24 horas, o aviso do pedido sai pela mensagem-modelo dele.

Pelo consumidor real, com a base e o COM em duplo. A escolha entre o texto e a mensagem-modelo e do
`pela_resposta.py`; o botao e o que a Meta recebe medem-se no `core-ts`.
"""

from __future__ import annotations

import datetime
import re
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import test_pela_resposta as pr
from kamba_agr import pagamento_por_concluir as pc
from kamba_agr.eventos import fora_da_janela as f
from kamba_agr.eventos import guardados as g
from kamba_agr.eventos import handlers
from kamba_agr.eventos.envelope import ler_envelope
from kamba_agr.eventos.notificacao import Notificacao, NotificacaoIndisponivel, NotificacaoNaoEntregue
from test_avisos_guardados import FORA_DO_BOT, SAIDAS, ComGuardados, PorPedido, simples
from test_comprovativo_da_venda import ESPERADO
from test_correccao_da_encomenda import com_mudanca, prolongado, proposta
from test_entrega_da_encomenda import SABADO, falhou, mudou
from test_entrega_da_encomenda import lida as a_caminho
from test_eventos import CONTACTO, CONVERSA
from test_pagamentos_incompletos import pagamento
from test_preparacao_da_encomenda import falta, lida, passo
from test_referencia_ao_cliente import envelope_da_referencia, envelope_de_paga, leitura, leitura_manual

N = "K7Q2M9XA"


def decisao(qual: str) -> dict[str, Any]:
    return simples("order.exception", 4, excepcao=qual, cancelamento_id=str(uuid.uuid4()))


def lido(tipo: str, **payload: Any) -> Any:
    return ler_envelope(simples(tipo, 4 if tipo == "order.exception" else 1, **payload))


def por_concluir() -> Any:
    return replace(leitura(), pagamento=pc.ler(pagamento("recusado")))


#: Uma linha por mensagem aprovada: o evento, o que o COM diz, o nome e os valores.
AVISOS: dict[str, tuple[dict[str, Any], Any, tuple[str, ...]]] = {
    "order_paid": (envelope_de_paga(), leitura("paga"), (N,)),
    "payment_reference_issued": (envelope_da_referencia(), leitura(), (N, "24 500 Kz", "03/12/2026 às 14h30")),
    "payment_not_completed": (
        simples("payment.not_completed", desfecho="recusado"), por_concluir(), (N, "25/12/2099 às 11h00"),
    ),
    "order_prazo_prolongado": (
        prolongado(), leitura_manual(valida_ate="2026-12-10T11:30:00.000Z"), (N, "10/12/2026 às 12h30"),
    ),
    "order_cancelled": (simples("order.cancelled", motivo="dono_recusa"), leitura("cancelada"), (N,)),
    "order_cancelamento_aceite": (decisao("cancelamento_aceite"), leitura("reembolso_pendente"), (N,)),
    "order_cancelamento_recusado": (decisao("cancelamento_recusado"), leitura("paga"), (N,)),
    "order_artigo_em_falta": (falta(), lida(estado="em_preparacao", saidas=SAIDAS), (N,)),
    "order_correccao_proposta": (proposta(), com_mudanca(), (N,)),
    "order_pronta_para_levantar": (passo(), lida(), (N,)),
    "order_em_transito": (mudou(), a_caminho(), (N,)),
    "order_entrega_falhada": (mudou("falhada", 2), falhou("cliente_ausente", SABADO), (N,)),
}
#: Os que passavam a conversa a um colega: sem nada que o cliente possa escolher.
SEM_SAIDA: dict[str, tuple[dict[str, Any], Any]] = {
    "order_artigo_em_falta": (falta(), lida(estado="em_preparacao", saidas=())),
    "order_entrega_falhada": (mudou("falhada", 2), falhou("cliente_ausente")),
}
#: Os que continuam sem mensagem, por decisao do ticket.
SEM_MENSAGEM: dict[str, tuple[dict[str, Any], Any]] = {
    "a ser preparado": (passo("em_preparacao"), lida(estado="em_preparacao")),
    "pronto para entrega": (passo(), lida(entregaModo="entrega")),
    "entregue": (mudou("entregue", 2), a_caminho("entregue", estado="entregue", version=2)),
    "referencia recusada": (simples("payment.reference_failed", 3, motivo="falha_tecnica"), leitura()),
}


class Ligada(ComGuardados):
    flags = {"fora_da_janela": True, "incompletos": True}

    @property
    def avisos(self) -> list[Notificacao]:
        return [c["notificacao"] for c in self.outbound.chamadas]

    def sem_a_flag(self, *aviso: Any, **conversa: Any) -> list[Notificacao]:
        """O mesmo aviso com a flag desligada: o que saia antes."""
        ligadas, self.flags = self.flags, {**self.flags, "fora_da_janela": False}
        try:
            self.comecar(**conversa)
            self.aviso(*aviso)
            return self.avisos
        finally:
            self.flags = ligadas


class TestCadaAviso(Ligada):
    def test_leva_a_mensagem_dele_com_os_valores_do_com(self) -> None:
        for nome, (envelope, resposta, valores) in AVISOS.items():
            with self.subTest(nome):
                self.comecar(janela_fechada=True)
                self.assertEqual(self.aviso(envelope, resposta), "aplicado")
                [aviso] = self.avisos
                self.assertEqual((aviso.template, aviso.parametros), (nome, valores))
                self.assertFalse(aviso.so_na_janela)
        self.assertEqual(set(AVISOS) | {"order_expired"}, set(f.VALORES), "um aviso novo tem de entrar na tabela")

    def test_dentro_da_janela_o_texto_e_os_botoes_sao_os_de_sempre(self) -> None:
        for nome, (envelope, resposta, _) in AVISOS.items():
            with self.subTest(nome):
                [antes] = self.sem_a_flag(envelope, resposta)
                self.comecar()
                self.aviso(envelope, resposta)
                [agora] = self.avisos
                self.assertEqual((agora.texto, agora.accao()), (antes.texto, antes.accao()))
                self.assertFalse(agora.so_fora_da_janela)

    def test_sem_mensagem_fica_como_estava(self) -> None:
        for nome, (envelope, resposta) in SEM_MENSAGEM.items():
            with self.subTest(nome):
                antes = self.sem_a_flag(envelope, resposta, janela_fechada=True)
                self.comecar(janela_fechada=True)
                self.aviso(envelope, resposta)
                self.assertEqual(self.avisos, antes)

    def test_em_numerario_as_instrucoes_nao_tem_mensagem(self) -> None:
        resposta = leitura_manual(metodo="cod", instrucoes=None)
        self.assertIsNone(f.modelo_do_aviso(lido("payment.reference_issued"), resposta))

    def test_o_dinheiro_que_entrou_a_mais_nao_tem_mensagem(self) -> None:
        excedente = lido("order.exception", excepcao="pagamento_a_mais")
        self.assertIsNone(f.modelo_do_aviso(excedente, leitura("paga")))

    def test_sem_o_numero_do_pedido_nao_ha_mensagem(self) -> None:
        self.assertIsNone(f.modelo_do_aviso(lido("order.paid"), replace(leitura("paga"), numero_publico=None)))

    def test_o_que_deixou_de_ser_verdade_nao_leva_a_mensagem_e_na_janela_fica_o_de_hoje(self) -> None:
        """Sem os valores, o envio recusa-o e a loja ve o cliente por avisar (`avisoSemValores`, no `core-ts`)."""
        for envelope, estado in (
            (envelope_de_paga(), "cancelada"),
            (envelope_de_paga(), "em_disputa"),
            (simples("order.cancelled", motivo="dono_recusa"), "paga"),
        ):
            with self.subTest(envelope["tipo"], estado=estado):
                antes = self.sem_a_flag(envelope, leitura(estado))
                self.comecar(janela_fechada=True)
                self.assertEqual(self.aviso(envelope, leitura(estado)), "aplicado")
                self.assertEqual(self.avisos, antes)
                self.assertEqual([a.parametros for a in antes], [()])

    def test_o_comprovativo_de_uma_encomenda_em_disputa_sai_na_volta_como_antes(self) -> None:
        """KAM-407: o que se recebeu e um facto. A mensagem dizia que nao ha mais nada a pagar, e nao vai."""
        com = replace(leitura("em_disputa"), comprovativo=ESPERADO)
        self.flags = {**self.flags, "comprovativo": True}
        self.comecar(modo="humano")
        self.aviso(envelope_de_paga(), com)
        self.passa_a("bot")
        [aviso] = self.avisos
        self.assertIn("O seu pagamento foi confirmado", aviso.texto)
        self.assertEqual(aviso.parametros, ())


class TestSemSaidas(Ligada):
    def test_com_a_janela_fechada_o_cliente_sabe_e_a_conversa_fica_no_assistente(self) -> None:
        for nome, (envelope, resposta) in SEM_SAIDA.items():
            with self.subTest(nome):
                self.comecar(janela_fechada=True)
                self.assertEqual(self.aviso(envelope, resposta), "aplicado")
                [aviso] = self.avisos
                self.assertEqual((aviso.template, aviso.parametros, aviso.so_fora_da_janela), (nome, (N,), True))
                self.assertEqual(self.passagens.pedidos, [])
                self.assertEqual((aviso.contact_id, aviso.conversation_id), (CONTACTO, CONVERSA))

    def test_com_a_janela_aberta_passa_a_um_colega_como_antes(self) -> None:
        for nome, (envelope, resposta) in SEM_SAIDA.items():
            with self.subTest(nome):
                self.comecar()
                self.aviso(envelope, resposta)
                self.assertEqual((self.avisos, len(self.passagens.pedidos)), ([], 1))

    def test_desligada_a_loja_ve_o_cliente_por_avisar(self) -> None:
        for nome, (envelope, resposta) in SEM_SAIDA.items():
            with self.subTest(nome):
                self.assertEqual(self.sem_a_flag(envelope, resposta, janela_fechada=True), [])
                self.assertEqual(self.passagens.pedidos, [])
                self.assertEqual([estado for estado, _ in self.linhas], [g.POR_AVISAR])


class TestOsGuardados(Ligada):
    def test_fora_do_assistente_guardam_se_e_saem_com_a_mensagem_quando_volta(self) -> None:
        for quem, (conversa, _) in FORA_DO_BOT.items():
            for nome, (envelope, resposta, valores) in AVISOS.items():
                with self.subTest(conversa=quem, aviso=nome):
                    self.comecar(**conversa, janela_fechada=True)
                    self.assertEqual(self.aviso(envelope, resposta), "guardado")
                    self.assertEqual(self.avisos, [])
                    self.passa_a("bot")
                    [aviso] = self.avisos
                    self.assertEqual((aviso.template, aviso.parametros), (nome, valores))

    def test_a_falta_sem_saidas_tambem(self) -> None:
        for nome, (envelope, resposta) in SEM_SAIDA.items():
            with self.subTest(nome):
                self.comecar(modo="pausada", janela_fechada=True)
                self.aviso(envelope, resposta)
                self.passa_a("bot")
                [aviso] = self.avisos
                self.assertEqual((aviso.template, aviso.so_fora_da_janela, self.passagens.pedidos), (nome, True, []))
                self.assertEqual([estado for estado, _ in self.linhas], ["enviado"])


class TestOsExpirados(Ligada):
    def setUp(self) -> None:
        super().setUp()
        self.encomendas = PorPedido()
        self.servidor.conversas[0].janela_fechada = True

    def expiram(self, quantos: int) -> Notificacao:
        for n in range(quantos):
            order_id = str(uuid.uuid4())
            self.encomendas.por_id[order_id] = (f"PEDIDO{n}", "expirada")
            self.assertEqual(
                self.aviso(simples("order.expired", expira_at="2026-10-26T07:00:00Z", order_id=order_id)), "guardado"
            )
        self.passam(60)
        self.ficou_por_dar()
        [aviso] = self.avisos
        self.assertEqual((aviso.template, aviso.so_na_janela), ("order_expired", False))
        return aviso

    def test_um_leva_o_numero_dele(self) -> None:
        self.assertEqual(self.expiram(1).parametros, ("PEDIDO0",))

    def test_varios_vao_numa_mensagem_so(self) -> None:
        self.assertEqual(self.expiram(3).parametros, ("PEDIDO0, PEDIDO1 e PEDIDO2",))

    def test_mais_de_dez_dizem_quantos_faltam(self) -> None:
        ditos = ", ".join(f"PEDIDO{n}" for n in range(2, 12))
        self.assertEqual(self.expiram(12).parametros, (f"{ditos} e mais 2",))

    def test_de_noite_espera_pelas_oito(self) -> None:
        self.passam(13 * 3_600 + 26 * 60 + 40)
        self.encomendas.por_id["p"] = ("PEDIDO0", "expirada")
        self.aviso(simples("order.expired", expira_at="2026-10-26T07:00:00Z", order_id="p"))
        self.ficou_por_dar()
        self.assertEqual(self.avisos, [])
        self.passam(10 * 3_600)
        self.ficou_por_dar()
        self.assertEqual([a.template for a in self.avisos], ["order_expired"])

    def test_desligada_varios_so_saem_na_janela(self) -> None:
        self.flags = {**self.flags, "fora_da_janela": False}
        for n in range(2):
            self.encomendas.por_id[str(n)] = (f"PEDIDO{n}", "expirada")
            self.aviso(simples("order.expired", expira_at="2026-10-26T07:00:00Z", order_id=str(n)))
        self.passam(60)
        self.ficou_por_dar()
        [aviso] = self.avisos
        self.assertEqual((aviso.so_na_janela, aviso.parametros), (True, ()))


class TestAJanelaQueAbriuEntretanto(unittest.TestCase):
    def notificar(self, expira: datetime.datetime, **mais: Any) -> tuple[str, pr.Base]:
        base = pr.Base(expira)
        porta = pr.NotificacaoPelaResposta(lambda: pr.Ligacao(base), relogio=lambda: pr.AGORA)
        aviso = replace(pr.notificacao(), so_fora_da_janela=True, **mais)
        return porta.notificar(tenant_id=pr.TENANT, notificacao=aviso, chave=pr.CHAVE), base

    def test_repete_se_a_entrega_para_passar_a_um_colega(self) -> None:
        with self.assertRaises(NotificacaoIndisponivel) as erro:
            self.notificar(pr.AGORA + datetime.timedelta(hours=3))
        self.assertNotIsInstance(erro.exception, NotificacaoNaoEntregue)

    def test_fechada_sai_a_mensagem(self) -> None:
        desfecho, base = self.notificar(pr.AGORA - datetime.timedelta(minutes=1))
        self.assertEqual((desfecho, base.respostas[0]["template"]), (pr.TEMPLATE, "orcamento_pronto"))


class TestOCatalogo(unittest.TestCase):
    def test_os_nomes_e_o_numero_de_valores_sao_os_do_catalogo(self) -> None:
        fonte = (
            Path(__file__).resolve().parents[3] / "packages" / "core-ts" / "src" / "modelos_da_meta" / "catalogo.ts"
        ).read_text(encoding="utf-8")
        textos = fonte.split("TEXTOS_DOS_AVISOS = {", 1)[1].split("} as const", 1)[0]
        do_catalogo = {
            nome: len(set(re.findall(r"\{\{\d\}\}", texto)))
            for nome, texto in re.findall(r"^  (\w+):\s*\"([^\"]+)\"", textos, re.MULTILINE)
        }
        self.assertEqual(dict(f.VALORES), do_catalogo)

    def test_desligada_por_omissao(self) -> None:
        fonte = (Path(handlers.__file__).parents[1] / "__main__.py").read_text(encoding="utf-8")
        self.assertIn('os.environ.get(VARIAVEL_DOS_AVISOS_FORA_DA_JANELA, "") == "ligada"', fonte)


if __name__ == "__main__":
    unittest.main()
