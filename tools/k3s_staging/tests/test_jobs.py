"""O inventario dos *jobs* contra os pontos de entrada, e os `CronJob` contra o inventario (KAM-280).

Cada coisa que o lint confere tem um canario: mexe-se numa so, e exige-se o achado certo.
"""

from __future__ import annotations

import base64
import copy
import dataclasses
import json
import unittest
from pathlib import Path

from k3s_staging import fonte, jobs, lint
from k3s_staging.tests.test_aplicar import Ensaio, Falso, _com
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


def o_cronjob(objectos) -> dict:
    return next(o for o in objectos[jobs.MANIFESTO.rsplit("/", 1)[1]] if o["metadata"]["name"] == NOME)


class TestOInventario(unittest.TestCase):
    def test_o_versionado_esta_conforme(self):
        self.assertEqual(varrer(), [])

    def test_ha_o_que_conferir(self):
        """Um verde sobre nada nao prova nada: os tres estados estao la."""
        por_estado = {e: [j.nome for j in INVENTARIO if j.estado == e] for e in jobs.ESTADOS}
        self.assertEqual(por_estado["agendado"], [NOME, "retencao-e-purga", "verificacao-da-auditoria"])
        self.assertEqual(por_estado["dentro_de"], ["particoes-dos-meses-seguintes"])
        self.assertEqual(
            set(por_estado["ciclo_proprio"]),
            {"onboarding-lote-ciclos", "offboarding-dados-ciclo", "reindexacao-do-idx", "reconciliador-de-eventos"},
        )
        self.assertGreaterEqual(len(por_estado["por_agendar"]), 15)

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
        self.assertIn(f"{NOME}: `KAMBA_COM_IDENTITY_DB_URL` e uma credencial da base sem papel conhecido", achados)

    def test_canario_uma_variavel_que_o_cofre_nao_tem(self):
        nova = INVENTARIO[0].ambiente | {"Y": "${KAMBA_NUNCA_VISTA:?nova}"}
        self.assertEqual(
            varrer(com(ambiente=nova)),
            [f"{NOME}: `KAMBA_NUNCA_VISTA` nao esta no compose de staging (o cofre nao a tem)"],
        )

    def test_canario_as_redes(self):
        self.assertEqual(varrer(com(redes=("data", "ops"))), [f"{NOME}: redes que o modelo nao tem"])

    def test_canario_um_ciclo_proprio_sem_servico(self):
        mexido = [dataclasses.replace(j, servico="nao-existe") if j.estado == "ciclo_proprio" else j for j in INVENTARIO]
        self.assertEqual(len([a for a in varrer(mexido) if "o servico `nao-existe` nao tem manifesto" in a]), 4)

    def test_canario_dentro_de_um_job_que_nao_e_agendado(self):
        mexido = [dataclasses.replace(j, dentro_de="expiracao-das-reservas") if j.estado == "dentro_de" else j
                  for j in INVENTARIO]
        self.assertEqual(varrer(mexido), [
            "particoes-dos-meses-seguintes: `expiracao-das-reservas` nao e um job agendado",
        ])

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
        def do_servico(o):
            pod = o["spec"]["jobTemplate"]["spec"]["template"]["spec"]
            next(v for v in pod["volumes"] if v["name"] == "segredos")["projected"]["sources"][0]["secret"]["name"] = (
                "com-segredos"
            )
        self.assertEqual(self.mexer(do_servico), [f"{NOME}: falta nenhum segredo alheio", f"{NOME}: falta segredo proprio"])

    def test_canario_o_endurecimento_e_a_base(self):
        def com_root(o):
            o["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["securityContext"]["runAsUser"] = 0
        self.assertEqual(self.mexer(com_root), [f"{NOME}: falta um contentor endurecido"])

        def sem_marca(o):
            pod = o["spec"]["jobTemplate"]["spec"]["template"]["spec"]
            pod["volumes"] = [v for v in pod["volumes"] if v["name"] != "base"]
        self.assertEqual(self.mexer(sem_marca), [f"{NOME}: falta espera pela base"])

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
        self.assertEqual(varrer(com(cron="*/5 * * * *")), [f"{NOME}: falta o horario"])
        self.assertIn(f"{NOME}: o `cron` nao tem cinco campos", varrer(com(cron="@hourly")))


class TestAplicarOsJobs(Ensaio):
    def aplicar(self, cluster: Falso, **mudancas) -> tuple[int, str]:
        with mock.patch.object(aplicar, "correr", _com(cluster)), mock.patch.object(aplicar.time, "sleep"):
            return self.correr(env=self.env_file(**mudancas))

    def test_os_jobs_vao_no_fim_completos(self):
        cluster = Falso()
        codigo, saida = self.aplicar(cluster)
        self.assertEqual(codigo, 0, saida)
        ordem = [f"{o['kind']}/{o['metadata']['name']}" for o in cluster.aplicados]
        agendados = [f"CronJob/{j.nome}" for j in jobs.agendados(INVENTARIO)]
        self.assertEqual(ordem[-len(agendados):], agendados)
        self.assertLess(ordem.index("ConfigMap/base-preparada"), ordem.index(f"CronJob/{NOME}"))
        for cronjob in cluster.aplicados[-len(agendados):]:
            imagem = cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["image"]
            self.assertRegex(imagem, r"@sha256:[0-9a-f]{64}$", cronjob["metadata"]["name"])
        cronjob = next(o for o in cluster.aplicados if o["metadata"]["name"] == NOME and o["kind"] == "CronJob")
        pod = cronjob["spec"]["jobTemplate"]["spec"]["template"]
        self.assertRegex(pod["spec"]["containers"][0]["image"], r"@sha256:[0-9a-f]{64}$")
        self.assertEqual(pod["spec"]["dnsConfig"]["nameservers"], ["192.0.2.53"])
        self.assertIn("kamba/resumo", pod["metadata"]["annotations"])

    def test_o_segredo_do_job_so_leva_as_variaveis_dele(self):
        cluster = Falso()
        self.aplicar(cluster)
        segredo = next(o for o in cluster.aplicados if o["metadata"]["name"] == f"{NOME}-segredos")
        texto = base64.b64decode(segredo["data"]["segredos.env"]).decode()
        self.assertEqual({x.split("=")[0] for x in texto.splitlines()}, {"KAMBA_COM_DB_URL", "KAMBA_COM_OPS_DB_URL"})
        fora = json.dumps([o for o in cluster.aplicados if o["kind"] != "Secret"])
        self.assertNotIn("valor-inventado", fora)

    def test_cada_job_leva_so_os_segredos_dele(self):
        cluster = Falso()
        self.aplicar(cluster)
        for job in jobs.agendados(INVENTARIO):
            segredo = next(o for o in cluster.aplicados if o["metadata"]["name"] == f"{job.nome}-segredos")
            texto = base64.b64decode(segredo["data"]["segredos.env"]).decode()
            self.assertEqual(
                {x.split("=")[0] for x in texto.splitlines()}, set(jobs.literais_e_segredos(job)[1]), job.nome,
            )
        auditoria = next(o for o in cluster.aplicados if o["metadata"]["name"] == "verificacao-da-auditoria-segredos")
        self.assertNotIn("MIGRATOR", base64.b64decode(auditoria["data"]["segredos.env"]).decode())

    def test_uma_variavel_do_job_em_falta_recusa_antes_do_cluster(self):
        cluster = Falso()
        codigo, saida = self.aplicar(cluster, KAMBA_PUBLICADOR_DB_URL=None)
        self.assertEqual(codigo, 2, saida)
        self.assertEqual(cluster.pedidos, [])
        self.assertNotIn("valor-inventado", saida)

    def test_a_recusa_e_a_do_job(self):
        """Nenhuma variavel do *job* e so dele, pelo que o ensaio acima recusa pelo servico.

        Este mede a recusa do proprio `textos_dos_jobs`, pelo nome do *job* (revisao adversarial).
        """
        valores = aplicar.ler_valores(RAIZ, self.env_file(KAMBA_PUBLICADOR_DB_URL=None))
        with self.assertRaises(aplicar.Recusado) as recusa:
            aplicar.textos_dos_jobs(RAIZ, valores)
        self.assertTrue(str(recusa.exception).startswith(f"{NOME}: "), str(recusa.exception))
        self.assertIn("KAMBA_PUBLICADOR_DB_URL", str(recusa.exception))
        self.assertNotIn("valor-inventado", str(recusa.exception))


if __name__ == "__main__":
    unittest.main()
