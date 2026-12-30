"""Os valores de producao: do cofre para o cluster, sem um valor a vista (KAM-574)."""

from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, cli, cofre, fonte, valores
from k3s_staging.ambiente import PROD

RAIZ = Path(__file__).resolve().parents[3]
SERVICOS = fonte.ler(RAIZ, PROD)
CLASSIFICACAO = valores.Classificacao(RAIZ, SERVICOS, valores.Configuracao(RAIZ, amb=PROD))
APP, VERIFICAR = *cofre.A_COMPARAR, "KAMBA_SECRET_META_VERIFY_TOKEN"
REFS = "meta_app_secret,meta_verify_token,proxypay_api_key"
DA_BASE = "POSTGRES_PASSWORD"

#: Um no a fingir: o `kubectl` com um ficheiro por estado, e as duas leituras do disco e do k3s.
NO_FALSO = textwrap.dedent('''
    import json, os, sys
    estado = os.environ["KAMBA_ESTADO"]
    dados = json.load(open(estado))
    args = sys.argv[1:]
    if args[0] == "cifra":
        print("Encryption Status: " + dados["cifra"] + "\\nServer Encryption Hashes: " + dados["resumos"])
    elif args[0] == "origem":
        print(dados["origem"].get(args[1], dados["origem"][""]))
    elif args[0] == "camadas":
        de = lambda c: {"name": "x", "type": c[0], "children": [de(x) for x in c[1:]]}
        print(json.dumps({"blockdevices": [de(dados["discos"][args[1]])]}))
    elif args[0] == "trocas":
        print("Filename Type Size Used Priority\\n" + dados["trocas"])
    elif args[0] == "get" and args[1] == "nodes":
        print(dados["nos"])
    elif args[0] == "create":
        objecto = json.loads(sys.stdin.read())
        with open(os.path.join(dados["base"], "state.db-wal"), "a") as base:
            base.write("/registry/secrets/default/" + objecto["metadata"]["name"])
            base.write("k8s:enc:aescbc" if dados["cifra_a_serio"] else objecto["stringData"]["prova"])
    elif "delete" in args:
        print("apagado", args[args.index("secret") + 1])
    elif "patch" in args:
        for troca in json.loads(args[args.index("-p") + 1]):
            del dados["objectos"]["Secret"]["data"][troca["path"].rsplit("/", 1)[1]]
        json.dump(dados, open(estado, "w"))
    elif args[0] == "apply":
        objecto = json.loads(sys.stdin.read())
        if dados.get("falha") == objecto["kind"]:
            sys.exit("recusado: " + json.dumps(objecto))
        dados["objectos"][objecto["kind"]] = objecto
        json.dump(dados, open(estado, "w"))
    elif "kamba-prod-valores-nomes" in args:
        print(json.dumps(dados["objectos"]["ConfigMap"]) if "ConfigMap" in dados["objectos"] else "", end="")
    elif "kamba-ambiente" in args:
        print(dados["ambiente"], end="")
    elif "secret" in args:
        print(json.dumps(dados["objectos"].get("Secret") or "") if "Secret" in dados["objectos"] else "", end="")
    else:
        sys.exit("pedido desconhecido")
''')


def cofre_cheio(prefixo: str, slug: str) -> dict[str, str]:
    """Um valor diferente por nome, com a forma de uma senha, que se procura depois em tudo o que se escreveu."""
    return {n: f"{prefixo}-ensaio-{i:03d}-valor" for i, n in enumerate(sorted(CLASSIFICACAO.base))} | {
        "DOPPLER_PROJECT": "kamba", "DOPPLER_CONFIG": slug,
    }


#: Cada dispositivo e aquilo em que assenta: o tipo, e os de baixo.
DISCOS = {
    "/dev/mapper/dados": ["lvm", ["crypt", ["part", ["disk"]]]],
    "/dev/mapper/meio": ["lvm", ["crypt", ["part", ["disk"]]], ["part", ["disk"]]],
    "/dev/vda1": ["part", ["disk"]],
}


