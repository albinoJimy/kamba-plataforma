"""Os **vinte e quatro** nos do grafo do Vendedor (§7.3, §7.4) — e o §7.4 fixa
vinte e um, que continuam a ser vinte e um: os outros tres sao os dois do
KAM-114 e o do KAM-037, cada um com a sua `fonte` na tabela de arestas. A frase
anterior dizia «os vinte e um nos» com vinte e tres no `NOS_DO_GRAFO` logo
abaixo; apanhado pela revisao adversarial (achado C12).

## O que e Fase 0 aqui, e o que nao e atalho

O Objectivo do bloco diz «sobre as tools especificadas na TLS (backends *fake*
ate KAM-043/046/061), com nos de guardrail, STT e handoff como pontos de ligacao
a KAM-033, KAM-036 e KAM-034». Isso decide tres coisas, e as tres estao escritas
no no que as sofre:

* o `stt` **nao transcreve**: encaminha, e sem porta de STT o veredicto e
  `ask_repeat` — a linha que o §14 escreve para «STT indisponivel»;
* o `guard_in` e o `guard_out` eram **deterministicos minimos** e deixaram de
  ser: o KAM-033 trouxe o pacote `guardas/` (as regras, o classificador barato
  so quando elas nao decidem, os contadores por contacto e a saida), e estes
  dois nos chamam-no;
* o `handoff_prepare`/`handoff_wait`/`handoff_close` delegam numa porta
  `HandoffService`, com os efeitos idempotentes por `handoff_id` do §11. A
  implementacao idempotente do lado do HND e o KAM-034.

Nenhuma das tres e um atalho: sao as fronteiras que o ticket nomeia. O que **e**
atalho leva comentario `shortcut:` com o credor.

## O `classify` decide por regras primeiro, e o modelo so se elas nao decidirem

O §15.1 escreve-o pelo nome — «Router so se as regras nao decidem» — e o §8.4
repete-o para os guardrails. Um botao `confirm:*` **nunca** passa por modelo: e
dinheiro, e a intencao esta no identificador do botao, nao no texto.

## De onde vem o texto do cliente, e o que isso deixa em divida

O contrato `agent_invocation` (§3.13) nao leva o corpo da mensagem: o AGR
recebe identificadores. O grafo le o texto da janela `messages` do estado, que e
o que o §12 manda guardar, e **quem a enche e quem invoca o grafo**. Desde o
KAM-186 o processo invoca-o (`kamba_agr/grafos.py`). A janela chegava vazia ate
a decisao 1 do fundador de 2026-11-19 (bloco do KAM-217): o texto fica numa
fonte persistida (`platform.agent_messages`), a invocacao leva o `message_id`, e
o executor poe o texto na janela pela via unica, redigido, antes do `ainvoke`.
Grava-o o painel desde o KAM-223 e o CHR, para uma mensagem `text` do WhatsApp,
desde o KAM-232. Um turno sem `message_id` (uma foto, um audio, um toque) chega
sem texto.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from kamba_core.id_estavel import id_estavel
from kamba_core.idx.pesquisa import LIMITE_DA_PAGINA, LIMITE_DO_TOTAL
from langgraph.types import interrupt

from ... import guardas
from ... import metricas as metricas_mod
from ...estado import ESTAGIO_INICIAL, ESTAGIOS, reiniciar, versao_lida
from ...concierge.maquina import DECISOES_QUE_ENVIAM, MOTIVOS
from ...concierge.maquina import draft_id as derivar_draft_id
from ...concierge.maquina import ordinal_seguinte
from ...concierge.politica import SemPolitica
from ...degradacao import MOTIVO_BREAKER, MOTIVO_DESTINO, SemDegradacao
from ...guardas import contadores as contadores_mod
from ...guardas.classificador import VEREDICTOS_DO_CLASSIFICADOR
from ...guardas.entrada import substituicao_na_janela
from ...llm.erros import ErroDeLlm
from ...orcamento.regras import referencia_do_aceito
from ...saida import PREFIXO_DE_MAIS, PREFIXO_DO_ACEITO
from ...concierge.portas import ConciergeSemServicoError
from ...handoff.portas import ConversaPausadaPelaPlataforma, HandoffIndisponivel
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO, Confirmation, ToolContext
from ...tls.erros import (
    ENTITLEMENT_DENIED,
    LIMIT_EXCEEDED,
    NOT_FOUND,
    OUT_OF_STOCK,
    PRICE_CHANGED,
    TOOL_NOT_ALLOWED,
    UPSTREAM_DOWN,
    UPSTREAM_TIMEOUT,
    VALIDATION_ERROR,
)
from ...tls.com import ENTREGA_DO_PILOTO
from ...tls.pagamento_manual import AO_CLIENTE_SEM_NUMERO
from ...validador.render import PREFIXO_DE_MIDIA, PREFIXO_DE_QUANTIDADE, sku_cabe_no_id
from ...tls.pagamento_manual import DECLARADO, JA_DECLARADO, JA_PAGO, QUAL_PEDIDO
from ...tls.vendedor import LIMITE_DA_QUERY
from ...validador.render import BlocoInvalidoError, NomeComPrecoError, Oferta, renderizar
from ...validador.veredicto import Policy, medir_validacao, validar
from .arestas import (
    ARTIGO_EM_FALTA,
    AVISOS,
    COMPRA_POR_REPETIR,
    INTENCOES,
    MOEDA_ESTRANGEIRA,
    ORCAMENTO_EM_CURSO,
    ORCAMENTO_FECHADO,
    ORCAMENTO_INDISPONIVEL,
    ORCAMENTO_PEDIDO,
    PAGAMENTO_DECLARADO,
    PAGAMENTO_JA_PAGO,
    PAGAMENTO_QUAL_PEDIDO,
    PEDIDO_NAO_ENCONTRADO,
    PERGUNTAS_DO_IDX,
    PESQUISA_EXPIRADA,
    QUANTIDADE_ACIMA_DO_MAXIMO,
    QUANTIDADE_EM_FALTA,
    RECUSAS,
    REFERENCIA_EM_FALTA,
    STALE_CONFIRMATION,
    TERMO_AMBIGUO,
    TERMO_DESCONHECIDO,
    VERSAO_DO_GRAFO,
)
from .quantidade import (
    PALAVRAS_DE_QUANTIDADE,
    SEM_QUANTIDADE,
    Leitura,
    UNIDADES_DE_VENDA,
    comeca_por_quantidade,
    ler_quantidade,
    nucleo_do_nome,
    palavras_soltas,
)

# --------------------------------------------------------------------- tectos

#: O limiar do IDX abaixo do qual o `retrieve` vai a `unknown_reply` (§7.3 linha
#: 18). **Parametro, e o §7.3 chama-lhe isso** — «limiar de IDX, parametro».
#:
#: **E o limiar do duplo**, e nao o do indice real: compara com o `score` do
#: `search_catalog` de `fakes.py` (a fraccao da designacao coberta). O do indice
#: e o `LIMIAR_DO_RRF` de `tls/idx.py` (KAM-061), contra o RRF normalizado pelo
#: seu maximo teorico, e o `__main__` passa-o ao grafo junto com o executor —
#: cada pontuador com o seu limiar, e um dono por par. **A calibracao do par real
#: e do KAM-064**, com o *dataset*: o KAM-061 ligou-o e deixou o valor como
#: *proposta*, porque um limiar escolhido sem dados era um numero inventado.
LIMIAR_IDX: Final = 0.5

#: O `guard.origem` de um turno com o modelo negado por destino (KAM-364): segue
#: pelas regras, como sem a flag, e o `classify` nao volta ao modelo.
ORIGEM_SEM_DESTINO: Final = "sem_destino"

#: A validade de um carrinho, em segundos. **30 min, *proposta*** — o criterio 4
#: do bloco escreve «TTL do carrinho *proposta*: 30 min, a calibrar».
TTL_DO_CARRINHO_S: Final = 1_800

#: O `seq` do unico envio de um turno. Zero, e **nao e atalho**: o §15.1 fixa
#: «uma so mensagem por turno» e o §3.24 do dicionario diz que o `seq` conta
#: dentro do turno e reinicia em cada volta. Um segundo envio no mesmo turno
#: precisa de um campo de estado e de uma emenda — esta dito na emenda 1.40.
SEQ_DO_ENVIO: Final = 0

#: Quantas vezes se repete uma tool depois de um `UPSTREAM_*`. Um, como o §6.5
#: manda («1 retry com *backoff*; depois `handoff_prepare`»). O *backoff* nao
#: esta aqui: o tecto de tempo e da camada (§6.1 passo 7), e dormir dentro de um
#: no punha o turno a gastar o orcamento de latencia do §15.1 a espera.
REPETICOES_DE_UPSTREAM: Final = 1

#: As tools que este grafo pode chamar. E a lista fechada do
#: `registry/vendedor.yaml`, e o passo 1 do `invoke` recusa qualquer outra.
TOOLS_DO_VENDEDOR: Final = (
    "search_catalog",
    "get_price_stock",
    "propose_cart",
    "criar_pedido",
    "get_order_status",
    "get_store_info",
    "request_quote",
    "declarar_pagamento",
)

# ------------------------------------------------------------ textos estaticos
#
# **Nenhum leva digitos**, e nao e estilo: os quatro saem pelas arestas da linha
# 34, que passam ao lado do `validate`. Um numero aqui era um numero sem *fact*
# a chegar ao cliente por um caminho que o validador nao ve. Ha ensaio que o
# mede sobre todos os textos deste modulo.

MSG_NAO_ENTENDI: Final = (
    "Não encontrei nada no catálogo da loja para o que pediu. Pode dizer de "
    "outra maneira, ou falar com um colega da loja."
)
MSG_REPETIR: Final = (
    "Não consegui ouvir a nota de voz. Pode escrever a sua mensagem?"
)
#: KAM-341 (defeito 5): a resposta ao «Cancelar», que saia com o texto de fora
#: de ambito. Nao diz «cancelei a encomenda»: o botao larga o carrinho, e nao
#: ha encomenda nenhuma a cancelar.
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
    "Prefere falar com um colega?"
)
#: KAM-333 (criterio 5): ja nao sai pelo `send` daqui. Vai ao HND no pedido da
#: passagem (`mensagem`), e e o anfitriao que a envia depois de a aceitar.
MSG_HUMANO_A_CAMINHO: Final = (
    "Vou passar a conversa a um colega da loja. Ele responde-lhe aqui."
)
MSG_DEGRADADO: Final = (
    "Não consigo passar a conversa a um colega agora. A loja responde-lhe aqui "
    "assim que puder."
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
    "O seu pedido ficou registado. A loja confirma o pagamento e avisa-o aqui."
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
    "passo_seguinte": "Quer encomendar? Escreva «quero» e o número de unidades.",
    # KAM-356: um «ver mais» de uma pesquisa antiga (expirada ou ja substituida),
    # aprovado pelo fundador a 2026-12-21 («Aprovo o texto»).
    # Nao reabre a pagina antiga — pede uma pesquisa nova.
    "pesquisa_expirou": "Essa lista de produtos já expirou. Diga-me outra vez o que procura.",
}

#: KAM-426. Aprovados pelo fundador a 2026-12-22, registados em `canon/textos-ao-cliente.yaml`.
TEXTOS_DA_ENCOMENDA: Final = {
    # Nao se percebeu quantas unidades. A resposta pode ser so o numero.
    "quantas_unidades": "Quantas unidades quer deste artigo? Escreva o número.",
    # A referencia dada nao e de um pedido deste contacto. A mesma frase para um que nao
    # existe e para um que e de outra pessoa (§6.2).
    "pedido_nao_encontrado": (
        "Não encontrei nenhum pedido seu com essa referência. Confirme o número e "
        "envie-o outra vez."
    ),
    # Mais do que o `QUANTIDADE_MAXIMA` do carrinho. Sem o numero: o tecto e *proposta*.
    "acima_do_maximo": (
        "São mais unidades do que consigo registar por aqui. Escreva um número menor, "
        "ou fale com a loja."
    ),
    # O cliente falou de um pagamento ou de um pedido e, no mesmo instante, de uma compra.
    "compra_por_repetir": (
        "Para a compra, escreva-me outra vez o que quer. Trato de um assunto de cada vez."
    ),
}

#: Um digito, para as guardas que precisam de saber se um texto leva numeros.
_DIGITO: Final = re.compile(r"\d")

#: O que o `compose` diz por cada aviso. **Uma entrada por valor do dominio
#: fechado**, e ha ensaio que o prova: um aviso sem frase era um aviso que o
#: cliente nunca via, e o §6.5 manda explicar.
FRASE_DO_AVISO: Final = {
    NOT_FOUND: "Não encontrei esse artigo no catálogo da loja.",
    OUT_OF_STOCK: "Não há unidades suficientes desse artigo neste momento.",
    # KAM-290. Estas duas sao as frases **sem** o carrinho: o turno nao o mostra,
    # e a frase nao o promete. Com ele, sai a do `FRASE_COM_O_CARRINHO`.
    PRICE_CHANGED: "O preço mudou desde que lhe mostrei este artigo.",
    LIMIT_EXCEEDED: "Este pedido passa o limite da loja. Um colega pode ajudar.",
    VALIDATION_ERROR: "Não consegui tratar esse pedido como estava escrito.",
    UPSTREAM_TIMEOUT: "O sistema da loja demorou a responder.",
    UPSTREAM_DOWN: "O sistema da loja não responde neste momento.",
    STALE_CONFIRMATION: (
        "Essa confirmação já não está válida. Se ainda quiser comprar, diga-me o "
        "que procura."
    ),
    REFERENCIA_EM_FALTA: (
        "Diga-me a referência do pedido e eu consulto-o."
    ),
    ARTIGO_EM_FALTA: TEXTOS_DA_JORNADA["qual_artigo"],
    QUANTIDADE_EM_FALTA: TEXTOS_DA_ENCOMENDA["quantas_unidades"],
    QUANTIDADE_ACIMA_DO_MAXIMO: TEXTOS_DA_ENCOMENDA["acima_do_maximo"],
    PEDIDO_NAO_ENCONTRADO: TEXTOS_DA_ENCOMENDA["pedido_nao_encontrado"],
    COMPRA_POR_REPETIR: TEXTOS_DA_ENCOMENDA["compra_por_repetir"],
    # KAM-356: o «ver mais» velho. Nasce no `retrieve`, mostra-se no `unknown_reply`.
    PESQUISA_EXPIRADA: TEXTOS_DA_JORNADA["pesquisa_expirou"],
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
        "Pode dizer de outra maneira, ou falar com um colega da loja?"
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
    PAGAMENTO_QUAL_PEDIDO: (
        "Tem mais de um pedido à espera de pagamento. Diga-me a referência do "
        "pedido que pagou."
    ),
    # Emenda de 17-12 ao KAM-318: aprovado pelo fundador, «Sim, aprovo o texto».
    PAGAMENTO_JA_PAGO: "Esse pedido já está pago.",
}

#: KAM-290. A frase do aviso quando o **mesmo** turno mostra o carrinho que esta
#: a espera, com o total (um *fact* deste turno, revalidado no COM) e o botao
#: dele. E o `compose` que escolhe, pelo que mostra, e nao o no que escreveu o
#: aviso: uma frase que promete o carrinho num turno que nao o mostra era o
#: defeito que este ticket fecha.
FRASE_COM_O_CARRINHO: Final = {
    PRICE_CHANGED: (
        "O preço mudou desde que lhe mostrei. Este é o valor novo, e pode "
        "confirmá-lo no botão."
    ),
    STALE_CONFIRMATION: (
        "Essa confirmação já não está válida. Este é o carrinho que está à espera "
        "da sua confirmação."
    ),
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
    "cancelada": "O seu pedido foi cancelado.",
}

#: Os botoes do turno de confirmacao (§7.3, fluxo de dois turnos).
BOTAO_CONFIRMAR: Final = "confirm:{cart_id}"
BOTAO_CANCELAR: Final = "cancelar"
BOTAO_HUMANO: Final = "falar_com_humano"

# ------------------------------------------------------------------ guardrails
#
# **Os padroes sairam daqui para o `guardas/` (KAM-033)**, com a versao SemVer e
# a impressao que a bateria cobra. O que fica neste modulo sao os nos que os
# usam e as duas funcoes publicas que a bateria do KAM-031 ja media pelo nome.

# -------------------------------------------------------------------- portas


class PortaDeStt(Protocol):
    """O que o `stt` precisa do fornecedor (§10). A implementacao e o KAM-036."""

    def transcrever(self, estado: Mapping[str, Any]) -> dict[str, Any]: ...


class PortaDeHandoff(Protocol):
    """O `HandoffService` do §11. A implementacao idempotente e o KAM-034.

    **Cinco campos, e nao o estado.** A primeira versao passava o `estado`
    inteiro, e a revisao adversarial mediu o que isso levava consigo (achado
    11): a janela `messages` atravessava para o HND com o texto do cliente
    dentro — um canario plantado numa mensagem chegou intacto ao espiao da
    porta. O `open_handoff` do §11 recebe `handoff_id`, `tenant_id`,
    `contact_id`, `conversation_id`, `motivo` e `resumo`, e a *docstring* do
    `_resumo` ja dizia porque: «copiar a mensagem para aqui era passar texto do
    cliente por um campo que o §6.4 nao cobre». O resumo cumpria-o; a chamada
    nao.
    """

    def abrir(
        self,
        *,
        handoff_id: str,
        tenant_id: str,
        contact_id: str,
        conversation_id: str,
        motivo: str,
        resumo: str,
        mensagem: str = "",
    ) -> str: ...


class PortaDeSaida(Protocol):
    """O Outbound (`01` §8). O unico caminho para o cliente e o no `send`.

    **`async` desde o KAM-227**: a porta ligada vai a base, e um no que a
    chamasse sem `await` corria essa ida na *event loop* e parava os outros
    turnos do processo enquanto a base respondesse.
    """

    async def enfileirar(
        self,
        estado: Mapping[str, Any],
        texto: str,
        *,
        chave: str,
        botoes: Sequence[str] = (),
        media: str | None = None,
        lista: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        """`media`, quando vem, e a chave do STO da arte do social (KAM-246).

        `lista`, quando vem, sao as linhas `{id, titulo, descricao}` da lista
        seleccionavel que o *renderer* montou (KAM-375).

        So os passa quem os tem: o `send` nao os poe quando o rascunho nao os
        traz, e uma porta mais antiga continua a servir os outros turnos.
        """
        ...


# A `HandoffIndisponivel` **mudou de casa e nao de nome** (KAM-034): esta
# definida em `kamba_agr/handoff/portas.py` e importada acima, pelo que
# `nos.HandoffIndisponivel` continua a ser o mesmo objecto para quem a importe
# daqui. A razao esta na *docstring* daquele modulo, em duas linhas: quem a
# **levanta** passou a ser o `ServicoDeHandoff`, que e partilhado pelas duas
# verticais (§5.4), e um `except` so apanha a excepcao se for a **mesma** classe
# — duas com o mesmo nome, uma por vertical, davam um `except` que cala uma
# delas. O `Protocol` `PortaDeHandoff` ficou aqui: uma implementacao nao precisa
# de o importar para o satisfazer, porque a tipagem e estrutural.


def _sem_loja(_estado: Mapping[str, Any]) -> str | None:
    """A porta `loja` por omissao: sem leitor ligado, nao ha nome (KAM-235).

    A apresentacao cai entao para o `loja` da persona e, sem ele, para a frase
    sem nome — que identifica o assistente e nao a loja, e o teste ponta a ponta
    da `sem_resposta`. E o lado seguro: nenhuma loja se activa sem se nomear.
    """
    return None


def _admite_sempre(_estado: Mapping[str, Any]) -> str | None:
    """A porta de admissao por omissao: o turno corre.

    **Nao e um `True` optimista — e a leitura de onde as tres condicoes da linha
    4 vivem hoje**, e as tres vivem fora do grafo:

    * o `turn_id` repetido e filtrado no GWY pelo `wamid` (§6.3 ponto i);
    * o ritmo e o `aceita_o_ligacao`... o `aceita_o_ritmo` do `admissao.py`
      (KAM-025), que corre em `api_interna.py` **antes** da tranca e antes do
      grafo — e que **registra a chegada**, pelo que chama-lo outra vez aqui
      gastava duas vagas das vinte por minuto e cortava o tecto a metade;
    * o contacto bloqueado vive em `contacts`, que este ticket nao le.

    Por isso o grafo e a **segunda** barreira e nao a primeira, e a porta e
    injectavel: o ensaio do criterio 7 passa uma que recusa, e mede que o turno
    acaba em `END` sem envio. **Esta e a omissao de quem compila o grafo sem o
    processo** — as baterias. O processo liga a `kamba_agr.grafos.admitir`
    (KAM-186), que le `contacts` e o `turn_id` do *checkpoint* antes do turno.
    """
    return None


@dataclass(frozen=True, slots=True)
class Dependencias:
    """O `Deps` do §7.4: as portas e os parametros de um grafo do Vendedor."""

    tools: Any
    saida: PortaDeSaida
    #: A persona do `registry/vendedor.yaml` (§5.1). O `apresentacao` e o que
    #: cumpre a identidade do §8.4 na primeira mensagem da conversa.
    persona: Mapping[str, str] = field(default_factory=dict)
    stt: PortaDeStt | None = None
    hnd: PortaDeHandoff | None = None
    #: O `kamba-router` do §15.1, chamado **so** se as regras nao decidirem.
    classificador: Callable[[str], str] | None = None
    #: KAM-033. O `kamba-router` como classificador **de guarda** (§8.4), so
    #: quando as regras de entrada nao decidem: `guardas.ClassificadorDeGuarda`.
    #: `None` enquanto ninguem o liga, e nesse caso o indeciso segue como `ok`
    #: para o `classify` — que e o comportamento do KAM-031.
    classificador_de_guarda: Callable[[str, Mapping[str, Any]], str | None] | None = None
    #: KAM-033, criterio 5. A `PortaDeModos` do KAM-034, para pausar a conversa
    #: ao N-esimo abuso. O credor da ligacao em producao e o KAM-018 (ver a
    #: *docstring* da porta).
    modos: Any | None = None
    #: KAM-033, criterio 6. Os dominios que uma resposta pode citar (a loja, o
    #: facilitador). Vazio por omissao, que e o certo: hoje nenhum bloco do
    #: §9.1 leva um URL, e o primeiro que levar traz o dominio com ele.
    dominios_permitidos: Sequence[str] = ()
    metricas: Any | None = None
    admitir: Callable[[Mapping[str, Any]], str | None] = _admite_sempre
    #: Segundos desde a epoca. `time.time` e nao `monotonic`: o `expira_at` de um
    #: carrinho atravessa turnos e processos, e um relogio monotono nao e
    #: comparavel entre dois.
    relogio: Callable[[], float] = None  # type: ignore[assignment]
    limiar_idx: float = LIMIAR_IDX
    ttl_do_carrinho_s: int = TTL_DO_CARRINHO_S
    tools_permitidas: Sequence[str] = TOOLS_DO_VENDEDOR
    checkpointer: Any | None = None
    #: KAM-114. A politica `concierge` deste *tenant*. Por omissao a
    #: `SemPolitica`, que responde `False` sempre: sem leitor ligado nao ha
    #: *tenant* nenhum no Piloto concierge, e o grafo comporta-se como o
    #: KAM-031 o entregou. **Nao e `None` por omissao** de proposito — um
    #: `if deps.concierge is not None` espalhado pelos nos era a porta por onde
    #: um `None` desligava a barreira em silencio.
    concierge: Any = field(default_factory=SemPolitica)
    #: KAM-114. O `ServicoDeRascunho`: grava a linha e publica no HND. `None`
    #: enquanto ninguem o liga, e nesse caso o `draft_prepare` trata o rascunho
    #: como nao publicado — o que **nao** deixa sair mensagem nenhuma, porque a
    #: decisao continua a faltar.
    rascunho: Any | None = None
    #: KAM-037. O `DetectorDeDegradacao`. Por omissao a `SemDegradacao`, que
    #: responde «nao degrada» sempre: sem detector ligado nao ha sinal nenhum e o
    #: grafo comporta-se como o KAM-031 e o KAM-114 o entregaram.
    #:
    #: **Nao e `None` por omissao**, pela razao do `concierge`: um
    #: `if deps.degradacao is not None` espalhado pelos nos era a porta por onde
    #: um `None` tirava o turno do modo degradado em silencio — e aqui o lado
    #: errado de errar e **nao** degradar, porque e um cliente sem resposta.
    degradacao: Any = field(default_factory=SemDegradacao)
    #: KAM-211. O portao das accoes sensiveis do dono: a `PortaDeConfirmacao`
    #: de `kamba_agr/dono/accoes.py`, que so o no `confirm` do grafo do dono
    #: chama. `None` enquanto ninguem a liga, e nesse caso **nada se confirma**
    #: — que e o lado seguro: uma accao sensivel por confirmar nao executa.
    accoes_do_dono: Any | None = None
    #: KAM-123. O envio de uma proposta de orcamento depois de o botao dar
    #: `confirmada`: a `PortaDeOrcamento` de `kamba_agr/orcamento/porta.py`, que
    #: so o no `confirm` do grafo do dono chama. `None` e **nada se envia**, e o
    #: dono e avisado — o lado seguro, pela razao do `accoes_do_dono`.
    orcamentos: Any | None = None
    #: KAM-235. O `tenants.nome` do turno, para a apresentacao: o
    #: `grafos.loja_do_turno`, lido na resolucao do turno. Por omissao
    #: `_sem_loja`, e a frase cai para o `loja` da persona ou «desta loja».
    loja: Callable[[Mapping[str, Any]], str | None] = _sem_loja
    #: KAM-318. A confirmacao do pagamento manual pelo valor que o dono escreve:
    #: a `PortaDePagamentoManual` de `kamba_agr/tls/pagamento_manual.py`, que so o
    #: no `confirm` do grafo do dono chama. `None` e **nada se confirma**, e a
    #: mensagem segue o fluxo de sempre — o lado seguro, pela razao do
    #: `accoes_do_dono`.
    pagamentos_manuais: Any | None = None
    #: KAM-358. A flag `KAMBA_JORNADA_DO_VENDEDOR`: a saudacao, o ultimo artigo
    #: oferecido e o passo seguinte. Desligada por omissao — os textos sao
    #: proposta ao fundador.
    jornada: bool = False
    #: KAM-356. A flag `KAMBA_PAGINACAO_DO_VENDEDOR`: a pagina de cinco, o
    #: botao «ver mais» e o `PESQUISA_EXPIRADA`. So vale com a `jornada`, e
    #: desligada por omissao: liga-se depois da latencia medida no k3s
    #: (KAM-193, p95 <= 300 ms) e dos textos aprovados pelo fundador.
    paginacao: bool = False
    #: KAM-361. A flag `KAMBA_PAGAMENTO_DEPOIS_DO_REGISTO`: o pedido registado de
    #: uma cobranca manual anuncia as instrucoes (`TEXTOS_DO_REGISTO`). Desligada
    #: por omissao; `prod` espera pela medicao em `staging`.
    pagamento_depois_do_registo: bool = False
    #: A flag `KAMBA_PAGUEI_ESCOLHE_O_PEDIDO` (emenda ao KAM-318, conversa de
    #: `staging` de 2026-12-16): o «paguei» escolhe a unica cobranca `emitida`, e
    #: depois de um «qual pedido?» a resposta so com a referencia declara-o
    #: (`state.pedido_por_escolher`). Desligada por omissao.
    paguei_escolhe_o_pedido: bool = False

    def __post_init__(self) -> None:
        if self.relogio is None:
            import time

            object.__setattr__(self, "relogio", time.time)


# ------------------------------------------------------------------ utilitarios


def _texto_do_cliente(estado: Mapping[str, Any]) -> str:
    """O texto da ultima mensagem do cliente, da janela `messages`.

    Le tanto o `dict` `{"role": …, "content": …}` como um objecto de mensagem do
    LangChain, porque o redutor `add_messages` converte o primeiro no segundo e
    um no que corra **antes** do redutor ve o primeiro.
    """
    for mensagem in reversed(list(estado.get("messages") or ())):
        papel = (
            mensagem.get("role")
            if isinstance(mensagem, Mapping)
            else getattr(mensagem, "type", None)
        )
        if papel in ("user", "human"):
            conteudo = (
                mensagem.get("content")
                if isinstance(mensagem, Mapping)
                else getattr(mensagem, "content", "")
            )
            return conteudo if isinstance(conteudo, str) else ""
    return ""


def _texto_do_turno(estado: Mapping[str, Any]) -> str:
    """O texto do cliente **deste** turno: vazio num turno de botao.

    KAM-341 (defeito 2, CONFIRMADO no *checkpoint* de staging): num toque a
    janela nao traz mensagem nova (so uma `text` traz `message_id`, KAM-232), e
    o `_texto_do_cliente` devolvia a ultima frase guardada — a de ontem. As
    regras davam `comprar` e o `cart_build` mostrava um carrinho antigo. O
    Dono ja estava protegido (o `_botao_do_turno` dele, achado 2 do KAM-211).
    """
    if estado.get("input_kind") == "interactive":
        return ""
    return _texto_a_tratar(estado)


def _mensagens_deste_turno(estado: Mapping[str, Any]) -> list[str]:
    """Os textos do cliente que **este** turno junta, por ordem (KAM-426).

    Mensagens a menos de 1,5 s umas das outras correm num turno so (KAM-025), e ate aqui
    so a ultima decidia: «quero a camisa azul» e «duas» davam um turno sobre «duas». Sem
    os ids (um estado que nao veio do `turno.py`), a ultima.
    """
    ids = set(estado.get("mensagens_do_turno") or ())
    textos: list[str] = []
    for mensagem in estado.get("messages") or ():
        e_mapa = isinstance(mensagem, Mapping)
        quem = mensagem.get("id") if e_mapa else getattr(mensagem, "id", None)
        conteudo = mensagem.get("content") if e_mapa else getattr(mensagem, "content", "")
        if quem in ids and isinstance(conteudo, str) and conteudo.strip():
            textos.append(conteudo)
    return textos or [_texto_do_cliente(estado)]


#: O que, depois de um «cancelar» no mesmo lote, e um pedido novo. Sem o `encomenda` nem
#: o `pagamento_estado`: «cancela» e «a minha encomenda» sao um cancelamento em duas partes.
#: Um «ja paguei» e um numero de pedido contam (`_fala_de_um_pedido`).
_RECOMECA: Final = ("humano", "info_loja", "comprar", "preco_stock", "produto")


def _fala_de_um_pedido(texto: str) -> bool:
    """Se a mensagem declara um pagamento ou traz o numero de um pedido."""
    return declarou_pagamento(texto) or numero_do_pedido(texto) is not None


def _separar_o_pedido_da_compra(textos: list[str]) -> tuple[bool, list[str]]:
    """Num lote com um pagamento (ou um pedido por consultar) e uma compra, o primeiro.

    Um turno trata um assunto, e o dinheiro ja pago vem primeiro. A compra nao se perde
    calada: o `order_status` diz para a repetir (`COMPRA_POR_REPETIR`).
    """
    if len(textos) < 2:
        return False, textos
    pedidos = [t for t in textos if _fala_de_um_pedido(t)]
    resto = "\n".join(t for t in textos if not _fala_de_um_pedido(t))
    if pedidos and (intencao_por_regras(resto) == "comprar" or compra_pela_quantidade(resto)):
        return True, pedidos
    return False, textos


def _separar_o_cancelamento(estado: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Se o lote largou o carrinho **e pediu outra coisa a seguir**, e o que ficou por tratar.

    «cancela» e «quero 2 da azul», no mesmo lote: responder so ao «cancela» deixava a compra
    sem resposta (I1), e tratar so a compra deixava o carrinho antigo. Vale o ultimo
    cancelamento, e um pedido so conta se vier **depois** dele.
    """
    textos = _mensagens_deste_turno(estado)
    for i in range(len(textos) - 1, -1, -1):
        if pediu_cancelamento(textos[i]):
            resto = textos[i + 1 :]
            junto = "\n".join(resto)
            if resto and (
                intencao_por_regras(junto) in _RECOMECA
                or compra_pela_quantidade(junto)
                or any(_fala_de_um_pedido(t) for t in resto)
            ):
                return True, resto
            break
    return False, textos


