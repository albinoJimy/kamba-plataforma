"""A fotografia do produto em `staging` (KAM-362): o guiao sobre o do G2, e o veredicto com um Assistente falso."""

from __future__ import annotations

import base64
import json
import re
import subprocess
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, consulta, conversa, foto_do_produto, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class Falhou(Exception):
    pass


def correr(*, flag: str = "ligada", ja_tem: bool = False, com_grava: bool = True, respostas=("foto", ""), botoes=("art:outro",), tiradas: int = 0):
    """O passo que falhou, ou `None`, e o que se pediu ao armazem e ao COM."""
    mundo = {"foto": "foto" if ja_tem else "", "vez": -1, "pedidos": []}

    def um(instrucao):
        if "q:tiradas" in instrucao:
            return "%d\n" % tiradas
        return mundo["foto"] if "q:foto" in instrucao else respostas[mundo["vez"]]

    def no_pod(onde, _codigo, entrada):
        mundo["pedidos"].append((onde, json.loads(entrada)))
        return mock.Mock(stdout='\n{"chave": "foto"}\n', returncode=0)

    def no_com(rota, **corpo):
        mundo["pedidos"].append((rota, corpo))
        mundo["foto"] = corpo["foto_ref"] if com_grava else ""

    def escrever(_cliente, _texto):
        mundo["vez"] += 1
        return {"id": "r", "texto": "", "opcoes": {i: i for i in botoes}}

    def exigir(passo, ok, _razao, **_):
        if not ok:
            raise Falhou(passo)

    espaco = {"json": json, "Falhou": Falhou, "Cliente": mock.Mock, "TENANT": "t", "SKU": "s", "DESENHO": "ZA==", "NODE_DA_FOTO": "x",
              "AO_FIM": []}
    exec("import datetime\n" + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + foto_do_produto.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
    espaco.update(um=um, no_pod=no_pod, no_com=no_com, escrever=escrever, exigir=exigir, emitir=mock.Mock(),
                  flags_dos_pods=lambda _f: [flag], encomendas=lambda _c: 0)
    try:
        espaco["medir_a_foto"]()
    except Falhou as falha:
        return str(falha), mundo["pedidos"]
    return None, mundo["pedidos"]


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = foto_do_produto.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("        medir_a_foto()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            foto_do_produto.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            foto_do_produto.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_o_desenho_e_um_jpeg(self) -> None:
        self.assertEqual(base64.b64decode(foto_do_produto.DESENHO, validate=True)[:3], b"\xff\xd8\xff")


class TestMedicao(unittest.TestCase):
    def test_certo_passa_e_diz_a_chave_ao_com(self) -> None:
        falhou, pedidos = correr()
        self.assertIsNone(falhou)
        self.assertEqual(pedidos[0], ("onboarding-lote", {"tenant": "t", "jpeg": "ZA==", "tiradas": 0}))
        self.assertEqual((pedidos[1][0], pedidos[1][1]["foto_ref"]), ("/internal/publish-product", "foto"))

    def test_depois_de_o_dono_a_tirar_a_chave_e_outra(self) -> None:
        self.assertEqual(correr(tiradas=2)[1][0][1]["tiradas"], 2)
        chave = re.search(r"const chave = (`.*`);", foto_do_produto.NODE)
        assert chave is not None
        programa = "const o = {tenant: 't', tiradas: 0}; const c = () => %s; const a = c(); o.tiradas = 2; console.log(a + ' ' + c());" % chave[1]
        feito = subprocess.run(["node", "-e", programa], capture_output=True, text=True, check=True, timeout=30)
        fim = "t/t/produto/2026/12/00000000-0000-4000-8000-00000000"
        self.assertEqual(feito.stdout.split(), [fim + "0362", fim + "2362"])

    def test_com_uma_ja_la_nao_grava_outra(self) -> None:
        self.assertEqual(correr(ja_tem=True), (None, []))

    def test_o_que_esta_errado_falha(self) -> None:
        self.assertEqual(correr(flag="")[0], "a flag em cada Pod")
        self.assertEqual(correr(com_grava=False)[0], "a fotografia gravada")
        self.assertEqual(correr(botoes=())[0], "com os botoes")
        self.assertEqual(correr(respostas=("", ""))[0], "a primeira leva a fotografia")
        self.assertEqual(correr(respostas=("foto", "foto"))[0], "a segunda ja nao")


if __name__ == "__main__":
    unittest.main()
