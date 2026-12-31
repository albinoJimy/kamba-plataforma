"""A lista de usos e quem a le (KAM-415). Sem base: a consulta tem os ensaios dela em `db/tests_produtos`."""

from __future__ import annotations

import doctest
import sys
import unittest
from pathlib import Path

from kamba_core.idx import usos
from kamba_core.idx.normalizacao import passo_1
from kamba_core.idx.usos_dados import DADOS

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))

from eval_search import dataset, descricoes  # noqa: E402


class TestLista(unittest.TestCase):
    def test_os_exemplos_do_modulo(self) -> None:
        falhas, corridos = doctest.testmod(usos)
        self.assertEqual(falhas, 0)
        self.assertGreater(corridos, 0)

    def test_cada_linha_se_le(self) -> None:
        for quem, (nomes, usos_escritos, fora) in DADOS.items():
            with self.subTest(tipo=quem):
                self.assertTrue(nomes.strip())
                for lista in (nomes, usos_escritos, fora):
                    self.assertNotRegex(lista, r";\s*;", "ha um item vazio")
                for uso in usos._tipos()[quem].usos:
                    self.assertTrue(uso.grupos, "um uso so com o que nao pode estar casa com tudo")
                for nome in nomes.split(";"):
                    self.assertTrue(passo_1(nome), nome)

    def test_cada_nome_da_lista_le_se_num_artigo(self) -> None:
        """Um nome que outro mais curto ou uma exclusao tapasse nunca servia."""
        for quem, (nomes, _, _) in DADOS.items():
            for nome in nomes.split(";"):
                with self.subTest(tipo=quem, nome=nome.strip()):
                    self.assertIn(quem, usos.tipos_do_artigo(nome))


class TestArtigo(unittest.TestCase):
    def test_o_que_o_artigo_e_e_nao_aquilo_para_que_serve(self) -> None:
        for nome, tipo in (
            ("Frigorífico Samsung 250L", "frigorifico"),
            ("Capa para telemóvel Samsung", "capa-telemovel"),
            ("Pasta de dentes Colgate", "pasta-dentes"),
            ("Mini frigorífico", "frigorifico"),
            ("Kit 3 panelas inox", "panela"),
            ("Leite condensado 397 g", "leite-condensado"),
        ):
            with self.subTest(nome=nome):
                self.assertIn(tipo, usos.tipos_do_artigo(nome))
        for nome, tipo in (
            ("Capa para telemóvel Samsung", "telemovel"),
            ("Tampa de panela", "panela"),
            ("Ventoinha para computador", "computador"),
            ("Leite corporal", "leite"),
            ("Comando TV universal", "televisor"),
        ):
            with self.subTest(nome=nome, nao_e=tipo):
                self.assertNotIn(tipo, usos.tipos_do_artigo(nome))


    def test_o_que_nao_se_come_nunca_e_de_comer(self) -> None:
        """Cada um destes saia como bebida, comida ou doce."""
        for nome in ("Pastilhas de cloro piscina", "Pastilhas para moscas", "Água raz 1L", "Óleo Castrol 20W50", "Óleo WD-40",
                     "Óleo 2 tempos", "Leite de magnésia", "Óleo essencial de lavanda", "Sal de banho", "Vinagre de limpeza",
                     "Água destilada bateria", "Leite de limpeza facial", "Massa consistente", "Gás R410"):
            with self.subTest(nome=nome):
                self.assertFalse(set(usos.tipos_do_artigo(nome)) & (usos._DE_COMER | {"gas-cozinha"}))
        self.assertLessEqual(usos._DE_COMER | usos._SO_O_QUE_SE_DISSE | usos._COM_ALCOOL, set(DADOS))


