"""A porta: privilegios, imutabilidade e as recusas que o `CHECK` nao pode fazer.

Criterios 1, 2 e 8 do bloco KAM-053, mais a caixa do DoD que diz «nao existe
caminho de codigo que escreva `paga` fora de `append_payment_event`».

**A caixa do DoD nao se prova com um `grep`.** Um `grep` por `UPDATE
payment_charges` mostra o que o codigo de hoje faz; o que se quer e que o codigo
de amanha tambem nao o consiga. Por isso a prova e por privilegio: o
`TestNaoHaSegundaPorta` tenta escrever `paga` por **todas** as vias que um papel
de aplicacao tem — `UPDATE` directo, `INSERT` no ledger, `UPDATE` do ledger,
`TRUNCATE` — e exige o `SQLSTATE` de cada recusa.
"""

from __future__ import annotations

import json
import uuid

from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_UNICIDADE,
    sqlstate,
)
from tests_pagamentos.base import VALOR, ComLedger

#: Os papeis de aplicacao que **nao** podem mutar o ledger. O `kamba_ops` do
#: criterio 1 **nao existe** nesta base: os papeis sao oito e nenhum se chama
#: assim (`db/bootstrap.py`), e o dicionario §3.2 registra-o como **variante
#: proibida**. Os tres que aqui estao sao a leitura mais forte possivel da letra
#: do criterio:
#:
#:     app     e o papel com que o PAY corre em producao
#:     batch   tem `BYPASSRLS`: e o mais privilegiado dos tres, e se ele nao
#:             consegue, nenhum papel sujeito a RLS consegue
#:     audit   e o papel de ops que existe — quem audita «para onde foi o
#:             dinheiro desta venda»
#:
#: Criar um `kamba_ops` para satisfazer a letra era criar um papel sem chamador.
#: Os dois padroes da guarda de PII, como o PostgreSQL os guarda no corpo
#: das duas funcoes. Escritos aqui uma vez para o ensaio de paridade os
#: comparar sem os repetir — e para quem os mudar num sitio ver que ha dois.
PADRAO_244 = r"\+?244 ?9[0-9]{8}"
PADRAO_INTERNACIONAL = r'"\+[0-9]{9,15}"'

PAPEIS_DE_APLICACAO = ("app", "batch", "audit")


class TestPrivilegiosDoLedger(ComLedger):
    """Criterio 1: a escrita directa no ledger nao existe para papel nenhum."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(self.tenant)
        self.cobranca = self.criar_cobranca(self.tenant, self.conta)

    def test_insert_directo_no_ledger_falha_por_privilegio(self) -> None:
        """`42501`, e **antes** de qualquer `CHECK`.

        A ordem importa: se falhasse por `CHECK`, a barreira era o conteudo da
        linha e bastava escrever uma linha valida para a contornar. Falhando por
        privilegio, nao ha linha nenhuma que passe — e e por isso que a linha
        deste ensaio e **deliberadamente valida** em tudo o mais.
        """
        for identidade in PAPEIS_DE_APLICACAO:
            with self.subTest(papel=identidade):
                cursor = self.cursor_papel(identidade, self.tenant)
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE,
                    cursor,
                    "INSERT INTO platform.payment_events ("
                    "  tenant_id, charge_id, order_id, provider, account_id,"
                    "  referencia, tipo_evento, sequencia, valor_minor,"
                    "  authn_method, authn_ok, decisao, actor_kind,"
                    "  payload_hash, row_hash)"
                    " VALUES (%s, %s, %s, 'fakeprovider', %s, 'REF1',"
                    "  'pagamento_recebido', 1, %s, 'hmac', true, 'informativo',"
                    "  'provider', sha256('{}'::bytea), sha256('{}'::bytea))",
                    (self.tenant, self.cobranca, str(uuid.uuid4()), self.conta, VALOR),
                )

    def test_a_porta_funciona_como_app(self) -> None:
        """O caminho legitimo ao lado. **Sem ele, o ensaio acima nao diz nada.**

        Uma porta que recusasse tudo deixava o ensaio dos privilegios verde
        sobre um ledger onde nao se consegue escrever nada — que e a forma mais
        caro de um teste passar. E o `SELECT * FROM` e a forma do criterio 1.
        """
        cursor = self.cursor_papel("app", self.tenant)
        linha = self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        event_id, sequencia, row_hash, estado_novo, outbox = linha
        self.assertIsNotNone(event_id)
        self.assertEqual(sequencia, 1)
        self.assertEqual(len(row_hash), 32, "o row_hash e um sha256")
        self.assertEqual(
            estado_novo, "emitida", "um pagamento_recebido nao move o estado"
        )
        self.assertIsNone(
            outbox, "sem mapeamento de outbox nao ha evento de dominio"
        )

    def test_update_delete_e_truncate_no_ledger_falham(self) -> None:
        """Criterio 1: as tres mutacoes, para cada papel de aplicacao.

        O `TRUNCATE` sai `42501` por privilegio (nenhum papel o tem) e o
        *trigger* `payment_events_sem_truncate` e o que prende quem **tem** — ver
        o `TestNemOSuperutilizador`.
        """
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        self.confirmar(cursor, self.tenant)

        for identidade in PAPEIS_DE_APLICACAO:
            for instrucao in (
                "UPDATE platform.payment_events SET motivo = 'x'",
                "DELETE FROM platform.payment_events",
                "TRUNCATE platform.payment_events",
            ):
                with self.subTest(papel=identidade, instrucao=instrucao.split()[0]):
                    alvo = self.cursor_papel(identidade, self.tenant)
                    self.assertErroSql(PRIVILEGIO_INSUFICIENTE, alvo, instrucao)


class TestNemOSuperutilizador(ComLedger):
    """O `deny_mutation` prende quem os `REVOKE` nao prendem.

    E a razao de a imutabilidade nao ser uma matriz de privilegios: o
    administrador tem tudo, e tem de ser recusado na mesma. Sem este ensaio, a
    afirmacao «ledger append-only» valia so para os papeis que alguem se lembrou
    de listar.

    O `deny_mutation` levanta `insufficient_privilege` (`42501`) de proposito, e
    nao `check_violation`: o que falha nao e o conteudo da linha — e a operacao.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(self.tenant)
        self.cobranca = self.criar_cobranca(self.tenant, self.conta)
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        self.confirmar(cursor, self.tenant)

    def test_o_administrador_tambem_nao_muta_o_ledger(self) -> None:
        conexao = self.ligar("admin")
        cursor = conexao.cursor()
        for instrucao in (
            "UPDATE platform.payment_events SET motivo = 'adulterado'",
            "DELETE FROM platform.payment_events",
            "TRUNCATE platform.payment_events",
        ):
            with self.subTest(instrucao=instrucao.split()[0]):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, instrucao)

    def test_o_administrador_le_o_ledger(self) -> None:
        """A sonda positiva: a recusa acima e da mutacao, nao da tabela.

        Sem isto, os tres casos acima ficavam verdes contra uma tabela que o
        administrador nem consegue abrir.
        """
        self.assertEqual(
            len(self.eventos_do_ensaio(self.cobranca)),
            1,
            "o evento semeado tem de estar la para o UPDATE ter o que mutar",
        )


