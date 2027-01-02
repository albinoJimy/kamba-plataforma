"""O off-boarding do lado dos dados, sem base (KAM-098).

Os testes requeridos do bloco que sao unitarios: a seleccao das classes a reter,
o calculo do manifesto e do *hash*, a ligacao de 24 h e o certificado. O
calendario D0–D30 e do lado TypeScript (`packages/core-ts/tests/offboarding.test.ts`).

A purga e a exportacao correm aqui sobre uma base falsa que **le o texto** de
cada instrucao (a licao do KAM-070: um duplo que decide pelo argumento fica
verde com o predicado apagado). O que so a base prova — os privilegios, a RLS, o
isolamento cruzado, os caminhos — esta em `db/tests/test_offboarding.py`.
"""

from __future__ import annotations

import hashlib
import io
import json
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from kamba_core.offboarding import (
    CAMINHOS_DO_ENCERRAMENTO,
    RETIDAS_POR_PARECER,
    emitir_certificado,
    TABELAS_DOS_CONTACTOS,
    FaseForaDeOrdem,
    LigacaoRecusada,
    abrir_ligacao,
    exportar,
    ligacao_assinada,
    montar_pacote,
    purgar,
    reaplicar_apos_restauro,
    subestado,
    verificar_certificado,
)
from kamba_core.offboarding.certificado import (
    CLASSES_DITAS_DE_OUTRA_FORMA,
    FUNDAMENTO_BRANQUEAMENTO,
    FUNDAMENTO_CASO_DE_ONBOARDING,
    FUNDAMENTO_DAS_CLASSES,
    FUNDAMENTO_FISCAL,
    FUNDAMENTO_PONTO_LIMPO,
    assinar,
    montar,
)
from kamba_core.offboarding.contrato import LinhaDaFase
from kamba_core.offboarding.exportacao import COLECCOES, RAZAO_SEM_CATALOGO
from kamba_core.offboarding.purga import sem_caminho
from kamba_core.retencao import hold, politica
from kamba_core.storage.fake import MotorEmMemoria
from kamba_core.storage.guarda import ArmazenamentoPorTenant
from kamba_core.storage.port import ObjectRef

A = "11111111-1111-4111-8111-111111111111"
B = "22222222-2222-4222-8222-222222222222"
D0 = datetime(2026, 10, 1, 9, tzinfo=timezone.utc)
CHAVE = b"c" * 32
RAIZ = Path(__file__).resolve().parents[3]


# ------------------------------------------------------------- base falsa


class BaseFalsa:
    """Responde pelo texto da instrucao. As fases de cada tenant vivem num dicionario."""

    def __init__(self, fases: dict[str, dict[str, LinhaDaFase]], disputas: int = 0) -> None:
        self.fases = fases
        self.disputas = disputas
        self.instrucoes: list[tuple[str, tuple]] = []
        self.purge_log: list[tuple] = []
        self.apagadas: dict[str, int] = {}
        self.falhar_em: str | None = None
        self.linhas = {"clientes": [(A, D0)]}
        self.trancados: set[str] = set()
        self.estados: dict[str, str] = {}
        self.eventos: list[tuple] = []
        self.hold_a_meio_em: str | None = None
        self.holds: set[str] = set()
        self.por_correr: list[tuple[str, str]] = []
        # KAM-332: a ultima linha de cada unidade de fora, como o processo de lote a deixa.
        self.externas: dict[str, tuple[str, str]] = {
            "chatwoot.conta": ("ok", "e-chatwoot"), "valkey.trabalhos": ("ok", "e-fila")}


class Cursor:
    def __init__(self, base: BaseFalsa) -> None:
        self.base = base
        self._linhas: list[tuple] = []
        self.rowcount = 0
        self.description: list[tuple] = []

    def execute(self, sql: str, parametros: tuple = ()) -> None:
        b = self.base
        b.instrucoes.append((sql, tuple(parametros)))
        self._linhas, self.rowcount = [], 0
        if "set_config" in sql:
            self._linhas = [("",)]
        elif "FROM platform.offboarding_run" in sql and "FOR UPDATE" in sql:
            t = parametros[0]
            self._linhas = [(f.fase, f.estado, f.prazo_at, dict(f.resultado)) for f in b.fases.get(t, {}).values()]
        elif sql.lstrip().startswith("UPDATE platform.offboarding_run"):
            estado, resultado, t, fase = parametros
            antiga = b.fases[t][fase]
            b.fases[t][fase] = LinhaDaFase(fase, estado, antiga.prazo_at, json.loads(resultado))
            self.rowcount = 1
        elif "audit_append" in sql:
            self._linhas = [(1,)]
        elif "retention.hold_aplicado" in sql:
            self._linhas = [(t, "retention_hold_tenant", t) for t in sorted(b.holds)]
        elif "pg_try_advisory_lock" in sql:
            livre = parametros[0] not in b.trancados
            b.trancados.add(parametros[0])
            self._linhas = [(livre,)]
        elif "pg_advisory_unlock" in sql:
            b.trancados.discard(parametros[0])
            self._linhas = [(True,)]
        elif "FROM platform.tenants WHERE id" in sql:
            self._linhas = [(b.estados.get(parametros[0], "encerrado"),)]
        elif "transition_tenant" in sql:
            mudou = b.estados.get(parametros[0]) in ("ativo", "suspenso")
            if mudou:
                b.estados[parametros[0]] = "encerrado"
            self._linhas = [(mudou,)]
        elif "evt_emitir" in sql:
            b.eventos.append(tuple(parametros))
            self._linhas = [("e",)]
        elif sql.startswith("UPDATE platform.entitlements"):
            self.rowcount = 1
        elif "estado = 'em_disputa'" in sql:
            self._linhas = [(b.disputas,)]
        elif sql.startswith(("DELETE FROM", "UPDATE platform.pickup_points")):
            # O ponto de levantamento (KAM-397) limpa-se em vez de se apagar.
            tabela = sql.split()[1 if sql.startswith("UPDATE") else 2]
            # O predicado tem de estar no texto: sem ele, a base falsa recusa.
            if "WHERE tenant_id = %s" not in sql:
                raise AssertionError("um DELETE sem o predicado do tenant")
            if b.falhar_em == tabela:
                b.falhar_em = None
                raise RuntimeError("falha simulada")
            if b.hold_a_meio_em == tabela:
                # Um hold aplicado enquanto a corrida vai a meio.
                b.hold_a_meio_em = None
                b.holds.add(A)
            self.rowcount = 2
            b.apagadas[tabela] = b.apagadas.get(tabela, 0) + 2
        elif "DISTINCT ON (tabela)" in sql and "FROM platform.purge_log" in sql:
            # A espera da purga (KAM-332): a ultima linha de cada unidade pedida, do tenant.
            t, unidades = parametros
            assert "tenant_id = %s" in sql and "ORDER BY tabela, iniciado_at DESC" in sql
            self._linhas = [(u, *b.externas[u]) for u in unidades if u in b.externas]
        elif "FROM platform.purge_log" in sql:
            execucoes, t = parametros
            # A contagem e a que o texto pede: `linhas + objectos` desde o KAM-210.
            soma = "linhas + objectos" in sql
            self._linhas = [(p[2], p[5], p[6], p[7] + (p[8] if soma else 0))
                            for p in b.purge_log if p[0] in execucoes and p[3] == t]
        elif "array_position(ARRAY['exportacao', 'purga', 'certificado']" in sql:
            # A listagem do ciclo dos dados: o que o ensaio pos. O SQL mede-se contra
            # a base em `db/tests/test_offboarding.py`; aqui so se exige que nao limite.
            assert "LIMIT" not in sql
            self._linhas = list(b.por_correr)
        elif "INSERT INTO platform.purge_log" in sql:
            b.purge_log.append(tuple(parametros))
        elif "FROM platform.contacts" in sql:
            assert "tenant_id = %s" in sql
            self.description = [("contact_id",), ("criado_at",)]
            self._linhas = list(b.linhas["clientes"]) if parametros[0] == A else []
        elif any(f"FROM platform.{t}" in sql for t in ("agent_messages","orders_mirror", "conversations", "consent_actual",
                                                         "offer_terms", "stock_points", "stock_levels", "delivery_zones", "pickup_points", "refund_cases", "bank_entries",
                                                         "order_preparation_log", "order_missing_items", "order_cancel_requests", "order_corrections",
                                                         "order_delivery_log", "order_deliveries",
                                                         "contract_acceptance")):
            assert "tenant_id = %s" in sql
            self.description = [("id",)]
        else:
            raise AssertionError(f"instrucao inesperada: {sql[:80]}")

    def fetchone(self):
        return self._linhas[0] if self._linhas else None

    def fetchall(self):
        return list(self._linhas)

    def close(self) -> None:
        pass


class Ligacao:
    autocommit = False

    def __init__(self, base: BaseFalsa) -> None:
        self.base = base

    def cursor(self) -> Cursor:
        return Cursor(self.base)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


def fases(**estados: str) -> dict[str, LinhaDaFase]:
    dias = {"verificacao": 0, "canal": 1, "pendentes": 7, "exportacao": 7, "revogacao": 7,
            "purga": 30, "certificado": 30}
    saida = {}
    for fase, dia in dias.items():
        estado = "concluida" if fase == "verificacao" else estados.get(fase, "pendente")
        resultado = {"origem": "titular"} if fase == "verificacao" else {}
        saida[fase] = LinhaDaFase(fase, estado, D0 + timedelta(days=dia), resultado)
    return saida


