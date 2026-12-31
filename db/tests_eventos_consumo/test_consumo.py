"""Os criterios do KAM-006 contra PostgreSQL e fila reais.

O que se prova aqui, e **so** aqui, porque nenhuma base falsa o diz:

    criterio 1   a re-entrega do mesmo evento da um efeito e uma linha
    criterio 2   seis tentativas (1 + 5) e depois uma entrada na DLQ
    criterio 3   uma pre-condicao que nunca se verifica nunca aplica a transicao
    criterio 4   um evento atrasado numa transicao invalida vai directo a DLQ
    criterio 7   a base recusa uma subscricao de `payment.*` sem ordem
    criterio 8   o que o Redis perdeu volta a fila, e so o que se perdeu

O que **nao** se prova aqui, e onde: a logica de decisao esta em
`packages/core-ts/tests/eventos.consumo.test.ts` e em
`libs/py-core/tests/test_eventos_consumo.py` (sem fila, com base falsa); os
dois aprovadores do descarte estao em `db/tests/test_dlq.py`; a recusa de
arranque esta em `services/worker-canal/tests/consumidor.test.ts`; o isolamento
das tres tabelas esta na suite do gate 6 (`db/tests_isolamento/`). Um laco que
passa com uma base falsa nao prova transaccoes, e e por isso que estes testes
existem; um teste que repita o que a base falsa ja prova so gasta o gate.

**O relogio e acelerado.** Ver a docstring do `base.py`: a escada e cinco
degraus de 300 ms em vez de 1 s, 5 s, 30 s, 2 min, 10 min, e a carencia da
reposicao e zero em vez de dez minutos. Os valores reais tem prova propria; o
que esta suite mede e a contagem de tentativas e o caminho, que e o que so uma
fila real diz.
"""

from __future__ import annotations

import json
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import dlq
import ligacao
from tests.base import sqlstate
from tests_eventos import node
from tests_eventos.base import TIPO
from tests_eventos_consumo.base import (
    CONSUMER,
    ESPERA,
    ESPERA_DA_DLQ,
    ComConsumidor,
    esperar_por,
)


class TestDuplicado(ComConsumidor):
    """Criterio 1: reentregar o mesmo evento duas vezes da um efeito."""

    def test_a_re_entrega_do_mesmo_evento_da_um_efeito_e_uma_linha(self) -> None:
        self.subscrever()
        (identificador,) = self.publicar()

        consumidor = self.lancar_consumidor("a", KAMBA_CON_EFEITO="conta")
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: self.consumidos() == 1, ESPERA),
            f"o evento nao foi consumido{self.diagnostico()}",
        )
        self.assertEqual(self.efeitos(), 1)
        self.assertEqual(self.desfechos(consumidor), ["aplicado"])

        # A segunda entrega, pelo caminho real: a fila esquece o *job* e o
        # outbox volta a ter a linha por publicar. Sem o esquecimento, o `add`
        # do BullMQ e idempotente por `jobId` e a republicacao nao entregava
        # nada — um teste de re-entrega que nao re-entrega passava sem provar
        # nada.
        self.esquecer_na_fila(identificador)
        self.republicar(identificador)
        segundo = self.lancar_publicador("p2")
        self.assertTrue(
            esperar_por(lambda: self.pendentes() == 0, ESPERA),
            f"o publicador nao republicou{self.diagnostico()}",
        )
        segundo.parar()

        self.assertTrue(
            esperar_por(lambda: len(self.desfechos(consumidor)) == 2, ESPERA),
            f"a segunda entrega nao chegou ao consumidor{self.diagnostico()}",
        )
        self.assertEqual(self.desfechos(consumidor), ["aplicado", "duplicado"])
        self.assertEqual(self.consumidos(), 1, "duas linhas de deduplicacao")
        self.assertEqual(self.efeitos(), 1, "o efeito repetiu-se")


