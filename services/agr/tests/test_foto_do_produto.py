"""KAM-362: a fotografia do produto, de quando o dono publica ate a mensagem que o cliente recebe."""

from __future__ import annotations

import io
import unittest
from typing import Any
from unittest import mock

from PIL import Image

from kamba_agr.catalogo.descodificador import LADO_DA_COPIA, copia_para_o_cliente
from kamba_agr.foto_do_produto import SQL_FOTO, FotosDoProduto
from kamba_agr.saida import MAXIMO_DO_TEXTO_COM_BOTOES
from kamba_agr.verticais.dono import catalogo as conversa_do_dono
from kamba_agr.verticais.vendedor.fakes import Produto
from kamba_agr.verticais.vendedor.foto import foto_que_cabe, viu_a_foto
from kamba_core.catalogo.imagem import ImagemIlegivel
from test_catalogo_dono import Mundo, _ate_ao_rascunho, _apoio, jpeg
from test_escolhas import Conversa
from test_ficha_do_produto import COMPRAR, DETALHES, FICHA, SEM_STOCK, Fichas
from test_tls import TENANT

resposta = _apoio.resposta
CAMISA = {"nome": "Camisa polo", "categoria": "vestuario", "cor": "azul", "variantes": ["M"]}
FOTO = f"t/{TENANT}/produto/2026/12/0b1c2d3e-4f50-4617-8a9b-0c1d2e3f4a5b"
OUTRA = FOTO[:-1] + "c"
POLO = Produto("cat-polo1", "Camisa Polo", "fixo", 1_000_000, 4, media_ref=FOTO)


class Fotos:
    """A oferta viva de duplo: a fotografia de cada `sku`, e as leituras."""

    def __init__(self, ref: str | None = FOTO, *, falha: bool = False) -> None:
        self.ref, self.falha, self.lidas = ref, falha, []

    def ler(self, *, tenant_id: str, sku: str) -> str | None:
        self.lidas.append((tenant_id, sku))
        if self.falha:
            raise RuntimeError("base em baixo")
        return self.ref


def conversa(fotos: Any, *catalogo: Produto, **extra: Any) -> Conversa:
    extra.setdefault("fichas", Fichas(*FICHA))
    return Conversa(*(catalogo or (POLO, SEM_STOCK)), fotos=fotos, **extra)


class TestQuandoSai(unittest.TestCase):
    def test_o_artigo_que_se_mostra_leva_a_com_os_botoes_e_o_mesmo_texto(self) -> None:
        com, sem = conversa(Fotos()), conversa(None)
        for c in (com, sem):
            c.turno("quanto custa a camisa polo?")
        self.assertEqual((com.saida.medias, sem.saida.medias), ([FOTO], [None]))
        self.assertEqual((com.texto, com.ids), (sem.texto, sem.ids))
        self.assertIn(COMPRAR, com.ids)

    def test_a_da_pesquisa_basta_e_so_se_le_a_de_quem_a_nao_traz(self) -> None:
        fotos = Fotos()
        conversa(fotos).turno("quanto custa a camisa polo?")
        self.assertEqual(fotos.lidas, [])

    def test_escolhida_na_lista_le_se_e_a_lista_nao_leva_nenhuma(self) -> None:
        fotos = Fotos(OUTRA)
        c = conversa(fotos)
        c.turno("tem roupa?")
        self.assertEqual((c.saida.medias, fotos.lidas), ([None], []))
        c.toca(f"opt:{POLO.sku}")
        self.assertEqual(c.saida.medias[-1], OUTRA)
        self.assertEqual([sku for _, sku in fotos.lidas], [POLO.sku])

    def test_nao_se_repete_nas_mensagens_seguintes_sobre_o_mesmo_artigo(self) -> None:
        c = conversa(Fotos())
        c.turno("quanto custa a camisa polo?")
        c.toca(DETALHES)
        c.turno("quanto custa a camisa polo?")
        c.toca(COMPRAR)
        self.assertEqual(c.saida.medias, [FOTO, None, None, None])

    def test_nem_a_de_um_preco_sob_consulta_nem_a_de_quem_volta_ao_artigo_anterior(self) -> None:
        sofa = Produto("cat-sofa1", "Sofa Cinza", "sob_consulta", None, 4, media_ref=OUTRA)
        c = conversa(Fotos(), POLO, sofa)
        for texto in ("quanto custa o sofa cinza?", "quanto custa o sofa cinza?", "quanto custa a camisa polo?",
                      "quanto custa o sofa cinza?"):
            c.turno(texto)
        self.assertEqual(c.saida.medias, [OUTRA, None, FOTO, None])

    def test_lembra_se_de_dez_artigos_pelo_prazo_do_carrinho(self) -> None:
        deps = mock.Mock(relogio=lambda: 5_000.0, ttl_do_carrinho_s=1_000)
        antes = {"velho": 3_000.0, **{f"s{i}": 4_500.0 + i for i in range(10)}}
        estado = {"ofertas": ({"sku": "novo", "media_ref": FOTO},), "fotos_vistas": antes}
        vistas = viu_a_foto(deps, estado, FOTO)["fotos_vistas"]
        self.assertEqual(list(vistas), [*(f"s{i}" for i in range(1, 10)), "novo"])
        for ref in (None, OUTRA):
            self.assertEqual(viu_a_foto(deps, estado, ref), {})

    def test_uma_leitura_que_falha_ou_sem_fotografia_so_tira_a_imagem(self) -> None:
        for fotos in (Fotos(falha=True), Fotos(None), Fotos("https://exemplo.invalid/x.jpg"),
                      Fotos(FOTO.replace("/produto/", "/catalogo/"))):
            with self.subTest(ref=fotos.ref, falha=fotos.falha):
                c = conversa(fotos)
                c.turno("tem roupa?")
                c.toca(f"opt:{POLO.sku}")
                self.assertIsNone(c.saida.medias[-1])
                self.assertIn(COMPRAR, c.ids)

    def test_com_a_loja_em_baixo_nao_ha_artigo_para_mostrar(self) -> None:
        c = conversa(Fotos())
        c.backend.avarias["get_price_stock"] = ["UPSTREAM_DOWN"] * 5
        c.turno("quanto custa a camisa polo?")
        self.assertEqual(c.saida.medias, [None])


