"""Os nos e as arestas do grafo do Vendedor (§7.3, o concierge e o modo degradado).

## As arestas derivam-se, e nao se escrevem (KAM-374)

A tabela `ARESTAS` e o que o `esqueleto.derivar_arestas` gera a partir de duas
declaracoes deste modulo: as saidas do `classify` (`HANDLES`, chave -> no) e o
tipo de cada no de trabalho (`TRABALHO`). O esqueleto partilhado (`ESQUELETO`,
KAM-373) entra por construcao. O criterio 1 do bloco do KAM-031 pede «o teste de
contrato (tabela `EDGES` em codigo **comparada** com o grafo compilado)», e e
esta tabela, derivada, que o teste confronta com o que o `get_graph()` do
LangGraph devolve, nos dois sentidos.

A tabela do §7.3 tem trinta e nove linhas e quarenta e duas arestas (a 27 carrega
duas e a 34 tres); o grafo tem cinquenta e duas, com as quatro do concierge (KAM-114),
as duas do modo deterministico (KAM-037), as duas do Orcamento expresso
(KAM-220) e as duas de retomar o pagamento (KAM-409). Desde o KAM-374 a linha do canon de cada aresta ja nao vive em codigo
(decisao do fundador de 2026-12-19): as contagens provam-se por banda e por
tipo, e o conjunto `(de, para, chave)` fica fixado nos ensaios.

## O que e `chave` e porque nao e decoracao

Numa aresta condicional, o LangGraph nao liga `de` a `para` directamente: liga
`de` a um encaminhador, e o encaminhador devolve uma **chave** que o mapa
(`path_map`) traduz num no. A `chave` aqui e a desse mapa, e e ela que torna o
teste de contrato capaz de apanhar a troca mais facil de fazer e mais dificil de
ver — dois destinos trocados no mapa de um encaminhador, que no grafo compilado
da o mesmo conjunto de arestas.
"""

from __future__ import annotations

from typing import Any, Final

from langgraph.graph import END, START

from ...esqueleto import TipoDeNo, derivar_arestas

