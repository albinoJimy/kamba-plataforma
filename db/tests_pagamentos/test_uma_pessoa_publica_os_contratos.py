"""Uma pessoa publica os textos dos contratos (KAM-546, revisao `0187`): a consola, as recusas, os papeis e a descida.

O que o lote le do repositorio e deixa na base mede-se em `packages/core-ts/tests_bd/contratos_propostos.bd.test.ts`.

**O nome conta**, pela razao do `test_um_so_portao.py`: corre depois dele.
"""

from __future__ import annotations

import hashlib
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ligacao
from tests import factories
from tests.base import alembic_ok
from tests.portao import na_base, na_consola
from tests_pagamentos.base import ComLedger

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_publicar_contratos.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)

PUBLICAR = "SELECT platform.contrato_publicar(%s, %s, %s::timestamptz, %s, %s, %s)"
PARECER = "parecer 12/2027"
LOJA_NENHUMA = "00000000-0000-0000-0000-000000000000"


def dia(daqui_a: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=daqui_a)).strftime("%Y-%m-%d")


def sha(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


class TestPublicarContratos(ComLedger):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self._limpar)
        self._limpar()

    def _limpar(self) -> None:
        # So o que este ensaio publicou: a frase de ensaio das sementes e de todos.
        self.semente.execute("DELETE FROM platform.contract_document WHERE publicado_por IS NOT NULL OR versao <> %s",
                             (factories.VERSAO_DE_ENSAIO,))
        self.semente.execute("DELETE FROM platform.contract_proposal")

    def propor(self, versao: str, texto: str = "Texto que o parecer viu.\n", tipo: str = "tos") -> str:
        """O que o lote faz ao arrancar, com o papel dele."""
        conexao = ligacao.ligar("batch")
        try:
            conexao.cursor().execute(
                "INSERT INTO platform.contract_proposal (tipo, versao, sha256, conteudo) VALUES (%s, %s, sha256(convert_to(%s, "
                "'UTF8')), %s) ON CONFLICT (tipo) DO UPDATE SET versao = excluded.versao, sha256 = excluded.sha256, "
                "conteudo = excluded.conteudo", (tipo, versao, texto, texto))
            conexao.commit()
        finally:
            conexao.close()
        return sha(texto)

    def publicar(self, resumo: str, ambiente: str = "prod", desde: str | None = None, tipo: str = "tos",
                 fundamento: str = PARECER, quem: str = "armindo") -> str:
        return na_base(LOJA_NENHUMA, PUBLICAR, tipo, resumo, desde, fundamento, quem, ambiente)

    def publicadas(self) -> list[tuple]:
        self.semente.execute(
            "SELECT versao, encode(sha256, 'hex'), publicado_por, fundamento, vigente_desde = publicado_em FROM platform.contract_document "
            "WHERE tipo = 'tos' AND publicado_por IS NOT NULL ORDER BY publicado_em, versao")
        return [tuple(linha) for linha in self.semente.fetchall()]

    def test_publicar_repetir_e_publicar_uma_versao_nova(self) -> None:
        primeiro = self.propor("1.0.0")
        codigo, dito = na_consola("armindo", "contratos", "ver-contrato tos", "publicar-contrato tos 1.0.0 ja", PARECER,
                                  "ver-contrato tos", "publicar-contrato tos 1.0.0 ja", PARECER)
        self.assertIn(f"tos  versao 1.0.0  os termos de servico\n    sha256 {primeiro}\n", dito)
        self.assertEqual(dito.count("Texto que o parecer viu."), 1, dito)
        self.assertIn("publicado, e ja vale", dito)
        # Ja nao ha nada por publicar; e repetir o comando nao grava outra vez.
        self.assertIn("este contrato ja esta publicado, ou nao ha outro texto dele.", dito)
        self.assertIn("este texto ja esta publicado, e nada mudou.", dito)
        self.assertEqual((codigo, self.publicadas()), (1, [("1.0.0", primeiro, "armindo", PARECER, True)]))
        segundo = self.propor("1.10.0", "Outro texto.\n")
        self.assertEqual(self.publicar(segundo, quem="beatriz", fundamento="parecer 13/2027"), "contrato_publicado")
        self.assertEqual(self.publicadas()[1], ("1.10.0", segundo, "beatriz", "parecer 13/2027", True))
        # A 1.9.0 e mais velha do que a 1.10.0: contam os numeros, e nao as letras.
        self.assertEqual(self.publicar(self.propor("1.9.0", "Um texto velho.\n")), "contrato_recua")

    def test_conta_as_lojas_que_voltam_a_aceitar_e_diz_a_ultima(self) -> None:
        def lojas() -> tuple[int, int]:
            _, dito = na_consola("armindo", "contratos")
            self.assertIn(f"a ultima publicada e a {factories.VERSAO_DE_ENSAIO}, que vale desde 2", dito)
            return tuple(int(n) for n in re.search(r"^tos .*?voltam a ter de o aceitar: (\d+) lojas, e (\d+) registos", dito, re.M | re.S).groups())

        factories.publicar_versoes_de_ensaio(self.semente)
        self.propor("1.0.0")
        antes, registos = lojas()
        com_aceite = self.criar_tenant()
        self.assertEqual(lojas(), (antes, registos))
        factories.aceitar_vigentes(self.semente, com_aceite)
        self.assertEqual(lojas(), (antes + 1, registos))
        # O aceite grava-se antes de haver loja, e quem so tem registo tambem volta a aceitar.
        factories.aceitar_vigentes(self.semente, str(uuid.uuid4()))
        self.assertEqual(lojas(), (antes + 1, registos + 1))
        self.semente.execute("ALTER TABLE platform.tenants DISABLE TRIGGER USER")
        self.semente.execute("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = %s", (com_aceite,))
        self.semente.execute("ALTER TABLE platform.tenants ENABLE TRIGGER USER")
        self.assertEqual(lojas(), (antes, registos + 1))

    def test_as_recusas_nao_gravam_nada(self) -> None:
        bom = self.propor("1.2.0")
        self.assertEqual(self.publicar(bom), "contrato_publicado")
        feito = self.publicadas()
        outro = self.propor("1.2.0", "Mudaram o texto sem mudar a versao.\n")
        self.assertEqual(self.publicar(outro), "contrato_outro_texto")
        self.assertIn("nao se publica: esta versao ja esta publicada com outro texto", na_consola("armindo", "contratos")[1])
        atras = self.propor("1.1.9", "Um texto velho.\n")
        self.assertEqual(self.publicar(atras), "contrato_recua")
        self.assertIn("nao se publica: ja esta publicada uma versao mais nova", na_consola("armindo", "contratos")[1])
        self.assertEqual(self.publicar(sha("o que se viu"), tipo="tos"), "contrato_mudou")
        self.assertEqual(self.publicar(bom, tipo="dpa"), "contrato_desconhecido")
        self.assertEqual(self.publicadas(), feito)

    def test_em_producao_um_texto_de_ensaio_recusa_se(self) -> None:
        for versao, texto in (("0.9.0", "Sem marcador.\n"), ("1.0.0", "Clausula [A CONFIRMAR POR PARECER].\n")):
            with self.subTest(versao):
                resumo = self.propor(versao, texto)
                self.assertIn("TEXTO DE ENSAIO: em producao nao se publica", na_consola("armindo", "contratos")[1])
                self.assertEqual(self.publicar(resumo), "contrato_de_ensaio")
                self.assertEqual(self.publicadas(), [])
                self.assertEqual(self.publicar(resumo, ambiente="staging", fundamento="ensaio em staging"), "contrato_publicado")
                self._limpar()

    def test_a_data(self) -> None:
        resumo = self.propor("1.0.0")
        self.assertEqual(self.publicar(resumo, desde="2020-01-01T00:00:00+01:00"), "contrato_no_passado")
        self.assertEqual(self.publicar(resumo, desde=f"{dia(92)}T00:00:00+01:00"), "contrato_longe_demais")
        codigo, dito = na_consola("armindo", "ver-contrato tos", f"publicar-contrato tos 1.0.0 {dia(30)}", "parecer 45 de 2027-12-15")
        self.assertEqual((codigo, "passa a valer na data que escreveu" in dito), (0, True), dito)
        # Um ano trocado trancava o contrato ate la: ninguem apaga uma versao, e as seguintes tem de vir depois.
        self.semente.execute("SELECT vigente_desde = %s::timestamptz FROM platform.contract_document "
                             "WHERE tipo = 'tos' AND versao = '1.0.0'", (f"{dia(30)}T00:00:00+01:00",))
        self.assertTrue(self.semente.fetchone()[0])
        # Uma versao mais nova que comecasse antes deixava a mais velha voltar a valer.
        seguinte = self.propor("1.1.0", "Outro.\n")
        self.assertIn(f"a ultima publicada e a 1.0.0, que vale desde {dia(30)} 00:00", na_consola("armindo", "contratos")[1])
        self.assertEqual(self.publicar(seguinte), "contrato_antes_do_anterior")
        self.assertEqual(self.publicar(seguinte, desde=f"{dia(31)}T00:00:00+01:00"), "contrato_marcado")

    def test_so_se_publica_o_que_se_viu(self) -> None:
        self.propor("1.0.0")
        # A lista nao chega: e preciso ter o texto a frente, e escrever a versao que se leu.
        codigo, dito = na_consola("armindo", "contratos", "publicar-contrato tos 1.0.0 ja", PARECER)
        self.assertEqual((codigo, "leia primeiro o texto com `ver-contrato`" in dito), (1, True), dito)
        codigo, dito = na_consola("armindo", "ver-contrato tos", "publicar-contrato tos 1.0.1 ja", PARECER)
        self.assertEqual((codigo, "a versao que escreveu nao e a que viu" in dito), (1, True), dito)
        self.assertIn("a versao instalada ainda nao deixou aqui este texto", na_consola("armindo", "ver-contrato dpa")[1])
        for linhas, razao in (
            (("ver-contrato outro",), "escreve-se assim: ver-contrato <tipo>"),
            (("publicar-contrato tos 1.0.0 ja", "923 000 111"), "nem telefone nem IBAN"),
            (("publicar-contrato tos",), "escreve-se assim: publicar-contrato <tipo> <versao> <data>"),
            (("publicar-contrato outro 1.0.0 ja",), "o contrato e um destes: dpa, privacidade, subprocessadores, tos"),
            (("publicar-contrato tos 1.0.0 amanha",), "a data e `ja`"),
            (("publicar-contrato tos 1.0.0 2027-02-30",), "esse dia nao existe"),
            (("publicar-contrato tos 1.0.0 ja", ""), "a referencia leva 5 a 120 letras"),
        ):
            with self.subTest(linhas):
                self.assertIn(razao, na_consola("armindo", "contratos", *linhas)[1])
        for perfil in ("nomes", "documentos"):
            self.assertIn("nao e do perfil", na_consola("armindo", "contratos", perfil=perfil)[1])
        self.assertEqual(self.publicadas(), [])
        for fundamento, quem, ambiente in (("curt", "armindo", "prod"), (PARECER, "Ana Maria", "prod"), (PARECER, "armindo", "dev")):
            with self.subTest((fundamento, quem, ambiente)), self.assertRaises(Exception) as recusa:
                self.publicar(sha("Texto que o parecer viu.\n"), fundamento=fundamento, quem=quem, ambiente=ambiente)
            self.assertIn("23514", str(recusa.exception))

    def test_duas_pessoas_ao_mesmo_tempo_publicam_uma_vez(self) -> None:
        resumo = self.propor("1.0.0")
        desfechos: list[str] = []
        fios = [threading.Thread(target=lambda q=q: desfechos.append(self.publicar(resumo, quem=q))) for q in ("armindo", "beatriz")]
        for fio in fios:
            fio.start()
        for fio in fios:
            fio.join(30)
        self.assertEqual(sorted(desfechos), ["contrato_ja_publicado", "contrato_publicado"])
        self.assertEqual(len(self.publicadas()), 1)

    def test_nenhum_servico_publica(self) -> None:
        resumo = self.propor("1.0.0")
        gravar = ("INSERT INTO platform.contract_document (tipo, versao, sha256, conteudo, vigente_desde) "
                  "VALUES ('tos', %s, sha256(convert_to('x', 'UTF8')), 'x', now() + %s::interval)")
        for papel in ("app", "batch", "audit", "identity"):
            with self.subTest(papel):
                conexao = ligacao.ligar(papel)
                self.addCleanup(conexao.close)
                for sql, valores in ((PUBLICAR, ("tos", resumo, None, PARECER, "armindo", "prod")), (gravar, ("1.0.0", "0"))):
                    try:
                        with self.assertRaises(Exception) as recusa:
                            conexao.cursor().execute(sql, valores)
                    finally:
                        # Se passou, a linha por confirmar prendia o resto deste ensaio.
                        conexao.rollback()
                    self.assertIn("42501", str(recusa.exception))
        # O lote publica a frase das sementes, e so enquanto nao ha um texto a serio: ela passava-lhe a frente, e em
        # producao um texto de ensaio e como nao haver nenhum.
        lote = ligacao.ligar("batch")
        self.addCleanup(lote.close)
        lote.cursor().execute(gravar, ("0.0.9", "0"))
        lote.rollback()
        # Marcada para daqui a anos, impedia que se publicasse um texto a serio antes disso.
        with self.assertRaises(Exception) as recusa:
            lote.cursor().execute(gravar, ("0.0.9", "9 years"))
        self.assertIn("42501", str(recusa.exception))
        lote.rollback()
        self.assertEqual(self.publicar(resumo), "contrato_publicado")
        with self.assertRaises(Exception) as recusa:
            lote.cursor().execute(gravar, ("0.0.9", "0"))
        self.assertIn("42501", str(recusa.exception))

    def test_a_descida_tira_o_que_acrescentou(self) -> None:
        self.assertEqual(self.publicar(self.propor("1.0.0")), "contrato_publicado")
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.semente.execute("SELECT to_regclass('platform.contract_proposal'), to_regproc('platform.contrato_publicar'), "
                             "(SELECT count(*) FROM pg_policy WHERE polname = 'contratos_por_publicar'), "
                             "(SELECT count(*) FROM platform.contract_document WHERE tipo = 'tos' AND versao = '1.0.0')")
        self.assertEqual(tuple(self.semente.fetchone()), (None, None, 0, 1))
        alembic_ok("upgrade", "head")