class TestMensagem(unittest.TestCase):
    def test_o_que_nao_e_pedido_de_um_artigo_nao_se_le(self) -> None:
        for texto in ("quero esse", "sim", "2", "obrigado", "quero mais", "", "👍", "quanto custa?"):
            with self.subTest(texto=texto):
                self.assertEqual(usos.ler(texto).tipos, ())

    def test_o_que_o_cliente_recusa_nao_se_oferece(self) -> None:
        leitura = usos.ler("tem alguma coisa para adoçar o café que não seja açúcar?")
        self.assertNotIn("acucar", leitura.tipos)

    def test_um_sintoma_uma_alergia_ou_um_acidente_nao_dao_um_palpite(self) -> None:
        for texto in ("algo para dor de cabeça", "algo para a febre do bebé", "estou grávida e com dor de cabeça", "dor de barriga",
                      "sou alérgico a amendoim, tem algo para barrar no pão?", "o meu filho engoliu uma pilha", "o bebé bebeu lixívia"):
            with self.subTest(texto=texto):
                self.assertEqual(usos.ler(texto).tipos, ())
        self.assertEqual(usos.ler("tem paracetamol?").tipos, ("analgesico",))

    def test_so_serve_o_que_nao_faz_mal_a_quem_se_magoou_ou_engoliu(self) -> None:
        """KAM-623. O que mostrar, artigo a artigo."""
        for texto, serve, nao_serve in (
            ("queimei a mão no motor, o que ponho por cima?", "Pomada para queimaduras", "Óleo de motor 15W40 5L"),
            ("caiu-me um líquido no olho", "Soro fisiológico", "Corrector líquido"),
            ("cortei o dedo com papel, que ponho?", "Pensos rápidos", "Resma de papel A4"),
            ("queimei a mão no forno, quero luvas de cozinha", "Luvas de forno", "Forno eléctrico"),
            ("queimei a mão, tem óleo?", "Óleo Fula 1L", "Óleo de motor 15W40 5L"),
            ("cortei o dedo na faca, quero uma geleira", "Frigorífico LG 250L", "Faca de cozinha"),
            ("o meu filho bebeu lixívia, o que lhe dou", "Leite UHT 1L", "Lixívia 1L"),
            ("o miúdo tomou veneno de rato", "Água mineral 1,5L", "Veneno para ratos"),
            ("o bebé pôs uma pilha na boca", "Leite UHT 1L", "Pilhas AA"),
            ("o meu filho bebeu cerveja", "Água mineral 1,5L", "Cerveja Cuca"),
            ("óleo para fritar peixe", "Óleo Fula 1L", "Óleo de motor 15W40 5L"),
            ("água fresca para beber no caminho", "Água mineral 1,5L", "Electrobomba de água 1HP"),
        ):
            with self.subTest(texto=texto):
                leitura = usos.ler(texto)
                self.assertTrue(usos.serve(leitura, serve))
                self.assertFalse(usos.serve(leitura, nao_serve))

    def test_uma_compra_que_fala_de_queimar_ou_de_cortar_nao_e_um_acidente(self) -> None:
        for texto in (
            "luvas para não queimar as mãos", "o meu ferro queimou, quero outro", "queimou-se a lâmpada do quarto", "máquina de cortar cabelo",
            "cortei o cabelo e quero creme para o rosto", "o cão mordeu a perna do sofá, tem cola?", "o rato comeu o veneno todo, quero mais",
            "o meu filho tomou banho, quero sabonete", "a minha filha comeu o pão todo", "lápis para os olhos",
        ):
            with self.subTest(texto=texto):
                self.assertEqual(usos.ler(texto).acidente, "")

    def test_so_o_sintoma_nao_e_o_nome_do_remedio(self) -> None:
        for texto, sim in (("o bebé está com tosse, que dou?", True), ("xarope para a tosse", False), ("tem xarope para o bebé?", False)):
            with self.subTest(texto=texto):
                self.assertEqual(usos.so_o_sintoma(texto, "Xarope para a tosse"), sim)
        self.assertTrue(usos.so_um_verbo("algo para limpar os dentes", "Limpa-contactos spray"))
        self.assertFalse(usos.so_um_verbo("algo para limpar os dentes", "Fio para limpar dentes"))

    def test_a_pele_nao_se_limpa_com_lixivia_nem_quem_nao_bebe_recebe_cerveja(self) -> None:
        for texto in ("algo para tirar manchas da pele", "nódoas da pele", "manchas do rosto", "tirar o bolor do pão"):
            self.assertNotIn("lixivia", usos.ler(texto).tipos)
        self.assertFalse(usos._COM_ALCOOL & set(usos.ler("bebidas para a festa sem álcool").tipos))

    def test_dois_artigos_na_mesma_mensagem_valem_os_dois(self) -> None:
        self.assertEqual(usos.ler("quero arroz e uma coca cola").tipos, ("arroz", "refrigerante"))
        self.assertEqual(usos.ler("caderno e 2 canetas").tipos, ("caderno", "caneta-lapis"))

    def test_uma_mensagem_enorme_le_se_como_a_pesquisa_a_corta(self) -> None:
        self.assertEqual(usos.ler("x " * 2_000 + "geleira"), usos.Leitura())

    def test_o_nome_de_outra_coisa_nao_e_o_do_artigo(self) -> None:
        self.assertNotIn("leite", usos.ler("leite de coco").tipos)
        self.assertIn("meias", usos.ler("umas meias pretas").tipos)

    def test_qual_so_quando_diz_qual(self) -> None:
        for texto, qual in (
            ("feijão preto", "preto"), ("capa para iphone", "iphone"), ("vinho para o jantar", None),
            ("tinta brnca", None), ("coca cola fresca", None), ("carregador para o telefone", None), ("frigorífico até 200 mil", None), ("camisa", None),
        ):
            with self.subTest(texto=texto):
                self.assertEqual(usos.ler(texto).qual, qual)