class TestLigacoes(ComConsumidor):
    """KAM-494: as dezasseis filas partilham poucas ligacoes, e as paradas largam-se."""

    def ligacoes(self) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'ensaio:consumidor'"
        )
        return self.cursor.fetchone()[0]

    def test_as_filas_todas_nao_passam_do_maximo_e_paradas_largam_as_ligacoes(self) -> None:
        self.subscrever()
        agregado = self.agregado_novo()
        # Trinta agregados chegam a quase todas as filas; os seis de um so agregado sao da mesma fila.
        self.emitir(30)
        em_ordem = self.publicar(6, agregado=agregado)

        consumidor = self.lancar_consumidor("a", KAMBA_CON_EFEITO="demora")
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        vistas = [0]

        def acabou() -> bool:
            vistas.append(self.ligacoes())
            return self.consumidos() == 36

        self.assertTrue(esperar_por(acabou, ESPERA), f"nao consumiu tudo{self.diagnostico()}")
        self.assertEqual(max(vistas), 4, "o LIGACOES_POR_CONSUMIDOR, nem mais nem menos")
        self.assertEqual(self.efeitos(), 36)
        self.cursor.execute(
            "SELECT event_id::text FROM platform.evt_acoes WHERE event_id = ANY(%s::uuid[]) "
            "ORDER BY split_part(idempotency_key, ':', 4)::int",
            (em_ordem,),
        )
        self.assertEqual([linha[0] for linha in self.cursor.fetchall()], em_ordem, "a ordem da fila")

        # O `LIGACAO_PARADA_MS` a serio, de 30 s: depois dele, nenhuma.
        self.assertTrue(esperar_por(lambda: self.ligacoes() == 0, 45), "ficou uma ligacao parada aberta")
        self.publicar()
        self.assertTrue(
            esperar_por(lambda: self.consumidos() == 37, ESPERA),
            f"depois de largar as ligacoes nao abriu outra{self.diagnostico()}",
        )

    def test_a_serie_diz_o_que_a_base_diz(self) -> None:
        """Lida como `kamba_batch`, o papel da ligacao que a publica: tem de contar as dos outros papeis."""
        antes = self.metricas_da_dlq()
        lugares = []
        for parametro in ("max_connections", "superuser_reserved_connections", "reserved_connections"):
            self.cursor.execute(f"SHOW {parametro}")
            lugares.append(int(self.cursor.fetchone()[0]))
        self.assertEqual(antes["db_connections_max"], lugares[0] - lugares[1] - lugares[2], "os que um servico pode ter")
        for _ in range(5):
            self.addCleanup(ligacao.ligar("app").close)
        depois = self.metricas_da_dlq()
        self.assertGreaterEqual(depois["db_connections_used"], antes["db_connections_used"] + 5)
        self.cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend'")
        self.assertAlmostEqual(depois["db_connections_used"], self.cursor.fetchone()[0], delta=2)

    def test_uma_recusa_por_falta_de_ligacoes_repete_se(self) -> None:
        self.subscrever()
        # Mais recusas do que ligacoes: uma que gastasse o lugar deixava o consumidor sem nenhum.
        self.publicar(6)
        self.addCleanup(self.cursor.execute, "ALTER ROLE kamba_app CONNECTION LIMIT -1")
        self.cursor.execute("ALTER ROLE kamba_app CONNECTION LIMIT 0")
        consumidor = self.lancar_consumidor(
            "a", KAMBA_CON_EFEITO="conta", KAMBA_CON_ESCADA="1500,1500,1500,1500,1500"
        )
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        with self.assertRaises(Exception) as recusa:
            ligacao.ligar("app")
        self.assertEqual(sqlstate(recusa.exception), "53300", "a recusa que se quer provar")
        time.sleep(2)
        self.assertEqual(self.consumidos(), 0)
        self.cursor.execute("ALTER ROLE kamba_app CONNECTION LIMIT -1")
        self.assertTrue(
            esperar_por(lambda: self.consumidos() == 6, ESPERA),
            f"as entregas recusadas nao se repetiram{self.diagnostico()}",
        )
        self.assertEqual(self.efeitos(), 6)
        self.assertEqual(self.na_dlq(), [])


class TestFalhaPermanente(ComConsumidor):
    """Criterio 2: seis tentativas, depois DLQ."""

    def test_um_handler_que_falha_sempre_abre_uma_entrada_com_seis_tentativas(self) -> None:
        self.subscrever()
        (identificador,) = self.publicar()

        consumidor = self.lancar_consumidor("a", KAMBA_CON_EFEITO="falha")
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: len(self.na_dlq()) == 1, ESPERA_DA_DLQ),
            f"nao abriu entrada na DLQ{self.diagnostico()}",
        )
        (entrada,) = self.na_dlq()
        self.assertEqual(entrada["event_id"], identificador)
        self.assertEqual(entrada["estado"], "aberta")
        self.assertEqual(entrada["tentativas"], 6, "nao foram 1 + 5")
        # A classe e o lugar, e nunca a mensagem, que pode citar um cliente (KAM-456).
        self.assertRegex(
            entrada["erro"], r"^erro_tecnico:Error em consumidor_runner\.ts:\d+$"
        )
        # «envelope P0/P1», do criterio: o que fica guardado e o envelope
        # inteiro, e a sua classe de PII e a que o produtor declarou. Um P2 aqui
        # era conteudo sensivel a ficar numa tabela de operacao.
        self.assertEqual(entrada["versao"], 1)
        self.assertIn(entrada["envelope"]["classe_pii"], ("P0", "P1"))
        self.assertEqual(entrada["envelope"]["id"], identificador)
        # Uma falha tecnica nao e um desfecho: o `processar()` relanca-a para a
        # fila contar. So a ultima tentativa escreve, e escreve `dlq`.
        self.assertEqual(self.desfechos(consumidor), ["dlq"])
        self.assertEqual(self.efeitos(), 0)

    def test_um_evento_que_falha_nao_deixa_marca_de_consumo(self) -> None:
        """A transaccao e uma: se o efeito falha, a marca desaparece com ele.

        E a outra metade do criterio 1. Sem isto, um evento que falhasse ficava
        marcado como consumido e nenhuma re-entrega o voltava a tentar — o
        efeito perdia-se para sempre, que e o modo de falha pior dos dois.
        """
        self.subscrever()
        self.publicar()
        consumidor = self.lancar_consumidor("a", KAMBA_CON_EFEITO="falha")
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: len(self.na_dlq()) == 1, ESPERA_DA_DLQ),
            f"nao abriu entrada na DLQ{self.diagnostico()}",
        )
        self.assertEqual(
            self.consumidos(), 0, "ficou marcado como consumido sem o efeito ter corrido"
        )


