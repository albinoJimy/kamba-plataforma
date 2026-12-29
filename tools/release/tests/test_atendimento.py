"""O atendimento de producao, sem Docker (KAM-590). O que o Chatwoot faz com o Ruby esta no `ensaio_atendimento.py`."""

from __future__ import annotations

import base64
import json
import subprocess
import unittest

from k3s_staging.ambiente import PROD

from release import atendimento

from . import test_prod

TOKEN = "token-de-ensaio-0123456789"
ENDERECO = "https://painel.invalid/app/auth/password/edit?reset_password_token=bilhete"
LOJA = "00000000-0000-4000-8000-000000590001"


class TestAtendimento(test_prod.Ensaio):
    def setUp(self) -> None:
        super().setUp()
        self.pedidos: list[tuple[tuple[str, ...], dict]] = []
        self.token = TOKEN
        self.responde = (0, "{}", "")
        antes = self.cluster.correr

        def correr(*args, entrada=None, tempo=0):
            if args[:2] == ("get", "secret"):
                self.assertEqual(args[2], PROD.segredo)
                return subprocess.CompletedProcess(args, 0, base64.b64encode(self.token.encode()).decode(), "")
            if args[0] == "exec":
                self.pedidos.append((args, json.loads(entrada)))
                return subprocess.CompletedProcess(args, *self.responde)
            return antes(*args, entrada=entrada, tempo=tempo)

        self.cluster.correr = correr

    def test_o_token_vai_pela_entrada_e_nao_se_mostra(self):
        self.responde = (0, 'aviso do Rails\n{"platform_app":"criada","instalacao":"fechada"}\n', "")
        codigo, texto = self.comando("atendimento")
        self.assertEqual(codigo, 0, texto)
        (args, dados), = self.pedidos
        self.assertEqual(dados, {"nome": "kamba-prod", "token": TOKEN})
        self.assertNotIn(TOKEN, " ".join(args) + texto)
        self.assertEqual(args[:3], ("exec", "-i", "deployment/chatwoot"))

    def test_sem_token_no_cluster_recusa_sem_correr_nada(self):
        self.token = ""
        self.recusa_sem_escrever(self.comando("atendimento"), "valores-de-prod")
        self.assertEqual(self.pedidos, [])

    def test_dar_acesso_leva_a_pessoa_pela_entrada_e_da_o_endereco(self):
        self.responde = (0, json.dumps({"acesso": "dado", "endereco": ENDERECO}), "")
        codigo, texto = self.comando("dar-acesso", "--tenant", LOJA, "--email", "ana@exemplo.invalid", "--nome", " Ana ")
        self.assertEqual((codigo, texto.splitlines()[-1]), (0, ENDERECO))
        (args, dados), = self.pedidos
        self.assertEqual(dados, {"tenant": LOJA, "email": "ana@exemplo.invalid", "nome": "Ana", "todas": False})
        self.assertNotIn("ana@", " ".join(args))

    def test_quem_ja_atende_noutra_loja_nao_recebe_endereco(self):
        self.responde = (0, json.dumps({"acesso": "dado"}), "")
        codigo, texto = self.comando("dar-acesso", "--tenant", LOJA, "--email", "ana@exemplo.invalid", "--nome", "Ana")
        self.assertEqual(codigo, 0)
        self.assertIn("Ja atende noutra loja", texto)
        self.assertNotIn("http", texto)

    def test_uma_pessoa_mal_escrita_recusa_sem_correr_nada(self):
        for tenant, email, nome in ((LOJA[:-1], "a@b", "A"), (LOJA, "sem-arroba", "A"), (LOJA, "a@b", " ")):
            with self.subTest(tenant=tenant, email=email, nome=nome):
                self.recusa_sem_escrever(self.comando("dar-acesso", "--tenant", tenant, "--email", email, "--nome", nome), "RECUSADO")
        self.assertEqual(self.pedidos, [])

    def test_uma_recusa_do_chatwoot_diz_o_que_fazer(self):
        for erro, texto in atendimento.ERROS.items():
            with self.subTest(erro):
                self.responde = (0, json.dumps({"erro": erro}), "")
                self.recusa_sem_escrever(self.comando("tirar-acesso", "--tenant", LOJA, "--email", "a@b"), texto)

    def test_uma_falha_diz_so_o_nome_dela(self):
        self.responde = (1, ENDERECO, f"/app/x.rb:1:in `a': Validation failed: {TOKEN} (ActiveRecord::RecordInvalid)")
        codigo, texto = self.comando("dar-acesso", "--tenant", LOJA, "--email", "a@b", "--nome", "A")
        self.assertEqual(codigo, 2)
        self.assertIn("ActiveRecord::RecordInvalid", texto)
        for escondido in (TOKEN, "bilhete"):
            self.assertNotIn(escondido, texto)


if __name__ == "__main__":
    unittest.main()