class TestSeCabe(unittest.TestCase):
    ESTADO = {"tenant_id": TENANT}

    def _cabe(self, texto: str = "x", *, ref: str | None = FOTO, botoes: Any = ("art:outro",), lista: Any = (), **estado: Any):
        deps = mock.Mock(fotos=Fotos())
        return foto_que_cabe(deps, {**self.ESTADO, **estado}, ref, texto, botoes=botoes, lista=lista)

    def test_so_a_que_a_mensagem_aceita(self) -> None:
        cheio = "x" * MAXIMO_DO_TEXTO_COM_BOTOES
        self.assertEqual(self._cabe(cheio), FOTO)
        self.assertIsNone(self._cabe(cheio + "x"), "com botoes o texto nao cabia, e passa a lista sem imagem")
        self.assertEqual(self._cabe(cheio + "x", botoes=()), FOTO)
        self.assertIsNone(self._cabe(lista=({"id": "a", "titulo": "A"},), botoes=()))
        self.assertIsNone(self._cabe(ref=None))

    def test_a_de_outra_loja_larga_se_sem_calar_a_resposta(self) -> None:
        self.assertIsNone(self._cabe(ref=FOTO.replace(TENANT, "9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b")))

    def test_o_que_uma_pessoa_aprovou_sai_como_ela_o_viu(self) -> None:
        self.assertIsNone(self._cabe(concierge={"decisao": "aprovado"}))


class TestAPublicacao(unittest.TestCase):
    def _mundo(self, visao: str = resposta(CAMISA)) -> tuple[Mundo, Any]:
        m = Mundo(medias={"m1": jpeg(b"P1")})
        m.visao.texto = visao
        self.addCleanup(m.fechar)
        object.__setattr__(m.portas, "copia_da_foto", lambda corpo: b"\xff\xd8\xffcopia")
        ingestao = m.invocar("create_product_draft", {"media_id": "m1"}).data["ingestao"]
        return m, ingestao

    def test_o_dono_sabe_antes_de_confirmar_se_a_foto_se_vai_ver(self) -> None:
        com_etiqueta = resposta(CAMISA, preco_etiqueta={"valor": "12 mil kz", "confianca": 0.9})
        for visao, frase in (
            (resposta(CAMISA), conversa_do_dono.MSG_FOTO_AO_CLIENTE),
            (com_etiqueta, conversa_do_dono.MSG_FOTO_COM_PRECO),
            ("nao e json", conversa_do_dono.MSG_FOTO_POR_LER),
        ):
            with self.subTest(frase=frase):
                m, ingestao = self._mundo(visao)
                if frase == conversa_do_dono.MSG_FOTO_POR_LER:
                    for campo, valor in CAMISA.items():
                        dito = {campo: "M" if campo == "variantes" else valor}
                        m.invocar("create_product_draft", {"ingestao": ingestao, "respostas": dito})
                texto = conversa_do_dono._resposta_da_ingestao(_ate_ao_rascunho(m, ingestao).data)["draft"]["texto"]
                self.assertIn(frase, texto)

    def test_uma_ingestao_anterior_a_marca_nao_promete_a_foto(self) -> None:
        m, ingestao = self._mundo()
        with mock.patch("kamba_agr.tls.catalogo_tools.SUGESTAO", "nao_ha"), mock.patch(
            "kamba_agr.tls.catalogo_tools.foto_vai_ao_cliente", return_value=False
        ):
            self.assertEqual(_ate_ao_rascunho(m, ingestao).data["foto_ao_cliente"], "por_ler")

    def test_com_a_capacidade_desligada_o_resumo_e_o_de_sempre(self) -> None:
        m, ingestao = self._mundo()
        object.__setattr__(m.portas, "copia_da_foto", None)
        self.assertNotIn("foto_ao_cliente", _ate_ao_rascunho(m, ingestao).data)


