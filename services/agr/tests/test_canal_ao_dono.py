"""O que o assistente diz ao dono do numero da loja (KAM-441): os mesmos casos que provam a pagina «Canal» do painel."""

from __future__ import annotations

import datetime
import json
import re
import unittest
from pathlib import Path

from kamba_agr.eventos import canal_ao_dono as c

RAIZ = Path(__file__).resolve().parents[3]
CASOS = json.loads((RAIZ / "packages/core-ts/tests/fixtures/avisos_do_numero.json").read_text(encoding="utf-8"))
AGORA = datetime.datetime.fromisoformat(CASOS["agora"])


class TestOQueSeDiz(unittest.TestCase):
    def test_os_casos_do_painel(self) -> None:
        for caso in CASOS["casos"]:
            with self.subTest(caso["nome"]):
                que, ate = c.que_aviso(caso["estado"], caso["motivo"], caso["avisos"], AGORA)
                # Sem aviso, a pagina cala-se e a mensagem diz que esta tudo bem: so sai porque alguma coisa mudou.
                self.assertEqual(que, caso["que"] or "normal")
                self.assertEqual(ate, caso["ate"] and datetime.datetime.fromisoformat(caso["ate"]))

    def test_um_canal_que_a_kamba_parou_nao_se_diz_aqui(self) -> None:
        for estado in ("suspenso", "encerrado"):
            self.assertEqual(c.que_aviso(estado, None, {"conta": CASOS["casos"][1]["avisos"]["conta"]}, AGORA)[0], None)

    def test_ha_um_texto_por_aviso_e_o_painel_tem_os_mesmos(self) -> None:
        pagina = (RAIZ / "services/onboarding-web/src/painel/pagina.ts").read_text(encoding="utf-8")
        corpo = pagina.split("export const TEXTOS_DO_NUMERO", 1)[1].split("};", 1)[0]
        self.assertEqual({*re.findall(r"^  (\w+):$", corpo, re.M), "normal"}, set(c.TEXTOS_DO_NUMERO))
        # O `{ate}` esta nos mesmos dois lados.
        no_painel = {n for n, t in re.findall(r"^  (\w+):\n\s+\"(.*)\",$", corpo, re.M) if "{ate}" in t}
        self.assertEqual(no_painel, {n for n, t in c.TEXTOS_DO_NUMERO.items() if "{ate}" in t})
