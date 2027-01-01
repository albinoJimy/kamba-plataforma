"""O comprovativo junto da cobranca e os dados bancarios da loja: a revisao `0143` (KAM-402).

| Propriedade | O que se mede |
|---|---|
| nao prova | nem o estado nem o ledger se mexem, e confirmar continua a pedir o valor |
| de quem e | a cobranca e o ficheiro sao do mesmo contacto, da mesma loja |
| nao se perde | dois comprovativos ficam os dois, tambem ao mesmo tempo |
| nao tapa nada | um pagamento retido continua retido depois de chegar um comprovativo |
| o dinheiro | a conta so muda com o codigo escrito pelo dono, e fica na auditoria (o sinal de confianca: `db/tests/test_trust_schema.py`) |

**O nome conta**: deixa linhas na `audit_log`, que as descidas dos ensaios desta suite recusam. Corre
depois do ultimo deles.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import time
import uuid
from pathlib import Path

from tests import factories
from tests.base import alembic, alembic_ok
from tests_pagamentos.base import VALOR
from tests_pagamentos.test_incompletos import ComIncompletos

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_comprovativo_de_transferencia.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
#: IBAN angolanos de ensaio: o algarismo de controlo esta certo, e a conta nao existe.
CODIGO = hashlib.sha256(b"7KQ4M2XD").hexdigest()


def iban_de_ensaio(conta: int) -> str:
    bban = f"{conta:021d}"
    return f"AO{98 - int(bban + '102400') % 97:02d}{bban}"


RAIZ = Path(__file__).resolve().parents[2]
IBAN = iban_de_ensaio(123456)
OUTRO_IBAN = iban_de_ensaio(654321)


class ComTransferencia(ComIncompletos):
    def setUp(self) -> None:
        super().setUp()
        self.semente.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (self.dono,))
        self.addCleanup(self._limpar_ficheiros)
        self.identidade = self.cursor_papel("identity", self.tenant)

    def _limpar_ficheiros(self) -> None:
        for tabela in ("payment_account_changes", "media_assets", "conversations", "tenant_channels"):
            self.semente.execute("SELECT to_regclass(%s) IS NOT NULL", (f"platform.{tabela}",))
            if self.semente.fetchone()[0]:
                self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = ANY(%s::uuid[])", (self._tenants,))

    def ficheiro(self, contacto: str | None = None, classe: str = "media_imagem", estado: str = "armazenado",
                 tenant: str | None = None) -> str:
        tenant = tenant or self.tenant
        contacto = contacto or self.quem_comprou
        asset = str(uuid.uuid4())
        canal = factories.canal(self.semente, tenant)
        self.semente.execute(
            "WITH c AS (INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) VALUES (%s, %s, %s) "
            "RETURNING id) "
            "INSERT INTO platform.media_assets (asset_id, tenant_id, contact_id, conversation_id, wamid, media_id, "
            "classe, estado, storage_ref, sha256, size) "
            "SELECT %s, %s, %s, c.id, %s, 'm', %s, %s, 'ref', repeat('0', 64), 10 FROM c",
            (tenant, contacto, canal, asset, tenant, contacto, f"wamid.{asset}", classe, estado))
        return asset

    def anexar(self, asset: str, cobranca: str | None = None, contacto: str | None = None, cursor=None) -> str:
        cursor = cursor or self.cursor
        cursor.execute(
            "SELECT platform.manual_anexar(%s, %s, %s)", (cobranca or self.cobranca, contacto or self.quem_comprou, asset))
        return cursor.fetchone()[0]

    def comprovativos(self, cobranca: str | None = None) -> set[str]:
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "SELECT evidencia_ref FROM platform.manual_confirmations "
            "WHERE charge_id = %s AND fase = 'comprovativo_cliente'", (cobranca or self.cobranca,))
        return {linha[0] for linha in self.semente.fetchall()}

    def estado(self, cobranca: str | None = None) -> str:
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute("SELECT estado FROM platform.payment_charges WHERE id = %s", (cobranca or self.cobranca,))
        return self.semente.fetchone()[0]


class TestComprovativo(ComTransferencia):
    def test_fica_ligado_e_nao_prova_nada(self) -> None:
        self.semente.execute("SELECT count(*) FROM platform.payment_events WHERE charge_id = %s", (self.cobranca,))
        [antes] = self.semente.fetchone()
        asset = self.ficheiro()
        self.assertEqual(self.anexar(asset), "associado")
        self.assertEqual(self.comprovativos(), {f"nao_prova:{asset}"})
        self.assertEqual(self.estado(), "emitida")
        self.semente.execute("SELECT count(*) FROM platform.payment_events WHERE charge_id = %s", (self.cobranca,))
        self.assertEqual(self.semente.fetchone()[0], antes, "o ledger nao se mexe")

    def test_confirmar_continua_a_pedir_o_valor(self) -> None:
        self.declarar(self.cobranca, self.quem_comprou, "d1")
        self.assertEqual(self.anexar(self.ficheiro()), "associado")
        self.assertEqual(self.receber(self.cobranca, self.dono, VALOR - 1)[1:3], ("rejeita", "valor_nao_bate"))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.receber(self.cobranca, self.dono, VALOR)[1], "confirma")

    def test_nao_encurta_a_espera_que_a_kamba_ve(self) -> None:
        """A consola de quem decide (KAM-484) conta desde a declaracao, e nao desde o ultimo ficheiro."""
        self.declarar(self.cobranca, self.quem_comprou, "d1")
        self.confirmar(self.cursor, self.tenant)
        self.envelhecer(self.cobranca, 30)
        self.assertEqual(self.anexar(self.ficheiro()), "associado")
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute("SELECT platform.breakglass_ler('loja', %s)", (self.tenant,))
        [loja] = self.semente.fetchone()[0]
        self.assertGreaterEqual(max(p["segundos"] for p in loja["por_confirmar"]), 30 * 3600)

    def test_o_mesmo_ficheiro_outra_vez_e_uma_linha(self) -> None:
        asset = self.ficheiro()
        self.assertEqual([self.anexar(asset), self.anexar(asset)], ["associado", "repetido"])
        self.assertEqual(len(self.comprovativos()), 1)

    def test_um_que_ainda_nao_se_descarregou_tambem_se_liga(self) -> None:
        self.assertEqual(self.anexar(self.ficheiro(estado="pendente")), "associado")

    def test_o_que_nao_se_liga(self) -> None:
        # Enquanto a descarga se repete, a linha fica `pendente`: em `falhou` ja ninguem o vai buscar.
        for estado in ("rejeitado", "falhou"):
            self.assertEqual(self.anexar(self.ficheiro(estado=estado)), "desconhecido")
        self.assertEqual(self.anexar(self.ficheiro(classe="media_audio")), "desconhecido")
        self.assertEqual(self.anexar(self.ficheiro(self.dono)), "desconhecido", "ficheiro de outra pessoa")
        self.assertEqual(self.anexar(self.ficheiro(self.dono), contacto=self.dono), "desconhecido", "cobranca de outra")
        self.assertEqual(self.anexar(self.ficheiro(), self.numerario), "desconhecido", "em dinheiro nao ha comprovativo")
        self.assertEqual(self.anexar(str(uuid.uuid4())), "desconhecido")
        self.assertEqual(self.anexar(self.ficheiro(), str(uuid.uuid4())), "desconhecido")
        self.assertEqual(self.comprovativos(), set())

    def test_uma_loja_nao_liga_na_outra(self) -> None:
        asset = self.ficheiro()
        self.confirmar(self.cursor, self.tenant)
        outra = self.cursor_papel("app", self.criar_tenant())
        self.assertEqual(self.anexar(asset, cursor=outra), "desconhecido")

    def test_a_cobranca_ja_fechada(self) -> None:
        self.declarar(self.cobranca, self.quem_comprou, "d1")
        ja = self.ficheiro()
        self.anexar(ja)
        self.receber(self.cobranca, self.dono, VALOR)
        self.assertEqual(self.anexar(self.ficheiro()), "fechada")
        self.assertEqual(self.anexar(ja), "repetido", "o que ja la estava continua la")

    def test_ha_um_tecto(self) -> None:
        self.assertEqual({self.anexar(self.ficheiro()) for _ in range(10)}, {"associado"})
        self.assertEqual(self.anexar(self.ficheiro()), "cheio")

    def test_a_ficha_que_ficou_depois_de_uma_fusao(self) -> None:
        self.semente.execute(
            "UPDATE platform.contacts SET merged_into = %s, merged_at = now() WHERE contact_id = %s",
            (self.cliente, self.quem_comprou))
        self.addCleanup(factories.desfazer_fusoes, self.semente, self.tenant)
        self.assertEqual(self.anexar(self.ficheiro(self.cliente), contacto=self.cliente), "associado")
        self.assertEqual(self.anexar(self.ficheiro()), "desconhecido", "a ficha antiga ja nao fala")

    def test_dois_ao_mesmo_tempo_ficam_os_dois(self) -> None:
        dois, saidas = [self.ficheiro(), self.ficheiro()], []
        cursores = [self.ligar("app").cursor() for _ in dois]
        for cursor in cursores:
            factories.contexto(cursor, self.tenant)
        juntos = threading.Barrier(2)

        def correr(cursor, asset: str) -> None:
            juntos.wait()
            saidas.append(self.anexar(asset, cursor=cursor))
            cursor.connection.commit()

        fios = [threading.Thread(target=correr, args=par) for par in zip(cursores, dois)]
        for fio in fios:
            fio.start()
        for fio in fios:
            fio.join(20)
        self.assertEqual(saidas, ["associado"] * 2)
        self.assertEqual(self.comprovativos(), {f"nao_prova:{a}" for a in dois})

    def test_a_app_continua_sem_escrever_a_tabela(self) -> None:
        self.assertErroSql(
            "42501", self.cursor,
            "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, canal_msg_id, evidencia_ref) "
            "VALUES (%s, %s, 'comprovativo_cliente', 'x', 'nao_prova:x')", (self.tenant, self.cobranca))

    def test_um_retido_continua_retido(self) -> None:
        """A `confirmador_retirar` lia a ultima linha, e um comprovativo nao decide."""
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1, manual_daily_max_minor=VALOR - 1)
        self.declarar(self.cobranca, self.quem_comprou, "d1")
        self.assertEqual(self.receber(self.cobranca, self.dono, VALOR)[1], "retem")
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "UPDATE platform.payment_charges SET estado = 'expirada' WHERE id = %s", (self.numerario,))

        def retirar() -> str:
            self.identidade.execute("SELECT platform.confirmador_retirar(%s, 'dono')", (self.segundo,))
            return self.identidade.fetchone()[0]

        antes = retirar()
        self.assertEqual(self.anexar(self.ficheiro()), "associado")
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual((antes, retirar()), ("com_retidos", "com_retidos"))


class ComContaBancaria(ComTransferencia):
    def setUp(self) -> None:
        super().setUp()
        self.semente.execute(
            "UPDATE platform.payment_accounts SET estado = 'ativo' WHERE id = %s", (self.conta,))
        self.semente.execute("UPDATE platform.contacts SET papel_mudou_at = NULL WHERE contact_id = %s", (self.dono,))

    def pedir(self, iban: str = IBAN, codigo: str = CODIGO, titular: str = "Loja da Ana, Lda") -> str:
        self.identidade.execute(
            "SELECT platform.conta_bancaria_pedir('BAI', %s, %s, %s)", (titular, iban, codigo))
        [desfecho] = self.identidade.fetchone()
        self.confirmar(self.identidade, self.tenant)
        return desfecho

    def escrever(self, contacto: str | None = None, codigo: str = CODIGO) -> str:
        self.cursor.execute("SELECT platform.conta_bancaria_confirmar(%s, %s)", (codigo, contacto or self.dono))
        [desfecho] = self.cursor.fetchone()
        self.confirmar(self.cursor, self.tenant)
        return desfecho

    def na_conta(self) -> tuple:
        self.semente.execute("SELECT banco, titular, iban FROM platform.payment_accounts WHERE id = %s", (self.conta,))
        return tuple(self.semente.fetchone())


class TestDadosBancarios(ComContaBancaria):
    def test_so_muda_com_o_codigo_escrito_pelo_dono(self) -> None:
        self.assertEqual(self.pedir(), "pedido")
        self.assertEqual(self.na_conta(), (None, None, None), "pedir nao muda nada")
        self.assertEqual(self.escrever(self.segundo), "invalido")
        self.assertEqual(self.escrever(self.quem_comprou), "invalido")
        self.assertEqual(self.escrever(codigo="0" * 64), "invalido")
        self.assertEqual(self.na_conta(), (None, None, None))
        self.assertEqual(self.escrever(), "aplicado")
        self.assertEqual(self.na_conta(), ("BAI", "Loja da Ana, Lda", IBAN))
        self.assertEqual(self.escrever(), "repetido")
        self.semente.execute(
            "SELECT count(*), bool_or(entity_id LIKE '%%' || %s || '%%') FROM platform.audit_log "
            "WHERE tenant_id = %s AND entity = 'payment_accounts'", (IBAN, self.tenant))
        self.assertEqual(tuple(self.semente.fetchone()), (1, False), "a auditoria nao leva o IBAN")

    def test_o_pedido_novo_tira_o_antigo(self) -> None:
        self.pedir()
        novo = hashlib.sha256(b"NOVO2222").hexdigest()
        self.pedir(OUTRO_IBAN, novo)
        self.assertEqual(self.escrever(), "invalido")
        self.assertEqual((self.escrever(codigo=novo), self.na_conta()[2]), ("aplicado", OUTRO_IBAN))

    def test_cancelado_ou_fora_do_prazo_nao_serve(self) -> None:
        self.pedir()
        self.identidade.execute("SELECT platform.conta_bancaria_cancelar()")
        self.assertTrue(self.identidade.fetchone()[0])
        self.confirmar(self.identidade, self.tenant)
        self.assertEqual(self.escrever(), "invalido")
        self.pedir()
        self.semente.execute("UPDATE platform.payment_account_changes SET prazo = now() - interval '1 minute' WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.escrever(), "invalido")

    def test_com_as_confirmacoes_paradas_a_conta_nao_muda(self) -> None:
        self.pedir()
        self.semente.execute(
            "INSERT INTO platform.payment_confirmation_suspensions (tenant_id, operador, motivo) "
            "VALUES (%s, 'ana', 'telefone roubado')", (self.tenant,))
        self.assertEqual((self.escrever(), self.na_conta()[2]), ("paradas", None))
        self.assertEqual(self.pedir(), "paradas")

    def test_um_dono_que_acabou_de_trocar_de_telefone_espera(self) -> None:
        self.pedir()
        self.semente.execute("UPDATE platform.contacts SET papel_mudou_at = now() WHERE contact_id = %s", (self.dono,))
        self.assertEqual((self.escrever(), self.na_conta()[2]), ("dono_recente", None))

    def test_uma_loja_sem_conta_manual_activa(self) -> None:
        self.pedir()
        self.semente.execute("UPDATE platform.payment_accounts SET estado = 'suspenso' WHERE id = %s", (self.conta,))
        self.assertEqual((self.escrever(), self.pedir()), ("sem_conta", "sem_conta"))

    def test_a_base_recusa_um_iban_errado_e_dados_a_meias(self) -> None:
        for errado in (IBAN[:-1] + ("0" if IBAN[-1] != "0" else "1"), "PT50000201231234567890154", IBAN[:-1], "AO"):
            self.assertErroSql(
                "23514", self.identidade,
                "SELECT platform.conta_bancaria_pedir('BAI', 'Ana Silva', %s, %s)", (errado, CODIGO))
        lote = self.cursor_papel("batch")
        self.assertErroSql(
            "23514", lote, "UPDATE platform.payment_accounts SET iban = %s WHERE id = %s", (IBAN, self.conta))

    def test_quem_nao_escreve(self) -> None:
        for papel, sql in (
            ("app", "UPDATE platform.payment_accounts SET iban = NULL"),
            ("app", "SELECT iban FROM platform.payment_account_changes"),
            ("app", f"SELECT platform.conta_bancaria_pedir('BAI', 'Ana', '{IBAN}', '{CODIGO}')"),
            ("identity", f"SELECT platform.conta_bancaria_confirmar('{CODIGO}', '{self.dono}')"),
            ("identity", "UPDATE platform.payment_accounts SET iban = NULL"),
            ("identity", "SELECT codigo_resumo FROM platform.payment_account_changes"),
            ("identity", "SELECT credenciais_ref FROM platform.payment_accounts"),
        ):
            with self.subTest(papel=papel, sql=sql):
                self.assertErroSql("42501", self.cursor_papel(papel, self.tenant), sql)


class ComSinais(ComContaBancaria):
    """Uma loja aberta: so depois disso uma mudanca de conta deixa sinal."""

    CONFIRMADA = "mudanca_de_conta_confirmada"
    OUTRA = "mudanca_de_conta"

    def setUp(self) -> None:
        super().setUp()
        factories.contexto(self.semente, self.tenant)
        factories.aceitar_contratos_vigentes(self.semente, self.tenant)
        # Vazia como a de uma loja nova (KAM-595), e antes de abrir: depois, mudar o texto e um sinal.
        self.semente.execute("UPDATE platform.payment_accounts SET manual_instrucoes = NULL WHERE id = %s", (self.conta,))
        self.semente.execute("UPDATE platform.tenants SET estado = 'ativo' WHERE id = %s", (self.tenant,))
        self.addCleanup(self.repor_a_base)

    def repor_a_base(self) -> None:
        """Os ensaios de descida da suite correm depois: a `0143` recusa com um IBAN, e a `0156` com um destes sinais.
        A `ts_signal` e append-only: os *triggers* desligam-se e voltam, como estavam, na mesma instrucao."""
        self.cursor.connection.rollback()
        self.identidade.connection.rollback()
        self.semente.execute(
            "UPDATE platform.payment_accounts SET banco = NULL, titular = NULL, iban = NULL WHERE id = %s", (self.conta,))
        self.semente.execute(
            "DO $$ BEGIN ALTER TABLE platform.ts_signal DISABLE TRIGGER USER; "
            f"DELETE FROM platform.ts_signal WHERE tenant_id = '{self.tenant}'; "
            "ALTER TABLE platform.ts_signal ENABLE TRIGGER USER; "
            "ALTER TABLE platform.ts_signal ENABLE ALWAYS TRIGGER ts_signal_confirmada; END $$")

    def sinais(self) -> list[tuple]:
        self.semente.execute(
            "SELECT tipo, severidade, detalhe FROM platform.ts_signal WHERE tenant_id = %s ORDER BY criado_at, id",
            (self.tenant,))
        return [tuple(linha) for linha in self.semente.fetchall()]

    def mudar(self, iban: str = IBAN) -> None:
        codigo = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
        self.assertEqual((self.pedir(iban, codigo), self.escrever(codigo=codigo)), ("pedido", "aplicado"))


class TestPorSms(ComSinais):
    """KAM-616: com o numero do dono igual ao da loja, o codigo vai por SMS e escreve-se no painel."""

    DE_FORA = "d" * 64
    CERTO, OUTRO = "e" * 64, "f" * 64

    def setUp(self) -> None:
        super().setUp()
        self.DA_LOJA = os.urandom(32).hex()
        self.semente.execute(
            "UPDATE platform.onboarding_case SET fase = 'activo', phone_hmac = decode(%s, 'hex') WHERE tenant_id = %s RETURNING id::text",
            (self.DA_LOJA, self.tenant))
        [self.caso] = self.semente.fetchone()
        self.semente.execute(
            "INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, numero_confirmado) VALUES (%s, %s, 'pronto', true)",
            (self.caso, self.tenant))
        self.semente.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (self.dono,))
        self.addCleanup(self.semente.execute, "DELETE FROM platform.onboarding_guia WHERE onboarding_id = %s", (self.caso,))

    def painel(self, sql: str, *argumentos: object) -> object:
        self.identidade.execute(sql, argumentos)
        [valor] = self.identidade.fetchone()
        self.confirmar(self.identidade, self.tenant)
        return valor

    def no_numero(self) -> bool:
        return self.painel("SELECT platform.dono_no_numero_da_loja()")

    def mandar(self, hmac: str = CERTO, iban: str = IBAN) -> str:
        self.assertEqual(self.pedir(iban), "pedido")
        pedido = self.painel("SELECT id::text FROM platform.payment_account_changes WHERE aplicado_at IS NULL")
        self.assertIs(self.painel("SELECT platform.conta_bancaria_sms_guardar(%s, %s)", pedido, hmac), True)
        return pedido

    def conferir(self, pedido: str, hmac: str = CERTO) -> str:
        return self.painel("SELECT platform.conta_bancaria_confirmar_por_sms(%s, %s)", pedido, hmac)

    def trocar(self, hmac: str, ha: str, estado: str = "feita") -> None:
        self.semente.execute(
            "INSERT INTO platform.owner_phone_changes (tenant_id, pedido, telefone_hmac, owner_channel_wa, prazo, estado, contact_id, decidido_at) "
            "VALUES (%s, %s, %s, false, now(), %s, %s, now() - %s::interval)",
            (self.tenant, uuid.uuid4().hex, hmac, estado, self.dono, ha))

    def test_so_quando_o_numero_do_dono_e_o_da_loja(self) -> None:
        self.assertTrue(self.no_numero())
        self.trocar(self.DE_FORA, "5 days", estado="cancelada")
        self.assertTrue(self.no_numero(), "uma troca que nao se fez nao conta")
        self.trocar(self.DE_FORA, "4 days")
        self.assertFalse(self.no_numero())
        self.trocar(self.DA_LOJA, "3 days")
        self.assertTrue(self.no_numero(), "voltou ao numero da loja")
        for fase, sim in (("aguarda_teste", False), ("activo", True)):
            self.semente.execute("UPDATE platform.onboarding_case SET fase = %s WHERE id = %s", (fase, self.caso))
            self.assertIs(self.no_numero(), sim, fase)
        self.semente.execute("UPDATE platform.onboarding_guia SET numero_confirmado = false WHERE onboarding_id = %s", (self.caso,))
        self.assertFalse(self.no_numero(), "sem o numero conferido com a Meta, na duvida nao")

    def test_o_codigo_certo_muda_a_conta_e_diz_por_onde(self) -> None:
        pedido = self.mandar()
        self.assertEqual(self.na_conta(), (None, None, None))
        self.assertEqual(self.conferir(pedido), "aplicado")
        self.assertEqual(self.na_conta()[2], IBAN)
        self.assertEqual(self.conferir(pedido), "invalido", "uma vez so")
        self.semente.execute(
            "SELECT contact_id::text, sms_hmac FROM platform.payment_account_changes WHERE id = %s", (pedido,))
        self.assertEqual(tuple(self.semente.fetchone()), (self.dono, self.CERTO))
        self.semente.execute(
            "SELECT actor_type, actor_id FROM platform.audit_log WHERE tenant_id = %s AND entity = 'payment_accounts' "
            "ORDER BY id DESC LIMIT 1", (self.tenant,))
        self.assertEqual(tuple(self.semente.fetchone()), ("owner", self.dono))
        self.assertEqual([tipo for tipo, _, _ in self.sinais()], [self.CONFIRMADA])

    def test_cinco_tentativas_e_o_codigo_certo_ja_nao_serve(self) -> None:
        pedido = self.mandar()
        self.assertEqual([self.conferir(pedido, self.OUTRO) for _ in range(5)], ["errado"] * 4 + ["invalido"])
        self.assertIs(self.painel("SELECT sms_prazo <= now() FROM platform.payment_account_changes WHERE id = %s", pedido), True)
        self.assertEqual((self.conferir(pedido), self.na_conta()[2]), ("invalido", None))

    def test_o_codigo_de_um_pedido_nao_confirma_outro(self) -> None:
        primeiro = self.mandar()
        segundo = self.mandar(self.OUTRO)
        self.assertEqual((self.conferir(primeiro), self.conferir(segundo)), ("invalido", "errado"))
        self.assertIs(
            self.painel("SELECT platform.conta_bancaria_sms_guardar(%s, %s)", segundo, self.CERTO), False, "um codigo por pedido")
        self.assertEqual(self.na_conta()[2], None)

    def test_fora_do_prazo_ou_cancelado(self) -> None:
        pedido = self.mandar()
        self.semente.execute("SELECT sms_prazo - now() BETWEEN interval '4 minutes' AND interval '5 minutes' FROM platform.payment_account_changes WHERE id = %s", (pedido,))
        self.assertEqual(self.semente.fetchone()[0], True)
        self.semente.execute("UPDATE platform.payment_account_changes SET sms_prazo = now() - interval '1 minute' WHERE id = %s", (pedido,))
        self.assertEqual(self.conferir(pedido), "invalido")
        pedido = self.mandar()
        self.painel("SELECT platform.conta_bancaria_cancelar()")
        self.assertEqual(self.conferir(pedido), "invalido")

    def test_as_barreiras_da_confirmacao_sao_as_mesmas(self) -> None:
        pedido = self.mandar()
        self.semente.execute("UPDATE platform.contacts SET papel_mudou_at = now() WHERE contact_id = %s", (self.dono,))
        self.assertEqual(self.conferir(pedido), "dono_recente")
        self.semente.execute("UPDATE platform.contacts SET papel_mudou_at = NULL WHERE contact_id = %s", (self.dono,))
        self.semente.execute("UPDATE platform.payment_accounts SET estado = 'suspenso' WHERE id = %s", (self.conta,))
        self.assertEqual(self.conferir(pedido), "sem_conta")
        self.semente.execute("UPDATE platform.payment_accounts SET estado = 'ativo' WHERE id = %s", (self.conta,))
        parar = self.cursor_papel("breakglass", self.tenant)
        parar.execute("SELECT platform.confirmacoes_suspender(NULL, 'telefone roubado', 'ana')")
        parar.connection.commit()
        self.assertEqual((self.conferir(pedido), self.na_conta()[2]), ("paradas", None))

    def test_quem_muda_de_numero_a_meio_volta_ao_whatsapp(self) -> None:
        pedido = self.mandar()
        self.trocar(self.DE_FORA, "2 days")
        self.assertEqual((self.conferir(pedido), self.na_conta()[2]), ("invalido", None))
        self.pedir()
        novo = self.painel("SELECT id::text FROM platform.payment_account_changes WHERE aplicado_at IS NULL")
        self.assertIs(self.painel("SELECT platform.conta_bancaria_sms_guardar(%s, %s)", novo, self.CERTO), False)
        self.assertEqual((self.escrever(), self.na_conta()[2]), ("aplicado", IBAN), "e pelo WhatsApp muda, como antes")

    def test_uma_loja_nao_confirma_a_de_outra(self) -> None:
        pedido = self.mandar()
        outra = self.cursor_papel("identity", self.criar_tenant())
        # Com as variaveis das buscas ligadas a mao, a politica do dono da base abre os casos todos: o filtro e o da funcao.
        outra.execute("SELECT set_config('app.registo_busca', 'on', true), set_config('app.guia_busca', 'on', true)")
        for sql, espera in (("SELECT platform.dono_no_numero_da_loja()", False),
                            (f"SELECT platform.conta_bancaria_sms_guardar('{pedido}', '{self.OUTRO}')", False),
                            (f"SELECT platform.conta_bancaria_confirmar_por_sms('{pedido}', '{self.CERTO}')", "invalido"),
                            ("SELECT platform.conta_bancaria_cancelar()", False)):
            outra.execute(sql)
            self.assertEqual(outra.fetchone()[0], espera, sql)
        outra.connection.commit()
        self.assertEqual(self.conferir(pedido), "aplicado")

    def test_quem_nao_escreve_nem_le(self) -> None:
        nada = "00000000-0000-4000-8000-000000000000"
        for papel, sql in (
            ("app", f"SELECT platform.conta_bancaria_confirmar_por_sms('{nada}', '{self.CERTO}')"),
            ("app", f"SELECT platform.conta_bancaria_sms_guardar('{nada}', '{self.CERTO}')"),
            ("app", "SELECT platform.dono_no_numero_da_loja()"),
            ("batch", f"SELECT platform.conta_bancaria_confirmar_por_sms('{nada}', '{self.CERTO}')"),
            ("identity", "SELECT sms_hmac FROM platform.payment_account_changes"),
            ("identity", "UPDATE platform.payment_account_changes SET sms_tentativas = 0"),
        ):
            with self.subTest(papel=papel, sql=sql):
                self.assertErroSql("42501", self.cursor_papel(papel, self.tenant), sql)

    def test_os_limites_sao_os_do_codigo_de_entrada(self) -> None:
        otp = (RAIZ / "packages/core-ts/src/inscricao/otp.ts").read_text(encoding="utf-8")
        revisao = (RAIZ / "db/migrations/versions/0216_conta_confirmada_por_sms.py").read_text(encoding="utf-8")
        for la, ca in (("TENTATIVAS_MAXIMAS", "TENTATIVAS"), ("TTL_MINUTOS", "MINUTOS")):
            self.assertEqual(
                re.search(rf"export const {la} = (\d+);", otp)[1], re.search(rf"^{ca} = (\d+)$", revisao, re.MULTILINE)[1])


class TestQuemEsperaPorQuem(ComContaBancaria):
    """KAM-519: a tranca das confirmacoes antes da linha da loja, em todas as funcoes que pedem as duas."""

    A_TRANCA = "SELECT pg_advisory_xact_lock(hashtextextended('confirmacoes' || ':' || %s, 0))"

    def em_fundo(self, cursor, sql: str, argumentos: tuple) -> tuple[threading.Thread, list]:
        """Corre noutro fio, e volta quando ja esta a espera de outra ligacao."""
        cursor.execute("SET LOCAL statement_timeout = '15s'")
        cursor.execute("SELECT pg_backend_pid()")
        [quem] = cursor.fetchone()
        saida: list = []

        def correr() -> None:
            try:
                cursor.execute(sql, argumentos)
                saida.append(cursor.fetchone()[0])
                cursor.connection.commit()
            except Exception as erro:  # noqa: BLE001 - o ensaio le-o
                saida.append(erro.args[0]["C"])
                cursor.connection.rollback()

        fio = threading.Thread(target=correr)
        fio.start()
        limite = time.monotonic() + 10
        while time.monotonic() < limite:
            self.semente.execute("SELECT cardinality(pg_blocking_pids(%s))", (quem,))
            if self.semente.fetchone()[0]:
                return fio, saida
            time.sleep(0.02)
        fio.join(15)
        self.fail(f"nao ficou a espera: {saida}")

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self.semente.execute, "UPDATE platform.tenants SET owner_contact_id = NULL WHERE id = %s", (self.tenant,))

    def com_a_confirmacao_a_meio(self, cursor, sql: str, argumentos: tuple) -> tuple:
        """`cursor` ja tem a tranca das confirmacoes quando o dono escreve o codigo, e so depois faz o resto."""
        self.pedir()
        cursor.execute(self.A_TRANCA, (self.tenant,))
        fio, saida = self.em_fundo(
            self.cursor_papel("app", self.tenant), "SELECT platform.conta_bancaria_confirmar(%s, %s)", (CODIGO, self.dono))
        try:
            cursor.execute(sql, argumentos)
            [feito] = cursor.fetchone()
            cursor.connection.commit()
        finally:
            cursor.connection.rollback()
            fio.join(15)
        return str(feito), saida

    def test_trocar_o_dono_e_confirmar_a_conta_acabam_os_dois(self) -> None:
        self.assertEqual(
            self.com_a_confirmacao_a_meio(
                self.cursor_papel("identity", self.tenant),
                "SELECT platform.definir_dono(%s, 'troca_de_telefone', true)", (self.segundo,)),
            (self.dono, ["invalido"]), "quem ja nao e o dono nao muda a conta")
        self.assertEqual(self.na_conta(), (None, None, None))

    def test_parar_a_loja_e_confirmar_a_conta_acabam_os_dois(self) -> None:
        """Quem para as confirmacoes tem pressa: o telefone do dono pode estar roubado."""
        parar = self.cursor_papel("breakglass", self.tenant)
        self.assertEqual(
            self.com_a_confirmacao_a_meio(
                parar, "SELECT platform.confirmacoes_suspender(NULL, 'telefone roubado', 'ana')", ()),
            ("loja_suspensa", ["paradas"]))
        self.assertEqual(self.na_conta(), (None, None, None))

    def test_nenhuma_funcao_prende_a_loja_antes_da_tranca(self) -> None:
        """Le o corpo de todas as funcoes, e por isso apanha tambem uma nova. So ve a loja presa as claras: a que
        um `INSERT` prende pela chave estrangeira, ou outra funcao por dentro, so a apanham os ensaios de cima."""
        a_tranca = re.compile(r"hashtextextended\(\s*'confirmacoes'|confirmacoes_suspensas_trancar\(|confirmacao_parada\(")
        a_loja = re.compile(
            r"\b(FROM|JOIN)\s+(platform\.)?tenants\b[^;]*\bFOR\s+(NO\s+KEY\s+UPDATE|UPDATE|SHARE|KEY\s+SHARE)\b"
            r"|\bUPDATE\s+(platform\.)?tenants\b", re.IGNORECASE)
        self.semente.execute(
            "SELECT oid::regprocedure::text, prosrc FROM pg_proc WHERE pronamespace = 'platform'::regnamespace")
        ordens = {}
        for nome, corpo in self.semente.fetchall():
            corpo = re.sub(r"--[^\n]*|/\*.*?\*/", "", corpo, flags=re.DOTALL)
            tranca, loja = a_tranca.search(corpo), a_loja.search(corpo)
            if tranca and loja:
                ordens[nome] = tranca.start() < loja.start()
        self.assertEqual([nome for nome, certa in ordens.items() if not certa], [])
        # As que ja pedem as duas: sem elas, as expressoes deixaram de as reconhecer.
        self.assertLessEqual(
            {"definir_dono", "confirmador_pedir", "conta_bancaria_confirmar", "conta_bancaria_confirmar_por_sms"},
            {nome.removeprefix("platform.").split("(")[0] for nome in ordens})


class TestOSinalDaMudanca(ComSinais):
    """KAM-504: so a mudanca que o dono confirmou, com o mesmo dono ha 30 dias, e `mudanca_de_conta_confirmada`."""

    def test_o_sinal_diz_que_foi_o_dono_e_nada_da_conta(self) -> None:
        self.mudar()
        self.mudar(OUTRO_IBAN)
        self.assertEqual(self.sinais(), [
            (self.CONFIRMADA, "baixa", {"primeira_conta": True}), (self.CONFIRMADA, "baixa", {"primeira_conta": False})])

    def test_quem_ja_recebia_pelas_instrucoes_nao_e_a_primeira_conta(self) -> None:
        self.semente.execute(
            "UPDATE platform.payment_accounts SET manual_instrucoes = 'IBAN antigo' WHERE id = %s", (self.conta,))
        self.mudar()
        self.assertIn((self.CONFIRMADA, "baixa", {"primeira_conta": False}), self.sinais())

    def test_o_dono_mudou_ha_menos_de_30_dias(self) -> None:
        for dias, tipo in ((29, self.OUTRA), (31, self.CONFIRMADA)):
            with self.subTest(dias=dias):
                self.semente.execute(
                    "UPDATE platform.contacts SET papel_mudou_at = now() - make_interval(days => %s) WHERE contact_id = %s",
                    (dias, self.dono))
                self.mudar(iban_de_ensaio(dias))
                self.assertEqual(self.sinais()[-1][0], tipo)

    def test_conta_a_saida_do_dono_anterior(self) -> None:
        """A saga da ao dono novo um `papel_mudou_at` vazio: a data da troca fica so no contacto que saiu."""
        self.semente.execute(
            "UPDATE platform.contacts SET papel_mudou_at = now() - interval '2 days' WHERE contact_id = %s", (self.segundo,))
        self.mudar()
        self.assertEqual(self.sinais(), [(self.OUTRA, "alta", {"fonte": "conta"})])

    def test_por_outro_caminho_e_como_antes(self) -> None:
        self.semente.execute("UPDATE platform.payment_accounts SET banco = 'BAI', titular = 'Ana', iban = %s WHERE id = %s",
                             (IBAN, self.conta))
        self.semente.execute("UPDATE platform.tenants SET nif = '5000000009' WHERE id = %s", (self.tenant,))
        self.assertEqual(self.sinais(), [(self.OUTRA, "alta", {"fonte": "conta"}), (self.OUTRA, "alta", {"fonte": "nif"})])

    def test_o_que_mais_mudar_na_mesma_transaccao_nao_vai_a_boleia(self) -> None:
        """Depois da confirmada, na mesma transaccao, outro destino do dinheiro e outra conta."""
        self.pedir()
        cursor = self.ligar("admin").cursor()
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
        cursor.execute("SELECT platform.conta_bancaria_confirmar(%s, %s)", (CODIGO, self.dono))
        self.assertEqual(cursor.fetchone()[0], "aplicado")
        cursor.execute("UPDATE platform.payment_accounts SET iec = 'outro' WHERE id = %s", (self.conta,))
        cursor.execute("UPDATE platform.payment_accounts SET iban = %s WHERE id = %s", (OUTRO_IBAN, self.conta))
        cursor.execute("UPDATE platform.tenants SET nif = '5000000008' WHERE id = %s", (self.tenant,))
        cursor.connection.commit()
        self.assertEqual(sorted(s[0] for s in self.sinais()), [self.OUTRA] * 3 + [self.CONFIRMADA])

    def test_um_pedido_aplicado_antes_nao_serve_de_prova(self) -> None:
        self.mudar()
        self.mudar(OUTRO_IBAN)
        lote = self.cursor_papel("batch")
        lote.execute("UPDATE platform.payment_accounts SET iban = %s WHERE id = %s", (IBAN, self.conta))
        lote.connection.commit()
        self.assertEqual([s[0] for s in self.sinais()], [self.CONFIRMADA] * 2 + [self.OUTRA])

    def test_nenhum_papel_grava_um_sinal_confirmado(self) -> None:
        for papel in ("app", "batch"):
            with self.subTest(papel=papel):
                self.assertErroSql(
                    "42501", self.cursor_papel(papel, self.tenant),
                    "INSERT INTO platform.ts_signal (tenant_id, tipo, severidade, ref_evento, detalhe, ocorrido_em) "
                    "VALUES (%s, %s, 'baixa', gen_random_uuid(), '{}', now())", (self.tenant, self.CONFIRMADA))
                for sql in ("UPDATE platform.payment_account_changes SET aplicado_at = now()",
                            "INSERT INTO platform.payment_account_changes (tenant_id) VALUES (NULL)"):
                    self.assertErroSql("42501", self.cursor_papel(papel, self.tenant), sql)


def sql_do_painel(ficheiro: str, nome: str) -> str:
    """A consulta que o painel ou o lote fazem, lida do codigo deles, com os `$n` repetidos por ordem."""
    fonte = (Path(__file__).resolve().parents[2] / "services/onboarding-web/src" / ficheiro).read_text(encoding="utf-8")
    return re.search(rf"{nome} = `(.*?)`;", fonte, re.DOTALL)[1]


class TestOQueOPainelLe(ComTransferencia):
    """As consultas do painel e do lote, com o papel de cada um."""

    def ler(self, cursor, ficheiro: str, nome: str, *parametros: object) -> list[tuple]:
        sql = sql_do_painel(ficheiro, nome)
        ordem = [parametros[int(n) - 1] for n in re.findall(r"\$(\d)", sql)]
        cursor.execute(re.sub(r"\$\d", "%s", sql), ordem)
        return [tuple(linha) for linha in cursor.fetchall()]

    def da_lista(self) -> dict[str, tuple]:
        linhas = self.ler(
            self.cursor, "painel/comprovativos.ts", "SQL_COMPROVATIVOS_DA_ENCOMENDA", self.tenant, self.encomenda)
        return {linha[0]: linha[2:] for linha in linhas}

    def do_lote(self, asset: str, encomenda: str | None = None) -> list[tuple]:
        return self.ler(
            self.cursor, "lote/comprovativo.ts", "SQL_COMPROVATIVO", self.tenant, encomenda or self.encomenda, asset)

    def test_a_lista_diz_como_esta_cada_ficheiro(self) -> None:
        imagem, pdf = self.ficheiro(), self.ficheiro(classe="media_documento")
        a_chegar, perdido, parado = (self.ficheiro(estado="pendente") for _ in range(3))
        passado = self.ficheiro()
        ficheiros = (imagem, pdf, a_chegar, perdido, parado, passado)
        self.assertEqual({self.anexar(f) for f in ficheiros}, {"associado"})
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "UPDATE platform.media_assets SET retain_until = now() - interval '1 minute' WHERE asset_id = %s", (passado,))
        self.semente.execute("UPDATE platform.media_assets SET estado = 'falhou' WHERE asset_id = %s", (perdido,))
        self.semente.execute(
            "UPDATE platform.media_assets SET criado_at = now() - interval '4 hours' WHERE asset_id = %s", (parado,))
        self.assertEqual(self.da_lista(), {
            imagem: ("media_imagem", "armazenado"), pdf: ("media_documento", "armazenado"),
            a_chegar: ("media_imagem", "pendente"), perdido: ("media_imagem", "falhou"),
            parado: ("media_imagem", "falhou"),
            passado: ("media_imagem", "apagado"),
        })
        self.semente.execute("DELETE FROM platform.media_assets WHERE asset_id = %s", (imagem,))
        self.assertEqual(self.da_lista()[imagem], (None, "apagado"))

    def test_o_lote_so_da_o_que_esta_junto_a_encomenda(self) -> None:
        junto, solto, a_chegar = self.ficheiro(), self.ficheiro(), self.ficheiro(estado="pendente")
        self.anexar(junto)
        self.anexar(a_chegar)
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual([linha[0] for linha in self.do_lote(junto)], ["ref"])
        self.assertEqual(self.do_lote(solto), [], "uma imagem que ninguem juntou")
        self.assertEqual(self.do_lote(a_chegar), [])
        self.assertEqual(self.do_lote(junto, str(uuid.uuid4())), [], "de outra encomenda")
        self.semente.execute(
            "UPDATE platform.media_assets SET retain_until = now() - interval '1 minute' WHERE asset_id = %s", (junto,))
        self.assertEqual(self.do_lote(junto), [], "fora do prazo")

    def test_a_conta_que_vale_e_a_que_espera(self) -> None:
        def ler(nome: str) -> list[tuple]:
            return self.ler(self.identidade, "painel/conta_bancaria.ts", nome, self.tenant)

        self.semente.execute("UPDATE platform.payment_accounts SET estado = 'ativo' WHERE id = %s", (self.conta,))
        self.assertEqual((ler("SQL_CONTA_ACTUAL"), ler("SQL_CONTA_PEDIDA")), ([(None, None, None)], []))
        self.identidade.execute("SELECT platform.conta_bancaria_pedir('BAI', 'Ana', %s, %s)", (IBAN, CODIGO))
        self.confirmar(self.identidade, self.tenant)
        self.assertEqual([linha[0] for linha in ler("SQL_CONTA_PEDIDA")], [IBAN])

    def test_a_ultima_troca_feita_diz_se_o_dono_escreve_de_fora_da_loja(self) -> None:
        """KAM-595: conta a ultima troca feita da propria loja, e a espera de um dia."""
        def trocar(fora: bool, ha: str, estado: str = "feita", tenant: str | None = None) -> None:
            tenant = tenant or self.tenant
            self.semente.execute(
                "INSERT INTO platform.owner_phone_changes (tenant_id, pedido, telefone_hmac, owner_channel_wa, prazo, estado, contact_id, decidido_at) "
                "VALUES (%s, %s, repeat('a', 64), %s, now(), %s, %s, now() - %s::interval)",
                (tenant, uuid.uuid4().hex, fora, estado, self.criar_contacto(tenant), ha))

        def ler() -> list[tuple]:
            return [(fora, espera is not None)
                    for fora, espera in self.ler(self.identidade, "painel/conta_bancaria.ts", "SQL_FORA_DO_NUMERO_DA_LOJA", self.tenant)]

        trocar(True, "1 hour", tenant=self.criar_tenant())
        self.assertEqual(ler(), [], "a troca de outra loja")
        trocar(True, "3 days")
        self.assertEqual(ler(), [(True, False)])
        trocar(False, "2 days")
        trocar(True, "2 hours", estado="cancelada")
        self.assertEqual(ler(), [(False, False)], "voltou ao numero da loja, e a cancelada nao conta")
        trocar(True, "1 hour")
        self.assertEqual(ler(), [(True, True)])

    def test_por_onde_a_loja_recebe_ve_o_iban_e_o_texto_sem_ler_a_conta_de_outra(self) -> None:
        """KAM-595: o que a faixa do painel le, com o papel do painel."""
        def ler() -> tuple:
            return tuple(self.ler(self.identidade, "painel/conta_bancaria.ts", "SQL_POR_ONDE_RECEBE", self.tenant)[0])

        self.semente.execute("UPDATE platform.payment_accounts SET estado = 'ativo', manual_instrucoes = NULL WHERE id = %s", (self.conta,))
        self.criar_conta(self.criar_tenant(), provider="proxypay_rps")
        self.assertEqual(ler(), (True, False, False, False))
        self.semente.execute("UPDATE platform.payment_accounts SET manual_instrucoes = 'Conta' WHERE id = %s", (self.conta,))
        self.assertEqual(ler(), (True, True, False, False))
        facilitador = self.criar_conta(self.tenant, provider="proxypay_rps")
        self.assertEqual(ler(), (True, True, True, False))
        self.semente.execute("UPDATE platform.payment_accounts SET estado = 'suspenso' WHERE id = %s", (facilitador,))
        self.assertEqual(ler(), (True, True, False, True))


class TestDescida(ComTransferencia):
    def tearDown(self) -> None:
        for cursor in (self.cursor, self.identidade):
            cursor.connection.rollback()
        alembic_ok("upgrade", "head")
        super().tearDown()

    def test_recusa_se_ha_comprovativos_e_volta_atras_sem_eles(self) -> None:
        self.anexar(self.ficheiro())
        for cursor in (self.cursor, self.identidade):
            cursor.connection.commit()
        recusa = alembic("downgrade", ANTES)
        self.assertNotEqual(recusa.returncode, 0)
        self.assertIn("comprovativo(s) ligados a cobrancas", recusa.stdout + recusa.stderr)
        self.semente.execute("DELETE FROM platform.manual_confirmations WHERE fase = 'comprovativo_cliente'")
        self.semente.execute("UPDATE platform.payment_accounts SET banco = NULL, titular = NULL, iban = NULL")
        alembic_ok("downgrade", ANTES)
        self.semente.execute(
            "SELECT pg_get_functiondef('platform.confirmador_retirar(uuid, text)'::regprocedure) LIKE '%%IS NOT NULL%%ORDER%%retem%%',"
            " pg_get_functiondef('platform.ts_mudanca_de_conta()'::regprocedure) LIKE '%%iban%%'")
        self.assertEqual(tuple(self.semente.fetchone()), (False, False))