class TestACopia(unittest.TestCase):
    def _bytes(self, imagem: Image.Image, formato: str, **extra: Any) -> bytes:
        saida = io.BytesIO()
        imagem.save(saida, formato, **extra)
        return saida.getvalue()

    def test_e_um_jpeg_novo_mais_pequeno_e_sem_metadados(self) -> None:
        exif = Image.Exif()
        exif[0x0112], exif[0x010E] = 6, "casa do dono"
        original = self._bytes(Image.new("RGB", (2400, 1200), "red"), "JPEG", exif=exif, comment=b"segredo")
        copia = copia_para_o_cliente(original)
        with Image.open(io.BytesIO(copia)) as lida:
            self.assertEqual(lida.format, "JPEG")
            # A rotacao da camara aplica-se antes de se perder: deitada passa a de pe.
            self.assertEqual(lida.size, (LADO_DA_COPIA // 2, LADO_DA_COPIA))
            self.assertEqual(dict(lida.getexif()), {})
        self.assertNotIn(b"casa do dono", copia)
        self.assertNotIn(b"segredo", copia)

    def test_uma_pequena_nao_cresce_e_o_transparente_fica_branco(self) -> None:
        copia = copia_para_o_cliente(self._bytes(Image.new("RGBA", (40, 30), (0, 0, 0, 0)), "PNG"))
        with Image.open(io.BytesIO(copia)) as lida:
            self.assertEqual((lida.size, lida.getpixel((5, 5))), ((40, 30), (255, 255, 255)))

    def test_um_png_enorme_recusa_se_sem_o_descodificar(self) -> None:
        enorme = self._bytes(Image.new("L", (5_001, 5_000)), "PNG")
        with mock.patch.object(Image.Image, "thumbnail") as reduzir, self.assertRaises(ImagemIlegivel):
            copia_para_o_cliente(enorme)
        reduzir.assert_not_called()

    def test_uma_paleta_com_transparencia_reduz_se_sem_perder_a_cor(self) -> None:
        origem = Image.new("P", (1600, 800), 1)
        origem.putpalette([255, 0, 0, 0, 0, 255])
        copia = copia_para_o_cliente(self._bytes(origem, "PNG", transparency=0))
        with Image.open(io.BytesIO(copia)) as lida:
            self.assertEqual(lida.size, (LADO_DA_COPIA, LADO_DA_COPIA // 2))
            self.assertGreater(lida.getpixel((5, 5))[2], 200)

    def test_o_que_nao_e_imagem_levanta(self) -> None:
        for corpo in (b"", b"nada", self._bytes(Image.new("RGB", (900, 900)), "JPEG")[:200]):
            with self.assertRaises(ImagemIlegivel):
                copia_para_o_cliente(corpo)


class TestALeitura(unittest.TestCase):
    def test_le_no_tenant_e_fecha_a_ligacao(self) -> None:
        for linha, esperado in ((None, None), ((None,), None), ((FOTO,), FOTO)):
            ligacao, cursor = mock.Mock(), mock.Mock()
            cursor.fetchone.return_value = linha
            with mock.patch("kamba_agr.foto_do_produto.tenant_guard.tx") as tx:
                tx.return_value.__enter__.return_value = cursor
                lida = FotosDoProduto(lambda: ligacao).ler(tenant_id=TENANT, sku="S")  # noqa: B023
            self.assertEqual(lida, esperado)
            tx.assert_called_once_with(ligacao, TENANT)
            cursor.execute.assert_called_once_with(SQL_FOTO, (TENANT, "S"))
            ligacao.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