#: A versao do grafo, SemVer. Vai na coluna `graph_version` da `tool_audit`
#: (§6.4) e do `llm_call_log` (KAM-030), e e o que o DoD pede por «SemVer do
#: grafo atribuido». Sobe no *minor* quando um no entra ou sai; no *major*
#: quando o estado deixa de ser compativel com um `interrupt` pendente (§12,
#: linha do versionamento).
#: **1.1.0 e nao 1.0.1:** o KAM-114 acrescenta dois nos (`draft_prepare` e
#: `draft_wait`) e a regra desta constante e «sobe no *minor* quando um no entra
#: ou sai». Nao e *major* porque o estado continua compativel com um `interrupt`
#: pendente: os campos que o concierge acrescenta sao novos e opcionais, e um
#: *checkpoint* escrito pela 1.0.0 lê-se sem eles — o `handoff_wait` de um
#: *thread* a espera retoma como antes.
#:
#: **1.2.0 e nao 1.1.1:** o KAM-037 acrescenta **um** no (`degraded_menu`) e a
#: regra e a mesma. Tambem nao e *major*, pela mesma leitura: o `degradado` que
#: o modo escreve e um campo novo e opcional do `ConversaState`, reiniciado em
#: cada turno pelo `CAMPOS_DO_TURNO`, e um *checkpoint* escrito pela 1.1.0 le-se
#: sem ele — um `draft_wait` ou um `handoff_wait` a espera retoma como antes,
#: porque nenhum dos dois o consulta.
#:
#: **O SemVer e a metade do «Eval-gate» do DoD que este ticket consegue
#: entregar.** A outra metade — «casos degradados no *golden*» — depende do gate
#: 13, que **nao existe** e nasce com o KAM-040; a caixa fica vazia, com a razao
#: escrita na secção de verificacao do bloco.
#:
#: **1.3.0 e nao 1.2.1:** o KAM-220 acrescenta **um** no (`quote_request`), e a
#: regra e a mesma. Nao e *major*: o `orcamento_oferecido` que ele le e um campo
#: novo e opcional, e um *checkpoint* escrito pela 1.2.0 le-se sem ele.
#:
#: **1.3.1:** o KAM-290 muda o que dois nos fazem — o `confirm_gate` guarda o
#: carrinho valido a espera e mostra-o outra vez, e o `create_order` propoe outra
#: vez no `PRICE_CHANGED` — e o criterio 6 do bloco manda subir quando um no muda.
#: E *patch*, como o 1.0.1 do dono (KAM-237): nenhum no nem aresta entra ou sai, e
#: nenhum campo do estado nasce (a marca `criacao_incerta` vive dentro do `cart`,
#: que ja existia). Um *checkpoint* da 1.3.0 le-se sem ela.
#:
#: **1.3.2:** o KAM-318 muda o que o `order_status` faz — um «paguei» declara o
#: pagamento manual pela `declarar_pagamento` — e da-lhe dois avisos. *Patch*,
#: pela regra do 1.3.1: nenhum no, aresta ou campo do estado entra ou sai.
#:
#: **1.4.0:** o KAM-358 acrescenta um campo ao estado que atravessa turnos
#: (`ultima_oferta`) e o aviso `ARTIGO_EM_FALTA`, atras da flag
#: `KAMBA_JORNADA_DO_VENDEDOR`. Nao e *patch* pela leitura do 1.3.2 (um campo do
#: estado entra); nao e *major*: um *checkpoint* da 1.3.2 le-se sem ele.
#:
#: **1.5.0:** o KAM-356 acrescenta a paginacao «ver mais» do §6.3 — um campo ao
#: estado que atravessa turnos (`paginacao`) e o aviso `PESQUISA_EXPIRADA`, atras
#: da mesma flag. Pela leitura do 1.4.0: nao e *patch* (um campo do estado entra);
#: nao e *major* (um *checkpoint* da 1.4.0 le-se sem ele). **Sem nos nem arestas
#: novos**: o «ver mais» reusa a intencao `produto` (aresta 11 -> `retrieve`) e o
#: `retrieve -> unknown_reply` (aresta 19), e as nove intencoes ficam fechadas.
#:
#: **1.6.0:** a emenda ao KAM-318 (o «paguei» de 2026-12-16 em `staging`)
#: acrescenta um campo ao estado que atravessa turnos (`pedido_por_escolher`),
#: atras da flag `KAMBA_PAGUEI_ESCOLHE_O_PEDIDO`. Pela leitura do 1.4.0: nao e
#: *patch*; nao e *major* (um *checkpoint* da 1.5.0 le-se sem ele). **Sem nos,
#: arestas nem avisos novos**: a resposta so com a referencia vai pela intencao
#: `encomenda` (aresta 14 -> `order_status`).
#: **1.6.1:** o aviso `PAGAMENTO_JA_PAGO` (emenda de 17-12 ao KAM-318); *patch*,
#: como a 1.3.2 que trouxe os dois do pagamento: sem campo, no nem aresta.
#: **1.7.0:** o KAM-426 acrescenta um campo ao estado, do turno
#: (`mensagens_do_turno`), as `ofertas` ao `cart` e os avisos `QUANTIDADE_EM_FALTA`,
#: `QUANTIDADE_ACIMA_DO_MAXIMO`, `PEDIDO_NAO_ENCONTRADO` e `COMPRA_POR_REPETIR`. Pela leitura do 1.4.0: nao e *patch*; nao e *major* (um
#: *checkpoint* da 1.6.1 le-se sem eles). Sem nos nem arestas novos.
#: **1.8.0:** o KAM-392 acrescenta um campo ao estado, do turno (`carrinho_do_turno`), as
#: chaves `precos`, `mudado_em` e `antes` ao `cart` e os avisos do carrinho de varias linhas,
#: atras da flag `KAMBA_CARRINHO_DE_VARIAS_LINHAS`. Pela leitura do 1.4.0: nao e *patch*; nao
#: e *major* (um *checkpoint* da 1.7.0 le-se sem eles). Sem nos nem arestas novos.
#: **1.8.1:** o `guard_in` deixa de recusar por fora de ambito o que o cliente escreve sobre o
#: carrinho que tem a espera ou a quantidade que se lhe perguntou (KAM-392, `staging`); *patch*, como a 1.3.1.
#: **1.8.2:** com o modelo em baixo, o `r_intent` deixa seguir os toques num produto, numa
#: quantidade e no «ver mais», que iam ao menu (KAM-458); *patch*, pela mesma leitura.
#: **1.9.0:** o KAM-459 acrescenta um campo ao estado que atravessa turnos
#: (`queda_do_carrinho`) e o aviso `FALHA_DE_MOMENTO`. Pela leitura do 1.4.0: nao e *patch*;
#: nao e *major* (um *checkpoint* de antes le-se sem ele). Sem nos nem arestas novos: a aresta
#: 22 continua, e so a toma uma queda do `cart_build` que dure.
#: **1.10.0:** o tradutor de escolhas acrescenta um campo ao estado, do turno
#: (`escolha_do_turno`), o aviso `QUAL_DAS_OPCOES` e a resposta escrita que vale pelo toque, atras
#: da flag `KAMBA_TRADUTOR_DE_ESCOLHAS` (KAM-458). Nenhuma aresta muda.
#: **1.11.0:** o KAM-460 acrescenta um campo ao estado que atravessa turnos
#: (`cancelamento_pedido`) e os avisos `PEDIDO_CONTINUA_REGISTADO` e `CANCELAMENTO_POR_CONFIRMAR`,
#: e o KAM-461 o aviso `TIRAR_OU_MANTER`. Pela leitura do 1.4.0: nao e *patch*; nao e *major*.
#: Sem nos nem arestas novos; com o modelo em baixo, o «cancelar» escrito segue para o `safe_reply`.
#: **1.12.0:** o KAM-409 acrescenta o no `payment_resume`, a saida `pay` do `classify`, o aviso
#: `SEM_PEDIDOS_POR_CONCLUIR` e as listas de encomendas do `order_status`, atras da flag
#: `KAMBA_CONSULTA_DA_ENCOMENDA`. Um *checkpoint* de antes le-se igual: nenhum campo entra.
#: **1.13.0:** o ponto de levantamento acrescenta as chaves `levantamento_ponto_id`,
#: `ponto_em_falta` e `pontos` ao `cart`, os quatro avisos dele e o toque `ponto:{id}`, atras da
#: flag `KAMBA_PONTOS_DE_LEVANTAMENTO` (KAM-397). Um *checkpoint* de antes le-se sem elas. Sem
#: nos nem arestas novos.
#: **1.13.1:** a referencia escrita a seguir ao «cancelar» diz que pedido se quer cancelar, e ja nao
#: vai a consulta (KAM-460, medido no telefone); *patch*, como a 1.8.1.
#: **1.14.0:** o meio de pagamento acrescenta as chaves `meios` e `encomenda_id` ao `cart`, os
#: dois avisos dele e os toques `meio:{meio}:{cart_id}` e `forma:…`, atras da flag
#: `KAMBA_MEIOS_DE_PAGAMENTO` (KAM-400). Um *checkpoint* de antes le-se sem elas. Sem nos nem
#: arestas novos: a pergunta toma a 23, e mudar o meio de um pedido registado a de retomar.
#: **1.15.0:** o carrinho guardado acrescenta as chaves `guardado_id`, `retomado_em`,
#: `faltam_artigos` e `substituiu` ao `cart` e os tres avisos dele, atras da flag
#: `KAMBA_CARRINHO_GUARDADO` (KAM-393). Um *checkpoint* de antes le-se igual. Sem nos nem arestas
#: novos.
#: **1.15.1:** o toque `cart:abrir:{cart_id}` («Ver o carrinho») e o pedido com o prazo de pagamento
#: terminado, que ja nao oferece pagar (KAM-471); *patch*, sem campo do estado, no nem aresta.
#: **1.16.0:** a identificacao do cliente acrescenta um campo que atravessa turnos
#: (`identificacao`), um do turno (`apagar_dados`), os tres avisos dela e os toques `dados:…`, atras
#: da flag `KAMBA_IDENTIFICACAO_DO_CLIENTE` (KAM-394). Um *checkpoint* de antes le-se sem eles. Sem
#: nos nem arestas novos: a pergunta toma a 23, e o pedido de apagar a 17.
#: **1.17.0:** a revisao do pedido acrescenta as chaves `valores`, `condicoes` e `refeito_de` ao
#: `cart` e os avisos dela, atras da flag `KAMBA_REVISAO_DA_ENCOMENDA` (KAM-398). Um *checkpoint*
#: de antes le-se sem elas. Sem nos nem arestas novos: «Alterar» e «Refazer pedido» tomam a 12.
#: **1.18.0:** o artigo em falta acrescenta o toque `falta:{saida}:{falta_id}`, que toma a saida
#: `pay`, e a consulta de uma encomenda diz a preparacao dela, a parte do pagamento (KAM-406). So
#: ha preparacao com a `COM_PREPARACAO` do COM. Um *checkpoint* de antes le-se igual. Sem nos nem
#: arestas novos.
#: **1.19.0:** a entrega ao domicilio acrescenta as chaves `entrega`, `zona_cotada`,
#: `entrega_esperada_minor` e `morada_id` ao `cart`, os doze avisos dela e os toques `modo:`,
#: `zona:` e `bairro:`, atras da flag `KAMBA_ENTREGA_AO_DOMICILIO` (KAM-395). O `guard_in` passa a
#: ler a morada antes do modelo. Um *checkpoint* de antes le-se igual. Sem nos nem arestas novos.
#: **1.20.0:** a ficha do produto acrescenta os toques `art:comprar:{sku}`, `art:detalhes:{sku}` e
#: `art:outro`, atras da flag `KAMBA_FICHA_DO_PRODUTO` (KAM-388). Sem campo do estado, no nem
#: aresta novos: os dois primeiros tomam a 11, e o ultimo a 17.
#: **1.20.1:** o toque `cart:nome:{cart_id}` abre a pergunta do nome, que passa a levar o carrinho a
#: que se volta (KAM-398). Um *checkpoint* de antes le-se igual. Sem campo do estado, no nem aresta.
#: **1.20.2:** uma mensagem do cliente sem texto (uma imagem, um documento) toma a 2 e acaba no
#: `ask_repeat`, em vez de repetir a frase do turno anterior (KAM-481); *patch*, sem no nem aresta.
#: **1.21.0:** cancelar uma encomenda acrescenta a chave `por_cancelar` ao `cancelamento_pedido`, o
#: aviso `PEDIDO_POR_CANCELAR` e os toques `desistir:`, `desistir:sim:` e `desistir:nao:`, que tomam a
#: saida `pay`, e o «sim» escrito que responde a pergunta (KAM-399). So saem com a
#: `COM_CANCELAMENTO` do COM. Um *checkpoint* de antes le-se igual. Sem nos nem arestas novos.
#: **1.22.0:** a entrega que falhou acrescenta o toque `dia:{numero}:{dia}:{periodo}`, que toma a
#: saida `pay`, e a consulta de uma encomenda diz a entrega dela, a parte do pagamento (KAM-408). So
#: ha entrega com a `COM_SAIDA_E_ENTREGA` do COM. Um *checkpoint* de antes le-se igual. Sem nos nem
#: arestas novos.
#: **1.23.0:** o menu de entrada acrescenta os toques `menu:comprar`, `menu:procurar` e `menu:ver`, e
#: uma saudacao oferece o que ficou a meio, atras da flag `KAMBA_MENU_DE_ENTRADA` (KAM-383). Sem
#: campo do estado, no nem aresta novos: os tres tomam a 17. Um *checkpoint* de antes le-se igual.
#: **1.23.1:** a imagem de um cliente que ficou guardada chega ao `asset_id` do estado, e o
#: `ask_repeat` responde-lhe com o toque `img:procurar`, que toma a 17 (KAM-384); *patch*, idem.
#: **1.23.2:** os avisos `NADA_NESSE_PRECO` e `NADA_COM_TUDO`, quando a pesquisa largou um filtro do
#: pedido, e o `cart_build` que entao mostra os parecidos em vez de por um deles no carrinho, atras
#: da flag `KAMBA_FILTROS_DA_PESQUISA` (KAM-386); *patch*, sem campo do estado, no nem aresta.
#: **1.24.0:** o campo `anexo` do estado, com o toque `anexo:{asset_id}:{charge_id}` da imagem que pode
#: ser um comprovativo, e o aviso `PEDE_COMPROVATIVO`, atras da flag
#: `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA` (KAM-402). Os toques resolvem-se antes do grafo: sem nos nem
#: arestas novos. Um *checkpoint* de antes le-se igual.
#: **1.25.0:** uma pesquisa sem resultados oferece as categorias da loja, e um artigo esgotado as
#: alternativas da mesma categoria, atras da flag `KAMBA_AJUDA_NA_PESQUISA` (KAM-387). O toque
#: `cat:{categoria}` toma a 11. O que se oferece vai no `draft["ajuda"]`, que e so do turno. Um
#: *checkpoint* de antes le-se igual. Sem campo do estado, no nem aresta novos.
#: **1.25.1:** o aviso `PONTO_SEM_STOCK`, quando o ponto de levantamento nao tem o carrinho inteiro
#: (KAM-391); *patch*, sem campo do estado, no nem aresta.
#: **1.26.0:** o campo `imagem_em` do estado, por onde as replicas sabem que uma fotografia e do album
#: que ja teve resposta (KAM-384), e o `stage` que passa a `done` quando a encomenda ja nao esta por
#: pagar (KAM-508). Um *checkpoint* de antes le-se igual. Sem no nem aresta novos.
#: **1.27.0:** a encomenda que ficou sem resposta acrescenta a chave `incerta` ao `cart` e o aviso
#: `ENCOMENDA_POR_CONFIRMAR`, atras da flag `KAMBA_ENCOMENDA_INCERTA` (KAM-440). Um *checkpoint* de antes
#: le-se sem ela. Sem nos nem arestas novos: o aviso nao toma a 26.
#: **1.28.0:** o campo `variante` do estado, com a escolha a meio de um produto com variantes, atras da
#: flag `KAMBA_VARIANTES` (KAM-389). O toque `var:{sku}:{eixo}:{valor}` e uma compra e toma a aresta
#: dela; a pergunta vai no `draft["variante"]`, que e so do turno. Um *checkpoint* de antes le-se igual.
#: Sem no nem aresta novos.
#: **1.29.0:** o que se sugere a quem junta um artigo acrescenta a chave `sugestao` ao `cart`, com o turno e
#: os `sku`, atras da flag `KAMBA_SUGESTOES` (KAM-413). O toque `cart:seguir:{cart_id}` e uma compra e toma a
#: aresta dela; a lista vai no `draft["sugestao"]`, que e so do turno. Um *checkpoint* de antes le-se igual.
#: Sem no nem aresta novos.
#: **1.29.1:** os toques `corr:{resposta}:{correccao_id}`, da mudanca que a loja propos numa encomenda
#: por pagar (KAM-411); *patch*, sem campo do estado, no nem aresta. So aparecem com a flag do COM.
#: **1.29.2:** o aviso `PELA_DESCRICAO`, quando o que se mostra e do tipo que o cliente descreveu, atras da flag
#: `KAMBA_PESQUISA_POR_DESCRICAO` (KAM-415); *patch*, sem campo do estado, no nem aresta.
#: **1.29.3:** o pedido da copia dos dados toma a saida do pedido de os apagar, atras da flag
#: `KAMBA_COPIA_DOS_DADOS` (KAM-576); *patch*, sem campo do estado, no nem aresta.
#: **1.30.0:** um campo que atravessa turnos, `pedido_visto`, atras da flag `KAMBA_ESTADO_DA_CONVERSA`
#: (KAM-587). Pela leitura do 1.4.0: nao e *patch*, e um *checkpoint* de antes le-se sem ele. Sem no nem aresta.
#: **1.30.1:** a chave `duvida` na `entrega` do `cart`, de quem escreveu uma morada que pode nao o ser, os toques
#: `morada:certa` e `morada:outra`, e o aviso `FALTAM_ARTIGOS` (KAM-598); *patch*, sem campo do estado, no nem
#: aresta: um *checkpoint* de antes le-se sem ela.
#: **1.31.0:** um campo que atravessa turnos, `fotos_vistas`, atras da flag `KAMBA_FOTO_DO_PRODUTO` (KAM-362). Um
#: *checkpoint* de antes le-se sem ele. Sem no nem aresta.
#: **1.31.1:** as chaves `antes` e `voltou` na `entrega` do `cart`, de quem ja tinha dado a morada e passou por levantar, e o
#: aviso `PEDIDO_JA_REGISTADO` (KAM-646), com a `reposta`.
#: **1.31.2:** os toques `recebi:sim:` e `recebi:nao:` (KAM-675), que so aparecem com a pergunta do COM ligada; *patch*,
#: sem campo do estado, no nem aresta.
#: **1.31.3:** o toque `menu:vende`, que toma a 11, e a chave `da_loja` da `ajuda` do `draft`, de quem pergunta o que a loja
#: vende (KAM-670); *patch*, sem campo do estado, no nem aresta. So com a flag `KAMBA_AJUDA_NA_PESQUISA`.
#: **1.31.4:** as chaves `stock_por_confirmar` e `ate` da lista de quantidades, e a `menos` do `carrinho_do_turno`
#: (KAM-679); *patch*, sem campo do estado, no nem aresta. So com a flag `KAMBA_TRADUTOR_DE_ESCOLHAS`.
#: **1.31.5:** a chave `pagar` da `escolha_do_turno`, que leva ao `payment_resume` quem pergunta por escrito como se paga
#: (KAM-681); *patch*, sem campo do estado, no nem aresta. So com a flag `KAMBA_CONSULTA_DA_ENCOMENDA`.
#: **1.31.6:** o toque `cat:tipo:`, de um tipo que a loja escreveu (KAM-668), pela mesma aresta do `cat:`; *patch*, sem
#: campo do estado, no nem aresta.
#: **1.31.7:** a chave `acima_do_maximo` do `cart`, de um pedido que passa o valor maximo da loja (KAM-682); *patch*, sem
#: campo do estado, no nem aresta: um *checkpoint* de antes le-se sem ela.
#: **1.31.8:** o aviso `FICAR_OU_JUNTAR` e os toques `cart:ficar:` e `cart:somar:` (KAM-685), pela aresta do `cart:`;
#: *patch*, sem campo do estado, no nem aresta.
VERSAO_DO_GRAFO: Final = "1.31.8"

