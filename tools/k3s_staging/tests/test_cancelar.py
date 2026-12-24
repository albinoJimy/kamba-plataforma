"""O «cancelar» em `staging` (KAM-460, KAM-461): o guiao sobre o do G2, e o veredicto com um Assistente falso."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from k3s_staging import aplicar, cancelar, conversa, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
DOIS = ("Cabo USB\nCarregador\nTotal: 1", ("Confirmar", "Mudar carrinho", "Cancelar"))
UM = ("Carregador\nTotal: 1", ("Confirmar", "Mudar carrinho", "Cancelar"))
PERGUNTA = ("Cabo USB\nQuer tirar?", ("Tirar", "Manter"))
MUDAR, QUAL = ("O que quer mudar?", ("Tirar um artigo",)), ("Que artigo?", ("Cabo USB", "Carregador"))
#: As respostas certas, por ordem.
CERTAS = (
    UM, DOIS, MUDAR, QUAL, PERGUNTA, DOIS, MUDAR, QUAL, PERGUNTA, UM,
    ("Está bem, não cancelei nada.", ()), UM, ("Está bem, esvaziei o carrinho.", ()),
    ("Não encontro o pedido ZZZZ9999 entre os seus", ("Falar com um colega",)),
    ("Não encontro nenhum pedido seu por concluir.", ("Falar com um colega",)),
    ("Não encontro o pedido ZZZZ9999 entre os seus", ("Falar com um colega",)),
)


class Falhou(Exception):
    pass


def correr(respostas, encomendas: str = "0", revisao: str = "desligada") -> tuple[bool, dict[str, bool]]:
    fila, emitidos = list(respostas), {}

    def sql(_texto):
        texto, titulos = fila.pop(0)
        opcoes = json.dumps([{"id": t, "titulo": t} for t in titulos])
        return [["r", texto.encode().hex(), opcoes.encode().hex()]]

    def exigir(passo, ok, razao, **_):
        emitidos[passo] = ok
        if not ok:
            raise Falhou(razao)

    cliente = mock.Mock(contacto="c", escritas=["t"])
    espaco = {"json": json, "Falhou": Falhou, "Cliente": lambda: cliente, "sql": sql, "um": lambda _t: encomendas,
              "esperar": lambda f, _s=0: f(), "flag_do_pod": lambda *_: revisao}
    exec(cancelar.carrinho.MEDICAO + cancelar.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
    espaco["exigir"] = exigir
    try:
        espaco["medir_o_cancelar"]()
    except Falhou:
        return False, emitidos
    return True, emitidos


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = cancelar.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_cancelar()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            cancelar.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            cancelar.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class TestMedicao(unittest.TestCase):
    def test_tudo_certo_passa(self) -> None:
        passou, emitidos = correr(CERTAS)
        self.assertTrue(passou, emitidos)
        self.assertEqual(len(emitidos), 12)

    def test_com_a_revisao_da_encomenda_vai_pelo_alterar(self) -> None:
        lista = ("O que quer alterar?", ("Carrinho", "Falar com um colega"))
        novas = [
            (texto, tuple("Alterar" if o == "Mudar carrinho" else o for o in opcoes))
            for certa in CERTAS for texto, opcoes in ((lista, certa) if certa == MUDAR else (certa,))
        ]
        self.assertTrue(correr(novas, revisao="ligada")[0])
        self.assertFalse(correr(CERTAS, revisao="ligada")[0])

    def test_cada_defeito_reprova_no_seu_passo(self) -> None:
        cancelou = ("Está bem, esvaziei o carrinho.", ())
        for i, defeito, passo in (
            (4, UM, "quero o cabo"), (5, UM, "manter"), (8, UM, "fico com o cabo"), (9, DOIS, "tirar"),
            (10, cancelou, "nao quero cancelar"), (13, cancelou, "uma referencia que nao existe"),
            (14, cancelou, "sem encomenda nenhuma"),
            (15, ("O seu pedido está à espera do pagamento.", ()), "so a referencia, a seguir ao cancelar"),
        ):
            with self.subTest(passo):
                passou, emitidos = correr([*CERTAS[:i], defeito, *CERTAS[i + 1 :]])
                self.assertFalse(passou)
                self.assertEqual([p for p, ok in emitidos.items() if not ok], [passo])

    def test_uma_encomenda_criada_reprova(self) -> None:
        self.assertFalse(correr(CERTAS, encomendas="1")[0])
