"""Os terceiros do ensaio da loja nova (KAM-557): a Meta, o Doppler, a Kassala, o Chatwoot e o LiteLLM.

**Nenhum servico sabe que fala com eles.** O que sai para a Internet sai como em `staging`: pelo `HTTPS_PROXY`, por TLS,
para o nome verdadeiro. A `Saida` faz de `proxy-saida`: so deixa passar o que esta no
`infra/k3s/staging/saidas.yaml`, e responde ela com um certificado que nasce e morre com o ensaio. Assim um
destino que falte na lista falha aqui como falhava la. **Limite:** quem saia sem passar pelo *proxy* nao se ve aqui, so no
cluster, onde a rede o corta.

Cada um guarda estado e recusa o que o verdadeiro recusava: um *token* de outra conta, uma chave que ninguem criou, uma
escrita com a credencial de leitura. As formas sao as que o codigo do produto ja le, com a fonte e o estado de verificacao
la escritos; **um falso nao prova que o fornecedor as aceita** (KAM-102).
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import urllib.parse
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml
from tests_entrada import node
from tests_jornadas.pilha import ChatwootFalso

SAIDAS = node.RAIZ / "infra" / "k3s" / "staging" / "saidas.yaml"

#: `(metodo, caminho, consulta, credencial, corpo) -> (estado, resposta)`.
Resposta = tuple[int, object]
Terceiro = Callable[[str, str, Mapping[str, str], str, dict], Resposta]


class _Pedido(BaseHTTPRequestHandler):
    """Um pedido lido e entregue ao terceiro. Uma excepcao dele e um 500, e fica guardada para o ensaio falhar."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: object) -> None: ...

    def _terceiro(self) -> tuple[Terceiro, list[str]]:
        return self.server.terceiro, self.server.erros

    def _atender(self) -> None:
        bruto = self.rfile.read(int(self.headers.get("content-length") or 0))
        url = urllib.parse.urlsplit(self.path)
        consulta = dict(urllib.parse.parse_qsl(url.query))
        credencial = (self.headers.get("authorization") or self.headers.get("api_access_token") or "").removeprefix("Bearer ")
        terceiro, erros = self._terceiro()
        try:
            corpo = json.loads(bruto) if bruto else {}
            estado, resposta = terceiro(self.command, url.path, consulta, credencial, corpo if isinstance(corpo, dict) else {})
        except Exception as erro:  # noqa: BLE001: o servico ve um 500, e o ensaio ve o erro
            erros.append(f"{self.command} {url.path}: {erro!r}")
            estado, resposta = 500, {}
        # Sem a consulta nem o corpo: podem levar um segredo, e isto escreve-se quando o ensaio falha.
        self.server.pedidos.append(f"{self.command} {self.headers.get('host')}{url.path} {estado}")
        dados = b"" if estado == 204 else json.dumps(resposta).encode()
        self.send_response(estado)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = _atender  # noqa: N815


class Interno(ThreadingHTTPServer):
    """Um terceiro que em `staging` vive na nossa rede (o LiteLLM), por HTTP."""

    daemon_threads = True

    def __init__(self, terceiro: Terceiro) -> None:
        super().__init__(("127.0.0.1", 0), _Pedido)
        self.terceiro, self.erros, self.pedidos = terceiro, [], []
        self.porta = int(self.server_address[1])
        threading.Thread(target=self.serve_forever, daemon=True).start()


def _certificado(pasta: Path, nomes: list[str]) -> tuple[Path, Path]:
    """Um certificado para os nomes todos, assinado por si mesmo: o proprio serve de autoridade."""
    certificado, chave = pasta / "terceiros.pem", pasta / "terceiros.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=terceiros-do-ensaio",
         "-addext", "subjectAltName=" + ",".join(f"DNS:{n}" for n in nomes),
         "-addext", "basicConstraints=critical,CA:TRUE", "-keyout", str(chave), "-out", str(certificado)],
        check=True, capture_output=True,
    )
    return certificado, chave


