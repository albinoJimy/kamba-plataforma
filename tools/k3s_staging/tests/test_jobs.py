"""O inventario dos *jobs* contra os pontos de entrada, e os `CronJob` contra o inventario (KAM-280).

Cada coisa que o lint confere tem um canario: mexe-se numa so, e exige-se o achado certo.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import unittest
from pathlib import Path

from k3s_staging import ambiente, fonte, jobs, lint
from k3s_staging.tests.test_aplicar import IMAGENS, Ensaio, Falso, _com
from k3s_staging import aplicar
from unittest import mock

RAIZ = Path(__file__).resolve().parents[3]
SERVICOS = fonte.ler(RAIZ)
OBJECTOS = lint.ler(RAIZ)
INVENTARIO = jobs.ler(RAIZ)
NOME = "prazo-do-dono"


def com(**mudancas) -> list[jobs.Job]:
    """O inventario com o `prazo-do-dono` mexido."""
    return [dataclasses.replace(j, **mudancas) if j.nome == NOME else j for j in INVENTARIO]


def varrer(inventario=None, objectos=None) -> list[str]:
    return jobs.varrer(RAIZ, OBJECTOS if objectos is None else objectos, SERVICOS, inventario or INVENTARIO)


def o_cronjob_de(objectos, nome: str) -> dict:
    return next(
        o for o in objectos[jobs.MANIFESTO.rsplit("/", 1)[1]] if o["metadata"]["name"] == nome and o["kind"] == "CronJob"
    )


def o_cronjob(objectos) -> dict:
    return o_cronjob_de(objectos, NOME)


class TestOInventario(unittest.TestCase):
    def test_o_versionado_esta_conforme(self):
        self.assertEqual(varrer(), [])

    def test_o_prazo_cabe_entre_duas_voltas(self):
        """KAM-489: o prazo conta desde que o `Job` nasce. Curto, mata a volta a arrancar; longo, salta a seguinte."""
        de_cinco = {j.nome: j.prazo for j in INVENTARIO if j.cron == "*/5 * * * *"}
        self.assertIn(NOME, de_cinco)
        self.assertEqual({n: p for n, p in de_cinco.items() if not 180 <= p < 300}, {})

    def test_ha_o_que_conferir(self):
        """Um verde sobre nada nao prova nada: os tres estados estao la."""
        por_estado = {e: [j.nome for j in INVENTARIO if j.estado == e] for e in jobs.ESTADOS}
        # KAM-289: o cancelamento das encomendas sem referencia, a seguir ao prazo do dono.
        # KAM-044: as encomendas contra as reservas e o stock.
        # KAM-438: a volta dos lembretes.
        # KAM-412: as contas dos indicadores de vendas.
        # KAM-499: a releitura dos conteudos quando a politica muda.
        # KAM-601: o molde de quem le a auditoria; esta parado, e so uma pessoa o corre.
        # KAM-533: a verificacao do registo dos pagamentos, e a procura de anomalias.
        self.assertEqual(
            por_estado["agendado"],
            [NOME, "encomendas-sem-referencia", "reconciliacao-de-encomendas", "lembretes", "indicadores", "reanalise-do-screening", "retencao-e-purga",
             "particoes-dos-meses-seguintes", "verificacao-da-auditoria", "leitura-da-auditoria",
             "verificacao-dos-pagamentos", "anomalias-dos-pagamentos"],
        )
        # KAM-574: as particoes deixaram de viver dentro da purga, que em `prod` esta parada.
        self.assertEqual(por_estado["dentro_de"], [])
        self.assertEqual(
            set(por_estado["ciclo_proprio"]),
            {
                "onboarding-lote-ciclos", "offboarding-dados-ciclo", "reindexacao-do-idx", "reconciliador-de-eventos",
                # KAM-289: a expiracao das cobrancas, no processo do servico de pagamentos.
                "expiracao-das-cobrancas",
                # KAM-428: a reconciliacao vive no mesmo processo, atras do mesmo adaptador.
                "reconciliacao-do-proxypay",
                # KAM-571: o gasto das lojas no modelo, no `onboarding-lote`.
                "varredura-dos-orcamentos-llm",
                # KAM-534: a mensalidade, no `pay` e no `onboarding-lote`. Só com a flag, que ninguém tem ligada.
                "meses-da-mensalidade", "regua-da-mensalidade",
            },
        )
        self.assertGreaterEqual(len(por_estado["por_agendar"]), 9)

    def test_a_leitura_da_auditoria_nunca_corre_sozinha(self):
        """KAM-601: parada nos dois ambientes, com a chave do `kamba_audit` e mais nenhuma, e sem ler ao arrancar."""
        for amb in (ambiente.STAGING, ambiente.PROD):
            with self.subTest(amb.nome):
                self.assertIn("leitura-da-auditoria", amb.suspensos)
                job = next(j for j in jobs.ler(RAIZ, amb) if j.nome == "leitura-da-auditoria")
                self.assertEqual(job.papeis, ("kamba_audit",))
                self.assertEqual(job.comando[-1], "esperar")

    def test_cada_linha_tem_o_ponto_de_entrada_com_linha(self):
        for job in INVENTARIO:
            with self.subTest(job.nome):
                self.assertIsNotNone(jobs.linha_do_simbolo(RAIZ, job))

    def test_a_expiracao_das_reservas_nao_se_agenda(self):
        """Decisao do fundador de 2026-12-01: escrita como por agendar, com a razao."""
        reservas = next(j for j in INVENTARIO if j.nome == "expiracao-das-reservas")
        self.assertEqual(reservas.estado, "por_agendar")
        self.assertIn("KAM-289", reservas.razao)

    def test_canario_o_ponto_de_entrada(self):
        self.assertEqual(
            varrer(com(simbolo="function que_nao_existe")),
            [f"{NOME}: `function que_nao_existe` nao esta em services/com/src/orders/varrer_prazo_do_dono.ts"],
        )
        self.assertIn(
            f"{NOME}: o comando nao chama services/com/src/orders/outro.ts",
            varrer(com(ficheiro="services/com/src/orders/outro.ts")),
        )

    def test_canario_o_comando(self):
        self.assertEqual(
            varrer(com(comando=("node", "services/com/src/server.ts"))),
            [f"{NOME}: o comando nao chama services/com/src/orders/varrer_prazo_do_dono.ts"],
        )

    def test_canario_o_papel_da_base(self):
        sem_lote = {k: v for k, v in INVENTARIO[0].ambiente.items() if k != "KAMBA_COM_OPS_DB_URL"}
        self.assertEqual(
            varrer(com(ambiente=sem_lote)),
            [f"{NOME}: o ambiente da os papeis ['kamba_app'] e o inventario diz ['kamba_app', 'kamba_batch']"],
        )
        dono = INVENTARIO[0].ambiente | {"X": "${POSTGRES_PASSWORD:?a do dono}"}
        self.assertIn(f"{NOME}: liga como dono da instancia", varrer(com(ambiente=dono)))

    def test_canario_uma_credencial_opcional_ou_sem_papel(self):
        """Uma credencial com `:-` passava calada, e o papel dela nao se via (revisao adversarial)."""
        opcional = INVENTARIO[0].ambiente | {"KAMBA_COM_IDENTITY_DB_URL": "${KAMBA_COM_IDENTITY_DB_URL:-}"}
        achados = varrer(com(ambiente=opcional))
        self.assertIn(f"{NOME}: `KAMBA_COM_IDENTITY_DB_URL` nao e uma so variavel obrigatoria (`${{X:?...}}`)", achados)
        # O papel dela ve-se agora pela cadeia que os valores montam (KAM-294), e nao bate com o declarado.
        self.assertIn(
            f"{NOME}: o ambiente da os papeis ['kamba_app', 'kamba_batch', 'kamba_identity'] e o inventario diz "
            "['kamba_app', 'kamba_batch']", achados,
        )
        sem_papel = INVENTARIO[0].ambiente | {"KAMBA_X_PASSWORD": "${KAMBA_X_PASSWORD:?}"}
        self.assertIn(f"{NOME}: `KAMBA_X_PASSWORD` e uma credencial da base sem papel conhecido",
                      varrer(com(ambiente=sem_papel)))

    def test_canario_uma_variavel_que_o_cofre_nao_tem(self):
        nova = INVENTARIO[0].ambiente | {"Y": "${KAMBA_NUNCA_VISTA:?nova}"}
        self.assertEqual(
            varrer(com(ambiente=nova)),
            [f"{NOME}: `KAMBA_NUNCA_VISTA` nao esta nos valores de staging (o cofre nao a tem)"],
        )

    def test_canario_as_redes(self):
        self.assertEqual(varrer(com(redes=("data", "ops"))), [f"{NOME}: redes que o modelo nao tem"])

    def test_canario_um_ciclo_proprio_sem_servico(self):
        mexido = [dataclasses.replace(j, servico="nao-existe") if j.estado == "ciclo_proprio" else j for j in INVENTARIO]
        self.assertEqual(len([a for a in varrer(mexido) if "o servico `nao-existe` nao tem manifesto" in a]), 9)

    def test_canario_dentro_de_um_job_que_nao_e_agendado(self):
        nome = next(j.nome for j in INVENTARIO if j.estado == "por_agendar")
        mexido = [dataclasses.replace(j, estado="dentro_de", dentro_de="expiracao-das-reservas") if j.nome == nome else j
                  for j in INVENTARIO]
        self.assertEqual(varrer(mexido), [f"{nome}: `expiracao-das-reservas` nao e um job agendado"])

    def test_a_retencao_e_a_auditoria_como_o_fundador_decidiu(self):
        """2026-12-02, opcao A nas duas: a purga diaria com as particoes, e so o `verificar`."""
        por_nome = {j.nome: j for j in INVENTARIO}
        self.assertEqual((por_nome["retencao-e-purga"].cron, por_nome["retencao-e-purga"].modelo), ("0 3 * * *", "agr"))
        self.assertEqual(set(por_nome["retencao-e-purga"].papeis), {"kamba_batch", "kamba_migrator"})
        self.assertEqual(por_nome["verificacao-da-auditoria"].comando[-1], "verificar")
        self.assertEqual(por_nome["ancora-da-auditoria"].estado, "por_agendar")

    def test_canario_duas_linhas_e_um_nome_de_servico(self):
        self.assertIn(f"{NOME}: duas entradas no inventario", varrer([*INVENTARIO, INVENTARIO[0]]))
        self.assertIn("com: tem o nome de um servico", varrer([*INVENTARIO, dataclasses.replace(
            INVENTARIO[-1], nome="com")]))


class TestOsCronJobs(unittest.TestCase):
    def mexer(self, fazer) -> list[str]:
        objectos = copy.deepcopy(OBJECTOS)
        fazer(o_cronjob(objectos))
        return varrer(objectos=objectos)

    def test_canario_um_lado_so(self):
        sem = {f: o for f, o in OBJECTOS.items() if f != "30-jobs.yaml"}
        self.assertEqual(varrer(objectos=sem), [
            f"{j.nome}: agendado no inventario e sem CronJob" for j in sorted(jobs.agendados(INVENTARIO), key=lambda j: j.nome)
        ])
        por_agendar = com(estado="por_agendar", razao="uma razao qualquer para o ensaio")
        self.assertEqual(varrer(por_agendar), [f"{NOME}: CronJob sem linha `agendado` no inventario"])

    def test_canario_a_concorrencia(self):
        def permitir(o):
            o["spec"]["concurrencyPolicy"] = "Allow"
        self.assertEqual(self.mexer(permitir), [f"{NOME}: falta concorrencia proibida"])

    def test_canario_o_prazo(self):
        def sem_prazo(o):
            del o["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"]
        self.assertEqual(self.mexer(sem_prazo), [f"{NOME}: falta prazo"])
        self.assertEqual(varrer(com(prazo=900)), [f"{NOME}: falta prazo", f"{NOME}: falta prazo de arranque"])

    def test_canario_a_repeticao(self):
        def repete(o):
            o["spec"]["jobTemplate"]["spec"]["backoffLimit"] = 6
        self.assertEqual(self.mexer(repete), [f"{NOME}: falta sem repeticao sem limite"])

    def test_canario_o_segredo_e_o_do_job(self):
        def segredos(o):
            pod = o["spec"]["jobTemplate"]["spec"]["template"]["spec"]
            return next(v for v in pod["volumes"] if v["name"] == "segredos")["projected"]["sources"]

        def molde_do_servico(o):
            segredos(o)[0]["configMap"]["name"] = "com-segredos"
        self.assertEqual(self.mexer(molde_do_servico), [f"{NOME}: falta segredo proprio"])

        def mais_um_papel(o):
            segredos(o)[1]["secret"]["items"].append(
                {"key": "KAMBA_SECRET_DB_IDENTITY_PASSWORD", "path": "valores/KAMBA_SECRET_DB_IDENTITY_PASSWORD"}
            )
        self.assertEqual(self.mexer(mais_um_papel), [f"{NOME}: falta o papel da base e o declarado"])

    def test_canario_o_endurecimento_e_a_base(self):
        def com_root(o):
            o["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["securityContext"]["runAsUser"] = 0
        self.assertEqual(self.mexer(com_root), [f"{NOME}: falta um contentor endurecido"])

        def sem_marca(o):
            pod = o["spec"]["jobTemplate"]["spec"]["template"]["spec"]
            pod["volumes"] = [v for v in pod["volumes"] if v["name"] != "base"]
        self.assertEqual(self.mexer(sem_marca), [f"{NOME}: falta espera pela base"])

    def test_canario_a_espera_pela_rede(self):
        """KAM-309: sem a espera, o Pod novo perde a corrida das regras de rede e o *job* sai com 1."""
        def pod(o):
            return o["spec"]["jobTemplate"]["spec"]["template"]["spec"]

        def sem_espera(o):
            del pod(o)["initContainers"]
        self.assertEqual(self.mexer(sem_espera), [f"{NOME}: falta espera pela rede"])

        def espera_como_root(o):
            pod(o)["initContainers"][0]["securityContext"]["runAsUser"] = 0
        self.assertEqual(self.mexer(espera_como_root), [f"{NOME}: falta espera pela rede"])

        def espera_que_nao_espera(o):
            pod(o)["initContainers"][0]["command"] = ["python", "-c", "pass"]
        self.assertEqual(self.mexer(espera_que_nao_espera), [f"{NOME}: falta espera pela rede"])

        def duas_entradas(o):
            pod(o)["initContainers"].append(dict(pod(o)["initContainers"][0], name="outra"))
        self.assertEqual(self.mexer(duas_entradas), [f"{NOME}: falta espera pela rede"])

    def test_cada_cronjob_espera_pela_rede(self):
        for job in jobs.agendados(INVENTARIO):
            pod = o_cronjob_de(OBJECTOS, job.nome)["spec"]["jobTemplate"]["spec"]["template"]["spec"]
            self.assertEqual([c["name"] for c in pod["initContainers"]], ["espera-pela-base"], job.nome)
            self.assertNotIn("image", pod["initContainers"][0], job.nome)

    def test_canario_o_que_o_pod_nao_pode_ter(self):
        """As listas fechadas do Pod e do contentor, como nos Deployment (revisao adversarial)."""
        def pod(o):
            return o["spec"]["jobTemplate"]["spec"]["template"]["spec"]

        def rede_do_no(o):
            pod(o)["hostNetwork"] = True
        self.assertEqual(self.mexer(rede_do_no), [f"{NOME}: falta o Pod so com chaves conferidas"])

        def conta(o):
            pod(o)["serviceAccountName"] = "x"
        self.assertEqual(self.mexer(conta), [f"{NOME}: falta o Pod so com chaves conferidas"])

        def env_from(o):
            pod(o)["containers"][0]["envFrom"] = [{"secretRef": {"name": "com-segredos"}}]
        self.assertEqual(self.mexer(env_from), [f"{NOME}: falta o contentor so com chaves conferidas"])

        def outro_segredo(o):
            pod(o)["volumes"].append({"name": "alheio", "secret": {"secretName": "com-segredos"}})
        self.assertEqual(sorted(self.mexer(outro_segredo)), sorted([
            f"{NOME}: falta volumes so dos tipos conferidos", f"{NOME}: falta nenhum segredo alheio",
        ]))

        def segredo_projectado(o):
            segredos = next(v for v in pod(o)["volumes"] if v["name"] == "segredos")
            segredos["projected"]["sources"].append({"secret": {"name": "com-segredos"}})
        self.assertEqual(sorted(self.mexer(segredo_projectado)), sorted([
            f"{NOME}: falta nenhum segredo alheio", f"{NOME}: falta segredo proprio",
        ]))

        def substituicao(o):
            pod(o)["containers"][0]["args"].append("$(KAMBA_COM_DB_URL)")
        self.assertEqual(self.mexer(substituicao), [f"{NOME}: falta sem $( no comando"])

        def arranque_zero(o):
            o["spec"]["startingDeadlineSeconds"] = 0
        self.assertEqual(self.mexer(arranque_zero), [f"{NOME}: falta prazo de arranque"])

    def test_canario_o_horario(self):
        self.assertEqual(varrer(com(cron="*/7 * * * *")), [f"{NOME}: falta o horario"])
        self.assertIn(f"{NOME}: o `cron` nao tem cinco campos", varrer(com(cron="@hourly")))


class TestAplicarOsJobs(Ensaio):
    def aplicar(self, cluster: Falso) -> tuple[int, str]:
        with mock.patch.object(aplicar, "correr", _com(cluster)), mock.patch.object(aplicar.time, "sleep"):
            return self.correr()

    def test_os_jobs_vao_no_fim_completos(self):
        cluster = Falso()
        codigo, saida = self.aplicar(cluster)
        self.assertEqual(codigo, 0, saida)
        ordem = [f"{o['kind']}/{o['metadata']['name']}" for o in cluster.aplicados]
        agendados = [f"CronJob/{j.nome}" for j in jobs.agendados(INVENTARIO)]
        self.assertEqual([x for x in ordem if x.startswith("CronJob/")], agendados)
        self.assertLess(ordem.index("ConfigMap/base-preparada"), ordem.index(f"CronJob/{NOME}"))
        for nome in (j.nome for j in jobs.agendados(INVENTARIO)):
            self.assertLess(ordem.index(f"ConfigMap/{nome}-segredos"), ordem.index(f"CronJob/{nome}"))
        for cronjob in (o for o in cluster.aplicados if o["kind"] == "CronJob"):
            pod = cronjob["spec"]["jobTemplate"]["spec"]["template"]
            self.assertRegex(pod["spec"]["containers"][0]["image"], r"@sha256:[0-9a-f]{64}$")
            # KAM-309 e KAM-459: a espera corre na imagem do `postgres`, por digest.
            self.assertEqual(
                [c["image"] for c in pod["spec"]["initContainers"]], [SERVICOS["postgres"].imagem], cronjob["metadata"]["name"]
            )
            self.assertEqual(pod["spec"]["dnsConfig"]["nameservers"], ["192.0.2.53"])
            self.assertIn("kamba/resumo", pod["metadata"]["annotations"])

    def test_nenhum_segredo_sai_daqui(self):
        """Os valores vivem no Secret do no (KAM-294): o comando nao o le, e os *jobs* nao trazem nenhum."""
        cluster = Falso()
        self.aplicar(cluster)
        self.assertEqual([o for o in cluster.aplicados if o["kind"] == "Secret"], [])

    def test_cada_job_le_so_as_chaves_do_seu_molde(self):
        classificacao = jobs.classificacao_de(RAIZ, SERVICOS)
        todos = jobs.modelos(SERVICOS)
        for job in jobs.agendados(INVENTARIO):
            _, chaves = jobs.molde(job, todos[job.modelo], classificacao)
            cronjob = o_cronjob_de(OBJECTOS, job.nome)
            segredos = next(
                v for v in cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]["volumes"] if v["name"] == "segredos"
            )
            lidas = [i["key"] for s in segredos["projected"]["sources"] for i in s.get("secret", {}).get("items", [])]
            self.assertEqual(lidas, chaves, job.nome)
        self.assertNotIn("KAMBA_SECRET_DB_MIGRATOR_PASSWORD", [
            i["key"] for v in o_cronjob_de(OBJECTOS, "verificacao-da-auditoria")["spec"]["jobTemplate"]["spec"]
            ["template"]["spec"]["volumes"] for s in v.get("projected", {}).get("sources", [])
            for i in s.get("secret", {}).get("items", [])
        ])


if __name__ == "__main__":
    unittest.main()
