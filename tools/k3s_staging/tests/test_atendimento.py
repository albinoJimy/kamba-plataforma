"""O provisionamento do atendimento no no (KAM-333): a platform app, a conta e os tokens no Secret."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from k3s_staging import atendimento, valores

RAIZ = Path(__file__).resolve().parents[3]

#: Um `kubectl` falso: o Secret e o ConfigMap num ficheiro JSON, e os dois servicos a responder ao `exec`.
KUBECTL = textwrap.dedent('''
    import json, os, sys
    estado = os.environ["KAMBA_ESTADO"]
    dados = json.load(open(estado))
    args = sys.argv[1:]
    def guardar():
        json.dump(dados, open(estado, "w"))
    if args[:1] == ["apply"]:
        objecto = json.loads(sys.stdin.read())
        if objecto["kind"] == "Secret":  # o preludio aplica o Namespace; so o Secret conta aqui
            # O `segredos` e dono das duas chaves: sem `--force-conflicts` o servidor recusa (medido).
            if "--force-conflicts" not in args:
                sys.exit(1)
            dados["aplicados"].append(objecto)
        if objecto["kind"] == "ConfigMap":
            if os.environ.get("KAMBA_FALHA_NOS_NOMES"):
                sys.exit(1)
            dados.update(objecto["data"])
        guardar()
    elif "kamba-staging-valores-nomes" in args:
        print(json.dumps({"data": {k: dados[k] for k in ("versao", "versoes") if k in dados}}), end="")
    elif "kamba-ambiente" in args:
        print("staging", end="")
    elif "secret" in args:
        print(json.dumps({"data": dados["segredo"]}), end="")
    elif "exec" in args:
        pedido = json.loads(sys.stdin.read())
        dados["execs"].append(args)
        guardar()
        if "deployment/chatwoot" in args:
            print(json.dumps({"platform_app": "criada"}))
        elif pedido["passo"] == "criar" and pedido.get("utilizador"):
            # A conta ja existe: o secret do bot le-se outra vez da API da conta (KAM-333).
            print(json.dumps({"origem": "existia", "conta": 7, "segredo": "sec-do-chatwoot"}))
        elif pedido["passo"] == "criar":
            print(json.dumps({"origem": "criada", "conta": {"accountId": 7}, "bot": "tok-bot-xyz",
                              "utilizador": "tok-uti-xyz", "segredo": "sec-do-chatwoot"}))
        else:
            print(json.dumps({"origem": "inserida"}))
''')


class TestAtendimento(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        (self.pasta / "kubectl.py").write_text(KUBECTL, encoding="utf-8")
        self.estado = self.pasta / "estado.json"

    def correr(self, segredo: dict[str, str]) -> subprocess.CompletedProcess[str]:
        dados = {k: base64.b64encode(v.encode()).decode() for k, v in segredo.items()}
        self.estado.write_text(json.dumps({"segredo": dados, "versao": "3", "aplicados": [], "execs": []}))
        texto = atendimento.guiao("staging", [sys.executable, str(self.pasta / "kubectl.py")])
        return subprocess.run(
            [sys.executable, "-"], input=texto, capture_output=True, text=True,
            env={**os.environ, "KAMBA_ESTADO": str(self.estado)},
        )

    def lido(self) -> dict:
        return json.loads(self.estado.read_text())

    def test_o_tenant_e_o_da_loja_de_ensaio(self):
        loja = (RAIZ / "db" / "loja_staging.py").read_text(encoding="utf-8")
        self.assertIn(f'TENANT = "{atendimento.TENANT}"', loja)

    def test_sem_o_token_da_plataforma_nao_toca_em_nada(self):
        r = self.correr({atendimento.SECRET_DO_BOT: "s" * 32})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual((self.lido()["execs"], self.lido()["aplicados"]), ([], []))

    def test_cria_a_conta_e_poe_os_tokens_no_secret_sem_os_imprimir(self):
        r = self.correr({atendimento.PLATAFORMA: "p" * 32, atendimento.SECRET_DO_BOT: "s" * 32})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        estado = self.lido()
        (parcial,) = estado["aplicados"]
        self.assertEqual(parcial["metadata"]["name"], valores.SEGREDO)
        dados = {k: base64.b64decode(v).decode() for k, v in parcial["data"].items()}
        self.assertEqual(dados, {atendimento.BOT: "tok-bot-xyz", atendimento.UTILIZADOR: "tok-uti-xyz",
                                 atendimento.SECRET_DO_BOT: "sec-do-chatwoot"})
        self.assertEqual(estado["versao"], "4")
        # KAM-610: so as tres sobem; a que ja la estava fica com o numero de antes.
        self.assertEqual(json.loads(estado["versoes"])["chaves"], {**dict.fromkeys(dados, 4), atendimento.PLATAFORMA: 3})
        self.assertEqual(len(estado["execs"]), 3)
        for valor in ("tok-bot-xyz", "tok-uti-xyz", "sec-do-chatwoot", "p" * 32, "s" * 32):
            self.assertNotIn(valor, r.stdout + r.stderr)
        self.assertRegex(r.stdout, re.compile(r"conta 7 criada"))


    def test_sem_subir_o_numero_nao_se_escreve_o_valor(self):
        """KAM-610: escrito o valor e por subir o numero, a repeticao nao via mudanca, e ninguem se reiniciava."""
        os.environ["KAMBA_FALHA_NOS_NOMES"] = "1"
        self.addCleanup(os.environ.pop, "KAMBA_FALHA_NOS_NOMES")
        r = self.correr({atendimento.PLATAFORMA: "p" * 32, atendimento.SECRET_DO_BOT: "s" * 32})
        self.assertEqual((r.returncode, self.lido()["aplicados"]), (1, []))
        self.assertIn("orfa", r.stdout + r.stderr)

    def test_com_a_conta_criada_o_secret_do_chatwoot_substitui_o_do_secret(self):
        """KAM-333: o Chatwoot ignora o secret que se lhe manda; o que vale e o dele."""
        tokens = {atendimento.PLATAFORMA: "p" * 32, atendimento.BOT: "b" * 32, atendimento.UTILIZADOR: "u" * 32}
        r = self.correr({**tokens, atendimento.SECRET_DO_BOT: "s" * 32})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (parcial,) = self.lido()["aplicados"]
        self.assertEqual({k: base64.b64decode(v).decode() for k, v in parcial["data"].items()},
                         {atendimento.SECRET_DO_BOT: "sec-do-chatwoot"})
        self.assertEqual(self.lido()["versao"], "4")
        self.assertNotIn("sec-do-chatwoot", r.stdout + r.stderr)
        r = self.correr({**tokens, atendimento.SECRET_DO_BOT: "sec-do-chatwoot"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.lido()["aplicados"], self.lido()["versao"]), ([], "3"))


if __name__ == "__main__":
    unittest.main()