#: Os **vinte e seis** nos, pela ordem do §7.4 e depois pela dos dois tickets
#: que a estenderam. O §7.4 fixa **vinte e um** e continua a fixa-los; os outros
#: tres sao os dois do KAM-114 e o do KAM-037. **A frase anterior dizia «os vinte e um nos» com vinte e
#: tres na lista imediatamente abaixo**, e com vinte e quatro depois deste ticket
#: — apanhado pela revisao adversarial (achado C12). Lista **fechada**: e por ela que o
#: teste de contrato mede «nenhum no a mais, nenhum a menos», e cada nome e
#: tambem etiqueta de nada — os nos nao sao etiqueta de metrica, e e de
#: proposito (o `docs/tecnica/08` §7.3 fixa a *allowlist* de campos de log, e
#: nao ha campo de no nenhum nela; que tambem nao se meca **por no** nao esta
#: escrito em sitio nenhum do canon, e fica aqui como decisao por tomar).
NOS: Final = (
    "ingest",
    "stt",
    "guard_in",
    "classify",
    "retrieve",
    "tools_read",
    "cart_build",
    "confirm_gate",
    "create_order",
    "order_status",
    "tools_info",
    "compose",
    "validate",
    "guard_out",
    "unknown_reply",
    "ask_repeat",
    "safe_reply",
    "send",
    "handoff_prepare",
    "handoff_wait",
    "handoff_close",
    # KAM-114: os dois do concierge. **Nao estao no §7.4**, que fixa vinte e um:
    # vem do bloco do ticket, que os nomeia nos Detalhes Tecnicos («nos
    # `draft_prepare` e `draft_wait`, sem efeitos antes do `interrupt()`»), e o
    # dicionario §3.34 declara-os.
    "draft_prepare",
    "draft_wait",
    # KAM-037: o no do modo deterministico. **Um e nao tres**, e a contagem e o
    # resultado de reutilizar: o `order_status`, o `tools_info`, o
    # `confirm_gate`, o `create_order` e o `handoff_prepare` servem o modo
    # degradado tal como estao (e o que o bloco manda), e o que nao existia era
    # o menu. O dicionario §3.35 declara-o.
    "degraded_menu",
    # KAM-220: o pedido de orcamento depois do botao «Pedir orcamento»
    # (`confirm:{oferta}`). E o no que chama o `request_quote` com a confirmacao do
    # passo 4, como o `create_order` chama o `criar_pedido`.
    "quote_request",
    # KAM-409: o «Ver como pagar» de um pedido por pagar (`pagar:{numero}`). Um no proprio
    # porque sai direito ao `send`: as instrucoes de uma conta levam um IBAN, que o `guard_out`
    # recusa.
    "payment_resume",
)