#: Os telefones de ensaio, ficticios, com o 999 que a UIT nao atribui.
TELEFONES_DE_ENSAIO = [{"contact_id": "c1", "finalidade": "entrega", "telefone": "+244999000111"}]


def com_telefones(sto, tenant: str, linhas_fases: dict[str, LinhaDaFase], linhas=None,
                  documento: dict | None = None) -> dict[str, LinhaDaFase]:
    """O que o fecho dos `pendentes` deixa (KAM-233): o objecto no STO e a chave na fase."""
    from kamba_core.storage.chave import nova_chave
    from kamba_core.storage.port import Ctx, ObjectMeta

    ctx = Ctx(tenant)
    chave = nova_chave(ctx, "dsar", D0)
    corpo = documento if documento is not None else {
        "coleccao": "telefones", "tenant_id": tenant,
        "linhas": TELEFONES_DE_ENSAIO if linhas is None else linhas}
    sto.put(ctx, chave, json.dumps(corpo).encode("utf-8"),
            ObjectMeta("application/json", "dsar", D0 + timedelta(days=30)))
    p = linhas_fases["pendentes"]
    linhas_fases["pendentes"] = LinhaDaFase(
        "pendentes", p.estado, p.prazo_at, {**p.resultado, "telefones": {"chave": chave, "contactos": 1, "telefones": 1}})
    return linhas_fases


def ate_a_purga() -> dict[str, LinhaDaFase]:
    return fases(pendentes="concluida", canal="concluida", exportacao="concluida", revogacao="concluida")


# --------------------------------------------------------------- o pacote


class TestPacote(unittest.TestCase):
    def pacote(self):
        coleccoes = {"clientes": [{"contact_id": A, "criado_at": D0}],
                     "encomendas": [{"id": "e1", "lines_snapshot": [{"sku": "x"}], "total_minor": 1500}]}
        objectos = [ObjectRef(f"t/{A}/media/2026/10/b", 3), ObjectRef(f"t/{A}/media/2026/10/a", 7)]
        return montar_pacote(A, coleccoes, objectos, D0, indisponiveis={"catalogo": RAZAO_SEM_CATALOGO})

    def test_o_mesmo_conteudo_da_o_mesmo_sha256(self) -> None:
        um, m1 = self.pacote()
        dois, m2 = self.pacote()
        self.assertEqual(hashlib.sha256(um).hexdigest(), hashlib.sha256(dois).hexdigest())
        self.assertEqual(m1, m2)

    def test_o_manifesto_resume_cada_ficheiro_do_zip(self) -> None:
        corpo, manifesto = self.pacote()
        with zipfile.ZipFile(io.BytesIO(corpo)) as z:
            ficheiros = {n: z.read(n) for n in z.namelist()}
        self.assertEqual(json.loads(ficheiros.pop("manifesto.json")), manifesto)
        self.assertEqual(sorted(ficheiros), sorted(f["nome"] for f in manifesto["ficheiros"]))
        for f in manifesto["ficheiros"]:
            self.assertEqual(hashlib.sha256(ficheiros[f["nome"]]).hexdigest(), f["sha256"])
            self.assertEqual(len(ficheiros[f["nome"]]), f["bytes"])
        self.assertEqual(manifesto["versao"], "1.18.0")
        self.assertEqual(manifesto["coleccoes"], {"clientes": 1, "encomendas": 1, "ficheiros": 2})
        self.assertEqual(manifesto["indisponiveis"], [{"coleccao": "catalogo", "razao": RAZAO_SEM_CATALOGO}])

    def test_csv_e_json_para_cada_coleccao(self) -> None:
        corpo, _ = self.pacote()
        with zipfile.ZipFile(io.BytesIO(corpo)) as z:
            csv = z.read("encomendas.csv").decode()
            self.assertIn("encomendas.json", z.namelist())
        self.assertEqual(csv.splitlines()[0], "id,lines_snapshot,total_minor")
        self.assertIn('"[{""sku"":""x""}]"', csv)

    def test_um_conteudo_diferente_muda_o_hash(self) -> None:
        um, _ = self.pacote()
        outro, _ = montar_pacote(A, {"clientes": []}, [], D0)
        self.assertNotEqual(um, outro)

    def test_toda_a_consulta_da_exportacao_filtra_pelo_tenant(self) -> None:
        for nome, sql in COLECCOES.items():
            with self.subTest(nome=nome):
                self.assertIn("WHERE tenant_id = %s::uuid", sql)


# ---------------------------------------------------------------- a ligacao


class TestLigacao(unittest.TestCase):
    def setUp(self) -> None:
        self.sto = ArmazenamentoPorTenant(MotorEmMemoria())
        self.chave = f"t/{A}/dsar/2026/10/33333333-3333-4333-8333-333333333333"
        self.token = ligacao_assinada(CHAVE, A, self.chave, D0)

    def test_vale_24_horas_e_so_para_o_tenant(self) -> None:
        self.assertTrue(abrir_ligacao(CHAVE, self.token, A, D0 + timedelta(hours=23, minutes=59), self.sto))
        for nome, token, tenant, quando, chave in (
            ("expirada", self.token, A, D0 + timedelta(hours=24), CHAVE),
            ("outro tenant", self.token, B, D0, CHAVE),
            ("outra chave", self.token, A, D0, b"x" * 32),
            ("adulterada", self.token[:-2] + "AA", A, D0, CHAVE),
            ("ilegivel", "lixo", A, D0, CHAVE),
        ):
            with self.subTest(nome=nome), self.assertRaises(LigacaoRecusada):
                abrir_ligacao(chave, token, tenant, quando, self.sto)

    def test_a_chave_curta_e_recusada(self) -> None:
        with self.assertRaises(ValueError):
            ligacao_assinada(b"curta", A, self.chave, D0)


# -------------------------------------------------------- classes e estados


class TestClassesARetirEReter(unittest.TestCase):
    def test_os_caminhos_e_o_resto_sao_a_classe_relacao_inteira(self) -> None:
        relacao = [t.nome for t in politica.classe("relacao").tabelas]
        # As `antes` de cada caminho contam quando sao da classe (o conteudo do
        # calendario, KAM-233); as que nao sao (as mensagens de uma conversa)
        # ficam fora da conta.
        com = [t for c in CAMINHOS_DO_ENCERRAMENTO for t in c.tabelas if t in relacao]
        # As moradas (KAM-395) saem com o contacto e tem classe propria, com o prazo delas.
        contactos = [t for t in TABELAS_DOS_CONTACTOS if t != "platform.delivery_addresses"]
        self.assertNotIn("platform.delivery_addresses", relacao)
        self.assertEqual(
            sorted(com + contactos + list(RETIDAS_POR_PARECER) + list(sem_caminho())),
            sorted(relacao),
        )
        # Nenhuma tabela em dois sitios: apagada e retida, ou retida e sem caminho.
        self.assertEqual(len(com + list(RETIDAS_POR_PARECER) + list(sem_caminho())),
                         len(set(com) | set(RETIDAS_POR_PARECER) | set(sem_caminho())))

    def test_as_operacionais_saem_e_o_kyc_e_a_fraude_ficam_por_parecer(self) -> None:
        """KAM-233, decisao do fundador de 2026-11-21 (Q3 = B), a lista dela."""
        tabelas = {t for c in CAMINHOS_DO_ENCERRAMENTO for t in c.tabelas}
        for operacional in (
            "platform.onboarding_gate", "platform.onboarding_smoke", "platform.waitlist_entry",
            "platform.catalog_ingestions", "platform.image_jobs", "platform.owner_actions",
            "platform.owner_recovery", "platform.quote_requests", "platform.brand_profile",
            "platform.content_calendar", "platform.content_items",
        ):
            with self.subTest(tabela=operacional):
                self.assertIn(operacional, tabelas)
        # KAM-098: diz quem e o dono de hoje, e sai so com a entrega do certificado.
        self.assertNotIn("platform.owner_phone_changes", tabelas)
        self.assertEqual(RETIDAS_POR_PARECER, ("platform.kyc_check", "platform.fraud_signals"))
        # O caso fica: tres provas lhe apontam por FK (ver a nota da `purga`).
        self.assertIn("platform.onboarding_case", sem_caminho())
        # A ordem das FK: o pedido de orcamento antes da conversa, o conteudo
        # antes do calendario.
        ordem = [t for c in CAMINHOS_DO_ENCERRAMENTO for t in c.tabelas]
        self.assertLess(ordem.index("platform.quote_requests"), ordem.index("platform.conversations"))
        self.assertLess(ordem.index("platform.content_items"), ordem.index("platform.content_calendar"))

    def test_nenhuma_tabela_fiscal_tem_caminho(self) -> None:
        fiscais = {t.nome for c in politica.POLITICA if c.fiscal for t in c.tabelas}
        for caminho in CAMINHOS_DO_ENCERRAMENTO:
            with self.subTest(caminho=caminho.tabela):
                self.assertFalse(set(caminho.tabelas) & fiscais)
        self.assertIn("platform.tenants", sem_caminho())

    def test_o_subestado_le_se_das_fases(self) -> None:
        self.assertIsNone(subestado(fases(), "ativo"))
        self.assertEqual(subestado(fases(revogacao="concluida"), "encerrado"), "em_exportacao")
        f = ate_a_purga()
        f["purga"] = LinhaDaFase("purga", "concluida", D0, {"retidas": ["platform.tenants"]})
        self.assertEqual(subestado(f, "encerrado"), "em_retencao")
        f["purga"] = LinhaDaFase("purga", "suspensa_disputa", D0, {})
        self.assertEqual(subestado(f, "encerrado"), "em_retencao")
        f["purga"] = LinhaDaFase("purga", "concluida", D0, {"retidas": []})
        self.assertEqual(subestado(f, "encerrado"), "purgado")


