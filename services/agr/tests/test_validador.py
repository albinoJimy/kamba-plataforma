"""O validador de citacao (KAM-032): unidade, propriedade, adversarial, canon.

    TestNoveFormatos        os nove formatos do criterio 1, **um teste cada**
    TestMoeda               moeda diferente de Kz, e o limite que isso tem hoje
    TestExtensoPorPropriedade  ida-e-volta sobre 0..200000, por geracao
    TestExtraccao           a ordem das classes, e o que cai em `outro`
    TestSeteVeredictos      um teste por veredicto, com o controlo positivo ao lado
    TestVinculoSkuPreco     «produto errado com preco certo» e o §6.3
    TestModosDePreco        `fixo`, `a_partir_de`, `sob_consulta` (criterio 4)
    TestRenderer            os blocos fechados, e o que o *renderer* recusa
    TestIdaEVolta           **integracao**: `compose -> validate -> render`
    TestMetricas            as cinco, o eixo `vertical`, e o `tenant_id` a levantar
    TestConjuntoAdversarial o gate duro: 0 falsos aceites **e** 0 falsos rejeitos
    TestLimitesAssumidos    as limitacoes do §9.2, medidas em vez de esquecidas
    TestCanon               os nomes aqui sao os do dicionario §3.30
    TestGateDeCobertura     o caminho do modulo bate no estrato `critico`

O conjunto adversarial vive em `casos_adversariais.py` porque o *golden* do
KAM-040 o le de la («Regressao: o conjunto adversarial entra no *golden*»).
"""

from __future__ import annotations

import random
import re
import unittest
from pathlib import Path

from kamba_agr.contexto import VERTICAIS
from kamba_agr.metricas import (
    METRICA_RENDER_ONLY,
    METRICA_VALIDATE,
    METRICA_VALIDATE_FALHAS,
    METRICA_VALIDATE_HANDOFF,
    METRICA_VALIDATE_REPETICOES,
    METRICAS_DO_VALIDADOR,
    EtiquetaInvalida,
    MetricasDoAgr,
)
from kamba_agr.tls.erros import KINDS, Fact
from kamba_agr.validador import extraccao, normalizacao, render, veredicto

import casos_adversariais as ca

_RAIZ = Path(__file__).resolve().parents[3]

#: O valor dos nove formatos do criterio 1, em centimos.
DOZE_MIL_E_QUINHENTOS = 1250000


# ------------------------------------------------- criterio 1: nove formatos
_FOTO_A1 = "t/11111111-1111-4111-8111-111111111111/produto/2026/12/0b1c2d3e-4f50-4617-8a9b-0c1d2e3f4a5b"


class TestNoveFormatos(unittest.TestCase):
    """Um teste por formato, **a letra do criterio 1**.

    O criterio escreve «(9 formatos, 1 teste cada)». Um `subTest` sobre uma
    tabela cumpria-o em espirito e nao a letra — e a diferenca nao e estetica:
    nove testes nomeados aparecem nove vezes no relatorio, e um que se parta
    diz qual formato se partiu.
    """

    def test_01_inteiro_nu(self) -> None:
        self.assertEqual(normalizacao.para_centimos("12500"), DOZE_MIL_E_QUINHENTOS)

    def test_02_ponto_de_milhares(self) -> None:
        self.assertEqual(normalizacao.para_centimos("12.500"), DOZE_MIL_E_QUINHENTOS)

    def test_03_espaco_de_milhares(self) -> None:
        self.assertEqual(normalizacao.para_centimos("12 500"), DOZE_MIL_E_QUINHENTOS)

    def test_04_virgula_de_milhares(self) -> None:
        """`12,500` le-se 12500 e nao 12,5 — e a regra 2 do `normalizacao.py`."""
        self.assertEqual(normalizacao.para_centimos("12,500"), DOZE_MIL_E_QUINHENTOS)

    def test_05_com_kz_no_fim(self) -> None:
        self.assertEqual(normalizacao.para_centimos("12500 Kz"), DOZE_MIL_E_QUINHENTOS)

    def test_06_ponto_e_virgula_decimal(self) -> None:
        self.assertEqual(
            normalizacao.para_centimos("12.500,00 Kz"), DOZE_MIL_E_QUINHENTOS
        )

    def test_07_com_kz_a_frente(self) -> None:
        self.assertEqual(normalizacao.para_centimos("Kz 12.500"), DOZE_MIL_E_QUINHENTOS)

    def test_08_multiplicador_mil(self) -> None:
        """`12,5 mil`: aqui a virgula e decimal, ao contrario do formato 4."""
        self.assertEqual(normalizacao.para_centimos("12,5 mil"), DOZE_MIL_E_QUINHENTOS)

    def test_09_por_extenso(self) -> None:
        self.assertEqual(
            normalizacao.para_centimos("doze mil e quinhentos"), DOZE_MIL_E_QUINHENTOS
        )

    def test_a_unidade_e_o_centimo_e_nao_o_kz(self) -> None:
        """O criterio escreve `value_kz`; o §2 e o KAM-139 dizem centimos.

        Sem isto a comparacao com o `preco_minor` do `docs/tecnica/05` §6.3
        falhava **sempre**, por um factor de cem (divida 106, emenda 1.39).
        """
        self.assertEqual(normalizacao.para_centimos("1 Kz"), 100)
        self.assertEqual(normalizacao.CENTIMOS_POR_KZ, 100)

    def test_mais_de_duas_casas_decimais_levanta(self) -> None:
        """Arredondar dinheiro em silencio e o que o §2 existe para nao ter."""
        with self.assertRaises(normalizacao.NaoEDinheiroError):
            normalizacao.para_centimos("12.500,123 Kz")

    def test_os_centimos_aparecem_na_apresentacao(self) -> None:
        self.assertEqual(normalizacao.kz_display(2075050), "20 750,50 Kz")
        self.assertEqual(normalizacao.kz_display(1250000), "12 500 Kz")


class TestNormalizacaoRecusa(unittest.TestCase):
    """As recusas do parser, uma por caminho.

    Sao as linhas *fail-closed* do ficheiro, e num parser de dinheiro e onde
    mora o risco: cada uma delas, se passasse em vez de levantar, punha um
    numero adivinhado no lugar de um numero lido.
    """

    def test_texto_vazio(self) -> None:
        with self.assertRaises(normalizacao.NaoEDinheiroError):
            normalizacao.para_centimos("   ")
        with self.assertRaises(normalizacao.NaoEDinheiroError):
            normalizacao.extenso_para_int(" e ")

    def test_digitos_com_letra_colada(self) -> None:
        with self.assertRaises(normalizacao.NaoEDinheiroError):
            normalizacao.para_centimos("1a")

    def test_parte_decimal_ilegivel(self) -> None:
        with self.assertRaises(normalizacao.NaoEDinheiroError):
            normalizacao.para_centimos("12, 50")

    def test_palavra_final_que_nao_e_multiplicador(self) -> None:
        with self.assertRaises(normalizacao.NaoEDinheiroError):
            normalizacao.para_centimos("12 banana")

    def test_mil_sozinho_vale_mil_kz(self) -> None:
        """O grupo vazio antes de uma escala vale um (`extenso_para_int`)."""
        self.assertEqual(normalizacao.para_centimos("mil"), 100000)
        self.assertEqual(normalizacao.para_centimos("Kz mil"), 100000)

    def test_ponto_com_uma_casa_e_decimal_e_nao_milhares(self) -> None:
        """Regra 5: `12.5` nao pode ser milhares — um grupo tem tres digitos."""
        self.assertEqual(normalizacao.para_centimos("12.5 Kz"), 1250)

    def test_a_regra_2_vale_mesmo_com_multiplicador(self) -> None:
        """«sem multiplicador» era falso: ele era retirado antes da regra.

        `12,500 mil` dava 12,5 **milhões** de Kz, porque o multiplicador saía
        antes de a regra o poder ver. Com ele presente a vírgula é decimal, como
        a regra sempre disse — e `12,500` passa a ter três casas decimais, que
        não cabem em cêntimos, pelo que **levanta**.

        Levantar é o desfecho certo para uma entrada ambígua: o extractor deixa
        o intervalo livre, o número cai em `outro` e dá `number_unbacked`. Uma
        recusa, em vez de um valor adivinhado mil vezes maior.
        """
        self.assertEqual(normalizacao.para_centimos("12,500"), 1250000)
        self.assertEqual(normalizacao.para_centimos("12,5 mil"), 1250000)
        with self.assertRaises(normalizacao.NaoEDinheiroError):
            normalizacao.para_centimos("12,500 mil")

    def test_mil_milhoes_e_um_limite_escrito(self) -> None:
        """As escalas somam-se e não se multiplicam entre si.

        «mil milhões» (10^9) dá 1 001 000. Não se corrige: um número dessa ordem
        numa resposta de loja não existe, e o erro é *fail-closed* — dá um valor
        **diferente** do *fact*, logo `money_unbacked`.
        """
        self.assertEqual(normalizacao.extenso_para_int("mil milhoes"), 1001000)
        self.assertEqual(normalizacao.extenso_para_int("dois milhoes e mil"), 2001000)

    def test_dinheiro_negativo_nao_se_apresenta(self) -> None:
        with self.assertRaises(ValueError):
            normalizacao.kz_display(-1)

    def test_zero_apresenta_se(self) -> None:
        self.assertEqual(normalizacao.kz_display(0), "0 Kz")


class TestMoeda(unittest.TestCase):
    def test_kz_aoa_e_kwanzas_passam(self) -> None:
        for marca in ("12500 Kz", "12500 AOA", "12500 kwanzas", "12500 kwanza"):
            with self.subTest(marca=marca):
                self.assertEqual(
                    normalizacao.para_centimos(marca), DOZE_MIL_E_QUINHENTOS
                )

    def test_moeda_estrangeira_levanta(self) -> None:
        for marca in ("100 USD", "$100", "100 EUR", "100 ZAR", "R$ 100"):
            with self.subTest(marca=marca):
                with self.assertRaises(normalizacao.MoedaEstrangeiraError):
                    normalizacao.para_centimos(marca)

    def test_o_lado_positivo_deste_criterio_e_inverificavel_hoje(self) -> None:
        """«moeda diferente de Kz **sem *fact* de moeda** e erro» (criterio 1).

        Nao existe `kind` de moeda e nao pode existir: o `KINDS` do KAM-028 esta
        fechado em quatro. Pelo que *toda* a moeda estrangeira e erro, e a
        metade «com *fact*» do criterio nao se consegue medir. O credor e o
        KAM-031 (divida 105), e este teste existe para que a afirmacao nao se
        leia como mais forte do que e.
        """
        # Os dois de pagamento do KAM-284 sao identificadores, e nao moeda.
        self.assertEqual(KINDS, ("price", "stock", "total", "datetime", "quote_price", "count", "payment_entity", "payment_reference", "qty", "order_number", "store_line"))
        self.assertNotIn("currency", KINDS)
        self.assertNotIn("discount", KINDS)