class TestOrdem(ComConsumidor):
    """Criterios 3 e 4: a pre-condicao e a transicao invalida."""

    def test_uma_pre_condicao_que_nunca_se_verifica_adia_cinco_vezes_e_vai_a_dlq(self) -> None:
        self.subscrever(tipo="payment.confirmed")
        (identificador,) = self.publicar(tipo="payment.confirmed")

        # A encomenda esta em `criada`: `criada -> paga` nao e transicao valida,
        # e o `seq` nao vem atrasado — logo adia-se, e so na sexta vai a DLQ.
        consumidor = self.lancar_consumidor(
            "a", KAMBA_CON_EFEITO="conta", KAMBA_CON_ESTADO="criada"
        )
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: len(self.na_dlq()) == 1, ESPERA_DA_DLQ),
            f"nao abriu entrada na DLQ{self.diagnostico()}",
        )
        (entrada,) = self.na_dlq()
        self.assertEqual(entrada["tipo"], "payment.confirmed")
        self.assertEqual(entrada["event_id"], identificador)
        self.assertEqual(entrada["tentativas"], 6)
        self.assertIn("adiado_sem_resolver", entrada["erro"])
        self.assertIn("criada -> paga", entrada["erro"])
        # Cinco adiamentos e uma entrada: e o «1 + 5» do criterio 2 visto do
        # outro lado, e a prova de que nenhuma das seis aplicou a transicao.
        self.assertEqual(
            self.desfechos(consumidor), ["adiado"] * 5 + ["dlq"], self.diagnostico()
        )
        self.assertEqual(
            self.efeitos(), 0, "aplicou a transicao invalida — e o que nao pode acontecer"
        )
        self.assertEqual(self.consumidos(), 0, "marcou consumido sem aplicar nada")

    def test_o_agregado_que_ainda_nao_existe_adia_e_nao_aplica(self) -> None:
        """`null` nunca e «pode»: um agregado que nao existe e cedo, nao invalido."""
        self.subscrever(tipo="payment.confirmed")
        self.publicar(tipo="payment.confirmed")

        consumidor = self.lancar_consumidor(
            "a", KAMBA_CON_EFEITO="conta", KAMBA_CON_ESTADO="nenhum"
        )
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: len(self.na_dlq()) == 1, ESPERA_DA_DLQ),
            f"nao abriu entrada na DLQ{self.diagnostico()}",
        )
        (entrada,) = self.na_dlq()
        self.assertIn("ainda nao existe", entrada["erro"].replace("ã", "a"))
        self.assertEqual(self.desfechos(consumidor), ["adiado"] * 5 + ["dlq"])
        self.assertEqual(self.efeitos(), 0)

    def test_um_evento_atrasado_numa_transicao_invalida_vai_directo_a_dlq(self) -> None:
        """Criterio 4: `fora_de_ordem`, numa tentativa so.

        Nao ha tentativa que resolva um evento que vem atrasado numa transicao
        invalida: o atraso nao se desfaz. Por isso nao recua pela escada — abre
        a entrada a primeira, com o codigo que o criterio nomeia.

        Como se produz o atraso: dois eventos do **mesmo** agregado (`seq` 1 e
        2) e a linha de consumo do segundo escrita a mao. Quando o primeiro
        chega, o ultimo `seq` consumido ja e 2 e o dele e 1.
        """
        agregado = self.agregado_novo()
        self.subscrever(tipo="payment.confirmed")
        primeiro, segundo = self.emitir(2, agregado=agregado, tipo="payment.confirmed")
        self.cursor.execute(
            "INSERT INTO platform.events_consumed "
            "(consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq) "
            "VALUES (%s, %s, %s, 'order', %s, 2)",
            (CONSUMER, segundo, self.tenant, agregado),
        )
        publicador = self.lancar_publicador("p")
        self.assertTrue(
            esperar_por(lambda: self.pendentes() == 0, ESPERA),
            f"o publicador nao publicou{self.diagnostico()}",
        )
        publicador.parar()

        consumidor = self.lancar_consumidor(
            "a", KAMBA_CON_EFEITO="conta", KAMBA_CON_ESTADO="criada"
        )
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: len(self.na_dlq()) == 1, ESPERA_DA_DLQ),
            f"nao abriu entrada na DLQ{self.diagnostico()}",
        )
        (entrada,) = self.na_dlq()
        self.assertEqual(entrada["event_id"], primeiro)
        self.assertEqual(entrada["erro"], "fora_de_ordem")
        self.assertEqual(
            entrada["tentativas"], 1, "recuou pela escada em vez de ir directo"
        )
        self.assertEqual(self.desfechos(consumidor, primeiro), ["dlq"])
        self.assertEqual(self.efeitos(), 0)


class TestEnvelopeIlegivel(ComConsumidor):
    """O que acontece quando o arquivo nao responde pelo evento.

    A leitura do envelope corre **antes** da politica, e por isso fora dela. Um
    erro ali, deixado a subir, esgotava as seis tentativas e deixava o *job* em
    `failed` no Redis — sem linha na DLQ, sem metrica e sem alerta —, e como
    nao ha `events_consumed` nem `events_dlq` o reconciliador voltava a
    enfileira-lo de cinco em cinco minutos durante 24 h. Um ciclo silencioso.

    O que fecha o laco sao **dois** testes, e nenhum deles sozinho: este, que
    prova que a entrada e aberta, e o
    `TestReposicao.test_o_que_esta_na_dlq_nao_volta`, que prova que uma entrada
    na DLQ tira o evento dos candidatos a reposicao. Houve aqui um terceiro, e
    saiu: afirmava que um evento ilegivel nao era reposto, mas passava porque a
    linha do arquivo tinha sido apagada e a consulta do §6.5 nem o encontrava —
    verdadeiro pela razao errada, que e a classe de defeito que esta suite
    existe para nao ter.
    """

    def test_um_evento_que_o_arquivo_nao_tem_acaba_na_dlq(self) -> None:
        self.subscrever()
        (identificador,) = self.publicar()
        # O arquivo perde a linha. Na pratica isto acontece ao contrario — o
        # *job* chega antes do `COMMIT` que arquiva —, e o efeito e o mesmo:
        # a leitura devolve zero linhas.
        self.cursor.execute(
            "DELETE FROM platform.events_log WHERE event_id = %s", (identificador,)
        )

        consumidor = self.lancar_consumidor("a", KAMBA_CON_EFEITO="conta")
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: len(self.na_dlq()) == 1, ESPERA_DA_DLQ),
            f"o evento ilegivel nao deixou entrada na DLQ{self.diagnostico()}",
        )
        (entrada,) = self.na_dlq()
        self.assertEqual(entrada["event_id"], identificador)
        self.assertEqual(entrada["tipo"], "evt.ilegivel")
        self.assertEqual(entrada["versao"], 0)
        self.assertEqual(entrada["tentativas"], 6)
        self.assertIn("events_log", entrada["erro"])
        # O que fica no lugar do envelope **diz** que nao e um envelope: sem
        # isso, alguem le a entrada e tenta reprocessa-la como se fosse um
        # evento. Guarda o `event_id` e o motivo, e mais nada.
        substituto = entrada["envelope"]
        self.assertEqual(substituto["id"], identificador)
        self.assertIn("aviso", substituto)
        self.assertNotIn("payload", substituto)
        self.assertEqual(self.consumidos(), 0)
        self.assertEqual(self.efeitos(), 0)