class TestCsv(unittest.TestCase):
    def test_o_texto_de_um_cliente_nao_e_uma_formula_e_um_telefone_fica_como_esta(self) -> None:
        from kamba_core.offboarding.exportacao import _csv

        for texto, sai in (("=1+1", "'=1+1"), ("@x", "'@x"), ("+a", "'+a"), ("-ola", "'-ola"), ("\tx", "'\tx"),
                           ("+12", "+12"), ("-12.5", "-12.5"), ("ola =1", "ola =1")):
            with self.subTest(texto=texto):
                self.assertEqual(_csv([{"t": texto}]).decode("utf-8"), f"t\n{sai}\n")


# --------------------------------------------------------------- a purga


class TestPurga(unittest.TestCase):
    def correr(self, base: BaseFalsa, agora: datetime = D0 + timedelta(days=31), **kw):
        return purgar(lambda: Ligacao(base), A, agora, **kw)

    def test_apaga_pelos_caminhos_e_regista_cada_unidade(self) -> None:
        base = BaseFalsa({A: ate_a_purga()})
        r = self.correr(base, apagar_contactos=lambda t: 5)
        tabelas = {t for c in CAMINHOS_DO_ENCERRAMENTO for t in c.tabelas}
        self.assertEqual(set(base.apagadas), tabelas)
        self.assertEqual(r["apagadas"]["platform.contacts"], 5)
        self.assertEqual(set(r["retidas"]), set(sem_caminho()) | set(RETIDAS_POR_PARECER))
        self.assertEqual(base.fases[A]["purga"].estado, "concluida")
        resultados = {(p[2], p[5]) for p in base.purge_log}
        motivos = {p[2]: p[6] for p in base.purge_log}
        for retida in RETIDAS_POR_PARECER:
            with self.subTest(retida=retida):
                self.assertIn((retida, "retida"), resultados)
                self.assertEqual(motivos[retida], "branqueamento_sem_parecer")
                self.assertNotIn(retida, base.apagadas)
        self.assertIn(("platform.conversations", "ok"), resultados)
        self.assertIn(("platform.tenants", "recusada"), resultados)
        # Repetir devolve o mesmo e nao apaga outra vez.
        antes = dict(base.apagadas)
        self.assertEqual(self.correr(base)["execucao_id"], r["execucao_id"])
        self.assertEqual(base.apagadas, antes)

    def test_sem_o_cofre_os_contactos_ficam_sem_caminho(self) -> None:
        base = BaseFalsa({A: ate_a_purga()})
        r = self.correr(base)
        self.assertTrue(set(TABELAS_DOS_CONTACTOS) <= set(r["retidas"]))

    def test_uma_disputa_suspende(self) -> None:
        base = BaseFalsa({A: ate_a_purga()}, disputas=1)
        r = self.correr(base)
        self.assertEqual(r["disputa"], ["encomenda_em_disputa"])
        self.assertEqual(base.apagadas, {})
        self.assertEqual(base.fases[A]["purga"].estado, "suspensa_disputa")
        self.assertTrue(all(p[5] == "retida" for p in base.purge_log))
        base = BaseFalsa({A: ate_a_purga()})
        r = self.correr(base, holds_externos=hold.Holds(tenants=frozenset({A})))
        self.assertEqual(r["disputa"], ["hold_tenant"])

    def test_uma_unidade_que_falha_deixa_a_fase_falhada_e_a_seguinte_conclui(self) -> None:
        base = BaseFalsa({A: ate_a_purga()})
        base.falhar_em = "platform.handoffs"
        r = self.correr(base)
        self.assertEqual(r["falhas"], ["platform.conversations"])
        self.assertEqual(base.fases[A]["purga"].estado, "falhada")
        self.assertIn("platform.tenant_channels", base.apagadas, "as outras unidades correram")
        self.correr(base, agora=D0 + timedelta(days=32))
        self.assertEqual(base.fases[A]["purga"].estado, "concluida")

    def test_duas_corridas_do_mesmo_tenant_nao_correm_juntas(self) -> None:
        base = BaseFalsa({A: ate_a_purga()})
        base.trancados.add(A)
        with self.assertRaises(FaseForaDeOrdem):
            self.correr(base)
        self.assertEqual(base.apagadas, {})
        base.trancados.clear()
        self.correr(base)
        self.assertEqual(base.trancados, set(), "o trinco solta-se no fim")

    def test_um_hold_aplicado_a_meio_para_a_corrida(self) -> None:
        base = BaseFalsa({A: ate_a_purga()})
        base.hold_a_meio_em = "platform.handoff_accounts"
        r = self.correr(base)
        self.assertEqual(r["disputa"], ["hold_tenant"])
        self.assertEqual(base.fases[A]["purga"].estado, "suspensa_disputa")
        self.assertNotIn("platform.conversations", base.apagadas, "parou na unidade seguinte")

    def test_sem_as_unidades_de_fora_a_handoff_accounts_nao_sai_e_a_fase_nao_conclui(self) -> None:
        # KAM-332, criterio 6: a conta do Chatwoot le-se da `handoff_accounts`.
        for nome, externas in (
            ("sem nenhuma", {}),
            ("so o chatwoot", {"chatwoot.conta": ("ok", "e1")}),
            ("a fila falhou", {"chatwoot.conta": ("ok", "e1"), "valkey.trabalhos": ("falhou", "e2")}),
        ):
            with self.subTest(nome=nome):
                base = BaseFalsa({A: ate_a_purga()})
                base.externas = externas
                with self.assertRaises(FaseForaDeOrdem):
                    self.correr(base)
                self.assertEqual(base.apagadas, {}, "nada apagado, a handoff_accounts incluida")
                self.assertEqual(base.purge_log, [], "e nada escrito")
                self.assertEqual(base.fases[A]["purga"].estado, "em_curso")
        base.externas = {"chatwoot.conta": ("ok", "e1"), "valkey.trabalhos": ("ok", "e3")}
        r = self.correr(base)
        self.assertEqual(base.fases[A]["purga"].estado, "concluida")
        self.assertIn("platform.handoff_accounts", base.apagadas)
        self.assertEqual(r["execucoes"], ["e1", "e3", r["execucao_id"]], "o certificado le as duas")

    def test_a_espera_vem_depois_da_disputa(self) -> None:
        base = BaseFalsa({A: ate_a_purga()}, disputas=1)
        base.externas = {}
        self.assertEqual(self.correr(base)["disputa"], ["encomenda_em_disputa"])
        self.assertEqual(base.fases[A]["purga"].estado, "suspensa_disputa")

    def test_a_reaplicacao_nao_espera_pelas_unidades_de_fora(self) -> None:
        # Nao vem na copia da base: sairam com a purga de antes do restauro.
        base = BaseFalsa({A: ate_a_purga()})
        base.externas = {}
        purgado_em = D0 + timedelta(days=31)
        self.assertEqual(reaplicar_apos_restauro(
            lambda: Ligacao(base), purgado_em - timedelta(hours=1), D0 + timedelta(days=40),
            purgados_externos=[(A, purgado_em)], holds_externos=hold.Holds()), [A])
        self.assertIn("platform.handoff_accounts", base.apagadas)

    def test_as_constantes_do_lado_typescript_sao_as_desta_purga(self) -> None:
        from kamba_core.offboarding.purga import CLASSE, UNIDADES_EXTERNAS

        ts = (RAIZ / "packages/core-ts/src/offboarding/purga_externa.ts").read_text(encoding="utf-8")
        self.assertIn(f'VERSAO_DA_POLITICA_DA_PURGA = "{politica.VERSAO_DA_POLITICA}"', ts)
        self.assertIn(f'CLASSE_DA_PURGA = "{CLASSE}"', ts)
        self.assertIn(f'UNIDADE_DO_CHATWOOT = "{UNIDADES_EXTERNAS[0]}"', ts)
        self.assertIn(f'UNIDADE_DA_FILA = "{UNIDADES_EXTERNAS[1]}"', ts)

    def test_o_canal_do_titular_nao_sai_na_purga(self) -> None:
        base = BaseFalsa({A: ate_a_purga()})
        r = self.correr(base)
        self.assertNotIn("platform.owner_contacts", base.apagadas)
        self.assertIn("platform.owner_contacts", r["retidas"])

    def test_o_cofre_que_falha_fica_escrito(self) -> None:
        base = BaseFalsa({A: ate_a_purga()})

        def cofre(_t: str) -> int:
            raise RuntimeError("cofre")

        self.assertEqual(self.correr(base, apagar_contactos=cofre)["falhas"], ["platform.contacts"])

    def test_fora_de_ordem_recusa(self) -> None:
        for nome, f, agora in (
            ("sem pedido", {}, D0 + timedelta(days=31)),
            ("antes do D30", ate_a_purga(), D0 + timedelta(days=29)),
            ("sem revogacao", fases(pendentes="concluida", exportacao="concluida"), D0 + timedelta(days=31)),
        ):
            with self.subTest(nome=nome), self.assertRaises(FaseForaDeOrdem):
                self.correr(BaseFalsa({A: f}), agora=agora)
        cancelado = ate_a_purga()
        v = cancelado["verificacao"]
        cancelado["verificacao"] = LinhaDaFase(v.fase, v.estado, v.prazo_at, {"cancelado_at": "x"})
        with self.assertRaises(FaseForaDeOrdem):
            self.correr(BaseFalsa({A: cancelado}))

    def test_a_reaplicacao_so_reapaga_o_purgado_depois_da_copia(self) -> None:
        base = BaseFalsa({A: ate_a_purga(), B: ate_a_purga()})
        purgado_em = D0 + timedelta(days=31)
        r = reaplicar_apos_restauro(
            lambda: Ligacao(base), purgado_em - timedelta(hours=1), D0 + timedelta(days=40),
            purgados_externos=[(A, purgado_em), (B, purgado_em - timedelta(days=1))],
            holds_externos=hold.Holds())
        self.assertEqual(r, [A])
        self.assertEqual(base.fases[A]["purga"].estado, "concluida")
        self.assertEqual(base.eventos, [], "um tenant ja encerrado na copia nao emite outra vez")
        # Uma copia de antes do encerramento trouxe-o ativo: volta a encerrar-se,
        # com o evento, e os entitlements desligam-se (achado 10).
        restaurada = BaseFalsa({A: ate_a_purga()})
        restaurada.estados[A] = "ativo"
        reaplicar_apos_restauro(
            lambda: Ligacao(restaurada), purgado_em - timedelta(days=40), D0 + timedelta(days=40),
            purgados_externos=[(A, purgado_em)], holds_externos=hold.Holds())
        self.assertEqual(restaurada.estados[A], "encerrado")
        self.assertEqual([e[0] for e in restaurada.eventos], ["tenant.closed"])
        self.assertEqual(restaurada.fases[A]["purga"].resultado["estado_do_tenant"], "encerrado")
        self.assertEqual(base.fases[B]["purga"].estado, "pendente")
        with self.assertRaises(ValueError):
            reaplicar_apos_restauro(lambda: Ligacao(base), D0, D0, purgados_externos=[],
                                    holds_externos=None)  # type: ignore[arg-type]