class TestBarreiraNaoDependeDeQuantasLinhas(ComLedger):
    """KAM-175: a recusa vale para a instrucao que nao toca linha nenhuma.

    **O caso que passava, e porque e que nenhum ensaio o via.** O
    `payment_events_imutavel` e `FOR EACH ROW`, e um *trigger* por linha **nao
    dispara quando nao ha linhas**: com o por instrucao so em `BEFORE TRUNCATE`,
    um `DELETE ... WHERE <predicado que nao casa>` devolvia `DELETE 0` e um
    `UPDATE ... WHERE <predicado que nao casa>` devolvia `UPDATE 0`. Os ensaios
    desta suite corriam **sem** `WHERE` sobre uma tabela com linhas
    (`test_update_delete_e_truncate_no_ledger_falham`,
    `test_o_administrador_tambem_nao_muta_o_ledger`), pelo que o por linha
    mordia e ficavam verdes — o instrumento estava certo e o predicado e que nao
    cobria a populacao.

    **Nenhuma linha se perdia: o que falhava era a propriedade.** Quem audita a
    tabela, como o `docs/tecnica/08` secao 6 manda, corria a instrucao proibida e
    lia a ausencia de erro como «a tabela aceita `DELETE` e nao havia nada para
    apagar». Num ledger de dinheiro essa e a pior ressalva tacita possivel.

    **As quatro recusas e as duas sondas positivas estao nesta classe por
    desenho.** Uma barreira que recusasse tudo passava os quatro casos negativos
    com a tabela inutilizada; e o canario — a classe a seguir — e que diz **qual**
    dos dois *triggers* morde o caso sem linhas.
    """

    #: Dois predicados que nao casam com linha nenhuma, e sao dois de proposito.
    #:
    #: O `id = -1` e o caso **real**: o `id` e `GENERATED ALWAYS AS IDENTITY` e
    #: comeca em 1, pelo que nenhuma linha o tem e o planeador tem de abrir a
    #: instrucao para o descobrir.
    #:
    #: O `false` e o caso **degenerado**, e esta aqui porque a propriedade que o
    #: KAM-175 afirma nao tem ressalva — «independentemente de quantas linhas a
    #: instrucao toca». Com um `One-Time Filter: false` o planeador sabe de
    #: antemao que nao ha linhas, e um *trigger* por instrucao que nao disparasse
    #: nesse caso deixava um buraco que o `id = -1` nao via. Medido: dispara.
    PREDICADOS_SEM_LINHAS = (" WHERE id = -1", " WHERE false")

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(self.tenant)
        self.cobranca = self.criar_cobranca(self.tenant, self.conta)
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        self.confirmar(cursor, self.tenant)

    def test_o_delete_sem_linhas_e_recusado(self) -> None:
        """A metade que a divida 175 nomeia.

        Corre com o **administrador**, que e o dono da tabela: um papel de
        aplicacao falhava por privilegio e dava o mesmo `42501` sem a barreira
        existir, o que nao distinguia nada.
        """
        cursor = self.ligar("admin").cursor()
        for predicado in self.PREDICADOS_SEM_LINHAS:
            with self.subTest(predicado=predicado.strip()):
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE,
                    cursor,
                    "DELETE FROM platform.payment_events" + predicado,
                )

    def test_o_update_sem_linhas_e_recusado(self) -> None:
        """A segunda metade, que a divida 175 **nao** nomeava.

        Foi a medicao do KAM-175 que a encontrou: o argumento do `FOR EACH ROW`
        nao tem nada de particular ao `DELETE`, e o `UPDATE` esta no por linha
        pela mesma razao. Ensaio separado do do `DELETE` de proposito — uma
        asercao que cobrisse os dois casos nao distinguia qual deles regrediu.
        """
        cursor = self.ligar("admin").cursor()
        for predicado in self.PREDICADOS_SEM_LINHAS:
            with self.subTest(predicado=predicado.strip()):
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE,
                    cursor,
                    "UPDATE platform.payment_events SET motivo = 'x'" + predicado,
                )

    def test_a_lista_de_eventos_do_trigger_esta_no_catalogo(self) -> None:
        """O `tgtype`, e nao so o nome e o `tgenabled`.

        Os tres confrontos que esta suite ja tinha — o `TestTriggersSaoAlways` e
        os dois do `test_downgrade.py` — comparam
        `[('payment_events_imutavel', 'A'), ('payment_events_sem_truncate', 'A')]`:
        **nomes e estado**, nada sobre que eventos cada um cobre. Isto e, a forma
        nova so se confirmava por comportamento, e o catalogo nao a prendia.

        Aqui prende-se, pelo `pg_get_triggerdef`, que e a forma que o servidor
        reconstroi da sua propria tabela de catalogo.
        """
        definicoes = {
            nome: texto
            for nome, texto in self.consultar(
                "SELECT t.tgname::text, pg_get_triggerdef(t.oid) FROM pg_trigger t "
                "  JOIN pg_class c ON c.oid = t.tgrelid "
                "  JOIN pg_namespace n ON n.oid = c.relnamespace "
                " WHERE n.nspname = 'platform' AND c.relname = 'payment_events' "
                "   AND NOT t.tgisinternal"
            )
        }
        # **Nao se compara a frase inteira**: o `pg_get_triggerdef` reordena os
        # eventos pela ordem canonica do catalogo, que nao e a ordem em que a
        # revisao os escreveu. O que se prende e o **conjunto** de verbos e o
        # nivel, que e a propriedade; a ordem do texto nao e.
        por_linha = definicoes["payment_events_imutavel"]
        por_instrucao = definicoes["payment_events_sem_truncate"]

        self.assertIn("FOR EACH ROW", por_linha)
        self.assertIn("FOR EACH STATEMENT", por_instrucao)
        for verbo in ("UPDATE", "DELETE"):
            with self.subTest(trigger="imutavel", verbo=verbo):
                self.assertIn(verbo, por_linha.split(" ON ")[0])
        self.assertNotIn(
            "TRUNCATE",
            por_linha,
            "o FOR EACH ROW nao admite TRUNCATE, e e a razao de serem dois",
        )
        for verbo in ("TRUNCATE", "DELETE", "UPDATE"):
            with self.subTest(trigger="sem_truncate", verbo=verbo):
                self.assertIn(
                    verbo,
                    por_instrucao.split(" ON ")[0],
                    "o por instrucao tem de cobrir os tres eventos: e ele que "
                    "da a propriedade para a instrucao que nao toca linha "
                    "nenhuma (KAM-175)",
                )

    def test_o_insert_com_on_conflict_do_update_tambem_e_recusado(self) -> None:
        """Uma consequencia do `FOR EACH STATEMENT` que vale declarar.

        Um *trigger* `BEFORE UPDATE ... FOR EACH STATEMENT` dispara num
        `INSERT ... ON CONFLICT DO UPDATE` **mesmo quando nao ha conflito** e o
        ramo de `UPDATE` nunca e tomado. Isto e: depois do KAM-175, a unica
        forma de escrever no ledger continua a ser a `append_payment_event`, e
        um `INSERT` idempotente por `ON CONFLICT DO UPDATE` deixa de ser
        possivel — mesmo para quem tenha o privilegio.

        **Fica medido em vez de ser surpresa.** A `append_payment_event` nao usa
        `ON CONFLICT` (a idempotencia dela vem do `FOR UPDATE` na cobranca e da
        restricao `payment_events_uq`), pelo que isto nao quebra caminho nenhum
        hoje; quem escrever a proxima porta precisa de o saber antes, e nao
        depois de uma recusa que fala de imutabilidade num `INSERT` legitimo.
        """
        cursor = self.ligar("admin").cursor()
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE,
            cursor,
            "INSERT INTO platform.payment_events ("
            "  tenant_id, charge_id, order_id, provider, account_id,"
            "  referencia, tipo_evento, sequencia, valor_minor,"
            "  authn_method, authn_ok, decisao, actor_kind,"
            "  payload_hash, row_hash)"
            " VALUES (%s, %s, %s, 'fakeprovider', %s, 'REF-ONCONFLICT',"
            "  'pagamento_recebido', 1, %s, 'hmac', true, 'informativo',"
            "  'provider', sha256('{}'::bytea), sha256('{}'::bytea))"
            " ON CONFLICT (provider, account_id, referencia, tipo_evento, sequencia)"
            " DO UPDATE SET motivo = 'adulterado'",
            (self.tenant, self.cobranca, str(uuid.uuid4()), self.conta, VALOR),
        )

    def test_os_dois_casos_sem_linhas_tambem_na_ligacao_de_semente(self) -> None:
        """O mesmo fora do `SAVEPOINT`, que e a outra forma de o medir.

        O `assertErroSql` embrulha a instrucao num `SAVEPOINT`; a semente corre
        em `autocommit`, pelo que aqui a instrucao chega ao servidor sozinha. Os
        dois juntos separam «a barreira recusa» de «o embrulho do ensaio
        recusa».
        """
        import pg8000.dbapi

        for instrucao in (
            "DELETE FROM platform.payment_events WHERE id = -1",
            "UPDATE platform.payment_events SET motivo = 'x' WHERE id = -1",
        ):
            with self.subTest(instrucao=instrucao.split()[0]):
                with self.assertRaises(pg8000.dbapi.DatabaseError) as capturado:
                    self.semente.execute(instrucao)
                self.assertEqual(
                    sqlstate(capturado.exception), PRIVILEGIO_INSUFICIENTE
                )

    def test_o_que_ja_era_recusado_continua_recusado(self) -> None:
        """O controlo positivo da correccao: `DELETE` com linhas e `TRUNCATE`.

        Sem ele, uma alteracao que **afrouxasse** a barreira ficava verde nos
        dois ensaios de cima — trocava-se um falso negativo por outro.

        **O que este ensaio NAO mede e o caso «com linhas».** Media-o antes do
        KAM-175; deixou de o medir por causa dele. O `payment_events_sem_truncate`
        recusa **antes de haver linhas**, pelo que a asercao sai igual contra uma
        tabela vazia e a populacao deixou de ser carga dela. Quem mede «com
        linhas» e que o por linha ainda morde e o
        `TestCanarioDoTriggerPorInstrucao`, que desliga um *trigger* de cada vez.
        Aqui o que se mede e que os dois verbos que ja eram recusados continuam a
        ser — que e o que um afrouxamento quebraria.
        """
        cursor = self.ligar("admin").cursor()
        for instrucao in (
            "DELETE FROM platform.payment_events",
            "TRUNCATE platform.payment_events",
        ):
            with self.subTest(instrucao=instrucao.split()[0]):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, instrucao)

    def test_a_sonda_positiva_insert_pela_porta_e_select_passam(self) -> None:
        """Criterio 3: a barreira morde a mutacao, nao a tabela.

        Sem isto, as quatro recusas acima eram indistinguiveis de uma tabela que
        ninguem consegue abrir nem escrever.
        """
        cursor = self.cursor_papel("app", self.tenant)
        linha = self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        self.confirmar(cursor, self.tenant)
        self.assertIsNotNone(linha[0], "o INSERT pela porta tem de passar")
        self.assertEqual(
            len(self.eventos_do_ensaio(self.cobranca)),
            2,
            "os dois eventos do ensaio tem de estar legiveis depois da alteracao",
        )


