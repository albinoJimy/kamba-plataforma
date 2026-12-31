"""As formas de dado pessoal que o KAM-112 deixou de fora (KAM-600).

O detector do KAM-112 media-se contra o corpus que o seu autor escreveu, e dava
quase 100%. Contra 149 trechos escritos por quem nao viu as regras apanhava 74.
Este modulo junta o que faltava: o e-mail ditado, o telefone fixo, a porta e o
andar ao lado da rua, o nome dito a seguir a «chamo-me», o passaporte, a
matricula, a conta, a data de nascimento, a rede social e o ponto no mapa.

**A regra do KAM-112 mantem-se: um numero de negocio nunca se mascara.** Por isso
cada forma daqui exige uma de duas coisas: um marcador que a nomeia («passaporte»,
«nasci», `@`), ou uma prova de morada por perto. «Casa 20 pecas», «bloco A4» e
«porta 80x200» sao artigos; «Rua F, casa 18» e uma morada.

Corre sobre a forma dobrada, que tem o comprimento do original. Nao importa o
`detector` (que o importa a ele): os tipos vao pelo nome.

shortcut: regras e nao um modelo de nomes; revê-se no KAM-109, com a medicao do
Piloto. O que escapa esta medido em `docs/minimizacao.md`.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Final

from .dicionarios import APELIDOS, LOCAIS, NOMES_PROPRIOS

_MESES: Final = "janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro"
#: Um ano em que nasceu quem compra. Uma data de entrega ou de promocao nao o tem.
_ANO: Final = r"(?:19[2-9][0-9]|200[0-9]|201[0-4])"
_DATA: Final = (
    rf"[0-9]{{1,2}}\s?[/.\-]\s?[0-9]{{1,2}}\s?[/.\-]\s?(?:[0-9]{{4}}|[0-9]{{2}})"
    rf"|[0-9]{{1,2}} de (?:{_MESES})(?: d[eo] [0-9]{{4}})?"
)
_MOEDA_DEPOIS: Final = r"(?!\s*(?:kz|akz|aoa|kwanza|usd|eur|mil\b|[$€]))"

#: `(tipo, expressao)`: mascara-se o grupo `v`, ou o achado inteiro. Decidem-se
#: antes dos numeros de negocio, porque cada uma traz o marcador que a nomeia.
_COM_MARCADOR: Final = tuple(
    (tipo, re.compile(expressao))
    for tipo, expressao in (
        # O e-mail ditado, com espacos, ou sem o fim.
        (
            "EMAIL",
            r"(?<![a-z0-9._\-])[a-z0-9][a-z0-9._\-]*(?:\s(?:ponto|underscore|traco|underline)\s[a-z0-9][a-z0-9._\-]*)*"
            r"\s?[(\[]?\s?(?:\barroba\b|(?<=[a-z]\s)@(?=\s[a-z]))\s?[)\]]?\s?[a-z0-9][a-z0-9\-]*(?:\s?(?:\bponto\b|\.)\s?[a-z]{2,10}\b)*",
        ),
        ("EMAIL", r"(?<![a-z0-9._\-])[a-z0-9][a-z0-9._\-]*@(?:gmail|hotmail|outlook|yahoo|icloud|live)\b"),
        # Um telefone aos pares: o fim dele le-se como uma data («45-67-89»).
        ("TELEFONE", r"(?<![0-9])9[0-9]{2}([ .\-])[0-9]{2}\1[0-9]{2}\1[0-9]{2}(?![0-9])" + _MOEDA_DEPOIS),
        # O ponto no mapa.
        (
            "MORADA",
            r"(?:https?://)?(?:www\.)?(?:maps\.app\.goo\.gl|goo\.gl/maps|maps\.google\.[a-z.]+|google\.[a-z.]+/maps|"
            r"maps\.apple\.com|(?:ul\.)?waze\.com|plus\.codes)\S*",
        ),
        ("MORADA", r"(?<![0-9])-[0-9]{1,2}[.,][0-9]{3,}\s*[,;/ ]\s*-?[0-9]{1,3}[.,][0-9]{3,}(?![0-9])"),
        ("MORADA", r"(?<![0-9.])[0-9]{1,2}\.[0-9]{4,}\s*[,;]\s*-[0-9]{1,3}\.[0-9]{4,}(?![0-9])"),
        ("MORADA", r"\b(?:coordenadas|gps|localizacao|pin)\b[^0-9\n\-]{0,15}(?P<v>-?[0-9]{1,2}\.[0-9]{4,}\s*[,;]\s*-?[0-9]{1,3}\.[0-9]{4,})(?![0-9])"),
        ("MORADA", r"[0-9]{1,3}\s?[°ºo]\s?[0-9]{1,2}\s?['’′].{0,40}?[0-9]{1,2}\s?['’′](?:\s?[0-9.,]+\s?(?:[\"”″]|''))?\s?[nsewlo]?\b"),
        ("MORADA", r"\blat(?:itude)?\b[^0-9\-]{0,5}(?P<v>-?[0-9]{1,2}[.,][0-9]{3,}.{0,20}?-?[0-9]{1,3}[.,][0-9]{3,})"),
        # Documentos.
        (
            "DOCUMENTO",
            r"\b(?:passaporte|passport|cedula|carta de conducao|cartao de (?:residente|residencia|refugiado)|visto (?:n\.?[oº°]?|numero))\b"
            r"[^0-9\n]{0,18}?(?P<v>\b[a-z]{0,3}[ \-]?[0-9][0-9 .\-/]{3,14}[0-9](?:[a-z]{1,2}[0-9]{0,3})?)\b",
        ),
        (
            "DOCUMENTO",
            r"(?<!volt )\b(?:bi|bilhete|identidade)\b(?![ \-]?volt)[^0-9\n]{0,18}?(?P<v>[0-9][0-9 .\-]{5,12}[0-9]\s?[a-z]{0,2}\s?[0-9]{0,3})(?![0-9a-z])"
            + _MOEDA_DEPOIS,
        ),
        (
            "DOCUMENTO",
            r"\bmatriculas?\b[^0-9\n]{0,30}?(?P<v>\b[a-z]{2,3}[ \-]?[0-9]{2,3}(?:[ \-]?[0-9]{2})?[ \-]?[a-z]{2})\b",
        ),
        # O carro nomeado pede a forma inteira: «carro LD 45 67 AB». Com dois numeros e codigo de peca.
        (
            "DOCUMENTO",
            r"\b(?:chapa|moto\w*|carr[oa]s?|carrinha|viatura|jipe|hilux|hiace|turismo|taxi|candongueiro|estafeta)\b"
            r"[^0-9\n]{0,30}?(?P<v>\b[a-z]{2,3}[ \-]?[0-9]{2}[ \-]?[0-9]{2}[ \-]?[a-z]{2}|[a-z]{3}-[0-9]{3}-[a-z]{2})\b",
        ),
        ("DOCUMENTO", r"\bld[ \-][0-9]{2}[ \-][0-9]{2}[ \-][a-z]{2}\b"),
        # Conta e IBAN: com a palavra que os nomeia, valido ou nao.
        ("CONTA", r"\b(?:iban|nib)\b[^0-9\n]{0,20}?(?P<v>(?:ao ?)?[0-9](?:[ .\-]{0,2}[0-9]){7,})(?![0-9])"),
        ("CONTA", r"(?<!total da )(?<!valor da )\b(?:conta|express)\b(?!\s+(?:de|da) (?:luz|agua))[^0-9\n]{0,20}?(?P<v>[0-9](?:[ .\-]?[0-9]){7,})(?![0-9])" + _MOEDA_DEPOIS),
        ("CONTA", r"\b(?:cartao|multicaixa)\b[^0-9\n]{0,20}?(?P<v>[0-9]{4}(?:[ .\-]?[0-9]{4}){3})(?![0-9])"),
        ("CONTA", r"(?<![0-9])(?P<v>[0-9]{17,25})(?![0-9])"),
        ("DOCUMENTO", r"\bimei\b[^0-9\n]{0,10}(?P<v>[0-9]{14,16})(?![0-9])"),
        ("CONTA", r"\bao ?[0-9]{2}(?:[ .\-]?[0-9]){12,}(?![0-9])"),
        # Nascimento.
        (
            "NASCIMENTO",
            rf"\b(?:nasc\w*|(?:meu|minha|dela|dele) aniversario|aniversario d[aeo]\w? (?:minha|meu)|(?:faco|faz|fez|fiz) anos|d\.?n\.?)\b[^0-9\n]{{0,30}}?(?P<v>{_DATA}|{_ANO}-[0-9]{{2}}-[0-9]{{2}})(?![0-9])",
        ),
        ("NASCIMENTO", rf"\b[0-9]{{1,2}} anos\b[^0-9\n]{{0,15}}(?P<v>{_DATA})(?![0-9])"),
        ("NASCIMENTO", rf"(?<!edicao )(?<!modelo )(?<!desde )(?<!fabrico )(?<!promocao )(?<!promocao de )(?<!promocao do dia )(?<!ate )(?<!validade )(?<!foto de )(?<![0-9])[0-9]{{1,2}}\s?[/.\-]\s?[0-9]{{1,2}}\s?[/.\-]\s?{_ANO}(?![0-9])"),
        ("NASCIMENTO", rf"(?<![0-9])[0-9]{{1,2}} de (?:{_MESES}) d[eo] {_ANO}(?![0-9])"),
        # Redes sociais.
        ("REDE", r"(?:https?://)?(?:www\.|m\.)?(?:instagram|facebook|fb|tiktok|t|x|twitter)\.(?:com|me)/\S+"),
        ("REDE", r"(?<![a-z0-9._])@[a-z0-9_][a-z0-9_.]{1,28}[a-z0-9_]"),
        (
            "REDE",
            r"\b(?:insta|instagram|ig|(?<!para )(?<!pra )(?<!creme )(?<!de )face(?! fit)|facebook|fb|tik ?tok|snap|twitter|telegram)\b[\s:]*(?:(?:e|=|do|da|dela|dele|no|meu|esta|ta)\s+)*"
            r"(?P<v>(?=[a-z0-9_.]*[0-9_.])(?![0-9.,]+(?:ml|g|kg|cm|kz|mil|x[0-9]+|h|hoje)?\b)[a-z0-9_][a-z0-9_.]{2,28}[a-z0-9_])\b",
        ),
    )
)

#: Uma parte de morada com o seu numero ou letra: «casa n.º 18», «bloco X14», «2.º andar».
#: A letra sozinha nao pode ser artigo nem ligacao: «casa a direita», «casa de 2 pisos», «casal».
_NUM: Final = (
    r"(?:\s?(?:n(?:\.|\.?[oº°]\.?|um(?:ero)?)?\s?)?[0-9]{1,4}(?:\s?-?[a-z]\b)?|\s(?!de\b|da\b|do\b|e\b|a [a-z])"
    r"(?:[a-z]{1,2}\s?-?[0-9]{1,3}|[a-z]\b))"
)
_PARTE: Final = (
    rf"(?:(?:casa|porta|lote|bloco|predio|edificio|torre|quadra|quarteirao|sector|apartamento|apart|apto|apt|andar|beco|"
    rf"zona|km|quilometro|condominio|vivenda)\.?{_NUM}"
    r"|[0-9]{1,2}\s?(?:\.?\s?[oº°a]|th)?\s?(?:andar|esq(?:uerdo)?|dto|direito)|r/?c|res do chao|"
    r"(?:primeiro|segundo|terceiro|quarto|quinto|sexto|setimo|oitavo|nono|decimo) andar)"
)
_CADEIA: Final = re.compile(rf"\b{_PARTE}(?:\s?[,;\-/]?\s?(?:e |no |na |do |da )?{_PARTE})*(?![0-9a-z])")
#: Depois de uma parte, o que diz que e um artigo: «casa 20 pecas», «porta 80x200».
_ARTIGO_DEPOIS: Final = re.compile(
    r"\s*(?:x\s?[0-9]|pecas?|unidades?|un\b|folhas?|cm|mm|m2?\b|kg|g\b|ml|l\b|litros?|pares|caixas?|cores|lugares|portas|"
    r"bocas|gavetas|prateleiras|%|kz|akz|kwanzas?|mil\b|metros)"
)
_LUGARES: Final = "|".join(re.escape(nome) for nome in LOCAIS)
#: O que faz de «casa 18» uma morada, antes ou logo depois dela.
_PROVA_ANTES: Final = re.compile(
    rf"\b(?:rua|avenida|av|travessa|beco|bairro|condominio|urbanizacao|centralidade|moro|moramos|mora|vivo|vive|vivemos|resido|"
    rf"morada|endereco|localizacao|entreg\w+|levar|leva|deixa\w*|manda\w*|traz\w*|venham?|vem|vir|estou|tou|fico|toca|predio|bloco|{_LUGARES})\b"
)
_PROVA_DEPOIS: Final = re.compile(rf"[\s,;\-]{{0,4}}(?:n[oa]|d[oa]|rua|bairro|em|perto|junto|atras)?[\s,]{{0,4}}(?:{_LUGARES}|rua|bairro|perto d|junto a|atras d)\b")
JANELA_DA_PROVA: Final = 45

#: A via com o seu nome, com ou sem maiuscula. «Largo» fica de fora: «vestido largo».
_VIA: Final = re.compile(
    r"(?<!sapato de )(?<!sapatos de )(?<!roupa de )(?<!tenis de )(?<!tapete de )(?<!tapetes de )(?<!calcado de )(?<!estilo de )(?<!luz de )(?<!em que )(?<!qual )(?<!que )(?<!cada )"
    r"\b(?:rua|avenida|av\.|travessa|beco|condominio|urbanizacao|centralidade|quarteirao|bairro)\s"
    r"(?!(?:qual\w*|quer\w*|fechad[oa]|grande|pequen[oa]|novo|nova|barat[oa]|aqui|tamanho|e|pode\w*|querem|receb\w*|que|com|para|pra|ou|onde|quanto|ja|sem|mas|tem|la|ai|ali|a|o|as|os|de (?:cima|baixo|tras|casa)|principal|todo|inteir\w+|"
    r"quando|vou|esta|fica|mesmo|dos? lado)\b)"
    # «Travessa 912 345 678» traz um telefone, e nao uma porta.
    r"(?!9[0-9]{2}[ .\-]?[0-9]{3}[ .\-]?[0-9]{3})(?:(?:d[aeo]s?|n\.?[oº°]?)\s)?[a-z0-9][a-z0-9'\-]*(?:\s(?:d[aeo]s?)\s[a-z0-9'\-]+)?"
)
_CAPITAL: Final = r"[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ']+(?:-[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ']+)?"
_RESTO_DO_NOME: Final = re.compile(rf"(?:\s(?:d[aeo]s?\s)?{_CAPITAL})+")
_PORTA_DEPOIS: Final = re.compile(r",?\s(?:n\.?[oº°]?\s?)?[0-9]{1,4}(?![0-9a-z])(?![ .\-][0-9]{3})")
_EDIFICIO: Final = re.compile(rf"\b(?:[Pp]r[eé]dio|[Ee]dif[ií]cio|[Cc]entralidade)\s(?:d[aeo]s?\s)?{_CAPITAL}(?:\s{_CAPITAL})*")
_REFERENCIA: Final = re.compile(
    r"\b(?:atras d[aoe]|junto (?:a|ao|da|do)|(?:em )?frente (?:a|ao)|ao pe d[ao]|perto d[aoe]|ao lado d[aoe]|depois d[ao]|antes d[ao]|"
    r"passando [ao]|na paragem d[ao])\s(?P<v>(?:bomba|escola|igreja|colegio|hospital|clinica|mercado|farmacia|esquadra|posto|campo|banco|"
    r"padaria|tanque|administracao|paragem|cemiterio|antena|ponte|rotunda|universidade|hotel|armazem|estadio)\b[^,.;!?\n0-9]{0,40})"
)

#: Os separadores de dois caracteres que o KAM-112 nao via («926 - 551 - 038», «92/65/51/038»).
_SEP: Final = r"(?:\s?[.\-/]\s?|\s)?"
_NAO_E_CODIGO: Final = r"(?<!ref )(?<!ref\. )(?<!ref: )(?<!sku )(?<!codigo )(?<!artigo )(?<!pedido )(?<!encomenda )(?<!referencia )"
_QUANTIDADE_DEPOIS: Final = r"(?!\s*(?:folhas?|pecas?|unidades?|un\b|cm|mm|kg|g\b|ml|caixas?|pares|sacos?|metros?|litros?))"
#: O fixo de Angola comeca por «2»; sem indicativo nem quem o nomeie, so o «22X»
#: (Luanda), porque «250 200 100» sao tres quantidades. A numeracao e *proposta*, NAO VERIFICADA.
TELEFONES: Final = (
    re.compile(rf"(?<![0-9])(?:(?:\(?\+|00)?\s?244\)?{_SEP})?9(?:{_SEP}[0-9]){{8}}(?![0-9])"),
    # O fixo: com indicativo, em grupos, ou com quem o nomeia.
    re.compile(rf"(?:\(?\+\s?|\b00)244\)?{_SEP}2(?:{_SEP}[0-9]){{8}}(?![0-9])"),
    re.compile(_NAO_E_CODIGO + r"(?<![0-9])22[0-9][ .\-][0-9]{3}[ .\-][0-9]{3}(?![0-9])" + _MOEDA_DEPOIS + _QUANTIDADE_DEPOIS),
    re.compile(_NAO_E_CODIGO + r"(?<![0-9])2[0-9]{2}(?:[ .\-][0-9]{2}){3}(?![0-9])" + _MOEDA_DEPOIS),
    re.compile(
        r"(?<=\b)(?:fixo|tel(?:efone|emovel|ef)?|contacto|lig(?:a|ar|ue|uem)|cham(?:a|ar|e)|fala\w*|whatsapp|numero)\b"
        r"(?!\s(?:da|de|do) (?:encomenda|pedido|artigo|factura))[^0-9\n]{0,30}?(?P<v>2[0-9]{8})(?![0-9])" + _MOEDA_DEPOIS
    ),
)

# ------------------------------------------------------------------- pessoas

#: Quem se segue e uma pessoa, escreva-se com maiuscula ou nao.
_DIZ_O_NOME: Final = re.compile(
    r"\b(?:chamo[- ]me|me chamo|(?:ela|ele|que|miud[oa]|rapaz|moc[oa]|irma[o]?|filh[oa]|marido|esposa|mae|pai|amig[oa]|prim[oa]|ti[oa]|pessoa|cliente|recebe\w*|motorista|estafeta) (?:que )?(?:chama[- ]se|se chama)|(?:meu|minha|seu|nosso) nome (?:completo )?(?:e|:)|nome d(?:ela|ele|a pessoa|o cliente|e quem recebe) (?:e|:)|"
    r"(?<!artigo )(?<!produto )nome\s?:|(?:em|no|ao|para o|pra) nome d[aeo]|nome completo\s?:?|assinado\s?:?|ass\s?:)\s*(?:(?:sr|sra|dona|dr|dra)\.?\s)?"
)
_PALAVRA: Final = re.compile(r"[a-z][a-z'\-]+")
#: O que acaba um nome escrito em minusculas.
_PARAGEM: Final = frozenset(
    "quero queria preciso tenho moro vivo sou estou tou to mas com para pra por que quem ja nao sim e do no na em tem vou gostaria gostava "
    "aqui ali la bom boa obrigado obrigada pode podes podem favor pfv pf faz favor comprei encomendei paguei fiz numero telefone contacto "
    "email nif bi minha meu minhas meus uma um uns umas o a os as ela ele eles recebe levanta vai vem ta esta era foi esse essa este esta "
    "loja encomenda pedido empresa so tambem entao mano mana kota fala liga ligar cliente senhor senhora produto artigo factura fatura "
    "outra outro coisa isso isto ainda manda mandar mandem mandas entrega entregar entreguem entregue levo levar leva compro comprar comprou pago pagar pagou junto bairro rua casa camisa camisas vestido vestidos polo sapatilha sapatilhas tenis calca calcas saia blusa creme perfume bolsa pasta tamanho cor azul preto preta branco branca vermelho verde amarelo agora hoje amanha se q pq ou de da dos das toda todo mesmo errado certo ficou".split()
)

_NOMES_SEGUIDOS: Final = re.compile(rf"{_CAPITAL}(?:\s(?:d[aeo]s?\s|e\s)?{_CAPITAL}){{0,4}}")
#: Quem se segue, **com maiuscula**, e uma pessoa.
_APRESENTA: Final = re.compile(
    r"(?:\b(?:sou|somos|fala|daqui fala) (?:[oa]s? )?|\baqui (?:e |fala )?(?:[oa] )?(?:mano |mana |kota |tia |tio |dona |sr\.? |sra\.? )?|"
    r"\b(?:quem (?:vai )?(?:receb\w+|levant\w+|busc\w+|pag\w+|encomend\w+|fic\w+)|recebe|levanta|assina) (?:(?:e|por mim|vai ser|sera) )?(?:[oa] )?|"
    r"\b(?:chama|chamar|pergunta|perguntar|pergunte) (?:por|pel[oa]|a[o]?) (?:[oa] )?|"
    r"\b(?:lig(?:a|ar|ue|uem)|fal(?:a|ar|e|em|ei)|diz|avis(?:a|ar|e)) (?:(?:para|pra|com|ao?|pro|[oa]) ){1,2}|"
    # «Manda a Nivea» e um artigo: aqui exige-se a preposicao.
    r"\b(?:entreg(?:a|ar|ue|uem)|mand(?:a|ar|e)|d(?:a|ar|eem)|deix(?:a|ar|e)) (?:para|pra|com|ao|pro) (?:[oa] )?|"
    r"\b(?:irmao?|mae|pai|prim[oa]|ti[oa]|marido|esposa|esposo|filh[oa]|mulher|namorad[oa]|amig[oa]|sobrinh[oa]|cunhad[oa]|vizinh[oa]|colega|"
    r"motorista|estafeta|avo|afilhad[oa]|madrinha|padrinho|empregada|guarda|seguranca|secretaria|gerente|vendedor[a]?|chefe|patrao|motoboy|kupapata|"
    r"patroa|noiv[oa]|sogr[oa]|net[oa]|mano|mana|kota|sr|sra|senhor|senhora|dona|dr|dra|doutor|doutora|eng|professora?|pastor|padre|menin[oa])\.? "
    r"(?:(?:d[aeo]|e|[oa]|que se chama|chamad[oa]) ){0,2}|"
    r"\b(?:sobrinh[oa]|filh[oa]|irmao?|prim[oa]|marido|esposa|esposo|cunhad[oa]|motorista), |\b(?:entregador|parte d[aeo]|sai da transferencia .{0,8}pro|comprado por) |"
    r"\b(?:contacto|numero|telefone|morada|encomenda|pedido|conta|casa|nome|referencia) (?:d[aeo] )(?:sr\.? |sra\.? |dona |mano |mana |tia |tio )?|"
    r"\bnome (?:e |: ?)?|\bao cuidado d[aeo] |\ba/c (?:d[aeo] )?|\bficou com (?:[oa] )?|"
    r"\bpara (?:o|a) (?:sr\.?|sra\.?|dona|mano|mana|tia|tio) )$"
)
#: «A Vitoria pagou», «Domingas vai ai buscar»: quem faz isto e uma pessoa.
_FAZ: Final = re.compile(
    r",?\s(?:ja )?(?:pagou|pagar|paga|vai (?:ai|la|buscar|levantar|receber|pagar)|mandou|disse|recebeu|levantou|e o meu nome|aqui)\b"
)
#: Capitalizadas que se seguem aos gatilhos de cima e nao sao pessoas.
_NAO_E_PESSOA: Final = frozenset(
    "samsung apple iphone xiaomi redmi tecno infinix huawei nokia itel galaxy nike adidas puma lg hisense midea beko bosch jbl sony hp "
    "epson canon dell lenovo asus acer playstation xbox whatsapp instagram facebook unitel movicel africell zap dstv kwik multicaixa "
    "express bai bfa bic atlantico natal domingo segunda terca quarta quinta sexta sabado janeiro fevereiro marco abril maio junho julho "
    "agosto setembro outubro novembro dezembro bom boa ola oi por favor obrigado obrigada quero queria preciso tem tenho quanto qual "
    "como onde quando sim nao mas este esta esse essa isto isso cliente loja encomenda pedido senhor senhora limpo cliente nova novo "
    "mary kay nivea avon oriflame natura dove colgate shein zara vaseline garnier loreal pampers nestle nido omo skip lenor cuca kwanza "
    "boss wellington herrera rabanne klein lauren hilfiger gabbana kors jacobs armani dior chanel versace gucci prada lacoste levis frozen "
    "tamanho cor preto branca branco azul vermelho verde amarelo rosa angola portugal brasil china turquia dubai mulher homem alta alto baixa baixo mae pai ingles portugues frances bluetooth portes cola ariel "
    "realme temu barbie philips maravilha nescafe visa mastercard fanta revendedora revendedor oppo vivo motorola google amazon aliexpress shopee "
    "disney lego gillette pantene rexona sprite pepsi nutella maggi knorr singer guess casio citizen rolex seiko tommy toyota mercedes kia "
    "hyundai nissan ford paypal kero shoprite candando maxi fornecedor gerente dono dona vendedor vendedora empresa tecnico entregador".split()
)
#: O que pode vir antes de um nome completo sem gatilho: o inicio, pontuacao ou uma ligacao.
_SOLTO: Final = re.compile(r"(?:^|[,.:;!?\n(\-]\s*|\b(?:e|para|pra|pro|com|da|do|por|a|o|de|ao)\s)$")
#: Uma linha que abre com quem fala: «Ngola Mateus aqui», «bom dia, Weza aqui».
_ASSINA: Final = re.compile(rf"(?P<v>{_CAPITAL}(?:\s{_CAPITAL}){{0,3}})(?=,?\s(?:aqui|falando|a falar)\b)")

#: Mais nomes comuns em Angola, para o nome completo sem gatilho. **Conhecimento
#: geral, NAO VERIFICADO e *proposta***, como as listas do `dicionarios.py`.
_MAIS_NOMES: Final = frozenset(
    "adelino adao adelia adilson aida albertina alcides alice amelia america angela angelica armando arlindo artur aurora belmiro bernardo "
    "branca bruno candida carla cecilia celeste celestina celso cesar cristina cristovao custodio delfina denise dionisio djamila domingas "
    "dulce edgar edna edson eliane elisa elizabete elsa emilia ermelinda ernesto estevao eugenia eugenio eunice eva evaristo fatima faustino "
    "feliciano felix fernanda filomena firmino flavio florinda francisca frederico garcia georgina gilberto gildo gina ginga gracinda graca "
    "guilherme hamilton hector helder henrique hermenegildo hilario horacio hugo ilda ines irene isaac isaias isidro ivone jacinto jaime "
    "januario jeremias jessica jorge josefa josefina josemar joaquina judite julia juliana juliao julieta julio justino kalandula kiluanji "
    "laura leandro leonardo leonel leonor leopoldina lidia ligia lourenco lourdes luciano luisa luzia madalena mamadu manuela marcelino marcelo "
    "marcia marcio margarida mariana mario marlene marta martinho mauro mavinga mbumba miguelina milton moises monica moussa mpanzu nadia narciso "
    "natalia nelson ngola ngueve nilton noe nsimba odete olga orlando oscar osvaldo palmira pascoal patricia paula paulina quintino raquel "
    "raul rebeca regina renato ricardo rita roberto rogerio rosalina rosaria rui ruth salome salvador sandra sara sebastiao serafim sergio "
    "severino silvana silvano silvia silvio solange suzana tania tchilombo telma tiago valentina valter vanda vanessa vasco vera verissimo "
    "victor vicente virgilio vitor viviane weza wilson yola yolanda yuri zacarias zeferino zita zulmira".split()
)
#: Os nomes que tambem sao palavra da loja: sozinhos a frente nao fazem um nome completo.
_TAMBEM_PALAVRA: Final = frozenset("rosa gloria esperanca vitoria felicidade clara branca aurora eva graca bento marcos salvador".split())
_CONHECIDOS: Final = frozenset(NOMES_PROPRIOS) | frozenset(APELIDOS) | _MAIS_NOMES
_DE_FRENTE: Final = (frozenset(NOMES_PROPRIOS) | _MAIS_NOMES) - _TAMBEM_PALAVRA

_ALTERNATIVA: Final = "|".join(sorted((re.escape(n) for n in _CONHECIDOS - _TAMBEM_PALAVRA if len(n) > 3), key=len, reverse=True))
_DOIS_NOMES: Final = re.compile(rf"\b(?:{_ALTERNATIVA})(?:\s(?:d[aeo]s?\s)?(?:{_ALTERNATIVA}))+\b")


def com_marcador(dobrado: str, original: str) -> Iterator[tuple[str, int, int]]:
    """`(tipo, inicio, fim)` do que um marcador nomeia, e das moradas com prova."""
    for tipo, expressao in _COM_MARCADOR:
        for achado in expressao.finditer(dobrado):
            yield tipo, *achado.span("v" if "v" in expressao.groupindex else 0)

    for achado in _VIA.finditer(dobrado):
        inicio, fim = achado.span()
        # O resto do nome, enquanto for em maiuscula: «Rua Comandante Kuenha».
        resto = _RESTO_DO_NOME.match(original, fim)
        fim = resto.end() if resto else fim
        porta = _PORTA_DEPOIS.match(dobrado, fim)
        if porta and not _ARTIGO_DEPOIS.match(dobrado, porta.end()):
            fim = porta.end()
        yield "MORADA", inicio, fim

    for achado in _EDIFICIO.finditer(original):
        yield "MORADA", *achado.span()

    for achado in _REFERENCIA.finditer(dobrado):
        yield "MORADA", *achado.span("v")

    for achado in _CADEIA.finditer(dobrado):
        inicio, fim = achado.span()
        if _ARTIGO_DEPOIS.match(dobrado, fim):
            continue
        partes = len(re.findall(_PARTE, achado.group(0)))
        antes = dobrado[max(0, inicio - JANELA_DA_PROVA) : inicio]
        if partes >= 2 or _PROVA_ANTES.search(antes) or _PROVA_DEPOIS.match(dobrado, fim):
            yield "MORADA", inicio, fim


def pessoas(dobrado: str, original: str, do_catalogo: frozenset[str]) -> Iterator[tuple[int, int]]:
    """Os nomes que quem escreve apresenta, com ou sem maiuscula.

    Um nome do catalogo nunca se mascara (criterio 5 do KAM-112), e a barreira
    corre em cada palavra, antes de aceitar.
    """

    def livre(inicio: int, fim: int) -> bool:
        return not any(p in do_catalogo for p in dobrado[inicio:fim].split())

    for gatilho in _DIZ_O_NOME.finditer(dobrado):
        inicio = posicao = gatilho.end()
        fim = inicio
        for _ in range(5):
            palavra = _PALAVRA.match(dobrado, posicao)
            if palavra is None:
                break
            ligacao = palavra.group(0) in ("da", "de", "do", "dos", "das") and fim > inicio
            if palavra.group(0) in _PARAGEM and not ligacao:
                break
            if not ligacao:
                fim = palavra.end()
            posicao = palavra.end()
            if dobrado[posicao : posicao + 1] != " ":
                break
            posicao += 1
        if fim > inicio and livre(inicio, fim):
            yield inicio, fim

    for achado in _ASSINA.finditer(original):
        inicio, fim = achado.span("v")
        if dobrado[inicio:fim].split()[0] not in _NAO_E_PESSOA and livre(inicio, fim):
            yield inicio, fim

    # O nome completo sem maiusculas, ou so com elas: dois nomes conhecidos seguidos, e o primeiro proprio.
    # Com maiuscula de nome decide-o a regra de baixo, que sabe ver a marca («bolsa Carla Santos»).
    for achado in _DOIS_NOMES.finditer(dobrado):
        escrito = original[achado.start() : achado.end()]
        if not (escrito.islower() or escrito.isupper()):
            continue
        primeiro, *resto = [p for p in achado.group(0).split() if p not in ("da", "de", "do", "dos", "das")]
        if primeiro in _DE_FRENTE and resto and all(p in _CONHECIDOS for p in resto) and livre(*achado.span()):
            yield achado.span()

    for achado in _NOMES_SEGUIDOS.finditer(original):
        inicio, fim = achado.span()
        palavras = [p for p in dobrado[inicio:fim].split() if p not in ("da", "de", "do", "dos", "das", "e")]
        # «Dá para entregar?» e «De que cor?»: uma ligacao com maiuscula, sozinha, nao e nome nenhum.
        if not palavras or palavras[0] in _NAO_E_PESSOA or not livre(inicio, fim):
            continue
        apresentado = _APRESENTA.search(dobrado[max(0, inicio - 45) : inicio]) is not None
        # Dois nomes conhecidos seguidos sao um nome completo, sem gatilho.
        # Colado a um artigo e a marca dele: «relogio Daniel Wellington», «caderno Ana Frozen».
        completo = (
            len(palavras) >= 2
            and not any(p in _NAO_E_PESSOA for p in palavras)
            and _SOLTO.search(dobrado[max(0, inicio - 12) : inicio]) is not None
            and (palavras[0] in _DE_FRENTE or sum(p in _CONHECIDOS for p in palavras) >= 2)
        )
        age = _FAZ.match(dobrado, fim) is not None and not any(p in _NAO_E_PESSOA for p in palavras) and palavras[-1] in _CONHECIDOS
        if apresentado or completo or age:
            yield inicio, fim


def telefones(dobrado: str) -> Iterator[tuple[int, int]]:
    """Os telefones que o `TELEFONE_PADRAO` do KAM-112 nao ve."""
    for expressao in TELEFONES:
        for achado in expressao.finditer(dobrado):
            yield achado.span("v" if "v" in expressao.groupindex else 0)