class TestOConsumidorQueChegaAntesDoCommit(ComConsumidor):
    """KAM-611: o publicador poe o *job* na fila antes do `COMMIT` que arquiva, e um consumidor parado chega primeiro."""

    ATRASO_DO_COMMIT_S = 0.3

    def setUp(self) -> None:
        super().setUp()
        self.cursor.execute(
            "CREATE FUNCTION platform.commit_lento() RETURNS trigger LANGUAGE plpgsql AS "
            f"$$ BEGIN PERFORM pg_sleep({self.ATRASO_DO_COMMIT_S}); RETURN NULL; END $$"
        )
        self.addCleanup(self.cursor.execute, "DROP FUNCTION IF EXISTS platform.commit_lento() CASCADE")
        self.cursor.execute(
            "CREATE CONSTRAINT TRIGGER commit_lento AFTER UPDATE OF publicado_at ON platform.events_outbox "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION platform.commit_lento()"
        )

    def test_nao_espera_os_cinco_segundos_do_adiar(self) -> None:
        self.subscrever()
        consumidor = self.lancar_consumidor("a", KAMBA_CON_EFEITO="conta")
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        (identificador,) = self.publicar()
        self.assertTrue(esperar_por(lambda: self.consumidos() == 1, ESPERA), self.diagnostico())
        self.cursor.execute(
            "SELECT extract(epoch FROM c.processado_at - o.publicado_at) FROM platform.events_consumed c "
            "JOIN platform.events_outbox o USING (event_id) WHERE event_id = %s",
            (identificador,),
        )
        demora = float(self.cursor.fetchone()[0])
        # `publicado_at` e de antes do `COMMIT`: abaixo do atraso dele, o caso nao se provou.
        self.assertGreater(demora, self.ATRASO_DO_COMMIT_S * 0.9)
        self.assertLess(demora, 2.0, "o cliente esperou pelo adiar")
        self.assertEqual(self.efeitos(), 1)