# ------------------------------------------------------------- a exportacao


class TestExportacao(unittest.TestCase):
    def test_gera_o_pacote_e_conclui_e_audita(self) -> None:
        sto = ArmazenamentoPorTenant(MotorEmMemoria())
        base = BaseFalsa({A: com_telefones(sto, A, fases(pendentes="concluida"))})
        r = exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))
        self.assertEqual(r["geracao"], 1)
        self.assertEqual(base.fases[A]["exportacao"].estado, "concluida")
        self.assertEqual(base.fases[A]["exportacao"].resultado["sha256"], r["sha256"])
        info = sto.head(__import__("kamba_core.storage.port", fromlist=["Ctx"]).Ctx(A), r["ref"])
        self.assertEqual(info.retain_until, D0 + timedelta(days=30), "o pacote expira na purga")
        self.assertTrue(any("audit_append" in s for s, _ in base.instrucoes))
        # KAM-218: as ofertas e a prova de aceite do KAM-090 saem sempre, lidas
        # do tenant; o catalogo externo continua indisponivel, pelo nome.
        self.assertIn("ofertas", r["manifesto"]["coleccoes"])
        self.assertIn("zonas_de_entrega", r["manifesto"]["coleccoes"])
        self.assertIn("pontos_de_levantamento", r["manifesto"]["coleccoes"])
        self.assertIn("devolucoes", r["manifesto"]["coleccoes"])
        self.assertIn("entradas_do_banco", r["manifesto"]["coleccoes"])
        self.assertIn("preparacoes", r["manifesto"]["coleccoes"])
        self.assertIn("artigos_em_falta", r["manifesto"]["coleccoes"])
        self.assertIn("pedidos_de_cancelamento", r["manifesto"]["coleccoes"])
        self.assertIn("correccoes", r["manifesto"]["coleccoes"])
        self.assertIn("entregas", r["manifesto"]["coleccoes"])
        self.assertIn("respostas_da_entrega", r["manifesto"]["coleccoes"])
        self.assertIn("pontos_de_stock", r["manifesto"]["coleccoes"])
        self.assertIn("stock_por_ponto", r["manifesto"]["coleccoes"])
        self.assertIn("aceites", r["manifesto"]["coleccoes"])
        lidas = [s for s, p in base.instrucoes if "offer_terms" in s or "contract_acceptance" in s]
        self.assertEqual(len(lidas), 2)
        self.assertEqual([c["coleccao"] for c in r["manifesto"]["indisponiveis"]], ["catalogo"])
        r2 = exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=3),
                      fonte_do_catalogo=lambda t: [{"sku": "x"}])
        self.assertEqual(r2["geracao"], 2)
        self.assertEqual(r2["manifesto"]["indisponiveis"], [])
        self.assertEqual(r2["manifesto"]["coleccoes"]["ficheiros"], 0, "o pacote anterior nao entra")

    def test_sem_pendentes_ou_depois_da_purga_recusa(self) -> None:
        sto = ArmazenamentoPorTenant(MotorEmMemoria())
        for f in (fases(), fases(pendentes="concluida", purga="concluida")):
            base = BaseFalsa({A: f})
            with self.subTest(f=f["purga"].estado), self.assertRaises(FaseForaDeOrdem):
                exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0)


# ------------------------------------------------------------- o certificado


def _retencao_das_copias() -> int:
    import re

    texto = (RAIZ / "infra" / "backup" / "cobertura.yaml").read_text(encoding="utf-8")
    return int(re.search(r"(?m)^\s*retencao_dias:\s*(\d+)\s*$", texto).group(1))