#: As nove intencoes do Vendedor (§7.3 linhas 11 a 17; dicionario §3.31).
#: **Nove e nao sete:** as linhas 11 e 14 levam duas cada uma.
INTENCOES: Final = (
    "produto",
    "preco_stock",
    "comprar",
    "confirmar",
    "pagamento_estado",
    "encomenda",
    "info_loja",
    "humano",
    "outro",
)

#: A confirmacao antiga ou invalida (§7.3 linha 24; dicionario §3.31). **Nao e
#: um dos onze erros tipados do §6.5**: nenhuma tool o devolve, nasce no
#: `confirm_gate`, e por isso nao entra no `CODIGOS` do `tls/erros.py` — entrava
#: no `CHECK` fechado da `tool_audit.error_code`, que e uma revisao de base de
#: dados para um valor que nenhuma linha de auditoria pode levar.
STALE_CONFIRMATION: Final = "STALE_CONFIRMATION"
#: KAM-646. Sai sempre **com** o `STALE_CONFIRMATION`, que e por quem o grafo encaminha: o «Confirmar» e do carrinho que ja
#: deu uma encomenda. A frase e a dele, porque «ja nao esta valida» deixava o cliente sem saber se encomendou.
PEDIDO_JA_REGISTADO: Final = "PEDIDO_JA_REGISTADO"

#: A consulta de um pedido sem o cliente ter dito qual (KAM-037). **Nao e um dos
#: onze erros tipados do §6.5** e nao e `NOT_FOUND`, e a distincao e a correccao
#: do achado C2 da revisao adversarial: «nao me disse qual» nao e «nao existe», e
#: confundir os dois dizia «Nao encontrei esse **artigo** no **catalogo** da
#: loja» a quem pediu o estado de um pedido. Nasce no `order_status`, como o
#: `STALE_CONFIRMATION` nasce no `confirm_gate`, pelo que tambem nao entra no
#: `CODIGOS` do `tls/erros.py` — entrava no `CHECK` fechado da
#: `tool_audit.error_code`, que e uma revisao de base de dados para um valor que
#: nenhuma linha de auditoria pode levar.
REFERENCIA_EM_FALTA: Final = "REFERENCIA_EM_FALTA"

#: Um pedido de compra que nao nomeia o artigo, sem oferta recente a que se
#: refira (KAM-358, «quero comprar 1»). Pela razao do `REFERENCIA_EM_FALTA`:
#: «nao me disse qual» nao e «nao existe», e o `NOT_FOUND` dizia ao cliente que o
#: artigo nao existia. Nasce no `cart_build`, so com a flag da jornada ligada.
ARTIGO_EM_FALTA: Final = "ARTIGO_EM_FALTA"

#: Um «ver mais» de uma pesquisa antiga (KAM-356): o cursor do botao `mais:` ja
#: nao casa a continuacao guardada, ou passou o prazo do carrinho. Pela razao do
#: `ARTIGO_EM_FALTA`: «ja nao vale» nao e «nao existe», nasce no `retrieve` (nao
#: num backend) e mostra-se no `unknown_reply`. So com a flag da jornada ligada.
PESQUISA_EXPIRADA: Final = "PESQUISA_EXPIRADA"

