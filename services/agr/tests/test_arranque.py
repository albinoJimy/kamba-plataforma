"""O arranque do AGR escreve pelo *logger*, e so por ele (KAM-068).

A revisao adversarial tirou o `log_config=None` do `uvicorn.run`, trocou o
`log.excepcao` por um `SystemExit(str(exc))` e deixou de chamar `instalar` — e
nenhum teste deu por isso (`docs/analises/ANALISE-11`, A10). Aqui corre-se
`main()` com o `uvicorn.run` substituido, e confere-se o que ele recebe e o que
o processo escreve.

**O que o KAM-025 acrescentou a este ficheiro**, e porque e que as duas
asserções originais mudaram de forma: o arranque passou a ter duas guardas do
ADR-002 antes de tudo (criterios 7 e 8) e a exigir o segredo da API interna. As
linhas de registo deixaram de ser so `service_started`, e a bateria segue-as em
vez de fixar uma lista literal que ja nao e verdade. O que **nao** mudou e o que
estes testes existem para proteger: `log_config=None`, `access_log=False`, e
nenhum valor de ambiente a aparecer no registo.
"""

from __future__ import annotations

import io
import json
import logging
import asyncio
import os
import pathlib
import sys
import threading
import unittest
import warnings
from unittest import mock

from apoio import CREDENCIAL
from kamba_agr import __main__ as arranque

#: A raiz do repositorio, para o `KAMBA_LLM_DIR` apontar para o `llm/` real.
_RAIZ_DO_REPOSITORIO = pathlib.Path(__file__).resolve().parents[3]
from kamba_core.logger.ponte import PonteLogging

#: O ambiente minimo com que o AGR arranca depois do KAM-025.
AMBIENTE_BASE = {
    "PORT": "8123",
    "HOST": "127.0.0.1",
    "KAMBA_ENV": "dev",
    # O nome e `KAMBA_SECRET_` + o `id` do inventario em maiusculas (ADR-L002).
    "KAMBA_SECRET_AGR_INTERNAL_TOKEN": CREDENCIAL,
    # KAM-178: o AGR **apresenta** a credencial da API interna do COM, e ela e
    # obrigatoria ao arranque nos tres ambientes (`ops/secrets-inventory.yaml`).
    # **Nao e o `agr_internal_token`**: uma credencial por servico.
    "KAMBA_SECRET_COM_INTERNAL_TOKEN": CREDENCIAL,
    # KAM-030: a pasta com `aliases.yaml` e `precos.yaml`. **Explicita e nao a
    # omissao relativa**, porque a omissao (`"llm"`) depende do directorio de
    # onde a *suite* corre, e uma bateria que passa ou falha pelo `cwd` nao
    # mede nada.
    "KAMBA_LLM_DIR": str(_RAIZ_DO_REPOSITORIO / "llm"),
}


