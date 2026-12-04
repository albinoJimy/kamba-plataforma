"""A loja de staging (KAM-276): as duas travas, a credencial, os valores e a base.

As travas e a credencial correm contra um cluster falso, que regista o que lhe pedem:
nenhuma base, nenhum Docker. A base corre como a da semente de dev, numa transaccao
do administrador que nunca confirma, com os papeis por `SET LOCAL ROLE`.

O que aqui nao se mede, porque pede o cluster e as chaves: o catalogo pelas rotas do
COM com o modelo do KAM-275, o *token* aberto no consumidor em execucao e o indice.
"""

from __future__ import annotations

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
import unittest
import uuid
from pathlib import Path
from unittest import mock

import ligacao
import loja_staging as loja
from tests.base import ComBase

RAIZ = Path(__file__).resolve().parents[2]
for _pasta in (RAIZ / "libs" / "py-core" / "src", RAIZ / "tools"):
    if str(_pasta) not in sys.path:
        sys.path.insert(0, str(_pasta))

import kamba_yaml  # noqa: E402
from k3s_staging import aplicar, fonte  # noqa: E402

KID = "kid-da-loja-staging"
NUMERO = "120000000276001"
CONTA_META = "100000000276001"
EM_CLARO = "dado-da-meta-que-nunca-sai-276"
CRIPTOGRAMA = "criptograma-de-ensaio-276"

SERVICOS = fonte.ler(RAIZ)
IMAGEM = "registo.exemplo/kamba/x@sha256:" + "a" * 64
IMAGENS = {o: IMAGEM for o in {s.dockerfile for s in SERVICOS.values() if s.dockerfile} | {aplicar.DB}}
#: Os nomes que o `segredos` escreveu no no: todos os que a configuracao pede.
NO_NO = frozenset(aplicar.valores_mod.Classificacao(
    RAIZ, SERVICOS, aplicar.valores_mod.Configuracao(RAIZ)).base)


def valores(**mudancas: str | None) -> dict[str, str]:
    """Tudo o que o compose de staging exige, inventado, e o que a loja pede."""
    texto = (RAIZ / fonte.COMPOSE).read_text(encoding="utf-8")
    nomes = set(re.findall(r"\$\{([A-Za-z0-9_]+):\?", texto)) | set(ligacao.VARIAVEL_DA_SENHA.values())
    base = {n: f"valor-inventado-{i:03d}" for i, n in enumerate(sorted(nomes))} | {
        "KAMBA_STORAGE_ENDPOINT": "http://seaweedfs:8333", "KAMBA_STORAGE_BUCKET": "kamba-ensaio",
        "KAMBA_ENV": "staging", loja.VARIAVEL_DA_MARCA: loja.MARCA,
        "KAMBA_SECRET_PEPPER_CONTACT_HMAC": KID + ":" + base64.b64encode(b"k" * 32).decode(),
        loja.VARIAVEL_DO_NUMERO: NUMERO, loja.VARIAVEL_DA_CONTA_META: CONTA_META,
    }
    return {k: v for k, v in {**base, **mudancas}.items() if v is not None}


class Falso(aplicar.Cluster):
    """Um cluster que regista o que lhe pedem. Os trabalhos devolvem `registo`."""

    def __init__(self, ambiente: str = "staging", registo: str = "{}", falha: bool = False) -> None:
        self.pedidos: list[tuple[str, ...]] = []
        self.entradas: list[str] = []
        self.aplicados: list[dict] = []
        self.ambiente = ambiente
        self.registo = registo
        self.falha = falha
        self.replicas = ""
        self.discos: list[list[dict]] = []
        self.espera = 1
        self.kubeconfig = Path("kubeconfig")
        self.contexto = "ensaio"
        self.no_no = NO_NO

    def correr(self, *args: str, entrada: str | None = None, tempo: float = 0):
        self.pedidos.append(args)
        self.entradas.append(entrada or "")
        saida = ""
        if args[0] == "apply":
            self.aplicados += json.loads(entrada or "")["items"]
        elif args[:3] == ("get", "configmap", aplicar.valores_mod.NOMES):
            saida = " ".join(sorted(self.no_no))
        elif args[:2] == ("get", "configmap"):
            saida = self.ambiente
        elif args[:2] == ("get", "service"):
            saida = "192.0.2.53"
        elif args[:2] == ("get", "job"):
            saida = json.dumps({"status": {"failed": 1} if self.falha else {"succeeded": 1}})
        elif args[:2] == ("get", "deployment"):
            saida = self.replicas
        elif args[0] in ("logs", "exec"):
            saida = self.registo
        elif args[:2] == ("get", "pv"):
            saida = json.dumps({"items": self.discos.pop(0) if self.discos else []})
        elif args[:2] == ("get", "pvc"):
            saida = json.dumps({"items": []})
        return subprocess.CompletedProcess(args, 0, saida, "")


class Ensaio(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.kubeconfig = self.pasta / "kubeconfig"
        self.kubeconfig.write_text("", encoding="utf-8")
        self.imagens = self.pasta / "imagens.json"
        self.imagens.write_text(json.dumps(IMAGENS), encoding="utf-8")
        limpo = {k: v for k, v in os.environ.items() if not k.startswith(("KAMBA_", "POSTGRES_", "CHATWOOT_"))}
        remendo = mock.patch.dict(os.environ, limpo, clear=True)
        remendo.start()
        self.addCleanup(remendo.stop)
        self.cluster = Falso()

    def env_file(self, **mudancas: str | None) -> Path:
        caminho = self.pasta / "env"
        caminho.write_text("".join(f"{k}={v}\n" for k, v in valores(**mudancas).items()), encoding="utf-8")
        return caminho

    def correr(self, *comando: str, env: Path | None = None, entrada: str = "", espera: int = 600) -> tuple[int, str, str]:
        saida, erro = io.StringIO(), io.StringIO()
        argv = [
            "--kubeconfig", str(self.kubeconfig), "--contexto", "ensaio", "--imagens", str(self.imagens),
            "--espera", str(espera),
            "--env-file", str(env or self.env_file()), *comando,
        ]
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erro):
            codigo = loja.main(argv, cluster_de=lambda *_: self.cluster, entrada=io.StringIO(entrada))
        return codigo, saida.getvalue(), erro.getvalue()

    def trabalhos(self) -> list[dict]:
        return [o for o in self.cluster.aplicados if o["kind"] == "Job"]


