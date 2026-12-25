"""O numero que a base da a um pedido novo atravessa a guarda de cartoes (KAM-491).

A loja confirma com «numero do pedido, valor». O `08065272` com «24000» lia-se como um cartao, e
a confirmacao perdia-se sempre. A guarda nao mudou; mudou o gerador, na `0138`.

**O ultimo algarismo do valor ou do telefone corre os dez**, e nao um ao acaso: um deles passa
sempre no Luhn, e um numero que se junte ao vizinho falha aqui em vez de falhar uma vez em dez.
"""

from __future__ import annotations

import random

from tests_agr.base import ComAgr

from kamba_agr.guardas import regras
from kamba_agr.guardas.saida import veredicto_de_saida
from kamba_agr.tls.pagamento_manual import ler_mensagem_do_dono
from kamba_agr.verticais.vendedor.apoio import numero_do_pedido

QUANTOS = 1_000
CARTAO = "4111 1111 1111 1111"

#: As seis casas do ticket, mais o telefone com o indicativo. O `{f}` e o algarismo que corre.
COM_VALOR = ("{n} 2400{f}", "{n} 12400{f}", "{n} 124 00{f}", "12400{f} {n}", "{n}-12400{f}")
COM_TELEFONE = (
    "{n} 92345678{f}", "92345678{f} {n}", "{n} 923 456 78{f}", "{n} 24492345678{f}", "24492345678{f} {n}",
    "{n} 244 923 456 78{f}", "{n} +244 923 456 78{f}",
)


class TestNumeroNovoNaGuarda(ComAgr):
    def setUp(self) -> None:
        super().setUp()
        self.semente.execute(
            "SELECT platform.order_numero_publico() FROM generate_series(1, %s)", (QUANTOS,)
        )
        self.numeros = [str(numero) for (numero,) in self.semente.fetchall()]
        self.assertEqual(len(self.numeros), QUANTOS)

    def _trocados(self, formas: tuple[str, ...]) -> list[str]:
        textos = (
            forma.format(n=numero, f=algarismo)
            for numero in self.numeros for forma in formas for algarismo in range(10)
        )
        return [texto for texto in textos if regras.redigir_cartao(texto) != texto]

    def test_o_defeito_existe_num_numero_antigo(self) -> None:
        """Sem isto, os zeros de baixo podiam ser de uma guarda que nao ve nada."""
        self.assertEqual(regras.redigir_cartao("08065272 24000"), regras.MARCA_CARTAO)

    def test_ao_lado_de_um_valor_ninguem_o_troca(self) -> None:
        self.assertEqual(self._trocados(COM_VALOR), [])

    def test_ao_lado_de_um_telefone_ninguem_o_troca(self) -> None:
        self.assertEqual(self._trocados(COM_TELEFONE), [])

    def test_a_confirmacao_da_loja_chega_ao_leitor(self) -> None:
        for numero in self.numeros:
            lida = ler_mensagem_do_dono(regras.redigir_cartao(f"{numero} 124 000"))
            self.assertEqual(lida, (numero, 12_400_000))

    def test_a_guarda_de_saida_nao_trava_o_exemplo_com_o_valor(self) -> None:
        for numero in self.numeros:
            texto = f"Para confirmar, escreva: {numero} 124000"
            self.assertEqual(veredicto_de_saida(texto), "ok", texto)

    def test_reconhece_se_em_minusculas_a_meio_de_uma_frase(self) -> None:
        """Um so de letras nao se reconhecia, e a regra das letras fazia-os mais frequentes."""
        for numero in self.numeros:
            self.assertEqual(numero_do_pedido(f"quero saber do {numero.lower()} se faz favor"), numero)

    def test_um_cartao_ao_lado_continua_apanhado(self) -> None:
        for numero in self.numeros:
            for texto in (f"{numero} {CARTAO}", f"{CARTAO} {numero}", f"{numero} {CARTAO.replace(' ', '')}"):
                limpo = regras.redigir_cartao(texto)
                self.assertIn(regras.MARCA_CARTAO, limpo)
                self.assertNotIn("1111", limpo)
