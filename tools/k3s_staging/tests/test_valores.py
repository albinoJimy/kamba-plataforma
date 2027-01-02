"""Os moldes e o guiao que gera os segredos no no (KAM-294)."""

from __future__ import annotations

import argparse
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

from k3s_staging import aplicar, fonte, valores

RAIZ = Path(__file__).resolve().parents[3]
SERVICOS = fonte.ler(RAIZ)
CLASSIFICACAO = valores.Classificacao(RAIZ, SERVICOS, valores.Configuracao(RAIZ))
#: O que o guiao poe no Secret: o que os moldes exigem, e o que se usa se la estiver (KAM-653).
NO_SECRET = set(CLASSIFICACAO.base) | valores.OPCIONAIS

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
        # O `atendimento` sobe a versao por `kubectl patch` e fica dono dela: sem forcar, conflito.
        if (os.environ.get("KAMBA_VERSAO_DE_OUTRO") and objecto["kind"] == "ConfigMap"
                and "--force-conflicts" not in args):
            sys.exit(1)
        if objecto["kind"] != "Namespace":
            feitas = dados["n"] = dados.get("n", 0) + 1 if os.environ.get("KAMBA_FALHA_NA_ESCRITA") else 0
            if str(feitas) == os.environ.get("KAMBA_FALHA_NA_ESCRITA"):
                dados["n"] = feitas - 1 if objecto["kind"] == "ConfigMap" else 0  # o guiao insiste nos nomes: a falha dura
                guardar()
                sys.exit(1)
        dados["objectos"][objecto["kind"] + "/" + objecto["metadata"]["name"]] = objecto
        dados.setdefault("escritas", []).append(objecto["kind"])
        guardar()
    elif "kamba-staging-valores-nomes" in args:
        objecto = dados["objectos"].get("ConfigMap/kamba-staging-valores-nomes")
        print(json.dumps(objecto) if objecto else "", end="")
    elif "kamba-ambiente" in args:
        print(dados["ambiente"], end="")
    elif "secret" in args:
        objecto = dados["objectos"].get("Secret/kamba-staging-valores")
        print(json.dumps(objecto) if objecto else "", end="")
    elif "service" in args:
        print(dados.get("entrada_nova", ""), end="")
    elif "ingress" in args:
        print(dados.get("entrada", "exemplo.invalid"), end="")
    elif "exec" in args:
        # O consumidor falso (KAM-296): o criptograma leva o resumo do valor, e abre se o resumo bater.
        import base64, hashlib
        pedido = json.loads(sys.stdin.read())
        dados.setdefault("execs", []).append(args)
        guardar()
        modo = os.environ.get("KAMBA_CIFRA", "")
        if modo == "erro":
            print(json.dumps({"erro": "TokenCifradoInvalidoError"}))
            sys.exit(1)
        if modo == "lixo":
            print("Error from server: " + pedido["token"])
            sys.exit(1)
        if modo == "claro":
            # Um CIFRAR com defeito que devolve o valor dado como se fosse o criptograma.
            print(json.dumps({"criptograma": pedido["token"], "origem": "cifrado"}))
            sys.exit(0)
        # A forma do `cifra.ts`: versao 1, o kid, IV e etiqueta, e o corpo (aqui, o resumo do valor).
        resumo = hashlib.sha256(pedido["token"].encode()).digest()[:16]
        actual = pedido["actual"]
        if actual and base64.b64decode(actual).endswith(resumo):
            print(json.dumps({"criptograma": actual, "origem": "mantido"}))
        else:
            feito = base64.b64encode(bytes([1, 4]) + b"stg1" + os.urandom(28) + resumo).decode()
            print(json.dumps({"criptograma": feito, "origem": "cifrado"}))
        if modo == "codigo":
            sys.exit(1)
