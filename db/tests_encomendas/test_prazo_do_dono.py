"""A leitura do varrimento do prazo do dono, contra a base (KAM-280).

O `SQL_PRAZOS_DO_DONO_VENCIDOS` do `services/com/src/orders/consultas.ts` e o
que o *job* `prazo-do-dono` le como `kamba_batch`. O que so aqui se prova:

```text
atravessa tenants      pelo `kamba_batch` ve os dois; pelo `kamba_app` sem contexto, nenhum
so as pendentes        uma `confirmada`, uma `nao_aplicavel` e uma ja cancelada nao saem
so as vencidas         o limite e o `atualizado_at`, e a fronteira e inclusiva
expirada nao volta     depois do CAS do subestado, a segunda volta nao a ve
```

O CAS do subestado que a expiracao usa (`SQL_CONFIRMACAO_DO_DONO`) tem ensaio no
`test_idempotencia.py`; aqui confirma-se que a encomenda que ele fechou sai da
leitura, que e o que torna a segunda volta do *job* um nada. A expiracao inteira
(coluna, transicao para `cancelada` com causa `ttl` e actor `sistema`) mede-se no
ensaio em cluster, `tools/k3s_staging/ensaio_jobs.py` (anexo `docs/evidencia/KAM-280.md`).
"""

from __future__ import annotations

import datetime

import ligacao
from tests_encomendas.base import ComEncomendas
from tests_encomendas.consultas import (
    SQL_CONFIRMACAO_DO_DONO,
    SQL_PRAZOS_DO_DONO_VENCIDOS,
)

LOTE = 100
#: O prazo de sempre (KAM-280), o que vale numa encomenda sem prazo proprio.
PRAZO_MIN = 15


def _ha(minutos: int) -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutos)


class TestPrazoDoDono(ComEncomendas):
    def setUp(self) -> None:
        super().setUp()
        self.a = self.criar_tenant()
        self.b = self.criar_tenant()
        self.limite = _ha(15)

    def pendente(self, tenant: str, minutos: int, **campos) -> str:
        return self.criar_encomenda(
            tenant,
            confirmacao_dono=campos.pop("confirmacao_dono", "pendente"),
            atualizado_at=_ha(minutos),
            **campos,
        )

    def ler(self, papel: str = "batch", limite: datetime.datetime | None = None, lote: int = LOTE) -> set[str]:
        conexao = ligacao.ligar(papel)
        try:
            cursor = conexao.cursor()
            consulta = SQL_PRAZOS_DO_DONO_VENCIDOS
            # A leitura recebe os minutos de sempre e o instante; o `limite` e a diferenca dos dois.
            agora = (limite or self.limite) + datetime.timedelta(minutes=PRAZO_MIN)
            cursor.execute(consulta.sql, consulta.args(PRAZO_MIN, agora.isoformat(), lote))
            linhas = list(cursor.fetchall())
            conexao.commit()
        finally:
            conexao.close()
        return {str(l[0]) for l in linhas}

    def test_ve_as_vencidas_dos_dois_tenants(self) -> None:
        a = self.pendente(self.a, 20)
        b = self.pendente(self.b, 40)
        self.assertLessEqual({a, b}, self.ler())

    def test_pelo_kamba_app_sem_contexto_nao_ve_nenhuma(self) -> None:
        """A razao do papel: sem `BYPASSRLS` a leitura do *job* ficava vazia."""
        a = self.pendente(self.a, 20)
        self.assertNotIn(a, self.ler("app"))

    def test_nao_ve_a_que_ainda_esta_no_prazo(self) -> None:
        recente = self.pendente(self.a, 5)
        self.assertNotIn(recente, self.ler())

    def test_a_fronteira_e_inclusiva(self) -> None:
        """Aos quinze minutos exactos expira, como o `>=` da `decidirPorSilencio`."""
        exacta = self.pendente(self.a, 30)
        self.semente.execute(
            "SELECT atualizado_at FROM platform.orders_mirror WHERE id = %s", (exacta,)
        )
        instante = self.semente.fetchone()[0]
        self.assertIn(exacta, self.ler(limite=instante))

    def test_a_que_traz_o_prazo_da_loja_acaba_nesse_e_nao_nos_quinze_minutos(self) -> None:
        """KAM-432: o prazo gravado na encomenda manda sobre a ultima escrita dela."""
        no_prazo = self.pendente(self.a, 300, confirmacao_dono_ate=_ha(-60))
        vencida = self.pendente(self.a, 1, confirmacao_dono_ate=_ha(20))
        vistas = self.ler()
        self.assertIn(vencida, vistas)
        self.assertNotIn(no_prazo, vistas)

    def test_so_as_pendentes(self) -> None:
        confirmada = self.pendente(self.a, 30, confirmacao_dono="confirmada")
        sem_dono = self.pendente(self.a, 30, confirmacao_dono="nao_aplicavel")
        cancelada = self.pendente(self.a, 30)
        self.transitar(self.a, cancelada, "criada", "cancelada", 1, "dono_recusa")
        # A transicao sobe o `atualizado_at`; recua-se para continuar vencida.
        self.semente.execute(
            "UPDATE platform.orders_mirror SET atualizado_at = %s WHERE id = %s",
            (_ha(30), cancelada),
        )
        vistas = self.ler()
        for nome, encomenda in (("confirmada", confirmada), ("sem dono", sem_dono), ("cancelada", cancelada)):
            with self.subTest(nome):
                self.assertNotIn(encomenda, vistas)

    def test_a_que_o_cas_fechou_nao_volta(self) -> None:
        """A segunda volta do *job*: o `pendente -> expirada` tira-a da leitura."""
        a = self.pendente(self.a, 20)
        self.assertIn(a, self.ler())
        # A ligacao e da base (`ligar`): o `tearDown` fecha-a, e fecha-la aqui dava
        # `connection is closed` no fim do ensaio.
        conexao, cursor = self.ligar_app(self.a)
        consulta = SQL_CONFIRMACAO_DO_DONO
        cursor.execute(consulta.sql, consulta.args(self.a, a, "expirada", "pendente"))
        self.assertEqual(len(list(cursor.fetchall())), 1)
        conexao.commit()
        self.assertNotIn(a, self.ler())

    def test_o_lote_limita_e_vem_a_mais_antiga_primeiro(self) -> None:
        velha = self.pendente(self.a, 100_000)
        self.pendente(self.a, 300)
        self.assertEqual(self.ler(limite=_ha(299), lote=1) & {velha}, {velha})