#: KAM-386. A loja tem o produto, mas nada cumpre tudo o que o cliente pediu, e a pesquisa largou o
#: que esvaziava: so o preco, ou outra coisa. O que se mostra a seguir e so o mais parecido.
NADA_NESSE_PRECO: Final = "NADA_NESSE_PRECO"
NADA_COM_TUDO: Final = "NADA_COM_TUDO"
#: KAM-415. O que se mostra e do tipo que o cliente descreveu, e nao tem o nome que ele escreveu.
PELA_DESCRICAO: Final = "PELA_DESCRICAO"
AVISOS_DOS_FILTROS: Final = (NADA_NESSE_PRECO, NADA_COM_TUDO)

#: As tres perguntas da normalizacao PT-AO (KAM-062, `docs/tecnica/05` §5). O
#: `search_catalog` devolve-as e o `retrieve` poe-nas aqui; o `unknown_reply`
#: faz **uma** delas, pela ordem desta tupla. Nao sao erros de tool, pela razao
#: do `STALE_CONFIRMATION`: nascem da pergunta do cliente, nao do *backend*.
#:
#: * `TERMO_AMBIGUO` — um termo com mais de um sentido («telefone»: telemovel ou
#:   telefone fixo), que se pergunta em vez de se corrigir em silencio;
#: * `MOEDA_ESTRANGEIRA` — um preco noutra moeda que nao a AOA (§5.2);
#: * `TERMO_DESCONHECIDO` — uma palavra que nem o lexico nem o vocabulario da
#:   loja resolvem (§5.3).
TERMO_AMBIGUO: Final = "TERMO_AMBIGUO"
MOEDA_ESTRANGEIRA: Final = "MOEDA_ESTRANGEIRA"
TERMO_DESCONHECIDO: Final = "TERMO_DESCONHECIDO"
PERGUNTAS_DO_IDX: Final = (TERMO_AMBIGUO, MOEDA_ESTRANGEIRA, TERMO_DESCONHECIDO)

#: Os do Orcamento expresso (KAM-220). Nascem nos nossos nos, e nao num
#: *backend*, pela razao do `STALE_CONFIRMATION`:
#:
#: * `ORCAMENTO_PEDIDO` — o pedido seguiu ao dono (o `request_quote` correu);
#: * `ORCAMENTO_INDISPONIVEL` — o pedido nao se fez: sem o modulo, balde
#:   esgotado, fora do catalogo, ou a tool recusou;
#: * `ORCAMENTO_EM_CURSO` — um «aceito» antes de haver proposta para aceitar;
#: * `ORCAMENTO_FECHADO` — um «aceito» de uma proposta expirada, cancelada ou
#:   vencida, que nao se aceita (criterio 9 do KAM-123).
ORCAMENTO_PEDIDO: Final = "ORCAMENTO_PEDIDO"
ORCAMENTO_INDISPONIVEL: Final = "ORCAMENTO_INDISPONIVEL"
ORCAMENTO_EM_CURSO: Final = "ORCAMENTO_EM_CURSO"
ORCAMENTO_FECHADO: Final = "ORCAMENTO_FECHADO"
AVISOS_DO_ORCAMENTO: Final = (
    ORCAMENTO_PEDIDO,
    ORCAMENTO_INDISPONIVEL,
    ORCAMENTO_EM_CURSO,
    ORCAMENTO_FECHADO,
)

#: Os do pagamento manual (KAM-318). Nascem no `order_status`, pela razao do
#: `STALE_CONFIRMATION`:
#:
#: * `PAGAMENTO_DECLARADO` — a `declarar_pagamento` registou o «paguei» (ou ja o
#:   tinha registado); a frase e o `AVISOS.aoCliente` do `manual.ts`;
#: * `PAGAMENTO_QUAL_PEDIDO` — o contacto tem mais de um pedido a espera de
#:   pagamento manual, e nao disse qual;
#: * `PAGAMENTO_JA_PAGO` — o numero dado e de um pedido do contacto ja pago (so
#:   com a `KAMBA_PAGUEI_ESCOLHE_O_PEDIDO`; texto aprovado pelo fundador a 2026-12-17).
PAGAMENTO_DECLARADO: Final = "PAGAMENTO_DECLARADO"
#: O `fact_id` do numero do pedido que o «paguei» declarou (KAM-584).
PEDIDO_DECLARADO: Final = "pedido_declarado"
PAGAMENTO_QUAL_PEDIDO: Final = "PAGAMENTO_QUAL_PEDIDO"
PAGAMENTO_JA_PAGO: Final = "PAGAMENTO_JA_PAGO"
AVISOS_DO_PAGAMENTO: Final = (PAGAMENTO_DECLARADO, PAGAMENTO_QUAL_PEDIDO, PAGAMENTO_JA_PAGO)

#: KAM-402. O pagamento declarado e por transferencia, e a loja recebe o comprovativo por aqui.
PEDE_COMPROVATIVO: Final = "PEDE_COMPROVATIVO"

#: Os quatro do KAM-426. Nascem em nos nossos, pela razao do `STALE_CONFIRMATION`:
#:
#: * `QUANTIDADE_EM_FALTA` — o cliente quer o artigo e nao se percebe quantos («camisa
#:   azul 5», «2 ou 3», «umas camisas»). Pergunta-se, e nao se propoe carrinho;
#: * `PEDIDO_NAO_ENCONTRADO` — a referencia dada nao e de um pedido deste contacto. O
#:   `NOT_FOUND` diz «esse artigo no catalogo», e isto e um pedido.
QUANTIDADE_EM_FALTA: Final = "QUANTIDADE_EM_FALTA"
PEDIDO_NAO_ENCONTRADO: Final = "PEDIDO_NAO_ENCONTRADO"
#: O cliente pediu mais unidades do que o carrinho leva: diz-se, e oferece-se a loja.
QUANTIDADE_ACIMA_DO_MAXIMO: Final = "QUANTIDADE_ACIMA_DO_MAXIMO"
#: O lote trazia um pagamento ou um pedido por consultar **e** uma compra: trata-se o
#: primeiro, e diz-se que a compra ficou por tratar.
COMPRA_POR_REPETIR: Final = "COMPRA_POR_REPETIR"

#: KAM-459. O COM ou o IDX nao responderam ao `cart_build`, e a queda ainda e curta: pede-se
#: ao cliente que tente outra vez. **Nao e um `UPSTREAM_*`**: esse vai a uma pessoa pela
#: aresta 22.
FALHA_DE_MOMENTO: Final = "FALHA_DE_MOMENTO"

#: KAM-440. O COM nao respondeu ao «Confirmar» nem a pergunta que se fez a seguir, e a duvida ficou
#: escrita: ha quem volte a perguntar. **Nao e um `UPSTREAM_*`**: esse vai a uma pessoa pela aresta 26.
ENCOMENDA_POR_CONFIRMAR: Final = "ENCOMENDA_POR_CONFIRMAR"

