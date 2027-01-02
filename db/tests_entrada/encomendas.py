"""O COM a servir encomendas, para as suites que o correm como processo (KAM-451, KAM-452)."""

from __future__ import annotations

import base64
import json
import secrets
import urllib.error
import urllib.request
import uuid

import ligacao
from tests import factories
from tests.base import ComBase
from tests_entrada import node
from tests_entrada.test_entrada import ARRANQUE, _sonda, esperar_por, porta_livre

CREDENCIAL_DO_COM = f"ensaio-com-{secrets.token_hex(8)}"
SKU = "ARR-5"
PRECO = 1_250_000
#: O tecto manual da loja, folgado: um caso baixa-o para medir a recusa.
TECTO = 10**9


def segredo(kid: str) -> str:
    return f"{kid}:{base64.b64encode(secrets.token_bytes(32)).decode()}"


SEGREDO = segredo("v1")


class EncomendasDoCom(ComBase):
    """O `server.ts` do COM contra a base do *gate*, com uma loja, um contacto e uma oferta."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.processos: list = []
        cls.addClassCleanup(lambda: [p.parar() for p in cls.processos if p.vivo()])
        cls.admin = ligacao.ligar("admin")
        cls.admin.autocommit = True
        cls.addClassCleanup(cls.admin.close)
        cls.segredos = {"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO}
        cls.com = cls.lancar_com(cls.segredos)

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        porta = porta_livre()
        com = node.lancar(
            "services/com",
            "src/server.ts",
            {
                "KAMBA_COM_DB_URL": node.url_da_base("app"),
                **segredos,
                "KAMBA_SECRET_COM_INTERNAL_TOKEN": CREDENCIAL_DO_COM,
                "COM_RESERVA_NA_CRIACAO": "1",
                "KAMBA_ENV": "dev",
                "PORT": str(porta),
                "HOST": "127.0.0.1",
            },
            "com-encomendas",
            porta=porta,
        )
        cls.processos.append(com)
        if not esperar_por(lambda: _sonda(porta), ARRANQUE):
            raise AssertionError(f"o com nao comecou a responder{com.diagnostico()}")
        return com

    def setUp(self) -> None:
        super().setUp()
        self.cursor = self.admin.cursor()
        self.nova_loja()

    def nova_loja(self) -> None:
        """Uma loja com uma unidade em stock. Os pedidos seguintes sao dela."""
        self.tenant = factories.tenant(self.cursor)
        factories.entitlement(self.cursor, self.tenant, modulo="pagamentos", limites={"manual_max_minor": TECTO})
        # Sem nivel de confianca a loja nao cria encomendas (KAM-439).
        factories.confianca(self.cursor, self.tenant, tecto=TECTO)
        self.contacto = factories.contacto(self.cursor, self.tenant)
        self.cursor.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, "
            "  stock_quantidade, estado) VALUES (%s, %s, 'Arroz 5 kg', 'fixo', %s, 'garantido', 1, 'publicado')",
            (self.tenant, SKU, PRECO),
        )

    # ---------------------------------------------------------------- o COM

    def chamar(self, rota: str, corpo: dict, com=None, actor: str = "agente",
               ident: str = "agr-ensaio") -> tuple[int, dict]:
        pedido = urllib.request.Request(
            f"http://127.0.0.1:{(com or self.com).porta}/internal/{rota}",
            data=json.dumps({**corpo, "actor": {"kind": actor, "id": ident}, "trace_id": uuid.uuid4().hex}).encode(),
            method="POST",
            headers={
                "content-type": "application/json",
                "x-kamba-interno": CREDENCIAL_DO_COM,
                "x-kamba-tenant": self.tenant,
            },
        )
        try:
            with urllib.request.urlopen(pedido, timeout=30) as resposta:
                return resposta.status, json.loads(resposta.read())
        except urllib.error.HTTPError as erro:
            return erro.code, json.loads(erro.read() or b"{}")

    def confirmacao(self) -> dict:
        """O corpo do `create-order` de um carrinho proposto: o que o AGR repete a letra."""
        rascunho = {
            "contact_id": self.contacto, "draft_id": f"d-{uuid.uuid4().hex[:12]}", "draft_version": 1,
            "entrega_modo": "levantamento", "linhas": [{"sku": SKU, "qty": 1}],
        }
        codigo, proposta = self.chamar("propose-cart", rascunho)
        self.assertEqual(codigo, 200, proposta)
        return {
            **rascunho,
            "cart_id": proposta["valor"]["cart_id"],
            "total_esperado_minor": proposta["valor"]["total_minor"],
        }

    def criar(self, corpo: dict, com=None) -> dict:
        codigo, resposta = self.chamar("create-order", corpo, com)
        self.assertEqual(codigo, 200, f"{resposta}{(com or self.com).diagnostico()}")
        return resposta["valor"]

    def recusa(self, corpo: dict) -> str:
        codigo, resposta = self.chamar("create-order", corpo)
        self.assertNotEqual(codigo, 200, resposta)
        return resposta["erro"]

    # --------------------------------------------------------------- a base

    def oferta(self, **campos) -> None:
        for coluna, valor in campos.items():
            self.cursor.execute(
                f"UPDATE platform.offer_terms SET {coluna} = %s WHERE tenant_id = %s AND sku = %s",
                (valor, self.tenant, SKU),
            )

    def tecto(self, valor: int) -> None:
        self.cursor.execute(
            "UPDATE platform.entitlements SET limites = %s::jsonb WHERE tenant_id = %s",
            (json.dumps({"manual_max_minor": valor}), self.tenant),
        )

    def contar(self, tabela: str) -> int:
        self.cursor.execute(f"SELECT count(*) FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))
        return int(self.cursor.fetchone()[0])

    def recibos(self) -> list[str]:
        self.cursor.execute("SELECT estado FROM platform.order_intents WHERE tenant_id = %s", (self.tenant,))
        return [linha[0] for linha in self.cursor.fetchall()]
