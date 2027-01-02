"""As frases fixas do Vendedor e os botoes partilhados.

As aprovadas estao no `canon/textos-ao-cliente.yaml`, que as copia daqui
por caminho e nome.
"""

from __future__ import annotations

from typing import Final

from ...tls.erros import (
    LIMIT_EXCEEDED,
    NOT_FOUND,
    OUT_OF_STOCK,
    PRICE_CHANGED,
    UPSTREAM_DOWN,
    UPSTREAM_TIMEOUT,
    VALIDATION_ERROR,
)
from ...tls.pagamento_manual import AO_CLIENTE_SEM_NUMERO
from ...saida import MARCA_DO_NOME
from .arestas import (
    ALTERAR_O_PEDIDO,
    ARTIGO_FORA_DO_PEDIDO,
    CARRINHO_POR_FECHAR,
    PEDIDO_AINDA_CONTA,
    PEDIDO_JA_REFEITO,
    PEDIDO_POR_REFAZER,
    PEDIDO_REFEITO,
    PONTO_UNICO,
    ALTERAR_QUAL,
    ARTIGO_EM_FALTA,
    ARTIGO_FORA_DA_LOJA,
    ARTIGO_RETIRADO,
    ARTIGO_RETIRADO_SEM_STOCK,
    CANCELAMENTO_POR_CONFIRMAR,
    CARRINHO_CHEIO,
    CARRINHO_GUARDADO,
    CARRINHO_LARGADO,
    CARRINHO_POR_ACTUALIZAR,
    CARRINHO_SUBSTITUIDO,
    DADOS_COMPLETOS,
    DADOS_EM_FALTA,
    DADOS_INDISPONIVEIS,
    CARRINHO_VAZIO,
    CARRINHO_VENCIDO,
    COMPRA_POR_REPETIR,
    CONTINUAR_A_COMPRAR,
    ENCOMENDA_POR_CONFIRMAR,
    FALHA_DE_MOMENTO,
    FALTAM_ARTIGOS,
    LISTA_ANTIGA,
    MOEDA_ESTRANGEIRA,
    MUDAR_O_QUE,
    ORCAMENTO_EM_CURSO,
    ORCAMENTO_FECHADO,
    ORCAMENTO_INDISPONIVEL,
    ORCAMENTO_PEDIDO,
    PAGAMENTO_DECLARADO,
    PEDE_COMPROVATIVO,
    PAGAMENTO_JA_PAGO,
    PAGAMENTO_QUAL_PEDIDO,
    PEDIDO_CONTINUA_REGISTADO,
    PEDIDO_POR_CANCELAR,
    PEDIDO_NAO_ENCONTRADO,
    PEDIDO_POR_VERIFICAR,
    LOJA_SEM_PONTOS,
    MEIO_INDISPONIVEL,
    MEIO_POR_ESCOLHER,
    PONTO_INDISPONIVEL,
    PONTO_POR_ESCOLHER,
    PONTO_POR_LER,
    PONTO_SEM_STOCK,
    NADA_COM_TUDO,
    PELA_DESCRICAO,
    NADA_NESSE_PRECO,
    PESQUISA_EXPIRADA,
    QUAL_DAS_OPCOES,
    QUANTIDADE_ACIMA_DO_MAXIMO,
    QUANTIDADE_EM_FALTA,
    REFERENCIA_EM_FALTA,
    REMOVER_QUAL,
    SEM_PEDIDOS_POR_CONCLUIR,
    PEDIDO_JA_REGISTADO,
    STALE_CONFIRMATION,
    TERMO_AMBIGUO,
    TERMO_DESCONHECIDO,
    BAIRRO_DE_OUTRA_ZONA,
    ENTREGA_POR_LER,
    FORA_DAS_ZONAS,
    DIA_COM_A_LOJA,
    FORA_DESTAS_ZONAS,
    MORADA_POR_REPETIR,
    SEM_LEVANTAMENTO,
    MORADA_ANTES_DA_ZONA,
    ENTREGA_OUTRA_MENSAGEM,
    PIN_ANTES_DA_ZONA,
    PIN_POR_LER,
    SEM_ENTREGA,
    TIRAR_OU_MANTER,
    FICAR_OU_JUNTAR,
    ZONA_INDISPONIVEL,
    ZONA_POR_ESCOLHER,
)
from .comprovativo_do_cliente import PEDE_O_COMPROVATIVO

#
# **Nenhum leva digitos**, e nao e estilo: os quatro saem pelas arestas da linha
# 34, que passam ao lado do `validate`. Um numero aqui era um numero sem *fact*
# a chegar ao cliente por um caminho que o validador nao ve. Ha ensaio que o
# mede sobre todos os textos deste modulo.

MSG_NAO_ENTENDI: Final = (
    "Não encontrei nada no catálogo da loja para o que pediu. Diga-me de outra "
    "maneira. Pode também falar com um colega da loja."
)
MSG_REPETIR: Final = (
    "Não consegui ouvir a nota de voz. Pode escrever a sua mensagem?"
)
#: A resposta a uma imagem, a um documento ou a uma localizacao, nas tres verticais.
MSG_SO_TEXTO: Final = "Por aqui só consigo ler mensagens escritas. Pode escrever o que precisa?"
#: A mesma, com uma encomenda por pagar: a imagem pode ser o comprovativo, e ele nao confirma
#: pagamento nenhum. O «já paguei» escrito avisa a loja numa cobranca manual, e nas outras
#: mostra como esta o pagamento: por isso o texto nao diz quem confirma.
MSG_SO_TEXTO_POR_PAGAR: Final = (
    "Por aqui só consigo ler mensagens escritas. Se já pagou o pedido, escreva «já "
    "paguei». Se é outra coisa, escreva o que precisa."
)
#: KAM-384, *proposta*. A imagem do cliente ficou guardada e nenhum passo a usa. Nao se diz que um
#: colega a ve: o Chatwoot ainda nao a mostra. A segunda e a de quem tem um pedido por pagar.
MSG_IMAGEM_RECEBIDA: Final = (
    "Recebi a imagem, mas não consigo ver o que ela mostra. Escreva o que procura, ou toque numa destas opções."
)
#: KAM-402, *proposta*: a mesma imagem, com um pedido por pagar por transferência. O primeiro toque dela e
#: o «É um comprovativo».
MSG_IMAGEM_OU_COMPROVATIVO: Final = (
    "Recebi a imagem, mas não consigo ver o que ela mostra. Se é o comprovativo do pagamento, toque em "
    "«É um comprovativo». Se é outra coisa, escreva o que precisa, ou toque numa das outras opções."
)
MSG_IMAGEM_POR_PAGAR: Final = (
    "Recebi a imagem, mas uma imagem não confirma o pagamento. Se já pagou o pedido, escreva «já "
    "paguei». Se é outra coisa, escreva o que precisa, ou toque numa destas opções."
)

#: KAM-341 (defeito 5): a resposta ao «Cancelar», que saia com o texto de fora
#: de ambito. Nao diz «cancelei a encomenda»: o botao larga o carrinho. **So sai
#: sem encomenda por concluir**; com ela, sai o `TEXTOS_DO_CANCELAMENTO` (KAM-460).
MSG_CANCELADO: Final = (
    "Está bem, não avanço com esse pedido. Se quiser outra coisa, diga-me o que procura."
)

#: KAM-341 (defeitos 2 e 3): a resposta a um botao que o Vendedor nao conhece —
#: o «Continuar» do aviso de consentimento e o caso medido. Pede o que o cliente
#: procura em vez de reclassificar uma frase de outro turno.
MSG_DIGA_O_QUE_PROCURA: Final = (
    "Obrigado. Diga-me o que procura, e eu ajudo."
)
MSG_FORA_DE_AMBITO: Final = (
    "Só posso ajudar com os produtos, os preços e os pedidos desta loja. "
    "Prefere falar com um colega da loja?"
)

#: KAM-583. *Proposta* ao fundador. O que se diz a quem se despede, e a quem pede para um pedido ja feito o
#: que so a loja faz. As ultimas tres oferecem o colega e nao o chamam: a passagem guarda os avisos do pedido.
TEXTOS_DOS_ASSUNTOS: Final = {
    "de_nada": "De nada. Se precisar de mais alguma coisa, escreva aqui.",
    "esta_bem": "Está bem. Se precisar de mais alguma coisa, escreva aqui.",
    "por_registar": (
        "Está bem. O pedido ainda não ficou registado. Para continuar, escreva «ver carrinho»."
    ),
    "pos_venda": "Quem trata disso é uma pessoa da loja. Prefere falar com um colega da loja?",
    "mudar_a_entrega": (
        "Num pedido já registado, só a loja pode mudar onde o recebe. Prefere falar com um colega da loja?"
    ),
    "corrigir_dados": (
        "Quem corrige os seus dados é uma pessoa da loja. Prefere falar com um colega da loja?"
    ),
    "desconto": (
        "Os preços são os que a loja marcou, e eu não os posso mudar. Um desconto, só a loja o pode dar. "
        "Prefere falar com um colega da loja?"
    ),
    "dia_da_entrega": (
        "O dia e a hora da entrega são com a loja, e eu não os posso marcar. Prefere falar com um colega da loja?"
    ),
    "taxas": "A taxa de entrega depende da zona:",
    "taxas_por_ler": (
        "Não consegui ver as taxas de entrega agora. Pergunte outra vez daqui a pouco. Pode também falar "
        "com um colega da loja."
    ),
}

