"""O registo de auditoria: imutabilidade, cadeia e privilegios (KAM-012).

A tabela existe para uma coisa so: **uma linha escrita aqui nao se altera nem
desaparece**, e se alguem a alterar por fora isso descobre-se. Tudo o que
segue e a verificacao dessa frase, por partes.

O que esta bateria **nao** cobre, e onde esta: as mil insercoes concorrentes
do criterio 3 estao em `db/tests_auditoria_carga/`, pela mesma razao que a
carga de eventos foi separada no KAM-005 — cada mutacao da prova por mutacao
paga o custo da suite inteira, e mil insercoes custam minutos.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import unittest
import uuid

from tests import factories
from tests.base import ComBase

#: «Sem tenant», para distinguir de «o tenant por omissao desta bateria».
#:
#: Um `None` por omissao significava «usa o meu tenant», e com isso nao
#: havia forma de pedir a cadeia de plataforma — o teste que a devia provar
#: escrevia no tenant normal e contava zero. Apanhado pela suite.
PLATAFORMA = object()

#: A genese de uma cadeia: trinta e dois zeros. Ver a revisao 0006.
GENESE = bytes(32)

#: A chave da cadeia de plataforma, para as accoes sem tenant.
CHAVE_DA_PLATAFORMA = "00000000-0000-0000-0000-000000000000"

#: O dominio de `action` (dicionario §3.2, emenda 1.14). **Sao nove**: as sete
#: da revisao `0006` — onde o `audit.read` entra porque o criterio 8 daquele
#: ticket exige que a leitura do registo seja ela propria registada, e chama-lhe
#: assim — mais as duas que a revisao `0038` (KAM-070) acrescenta.
#:
#: **As duas novas sao exigidas por criterio e pelo nome**, e nao por simetria:
#:
#:   privacy.dsar_recusado     criterio 1 — «um pedido de outro BSUID sobre os
#:                             dados de Y devolve 0 dados e **fica
#:                             registado**». O registo e aqui e nao em
#:                             `dsar_requests`: uma linha la com o `contact_id`
#:                             de Y punha no registo de pedidos do titular um
#:                             pedido que o titular nao fez, e tomava a chave de
#:                             unicidade do criterio 8
#:   privacy.dsar_rectificado  criterio 7 — «rectificacao ... escreve no
#:                             `audit_log`»
#:
#: A **aceitacao** e a **conclusao** de um pedido nao levam accao nova: a linha
#: de `dsar_requests` e o registo da primeira e o `concluido_at` da mesma linha e
#: o da segunda, e auditar o que uma tabela ja registra era escrever o mesmo
#: facto em dois sitios que podem divergir.
#:
#: As duas sao **de tenant** e nao de plataforma, ao contrario do `batch.run` e
#: do `breakglass.open`: um pedido do titular chega pelo canal de um tenant, e a
#: linha vai para a cadeia dele.
#:
#: O dicionario autoriza a extensao por escrito — a linha do dominio de `action`
#: diz «Estende-se por migracao» —, e e por isso que a `0038` alarga o `CHECK`
#: em vez de alguem emendar a `0006`. O `downgrade` dela **recusa** se houver
#: linhas `privacy.dsar_*` escritas: o `audit_log` e *append-only* e ninguem tem
#: `DELETE`, pelo que nao ha forma de satisfazer o dominio antigo.
#:
#: **O nome do `test_as_sete_accoes_passam` continua a dizer sete e a lista tem
#: nove**, e nao se renomeia aqui: o teste e do KAM-012, ele conta por
#: `len(ACCOES)` e por isso nao mente no que mede — renomear o teste de outro
#: ticket a meio deste e ruido no diff, pela razao que o
#: `test_x05_catalogo.py` escreve no caso das «vinte e uma». Fica para
#: `docs/dividas-documentais.md`.
ACCOES = (
    "price.update",
    "stock.adjust",
    "payment.manual_confirm",
    "access.conversation",
    "batch.run",
    "breakglass.open",
    "audit.read",
    "privacy.dsar_recusado",
    "privacy.dsar_rectificado",
    # KAM-071 (0042): o hold legal vive no registo (criterio 6, «fica no
    # `audit_log`»). Aplicar e levantar sao dois factos, e o *job* le o estado
    # pela ultima accao de cada alvo — uma tabela de holds era um segundo
    # registo do mesmo facto.
    "retention.hold_aplicado",
    "retention.hold_levantado",
    # A decima segunda, da revisao `0046` (KAM-050, criterio 5): o registo manual de um
    # reembolso por dono ou ops. A mesma extensao por migracao, com a mesma
    # recusa no `downgrade` se houver linhas escritas.
    "order.refund_record",
    # A decima terceira e a decima quarta, da revisao `0048` (KAM-089): cada
    # documento visto e cada campo revelado na fila de revisao, e cada operacao
    # dela recusada (sem papel, sem MFA, parte no caso). A mesma extensao por
    # migracao, com a mesma recusa no `downgrade` se houver linhas escritas.
    "review.acesso",
    "review.recusa",
    # A decima quinta e a decima sexta, da revisao dos KPIs de churn (KAM-117,
    # criterio 6): zerar e repor o orcamento da chave LiteLLM de um dormente. A
    # mesma extensao por migracao, com a mesma recusa no `downgrade` se houver
    # linhas escritas.
    "llm.orcamento_zerado",
    "llm.orcamento_reposto",
    # A decima setima, da revisao da confianca gradual (KAM-096): cada
    # alteracao do nivel ou do tecto de um tenant, escrita pelo *trigger*
    # `trust_level_auditado`. A mesma extensao por migracao, com a mesma recusa
    # no `downgrade` se houver linhas escritas.
    "trust.tecto",
    # A decima oitava e a decima nona, da revisao `0066` (KAM-072): uma versao
    # nova de um segredo passou a actual, e a anterior foi retirada do anel. Na
    # cadeia de plataforma, com o identificador do segredo e a versao, nunca o
    # valor. A mesma extensao por migracao, com a mesma recusa no `downgrade`.
    "secret.rotate",
    "secret.revoke",
    # A vigesima, da revisao `0082` (KAM-206): o dono viu o contacto de uma
    # encomenda, mascarado. Escrita pelo `kamba_identity`, na transaccao da
    # decifra (decisao do fundador de 2026-11-20, opcao A), com o `order_id` e
    # nunca o telefone. A mesma recusa no `downgrade` se houver linhas.
    "order.contact_view",
    # A vigesima primeira, da revisao `0086` (KAM-233): o processo de lote
    # decifrou os telefones de um contacto para o pacote do titular. Escrita pelo
    # `kamba_identity`, na transaccao da decifra (decisoes do fundador de
    # 2026-11-21 e 2026-11-22), com o `contact_id` e nunca o telefone. A mesma
    # recusa no `downgrade` se houver linhas.
    "privacy.telefones_exportados",
    # A vigesima segunda, da revisao `0093` (KAM-259): o fecho de uma sessao de
    # acesso de excepcao a um host, par do `breakglass.open`. Escrita na cadeia
    # de plataforma pela porta `breakglass_registar`, so pelo
    # `kamba_breakglass`. A mesma recusa no `downgrade` se houver linhas.
    "breakglass.close",
    # A vigesima terceira, da revisao `0099` (KAM-263): uma accao de uma sessao
    # aberta (o estado, os registos, o reinicio ou a entrada num contentor),
    # escrita pelo portao antes de a accao correr, pela mesma porta. A mesma
    # recusa no `downgrade` se houver linhas.
    "breakglass.action",
    # A vigesima quarta, da revisao das definicoes da loja (KAM-425): cada
    # escolha que uma loja muda, escrita pelo *trigger* `tenant_settings_auditado`.
    # A mesma extensao por migracao, com a mesma recusa no `downgrade`.
    "settings.update",
    # A vigesima quinta e a vigesima sexta, da revisao das devolucoes e do extracto
    # (KAM-404): o que o dono decide sobre um caso de reembolso, e a que encomenda diz que
    # pertence uma entrada do banco. Escrevem-nas os *triggers* das duas tabelas. A mesma
    # extensao por migracao, com a mesma recusa no `downgrade`.
    "refund.decide",
    "bank_entry.settle",
    # A vigesima setima, da revisao `0121` (KAM-394): o dono viu por inteiro um numero que
    # o cliente deixou. Escrita pelo `kamba_identity`, na transaccao da decifra, e nunca com
    # o numero. A mesma recusa no `downgrade` se houver linhas.
    "order.contact_number_view",
    # A vigesima oitava, da revisao das moradas (KAM-395): o dono viu a morada de uma
    # encomenda, em claro. Escreve-a o `kamba_identity` na transaccao da decifra, como o
    # `order.contact_view`, e com a mesma recusa no `downgrade`.
    "order.address_view",
    # As quatro da revisao do painel de gestao (KAM-411): a loja libertou ou prolongou uma reserva,
    # corrigiu uma encomenda, ou abriu a ficha de um cliente. A mesma recusa no `downgrade`.
    "reservation.release",
    "reservation.extend",
    "order.correct",
    "customer.record_view",
    # A loja aceitou ou recusou uma encomenda (KAM-432).
    "order.owner_decide",
    # O nome ou a categoria de um produto mudou (KAM-454).
    "product.update",
)

#: O dominio de `actor_type`.
TIPOS_DE_ATOR = ("contact", "owner", "staff", "agent", "system")

#: Os campos do `row_hash`, por ordem. A mesma tupla da revisao 0006 — e a
#: duplicacao e deliberada: se o hash muda de forma, estes testes tem de
#: falhar, e nao de acompanhar.
CAMPOS_DO_ROW_HASH = (
    "prev_hash", "criado_at", "tenant_id", "actor_type", "actor_id", "action",
    "entity", "entity_id", "turn_id", "payload_hash",
)


def row_hash(prev: bytes, criado_at, tenant, actor_type, actor_id, action, entity,
             entity_id, turn_id, payload_hash: bytes) -> bytes:
    """A formula do elo, reimplementada **em Python**.

    Nao chama a funcao SQL de proposito: uma verificacao que use a mesma
    implementacao que escreveu o valor nao verifica nada. O separador e o
    `chr(31)` e os `bytea` entram em hexadecimal, como o SQL faz.
    """
    partes = (
        prev.hex(),
        criado_at.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f"),
        "" if tenant is None else str(tenant),
        actor_type, actor_id, action, entity, entity_id,
        "" if turn_id is None else turn_id,
        payload_hash.hex(),
    )
    return hashlib.sha256("\x1f".join(partes).encode("utf-8")).digest()


class ComAuditoria(ComBase):
    """Um tenant e um atalho para escrever linhas de auditoria."""

    def setUp(self) -> None:
        super().setUp()
        self.ligacao = self.ligar("admin")
        self.cursor = self.ligacao.cursor()
        self.tenant = factories.tenant(self.cursor)

    def escrever(self, tenant=None, actor_type="staff", actor_id="op-1",
                 action="price.update", entity="produto", entity_id="sku-1",
                 turn_id=None, payload=b"x", cursor=None) -> bytes:
        alvo = cursor or self.cursor
        alvo.execute(
            "SELECT platform.audit_append(%s, %s, %s, %s, %s, %s, %s, sha256(%s))",
            (self._tenant(tenant), actor_type, actor_id,
             action, entity, entity_id, turn_id, payload),
        )
        alvo.fetchall()
        # A funcao devolve `void`: o recibo e a propria linha. Quem quer o
        # hash le-o com o papel que le o registo — e e por isso que este
        # auxiliar o vai buscar com o cursor de admin, e nao ao retorno.
        return self.cabeca(tenant)

    def _tenant(self, pedido):
        """`None` e «o meu»; `PLATAFORMA` e «nenhum»."""
        if pedido is PLATAFORMA:
            return None
        return self.tenant if pedido is None else pedido

    def linhas(self, tenant=None) -> list:
        self.cursor.execute(
            "SELECT id, tenant_id, actor_type, actor_id, action, entity, entity_id, "
            "       turn_id, payload_hash, prev_hash, row_hash, criado_at "
            "  FROM platform.audit_log "
            " WHERE tenant_id IS NOT DISTINCT FROM %s ORDER BY id",
            (self._tenant(tenant),),
        )
        return [tuple(linha) for linha in self.cursor.fetchall()]

    def cabeca(self, tenant=None):
        self.cursor.execute(
            "SELECT last_hash FROM platform.audit_heads "
            " WHERE chave = coalesce(%s::uuid, %s::uuid)",
            (self._tenant(tenant), CHAVE_DA_PLATAFORMA),
        )
        linha = self.cursor.fetchone()
        return bytes(linha[0]) if linha else None



def _desligar(cursor) -> None:
    """Desliga o trigger de imutabilidade, **guardando o que estava**.

    A primeira versao religava-o sempre com `ENABLE ALWAYS`, e isso era um
    defeito com alcance: e DDL confirmado, pelo que **reparava** na base viva
    qualquer regressao do esquema e escondia-a de todos os testes que
    corressem a seguir. Foi assim que a mutacao «o trigger deixa de ser
    ALWAYS» passou despercebida. Apanhado pela revisao adversarial.
    """
    cursor.execute(
        "SELECT tgenabled::text FROM pg_trigger "
        " WHERE tgrelid = 'platform.audit_log'::regclass "
        "   AND tgname = 'audit_log_sem_update_nem_delete'"
    )
    _ESTADO_DO_TRIGGER["sem_update_nem_delete"] = cursor.fetchone()[0]
    cursor.execute(
        "ALTER TABLE platform.audit_log DISABLE TRIGGER audit_log_sem_update_nem_delete"
    )


def _religar(cursor) -> None:
    """Repoe o estado lido pelo `_desligar`, e nao o estado que se desejava."""
    marca = _ESTADO_DO_TRIGGER.get("sem_update_nem_delete", "A")
    palavra = {"A": "ENABLE ALWAYS", "R": "ENABLE REPLICA", "D": "DISABLE"}.get(
        marca, "ENABLE"
    )
    cursor.execute(
        f"ALTER TABLE platform.audit_log {palavra} TRIGGER audit_log_sem_update_nem_delete"
    )


#: O que o `_desligar` leu, para o `_religar` repor.
_ESTADO_DO_TRIGGER: dict = {}


class TestOEsquemaAntesDeTudo(ComAuditoria):
    """As propriedades do esquema, lidas **antes** de qualquer limpeza correr.

    Esta classe comeca por `TestO` para correr cedo na ordem alfabetica do
    `unittest`, e a razao e a licao da revisao adversarial: um auxiliar de
    limpeza que repoe DDL repara regressoes na base viva, e tudo o que corre
    depois dele ve o esquema reparado.
    """

    def test_os_tres_triggers_estao_marcados_ALWAYS(self) -> None:
        marcas = dict(
            self.consultar(
                "SELECT tgname::text, tgenabled::text FROM pg_trigger "
                " WHERE tgrelid = 'platform.audit_log'::regclass AND NOT tgisinternal"
            )
        )
        self.assertEqual(
            marcas,
            {
                "audit_log_encadear": "A",
                "audit_log_sem_update_nem_delete": "A",
                "audit_log_sem_truncate": "A",
            },
            "um trigger de origem ('O') e contornado por session_replication_role",
        )


class TestOChamadorNaoEscolhe(ComAuditoria):
    """O achado C1: o papel da aplicacao forjava uma linha encadeada.

    Tinha `INSERT` de tabela inteira — incluindo `criado_at` — e
    `SELECT`/`UPDATE` em `audit_heads`. Com isso lia a cabeca, escrevia uma
    linha correctamente encadeada com a data que quisesse, avancava a cabeca,
    e o verificador respondia «cadeia intacta».
    """

    def setUp(self) -> None:
        super().setUp()
        self.ligacao.commit()
        self.addCleanup(self._limpar_tudo)
        self.cursor_app = self.ligar("app").cursor()
        self.cursor_app.execute(
            "SELECT set_config('app.tenant_id', %s, false)", (self.tenant,)
        )

    def test_a_aplicacao_nao_escreve_o_criado_at(self) -> None:
        self.assertErroSql(
            "42501", self.cursor_app,
            "INSERT INTO platform.audit_log "
            "(criado_at, tenant_id, actor_type, actor_id, action, entity, entity_id, "
            " payload_hash) VALUES (timestamptz '2020-01-01', %s, 'staff','f',"
            "'price.update','p','1', sha256('x'))",
            (self.tenant,),
        )

    def test_a_aplicacao_nao_escreve_os_hashes(self) -> None:
        for coluna in ("prev_hash", "row_hash"):
            with self.subTest(coluna=coluna):
                self.assertErroSql(
                    "42501", self.cursor_app,
                    f"INSERT INTO platform.audit_log "
                    f"(tenant_id, actor_type, actor_id, action, entity, entity_id, "
                    f" payload_hash, {coluna}) VALUES (%s,'staff','f','price.update',"
                    f"'p','1', sha256('x'), sha256('y'))",
                    (self.tenant,),
                )

    def test_a_aplicacao_nao_toca_na_cabeca_da_cadeia(self) -> None:
        for sql in (
            "SELECT last_hash FROM platform.audit_heads",
            "UPDATE platform.audit_heads SET last_hash = sha256('x')",
            "INSERT INTO platform.audit_heads (tenant_id, last_hash) "
            "VALUES (NULL, sha256('x'))",
        ):
            with self.subTest(sql=sql.split()[0]):
                self.assertErroSql("42501", self.cursor_app, sql)

    def test_escrever_directamente_na_tabela_da_a_mesma_cadeia(self) -> None:
        """A consequencia do desenho: o `INSERT` directo deixa de ser um ataque.

        Com o trigger a escrever a cadeia, inserir sem passar pela funcao da
        exactamente o mesmo resultado — e e por isso que o `audit_append` pode
        ser `SECURITY INVOKER` sem guardar propriedade nenhuma.
        """
        self.escrever(cursor=self.cursor_app)
        self.cursor_app.execute(
            "INSERT INTO platform.audit_log "
            "(tenant_id, actor_type, actor_id, action, entity, entity_id, payload_hash) "
            "VALUES (%s,'staff','directo','price.update','produto','sku-9', sha256('d'))",
            (self.tenant,),
        )
        self.cursor_app.connection.commit()
        linhas = self.linhas()
        self.assertEqual(len(linhas), 2)
        self.assertEqual(bytes(linhas[1][9]), bytes(linhas[0][10]))

    def test_o_criado_at_e_do_servidor_e_nao_do_chamador(self) -> None:
        import datetime as _dt

        antes = _dt.datetime.now(_dt.timezone.utc)
        self.escrever(cursor=self.cursor_app)
        self.cursor_app.connection.commit()
        (linha,) = self.linhas()
        self.assertGreaterEqual(linha[11], antes - _dt.timedelta(seconds=5))

    def _limpar_tudo(self) -> None:
        cursor = self.ligar("admin").cursor()
        _desligar(cursor)
        cursor.execute("DELETE FROM platform.audit_log")
        _religar(cursor)
        cursor.execute("DELETE FROM platform.audit_heads")
        cursor.execute("DELETE FROM platform.tenants WHERE id = %s", (self.tenant,))
        cursor.connection.commit()


class TestTextoNaoCabe(ComAuditoria):
    """O criterio 7, pela coluna certa.

    O que havia provava que `payload_hash` e `bytea(32)` — mas o `entity_id`
    era `text` sem limite, e nada impedia que uma mensagem inteira fosse
    escrita nele. Um tecto nao prova que o conteudo nao e texto; prova que
    **nao cabe** uma conversa. Apanhado pela revisao adversarial.
    """

    def test_uma_conversa_nao_cabe_em_nenhuma_coluna_de_texto(self) -> None:
        conversa = "a" * 257
        for coluna, valores in (
            ("actor_id", (self.tenant, "staff", conversa, "price.update", "p", "1", None)),
            ("entity", (self.tenant, "staff", "o", "price.update", conversa, "1", None)),
            ("entity_id", (self.tenant, "staff", "o", "price.update", "p", conversa, None)),
            ("turn_id", (self.tenant, "staff", "o", "price.update", "p", "1", conversa)),
        ):
            with self.subTest(coluna=coluna):
                self.assertErroSql(
                    "23514", self.cursor,
                    "SELECT platform.audit_append(%s,%s,%s,%s,%s,%s,%s, sha256('x'))",
                    valores,
                )

    def test_o_payload_hash_tem_de_ser_de_32_bytes(self) -> None:
        self.assertErroSql(
            "23514", self.cursor,
            "SELECT platform.audit_append(%s,'staff','o','price.update','p','1',NULL,"
            "'\\x00'::bytea)",
            (self.tenant,),
        )


class TestImutabilidade(ComAuditoria):
    """O criterio 1: `UPDATE`, `DELETE` e `TRUNCATE` falham para tres papeis.

    **Falham tambem para o dono**, e isso nao vem do `REVOKE`: vem do
    *trigger*. O `REVOKE` tira o privilegio a quem o tem por omissao; o dono
    da tabela tem-no sempre. Medido na revisao 0006.
    """

    def test_o_dono_nao_altera_nem_apaga(self) -> None:
        self.escrever()
        for sql in (
            "UPDATE platform.audit_log SET actor_id = 'outro'",
            "DELETE FROM platform.audit_log",
            "TRUNCATE platform.audit_log",
        ):
            with self.subTest(sql=sql.split()[0]):
                self.assertErroSql("23000", self.cursor, sql)

    def test_a_aplicacao_e_o_batch_tambem_nao(self) -> None:
        self.escrever()
        self.ligacao.commit()
        self.addCleanup(self._limpar)
        for identidade in ("app", "batch"):
            cursor = self.ligar(identidade).cursor()
            if identidade == "app":
                cursor.execute("SELECT set_config('app.tenant_id', %s, false)", (self.tenant,))
            for sql in (
                "UPDATE platform.audit_log SET actor_id = 'outro'",
                "DELETE FROM platform.audit_log",
                "TRUNCATE platform.audit_log",
            ):
                with self.subTest(identidade=identidade, sql=sql.split()[0]):
                    # 42501 quando o privilegio falta, 23000 quando o trigger
                    # recusa. Os dois sao «nao passou», e o teste nao escolhe
                    # por ele qual e — escolhe o que o servidor disser, desde
                    # que a linha fique.
                    with self.assertRaises(Exception):
                        cursor.execute(sql)
                    cursor.execute("ROLLBACK")
        self.assertEqual(len(self.linhas()), 1, "a linha tem de sobreviver aos seis ataques")

    def test_o_session_replication_role_nao_contorna_o_trigger(self) -> None:
        """O que a medicao da revisao 0006 mudou no criterio 5.

        O bloco do ticket propoe adulterar uma linha com
        `session_replication_role = replica`. Medido: isso contorna um
        *trigger* normal, e **nao** contorna um `ENABLE ALWAYS`. Escolheu-se o
        `ALWAYS`, pelo que este caminho de adulteracao deixou de existir — e
        este teste e o que o prende.
        """
        self.escrever()
        self.cursor.execute("SET session_replication_role = replica")
        self.assertErroSql(
            "23000", self.cursor, "UPDATE platform.audit_log SET actor_id = 'adulterado'"
        )
        self.cursor.execute("SET session_replication_role = origin")
        self.assertEqual(self.linhas()[0][3], "op-1")

    def _limpar(self) -> None:
        cursor = self.ligar("admin").cursor()
        _desligar(cursor)
        cursor.execute("DELETE FROM platform.audit_log")
        _religar(cursor)
        cursor.execute("DELETE FROM platform.audit_heads")
        cursor.connection.commit()

class TestCadeia(ComAuditoria):
    """O criterio 2: `payload_hash` sobre o JSON, `row_hash = H(prev || campos)`."""

    def test_o_primeiro_elo_parte_da_genese(self) -> None:
        self.escrever()
        (linha,) = self.linhas()
        self.assertEqual(bytes(linha[9]), GENESE)

    def test_cada_elo_aponta_para_o_anterior(self) -> None:
        for n in range(4):
            self.escrever(entity_id=f"sku-{n}")
        linhas = self.linhas()
        self.assertEqual(len(linhas), 4)
        for anterior, seguinte in zip(linhas, linhas[1:]):
            self.assertEqual(bytes(seguinte[9]), bytes(anterior[10]))

    def test_o_row_hash_recalcula_se_em_python(self) -> None:
        """A verificacao independente: a formula, reimplementada deste lado."""
        self.escrever(turn_id="t-1")
        self.escrever(entity_id="sku-2")
        for linha in self.linhas():
            with self.subTest(id=linha[0]):
                self.assertEqual(
                    bytes(linha[10]),
                    row_hash(bytes(linha[9]), linha[11], linha[1], linha[2], linha[3],
                             linha[4], linha[5], linha[6], linha[7], bytes(linha[8])),
                )

    def test_a_cabeca_e_o_ultimo_elo(self) -> None:
        self.escrever()
        ultimo = self.escrever(entity_id="sku-2")
        self.assertEqual(self.cabeca(), ultimo)

    def test_duas_cadeias_nao_se_misturam(self) -> None:
        outro = factories.tenant(self.cursor)
        self.escrever()
        self.escrever(tenant=outro)
        self.escrever(entity_id="sku-2")
        self.assertEqual(len(self.linhas()), 2)
        self.assertEqual(len(self.linhas(outro)), 1)
        # O primeiro elo de cada cadeia parte da genese, e nao do ultimo elo
        # da outra — que e o defeito que uma cadeia global teria.
        self.assertEqual(bytes(self.linhas(outro)[0][9]), GENESE)

    def test_a_cadeia_de_plataforma_tem_tenant_nulo(self) -> None:
        """`batch.run` e `breakglass.open` nao tem tenant, e tem cadeia.

        A medicao da revisao 0006 mostrou que isto era **impossivel** com a
        primeira forma da funcao de hash: `STRICT` sobre um `uuid` nulo dava
        `NULL`, e o `NOT NULL` da cabeca recusava a linha.
        """
        cursor = self.ligar("batch").cursor()
        self.escrever(tenant=PLATAFORMA, actor_type="system", action="batch.run",
                      entity="retencao", entity_id="r-1", cursor=cursor)
        cursor.connection.commit()
        self.addCleanup(self._limpar_plataforma)
        self.cursor.execute(
            "SELECT count(*) FROM platform.audit_heads WHERE tenant_id IS NULL"
        )
        self.assertEqual(self.cursor.fetchone()[0], 1)

    def test_o_payload_hash_e_do_hash_e_nao_do_conteudo(self) -> None:
        """A coluna e `bytea` de 32 bytes: nao cabe la texto de conversa."""
        antes = {"preco_minor": 1250000}
        depois = {"preco_minor": 1500000}
        canonico = json.dumps({"antes": antes, "depois": depois}, sort_keys=True,
                              separators=(",", ":"))
        esperado = hashlib.sha256(canonico.encode("utf-8")).digest()
        self.cursor.execute(
            "SELECT platform.audit_append(%s,'owner','o','price.update','produto','sku-1',"
            "NULL, %s)",
            (self.tenant, esperado),
        )
        (linha,) = self.linhas()
        self.assertEqual(bytes(linha[8]), esperado)
        self.assertEqual(len(bytes(linha[8])), 32)

    def _limpar_plataforma(self) -> None:
        cursor = self.ligar("admin").cursor()
        _desligar(cursor)
        cursor.execute("DELETE FROM platform.audit_log WHERE tenant_id IS NULL")
        _religar(cursor)
        cursor.execute("DELETE FROM platform.audit_heads WHERE tenant_id IS NULL")
        cursor.connection.commit()


class TestVocabulario(ComAuditoria):
    """O criterio 4: uma accao fora da lista e recusada."""

    def test_as_sete_accoes_passam(self) -> None:
        for n, accao in enumerate(ACCOES):
            with self.subTest(accao=accao):
                self.escrever(action=accao, entity_id=f"e-{n}")
        self.assertEqual(len(self.linhas()), len(ACCOES))

    def test_uma_accao_fora_da_lista_e_recusada(self) -> None:
        self.assertErroSql(
            "23514", self.cursor,
            "SELECT platform.audit_append(%s,'staff','o','accao.inventada','e','1',NULL,"
            "sha256('x'))",
            (self.tenant,),
        )

    def test_os_cinco_tipos_de_ator_passam_e_um_sexto_nao(self) -> None:
        for n, tipo in enumerate(TIPOS_DE_ATOR):
            with self.subTest(tipo=tipo):
                self.escrever(actor_type=tipo, entity_id=f"a-{n}")
        self.assertErroSql(
            "23514", self.cursor,
            "SELECT platform.audit_append(%s,'robot','o','price.update','e','1',NULL,"
            "sha256('x'))",
            (self.tenant,),
        )

    def test_o_dominio_do_check_e_o_desta_bateria(self) -> None:
        """O dominio esta escrito em tres sitios; aqui confrontam-se os tres.

        A revisao 0006 tem a tupla **e** os literais por extenso, porque o
        gate 3b nao sabe ler um `join`. Dois sitios que ninguem compara
        divergem; este teste e a comparacao, e le o terceiro — o catalogo.
        """
        self.cursor.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            " WHERE conname = 'audit_log_action'"
        )
        definicao = self.cursor.fetchone()[0]
        for accao in ACCOES:
            self.assertIn(f"'{accao}'", definicao)
        self.assertEqual(definicao.count("'::text"), len(ACCOES))


class TestPrivilegios(ComAuditoria):
    """O criterio 8: quem escreve nao le, e quem le e o papel de auditoria."""

    def test_a_aplicacao_escreve_e_nao_le(self) -> None:
        cursor = self.ligar("app").cursor()
        cursor.execute("SELECT set_config('app.tenant_id', %s, false)", (self.tenant,))
        self.ligacao.commit()
        self.addCleanup(self._limpar_tudo)
        self.escrever(cursor=cursor)
        self.assertErroSql("42501", cursor, "SELECT 1 FROM platform.audit_log LIMIT 1")

    def test_o_papel_de_auditoria_le_e_nao_escreve(self) -> None:
        self.escrever()
        self.ligacao.commit()
        self.addCleanup(self._limpar_tudo)
        cursor = self.ligar("audit").cursor()
        # `count(*) >= 0` e sempre verdadeiro: o teste anterior passava com as
        # **zero** linhas que o papel ve sem contexto de tenant, que e o estado
        # real. Apanhado pela revisao adversarial. Agora exige o numero certo,
        # e por isso tem de pôr o contexto — que e o que o verificador faz.
        cursor.execute("SELECT set_config('app.tenant_id', %s, false)", (self.tenant,))
        cursor.execute("SELECT count(*) FROM platform.audit_log")
        self.assertEqual(int(cursor.fetchone()[0]), 1)
        self.assertErroSql(
            "42501", cursor,
            "SELECT platform.audit_append(%s,'staff','o','audit.read','e','1',NULL,sha256('x'))",
            (self.tenant,),
        )

    def test_ninguem_tem_delete(self) -> None:
        """Nem o batch: a retencao do `audit_log` depende de um prazo fiscal
        que esta **NAO VERIFICADO** (dicionario §4, KAM-071), e uma funcao de
        limpeza escrita contra um prazo que ninguem confirmou apaga prova que
        a lei pode exigir."""
        concedidos = self.consultar(
            "SELECT grantee, privilege_type FROM information_schema.table_privileges "
            " WHERE table_schema = 'platform' AND table_name = 'audit_log' "
            "   AND privilege_type IN ('DELETE', 'TRUNCATE', 'UPDATE') "
            # O dono tem-nos sempre, e nao ha `REVOKE` que lhos tire: e por
            # isso que a imutabilidade nao pode assentar em privilegios. O que
            # o prende e o *trigger*, e quem o prova e o `TestImutabilidade`.
            "   AND grantee <> 'kamba_migrator'"
        )
        self.assertEqual(concedidos, [])

    def _limpar_tudo(self) -> None:
        cursor = self.ligar("admin").cursor()
        _desligar(cursor)
        cursor.execute("DELETE FROM platform.audit_log")
        _religar(cursor)
        cursor.execute("DELETE FROM platform.audit_heads")
        cursor.execute("DELETE FROM platform.tenants WHERE id = %s", (self.tenant,))
        cursor.connection.commit()


class TestIsolamento(ComAuditoria):
    """A RLS: a aplicacao nao escreve no tenant de outro nem na plataforma."""

    def setUp(self) -> None:
        super().setUp()
        self.ligacao.commit()
        self.addCleanup(self._limpar_tudo)
        self.cursor_app = self.ligar("app").cursor()
        self.cursor_app.execute(
            "SELECT set_config('app.tenant_id', %s, false)", (self.tenant,)
        )

    def test_escreve_no_seu_tenant(self) -> None:
        self.escrever(cursor=self.cursor_app)
        self.cursor_app.connection.commit()
        self.assertEqual(len(self.linhas()), 1)

    def test_nao_escreve_no_tenant_de_outro(self) -> None:
        self.assertErroSql(
            "42501", self.cursor_app,
            "SELECT platform.audit_append(%s,'owner','o','price.update','e','1',NULL,"
            "sha256('x'))",
            (str(uuid.uuid4()),),
        )

    def test_nao_escreve_uma_accao_de_plataforma(self) -> None:
        """`tenant_id` nulo e invisivel a politica `tenant_iso`, para toda a
        gente. Nao e um furo: e a propriedade que se quer — quem escreve
        `batch.run` e o `kamba_batch`, que tem `BYPASSRLS`."""
        self.assertErroSql(
            "42501", self.cursor_app,
            "SELECT platform.audit_append(NULL,'system','j','batch.run','e','1',NULL,"
            "sha256('x'))",
        )

    def _limpar_tudo(self) -> None:
        cursor = self.ligar("admin").cursor()
        _desligar(cursor)
        cursor.execute("DELETE FROM platform.audit_log")
        _religar(cursor)
        cursor.execute("DELETE FROM platform.audit_heads")
        cursor.execute("DELETE FROM platform.tenants WHERE id = %s", (self.tenant,))
        cursor.connection.commit()


if __name__ == "__main__":
    unittest.main()