class Saida(ThreadingHTTPServer):
    """O `proxy-saida`: um `CONNECT` para um nome da lista, e o terceiro dele do outro lado do TLS."""

    daemon_threads = True

    def __init__(self, terceiros: Mapping[str, Terceiro]) -> None:
        destinos = {d["fqdn"] for d in yaml.safe_load(SAIDAS.read_text(encoding="utf-8"))["destinos"]}
        fora = set(terceiros) - destinos
        if fora:
            raise AssertionError(f"o {SAIDAS.name} de staging nao deixa sair para: {sorted(fora)}")
        self.terceiros, self.erros, self.pedidos = dict(terceiros), [], []
        #: O que um servico pediu e a lista nao deixa, ou o ensaio nao simula. No fim tem de estar vazio.
        self.recusados: list[str] = []
        self._pasta = tempfile.TemporaryDirectory(prefix="kamba-terceiros-")
        self.certificado, chave = _certificado(Path(self._pasta.name), sorted(terceiros))
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.load_cert_chain(self.certificado, chave)
        super().__init__(("127.0.0.1", 0), _Tunel)
        self.porta = int(self.server_address[1])
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def parar(self) -> None:
        self.shutdown()
        self.server_close()
        self._pasta.cleanup()


class _Tunel(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: object) -> None: ...

    def _recusar(self) -> None:
        self.server.recusados.append(f"{self.command} {self.path}")
        self.send_response(403)
        self.send_header("content-length", "0")
        self.end_headers()

    #: Um pedido sem tunel e um servico a mandar pelo *proxy* o que devia ir pela rede interna.
    do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = _recusar  # noqa: N815

    def do_CONNECT(self) -> None:  # noqa: N802
        anfitriao, _, porta = self.path.partition(":")
        terceiro = self.server.terceiros.get(anfitriao)
        self.close_connection = True
        if terceiro is None or porta != "443":
            return self._recusar()
        self.send_response(200, "Connection Established")
        self.end_headers()
        servidor = self.server

        class Dentro(_Pedido):
            def _terceiro(self) -> tuple[Terceiro, list[str]]:
                return terceiro, servidor.erros

        try:
            with servidor.tls.wrap_socket(self.connection, server_side=True) as cifrado:
                Dentro(cifrado, self.client_address, servidor)
        except (ssl.SSLError, ConnectionError, socket.timeout, OSError):
            return  # quem ligou foi-se embora; se foi o certificado, o servico di-lo no registo dele


# ------------------------------------------------------------------ a Meta