class Ensaio(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name).resolve()
        (self.pasta / "no.py").write_text(NO_FALSO, encoding="utf-8")
        self.ficheiro = self.pasta / "estado.json"
        self.base = self.pasta / "db"
        self.base.mkdir()
        self.por(ambiente="prod", cifra="Enabled", resumos="All hashes match", cifra_a_serio=True, base=str(self.base),
                 origem={"": "/dev/mapper/dados[/k3s] ext4"}, discos=DISCOS, trocas="", nos="node/no-1", objectos={})
        self.cofres = {"prd": cofre_cheio("prd", "prd"), "stg": cofre_cheio("stg", "stg")}
        self.comparacao = (0, f"distintas {REFS}")
        self.pedidos: list[tuple[list[str], str | None]] = []

    def por(self, **mudancas) -> None:
        antes = json.loads(self.ficheiro.read_text()) if self.ficheiro.exists() else {}
        self.ficheiro.write_text(json.dumps(antes | mudancas))

    def estado(self) -> dict:
        return json.loads(self.ficheiro.read_text())

    def correr_falso(self, comando, entrada=None, pasta=None):
        self.pedidos.append((comando, entrada))
        if comando[0] == "node":
            return subprocess.CompletedProcess(comando, self.comparacao[0], self.comparacao[1], "")
        lido = self.cofres[comando[comando.index("--config") + 1]]
        if lido is None:
            return subprocess.CompletedProcess(comando, 1, "", "erro com um-valor-que-nao-se-repete")
        return subprocess.CompletedProcess(comando, 0, json.dumps(lido), "")

    def correr(self) -> tuple[int | str, str]:
        no = [sys.executable, str(self.pasta / "no.py")]
        saida = io.StringIO()
        with (mock.patch.dict(os.environ, {"KAMBA_ESTADO": str(self.ficheiro)}),
              contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida)):
            try:
                codigo: int | str = cofre.comando(
                    RAIZ, argparse.Namespace(), self.correr_falso, [sys.executable, "-"], no,
                    {"cifra_do_k3s": [*no, "cifra"], "origem_do_disco": [*no, "origem"], "camadas_do_disco": [*no, "camadas"],
                     "trocas": [*no, "trocas"], "base_do_k3s": str(self.base), "pastas": [str(self.pasta), str(self.base), str(self.pasta / "por-nascer" / "x")]},
                )
            except aplicar.Recusado as erro:
                codigo = "recusado"
                print(erro)
        texto = saida.getvalue()
        for lido in self.cofres.values():
            for nome, valor in (lido or {}).items():
                if not nome.startswith("DOPPLER_") and valor.strip():
                    self.assertNotIn(valor, texto, nome)
        return codigo, texto

    def recusa_sem_escrever(self, *palavras: str) -> None:
        codigo, texto = self.correr()
        self.assertIn(codigo, ("recusado", 2), texto)
        for palavra in palavras:
            self.assertIn(palavra, texto)
        self.assertEqual(self.estado()["objectos"], {})