class TestCertificado(unittest.TestCase):
    def doc(self, **kw):
        registos = [("platform.conversations", "ok", None, 3), ("platform.conversations", "ok", None, 1),
                    ("platform.tenants", "recusada", "sem_caminho", 0),
                    ("platform.contacts", "recusada", "sem_caminho", 0)]
        return montar(A, D0, registos, copias_expiram_em_dias=kw.get("dias", 35), anos_fiscais=None)

    def test_a_conta_do_chatwoot_e_a_fila_saem_da_lista_do_que_fica_quando_tem_ok(self) -> None:
        # KAM-332: as duas unidades do processo de lote, por escopo. Um `falhou` de
        # outra execucao nao as faz voltar a lista.
        d = montar(A, D0, [("chatwoot.conta", "ok", None, 1), ("valkey.trabalhos", "falhou", "erro", 0),
                           ("valkey.trabalhos", "ok", None, 3)],
                   copias_expiram_em_dias=35, anos_fiscais=None)
        self.assertEqual(d["apagadas"], [{"escopo": "chatwoot", "objectos": 1}, {"escopo": "fila", "objectos": 3}])
        escopos = {x.get("escopo") for x in d["retidas"]}
        self.assertNotIn("chatwoot", escopos)
        self.assertTrue({"sto", "traces", "caches", "fornecedores_llm_stt"} <= escopos)
        self.assertFalse({"chatwoot.conta", "valkey.trabalhos"} & {x.get("tabela") for x in d["retidas"]})
        # Sem linha `ok`, o Chatwoot continua declarado com o fundamento.
        self.assertIn("chatwoot", {x.get("escopo") for x in self.doc()["retidas"]})

    def test_lista_o_que_saiu_e_o_que_ficou_com_fundamento(self) -> None:
        d = self.doc()
        self.assertEqual(d["apagadas"], [{"tabela": "platform.conversations", "linhas": 4}])
        classes = {x.get("classe") for x in d["retidas"]}
        self.assertTrue({c.nome for c in politica.POLITICA if c.fiscal} <= classes)
        self.assertTrue(all(x["fundamento"] for x in d["retidas"]))
        self.assertIn(FUNDAMENTO_FISCAL, {x["fundamento"] for x in d["retidas"]})
        self.assertEqual(d["prazo_fiscal"]["estado"], "NAO VERIFICADO")

    def test_cada_classe_da_politica_esta_no_certificado_ou_diz_se_porque_nao(self) -> None:
        """KAM-098: uma classe nova na politica obriga a dizer aqui o que acontece ao que fica dela."""
        fiscais = {c.nome for c in politica.POLITICA if c.fiscal}
        ficam, de_outra = set(FUNDAMENTO_DAS_CLASSES), set(CLASSES_DITAS_DE_OUTRA_FORMA)
        self.assertEqual(fiscais | ficam | de_outra, {c.nome for c in politica.POLITICA})
        self.assertFalse((fiscais & ficam) | (ficam & de_outra) | (fiscais & de_outra))
        ditas = {x["classe"]: x["fundamento"] for x in self.doc()["retidas"] if "classe" in x}
        self.assertEqual(set(ditas), fiscais | ficam)
        # O prazo e o da politica, e nao um numero copiado.
        self.assertIn("90 dias", ditas["conversas"])
        self.assertIn("24 meses", ditas["events_log"])
        # KAM-677: a morada que a visita escreveu fica, e o dono tem de o ler.
        self.assertIn("visitas da KAMBA a loja com a morada", ditas["registo_de_conformidade"])
        self.assertFalse([f for f in ditas.values() if "{" in f])
        self.assertIn("registos_sem_pessoas", {x.get("escopo") for x in self.doc()["retidas"]})

    def test_um_ponto_de_levantamento_limpo_nao_se_diz_apagado(self) -> None:
        """KAM-397: a linha fica por causa das encomendas; so o endereco e o contacto sairam."""
        def certificado(linhas: int, *mais: tuple) -> dict:
            return montar(A, D0, [("platform.pickup_points", "ok", None, linhas), *mais],
                          copias_expiram_em_dias=35, anos_fiscais=None)

        d = certificado(1, ("platform.pickup_points", "falhou", "erro", 0))
        self.assertEqual(d["apagadas"], [])
        self.assertIn({"tabela": "platform.pickup_points", "fundamento": FUNDAMENTO_PONTO_LIMPO}, d["retidas"])
        self.assertNotIn("platform.pickup_points", {x.get("tabela") for x in certificado(0)["retidas"]})

    def test_o_kyc_retido_por_parecer_leva_o_fundamento_do_branqueamento(self) -> None:
        """KAM-233 (Q3 = B): o fundamento sai do motivo, e nao do nome da tabela."""
        registos = [("platform.kyc_check", "retida", "branqueamento_sem_parecer", 0),
                    ("platform.fraud_signals", "retida", "branqueamento_sem_parecer", 0),
                    ("platform.onboarding_case", "recusada", "sem_caminho", 0)]
        d = montar(A, D0, registos, copias_expiram_em_dias=35, anos_fiscais=None)
        por_tabela = {x["tabela"]: x["fundamento"] for x in d["retidas"] if "tabela" in x}
        self.assertEqual(por_tabela["platform.kyc_check"], FUNDAMENTO_BRANQUEAMENTO)
        self.assertEqual(por_tabela["platform.fraud_signals"], FUNDAMENTO_BRANQUEAMENTO)
        self.assertNotEqual(por_tabela["platform.onboarding_case"], FUNDAMENTO_BRANQUEAMENTO)
        # Q3b = A (2026-11-22): o caso fica `sem_caminho`, e o fundamento nomeia as tres FK.
        self.assertEqual(por_tabela["platform.onboarding_case"], FUNDAMENTO_CASO_DE_ONBOARDING)
        for fk in ("kyc_check", "screening_decision", "review_case"):
            self.assertIn(fk, FUNDAMENTO_CASO_DE_ONBOARDING)
        # KAM-248 (decisao do fundador de 2026-12-09, P4 = A): o OTP e o guia saem pela purga.
        for fk in ("onboarding_otp", "onboarding_guia"):
            self.assertNotIn(fk, FUNDAMENTO_CASO_DE_ONBOARDING)
        self.assertIn("branqueamento", FUNDAMENTO_BRANQUEAMENTO)
        self.assertIn("parecer", FUNDAMENTO_BRANQUEAMENTO)

    def test_nao_afirma_o_apagamento_das_copias(self) -> None:
        d = self.doc()
        self.assertFalse(d["copias_de_seguranca"]["apagamento_afirmado"])
        self.assertEqual(d["copias_de_seguranca"]["podem_conter_dados_ate"],
                         (D0 + timedelta(days=35)).isoformat())
        texto = json.dumps(d).lower()
        for promessa in ("backups apagados", "copias apagadas", "cópias apagadas"):
            self.assertNotIn(promessa, texto)

    def test_o_ciclo_das_copias_e_o_do_repositorio(self) -> None:
        """Os 35 dias que os ensaios passam sao os do `infra/backup/cobertura.yaml`."""
        self.assertEqual(_retencao_das_copias(), 35)
        with self.assertRaises(ValueError):
            self.doc(dias=0)

    def test_emite_depois_da_purga_entrega_e_repete_o_mesmo(self) -> None:
        base = BaseFalsa({A: ate_a_purga()})
        abrir = lambda: Ligacao(base)  # noqa: E731
        with self.assertRaises(FaseForaDeOrdem):
            emitir_certificado(abrir, A, D0, chave=CHAVE, kid="k1", copias_expiram_em_dias=35,
                               entregar=lambda *_: True)
        purgar(abrir, A, D0 + timedelta(days=31))
        entregues: list[bytes] = []
        falha = emitir_certificado(abrir, A, D0 + timedelta(days=31), chave=CHAVE, kid="k1",
                                   copias_expiram_em_dias=35, entregar=lambda *_: False)
        self.assertEqual(base.fases[A]["certificado"].estado, "em_curso")
        r = emitir_certificado(abrir, A, D0 + timedelta(days=32), chave=CHAVE, kid="k1",
                               copias_expiram_em_dias=35,
                               entregar=lambda t, corpo: (entregues.append(corpo), True)[1])
        self.assertEqual(r["sha256"], falha["sha256"], "a mesma emissao, entregue depois")
        self.assertEqual(base.fases[A]["certificado"].estado, "concluida")
        cert = json.loads(entregues[0])
        self.assertTrue(verificar_certificado(cert, CHAVE))
        self.assertIn({"tabela": "platform.conversations", "linhas": 2}, cert["apagadas"])
        # O que fica fora da base declara-se, com fundamento (achado 6).
        escopos = {x.get("escopo") for x in cert["retidas"]}
        self.assertTrue({"sto", "chatwoot", "traces", "caches", "fornecedores_llm_stt"} <= escopos)
        # O canal do titular sai depois da entrega, e fica no purge_log (achado 4).
        self.assertTrue(any("DELETE FROM platform.owner_contacts" in s for s, _ in base.instrucoes))
        self.assertLessEqual({"platform.owner_contacts", "platform.owner_phone_changes"}, {p[2] for p in base.purge_log if p[5] == "ok"})
        # Concluido, repetir devolve o que foi emitido sem entregar outra vez.
        self.assertTrue(emitir_certificado(abrir, A, D0 + timedelta(days=33), chave=CHAVE, kid="k1",
                                           copias_expiram_em_dias=35, entregar=None)["entregue"])  # type: ignore[arg-type]

    def test_depois_de_uma_falha_o_certificado_soma_as_duas_execucoes(self) -> None:
        """Achado 7: com so a ultima execucao, o que a primeira apagou aparecia a zero."""
        base = BaseFalsa({A: ate_a_purga()})
        abrir = lambda: Ligacao(base)  # noqa: E731
        base.falhar_em = "platform.channel_quality_log"
        purgar(abrir, A, D0 + timedelta(days=31))
        self.assertEqual(base.fases[A]["purga"].estado, "falhada")
        purgar(abrir, A, D0 + timedelta(days=32))
        # As duas corridas, e as duas execucoes das unidades de fora (KAM-332) uma so vez.
        self.assertEqual(len(base.fases[A]["purga"].resultado["execucoes"]), 4)
        entregues: list[bytes] = []
        emitir_certificado(abrir, A, D0 + timedelta(days=32), chave=CHAVE, kid="k1",
                           copias_expiram_em_dias=35,
                           entregar=lambda t, corpo: (entregues.append(corpo), True)[1])
        cert = json.loads(entregues[0])
        # As conversas sairam nas duas corridas (2 + 2 no duplo), e somam-se.
        self.assertIn({"tabela": "platform.conversations", "linhas": 4}, cert["apagadas"])
        self.assertNotIn("platform.channel_quality_log", {x.get("tabela") for x in cert["retidas"]},
                         "uma tabela que saiu numa execucao nao fica retida pela que falhou")

    def test_a_assinatura_nao_sobrevive_a_uma_alteracao(self) -> None:
        cert = assinar(self.doc(), CHAVE, "k1")
        self.assertTrue(verificar_certificado(cert, CHAVE))
        self.assertFalse(verificar_certificado(cert, b"z" * 32))
        cert["apagadas"][0]["linhas"] = 99
        self.assertFalse(verificar_certificado(cert, CHAVE))
        with self.assertRaises(ValueError):
            assinar(self.doc(), b"curta", "k1")



# ------------------------------------------------------------ KAM-210


def _sto_com_objectos(*conteudos: tuple[str, bytes]):
    """Um STO em memoria com objectos de cada tenant dado, como o KAM-011 os escreve."""
    from kamba_core.storage.chave import nova_chave
    from kamba_core.storage.port import Ctx, ObjectMeta

    sto = ArmazenamentoPorTenant(MotorEmMemoria())
    refs = []
    for tenant, corpo in conteudos:
        ctx = Ctx(tenant)
        refs.append(sto.put(ctx, nova_chave(ctx, "foto", D0), corpo,
                            ObjectMeta("image/jpeg", "foto", D0 + timedelta(days=400))))
    return sto, refs


