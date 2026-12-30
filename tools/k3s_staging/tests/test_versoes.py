"""KAM-610: so se reinicia quem le a chave que mudou, e na duvida reiniciam-se todos."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from k3s_staging import fonte, lint, trocar, valores, versoes
from k3s_staging.ambiente import PROD, STAGING, Ambiente

RAIZ = Path(__file__).resolve().parents[3]
SERVICOS = fonte.ler(RAIZ)
CLASSIFICACAO = valores.Classificacao(RAIZ, SERVICOS, valores.Configuracao(RAIZ))
SEGREDOS = (STAGING.segredo, STAGING.segredo_das_trocas)
GUIAO: dict = {"json": json}
exec(versoes.SUBIR, GUIAO)  # noqa: S102  o mesmo texto que corre no no


def pod(*volumes: dict, **contentor: object) -> list[dict]:
    return [{"spec": {"template": {"spec": {"volumes": list(volumes), "containers": [contentor]}}}}]


def implantacoes(amb: Ambiente = STAGING) -> dict[str, list[dict]]:
    lidos = lint.ler(RAIZ, amb)
    return {n: [o for o in lidos[f"{n}.yaml"] if o["kind"] == "Deployment"] for n in fonte.ler(RAIZ, amb)}


class TestDoServico(unittest.TestCase):
    DADOS = {"versao": "9", "versoes": json.dumps({"de": 9, "chaves": {"A": 3, "B": 9, "C": 5}})}

    def do(self, objectos: list[dict], dados: dict[str, str] | None = None) -> str:
        return versoes.do_servico(self.DADOS if dados is None else dados, objectos, SEGREDOS)

    def test_conta_a_maior_das_que_le_por_ficheiro_e_por_variavel(self):
        ficheiros = {"projected": {"sources": [{"secret": {"name": SEGREDOS[0], "items": [{"key": "A"}, {"key": "C"}]}}]}}
        self.assertEqual(self.do(pod(ficheiros)), "5")
        variavel = [{"valueFrom": {"secretKeyRef": {"name": SEGREDOS[0], "key": "B"}}}]
        self.assertEqual(self.do(pod(ficheiros, env=variavel)), "9")

    def test_quem_leva_o_secret_inteiro_conta_todas(self):
        dados = {"versao": "9", "versoes": json.dumps({"de": 9, "chaves": {"A": 3}})}
        for objectos in (pod({"secret": {"secretName": SEGREDOS[0]}}), pod(envFrom=[{"secretRef": {"name": SEGREDOS[0]}}]),
                         pod({"projected": {"sources": [{"secret": {"name": SEGREDOS[1]}}]}})):
            self.assertEqual(self.do(objectos, dados), "9")

    def test_quem_nao_le_nenhuma_ou_le_outro_secret_nao_conta(self):
        self.assertEqual(self.do(pod({"secret": {"secretName": "outro"}})), "")

    def test_na_duvida_vale_a_do_secret_inteiro(self):
        le_a = pod({"secret": {"secretName": SEGREDOS[0], "items": [{"key": "A"}]}})
        for registo in (None, "{", "[]", json.dumps({"de": 8, "chaves": {"A": 3}}), json.dumps({"de": 9, "chaves": None}),
                        json.dumps({"de": 9, "chaves": {"A": "x"}}), json.dumps({"de": 9, "chaves": {"B": 3}})):
            with self.subTest(registo=registo):
                self.assertEqual(self.do(le_a, {"versao": "9"} | ({"versoes": registo} if registo else {})), "9")

    def test_uma_opcional_que_nunca_existiu_nao_conta_ate_nascer(self):
        le = pod({"projected": {"sources": [
            {"secret": {"name": SEGREDOS[0], "items": [{"key": "A"}]}},
            {"secret": {"name": SEGREDOS[1], "items": [{"key": "A_ANTERIOR"}], "optional": True}}]}})
        self.assertEqual(self.do(le), "3")
        self.assertEqual(self.do(le, {"versao": "10", "versoes": json.dumps({"de": 10, "chaves": {"A": 3, "A_ANTERIOR": 10}})}), "10")


class TestSubir(unittest.TestCase):
    def test_so_a_que_mudou_ganha_numero_e_a_que_nao_tinha_registo_fica_na_do_secret(self):
        feito = GUIAO["subir_as_versoes"]({"versao": "7"}, ["A"], ["A", "B"])
        self.assertEqual((feito["versao"], json.loads(feito["versoes"])), ("8", {"de": 8, "chaves": {"A": 8, "B": 7}}))
        self.assertEqual(GUIAO["subir_as_versoes"](feito, [], ["A", "B"]), feito)

    def test_um_escritor_antigo_que_subiu_o_numero_obriga_a_recomecar(self):
        velho = {"versao": "9", "versoes": json.dumps({"de": 8, "chaves": {"A": 8, "B": 7}})}
        self.assertEqual(json.loads(GUIAO["subir_as_versoes"](velho, [], ["A", "B"])["versoes"])["chaves"], {"A": 9, "B": 9})


class TestMudarOsNomes(unittest.TestCase):
    """Um servidor a fingir, que recusa uma escrita feita sobre uma leitura velha."""

    def setUp(self) -> None:
        self.cm = {"metadata": {"resourceVersion": "1"}, "data": GUIAO["subir_as_versoes"]({}, ["A", "B"], ["A", "B"])}
        self.entretanto: list[str] = []
        self.guiao = {"json": json, "ESPEC": {}, "kubectl": self.kubectl}
        exec(versoes.SUBIR, self.guiao)  # noqa: S102

    def kubectl(self, *args: str, entrada: str | None = None) -> SimpleNamespace:
        if args[0] != "apply":
            lido = json.dumps(self.cm)
            if self.entretanto:
                self.escrever(dict(self.cm["data"], **self.guiao["subir_as_versoes"](self.cm["data"], [self.entretanto.pop()], ["A", "B"])))
            return SimpleNamespace(returncode=0, stdout=lido)
        objecto = json.loads(entrada or "")
        if objecto["metadata"]["resourceVersion"] != self.cm["metadata"]["resourceVersion"]:
            return SimpleNamespace(returncode=1, stdout="")
        self.escrever(objecto["data"])
        return SimpleNamespace(returncode=0, stdout="")

    def escrever(self, dados: dict[str, str]) -> None:
        self.cm = {"metadata": {"resourceVersion": str(int(self.cm["metadata"]["resourceVersion"]) + 1)}, "data": dados}

    def mudar_a(self) -> dict | None:
        return self.guiao["mudar_os_nomes"]("e", "n", lambda d: dict(d, **self.guiao["subir_as_versoes"](d, ["A"], ["A", "B"])))

    def test_dois_comandos_ao_mesmo_tempo_nao_apagam_o_numero_um_do_outro(self):
        self.entretanto = ["B"]
        self.mudar_a()
        self.assertEqual(json.loads(self.cm["data"]["versoes"]), {"de": 3, "chaves": {"A": 3, "B": 2}})

    def test_ao_fim_de_cinco_vezes_desiste(self):
        self.entretanto = ["B"] * 9
        self.assertIsNone(self.mudar_a())


class TestDosManifestos(unittest.TestCase):
    def test_o_que_cada_pod_monta_e_o_que_o_molde_dele_le(self):
        """O `trocar` escolhe quem reinicia pelo molde, e a instalacao pelo Pod: as duas listas tem de ser a mesma."""
        for amb in (STAGING, PROD):
            servicos = fonte.ler(RAIZ, amb)
            classificacao = valores.Classificacao(RAIZ, servicos, valores.Configuracao(RAIZ, amb=amb))
            feitos = implantacoes(amb)
            self.assertTrue(all(feitos.values()), "ha um servico sem Deployment lido: a prova nao provava nada")
            for nome, objectos in feitos.items():
                montadas = {c for s, c, _ in versoes._referencias([o["spec"] for o in objectos])
                            if s in (amb.segredo, amb.segredo_das_trocas)}
                with self.subTest(ambiente=amb.nome, servico=nome):
                    self.assertEqual(montadas, set(valores.molde(servicos[nome], classificacao)[1]) if servicos[nome].com_lancador else set())

    def test_mudar_uma_chave_troca_quem_a_le_e_mais_ninguem(self):
        todas = {c: 7 for c in CLASSIFICACAO.base}
        antes = {"versao": "7", "versoes": json.dumps({"de": 7, "chaves": todas})}
        feitos = implantacoes()
        for chave in ("KAMBA_SECRET_KEK_CONTACT_DEK", "KAMBA_SECRET_HND_INTERNAL_TOKEN", "KAMBA_SECRET_DB_LITELLM_PASSWORD"):
            depois = GUIAO["subir_as_versoes"](antes, [chave], todas)
            mudaram = {n for n, o in feitos.items()
                       if versoes.do_servico(antes, o, SEGREDOS) != versoes.do_servico(depois, o, SEGREDOS)}
            with self.subTest(chave=chave):
                self.assertEqual(mudaram, {n for n, s in SERVICOS.items()
                                           if s.com_lancador and chave in valores.molde(s, CLASSIFICACAO)[1]})
                self.assertEqual("litellm" in mudaram, "LITELLM" in chave)
                self.assertIn(trocar.classificar(chave, CLASSIFICACAO, SERVICOS)["servicos"][0], mudaram)


if __name__ == "__main__":
    unittest.main()