class Meta:
    """A Graph para uma app nossa: as contas que os donos ligam, os numeros delas e as mensagens que saem."""

    def __init__(self, app_id: str, app_secret: str) -> None:
        self.app_id, self.app_secret = app_id, app_secret
        self.contas: dict[str, dict] = {}
        self.envios: list[dict] = []

    def ligar_no_popup(self, telefone: str) -> dict[str, str]:
        """O que o dono faz na janela da Meta: escolhe a conta e o numero. Devolve o que a janela da a pagina."""
        waba, numero, code = (f"{p}{secrets.randbelow(10**12):012d}" for p in ("100", "120", "code-"))
        self.contas[waba] = {"numero": numero, "telefone": telefone, "code": code, "token": None, "campos": set(),
                             "sincronizacoes": [], "erro_de_pagamento": False}
        return {"code": code, "waba_id": waba, "phone_number_id": numero}

    def __call__(self, metodo: str, caminho: str, consulta: Mapping[str, str], credencial: str, corpo: dict) -> Resposta:
        versao, *resto = caminho.strip("/").split("/")
        if not re.fullmatch(r"v\d+\.\d+", versao):
            return self._erro(404, 2500)
        if resto == ["oauth", "access_token"]:
            return self._trocar(consulta)
        alvo, *qual = resto
        conta = next((c for w, c in self.contas.items() if alvo in (w, c["numero"])), None)
        if conta is None:
            return self._erro(400, 100)
        if credencial == "" or credencial != conta["token"]:
            return self._erro(401, 190)
        da_conta = alvo in self.contas
        pedido = (metodo, "conta" if da_conta else "numero", *qual)
        if pedido == ("GET", "numero"):
            dados = {"display_phone_number": conta["telefone"], "quality_rating": "GREEN"}
            return 200, {"id": alvo, **{c: dados[c] for c in consulta["fields"].split(",")}}
        if pedido == ("GET", "conta"):
            erro = {"can_send_message": "BLOCKED", "errors": [{"error_code": 141006}]}
            entidade = {"entity_type": "WABA", "id": alvo, "can_send_message": "AVAILABLE"}
            return 200, {"id": alvo, "health_status": {"entities": [entidade | (erro if conta["erro_de_pagamento"] else {})]}}
        if pedido == ("POST", "conta", "subscribed_apps"):
            conta["campos"].update(corpo["subscribed_fields"].split(","))
            return 200, {"success": True}
        if pedido == ("GET", "conta", "subscribed_apps"):
            return 200, {"data": [{"whatsapp_business_api_data": {"id": self.app_id}, "subscribed_fields": sorted(conta["campos"])}]}
        if pedido == ("POST", "numero", "smb_app_data"):
            conta["sincronizacoes"].append(corpo["sync_type"])
            return 200, {"messaging_product": "whatsapp", "request_id": secrets.token_hex(8)}
        if pedido == ("POST", "numero", "messages"):
            if "status" in corpo:
                return 200, {"success": True}
            wamid = "wamid." + secrets.token_urlsafe(24)
            self.envios.append({"numero": alvo, "corpo": corpo, "estado": 200, "mensagem": wamid})
            return 200, {"messaging_product": "whatsapp", "messages": [{"id": wamid}]}
        raise AssertionError(f"rota da Meta por simular: {' '.join(pedido)}")

    def _trocar(self, consulta: Mapping[str, str]) -> Resposta:
        conta = next((c for c in self.contas.values() if c["code"] is not None and c["code"] == consulta.get("code")), None)
        if conta is None or (consulta.get("client_id"), consulta.get("client_secret")) != (self.app_id, self.app_secret):
            return self._erro(400, 100)
        conta["code"], conta["token"] = None, "EAAensaio" + secrets.token_hex(16)  # um `code` so serve uma vez
        return 200, {"access_token": conta["token"], "token_type": "bearer"}

    @staticmethod
    def _erro(estado: int, codigo: int) -> Resposta:
        return estado, {"error": {"code": codigo, "message": "recusado no ensaio", "type": "OAuthException"}}


# --------------------------------------------------------------- o Doppler


class Doppler:
    """Os projectos dos segredos por loja. Cada credencial serve um projecto, e a de leitura nao escreve."""

    CAMINHO = "/v3/configs/config/secret"

    def __init__(self, config: str) -> None:
        self.config = config
        self.projectos: dict[str, dict[str, str]] = {}
        self._credenciais: dict[str, tuple[str, bool]] = {}

    def credencial(self, projecto: str, *, escreve: bool) -> str:
        valor = f"dp.st.{self.config}.{secrets.token_hex(16)}"
        self._credenciais[valor] = (projecto, escreve)
        self.projectos.setdefault(projecto, {})
        return valor

    def __call__(self, metodo: str, caminho: str, consulta: Mapping[str, str], credencial: str, corpo: dict) -> Resposta:
        projecto, escreve = self._credenciais.get(credencial, (None, False))
        pedido = corpo if metodo == "POST" else consulta
        if projecto is None or (pedido.get("project"), pedido.get("config")) != (projecto, self.config):
            return 403, {"success": False}
        if (metodo, caminho) == ("GET", f"{self.CAMINHO}s/download"):
            return 200, dict(self.projectos[projecto])
        if (metodo, caminho) == ("GET", f"{self.CAMINHO}s/names"):
            return 200, {"names": sorted(self.projectos[projecto])}
        if not escreve:
            return 403, {"success": False}
        if (metodo, caminho) == ("POST", f"{self.CAMINHO}s"):
            self.projectos[projecto].update(corpo["secrets"])
            return 200, {"success": True}
        if (metodo, caminho) == ("DELETE", self.CAMINHO):
            return (204, None) if self.projectos[projecto].pop(consulta["name"], None) else (404, {})
        raise AssertionError(f"rota do Doppler por simular: {metodo} {caminho}")


# --------------------------------------------------------------- a Kassala


