"""Os manifestos de producao: gerados do compose de `prod`, e sem nada de `staging` (KAM-428).

O que vale para qualquer ambiente ja o prendem o `test_lint` e o `test_jobs`, sobre `staging`. Aqui
esta o que so existe em `prod`: o segredo que vem todo do cofre, o que fica desligado, e a forma do
compose que so ele tem (`x-segredos`, `volumes` por extenso, as redes em mapa).
"""

from __future__ import annotations

import copy
import dataclasses
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from compose_prod import segredos
from k3s_staging import aplicar, fonte, gerar, jobs, lint, valores
from k3s_staging.ambiente import AMBIENTES, PROD, RELEITURA_PARADA_EM, STAGING, _medida
from kamba_yaml import load_file

RAIZ = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(RAIZ / "infra/backup"), str(RAIZ / "libs/py-core/src")]
import repetir_apagamentos_no_cluster  # noqa: E402
import repor_no_cluster  # noqa: E402
from kamba_core.backup.repositorio import PASTA_DA_BASE  # noqa: E402

SERVICOS = fonte.ler(RAIZ, PROD)
OBJECTOS = lint.ler(RAIZ, PROD)
CLASSIFICACAO = valores.Classificacao(RAIZ, SERVICOS, valores.Configuracao(RAIZ, amb=PROD))


def contentor(nome: str, objectos: lint.Objectos = OBJECTOS) -> dict:
    return lint.implantacoes(objectos)[nome]["spec"]["template"]["spec"]["containers"][0]


def ambiente(nome: str) -> dict[str, str]:
    return {e["name"]: e["value"] for e in contentor(nome).get("env", [])}


def cron(objectos: lint.Objectos = OBJECTOS) -> dict[str, dict]:
    return {o["metadata"]["name"]: o for o in lint.do_tipo(objectos, "CronJob")}
#: O que a imagem ja traz no ambiente quando o lancador corre (KAM-446).
DA_IMAGEM = {n: "da-imagem" for n in valores.DA_IMAGEM}