class TestReposicao(ComConsumidor):
    """Criterio 8: o que o Redis perdeu volta a fila."""

    def test_depois_de_limpar_a_fila_o_evento_volta_a_ser_enfileirado(self) -> None:
        self.subscrever()
        (identificador,) = self.publicar()
        fila = self.nome_da_fila(identificador)
        self.assertEqual(self.fila.pendentes(fila), 1)

        # O Redis perde tudo. A linha do outbox ja esta publicada, pelo que o
        # publicador nao lhe volta a tocar: sem reconciliador, o evento
        # desaparece — e e esse o buraco que o criterio 8 fecha.
        self.fila.limpar()
        self.assertEqual(self.fila.pendentes(fila), 0)

        reposicao = self.repor_uma_vez()
        self.assertTrue(
            esperar_por(lambda: self.fila.pendentes(fila) == 1, ESPERA),
            f"o evento nao voltou a fila{self.diagnostico()}",
        )
        self.assertEqual(
            self.fila.espera(fila), [identificador], "voltou outro, ou mais do que um"
        )
        self.assertTrue(self.esperar_fim(reposicao), self.diagnostico())

    def test_o_evento_reposto_traz_o_tenant_e_e_consumido(self) -> None:
        """Repor sem `tenant_id` era repor para a DLQ.

        O consumidor e `kamba_app`, sujeito a RLS: sem contexto, a leitura do
        arquivo devolve zero linhas e o evento reposto ia para a DLQ como
        «evento desconhecido». Este teste e o que apanha essa regressao —
        verificar so que o *job* voltou a fila nao a apanhava.
        """
        self.subscrever()
        self.publicar()
        self.fila.limpar()
        reposicao = self.repor_uma_vez()
        self.assertTrue(self.esperar_fim(reposicao), self.diagnostico())

        consumidor = self.lancar_consumidor("a", KAMBA_CON_EFEITO="conta")
        self.assertTrue(self.esperar_arranque(consumidor), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: self.consumidos() == 1, ESPERA),
            f"o evento reposto nao foi consumido{self.diagnostico()}",
        )
        self.assertEqual(self.desfechos(consumidor), ["aplicado"])
        self.assertEqual(self.na_dlq(), [], "o evento reposto foi para a DLQ")
        self.assertEqual(self.efeitos(), 1)

    def test_uma_subscricao_nova_nao_traz_o_que_aconteceu_antes_dela(self) -> None:
        """KAM-485: uma migracao que subscreve um tipo nao entrega as ultimas 24 h a quem acabou de o subscrever."""
        self.subscrever(consumer="outro_consumidor")
        (antes,) = self.publicar()
        self.cursor.execute(
            "UPDATE platform.events_log SET registado_em = registado_em - interval '2 minutes' WHERE event_id = %s",
            (antes,),
        )
        self.fila.limpar()
        self.subscrever(nova=True)

        reposicao = self.repor_uma_vez()
        self.assertTrue(self.esperar_fim(reposicao), self.diagnostico())
        self.assertEqual(self.fila.pendentes(self.nome_da_fila(antes)), 0, "o evento de antes chegou ao consumidor novo")
        self.assertEqual(
            self.fila.pendentes(self.nome_da_fila(antes, "outro_consumidor")), 1, "o de quem ja subscrevia nao voltou"
        )

    def test_um_evento_escrito_durante_a_migracao_que_o_subscreve_nao_se_perde(self) -> None:
        """KAM-485: o publicador ainda nao ve a subscricao, e e a reposicao que o entrega.

        A transaccao do evento abre antes da da migracao: o `registado_em` dele e anterior ao `now()` dela.
        """
        negocio, migracao = ligacao.ligar("admin"), ligacao.ligar("admin")
        self.addCleanup(negocio.close)
        self.addCleanup(migracao.close)
        do_negocio, da_migracao = negocio.cursor(), migracao.cursor()
        do_negocio.execute("SELECT now()")
        da_migracao.execute(
            "INSERT INTO platform.evt_subscricoes (consumer, tipo, finalidade) VALUES (%s, %s, 'transacao')",
            (CONSUMER, TIPO),
        )
        do_negocio.execute(
            "SELECT platform.evt_emitir(%s, 1::smallint, %s, 'order', %s, '{}'::jsonb, 'P1')",
            (TIPO, self.tenant, self.agregado_novo()),
        )
        durante = str(do_negocio.fetchone()[0])
        negocio.commit()
        self.publicar(0)
        self.assertEqual(self.fila.pendentes(self.nome_da_fila(durante)), 0, "o publicador ja via a subscricao")
        migracao.commit()

        reposicao = self.repor_uma_vez()
        self.assertTrue(self.esperar_fim(reposicao), self.diagnostico())
        self.assertEqual(self.fila.pendentes(self.nome_da_fila(durante)), 1, "o evento perdeu-se")

    def test_o_que_ja_foi_consumido_nao_volta(self) -> None:
        """A reposicao le o consumo: repor o que ja produziu efeito era duplicar."""
        self.subscrever()
        (identificador,) = self.publicar()
        self.cursor.execute(
            "INSERT INTO platform.events_consumed "
            "(consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq) "
            "VALUES (%s, %s, %s, 'order', 'agg-consumido', 1)",
            (CONSUMER, identificador, self.tenant),
        )
        self.fila.limpar()

        reposicao = self.repor_uma_vez()
        self.assertTrue(self.esperar_fim(reposicao), self.diagnostico())
        self.assertEqual(
            self.fila.pendentes(self.nome_da_fila(identificador)),
            0,
            "repos um evento que ja tinha sido consumido",
        )

    def test_o_que_esta_na_dlq_nao_volta(self) -> None:
        """Uma entrada na DLQ e um efeito por aplicar **com dono**.

        Repo-lo era entregar outra vez o que ja esta a espera de uma decisao
        humana — e o reprocessamento tem caminho proprio, auditado, na CLI.
        """
        self.subscrever()
        (identificador,) = self.publicar()
        self.cursor.execute(
            "INSERT INTO platform.events_dlq "
            "(consumer, event_id, tipo, versao, tenant_id, envelope, erro, tentativas) "
            "VALUES (%s, %s, 'order.created', 1, %s, %s::jsonb, 'erro', 6)",
            (CONSUMER, identificador, self.tenant, json.dumps({"id": identificador})),
        )
        self.fila.limpar()

        reposicao = self.repor_uma_vez()
        self.assertTrue(self.esperar_fim(reposicao), self.diagnostico())
        self.assertEqual(self.fila.pendentes(self.nome_da_fila(identificador)), 0)

    def test_com_a_carencia_do_documento_o_que_passou_dos_dez_minutos_volta(self) -> None:
        """A carencia tambem tem de deixar passar, e nao so travar.

        Os outros testes desta classe correm com carencia zero, e o seguinte
        prova que a de producao **trava** o que e recente. Sozinhos, os dois
        passavam com o sinal da comparacao trocado ou com o parametro ignorado:
        nada provaria que, com os dez minutos do §6.5, um evento mais velho e
        de facto reposto. E este teste que fecha essa assimetria — e fecha-a
        sem esperar dez minutos, recuando o `registado_em` do arquivo, que e a
        coluna que a consulta le.
        """
        self.subscrever()
        (identificador,) = self.publicar()
        self.cursor.execute(
            "UPDATE platform.events_log SET registado_em = now() - interval '11 minutes' "
            " WHERE event_id = %s",
            (identificador,),
        )
        self.fila.limpar()

        reposicao = self.repor_uma_vez(KAMBA_RECON_CARENCIA="600")
        self.assertTrue(
            esperar_por(
                lambda: self.fila.pendentes(self.nome_da_fila(identificador)) == 1, ESPERA
            ),
            f"nao repos um evento publicado ha onze minutos{self.diagnostico()}",
        )
        self.assertTrue(self.esperar_fim(reposicao), self.diagnostico())

    def test_a_carencia_do_documento_protege_o_que_acabou_de_ser_publicado(self) -> None:
        """Com os dez minutos do §6.5, um evento fresco **nao** se repoe.

        E a prova de que a carencia nao e decoracao — e a justificacao de a
        acelerar nos outros testes: com o valor do documento, um evento
        publicado agora nao e candidato, e a suite nao teria como o observar sem
        esperar dez minutos reais.
        """
        self.subscrever()
        (identificador,) = self.publicar()
        self.fila.limpar()

        reposicao = self.repor_uma_vez(KAMBA_RECON_CARENCIA="600")
        self.assertTrue(self.esperar_fim(reposicao), self.diagnostico())
        self.assertEqual(
            self.fila.pendentes(self.nome_da_fila(identificador)),
            0,
            "repos um evento publicado ha segundos: a carencia nao foi respeitada",
        )
        passagens = [
            linha for linha in reposicao.linhas() if linha.get("evento") == "passagem"
        ]
        self.assertEqual([p.get("encontradas") for p in passagens], [0])


