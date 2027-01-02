"""As mensalidades e os custos na pagina dos gestores: os valores da consola, e as mesmas pessoas (KAM-657, revisao `0233`).

As regras sao as da consola, e ensaiam-se no `test_uma_pessoa_cobra_a_mensalidade.py` e no `test_uma_pessoa_ve_o_custo_das_lojas.py`.
Aqui, o que a pagina acrescenta: as linhas que arruma, a assinatura, e o que se le na pagina ao lado do que se le na consola.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import datetime
import html
import json
import re
import subprocess
import threading
import time
from pathlib import Path

import bootstrap
import ligacao
import pg8000.dbapi
from tests.assinar import NaPagina, so_as_sementes
from tests.base import VIOLACAO_DE_CHECK, alembic_ok, sqlstate
from tests.portao import bg, na_consola
from tests_pagamentos import test_uma_pessoa_cobra_a_mensalidade as mensalidade
from tests_pagamentos import test_uma_pessoa_ve_o_custo_das_lojas as custos
from tests_pagamentos.test_subscricao_e_billing import PRECO, iban_de_ensaio

RAIZ = Path(__file__).resolve().parents[2]
[REVISAO] = (RAIZ / "db" / "migrations" / "versions").glob("*_mensalidades_na_pagina.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
MOTIVO = mensalidade.MOTIVO
#: As funcoes verdadeiras da pagina, com as linhas que a base deu. So precisa do `node`, e falha sem ele.
DESENHAR = """
import { paginaDasMensalidades, paginaDosCustos } from "./src/gestao/contas.ts";
let dito = ""; for await (const p of process.stdin) dito += p;
const { qual, linhas } = JSON.parse(dito);
process.stdout.write((qual === "custos" ? paginaDosCustos : paginaDasMensalidades)("n", "ana", linhas));
"""


def na_folha(qual: str, linhas: list[dict]) -> str:
    """O texto que uma pessoa le na pagina, sem marcas."""
    feito = subprocess.run(["node", "--input-type=module", "-e", DESENHAR], input=json.dumps({"qual": qual, "linhas": linhas}),
                           capture_output=True, text=True, encoding="utf-8", cwd=RAIZ / "services" / "onboarding-web", timeout=60, check=False)
    if feito.returncode:
        raise AssertionError(feito.stderr)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<style.*?</style>", "", feito.stdout, flags=re.S)))).replace("\u00a0", " ")


class TestAsMensalidadesNaPagina(NaPagina, so_as_sementes(mensalidade.TestODonoDizQueTransferiu)):
    def linhas(self) -> list[dict]:
        self.semente.execute("SELECT platform.gestao_com_vista('mensalidades')")
        return self.semente.fetchone()[0]

    def do_mes(self, cobranca: str, resposta: str = "aprovar-mes", pessoa: str = "ana", **mais: object) -> str:
        if resposta == "aprovar-mes":
            mais = {"valor_visto_minor": PRECO, **mais}
        return self.na_pagina("mensalidades", cobranca, resposta, pessoa=pessoa, **mais)

    def por_avisar(self, ciclo: str, passo: str) -> str:
        self.semente.execute(
            "INSERT INTO platform.billing_dunning_steps (tenant_id, billing_cycle_id, passo, executado_at, resultado, canal, config_versao) "
            "VALUES (%s, %s, %s, now(), 'notificado', 'ops', 'v1') RETURNING id::text", (self.tenant, ciclo, passo))
        return self.semente.fetchone()[0]

    def propor_conta(self) -> str:
        self.assertEqual(na_consola("ana", "propor-conta", "Banco de ensaio", "KAMBA de ensaio", iban_de_ensaio())[0], 0)
        [conta] = [l["id"] for l in self.linhas() if l["tipo"] == "conta"]
        return conta

    def test_duas_pessoas_e_cada_uma_com_o_valor_que_viu(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        self.assertEqual(self.do_mes(cobranca, valor_visto_minor=PRECO - 1), "mensalidade_valor_nao_bate")
        self.assertEqual(self.do_mes(cobranca), "mensalidade_falta_outra")
        self.assertEqual(self.do_mes(cobranca), "mensalidade_mesma_pessoa")
        # A consola conta a mesma pessoa uma vez so, e uma em cada sitio fazem duas.
        self.assertEqual(na_consola("ana", f"aprovar-mes {cobranca}", "10000", MOTIVO)[0], 1)
        self.assertEqual(na_consola("rui", f"aprovar-mes {cobranca}", "10000", MOTIVO)[0], 0)
        [mes] = [l for l in self.linhas() if l["id"] == cobranca]
        self.assertEqual(mes["aprovou"], ["ana", "rui"])
        self.assertEqual(self.estado_da_cobranca(cobranca), "emitida", "quem da o mes por pago e o servico de pagamentos")
        self.assertEqual(mensalidade.ComMensalidade.rasto(self, "billing_ops_approvals"),
                         [("staff", quem, "payment.manual_confirm", cobranca) for quem in ("ana", "rui")])

    def test_quem_leu_antes_da_primeira_aprovacao_le_outra_vez(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        # Com tudo o que envelhece: a declaracao e a paragem tambem tem idade.
        self.declarar(cobranca)
        self.semente.execute("UPDATE platform.subscriptions SET assistente_parado_em = now() WHERE tenant_id = %s", (self.tenant,))
        antes = self.pedido("mensalidades", cobranca, "aprovar-mes", pessoa="rui", valor_visto_minor=PRECO)
        time.sleep(1.1)
        self.assertEqual(json.loads(self.pedido("mensalidades", cobranca, "aprovar-mes"))["vista"], json.loads(antes)["vista"], "o tempo nao muda o que se leu")
        self.assertEqual(self.do_mes(cobranca), "mensalidade_falta_outra")
        self.assertEqual(self.decide(*self.chave.assinar(antes)), "caso_mudou")
        self.assertEqual(self.do_mes(cobranca, pessoa="rui"), "mensalidade_paga")

    def test_duas_aprovacoes_ao_mesmo_tempo_a_segunda_le_outra_vez(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        pedido = self.pedido("mensalidades", cobranca, "aprovar-mes", pessoa="rui", valor_visto_minor=PRECO)
        primeira = ligacao.ligar("admin")
        self.addCleanup(primeira.close)
        c = primeira.cursor()
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
        c.execute("SELECT platform.mensalidade_aprovar(%s, %s, %s, %s, 'ana')", (self.tenant, cobranca, PRECO, MOTIVO))
        self.assertEqual(c.fetchone()[0], "mensalidade_falta_outra")
        dito: list[str] = []
        segunda = threading.Thread(target=lambda: dito.append(self.decide(*self.chave.assinar(pedido))))
        segunda.start()
        for _ in range(100):
            self.semente.execute("SELECT count(*) FROM pg_stat_activity WHERE usename = %s AND wait_event_type = 'Lock'", (bootstrap.PAPEL_DO_PORTEIRO,))
            if self.semente.fetchone()[0]:
                break
            time.sleep(0.05)
        else:
            self.fail("a segunda nao esperou pela primeira")
        primeira.commit()
        segunda.join(20)
        self.assertEqual(dito, ["caso_mudou"])

    def test_o_dono_diz_que_transferiu_e_ninguem_encontra(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        self.assertEqual(self.do_mes(cobranca, "nao-encontrada"), "mensalidade_sem_declaracao")
        calado = self.pedido("mensalidades", cobranca, "aprovar-mes", valor_visto_minor=PRECO)
        self.declarar(cobranca)
        self.assertEqual(self.decide(*self.chave.assinar(calado)), "caso_mudou", "o que o dono disse muda o que se leu")
        [mes] = [l for l in self.linhas() if l["id"] == cobranca]
        self.assertEqual(mes["declarou"], {"referencia": "FT-2027/001", "segura": True, "recusou": None})
        self.assertEqual(self.do_mes(cobranca, "nao-encontrada", motivo=self.PROCUREI), "mensalidade_nao_encontrada")
        self.assertEqual(self.declaracoes(), [("FT-2027/001", True, "ana", self.PROCUREI)])
        self.assertEqual(self.do_mes(cobranca), "mensalidade_falta_outra", "se o dinheiro aparecer, aprova-se na mesma")

    def test_avisar_fecha_os_avisos_do_mes_ou_o_valor_novo_da_loja(self) -> None:
        ciclo = self.abrir()
        cobranca = self.cobranca_do_ciclo(ciclo)
        self.assertEqual(self.do_mes(cobranca, "avisado", verificado=False), "mensalidade_aviso_desconhecido")
        passos = [self.por_avisar(ciclo, p) for p in ("pedido", "lembrete")]
        # Dois passos do mesmo mes dizem-se na mesma conversa.
        self.assertEqual(self.do_mes(cobranca, "avisado", verificado=False), "mensalidade_avisado")
        self.semente.execute("SELECT id::text, entregue_por FROM platform.billing_dunning_steps WHERE billing_cycle_id = %s", (ciclo,))
        self.assertEqual(sorted(tuple(l) for l in self.semente.fetchall()), sorted((p, "ana") for p in passos))
        self.assertEqual(self.na_pagina("mensalidades", self.tenant, "avisado"), "mensalidade_aviso_desconhecido")
        self.assertEqual(na_consola("ana", f"acordo {self.tenant} 3000", "13000", "acordo de ensaio com a loja", "sim")[0], 0)
        self.assertEqual(self.na_pagina("mensalidades", self.tenant, "avisado", verificado=False), "mensalidade_avisado")
        self.semente.execute("SELECT avisado_valor_minor FROM platform.subscriptions WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.semente.fetchone()[0], PRECO + 300_000)

    def test_numa_loja_ou_na_conta_nao_se_aprova_nada(self) -> None:
        self.abrir()
        conta = self.propor_conta()
        self.assertEqual(self.do_mes(self.tenant), "mensalidade_desconhecida")
        self.assertEqual(self.do_mes(self.tenant, "nao-encontrada"), "mensalidade_sem_declaracao")
        # A conta le-se, e nenhuma resposta daqui lhe toca.
        for resposta, dito in (("aprovar-mes", "mensalidade_desconhecida"), ("nao-encontrada", "mensalidade_sem_declaracao"),
                               ("avisado", "mensalidade_aviso_desconhecido")):
            with self.subTest(resposta=resposta):
                self.assertEqual(self.do_mes(conta, resposta), dito)
        self.semente.execute("SELECT count(*) FROM platform.billing_account_changes WHERE confirmada_por IS NULL")
        self.assertEqual(self.semente.fetchone()[0], 1)
        self.assertEqual(mensalidade.ComMensalidade.rasto(self, "billing_ops_approvals"), [])

    def test_sem_conferir_nao_se_aprova(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        for resposta in ("aprovar-mes", "nao-encontrada"):
            with self.subTest(resposta=resposta), self.assertRaises(pg8000.dbapi.Error) as erro:
                self.do_mes(cobranca, resposta, verificado=False)
            self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)

    def test_a_pagina_diz_o_que_a_consola_diz(self) -> None:
        ciclo = self.abrir()
        cobranca = self.cobranca_do_ciclo(ciclo)
        self.declarar(cobranca)
        self.por_avisar(ciclo, "pedido")
        self.assertEqual(na_consola("ana", f"acordo {self.tenant} 3000", "13000", "acordo de ensaio com a loja", "sim")[0], 0)
        conta = self.propor_conta()
        linhas = self.linhas()
        for lista, tipo in (("lojas", "loja"), ("conta", "conta")):
            self.semente.execute("SELECT jsonb_array_length(platform.mensalidades_ler() -> %s)", (lista,))
            self.assertEqual(len([l for l in linhas if l["tipo"] == tipo]), self.semente.fetchone()[0], "nenhuma loja fica por mostrar")
        # Sem identificadores, e com os passos que falta dizer.
        [mes] = [l for l in linhas if l["id"] == cobranca]
        chaves = json.loads((RAIZ / "db" / "tests" / "chaves_da_gestao.json").read_text(encoding="utf-8"))["mensalidades"]
        self.assertEqual(sorted(k for k in mes if k != "vista"), chaves)
        self.assertEqual([a["passo"] for a in mes["avisos"]], ["pedido"])

        dela = [l for l in linhas if l.get("loja") == self.tenant or l["id"] == conta]
        folha, consola = na_folha("mensalidades", dela), na_consola("ana", "mensalidades")[1]
        da_consola = consola.split(f"loja {self.tenant} ", 1)[1].split("\nloja ")[0]
        for valor in ("10 000 Kz", "13 000 Kz", "3 000 Kz", "FT-2027/001", "acordo de ensaio com a loja"):
            with self.subTest(valor=valor):
                self.assertIn(valor, da_consola)
                self.assertIn(valor, folha)
        proximo = re.search(r"proximo mes: (\d{4})-(\d\d)-(\d\d)", da_consola)
        self.assertIn("Próximo mês, a {2}/{1}/{0}: 13 000 Kz".format(*proximo.groups()), folha)
        [fim] = re.findall(r"IBAN que acaba em (\d{4})", consola)
        self.assertIn(f"acaba em {fim} Proposta por ana", folha)
        self.assertNotRegex(json.dumps(linhas), r"AO\d{10}", "o IBAN inteiro nao sai da base")

    def test_os_estados_sao_os_da_base_e_o_fim_e_o_que_o_dono_le(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        self.semente.execute("UPDATE platform.payment_charges SET criado_at = criado_at - interval '2 days' WHERE tenant_id = %s", (self.tenant,))
        self.semente.execute("UPDATE platform.subscriptions SET estado = 'em_atraso', assistente_parado_em = now() - interval '3 hours' WHERE tenant_id = %s", (self.tenant,))
        self.semente.execute("SELECT l, l -> 'cobrancas' -> 0 FROM jsonb_array_elements(platform.mensalidades_ler() -> 'lojas') l WHERE l ->> 'loja' = %s", (self.tenant,))
        loja, dela = self.semente.fetchone()
        linhas = {l["tipo"]: l for l in self.linhas() if l.get("loja") == self.tenant}
        for linha in linhas.values():
            self.assertEqual((linha["estado"], linha["parada"]), ("em_atraso", True))
            self.assertAlmostEqual(linha["idades"]["parada"], loja["parada"], delta=5)
        self.assertGreaterEqual(loja["parada"], 10_800)
        mes = linhas["mes"]
        self.assertEqual((mes["id"], mes["inicio"]), (cobranca, dela["inicio"]))
        self.assertAlmostEqual(mes["segundos"], dela["segundos"], delta=5)
        self.assertGreaterEqual(mes["segundos"], 172_800)
        self.semente.execute("SELECT (upper(periodo) - 1)::text FROM platform.billing_cycles WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(mes["fim"], self.semente.fetchone()[0])
        self.assertIsNone(linhas["loja"]["segundos"])

    def test_a_descida_repoe_as_funcoes_e_as_listas(self) -> None:
        self.semente.execute("SELECT platform.gestao_leitura_abrir('ana', 'custos', repeat('0', 32))")
        self.addCleanup(self.semente.execute, "DELETE FROM platform.gestao_leituras WHERE pessoa = 'ana'")
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.semente.execute(
            "SELECT strpos(string_agg(pg_get_functiondef(p.oid), ''), 'mensalidade'), strpos(string_agg(pg_get_functiondef(p.oid), ''), 'idades'), "
            "to_regproc('platform.gestao_custos') IS NULL AND to_regproc('platform.gestao_mensalidades') IS NULL "
            "FROM pg_proc p WHERE p.proname IN ('gestao_decidir', 'gestao_com_vista')")
        self.assertEqual(tuple(self.semente.fetchone()), (0, 0, True))
        self.semente.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'gestao_leituras_lista_ck'")
        definicao = self.semente.fetchone()[0]
        self.assertEqual(("custos" in definicao, "documentos" in definicao), (False, True))


class TestOsCustosNaPagina(so_as_sementes(custos.TestOCustoDeCadaLoja)):
    def test_cada_valor_e_o_da_consola(self) -> None:
        meio, outra = custos.as_12(custos.MES + datetime.timedelta(days=14)), self.criar_tenant()
        self.abrir(inicio=custos.MES.isoformat(), fim=custos.ESTE.isoformat())
        # Valores que arredondam: 0,000935 USD a 981 Kz sao 91,7235 centimos, e 0,0005 sao 49,05.
        for loja, usd in ((self.tenant, "0.000935"), (self.tenant, "1.2345"), (outra, "0.0005"), (outra, None)):
            self.chamada(loja, usd, meio)
        self.imagem(self.tenant, "0.0101", meio)
        self.mensagem(self.tenant, meio)
        for canal, entregue in (("sms", meio), ("sms", meio), ("sms", None)):
            self.aviso(self.tenant, canal, entregue)
        self.chamada(self.tenant, "0.02", custos.as_12(custos.ESTE))

        self.semente.execute("SELECT platform.gestao_com_vista('custos')")
        meses = self.semente.fetchone()[0]
        self.assertEqual([m["mes"] for m in meses], [custos.ESTE.isoformat(), custos.MES.isoformat()])
        folha = na_folha("custos", meses)
        for mes, lido in zip((custos.ESTE, custos.MES), meses, strict=True):
            consola = na_consola("ana", f"custos {mes:%Y-%m}")[1]
            self.assertEqual({l["loja"] for l in lido["lojas"]}, set(re.findall(r"^loja ([0-9a-f-]{36}) ", consola, re.M)))
            so_o_mes = folha.split(f"{mes:%m/%Y}", 1)[1]
            if mes == custos.ESTE:
                so_o_mes = so_o_mes.split(f"{custos.MES:%m/%Y}", 1)[0]
            # Todos os valores em Kz que a consola diz de cada loja.
            for loja in (self.tenant, outra):
                with self.subTest(mes=mes, loja=loja):
                    valores = re.findall(r"-?[\d ,]*\d Kz", self.da_loja(consola, loja)) if f"loja {loja} " in consola else []
                    for valor in valores:
                        self.assertIn(valor.strip(), so_o_mes)
        consola = na_consola("ana", f"custos {custos.MES:%Y-%m}")[1]
        self.assertIn("custou-nos 1 277,87 Kz: modelo 1 211,96 Kz", consola)
        # Quantas lojas pagam o custo fixo, pelas duas contas.
        quantas = re.search(r"pagam o custo fixo (\d+ a \d+) lojas", consola)
        self.assertIn(f"pagam-no {quantas[1]} lojas" if quantas else "não tem preço de base", folha)
        self.assertIn(" a ".join(re.search(r"custo fixo por mes: ([\d ]+ Kz) a ([\d ]+ Kz)", consola).groups()), folha)
        self.assertIn(f"A {bg.CAMBIO} Kz por dólar", folha)
