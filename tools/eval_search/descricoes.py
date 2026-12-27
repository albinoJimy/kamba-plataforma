"""As perguntas por descricao: o cliente diz para que serve, e nao como se chama (KAM-415).

**100% sinteticas**, como o `golden_search` (ADR-018, ADR-L012): escritas por um agente sobre os mesmos
cinco catalogos, **antes** de se ver a resposta de qualquer modelo, com o portugues que se escreve no
WhatsApp em Angola. Nenhuma vem de um cliente, e falta um falante a rever as palavras.

Tres grupos, e cada um mede uma coisa:

* `descricao`: o cliente descreve («algo para guardar comida fria»). A loja tem o artigo.
* `regional`: usa outra palavra para ele («geleira», «gasosa»). A loja tem o artigo.
* `nao_ha`: a loja nao tem o que ele pede, e **a resposta certa e nenhuma**. Metade pede uma coisa
  vizinha das que ela tem («fato de banho» numa loja com fatos de treino), que e onde uma pesquisa por
  parecenca erra com ar de certeza.

Ha mais dois conjuntos, as `cegas()`: 150 perguntas cada um, sobre seis lojas que nao sao estas, escritas por
outro agente que nao viu a lista de usos nem estas perguntas. **So a primeira corrida sobre cada um e cega**, e e
essa que a evidencia do ticket cita; depois dela a lista corrigiu-se com o que falhou, e hoje servem de regressao.

Os `certos` sao todos os que respondem ao pedido: um que la nao esteja conta como erro.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final

from .dataset import DADOS, DEV, divisao_de

DESCRICAO: Final = "descricao"
REGIONAL: Final = "regional"
NAO_HA: Final = "nao_ha"


@dataclass(frozen=True)
class Descricao:
    qid: str
    catalogo: str
    grupo: str
    texto: str
    certos: tuple[str, ...] = ()

    @property
    def dev(self) -> bool:
        """A divisao do `golden_search`: so a `dev` afina."""
        return divisao_de(self.qid) == DEV


_FONTE: Final[dict[str, dict[str, tuple[tuple[str, str], ...]]]] = {
    "electro-v1": {
        DESCRICAO: (
            ("algo para guardar comida fria", "frigorifico-250l frigorifico-350l frigorifico-combinado frigorifico-minibar arca-200l arca-300l"),
            ("preciso de uma coisa para refrescar o quarto", "ventoinha-pe ventoinha-mesa ventoinha-tecto ar-condicionado-9000 ar-condicionado-12000"),
            ("tem alguma coisa para quando falta a luz", "gerador-2-5kva gerador-5kva lampada-recarregavel candeeiro-solar powerbank-20000"),
            ("aparelho para passar a roupa", "ferro-engomar"),
            ("algo para aquecer a comida rápido", "micro-ondas-20l micro-ondas-grill"),
            ("quero uma coisa para ouvir música na praia", "coluna-bt auscultadores-bt auriculares-fio"),
            ("preciso fazer sumo em casa", "liquidificadora"),
            ("para ferver água", "chaleira-eletrica fogao-4-bocas fogao-2-bocas fogao-eletrico"),
            ("algo que proteja os aparelhos quando a corrente sobe e desce", "estabilizador-1000"),
            ("quero ver a bola em casa num ecrã grande", "televisor-55 televisor-43 televisor-32"),
            ("carregar o telefone na rua sem tomada", "powerbank-20000"),
            ("coisa para congelar peixe", "arca-200l arca-300l frigorifico-combinado frigorifico-250l frigorifico-350l"),
            ("para bater massa de bolo", "batedeira liquidificadora"),
            ("ligar vários aparelhos na mesma tomada", "extensao-4"),
            ("telefone barato só para ligar para a minha mãe", "telemovel-basico"),
        ),
        REGIONAL: (
            ("tem geleira?", "frigorifico-250l frigorifico-350l frigorifico-combinado frigorifico-minibar"),
            ("quanto está o plasma", "televisor-32 televisor-43 televisor-55"),
            ("telelé bom", "telemovel-a10 telemovel-a20 telemovel-x5 telemovel-basico"),
            ("tem AC?", "ar-condicionado-9000 ar-condicionado-12000"),
            ("phones para o telefone", "auscultadores-bt auriculares-fio"),
        ),
        NAO_HA: (
            ("algo para aspirar o chão", ""),
            ("máquina para fazer café", ""),
            ("uma impressora para a escola", ""),
            ("quero uma câmara de vigilância", ""),
            ("jogos para a playstation", ""),
            ("aparelho para medir a tensão arterial", ""),
            ("um computador para trabalhar", ""),
            ("panela de pressão", ""),
            ("tem pneus?", ""),
            ("bateria para carro", ""),
        ),
    },
    "mercearia-v1": {
        DESCRICAO: (
            ("algo para pôr no pão", "margarina-500g maionese-450g leite-condensado"),
            ("preciso de lavar a roupa", "sabao-po-1kg sabao-barra"),
            ("coisa para fazer funge", "fuba-milho-1kg fuba-milho-5kg fuba-bombo-1kg"),
            ("algo doce para o café", "acucar-branco-1kg acucar-amarelo-1kg leite-condensado"),
            ("para fritar batata", "oleo-soja-1l oleo-girassol-1l oleo-soja-5l"),
            ("alguma coisa para matar a sede", "agua-1-5l agua-5l sumo-manga-1l sumo-laranja-1l sumo-maracuja-1l refrigerante-cola-2l refrigerante-laranja-33cl refrigerante-ananas-33cl"),
            ("peixe que não se estraga", "sardinha-lata sardinha-tomate-lata atum-lata bacalhau-seco-1kg peixe-seco-carapau"),
            ("coisa para picar a comida, bem forte", "molho-piri-piri"),
            ("para limpar os pratos", "detergente-loica"),
            ("bebida quente para de manhã", "cafe-moido-250g cafe-soluvel-100g cha-preto-25"),
            ("o que tem para fazer bolo", "farinha-trigo-1kg ovos-30 acucar-branco-1kg acucar-amarelo-1kg margarina-500g"),
            ("algo para a casa de banho", "papel-higienico-4"),
            ("para fazer muamba", "oleo-palma-1l"),
            ("alguma coisa para petiscar", "amendoim-torrado-500g"),
        ),
        REGIONAL: (
            ("tem ginguba?", "amendoim-torrado-500g"),
            ("gasosa", "refrigerante-cola-2l refrigerante-laranja-33cl refrigerante-ananas-33cl"),
            ("quero jindungo", "molho-piri-piri"),
            ("makayabu", "bacalhau-seco-1kg peixe-seco-carapau"),
            ("omo para roupa", "sabao-po-1kg"),
            ("tem massa?", "esparguete-500g macarrao-500g cotovelos-500g"),
        ),
        NAO_HA: (
            ("carne para o churrasco", ""),
            ("algo para matar baratas", ""),
            ("cerveja bem gelada", ""),
            ("fruta fresca", ""),
            ("comida para cão", ""),
            ("fraldas para o bebé", ""),
            ("bolachas para as crianças", ""),
            ("cigarros", ""),
            ("vinho para o jantar", ""),
            ("carvão para grelhar", ""),
        ),
    },
    "construcao-v1": {
        DESCRICAO: (
            ("algo para tapar o tecto que mete água", "impermeabilizante chapa-zinco-2m chapa-zinco-3m chapa-lusalite"),
            ("preciso de fazer furos na parede", "berbequim bucha-8"),
            ("para trancar o portão", "cadeado-50 fechadura-porta"),
            ("coisa para pintar a casa", "tinta-branca-20l tinta-branca-5l tinta-esmalte-azul pincel-2 rolo-pintura"),
            ("para cortar madeira", "serrote"),
            ("algo para carregar areia na obra", "carrinho-mao pa-quadrada"),
            ("para colar azulejos", "cimento-cola-25kg"),
            ("coisa para bater pregos", "martelo"),
            ("quero cobrir a casa", "chapa-zinco-2m chapa-zinco-3m chapa-lusalite"),
            ("para levantar uma parede", "bloco-15 bloco-20 tijolo-ceramico cimento-50kg"),
            ("para levar a água suja da casa de banho", "tubo-pvc-50 tubo-pvc-110"),
            ("coisa que desliga a luz quando há curto-circuito", "disjuntor-16a"),
            ("onde se lava as mãos na casa de banho", "lavatorio torneira-cozinha"),
            ("para regar o quintal", "torneira-jardim"),
        ),
        REGIONAL: (
            ("tem lusalite?", "chapa-lusalite"),
            ("ferro para a laje", "varao-8mm varao-12mm"),
            ("pipo de água", "torneira-cozinha torneira-jardim"),
            ("retrete", "sanita autoclismo"),
            ("fio de luz", "fio-2-5 fio-1-5"),
        ),
        NAO_HA: (
            ("uma cama de casal", ""),
            ("janela de vidro", ""),
            ("algo para subir ao telhado", ""),
            ("tanque para guardar água", ""),
            ("bomba para puxar água do furo", ""),
            ("máquina de soldar", ""),
            ("painel solar", ""),
            ("roupa de trabalho", ""),
            ("porta de madeira", ""),
            ("comida", ""),
        ),
    },
    "moda-v1": {
        DESCRICAO: (
            ("roupa para ir ao ginásio", "fato-treino sapatilhas-brancas sapatilhas-pretas meias-3 calcao-ganga"),
            ("algo para levar os livros da escola", "mochila-escolar"),
            ("o que tem para um casamento", "vestido-festa vestido-comprido sapato-salto sapato-social-preto camisa-social-branca"),
            ("para proteger a cabeça do sol", "bone lenco-cabeca"),
            ("calçado para a obra", "bota-trabalho"),
            ("roupa para dormir", "pijama"),
            ("algo para ver as horas", "relogio-pulso"),
            ("para segurar as calças", "cinto-pele"),
            ("roupa para o frio", "casaco-ganga fato-treino"),
            ("calçado fresco para andar em casa", "chinelos-quarto chinelos-borracha sandalia-mulher sandalia-homem"),
            ("uma coisa elegante para o escritório", "camisa-social-branca sapato-social-preto sapato-salto calcas-sarja"),
            ("onde guardo o telefone e a carteira quando saio", "bolsa-mao bolsa-tiracolo"),
            ("para ir à praia", "calcao-praia chinelos-borracha"),
            ("tecido para mandar costurar", "pano-africano-6j pano-africano-3j"),
        ),
        REGIONAL: (
            ("tem ténis?", "sapatilhas-brancas sapatilhas-pretas sapatilhas-crianca"),
            ("jeans", "calcas-ganga-azul calcas-ganga-preta calcao-ganga saia-ganga casaco-ganga"),
            ("t-shirt", "camisola-algodao-branca camisola-algodao-preta camisola-estampada"),
            ("capulana", "pano-africano-6j pano-africano-3j"),
            ("pasta para a escola", "mochila-escolar"),
        ),
        NAO_HA: (
            ("fato de banho", ""),
            ("roupa interior", ""),
            ("óculos de sol", ""),
            ("roupa de bebé", ""),
            ("vestido de noiva", ""),
            ("brincos de ouro", ""),
            ("perfume para oferecer", ""),
            ("guarda-chuva", ""),
            ("gravata", ""),
            ("um telemóvel", ""),
        ),
    },
    "beleza-v1": {
        DESCRICAO: (
            ("algo para a pele seca", "creme-corpo-400 creme-corpo-karite manteiga-karite vaselina creme-rosto"),
            ("para não cheirar mal debaixo do braço", "desodorizante-spray desodorizante-roll-on desodorizante-stick"),
            ("coisa para tirar a barba", "laminas-barbear espuma-barbear"),
            ("tenho caspa, o que tem?", "champo-anticaspa"),
            ("para trocar o bebé", "fraldas-m fraldas-g toalhitas"),
            ("algo para o sol não queimar", "protector-solar creme-rosto"),
            ("para ficar com os dentes brancos", "pasta-dentes-branqueadora"),
            ("pintar os lábios", "batom-vermelho batom-nude"),
            ("para tirar o verniz", "removedor-verniz algodao"),
            ("para alisar o cabelo", "relaxante-cabelo relaxante-crianca"),
            ("coisa para tomar banho", "gel-banho sabonete-coco sabonete-glicerina"),
            ("quero cheirar bem num encontro", "perfume-homem-100 perfume-mulher-50 agua-colonia desodorizante-spray"),
            ("estou no período, preciso de alguma coisa", "pensos-higienicos"),
            ("para amaciar o cabelo depois de lavar", "condicionador"),
        ),
        REGIONAL: (
            ("tem shampoo?", "champo-cabelo-crespo champo-anticaspa"),
            ("desfriso", "relaxante-cabelo relaxante-crianca"),
            ("postiço para trança", "cabelo-trancas extensoes-cabelo"),
            ("colgate", "pasta-dentes-100 pasta-dentes-branqueadora"),
            ("wig", "peruca-cacheada"),
        ),
        NAO_HA: (
            ("algo para a dor de cabeça", ""),
            ("secador de cabelo", ""),
            ("tinta para o cabelo branco", ""),
            ("espelho", ""),
            ("preservativos", ""),
            ("unhas postiças", ""),
            ("sapatos de mulher", ""),
            ("leite para o bebé", ""),
            ("algo para as borbulhas", ""),
            ("pinça para as sobrancelhas", ""),
        ),
    },
}


def ler() -> tuple[Descricao, ...]:
    """Todas, com um `qid` que nao muda quando se acrescenta uma no fim de um grupo."""
    return tuple(
        Descricao(f"{catalogo.removesuffix('-v1')}-{grupo}-{i:02d}", catalogo, grupo, texto, tuple(certos.split()))
        for catalogo, grupos in _FONTE.items()
        for grupo, linhas in grupos.items()
        for i, (texto, certos) in enumerate(linhas, 1)
    )


def cegas(numero: int) -> tuple[dict[str, dict[str, str]], tuple[Descricao, ...]]:
    """O conjunto cego 1, 2 ou 3: `loja -> {ref: nome}`, e as perguntas."""
    lojas = json.loads((DADOS.parent / "descricoes" / f"cegas-{numero}.json").read_text(encoding="utf-8"))["lojas"]
    catalogos = {l["loja"]: {p["ref"]: p["nome"] for p in l["produtos"]} for l in lojas}
    return catalogos, tuple(
        Descricao(f"{l['loja']}-{i:02d}", l["loja"], p["grupo"], p["texto"], tuple(p["certos"]))
        for l in lojas
        for i, p in enumerate(l["perguntas"], 1)
    )


__all__ = ["DESCRICAO", "NAO_HA", "REGIONAL", "Descricao", "cegas", "ler"]