#: Os do carrinho de varias linhas (KAM-392), so com a flag dele. Nascem no `linhas.py`, pela
#: razao do `STALE_CONFIRMATION`:
#:
#: * `MUDAR_O_QUE` — a resposta ao botao «Mudar carrinho»;
#: * `CONTINUAR_A_COMPRAR`, `ALTERAR_QUAL`, `REMOVER_QUAL` — a resposta a um toque na lista;
#: * `CARRINHO_VAZIO` — saiu a ultima linha, ou o toque veio sem carrinho;
#: * `CARRINHO_VENCIDO` — o carrinho passou do prazo, e as linhas dele cairam;
#: * `LISTA_ANTIGA` — o toque e de uma versao anterior do carrinho, que se mostra outra vez;
#: * `PEDIDO_POR_VERIFICAR` — o toque e num carrinho cuja encomenda pode ter nascido;
#: * `CARRINHO_CHEIO` — o artigo novo passava o `MAXIMO_DE_LINHAS_DO_CARRINHO`;
#: * `CARRINHO_POR_ACTUALIZAR` — o COM nao respondeu, e o carrinho anterior fica. **Nao e um
#:   `UPSTREAM_*`**: esse vai a uma pessoa pela aresta 22;
#: * `CARRINHO_GUARDADO` — o carrinho que o cliente deixou noutra conversa voltou (KAM-393);
#: * `CARRINHO_SUBSTITUIDO` — o artigo novo comecou outro, e o guardado deixou de contar (KAM-393);
#: * `ARTIGO_FORA_DA_LOJA` — o carrinho voltou sem um artigo que ja nao se pode nomear (KAM-393);
#: * `ARTIGO_RETIRADO` e `ARTIGO_RETIRADO_SEM_STOCK` — o COM recusou uma linha que la estava.
MUDAR_O_QUE: Final = "MUDAR_O_QUE"
CONTINUAR_A_COMPRAR: Final = "CONTINUAR_A_COMPRAR"
ALTERAR_QUAL: Final = "ALTERAR_QUAL"
REMOVER_QUAL: Final = "REMOVER_QUAL"
CARRINHO_VAZIO: Final = "CARRINHO_VAZIO"
CARRINHO_VENCIDO: Final = "CARRINHO_VENCIDO"
LISTA_ANTIGA: Final = "LISTA_ANTIGA"
#: A frase pedia mais do que um artigo, e nem todos se acharam pelo nome (KAM-598).
FALTAM_ARTIGOS: Final = "FALTAM_ARTIGOS"
PEDIDO_POR_VERIFICAR: Final = "PEDIDO_POR_VERIFICAR"
CARRINHO_CHEIO: Final = "CARRINHO_CHEIO"
CARRINHO_POR_ACTUALIZAR: Final = "CARRINHO_POR_ACTUALIZAR"
ARTIGO_RETIRADO: Final = "ARTIGO_RETIRADO"
ARTIGO_RETIRADO_SEM_STOCK: Final = "ARTIGO_RETIRADO_SEM_STOCK"
CARRINHO_GUARDADO: Final = "CARRINHO_GUARDADO"
CARRINHO_SUBSTITUIDO: Final = "CARRINHO_SUBSTITUIDO"
ARTIGO_FORA_DA_LOJA: Final = "ARTIGO_FORA_DA_LOJA"
AVISOS_DO_CARRINHO: Final = (
    MUDAR_O_QUE,
    CONTINUAR_A_COMPRAR,
    ALTERAR_QUAL,
    REMOVER_QUAL,
    CARRINHO_VAZIO,
    CARRINHO_VENCIDO,
    LISTA_ANTIGA,
    FALTAM_ARTIGOS,
    PEDIDO_POR_VERIFICAR,
    CARRINHO_CHEIO,
    CARRINHO_POR_ACTUALIZAR,
    ARTIGO_RETIRADO,
    ARTIGO_RETIRADO_SEM_STOCK,
    CARRINHO_GUARDADO,
    CARRINHO_SUBSTITUIDO,
    ARTIGO_FORA_DA_LOJA,
)

#: Os dos dados do cliente (KAM-394), so com a flag deles. Nascem no `identificacao.py`:
#:
#: * `DADOS_EM_FALTA` — ha uma pergunta aberta: o `compose` di-la, com o motivo de se repetir;
#: * `DADOS_COMPLETOS` — o cliente respondeu a ultima, e o carrinho volta com o «Confirmar»;
#: * `DADOS_INDISPONIVEIS` — nao se conseguiu saber o que falta: nada se encomendou.
DADOS_EM_FALTA: Final = "DADOS_EM_FALTA"
DADOS_COMPLETOS: Final = "DADOS_COMPLETOS"
DADOS_INDISPONIVEIS: Final = "DADOS_INDISPONIVEIS"
AVISOS_DOS_DADOS: Final = (DADOS_EM_FALTA, DADOS_COMPLETOS, DADOS_INDISPONIVEIS)

#: Os do ponto de levantamento (KAM-397), so com a flag dele. Nascem do `levantamento` que o COM
#: devolve com a proposta: o carrinho esta certo, e so nao se confirma sem saber onde se levanta.
#:
#: * `PONTO_POR_ESCOLHER` — a loja tem mais do que um;
#: * `PONTO_INDISPONIVEL` — o escolhido foi desligado entretanto: mostram-se os de agora;
#: * `PONTO_SEM_STOCK` — nesse, ou em nenhum, ha o carrinho inteiro (KAM-391): escolhe-se outro
#:   dos que o tem, ou muda-se o carrinho;
#: * `LOJA_SEM_PONTOS` — nao ha nenhum: vai a um colega;
#: * `PONTO_POR_LER` — a leitura passou o prazo. **Nao e um `UPSTREAM_*`**, pela razao do
#:   `CARRINHO_POR_ACTUALIZAR`.
PONTO_POR_ESCOLHER: Final = "PONTO_POR_ESCOLHER"
PONTO_INDISPONIVEL: Final = "PONTO_INDISPONIVEL"
PONTO_SEM_STOCK: Final = "PONTO_SEM_STOCK"
LOJA_SEM_PONTOS: Final = "LOJA_SEM_PONTOS"
PONTO_POR_LER: Final = "PONTO_POR_LER"
AVISOS_DO_LEVANTAMENTO: Final = (
    PONTO_POR_ESCOLHER,
    PONTO_INDISPONIVEL,
    PONTO_SEM_STOCK,
    LOJA_SEM_PONTOS,
    PONTO_POR_LER,
)

