"""Uma chave de ensaio que assina pedidos da pagina dos gestores, como o navegador os manda (KAM-654)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import bootstrap
import ligacao
import pg8000.dbapi

PAGINA = "https://gestao.exemplo.test:8443"
DECIDIR = "SELECT platform.gestao_decidir(%s, %s, %s, %s, %s, %s)"
MOTIVO = "falei com o dono hoje"


def b64url(octetos: bytes) -> str:
    return base64.urlsafe_b64encode(octetos).rstrip(b"=").decode("ascii")


def numero(ha_s: float = 0) -> str:
    """Um numero como os do porteiro: a hora em milissegundos, acaso e selo."""
    return b64url(int((time.time() - ha_s) * 1000).to_bytes(8, "big") + os.urandom(48))


def _openssl(*argumentos: str, entrada: bytes | None = None) -> bytes:
    return subprocess.run(["openssl", *argumentos], input=entrada, capture_output=True, check=True).stdout


class Chave:
    """Um par P-256 que so vive no ensaio."""

    def __init__(self) -> None:
        self._privada = _openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256")
        self.publica = _openssl("pkey", "-pubout", "-outform", "DER", entrada=self._privada)
        self.credencial = b64url(os.urandom(32))

    def linha(self, pessoa: str, perfil: str = "pagamentos") -> str:
        """A linha dela na lista do servidor."""
        return f"{pessoa} {perfil} {self.credencial} -7 {b64url(self.publica)}"

    def assinar(self, pedido: str, *, pagina: str = PAGINA, marcas: int = 5) -> tuple:
        """Os argumentos da `gestao_decidir`."""
        cliente = json.dumps({"type": "webauthn.get", "challenge": b64url(hashlib.sha256(pedido.encode()).digest()),
                              "origin": pagina, "crossOrigin": False}).encode()
        nome = pagina.split("://")[1].split(":")[0]
        autenticador = hashlib.sha256(nome.encode()).digest() + bytes([marcas]) + bytes(4)
        with tempfile.NamedTemporaryFile() as chave:
            Path(chave.name).write_bytes(self._privada)
            assinatura = _openssl("dgst", "-sha256", "-sign", chave.name,
                                  entrada=autenticador + hashlib.sha256(cliente).digest())
        return pedido, self.credencial, self.publica, cliente, autenticador, assinatura


def ligar_do_porteiro(caso: unittest.TestCase):
    destino = ligacao.alvo()
    conexao = pg8000.dbapi.connect(
        user=bootstrap.PAPEL_DO_PORTEIRO, password=os.environ[bootstrap.VARIAVEL_DO_PAPEL_DO_PORTEIRO],
        host=destino.host, port=destino.porta, database=destino.base, application_name="kamba-db:ensaio-porteiro")
    caso.addCleanup(conexao.close)
    return conexao


def limpar_assinaturas(cursor) -> None:
    """O que uma decisao deixa, e que recusa as descidas dos outros ensaios. A tabela das assinaturas so cresce."""
    cursor.execute("ALTER TABLE platform.gestao_assinaturas DISABLE TRIGGER USER")
    cursor.execute("DELETE FROM platform.gestao_assinaturas")
    cursor.execute("ALTER TABLE platform.gestao_assinaturas ENABLE TRIGGER USER")
    cursor.execute("DELETE FROM platform.gestao_entradas WHERE facto = 'assinou'")
    cursor.execute("DELETE FROM platform.payment_confirmation_suspensions WHERE operador = 'ana' AND levantado_at IS NULL")


class NaPagina:
    """Mistura-se num ensaio com `self.semente`: decide como a pagina, pelo papel do porteiro."""

    chave: Chave

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.chave = Chave()

    def setUp(self) -> None:
        super().setUp()
        self.porteiro = ligar_do_porteiro(self)
        self.addCleanup(limpar_assinaturas, self.semente)

    def pedido(self, lista: str, caso: str, resposta: str | None, **mais: object) -> str:
        """O texto que se assina, com o que a lista mostra agora."""
        self.semente.execute("SELECT platform.gestao_com_vista(%s)", (lista,))
        linha = next((l for l in self.semente.fetchone()[0] if l["id"] == caso), {})
        return json.dumps({
            "v": 3, "numero": numero(), "pessoa": "ana", "lista": lista, "caso": caso, "vista": linha.get("vista"),
            "loja": linha.get("loja"), "valor_minor": linha.get("valor_minor"), "moeda": linha.get("moeda"), "resposta": resposta,
            "verificado": True, "valor_visto_minor": None, "prova": None, "documento": None, "motivo": MOTIVO, **mais}, ensure_ascii=False, separators=(",", ":"))

    def decide(self, *argumentos: object) -> str:
        cursor = self.porteiro.cursor()
        try:
            cursor.execute(DECIDIR, argumentos)
            desfecho = cursor.fetchone()[0]
        except Exception:
            self.porteiro.rollback()
            raise
        self.porteiro.commit()
        return desfecho

    def na_pagina(self, lista: str, caso: str, resposta: str | None, **mais: object) -> str:
        return self.decide(*self.chave.assinar(self.pedido(lista, caso, resposta, **mais)))

    def rasto(self, loja: str) -> list[tuple]:
        """As linhas de auditoria de uma loja, com os ids iguais entre si."""
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity, entity_id FROM platform.audit_log "
            "WHERE tenant_id = %s AND actor_type = 'staff' ORDER BY id", (loja,))
        return [(*l[:4], re.sub(r"[0-9a-f-]{36}", "<id>", l[4])) for l in self.semente.fetchall()]


def so_as_sementes(classe: type) -> type:
    """A classe de outro ensaio com o que ela semeia, e sem os ensaios dela."""
    return type(f"Sementes{classe.__name__}", (classe,), {n: None for n in dir(classe) if n.startswith("test")})
