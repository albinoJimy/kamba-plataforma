"""O guiao que troca um segredo no no (KAM-577), contra um cluster falso que guarda o que cada servico leu ao arrancar."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from k3s_staging import aplicar, fonte, gerar, lint, trocar, valores, versoes
from k3s_staging.ambiente import STAGING

RAIZ = Path(__file__).resolve().parents[3]
SERVICOS = fonte.ler(RAIZ)
CLASSIFICACAO = valores.Classificacao(RAIZ, SERVICOS, valores.Configuracao(RAIZ))
IMPLANTACOES = {n: [o for o in lint.ler(RAIZ, STAGING)[f"{n}.yaml"] if o["kind"] == "Deployment"] for n in SERVICOS}

KEK = "KAMBA_SECRET_KEK_CONTACT_DEK"
KEK_DO_REGISTO = "KAMBA_SECRET_KEK_TELEFONE_DO_CASO"
PEPPER_DO_REGISTO = "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT"
DO_WABA = "KAMBA_SECRET_KEK_TOKEN_CLIENTE"
DO_WABA_NO_SERVIDOR = "KAMBA_SECRET_" + "META_CLIENT_TOKEN__STAGING"
DA_LIGACAO = "KAMBA_SECRET_CHAVE_DA_LIGACAO_DE_DESCARGA"
FILA = "KAMBA_SECRET_QUEUE_PASSWORD"
DO_APP = "KAMBA_SECRET_DB_APP_PASSWORD"
INTERNO = "KAMBA_SECRET_HND_INTERNAL_TOKEN"
DA_META = "KAMBA_SECRET_META_APP_SECRET"

#: Cada pedido que muda alguma coisa conta: `KAMBA_FALHA=7` faz falhar o setimo, sem o fazer.
KUBECTL_FALSO = textwrap.dedent('''
    import base64, hashlib, hmac, json, os, re, sys
    onde = os.environ["KAMBA_ESTADO"]
    e = json.load(open(onde))
    args = sys.argv[1:]
    TROCAS, NOME = "kamba-staging-valores-trocas", os.environ["KAMBA_NOME"]
    def valor(segredo, chave):
        cru = e["objectos"].get("Secret/" + segredo, {}).get("data", {}).get(chave)
        return base64.b64decode(cru).decode() if cru is not None else None
    def mudar(fazer):
        e["n"] = e.get("n", 0) + 1
        falha = os.environ.get("KAMBA_FALHA", "")
        if falha == str(e["n"]):
            if args[0] == "apply" and chave.startswith("ConfigMap"):
                e["n"] -= 1  # O guiao insiste nesta escrita: a falha dura, senao nao se via.
            json.dump(e, open(onde, "w"))
            sys.exit(1)
        r = fazer()
        json.dump(e, open(onde, "w"))
        return r
    def scram(verificador, senha):
        _, meio, chaves = verificador.split("$")
        voltas, sal = meio.split(":")
        s = hashlib.pbkdf2_hmac("sha256", senha.encode(), base64.b64decode(sal), int(voltas))
        c = hashlib.sha256(hmac.new(s, b"Client Key", hashlib.sha256).digest()).digest()
        return base64.b64encode(c).decode() == chaves.split(":")[0]
    if args[0] == "apply":
        o = json.loads(sys.stdin.read())
        chave = o["kind"] + "/" + o["metadata"]["name"]
        ha = e["objectos"].get(chave, {}).get("metadata", {}).get("resourceVersion")
        pedida = o["metadata"].pop("resourceVersion", None)
        if pedida is not None and pedida != ha:
            print("Conflict", file=sys.stderr)
            sys.exit(1)
        e["versao"] = e.get("versao", 100) + 1
        o["metadata"]["resourceVersion"] = str(e["versao"])
        mudar(lambda: e["objectos"].__setitem__(chave, o))
        print(o["metadata"]["resourceVersion"], end="")
    elif "create" in args:
        if "Secret/" + args[-1] in e["objectos"]:
            sys.exit(1)
        mudar(lambda: e["objectos"].__setitem__("Secret/" + args[-1], {"metadata": {"resourceVersion": "1"}}))
    elif "pods" in args:
        if os.environ.pop("KAMBA_OUTRO", "") and not e.get("outro"):
            # Outro comando (o `segredos --so`) muda a mesma chave com os servicos ja reiniciados.
            e["outro"] = 1
            segredo, nomes = (e["objectos"][k] for k in ("Secret/kamba-staging-valores", "ConfigMap/kamba-staging-valores-nomes"))
            segredo["data"][NOME] = base64.b64encode(b"posta-por-outro").decode()
            segredo["metadata"]["resourceVersion"] = "outra"
            registo = json.loads(nomes["data"]["versoes"])
            registo["de"] += 1
            registo["chaves"][NOME] = registo["de"]
            nomes["data"].update(versao=str(registo["de"]), versoes=json.dumps(registo))
            json.dump(e, open(onde, "w"))
    elif "kamba-ambiente" in args:
        print(e["ambiente"], end="")
    elif "configmap" in args:
        print(json.dumps(e["objectos"]["ConfigMap/kamba-staging-valores-nomes"]), end="")
    elif "secret" in args:
        o = e["objectos"].get("Secret/" + args[args.index("secret") + 1])
        print(json.dumps(o) if o else "", end="")
    elif "restart" in args:
        mudar(lambda: e.setdefault("arranques", []).append(
            [args[-1].split("/")[1], valor("kamba-staging-valores", NOME), valor(TROCAS, NOME + "_ANTERIOR")]))
    elif "status" in args:
        sys.exit(1 if args[4] == "deployment/" + os.environ.get("KAMBA_NAO_FICA_PRONTO", "") else 0)
    elif "exec" in args:
        entrada = "" if sys.stdin is None else sys.stdin.read()
        e.setdefault("execs", []).append(args)
        json.dump(e, open(onde, "w"))
        if "/proc/1/environ" in args[-3]:
            servico = args[args.index("exec") + 2].split("/")[1]
            _, actual, anterior = [a for a in e["arranques"] if a[0] == servico][-1]
            if servico in os.environ.get("KAMBA_VERSAO_ANTIGA", "").split():
                anterior = None
            v = anterior if args[-1].endswith("_ANTERIOR") else actual
            sys.exit(0 if entrada == (v + "\\n" if v else "") else 1)
        if "--lojas" in args:
            print("uma-loja\\nfim 1")
        elif "services/gwy/src/passar_tokens.ts" in args:
            e.setdefault("passagens", []).append([args[args.index("exec") + 2], args[args.index("--no-servidor"):]])
            falta = e.get("por_passar", 0)
            if "--contar" not in args:
                e["por_passar"] = falta = 0
            json.dump(e, open(onde, "w"))
            if e.get("sem_cofre"):
                print(json.dumps({"level": "error", "outcome": "passar_tokens_falhou", "error_code": "sem_token_de_escrita"}))
                sys.exit(1)
            for o in ("vistas_4", "passadas_1", "ilegiveis_%d" % e.get("ilegiveis", 0), "por_passar_%d" % falta):
                print(json.dumps({"level": "info", "outcome": o, "tool": "kek_token_cliente"}))
            sys.exit(3 if falta or e.get("ilegiveis") else 0)
        elif "--chave" in args:
            e.setdefault("passagens", []).append([args[args.index("exec") + 2], args[args.index("--chave"):], entrada])
            falta = e.get("por_passar", 0)
            if "--contar" not in args and not e.get("presa"):
                e["por_passar"] = falta = 0
            json.dump(e, open(onde, "w"))
            for o in ("vistas_4", "passadas_1", "ilegiveis_0", "por_passar_%d" % falta):
                print(json.dumps({"level": "info", "outcome": o, "tool": args[args.index("--chave") + 1]}))
            sys.exit(3 if falta else 0)
        elif "psql" in args:
            achado = re.search(r"ALTER ROLE \\"(\\w+)\\" PASSWORD '([^']+)'", entrada)
            mudar(lambda: e["papeis"].__setitem__(achado[1], achado[2]))
        elif "deployment/postgres" in args:
            papel = args[-2]
            if not scram(e["papeis"][papel], entrada.strip()):
                print('FATAL:  password authentication failed for user "%s"' % papel, file=sys.stderr)
                sys.exit(2)
        elif "cksum" in args[-1]:
            pass
        elif "deployment/queue" in args:
            dentro = False
            for linha in entrada.splitlines():
                p = linha.split()
                if p[0] == "AUTH":
                    if p[1] in e["fila"]:
                        dentro = True
                        print("OK")
                    else:
                        print("WRONGPASS invalid username-password pair or user is disabled.")
                elif not dentro:
                    print("NOAUTH Authentication required.")
                elif p[:3] == ["ACL", "SETUSER", "default"]:
                    def senhas():
                        if p[3][0] == ">" and p[3][1:] not in e["fila"]:
                            e["fila"].append(p[3][1:])
                        if p[3][0] == "<":
                            e["fila"].remove(p[3][1:])
                    mudar(senhas)
                    print("OK")
''')


def verificador(senha: str) -> str:
    sys.path.insert(0, str(RAIZ / "db"))
    try:
        from bootstrap import verificador_scram
    finally:
        sys.path.pop(0)
    return verificador_scram(senha)


class ComCluster(unittest.TestCase):
    def setUp(self) -> None:
        self.novo()

    def novo(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        (self.pasta / "kubectl.py").write_text(KUBECTL_FALSO, encoding="utf-8")
        self.velhos = {n: f"velho-{i}-{n[-9:].lower()}" for i, n in enumerate(sorted(CLASSIFICACAO.base))}
        self.velhos[KEK] = "stg1:" + base64.b64encode(b"k" * 32).decode()
        self.escrever({
            "ambiente": "staging", "fila": [self.velhos[FILA]], "papeis": {"kamba_app": verificador(self.velhos[DO_APP])},
            "objectos": {
                "Secret/kamba-staging-valores": {"metadata": {"resourceVersion": "1"}, "data": {n: base64.b64encode(v.encode()).decode() for n, v in self.velhos.items()}},
                "ConfigMap/kamba-staging-valores-nomes": {"data": {"versao": "7"}},
            },
        })

    def escrever(self, estado: dict) -> None:
        (self.pasta / "estado.json").write_text(json.dumps(estado))

    def estado(self) -> dict:
        return json.loads((self.pasta / "estado.json").read_text())

    def mudar(self, **campos: object) -> None:
        self.escrever({**self.estado(), **campos})

    def correr(self, nome: str, passo: str, confirmado: bool = False, codigo: int | None = 0, **ambiente: str) -> str:
        texto = trocar.guiao_da_troca(RAIZ, CLASSIFICACAO, SERVICOS, nome, passo, [sys.executable, "-I", "-S", str(self.pasta / "kubectl.py")], confirmado)
        r = subprocess.run([sys.executable, "-"], input=texto, capture_output=True, text=True, env={
            "PATH": os.environ["PATH"], "KAMBA_ESTADO": str(self.pasta / "estado.json"), "KAMBA_NOME": nome, **ambiente})
        self.assertNotIn("Traceback", r.stderr)
        if codigo is not None:
            self.assertEqual(r.returncode, codigo, r.stdout + r.stderr)
        self.ultimo = r.returncode
        dito = r.stdout + r.stderr
        for v in [*self.valores().values(), *self.trocas().values()]:
            if v not in ("preparada", "promovida", "sim") and not v.startswith("a_"):
                self.assertNotIn(v, dito, "um valor apareceu na saida")
        return dito

    def valores(self, segredo: str = "kamba-staging-valores") -> dict[str, str]:
        dados = self.estado()["objectos"].get(f"Secret/{segredo}", {}).get("data", {})
        return {n: base64.b64decode(v).decode() for n, v in dados.items()}

    def trocas(self) -> dict[str, str]:
        return self.valores(STAGING.segredo_das_trocas)

    def resumos(self) -> dict[str, str]:
        """O que a instalacao seguinte poria no resumo de cada servico (KAM-610).

        Sem a `gestao` (KAM-653) e o porteiro (KAM-654): a unica chave de cada um ainda nao existe aqui, e nascem sem numero. Troca-se uma vez,
        desligada, quando o registo das versoes aparece.
        """
        dados = self.estado()["objectos"]["ConfigMap/kamba-staging-valores-nomes"]["data"]
        return {n: versoes.do_servico(dados, o, (STAGING.segredo, STAGING.segredo_das_trocas)) for n, o in IMPLANTACOES.items() if n not in gerar.DA_GESTAO}

    def retiradas(self, nome: str) -> list[str]:
        return [v for n, v in self.trocas().items() if n.startswith(f"RETIRADA.{nome}.")]


class TestClassificar(unittest.TestCase):
    def test_cada_segredo_do_no_tem_um_tipo_ou_uma_recusa_com_razao(self):
        tipos: dict[str, set[str]] = {}
        for nome, (de, _) in CLASSIFICACAO.base.items():
            if de != "gerado" or nome in trocar.RECUSADOS:
                with self.assertRaisesRegex(aplicar.Recusado, r"RB-K07|segredos --so|nao e um segredo") if (
                    nome + "_ANTERIOR" not in CLASSIFICACAO.anteriores
                ) else self.subTest(nome):
                    tipos.setdefault(trocar.classificar(nome, CLASSIFICACAO, SERVICOS)["tipo"], set()).add(nome)
                continue
            tipos.setdefault(trocar.classificar(nome, CLASSIFICACAO, SERVICOS)["tipo"], set()).add(nome)
        self.assertEqual(tipos["fila"], {FILA})
        self.assertIn(KEK, tipos["anel"])
        self.assertIn(DA_META, tipos["anel"])
        self.assertIn("POSTGRES_PASSWORD", tipos["papel"])
        self.assertIn(INTERNO, tipos["reinicio"])

    def test_nenhum_servico_que_le_o_segredo_fica_por_reiniciar(self):
        self.assertEqual(trocar.classificar(INTERNO, CLASSIFICACAO, SERVICOS)["servicos"], ["worker-canal-entrada", "worker-canal-hnd"])
        self.assertEqual(trocar.classificar(DO_APP, CLASSIFICACAO, SERVICOS)["papel"], "kamba_app")
        self.assertNotIn("queue", trocar.classificar(FILA, CLASSIFICACAO, SERVICOS)["servicos"])
        self.assertEqual(trocar.classificar("CHATWOOT_DB_PASSWORD", CLASSIFICACAO, SERVICOS)["papel"], "kamba_chatwoot")

    def test_cada_anel_diz_como_se_prova_que_a_antiga_ja_nao_faz_falta(self):
        for anterior in CLASSIFICACAO.anteriores:
            nome = anterior.removesuffix("_ANTERIOR")
            onde = [d for d in (trocar.PASSAR, trocar.CONFIRMAR) if nome in d]
            self.assertEqual(len(onde), 1, nome)

    def test_um_passo_do_outro_tipo_recusa(self):
        for nome, passo in ((KEK, "trocar"), (FILA, "promover")):
            with self.assertRaisesRegex(aplicar.Recusado, "os passos sao"):
                trocar.guiao_da_troca(RAIZ, CLASSIFICACAO, SERVICOS, nome, passo, [])


class TestAnel(ComCluster):
    def abrir_todos(self) -> None:
        """Em nenhum momento um servico no ar escreve com uma chave que outro servico no ar nao abre."""
        velho = self.velhos[KEK]
        no_ar = {s: (velho, None) for s in trocar.classificar(KEK, CLASSIFICACAO, SERVICOS)["servicos"]}
        for servico, actual, anterior in self.estado().get("arranques", []):
            no_ar[servico] = (actual, anterior)
            for escreve, _ in no_ar.values():
                for quem, le in no_ar.items():
                    self.assertIn(escreve, le, f"{quem} nao abre o que outro escreve")

    def test_a_troca_inteira_sem_ninguem_deixar_de_ler(self):
        self.correr(KEK, "preparar")
        self.assertEqual(self.valores()[KEK], self.velhos[KEK], "preparar nao muda a chave em uso")
        self.correr(KEK, "promover")
        nova = self.valores()[KEK]
        self.assertRegex(nova, r"^stg\d{14}:[A-Za-z0-9+/]{43}=$")
        self.assertEqual(self.trocas()[KEK + "_ANTERIOR"], self.velhos[KEK])
        self.mudar(por_passar=2)
        self.assertIn("corra o `passar`", self.correr(KEK, "retirar", codigo=3))
        self.assertEqual(self.trocas()[KEK + "_ANTERIOR"], self.velhos[KEK])
        self.correr(KEK, "passar")
        self.abrir_todos()
        self.correr(KEK, "retirar")
        self.assertEqual(self.valores(), {**self.velhos, KEK: nova}, "so mudou este")
        self.assertEqual(self.trocas(), {k: self.velhos[KEK] for k in self.trocas()})
        self.assertEqual(self.retiradas(KEK), [self.velhos[KEK]])
        # Outra troca pode comecar.
        self.correr(KEK, "preparar")

    def test_a_instalacao_seguinte_nao_reinicia_quem_a_troca_ja_reiniciou(self):
        """KAM-610: a 2026-12-30 o Chatwoot arrancou duas vezes em 50 minutos, e o `litellm` sem ler chave nenhuma trocada."""
        antes = self.resumos()
        leem = set(trocar.classificar(KEK, CLASSIFICACAO, SERVICOS)["servicos"])
        for passo in ("preparar", "promover", "voltar", "promover", "passar", "retirar"):
            self.correr(KEK, passo)
            self.assertEqual(self.resumos(), antes, passo)
            self.assertNotIn(KEK + "_VERSAO", self.trocas())
        self.assertNotIn("litellm", leem)

    def test_se_outro_comando_mudar_a_chave_a_meio_o_numero_nao_volta_atras(self):
        """Achado da revisao do KAM-610: reposto o numero, ninguem reiniciava quem arrancou com o valor de antes."""
        antes = self.resumos()
        self.correr(KEK, "preparar", KAMBA_OUTRO="1")
        self.assertEqual(self.valores()[KEK], "posta-por-outro")
        depois = self.resumos()
        self.assertEqual({n for n in antes if antes[n] != depois[n]}, set(trocar.classificar(KEK, CLASSIFICACAO, SERVICOS)["servicos"]))

    def quem_ficou_para_tras(self, antes: dict[str, str]) -> set[str]:
        """Os servicos que correm com um valor que ja nao e o do Secret, e que a instalacao seguinte nao reiniciava."""
        no_ar = dict.fromkeys(trocar.classificar(KEK, CLASSIFICACAO, SERVICOS)["servicos"], self.velhos[KEK])
        no_ar.update({s: actual for s, actual, _ in self.estado().get("arranques", [])})
        depois = self.resumos()
        return {s for s, valor in no_ar.items() if valor != self.valores()[KEK] and depois[s] == antes[s]}

    def test_voltar_poe_a_antiga_em_uso_e_a_nova_continua_a_abrir(self):
        for passo in ("preparar", "promover", "voltar"):
            self.correr(KEK, passo)
        self.assertEqual(self.valores(), self.velhos)
        self.abrir_todos()
        self.mudar(por_passar=1)
        self.correr(KEK, "abandonar", codigo=3)
        self.mudar(por_passar=0)
        nova = self.trocas()[KEK + "_NOVA"]
        self.correr(KEK, "abandonar")
        self.assertEqual(self.retiradas(KEK), [nova], "a que saiu guarda-se")
        self.assertEqual(self.valores(), self.velhos)

    def test_um_passo_que_cai_em_qualquer_ponto_repete_se_e_nada_se_perde(self):
        for passo, antes in (("preparar", ()), ("promover", ("preparar",)), ("retirar", ("preparar", "promover"))):
            n = 0
            acabou = False
            while not acabou:
                n += 1
                self.assertLess(n, 60, "nunca acaba")
                with self.subTest(passo=passo, falha=n):
                    self.novo()
                    for p in antes:
                        self.correr(KEK, p)
                    feitos, resumos = self.estado().get("n", 0), self.resumos()
                    self.correr(KEK, passo, codigo=None, KAMBA_FALHA=str(feitos + n))
                    acabou = self.ultimo == 0
                    self.assertEqual(self.quem_ficou_para_tras(resumos), set())
                    guardado = {*self.valores().values(), *self.trocas().values()}
                    self.assertIn(self.velhos[KEK], guardado, "a chave antiga perdeu-se")
                    if passo != "retirar" or KEK + "_PASSO" in self.trocas():
                        self.correr(KEK, passo)
                    self.abrir_todos()
                    if passo == "retirar":
                        self.assertEqual(self.retiradas(KEK), [self.velhos[KEK]])
                        no_ar = {s: anterior for s, _, anterior in self.estado()["arranques"]}
                        self.assertEqual(set(no_ar.values()), {None}, "um servico ficou com a chave antiga")
            self.assertGreater(n, 4, "a falha nunca chegou a acontecer")

    def test_a_lista_das_lojas_sai_do_lote_e_entra_no_outro_servico(self):
        for passo in ("preparar", "promover", "passar"):
            self.correr(KEK_DO_REGISTO, passo)
        [passagem] = self.estado()["passagens"]
        self.assertEqual(passagem, ["deployment/onboarding-web", ["--chave", "kek_telefone_do_caso"], "uma-loja\nfim 1\n"])

    def test_a_que_nao_se_pode_passar_pede_confirmacao(self):
        for passo in ("preparar", "promover"):
            self.correr(DA_LIGACAO, passo)
        self.assertIn("24 horas", self.correr(DA_LIGACAO, "retirar", codigo=2))
        self.correr(DA_LIGACAO, "retirar", confirmado=True)

    def test_a_da_pesquisa_do_registo_so_sai_com_zero_por_passar_e_troca_se_outra_vez(self):
        """KAM-618: ate aqui trocava-se uma vez, e a antiga ficava para sempre."""
        for passo in ("preparar", "promover"):
            self.correr(PEPPER_DO_REGISTO, passo)
        self.mudar(por_passar=2)
        self.correr(PEPPER_DO_REGISTO, "retirar", confirmado=True, codigo=3)
        self.assertIn(PEPPER_DO_REGISTO + "_ANTERIOR", self.trocas())
        self.correr(PEPPER_DO_REGISTO, "passar")
        [_, passagem] = self.estado()["passagens"]
        self.assertEqual(passagem, ["deployment/onboarding-web", ["--chave", "pepper_onboarding_ident"], "uma-loja\nfim 1\n"])
        self.correr(PEPPER_DO_REGISTO, "retirar")
        self.assertEqual(self.retiradas(PEPPER_DO_REGISTO), [self.velhos[PEPPER_DO_REGISTO]])
        for passo in ("preparar", "promover", "passar", "retirar"):
            self.correr(PEPPER_DO_REGISTO, passo)

    def por_o_token(self, kid: str) -> None:
        """O que o `segredos` deixa: o token da loja de teste cifrado com a chave desse `kid`."""
        estado = self.estado()
        cifrado = base64.b64encode(bytes([1, len(kid)]) + kid.encode() + b"iv-e-o-resto-do-criptograma").decode()
        segredo = estado["objectos"]["Secret/kamba-staging-valores"]
        segredo["data"][DO_WABA_NO_SERVIDOR] = base64.b64encode(cifrado.encode()).decode()
        self.escrever(estado)

    def test_a_dos_tokens_so_sai_com_o_cofre_e_o_servidor_na_nova(self):
        """KAM-619: ate aqui bastava a palavra de uma pessoa, e uma loja por passar deixava de responder."""
        for passo in ("preparar", "promover"):
            self.correr(DO_WABA, passo)
        self.por_o_token("stg-antiga")
        dito = self.correr(DO_WABA, "passar", codigo=3)
        self.assertIn(DO_WABA_NO_SERVIDOR, dito)
        self.assertEqual(self.estado()["passagens"], [["deployment/gwy-canais", ["--no-servidor", DO_WABA_NO_SERVIDOR]]])
        self.correr(DO_WABA, "retirar", confirmado=True, codigo=3)
        self.por_o_token(self.valores()[DO_WABA].partition(":")[0])
        for falta in ({"por_passar": 1}, {"por_passar": 0, "ilegiveis": 1}):
            self.mudar(**falta)
            self.correr(DO_WABA, "retirar", confirmado=True, codigo=3)
        self.mudar(por_passar=0, ilegiveis=0, sem_cofre=True)
        self.correr(DO_WABA, "retirar", confirmado=True, codigo=1)
        self.assertIn(DO_WABA + "_ANTERIOR", self.trocas())
        self.mudar(sem_cofre=False)
        self.assertNotIn(DO_WABA_NO_SERVIDOR, self.correr(DO_WABA, "passar"))
        self.correr(DO_WABA, "retirar")
        self.assertEqual(self.retiradas(DO_WABA), [self.velhos[DO_WABA]])

    def test_uma_troca_so_preparada_abandona_se_mesmo_com_o_que_nao_abre(self):
        """A nova nunca foi usada: o que nao abre ja nao abria, e a troca presa trancava as dos outros segredos."""
        self.mudar(por_passar=1)
        self.correr(PEPPER_DO_REGISTO, "preparar")
        self.correr(PEPPER_DO_REGISTO, "abandonar")
        self.assertEqual(self.valores()[PEPPER_DO_REGISTO], self.velhos[PEPPER_DO_REGISTO])
        for passo in ("preparar", "promover", "voltar"):
            self.correr(PEPPER_DO_REGISTO, passo)
        self.correr(PEPPER_DO_REGISTO, "abandonar", codigo=3)
        # Um `preparar` repetido que cai a meio nao faz esquecer que a nova ja foi usada (KAM-619).
        self.correr(PEPPER_DO_REGISTO, "preparar", codigo=1, KAMBA_NAO_FICA_PRONTO="onboarding-web")
        self.correr(PEPPER_DO_REGISTO, "abandonar", codigo=3)
        self.assertIn(PEPPER_DO_REGISTO + "_ANTERIOR", self.trocas())

    def test_um_segredo_de_cada_vez_e_a_ordem_dos_passos(self):
        for passo in ("promover", "voltar", "passar", "retirar", "abandonar"):
            self.correr(KEK, passo, codigo=2)
        self.correr(KEK, "preparar")
        self.assertIn(KEK, self.correr(DA_LIGACAO, "preparar", codigo=2))
        self.correr(KEK, "promover")
        self.correr(KEK, "abandonar", codigo=2)
        self.assertIn("promovida", self.correr(KEK, "estado"))

    def test_um_valor_de_fora_vem_do_ambiente(self):
        self.assertIn("--doppler", self.correr(DA_META, "preparar", codigo=2))
        self.assertEqual(self.trocas(), {})
        self.correr(DA_META, "preparar", **{DA_META: self.velhos[DA_META]}, codigo=2)
        self.correr(DA_META, "preparar", **{DA_META: "0123456789abcdef-novo"})
        self.assertEqual(self.trocas()[DA_META + "_ANTERIOR"], "0123456789abcdef-novo")

    def test_um_servico_que_nao_fica_pronto_diz_como_se_volta(self):
        self.correr(KEK, "preparar")
        self.assertIn("corra o `voltar`", self.correr(KEK, "promover", codigo=1, KAMBA_NAO_FICA_PRONTO="com"))
        self.correr(KEK, "voltar")
        self.assertEqual(self.valores(), self.velhos)

    def test_um_servico_sem_a_anterior_montada_nao_deixa_promover(self):
        """A versao instalada e anterior ao comando: o Pod reinicia bem, e nao sabe abrir com a nova."""
        dito = self.correr(KEK, "preparar", codigo=1, KAMBA_VERSAO_ANTIGA="com")
        self.assertIn("instale primeiro", dito)
        self.correr(KEK, "promover", codigo=2)
        self.assertEqual(self.valores(), self.velhos)
        self.correr(KEK, "preparar")
        self.correr(KEK, "promover")

    def test_depois_de_voltar_a_nova_nao_sai_sem_prova(self):
        for passo in ("preparar", "promover", "voltar"):
            self.correr(DA_LIGACAO, passo)
        self.correr(DA_LIGACAO, "abandonar", codigo=2)
        self.assertIn(DA_LIGACAO + "_ANTERIOR", self.trocas())
        self.correr(DA_LIGACAO, "abandonar", confirmado=True)
        # Sem ter chegado a uso, sai sem perguntas.
        self.correr(KEK, "preparar")
        self.correr(KEK, "abandonar")

    def test_outro_comando_que_escreva_a_meio_faz_recusar_e_nada_se_perde(self):
        """Durante a contagem do `retirar` de uma, a outra troca-se: a chave antiga dela nao pode desaparecer."""
        for passo in ("preparar", "promover"):
            self.correr(KEK, passo)
        texto = trocar.guiao_da_troca(RAIZ, CLASSIFICACAO, SERVICOS, KEK, "retirar", [sys.executable, "-I", "-S", str(self.pasta / "kubectl.py")])
        espera = 'if PASSO == "preparar":\n    exigir('
        self.assertEqual(texto.count(espera), 1)
        texto = texto.replace(espera, "open(os.environ['KAMBA_ESTADO'] + '.lido', 'w').close()\ntime.sleep(4)\n" + espera)
        guiao = self.pasta / "guiao.py"
        guiao.write_text(texto)
        a_meio = subprocess.Popen([sys.executable, str(guiao)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env={
            "PATH": os.environ["PATH"], "KAMBA_ESTADO": str(self.pasta / "estado.json"), "KAMBA_NOME": KEK})
        while not (self.pasta / "estado.json.lido").exists():
            time.sleep(0.05)
        estado = self.estado()
        trocas = estado["objectos"][f"Secret/{STAGING.segredo_das_trocas}"]
        trocas["data"][KEK_DO_REGISTO + "_VELHA"] = base64.b64encode(b"a-unica-copia").decode()
        trocas["metadata"]["resourceVersion"] = "999"
        self.escrever(estado)
        _, erros = a_meio.communicate(timeout=60)
        self.assertEqual(a_meio.returncode, 1, erros)
        self.assertIn("mudou entretanto", erros)
        self.assertEqual(self.trocas()[KEK_DO_REGISTO + "_VELHA"], "a-unica-copia")

    def test_fora_de_staging_recusa_sem_escrever(self):
        self.mudar(ambiente="prod")
        antes = self.estado()
        self.correr(KEK, "preparar", codigo=2)
        self.assertEqual(self.estado(), antes)


class TestTrocar(ComCluster):
    def ate_ao_fim(self, nome: str) -> str:
        """Falha em cada ponto e repete: acaba sempre com o valor novo em uso, o velho guardado e recusado."""
        n = 0
        while True:
            n += 1
            self.assertLess(n, 60, "nunca acaba")
            self.novo()
            self.correr(nome, "trocar", codigo=None, KAMBA_FALHA=str(n))
            acabou = self.ultimo == 0
            if not acabou:
                self.correr(nome, "trocar")
            with self.subTest(falha=n):
                self.assertNotEqual(self.valores()[nome], self.velhos[nome])
                self.assertEqual(self.retiradas(nome), [self.velhos[nome]], "gerou-se outro valor ao repetir")
                self.assertNotIn(nome + "_PASSO", self.trocas())
                self.assertEqual(set(self.resumos().values()), {"7", ""}, "a instalacao seguinte voltava a reiniciar alguem")
                self.provar(nome)
            if acabou:
                return str(n)

    def provar(self, nome: str) -> None:
        estado = self.estado()
        if nome == FILA:
            self.assertEqual(estado["fila"], [self.valores()[FILA]])
        reiniciados = {s for s, actual, _ in estado["arranques"] if actual == self.valores()[nome]}
        self.assertEqual(reiniciados, set(trocar.classificar(nome, CLASSIFICACAO, SERVICOS)["servicos"]))

    def test_um_token_interno(self):
        self.ate_ao_fim(INTERNO)

    def test_a_senha_de_um_papel(self):
        self.correr(DO_APP, "trocar")
        self.assertIn("a antiga foi recusada", self.correr(DO_APP, "trocar"))
        nova = self.valores()[DO_APP]
        for args in self.estado()["execs"]:
            self.assertNotIn(nova, " ".join(args), "a senha foi na linha de comandos")

    def test_a_da_fila_vale_com_a_antiga_ate_todos_trocarem(self):
        self.ate_ao_fim(FILA)
        for args in self.estado()["execs"]:
            self.assertNotIn(self.valores()[FILA], " ".join(args), "a senha foi na linha de comandos")


if __name__ == "__main__":
    unittest.main()
