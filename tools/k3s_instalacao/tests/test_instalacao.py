"""A instalacao do k3s (KAM-271): a recusa do ambiente, as somas e o que nao se versiona.

A instalacao inteira ensaia-se em tres nos, fora do CI, pelo
`infra/k3s/instalacao/ensaio/ensaio.py`.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
INSTALACAO = RAIZ / "infra" / "k3s" / "instalacao"
#: O que nao e `staging`, e o que a recusa tem de nomear.
OUTROS = {"prod": "prod", "dev": "dev", "": "vazio", "Staging": "Staging", "staging ": "staging ", "stagingx": "stagingx"}


def _obter():
    especificacao = importlib.util.spec_from_file_location("obter", INSTALACAO / "obter.py")
    modulo = importlib.util.module_from_spec(especificacao)
    especificacao.loader.exec_module(modulo)
    return modulo


@unittest.skipIf(os.name == "nt", "o `instalar.sh` corre em Linux; no Windows corre-se em contentor")
class TestRecusa(unittest.TestCase):
    """Cada ambiente recusado em cada um dos tres sitios, antes de qualquer comando."""

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.registo = self.pasta / "chamados"
        falsos = self.pasta / "bin"
        falsos.mkdir()
        for nome in ("ip", "nft", "ss", "openssl", "sha256sum", "systemctl", "mkdir", "mktemp", "id", "uname",
                     "cp", "mv", "tee", "install", "touch", "chmod", "chown", "curl", "k3s"):
            falso = falsos / nome
            falso.write_text(f"#!/bin/sh\necho {nome} >> {self.registo}\nexit 1\n", encoding="utf-8")
            falso.chmod(0o755)
        self.ambiente = {**os.environ, "PATH": f"{falsos}:{os.environ['PATH']}", "KAMBA_RAIZ_DE_ENSAIO": str(self.pasta)}

    def correr(self, opcao: str, config: str, marca: str = "staging") -> subprocess.CompletedProcess:
        ficheiro = self.pasta / "no.env"
        ficheiro.write_text(f"KAMBA_ENV={config}\n", encoding="utf-8")
        (self.pasta / "etc" / "kamba").mkdir(parents=True, exist_ok=True)
        (self.pasta / "etc" / "kamba" / "ambiente").write_text(f"KAMBA_ENV={marca}\nOUTRA=1\n", encoding="utf-8")
        return subprocess.run(
            ["bash", str(INSTALACAO / "instalar.sh"), "--ambiente", opcao, "--config", str(ficheiro),
             "--artefactos", str(self.pasta)],
            capture_output=True, text=True, env=self.ambiente,
        )

    def recusou(self, feito: subprocess.CompletedProcess, nome: str) -> None:
        self.assertEqual(feito.returncode, 3, feito.stderr)
        self.assertIn(f"ambiente recusado: '{nome}'", feito.stderr)
        self.assertFalse(self.registo.exists(), "correu um comando antes de recusar")

    def test_pela_opcao(self) -> None:
        for outro, nome in OUTROS.items():
            if outro != "prod":
                with self.subTest(outro):
                    self.recusou(self.correr(outro, "staging"), nome)
        # `prod` na opcao, e `staging` na configuracao: recusa a configuracao.
        self.recusou(self.correr("prod", "staging"), "staging")

    def test_pela_configuracao(self) -> None:
        for outro, nome in OUTROS.items():
            with self.subTest(outro):
                self.recusou(self.correr("staging", outro), nome)

    def test_pela_marca_do_servidor(self) -> None:
        for outro, nome in OUTROS.items():
            with self.subTest(outro):
                self.recusou(self.correr("staging", "staging", outro), nome)

    def test_marca_com_duas_linhas(self) -> None:
        for marca in ("staging\nKAMBA_ENV=prod", "prod\nKAMBA_ENV=staging"):
            with self.subTest(marca):
                feito = self.correr("staging", "staging", marca)
                self.assertEqual(feito.returncode, 3, feito.stderr)
                self.assertFalse(self.registo.exists())

    def test_servidor_sem_marca(self) -> None:
        ficheiro = self.pasta / "no.env"
        ficheiro.write_text("KAMBA_ENV=staging\n", encoding="utf-8")
        self.recusou(subprocess.run(
            ["bash", str(INSTALACAO / "instalar.sh"), "--ambiente", "staging", "--config", str(ficheiro),
             "--artefactos", str(self.pasta)],
            capture_output=True, text=True, env=self.ambiente,
        ), "vazio")

    def test_staging_nos_tres_passa_a_recusa(self) -> None:
        """O controlo: sem ele, um guiao que recusasse tudo passava os de cima."""
        feito = self.correr("staging", "staging")
        self.assertEqual(feito.returncode, 4, feito.stderr)

    def test_prod_recusa_tudo_o_que_nao_seja_prod(self) -> None:
        """KAM-574: um servidor de `staging` nunca fica marcado como producao, nem o contrario."""
        self.recusou(self.correr("prod", "prod", "staging"), "staging")
        self.recusou(self.correr("prod", "prod", ""), "vazio")
        self.recusou(self.correr("staging", "prod", "prod"), "prod")
        self.assertEqual(self.correr("prod", "prod", "prod").returncode, 4)

    def test_configuracao_que_nao_se_executa(self) -> None:
        ficheiro = self.pasta / "no.env"
        for linha in ("KAMBA_ENV=staging; touch x", "OUTRA=1", "KAMBA_ENV=staging\nKAMBA_ENV=staging", "sem igual"):
            with self.subTest(linha):
                ficheiro.write_text(linha + "\n", encoding="utf-8")
                feito = subprocess.run(
                    ["bash", str(INSTALACAO / "instalar.sh"), "--ambiente", "staging", "--config", str(ficheiro),
                     "--artefactos", "."],
                    capture_output=True, text=True, env=self.ambiente, cwd=self.pasta,
                )
                self.assertIn(feito.returncode, (2, 3), feito.stderr)
                self.assertFalse((self.pasta / "x").exists())


class TestOAcessoDeExcepcao(unittest.TestCase):
    """O portao das decisoes de pagamento em `staging` (KAM-484). O guiao inteiro ensaiou-se num servidor
    descartavel: `docs/evidencia/KAM-484.md`."""

    GUIAO = INSTALACAO / "acesso-de-excepcao.sh"

    @unittest.skipIf(os.name == "nt", "o guiao corre em Linux")
    def test_so_staging(self) -> None:
        for argumentos in ((), ("--ambiente", "prod"), ("--ambiente", "Staging"), ("--ambiente", "prod", "--retirar"),
                           # E um servidor que nao diz que o e, como esta maquina.
                           ("--ambiente", "staging", "--chaves", "/dev/null"), ("--ambiente", "staging", "--retirar")):
            with self.subTest(argumentos=argumentos):
                feito = subprocess.run(["bash", str(self.GUIAO), *argumentos], capture_output=True, text=True)
                self.assertEqual(feito.returncode, 3, feito.stderr)

    def test_o_sshd_e_o_sudoers_sao_os_do_host_base(self) -> None:
        guiao = (INSTALACAO / "portao.sh").read_text(encoding="utf-8")
        modelo = (RAIZ / "infra" / "modules" / "host-base" / "cloud-init.yaml.tftpl").read_text(encoding="utf-8")
        [bloco] = re.findall(r"^Match User breakglass\n.*?^Match all$", guiao, flags=re.M | re.S)
        self.assertIn(re.sub("^", "      ", bloco, flags=re.M), modelo)
        for linha in ("Cmnd_Alias KAMBA_BREAKGLASS = /usr/local/sbin/kamba-breakglass sessao",
                      'Defaults!KAMBA_BREAKGLASS env_keep += "SSH_USER_AUTH SSH_ORIGINAL_COMMAND"'):
            self.assertIn(f"\n{linha}\n", guiao)
            self.assertIn(f"\n      {linha}\n", modelo)


@unittest.skipIf(os.name == "nt", "o guiao corre em Linux")
class TestAConsolaDeProducao(unittest.TestCase):
    """O que o `consola-de-producao.sh` exige antes de escrever (KAM-613). O guiao inteiro ensaiou-se num servidor
    descartavel com k3s: `docs/evidencia/KAM-613.md`."""

    GUIAO = INSTALACAO / "consola-de-producao.sh"
    ORDEM = "2027-01-04, no chat do projecto"

    def exigencias(self, decidem: str = "ana rui", ordem: str = ORDEM, abertas: str = "{ 80, 443 }", ssh: str = "port 22",
                   escuta: str = "", mexidas: bool = False, sai: int = 0, antes: str = "",
                   perfis: str = "pagamentos:ana ssh-ed25519 AA\n") -> subprocess.CompletedProcess[str]:
        [funcao] = re.findall(r"^exigencias\(\) \{\n.*?^\}$", self.GUIAO.read_text(encoding="utf-8"), flags=re.M | re.S)
        with tempfile.TemporaryDirectory() as pasta:
            regras = 'iifname != "eth0" accept\n' + (f"tcp dport {abertas} accept\n" if abertas else "") + "counter drop\n"
            for nome, texto in (("vigor", regras), ("regras", regras + "x\n" * mexidas), ("sshd", ssh + "\n"), ("ss", escuta),
                                ("antes", antes), ("perfis", perfis)):
                (Path(pasta) / nome).write_text(texto, encoding="utf-8")
            texto = f"""set -euo pipefail
