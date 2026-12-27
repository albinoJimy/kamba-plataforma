"""As duas tarefas que verificam os pagamentos (KAM-533), corridas pelo comando e pelo ambiente do `CronJob` delas.

O comando e as variaveis lem-se de `infra/k3s/staging/jobs.yaml`, que e de onde sai o manifesto: um ficheiro mudado de
sitio, um argumento a menos ou uma variavel que o processo pede e o `CronJob` nao da falham aqui. Do que se instala so
muda a base.

As cobrancas nascem pela porta do *ledger*, com as contas e as encomendas verdadeiras; o que se estraga, estraga-o o
administrador com os gatilhos parados, que e a ameaca que a cadeia existe para mostrar. Uma cobranca com eventos nunca se
apaga, e por isso cada ensaio olha so para as lojas dele.
"""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

from tests_entrada import node
from tests_pagamentos.test_subscricao_e_billing import ComBilling

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ / "tools") not in sys.path:
    sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import jobs  # noqa: E402

[REGISTO] = [j for j in jobs.ler(RAIZ) if j.nome == "verificacao-dos-pagamentos"]
[ANOMALIAS] = [j for j in jobs.ler(RAIZ) if j.nome == "anomalias-dos-pagamentos"]

GATILHOS = ("payment_events", "payment_charges")