class TestArranque(unittest.TestCase):
    def setUp(self) -> None:
        raiz = logging.getLogger()
        antes = (
            list(raiz.handlers),
            raiz.level,
            sys.excepthook,
            threading.excepthook,
            sys.unraisablehook,
            warnings.showwarning,
        )

        def repor() -> None:
            logging.captureWarnings(False)
            for manipulador in list(raiz.handlers):
                raiz.removeHandler(manipulador)
            for manipulador in antes[0]:
                raiz.addHandler(manipulador)
            raiz.setLevel(antes[1])
            sys.excepthook, threading.excepthook, sys.unraisablehook = antes[2:5]
            warnings.showwarning = antes[5]

        self.addCleanup(repor)
        self.saida, self.erros = io.StringIO(), io.StringIO()

    def _correr(
        self,
        ambiente: dict[str, str],
        ligar_checkpoint: object | None = None,
        confirmar_auditoria: object | None = None,
        confirmar_llm: object | None = None,
    ) -> tuple[int, mock.Mock]:
        # **A ligacao do checkpointer e dupla por omissao** (KAM-026). A guarda
        # do criterio 3 abre-a no arranque, e nenhum ensaio desta bateria tem
        # base de dados: sem o duplo, todos passavam a medir «nao ha Postgres»
        # em vez do que dizem medir. Quem quer medir a guarda passa um
        # `ligar_checkpoint` que levanta.
        with (
            mock.patch.dict(os.environ, ambiente),
            mock.patch("sys.stdout", self.saida),
            mock.patch("sys.stderr", self.erros),
            mock.patch.object(arranque.uvicorn, "run") as correr,
            mock.patch.object(
                arranque,
                "ligar_para_checkpoint",
                ligar_checkpoint or (lambda: mock.Mock()),
            ),
            # **A guarda da auditoria de tools e dupla pela mesma razao**
            # (KAM-028). Ela abre uma ligacao e pergunta a base se o papel tem
            # `INSERT` nas dezoito colunas de `tool_audit`; sem base de dados,
            # todos os ensaios desta bateria passavam a devolver o codigo **6**.
            # Quem quer medir essa guarda passa um `confirmar_auditoria` que
            # levanta.
            mock.patch.object(arranque, "ligar_para_tools", lambda: mock.Mock()),
            mock.patch.object(
                arranque.tls_auditoria,
                "confirmar",
                confirmar_auditoria or (lambda _ligacao: None),
            ),
            # **A guarda do gateway de LLM e dupla pela mesma razao** (KAM-030).
            # Ela abre uma ligacao e pergunta a base se o papel tem `INSERT` nas
            # catorze colunas de `dat.llm_call_log`; sem base de dados, todos os
            # ensaios desta bateria passavam a devolver o codigo **7**. Quem
            # quer medir essa guarda passa um `confirmar_llm` que levanta.
            #
            # Os **ficheiros** de `llm/` nao se duplicam: sao os do repositorio,
            # pelo `KAMBA_LLM_DIR` do `AMBIENTE_BASE`, e e deliberado — assim o
            # arranque destes ensaios falha se alguem quebrar o
            # `llm/aliases.yaml` ou o `llm/precos.yaml` de verdade, que e mais do
            # que um duplo diria.
            mock.patch.object(arranque, "ligar_para_llm", lambda: mock.Mock()),
            mock.patch.object(
                arranque.llm_registo,
                "confirmar",
                confirmar_llm or (lambda _ligacao: None),
            ),
        ):
            os.environ.pop("KAMBA_LOG_ESTRITO", None)
            codigo = arranque.main()
            # O que uma biblioteca escrever a partir daqui passa pela ponte.
            logging.getLogger("uvicorn.error").info("Uvicorn running on %s", "http://0.0.0.0:8000")
        return codigo, correr

    def linhas(self) -> list[dict]:
        return [json.loads(linha) for linha in self.saida.getvalue().splitlines()]

    def erro(self) -> dict:
        """A linha de nivel `error`, procurada e nao contada pela posicao.

        A ultima linha e **sempre** a `log_biblioteca` que o `_correr` provoca
        de proposito, para confirmar que a ponte esta instalada. Fixar `[-1]`
        fazia estes dois testes afirmar sobre ela.
        """
        erros = [l for l in self.linhas() if l["level"] == "error"]
        self.assertEqual(len(erros), 1, self.saida.getvalue())
        return erros[0]

    def test_arranca_pelo_logger_e_cala_o_registo_proprio_do_uvicorn(self) -> None:
        codigo, correr = self._correr(AMBIENTE_BASE)
        self.assertEqual(codigo, 0)
        correr.assert_called_once()
        argumentos = correr.call_args.kwargs
        # Sem isto o uvicorn instalava os seus manipuladores e escrevia texto livre.
        self.assertIn("log_config", argumentos)
        self.assertIsNone(argumentos["log_config"])
        self.assertIs(argumentos["access_log"], False)
        self.assertEqual((argumentos["host"], argumentos["port"]), ("127.0.0.1", 8123))

        raiz = logging.getLogger()
        self.assertEqual([type(m) for m in raiz.handlers], [PonteLogging])
        linhas = self.linhas()
        self.assertTrue(all(l["svc"] == "agr" for l in linhas))
        desfechos = [l["outcome"] for l in linhas]
        self.assertIn("service_started", desfechos)
        self.assertEqual(desfechos[-1], "log_biblioteca")
        self.assertEqual(self.erros.getvalue(), "")
        self.assertNotIn("8123", self.saida.getvalue())
        self.assertNotIn("0.0.0.0", self.saida.getvalue())

    def test_a_credencial_nunca_aparece_no_registo(self) -> None:
        # O segredo passa pelo arranque. Se alguma linha o repetisse, a
        # *allowlist* do `docs/tecnica/08` §7.3 nao o impedia: `outcome` e
        # `error_code` aceitam identificadores, e um segredo pode ter a forma de
        # um. O que impede e nao escrever.
        self._correr(AMBIENTE_BASE)
        self.assertNotIn(CREDENCIAL, self.saida.getvalue())
        self.assertNotIn("agr_internal_token", self.saida.getvalue())

    def test_uma_porta_invalida_sai_pelo_codigo_e_nunca_pelo_valor(self) -> None:
        codigo, correr = self._correr({**AMBIENTE_BASE, "PORT": "abc923456789"})
        self.assertEqual(codigo, 2)
        correr.assert_not_called()
        self.assertEqual(self.erros.getvalue(), "")
        self.assertNotIn("923456789", self.saida.getvalue())
        self.assertEqual(self.erro()["error_code"], "arranque_invalido:ValueError")

    def test_sem_o_segredo_da_api_o_arranque_recusa(self) -> None:
        ambiente = {k: v for k, v in AMBIENTE_BASE.items()}
        del ambiente["KAMBA_SECRET_AGR_INTERNAL_TOKEN"]
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KAMBA_SECRET_AGR_INTERNAL_TOKEN", None)
            codigo, correr = self._correr(ambiente)
        self.assertEqual(codigo, 2)
        correr.assert_not_called()
        self.assertEqual(self.erro()["error_code"].split(":")[0], "cofre_indisponivel")

    def test_sem_o_segredo_do_com_o_arranque_recusa(self) -> None:
        """KAM-178: o AGR apresenta a credencial do COM, logo nao arranca sem ela.

        **E a mesma regra do `agr_internal_token` e nao uma nova**: o inventario
        poe o `com_internal_token` em `obrigatorio_em: [dev, staging, prod]` com
        dois consumidores — o COM verifica, o AGR apresenta —, e a razao e a que
        aquela entrada escreve: uma rota que corre sem credencial em `dev` e uma
        rota que alguem esquece de proteger em `prod`.
        """
        ambiente = {k: v for k, v in AMBIENTE_BASE.items()}
        del ambiente["KAMBA_SECRET_COM_INTERNAL_TOKEN"]
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KAMBA_SECRET_COM_INTERNAL_TOKEN", None)
            codigo, correr = self._correr(ambiente)
        self.assertEqual(codigo, 2)
        correr.assert_not_called()
        self.assertEqual(self.erro()["error_code"].split(":")[0], "cofre_indisponivel")
        # E o valor nunca sai, como no caso do segredo do AGR.
        self.assertNotIn(CREDENCIAL, self.saida.getvalue())
        self.assertNotIn("com_internal_token", self.saida.getvalue())

    def test_com_o_pagamento_no_painel_a_credencial_do_painel_e_obrigatoria(self) -> None:
        """KAM-507: sem ela o dono levava 401 em silencio, com a flag ligada e tudo verde."""
        nome = "KAMBA_SECRET_AGR_PAINEL_TOKEN"
        casos = [
            (variavel, *caso)
            for variavel in ("KAMBA_CONFIRMAR_NO_PAINEL", "KAMBA_ASSISTENTE_NO_PAINEL")  # a segunda e do KAM-526
            for caso in (("ligada", None, 2), ("ligada", CREDENCIAL, 0), ("", None, 0))
        ]
        for variavel, flag, credencial, esperado in casos:
            with self.subTest(variavel, flag=flag, com_credencial=credencial is not None), mock.patch.dict(os.environ):
                os.environ.pop(nome, None)
                extra = {variavel: flag} | ({nome: credencial} if credencial else {})
                codigo, correr = self._correr(AMBIENTE_BASE | extra)
                self.assertEqual(codigo, esperado)
                self.assertEqual(correr.called, esperado == 0)
        self.assertNotIn(CREDENCIAL, self.saida.getvalue())

    def test_sem_checkpointer_o_arranque_recusa(self) -> None:
        """O criterio 3 do KAM-026, e o codigo de saida e proprio."""

        def nao_liga() -> object:
            raise RuntimeError("sem base")

        codigo, correr = self._correr(AMBIENTE_BASE, nao_liga)
        self.assertEqual(codigo, arranque.SAIDA_SEM_CHECKPOINTER)
        correr.assert_not_called()
        self.assertEqual(
            self.erro()["error_code"].split(":")[0], "checkpointer_indisponivel"
        )

    def test_o_encerramento_fecha_as_duas_tomadas(self) -> None:
        """O `ao_encerrar` corre no `lifespan` do `create_app`, e **espera**.

        A primeira versao do `_fechar_as_tomadas` devolvia uma funcao
        **sincrona**: o `create_app` declara `Awaitable[None]` e faz
        `await ao_encerrar()`, e o `TrancaDeConversas.fechar` e `async def`. O
        resultado era `lifespan.shutdown.failed`, um `TypeError`, e — o que
        importa — a ligacao da tranca a **nao fechar**, que e o modo de falha
        que esta funcao existe para evitar. Achado da revisao adversarial, e
        este ensaio liga-a ao `create_app` real porque os outros desta bateria
        substituem o `uvicorn.run` e nunca correm o `lifespan`.
        """
        fechadas = []

        class TrancasFalsas:
            async def fechar(self) -> None:
                fechadas.append("trancas")

        class CheckpointerFalso:
            def fechar(self) -> None:
                fechadas.append("checkpointer")

        ao_encerrar = arranque._fechar_as_tomadas(TrancasFalsas(), CheckpointerFalso())
        asyncio.run(ao_encerrar())
        # Pela ordem: as trancas primeiro, a gravacao depois.
        self.assertEqual(fechadas, ["trancas", "checkpointer"])

    def test_sem_auditoria_de_tools_o_agr_nao_arranca(self) -> None:
        """KAM-028, critero 5: a guarda do passo 7, medida no `main()` real.

        O que importa nao e o `confirmar` levantar — isso esta medido contra a
        base em `db/tests_agr/test_tool_audit.py` — e o processo **sair**, com o
        codigo proprio e **sem abrir porta nenhuma**. Um AGR que aceitasse
        pedidos e so descobrisse no passo 7 que nao consegue registar corria
        tools `money` sem registo, que e o oposto do ADR-015.
        """
        from kamba_agr.tls.auditoria import AuditoriaIndisponivelError

        def recusa(_ligacao):
            raise AuditoriaIndisponivelError("sem INSERT em tool_audit")

        codigo, correr = self._correr(AMBIENTE_BASE, confirmar_auditoria=recusa)
        self.assertEqual(codigo, arranque.SAIDA_SEM_AUDITORIA)
        self.assertEqual(codigo, 6)
        correr.assert_not_called()
        # O `log.excepcao` escreve `error_code` e nao `outcome`, e compoe-no com
        # a classe da excepcao: e o unico campo da *allowlist* de
        # `docs/tecnica/08` §7.3 onde um identificador deste cabe.
        self.assertIn("auditoria_de_tools_indisponivel", self.erro()["error_code"])

    def test_a_guarda_da_auditoria_corre_depois_da_do_checkpointer(self) -> None:
        """A ordem e a do custo: a mais barata primeiro.

        As duas guardas abrem uma ligacao. A do *checkpointer* corre antes
        porque a falta dela e mais comum (e uma palavra-passe de um papel
        proprio, KAM-026) e porque o codigo **4** e mais antigo; se as duas
        falharem, o painel mostra a primeira. Mede-se pelo codigo que sai
        quando ambas recusam.
        """
        from kamba_agr.tls.auditoria import AuditoriaIndisponivelError

        def recusa(_ligacao):
            raise AuditoriaIndisponivelError("sem INSERT em tool_audit")

        def sem_checkpointer():
            raise RuntimeError("sem checkpointer")

        codigo, correr = self._correr(
            AMBIENTE_BASE,
            ligar_checkpoint=sem_checkpointer,
            confirmar_auditoria=recusa,
        )
        self.assertEqual(codigo, arranque.SAIDA_SEM_CHECKPOINTER)
        correr.assert_not_called()

    def test_um_ambiente_desconhecido_recusa_em_vez_de_cair_em_dev(self) -> None:
        # A licao do `chaves.ts` do KAM-008: um `KAMBA_ENV=producao` a servir
        # segredos de `dev` e pior do que nao arrancar.
        codigo, correr = self._correr({**AMBIENTE_BASE, "KAMBA_ENV": "producao"})
        self.assertEqual(codigo, 2)
        correr.assert_not_called()


