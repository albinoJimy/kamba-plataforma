"""A pilha da conversa, levantada uma vez para todas as jornadas (KAM-346, E2).

    python db/gate_bd.py --suite tests_jornadas      # ou: make ci-g1

Cada servico corre como no gate 5, pelo processo de producao e contra a base e a
fila descartaveis do `db/gate_bd.py`:

    cliente -> gwy -> wa-inbound -> entrada (CHR, ConsentGate, modos) -> agr-inbound
            -> agr_shim -> AGR -> agent.replied -> publicador -> consumidor outbound
            -> Graph falso (tools/meta-sim)
    entrada/AGR -> HND -> Chatwoot falso (este ficheiro) -> callback assinado -> HND

O que **nao** e de producao, e porque:

- o Graph e o `tools/meta-sim` (KAM-265), com dois destinatarios que recusa sempre
  (por `to`: a jornada desses clientes nao lhes da BSUID, para a saida usar o telefone);
- o HND em `dev` so envia ao cliente com a base do Graph falso, que a pilha lhe da
  (`hnd_servidor.ts`, KAM-346): sem ela o «colega a caminho» nao saia e a I1 do pedido
  de uma pessoa nunca se cumpria;
- o Chatwoot e o `ChatwootFalso` abaixo: responde as nove rotas que o HND usa e
  assina os *callbacks* como o Chatwoot 4.18 (`assinatura.ts`);
- a conta de atendimento do tenant entra pela base e pelo ambiente do HND, porque o
  HND nao provisiona contas (`criarConta` levanta: so o `k3s_staging` o faz).

**Precisa de `node` no `PATH`**, como o CI tem. Sem ele os processos Node corriam em
contentores e o AGR e o Chatwoot falso, que correm no anfitriao, ficavam fora da
rede deles; o ensaio recusa em vez de medir outra pilha.

Os segredos nascem aqui e morrem com os processos. Os identificadores da loja sao os
da semente de dev (`db/semente_dev.py`): e a mesma loja, numa base vazia.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ligacao
import semente_dev as semente
from tests_entrada import node
from tests_integracao.base import (
    ARRANQUE,
    esperar_por,
    exigir_ambiente,
    lancar_python,
    pedir,
    porta_livre,
    preparar_base,
    responde,
    url_da_base,
)

RAIZ = node.RAIZ

#: O texto do aviso de consentimento da base de ensaio. Ficticio: so tem de existir.
TEXTO_DO_AVISO = (
    "Esta loja responde por um assistente automatico. Toque em Continuar para seguir."
)
VERSAO_DO_AVISO = "jornadas-1"

#: KAM-354: a flag do template da janela fechada (`resposta/envio.ts`), `<nome>:<idioma>`.
TEMPLATE_DE_RETOMA = "retomar_conversa:pt_PT"

#: Os identificadores da conta de atendimento no Chatwoot falso.
CONTA_DO_CHATWOOT = {"account_id": 1, "inbox_id": 1, "bot_id": 1, "provider_user_id": 1}

#: O *token* do canal, em claro, que o consumidor abre com a KEK. Ficticio.
TOKEN_DO_CANAL = "jornadas-token-" + secrets.token_hex(12)

#: O criptograma do *token*, feito com a cifra do onboarding (a mesma do `semente_dev`).
_CIFRAR = """
const o = await import('@kamba/core-ts/onboarding');
const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
const cofre = new EnvSecretProvider({ ambiente: 'dev' });
const kek = o.kekParaCifrar((await cofre.versions(o.REF_DA_KEK))[0], (await cofre.getRing(o.REF_DA_KEK))[0]);
process.stdout.write(o.cifrarToken(kek.chave, kek.kid, process.env.JORNADA_TENANT, process.env.JORNADA_TOKEN));
"""


def _chave(kid: str) -> str:
    return f"{kid}:{base64.b64encode(secrets.token_bytes(32)).decode('ascii')}"


def _segredo(ref: str) -> str:
    """O nome da variavel do `EnvSecretProvider` para uma referencia (`env.ts`)."""
    if "/" not in ref:
        return "KAMBA_SECRET_" + ref.upper()
    familia, instancia = ref.split("/", 1)
    limpa = "".join(c if c.isalnum() else "_" for c in instancia)
    return f"KAMBA_SECRET_{familia.upper()}__{limpa}"


# ----------------------------------------------------------- o Chatwoot falso


class ChatwootFalso:
    """As rotas do Chatwoot que o HND usa, em memoria, e o *callback* assinado.

    `fora = True` faz cada rota responder 503, que e o que o `ClienteDoChatwoot` le
    como provedor indisponivel.
    """

    def __init__(self) -> None:
        self.fora = False
        #: A porta, a loja e o segredo do *callback*: so a `PilhaDaLoja` os poe, para o `do_ensaio`.
        self.hnd: tuple[int, str, str] | None = None
        self.mensagens: list[dict] = []
        self.conversas: dict[int, dict] = {}
        self._bloqueio = threading.Lock()
        self._servidor = ThreadingHTTPServer(("127.0.0.1", 0), self._tratador())
        self.porta = int(self._servidor.server_address[1])
        threading.Thread(target=self._servidor.serve_forever, daemon=True).start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.porta}"

    def parar(self) -> None:
        self._servidor.shutdown()
        self._servidor.server_close()

    def _tratador(self):
        falso = self

        class Tratador(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:  # o registo do ensaio nao leva pedidos
                return

            def _responder(self, estado: int, corpo: dict) -> None:
                dados = json.dumps(corpo).encode()
                self.send_response(estado)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            def do_GET(self) -> None:  # noqa: N802
                if falso.fora:
                    return self._responder(503, {"error": "fora"})
                self._responder(200, {})

            def do_POST(self) -> None:  # noqa: N802
                tamanho = int(self.headers.get("content-length") or 0)
                corpo = json.loads(self.rfile.read(tamanho) or b"{}")
                if falso.fora:
                    return self._responder(503, {"error": "fora"})
                partes = self.path.strip("/").split("/")
                if partes == ["ensaio"]:
                    return self._responder(200, falso.do_ensaio(corpo))
                with falso._bloqueio:
                    if partes[-1] == "contacts":
                        origem = f"src-{secrets.token_hex(6)}"
                        return self._responder(
                            200, {"payload": {"contact": {"contact_inboxes": [{"source_id": origem}]}}}
                        )
                    if partes[-1] == "conversations":
                        numero = len(falso.conversas) + 1
                        atributos = corpo.get("custom_attributes") or {}
                        falso.conversas[numero] = {
                            "handoff_id": atributos.get("handoffId"),
                            "estado": "pending",
                        }
                        return self._responder(200, {"id": numero})
                    if partes[-1] == "messages":
                        falso.mensagens.append({"conversa": int(partes[-2]), **corpo})
                        return self._responder(200, {"id": len(falso.mensagens)})
                    if partes[-1] == "toggle_status":
                        conversa = falso.conversas.get(int(partes[-2]))
                        if conversa is not None:
                            conversa["estado"] = corpo.get("status")
                        return self._responder(200, {})
                self._responder(404, {"error": "rota nao simulada"})

        return Tratador

    def do_ensaio(self, pedido: dict) -> dict:
        """O que as medicoes `avisos-guardados` (KAM-475) e `resposta-da-pessoa` (KAM-448) pedem por `rails runner`."""
        numero = self.conversa_da_passagem(pedido["passagem"])
        if "resposta" in pedido:
            ids = {"nota": 900_001, "resposta": 900_002}
            for qual, mensagem in ids.items():
                self._avisar(*self.hnd, {
                    "event": "message_created", "id": mensagem, "content": pedido[qual], "message_type": "outgoing",
                    "private": qual == "nota", "sender": {"id": 7, "type": "user"},
                    "conversation": {"id": numero, "custom_attributes": {"handoffId": pedido["passagem"]}}})
            return {"conversa": numero is not None, "pessoa": True, **ids}
        with self._bloqueio:
            notas = [m["content"] for m in self.mensagens
                     if m["conversa"] == numero and m.get("private") and pedido["numero"] in m["content"]]
        if pedido["resolver"]:
            self.resolver(*self.hnd, pedido["passagem"])
        lida = any("O cliente pediu para falar com uma pessoa." in n and not re.search("[=;_]", n)
                   and re.search(rf"(?m)^Pedido {pedido['numero']}: .+\.$", n) for n in notas)
        return {"conversa": numero is not None, "notas": len(notas), "lida": lida,
                "prontas": sum("pronto para levantar" in n for n in notas)}

    def espelhou(self, wamid: str) -> bool:
        """`True` se a mensagem do cliente com este `wamid` chegou a uma conversa."""
        with self._bloqueio:
            return any(m.get("source_id") == wamid for m in self.mensagens)

    def conversa_da_passagem(self, handoff_id: str) -> int | None:
        with self._bloqueio:
            for numero, conversa in self.conversas.items():
                if conversa["handoff_id"] == handoff_id:
                    return numero
        return None

    def resolver(self, hnd_porta: int, tenant: str, segredo: str, handoff_id: str) -> int:
        """O agente fecha a conversa: o `conversation_status_changed` assinado, ao HND."""
        numero = self.conversa_da_passagem(handoff_id)
        return self._avisar(hnd_porta, tenant, segredo, {
            "event": "conversation_status_changed",
            "id": numero,
            "status": "resolved",
            "custom_attributes": {"handoffId": handoff_id},
            "meta": {"assignee": {"id": 7, "type": "user"}},
        })

    @staticmethod
    def _avisar(hnd_porta: int, tenant: str, segredo: str, aviso: dict) -> int:
        """Um *callback* assinado, ao HND."""
        corpo = json.dumps(aviso)
        momento = str(int(time.time()))
        assinatura = hmac.new(segredo.encode(), f"{momento}.{corpo}".encode(), hashlib.sha256).hexdigest()
        codigo, _ = pedir(
            "POST",
            hnd_porta,
            f"/hnd/callback/{tenant}",
            corpo=corpo.encode(),
            cabecalhos={
                "content-type": "application/json",
                "x-chatwoot-timestamp": momento,
                "x-chatwoot-signature": f"sha256={assinatura}",
            },
        )
        return codigo


# ----------------------------------------------------------------- a pilha


class Pilha:
    """Os processos, a semente e as portas. Uma por suite: ver `pilha()`."""

    #: A loja, e a conta de atendimento dela; a `PilhaDaLoja` (KAM-473) troca as duas.
    LOJA = semente
    CONTA = CONTA_DO_CHATWOOT

    def __init__(self) -> None:
        exigir_ambiente()
        if node.na_rede():
            raise AssertionError(
                "as jornadas do cliente precisam de `node` no PATH (o CI tem-no): sem ele os "
                "servicos Node corriam em contentores, fora da rede do AGR e do Chatwoot falso"
            )
        preparar_base()
        self.processos: list[node.Processo] = []
        #: O ambiente com que cada processo arrancou, pelo rotulo.
        self.ambientes: dict[str, dict[str, str]] = {}
        self.admin = ligacao.ligar("admin")
        self.admin.autocommit = True
        self.chatwoot = ChatwootFalso()
        self.segredo_do_bot = secrets.token_hex(16)
        self.app_secret = f"jornadas-{secrets.token_hex(12)}"
        pepper = _chave("k-jornadas")
        self.ambiente = {
            "KAMBA_ENV": "dev",
            "KAMBA_QUEUE_URL": node.url_da_fila(),
            "KAMBA_SECRET_PEPPER_CONTACT_HMAC": pepper,
            "KAMBA_SECRET_KEK_CONTACT_DEK": _chave("kek-jornadas"),
            "KAMBA_SECRET_KEK_TOKEN_CLIENTE": _chave("kek-token-jornadas"),
            "KAMBA_SECRET_AGR_INTERNAL_TOKEN": secrets.token_hex(16),
            "KAMBA_SECRET_HND_INTERNAL_TOKEN": secrets.token_hex(16),
            # KAM-507: o AGR exige-a com a `KAMBA_CONFIRMAR_NO_PAINEL`, que `staging` liga.
            "KAMBA_SECRET_AGR_PAINEL_TOKEN": secrets.token_hex(16),
            "KAMBA_SECRET_COM_INTERNAL_TOKEN": secrets.token_hex(16),
            _segredo(f"chatwoot_bot_token/{self.LOJA.TENANT}"): secrets.token_hex(16),
            _segredo(f"chatwoot_user_token/{self.LOJA.TENANT}"): secrets.token_hex(16),
            _segredo(f"chatwoot_bot_secret/{self.LOJA.TENANT}"): self.segredo_do_bot,
        }
        try:
            # Antes da semente: o COM da `PilhaDaLoja` arranca primeiro e ja a leva.
            self.porta_do_agr = porta_livre()
            self._semear(pepper.split(":", 1)[0])
            self._arrancar()
        except BaseException:
            self.parar()
            raise

    # -- a semente -------------------------------------------------------

    def _semear_a_loja(self, como, kid: str) -> None:
        semente.semear_base(como, kid)
        semente.conferir_base(como)

    def _flags(self, rotulo: str) -> dict[str, str]:
        """O que um processo leva por cima do ambiente da pilha. Aqui, nada."""
        return {}

    def _ambiente_de(self, rotulo: str, extra: dict[str, str]) -> dict[str, str]:
        self.ambientes[rotulo] = {**self.ambiente, **extra, **self._flags(rotulo)}
        return self.ambientes[rotulo]

    def _semear(self, kid: str) -> None:
        with self.LOJA.ligacoes() as como:
            self._semear_a_loja(como, kid)
            with como("batch") as c:
                c.execute(
                    "INSERT INTO platform.consent_texts (version, purpose, texto, hash, vigente_desde) "
                    "VALUES (%s, 'transacao', %s, sha256(convert_to(%s, 'UTF8')), now() - interval '1 day') "
                    "ON CONFLICT DO NOTHING",  # o texto e de todas as lojas, e ha duas pilhas na mesma base
                    (VERSAO_DO_AVISO, TEXTO_DO_AVISO, TEXTO_DO_AVISO),
                )
            with como("app") as c:
                c.execute(
                    "INSERT INTO platform.handoff_accounts (tenant_id, provedor, account_id, inbox_id, "
                    " bot_id, provider_user_id, token_ref, user_token_ref) "
                    "VALUES (%s, 'chatwoot', %s, %s, %s, %s, %s, %s)",
                    (
                        self.LOJA.TENANT,
                        self.CONTA["account_id"],
                        self.CONTA["inbox_id"],
                        self.CONTA["bot_id"],
                        self.CONTA["provider_user_id"],
                        f"chatwoot_bot_token/{self.LOJA.TENANT}",
                        f"chatwoot_user_token/{self.LOJA.TENANT}",
                    ),
                )
        cifrado = subprocess.run(
            ["node", "--input-type=module", "-e", _CIFRAR],
            cwd=RAIZ / "services" / "worker-canal",
            env={**os.environ, **self.ambiente, "JORNADA_TENANT": self.LOJA.TENANT, "JORNADA_TOKEN": TOKEN_DO_CANAL},
            capture_output=True,
            text=True,
            timeout=120,
        )
        if cifrado.returncode != 0 or not cifrado.stdout.strip():
            raise AssertionError(f"o token do canal nao se cifrou: {cifrado.stderr[-400:]}")
        self.ambiente[self.LOJA.VARIAVEL_DO_CANAL] = cifrado.stdout.strip()

    # -- os processos ----------------------------------------------------

    def _node(self, pasta: str, guiao: str, extra: dict[str, str], rotulo: str, porta: int) -> node.Processo:
        processo = node.lancar(pasta, guiao, self._ambiente_de(rotulo, extra), rotulo, porta=porta)
        self.processos.append(processo)
        return processo

    def _esperar(self, processo: node.Processo, porta: int) -> None:
        if not esperar_por(lambda: responde(porta) or not processo.vivo(), ARRANQUE):
            raise AssertionError(f"{processo.registo.stem}: nao respondeu{processo.diagnostico()}")
        if not processo.vivo():
            raise AssertionError(f"{processo.registo.stem}: morreu no arranque{processo.diagnostico()}")

    def _arrancar(self) -> None:
        self.porta_do_graph = porta_livre()
        # O meta-sim le a porta da linha de comandos, que o `node.lancar` nao passa.
        registo = Path(tempfile.gettempdir()) / f"kamba-graph-{secrets.token_hex(3)}.log"
        aberto = registo.open("w", encoding="utf-8", errors="replace", newline="\n")
        graph = node.Processo(
            subprocess.Popen(
                ["node", "src/servidor.ts", "--porta", str(self.porta_do_graph)],
                cwd=RAIZ / "tools" / "meta-sim",
                stdout=aberto,
                stderr=subprocess.STDOUT,
            ),
            None,
            registo,
            aberto,
            self.porta_do_graph,
        )
        self.processos.append(graph)
        self._esperar(graph, self.porta_do_graph)
        base_do_graph = f"http://127.0.0.1:{self.porta_do_graph}"

        self.porta_do_hnd = porta_livre()
        hnd = f"http://127.0.0.1:{self.porta_do_hnd}"
        self._hnd = hnd
        agr = self._lancar_o_agr()

        self._esperar(
            self._node(
                "services/worker-canal", "src/hnd_servidor.ts",
                {
                    "HND_PORT": str(self.porta_do_hnd),
                    "HOST": "127.0.0.1",
                    "KAMBA_HND_DB_URL": url_da_base("app"),
                    "KAMBA_HND_IDENTITY_DB_URL": url_da_base("identity"),
                    "KAMBA_HND_CALLBACK_URL": hnd,
                    "KAMBA_CHATWOOT_URL": self.chatwoot.base,
                    # Com a base do Graph falso o HND envia ao cliente tambem em `dev`.
                    "KAMBA_META_GRAPH_BASE": base_do_graph,
                    "KAMBA_AGR_URL": f"http://127.0.0.1:{self.porta_do_agr}",
                    # KAM-353, D2 e D3: os textos aprovados da pausa, como no compose de `staging`.
                    "KAMBA_TEXTOS_DA_PAUSA": "ligada",
                    # KAM-354: o template da janela fechada, como fica num ambiente que a Meta aprovou.
                    "KAMBA_TEMPLATE_RETOMAR": TEMPLATE_DE_RETOMA,
                },
                "hnd",
                self.porta_do_hnd,
            ),
            self.porta_do_hnd,
        )
        self._esperar(agr, self.porta_do_agr)

        porta = porta_livre()
        self._esperar(
            self._node(
                "services/worker-canal", "src/agr_shim.ts",
                {
                    "AGR_SHIM_PORT": str(porta),
                    "KAMBA_REDIS_URL": node.url_da_fila(),
                    "KAMBA_AGR_URL": f"http://127.0.0.1:{self.porta_do_agr}",
                },
                "agr-shim",
                porta,
            ),
            porta,
        )
        porta = porta_livre()
        self._esperar(
            self._node(
                "services/worker-canal", "src/publicador.ts",
                {"PUBLICADOR_PORT": str(porta), "KAMBA_PUBLICADOR_DB_URL": url_da_base("batch")},
                "publicador",
                porta,
            ),
            porta,
        )
        porta = self.porta_do_consumidor = porta_livre()
        self._esperar(
            self._node(
                "services/worker-canal", "src/consumidor.ts",
                {
                    "CONSUMIDOR_PORT": str(porta),
                    "KAMBA_CONSUMER": "outbound",
                    "KAMBA_META_GRAPH_BASE": base_do_graph,
                    "KAMBA_CONSUMIDOR_DB_URL": url_da_base("app"),
                    "KAMBA_CONSUMIDOR_OPS_DB_URL": url_da_base("batch"),
                    "KAMBA_CONSUMIDOR_IDENTITY_DB_URL": url_da_base("identity"),
                    "KAMBA_TEMPLATE_RETOMAR": TEMPLATE_DE_RETOMA,
                },
                "consumidor",
                porta,
            ),
            porta,
        )
        porta = self.porta_da_entrada = porta_livre()
        self._esperar(
            self._node(
                "services/worker-canal", "src/entrada.ts",
                {
                    "ENTRADA_PORT": str(porta),
                    "KAMBA_FASE": "piloto",
                    "KAMBA_META_GRAPH_BASE": base_do_graph,
                    "KAMBA_HND_URL": hnd,
                    "KAMBA_ENTRADA_DB_URL": url_da_base("app"),
                    "KAMBA_CHR_RESOLVER_DB_URL": url_da_base("resolver"),
                    "KAMBA_CHR_IDENTITY_DB_URL": url_da_base("identity"),
                    # KAM-635: em pausa, «continuar» escrito vale o botao, como em `staging`.
                    "KAMBA_CONTINUAR_ESCRITO": "ligada",
                },
                "entrada",
                porta,
            ),
            porta,
        )
        self.porta_do_gwy = porta_livre()
        metricas = porta_livre()
        gwy = node.lancar(
            "services/gwy", "src/server.ts",
            self._ambiente_de("gwy", {
                "KAMBA_AMBIENTE": "dev",
                "KAMBA_SECRET_META_APP_SECRET": self.app_secret,
                "KAMBA_SECRET_META_VERIFY_TOKEN": secrets.token_hex(8),
                "PORT": str(self.porta_do_gwy),
                "GWY_METRICS_PORT": str(metricas),
                "HOST": "127.0.0.1",
            }),
            "gwy",
            porta=self.porta_do_gwy,
            porta_das_metricas=metricas,
        )
        self.processos.append(gwy)
        self._esperar(gwy, metricas)

    #: A pilha que o mudar diz porque.
    MODULO_DO_AGR = "kamba_agr"

    def _lancar_o_agr(self) -> node.Processo:
        self.agr = lancar_python(
            self.MODULO_DO_AGR,
            self._ambiente_de(
                "agr", {"PORT": str(self.porta_do_agr), "HOST": "127.0.0.1", "KAMBA_HND_URL": self._hnd}
            ),
            "agr",
            self.porta_do_agr,
        )
        self.processos.append(self.agr)
        return self.agr

    def avariar_o_agr(self, estado: int) -> None:
        """Troca o AGR por um que responde `estado` a cada turno, na mesma porta.

        shortcut: um 400 manda o job para `failed` a primeira (`UnrecoverableError`); o
        503 real so la chega depois da escada inteira (~13 min). O estado final e o mesmo
        `failed` sem resposta; revê-se se o G1 passar a ter tempo para a escada.
        """
        self.agr.parar()
        self.processos.remove(self.agr)
        porta = self.porta_do_agr

        class Avariado(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

            def _responder(self) -> None:
                codigo = 200 if self.path.startswith("/healthz") else estado
                self.send_response(codigo)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_POST = _responder  # noqa: N815

        if not esperar_por(lambda: not responde(porta), 15):
            self._esperar(self._lancar_o_agr(), porta)
            raise AssertionError("o AGR nao largou a porta")
        self._avariado = ThreadingHTTPServer(("127.0.0.1", porta), Avariado)
        threading.Thread(target=self._avariado.serve_forever, daemon=True).start()

    def reparar_o_agr(self) -> None:
        self._avariado.shutdown()
        self._avariado.server_close()
        self._esperar(self._lancar_o_agr(), self.porta_do_agr)

    def diagnostico(self) -> str:
        return "".join(p.diagnostico(800) for p in self.processos)

    def parar(self) -> None:
        for processo in self.processos:
            processo.parar()
        self.processos = []
        self.chatwoot.parar()
        if self.admin is not None:
            self.admin.close()
            self.admin = None

    # -- o que sai para o cliente -------------------------------------------

    def enviados_ao_graph(self, telefone: str, bsuid: str | None = None) -> list[dict]:
        """Os envios ao Graph falso para este destinatario, pela ordem.

        A saida escreve `recipient` com o BSUID quando o contacto o tem, e `to` com o
        telefone so na falta (`outbound/cliente.ts`, `baseDaMeta`): conta os dois.
        """
        codigo, corpo = pedir("GET", self.porta_do_graph, "/ensaio/registo")
        if codigo != 200:
            raise AssertionError(f"o Graph falso nao deu o registo ({codigo})")
        return [
            p for p in json.loads(corpo)["pedidos"]
            if p["caminho"].endswith("/messages")
            and (
                (p.get("corpo") or {}).get("to") == telefone
                or (bsuid is not None and (p.get("corpo") or {}).get("recipient") == bsuid)
            )
        ]

    def contador(self, nome: str, motivo: str, etiqueta: str = "motivo") -> float:
        """A soma de `nome{motivo="..."}` (ou de outra etiqueta) nos tres processos que enviam ao cliente (o consumidor
        das respostas, a entrada dos avisos e o HND dos textos dele); 0 antes de nascer."""
        serie = f'{nome}{{{etiqueta}="{motivo}"}} '
        total = 0.0
        for porta in (self.porta_do_consumidor, self.porta_da_entrada, self.porta_do_hnd):
            codigo, corpo = pedir("GET", porta, "/metrics")
            if codigo != 200:
                raise AssertionError(f"o /metrics da porta {porta} respondeu {codigo}")
            for linha in corpo.decode().splitlines():
                if linha.startswith(serie):
                    total += float(linha[len(serie):])
        return total

    def volta_dos_modos(self, prazo_da_pausa: bool = True, passagens: bool = False) -> None:
        """Uma volta das 24 h dos modos, a do lote (`tests/apoio/volta_dos_modos.ts`), e espera por ela.

        O prazo da pausa vem ligado por omissao, como no compose de `staging` (KAM-353, D1).
        Com `passagens`, a seguir a volta das passagens por concluir, pela fila `hnd-espelho`.
        """
        extra = {"KAMBA_LOTE_DB_URL": url_da_base("batch"), "KAMBA_APP_DB_URL": url_da_base("app"),
                 "KAMBA_QUEUE_URL": self.ambiente["KAMBA_QUEUE_URL"] if passagens else ""}
        if prazo_da_pausa:
            extra["KAMBA_PAUSA_COM_PRAZO"] = "ligada"
        processo = node.lancar("services/onboarding-web", "tests/apoio/volta_dos_modos.ts",
                               {**self.ambiente, **extra}, "volta-dos-modos")
        if not esperar_por(lambda: not processo.vivo(), ARRANQUE):
            processo.parar()
            raise AssertionError("a volta dos modos nao acabou")
        texto = processo.parar()
        if "feita" not in texto or "modos_inactividade_concluida" not in texto:
            raise AssertionError(f"a volta dos modos falhou: {texto[-800:]}")

    def ler(self, consulta: str, *valores) -> list[tuple]:
        cursor = self.admin.cursor()
        cursor.execute(consulta, valores)
        return list(cursor.fetchall())


_PILHA: Pilha | None = None


def pilha() -> Pilha:
    """A pilha da suite, levantada na primeira jornada que a pede."""
    global _PILHA
    if _PILHA is None:
        _PILHA = Pilha()
    return _PILHA


def parar_a_pilha() -> None:
    global _PILHA
    if _PILHA is not None:
        _PILHA.parar()
        _PILHA = None


