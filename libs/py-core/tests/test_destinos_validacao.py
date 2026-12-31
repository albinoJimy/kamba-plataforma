"""A excepcao do ambiente de validacao (KAM-274, ADR-L013 (h)), sem base.

Tres coisas, e cada uma tem de falhar fechada sozinha: a leitura da opcao e da
marca, a regra da porta com a excepcao, e o comando que escreve a linha. O que
precisa de um PostgreSQL — os privilegios e a auditoria na mesma transaccao — esta
em `db/tests/test_destino_de_validacao.py`.
"""

from __future__ import annotations

import contextlib
import io
import json
import unittest

from kamba_core.destinos import (
    FINALIDADE_CLASSIFICACAO,
    FINALIDADES,
    ExcepcaoDeValidacao,
    PortaSobreDestinos,
    TransferenciaNegada,
    ValidacaoRecusada,
    avaliar_destino,
    exigir_marca,
    ler_excepcao,
)
from kamba_core.destinos import linha_de_validacao as comando

LOJA = "11111111-1111-4111-8111-111111111111"
OUTRA = "22222222-2222-4222-8222-222222222222"
FORNECEDOR = "fornecedor_de_teste"
OPCAO = "KAMBA_VALIDACAO_DESTINO_LLM"
MARCA = "KAMBA_DADOS_DA_LOJA"
EXCEPCAO = ExcepcaoDeValidacao(FORNECEDOR)


def linha(**campos) -> dict:
    return {
        "especifica": True, "status": "pendente", "tem_apd_ref": False, "country": "US", **campos
    }