class TestTelefonesNaExportacao(unittest.TestCase):
    """KAM-233 (Q2 = B, Q2b = A): a colecao `telefones`, pela chave da fase `pendentes`."""

    def test_os_telefones_saem_numa_coleccao_e_o_objecto_nao_entra_nos_objectos(self) -> None:
        from kamba_core.storage.port import Ctx

        sto = ArmazenamentoPorTenant(MotorEmMemoria())
        base = BaseFalsa({A: com_telefones(sto, A, fases(pendentes="concluida"))})
        r = exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))
        self.assertEqual(r["manifesto"]["coleccoes"]["telefones"], 1)
        pacote = b"".join(sto.get(Ctx(A), r["ref"]))
        with zipfile.ZipFile(io.BytesIO(pacote)) as z:
            nomes = z.namelist()
            self.assertEqual(json.loads(z.read("telefones.json"))["linhas"], TELEFONES_DE_ENSAIO)
            self.assertIn("+244999000111", z.read("telefones.csv").decode("utf-8"))
        # O objecto do lote e da classe `dsar`, como o pacote: nao vai para `objectos/`.
        self.assertFalse(any(n.startswith("objectos/") and "/dsar/" in n for n in nomes))

    def test_sem_a_chave_dos_telefones_a_exportacao_recusa(self) -> None:
        base = BaseFalsa({A: fases(pendentes="concluida")})
        sto = ArmazenamentoPorTenant(MotorEmMemoria())
        with self.assertRaisesRegex(FaseForaDeOrdem, "telefones"):
            exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))
        self.assertEqual(base.fases[A]["exportacao"].estado, "pendente")

    def test_recusa_o_documento_de_outro_tenant_e_a_linha_com_campo_a_mais(self) -> None:
        for nome, documento in (
            ("outro tenant", {"coleccao": "telefones", "tenant_id": B, "linhas": TELEFONES_DE_ENSAIO}),
            ("campo a mais", {"coleccao": "telefones", "tenant_id": A,
                              "linhas": [{**TELEFONES_DE_ENSAIO[0], "bsuid": "x"}]}),
            ("outra coleccao", {"coleccao": "clientes", "tenant_id": A, "linhas": []}),
        ):
            with self.subTest(nome=nome):
                sto = ArmazenamentoPorTenant(MotorEmMemoria())
                base = BaseFalsa({A: com_telefones(sto, A, fases(pendentes="concluida"), documento=documento)})
                with self.assertRaises(FaseForaDeOrdem):
                    exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))

    def test_a_chave_de_outro_tenant_e_recusada_pela_guarda(self) -> None:
        sto = ArmazenamentoPorTenant(MotorEmMemoria())
        de_b = com_telefones(sto, B, fases(pendentes="concluida"))
        de_a = fases(pendentes="concluida")
        de_a["pendentes"] = LinhaDaFase("pendentes", "concluida", de_a["pendentes"].prazo_at,
                                        de_b["pendentes"].resultado)
        base = BaseFalsa({A: de_a})
        with self.assertRaises(Exception):
            exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))
        self.assertEqual(base.fases[A]["exportacao"].estado, "pendente")

    def test_o_objecto_dos_telefones_e_purgado_com_o_pacote(self) -> None:
        from kamba_core.storage.port import Ctx

        sto = ArmazenamentoPorTenant(MotorEmMemoria())
        f = com_telefones(sto, A, fases(pendentes="concluida"))
        base = BaseFalsa({A: f})
        exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))
        self.assertEqual(len(sto.list(Ctx(A), f"t/{A}/dsar/")), 2, "o objecto dos telefones e o pacote")
        for fase in ("canal", "revogacao"):
            base.fases[A][fase] = LinhaDaFase(fase, "concluida", base.fases[A][fase].prazo_at, {})
        purgar(lambda: Ligacao(base), A, D0 + timedelta(days=31), apagar_contactos=lambda t: 0, armazenamento=sto)
        self.assertEqual(sto.list(Ctx(A), f"t/{A}/"), [], "nada do tenant fica no STO")


class TestExportacaoComBytes(unittest.TestCase):
    """Criterio 4 do KAM-210: os bytes dos ficheiros do STO, e nao so a lista."""

    def test_o_pacote_leva_os_bytes_de_cada_objecto_com_o_sha256_no_manifesto(self) -> None:
        sto, refs = _sto_com_objectos((A, b"foto-de-a"), (B, b"foto-de-b"))
        base = BaseFalsa({A: com_telefones(sto, A, fases(pendentes="concluida"))})
        r = exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))
        self.assertEqual(r["manifesto"]["versao"], "1.18.0")
        from kamba_core.storage.port import Ctx

        pacote = b"".join(sto.get(Ctx(A), r["ref"]))
        with zipfile.ZipFile(io.BytesIO(pacote)) as z:
            self.assertEqual(z.read(f"objectos/{refs[0].key}"), b"foto-de-a")
            self.assertFalse(any("foto-de-b" in n or str(refs[1].key) in n for n in z.namelist()),
                             "nada do tenant B no pacote de A")
        nomes = {f["nome"]: f["sha256"] for f in r["manifesto"]["ficheiros"]}
        self.assertEqual(nomes[f"objectos/{refs[0].key}"], hashlib.sha256(b"foto-de-a").hexdigest())

    def test_acima_do_tecto_os_bytes_ficam_de_fora_e_o_manifesto_di_lo(self) -> None:
        from kamba_core.offboarding import exportacao as modulo

        sto, _ = _sto_com_objectos((A, b"x" * 64))
        base = BaseFalsa({A: com_telefones(sto, A, fases(pendentes="concluida"))})
        antes = modulo.TECTO_DOS_BYTES
        modulo.TECTO_DOS_BYTES = 10
        try:
            r = exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))
        finally:
            modulo.TECTO_DOS_BYTES = antes
        self.assertIn({"coleccao": "objectos", "razao": modulo.RAZAO_ACIMA_DO_TECTO},
                      r["manifesto"]["indisponiveis"])
        self.assertFalse(any(f["nome"].startswith("objectos/") for f in r["manifesto"]["ficheiros"]))
        self.assertEqual(r["manifesto"]["coleccoes"]["ficheiros"], 1, "a lista continua la")


class TestPurgaDoSto(unittest.TestCase):
    """Criterio 5 do KAM-210: os objectos do STO saem, cada eliminacao no `purge_log`."""

    def test_apaga_os_objectos_do_tenant_e_so_os_dele_e_regista_a_contagem(self) -> None:
        from kamba_core.offboarding.purga import UNIDADE_DO_STO
        from kamba_core.storage.port import Ctx

        sto, _ = _sto_com_objectos((A, b"1"), (A, b"2"), (A, b"3"), (B, b"b"))
        base = BaseFalsa({A: ate_a_purga()})
        r = purgar(lambda: Ligacao(base), A, D0 + timedelta(days=31), armazenamento=sto)
        self.assertEqual(sto.list(Ctx(A), f"t/{A}/"), [])
        self.assertEqual(len(sto.list(Ctx(B), f"t/{B}/")), 1, "o tenant B fica intacto")
        linhas = [p for p in base.purge_log if p[2] == UNIDADE_DO_STO]
        self.assertEqual([(p[5], p[7], p[8]) for p in linhas], [("ok", 0, 3)])
        self.assertEqual(r["apagadas"][UNIDADE_DO_STO], 3)
        self.assertEqual(base.fases[A]["purga"].estado, "concluida")

    def test_mais_objectos_do_que_o_limite_por_omissao_saem_todos(self) -> None:
        """Achado 1: com o lote a 500, um tenant de 501 objectos nunca se purgava."""
        from kamba_core.storage.port import Ctx

        sto, _ = _sto_com_objectos(*((A, bytes([i % 256])) for i in range(1001)))
        base = BaseFalsa({A: ate_a_purga()})
        purgar(lambda: Ligacao(base), A, D0 + timedelta(days=31), armazenamento=sto)
        self.assertEqual(sto.list(Ctx(A), f"t/{A}/"), [])
        self.assertEqual(base.fases[A]["purga"].estado, "concluida")

    def test_acima_do_lote_a_unidade_falha_e_nada_sai(self) -> None:
        from kamba_core.offboarding import purga as modulo
        from kamba_core.offboarding.purga import UNIDADE_DO_STO
        from kamba_core.storage.port import Ctx

        sto, _ = _sto_com_objectos((A, b"1"), (A, b"2"), (A, b"3"))
        base = BaseFalsa({A: ate_a_purga()})
        antes = modulo.LOTE_DO_STO
        modulo.LOTE_DO_STO = 2
        try:
            purgar(lambda: Ligacao(base), A, D0 + timedelta(days=31), armazenamento=sto)
        finally:
            modulo.LOTE_DO_STO = antes
        self.assertEqual(len(sto.list(Ctx(A), f"t/{A}/")), 3)
        self.assertEqual([(p[5], p[8]) for p in base.purge_log if p[2] == UNIDADE_DO_STO], [("falhou", 0)])
        self.assertEqual(base.fases[A]["purga"].estado, "falhada")

    def test_o_que_saiu_antes_de_uma_falha_fica_no_purge_log(self) -> None:
        """Achado 4: a linha `falhou` nao pode contar objectos, e os ja apagados sumiam."""
        from kamba_core.offboarding.purga import UNIDADE_DO_STO

        sto, _ = _sto_com_objectos((A, b"1"), (A, b"2"), (A, b"3"))
        apagar = sto.delete
        feitos = []

        def delete(ctx, ref):
            if len(feitos) == 2:
                raise RuntimeError("o STO caiu a meio")
            apagar(ctx, ref)
            feitos.append(ref)

        sto.delete = delete  # type: ignore[method-assign]
        base = BaseFalsa({A: ate_a_purga()})
        purgar(lambda: Ligacao(base), A, D0 + timedelta(days=31), armazenamento=sto)
        self.assertEqual([(p[5], p[8]) for p in base.purge_log if p[2] == UNIDADE_DO_STO],
                         [("ok", 2), ("falhou", 0)])
        self.assertEqual(base.fases[A]["purga"].estado, "falhada")

    def test_um_hold_aplicado_antes_do_sto_retem_os_objectos(self) -> None:
        from kamba_core.offboarding.purga import UNIDADE_DO_STO
        from kamba_core.storage.port import Ctx

        sto, _ = _sto_com_objectos((A, b"1"))
        base = BaseFalsa({A: ate_a_purga()})
        base.hold_a_meio_em = CAMINHOS_DO_ENCERRAMENTO[-1].tabela
        purgar(lambda: Ligacao(base), A, D0 + timedelta(days=31), armazenamento=sto)
        self.assertEqual(len(sto.list(Ctx(A), f"t/{A}/")), 1, "nada saiu do STO")
        self.assertIn((UNIDADE_DO_STO, "retida"), {(p[2], p[5]) for p in base.purge_log})
        self.assertEqual(base.fases[A]["purga"].estado, "suspensa_disputa")

    def test_o_certificado_diz_os_objectos_apagados_e_deixa_de_reter_o_sto(self) -> None:
        sto, _ = _sto_com_objectos((A, b"1"), (A, b"2"))
        base = BaseFalsa({A: ate_a_purga()})
        abrir = lambda: Ligacao(base)  # noqa: E731
        purgar(abrir, A, D0 + timedelta(days=31), armazenamento=sto)
        entregues: list[bytes] = []
        emitir_certificado(abrir, A, D0 + timedelta(days=31), chave=CHAVE, kid="k1",
                           copias_expiram_em_dias=35,
                           entregar=lambda t, corpo: (entregues.append(corpo), True)[1])
        cert = json.loads(entregues[0])
        self.assertEqual(cert["versao"], "1.3.0")
        self.assertIn({"escopo": "sto", "objectos": 2}, cert["apagadas"])
        escopos = {x.get("escopo") for x in cert["retidas"]}
        self.assertNotIn("sto", escopos)
        self.assertTrue({"chatwoot", "traces", "caches", "fornecedores_llm_stt"} <= escopos)
        self.assertNotIn("sto.objectos", {x.get("tabela") for x in cert["retidas"]})