class Kassala:
    """Os SMS que os donos recebem, por ordem. So quem tem a chave certa os manda."""

    def __init__(self, chave: str) -> None:
        self.chave = chave
        self.recebidos: list[tuple[str, str]] = []

    def __call__(self, metodo: str, caminho: str, _consulta: Mapping[str, str], _credencial: str, corpo: dict) -> Resposta:
        if (metodo, caminho) != ("POST", "/api/enviar-sms"):
            raise AssertionError(f"rota da Kassala por simular: {metodo} {caminho}")
        if corpo.get("api_key") != self.chave:
            return 401, {"status": -1}
        self.recebidos.append((corpo["destinatario"], corpo["mensagem"]))
        return 200, {"status": 1}

    def do_telefone(self, telefone: str) -> list[str]:
        return [texto for destino, texto in list(self.recebidos) if destino == telefone]


# --------------------------------------------------------------- o LiteLLM


class LiteLlm:
    """O *proxy* dos modelos: as chaves de cada loja, e as respostas mais simples que o AGR aceita."""

    def __init__(self, chave_mestra: str, chave_da_triagem: str) -> None:
        self.mestra = chave_mestra
        self.chaves: list[dict] = []
        self._da_plataforma = {chave_da_triagem}
        #: O `key_alias` de quem fez cada pergunta; o da plataforma fica `None`.
        self.perguntas: list[str | None] = []

    @staticmethod
    def _resumo(chave: str) -> str:
        return hashlib.sha256(chave.encode()).hexdigest()

    def __call__(self, metodo: str, caminho: str, _consulta: Mapping[str, str], credencial: str, corpo: dict) -> Resposta:
        if caminho.endswith("/chat/completions"):
            return self._conversar(credencial, corpo)
        if credencial != self.mestra:
            return 401, {"error": "chave recusada"}
        if caminho == "/key/generate":
            campos = {k: v for k, v in corpo.items() if k != "key"}
            self.chaves.append({**campos, "token": self._resumo(corpo["key"])})
            return 200, {"token": self._resumo(corpo["key"])}
        if caminho == "/key/list":
            return 200, {"keys": self.chaves, "total_count": len(self.chaves)}
        if caminho == "/key/delete":
            pedidas = set(corpo.get("keys", [])) | set(corpo.get("key_aliases", []))
            saem = [c for c in self.chaves if {c["token"], c.get("key_alias")} & pedidas]
            self.chaves = [c for c in self.chaves if c not in saem]
            return (200, {"deleted_keys": sorted(pedidas)}) if saem else (404, {"error": "sem chave"})
        raise AssertionError(f"rota do LiteLLM por simular: {metodo} {caminho}")

    def _conversar(self, credencial: str, corpo: dict) -> Resposta:
        dona = next((c for c in self.chaves if c["token"] == self._resumo(credencial)), None)
        if dona is None and credencial not in self._da_plataforma:
            return 401, {"error": "chave recusada"}
        self.perguntas.append(dona and dona["key_alias"])
        sistema = str((corpo.get("messages") or [{}])[0].get("content"))
        palavra = (
            json.dumps({"decisao": "permitida", "confianca": 0.99}) if "Classificas produtos" in sistema
            else "outro" if "intencao" in sistema else "nenhum" if "opcoes" in sistema else "ok"
        )
        return 200, {
            "id": "ensaio", "object": "chat.completion", "model": corpo.get("model"),
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": palavra}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
        }


# -------------------------------------------------------------- o Chatwoot