def _texto_a_tratar(estado: Mapping[str, Any]) -> str:
    """O que o turno tem para tratar, uma mensagem por linha (KAM-426).

    Num toque nao ha mensagem nova, e e a ultima frase guardada, como o
    `_texto_do_cliente`: quem nao a quer pergunta ao `_texto_do_turno`.
    """
    return "\n".join(_separar_o_pedido_da_compra(_separar_o_cancelamento(estado)[1])[1])


#: As frases que **oferecem** um colega, e que por isso levam o botao
#: `falar_com_humano` (KAM-341, defeito 1; §9.2 e C8). «Passar a conversa a um
#: colega» nao casa de proposito: e o anuncio de uma passagem, nao uma oferta.
_OFERECE_COLEGA: Final = re.compile(
    r"(?:falar com|passar a) um colega|colega pode ajudar", re.IGNORECASE
)


def oferece_um_colega(texto: str) -> bool:
    """Se o texto oferece ao cliente um colega da loja."""
    return bool(_OFERECE_COLEGA.search(texto))


#: O «sim» a oferta de um colega. **So a mensagem inteira**, e so depois de uma
#: resposta nossa que o ofereceu **numa pergunta**: e isso que nao reabre o
#: achado 13 — «quero comprar uma camisa para o meu colega» nao e uma resposta
#: curta a uma oferta —, e que impede um «ok» ao `MSG_NAO_ENTENDI`, que nao
#: pergunta nada, de abrir uma passagem (achado 3 da revisao do KAM-341).
_SIM_A_OFERTA: Final = re.compile(
    r"^\W*(?:sim|pode ser|claro|ok|quero|(?:um |o )?colega|sim,? (?:por favor|quero|pode ser|(?:um |o )?colega))\W*$"
)


_CORTESIA: Final = re.compile(r"^\W*(?:por favor|pfv|se faz favor|(?:muito )?obrigad[oa])?\W*$")


def _ultima_resposta(estado: Mapping[str, Any]) -> str:
    """O texto da ultima resposta do assistente na janela, ou vazio."""
    for mensagem in reversed(list(estado.get("messages") or ())):
        papel = (
            mensagem.get("role")
            if isinstance(mensagem, Mapping)
            else getattr(mensagem, "type", None)
        )
        if papel in ("assistant", "ai"):
            conteudo = (
                mensagem.get("content")
                if isinstance(mensagem, Mapping)
                else getattr(mensagem, "content", "")
            )
            return conteudo if isinstance(conteudo, str) else ""
    return ""


def aceitou_o_colega(estado: Mapping[str, Any], texto: str) -> bool:
    """Se o cliente respondeu «sim» (ou «colega») a uma oferta nossa de colega."""
    from ...validador.normalizacao import sem_acento

    oferta = _ultima_resposta(estado).rstrip()
    return (
        # Por mensagem (KAM-426): «sim» e «por favor» chegam no mesmo lote. O resto tem de
        # ser cortesia: «sim» e «quero comprar 2 camisas» e uma compra.
        any(_SIM_A_OFERTA.search(sem_acento(linha.lower())) for linha in texto.split("\n"))
        and all(
            _SIM_A_OFERTA.search(sem_acento(linha.lower()))
            or e_saudacao(linha)
            or _CORTESIA.match(sem_acento(linha.lower()))
            for linha in texto.split("\n")
        )
        and oferece_um_colega(oferta)
        and oferta.endswith("?")
    )


def textos_do_turno(estado: Mapping[str, Any]) -> str:
    """O texto de **todas** as mensagens do cliente deste turno, juntas.

    As que vem depois da ultima resposta do assistente. A guarda le-as todas e nao
    so a ultima, e a revisao adversarial disse porque (achado 16): com uma janela
    cheia por um lote coalescido, «4111 1111 1111 1111» seguido de «obrigado» era
    julgado pelo «obrigado».
    """
    textos: list[str] = []
    for mensagem in reversed(list(estado.get("messages") or ())):
        papel = (
            mensagem.get("role")
            if isinstance(mensagem, Mapping)
            else getattr(mensagem, "type", None)
        )
        if papel in ("assistant", "ai"):
            break
        if papel in ("user", "human"):
            conteudo = (
                mensagem.get("content")
                if isinstance(mensagem, Mapping)
                else getattr(mensagem, "content", "")
            )
            if isinstance(conteudo, str):
                textos.append(conteudo)
    return "\n".join(reversed(textos))


def _botao_do_turno(estado: Mapping[str, Any]) -> str:
    """O identificador do botao tocado, quando a entrada e interactiva.

    **Primeiro o `botao` da invocacao** (`agent_invocation.botao`, KAM-211), que
    e o que o processo enche: num toque a janela `messages` nasce vazia (so uma
    `text` traz `message_id`, KAM-232), e sem esta leitura nenhum botao do Vendedor — o
    «Pedir orcamento» e o «Aceito» do KAM-220, e o `confirm:{cart_id}` — chegava
    ao grafo no processo. **Depois a janela**, que e como as baterias o poem.
    """
    if estado.get("input_kind") != "interactive":
        return ""
    botao = estado.get("botao")
    if isinstance(botao, str) and botao.strip():
        return botao.strip()
    return _texto_do_cliente(estado).strip()


def contexto_de_tool(estado: Mapping[str, Any]) -> ToolContext:
    """O `ToolContext` do turno (§6.1).

    O `run_id` e derivado do `thread_id` e do `turn_id` e **nao** e aleatorio: a
    `tool_audit` e append-only e duas linhas do mesmo turno tem de se poder
    juntar, inclusive quando o turno se repete a partir do checkpoint. Um
    `uuid4()` por execucao dava duas identidades ao mesmo turno.
    """
    cru = f"{estado['thread_id']}:{estado['turn_id']}".encode()
    # **Pelo `de_estado` e nao pelo construtor.** A *docstring* dele chama-lhe «o
    # unico caminho para dentro», e a razao e o `normalizar_tenant`: construido a
    # mao, um `tenant_id` em maiusculas dava um `ToolContext` valido que abria
    # uma transaccao a rebentar no `::uuid` — ou, pior, um que a RLS nao casava.
    return ToolContext.de_estado(
        dict(estado),
        run_id=hashlib.sha256(cru).hexdigest()[:32],
        graph_version=VERSAO_DO_GRAFO,
    )


def chave_do_turno(estado: Mapping[str, Any]) -> str:
    """`idempotency_key = turn_id:seq` (§3.24 do dicionario, criterio 4 do KAM-025)."""
    from ...contexto import chave_de_envio

    return chave_de_envio(estado["turn_id"], SEQ_DO_ENVIO)


def _avisos_com(estado: Mapping[str, Any], *codigos: str) -> tuple[str, ...]:
    """Junta avisos aos que ja estao no estado, sem repetir e sem inventar.

    Um codigo fora do dominio fechado **levanta**: era a forma de uma cadeia
    livre chegar ao `compose`, que decide por valor conhecido.
    """
    fora = [c for c in codigos if c not in AVISOS]
    if fora:
        raise ValueError(f"{fora} nao sao avisos do dominio fechado: {list(AVISOS)}")
    juntos = list(estado.get("avisos") or ())
    for codigo in codigos:
        if codigo not in juntos:
            juntos.append(codigo)
    return tuple(juntos)


def _ofertas_de(estado: Mapping[str, Any]) -> tuple[Oferta, ...]:
    """As ofertas do estado como objectos `Oferta` do KAM-032."""
    convertidas = []
    for crua in estado.get("ofertas") or ():
        if isinstance(crua, Oferta):
            convertidas.append(crua)
        else:
            convertidas.append(
                Oferta(
                    sku=crua["sku"],
                    nome=crua["nome"],
                    preco_tipo=crua["preco_tipo"],
                    media_ref=crua.get("media_ref"),
                )
            )
    return tuple(convertidas)


async def _com_retry(chamar: Callable[[], Any]) -> Any:
    """Uma tool, com **um** retry se o erro for `UPSTREAM_*` (§6.5).

    Nao repete nada que nao seja `UPSTREAM_*`: um `OUT_OF_STOCK` repetido da o
    mesmo, um `ENTITLEMENT_DENIED` repetido e uma segunda tentativa de
    atravessar fronteira — e o §6.5 diz **nunca** repetir uma violacao.
    """
    resultado = await chamar()
    for _ in range(REPETICOES_DE_UPSTREAM):
        if resultado.ok or resultado.error is None:
            return resultado
        if resultado.error.codigo not in (UPSTREAM_TIMEOUT, UPSTREAM_DOWN):
            return resultado
        resultado = await chamar()
    return resultado


# ------------------------------------------------------------ motivos e avisos

#: Os motivos de *handoff*. Os tres primeiros sao os `handoff_triggers` do
#: `registry/vendedor.yaml`; os dois ultimos vem das linhas do §14 («validador
#: falha 2x» e «COM/PAY/IDX indisponivel»), que mandam ao *handoff* sem serem
#: gatilho de guardrail. Lista fechada: e o que o §11 poe no `interrupt` e o que
#: um humano le para saber porque foi chamado.
MOTIVO_PEDIDO: Final = "pedido_humano"
MOTIVO_RECLAMACAO: Final = "reclamacao_grave"
MOTIVO_SENSIVEL: Final = "saude"
MOTIVO_CITACAO: Final = "citacao"
MOTIVO_UPSTREAM: Final = "upstream"
#: KAM-033, criterio 5: a terceira tentativa de injeccao na hora. **E motivo de
#: guardrail e nao `handoff_trigger` da vertical**: vale nas duas, porque o
#: `guard_in` e partilhado (ADR-012).
MOTIVO_INJECCAO: Final = "injeccao_repetida"
#: KAM-220: o «aceito» de uma proposta enviada e dentro da validade. **Nao cria
#: pedido nenhum** (criterio 9 do KAM-123): e o dono quem fecha a venda, e a
#: conversa vai-lhe com a referencia `ORC-…` no resumo (KAM-034).
MOTIVO_ORCAMENTO_ACEITE: Final = "orcamento_aceite"
MOTIVOS_DE_HANDOFF: Final = (
    MOTIVO_PEDIDO,
    MOTIVO_RECLAMACAO,
    MOTIVO_SENSIVEL,
    MOTIVO_CITACAO,
    MOTIVO_UPSTREAM,
    MOTIVO_INJECCAO,
    MOTIVO_ORCAMENTO_ACEITE,
)

#: O motivo com que o `guard_in` pausa a conversa ao N-esimo abuso (criterio 5).
#: Vai a `PortaDeModos.pausar`, como o `MOTIVO_DA_PAUSA` do `handoff/servico.py`.
MOTIVO_DA_PAUSA_POR_ABUSO: Final = "abuso"

#: O aviso que corresponde a cada codigo de erro do §6.5. Os que nao estao aqui
#: — as tres violacoes — **nao** viram aviso: o §6.5 manda bloquear e alertar, e
#: explicar ao cliente que o `tenant_id` nao bateu era dizer-lhe que a fronteira
#: existe e onde ela esta.
_AVISO_DO_CODIGO: Final = {
    NOT_FOUND: NOT_FOUND,
    OUT_OF_STOCK: OUT_OF_STOCK,
    PRICE_CHANGED: PRICE_CHANGED,
    LIMIT_EXCEEDED: LIMIT_EXCEEDED,
    VALIDATION_ERROR: VALIDATION_ERROR,
    UPSTREAM_TIMEOUT: UPSTREAM_TIMEOUT,
    UPSTREAM_DOWN: UPSTREAM_DOWN,
}


def _aviso_do_erro(resultado: Any) -> str:
    """O aviso que o `compose` recebe por um `ToolResult` que falhou.

    Uma **violacao** (`ENTITLEMENT_DENIED`, `TOOL_NOT_ALLOWED`,
    `TENANT_MISMATCH`) nao tem aviso proprio: cai em `VALIDATION_ERROR`, que diz
    ao cliente que o pedido nao se pode tratar e nao lhe diz mais nada. E
    deliberado — o §6.5 manda bloquear e levantar alerta de seguranca, e uma
    mensagem especifica era um oraculo sobre a fronteira.
    """
    codigo = getattr(resultado.error, "codigo", "") if resultado.error else ""
    return _AVISO_DO_CODIGO.get(codigo, VALIDATION_ERROR)


def _oferta_crua(dados: Mapping[str, Any]) -> dict[str, str]:
    """Uma oferta como vai para o estado: tres campos, e a imagem quando a ha.

    **Nao leva `score` nem descricao.** O `score` e do `retrieve` e nao diz
    respeito ao cliente; a descricao e texto da PME, e o criterio 5 do KAM-032
    diz que os digitos dela nao sao *facts* — a forma de o garantir e nao haver
    campo, que e a decisao que a `Oferta` do validador ja tomou.

    KAM-357: o `media_ref` (`media://{asset_id}`) segue quando a tool o traz, e
    so nessa forma. Qualquer outro valor (um URL, uma chave do STO) **cai** aqui,
    e a oferta degrada a so-texto, em vez de a `Oferta` levantar e o turno ir a
    *handoff* por uma imagem.
    """
    crua = {
        "sku": str(dados["sku"]),
        "nome": str(dados.get("nome", "")),
        "preco_tipo": str(dados.get("preco_tipo", "fixo")),
    }
    media_ref = dados.get("media_ref")
    if isinstance(media_ref, str) and media_ref.startswith(PREFIXO_DE_MIDIA):
        crua["media_ref"] = media_ref
    return crua


async def _invocar(
    deps: Dependencias,
    estado: Mapping[str, Any],
    nome: str,
    argumentos: dict[str, Any],
    *,
    confirmacao: Confirmation | None = None,
    chave: str | None = None,
    rascunho: Mapping[str, Any] | None = None,
    paginacao: Mapping[str, Any] | None = None,
) -> Any:
    """Uma tool, pela ToolLayer, com o contexto deste turno.

    A lista de permitidos vai **sempre**: o passo 1 do `invoke` confronta o nome
    com ela, e omiti-la era pedir a camada que confiasse no chamador.

    O `rascunho` e o do §6.3 (KAM-178) e a `paginacao` do §6.3 (KAM-356) vao
    **fora dos argumentos**: o esquema que o modelo ve nao leva a identidade da
    intencao nem o cursor opaco. Ver a nota do `Pedido.rascunho`.
    """
    return await deps.tools.invoke(
        contexto_de_tool(estado),
        nome,
        argumentos,
        allowed=tuple(deps.tools_permitidas),
        confirmation=confirmacao,
        idempotency_key=chave,
        rascunho=rascunho,
        paginacao=paginacao,
    )


def rascunho_do_turno(
    estado: Mapping[str, Any], linhas: tuple[Mapping[str, Any], ...], agora: float
) -> dict[str, Any]:
    """O rascunho `{draft_id, draft_version, linhas, entrega}` do §6.3.

    ## O `draft_id` nasce **uma vez por rascunho** e sobrevive ao *checkpoint*

    E a letra do §6.3 do `docs/tecnica/03`: «`draft_id` e gerado uma vez, num no
    anterior ao de confirmacao, e persiste no checkpoint; `draft_version`
    incrementa em qualquer alteracao de linhas, quantidades, variantes ou
    entrega». Daí vir do `cart` que ja esta no estado, e so se gerar quando nao
    ha nenhum: um `draft_id` novo por turno dava **duas** encomendas a um duplo
    toque, porque a confirmacao chega num turno depois do carrinho.

    ## E morre quando a encomenda nasce, senao **bloqueia a recompra**

    «Uma vez» e por **rascunho**, e um rascunho que ja virou encomenda esta
    gasto: o §6.3 escreve, na mesma frase das propriedades, «recompra ⇒ novo
    `draft_id` ⇒ nova encomenda». Sem isto, uma recompra **identica** na mesma
    conversa reusava o `draft_id` **e** a `draft_version` — porque as linhas nao
    mudaram —, derivava a mesma `intent_key`, e o COM devolvia o recibo da
    primeira: o cliente confirmava e recebia o numero da encomenda anterior, sem
    encomenda nova e sem recusa.

    **Medido, e e defeito do caminho feliz de uma tool `money`:** «quero comprar
    uma camisa azul» → `confirm:` → encomenda; a mesma frase outra vez →
    `confirm:` → **nenhuma** encomenda nova, com duas chamadas ao backend e a
    mesma identidade nas duas. Achado da revisao adversarial, e a reciproca que
    este ticket tinha escrito nao o apanhava: ela mede um carrinho **editado** (a
    quantidade muda, e a `draft_version` sobe), e o caso que fecha e o do
    conteudo **igual**.

    Por isso o `create_order` marca o carrinho como `draft_gasto` quando a
    encomenda nasce, e esta funcao trata um rascunho gasto como **ausente**: o
    `draft_id` novo sai do `turn_seq`, que e outro no turno da recompra. O que
    **nao** muda e o duplo toque: ali o `create_order` nao corre segunda vez (o
    `stage` barra-o) e, quando corre, e sobre o mesmo *checkpoint* — o carrinho
    que ele le ainda nao esta gasto.

    **E um carrinho vencido tambem conta como ausente** (KAM-283): desde que o
    `cart` atravessa turnos, repropor o mesmo artigo dias depois reusava o
    rascunho, e o botao da mensagem vencida voltava a valer com o `cart_id` de
    antes.

    ## A forma e a canonica, e **nao se reescreve aqui**

    `draft_id = sha256(thread_id:turn_seq)` (§3.34), e quem o deriva e o
    `draft_id` do `concierge/maquina.py` — a mesma funcao que o KAM-114 usa, e
    nao uma segunda com o mesmo resumo. Os dois valores vem do estado: o
    `thread_id` e das dezanove chaves do §5.3 e o `turn_seq` sobe uma vez por
    turno no `ingest`, que e o que o torna estavel entre re-execucoes do no.

    A `draft_version` sobe quando as linhas mudam e **fica** quando nao mudam:
    duas propostas do mesmo carrinho tem de dar a mesma `intent_key`, senao a
    idempotencia do §6.3 nao e idempotencia nenhuma.
    """
    anterior = estado.get("cart") or {}
    anteriores = tuple(anterior.get("linhas") or ())
    morto = bool(anterior.get("draft_gasto")) or (
        float(anterior.get("expira_at", 0)) <= agora
    )
    if not morto and isinstance(anterior.get("draft_id"), str) and anterior["draft_id"]:
        draft_id = str(anterior["draft_id"])
        versao = int(anterior.get("draft_version") or 1)
        if _linhas_canonicas(anteriores) != _linhas_canonicas(linhas):
            versao += 1
    else:
        draft_id = derivar_draft_id(
            str(estado["thread_id"]), int(estado.get("turn_seq") or 0)
        )
        versao = 1
    return {
        "draft_id": draft_id,
        "draft_version": versao,
        "entrega_modo": ENTREGA_DO_PILOTO,
        "linhas": linhas,
    }