class TestTravas(Ensaio):
    """As duas travas, antes de qualquer ligacao: um ensaio por ambiente e por trava."""

    def test_os_valores_de_prod_e_de_dev_recusam_antes_do_cluster(self) -> None:
        for ambiente in ("prod", "dev", "producao", "Staging"):
            for marca in (loja.MARCA, None):
                with self.subTest(ambiente=ambiente, marca=marca):
                    self.cluster = Falso()
                    env = self.env_file(KAMBA_ENV=ambiente, **{loja.VARIAVEL_DA_MARCA: marca})
                    codigo, _, erro = self.correr("semear", env=env)
                    self.assertEqual(codigo, 2)
                    self.assertIn(f"KAMBA_ENV={ambiente}", erro)
                    self.assertEqual(self.cluster.pedidos, [], "a primeira trava falou com o cluster")

    def test_a_marca_e_exigida_em_staging(self) -> None:
        for marca in (None, "", "reais", "Ficticios"):
            with self.subTest(marca=marca):
                codigo, _, erro = self.correr("semear", env=self.env_file(**{loja.VARIAVEL_DA_MARCA: marca}))
                self.assertEqual(codigo, 2)
                self.assertIn(loja.VARIAVEL_DA_MARCA, erro)
                self.assertEqual(self.cluster.pedidos, [])

    def test_o_ambiente_do_processo_manda_sobre_o_ficheiro(self) -> None:
        for ambiente in ("prod", "dev"):
            with self.subTest(ambiente=ambiente), mock.patch.dict(os.environ, {"KAMBA_ENV": ambiente}):
                codigo, _, erro = self.correr("semear")
                self.assertEqual((codigo, "KAMBA_ENV" in erro), (2, True))
                self.assertEqual(self.cluster.pedidos, [])
        # Sem ficheiro, os valores sao os do processo, e a trava le-os.
        for ambiente in ("prod", "dev"):
            with self.subTest(ambiente=ambiente, ficheiro=False), mock.patch.dict(os.environ, valores(KAMBA_ENV=ambiente)):
                saida, erro = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erro):
                    codigo = loja.main(["--kubeconfig", str(self.kubeconfig), "--contexto", "c", "semear"],
                                       cluster_de=lambda *_: self.cluster)
                self.assertEqual((codigo, f"KAMBA_ENV={ambiente}" in erro.getvalue()), (2, True))
                self.assertEqual(self.cluster.pedidos, [])

    def test_o_cluster_de_prod_ou_de_dev_recusa_com_os_valores_certos(self) -> None:
        """A segunda trava: os valores dizem `staging`, o cluster diz outra coisa."""
        for ambiente in ("prod", "dev", ""):
            with self.subTest(cluster=ambiente):
                self.cluster = Falso(ambiente=ambiente)
                codigo, _, erro = self.correr("semear")
                self.assertEqual(codigo, 2)
                self.assertIn(f"`{ambiente or 'nenhum'}`", erro)
                # So a pergunta do ambiente: nenhum trabalho, nenhuma escrita.
                self.assertEqual([p[:2] for p in self.cluster.pedidos], [("get", "configmap")])

    def test_controlo_com_as_duas_chega_a_base(self) -> None:
        self.cluster = Falso(registo=json.dumps({"platform.tenants": 1}))
        codigo, saida, erro = self.correr("semear")
        self.assertEqual(codigo, 0, erro)
        (primeiro, segundo) = self.trabalhos()
        self.assertEqual(primeiro["spec"]["template"]["spec"]["containers"][0]["args"][-2:], ["--dentro", "semear"])
        self.assertIn("indice", segundo["spec"]["template"]["spec"]["containers"][0]["args"])
        self.assertEqual(json.loads(saida)["tenant_id"], loja.TENANT)

    def test_o_kubeconfig_da_maquina_recusa(self) -> None:
        with mock.patch.dict(os.environ, {"KUBECONFIG": str(self.kubeconfig)}):
            codigo, _, erro = self.correr("semear")
        self.assertEqual((codigo, "ficheiro desta maquina" in erro), (2, True))
        self.assertEqual(self.cluster.pedidos, [])

    def test_dentro_recusa_prod_e_dev_sem_abrir_ligacao(self) -> None:
        dentro = valores() | {"KAMBA_DB_HOST": "postgres", "KUBERNETES_SERVICE_HOST": "192.0.2.1"}
        with mock.patch.object(ligacao, "ligar", side_effect=AssertionError("abriu uma ligacao")):
            for passo in loja.PASSOS_DENTRO:
                for mudanca in ({"KAMBA_ENV": "prod"}, {"KAMBA_ENV": "dev"}, {loja.VARIAVEL_DA_MARCA: ""},
                                {"KAMBA_DB_HOST": "base.de.outro.sitio"}, {"KUBERNETES_SERVICE_HOST": ""}):
                    with self.subTest(passo=passo, mudanca=mudanca), self.assertRaises(loja.Recusa):
                        loja.dentro(passo, 1, KID, dentro | mudanca)

    def test_o_passo_de_dentro_nao_e_uma_porta(self) -> None:
        """Pelo ficheiro, numa imagem que o traga, recusa sem cluster e sem base (revisao, achado 1)."""
        tudo = valores() | {"KAMBA_DB_HOST": "postgres", "KUBERNETES_SERVICE_HOST": "192.0.2.1"}
        with (
            mock.patch.object(ligacao, "ligar", side_effect=AssertionError("abriu uma ligacao")),
            mock.patch.dict(os.environ, tudo),
        ):
            for passo in loja.PASSOS_DENTRO:
                with self.subTest(passo=passo):
                    erro = io.StringIO()
                    with contextlib.redirect_stderr(erro), contextlib.redirect_stdout(io.StringIO()):
                        codigo = loja.main(["--dentro", passo, "--kid", KID], cluster_de=lambda *_: self.cluster)
                    self.assertEqual((codigo, "pelo ficheiro" in erro.getvalue()), (2, True))
        self.assertEqual(self.cluster.pedidos, [])

    def test_o_ambiente_de_dentro_e_o_que_o_anfitriao_leu(self) -> None:
        self.cluster = Falso(registo=json.dumps({"platform.tenants": 1}))
        self.assertEqual(self.correr("contar")[0], 0)
        (segredo,) = [o for o in self.cluster.aplicados if o["kind"] == "Secret"]
        texto = base64.b64decode(segredo["data"]["segredos.env"]).decode()
        self.assertIn("KAMBA_ENV=staging", texto.replace("'", ""))
        self.assertIn(f"{loja.VARIAVEL_DA_MARCA}={loja.MARCA}", texto.replace("'", ""))

    def test_os_trabalhos_tem_nome_proprio_e_saem_no_fim(self) -> None:
        self.cluster = Falso(registo=json.dumps({"platform.tenants": 1}))
        self.assertEqual(self.correr("semear")[0], 0)
        nomes = [o["metadata"]["name"] for o in self.trabalhos()]
        self.assertEqual(nomes, ["loja-1", "loja-2"])
        for nome in nomes:
            self.assertIn(("delete", "job", nome, "--ignore-not-found"), self.cluster.pedidos)
            self.assertIn(("delete", "secret", f"{nome}-segredos", "--ignore-not-found"), self.cluster.pedidos)

    def test_os_segredos_da_base_vem_do_no_e_nao_desta_maquina(self) -> None:
        """KAM-294: as senhas, o token do COM e o pepper montam-se do Secret do no."""
        self.cluster = Falso(registo=json.dumps({"platform.tenants": 1}))
        self.assertEqual(self.correr("semear", "--sem-activar")[0], 0)
        (job,) = self.trabalhos()
        spec = job["spec"]["template"]["spec"]
        (projectado,) = [v["projected"]["sources"] for v in spec["volumes"] if "projected" in v]
        (do_no,) = [f["secret"] for f in projectado if f.get("secret", {}).get("name") == aplicar.valores_mod.SEGREDO]
        pedidas = {*(ligacao.VARIAVEL_DA_SENHA[p] for p in ("batch", "identity", "app")),
                   "KAMBA_SECRET_COM_INTERNAL_TOKEN", loja.PEPPER}
        self.assertEqual({i["key"] for i in do_no["items"]}, pedidas)
        self.assertIn({"secret": {"name": "loja-1-segredos"}}, projectado)
        self.assertEqual([c["name"] for c in spec["initContainers"]], ["espera-pela-base"])
        (segredo,) = [o for o in self.cluster.aplicados if o["kind"] == "Secret"]
        texto = base64.b64decode(segredo["data"]["segredos.env"]).decode()
        locais = valores()
        for nome in pedidas:
            with self.subTest(nome=nome):
                self.assertNotIn(locais[nome], texto, "um valor desta maquina foi para o trabalho")
        for nome in pedidas - {loja.PEPPER}:
            self.assertIn(f"IFS= read -r {nome} < {aplicar.valores_mod.PASTA}/{nome}", texto)
        self.assertIn(f"IFS=: read -r {loja.VARIAVEL_DO_KID} _resto < {aplicar.valores_mod.PASTA}/{loja.PEPPER}", texto)
        self.assertIn(f"{loja.VARIAVEL_DO_NUMERO}='{NUMERO}'", texto)
        self.assertIn("KAMBA_DB_NAME='kamba_platform'", texto)

    def test_contar_nao_pede_o_pepper_nem_o_token(self) -> None:
        self.cluster = Falso(registo=json.dumps({"platform.tenants": 1}))
        self.assertEqual(self.correr("contar")[0], 0)
        (job,) = self.trabalhos()
        montadas = {
            i["key"] for v in job["spec"]["template"]["spec"]["volumes"] for f in v.get("projected", {}).get("sources", [])
            for i in f.get("secret", {}).get("items", [])
        }
        self.assertEqual(montadas, {ligacao.VARIAVEL_DA_SENHA[p] for p in ("batch", "identity", "app")})

    @unittest.skipUnless(shutil.which("sh"), "sem sh")
    def test_o_molde_le_so_o_kid_do_pepper(self) -> None:
        pasta = self.pasta / "valores"
        pasta.mkdir()
        chave = base64.b64encode(b"k" * 32).decode()
        (pasta / loja.PEPPER).write_text(f"{KID}:{chave}", encoding="utf-8")
        (pasta / "KAMBA_SECRET_DB_APP_PASSWORD").write_text("senha-do-no\n", encoding="utf-8")
        molde = loja.molde_do_no([loja.PEPPER, "KAMBA_SECRET_DB_APP_PASSWORD"])
        molde = molde.replace(aplicar.valores_mod.PASTA, pasta.as_posix())
        r = subprocess.run(["sh", "-c", "set -eu\nset -a\n" + molde + "set +a\nenv"],
                           capture_output=True, text=True, check=True)
        self.assertIn(f"{loja.VARIAVEL_DO_KID}={KID}\n", r.stdout)
        self.assertIn("KAMBA_SECRET_DB_APP_PASSWORD=senha-do-no\n", r.stdout)
        self.assertNotIn(chave, r.stdout)
        # Sem a chave no Secret, o lancador para.
        (pasta / "KAMBA_SECRET_DB_APP_PASSWORD").unlink()
        r = subprocess.run(["sh", "-c", "set -eu\nset -a\n" + molde + "env"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)

    def test_dentro_le_o_kid_do_molde(self) -> None:
        tudo = valores() | {"KAMBA_DB_HOST": "postgres", "KUBERNETES_SERVICE_HOST": "192.0.2.1",
                            "KAMBA_SECRET_COM_INTERNAL_TOKEN": "t"}
        with mock.patch.object(loja, "ligacoes", side_effect=AssertionError("chegou a base")):
            with self.assertRaises(loja.Recusa):
                loja.dentro("semear", 1, "", tudo)
            with self.assertRaises(AssertionError):
                loja.dentro("semear", 1, "", tudo | {loja.VARIAVEL_DO_KID: KID})

    def test_semear_sem_activar(self) -> None:
        self.cluster = Falso(registo=json.dumps({"platform.tenants": 1}))
        codigo, saida, erro = self.correr("semear", "--sem-activar")
        self.assertEqual(codigo, 0, erro)
        (job,) = self.trabalhos()
        self.assertIn("semear-sem-activar", job["spec"]["template"]["spec"]["containers"][0]["args"])
        self.assertEqual(json.loads(saida)["fase"], loja.FASE_ANTES_DE_ACTIVAR)

    def test_a_limpeza_pede_a_palavra(self) -> None:
        codigo, _, erro = self.correr("limpar")
        self.assertEqual((codigo, "--destruir-volumes" in erro), (2, True))
        self.assertEqual(self.trabalhos(), [])


class TestContaProxyPay(Ensaio):
    """KAM-278: as duas travas valem para a conta, e nem a chave nem o token se mostram."""

    CHAVE = "chave-da-sandbox-de-ensaio-278"

    def segredo_do_passo(self) -> dict[str, str]:
        """As variaveis do `Secret` transitorio do passo, lidas do que se aplicou."""
        (segredo,) = [o for o in self.cluster.aplicados if o["kind"] == "Secret"]
        texto = base64.b64decode(segredo["data"]["segredos.env"]).decode()
        return dict(x.replace("'", "").split("=", 1) for x in texto.splitlines() if "=" in x)

    def test_prod_e_dev_recusam_antes_do_cluster(self) -> None:
        for ambiente in ("prod", "dev"):
            with self.subTest(ambiente=ambiente):
                self.cluster = Falso()
                codigo, _, erro = self.correr("conta-proxypay", env=self.env_file(KAMBA_ENV=ambiente))
                self.assertEqual((codigo, f"KAMBA_ENV={ambiente}" in erro), (2, True))
                self.assertEqual(self.cluster.pedidos, [])

    def test_o_cluster_que_nao_e_de_staging_recusa(self) -> None:
        for ambiente in ("prod", "dev"):
            with self.subTest(cluster=ambiente):
                self.cluster = Falso(ambiente=ambiente)
                codigo, _, _ = self.correr("conta-proxypay")
                self.assertEqual(codigo, 2)
                self.assertEqual([p[:2] for p in self.cluster.pedidos], [("get", "configmap")])

    def test_o_token_vem_do_secret_do_no_e_nada_fica_nesta_maquina(self) -> None:
        """Depois do KAM-294 o `--env-file` ja nao alimenta o no: o token e do Secret dele."""
        self.cluster = Falso(registo=json.dumps(
            {"conta_id": loja.CONTA_PROXYPAY, "estado": "teste_sandbox_ok", "criada": True, "token_rodado": False}))
        env = self.env_file()
        antes = env.read_bytes()
        codigo, saida, erro = self.correr("conta-proxypay", env=env)
        self.assertEqual(codigo, 0, erro)
        self.assertEqual(env.read_bytes(), antes, "o comando escreveu no ficheiro de valores")
        (job,) = self.trabalhos()
        self.assertIn("conta-proxypay", job["spec"]["template"]["spec"]["containers"][0]["args"])
        projectado = [f for v in job["spec"]["template"]["spec"]["volumes"] if "projected" in v
                      for f in v["projected"]["sources"]]
        (do_no,) = [f["secret"] for f in projectado if f.get("secret", {}).get("name") == aplicar.valores_mod.SEGREDO]
        self.assertIn(loja.VARIAVEL_DO_WEBHOOK, {i["key"] for i in do_no["items"]})
        # O Secret transitorio do passo le o token do no; nao o leva.
        passo = base64.b64decode(
            [o for o in self.cluster.aplicados if o["kind"] == "Secret"][0]["data"]["segredos.env"]).decode()
        leitura = f"IFS= read -r {loja.VARIAVEL_DO_WEBHOOK} < {aplicar.valores_mod.PASTA}/{loja.VARIAVEL_DO_WEBHOOK}"
        self.assertIn(leitura, passo)
        self.assertIn(f'{loja.VARIAVEL_DO_WEBHOOK}="${{{loja.VARIAVEL_DO_WEBHOOK}:?}}"', passo)
        self.assertNotIn("CANDIDATO", passo)
        self.assertEqual(json.loads(saida)["token_rodado"], False)
        self.assertIn(loja.VARIAVEL_DA_CHAVE_PROXYPAY, json.loads(saida)["seguinte"])

    def test_o_token_e_um_gerado_do_no_e_a_chave_de_terceiros(self) -> None:
        """A classificacao do k3s: sem ela o Secret nao os teria, e o passo recusava."""
        configuracao = aplicar.valores_mod.Configuracao(loja.RAIZ)
        base = aplicar.valores_mod.Classificacao(loja.RAIZ, fonte.ler(loja.RAIZ), configuracao).base
        self.assertEqual(base[loja.VARIAVEL_DO_WEBHOOK][0], "gerado")
        self.assertEqual(base[loja.VARIAVEL_DA_CHAVE_PROXYPAY], ("terceiro", ""))

    def test_sem_o_token_no_secret_o_passo_recusa_antes_do_trabalho(self) -> None:
        """A configuracao ja pede o token e o no ainda nao o gerou: recusa, sem um `Job` pendurado."""
        self.cluster = Falso(registo="{}")
        self.cluster.no_no = NO_NO - {loja.VARIAVEL_DO_WEBHOOK}
        codigo, _, erro = self.correr("conta-proxypay")
        self.assertEqual(codigo, 2)
        self.assertIn(loja.VARIAVEL_DO_WEBHOOK, erro)
        self.assertIn("segredos", erro)
        self.assertEqual(self.trabalhos(), [])
        # O controlo: com ele no no, o mesmo comando cria o trabalho.
        self.cluster.no_no = NO_NO
        self.assertEqual(self.correr("conta-proxypay")[0], 0)
        self.assertEqual(len(self.trabalhos()), 1)


class TestCredencial(Ensaio):
    """O *token* entra pela entrada, so no Secret transitorio do passo, e sai cifrado."""

    def setUp(self) -> None:
        super().setUp()
        self.cluster = Falso(registo=json.dumps({"criptograma": CRIPTOGRAMA, "origem": "dado"}))

    def test_o_token_nao_fica_na_saida_nem_no_trabalho_nem_no_ficheiro(self) -> None:
        env = self.env_file()
        codigo, saida, erro = self.correr("credencial", "--token-stdin", env=env, entrada=EM_CLARO + "\n")
        self.assertEqual(codigo, 0, erro)
        self.assertNotIn(EM_CLARO, saida + erro)
        self.assertNotIn(CRIPTOGRAMA, saida + erro)
        self.assertEqual(json.loads(saida)["credencial"], "dado")
        (job,) = self.trabalhos()
        self.assertNotIn(EM_CLARO, json.dumps(job))
        (segredo,) = [o for o in self.cluster.aplicados if o["kind"] == "Secret"]
        linhas = base64.b64decode(segredo["data"]["segredos.env"]).decode().splitlines()
        # Pelo nome que o codigo do passo le, e por nenhum outro.
        self.assertEqual([x.split("=", 1)[0] for x in linhas if EM_CLARO in x], [loja.VARIAVEL_DO_TOKEN])
        # O Secret do passo sai no fim, com o token dentro.
        self.assertIn(("delete", "secret", segredo["metadata"]["name"], "--ignore-not-found"), self.cluster.pedidos)
        texto = env.read_text(encoding="utf-8")
        self.assertNotIn(EM_CLARO, texto)
        self.assertTrue(texto.endswith(f"{loja.VARIAVEL_DO_CANAL}={CRIPTOGRAMA}\n"))
        # O passo corre na imagem do consumidor, com a KEK dele.
        argumentos = job["spec"]["template"]["spec"]["containers"][0]["args"]
        self.assertIn(loja.CIFRAR, argumentos)
        self.assertIn("KAMBA_SECRET_KEK_TOKEN_CLIENTE", base64.b64decode(segredo["data"]["segredos.env"]).decode())

    def test_sem_token_um_criptograma_que_abre_fica(self) -> None:
        self.cluster = Falso(registo=json.dumps({"criptograma": None, "origem": "ja_abria"}))
        env = self.env_file()
        antes = env.read_bytes()
        codigo, saida, _ = self.correr("credencial", "--token-de-ensaio", env=env)
        self.assertEqual((codigo, json.loads(saida)["credencial"]), (0, "ja_abria"))
        self.assertEqual(env.read_bytes(), antes)

    def test_o_ruido_e_pedido_por_extenso(self) -> None:
        """Sem `--token-de-ensaio`, nada de ruido que o `verificar` daria como aberto (achado 8)."""
        for extra, entrada in (((), ""), (("--token-stdin", "--token-de-ensaio"), EM_CLARO)):
            with self.subTest(extra=extra):
                self.cluster = Falso(registo=json.dumps({"criptograma": "x", "origem": "ensaio"}))
                codigo, _, erro = self.correr("credencial", *extra, entrada=entrada)
                self.assertEqual((codigo, "--token-de-ensaio" in erro), (2, True))
                self.assertEqual(self.trabalhos(), [])
        self.cluster = Falso(registo=json.dumps({"criptograma": "x", "origem": "ensaio"}))
        codigo, saida, _ = self.correr("credencial", "--token-de-ensaio")
        self.assertEqual((codigo, json.loads(saida)["da_meta"]), (0, False))

    def test_um_passo_que_falha_nao_repete_o_token(self) -> None:
        self.cluster = Falso(registo=f"Error: falhou com {EM_CLARO} no meio", falha=True)
        codigo, saida, erro = self.correr("credencial", "--token-stdin", entrada=EM_CLARO)
        self.assertEqual(codigo, 1)
        self.assertNotIn(EM_CLARO, saida + erro)
        self.assertIn("***", erro)

    def test_entrada_vazia_recusa_antes_do_trabalho(self) -> None:
        codigo, _, erro = self.correr("credencial", "--token-stdin", entrada="\n")
        self.assertEqual((codigo, "token" in erro), (2, True))
        self.assertEqual(self.trabalhos(), [])

    def test_o_codigo_do_passo_le_o_token_pelo_nome_e_nao_o_imprime(self) -> None:
        self.assertIn(f"process.env.{loja.VARIAVEL_DO_TOKEN}", loja.CIFRAR)
        self.assertEqual(loja.CIFRAR.count("process.stdout.write"), 1)
        self.assertIn("process.stdout.write(JSON.stringify(r))", loja.CIFRAR)
        self.assertNotIn("dado }", loja.CIFRAR)

    def test_verificar_abre_no_consumidor_e_o_outro_tenant_nao(self) -> None:
        self.cluster = Falso(registo=json.dumps(loja.ABRIU))
        codigo, saida, erro = self.correr("verificar")
        self.assertEqual(codigo, 0, erro)
        (pedido,) = [p for p in self.cluster.pedidos if p[0] == "exec"]
        self.assertEqual(pedido[1], f"deployment/{loja.CONSUMIDOR}")
        self.assertIn("/run/kamba/lancador.sh", pedido)
        self.assertNotIn(NUMERO, " ".join(pedido))
        # O controlo: a credencial que nao abre falha.
        self.cluster = Falso(registo=json.dumps({"canal": "nao_abre", "outro_tenant": "sem_canal"}))
        codigo, _, erro = self.correr("verificar")
        self.assertEqual((codigo, "nao abre" in erro), (1, True))

    def test_o_compose_de_staging_passa_a_ao_consumidor_e_o_de_prod_nao(self) -> None:
        linha = f"{loja.VARIAVEL_DO_CANAL}: ${{{loja.VARIAVEL_DO_CANAL}:-}}"
        self.assertIn(linha, (RAIZ / fonte.COMPOSE).read_text(encoding="utf-8"))
        self.assertIn(loja.VARIAVEL_DO_CANAL, SERVICOS[loja.CONSUMIDOR].do_deploy)
        self.assertNotIn(loja.VARIAVEL_DO_CANAL, (RAIZ / fonte.PROD).read_text(encoding="utf-8"))
        self.assertEqual(loja.REF_DO_CANAL.split("/")[1], loja.VARIAVEL_DO_CANAL.rsplit("__", 1)[1])


class TestLimpar(Ensaio):
    def test_com_uma_referencia_pagavel_nao_destroi(self) -> None:
        self.cluster = Falso(registo=json.dumps({"pagaveis": 1, "contagens": {"platform.tenants": 1}}))
        codigo, _, erro = self.correr("limpar", "--destruir-volumes")
        self.assertEqual((codigo, "ainda se podem pagar" in erro), (2, True))
        self.assertFalse([p for p in self.cluster.pedidos if p[0] in ("delete", "scale") and p[1] != "job"
                          and p[1] != "secret"])

    def test_destroi_os_volumes_e_confere_que_sairam(self) -> None:
        self.cluster = Falso(registo=json.dumps({"pagaveis": 0, "contagens": {"platform.tenants": 1}}))
        retido = {"metadata": {"name": "pvc-x"}, "status": {"phase": "Released"},
                  "spec": {"claimRef": {"namespace": "kamba-staging", "name": "postgres-data"}}}
        # O PV ainda la esta na primeira leitura, e sai na segunda: o provisionador demora.
        self.cluster.discos = [[retido]]
        codigo, saida, erro = self.correr("limpar", "--destruir-volumes", espera=30)
        self.assertEqual(codigo, 0, erro)
        pedidos = [p for p in self.cluster.pedidos if p[0] in ("delete", "scale", "wait")
                   and p[1] not in ("job", "secret")]
        self.assertEqual(pedidos, [
            ("delete", "configmap", "base-preparada", "--ignore-not-found"),
            ("scale", "deployment", "--all", "--replicas=0"),
            ("wait", "--for=delete", "pod", "-l", loja.QUEM_MONTA, "--timeout=30s"),
            ("delete", "pvc", *loja.VOLUMES, "--ignore-not-found", "--wait=true"),
        ])
        self.assertEqual(json.loads(saida)["volumes_destruidos"], list(loja.VOLUMES))

    def test_uma_limpeza_a_meio_acaba_sem_a_base(self) -> None:
        self.cluster = Falso(registo=json.dumps({"pagaveis": 1, "contagens": {}}))
        self.cluster.replicas = "0"
        codigo, _, erro = self.correr("limpar", "--destruir-volumes")
        self.assertEqual(codigo, 0, erro)
        self.assertEqual(self.trabalhos(), [])

    def test_um_disco_retido_e_falha(self) -> None:
        self.cluster = Falso(registo=json.dumps({"pagaveis": 0, "contagens": {}}))
        retido = {"metadata": {"name": "pvc-x"}, "status": {"phase": "Released"},
                  "spec": {"claimRef": {"namespace": "kamba-staging", "name": "postgres-data"}}}
        original = self.cluster.correr

        def com_disco(*args, **opcoes):
            if args[:2] == ("get", "pv"):
                return subprocess.CompletedProcess(args, 0, json.dumps({"items": [retido]}), "")
            return original(*args, **opcoes)

        self.cluster.correr = com_disco
        codigo, _, erro = self.correr("limpar", "--destruir-volumes", espera=1)
        self.assertEqual((codigo, "pv/pvc-x" in erro), (1, True))


class TestValores(unittest.TestCase):
    def test_os_limites_sao_os_do_plano_free(self) -> None:
        planos = kamba_yaml.load_file(RAIZ / "registry" / "plans.yaml")["plans"]
        (entitlement,) = planos["free"]["entitlements"]
        self.assertEqual(entitlement["limites"], loja.LIMITES)

    def test_a_confianca_e_a_da_configuracao(self) -> None:
        texto = (RAIZ / "packages/core-ts/src/confianca/config.ts").read_text(encoding="utf-8")
        self.assertIn(f'"{loja.VERSAO_DA_CONFIANCA}"', texto)
        self.assertIn(f"{loja.TECTO_DO_NIVEL_ZERO:_}", texto)

    def test_o_cesto_de_ensaio_cabe_nos_tectos(self) -> None:
        """O tecto manual vale para todos os pedidos, e o de confianca tambem."""
        cesto = sum(preco for _, _, preco in loja.OFERTAS) * loja.CESTO_DE_ENSAIO
        for tecto in (loja.LIMITES["valor_max_pedido_minor"], loja.LIMITES["manual_max_minor"],
                      loja.TECTO_DO_NIVEL_ZERO):
            self.assertLessEqual(cesto, tecto)
        for sku, nome, _ in loja.OFERTAS:
            self.assertFalse(any(letra.isdigit() for letra in nome), nome)
            self.assertTrue(sku.startswith("stg-"), sku)

    def test_a_categoria_e_permitida_pela_politica(self) -> None:
        politica = kamba_yaml.load_file(RAIZ / "policy" / "categorias" / "politica.yaml")
        texto = json.dumps(politica)
        self.assertIn(f'"id": "{loja.CATEGORIA}", "decisao": "permitida"', texto)

    def test_os_estados_pagaveis_sao_os_da_base(self) -> None:
        """Os activos da revisao `0029`, e a `expirada`, que o pagamento tardio paga (achado 4)."""
        texto = (RAIZ / "db/migrations/versions/0029_ledger_de_pagamentos.py").read_text(encoding="utf-8")
        bloco = texto.split("ESTADOS_ACTIVOS = (", 1)[1].split(")", 1)[0]
        activos = set(re.findall(r"'([a-z_]+)'", bloco))
        self.assertEqual(set(loja.ESTADOS_PAGAVEIS), activos | {"expirada"})

    def test_so_ofertas_garantidas(self) -> None:
        self.assertEqual(loja.STOCK_MODO, "garantido")

    def test_a_loja_nao_e_a_de_dev(self) -> None:
        import semente_dev

        for nome in ("TENANT", "CANAL", "CASO", "REF_DO_CANAL", "VARIAVEL_DO_CANAL", "CATEGORIA"):
            self.assertNotEqual(getattr(loja, nome), getattr(semente_dev, nome), nome)


class TestBase(ComBase):
    """`semear_base` contra a base, pelos papeis de producao."""

    def setUp(self) -> None:
        super().setUp()
        self.conexao = self.ligar("admin")
        self.cursor = self.conexao.cursor()
        self.cursor.execute("UPDATE platform.hmac_key_versions SET estado = 'retirada' WHERE estado = 'actual'")

    @contextlib.contextmanager
    def como(self, papel: str):
        self.cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja.TENANT,))
        self.cursor.fetchone()
        self.cursor.execute(f"SET LOCAL ROLE {ligacao.PAPEIS[papel]}")
        yield self.cursor
        self.cursor.execute("RESET ROLE")

    def _ler(self, sql: str, parametros: tuple = ()) -> list[list]:
        self.cursor.execute(sql, parametros)
        return [list(x) for x in self.cursor.fetchall()]

    def semear(self) -> None:
        loja.semear_base(self.como, KID, NUMERO, CONTA_META)

    def test_duas_corridas_deixam_as_mesmas_linhas(self) -> None:
        tabelas = [t for t in loja.CONTADAS if t not in ("platform.offer_terms", "idx.search_doc")]
        tabelas += ["platform.events_outbox", "platform.audit_log", "platform.ts_signal"]

        def fotografia() -> dict[str, list]:
            fotos = {}
            for tabela in tabelas:
                coluna = "id" if tabela == "platform.tenants" else "tenant_id"
                filtro = "" if tabela in loja.GLOBAIS else f"WHERE t.{coluna} = '{loja.TENANT}'"
                fotos[tabela] = self._ler(f"SELECT to_jsonb(t)::text, t.ctid::text FROM {tabela} t {filtro} ORDER BY 1")
            return fotos

        self.semear()
        loja.conferir_base(self.como, NUMERO, CONTA_META)
        primeira, contagens = fotografia(), loja.contar(self.como)
        self.semear()
        self.assertEqual(fotografia(), primeira)
        self.assertEqual(loja.contar(self.como), contagens)
        self.assertEqual(primeira["platform.ts_signal"], [])
        tipos = self._ler("SELECT tipo FROM platform.events_outbox WHERE tenant_id = %s ORDER BY tipo", (loja.TENANT,))
        self.assertEqual(tipos, [["tenant.activated"], ["tenant.approved"], ["tenant.provisioned"]])

    def test_a_loja_fica_activa_sem_conta_de_pagamento(self) -> None:
        """A conta e o confirmador sao do KAM-278 (ADR-L013 (q))."""
        self.semear()
        self.assertEqual(
            self._ler(
                "SELECT t.estado, c.estado, c.token_ref, c.phone_number_id = %s, "
                "       (SELECT count(*) FROM platform.payment_accounts a WHERE a.tenant_id = t.id), "
                "       (SELECT count(*) FROM platform.payment_confirmers p WHERE p.tenant_id = t.id), "
                "       (SELECT nivel FROM platform.trust_level l WHERE l.tenant_id = t.id) "
                "  FROM platform.tenants t JOIN platform.tenant_channels c ON c.tenant_id = t.id WHERE t.id = %s",
                (NUMERO, loja.TENANT),
            ),
            [["ativo", "ativo", loja.REF_DO_CANAL, True, 0, 0, 0]],
        )
        for limite in ("manual_max_minor", "valor_max_pedido_minor"):
            self.assertEqual(
                self._ler("SELECT platform.ten_tecto(%s, %s)", (loja.TENANT, limite)), [[loja.LIMITES[limite]]]
            )

    def test_a_conta_do_kam_278_nasce_antes_da_activacao_sem_sinal(self) -> None:
        """ADR-L013 (q), opcao A: a loja para em `aguarda_teste`, a conta nasce, e depois activa."""
        loja.semear_base(self.como, KID, NUMERO, CONTA_META, activar=False)
        estado = ("SELECT t.estado, c.fase FROM platform.tenants t JOIN platform.onboarding_case c "
                  "ON c.tenant_id = t.id WHERE t.id = %s")
        (antes,) = self._ler(estado, (loja.TENANT,))
        self.assertNotEqual(antes[0], "ativo")
        self.assertEqual(antes[1], loja.FASE_ANTES_DE_ACTIVAR)
        feita = loja.criar_conta_proxypay(self.como, None, "a" * 43)
        self.assertEqual((feita["criada"], feita["estado"]), (True, "teste_sandbox_ok"))
        self.semear()
        self.assertEqual(self._ler(estado, (loja.TENANT,))[0][0], "ativo")
        self.assertEqual(self._ler("SELECT count(*) FROM platform.ts_signal WHERE tenant_id = %s", (loja.TENANT,)),
                         [[0]])
        # O controlo: depois da activacao, mudar para onde vai o dinheiro e um sinal.
        self.cursor.execute(
            "UPDATE platform.payment_accounts SET manual_instrucoes = 'outra conta' WHERE tenant_id = %s",
            (loja.TENANT,),
        )
        self.assertEqual(self._ler("SELECT count(*) FROM platform.ts_signal WHERE tenant_id = %s", (loja.TENANT,)),
                         [[1]])

    def test_a_conta_proxypay_e_a_que_o_pay_le_e_nao_nasce_depois_de_activar(self) -> None:
        """KAM-278: a linha que o `pay` le (estado, referencia da chave), e as duas recusas."""
        self.semear()
        with self.assertRaises(loja.Recusa):
            loja.criar_conta_proxypay(self.como, None, "a" * 43)
        self.assertEqual(self._ler("SELECT count(*) FROM platform.payment_accounts WHERE tenant_id = %s",
                                   (loja.TENANT,)), [[0]])
        with self.assertRaises(loja.Recusa):
            loja.criar_conta_proxypay(self.como, "entidade-que-nao-e-numero", "a" * 43)
        with self.assertRaises(loja.Recusa):
            loja.criar_conta_proxypay(self.como, None, "")

    def test_o_passo_de_dentro_grava_o_token_do_no_e_nao_outra_variavel(self) -> None:
        """A ligacao `dentro` -> `criar_conta_proxypay`: o token gravado e o da variavel do Secret."""
        loja.semear_base(self.como, KID, NUMERO, CONTA_META, activar=False)
        token = "c" * 64
        ambiente = valores() | {"KAMBA_DB_HOST": "postgres", "KUBERNETES_SERVICE_HOST": "192.0.2.1",
                                loja.VARIAVEL_DO_WEBHOOK: token, loja.VARIAVEL_DA_ENTIDADE: "99999"}
        with mock.patch.object(loja, "ligacoes", lambda: contextlib.nullcontext(self.como)):
            feita = loja.dentro("conta-proxypay", 1, "", ambiente)
        self.assertEqual((feita["criada"], feita["estado"]), (True, "teste_sandbox_ok"))
        self.assertNotIn(token, json.dumps(feita))
        self.assertEqual(
            self._ler("SELECT webhook_token = %s, entidade FROM platform.payment_accounts WHERE id = %s",
                      (token, loja.CONTA_PROXYPAY)), [[True, "99999"]])

    def test_a_conta_proxypay_repetida_fica_com_o_token_do_no(self) -> None:
        loja.semear_base(self.como, KID, NUMERO, CONTA_META, activar=False)
        um, outro = "a" * 43, "b" * 43
        primeira = loja.criar_conta_proxypay(self.como, "99999", um)
        segunda = loja.criar_conta_proxypay(self.como, "99999", um)
        self.assertEqual((primeira["criada"], primeira["token_rodado"]), (True, False))
        self.assertEqual((segunda["criada"], segunda["token_rodado"]), (False, False))
        self.assertNotIn("webhook_token", primeira, "o token nao volta pela saida do passo")
        self.assertEqual(
            self._ler("SELECT provider, estado, credenciais_ref, entidade, webhook_token = %s "
                      "  FROM platform.payment_accounts WHERE id = %s", (um, loja.CONTA_PROXYPAY)),
            [["proxypay_rps", "teste_sandbox_ok", loja.REF_DA_CHAVE_PROXYPAY, "99999", True]],
        )
        # O `pay` resolve o *token* pelo papel estreito, e ve a conta.
        self.cursor.execute("SET LOCAL ROLE kamba_pay_hooks")
        self.cursor.execute("SELECT account_id, estado FROM platform.resolve_webhook_token(%s)", (um,))
        self.assertEqual([list(x) for x in self.cursor.fetchall()], [[uuid.UUID(loja.CONTA_PROXYPAY), "teste_sandbox_ok"]])
        self.cursor.execute("RESET ROLE")
        # Com outro token no Secret do no (refeito), a corrida seguinte passa a conta a ele.
        terceira = loja.criar_conta_proxypay(self.como, "99999", outro)
        self.assertEqual(terceira["token_rodado"], True)
        self.assertEqual(self._ler("SELECT webhook_token = %s FROM platform.payment_accounts WHERE id = %s",
                                   (outro, loja.CONTA_PROXYPAY)), [[True]])

    def test_as_atestacoes_vao_marcadas_e_so_a_categoria_e_humana(self) -> None:
        self.semear()
        self.assertEqual(
            self._ler(
                "SELECT sujeito_tipo, sujeito_ref, origem, regras FROM platform.screening_decision "
                " WHERE tenant_id = %s ORDER BY 1", (loja.TENANT,),
            ),
            [["categoria", loja.CATEGORIA, "humano", [loja.REGRA_DA_CATEGORIA]]],
        )
        self.assertEqual(
            self._ler("SELECT DISTINCT evidencia_ref FROM platform.onboarding_gate WHERE tenant_id = %s",
                      (loja.TENANT,)),
            [[loja.EVIDENCIA]],
        )
        self.assertEqual(
            self._ler("SELECT actor FROM platform.trust_level WHERE tenant_id = %s", (loja.TENANT,)), [[loja.ACTOR]]
        )

    def test_conferir_apanha_a_loja_trocada(self) -> None:
        self.semear()
        for sql, nome in (
            (f"UPDATE platform.tenant_channels SET estado = 'desligado' WHERE id = '{loja.CANAL}'", "canal"),
            (f"UPDATE platform.tenant_channels SET phone_number_id = '999' WHERE id = '{loja.CANAL}'",
             "phone_number_id"),
            (f"UPDATE platform.tenants SET estado = 'suspenso' WHERE id = '{loja.TENANT}'", "tenant"),
            ("DELETE FROM platform.trust_level", "confianca"),
        ):
            with self.subTest(nome):
                self.cursor.execute("SAVEPOINT s")
                self.cursor.execute(sql)
                with self.assertRaisesRegex(loja.Falha, nome):
                    loja.conferir_base(self.como, NUMERO, CONTA_META)
                self.cursor.execute("ROLLBACK TO SAVEPOINT s")
        # E os identificadores da Meta trocados nos valores, nunca impressos.
        with self.assertRaises(loja.Falha) as erro:
            loja.conferir_base(self.como, "120000000999999", CONTA_META)
        self.assertNotIn("120000000999999", str(erro.exception))

    def test_a_versao_da_chave_de_pesquisa_fica_actual(self) -> None:
        self.semear()
        with self.assertRaisesRegex(loja.Falha, "outra versao actual"):
            loja.semear_base(self.como, "outro-kid", NUMERO, CONTA_META)

    def _oferta(self, sku: str, nome: str, preco: int) -> None:
        with self.como("app") as c:
            c.execute(
                "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, "
                " categoria) VALUES (%s, %s, %s, 'fixo', %s, %s, %s)",
                (loja.TENANT, sku, nome, preco, loja.STOCK_MODO, loja.CATEGORIA),
            )

    def _catalogo(self, decisao: dict) -> list[tuple[str, dict]]:
        pedidos: list[tuple[str, dict]] = []

        def chamar(rota: str, corpo: dict) -> tuple[int, dict]:
            pedidos.append((rota, corpo))
            if rota == "/internal/upsert-product-draft":
                self._oferta(corpo["sku"], corpo["nome"], int(corpo["preco_minor"]))
                return 200, {"tipo": "ok", "valor": {}}
            if rota == "/internal/screen":
                return 200, {"tipo": "ok", "valor": decisao}
            return 500, {}

        with self.assertRaisesRegex(loja.Falha, "condicional"):
            loja.semear_catalogo(self.como, chamar)
        return pedidos

    def test_sem_modelo_o_produto_nao_se_publica_e_nenhuma_revisao_e_inventada(self) -> None:
        self.semear()
        pedidos = self._catalogo({"decisao": "condicional", "publicavel": False})
        self.assertEqual([r for r, _ in pedidos],
                         ["/internal/upsert-product-draft", "/internal/screen"])
        self.assertEqual(
            self._ler("SELECT count(*) FROM platform.screening_decision WHERE tenant_id = %s AND "
                      "sujeito_tipo = 'produto'", (loja.TENANT,)),
            [[0]],
        )

    def test_o_stock_so_se_declara_ou_sobe(self) -> None:
        self.semear()
        self._catalogo({"decisao": "condicional", "publicavel": False})
        sku = loja.OFERTAS[0][0]
        estado = "SELECT stock_quantidade, stock_reservada FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s"
        self.assertEqual(self._ler(estado, (loja.TENANT, sku)), [[loja.STOCK, 0]])
        # Cinco reservadas por uma encomenda por pagar: a corrida seguinte repoe o
        # disponivel subindo a quantidade, e nao liberta a reserva.
        self.cursor.execute("UPDATE platform.offer_terms SET stock_reservada = 5 WHERE tenant_id = %s AND sku = %s",
                            (loja.TENANT, sku))
        self._catalogo({"decisao": "condicional", "publicavel": False})
        self.assertEqual(self._ler(estado, (loja.TENANT, sku)), [[loja.STOCK + 5, 5]])
        # Uma quantidade acima do alvo nao desce.
        self.cursor.execute("UPDATE platform.offer_terms SET stock_quantidade = 90 WHERE tenant_id = %s AND sku = %s",
                            (loja.TENANT, sku))
        self._catalogo({"decisao": "condicional", "publicavel": False})
        self.assertEqual(self._ler(estado, (loja.TENANT, sku)), [[90, 5]])

    def test_pagaveis_conta_o_prazo_e_a_folga(self) -> None:
        self.semear()
        conta = str(uuid.uuid4())
        cliente = str(uuid.uuid4())
        with self.como("batch") as c:
            c.execute(
                "INSERT INTO platform.payment_accounts (id, beneficiary_kind, tenant_id, provider, webhook_token, "
                " liquidacao_destino, estado) VALUES (%s, 'pme', %s, 'manual', gen_random_uuid()::text, "
                " 'conta_pme_fora_plataforma', 'ativo')",
                (conta, loja.TENANT),
            )
        with self.como("identity") as c:
            c.execute("INSERT INTO platform.contacts (contact_id, tenant_id) VALUES (%s, %s)", (cliente, loja.TENANT))
        with self.como("app") as c:
            c.execute(
                "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
                "VALUES (%s, %s, %s, 250000, '[]'::jsonb) RETURNING id::text",
                (loja.TENANT, cliente, f"intent-{uuid.uuid4().hex[:12]}"),
            )
            encomenda = c.fetchone()[0]
            c.execute(
                "INSERT INTO platform.payment_charges (tenant_id, order_id, account_id, provider, metodo, "
                " amount_minor, valid_until) VALUES (%s, %s, %s, 'manual', 'manual', 250000, now() + interval '1 day')",
                (loja.TENANT, encomenda, conta),
            )
        self.assertEqual(loja.pagaveis(self.como), 1)
        self.cursor.execute(
            "UPDATE platform.payment_charges SET valid_until = now() - interval '3 hours' WHERE order_id = %s",
            (encomenda,),
        )
        self.assertEqual(loja.pagaveis(self.como), 0)
        self.assertEqual(loja.pagaveis(self.como, folga_h=4), 1)


if __name__ == "__main__":
    unittest.main()
