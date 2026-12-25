"""A referencia e o aviso de paga ao cliente (KAM-284), contra o PostgreSQL.

Duas coisas, e a segunda e a que o criterio «a referencia que chega e a da
cobranca» pede:

* a revisao de dados sobe, desce e volta a subir com as linhas **exactas** da
  constante `LINHAS`, e o `downgrade` apaga essas e so essas — a forma do
  `test_subscricao_do_dono.py`. Que a constante diz o mesmo que o
  `registry/vendedor.yaml` prova-o o `services/agr/tests/test_subscricoes_0052.py`;
* o SQL do COM (`SQL_REFERENCIA_DA_ENCOMENDA`, lido do proprio ficheiro) corre
  como `kamba_app` e devolve **os numeros da cobranca semeada** — a entidade da
  conta dela, a referencia, o valor e o prazo —, so a cobranca `emitida`, e zero
  linhas com o contexto de outro tenant. Os numeros sao ficticios (999).

O numero e o `down_revision` leem-se do ficheiro, e nao se escrevem aqui: o
`0095` e provisorio.
"""

from __future__ import annotations

import ast
import datetime
import unittest
import uuid

from tests import base, factories
from tests.base import ConsultaDoTypeScript, alembic_ok, exigir_base_descartavel

SUFIXO = "_referencia_e_paga_ao_cliente.py"
REFERENCIA_TS = base.DB.parent / "services" / "com" / "src" / "payments" / "referencia_ao_cliente.ts"


def _revisao() -> tuple[str, str, list[tuple[str, ...]]]:
    [ficheiro] = sorted((base.DB / "migrations" / "versions").glob(f"*{SUFIXO}"))
    valores: dict[str, object] = {}
    for no in ast.parse(ficheiro.read_text(encoding="utf-8")).body:
        if isinstance(no, ast.Assign) and len(no.targets) == 1:
            nome = getattr(no.targets[0], "id", None)
            if nome in ("revision", "down_revision", "LINHAS"):
                valores[nome] = ast.literal_eval(no.value)
    return (
        str(valores["revision"]),
        str(valores["down_revision"]),
        [tuple(linha) for linha in valores["LINHAS"]],  # type: ignore[union-attr]
    )


REVISAO, ANTERIOR, LINHAS = _revisao()


def _consultar(sql: str, parametros: tuple = ()) -> list[tuple]:
    conexao = base.ligacao.ligar("admin")
    try:
        cursor = conexao.cursor()
        cursor.execute(sql, parametros)
        linhas = [tuple(linha) for linha in cursor.fetchall()] if cursor.description else []
        conexao.commit()
        return linhas
    finally:
        conexao.close()