#: KAM-333 (criterio 5): ja nao sai pelo `send` daqui. Vai ao HND no pedido da
#: passagem (`mensagem`), e e o anfitriao que a envia depois de a aceitar.
MSG_HUMANO_A_CAMINHO: Final = (
    "Vou passar a conversa a um colega da loja. Ele responde-lhe aqui."
)
#: KAM-607. Aprovados pelo fundador a 2026-12-31. O 111 e o numero unico da policia, dos bombeiros e da emergencia medica
#: (INDICIO: Radio Nacional de Angola, 2024-11-28; fontes em `docs/evidencia/KAM-607.md`).
#: A linha que vai a frente da resposta da loja quando so ha uma duvida, e a mesma que o HND manda primeiro.
MSG_LIGUE_PARA_O_111: Final = "Se você ou alguém ao pé de si corre perigo, ligue já para o 111."
MSG_PERIGO: Final = (
    "Se você ou alguém ao pé de si corre perigo, ligue já para o 111. "
    "Vou também passar a conversa a um colega da loja, que lhe responde aqui."
)
#: Sem prometer resposta: serve tambem a loja sem o atendimento configurado (KAM-447).
MSG_PERIGO_SEM_COLEGA: Final = (
    "Se você ou alguém ao pé de si corre perigo, ligue já para o 111. "
    "Não consigo passar a conversa a um colega agora, e não sei quando será possível."
)
MSG_DEGRADADO: Final = (
    "Não consigo passar a conversa a um colega agora. A loja responde-lhe aqui "
    "assim que puder."
)
#: Ao dono, no painel (KAM-526). Nao e um texto ao cliente.
MSG_SEM_PESSOA_NO_PAINEL: Final = (
    "Aqui no painel só responde o assistente. Para falar com uma pessoa, fale com a KAMBÁ. "
    "Pode continuar a escrever aqui."
)

#: As alternativas do `handoff_close` ao fim das 24 h (`01` §11.4 regra 4, e o
#: criterio 7 do KAM-034). A Messaging Policy exige que o cliente receba
#: **alternativas** — telefone, e-mail, loja —, e esta frase **nomeia as tres**.
#:
#: **O que ela nao traz sao os valores, e isso e a divida 124.** Um numero de
#: telefone ou um e-mail com digitos nao cabe num bloco `text` — o `renderizar`
#: levanta, de proposito, porque e a regra que impede prosa numerica (ADR-007) —
#: e nenhum dos cinco blocos do §9.1 leva uma cadeia opaca. O KAM-034 **nao
#: alarga a proibicao de digitos**: e uma regra de seguranca, e alarga-la para
#: caber uma morada era abrir o caminho a toda a prosa numerica.
#:
#: O credor fica nomeado: resolver a 124 e acrescentar um sexto bloco cuja
#: cadeia venha de um *fact* com proveniencia — o que torna o digito **citado**
#: em vez de livre, que e o que o ADR-007 protege de verdade — e isso e a
#: superficie do *renderer* do **KAM-032**, com o **KAM-123** como o outro
#: consumidor que vai bater nisto (a referencia de pagamento do §14).
MSG_ALTERNATIVAS: Final = (
    "Ainda não houve resposta de um colega. Pode ligar para a loja, escrever "
    "um e-mail, ou passar por lá; ou escrever-me outra vez por aqui."
)

#: A identificacao quando a persona nao traz `apresentacao` (ver a
#: `_apresentacao`). Identifica na mesma, que e o que o §8.4 pede.
MSG_APRESENTACAO_SEM_NOME: Final = (
    "Sou o assistente automático desta loja. Posso ajudar com produtos, preços "
    "e pedidos."
)
MSG_CARTAO: Final = (
    "Por segurança, não envie dados de cartão ou de conta por aqui. A loja "
    "nunca os pede nesta conversa."
)

#: KAM-033. O texto do `abuse` (§8.4, quinta linha): neutro, sem repetir o que
#: o cliente escreveu, e com a saida para uma pessoa.
MSG_ABUSO: Final = (
    "Vamos manter a conversa com respeito. Posso ajudar com os produtos, os "
    "preços e os pedidos desta loja, ou passar a um colega."
)

#: KAM-033, criterio 5: a conversa pausada por abuso repetido. KAM-343: nao
#: promete um colega, porque ninguem foi chamado, e e o mesmo texto que o HND
#: manda com `doBot: false` (`MSG_PAUSADA_POR_ABUSO`, `hnd_servidor.ts`): a
#: pausa entra antes de esta resposta sair, e o guarda cala-a.
MSG_PAUSADA: Final = (
    "Vou fazer uma pausa nesta conversa. Quando quiser continuar, é só "
    "escrever-me."
)

#: KAM-033, criterio 6: uma resposta que o `guard_out` bloqueou. **Nao diz
#: porque**: explicar que se bloqueou um telefone ou uma promessa era ensinar a
#: contornar a regra, e a resposta segura e a mesma para as tres violacoes.
MSG_SAIDA_BLOQUEADA: Final = (
    "Não consigo responder a isso por aqui. Prefere falar com um colega da loja?"
)

#: KAM-033: o texto do *cool-down*. Leva o botao de humano ao lado
#: (`botoes_seguros_da_guarda`), porque a revisao adversarial mediu que sem ele
#: o cliente nao chegava a uma pessoa durante uma hora (achado 6).
MSG_COOLDOWN: Final = (
    "Um colega da loja vai responder-lhe aqui. Se preferir, toque em falar com humano."
)

#: KAM-220. A oferta do orcamento de um `sob_consulta`, com o botao
#: `confirm:{oferta}` ao lado. **Nao promete preco nem prazo**: diz quem o da.
MSG_ORCAMENTO_OFERTA: Final = (
    "O preço deste artigo é dado pelo dono da loja. Quer que lhe peça o orçamento?"
)
MSG_PEDIDO_REGISTADO: Final = (
    "O seu pedido ficou registado. A loja confirma o pagamento e avisa aqui."
)

#: KAM-361. **Aprovado pelo fundador a 2026-12-16** (D1). O pedido registado quando a
#: mensagem seguinte sao as instrucoes do pagamento manual (a de demonstracao
#: incluida), que pedem ao cliente «paguei»: o `MSG_PEDIDO_REGISTADO` dizia que
#: a loja confirmava, e o cliente ficava sem saber se tinha de fazer alguma
#: coisa. So sai com `KAMBA_PAGAMENTO_DEPOIS_DO_REGISTO=ligada`, que tambem
#: garante que as instrucoes chegam depois. Registado em
#: `canon/textos-ao-cliente.yaml`.
TEXTOS_DO_REGISTO: Final = {
    "pedido_registado_manual": (
        "O seu pedido ficou registado. Na mensagem seguinte tem as instruções de pagamento."
    ),
}

#: KAM-358. Os tres textos da jornada, **aprovados pelo fundador a 2026-12-16**
#: («Aprovo», a cada um). So saem com `KAMBA_JORNADA_DO_VENDEDOR=ligada`
#: (`Dependencias.jornada`). Registados em `canon/textos-ao-cliente.yaml`.
TEXTOS_DA_JORNADA: Final = {
    # A resposta a uma saudacao sem mais nada («ola», «bom dia»): diz o que o
    # assistente faz e pede o produto, sem oferecer o colega.
    "boas_vindas": (
        "Olá! Posso dizer-lhe o preço e se há stock dos produtos desta loja, e "
        "registar o seu pedido. Que produto procura?"
    ),
    # O «quero comprar» que nao nomeia o artigo, sem oferta recente.
    "qual_artigo": "Qual é o artigo que quer comprar? Diga-me o nome.",
    # O passo seguinte depois de um artigo com stock, sem carrinho no turno. Pede
    # a forma que o `classify` e o `ler_quantidade` leem («quero 2»): um
    # numero solto nao e compra, e sem digitos, que um bloco `text` nao leva.
    "passo_seguinte": "Quer pedir? Escreva «quero» e o número de unidades.",
    # KAM-356: um «ver mais» de uma pesquisa antiga (expirada ou ja substituida),
    # aprovado pelo fundador a 2026-12-21 («Aprovo o texto»).
    # Nao reabre a pagina antiga — pede uma pesquisa nova.
    "pesquisa_expirou": "Essa lista de produtos já expirou. Diga-me outra vez o que procura.",
    # KAM-386, por aprovar. A lista dos parecidos vem logo a seguir.
    "nada_nesse_preco": "Não encontrei nada dentro desse preço. O mais parecido que a loja tem:",
    "nada_com_tudo": "Não encontrei nada com tudo o que pediu. O mais parecido que a loja tem:",
    # KAM-415, por aprovar. O cliente disse para que serve, ou outro nome: e um palpite, e diz-se.
    "pela_descricao": "Pelo que escreveu, pode ser isto:",
}

#: KAM-387, *proposta*. Quando a pesquisa nao da nada, ou so da artigos esgotados: o que se oferece em
#: vez disso, numa lista cuja ultima linha e o colega. So saem com `KAMBA_AJUDA_NA_PESQUISA=ligada`.
TEXTOS_DA_AJUDA: Final = {
    # A seguir a pergunta das boas-vindas.
    "dica": "Escreva o nome, a marca, a referência ou uma descrição.",
    "procurar_com_dica": "Que produto procura? Escreva o nome, a marca, a referência ou uma descrição.",
    "resultados": "Encontrei estes produtos:",
    # Depois do «Não encontrei esse artigo no catálogo da loja.».
    "categorias": "Escreva-o de outra maneira, ou escolha uma categoria da lista.",
    "categorias_sem_stock": "Para ver outros produtos, escolha uma categoria da lista ou escreva o que procura.",
    "alternativas": "Da mesma categoria, a loja tem:",
    # KAM-670. A quem pergunta o que se vende; a segunda, quando nao ha categorias ou nao se leram.
    "o_que_vende": "Escolha uma categoria para ver os produtos, ou escreva o nome do que procura.",
    "sem_categorias": "Diga-me o que procura: escreva o nome, a marca ou o tipo de produto, e eu vejo se a loja o tem.",
}