class TestOTodo(unittest.TestCase):
    def test_ha_um_manifesto_por_servico_do_compose_de_prod(self):
        nomes = fonte.nomes(RAIZ, PROD)
        self.assertGreater(len(nomes), 20)
        self.assertEqual(set(lint.implantacoes(OBJECTOS)), nomes | {gerar.DNS})
        self.assertLessEqual({"pay", "com-pagamentos", "worker-canal-hnd", "seaweedfs"}, nomes)

    def test_o_check_e_o_gerar_vem_os_dois_ambientes(self):
        self.assertEqual({a.nome for a in AMBIENTES}, {"staging", "prod"})
        self.assertEqual(lint.varrer_ambiente(RAIZ, PROD), [])

    def test_nada_nomeia_staging(self):
        """Nem o espaco, nem o Secret, nem um valor: a unica mencao e o nome da ferramenta."""
        def textos(valor):
            if isinstance(valor, dict):
                for k, v in valor.items():
                    yield from textos(k)
                    yield from textos(v)
            elif isinstance(valor, list):
                for v in valor:
                    yield from textos(v)
            else:
                yield str(valor)

        achados = [t for t in textos(OBJECTOS) if re.search("staging|sandbox", t.replace("python -m k3s_staging", ""))]
        self.assertEqual(achados, [])

    def test_o_pod_que_repoe_a_base_sai_do_copia_base(self):
        """KAM-575: escreve no volume da base, corre uma vez, e nao espera pela base que falta."""
        dois = [copy.deepcopy(lint.implantacoes(OBJECTOS)[n]) for n in ("copia-base", "postgres")]
        for d in dois:
            # O outro parado: cada um, sozinho, chega para recusar.
            [outro] = [x for x in dois if x is not d]
            outro["spec"]["replicas"], d["spec"]["replicas"] = 0, 1
            with self.assertRaisesRegex(SystemExit, f"{d['metadata']['name']} ainda corre"):
                repor_no_cluster.pod({"items": dois}, [])
            d["spec"]["replicas"], d["status"] = 0, {"replicas": 1}
            with self.assertRaisesRegex(SystemExit, "ainda corre"):
                repor_no_cluster.pod({"items": dois}, [])
            d["status"] = {}
        with self.assertRaisesRegex(SystemExit, "falta o postgres"):
            repor_no_cluster.pod({"items": dois[:1]}, [])
        p = repor_no_cluster.pod({"items": dois}, ["--ate", "T"])
        [c] = p["spec"]["containers"]
        self.assertEqual(c["command"] + c["args"], [
            "/bin/sh", "/run/kamba/lancador.sh", "python", "repor.py", "--para", PASTA_DA_BASE, "--ate", "T"])
        self.assertNotIn("initContainers", p["spec"])
        self.assertEqual(p["spec"]["restartPolicy"], "Never")
        montagens = {x["mountPath"]: x.get("readOnly", False) for x in c["volumeMounts"]}
        self.assertEqual((montagens["/var/lib/postgresql"], montagens["/run/kamba"]), (False, True))
        [base] = [v for v in p["spec"]["volumes"] if v["name"] == "postgres-data"]
        self.assertEqual(base["persistentVolumeClaim"], {"claimName": "postgres-data"})
        self.assertEqual(p["metadata"]["labels"]["kamba/rede-app"], "sim")

    def test_o_pod_que_repete_os_apagamentos_sai_do_onboarding_lote(self):
        """KAM-576: com os segredos e a rede do servico, e so com tudo o resto parado e o que ele chama de pe."""
        modulo = repetir_apagamentos_no_cluster
        lote = copy.deepcopy(lint.implantacoes(OBJECTOS))
        for nome, d in lote.items():
            d["spec"]["replicas"] = int(nome in modulo.PODEM_CORRER)
            d["status"] = {"replicas": 1, "readyReplicas": 1} if nome in modulo.PODEM_CORRER else {}
        lista = {"items": list(lote.values())}
        for nome in ("onboarding-lote", "agr", "worker-canal-entrada", "gwy"):
            lote[nome]["status"] = {"replicas": 1}
            with self.subTest(a_correr=nome), self.assertRaisesRegex(SystemExit, f"ainda correm: {nome}"):
                modulo.pod(lista, [])
            lote[nome]["status"] = {}
        for nome in modulo.PRECISOS:
            lote[nome]["status"].pop("readyReplicas")
            with self.subTest(por_estar_pronto=nome), self.assertRaisesRegex(SystemExit, f"nao estao prontos: {nome}"):
                modulo.pod(lista, [])
            lote[nome]["status"]["readyReplicas"] = 1
        with self.assertRaisesRegex(SystemExit, "falta o"):
            modulo.pod({"items": [lote["onboarding-lote"]]}, [])
        original = copy.deepcopy(lote["onboarding-lote"]["spec"]["template"])
        p = modulo.pod(lista, ["--registo-vazio"])
        [c], [de_antes] = p["spec"]["containers"], original["spec"]["containers"]
        self.assertEqual(c["command"] + c["args"], [
            "/bin/sh", "/run/kamba/lancador.sh", "/usr/local/bin/docker-entrypoint.sh", "node",
            "services/onboarding-web/src/reaplicar_apagamentos.ts", "--registo-vazio"])
        self.assertTrue((RAIZ / c["args"][1]).is_file())
        self.assertFalse([k for k in c if k.endswith("Probe")])
        for campo in ("env", "volumeMounts", "securityContext", "resources"):
            self.assertEqual(c[campo], de_antes[campo])
        self.assertEqual(p["spec"]["volumes"], original["spec"]["volumes"])
        self.assertEqual(p["spec"]["restartPolicy"], "Never")
        etiquetas = original["metadata"]["labels"]
        self.assertEqual({**p["metadata"]["labels"], "app.kubernetes.io/name": "onboarding-lote"}, etiquetas)
        self.assertNotIn("app.kubernetes.io/name", p["metadata"]["labels"])

    def test_o_passo_da_base_cria_o_papel_da_copia(self):
        """KAM-575: sem a senha no passo, o `bootstrap` nao cria o `kamba_copia` e a base nunca se copia."""
        passo = aplicar.preparar_staging(RAIZ)
        pilha = mock.Mock()
        passo.PASSOS_DE_PROD["bootstrap"](pilha)
        nome = "KAMBA_SECRET_" + "DB_COPIA_PASSWORD"
        self.assertIn(nome, pilha.na_base.call_args.args[0])
        self.assertIn(nome, CLASSIFICACAO.obrigatorios)

    def test_a_senha_da_pagina_dos_gestores_vem_do_cofre_e_nao_e_obrigatoria(self):
        """KAM-652: a pagina nasce desligada. Sem a senha no cofre instala-se na mesma."""
        for nome in ("KAMBA_SECRET_" + "DB_GESTAO_PASSWORD", "KAMBA_SECRET_" + "DB_GESTAO_PORTEIRO_PASSWORD"):
            self.assertEqual(CLASSIFICACAO.base[nome], ("cofre", ""))
            self.assertNotIn(nome, CLASSIFICACAO.obrigatorios)

    def test_o_ficheiro_que_a_base_corre_e_executavel(self):
        """KAM-575: um ConfigMap da 0644, e o `archive_command` falhava em todos os segmentos."""
        espec = lint.implantacoes(OBJECTOS)["postgres"]["spec"]["template"]["spec"]
        [montagem] = [m for c in espec["containers"] for m in c["volumeMounts"]
                      if m["mountPath"] == "/etc/kamba/entregar-ao-pgbackrest.sh"]
        [volume] = [v for v in espec["volumes"] if v["name"] == montagem["name"]]
        self.assertEqual(volume["configMap"].get("defaultMode"), 0o555)

    def test_canarios(self):
        def mexer(mudanca) -> list[str]:
            objectos = copy.deepcopy(OBJECTOS)
            mudanca(objectos)
            return (
                lint.espacos(objectos, PROD) + lint.propriedades(objectos, SERVICOS, PROD)
                + lint.redes(objectos, SERVICOS, gerar.com_saida(RAIZ, PROD), PROD)
                + jobs.varrer(RAIZ, objectos, SERVICOS, amb=PROD)
            )

        def valor(servico, variavel, novo):
            return lambda o: next(e for e in contentor(servico, o)["env"] if e["name"] == variavel).update(value=novo)

        def segredo(o):
            pod = lint.implantacoes(o)["gwy"]["spec"]["template"]["spec"]
            fontes = next(v for v in pod["volumes"] if v["name"] == "segredos")["projected"]["sources"]
            fontes[1]["secret"]["name"] = STAGING.segredo

        self.assertEqual(mexer(lambda o: None), [])
        for esperado, mudanca in (
            ("gwy: no espaco `kamba-staging`", lambda o: lint.implantacoes(o)["gwy"]["metadata"].update(namespace=STAGING.espaco)),
            ("gwy: nao e como no compose: o segredo por ficheiro", segredo),
            ("pay: nao e como no compose: o ambiente", valor("pay", "KAMBA_PAY_PROXYPAY_ENABLED", "true")),
            ("agr: nao e como no compose: o ambiente", valor("agr", "KAMBA_ENV", "staging")),
            ("retencao-e-purga: falta parado so onde a lista o diz", lambda o: cron(o)["retencao-e-purga"]["spec"].pop("suspend")),
            ("prazo-do-dono: falta parado so onde a lista o diz", lambda o: cron(o)["prazo-do-dono"]["spec"].update(suspend=True)),
        ):
            with self.subTest(esperado):
                achados = mexer(mudanca)
                self.assertTrue([a for a in achados if a.startswith(esperado)], achados)

    def test_o_pay_nao_sai_para_fora(self):
        self.assertNotIn("pay", gerar.com_saida(RAIZ, PROD))
        self.assertIn("pay", gerar.com_saida(RAIZ, STAGING))
        rotulos = lint.implantacoes(OBJECTOS)["pay"]["spec"]["template"]["metadata"]["labels"]
        self.assertNotIn(gerar.SAIDA, rotulos)

    def test_a_borda_e_a_do_compose_de_prod(self):
        """A de `staging` tem o callback do facilitador: gerada dela, a de producao abria-o."""
        gerada = (RAIZ / PROD.borda).read_text(encoding="utf-8")
        do_compose = (RAIZ / "infra/compose/caddy/Caddyfile").read_text(encoding="utf-8")
        self.assertEqual(gerada.count(gerar.CONFIANCA), 1)
        self.assertEqual(gerada.replace(gerar.CONFIANCA, "").split("#\n", 1)[1], do_compose)
        self.assertNotIn("/hooks/pay", gerada)

    def test_o_que_o_cluster_nao_traduz_recusa_se(self):
        prod = (RAIZ / PROD.compose).read_text(encoding="utf-8")
        alias = "          - onboarding-lote-interno\n"
        self.assertEqual(prod.count(alias), 1)
        for de, para, erro in (
            (alias, alias + "          - outro-nome\n", "opcoes da rede"),
            ("  chatwoot-worker:\n", "  chatwoot-worker:\n    init: true\n", "`init`"),
        ):
            with self.subTest(para), tempfile.TemporaryDirectory() as pasta:
                raiz = Path(pasta)
                for caminho in ("infra", "services", "db"):
                    (raiz / caminho).symlink_to(RAIZ / caminho)
                (raiz / "prod.yml").write_text(prod.replace(de, para, 1), encoding="utf-8")
                mexido = dataclasses.replace(PROD, compose="prod.yml")
                with self.assertRaisesRegex(fonte.FormaDesconhecida, erro):
                    fonte.ler(raiz, mexido)

    def test_o_envoy_e_o_do_compose_de_prod(self):
        """A allowlist de producao e uma so: aqui nao se gera outra."""
        self.assertFalse((RAIZ / "infra/k3s/prod/envoy.yaml").exists())
        chaves = gerar.ficheiros_de(RAIZ, SERVICOS["proxy-saida"], PROD)[0][1]
        self.assertEqual(chaves, {"0-envoy.yaml": "infra/compose/envoy/envoy.yaml"})

    def test_a_rota_interna_do_guia_chama_o_nome_que_o_cluster_tem(self):
        porta = ambiente("onboarding-lote")["LOTE_INTERNO_PORT"]
        self.assertEqual(ambiente("onboarding-lote")["LOTE_INTERNO_HOST"], "0.0.0.0")
        self.assertEqual(ambiente("onboarding-web")["ONBOARDING_LOTE_INTERNO_URL"], f"http://onboarding-lote:{porta}")