''')

#: O cifrado da configuracao (KAM-296) e o valor em claro de ensaio, que nunca pode aparecer.
CANAL = "KAMBA_SECRET_" + "META_CLIENT_TOKEN__STAGING"
COMO = valores.Configuracao(RAIZ).cifrados[CANAL]
EM_CLARO = "ensaio-dado-do-fundador-296"
#: Com a forma de um token da Meta: so letras e algarismos, que passam numa expressao de base64.
EM_CLARO_DA_META = "EAAB" + "Zq7" * 20


class Guiao(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        (self.pasta / "kubectl.py").write_text(KUBECTL_FALSO, encoding="utf-8")
        self.estado = self.pasta / "estado.json"

    def correr(self, ambiente: str = "staging", so: tuple[str, ...] = (), **ambiente_do_no: str) -> subprocess.CompletedProcess[str]:
        texto = valores.guiao(
            CLASSIFICACAO, ambiente, {"pais": "XX"}, [sys.executable, str(self.pasta / "kubectl.py")], so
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
        self.assertEqual(set(segredo), NO_SECRET)
        for nome, valor in segredo.items():
            if len(valor) >= 8:
                self.assertNotIn(valor, r.stdout + r.stderr, nome)
        self.assertIn("por preencher: ", r.stdout)
        self.assertEqual(segredo["CHATWOOT_FRONTEND_URL"], "https://exemplo.invalid")
        # KAM-255: o AGR assina os URLs do STO com a origem da entrada, e sempre em `https`.
        self.assertEqual(segredo["KAMBA_STORAGE_ENDPOINT_PUBLICO"], "https://exemplo.invalid")
        self.assertEqual(segredo["KAMBA_STORAGE_DESTINO_COUNTRY"], "XX")

    def test_a_segunda_corrida_guarda_o_que_la_esta(self):
        self.correr()
        antes = self.segredo()
        r = self.correr()
        self.assertEqual(self.segredo(), antes)
        geradas = sum(1 for t, _ in CLASSIFICACAO.base.values() if t == "gerado") + len(valores.OPCIONAIS)
        self.assertIn(f"0 geradas e {geradas} mantidas", r.stdout)

    def test_as_de_terceiros_ficam_vazias_ou_vem_do_ambiente_do_no(self):
        terceiros = sorted(n for n, (t, _) in CLASSIFICACAO.base.items() if t == "terceiro")
        self.assertIn("KAMBA_SECRET_META_APP_SECRET", terceiros)
        r = self.correr()
        (linha,) = [x for x in r.stdout.splitlines() if "por preencher: " in x]
        self.assertLessEqual(set(terceiros), set(linha.split(": ", 2)[2].split(", ")))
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

    def test_as_opcionais_sao_as_do_passo_da_base(self):
        """KAM-653: uma a mais de um lado so, e a senha nascia sem o papel, ou o papel sem ela."""
        self.assertEqual(valores.OPCIONAIS, set(aplicar.preparar_staging(RAIZ).DO_BOOTSTRAP_SE_HOUVER))
        self.assertEqual(valores.OPCIONAIS & set(CLASSIFICACAO.base), set())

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
        self.assertEqual((set(nomes["nomes"].split()), nomes["versao"]), (NO_SECRET, "1"))
        self.correr()
        nomes = json.loads(self.estado.read_text())["objectos"]["ConfigMap/kamba-staging-valores-nomes"]["data"]
        self.assertEqual(nomes["versao"], "1", "sem mudanca, a versao fica")
        self.correr(**{"KAMBA_SECRET_META_APP_SECRET": "dada-pelo-cofre"})
        nomes = json.loads(self.estado.read_text())["objectos"]["ConfigMap/kamba-staging-valores-nomes"]["data"]
        self.assertEqual(nomes["versao"], "2", "um valor que muda sobe a versao")

    def test_uma_corrida_que_cai_a_meio_nunca_esconde_que_o_valor_mudou(self):
        """KAM-610: com o valor escrito e o numero por subir, a repeticao nao via mudanca, e ninguem se reiniciava."""
        self.correr()
        chave = "KAMBA_SECRET_META_APP_SECRET"
        antes = self.versoes()
        self.assertEqual(set(antes), NO_SECRET)
        for falha in ("1", "2", "3"):
            with self.subTest(falha=falha):
                novo = "dado-pelo-cofre-" + falha
                antes = self.versoes()
                self.assertNotEqual(self.correr(**{chave: novo, "KAMBA_FALHA_NA_ESCRITA": falha}).returncode, 0)
                guardado = json.loads(self.estado.read_text())["objectos"]["Secret/kamba-staging-valores"]["data"][chave]
                if base64.b64decode(guardado).decode() == novo:
                    self.assertGreater(self.versoes()[chave], antes[chave])
                self.assertEqual(self.correr(**{chave: novo}).returncode, 0)
                depois = self.versoes()
                self.assertEqual({n for n in depois if depois[n] != antes[n]}, {chave})

    def versoes(self) -> dict[str, int]:
        dados = json.loads(self.estado.read_text())["objectos"]["ConfigMap/kamba-staging-valores-nomes"]["data"]
        return json.loads(dados["versoes"])["chaves"]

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
        for falha in ("get secret", "get service entrada", "get ingress", "get configmap kamba-staging-valores-nomes"):
            with self.subTest(falha):
                r = self.correr(KAMBA_FALHA=falha)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertEqual(self.segredo(), antes)
        for falha in ("apply",):
            with self.subTest(falha):
                self.assertEqual(self.correr(KAMBA_FALHA=falha).returncode, 1)
        self.marcar("staging")
        self.assertEqual(self.correr(KAMBA_FALHA="kamba-ambiente").returncode, 2)

    def test_a_versao_que_o_atendimento_subiu_nao_trava_os_nomes(self):
        """KAM-333: o `atendimento` faz `patch` a versao; o `segredos` forca a escrita dos nomes."""
        self.correr()
        r = self.correr(KAMBA_VERSAO_DE_OUTRO="1")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_o_nome_publico_vem_primeiro_do_service_da_instalacao(self):
        """KAM-581: a rota saiu do espaco da pilha; o Ingress so conta num servidor por passar."""
        self.correr()
        dados = json.loads(self.estado.read_text()) | {"entrada": "", "entrada_nova": "novo.exemplo.invalid"}
        self.estado.write_text(json.dumps(dados))
        self.correr()
        self.assertEqual(self.segredo()["CHATWOOT_FRONTEND_URL"], "https://novo.exemplo.invalid")
        self.estado.write_text(json.dumps(json.loads(self.estado.read_text()) | {"entrada_nova": "mau.exemplo/x?y"}))
        self.assertEqual(self.correr().returncode, 1)
        self.assertEqual(self.segredo()["CHATWOOT_FRONTEND_URL"], "https://novo.exemplo.invalid")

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


class TestCifrado(Guiao):
    """KAM-296: o token do canal, dado em claro ao ambiente do no, so entra no Secret cifrado."""

    def correr_com(self, valor: str | None = EM_CLARO, **mais: str) -> subprocess.CompletedProcess[str]:
        return self.correr(**({COMO["de"]: valor} if valor is not None else {}), **mais)

    def execs(self) -> list[list[str]]:
        return json.loads(self.estado.read_text()).get("execs", [])

    def versao(self) -> str:
        return json.loads(self.estado.read_text())["objectos"]["ConfigMap/kamba-staging-valores-nomes"]["data"]["versao"]

    def test_e_um_cifrado_e_o_consumidor_o_le_do_secret(self):
        self.assertEqual(CLASSIFICACAO.base[CANAL], ("cifrado", "worker-canal-consumidor"))
        _, chaves = valores.molde(SERVICOS["worker-canal-consumidor"], CLASSIFICACAO)
        self.assertIn(CANAL, chaves)
        # Nem o nome do valor em claro vai ao Secret, nem o cifrado e um terceiro (que entrava em claro).
        self.assertNotIn(COMO["de"], CLASSIFICACAO.base)
        self.assertNotIn(CANAL, valores.Configuracao(RAIZ).terceiros)

    def test_a_entrada_tambem_le_o_token_do_canal(self):
        # KAM-337: o aviso do ConsentGate sai da entrada pelo Saida, com a credencial do canal. Sem o
        # token no molde dela, o envio sai sem credencial e a loja fica muda (medido em staging).
        _, chaves = valores.molde(SERVICOS["worker-canal-entrada"], CLASSIFICACAO)
        self.assertIn(CANAL, chaves)
        self.assertIn("KAMBA_SECRET_KEK_TOKEN_CLIENTE", chaves)

    def test_sem_o_valor_dado_fica_vazio_e_por_preencher(self):
        r = self.correr_com(None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.segredo()[CANAL], "")
        self.assertIn(CANAL, r.stdout.split("por preencher: ", 1)[1].splitlines()[0])
        self.assertEqual(self.execs(), [], "sem valor, nada se pede ao consumidor")

    def test_o_valor_dado_entra_so_cifrado_e_nao_se_imprime(self):
        r = self.correr_com()
        self.assertEqual(r.returncode, 0, r.stderr)
        segredo = self.segredo()
        self.assertTrue(segredo[CANAL])
        self.assertNotIn(EM_CLARO, json.dumps(segredo))
        self.assertNotIn(COMO["de"], segredo)
        self.assertNotIn(EM_CLARO, r.stdout + r.stderr)
        self.assertNotIn(segredo[CANAL], r.stdout + r.stderr)
        self.assertIn(f"cifrados: {CANAL} cifrado", r.stdout)
        self.assertNotIn(CANAL, r.stdout.split("por preencher: ", 1)[1].splitlines()[0])
        # Cifra-se no consumidor, pelo lancador (que lhe da a KEK), para o tenant da loja; o valor
        # em claro vai pela entrada do `exec`, nunca num argumento.
        (pedido,) = self.execs()
        self.assertEqual(pedido[pedido.index("exec"):pedido.index("exec") + 6],
                         ["exec", "-i", "deployment/worker-canal-consumidor", "-c", "worker-canal-consumidor", "--"])
        self.assertEqual(pedido[pedido.index("--") + 1:pedido.index("--") + 3], list(fonte.LANCADOR))
        self.assertEqual(pedido[-3:], [valores.CIFRAR, COMO["pasta"], COMO["tenant"]])
        self.assertNotIn(EM_CLARO, " ".join(pedido))

    def test_a_segunda_corrida_nao_o_apaga_nem_o_regenera(self):
        self.correr_com()
        antes, versao = self.segredo(), self.versao()
        for valor in (EM_CLARO, None):
            with self.subTest(dado=valor is not None):
                r = self.correr_com(valor)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.segredo(), antes)
                self.assertEqual(self.versao(), versao, "sem mudanca, os Pods nao reiniciam")
        self.assertIn(f"cifrados: {CANAL} mantido", self.correr_com().stdout)
        # O controlo: um valor novo cifra-se outra vez e sobe a versao.
        self.correr_com(EM_CLARO + "-novo")
        self.assertNotEqual(self.segredo()[CANAL], antes[CANAL])
        self.assertEqual(self.versao(), str(int(versao) + 1))

    def test_o_que_nao_se_cifra_nao_fica_nem_em_claro_e_sai_com_1(self):
        self.correr_com()
        antes = self.segredo()
        for modo, motivo, valor in (
            ("erro", "TokenCifradoInvalidoError", EM_CLARO + "-outro"), ("lixo", "codigo 1", EM_CLARO + "-outro"),
            # Achados da revisao adversarial: um valor em claro devolvido como criptograma, e um codigo que nao
            # e 0 com uma saida que parece boa.
            ("claro", "codigo 0", EM_CLARO_DA_META), ("codigo", "codigo 1", EM_CLARO + "-outro"),
        ):
            with self.subTest(modo):
                r = self.correr_com(valor, KAMBA_CIFRA=modo)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f"por cifrar: {CANAL}", r.stderr)
                self.assertIn(motivo, r.stderr)
                self.assertNotIn(valor, r.stdout + r.stderr)
                self.assertNotIn(valor, json.dumps(self.segredo()))
                self.assertEqual(self.segredo(), antes, "fica o criptograma de antes")
        # Sem um anterior, fica vazio; o resto do Secret escreve-se na mesma.
        self.estado.unlink()
        r = self.correr_com(KAMBA_CIFRA="erro")
        self.assertEqual(r.returncode, 1)
        segredo = self.segredo()
        self.assertEqual(segredo[CANAL], "")
        self.assertTrue(segredo["KAMBA_SECRET_KEK_TOKEN_CLIENTE"])

    def test_o_codigo_da_cifra_so_devolve_o_criptograma_ou_o_nome_do_erro(self):
        self.assertEqual(valores.CIFRAR.count("process.stdout.write"), 1)
        self.assertIn("process.stdout.write(JSON.stringify(r))", valores.CIFRAR)
        self.assertIn("r = { erro: (e && e.name) || 'Error' }", valores.CIFRAR)
        for funcao in ("kekParaCifrar", "cifrarToken", "decifrarToken", "anelDaKek"):
            self.assertIn(f"o.{funcao}(", valores.CIFRAR)
        # So fica um criptograma da versao actual da KEK (achado da revisao adversarial).
        self.assertIn("o.kidDoCriptograma(actual) === kids[0]", valores.CIFRAR)


class TestSo(Guiao):
    """KAM-483: `--so` leva do cofre duas chaves, e as outras ficam como estao mesmo que o cofre as tenha."""

    DUAS = ("KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL", "KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS")
    DO_COFRE = {DUAS[0]: "chave-do-ensaio-0", DUAS[1]: "900000001"}
    OUTRA = "KAMBA_SECRET_META_APP_SECRET"

    def test_mudam_so_as_nomeadas_e_nada_se_cifra(self):
        self.correr(**{self.OUTRA: "a-que-la-esta", COMO["de"]: EM_CLARO})
        antes, execs = self.segredo(), len(json.loads(self.estado.read_text())["execs"])
        r = self.correr(so=self.DUAS, **self.DO_COFRE, **{self.OUTRA: "outra-do-cofre", COMO["de"]: EM_CLARO + "-novo"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.segredo(), {**antes, **self.DO_COFRE})
        self.assertEqual(len(json.loads(self.estado.read_text())["execs"]), execs)
        self.assertIn("mudam: " + ", ".join(self.DUAS) + "\n", r.stdout)
        for valor in (*self.DO_COFRE.values(), "outra-do-cofre", EM_CLARO):
            self.assertNotIn(valor, r.stdout + r.stderr)
        self.assertIn("mudam: nenhuma", self.correr(so=self.DUAS, **self.DO_COFRE).stdout)

    def test_o_token_da_loja_vai_cifrado_e_o_que_nao_se_cifra_fica_como_estava(self):
        """KAM-577: e assim que ele passa para a chave nova depois de um `promover`."""
        self.correr(**{COMO["de"]: EM_CLARO})
        antes = self.segredo()
        r = self.correr(so=(CANAL,), **{COMO["de"]: EM_CLARO + "-novo"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual({n for n, v in self.segredo().items() if v != antes[n]}, {CANAL})
        self.assertNotIn(EM_CLARO, json.dumps(self.segredo()) + r.stdout + r.stderr)
        antes = self.segredo()
        r = self.correr(so=(CANAL,), KAMBA_CIFRA="erro", **{COMO["de"]: EM_CLARO + "-outro"})
        self.assertEqual((r.returncode, self.segredo()), (1, antes))
        self.assertIn(f"por cifrar: {CANAL}", r.stderr)
        r = self.correr(so=(CANAL,))
        self.assertEqual(r.returncode, 2)
        self.assertIn(COMO["de"], r.stderr)

    def test_uma_que_nao_vem_ou_um_secret_por_criar_param_sem_escrever(self):
        r = self.correr(so=self.DUAS, **self.DO_COFRE)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Secret/kamba-staging-valores", json.loads(self.estado.read_text())["objectos"])
        self.correr()
        antes = self.segredo()
        r = self.correr(so=self.DUAS, **{self.DUAS[0]: "chave-do-ensaio-0", self.DUAS[1]: " "})
        self.assertEqual(r.returncode, 2)
        self.assertIn(self.DUAS[1], r.stderr)
        self.assertEqual(self.segredo(), antes)

    def test_recusa_o_que_nao_e_de_terceiros_e_uma_lista_vazia(self):
        for nome in ("KAMBA_SECRET_KEK_CONTACTO_DONO", "NAO_EXISTE"):
            with self.subTest(nome=nome), self.assertRaises(aplicar.Recusado):
                self.correr(so=(nome,))
        opcoes = argparse.Namespace(ambiente="staging", pais="XX", so=" ,")
        with self.assertRaises(aplicar.Recusado):
            valores.comando(RAIZ, opcoes, SERVICOS, transporte=["false"])


class TestConfiguracaoDoCifrado(unittest.TestCase):
    def configuracao(self, mudar) -> Path:
        texto = (RAIZ / valores.CONFIGURACAO).read_text(encoding="utf-8")
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        caminho = Path(pasta.name) / "configuracao.yaml"
        caminho.write_text(mudar(texto), encoding="utf-8")
        return caminho

    def test_recusa_um_cifrado_sem_forma_ou_que_e_tambem_terceiro(self):
        for nome, mudar in (
            ("terceiro", lambda t: t.replace("  - KAMBA_SECRET_PROXYPAY_API_KEY\n",
                                             f"  - KAMBA_SECRET_PROXYPAY_API_KEY\n  - {CANAL}\n")),
            ("tenant", lambda t: t.replace(COMO["tenant"], "outro")),
            ("pasta", lambda t: t.replace(COMO["pasta"], "/app; rm -rf /")),
            ("de", lambda t: t.replace(f"de: {COMO['de']}", "de: KAMBA_SECRET_META_APP_SECRET")),
            ("campo", lambda t: t.replace(f"    pasta: {COMO['pasta']}\n", "")),
            ("mapa", lambda t: t.replace(f"  {CANAL}:\n", f"  {CANAL}: texto\n  OUTRO:\n")),
        ):
            with self.subTest(nome), self.assertRaises(fonte.FormaDesconhecida):
                valores.Configuracao(RAIZ, self.configuracao(mudar))

    def test_recusa_um_cifrado_que_o_servico_dele_nao_le(self):
        # A entrada le-o desde o KAM-337: o publicador e um servico que nao o le.
        caminho = self.configuracao(lambda t: t.replace("no: worker-canal-consumidor", "no: worker-canal-publicador"))
        with self.assertRaises(fonte.FormaDesconhecida):
            valores.Classificacao(RAIZ, SERVICOS, valores.Configuracao(RAIZ, caminho))


@unittest.skipIf(shutil.which("sh") is None, "sem `sh` nesta maquina")
class TestMoldes(unittest.TestCase):
    """O molde carregado por um `sh` verdadeiro, como o lancador de `prod` o carrega."""

    def carregar(self, servico: str, sem: str = "", trocas: bool = False, **da_imagem: str) -> subprocess.CompletedProcess[str]:
        texto, chaves = valores.molde(SERVICOS[servico], CLASSIFICACAO)
        pasta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, pasta)
        dentro = pasta / "valores"
        dentro.mkdir()
        # Os da imagem ficam tambem num Secret antigo, com outro valor: nunca ganham.
        for nome in (*chaves, *da_imagem):
            if nome.endswith("_ANTERIOR") and not trocas:
                continue  # Fora de uma troca, o Secret das chaves anteriores nao existe (KAM-577).
            (dentro / nome).write_text("" if nome == sem else f"v-{nome}", encoding="utf-8")
        molde = pasta / "segredos.env"
        molde.write_text(texto.replace(valores.PASTA, dentro.as_posix()), encoding="utf-8", newline="\n")
        return subprocess.run(
            ["sh", "-c", f'set -eu; set -a; . "{molde.as_posix()}"; set +a; env'],
            capture_output=True, text=True, env={"PATH": os.environ.get("PATH", ""), **da_imagem},
        )

    def test_o_gwy_recebe_o_que_o_compose_lhe_da(self):
        r = self.carregar("gwy")
        self.assertEqual(r.returncode, 0, r.stderr)
        ambiente = dict(x.split("=", 1) for x in r.stdout.splitlines() if "=" in x)
        self.assertEqual(ambiente["KAMBA_QUEUE_URL"], "redis://:v-KAMBA_SECRET_QUEUE_PASSWORD@queue:6379")
        self.assertEqual(ambiente["KAMBA_DATA_CLASS"], "synthetic")
        self.assertEqual(ambiente["KAMBA_SECRET_META_APP_SECRET_ANTERIOR"], "")
        a_meio = self.carregar("gwy", trocas=True)
        anterior = "KAMBA_SECRET_META_APP_SECRET_ANTERIOR"
        self.assertIn(f"{anterior}=v-{anterior}", a_meio.stdout.splitlines())
        # A senha da fila so entra no URL: nao fica no ambiente do processo.
        self.assertNotIn("KAMBA_SECRET_QUEUE_PASSWORD", ambiente)

    def test_o_commit_que_o_processo_declara_e_o_da_imagem(self):
        """KAM-446: nem uma chave antiga no Secret, nem o compose, se sobrepoem ao que a imagem traz."""
        for nome, servico in SERVICOS.items():
            if servico.com_lancador:
                for commit in ("commit-da-imagem", "unknown"):
                    with self.subTest(nome, commit=commit):
                        r = self.carregar(nome, KAMBA_COMMIT_SHA=commit)
                        self.assertEqual(r.returncode, 0, r.stderr)
                        self.assertIn(f"KAMBA_COMMIT_SHA={commit}", r.stdout.splitlines())

    def test_a_imagem_traz_o_commit_e_nenhum_manifesto_o_da(self):
        for nome, servico in SERVICOS.items():
            # Os de terceiros nao o recebem do compose.
            if "KAMBA_COMMIT_SHA" in servico.do_deploy:
                with self.subTest(nome):
                    imagem = (RAIZ / str(servico.dockerfile)).read_text(encoding="utf-8")
                    self.assertRegex(imagem, r"(?m)^(?:ENV)?\s+KAMBA_COMMIT_SHA=\$\{KAMBA_COMMIT_SHA\}")
        for ficheiro in sorted((RAIZ / "infra" / "k3s").rglob("*.yaml")):
            with self.subTest(str(ficheiro)):
                self.assertNotIn("KAMBA_COMMIT_SHA", ficheiro.read_text(encoding="utf-8"))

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

    def test_o_consumidor_de_reembolsos_liga_se_com_o_papel_que_abre_e_fecha_os_casos(self):
        """KAM-404: le a mesma variavel do `pay`, e nao pode receber o papel dele."""
        r = self.carregar("com-reembolsos")
        self.assertEqual(r.returncode, 0, r.stderr)
        ambiente = dict(x.split("=", 1) for x in r.stdout.splitlines() if "=" in x)
        self.assertEqual(
            ambiente["KAMBA_PAY_DB_URL"],
            "postgresql://kamba_pay:v-KAMBA_SECRET_" + "DB_PAY_PASSWORD@postgres:5432/kamba_platform",
        )
        self.assertNotIn("KAMBA_COM_DB_URL", ambiente)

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
        self.assertEqual(
            tipos["do_no"],
            {"CHATWOOT_FRONTEND_URL", "KAMBA_STORAGE_ENDPOINT_PUBLICO", "KAMBA_STORAGE_DESTINO_COUNTRY", "ONBOARDING_ORIGEM"},
        )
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