class TestLerAExcepcao(unittest.TestCase):
    """Criterios 2 e 3: os tres ambientes, com e sem a opcao e a marca."""

    def test_sem_a_opcao_nada_muda_nos_tres_ambientes(self) -> None:
        for ambiente, env in (
            ("dev", {}), ("staging", {}), ("prod", {}),
            ("dev", {MARCA: "ficticios"}), ("staging", {MARCA: "ficticios"}),
        ):
            with self.subTest(ambiente=ambiente, env=env):
                self.assertIsNone(ler_excepcao(ambiente, env))

    def test_em_staging_com_a_opcao_e_a_marca_ha_excepcao(self) -> None:
        self.assertEqual(
            ler_excepcao("staging", {OPCAO: FORNECEDOR, MARCA: "ficticios"}), EXCEPCAO
        )

    def test_em_prod_qualquer_valor_da_opcao_ou_da_marca_recusa_e_nomeia_a(self) -> None:
        for variavel in (OPCAO, MARCA):
            for valor in ("", " ", FORNECEDOR, "ficticios", "nao", "0"):
                for ambiente in ("prod", "producao", ""):
                    with self.subTest(variavel=variavel, valor=valor, ambiente=ambiente):
                        with self.assertRaises(ValidacaoRecusada) as apanhada:
                            ler_excepcao(ambiente, {variavel: valor})
                        self.assertIn(variavel, str(apanhada.exception))
                        self.assertEqual(
                            apanhada.exception.codigo, f"{variavel.lower()}_em_prod"
                        )

    def test_em_prod_com_as_duas_tambem_recusa(self) -> None:
        with self.assertRaises(ValidacaoRecusada) as apanhada:
            ler_excepcao("prod", {OPCAO: FORNECEDOR, MARCA: "ficticios"})
        self.assertEqual(apanhada.exception.codigo, f"{OPCAO.lower()}_em_prod")

    def test_em_dev_a_opcao_recusa_mesmo_com_a_marca(self) -> None:
        for env in ({OPCAO: FORNECEDOR}, {OPCAO: ""}, {OPCAO: FORNECEDOR, MARCA: "ficticios"}):
            with self.subTest(env=env):
                with self.assertRaises(ValidacaoRecusada) as apanhada:
                    ler_excepcao("dev", env)
                self.assertEqual(apanhada.exception.codigo, f"{OPCAO.lower()}_fora_de_staging")

    def test_sem_a_marca_ou_com_outro_valor_a_opcao_recusa(self) -> None:
        with self.assertRaises(ValidacaoRecusada) as apanhada:
            ler_excepcao("staging", {OPCAO: FORNECEDOR})
        self.assertEqual(apanhada.exception.codigo, f"{MARCA.lower()}_ausente")
        for valor in ("", "reais", "Ficticios", " ficticios", "ficticios\n", "synthetic", "true"):
            with self.subTest(valor=valor):
                with self.assertRaises(ValidacaoRecusada) as apanhada:
                    ler_excepcao("staging", {OPCAO: FORNECEDOR, MARCA: valor})
                self.assertEqual(apanhada.exception.codigo, f"{MARCA.lower()}_diferente")

    def test_o_nome_do_fornecedor_tem_a_forma_da_coluna(self) -> None:
        for valor in ("", " ", "*", "Fornecedor", "a", "um,dois", f"{FORNECEDOR}\n"):
            with self.subTest(valor=valor):
                with self.assertRaises(ValidacaoRecusada) as apanhada:
                    ler_excepcao("staging", {OPCAO: valor, MARCA: "ficticios"})
                self.assertEqual(apanhada.exception.codigo, f"{OPCAO.lower()}_invalida")

    def test_o_kamba_data_class_nao_vale_de_marca(self) -> None:
        with self.assertRaises(ValidacaoRecusada):
            ler_excepcao("staging", {OPCAO: FORNECEDOR, "KAMBA_DATA_CLASS": "synthetic"})

    def test_a_marca_exige_staging_e_diz_que_variavel_falta(self) -> None:
        exigir_marca("staging", {MARCA: "ficticios"})
        casos = {
            ("prod", MARCA): {MARCA: "ficticios"},
            ("prod", "KAMBA_ENV"): {},
            ("dev", "KAMBA_ENV"): {MARCA: "ficticios"},
            ("", "KAMBA_ENV"): {},
            ("producao", MARCA): {MARCA: "ficticios"},
            ("staging", MARCA): {},
        }
        for (ambiente, nomeada), env in casos.items():
            with self.subTest(ambiente=ambiente, env=env):
                with self.assertRaises(ValidacaoRecusada) as apanhada:
                    exigir_marca(ambiente, env)
                self.assertIn(nomeada, str(apanhada.exception))