class TestVerificacaoDosPagamentos(ComBilling):
    def setUp(self) -> None:
        super().setUp()
        self.loja, self.vizinha = self.criar_tenant(), self.criar_tenant()
        self.contas = {t: self.criar_conta(t) for t in (self.loja, self.vizinha)}
        self.addCleanup(self._largar)

    def _largar(self) -> None:
        # Antes das cobrancas e das lojas (os `addCleanup` sao LIFO).
        for tabela in ("payment_anomalies", "payment_ledger_proofs", "fraud_signals"):
            self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = ANY(%s::uuid[])", (self._tenants,))

    # ------------------------------------------------------------- a tarefa

    def lancar(self, job: jobs.Job, *extra: str, **ambiente: str) -> node.Processo:
        como, ficheiro, *argumentos = job.comando
        self.assertEqual(como, "node")
        pasta = "services/com"
        literais, do_cofre = jobs.literais_e_segredos(job)
        self.assertEqual(set(do_cofre), {"KAMBA_COM_OPS_DB_URL"}, "um segredo novo tem de se dar aqui, e no cofre")
        return node.lancar(
            pasta, str(Path(ficheiro).relative_to(pasta)),
            {**literais, "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"), **ambiente},
            job.nome, argumentos=(*argumentos, *extra))

    def acabar(self, processo: node.Processo, espera: int = 0) -> str:
        codigo = processo.popen.wait(timeout=90)
        self.assertEqual(codigo, espera, processo.diagnostico())
        return processo.parar()

    def correr(self, job: jobs.Job, *extra: str, espera: int = 0, **ambiente: str) -> str:
        return self.acabar(self.lancar(job, *extra, **ambiente), espera)

    # ------------------------------------------------------------- sementes

    def cobranca(self, loja: str | None = None, estado: str = "emitida") -> str:
        loja = loja or self.loja
        return self.criar_cobranca(loja, self.contas[loja], estado=estado)

    def evento(self, cobranca: str, tipo: str, loja: str | None = None, **campos) -> None:
        loja = loja or self.loja
        cursor = self.cursor_papel("app", loja)
        self.appendar(cursor, cobranca, self.contas[loja], tipo, **campos)
        self.confirmar(cursor, loja)

    def estragar(self, sql: str, *valores: object) -> None:
        """O que so quem tem a base toda consegue: os gatilhos param, e voltam como estavam."""
        self.semente.execute(
            "SELECT c.relname, t.tgname, t.tgenabled::text FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE c.relnamespace = 'platform'::regnamespace AND c.relname = ANY(%s) AND NOT t.tgisinternal", (list(GATILHOS),))
        gatilhos = [tuple(x) for x in self.semente.fetchall()]
        for tabela, nome, _ in gatilhos:
            self.semente.execute(f'ALTER TABLE platform.{tabela} DISABLE TRIGGER "{nome}"')
        try:
            self.semente.execute(sql, valores)
        finally:
            for tabela, nome, estado in gatilhos:
                como = {"A": "ENABLE ALWAYS", "R": "ENABLE REPLICA", "D": "DISABLE"}.get(estado, "ENABLE")
                self.semente.execute(f'ALTER TABLE platform.{tabela} {como} TRIGGER "{nome}"')

    def anomalias(self, loja: str | None = None) -> list[tuple]:
        """`(tipo, gravidade, cobranca, vista?)` de uma loja."""
        self.semente.execute(
            "SELECT tipo, gravidade::int, charge_id::text, vista_at IS NOT NULL FROM platform.payment_anomalies "
            "WHERE tenant_id = %s ORDER BY tipo, detectada_at", (loja or self.loja,))
        return [tuple(x) for x in self.semente.fetchall()]

    def ultima_ok(self, qual: str) -> tuple:
        self.semente.execute(
            "SELECT ultima_at, ultima_ok_at FROM platform.payment_checks WHERE verificacao = %s", (qual,))
        return tuple(self.semente.fetchone())

    def marcar_vista(self, loja: str) -> None:
        cursor = self.cursor_papel("breakglass", loja)
        self.semente.execute(
            "SELECT id::text FROM platform.payment_anomalies WHERE tenant_id = %s AND vista_at IS NULL", (loja,))
        for (anomalia,) in self.semente.fetchall():
            cursor.execute("SELECT platform.anomalia_marcar_vista(%s, 'visto no ensaio', 'ana')", (anomalia,))
            self.assertEqual(cursor.fetchone()[0], "anomalia_vista")
        self.confirmar(cursor, loja)

    # ------------------------------------------------------------- o registo

    def test_um_registo_bom_nao_acende_nada_com_ou_sem_encomenda(self) -> None:
        paga, ciclo = self.cobranca(estado="paga"), self.cobranca_do_ciclo(self.abrir())
        antes = self.ultima_ok("registo")
        self.correr(REGISTO)
        self.assertEqual((self.anomalias(), self.anomalias(self.tenant)), ([], []))
        self.semente.execute(
            "SELECT p.charge_id::text, p.row_hash = (SELECT e.row_hash FROM platform.payment_events e "
            "WHERE e.charge_id = p.charge_id ORDER BY e.id DESC LIMIT 1) FROM platform.payment_ledger_proofs p "
            "WHERE p.charge_id = ANY(%s::uuid[])", ([paga, ciclo],))
        self.assertEqual({tuple(x) for x in self.semente.fetchall()}, {(paga, True), (ciclo, True)})
        depois = self.ultima_ok("registo")
        self.assertGreater(depois[1], antes[1])
        self.assertEqual(depois[0], depois[1])

    def test_cada_estrago_acende_uma_anomalia_da_loja_dele(self) -> None:
        mexida, desviada, cortada = (self.cobranca(estado="paga") for _ in range(3))
        da_vizinha = self.cobranca(self.vizinha, "paga")
        # Uma mensalidade nao tem encomenda, e estraga-se da mesma maneira.
        mensalidade = self.cobranca_do_ciclo(self.abrir())
        self.correr(REGISTO)
        for alvo in (mexida, mensalidade):
            self.estragar(
                "UPDATE platform.payment_events SET valor_minor = valor_minor + 1 "
                "WHERE id = (SELECT min(id) FROM platform.payment_events WHERE charge_id = %s)", alvo)
        self.estragar("UPDATE platform.payment_charges SET estado = 'expirada' WHERE id = %s", desviada)
        # O ultimo elo sai, e o estado com ele: a cadeia que fica e valida, e so a prova da vespera o diz.
        self.estragar(
            "DELETE FROM platform.payment_events WHERE id = (SELECT max(id) FROM platform.payment_events WHERE charge_id = %s)",
            cortada)
        self.estragar("UPDATE platform.payment_charges SET estado = 'emitida' WHERE id = %s", cortada)

        # Contar antes de ligar da o mesmo numero, e nao grava nada.
        antes = self.ultima_ok("registo")
        contado = self.correr(REGISTO, "--contar", KAMBA_VERIFICACAO_DOS_PAGAMENTOS="desligada")
        self.assertEqual((self.anomalias(), self.ultima_ok("registo")), ([], antes))
        dito = self.correr(REGISTO)
        for tipo in ("cadeia_partida", "projeccao_divergente", "elo_desaparecido"):
            n = [x["outcome"].rsplit("_", 1)[1] for x in map(json.loads, contado.splitlines())
                 if str(x.get("outcome")).startswith(f"contadas_{tipo}_")]
            self.assertEqual(len(n), 1, contado)
            self.assertIn(f"vistas_{tipo}_{n[0]}", dito)

        esperadas = [("cadeia_partida", 5, mexida, False), ("elo_desaparecido", 5, cortada, False),
                     ("projeccao_divergente", 5, desviada, False)]
        self.assertEqual(self.anomalias(), esperadas)
        self.assertEqual(self.anomalias(self.tenant), [("cadeia_partida", 5, mensalidade, False)])
        self.assertEqual(self.anomalias(self.vizinha), [], da_vizinha)

        # Outra volta nao repete, e depois de vistas tambem nao voltam: ja se sabe.
        self.correr(REGISTO)
        self.assertEqual(self.anomalias(), esperadas)
        self.marcar_vista(self.loja)
        self.correr(REGISTO)
        self.assertEqual(self.anomalias(), [(*x[:3], True) for x in esperadas])

    def test_um_estado_que_os_eventos_nao_explicam_nao_esconde_os_outros(self) -> None:
        ilegivel, desviada = self.cobranca(estado="paga"), self.cobranca(estado="paga")
        # Um evento que o estado nao aceita: a reconstrucao levanta erro, e nao diz um estado.
        self.estragar(
            "UPDATE platform.payment_events SET tipo_evento = 'reembolso_manual_registado' "
            "WHERE id = (SELECT min(id) FROM platform.payment_events WHERE charge_id = %s)", ilegivel)
        self.estragar("UPDATE platform.payment_charges SET estado = 'expirada' WHERE id = %s", desviada)
        self.correr(REGISTO)
        self.assertEqual({x[2] for x in self.anomalias() if x[0] == "projeccao_divergente"}, {ilegivel, desviada})

    def elos(self, cobranca: str) -> list[int]:
        self.semente.execute("SELECT id FROM platform.payment_events WHERE charge_id = %s ORDER BY id", (cobranca,))
        return [linha[0] for linha in self.semente.fetchall()]

    def por_ver(self) -> list[str]:
        """O que a volta de agora poe a frente de uma pessoa; e a pessoa ve-o."""
        self.correr(REGISTO)
        tipos = [tipo for tipo, _, _, vista in self.anomalias() if not vista]
        self.marcar_vista(self.loja)
        return tipos

    def test_quem_viu_uma_alteracao_nao_viu_a_seguinte(self) -> None:
        mexer = "UPDATE platform.payment_events SET valor_minor = valor_minor + 1 WHERE id = %s"
        primeiro, *_, ultimo = self.elos(self.cobranca(estado="paga"))
        self.assertNotEqual(primeiro, ultimo)
        for elo in (primeiro, ultimo, ultimo):
            self.estragar(mexer, elo)
            self.assertEqual(self.por_ver(), ["cadeia_partida"])
            self.assertEqual(self.por_ver(), [])

    def test_o_fim_do_registo_continua_provado_depois_de_se_ver_um_corte(self) -> None:
        cobranca = self.cobranca(estado="paga")
        for _ in range(2):
            self.evento(cobranca, "pagamento_duplicado", p_decisao="informativo")
        self.assertEqual(self.por_ver(), [])
        for _ in range(2):
            self.estragar("DELETE FROM platform.payment_events WHERE id = %s", self.elos(cobranca)[-1])
            self.assertEqual(self.por_ver(), ["elo_desaparecido"])
            self.evento(cobranca, "pagamento_duplicado", p_decisao="informativo")
            self.assertEqual(self.por_ver(), [])

    def test_uma_divergencia_que_volta_aparece_outra_vez(self) -> None:
        cobranca, por = self.cobranca(estado="paga"), "UPDATE platform.payment_charges SET estado = %s WHERE id = %s"
        for _ in range(2):
            self.estragar(por, "expirada", cobranca)
            self.assertEqual(self.por_ver(), ["projeccao_divergente"])
            self.assertEqual(self.por_ver(), [])
            self.estragar(por, "paga", cobranca)
            self.assertEqual(self.por_ver(), [])

    def test_uma_cobranca_paga_sem_nenhum_evento_aparece(self) -> None:
        cobranca = self.cobranca(estado="iniciada")
        self.assertEqual(self.elos(cobranca), [])
        self.assertEqual(self.por_ver(), [])
        self.estragar("UPDATE platform.payment_charges SET estado = 'paga' WHERE id = %s", cobranca)
        self.assertEqual(self.por_ver(), ["projeccao_divergente"])

    # ------------------------------------------------------------- o motor

    def test_uma_segunda_rajada_aparece_sem_esperar_pela_hora(self) -> None:
        def divergem(quantas: int) -> list[str]:
            for _ in range(quantas):
                self.evento(self.cobranca(), "pagamento_divergente", p_motivo="valor_divergente", p_decisao="rejeitada")
            self.correr(ANOMALIAS)
            return [tipo for tipo, _, _, vista in self.anomalias() if not vista]

        self.assertEqual(divergem(3), ["pagamento_divergente_repetido"])
        self.marcar_vista(self.loja)
        # Duas a mais nao sao outra rajada: a regra conta tres.
        self.assertEqual(divergem(2), [])
        self.assertEqual(divergem(1), ["pagamento_divergente_repetido"])

    def test_o_motor_ve_cada_loja_e_poe_o_que_encontra_a_frente_de_uma_pessoa(self) -> None:
        orfa, dupla = self.cobranca(), self.cobranca(estado="paga")
        self.evento(orfa, "pagamento_orfao", p_decisao="informativo")
        self.evento(dupla, "pagamento_duplicado", p_decisao="informativo")
        self.cobranca(self.vizinha, "paga")
        # A terceira recebe avisos de pagamento forjados.
        forjada = self.criar_tenant()
        conta = self.contas[forjada] = self.criar_conta(forjada)
        self.cobranca(forjada)
        for _ in range(10):
            self.semente.execute(
                "INSERT INTO platform.payment_callbacks_inbox (account_id, body, body_hash, estado, authn_ok, processado_at) "
                "VALUES (%s, %s, sha256(%s), 'hmac_invalido', false, now())", (conta, b"{}", uuid.uuid4().bytes))

        contado = self.correr(ANOMALIAS, "--contar", KAMBA_VERIFICACAO_DOS_PAGAMENTOS="desligada")
        self.assertIn("contadas_hmac_invalido_em_massa_", contado)
        self.assertEqual((self.anomalias(), self.anomalias(forjada)), ([], []))

        # Duas voltas ao mesmo tempo: uma linha de cada.
        duas = [self.lancar(ANOMALIAS) for _ in range(2)]
        for processo in duas:
            self.acabar(processo)
        vistas = [(tipo, cobranca, vista) for tipo, _, cobranca, vista in self.anomalias()]
        self.assertEqual(vistas, [("pagamento_duplicado", dupla, False), ("pagamento_orfao", orfa, False)])
        self.assertEqual([x[0] for x in self.anomalias(forjada)], ["hmac_invalido_em_massa"])
        self.semente.execute("SELECT count(*) FROM platform.fraud_signals WHERE tenant_id = %s", (self.loja,))
        self.assertEqual(self.semente.fetchone()[0], 2, "um sinal de cada, e nao um por volta")
        self.assertEqual(self.anomalias(self.vizinha), [])
        self.semente.execute(
            "SELECT a.tipo, s.regra, s.charge_id::text FROM platform.payment_anomalies a JOIN platform.fraud_signals s "
            "ON s.id = a.signal_id WHERE a.tenant_id = %s ORDER BY 1", (self.loja,))
        self.assertEqual([tuple(x) for x in self.semente.fetchall()],
                         [("pagamento_duplicado",) * 2 + (dupla,), ("pagamento_orfao",) * 2 + (orfa,)])

        # O mesmo evento nao volta depois de visto; um segundo, na mesma cobranca, e outro dinheiro.
        self.marcar_vista(self.loja)
        self.correr(ANOMALIAS)
        self.assertEqual([x[3] for x in self.anomalias()], [True, True])
        self.evento(dupla, "pagamento_duplicado", p_decisao="informativo")
        self.correr(ANOMALIAS)
        self.assertEqual([(x[0], x[3]) for x in self.anomalias()],
                         [("pagamento_duplicado", True), ("pagamento_duplicado", False), ("pagamento_orfao", True)])

    # ------------------------------------------------------------- quando nao corre

    def test_desligada_nao_le_nem_escreve(self) -> None:
        antes = self.ultima_ok("registo"), self.ultima_ok("anomalias")
        for job in (REGISTO, ANOMALIAS):
            dito = self.correr(job, KAMBA_VERIFICACAO_DOS_PAGAMENTOS="desligada", KAMBA_COM_OPS_DB_URL="")
            self.assertIn("verificacao_dos_pagamentos_desligada", dito)
        self.assertEqual((self.ultima_ok("registo"), self.ultima_ok("anomalias")), antes)

    def test_uma_volta_que_falha_diz_que_falhou_e_o_relogio_nao_avanca(self) -> None:
        self.correr(REGISTO, espera=1, KAMBA_COM_OPS_DB_URL="postgresql://ninguem:nada@127.0.0.1:1/nada")
        # Uma leitura que falha a meio: as outras correm, e a volta nao conta.
        mexida = self.cobranca(estado="paga")
        self.estragar(
            "UPDATE platform.payment_events SET valor_minor = valor_minor + 1 "
            "WHERE id = (SELECT min(id) FROM platform.payment_events WHERE charge_id = %s)", mexida)
        self.correr(REGISTO)
        self._largar()
        antes = self.ultima_ok("registo")
        self.semente.execute("REVOKE EXECUTE ON FUNCTION platform.projeccoes_divergentes() FROM kamba_batch")
        try:
            dito = self.correr(REGISTO, espera=1)
        finally:
            self.semente.execute("GRANT EXECUTE ON FUNCTION platform.projeccoes_divergentes() TO kamba_batch")
        self.assertIn("registo_com_falhas", dito)
        self.assertNotIn(self.loja, dito)
        self.assertEqual([x[0] for x in self.anomalias()], ["cadeia_partida"])
        depois = self.ultima_ok("registo")
        self.assertGreater(depois[0], antes[0])
        self.assertEqual(depois[1], antes[1])

    # ------------------------------------------------------------- o que o alerta le

    def test_as_quatro_series_leem_se_na_base(self) -> None:
        cobranca = self.cobranca(estado="paga")
        self.evento(cobranca, "pagamento_duplicado", p_decisao="informativo")
        self.correr(ANOMALIAS)
        self.semente.execute(
            "SELECT count(*) FILTER (WHERE gravidade >= 3)::float8, extract(epoch FROM now() - min(detectada_at))::float8 "
            "FROM platform.payment_anomalies WHERE vista_at IS NULL")
        graves, idade = self.semente.fetchone()
        self.assertGreater(graves, 0)
        ligadas, desligadas = self.series("ligada"), self.series("desligada")
        self.assertEqual(ligadas["pay_anomalias_graves_por_ver"], graves)
        self.assertGreaterEqual(ligadas["pay_anomalias_por_ver_age_seconds"], idade)
        for nome in ("pay_registo_por_verificar_age_seconds", "pay_anomalias_por_procurar_age_seconds"):
            self.assertGreater(ligadas[nome], 0)
            self.assertEqual(desligadas[nome], 0)

    def series(self, flag: str) -> dict[str, float]:
        """O que o `onboarding-lote` expoe, com o papel dele e o codigo dele."""
        guiao = (
            "import pg from 'pg'; const { PAGAMENTOS } = await import(process.cwd() + '/src/lote/pagamentos.ts');"
            "const c = new pg.Client({ connectionString: process.env.BASE }); await c.connect();"
            "for (const m of PAGAMENTOS) await m.ler(c, { error: (e) => console.error(e) });"
            "console.log(PAGAMENTOS.map((m) => m.exposicao()).join('')); await c.end();")
        processo = node.lancar(
            "services/onboarding-web", "--input-type=module",
            {"BASE": node.url_da_base("batch"), "KAMBA_VERIFICACAO_DOS_PAGAMENTOS": flag}, "series", argumentos=("-e", guiao))
        dito = self.acabar(processo)
        return {l.split()[0]: float(l.split()[1]) for l in dito.splitlines() if l.startswith("pay_")}
