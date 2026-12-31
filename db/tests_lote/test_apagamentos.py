"""O pedido de apagamento de um cliente, contra a base (KAM-576): o SQL e a ordem do `lote/apagamentos.ts`.

Corre o TypeScript verdadeiro, com os papeis `kamba_batch`, `kamba_app` e `kamba_identity`. Simulados sao so o armazem de
ficheiros, o Chatwoot e o registo de fora, que escrevem o que lhes mandam. **O que se confere e o catalogo inteiro**:
uma tabela nova com `contact_id` avermelha esta suite ate alguem dizer se sai ou se fica.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from unittest import mock

from tests import factories
from tests.base import BASE_DESCARTAVEL, ComBase
from tests_lote import node

sys.path.insert(0, str(node.RAIZ / "libs/py-core/src"))
from kamba_core.direitos import contrato  # noqa: E402
from kamba_core.retencao import hold  # noqa: E402

APAGAMENTOS_TS = node.RAIZ / "services/onboarding-web/src/lote/apagamentos.ts"
QUEM = {"actor_type": "staff", "actor_id": "ensaio", "motivo_ref": "processo-de-ensaio"}
AGORA = dt.datetime.now(dt.timezone.utc)
DIA = dt.timedelta(days=1)
#: Uma palavra que so o cliente escreveu: depois, nao se le em lado nenhum.
CANARIO = "canario-do-kam-576"

#: O que guarda uma linha do cliente depois do apagamento, e porque.
FICAM = {
    "platform.contacts": "a lapide, sem telefone nem chave",
    "platform.contact_deks": "a data em que a chave foi destruida, sem a chave",
    "platform.dsar_requests": "o proprio pedido",
    "platform.erasure_ledger": "a prova",
    "platform.orders_mirror": "encomendas",
    "platform.manual_confirmations": "pagamentos",
    "platform.media_assets": "so os comprovativos de pagamento",
    "platform.conversations": "so a de um comprovativo, sem datas nem estado",
    "platform.consent_event": "a prova do consentimento e do PARAR",
    "platform.fraud_signals": "sinais, sem texto",
    "platform.price_quotes": "precos dados, sem texto",
    "platform.tool_audit": "sai pela retencao, aos 91 dias",
}
#: Tabelas das pessoas da loja: o dono e quem confirma nao se apagam como clientes.
DA_LOJA = {
    "platform.owner_actions", "platform.owner_phone_changes", "platform.payment_account_changes",
    "platform.payment_confirmation_suspensions", "platform.payment_confirmer_requests", "platform.payment_confirmers",
    "platform.tenants",
}

VOLTAS = """
const o = OPCOES;
const raiz = process.cwd() + '/../..';
const { MetricaDosApagamentos } = await import(raiz + '/services/onboarding-web/src/lote/apagamentos.ts');
const { reporPedidos, repetir } = await import(raiz + '/services/onboarding-web/src/reaplicar_apagamentos.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { Identidade, EnvKeyProvider } = await import(raiz + '/packages/core-ts/dist/identity/index.js');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const url = (papel, senha) => Object.assign(new URL(`postgresql://${o.onde}`), { username: papel, password: process.env[senha] }).href;
const lote = new pg.Pool(opcoesDoConjunto(url('kamba_batch', 'KAMBA_SECRET_DB_BATCH_PASSWORD'), 'lote'));
const app = new pg.Pool(opcoesDoConjunto(url('kamba_app', 'KAMBA_SECRET_DB_APP_PASSWORD'), 'app'));
const identidades = new pg.Pool(opcoesDoConjunto(url('kamba_identity', 'KAMBA_SECRET_DB_IDENTITY_PASSWORD'), 'lote'));
const verdadeira = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente: 'dev', env: o.chaves }), env: o.chaves, soLeEndpoints: true });
const erros = [], ficheiros = [], contactos = [], fora = [];
const falha = (nome) => { if ((o.falham ?? []).includes(nome)) throw new Error(nome); };
const identidade = { eraseContact: async (...a) => { falha('cofre'); return await verdadeira.eraseContact(...a); } };
// Falhar na base e falhar no lote: o SQL do sitio e que levanta, na ligacao verdadeira.
const comFalhas = !(o.falham ?? []).some((f) => ['dat', 'agr', 'idx', 'registo'].includes(f)) ? lote : {
  query: (...a) => lote.query(...a),
  connect: async () => {
    const l = await lote.connect();
    return new Proxy(l, { get: (alvo, nome) => nome === 'query' ? async (sql, valores) => {
      const texto = typeof sql === 'string' ? sql : sql.text;
      if (texto.includes('DELETE FROM platform.saved_carts')) falha('dat');
      if (texto.includes('DELETE FROM platform.agent_messages')) falha('agr');
      if (texto.includes('INSERT INTO platform.erasure_ledger')) { falha('registo'); if (valores[3] === 'idx') falha('idx'); }
      return await alvo.query(sql, valores);
    } : typeof alvo[nome] === 'function' ? alvo[nome].bind(alvo) : alvo[nome] });
  },
};
const metrica = new MetricaDosApagamentos();
const log = { info() {}, warn() {}, error: (c) => erros.push(c) };
const portas = {
  lote: comFalhas, app, identidades, identidade,
  armazenamento: { delete: async (_t, { key }) => {
    falha('sto'); ficheiros.push(key);
    if (o.reter) {
      const l = await app.connect();
      await l.query('BEGIN');
      await l.query("SELECT set_config('app.tenant_id', $1, true)", [o.reter.tenant]);
      await l.query("SELECT platform.audit_append($1::uuid, 'staff', 'ensaio', 'retention.hold_aplicado', 'retention_hold_contact', $2, NULL, sha256('x'))", [o.reter.tenant, o.reter.contacto]);
      await l.query('COMMIT');
      l.release();
    }
  } },
  cofre: { get: async (nome) => { falha('chatwoot'); return nome; } },
  chatwoot: { apagarContacto: async (conta, _token, chave) => { contactos.push([conta, chave]); return !o.chatwootDevagar; } },
  fora: { guardar: async (a) => {
    falha('fora'); fora.push(a);
    // A segunda escrita e a de antes de apagar.
    if (o.fundir && fora.length === 2) {
      const l = await identidades.connect();
      await l.query('BEGIN');
      await l.query("SELECT set_config('app.tenant_id', $1, true)", [o.fundir.tenant]);
      await l.query('UPDATE platform.contacts SET phone_hmac = NULL, hmac_kid = NULL, merged_into = $2, merged_at = now() WHERE contact_id = $1', [o.fundir.de, o.fundir.para]);
      await l.query('COMMIT');
      l.release();
    }
  }, ler: async () => [] },
};
let repostos = null, ficaram = null;
if (o.repor) {
  const datas = (a) => ({ ...a, recebidoEm: new Date(a.recebidoEm), prazoEm: new Date(a.prazoEm), comecouEm: new Date(a.comecouEm) });
  repostos = await reporPedidos(app, o.repor.registados.map(datas), log);
  ficaram = await repetir(portas, log, async () => {});
}
for (const agora of o.voltas ?? []) await metrica.volta(o.desligada ? null : { ...portas, agora: () => new Date(agora) }, lote, log);
await Promise.all([lote.end(), app.end(), identidades.end()]);
process.stdout.write('\\n' + JSON.stringify({ erros, ficheiros, contactos, fora, repostos, ficaram, metrica: metrica.exposicao() }) + '\\n');
"""


def chaves() -> dict[str, str]:
    def chave(kid: str) -> str:
        return f"{kid}:{base64.b64encode(secrets.token_bytes(32)).decode('ascii')}"

    return {"KAMBA_ENV": "dev", "KAMBA_SECRET_KEK_CONTACT_DEK": chave("kek-apagar")}


class TestApagamentos(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin")
        self.admin.autocommit = True
        self.cursor = self.admin.cursor()
        self.fechar_tudo()
        self.conta = 9_576_000
        self.contas: dict[str, int] = {}
        self.addCleanup(mock.patch.stopall)

    def tearDown(self) -> None:
        self.fechar_tudo()
        self.cursor.execute("DELETE FROM platform.handoff_accounts WHERE account_id BETWEEN 9576000 AND 9576999")
        for tenant in self.contas:
            factories.desfazer_fusoes(self.cursor, tenant)
        super().tearDown()

    def fechar_tudo(self) -> None:
        """Um pedido que ficasse aberto era de todas as voltas seguintes."""
        self.cursor.execute(
            "UPDATE platform.dsar_requests SET estado = 'concluido', espera_motivo = NULL, "
            " concluido_at = greatest(now(), recebido_at) WHERE tipo = 'eliminacao' AND estado <> 'concluido'")

    # --- sementes ------------------------------------------------------------------------------------------------

    def inserir(self, tabela: str, **valores) -> str:
        nomes = list(valores)
        self.cursor.execute(
            f"INSERT INTO {tabela} ({', '.join(nomes)}) VALUES ({', '.join(['%s'] * len(nomes))}) RETURNING *",
            tuple(json.dumps(v) if isinstance(v, (list, dict)) else v for v in valores.values()))
        return str(self.cursor.fetchone()[0])

    def loja(self) -> tuple[str, str]:
        tenant = str(factories.tenant(self.cursor))
        self.conta += 1
        self.inserir(
            "platform.handoff_accounts", tenant_id=tenant, provedor="chatwoot", account_id=self.conta, inbox_id=self.conta,
            bot_id=self.conta, provider_user_id=self.conta, token_ref=f"b{self.conta}", user_token_ref=f"u{self.conta}")
        self.contas[tenant] = self.conta
        factories.confianca(self.cursor, tenant)
        return tenant, str(factories.canal(self.cursor, tenant))

    def cliente(self, loja: tuple[str, str], telefone: bytes | None = None, acabada: bool = True) -> dict:
        """Uma pessoa com dados nos seis sitios. Devolve os identificadores."""
        tenant, canal = loja
        ha_dias = AGORA - 3 * DIA
        canario = f"{CANARIO}-{secrets.token_hex(4)}"
        contacto = str(factories.contacto(
            self.cursor, tenant, phone_hmac=telefone or secrets.token_bytes(32),
            hmac_kid=str(factories.versao_de_chave(self.cursor))))
        dek = factories.dek(self.cursor, tenant, contacto)
        factories.endpoint_telefone(self.cursor, tenant, contacto, dek)
        self.inserir("platform.contact_details", tenant_id=tenant, contact_id=contacto, campo="nome", estado="dado",
                     valor_enc=canario.encode(), dek_id=dek)
        zona = self.inserir("platform.delivery_zones", tenant_id=tenant, nome="Zona " + "".join(secrets.choice("abcdefghij") for _ in range(8)), provincia="Luanda",
                            municipio="Belas", preco_minor=1000, actor_type="staff", actor_id="ensaio")
        self.inserir("platform.delivery_addresses", tenant_id=tenant, contact_id=contacto, zona_id=zona,
                     bairro_enc=canario.encode(), dek_id=dek, expira_at=AGORA + DIA)
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at, assistente_escolhido_at) "
            "VALUES (%s, %s, %s, %s, %s, now()) RETURNING id::text", (tenant, contacto, canal, ha_dias, ha_dias + DIA))
        conversa = self.cursor.fetchone()[0]
        dele = {"tenant_id": tenant, "contact_id": contacto}
        nela = {**dele, "conversation_id": conversa}
        self.inserir("platform.agent_messages", **nela, canal="whatsapp", texto=canario)
        self.inserir("platform.agent_replies", **nela, chave=uuid.uuid4().hex, canal="whatsapp", texto=canario, criado_at=ha_dias)
        self.inserir("platform.held_notices", **nela, consumer="ensaio", event_id=str(uuid.uuid4()), destinatario="cliente",
                     tipo="order.paid", motivo="modo_humano")
        self.inserir("platform.handoffs", tenant_id=tenant, conversation_id=conversa, handoff_id=uuid.uuid4().hex,
                     motivo="pediu", mensagem=canario)
        self.inserir("platform.outbound_messages", **nela, channel_id=canal, idempotency_key=uuid.uuid4().hex, kind="service")
        thread = f"{tenant}:{contacto}"
        self.inserir("lg.checkpoints", thread_id=thread, checkpoint_id="1", type="json", checkpoint=canario.encode(),
                     metadata_type="json", metadata=b"{}")
        self.inserir("lg.checkpoint_writes", thread_id=thread, checkpoint_id="1", task_id="t", idx=0, channel="c", type="json",
                     blob=canario.encode())
        self.inserir("platform.draft_decisions", tenant_id=tenant, draft_id=secrets.token_hex(32), thread_id=thread,
                     turn_seq=0, turn_id=uuid.uuid4().hex)
        self.inserir("platform.saved_carts", **dele, draft_id=uuid.uuid4().hex, linhas=[{"nome": canario}], total_minor=1,
                     expira_at=AGORA + DIA)
        for tipo in ("carrinho", "marcacao"):
            self.inserir("platform.reminders", **dele, tipo=tipo, referencia_id=str(uuid.uuid4()), enviar_at=AGORA + DIA,
                         proxima_at=AGORA + DIA, validade_ate=AGORA + 2 * DIA)
        self.inserir("platform.quote_requests", **nela, sku="SKU-1")
        servico = self.inserir("servicos.services", tenant_id=tenant, nome="Corte", duracao_min=30, preco_tipo="fixo", preco_minor=100)
        recurso = self.inserir("servicos.resources", tenant_id=tenant, nome=f"R{secrets.token_hex(3)}")
        self.inserir("servicos.bookings", **dele, service_id=servico, resource_id=recurso, slot_id=uuid.uuid4().hex,
                     inicio_at=ha_dias, fim_at=ha_dias + dt.timedelta(minutes=30), estado="confirmada")
        ficheiros = {}
        for nome, extra in (("imagem", {"retain_until": AGORA + DIA}), ("comprovativo", {"retain_until": AGORA + DIA}),
                            ("catalogo", {}), ("voz", {})):
            chave = f"t/{tenant}/{nome}/{uuid.uuid4()}"
            self.inserir("platform.media_assets", **nela, wamid=f"wamid.{uuid.uuid4().hex}", media_id=uuid.uuid4().hex,
                         classe="media_audio" if nome == "voz" else "media_imagem", estado="armazenado", storage_ref=chave,
                         sha256="0" * 64, size=1, **extra)
            self.cursor.execute("SELECT asset_id::text FROM platform.media_assets WHERE storage_ref = %s", (chave,))
            ficheiros[nome] = (self.cursor.fetchone()[0], chave)
        ordem = self.inserir(
            "platform.orders_mirror", **dele, intent_key=uuid.uuid4().hex, total_minor=100, lines_snapshot=[{"sku": "SKU-1"}])
        if acabada:
            self.acabar(ordem)
        pagamento = self.inserir("platform.payment_accounts", beneficiary_kind="pme", tenant_id=tenant, provider="manual",
                                 webhook_token=uuid.uuid4().hex)
        cobranca = self.inserir(
            "platform.payment_charges", tenant_id=tenant, account_id=pagamento, provider="manual", metodo="manual",
            amount_minor=100, valid_until=AGORA + DIA, order_id=ordem)
        self.inserir("platform.manual_confirmations", tenant_id=tenant, charge_id=cobranca, fase="comprovativo_cliente",
                     actor_contact_id=contacto, canal_msg_id=f"comprovativo:{ficheiros['comprovativo'][0]}",
                     evidencia_ref="nao_prova:imagem")
        return {"tenant": tenant, "contacto": contacto, "conversa": conversa, "ordem": ordem, "cobranca": cobranca,
                "ficheiros": ficheiros, "conta": self.contas[tenant], "canario": canario}

    def acabar(self, ordem: str, em: dt.datetime = AGORA - DIA) -> None:
        self.cursor.execute(
            "WITH e AS (UPDATE platform.orders_mirror SET estado = 'cancelada', version = version + 1 WHERE id = %s "
            "           RETURNING tenant_id, id, version) "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind, actor_id, em) "
            "SELECT tenant_id, id, 'criada', 'cancelada', version, 'ensaio', 'ops', 'ops-1', %s FROM e", (ordem, em))

    def pedir(self, c: dict, ha: dt.timedelta = dt.timedelta(hours=1)) -> str:
        quando = AGORA - ha
        return self.inserir("platform.dsar_requests", tenant_id=c["tenant"], contact_id=c["contacto"], tipo="eliminacao",
                            estado="recebido", papel_kamba="subcontratada", recebido_at=quando, prazo_dias=30,
                            prazo_interno_at=quando + 30 * DIA)

    # --- leituras ------------------------------------------------------------------------------------------------

    def voltas(self, *minutos: int, **opcoes) -> dict:
        com_node = shutil.which("node")
        onde = (os.environ["KAMBA_DB_HOST"], os.environ["KAMBA_DB_PORT"]) if com_node else ("127.0.0.1", "5432")
        o = {"onde": "{}:{}/{}".format(*onde, BASE_DESCARTAVEL), "chaves": chaves(),
             "voltas": [(AGORA + dt.timedelta(minutes=m)).isoformat() for m in minutos], **opcoes}
        with tempfile.TemporaryDirectory() as pasta:
            r = node.correr(["--input-type=module", "-e", VOLTAS.replace("OPCOES", json.dumps(o, default=str))], Path(pasta) / "s")
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def linhas(self, tenant: str, fichas: list[str], conversas: list[str]) -> dict[str, int]:
        """Quantas linhas tem a pessoa em cada tabela **do catalogo**, e nao de uma lista escrita a mao."""
        self.cursor.execute(
            "SELECT c.table_schema || '.' || c.table_name, c.column_name FROM information_schema.columns c "
            "  JOIN information_schema.tables t USING (table_schema, table_name) "
            " WHERE t.table_type = 'BASE TABLE' AND c.table_schema IN ('platform', 'servicos', 'lg', 'dat', 'idx') "
            "   AND c.column_name IN ('contact_id', 'actor_contact_id', 'owner_contact_id', 'conversation_id', 'thread_id')")
        contagem: dict[str, int] = {}
        for tabela, coluna in self.cursor.fetchall():
            quem = conversas if coluna == "conversation_id" else [f"{tenant}:{f}" for f in fichas] if coluna == "thread_id" else fichas
            self.cursor.execute(f"SELECT count(*) FROM {tabela} WHERE {coluna}::text = ANY(%s)", (quem,))
            contagem[tabela] = max(contagem.get(tabela, 0), self.cursor.fetchone()[0])
        return contagem

    def dela(self, c: dict) -> dict[str, int]:
        return {t: n for t, n in self.linhas(c["tenant"], [c["contacto"]], [c["conversa"]]).items() if n}

    def onde_se_le(self, canario: str) -> list[str]:
        """Procura o que o cliente escreveu em todas as tabelas, tambem dentro dos octetos."""
        self.cursor.execute(
            "SELECT table_schema || '.' || table_name FROM information_schema.tables "
            " WHERE table_type = 'BASE TABLE' AND table_schema IN ('platform', 'servicos', 'lg', 'dat', 'idx')")
        achadas = []
        for (tabela,) in self.cursor.fetchall():
            self.cursor.execute(
                f"SELECT count(*) FROM {tabela} l WHERE strpos(l::text, %s) > 0 OR strpos(l::text, %s) > 0",
                (canario, canario.encode().hex()))
            if self.cursor.fetchone()[0]:
                achadas.append(tabela)
        return achadas

    def dinheiro(self, c: dict) -> tuple:
        """As linhas inteiras da encomenda, da cobranca e do comprovativo."""
        self.cursor.execute(
            "SELECT (SELECT to_jsonb(o)::text FROM platform.orders_mirror o WHERE id = %s), "
            "       (SELECT to_jsonb(p)::text FROM platform.payment_charges p WHERE id = %s), "
            "       (SELECT to_jsonb(m)::text FROM platform.manual_confirmations m WHERE charge_id = %s)",
            (c["ordem"], c["cobranca"], c["cobranca"]))
        return tuple(self.cursor.fetchone())

    def pedido(self, dsar: str) -> tuple:
        self.cursor.execute("SELECT estado, espera_motivo FROM platform.dsar_requests WHERE dsar_id = %s", (dsar,))
        return tuple(self.cursor.fetchone())

    def escopos(self, dsar: str) -> set[str]:
        self.cursor.execute("SELECT escopo FROM platform.erasure_ledger WHERE dsar_id = %s", (dsar,))
        return {l[0] for l in self.cursor.fetchall()}

    def anuncios(self, c: dict) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND tipo = 'privacy.erasure_applied'", (c["tenant"],))
        return self.cursor.fetchone()[0]

    def assertApagado(self, c: dict) -> None:
        ficou = self.dela(c)
        self.assertEqual(set(ficou) - set(FICAM), set(), "ficou o que devia sair")
        for tabela in ("platform.orders_mirror", "platform.manual_confirmations"):
            self.assertEqual(ficou.get(tabela), 1, tabela)
        self.cursor.execute(
            "SELECT erased_at IS NOT NULL, phone_hmac FROM platform.contacts WHERE contact_id = %s", (c["contacto"],))
        self.assertEqual(tuple(self.cursor.fetchone()), (True, None))
        self.cursor.execute(
            "SELECT count(*) FROM platform.contact_deks WHERE contact_id = %s AND wrapped_dek IS NOT NULL", (c["contacto"],))
        self.assertEqual(self.cursor.fetchone()[0], 0, "a chave ficou")
        self.cursor.execute("SELECT asset_id::text FROM platform.media_assets WHERE contact_id = %s", (c["contacto"],))
        self.assertEqual({l[0] for l in self.cursor.fetchall()}, {c["ficheiros"][n][0] for n in ("comprovativo", "catalogo")})
        self.cursor.execute(
            "SELECT mode, last_inbound_at, estado_da_venda, assistente_escolhido_at FROM platform.conversations WHERE id = %s", (c["conversa"],))
        self.assertEqual(tuple(self.cursor.fetchone()), ("bot", None, None, None))

    # --- ensaios -------------------------------------------------------------------------------------------------

    def test_apaga_nos_seis_sitios_e_so_dessa_pessoa(self) -> None:
        loja, outra = self.loja(), self.loja()
        telefone = secrets.token_bytes(32)
        c, vizinho, noutra_loja = self.cliente(loja, telefone), self.cliente(loja), self.cliente(outra, telefone)
        antes = (self.dela(vizinho), self.dela(noutra_loja))
        dinheiro = self.dinheiro(c)
        self.assertGreater(len(self.onde_se_le(c["canario"])), 7, "a semente nao semeou")
        self.assertGreater(set(antes[0]) - set(FICAM), {"platform.agent_messages", "lg.checkpoints"}, "a semente nao semeou")
        dsar = self.pedir(c)

        saida = self.voltas(0)
        self.assertEqual(saida["erros"], [])
        self.assertApagado(c)
        self.assertEqual(self.escopos(dsar), set(contrato.ESCOPOS))
        self.assertEqual(self.pedido(dsar), ("em_curso", None), "fecha noutra volta, para apanhar o que vinha a caminho")
        self.assertCountEqual(saida["ficheiros"], [c["ficheiros"][n][1] for n in ("imagem", "voz")])
        self.assertEqual([k[0] for k in saida["contactos"]], [c["conta"]])
        self.assertEqual([(a["dsarId"], a["contactId"]) for a in saida["fora"]], [(dsar, c["contacto"])] * 2, "a chegada e antes de apagar")
        self.assertEqual(saida["fora"][0]["fichas"], [c["contacto"]])
        self.assertNotIn(CANARIO, json.dumps(saida["fora"]))

        # O que ficou a caminho e chegou depois sai na volta que fecha.
        self.inserir("platform.agent_messages", tenant_id=c["tenant"], contact_id=c["contacto"], conversation_id=c["conversa"],
                     canal="whatsapp", texto=CANARIO)
        saida = self.voltas(5, 11, 16)
        self.assertEqual((saida["erros"], saida["fora"]), ([], []))
        self.assertApagado(c)
        self.assertEqual(self.pedido(dsar), ("concluido", None))
        self.assertEqual(self.anuncios(c), len(contrato.ESCOPOS), "um anuncio por sitio, e so um")
        self.assertEqual((self.dela(vizinho), self.dela(noutra_loja)), antes)
        self.assertEqual(self.onde_se_le(c["canario"]), [])
        self.assertGreater(len(self.onde_se_le(vizinho["canario"])), 7)
        self.assertEqual(self.dinheiro(c), dinheiro, "encomendas e pagamentos nao se tocam")
        self.assertIn('apagamento_pedidos_por_fechar{motivo="falha"} 0\n', saida["metrica"])
        self.assertIn("apagamento_ligado 1\n", saida["metrica"])

    def test_todas_as_tabelas_com_o_cliente_estao_classificadas(self) -> None:
        """Uma tabela nova com `contact_id` diz se sai ou se fica, ou esta suite nao passa."""
        texto = APAGAMENTOS_TS.read_text(encoding="utf-8")
        saem = set(re.findall(r"DELETE FROM ((?:platform|lg|servicos)\.\w+)", texto)) | {
            "platform.contact_details", "platform.contact_endpoints",
            "platform.contact_xtenant_pseudonym", "platform.delivery_addresses"}
        todas = set(self.linhas(str(uuid.uuid4()), [], []))
        self.assertEqual(todas - saem - set(FICAM) - DA_LOJA, set())

    def test_o_indice_so_tem_o_catalogo(self) -> None:
        """O sitio `idx` nao apaga nada, porque nao ha nada de um cliente nele. Se houver, isto avermelha."""
        self.cursor.execute(
            "SELECT table_schema || '.' || table_name || '.' || column_name FROM information_schema.columns "
            " WHERE table_schema = 'idx' AND column_name ~ 'contact|conversa|thread|phone|telefone|wamid|cliente'")
        self.assertEqual(self.cursor.fetchall(), ())

    def test_os_numeros_sao_os_do_contrato(self) -> None:
        texto = APAGAMENTOS_TS.read_text(encoding="utf-8")
        self.assertIn(f"DIAS_DO_ALERTA = {contrato.ALERTA_AOS_DIAS};", texto)
        lista = re.search(r"export const ESCOPOS = \[(.*?)\]", texto)[1]
        self.assertEqual(tuple(re.findall(r'"(\w+)"', lista)), tuple(contrato.ESCOPOS))

    def test_as_fichas_juntas_saem_todas(self) -> None:
        loja = self.loja()
        antiga, viva = self.cliente(loja), self.cliente(loja)
        factories.fundir_contacto(self.cursor, loja[0], antiga["contacto"], viva["contacto"])
        dsar = self.pedir(antiga)
        saida = self.voltas(0, 11)
        self.assertEqual(saida["erros"], [])
        self.assertEqual(self.pedido(dsar), ("concluido", None))
        self.assertApagado(viva)
        # Os endpoints da lapide passam para a viva numa fusao a serio; aqui interessa o resto.
        do_cofre = {"platform.contact_deks", "platform.contact_details", "platform.contact_endpoints", "platform.delivery_addresses"}
        self.assertEqual(set(self.dela(antiga)) - set(FICAM) - do_cofre, set())
        self.assertEqual(len(saida["contactos"]) % 2, 0, "o contacto do Chatwoot de cada ficha")

    def test_a_retencao_legal_ganha_e_o_pedido_nao_se_perde(self) -> None:
        loja, loja_retida = self.loja(), self.loja()
        antiga, viva, da_retida = self.cliente(loja), self.cliente(loja), self.cliente(loja_retida)
        factories.fundir_contacto(self.cursor, loja[0], antiga["contacto"], viva["contacto"])
        # O hold esta na ficha antiga, e o pedido na que ficou.
        hold.aplicar(self.cursor, tenant_id=loja[0], contact_id=antiga["contacto"], **QUEM)
        hold.aplicar(self.cursor, tenant_id=loja_retida[0], contact_id=None, **QUEM)
        antes = (self.dela(viva), self.dela(da_retida))
        a, b = self.pedir(viva), self.pedir(da_retida)
        saida = self.voltas(0, 11, 60 * 24 * 40)
        self.assertEqual((saida["ficheiros"], saida["contactos"]), ([], []))
        # Escreve-se fora a chegada: perder o servidor antes de se apagar perdia o pedido, e ninguem sabia dele.
        self.assertEqual(sorted(f["dsarId"] for f in saida["fora"]), sorted([a, b]))
        self.assertEqual((self.pedido(a), self.pedido(b)), (("recebido", "retencao_legal"),) * 2)
        for c, era in zip((viva, da_retida), antes):
            self.assertEqual({t: n for t, n in self.dela(c).items() if t != "platform.dsar_requests"}, era)
        self.assertIn('apagamento_pedidos_por_fechar{motivo="retencao_legal"} 2\n', saida["metrica"])
        self.assertIn("apagamento_pedidos_atrasados 2\n", saida["metrica"])
        hold.levantar(self.cursor, tenant_id=loja[0], contact_id=antiga["contacto"], **QUEM)
        self.voltas(0, 11)
        self.assertEqual((self.pedido(a), self.pedido(b)), (("concluido", None), ("recebido", "retencao_legal")))
        self.assertApagado(viva)

    def test_uma_retencao_posta_a_meio_para_ali(self) -> None:
        c = self.cliente(self.loja())
        dsar = self.pedir(c)
        self.voltas(0, reter={"tenant": c["tenant"], "contacto": c["contacto"]})
        self.assertEqual(self.pedido(dsar), ("em_curso", "retencao_legal"))
        self.assertEqual(self.escopos(dsar), {"cofre", "dat", "sto"})
        self.assertIn("platform.agent_messages", self.dela(c))

    def test_a_encomenda_por_acabar_segura_o_contacto_e_so_ele(self) -> None:
        c = self.cliente(self.loja(), acabada=False)
        dsar = self.pedir(c)
        self.assertEqual(self.voltas(0, 11)["erros"], [])
        self.assertEqual(self.pedido(dsar), ("em_curso", "encomenda_por_acabar"))
        self.assertEqual(self.escopos(dsar), {"sto", "idx", "chatwoot"}, "o dat e o agr ainda tem o que e da encomenda")
        ficou = self.dela(c)
        for tabela in ("contact_endpoints", "contact_details", "delivery_addresses", "contact_deks", "conversations"):
            self.assertIn(f"platform.{tabela}", ficou)
        for tabela in ("platform.agent_messages", "platform.agent_replies", "lg.checkpoints", "platform.saved_carts"):
            self.assertNotIn(tabela, ficou)
        # O que se fala depois sobre a encomenda fica ate ela acabar.
        self.inserir("platform.agent_messages", tenant_id=c["tenant"], contact_id=c["contacto"], conversation_id=c["conversa"],
                     canal="whatsapp", texto=CANARIO)
        self.voltas(20)
        self.assertIn("platform.agent_messages", self.dela(c))
        self.acabar(c["ordem"], AGORA + dt.timedelta(minutes=25))
        self.voltas(30)
        self.assertEqual(self.pedido(dsar), ("em_curso", "encomenda_por_acabar"), "o aviso de que acabou ainda vai a caminho")
        self.voltas(36, 47)
        self.assertEqual(self.pedido(dsar), ("concluido", None))
        self.assertApagado(c)

    def test_a_encomenda_segura_o_contacto_ate_25_dias(self) -> None:
        c = self.cliente(self.loja(), acabada=False)
        dsar = self.pedir(c, ha=25 * DIA - dt.timedelta(minutes=5))
        self.voltas(0)
        self.assertEqual(self.pedido(dsar), ("em_curso", "encomenda_por_acabar"))
        self.voltas(6, 17)
        self.assertEqual(self.pedido(dsar), ("concluido", None))
        self.assertApagado(c)

    def test_espera_que_a_conversa_pare(self) -> None:
        loja = self.loja()
        com_bot, com_pessoa = self.cliente(loja), self.cliente(loja)
        for c, modo, ha in ((com_bot, "bot", 5), (com_pessoa, "humano", 23 * 60)):
            quando = AGORA - dt.timedelta(minutes=ha)
            self.cursor.execute(
                "UPDATE platform.conversations SET mode = %s, last_inbound_at = %s, window_expires_at = %s WHERE id = %s",
                (modo, quando, quando + DIA, c["conversa"]))
        a, b = self.pedir(com_bot), self.pedir(com_pessoa)
        self.voltas(0)
        self.assertEqual((self.pedido(a), self.pedido(b)), (("recebido", "em_conversa"),) * 2)
        self.voltas(6, 17)
        self.assertEqual((self.pedido(a), self.pedido(b)), (("concluido", None), ("recebido", "em_conversa")))
        self.voltas(61, 72)
        self.assertEqual(self.pedido(b), ("concluido", None))
        self.assertApagado(com_pessoa)

    def test_uma_conversa_que_nunca_para_nao_passa_dos_25_dias(self) -> None:
        c = self.cliente(self.loja())
        self.cursor.execute(
            "UPDATE platform.conversations SET mode = 'humano', last_inbound_at = %s, window_expires_at = %s WHERE id = %s",
            (AGORA, AGORA + DIA, c["conversa"]))
        dsar = self.pedir(c, ha=25 * DIA - dt.timedelta(minutes=5))
        self.voltas(0)
        self.assertEqual(self.pedido(dsar), ("recebido", "em_conversa"))
        self.voltas(6, 17)
        self.assertEqual(self.pedido(dsar), ("concluido", None))
        self.assertApagado(c)

    def test_uma_resposta_acabada_de_escrever_ainda_tem_de_sair(self) -> None:
        c = self.cliente(self.loja())
        dsar = self.pedir(c)
        self.inserir("platform.agent_replies", tenant_id=c["tenant"], contact_id=c["contacto"], conversation_id=c["conversa"],
                     chave=uuid.uuid4().hex, canal="whatsapp", texto="aviso", criado_at=AGORA - dt.timedelta(minutes=5))
        self.voltas(0)
        self.assertEqual(self.pedido(dsar), ("recebido", "em_conversa"))
        self.voltas(6, 17)
        self.assertEqual(self.pedido(dsar), ("concluido", None))

    def test_uma_fusao_a_meio_nao_apaga_quem_esta_retido(self) -> None:
        """O cliente junta-se, entre a conferencia e o cofre, a uma ficha sob retencao legal."""
        for acabada in (True, False):
            with self.subTest(acabada=acabada):
                loja = self.loja()
                a, retida = self.cliente(loja, acabada=acabada), self.cliente(loja)
                hold.aplicar(self.cursor, tenant_id=loja[0], contact_id=retida["contacto"], **QUEM)
                dsar = self.pedir(a)
                antes = (self.dela(retida), self.dela(a))
                saida = self.voltas(0, fundir={"tenant": loja[0], "de": a["contacto"], "para": retida["contacto"]})
                self.assertEqual((saida["erros"], self.pedido(dsar)), ([], ("recebido", None)))
                self.assertEqual((self.dela(retida), self.dela(a)), antes)
                self.voltas(5, 16)
                self.assertEqual(self.pedido(dsar)[1], "retencao_legal")
                self.assertEqual((self.dela(retida), self.dela(a)), antes)

    def test_nao_mexe_enquanto_o_assistente_responde(self) -> None:
        c = self.cliente(self.loja())
        dsar = self.pedir(c)
        assistente = self.ligar("admin")
        com = assistente.cursor()
        com.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (f"{c['tenant']}:{c['contacto']}",))
        self.voltas(0)
        self.assertEqual((self.pedido(dsar), self.escopos(dsar)), (("recebido", "em_conversa"), set()))

    def test_o_dono_nao_se_apaga_como_cliente(self) -> None:
        loja = self.loja()
        c = self.cliente(loja)
        self.cursor.execute("UPDATE platform.tenants SET owner_contact_id = %s WHERE id = %s", (c["contacto"], loja[0]))
        dsar = self.pedir(c)
        self.voltas(0, 11)
        self.assertEqual((self.pedido(dsar), self.escopos(dsar)), (("recebido", "pessoa_da_loja"), set()))

    def test_um_sitio_que_falha_nao_para_os_outros_e_repete_se(self) -> None:
        for sitio in contrato.ESCOPOS:
            with self.subTest(sitio=sitio):
                loja = self.loja()
                c, outro = self.cliente(loja), self.cliente(loja)
                dsar, seguinte = self.pedir(c), self.pedir(outro)
                saida = self.voltas(0, falham=[sitio])
                feitos = {"sto", "idx", "chatwoot"} if sitio == "cofre" else set(contrato.ESCOPOS) - {sitio}
                self.assertEqual(self.escopos(dsar), feitos)
                self.assertEqual(self.escopos(seguinte), feitos, "um pedido parou o outro")
                self.assertEqual(self.pedido(dsar), ("em_curso", "falha"))
                self.assertIn(f'apagamento_falhas{{escopo="{sitio}"}} 2\n', saida["metrica"])
                self.assertNotIn(c["contacto"], json.dumps(saida["erros"]))
                if sitio == "cofre":
                    self.assertIn("platform.conversations", self.dela(c), "a pessoa ainda escreve nela")
                self.voltas(1, 12)
                self.assertEqual(self.pedido(dsar), ("concluido", None))
                self.assertApagado(c)
                self.assertEqual(self.anuncios(c), 2 * len(contrato.ESCOPOS))

    def test_morrer_entre_apagar_e_escrever_repete_sem_dano(self) -> None:
        c = self.cliente(self.loja())
        dsar = self.pedir(c)
        self.voltas(0, falham=["registo"])
        self.assertEqual((self.escopos(dsar), self.pedido(dsar)), (set(), ("recebido", "falha")))
        self.voltas(1, 12)
        self.assertEqual(self.pedido(dsar), ("concluido", None))
        self.assertEqual(self.anuncios(c), len(contrato.ESCOPOS))
        self.assertApagado(c)

    def test_um_anuncio_por_dar_da_se_antes_de_fechar(self) -> None:
        c = self.cliente(self.loja())
        dsar = self.pedir(c)
        self.voltas(0)
        self.cursor.execute(
            "DELETE FROM platform.events_outbox WHERE event_id IN (SELECT event_id FROM platform.events_outbox "
            " WHERE tenant_id = %s AND tipo = 'privacy.erasure_applied' LIMIT 1)", (c["tenant"],))
        self.voltas(11)
        self.assertEqual(self.pedido(dsar), ("concluido", None))
        self.assertEqual(self.anuncios(c), len(contrato.ESCOPOS))

    def test_sem_guardar_o_registo_de_fora_nao_se_apaga(self) -> None:
        c = self.cliente(self.loja())
        antes = self.dela(c)
        dsar = self.pedir(c)
        saida = self.voltas(0, falham=["fora"])
        self.assertEqual((self.pedido(dsar), self.escopos(dsar)), (("recebido", "falha"), set()))
        self.assertIn('apagamento_pedidos_por_fechar{motivo="falha"} 1\n', saida["metrica"])
        self.assertEqual({t: n for t, n in self.dela(c).items() if t != "platform.dsar_requests"}, antes)

    def test_o_chatwoot_que_ainda_nao_acabou_segura_o_fecho(self) -> None:
        c = self.cliente(self.loja())
        dsar = self.pedir(c)
        self.voltas(0, 11, chatwootDevagar=True)
        self.assertEqual((self.pedido(dsar), self.escopos(dsar)), (("em_curso", None), set(contrato.ESCOPOS) - {"chatwoot"}))
        self.voltas(20)
        self.assertEqual(self.pedido(dsar), ("concluido", None))

    def test_desligada_so_conta(self) -> None:
        c = self.cliente(self.loja())
        antes = self.dela(c)
        dsar = self.pedir(c, ha=21 * DIA)
        saida = self.voltas(0, desligada=True)
        self.assertEqual((self.pedido(dsar), self.escopos(dsar)), (("recebido", None), set()))
        self.assertEqual({t: n for t, n in self.dela(c).items() if t != "platform.dsar_requests"}, antes)
        self.assertIn('apagamento_pedidos_por_fechar{motivo="por_aplicar"} 1\n', saida["metrica"])
        self.assertIn("apagamento_pedidos_atrasados 1\n", saida["metrica"])
        self.assertIn("apagamento_ligado 0\n", saida["metrica"])

    def test_depois_de_repor_uma_copia_volta_a_sair(self) -> None:
        """A copia e anterior ao pedido: a pessoa esta la inteira, e o pedido nao."""
        c, alheia = self.cliente(self.loja()), self.cliente(self.loja())
        # Na copia ainda esta separada da outra: juntaram-se depois dela, e antes do apagamento.
        outra = self.cliente((c["tenant"], str(factories.canal(self.cursor, c["tenant"]))))
        retida = self.cliente(self.loja())
        hold.aplicar(self.cursor, tenant_id=retida["tenant"], contact_id=retida["contacto"], **QUEM)

        def registo(quem: dict) -> dict:
            return {"dsarId": str(uuid.uuid4()), "tenantId": quem["tenant"], "contactId": quem["contacto"], "fichas": [quem["contacto"]], "papel": "subcontratada",
                    "recebidoEm": (AGORA - DIA).isoformat(), "prazoDias": 30, "prazoEm": (AGORA + 29 * DIA).isoformat(),
                    "comecouEm": AGORA.isoformat()}

        dele = {**registo(c), "fichas": [outra["contacto"], c["contacto"], str(uuid.uuid4())]}
        # Uma loja que a copia nao tem tambem nao voltou.
        sem_loja = {**registo(c), "tenantId": str(uuid.uuid4()), "contactId": str(uuid.uuid4()), "fichas": [str(uuid.uuid4())]}
        repor = {"registados": [dele, registo(retida), sem_loja]}
        saida = self.voltas(repor=repor)
        self.assertEqual((saida["repostos"], saida["ficaram"]), (3, {"retencao_legal": 1}))
        self.assertEqual(self.pedido(dele["dsarId"]), ("concluido", None))
        self.assertApagado(c)
        self.assertApagado(outra)
        self.assertEqual(self.onde_se_le(outra["canario"]), [])
        self.assertIn("platform.agent_messages", self.dela(alheia))
        self.assertIn("platform.agent_messages", self.dela(retida))
        # Outra vez, agora com o registo que o pedido da outra ficha deixou la fora: nada a mais.
        self.cursor.execute("SELECT dsar_id::text FROM platform.dsar_requests WHERE contact_id = %s", (outra["contacto"],))
        repor["registados"].append({**registo(outra), "dsarId": self.cursor.fetchone()[0], "fichas": [outra["contacto"], c["contacto"]]})
        saida = self.voltas(repor=repor)
        self.assertEqual((saida["repostos"], saida["ficheiros"]), (0, []))
