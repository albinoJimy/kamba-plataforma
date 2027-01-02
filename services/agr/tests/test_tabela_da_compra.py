"""KAM-589: o que cada ponto da compra faz a cada frase. **A tabela e o contrato**, e corre sobre o grafo inteiro.

Uma linha e uma frase e uma coluna um ponto (`ponto_da_compra.py`). Cada casa junta, por esta ordem:

    .     nada muda: responde-se, ou a pergunta repete-se. **Nao diz que a resposta e util**, so que nada se perdeu
    x     o carrinho esvazia-se
    +2    o carrinho muda, e fica com duas unidades
    g     guarda-se um dado do cliente
    c     a conversa passa a um colega
    >abc  a compra passa ao ponto `abc`

**Uma casa que muda e uma decisao que muda**: corrige-se aqui de proposito, no mesmo PR, e nunca para o ensaio passar.
O modelo nao entra: o duplo responde sempre `nao_sei`, e o que se ve e o que as regras garantem sozinhas.

## O que se decidiu (KAM-597)

* `2` escolhe o que esta numa **lista**: a zona, o bairro e o ponto de levantamento. Os botoes nao tem ordem a vista,
  e na modalidade, na morada e no resumo `2` continua a ser a quantidade do artigo que se acabou de mostrar.
* `cancelar` larga tambem o artigo (`x>sem`): so volta quem fala dele outra vez.
* `voltar` recua um passo e nao perde nada (KAM-671): `voltar.py`. No nome, que se pergunta com o carrinho a vista, abre
  o que o «Alterar» abre; no numero e no email mostra o carrinho. `sair` continua a repetir a pergunta.
* `cancelar`, `não quero` e `deixa estar` nao tiram a conversa de um pedido por pagar.
"""

from __future__ import annotations

import unittest
from typing import Any, Final

from kamba_agr.verticais.vendedor import ponto_da_compra as p
from test_ponto_da_compra import NosPontos

CODIGOS: Final = {
    p.SEM_CARRINHO: "sem",
    p.VARIANTE: "var",
    p.QUANTIDADE: "qua",
    p.MODALIDADE: "mod",
    p.ZONA: "zon",
    p.BAIRRO: "bai",
    p.MORADA: "mor",
    p.PONTO_DE_LEVANTAMENTO: "pon",
    p.NOME: "nom",
    p.CONTACTO: "con",
    p.OUTROS_DADOS: "out",
    p.POR_CONFIRMAR: "cnf",
    p.POR_PAGAR: "pag",
}

COMPRAM: Final = ("sim", "2", "quero mais uma")
COMANDOS: Final = ("menu", "voltar", "ajuda", "cancelar", "ver carrinho", "falar com um colega")

TABELA: Final = """
frase               |sem   |var   |qua   |mod   |zon   |bai   |mor   |pon   |nom   |con   |out   |cnf   |pag
olá                 |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.
menu                |.     |.     |.     |.     |.     |.     |.     |.     |>cnf  |>cnf  |>cnf  |.     |.
voltar              |.     |.     |.     |.     |>mod  |>zon  |>zon  |>mod  |>cnf  |.     |.     |.     |.
ajuda               |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.
cancelar            |.     |>sem  |>sem  |x>sem |x>sem |x>sem |x>sem |x>sem |x>sem |x>sem |x>sem |x>sem |.
não quero           |.     |>sem  |>sem  |.     |.     |.     |.     |.     |.     |.     |g>cnf |.     |.
deixa estar         |.     |>sem  |>sem  |.     |.     |.     |.     |.     |>cnf  |>cnf  |>cnf  |.     |.
obrigado            |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.
sim                 |.     |.     |+1>mod|.     |.     |.     |.     |.     |.     |g>cnf |.     |.     |.
2                   |.     |.     |+2>mod|+2    |>mor  |g>mor |+2    |>nom  |+2    |+2    |+2    |+2    |.
quero mais uma      |.     |.     |+1>mod|+2    |+2    |+2    |+2    |+2    |+2    |+2    |+2    |+2    |.
tem perfume rosa?   |>qua  |.     |.     |.     |.     |.     |.     |.     |>cnf  |>cnf  |>cnf  |.     |>qua
os meus pedidos     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.
ver carrinho        |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.
onde fica a loja?   |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.     |.
Rua 9, portão azul  |.     |.     |.     |>zon  |.     |g     |g>nom |.     |.     |.     |.     |.     |.
falar com um colega |c     |c     |c     |c     |c     |c     |c     |c     |c>cnf |c>cnf |c>cnf |c     |c
"""


def _linhas() -> dict[str, dict[str, str]]:
    cabeca, *linhas = [[c.strip() for c in l.split("|")] for l in TABELA.strip().splitlines()]
    pontos = {codigo: ponto for ponto, codigo in CODIGOS.items()}
    return {frase: {pontos[c]: casa for c, casa in zip(cabeca[1:], casas, strict=True)} for frase, *casas in linhas}


class TestATabela(NosPontos):
    def _dados(self) -> list[Any]:
        """So o que o cliente disse: escolher a zona tambem abre a morada, e essa e da compra."""
        moradas = [m.get(c) for m in self.com.moradas.values() for c in ("bairro", "referencia")]
        return [d for d in (*moradas, *self.com.escritas) if d]

    def celula(self, ponto: str, frase: str) -> str:
        antes = self.ir_ate(ponto)
        tinha, dados, enviadas = self.carrinho(antes), self._dados(), len(self.conversa.saida.enviadas)
        depois = self.fala(frase)
        tem, agora = self.carrinho(depois), self.ponto(depois)
        muda = "" if tem == tinha else f"+{sum(tem.values())}" if tem else "x"
        passou = bool(depois.get("handoff"))
        if passou:
            self.assertNotEqual(depois["handoff"].get("status"), "degraded", "nao chegou a colega nenhum")
        else:  # a passagem anuncia-a o HND, fora do grafo
            self.assertGreater(len(self.conversa.saida.enviadas), enviadas, "calado")
        casa = muda + "g" * (self._dados() != dados) + "c" * passou
        return casa + (f">{CODIGOS[agora]}" if agora != ponto else "") or "."

    def test_nenhum_ponto_fica_por_decidir(self) -> None:
        self.assertEqual(set(CODIGOS), p.PONTOS)
        for frase, casas in _linhas().items():
            self.assertEqual(set(casas), p.PONTOS, frase)

    def test_o_que_a_tabela_nunca_pode_dizer(self) -> None:
        """Vale para a tabela escrita: quem a corrigir para o ensaio passar tambem o encontra aqui."""
        for frase, casas in _linhas().items():
            for ponto, casa in casas.items():
                with self.subTest(frase=frase, ponto=ponto):
                    self.assertTrue("x" not in casa or frase == "cancelar", "so «cancelar» esvazia o carrinho")
                    self.assertTrue("+" not in casa or frase in COMPRAM, "so uma compra muda o carrinho")
                    faz = casa.split(">")[0]
                    self.assertTrue("c" not in faz or frase == "falar com um colega", "passa sem o pedir")
                    self.assertTrue("g" not in faz or frase not in COMANDOS, "guarda um comando")
                    self.assertFalse(casa.endswith(CODIGOS[p.POR_PAGAR]), "so um toque regista um pedido")

    def test_cada_ponto_diz_o_que_faz_a_cada_frase(self) -> None:
        linhas = _linhas()
        for frase, casas in linhas.items():
            for ponto in CODIGOS:
                with self.subTest(frase=frase, ponto=ponto):
                    self.assertEqual(self.celula(ponto, frase), casas[ponto])


if __name__ == "__main__":
    unittest.main()
