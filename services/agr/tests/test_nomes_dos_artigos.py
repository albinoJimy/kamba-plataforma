"""KAM-604 — os artigos da loja nao se escondem a quem classifica, e as pessoas continuam escondidas."""

from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

from kamba_agr import __main__ as principal
from kamba_agr.escolhas import Opcao
from kamba_agr.nomes_dos_artigos import ESPERA_DA_FALHA_S, NENHUM, VALIDADE_S, NomesDosArtigos

from test_llm_cliente import _cliente, _Transporte
from test_vendedor import estado_de

LOJA = "11111111-1111-4111-8111-111111111111"
OUTRA = "22222222-2222-4222-8222-222222222222"
ARTIGOS = {
    LOJA: ["Vestido Rosa", "Relógio Epson", "Arroz Tio Lucas", "T-Shirt Luanda", "Perfume Viana Doce"],
    OUTRA: ["Relógio Puma"],
}


class _Loja(NomesDosArtigos):
    """O leitor, com a base trocada pela tabela de cima."""

    def __init__(self, **portas: Any) -> None:
        super().__init__(lambda: None, **portas)
        self.leituras: list[str] = []
        self.em_baixo = False

    def _ler(self, tenant_id: str) -> list[str]:
        self.leituras.append(tenant_id)
        if self.em_baixo:
            raise OSError("base em baixo")
        return ARTIGOS[tenant_id]


def _ao_modelo(texto: str, artigos: Any, qual: str = "classificador", tenant: str = LOJA) -> str:
    """O que sai para o fornecedor, pelo cliente a serio e pelas portas que o processo monta."""
    transporte = _Transporte()
    cliente, _, _ = _cliente(transporte)
    estado = {**estado_de(texto), "tenant_id": tenant}
    if qual == "classificador_de_escolha":
        porta = principal.portas_do_tradutor(
            cliente, mock.Mock(), ligado=True, classificadores=True, artigos=artigos
        )[qual]
        porta.escolher(texto, [Opcao(id="a", rotulo="Sim"), Opcao(id="b", rotulo="Outro")], estado)
    else:
        porta = principal.classificadores_do_vendedor(cliente, True, artigos)[qual]
        porta(texto, estado) if qual == "classificador_de_guarda" else porta.com_estado(texto, estado)
    return str(transporte.chamadas[-1][2]["messages"][-1]["content"])


class TestOQueVaiAoModelo(unittest.TestCase):
    def test_o_artigo_fica_nos_tres_classificadores(self) -> None:
        texto = "e a Epson quanto custa?"
        for qual in ("classificador", "classificador_de_guarda", "classificador_de_escolha"):
            with self.subTest(qual=qual):
                self.assertNotIn("Epson", _ao_modelo(texto, None, qual))  # o defeito, sem os artigos
                self.assertIn("Epson", _ao_modelo(texto, _Loja(), qual))

    def test_o_artigo_de_outra_loja_nao_conta(self) -> None:
        self.assertNotIn("Epson", _ao_modelo("e a Epson quanto custa?", _Loja(), tenant=OUTRA))

    def test_um_lugar_so_fica_dentro_do_nome_inteiro(self) -> None:
        self.assertIn("Luanda", _ao_modelo("quero a T-Shirt Luanda", _Loja()))
        self.assertNotIn("Luanda", _ao_modelo("entregar em Luanda", _Loja()))
        self.assertNotIn("Viana", _ao_modelo("quero o perfume, entregar em Viana", _Loja()))

    def test_a_pessoa_com_nome_de_artigo_continua_escondida(self) -> None:
        for texto, nome in (
            ("quem recebe é a Rosa", "Rosa"),
            ("quem recebe é a Rosa Kiala", "Rosa"),
            ("entrega ao Tio Kiala", "Kiala"),
        ):
            with self.subTest(texto=texto):
                self.assertNotIn(nome, _ao_modelo(texto, _Loja()))
        self.assertIn("vestido Rosa", _ao_modelo("quero o vestido Rosa", _Loja()))


class TestALeitura(unittest.TestCase):
    def test_le_se_uma_vez_por_loja_e_volta_se_a_ler(self) -> None:
        agora = [0.0]
        loja = _Loja(relogio=lambda: agora[0])
        for _ in range(3):
            loja.ditos(LOJA, "tem relogio?")
        loja.ditos(OUTRA, "tem relogio?")
        self.assertEqual(loja.leituras, [LOJA, OUTRA])
        agora[0] = VALIDADE_S
        loja.ditos(LOJA, "tem relogio?")
        self.assertEqual(loja.leituras, [LOJA, OUTRA, LOJA])

    def test_com_a_base_em_baixo_a_mensagem_segue(self) -> None:
        aviso = mock.Mock()
        agora = [0.0]
        loja = _Loja(aviso=aviso, relogio=lambda: agora[0])
        loja.em_baixo = True
        self.assertEqual(loja.ditos(LOJA, "quero o Epson"), NENHUM)
        loja.ditos(LOJA, "quero o Epson")
        aviso.assert_called_once_with()  # nao se volta a base a cada mensagem
        loja.em_baixo = False
        agora[0] = ESPERA_DA_FALHA_S
        self.assertEqual(loja.ditos(LOJA, "quero o Epson").soltas, ("epson",))
        loja.em_baixo = True
        agora[0] += VALIDADE_S
        self.assertEqual(loja.ditos(LOJA, "quero o Epson").soltas, ("epson",))  # vale o que ja se tinha lido

    def test_sem_loja_nao_se_le(self) -> None:
        loja = _Loja()
        self.assertEqual(loja.ditos("", "quero o Epson"), NENHUM)
        self.assertEqual(loja.leituras, [])


if __name__ == "__main__":
    unittest.main()
