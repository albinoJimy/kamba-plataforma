"""Os moldes e o guiao que gera os segredos no no (KAM-294)."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from k3s_staging import fonte, valores

RAIZ = Path(__file__).resolve().parents[3]
SERVICOS = fonte.ler(RAIZ)
CLASSIFICACAO = valores.Classificacao(RAIZ, SERVICOS, valores.Configuracao(RAIZ))

#: Um `kubectl` falso: guarda os objectos num ficheiro JSON, e responde ao que o guiao pede.
KUBECTL_FALSO = textwrap.dedent('''
    import json, os, sys
    estado = os.environ["KAMBA_ESTADO"]
    dados = json.load(open(estado)) if os.path.exists(estado) else {"ambiente": "staging", "objectos": {}}
    args = sys.argv[1:]
    falha = os.environ.get("KAMBA_FALHA")
    if falha and falha in " ".join(args):
        sys.exit(1)
    def guardar():
        json.dump(dados, open(estado, "w"))
    if args[:1] == ["apply"]:
        objecto = json.loads(sys.stdin.read())
        dados["objectos"][objecto["kind"] + "/" + objecto["metadata"]["name"]] = objecto
        dados.setdefault("escritas", []).append(objecto["kind"])
        guardar()
    elif "kamba-staging-valores-nomes" in args:
        objecto = dados["objectos"].get("ConfigMap/kamba-staging-valores-nomes")
        print(objecto["data"]["versao"] if objecto else "", end="")
    elif "kamba-ambiente" in args:
        print(dados["ambiente"], end="")
    elif "secret" in args:
        objecto = dados["objectos"].get("Secret/kamba-staging-valores")
        print(json.dumps(objecto) if objecto else "", end="")
    elif "ingress" in args:
        print(dados.get("entrada", "exemplo.invalid"), end="")
''')


class Guiao(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        (self.pasta / "kubectl.py").write_text(KUBECTL_FALSO, encoding="utf-8")
        self.estado = self.pasta / "estado.json"

    def correr(self, ambiente: str = "staging", **ambiente_do_no: str) -> subprocess.CompletedProcess[str]:
        texto = valores.guiao(
            CLASSIFICACAO, ambiente, {"pais": "XX", "commit": "abc"}, [sys.executable, str(self.pasta / "kubectl.py")]
        )
        processo = {**os.environ, "KAMBA_ESTADO": str(self.estado), **ambiente_do_no}
        return subprocess.run([sys.executable, "-"], input=texto, capture_output=True, text=True, env=processo)

    def segredo(self) -> dict[str, str]:
        objecto = json.loads(self.estado.read_text())["objectos"]["Secret/kamba-staging-valores"]
        return {k: base64.b64decode(v).decode() for k, v in objecto["data"].items()}

    def marcar(self, ambiente: str) -> None:
        self.estado.write_text(json.dumps({"ambiente": ambiente, "objectos": {}}))


class TestGuiao(Guiao):
    def test_gera_todas_as_chaves_e_nao_as_imprime(self):
        r = self.correr()
        self.assertEqual(r.returncode, 0, r.stderr)
        segredo = self.segredo()
        self.assertEqual(set(segredo), set(CLASSIFICACAO.base))
        for nome, valor in segredo.items():
            if len(valor) >= 8:
                self.assertNotIn(valor, r.stdout + r.stderr, nome)
        self.assertIn("por preencher: ", r.stdout)
        self.assertEqual(segredo["CHATWOOT_FRONTEND_URL"], "https://exemplo.invalid")
        self.assertEqual(segredo["KAMBA_STORAGE_DESTINO_COUNTRY"], "XX")

    def test_a_segunda_corrida_guarda_o_que_la_esta(self):
        self.correr()
        antes = self.segredo()
        r = self.correr()
        self.assertEqual(self.segredo(), antes)
        geradas = sum(1 for t, _ in CLASSIFICACAO.base.values() if t == "gerado")
        self.assertIn(f"0 geradas e {geradas} mantidas", r.stdout)

    def test_as_de_terceiros_ficam_vazias_ou_vem_do_ambiente_do_no(self):
        terceiros = sorted(n for n, (t, _) in CLASSIFICACAO.base.items() if t == "terceiro")
        self.assertIn("KAMBA_SECRET_META_APP_SECRET", terceiros)
        r = self.correr()
        self.assertIn(", ".join(terceiros), r.stdout)
        self.assertEqual({n: self.segredo()[n] for n in terceiros}, dict.fromkeys(terceiros, ""))
        self.correr(**{terceiros[0]: "dada-pelo-cofre"})
        self.assertEqual(self.segredo()[terceiros[0]], "dada-pelo-cofre")

    def test_as_formas_que_os_servicos_exigem(self):
        self.correr()
        segredo = self.segredo()
        for nome, (tipo, forma) in CLASSIFICACAO.base.items():
            if tipo != "gerado":
                continue
            with self.subTest(nome, forma=forma):
                exigida = valores.env_dev.forma(nome)
                if forma == "sk":
                    self.assertRegex(segredo[nome], r"^sk-[0-9a-f]{64}$")
                elif exigida is not None:
                    self.assertIsNone(exigida[1](segredo[nome]))
                else:
                    self.assertRegex(segredo[nome], r"^[0-9a-f]{64}$")
                # Letras e algarismos: o registo redigido do `aplicar` tapa so esses.
                self.assertRegex(segredo[nome], r"[0-9]")
                self.assertRegex(segredo[nome], r"[A-Za-z]")

    def test_recusa_outro_cluster_e_outro_pedido_antes_de_escrever(self):
        for marca in ("prod", "dev", ""):
            with self.subTest(marca):
                self.marcar(marca)
                r = self.correr()
                self.assertEqual(r.returncode, 2)
                self.assertIn(f"`{marca or 'nenhum'}`", r.stderr)
                self.assertNotIn("escritas", json.loads(self.estado.read_text()))
        self.marcar("staging")
        r = self.correr(ambiente="prod")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("escritas", json.loads(self.estado.read_text()))

    def test_os_nomes_e_a_versao_ao_lado_sem_valores(self):
        self.correr()
        nomes = json.loads(self.estado.read_text())["objectos"]["ConfigMap/kamba-staging-valores-nomes"]["data"]
        self.assertEqual((set(nomes["nomes"].split()), nomes["versao"]), (set(CLASSIFICACAO.base), "1"))
        self.correr()
        nomes = json.loads(self.estado.read_text())["objectos"]["ConfigMap/kamba-staging-valores-nomes"]["data"]
        self.assertEqual(nomes["versao"], "1", "sem mudanca, a versao fica")
        self.correr(**{"KAMBA_SECRET_META_APP_SECRET": "dada-pelo-cofre"})
        nomes = json.loads(self.estado.read_text())["objectos"]["ConfigMap/kamba-staging-valores-nomes"]["data"]
        self.assertEqual(nomes["versao"], "2", "um valor que muda sobe a versao")

    def test_um_valor_vazio_guardado_gera_se_outra_vez(self):
        self.correr()
        dados = json.loads(self.estado.read_text())
        segredo = dados["objectos"]["Secret/kamba-staging-valores"]["data"]
        segredo["KAMBA_SECRET_AGR_INTERNAL_TOKEN"] = ""
        self.estado.write_text(json.dumps(dados))
        self.correr()
        self.assertTrue(self.segredo()["KAMBA_SECRET_AGR_INTERNAL_TOKEN"])

    def test_cada_leitura_ou_escrita_que_falha_para_sem_escrever_o_resto(self):
        """Uma leitura do Secret que falhe nao pode passar por «nao ha», senao gerava as senhas outra vez."""
        self.correr()
        antes = self.segredo()
        for falha in ("get secret", "get ingress", "get configmap kamba-staging-valores-nomes"):
            with self.subTest(falha):
                r = self.correr(KAMBA_FALHA=falha)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertEqual(self.segredo(), antes)
        for falha in ("apply",):
            with self.subTest(falha):
                self.assertEqual(self.correr(KAMBA_FALHA=falha).returncode, 1)
        self.marcar("staging")
        self.assertEqual(self.correr(KAMBA_FALHA="kamba-ambiente").returncode, 2)

    def test_a_entrada_que_hoje_nao_se_le_guarda_a_de_ontem(self):
        self.correr()
        dados = json.loads(self.estado.read_text())
        dados["entrada"] = ""
        self.estado.write_text(json.dumps(dados))
        self.correr()
        self.assertEqual(self.segredo()["CHATWOOT_FRONTEND_URL"], "https://exemplo.invalid")

    def test_corre_em_python_3_8(self):
        """O no tem Python 3.8: nada de sintaxe mais nova no guiao."""
        import ast

        texto = valores.guiao(CLASSIFICACAO, "staging", {}, ["k"])
        ast.parse(texto, feature_version=(3, 8))


@unittest.skipIf(shutil.which("sh") is None, "sem `sh` nesta maquina")
class TestMoldes(unittest.TestCase):
    """O molde carregado por um `sh` verdadeiro, como o lancador de `prod` o carrega."""

    def carregar(self, servico: str, sem: str = "") -> subprocess.CompletedProcess[str]:
        texto, chaves = valores.molde(SERVICOS[servico], CLASSIFICACAO)
        pasta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, pasta)
        dentro = pasta / "valores"
        dentro.mkdir()
        for nome in chaves:
            (dentro / nome).write_text("" if nome == sem else f"v-{nome}", encoding="utf-8")
        molde = pasta / "segredos.env"
        molde.write_text(texto.replace(valores.PASTA, dentro.as_posix()), encoding="utf-8", newline="\n")
        return subprocess.run(
            ["sh", "-c", f'set -eu; set -a; . "{molde.as_posix()}"; set +a; env'],
            capture_output=True, text=True, env={"PATH": os.environ.get("PATH", "")},
        )

    def test_o_gwy_recebe_o_que_o_compose_lhe_da(self):
        r = self.carregar("gwy")
        self.assertEqual(r.returncode, 0, r.stderr)
        ambiente = dict(x.split("=", 1) for x in r.stdout.splitlines() if "=" in x)
        self.assertEqual(ambiente["KAMBA_QUEUE_URL"], "redis://:v-KAMBA_SECRET_QUEUE_PASSWORD@queue:6379")
        self.assertEqual(ambiente["KAMBA_DATA_CLASS"], "synthetic")
        self.assertEqual(ambiente["KAMBA_SECRET_META_APP_SECRET_ANTERIOR"], "")
        # A senha da fila so entra no URL: nao fica no ambiente do processo.
        self.assertNotIn("KAMBA_SECRET_QUEUE_PASSWORD", ambiente)

    def test_a_cadeia_de_ligacao_monta_se_da_senha_do_papel(self):
        r = self.carregar("com")
        self.assertEqual(r.returncode, 0, r.stderr)
        ambiente = dict(x.split("=", 1) for x in r.stdout.splitlines() if "=" in x)
        self.assertEqual(
            ambiente["KAMBA_COM_DB_URL"],
            "postgresql://kamba_app:v-KAMBA_SECRET_" + "DB_APP_PASSWORD@postgres:5432/kamba_platform",
        )
        self.assertNotIn("KAMBA_SECRET_DB_APP_PASSWORD", ambiente)

    def test_o_pay_liga_se_com_os_dois_papeis_dele_e_nao_com_o_da_aplicacao(self):
        """KAM-288: o papel proprio para cobrar, e o estreito para os *callbacks*."""
        r = self.carregar("pay")
        self.assertEqual(r.returncode, 0, r.stderr)
        ambiente = dict(x.split("=", 1) for x in r.stdout.splitlines() if "=" in x)
        self.assertEqual(
            ambiente["KAMBA_PAY_DB_URL"],
            "postgresql://kamba_pay_encomendas:v-KAMBA_SECRET_" + "DB_PAY_ENCOMENDAS_PASSWORD"
            "@postgres:5432/kamba_platform",
        )
        self.assertEqual(
            ambiente["KAMBA_PAY_HOOKS_DB_URL"],
            "postgresql://kamba_pay_hooks:v-KAMBA_SECRET_" + "DB_PAY_HOOKS_PASSWORD@postgres:5432/kamba_platform",
        )
        self.assertNotIn("kamba_app", ambiente["KAMBA_PAY_DB_URL"] + ambiente["KAMBA_PAY_HOOKS_DB_URL"])
        self.assertNotIn("KAMBA_PAY_TENANTS", ambiente)

    def test_sem_uma_chave_exigida_o_arranque_recusa_e_diz_qual(self):
        r = self.carregar("gwy", sem="KAMBA_SECRET_META_APP_SECRET")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("KAMBA_SECRET_META_APP_SECRET", r.stderr)

    def test_cada_molde_carrega_com_todas_as_chaves(self):
        for nome, servico in SERVICOS.items():
            if servico.com_lancador:
                with self.subTest(nome):
                    r = self.carregar(nome)
                    self.assertEqual(r.returncode, 0, r.stderr)


class TestConverter(unittest.TestCase):
    def test_caracteres_do_sh_num_literal(self):
        lidos: set[str] = set()
        texto = valores._converter('a"b`c\d$$e ${KAMBA_X:-f"g}', CLASSIFICACAO, False, lidos)
        r = subprocess.run(["sh", "-c", f'X="{texto}"; printf %s "$X"'], capture_output=True, text=True)             if shutil.which("sh") else None
        if r is not None:
            self.assertEqual(r.stdout, 'a"b`c\d$e f"g')

    def test_uma_forma_que_nao_se_traduz_levanta(self):
        for modelo in ("${A:-${B}}", "x$A", "${A}$"):
            with self.subTest(modelo), self.assertRaises(fonte.FormaDesconhecida):
                valores._converter(modelo, CLASSIFICACAO, False, set())


class TestClassificacao(unittest.TestCase):
    def test_o_que_vai_ao_secret(self):
        tipos = {}
        for nome, (tipo, _) in CLASSIFICACAO.base.items():
            tipos.setdefault(tipo, set()).add(nome)
        self.assertEqual(tipos["do_no"], {"CHATWOOT_FRONTEND_URL", "KAMBA_STORAGE_DESTINO_COUNTRY", "KAMBA_COMMIT_SHA"})
        self.assertIn("KAMBA_SECRET_" + "DB_MIGRATOR_PASSWORD", tipos["gerado"])
        configuracao = valores.Configuracao(RAIZ)
        self.assertEqual(set(CLASSIFICACAO.base) & set(configuracao.valores), set())
        self.assertFalse(any(n.endswith("_DB_URL") for n in CLASSIFICACAO.base))
        self.assertFalse(any(n.endswith("_ANTERIOR") for n in CLASSIFICACAO.base))

    def test_o_molde_nao_leva_valores(self):
        """So nomes, literais da configuracao e o texto do compose."""
        configuracao = valores.Configuracao(RAIZ)
        for nome, servico in SERVICOS.items():
            if not servico.com_lancador:
                continue
            texto, _ = valores.molde(servico, CLASSIFICACAO)
            with self.subTest(nome):
                self.assertNotIn("stg1:", texto)
                for literal in configuracao.valores.values():
                    texto = texto.replace(literal, "")
                # Os nomes e o caminho deles nao sao valores.
                texto = __import__("re").sub(r"[A-Z][A-Z0-9_]+|/run/kamba/valores/", "", texto)
                self.assertNotRegex(texto, r"[A-Za-z0-9+/=_-]{24,}")


if __name__ == "__main__":
    unittest.main()
