"""A fotografia nova de um produto que ja existe (KAM-614): o que se guarda, e o que nao chega ao cliente."""

from __future__ import annotations

import unittest
import uuid
from datetime import UTC, datetime
from typing import Any
from unittest import mock

from catalogo_apoio import A, VisaoFake, jpeg, montar, resposta

from kamba_core.catalogo.exif import limpar_metadados, tem_metadados
from kamba_core.catalogo.fotografia import MOTIVO_COM_PRECO, MOTIVO_SEM_ARMAZENAMENTO, FotografiaDoProduto, FotoPorConferir, FotoRecusada
from kamba_core.catalogo.imagem import ImagemIlegivel
from kamba_core.catalogo.screening import ResultadoDoScreen
from kamba_core.storage.port import Ctx, ObjectRef

SEM_PRECO = resposta({"nome": "Camisa polo", "categoria": "vestuario"})
SKU = "POLO-1"
COPIA = limpar_metadados(jpeg(b"C1"))


class TestAFotografiaNova(unittest.TestCase):
    def montar(self, texto: str = SEM_PRECO, **extra: Any) -> tuple[FotografiaDoProduto, Any]:
        m = montar(visao=VisaoFake(texto=texto), **extra)
        s = m.servico
        return FotografiaDoProduto(
            storage=s.storage, descodificador=s.descodificador, destinos=s.destinos, visao=s.visao, lexico=s.lexico,
            screening=s.screening, ambiente=s.ambiente, copia_da_foto=lambda _corpo: COPIA,
            agora=lambda: datetime(2026, 12, 31, 23, 0, tzinfo=UTC),
        ), m

    def recusa(self, servico: FotografiaDoProduto, corpo: bytes = b"", erro: type[Exception] = FotoRecusada) -> str:
        with mock.patch.object(servico.storage, "put") as guardar, self.assertRaises(erro) as caso:
            servico.preparar(A, corpo or jpeg(b"P1"), str(uuid.uuid4()), SKU)
        guardar.assert_not_called()
        return caso.exception.motivo  # type: ignore[attr-defined]

    def test_guarda_a_copia_na_chave_do_envio_e_a_mesma_imagem_noutro_envio_tem_outra(self) -> None:
        servico, m = self.montar()
        envios = [str(uuid.uuid4()), str(uuid.uuid4())]
        chaves = [servico.preparar(A, jpeg(b"P1"), envio, SKU) for envio in (*envios, envios[0])]
        self.assertEqual((chaves[2], len(set(chaves))), (chaves[0], 2))
        self.assertRegex(chaves[0], rf"^t/{A}/produto/2026/12/[0-9a-f]{{8}}(-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}$")
        self.assertEqual(b"".join(servico.storage.get(Ctx(A), ObjectRef(key=chaves[0], tamanho=0))), COPIA)
        self.assertEqual((m.repo.por_media(A, "m1"), m.registo.rascunhos), (None, []), "nem ingestao nem produto")

    def test_o_mesmo_envio_nao_se_le_outra_vez_e_o_modelo_ja_nao_o_recusa(self) -> None:
        servico, m = self.montar()
        envio = str(uuid.uuid4())
        chave = servico.preparar(A, jpeg(b"P1"), envio, SKU)
        m.screening.decisao_forcada = ResultadoDoScreen("condicional", ("nao_listada",), "1", 1.0)
        self.assertEqual(servico.preparar(A, jpeg(b"P1"), envio, SKU), chave)
        self.assertEqual((len(m.visao.imagens), len(m.screening.pedidos)), (1, 1))
        # Outra imagem ou outro produto com o mesmo envio conferem-se: o que passou foi aquela, naquele.
        for corpo, sku in ((jpeg(b"P2"), SKU), (jpeg(b"P1"), "POLO-2")):
            with self.assertRaises(FotoRecusada):
                servico.preparar(A, corpo, envio, sku)
        with mock.patch.object(servico.storage, "head", side_effect=OSError("rede")), self.assertRaises(FotoRecusada):
            servico.preparar(A, jpeg(b"P1"), envio, SKU)
        self.assertEqual((len(m.visao.imagens), len(m.screening.pedidos)), (4, 4))

    def test_um_envio_recusado_confere_se_outra_vez(self) -> None:
        servico, m = self.montar()
        m.screening.decisao_forcada = ResultadoDoScreen("condicional", ("classificador",), "1", 0.5)
        envio = str(uuid.uuid4())
        with self.assertRaises(FotoRecusada):
            servico.preparar(A, jpeg(b"P1"), envio, SKU)
        m.screening.decisao_forcada = None
        self.assertIn("/produto/", servico.preparar(A, jpeg(b"P1"), envio, SKU))

    def test_a_categoria_e_a_da_loja_e_a_que_a_visao_escreve_so_vai_nos_textos(self) -> None:
        servico, m = self.montar(resposta({"nome": "Carregador", "categoria": "acessorios de parede"}))
        with mock.patch.object(m.screening, "screen", wraps=m.screening.screen) as screen:
            servico.preparar(A, jpeg(b"P1"), str(uuid.uuid4()), SKU)
        _loja, _envio, declarada, textos = screen.call_args.args
        self.assertEqual((declarada, sorted(textos)), (None, ["Carregador", "acessorios de parede"]))
        servico, _ = self.montar(resposta({"nome": "Garrafa", "categoria": "cerveja"}))
        self.assertEqual(self.recusa(servico), "categoria")

    def test_a_visao_ve_a_copia_que_sai_sem_metadados_e_a_rotacao_nao_se_perde(self) -> None:
        servico, m = self.montar()
        do_dono = jpeg(b"P1", com_metadados=True)
        copiar = mock.Mock(return_value=jpeg(b"C1", com_metadados=True))
        object.__setattr__(servico, "copia_da_foto", copiar)
        chave = servico.preparar(A, do_dono, str(uuid.uuid4()), SKU)
        copiar.assert_called_once_with(do_dono)
        guardada = b"".join(servico.storage.get(Ctx(A), ObjectRef(key=chave, tamanho=0)))
        self.assertEqual((m.visao.imagens, tem_metadados(guardada)), ([guardada], False))

    def test_um_preco_lido_ou_por_ler_nao_chega_ao_cliente(self) -> None:
        for etiqueta in ("12 mil kz", "promocao!!"):
            servico, _ = self.montar(resposta({"nome": "Camisa"}, preco_etiqueta={"valor": etiqueta, "confianca": 0.9}))
            self.assertEqual(self.recusa(servico), MOTIVO_COM_PRECO, etiqueta)

    def test_uma_que_nao_serve_recusa_se_antes_de_se_pagar_a_visao(self) -> None:
        servico, m = self.montar()
        for corpo, motivo in ((b"GIF89a", "formato"), (jpeg(b"BAD"), "ilegivel"), (jpeg(b"BLUR"), "desfocada"),
                              (jpeg(b"FLAT"), "sem_produto"), (jpeg(b"SMALL"), "pequena")):
            self.assertEqual(self.recusa(servico, corpo), motivo)
        object.__setattr__(servico, "copia_da_foto", mock.Mock(side_effect=ImagemIlegivel("pixeis a mais")))
        self.assertEqual(self.recusa(servico), "ilegivel")
        self.assertEqual(m.visao.imagens, [])

    def test_sem_ninguem_que_a_leia_a_mesma_imagem_tenta_se_outra_vez(self) -> None:
        servico, m = self.montar()
        m.visao.falhar = True
        self.assertEqual(self.recusa(servico, erro=FotoPorConferir), "foto_por_ler")
        for texto in ("nao e json", "{}garbage"):
            self.assertEqual(self.recusa(self.montar(texto)[0], erro=FotoPorConferir), "foto_por_ler")

    def test_sem_destino_ou_fora_de_prod_a_imagem_nao_sai(self) -> None:
        servico, m = self.montar(autorizar=False)
        self.assertEqual(self.recusa(servico, erro=FotoPorConferir), "sem_destino")
        ensaio, n = self.montar(ambiente="staging")
        self.assertEqual(self.recusa(ensaio), "so_sinteticas")
        self.assertEqual((m.visao.imagens, n.visao.imagens), ([], []))
        self.assertIn("/produto/", ensaio.preparar(A, jpeg(b"P1"), str(uuid.uuid4()), SKU, sintetica=True))

    def test_o_que_a_loja_nao_pode_vender_nao_entra_pela_imagem(self) -> None:
        servico, m = self.montar(resposta({"nome": "Cerveja Cuca", "categoria": "bebidas"}))
        self.assertEqual(self.recusa(servico), "categoria")
        sujeito = m.screening.pedidos[0][1]
        self.assertEqual(str(uuid.UUID(sujeito)), sujeito, "a decisao e do envio, e nao do sku")
        servico, m = self.montar()
        m.screening.falhar = True
        self.assertEqual(self.recusa(servico, erro=FotoPorConferir), "screening_indisponivel")
        m.screening.falhar = False
        m.screening.decisao_forcada = ResultadoDoScreen("condicional", ("classificador_indisponivel",), "1", 0.0)
        self.assertEqual(self.recusa(servico, erro=FotoPorConferir), "screening_indisponivel")

    def test_a_mesma_duvida_de_um_produto_que_uma_pessoa_aprovou_nao_volta_a_abrir_se(self) -> None:
        servico, m = self.montar()
        aprovada = mock.Mock(side_effect=lambda _loja, sku, regra: (sku, regra) == (SKU, "classificador"))
        object.__setattr__(servico, "aprovada", aprovada)
        m.screening.decisao_forcada = ResultadoDoScreen("condicional", ("moda", "classificador"), "1", 0.5)
        self.assertIn("/produto/", servico.preparar(A, jpeg(b"P1"), str(uuid.uuid4()), SKU))
        aprovada.assert_called_once_with(A, SKU, "classificador")
        m.screening.decisao_forcada = ResultadoDoScreen("condicional", ("alcool",), "1", 1.0)
        self.assertEqual(self.recusa(servico), "categoria", "outra duvida")
        aprovada.side_effect = lambda *_: True
        m.screening.decisao_forcada = ResultadoDoScreen("bloqueada", ("alcool",), "1", 1.0)
        self.assertEqual(self.recusa(servico), "categoria", "uma proibida nunca passa")
        m.screening.decisao_forcada = ResultadoDoScreen("condicional", ("alcool",), "1", 1.0)
        aprovada.side_effect = OSError("base")
        self.assertEqual(self.recusa(servico, erro=FotoPorConferir), "screening_indisponivel")

    def test_o_armazenamento_em_baixo_diz_se_sem_a_chave(self) -> None:
        servico, _ = self.montar()
        with mock.patch.object(servico.storage, "put", side_effect=OSError(f"t/{A}/produto")):
            with self.assertRaises(FotoPorConferir) as caso:
                servico.preparar(A, jpeg(b"P1"), str(uuid.uuid4()), SKU)
        self.assertEqual(str(caso.exception), MOTIVO_SEM_ARMAZENAMENTO)


if __name__ == "__main__":
    unittest.main()
