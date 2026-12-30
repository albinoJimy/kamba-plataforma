"""Os textos do codigo por SMS (KAM-573): o guiao corre inteiro contra um `kubectl` falso, e nada sai sem `--a-serio`."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from k3s_staging import aplicar, textos_do_codigo

RAIZ = Path(__file__).resolve().parents[3]


def correr(respostas: list[dict | None], *, hora: float = 12.0, saida: io.StringIO | None = None, **opcoes):
    """O codigo de saida, as linhas ditas e os textos pedidos ao Pod. `respostas`: uma por pedido, `None` e um Pod calado."""
    pedidos: list[str] = []
    relogio = [(hora - 1) * 3600]

    def esperar(segundos: float) -> None:
        relogio[0] += segundos

    def run(comando, **_):
        if "configmap" in comando:
            return SimpleNamespace(returncode=0, stdout="staging", stderr="")
        pedidos.append(json.loads(comando[-1])["texto"])
        lido = respostas[len(pedidos) - 1]
        return SimpleNamespace(returncode=0 if lido else 1, stdout=json.dumps(lido) + "\n" if lido else "", stderr="")

    dito, codigo = saida or io.StringIO(), 0
    with mock.patch("subprocess.run", run), mock.patch("time.sleep", esperar), \
            mock.patch("time.time", lambda: relogio[0]), contextlib.redirect_stdout(dito), \
            contextlib.redirect_stderr(io.StringIO()):
        try:
            exec(textos_do_codigo.guiao("staging", ["k"], **opcoes), {"__name__": "guiao"})  # noqa: S102 - o guiao e nosso
        except SystemExit as fim:
            codigo = int(fim.code or 0)
        except BrokenPipeError:
            codigo = 1
    return codigo, [json.loads(linha) for linha in dito.getvalue().splitlines()], pedidos


PRONTO = {"pronto": True, "motivo": None}


class TestTextos(unittest.TestCase):
    def test_o_primeiro_e_o_que_sai_hoje(self) -> None:
        modelos = (RAIZ / "packages/core-ts/src/sms/modelos.ts").read_text(encoding="utf-8")
        partes = re.search(r'otp_posse_telefone: \{.*?corpo:\s*"([^"]*)" \+\s*"([^"]*)"', modelos, re.S)
        de_hoje = "".join(partes.groups()).replace("{validade_min}", "5")
        self.assertEqual(textos_do_codigo.TEXTOS[0], de_hoje)

    def test_cada_um_cabe_num_sms_e_comeca_por_kamba(self) -> None:
        for texto in textos_do_codigo.TEXTOS:
            cheio = texto.replace("{codigo}", "123456")
            self.assertEqual(texto.count("{codigo}"), 1)
            self.assertTrue(cheio.isascii() and len(cheio) <= 160 and cheio.startswith("KAMBA: "), texto)


class TestGuiao(unittest.TestCase):
    def test_sem_a_serio_confere_e_nao_manda(self) -> None:
        codigo, linhas, pedidos = correr([PRONTO])
        self.assertEqual((codigo, pedidos), (0, [""]))
        self.assertEqual([(x["texto"], x["passo"]) for x in linhas], [(n, "a seco") for n in (1, 2, 3, 4)])

    def test_a_serio_diz_e_manda_um_de_cada(self) -> None:
        codigo, linhas, pedidos = correr([PRONTO] * 5, a_serio=True)
        mandados = [re.sub(r"\d{6}", "{codigo}", p) for p in pedidos]
        self.assertEqual((codigo, mandados), (0, ["", *textos_do_codigo.TEXTOS]))
        self.assertEqual([(x["texto"], x["passo"]) for x in linhas], [(n, p) for n in (1, 2, 3, 4) for p in ("vai sair", "mandado")])
        # O codigo dito e o que saiu, para o casar com o telefone.
        self.assertTrue(all(x["codigo"] in p for x, p in zip(linhas[::2], pedidos[1:], strict=True)))
        self.assertTrue(all(x["aceite"] for x in linhas[1::2]))

    def test_so_manda_os_escolhidos(self) -> None:
        _, linhas, pedidos = correr([PRONTO] * 3, a_serio=True, so="4, 2")
        self.assertEqual(len(pedidos), 3)
        self.assertEqual([x["texto"] for x in linhas[::2]], [4, 2], "pela ordem pedida")
        for pedido in ("", "0", "5", "1,x", "1,1"):
            with self.subTest(pedido=pedido), self.assertRaises(aplicar.Recusado):
                textos_do_codigo.guiao("staging", ["k"], so=pedido)

    def test_para_no_primeiro_por_aceitar_e_nao_repete(self) -> None:
        for resposta, motivo in ((None, "sms_incerto"), ({"pronto": True, "motivo": "sms_sem_saldo"}, "sms_sem_saldo"),
                                 ({"pronto": False, "motivo": None}, "lote_deixou_de_estar_pronto")):
            with self.subTest(motivo=motivo):
                codigo, linhas, pedidos = correr([PRONTO, PRONTO, resposta], a_serio=True)
                self.assertEqual((codigo, len(pedidos)), (1, 3))
                self.assertEqual((linhas[-1]["aceite"], linhas[-1]["motivo"]), (False, motivo))

    def test_nao_manda_fora_de_horas_nem_sem_fornecedor(self) -> None:
        for hora in (7.99, 20):
            self.assertEqual(correr([], hora=hora, a_serio=True)[::2], (2, []))
        # As 19:59: o primeiro ainda sai, e o segundo ja seria as 20 h.
        codigo, _, pedidos = correr([PRONTO] * 5, hora=20 - 1 / 60, a_serio=True)
        self.assertEqual((codigo, len(pedidos)), (2, 2))
        for resposta in (None, {"pronto": False, "motivo": None}):
            self.assertEqual(correr([resposta], a_serio=True)[::2], (2, [""]))

    def test_com_a_ligacao_caida_nao_sai_mais_nenhum(self) -> None:
        class Caida(io.StringIO):
            def write(self, texto: str) -> int:
                if '"texto": 2' in texto:
                    raise BrokenPipeError
                return super().write(texto)

        codigo, _, pedidos = correr([PRONTO] * 5, a_serio=True, saida=Caida())
        self.assertEqual((codigo, len(pedidos)), (1, 2))

    def test_no_pod_so_se_manda_com_texto_e_tudo_pronto(self) -> None:
        """O JavaScript a serio, com o fornecedor e o cofre trocados por falsos."""
        node = shutil.which("node")
        if node is None:
            self.skipTest("sem node")
        imports = re.compile(r'^const (\{.*\}) = await import\("[^"]+"\);$', re.M)
        self.assertEqual(len(imports.findall(textos_do_codigo.NO_LOTE)), 2)
        falsos = """