class TestCanarioDoTriggerPorInstrucao(ComLedger):
    """Criterio 4: **qual** dos dois *triggers* recusa o caso sem linhas.

    Com os dois ligados, os quatro casos da classe acima sao recusados e nenhum
    deles distingue quem mordeu. Desligado **so** o
    `payment_events_sem_truncate` — com o `payment_events_imutavel` ligado —, o
    `DELETE` sem linhas e o `UPDATE` sem linhas tem de **passar**: e isso, e so
    isso, que prova que quem da a propriedade e o *trigger* por instrucao.

    E o canario corre nos **dois sentidos** na suite: este ensaio mede o lado
    «desligado, passa» e o `TestBarreiraNaoDependeDeQuantasLinhas` mede o lado
    «ligado, recusa». Sem o primeiro, uma barreira que recusasse por outra razao
    qualquer dava o mesmo verde.

    **O `ALTER TABLE` corre na ligacao transaccional e e revertido**, pela razao
    escrita no `TestCanarioDoTrigger` de `db/tests_encomendas/test_grafo.py`: um
    `ALTER TABLE` confirmado deixava a base do *gate* 8 sem barreira para os
    ensaios seguintes, e a suite passava a medir uma tabela sem *trigger*.
    """

    SEM_LINHAS = " WHERE id = -1"

    def test_sem_o_trigger_por_instrucao_o_caso_sem_linhas_passa(self) -> None:
        conexao = self.ligar("admin")
        cursor = conexao.cursor()
        try:
            cursor.execute(
                "ALTER TABLE platform.payment_events "
                "DISABLE TRIGGER payment_events_sem_truncate"
            )
            # O por linha fica **ligado**: e o que torna isto um canario do
            # por instrucao e nao de «a tabela nao tem triggers».
            cursor.execute(
                "SELECT t.tgenabled::text FROM pg_trigger t "
                "  JOIN pg_class c ON c.oid = t.tgrelid "
                "  JOIN pg_namespace n ON n.oid = c.relnamespace "
                " WHERE n.nspname = 'platform' AND c.relname = 'payment_events' "
                "   AND t.tgname = 'payment_events_imutavel'"
            )
            self.assertEqual(str(cursor.fetchone()[0]), "A")
            for instrucao in (
                "DELETE FROM platform.payment_events" + self.SEM_LINHAS,
                "UPDATE platform.payment_events SET motivo = 'x'" + self.SEM_LINHAS,
            ):
                with self.subTest(instrucao=instrucao.split()[0]):
                    cursor.execute(instrucao)
                    self.assertEqual(
                        cursor.rowcount,
                        0,
                        "com o por instrucao desligado a instrucao passa, e nao "
                        "toca linha nenhuma: e esse par que prova quem recusa",
                    )
        finally:
            conexao.rollback()

    def test_com_o_por_instrucao_desligado_o_caso_com_linhas_continua_recusado(
        self,
    ) -> None:
        """A outra metade do canario, e a que mede a redundancia do por linha.

        Com o por instrucao desligado, um `DELETE` **com** linhas continua
        recusado — pelo por linha. E o complemento da frase do criterio 5: o
        `payment_events_imutavel` nao traz barreira nova depois do KAM-175, mas
        tambem nao e um *trigger* morto.
        """
        tenant = self.criar_tenant()
        conta = self.criar_conta(tenant)
        cobranca = self.criar_cobranca(tenant, conta)
        semeador = self.cursor_papel("app", tenant)
        self.appendar(
            semeador, cobranca, conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        self.confirmar(semeador, tenant)

        conexao = self.ligar("admin")
        cursor = conexao.cursor()
        try:
            cursor.execute(
                "ALTER TABLE platform.payment_events "
                "DISABLE TRIGGER payment_events_sem_truncate"
            )
            self.assertErroSql(
                PRIVILEGIO_INSUFICIENTE,
                cursor,
                "DELETE FROM platform.payment_events",
            )
        finally:
            conexao.rollback()

    def test_sem_o_por_linha_o_caso_com_linhas_continua_recusado(self) -> None:
        """A simetria, e e ela que torna «estritamente redundante» uma medicao.

        O critério 5 afirma que o `payment_events_imutavel` passou a ser
        redundante, e a afirmacao e esta: **desligado so o por linha**, com o por
        instrucao ligado, um `DELETE` e um `UPDATE` **com** linhas continuam
        recusados. Sem este ensaio a palavra «medido» era emprestada — o canario
        irmao desliga o *trigger* ao contrario e prova a proposicao **inversa**
        (que o por linha ainda morde), que e outra coisa.

        Os dois juntos dao a tabela inteira: cada *trigger* sozinho fecha o caso
        com linhas, e so o por instrucao fecha o caso sem linhas.
        """
        # **A semente nao e opcional neste ensaio**, e e o que o distingue do
        # irmao: sem linhas, o por instrucao recusaria de qualquer forma e a
        # asercao deixava de medir «com linhas».
        tenant = self.criar_tenant()
        conta = self.criar_conta(tenant)
        cobranca = self.criar_cobranca(tenant, conta)
        semeador = self.cursor_papel("app", tenant)
        self.appendar(
            semeador, cobranca, conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        self.confirmar(semeador, tenant)
        self.assertGreater(
            len(self.eventos_da_cobranca(cobranca)),
            0,
            "o ensaio precisa de linhas para medir o caso «com linhas»",
        )

        conexao = self.ligar("admin")
        cursor = conexao.cursor()
        try:
            cursor.execute(
                "ALTER TABLE platform.payment_events "
                "DISABLE TRIGGER payment_events_imutavel"
            )
            cursor.execute(
                "SELECT t.tgenabled::text FROM pg_trigger t "
                "  JOIN pg_class c ON c.oid = t.tgrelid "
                "  JOIN pg_namespace n ON n.oid = c.relnamespace "
                " WHERE n.nspname = 'platform' AND c.relname = 'payment_events' "
                "   AND t.tgname = 'payment_events_sem_truncate'"
            )
            self.assertEqual(str(cursor.fetchone()[0]), "A")
            for instrucao in (
                "DELETE FROM platform.payment_events",
                "UPDATE platform.payment_events SET motivo = 'x'",
            ):
                with self.subTest(instrucao=instrucao.split()[0]):
                    self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, instrucao)
        finally:
            conexao.rollback()


class TestNaoHaSegundaPorta(ComLedger):
    """A caixa do DoD: `paga` nao se escreve fora da porta.

    Quatro vias, e as quatro recusadas pela base:

        1  `UPDATE payment_charges SET estado = 'paga'` — nenhum papel tem
           `UPDATE` nesta tabela
        2  `INSERT` no ledger com `pagamento_confirmado` — nenhum papel tem
           `INSERT`
        3  a porta com `authn_ok = false` — a funcao recusa
        4  a porta com `decisao = 'rejeitada'` — o `CHECK` recusa

    E uma via que **passa**, que e a razao de as quatro valerem.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(self.tenant)
        self.cobranca = self.criar_cobranca(self.tenant, self.conta)

    def test_ninguem_tem_update_em_payment_charges(self) -> None:
        """Via 1. Inclui o `kamba_batch`, que tem `BYPASSRLS`.

        O `42501` e o que distingue esta recusa de uma recusa por RLS: com
        `BYPASSRLS` a politica nao se aplica, e o que resta e o privilegio que
        ninguem tem. Sem este ensaio, a barreira podia ser a politica — e um
        processo de plataforma contorna a politica.
        """
        for identidade in PAPEIS_DE_APLICACAO:
            with self.subTest(papel=identidade):
                cursor = self.cursor_papel(identidade, self.tenant)
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE,
                    cursor,
                    "UPDATE platform.payment_charges SET estado = 'paga' "
                    " WHERE id = %s",
                    (self.cobranca,),
                )
        self.assertEqual(self.estado_da_cobranca(self.cobranca), "emitida")

    def test_a_porta_recusa_confirmar_sem_autenticacao(self) -> None:
        """Via 3: `authn_ok = false`. A funcao, antes do `CHECK`.

        O `CHECK` `confirmar_exige_autenticacao` tambem o recusaria — e por isso
        este ensaio e sobre a funcao: ela recusa **primeiro**, com a mensagem que
        nomeia o G1, e e isso que o contrato do §6.2 chama
        «cinto-e-suspensorios».
        """
        cursor = self.cursor_papel("app", self.tenant)
        sql, args = self.sql_da_porta(
            p_charge_id=self.cobranca,
            p_tipo_evento="pagamento_confirmado",
            p_account_id=self.conta,
            p_authn_ok=False,
        )
        self.assertErroSql(VIOLACAO_DE_CHECK, cursor, sql, args)
        self.assertEqual(self.estado_da_cobranca(self.cobranca), "emitida")
        self.assertEqual(self.eventos_do_ensaio(self.cobranca), [])

    def test_a_porta_recusa_confirmar_com_decisao_rejeitada(self) -> None:
        """Via 4: `decisao = 'rejeitada'` num `pagamento_confirmado`.

        Aqui quem recusa e a maquina de estados — `next_state` so da `paga` com
        `decisao = 'aceite'` —, e depois dela o `CHECK`. As duas barreiras
        existem, e a ordem e a que faz o ledger nao ficar com a linha escrita.
        """
        cursor = self.cursor_papel("app", self.tenant)
        sql, args = self.sql_da_porta(
            p_charge_id=self.cobranca,
            p_tipo_evento="pagamento_confirmado",
            p_account_id=self.conta,
            p_decisao="rejeitada",
        )
        self.assertErroSql(VIOLACAO_DE_CHECK, cursor, sql, args)
        self.assertEqual(self.eventos_do_ensaio(self.cobranca), [])

    def test_a_porta_recusa_valor_diferente_do_da_cobranca(self) -> None:
        """Criterio 2: o G4, **na funcao**, porque o `CHECK` nao ve a cobranca.

        E a recusa mais importante das tres: um `CHECK` nunca a pode fazer —
        nenhuma restricao de `payment_events` consegue ler o `amount_minor` da
        `payment_charges`. Logo se esta recusa nao estiver na funcao, nao esta em
        sitio nenhum.
        """
        cursor = self.cursor_papel("app", self.tenant)
        sql, args = self.sql_da_porta(
            p_charge_id=self.cobranca,
            p_tipo_evento="pagamento_confirmado",
            p_account_id=self.conta,
            p_valor_minor=VALOR - 1,
        )
        self.assertErroSql(VIOLACAO_DE_CHECK, cursor, sql, args)
        self.assertEqual(self.estado_da_cobranca(self.cobranca), "emitida")

    def test_a_porta_recusa_conta_diferente_da_da_cobranca(self) -> None:
        """Criterio 2: o G2, e para **todos** os tipos, nao so para o confirmado.

        A segunda conta e do **mesmo** tenant de proposito: se fosse de outro, a
        RLS podia ser a razao da recusa e o ensaio nao distinguia as duas.
        """
        outra = self.criar_conta(self.tenant)
        cursor = self.cursor_papel("app", self.tenant)
        for tipo, decisao in (
            ("pagamento_confirmado", "aceite"),
            ("pagamento_recebido", "informativo"),
        ):
            with self.subTest(tipo=tipo):
                sql, args = self.sql_da_porta(
                    p_charge_id=self.cobranca,
                    p_tipo_evento=tipo,
                    p_account_id=outra,
                    p_decisao=decisao,
                )
                self.assertErroSql(VIOLACAO_DE_CHECK, cursor, sql, args)

    def test_a_via_que_passa_escreve_paga(self) -> None:
        """A sonda positiva das quatro vias acima.

        Sem ela, uma funcao que recusasse **tudo** deixava este ficheiro inteiro
        verde e a `paga` inalcancavel — o que nao e «o ledger esta seguro», e «o
        pagamento nao funciona».
        """
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        linha = self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_confirmado"
        )
        self.confirmar(cursor, self.tenant)
        self.assertEqual(linha[3], "paga")
        self.assertEqual(self.estado_da_cobranca(self.cobranca), "paga")


class TestIdempotenciaDaEntrega(ComLedger):
    """Criterio 4: o G7, provado por **teste** e nao pelo indice.

    O bloco da sessao diz-o por extenso: «dois callbacks com a mesma entrega dao
    um evento, e e o que o indice existe para garantir — prova-o com um teste,
    nao com o indice». A diferenca e real: um indice parcial com o predicado
    errado existe e nao morde, e lê-lo no DDL nao distingue um caso do outro.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(self.tenant)
        self.cobranca = self.criar_cobranca(self.tenant, self.conta)

    def test_o_mesmo_provider_event_id_duas_vezes_da_uma_linha(self) -> None:
        entrega = f"ev-{uuid.uuid4().hex[:10]}"
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo", p_provider_event_id=entrega,
        )
        sql, args = self.sql_da_porta(
            p_charge_id=self.cobranca,
            p_tipo_evento="pagamento_recebido",
            p_account_id=self.conta,
            p_decisao="informativo",
            p_provider_event_id=entrega,
        )
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, cursor, sql, args)
        self.confirmar(cursor, self.tenant)
        self.assertEqual(
            [(t, s) for t, s, _, _ in self.eventos_do_ensaio(self.cobranca)],
            [("pagamento_recebido", 1)],
            "o segundo callback nao escreve nada: uma linha no ledger (G7)",
        )

    def test_dez_duplicados_dao_um_efeito(self) -> None:
        """A caixa do DoD: «duplicados x10 produzem 1 efeito»."""
        entrega = f"ev-{uuid.uuid4().hex[:10]}"
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo", p_provider_event_id=entrega,
        )
        self.confirmar(cursor, self.tenant)
        sql, args = self.sql_da_porta(
            p_charge_id=self.cobranca,
            p_tipo_evento="pagamento_recebido",
            p_account_id=self.conta,
            p_decisao="informativo",
            p_provider_event_id=entrega,
        )
        for tentativa in range(10):
            with self.subTest(tentativa=tentativa):
                self.assertErroSql(VIOLACAO_DE_UNICIDADE, cursor, sql, args)
        self.assertEqual(len(self.eventos_do_ensaio(self.cobranca)), 1)

    def test_a_mesma_referencia_em_duas_contas_e_aceite(self) -> None:
        """Criterio 4, segunda metade: a entidade faz parte da identidade.

        Uma referencia Multicaixa e **Entidade + Referencia** (`evidencia/E2`
        §2): duas PMEs podem ter o mesmo numero, e um indice sem a conta
        recusava a segunda — que e o defeito que o §6.1 corrige no documento 11.
        """
        self.semente.execute(
            "SELECT referencia FROM platform.payment_charges WHERE id = %s",
            (self.cobranca,),
        )
        referencia = self.semente.fetchone()[0]
        outra_conta = self.criar_conta(self.tenant)
        outra_cobranca = self.criar_cobranca(
            self.tenant, outra_conta, referencia=referencia
        )
        cursor = self.cursor_papel("app", self.tenant)
        for cobranca, conta in (
            (self.cobranca, self.conta),
            (outra_cobranca, outra_conta),
        ):
            linha = self.appendar(
                cursor, cobranca, conta, "pagamento_recebido",
                p_decisao="informativo",
                p_provider_event_id=f"ev-{uuid.uuid4().hex[:10]}",
            )
            self.assertEqual(linha[1], 1, "cada conta tem a sua sequencia")
        self.confirmar(cursor, self.tenant)

    def test_o_mesmo_provider_event_id_noutra_conta_e_aceite(self) -> None:
        """O indice e por `(provider, account_id, provider_event_id)`.

        Dois facilitadores — ou duas contas do mesmo — podem numerar as entregas
        a partir de 1. Sem a conta no indice, a segunda PME a receber a entrega
        numero 1 ficava sem o seu pagamento registado.
        """
        entrega = f"ev-{uuid.uuid4().hex[:10]}"
        outra_conta = self.criar_conta(self.tenant)
        outra_cobranca = self.criar_cobranca(self.tenant, outra_conta)
        cursor = self.cursor_papel("app", self.tenant)
        for cobranca, conta in (
            (self.cobranca, self.conta),
            (outra_cobranca, outra_conta),
        ):
            self.appendar(
                cursor, cobranca, conta, "pagamento_recebido",
                p_decisao="informativo", p_provider_event_id=entrega,
            )
        self.confirmar(cursor, self.tenant)