class TestTipoPorConhecer(ComConsumidor):
    """KAM-485: o tipo que o consumidor ainda nao conhece espera, e nao trava a particao dele."""

    def test_o_seguinte_da_mesma_fila_passa_enquanto_o_primeiro_espera(self) -> None:
        pedidos: list[str] = []
        por_conhecer: set[str] = set()

        class Consumidor(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                evento = json.loads(self.rfile.read(int(self.headers["content-length"])))["event_id"]
                pedidos.append(evento)
                espera = evento in por_conhecer
                corpo = b'{"outcome": "adiado"}' if espera else b'{"outcome": "aplicado"}'
                self.send_response(503 if espera else 200)
                if espera:
                    self.send_header("Retry-After", "600")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)

            def log_message(self, *_args) -> None:
                return

        self.subscrever()
        novo, conhecido = self.publicar(2, agregado=self.agregado_novo())
        por_conhecer.add(novo)
        self.assertEqual(self.nome_da_fila(novo), self.nome_da_fila(conhecido), "a mesma fila")
        self._lancar_a_ponte(Consumidor)
        self.assertTrue(esperar_por(lambda: conhecido in pedidos, ESPERA), f"ficou preso atras do primeiro{self.diagnostico()}")
        self.assertEqual(pedidos, [novo, conhecido], "o que espera voltou antes da hora, ou a ordem mudou")

    def test_uma_espera_nao_gasta_tentativas_e_a_falha_seguinte_gasta(self) -> None:
        """KAM-492: contra o BullMQ de verdade, que e quem conta as tentativas."""
        desde = "1793000000000"
        pedidos: list[tuple[int, str | None]] = []

        class Consumidor(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                corpo = json.loads(self.rfile.read(int(self.headers["content-length"])))
                pedidos.append((corpo["tentativas"], self.headers.get("x-kamba-espera-desde")))
                # Tres esperas, uma falha, e o fim.
                self.send_response(503 if len(pedidos) <= 4 else 200)
                self.send_header("Retry-After", "1")
                if len(pedidos) <= 3:
                    self.send_header("x-kamba-espera-desde", desde)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_args) -> None:
                return

        self.subscrever()
        self.publicar()
        self._lancar_a_ponte(Consumidor)
        self.assertTrue(esperar_por(lambda: len(pedidos) >= 5, ESPERA), f"{pedidos}{self.diagnostico()}")
        self.assertEqual(pedidos, [(1, "0"), (1, desde), (1, desde), (1, desde), (2, desde)])

    def _lancar_a_ponte(self, consumidor: type[BaseHTTPRequestHandler]) -> None:
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), consumidor)
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.processos.append(node.lancar(
            ["tests_bd/ponte_runner.ts"],
            {
                "KAMBA_QUEUE_URL": node.url_da_fila(False),
                "KAMBA_PONTE_CONSUMERS": CONSUMER,
                "KAMBA_PONTE_ALVO": f"http://127.0.0.1:{servidor.server_port}",
            },
            rotulo="ponte",
            registo=self.registos / "ponte.log",
        ))