class TestJobs(unittest.TestCase):
    def test_os_mesmos_de_staging_a_mesma_hora(self):
        horas = lambda objectos: {n: o["spec"]["schedule"] for n, o in cron(objectos).items()}  # noqa: E731
        self.assertGreater(len(cron()), 3)
        self.assertEqual(horas(OBJECTOS), horas(lint.ler(RAIZ)))

    def test_so_os_que_esperam_pela_ordem_do_fundador_ficam_parados(self):
        """Uma apaga por prazos em proposta, outra fala com clientes (KAM-438), outra serve uma pagina desligada
        (KAM-412), e as duas dos pagamentos (KAM-533) e a das encomendas (KAM-044) esperam pela medicao: ligar e decisao do
        fundador."""
        parados = lambda objectos: {n for n, o in cron(objectos).items() if o["spec"].get("suspend")}
        releitura = lambda onde: {"reanalise-do-screening"} if onde in RELEITURA_PARADA_EM else set()
        self.assertEqual(parados(OBJECTOS), {"leitura-da-auditoria", "retencao-e-purga", "lembretes", "indicadores", "reconciliacao-de-encomendas",
                                            "verificacao-dos-pagamentos", "anomalias-dos-pagamentos"} | releitura("prod"))
        # KAM-601: a leitura da auditoria e um molde, e nao corre em lado nenhum.
        self.assertEqual(parados(lint.ler(RAIZ)), {"leitura-da-auditoria"} | releitura("staging"))

    def test_o_alerta_da_releitura_so_conta_onde_a_tarefa_corre(self):
        """KAM-499: ligar a tarefa e uma linha, e quem mede tem de o saber pela mesma."""
        for onde, objectos in (("prod", OBJECTOS), ("staging", lint.ler(RAIZ))):
            with self.subTest(onde):
                parada = cron(objectos)["reanalise-do-screening"]["spec"].get("suspend", False)
                env = {e["name"]: e.get("value") for e in contentor("onboarding-lote", objectos)["env"]}
                self.assertEqual(env["KAMBA_RELEITURA_DOS_CONTEUDOS"], "desligada" if parada else "ligada")
                # KAM-533: a mesma regra. Parada e com quem mede a dizer que corre, o alerta tocava sempre; ao
                # contrario, ninguem sabia que parou.
                estados = {cron(objectos)[n]["spec"].get("suspend", False)
                           for n in ("verificacao-dos-pagamentos", "anomalias-dos-pagamentos")}
                self.assertEqual({"desligada" if p else "ligada" for p in estados}, {env["KAMBA_VERIFICACAO_DOS_PAGAMENTOS"]})
        # Um ambiente fora da lista: o que o manifesto passa a dizer quando se liga.
        self.assertEqual(_medida("ligado"), {("onboarding-lote", "KAMBA_RELEITURA_DOS_CONTEUDOS"): ("desligada", "ligada")})


