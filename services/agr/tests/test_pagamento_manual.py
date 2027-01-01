"""O pagamento manual pelo WhatsApp (KAM-318): o «paguei» do cliente e o valor do dono.

O que aqui se mede e a **ligacao**: que a declaracao chama a `manual_declarar`
com o contacto e a mensagem do turno, abre a accao do dono e avisa-o; que o
valor do dono vai a `manual_confirmar` da unica accao pendente, sem LLM; e que
a resposta diz a decisao que a base tomou. A decisao e da base, e prova-se
contra o PostgreSQL em `db/tests_agr/test_pagamento_manual.py`.

As cadeias SQL correm contra um cursor de ensaio que responde por constante: o
que se confere aqui e a ordem, os argumentos e o que se escreve ou nao.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import re
import unittest
import uuid
from types import SimpleNamespace
from typing import Any
from unittest import mock

from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.tls import resposta_no_painel
from kamba_agr.tls.camada import ToolLayer
from kamba_agr.tls.catalogo import catalogo_do_piloto, get_store_info
from kamba_agr.tls.especificacoes import DISPENSAS_DO_PASSO_4, Catalogo, EspecificacaoDeTool
from kamba_agr.tls.vendedor import especificacoes_do_vendedor
from kamba_agr.verticais.dono import build_graph as grafo_do_dono
from kamba_agr.verticais.dono import nos as nos_do_dono
from kamba_agr.verticais.vendedor import arestas as tabela
from kamba_agr.verticais.vendedor import build_graph as grafo_do_vendedor
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio
from kamba_agr.verticais.vendedor.textos import TEXTOS_DA_CONSULTA
from test_tls import _Ligacao
from test_vendedor import LOJA, PERSONA, Relogio, Saida, estado_de

AGORA = datetime.datetime(2026, 12, 7, 12, 0, tzinfo=datetime.UTC)
TENANT = str(uuid.uuid4())
CLIENTE = str(uuid.uuid4())
DONO = str(uuid.uuid4())
COBRANCA = str(uuid.uuid4())
OUTRA = str(uuid.uuid4())
ACCAO = str(uuid.uuid4())
CONFIRMACAO = str(uuid.uuid4())
NUMERO = "K7M3QXAB"
OUTRO_NUMERO = "P4R8TVWZ"


# ------------------------------------------------------------------ o parser


class TestOValorDoDono(unittest.TestCase):
    """A forma da mensagem do dono: so um valor, ou o pedido e o valor."""

    def test_as_formas_de_um_valor_so(self) -> None:
        for texto in ("25000", "25 000", "25.000", "25 000 Kz", "25000kz", "Kz 25 000", " 25 000 "):
            with self.subTest(texto=texto):
                self.assertEqual(pm.ler_mensagem_do_dono(texto), (None, 2_500_000))

    def test_a_escala_e_a_unidade_menor(self) -> None:
        # `MINOR_POR_KZ` = 100 (`dinheiro.ts`): um kwanza sao cem centimos.
        self.assertEqual(pm.ler_mensagem_do_dono("1"), (None, 100))

    def test_o_pedido_e_o_valor(self) -> None:
        self.assertEqual(pm.ler_mensagem_do_dono(f"{NUMERO} 25 000"), (NUMERO, 2_500_000))
        self.assertEqual(pm.ler_mensagem_do_dono(f"{NUMERO.lower()} 25.000 Kz"), (NUMERO, 2_500_000))
        self.assertEqual(pm.ler_mensagem_do_dono("12345678 25000"), ("12345678", 2_500_000))

    def test_um_valor_de_oito_algarismos_nao_e_um_pedido(self) -> None:
        self.assertEqual(pm.ler_mensagem_do_dono("25000000 Kz"), (None, 2_500_000_000))

    def test_o_que_nao_e_so_um_valor(self) -> None:
        for texto in (
            "dois",
            "obrigado",
            "bom dia",
            "quanto vendi hoje?",
            "25 mais 3",
            "ORC-ABCDEFGH 120 mil",
            "o cliente pagou 25000 e 3000",
            "12.5",
            "",
        ):
            with self.subTest(texto=texto):
                self.assertIsNone(pm.ler_mensagem_do_dono(texto))


# ------------------------------------------------------------ o dominio


#: O aviso do dono em numerario (KAM-401), inteiro.
EM_NUMERARIO = pm.AO_DONO_EM_NUMERARIO + "\n" + pm.DESAFIO_EM_NUMERARIO


class _Cursor:
    """Responde por cadeia SQL. Cada resposta e uma lista de linhas, consumida por ordem."""

    def __init__(self, respostas: dict[str, list[Any]]) -> None:
        self.respostas = {sql: list(linhas) for sql, linhas in respostas.items()}
        self.executados: list[tuple[str, tuple]] = []
        self._ultima: Any = None

    def execute(self, sql: str, parametros: tuple = ()) -> None:
        self.executados.append((sql, tuple(parametros)))
        fila = self.respostas.get(sql)
        self._ultima = fila.pop(0) if fila else None

    def fetchone(self) -> Any:
        return self._ultima

    def fetchall(self) -> Any:
        return self._ultima or []

    def sqls(self) -> list[str]:
        return [sql for sql, _ in self.executados]


class _ComCursor(unittest.TestCase):
    def _com(self, respostas: dict[str, list[Any]]) -> _Cursor:
        cursor = _Cursor(respostas)

        @contextlib.contextmanager
        def tx(_ligacao, tenant):
            self.assertEqual(tenant, TENANT)
            yield cursor

        remendo = mock.patch.object(pm.tenant_guard, "tx", tx)
        remendo.start()
        self.addCleanup(remendo.stop)
        self.avisos: list[tuple] = []
        aviso = mock.patch.object(
            pm.orcamento, "avisar_o_dono", lambda *a: self.avisos.append(a[2:5]) or "r"
        )
        aviso.start()
        self.addCleanup(aviso.stop)
        return cursor


class TestADeclaracao(_ComCursor):
    """Criterio 3: a `manual_declarar`, a accao do dono e o aviso, numa transaccao."""

    def _respostas(self, cobrancas, repetida=False, dono=(DONO,), accao=(ACCAO,), metodo="manual"):
        return {
            pm.SQL_COBRANCAS_DO_CONTACTO: [[(*c[:3], metodo, c[3:] == ("a nascer",)) for c in cobrancas]],
            pm.SQL_DONO_DO_TENANT: [dono],
            pm.accoes.SQL_PROPOR: [accao],
            pm.accoes.SQL_ACCAO_DA_REF: [(ACCAO,)],
            pm.SQL_MANUAL_DECLARAR: [(CONFIRMACAO, 7, "pendente_confirmacao", repetida)],
        }

    def test_feliz_declara_abre_a_accao_e_avisa_o_dono(self) -> None:
        cursor = self._com(self._respostas([(COBRANCA, NUMERO, "emitida")]))
        declaracao = pm.declarar(None, TENANT, CLIENTE, "wamid.A", None, AGORA)
        self.assertEqual(declaracao, pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        por_sql = dict(cursor.executados)
        # O contacto e a mensagem do turno, e sem evidencia.
        self.assertEqual(por_sql[pm.SQL_MANUAL_DECLARAR], (COBRANCA, CLIENTE, "wamid.A", None))
        # A accao e do dono, com a `ref` da cobranca e 24 h de validade.
        self.assertEqual(
            por_sql[pm.accoes.SQL_PROPOR],
            (TENANT, DONO, "confirmar_pagamento", COBRANCA, AGORA + datetime.timedelta(hours=24)),
        )
        self.assertEqual(len(self.avisos), 1)
        texto, chave, quando = self.avisos[0]
        self.assertEqual(
            texto, pm.AO_DONO.format(numero_publico=NUMERO) + "\n" + pm.DESAFIO
        )
        self.assertIn(NUMERO, texto)
        self.assertEqual(chave, f"pagamento:{COBRANCA}:{CONFIRMACAO}:aviso_ao_dono")
        self.assertEqual(quando, AGORA)

    def test_em_numerario_o_aviso_nao_fala_do_banco(self) -> None:
        """KAM-401: o dono tem o dinheiro na mao, ou nao tem."""
        self._com(self._respostas([(COBRANCA, NUMERO, "emitida")], metodo="cod"))
        pm.declarar(None, TENANT, CLIENTE, "wamid.A", None, AGORA)
        [(texto, _chave, _quando)] = self.avisos
        self.assertEqual(texto, EM_NUMERARIO.format(numero_publico=NUMERO))
        self.assertNotIn("banco", texto)

    def test_a_mesma_mensagem_outra_vez_nao_avisa_nem_abre_segunda_accao(self) -> None:
        # A base devolve `repetida`, e o `ON CONFLICT` nao devolve linha: a accao
        # e a que ja estava.
        cursor = self._com(self._respostas([(COBRANCA, NUMERO, "emitida")], repetida=True, accao=None))
        declaracao = pm.declarar(None, TENANT, CLIENTE, "wamid.A", None, AGORA)
        self.assertEqual(declaracao, pm.Declaracao(pm.JA_DECLARADO, NUMERO, ACCAO))
        self.assertIn(pm.accoes.SQL_ACCAO_DA_REF, cursor.sqls())
        self.assertEqual(self.avisos, [])

    def test_ja_declarada_nao_volta_a_manual_declarar(self) -> None:
        cursor = self._com(self._respostas([(COBRANCA, NUMERO, "pendente_confirmacao")]))
        declaracao = pm.declarar(None, TENANT, CLIENTE, "wamid.B", None, AGORA)
        self.assertEqual(declaracao.desfecho, pm.JA_DECLARADO)
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())
        self.assertEqual(self.avisos, [])

    def test_sem_cobranca_manual_recusa_e_nada_se_escreve(self) -> None:
        cursor = self._com(self._respostas([]))
        with self.assertRaises(pm.PagamentoManualRecusadoError) as erro:
            pm.declarar(None, TENANT, CLIENTE, "wamid.A", None, AGORA)
        self.assertEqual(erro.exception.codigo, pm.SEM_COBRANCA_MANUAL)
        self.assertEqual(cursor.sqls(), [pm.SQL_COBRANCAS_DO_CONTACTO])
        # So as cobrancas `manual` do proprio contacto.
        self.assertEqual(cursor.executados[0][1], (TENANT, CLIENTE, "manual"))

    def test_duas_cobrancas_sem_pedido_pergunta_qual(self) -> None:
        dois = [(COBRANCA, NUMERO, "emitida"), (OUTRA, OUTRO_NUMERO, "emitida")]
        cursor = self._com(self._respostas(dois))
        self.assertEqual(
            pm.declarar(None, TENANT, CLIENTE, "wamid.A", None, AGORA), pm.Declaracao(pm.QUAL_PEDIDO)
        )
        self.assertEqual(cursor.sqls(), [pm.SQL_COBRANCAS_DO_CONTACTO])

    def test_duas_cobrancas_com_o_pedido_declara_esse(self) -> None:
        dois = [(COBRANCA, NUMERO, "emitida"), (OUTRA, OUTRO_NUMERO, "emitida")]
        cursor = self._com(self._respostas(dois))
        declaracao = pm.declarar(None, TENANT, CLIENTE, "wamid.A", OUTRO_NUMERO.lower(), AGORA)
        self.assertEqual(declaracao.numero_publico, OUTRO_NUMERO)
        self.assertEqual(dict(cursor.executados)[pm.SQL_MANUAL_DECLARAR][0], OUTRA)

    def test_um_pedido_que_nao_casa_nao_escolhe_por_acaso(self) -> None:
        # Com uma so cobranca, uma palavra que pareca um numero nao a esconde.
        self._com(self._respostas([(COBRANCA, NUMERO, "emitida")]))
        self.assertEqual(
            pm.declarar(None, TENANT, CLIENTE, "wamid.A", OUTRO_NUMERO, AGORA).numero_publico, NUMERO
        )

    def test_sem_dono_recusa_e_nao_declara(self) -> None:
        # Achado 7 da revisao adversarial: sem dono, ninguem confirmaria pelo canal.
        cursor = self._com(self._respostas([(COBRANCA, NUMERO, "emitida")], dono=None))
        with self.assertRaises(pm.PagamentoManualRecusadoError) as erro:
            pm.declarar(None, TENANT, CLIENTE, "wamid.A", None, AGORA)
        self.assertEqual(erro.exception.codigo, pm.SEM_DONO)
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())
        self.assertNotIn(pm.accoes.SQL_PROPOR, cursor.sqls())
        self.assertEqual(self.avisos, [])


class TestOQueFechouPorPrazo(_ComCursor):
    """KAM-584: o aviso do prazo de um pedido manda escrever «ja paguei», e declarava-se o outro."""

    A = pm.FechadoPorPrazo(str(uuid.uuid4()), "M9N2B3C4")

    def _declarar(self, cobrancas, expirados, *, fechado=None, com_prazo=True, **extra):
        respostas = TestADeclaracao._respostas(self, cobrancas)  # type: ignore[arg-type]
        respostas[pm.SQL_EXPIRADOS_DO_CONTACTO] = [[(e.order_id, e.numero_publico) for e in expirados]]
        respostas[pm.SQL_FORA_DO_PRAZO] = [fechado]
        cursor = self._com(respostas)
        declaracao = pm.declarar(
            None, TENANT, CLIENTE, "wamid.A", extra.pop("pedido", None), AGORA,
            escolher_por_declarar=True, com_prazo=com_prazo, **extra,
        )
        return declaracao, cursor

    def test_ao_lado_de_um_por_pagar_pergunta_e_nada_se_declara(self) -> None:
        for estado in ("emitida", "pendente_confirmacao"):
            with self.subTest(estado):
                declaracao, cursor = self._declarar([(COBRANCA, NUMERO, estado)], [self.A])
                self.assertEqual(declaracao, pm.Declaracao(pm.QUAL_PEDIDO, fora_do_prazo=(self.A,)))
                self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())
                self.assertEqual(self.avisos, [])
                self.assertEqual(
                    dict(cursor.executados)[pm.SQL_EXPIRADOS_DO_CONTACTO],
                    (TENANT, CLIENTE, "manual", AGORA - pm.DIAS_FORA_DO_PRAZO, [COBRANCA], [COBRANCA]),
                )

    def test_sem_nenhum_fechado_declara_o_unico(self) -> None:
        self.assertEqual(self._declarar([(COBRANCA, NUMERO, "emitida")], [])[0].desfecho, pm.DECLARADO)

    def test_quem_diz_o_numero_nao_e_perguntado(self) -> None:
        declaracao, cursor = self._declarar([(COBRANCA, NUMERO, "emitida")], [self.A], pedido=NUMERO)
        self.assertEqual((declaracao.desfecho, declaracao.numero_publico), (pm.DECLARADO, NUMERO))
        self.assertNotIn(pm.SQL_EXPIRADOS_DO_CONTACTO, cursor.sqls())

    def test_com_a_flag_desligada_nada_muda(self) -> None:
        declaracao, cursor = self._declarar([(COBRANCA, NUMERO, "emitida")], [self.A], com_prazo=False)
        self.assertEqual(declaracao.desfecho, pm.DECLARADO)
        self.assertNotIn(pm.SQL_EXPIRADOS_DO_CONTACTO, cursor.sqls())

    def test_so_com_fechados_um_responde_e_dois_perguntam(self) -> None:
        linha = (self.A.order_id, self.A.numero_publico)
        declaracao, _ = self._declarar([], [self.A], fechado=linha)
        self.assertEqual(
            declaracao, pm.Declaracao(pm.FORA_DO_PRAZO, self.A.numero_publico, order_id=self.A.order_id)
        )
        dois = (self.A, pm.FechadoPorPrazo(str(uuid.uuid4()), OUTRO_NUMERO))
        self.assertEqual(
            self._declarar([], dois, fechado=linha)[0], pm.Declaracao(pm.QUAL_PEDIDO, fora_do_prazo=dois)
        )

    def test_o_executor_leva_os_fechados_e_o_numero_do_declarado(self) -> None:
        executor = pm.executores(lambda: AGORA)["declarar_pagamento"]
        for declaracao, dados in (
            (pm.Declaracao(pm.DECLARADO, NUMERO), {"desfecho": pm.DECLARADO, "numero_publico": NUMERO}),
            (pm.Declaracao(pm.QUAL_PEDIDO, fora_do_prazo=(self.A,)), {
                "desfecho": pm.QUAL_PEDIDO,
                "fora_do_prazo": [{"order_id": self.A.order_id, "numero_publico": "M9N2B3C4"}],
            }),
        ):
            with self.subTest(declaracao.desfecho), mock.patch.object(pm, "declarar", lambda *a, **k: declaracao):
                pedido = mock.Mock(ligacao=object(), args=pm.ArgumentosDeDeclararPagamento(pedido=None))
                self.assertEqual(executor(pedido).data, dados)


class TestAEscolhaDaCobranca(_ComCursor):
    """O «paguei» de 2026-12-16 em `staging` (emenda ao KAM-318).

    O pedido da manha ja estava declarado (`pendente_confirmacao`) e o da tarde
    `emitida`: sem `pedido`, o «paguei» perguntava qual, quando so um esperava a
    declaracao. Com a flag, escolhe a unica `emitida`.
    """

    def _respostas(self, cobrancas):
        return TestADeclaracao._respostas(self, cobrancas)  # type: ignore[arg-type]

    def _declarar(self, cobrancas, pedido=None, escolher=True):
        cursor = self._com(self._respostas(cobrancas))
        declaracao = pm.declarar(
            None, TENANT, CLIENTE, "wamid.A", pedido, AGORA, escolher_por_declarar=escolher
        )
        return declaracao, cursor

    def test_um_declarado_e_um_emitido_declara_o_emitido(self) -> None:
        dois = [(COBRANCA, NUMERO, "pendente_confirmacao"), (OUTRA, OUTRO_NUMERO, "emitida")]
        declaracao, cursor = self._declarar(dois)
        self.assertEqual(declaracao.desfecho, pm.DECLARADO)
        self.assertEqual(declaracao.numero_publico, OUTRO_NUMERO)
        self.assertEqual(dict(cursor.executados)[pm.SQL_MANUAL_DECLARAR][0], OUTRA)

    def test_sem_a_flag_pergunta_qual_como_antes(self) -> None:
        dois = [(COBRANCA, NUMERO, "pendente_confirmacao"), (OUTRA, OUTRO_NUMERO, "emitida")]
        declaracao, cursor = self._declarar(dois, escolher=False)
        self.assertEqual(declaracao, pm.Declaracao(pm.QUAL_PEDIDO))
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())

    def test_duas_emitidas_pergunta_qual(self) -> None:
        tres = [
            (COBRANCA, NUMERO, "emitida"),
            (OUTRA, OUTRO_NUMERO, "emitida"),
            (str(uuid.uuid4()), "M9N2B3C4", "pendente_confirmacao"),
        ]
        declaracao, cursor = self._declarar(tres)
        self.assertEqual(declaracao, pm.Declaracao(pm.QUAL_PEDIDO))
        self.assertEqual(cursor.sqls(), [pm.SQL_COBRANCAS_DO_CONTACTO])

    def test_com_outro_pedido_a_nascer_pergunta_qual(self) -> None:
        """KAM-535: o primeiro a espera ou ja declarado, e o segundo ainda por chegar a `aguarda_pagamento`."""
        nascente = (OUTRA, OUTRO_NUMERO, "emitida", "a nascer")
        for estado in ("emitida", "pendente_confirmacao"):
            for escolher in (True, False):
                for pedido in (None, "M9N2B3C4"):
                    with self.subTest(estado=estado, escolher=escolher, pedido=pedido):
                        declaracao, cursor = self._declarar(
                            [nascente, (COBRANCA, NUMERO, estado)], pedido=pedido, escolher=escolher
                        )
                        self.assertEqual(declaracao, pm.Declaracao(pm.QUAL_PEDIDO, a_nascer=(OUTRO_NUMERO,)))
                        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())
        declaracao, _cursor = self._declarar([nascente, (COBRANCA, NUMERO, "emitida")], pedido=NUMERO)
        self.assertEqual((declaracao.desfecho, declaracao.numero_publico), (pm.DECLARADO, NUMERO))

    def test_so_com_um_pedido_a_nascer_nao_ha_o_que_declarar(self) -> None:
        with self.assertRaises(pm.PagamentoManualRecusadoError) as erro:
            self._declarar([(OUTRA, OUTRO_NUMERO, "emitida", "a nascer")])
        self.assertEqual(erro.exception.codigo, pm.SEM_COBRANCA_MANUAL)

    def test_o_pedido_de_uma_declarada_continua_ja_declarado(self) -> None:
        dois = [(COBRANCA, NUMERO, "pendente_confirmacao"), (OUTRA, OUTRO_NUMERO, "emitida")]
        declaracao, cursor = self._declarar(dois, pedido=NUMERO)
        self.assertEqual(declaracao.desfecho, pm.JA_DECLARADO)
        self.assertEqual(declaracao.numero_publico, NUMERO)
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())

    def test_um_pedido_que_nao_casa_nao_escolhe_a_emitida(self) -> None:
        # Achado 1 da revisao: um numero com engano, ou de outro contacto, nao
        # declara a `emitida` que o cliente nao nomeou.
        dois = [(COBRANCA, NUMERO, "pendente_confirmacao"), (OUTRA, OUTRO_NUMERO, "emitida")]
        declaracao, cursor = self._declarar(dois, pedido="M9N2B3C4")
        self.assertEqual(declaracao, pm.Declaracao(pm.QUAL_PEDIDO))
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())

    def test_todas_declaradas_e_ja_declarado(self) -> None:
        dois = [(COBRANCA, NUMERO, "pendente_confirmacao"), (OUTRA, OUTRO_NUMERO, "pendente_confirmacao")]
        declaracao, cursor = self._declarar(dois)
        self.assertEqual(declaracao.desfecho, pm.JA_DECLARADO)
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())
        self.assertEqual(self.avisos, [])


class TestOPedidoJaPago(_ComCursor):
    """O numero de um pedido ja pago, na resposta ao «qual pedido?» (`staging`, 2026-12-17).

    O cliente deu o numero do pedido que o dono acabara de confirmar: nao e
    candidato, e o «qual pedido?» voltava. Com a flag, o `declarar` ve se o
    numero e de um pedido **do proprio contacto** ja pago.
    """

    def _declarar(self, pago=("paga",), escolher=True, pedido=OUTRO_NUMERO, cobrancas=None):
        respostas = TestADeclaracao._respostas(  # type: ignore[arg-type]
            self,
            cobrancas
            or [(COBRANCA, NUMERO, "emitida"), (str(uuid.uuid4()), "M9N2B3C4", "emitida")],
        )
        respostas[pm.SQL_PEDIDO_DO_CONTACTO] = [pago]
        cursor = self._com(respostas)
        declaracao = pm.declarar(
            None, TENANT, CLIENTE, "wamid.C", pedido, AGORA, escolher_por_declarar=escolher
        )
        return declaracao, cursor

    def test_o_numero_de_um_pedido_pago_do_contacto_e_ja_pago(self) -> None:
        declaracao, cursor = self._declarar(pedido=OUTRO_NUMERO.lower())
        self.assertEqual(declaracao, pm.Declaracao(pm.JA_PAGO, OUTRO_NUMERO))
        # So os pedidos **deste** contacto: o numero de outro cliente nao diz nada.
        self.assertEqual(
            dict(cursor.executados)[pm.SQL_PEDIDO_DO_CONTACTO], (TENANT, CLIENTE, OUTRO_NUMERO)
        )
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())
        self.assertEqual(self.avisos, [])

    def test_um_numero_que_nao_e_pago_continua_qual_pedido(self) -> None:
        declaracao, _cursor = self._declarar(pago=None)
        self.assertEqual(declaracao, pm.Declaracao(pm.QUAL_PEDIDO))

    def test_com_uma_so_candidata_o_numero_pago_nao_a_declara(self) -> None:
        # O limite da emenda de 16-12: com uma so candidata, um numero que nao
        # casa declarava-a. Se o numero e de um pedido pago, nao.
        declaracao, cursor = self._declarar(cobrancas=[(COBRANCA, NUMERO, "emitida")])
        self.assertEqual(declaracao.desfecho, pm.JA_PAGO)
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())

    def test_com_uma_so_candidata_um_pedido_do_contacto_noutro_estado_nao_a_declara(self) -> None:
        # A2 da revisao: um pedido ja entregue tambem foi pago; nao se diz
        # «pago» (a guarda so aceita os estados pagos), mas nao se declara a outra.
        declaracao, cursor = self._declarar(pago=("entregue",), cobrancas=[(COBRANCA, NUMERO, "emitida")])
        self.assertEqual(declaracao, pm.Declaracao(pm.QUAL_PEDIDO))
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())

    def test_com_uma_so_candidata_um_numero_desconhecido_declara_como_antes(self) -> None:
        declaracao, cursor = self._declarar(pago=None, cobrancas=[(COBRANCA, NUMERO, "emitida")])
        self.assertEqual(declaracao.desfecho, pm.DECLARADO)
        self.assertIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())

    def test_sem_a_flag_nao_procura(self) -> None:
        declaracao, cursor = self._declarar(escolher=False)
        self.assertEqual(declaracao, pm.Declaracao(pm.QUAL_PEDIDO))
        self.assertNotIn(pm.SQL_PEDIDO_DO_CONTACTO, cursor.sqls())

    def test_sem_numero_nao_procura(self) -> None:
        _declaracao, cursor = self._declarar(pedido=None)
        self.assertNotIn(pm.SQL_PEDIDO_DO_CONTACTO, cursor.sqls())

    def test_um_numero_que_casa_uma_candidata_nao_procura(self) -> None:
        declaracao, cursor = self._declarar(pedido=NUMERO)
        self.assertEqual(declaracao.desfecho, pm.DECLARADO)
        self.assertNotIn(pm.SQL_PEDIDO_DO_CONTACTO, cursor.sqls())


class TestAGuardaDoJaPago(unittest.TestCase):
    """A frase aprovada so passa a guarda de saida com o estado lido da base.

    A guarda nao muda (§8.4: «pago/confirmado» sem evento e promessa): sem o
    `estado_da_tool`, a mesma frase continua recusada.
    """

    FRASE = "Esse pedido já está pago."

    def test_sem_o_estado_lido_a_guarda_bloqueia(self) -> None:
        self.assertEqual(nos_mod.violacao_de_saida(self.FRASE), "promessa")
        self.assertEqual(nos_mod.violacao_de_saida(self.FRASE, estado_da_tool="emitida"), "promessa")

    def test_com_o_estado_pago_lido_passa(self) -> None:
        self.assertIsNone(nos_mod.violacao_de_saida(self.FRASE, estado_da_tool=pm.ESTADO_PAGO))

    def test_o_executor_devolve_o_estado_so_no_ja_pago(self) -> None:
        executor = pm.executores(lambda: AGORA, escolher_por_declarar=True)["declarar_pagamento"]
        for declaracao, dados in (
            (pm.Declaracao(pm.JA_PAGO, NUMERO), {"desfecho": pm.JA_PAGO, "estado": "paga"}),
            (pm.Declaracao(pm.QUAL_PEDIDO), {"desfecho": pm.QUAL_PEDIDO}),
        ):
            with self.subTest(desfecho=declaracao.desfecho), mock.patch.object(
                pm, "declarar", lambda *a, **k: declaracao
            ):
                pedido = mock.Mock(ligacao=object(), args=pm.ArgumentosDeDeclararPagamento(pedido=None))
                self.assertEqual(executor(pedido).data, dados)


class TestOReavisoAoDono(_ComCursor):
    """O aviso perdido com a janela do dono fechada (`staging`, 2026-12-17).

    A cobranca foi declarada com a janela fechada e o aviso nao nasceu; o
    «paguei» repetido dava `ja_declarado` e nunca o pedia outra vez. Com a flag,
    pede-o com a chave da declaracao (emenda de 17-12 ao KAM-318).
    """

    def _declarar(self, declarada=(CONFIRMACAO,), escolher=True):
        respostas = TestADeclaracao._respostas(  # type: ignore[arg-type]
            self, [(COBRANCA, NUMERO, "pendente_confirmacao")]
        )
        respostas[pm.SQL_DECLARACAO_DA_COBRANCA] = [declarada]
        cursor = self._com(respostas)
        declaracao = pm.declarar(
            None, TENANT, CLIENTE, "wamid.B", None, AGORA, escolher_por_declarar=escolher
        )
        return declaracao, cursor

    def test_o_ja_declarado_pede_o_aviso_com_a_chave_da_declaracao(self) -> None:
        declaracao, cursor = self._declarar()
        self.assertEqual(declaracao, pm.Declaracao(pm.JA_DECLARADO, NUMERO, ACCAO))
        self.assertNotIn(pm.SQL_MANUAL_DECLARAR, cursor.sqls())
        self.assertEqual(dict(cursor.executados)[pm.SQL_DECLARACAO_DA_COBRANCA], (TENANT, COBRANCA))
        self.assertEqual(
            self.avisos,
            [(
                pm.AO_DONO.format(numero_publico=NUMERO) + "\n" + pm.DESAFIO,
                f"pagamento:{COBRANCA}:{CONFIRMACAO}:aviso_ao_dono",
                AGORA,
            )],
        )

    def test_sem_a_flag_nao_pede_o_aviso(self) -> None:
        declaracao, cursor = self._declarar(escolher=False)
        self.assertEqual(declaracao.desfecho, pm.JA_DECLARADO)
        self.assertNotIn(pm.SQL_DECLARACAO_DA_COBRANCA, cursor.sqls())
        self.assertEqual(self.avisos, [])

    def test_sem_declaracao_registada_nao_inventa_chave(self) -> None:
        declaracao, _cursor = self._declarar(declarada=None)
        self.assertEqual(declaracao.desfecho, pm.JA_DECLARADO)
        self.assertEqual(self.avisos, [])


class TestAConfirmacao(_ComCursor):
    """Criterio 4: a `manual_confirmar` decide, e so um `confirma` fecha a accao."""

    PENDENTE = pm.Pendente(ACCAO, COBRANCA, NUMERO)

    def _confirmar(self, decisao: str, motivo: str | None) -> tuple[pm.Confirmacao, _Cursor]:
        cursor = self._com(
            {
                pm.SQL_MANUAL_CONFIRMAR: [(CONFIRMACAO, 9, "paga", decisao, motivo, True, None, False)],
                pm.accoes.SQL_CONFIRMAR: [(ACCAO,)],
            }
        )
        return pm.confirmar(None, TENANT, DONO, self.PENDENTE, "wamid.D", 2_500_000, AGORA), cursor

    def test_confirma_fecha_a_accao(self) -> None:
        confirmacao, cursor = self._confirmar("confirma", None)
        self.assertEqual(confirmacao, pm.Confirmacao("confirma", None, NUMERO, estado="paga"))
        por_sql = dict(cursor.executados)
        self.assertEqual(por_sql[pm.SQL_MANUAL_CONFIRMAR], (COBRANCA, DONO, "wamid.D", 2_500_000))
        self.assertEqual(por_sql[pm.accoes.SQL_CONFIRMAR], (AGORA, TENANT, ACCAO, DONO, AGORA))

    def test_o_valor_que_nao_bate_deixa_a_accao_pendente(self) -> None:
        confirmacao, cursor = self._confirmar("rejeita", "valor_nao_bate")
        self.assertEqual(confirmacao.decisao, "rejeita")
        self.assertNotIn(pm.accoes.SQL_CONFIRMAR, cursor.sqls())

    def test_exige_segunda_e_retem_nao_fecham(self) -> None:
        for decisao, motivo in (("exige_segunda", "dupla_aprovacao"), ("retem", "limite_diario")):
            with self.subTest(decisao=decisao):
                _confirmacao, cursor = self._confirmar(decisao, motivo)
                self.assertNotIn(pm.accoes.SQL_CONFIRMAR, cursor.sqls())


#: O fornecedor, o prazo e o que ja se recebeu: so contam com a flag do KAM-403.
MANUAL = ("manual", AGORA, 0)


class TestONumerario(_ComCursor):
    """KAM-401: a `numerario_receber`, so em numerario e so com a flag."""

    def _confirmar(self, pendente: pm.Pendente, ligado: bool = True, decisao: str = "confirma"):
        resposta = [(CONFIRMACAO, 9, "paga", decisao, None, True, None, False)]
        cursor = self._com(
            {
                pm.SQL_MANUAL_CONFIRMAR: list(resposta),
                pm.SQL_NUMERARIO_RECEBER: list(resposta),
                pm.accoes.SQL_CONFIRMAR: [(ACCAO,)],
            }
        )
        confirmacao = pm.confirmar(
            None, TENANT, DONO, pendente, "wamid.D", 2_500_000, AGORA, numerario_ligado=ligado
        )
        return confirmacao, cursor

    def test_que_funcao_decide(self) -> None:
        for numerario, ligado, esperada in (
            (True, True, pm.SQL_NUMERARIO_RECEBER),
            (True, False, pm.SQL_MANUAL_CONFIRMAR),
            (False, True, pm.SQL_MANUAL_CONFIRMAR),
        ):
            with self.subTest(numerario=numerario, ligado=ligado):
                confirmacao, cursor = self._confirmar(
                    pm.Pendente(ACCAO, COBRANCA, NUMERO, numerario), ligado
                )
                self.assertEqual(
                    cursor.executados[1], (esperada, (COBRANCA, DONO, "wamid.D", 2_500_000))
                )
                self.assertEqual(confirmacao.numerario, numerario and ligado)
                self.assertIn(pm.accoes.SQL_CONFIRMAR, cursor.sqls())

    def test_sem_accao_nao_ha_o_que_fechar(self) -> None:
        _confirmacao, cursor = self._confirmar(pm.Pendente(None, COBRANCA, NUMERO, True))
        self.assertEqual(cursor.sqls(), [pm.dono_novo.SQL_EM_ESPERA, pm.SQL_NUMERARIO_RECEBER])

    def _procurar(self, linha):
        cursor = self._com({pm.SQL_NUMERARIO_DO_PEDIDO: [linha]})
        lido = pm.numerario_do_pedido(None, TENANT, DONO, NUMERO.lower())
        self.assertEqual(
            cursor.executados,
            [(pm.SQL_NUMERARIO_DO_PEDIDO, (pm.TIPO_DA_ACCAO, DONO, TENANT, NUMERO))],
        )
        return lido

    def test_o_pedido_por_receber(self) -> None:
        for cobranca, encomenda, accao in (
            ("emitida", "aguarda_pagamento", None),
            ("pendente_confirmacao", "aguarda_pagamento", ACCAO),
            ("pendente_confirmacao", "pendente_confirmacao", ACCAO),
        ):
            with self.subTest(cobranca=cobranca, encomenda=encomenda):
                self.assertEqual(
                    self._procurar((COBRANCA, NUMERO, "cod", cobranca, encomenda, accao, *MANUAL, accao and OUTRA)),
                    pm.NumerarioDoPedido(NUMERO, pm.Pendente(accao, COBRANCA, NUMERO, True, accao and OUTRA)),
                )

    def test_o_que_ja_nao_se_recebe(self) -> None:
        for cobranca, encomenda, pago, por_outra in (
            ("paga", "paga", True, False),
            ("paga", "reembolsada", True, False),
            ("expirada", "expirada", False, False),
            ("anulada", "cancelada", False, False),
            ("emitida", "cancelada", False, False),
            # KAM-555: pagou a referencia antiga, e esta anulou-se, ou ainda se vai anular.
            ("cancelada", "paga", True, True),
            ("emitida", "paga", True, True),
            ("cancelada", "entregue", True, True),
        ):
            with self.subTest(cobranca=cobranca, encomenda=encomenda):
                self.assertEqual(
                    self._procurar((COBRANCA, NUMERO, "cod", cobranca, encomenda, None, *MANUAL, None)),
                    pm.NumerarioDoPedido(NUMERO, None, pago=pago, por_outra=por_outra),
                )

    def test_o_que_nao_e_numerario_nao_e_daqui(self) -> None:
        self.assertIsNone(self._procurar(None))
        linha = (COBRANCA, NUMERO, "manual", "emitida", "aguarda_pagamento", None, *MANUAL, None)
        self.assertIsNone(self._procurar(linha))

    def test_sem_a_flag_a_porta_nem_le(self) -> None:
        def abrir():
            raise AssertionError("sem a flag nao ha leitura")

        porta = pm.PortaDePagamentoManual(abrir, relogio=lambda: AGORA, aviso=print)
        self.assertIsNone(asyncio.run(porta.numerario(TENANT, DONO, NUMERO)))


# ---------------------------------------------------------------- a tool


class TestATool(unittest.TestCase):
    """A `declarar_pagamento` no catalogo: escrita, ligada, com a dispensa do passo 4."""

    def test_esta_nas_dispensas_e_nao_pede_botao(self) -> None:
        self.assertIn("declarar_pagamento", DISPENSAS_DO_PASSO_4)
        especificacao = catalogo_do_piloto(pm.executores())["declarar_pagamento"]
        self.assertTrue(especificacao.ligada)
        self.assertEqual(especificacao.klass, "write")
        self.assertFalse(especificacao.exige_confirmacao)

    def test_sem_executor_fica_declarada_com_credor(self) -> None:
        self.assertEqual(catalogo_do_piloto()["declarar_pagamento"].credor, "KAM-318")

    def test_o_esquema_nao_leva_o_contacto_nem_a_mensagem(self) -> None:
        self.assertEqual(set(pm.ArgumentosDeDeclararPagamento.model_fields), {"pedido"})

    def test_esta_no_registo_do_vendedor(self) -> None:
        self.assertIn("declarar_pagamento", nos_mod.TOOLS_DO_VENDEDOR)


class _Declaracoes:
    """O `declarar` de ensaio: regista e devolve o que o ensaio pediu, ou levanta."""

    def __init__(self, resposta: Any) -> None:
        self.resposta = resposta
        self.chamadas: list[tuple] = []
        self.opcoes: list[dict] = []

    def __call__(self, _ligacao, tenant, contacto, canal_msg_id, pedido, agora, **opcoes):
        self.chamadas.append((tenant, contacto, canal_msg_id, pedido))
        self.opcoes.append(opcoes)
        resposta = self.resposta.pop(0) if isinstance(self.resposta, list) else self.resposta
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


def _vendedor(declaracoes: _Declaracoes, *, escolhe_o_pedido: bool = False, relogio: Relogio | None = None):
    remendo = mock.patch.object(pm, "declarar", declaracoes)
    backend = BackendDeEnsaio()
    saida = Saida()
    ligacao = _Ligacao(outro=LOJA)
    especificacoes = especificacoes_do_vendedor(backend.executores()) + (
        EspecificacaoDeTool(
            nome="get_store_info",
            klass="read",
            backend="plataforma",
            modelo=get_store_info.ArgumentosDeGetStoreInfo,
            executor=get_store_info.executar,
        ),
        catalogo_do_piloto(
            pm.executores(lambda: AGORA, escolher_por_declarar=escolhe_o_pedido)
        )["declarar_pagamento"],
    )
    camada = ToolLayer(Catalogo(especificacoes), abrir_ligacao=ligacao.nova_vaga)
    deps = nos_mod.Dependencias(
        tools=camada,
        saida=saida,
        persona=PERSONA,
        relogio=relogio or Relogio(),
        paguei_escolhe_o_pedido=escolhe_o_pedido,
    )
    return remendo, grafo_do_vendedor(deps), saida


class TestOPagueiDoCliente(unittest.TestCase):
    """Criterio 3, pelo grafo do Vendedor: o «paguei» vai a tool, sem LLM."""

    def _turno(self, declaracoes: _Declaracoes, texto: str) -> tuple[dict, list[str]]:
        remendo, grafo, saida = _vendedor(declaracoes)
        with remendo:
            final = asyncio.run(grafo.ainvoke(estado_de(texto)))
        return final, saida.textos

    def test_paguei_declara_com_o_contacto_e_a_mensagem_do_turno(self) -> None:
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        final, textos = self._turno(declaracoes, "ja paguei")
        self.assertEqual(
            declaracoes.chamadas,
            [(final["tenant_id"], final["contact_id"], final["turn_id"], None)],
        )
        self.assertEqual(final["avisos"], (tabela.PAGAMENTO_DECLARADO,))
        self.assertEqual(len(textos), 1)
        # KAM-584: de que pedido e, e a seguir a frase do `manual.ts`, sem numero nenhum em prosa.
        self.assertIn(f"Pedido {NUMERO}\n{pm.AO_CLIENTE_SEM_NUMERO}", textos[0])
        self.assertIsNone(re.search(r"\d", textos[0].replace(NUMERO, "")))

    def test_as_outras_formas_de_o_dizer(self) -> None:
        for texto in ("fiz a transferencia", "Já paguei, pode confirmar?", "transferi agora", "ja fiz o pagamento"):
            with self.subTest(texto=texto):
                declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
                final, _textos = self._turno(declaracoes, texto)
                self.assertEqual(len(declaracoes.chamadas), 1)
                self.assertEqual(final["avisos"], (tabela.PAGAMENTO_DECLARADO,))

    def test_o_numero_do_pedido_vai_no_argumento(self) -> None:
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        self._turno(declaracoes, f"paguei o pedido {NUMERO.lower()}")
        self.assertEqual(declaracoes.chamadas[0][3], NUMERO)

    def test_repetida_responde_o_mesmo(self) -> None:
        declaracoes = _Declaracoes(pm.Declaracao(pm.JA_DECLARADO, NUMERO, ACCAO))
        final, _textos = self._turno(declaracoes, "ja paguei")
        self.assertEqual(final["avisos"], (tabela.PAGAMENTO_DECLARADO,))

    def test_dois_pedidos_pergunta_qual(self) -> None:
        final, textos = self._turno(_Declaracoes(pm.Declaracao(pm.QUAL_PEDIDO)), "ja paguei")
        self.assertEqual(final["avisos"], (tabela.PAGAMENTO_QUAL_PEDIDO,))
        self.assertIn(nos_mod.FRASE_DO_AVISO[tabela.PAGAMENTO_QUAL_PEDIDO], textos[0])

    def test_sem_cobranca_manual_segue_a_consulta_de_sempre(self) -> None:
        declaracoes = _Declaracoes(pm.PagamentoManualRecusadoError(pm.SEM_COBRANCA_MANUAL))
        final, _textos = self._turno(declaracoes, "ja paguei")
        self.assertEqual(len(declaracoes.chamadas), 1)
        self.assertEqual(final["avisos"], (tabela.REFERENCIA_EM_FALTA,))

    def test_o_paguei_depois_do_prazo_diz_que_passou_e_oferece_o_colega(self) -> None:
        """KAM-401: «nao tem nenhum pedido» a quem pagou deixava o dinheiro sem rasto."""
        fechado = pm.Declaracao(pm.FORA_DO_PRAZO, NUMERO, order_id=str(uuid.uuid4()))
        final, textos = self._turno(_Declaracoes(fechado), "ja paguei")
        self.assertIn(NUMERO, textos[0])
        self.assertIn(TEXTOS_DA_CONSULTA["prazo_passou"], textos[0])
        self.assertNotIn(tabela.REFERENCIA_EM_FALTA, final.get("avisos") or ())

    def test_nao_e_declaracao(self) -> None:
        for texto in (
            "ainda nao paguei",
            "como faco o pagamento?",
            "nao fiz a transferencia",
            # Achado 4 da revisao adversarial: a pergunta e o que ainda se vai fazer.
            "ja paguei?",
            "quando fiz o pagamento, a loja ve logo",
            "vou dizer-lhe quando transferi",
        ):
            with self.subTest(texto=texto):
                declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
                self._turno(declaracoes, texto)
                self.assertEqual(declaracoes.chamadas, [])


class TestAReferenciaDepoisDoQualPedido(unittest.TestCase):
    """O beco de 2026-12-16 em `staging` (emenda ao KAM-318).

    Depois do «Tem mais de um pedido…», o cliente responde so com a referencia,
    sem «paguei». Sem a flag o turno nao declarava. Com ela, o turno que pediu
    qual guarda `pedido_por_escolher`, e o seguinte declara pelo numero.
    """

    def _turno(self, declaracoes, texto, *, escolhe=True, antes=None, relogio=None):
        remendo, grafo, saida = _vendedor(declaracoes, escolhe_o_pedido=escolhe, relogio=relogio)
        estado = estado_de(texto)
        if antes is not None:
            estado["pedido_por_escolher"] = antes
        with remendo:
            final = asyncio.run(grafo.ainvoke(estado))
        return final, saida.textos

    def test_o_qual_pedido_guarda_a_pergunta(self) -> None:
        relogio = Relogio()
        final, _ = self._turno(_Declaracoes(pm.Declaracao(pm.QUAL_PEDIDO)), "ja paguei", relogio=relogio)
        self.assertEqual(final["avisos"], (tabela.PAGAMENTO_QUAL_PEDIDO,))
        self.assertEqual(final["pedido_por_escolher"], {"em": relogio.agora})

    def test_sem_a_flag_nao_guarda(self) -> None:
        final, _ = self._turno(_Declaracoes(pm.Declaracao(pm.QUAL_PEDIDO)), "ja paguei", escolhe=False)
        self.assertIsNone(final.get("pedido_por_escolher"))

    def test_so_a_referencia_declara_esse_pedido(self) -> None:
        relogio = Relogio()
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        final, textos = self._turno(
            declaracoes, NUMERO.lower(), antes={"em": relogio.agora - 60}, relogio=relogio
        )
        self.assertEqual(declaracoes.chamadas, [(final["tenant_id"], final["contact_id"], final["turn_id"], NUMERO)])
        self.assertEqual(final["avisos"], (tabela.PAGAMENTO_DECLARADO,))
        self.assertIsNone(final["pedido_por_escolher"])
        self.assertIn(pm.AO_CLIENTE_SEM_NUMERO, textos[0])

    def test_a_referencia_numa_frase_tambem(self) -> None:
        relogio = Relogio()
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        final, _ = self._turno(
            declaracoes, f"e o {NUMERO}", antes={"em": relogio.agora}, relogio=relogio
        )
        self.assertEqual(declaracoes.chamadas[0][3], NUMERO)
        self.assertEqual(final["avisos"], (tabela.PAGAMENTO_DECLARADO,))

    def test_uma_referencia_que_nao_casa_segue_o_caminho_de_sempre(self) -> None:
        # A base devolve `qual_pedido` outra vez: a referencia nao e de nenhum
        # pedido do contacto a espera. Nao se declara, e a pergunta larga-se.
        relogio = Relogio()
        declaracoes = _Declaracoes(pm.Declaracao(pm.QUAL_PEDIDO))
        final, _ = self._turno(declaracoes, OUTRO_NUMERO, antes={"em": relogio.agora}, relogio=relogio)
        self.assertEqual(len(declaracoes.chamadas), 1)
        # KAM-426: o numero publico consulta-se, e aqui nao e de pedido nenhum.
        self.assertEqual(final["avisos"], (tabela.PEDIDO_NAO_ENCONTRADO,))
        self.assertIsNone(final["pedido_por_escolher"])

    def test_sem_a_pergunta_a_referencia_nao_declara(self) -> None:
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        self._turno(declaracoes, NUMERO)
        self.assertEqual(declaracoes.chamadas, [])

    def test_a_pergunta_fora_do_prazo_nao_declara(self) -> None:
        relogio = Relogio()
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        prazo = nos_mod.TTL_DO_CARRINHO_S
        self._turno(declaracoes, NUMERO, antes={"em": relogio.agora - prazo - 1}, relogio=relogio)
        self.assertEqual(declaracoes.chamadas, [])

    def test_sem_a_flag_a_referencia_nao_declara(self) -> None:
        relogio = Relogio()
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        self._turno(declaracoes, NUMERO, escolhe=False, antes={"em": relogio.agora}, relogio=relogio)
        self.assertEqual(declaracoes.chamadas, [])

    def test_outro_turno_larga_a_pergunta(self) -> None:
        # Achado 2 da revisao: a pergunta vale um turno, va ele onde for.
        relogio = Relogio()
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        final, _ = self._turno(declaracoes, "tem sapatos?", antes={"em": relogio.agora}, relogio=relogio)
        self.assertIsNone(final["pedido_por_escolher"])
        self.assertEqual(declaracoes.chamadas, [])

    def test_quero_pagar_o_numero_declara(self) -> None:
        # Achado 3 da revisao: as regras dao `produto` a «quero pagar o X».
        relogio = Relogio()
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        final, _ = self._turno(
            declaracoes, f"quero pagar o {NUMERO}", antes={"em": relogio.agora}, relogio=relogio
        )
        self.assertEqual(declaracoes.chamadas[0][3], NUMERO)
        self.assertEqual(final["avisos"], (tabela.PAGAMENTO_DECLARADO,))

    def test_sem_a_flag_o_declarado_nao_escreve_o_campo(self) -> None:
        # Achado 4 da revisao: com a flag desligada, o estado e o de antes.
        final, _ = self._turno(
            _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO)), "ja paguei", escolhe=False
        )
        self.assertNotIn("pedido_por_escolher", final)

    def test_o_numero_de_um_pedido_pago_responde_ja_pago(self) -> None:
        relogio = Relogio()
        declaracoes = _Declaracoes(pm.Declaracao(pm.JA_PAGO, NUMERO))
        final, textos = self._turno(declaracoes, NUMERO, antes={"em": relogio.agora}, relogio=relogio)
        self.assertEqual(final["avisos"], (tabela.PAGAMENTO_JA_PAGO,))
        self.assertIsNone(final["pedido_por_escolher"])
        self.assertIn("Esse pedido já está pago.", textos[0])
        # Uma frase so: a do estado `paga` diria o mesmo outra vez.
        self.assertNotIn(nos_mod.FRASE_DO_ESTADO["paga"], textos[0])
        self.assertIsNone(re.search(r"\d", textos[0]))

    def test_o_paguei_com_o_numero_de_um_pedido_pago_responde_ja_pago(self) -> None:
        final, _ = self._turno(_Declaracoes(pm.Declaracao(pm.JA_PAGO, NUMERO)), f"ja paguei o {NUMERO}")
        self.assertEqual(final["avisos"], (tabela.PAGAMENTO_JA_PAGO,))

    def test_a_flag_chega_ao_declarar(self) -> None:
        declaracoes = _Declaracoes(pm.Declaracao(pm.DECLARADO, NUMERO, ACCAO))
        self._turno(declaracoes, "ja paguei")
        self.assertEqual(declaracoes.opcoes, [{"escolher_por_declarar": True, "com_prazo": False, "incompletos": False, "suprimido": None}])


# ------------------------------------------------------------ o dono confirma


class PortaEmMemoria:
    """A forma da `PortaDePagamentoManual`: os pendentes e a decisao que o ensaio escolhe."""

    def __init__(self, pendentes: list[pm.Pendente], decisao: str = "confirma", motivo: str | None = None) -> None:
        self._pendentes = list(pendentes)
        self.decisao = decisao
        self.motivo = motivo
        self.confirmacoes: list[tuple] = []
        #: KAM-401: o que a loja tem em numerario, por numero. Vazio, a flag esta desligada.
        self.em_numerario: dict[str, pm.NumerarioDoPedido] = {}
        self.em_baixo = False
        #: KAM-525: o pagamento que o dono respondeu no painel.
        self.no_painel: resposta_no_painel.Respondida | None = None

    async def ja_respondida_no_painel(self, _tenant_id: str, _contact_id: str, _charge_id: str | None):
        return self.no_painel

    async def numerario(self, tenant_id: str, contact_id: str, numero: str):
        if self.em_baixo:
            raise RuntimeError("a base nao respondeu")
        return self.em_numerario.get(numero)

    async def pendentes(self, tenant_id: str, contact_id: str) -> list[pm.Pendente]:
        return list(self._pendentes)

    async def confirmar(self, tenant_id, contact_id, pendente, canal_msg_id, valor_minor) -> pm.Confirmacao:
        self.confirmacoes.append((tenant_id, contact_id, pendente, canal_msg_id, valor_minor))
        return pm.Confirmacao(
            self.decisao, self.motivo, pendente.numero_publico, numerario=pendente.numerario
        )


def _pendente(numero: str = NUMERO) -> pm.Pendente:
    return pm.Pendente(str(uuid.uuid4()), str(uuid.uuid4()), numero)


class _OrcamentosPendentes:
    """A porta do orcamento com um pedido a espera do valor do dono."""

    async def pendentes(self, _tenant_id: str, limite: int = 20) -> list[SimpleNamespace]:
        return [SimpleNamespace(referencia="ORC-7K2M9", sku="BOLO-3A", estado="pedido")][:limite]


#: KAM-636: a pergunta mostra a referencia que o dono tem de escrever.
DE_QUE_COM_O_ORCAMENTO = f"{nos_do_dono.MSG_VALOR_DE_QUE}\n{nos_do_dono.MSG_VALOR_DO_ORCAMENTO}\nORC-7K2M9: BOLO-3A"


class TestODonoConfirma(unittest.TestCase):
    """Criterio 4, pelo grafo do dono: so um valor responde a unica pendente, sem LLM."""

    def _turno(
        self, porta: PortaEmMemoria | None, texto: str, orcamentos: object | None = None
    ) -> tuple[dict, str]:
        saida = Saida()

        def classificador(_texto: str) -> str:
            raise AssertionError("a confirmacao do pagamento nao passa pelo modelo")

        deps = nos_mod.Dependencias(
            tools=ToolLayer(Catalogo(()), abrir_ligacao=_Ligacao(outro=LOJA).nova_vaga),
            saida=saida,
            persona=PERSONA,
            pagamentos_manuais=porta,
            orcamentos=orcamentos,
            tools_permitidas=nos_do_dono.TOOLS_DO_DONO,
            classificador=classificador if porta is not None and porta._pendentes else None,
        )
        estado = estado_de(texto, persona="dono")
        # Conversa ja comecada: sem a apresentacao do §8.4 a frente da resposta.
        estado["messages"] = [
            {"role": "assistant", "content": "Bom dia."},
            {"role": "user", "content": texto},
        ]
        final = asyncio.run(grafo_do_dono(deps).ainvoke(estado))
        return final, saida.textos[-1]

    def test_uma_pendente_e_um_valor_confirma(self) -> None:
        pendente = _pendente()
        porta = PortaEmMemoria([pendente])
        final, texto = self._turno(porta, "25 000 Kz")
        self.assertEqual(final["intent"], "confirmar_pagamento")
        self.assertEqual(
            porta.confirmacoes,
            [(final["tenant_id"], final["contact_id"], pendente, final["turn_id"], 2_500_000)],
        )
        self.assertEqual(texto, f"Pagamento do pedido {NUMERO} confirmado.")

    def test_duas_pendentes_pede_o_pedido_e_o_valor(self) -> None:
        porta = PortaEmMemoria([_pendente(), _pendente(OUTRO_NUMERO)])
        _final, texto = self._turno(porta, "25000")
        self.assertEqual(texto, nos_do_dono.MSG_QUAL_PAGAMENTO)
        self.assertIn("<número do pedido> <valor>", texto)
        self.assertEqual(porta.confirmacoes, [])

    def test_depois_do_painel_um_valor_solto_nao_confirma_o_que_sobra(self) -> None:
        """KAM-525. Com o numero do pedido, confirma."""
        porta = PortaEmMemoria([_pendente(OUTRO_NUMERO)])
        porta.no_painel = resposta_no_painel.Respondida(NUMERO, "confirma")
        _final, texto = self._turno(porta, "25000")
        self.assertIn(f"{OUTRO_NUMERO} <valor>", texto)
        self.assertIn(NUMERO, texto)
        self.assertEqual(porta.confirmacoes, [])
        self._turno(porta, f"{OUTRO_NUMERO} 25000")
        self.assertEqual([c[2].numero_publico for c in porta.confirmacoes], [OUTRO_NUMERO])

    def test_depois_do_painel_e_sem_nada_a_espera_o_dono_ouve_que_ja_respondeu(self) -> None:
        porta = PortaEmMemoria([])
        porta.no_painel = resposta_no_painel.Respondida(NUMERO, "confirma")
        esperado = f"{resposta_no_painel.NADA_MUDOU} {resposta_no_painel.DE_QUALQUER_OUTRO}"
        self.assertEqual(self._turno(porta, "25000")[1], esperado.format(respondido=NUMERO))
        porta.no_painel = resposta_no_painel.Respondida(NUMERO, "parcial")
        self.assertIn(f"{NUMERO} <valor>", self._turno(porta, "25000")[1])
        # Um orcamento a espera de um valor fica com ele.
        self.assertEqual(self._turno(porta, "25000", _OrcamentosPendentes())[0]["intent"], "responder_orcamento")

    def test_duas_pendentes_com_o_pedido_confirma_esse(self) -> None:
        outra = _pendente(OUTRO_NUMERO)
        porta = PortaEmMemoria([_pendente(), outra])
        _final, texto = self._turno(porta, f"{OUTRO_NUMERO.lower()} 25.000")
        self.assertEqual([c[2] for c in porta.confirmacoes], [outra])
        self.assertIn(OUTRO_NUMERO, texto)

    def test_um_pedido_que_nao_esta_pendente_nao_confirma_nada(self) -> None:
        porta = PortaEmMemoria([_pendente()])
        _final, texto = self._turno(porta, f"{OUTRO_NUMERO} 25000")
        self.assertEqual(texto, nos_do_dono.MSG_PAGAMENTO_NAO_ENCONTRADO)
        self.assertEqual(porta.confirmacoes, [])

    def test_com_um_orcamento_a_espera_um_valor_solto_pede_de_que_e(self) -> None:
        # Achado 1 da revisao adversarial: o valor do orcamento nao confirma dinheiro.
        porta = PortaEmMemoria([_pendente()])
        _final, texto = self._turno(porta, "25000", orcamentos=_OrcamentosPendentes())
        self.assertEqual(texto, DE_QUE_COM_O_ORCAMENTO)
        self.assertEqual(porta.confirmacoes, [])

    def test_sem_conseguir_ler_os_orcamentos_a_pergunta_continua_a_dizer_como_se_responde(self) -> None:
        class SoAConta(_OrcamentosPendentes):
            async def pendentes(self, tenant_id: str, limite: int = 20):
                if limite > 1:
                    raise RuntimeError("a base nao respondeu")
                return await super().pendentes(tenant_id, limite)

        porta = PortaEmMemoria([_pendente()])
        _final, texto = self._turno(porta, "25000", orcamentos=SoAConta())
        self.assertIn(nos_do_dono.MSG_VALOR_DO_ORCAMENTO_SEM_LISTA, texto)
        self.assertEqual(porta.confirmacoes, [])

    def test_um_dono_que_ainda_espera_ouve_a_hora_e_o_valor_solto_continua_a_perguntar(self) -> None:
        # KAM-497. O valor pode ser do orcamento, que ele ja pode tratar.
        porta = PortaEmMemoria([_pendente()])
        desde = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)

        async def em_espera(*_args):
            return desde

        porta.em_espera = em_espera
        _final, texto = self._turno(porta, "25000")
        self.assertEqual(texto, pm.dono_novo.frase(desde))
        _final, texto = self._turno(porta, "25000", orcamentos=_OrcamentosPendentes())
        self.assertEqual(texto, DE_QUE_COM_O_ORCAMENTO)
        self.assertEqual(porta.confirmacoes, [])

    def test_a_hora_e_a_de_luanda_com_folga_e_um_atraso_nao_promete_um_dia(self) -> None:
        desde = datetime.datetime(2026, 12, 31, 22, 50, tzinfo=datetime.timezone.utc)
        self.assertIn("a partir das 00:05 de 01/01.", pm.dono_novo.frase(desde, desde))
        self.assertEqual(pm.dono_novo.frase(desde, desde + datetime.timedelta(minutes=61)), pm.dono_novo.ATRASADO)

    def test_nenhuma_pendente_segue_o_fluxo_de_sempre(self) -> None:
        for porta in (PortaEmMemoria([]), None):
            with self.subTest(porta=porta):
                final, _texto = self._turno(porta, "120 mil")
                # O valor vai a resposta de um orcamento, como antes do KAM-318.
                self.assertEqual(final["intent"], "responder_orcamento")

    def test_o_valor_que_nao_bate_nao_paga_e_diz_porque(self) -> None:
        porta = PortaEmMemoria([_pendente()], decisao="rejeita", motivo="valor_nao_bate")
        _final, texto = self._turno(porta, "24 000")
        self.assertEqual(len(porta.confirmacoes), 1)
        self.assertEqual(texto, nos_do_dono.MSG_PAGAMENTO_VALOR_NAO_BATE.format(numero_publico=NUMERO))
        self.assertNotEqual(texto, nos_do_dono.MSG_PAGAMENTO_CONFIRMADO.format(numero_publico=NUMERO))
        # A resposta nao repete o valor.
        self.assertNotIn("24", texto)

    def test_as_outras_decisoes_da_base(self) -> None:
        for decisao, motivo, esperado in (
            ("exige_segunda", "dupla_aprovacao", pm.SEGUNDA),
            ("retem", "limite_diario", pm.RETIDO),
            ("rejeita", "sem_confirmador", nos_do_dono.MSG_PAGAMENTO_SEM_CONFIRMADOR),
            ("rejeita", "mesmo_confirmador", nos_do_dono.MSG_PAGAMENTO_OUTRO_CONFIRMADOR),
        ):
            with self.subTest(decisao=decisao, motivo=motivo):
                _final, texto = self._turno(PortaEmMemoria([_pendente()], decisao, motivo), "25000")
                self.assertEqual(texto, esperado.format(numero_publico=NUMERO))

    def test_uma_resposta_sem_valor_pede_o_valor_e_nao_confirma(self) -> None:
        # Da demo de staging: «Sim esta pago» ia ao fora de ambito.
        for frase in ("Sim está pago", "ja paguei, confirmo", "recebi", "ok"):
            with self.subTest(frase=frase):
                porta = PortaEmMemoria([_pendente()])
                final, texto = self._turno(porta, frase)
                self.assertEqual(final["intent"], "confirmar_pagamento")
                self.assertEqual(texto, nos_do_dono.MSG_PAGAMENTO_PEDE_O_VALOR)
                self.assertEqual(porta.confirmacoes, [])

    def test_sem_pendente_as_mesmas_palavras_seguem_o_fluxo_de_sempre(self) -> None:
        for porta in (PortaEmMemoria([]), None):
            with self.subTest(porta=porta):
                final, _texto = self._turno(porta, "Sim está pago")
                self.assertNotEqual(final["intent"], "confirmar_pagamento")

    def test_um_pedido_de_humano_ganha_a_confirmacao_pendente(self) -> None:
        porta = PortaEmMemoria([_pendente()])
        final, _texto = self._turno(porta, "sim, quero falar com uma pessoa")
        self.assertEqual(final["intent"], "humano")
        self.assertEqual(porta.confirmacoes, [])

    # KAM-401: o dinheiro recebido na entrega, com ou sem o «paguei» do cliente.

    def _em_numerario(self, *, pago: bool = False, aberto: bool = True) -> PortaEmMemoria:
        porta = PortaEmMemoria([])
        pendente = pm.Pendente(None, COBRANCA, NUMERO, True) if aberto else None
        porta.em_numerario = {NUMERO: pm.NumerarioDoPedido(NUMERO, pendente, pago=pago)}
        return porta

    def test_o_dono_confirma_o_dinheiro_sem_o_cliente_dizer_nada(self) -> None:
        porta = self._em_numerario()
        final, texto = self._turno(porta, f"{NUMERO} 25 000 Kz")
        self.assertEqual(final["intent"], "confirmar_pagamento")
        self.assertEqual(
            porta.confirmacoes,
            [(
                final["tenant_id"], final["contact_id"], pm.Pendente(None, COBRANCA, NUMERO, True),
                final["turn_id"], 2_500_000,
            )],
        )
        self.assertEqual(texto, f"Pagamento do pedido {NUMERO} confirmado.")

    def test_um_valor_solto_nao_confirma_o_que_ninguem_perguntou(self) -> None:
        porta = self._em_numerario()
        final, _texto = self._turno(porta, "25 000")
        self.assertEqual(final["intent"], "responder_orcamento")
        self.assertEqual(porta.confirmacoes, [])

    def test_um_numero_de_pedido_que_comeca_por_n_nao_se_salta(self) -> None:
        """O «nº» opcional engolia o proprio numero, e a confirmacao nao se percebia (KAM-403)."""
        for texto in (
            "Pedido N7K3M9QX 25 000 Kz", "o pedido n7k3m9qx: 25000", "Pedido nº N7K3M9QX 25000",
            "pedido n N7K3M9QX 25000", "pedido numero N7K3M9QX 25000", "25000 N7K3M9QX",
        ):
            with self.subTest(texto):
                self.assertEqual(pm.ler_recebimento(texto), ("N7K3M9QX", 2_500_000))

    def test_as_formas_naturais_confirmam_e_as_frases_ensinam(self) -> None:
        for texto in (f"{NUMERO}: 25000", f"Pedido {NUMERO} 25 000 Kz", f"25000 {NUMERO}", f"{NUMERO} - 25.000"):
            with self.subTest(texto):
                porta = self._em_numerario()
                self._turno(porta, texto)
                self.assertEqual([c[4] for c in porta.confirmacoes], [2_500_000])
        como = nos_do_dono.MSG_NUMERARIO_COMO_CONFIRMAR.format(numero_publico=NUMERO)
        for texto in (
            f"Recebi 25000 do pedido {NUMERO}", f"não recebi 25000 do pedido {NUMERO}",
            f"{NUMERO} pago", f"não recebi 25000 {NUMERO}", f"o cliente do {NUMERO} já pagou",
        ):
            with self.subTest(texto):
                porta = self._em_numerario()
                final, dito = self._turno(porta, texto)
                self.assertEqual((final["intent"], dito), ("confirmar_pagamento", como))
                self.assertEqual(porta.confirmacoes, [])
        _final, dito = self._turno(self._em_numerario(pago=True, aberto=False), f"{NUMERO} pago")
        self.assertEqual(dito, nos_do_dono.MSG_NUMERARIO_JA_PAGO.format(numero_publico=NUMERO))

    def test_pago_por_outra_cobranca_manda_devolver_o_dinheiro(self) -> None:
        """KAM-555: lia que o prazo passou e que o cliente tinha de fazer outro pedido, com o pedido pago."""
        for texto in (f"{NUMERO} 25000", f"{NUMERO} pago"):
            with self.subTest(texto):
                porta = PortaEmMemoria([])
                porta.em_numerario = {NUMERO: pm.NumerarioDoPedido(NUMERO, None, pago=True, por_outra=True)}
                _final, dito = self._turno(porta, texto)
                self.assertEqual(dito, nos_do_dono.MSG_PAGO_POR_OUTRA.format(numero_publico=NUMERO))
                self.assertEqual(porta.confirmacoes, [])

    def test_o_retido_em_numerario_diz_o_que_fazer(self) -> None:
        porta = self._em_numerario()
        porta.decisao, porta.motivo = "retem", "limite_diario"
        _final, texto = self._turno(porta, f"{NUMERO} 25000")
        self.assertEqual(texto, pm.RETIDO_EM_NUMERARIO.format(numero_publico=NUMERO))

    def test_o_que_ja_nao_se_recebe_diz_se(self) -> None:
        for pago, esperado in (
            (True, nos_do_dono.MSG_NUMERARIO_JA_PAGO), (False, nos_do_dono.MSG_NUMERARIO_FECHADO)
        ):
            with self.subTest(pago=pago):
                porta = self._em_numerario(pago=pago, aberto=False)
                _final, texto = self._turno(porta, f"{NUMERO} 25000")
                self.assertEqual(texto, esperado.format(numero_publico=NUMERO))
                self.assertEqual(porta.confirmacoes, [])

    def test_o_valor_errado_em_numerario_nao_pede_outro_paguei(self) -> None:
        porta = self._em_numerario()
        porta.decisao, porta.motivo = "rejeita", "valor_nao_bate"
        _final, texto = self._turno(porta, f"{NUMERO} 24000")
        self.assertEqual(
            texto, nos_do_dono.MSG_NUMERARIO_VALOR_NAO_BATE.format(numero_publico=NUMERO)
        )
        self.assertNotIn("cliente", texto)

    def test_a_base_em_baixo_diz_se_ao_dono(self) -> None:
        porta = self._em_numerario()
        porta.em_baixo = True
        final, texto = self._turno(porta, f"{NUMERO} 25000")
        self.assertEqual(final["intent"], "confirmar_pagamento")
        self.assertEqual(texto, nos_do_dono.MSG_PAGAMENTO_INDISPONIVEL)

    def test_um_sim_em_numerario_pede_o_valor_recebido(self) -> None:
        so_numerario = pm.Pendente(ACCAO, COBRANCA, NUMERO, True)
        for pendentes, esperado in (
            ([so_numerario], nos_do_dono.MSG_NUMERARIO_PEDE_O_VALOR),
            ([so_numerario, _pendente(OUTRO_NUMERO)], nos_do_dono.MSG_PAGAMENTO_PEDE_O_VALOR),
        ):
            with self.subTest(len(pendentes)):
                porta = PortaEmMemoria(pendentes)
                _final, texto = self._turno(porta, "recebi")
                self.assertEqual(texto, esperado)
                self.assertEqual(porta.confirmacoes, [])

    def test_os_textos_fixos_nao_levam_algarismos(self) -> None:
        for nome in dir(nos_do_dono):
            if nome.startswith(("MSG_PAGAMENTO", "MSG_NUMERARIO")) or nome == "MSG_QUAL_PAGAMENTO":
                with self.subTest(nome=nome):
                    self.assertIsNone(re.search(r"\d", getattr(nos_do_dono, nome)))


# ------------------------------------------------------------------ KAM-368


class TestOsMotivosDaSupressao(unittest.TestCase):
    """Criterio 1 do KAM-368: um aviso ao dono que nao sai deixa o motivo."""

    def _avisar(self, conversa):
        cursor = _Cursor({pm.orcamento.SQL_CONVERSA_DO_DONO: [conversa]})
        motivos: list[str] = []
        gravados: list[str] = []
        with mock.patch.object(
            pm.orcamento, "gravar_resposta", lambda _c, _e, texto, **_k: gravados.append(texto) or "r"
        ):
            reply = pm.orcamento.avisar_o_dono(cursor, TENANT, "aviso", "chave", AGORA, motivos.append)
        return reply, motivos, gravados, cursor

    def test_cada_motivo(self) -> None:
        aberta = AGORA + datetime.timedelta(hours=2)
        fechada = AGORA - datetime.timedelta(hours=1)
        casos = (
            (None, pm.orcamento.AVISO_SEM_CONVERSA),
            (("conv", DONO, aberta, "humano"), pm.orcamento.AVISO_FORA_DO_BOT),
            (("conv", DONO, fechada, "bot"), pm.orcamento.AVISO_JANELA_FECHADA),
            (("conv", DONO, None, "bot"), pm.orcamento.AVISO_JANELA_FECHADA),
        )
        for conversa, motivo in casos:
            with self.subTest(motivo=motivo, conversa=conversa):
                reply, motivos, gravados, _cursor = self._avisar(conversa)
                self.assertIsNone(reply)
                self.assertEqual(motivos, [motivo])
                self.assertEqual(gravados, [])

    def test_com_a_janela_aberta_grava_e_nao_regista(self) -> None:
        reply, motivos, gravados, cursor = self._avisar(
            ("conv", DONO, AGORA + datetime.timedelta(hours=2), "bot")
        )
        self.assertEqual((reply, motivos, gravados), ("r", [], ["aviso"]))
        # O modo ordena a escolha, com o `bot` primeiro (achado 5 do KAM-226).
        self.assertEqual(cursor.executados[0][1], (TENANT, "bot"))

    def test_o_motivo_nao_leva_identificadores(self) -> None:
        for motivo in (
            pm.orcamento.AVISO_SEM_CONVERSA,
            pm.orcamento.AVISO_FORA_DO_BOT,
            pm.orcamento.AVISO_JANELA_FECHADA,
            pm.AVISO_ENTREGUE_QUANDO_VOLTA,
            pm.AVISO_ENTREGA_FALHOU,
        ):
            self.assertRegex(motivo, r"^[a-z_]+$")


class TestOMotivoChegaAoRegisto(_ComCursor):
    """O `declarar` e o `request_quote` passam o registo ao `avisar_o_dono`."""

    def test_o_declarar_passa_o_registo(self) -> None:
        self._com(TestADeclaracao._respostas(self, [(COBRANCA, NUMERO, "emitida")]))  # type: ignore[arg-type]
        chamadas: list[tuple] = []
        registo = lambda _motivo: None  # noqa: E731
        with mock.patch.object(pm.orcamento, "avisar_o_dono", lambda *a: chamadas.append(a) or None):
            pm.declarar(None, TENANT, CLIENTE, "wamid.A", None, AGORA, suprimido=registo)
        self.assertIs(chamadas[0][5], registo)


class TestAEntregaQuandoVolta(_ComCursor):
    """Criterio 2 do KAM-368, via (b): os avisos retidos saem quando o dono escreve."""

    def test_pede_o_aviso_de_cada_cobranca_com_a_chave_de_sempre(self) -> None:
        cursor = self._com(
            {pm.SQL_AVISOS_DO_DONO: [[
                (COBRANCA, CONFIRMACAO, NUMERO, "manual", False), (OUTRA, ACCAO, OUTRO_NUMERO, "cod", True)]]}
        )
        self.assertEqual(pm.entregar_avisos(None, TENANT, DONO, AGORA), 2)
        self.assertEqual(
            dict(cursor.executados)[pm.SQL_AVISOS_DO_DONO], (DONO, TENANT, DONO, pm.TIPO_DA_ACCAO, False, 10)
        )
        self.assertEqual(
            [chave for _texto, chave, _agora in self.avisos],
            [
                f"pagamento:{COBRANCA}:{CONFIRMACAO}:aviso_ao_dono",
                # KAM-497: este ja saiu ao dono anterior, e a chave de sempre estava gasta.
                f"pagamento:{OUTRA}:{ACCAO}:aviso_ao_dono:{DONO}",
            ],
        )
        self.assertEqual(self.avisos[0][0], pm.AO_DONO.format(numero_publico=NUMERO) + "\n" + pm.DESAFIO)
        # KAM-401: em numerario nao se manda o dono a app do banco.
        self.assertEqual(self.avisos[1][0], EM_NUMERARIO.format(numero_publico=OUTRO_NUMERO))

    def test_um_aviso_que_ja_saiu_nao_conta(self) -> None:
        self._com({pm.SQL_AVISOS_DO_DONO: [[(COBRANCA, CONFIRMACAO, NUMERO, "manual", False)]]})
        # O `ON CONFLICT` da `agent_replies` devolve `None` a um aviso ja gravado.
        with mock.patch.object(pm.orcamento, "avisar_o_dono", lambda *a: None):
            self.assertEqual(pm.entregar_avisos(None, TENANT, DONO, AGORA), 0)

    def test_sem_cobrancas_a_espera_nada_se_pede(self) -> None:
        self._com({pm.SQL_AVISOS_DO_DONO: [[]]})
        self.assertEqual(pm.entregar_avisos(None, TENANT, DONO, AGORA), 0)
        self.assertEqual(self.avisos, [])


class TestAPortaQuandoODonoEscreve(unittest.TestCase):
    """O `ao_dono_escrever`: so com a flag, so para o dono."""

    def _porta(self, ligada: bool):
        registos: list[str] = []
        porta = pm.PortaDePagamentoManual(
            lambda: _Ligacao(),
            relogio=lambda: AGORA,
            aviso=mock.Mock(side_effect=AssertionError("o registo da frase nao e o do aviso")),
            entrega_quando_volta=ligada,
            aviso_ao_dono=registos.append,
        )
        return porta, registos

    def _invocacao(self, persona: str):
        return mock.Mock(tenant_id=TENANT, contact_id=DONO, persona=persona)

    def test_com_a_flag_o_dono_recebe_os_retidos(self) -> None:
        porta, registos = self._porta(True)
        chamadas: list[tuple] = []
        with mock.patch.object(pm, "entregar_avisos", lambda *a: chamadas.append(a[1:]) or 1):
            self.assertEqual(asyncio.run(porta.ao_dono_escrever(self._invocacao("dono"))), 1)
        self.assertEqual(chamadas, [(TENANT, DONO, AGORA, 10, registos.append, False)])
        self.assertEqual(registos, [pm.AVISO_ENTREGUE_QUANDO_VOLTA])

    def test_uma_falha_da_entrega_deixa_rasto(self) -> None:
        porta, registos = self._porta(True)
        with mock.patch.object(pm, "entregar_avisos", mock.Mock(side_effect=RuntimeError("base"))):
            self.assertEqual(asyncio.run(porta.ao_dono_escrever(self._invocacao("dono"))), 0)
        self.assertEqual(registos, [pm.AVISO_ENTREGA_FALHOU])

    def test_sem_a_flag_ou_de_um_cliente_nao_vai_a_base(self) -> None:
        for ligada, persona in ((False, "dono"), (True, "cliente")):
            with self.subTest(ligada=ligada, persona=persona):
                porta, registos = self._porta(ligada)
                with mock.patch.object(pm, "entregar_avisos", mock.Mock(side_effect=AssertionError)):
                    self.assertEqual(asyncio.run(porta.ao_dono_escrever(self._invocacao(persona))), 0)
                self.assertEqual(registos, [])

    def test_nada_entregue_nao_regista(self) -> None:
        porta, registos = self._porta(True)
        with mock.patch.object(pm, "entregar_avisos", lambda *a: 0):
            asyncio.run(porta.ao_dono_escrever(self._invocacao("dono")))
        self.assertEqual(registos, [])


class TestAConfirmacaoTardia(_ComCursor):
    """Criterio 3 do KAM-368: a confirmacao depois do prazo vale, e a accao fecha."""

    PENDENTE = pm.Pendente(ACCAO, COBRANCA, NUMERO)

    def _confirmar(self, fechada):
        cursor = self._com(
            {
                pm.SQL_MANUAL_CONFIRMAR: [(CONFIRMACAO, 9, "paga", "confirma", None, True, None, False)],
                pm.accoes.SQL_CONFIRMAR: [fechada],
            }
        )
        return pm.confirmar(None, TENANT, DONO, self.PENDENTE, "wamid.D", 2_500_000, AGORA), cursor

    def test_fora_do_prazo_a_accao_fecha_expirada(self) -> None:
        confirmacao, cursor = self._confirmar(None)
        self.assertEqual(confirmacao.decisao, "confirma")
        self.assertEqual(dict(cursor.executados)[pm.accoes.SQL_EXPIRAR], (TENANT, ACCAO, AGORA))

    def test_no_prazo_nao_expira(self) -> None:
        _confirmacao, cursor = self._confirmar((ACCAO,))
        self.assertNotIn(pm.accoes.SQL_EXPIRAR, cursor.sqls())


class TestOsGanchosEmSequencia(unittest.TestCase):
    """O `ao_cliente_escrever` do arranque: uma falha num gancho nao para o seguinte."""

    def test_o_segundo_corre_depois_de_o_primeiro_falhar(self) -> None:
        from kamba_agr.__main__ import _em_sequencia

        corridos: list[str] = []

        async def falha(_invocacao):
            raise RuntimeError("base em baixo")

        async def segue(invocacao):
            corridos.append(invocacao)

        gancho = _em_sequencia(falha, segue)
        asyncio.run(gancho("x"))
        self.assertEqual(corridos, ["x"])
        self.assertEqual(gancho.ganchos, (falha, segue))


if __name__ == "__main__":
    unittest.main()