class TestReprocessar(ComConsumidor):
    """KAM-429: o que a operacao manda reprocessar volta a produzir o efeito, e uma vez."""

    def _mandar_a_dlq(self) -> str:
        """Um evento que falhou de vez, pelo caminho real. O *job* fica na fila como falhado."""
        self.subscrever()
        (identificador,) = self.publicar()
        avariado = self.lancar_consumidor("avariado", KAMBA_CON_EFEITO="falha")
        self.assertTrue(self.esperar_arranque(avariado), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: len(self.na_dlq()) == 1, ESPERA_DA_DLQ),
            f"nao abriu entrada na DLQ{self.diagnostico()}",
        )
        avariado.parar()
        return identificador

    def _repor(self) -> None:
        self.assertTrue(self.esperar_fim(self.repor_uma_vez()), self.diagnostico())

    def test_uma_entrada_reprocessada_volta_a_fila_e_o_efeito_corre_uma_vez(self) -> None:
        identificador = self._mandar_a_dlq()
        (entrada,) = self.na_dlq()
        # Aberta, espera por uma pessoa: a reposicao nao lhe toca.
        self._repor()
        self.assertEqual(self.fila.pendentes(self.nome_da_fila(identificador)), 0)

        dlq.reprocessar(self.cursor, entrada["id"], "ana")
        self._repor()
        self.assertEqual(
            self.fila.pendentes(self.nome_da_fila(identificador)),
            1,
            f"reprocessar nao repos o evento na fila{self.diagnostico()}",
        )

        reparado = self.lancar_consumidor("reparado", KAMBA_CON_EFEITO="conta")
        self.assertTrue(self.esperar_arranque(reparado), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: self.consumidos() == 1, ESPERA),
            f"o evento reposto nao foi consumido{self.diagnostico()}",
        )
        self.assertEqual(self.efeitos(), 1)

        # Consumido, nao volta: nem por outra passagem, nem com a fila vazia. O
        # consumidor pára antes, senao tirava da fila o que se quer ver la.
        reparado.parar()
        self.fila.limpar()
        self._repor()
        self.assertEqual(self.fila.pendentes(self.nome_da_fila(identificador)), 0)
        self.assertEqual(self.efeitos(), 1, "o efeito repetiu-se")

    def test_um_falhado_sem_consumo_nem_entrada_na_dlq_volta_a_fila(self) -> None:
        """KAM-464: o BullMQ da por falhado, sem chamar o consumidor, o trabalho interrompido duas vezes.

        O estado e o mesmo de uma entrada que nunca se gravou, e e assim que aqui se
        chega a ele: esperar por duas trancas caducadas levava dois minutos.
        """
        identificador = self._mandar_a_dlq()
        self.cursor.execute("DELETE FROM platform.events_dlq WHERE event_id = %s", (identificador,))
        self._repor()
        self.assertEqual(
            self.fila.pendentes(self.nome_da_fila(identificador)), 1,
            f"o evento perdido ficou preso no job falhado{self.diagnostico()}",
        )
        reparado = self.lancar_consumidor("reparado", KAMBA_CON_EFEITO="conta")
        self.assertTrue(self.esperar_arranque(reparado), self.diagnostico())
        self.assertTrue(esperar_por(lambda: self.consumidos() == 1, ESPERA), self.diagnostico())
        self.assertEqual(self.efeitos(), 1)

    def test_uma_passagem_a_mais_nao_entrega_outra_vez_nem_repoe_o_que_voltou_a_falhar(self) -> None:
        """Entre a reposicao e o efeito passa uma escada inteira, e o reconciliador nao pára.

        O *job* reposto e mais novo do que a resolucao: outra passagem nao o larga. E um
        que volte a falhar abre a sua entrada, e volta a esperar por uma pessoa.
        """
        identificador = self._mandar_a_dlq()
        dlq.reprocessar(self.cursor, self.na_dlq()[0]["id"], "ana")
        self._repor()
        fila = self.nome_da_fila(identificador)
        nascido = self.fila.comando("HGET", f"bull:{fila}:{identificador}", "timestamp")
        self._repor()
        self.assertEqual(self.fila.pendentes(fila), 1, "a segunda passagem duplicou o job")
        self.assertEqual(
            self.fila.comando("HGET", f"bull:{fila}:{identificador}", "timestamp"),
            nascido,
            "a segunda passagem largou um job por fazer",
        )

        avariado = self.lancar_consumidor("outra", KAMBA_CON_EFEITO="falha")
        self.assertTrue(self.esperar_arranque(avariado), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: len(self.na_dlq()) == 2, ESPERA_DA_DLQ),
            f"a segunda falha nao abriu entrada{self.diagnostico()}",
        )
        avariado.parar()
        self._repor()
        self.assertEqual(self.fila.pendentes(fila), 0, "repos uma entrada aberta")

        # Descartada: a decisao de nao aplicar vence a de reprocessar que ficou para tras.
        aberta = next(e for e in self.na_dlq() if e["estado"] == "aberta")
        dlq.descartar(self.cursor, aberta["id"], "ana")
        self._repor()
        self.assertEqual(self.fila.pendentes(fila), 0, "repos um evento descartado")


    def test_volta_so_ao_consumidor_da_entrada_e_mesmo_com_o_evento_fora_da_janela(self) -> None:
        """A janela conta-se da resolucao: quem repara leva dias, e o evento nao rejuvenesce."""
        identificador = self._mandar_a_dlq()
        self.subscrever(consumer="outro_consumidor")
        self.cursor.execute(
            "INSERT INTO platform.events_consumed "
            "(consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq) "
            "VALUES ('outro_consumidor', %s, %s, 'order', 'agg-outro', 1)",
            (identificador, self.tenant),
        )
        self.cursor.execute(
            "UPDATE platform.events_log SET ocorrido_em = now() - interval '20 minutes' "
            " WHERE event_id = %s",
            (identificador,),
        )
        dlq.reprocessar(self.cursor, self.na_dlq()[0]["id"], "ana")
        self.assertTrue(
            self.esperar_fim(self.repor_uma_vez(KAMBA_RECON_JANELA="600")), self.diagnostico()
        )
        self.assertEqual(self.fila.pendentes(self.nome_da_fila(identificador)), 1)
        self.assertEqual(
            self.fila.pendentes(self.nome_da_fila(identificador, "outro_consumidor")), 0
        )

    def test_so_o_concluido_que_ja_e_a_reposicao_trava_a_seguinte(self) -> None:
        identificador = self._mandar_a_dlq()
        dlq.reprocessar(self.cursor, self.na_dlq()[0]["id"], "ana")
        self._repor()
        fila = self.nome_da_fila(identificador)

        # Falhou outra vez e a base estava em baixo: nao ha entrada aberta, so um
        # job falhado mais novo do que a resolucao. Tem de voltar na mesma.
        avariado = self.lancar_consumidor("outra", KAMBA_CON_EFEITO="falha")
        self.assertTrue(self.esperar_arranque(avariado), self.diagnostico())
        self.assertTrue(
            esperar_por(lambda: len(self.na_dlq()) == 2, ESPERA_DA_DLQ), self.diagnostico()
        )
        avariado.parar()
        self.cursor.execute(
            "DELETE FROM platform.events_dlq WHERE event_id = %s AND estado = 'aberta'",
            (identificador,),
        )
        self._repor()
        self.assertEqual(self.fila.pendentes(fila), 1, "um job falhado travou a reposicao")

        # Concluido sem marca de consumo (a ponte responde 200 ao que o AGR recusa):
        # ja foi entregue depois da resolucao, e nao se entrega de cinco em cinco minutos.
        reparado = self.lancar_consumidor("reparado", KAMBA_CON_EFEITO="conta")
        self.assertTrue(self.esperar_arranque(reparado), self.diagnostico())
        self.assertTrue(esperar_por(lambda: self.consumidos() == 1, ESPERA), self.diagnostico())
        reparado.parar()
        self.cursor.execute(
            "DELETE FROM platform.events_consumed WHERE event_id = %s", (identificador,)
        )
        self._repor()
        self.assertEqual(self.fila.pendentes(fila), 0, "largou um concluido mais novo")


