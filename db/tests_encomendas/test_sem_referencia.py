"""A leitura do cancelamento por prazo da encomenda sem cobranca, contra a base (KAM-289, 2A).

O `SQL_ENCOMENDAS_SEM_REFERENCIA` do `services/com/src/orders/consultas.ts` e o que o
*job* `encomendas-sem-referencia` le como `kamba_batch`, e o
`SQL_COBRANCA_DA_ENCOMENDA_EXISTE` e o que a transaccao do cancelamento rele como
`kamba_app`, depois da tranca. O que so aqui se prova:

```text
atravessa tenants      pelo `kamba_batch` ve os dois; pelo `kamba_app` sem contexto, nenhuma
so as criadas sem dono uma a espera do dono e uma ja cancelada nao saem
so as vencidas         o limite e o `criado_at`, e nao o `atualizado_at`
sem cobranca           a releitura como `kamba_app`, no tenant, nao ve cobranca nenhuma
```

O caso **com** cobranca (que nao sai da leitura, e que a releitura ve) e a tranca nas duas
ordens estao no `db/tests_pagamentos/test_servico_pay.py`, que e a suite que tem as
sementes da conta e da cobranca.
"""

from __future__ import annotations

import datetime

import ligacao
from tests_encomendas.base import ComEncomendas
from tests_encomendas.consultas import (
    SQL_COBRANCA_DA_ENCOMENDA_EXISTE,
    SQL_ENCOMENDAS_SEM_REFERENCIA,
)

#: Largo: a base da suite e partilhada pelos ensaios dela.
LOTE = 100_000


def _ha(minutos: int) -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutos)


#: A folga que quem chama subtrai ao instante da leitura.
FOLGA_MIN = 15

#: 24 h 15 min, o prazo da decisao 2A: vale para as encomendas sem prazo proprio.
PRAZO_MIN = 24 * 60 + FOLGA_MIN


class TestSemReferencia(ComEncomendas):
    def setUp(self) -> None:
        super().setUp()
        self.a = self.criar_tenant()
        self.b = self.criar_tenant()
        self.limite = _ha(FOLGA_MIN)

    def criada(self, tenant: str, minutos: int, **campos) -> str:
        return self.criar_encomenda(tenant, criado_at=_ha(minutos), **campos)

    def ler(self, papel: str = "batch", limite: datetime.datetime | None = None) -> set[str]:
        conexao = ligacao.ligar(papel)
        try:
            cursor = conexao.cursor()
            consulta = SQL_ENCOMENDAS_SEM_REFERENCIA
            cursor.execute(consulta.sql, consulta.args((limite or self.limite).isoformat(), LOTE))
            linhas = list(cursor.fetchall())
            conexao.commit()
        finally:
            conexao.close()
        return {str(l[0]) for l in linhas}

    def test_ve_as_vencidas_dos_dois_tenants(self) -> None:
        a = self.criada(self.a, PRAZO_MIN + 5)
        b = self.criada(self.b, PRAZO_MIN + 60)
        self.assertLessEqual({a, b}, self.ler())

    def test_pelo_kamba_app_sem_contexto_nao_ve_nenhuma(self) -> None:
        a = self.criada(self.a, PRAZO_MIN + 5)
        self.assertNotIn(a, self.ler("app"))

    def test_nao_ve_a_que_ainda_esta_no_prazo(self) -> None:
        self.assertNotIn(self.criada(self.a, PRAZO_MIN - 5), self.ler())

    def test_cada_encomenda_tem_o_prazo_que_a_loja_lhe_deu(self) -> None:
        """KAM-398: uma de 30 min sai ao fim de 45, e uma de 72 h nao sai ao fim de 24 h."""
        for prazo in (30, 4320):
            with self.subTest(prazo):
                vencida = self.criada(self.a, prazo + FOLGA_MIN + 5, prazo_reserva_min=prazo)
                no_prazo = self.criada(self.a, prazo + FOLGA_MIN - 5, prazo_reserva_min=prazo)
                vistas = self.ler()
                self.assertIn(vencida, vistas)
                self.assertNotIn(no_prazo, vistas)

    def test_o_prazo_conta_da_criacao_e_nao_da_ultima_escrita(self) -> None:
        """Uma escrita sobre a encomenda nao lhe adia o fim."""
        a = self.criada(self.a, PRAZO_MIN + 5, atualizado_at=_ha(1))
        self.assertIn(a, self.ler())

    def test_a_que_a_loja_aceitou_conta_da_aceitacao(self) -> None:
        """KAM-432: aceite ao fim de horas, o cliente tem o prazo inteiro para pagar."""
        campos = {"confirmacao_dono": "confirmada"}
        agora_mesmo = self.criada(self.a, PRAZO_MIN + 60, confirmacao_dono_at=_ha(5), **campos)
        ha_muito = self.criada(self.a, PRAZO_MIN + 60, confirmacao_dono_at=_ha(PRAZO_MIN + 5), **campos)
        vistas = self.ler()
        self.assertIn(ha_muito, vistas)
        self.assertNotIn(agora_mesmo, vistas)

    def test_so_as_criadas_sem_confirmacao_do_dono(self) -> None:
        do_dono = self.criada(self.a, PRAZO_MIN + 5, confirmacao_dono="pendente")
        cancelada = self.criada(self.a, PRAZO_MIN + 5)
        self.transitar(self.a, cancelada, "criada", "cancelada", 1, "sem_referencia")
        vistas = self.ler()
        for nome, encomenda in (("a espera do dono", do_dono), ("cancelada", cancelada)):
            with self.subTest(nome):
                self.assertNotIn(encomenda, vistas)

    def test_a_releitura_como_app_no_tenant_nao_ve_cobranca(self) -> None:
        a = self.criada(self.a, PRAZO_MIN + 5)
        _, cursor = self.ligar_app(self.a)
        consulta = SQL_COBRANCA_DA_ENCOMENDA_EXISTE
        cursor.execute(consulta.sql, consulta.args(self.a, a))
        self.assertEqual(list(cursor.fetchall()), [])
