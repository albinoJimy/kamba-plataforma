"""O arranque do AGR e a excepcao do ambiente de validacao (KAM-274, ADR-L013 (h)).

Mede-se no `main()` real: os tres ambientes com e sem a opcao, e a marca de dados
ficticios. O que importa e o processo sair sem abrir porta nenhuma e com um
`error_code` que nomeia a variavel, antes de ler o registo e de abrir ligacao, e a excepcao chegar a porta de destinos
quando e so quando o `ler_excepcao` a deu.
"""

from __future__ import annotations

import json
import os
import pathlib
import unittest
from unittest import mock

import test_arranque
from test_arranque import AMBIENTE_BASE
from test_entrada_da_foto import SEGREDO_DA_LIGACAO, SEGREDOS_STO, STO

from kamba_agr import __main__ as arranque
from kamba_core.destinos import ExcepcaoDeValidacao

OPCAO = "KAMBA_VALIDACAO_DESTINO_LLM"
MARCA = "KAMBA_DADOS_DA_LOJA"
FORNECEDOR = "fornecedor_de_teste"
STAGING = {
    **AMBIENTE_BASE, **STO, **SEGREDOS_STO, **SEGREDO_DA_LIGACAO, "KAMBA_ENV": "staging"
}
PROD = {**STAGING, "KAMBA_ENV": "prod"}
SINTETICOS = "KAMBA_GOLIVE_SINTETICO"
#: `infra/golive/staging/sintetico.conf`, tres niveis acima de `services/agr/tests/`.
FIXTURE = pathlib.Path(__file__).resolve().parents[3] / "infra" / "golive" / "staging" / "sintetico.conf"


class TestArranqueComAValidacao(unittest.TestCase):
    _preparar = test_arranque.TestArranque.setUp
    _correr = test_arranque.TestArranque._correr

    def setUp(self) -> None:
        self._preparar()
        # O ambiente de quem corre a bateria nao decide o resultado dela.
        limpo = {k: v for k, v in os.environ.items() if k not in (OPCAO, MARCA)}
        self.enterContext(mock.patch.dict(os.environ, limpo, clear=True))

    def _arrancar(self, ambiente: dict[str, str]):
        """`(codigo, correu, excepcao dada a porta, codigos registados)`."""
        dadas: list[object] = []
        real = arranque.llm_destinos.arrancar

        def espia(amb, abrir=None, excepcao=None):
            dadas.append(excepcao)
            return real(amb, abrir, excepcao)

        self.saida.seek(0)
        self.saida.truncate()
        with mock.patch.object(arranque.llm_destinos, "arrancar", espia):
            codigo, correr = self._correr(ambiente)
        codigos = [
            str(json.loads(l).get("error_code")) for l in self.saida.getvalue().splitlines()
        ]
        return codigo, correr.called, dadas, codigos

    def test_sem_a_opcao_arranca_como_hoje_nos_tres_ambientes(self) -> None:
        for ambiente in (AMBIENTE_BASE, STAGING, PROD):
            with self.subTest(ambiente=ambiente["KAMBA_ENV"]):
                codigo, correu, dadas, codigos = self._arrancar(ambiente)
                self.assertEqual((codigo, correu), (0, True), self.saida.getvalue()[-2000:])
                self.assertTrue(dadas)
                self.assertEqual(set(dadas), {None})
                self.assertNotIn("excepcao_de_validacao_ligada", codigos)

    def test_em_staging_com_a_opcao_e_a_marca_a_porta_recebe_a_e_o_registo_di_lo(self) -> None:
        codigo, correu, dadas, codigos = self._arrancar(
            {**STAGING, OPCAO: FORNECEDOR, MARCA: "ficticios"}
        )
        self.assertEqual((codigo, correu), (0, True), self.saida.getvalue()[-2000:])
        self.assertIn(ExcepcaoDeValidacao(FORNECEDOR), dadas)
        self.assertIn("excepcao_de_validacao_ligada", codigos)

    def test_a_configuracao_que_nao_serve_recusa_e_nomeia_a_variavel(self) -> None:
        marcada = {OPCAO: FORNECEDOR, MARCA: "ficticios"}
        casos = (
            (PROD, marcada, f"{OPCAO}_em_prod"),
            (PROD, {OPCAO: ""}, f"{OPCAO}_em_prod"),
            (PROD, {OPCAO: "nao"}, f"{OPCAO}_em_prod"),
            (PROD, {MARCA: "ficticios"}, f"{MARCA}_em_prod"),
            (PROD, {MARCA: ""}, f"{MARCA}_em_prod"),
            (AMBIENTE_BASE, marcada, f"{OPCAO}_fora_de_staging"),
            (STAGING, {OPCAO: FORNECEDOR}, f"{MARCA}_ausente"),
            (STAGING, {OPCAO: FORNECEDOR, MARCA: "reais"}, f"{MARCA}_diferente"),
            (STAGING, {OPCAO: "", MARCA: "ficticios"}, f"{OPCAO}_invalida"),
        )
        for base, extra, esperado in casos:
            with self.subTest(ambiente=base["KAMBA_ENV"], extra=extra):
                with mock.patch.object(arranque.registo, "directorio_do_registo") as depois:
                    codigo, correu, dadas, codigos = self._arrancar({**base, **extra})
                self.assertEqual((codigo, correu, dadas), (2, False, []))
                # O primeiro passo a seguir a esta recusa: nada se leu nem se abriu.
                depois.assert_not_called()
                self.assertIn(f"{esperado.lower()}:ValidacaoRecusada", codigos)
                self.assertNotIn(FORNECEDOR, self.saida.getvalue())