#: KAM-413, *proposta*: o fundador aprova-o antes de a `KAMBA_SUGESTOES` se ligar em producao. Diz porque o
#: «Confirmar» nao esta nesta mensagem, e onde se segue.
TEXTOS_DA_SUGESTAO: Final = {
    "juntar": (
        "Se quiser juntar mais alguma coisa, a loja também tem estes produtos. "
        "Para continuar com o pedido, toque em «Não, obrigado»."
    ),
}

#: KAM-383, *proposta*: o fundador aprova-os antes de a `KAMBA_MENU_DE_ENTRADA` se ligar. A resposta a
#: uma saudacao: o que ficou a meio, ou o menu. So saem pelo `safe_reply`, e o numero e o total vem do COM.
TEXTOS_DA_ENTRADA: Final = {
    "ola": "Olá!",
    # Quem ja falou com o assistente desta loja.
    "ola_de_volta": "Olá outra vez!",
    "menu": "Escreva o nome do produto que procura, ou escolha uma opção da lista.",
    # O detalhe de cada linha do menu.
    "detalhe_vende": "O que a loja tem à venda",
    "detalhe_comprar": "Já sei o que quero",
    "detalhe_procurar": "Ver preços e stock",
    "detalhe_pedido": "Ver como está ou como pagar",
    "detalhe_loja": "Onde fica e quando abre",
    "detalhe_humano": "Uma pessoa da loja responde-lhe",
    "comprar": "O que quer comprar? Escreva a quantidade e o nome do produto.",
    "procurar": "Que produto procura? Escreva o nome, a marca ou o tipo de produto.",
    "por_pagar": "Tem o pedido {numero}, de {total}, por pagar.",
    "por_pagar_sem_total": "Tem o pedido {numero} por pagar.",
    # Antes da frase da consulta, quando o pagamento nao fechou a primeira (KAM-403).
    "sobre_o_pedido": "Sobre o pedido {numero}:",
    "outros_por_pagar": "Tem mais pedidos por pagar. Para os ver, escreva «os meus pedidos».",
    "carrinho_de_um": "Tem um artigo no carrinho, ainda por pedir.",
    "carrinho": "Tem {quantos} artigos no carrinho, ainda por pedir.",
    # KAM-672, *propostas*. A seguir vem a frase `menu`, com a lista.
    "o_que_faco": (
        "Sou o assistente automático desta loja: mostro produtos e preços, ajudo a fazer o pedido e digo como ele está."
    ),
    "sou_automatico": (
        "Sou o assistente automático desta loja, e não uma pessoa. Se preferir uma, escolha «Falar com um colega»."
    ),
    "sou_automatico_a_meio": (
        "Sou o assistente automático desta loja, e não uma pessoa. Prefere falar com um colega da loja?"
    ),
    # A segunda mensagem seguida que nao se percebe, sozinha ou com as opcoes que o cliente ja tinha; e a terceira.
    "por_exemplo": (
        "Ainda não percebi o que precisa. Pode escrever, por exemplo, «o que vendem?», «o meu pedido» ou «onde fica a loja?»."
    ),
    "por_exemplo_com_opcoes": (
        "Ainda não percebi o que quer. Toque numa destas opções, ou escreva, por exemplo, «menu» ou «o meu pedido»."
    ),
    "continuo_sem_perceber": "Continuo sem perceber. Prefere falar com um colega da loja?",
    "o_que_fazer_agora": "Toque no que quer fazer, ou escreva o nome do produto que procura.",
}

#: KAM-460. **Aprovados pelo fundador a 2026-12-24.** O «cancelar» com uma encomenda no COM, que ele nao
#: cancela. As que oferecem o colega acabam na pergunta do colega, para o «sim» lhe responder (KAM-341),
#: e so saem pelo `safe_reply`: as referencias vem do COM. As tres ultimas sao avisos, sem elas.
TEXTOS_DO_CANCELAMENTO: Final = {
    "continua": (
        "O seu pedido {pedido} continua registado. Se o quer cancelar, não o consigo fazer por "
        "aqui. Prefere falar com um colega da loja?"
    ),
    "continuam": (
        "Os seus pedidos {pedidos} continuam registados. Se os quer cancelar, não o consigo "
        "fazer por aqui. Prefere falar com um colega da loja?"
    ),
    "continuam_e_mais": (
        "Tem vários pedidos que continuam registados, e os mais recentes são {pedidos}. Se os "
        "quer cancelar, não o consigo fazer por aqui. Prefere falar com um colega da loja?"
    ),
    "por_confirmar": (
        "Não consegui confirmar se tem algum pedido registado na loja, e por isso não lhe digo "
        "que ficou cancelado. Prefere falar com um colega da loja?"
    ),
    # O cliente escreveu uma referencia que nao e de nenhuma encomenda por concluir dele.
    "por_achar": (
        "Não encontro o pedido {pedido} entre os seus pedidos por concluir, e por isso não lhe "
        "digo que ficou cancelado. Prefere falar com um colega da loja?"
    ),
    "nenhum": (
        "Não encontro nenhum pedido seu por concluir. Prefere falar com um colega da loja?"
    ),
    "fica_como_esta": "Está bem, não cancelei nada. Se precisar de outra coisa, diga-me.",
    "carrinho_largado": "Está bem, esvaziei o carrinho.",
    # KAM-471: havia so um carrinho, e nenhum pedido registado.
    "so_havia_carrinho": (
        "Está bem, esvaziei o carrinho. Se quiser outra coisa, diga-me o que procura."
    ),
    "aviso_continua": (
        "O que já tinha pedido continua registado, e não o consigo cancelar por aqui. "
        "Para isso, pode falar com um colega da loja."
    ),
    "aviso_por_confirmar": (
        "Não consegui confirmar o que tem registado na loja. Para cancelar um pedido, pode "
        "falar com um colega da loja."
    ),
}

#: KAM-399. ***Proposta*, por aprovar pelo fundador.** Cancelar uma encomenda registada: as perguntas,
#: o que aconteceu, e porque nao se pode. So saem com a `COM_CANCELAMENTO` do COM, e pelo `safe_reply`
#: ou pelo `payment_resume`: as referencias e os totais vem do COM. As duas perguntas de confirmacao
#: acabam com a referencia, que e por onde o «sim» escrito se le (`cancelar_encomenda._CONFIRMACAO`).
TEXTOS_DE_CANCELAR_A_ENCOMENDA: Final = {
    "confirmar": (
        "Este pedido{valor} ainda não está pago. Se o cancelar, os artigos deixam de estar "
        "guardados para si. Quer cancelar o pedido {pedido}?"
    ),
    # KAM-586: por aceitar pela loja ainda nao ha nada guardado (KAM-432, a reserva nasce com o aceite).
    "confirmar_por_aceitar": (
        "A loja ainda não aceitou este pedido{valor} e não tem nada a pagar. Quer cancelar o pedido {pedido}?"
    ),
    "confirmar_paga": (
        "Este pedido{valor} já está pago, e é a loja que decide se o cancela e lhe devolve o "
        "dinheiro. Quer pedir à loja que cancele o pedido {pedido}?"
    ),
    "qual_cancelar": (
        "Tem mais de um pedido registado. Qual quer cancelar? Escolha na lista, ou escreva o "
        "número do pedido."
    ),
    # Largou o carrinho, e pode nao querer mais nada: nao se pergunta, oferece-se.
    "continua_outro": (
        "Está bem, esvaziei o carrinho. O seu pedido {pedido} continua registado. Se também o "
        "quer cancelar, escolha «Cancelar pedido»."
    ),
    "qual_tambem": (
        "Está bem, esvaziei o carrinho. Tem outros pedidos que continuam registados. Se também "
        "quer cancelar algum, escolha na lista, ou escreva o número do pedido."
    ),
    "cancelada": (
        "O pedido {pedido} ficou cancelado, e já não precisa de o pagar. Se quiser outra coisa, "
        "diga-me o que procura."
    ),
    "pedido": (
        "Pedi à loja que cancele o pedido {pedido}. Como já está pago, é a loja que decide. Se "
        "não tiver resposta, escreva-me ou fale com um colega da loja."
    ),
    "reembolso": (
        "O pedido {pedido} ficou cancelado. Para tratar da devolução do dinheiro, "
        "fale com um colega da loja."
    ),
    "ja_pedido": (
        "A loja já tem o seu pedido para cancelar o {pedido}, e ainda não respondeu. Pode também "
        "falar com um colega da loja."
    ),
    "mantida": (
        "Está bem, não cancelei nada. O pedido {pedido} continua registado. Estou aqui "
        "se precisar de mais alguma coisa."
    ),
    "mantida_por_ler": (
        "Está bem. Não consegui ver agora como está o pedido {pedido}. Pode perguntar-me por ele "
        "daqui a pouco, ou falar com um colega da loja."
    ),
    "cancelar_por_confirmar": (
        "Não consegui confirmar se o pedido ficou cancelado. Pode tentar outra vez, ou falar com "
        "um colega da loja. Quer cancelar o pedido {pedido}?"
    ),
    "cancelar_por_ler": (
        "Não consegui ver agora o pedido {pedido}, e não cancelei nada. Pode tentar outra vez, ou "
        "falar com um colega da loja."
    ),
    "recusa_em_verificacao": (
        "O pedido {pedido} tem um pagamento que a loja está a confirmar, e por isso não o consigo "
        "cancelar por aqui. Prefere falar com um colega da loja?"
    ),
    "recusa_com_recebido": (
        "A loja já recebeu uma parte do pagamento do pedido {pedido}, e por isso não o consigo "
        "cancelar por aqui. Prefere falar com um colega da loja?"
    ),
    "recusa_em_entrega": (
        "O pedido {pedido} já saiu para entrega, e por isso não o consigo cancelar por aqui. "
        "Prefere falar com um colega da loja?"
    ),
    "recusa_entregue": (
        "O pedido {pedido} já foi entregue, e por isso já não se pode cancelar. Prefere falar com "
        "um colega da loja?"
    ),
    "recusa_expirada": (
        "O prazo para pagar o pedido {pedido} já tinha terminado, e a loja já não conta com ele. "
        "Não precisa de o cancelar. Pode também falar com um colega da loja."
    ),
    "recusa_outra": (
        "O pedido {pedido} já não se pode cancelar por aqui. Prefere falar com um colega da loja?"
    ),
    "aviso_por_cancelar": (
        "O que já tinha pedido continua registado. Para o cancelar, escreva «cancelar»."
    ),
}

