"""O ensaio do KAM-283: a mensagem, o botao e a encomenda, numa pilha de dev levantada.

    python db/ensaio_compra_dev.py --projecto nome [--env .env] [--relatorio r.json]

Com a pilha do `infra/compose/docker-compose.dev.yml` de pe, com o perfil
`consumidores`, e ja semeada (`db/semente_dev.py`, KAM-266). Entra por *webhooks*
assinados no GWY, como a Meta os manda, e le da base:

    a mensagem     «quero comprar arroz agulha» da uma resposta com o botao `confirm:`
    o botao        o toque nele cria **uma** encomenda e a resposta sai
    a repeticao    o segundo toque no mesmo botao nao cria outra
    sem LLM        o `dat.llm_call_log` fica como estava

Cada corrida e um contacto novo, com um numero da serie ficticia 999. Se a primeira
proposta nao der botao (numa maquina carregada o primeiro `propose_cart` pode
exceder o tecto), repete com outro contacto, ate `--tentativas`, e di-lo.

Nao corre no CI: precisa da pilha. O relatorio leva contagens e estados, e nenhum
identificador de encomenda, botao, numero nem segredo.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import secrets
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import semente_dev as semente  # noqa: E402

PEDIDO = "quero comprar arroz agulha"
DO_TENANT = f"tenant_id = '{semente.TENANT}'"


class Cliente:
    """Um contacto ficticio a escrever a loja."""

    def __init__(self, valores: dict[str, str]) -> None:
        self._segredo = valores["KAMBA_SECRET_META_APP_SECRET"].encode()
        self._url = f"http://127.0.0.1:{valores.get('GWY_PORT') or '3000'}/wa/webhook"
        self._numero = "999" + "".join(secrets.choice("0123456789") for _ in range(9))
        self._utilizador = "AO." + secrets.token_hex(12).upper()

    def _enviar(self, mensagem: dict) -> None:
        item = {
            "from": self._numero,
            "from_user_id": self._utilizador,
            "id": "wamid." + secrets.token_urlsafe(24),
            "timestamp": str(int(time.time())),
            **mensagem,
        }
        valor = {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "999000266001", "phone_number_id": semente.PHONE_NUMBER_ID},
            "contacts": [
                {"profile": {"name": "Cliente Ensaio"}, "user_id": self._utilizador, "wa_id": self._numero}
            ],
            "messages": [item],
        }
        corpo = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [{"id": semente.WABA_ID, "changes": [{"field": "messages", "value": valor}]}],
            }
        ).encode()
        assinatura = "sha256=" + hmac.new(self._segredo, corpo, hashlib.sha256).hexdigest()
        pedido = urllib.request.Request(
            self._url,
            data=corpo,
            method="POST",
            headers={"content-type": "application/json", "x-hub-signature-256": assinatura},
        )
        with urllib.request.urlopen(pedido, timeout=30) as resposta:
            if resposta.status != 200:
                raise RuntimeError(f"o GWY respondeu {resposta.status}")

    def escrever(self, texto: str) -> None:
        self._enviar({"type": "text", "text": {"body": texto}})

    def tocar(self, botao: str) -> None:
        self._enviar(
            {
                "type": "interactive",
                "interactive": {"type": "button_reply", "button_reply": {"id": botao, "title": "Confirmar"}},
            }
        )


class Base:
    def __init__(self, pilha: semente.Pilha, valores: dict[str, str]) -> None:
        self._pilha, self._valores = pilha, valores

    def ler(self, consulta: str) -> list[str]:
        r = self._pilha.correr(
            "exec", "-T", "postgres", "psql", "-U", self._valores["POSTGRES_USER"],
            "-d", self._valores["KAMBA_DB_NAME"], "-v", "ON_ERROR_STOP=1", "-At", "-c", consulta,
        )
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-400:])
        return [linha for linha in r.stdout.splitlines() if linha]

    def um(self, consulta: str) -> int:
        return int(self.ler(consulta)[0])

    def encomendas(self) -> int:
        return self.um(f"SELECT count(*) FROM platform.orders_mirror WHERE {DO_TENANT}")

    def contactos(self) -> set[str]:
        return set(self.ler(f"SELECT contact_id FROM platform.contacts WHERE {DO_TENANT}"))

    def esperar_contacto(self, antes: set[str], segundos: float) -> str | None:
        """O contacto que a primeira mensagem criou: as respostas leem-se por ele."""
        fim = time.monotonic() + segundos
        while time.monotonic() < fim:
            novos = self.contactos() - antes
            if novos:
                return novos.pop() if len(novos) == 1 else None
            time.sleep(3)
        return None

    def respostas(self, contacto: str) -> list[dict]:
        linhas = self.ler(
            "SELECT json_build_object('texto', texto, 'botoes', botoes, 'entregue', entregue_at IS NOT NULL) "
            f"FROM platform.agent_replies WHERE {DO_TENANT} AND contact_id = '{contacto}' ORDER BY criado_at"
        )
        return [json.loads(linha) for linha in linhas]

    def esperar_resposta(self, contacto: str, antes: int, segundos: float) -> dict | None:
        """A resposta que veio depois das `antes`, ja entregue ao Graph falso."""
        fim = time.monotonic() + segundos
        nova = None
        while time.monotonic() < fim:
            novas = self.respostas(contacto)[antes:]
            nova = novas[0] if novas else None
            if nova and nova["entregue"]:
                return nova
            time.sleep(3)
        return nova


def _ids(resposta: dict | None) -> list[str]:
    """Os identificadores dos botoes, seja a lista de textos ou de objectos."""
    botoes = (resposta or {}).get("botoes") or []
    return [str(b.get("id") if isinstance(b, dict) else b) for b in botoes]


def medir(base: Base, valores: dict[str, str], *, espera: float, tentativas: int) -> dict:
    r: dict[str, object] = {
        "encomendas_antes": base.encomendas(),
        "llm_antes": base.um("SELECT count(*) FROM dat.llm_call_log"),
    }
    botao, cliente, contacto = None, None, None
    for tentativa in range(1, tentativas + 1):
        cliente = Cliente(valores)
        conhecidos = base.contactos()
        cliente.escrever(PEDIDO)
        contacto = base.esperar_contacto(conhecidos, espera)
        proposta = base.esperar_resposta(contacto, 0, espera) if contacto else None
        confirmar = [b for b in _ids(proposta) if b.startswith("confirm:")]
        if len(confirmar) == 1:
            botao = confirmar[0]
            r["mensagem"] = {"tentativa": tentativa, "com_total": "Total:" in proposta["texto"], "saiu": proposta["entregue"]}
            break
    r["encomendas_da_proposta"] = base.encomendas() - r["encomendas_antes"]
    if botao is None or cliente is None or contacto is None:
        return r
    for nome in ("botao", "repeticao"):
        antes = len(base.respostas(contacto))
        cliente.tocar(botao)
        resposta = base.esperar_resposta(contacto, antes, espera) or {}
        r[nome] = {
            "encomendas": base.encomendas() - r["encomendas_antes"],
            "registado": "ficou registado" in resposta.get("texto", ""),
            "recusado": "ja nao esta valida" in resposta.get("texto", ""),
            "saiu": resposta.get("entregue", False),
        }
    r["llm_a_mais"] = base.um("SELECT count(*) FROM dat.llm_call_log") - r["llm_antes"]
    return r


def avaliar(r: dict) -> dict[str, bool]:
    return {
        "mensagem": r.get("mensagem", {}).get("com_total") is True
        and r["mensagem"]["saiu"] and r["encomendas_da_proposta"] == 0,
        "botao": r.get("botao") == {"encomendas": 1, "registado": True, "recusado": False, "saiu": True},
        "repeticao": r.get("repeticao") == {"encomendas": 1, "registado": False, "recusado": True, "saiu": True},
        "sem_llm": r.get("llm_a_mais") == 0,
    }


def main() -> int:
    analisador = argparse.ArgumentParser(description="O ensaio da compra em dois turnos (KAM-283)")
    analisador.add_argument("--projecto", required=True)
    analisador.add_argument("--env", type=Path, default=semente.RAIZ / ".env")
    analisador.add_argument("--espera", type=float, default=90, help="segundos a espera de cada resposta")
    analisador.add_argument("--tentativas", type=int, default=3)
    analisador.add_argument("--relatorio", type=Path, default=None)
    argumentos = analisador.parse_args()
    env = argumentos.env.resolve()
    valores = dict(semente._valores(env))
    pilha = semente.Pilha(env, valores, argumentos.projecto)
    semente.recusas_do_anfitriao(pilha)
    relatorio = medir(
        Base(pilha, valores), valores, espera=argumentos.espera, tentativas=argumentos.tentativas
    )
    criterios = avaliar(relatorio)
    relatorio["criterios"] = criterios
    texto = json.dumps(relatorio, indent=2, ensure_ascii=False)
    print(texto)
    if argumentos.relatorio:
        argumentos.relatorio.write_text(texto + "\n", encoding="utf-8", newline="\n")
    return 0 if all(criterios.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