class TestValoresDeProd(Ensaio):
    def test_escreve_todos_os_nomes_e_nenhum_valor_a_vista(self):
        codigo, texto = self.correr()
        self.assertEqual(codigo, 0, texto)
        objectos = self.estado()["objectos"]
        escritos = {k: base64.b64decode(v).decode() for k, v in objectos["Secret"]["data"].items()}
        self.assertEqual(escritos, {n: self.cofres["prd"][n] for n in CLASSIFICACAO.base})
        nomes = objectos["ConfigMap"]["data"]
        self.assertEqual(nomes["nomes"].split(), sorted(CLASSIFICACAO.base))
        self.assertEqual(nomes["versao"], "1")
        # Fora do Secret so vao os que a configuracao declara publicos.
        self.assertEqual(set(nomes) - {"nomes", "versao", "versoes"}, set(CLASSIFICACAO.configuracao.publicos))

    def test_nenhum_valor_vai_num_argumento(self):
        self.correr()
        for comando, _ in self.pedidos:
            for valor in self.cofres["prd"].values():
                self.assertNotIn(valor, comando[:7] if comando[0] == "doppler" else comando)

    def test_o_doppler_nunca_guarda_uma_copia_em_disco(self):
        self.correr()
        for comando in [c for c, _ in self.pedidos if c[0] == "doppler"]:
            self.assertIn("--no-fallback", comando)
            self.assertIn("--no-file", comando)

    def test_repetir_nao_muda_a_versao_e_um_valor_novo_muda(self):
        self.correr()
        self.assertIn("mudam: nenhuma", self.correr()[1])
        self.assertEqual(self.estado()["objectos"]["ConfigMap"]["data"]["versao"], "1")
        self.cofres["prd"][DA_BASE] = "outra-senha-de-ensaio-2"
        self.assertIn(f"mudam: {DA_BASE}\n", self.correr()[1])
        self.assertEqual(self.estado()["objectos"]["ConfigMap"]["data"]["versao"], "2")
        # KAM-610: so a que mudou, e o registo do Secret manda: o ConfigMap e a copia que o `aplicar` le.
        dados, no_secret = (self.estado()["objectos"][k] for k in ("ConfigMap", "Secret"))
        self.assertEqual(json.loads(dados["data"]["versoes"]), {"de": 2, "chaves": {n: 2 if n == DA_BASE else 1 for n in CLASSIFICACAO.base}})
        self.assertEqual(no_secret["metadata"]["annotations"]["kamba/versoes"], dados["data"]["versoes"])

    def test_cortado_entre_o_secret_e_os_nomes_a_repeticao_acaba(self):
        self.correr()
        self.cofres["prd"][DA_BASE] = "outra-senha-de-ensaio-2"
        self.por(falha="ConfigMap")
        self.assertEqual(self.correr()[0], 1)
        self.por(falha=None)
        self.assertEqual(self.correr()[0], 0)
        self.assertEqual(self.estado()["objectos"]["ConfigMap"]["data"]["versao"], "2")

    def test_cortado_antes_do_secret_o_numero_ja_subiu_e_a_repeticao_da_outro(self):
        """KAM-610: uma instalacao entre as duas corridas reinicia com o valor velho; a repeticao tem de os reiniciar outra vez."""
        self.correr()
        self.cofres["prd"][DA_BASE] = "outra-senha-de-ensaio-2"
        self.por(falha="Secret")
        self.assertEqual(self.correr()[0], 1)
        numeros = lambda: json.loads(self.estado()["objectos"]["ConfigMap"]["data"]["versoes"])["chaves"]  # noqa: E731
        self.assertEqual(numeros()[DA_BASE], 2)
        self.por(falha=None)
        self.assertEqual(self.correr()[0], 0)
        self.assertEqual(numeros(), {n: 3 if n == DA_BASE else 1 for n in CLASSIFICACAO.base})

    def test_o_cluster_de_staging_recusa(self):
        self.por(ambiente="staging")
        self.recusa_sem_escrever("staging", "so `prod`")

    def test_um_servidor_errado_nao_recebe_nem_um_valor(self):
        self.por(ambiente="staging")
        with mock.patch.object(valores, "correr_no_no", wraps=valores.correr_no_no) as mandado:
            self.correr()
        (_, texto), = [c.args for c in mandado.call_args_list]
        self.assertIsNone(json.loads(base64.b64decode(re.search(r'b64decode\("([^"]+)"', texto).group(1)))["valores"])
        self.assertEqual(self.pedidos, [])

    def test_um_cluster_que_nao_diz_o_que_e_recusa(self):
        self.por(ambiente="")
        self.recusa_sem_escrever("nenhum")

    def test_sem_a_cifra_do_k3s_recusa(self):
        for mudanca in ({"cifra": "Disabled"}, {"resumos": "hash does not match between a and b"}):
            with self.subTest(**mudanca):
                self.por(cifra="Enabled", resumos="All hashes match")
                self.por(**mudanca)
                self.recusa_sem_escrever("nao cifra os Secrets")

    def test_o_estado_diz_cifrado_e_a_base_mostra_o_valor(self):
        self.por(cifra_a_serio=False)
        self.recusa_sem_escrever("nao apareceu cifrado")
        self.assertEqual(self.pedidos, [])

    def test_uma_base_que_nao_se_encontra_nao_prova_nada(self):
        self.por(base=str(self.pasta))
        self.recusa_sem_escrever("nao apareceu cifrado")

    def test_mais_do_que_um_no_recusa(self):
        self.por(nos="node/no-1\nnode/no-2")
        self.recusa_sem_escrever("um no")

    def test_um_disco_por_cifrar_recusa_e_um_que_nao_se_le_tambem(self):
        bom = "/dev/mapper/dados ext4"
        for nome, mudanca in {
            "em claro": {"origem": {"": "/dev/vda1 ext4"}},
            "metade de um volume em claro": {"origem": {"": "/dev/mapper/meio ext4"}},
            "so a pasta da base noutro disco": {"origem": {"": bom, str(self.base): "/dev/vda1 ext4"}},
            "uma pasta por nascer, num disco em claro": {"origem": {"": bom, str(self.pasta): "/dev/vda1 ext4"}},
            "btrfs, que pode ter varios": {"origem": {"": "/dev/mapper/dados btrfs"}},
            "nao e um dispositivo": {"origem": {"": "overlay overlay"}},
            "nao se le": {"origem": {"": ""}},
            "troca em claro": {"trocas": "/dev/vda1 partition 1 0 -2"},
            "ficheiro de troca em claro": {"trocas": "/etc/hostname file 1 0 -2", "origem": {"": bom, "/etc/hostname": "/dev/vda1 ext4"}},
        }.items():
            with self.subTest(nome):
                self.por(origem={"": bom}, trocas="")
                self.por(**mudanca)
                self.recusa_sem_escrever("KAM-569")

    def test_a_troca_cifrada_ou_em_memoria_passa(self):
        self.por(trocas="/dev/mapper/dados partition 1 0 -2\n/dev/zram0 partition 1 0 5")
        self.assertEqual(self.correr()[0], 0)

    def test_uma_obrigatoria_em_falta_recusa_pelo_nome(self):
        self.cofres["prd"][DA_BASE] = " "
        del self.cofres["prd"][APP]
        self.recusa_sem_escrever("faltam no cofre", DA_BASE, APP)

    def test_uma_senha_que_o_endereco_nao_leva_recusa(self):
        for valor in ("com@arroba-de-ensaio-1", "com/barra-de-ensaio-1", "com espaco de ensaio 1", "acentuação-de-ensaio-1",
                      "curta-de-ensaio-1", "sem-algarismos-de-ensaio", "00000000000000000000"):
            with self.subTest(valor=valor):
                self.cofres["prd"][DA_BASE] = valor
                self.recusa_sem_escrever(DA_BASE)

    def test_a_senha_que_vai_num_endereco_com_outro_nome_tambem_se_confere(self):
        self.assertIn("KAMBA_SECRET_QUEUE_PASSWORD", cofre.de_endereco(SERVICOS, set(CLASSIFICACAO.base)))

    def test_uma_senha_que_passa_e_tapada_num_registo_de_falha(self):
        senha = self.cofres["prd"][DA_BASE]
        self.assertNotIn(senha, aplicar.redigir(f"could not connect: postgres://u:{senha}@postgres:5432/x"))

    def test_uma_quebra_de_linha_em_qualquer_valor_recusa(self):
        self.cofres["prd"][VERIFICAR] = "duas\nlinhas-de-ensaio"
        self.recusa_sem_escrever(VERIFICAR)

    def test_um_cofre_que_nao_responde_recusa_e_o_erro_dele_nao_se_repete(self):
        for slug in ("prd", "stg"):
            with self.subTest(slug=slug):
                self.cofres = {"prd": cofre_cheio("prd", "prd"), "stg": cofre_cheio("stg", "stg")} | {slug: None}
                self.recusa_sem_escrever(f"kamba/{slug} nao respondeu")
                self.assertNotIn("um-valor-que-nao-se-repete", self.correr()[1])

    def test_um_cofre_trocado_recusa(self):
        self.cofres["prd"]["DOPPLER_CONFIG"] = "stg"
        self.recusa_sem_escrever("nao diz ser o kamba/prd")

    def test_uma_chave_repetida_recusa_com_o_nome_dela(self):
        self.comparacao = (3, "meta_app_secret")
        self.recusa_sem_escrever("`meta_app_secret` e a mesma")

    def test_uma_comparacao_que_nao_corre_recusa(self):
        self.comparacao = (1, "Cannot find module /um/caminho")
        self.recusa_sem_escrever("nao correu (codigo 1)")

    def test_sem_as_chaves_de_staging_nao_ha_com_que_comparar(self):
        del self.cofres["stg"][APP]
        self.recusa_sem_escrever(APP, "nao ha com que comparar")

    def test_diz_o_que_comparou_e_o_que_ficou_por_comparar(self):
        del self.cofres["stg"][VERIFICAR]
        texto = self.correr()[1]
        self.assertIn("Distintas das de staging: meta_app_secret", texto)
        self.assertRegex(texto, "por comparar, .*meta_verify_token")

    def test_uma_que_nos_geramos_nao_se_repete(self):
        self.assertIn("KAMBA_SECRET_KEK_CONTACT_DEK", cofre.geradas(RAIZ))
        self.assertNotIn("KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL", cofre.geradas(RAIZ))
        self.cofres["stg"]["KAMBA_SECRET_KEK_CONTACT_DEK"] = self.cofres["prd"]["KAMBA_SECRET_KEK_CONTACT_DEK"]
        self.recusa_sem_escrever("KAMBA_SECRET_KEK_CONTACT_DEK", "geram-se uma vez por ambiente")

    def test_uma_que_saiu_do_cofre_sai_do_secret(self):
        self.correr()
        objectos = self.estado()["objectos"]
        objectos["Secret"]["data"]["DE_ANTES"] = base64.b64encode(b"x").decode()
        self.por(objectos=objectos)
        self.assertIn("saem: DE_ANTES", self.correr()[1])
        self.assertNotIn("DE_ANTES", self.estado()["objectos"]["Secret"]["data"])
        self.assertIn("mudam: nenhuma", self.correr()[1])