#: Os da revisao do pedido (KAM-398), so com a flag dela:
#:
#: * `ALTERAR_O_PEDIDO` — a resposta ao botao «Alterar»;
#: * `PONTO_UNICO` — pediu outro ponto de levantamento, e o pedido so se levanta neste;
#: * `PEDIDO_REFEITO` — o pedido que expirou voltou como carrinho, revalidado;
#: * `ARTIGO_FORA_DO_PEDIDO` — voltou sem um artigo que ja nao se pode nomear;
#: * `PEDIDO_JA_REFEITO` — o mesmo toque, depois de confirmado o que ele trouxe;
#: * `CARRINHO_POR_FECHAR` — ha outro carrinho a espera, que nao se troca pelo pedido;
#: * `PEDIDO_POR_REFAZER` — nao ha o que refazer: outro contacto, ou nada que se possa mostrar;
#: * `PEDIDO_AINDA_CONTA` — e dele, e ja nao esta expirado: o pagamento chegou tarde e contou.
ALTERAR_O_PEDIDO: Final = "ALTERAR_O_PEDIDO"
PONTO_UNICO: Final = "PONTO_UNICO"
PEDIDO_REFEITO: Final = "PEDIDO_REFEITO"
ARTIGO_FORA_DO_PEDIDO: Final = "ARTIGO_FORA_DO_PEDIDO"
PEDIDO_JA_REFEITO: Final = "PEDIDO_JA_REFEITO"
CARRINHO_POR_FECHAR: Final = "CARRINHO_POR_FECHAR"
PEDIDO_POR_REFAZER: Final = "PEDIDO_POR_REFAZER"
PEDIDO_AINDA_CONTA: Final = "PEDIDO_AINDA_CONTA"
AVISOS_DA_REVISAO: Final = (
    ALTERAR_O_PEDIDO,
    PONTO_UNICO,
    PEDIDO_REFEITO,
    ARTIGO_FORA_DO_PEDIDO,
    PEDIDO_JA_REFEITO,
    CARRINHO_POR_FECHAR,
    PEDIDO_POR_REFAZER,
    PEDIDO_AINDA_CONTA,
)

#: Os do meio de pagamento (KAM-400), so com a flag dele:
#:
#: * `MEIO_POR_ESCOLHER` — o cliente confirmou e a loja tem mais do que um: pergunta-se;
#: * `MEIO_INDISPONIVEL` — o escolhido foi desligado entretanto: mostram-se os de agora.
#:
#: Uma loja sem nenhum nao precisa de aviso: o `compose` le-o no `cart`.
MEIO_POR_ESCOLHER: Final = "MEIO_POR_ESCOLHER"
MEIO_INDISPONIVEL: Final = "MEIO_INDISPONIVEL"
AVISOS_DO_MEIO: Final = (MEIO_POR_ESCOLHER, MEIO_INDISPONIVEL)

#: Os da entrega ao domicilio (KAM-395), so com a flag dela. Dizem o que aconteceu; **a pergunta
#: seguinte nao e um aviso**: o `compose` le-a na escolha do carrinho.
#:
#: * `SEM_ENTREGA` — a loja deixou de entregar, e o cliente tinha escolhido a entrega;
#: * `ZONA_INDISPONIVEL` — a zona escolhida foi desligada entretanto;
#: * `ZONA_POR_ESCOLHER` — o sitio escrito pode ser mais do que uma;
#: * `FORA_DAS_ZONAS` — «Outra zona», ou um sitio que nao e de nenhuma;
#: * `FORA_DESTAS_ZONAS` — o mesmo, a quem ainda nao viu a lista: sai com ela (KAM-642);
#: * `BAIRRO_DE_OUTRA_ZONA` — o bairro e doutra zona, e e o preco dessa que conta;
#: * `PIN_ANTES_DA_ZONA` — a localizacao veio antes da zona, que ela nao decide;
#: * `PIN_POR_LER` — a localizacao nao ficou guardada;
#: * `ENTREGA_POR_LER` — o COM nao respondeu. **Nao e um `UPSTREAM_*`**, pela razao do
#:   `CARRINHO_POR_ACTUALIZAR`;
#: * `MORADA_POR_REPETIR` — a encomenda nao nasceu porque a morada ja nao servia;
#: * `SEM_LEVANTAMENTO` — o cliente quer levantar, e a loja so entrega;
#: * `MORADA_ANTES_DA_ZONA` — a rua veio antes da zona, e sem ela nao se guarda;
#: * `ENTREGA_OUTRA_MENSAGEM` — a morada ficou guardada, e a mensagem ao lado ficou por tratar.
SEM_ENTREGA: Final = "SEM_ENTREGA"
ZONA_INDISPONIVEL: Final = "ZONA_INDISPONIVEL"
ZONA_POR_ESCOLHER: Final = "ZONA_POR_ESCOLHER"
FORA_DAS_ZONAS: Final = "FORA_DAS_ZONAS"
FORA_DESTAS_ZONAS: Final = "FORA_DESTAS_ZONAS"
#: KAM-642. «amanhã» em resposta a uma pergunta da entrega: sai com ela outra vez.
DIA_COM_A_LOJA: Final = "DIA_COM_A_LOJA"
BAIRRO_DE_OUTRA_ZONA: Final = "BAIRRO_DE_OUTRA_ZONA"
PIN_ANTES_DA_ZONA: Final = "PIN_ANTES_DA_ZONA"
PIN_POR_LER: Final = "PIN_POR_LER"
ENTREGA_POR_LER: Final = "ENTREGA_POR_LER"
MORADA_POR_REPETIR: Final = "MORADA_POR_REPETIR"
SEM_LEVANTAMENTO: Final = "SEM_LEVANTAMENTO"
MORADA_ANTES_DA_ZONA: Final = "MORADA_ANTES_DA_ZONA"
ENTREGA_OUTRA_MENSAGEM: Final = "ENTREGA_OUTRA_MENSAGEM"
AVISOS_DA_ENTREGA: Final = (
    SEM_ENTREGA,
    ZONA_INDISPONIVEL,
    ZONA_POR_ESCOLHER,
    FORA_DAS_ZONAS,
    FORA_DESTAS_ZONAS,
    DIA_COM_A_LOJA,
    BAIRRO_DE_OUTRA_ZONA,
    PIN_ANTES_DA_ZONA,
    PIN_POR_LER,
    ENTREGA_POR_LER,
    MORADA_POR_REPETIR,
    SEM_LEVANTAMENTO,
    MORADA_ANTES_DA_ZONA,
    ENTREGA_OUTRA_MENSAGEM,
)

#: KAM-458. A resposta escrita casa com mais do que uma opcao, ou com uma posicao que a lista nao
#: tem: mostram-se as opcoes outra vez, sem adivinhar.
QUAL_DAS_OPCOES: Final = "QUAL_DAS_OPCOES"

#: KAM-460. O cliente pediu para cancelar **e**, no mesmo lote, outra coisa. Quem so cancela
#: recebe a resposta inteira pelo `safe_reply` (`cancelamento.py`), sem aviso:
#:
#: * `CARRINHO_LARGADO` — o «cancelar» largou um carrinho, e o turno diz tambem o que continua;
#: * `PEDIDO_CONTINUA_REGISTADO` — ha uma encomenda por concluir, que o «cancelar» nao cancela;
#: * `PEDIDO_POR_CANCELAR` — a mesma, quando ja se cancela por aqui (KAM-399): diz como se pede;
#: * `CANCELAMENTO_POR_CONFIRMAR` — o COM nao respondeu, e nao se sabe se ha.
CARRINHO_LARGADO: Final = "CARRINHO_LARGADO"
PEDIDO_CONTINUA_REGISTADO: Final = "PEDIDO_CONTINUA_REGISTADO"
PEDIDO_POR_CANCELAR: Final = "PEDIDO_POR_CANCELAR"
CANCELAMENTO_POR_CONFIRMAR: Final = "CANCELAMENTO_POR_CONFIRMAR"

