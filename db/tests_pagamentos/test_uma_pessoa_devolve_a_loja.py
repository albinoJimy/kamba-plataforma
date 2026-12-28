"""Duas pessoas da KAMBA devolvem a loja ao dono que perdeu o telemovel, pela chave de cada uma (KAM-556, revisao `0197`).

A pagina em que o dono escreve as metades mede-se em `packages/core-ts/tests_bd/dono.bd.test.ts`, e o percurso inteiro em
`db/tests_integracao/test_documentos_da_loja.py`. Aqui, a consola, as funcoes da base, o rasto e a descida.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from unittest import mock

import ligacao
from tests.base import ComBase, alembic_ok
from tests.portao import bg, na_base, na_consola

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_dono_sem_telemovel.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)

ABRIR = "SELECT platform.dono_recuperacao_abrir(%s, %s, %s)"
CONFIRMAR = "SELECT platform.dono_recuperacao_confirmar(%s, %s, %s, %s, %s)"
PARAR = "SELECT platform.dono_recuperacao_parar(%s, %s, %s)"
ABRIR_DOCUMENTO = "SELECT platform.revisao_documentos_abrir(%s, %s, %s)"
MOTIVO = "perdeu o telemovel na viagem"
NOTA = "veio ao escritorio com o bilhete original"
FUNCOES = ("dono_recuperacoes_ler", "dono_recuperacao_abrir", "dono_recuperacao_confirmar", "dono_recuperacao_parar",
           "dono_recuperacao_procurar")
METADE = r"\b([A-HJ-NP-Z2-9]{4})-([A-HJ-NP-Z2-9]{4})-([A-HJ-NP-Z2-9]{4})\b"


def chave() -> bytes:
    return hashlib.sha256(uuid.uuid4().bytes).digest()


class TestDevolverALoja(ComBase):
    def setUp(self) -> None:
        super().setUp()
        conexao = ligacao.ligar("admin")
        conexao.autocommit = True
        self.addCleanup(conexao.close)
        self.c = conexao.cursor()
        self.lojas: list[str] = []
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        self.c.execute("SET session_replication_role = replica")
        for tabela, coluna in (("owner_recovery", "tenant_id"), ("owner_phone_changes", "tenant_id"),
                               ("painel_revogacao", "tenant_id"), ("kyc_acesso", "tenant_id"), ("kyc_check", "tenant_id"),
                               ("onboarding_case", "tenant_id"), ("tenants", "id")):
            self.c.execute("SELECT to_regclass(%s) IS NOT NULL", (f"platform.{tabela}",))
            if self.c.fetchone()[0]:
                self.c.execute(f"DELETE FROM platform.{tabela} WHERE {coluna} = ANY(%s::uuid[])", (self.lojas,))
        self.c.execute("SET session_replication_role = origin")

    def loja(self, *, bilhete: bool = True, fase: str = "activo") -> tuple[str, str | None]:
        """Uma loja aberta com o bilhete do dono guardado. `(loja, documento)`."""
        self.c.execute(
            "INSERT INTO platform.onboarding_case (origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, "
            "phone_enc, phone_hmac, fase) VALUES ('convite', 'Loja\x1b[2J da Rita', 'moda', '\\x01', %s, '\\x02', %s, %s) "
            "RETURNING id::text, tenant_id::text", (chave(), chave(), fase))
        registo, loja = self.c.fetchone()
        self.lojas.append(loja)
        self.c.execute(
            "INSERT INTO platform.tenants (id, tipo, nome) VALUES (%s, 'pme', 'Loja\x1b[2J da Rita')",
            (loja,))
        self.documento(registo, loja, "nif")
        return loja, self.documento(registo, loja) if bilhete else None

    def documento(self, registo: str, loja: str, tipo: str = "bi") -> str:
        sha = chave()
        self.c.execute(
            "INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, extraido_enc, flags, "
            "resultado, versao_regras) VALUES (%s, %s, %s, %s, %s, '\\x01', '{}', 'k1_ok', '1.0.0') "
            "RETURNING id::text", (registo, loja, tipo, f"t/{loja}/kyc_documento/{sha.hex()[:8]}", sha))
        return self.c.fetchone()[0]

    def docs(self, pessoa: str, *linhas: str) -> tuple[int, str]:
        return na_consola(pessoa, *linhas, perfil="documentos")

    def ver(self, pessoa: str, documento: str) -> None:
        """A pessoa pede o endereco na consola, e a pagina mostra-lhe o bilhete."""
        codigo, texto = self.docs(pessoa, f"abrir {documento}")
        self.assertEqual(codigo, 0, texto)
        self.mostrou(pessoa, documento)

    def mostrou(self, pessoa: str, documento: str) -> None:
        self.c.execute("UPDATE platform.kyc_acesso SET usado_at = clock_timestamp() WHERE verificacao_id = %s AND operador = %s",
                       (documento, pessoa))

    def pedido(self, loja: str) -> str:
        self.assertEqual(na_base(loja, ABRIR, loja, MOTIVO, "ana"), "recuperacao_aberta")
        self.c.execute("SELECT recovery_id::text FROM platform.owner_recovery WHERE tenant_id = %s "
                       "ORDER BY criado_at DESC LIMIT 1", (loja,))
        return self.c.fetchone()[0]

    def confirmado(self) -> tuple[str, str, bytes, bytes]:
        """`(loja, pedido, resumo da primeira metade, resumo da segunda)`, com as duas pessoas."""
        loja, bilhete = self.loja()
        pedido, uma, outra = self.pedido(loja), chave(), chave()
        for pessoa, resumo, desfecho in (("ana", uma, "recuperacao_falta_outra"), ("rui", outra, "recuperacao_confirmada")):
            self.ver(pessoa, bilhete)
            self.assertEqual(na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, resumo, pessoa), desfecho)
        return loja, pedido, uma, outra

    def linha(self, pedido: str, colunas: str = "estado") -> tuple:
        self.c.execute(f"SELECT {colunas} FROM platform.owner_recovery WHERE recovery_id = %s", (pedido,))
        return tuple(self.c.fetchone())

    def procurar(self, uma: bytes, outra: bytes) -> list[str]:
        conexao = ligacao.ligar("identity")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT recovery_id::text FROM platform.dono_recuperacao_procurar(%s, %s)", (uma, outra))
        return [x[0] for x in cursor.fetchall()]

    def troca(self, loja: str, pedido: str, estado: str = "pendente", chave_do_pedido: str = "recuperacao:{}") -> str:
        self.c.execute("INSERT INTO platform.contacts (tenant_id) VALUES (%s) RETURNING contact_id", (loja,))
        contacto = self.c.fetchone()[0]
        self.addCleanup(self._sem_contacto, contacto)
        self.c.execute(
            "INSERT INTO platform.owner_phone_changes (tenant_id, pedido, telefone_hmac, estado, prazo, contact_id, telefone_enc, "
            "owner_channel_wa) VALUES (%s, %s, %s, %s, now() + interval '72 hours', %s, '\\x01', true) RETURNING change_id::text",
            (loja, chave_do_pedido.format(pedido), chave().hex(), estado, contacto))
        return self.c.fetchone()[0]

    def _sem_contacto(self, contacto: str) -> None:
        self.c.execute("SET session_replication_role = replica")
        self.c.execute("DELETE FROM platform.contacts WHERE contact_id = %s", (contacto,))
        self.c.execute("SET session_replication_role = origin")

    # ------------------------------------------------------------------ a consola

    def test_duas_pessoas_e_cada_uma_com_metade(self) -> None:
        loja, bilhete = self.loja()
        codigo, texto = self.docs("ana", f"abrir-recuperacao {loja}", MOTIVO, "recuperacoes")
        self.assertEqual(codigo, 0, texto)
        [pedido] = re.findall(rf"([0-9a-f-]{{36}})  ha [^\n]*loja {loja}", texto)
        for pedaco in (bilhete, "da Rita", f"abriu ana: {MOTIVO}", "faltam duas pessoas"):
            self.assertIn(pedaco, texto)
        self.assertNotIn("\x1b", texto)
        # Antes de ver o bilhete, e com o endereco pedido mas por abrir, nao confirma.
        self.assertIn("ainda nao viu o bilhete", self.docs("ana", f"confirmar-dono {pedido}", "presencial", NOTA)[1])
        self.docs("ana", f"abrir {bilhete}")
        self.assertIn("ainda nao viu o bilhete", self.docs("ana", f"confirmar-dono {pedido}", "presencial", NOTA)[1])
        self.mostrou("ana", bilhete)
        codigo, texto = self.docs("ana", f"confirmar-dono {pedido}", "presencial", NOTA)
        self.assertEqual(codigo, 0, texto)
        [uma] = ["".join(x) for x in re.findall(METADE, texto)]
        self.assertEqual(self.linha(pedido, "estado, primeira_por, primeira_prova, primeira_nota, primeira_sha256"),
                         ("aberta", "ana", "presencial", NOTA, hashlib.sha256(uma.encode()).digest()))
        # A mesma pessoa nao conta duas vezes, e a outra ve quem confirmou, mas nunca a metade dela.
        codigo, texto = self.docs("ana", f"confirmar-dono {pedido}", "presencial", NOTA)
        self.assertEqual((codigo, "nao conta duas vezes" in texto, re.findall(METADE, texto)), (1, True, []), texto)
        texto = self.docs("rui", "recuperacoes")[1]
        self.assertIn(f"ja confirmou ana (presencial: {NOTA})", texto)
        self.assertNotIn(uma[:4], texto)
        self.ver("rui", bilhete)
        codigo, texto = self.docs("rui", f"confirmar-dono {pedido}", "videochamada", "mostrou o rosto e o bilhete")
        self.assertEqual((codigo, "/entrar/recuperar" in texto), (0, True), texto)
        [outra] = ["".join(x) for x in re.findall(METADE, texto)]
        self.assertNotEqual(uma, outra)
        self.assertEqual(self.linha(pedido, "estado, expira_em > now() + interval '47 hours', expira_em <= now() + interval '48 hours'"),
                         ("confirmada", True, True))
        resumos = [hashlib.sha256(x.encode()).digest() for x in (uma, outra)]
        self.assertEqual((self.procurar(*resumos), self.procurar(*resumos[::-1])), ([pedido], [pedido]))
        self.assertIn("espera que o dono escreva as metades", self.docs("eva", "recuperacoes")[1])
        self.c.execute("SELECT actor_id, action, entity, entity_id FROM platform.audit_log WHERE tenant_id = %s "
                       "AND entity = 'owner_recovery' ORDER BY id", (loja,))
        self.assertEqual([tuple(x) for x in self.c.fetchall()], [
            ("ana", "review.acesso", "owner_recovery", f"{pedido}:aberta"),
            ("ana", "review.acesso", "owner_recovery", f"{pedido}:primeira"),
            ("rui", "review.acesso", "owner_recovery", f"{pedido}:segunda")])

    def test_o_que_a_consola_recusa_antes_da_base(self) -> None:
        loja, _ = self.loja()
        pedido = self.pedido(loja)
        for linhas in ((f"confirmar-dono {pedido}", "documento"), (f"confirmar-dono {pedido}", "chamada"),
                       (f"confirmar-dono {pedido}", "presencial", "ok"),
                       (f"confirmar-dono {pedido}", "presencial", "bilhete 004567890LA041"),
                       ("confirmar-dono",), ("abrir-recuperacao da Rita",)):
            with self.subTest(linhas=linhas):
                self.assertEqual(self.docs("ana", *linhas)[0], bg.SAIDA_PEDIDO_INVALIDO)
        self.assertEqual(self.linha(pedido, "estado, primeira_por"), ("aberta", None))
        for perfil in ("pagamentos", "nomes"):
            texto = na_consola("eva", "recuperacoes", f"abrir-recuperacao {loja}", MOTIVO, f"parar-recuperacao {pedido}", MOTIVO,
                               perfil=perfil)[1]
            self.assertEqual(texto.count("nao e do perfil"), 3, texto)
        self.assertIn("da Rita", self.docs("eva", "lojas Rita")[1])

    # ------------------------------------------------------------------ as regras

    def test_so_uma_loja_aberta_com_o_bilhete_guardado(self) -> None:
        for argumentos, desfecho in (({"bilhete": False}, "recuperacao_sem_bilhete"), ({"fase": "em_revisao"}, "recuperacao_sem_loja")):
            loja, _ = self.loja(**argumentos)
            self.assertEqual(na_base(loja, ABRIR, loja, MOTIVO, "ana"), desfecho)
        loja, _ = self.loja()
        outra, _ = self.loja()
        self.assertEqual(na_base(outra, ABRIR, loja, MOTIVO, "ana"), "recuperacao_sem_loja", "so a loja do contexto")
        self.pedido(loja)
        self.assertEqual(na_base(loja, ABRIR, loja, MOTIVO, "rui"), "recuperacao_ja_aberta")

    def test_o_bilhete_ve_se_so_com_o_pedido_a_espera(self) -> None:
        loja, bilhete = self.loja()
        self.assertEqual(na_base(loja, ABRIR_DOCUMENTO, bilhete, chave(), "ana"), "documento_desconhecido")
        self.ver_antes(loja, bilhete)
        pedido = self.pedido(loja)
        # O que se viu antes de o pedido se abrir nao conta: era outra conversa.
        self.assertEqual(na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, chave(), "ana"), "recuperacao_bilhete_por_ver")
        self.c.execute("SELECT id::text FROM platform.kyc_check WHERE tenant_id = %s AND doc_tipo = 'nif'", (loja,))
        self.assertEqual(na_base(loja, ABRIR_DOCUMENTO, self.c.fetchone()[0], chave(), "ana"), "documento_desconhecido")
        self.assertEqual(na_base(loja, ABRIR_DOCUMENTO, bilhete, chave(), "ana"), "documento_aberto")
        self.c.execute("UPDATE platform.owner_recovery SET expira_em = now() WHERE recovery_id = %s", (pedido,))
        self.assertEqual(na_base(loja, ABRIR_DOCUMENTO, bilhete, chave(), "ana"), "documento_desconhecido")

    def test_so_conta_o_bilhete_e_so_a_quem_o_viu(self) -> None:
        loja, bilhete = self.loja()
        pedido = self.pedido(loja)
        self.c.execute("SELECT id::text FROM platform.kyc_check WHERE tenant_id = %s AND doc_tipo = 'nif'", (loja,))
        self.c.execute("INSERT INTO platform.kyc_acesso (token_sha256, verificacao_id, tenant_id, operador, expira_at, usado_at) "
                       "VALUES (%s, %s, %s, 'ana', now() + interval '1 minute', clock_timestamp())",
                       (chave(), self.c.fetchone()[0], loja))
        self.assertEqual(na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, chave(), "ana"), "recuperacao_bilhete_por_ver")
        self.ver("ana", bilhete)
        self.assertEqual(na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, chave(), "rui"), "recuperacao_bilhete_por_ver")
        self.assertEqual(na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, chave(), "ana"), "recuperacao_falta_outra")

    def ver_antes(self, loja: str, bilhete: str) -> None:
        self.c.execute("INSERT INTO platform.kyc_acesso (token_sha256, verificacao_id, tenant_id, operador, expira_at, usado_at) "
                       "VALUES (%s, %s, %s, 'ana', now(), now() - interval '1 second')", (chave(), bilhete, loja))

    def test_o_bilhete_de_outra_loja_nao_serve(self) -> None:
        loja, _ = self.loja()
        pedido = self.pedido(loja)
        outra, bilhete = self.loja()
        self.pedido(outra)
        self.ver("ana", bilhete)
        self.assertEqual(na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, chave(), "ana"), "recuperacao_bilhete_por_ver")
        self.assertEqual(na_base(outra, CONFIRMAR, pedido, "presencial", NOTA, chave(), "ana"), "recuperacao_desconhecida")
        self.assertEqual(na_base(outra, PARAR, pedido, MOTIVO, "ana"), "recuperacao_desconhecida")

    def test_um_pedido_caduca(self) -> None:
        loja, bilhete = self.loja()
        pedido = self.pedido(loja)
        self.ver("ana", bilhete)
        self.assertEqual(self.linha(pedido, "expira_em BETWEEN now() + interval '23 hours' AND now() + interval '24 hours'"), (True,))
        self.c.execute("UPDATE platform.owner_recovery SET expira_em = now() WHERE recovery_id = %s", (pedido,))
        self.assertEqual(na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, chave(), "ana"), "recuperacao_fechada")
        self.assertNotIn(pedido, self.docs("ana", "recuperacoes")[1])
        novo = self.pedido(loja)
        self.assertEqual((self.linha(pedido), self.linha(novo)), (("caducada",), ("aberta",)))
        # O codigo por usar tambem.
        loja, pedido, uma, outra = self.confirmado()
        self.assertEqual(self.procurar(uma, outra), [pedido])
        self.c.execute("UPDATE platform.owner_recovery SET expira_em = now() WHERE recovery_id = %s", (pedido,))
        self.assertEqual(self.procurar(uma, outra), [])

    def test_as_metades_sao_do_mesmo_pedido(self) -> None:
        _, pedido, uma, outra = self.confirmado()
        _, _, alheia, _ = self.confirmado()
        for par in ((uma, uma), (outra, outra), (uma, alheia), (alheia, outra), (uma, chave())):
            self.assertEqual(self.procurar(*par), [])
        self.assertEqual(self.procurar(uma, outra), [pedido])
        # So com a primeira pessoa, nenhuma metade serve.
        loja, bilhete = self.loja()
        novo, so = self.pedido(loja), chave()
        self.ver("ana", bilhete)
        na_base(loja, CONFIRMAR, novo, "presencial", NOTA, so, "ana")
        self.assertEqual(self.procurar(so, so), [])

    def test_a_segunda_pessoa_fecha_o_painel(self) -> None:
        loja, bilhete = self.loja()
        pedido = self.pedido(loja)
        corte = "SELECT count(*), bool_and(ate BETWEEN extract(epoch FROM now()) - 60 AND extract(epoch FROM now()) + 1) " \
                "FROM platform.painel_revogacao WHERE tenant_id = %s AND ate IS NOT NULL"
        self.ver("ana", bilhete)
        na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, chave(), "ana")
        self.c.execute(corte, (loja,))
        self.assertEqual(self.c.fetchone()[0], 0)
        self.c.execute("INSERT INTO platform.painel_revogacao (tenant_id, ate, expira_at) VALUES (%s, 5, now())", (loja,))
        self.ver("rui", bilhete)
        na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, chave(), "rui")
        self.c.execute(corte, (loja,))
        self.assertEqual(tuple(self.c.fetchone()), (1, True))

    # ------------------------------------------------------------------ parar

    def test_parar_fecha_as_metades_e_a_troca(self) -> None:
        loja, pedido, uma, outra = self.confirmado()
        troca = self.troca(loja, pedido)
        self.assertIn("falta sair o aviso", self.docs("eva", "recuperacoes")[1])
        codigo, texto = self.docs("eva", f"parar-recuperacao {pedido}", MOTIVO)
        self.assertEqual((codigo, "parado:" in texto), (0, True), texto)
        self.c.execute("SELECT estado, telefone_enc FROM platform.owner_phone_changes WHERE change_id = %s", (troca,))
        self.assertEqual(tuple(self.c.fetchone()), ("cancelada", None))
        self.assertEqual((self.linha(pedido, "estado, parada_por, parada_nota"), self.procurar(uma, outra)),
                         (("parada", "eva", MOTIVO), []))
        self.assertEqual(na_base(loja, PARAR, pedido, MOTIVO, "eva"), "recuperacao_fechada")

    def test_parar_nao_mexe_no_que_nao_e_do_pedido(self) -> None:
        loja, pedido, _, _ = self.confirmado()
        troca = self.troca(loja, pedido, chave_do_pedido="troca:outra")
        self.assertEqual(na_base(loja, PARAR, pedido, MOTIVO, "eva"), "recuperacao_parada")
        self.c.execute("SELECT estado FROM platform.owner_phone_changes WHERE change_id = %s", (troca,))
        self.assertEqual(self.c.fetchone()[0], "pendente")
        # Uma troca feita ja nao se para: o dono ja entra com o numero novo.
        loja, pedido, _, _ = self.confirmado()
        self.troca(loja, pedido, "feita")
        self.assertEqual(na_base(loja, PARAR, pedido, MOTIVO, "eva"), "recuperacao_fechada")
        self.assertEqual(self.linha(pedido), ("confirmada",))

    def test_um_pedido_que_acabou_sem_ninguem_o_dizer_deixa_abrir_outro(self) -> None:
        # O processo morreu entre a troca e o pedido: a consola di-lo, e o dono que volte a perder o numero tem outro.
        loja, pedido, _, _ = self.confirmado()
        self.troca(loja, pedido, "feita")
        self.assertIn("feito: o dono ja entra", self.docs("eva", "recuperacoes")[1])
        novo = self.pedido(loja)
        self.assertEqual((self.linha(pedido), self.linha(novo)), (("feita",), ("aberta",)))
        # Um que caducou larga a troca, que segurava a que o dono pedisse no painel. A de outra origem fica.
        loja, pedido, _, _ = self.confirmado()
        troca = self.troca(loja, pedido)
        self.c.execute("UPDATE platform.owner_recovery SET expira_em = now() WHERE recovery_id = %s", (pedido,))
        self.pedido(loja)
        self.assertEqual(self.linha(pedido), ("caducada",))
        self.c.execute("SELECT estado, telefone_enc FROM platform.owner_phone_changes WHERE change_id = %s", (troca,))
        self.assertEqual(tuple(self.c.fetchone()), ("cancelada", None))

    def test_a_metade_que_se_perdeu_diz_se(self) -> None:
        """A base guardou, e a resposta nao chegou: a metade nao volta a aparecer, e a pessoa tem de saber o que fazer."""
        loja, bilhete = self.loja()
        pedido = self.pedido(loja)
        self.ver("ana", bilhete)
        certa = bg.Base.correr

        def sem_resposta(base, sql, *resto, **nomeados):
            lido = certa(base, sql, *resto, **nomeados)
            if "dono_recuperacao_confirmar" in sql:
                raise TimeoutError
            return lido

        with mock.patch.object(bg.Base, "correr", sem_resposta):
            codigo, texto = self.docs("ana", f"confirmar-dono {pedido}", "presencial", NOTA)
        self.assertEqual((codigo, "a sua metade perdeu-se: pare o pedido" in texto, re.findall(METADE, texto)), (1, True, []), texto)
        self.assertEqual(self.linha(pedido, "primeira_por"), ("ana",))

    # ------------------------------------------------------------------ o que a base recusa, e quem pode

    def test_a_base_recusa_o_que_vem_mal(self) -> None:
        loja, bilhete = self.loja()
        pedido = self.pedido(loja)
        self.ver("ana", bilhete)
        for prova, nota, resumo, quem in (
            ("documento", NOTA, chave(), "ana"), (None, NOTA, chave(), "ana"), ("presencial", "ok", chave(), "ana"),
            ("presencial", None, chave(), "ana"), ("presencial", "x" * 101, chave(), "ana"),
            ("presencial", NOTA, b"curto", "ana"), ("presencial", NOTA, None, "ana"),
            ("presencial", NOTA, chave(), "Ana Maria"), ("presencial", NOTA, chave(), None),
        ):
            with self.subTest(prova=prova, nota=nota, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                na_base(loja, CONFIRMAR, pedido, prova, nota, resumo, quem)
        for sql, alvo in ((ABRIR, loja), (PARAR, pedido)):
            for motivo, quem in (("ok", "ana"), (None, "ana"), (MOTIVO, None), (MOTIVO, "Ana Maria")):
                with self.subTest(sql=sql, motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                    na_base(loja, sql, alvo, motivo, quem)
        # A tabela tambem recusa a mesma pessoa, por fora das funcoes.
        na_base(loja, CONFIRMAR, pedido, "presencial", NOTA, chave(), "ana")
        with self.assertRaisesRegex(Exception, "23514"):
            self.c.execute("UPDATE platform.owner_recovery SET segunda_por = 'ana', segunda_prova = 'presencial', segunda_nota = 'x', "
                           "segunda_sha256 = %s, segunda_em = now() WHERE recovery_id = %s", (chave(), pedido))
        with self.assertRaisesRegex(Exception, "23514"):
            self.c.execute("UPDATE platform.owner_recovery SET estado = 'confirmada' WHERE recovery_id = %s", (pedido,))

    def test_cada_funcao_tem_um_so_papel(self) -> None:
        self.c.execute(
            "SELECT p.proname, array_agg(r.rolname::text ORDER BY r.rolname) FROM pg_proc p JOIN pg_roles r ON "
            "r.rolname IN ('kamba_app', 'kamba_batch', 'kamba_identity', 'kamba_breakglass', 'kamba_resolver', 'kamba_audit') "
            "AND has_function_privilege(r.oid, p.oid, 'EXECUTE') WHERE p.proname = ANY(%s) GROUP BY 1", (list(FUNCOES),))
        self.assertEqual({nome: list(papeis) for nome, papeis in self.c.fetchall()}, {
            **{f: ["kamba_breakglass"] for f in FUNCOES}, "dono_recuperacao_procurar": ["kamba_identity"]})
        loja, pedido, _, _ = self.confirmado()
        proibidos = ["SELECT primeira_sha256 FROM platform.owner_recovery", "SELECT primeira_nota FROM platform.owner_recovery",
                     "UPDATE platform.owner_recovery SET segunda_por = 'eva'", "DELETE FROM platform.owner_recovery",
                     "INSERT INTO platform.owner_recovery DEFAULT VALUES"]
        for papel, sqls in (("identity", proibidos), ("app", [*proibidos, "SELECT 1 FROM platform.owner_recovery"]),
                            ("batch", ["SELECT primeira_sha256 FROM platform.owner_recovery"]),
                            ("breakglass", ["SELECT 1 FROM platform.owner_recovery"])):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            conexao.autocommit = True
            for sql in sqls:
                with self.subTest(papel=papel, sql=sql), self.assertRaisesRegex(Exception, "42501"):
                    conexao.cursor().execute(sql)
        # As duas que ligam a variavel deixam-na desligada.
        for papel, sql, valores in (("identity", "SELECT count(*) FROM platform.dono_recuperacao_procurar(%s, %s)", (chave(), chave())),
                                    ("breakglass", "SELECT platform.dono_recuperacoes_ler()", ())):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            cursor = conexao.cursor()
            cursor.execute(sql, valores)
            cursor.execute("SELECT current_setting('app.leitura_recuperacoes')")
            self.assertEqual(cursor.fetchone()[0], "off", papel)
        # Sem loja no contexto, e com a variavel das funcoes ligada a mao, nao ve nada.
        conexao = ligacao.ligar("identity")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT set_config('app.leitura_recuperacoes', 'on', true)")
        cursor.execute("SELECT count(*) FROM platform.owner_recovery WHERE recovery_id = %s", (pedido,))
        self.assertEqual(cursor.fetchone()[0], 0)

    def test_quem_troca_o_numero_so_mexe_no_pedido_da_sua_loja(self) -> None:
        (minha, meu, _, _), (_, outro, _, _) = self.confirmado(), self.confirmado()
        conexao = ligacao.ligar("identity")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (minha,))
        cursor.execute("SELECT recovery_id::text FROM platform.owner_recovery WHERE recovery_id = ANY(%s::uuid[])", ([meu, outro],))
        self.assertEqual([x[0] for x in cursor.fetchall()], [meu])
        cursor.execute("UPDATE platform.owner_recovery SET estado = 'feita' WHERE recovery_id = %s", (outro,))
        self.assertEqual(cursor.rowcount, 0)
        cursor.execute("UPDATE platform.owner_recovery SET estado = 'feita' WHERE recovery_id = %s", (meu,))
        self.assertEqual(cursor.rowcount, 1)

    def test_todos_os_desfechos_tem_texto(self) -> None:
        self.c.execute("SELECT string_agg(prosrc, '') FROM pg_proc WHERE proname = ANY(%s)", (list(FUNCOES),))
        devolvidos = set(re.findall(r"RETURN '(recuperacao_[a-z_]+)'", self.c.fetchone()[0]))
        self.assertEqual(len(devolvidos), 11)
        self.assertEqual(devolvidos - set(bg.DESFECHOS), set())

    def test_o_que_se_le_nao_leva_o_codigo(self) -> None:
        loja, _ = self.loja()
        pedido = self.pedido(loja)
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.dono_recuperacoes_ler()::text")
        [linha] = [x for x in json.loads(cursor.fetchone()[0]) if x["id"] == pedido]
        self.assertEqual(set(linha), {"id", "loja", "nome", "segundos", "faltam", "estado", "abriu", "motivo", "primeira", "prova",
                                      "nota", "segunda", "troca", "avisado", "documentos"})
        self.assertEqual([d["tipo"] for d in linha["documentos"]], ["bi"])

    def test_a_descida_tira_so_o_que_acrescentou(self) -> None:
        loja, pedido, _, _ = self.confirmado()
        self.c.execute("SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s", (loja,))
        rasto = self.c.fetchone()[0]
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.c.execute(
            "SELECT to_regclass('platform.owner_recovery'), (SELECT count(*) FROM pg_proc WHERE proname = ANY(%s)), "
            "(SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s), "
            "(SELECT prosrc LIKE '%%owner_recovery%%' FROM pg_proc WHERE proname = 'revisao_documentos_abrir')",
            (list(FUNCOES), loja))
        self.assertEqual(tuple(self.c.fetchone()), (None, 0, rasto, False))
