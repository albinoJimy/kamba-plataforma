"""O AGR como processo (`python -m kamba_agr`, o `CMD` do Dockerfile) contra a base.

Nenhum outro ensaio lanca este processo: o `tests_agr` do gate 8 prova as
trancas e as consultas por ligacao directa, e o `services/agr/tests` monta a
aplicacao dentro do processo de ensaio. O arranque do AGR e a parte que nenhum
deles ve, e e onde ele fala com a base antes de abrir a porta: o *checkpointer*
com o papel `kamba_agr`, os privilegios do `kamba_app` em `platform.tool_audit`
e o `INSERT` em `dat.llm_call_log` — cada uma com o seu codigo de saida. Um
`/healthz` que responde prova que as tres passaram contra a base real.

A API interna fica fechada a quem nao tem a credencial: e o controlo de que a
superficie que se mede e a de producao, montada, e nao uma sonda solta.
"""

from __future__ import annotations

import secrets

from tests_integracao.base import ComServico, lancar_python, pedir, porta_livre

CREDENCIAL = f"gate5-agr-{secrets.token_hex(12)}"


class TestOAgrContraABase(ComServico):
    SERVICO = "agr"

    @classmethod
    def arrancar(cls) -> None:
        cls.porta = porta_livre()
        cls.agr = lancar_python(
            "kamba_agr",
            {
                "KAMBA_ENV": "dev",
                "KAMBA_SECRET_AGR_INTERNAL_TOKEN": CREDENCIAL,
                "KAMBA_SECRET_COM_INTERNAL_TOKEN": secrets.token_hex(16),
                "PORT": str(cls.porta),
                "HOST": "127.0.0.1",
            },
            "agr",
            cls.porta,
        )
        cls.processos.append(cls.agr)
        cls.esperar_que_responda(cls.agr, cls.porta)

    def test_o_healthz_cumpre_o_contrato(self) -> None:
        self.assertHealthzConforme(self.porta)

    def test_a_api_interna_recusa_sem_a_credencial(self) -> None:
        codigo, _ = pedir(
            "POST",
            self.porta,
            "/internal/turn",
            corpo=b"{}",
            cabecalhos={"content-type": "application/json", "x-kamba-interno": "errada"},
        )
        self.assertEqual(codigo, 401)
