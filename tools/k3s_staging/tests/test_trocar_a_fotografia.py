"""O dono troca a fotografia em `staging` (KAM-614): o guiao sobre o do G2, e o veredicto com um AGR e um COM falsos."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import re
import unittest
import uuid
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, carrinho, chave_da_loja, consulta, conversa, foto_do_produto, jornada, stock, trocar_a_fotografia

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
RAIZ = Path(__file__).resolve().parents[3]


class Falhou(Exception):
    pass


def correr(*, flag: str = "ligada", no_painel: str = "ligada", estranha: str = "so_sinteticas", confere: bool = True,
           mesma_chave: bool = True, rele: bool = False, troca: bool = True, o_cliente_ve: bool = True, apaga: bool = True,
           chave: dict | None = None, linha: int = 0, senhas: list | None = None) -> str | None:
    """O passo que falhou, ou `None`."""
    mundo = {"foto": "antiga", "tiradas": 0, "lidas": 4}

    def um(instrucao):
        if "q:tiradas" in instrucao:
            return "%d\n" % mundo["tiradas"]
        if "q:leituras" in instrucao:
            return "%d\n" % mundo["lidas"]
        if "q:por_apagar" in instrucao:
            return "0" if apaga else "1"
        return mundo["foto"] if "q:foto" in instrucao or o_cliente_ve else "antiga"

    def no_pod(_onde, _codigo, entrada):
        pedido = json.loads(entrada)
        if pedido["jpeg"] != foto_do_produto.DESENHO:
            r = {"tipo": "recusada", "motivo": estranha}
        else:
            mundo["lidas"] += 1 if rele or mundo["lidas"] == 4 else 0
            r = {"tipo": "guardada", "fotoRef": "t/" + (pedido["envio"] if mesma_chave else str(uuid.uuid4()))} if confere else {"tipo": "ocupado"}
        return mock.Mock(stdout="\n" + json.dumps({"flag": no_painel, **r}) + "\n", returncode=0)

    def no_com(_rota, **corpo):
        if troca and mundo["foto"] != corpo["foto_ref"]:
            mundo.update(foto=corpo["foto_ref"], tiradas=mundo["tiradas"] + 1)
        return {"posta": True}

    def kubectl(*args, entrada=None, tempo=60):
        if "secret" in args:
            return mock.Mock(returncode=0, stdout=json.dumps({"data": {"KAMBA_SECRET_DB_BATCH_PASSWORD": base64.b64encode(b"s3nha").decode()}}))
        if "deployment/litellm" in args:
            return mock.Mock(returncode=0, stdout=json.dumps(chave or {"chaves": 1, "modelos": ["kamba-vision"], "resto_igual": True}))
        assert "s3nha" not in " ".join(args)
        (senhas if senhas is not None else []).append(entrada)
        return mock.Mock(returncode=linha, stdout='{"outcome": "destino_de_validacao_ja_estava"}', stderr="")

    def emitir(passo, ok, **_):
        if not ok:
            raise Falhou(passo)

    espaco = {"json": json, "base64": base64, "Falhou": Falhou, "Cliente": mock.Mock, "TENANT": "t", "SKU": "s",
              "re": re, "time": mock.Mock(), "ESPACO": "e", "ESPEC": {"lancador": []}, "SEGREDO": "v", "A_LINHA": "",
              "DESENHO": foto_do_produto.DESENHO, "NODE_DA_FOTO": "x", "NODE_DA_TROCA": "y", "AO_FIM": []}
    exec("import datetime\n" + chave_da_loja.MEDICAO + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + foto_do_produto.MEDICAO  # noqa: S102 - o guiao e nosso
         + trocar_a_fotografia.MEDICAO, espaco)
    espaco.update(kubectl=kubectl, um=um, no_pod=no_pod, no_com=no_com, emitir=emitir, flags_dos_pods=lambda _f: [flag],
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
            ({"chave": {"chaves": 0}}, "a chave da loja chama o kamba-vision"),
            ({"chave": {"chaves": 1, "modelos": ["kamba-vision"], "resto_igual": False}}, "a chave da loja chama o kamba-vision"),
            ({"linha": 1}, "a linha da visao"),
            ({"no_painel": ""}, "a flag no painel"),
            ({"estranha": "formato"}, "uma que nao e de ensaio recusa-se"),
            ({"confere": False}, "a nova confere-se"),
            ({"mesma_chave": False}, "o mesmo envio outra vez"),
            ({"rele": True}, "o mesmo envio outra vez"),
            ({"troca": False}, "a nova confere-se, no produto"),
            ({"o_cliente_ve": False}, "o cliente ve a nova"),
            ({"apaga": False}, "o ficheiro anterior apaga-se"),
        ):
            self.assertEqual(correr(**defeito), passo)

    def test_a_chave_so_ganha_a_visao_e_a_senha_vai_pela_entrada(self) -> None:
        senhas: list = []
        self.assertIsNone(correr(senhas=senhas))
        self.assertEqual(senhas, ["s3nha\n"])
        chaves = [{"key_alias": "tenant-t", "token": "h", "models": ["kamba-chat"], "max_budget": 3, "metadata": {"tenant_id": "t"}},
                  {"key_alias": "tenant-outra", "token": "o", "models": ["kamba-chat"]}]
        pedidos = []

        def abrir(pedido, timeout):
            if pedido.data:
                corpo = json.loads(pedido.data)
                pedidos.append(corpo)
                chaves[0] = {**chaves[0], "models": corpo["models"]}
            return io.BytesIO(json.dumps({"keys": chaves, "total_count": 2}).encode())

        for _ in range(2):
            saida = io.StringIO()
            with mock.patch("urllib.request.urlopen", abrir), mock.patch.dict("os.environ", {"KAMBA_SECRET_LITELLM_MASTER_KEY": "m"}), \
                    mock.patch("sys.stdin", io.StringIO("tenant-t\nkamba-vision\n")), contextlib.redirect_stdout(saida):
                exec(compile(chave_da_loja.NA_CHAVE, "<na-chave>", "exec"), {})  # noqa: S102 - o guiao e nosso
            self.assertEqual(json.loads(saida.getvalue()), {"chaves": 1, "modelos": ["kamba-chat", "kamba-vision"], "resto_igual": True})
        self.assertEqual(pedidos, [{"key": "h", "models": ["kamba-chat", "kamba-vision"]}])


if __name__ == "__main__":
    unittest.main()