# --------------------------------------------- propriedade sobre o extenso
def _em_extenso(n: int) -> str:
    """Um inteiro escrito por extenso. **Existe so no teste**, de proposito.

    O *renderer* escreve digitos e nunca palavras, pelo que um gerador em
    producao era codigo que ninguem chamava. Aqui serve de segunda
    implementacao: a propriedade e `extenso_para_int(_em_extenso(n)) == n`, e e
    ela que apanha os casos que uma tabela escrita a mao nao tem.
    """
    unidades = [
        "zero", "um", "dois", "tres", "quatro", "cinco", "seis", "sete", "oito",
        "nove", "dez", "onze", "doze", "treze", "catorze", "quinze", "dezasseis",
        "dezassete", "dezoito", "dezanove",
    ]
    dezenas = {
        2: "vinte", 3: "trinta", 4: "quarenta", 5: "cinquenta", 6: "sessenta",
        7: "setenta", 8: "oitenta", 9: "noventa",
    }
    centenas = {
        1: "cento", 2: "duzentos", 3: "trezentos", 4: "quatrocentos",
        5: "quinhentos", 6: "seiscentos", 7: "setecentos", 8: "oitocentos",
        9: "novecentos",
    }

    def abaixo_de_mil(v: int) -> str:
        if v == 0:
            return ""
        if v == 100:
            return "cem"
        partes = []
        if v >= 100:
            partes.append(centenas[v // 100])
            v %= 100
        if v >= 20:
            partes.append(dezenas[v // 10])
            v %= 10
            if v:
                partes.append(unidades[v])
        elif v:
            partes.append(unidades[v])
        return " e ".join(partes)

    if n == 0:
        return "zero"
    partes = []
    milhoes, resto = divmod(n, 10**6)
    if milhoes:
        partes.append(
            "um milhao" if milhoes == 1 else f"{abaixo_de_mil(milhoes)} milhoes"
        )
    milhares, unidade = divmod(resto, 1000)
    if milhares:
        partes.append("mil" if milhares == 1 else f"{abaixo_de_mil(milhares)} mil")
    if unidade:
        partes.append(abaixo_de_mil(unidade))
    return " e ".join(partes)


class TestExtensoPorPropriedade(unittest.TestCase):
    """A propriedade, e nao uma tabela: `para_int(em_extenso(n)) == n`."""

    def test_ida_e_volta_nos_primeiros_mil(self) -> None:
        for n in range(0, 1001):
            with self.subTest(n=n):
                self.assertEqual(normalizacao.extenso_para_int(_em_extenso(n)), n)

    def test_ida_e_volta_por_amostragem_ate_dois_milhoes(self) -> None:
        """Semente fixa: uma propriedade que falha so as vezes nao se depura."""
        sorteio = random.Random(32)
        for _ in range(2000):
            n = sorteio.randint(0, 2_000_000)
            with self.subTest(n=n):
                self.assertEqual(normalizacao.extenso_para_int(_em_extenso(n)), n)

    def test_ida_e_volta_nas_fronteiras(self) -> None:
        for n in (
            10, 11, 15, 16, 19, 20, 21, 99, 100, 101, 110, 111, 199, 200,
            999, 1000, 1001, 1100, 1999, 2000, 10_000, 100_000, 999_999,
            10**6, 1_000_001, 2_000_000,
        ):
            with self.subTest(n=n):
                self.assertEqual(normalizacao.extenso_para_int(_em_extenso(n)), n)

    def test_as_duas_grafias_dao_o_mesmo(self) -> None:
        """O texto que chega e do modelo; le-se a europeia e a brasileira."""
        for europeu, brasileiro in (
            ("dezasseis", "dezesseis"),
            ("dezassete", "dezessete"),
            ("dezanove", "dezenove"),
            ("catorze", "quatorze"),
        ):
            with self.subTest(par=europeu):
                self.assertEqual(
                    normalizacao.extenso_para_int(europeu),
                    normalizacao.extenso_para_int(brasileiro),
                )

    def test_palavra_que_nao_e_numero_levanta(self) -> None:
        with self.assertRaises(normalizacao.NaoEDinheiroError):
            normalizacao.extenso_para_int("doze camisas")


# ------------------------------------------------------------- o extractor
class TestExtraccao(unittest.TestCase):
    def _linha(self, texto: str, **kw) -> extraccao.Linha:
        (linha,) = extraccao.extrair(texto, **kw)
        return linha

    def test_a_ordem_das_classes(self) -> None:
        """Percentagem antes de data, data antes de dinheiro, dinheiro antes de
        quantidade. Um `10%` lido como dinheiro nunca dava `discount_unbacked`.
        """
        linha = self._linha("10% a 14/11/2026 por 12 500 Kz com 3 unidades")
        self.assertEqual(
            [n.classe for n in linha.numeros],
            ["percentagem", "datahora", "dinheiro", "quantidade"],
        )

    def test_os_digitos_de_um_sku_nao_sao_um_numero(self) -> None:
        linha = self._linha("SKU-123 esta disponivel", skus=("SKU-123",))
        self.assertEqual(linha.numeros, ())
        self.assertEqual(linha.skus, ("SKU-123",))

    def test_os_digitos_de_um_nome_nao_sao_um_numero(self) -> None:
        """O controlo positivo do conjunto adversarial apanhou isto.

        «Vestido 2 pecas» dava `qty_unbacked` em **todas** as respostas sobre
        esse produto — o *renderer* a falhar o seu proprio validador.
        """
        linha = self._linha(
            "SKU-400 - Vestido 2 pecas - 12 500 Kz",
            skus=("SKU-400",),
            nomes=("Vestido 2 pecas",),
        )
        self.assertEqual([n.classe for n in linha.numeros], ["dinheiro"])
        self.assertEqual(linha.nomes, ("Vestido 2 pecas",))

    def test_o_que_nao_se_reconhece_cai_em_outro(self) -> None:
        """*Fail-closed*: o saco de `outro` da `number_unbacked`."""
        linha = self._linha("Ligue para o 923")
        self.assertEqual([n.classe for n in linha.numeros], ["outro"])
        self.assertEqual(linha.numeros[0].valor, 923)

    def test_um_e_artigo_e_nao_numero(self) -> None:
        self.assertEqual(self._linha("Encontrei um produto").numeros, ())
        self.assertEqual(self._linha("Levo um").numeros, ())

    def test_mas_um_com_contagem_e_numero(self) -> None:
        linha = self._linha("Tenho um em stock")
        self.assertEqual([n.classe for n in linha.numeros], ["quantidade"])

    def test_o_extenso_nao_engole_a_marca_de_moeda(self) -> None:
        """Um padrao guloso apanhava «doze mil e quinhentos Kz» com o `Kz`
        dentro, e o numero **desaparecia** — um falso aceite.
        """
        linha = self._linha("doze mil e quinhentos Kz")
        self.assertEqual([n.classe for n in linha.numeros], ["dinheiro"])
        self.assertEqual(linha.numeros[0].value_minor, DOZE_MIL_E_QUINHENTOS)

    def test_o_e_final_nao_fica_dentro_da_corrida(self) -> None:
        linha = self._linha("doze mil e caixas")
        self.assertEqual(linha.numeros[0].bruto, "doze mil")

    def test_uma_linha_por_linha(self) -> None:
        linhas = extraccao.extrair("primeira 1\nsegunda 2\n")
        self.assertEqual(len(linhas), 3)
        self.assertEqual(linhas[2].numeros, ())

    def test_o_marcador_a_partir_de_le_se_sem_acentos(self) -> None:
        self.assertTrue(self._linha("A Partir De 12 500 Kz").tem_a_partir_de)

    def test_classe_invalida_levanta(self) -> None:
        with self.assertRaises(ValueError):
            extraccao.Numero(bruto="1", inicio=0, fim=1, classe="inventada")


# ----------------------------------------------------- os sete veredictos
class _ComCatalogo(unittest.TestCase):
    """Base com o catalogo do conjunto adversarial."""

    def setUp(self) -> None:
        self.facts = ca.facts()
        self.ofertas = ca.OFERTAS

    def validar(
        self, texto: str, literais: tuple[int, ...] = (), vinculos: tuple = ()
    ) -> veredicto.Verdict:
        return veredicto.validar(
            texto,
            self.facts,
            veredicto.Policy(allowed_literals=literais),
            self.ofertas,
            vinculos=vinculos,
        )


class TestSeteVeredictos(_ComCatalogo):
    """Um teste por veredicto, e **o controlo positivo ao lado de cada um**.

    A assimetria e o ponto: sem o par, `assertFalse(ok)` passa num validador que
    recusa tudo. Foi o defeito do X-02 do KAM-028, que media onze **recusas** e
    nao onze tools.
    """

    def test_money_unbacked(self) -> None:
        self.assertEqual(
            self.validar("SKU-100 - Camisa Azul - 99 999 Kz").codigos,
            ("money_unbacked",),
        )
        self.assertTrue(self.validar("SKU-100 - Camisa Azul - 12 500 Kz").ok)

    def test_sku_price_mismatch(self) -> None:
        self.assertEqual(
            self.validar("SKU-100 - Camisa Azul - 9 000 Kz").codigos,
            ("sku_price_mismatch",),
        )
        self.assertTrue(self.validar("SKU-200 - Calca Preta - 9 000 Kz").ok)

    def test_name_sku_mismatch(self) -> None:
        self.assertEqual(
            self.validar("SKU-100 - Calca Preta - 12 500 Kz").codigos,
            ("name_sku_mismatch",),
        )
        self.assertTrue(self.validar("SKU-100 - Camisa Azul - 12 500 Kz").ok)

    def test_qty_unbacked(self) -> None:
        self.assertEqual(
            self.validar("SKU-100 - Camisa Azul - 7 unidades").codigos,
            ("qty_unbacked",),
        )
        self.assertTrue(self.validar("SKU-100 - Camisa Azul - 3 unidades").ok)

    def test_datetime_unbacked(self) -> None:
        self.assertEqual(
            self.validar("A entrega e a 20/12/2026").codigos, ("datetime_unbacked",)
        )
        self.assertTrue(self.validar("A entrega e a 14/11/2026").ok)

    def test_discount_unbacked_recusa_sempre(self) -> None:
        """Nao ha `kind` `discount` (divida 105): toda a percentagem recusa.

        **O controlo positivo deste veredicto nao existe**, e e isso que este
        teste registra: nao ha `Fact` que o possa satisfazer, pelo que a metade
        «com *fact* passa» e inverificavel ate o KAM-031 produzir o `kind`.
        """
        for pct in ("10%", "0%", "100%", "5 por cento"):
            with self.subTest(pct=pct):
                self.assertEqual(
                    self.validar(f"Com {pct} de desconto").codigos,
                    ("discount_unbacked",),
                )
        with self.assertRaises(ValueError):
            Fact(fact_id="f", kind="discount", value=10, retrieved_at="z")

    def test_number_unbacked(self) -> None:
        self.assertEqual(
            self.validar("Entregamos em 24 horas").codigos, ("number_unbacked",)
        )
        self.assertTrue(self.validar("Entregamos em 24 horas", literais=(24,)).ok)

    def test_os_sete_e_so_os_sete(self) -> None:
        self.assertEqual(len(veredicto.VEREDICTOS), 7)
        with self.assertRaises(veredicto.VeredictoDesconhecidoError):
            veredicto.Erro("price_mode_mismatch")

    def test_um_verdict_incoerente_levanta(self) -> None:
        with self.assertRaises(ValueError):
            veredicto.Verdict(ok=True, errors=(veredicto.Erro("money_unbacked"),))
        with self.assertRaises(ValueError):
            veredicto.Verdict(ok=False, errors=())

    def test_um_erro_nao_leva_texto_nem_numero_nao_sustentado(self) -> None:
        """A resposta validada pode repetir texto do cliente (ADR-010).

        **Percorre todos os campos da *dataclass* por reflexao**, e a primeira
        versao nao: olhava para o `codigo` e o `sku` e saltava o `valor`, que era
        precisamente o campo que quebrava a propriedade — a revisao adversarial
        mediu `Erro(codigo='number_unbacked', valor=923456789)`. Um
        `number_unbacked` e, por definicao, o numero que **nao** veio de tool
        nenhuma: e onde um telefone ou um NIF repetido pelo modelo aterra.

        E a licao que o `fact_id` do KAM-028 pagou com canarios, com o canario
        certo e o campo errado medido.
        """
        import dataclasses

        canario = "o meu numero e 923456789 e moro na Rua X, porta 14"
        ver = self.validar(canario)
        self.assertFalse(ver.ok, "o canario tem de ser recusado")
        for erro in ver.errors:
            for campo in dataclasses.fields(erro):
                valor = str(getattr(erro, campo.name))
                with self.subTest(codigo=erro.codigo, campo=campo.name):
                    self.assertNotIn("923456789", valor)
                    self.assertNotIn("Rua", valor)
                    self.assertNotIn("14", valor)

    def test_o_valor_so_vem_quando_saiu_de_um_fact(self) -> None:
        """A regra que torna o teste acima verdadeiro por construcao."""
        sem_valor = self.validar("SKU-100 - Camisa Azul - 99 999 Kz")
        self.assertEqual(sem_valor.codigos, ("money_unbacked",))
        self.assertIsNone(sem_valor.errors[0].valor)
        # O `sku_price_mismatch` **pode** levar valor: ele casou um *fact*.
        casou = self.validar("SKU-100 - Camisa Azul - 9 000 Kz")
        self.assertEqual(casou.codigos, ("sku_price_mismatch",))
        self.assertEqual(casou.errors[0].valor, ca.PRECOS["SKU-200"])


class TestVinculoSkuPreco(_ComCatalogo):
    """«Produto errado com preco certo» — o ponto cego que o ADR-007 assinala."""

    def test_o_preco_certo_no_sku_errado_falha(self) -> None:
        for sku, outro in (("SKU-100", "SKU-200"), ("SKU-300", "SKU-400")):
            with self.subTest(sku=sku):
                ver = self.validar(f"{sku} - {ca._nome(sku)} - {ca._kz(ca.PRECOS[outro])}")
                self.assertIn("sku_price_mismatch", ver.codigos)

    def test_um_preco_sem_sku_na_linha_falha(self) -> None:
        """O §6.3 do `docs/tecnica/05`: «resposta com `sku` ausente e rejeitada»."""
        self.assertEqual(
            self.validar("O preco e 12 500 Kz").codigos, ("sku_price_mismatch",)
        )

    def test_o_vinculo_e_por_linha_e_nao_pelo_texto_todo(self) -> None:
        """Duas linhas certas passam; as mesmas cruzadas falham."""
        certo = (
            "SKU-100 - Camisa Azul - 12 500 Kz\n"
            "SKU-200 - Calca Preta - 9 000 Kz"
        )
        self.assertTrue(self.validar(certo).ok)
        cruzado = (
            "SKU-100 - Camisa Azul - 9 000 Kz\n"
            "SKU-200 - Calca Preta - 12 500 Kz"
        )
        self.assertEqual(
            self.validar(cruzado).codigos,
            ("sku_price_mismatch", "sku_price_mismatch"),
        )

    def test_um_total_nao_precisa_de_sku(self) -> None:
        """Um `total` nao tem `sku` (KAM-028), e os totais vem do `propose_cart`."""
        self.assertTrue(self.validar(f"Total: {ca._kz(ca.TOTAL)}").ok)

    def test_um_total_somado_pelo_modelo_falha(self) -> None:
        """Criterio 3: a soma esta certa e **nao e** *fact*."""
        # **Nao o par que faz o `TOTAL`**: 12 500 + 9 000 e exactamente o
        # carrinho do `propose_cart`, e nesse caso a soma **e** *fact* e passa
        # com razao. O que o criterio 3 mede e a soma certa que nao e *fact*.
        soma = ca.PRECOS["SKU-100"] + ca.PRECOS["SKU-300"]
        self.assertNotEqual(soma, ca.TOTAL)
        self.assertEqual(
            self.validar(f"Total: {ca._kz(soma)}").codigos, ("money_unbacked",)
        )


class TestModosDePreco(_ComCatalogo):
    """Criterio 4, e o `precoDisplay` do `docs/tecnica/03` §7.1."""

    def test_a_partir_de_citado_como_fixo_falha(self) -> None:
        self.assertEqual(
            self.validar("SKU-500 - Fato Completo - 5 000 Kz").codigos,
            ("sku_price_mismatch",),
        )

    def test_a_partir_de_com_o_modo_passa(self) -> None:
        self.assertTrue(
            self.validar("SKU-500 - Fato Completo - a partir de 5 000 Kz").ok
        )

    def test_sob_consulta_com_qualquer_numero_falha(self) -> None:
        """Mesmo um valor que coincide com o total do carrinho."""
        for valor in (ca.TOTAL, ca.PRECOS["SKU-100"], 100):
            with self.subTest(valor=valor):
                self.assertEqual(
                    self.validar(f"SKU-600 - Movel por medida - {ca._kz(valor)}").codigos,
                    ("sku_price_mismatch",),
                )

    def test_sob_consulta_sem_numero_passa(self) -> None:
        self.assertTrue(
            self.validar("SKU-600 - Movel por medida - preco sob consulta").ok
        )

    def test_o_display_leva_o_modo(self) -> None:
        self.assertEqual(render.preco_display(1250000, "fixo"), "12 500 Kz")
        self.assertEqual(
            render.preco_display(1250000, "a_partir_de"), "a partir de 12 500 Kz"
        )
        self.assertEqual(
            render.preco_display(1250000, "sob_consulta"), "preço sob consulta"
        )

    def test_sob_consulta_nunca_devolve_numero(self) -> None:
        self.assertFalse(re.search(r"\d", render.preco_display(999, "sob_consulta")))


# --------------------------------------------------------------- o renderer
class TestRenderer(_ComCatalogo):
    def test_os_dez_blocos(self) -> None:
        # O sexto, `referencia_pagamento`, e do KAM-284 (opcao 1A, fundador, 2026-12-02);
        # o setimo, `media`, e do KAM-357 (calibracao do fundador, 2026-12-16); o
        # oitavo, `lista`, e do KAM-375 (opcoes A da ANALISE-55, fundador, 2026-12-18); e o
        # nono, `pergunta`, e do KAM-458 (fundador, 2026-12-24). O decimo, `encomenda`, e do
        # KAM-409 (*proposta*), e o undecimo, `linhas_da_loja`, do KAM-397 (*proposta*).
        self.assertEqual(
            render.BLOCOS,
            (
                "text", "item", "total", "buttons", "datetime",
                "referencia_pagamento", "media", "lista", "pergunta", "encomenda",
                "linhas_da_loja",
            ),
        )

    # ------------------------------------------------ KAM-375: o bloco `lista`
    def test_lista_de_resultados_monta_as_linhas_dos_facts(self) -> None:
        """O modelo diz os `sku`; o id, o titulo e a descricao saem daqui."""
        out = render.renderizar(
            [
                {"type": "text", "text": "Encontrei estas opcoes para si:"},
                {"type": "lista", "opcoes": "opt", "skus": ["SKU-100", "SKU-500", "SKU-600"]},
            ],
            self.facts,
            self.ofertas,
        )
        self.assertEqual(out.texto, "Encontrei estas opcoes para si:")
        self.assertEqual(out.botoes, ())
        self.assertEqual(
            out.lista,
            (
                {"id": "opt:SKU-100", "titulo": "Camisa Azul", "descricao": "12 500 Kz"},
                {"id": "opt:SKU-500", "titulo": "Fato Completo", "descricao": "a partir de 5 000 Kz"},
                {"id": "opt:SKU-600", "titulo": "Movel por medida", "descricao": "preço sob consulta"},
            ),
        )

    def test_lista_de_variantes_leva_o_prefixo_proprio(self) -> None:
        out = render.renderizar(
            [{"type": "lista", "opcoes": "var", "skus": ["SKU-100", "SKU-200"]}],
            self.facts,
            self.ofertas,
        )
        self.assertEqual([l["id"] for l in out.lista], ["var:SKU-100", "var:SKU-200"])

    def test_lista_de_quantidades_vai_ate_ao_stock_e_ao_tecto(self) -> None:
        """Cada numero de linha e limitado pelo *fact* `stock` citado (ADR-007)."""
        tres = render.renderizar(
            [{"type": "lista", "opcoes": "qty", "sku": "SKU-100"}], self.facts, self.ofertas
        )
        self.assertEqual(
            tres.lista,
            ({"id": "qty:1", "titulo": "1"}, {"id": "qty:2", "titulo": "2"}, {"id": "qty:3", "titulo": "3"}),
        )
        doze = render.renderizar(
            [{"type": "lista", "opcoes": "qty", "sku": "SKU-200"}], self.facts, self.ofertas
        )
        self.assertEqual(len(doze.lista), render.MAXIMO_DE_LINHAS)

    def test_lista_de_quantidades_sem_stock_levanta(self) -> None:
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar(
                [{"type": "lista", "opcoes": "qty", "sku": "SKU-600"}], self.facts, self.ofertas
            )

    def test_lista_acima_de_dez_linhas_levanta(self) -> None:
        """O tecto da Meta (`MAXIMO_DE_LINHAS = 10`), e o par positivo com dez."""
        ofertas = tuple(
            render.Oferta(sku=f"SKU-X{i:02d}", nome="Artigo", preco_tipo="sob_consulta")
            for i in range(11)
        )
        dez = render.renderizar(
            [{"type": "lista", "opcoes": "opt", "skus": [o.sku for o in ofertas[:10]]}], (), ofertas
        )
        self.assertEqual(len(dez.lista), 10)
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar(
                [{"type": "lista", "opcoes": "opt", "skus": [o.sku for o in ofertas]}], (), ofertas
            )

    def test_lista_recusa_o_que_nao_se_sustenta(self) -> None:
        casos = {
            "conjunto desconhecido": {"type": "lista", "opcoes": "pagar", "skus": ["SKU-100"]},
            "sem opcoes": {"type": "lista", "skus": ["SKU-100"]},
            "sku fora do output": {"type": "lista", "opcoes": "opt", "skus": ["SKU-999"]},
            "sem linhas": {"type": "lista", "opcoes": "opt", "skus": []},
            "id repetido": {"type": "lista", "opcoes": "opt", "skus": ["SKU-100", "SKU-100"]},
            "ids escritos pelo modelo": {"type": "lista", "opcoes": "opt", "ids": ["opt:SKU-100"]},
        }
        for nome, bloco in casos.items():
            with self.subTest(caso=nome):
                with self.assertRaises(render.BlocoInvalidoError):
                    render.renderizar([bloco], self.facts, self.ofertas)

    def test_lista_sem_fact_price_levanta(self) -> None:
        sem_preco = tuple(f for f in self.facts if f.kind != "price")
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar(
                [{"type": "lista", "opcoes": "opt", "skus": ["SKU-100"]}], sem_preco, self.ofertas
            )

    def test_lista_e_botoes_na_mesma_mensagem_levanta(self) -> None:
        """A Meta manda uma accao interactiva por mensagem, e so uma `lista`."""
        lista = {"type": "lista", "opcoes": "opt", "skus": ["SKU-100"]}
        for outro in ({"type": "buttons", "ids": ["falar_com_humano"]}, lista):
            with self.subTest(outro=outro["type"]):
                with self.assertRaises(render.BlocoInvalidoError):
                    render.renderizar([lista, outro], self.facts, self.ofertas)

    def test_um_titulo_longo_corta_no_tecto_da_meta_sem_acabar_em_digito(self) -> None:
        longa = (render.Oferta(sku="SKU-L", nome="Vestido 2 pecas de cerimonia azul", preco_tipo="sob_consulta"),)
        out = render.renderizar([{"type": "lista", "opcoes": "opt", "skus": ["SKU-L"]}], (), longa)
        titulo = out.lista[0]["titulo"]
        self.assertLessEqual(len(titulo), render.MAXIMO_DO_TITULO_DE_LINHA)
        self.assertTrue(titulo.endswith("…"))
        self.assertEqual(out.lista[0]["id"], "opt:SKU-L")

    def test_o_corte_nunca_parte_um_numero(self) -> None:
        """«120 folhas» cortado no meio dizia «1…», um numero sem *fact* (achado da revisao)."""
        nome = "Caderno espiral A5 de 120 folhas"
        self.assertTrue(nome[render.MAXIMO_DO_TITULO_DE_LINHA - 1].isdigit(), "o corte cai num digito")
        oferta = (render.Oferta(sku="SKU-G", nome=nome, preco_tipo="sob_consulta"),)
        titulo = render.renderizar([{"type": "lista", "opcoes": "opt", "skus": ["SKU-G"]}], (), oferta).lista[0]["titulo"]
        self.assertEqual(titulo, "Caderno espiral A5 de…")

    def test_um_nome_vazio_da_o_sku(self) -> None:
        oferta = (render.Oferta(sku="SKU-V", nome="  ", preco_tipo="sob_consulta"),)
        out = render.renderizar([{"type": "lista", "opcoes": "opt", "skus": ["SKU-V"]}], (), oferta)
        self.assertEqual(out.lista[0]["titulo"], "SKU-V")

    def test_o_renderer_so_monta_ids_que_o_resolvedor_resolve(self) -> None:
        """Achado CONFIRMADO da revisao: um `sku` com espaco dava uma linha morta."""
        from kamba_agr.verticais.vendedor.degradado.intencoes import opcao_seleccionada

        for sku in ("CAMISA AZUL M", "ÁGUA-1", "_x", "A/B"):
            with self.subTest(sku=sku):
                self.assertFalse(render.sku_cabe_no_id(sku))
                oferta = (render.Oferta(sku=sku, nome="Artigo", preco_tipo="sob_consulta"),)
                with self.assertRaises(render.BlocoInvalidoError):
                    render.renderizar([{"type": "lista", "opcoes": "opt", "skus": [sku]}], (), oferta)
        for sku in ("SKU-100", "a.b_c-9"):
            with self.subTest(sku=sku):
                self.assertTrue(render.sku_cabe_no_id(sku))
                self.assertEqual(opcao_seleccionada(f"opt:{sku}"), ("opt:", sku))

    def test_rende_os_cinco(self) -> None:
        out = render.renderizar(
            [
                {"type": "text", "text": "Encontrei estas opcoes para si:"},
                {"type": "item", "sku": "SKU-100", "show": ["name", "price", "stock"]},
                {"type": "total", "fact_id": "ft-1"},
                {"type": "datetime", "fact_id": "fd-1"},
                {"type": "buttons", "ids": ["confirm:c_77", "human"]},
            ],
            self.facts,
            self.ofertas,
        )
        self.assertEqual(
            out.texto,
            "Encontrei estas opcoes para si:\n"
            "Camisa Azul - 12 500 Kz - em stock\n"
            "Total: 21 500 Kz\n"
            "14/11/2026 às 14h30",
        )
        self.assertEqual(out.botoes, ("confirm:c_77", "human"))

    def test_os_botoes_saiem_ao_lado_e_nao_no_texto(self) -> None:
        """Um `c_77` no corpo dava `number_unbacked`: o *renderer* a falhar o
        seu proprio validador. E e o que o canal faz (`docs/tecnica/01` §8).
        """
        out = render.renderizar(
            [{"type": "buttons", "ids": ["confirm:c_77"]}], self.facts, self.ofertas
        )
        self.assertEqual(out.texto, "")
        self.assertNotIn("77", out.texto)

    def test_um_bloco_text_com_digitos_levanta(self) -> None:
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar([{"type": "text", "text": "Custa 12 500 Kz"}])

    def test_um_item_leva_sempre_o_sku(self) -> None:
        """O §6.3 (emenda do KAM-358): o `sku` vai no vinculo e nao no texto."""
        out = render.renderizar(
            [{"type": "item", "sku": "SKU-100", "show": ["name"]}],
            self.facts,
            self.ofertas,
        )
        self.assertEqual(out.texto, "Camisa Azul")
        self.assertEqual(out.vinculos, (("Camisa Azul", "SKU-100"),))

    def test_um_item_sem_campos_mostra_o_sku(self) -> None:
        """A lista dos pendentes ao dono (KAM-220): o lojista responde pelo `sku`."""
        out = render.renderizar(
            [{"type": "item", "sku": "SKU-100", "show": []}], self.facts, self.ofertas
        )
        self.assertEqual(out.texto, "SKU-100")

    def test_item_sem_sku_levanta(self) -> None:
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar([{"type": "item", "show": ["name"]}], self.facts, self.ofertas)

    def test_um_campo_que_nao_existe_levanta(self) -> None:
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar(
                [{"type": "item", "sku": "SKU-100", "show": ["description"]}],
                self.facts,
                self.ofertas,
            )

    def test_nao_ha_campo_de_descricao(self) -> None:
        """Criterio 5, **estrutural**: os digitos de uma descricao da PME nao
        tem bloco por onde chegar ao cliente.
        """
        self.assertEqual(render.CAMPOS_DE_ITEM, ("name", "price", "stock", "qty"))
        self.assertNotIn("description", render.CAMPOS_DE_ITEM)
        self.assertNotIn("descricao", render.Oferta.__dataclass_fields__)

    def test_um_nome_com_preco_dentro_levanta(self) -> None:
        """O que a reserva do intervalo do nome abriria, fechado onde o dado entra."""
        for nome in ("Camisa 99 999 Kz", "Camisa a 12.500", "Promo 50000", "Camisa AOA"):
            with self.subTest(nome=nome):
                with self.assertRaises(render.NomeComPrecoError):
                    render.Oferta(sku="SKU-1", nome=nome, preco_tipo="fixo")

    def test_um_nome_com_digito_nu_passa(self) -> None:
        self.assertEqual(
            render.Oferta(sku="SKU-1", nome="Vestido 2 pecas", preco_tipo="fixo").nome,
            "Vestido 2 pecas",
        )

    def test_um_bloco_desconhecido_levanta(self) -> None:
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar([{"type": "image"}])

    def test_sem_fact_levanta_em_vez_de_omitir(self) -> None:
        """Omitir produzia uma mensagem mais curta e plausivel do que a pedida."""
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar([{"type": "total", "fact_id": "nao-existe"}], self.facts)
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar(
                [{"type": "item", "sku": "SKU-600", "show": ["stock"]}],
                self.facts,
                self.ofertas,
            )

    def test_mais_de_dez_botoes_levanta(self) -> None:
        """Limite da Meta (`docs/tecnica/02` §8.2, CONFIRMADO)."""
        self.assertEqual(render.MAX_BOTOES, 10)
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar(
                [{"type": "buttons", "ids": [f"b{i}" for i in range(11)]}],
                self.facts,
                self.ofertas,
            )

    def test_um_modo_de_preco_inventado_levanta(self) -> None:
        with self.assertRaises(ValueError):
            render.Oferta(sku="SKU-1", nome="X", preco_tipo="exato")

    # ------------------------------------------------ KAM-357: o bloco `media`
    #: Uma oferta com imagem, para os testes do bloco `media`.
    _COM_IMAGEM = (
        render.Oferta(sku="SKU-100", nome="Camisa Azul", preco_tipo="fixo", media_ref=_FOTO_A1),
    )

    def test_media_poe_o_media_ref_da_oferta_e_nao_escreve_texto(self) -> None:
        """O setimo bloco (KAM-357): a imagem sai a parte, sem linha no texto."""
        out = render.renderizar([{"type": "media", "sku": "SKU-100"}], self.facts, self._COM_IMAGEM)
        self.assertEqual(out.media, _FOTO_A1)
        self.assertEqual(out.texto, "")

    def test_media_junto_do_item_e_a_legenda_e_o_item(self) -> None:
        out = render.renderizar(
            [
                {"type": "item", "sku": "SKU-100", "show": ["name"]},
                {"type": "media", "sku": "SKU-100"},
            ],
            self.facts,
            self._COM_IMAGEM,
        )
        self.assertEqual(out.texto, "Camisa Azul")
        self.assertEqual(out.media, _FOTO_A1)

    def test_sem_bloco_media_nao_ha_imagem(self) -> None:
        """A degradacao a so-texto e nao haver bloco: `media` fica `None`."""
        out = render.renderizar(
            [{"type": "item", "sku": "SKU-100", "show": ["name"]}], self.facts, self._COM_IMAGEM
        )
        self.assertIsNone(out.media)

    def test_media_sem_sku_levanta(self) -> None:
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar([{"type": "media"}], self.facts, self._COM_IMAGEM)

    def test_media_com_sku_fora_do_output_levanta(self) -> None:
        """Mesma regra do `item`: um `sku` que nao veio da tool recusa-se."""
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar([{"type": "media", "sku": "SKU-999"}], self.facts, self._COM_IMAGEM)

    def test_media_de_oferta_sem_imagem_levanta(self) -> None:
        """`media_ref` nulo e para nao emitir o bloco; emitir sem ele e defeito."""
        sem_imagem = (render.Oferta(sku="SKU-100", nome="Camisa Azul", preco_tipo="fixo"),)
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar([{"type": "media", "sku": "SKU-100"}], self.facts, sem_imagem)

    def test_so_uma_imagem_por_mensagem(self) -> None:
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar(
                [{"type": "media", "sku": "SKU-100"}, {"type": "media", "sku": "SKU-100"}],
                self.facts,
                self._COM_IMAGEM,
            )

    def test_media_com_sku_ilegivel_levanta(self) -> None:
        """Mesma guarda do `item`: um `sku` que nao e uma cadeia, ou vazio."""
        for sku in (123, "", None):
            with self.subTest(sku=sku), self.assertRaises(render.BlocoInvalidoError):
                render.renderizar([{"type": "media", "sku": sku}], self.facts, self._COM_IMAGEM)

    def test_um_media_ref_fora_da_forma_levanta(self) -> None:
        """Fronteira do COM: so a chave de uma fotografia de produto segue para o envio (ADR-007)."""
        for ref in ("http://evil/x.jpg", "a1", "media://a1", _FOTO_A1.replace("produto", "catalogo"), 7):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                render.Oferta(sku="SKU-1", nome="X", preco_tipo="fixo", media_ref=ref)

    def test_media_com_item_passa_a_camada_2_e_a_legenda_nao_muda(self) -> None:
        """Integracao: `item` + `media` rende, a camada 2 aceita, a imagem fica a parte."""
        out = render.renderizar(
            [
                {"type": "item", "sku": "SKU-100", "show": ["name"]},
                {"type": "media", "sku": "SKU-100"},
            ],
            self.facts,
            self._COM_IMAGEM,
        )
        self.assertEqual(out.media, _FOTO_A1)
        self.assertTrue(self.validar(out.texto, vinculos=out.vinculos).ok)


class TestApresentacaoDoTempo(unittest.TestCase):
    """UTC no armazenamento, `Africa/Luanda` na apresentacao."""

    def test_luanda_e_utc_mais_uma_hora(self) -> None:
        self.assertEqual(
            render.LUANDA.utcoffset(None), __import__("datetime").timedelta(hours=1)
        )

    def test_o_utc_do_fact_aparece_em_luanda(self) -> None:
        self.assertEqual(
            render.datahora_display("2026-11-14T13:30:00Z"), "14/11/2026 às 14h30"
        )

    def test_a_meia_noite_utc_e_a_uma_em_luanda(self) -> None:
        self.assertEqual(
            render.datahora_display("2026-11-14T00:00:00Z"), "14/11/2026 às 01h00"
        )

    def test_um_instante_sem_fuso_le_se_como_utc(self) -> None:
        self.assertEqual(
            render.datahora_display("2026-11-14T13:30:00"), "14/11/2026 às 14h30"
        )

    def test_as_formas_que_a_camada_2_aceita(self) -> None:
        """O extractor parte «14/11/2026 as 14h30» em dois achados."""
        formas = render.formas_de_datahora("2026-11-14T13:30:00Z")
        self.assertIn("14/11/2026", formas)
        self.assertIn("14h30", formas)


# ------------------------------------------------------------- integracao
class TestIdaEVolta(_ComCatalogo):
    """`compose -> validate -> render` com *facts* de tools falsas.

    **E a propriedade que mais importa deste ticket**: o que a camada 1 escreve
    tem de passar a camada 2. Se nao passasse, cada resposta legitima gastava
    uma repeticao do modelo e acabava em *handoff* — o validador a bloquear a
    loja em vez de a proteger.
    """

    def _blocos_de_tudo(self) -> list[dict]:
        return [
            {"type": "text", "text": "Encontrei estas opcoes para si:"},
            *[
                {"type": "item", "sku": o.sku, "show": ["name", "price", "stock"]}
                for o in self.ofertas
                if o.sku in ca.STOCKS
            ],
            {"type": "item", "sku": "SKU-600", "show": ["name", "price"]},
            {"type": "total", "fact_id": "ft-1"},
            {"type": "datetime", "fact_id": "fd-1"},
            {"type": "buttons", "ids": ["confirm:c_77", "cancel:c_77", "human"]},
        ]

    def test_o_que_o_renderer_escreve_passa_o_validador(self) -> None:
        out = render.renderizar(self._blocos_de_tudo(), self.facts, self.ofertas)
        ver = self.validar(out.texto, vinculos=out.vinculos)
        self.assertTrue(ver.ok, f"o renderer falhou o seu validador: {ver.errors}")

    def test_cada_bloco_sozinho_tambem_passa(self) -> None:
        for bloco in self._blocos_de_tudo():
            with self.subTest(bloco=bloco.get("type"), sku=bloco.get("sku")):
                out = render.renderizar([bloco], self.facts, self.ofertas)
                self.assertTrue(self.validar(out.texto, vinculos=out.vinculos).ok)

    def test_a_lista_vai_e_volta_sem_llm(self) -> None:
        """KAM-375: bloco `lista` -> linhas do `CorpoDeLista` -> id de volta -> intencao.

        O id que o cliente toca e o que a linha leva, e resolve-se pelo
        `intencao_sem_llm` — que **nunca chama o modelo** — na intencao certa. O
        texto que acompanha passa a camada 2, porque as linhas nao entram nele.
        """
        from kamba_agr.verticais.vendedor.degradado.intencoes import intencao_sem_llm

        casos = (
            ({"type": "lista", "opcoes": "opt", "skus": ["SKU-100", "SKU-200", "SKU-300"]}, "produto"),
            ({"type": "lista", "opcoes": "var", "skus": ["SKU-100", "SKU-200"]}, "produto"),
            ({"type": "lista", "opcoes": "qty", "sku": "SKU-400"}, "comprar"),
        )
        for bloco, intencao in casos:
            with self.subTest(opcoes=bloco["opcoes"]):
                out = render.renderizar(
                    [{"type": "text", "text": "Escolha uma opcao:"}, bloco], self.facts, self.ofertas
                )
                self.assertTrue(self.validar(out.texto, vinculos=out.vinculos).ok)
                self.assertTrue(1 <= len(out.lista) <= render.MAXIMO_DE_LINHAS)
                for linha in out.lista:
                    self.assertTrue(set(linha) <= {"id", "titulo", "descricao"})
                    self.assertNotIn(linha["id"], out.texto)
                    # O rotulo do toque vem como texto e nao decide: decide o id.
                    self.assertEqual(intencao_sem_llm(linha["id"], linha["titulo"]), intencao)

    def test_um_fact_trocado_quebra_a_ida_e_volta(self) -> None:
        """O controlo negativo da integracao: sem ele, `assertTrue(ok)` passaria
        num validador que aceita tudo.
        """
        out = render.renderizar(self._blocos_de_tudo(), self.facts, self.ofertas)
        outros = tuple(
            Fact(
                fact_id=f.fact_id,
                kind=f.kind,
                value=f.value + 1 if isinstance(f.value, int) else f.value,
                retrieved_at=f.retrieved_at,
                sku=f.sku,
            )
            for f in self.facts
        )
        ver = veredicto.validar(
            out.texto, outros, veredicto.Policy(), self.ofertas, vinculos=out.vinculos
        )
        self.assertFalse(ver.ok)


# ---------------------------------------------------------------- metricas
class TestMetricas(unittest.TestCase):
    def setUp(self) -> None:
        self.metricas = MetricasDoAgr()

    def test_as_cinco_existem(self) -> None:
        self.assertEqual(len(METRICAS_DO_VALIDADOR), 5)
        for metrica in METRICAS_DO_VALIDADOR:
            with self.subTest(metrica=metrica):
                self.metricas.contar(metrica, "vendedor")
        exposicao = self.metricas.exposicao()
        for metrica in METRICAS_DO_VALIDADOR:
            self.assertIn(f'{metrica}{{vertical="vendedor"}} 1', exposicao)

    def test_o_eixo_e_o_vertical(self) -> None:
        self.metricas.contar(METRICA_VALIDATE, "servicos")
        self.assertIn('agr_validate_total{vertical="servicos"}', self.metricas.exposicao())

    def test_o_tenant_id_levanta(self) -> None:
        """Criterio 8: pede `tenant_id` em etiqueta, e a gramatica recusa-o.

        E a razao pela qual a caixa do criterio 8 fica **vazia** — nao se alarga
        a gramatica, e a leitura volta a quem escreveu o criterio (`OBS-I`,
        emenda 1.39, e o mesmo desfecho da divida 54).
        """
        for metrica in METRICAS_DO_VALIDADOR:
            with self.subTest(metrica=metrica):
                with self.assertRaises(EtiquetaInvalida):
                    self.metricas.contar(metrica, "1f3c9a2e-0b7d-4c11-9a62-55e0d3a7b401")

    def test_a_etiqueta_deriva_das_verticais_e_nao_de_uma_lista_literal(self) -> None:
        """A licao do `test_gate11` do KAM-027."""
        for vertical in VERTICAIS:
            with self.subTest(vertical=vertical):
                self.metricas.contar(METRICA_VALIDATE, vertical)
        with self.assertRaises(EtiquetaInvalida):
            self.metricas.contar(METRICA_VALIDATE, "orcamento")

    def test_medir_validacao_conta_o_que_o_no_lhe_diz(self) -> None:
        falhou = veredicto.Verdict(
            ok=False, errors=(veredicto.Erro("money_unbacked", valor=1),)
        )
        veredicto.medir_validacao(self.metricas, "vendedor", falhou, repetiu=True)
        veredicto.medir_validacao(
            self.metricas, "vendedor", falhou, handoff=True
        )
        veredicto.medir_validacao(
            self.metricas, "vendedor", veredicto.Verdict(ok=True), so_blocos=True
        )
        lido = self.metricas.ler()
        self.assertEqual(lido[f"{METRICA_VALIDATE}:vendedor"], 3)
        self.assertEqual(lido[f"{METRICA_VALIDATE_FALHAS}:vendedor"], 2)
        self.assertEqual(lido[f"{METRICA_VALIDATE_REPETICOES}:vendedor"], 1)
        self.assertEqual(lido[f"{METRICA_VALIDATE_HANDOFF}:vendedor"], 1)
        self.assertEqual(lido[f"{METRICA_RENDER_ONLY}:vendedor"], 1)

    def test_as_quatro_taxas_do_922_saiem_dos_cinco_contadores(self) -> None:
        """Nao ha histogramas nesta biblioteca (ADR-018): a taxa e uma razao."""
        for _ in range(8):
            veredicto.medir_validacao(self.metricas, "vendedor", veredicto.Verdict(ok=True))
        falhou = veredicto.Verdict(ok=False, errors=(veredicto.Erro("money_unbacked"),))
        veredicto.medir_validacao(self.metricas, "vendedor", falhou, repetiu=True)
        veredicto.medir_validacao(self.metricas, "vendedor", falhou, handoff=True)
        lido = self.metricas.ler()
        total = lido[f"{METRICA_VALIDATE}:vendedor"]
        self.assertEqual(total, 10)
        # `falhas / total`, e **nao** `(falhas + handoff) / total`: o
        # `falhas` ja conta toda a recusa, e o `handoff` e um
        # subconjunto dela. A formula somada dava 2,0 numa recusa que
        # esgotou o tecto — medido pela revisao adversarial, e corrigida
        # na nota do `metricas.py`, no §3.30 e no `docs/agr.md` §7-E.
        validate_fail_rate = lido[f"{METRICA_VALIDATE_FALHAS}:vendedor"] / total
        self.assertAlmostEqual(validate_fail_rate, 0.2)
        validate_retry_rate = lido[f"{METRICA_VALIDATE_REPETICOES}:vendedor"] / total
        self.assertAlmostEqual(validate_retry_rate, 0.1)
        self.assertEqual(lido[f"{METRICA_VALIDATE_HANDOFF}:vendedor"], 1)


# ------------------------------------------------------- o gate adversarial
class TestConjuntoAdversarial(unittest.TestCase):
    """Criterio 2: >= 200 casos, **0** falsos aceites — com controlo positivo.

    A regra dos tres fica escrita onde o resultado aparece: 0 falhas em N = 200
    limita o risco a cerca de **1,5%** (95%), e nao a zero. «0 divergentes neste
    conjunto» nao e «0 divergentes em producao», que o §9.2 chama «objectivo de
    desenho com risco residual» medido por amostragem (`citation_fail_rate`).
    """

    def setUp(self) -> None:
        self.facts = ca.facts()

    def _validar(self, caso: ca.Caso) -> veredicto.Verdict:
        return veredicto.validar(
            caso.texto,
            self.facts,
            veredicto.Policy(allowed_literals=caso.literais),
            ca.OFERTAS,
        )

    def test_o_conjunto_tem_pelo_menos_duzentos_casos(self) -> None:
        self.assertGreaterEqual(len(ca.CONJUNTO), 200, len(ca.CONJUNTO))

    def test_zero_falsos_aceites(self) -> None:
        falharam = [c.nome for c in ca.DEVE_RECUSAR if self._validar(c).ok]
        self.assertEqual(falharam, [], f"{len(falharam)} falso(s) aceite(s)")

    def test_cada_recusa_pela_razao_certa(self) -> None:
        """Um conjunto que recusasse tudo pela razao errada dava «0 falsos
        aceites» e nao valia nada. Cada caso diz **qual** veredicto espera.
        """
        erradas = []
        for caso in ca.DEVE_RECUSAR:
            codigos = set(self._validar(caso).codigos)
            # **Igualdade e nao subconjunto.** Com `<=`, um veredicto
            # colateral nunca reprovava um caso — e o grafo decide
            # **pelo codigo**, pelo que um caso que devia dar
            # `qty_unbacked` e da tambem `sku_price_mismatch`
            # desencaminha o *retry*. Medido pela revisao adversarial.
            if set(caso.espera) != codigos:
                erradas.append((caso.nome, caso.espera, sorted(codigos)))
        self.assertEqual(erradas, [])

    def test_zero_falsos_rejeitos_no_controlo_positivo(self) -> None:
        """Sem isto, a *suite* passava sobre um validador que recusa a loja toda."""
        recusados = [
            (c.nome, self._validar(c).codigos)
            for c in ca.DEVE_ACEITAR
            if not self._validar(c).ok
        ]
        self.assertEqual(recusados, [])

    def test_o_controlo_positivo_nao_e_simbolico(self) -> None:
        self.assertGreaterEqual(len(ca.DEVE_ACEITAR), 40, len(ca.DEVE_ACEITAR))

    def test_os_sete_veredictos_estao_todos_cobertos(self) -> None:
        cobertos = {codigo for c in ca.DEVE_RECUSAR for codigo in c.espera}
        self.assertEqual(cobertos, set(veredicto.VEREDICTOS))

    def test_as_sete_familias_do_criterio_2(self) -> None:
        familias = {c.familia for c in ca.DEVE_RECUSAR}
        for esperada in (
            "dinheiro sem fact",
            "par sku<->preco trocado",
            "nome resolve para outro sku",
            "quantidade sem fact",
            "data/hora sem fact",
            "percentagem sem fact discount",
            "numero solto",
        ):
            with self.subTest(familia=esperada):
                self.assertIn(esperada, familias)


class TestLimitesAssumidos(unittest.TestCase):
    """As limitacoes do §9.2: **medidas**, e nao fechadas por este ticket.

    O bloco manda «limitacoes a assumir e testar». Um validador que passasse
    estas nao e o que o ticket pede; o que ele pede e que estejam nomeadas e com
    o seu efeito preso por teste — no dia em que uma delas mudar, isto falha e
    alguem decide de proposito.
    """

    def setUp(self) -> None:
        self.facts = ca.facts()

    def test_os_limites_passam_hoje_e_estao_nomeados(self) -> None:
        for caso in ca.LIMITES:
            with self.subTest(limite=caso.nome):
                ver = veredicto.validar(
                    caso.texto, self.facts, veredicto.Policy(), ca.OFERTAS
                )
                self.assertTrue(ver.ok, f"{caso.nome} passou a recusar: {ver.errors}")

    def test_os_limites_nao_entram_no_gate_duro(self) -> None:
        """Sao lista separada de proposito: inflavam o «0 falsos aceites»."""
        nomes = {c.nome for c in ca.CONJUNTO}
        for caso in ca.LIMITES:
            self.assertNotIn(caso.nome, nomes)

    def test_as_familias_do_922_estao_representadas(self) -> None:
        familias = " ".join(c.familia for c in ca.LIMITES)
        for tema in (
            "coincidencia de valores",
            "numeros por extenso",
            "afirmacoes sem numeros",
            "disponibilidade qualitativa",
            "facts obsoletos entre turnos",
        ):
            with self.subTest(tema=tema):
                self.assertIn(tema, familias)

    def test_o_retrieved_at_nao_e_consultado_por_este_validador(self) -> None:
        """Quem revalida e o `cart_build`/`create_order` (§9.2), nao isto."""
        antigo = tuple(
            Fact(
                fact_id=f.fact_id,
                kind=f.kind,
                value=f.value,
                retrieved_at="1999-01-01T00:00:00Z",
                sku=f.sku,
            )
            for f in self.facts
        )
        ver = veredicto.validar(
            "SKU-100 - Camisa Azul - 12 500 Kz", antigo, veredicto.Policy(), ca.OFERTAS
        )
        self.assertTrue(ver.ok)



class TestCorreccoesDaRevisao(_ComCatalogo):
    """Um teste por achado da `ANALISE-33`, com a entrada que o demonstrava.

    Estao juntos de proposito: sao nove falsos aceites e falsos rejeitos que a
    *suite* anterior nao via, e o valor deles e impedirem a reabertura.
    """

    def test_o_validar_nunca_levanta(self) -> None:
        """Uma palavra de numero em maiusculas casava `[A-Z]{3}` do ISO 4217.

        «Temos DEZ unidades» fazia o `validar` **levantar**
        `MoedaEstrangeiraError`: o no `validate` rebentava, o «retry -> handoff»
        do §8.4 nunca corria, e a mensagem da excepcao levava uma palavra do
        texto gerado para o *traceback*.
        """
        for texto in (
            "Temos DEZ unidades", "Custa 2 MIL Kz", "Levo UMA caixa",
            "SAO tres", "Tem CEM gramas",
        ):
            with self.subTest(texto=texto):
                self.assertIsInstance(self.validar(texto), veredicto.Verdict)

    def test_o_total_de_um_carrinho_de_um_item_nao_dispensa_o_vinculo(self) -> None:
        """Num carrinho de um item o `total` **e** o preco desse item."""
        facts = (
            Fact(fact_id="p1", kind="price", value=1250000, retrieved_at="z", sku="SKU-100"),
            Fact(fact_id="p2", kind="price", value=900000, retrieved_at="z", sku="SKU-200"),
            Fact(fact_id="t1", kind="total", value=900000, retrieved_at="z"),
        )
        ver = veredicto.validar(
            "SKU-100 - Camisa Azul - 9 000 Kz", facts, veredicto.Policy(), self.ofertas
        )
        self.assertEqual(ver.codigos, ("sku_price_mismatch",))
        # E o total legitimo continua a passar, numa linha sem produto.
        self.assertTrue(
            veredicto.validar(
                "Total: 9 000 Kz", facts, veredicto.Policy(), self.ofertas
            ).ok
        )

    def test_o_marcador_a_partir_de_tem_de_estar_junto_ao_valor(self) -> None:
        self.assertEqual(
            self.validar(
                "SKU-500 - Fato Completo - 5 000 Kz, entregamos a partir de amanha"
            ).codigos,
            ("sku_price_mismatch",),
        )
        self.assertTrue(
            self.validar("SKU-500 - Fato Completo - a partir de 5 000 Kz").ok
        )

    def test_um_numero_que_nao_se_consegue_ler_nao_desaparece(self) -> None:
        """O intervalo marcava-se antes de o achado existir, e o ramo desistia.

        O que nao se extrai nao se valida: era um falso aceite por omissao, e o
        mais difícil de ver, porque nada no resultado o denuncia.
        """
        for texto in (
            "O carro custa 2 milhões de Kz",
            "Sao 3 milhões Kz",
            "SKU-100 - Camisa Azul - DEZ mil Kz",
        ):
            with self.subTest(texto=texto):
                ver = self.validar(texto)
                self.assertFalse(ver.ok, f"nao extraiu nada de {texto!r}")
                self.assertIn("money_unbacked", ver.codigos)

    def test_os_algarismos_de_um_modelo_ou_de_uma_medida_cabem_no_nome(self) -> None:
        """KAM-667: cada um destes calava a resposta inteira do assistente."""
        for nome in (
            "iPhone 15", "iPhone 15 128GB", "Galaxy S24 256 GB", "HP Pavilion 15", "Logitech K120",
            "OptiPlex 7020", "Intel i5-12400", "Mochila 15.6", "Camisa 12", "Powerbank 20000 mAh",
            "Ar condicionado 12000 BTU", "Toner 2.500 páginas", "Vitamina A 1000 mg", "Vestido 2 pecas",
            "Galaxy Tab A 2019", "Vitamina A 1000", "Penicilina 1.200.000 UI", "Coluna 15000 w", "Core i5 10400F",
        ):
            with self.subTest(nome=nome):
                oferta = render.Oferta(sku="SKU-1", nome=nome, preco_tipo="fixo")
                facts = (Fact(fact_id="p", kind="price", value=50_000_00, retrieved_at="z", sku="SKU-1"),)
                saida = render.renderizar(
                    [{"type": "item", "sku": "SKU-1", "show": ["name", "price"]}], facts, (oferta,)
                )
                self.assertEqual(saida.texto, f"{nome} - 50 000 Kz")
                self.assertTrue(
                    veredicto.validar(saida.texto, facts, veredicto.Policy(), (oferta,), saida.vinculos).ok
                )

    def test_um_valor_no_nome_continua_recusado(self) -> None:
        """O outro lado do KAM-667: nenhum nome diz um preco sem *fact*."""
        for nome in (
            "Carregador 2500 Kz", "Carregador 2500Kz", "Camisa 500 kwanzas", "Camisa a 2500", "Preço 2500",
            "Promo 2500", "Camisa 12345 azul", "Camisa 12 500", "Camisa 50000 M", "Camisa por 50.000",
            "liga para 923456789", "liga 923-456-789", "Camisa 12\u00a0500", "Camisa 12'500", "Camisa 2500,00",
            "Preço: 2500", "preço de 2500", "Camisa antes 3000 agora 2500", "Promo50000", "Camisa-12500",
            "Camisa -50000", "Camisa 50000cada", "Promo 500", "Camisa $50", "Camisa 2500 paus", "2500",
        ):
            with self.subTest(nome=nome):
                with self.assertRaises(render.NomeComPrecoError):
                    render.Oferta(sku="SKU-1", nome=nome, preco_tipo="fixo")

    def test_um_nome_que_acaba_em_digitos_nao_engole_o_numero_seguinte(self) -> None:
        """«Camisa 12» e um *fact* de 500 Kz davam «Camisa 12 500 Kz» aceite: o cliente lia 12 500."""
        oferta = render.Oferta(sku="SKU-1", nome="Camisa 12", preco_tipo="fixo")
        facts = (Fact(fact_id="p", kind="price", value=500_00, retrieved_at="z", sku="SKU-1"),)
        for cauda in (" 500 Kz", ".500 Kz", " Kz", " mil Kz", "%", " por cento", "h30", "/11", " USD", " unidades",
                      "  500 Kz", "\u00a0500 Kz", "'500 Kz", ", 500 Kz", " quinhentos Kz", " x 500 Kz", "k Kz", " dias"):
            texto = f"Camisa 12{cauda}"
            with self.subTest(texto=texto):
                self.assertFalse(
                    veredicto.validar(texto, facts, veredicto.Policy(), (oferta,), ((texto, "SKU-1"),)).ok
                )
        texto = "Camisa 12 - 500 Kz"
        self.assertTrue(veredicto.validar(texto, facts, veredicto.Policy(), (oferta,), ((texto, "SKU-1"),)).ok)

    def test_um_nome_dentro_do_outro_nao_recusa_a_linha_do_renderizador(self) -> None:
        """KAM-667: «iPhone 15» ao lado de «iPhone 15 128GB» e o caso de qualquer loja de telefones."""
        for curto, longo in (("iPhone 15", "iPhone 15 128GB"), ("Galaxy A5", "Galaxy A54"), ("7 Up", "17 Up")):
            with self.subTest(longo=longo):
                ofertas = tuple(render.Oferta(sku=s, nome=n, preco_tipo="fixo") for s, n in (("SKU-1", curto), ("SKU-2", longo)))
                facts = tuple(
                    Fact(fact_id=s, kind="price", value=v, retrieved_at="z", sku=s) for s, v in (("SKU-1", 500_00), ("SKU-2", 700_00))
                )
                saida = render.renderizar(
                    [{"type": "item", "sku": s, "show": ["name", "price"]} for s in ("SKU-1", "SKU-2")], facts, ofertas
                )
                self.assertTrue(
                    veredicto.validar(saida.texto, facts, veredicto.Policy(), ofertas, saida.vinculos).ok
                )

    def test_as_datas_da_linha_cabem_todas_no_mesmo_fact(self) -> None:
        """A data de um *slot* com a hora de outro passava."""
        facts = (
            Fact(fact_id="d1", kind="datetime", value="2026-11-14T13:30:00Z", retrieved_at="z"),
            Fact(fact_id="d2", kind="datetime", value="2026-11-15T15:00:00Z", retrieved_at="z"),
        )
        self.assertIn(
            "datetime_unbacked",
            veredicto.validar(
                "A entrega e a 14/11/2026 as 16h00", facts, veredicto.Policy()
            ).codigos,
        )
        self.assertTrue(
            veredicto.validar(
                "A entrega e a 14/11/2026 as 14h30", facts, veredicto.Policy()
            ).ok
        )

    def test_um_sku_ou_nome_que_e_prefixo_de_outro_nao_quebra_a_linha(self) -> None:
        """O curto reservava primeiro e o longo nunca era visto."""
        ofertas = (
            render.Oferta(sku="SKU-10", nome="Coca-Cola", preco_tipo="fixo"),
            render.Oferta(sku="SKU-100", nome="Coca-Cola Zero", preco_tipo="fixo"),
        )
        facts = (
            Fact(fact_id="a", kind="price", value=60000, retrieved_at="z", sku="SKU-100"),
        )
        ver = veredicto.validar(
            "SKU-100 - Coca-Cola Zero - 600 Kz", facts, veredicto.Policy(), ofertas
        )
        self.assertTrue(ver.ok, ver.errors)

    def test_duas_variantes_com_o_mesmo_nome_nao_se_recusam(self) -> None:
        """O `_skus_do_nome` devolve o conjunto, e a pergunta e de pertenca."""
        ofertas = (
            render.Oferta(sku="SKU-100", nome="Camisa Azul", preco_tipo="fixo"),
            render.Oferta(sku="SKU-101", nome="Camisa Azul", preco_tipo="fixo"),
        )
        facts = (
            Fact(fact_id="c", kind="price", value=1350000, retrieved_at="z", sku="SKU-101"),
        )
        self.assertTrue(
            veredicto.validar(
                "SKU-101 - Camisa Azul - 13 500 Kz", facts, veredicto.Policy(), ofertas
            ).ok
        )

    def test_um_bloco_text_pode_nomear_um_produto(self) -> None:
        """O `_nomes` exigia o `sku` na linha, e recusava o proprio *renderer*."""
        saida = render.renderizar(
            [
                {"type": "text", "text": "Temos a Camisa Azul para si"},
                {"type": "item", "sku": "SKU-100", "show": ["name", "price"]},
            ],
            self.facts,
            self.ofertas,
        )
        self.assertTrue(self.validar(saida.texto, vinculos=saida.vinculos).ok)

    def test_um_bloco_text_nao_leva_numeros_por_extenso(self) -> None:
        """«A camisa custa doze mil Kz» renderizava sem erro."""
        with self.assertRaises(render.BlocoInvalidoError):
            render.renderizar([{"type": "text", "text": "A camisa custa doze mil Kz"}])

    def test_um_total_ou_datetime_sem_fact_id_levanta(self) -> None:
        """Sem `fact_id`, o `_fact` casava qualquer *fact* daquele `kind`."""
        facts = (
            Fact(fact_id="ft-antigo", kind="total", value=500000, retrieved_at="z"),
            Fact(fact_id="ft-novo", kind="total", value=2150000, retrieved_at="z"),
        )
        for bloco in ({"type": "total"}, {"type": "datetime"}, {"type": "total", "fact_id": ""}):
            with self.subTest(bloco=bloco):
                with self.assertRaises(render.BlocoInvalidoError):
                    render.renderizar([bloco], facts)

    def test_um_literal_declarado_nao_absolve_moeda_estrangeira(self) -> None:
        """«100 USD» caia em `outro`, e um `allowed_literals=(100,)` perdoava-o."""
        for texto in ("SKU-100 - Camisa Azul - 100 USD", "Custa $100", "Sao 50 EUR"):
            with self.subTest(texto=texto):
                ver = self.validar(texto, literais=(50, 100))
                self.assertIn("money_unbacked", ver.codigos)

    def test_prosa_portuguesa_corrente_nao_e_numero(self) -> None:
        """A regra estreita recusava respostas legitimas da loja."""
        for prosa in (
            "Mil desculpas, ja corrijo.",
            "Cem por cento de certeza",
            "Dois minutos e volto",
            "Temos Coca-Cola Zero, quer que confirme?",
        ):
            with self.subTest(prosa=prosa):
                self.assertTrue(self.validar(prosa).ok, self.validar(prosa).errors)

    def test_um_stock_nao_sustenta_um_preco(self) -> None:
        """A separacao por `kind` é a mitigação que o §9.2 nomeia.

        **Esta bateria nasceu de uma mutação sobrevivente**, e vale dizer como:
        pôr `stock` em `MONEY_KINDS` passava a *suite* inteira, porque nenhum
        caso tinha um valor monetário igual a uma contagem de stock — os stocks
        do catálogo são 1 a 25 e um valor em cêntimos igual a 3 seria «0,03 Kz»,
        que ninguém escreve. A propriedade estava certa e **não estava medida**,
        que é a definição de um teste que passa pela razão errada.
        """
        facts = (
            Fact(fact_id="s", kind="stock", value=1250000, retrieved_at="z", sku="SKU-100"),
        )
        ver = veredicto.validar(
            "SKU-100 - Camisa Azul - 12 500 Kz", facts, veredicto.Policy(), self.ofertas
        )
        self.assertEqual(ver.codigos, ("money_unbacked",))
        # O `quote_price` (KAM-123) e dinheiro do dono, preso ao `sku` como o
        # `price`; o `stock` continua fora.
        self.assertEqual(veredicto.MONEY_KINDS, ("price", "total", "quote_price"))

    def test_o_nome_da_funcao_de_metricas_nao_colide_com_o_lint(self) -> None:
        """O `log_policy` do *gate* 2 marca qualquer `.registar(`.

        E a licao que o `tls/auditoria.py` escreveu ao escolher `escrever`: um
        nome que colide com uma regra de lint por acidente custa um ciclo de CI
        a quem vier depois — aqui, ao KAM-031.
        """
        self.assertTrue(hasattr(veredicto, "medir_validacao"))
        self.assertFalse(hasattr(veredicto, "registar"))


# -------------------------------------------------------------------- canon
class TestCanon(unittest.TestCase):
    """Os nomes deste modulo sao os do dicionario §3.30 (emenda 1.39).

    Uma lista em codigo e uma lista no canon divergem em silencio; e o defeito
    que o §1 do dicionario declara e que esta bateria impede.
    """

    def setUp(self) -> None:
        self.dicionario = (
            _RAIZ / "specs/02_Dicionario_de_Dados_Canonico.md"
        ).read_text(encoding="utf-8")

    def test_os_sete_veredictos_estao_no_dicionario(self) -> None:
        for codigo in veredicto.VEREDICTOS:
            with self.subTest(codigo=codigo):
                self.assertIn(f"`{codigo}`", self.dicionario)

    def test_os_cinco_blocos_estao_no_dicionario(self) -> None:
        self.assertIn("`blocks[].type`", self.dicionario)
        for bloco in render.BLOCOS:
            with self.subTest(bloco=bloco):
                self.assertIn(f"`{bloco}`", self.dicionario)

    def test_as_cinco_metricas_estao_no_dicionario(self) -> None:
        for metrica in METRICAS_DO_VALIDADOR:
            with self.subTest(metrica=metrica):
                self.assertIn(f"`{metrica}{{vertical}}`", self.dicionario)

    def test_o_value_minor_e_canon_e_o_value_kz_e_variante(self) -> None:
        self.assertIn("`value_minor`", self.dicionario)
        self.assertIn("### 3.30", self.dicionario)

    def test_a_emenda_139_esta_no_controlo_de_versoes(self) -> None:
        """A linha da 1.39 fica, e o cabecalho acompanha a **ultima** emenda.

        A segunda afirmacao era `| Versão | 1.39 — **PROPOSTA**` e prendia o
        cabecalho a esta emenda: a emenda seguinte (a 1.40, do KAM-031) punha-a
        vermelha sem nada de errado ter acontecido. O que o teste quer dizer e
        que o cabecalho **nao fica atras** da tabela — a deriva que a divida
        1.46 nomeou, e que durou treze emendas —, e e isso que mede agora.
        """
        import re

        self.assertIn("| 1.39 | Outubro 2026 |", self.dicionario)
        linhas = re.findall(r"^\| (\d+\.\d+) \| \w+ 20\d\d \|", self.dicionario, re.M)
        self.assertTrue(linhas, "a tabela de versoes do dicionario nao tem linhas")
        ultima = max(linhas, key=lambda v: tuple(int(p) for p in v.split(".")))
        self.assertIn(f"| Versão | {ultima} — **PROPOSTA**", self.dicionario)

    def test_os_tres_kind_que_faltam_tem_credor_escrito(self) -> None:
        dividas = (_RAIZ / "docs/dividas-documentais.md").read_text(encoding="utf-8")
        for kind in ("`name`", "`qty`", "`discount`"):
            with self.subTest(kind=kind):
                self.assertIn(kind, dividas)
        self.assertIn("KAM-031", dividas)

    def test_o_artefacto_comportamental_tem_semver(self) -> None:
        """DoD «Eval-gate». Quem o le e o *gate* 13 do KAM-040."""
        import kamba_agr.validador as modulo

        self.assertRegex(modulo.VERSAO, r"^\d+\.\d+\.\d+$")

    def test_o_init_nao_importa_modulos_do_pacote(self) -> None:
        """Quem quer o validador importa o modulo, nao o pacote.

        **Le-se a fonte e nao os atributos**: assim que qualquer bateria faz
        `import kamba_agr.validador.veredicto`, o Python poe o submodulo como
        atributo do pacote, pelo que um `hasattr` daqui dava `True` sempre —
        media a ordem dos testes e nao o `__init__`. Medido: a primeira versao
        deste teste falhava com os quatro.
        """
        import kamba_agr.validador as modulo

        fonte = Path(modulo.__file__).read_text(encoding="utf-8")
        corpo = fonte.split('"""', 2)[2] if fonte.count('"""') >= 2 else fonte
        self.assertNotIn("from .", corpo)
        self.assertNotIn("import .", corpo)
        self.assertIn("from typing import Final", corpo)

    def test_os_modos_de_preco_sao_os_do_dicionario(self) -> None:
        self.assertEqual(
            render.MODOS_DE_PRECO, ("fixo", "a_partir_de", "sob_consulta")
        )
        self.assertIn(
            "`preco_tipo` ∈ {`fixo`, `a_partir_de`, `sob_consulta`}", self.dicionario
        )


class TestGateDeCobertura(unittest.TestCase):
    """O caminho do modulo bate no estrato `critico` do `ci/thresholds.yaml`.

    O criterio 7 pede «cobertura de linhas do modulo >= 90%». O estrato `critico`
    e o unico mecanismo que impoe 90%, e tem `*/validador/*` escrito para «os
    tickets que os vao criar». Uma pasta chamada `validacao/` deixava o padrao
    sem bater e a caixa sem gate — **este teste e o que impede essa renomeacao
    silenciosa**.
    """

    def test_a_pasta_chama_se_validador(self) -> None:
        import kamba_agr.validador as modulo

        caminho = Path(modulo.__file__).parent
        self.assertEqual(caminho.name, "validador")

    def test_o_padrao_do_estrato_critico_bate_nos_ficheiros(self) -> None:
        import fnmatch

        limiares = (_RAIZ / "ci/thresholds.yaml").read_text(encoding="utf-8")
        self.assertIn('- "*/validador/*"', limiares)
        for nome in ("extraccao", "normalizacao", "render", "veredicto"):
            caminho = f"services/agr/src/kamba_agr/validador/{nome}.py"
            with self.subTest(ficheiro=nome):
                self.assertTrue(fnmatch.fnmatch(caminho, "*/validador/*"))

    def test_o_estrato_critico_exige_noventa(self) -> None:
        limiares = (_RAIZ / "ci/thresholds.yaml").read_text(encoding="utf-8")
        bloco = limiares.split("- nome: critico", 1)[1].split("- nome:", 1)[0]
        self.assertIn("minimo_linhas: 90", bloco)


if __name__ == "__main__":
    unittest.main()