def _linhas_canonicas(
    linhas: tuple[Mapping[str, Any], ...],
) -> tuple[tuple[str, int], ...]:
    """As linhas por `(sku, qty)` e **ordenadas**, para as comparar.

    Ordenadas porque a ordem em que o no as monta nao e conteudo: duas listas
    com as mesmas linhas noutra ordem sao o mesmo carrinho, e tratar a ordem como
    alteracao subia a `draft_version` sem o cliente ter mudado nada — isto e,
    criava uma encomenda nova num segundo toque. E a mesma razao do
    `linhasCanonicas` do `orders/intents.ts`, que e quem alimenta o `draft_hash`
    do outro lado.
    """
    return tuple(
        sorted((str(linha["sku"]), int(linha["qty"])) for linha in linhas)
    )


# ---------------------------------------------------------------- guardrails


def veredicto_de_entrada(texto: str) -> str:
    """O veredicto da guarda de entrada **so por regras**, com `ok` se indeciso.

    E a funcao que o KAM-031 publicou e que a bateria mede caso a caso; desde o
    KAM-033 delega no `guardas.regras`. O `guard_in` nao a usa: ele chama o
    classificador quando as regras nao decidem, e esta funcao responde como se
    nao houvesse classificador — que e o que acontece sem `kamba-router` ligado.
    """
    return guardas.veredicto_por_regras(texto) or "ok"


def violacao_de_saida(
    texto: str,
    *,
    estado_da_tool: str | None = None,
    dominios_permitidos: Sequence[str] = (),
    skus: Sequence[str] = (),
    designacoes: Sequence[str] = (),
) -> str | None:
    """O que a guarda de saida recusa (§8.4), ou `None` se o texto pode sair.

    Devolve o nome da violacao e nao `bool`: o caminho e o mesmo, mas um painel
    que conte violacoes sem saber de que tipo manda olhar para o sitio errado.
    Os nomes sao os tres nao-`ok` do `guardas.VEREDICTOS_DE_SAIDA`.
    """
    veredicto = guardas.veredicto_de_saida(
        texto,
        estado_da_tool=estado_da_tool,
        dominios_permitidos=dominios_permitidos,
        skus=skus,
        designacoes=designacoes,
    )
    return None if veredicto == "ok" else veredicto


# --------------------------------------------------------------- classificacao

#: As regras do `classify`, **pela ordem em que correm**, e a ordem e a decisao:
#: «quero falar com uma pessoa sobre o preco» e um pedido de humano e nao uma
#: pergunta de preco. O §15.1 manda as regras primeiro e o modelo so se elas nao
#: decidirem, e e por isso que a lista e curta — cada padrao que entra aqui e um
#: caso que o modelo deixa de ver, e tambem um caso que ninguem reve.
#: O que se conta e nao se compra: «manda 2 fotos», «preciso de 5 minutos».
_NAO_SE_VENDE: Final = (
    r"fotos?|fotografias?|imagens?|imagem|videos?|minutos?|min|horas?|dias?|semanas?|meses|"
    r"pessoas?|clientes?|perguntas?|duvidas?|vezes|desculpas?|informac\w+|coisas?|questoes"
)

#: KAM-426. Um verbo de pedir e um numero: «quero 200», «queria duas», «manda 3 dúzias». O
#: «um»/«uma» so com o «quero», como ate aqui: «preciso de uma ajuda» nao e uma compra.
_PEDE_UNIDADES: Final = (
    r"\b(?:quero|queria|queremos|preciso de|precisamos de|manda|mande|da-me)\s+"
    r"(?:(?:mais|so|apenas|umas|uns)\s+)*"
    rf"(?:\d+x?|{'|'.join(sorted(PALAVRAS_DE_QUANTIDADE - {'um', 'uma', 'e'}))})\b"
    # Nem o que se conta e nao se compra, nem o que ja se pagou: «quero 2 camisas, ja paguei».
    rf"(?!\s+(?:{_NAO_SE_VENDE})\b)(?![\s\S]*\b(?:paguei|transferi)\b)"
)

_REGRAS_DE_INTENCAO: Final = (
    # **O `humano` exige que a pessoa seja o objecto do pedido**, e nao uma
    # mencao. A revisao adversarial mediu o custo da versao larga (achado 13):
    # «quero comprar uma camisa azul **para o meu colega**» saia como `humano` e
    # ia a *handoff* — e `colega` e uma palavra das nossas proprias mensagens
    # estaticas.
    # KAM-341 (defeito 4): «quero falar com dono» caia em `produto`. O dono e a
    # loja entram **so como objecto do «falar com»**, pela mesma regra do
    # achado 13: «para o meu colega» e «da loja» continuam a nao ser `humano`.
    ("humano", r"\b(?:falar com (?:uma |um |o |a )?(?:pessoa|humano|atendente|alguem|colega|dono|dona|loja)|atendente|operador|funcionari\w*)\b"),
    ("info_loja", r"\b(?:horario|aberto|fecha\w*|morada|endereco|onde (?:fica|estao|e))\b"),
    # **O `comprar` vem antes do `encomenda` e do `pagamento_estado`**, e exige
    # um verbo de compra ou um determinante depois do «quero»: um `quero` nu
    # apanhava «quero saber da minha encomenda». E o `entrega` solto saiu do
    # `encomenda` — «quero comprar duas camisas, a entrega e em casa?» e uma
    # compra, nao uma pergunta sobre uma encomenda.
    ("comprar", r"\b(?:comprar|compro|levar|levo|encomendar|adiciona\w*|quero (?:um|uma))\b|" + _PEDE_UNIDADES),
    ("preco_stock", r"\b(?:preco|precos|custa|quanto|stock|unidades|disponivel)\b"),
    ("encomenda", r"\b(?:(?:meu|minha|o|a) (?:pedido|encomenda)|encomendas?\b.{0,12}\b(?:ja|sai|chegou)|pedido [A-Za-z0-9-]+)\b"),
    # KAM-318: o «transferi» e o «depositei» sao declaracoes de pagamento, e vao
    # ao `order_status` como o «paguei».
    ("pagamento_estado", r"\b(?:pagamento|paguei|pago|referencia|transferenc\w*|transferi|depositei)\b"),
    ("produto", r"\b(?:tem|teem|vendem|procuro|ha|quero)\b"),
)

_INTENCAO_COMPILADA: Final = tuple(
    (nome, re.compile(padrao, re.IGNORECASE)) for nome, padrao in _REGRAS_DE_INTENCAO
)


#: O cancelamento **escrito**, que o botao nao cobre.
#:
#: A revisao adversarial mediu o que faltava (achado 3): o `_botao_do_turno` so
#: devolve algo quando `input_kind == "interactive"`, pelo que um cliente que
#: **escreva** `cancelar` — a palavra exacta que esta no botao — caia em `outro`,
#: recebia o texto de fora de ambito, e o carrinho e o `stage` ficavam
#: intactos. O botao `confirm:{cart_id}` da mensagem anterior continua no ecra
#: do WhatsApp e continuava a valer ate ao TTL. Tres turnos medidos: uma
#: encomenda criada **depois** de o cliente ter cancelado.
_CANCELAMENTO: Final = re.compile(
    r"\b(?:cancela\w*|anula\w*|desist\w*|nao quero|ja nao quero|deixa estar|esquece o pedido)\b",
    re.IGNORECASE,
)


def pediu_cancelamento(texto: str) -> bool:
    """Se o cliente pediu para largar o carrinho, por palavras."""
    from ...validador.normalizacao import sem_acento

    return bool(_CANCELAMENTO.search(sem_acento(texto.lower())))


#: O «aceito» de uma proposta de orcamento (KAM-220), por palavras. Curto de
#: proposito: e so a forma da aceitacao, e e o ultimo pedido do cliente na base
#: que decide se ha alguma coisa para aceitar. A negacao («nao aceito») nao e
#: aceitacao — e cai no fluxo normal.
_ACEITO: Final = re.compile(r"\b(?:aceito|aceitamos|aceite|esta aceite)\b")
_NAO_ACEITO: Final = re.compile(r"\bnao\s+(?:\w+\s+)?aceit")

#: O botao «Aceito» de uma proposta, `aceitar_orcamento:ORC-…`. A proposta de
#: texto leva-o desde o KAM-226 (`_notificar` do `tls/orcamento.py`), com a
#: referencia **daquela** proposta (decisao do fundador de 2026-11-20, opcao B);
#: o *template* da janela fechada nao leva botoes. O grafo reconhece-o pela
#: razao do `menu:*` do KAM-037: um identificador nosso decide antes do texto.
#: A forma e a do `regras.botao_aceitar`, que e quem o poe na proposta.
PREFIXO_DO_ACEITO_ORCAMENTO: Final = PREFIXO_DO_ACEITO


def pediu_para_aceitar(texto: str, botao: str = "") -> bool:
    """Se o cliente aceitou uma proposta, pelo botao ou por palavras."""
    if referencia_do_aceito(botao) is not None:
        return True
    from ...validador.normalizacao import sem_acento

    normalizado = sem_acento(texto.lower())
    return bool(_ACEITO.search(normalizado)) and not _NAO_ACEITO.search(normalizado)


#: O cliente pede uma conta, um desconto ou um total (KAM-220, criterio 2).
#: **O bot nunca a faz**: a frase vai ao `retrieve` como pergunta de preco, e um
#: `sob_consulta` volta com a oferta de pedir o orcamento ao dono. Sem acentos:
#: compara-se o texto normalizado.
_PEDE_CONTA: Final = re.compile(
    r"\b(?:calcul\w*|faz(?:er|es|e)? a conta|desconto\w*|abatimento|por ?cento|"
    r"percent\w*|mais barato|quanto (?:fica|sai|faz|da)|total|preco para)\b|%"
)


def pediu_uma_conta(texto: str) -> bool:
    """Se o cliente pediu uma conta, um desconto ou um total, por palavras."""
    from ...validador.normalizacao import sem_acento

    return bool(_PEDE_CONTA.search(sem_acento(texto.lower())))


async def _ler_o_ultimo(deps: "Dependencias", estado: Mapping[str, Any]) -> Any:
    """O ultimo pedido do cliente, ou `None` — tambem se a porta falhar.

    **Uma leitura que falha nao rebenta o turno** (achado 3 da revisao): o
    «aceito» e a conta caem no fluxo normal, que e o que acontece sem porta.
    So se le com o modulo activo: sem ele, o tenant nao tem pedidos.
    """
    porta = deps.orcamentos
    ler = getattr(porta, "ultimo_pedido", None)
    if ler is None:
        return None
    try:
        if not await _modulo_activo(deps, estado):
            return None
        return await ler(estado["tenant_id"], estado["contact_id"])
    except Exception:  # noqa: BLE001 — a base em baixo nao rebenta o turno
        return None


async def _modulo_activo(deps: "Dependencias", estado: Mapping[str, Any]) -> bool:
    """O modulo `orcamento` do tenant, pela porta. Sem a pergunta, `False`."""
    activo = getattr(deps.orcamentos, "activo", None)
    if activo is None:
        return False
    return bool(await activo(estado["tenant_id"]))