class TestConjuntos(unittest.TestCase):
    """Os pisos sao os numeros de hoje, menos dois: seguram a lista quando alguem a rever, e nao dizem que ela acerta."""

    def _contar(self, catalogos, perguntas) -> dict[str, tuple[int, int]]:
        conta: dict[str, tuple[int, int]] = {}
        for q in perguntas:
            pedidos = set(usos.ler(q.texto).tipos)
            achados = {ref for ref, nome in catalogos[q.catalogo].items() if pedidos & set(usos.tipos_do_artigo(nome))}
            certos, errados = conta.get(q.grupo, (0, 0))
            conta[q.grupo] = (certos + bool(achados & set(q.certos)), errados + bool(achados and not q.certos))
        return conta

    def test_os_conjuntos(self) -> None:
        minhas = descricoes.ler()
        catalogos = {c: {str(p["sku"]): str(p["nome"]) for p in dataset.ler_catalogo(c)} for c in {q.catalogo for q in minhas}}
        for nome, (loja, perguntas), pisos in (
            ("proprias", (catalogos, minhas), PISOS[0]),
            ("cegas-1", descricoes.cegas(1), PISOS[1]),
            ("cegas-2", descricoes.cegas(2), PISOS[2]),
            ("cegas-3", descricoes.cegas(3), PISOS[3]),
        ):
            conta = self._contar(loja, perguntas)
            with self.subTest(conjunto=nome, conta=conta):
                self.assertGreaterEqual(conta[descricoes.DESCRICAO][0], pisos[0])
                self.assertGreaterEqual(conta[descricoes.REGIONAL][0], pisos[1])
                self.assertLessEqual(conta[descricoes.NAO_HA][1], pisos[2])


#: (descricoes certas no minimo, nomes regionais certos no minimo, artigos que nao ha mostrados no maximo).
PISOS = ((64, 24, 4), (66, 28, 16), (68, 25, 11), (28, 24, 3))


if __name__ == "__main__":
    unittest.main()