#: KAM-426. Aprovados pelo fundador a 2026-12-22, registados em `canon/textos-ao-cliente.yaml`.
TEXTOS_DA_ENCOMENDA: Final = {
    # Nao se percebeu quantas unidades. A resposta pode ser so o numero.
    "quantas_unidades": "Quantas unidades quer deste artigo? Escreva o número.",
    # A referencia dada nao e de um pedido deste contacto. A mesma frase para um que nao
    # existe e para um que e de outra pessoa (§6.2).
    "pedido_nao_encontrado": (
        "Não encontrei nenhum pedido seu com esse número. Confirme-o e "
        "envie-o outra vez."
    ),
    # Mais do que o `QUANTIDADE_MAXIMA` do carrinho. Sem o numero: o tecto e *proposta*.
    "acima_do_maximo": (
        "São mais unidades do que consigo registar por aqui. Escreva um número menor, "
        "ou fale com a loja."
    ),
    # KAM-459. Oferece o colega: o `compose` poe o botao dele ao lado (KAM-341).
    "falha_de_momento": (
        "O sistema da loja não respondeu agora, e não consegui tratar do seu pedido. "
        "Escreva-me o que quer outra vez daqui a pouco. Pode também falar com um colega da loja."
    ),
    # O cliente falou de um pagamento ou de um pedido e, no mesmo instante, de uma compra.
    "compra_por_repetir": (
        "Para a compra, escreva-me outra vez o que quer. Trato de um assunto de cada vez."
    ),
}

#: KAM-392. **Aprovados pelo fundador a 2026-12-23.** So saem com
#: `KAMBA_CARRINHO_DE_VARIAS_LINHAS=ligada`, desligada ate a medicao em `staging`.
TEXTOS_DO_CARRINHO: Final = {
    "mudar_o_que": "O que quer mudar no carrinho?",
    "alterar_qual": "De que artigo quer mudar a quantidade?",
    "remover_qual": "Que artigo quer tirar do carrinho?",
    "vazio": "O carrinho está vazio. Diga-me o que procura, e eu ajudo.",
    "cheio": (
        "O carrinho já não leva mais artigos diferentes. Pode pedir este e fazer "
        "outro a seguir, ou tirar um artigo."
    ),
    # KAM-682, *propostas*. Por baixo de «Valor máximo de um pedido por aqui: N Kz», com a lista do «Mudar carrinho»: um
    # artigo com varias unidades, varios artigos, uma so unidade, e quando e so a taxa de entrega que o faz passar.
    "unidades_passam_o_maximo": (
        "Este pedido passa esse valor. Para continuar, peça menos unidades. "
        "Pode também falar com um colega da loja."
    ),
    "pedido_passa_o_maximo": (
        "Este pedido passa esse valor. Para continuar, tire um artigo ou peça menos unidades. "
        "Pode também falar com um colega da loja."
    ),
    "artigo_passa_o_maximo": (
        "Este pedido passa esse valor. Pode tirar este artigo e escolher outro, ou falar com um colega da loja."
    ),
    "entrega_passa_o_maximo": (
        "Com a entrega, este pedido passa esse valor. Para continuar, pode mudar a entrega ou o carrinho. "
        "Pode também falar com um colega da loja."
    ),
    # Oferece o colega: o `compose` poe o botao dele ao lado (KAM-341).
    "por_actualizar": (
        "Não consegui mudar o carrinho agora, e ficou como estava. Tente outra vez. "
        "Pode também falar com um colega da loja."
    ),
    # KAM-461, aprovado a 2026-12-24. Vem por baixo do nome do artigo.
    "tirar_ou_manter": "Quer tirar este artigo do carrinho, ou mantê-lo?",
    # KAM-685, *proposta*. Vem por baixo do nome do artigo e das unidades que o carrinho leva.
    "ficar_ou_juntar": (
        "É o que já tem no carrinho. Quer ficar só com a quantidade que pediu agora, ou juntá-la a esta?"
    ),
    # Estas duas vem por baixo do nome do artigo.
    "retirado": "Este artigo saiu do carrinho, porque já não está à venda.",
    "retirado_sem_stock": (
        "Este artigo saiu do carrinho, porque já não há unidades suficientes."
    ),
    "vencido": "O carrinho que tinha passou do prazo, e os artigos dele já não contam.",
    "lista_antiga": "Essa lista já não está válida. Este é o seu carrinho como está agora.",
    # KAM-598, *proposta*.
    "faltam_artigos": "Ainda não juntei tudo o que pediu. Para o artigo que falta, escreva «quero comprar» e o nome dele.",
    # KAM-393, aprovados a 2026-12-24. O carrinho de outra conversa: a primeira sai com o total e o botao, a
    # segunda quando nenhum artigo dele sobrou.
    "guardado": (
        "Guardei o carrinho que deixou a meio. Está assim, com os preços de agora, e pode "
        "confirmá-lo no botão."
    ),
    "guardado_sem_artigos": "Fui ver o carrinho que deixou a meio.",
    "substituido": "Comecei um carrinho novo. O que tinha deixado a meio já não conta.",
    "fora_da_loja": "Do carrinho que deixou a meio saiu o que já não está à venda.",
    # A encomenda pode ter nascido sem o assistente o saber: nao convida a comprar outra vez.
    "por_verificar": (
        "Esse pedido ainda está por verificar com a loja. Prefere falar com um colega da loja?"
    ),
}

#: KAM-440. *Proposta* ao fundador. So sai com `KAMBA_ENCOMENDA_INCERTA=ligada`. As que dizem como ficou
#: estao no `eventos/incertas.py`, e sao elas que cumprem o «digo-lhe aqui».
TEXTOS_DA_INCERTA: Final = {
    "a_confirmar": (
        "O sistema da loja não me respondeu a tempo. Estou a confirmar se o seu pedido ficou registado, e "
        "digo-lhe aqui dentro de alguns minutos. Não precisa de o fazer outra vez."
    ),
}

#: KAM-458. **Aprovados pelo fundador a 2026-12-24.** So saem com
#: `KAMBA_TRADUTOR_DE_ESCOLHAS=ligada`. Os quatro primeiros saem por cima da lista de
#: quantidades, no lugar do `passo_seguinte` e do `quantas_unidades`, que mandavam escrever. A
#: lista para em dez, e com mais do que isso em stock o texto diz como pedir mais.
TEXTOS_DAS_ESCOLHAS: Final = {
    "quantas_na_lista": "Quer pedir? Escolha na lista quantas unidades.",
    "quantas_na_lista_ou_mais": (
        "Quer pedir? Escolha na lista quantas unidades, ou escreva o número se quiser mais."
    ),
    # KAM-679, *proposta*: por baixo de «Nao ha unidades suficientes». Nao perguntam «quer menos?», que
    # pedia um sim. O ultimo sai com o carrinho a vista, que leva os botoes da mensagem.
    "menos_na_lista": "Escolha na lista um número mais pequeno.",
    "menos_na_lista_ou_mais": "Escolha na lista um número mais pequeno, ou escreva-o.",
    "menos_por_escrito": "Se quiser menos unidades, escreva o número.",
    "quantas_do_artigo": "Quantas unidades quer deste artigo? Escolha na lista.",
    "quantas_do_artigo_ou_mais": (
        "Quantas unidades quer deste artigo? Escolha na lista, ou escreva o número se quiser mais."
    ),
    # KAM-642, *proposta*. Com as opcoes do carrinho outra vez: nada ficou marcado nem registado.
    "dia_com_a_loja": (
        "O dia e a hora da entrega são com a loja, e eu não os posso marcar. O pedido ainda não ficou "
        "registado: para continuar, escolha uma destas opções."
    ),
    "qual_das_opcoes": "Não percebi qual quer. Escolha uma destas opções.",
    # KAM-480. O cliente escreveu o nome do botao e percebeu-se: falta so o toque, que e o que
    # autoriza. *Proposta* ao fundador, a primeira ja lida por ele.
    "toque_para_pedir": "Para registar o pedido, toque numa destas opções.",
    "toque_para_escolher": "Para escolher, toque numa destas opções.",
    # KAM-681, *proposta*. «manda o IBAN» com o carrinho por confirmar.
    "paga_se_depois": (
        "Paga-se depois de registar o pedido: os dados para pagar vêm com ele. Para continuar, toque "
        "numa destas opções."
    ),
    # KAM-587. *Proposta* ao fundador. O carrinho e o pedido ficam como estao ate a resposta.
    "quer_esvaziar": "Quer esvaziar o carrinho? Enquanto não escolher, fica como está.",
    "o_que_quer": "Não percebi o que precisa. Escolha uma destas opções, ou escreva de outra maneira.",
    "um_colega": "Prefere falar com um colega da loja?",
}