#: KAM-461. Com a lista de remover aberta, a frase nomeia um artigo e nao diz que e para o tirar
#: («quero a azul»): pergunta-se, com o carrinho como estava.
TIRAR_OU_MANTER: Final = "TIRAR_OU_MANTER"

#: KAM-685. «quero 4 carregadores» com tres no carrinho: tanto podem ser quatro ao todo como mais quatro.
FICAR_OU_JUNTAR: Final = "FICAR_OU_JUNTAR"

#: KAM-409. O contacto perguntou por um pedido e nao tem nenhum por concluir nesta loja.
SEM_PEDIDOS_POR_CONCLUIR: Final = "SEM_PEDIDOS_POR_CONCLUIR"

#: O dominio fechado de `state.avisos` (emenda 1.40, mais o do KAM-037 e os tres
#: do KAM-062). Os sete primeiros sao erros tipados do §6.5 que o §6.5 manda o
#: `compose` explicar; os outros nascem em nos nossos. **Fechado** porque o `compose` decide por
#: valor conhecido: um aviso que ele nao conheca cai na explicacao de omissao, e
#: a de omissao nao e a de uma recusa por regra.
AVISOS: Final = (
    "NOT_FOUND",
    "OUT_OF_STOCK",
    "PRICE_CHANGED",
    "LIMIT_EXCEEDED",
    "VALIDATION_ERROR",
    "UPSTREAM_TIMEOUT",
    "UPSTREAM_DOWN",
    STALE_CONFIRMATION,
    PEDIDO_JA_REGISTADO,
    REFERENCIA_EM_FALTA,
    *PERGUNTAS_DO_IDX,
    ARTIGO_EM_FALTA,
    PESQUISA_EXPIRADA,
    *AVISOS_DOS_FILTROS,
    PELA_DESCRICAO,
    *AVISOS_DO_ORCAMENTO,
    *AVISOS_DO_PAGAMENTO,
    PEDE_COMPROVATIVO,
    QUANTIDADE_EM_FALTA,
    PEDIDO_NAO_ENCONTRADO,
    COMPRA_POR_REPETIR,
    QUANTIDADE_ACIMA_DO_MAXIMO,
    *AVISOS_DO_CARRINHO,
    *AVISOS_DO_LEVANTAMENTO,
    *AVISOS_DO_MEIO,
    *AVISOS_DOS_DADOS,
    *AVISOS_DA_ENTREGA,
    *AVISOS_DA_REVISAO,
    QUAL_DAS_OPCOES,
    FALHA_DE_MOMENTO,
    ENCOMENDA_POR_CONFIRMAR,
    CARRINHO_LARGADO,
    PEDIDO_CONTINUA_REGISTADO,
    PEDIDO_POR_CANCELAR,
    CANCELAMENTO_POR_CONFIRMAR,
    TIRAR_OU_MANTER,
    FICAR_OU_JUNTAR,
    SEM_PEDIDOS_POR_CONCLUIR,
)

#: Os desfechos da linha 4 — porque e que um turno nao corre (§3.31).
RECUSAS: Final = ("turno_repetido", "contacto_bloqueado", "ritmo")

#: Os seis veredictos da guarda de entrada (§7.3 linhas 8 a 10; §8.4).
VEREDICTOS_DE_GUARDA: Final = (
    "ok",
    "injection",
    "abuse",
    "out_of_domain",
    "card_data",
    "sensitive",
)


#: As saidas do `classify`: a chave que o `r_intent` devolve -> o no. As
#: intencoes do `INTENCOES` juntam-se em nove chaves (§7.3 linhas 11 a 17, mais
#: a `menu` do modo deterministico, KAM-037, e a `pay` do toque em «Ver como pagar», KAM-409).
HANDLES: Final = {
    "search": "retrieve",
    "buy": "cart_build",
    "confirm": "confirm_gate",
    "status": "order_status",
    "info": "tools_info",
    "human": "handoff_prepare",
    "other": "safe_reply",
    "menu": "degraded_menu",
    "pay": "payment_resume",
}

#: Os nos de trabalho e o tipo de cada um (`esqueleto.TipoDeNo`). O tipo diz a
#: forma das saidas, nao o efeito: o `cart_build` e `commit` porque sai como o
#: `create_order` (`ok` ou `down`).
TRABALHO: Final = {
    "retrieve": (TipoDeNo.READ, {"segue": "tools_read", "falha": "unknown_reply"}),
    "tools_read": (TipoDeNo.INFO, {}),
    "cart_build": (TipoDeNo.COMMIT, {}),
    # O botao `confirm:{oferta}` do orcamento (KAM-220) chega pelo mesmo
    # `confirm_gate` que o do carrinho: o `classify` nao distingue os dois.
    "confirm_gate": (TipoDeNo.CONFIRM, {"segue": "create_order", "extras": {"orcamento": "quote_request"}}),
    "create_order": (TipoDeNo.COMMIT, {}),
    "order_status": (TipoDeNo.INFO, {}),
    "tools_info": (TipoDeNo.INFO, {}),
    "unknown_reply": (TipoDeNo.REPLY, {}),
    # O modo deterministico sai pelo `validate`, como o `compose`: o criterio 5
    # do KAM-037 manda o validador aplicar-se tambem aqui.
    "degraded_menu": (TipoDeNo.MENU, {}),
    "quote_request": (TipoDeNo.INFO, {}),
    "payment_resume": (TipoDeNo.REPLY, {}),
}

#: As cinquenta e duas arestas do grafo, derivadas. Recusa ao carregar o modulo uma
#: declaracao fora do catalogo.
ARESTAS: Final = derivar_arestas(HANDLES, TRABALHO)


def pares() -> frozenset[tuple[str, str]]:
    """As arestas como pares `(de, para)` — o que se compara com o compilado."""
    return frozenset((a.de, a.para) for a in ARESTAS)


def pares_do_compilado(compilado: Any) -> frozenset[tuple[str, str]]:
    """As arestas do grafo **compilado**, lidas do LangGraph.

    E o `get_graph()` do `CompiledStateGraph` e nao a nossa tabela: um teste que
    comparasse a tabela consigo mesma nao prova nada sobre o grafo que vai
    correr. Foi a licao que o criterio 3 do KAM-027 pagou — «esse teste contra um
    objecto inventado prova que o nosso `nos_do_grafo` le o nosso proprio duplo».
    """
    desenho = compilado.get_graph()
    return frozenset((a.source, a.target) for a in desenho.edges)


def nos_do_compilado(compilado: Any) -> frozenset[str]:
    """Os nos do grafo compilado, **sem** os sentinelas do LangGraph.

    O `__start__` e o `__end__` que o `get_graph()` devolve nao sao nos nossos:
    contá-los dava vinte e tres onde o §7.4 escreve vinte e um, e foi a mutacao
    `os sentinelas do LangGraph passam a contar como nos` do KAM-027.
    """
    return frozenset(compilado.get_graph().nodes) - {START, END}