class TestAPortaComAExcepcao(unittest.TestCase):
    def test_a_linha_pendente_da_loja_passa_so_com_a_excepcao(self) -> None:
        linhas = [linha()]
        self.assertFalse(avaliar_destino(linhas, FORNECEDOR, FINALIDADE_CLASSIFICACAO).autorizado)
        self.assertTrue(
            avaliar_destino(linhas, FORNECEDOR, FINALIDADE_CLASSIFICACAO, EXCEPCAO).autorizado
        )

    def test_tudo_o_resto_continua_a_negar(self) -> None:
        casos = {
            "sem linha": [],
            "global": [linha(especifica=False)],
            "negado": [linha(status="negado")],
            "revogado": [linha(status="revogado")],
            "revogado com apd_ref": [linha(status="revogado", tem_apd_ref=True)],
            "autorizado sem apd_ref": [linha(status="autorizado")],
            "estado por conhecer": [linha(status="validacao")],
            "pendente com apd_ref": [linha(tem_apd_ref=True)],
            "outro pais negado": [linha(), linha(country="ZA", status="negado")],
            "a da loja negada e a global pendente": [
                linha(status="negado"), linha(especifica=False)
            ],
        }
        for nome, linhas in casos.items():
            with self.subTest(nome):
                self.assertFalse(
                    avaliar_destino(
                        linhas, FORNECEDOR, FINALIDADE_CLASSIFICACAO, EXCEPCAO
                    ).autorizado
                )

    def test_so_as_finalidades_de_catalogo_de_conversa_e_de_visao(self) -> None:
        # Literais, e nao a constante do alvo: o KAM-363 acrescentou a `conversa`
        # e o KAM-614 a `visao`, por decisao do fundador, e mais nenhuma entra sem outra.
        for finalidade in FINALIDADES:
            with self.subTest(finalidade):
                self.assertIs(
                    avaliar_destino([linha()], FORNECEDOR, finalidade, EXCEPCAO).autorizado,
                    finalidade in ("classificacao_de_catalogo", "conversa", "visao"),
                )

    def test_so_o_fornecedor_da_opcao(self) -> None:
        for fornecedor in ("outro", f"{FORNECEDOR}_2", FORNECEDOR[:-1]):
            with self.subTest(fornecedor):
                self.assertFalse(
                    avaliar_destino(
                        [linha()], fornecedor, FINALIDADE_CLASSIFICACAO, EXCEPCAO
                    ).autorizado
                )

    def test_a_porta_leva_a_excepcao_e_sem_ela_nega(self) -> None:
        def ler(_tenant, _fornecedor, _finalidade):
            return [linha()]

        PortaSobreDestinos(ler, excepcao=EXCEPCAO).autorizar(
            LOJA, FORNECEDOR, FINALIDADE_CLASSIFICACAO
        )
        with self.assertRaises(TransferenciaNegada):
            PortaSobreDestinos(ler).autorizar(LOJA, FORNECEDOR, FINALIDADE_CLASSIFICACAO)


class CursorFalso:
    """Responde pelo **texto** da instrucao, e guarda o que foi pedido."""

    def __init__(self, lojas=(LOJA,), linhas=(), finalidade=FINALIDADE_CLASSIFICACAO) -> None:
        self.lojas, self.linhas = list(lojas), list(linhas)
        #: A finalidade das linhas guardadas: o DELETE so apaga com ela (KAM-363).
        self.finalidade = finalidade
        self.pedidos: list[tuple[str, tuple]] = []
        self._resposta: list = []

    def execute(self, sql, parametros=()):
        self.pedidos.append((sql, parametros))
        if "FROM platform.tenants t" in sql:
            self._resposta = [(loja,) for loja in self.lojas]
        elif sql.lstrip().startswith("SELECT d.id"):
            self._resposta = list(self.linhas)
        elif "INSERT INTO platform.tenant_destinations" in sql:
            self._resposta = [("destino-novo",)]
        elif "DELETE FROM platform.tenant_destinations" in sql:
            self._resposta = [
                (l[0],) for l in self.linhas
                if l[0] == parametros[0] and parametros[1:3] == (LOJA, self.finalidade)
                and (l[3] == parametros[3] or "status = %s" not in sql)
                and (l[6] or "AND apd_ref IS NULL AND contrato_ref IS NULL" not in " ".join(sql.split()))
            ]
        else:
            self._resposta = []

    def fetchall(self):
        return self._resposta

    def fetchone(self):
        return self._resposta[0] if self._resposta else None

    def close(self):
        pass

    def escritas(self) -> list[str]:
        return [
            nome for sql, _ in self.pedidos
            for nome in ("INSERT", "DELETE", "audit_append") if nome in sql
        ]


class LigacaoFalsa:
    autocommit = False

    def __init__(self, cursor) -> None:
        self._cursor, self.passos = cursor, []

    def cursor(self):
        return self._cursor

    def commit(self):
        self.passos.append("commit")

    def rollback(self):
        self.passos.append("rollback")

    def close(self):
        self.passos.append("close")


def existente(**campos) -> tuple:
    valores = {
        "id": "destino-1", "provider": FORNECEDOR, "country": "US", "status": "pendente",
        "retencao_zero": False, "sem_treino": False, "limpa": True, **campos,
    }
    return tuple(valores.values())