class TestArranqueComOGoLiveSintetico(unittest.TestCase):
    """KAM-366: o `agr` le a fixture de `staging` e `prod` recusa arrancar com ela."""

    _preparar = test_arranque.TestArranque.setUp
    _correr = test_arranque.TestArranque._correr

    def setUp(self) -> None:
        self._preparar()
        limpo = {k: v for k, v in os.environ.items() if k != SINTETICOS}
        self.enterContext(mock.patch.dict(os.environ, limpo, clear=True))

    def _arrancar(self, ambiente: dict[str, str]):
        """`(codigo, correu, linhas do registo)`."""
        self.saida.seek(0)
        self.saida.truncate()
        codigo, correr = self._correr(ambiente)
        linhas = [json.loads(l) for l in self.saida.getvalue().splitlines()]
        return codigo, correr.called, linhas

    def test_staging_le_a_fixture_versionada_e_arranca(self) -> None:
        codigo, correu, linhas = self._arrancar({**STAGING, SINTETICOS: str(FIXTURE)})
        self.assertEqual((codigo, correu), (0, True), self.saida.getvalue()[-2000:])
        self.assertIn("golive_sintetico_carregado", [l.get("outcome") for l in linhas])

    def test_prod_com_a_fixture_recusa_arrancar(self) -> None:
        with mock.patch.object(arranque.registo, "directorio_do_registo") as depois:
            codigo, correu, linhas = self._arrancar({**PROD, SINTETICOS: str(FIXTURE)})
        self.assertEqual((codigo, correu), (2, False))
        depois.assert_not_called()
        self.assertIn(
            "kamba_golive_sintetico_em_prod:ConfiguracaoDeProdInvalida",
            [l.get("error_code") for l in linhas],
        )

    def test_um_ficheiro_ilegivel_recusa_arrancar_em_staging(self) -> None:
        codigo, correu, linhas = self._arrancar({**STAGING, SINTETICOS: str(FIXTURE) + ".nao"})
        self.assertEqual((codigo, correu), (2, False))
        self.assertIn(
            "kamba_golive_sintetico_invalida:ConfiguracaoSinteticaInvalida",
            [l.get("error_code") for l in linhas],
        )

    def test_sem_a_variavel_prod_arranca_como_hoje(self) -> None:
        codigo, correu, linhas = self._arrancar(PROD)
        self.assertEqual((codigo, correu), (0, True), self.saida.getvalue()[-2000:])
        self.assertNotIn("golive_sintetico_carregado", [l.get("outcome") for l in linhas])


if __name__ == "__main__":
    unittest.main()