class TestOutboxNaMesmaTransaccao(ComLedger):
    """Criterio 8: uma falha forcada no *outbox* reverte a linha do ledger.

    ## A falha e forcada **na base**, com um *trigger* de ensaio

    A primeira versao deste ficheiro forcava-a com um `payload` que tinha um
    padrao de telefone, contando com a guarda de PII do `evt_emitir`. **Nao
    funcionou, e a razao e um achado:** o `payload` que vai para o *outbox* nao
    e o `p_payload` do evento — e um `jsonb_build_object` que a
    `append_payment_event` constroi com os campos da decisao. O ensaio passava a
    chamada, nada falhava, e o `assertErroSql` dizia «DatabaseError not raised».

    (O achado nao se perdeu: dele saiu a **guarda de PII da propria porta**, que
    e a caixa de privacidade do DoD — ver o `TestPrivacidadeDoPayload`.)

    O que se usa agora e um *trigger* `BEFORE INSERT` sobre o `events_outbox`
    que levanta, criado e apagado por este ensaio. E a leitura literal do
    criterio — «uma falha **forcada** no *outbox*» — e e mais honesto do que
    qualquer alternativa: nao depende de nenhuma guarda existente continuar a
    apanhar o que se lhe atira, e falha no sitio exacto onde o criterio quer que
    falhe. O *trigger* cai num `finally`, com asercao de que caiu.
    """

    TRIGGER = "outbox_de_ensaio_falha"

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(self.tenant)
        # A encomenda **explicita**, para que as asercoes a possam nomear: desde
        # a `0035` o agregado do evento de dominio e ela, e um ensaio que a
        # fosse buscar a `payment_charges` lia do mesmo sitio que mede.
        self.encomenda = self.criar_encomenda(self.tenant)
        self.cobranca = self.criar_cobranca(
            self.tenant, self.conta, order_id=self.encomenda
        )
        self.mapear_outbox()

    def test_com_mapeamento_o_outbox_recebe_na_mesma_transaccao(self) -> None:
        """A sonda positiva: o caminho que funciona, antes de o partir."""
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        linha = self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_confirmado"
        )
        self.assertIsNotNone(linha[4], "com mapeamento, ha evento de dominio")
        cursor.execute(
            "SELECT tipo, agregado_tipo, agregado_id FROM platform.events_outbox "
            " WHERE event_id = %s",
            (linha[4],),
        )
        # **O agregado e a encomenda e nao a cobranca, desde a `0035`**
        # (KAM-055). Esta asercao dizia `("payment.confirmed",
        # "payment_charge", self.cobranca)`, e o que ela prendia era um envelope
        # que o contrato publicado recusa: o
        # `contratos/eventos/payment.confirmed/v1.schema.json` declara
        # `agregado.tipo` com `const: "order"`. Ver a nota da revisao.
        self.assertEqual(
            tuple(str(campo) for campo in cursor.fetchone()),
            ("payment.confirmed", "order", self.encomenda),
        )
        self.confirmar(cursor, self.tenant)

    def test_o_payload_do_outbox_e_o_do_contrato_publicado(self) -> None:
        """O criterio 2: o `payload` que sai e o que o esquema v1 exige.

        Separado do caso de cima de proposito: aquele mede **que** ha evento e
        por que agregado, e este mede **o que** vai dentro dele. Juntos num so,
        um `payload` errado com o agregado certo ficava verde na metade que o
        ensaio lia.

        Afirma o conjunto **exacto** das chaves e nao a presenca de algumas: o
        esquema tem `additionalProperties: false`, pelo que uma chave a mais e
        tao invalida como uma a menos — e era a chave a mais que a `0029`
        produzia (`charge_id`, `tipo_evento`, `sequencia`, `estado`, `decisao`).
        """
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        linha = self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_confirmado",
            p_provider_event_id="evt-do-facilitador",
        )
        cursor.execute(
            "SELECT envelope -> 'payload' FROM platform.events_outbox "
            " WHERE event_id = %s",
            (linha[4],),
        )
        payload = cursor.fetchone()[0]
        if isinstance(payload, str):
            payload = json.loads(payload)
        self.assertEqual(
            sorted(payload),
            [
                "autenticacao",
                "currency",
                "order_id",
                "provider",
                "referencia",
                "valor_minor",
            ],
        )
        self.assertEqual(payload["order_id"], self.encomenda)
        self.assertEqual(payload["valor_minor"], VALOR)
        self.assertEqual(payload["currency"], "AOA")
        self.assertEqual(
            payload["autenticacao"],
            {
                "authn_method": "hmac",
                "authn_ok": True,
                "provider_event_id": "evt-do-facilitador",
            },
        )
        self.confirmar(cursor, self.tenant)

    def test_sem_provider_event_id_a_chave_opcional_nao_vai_nula(self) -> None:
        """O `provider_event_id` e opcional, e um nulo nao e um `string`.

        O caso negativo do `jsonb_strip_nulls` da `payment_evt_payload`: sem
        ele, o `jsonb_build_object` escrevia `"provider_event_id": null`, que o
        `{"type": "string"}` do esquema recusa. Um ensaio que so visse o caminho
        **com** o identificador nunca media isto.
        """
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        linha = self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_confirmado"
        )
        cursor.execute(
            "SELECT envelope -> 'payload' -> 'autenticacao' "
            "  FROM platform.events_outbox WHERE event_id = %s",
            (linha[4],),
        )
        autenticacao = cursor.fetchone()[0]
        if isinstance(autenticacao, str):
            autenticacao = json.loads(autenticacao)
        self.assertEqual(autenticacao, {"authn_method": "hmac", "authn_ok": True})
        self.confirmar(cursor, self.tenant)

    def test_sem_mapeamento_nao_ha_evento_de_dominio_e_o_ledger_grava(self) -> None:
        """O que deixa esta revisao fundir antes do KAM-055.

        Um `tipo_evento` sem linha no mapa nao produz evento de dominio **e nao
        falha**. Sem isto, a revisao exigia o mapeamento definitivo — que e do
        KAM-055 — para o ledger funcionar.

        **Com o mapa definitivo em vez de um mapa vazio, desde a `0035`.** A
        primeira versao comecava por `DELETE FROM payment_outbox_map` e media a
        propriedade contra uma tabela vazia; agora mede-a contra o mapa que
        producao tem, o que e o caso que interessa — o `pagamento_recebido` e um
        dos catorze tipos que a `0035` deixa **de fora de proposito** (o §5.1
        escreve-o antes da decisao, e nao ha evento de dominio a publicar
        sobre ele).
        """
        self.semente.execute(
            "SELECT count(*) FROM platform.payment_outbox_map "
            " WHERE tipo_evento = 'pagamento_recebido'"
        )
        self.assertEqual(
            int(self.semente.fetchone()[0]),
            0,
            "pre-condicao: o pagamento_recebido nao esta mapeado",
        )
        cursor = self.cursor_papel("app", self.tenant)
        linha = self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        self.assertIsNone(linha[4])
        self.assertEqual(linha[1], 1, "e o ledger grava na mesma")
        self.confirmar(cursor, self.tenant)

    def test_uma_falha_no_outbox_reverte_a_linha_do_ledger(self) -> None:
        cursor = self.cursor_papel("app", self.tenant)
        self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
        )
        self.confirmar(cursor, self.tenant)
        antes = len(self.eventos_do_ensaio(self.cobranca))

        self.semente.execute(
            "CREATE FUNCTION platform." + self.TRIGGER + "() RETURNS trigger "
            "LANGUAGE plpgsql AS $ensaio$ BEGIN "
            "  RAISE EXCEPTION 'falha forcada no outbox (criterio 8)' "
            "    USING ERRCODE = 'check_violation'; "
            "END $ensaio$"
        )
        self.semente.execute(
            "CREATE TRIGGER " + self.TRIGGER + " BEFORE INSERT "
            "ON platform.events_outbox FOR EACH ROW "
            "EXECUTE FUNCTION platform." + self.TRIGGER + "()"
        )
        try:
            sql, args = self.sql_da_porta(
                p_charge_id=self.cobranca,
                p_tipo_evento="pagamento_confirmado",
                p_account_id=self.conta,
            )
            self.assertErroSql(VIOLACAO_DE_CHECK, cursor, sql, args)
            self.confirmar(cursor, self.tenant)
        finally:
            self.semente.execute(
                "DROP TRIGGER " + self.TRIGGER + " ON platform.events_outbox"
            )
            self.semente.execute("DROP FUNCTION platform." + self.TRIGGER + "()")
        self.semente.execute(
            "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            " WHERE c.relname = 'events_outbox' AND t.tgname = %s",
            (self.TRIGGER,),
        )
        self.assertEqual(
            int(self.semente.fetchone()[0]), 0, "o trigger de ensaio tem de cair"
        )

        self.assertEqual(
            len(self.eventos_do_ensaio(self.cobranca)),
            antes,
            "a linha do ledger tem de ter sido revertida com o outbox",
        )
        self.assertEqual(
            self.estado_da_cobranca(self.cobranca),
            "emitida",
            "e a projeccao do estado tambem",
        )