class TestRegistoNoArranque(unittest.TestCase):
    """KAM-027, criterio 1: um registo invalido **falha o arranque**.

    Integracao do bloco («arranque do AGR com registo invalido»), e mede-se no
    `main()` real: o que importa nao e o `carregar` levantar — isso ja esta
    medido em `test_registo.py` — e o processo **sair**, com o codigo proprio e
    sem abrir porta nenhuma.
    """

    def _correr(self, ambiente: dict[str, str]):
        # A ligacao do checkpointer e dupla, pela razao do `TestArranque`: nenhum
        # ensaio desta bateria tem base de dados, e sem o duplo todos mediriam
        # «nao ha Postgres» (codigo 4) em vez do que dizem medir. A guarda da
        # auditoria de tools (KAM-028) e dupla pela mesma razao — sem ela todos
        # mediriam «nao ha Postgres» com o codigo **6** —, e a do gateway de LLM
        # (KAM-030) com o codigo **7**.
        saida = io.StringIO()
        with (
            mock.patch.dict(os.environ, {**AMBIENTE_BASE, **ambiente}),
            mock.patch("sys.stdout", saida),
            mock.patch.object(arranque.uvicorn, "run") as correr,
            mock.patch.object(arranque, "ligar_para_checkpoint", lambda: mock.Mock()),
            mock.patch.object(arranque, "ligar_para_tools", lambda: mock.Mock()),
            mock.patch.object(arranque.tls_auditoria, "confirmar", lambda _l: None),
            mock.patch.object(arranque, "ligar_para_llm", lambda: mock.Mock()),
            mock.patch.object(arranque.llm_registo, "confirmar", lambda _l: None),
        ):
            os.environ.pop("KAMBA_LOG_ESTRITO", None)
            codigo = arranque.main()
        return codigo, correr, saida.getvalue()

    def test_um_directorio_de_registo_que_nao_existe_sai_com_5(self) -> None:
        codigo, correr, registado = self._correr({"KAMBA_REGISTRY_DIR": "nao_existe_mesmo"})
        self.assertEqual(codigo, arranque.SAIDA_REGISTO_INVALIDO)
        self.assertEqual(codigo, 5)
        correr.assert_not_called()
        self.assertIn("registo_invalido", registado)

    def test_um_ficheiro_invalido_sai_com_5(self) -> None:
        import tempfile
        from pathlib import Path

        pasta = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (pasta / "mau.yaml").write_text("id: vendedor\nversion: nao-e-semver\n", encoding="utf-8")
        codigo, correr, _ = self._correr({"KAMBA_REGISTRY_DIR": str(pasta)})
        self.assertEqual(codigo, arranque.SAIDA_REGISTO_INVALIDO)
        correr.assert_not_called()

    def test_os_seis_codigos_de_saida_sao_distintos(self) -> None:
        """Num painel, «o AGR nao arranca» sem dizer porque nao se diagnostica.

        Eram quatro; o KAM-028 acrescentou o **6** (sem auditoria de tools) e o
        KAM-030 o **7** (sem gateway de LLM), e cada um manda olhar para um
        sitio diferente: o `.env`, a imagem, o cofre da base, `registry/`, a
        revisao `0021` com os seus `GRANT`, e `llm/` com a revisao `0023`.
        """
        codigos = (
            2,
            arranque.SAIDA_GUARDA_ADR002,
            arranque.SAIDA_SEM_CHECKPOINTER,
            arranque.SAIDA_REGISTO_INVALIDO,
            arranque.SAIDA_SEM_AUDITORIA,
            arranque.SAIDA_SEM_GATEWAY_LLM,
        )
        self.assertEqual(len(set(codigos)), 6)
        self.assertEqual(codigos, (2, 3, 4, 5, 6, 7))

    def test_o_registo_do_repositorio_deixa_o_agr_arrancar(self) -> None:
        """O positivo, e e o que impede este ticket de parar o servico: com o
        `registry/` real as tres validacoes adiadas sao **avisos**, e o processo
        chega ao `uvicorn.run`."""
        from pathlib import Path

        raiz = Path(arranque.__file__).resolve().parents[4]
        codigo, correr, registado = self._correr({"KAMBA_REGISTRY_DIR": str(raiz / "registry")})
        self.assertEqual(codigo, 0)
        correr.assert_called_once()
        self.assertIn("registo_validacao_adiada", registado)
        self.assertIn("service_started", registado)

    def test_cada_aviso_adiado_nomeia_o_seu_credor_no_registo(self) -> None:
        """Um `aviso` que nao aparece no registo de arranque e uma validacao
        adiada em silencio, que e o que o critero 8 existe para fechar.

        **E o `error_code` tem de la estar mesmo.** A primeira versao punha a
        prosa do problema naquele campo, e a *allowlist* de
        `docs/tecnica/08` §7.3 deixava-a cair sem dizer nada: as linhas sairam,
        sem o campo que as identificava. E por isso que este teste le a chave em
        vez de procurar texto na saida.
        """
        from pathlib import Path

        raiz = Path(arranque.__file__).resolve().parents[4]
        _, _, registado = self._correr({"KAMBA_REGISTRY_DIR": str(raiz / "registry")})
        codigos = {
            json.loads(linha)["error_code"]
            for linha in registado.splitlines()
            if linha.startswith("{") and '"registo_validacao_adiada"' in linha
        }
        self.assertEqual(
            sorted(codigos),
            # **Um e nao quatro**: a validacao (1) (`tools`) fechou com o
            # KAM-028 e a (3) (`grafo`) com o KAM-186 — o `registry/gates.yaml`
            # deixou de as nomear. Um `aviso` que sobrevivesse ao credor seria,
            # ele proprio, erro de arranque. O segundo codigo e o da persona do
            # dono (KAM-118), cujo golden espera pelo KAM-125.
            ["golden_kam_040", "golden_kam_125"],
        )