class TestSegredos(unittest.TestCase):
    def test_tudo_vem_do_cofre(self):
        self.assertEqual({t for t, _ in CLASSIFICACAO.base.values()}, {"cofre"})
        self.assertFalse(set(CLASSIFICACAO.base) & set(CLASSIFICACAO.configuracao.valores))

    def test_a_chave_anterior_de_uma_rotacao_chega_ao_servico(self):
        anteriores = {
            n for s in SERVICOS.values() for v in s.do_deploy.values()
            for n in re.findall(r"\$\{(\w+_ANTERIOR)\b", v)
        }
        self.assertGreater(len(anteriores), 5)
        self.assertLessEqual(anteriores, set(CLASSIFICACAO.base))

    def test_nenhum_valor_do_cofre_no_manifesto(self):
        """Um nome de segredo so aparece como nome: num `env` com valor era o valor versionado."""
        for nome in SERVICOS:
            for variavel, valor in ambiente(nome).items():
                with self.subTest(nome, variavel=variavel):
                    self.assertNotIn("SECRET", variavel)
                    self.assertNotIn("PASSWORD", variavel)
                    self.assertNotIn("$", valor)

    def test_a_classe_dos_dados_e_a_do_ambiente(self):
        classe = load_file(RAIZ / "infra/envs/prod/env.yaml")["dados"]["classe"]
        self.assertEqual(CLASSIFICACAO.configuracao.valores["KAMBA_DATA_CLASS"], classe)

    def correr(self, nome: str, cofre: dict[str, str]) -> subprocess.CompletedProcess[str]:
        """O molde, carregado pelo lancador de `prod`, com os valores em ficheiros."""
        texto, chaves = valores.molde(SERVICOS[nome], CLASSIFICACAO)
        with tempfile.TemporaryDirectory() as pasta:
            for chave in chaves:
                (Path(pasta) / chave).write_text(cofre[chave] + "\n", encoding="utf-8")
            molde = Path(pasta) / "segredos.env"
            molde.write_text(texto.replace(valores.PASTA, pasta), encoding="utf-8")
            lancador = Path(pasta) / "lancador.sh"
            original = (RAIZ / gerar.LANCADOR).read_text(encoding="utf-8")
            lancador.write_text(original.replace(segredos.FICHEIRO_NO_CONTENTOR, str(molde)), encoding="utf-8")
            return subprocess.run(
                ["/bin/sh", str(lancador), "env", "-0"], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", **DA_IMAGEM},
            )

    def test_o_processo_recebe_o_que_o_compose_lhe_dava(self):
        """Cada variavel do compose, resolvida pelo `sh` com valores a fingir, e mais nenhuma."""
        cofre = {n: f"v-{n.lower()}" for n in CLASSIFICACAO.base}
        fixos = CLASSIFICACAO.configuracao.valores
        conferidas = 0
        for nome, servico in SERVICOS.items():
            if not servico.com_lancador:
                continue
            r = self.correr(nome, cofre)
            self.assertEqual(r.returncode, 0, f"{nome}: {r.stderr}")
            recebido = dict(x.split("=", 1) for x in r.stdout.split("\0") if x)
            for variavel, modelo in servico.do_deploy.items():
                def dar(achado: re.Match) -> str:
                    n = achado[1]
                    composto = valores.compostos(n)
                    if composto is not None and n not in cofre:
                        return re.sub(r"\$\{(\w+)[^}]*\}", dar, composto)
                    return fixos.get(n, cofre.get(n, ""))

                dado = DA_IMAGEM.get(variavel) or re.sub(r"\$\{(\w+)[^}]*\}", dar, modelo)
                with self.subTest(nome, variavel=variavel):
                    self.assertEqual(recebido[variavel], dado)
                    conferidas += 1
            self.assertLessEqual(set(recebido) - {"PATH", "PWD", "_", "OLDPWD", "SHLVL", *DA_IMAGEM}, set(servico.do_deploy), nome)
        self.assertGreater(conferidas, 100)

    def test_cada_cadeia_liga_com_o_papel_que_o_compose_pede(self):
        """O papel sai da mensagem do compose, e nao do codigo que monta a cadeia."""
        conferidas = 0
        for nome, servico in SERVICOS.items():
            for modelo in servico.do_deploy.values():
                pedido = re.fullmatch(r"\$\{(\w+_DB_URL):\?.*cadeia de ligacao do (kamba_\w+)\}", modelo)
                if pedido:
                    with self.subTest(nome, cadeia=pedido[1]):
                        self.assertRegex(valores.compostos(pedido[1]) or "", f"^postgresql://{pedido[2]}:")
                        conferidas += 1
        self.assertGreater(conferidas, 15)

    def test_sem_um_obrigatorio_o_servico_nao_arranca(self):
        cofre = {n: "" if n.endswith("KEK_CONTACT_DEK") else "x" for n in CLASSIFICACAO.base}
        r = self.correr("worker-canal-entrada", cofre)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("KEK_CONTACT_DEK", r.stderr)


if __name__ == "__main__":
    unittest.main()
