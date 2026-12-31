"""A loja nova que se activa, com os servicos a correr como se instalam (KAM-547; gate G1, so aviso).

O que o ensaio de uma peca so nao via: cada peca passava os seus ensaios e a loja nunca se activava, porque o CHR
calava o «teste» do dono, ninguem gravava dois dos seis gates e ninguem ligava o canal. Aqui correm o GWY, a entrada,
o AGR, a saida **e o `onboarding-lote` (`src/lote.ts`)**, e o ensaio so faz o que faz quem esta de fora: escreve no
WhatsApp, toca no botao, e diz pela Meta que a mensagem chegou.

**O que isto nao prova.** A loja nasce ja em `aguarda_teste`, com o numero ligado e os gates `meta_es`,
`meta_pagamento` e `catalogo_minimo` escritos pela semente: sao do KAM-543, 544, 548 e 549, e o caminho inteiro mede-se
quando eles entrarem. O botao «Comecar o teste» do guia escreve-se pela base, com a mesma linha que a rota escreve.
Um numero e uma aplicacao aprovada pela Meta so os da o KAM-102.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import semente_dev
from tests_entrada import node
from tests_integracao.base import porta_livre, url_da_base
from tests_jornadas.invariantes import Cliente, InvarianteViolada, esperar
from tests_jornadas.partes import parte
from tests_jornadas.pilha import RAIZ, TEXTO_DO_AVISO, Pilha
from tests_jornadas.pilha_da_loja import PilhaDaLoja

from k3s_staging import activacao_da_loja, cartao_da_loja, catalogo_da_loja, jornada, registo_do_numero, sincronizacao_da_loja, valores  # noqa: I001  (o `pilha_da_loja` poe `tools/` no caminho)

FALSO = RAIZ / "db" / "tests_jornadas" / "kubectl_falso.py"

#: Tantos como o `CATALOGO_MINIMO`.
ARTIGOS = (
    ("arroz", "Arroz agulha"), ("feijao", "Feijao manteiga"), ("oleo", "Oleo alimentar"),
    ("massa", "Massa esparguete"), ("acucar", "Acucar branco"),
)


def _loja_por_activar():
    """O `semente_dev` com outros identificadores, parado antes do teste do dono.

    Uma copia do modulo, porque as funcoes dele leem os identificadores do proprio modulo.
    """
    molde = importlib.util.find_spec("semente_dev")
    loja = importlib.util.module_from_spec(molde)
    molde.loader.exec_module(loja)
    for nome, valor in list(vars(loja).items()):
        if isinstance(valor, str) and "266" in valor and nome.isupper():
            setattr(loja, nome, valor.replace("266", "547"))
    loja.NOME_DA_LOJA = "Loja por Activar"
    loja.GATES = ("meta_es", "meta_pagamento", "catalogo_minimo")
    loja.CAMINHO_DO_CASO = tuple(e for e in semente_dev.CAMINHO_DO_CASO if e != "activar")
    loja._octetos = lambda texto: semente_dev._octetos(f"547/{texto}")
    return loja


class PilhaPorActivar(Pilha):
    LOJA = _loja_por_activar()
    CONTA = {"account_id": 547, "inbox_id": 547, "bot_id": 547, "provider_user_id": 547}

    def _flags(self, rotulo: str) -> dict[str, str]:
        # KAM-543: os avisos da sincronizacao vao pela fila dos avisos da Meta, ligada em `staging`.
        return {**super()._flags(rotulo), **({"KAMBA_AVISOS_DA_META": "ligada"} if rotulo == "entrada" else {})}

    def _semear_a_loja(self, como, kid: str) -> None:
        loja = self.LOJA
        # O canal primeiro e por ligar, como o guia o deixa: a semente so insere o que falta.
        with como("batch") as c:
            c.execute(
                "INSERT INTO platform.tenants (id, tipo, nome) VALUES (%s, 'pme', %s)", (loja.TENANT, loja.NOME_DA_LOJA)
            )
            c.execute(
                "INSERT INTO platform.tenant_channels (id, tenant_id, waba_id, phone_number_id, channel_mode, "
                " vertical, origem, estado, token_ref) "
                "VALUES (%s, %s, %s, %s, 'cloud_only', 'vendedor', 'pme', 'pendente', %s)",
                (loja.CANAL, loja.TENANT, loja.WABA_ID, loja.PHONE_NUMBER_ID, loja.REF_DO_CANAL),
            )
        loja.semear_base(como, kid)
        self._semear_o_catalogo()

    def _semear_o_catalogo(self) -> None:
        """Cinco artigos que o dono confirmou e a triagem deixa vender: o ciclo reconta-os antes de activar.

        Pelo administrador, porque quem os escreve e o COM, que esta pilha nao tem.
        """
        loja = self.LOJA
        politica = subprocess.run(
            ["node", "--input-type=module", "-e",
             "process.stdout.write((await import('@kamba/core-ts/screening')).politicaCorrente().versao)"],
            cwd=RAIZ / "services" / "worker-canal", capture_output=True, text=True, timeout=60, check=True,
        ).stdout
        cursor = self.admin.cursor()
        for sku, nome in ARTIGOS:
            cursor.execute(
                "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado) "
                "VALUES (%s, %s, %s, 'fixo', 450000, 'publicado')", (loja.TENANT, sku, nome),
            )
            cursor.execute(
                "INSERT INTO platform.catalog_ingestions (tenant_id, media_ref, estado, extraido, sku) "
                "VALUES (%s, %s, 'rascunho', jsonb_build_object('categoria', jsonb_build_object('valor', %s::text)), %s)",
                (loja.TENANT, f"t/{loja.TENANT}/catalogo/2026/12/{uuid.uuid4()}", loja.CATEGORIA, sku),
            )
            cursor.execute(
                "UPDATE platform.catalog_ingestions SET estado = 'publicada', confirmado_at = now(), "
                " confirmado_por = 'jornadas' WHERE tenant_id = %s AND sku = %s", (loja.TENANT, sku),
            )
            cursor.execute(
                "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
                " versao_politica, origem, conteudo_sha256) VALUES (%s, 'produto', %s, 'permitida', ARRAY[]::text[], "
                " %s, 'regra', platform.conteudo_sha256_do_produto(%s, %s))",
                (loja.TENANT, sku, politica, loja.CATEGORIA, nome),
            )

    def _arrancar(self) -> None:
        super()._arrancar()
        porta = porta_livre()
        self._esperar(
            self._node(
                "services/onboarding-web", "src/lote.ts",
                {
                    "KAMBA_AMBIENTE": "dev",
                    "HOST": "127.0.0.1",
                    "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN": secrets.token_urlsafe(32),
                    "KAMBA_LOTE_DB_URL": url_da_base("batch"),
                    "KAMBA_LOTE_APP_DB_URL": url_da_base("app"),
                    "LOTE_PORT": str(porta),
                    "LOTE_INTERNO_PORT": str(porta_livre()),
                    "LOTE_INTERVALO_MS": "1000",
                    "ONBOARDING_ORIGEM": "https://ensaio.invalid",
                },
                "onboarding-lote",
                porta,
            ),
            porta,
        )


_PILHA: PilhaPorActivar | None = None


def load_tests(_carregador, ensaios, _padrao):
    """So na parte 3 do G1: levanta uma pilha propria."""
    return ensaios if parte() in ("", "3") else unittest.TestSuite()


def setUpModule() -> None:  # noqa: N802
    global _PILHA
    _PILHA = PilhaPorActivar()


def tearDownModule() -> None:  # noqa: N802
    if _PILHA is not None:
        _PILHA.parar()


class ActivacaoDaLoja(unittest.TestCase):
    def setUp(self) -> None:
        self.pilha = _PILHA

    def _estado(self) -> tuple:
        """A fase do caso, o estado da loja e o do canal."""
        return tuple(self.pilha.ler(
            "SELECT c.fase, t.estado, ch.estado FROM platform.onboarding_case c "
            "JOIN platform.tenants t ON t.id = c.tenant_id JOIN platform.tenant_channels ch ON ch.tenant_id = t.id "
            "WHERE c.id = %s", self.pilha.LOJA.CASO,
        )[0])

    def _entregar_tudo(self, cliente: Cliente) -> None:
        for (wamid,) in self.pilha.ler(
            "SELECT wamid FROM platform.outbound_messages "
            "WHERE contact_id = %s AND wamid IS NOT NULL AND delivered_at IS NULL", cliente.contacto_id(),
        ):
            cliente.entregar(wamid)

    def test_01_do_teste_do_dono_a_resposta_a_um_cliente(self) -> None:
        self.assertEqual(self._estado(), ("aguarda_teste", "onboarding", "pendente"))

        # Antes do teste a loja nao vende: um cliente que descobriu o numero nao recebe nada (KAM-094).
        cedo = Cliente(self.pilha)
        cedo.escrever("Bom dia, tem arroz?")
        cedo.contacto_id()
        cedo.quieto()
        self.assertEqual(cedo.aceites(), [], "a loja por activar respondeu a um cliente")

        # O dono carrega em «Comecar o teste» no guia.
        self.pilha.ler(
            "INSERT INTO platform.onboarding_smoke (onboarding_id, tenant_id, iniciada_em, expira_em) "
            "VALUES (%s, %s, now(), now() + interval '5 minutes') RETURNING 1",
            self.pilha.LOJA.CASO, self.pilha.LOJA.TENANT,
        )

        # E escreve «teste» de outro telefone, como o guia lhe pede.
        dono = Cliente(self.pilha)
        dono.dizer("teste")
        self.assertTrue(any(TEXTO_DO_AVISO in t for t in dono.textos()), dono.textos())
        antes = len(dono.respostas_do_agente())
        dono.dizer(botao="continuar")
        if not esperar(lambda: len(dono.respostas_do_agente()) > antes):
            raise InvarianteViolada(f"I1: o assistente nao respondeu ao teste do dono{self.pilha.diagnostico()}")
        # O teste ainda corre: outro contacto continua sem resposta.
        outro = Cliente(self.pilha)
        outro.escrever("Boa tarde")
        outro.contacto_id()
        outro.quieto()
        self.assertEqual(outro.aceites(), [], "durante o teste, outro contacto recebeu resposta")
        self.assertEqual(self._estado()[0], "aguarda_teste", "activou-se sem a entrega confirmada pela Meta")

        def activou() -> bool:
            self._entregar_tudo(dono)
            return self._estado() == ("activo", "ativo", "ativo")

        if not esperar(activou, 60, 1.0):
            gates = self.pilha.ler(
                "SELECT gate, ok, evidencia_ref FROM platform.onboarding_gate WHERE onboarding_id = %s ORDER BY gate",
                self.pilha.LOJA.CASO,
            )
            tentativa = self.pilha.ler(
                "SELECT resultado, causa FROM platform.onboarding_smoke WHERE onboarding_id = %s", self.pilha.LOJA.CASO
            )
            self.fail(f"a loja nao se activou: {self._estado()} {gates} {tentativa} {dono.textos()}"
                      f"{self.pilha.diagnostico()}")

        # E agora um cliente que nunca escreveu recebe o aviso e, depois do «Continuar», a resposta.
        cliente = Cliente(self.pilha)
        # Sem esperar: o `tenant.activated` faz a entrada esquecer o estado que tinha guardado (KAM-092).
        cliente.consentir()
        antes = len(cliente.respostas_do_agente())
        cliente.dizer("Bom dia, tem arroz?")
        if not esperar(lambda: len(cliente.respostas_do_agente()) > antes):
            raise InvarianteViolada(f"I1: a loja activa nao respondeu a um cliente{self.pilha.diagnostico()}")
        cliente.exigir_substitutas()

    def _medir(self, medicao, segundos: int, servicos: dict | None = None, **constantes: int) -> str:
        """O texto que corre em `staging`, contra a loja que o primeiro ensaio activou. Devolve o que ele escreveu."""
        base = {nome: os.environ[nome] for nome in ("POSTGRES_USER", "KAMBA_DB_NAME")}
        with mock.patch.object(jornada, "TENANT", self.pilha.LOJA.TENANT):
            texto = medicao.guiao("staging", [sys.executable, str(FALSO)], {**valores.Configuracao(RAIZ).valores, **base})
        for constante, aqui in constantes.items():
            texto, trocas = re.subn(rf"^{constante} = \d+$", f"{constante} = {aqui}", texto, flags=re.M)
            self.assertEqual(trocas, 1, constante)
        estado = json.loads(PilhaDaLoja.estado(self.pilha))
        # O Pod onde a `registo-do-numero` corre. O processo dele tem o ensaio em `tests_integracao.test_gwy_canais`.
        estado["servicos"]["gwy-canais"] = {"KAMBA_GWY_CANAIS_DB_URL": url_da_base("batch")}
        estado["servicos"].update(servicos or {})
        feito = subprocess.run(
            [sys.executable, "-"], input=texto, capture_output=True, text=True, timeout=segundos,
            env={**os.environ, "KAMBA_PILHA_DA_LOJA": json.dumps(estado)},
        )
        self.assertEqual(feito.returncode, 0, f"{feito.stdout[-3000:]}\n{feito.stderr[-1500:]}")
        return feito.stdout

    def test_02_a_medicao_de_staging_passa_e_repoe_a_loja(self) -> None:
        """O texto que corre em `staging` (`activacao-da-loja`), contra a loja que o ensaio de cima activou."""
        saida = self._medir(activacao_da_loja, 420, SOSSEGO=2, SILENCIO=5)
        self.assertIn('"passo": "a loja activou-se e o canal ligou-se"', saida)
        self.assertEqual(self._estado(), ("activo", "ativo", "ativo"))
        self.assertEqual(self.pilha.ler("SELECT count(*) FROM platform.catalog_ingestions WHERE confirmado_por = 'medicao-547'"), [[0]])

    def test_03_a_sincronizacao_acaba_do_aviso_assinado_ao_guia(self) -> None:
        """A `sincronizacao-da-loja` (KAM-543): GWY, fila, entrada, base e lote de verdade. So a resposta da Meta e simulada."""
        saida = self._medir(sincronizacao_da_loja, 300, SOSSEGO=2)
        self.assertIn('"passo": "sem historico, o guia tambem fecha"', saida)
        self.assertEqual(self.pilha.ler("SELECT count(*) FROM platform.inbound_events WHERE waba_id LIKE 'medicao-543-%'"), [[0]])

    def test_04_um_numero_novo_regista_se_na_meta_e_o_pin_acaba_com_a_loja(self) -> None:
        """A `registo-do-numero` (KAM-548), com a base e o codigo do `gwy-canais`. O cofre e a Meta sao simulados."""
        saida = self._medir(registo_do_numero, 120, SOSSEGO=2)
        self.assertIn('"passo": "encerrada a loja, so o PIN dela se apaga"', saida)
        self.assertEqual(self.pilha.ler("SELECT count(*) FROM platform.channel_onboarding WHERE waba_id LIKE 'medicao-548-%'"), [[0]])

    def test_05_o_passo_do_cartao_fecha_com_a_palavra_do_dono_e_a_meta_sem_erro(self) -> None:
        """A `cartao-da-loja` (KAM-544), com a base e o codigo do lote. A Meta e simulada, e a leitura da verdadeira aqui falha."""
        saida = self._medir(cartao_da_loja, 120, SOSSEGO=2)
        self.assertIn('"passo": "desligada a variavel, desfaz-se tudo"', saida)
        self.assertEqual(self.pilha.ler("SELECT count(*) FROM platform.tenants WHERE nome = 'Medicao KAM-544'"), [[0]])

    def test_06_o_ficheiro_de_uma_loja_nova_chega_para_ela_passar_ao_teste(self) -> None:
        """A `catalogo-da-loja` (KAM-549), com o COM, a base e o lote de verdade. So a aprovacao dos nomes e simulada."""
        # Como o AGR de `staging` responde por uma loja sem destino autorizado: nada vai a nenhum modelo.
        class Agr(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                self.rfile.read(int(self.headers["content-length"]))
                dados = b'{"outcome": "destino_negado"}'
                self.send_response(503)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

        agr = ThreadingHTTPServer(("127.0.0.1", 0), Agr)
        threading.Thread(target=agr.serve_forever, daemon=True).start()
        self.addCleanup(agr.server_close)
        self.addCleanup(agr.shutdown)
        porta = porta_livre()
        com = self.pilha._node("services/com", "src/server.ts", {
            "PORT": str(porta), "HOST": "127.0.0.1", "KAMBA_COM_DB_URL": url_da_base("app"),
            "KAMBA_SECRET_SEGREDO_INTENTS": self.pilha.ambiente["KAMBA_SECRET_KEK_CONTACT_DEK"].replace("kek-", "intents-", 1),
            "KAMBA_AGR_URL": f"http://127.0.0.1:{agr.server_address[1]}", "KAMBA_SECRET_AGR_SCREENING_TOKEN": secrets.token_hex(16),
            "COM_RESERVA_NA_CRIACAO": "1", "COM_STOCK_DO_DONO": "1",
        }, "com", porta)
        self.pilha._esperar(com, porta)
        painel = {**self.pilha.ambiente, "ONBOARDING_COM_INTERNO_URL": f"http://127.0.0.1:{porta}"}
        saida = self._medir(catalogo_da_loja, 180, {"onboarding-web": painel}, SOSSEGO=2)
        self.assertIn('"passo": "a loja passa ao teste do dono"', saida)
        self.assertEqual(self.pilha.ler("SELECT estado FROM platform.tenants WHERE nome = 'Medicao KAM-549'"), [["onboarding"]])
