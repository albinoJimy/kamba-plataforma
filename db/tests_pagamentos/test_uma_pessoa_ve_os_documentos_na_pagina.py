"""Os documentos de um registo abrem-se e decidem-se na pagina dos gestores, com a chave de uma pessoa (KAM-656, revisao `0232`).

As regras sao as da consola, e ensaiam-se no `test_uma_pessoa_ve_os_documentos.py`. Aqui, o que a pagina acrescenta: a
assinatura que abre, a chave que sai dela, e o que muda entre ler e assinar.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import base64
import hashlib
import re
import threading
import time
from pathlib import Path

import bootstrap
import ligacao
import pg8000.dbapi
from tests.assinar import NaPagina, so_as_sementes
from tests.base import VIOLACAO_DE_CHECK, alembic_ok, sqlstate
from tests_pagamentos import test_uma_pessoa_ve_os_documentos as documentos

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_documentos_na_pagina.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)


def chave_do_documento(assinatura: bytes, documento: str) -> str:
    """A conta que a pagina faz, no `chaveDoDocumento` do `decisoes.ts`."""
    return base64.urlsafe_b64encode(hashlib.sha256(assinatura + documento.encode()).digest()).rstrip(b"=").decode()


class TestOsDocumentosNaPagina(NaPagina, so_as_sementes(documentos.TestDocumentosDeUmRegisto)):
    @property
    def semente(self):
        return self.c

    def na_lista(self, caso: str) -> dict:
        self.c.execute("SELECT platform.gestao_com_vista('documentos')")
        return next((l for l in self.c.fetchone()[0] if l["id"] == caso), {})

    def do_caso(self, caso: str, resposta: str, pessoa: str = "ana", **mais: object) -> str:
        return self.na_pagina("documentos", caso, resposta, pessoa=pessoa, **mais)

    def test_uma_assinatura_abre_os_documentos_daquele_caso_e_de_mais_nenhum(self) -> None:
        loja, caso, bi = self.registo()
        outra = self.registo()[0]
        ids = [d["id"] for d in self.na_lista(caso)["documentos"]]
        self.assertEqual((len(ids), bi in ids), (4, True))
        assinado = self.chave.assinar(self.pedido("documentos", caso, "ver-documentos", verificado=False))
        self.assertEqual(self.decide(*assinado), "documento_aberto")
        self.c.execute("SELECT verificacao_id::text, token_sha256, operador, usado_at, expira_at <= now() + interval '5 minutes' "
                       "FROM platform.kyc_acesso WHERE tenant_id = ANY(%s::uuid[])", ([loja, outra],))
        self.assertEqual(sorted(tuple(l) for l in self.c.fetchall()), sorted(
            (d, hashlib.sha256(chave_do_documento(assinado[-1], d).encode()).digest(), "ana", None, True) for d in ids))
        # Uma linha por documento, a da consola, e nada mudou no caso.
        self.assertEqual(sorted(documentos.TestDocumentosDeUmRegisto.rasto(self, loja)),
                         sorted(("ana", "review.acesso", "kyc_check", f"{d}:documento") for d in ids))
        self.assertEqual(self.caso(caso), ("aberto", False, []))
        # A mesma assinatura nao abre outra vez.
        self.assertEqual(self.decide(*assinado), "assinatura_repetida")
        self.c.execute("SELECT count(*) FROM platform.kyc_acesso WHERE tenant_id = %s", (loja,))
        self.assertEqual(self.c.fetchone()[0], 4)

    def test_sem_documentos_ou_com_o_caso_decidido_nao_se_abre(self) -> None:
        _, caso, bi = self.registo(tipos=())
        antes = self.pedido("documentos", caso, "ver-documentos")
        self.c.execute("UPDATE platform.kyc_check SET extraido_enc = NULL WHERE id = %s", (bi,))
        self.assertEqual(self.decide(*self.chave.assinar(antes)), "caso_mudou")
        self.assertEqual(self.do_caso(caso, "ver-documentos"), "documento_desconhecido")
        _, caso, _ = self.registo()
        antes = self.pedido("documentos", caso, "ver-documentos")
        self.assertEqual(self.do_caso(caso, "recusar-caso"), "registo_recusado")
        self.assertEqual(self.decide(*self.chave.assinar(antes)), "caso_fora_da_lista")
        self.c.execute("SELECT count(*) FROM platform.kyc_acesso WHERE tenant_id = ANY(%s::uuid[])", (self.casos,))
        self.assertEqual(self.c.fetchone()[0], 0)

    def test_aprovar_recusar_e_pedir_deixam_o_que_a_consola_deixa(self) -> None:
        for resposta, na_consola_, desfecho, documento in (
            ("aprovar-caso", "aprovar-caso {}", "registo_aprovado", None), ("recusar-caso", "recusar-caso {}", "registo_recusado", None),
            ("pedir-documento", "pedir-documento {} banco", "registo_documento_pedido", "banco"),
        ):
            with self.subTest(resposta=resposta):
                (uma, a, _), (outra, b, _) = self.registo(), self.registo()
                motivo = "falei com o dono hoje"
                self.assertEqual(self.docs("ana", na_consola_.format(a), motivo)[0], 0)
                self.assertEqual(self.do_caso(b, resposta, documento=documento), desfecho)
                self.assertEqual(self.caso(b), self.caso(a))
                self.assertEqual(NaPagina.rasto(self, outra), NaPagina.rasto(self, uma))
        _, caso, _ = self.registo()
        for documento in (None, "passaporte"):
            with self.subTest(documento=documento), self.assertRaises(pg8000.dbapi.Error) as erro:
                self.do_caso(caso, "pedir-documento", documento=documento)
            self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)
        for resposta, documento in (("aprovar-caso", None), ("recusar-caso", None), ("pedir-documento", "bi")):
            with self.subTest(resposta=resposta), self.assertRaises(pg8000.dbapi.Error) as erro:
                self.do_caso(caso, resposta, documento=documento, verificado=False)
            self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)
        self.assertEqual(self.do_caso(self.registo(tipos=("nif",))[1], "aprovar-caso"), "registo_incompleto")

    def test_duas_pessoas_e_a_lista_diz_a_cada_uma_se_ja_aprovou(self) -> None:
        loja, caso, _ = self.registo(prioridade=1)
        self.c.execute("SELECT md5('pessoa:ana')::uuid::text")
        ana = self.c.fetchone()[0]
        antes = self.pedido("documentos", caso, "aprovar-caso", pessoa="rui")
        self.assertEqual(self.do_caso(caso, "aprovar-caso"), "falta_outra_pessoa")
        self.assertEqual((self.na_lista(caso)["aprovaram"], self.na_lista(caso)["aprovacoes"]), ([ana], 1))
        # Quem leu antes da primeira aprovacao nao fecha o caso sem o saber.
        self.assertEqual(self.decide(*self.chave.assinar(antes)), "caso_mudou")
        self.assertEqual(self.do_caso(caso, "aprovar-caso"), "falta_outra_pessoa")
        # Uma na pagina e outra na consola somam-se.
        self.assertEqual(self.docs("rui", f"aprovar-caso {caso}", "o nome bate")[0], 0)
        self.assertEqual(self.caso(caso)[:2], ("decidido", True))
        # Um documento novo recomeca a contagem, tambem no que se le.
        loja, caso, bi = self.registo(prioridade=1)
        self.do_caso(caso, "aprovar-caso")
        self.c.execute("SELECT onboarding_id::text FROM platform.kyc_check WHERE id = %s", (bi,))
        self.documento(self.c.fetchone()[0], loja, "nif")
        self.assertIsNone(self.na_lista(caso)["aprovaram"])

    def test_o_recurso_e_de_outra_pessoa_e_a_lista_di_lo(self) -> None:
        _, caso, _ = self.registo()
        self.assertIsNone(self.na_lista(caso)["decidiram"])
        self.assertEqual(self.do_caso(caso, "recusar-caso"), "registo_recusado")
        self.c.execute("UPDATE platform.review_case SET estado = 'recurso_aberto', efeito_pendente_at = NULL WHERE id = %s", (caso,))
        self.c.execute("SELECT md5('pessoa:ana')::uuid::text")
        ana = self.c.fetchone()[0]
        self.assertEqual(self.na_lista(caso)["decidiram"], [ana])
        self.assertEqual(self.do_caso(caso, "aprovar-caso"), "registo_pede_outra_pessoa")
        self.assertEqual(self.do_caso(caso, "aprovar-caso", "rui"), "registo_aprovado")

    def test_so_contam_as_aprovacoes_desta_vez(self) -> None:
        loja, caso, _ = self.registo(prioridade=1)
        self.c.execute("SELECT md5('pessoa:ana')::uuid::text, md5('pessoa:rui')::uuid::text")
        ana, rui = self.c.fetchone()
        self.assertEqual(self.do_caso(caso, "aprovar-caso"), "falta_outra_pessoa")
        # Um documento pedido pelo meio recomeca a contagem.
        self.assertEqual(self.do_caso(caso, "pedir-documento", "rui", documento="bi"), "registo_documento_pedido")
        self.assertIsNone(self.na_lista(caso)["aprovaram"])
        self.assertEqual(self.do_caso(caso, "aprovar-caso"), "falta_outra_pessoa")
        self.assertEqual(self.do_caso(caso, "recusar-caso", "rui"), "registo_recusado")
        # No recurso, as da primeira vez nao contam, e quem aprova agora nao passa a ser quem decidiu antes.
        self.c.execute("UPDATE platform.review_case SET estado = 'recurso_aberto', efeito_pendente_at = NULL WHERE id = %s", (caso,))
        linha = self.na_lista(caso)
        self.assertEqual((linha["aprovaram"], sorted(linha["decidiram"])), (None, sorted((ana, rui))))
        self.assertEqual(self.do_caso(caso, "aprovar-caso", "eva"), "falta_outra_pessoa")
        self.c.execute("SELECT md5('pessoa:eva')::uuid::text")
        eva = self.c.fetchone()[0]
        linha = self.na_lista(caso)
        self.assertEqual((linha["aprovaram"], sorted(linha["decidiram"])), ([eva], sorted((ana, rui))))

    def test_quem_le_as_assinaturas_nao_fica_com_a_chave_dos_documentos(self) -> None:
        _, caso, _ = self.registo()
        self.assertEqual(self.do_caso(caso, "ver-documentos"), "documento_aberto")
        self.assertEqual(self.do_caso(caso, "aprovar-caso"), "registo_aprovado")
        ler = "SELECT platform.gestao_assinaturas_ler(now() - interval '1 hour')"
        self.c.execute(ler)
        self.assertEqual([a["desfecho"] for a in self.c.fetchone()[0]["assinaturas"] if caso in a["pedido"]], ["registo_aprovado"])
        # Passado o prazo da chave, a assinatura ja se confere.
        self.c.execute("BEGIN")
        try:
            self.c.execute("ALTER TABLE platform.gestao_assinaturas DISABLE TRIGGER USER")
            self.c.execute("UPDATE platform.gestao_assinaturas SET feita_at = feita_at - interval '5 minutes' WHERE desfecho = 'documento_aberto'")
            self.c.execute(ler)
            self.assertEqual(len([a for a in self.c.fetchone()[0]["assinaturas"] if caso in a["pedido"]]), 2)
        finally:
            self.c.execute("ROLLBACK")

    def test_o_tempo_nao_muda_o_que_se_leu_e_um_documento_novo_muda(self) -> None:
        loja, caso, bi = self.registo()
        pedido = self.pedido("documentos", caso, "aprovar-caso")
        time.sleep(1.1)
        self.assertEqual(self.pedido("documentos", caso, "aprovar-caso", numero="x").split('"vista"')[1].split(",")[0],
                         pedido.split('"vista"')[1].split(",")[0])
        self.c.execute("SELECT onboarding_id::text FROM platform.kyc_check WHERE id = %s", (bi,))
        self.documento(self.c.fetchone()[0], loja)
        self.assertEqual(self.decide(*self.chave.assinar(pedido)), "caso_mudou")
        self.assertEqual(self.caso(caso)[0], "aberto")

    def test_duas_aprovacoes_ao_mesmo_tempo_a_segunda_le_outra_vez(self) -> None:
        loja, caso, _ = self.registo(prioridade=1)
        pedido = self.pedido("documentos", caso, "aprovar-caso", pessoa="rui")
        primeira = ligacao.ligar("admin")
        self.addCleanup(primeira.close)
        c = primeira.cursor()
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
        c.execute("SELECT platform.revisao_documentos_decidir(%s, 'aprovar', 'vi os quatro', NULL, 'ana')", (caso,))
        self.assertEqual(c.fetchone()[0], "falta_outra_pessoa")
        dito: list[str] = []
        segunda = threading.Thread(target=lambda: dito.append(self.decide(*self.chave.assinar(pedido))))
        segunda.start()
        for _ in range(100):
            self.c.execute("SELECT count(*) FROM pg_stat_activity WHERE usename = %s AND wait_event_type = 'Lock'", (bootstrap.PAPEL_DO_PORTEIRO,))
            if self.c.fetchone()[0]:
                break
            time.sleep(0.05)
        primeira.commit()
        segunda.join(20)
        self.assertEqual(dito, ["caso_mudou"])
        self.assertEqual(self.caso(caso)[0], "em_analise")

    def test_a_descida_repoe_as_funcoes_e_a_lista(self) -> None:
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.c.execute("SELECT strpos(string_agg(pg_get_functiondef(p.oid), ''), 'documentos'), strpos(string_agg(pg_get_functiondef(p.oid), ''), 'decidiram') "
                       "FROM pg_proc p WHERE p.proname IN ('gestao_decidir', 'gestao_com_vista', 'gestao_assinaturas_ler')")
        self.assertEqual(tuple(self.c.fetchone()), (0, 0))
        self.c.execute("SELECT pg_get_constraintdef(oid) LIKE '%%documentos%%' FROM pg_constraint WHERE conname = 'gestao_leituras_lista_ck'")
        self.assertFalse(self.c.fetchone()[0])