class TestGuardasDoAdr002(unittest.TestCase):
    """Criterios 7 e 8: a lista de bloqueio e a telemetria, em *runtime*."""

    def test_o_langgraph_api_importavel_impede_o_arranque(self) -> None:
        with (
            mock.patch.object(
                arranque.egresso,
                "exigir_biblioteca_mit",
                side_effect=arranque.egresso.ModuloProibidoError("langgraph_api"),
            ),
            mock.patch.object(arranque.uvicorn, "run") as correr,
            mock.patch("sys.stdout", io.StringIO()),
        ):
            codigo = arranque.main()
        self.assertEqual(codigo, arranque.SAIDA_GUARDA_ADR002)
        self.assertNotEqual(codigo, 0)
        correr.assert_not_called()

    def test_a_guarda_corre_antes_de_se_ler_variavel_nenhuma(self) -> None:
        # Com a porta invalida **e** o modulo proibido, o codigo e o da guarda:
        # ela corre primeiro. Uma guarda do ADR-002 que corresse depois da
        # configuracao era uma guarda que uma variavel errada desligava.
        with (
            mock.patch.object(
                arranque.egresso,
                "exigir_biblioteca_mit",
                side_effect=arranque.egresso.ModuloProibidoError("langgraph_api"),
            ),
            mock.patch.dict(os.environ, {"PORT": "nao-e-porta"}),
            mock.patch.object(arranque.uvicorn, "run"),
            mock.patch("sys.stdout", io.StringIO()),
        ):
            self.assertEqual(arranque.main(), arranque.SAIDA_GUARDA_ADR002)

    def test_uma_distribuicao_proibida_instalada_impede_o_arranque(self) -> None:
        """A segunda metade do criterio 7 do KAM-027: o SBOM do ambiente.

        E a guarda de cima passa — e isso e o ponto. O
        `langgraph-checkpoint-postgres` instala `langgraph.checkpoint.postgres`,
        que nenhum nome de `MODULOS_PROIBIDOS` encontraria: sao duas perguntas
        diferentes, e sem esta metade um `pip install` a mao num contentor punha
        LGPL em producao com a outra guarda a dizer que estava tudo bem.
        """
        with (
            mock.patch.object(
                arranque.egresso,
                "exigir_sbom_mit",
                side_effect=arranque.egresso.ModuloProibidoError("langgraph-checkpoint-postgres"),
            ),
            mock.patch.dict(os.environ, AMBIENTE_BASE),
            mock.patch.object(arranque.uvicorn, "run") as correr,
            mock.patch("sys.stdout", io.StringIO()),
        ):
            codigo = arranque.main()
        self.assertEqual(codigo, arranque.SAIDA_GUARDA_ADR002)
        correr.assert_not_called()

    def test_o_arranque_deixa_a_telemetria_desligada(self) -> None:
        ambiente = {**AMBIENTE_BASE, "LANGSMITH_TRACING": "true"}
        with (
            mock.patch.dict(os.environ, ambiente),
            mock.patch("sys.stdout", io.StringIO()),
            mock.patch.object(arranque.uvicorn, "run"),
        ):
            arranque.main()
            for variavel in arranque.egresso.VARIAVEIS_DE_TELEMETRIA:
                self.assertEqual(os.environ[variavel], "false")


if __name__ == "__main__":
    unittest.main()