class TestRevisaoDaReferencia(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        base.bootstrap.aplicar()
        alembic_ok("upgrade", "head")

    def tearDown(self) -> None:
        alembic_ok("upgrade", "head")

    def _nossas(self) -> set[tuple]:
        chaves = {(linha[0], linha[1]) for linha in LINHAS}
        return {
            linha
            for linha in _consultar(
                "SELECT consumer, tipo, versao_max::text, finalidade, "
                "       CASE WHEN exige_ordem THEN 'true' ELSE 'false' END, activo "
                "  FROM platform.evt_subscricoes"
            )
            if (linha[0], linha[1]) in chaves
        }

    def test_sobe_desce_e_volta_a_subir_com_as_linhas_exactas(self) -> None:
        esperadas = {(*linha, True) for linha in LINHAS}
        alembic_ok("downgrade", ANTERIOR)
        self.assertEqual(self._nossas(), set(), "o downgrade apaga as linhas da revisao")
        alembic_ok("upgrade", REVISAO)
        self.assertEqual(self._nossas(), esperadas)
        alembic_ok("downgrade", ANTERIOR)
        self.assertEqual(self._nossas(), set())
        alembic_ok("upgrade", REVISAO)
        self.assertEqual(self._nossas(), esperadas)

    def test_o_downgrade_nao_toca_nas_outras_subscricoes_do_vendedor(self) -> None:
        # As da `0052` do mesmo `consumer` (o `payment.confirmed`, que continua a
        # avisar o dono) tem de sobreviver: o filtro e pela chave, nao pelo nome.
        alembic_ok("downgrade", REVISAO)
        nossas = {(linha[0], linha[1]) for linha in LINHAS}
        antes = sorted(
            linha for linha in _consultar("SELECT consumer, tipo FROM platform.evt_subscricoes")
            if linha not in nossas
        )
        self.assertIn(("agr_vendedor", "payment.confirmed"), antes)
        alembic_ok("downgrade", ANTERIOR)
        depois = sorted(_consultar("SELECT consumer, tipo FROM platform.evt_subscricoes"))
        self.assertEqual(depois, antes)


class TestReferenciaDaEncomenda(unittest.TestCase):
    """O SQL do COM devolve os numeros da cobranca, e so os dela."""

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        base.bootstrap.aplicar()
        alembic_ok("upgrade", "head")

    def _semear(
        self, *, entidade: str | None, referencia: str | None, valor: int, instrucoes: str | None = None
    ) -> dict:
        """Um tenant com uma encomenda, uma cobranca `falhada` e uma `emitida`.

        Como administrador: o que se mede e a leitura, e nao quem escreve a
        cobranca (a `append_payment_event` e do KAM-053). As cobrancas nascem
        `iniciada`, que e o que o *trigger* do nascimento exige, e o estado
        muda-se por `UPDATE` do dono. **Nao pela porta**: a porta deixava linhas
        no `payment_events`, que e append-only, e a FK delas prendia a encomenda
        — e uma encomenda que fica recusa o `downgrade` da `0030` dos ensaios de
        descida que correm depois, na mesma base. A limpeza apaga o que semeou.
        """
        admin = base.ligacao.ligar("admin")
        try:
            c = admin.cursor()
            tenant = factories.tenant(c)
            # Sem nivel de confianca, a `payment_charges_dentro_do_tecto` recusa
            # a cobranca da encomenda (KAM-096).
            factories.confianca(c, tenant)
            contacto = factories.contacto(c, tenant)
            conta = str(uuid.uuid4())
            c.execute(
                "INSERT INTO platform.payment_accounts (id, beneficiary_kind, tenant_id, provider, "
                " webhook_token, liquidacao_destino, estado, entidade, manual_instrucoes) VALUES "
                " (%s, 'pme', %s, 'manual', gen_random_uuid()::text, 'conta_pme_fora_plataforma', 'ativo', %s, %s)",
                (conta, tenant, entidade, instrucoes),
            )
            c.execute(
                "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, "
                " lines_snapshot) VALUES (%s, %s, %s, %s, '[]'::jsonb) RETURNING id::text",
                (tenant, contacto, f"intent-{uuid.uuid4().hex[:12]}", valor),
            )
            encomenda = c.fetchone()[0]
            # Um prazo por vir, e nao uma data literal: a cobranca emitida tem de
            # continuar valida no dia em que a suite correr.
            prazo = datetime.datetime.now(datetime.UTC).replace(microsecond=0) + datetime.timedelta(days=1)
            # A primeira tentativa falhou, com outro numero: nao e a que se manda.
            cobrancas = []
            for tentativa, (montante, numero, estado) in enumerate(
                ((valor + 1, "999000777", "falhada"), (valor, referencia, "emitida")), start=1
            ):
                c.execute(
                    "INSERT INTO platform.payment_charges (tenant_id, order_id, account_id, provider, "
                    " metodo, amount_minor, valid_until, referencia, tentativa) "
                    " VALUES (%s, %s, %s, 'manual', 'manual', %s, %s, %s, %s) RETURNING id::text",
                    (tenant, encomenda, conta, montante, prazo, numero, tentativa),
                )
                cobrancas.append(c.fetchone()[0])
                c.execute(
                    "UPDATE platform.payment_charges SET estado = %s WHERE id = %s",
                    (estado, cobrancas[-1]),
                )
            admin.commit()
        finally:
            admin.close()
        self.addCleanup(self._apagar, tenant)
        return {"tenant": tenant, "contacto": contacto, "encomenda": encomenda, "cobranca": cobrancas[-1]}

    @staticmethod
    def _apagar(tenant: str) -> None:
        """As cobrancas e a encomenda do tenant: a `0030` nao desce com encomendas."""
        admin = base.ligacao.ligar("admin")
        try:
            c = admin.cursor()
            c.execute("DELETE FROM platform.payment_charges WHERE tenant_id = %s", (tenant,))
            c.execute("DELETE FROM platform.orders_mirror WHERE tenant_id = %s", (tenant,))
            admin.commit()
        finally:
            admin.close()

    def _ler(self, tenant: str, encomenda: str, contexto: str | None = None) -> list[tuple]:
        """O SQL como `kamba_app`. O `contexto` e o `app.tenant_id` (omissao: o tenant)."""
        app = base.ligacao.ligar("app")
        try:
            c = app.cursor()
            factories.contexto(c, tenant if contexto is None else contexto)
            q = ConsultaDoTypeScript("SQL_REFERENCIA_DA_ENCOMENDA", REFERENCIA_TS)
            c.execute(q.sql, q.args(tenant, encomenda))
            linhas = [tuple(linha) for linha in c.fetchall()]
            app.rollback()
            return linhas
        finally:
            app.close()

    def test_os_numeros_sao_os_da_cobranca_emitida(self) -> None:
        s = self._semear(entidade="09999", referencia="999000123", valor=2_450_000)
        [linha] = self._ler(s["tenant"], s["encomenda"])
        order_id, estado, contact_id, charge_id, referencia, valor, moeda, prazo, entidade, _lido, *_ = linha
        self.assertEqual(
            (str(order_id), estado, str(contact_id), str(charge_id)),
            (s["encomenda"], "criada", s["contacto"], s["cobranca"]),
        )
        # A comparacao do criterio: o que a rota devolve e o que esta na base.
        base_ = _consultar(
            "SELECT c.referencia, c.amount_minor, c.currency, c.valid_until, a.entidade "
            "  FROM platform.payment_charges c JOIN platform.payment_accounts a ON a.id = c.account_id "
            " WHERE c.id = %s",
            (s["cobranca"],),
        )
        self.assertEqual([(referencia, valor, moeda, prazo, entidade)], base_)
        self.assertEqual((referencia, valor, entidade), ("999000123", 2_450_000, "09999"))

    def test_sem_cobranca_emitida_a_linha_sai_com_a_cobranca_a_nulo(self) -> None:
        s = self._semear(entidade="09999", referencia="999000124", valor=1_000)
        _consultar("UPDATE platform.payment_charges SET estado = 'paga' WHERE id = %s", (s["cobranca"],))
        [linha] = self._ler(s["tenant"], s["encomenda"])
        self.assertEqual(linha[18:22], (None, None, None, None), "paga: nada falta (KAM-403)")
        self.assertEqual(str(linha[2]), s["contacto"])
        self.assertEqual(linha[3:9], (None, None, None, None, None, None))
        # KAM-400: o que se recebeu, para o texto da confirmacao.
        self.assertEqual(linha[14:16], (1_000, "AOA"))
        # KAM-407: o metodo da cobranca paga e o total, para o comprovativo.
        self.assertEqual((linha[22], linha[24]), ("manual", 1_000))

    def test_a_cobranca_manual_sai_sem_referencia_com_as_instrucoes_da_conta(self) -> None:
        # KAM-318: a cobranca manual emitida nao tem referencia, e e a mesma que
        # se le, com o `provider`, a `tentativa` (o correlador do evento e
        # `<cobranca>#<tentativa>`) e as `manual_instrucoes` da conta dela.
        s = self._semear(entidade=None, referencia=None, valor=3_000, instrucoes="Transfira para a conta 999.")
        [linha] = self._ler(s["tenant"], s["encomenda"])
        self.assertEqual(str(linha[3]), s["cobranca"])
        self.assertEqual((linha[4], linha[5], linha[8]), (None, 3_000, None))
        provider, tentativa, metodo, meio, pago, moeda, instrucoes, numero_publico = linha[10:18]
        self.assertEqual((provider, tentativa, instrucoes), ("manual", 2, "Transfira para a conta 999."))
        self.assertEqual((metodo, meio, pago, moeda), ("manual", None, None, "AOA"))
        [(esperado,)] = _consultar(
            "SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (s["encomenda"],)
        )
        self.assertEqual(numero_publico, esperado)

    def test_a_emitida_sem_referencia_de_outro_provider_nao_se_le(self) -> None:
        # Sem referencia so a manual se manda: um `express_push` emitido nao e
        # uma referencia nem tem instrucoes.
        s = self._semear(entidade="09999", referencia=None, valor=1_000)
        _consultar("UPDATE platform.payment_charges SET provider = 'proxypay' WHERE id = %s", (s["cobranca"],))
        [linha] = self._ler(s["tenant"], s["encomenda"])
        self.assertIsNone(linha[3])

    def test_o_contexto_de_outro_tenant_ve_zero_linhas(self) -> None:
        a = self._semear(entidade="09999", referencia="999000125", valor=1_000)
        b = self._semear(entidade="09998", referencia="999000125", valor=2_000)
        # O predicado e o tenant de A: zero, mesmo sem RLS.
        self.assertEqual(self._ler(a["tenant"], b["encomenda"]), [])
        # **A RLS**: o predicado e o tenant de B (o da encomenda), e o contexto e
        # o de A. So a politica da zero aqui; sem ela, a linha de B aparecia.
        self.assertEqual(self._ler(b["tenant"], b["encomenda"], contexto=a["tenant"]), [])
        # A mesma referencia em duas contas: cada encomenda le a entidade da sua.
        [linha_b] = self._ler(b["tenant"], b["encomenda"])
        self.assertEqual((linha_b[4], linha_b[5], linha_b[8]), ("999000125", 2_000, "09998"))


if __name__ == "__main__":
    unittest.main()