#: KAM-388, aprovados pelo fundador a 2026-12-25. Saem com a flag `KAMBA_FICHA_DO_PRODUTO`.
TEXTOS_DA_FICHA: Final = {
    "o_que_fazer": "O que quer fazer?",
    "sem_detalhes": "Os detalhes deste produto não estão disponíveis de momento.",
}

#: KAM-389. *Proposta* ao fundador. Saem com a flag `KAMBA_VARIANTES`. O `{eixo}` e o nome que o dono
#: escreveu («cor», «tamanho»), e por isso a pergunta vai num *fact*, e nao em prosa.
TEXTOS_DAS_VARIANTES: Final = {
    "qual": "Que {eixo} quer?",
    "esgotado": "Essa opção está esgotada neste momento.",
    "inexistente": "Este produto não tem essa opção.",
    "so_desta": "A quantidade é só para esta opção.",
}

#: KAM-409. **Aprovados pelo fundador a 2026-12-24.** Saem com a flag
#: `KAMBA_CONSULTA_DA_ENCOMENDA`.
TEXTOS_DA_CONSULTA: Final = {
    # KAM-674. A mesma linha das instrucoes de pagamento.
    "pode_pagar_ate": "Pode pagar até: {ate}",
    "sem_pedidos": (
        "Não tem nenhum pedido por concluir nesta loja. Para saber de um pedido já fechado, "
        "envie-me o número do pedido. Pode também falar com um colega da loja."
    ),
    "escolha_o_pedido": "Tem mais de um pedido por concluir. Qual quer ver?",
    "ha_mais_pedidos": (
        "Tem mais pedidos por concluir do que cabem na lista. Escolha um, ou envie-me o "
        "número do pedido que procura."
    ),
    "qual_pagou": (
        "Tem mais de um pedido à espera de pagamento. Qual deles pagou? Se não estiver na "
        "lista, envie-me o número do pedido."
    ),
    # Depois de «paguei os dois»: cada pagamento declara-se com um toque.
    "um_de_cada_vez": (
        "Só consigo registar um pagamento de cada vez. Escolha primeiro um dos pedidos na lista."
    ),
    # Estes dois saem com o botao do colega.
    "prazo_passou": (
        "O prazo para pagar este pedido já passou. Prefere falar com um colega da loja?"
    ),
    "pagamento_indisponivel": (
        "Não consegui obter agora os dados de pagamento deste pedido. Tente outra vez daqui a "
        "pouco. Pode também falar com um colega da loja."
    ),
    # KAM-407, *proposta*. Sai com a `KAMBA_COMPROVATIVO_DA_VENDA`.
    "comprovativo_indisponivel": (
        "Não consegui obter agora o comprovativo deste pedido. Tente outra vez daqui a pouco. Pode "
        "também falar com um colega da loja."
    ),
}

#: KAM-409, aprovados a 2026-12-24. O estado de cada encomenda por concluir, no detalhe de uma linha da
#: lista (com o total, ate setenta e dois caracteres). As concluidas nao estao aqui.
ROTULO_DO_ESTADO: Final = {
    "criada": "Registado",
    "aguarda_pagamento": "À espera do pagamento",
    "pendente_confirmacao": "Pagamento por confirmar",
    "paga": "Pago",
    "em_entrega": "A caminho",
    "entrega_falhada": "Entrega por resolver",
    "em_disputa": "Em análise",
    "reembolso_pendente": "Reembolso em curso",
}

#: KAM-675, *proposta*. Uma entregue so entra na lista enquanto o cliente nao disser que a recebeu.
ROTULO_POR_CONFIRMAR: Final = "Entregue, por confirmar"

#: KAM-471, aprovado a 2026-12-24. No lugar do «À espera do pagamento», quando ja nao se paga por aqui.
ROTULO_DO_PRAZO_TERMINADO: Final = "Prazo de pagamento terminado"

#: KAM-397. **Aprovados pelo fundador a 2026-12-24.** So saem com
#: `KAMBA_PONTOS_DE_LEVANTAMENTO=ligada`.
TEXTOS_DO_LEVANTAMENTO: Final = {
    "qual_ponto": "Onde quer levantar o pedido? Escolha o ponto na lista.",
    "ponto_indisponivel": (
        "Esse ponto de levantamento já não está disponível. Escolha outro na lista."
    ),
    # KAM-391, *propostas*: nem todos os pontos tem o carrinho inteiro. A segunda sai com a lista
    # do «Mudar carrinho».
    "ponto_sem_tudo": "Nesse ponto não há tudo o que pediu. Escolha outro na lista.",
    "nenhum_com_tudo": (
        "Nenhum ponto de levantamento tem, sozinho, tudo o que pediu. O que quer mudar no carrinho?"
    ),
    # Um so artigo: ou so ha menos do que pediu, ou esta num armazem onde ninguem levanta.
    "nenhum_com_o_artigo": (
        "Nenhum ponto de levantamento tem agora este artigo nessa quantidade. Pode mudar o carrinho "
        "ou falar com um colega da loja."
    ),
    # Estas duas oferecem o colega: o `compose` poe o botao dele ao lado (KAM-341).
    "sem_pontos": (
        "A loja ainda não indicou onde se levantam os pedidos, e por isso não consigo "
        "registar o seu por aqui. Prefere falar com um colega da loja?"
    ),
    "ponto_por_ler": (
        "Não consegui confirmar agora onde se levanta o pedido. Toque em «Ver o carrinho» "
        "daqui a pouco para tentar outra vez. Pode também falar com um colega da loja."
    ),
    # O toque no «Confirmar» falhou por aqui, e o carrinho esta outra vez no ecra com o botao.
    "por_confirmar_outra_vez": (
        "Não consegui registar o pedido agora. Pode confirmar outra vez no botão."
    ),
}

#: KAM-395, aprovados pelo fundador a 2026-12-25, menos a `referencia` (KAM-505, *proposta*): basta
#: escrever, e o botao da localizacao sai noutra mensagem, que o WhatsApp do computador nao mostra.
#: So saem com `KAMBA_ENTREGA_AO_DOMICILIO=ligada`.
#: **Nenhum tem algarismos**: a zona e o preco saem na linha ao lado, de um *fact*.
TEXTOS_DA_ENTREGA: Final = {
    "qual_modalidade": "Como quer receber o pedido?",
    "so_levantamento": "O pedido levanta-se na loja.",
    # KAM-681, *proposta*. So com as entregas ligadas e nenhuma zona activa: sem isso nao se sabe.
    "nao_entrega": "Esta loja não faz entregas. O pedido levanta-se na loja.",
    "qual_zona": "Onde é a entrega? Escolha a zona na lista, ou escreva o bairro.",
    "qual_bairro": "Em que bairro é a entrega? Escolha na lista.",
    "escreva_o_bairro": "Em que bairro é a entrega? Escreva o nome.",
    "referencia": (
        "Escreva a rua e um ponto de referência para a entrega. Se a entrega é noutro sítio, "
        "escreva «outra zona»; para voltar atrás, «voltar»."
    ),
    # KAM-598, *proposta*. A marca troca-se pela morada em recolha, como na revisao.
    "e_esta_a_morada": "É esta a morada da entrega?\n[morada de entrega]",
    "morada_guardada": (
        "A loja recebe a morada com o pedido. Se faltar alguma coisa, escreva-a antes de confirmar."
    ),
    "morada_antes_da_zona": "Ainda não guardei a morada. Escreva-a outra vez quando eu a pedir, por favor.",
    "outro_pedido": "Vi também a sua outra mensagem. Escreva-a outra vez a seguir, por favor.",
    "sem_entrega": "Este pedido só pode ser levantado na loja.",
    "sem_levantamento": "Este pedido só pode ser entregue, e não levantado.",
    "zona_indisponivel": "A loja já não entrega nessa zona.",
    "varias_zonas": "Esse sítio pode ser em mais do que uma zona.",
    # KAM-642, *proposta*. A quem ainda nao viu a lista das zonas.
    "fora_destas_zonas": "Esse sítio não está nas zonas de entrega da loja, que são as desta lista.",
    "dia_com_a_loja": "O dia e a hora da entrega são com a loja, e eu não os posso marcar.",
    "fora_das_zonas": "Esse sítio não está nas zonas de entrega da loja.",
    # Quem escreveu o nome de outra maneira ainda pode acertar: um erro de escrita nao e um «nao».
    "ou_levantar": (
        "Pode escrever só o nome do bairro, ou levantar o pedido na loja. Pode também falar com um "
        "colega da loja."
    ),
    "ou_um_colega": (
        "Pode escrever só o nome do bairro. Prefere falar com um colega da loja?"
    ),
    "bairro_de_outra_zona": "Esse bairro é de outra zona, e a taxa de entrega é a dela.",
    "pin_antes_da_zona": (
        "Recebi a localização, mas ainda preciso de saber a zona. Depois peço-lhe a "
        "localização outra vez."
    ),
    "pin_por_ler": (
        "Não consegui guardar a localização. Envie-a outra vez, ou escreva um ponto de referência."
    ),
    # Oferece o colega: o `compose` poe o botao dele ao lado quando nao ha outra pergunta (KAM-341).
    "por_ler": (
        "Não consegui guardar os dados da entrega agora. Toque em «Ver o carrinho» daqui a pouco "
        "para tentar outra vez. Pode também falar com um colega da loja."
    ),
    "resposta_por_guardar": "Não consegui guardar a sua resposta agora. Envie-a outra vez, por favor.",
    "morada_por_repetir": (
        "O pedido ainda não ficou registado, porque já não tenho a morada. Preciso dela outra vez."
    ),
}

