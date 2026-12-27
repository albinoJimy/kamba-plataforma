"""Uma pessoa da KAMBA ve os casos que nenhuma outra lista mostra, e responde (KAM-540, revisao `0181`).

A suspensao que chega a loja, e o levantamento dela, medem-se em `packages/core-ts/tests_bd/casos.bd.test.ts`. Aqui, a
lista, a consola, a funcao da base, os papeis, o rasto e a descida.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import ligacao
from tests.base import alembic_ok
from tests.portao import bg, na_base, na_consola
from tests.test_kyc_schema import _lista_ts
from tests_pagamentos.base import ComLedger

RAIZ = Path(__file__).resolve().parents[2]
[REVISAO] = (RAIZ / "db" / "migrations" / "versions").glob("*_casos_por_ver.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
CONTRATO = RAIZ / "packages" / "core-ts" / "src" / "revisao" / "contrato.ts"

RESPONDER = "SELECT platform.revisao_caso_responder(%s, %s, %s, %s, %s)"
MOTIVO = "falei com o dono hoje"
CONTA = "sancao_suspensao:conta.x"
CONFIRMADA = "sancao_suspensao:conta_confirmada.x"


class TestResponderAosCasos(ComLedger):
    def setUp(self) -> None:
        super().setUp()
        self.lojas: list[str] = []
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        # Os casos e as sancoes ficam na base partilhada, e outros ensaios contam-nos.
        for tabela in ("ts_sanction", "review_decision_log", "review_case", "onboarding_aviso", "onboarding_guia",
                       "channel_onboarding", "tenant_channels"):
            self.semente.execute(f"ALTER TABLE platform.{tabela} DISABLE TRIGGER USER")
            self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = ANY(%s::uuid[])", (self.lojas,))
            self.semente.execute(f"ALTER TABLE platform.{tabela} ENABLE TRIGGER USER")

    def loja(self) -> str:
        loja = self.criar_tenant()
        self.lojas.append(loja)
        return loja

    def registo(self, loja: str, fase: str = "aguarda_es") -> str:
        """O registo que a semente ja deu a loja, na fase pedida."""
        self.semente.execute("ALTER TABLE platform.onboarding_case DISABLE TRIGGER USER")
        self.semente.execute(
            "UPDATE platform.onboarding_case SET fase = %s WHERE tenant_id = %s RETURNING id::text", (fase, loja))
        reg = self.semente.fetchone()[0]
        self.semente.execute("ALTER TABLE platform.onboarding_case ENABLE TRIGGER USER")
        return reg

    def caso(self, loja: str, tipo: str, motivo: str, estado: str = "aberto", registo_: str | None = None,
             interno: str = "ensaio") -> str:
        self.semente.execute(
            "INSERT INTO platform.review_case (tipo, tenant_id, onboarding_id, motivo_codigo, motivo_interno, "
            "motivo_publico, estado, fila_at, sla_alerta_at, sla_due_at) VALUES (%s, %s, %s, %s, %s, "
            "'nao_foi_possivel_validar', %s, now(), now() + interval '2 days', now() + interval '3 days') RETURNING id::text",
            (tipo, loja, registo_, motivo, interno, estado))
        return self.semente.fetchone()[0]

    def preso(self, fase: str = "aguarda_es") -> tuple[str, str, str]:
        """Um dono que ligou outro numero. Devolve a loja, o registo e o caso."""
        loja = self.loja()
        reg = self.registo(loja, fase)
        self.semente.execute(
            "INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, motivo, phone_number_id, waba_id, "
            "numero_ligado_at) VALUES (%s, %s, 'falhado', 'numero_divergente', %s, 'waba-errada', now() - interval '1 minute')",
            (reg, loja, str(uuid.uuid4().int)[:15]))
        return loja, reg, self.caso(loja, "es_falhado", "es_falhado", registo_=reg)

    def guia(self, reg: str) -> tuple:
        self.semente.execute(
            "SELECT estado, motivo, phone_number_id IS NULL, waba_id IS NULL FROM platform.onboarding_guia "
            "WHERE onboarding_id = %s", (reg,))
        return tuple(self.semente.fetchone())

    def avisos(self, loja: str) -> list[str]:
        self.semente.execute("SELECT aviso FROM platform.onboarding_aviso WHERE tenant_id = %s", (loja,))
        return [x[0] for x in self.semente.fetchall()]

    def vista(self, loja: str) -> dict[str, tuple]:
        self.semente.execute(
            "SELECT caso_id::text, especie, parado FROM platform.v_casos_por_ver WHERE tenant_id = %s", (loja,))
        return {x[0]: (x[1], x[2]) for x in self.semente.fetchall()}

    def responde(self, loja: str, caso: str, resposta: str | None, quem: str | None, motivo: str | None = MOTIVO) -> str:
        """Pela funcao, com a versao que a lista da agora."""
        self.semente.execute("SELECT versao FROM platform.v_casos_por_ver WHERE caso_id = %s", (caso,))
        versao = (self.semente.fetchone() or [None])[0]
        return na_base(loja, RESPONDER, caso, resposta, motivo, quem, versao)

    def estado(self, caso: str) -> tuple:
        self.semente.execute(
            "SELECT r.estado, r.efeito_pendente_at IS NOT NULL, ARRAY(SELECT l.instancia || ':' || l.decisao FROM "
            "platform.review_decision_log l WHERE l.case_id = r.id ORDER BY l.em) FROM platform.review_case r WHERE r.id = %s",
            (caso,))
        estado, pendente, decisoes = self.semente.fetchone()
        return estado, pendente, list(decisoes)

    def test_cada_tipo_de_caso_esta_numa_lista_e_so_numa(self) -> None:
        loja = self.loja()
        reg = self.registo(loja)
        aqui = {
            ("es_falhado", "es_falhado:abc", reg): "numero_divergente",
            ("es_falhado", "smoke:sem_resposta", reg): "teste_falhado",
            ("saga", "smoke:sem_inbound.abc", reg): "teste_falhado",
            ("trust", CONTA, None): "conta_por_confirmar",
            ("trust", CONFIRMADA, None): "conta_confirmada",
            ("trust", "sancao_encerramento:x", None): "outro",
            ("trust", "sancao_limitacao:x", None): "outro",
            ("auditoria", "amostra:x", reg): "outro",
            ("catalogo", "outra:x", None): "outro",
            # A lista deles ja os nao mostra: o nome mudou, e nao ha nada a responder.
            ("catalogo", "nome:que-ja-mudou", None): "adormecido",
            ("recurso", "sancao:x", None): "outro",
        }
        # O que as outras listas mostram: `documentos`, `nomes`, `limitacoes` e `por-nascer`.
        noutra = [("kyc", "k", reg), ("categoria", "k", reg), ("duplicado", "k", reg),
                  ("trust", "sancao_limitacao:entregas.x", None), ("saga", "saga:criar", reg)]
        ids = {self.caso(loja, t, m, registo_=r): e for (t, m, r), e in aqui.items()}
        fora = [self.caso(loja, t, m, registo_=r) for t, m, r in noutra]
        # Um tipo novo no contrato tem de entrar numa das duas.
        self.assertEqual({t for t, _, _ in [*aqui, *noutra]}, set(_lista_ts(CONTRATO, "TIPOS_DE_CASO")))
        self.assertEqual({c: e for c, (e, _) in self.vista(loja).items()}, ids)
        # O que sai da outra lista cai nesta: um caso passado a outra pessoa nao se perde.
        self.semente.execute("UPDATE platform.review_case SET estado = 'escalado' WHERE id = ANY(%s::uuid[])", (fora[3:],))
        self.assertEqual({c: e for c, (e, _) in self.vista(loja).items() if c in fora}, dict.fromkeys(fora[3:], "outro"))
        codigo, texto = na_consola("ana", "casos")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (*ids, *fora[3:], "o assistente nao respondeu", "a mensagem de teste nao chegou", "auditoria, amostra", "abra um ticket"):
            self.assertIn(pedaco, texto)
        for caso in fora[:3]:
            self.assertNotIn(caso, texto)

    def test_as_vendas_por_marcar_de_uma_loja_ja_limitada_nao_pedem_resposta(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "trust", "sancao_limitacao:entregas.x")
        self.assertEqual(self.vista(loja), {})
        self.semente.execute(
            "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, "
            "case_id, justificacao_salto) VALUES (%s, %s, 'limitacao', 'humana', 'x', 'actividade_limitada', md5('pessoa:ana')::uuid::text, %s, 'x')",
            (loja, f"caso:{caso}", caso))
        self.semente.execute("UPDATE platform.review_case SET fila_at = now() - interval '9 days', "
                             "sla_alerta_at = now() - interval '1 day' WHERE id = %s", (caso,))
        self.assertEqual(self.vista(loja), {caso: ("adormecido", False)})
        self.assertIn("nao ha nada a responder", na_consola("ana", "casos")[1])
        self.assertEqual(self.responde(loja, caso, "visto", "ana"), "caso_de_outra_especie")

    def test_soltar_o_numero_deixa_o_dono_ligar_outra_vez(self) -> None:
        loja, reg, caso = self.preso()
        self.assertIn("ligou um numero diferente", na_consola("ana", "casos")[1])
        codigo, texto = na_consola("ana", "casos", f"soltar-numero {caso}", MOTIVO)
        self.assertEqual((codigo, "solto:" in texto), (0, True), texto)
        self.assertEqual(self.guia(reg), ("falhado", "ligacao_recusada", True, True))
        self.assertEqual((self.avisos(loja), self.vista(loja)), (["ligar_numero"], {}))
        self.assertEqual(self.estado(caso), ("decidido", False, ["primeira:aprovar"]))
        self.assertEqual(self.responde(loja, caso, "manter", "rui"), "caso_ja_respondido")
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id FROM platform.audit_log WHERE tenant_id = %s "
            "AND entity = 'review_case'", (loja,))
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [("staff", "ana", "review.acesso", f"{caso}:soltar")])

    def canal(self, loja: str, numero: str, waba: str) -> None:
        self.semente.execute(
            "WITH c AS (INSERT INTO platform.tenant_channels (tenant_id, waba_id, phone_number_id, channel_mode, vertical, "
            "token_ref, estado) VALUES (%s, %s, %s, 'coexistencia', 'vendedor', 'mem://ensaio/x', 'ativo') RETURNING id) "
            "INSERT INTO platform.channel_onboarding (tenant_id, channel_id, waba_id, phone_number_id, code_hash, fase) "
            "SELECT %s, id, %s, %s, sha256(convert_to(%s, 'UTF8')), 'subscrito' FROM c", (loja, waba, numero, loja, waba, numero, numero))

    def test_soltar_desliga_so_o_canal_do_numero_errado(self) -> None:
        loja, reg, caso = self.preso("activo")
        self.semente.execute("SELECT phone_number_id FROM platform.onboarding_guia WHERE onboarding_id = %s", (reg,))
        errado, outro = self.semente.fetchone()[0], str(uuid.uuid4().int)[:15]
        self.canal(loja, errado, "waba-errada")
        self.canal(loja, outro, "waba-outra")
        self.assertEqual(self.responde(loja, caso, "soltar", "ana"), "numero_solto")
        self.semente.execute(
            "SELECT c.phone_number_id, c.estado, o.fase, o.motivo FROM platform.tenant_channels c "
            "JOIN platform.channel_onboarding o ON o.channel_id = c.id WHERE c.tenant_id = %s", (loja,))
        self.assertEqual({x[0]: tuple(x[1:]) for x in self.semente.fetchall()}, {
            errado: ("desligado", "falhado", "numero_divergente"), outro: ("ativo", "subscrito", None)})

    def test_solta_se_o_numero_em_qualquer_passo_antes_de_abrir(self) -> None:
        """A pagina deixa ligar outra vez a espera do catalogo e do teste (KAM-543): o dono e avisado como no primeiro passo."""
        for fase in ("aguarda_catalogo", "aguarda_teste"):
            with self.subTest(fase=fase):
                loja, reg, caso = self.preso(fase)
                codigo, texto = na_consola("ana", "casos", f"soltar-numero {caso}", MOTIVO)
                self.assertEqual((codigo, "solto:" in texto), (0, True), texto)
                self.assertEqual(self.guia(reg), ("falhado", "ligacao_recusada", True, True))
                self.assertEqual(self.avisos(loja), ["ligar_numero"])

    def test_o_teste_feito_com_o_numero_solto_deixa_de_contar(self) -> None:
        """Um teste que passou nao se repete (KAM-442): sem isto a loja abria com um numero que ninguem experimentou."""
        esperado = {"ok": ["ok", "falhou"], "pendente": ["pendente", "falhou"], "falhou": ["falhou"], None: []}
        for ultimo, ficam in esperado.items():
            with self.subTest(ultimo=ultimo):
                loja, reg, caso = self.preso("aguarda_teste")
                if ultimo is not None:
                    self.semente.execute(
                        "INSERT INTO platform.onboarding_smoke (onboarding_id, tenant_id, iniciada_em, expira_em, resultado, causa, fechada_em) "
                        "VALUES (%s, %s, now(), now() + interval '5 minutes', %s, %s, %s)",
                        (reg, loja, ultimo, "sem_resposta" if ultimo == "falhou" else None, None if ultimo == "pendente" else "now"))
                self.semente.execute(
                    "INSERT INTO platform.onboarding_gate (onboarding_id, tenant_id, gate, ok, evidencia_ref) VALUES (%s, %s, 'e2e', %s, 'smoke:x')",
                    (reg, loja, ultimo == "ok"))
                self.assertEqual(self.responde(loja, caso, "soltar", "ana"), "numero_solto")
                self.semente.execute(
                    "SELECT resultado, levou_a_fila FROM platform.onboarding_smoke WHERE onboarding_id = %s ORDER BY iniciada_em, id", (reg,))
                linhas = self.semente.fetchall()
                self.assertEqual([x[0] for x in linhas], ficam)
                # A que se escreve aqui nao conta para as tres falhas seguidas.
                self.assertEqual([x[1] for x in linhas[1:]], [True] * (len(ficam) - 1 if ficam else 0))
                self.semente.execute("SELECT ok FROM platform.onboarding_gate WHERE onboarding_id = %s AND gate = 'e2e'", (reg,))
                self.assertEqual(self.semente.fetchone()[0], False)

    def test_soltar_uma_loja_aberta_nao_lhe_mexe_no_teste(self) -> None:
        loja, reg, caso = self.preso("activo")
        self.semente.execute(
            "INSERT INTO platform.onboarding_smoke (onboarding_id, tenant_id, iniciada_em, expira_em, resultado, fechada_em) "
            "VALUES (%s, %s, now(), now() + interval '5 minutes', 'ok', now())", (reg, loja))
        self.semente.execute(
            "INSERT INTO platform.onboarding_gate (onboarding_id, tenant_id, gate, ok, evidencia_ref) VALUES (%s, %s, 'e2e', true, 'smoke:x')", (reg, loja))
        self.assertEqual(self.responde(loja, caso, "soltar", "ana"), "numero_solto")
        self.semente.execute(
            "SELECT (SELECT array_agg(resultado) FROM platform.onboarding_smoke WHERE onboarding_id = %s), "
            "(SELECT ok FROM platform.onboarding_gate WHERE onboarding_id = %s AND gate = 'e2e')", (reg, reg))
        self.assertEqual(tuple(self.semente.fetchone()), (["ok"], True))
        self.assertEqual(self.avisos(loja), [])

    def test_quem_nao_esta_num_passo_de_ligar_nao_se_solta_em_vao(self) -> None:
        loja, reg, caso = self.preso("abandonado")
        codigo, texto = na_consola("ana", "casos", f"soltar-numero {caso}", MOTIVO)
        self.assertEqual((codigo, "nao esta num passo" in texto), (1, True), texto)
        self.assertEqual((self.guia(reg)[1], self.estado(caso)), ("numero_divergente", ("aberto", False, [])))
        self.assertEqual(self.responde(loja, caso, "manter", "ana"), "numero_mantido_preso")

    def test_so_se_responde_ao_que_se_viu(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "trust", CONFIRMADA, interno="uma mudanca")
        codigo, texto = na_consola("ana", f"nao-suspender {caso}", MOTIVO)
        self.assertEqual((codigo, "veja primeiro" in texto), (1, True), texto)

        def outra_mudanca(coluna: str, valor: str):
            """Entre a lista e a resposta, na mesma sessao, o lote junta outra mudanca ao caso."""
            vezes = iter(range(9))
            def gravar(*_: object) -> None:
                if next(vezes) == 1:
                    self.semente.execute(f"UPDATE platform.review_case SET {coluna} = %s WHERE id = %s", (valor, caso))
            return gravar

        for coluna, valor in (("motivo_interno", "duas mudancas"), ("evidencias", '[{"ref": "sinal:2"}]')):
            with self.subTest(coluna=coluna):
                codigo, texto = na_consola("ana", "casos", f"nao-suspender {caso}", MOTIVO, gravar=outra_mudanca(coluna, valor))
                self.assertEqual((codigo, "mudanca mais recente" in texto), (1, True), texto)
                self.assertEqual(self.estado(caso), ("aberto", False, []))
        self.assertEqual(na_consola("ana", "casos", f"nao-suspender {caso}", MOTIVO)[0], 0)

    def test_um_numero_mantido_continua_a_vista_e_solta_se_depois(self) -> None:
        loja, reg, caso = self.preso("activo")
        self.assertEqual(na_consola("ana", "casos", f"manter-numero {caso}", MOTIVO)[0], 0)
        self.assertEqual(self.guia(reg)[1], "numero_divergente")
        self.assertEqual(self.vista(loja), {caso: ("numero_preso", False)})
        self.assertEqual(self.responde(loja, caso, "manter", "ana"), "caso_de_outra_especie")
        self.assertEqual(self.responde(loja, caso, "soltar", "ana"), "numero_solto")
        self.assertEqual(self.guia(reg)[1], "ligacao_recusada")
        # Numa loja que ja abriu o SMS de «ligue o numero» nao se escreve.
        self.assertEqual((self.vista(loja), self.avisos(loja)), ({}, []))
        self.assertEqual(self.estado(caso), ("decidido_final", False, ["primeira:rejeitar", "recurso:aprovar"]))

    def test_um_numero_preso_que_volta_a_prender_se_ve_se_uma_so_vez(self) -> None:
        loja, reg, antigo = self.preso()
        self.responde(loja, antigo, "manter", "ana")
        novo = self.caso(loja, "es_falhado", "es_falhado:2", registo_=reg)
        self.assertEqual(self.vista(loja), {novo: ("numero_divergente", False)})

    def test_um_teste_falhado_so_se_marca_como_visto(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "saga", "smoke:sem_entrega")
        for outra in ("soltar", "suspender", "levantar"):
            self.assertEqual(self.responde(loja, caso, outra, "ana"), "caso_de_outra_especie")
        self.assertEqual(na_consola("ana", "casos", f"visto {caso}", MOTIVO)[0], 0)
        self.assertEqual((self.estado(caso), self.vista(loja)), (("decidido", False, ["primeira:aprovar"]), {}))

    def test_suspender_marca_o_efeito_e_levantar_e_de_outra_pessoa(self) -> None:
        loja = self.loja()
        caso, aceite = self.caso(loja, "trust", CONTA, interno="mudanca de conta"), self.caso(loja, "trust", CONFIRMADA)
        self.assertIn("mudanca de conta", na_consola("ana", "casos")[1])
        self.assertEqual(na_consola("ana", "casos", f"nao-suspender {aceite}", MOTIVO)[0], 0)
        self.assertEqual(self.estado(aceite), ("decidido", False, ["primeira:aprovar"]))
        codigo, texto = na_consola("ana", "casos", f"suspender-loja {caso}", MOTIVO)
        self.assertEqual((codigo, "suspensa:" in texto), (0, True), texto)
        self.assertEqual(self.estado(caso), ("decidido", True, ["primeira:rejeitar"]))
        # Enquanto o lote a nao aplica, nao ha o que levantar, e uma que fica por aplicar da alerta.
        self.assertEqual(self.vista(loja), {caso: ("por_aplicar", False)})
        self.assertNotIn(caso, na_consola("rui", "casos")[1])
        self.assertEqual(self.responde(loja, caso, "levantar", "rui"), "caso_ja_respondido")
        self.semente.execute(
            "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, "
            "case_id, justificacao_salto) VALUES (%s, %s, 'suspensao', 'humana', 'x', 'loja_suspensa', md5('pessoa:ana')::uuid::text, %s, 'x')",
            (loja, f"caso:{caso}", caso))
        self.semente.execute("UPDATE platform.review_case SET efeito_pendente_at = NULL WHERE id = %s", (caso,))
        self.assertEqual(self.vista(loja), {caso: ("loja_suspensa", False)})
        codigo, texto = na_consola("ana", "casos", f"levantar-suspensao {caso}", MOTIVO)
        self.assertEqual((codigo, "foste tu" in texto), (1, True), texto)
        self.assertEqual(self.responde(loja, caso, "levantar", " Ana "), "caso_da_mesma_pessoa")
        self.assertEqual(na_consola("rui", "casos", f"levantar-suspensao {caso}", MOTIVO)[0], 0)
        self.assertEqual(self.estado(caso), ("decidido_final", True, ["primeira:rejeitar", "recurso:aprovar"]))

    def test_parado_por_entrar_na_fila_por_ver_e_por_aplicar(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "trust", CONTA, "em_triagem_automatica")
        def mexer(sql: str) -> bool:
            self.semente.execute("ALTER TABLE platform.review_case DISABLE TRIGGER USER")
            self.semente.execute(f"UPDATE platform.review_case SET {sql} WHERE id = %s", (caso,))
            self.semente.execute("ALTER TABLE platform.review_case ENABLE TRIGGER USER")
            return self.vista(loja)[caso][1]
        self.assertNotIn(caso, na_consola("ana", "casos")[1])
        self.assertFalse(mexer("criado_at = now() - interval '59 minutes'"))
        self.assertTrue(mexer("criado_at = now() - interval '61 minutes'"))
        self.assertFalse(mexer("estado = 'aberto'"))
        self.assertTrue(mexer("fila_at = now() - interval '9 days', sla_alerta_at = now() - interval '1 minute'"))
        # Uma resposta por aplicar conta desde que se deu: o lote reescreve o `efeito_pendente_at` a cada tentativa.
        self.assertFalse(mexer("estado = 'decidido', efeito_pendente_at = now(), criado_at = now() - interval '59 minutes'"))
        self.assertNotIn(caso, na_consola("ana", "casos")[1])
        self.assertTrue(mexer("criado_at = now() - interval '61 minutes'"))
        self.assertIn("ainda nao chegou a loja", na_consola("ana", "casos")[1])

    def test_a_base_recusa_o_que_nao_e_uma_resposta(self) -> None:
        loja = self.loja()
        caso, alheio = self.caso(loja, "trust", CONTA), self.caso(loja, "saga", "saga:criar")
        for resposta, motivo, quem in (("aprovar", MOTIVO, "ana"), (None, MOTIVO, "ana"), ("suspender", "ok", "ana"),
                                       ("suspender", None, "ana"), ("suspender", "x" * 121, "ana"),
                                       ("suspender", MOTIVO, None), ("suspender", MOTIVO, "Ana Maria")):
            with self.subTest(resposta=resposta, motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                self.responde(loja, caso, resposta, quem, motivo)
        for onde, qual in ((loja, str(uuid.uuid4())), (loja, alheio), (self.loja(), caso)):
            self.assertEqual(self.responde(onde, qual, "suspender", "ana"), "caso_desconhecido")
        self.assertEqual(self.estado(caso), ("aberto", False, []))

    def test_so_o_acesso_de_excepcao_responde_e_so_com_a_chave_de_pagamentos(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "trust", CONTA)
        for papel, sql, valores in (("app", RESPONDER, (caso, "suspender", MOTIVO, "ana", "x")),
                                    ("batch", RESPONDER, (caso, "suspender", MOTIVO, "ana", "x")),
                                    ("app", "SELECT 1 FROM platform.v_casos_por_ver", ()),
                                    ("breakglass", "SELECT 1 FROM platform.v_casos_por_ver", ())):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
            with self.subTest(papel=papel, sql=sql), self.assertRaisesRegex(Exception, "42501"):
                cursor.execute(sql, valores)
        for perfil in ("nomes", "documentos"):
            texto = na_consola("eva", "casos", f"suspender-loja {caso}", MOTIVO, perfil=perfil)[1]
            self.assertEqual(texto.count("nao e do perfil"), 2, texto)
        self.assertEqual(self.estado(caso), ("aberto", False, []))

    def test_tudo_o_que_a_base_diz_tem_texto(self) -> None:
        self.semente.execute("SELECT prosrc FROM pg_proc WHERE proname = 'revisao_caso_responder'")
        corpo = self.semente.fetchone()[0]
        desfechos = set(re.findall(r"RETURN '([a-z_]+)'", corpo)) | set(re.findall(r"(?:THEN|ELSE) '([a-z]+_[a-z_]+)'", corpo))
        desfechos -= {"decidido_final"}
        self.assertEqual(len(desfechos), 12, desfechos)
        self.assertEqual(desfechos - set(bg.DESFECHOS), set())
        self.semente.execute("SELECT pg_get_viewdef('platform.v_casos_por_ver'::regclass)")
        especies = set(re.findall(r"'([a-z_]+)'::text", self.semente.fetchone()[0])) & set(bg.CASOS)
        self.assertEqual(especies, set(bg.CASOS))
        self.assertEqual(set(bg.CAUSAS_DO_TESTE), set(_lista_ts(
            RAIZ / "packages" / "core-ts" / "src" / "activacao" / "contrato.ts", "CAUSAS_DO_TESTE")))

    def test_a_descida_tira_so_o_que_acrescentou(self) -> None:
        loja, reg, caso = self.preso()
        self.responde(loja, caso, "soltar", "ana")
        self.semente.execute(
            "INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso) VALUES (%s, %s, 'loja_suspensa')", (reg, loja))
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.semente.execute(
            "SELECT to_regclass('platform.v_casos_por_ver'), to_regproc('platform.revisao_caso_responder')")
        self.assertEqual(list(self.semente.fetchone()), [None, None])
        self.assertEqual(self.avisos(loja), ["ligar_numero"])
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.breakglass_ler('limitacoes', '')")
        with self.assertRaisesRegex(Exception, "nao ha nada chamado"):
            cursor.execute("SELECT platform.breakglass_ler('casos', '')")
        conexao.rollback()
        alembic_ok("upgrade", "head")
        self.assertEqual(self.estado(caso), ("decidido", False, ["primeira:aprovar"]))
