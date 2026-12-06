"""O canario do `compose_prod` corre, morde, e nenhuma regra fica sem caso.

Este ficheiro e curto de proposito: o trabalho esta no proprio canario, que
aplica trinta e quatro mutacoes a arvore **real** e exige, de cada uma, o
achado da sua regra e **so** esse. Aqui prende-se que ele corre limpo, que nao
esta vazio, e que a sua propria rede de seguranca esta armada.

O caso que importa e o ultimo: um canario pode falhar por **nao medir nada** —
a arvore muda, a mutacao deixa de encontrar o texto que trocava, e o caso
passaria a verde. O canario trata isso como falha (`NaoSeAplica`), e o teste
`test_uma_mutacao_que_nao_se_aplica_e_falha` prova que trata.
"""

from __future__ import annotations

import copy
import unittest
from pathlib import Path
from unittest import mock

from compose_prod import canario, cli, lint

RAIZ = Path(__file__).resolve().parents[3]

#: O canario sobre a arvore real, corrido **uma vez por modulo** (KAM-306). Cada
#: corrida aplica as mutacoes todas e varre a arvore a cada uma: ~22 s no
#: *runner*, e corria quatro vezes — tres ensaios a ler partes diferentes do
#: mesmo resultado, e a CLI. A arvore nao muda entre eles.
_CORRER = canario.correr
_RESULTADO: dict[Path, tuple[list[str], dict[str, int]]] = {}


def _canario_da_arvore_real(raiz: Path = RAIZ) -> tuple[list[str], dict[str, int]]:
    """`canario.correr(raiz)`, uma vez por raiz; cada chamador recebe a sua copia."""
    chave = Path(raiz).resolve()
    if chave not in _RESULTADO:
        _RESULTADO[chave] = _CORRER(chave)
    return copy.deepcopy(_RESULTADO[chave])


class TestCanario(unittest.TestCase):
    def test_todas_as_mutacoes_mordem(self) -> None:
        falhas, _ = _canario_da_arvore_real()
        self.assertEqual(falhas, [])

    def test_nao_esta_vazio(self) -> None:
        """Um canario sem casos passa sempre, e ja aconteceu no gate 3b."""
        _, numeros = _canario_da_arvore_real()
        self.assertGreaterEqual(numeros["casos"], 30)
        self.assertEqual(numeros["cobertos"], numeros["casos"])

    def test_exercita_todas_as_regras(self) -> None:
        _, numeros = _canario_da_arvore_real()
        self.assertEqual(numeros["regras_exercitadas"], numeros["regras"])
        self.assertEqual(numeros["regras"], len(lint.REGRAS))

    def test_toda_a_regra_tem_entrada_em_minimo_por_regra(self) -> None:
        """Uma regra nova sem canario tem de falhar, nao ficar em silencio."""
        self.assertEqual(
            sorted(r.__name__ for r in lint.REGRAS),
            sorted(canario.MINIMO_POR_REGRA),
        )

    def test_cada_caso_declara_as_regras_que_espera(self) -> None:
        for caso in canario.CASOS:
            self.assertTrue(caso.espera, caso.codigo)
            self.assertTrue(caso.descricao.strip(), caso.codigo)

    def test_os_codigos_dos_casos_nao_se_repetem(self) -> None:
        codigos = [c.codigo for c in canario.CASOS]
        self.assertEqual(len(codigos), len(set(codigos)))

    def test_os_achados_esperados_existem_em_minimo_por_regra(self) -> None:
        """Um caso que espere um achado que nenhuma regra produz nao mede nada."""
        conhecidos = set().union(*canario.MINIMO_POR_REGRA.values())
        for caso in canario.CASOS:
            for regra in caso.espera:
                self.assertIn(regra, conhecidos, f"{caso.codigo}: {regra}")

    def test_uma_mutacao_que_nao_se_aplica_e_falha(self) -> None:
        """A rede de seguranca do canario, armada.

        Sem isto, a arvore podia mudar por baixo das mutacoes e o canario
        ficava verde por nao medir nada — que e o defeito que o `money_lint`
        fecha ao recusar uma pasta de *fixtures* vazia.
        """
        with self.assertRaises(canario.NaoSeAplica):
            import tempfile

            with tempfile.TemporaryDirectory() as pasta:
                destino = Path(pasta)
                canario._copiar(RAIZ, destino)
                canario.Copia(destino).trocar(
                    lint.PROD, r"^  texto-que-nao-existe-em-lado-nenhum:$", "x"
                )

    def test_a_cli_do_canario_sai_zero(self) -> None:
        """A CLI chega ao canario com a raiz do repositorio, e sai pelo veredicto dele.

        O `canario.correr` que a CLI chama e um espiao que regista a raiz e
        devolve o resultado **real** do canario sobre ela (uma corrida por
        modulo, KAM-306). Uma CLI que deixasse de o chamar, ou o chamasse sobre
        uma arvore derivada da do `--root`, fica vermelha aqui. **Nao distingue**
        uma CLI que ignorasse o `--root`: a raiz por omissao e esta mesma — como
        nao distinguia o ensaio de antes.
        """
        raizes: list[Path] = []

        def espiao(raiz: Path):
            raizes.append(Path(raiz).resolve())
            return _canario_da_arvore_real(raiz)

        with mock.patch.object(canario, "correr", espiao):
            self.assertEqual(cli.main(["--root", str(RAIZ), "canario"]), 0)
        self.assertEqual(raizes, [RAIZ.resolve()])


if __name__ == "__main__":
    unittest.main()