#: KAM-400, aprovados a 2026-12-24. O meio de pagamento, na conversa. **Nenhum tem algarismos.** So saem com
#: `KAMBA_MEIOS_DE_PAGAMENTO=ligada`.
TEXTOS_DOS_MEIOS: Final = {
    # KAM-681, *proposta*. A quem pergunta como se paga sem ter pedido: nunca com um IBAN solto.
    "paga_se_com": "Nesta loja pode pagar com:",
    "os_dados_vem_com_o_pedido": "Registe primeiro o pedido aqui: os dados para pagar vêm com ele.",
    # A escolha fecha o carrinho, e diz-se antes do toque.
    "qual_meio": "Como quer pagar? O pedido fica registado quando escolher.",
    "meio_indisponivel": (
        "Essa forma de pagamento já não está disponível nesta loja, e o pedido ainda "
        "não ficou registado."
    ),
    "unico": "Forma de pagamento: {meio}.",
    "mudar_para": "Como quer pagar este pedido? Mude só se ainda não pagou.",
    "mudou": (
        "A forma de pagamento deste pedido passou a ser {meio}. Não use os dados de pagamento "
        "que recebeu antes. Se os novos não chegarem já a seguir, toque em «Ver como pagar»."
    ),
    "mudou_para_numerario": (
        "A forma de pagamento deste pedido passou a ser {meio}. Não use os dados de pagamento "
        "que recebeu antes."
    ),
    "ja_e_essa": "Este pedido já está com essa forma de pagamento.",
    "ficou_com": (
        "Este pedido já estava registado com outra forma de pagamento: {meio}. Se quiser outra, "
        "toque em «Mudar pagamento»."
    ),
    "indisponivel_no_pedido": (
        "Essa forma de pagamento já não está disponível nesta loja. O pedido fica como estava."
    ),
    # Estes quatro oferecem o colega: o botao dele sai ao lado (KAM-341).
    "sem_meios": (
        "A loja ainda não tem nenhuma forma de pagamento activa, e por isso não consigo "
        "registar o pedido por aqui. Prefere falar com um colega da loja?"
    ),
    "nao_ha_outra": (
        "Este pedido não tem outra forma de pagamento. Prefere falar com um colega "
        "da loja?"
    ),
    "ja_nao_muda": (
        "Já não consigo mudar a forma de pagamento deste pedido. Prefere falar com um colega "
        "da loja?"
    ),
    # KAM-432, *proposta*. Muda-se depois de a loja aceitar, com os dados de pagamento na mao.
    "por_aceitar": (
        "A loja ainda não respondeu ao seu pedido. Depois de ela o aceitar, já pode mudar a forma de "
        "pagamento. Pode também falar com um colega da loja."
    ),
    "por_mudar": (
        "Não consegui mudar agora a forma de pagamento. Tente outra vez daqui a pouco. Pode "
        "também falar com um colega da loja."
    ),
}

#: KAM-394, aprovados pelo fundador a 2026-12-25 (KAM-480). Os dados do cliente. **Nenhum repete o que o cliente escreveu, e nenhum
#: tem algarismos.** So saem com `KAMBA_IDENTIFICACAO_DO_CLIENTE=ligada`. A informacao ao titular
#: que a lei pede esta (a confirmar por parecer), no KAM-104.
TEXTOS_DOS_DADOS: Final = {
    "nome": (
        "Antes de registar o pedido, preciso do seu nome. Fica guardado para a loja tratar dos "
        "seus pedidos, e pode pedir para o apagar quando quiser. Como se chama?"
    ),
    "nome_invalido": (
        "Preciso do nome por letras, sem números nem símbolos, para a loja saber de quem é o "
        "pedido. Como se chama?"
    ),
    # *Proposta*, KAM-673: a quem escreve «confirmar» ou «obrigado» em vez do nome.
    "nome_falta": "Falta só o seu nome para registar o pedido. Como se chama?",
    "nome_recusa": (
        "Sem o nome não consigo registar o pedido por aqui. O carrinho continua à sua espera. "
        "Escreva o nome para continuar. Pode também falar com um colega da loja."
    ),
    "nome_duvida": (
        "O nome serve para a loja saber de quem é o pedido e tratar dele. Pode pedir para o apagar "
        "quando quiser. Como se chama?"
    ),
    "duvida": (
        "Serve só para a loja tratar dos seus pedidos, e pode pedir para o apagar quando quiser."
    ),
    "nome_trocado": "Fiquei com o último nome que escreveu.",
    "numero": (
        "A loja pode usar este número do WhatsApp para falar consigo sobre os seus pedidos?"
    ),
    "outro_numero": (
        "Escreva o número de telefone em que a loja pode falar consigo, ou toque em «Usar este "
        "número»."
    ),
    "numero_invalido": (
        "Não consegui ler um número de telefone. Escreva só os algarismos, ou comece por + e o "
        "indicativo se não for de Angola. Pode também tocar em «Usar este número»."
    ),
    "numero_recusa": (
        "Sem um número a loja não consegue tratar do pedido, e ele ainda não ficou registado. "
        "Toque em «Usar este número» ou escreva outro. Pode também falar com um colega da loja."
    ),
    "nif": "A loja precisa do seu NIF para passar a factura. Escreva-o, por favor.",
    "nif_invalido": (
        "Esse NIF não tem a forma certa: são dez algarismos, ou o número do bilhete de "
        "identidade. Pode escrevê-lo outra vez?"
    ),
    "nif_recusa": (
        # Nao «Escreva o NIF quando quiser»: a guarda de saida le um numero a seguir a «NIF», e troca o texto.
        "Esta loja só regista o pedido com o NIF. O carrinho continua à sua espera. Quando quiser, "
        "escreva o NIF. Pode também falar com um colega da loja."
    ),
    "segundo_contacto": (
        "Quer deixar outro número, para o caso de não atender? Escreva-o, ou toque em «Saltar»."
    ),
    "segundo_contacto_invalido": (
        "Não consegui ler um número de telefone. Escreva só os algarismos, ou comece por + e o "
        "indicativo se não for de Angola. Pode também tocar em «Saltar»."
    ),
    "email": (
        "Quer deixar um email, para a loja falar consigo sobre os pedidos? Escreva-o, ou toque em "
        "«Saltar»."
    ),
    "email_invalido": (
        "Esse email não está completo. Escreva-o outra vez, ou toque em «Saltar»."
    ),
    "observacoes": (
        "Quer dizer alguma coisa à loja sobre este pedido? Escreva-a numa só mensagem, ou toque "
        "em «Saltar»."
    ),
    "observacoes_invalido": (
        "Essa mensagem é comprida demais. Escreva-a mais curta, ou toque em «Saltar»."
    ),
    "observacoes_a_rever": (
        "Guardei a sua mensagem para a loja ler com o pedido, e o carrinho ficou como estava. Se era uma "
        "pergunta ou uma mudança, escreva-a outra vez agora."
    ),
    "outra_mensagem": "Vi também a sua outra mensagem. Escreva-a outra vez a seguir, por favor.",
    "falha": (
        "Não consegui guardar a resposta agora, e o pedido ainda não ficou registado. Responda "
        "outra vez daqui a pouco, por favor."
    ),
    "indisponiveis": (
        "Não consegui avançar com o pedido agora, e ele ainda não ficou registado. Toque outra vez "
        "em «Confirmar» daqui a pouco."
    ),
    "completos": "Obrigado, já tenho o que preciso. Falta confirmar o pedido no botão.",
    "completos_sem_carrinho": (
        "Obrigado, já tenho o que preciso. O pedido ainda não ficou registado: diga-me outra vez o "
        "que quer comprar."
    ),
    "apagar": (
        "Quer que esta loja apague os seus dados? Saem o nome, os contactos, o NIF, a morada, as conversas, "
        "o carrinho e as imagens que mandou. Ficam os pedidos e os pagamentos, com os comprovativos, "
        "porque a loja tem de os guardar."
    ),
    "apagados": (
        "Fica registado que quer apagar os seus dados, e não precisa de fazer mais nada. Começamos a apagar "
        "quando esta conversa parar, e acabamos no prazo de trinta dias. Se tiver um pedido por acabar, o "
        "nome, os contactos e a morada ficam até ele acabar, sem passar desse prazo. Só demora mais se a lei "
        "obrigar a loja a guardar os dados. Se voltar a escrever, respondo na mesma."
    ),
    "por_apagar": (
        "Não consegui apagar os seus dados agora. Tente outra vez daqui a pouco. Pode também falar "
        "com um colega da loja."
    ),
    # KAM-576. A marca troca-a o envio pelo endereco (`saida.MARCA_DA_COPIA`); sem ele, sai o `por_copiar`.
    "copia": (
        "Aqui está a cópia dos dados que a loja tem sobre si: [endereço da cópia]\n"
        "O endereço abre durante cinco minutos e é só para si: não o envie a ninguém. Se passar do tempo, "
        "escreva outra vez «cópia dos meus dados»."
    ),
    #: Por cima da pergunta, a quem pede as duas coisas de uma vez: depois de apagados ja nao ha copia.
    "copia_antes": (
        "Se quer uma cópia dos seus dados, peça-a antes de os apagar: escreva «cópia dos meus dados»."
    ),
    "por_copiar": (
        "Não consegui preparar a cópia dos seus dados agora. Peça-a outra vez daqui a pouco, ou fale com um "
        "colega da loja."
    ),
    "fica": "Está bem, não apaguei nada. Se quiser alguma coisa da loja, é só dizer.",
}

