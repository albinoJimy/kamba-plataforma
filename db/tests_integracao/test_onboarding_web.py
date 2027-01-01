"""O onboarding-web como processo (`services/onboarding-web/src/server.ts`) contra a base.

Nenhum outro ensaio lanca este processo: o `tests_lote` do gate 8 corre o
processo de lote por dentro do pacote, e nao o servidor. Sem
`ONBOARDING_APP_DB_URL` o servidor corre o registo **em memoria**, e por isso o
caso aqui da-lhe a ligacao `kamba_app` do compose de desenvolvimento e exige o
registo `registo_na_base` no arranque.

A ida escolhida e o `GET /entrar` com um convite valido: o desafio da prova de
trabalho mede a dificuldade pelos contadores da rede, e esses, com a base
ligada, leem-se da base (`AntiAbuso.dificuldadePara`). O convite cunha-se em
Python, pela biblioteca padrao, com o formato de
`packages/core-ts/src/inscricao/token.ts` — uma segunda implementacao, e nao o
modulo que se mede. Um convite forjado da 403, e e o controlo: sem ele, um 200
podia ser uma pagina que nao verifica nada.
"""

from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

import ligacao
from tests.portao import bg
from tests_entrada import node
from tests_integracao.base import (
    ComServico,
    chave_de_32,
    pedir,
    porta_livre,
    url_da_base,
)

#: `DOMINIO_DO_CONVITE` do `token.ts`, que separa este HMAC dos outros da chave.
DOMINIO_DO_CONVITE = b"kamba/onboarding/entrar/v1\x00"
ASSINATURA = secrets.token_bytes(32)


def _b64url(octetos: bytes) -> str:
    return base64.urlsafe_b64encode(octetos).rstrip(b"=").decode("ascii")


def convite(chave: bytes = ASSINATURA, validade_s: int = 3600) -> str:
    texto = f"convite.{int(time.time()) + validade_s}.{_b64url(secrets.token_bytes(8))}"
    assinatura = hmac.new(chave, DOMINIO_DO_CONVITE + texto.encode(), hashlib.sha256).digest()
    return f"{_b64url(texto.encode())}.{_b64url(assinatura)}"


def _kek(kid: str) -> str:
    return f"{kid}:{chave_de_32()}"


class TestOOnboardingWebContraABase(ComServico):
    SERVICO = "onboarding-web"

    @classmethod
    def arrancar(cls) -> None:
        cls.porta = porta_livre()
        cls.web = node.lancar(
            "services/onboarding-web",
            "src/server.ts",
            {
                "KAMBA_AMBIENTE": "dev",
                "KAMBA_ENV": "dev",
                "ONBOARDING_APP_DB_URL": url_da_base("app"),
                "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT": chave_de_32(),
                "KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA": base64.b64encode(ASSINATURA).decode(),
                "KAMBA_SECRET_PEPPER_SMS_DESTINO": chave_de_32(),
                "KAMBA_SECRET_KEK_TELEFONE_DO_CASO": _kek("gate5-tel"),
                "KAMBA_SECRET_KEK_DADOS_DO_CASO": _kek("gate5-dados"),
                "PORT": str(cls.porta),
                "HOST": "127.0.0.1",
            },
            "onboarding-web",
            porta=cls.porta,
        )
        cls.processos.append(cls.web)
        cls.esperar_que_responda(cls.web, cls.porta)

    def test_o_healthz_cumpre_o_contrato(self) -> None:
        self.assertHealthzConforme(self.porta)

    def test_o_registo_arrancou_na_base_e_nao_em_memoria(self) -> None:
        self.assertRegistou(self.web, "registo_na_base")

    def test_um_convite_valido_serve_o_desafio_lido_da_base(self) -> None:
        codigo, corpo = pedir("GET", self.porta, f"/entrar?c={convite()}")
        self.assertEqual(codigo, 200, f"{corpo[:300]!r}{self.web.diagnostico()}")

    def test_a_ligacao_que_a_consola_emite_serve(self) -> None:
        """KAM-649: o formato do convite esta escrito em dois sitios, a consola e o `token.ts`."""
        chave = base64.b64encode(ASSINATURA).decode("ascii")
        ate = (datetime.now(timezone.utc) + timedelta(days=bg.DIAS_DO_CONVITE_MAXIMO)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for origem in bg.ORIGENS_DO_CONVITE:
            with self.subTest(origem=origem):
                ligacao_ = bg.ligacao_do_convite(origem, ate, chave, "https://registo.exemplo.test")
                codigo, corpo = pedir("GET", self.porta, ligacao_.removeprefix("https://registo.exemplo.test"))
                self.assertEqual(codigo, 200, f"{corpo[:300]!r}{self.web.diagnostico()}")
        passada = bg.ligacao_do_convite("convite", "2026-01-01T00:00:00Z", chave, "https://registo.exemplo.test")
        self.assertEqual(pedir("GET", self.porta, passada.removeprefix("https://registo.exemplo.test"))[0], 403)

    def test_um_convite_forjado_responde_403(self) -> None:
        codigo, _ = pedir("GET", self.porta, f"/entrar?c={convite(secrets.token_bytes(32))}")
        self.assertEqual(codigo, 403)

    def test_com_a_base_presa_responde_ocupado_e_depois_serve(self) -> None:
        """KAM-539: mais pedidos presos do que ligacoes, e nenhum fica pendurado."""
        presa = ligacao.ligar("admin")
        self.addCleanup(presa.close)
        presa.cursor().execute("LOCK TABLE platform.onboarding_contador IN ACCESS EXCLUSIVE MODE")
        with concurrent.futures.ThreadPoolExecutor(10) as fios:
            pedidos = [fios.submit(pedir, "GET", self.porta, f"/entrar?c={convite()}") for _ in range(10)]
            self.assertEqual({p.result(timeout=15)[0] for p in pedidos}, {503}, self.web.diagnostico())
        self.assertIn("base_ocupada", {str(linha.get("error_code")).split(":")[0] for linha in self.web.linhas()})
        presa.rollback()
        codigo, corpo = pedir("GET", self.porta, f"/entrar?c={convite()}")
        self.assertEqual(codigo, 200, f"{corpo[:300]!r}{self.web.diagnostico()}")
