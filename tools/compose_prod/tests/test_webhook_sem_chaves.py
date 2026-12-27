"""O processo do *webhook* so tem o que o *webhook* pede (KAM-515).

O `gwy` e o processo mais exposto da pilha: recebe a Internet. Com o KAM-443 ganhou, em
`staging`, uma ligacao `kamba_batch`, a KEK dos *tokens* dos clientes e o *token* que os
escreve no cofre. Sairam para o `gwy-canais`. **A lista e do que pode ter, e nao do que nao
pode**: uma chave nova com outro nome tambem fica vermelha, e quem a puser aqui escreve
porque. Le os dois compose e os manifestos do k3s; os `import` do codigo le-os o
`services/gwy/tests/fronteira.test.ts`.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from compose_prod.tests import arranque_prod

RAIZ = Path(__file__).resolve().parents[3]
AMBIENTES = ("staging", "prod")

#: O que o `gwy` pode receber: a fila e os dois segredos com que confere a Meta.
CHAVES = {
    "KAMBA_SECRET_QUEUE_PASSWORD",
    "KAMBA_SECRET_META_APP_SECRET",
    "KAMBA_SECRET_META_APP_SECRET_ANTERIOR",
    "KAMBA_SECRET_META_VERIFY_TOKEN",
}
PODE = CHAVES | {
    "KAMBA_AMBIENTE", "KAMBA_COMMIT_SHA", "KAMBA_DATA_CLASS", "KAMBA_QUEUE_URL",
    "HOST", "PORT", "NODE_ENV", "NODE_USE_ENV_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
}
#: O que saiu dele, e que o `gwy-canais` tem de ter: o controlo de que se le alguma coisa.
SAIRAM = {
    "KAMBA_GWY_CANAIS_DB_URL",
    "KAMBA_SECRET_KEK_TOKEN_CLIENTE",
    "KAMBA_SECRET_DOPPLER_META_TOKENS_ESCRITA",
}

_NOME = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b|\b(?:HOST|PORT)\b")


def do_compose(texto: str, servico: str) -> set[str]:
    """Os nomes das variaveis do servico, e os que os valores delas interpolam."""
    nomes: set[str] = set()
    for bloco in arranque_prod.blocos(texto, servico):
        for nome, valor in bloco.items():
            nomes |= {nome} | set(re.findall(r"\$\{(\w+)", valor))
    return nomes - {"<<"}


def do_manifesto(texto: str) -> set[str]:
    """Os nomes no `env:`, no molde do lancador e no Secret montado, sem os comentarios."""
    linhas = [n for n in texto.splitlines() if not n.lstrip().startswith("#")]
    return set(_NOME.findall("\n".join(linhas).replace("\\n", "\n")))


def a_mais(nomes: set[str]) -> list[str]:
    return sorted(nomes - PODE)


def _compose(ambiente: str) -> str:
    return (RAIZ / f"infra/compose/docker-compose.{ambiente}.yml").read_text(encoding="utf-8")


def _manifesto(ambiente: str, servico: str) -> str:
    return (RAIZ / f"infra/k3s/{ambiente}/manifestos/{servico}.yaml").read_text(encoding="utf-8")


class TestWebhookSemChaves(unittest.TestCase):
    def test_o_gwy_so_tem_o_que_o_webhook_pede(self) -> None:
        for ambiente in AMBIENTES:
            with self.subTest(ambiente):
                do_gwy = do_compose(_compose(ambiente), "gwy")
                self.assertLessEqual(CHAVES, do_gwy, "a leitura do compose nao ve o bloco")
                self.assertEqual(a_mais(do_gwy), [])
                self.assertEqual(a_mais(do_manifesto(_manifesto(ambiente, "gwy"))), [])

    def test_controlo_o_gwy_canais_tem_as_tres_e_a_leitura_ve_as(self) -> None:
        self.assertLessEqual(SAIRAM, do_compose(_compose("staging"), "gwy-canais"))
        self.assertLessEqual(SAIRAM, do_manifesto(_manifesto("staging", "gwy-canais")))

    def test_o_gwy_canais_nao_recebe_o_que_e_so_do_webhook(self) -> None:
        nomes = do_compose(_compose("staging"), "gwy-canais")
        self.assertEqual(nomes & {"KAMBA_SECRET_META_VERIFY_TOKEN", "KAMBA_QUEUE_URL"}, set())

    def test_canario_cada_uma_de_volta_reprova(self) -> None:
        for ambiente in AMBIENTES:
            texto = _compose(ambiente)
            inicio = texto.index("\n  gwy:\n")
            ancora = "      KAMBA_AMBIENTE: "
            onde = texto.index(ancora, inicio)
            for nome, linha in (
                *((n, f"      {n}: ${{{n}:-}}\n") for n in sorted(SAIRAM)),
                ("KAMBA_OUTRA_CHAVE", "      KAMBA_OUTRA_CHAVE: x\n"),
                ("KAMBA_LOTE_DB_URL", "      PORT: ${KAMBA_LOTE_DB_URL:-}\n"),
            ):
                with self.subTest(ambiente, nome=nome):
                    fonte = texto.replace('      PORT: "3000"\n', "", 1) if "PORT:" in linha else texto
                    corte = onde if fonte is texto else fonte.index(ancora, inicio)
                    self.assertEqual(a_mais(do_compose(fonte[:corte] + linha + fonte[corte:], "gwy")), [nome])

    def test_canario_no_manifesto(self) -> None:
        for ambiente in AMBIENTES:
            texto = _manifesto(ambiente, "gwy") + '\n            - key: "KAMBA_SECRET_KEK_TOKEN_CLIENTE"\n'
            self.assertEqual(a_mais(do_manifesto(texto)), ["KAMBA_SECRET_KEK_TOKEN_CLIENTE"])


if __name__ == "__main__":
    unittest.main()