async def _ultimo_sob_consulta(deps: "Dependencias", estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O `sku` do ultimo pedido de orcamento do cliente, para uma conta sem produto."""
    ultimo = await _ler_o_ultimo(deps, estado)
    if ultimo is None:
        return None
    return {"referencia": ultimo.referencia, "estado": ultimo.estado, "sku": ultimo.sku}


async def _ler_pela_referencia(
    deps: "Dependencias", estado: Mapping[str, Any], referencia: str
) -> tuple[bool, Any]:
    """`(lido, pedido)`: o pedido deste cliente com a referencia do botao (KAM-226).

    `lido` falso e a porta sem a leitura, o modulo inactivo ou a base em baixo:
    o turno segue o fluxo normal, como no `_ler_o_ultimo`. `lido` verdadeiro com
    `None` e uma referencia que nao e de nenhum pedido **deste** cliente.
    """
    ler = getattr(deps.orcamentos, "pedido_por_referencia", None)
    if ler is None:
        return False, None
    try:
        if not await _modulo_activo(deps, estado):
            return False, None
        return True, await ler(estado["tenant_id"], estado["contact_id"], referencia)
    except Exception:  # noqa: BLE001 — a base em baixo nao rebenta o turno
        return False, None


async def _decidir_o_aceito(
    deps: "Dependencias", estado: Mapping[str, Any], referencia: str | None = None
) -> dict[str, Any] | None:
    """O delta do `classify` para um «aceito», ou `None` se nao houver o que aceitar.

    **Nenhum caminho daqui cria um pedido** (criterio 9 do KAM-123). Sem porta,
    ou sem pedido nenhum deste cliente, o turno segue o fluxo normal.

    **Com a `referencia` do botao** (KAM-226, decisao do fundador de 2026-11-20,
    opcao B), decide o pedido **daquela** proposta e daquele cliente, e nao o
    ultimo: o botao de uma proposta vencida diz que ja nao esta valida, mesmo
    com um pedido mais novo; o de uma valida aceita-a, mesmo com um mais novo
    em curso. Uma referencia que nao e deste cliente tambem ja nao vale. A
    palavra escrita continua a decidir pelo ultimo pedido.
    """
    porta = deps.orcamentos
    if referencia is not None:
        lido, ultimo = await _ler_pela_referencia(deps, estado, referencia)
        if not lido:
            return None
        if ultimo is None:
            return {"intent": "outro", "avisos": _avisos_com(estado, ORCAMENTO_FECHADO)}
    else:
        ultimo = await _ler_o_ultimo(deps, estado)
        if ultimo is None:
            return None
    agora = porta.agora()
    contexto = {"referencia": ultimo.referencia, "estado": ultimo.estado}
    if ultimo.aceitavel(agora):
        return {
            "intent": "humano",
            "handoff_motivo": MOTIVO_ORCAMENTO_ACEITE,
            "orcamento": contexto,
        }
    aviso = ORCAMENTO_FECHADO if ultimo.fechado(agora) else ORCAMENTO_EM_CURSO
    return {"intent": "outro", "avisos": _avisos_com(estado, aviso), "orcamento": contexto}


def intencao_por_regras(texto: str) -> str | None:
    """A intencao que as regras decidem, ou `None` se nenhuma decidir."""
    from ...validador.normalizacao import sem_acento

    normalizado = sem_acento(texto.lower())
    for nome, padrao in _INTENCAO_COMPILADA:
        if padrao.search(normalizado):
            return nome
    return None


#: KAM-358. Uma mensagem que e **so** saudacao: «ola», «bom dia», «oi, tudo
#: bem?», «boa tarde mano». **Comeca sempre por uma saudacao**: «tudo bem» a meio
#: da conversa e «esta bem», e nao saudacao (achado 8 da revisao). Ancorada nas
#: duas pontas: «ola, tem carregadores?» segue as regras de sempre. Compara-se sem
#: acentos e com as letras repetidas encolhidas («olaa», «bom diaaa»).
_SAUDACAO: Final = re.compile(
    r"^\W*(?:ola|oi|ole|boas|bom dia|boa tarde|boa noite|salve|hello|hi|hey)\b"
    r"(?:\W*(?:ola|oi|bom dia|boa tarde|boa noite|tudo bem|tudo bom|tudo certo|"
    r"como esta|como vai|e ai|consigo|contigo|mano|mana|amigo|amiga|senhor|"
    r"senhora|chefe|irmao|irma|mais velho|pessoal)\b)*\W*$"
)


def e_saudacao(texto: str) -> bool:
    """Se a mensagem e so uma saudacao (KAM-358)."""
    from ...validador.normalizacao import sem_acento

    encolhido = re.sub(r"([a-z])\1+", r"\1", sem_acento(texto.lower()))
    return bool(_SAUDACAO.match(encolhido.strip()))


#: KAM-358. As palavras de um pedido de compra que **nao** nomeiam artigo:
#: «quero comprar 1», «levo esse», «sim, quero duas». Uma palavra fora desta
#: lista (e que nao seja so digitos) e um artigo nomeado — «tv», «pc» e «ps5»
#: tambem (achado 1 da revisao) — e a pesquisa que o nao encontrou continua a
#: dizer `NOT_FOUND`.
_SEM_ARTIGO: Final = frozenset(
    "quero queria comprar compro levar levo encomendar encomendo adiciona "
    "adicionar mais esse essa este esta isso isto desse dessa deste desta entao "
    "sim pode ser favor por pfv um uma dois duas tres quatro cinco seis sete oito "
    "nove dez unidade unidades caixa caixas par pares mesmo mesma tambem agora "
    "ele ela dele dela artigo produto ok okay quantidade o a os as de do da dos "
    "das e me eu se so no na pra para com faz favor ja manda mande preciso queremos "
    "apenas umas uns ou sao seriam ate cerca unid dessas desses destas destes delas deles".split()
) | PALAVRAS_DE_QUANTIDADE


def nomeia_artigo(texto: str) -> bool:
    """Se o texto nomeia um artigo, por exclusao das palavras de compra (KAM-358)."""
    from ...validador.normalizacao import sem_acento

    palavras = re.findall(r"[a-z0-9]+", sem_acento(texto.lower()))
    return any(
        not re.fullmatch(r"x?\d+x?", p) and p not in _SEM_ARTIGO for p in palavras
    )


#: KAM-358. Um pedido de compra sem artigo que **so** a oferta anterior completa:
#: «quero esse», «sim, quero», «levo», ou um numero solto depois do passo seguinte
#: (achado 3 da revisao). As regras davam-nos a `produto` ou a nada.
_COMPRA_DA_OFERTA: Final = re.compile(
    r"^\W*(?:\d{1,4}|(?:sim|ok|okay|quero|queria|levo|pode ser)\b.*)\W*$", re.DOTALL
)


def sem_acento_minusculo(texto: str) -> str:
    from ...validador.normalizacao import sem_acento

    return sem_acento(texto.lower()).strip()


#: Uma mensagem que pergunta em vez de pedir: «2 camisas quanto custam?», «tem 3 dessas».
_PERGUNTA: Final = re.compile(
    r"\?|\b(?:precos?|custa\w*|quanto\w*|tem|teem|ha|vendem|disponivel|stock|saber)\b"
)
#: Uma mensagem que fala de uma compra ja feita, ou de outra coisa: «2 camisas vieram
#: rasgadas», «3 vezes tentei ligar», «10 clientes reclamaram». Nao e uma compra nova.
_NAO_E_PEDIDO: Final = re.compile(
    r"\b(?:nao|nunca|cheg\w+|vieram|veio|vinham|rasgad\w*|errad\w*|estragad\w*|partid\w*|"
    r"defeit\w*|troc\w+|devol\w+|reclam\w*|receb\w*|falt\w+|problema\w*|querem|tentei|liguei|"
    r"comprei|encomendei|paguei|estou|estao)\b"
    # Contado, e nao so dito: «bom dia» nao e «3 dias».
    rf"|\b(?:\d+|{'|'.join(sorted(PALAVRAS_DE_QUANTIDADE - {'e'}))})\s+(?:{_NAO_SE_VENDE})\b"
)
_PEDE_ARTIGO: Final = re.compile(r"\b(?:quero|queria|queremos|preciso|precisamos)\b")


def compra_pela_quantidade(texto: str) -> bool:
    """Se o texto e uma compra porque diz o artigo **e** quantos (KAM-426).

    «200 camisas azuis» nao tem verbo, e «quero a camisa azul» seguido de «duas» so tem o
    «quero», que as regras dao a `produto`. Uma pergunta nao e compra.
    """
    normalizado = sem_acento_minusculo(texto)
    return (
        not _PERGUNTA.search(normalizado)
        and not _NAO_E_PEDIDO.search(normalizado)
        and nomeia_artigo(texto)
        and (
            comeca_por_quantidade(texto)
            or (
                # Mais de uma: «preciso de uma prenda» e uma pergunta, e «uma» e artigo.
                bool(_PEDE_ARTIGO.search(normalizado))
                and (ler_quantidade(texto).valor or 0) > 1
            )
        )
    )


def _pergunta_da_quantidade(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, str] | None:
    """O artigo de que perguntamos «quantas unidades?», se a pergunta ainda valer (KAM-426).

    **Nao depende da flag da jornada**: a pergunta sai em todos os ambientes, e uma
    pergunta cuja resposta («200») nao se percebe era pior do que nao perguntar.
    """
    ultima = estado.get("ultima_oferta")
    if not isinstance(ultima, Mapping) or not ultima.get("quantidade_por_dizer"):
        return None
    return _ultima_oferta_valida(deps, estado)


def _por_dizer_a_quantidade(deps: Dependencias, oferta: Mapping[str, Any]) -> dict[str, Any]:
    """A `ultima_oferta` de um artigo que espera pela quantidade."""
    lembrada: dict[str, Any] = dict(_oferta_crua(oferta))
    lembrada.pop("media_ref", None)
    return dict(lembrada, em=deps.relogio(), quantidade_por_dizer=True)


#: As palavras de uma resposta a «quantas unidades?», alem das do `_SEM_ARTIGO`.
_DE_RESPOSTA: Final = frozenset(
    "obrigado obrigada ola oi bom boa dia tarde noite somente acho que disse vou eram era "
    "seja aí ai entao bem certo muito fica".split()
) | UNIDADES_DE_VENDA


def _so_fala_do_artigo(texto: str, nome: str) -> bool:
    """Se o texto nao nomeia outro artigo: «5 camisas, obrigado» sobre a «Camisa Azul»."""
    nucleo = nucleo_do_nome(nome)
    return all(
        p in _SEM_ARTIGO or p in _DE_RESPOSTA or p in nucleo or p + "s" in _SEM_ARTIGO | _DE_RESPOSTA
        for p in palavras_soltas(texto)
    )


def respondeu_a_quantidade(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """Se o texto responde ao «quantas unidades?», com um numero ou com um «sim» sem ele."""
    perguntado = _pergunta_da_quantidade(deps, estado)
    return (
        perguntado is not None
        and _so_fala_do_artigo(texto, perguntado["nome"])
        and (
            ler_quantidade(texto, perguntado["nome"], resposta=True) != SEM_QUANTIDADE
            or bool(_COMPRA_DA_OFERTA.match(sem_acento_minusculo(texto)))
        )
    )


def _ultima_oferta_valida(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, str] | None:
    """A oferta do turno anterior, se ainda estiver no prazo (KAM-358).

    O prazo e o do carrinho (`ttl_do_carrinho_s`): uma oferta mais velha do que um
    carrinho ja nao e «essa» para o cliente.
    """
    ultima = estado.get("ultima_oferta")
    if not isinstance(ultima, Mapping) or not ultima.get("sku"):
        return None
    if ultima.get("preco_tipo") == "sob_consulta":
        # Um `sob_consulta` nao vai a carrinho (o `propose_cart` recusa-o): o
        # caminho dele e o orcamento (achado 7 da revisao).
        return None
    if deps.relogio() - float(ultima.get("em") or 0) > deps.ttl_do_carrinho_s:
        return None
    return _oferta_crua(ultima)


#: A referencia de uma encomenda no texto do cliente.
_REFERENCIA: Final = re.compile(r"\b([A-Za-z]{1,4}-?\d{1,12})\b")


def _query_de(texto: str) -> str:
    """O que se procura numa mensagem, dentro do comprimento que a tool aceita.

    **Truncar e melhor do que recusar em silencio.** O `max_length` do modelo
    recusava uma pergunta de 280 caracteres no passo 3 do `invoke`, e o cliente
    recebia «nao encontrei nada no catalogo» — uma avaria nossa a responder como
    uma ausencia de catalogo (achado 14 da revisao adversarial). A extraccao a
    serio do que se procura numa frase e da normalizacao PT-AO (KAM-062); isto e o
    limite declarado, e corta pelo fim porque o inicio de uma pergunta e onde o
    produto costuma estar.

    Uma mensagem vazia continua a ser recusada pelo `min_length`, e isso esta
    certo: nao se pesquisa o nada.
    """
    # KAM-426: num lote, a saudacao nao se pesquisa, e o que se corta sao as mensagens mais
    # antigas: «quero a camisa azul» depois de um texto longo e que diz o produto.
    linhas = [linha for linha in texto.split("\n") if linha.strip()]
    linhas = [linha for linha in linhas if not e_saudacao(linha)] or linhas
    while len(linhas) > 1 and len(" ".join(linhas)) > LIMITE_DA_QUERY:
        linhas.pop(0)
    return " ".join(linhas)[:LIMITE_DA_QUERY] if linhas else texto[:LIMITE_DA_QUERY]


# --------------------------------------------------------------------- os nos
#
# Cada um e uma fabrica: recebe as dependencias e devolve a funcao que o
# LangGraph chama. E a forma do §7.4 (`g.add_node(name, fn(deps))`), e nao e
# estilo — e o que permite construir dois grafos com portas diferentes no mesmo
# processo, que e o que a bateria faz.
#
# Todos devolvem **so o delta** do estado. Um no que devolvesse o estado inteiro
# reescrevia campos que nao tocou, e com o redutor `add_messages` duplicava a
# janela de mensagens a cada passagem.


def _recorte_da_janela(estado: Mapping[str, Any]) -> dict[str, Any]:
    """O recorte da janela de mensagens, que o §12 atribui ao `ingest`.

    **Nao se faz cortando a lista.** O `messages` tem o redutor `add_messages`, e
    devolver uma lista mais curta **acrescenta-a** a que esta la: a janela
    crescia em vez de encolher. O que remove uma mensagem e um `RemoveMessage`
    com o `id` dela, que e o que o redutor entende.

    O tecto e o `JANELA_MAXIMA` do `checkpointer.py` e nao uma constante daqui:
    a *docstring* do `recortar_janela` do KAM-026 diz por extenso que o valor
    «vem de quem chama … para que a constante tenha **um** dono». E o mesmo
    tecto que faz o `aput` levantar, pelo que recortar com outro numero era
    garantir que um dos dois estava errado.
    """
    from langchain_core.messages import RemoveMessage

    from ...checkpointer import JANELA_MAXIMA

    # **`JANELA_MAXIMA - 1` e nao `JANELA_MAXIMA`, e a diferenca mata conversas.**
    # O `send` acrescenta a resposta no fim do turno pelo redutor
    # `add_messages`, pelo que recortar para o tecto exacto deixava o estado em
    # `JANELA_MAXIMA + 1` — e o `_exigir_janela` do `checkpointer.py` levanta
    # acima do tecto. A *docstring* do `JanelaExcedidaError` diz o custo por
    # extenso: «faz **todos** os `aput` dela levantar — o turno falha, o *job*
    # volta a fila e repete, e a conversa fica morta sem o cliente receber
    # resposta». O lugar que se reserva e **um**, porque o §15.1 fixa «uma so
    # mensagem por turno». Apanhado pela revisao adversarial (achado 1).
    tecto = JANELA_MAXIMA - 1
    mensagens = list(estado.get("messages") or ())
    if len(mensagens) <= tecto:
        return {}
    a_remover = mensagens[: len(mensagens) - tecto]
    # Uma mensagem sem `id` nao se pode remover, e isso nao e erro: o redutor
    # atribui `id` quando converte, pelo que as que ca estao ja o tem. As que
    # nao tiverem ficam, e o `aput` levanta — que e melhor do que remover outra.
    ids = [m.id for m in a_remover if getattr(m, "id", None)]
    return {"messages": [RemoveMessage(id=i) for i in ids]} if ids else {}


def ingest(deps: Dependencias):
    """Linha 1: a entrada do turno. Migra, reinicia e decide se o turno corre."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        # Levanta se o estado vier de uma versao mais recente (§12,
        # versionamento). Nao se degrada: o `VersaoDeEstadoAFrenteError` existe
        # para o turno **nao** correr e a mensagem ficar na fila.
        versao_lida(estado)
        delta = reiniciar()
        # KAM-114: o ordinal do turno sobe **aqui**, uma vez por turno, e e a
        # segunda metade do `draft_id`. Sobe antes da recusa de propósito: um
        # turno recusado na admissao e um turno que aconteceu, e dar o mesmo
        # ordinal ao seguinte fazia dois turnos partilharem o `draft_id`.
        # KAM-291: num *thread* que nasce, o primeiro nao e 1 — ver o
        # `ordinal_seguinte`. A retencao apaga o *checkpoint* e o `thread_id`
        # fica, e recomecar em 1 repetia o rascunho de quem volta.
        delta["turn_seq"] = ordinal_seguinte(estado)
        # KAM-035: o `stage` nasce **aqui** e nao no `estado_inicial`, e e o que
        # o deixa atravessar turnos. A razao por extenso esta no `estado.py`:
        # inicializado por turno, o `awaiting_confirm` que o turno anterior
        # escreveu era apagado a entrada do turno do botao, e **toda** a
        # confirmacao saia `STALE_CONFIRMATION`.
        #
        # `or` e nao `is None`: um `stage` vazio ou fora dos valores conhecidos e
        # tao inutilizavel como a ausencia dele, e o `ESTAGIOS` e lista fechada.
        if estado.get("stage") not in ESTAGIOS:
            delta["stage"] = ESTAGIO_INICIAL
        recusa = deps.admitir(estado)
        if recusa is not None:
            if recusa not in RECUSAS:
                raise ValueError(
                    f"{recusa!r} nao e uma recusa da linha 4: {list(RECUSAS)}"
                )
            delta["admissao"] = recusa
            return delta
        delta.update(_recorte_da_janela(estado))
        delta.update(_degradacao_antes_do_turno(deps, estado))
        return delta

    return no


def _degradacao_antes_do_turno(
    deps: Dependencias, estado: Mapping[str, Any]
) -> dict[str, Any]:
    """O que o detector sabe **antes** de o turno correr (KAM-037).

    Duas coisas acontecem aqui, e a ordem nao e indiferente:

    1. pergunta-se o motivo que se sabe de antemao — o disjuntor do LLM aberto,
       ou a contrapressao do criterio 8 — e, se houver, o turno nasce degradado;
    2. **conta-se o turno**, degradado ou nao. O turno normal e o denominador do
       alerta do criterio 6, e o `ingest` e o unico no por onde **todos** os
       turnos que correm passam.

    **Depois da recusa da linha 4 e nao antes**, e e deliberado: um turno
    recusado por ritmo ou por contacto bloqueado nao corre, nao recebe resposta e
    nao e uma oportunidade de degradar — contá-lo no denominador diluia a
    proporcao com turnos que nenhum modo podia servir. O `return` da recusa, no
    `ingest`, sai antes de chegar aqui.

    **Nao apanha excepcoes.** O detector le memoria deste processo e nao abre
    ligacao nenhuma; se levantar, e defeito nosso e o turno deve falhar — a mesma
    direccao do `versao_lida` no topo do `ingest`.
    """
    tenant_id = estado["tenant_id"]
    motivo = deps.degradacao.motivo_antes_do_turno(tenant_id)
    # **`estado["turn_id"]` e nao `.get(...) or ""`**, e e a correccao do achado
    # P1: a entrada da janela e identificada pelo `turn_id`, pelo que uma cadeia
    # vazia fazia todos os turnos em voo de um *tenant* valerem como **um** e
    # encolhia o denominador do criterio 6 em silencio. O `estado_inicial`
    # garante o campo; se faltar, levanta — que e o lado certo de errar.
    deps.degradacao.registar_turno(tenant_id, estado["turn_id"], motivo)
    return {"degradado": {"motivo": motivo}} if motivo else {}


def stt(deps: Dependencias):
    """Linhas 5 a 7: a nota de voz. Em Fase 0 **encaminha**, nao transcreve."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        if deps.stt is None:
            # O §14: «STT indisponivel -> `ask_repeat` pedindo texto». A voz e o
            # KAM-036, e ate la este e o comportamento **declarado** — o `r_stt`
            # le isto e manda ao `ask_repeat`.
            return {"stt": {"disponivel": False}}
        try:
            lido = deps.stt.transcrever(estado)
        except Exception:  # noqa: BLE001
            # **Nao se propaga.** Uma excepcao do fornecedor de STT nao e defeito
            # nosso e nao devia matar o turno: o §14 da-lhe uma linha propria, e
            # o cliente recebe o pedido de escrever em texto.
            return {"stt": {"disponivel": False}}
        return {"stt": dict(lido, disponivel=True)}

    return no


def guard_in(deps: Dependencias):
    """Linhas 8 a 10: a guarda de entrada do §8.4 (KAM-033).

    A ordem e a do §8.4: **regras primeiro** (`guardas.regras`, custo zero), o
    **classificador** so se elas nao decidirem, e depois os **contadores** por
    contacto do criterio 5. O que sai no estado:

    * `guard.veredicto` — um dos seis, que o `r_guard` le;
    * `guard.origem` — quem decidiu: `regras`, `classificador`, `omissao` (as
      regras nao decidiram e nao ha classificador, ou ele nao respondeu),
      `sem_destino` (o modelo negado por destino, KAM-364) ou `cooldown`;
    * `guard.escalada` — `handoff` na terceira injeccao da hora, `pausa` ao
      N-esimo abuso com a porta de modos ligada, `pausa_por_ligar` sem ela,
      `pausa_falhou` quando a porta levanta `HandoffIndisponivel` (KAM-329).

    E a mensagem do cliente **substitui-se na janela** quando chega crua com um
    PAN, um IBAN ou um assunto sensivel — ver o `guardas/entrada.py`, que diz
    porque e que esta e a **segunda** barreira e nao a primeira.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        texto = textos_do_turno(estado)
        agora = deps.relogio()
        contadores = contadores_mod.ler(estado)
        if estado.get("input_kind") == "interactive":
            # **Um botao e um identificador que nos emitimos**, e nao texto do
            # cliente: o WhatsApp devolve o `id` que a resposta anterior pos no
            # botao. A revisao adversarial mediu o custo de o guardar como texto
            # (achado 1): o `confirm:{hold_id}` dos Servicos leva um UUID — a
            # forma que a regra de fronteira recusa —, e nenhuma marcacao se
            # confirmava; tres toques abriam um *handoff* por injeccao. E o
            # `falar_com_humano` tem de passar **tambem** no *cool-down* (achado
            # 6): «falar com humano presente em toda a conversa».
            veredicto, origem = "ok", "botao"
            novos, accao = contadores, None
        elif contadores_mod.em_cooldown(contadores, agora):
            # **No *cool-down* nao se pergunta a ninguem**: nem classificador,
            # nem tools. E o «cool-down» do `docs/tecnica/08` §4.3 (L5), e o que
            # ele poupa e precisamente a chamada ao modelo que um atacante
            # estaria a pagar com o dinheiro da loja. **O cartao continua a ser
            # visto**, porque o §8.4 manda avisar o cliente e o aviso e outro.
            if guardas.regras.tem_dados_de_cartao(texto):
                veredicto = "card_data"
            else:
                veredicto = "injection"
            origem = "cooldown"
            novos, accao = contadores, None
        else:
            veredicto = guardas.veredicto_por_regras(texto)
            origem = "regras"
            motivo_da_falha = None
            if veredicto is None:
                veredicto, motivo_da_falha = await _classificar_a_guarda(deps, estado, texto)
                origem = "classificador" if veredicto is not None else "omissao"
                if motivo_da_falha == MOTIVO_DESTINO:
                    # KAM-364: o modelo que este *tenant* nao tem, e nao o modelo
                    # em baixo. Vale como modelo desligado: o turno segue pelas
                    # regras, sem degradar, e o `classify` nao volta ao modelo.
                    origem, motivo_da_falha = ORIGEM_SEM_DESTINO, None
                veredicto = veredicto or "ok"
            novos, accao = contadores_mod.contar_veredicto(contadores, veredicto, agora)
            if deps.metricas is not None:
                deps.metricas.contar(metricas_mod.METRICA_GUARD_IN, veredicto)

        # A versao da politica vai no estado, e daqui para o resumo do turno e
        # para o *golden*: dois turnos com a mesma `graph_version` e politicas
        # diferentes tem de se poder distinguir (achado da revisao adversarial).
        guarda: dict[str, Any] = {
            "veredicto": veredicto,
            "origem": origem,
            "politica": guardas.VERSAO_DA_POLITICA,
        }
        delta: dict[str, Any] = {"guard": guarda, contadores_mod.CHAVE: novos}
        if origem == "omissao" and motivo_da_falha is not None:
            # KAM-359 (achado A1 da revisao): o modelo falhou na guarda, e o
            # turno degrada **aqui**. Sem isto o `classify` voltava ao modelo no
            # mesmo turno: duas esperas pelo tecto, e duas falhas no disjuntor.
            deps.degradacao.registar_turno(estado["tenant_id"], estado["turn_id"], motivo_da_falha)
            delta["degradado"] = {"motivo": motivo_da_falha}
        substituicao = substituicao_na_janela(estado)
        if substituicao:
            delta["messages"] = substituicao
        if veredicto == "sensitive":
            delta["handoff_motivo"] = MOTIVO_SENSIVEL
        if accao == contadores_mod.ACCAO_HANDOFF:
            guarda["escalada"] = "handoff"
            delta["handoff_motivo"] = MOTIVO_INJECCAO
        elif accao == contadores_mod.ACCAO_PAUSAR:
            if deps.modos is None:
                # **Sem porta nao se diz ao cliente que a conversa parou**: era
                # afirmar uma transicao que nao aconteceu. Fica escrito no
                # estado, e a porta e do KAM-018 (ver a *docstring* dela).
                guarda["escalada"] = "pausa_por_ligar"
            else:
                try:
                    deps.modos.pausar(
                        tenant_id=estado["tenant_id"],
                        conversation_id=estado["conversation_id"],
                        motivo=MOTIVO_DA_PAUSA_POR_ABUSO,
                    )
                    guarda["escalada"] = "pausa"
                except HandoffIndisponivel:
                    # A porta do HND (KAM-329) recusou ou nao respondeu: o turno
                    # segue, e o cliente nao le que a conversa parou.
                    guarda["escalada"] = "pausa_falhou"
        return delta

    return no


#: KAM-359 (achado A2 da revisao). As *threads* das chamadas ao modelo, **so delas**:
#: no executor por omissao, um proxy pendurado ocupava-o ate ao tecto do alias e
#: punha na fila as escritas do *checkpointer* e as leituras de todos os tenants.
#: shortcut: oito *threads* e um numero de desenho, sem medicao de carga; revê-se
#: quando o `staging` com a flag ligada medir a concorrencia de turnos.
THREADS_DO_MODELO: Final = 8
_EXECUTOR_DO_MODELO: Any = None


async def _fora_do_ciclo(funcao: Callable[..., Any], *args: Any) -> Any:
    """Corre uma chamada ao modelo numa *thread* do executor do modelo (KAM-359).

    O `ClienteDeLlm.chamar` e sincrono (httpx) e pode levar o tecto do alias: no
    ciclo de eventos parava os turnos das outras conversas do processo. E o que o
    `screening` faz pelo `run_in_threadpool`. O `ContextVar` do turno vai junto.
    """
    import asyncio
    import contextvars
    from concurrent.futures import ThreadPoolExecutor

    global _EXECUTOR_DO_MODELO
    if _EXECUTOR_DO_MODELO is None:
        _EXECUTOR_DO_MODELO = ThreadPoolExecutor(
            max_workers=THREADS_DO_MODELO, thread_name_prefix="agr-modelo"
        )
    contexto = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(
        _EXECUTOR_DO_MODELO, lambda: contexto.run(funcao, *args)
    )


async def _chamar_o_classificador(classificador: Any, texto: str, estado: Mapping[str, Any]) -> Any:
    """O `deps.classificador`, pelo estado quando ele o aceita (KAM-359).

    O `ClassificadorDeIntencao` precisa do *tenant* (`com_estado`); um classificador
    so de texto — os duplos dos ensaios — chama-se como antes.
    """
    com_estado = getattr(classificador, "com_estado", None)
    if com_estado is not None:
        return await _fora_do_ciclo(com_estado, texto, estado)
    return await _fora_do_ciclo(classificador, texto)


async def _classificar_a_guarda(
    deps: Dependencias, estado: Mapping[str, Any], texto: str
) -> tuple[str | None, str | None]:
    """O classificador de guarda, com o protocolo do disjuntor do `classify`.

    Devolve `(veredicto, motivo_da_falha)`. **Um erro do modelo nao falha o turno
    nem o recusa**: o veredicto e `None` e o turno segue como `ok`, **degradado**
    (KAM-359, achado A1) — o `classify` toma o caminho deterministico do KAM-037
    em vez de voltar ao modelo. Recusar por o modelo estar em baixo era a loja
    sem atendimento de cada vez que o fornecedor falha — e o texto ja passou
    pelas regras, que sao as que decidem o cartao e o sensivel.

    **O `destino_negado` nao degrada** (KAM-364): o `guard_in` le-o como
    `origem="sem_destino"`, e nao como uma falha.
    """
    if deps.classificador_de_guarda is None or estado.get("degradado"):
        return None, None
    tenant_id = estado["tenant_id"]
    if not deps.degradacao.pode_chamar_o_llm(tenant_id):
        return None, None
    julgado = False
    try:
        escolhido = await _fora_do_ciclo(deps.classificador_de_guarda, texto, estado)
    except ErroDeLlm as erro:
        julgado = True
        return None, deps.degradacao.registar_falha(tenant_id, erro)
    else:
        julgado = True
        deps.degradacao.registar_sucesso(tenant_id)
    finally:
        # A tentativa de meio-aberto larga-se se ninguem a julgou — a correccao
        # do achado C7 do KAM-037, pela mesma razao que la esta escrita.
        if not julgado:
            deps.degradacao.absolver(tenant_id)
    # **A lista do classificador e nao a das regras**: sem `card_data`. Um
    # classificador que o devolvesse estava a dizer que viu um cartao num texto
    # que as regras ja disseram que nao o tem.
    return (escolhido if escolhido in VEREDICTOS_DO_CLASSIFICADOR else None), None


def classify(deps: Dependencias):
    """Linhas 11 a 17: a intencao. Regras primeiro, modelo so se preciso (§15.1)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        delta = await _intencao(estado)
        if estado.get("pedido_por_escolher") and "pedido_por_escolher" not in delta and delta.get(
            "intent"
        ) != "encomenda":
            # A pergunta «qual pedido?» vale **um** turno (achado 2 da revisao da
            # emenda ao KAM-318): o turno que nao vai ao `order_status` larga-a
            # aqui, ou um token de oito letras meia hora depois («campanha») ainda
            # ia ao pagamento. O que vai ao `order_status` larga-a la.
            delta = dict(delta, pedido_por_escolher=None)
        if _separar_o_cancelamento(estado)[0] and estado.get("input_kind") != "interactive":
            # KAM-426: «cancela» e, no mesmo lote, outro pedido. O carrinho larga-se na
            # mesma: o botao dele continua no ecra.
            delta = {"cart": None, "stage": "browsing", **delta}
        if _pergunta_da_quantidade(deps, estado) is not None and (
            delta.get("cart", ...) is None or delta.get("intent") not in ("comprar", "outro", "info_loja")
        ):
            # KAM-426: o cliente largou o artigo ou mudou de assunto, e um «2» daqui a dez
            # minutos ja nao e a resposta. Com a jornada o artigo continua a ser «esse».
            ultima = dict(estado["ultima_oferta"])
            ultima.pop("quantidade_por_dizer")
            delta = dict(delta, ultima_oferta=ultima if deps.jornada else None)
        return delta

    async def _intencao(estado: dict[str, Any]) -> dict[str, Any]:
        botao = _botao_do_turno(estado)
        if botao.startswith(PREFIXO_DE_CONFIRMACAO):
            # **Um botao de confirmacao nunca passa por modelo.** E dinheiro, e
            # a intencao esta no identificador do botao e nao no texto: um
            # classificador neste caminho era um modelo a decidir se uma
            # encomenda se cria.
            return {"intent": "confirmar"}
        if botao == BOTAO_HUMANO:
            return {"intent": "humano", "handoff_motivo": MOTIVO_PEDIDO}
        # KAM-037. **Um `menu:*` decide em TODOS os turnos, degradado ou nao**, e
        # a primeira versao so o lia no caminho degradado — o achado C1 da
        # revisao adversarial, e critico. O `degradado` e um campo do turno e o
        # botao **fica no ecra do WhatsApp**: o turno seguinte, com o modelo
        # recuperado, deixava de reconhecer os identificadores que nos proprios
        # emitimos — o `menu:humano` nao abria *handoff* e o identificador cru ia
        # ao modelo como texto do cliente, contra a regra do §15.1 que o
        # cabecalho deste modulo escreve para o `confirm:*`.
        opcao = _intencao_da_opcao(botao)
        if opcao is not None:
            return _com_motivo_de_humano({"intent": opcao})
        texto_do_turno = _texto_do_turno(estado)
        if botao == BOTAO_CANCELAR or pediu_cancelamento(texto_do_turno):
            # O §7.3 nao tem no de cancelamento, e nao precisa: o cancelar e um
            # `outro` que larga o carrinho, e o `safe_reply` (aresta 17) responde
            # com o `MSG_CANCELADO` — ver o `_fora_de_ambito_do_turno`. O carrinho
            # larga-se aqui porque um `confirm:` que chegasse depois encontrava
            # `awaiting_confirm` e criava a encomenda que o cliente cancelou.
            #
            # KAM-341 (defeito 5): ate aqui saia com o texto de fora de ambito
            # («So posso ajudar com os produtos…»), e era esse o limite do atalho
            # que este comentario levava, sem credor vivo. Com a frase propria,
            # o comportamento fica completo e o atalho pago.
            return {"intent": "outro", "cart": None, "stage": "browsing"}

        # KAM-220. O botao «Aceito» decide como os outros identificadores
        # nossos, antes do texto e do modo degradado. Desde o KAM-226 leva a
        # referencia da proposta, e decide por ela.
        referencia_do_botao = referencia_do_aceito(botao)
        if referencia_do_botao is not None:
            aceito = await _decidir_o_aceito(deps, estado, referencia_do_botao)
            if aceito is not None:
                return aceito

        if deps.jornada and deps.paginacao and botao.startswith(PREFIXO_DE_MAIS):
            # KAM-356. «Ver mais» e um **botao**, nao uma 10.a intencao: reusa a
            # intencao `produto` (aresta 11 -> `retrieve`), que le o cursor do
            # `id` e a continuacao do estado. Um cursor velho vira «a pesquisa
            # expirou» no `retrieve`, e as nove intencoes ficam lista fechada.
            return {"intent": "produto"}

        texto = texto_do_turno
        if estado.get("degradado"):
            # KAM-037. **O turno ja nasceu degradado** (disjuntor aberto,
            # contrapressao): nao se vai ao modelo nem para tentar. A intencao
            # sai dos identificadores de botao/lista e das palavras-chave, que e
            # o criterio 4 — e o botao decide antes do texto, pela razao escrita
            # no `intencao_sem_llm`.
            # KAM-426: a resposta a uma pergunta nossa nao precisa de modelo. O modo nao
            # serve compras, e sai a explicacao dele (`MSG_SEM_CATALOGO`), e nao o menu.
            if not botao and respondeu_a_quantidade(deps, estado, texto):
                return {"intent": "comprar"}
            return _com_motivo_de_humano({"intent": _intencao_degradada(botao, texto)})

        # A condicao e escrita assim, e nao como a do `guard_in`, para a mutacao
        # do gate 8 que ancora naquela continuar a ter um so sitio.
        e_um_toque = estado.get("input_kind") == "interactive"
        if e_um_toque:
            # KAM-341 (defeito 2): **um botao que nao conhecemos nao reclassifica
            # texto** — nem o antigo da janela, nem o identificador como frase.
            # Sai pelo `safe_reply`, que pede o que o cliente procura.
            return {"intent": "outro"}
        if aceitou_o_colega(estado, texto):
            # KAM-341 (defeito 1): o «sim» a «Prefere falar com um colega?».
            return {"intent": "humano", "handoff_motivo": MOTIVO_PEDIDO}
        intencao = intencao_por_regras(texto)
        if intencao is None and deps.jornada and e_saudacao(texto):
            # KAM-358: a saudacao nao vai ao modelo. Sai pelo `safe_reply`
            # (aresta 17), que responde com as boas-vindas em vez do fora de ambito.
            return {"intent": "outro"}
        if (
            (intencao in (None, "outro", "encomenda", "pagamento_estado")
             or (intencao == "produto" and _FALA_DE_PAGAR.search(sem_acento_minusculo(texto))))
            and not pediu_para_aceitar(texto)
            and _pedido_por_escolher(deps, estado, texto)
        ):
            # Emenda ao KAM-318: a referencia depois de um «qual pedido?» e a
            # resposta a ele, e vai ao `order_status` (aresta 14), que a declara.
            # «quero pagar o X» cai em `produto` pelas regras, e so com «pag…»
            # se le como pagamento (achado 3); um «aceito» e do orcamento
            # (achado 6).
            return {"intent": "encomenda"}
        if intencao in (None, "pagamento_estado", "produto") and da_o_numero_do_pedido(
            estado, texto, intencao
        ):
            # KAM-426: o numero do pedido e a consulta dele, e nao vai ao modelo.
            return {"intent": "encomenda"}
        if intencao in (None, "produto", "preco_stock", "comprar") and (
            respondeu_a_quantidade(deps, estado, texto) or compra_pela_quantidade(texto)
        ):
            return {"intent": "comprar"}
        if (
            deps.jornada
            and intencao in (None, "produto", "comprar")
            and _COMPRA_DA_OFERTA.match(sem_acento_minusculo(texto))
            and not nomeia_artigo(texto)
            and _ultima_oferta_valida(deps, estado) is not None
        ):
            # KAM-358 (achado 3): «quero esse», «sim, quero» ou «2» depois de um
            # artigo mostrado sao a compra desse artigo, e vao ao `cart_build`.
            return {"intent": "comprar"}
        # KAM-220. **Depois das regras, e so onde elas nao decidiram outra
        # coisa** (achado 2 da revisao): «quero falar com um humano, o total esta
        # errado» e um pedido de humano, e «qual e o total da minha encomenda?»
        # uma consulta. O «aceito» decide-se pela base, nunca pelo modelo: e o
        # ultimo pedido do cliente que diz se ha proposta para aceitar.
        if intencao in (None, "outro") and pediu_para_aceitar(texto):
            aceito = await _decidir_o_aceito(deps, estado)
            if aceito is not None:
                return aceito
        # Criterio 2: **uma conta, um desconto ou um total nunca se fazem**. A
        # frase vai ao `retrieve` como pergunta de preco; sem produto nomeado,
        # o do ultimo orcamento do cliente volta a oferecer-se ao dono.
        if intencao in (None, "produto", "preco_stock") and pediu_uma_conta(texto):
            anterior = await _ultimo_sob_consulta(deps, estado)
            if anterior is not None:
                return {"intent": "preco_stock", "orcamento": dict(anterior, negociacao=True)}
            if intencao is None:
                return {"intent": "preco_stock"}
        if intencao is None and deps.classificador is not None and not _sem_destino(estado):
            tenant_id = estado["tenant_id"]
            if not deps.degradacao.pode_chamar_o_llm(tenant_id):
                # O disjuntor fechou a porta entre o `ingest` e aqui — ou
                # abriu-a outro turno **deste tenant**. **Nao se chama**, e
                # degrada-se: a pergunta e `pode_chamar_o_llm` e nao «esta
                # aberto» porque e ela que consome a tentativa de meio-aberto.
                return _degradar(deps, estado, MOTIVO_BREAKER, botao, texto)
            decidido = False
            try:
                escolhida = await _chamar_o_classificador(deps.classificador, texto, estado)
            except ErroDeLlm as erro:
                # **A degradacao a meio do turno, e e o criterio 1.** O turno
                # **nao** falha e **nao** volta a fila: segue pelo caminho
                # deterministico e responde no mesmo turno.
                #
                # Apanha-se o `ErroDeLlm` e **mais nada**: um erro do
                # checkpointer ou da base sobe, porque nao e degradacao (§14,
                # linha do checkpointer indisponivel). Ver o `degradacao.py`.
                decidido = True
                motivo = deps.degradacao.registar_falha(tenant_id, erro)
                if motivo != MOTIVO_DESTINO:
                    return _degradar(deps, estado, motivo, botao, texto)
                # KAM-364: sem destino, a intencao e a das regras, como sem a flag.
                escolhida = None
            else:
                decidido = True
                deps.degradacao.registar_sucesso(tenant_id)
            finally:
                # **A tentativa de meio-aberto larga-se se ninguem a julgou**, e
                # e a correccao do achado C7. O `pode_chamar_o_llm` marcou-a como
                # entregue; se o classificador levantar algo que **nao** e um
                # `ErroDeLlm` — um erro da base, um defeito nosso —, a excepcao
                # sobe (e bem: nao e degradacao) mas o disjuntor ficava com a
                # tentativa pendurada pelo prazo da pausa. Nesse intervalo o
                # `aberto()` e falso, pelo que os turnos nasciam normais e
                # degradavam aqui com `motivo="breaker"` — um erro que nao e do
                # modelo a produzir turnos degradados contados como avaria dele.
                #
                # O `absolver` e exactamente isto: «a resposta chegou e **nao**
                # diz nada sobre a saude do backend». Nao toca na contagem.
                if not decidido:
                    deps.degradacao.absolver(tenant_id)
            # Um valor fora das nove **nao** entra no estado: o `r_intent`
            # mandava-o a `other` de qualquer maneira, e escrever no estado uma
            # intencao que o dicionario nao tem punha-a a viajar no checkpoint.
            intencao = escolhida if escolhida in INTENCOES else None
        return _com_motivo_de_humano({"intent": intencao or "outro"})

    return no


def _sem_destino(estado: Mapping[str, Any]) -> bool:
    """A guarda deste turno ja viu o modelo negado por destino (KAM-364)."""
    guarda = estado.get("guard")
    return isinstance(guarda, Mapping) and guarda.get("origem") == ORIGEM_SEM_DESTINO


def _intencao_da_opcao(botao: str) -> str | None:
    """A intencao que um id de opcao nosso abre — `menu:*`, ou `opt:`/`var:`/`qty:`
    do *select-first* (KAM-375) —, ou `None`.

    O *import* e no corpo pela razao do `_intencao_degradada`.
    """
    from .degradado.intencoes import intencao_da_opcao

    return intencao_da_opcao(botao)


def _opcao_do_turno(estado: Mapping[str, Any]) -> tuple[str, str] | None:
    """`(prefixo, valor)` do id de conjunto dinamico tocado neste turno, ou `None` (KAM-375)."""
    from .degradado.intencoes import opcao_seleccionada

    return opcao_seleccionada(_botao_do_turno(estado))


def _intencao_degradada(botao: str, texto: str) -> str:
    """A intencao sem LLM. **O `import` e no corpo e nao no topo.**

    E o idioma da casa — o `_valores_derivados` do `metricas.py`, o
    `pediu_cancelamento` deste modulo — e aqui e necessidade e nao estilo: o
    `degradado/intencoes.py` importa **este** ficheiro, pelo que um `import` no
    topo fechava o ciclo. Ver a nota do `degradado/intencoes.py`.
    """
    from .degradado.intencoes import intencao_sem_llm

    return intencao_sem_llm(botao, texto)


def _com_motivo_de_humano(delta: dict[str, Any]) -> dict[str, Any]:
    """Acrescenta o `handoff_motivo` quando a intencao e `humano`.

    **Existe porque havia tres saidas do `classify` a repetir a mesma regra**, e
    a quarta — a do modo degradado — ia ser a primeira a esquece-la: um cliente
    que toque `menu:humano` com o LLM em baixo ia a *handoff* **sem motivo**, e o
    `_resumo` que o colega recebe nomeia o motivo. Uma regra em quatro sitios e
    uma regra que vai divergir.
    """
    if delta.get("intent") == "humano":
        return dict(delta, handoff_motivo=MOTIVO_PEDIDO)
    return delta


def _degradar(
    deps: Dependencias,
    estado: Mapping[str, Any],
    motivo: str,
    botao: str,
    texto: str,
) -> dict[str, Any]:
    """O delta de um turno que degradou **a meio**: o motivo e a intencao.

    Promove a entrada deste turno na janela do detector de normal a degradada — o
    `ingest` ja o contou como normal, e o `turn_id` e o que impede os dois
    registos de valerem como dois turnos (ver o `registar_turno`).
    """
    deps.degradacao.registar_turno(estado["tenant_id"], estado["turn_id"], motivo)
    return _com_motivo_de_humano(
        {"degradado": {"motivo": motivo}, "intent": _intencao_degradada(botao, texto)}
    )


def retrieve(deps: Dependencias):
    """Linhas 18 e 19: a pesquisa, confrontada com o limiar do IDX.

    Com a jornada e a paginacao ligadas a resposta e paginada (KAM-356): cada pagina tem cinco
    ofertas, ate quinze no total, e o `search_catalog` leva o cursor pelo canal
    `paginacao` (fora dos args). Um `mais:{cursor}` continua a pagina; um cursor
    velho responde «a pesquisa expirou».
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        escolhida = _opcao_do_turno(estado)
        if escolhida is not None and escolhida[0] != PREFIXO_DE_QUANTIDADE:
            # KAM-375 (*select-first*): um resultado ou uma variante tocados numa
            # `lista` sao **esse** `sku`, e nao se pesquisa o rotulo. A leitura
            # confirma que o `sku` existe no catalogo deste *tenant*: o id volta
            # do canal, e um que o COM nao conhece sai pela aresta 19.
            lido = await _invocar(deps, estado, "get_price_stock", {"skus": (escolhida[1],)})
            if not lido.ok:
                return {"ofertas": (), "avisos": _avisos_com(estado, _aviso_do_erro(lido))}
            return {"ofertas": tuple(_oferta_crua(l) for l in (lido.data.get("linhas") or ())[:1])}
        paginar = deps.jornada and deps.paginacao
        e_ver_mais = paginar and _botao_do_turno(estado).startswith(PREFIXO_DE_MAIS)
        continuacao = _continuacao_valida(deps, estado) if e_ver_mais else None
        if e_ver_mais and continuacao is None:
            # KAM-356: «ver mais» velho ou expirado — nao reabre a pagina antiga.
            return {
                "ofertas": (),
                "avisos": _avisos_com(estado, PESQUISA_EXPIRADA),
                "paginacao": None,
            }
        if continuacao is not None:
            query = continuacao["query"]
            paginacao = {"cursor": continuacao["cursor"], "limite": LIMITE_DA_PAGINA}
            total_anterior = int(continuacao.get("total") or 0)
        else:
            query = _query_de(_texto_a_tratar(estado))
            paginacao = {"cursor": None, "limite": LIMITE_DA_PAGINA} if paginar else None
            total_anterior = 0
        resultado = await _invocar(
            deps, estado, "search_catalog", {"query": query}, paginacao=paginacao
        )
        anterior = estado.get("orcamento")
        if (
            isinstance(anterior, Mapping)
            and anterior.get("negociacao")
            and not _ha_candidatos(deps, resultado)
        ):
            # KAM-220: «e com dez por cento de desconto?» nao nomeia produto. O
            # do ultimo orcamento volta como oferta, e o `tools_read` completa-o
            # pelo `get_price_stock` — o modo **e o nome** vem do catalogo, e nao
            # daqui: a `OfferView` do COM traz o nome desde o KAM-331.
            return {
                "ofertas": (
                    {"sku": str(anterior["sku"]), "nome": "", "preco_tipo": "sob_consulta"},
                )
            }
        pergunta = resultado.data.get("pergunta") if resultado.ok else None
        acima = [
            candidato
            for candidato in (resultado.data.get("candidatos") or () if resultado.ok else ())
            if float(candidato.get("score", 0)) >= deps.limiar_idx
        ]
        # KAM-062: a normalizacao pede uma pergunta. O termo ambiguo e a moeda
        # estrangeira perguntam **sempre** — mostrar candidatos era escolher um
        # sentido, ou ignorar um tecto, em silencio. A palavra desconhecida so
        # pergunta se nada passou o limiar: com o lexico vazio, «quero comprar
        # arroz» tem duas palavras que a loja nao conhece, e a pesquisa
        # encontrou o arroz. O limiar decide aqui, e nao no executor, porque e
        # aqui que ele vive (achado 6 da revisao adversarial).
        if pergunta in PERGUNTAS_DO_IDX and not (pergunta == TERMO_DESCONHECIDO and acima):
            # Sem ofertas, o turno sai pela aresta 19 e o `unknown_reply` faz
            # **uma** pergunta.
            return {"ofertas": (), "avisos": _avisos_com(estado, pergunta)}
        if not resultado.ok:
            # O §7.3 da ao `retrieve` **duas** arestas e nenhuma e `handoff`:
            # uma falha do IDX sai pelo `unknown_reply`, com o texto de «nao
            # encontrei». Fica dito porque e uma avaria a parecer-se com uma
            # ausencia; esta registado nas dividas documentais, com credor.
            return {
                "ofertas": (),
                "avisos": _avisos_com(estado, _aviso_do_erro(resultado)),
            }
        delta: dict[str, Any] = {"ofertas": tuple(_oferta_crua(c) for c in acima)}
        if paginar:
            # KAM-356: o cursor da pagina seguinte (ou `None` no fim) — e o que o
            # `compose` le para mostrar, ou nao, o botao «ver mais».
            delta["paginacao"] = _proxima_continuacao(deps, query, resultado, total_anterior)
        return delta

    async def com_a_jornada(estado: dict[str, Any]) -> dict[str, Any]:
        delta = await no(estado)
        if deps.jornada:
            if "paginacao" not in delta:
                # KAM-356: um turno que nao listou (pergunta, falha, negociacao)
                # encerra a continuacao — um «ver mais» posterior ja nao e desta.
                delta = dict(delta, paginacao=None)
            if not delta.get("ofertas"):
                # KAM-358 (achado 4): uma pesquisa sem artigo larga o «esse»
                # anterior — o cliente mudou de assunto, e o «quero 2» seguinte
                # nao e da camisa.
                delta = dict(delta, ultima_oferta=None)
        return delta

    return com_a_jornada


def _continuacao_valida(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """A continuacao da paginacao, se o «ver mais» ainda vale (KAM-356).

    Vale quando o cursor do botao e **o mesmo** que a continuacao guardada espera
    (um «ver mais» de uma pagina ja passada, ou de uma pesquisa substituida, traz
    outro) e dentro do prazo do carrinho. Senao `None`, e o `retrieve` responde «a
    pesquisa expirou» sem reabrir a pagina antiga — a frescura do checkpointer
    presa ao thread que a calibracao assinada pede.
    """
    cont = estado.get("paginacao")
    if not isinstance(cont, Mapping) or not cont.get("cursor") or not cont.get("query"):
        return None
    botao = _botao_do_turno(estado)
    if cont["cursor"] != botao[len(PREFIXO_DE_MAIS) :]:
        return None
    if deps.relogio() - float(cont.get("em") or 0) > deps.ttl_do_carrinho_s:
        return None
    return dict(cont)


def _proxima_continuacao(
    deps: Dependencias, query: str, resultado: Any, total_anterior: int
) -> dict[str, Any] | None:
    """A continuacao a guardar depois de uma pagina, ou `None` (KAM-356).

    `None` quando nao ha pagina seguinte ou o total ja chegou ao tecto de quinze
    (tres paginas de cinco): e o que faz o `compose` nao mostrar «ver mais».
    """
    if not resultado.ok:
        return None
    n = len(resultado.data.get("candidatos") or ())
    novo_total = total_anterior + n
    proximo = resultado.data.get("proximo_cursor")
    if not (resultado.data.get("ha_mais") and proximo and novo_total < LIMITE_DO_TOTAL):
        return None
    return {"query": query, "cursor": proximo, "total": novo_total, "em": deps.relogio()}


def _ha_candidatos(deps: Dependencias, resultado: Any) -> bool:
    if not resultado.ok:
        return False
    return any(
        float(c.get("score", 0)) >= deps.limiar_idx
        for c in resultado.data.get("candidatos") or ()
    )


def _sem_vazios(linha: Mapping[str, Any]) -> dict[str, Any]:
    """Os campos da linha que dizem alguma coisa: um nome vazio nao apaga o da pesquisa."""
    return {chave: valor for chave, valor in linha.items() if valor not in (None, "")}


def tools_read(deps: Dependencias):
    """Linha 20: preco e stock das ofertas do turno, como *facts*."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        skus = tuple(o["sku"] for o in estado.get("ofertas") or ())
        if not skus:
            return {}
        resultado = await _com_retry(
            lambda: _invocar(deps, estado, "get_price_stock", {"skus": skus})
        )
        if not resultado.ok:
            return {"avisos": _avisos_com(estado, _aviso_do_erro(resultado))}
        por_sku = {linha["sku"]: linha for linha in resultado.data.get("linhas") or ()}
        # KAM-330: a linha **completa** a oferta e nao a substitui. Um campo vazio
        # da linha (um COM anterior ao KAM-331 nao trazia nome) deixava a oferta
        # com o nome vazio: a resposta saia «stg-carregador - » em staging.
        # KAM-357: a imagem e a da pesquisa; a linha do preco nao a substitui.
        ofertas = tuple(
            _oferta_crua(
                {**o, **_sem_vazios(por_sku.get(o["sku"], {})), "media_ref": o.get("media_ref")}
            )
            for o in estado.get("ofertas") or ()
        )
        return {"facts": tuple(resultado.facts), "ofertas": ofertas}

    return no


def cart_build(deps: Dependencias):
    """Linhas 21 e 22: o carrinho do primeiro turno da compra.

    KAM-426: uma quantidade que nao se percebe **pergunta-se**, e o turno nao leva
    carrinho; sem quantidade nenhuma e uma unidade, e o resumo mostra-a.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        delta = await _carrinho(estado)
        if (
            not deps.jornada
            and "ultima_oferta" not in delta
            and _pergunta_da_quantidade(deps, estado) is not None
        ):
            # A pergunta ficou respondida, ou o cliente nomeou outro artigo.
            delta = dict(delta, ultima_oferta=None)
        return delta

    async def _carrinho(estado: dict[str, Any]) -> dict[str, Any]:
        escolhida = _opcao_do_turno(estado)
        if escolhida is not None and escolhida[0] == PREFIXO_DE_QUANTIDADE:
            # KAM-375 (*select-first*): uma quantidade tocada numa `lista` e a
            # compra do artigo mostrado, com o `n` do id — nem pesquisa, nem
            # quantidade lida do rotulo.
            # shortcut: o `qty:{n}` nao leva o `sku` (dicionario §3.35), pelo que
            # o toque numa lista velha aplica-se a `ultima_oferta`, que um artigo
            # mostrado depois substitui; o carrinho diz o nome e o `propose_cart`
            # confere o stock antes do `confirm:`. Revê-se se o §3.35 der ao
            # `qty:` o `sku` (`qty:{sku}:{n}`).
            anterior = _ultima_oferta_valida(deps, estado)
            if anterior is None:
                return {"avisos": _avisos_com(estado, ARTIGO_EM_FALTA)}
            return await _carrinho_de(deps, estado, anterior, int(escolhida[1]))
        texto = _texto_a_tratar(estado)
        perguntado = _pergunta_da_quantidade(deps, estado)
        if perguntado is not None and _so_fala_do_artigo(texto, perguntado["nome"]):
            # A resposta ao «quantas unidades?». **Nao se pesquisa**: «200» encontrava o
            # «Caderno 200 folhas».
            leitura = ler_quantidade(texto, perguntado["nome"], resposta=True)
            if leitura.valor is None:
                return _perguntar_a_quantidade(deps, estado, perguntado, leitura)
            return await _carrinho_de(deps, estado, perguntado, leitura.valor)
        pesquisa = await _invocar(
            deps, estado, "search_catalog", {"query": _query_de(texto)}
        )
        if not pesquisa.ok:
            return {"avisos": _avisos_com(estado, _aviso_do_erro(pesquisa))}
        candidatos = [
            c
            for c in pesquisa.data.get("candidatos") or ()
            if float(c.get("score", 0)) >= deps.limiar_idx
        ]
        if not candidatos and deps.jornada and not nomeia_artigo(texto):
            # KAM-358: «quero comprar 1» pesquisava a frase inteira e dizia que o
            # artigo nao existia. Sem artigo nomeado, e o da oferta anterior; sem
            # ela, pergunta-se qual — «nao me disse qual» nao e «nao existe».
            anterior = _ultima_oferta_valida(deps, estado)
            if anterior is None:
                return {"avisos": _avisos_com(estado, ARTIGO_EM_FALTA)}
            candidatos = [anterior]
        if not candidatos:
            delta = {"avisos": _avisos_com(estado, NOT_FOUND)}
            if deps.jornada:
                # Achado 4: o cliente nomeou outro artigo; «esse» ja nao e o de antes.
                delta["ultima_oferta"] = None
            return delta
        escolhido = candidatos[0]
        # Com o nome do artigo: o «13» de «quero o iPhone 13» e dele, e nao unidades.
        leitura = ler_quantidade(texto, str(escolhido.get("nome") or ""))
        if leitura.duvida and escolhido.get("preco_tipo") != "sob_consulta":
            # Um `sob_consulta` nao vai a carrinho, e perguntar era prometer que ia.
            return _perguntar_a_quantidade(deps, estado, escolhido, leitura)
        return await _carrinho_de(deps, estado, escolhido, leitura.valor or 1)

    return no


#: Os avisos que se dizem **depois** do artigo, porque esperam um numero.
_PERGUNTAS_DA_QUANTIDADE: Final = (QUANTIDADE_EM_FALTA, QUANTIDADE_ACIMA_DO_MAXIMO)


def _perguntar_a_quantidade(
    deps: Dependencias,
    estado: Mapping[str, Any],
    escolhido: Mapping[str, Any],
    leitura: Leitura,
) -> dict[str, Any]:
    """O artigo e a pergunta, sem carrinho (KAM-426).

    O carrinho anterior, se o houver, fica como estava: o botao dele diz o que ele leva.
    """
    return {
        "ofertas": (_oferta_crua(escolhido),),
        "avisos": _avisos_com(
            estado, QUANTIDADE_ACIMA_DO_MAXIMO if leitura.acima else QUANTIDADE_EM_FALTA
        ),
        "ultima_oferta": _por_dizer_a_quantidade(deps, escolhido),
    }


async def _carrinho_de(
    deps: Dependencias, estado: Mapping[str, Any], escolhido: Mapping[str, Any], quantidade: int
) -> dict[str, Any]:
    """O carrinho de `quantidade` do artigo `escolhido` (linha 21), ou o aviso."""
    itens = ({"sku": escolhido["sku"], "qty": quantidade},)
    proposta, rascunho = await _propor_o_carrinho(deps, estado, itens)
    if not proposta.ok:
        # Um `OUT_OF_STOCK` ou um `PRICE_CHANGED` **nao** e um carrinho: a
        # oferta fica no estado para o `compose` poder nomear o artigo e o
        # aviso diz o que aconteceu. E a linha 21 — «carrinho criado, **ou**
        # item sem stock/preco alterado (explicacao)».
        aviso = _aviso_do_erro(proposta)
        delta = {
            "ofertas": (_oferta_crua(escolhido),),
            "avisos": _avisos_com(estado, aviso),
        }
        if aviso == OUT_OF_STOCK and quantidade > 1:
            # KAM-426: quem pediu 200 e nao ha responde com outro numero. Se nem uma ha,
            # perguntar outra vez era um ciclo.
            delta["ultima_oferta"] = _por_dizer_a_quantidade(deps, escolhido)
        return delta
    carrinho = _carrinho_da_proposta(deps, proposta, rascunho, (_oferta_crua(escolhido),))
    if carrinho is None:
        # Um carrinho sem *fact* `total` nao se pode citar e o `compose` nao
        # tem como mostrar o valor. Trata-se como recusa do backend, em vez
        # de se inventar um total.
        return {"avisos": _avisos_com(estado, VALIDATION_ERROR)}
    return {"ofertas": (_oferta_crua(escolhido),), **carrinho}


async def _propor_o_carrinho(
    deps: Dependencias,
    estado: Mapping[str, Any],
    itens: tuple[Mapping[str, Any], ...],
) -> tuple[Any, dict[str, Any]]:
    """O `propose_cart` dos `itens`, e o rascunho com que se propos.

    Partilhado pelo `cart_build` e pelos dois sitios que o KAM-290 faz mostrar
    o carrinho outra vez (`_o_carrinho_outra_vez`): a regra do preco que mudou
    e uma so, e duas copias dela eram dois botoes a divergir.
    """
    # O rascunho do §6.3 **antes** da chamada, e nao depois: e dele que o COM
    # deriva a `intent_key`, e o executor recebe-o pelo canal do
    # `Pedido.rascunho` em vez de pelos argumentos. Ver o `rascunho_do_turno`.
    agora = deps.relogio()
    rascunho = rascunho_do_turno(estado, itens, agora)
    proposta = await _propor(deps, estado, itens, rascunho)
    if _mudou_o_total(estado, rascunho, proposta):
        # KAM-283. O mesmo rascunho com outro total: o `cart_id` deriva da
        # identidade e nao do preco, e sem isto o botao da mensagem antiga
        # confirmava ao preco novo. Larga-se o rascunho e propoe-se um novo. A
        # `draft_version` nao sobe por preco: o §6.3 nao o escreve.
        rascunho = rascunho_do_turno(dict(estado, cart=None), itens, agora)
        proposta = await _propor(deps, estado, itens, rascunho)
    return proposta, rascunho


def _carrinho_da_proposta(
    deps: Dependencias,
    proposta: Any,
    rascunho: Mapping[str, Any],
    ofertas: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """O `cart`, os *facts* e o `stage` de uma proposta aceite; `None` sem `total`."""
    total = next((f for f in proposta.facts if f.kind == "total"), None)
    if total is None:
        return None
    return {
        "facts": tuple(proposta.facts),
        "cart": {
            "cart_id": proposta.data["cart_id"],
            "items": tuple(proposta.data.get("items") or ()),
            "total_fact_id": total.fact_id,
            # **O numero do backend, guardado, e nao um que o no some.** O
            # `createOrder` do §6.3 precisa do total que o cliente
            # confirmou para medir o `PRICE_CHANGED`, e o que o botao cita e
            # este. Guardar o valor do *fact* nao e o modelo a somar (ADR-007):
            # e o no a lembrar-se do que o backend devolveu.
            "total_minor": int(total.value),
            "expira_at": deps.relogio() + deps.ttl_do_carrinho_s,
            # KAM-426: o que o carrinho leva, para o `_o_carrinho_outra_vez` o dizer com
            # o nome e a quantidade. Sem a imagem, que nao volta.
            "ofertas": tuple(
                {chave: o[chave] for chave in ("sku", "nome", "preco_tipo")} for o in ofertas
            ),
            # O rascunho do §6.3, para o `create_order` do turno seguinte o
            # reenviar **igual**: mesma `intent_key`, uma encomenda.
            **rascunho,
        },
        "stage": "awaiting_confirm",
    }


async def _o_carrinho_outra_vez(
    deps: Dependencias, estado: Mapping[str, Any], aviso: str
) -> dict[str, Any]:
    """KAM-290. O `aviso`, e o carrinho do estado proposto outra vez no COM.

    **Proposto outra vez, e nao lido do *checkpoint*.** O `total` do turno em
    que nasceu nao tem *fact* neste turno (§5.3: «so deste turno»), e mostra-lo
    era citar um numero sem proveniencia (ADR-007). A proposta devolve um *fact*
    novo, e e o `_propor_o_carrinho` que decide o botao: ao mesmo preco, o
    mesmo rascunho e o mesmo `cart_id`; a outro, rascunho novo e `cart_id` novo
    — e o botao da mensagem antiga deixa de citar o carrinho.

    Se a proposta falha, o turno diz o aviso e o erro dela, e nao mostra
    carrinho nenhum: o `compose` escolhe entao a frase que nao o promete. O
    `cart` e o `stage` do estado ficam como estavam.

    **Um carrinho com a criacao incerta nao se propoe outra vez.** Se o
    `criar_pedido` caiu por `UPSTREAM_*`, a encomenda pode ter nascido no COM
    sem o AGR o saber; e o `createOrder` mede o preco **antes** de ler o recibo
    da intencao (`03` §6.3), pelo que um preco mudado devolve `PRICE_CHANGED`
    em vez da encomenda que ja existe. Repropor dava um rascunho novo e um botao
    que criava a segunda. Achado P1 da revisao adversarial.
    """
    carrinho = estado.get("cart") or {}
    itens = tuple(carrinho.get("linhas") or ())
    if not itens or carrinho.get("criacao_incerta"):
        return {"avisos": _avisos_com(estado, aviso)}
    proposta, rascunho = await _propor_o_carrinho(deps, estado, itens)
    if not proposta.ok:
        return {"avisos": _avisos_com(estado, aviso, _aviso_do_erro(proposta))}
    # Um carrinho de antes do KAM-426 nao as traz, e mostra-se so com o total.
    ofertas = tuple(carrinho.get("ofertas") or ())
    novo = _carrinho_da_proposta(deps, proposta, rascunho, ofertas)
    if novo is None:
        return {"avisos": _avisos_com(estado, aviso, VALIDATION_ERROR)}
    if all(rascunho[c] == carrinho.get(c) for c in ("draft_id", "draft_version")):
        # **O mesmo rascunho guarda o `cart_id` que ja tinha**, e e o do botao que
        # o cliente tem na mensagem. O COM deriva-o por HMAC com um anel de dois
        # segredos (`orders/intents.ts`): depois de uma rotacao, a mesma proposta
        # da outro `cart_id`, e o botao do carrinho a espera deixava de o citar.
        # O COM continua a aceitar o antigo pelo `cartIdValido`.
        novo["cart"]["cart_id"] = carrinho["cart_id"]
    # A outro preco, o turno diz tambem que o preco mudou: a frase do
    # `STALE_CONFIRMATION` sozinha mostrava um valor novo sem o dizer.
    mudou = novo["cart"]["total_minor"] != carrinho.get("total_minor")
    return {"avisos": _avisos_com(estado, aviso, *((PRICE_CHANGED,) if mudou else ())), "ofertas": ofertas, **novo}


async def _propor(
    deps: Dependencias,
    estado: Mapping[str, Any],
    itens: tuple[Mapping[str, Any], ...],
    rascunho: Mapping[str, Any],
) -> Any:
    """O `propose_cart` com o rascunho dado e a repeticao do §6.5."""
    return await _com_retry(
        lambda: _invocar(
            deps, estado, "propose_cart", {"items": itens}, rascunho=rascunho
        )
    )


def _mudou_o_total(
    estado: Mapping[str, Any], rascunho: Mapping[str, Any], proposta: Any
) -> bool:
    """Se a proposta repete o rascunho do carrinho anterior com outro total."""
    anterior = estado.get("cart") or {}
    if not proposta.ok or any(
        anterior.get(campo) != rascunho[campo] for campo in ("draft_id", "draft_version")
    ):
        return False
    total = next((f for f in proposta.facts if f.kind == "total"), None)
    return total is not None and int(total.value) != anterior.get("total_minor")


def confirm_gate(deps: Dependencias):
    """Linhas 23 e 24: as tres perguntas do criterio 4, e as tres por `and`.

    **Nao se devolve qual delas falhou** — a mensagem ao cliente e a mesma, e
    dizer qual era um oraculo, pela razao que o `Confirmation.autoriza` do
    KAM-028 ja tinha escrito.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        carrinho = estado.get("cart")
        botao = _botao_do_turno(estado)
        no_estagio = estado.get("stage") == "awaiting_confirm"
        cita_o_carrinho = (
            isinstance(carrinho, Mapping)
            and bool(carrinho.get("cart_id"))
            and botao == f"{PREFIXO_DE_CONFIRMACAO}{carrinho['cart_id']}"
        )
        esta_valido = (
            isinstance(carrinho, Mapping)
            and float(carrinho.get("expira_at", 0)) > deps.relogio()
        )
        if no_estagio and cita_o_carrinho and esta_valido:
            return {}
        if cita_o_carrinho and carrinho.get("draft_gasto") == estado["turn_id"]:
            # KAM-283. **O mesmo turno, repetido**: o *job* volta a fila quando o
            # envio falha, e o `create_order` deste `turn_id` ja correu. Segue, e as
            # duas idempotencias (a da TLS pelo `cart_id`, a do COM pela intencao)
            # devolvem a encomenda que nasceu. Recusar dizia ao cliente que a
            # confirmacao nao valia, e a recompra dava a segunda encomenda. Um toque
            # novo no mesmo botao e outro `turn_id`, e continua recusado.
            return {}
        # KAM-220. O botao `confirm:{oferta}` do orcamento oferecido no turno
        # anterior: as mesmas duas perguntas — cita-o, e esta dentro da validade.
        # O contacto e o turno sao os do `Confirmation` que o `quote_request`
        # constroi, e o passo 4 confronta-os.
        oferecido = estado.get("orcamento_oferecido")
        if (
            isinstance(oferecido, Mapping)
            and oferecido.get("oferta")
            and botao == f"{PREFIXO_DE_CONFIRMACAO}{oferecido.get('oferta')}"
            and float(oferecido.get("expira_at", 0)) > deps.relogio()
        ):
            return {"orcamento_oferecido": dict(oferecido, tocado_em=estado["turn_id"])}
        if no_estagio and esta_valido:
            # KAM-290. **Ha um carrinho valido a espera, e o botao nao e o dele**:
            # e o de uma mensagem anterior. O botao velho e recusado, e o carrinho
            # que esta a espera fica — o `stage` continua em `awaiting_confirm`, e
            # mostra-se outra vez, com o total e o botao revalidados no COM. Largar
            # o `stage` aqui recusava tambem o botao do carrinho novo.
            #
            # **Nao reabre o duplo toque**: um segundo toque no botao que ja criou
            # a encomenda encontra `awaiting_payment` (o `create_order` muda-o, no
            # mesmo passo em que gasta o rascunho), e cai na recusa de baixo.
            return await _o_carrinho_outra_vez(deps, estado, STALE_CONFIRMATION)
        # O `stage` volta a `browsing`: sem isso, um segundo toque encontrava
        # `awaiting_confirm` outra vez e o unico obstaculo passava a ser o
        # `cart_id` — e dois toques no **mesmo** botao citam o mesmo carrinho.
        return {"avisos": _avisos_com(estado, STALE_CONFIRMATION), "stage": "browsing"}

    return no


def create_order(deps: Dependencias):
    """Linhas 25 e 26: a tool `money`, com o botao que o cliente tocou."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        carrinho = estado.get("cart") or {}
        confirmacao = Confirmation(
            # **O botao que o cliente tocou, e nao um reconstruido do carrinho.**
            # Reconstrui-lo fazia o passo 4 do `invoke` comparar o `cart_id`
            # consigo mesmo e dar sempre verdadeiro — a verificacao da
            # confirmacao ficava decorativa, que e o pior defeito possivel numa
            # tool `money`.
            botao=_botao_do_turno(estado),
            contact_id=estado["contact_id"],
            turn_id=estado["turn_id"],
        )
        # **O mesmo rascunho do turno do carrinho, lido do *checkpoint*.** E isto
        # que faz do duplo toque uma encomenda: o `draft_id` e a `draft_version`
        # sao os que o `cart_build` guardou, pelo que a `intent_key` que o COM
        # deriva e a mesma — e a segunda chamada encontra o recibo da primeira.
        # Derivar aqui um rascunho novo era dar a cada re-execucao do no uma
        # intencao nova, que e exactamente o defeito que o §6.3 fecha.
        rascunho = {
            "draft_id": carrinho.get("draft_id"),
            "draft_version": carrinho.get("draft_version"),
            "entrega_modo": carrinho.get("entrega_modo") or ENTREGA_DO_PILOTO,
            "linhas": tuple(carrinho.get("linhas") or ()),
            "total_esperado_minor": carrinho.get("total_minor"),
        }
        resultado = await _com_retry(
            lambda: _invocar(
                deps,
                estado,
                "criar_pedido",
                {"cart_id": carrinho.get("cart_id", "")},
                confirmacao=confirmacao,
                chave=chave_do_turno(estado),
                rascunho=rascunho,
            )
        )
        if not resultado.ok and _aviso_do_erro(resultado) == PRICE_CHANGED:
            # KAM-290. O preco mudou entre a proposta e a confirmacao: o §6.5
            # (`docs/tecnica/02`) manda «novo `propose_cart`». O carrinho
            # proposto outra vez leva o valor novo num *fact* deste turno e, se
            # o total mudou, um `cart_id` novo: o botao da mensagem antiga deixa
            # de o citar.
            delta = await _o_carrinho_outra_vez(deps, estado, PRICE_CHANGED)
            if any(a in (UPSTREAM_TIMEOUT, UPSTREAM_DOWN) for a in delta["avisos"]):
                # A proposta caiu por `UPSTREAM_*` e a aresta 26 leva a
                # *handoff*: com o motivo, como o ramo de baixo.
                delta["handoff_motivo"] = MOTIVO_UPSTREAM
            return delta
        if not resultado.ok:
            delta = {"avisos": _avisos_com(estado, _aviso_do_erro(resultado))}
            if _e_upstream(resultado):
                delta["handoff_motivo"] = MOTIVO_UPSTREAM
                # A encomenda pode ter nascido no COM sem o AGR o saber: o
                # carrinho fica marcado, e nao se propoe outra vez (KAM-290).
                if carrinho:
                    delta["cart"] = {**carrinho, "criacao_incerta": True}
            return delta
        # O `stage` passa a `awaiting_payment` **e o carrinho fica**: o `compose`
        # precisa do `total_fact_id` para mostrar o valor, e um segundo toque e
        # barrado pelo estagio e nao pela ausencia do carrinho.
        #
        # **E o rascunho fica marcado como gasto**, que e o que faz a recompra
        # funcionar: sem isto, a mesma frase outra vez na mesma conversa reusava
        # o `draft_id` e a `draft_version` — as linhas nao mudaram — e o COM
        # devolvia o recibo desta encomenda em vez de criar outra. Ver o
        # `rascunho_do_turno` para a medicao. **O carrinho inteiro fica**, com o
        # `cart_id` e o `total_fact_id`: o que se marca e o rascunho, nao o
        # carrinho, e e por isso que o duplo toque continua barrado pelo `stage`.
        return {
            "stage": "awaiting_payment",
            # O `turn_id` que o gastou, e nao `True`: e por ele que o `confirm_gate`
            # distingue a repeticao do mesmo turno de um toque novo.
            "cart": {**carrinho, "draft_gasto": estado["turn_id"]},
            # A marca do turno que cria: o `get_order_status` tambem devolve o
            # `order_id`, e uma pergunta pelo estado nao e um pedido registado.
            "draft": {"dados": {**dict(resultado.data), "pedido_criado": True}},
        }

    return no


def quote_request(deps: Dependencias):
    """Arestas 46 e 47 (KAM-220): o `request_quote`, com o botao que o cliente tocou.

    **O botao do turno, e nao um reconstruido do `sku`**, pela razao do
    `create_order`: reconstrui-lo fazia o passo 4 comparar o `sku` consigo
    mesmo. O pedido e idempotente na base (dez minutos, por contacto e `sku`), e
    por isso um segundo toque devolve o mesmo pedido e a mesma frase.

    **Nenhum caminho daqui diz um valor**: o aviso e o de «pedi ao dono», ou o de
    «nao consegui», e o preco chega numa proposta a parte.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        oferecido = dict(estado.get("orcamento_oferecido") or {})
        tocado = _botao_do_turno(estado)
        confirmacao = Confirmation(
            botao=tocado,
            contact_id=estado["contact_id"],
            turn_id=estado["turn_id"],
        )
        argumentos: dict[str, Any] = {
            "oferta": str(oferecido.get("oferta") or ""),
            "sku": str(oferecido.get("sku") or ""),
        }
        if oferecido.get("quantidade") is not None:
            argumentos["quantidade"] = oferecido["quantidade"]
        resultado = await _com_retry(
            lambda: _invocar(
                deps,
                estado,
                "request_quote",
                argumentos,
                confirmacao=confirmacao,
                chave=chave_do_turno(estado),
            )
        )
        aviso = ORCAMENTO_PEDIDO if resultado.ok else ORCAMENTO_INDISPONIVEL
        return {"avisos": _avisos_com(estado, aviso)}

    return no


#: O «paguei» do cliente (KAM-318), sobre o texto sem acentos. **Curto de
#: proposito**: e a forma da declaracao, e e a base que decide se ha cobranca
#: manual a declarar. «Como faco o pagamento?» nao e declaracao.
_DECLARACAO: Final = re.compile(
    r"\b(?:paguei|transferi|transferimos|depositei|"
    r"fiz (?:a|o|uma|um) (?:transferencia|pagamento|deposito))\b"
)
_NAO_E_AGORA: Final = re.compile(r"\b(?:quando|amanha|vou|vamos)\b")
#: Uma oracao com o sinal que a fecha, para o «?» ser so dela.
_ORACOES: Final = re.compile(r"[^.,;!?\n]+[.,;!?]*")
_NAO_DECLARACAO: Final = re.compile(r"\bnao\s+(?:\w+\s+)?(?:paguei|pagamos|transferi|depositei|fiz)\b")

#: Um `numero_publico` no texto (`CLASSE_DO_NUMERO` da revisao `0030`, oito
#: caracteres). Um falso positivo nao escolhe nada: o executor so o usa se casar
#: um pedido do proprio contacto. Sem hifen a volta: `ORC-ABCDEFGH` e um orcamento.
_NUMERO_DO_PEDIDO: Final = re.compile(r"(?<![\w-])([0-9A-HJKMNP-TV-Z]{8})(?![\w-])")


#: Uma frase sobre pagar (emenda ao KAM-318, achado 3): o que distingue «quero
#: pagar o X» de «quero o X» quando as regras dao `produto` a ambas.
_FALA_DE_PAGAR: Final = re.compile(r"\bpag")


def numero_do_pedido(texto: str, *, perguntado: bool = False) -> str | None:
    """O `numero_publico` que o cliente escreveu, ou `None` (KAM-426).

    Oito letras do alfabeto dele tambem fazem uma palavra («chegaram»), e oito algarismos um
    telefone ou uma data. Vale o que mistura letras e algarismos; depois, um so de letras em
    maiusculas numa frase que as nao tem todas; e, na resposta a nossa pergunta
    (`perguntado`), qualquer um que venha sozinho.

    shortcut: um numero sem algarismos (cerca de um em vinte) em minusculas a meio de uma
    frase, ou numa frase toda em maiusculas, nao se reconhece, e o cliente ouve a pergunta da
    referencia. Revê-se se a
    medicao em `staging` mostrar que acontece.
    """
    maiusculas = texto.upper()
    achados = list(_NUMERO_DO_PEDIDO.finditer(maiusculas))
    for achado in achados:
        numero = achado.group(1)
        if re.search(r"\d", numero) and re.search(r"[A-Z]", numero) and not _VALOR_EM_KZ.match(numero):
            return numero
    for achado in achados:
        numero = achado.group(1)
        resto = texto[: achado.start()] + texto[achado.end() :]
        if perguntado and not re.search(r"\w", resto):
            return numero
        if texto[achado.start() : achado.end()].isupper() and re.search(r"[a-z]", resto) and numero.isalpha():
            return numero
    return None


#: «12500KZS» tem a forma de um numero publico, e e dinheiro.
_VALOR_EM_KZ: Final = re.compile(r"\d+(?:KZS?|AKZ)$")


def _perguntamos_a_referencia(estado: Mapping[str, Any]) -> bool:
    """Se a ultima resposta nossa pediu a referencia, ou disse que a dada nao serve."""
    ultima = _ultima_resposta(estado)
    return any(
        FRASE_DO_AVISO[aviso] in ultima for aviso in (REFERENCIA_EM_FALTA, PEDIDO_NAO_ENCONTRADO)
    )


def da_o_numero_do_pedido(estado: Mapping[str, Any], texto: str, intencao: str | None) -> bool:
    """Se a mensagem da o numero de um pedido, sozinho ou com cortesia a volta.

    Sem a nossa pergunta, so onde as regras nao viram outra coisa: «quero o WH1000XM» e um
    produto.
    """
    perguntado = _perguntamos_a_referencia(estado)
    return (perguntado or intencao != "produto") and numero_do_pedido(
        texto, perguntado=perguntado
    ) is not None


def declarou_pagamento(texto: str) -> bool:
    """Se o cliente disse que pagou, por palavras (KAM-318)."""
    from ...validador.normalizacao import sem_acento

    normalizado = sem_acento(texto.lower())
    # Achado 4 da revisao adversarial: uma pergunta («ja paguei?», «quando fiz o
    # pagamento?») nao e declaracao, nem o que ainda se vai fazer. Decide-se por
    # oracao: «ja paguei, pode confirmar?» declara.
    return any(
        _DECLARACAO.search(oracao)
        and not oracao.endswith("?")
        and not _NAO_E_AGORA.search(oracao)
        and not _NAO_DECLARACAO.search(oracao)
        for oracao in _ORACOES.findall(normalizado)
    )


def _pedido_por_escolher(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> str | None:
    """O numero que responde a um «qual pedido?» do turno anterior, ou `None`.

    So com a flag, so com a pergunta guardada no prazo do carrinho, e so com um
    `numero_publico` no texto. O numero nao escolhe nada por si: o `declarar`
    so o usa se casar uma cobranca manual **do proprio contacto**.
    """
    if not deps.paguei_escolhe_o_pedido:
        return None
    pergunta = estado.get("pedido_por_escolher")
    if not isinstance(pergunta, Mapping):
        return None
    if deps.relogio() - float(pergunta.get("em") or 0) > deps.ttl_do_carrinho_s:
        return None
    achado = _NUMERO_DO_PEDIDO.search(texto.upper())
    return achado.group(1) if achado is not None else None


async def _declarar_pagamento(
    deps: Dependencias, estado: Mapping[str, Any], texto: str, *, so_o_pedido: bool = False
) -> dict[str, Any] | None:
    """O «paguei» a `declarar_pagamento`, ou `None` se o turno segue o fluxo de sempre.

    Com `so_o_pedido` o turno e a resposta a um «qual pedido?», sem «paguei»: um
    `qual_pedido` outra vez quer dizer que a referencia nao e de nenhum pedido do
    contacto a espera, e o turno segue o fluxo de sempre em vez de perguntar de
    novo.

    **Por regra, e nao pelo modelo**, como o «aceito» do orcamento: a declaracao
    e um acto de pagamento, e as palavras que a dizem ja trazem o turno ao
    `order_status` pelas regras do `classify` (`pagamento_estado`, ou
    `encomenda` com a referencia). Sem cobranca manual (`NOT_FOUND`) ou sem a
    tool ligada, segue a consulta de sempre: um «paguei» por referencia
    Multicaixa nao e deste caminho.
    """
    argumentos: dict[str, Any] = {}
    pedido = numero_do_pedido(texto, perguntado=so_o_pedido)
    if pedido is None:
        achado = _NUMERO_DO_PEDIDO.search(texto.upper())
        pedido = achado.group(1) if achado is not None else None
    if pedido is not None:
        argumentos["pedido"] = pedido
    resultado = await _com_retry(
        lambda: _invocar(deps, estado, "declarar_pagamento", argumentos, chave=chave_do_turno(estado))
    )
    if resultado.ok:
        desfecho = resultado.data.get("desfecho")
        if desfecho == QUAL_PEDIDO and not so_o_pedido:
            delta: dict[str, Any] = {"avisos": _avisos_com(estado, PAGAMENTO_QUAL_PEDIDO)}
            if deps.paguei_escolhe_o_pedido:
                delta["pedido_por_escolher"] = {"em": deps.relogio()}
            return delta
        if desfecho == JA_PAGO:
            # So nasce com a flag (`declarar`), e fecha a pergunta como o declarado.
            # O estado que a tool leu vai no `draft.dados`: e o que a guarda de
            # saida aceita como evento para a frase dizer «pago».
            return {
                "avisos": _avisos_com(estado, PAGAMENTO_JA_PAGO),
                "pedido_por_escolher": None,
                "draft": {"dados": {"estado": resultado.data.get("estado")}},
            }
        if desfecho in (DECLARADO, JA_DECLARADO):
            declarado: dict[str, Any] = {"avisos": _avisos_com(estado, PAGAMENTO_DECLARADO)}
            if deps.paguei_escolhe_o_pedido:
                declarado["pedido_por_escolher"] = None
            return declarado
        return None
    if getattr(resultado.error, "codigo", "") in (NOT_FOUND, TOOL_NOT_ALLOWED, ENTITLEMENT_DENIED):
        return None
    return {"avisos": _avisos_com(estado, _aviso_do_erro(resultado))}


def order_status(deps: Dependencias):
    """Linha 27: o estado de uma encomenda do **proprio** contacto (§6.2).

    KAM-318: um «paguei» declara primeiro o pagamento manual
    (`_declarar_pagamento`), e so sem cobranca manual segue a consulta.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        delta = await _estado_ou_declaracao(estado)
        if estado.get("pedido_por_escolher") and "pedido_por_escolher" not in delta:
            # A pergunta vale um turno: o que nao a respondeu larga-a.
            delta = dict(delta, pedido_por_escolher=None)
        if estado.get("input_kind") != "interactive" and _separar_o_pedido_da_compra(
            _separar_o_cancelamento(estado)[1]
        )[0]:
            delta = dict(
                delta,
                avisos=_avisos_com(
                    {"avisos": delta.get("avisos") or estado.get("avisos")}, COMPRA_POR_REPETIR
                ),
            )
        return delta

    async def _estado_ou_declaracao(estado: dict[str, Any]) -> dict[str, Any]:
        texto = _texto_a_tratar(estado)
        declarou = declarou_pagamento(texto)
        respondeu = not declarou and _pedido_por_escolher(deps, estado, texto) is not None
        if (declarou or respondeu) and "declarar_pagamento" in tuple(deps.tools_permitidas):
            declarado = await _declarar_pagamento(deps, estado, texto, so_o_pedido=respondeu)
            if declarado is not None:
                return declarado
        # KAM-426: primeiro o numero publico, que e o que o cliente tem na mensagem do
        # pagamento. O COM aceita-o no lugar do `order_id`.
        referencia = numero_do_pedido(texto, perguntado=_perguntamos_a_referencia(estado))
        if referencia is None:
            achado = _REFERENCIA.search(texto)
            referencia = achado.group(1) if achado is not None else None
        if referencia is None:
            # **«Nao me disse qual» nao e «nao existe»**, e a primeira versao
            # confundia os dois: devolvia `NOT_FOUND`, e o `compose` dizia «Nao
            # encontrei esse **artigo** no **catalogo** da loja» a quem pediu o
            # estado de um pedido. A revisao adversarial mediu a consequencia
            # (achado C2): com o menu do modo deterministico, o texto do turno de
            # um toque **e** o identificador do botao — que nao tem referencia
            # nenhuma —, pelo que a capacidade «estado do pedido» do criterio 2
            # era inalcancavel pelo menu, e sem saida.
            #
            # A correccao e um aviso proprio, e vale nos **dois** modos: o
            # cliente ouve a pergunta em vez de uma frase de catalogo.
            return {"avisos": _avisos_com(estado, REFERENCIA_EM_FALTA)}
        resultado = await _com_retry(
            lambda: _invocar(
                deps, estado, "get_order_status", {"order_id": referencia}
            )
        )
        if not resultado.ok:
            aviso = _aviso_do_erro(resultado)
            if aviso in (NOT_FOUND, VALIDATION_ERROR):
                # O `NOT_FOUND` fala de um artigo, e isto e um pedido; uma referencia sem a
                # forma de nenhum e, para o cliente, a mesma coisa.
                aviso = PEDIDO_NAO_ENCONTRADO
            return {"avisos": _avisos_com(estado, aviso)}
        return {"draft": {"dados": dict(resultado.data)}}

    return no


def tools_info(deps: Dependencias):
    """Linha 27: horario, morada e Plus Code (§6.2, a unica tool ligada)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        resultado = await _com_retry(lambda: _invocar(deps, estado, "get_store_info", {}))
        if not resultado.ok:
            return {"avisos": _avisos_com(estado, _aviso_do_erro(resultado))}
        return {"draft": {"dados": dict(resultado.data)}}

    return no


def _e_upstream(resultado: Any) -> bool:
    return bool(
        resultado.error is not None
        and resultado.error.codigo in (UPSTREAM_TIMEOUT, UPSTREAM_DOWN)
    )


# ----------------------------------------------------------------- o compose


def _apresentacao(deps: Dependencias, estado: Mapping[str, Any] | None = None) -> str:
    """A frase que identifica o assistente automatico da loja (criterio 8, §8.4).

    **O nome e o `tenants.nome` do turno** (KAM-235), pela porta `loja`; sem ele,
    o `loja` da persona; sem nenhum, a frase sem nome, que identifica o
    assistente e nao a loja.

    **Um nome com digitos entra tal como e** («Kero 24»): decisao A do
    fundador, 2026-11-21, no bloco do KAM-235. So cai para a frase sem nome
    quando o nome esta vazio. A frase junta-se no `send` e no `handoff_prepare`
    (`com_apresentacao`), fora do *renderer* e do validador; a regra do §9.1 —
    o modelo nao escreve numeros — nao se aplica aqui, porque este nome nao vem
    do modelo: vem da base.
    """
    bruta = str(deps.persona.get("apresentacao") or "")
    lido = deps.loja(estado) if estado is not None else None
    nome = str(lido or deps.persona.get("loja") or "").strip()
    frase = bruta.replace("{loja}", nome) if nome else bruta.replace(" de {loja}", "")
    frase = frase.replace("{loja}", "").strip()
    return frase or MSG_APRESENTACAO_SEM_NOME


def _primeiro_turno(estado: Mapping[str, Any]) -> bool:
    """Se esta e a primeira mensagem **da conversa** (criterio 8).

    Conta as mensagens do assistente na janela: zero quer dizer que ainda nao
    respondemos nesta conversa. Nao se olha para o numero de mensagens do
    cliente — numa conversa que comeca com tres mensagens seguidas dele, as tres
    sao o primeiro turno nosso.
    """
    for mensagem in estado.get("messages") or ():
        papel = (
            mensagem.get("role")
            if isinstance(mensagem, Mapping)
            else getattr(mensagem, "type", None)
        )
        if papel in ("assistant", "ai"):
            return False
    return True


def _mostrar_de(oferta: Mapping[str, str], facts: Sequence[Any]) -> list[str]:
    """Que campos de um `item` se podem mostrar, **dados os *facts* que ha**.

    O `renderizar` levanta se o bloco pedir `price` e nao houver *fact* `price`
    para aquele `sku`. Pedir sempre os tres era mandar o `compose` produzir um
    bloco invalido sempre que o `tools_read` nao tivesse corrido — e o turno
    acabava em *handoff* por um defeito nosso.
    """
    mostrar = ["name"]
    sku = oferta["sku"]
    tem = {(f.kind, f.sku) for f in facts}
    if oferta.get("preco_tipo") == "sob_consulta" or ("price", sku) in tem:
        mostrar.append("price")
    # KAM-426: so ha *fact* `qty` numa linha de carrinho, e o resumo di-la sempre: e a
    # unica barreira contra uma quantidade mal lida.
    if ("qty", sku) in tem:
        mostrar.append("qty")
    # KAM-358 («Esconder os dois», fundador, 2026-12-15): o stock so se mostra
    # quando falta, e sai «sem stock», sem numero.
    # Num `sob_consulta` nao: o caminho dele e o orcamento, e nao o stock.
    if oferta.get("preco_tipo") != "sob_consulta" and any(
        f.kind == "stock" and f.sku == sku and f.value == 0 for f in facts
    ):
        mostrar.append("stock")
    return mostrar


def compose(deps: Dependencias):
    """Linha 28: os blocos. **Nenhum numero em prosa** (ADR-007, DoD)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        facts = tuple(estado.get("facts") or ())
        ofertas = tuple(estado.get("ofertas") or ())
        avisos = tuple(estado.get("avisos") or ())
        rascunho = estado.get("draft") or {}
        blocos: list[dict[str, Any]] = []
        carrinho = estado.get("cart")
        # **O `total` so se cita se o *fact* dele for deste turno.** O carrinho
        # sobrevive ao turno (tem de: o fluxo de dois turnos depende disso) e os
        # *facts* **nao** (§5.3: «so deste turno»), pelo que um `total` do turno
        # anterior nao tem *fact* para citar — e o `renderizar` levanta, com
        # razao. Citar um valor sem *fact* era precisamente o que o ADR-007
        # proibe, e e a linha «facts obsoletos entre turnos» do §9.2: quem o
        # quiser mostrar outra vez revalida no backend e ganha um *fact* novo.
        tem_o_total = isinstance(carrinho, Mapping) and any(
            f.kind == "total" and f.fact_id == carrinho.get("total_fact_id")
            for f in facts
        )
        # KAM-290. O carrinho mostra-se com o botao dele, e e isso que decide a
        # frase do aviso: a que o promete so sai no turno que o mostra.
        com_o_botao = tem_o_total and estado.get("stage") == "awaiting_confirm"

        for aviso in avisos:
            if aviso in _PERGUNTAS_DA_QUANTIDADE:
                continue  # a pergunta vem depois do artigo de que fala
            frase = FRASE_COM_O_CARRINHO.get(aviso) if com_o_botao else None
            blocos.append({"type": "text", "text": frase or FRASE_DO_AVISO[aviso]})

        for oferta in ofertas:
            blocos.append(
                {
                    "type": "item",
                    "sku": oferta["sku"],
                    "show": _mostrar_de(oferta, facts),
                }
            )
        for aviso in (a for a in avisos if a in _PERGUNTAS_DA_QUANTIDADE):
            blocos.append({"type": "text", "text": FRASE_DO_AVISO[aviso]})
            # A saida de quem nao consegue dizer o numero, ou quer mais do que o tecto (I1).
            blocos.append({"type": "buttons", "ids": [BOTAO_HUMANO]})
        # KAM-357: a imagem do artigo, so quando e o unico mostrado e fora do
        # carrinho. A Meta leva uma imagem por mensagem, e a de um entre tres
        # mostrava um artigo como se fosse os outros. Sem `media_ref` nao ha
        # bloco, e a resposta sai so com texto.
        if len(ofertas) == 1 and ofertas[0].get("media_ref") and not tem_o_total:
            blocos.append({"type": "media", "sku": ofertas[0]["sku"]})

        if tem_o_total:
            blocos.append({"type": "total", "fact_id": carrinho["total_fact_id"]})
            if com_o_botao:
                blocos.append(
                    {
                        "type": "buttons",
                        "ids": [
                            f"{PREFIXO_DE_CONFIRMACAO}{carrinho['cart_id']}",
                            BOTAO_CANCELAR,
                            BOTAO_HUMANO,
                        ],
                    }
                )

        # **Do turno em que a encomenda se cria, e nao do estagio.** O
        # `awaiting_payment` atravessa turnos, pelo que a condicao anterior
        # repetia «O seu pedido ficou registado» em **todos** os turnos
        # seguintes — medido pela revisao adversarial (achado 12), com a frase a
        # sair numa pergunta sobre o horario da loja. E a mesma simetria do
        # `total`: so se cita o que este turno produziu.
        dados = rascunho.get("dados") if isinstance(rascunho, Mapping) else None
        if isinstance(dados, Mapping) and dados.get("pedido_criado"):
            blocos.append({"type": "text", "text": await _frase_do_registo(deps, estado, dados)})

        blocos.extend(_blocos_dos_dados(estado))

        delta: dict[str, Any] = {}
        oferta = _oferta_de_orcamento(deps, estado, ofertas, blocos)
        if oferta is not None and await _modulo_activo_ou_nao(deps, estado):
            blocos.append({"type": "text", "text": MSG_ORCAMENTO_OFERTA})
            blocos.append(
                {
                    "type": "buttons",
                    "ids": [f"{PREFIXO_DE_CONFIRMACAO}{oferta['oferta']}", BOTAO_HUMANO],
                }
            )
            delta["orcamento_oferecido"] = oferta

        if deps.jornada:
            if not {*_PERGUNTAS_DA_QUANTIDADE, OUT_OF_STOCK} & set(avisos):
                # KAM-426: com um destes, o `cart_build` ja guardou o artigo, com a
                # pergunta por responder.
                delta.update(_jornada(deps, ofertas, facts, blocos, tem_o_total))
            # Com a paginacao desligada, o `com_a_jornada` do `retrieve` ja
            # limpou uma continuacao velha antes de chegar aqui.
            cont = estado.get("paginacao")
            e_pesquisa = estado.get("intent") in ("produto", "preco_stock")
            # Um `sku` que nao cabe num id (espaco, acento) tira a lista inteira:
            # uma linha que, tocada, nao resolve era um botao morto.
            if (
                e_pesquisa
                and len(ofertas) >= 2
                and not _tem_accao(blocos)
                and all(sku_cabe_no_id(o["sku"]) for o in ofertas)
            ):
                # KAM-375 (P13 *select-first*): dois ou mais resultados saem tambem
                # como lista seleccionavel, e o toque e o `opt:{sku}` que o
                # `classify` resolve sem modelo. O «ver mais» vai como ultima linha.
                lista: dict[str, Any] = {
                    "type": "lista",
                    "opcoes": "opt",
                    "skus": [o["sku"] for o in ofertas],
                }
                if isinstance(cont, Mapping) and cont.get("cursor"):
                    lista["mais"] = cont["cursor"]
                blocos.append(lista)
            if (
                # So num turno de pesquisa (o `retrieve` corre so para estas duas),
                # e nao num de compra com uma continuacao velha ainda no checkpoint.
                e_pesquisa
                and isinstance(cont, Mapping)
                and cont.get("cursor")
                and ofertas
                and not _tem_accao(blocos)
            ):
                # KAM-356: o «ver mais» leva o cursor opaco da proxima pagina no
                # `id`. So quando ha pagina seguinte (o `retrieve` guardou o cursor)
                # e o turno ja mostra a lista e nao leva outros botoes (o carrinho).
                blocos.append(
                    {"type": "buttons", "ids": [f"{PREFIXO_DE_MAIS}{cont['cursor']}"]}
                )
            if isinstance(dados, Mapping) and bool(dados.get("pedido_criado")):
                # Com a encomenda feita, «quero comprar 1» ja nao e esse artigo.
                delta["ultima_oferta"] = None

        if not blocos:
            blocos.append({"type": "text", "text": MSG_NAO_ENTENDI})
        # KAM-341 (defeito 1): uma frase que oferece um colega leva o botao,
        # salvo se o turno ja leva botoes (o carrinho e a oferta ja trazem o
        # `falar_com_humano`).
        if not _tem_accao(blocos) and any(
            b["type"] == "text" and oferece_um_colega(b["text"]) for b in blocos
        ):
            blocos.append({"type": "buttons", "ids": [BOTAO_HUMANO]})
        # **Preserva o rascunho em vez de o substituir.** Um `dict` novo
        # apagava o `dados` que o `tools_info` e o `order_status` deixaram, e a
        # revisao adversarial mediu a consequencia na segunda passagem do ciclo
        # da linha 30 (achado 9): o `compose` perdia o que tinha para dizer e
        # produzia «Nao encontrei nada no catalogo» — um bloco que **passa** o
        # validador e **e enviado**, pelo que uma falha de citacao degradava
        # numa resposta errada e plausivel em vez de ir a *handoff*.
        delta["draft"] = dict(rascunho, blocos=tuple(blocos))
        return delta

    return no


def _jornada(
    deps: Dependencias,
    ofertas: tuple[Any, ...],
    facts: Sequence[Any],
    blocos: list[dict[str, Any]],
    tem_o_total: bool,
) -> dict[str, Any]:
    """KAM-358: guarda o artigo mostrado e propoe o passo seguinte.

    So um artigo que pode ir a carrinho e «esse» para o turno seguinte: com dois
    ou mais, ou um `sob_consulta`, a lembranca larga-se; com nenhum fica (um turno
    sobre o horario nao apaga o artigo de ha pouco — a pesquisa sem resultado e
    que a larga, no `retrieve`). O passo seguinte so sai com esse artigo, com
    stock, sem carrinho e sem botoes no turno (achados 5 a 7 da revisao).
    """
    delta: dict[str, Any] = {}
    unico = ofertas[0] if len(ofertas) == 1 else None
    if unico is not None and unico.get("preco_tipo") == "sob_consulta":
        unico = None
    if unico is not None:
        lembrada = _oferta_crua(unico)
        # A lembranca e `{sku, nome, preco_tipo, em}` (§3.31): a imagem nao volta
        # no turno do carrinho.
        lembrada.pop("media_ref", None)
        delta["ultima_oferta"] = dict(lembrada, em=deps.relogio())
    elif ofertas:
        delta["ultima_oferta"] = None
    com_stock = unico is not None and any(
        f.kind == "stock" and f.sku == unico["sku"] and (f.value or 0) > 0 for f in facts
    )
    if com_stock and not tem_o_total and not _tem_accao(blocos):
        blocos.append({"type": "text", "text": TEXTOS_DA_JORNADA["passo_seguinte"]})
        # KAM-375 (P13 *select-first*): a quantidade escolhe-se numa lista, de
        # um ate ao *fact* `stock` (no maximo dez); o toque e o `qty:{n}`.
        blocos.append({"type": "lista", "opcoes": "qty", "sku": unico["sku"]})
    return delta


def _tem_accao(blocos: Sequence[Mapping[str, Any]]) -> bool:
    """Se o turno ja leva botoes ou uma lista: a Meta manda uma accao interactiva por mensagem."""
    return any(b.get("type") in ("buttons", "lista") for b in blocos)


def _oferta_de_orcamento(
    deps: Dependencias,
    estado: Mapping[str, Any],
    ofertas: tuple[Any, ...],
    blocos: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """O orcamento a oferecer neste turno, ou `None` (KAM-220, criterio 2).

    **Um** por turno, o do primeiro `sob_consulta` das ofertas, e so numa
    pergunta de produto ou de preco: o botao e o consentimento para gastar um
    `orcamentos_mes` (opcao C do fundador, 2026-11-19), e mais de um botao
    `confirm:*` na mesma mensagem era pedir ao cliente que adivinhasse qual.
    Nada se oferece se o turno ja leva botoes (o carrinho) ou se a vertical nao
    tem o `request_quote` na lista de permitidas.
    """
    if "request_quote" not in tuple(deps.tools_permitidas):
        return None
    if estado.get("intent") not in ("produto", "preco_stock"):
        return None
    if any(b.get("type") == "buttons" for b in blocos):
        return None
    for oferta in ofertas:
        if oferta.get("preco_tipo") == "sob_consulta":
            sku = str(oferta["sku"])
            return {
                "oferta": _id_da_oferta(estado, sku),
                "sku": sku,
                # Sem a omissao de uma: e informacao para o dono, e uma inventada era pior
                # do que nenhuma.
                "quantidade": ler_quantidade(
                    _texto_a_tratar(estado), str(oferta.get("nome") or "")
                ).valor,
                "expira_at": deps.relogio() + deps.ttl_do_carrinho_s,
            }
    return None


def _id_da_oferta(estado: Mapping[str, Any], sku: str) -> str:
    """O identificador opaco que o botao cita: um por oferta (`thread`, turno, `sku`).

    Opaco, como o `cart_id`: **nao** e o `sku`, porque a chave do passo 5 deriva
    dele, e com o `sku` um segundo pedido do mesmo artigo nos trinta dias da
    retencao devolvia o primeiro (achado 1 da revisao adversarial).

    **Consoantes coladas ao `orc_`, e nao hexadecimal depois de `orc-`**
    (KAM-234). Medido em duzentas mil: o hexadecimal saia mudado do
    `texto_seguro` uma vez em ~600 — uma corrida de treze ou mais digitos que
    passa o Luhn, ou a forma de um IBAN com o *mod 97* certo. O processo
    entrega o toque no `botao`, que a guarda nao redige; mas um toque lido da
    janela (a segunda leitura do `_botao_do_turno`) chegava como
    `confirm:orc-…[cartao removido]` e dava `STALE_CONFIRMATION`.
    Sem digitos nao casa o PAN, o IBAN nem o BI. **E sem o hifen**, porque ele
    abria uma fronteira de palavra antes das letras: com `orc-` e consoantes, o
    prefixo `lgbt` do lexico sensivel casava uma vez em ~28 mil. O `_` conta
    como letra, e a unica fronteira que sobra e antes do `orc`. Os mesmos
    noventa e seis bits.
    """
    cru = f"{estado.get('thread_id')}:{int(estado.get('turn_seq') or 0)}:{sku}"
    return "orc_" + hashlib.sha256(cru.encode()).hexdigest()[:24].translate(_CONSOANTES_DA_OFERTA)


#: Dezasseis consoantes para os dezasseis valores de um hexadecimal (KAM-234).
_CONSOANTES_DA_OFERTA: Final = str.maketrans("0123456789abcdef", "bcdfghjklmnpqrst")


async def _modulo_activo_ou_nao(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se se pode oferecer o botao: o modulo `orcamento` do tenant, e falha fechada."""
    try:
        return await _modulo_activo(deps, estado)
    except Exception:  # noqa: BLE001 — sem a resposta, nao se oferece
        return False


async def _frase_do_registo(
    deps: Dependencias, estado: Mapping[str, Any], dados: Mapping[str, Any]
) -> str:
    """O pedido registado: a frase das instrucoes so quando elas vem a seguir (KAM-361).

    Vem a seguir com a cobranca manual, a encomenda sem confirmacao do dono por
    fazer (com ela, o `pay` nao emite) e o total dentro dos dois tectos que o
    `emitirManual` aplica (o de confianca e o M-2). **Na duvida, a frase de sempre**: uma
    leitura que falha nao tira o turno, e anunciar instrucoes que nao vem era
    pior do que o texto antigo.
    """
    porta = deps.pagamentos_manuais
    total = str(dados.get("total_minor", ""))
    if (
        not deps.pagamento_depois_do_registo
        or porta is None
        or dados.get("confirmacao_dono") != "nao_aplicavel"
        or not total.isdigit()
    ):
        return MSG_PEDIDO_REGISTADO
    try:
        manual = await porta.cobra_pela_manual(str(estado["tenant_id"]), int(total))
    except Exception:  # noqa: BLE001 — a frase de sempre, e o turno segue
        return MSG_PEDIDO_REGISTADO
    return TEXTOS_DO_REGISTO["pedido_registado_manual"] if manual else MSG_PEDIDO_REGISTADO


def _blocos_dos_dados(estado: Mapping[str, Any]) -> list[dict[str, Any]]:
    """O que o `tools_info` e o `order_status` deixaram para o `compose` dizer.

    **E aqui que uma lacuna do §9.1 aparece, e fica escrita.** Os cinco blocos
    do validador sao `text` (sem digitos), `item` (preso a um `sku`), `total`,
    `buttons` e `datetime` (preso a um *fact*). Uma morada, um Plus Code e uma
    referencia de encomenda **tem digitos e nao sao *facts* numericos**: nenhum
    dos cinco os leva, e escreve-los num `text` faz o `renderizar` levantar.

    Em Fase 0 diz-se o que **nao** tem digitos — o nome e a zona da loja, a
    palavra do estado da encomenda — e o resto fica em divida, com credor: quem
    der ao §9.1 um bloco para uma referencia opaca. Mutilar o valor (tirar-lhe
    os digitos) era pior do que o calar, porque parecia certo.
    """
    rascunho = estado.get("draft")
    dados = rascunho.get("dados") if isinstance(rascunho, Mapping) else None
    if not isinstance(dados, Mapping):
        return []
    blocos: list[dict[str, Any]] = []
    for campo in ("nome", "zona"):
        valor = str(dados.get(campo) or "").strip()
        if valor and not _DIGITO.search(valor):
            blocos.append({"type": "text", "text": valor})
    # O estado da encomenda diz-se por frase, nunca pela palavra da base. Com o
    # `PAGAMENTO_JA_PAGO` a frase do aviso ja o diz: duas eram a mesma coisa.
    frase = FRASE_DO_ESTADO.get(str(dados.get("estado") or ""))
    if frase is not None and PAGAMENTO_JA_PAGO not in (estado.get("avisos") or ()):
        blocos.append({"type": "text", "text": frase})
    return blocos


# ---------------------------------------------------------------- o validate


def validate(deps: Dependencias):
    """Linhas 29 a 31: a camada 1 e a camada 2 do §9.1, nesta ordem."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        rascunho = estado.get("draft") or {}
        blocos = list(rascunho.get("blocos") or ())
        facts = tuple(estado.get("facts") or ())
        repeticoes = int(estado.get("citation_retries") or 0)

        try:
            # **As ofertas constroem-se dentro do `try`** (KAM-033, criterio 4).
            # Uma designacao de catalogo com um valor dentro — «Camisa Azul, liga
            # para 9…» — faz a `Oferta` levantar `NomeComPrecoError`, e fora do
            # `try` isso **rebentava o turno**: o *job* voltava a fila e repetia
            # para sempre, uma PME hostil a desligar a sua propria conversa e a
            # gastar os *workers* das outras. Medido no ensaio da injeccao
            # indirecta. Vai pelo caminho do bloco invalido, que e o certo: a
            # resposta nao sai e, a segunda, um humano ve-a.
            ofertas = _ofertas_de(estado)
            saida = renderizar(blocos, facts, ofertas)
        except (BlocoInvalidoError, NomeComPrecoError):
            # **Um bloco invalido e defeito do `compose`, nao veredicto do
            # validador**, e nao ha codigo para ele: os sete veredictos do §9.1
            # sao todos sobre numeros do texto, e o `Verdict` recusa-se a
            # existir sem um deles. Conta-se nos mesmos dois contadores a mao —
            # o `medir_validacao` pedia um `Verdict` que nao se pode construir —
            # e segue pelo caminho da falha, que e o certo: a resposta nao sai.
            _contar_validacao(deps, estado, ok=False, repetiu=repeticoes + 1 <= 1)
            return {
                "draft": dict(
                    rascunho,
                    ok=False,
                    erros=("bloco_invalido",),
                    texto="",
                    botoes=(),
                    lista=(),
                    media_ref=None,
                ),
                "citation_retries": repeticoes + 1,
                "handoff_motivo": MOTIVO_CITACAO,
            }

        veredicto = validar(saida.texto, facts, Policy(), ofertas, vinculos=saida.vinculos)
        novas = repeticoes + (0 if veredicto.ok else 1)
        if deps.metricas is not None:
            medir_validacao(
                deps.metricas,
                estado["vertical"],
                veredicto,
                repetiu=not veredicto.ok and novas <= 1,
                handoff=not veredicto.ok and novas > 1,
                # **Sempre `True` neste grafo, e e uma propriedade e nao uma
                # coincidencia**: o `compose` so produz blocos, nunca prosa
                # livre. O `render_only_ratio` do §9.2 mede isso, e o dia em que
                # alguem puser um modelo a escrever a resposta, este argumento
                # passa a depender de onde ela veio.
                so_blocos=True,
            )
        return {
            "draft": dict(
                rascunho,
                ok=veredicto.ok,
                erros=veredicto.codigos,
                texto=saida.texto,
                botoes=saida.botoes,
                lista=saida.lista,
                # KAM-357: a imagem que o bloco `media` citou, posta pelo
                # *renderer*. **O `send` ainda nao a leva** (KAM-362): a
                # `agent_replies.media_ref` so aceita a classe `arte` do KAM-246,
                # e por isso fica numa chave propria e nao no `media` da arte.
                media_ref=saida.media,
            ),
            "citation_retries": novas,
            **({} if veredicto.ok else {"handoff_motivo": MOTIVO_CITACAO}),
        }

    return no


def _contar_validacao(
    deps: Dependencias, estado: Mapping[str, Any], *, ok: bool, repetiu: bool
) -> None:
    """Os contadores do §9.2 quando nao ha `Verdict` para o `medir_validacao`."""
    if deps.metricas is None:
        return
    vertical = estado["vertical"]
    deps.metricas.contar(metricas_mod.METRICA_VALIDATE, vertical)
    if not ok:
        deps.metricas.contar(metricas_mod.METRICA_VALIDATE_FALHAS, vertical)
    if repetiu:
        deps.metricas.contar(metricas_mod.METRICA_VALIDATE_REPETICOES, vertical)
    else:
        deps.metricas.contar(metricas_mod.METRICA_VALIDATE_HANDOFF, vertical)
    deps.metricas.contar(metricas_mod.METRICA_RENDER_ONLY, vertical)


# ----------------------------------------------------------------- a saida


def guard_out(deps: Dependencias):
    """Linhas 32 e 33: promessas, identidade e fuga de dados (§8.4, KAM-033).

    Le o `draft.texto`, que e o que o `send` envia — o texto **final**, depois do
    *renderer*, e nao os blocos. O estado da encomenda que a tool devolveu
    (`draft.dados.estado`) e o «evento» que deixa dizer «pago» (criterio 6).
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        rascunho = estado.get("draft") or {}
        dados = rascunho.get("dados") if isinstance(rascunho, Mapping) else None
        estado_da_tool = dados.get("estado") if isinstance(dados, Mapping) else None
        ofertas = [o for o in (estado.get("ofertas") or ()) if isinstance(o, Mapping)]
        violacao = violacao_de_saida(
            str(rascunho.get("texto") or ""),
            estado_da_tool=estado_da_tool if isinstance(estado_da_tool, str) else None,
            dominios_permitidos=deps.dominios_permitidos,
            skus=[str(o.get("sku") or "") for o in ofertas],
            designacoes=[str(o.get("nome") or "") for o in ofertas],
        )
        if deps.metricas is not None:
            deps.metricas.contar(metricas_mod.METRICA_GUARD_OUT, violacao or "ok")
        if violacao is None:
            return {}
        return {"draft": dict(rascunho, violacao=violacao)}

    return no


def _resposta_estatica(texto: str) -> dict[str, Any]:
    """Um rascunho ja pronto, que **nao** passa pelo `validate` (linha 34).

    E por isso que nenhum destes textos leva digitos: a aresta 34 vai direita ao
    `send`, pelo que um numero aqui era um numero sem *fact* a chegar ao cliente
    por um caminho que o validador nao ve. Ha ensaio que o mede sobre todos.
    """
    return {"draft": {"blocos": (), "texto": texto, "botoes": (), "ok": True, "erros": ()}}


def unknown_reply(deps: Dependencias):
    """Linha 19 -> 34: abaixo do limiar do IDX."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        # Uma pergunta da normalizacao (KAM-062), se o `retrieve` a deixou: uma
        # so, pela ordem do `PERGUNTAS_DO_IDX`. Sem ela, o «nao encontrei».
        avisos = tuple(estado.get("avisos") or ())
        texto = MSG_NAO_ENTENDI
        if PESQUISA_EXPIRADA in avisos:
            # KAM-356: «ver mais» velho — a lista expirou, pede-se pesquisa nova.
            texto = FRASE_DO_AVISO[PESQUISA_EXPIRADA]
        else:
            for pergunta in PERGUNTAS_DO_IDX:
                if pergunta in avisos:
                    texto = FRASE_DO_AVISO[pergunta]
                    break
        resposta = _resposta_estatica(texto)
        resposta["draft"]["botoes"] = botoes_seguros_da_guarda(estado, texto)
        return resposta

    return no


def ask_repeat(deps: Dependencias):
    """Linha 6 -> 34: a nota de voz que nao se percebeu (§10)."""

    async def no(_estado: dict[str, Any]) -> dict[str, Any]:
        return _resposta_estatica(MSG_REPETIR)

    return no


def texto_seguro_da_guarda(estado: Mapping[str, Any], fora_de_ambito: str) -> str:
    """O texto do `safe_reply`, pelo que o levou la. Partilhado pelas verticais.

    `fora_de_ambito` e o texto proprio da vertical (o do Vendedor fala de
    produtos e pedidos, o da Rececionista de marcacoes). Os outros sao da
    plataforma e iguais nas duas.

    A ordem: uma **saida bloqueada** primeiro (a guarda de entrada deixou passar,
    e o que se recusa e a resposta), depois o veredicto de entrada.
    """
    rascunho = estado.get("draft")
    if isinstance(rascunho, Mapping) and rascunho.get("violacao"):
        return MSG_SAIDA_BLOQUEADA
    guarda = estado.get("guard")
    guarda = guarda if isinstance(guarda, Mapping) else {}
    veredicto = guarda.get("veredicto")
    if veredicto == "card_data":
        # O §8.4 manda **avisar o cliente** e nao guardar: a mensagem e outra, e
        # diz-lhe o que fazer.
        return MSG_CARTAO
    if veredicto == "abuse":
        return MSG_PAUSADA if guarda.get("escalada") == "pausa" else MSG_ABUSO
    if guarda.get("origem") == "cooldown":
        return MSG_COOLDOWN
    return fora_de_ambito


def botoes_seguros_da_guarda(estado: Mapping[str, Any], texto: str) -> tuple[str, ...]:
    """O botao de humano no *cool-down* e **sempre que o texto oferece um colega**.

    KAM-341 (defeito 1): «Prefere falar com um colega?» saia sem o botao, e o
    «Sim» do turno seguinte ia ao modelo sem contexto. Uma pergunta sem saida.
    """
    guarda = estado.get("guard")
    if isinstance(guarda, Mapping) and guarda.get("origem") == "cooldown":
        return (BOTAO_HUMANO,)
    return (BOTAO_HUMANO,) if oferece_um_colega(texto) else ()


def safe_reply(deps: Dependencias):
    """Linhas 9, 17 e 33 -> 34: o texto seguro, escolhido pelo que o trouxe."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        fora = _fora_de_ambito_do_turno(estado)
        if (
            deps.jornada
            and estado.get("intent") == "outro"
            and e_saudacao(_texto_do_turno(estado))
        ):
            # KAM-358: «ola» recebia o fora de ambito com o botao de colega. So
            # na aresta 17 (o `intent` e do turno), e as guardas decidem primeiro.
            fora = TEXTOS_DA_JORNADA["boas_vindas"]
        texto = texto_seguro_da_guarda(estado, fora)
        resposta = _resposta_estatica(texto)
        resposta["draft"]["botoes"] = botoes_seguros_da_guarda(estado, texto)
        return resposta

    return no


def _fora_de_ambito_do_turno(estado: Mapping[str, Any]) -> str:
    """O texto de fora de ambito, ou o do «aceito» que nao se aceita (KAM-220).

    Entra **no lugar** do fora de ambito, e nao antes das guardas: uma saida
    bloqueada, um cartao ou um abuso continuam a decidir primeiro.
    """
    avisos = tuple(estado.get("avisos") or ())
    for aviso in (ORCAMENTO_FECHADO, ORCAMENTO_EM_CURSO):
        if aviso in avisos:
            return FRASE_DO_AVISO[aviso]
    # KAM-341: o cancelar (defeito 5) e o botao que nao conhecemos (defeito 2),
    # **so quando foi o `classify` que mandou para aqui** (aresta 17). A aresta 9
    # tambem chega com o fora de ambito, e la «nao quero saber de futebol» nao e
    # cancelamento nenhum, nem o carrinho foi largado (achado 1 da revisao). O
    # `intent` e do turno (`reiniciar`), pelo que a aresta 9 o ve a `None`.
    if estado.get("intent") == "outro":
        botao = _botao_do_turno(estado)
        if botao == BOTAO_CANCELAR or pediu_cancelamento(_texto_do_turno(estado)):
            return MSG_CANCELADO
        # Um «Aceito» cuja proposta nao se leu e nosso e nao e desconhecido:
        # «Obrigado» seria falso (achado 2 da revisao). Fica o fora de ambito,
        # com o botao de colega.
        if botao and referencia_do_aceito(botao) is None:
            return MSG_DIGA_O_QUE_PROCURA
    return MSG_FORA_DE_AMBITO


def com_apresentacao(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> str:
    """A identificacao do §8.4 na **primeira** mensagem da conversa.

    **Vive aqui e nao no `compose`, e a diferenca e o criterio 8 inteiro.** A
    primeira versao punha-a num bloco do `compose`, e a revisao adversarial
    mediu o que isso deixava de fora (achado 5): as arestas da linha 34
    (`unknown_reply`, `ask_repeat`, `safe_reply` -> `send`) e o ramo `degraded`
    da linha 37 **passam ao lado do `compose`**, e o `send` escreve a resposta
    na janela de qualquer maneira — pelo que no turno seguinte o
    `_primeiro_turno` ja era falso e a apresentacao nunca mais acontecia. Tres
    sondas, tres conversas, **zero** identificacoes.

    O `send` e o `handoff_prepare` sao os dois unicos sitios por onde uma
    mensagem sai (linha 35, e o §11 para a mensagem de espera), pelo que esta
    funcao cobre os sete caminhos de saida de uma vez.
    """
    if not _primeiro_turno(estado):
        return texto
    frase = _apresentacao(deps, estado)
    return frase + "\n" + texto if frase else texto


def send(deps: Dependencias):
    """Linha 35: o Outbound, com `idempotency_key = turn_id:seq`.

    **E tambem a porta do concierge (KAM-114, linha 40).** Com a politica ligada
    e sem decisao humana no estado, este no **nao envia**: devolve o pedido de
    aprovacao e o `r_send` desvia para o `draft_prepare`. Depois da decisao o
    grafo volta aqui, agora com `concierge.decisao` no estado, e envia.

    O desvio e aqui e nao a entrada de cada caminho porque sao **cinco** as
    arestas que chegam a este no, e uma resposta estatica e uma mensagem ao
    cliente tanto como uma composta — ver a nota da linha 35 em `arestas.py`.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        rascunho = estado.get("draft") or {}
        texto = str(rascunho.get("texto") or "")
        if not texto:
            # Um envio vazio nao e um envio. Acontece se um no anterior falhar a
            # escrever o rascunho, e e melhor nao enviar nada do que enviar uma
            # mensagem em branco a um cliente.
            return {}

        concierge = dict(estado.get("concierge") or {})
        decisao = concierge.get("decisao")
        if decisao is None:
            # **A politica le-se aqui, uma vez por turno.** Sem *cache*: e o que
            # faz desactiva-la ter efeito no turno seguinte (criterio 8). Se a
            # leitura falhar, a excepcao **sobe** e o turno falha sem enviar —
            # ver a nota do `concierge/politica.py`.
            if deps.concierge.activa(estado["tenant_id"]):
                return {"concierge": dict(concierge, estado="a_aprovar")}
        elif decisao not in DECISOES_QUE_ENVIAM:
            # Defesa em profundidade: o `r_draft` ja nao encaminha para ca uma
            # decisao que nao envia. Se um dia encaminhar, **nao sai mensagem**.
            return {}

        # A imagem do rascunho (KAM-246): a chave do STO da arte do social. So
        # vai quando existe, pelo que as portas e os duplos sem `media` nao mudam.
        media = rascunho.get("media")
        # A lista seleccionavel (KAM-375), pela mesma razao: so vai quando existe.
        lista = tuple(rascunho.get("lista") or ())
        await deps.saida.enfileirar(
            estado,
            com_apresentacao(deps, estado, texto),
            chave=_chave_de_envio(estado, concierge),
            botoes=tuple(rascunho.get("botoes") or ()),
            **({"media": str(media)} if media else {}),
            **({"lista": lista} if lista else {}),
        )
        # A resposta entra na janela: e o que faz o `_primeiro_turno` do turno
        # seguinte saber que ja falamos, e o que o §12 manda guardar.
        return {
            "messages": [{"role": "assistant", "content": texto}],
            "concierge": dict(concierge, estado="enviado"),
        }

    return no


def _chave_de_envio(
    estado: Mapping[str, Any], concierge: Mapping[str, Any]
) -> str:
    """A chave de idempotencia do envio.

    `{draft_id}:send` quando o envio veio de uma decisao (criterio 2), e
    `turn_id:seq` no caminho normal (KAM-031, criterio 4).

    **Sao duas chaves e nao uma, e a razao e a do KAM-029.** No concierge, o
    envio e consequencia da **decisao** e nao do turno: dois cliques de aprovacao
    concorrentes sao o mesmo `draft_id` e tem de dar **um** envio, e e o que a
    chave do rascunho garante. A chave do turno tambem o daria aqui — o turno e
    o mesmo —, mas deixava de o dar no dia em que uma decisao pudesse chegar
    depois de o turno ter avancado, e e a chave que o criterio nomeia.
    """
    draft_id = concierge.get("draft_id")
    if draft_id:
        return f"{draft_id}:send"
    return chave_do_turno(estado)


# ---------------------------------------------------------------- o handoff


def _handoff_id(estado: Mapping[str, Any]) -> str:
    """`id_estavel("handoff", thread_id:turn_id)` — estavel entre re-execucoes (§11).

    KAM-333, decisao 1A do fundador (2026-12-14). A semente e o `turn_id`, o id
    da mensagem do cliente que disparou o pedido: imutavel, e o mesmo em cada
    repeticao do *job*, e outro em cada mensagem nova. Era `thread_id:handoff_seq`,
    e o contador do *checkpoint* repetia-se (o `estado_inicial` antes do #427, os
    30 dias de retencao do *checkpoint* contra uma `handoffs` que nunca se purga):
    o id caia numa passagem ja fechada e o HND respondia 503. O `handoff_seq`
    continua a contar passagens, mas ja nao entra no id.
    """
    return id_estavel("handoff", f"{estado['thread_id']}:{estado['turn_id']}")


def handoff_prepare(deps: Dependencias):
    """Linhas 36 e 37: abre o *handoff*, idempotente por `handoff_id` (§11)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        hid = _handoff_id(estado)
        motivo = str(estado.get("handoff_motivo") or MOTIVO_PEDIDO)
        if deps.hnd is None:
            return _degradado(estado, hid)
        try:
            referencia = deps.hnd.abrir(
                handoff_id=hid,
                tenant_id=estado["tenant_id"],
                contact_id=estado["contact_id"],
                conversation_id=estado["conversation_id"],
                motivo=motivo,
                resumo=_resumo(estado),
                # O texto que o HND envia, com a apresentacao do criterio 8 se for
                # a primeira mensagem: so o AGR sabe se e (KAM-333).
                mensagem=com_apresentacao(deps, estado, MSG_HUMANO_A_CAMINHO),
            )
        except ConversaPausadaPelaPlataforma:
            # KAM-333, decisao 3A: a pausa resultou e o anfitriao do HND avisa o
            # cliente. Sem rascunho, o `send` nao envia: a mensagem da plataforma
            # e a unica que sai.
            return _degradado(estado, hid, compor=False)
        except HandoffIndisponivel:
            # O §11: `HandoffUnavailable` -> `degraded` -> aresta 37 -> `send`.
            # Sem pausa (sem porta de modos), a conversa continua em `bot` e o
            # aviso e este.
            return _degradado(estado, hid)
        # KAM-333, criterio 5 (decisao do fundador de 2026-12-10, opcao A): a
        # mensagem «humano a caminho» sai do anfitriao do HND, sem `doBot`,
        # depois de a passagem ser aceite (`hnd_servidor.ts`). Daqui saia como
        # bot numa conversa ja em `humano`, e o guarda do §10.2 calava-a.
        # O `handoff_seq` conta as passagens da conversa; o id ja nao depende
        # dele (decisao 1A, ver `_handoff_id`).
        return {
            "handoff": {
                "id": hid,
                "external_id": referencia,
                "status": "waiting",
                "motivo": motivo,
            },
            "handoff_seq": int(estado.get("handoff_seq") or 0) + 1,
        }

    return no


def _degradado(
    estado: Mapping[str, Any], hid: str, *, compor: bool = True
) -> dict[str, Any]:
    """O ramo `degraded` da linha 37, com a mensagem que o `send` leva.

    O `handoff_seq` sobe tambem aqui (achado 9 do KAM-034), para contar a
    passagem tentada. A propriedade que o achado protegia — o pedido seguinte
    nao bater na linha que o `openHandoff` deixou — e hoje do `_handoff_id`:
    outra mensagem, outro id (KAM-333, decisao 1A). Dentro da repeticao do
    mesmo *job* o `turn_id` e o mesmo, e o id tambem.
    """
    resposta = _resposta_estatica(MSG_DEGRADADO) if compor else {"draft": None}
    resposta["handoff"] = {"id": hid, "status": "degraded"}
    resposta["handoff_seq"] = int(estado.get("handoff_seq") or 0) + 1
    return resposta


def _resumo(estado: Mapping[str, Any]) -> str:
    """O resumo que vai ao humano (§11, `summarise(state)`).

    **Sem o texto do cliente.** O que o colega precisa de saber e porque foi
    chamado e em que ponto estava a conversa; o conteudo esta no Chatwoot, que e
    onde ele o vai ler. Copiar a mensagem para aqui era passar texto do cliente
    por um campo que o §6.4 nao cobre.
    """
    partes = [f"motivo={estado.get('handoff_motivo') or MOTIVO_PEDIDO}"]
    if estado.get("intent"):
        partes.append(f"intencao={estado['intent']}")
    if estado.get("stage"):
        partes.append(f"estagio={estado['stage']}")
    if estado.get("avisos"):
        partes.append("avisos=" + ",".join(estado["avisos"]))
    # KAM-220: o contexto do «aceito» — a referencia `ORC-…` (letras, sem o
    # valor) e o estado do pedido, para o dono saber que proposta se aceitou.
    orcamento = estado.get("orcamento")
    if isinstance(orcamento, Mapping) and orcamento.get("referencia"):
        partes.append(f"orcamento={orcamento['referencia']}")
    return "; ".join(partes)


def handoff_wait(deps: Dependencias):
    """Linha 38: **so** o `interrupt`, na primeira linha e sem `try/except` (§11)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        # **Primeira instrucao, e nada antes dela.** Na retoma o no reinicia do
        # principio: um efeito antes do `interrupt` corria duas vezes, e e o
        # defeito 6 do §7.1 que este par de nos existe para corrigir.
        #
        # O `from langgraph.types import interrupt` estava **aqui** e subiu para
        # o topo do modulo (KAM-034): um `import` nao e um efeito, mas era uma
        # instrucao antes do `interrupt`, e a politica AST do criterio 2 passava
        # a precisar de uma excepcao para o deixar passar. Uma regra que nasce
        # com excepcao nao e a regra, e o `nos.py` ja importa o LangGraph de
        # qualquer maneira — pelo `estado.py`, que traz o `add_messages`.
        desfecho = interrupt(
            {
                "handoff_id": (estado.get("handoff") or {}).get("id"),
                "motivo": estado.get("handoff_motivo") or MOTIVO_PEDIDO,
            }
        )
        anterior = dict(estado.get("handoff") or {})
        resultado = desfecho.get("outcome") if isinstance(desfecho, Mapping) else desfecho
        return {"handoff": dict(anterior, status="resumed", outcome=resultado)}

    return no


def handoff_close(deps: Dependencias):
    """Linha 39: fecha o *handoff*; no `timeout` manda as alternativas (§11)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        handoff = dict(estado.get("handoff") or {})
        if handoff.get("outcome") == "timeout":
            await deps.saida.enfileirar(
                estado, MSG_ALTERNATIVAS, chave=f"{handoff.get('id')}:timeout"
            )
        return {"stage": "done"}

    return no


# ------------------------------------------------- o concierge (KAM-114)


def draft_prepare(deps: Dependencias):
    """Linha 40: grava o rascunho e publica-o ao operador. Idempotente.

    E o irmao do `handoff_prepare`: **todos os efeitos sao idempotentes por
    `draft_id`**, porque o *worker* pode falhar a meio e repetir o no. O
    `draft_id` e `sha256(thread_id:turn_seq)` e sai do estado, nao de um contador
    deste processo — uma repeticao do *job* recalcula o **mesmo** valor.

    **Nao envia nada ao cliente, em nenhum caminho.** Nem quando o HND esta em
    baixo: uma mensagem de degradacao e uma mensagem, e o criterio 1 conta zero
    mensagens sem decisao. Ver a nota do `concierge/portas.py`.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        concierge = dict(estado.get("concierge") or {})
        rascunho = estado.get("draft") or {}
        texto = str(rascunho.get("texto") or "")
        turn_seq = int(estado.get("turn_seq") or 0)

        if deps.rascunho is None:
            # **Levanta, e nao interrompe.** Sem servico nao ha linha gravada, e
            # um `interrupt()` sem linha deixa a conversa morta em definitivo —
            # a razao completa esta no `ConciergeSemServicoError`. O turno falha,
            # a mensagem fica na fila, e **nao sai mensagem nenhuma**.
            raise ConciergeSemServicoError(
                "a politica `concierge` esta activa neste tenant e o "
                "`ServicoDeRascunho` nao esta ligado ao grafo"
            )

        aberto = deps.rascunho.abrir(
            tenant_id=estado["tenant_id"],
            thread_id=estado["thread_id"],
            turn_seq=turn_seq,
            turn_id=str(estado.get("turn_id") or ""),
            graph_version=VERSAO_DO_GRAFO,
            contact_id=estado["contact_id"],
            conversation_id=estado["conversation_id"],
            texto=texto,
            motivos=MOTIVOS,
            # KAM-377, D3: o operador ve a pergunta a que o rascunho responde.
            pergunta=_texto_a_tratar(estado),
        )
        return {
            "concierge": dict(
                concierge,
                draft_id=aberto.draft_id,
                estado="pendente",
                publicado=aberto.publicado,
            )
        }

    return no


def draft_wait(deps: Dependencias):
    """Linha 41: **so** o `interrupt`, na primeira linha e sem `try/except`.

    A mesma politica AST do `handoff_wait` (KAM-034, criterio 2) corre sobre este
    no — o `verificar` do `politica_ast.py` recebe o nome do no, pelo que nao
    houve regra nova a escrever.

    Na retoma o no reinicia do principio: um efeito antes do `interrupt` corria
    duas vezes.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        # **Primeira instrucao, e nada antes dela.**
        decidido = interrupt(
            {
                "draft_id": (estado.get("concierge") or {}).get("draft_id"),
                "texto": (estado.get("draft") or {}).get("texto"),
                "motivos": list(MOTIVOS),
            }
        )
        concierge = dict(estado.get("concierge") or {})
        rascunho = dict(estado.get("draft") or {})

        if isinstance(decidido, Mapping):
            decisao = decidido.get("decisao")
            editado = decidido.get("texto")
            livre = bool(decidido.get("numero_livre"))
        else:  # pragma: no cover — corpo de retoma ilegivel
            decisao, editado, livre = None, None, False

        delta: dict[str, Any] = {
            "concierge": dict(
                concierge,
                decisao=decisao,
                estado="decidido" if decisao else "pendente",
                numero_livre=livre,
            )
        }
        # **O texto editado substitui o rascunho**, e e por isso que o `send`
        # nao precisa de saber que houve edicao: ele envia o `draft.texto`, que
        # e agora o do operador. Guardar os dois no estado dava duas fontes para
        # a mesma mensagem e um `if` em quem envia.
        if decisao == "editado" and isinstance(editado, str) and editado.strip():
            delta["draft"] = dict(rascunho, texto=editado)
        return delta

    return no


#: Os vinte e tres nos pelo nome. E a tabela que o `build_graph` percorre,
#: e e ela que faz «um no na tabela de arestas sem funcao» ser impossivel: o
#: `build_graph` levanta se as duas listas nao baterem.
NOS_DO_GRAFO: Final = {
    "ingest": ingest,
    "stt": stt,
    "guard_in": guard_in,
    "classify": classify,
    "retrieve": retrieve,
    "tools_read": tools_read,
    "cart_build": cart_build,
    "confirm_gate": confirm_gate,
    "create_order": create_order,
    "quote_request": quote_request,
    "order_status": order_status,
    "tools_info": tools_info,
    "compose": compose,
    "validate": validate,
    "guard_out": guard_out,
    "unknown_reply": unknown_reply,
    "ask_repeat": ask_repeat,
    "safe_reply": safe_reply,
    "send": send,
    "handoff_prepare": handoff_prepare,
    "handoff_wait": handoff_wait,
    "handoff_close": handoff_close,
    # KAM-114.
    "draft_prepare": draft_prepare,
    "draft_wait": draft_wait,
}