class TestCicloDosDados(unittest.TestCase):
    """Criterio 1 do KAM-210, o lado Python: uma volta corre as fases listadas, cada uma no seu `try`."""

    def portas(self, sto=None, **kw):
        from kamba_core.offboarding import PortasDosDados

        return PortasDosDados(armazenamento=sto or ArmazenamentoPorTenant(MotorEmMemoria()),
                              chave_do_certificado=CHAVE, kid_do_certificado="k1",
                              copias_expiram_em_dias=35, **kw)

    def test_corre_o_que_a_listagem_traz_e_uma_fase_que_falha_nao_para_as_outras(self) -> None:
        from kamba_core.offboarding import correr_volta

        sto = ArmazenamentoPorTenant(MotorEmMemoria())
        base = BaseFalsa({A: com_telefones(sto, A, fases(pendentes="concluida")), B: fases()})
        base.por_correr = [(B, "purga"), (A, "exportacao"), (A, "verificacao")]
        r = correr_volta(lambda: Ligacao(base), lambda: Ligacao(base), self.portas(sto), D0 + timedelta(days=2))
        self.assertEqual(r.feitas, {"exportacao": 1})
        self.assertEqual(r.falhas, ["purga"], "a purga de B, sem revogacao, falha pelo nome")
        self.assertEqual(base.fases[A]["exportacao"].estado, "concluida")
        self.assertNotIn(A, repr(r))
        self.assertNotIn(B, repr(r))

    def test_o_certificado_fica_guardado_ate_o_dono_o_receber(self) -> None:
        """KAM-098: este processo assina e guarda; a `entrega` escreve-a o lote, e so depois sai o contacto."""
        from kamba_core.offboarding import correr_volta

        base = BaseFalsa({A: ate_a_purga()})
        abrir = lambda: Ligacao(base)  # noqa: E731
        purgar(abrir, A, D0 + timedelta(days=31))
        base.por_correr = [(A, "certificado")]
        volta = lambda dia: correr_volta(abrir, abrir, self.portas(), D0 + timedelta(days=dia))  # noqa: E731
        self.assertEqual(volta(31).falhas, [])
        c = base.fases[A]["certificado"]
        self.assertEqual((c.estado, c.resultado["entregue"]), ("em_curso", False))
        self.assertTrue(verificar_certificado(c.resultado["documento"], CHAVE))
        # Sem entrega, a volta seguinte nao escreve nada: nem na fase, nem no `audit_log`, que so cresce.
        base.instrucoes.clear()
        volta(32)
        self.assertFalse([s for s, _ in base.instrucoes if "audit_append" in s or s.lstrip().startswith("UPDATE")])
        self.assertFalse(any("owner_contacts" in s for s, _ in base.instrucoes), "o contacto fica ate a entrega")
        base.fases[A]["certificado"] = LinhaDaFase(
            "certificado", c.estado, c.prazo_at, {**c.resultado, "entrega": {"canal": "email", "at": "x"}})
        volta(33)
        d = base.fases[A]["certificado"]
        self.assertEqual((d.estado, d.resultado["entregue"]), ("concluida", True))
        self.assertEqual(d.resultado["documento"], c.resultado["documento"], "o entregue e o que fica")
        self.assertEqual(d.resultado["entrega"]["canal"], "email")
        self.assertTrue(any("DELETE FROM platform.owner_contacts" in s for s, _ in base.instrucoes))

    def test_a_purga_do_ciclo_leva_o_armazenamento(self) -> None:
        from kamba_core.offboarding import correr_volta
        from kamba_core.storage.port import Ctx

        sto, _ = _sto_com_objectos((A, b"1"))
        base = BaseFalsa({A: ate_a_purga()})
        base.por_correr = [(A, "purga")]
        r = correr_volta(lambda: Ligacao(base), lambda: Ligacao(base), self.portas(sto), D0 + timedelta(days=31))
        self.assertEqual(r.feitas, {"purga": 1})
        self.assertEqual(sto.list(Ctx(A), f"t/{A}/"), [])

    def test_a_listagem_so_traz_fases_dos_dados_de_um_pedido_vivo_e_nao_repete_falhadas(self) -> None:
        from kamba_core.offboarding.processo import SQL_FASES_POR_CORRER

        self.assertIn("v.estado = 'concluida'", SQL_FASES_POR_CORRER)
        self.assertIn("NOT (v.resultado ? 'cancelado_at')", SQL_FASES_POR_CORRER)
        self.assertIn("o.fase = 'exportacao' AND o.estado = 'pendente'", SQL_FASES_POR_CORRER)
        self.assertIn("o.fase = 'purga' AND o.estado IN ('pendente', 'em_curso') AND o.prazo_at <= %s",
                      SQL_FASES_POR_CORRER)
        self.assertNotIn("falhada", SQL_FASES_POR_CORRER)
        self.assertNotIn("suspensa_disputa", SQL_FASES_POR_CORRER)

    def test_a_listagem_que_falha_diz_se(self) -> None:
        from kamba_core.offboarding import correr_volta

        def abrir():
            raise RuntimeError("base em baixo")

        r = correr_volta(abrir, abrir, self.portas(), D0)
        self.assertEqual(r.falhas, ["listagem"])


# ------------------------------------------------------------ KAM-304


def _sto_com_fora_da_forma(*objectos: tuple[str, bytes]):
    """Um STO em memoria com objectos escritos **pelo motor**, ao lado da guarda.

    E a unica forma de pôr uma chave fora da forma canonica no armazenamento: a
    guarda recusa-a no `put`. Devolve a porta e o motor (este so para o ensaio
    confirmar o que ficou).
    """
    from kamba_core.storage.motor import MetaBruta

    motor = MotorEmMemoria()
    for chave, corpo in objectos:
        motor.put(chave, [corpo], MetaBruta("application/octet-stream", {}))
    return ArmazenamentoPorTenant(motor), motor


def _canonico(sto, tenant: str, corpo: bytes):
    from kamba_core.storage.chave import nova_chave
    from kamba_core.storage.port import Ctx, ObjectMeta

    ctx = Ctx(tenant)
    return sto.put(ctx, nova_chave(ctx, "foto", D0), corpo,
                   ObjectMeta("image/jpeg", "foto", D0 + timedelta(days=400)))


#: Chaves fora da forma canonica no prefixo de A: sem uuid, com o mes errado, a
#: mais segmentos, com maiusculas, e com os caracteres que a forma nao tem e a
#: credencial do painel nao impede (KAM-252): espaco, `%`, `+`, `~`, parenteses,
#: barra invertida e unicode — um `%2e%2e` incluido, que nao e um `..`.
FORA_DE_A = (f"t/{A}/solto.bin", f"t/{A}/foto/2026/13/x", f"t/{A}/foto/a/b/c/d/e", f"t/{A}/Foto/X.JPG",
             f"t/{A}/media_imagem/2026/12/com espaço+%2e%2e~(x)\\y")
FORA_DE_B = f"t/{B}/solto.bin"