class ChatwootComPlataforma(ChatwootFalso):
    """O `ChatwootFalso` das jornadas mais a Platform API, que cria a conta de cada loja (KAM-448, KAM-530).

    As formas sao as do `packages/core-ts/tests/atendimento.apoio.ts`, lidas no codigo do Chatwoot 4.18.
    """

    def __init__(self, da_plataforma: str) -> None:
        self.da_plataforma = da_plataforma
        self.contas: dict[int, dict] = {}
        self.utilizadores: dict[int, dict] = {}
        self.caixas: dict[int, dict] = {}
        self.bots: dict[int, dict] = {}
        self.erros: list[str] = []
        self._seguinte = 4000
        super().__init__()

    def _tratador(self):
        falso = self

        class Tratador(super()._tratador()):
            def _da_plataforma(self) -> bool:
                """`True` se o pedido era de criar ou ligar uma conta, e ficou respondido."""
                partes = self.path.split("?")[0].strip("/").split("/")
                plataforma = partes[0] == "platform"
                partes = partes[3:] if plataforma else partes[4:]
                if not plataforma and partes[0] not in ("inboxes", "agent_bots"):
                    return False
                corpo = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                credencial = self.headers.get("api_access_token")
                conta = None if plataforma else int(self.path.split("/")[4])
                with falso._bloqueio:
                    estado, resposta = falso._plataforma(self.command, conta, partes, credencial, corpo)
                self._responder(estado, resposta)
                return True

            def do_GET(self) -> None:  # noqa: N802
                if not self._da_plataforma():
                    super().do_GET()

            def do_POST(self) -> None:  # noqa: N802
                if not self._da_plataforma():
                    super().do_POST()

            def do_DELETE(self) -> None:  # noqa: N802
                self._da_plataforma()

        return Tratador

    def _id(self) -> int:
        self._seguinte += 1
        return self._seguinte

    def _plataforma(self, metodo: str, conta: int | None, partes: list[str], credencial: str | None, corpo: dict) -> Resposta:
        if conta is None and credencial != self.da_plataforma:
            return 401, {}
        if conta is not None and credencial not in {self.utilizadores[u]["token"] for u in self.contas[conta]["utilizadores"]}:
            return 401, {}
        tipo, qual, sub = (*partes, None, None)[:3]
        guardados = {"users": self.utilizadores, "accounts": self.contas, "agent_bots": self.bots, "inboxes": self.caixas}[tipo]
        if metodo == "GET" and qual is not None:
            return (200, self._dito(tipo, int(qual), conta)) if int(qual) in guardados else (404, {})
        if metodo == "GET":
            ditos = [self._dito(tipo, i, conta) for i, g in guardados.items() if conta is None or g["account_id"] == conta]
            return 200, {"payload": ditos} if tipo == "inboxes" else ditos
        if (tipo, sub) == ("accounts", "account_users"):
            self.contas[int(qual)]["utilizadores"].append(int(corpo["user_id"]))
            return 200, {}
        if (tipo, sub) == ("inboxes", "set_agent_bot"):
            self.caixas[int(qual)]["bot"] = int(corpo["agent_bot"])
            return 200, {}
        if (metodo, tipo, sub) == ("DELETE", "accounts", None):
            return (200, {}) if self.contas.pop(int(qual), None) else (404, {})
        if metodo != "POST" or qual is not None:
            self.erros.append(f"rota do Chatwoot por simular: {metodo} {'/'.join(partes)}")
            return 500, {}
        novo = self._id()
        acaso = secrets.token_hex(12)
        guardados[novo] = {
            "users": lambda: {"email": corpo["email"], "token": f"utilizador-{acaso}"},
            "accounts": lambda: {"name": corpo["name"], "utilizadores": []},
            "agent_bots": lambda: {"name": corpo["name"], "account_id": int(corpo["account_id"]), "token": f"bot-{acaso}",
                                   "segredo": f"segredo-{acaso}", "saida": corpo["outgoing_url"]},
            "inboxes": lambda: {"name": corpo["name"], "account_id": conta, "channel_type": "Channel::Api", "bot": None},
        }[tipo]()
        return 200, self._dito(tipo, novo, conta)

    def _dito(self, tipo: str, qual: int, conta: int | None) -> dict:
        """O que cada rota mostra. O segredo do *bot* so se le por dentro da conta."""
        if tipo == "users":
            contas = [{"id": i, "name": c["name"]} for i, c in self.contas.items() if qual in c["utilizadores"]]
            return {"id": qual, "access_token": self.utilizadores[qual]["token"], "accounts": contas}
        if tipo == "agent_bots":
            b = self.bots[qual]
            return {"id": qual, "secret": b["segredo"]} if conta is not None else {
                "id": qual, "name": b["name"], "account_id": b["account_id"], "access_token": b["token"]}
        if tipo == "inboxes":
            return {"id": qual, "name": self.caixas[qual]["name"], "channel_type": "Channel::Api"}
        return {"id": qual, "name": self.contas[qual]["name"]}
