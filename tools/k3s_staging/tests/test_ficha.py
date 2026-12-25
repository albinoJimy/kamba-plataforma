"""A ficha do produto em `staging` (KAM-388): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, ficha, jornada, pontos_na_conversa
from k3s_staging.tests.test_pontos_na_conversa import No

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
VAZIA = {"descricao": None, "caracteristicas": [], "garantia": None}
DA_LOJA = {**VAZIA, "garantia": "12 meses"}
COMPRAR, DETALHES, OUTRO = f"art:comprar:{ficha.SKU}", f"art:detalhes:{ficha.SKU}", "art:outro"


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = ficha.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_ficha()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                ficha.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            ficha.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class NoComFicha(No):
    """O no falso da `pontos_na_conversa`, com uma ficha no COM e os botoes no Vendedor."""

    def __init__(self, defeito: str = "", flags=("ligada", "ligada"), antes: dict = VAZIA) -> None:
        super().__init__(defeito, flags)
        self.ficha, self.versao = dict(antes), 1

    def com(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        corpo = pedido["corpo"]
        if pedido["rota"].endswith("save-product-details"):
            if "Kz" in (corpo["garantia"] or "") and self.defeito != "aceita precos":
                valor = {"desfecho": "invalida", "campo": "garantia"}
            else:
                assert corpo["versao"] == str(self.versao), "a versao lida"
                self.ficha, self.versao = {c: corpo[c] for c in VAZIA}, self.versao + 1
                valor = {"desfecho": "gravada"}
        else:
            valor = {**self.ficha, "versao": str(self.versao), "doDono": True}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    def receber(self, _contacto, mensagem) -> None:
        if mensagem["type"] == "text":
            self.texto = "Carregador de parede: 6 000 Kz\nO que quer fazer?"
            self.opcoes = [COMPRAR, *([DETALHES] if self.ficha != VAZIA or self.defeito == "sempre detalhes" else []), OUTRO]
            if self.defeito == "quantidade logo":
                self.opcoes = [f"qty:{ficha.SKU}:1"]
            return
        toque = mensagem["interactive"]
        ident = toque[toque["type"]]["id"]
        if ident == OUTRO:
            self.texto, self.opcoes = "Obrigado. Diga-me o que procura, e eu ajudo.", []
        elif ident == COMPRAR:
            self.texto, self.opcoes = "Quantas?", [f"qty:{ficha.SKU}:{n}" for n in (1, 2)]
        elif ident == DETALHES:
            f = self.ficha
            linhas = [f["descricao"], *(f"{c['nome']}: {c['valor']}" for c in f["caracteristicas"]), f"Garantia: {f['garantia']}"]
            self.texto = "\n".join(filter(None, linhas)) if f != VAZIA else "Os detalhes deste produto não estão disponíveis de momento."
            if self.defeito == "leva o codigo":
                self.texto += f"\n{ficha.SKU}"
            self.opcoes = [] if self.defeito == "sem saida" and f == VAZIA else [COMPRAR, OUTRO]
        else:
            self.texto, self.opcoes = "Total: 6 000 Kz", ["confirm:c1"]

    def correr(self) -> bool:
        partes = (f"SKU = {ficha.SKU!r}\nDETALHES = {ficha.DETALHES!r}\n" + ficha.MEDICAO
                  + "\n\nflag_do_pod = lambda *_: '1'\nmedir_os_pontos_na_conversa = medir_a_ficha\n")
        with mock.patch.object(pontos_na_conversa, "MEDICAO", partes):
            return super().correr()


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_repoe_a_ficha_da_loja(self) -> None:
        for antes in (VAZIA, DA_LOJA):
            with self.subTest(antes=antes):
                no = NoComFicha(antes=antes)
                self.assertTrue(no.correr(), no.emitidos)
                self.assertTrue(all(no.emitidos.values()), no.emitidos)
                self.assertEqual((no.ficha, no.feitas, len(no.clientes)), (antes, [], 3))

    def test_cada_defeito_reprova_no_seu_passo_e_a_ficha_repoe_se(self) -> None:
        for defeito, passo in (("aceita precos", "um preco nao entra"), ("quantidade logo", "os tres botoes"),
                               ("leva o codigo", "sem codigo nem stock"), ("sempre detalhes", "dois botoes sem ficha"),
                               ("sem saida", "um toque antigo nos detalhes")):
            with self.subTest(defeito):
                no = NoComFicha(defeito, antes=DA_LOJA)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                if defeito != "aceita precos":
                    self.assertEqual(no.ficha, DA_LOJA)

    def test_a_ficha_que_outra_mao_gravou_a_meio_fica(self) -> None:
        no = NoComFicha("sempre detalhes")
        recebia = no.receber

        def receber(contacto, mensagem) -> None:
            if no.nascidos == 3 and contacto == "c3":
                no.ficha = dict(DA_LOJA)
            recebia(contacto, mensagem)

        no.receber = receber
        self.assertFalse(no.correr())
        self.assertEqual(no.ficha, DA_LOJA)
        self.assertFalse(no.emitidos["reposicao"])

    def test_sem_a_flag_num_pod_nao_comeca(self) -> None:
        no = NoComFicha(flags=("ligada", ""))
        self.assertFalse(no.correr())
        self.assertEqual((no.nascidos, no.versao), (0, 1))


if __name__ == "__main__":
    unittest.main()