class TestOComando(unittest.TestCase):
    AMBIENTE = {"KAMBA_ENV": "staging", MARCA: "ficticios"}
    ARGUMENTOS = (
        "--loja", LOJA, "--fornecedor", FORNECEDOR, "--pais", "US",
        "--retencao-zero", "nao", "--sem-treino", "nao",
        "--finalidade", "classificacao_de_catalogo",
    )
    RETIRAR = (
        "--loja", LOJA, "--fornecedor", FORNECEDOR, "--pais", "US",
        "--finalidade", "classificacao_de_catalogo", "--retirar",
    )

    def correr(self, cursor, argumentos=ARGUMENTOS, ambiente=None):
        ligacao = LigacaoFalsa(cursor)
        abertas = []
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            codigo = comando.main(
                argumentos,
                self.AMBIENTE if ambiente is None else ambiente,
                lambda: abertas.append(1) or ligacao,
            )
        linhas = [json.loads(l) for l in saida.getvalue().splitlines()]
        return codigo, ligacao.passos, len(abertas), linhas

    def test_escreve_a_linha_pendente_da_loja_e_audita_na_mesma_transaccao(self) -> None:
        cursor = CursorFalso()
        codigo, passos, _, registo = self.correr(cursor)
        self.assertEqual((codigo, passos), (0, ["commit", "close"]))
        self.assertEqual(cursor.escritas(), ["INSERT", "audit_append"])
        escrita = next(p for s, p in cursor.pedidos if "INSERT" in s)
        self.assertEqual(
            escrita,
            (LOJA, FORNECEDOR, "US", "classificacao_de_catalogo", "pendente", False, False),
        )
        auditada = next(p for s, p in cursor.pedidos if "audit_append" in s)
        self.assertEqual(auditada[:3], (LOJA, comando.ACTOR, "destino-novo"))
        self.assertEqual(registo[-1]["outcome"], "destino_de_validacao_escrito")

    def test_a_finalidade_de_conversa_escreve_e_audita_a_dela(self) -> None:
        # KAM-363: a linha do `router` do Vendedor, procurada, escrita e auditada
        # com a finalidade pedida, e nunca a de catalogo.
        cursor = CursorFalso()
        argumentos = (*self.ARGUMENTOS[:-1], "conversa")
        codigo, _, _, _ = self.correr(cursor, argumentos)
        self.assertEqual(codigo, 0)
        procurada = next(p for s, p in cursor.pedidos if s.lstrip().startswith("SELECT d.id"))
        self.assertEqual(procurada[-1], "conversa")
        escrita = next(p for s, p in cursor.pedidos if "INSERT" in s)
        self.assertEqual(escrita[3], "conversa")
        auditada = next(p for s, p in cursor.pedidos if "audit_append" in s)
        self.assertEqual(json.loads(auditada[3])["purpose"], "conversa")

    def test_os_booleanos_sao_os_que_o_operador_declarou(self) -> None:
        cursor = CursorFalso()
        argumentos = [*self.ARGUMENTOS]
        argumentos[argumentos.index("--retencao-zero") + 1] = "sim"
        self.correr(cursor, argumentos)
        escrita = next(p for s, p in cursor.pedidos if "INSERT" in s)
        self.assertEqual(escrita[-2:], (True, False))

    def test_a_auditoria_que_falha_desfaz_a_linha(self) -> None:
        class SemAuditoria(CursorFalso):
            def execute(self, sql, parametros=()):
                super().execute(sql, parametros)
                if "audit_append" in sql:
                    raise RuntimeError("sem EXECUTE")

        codigo, passos, _, _ = self.correr(SemAuditoria())
        self.assertEqual((codigo, passos), (2, ["rollback", "close"]))

    def test_a_primeira_trava_corre_antes_de_abrir_ligacao(self) -> None:
        for ambiente in (
            {}, {"KAMBA_ENV": "staging"}, {MARCA: "ficticios"},
            {"KAMBA_ENV": "staging", MARCA: "reais"},
            {"KAMBA_ENV": "dev", MARCA: "ficticios"},
            {"KAMBA_ENV": "prod", MARCA: "ficticios"}, {"KAMBA_ENV": "prod"},
        ):
            for argumentos in (self.ARGUMENTOS, self.RETIRAR):
                with self.subTest(ambiente=ambiente, argumentos=argumentos):
                    codigo, _, abertas, _ = self.correr(CursorFalso(), argumentos, ambiente)
                    self.assertEqual((codigo, abertas), (1, 0))

    def test_a_segunda_trava_recusa_outra_loja_na_base_e_a_loja_que_nao_existe(self) -> None:
        for lojas, motivo in (
            ((LOJA, OUTRA), "outra_loja"), ((OUTRA,), "loja_inexistente"),
            ((), "loja_inexistente"),
        ):
            with self.subTest(lojas=lojas):
                cursor = CursorFalso(lojas=lojas)
                codigo, passos, _, registo = self.correr(cursor)
                self.assertEqual((codigo, passos), (1, ["rollback", "close"]))
                self.assertEqual(cursor.escritas(), [])
                self.assertTrue(registo[-1]["error_code"].startswith(motivo))

    def test_a_mesma_linha_nao_se_escreve_duas_vezes(self) -> None:
        cursor = CursorFalso(linhas=[existente()])
        codigo, _, _, registo = self.correr(cursor)
        self.assertEqual((codigo, cursor.escritas()), (0, []))
        self.assertEqual(registo[-1]["outcome"], "destino_de_validacao_ja_estava")

    def test_outra_linha_da_mesma_finalidade_recusa_e_nao_se_toca(self) -> None:
        for campos in (
            {"status": "negado"}, {"status": "autorizado"}, {"status": "revogado"},
            {"country": "ZA"}, {"provider": "outro"}, {"retencao_zero": True},
            {"sem_treino": True}, {"limpa": False},
        ):
            with self.subTest(campos):
                cursor = CursorFalso(linhas=[existente(**campos)])
                codigo, _, _, _ = self.correr(cursor)
                self.assertEqual((codigo, cursor.escritas()), (1, []))
        cursor = CursorFalso(linhas=[existente(), existente(id="destino-2", country="ZA")])
        self.assertEqual((self.correr(cursor)[0], cursor.escritas()), (1, []))

    def test_retirar_apaga_a_linha_e_audita_mesmo_com_outra_loja(self) -> None:
        cursor = CursorFalso(lojas=(LOJA, OUTRA), linhas=[existente()])
        codigo, passos, _, registo = self.correr(cursor, self.RETIRAR)
        self.assertEqual((codigo, passos), (0, ["commit", "close"]))
        self.assertEqual(cursor.escritas(), ["DELETE", "audit_append"])
        self.assertEqual(registo[-1]["outcome"], "destino_de_validacao_retirado")

    def test_retirar_a_da_conversa_apaga_e_audita_com_a_finalidade_dela(self) -> None:
        # KAM-363, achado 5 da revisao: o DELETE e a auditoria levam a finalidade
        # pedida, e um retirar com a do catalogo nao apagava a linha da conversa.
        cursor = CursorFalso(linhas=[existente()], finalidade="conversa")
        argumentos = tuple("conversa" if a == "classificacao_de_catalogo" else a for a in self.RETIRAR)
        codigo, _, _, registo = self.correr(cursor, argumentos)
        self.assertEqual(codigo, 0)
        self.assertEqual(registo[-1]["outcome"], "destino_de_validacao_retirado")
        auditada = next(p for s, p in cursor.pedidos if "audit_append" in s)
        self.assertEqual(json.loads(auditada[3])["purpose"], "conversa")

    def test_a_auditoria_distingue_escrever_de_retirar(self) -> None:
        """As duas linhas do `audit_log` so diferem pelo resumo."""
        resumos = []
        for pedido, funcao in (
            (comando.Pedido(LOJA, FORNECEDOR, "US"), comando.escrever),
            (comando.Pedido(LOJA, FORNECEDOR, "US"), comando.retirar),
        ):
            cursor = CursorFalso(linhas=[existente()] if funcao is comando.retirar else ())
            funcao(cursor, pedido)
            resumos.append(next(p for s, p in cursor.pedidos if "audit_append" in s)[3])
        self.assertNotEqual(*resumos)

    def test_retirar_so_a_que_o_comando_escreve(self) -> None:
        for campos in ({"status": "negado"}, {"status": "autorizado"}, {"limpa": False}):
            with self.subTest(campos):
                cursor = CursorFalso(linhas=[existente(**campos)])
                codigo, passos, _, _ = self.correr(cursor, self.RETIRAR)
                self.assertEqual((codigo, passos), (1, ["rollback", "close"]))
                self.assertNotIn("audit_append", cursor.escritas())
        for linhas in ([], [existente(country="ZA")], [existente(provider="outro")]):
            with self.subTest(linhas):
                cursor = CursorFalso(linhas=linhas)
                codigo, _, _, registo = self.correr(cursor, self.RETIRAR)
                self.assertEqual((codigo, cursor.escritas()), (0, []))
                self.assertEqual(
                    registo[-1]["outcome"], "destino_de_validacao_nada_a_retirar"
                )

    def test_os_argumentos_nao_tem_omissao_nem_forma_livre(self) -> None:
        maus = (
            (), self.ARGUMENTOS[:6], self.ARGUMENTOS[:8],
            (*self.RETIRAR, "--sem-treino", "nao"),
            ("--loja", "x", *self.ARGUMENTOS[2:]),
            (*self.ARGUMENTOS[:5], "usa", *self.ARGUMENTOS[6:]),
            (*self.ARGUMENTOS[:3], "Mau Nome", *self.ARGUMENTOS[4:]),
            (*self.ARGUMENTOS[:9], "talvez"),
            (*self.ARGUMENTOS[:-1], "imagem"),
            (*self.ARGUMENTOS[:-1], "conteudo"),
            self.ARGUMENTOS[:-2],
            tuple(a for a in self.RETIRAR if a not in ("--finalidade", "classificacao_de_catalogo")),
        )
        for argumentos in maus:
            with self.subTest(argumentos):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as apanhada:
                        comando.main(argumentos, self.AMBIENTE, self.fail)
                self.assertEqual(apanhada.exception.code, 2)

    def test_sem_a_configuracao_da_base_sai_com_2(self) -> None:
        completo = {
            **self.AMBIENTE, "KAMBA_DB_NAME": "kamba_platform", comando.VAR_SENHA: "x",
            "KAMBA_DB_PORT": "abc",
        }
        for falta in ("KAMBA_DB_NAME", comando.VAR_SENHA, None):
            with self.subTest(falta):
                ambiente = {k: v for k, v in completo.items() if k != falta}
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(comando.main(self.ARGUMENTOS, ambiente), 2)

    def test_a_ligacao_e_do_lote_e_diz_o_nome(self) -> None:
        import sys
        import types
        from unittest import mock

        vistos = {}
        falso = types.ModuleType("pg8000.dbapi")
        falso.connect = lambda **kw: vistos.update(kw) or types.SimpleNamespace()
        pacote = types.ModuleType("pg8000")
        pacote.dbapi = falso
        with mock.patch.dict(sys.modules, {"pg8000": pacote, "pg8000.dbapi": falso}):
            ligacao = comando.ligador(
                {"KAMBA_DB_NAME": "kamba_platform", comando.VAR_SENHA: "x"}
            )()
        self.assertEqual(
            (vistos["user"], vistos["application_name"]),
            ("kamba_batch", "kamba-destino-de-validacao"),
        )
        self.assertIs(ligacao.autocommit, False)


if __name__ == "__main__":
    unittest.main()