class TestPrivacidadeDoPayload(ComLedger):
    """A caixa de privacidade do DoD: «`payload` redigido sem PII».

    Nasceu de um achado — ver o cabecalho do `TestOutboxNaMesmaTransaccao`. O
    `payload` do evento **nao** passa pela guarda de PII do `evt_emitir`, porque
    o que vai para o *outbox* e uma projeccao construida pela funcao. Logo, sem
    uma guarda propria, a caixa marcava-se por convencao de quem escreve o
    codigo — e num ledger *append-only* isso e pior do que em qualquer outra
    tabela: um telefone que entre nao sai, nem com `UPDATE`, porque o
    `deny_mutation` recusa.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(self.tenant)
        self.cobranca = self.criar_cobranca(self.tenant, self.conta)

    def test_um_telefone_no_payload_e_recusado(self) -> None:
        cursor = self.cursor_papel("app", self.tenant)
        for payload in (
            {"telefone": "+244912345678"},
            {"msisdn": "244912345678"},
            {"contacto": "+351912345678"},
        ):
            with self.subTest(payload=payload):
                sql, args = self.sql_da_porta(
                    p_charge_id=self.cobranca,
                    p_tipo_evento="pagamento_recebido",
                    p_account_id=self.conta,
                    p_decisao="informativo",
                    p_payload=json.dumps(payload),
                )
                self.assertErroSql(VIOLACAO_DE_CHECK, cursor, sql, args)
        self.assertEqual(self.eventos_do_ensaio(self.cobranca), [])

    def test_um_telefone_no_motivo_e_recusado(self) -> None:
        """O `motivo` viaja para o *outbox*, e por isso entra na guarda."""
        cursor = self.cursor_papel("app", self.tenant)
        sql, args = self.sql_da_porta(
            p_charge_id=self.cobranca,
            p_tipo_evento="pagamento_divergente",
            p_account_id=self.conta,
            p_decisao="rejeitada",
            p_motivo="o cliente +244912345678 pagou a menos",
        )
        self.assertErroSql(VIOLACAO_DE_CHECK, cursor, sql, args)

    def test_um_payload_redigido_passa(self) -> None:
        """A sonda positiva. **Sem ela, a guarda podia recusar tudo.**

        Um padrao escrito ao contrario — que apanhasse qualquer digito — deixava
        os casos acima verdes sobre um ledger onde nao entra payload nenhum.
        """
        cursor = self.cursor_papel("app", self.tenant)
        linha = self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo",
            p_payload=json.dumps(
                {"contact_id": "9c3d1a7e-0000-4000-8000-000000000001", "fee": 1500}
            ),
        )
        self.assertEqual(linha[1], 1)
        self.confirmar(cursor, self.tenant)

    def test_um_uuid_que_parece_um_telefone_passa(self) -> None:
        """KAM-450: recusado, o pagamento verdadeiro desfazia-se com o evento. O telefone ao lado nao passa."""
        cursor = self.cursor_papel("app", self.tenant)
        parecido = "9c3d1a7e-0000-4000-8000-244912345678"
        linha = self.appendar(
            cursor, self.cobranca, self.conta, "pagamento_recebido",
            p_decisao="informativo", p_motivo=f"ver {parecido}",
            p_payload=json.dumps({"contact_id": parecido}),
        )
        self.assertEqual(linha[1], 1)
        self.confirmar(cursor, self.tenant)
        for motivo, payload in (
            (f"ver {parecido} 244912345678", {}),
            (None, {"contact_id": parecido, "x": "244912345678"}),
        ):
            with self.subTest(motivo=motivo):
                sql, args = self.sql_da_porta(
                    p_charge_id=self.cobranca, p_tipo_evento="pagamento_recebido",
                    p_account_id=self.conta, p_decisao="informativo",
                    p_motivo=motivo, p_payload=json.dumps(payload),
                )
                self.assertErroSql(VIOLACAO_DE_CHECK, cursor, sql, args)

    def test_a_guarda_e_a_mesma_do_evt_emitir(self) -> None:
        """Os padroes sao **os mesmos** da `0004`, e isso le-se das duas funcoes.

        Nao e cosmetica: um ledger mais permissivo do que o *outbox* deixava
        passar o que o evento de dominio recusa, e a diferenca so aparecia no dia
        em que o KAM-055 enchesse o mapa — com a linha ja escrita e imutavel.
        """
        self.semente.execute(
            "SELECT p.proname::text, pg_get_functiondef(p.oid) FROM pg_proc p "
            "  JOIN pg_namespace n ON n.oid = p.pronamespace "
            " WHERE n.nspname = 'platform' "
            "   AND p.proname IN ('evt_emitir', 'append_payment_event')"
        )
        corpos = {str(nome): str(corpo) for nome, corpo in self.semente.fetchall()}
        self.assertEqual(len(corpos), 2)
        for padrao in (PADRAO_244, PADRAO_INTERNACIONAL):
            for nome, corpo in corpos.items():
                with self.subTest(funcao=nome, padrao=padrao):
                    self.assertIn(padrao, corpo)

class TestOsCheckMordemSozinhos(ComLedger):
    """O criterio 2 diz «**e rejeitado pelo `CHECK`**», e e isso que falta provar.

    Os ensaios do `TestNaoHaSegundaPorta` mostram que a **funcao** recusa, e
    recusa primeiro — o contrato do §6.2 chama-lhe «cinto-e-suspensorios sobre
    o `CHECK`». Mas «sobre» significa que ha duas barreiras, e a segunda nunca e
    exercitada por nenhum caminho que a aplicacao tenha: sem `INSERT` concedido,
    ninguem chega ao `CHECK`.

    Logo a unica forma de o medir e a unica via que resta: o **superutilizador**,
    que tem `INSERT` por atributo. E a mesma via do ensaio da cadeia, e pela
    mesma razao — e o que os `REVOKE` nao prendem.

    **Nao e um ensaio redundante.** Se a funcao perdesse uma destas recusas num
    refactor, o `CHECK` continuava a segurar o ledger; se o `CHECK` nunca
    tivesse sido exercitado, ninguem saberia se ele estava la a valer. Um dos
    dois tinha de ser medido sozinho, e e este.
    """

    COLUNAS = (
        "tenant_id, charge_id, order_id, provider, account_id, referencia, "
        "tipo_evento, sequencia, valor_minor, authn_method, authn_ok, decisao, "
        "actor_kind, actor_id, payload_hash, prev_hash, row_hash"
    )

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(self.tenant)
        # A encomenda **explicita e a mesma** da cobranca: desde a `0035`
        # (KAM-055) a `payment_events_encomenda_do_mesmo_tenant_fk` recusa um
        # `order_id` que nao exista, e um evento nao aponta para um sujeito
        # diferente do da cobranca a que pertence.
        self.encomenda = self.criar_encomenda(self.tenant)
        self.cobranca = self.criar_cobranca(
            self.tenant, self.conta, order_id=self.encomenda
        )
        self.conexao = self.ligar("admin")
        self.cursor = self.conexao.cursor()

    def inserir(self, **campos):
        """Um `INSERT` directo, valido em tudo menos no que o ensaio ataca."""
        valores = {
            "tenant_id": self.tenant,
            "charge_id": self.cobranca,
            "order_id": self.encomenda,
            "provider": "fakeprovider",
            "account_id": self.conta,
            "referencia": "REF1",
            "tipo_evento": "pagamento_confirmado",
            "sequencia": 1,
            "valor_minor": VALOR,
            "authn_method": "hmac",
            "authn_ok": True,
            "decisao": "aceite",
            "actor_kind": "provider",
            "actor_id": None,
        }
        valores.update(campos)
        marcas = ", ".join(["%s"] * len(valores))
        return (
            f"INSERT INTO platform.payment_events ({self.COLUNAS}) "
            f"VALUES ({marcas}, sha256('{{}}'::bytea), "
            f"  '\\x{'00' * 32}'::bytea, sha256('x'::bytea))",
            tuple(valores.values()),
        )

    def test_a_linha_valida_entra_como_superutilizador(self) -> None:
        """A sonda positiva. **Sem ela, os tres casos abaixo nao dizem nada.**

        Se o `INSERT` directo falhasse por outra razao — uma coluna em falta, um
        `NOT NULL`, o comprimento de um *hash* —, os casos negativos ficavam
        verdes sobre uma instrucao que nunca podia ter entrado.
        """
        sql, args = self.inserir()
        self.cursor.execute(sql, args)
        self.semente.execute(
            "SELECT count(*) FROM platform.payment_events WHERE charge_id = %s",
            (self.cobranca,),
        )
        # A ligacao do `ComBase.ligar` nao confirma: a leitura e pela semente,
        # que nao ve o que esta ligacao ainda nao confirmou. O que se mede e a
        # ausencia de erro acima.
        self.conexao.rollback()

    def test_o_check_recusa_confirmado_com_authn_ok_false(self) -> None:
        sql, args = self.inserir(authn_ok=False)
        self.assertErroSql(VIOLACAO_DE_CHECK, self.cursor, sql, args)

    def test_o_check_recusa_confirmado_com_decisao_rejeitada(self) -> None:
        sql, args = self.inserir(decisao="rejeitada")
        self.assertErroSql(VIOLACAO_DE_CHECK, self.cursor, sql, args)

    def test_o_check_recusa_confirmado_autenticado_por_sistema(self) -> None:
        """**A decisao deste ticket, medida.**

        O `sistema` e o quarto valor de `authn_method` e **nao** esta na
        restricao `confirmar_exige_autenticacao` — e e isso que lhe da o
        dominio: os factos de ciclo de vida que ninguem autentica. Sem este
        ensaio, a decisao que o §6.2 atribuiu ao KAM-053 ficava escrita no
        dicionario e por medir na base.
        """
        sql, args = self.inserir(authn_method="sistema")
        self.assertErroSql(VIOLACAO_DE_CHECK, self.cursor, sql, args)

    def test_o_check_recusa_authn_method_manual_sem_actor(self) -> None:
        """O `humano_exige_actor`: uma confirmacao humana sem humano.

        E a outra restricao do §6.2, e e a que torna o `actor_id` do §4.1 uma
        propriedade da base: o KAM-054 escreve confirmacoes manuais, e uma sem
        actor nao se consegue auditar.

        **E semeia a fase, pela mesma razao que a sonda positiva ao lado.** O
        `payment_events_g8_humano` do KAM-054 e `BEFORE INSERT` e levanta
        `check_violation` **antes** de qualquer `CHECK` de tabela ser avaliado:
        sem fase nenhuma, a recusa que este ensaio lia passava a ser a do
        *trigger* e nao a do `humano_exige_actor` — apagar a restricao da `0029`
        deixava-o verde. Apanhado pela revisao adversarial do KAM-054, que notou
        que a sonda positiva tinha sido corrigida e a irma negativa nao.

        Com a fase semeada, o que distingue este caso do positivo e **uma** coisa:
        o `actor_id` nulo. O G8 nao casa a fase (ela e de outro actor), mas o
        `humano_exige_actor` recusa primeiro — e as duas recusas dao
        `check_violation`, pelo que o que este ensaio prende e que **ha** recusa
        quando falta o actor, com a via legitima medida ao lado.
        """
        actor = factories.contacto(self.semente, self.tenant)
        self.semente.execute(
            "INSERT INTO platform.manual_confirmations "
            "(tenant_id, charge_id, fase, actor_contact_id, canal_msg_id, "
            " valor_declarado_minor, valor_bate, decisao) "
            "VALUES (%s, %s, 'confirmacao', %s, %s, %s, true, 'confirma')",
            (self.tenant, self.cobranca, actor, f"sem-actor:{uuid.uuid4().hex}", VALOR),
        )
        sql, args = self.inserir(authn_method="manual", actor_id=None)
        self.assertErroSql(VIOLACAO_DE_CHECK, self.cursor, sql, args)

    def test_o_check_aceita_manual_com_actor(self) -> None:
        """A sonda positiva da restricao acima, e agora com a fase que o G8 pede.

        **Este ensaio mediu o buraco que o KAM-054 fechou, e e por isso que
        mudou.** Ate ao `payment_events_g8_humano` da revisao `0032`, esta linha
        entrava com um `actor_id` **aleatorio**: um `pagamento_confirmado` com
        `authn_method='manual'` passava com qualquer uuid, sem confirmador, sem
        desafio de valor e sem limites. O G8 do §5 («Limites (so humano):
        M-2..M-5 cumpridos») nao existia em sitio nenhum.

        Agora exige-se a fase de `manual_confirmations` desta cobranca, com
        `valor_bate` e com o mesmo actor — e e **o superutilizador** a levar com
        a recusa quando ela falta, o que e a prova de que a barreira esta na
        tabela e nao dentro da `append_payment_event`.

        O que o ensaio continua a medir e o que media: que o
        `humano_exige_actor` **aceita** um `manual` com actor. Sem esta sonda
        positiva, o `test_o_check_recusa_authn_method_manual_sem_actor` ao lado
        ficava verde sobre uma restricao que recusasse tudo.

        O `TestG8DoCaminhoHumano` do `test_confirmacao_manual.py` mede a recusa
        do G8 nas duas direccoes, e nao se repete aqui.
        """
        actor = factories.contacto(self.semente, self.tenant)
        self.semente.execute(
            "INSERT INTO platform.manual_confirmations "
            "(tenant_id, charge_id, fase, actor_contact_id, canal_msg_id, "
            " valor_declarado_minor, valor_bate, decisao) "
            "VALUES (%s, %s, 'confirmacao', %s, %s, %s, true, 'confirma')",
            (self.tenant, self.cobranca, actor, f"sonda:{uuid.uuid4().hex}", VALOR),
        )
        sql, args = self.inserir(authn_method="manual", actor_id=actor)
        self.cursor.execute(sql, args)
        self.conexao.rollback()

    def test_o_check_recusa_um_sujeito_a_mais_e_um_a_menos(self) -> None:
        """O `payment_events_um_sujeito`: encomenda ou billing, exactamente um.

        As duas metades, porque um `CHECK` escrito com `OR` onde devia estar o
        `<>` aceitava as duas. A porta nunca produz nenhuma delas — copia o
        sujeito da cobranca —, e e por isso que so aqui se consegue medir.
        """
        for extra in (
            {"order_id": None},
            {"order_id": str(uuid.uuid4()), "billing_cycle_id": str(uuid.uuid4())},
        ):
            with self.subTest(sujeito=sorted(extra)):
                if "billing_cycle_id" in extra:
                    colunas = self.COLUNAS.replace(
                        "order_id,", "order_id, billing_cycle_id,", 1
                    )
                    valores = {
                        "tenant_id": self.tenant,
                        "charge_id": self.cobranca,
                        "order_id": extra["order_id"],
                        "billing_cycle_id": extra["billing_cycle_id"],
                        "provider": "fakeprovider",
                        "account_id": self.conta,
                        "referencia": "REF1",
                        "tipo_evento": "pagamento_recebido",
                        "sequencia": 1,
                        "valor_minor": VALOR,
                        "authn_method": "hmac",
                        "authn_ok": True,
                        "decisao": "informativo",
                        "actor_kind": "provider",
                        "actor_id": None,
                    }
                    marcas = ", ".join(["%s"] * len(valores))
                    sql = (
                        f"INSERT INTO platform.payment_events ({colunas}) "
                        f"VALUES ({marcas}, sha256('{{}}'::bytea), "
                        f"  '\\x{'00' * 32}'::bytea, sha256('x'::bytea))"
                    )
                    args = tuple(valores.values())
                else:
                    sql, args = self.inserir(
                        tipo_evento="pagamento_recebido",
                        decisao="informativo",
                        **extra,
                    )
                self.assertErroSql(VIOLACAO_DE_CHECK, self.cursor, sql, args)