NODE = shutil.which("node")
DIST = RAIZ / "packages/core-ts/dist/keyring/index.js"


@unittest.skipUnless(NODE and DIST.is_file(), "precisa do node e do core-ts construido")
class TestComparacaoVerdadeira(Ensaio):
    def test_o_guiao_do_node_ve_a_repetida_e_passa_as_distintas(self):
        cofre.exigir_chaves_separadas(RAIZ, self.cofres["prd"], self.cofres["stg"])
        for nome, ref in ((APP, "meta_app_secret"), ("KAMBA_SECRET_PROXYPAY_API_KEY", "proxypay_api_key")):
            with self.subTest(nome=nome), self.assertRaisesRegex(aplicar.Recusado, f"`{ref}` e a mesma"):
                repetida = {nome: "a-mesma-de-ensaio"}
                cofre.exigir_chaves_separadas(RAIZ, self.cofres["prd"] | repetida, self.cofres["stg"] | repetida)


class TestCadaLadoRecusaOOutro(unittest.TestCase):
    """O alvo nao se confunde: os comandos de `staging` continuam a recusar `prod`."""

    def test_os_de_staging_recusam_prod(self):
        for comando in (
            ["segredos", "--ambiente", "prod", "--ssh", "x@y", "--chave", "k", "--pais", "XX"],
            ["aplicar", "--ambiente", "prod", "--kubeconfig", "k", "--contexto", "c"],
        ):
            with self.subTest(comando=comando[0]), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["--root", str(RAIZ), *comando]), 2)

    def test_o_destino_do_ssh_nao_e_uma_opcao_e_o_servidor_tem_de_ser_conhecido(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["--root", str(RAIZ), "valores-de-prod", "--ssh=-oProxyCommand=x", "--chave", "k"]), 2)
        self.assertIn("StrictHostKeyChecking=yes", valores.transporte_ssh("x@y", Path("k"), conhecido=True))

    def test_o_de_prod_recusa_um_processo_que_diz_staging(self):
        with mock.patch.dict(os.environ, {"KAMBA_ENV": "staging"}), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["--root", str(RAIZ), "valores-de-prod", "--ssh", "x@y", "--chave", "k"]), 2)


if __name__ == "__main__":
    unittest.main()
