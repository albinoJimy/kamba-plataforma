"""Os lembretes em `staging` (KAM-438): o guiao sobre o do G2, o veredicto e a reposicao, com um no falso."""

from __future__ import annotations

import argparse
import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, lembretes

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = lembretes.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_lembretes()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                lembretes.guiao("staging", ["k"], CONFIGURACAO)

    def test_o_contacto_do_telefone_e_um_uuid_e_vai_no_guiao(self) -> None:
        a = argparse.ArgumentParser(exit_on_error=False)
        lembretes.argumentos(a)
        base = ["--ambiente", "staging", "--ssh", "x", "--chave", "y"]
        ident = "56d89ecc-7fc8-41e6-87b6-c0a3db1873da"
        for resto, visto in (([], False), (["--telefone"], True), (["--telefone", ident], ident)):
            self.assertEqual(a.parse_args(base + resto).telefone, visto)
        self.assertIn(f"TELEFONE = {ident!r}\n", lembretes.guiao("staging", ["k"], CONFIGURACAO, ident))
        with self.assertRaises(argparse.ArgumentError):
            a.parse_args([*base, "--telefone", "x'; DROP"])

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            lembretes.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: um COM que marca e cancela, um *job* que escreve, e um consumidor que envia (ou nao)."""

    def __init__(self, *, promete=True, cancela=True, troca=True, job=True, envios=1) -> None:
        self.promete, self.cancela, self.troca, self.job, self.envios = promete, cancela, troca, job, envios
        self.lembretes: dict[str, list[str]] = {}
        self.pod, self.desfeito, self.emitidos = "pod/com-1", False, {}

    def kubectl(self, *args, **_):
        saida = ""
        if "exec" in args:
            p = json.loads(args[-1])
            marcacao = "m-" + p["id"]
            if p["operacao"] == "confirmar":
                self.lembretes[marcacao] = ["pendente", ""]
            elif self.cancela:
                self.lembretes[p["id"]] = ["cancelado", ""]
            valor = {"marcacao": {"bookingId": marcacao}, "lembrete": self.promete}
            saida = json.dumps({"tipo": "ok", "valor": valor})
        elif "delete" in args and self.troca:
            self.pod = "pod/com-2"
        return mock.Mock(stdout=saida, returncode=0)

    def sql(self, texto: str):
        if "q:lembrete*" in texto:
            return [self.lembretes[m] for m in self.lembretes if f"'{m}'" in texto]
        if "q:chegou-a-hora" in texto and self.job:
            self.lembretes = {m: ["emitido", ""] if e[0] == "pendente" else e for m, e in self.lembretes.items()}
        if "q:enviado" in texto:
            return [[str(i), "failed", "131026"] for i in range(self.envios)]
        if "q:desfazer" in texto:
            self.desfeito = True
        return []

    def correr(self) -> bool:
        ids = iter("abcdef")
        espaco = {"TELEFONE": False, "json": json, "base64": base64, "time": time, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": "x", "Falhou": Falhou, "Cliente": lambda: mock.Mock(contacto="c"), "kubectl": self.kubectl,
                  "sql": self.sql, "um": lambda _t: next(ids), "pods_de": lambda _d: [self.pod],
                  "esperar": lambda condicao, *_: condicao(), "PRAZO": 60, "FINAIS": ("recusado_pelo_destino",),
                  "de": lambda _l: "recusado_pelo_destino",
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + lembretes.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_os_lembretes"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_repoe(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual(len(no.emitidos), 7)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertTrue(no.desfeito)

    def test_cada_defeito_reprova_e_repoe_na_mesma(self) -> None:
        for passo, no in (("marcar deixa o lembrete e promete o aviso", No(promete=False)),
                          ("cancelar tira o lembrete", No(cancela=False)), ("o reinicio do COM", No(troca=False)),
                          ("o job escreve-o sozinho", No(job=False)), ("chega a Meta uma vez", No(envios=0)),
                          ("chega a Meta uma vez", No(envios=2))):
            with self.subTest(passo):
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo])
                self.assertTrue(no.desfeito)


if __name__ == "__main__":
    unittest.main()