class TestArranque(ComConsumidor):
    """Criterio 7, primeira metade: a base recusa a configuracao errada."""

    def test_a_base_recusa_a_subscricao_de_pagamento_sem_ordem(self) -> None:
        """A verificacao de arranque e a segunda metade, e corre em TypeScript.

        Esta e a restricao da revisao 0005, que faz a configuracao errada ser
        **recusada** em vez de detectada — e continua a valer se alguem nao
        chamar a verificacao.
        """
        import pg8000.dbapi

        with self.assertRaises(pg8000.dbapi.DatabaseError) as apanhado:
            self.subscrever(
                consumer="ensaio-mau", tipo="payment.confirmed", exige_ordem=False
            )
        self.assertIn("evt_subscricoes_payment_exige_ordem", str(apanhado.exception))

    def test_com_ordem_a_mesma_subscricao_entra(self) -> None:
        self.subscrever(consumer="ensaio-bom", tipo="payment.confirmed")
        self.cursor.execute(
            "SELECT exige_ordem FROM platform.evt_subscricoes WHERE consumer = 'ensaio-bom'"
        )
        self.assertEqual(self.cursor.fetchone()[0], True)

    def test_um_tipo_que_nao_e_pagamento_entra_sem_ordem(self) -> None:
        """A restricao e sobre `payment.%` e mais nada: o resto fica como estava."""
        self.subscrever(consumer="ensaio-sem", tipo="order.created", exige_ordem=False)
        self.cursor.execute(
            "SELECT exige_ordem FROM platform.evt_subscricoes WHERE consumer = 'ensaio-sem'"
        )
        self.assertEqual(self.cursor.fetchone()[0], False)


class TestRetencao(ComConsumidor):
    """As duas funcoes de retencao, que o agendador vai chamar (KAM-071/080)."""

    def test_a_janela_de_deduplicacao_apaga_o_que_passou_de_90_dias(self) -> None:
        self.cursor.execute(
            "INSERT INTO platform.events_consumed "
            "(consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq, "
            " processado_at) VALUES (%s, %s, %s, 'order', 'agg-velho', 1, "
            " now() - interval '91 days')",
            (CONSUMER, str(uuid.uuid4()), self.tenant),
        )
        self.cursor.execute(
            "INSERT INTO platform.events_consumed "
            "(consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq) "
            "VALUES (%s, %s, %s, 'order', 'agg-novo', 2)",
            (CONSUMER, str(uuid.uuid4()), self.tenant),
        )
        self.cursor.execute("SELECT platform.evt_limpar_consumidos()")
        self.assertEqual(self.cursor.fetchone()[0], 1)
        self.assertEqual(self.consumidos(), 1, "apagou a linha nova, ou nao apagou a velha")

    def test_a_retencao_recusa_uma_janela_menor_do_que_a_re_entrega_da_meta(self) -> None:
        """Sete dias e o minimo: abaixo disso um evento re-entregue repete o efeito."""
        import pg8000.dbapi

        with self.assertRaises(pg8000.dbapi.DatabaseError) as apanhado:
            self.cursor.execute("SELECT platform.evt_limpar_consumidos(3)")
        self.assertIn("Meta", str(apanhado.exception))

    def test_a_dlq_so_apaga_o_que_foi_resolvido(self) -> None:
        for estado, resolvido, quem in (
            ("aberta", "NULL", None),
            ("descartada", "now() - interval '31 days'", "alguem"),
        ):
            self.cursor.execute(
                "INSERT INTO platform.events_dlq "
                "(consumer, event_id, tipo, versao, tenant_id, envelope, erro, tentativas, "
                " estado, resolvido_at, resolvido_por) "
                f"VALUES (%s, %s, 'order.created', 1, %s, %s::jsonb, 'erro', 6, %s, "
                f"{resolvido}, %s)",
                (
                    CONSUMER,
                    str(uuid.uuid4()),
                    self.tenant,
                    json.dumps({"id": str(uuid.uuid4())}),
                    estado,
                    quem,
                ),
            )
        self.cursor.execute("SELECT platform.evt_limpar_dlq()")
        self.assertEqual(self.cursor.fetchone()[0], 1)
        restantes = self.na_dlq()
        self.assertEqual(len(restantes), 1)
        self.assertEqual(
            restantes[0]["estado"], "aberta", "apagou a aberta, que e um efeito por aplicar"
        )


class TestMetricasDaDlq(ComConsumidor):
    """O que as regras de alerta da DLQ leem, contra a tabela (KAM-465)."""

    def _aberta(self, tipo: str, ha: str) -> None:
        self.cursor.execute(
            "INSERT INTO platform.events_dlq "
            "(consumer, event_id, tipo, versao, tenant_id, envelope, erro, tentativas, criado_at) "
            "VALUES (%s, %s, %s, 1, %s, '{}'::jsonb, 'erro', 6, now() - %s::interval)",
            (CONSUMER, str(uuid.uuid4()), tipo, self.tenant, ha),
        )

    def test_uma_resposta_antiga_nao_tem_idade_e_a_nova_tem_a_dela(self) -> None:
        for _ in range(3):
            self._aberta("agent.replied", "25 hours")
        lido = self.metricas_da_dlq()
        self.assertEqual(lido["evt_dlq_open:agent.replied"], 3)
        self.assertNotIn("evt_dlq_age_seconds:agent.replied", lido)

        self._aberta("agent.replied", "2 minutes")
        lido = self.metricas_da_dlq()
        self.assertEqual(lido["evt_dlq_open:agent.replied"], 4)
        self.assertAlmostEqual(lido["evt_dlq_age_seconds:agent.replied"], 120, delta=60)

    def test_os_outros_tipos_nao_perdem_o_interesse_e_fechar_cala(self) -> None:
        self._aberta("order.created", "10 days")
        self._aberta("order.created", "1 minute")
        lido = self.metricas_da_dlq()
        self.assertAlmostEqual(lido["evt_dlq_age_seconds:order.created"], 864_000, delta=60)

        self.cursor.execute(
            "UPDATE platform.events_dlq SET estado = 'reprocessada', "
            "resolvido_at = now(), resolvido_por = 'ensaio' WHERE tipo = 'order.created'"
        )
        lido = self.metricas_da_dlq()
        self.assertEqual([c for c in lido if ":" in c], [])
        self.assertGreater(lido["evt_dlq_read_timestamp_seconds"], 0)


if __name__ == "__main__":
    unittest.main()