#: KAM-398, aprovados pelo fundador a 2026-12-25 (KAM-480). O resumo final, a lista do «Alterar» e o pedido refeito. Os
#: prazos e os valores nao estao aqui: levam numeros, e saem de *facts* (`tls/condicoes.py`).
TEXTOS_DA_REVISAO: Final = {
    # A marca troca-a o envio pelo nome (`saida.MARCA_DO_NOME`); sem nome guardado, a linha nao sai.
    "linha_do_nome": "Nome: [nome do cliente]",
    # Outra marca, trocada pela morada em recolha (`saida.MARCA_DA_MORADA_NO_RESUMO`).
    "linha_da_morada": "Entrega ao domicílio: [morada de entrega]",
    "nome_mudar": "Que nome quer que fique no pedido? Escreva-o, ou volte ao carrinho sem mudar nada.",
    "na_loja": "Entrega: levantamento na loja, sem taxa.",
    "desistir": "Se desistir, basta não pagar: não tem custos.",
    "desistir_na_entrega": "Se desistir, avise a loja antes da entrega.",
    "alterar_o_que": "O que quer alterar no pedido? O carrinho fica guardado.",
    # KAM-391: a loja pode ter outros, sem tudo o que o pedido leva.
    "ponto_unico": "Este é o único ponto onde pode levantar este pedido.",
    # Com o carrinho e o botao; a segunda, quando nenhum artigo sobrou.
    "refeito": "Este é o pedido que expirou, com os preços de agora. Pode confirmá-lo já a seguir.",
    "refeito_sem_artigos": "Fui ver o pedido que expirou.",
    "fora_do_pedido": "Desse pedido saiu o que já não está à venda.",
    # Com «Este e o pedido que expirou» antes, em vez da frase de sempre do preco.
    "preco_do_refeito": "O preço mudou desde esse pedido.",
    "ja_refeito": "Já voltou a fazer esse pedido. Para ver como está, escreva «os meus pedidos».",
    "ainda_conta": (
        "Esse pedido já não está expirado. Para ver como está, escreva «os meus pedidos»."
    ),
    "por_fechar": (
        "Tem outro carrinho à espera, e é esse que lhe mostro. Acabe-o ou cancele-o primeiro, e "
        "depois toque outra vez em «Refazer pedido»."
    ),
    "por_refazer": "Já não consigo refazer esse pedido. Diga-me o que procura, e eu ajudo.",
}

#: KAM-400, aprovados a 2026-12-24. Cada meio dentro de uma frase.
MEIO_POR_EXTENSO: Final = {
    "transferencia": "transferência bancária",
    "multicaixa_express": "Multicaixa Express",
    "numerario_loja": "numerário, na loja",
    "numerario_entrega": "numerário, na entrega",
}

