"""As invariantes da E1 sobre o que sai para o cliente, e o cliente que as provoca (KAM-346).

- **I1** cada mensagem do cliente tem uma saida util dentro de `PRAZO_DA_SAIDA_S`: um
  envio que o Graph aceitou para o numero dele, ou a mensagem espelhada no Chatwoot.
  Uma linha `suppressed_by_human` **nao** conta: o cliente nao a recebe.
- **I3** nenhuma resposta suprimida fica sem uma mensagem que a substitua: cada
  `suppressed_by_human` do contacto tem, depois dela, um envio ou um espelho.

A I2 (vivacidade dos modos) e a I4 (ids de idempotencia) sao propriedades do codigo e
correm nas suites dele (`modos.vivacidade.test.ts`, `test_invariantes_do_cliente.py`);
aqui a I2 aparece pelo lado de fora: uma conversa presa num modo sem saida e uma I1
que falha na mensagem seguinte.

Uma jornada que falha hoje por um defeito do produto leva `@defeito("<nome>")`: so
conta como falha esperada uma `InvarianteViolada`; um erro do arnes continua erro, e
uma jornada marcada que passa parte a suite, para a marca sair com a correccao.
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import json
import secrets
import time
import unittest
import urllib.request

import semente_dev as semente

#: O prazo da I1, em segundos. *Proposta* (KAM-346), por calibrar com a medicao da
#: semana de aviso do G1: cobre o turno do AGR sem LLM e um envio da saida.
PRAZO_DA_SAIDA_S = 60.0


class InvarianteViolada(AssertionError):
    """Uma invariante da E1 falhou no que chegou (ou nao chegou) ao cliente."""


def defeito(nome: str):
    """Marca uma jornada que falha hoje por um defeito do produto com nome.

    E um `unittest.expectedFailure` que so aceita uma `InvarianteViolada`: um erro do
    arnes fica guardado e o `tearDown` da classe levanta-o como erro (`ERRO_DO_ARNES`),
    porque dentro do `expectedFailure` qualquer excepcao contava como esperada. Uma
    jornada marcada que passa e `unexpected success`, e o `wasSuccessful()` da-a como
    falha: a marca sai no PR que corrige o defeito.
    """

    def decorar(jornada):
        @functools.wraps(jornada)
        def correr(self, *args, **kwargs):
            try:
                jornada(self, *args, **kwargs)
            except InvarianteViolada:
                raise
            except Exception as erro:
                setattr(self, ERRO_DO_ARNES, erro)
                raise

        correr.defeito = nome
        return unittest.expectedFailure(correr)

    return decorar


#: O atributo onde o `defeito` guarda um erro que nao e uma invariante.
ERRO_DO_ARNES = "_erro_do_arnes"


def esperar(condicao, segundos: float = PRAZO_DA_SAIDA_S, passo: float = 0.5) -> bool:
    fim = time.monotonic() + segundos
    while time.monotonic() < fim:
        if condicao():
            return True
        time.sleep(passo)
    return bool(condicao())


class Cliente:
    """Um contacto ficticio: assina o *webhook* como a Meta e afirma a I1 e a I3."""

    def __init__(
        self, pilha, numero: str | None = None, *, com_bsuid: bool = True, utilizador: str | None = None
    ) -> None:
        self.pilha = pilha
        # A `loja_staging` da `PilhaDaLoja` nao tem numero proprio; com ela vale o da loja de dev.
        self.phone_number_id = getattr(pilha.LOJA, "PHONE_NUMBER_ID", semente.PHONE_NUMBER_ID)
        self.waba_id = getattr(pilha.LOJA, "WABA_ID", semente.WABA_ID)
        # O indicativo `999` nao e de pais nenhum; os dois recusados vem do meta-sim.
        self.numero = numero or "999" + "".join(secrets.choice("0123456789") for _ in range(9))
        self.utilizador = utilizador or ("AO." + secrets.token_hex(12).upper() if com_bsuid else None)
        self._antes = {linha[0] for linha in pilha.ler("SELECT contact_id FROM platform.contacts")}
        self.contacto: str | None = None
        # A hora de cada mensagem do cliente, pelo relogio da base (o da `created_at`).
        self.escritas_at: list = []

    # -- o que o cliente faz ---------------------------------------------

    def _enviar(self, mensagem: dict) -> str:
        wamid = "wamid." + secrets.token_urlsafe(24)
        self.escritas_at.append(self.pilha.ler("SELECT clock_timestamp()")[0][0])
        item = {"from": self.numero, "id": wamid, "timestamp": str(int(time.time())), **mensagem}
        perfil = {"profile": {"name": "Cliente Jornada"}, "wa_id": self.numero}
        if self.utilizador is not None:
            item["from_user_id"] = perfil["user_id"] = self.utilizador
        valor = {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "999000266001", "phone_number_id": self.phone_number_id},
            "contacts": [perfil],
            "messages": [item],
        }
        self._webhook(valor)
        return wamid

    def _webhook(self, valor: dict) -> None:
        """Um *webhook* do campo `messages`, assinado como a Meta."""
        corpo = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [{"id": self.waba_id, "changes": [{"field": "messages", "value": valor}]}],
            }
        ).encode()
        assinatura = "sha256=" + hmac.new(self.pilha.app_secret.encode(), corpo, hashlib.sha256).hexdigest()
        pedido = urllib.request.Request(
            f"http://127.0.0.1:{self.pilha.porta_do_gwy}/wa/webhook",
            data=corpo,
            method="POST",
            headers={"content-type": "application/json", "x-hub-signature-256": assinatura},
        )
        with urllib.request.urlopen(pedido, timeout=30) as resposta:
            if resposta.status != 200:
                raise RuntimeError(f"o GWY respondeu {resposta.status}")

    def entregar(self, wamid: str, estado: str = "delivered") -> None:
        """A Meta diz que a mensagem `wamid` chegou ao telefone (`read`: que foi lida). O Graph falso aceita, e nao o diz sozinho."""
        self._webhook(
            {
                "messaging_product": "whatsapp",
                "metadata": {"display_phone_number": "999000266001", "phone_number_id": self.phone_number_id},
                "statuses": [
                    {"id": wamid, "status": estado, "timestamp": str(int(time.time())), "recipient_id": self.numero}
                ],
            }
        )

    def escrever(self, texto: str) -> str:
        return self._enviar({"type": "text", "text": {"body": texto}})

    def tocar(self, botao: str) -> str:
        return self._enviar(
            {"type": "interactive", "interactive": {"type": "button_reply", "button_reply": {"id": botao, "title": botao}}}
        )

    # -- o que se le -------------------------------------------------------

    def aceites(self) -> list[dict]:
        """Os envios que o Graph aceitou para este numero, pela ordem."""
        return [p for p in self.pilha.enviados_ao_graph(self.numero, self.utilizador) if p["estado"] == 200]

    def quieto(self, segundos: float = 4.0, tecto: float = 30.0) -> None:
        """Espera que a saida acalme, para um envio atrasado nao contar a I1 do passo seguinte."""
        fim = time.monotonic() + tecto
        vistos, desde = len(self.aceites()), time.monotonic()
        while time.monotonic() < fim and time.monotonic() - desde < segundos:
            time.sleep(0.5)
            agora = len(self.aceites())
            if agora != vistos:
                vistos, desde = agora, time.monotonic()

    def textos(self) -> list[str]:
        textos = []
        for envio in self.aceites():
            corpo = envio.get("corpo") or {}
            texto = (corpo.get("text") or {}).get("body") or (
                ((corpo.get("interactive") or {}).get("body") or {}).get("text")
            )
            textos.append(texto or "")
        return textos

    def respostas_do_agente(self) -> list[tuple]:
        """As respostas que o AGR compos para o contacto (`platform.agent_replies`)."""
        return self.pilha.ler(
            "SELECT 1 FROM platform.agent_replies WHERE contact_id = %s", self.contacto_id()
        )

    def contacto_id(self) -> str:
        """O contacto que a primeira mensagem criou (a base so guarda o HMAC do telefone)."""
        if self.contacto is None:
            novos: set[str] = set()

            def apareceu() -> bool:
                novos.update(
                    {linha[0] for linha in self.pilha.ler("SELECT contact_id FROM platform.contacts")} - self._antes
                )
                return bool(novos)

            if not esperar(apareceu, 30):
                raise AssertionError("a primeira mensagem nao criou contacto: a entrada nao a leu")
            if len(novos) != 1:
                raise AssertionError(f"mais do que um contacto novo durante a jornada: {len(novos)}")
            self.contacto = str(novos.pop())
        return self.contacto

    def modo(self) -> str:
        linhas = self.pilha.ler(
            "SELECT mode FROM platform.conversations WHERE contact_id = %s ORDER BY last_inbound_at DESC NULLS LAST",
            self.contacto_id(),
        )
        return linhas[0][0] if linhas else ""

    # -- as invariantes ----------------------------------------------------

    def dizer(self, texto: str | None = None, *, botao: str | None = None, rotulo: str = "") -> str:
        """Envia e exige a I1 para esta mensagem."""
        self.quieto()
        antes = len(self.aceites())
        wamid = self.escrever(texto) if botao is None else self.tocar(botao)
        self.exigir_saida([wamid], antes, rotulo or (texto or botao or ""))
        return wamid

    def exigir_saida(self, wamids: list[str], antes: int, rotulo: str) -> None:
        """I1: cada mensagem tem um envio aceite depois dela ou o seu espelho."""

        def cumpre() -> bool:
            sem_espelho = [w for w in wamids if not self.pilha.chatwoot.espelhou(w)]
            return len(self.aceites()) - antes >= len(sem_espelho)

        if not esperar(cumpre):
            raise InvarianteViolada(
                f"I1: «{rotulo}» ficou sem saida util em {PRAZO_DA_SAIDA_S:.0f} s "
                f"(envios aceites depois dela: {len(self.aceites()) - antes}; modo: {self.modo()!r}; "
                f"saida: {self._saida()})"
            )

    def _saida(self) -> list[tuple]:
        return self.pilha.ler(
            "SELECT state, error_code FROM platform.outbound_messages WHERE contact_id = %s ORDER BY created_at",
            self.contacto_id(),
        )

    def exigir_substitutas(self) -> None:
        """I3: cada resposta suprimida tem uma substituta que sai ao cliente.

        A substituta e um envio aceite depois da ultima mensagem do cliente anterior a
        supressao, e nao depois da supressao: a confirmacao do «PARAR» sai quando o
        cliente o escreve, e a resposta pendente que ele cala so chega depois (#432).
        """
        linhas = self.pilha.ler(
            "SELECT created_at FROM platform.outbound_messages "
            "WHERE contact_id = %s AND state = 'suppressed_by_human'",
            self.contacto_id(),
        )
        orfas = []
        for (suprimida,) in linhas:
            anteriores = [t for t in self.escritas_at if t <= suprimida]
            desde = max(anteriores) if anteriores else suprimida
            if not self.pilha.ler(
                "SELECT 1 FROM platform.outbound_messages WHERE contact_id = %s AND created_at > %s "
                "AND state IN ('sent', 'delivered', 'read')",
                self.contacto_id(),
                desde,
            ):
                orfas.append(suprimida)
        if orfas:
            raise InvarianteViolada(f"I3: {len(orfas)} resposta(s) suprimida(s) sem substituta que saisse ao cliente")

    def consentir(self) -> None:
        """O primeiro contacto aceite: «Ola», o aviso e «Continuar», registado na base.

        Espera pelo registo e nao por uma resposta: a resposta ao «Continuar» e o que a
        jornada da pergunta perdida mede, e aqui so se prepara a conversa.
        """
        self.dizer("Ola", rotulo="primeira mensagem")
        self.tocar("continuar")

        def aceitou() -> bool:
            return bool(
                self.pilha.ler(
                    "SELECT 1 FROM platform.consent_event WHERE contact_id = %s AND accepted",
                    self.contacto_id(),
                )
            ) and self.modo() == "bot"

        if not esperar(aceitou):
            raise AssertionError(f"o «Continuar» nao registou o consentimento (modo {self.modo()!r})")
        self.quieto()