const { EnvSecretProvider, REF_DESTINOS, chavesNoCofre, fornecedorEscolhido, numerosAutorizados, pedirSms, transporteDeSms } = {
  EnvSecretProvider: class { async get() { return process.env.LISTA; } }, REF_DESTINOS: "d",
  chavesNoCofre: async () => (process.env.CHAVE ? [process.env.CHAVE] : []),
  fornecedorEscolhido: (env) => { if (!env.KAMBA_SMS_PROVIDER) throw new Error("por escolher"); return { url: "u" }; },
  numerosAutorizados: (l) => l.split(","), transporteDeSms: () => null,
  pedirSms: async (o, n, t) => { console.log(JSON.stringify([o.chaves, n, t])); return null; },
};
"""
        programa = falsos + imports.sub("", textos_do_codigo.NO_LOTE)
        bom = {"LISTA": "+244900000483,+244900000484", "CHAVE": "c", "KAMBA_SMS_PROVIDER": "kassala"}
        for muda, texto, pronto, sai in (({}, "ola", True, True), ({}, "", True, False), ({"LISTA": "x"}, "ola", False, False),
                                         ({"CHAVE": ""}, "ola", False, False), ({"KAMBA_SMS_PROVIDER": ""}, "ola", False, False)):
            with self.subTest(muda=muda, texto=texto):
                feito = subprocess.run([node, "--input-type=module", "-e", programa], capture_output=True, text=True, check=True,
                                       env={**os.environ, **bom, **muda, "KAMBA_ENSAIO": json.dumps({"texto": texto})})
                *mandados, fim = [json.loads(linha) for linha in feito.stdout.splitlines()]
                self.assertEqual(fim, {"pronto": pronto, "motivo": None})
                self.assertEqual(mandados, [[["c"], "900000483", texto]] if sai else [])

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            textos_do_codigo.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_o_guiao_nao_leva_nomes_de_segredos_nem_numeros(self) -> None:
        texto = textos_do_codigo.guiao("staging", ["k"])
        lida = json.loads(base64.b64decode(re.search(r'b64decode\("([^"]+)"', texto)[1]))
        self.assertNotRegex(lida["node"], r"KAMBA_SECRET_|console\.log\([^)]*(numero|chaves)[^)=]*\)")


if __name__ == "__main__":
    unittest.main()