#: O que o `compose` diz por cada aviso. **Uma entrada por valor do dominio
#: fechado**, e ha ensaio que o prova: um aviso sem frase era um aviso que o
#: cliente nunca via, e o §6.5 manda explicar.
FRASE_DO_AVISO: Final = {
    NOT_FOUND: "Não encontrei esse artigo no catálogo da loja.",
    OUT_OF_STOCK: "Não há unidades suficientes desse artigo neste momento.",
    # KAM-290. Estas duas sao as frases **sem** o carrinho: o turno nao o mostra,
    # e a frase nao o promete. Com ele, sai a do `FRASE_COM_O_CARRINHO`.
    PRICE_CHANGED: "O preço mudou desde que lhe mostrei este artigo.",
    LIMIT_EXCEEDED: (
        "Não consigo registar este pedido, por causa de um limite da loja. Se tem outro pedido por pagar, pode "
        "pagá-lo ou cancelá-lo e tentar outra vez. Um colega também pode ajudar."
    ),
    VALIDATION_ERROR: "Não consegui tratar esse pedido como estava escrito.",
    UPSTREAM_TIMEOUT: "O sistema da loja demorou a responder.",
    UPSTREAM_DOWN: "O sistema da loja não responde neste momento.",
    STALE_CONFIRMATION: (
        "Essa confirmação já não está válida. Se ainda quiser comprar, diga-me o "
        "que procura."
    ),
    # KAM-646. *Proposta*.
    PEDIDO_JA_REGISTADO: (
        "Esse pedido já ficou registado. Para ver como está, escreva: o meu pedido. "
        "Para comprar outra vez, diga-me o que procura."
    ),
    REFERENCIA_EM_FALTA: (
        "Diga-me o número do pedido e eu consulto-o."
    ),
    ARTIGO_EM_FALTA: TEXTOS_DA_JORNADA["qual_artigo"],
    QUANTIDADE_EM_FALTA: TEXTOS_DA_ENCOMENDA["quantas_unidades"],
    QUANTIDADE_ACIMA_DO_MAXIMO: TEXTOS_DA_ENCOMENDA["acima_do_maximo"],
    PEDIDO_NAO_ENCONTRADO: TEXTOS_DA_ENCOMENDA["pedido_nao_encontrado"],
    COMPRA_POR_REPETIR: TEXTOS_DA_ENCOMENDA["compra_por_repetir"],
    FALHA_DE_MOMENTO: TEXTOS_DA_ENCOMENDA["falha_de_momento"],
    ENCOMENDA_POR_CONFIRMAR: TEXTOS_DA_INCERTA["a_confirmar"],
    # KAM-356: o «ver mais» velho. Nasce no `retrieve`, mostra-se no `unknown_reply`.
    PESQUISA_EXPIRADA: TEXTOS_DA_JORNADA["pesquisa_expirou"],
    NADA_NESSE_PRECO: TEXTOS_DA_JORNADA["nada_nesse_preco"],
    NADA_COM_TUDO: TEXTOS_DA_JORNADA["nada_com_tudo"],
    PELA_DESCRICAO: TEXTOS_DA_JORNADA["pela_descricao"],
    # As tres perguntas da normalizacao (KAM-062). Sao a **unica** mensagem do
    # turno (`unknown_reply`), e por isso perguntas e nao avisos.
    TERMO_AMBIGUO: (
        "Essa palavra pode querer dizer mais de uma coisa. Pode dizer melhor o "
        "que procura?"
    ),
    MOEDA_ESTRANGEIRA: (
        "Só consigo procurar preços em kwanzas. Pode dizer o valor em Kz?"
    ),
    # Nao culpa o cliente: com o lexico vazio, a palavra «desconhecida» e muitas
    # vezes so um produto que a loja nao vende. Por isso guarda a saida do
    # `MSG_NAO_ENTENDI` — o colega da loja.
    TERMO_DESCONHECIDO: (
        "Não encontrei no catálogo da loja algumas das palavras que escreveu. "
        "Diga-me de outra maneira. Pode também falar com um colega da loja."
    ),
    # KAM-220. **Nenhuma diz um valor nem faz uma conta**: o preco de um
    # `sob_consulta` e o que o dono digitar, e chega numa proposta a parte.
    ORCAMENTO_PEDIDO: (
        "O preço deste artigo é dado pelo dono da loja. Já lhe pedi o orçamento, "
        "e a proposta chega-lhe aqui."
    ),
    ORCAMENTO_INDISPONIVEL: (
        "Não consegui pedir o orçamento por aqui. Prefere falar com um colega da loja?"
    ),
    ORCAMENTO_EM_CURSO: (
        "O dono ainda está a preparar o seu orçamento. Quando estiver pronto, "
        "recebe a proposta aqui."
    ),
    ORCAMENTO_FECHADO: (
        "Esse orçamento já não está válido. Se quiser, peço outro ao dono da loja."
    ),
    # KAM-318. O `AVISOS.aoCliente` do `manual.ts`, **sem o numero do pedido**:
    # tem algarismos, e um bloco `text` nao os leva (ver o `_blocos_dos_dados`).
    PAGAMENTO_DECLARADO: AO_CLIENTE_SEM_NUMERO,
    # KAM-402. A frase do toque em «Já paguei», que sai pela mesma porta.
    PEDE_COMPROVATIVO: PEDE_O_COMPROVATIVO,
    PAGAMENTO_QUAL_PEDIDO: (
        "Tem mais de um pedido à espera de pagamento. Diga-me o número do "
        "pedido que pagou."
    ),
    # Emenda de 17-12 ao KAM-318: aprovado pelo fundador, «Sim, aprovo o texto».
    PAGAMENTO_JA_PAGO: "Esse pedido já está pago.",
    # KAM-392.
    CONTINUAR_A_COMPRAR: MSG_DIGA_O_QUE_PROCURA,
    MUDAR_O_QUE: TEXTOS_DO_CARRINHO["mudar_o_que"],
    ALTERAR_QUAL: TEXTOS_DO_CARRINHO["alterar_qual"],
    FALTAM_ARTIGOS: TEXTOS_DO_CARRINHO["faltam_artigos"],
    REMOVER_QUAL: TEXTOS_DO_CARRINHO["remover_qual"],
    CARRINHO_VAZIO: TEXTOS_DO_CARRINHO["vazio"],
    CARRINHO_VENCIDO: TEXTOS_DO_CARRINHO["vencido"],
    LISTA_ANTIGA: TEXTOS_DO_CARRINHO["lista_antiga"],
    PEDIDO_POR_VERIFICAR: TEXTOS_DO_CARRINHO["por_verificar"],
    CARRINHO_CHEIO: TEXTOS_DO_CARRINHO["cheio"],
    CARRINHO_POR_ACTUALIZAR: TEXTOS_DO_CARRINHO["por_actualizar"],
    ARTIGO_RETIRADO: TEXTOS_DO_CARRINHO["retirado"],
    ARTIGO_RETIRADO_SEM_STOCK: TEXTOS_DO_CARRINHO["retirado_sem_stock"],
    QUAL_DAS_OPCOES: TEXTOS_DAS_ESCOLHAS["qual_das_opcoes"],
    CARRINHO_GUARDADO: TEXTOS_DO_CARRINHO["guardado_sem_artigos"],
    CARRINHO_SUBSTITUIDO: TEXTOS_DO_CARRINHO["substituido"],
    ARTIGO_FORA_DA_LOJA: TEXTOS_DO_CARRINHO["fora_da_loja"],
    CARRINHO_LARGADO: TEXTOS_DO_CANCELAMENTO["carrinho_largado"],
    PEDIDO_CONTINUA_REGISTADO: TEXTOS_DO_CANCELAMENTO["aviso_continua"],
    PEDIDO_POR_CANCELAR: TEXTOS_DE_CANCELAR_A_ENCOMENDA["aviso_por_cancelar"],
    CANCELAMENTO_POR_CONFIRMAR: TEXTOS_DO_CANCELAMENTO["aviso_por_confirmar"],
    FICAR_OU_JUNTAR: TEXTOS_DO_CARRINHO["ficar_ou_juntar"],
    TIRAR_OU_MANTER: TEXTOS_DO_CARRINHO["tirar_ou_manter"],
    SEM_PEDIDOS_POR_CONCLUIR: TEXTOS_DA_CONSULTA["sem_pedidos"],
    PONTO_POR_ESCOLHER: TEXTOS_DO_LEVANTAMENTO["qual_ponto"],
    PONTO_INDISPONIVEL: TEXTOS_DO_LEVANTAMENTO["ponto_indisponivel"],
    PONTO_SEM_STOCK: TEXTOS_DO_LEVANTAMENTO["ponto_sem_tudo"],
    LOJA_SEM_PONTOS: TEXTOS_DO_LEVANTAMENTO["sem_pontos"],
    PONTO_POR_LER: TEXTOS_DO_LEVANTAMENTO["ponto_por_ler"],
    SEM_ENTREGA: TEXTOS_DA_ENTREGA["sem_entrega"],
    ZONA_INDISPONIVEL: TEXTOS_DA_ENTREGA["zona_indisponivel"],
    ZONA_POR_ESCOLHER: TEXTOS_DA_ENTREGA["varias_zonas"],
    FORA_DESTAS_ZONAS: TEXTOS_DA_ENTREGA["fora_destas_zonas"],
    DIA_COM_A_LOJA: TEXTOS_DA_ENTREGA["dia_com_a_loja"],
    FORA_DAS_ZONAS: TEXTOS_DA_ENTREGA["fora_das_zonas"],
    BAIRRO_DE_OUTRA_ZONA: TEXTOS_DA_ENTREGA["bairro_de_outra_zona"],
    PIN_ANTES_DA_ZONA: TEXTOS_DA_ENTREGA["pin_antes_da_zona"],
    PIN_POR_LER: TEXTOS_DA_ENTREGA["pin_por_ler"],
    ENTREGA_POR_LER: TEXTOS_DA_ENTREGA["resposta_por_guardar"],
    MORADA_POR_REPETIR: TEXTOS_DA_ENTREGA["morada_por_repetir"],
    SEM_LEVANTAMENTO: TEXTOS_DA_ENTREGA["sem_levantamento"],
    MORADA_ANTES_DA_ZONA: TEXTOS_DA_ENTREGA["morada_antes_da_zona"],
    ENTREGA_OUTRA_MENSAGEM: TEXTOS_DA_ENTREGA["outro_pedido"],
    MEIO_POR_ESCOLHER: TEXTOS_DOS_MEIOS["qual_meio"],
    MEIO_INDISPONIVEL: TEXTOS_DOS_MEIOS["meio_indisponivel"],
    # O `compose` diz a pergunta do passo; esta e a de reserva.
    DADOS_EM_FALTA: TEXTOS_DOS_DADOS["nome"],
    DADOS_COMPLETOS: TEXTOS_DOS_DADOS["completos_sem_carrinho"],
    DADOS_INDISPONIVEIS: TEXTOS_DOS_DADOS["indisponiveis"],
    ALTERAR_O_PEDIDO: TEXTOS_DA_REVISAO["alterar_o_que"],
    PONTO_UNICO: TEXTOS_DA_REVISAO["ponto_unico"],
    PEDIDO_REFEITO: TEXTOS_DA_REVISAO["refeito_sem_artigos"],
    ARTIGO_FORA_DO_PEDIDO: TEXTOS_DA_REVISAO["fora_do_pedido"],
    PEDIDO_JA_REFEITO: TEXTOS_DA_REVISAO["ja_refeito"],
    CARRINHO_POR_FECHAR: TEXTOS_DA_REVISAO["por_fechar"],
    PEDIDO_POR_REFAZER: TEXTOS_DA_REVISAO["por_refazer"],
    PEDIDO_AINDA_CONTA: TEXTOS_DA_REVISAO["ainda_conta"],
}

#: KAM-290. A frase do aviso quando o **mesmo** turno mostra o carrinho que esta
#: a espera, com o total (um *fact* deste turno, revalidado no COM) e o botao
#: dele. E o `compose` que escolhe, pelo que mostra, e nao o no que escreveu o
#: aviso: uma frase que promete o carrinho num turno que nao o mostra era o
#: defeito que este ticket fecha.
FRASE_COM_O_CARRINHO: Final = {
    CARRINHO_GUARDADO: TEXTOS_DO_CARRINHO["guardado"],
    DADOS_COMPLETOS: TEXTOS_DOS_DADOS["completos"],
    PEDIDO_REFEITO: TEXTOS_DA_REVISAO["refeito"],
    PRICE_CHANGED: (
        "O preço mudou desde que lhe mostrei. Este é o valor novo, e pode "
        "confirmá-lo no botão."
    ),
    STALE_CONFIRMATION: (
        "Essa confirmação já não está válida. Este é o carrinho que está à espera "
        "da sua confirmação."
    ),
    PONTO_POR_LER: TEXTOS_DO_LEVANTAMENTO["por_confirmar_outra_vez"],
}

#: KAM-673. Com o carrinho e com a pergunta do que falta no lugar do botao: as mesmas, sem mandar ao botao. *Proposta*.
FRASE_SEM_O_BOTAO: Final = {
    CARRINHO_GUARDADO: "Guardei o carrinho que deixou a meio. Está assim, com os preços de agora.",
    PEDIDO_REFEITO: "Este é o pedido que expirou, com os preços de agora.",
    PRICE_CHANGED: "O preço mudou desde que lhe mostrei. Este é o valor novo.",
    STALE_CONFIRMATION: FRASE_COM_O_CARRINHO[STALE_CONFIRMATION],
}

#: O estado da encomenda (o `ORDER_STATES` do COM) dito ao cliente. Um estado
#: que nao esteja aqui nao se diz: a palavra da base nao e uma frase. A `criada`
#: so se ve no turno que cria a encomenda, e ai o `MSG_PEDIDO_REGISTADO` ja o diz.
FRASE_DO_ESTADO: Final = {
    "aguarda_pagamento": "O seu pedido está à espera do pagamento.",
    "pendente_confirmacao": "O seu pedido está à espera de que a loja confirme o pagamento.",
    "paga": "O pagamento do seu pedido está feito.",
    "expirada": "O prazo de pagamento do seu pedido terminou.",
    "em_entrega": "O seu pedido está a caminho.",
    "entrega_falhada": "A entrega do seu pedido não foi possível.",
    "entregue": "O seu pedido foi entregue.",
    "em_disputa": "O seu pedido está em análise.",
    "reembolso_pendente": "O reembolso do seu pedido está em curso.",
    "reembolsada": "O seu pedido foi reembolsado.",
    # KAM-554, *proposta*. Quem ja tinha pago perguntava por ele, e lia so que estava cancelado.
    "cancelada": "O seu pedido foi cancelado. Se já o pagou, fale com um colega da loja.",
}

#: Os botoes do turno de confirmacao (§7.3, fluxo de dois turnos).
BOTAO_CONFIRMAR: Final = "confirm:{cart_id}"
BOTAO_CANCELAR: Final = "cancelar"
BOTAO_HUMANO: Final = "falar_com_humano"