class TestChavesForaDaForma(unittest.TestCase):
    """KAM-304: a purga apaga e a exportacao regista uma chave fora da forma canonica."""

    def test_a_purga_apaga_as_fora_da_forma_do_tenant_e_conta_as_a_parte(self) -> None:
        from kamba_core.offboarding.certificado import montar
        from kamba_core.offboarding.purga import UNIDADE_DO_STO, UNIDADE_DO_STO_FORA_DA_FORMA
        from kamba_core.storage.port import Ctx

        sto, motor = _sto_com_fora_da_forma(*((k, b"x") for k in FORA_DE_A), (FORA_DE_B, b"b"))
        _canonico(sto, A, b"1")
        _canonico(sto, B, b"2")
        base = BaseFalsa({A: ate_a_purga()})
        r = purgar(lambda: Ligacao(base), A, D0 + timedelta(days=31), armazenamento=sto)
        self.assertEqual(sto.list(Ctx(A), f"t/{A}/"), [], "o prefixo de A fica vazio")
        self.assertEqual(base.fases[A]["purga"].estado, "concluida")
        sto_linhas = sorted((p[2], p[5], p[8]) for p in base.purge_log if p[2].startswith("sto."))
        self.assertEqual(sto_linhas, [(UNIDADE_DO_STO, "ok", 1), (UNIDADE_DO_STO_FORA_DA_FORMA, "ok", 5)])
        self.assertEqual(r["apagadas"][UNIDADE_DO_STO_FORA_DA_FORMA], 5)
        # Adversarial: o tenant B fica intacto, o fora da forma dele incluido.
        self.assertEqual(sorted(i.chave for i in motor.list(f"t/{B}/", 100).itens)[-1], FORA_DE_B)
        self.assertEqual(len(motor.list(f"t/{B}/", 100).itens), 2)
        # O certificado conta os dois no escopo `sto`, e nao como tabela.
        cert = montar(A, D0, [(p[2], p[5], p[6], p[7] + p[8]) for p in base.purge_log],
                      copias_expiram_em_dias=35, anos_fiscais=None)
        self.assertIn({"escopo": "sto", "objectos": 6}, cert["apagadas"])
        self.assertNotIn(UNIDADE_DO_STO_FORA_DA_FORMA, {x.get("tabela") for x in cert["apagadas"]})

    def test_sem_fora_da_forma_a_purga_nao_escreve_a_unidade_deles(self) -> None:
        from kamba_core.offboarding.purga import UNIDADE_DO_STO_FORA_DA_FORMA

        sto, _ = _sto_com_objectos((A, b"1"))
        base = BaseFalsa({A: ate_a_purga()})
        purgar(lambda: Ligacao(base), A, D0 + timedelta(days=31), armazenamento=sto)
        self.assertNotIn(UNIDADE_DO_STO_FORA_DA_FORMA, {p[2] for p in base.purge_log})

    def test_uma_chave_que_a_via_estreita_recusa_falha_a_unidade_e_fica(self) -> None:
        from kamba_core.offboarding.purga import UNIDADE_DO_STO, UNIDADE_DO_STO_FORA_DA_FORMA

        recusada = f"t/{A}/z/../y"  # depois da outra, pela ordem da listagem
        sto, motor = _sto_com_fora_da_forma((f"t/{A}/solto.bin", b"x"), (recusada, b"y"))
        base = BaseFalsa({A: ate_a_purga()})
        purgar(lambda: Ligacao(base), A, D0 + timedelta(days=31), armazenamento=sto)
        self.assertEqual([i.chave for i in motor.list(f"t/{A}/", 100).itens], [recusada])
        self.assertEqual(base.fases[A]["purga"].estado, "falhada")
        sto_linhas = sorted((p[2], p[5], p[8]) for p in base.purge_log if p[2].startswith("sto."))
        # A que saiu fica contada; a canonica nao se escreve a zero numa unidade que falhou.
        self.assertEqual(sto_linhas, [(UNIDADE_DO_STO, "falhou", 0), (UNIDADE_DO_STO_FORA_DA_FORMA, "ok", 1)])

    def test_a_exportacao_regista_as_fora_da_forma_e_o_resto_do_pacote_sai(self) -> None:
        from kamba_core.offboarding.exportacao import RAZAO_FORA_DA_FORMA
        from kamba_core.storage.port import Ctx

        sto, _ = _sto_com_fora_da_forma(*((k, b"x") for k in FORA_DE_A), (FORA_DE_B, b"b"),
                                        (f"t/{A}/dsar/nao-e-pacote", b"d"))
        foto = _canonico(sto, A, b"foto-de-a")
        base = BaseFalsa({A: com_telefones(sto, A, fases(pendentes="concluida"))})
        r = exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))
        fora = sorted([*FORA_DE_A, f"t/{A}/dsar/nao-e-pacote"])
        self.assertEqual(
            [i for i in r["manifesto"]["indisponiveis"] if i["coleccao"].startswith("objectos/")],
            [{"coleccao": f"objectos/{k}", "razao": RAZAO_FORA_DA_FORMA} for k in fora])
        self.assertEqual(base.fases[A]["exportacao"].estado, "concluida")
        self.assertEqual(base.fases[A]["exportacao"].resultado["objectos_fora_da_forma"], 6)
        pacote = b"".join(sto.get(Ctx(A), r["ref"]))
        with zipfile.ZipFile(io.BytesIO(pacote)) as z:
            self.assertEqual(z.read(f"objectos/{foto.key}"), b"foto-de-a")
            listados = [f["chave"] for f in json.loads(z.read("ficheiros.json"))["linhas"]]
            self.assertTrue(set(fora) <= set(listados), "a chave e o tamanho vao na lista")
            self.assertFalse(any(n == f"objectos/{k}" for n in z.namelist() for k in fora))
            self.assertFalse(any(B in n for n in [*z.namelist(), *listados]), "nada de B no pacote de A")

    def test_a_guarda_continua_a_recusar_as_fora_da_forma_a_todos_os_outros(self) -> None:
        from kamba_core.storage.port import ChaveInvalidaError, Ctx

        sto, motor = _sto_com_fora_da_forma((FORA_DE_A[0], b"x"))
        ref = ObjectRef(FORA_DE_A[0], 1)
        for nome, chamar in (("delete", lambda: sto.delete(Ctx(A), ref)),
                             ("get", lambda: sto.get(Ctx(A), ref)),
                             ("head", lambda: sto.head(Ctx(A), ref)),
                             ("sign_url", lambda: sto.sign_url(Ctx(A), ref, ttl_seconds=60))):
            with self.subTest(operacao=nome), self.assertRaises(ChaveInvalidaError):
                chamar()
        self.assertEqual(motor.total, 1)

    def test_a_via_estreita_nao_sai_do_prefixo_do_tenant(self) -> None:
        from kamba_core.storage.guarda import apagar_fora_da_forma
        from kamba_core.storage.port import ChaveForaDoTenantError, ChaveInvalidaError, Ctx, MetaInvalidaError

        sto, motor = _sto_com_fora_da_forma((FORA_DE_B, b"b"), (f"t/{A}/x/../y", b"p"),
                                            (f"t/{A}//y", b"v"), (f"t/{A}/./y", b"d"))
        canonica = _canonico(sto, A, b"c")
        casos = (
            ("outro tenant", FORA_DE_B, ChaveForaDoTenantError),
            ("prefixo de A sem barra", f"t/{A}", ChaveForaDoTenantError),
            ("sem t/", f"{A}/solto", ChaveForaDoTenantError),
            ("ponto-ponto", f"t/{A}/x/../y", ChaveInvalidaError),
            ("segmento vazio", f"t/{A}//y", ChaveInvalidaError),
            ("ponto", f"t/{A}/./y", ChaveInvalidaError),
            ("canonica", str(canonica.key), ChaveInvalidaError),
            ("mudanca de linha", f"t/{A}/x\n", ChaveInvalidaError),
            ("nulo", f"t/{A}/x\x00y", ChaveInvalidaError),
            ("controlo C1", f"t/{A}/x\x85y", ChaveInvalidaError),
            ("ponto-ponto no fim", f"t/{A}/x/..", ChaveInvalidaError),
            # O SeaweedFS 4.48 le `\` como `/` (medido no `contrato.py`, KAM-304).
            ("ponto-ponto com barra invertida", "t/" + A + "/..\\..\\t\\" + B + "\\x", ChaveInvalidaError),
            ("barra no fim", f"t/{A}/x/", ChaveInvalidaError),
            ("comprida, com segmentos validos", f"t/{A}/" + "/".join(["a" * 200] * 5), ChaveInvalidaError),
            ("menos de 1024 caracteres e mais bytes", f"t/{A}/" + "ç" * 600, ChaveInvalidaError),
        )
        antes = motor.total
        for nome, chave, erro in casos:
            with self.subTest(caso=nome), self.assertRaises(erro):
                apagar_fora_da_forma(sto, Ctx(A), ObjectRef(chave, 1))
        self.assertEqual(motor.total, antes, "nada saiu")
        motor.put(f"t/{A}/solto", [b"s"], __import__("kamba_core.storage.motor", fromlist=["MetaBruta"])
                  .MetaBruta("application/octet-stream", {}))
        with self.assertRaises(MetaInvalidaError):
            apagar_fora_da_forma(motor, Ctx(A), ObjectRef(f"t/{A}/solto", 1))
        self.assertEqual(motor.total, antes + 1, "o motor nu nao serve de porta")

    def test_so_o_off_boarding_chama_a_via_estreita(self) -> None:
        """Todo o `.py` versionado fora dos ensaios (achado 6: libs e services nao bastavam)."""
        import subprocess

        raiz = Path(__file__).resolve().parents[3]
        versionados = subprocess.run(["git", "ls-files", "*.py"], cwd=raiz, capture_output=True,
                                     text=True, check=True).stdout.split()
        self.assertGreater(len(versionados), 100, "o git ls-files tem de ver o repositorio")
        chamadores = sorted(
            f for f in versionados
            if not {"tests", "tests_bd"} & set(Path(f).parts)
            and "apagar_fora_da_forma" in (raiz / f).read_text(encoding="utf-8", errors="replace")
        )
        self.assertEqual(chamadores, ["libs/py-core/src/kamba_core/offboarding/purga.py",
                                      "libs/py-core/src/kamba_core/storage/guarda.py"])

    def test_os_bytes_de_uma_fora_da_forma_nao_contam_para_o_tecto(self) -> None:
        """Achado 5 da revisao: so os legiveis contam, e uma fora da forma grande nao os tira."""
        from kamba_core.offboarding import exportacao as modulo

        sto, _ = _sto_com_fora_da_forma((FORA_DE_A[0], b"x" * 1000))
        foto = _canonico(sto, A, b"foto")
        base = BaseFalsa({A: com_telefones(sto, A, fases(pendentes="concluida"))})
        antes = modulo.TECTO_DOS_BYTES
        modulo.TECTO_DOS_BYTES = 100
        try:
            r = exportar(lambda: Ligacao(base), lambda: Ligacao(base), A, sto, D0 + timedelta(days=2))
        finally:
            modulo.TECTO_DOS_BYTES = antes
        self.assertNotIn("objectos", {i["coleccao"] for i in r["manifesto"]["indisponiveis"]})
        self.assertIn(f"objectos/{foto.key}", {f["nome"] for f in r["manifesto"]["ficheiros"]})


if __name__ == "__main__":
    unittest.main()