cd {pasta}
falhar() {{ echo "$1" >&2; exit "${{2:-1}}"; }}
nft() {{ cat regras; }}
ss() {{ cat ss; }}
sshd() {{ cat sshd; return {sai}; }}
decidem=" {decidem} " ORDEM='{ordem}' PERFIS=antes perfis=$(cat perfis)$'\\n'
{funcao.replace("/etc/kamba/.regras-em-vigor", "vigor")}
exigencias"""
            return subprocess.run(["bash", "-c", texto], capture_output=True, text=True)

    def test_aceita(self) -> None:
        duas = "pagamentos:ana ssh-ed25519 AA\npagamentos:rui ssh-ed25519 BB\n"
        for caso in ({}, {"decidem": ""}, {"abertas": ""}, {"abertas": "443"}, {"abertas": "{ 2222, 443 }"},
                     # Tirar a chave roubada da segunda pessoa nao espera pela ordem nem por outra pessoa.
                     {"antes": duas, "decidem": "ana", "ordem": "", "abertas": "22"}):
            with self.subTest(caso):
                feito = self.exigencias(**caso)
                self.assertEqual((feito.returncode, feito.stderr), (0, ""))

    def test_recusa(self) -> None:
        for caso, porque in (
            ({"decidem": "ana"}, "mesma pessoa"), ({"ordem": "  "}, "--ordem"), ({"ordem": "x" * 201}, "--ordem"),
            ({"decidem": "ana", "antes": "pagamentos:ana ssh-ed25519 BB\npagamentos:rui ssh-ed25519 CC\n"}, "mesma pessoa"),
            ({"decidem": "ana", "antes": "nomes:ana ssh-ed25519 AA\n"}, "mesma pessoa"),
            ({"ordem": "", "antes": "pagamentos:rui ssh-ed25519 CC\n"}, "--ordem"),
            ({"abertas": "{ 22, 443 }"}, "Internet"), ({"abertas": "22"}, "Internet"), ({"ssh": "port 2222\nport 443"}, "Internet"),
            ({"ssh": "port 22\nlistenaddress 0.0.0.0:443"}, "Internet"), ({"ssh": "port 22\nlistenaddress [::]:443"}, "Internet"),
            ({"escuta": 'LISTEN 0 128 *:443 *:* users:(("systemd",pid=1,fd=3))\n'}, "Internet"),
            ({"mexidas": True}, "nao se sabe"), ({"ssh": ""}, "em que porta"), ({"ssh": "", "sai": 255}, "em que porta")):
            with self.subTest(caso):
                feito = self.exigencias(**caso)
                self.assertEqual(feito.returncode, 3, feito.stderr)
                self.assertIn(porque, feito.stderr)

    def test_so_num_servidor_de_producao(self) -> None:
        for argumentos in (("--chaves", "/dev/null", "--ordem", self.ORDEM), ("--retirar",)):
            feito = subprocess.run(["bash", str(self.GUIAO), *argumentos], capture_output=True, text=True)
            self.assertEqual(feito.returncode, 3, feito.stderr)


class TestARedeDasPessoas(unittest.TestCase):
    """O que os dois guioes do KAM-653 recusam, sem rede nem cluster. Inteiros, ensaiaram-se num servidor descartavel:
    `docs/evidencia/KAM-653.md`."""

    CHAVE, OUTRA = "A" * 43 + "=", "B" * 42 + "A="
    APARELHOS = f"ana portatil consola 2 {CHAVE}\nrui portatil pagina 3 {OUTRA}\n"

    def setUp(self) -> None:
        if os.name == "nt":
            raise unittest.SkipTest("os guioes correm em Linux")
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        (self.pasta / "etc/kamba").mkdir(parents=True)
        falsos = self.pasta / "bin"
        falsos.mkdir()
        # Passa a exigencia de root, e para no primeiro comando que mudava o servidor ou o cluster.
        for nome, corpo in (("id", "echo 0"), ("systemctl", "exit 1"), ("nft", f"echo mudou > {self.pasta}/mudou; exit 1")):
            (falsos / nome).write_text(f"#!/bin/sh\n{corpo}\n", encoding="utf-8")
            (falsos / nome).chmod(0o755)
        self.ambiente = {**os.environ, "PATH": f"{falsos}:{os.environ['PATH']}", "KAMBA_RAIZ_DE_ENSAIO": str(self.pasta)}

    def correr(self, guiao: str, lista: str, *opcoes: str, ambiente: str = "staging", marca: str = "", config: str = "") -> tuple[int, str]:
        (self.pasta / "etc/kamba/ambiente").write_text(f"KAMBA_ENV={marca or ambiente}\n", encoding="utf-8")
        (self.pasta / "no.env").write_text(config or (
            f"KAMBA_ENV={ambiente}\nKAMBA_DOMINIO=loja.exemplo.test\nKAMBA_PORTA_DAS_PESSOAS=51830\n"), encoding="utf-8")
        (self.pasta / "lista").write_text(lista, encoding="utf-8")
        feito = subprocess.run(
            ["bash", str(INSTALACAO / guiao), "--ambiente", ambiente, "--config", str(self.pasta / "no.env"),
             {"rede-das-pessoas.sh": "--aparelhos", "pagina-dos-gestores.sh": "--pessoas"}[guiao], str(self.pasta / "lista"), *opcoes],
            capture_output=True, text=True, env=self.ambiente)
        return feito.returncode, feito.stderr

    def test_recusam_outro_ambiente(self) -> None:
        for guiao in ("rede-das-pessoas.sh", "pagina-dos-gestores.sh"):
            for ambiente, marca in (("dev", "dev"), ("staging", "prod"), ("prod", "staging")):
                with self.subTest(guiao=guiao, ambiente=ambiente, marca=marca):
                    self.assertEqual(self.correr(guiao, self.APARELHOS, ambiente=ambiente, marca=marca)[0], 3)

    def test_uma_linha_que_nao_serve_recusa_a_lista_toda(self) -> None:
        for linha, porque in (
            (f"rui portatil tudo 4 {self.OUTRA}", "linha ilegivel"), (f"rui portatil pagina 4 {'B' * 43}=", "linha ilegivel"),
            (f"rui portatil pagina 4 {self.OUTRA} a mais", "linha ilegivel"), (f"Rui portatil pagina 4 {self.OUTRA}", "linha ilegivel"),
            (f"rui portatil pagina 1 {self.OUTRA}", "de 2 a 254"), (f"rui portatil pagina 255 {self.OUTRA}", "de 2 a 254"),
            (f"rui portatil pagina 2 {self.OUTRA}", "repetido"), (f"ana portatil pagina 4 {self.OUTRA}", "repetido"),
            (f"rui portatil pagina 4 {self.CHAVE}", "repetido"),
        ):
            with self.subTest(linha):
                codigo, erro = self.correr("rede-das-pessoas.sh", f"ana portatil consola 2 {self.CHAVE}\n{linha}\n")
                self.assertEqual((codigo, porque in erro), (2, True), erro)
        self.assertEqual(self.correr("rede-das-pessoas.sh", "# ninguem\n")[0], 2)
        self.assertFalse((self.pasta / "etc/wireguard").exists())

    def test_em_prod_so_com_ordem_menos_para_tirar(self) -> None:
        config = "KAMBA_ENV=prod\nKAMBA_DOMINIO=l.test\nKAMBA_PORTA_DAS_PESSOAS=51830\nKAMBA_DOMINIO_DA_GESTAO=g.test\n"
        for guiao, lista, quem in (("rede-das-pessoas.sh", "aparelhos", self.APARELHOS), ("pagina-dos-gestores.sh", "pessoas", "ana pagamentos x\nrui nomes y\n")):
            menos = quem.splitlines(keepends=True)[1]
            self.assertEqual(self.correr(guiao, quem, ambiente="prod", config=config)[0], 3)
            self.assertEqual(self.correr(guiao, quem, "--ordem", "  ", ambiente="prod", config=config)[0], 3)
            self.assertNotEqual(self.correr(guiao, quem, "--ordem", "a 2 de Janeiro, no chat", ambiente="prod", config=config)[0], 3)
            ja = self.pasta / "etc/kamba" / guiao.removesuffix(".sh")
            ja.mkdir(parents=True)
            (ja / lista).write_text(quem, encoding="utf-8")
            self.assertNotEqual(self.correr(guiao, menos, ambiente="prod", config=config)[0], 3)
            # Passa da ordem, e a raiz de ensaio para-o ali, antes de tocar no servidor.
            self.assertEqual(self.correr(guiao, menos, ambiente="prod", config=config)[0], 4)
            if guiao == "rede-das-pessoas.sh":
                self.assertEqual(self.correr(guiao, quem.replace("consola", "pagina"), ambiente="prod", config=config)[0], 4)
            # O mesmo com mais do que tinha nao e tirar.
            mais = menos.replace(" pagina ", " consola ").replace(" nomes ", " pagamentos ")
            self.assertEqual(self.correr(guiao, mais, ambiente="prod", config=config)[0], 3)

    def test_ver_documentos_e_decidir_pagamentos_na_mesma_pessoa_pede_ordem_tambem_em_staging(self) -> None:
        config = "KAMBA_ENV=staging\nKAMBA_DOMINIO=l.test\nKAMBA_DOMINIO_DA_GESTAO=g.test\n"
        junta = "ana pagamentos x\nrui pagamentos+documentos y\n"
        correr = lambda lista, *opcoes: self.correr("pagina-dos-gestores.sh", lista, *opcoes, config=config)  # noqa: E731
        codigo, erro = correr(junta)
        self.assertEqual((codigo, "rui com os dois perfis" in erro), (3, True), erro)
        self.assertEqual(correr(junta, "--ordem", "a 2 de Janeiro, no chat")[0], 4)
        self.assertEqual(correr("ana pagamentos x\nrui documentos y\n")[0], 4)
        # A que ja la esta com ordem nao a volta a pedir; outra chave com os dois, sim.
        ja = self.pasta / "etc/kamba/pagina-dos-gestores"
        ja.mkdir(parents=True)
        (ja / "pessoas").write_text(junta, encoding="utf-8")
        self.assertEqual(correr(junta + "eva nomes z\n")[0], 4)
        self.assertEqual(correr(junta + "rui pagamentos+documentos w\n")[0], 3)

    def _da_pagina(self, chamada: str, kc: str) -> subprocess.CompletedProcess[str]:
        """As funcoes do guiao com um cluster falso, que escreve o que lhe pedem em `pedidos`."""
        texto = (INSTALACAO / "pagina-dos-gestores.sh").read_text(encoding="utf-8")
        funcoes = re.search(r"^trocar_os_pods\(\) \{\n.*?^\}\n", texto, flags=re.M | re.S).group(0) + re.search(r"^lembrar\(\).*\n", texto, flags=re.M).group(0)
        return subprocess.run(["bash", "-euo", "pipefail", "-c", f"PASTA={self.pasta}\nkc() {{ echo \"$*\" >> {self.pasta}/pedidos; {kc}; }}\n{funcoes}\n{chamada}"],
                              capture_output=True, text=True)

    def test_a_pagina_reinicia_se_mesmo_com_o_porteiro_em_baixo_ou_sem_ele(self) -> None:
        ha = 'case "$*" in "get deployment"*) echo deployment ;; *) {} ;; esac'
        for que, kc, codigo in (("em baixo", ha.format('[ "$2" != deployment/gestao-porteiro ] || return 1; [ "$3" != deployment/gestao-porteiro ]'), 1),
                                ("sem ele", 'case "$*" in "get deployment gestao "*) echo deployment ;; esac', 0)):
            with self.subTest(que):
                (self.pasta / "pedidos").unlink(missing_ok=True)
                feito = self._da_pagina("trocar_os_pods", kc)
                self.assertEqual(feito.returncode, codigo, feito.stderr)
                pedidos = (self.pasta / "pedidos").read_text(encoding="utf-8")
                self.assertIn("rollout restart deployment/gestao\n", pedidos)
                self.assertEqual("rollout restart deployment/gestao-porteiro\n" in pedidos, que == "em baixo")

    def test_as_chaves_que_sairam_ficam_para_se_conferirem(self) -> None:
        sempre = self.pasta / "pessoas-de-sempre"
        sempre.touch()
        for lista in ("ana x\nrui y", "rui y", "", "rui y\neva z"):
            self.assertEqual(self._da_pagina(f"lembrar '{lista}'", "true").returncode, 0)
        self.assertEqual(sempre.read_text(encoding="utf-8"), "ana x\nrui y\neva z\n")
        self.assertNotIn("pessoas-de-sempre\"; }", (INSTALACAO / "pagina-dos-gestores.sh").read_text(encoding="utf-8").split("desligar()")[1].split("}")[0])

    def test_os_dois_perfis_e_mais_ninguem(self) -> None:
        """As regras que o guiao escreve: o SSH so para `consola`, e tudo o resto cai."""
        texto = (INSTALACAO / "rede-das-pessoas.sh").read_text(encoding="utf-8")
        funcao = re.search(r"^regras\(\) \{\n.*?^\}\n", texto, flags=re.M | re.S).group(0)
        feito = subprocess.run(["bash", "-euc", "REDE=kamba-pessoas SERVIDOR=10.90.0.1 PORTA_DA_GESTAO=8443 SSH=22 "
                                f"todos='10.90.0.2, 10.90.0.3' consolas=10.90.0.2\n{funcao}\nregras"], check=True, capture_output=True, text=True)
        linhas = [li.strip() for li in feito.stdout.splitlines() if not li.strip().startswith("#")]
        self.assertEqual(linhas[5:], [
            'iifname != { "lo", "kamba-pessoas" } ct state established,related ip daddr 10.90.0.0/24 accept',
            'iifname != { "lo", "kamba-pessoas" } ip daddr 10.90.0.0/24 counter drop',
            'iifname != "kamba-pessoas" accept',
            "ip daddr 10.90.0.1 icmp type { echo-request, destination-unreachable } accept",
            "ip saddr { 10.90.0.2, 10.90.0.3 } ip daddr 10.90.0.1 tcp dport 8443 accept",
            "ip saddr { 10.90.0.2 } ip daddr 10.90.0.1 tcp dport { 22 } accept",
            "counter drop", "}", "}",
        ])


class _Corpo(io.BytesIO):
    status = 200
    headers: dict[str, str] = {}


class TestObter(unittest.TestCase):
    """O que nao tem a soma fixada nao fica na pasta."""

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.obter = _obter()
        self.pedidos: list[str] = []
        self.cortados = 0
        certa = hashlib.sha256(b"certo").hexdigest()
        self.fixadas = {
            "K3S_VERSAO": "v1+k3s1", "K3S_SHA256": certa, "K3S_IMAGENS_SHA256": certa,
            "CERT_MANAGER_VERSAO": "v2", "CERT_MANAGER_SHA256": certa,
        }

    def abrir(self, conteudo: bytes):
        def responder(pedido, timeout):
            self.pedidos.append(pedido.full_url)
            inicio = pedido.get_header("Range")
            corpo = _Corpo(conteudo[int(inicio[6:-1]):] if inicio else conteudo)
            corpo.status = 206 if inicio else 200
            corpo.headers = {"Content-Length": str(len(corpo.getvalue()) + self.cortados)}
            return corpo

        return responder

    def test_guarda_o_que_confere_e_nao_o_pede_outra_vez(self) -> None:
        self.assertEqual(len(self.obter.obter(self.pasta, self.fixadas, self.abrir(b"certo"))), 3)
        self.assertEqual(self.obter.obter(self.pasta, self.fixadas, self.abrir(b"certo")), [])
        self.assertEqual(len(self.pedidos), 3)
        self.assertIn("/cert-manager/releases/download/v2/cert-manager.yaml", self.pedidos[2])
        self.assertIn("/v1%2Bk3s1/k3s", self.pedidos[0])

    def test_recusa_a_soma_divergente(self) -> None:
        with self.assertRaises(self.obter.SomaDivergenteError):
            self.obter.obter(self.pasta, self.fixadas, self.abrir(b"outro"))
        self.assertEqual(list(self.pasta.iterdir()), [])

    def test_continua_uma_descarga_a_meio(self) -> None:
        (self.pasta / "k3s.parcial").write_bytes(b"cer")
        self.assertEqual(len(self.obter.obter(self.pasta, self.fixadas, self.abrir(b"certo"))), 3)
        self.assertEqual((self.pasta / "k3s").read_bytes(), b"certo")

    def test_uma_ligacao_cortada_nao_e_uma_soma_divergente(self) -> None:
        self.cortados = 3
        with self.assertRaises(self.obter.DescargaIncompletaError):
            self.obter.obter(self.pasta, self.fixadas, self.abrir(b"cer"))
        self.assertEqual([f.name for f in self.pasta.iterdir()], ["k3s.parcial"])
        self.cortados = 0
        self.obter.obter(self.pasta, self.fixadas, self.abrir(b"certo"))
        self.assertEqual((self.pasta / "k3s").read_bytes(), b"certo")

    def test_um_servidor_que_ignora_o_pedido_de_continuar(self) -> None:
        (self.pasta / "k3s.parcial").write_bytes(b"cer")

        def responder(pedido, timeout):
            corpo = _Corpo(b"certo")
            corpo.headers = {"Content-Length": "5"}
            return corpo

        self.obter.obter(self.pasta, self.fixadas, responder)
        self.assertEqual((self.pasta / "k3s").read_bytes(), b"certo")

    def test_uma_metade_estragada_nao_passa(self) -> None:
        (self.pasta / "k3s.parcial").write_bytes(b"XXX")
        with self.assertRaises(self.obter.SomaDivergenteError):
            self.obter.obter(self.pasta, self.fixadas, self.abrir(b"certo"))
        self.assertEqual(list(self.pasta.iterdir()), [])

    def test_as_somas_versionadas_tem_forma_de_soma(self) -> None:
        fixadas = self.obter.versoes()
        self.assertRegex(fixadas["K3S_VERSAO"], r"^v\d+\.\d+\.\d+\+k3s\d+$")
        for _base, _versao, chave in self.obter.ARTEFACTOS.values():
            self.assertRegex(fixadas[chave], r"^[0-9a-f]{64}$")


class TestOQueSeVersiona(unittest.TestCase):
    def textos(self) -> dict[str, str]:
        return {
            str(f.relative_to(RAIZ)): f.read_text(encoding="utf-8")
            for f in sorted((RAIZ / "infra" / "k3s" / "instalacao").rglob("*"))
            if f.is_file() and "__pycache__" not in f.parts
        }

    def test_todas_as_imagens_por_digest(self) -> None:
        """Inclui a do Pod auxiliar dos discos, que vai num ConfigMap e o `supply_chain` nao le."""
        vistas = 0
        for nome, texto in self.textos().items():
            if not nome.endswith(".yaml"):
                continue
            for imagem in re.findall(r"^\s*(?:- )?image:\s*(\S+)\s*$", texto, flags=re.M):
                vistas += 1
                self.assertRegex(imagem, r":[\w.-]+@sha256:[0-9a-f]{64}$", nome)
        self.assertGreaterEqual(vistas, 6)

    def test_a_imagem_do_pod_auxiliar_esta_no_inventario(self) -> None:
        texto = (INSTALACAO / "manifestos" / "discos.yaml").read_text(encoding="utf-8")
        digest = re.search(r"python:\S+@(sha256:[0-9a-f]{64})", texto).group(1)
        self.assertIn(digest, (RAIZ / "ci" / "supply-chain" / "imagens.yaml").read_text(encoding="utf-8"))

    def test_nenhum_endereco_na_instalacao(self) -> None:
        # `0.0.0.0`, o laco local, a rede de documentacao do ensaio e a dos servicos do k3s nao sao de ninguem.
        permitidos = {"0.0.0.0", "127.0.0.1", "192.0.2.9", "10.43.0.0", "10.43.0.10", "10.43.0.81",
                      # A rede privada das pessoas e o Service da pagina dos gestores (KAM-653): iguais em todos os servidores.
                      "10.43.0.82", "10.90.0.0", "10.90.0.1", "10.90.0.2"}
        for nome, texto in self.textos().items():
            vistos = set(re.findall(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])", texto))
            self.assertLessEqual(vistos, permitidos, nome)

    def test_a_configuracao_de_exemplo_nao_traz_valores(self) -> None:
        linhas = (INSTALACAO / "no.env.exemplo").read_text(encoding="utf-8").splitlines()
        com_valor = {li for li in linhas if "=" in li and not li.startswith("#") and not li.endswith("=")}
        self.assertEqual(com_valor, {"KAMBA_ENV=staging", "KAMBA_ENTRADA=nao"})

    def test_nenhuma_chave_privada_nem_porta_publica(self) -> None:
        """A porta publica vem da configuracao: no manifesto so ha a marca dela."""
        for manifesto in sorted((INSTALACAO / "manifestos").glob("*.yaml")):
            texto = manifesto.read_text(encoding="utf-8")
            self.assertNotRegex(texto, r"hostNetwork|NodePort|LoadBalancer|privileged: true|PRIVATE KEY")
            for trecho in re.findall(r"hostPort: (\S+)(?:\n\s+(hostIP: \S+))?", texto):
                self.assertIn(
                    (manifesto.name, *trecho),
                    {
                        ("entrada.yaml", '"@PORTA_HTTP@"', ""),
                        ("entrada.yaml", '"@PORTA_DA_ENTRADA@"', ""),
                        ("registo.yaml", "5000", 'hostIP: "@IP_DO_REGISTO@"'),
                        # KAM-653: a da pagina dos gestores, so no endereco da rede privada das pessoas.
                        ("entrada-da-gestao.yaml", "8443", "hostIP: 10.90.0.1"),
                    },
                )
            esperadas = {"entrada.yaml": 2, "registo.yaml": 1, "entrada-da-gestao.yaml": 1}.get(manifesto.name, 0)
            self.assertEqual(len(re.findall("hostPort", texto)), esperadas, manifesto.name)

    def test_o_registo_exige_certificado_de_cliente(self) -> None:
        texto = (INSTALACAO / "manifestos" / "registo.yaml").read_text(encoding="utf-8")
        for nome, valor in {
            "REGISTRY_HTTP_TLS_CERTIFICATE": "/tls/servidor.crt",
            "REGISTRY_HTTP_TLS_KEY": "/tls/servidor.key",
            "REGISTRY_HTTP_TLS_CLIENTCAS": '"[/tls/ca.crt]"',
        }.items():
            self.assertRegex(texto, rf"- name: {nome}\n\s+value: {re.escape(valor)}\n")

    def test_a_conta_dos_discos_tem_o_nome_que_o_provisionador_procura(self) -> None:
        """O provisionador poe nos Pods auxiliares esta conta, pelo nome; outra deixa os volumes por criar."""
        texto = (INSTALACAO / "manifestos" / "discos.yaml").read_text(encoding="utf-8")
        nome = "local-path-provisioner-service-account"
        self.assertIn(f"kind: ServiceAccount\n    metadata:\n", texto)
        self.assertEqual(texto.count(f"serviceAccountName: {nome}\n"), 1)
        self.assertRegex(texto, rf"kind: ServiceAccount\n    metadata:\n(      #.*\n)*      name: {nome}\n")
        self.assertEqual(texto.count(f"kind: ServiceAccount\n        name: {nome}\n"), 2)

    def test_o_cluster_diz_que_ambiente_e(self) -> None:
        """O contrato com o KAM-272: nome, espaco, chave e valor."""
        texto = (INSTALACAO / "manifestos" / "ambiente.yaml").read_text(encoding="utf-8")
        corpo = "".join(li for li in texto.splitlines(keepends=True) if not li.startswith("#"))
        self.assertEqual(
            corpo,
            "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: kamba-ambiente\n  namespace: kube-system\n"
            "data:\n  ambiente: \"@AMBIENTE@\"\n",
        )
        self.assertIn("  publicar ambiente.yaml\n", (INSTALACAO / "instalar.sh").read_text(encoding="utf-8"))

    def test_a_entrada_le_so_o_espaco_dela_e_sem_painel(self) -> None:
        """O HTTP-01 do cert-manager pede-lhe `Ingress` e `Secret`, e so no espaco da rota (KAM-581)."""
        texto = (INSTALACAO / "manifestos" / "entrada.yaml").read_text(encoding="utf-8")
        self.assertNotRegex(texto, r"--api|--accesslog|insecure|trustedips|kubernetescrd")
        self.assertEqual(texto.count("    kind: ClusterRole\n    metadata:"), 1)
        self.assertIn("--providers.kubernetesingress.namespaces=kamba-entrada", texto)
        papel_global = re.search(r"kind: ClusterRole\n    metadata:\n      name: kamba-traefik\n    rules:\n((?:      .*\n)+)", texto).group(1)
        self.assertEqual(re.findall(r"resources: \[(.*)\]", papel_global), ['"nodes"', '"ingressclasses"'])
        self.assertIn("kind: Role\n    metadata:\n      name: kamba-traefik\n      namespace: kamba-entrada\n", texto)
        pontos = set(re.findall(r"--entrypoints\.(\w+)\.address", texto))
        self.assertEqual(pontos, {"saude", "web", "websecure"})

    def test_a_rota_so_pelo_https_e_com_o_certificado_do_emissor(self) -> None:
        texto = (INSTALACAO / "manifestos" / "rota-publica.yaml").read_text(encoding="utf-8")
        self.assertIn("cert-manager.io/cluster-issuer: kamba-http", texto)
        self.assertIn("router.entrypoints: websecure", texto)
        self.assertIn("name: proxy-tls\n", texto)
        self.assertIn("number: 8443\n", texto)
        # O caminho entre os dois espacos: o endereco do Service da pilha e o que o Traefik recebe.
        fixo = re.search(r"clusterIP: (10\.43\.0\.\d+)\n", texto).group(1)
        self.assertIn(f'- addresses: ["{fixo}"]', texto)
        self.assertNotIn("ExternalName", re.sub(r"#.*", "", texto))
        emissor = (INSTALACAO / "manifestos" / "emissor.yaml").read_text(encoding="utf-8")
        self.assertIn("name: kamba-http\n", emissor)
        self.assertIn("ingressClassName: traefik", emissor)
        self.assertRegex(emissor, r"caBundle: .*# so com KAMBA_ACME_CA\n")

    def test_a_passagem_so_apaga_a_rota_antiga_no_fim(self) -> None:
        """KAM-581: o certificado copia-se antes da rota, e a rota antiga so sai com a nova a servir."""
        guiao = (INSTALACAO / "instalar.sh").read_text(encoding="utf-8")
        corpo = guiao[guiao.index("passar_a_entrada() {"):]
        passos = ["kc $verbo -f -", "publicar rota-publica.yaml", " caminho_ate_a_borda\n", "publicar entrada.yaml", " serve_o_novo\n",
                  ' responde_como_antes "$antes"', " sem_os_segredos\n", ": > $LIMPEZA", "rm -f $M/kamba-rota.yaml",
                  '{"spec":{"checksum":""}}', "delete ingress entrada", "rm -f $LIMPEZA"]
        onde = [corpo.index(p) for p in passos]
        self.assertEqual(onde, sorted(onde))
        self.assertNotIn("delete secret", guiao)
        # Fora da passagem, um servidor por passar nao recebe nenhum dos dois manifestos.
        for ficheiro in ("entrada.yaml", "rota-publica.yaml"):
            self.assertRegex(guiao, rf"\[ -e \$M/kamba-rota.yaml \] \|\| publicar {ficheiro}\n")

    def test_a_pagina_dos_gestores_nunca_na_entrada_publica(self) -> None:
        """KAM-653: nem o nome, nem a classe de rotas, nem o processo aparecem no que responde a Internet."""
        publicos = [INSTALACAO / "manifestos" / n for n in ("entrada.yaml", "rota-publica.yaml")]
        publicos += sorted((RAIZ / "infra").rglob("Caddyfile*"))
        self.assertGreaterEqual(len(publicos), 6)
        for ficheiro in publicos:
            self.assertNotRegex(ficheiro.read_text(encoding="utf-8"), r"(?i)\bgestao(-porteiro)?:|traefik-gestao|DOMINIO_DA_GESTAO|3019|3020", str(ficheiro))
        dela = (INSTALACAO / "manifestos" / "entrada-da-gestao.yaml").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"ingressClassName: (\S+)", dela), ["traefik-gestao"])
        self.assertEqual(re.findall(r"--providers\.kubernetesingress\.ingressclass=(\S+)", dela), ["traefik-gestao"])
        self.assertEqual(re.findall(r"--entrypoints\.(\w+)\.address", dela), ["saude", "websecure"])
        # A mesma versao do Traefik nas duas entradas: uma correccao de seguranca numa so deixava a outra para tras.
        imagem = r"image: (docker\.io/rancher/mirrored-library-traefik:\S+)"
        self.assertEqual(re.findall(imagem, dela), re.findall(imagem, publicos[0].read_text(encoding="utf-8")))

    def test_as_imagens_do_cert_manager_por_digest(self) -> None:
        texto = (INSTALACAO / "imagens-do-cert-manager.yaml").read_text(encoding="utf-8")
        imagens = re.findall(r"^  - image: (\S+)$", texto, flags=re.M)
        self.assertEqual(len(imagens), 4)
        versao = next(li for li in (INSTALACAO / "versoes.env").read_text(encoding="utf-8").splitlines()
                      if li.startswith("CERT_MANAGER_VERSAO=")).split("=", 1)[1]
        for imagem in imagens:
            self.assertRegex(imagem, rf"^quay\.io/jetstack/cert-manager-[a-z]+:{re.escape(versao)}@sha256:[0-9a-f]{{64}}$")


class TestOQueOGuiaoEscreve(unittest.TestCase):
    """As funcoes puras do `instalar.sh`, corridas com uma configuracao de ensaio."""

    @classmethod
    def setUpClass(cls) -> None:
        if os.name == "nt":
            raise unittest.SkipTest("o `instalar.sh` corre em Linux")

    def correr(self, funcao: str, **config: str) -> str:
        texto = (INSTALACAO / "instalar.sh").read_text(encoding="utf-8")
        corpo = re.search(rf"^{funcao}\(\) \{{\n.*?^(?:FIM|  fi)\n\}}\n", texto, flags=re.M | re.S).group(0)
        base = {"KAMBA_NO_NOME": "no", "KAMBA_IP_PRIVADO": "IPP", "KAMBA_PRIMEIRO_IP": "IPQ", "KAMBA_IF_PRIVADA": "priv"}
        valores = " ".join(f'[{k}]="{v}"' for k, v in {**base, **config}.items())
        guiao = f'declare -A CFG=({valores}); c() {{ printf %s "${{CFG[$1]:-}}"; }}\n'
        guiao += f'JUNCAO_DO_NO=/j; PORTA_DA_GESTAO=8443; PAPEL={config.get("KAMBA_PAPEL", "primeiro")}\n{corpo}\n{funcao}\n'
        return subprocess.run(["bash", "-euc", guiao], check=True, capture_output=True, text=True).stdout

    def test_as_regras_de_entrada(self) -> None:
        linhas = [li.strip() for li in self.correr(
            "regras", KAMBA_IFS_PUBLICAS="pub0 pub1", KAMBA_PORTAS_PUBLICAS="1111 2222").splitlines()]
        self.assertEqual(linhas, [
            "table inet kamba_k3s",
            "delete table inet kamba_k3s",
            "table inet kamba_k3s {",
            "chain entrada_publica {",
            "type filter hook prerouting priority -150; policy accept;",
            'iifname != { "pub0", "pub1" } accept',
            "ct state established,related accept",
            "ip protocol icmp accept",
            "meta l4proto ipv6-icmp accept",
            "udp sport 67 udp dport 68 accept",
            "ip6 saddr fe80::/10 udp sport 547 udp dport 546 accept",
            "tcp dport { 1111, 2222 } accept",
            "counter drop",
            "}",
            "}",
        ])
        self.assertNotIn("tcp dport", self.correr("regras", KAMBA_IFS_PUBLICAS="pub0", KAMBA_PORTAS_PUBLICAS=""))

    def test_as_regras_com_a_rede_das_pessoas(self) -> None:
        """KAM-653: a porta UDP dela abre-se; a da pagina passa so para levar logo a recusa, no servidor e num Pod."""
        publica = {"KAMBA_IFS_PUBLICAS": "pub0", "KAMBA_PORTAS_PUBLICAS": "80 443", "KAMBA_PORTA_DAS_PESSOAS": "51830"}
        so_a_rede = self.correr("regras", **publica)
        self.assertIn("    tcp dport { 80, 443 } accept\n    udp dport 51830 accept\n    counter drop\n  }\n}\n", so_a_rede)
        self.assertNotIn("8443", so_a_rede)
        com_a_pagina = self.correr("regras", **publica, KAMBA_DOMINIO_DA_GESTAO="g.exemplo.test")
        self.assertIn("    udp dport 51830 accept\n    tcp dport 8443 accept\n    counter drop\n", com_a_pagina)
        for cadeia, regra in (("input", "tcp dport 8443"), ("forward", "meta l4proto tcp ct direction original ct original proto-dst 8443")):
            self.assertRegex(com_a_pagina, rf'hook {cadeia} priority -10; policy accept;\n    iifname {{ "pub0" }} {regra} reject with tcp reset\n')

    def test_a_configuracao_do_k3s(self) -> None:
        comum = [
            "node-name: no", "node-ip: IPP", "advertise-address: IPP", "bind-address: IPP", "tls-san:", "  - IPP",
            "  - IPQ", "flannel-iface: priv", "flannel-backend: wireguard-native", "token-file: /j/token",
            'write-kubeconfig-mode: "0600"', "secrets-encryption: true", "disable:", "  - traefik", "  - servicelb",
            "  - metrics-server", "  - local-storage", "  - gateway-api-crd", "  - runtimes",
        ]
        self.assertEqual(self.correr("config_k3s").splitlines(), [*comum, "cluster-init: true"])
        self.assertEqual(
            self.correr("config_k3s", KAMBA_PAPEL="junta").splitlines(), [*comum, "server: https://IPQ:6443"])

    def test_os_registos(self) -> None:
        texto = self.correr("config_registos")
        self.assertIn('"registo.kamba.internal:5000":\n    endpoint:\n      - "https://IPQ:5000"', texto)
        self.assertIn("cert_file: /j/cliente.crt", texto)
        self.assertNotIn("insecure", texto)


class TestAOrdemDoGuiao(unittest.TestCase):
    """O que se garante por ordem, e que so os tres nos exercitam por inteiro."""

    def setUp(self) -> None:
        self.texto = (INSTALACAO / "instalar.sh").read_text(encoding="utf-8")

    def test_as_somas_conferem_se_antes_de_escrever(self) -> None:
        conferir = re.search(r"^conferir\(\) \{.*?^\}", self.texto, flags=re.M | re.S).group(0)
        self.assertIn('[ "$(sha256sum "$1" | cut -d\' \' -f1)" = "$2" ] || falhar', conferir)
        for artefacto, soma in (("k3s", "K3S_SHA256"), ("k3s-airgap-images-amd64.tar.zst", "K3S_IMAGENS_SHA256")):
            chamada = f'conferir "$ARTEFACTOS/{artefacto}" "$(v {soma})"'
            self.assertIn(chamada, self.texto)
            self.assertLess(self.texto.index(chamada), self.texto.index(f'copiar "$ARTEFACTOS/{artefacto}"'))

    def test_o_nft_confere_antes_de_trocar(self) -> None:
        self.assertLess(
            self.texto.index("nft -c -f <(regras)"), self.texto.index("escrever /etc/kamba/k3s-firewall.nft"))

    def test_o_k3s_nao_arranca_sem_as_regras(self) -> None:
        unidade = (INSTALACAO / "k3s.service").read_text(encoding="utf-8")
        self.assertIn("Requires=kamba-k3s-firewall.service", unidade)
        self.assertRegex(unidade, r"After=.*kamba-k3s-firewall\.service")
        self.assertIn("ligar kamba-k3s-firewall.service", self.texto)
        self.assertLess(self.texto.index("regras de entrada em vigor"), self.texto.index("systemctl restart k3s.service"))

    def test_os_certificados_levam_o_identificador_de_quem_assina(self) -> None:
        """O Python 3.13 recusa-os sem ele; e o que nao o tenha reemite-se."""
        assinar = re.search(r"^  assinar\(\) \{.*?^  \}", self.texto, flags=re.M | re.S).group(0)
        self.assertIn("authorityKeyIdentifier = keyid,issuer", assinar)
        presta = re.search(r"^  presta\(\) \{.*?^  \}", self.texto, flags=re.M | re.S).group(0)
        self.assertIn("Authority Key Identifier", presta)

    def test_so_as_sessoes_que_entram_no_sshd_contam(self) -> None:
        """Um tunel aberto pelo `sshd` nao e uma sessao de administracao."""
        self.assertIn("ss -Htlnp | awk '/sshd/", self.texto)
        self.assertIn('[[ $ESCUTA_DO_SSHD == *" $porta "* ]] || continue', self.texto)

    def test_recusa_outro_kubernetes(self) -> None:
        self.assertIn("[ -e /etc/kubernetes ] || systemctl cat kubelet.service", self.texto)
        self.assertLess(self.texto.index("/etc/kubernetes"), self.texto.index("# --- Escrever so o que muda"))

    def test_o_guiao_e_executavel(self) -> None:
        modo = subprocess.run(
            ["git", "-C", str(RAIZ), "ls-files", "-s", "infra/k3s/instalacao/instalar.sh"],
            check=True, capture_output=True, text=True,
        ).stdout
        self.assertTrue(modo.startswith("100755"), modo)


class TestProdNaoUsaOK3s(unittest.TestCase):
    """O compose de `prod`, e o que ele monta, nao nomeia nada de `infra/k3s`."""

    COMPOSE = RAIZ / "infra" / "compose" / "docker-compose.prod.yml"

    @staticmethod
    def refere(texto: str) -> bool:
        return re.search(r"(?<![\w-])k3s(?![\w-])", texto) is not None

    def test_o_compose_e_os_ficheiros_dele(self) -> None:
        texto = self.COMPOSE.read_text(encoding="utf-8")
        self.assertFalse(self.refere(texto))
        montados = re.findall(r"^\s+- (\.{1,2}/[^:]+):", texto, flags=re.M)
        self.assertGreater(len(montados), 3)
        for montado in montados:
            caminho = (self.COMPOSE.parent / montado).resolve()
            self.assertNotIn("k3s", caminho.parts)
            if caminho.is_file():
                self.assertFalse(self.refere(caminho.read_text(encoding="utf-8", errors="replace")), montado)

    def test_canario(self) -> None:
        texto = self.COMPOSE.read_text(encoding="utf-8")
        for linha in ("      - ../k3s/instalacao/manifestos/entrada.yaml:/x:ro", "  # ver infra/k3s/staging"):
            self.assertTrue(self.refere(texto + "\n" + linha + "\n"), linha)


if __name__ == "__main__":
    unittest.main()
