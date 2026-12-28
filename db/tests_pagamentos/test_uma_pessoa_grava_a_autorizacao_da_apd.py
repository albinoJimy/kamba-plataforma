"""Duas pessoas gravam a autorizacao da APD para um fornecedor (KAM-558, revisao `0198`): a consola, as recusas, os papeis, a descida.

O que a autorizacao faz a porta le-se aqui pela `PortaSobreDestinos` verdadeira, com o papel do AGR; numa loja inteira, no
`tests_integracao/test_loja_nova.py`.

**O nome conta**, pela razao do `test_um_so_portao.py`: corre depois dele.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import ligacao
from kamba_core.destinos.dbapi import leitor
from kamba_core.destinos.porta import FINALIDADES, PortaSobreDestinos
from tests.base import alembic_ok
from tests.portao import bg, na_consola
from tests_pagamentos.base import ComLedger

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_autorizacao_da_apd.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)

REF, FICHEIRO, DATA, CONTRATO = "APD/2027/0031", "ab" * 32, "2026-12-01", "contrato 2026-11"
CONVERSA = "propor-autorizacao fornecedor-558 US conversa"
RESPOSTAS = (REF, FICHEIRO, DATA, CONTRATO, "sim", "sim", "sim")
LOJA = "00000000-0000-0000-0000-000000000558"


class TestAutorizacaoDaApd(ComLedger):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self._limpar)
        self._limpar()

    def _limpar(self) -> None:
        self.semente.execute("DELETE FROM platform.destination_authorization")
        self.semente.execute("DELETE FROM platform.tenant_destinations WHERE provider = 'fornecedor-558'")

    def linhas(self) -> list[tuple]:
        self.semente.execute("SELECT tenant_id, country, purpose, status, apd_ref, contrato_ref, retencao_zero, sem_treino "
                             "FROM platform.tenant_destinations WHERE provider = 'fornecedor-558'")
        return [tuple(linha) for linha in self.semente.fetchall()]

    def propor(self, *respostas: str, comando: str = CONVERSA, quem: str = "armindo") -> str:
        return na_consola(quem, comando, *(respostas or RESPOSTAS))[1]

    def id_da_lista(self) -> str:
        """O da ultima."""
        return re.findall(r"^(\S{36})  (?:EM VIGOR|FALTA OUTRA PESSOA)", na_consola("beatriz", "autorizacoes")[1], re.M)[-1]

    def confirmar(self, quem: str = "beatriz", ref: str = REF, ficheiro: str = FICHEIRO) -> str:
        return na_consola(quem, "autorizacoes", f"confirmar-autorizacao {self.id_da_lista()}", ref, ficheiro)[1]

    def chamada(self) -> int:
        """Uma chamada ao fornecedor, agora. O registo dela nao se apaga: conta-se pelo id."""
        self.semente.execute(
            "INSERT INTO dat.llm_call_log (ts, tenant_id, trace_id, vertical, no_grafo, papel, graph_version, modelo, fornecedor, "
            "tokens_in, tokens_out, tokens_cache, custo_usd, latencia_ms, resultado) VALUES (clock_timestamp(), %s, gen_random_uuid(), "
            "'vendedor', 'no_de_teste', 'chat', '1.0.0', 'modelo-de-teste', 'fornecedor-558', 0, 0, 0, NULL, 1, 'ok') RETURNING id", (LOJA,))
        return self.semente.fetchone()[0]

    def porta(self) -> bool:
        """O que a porta responde a uma loja qualquer, sem o que ja sabia."""
        return PortaSobreDestinos(leitor(lambda: ligacao.ligar("app"))).decidir(LOJA, "fornecedor-558", "conversa").autorizado

    def test_so_vale_com_a_segunda_pessoa_e_vale_para_todas_as_lojas(self) -> None:
        self.assertIn("ficou proposta, e nada mudou", self.propor())
        self.assertEqual((self.linhas(), self.porta()), ([], False))
        lista = na_consola("beatriz", "autorizacoes")[1]
        for dito in ("FALTA OUTRA PESSOA", "fornecedor-558 em US, para ler e responder as mensagens dos clientes, em todas as lojas",
                     REF, DATA, "nao guarda nem treina", CONTRATO, "propos armindo",
                     "nenhum fornecedor com autorizacao para classificacao_de_catalogo", "nenhuma loja nova abre sem ela"):
            self.assertIn(dito, lista)
        self.assertNotIn(FICHEIRO, lista, "quem confirma tira o resumo do ficheiro dele, e nao da lista")
        self.assertIn("em vigor para todas as lojas", self.confirmar())
        self.assertEqual(self.linhas(), [(None, "US", "conversa", "autorizado", REF, CONTRATO, True, True)])
        self.assertTrue(self.porta())
        self.assertIn("confirmou beatriz", na_consola("armindo", "autorizacoes")[1])
        self.assertIn("ja ha uma autorizacao em vigor", self.propor())

    def test_a_segunda_pessoa_e_outra_e_tem_o_mesmo_documento(self) -> None:
        self.propor()
        self.assertIn("foi esta chave que a propos", self.confirmar(quem="armindo"))
        self.assertIn("a referencia ou o ficheiro nao sao", self.confirmar(ref="APD/2027/0032"))
        self.assertIn("a referencia ou o ficheiro nao sao", self.confirmar(ficheiro="cd" * 32))
        self.assertIn("so se confirma o que se viu", na_consola(
            "beatriz", f"confirmar-autorizacao {self.id_da_lista()}", REF, FICHEIRO)[1].lower())
        self.assertIn("ja ha uma proposta igual", self.propor(quem="beatriz"))
        self.assertEqual(self.linhas(), [])

    def test_sem_documento_ou_sem_garantias_nao_se_propoe(self) -> None:
        casos = (
            ("", FICHEIRO, DATA, CONTRATO, "sim", "sim", "sim"), ("sem", FICHEIRO, DATA, CONTRATO, "sim", "sim", "sim"),
            (REF, "", DATA, CONTRATO, "sim", "sim", "sim"), (REF, "nao tenho", DATA, CONTRATO, "sim", "sim", "sim"),
            (REF, FICHEIRO, "", CONTRATO, "sim", "sim", "sim"), (REF, FICHEIRO, "2099-01-01", CONTRATO, "sim", "sim", "sim"),
            (REF, FICHEIRO, "2026-13-01", CONTRATO, "sim", "sim", "sim"), (REF, FICHEIRO, DATA, "", "sim", "sim", "sim"),
            (REF, FICHEIRO, DATA, CONTRATO, "nao", "sim", "sim"), (REF, FICHEIRO, DATA, CONTRATO, "sim", "", "sim"), (REF, FICHEIRO, DATA, CONTRATO, "sim", "sim", "talvez"),
        )
        for respostas in casos:
            with self.subTest(respostas=respostas):
                self.assertIn("Nada mudou", self.propor(*respostas))
        for comando in ("propor-autorizacao fornecedor-558 US", "propor-autorizacao fornecedor-558 USA conversa",
                        "propor-autorizacao fornecedor-558 US tudo"):
            with self.subTest(comando=comando):
                self.assertIn("Nada mudou", self.propor(comando=comando))
        self.semente.execute("SELECT count(*) FROM platform.destination_authorization")
        self.assertEqual(self.semente.fetchone()[0], 0)

    def test_a_base_recusa_o_que_a_consola_nao_deixa_passar(self) -> None:
        def pela_base(data: str = DATA, retencao: bool = True, treino: bool = True) -> str:
            conexao = ligacao.ligar("breakglass")
            try:
                cursor = conexao.cursor()
                cursor.execute("SELECT platform.autorizacao_propor('fornecedor-558', 'US', 'conversa', %s, %s::date, decode(%s, 'hex'), "
                               "%s, %s, %s, true, 'armindo')", (REF, data, FICHEIRO, CONTRATO, retencao, treino))
                return cursor.fetchone()[0]
            finally:
                conexao.close()

        self.assertEqual(pela_base(retencao=False), "autorizacao_sem_garantias")
        self.assertEqual(pela_base(treino=False), "autorizacao_sem_garantias")
        self.assertEqual(pela_base(data="2099-01-01"), "autorizacao_sem_data")

    def test_retirar_vale_para_todas_e_pode_voltar_a_autorizar_se(self) -> None:
        self.propor()
        self.confirmar()
        dito = na_consola("carla", f"retirar-autorizacao {self.id_da_lista()}", "suspensa em 2026-12-28 10h")[1]
        self.assertIn("retirada: dentro de um minuto", dito)
        self.assertEqual((self.linhas()[0][3], self.porta()), ("revogado", False))
        self.propor()
        self.confirmar()
        self.assertEqual((self.linhas()[0][3], self.porta()), ("autorizado", True))
        self.semente.execute("SELECT estado, retirada_por, retirada_nota FROM platform.destination_authorization ORDER BY proposta_em")
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [("retirada", "carla", "suspensa em 2026-12-28 10h"), ("em_vigor", None, None)])

    def test_um_pais_retirado_fecha_os_outros_ate_duas_pessoas_dizerem_que_ja_nao_conta(self) -> None:
        """A porta exige todos os paises: a chamada nao escolhe de onde o fornecedor a serve."""
        noutro = RESPOSTAS[:-1] + ("nao",)
        self.propor(comando="propor-autorizacao fornecedor-558 IE conversa")
        self.confirmar()
        self.propor(*noutro)
        self.confirmar()
        self.assertTrue(self.porta())
        [irlanda] = re.findall(r"^(\S{36})  EM VIGOR  fornecedor-558 em IE", na_consola("beatriz", "autorizacoes")[1], re.M)
        na_consola("carla", f"retirar-autorizacao {irlanda}", "mudou de pais")
        self.assertFalse(self.porta())
        self.assertIn("MAS NADA SAI para este fornecedor: falta autorizacao em IE", na_consola("beatriz", "autorizacoes")[1])
        # Outra vez a dizer que nao e so ali: fica registada, e a consola nao diz que abriu.
        na_consola("carla", f"retirar-autorizacao {self.id_da_lista()}", "documento novo")
        self.propor(*noutro)
        self.assertIn("continua FECHADO", self.confirmar())
        self.assertFalse(self.porta())
        na_consola("carla", f"retirar-autorizacao {self.id_da_lista()}", "documento novo")
        self.propor()
        self.assertIn("so trata estes dados neste pais", na_consola("beatriz", "autorizacoes")[1])
        self.assertIn("em vigor para todas as lojas", self.confirmar())
        self.assertTrue(self.porta())

    def test_um_pais_negado_nao_sai_por_uma_pessoa_dizer_que_nao_conta(self) -> None:
        self.semente.execute("INSERT INTO platform.tenant_destinations (provider, country, purpose, status, retencao_zero, sem_treino) "
                             "VALUES ('fornecedor-558', 'IE', 'conversa', 'negado', false, false)")
        self.propor()
        self.assertIn("continua FECHADO", self.confirmar())
        self.assertFalse(self.porta())

    def test_renovar_nao_faz_das_chamadas_antigas_violacoes(self) -> None:
        def violacoes() -> list[int]:
            self.semente.execute("SELECT id FROM platform.v_transfer_audit WHERE id IN (%s, %s)", (antiga, do_meio))
            return [linha[0] for linha in self.semente.fetchall()]

        self.propor()
        self.confirmar()
        antiga = self.chamada()
        na_consola("carla", f"retirar-autorizacao {self.id_da_lista()}", "documento novo")
        do_meio = self.chamada()
        self.assertEqual(violacoes(), [do_meio], "so a do meio saiu sem autorizacao")
        self.propor()
        self.confirmar()
        self.assertEqual(violacoes(), [do_meio])

    def test_o_que_ninguem_registou_aqui_ve_se_e_retira_se(self) -> None:
        self.semente.execute("INSERT INTO platform.tenant_destinations (provider, country, purpose, status, apd_ref, contrato_ref, "
                             "retencao_zero, sem_treino, autorizado_em) VALUES ('fornecedor-558', 'US', 'conversa', 'autorizado', %s, %s, "
                             "true, true, now())", (REF, CONTRATO))
        self.assertIn("EM VIGOR, SEM REGISTO", na_consola("beatriz", "autorizacoes")[1])
        self.assertIn("retirada: dentro", na_consola("carla", f"retirar-autorizacao {self.id_da_lista()}", "ninguem a registou")[1])
        self.assertFalse(self.porta())

    def test_desistir_de_uma_proposta(self) -> None:
        self.propor()
        proposta = self.id_da_lista()
        self.assertIn("deixou de esperar", na_consola("armindo", f"retirar-autorizacao {proposta}", "era outro pais")[1])
        self.assertIn("ja nao espera por isto", na_consola("armindo", f"retirar-autorizacao {proposta}", "outra vez")[1])
        self.assertEqual(self.linhas(), [])

    def test_a_decisao_propria_de_uma_loja_continua_a_mandar(self) -> None:
        self.propor()
        self.confirmar()
        self.semente.execute("INSERT INTO platform.tenant_destinations (tenant_id, provider, country, purpose, status, retencao_zero, "
                             "sem_treino) VALUES (%s, 'fornecedor-558', 'US', 'conversa', 'negado', false, false)", (LOJA,))
        self.assertFalse(self.porta())

    def test_duas_confirmacoes_ao_mesmo_tempo_valem_uma(self) -> None:
        self.propor()
        ditos: list[str] = []
        pessoas = [threading.Thread(target=lambda q=q: ditos.append(self.confirmar(quem=q))) for q in ("beatriz", "carla")]
        for pessoa in pessoas:
            pessoa.start()
        for pessoa in pessoas:
            pessoa.join(30)
        self.assertEqual(sum("em vigor para todas" in d for d in ditos), 1, ditos)
        self.assertEqual(len(self.linhas()), 1)

    def test_nenhum_servico_grava_e_ninguem_escreve_por_fora(self) -> None:
        for papel in ("app", "batch", "identity"):
            with self.subTest(papel=papel):
                conexao = ligacao.ligar(papel)
                try:
                    with self.assertRaisesRegex(Exception, "42501|permission denied"):
                        conexao.cursor().execute("SELECT platform.autorizacoes_ler()")
                finally:
                    conexao.close()
        # A variavel que as funcoes ligam nao da nada a quem nao e o dono delas.
        conexao = ligacao.ligar("app")
        try:
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.escrita_destinos', 'on', false)")
            with self.assertRaisesRegex(Exception, "42501|permission denied"):
                cursor.execute("UPDATE platform.tenant_destinations SET status = 'negado'")
        finally:
            conexao.close()

    def test_o_dono_das_funcoes_so_escreve_linhas_de_todas_as_lojas(self) -> None:
        inserir = ("INSERT INTO platform.tenant_destinations (tenant_id, provider, country, purpose, status, retencao_zero, sem_treino) "
                   "VALUES (%s, 'fornecedor-558', 'US', 'conversa', 'negado', false, false)")
        for variavel, loja, passa in (("on", None, True), ("off", None, False), ("on", LOJA, False)):
            with self.subTest(variavel=variavel, loja=loja):
                conexao = ligacao.ligar("migrator")
                try:
                    cursor = conexao.cursor()
                    cursor.execute("SELECT set_config('app.escrita_destinos', %s, false)", (variavel,))
                    if passa:
                        cursor.execute(inserir, (loja,))
                    else:
                        with self.assertRaisesRegex(Exception, "42501|row-level security"):
                            cursor.execute(inserir, (loja,))
                finally:
                    conexao.close()

    def test_a_consola_conhece_as_finalidades_da_porta(self) -> None:
        self.assertEqual(sorted(bg.FINALIDADES), sorted(FINALIDADES))

    def test_a_descida_deixa_o_que_vale_e_depois_ve_se_e_retira_se(self) -> None:
        self.propor()
        self.confirmar()
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.assertEqual(self.linhas()[0][3], "autorizado")
        alembic_ok("upgrade", "head")
        self.assertIn("EM VIGOR, SEM REGISTO", na_consola("beatriz", "autorizacoes")[1])
        self.assertIn("retirada: dentro", na_consola("carla", f"retirar-autorizacao {self.id_da_lista()}", "sem registo")[1])
