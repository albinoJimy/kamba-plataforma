"""O dono troca a fotografia em `staging` (KAM-614): o guiao sobre o do G2, e o veredicto com um AGR e um COM falsos."""

from __future__ import annotations

import base64
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, carrinho, consulta, conversa, foto_do_produto, jornada, stock, trocar_a_fotografia

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
RAIZ = Path(__file__).resolve().parents[3]


class Falhou(Exception):
    pass


def correr(*, flag: str = "ligada", no_painel: str = "ligada", estranha: str = "so_sinteticas", confere: bool = True,
           chave_do_envio: bool = True, troca: bool = True, o_cliente_ve: bool = True, apaga: bool = True) -> str | None:
    """O passo que falhou, ou `None`."""
    mundo = {"foto": "antiga", "tiradas": 0}

    def um(instrucao):
        if "q:tiradas" in instrucao:
            return "%d\n" % mundo["tiradas"]
        if "q:por_apagar" in instrucao:
            return "0" if apaga else "1"
        return mundo["foto"] if "q:foto" in instrucao or o_cliente_ve else "antiga"

    def no_pod(_onde, _codigo, entrada):
        pedido = json.loads(entrada)
        if pedido["jpeg"] != foto_do_produto.DESENHO:
            r = {"tipo": "recusada", "motivo": estranha}
        else:
            r = {"tipo": "guardada", "fotoRef": "t/" + (pedido["envio"] if chave_do_envio else "x")} if confere else {"tipo": "ocupado"}
        return mock.Mock(stdout="\n" + json.dumps({"flag": no_painel, **r}) + "\n", returncode=0)

    def no_com(_rota, **corpo):
        if troca and mundo["foto"] != corpo["foto_ref"]:
            mundo.update(foto=corpo["foto_ref"], tiradas=mundo["tiradas"] + 1)
        return {"posta": True}

    def exigir(passo, ok, _razao, **_):
        if not ok:
            raise Falhou(passo)

    espaco = {"json": json, "base64": base64, "Falhou": Falhou, "Cliente": mock.Mock, "TENANT": "t", "SKU": "s",
              "DESENHO": foto_do_produto.DESENHO, "NODE_DA_FOTO": "x", "NODE_DA_TROCA": "y", "AO_FIM": []}
    exec("import datetime\n" + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + foto_do_produto.MEDICAO  # noqa: S102 - o guiao e nosso
         + trocar_a_fotografia.MEDICAO, espaco)
    espaco.update(um=um, no_pod=no_pod, no_com=no_com, exigir=exigir, emitir=mock.Mock(), flags_dos_pods=lambda _f: [flag],
                  escrever=lambda *_: {"id": "r", "texto": "", "opcoes": {"art:x": "art:x"}}, esperar=lambda c, _s: c())
    try:
        espaco["trocar"]()
    except Falhou as falha:
        return str(falha)
    return None


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = trocar_a_fotografia.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "<guiao>", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("        trocar()\n", texto)
        self.assertIn("import base64", texto)

    def test_um_g2_mudado_recusa_e_so_corre_em_staging(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            trocar_a_fotografia.guiao("staging", ["k"], CONFIGURACAO)
        with self.assertRaises(aplicar.Recusado):
            trocar_a_fotografia.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_o_que_o_node_le_existe_no_painel(self) -> None:
        servidor = (RAIZ / "services/onboarding-web/src/server.ts").read_text(encoding="utf-8")
        self.assertIn('"KAMBA_AGR_URL"', servidor)
        fonte = (RAIZ / "services/onboarding-web/src/painel/fotografia.ts").read_text(encoding="utf-8")
        self.assertRegex(fonte, r"guardar\(tenantId: string, sku: string, imagem: Uint8Array, envio: string\)")
        self.assertTrue(re.search(r"export function fotografiaPeloAgr\(\{ agr, credencial, buscar = fetch \}", fonte))


class TestMedicao(unittest.TestCase):
    def test_certo_passa_e_cada_defeito_para_no_seu_passo(self) -> None:
        self.assertIsNone(correr())
        for defeito, passo in (
            ({"flag": ""}, "a flag em cada Pod"),
            ({"no_painel": ""}, "a flag no painel"),
            ({"estranha": "formato"}, "uma que nao e de ensaio recusa-se"),
            ({"confere": False}, "a nova confere-se"),
            ({"chave_do_envio": False}, "a nova confere-se"),
            ({"troca": False}, "a nova confere-se, no produto"),
            ({"o_cliente_ve": False}, "o cliente ve a nova"),
            ({"apaga": False}, "o ficheiro anterior apaga-se"),
        ):
            self.assertEqual(correr(**defeito), passo)


if __name__ == "__main__":
    unittest.main()
