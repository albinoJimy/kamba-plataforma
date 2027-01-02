"""A saida do AGR: o evento de resposta do turno (KAM-224).

Ate aqui a `PortaDeSaida` do grafo era a `SaidaPorLigar` (KAM-186): levantava,
a rota dava 503 `saida_por_ligar`, e nenhuma resposta saia. O fundador decidiu a
2026-11-19 (decisao 2 do bloco do KAM-217, opcao A) que a resposta sai como um
evento pela `platform.evt_emitir`, pelo barramento do KAM-006. Esta e essa porta.

## O que o `enfileirar` faz, numa transaccao so

    BEGIN; SET LOCAL app.tenant_id                    (tenant_guard.tx)
      INSERT agent_replies ... ON CONFLICT (tenant_id, chave) DO NOTHING
        RETURNING reply_id
      se nasceu: SELECT platform.evt_emitir('agent.replied', ..., payload)
    COMMIT

**O texto fica na `platform.agent_replies`, e o evento leva o `reply_id`.** O
lint de PII do *gate* 7 recusa um campo `texto` num *payload* (a regra do
`docs/tecnica/06` §7.1, «sem PII crua em eventos»), e uma resposta a um cliente
pode levar o nome dele. E a forma da decisao 1 do mesmo dia: uma fonte
persistida que se le por identificador. Os consumidores (o `outbound` do
`worker-canal` e o `painel` do `onboarding-web`) leem a linha pelo `reply_id`.

**Um turno repetido nao emite duas vezes.** A chave e a que o grafo ja calcula
para o envio (`turn_id:seq`, `{draft_id}:send`, `{handoff_id}:msg`), e e a
mesma na segunda volta (`turno.py`, «A repeticao e a chave»). O `UNIQUE
(tenant_id, chave)` faz o segundo `INSERT` nao inserir, e sem linha nova nao ha
evento: linha e evento nascem juntos ou nao nascem.

## «Na transaccao do turno», e o que isso pode querer dizer aqui

O turno do AGR nao e uma transaccao de base: o estado vai ao *checkpoint* pelo
papel `kamba_agr`, noutra ligacao, e um papel nao ve o esquema do outro
(KAM-026). O que fica atomico e o que a decisao pede que seja: **a resposta e o
evento**, na transaccao que o `send` do turno abre. Se o processo morrer depois
do `COMMIT` e antes de o *checkpoint* gravar o `send`, o turno repete-se, a
chave e a mesma, e o `INSERT` nao insere: a resposta sai uma vez.

## Uma ligacao por envio

Pela razao da `PortaDeConfirmacao` do KAM-211: o `tenant_guard` recusa uma
segunda transaccao na mesma ligacao, e uma tomada guardada pedia um trinco.

**A ida a base corre fora da *event loop*** (KAM-227). A `PortaDeSaida` do grafo
e `async`, os tres nos que enviam (`send`, `handoff_prepare`, `handoff_close`)
fazem `await`, e o `enfileirar` passa a ligacao, as duas instrucoes e o `COMMIT`
a uma *thread* com o `asyncio.to_thread` — a travessia do `conversa.py` e do
`checkpointer.py`. Uma base lenta atrasa o turno que envia e nao os outros. O
`emitir_resposta` continua sincrono: e o corpo que corre na *thread*.

Um cancelamento a meio nao corta a *thread* (o `to_thread` nao cancela), mas
nao ha nada partilhado a proteger: a ligacao e so deste envio, e a *thread*
fecha-a. Se o `COMMIT` chegou, o turno repete-se com a mesma chave e o `INSERT`
nao insere.

## O inicio do turno

O `PreSendGuard` do KAM-018 recusa um envio do bot sem `turnoIniciadoEm`
(`sem_turno`). O `turno.py` poe-no num `ContextVar` (`INICIO_DO_TURNO`) antes de
ler a palavra da conversa, e as tarefas dos nos herdam-no. Fora de um turno — a
retoma do *handoff* e a decisao do concierge, que nao passam pelo executor —
vale o instante do envio, que e quando a retoma comecou a responder.
"""

from __future__ import annotations

import asyncio
import base64
import contextvars
import datetime
import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from kamba_core import tenant_guard
from kamba_core.idx.ajuda import MARCA_DE_TIPO, tipo_da_loja
from kamba_core.storage import ChaveForaDoTenantError, ChaveInvalidaError, Ctx
from kamba_core.storage.chave import chave_do_ctx

from . import loja_parada
from .passos_do_turno import Passo, medido

#: O tipo do evento. Dicionario §3.5 e §3.80 (emenda 1.118).
TIPO: Final = "agent.replied"

#: A versao que o AGR emite. A `v2` existe pela regra do KAM-159 (a ultima
#: versao cobre o dominio inteiro de finalidades), e o *payload* e o mesmo.
VERSAO: Final = 1

#: O agregado: a conversa, para que as respostas de uma conversa caiam na mesma
#: particao do barramento e saiam pela ordem em que se emitiram.
AGREGADO: Final = "conversation"

#: A finalidade do evento: responder a quem escreveu e atendimento.
FINALIDADE: Final = "atendimento"

#: Os dois canais. Iguais ao `CANAIS` da revisao `*_resposta_do_agr.py` e ao
#: `CANAIS_DA_RESPOSTA` de `packages/core-ts/src/resposta/contrato.ts`.
CANAIS: Final = ("whatsapp", "painel")
CANAL_WHATSAPP, CANAL_PAINEL = CANAIS

#: O tecto de botoes da Meta (CONFIRMADO, `E1` §5), o `MAX_BOTOES` do renderer.
MAXIMO_DE_BOTOES: Final = 3

#: O tecto de um texto da Cloud API, e o `CHECK` da coluna.
MAXIMO_DO_TEXTO: Final = 4096

#: KAM-458. O tecto do corpo de uma mensagem **com botoes** (CONFIRMADO na documentacao da
#: Meta, lida a 2026-12-24). O de uma mensagem com lista e o `MAXIMO_DO_TEXTO`.
MAXIMO_DO_TEXTO_COM_BOTOES: Final = 1024

#: O tecto da chave, e o `CHECK` da coluna.
MAXIMO_DA_CHAVE: Final = 300

#: O tecto do titulo de um *reply button* da Cloud API (CONFIRMADO, `E1` §5).
MAXIMO_DO_TITULO: Final = 20

#: O tecto do id de um *reply button* (CONFIRMADO na documentacao da Meta, 2026-12-24).
MAXIMO_DO_ID_DE_BOTAO: Final = 256

#: O titulo de cada botao que os grafos emitem, em `pt` de Angola.
#:
#: **O `Corpo` do Outbound exige `{id, titulo}`, e o grafo so da o `id`**: o
#: `PortaDeSaida.enfileirar` recebe identificadores, e o titulo e texto que chega
#: ao cliente. O credor que o `degradado/textos.py` escreveu (KAM-015) e esta
#: tabela: a porta resolve o titulo antes de gravar, e o consumidor envia o par.
#: Os tres `menu:*` sao o `ROTULO_DA_OPCAO` do modo degradado, e um ensaio
#: confronta-os (`test_os_rotulos_do_menu_sao_os_do_modo_degradado`). Nenhum
#: leva digitos, pela regra dos textos.
TITULOS: Final = {
    "cancelar": "Cancelar",
    "falar_com_humano": "Falar com um colega",
    # KAM-394, *proposta*. Os ids sao os `BOTAO_*` de baixo.
    "dados:numero:whatsapp": "Usar este número",
    "dados:numero:outro": "Outro número",
    "dados:saltar:segundo_contacto": "Saltar",
    "dados:saltar:email": "Saltar",
    "dados:saltar:observacoes": "Saltar",
    "dados:apagar:sim": "Apagar os dados",
    "dados:apagar:nao": "Não apagar",
    # KAM-388, *proposta*: o `BOTAO_OUTRO_PRODUTO`.
    "art:outro": "Outro produto",
    # KAM-383, *proposta*: as `OPCAO_*` de baixo.
    "menu:vende": "Ver os produtos",  # KAM-670, *proposta*
    "menu:comprar": "Comprar produtos",
    "menu:procurar": "Procurar um produto",
    "menu:ver": "Ver o menu",
    # KAM-384, *proposta*: o `BOTAO_PROCURAR`.
    "img:procurar": "Procurar produto",
    "menu:pedido": "O meu pedido",
    "menu:loja": "Horário e morada",
    "menu:humano": "Falar com um colega",
    # O modulo social do dono (KAM-121, `social/regras.py`): os tres tons do
    # perfil e as duas accoes do calendario. Os titulos dos tons sao os
    # `TITULO_DO_TOM`, e um ensaio confronta-os.
    "tom:proximo": "Próximo e caloroso",
    "tom:profissional": "Profissional",
    "tom:divertido": "Divertido",
    "social:ideias": "Ver as ideias",
    "social:nova": "Outras ideias",
}

#: Os botoes de confirmacao levam a referencia no `id` (`confirm:{cart_id}`,
#: `confirm:{action_id}`, §3.31), e o titulo e um so.
PREFIXO_DE_CONFIRMACAO: Final = "confirm:"
TITULO_DE_CONFIRMACAO: Final = "Confirmar"

#: KAM-375 (P13 *select-first*). O texto do botao que abre a lista
#: seleccionavel no WhatsApp (o `action.button` da *interactive list*, ate 20
#: caracteres, CONFIRMADO `E1` §5). Um so: o que a lista oferece esta nas linhas.
TITULO_DA_LISTA: Final = "Ver opções"

#: O botao «Aceito» da proposta do Orcamento expresso leva a referencia da
#: proposta no `id` (`aceitar_orcamento:ORC-…`; decisao do fundador de
#: 2026-11-20, opcao B do KAM-226), e o titulo e um so, como o da confirmacao.
PREFIXO_DO_ACEITO: Final = "aceitar_orcamento:"
TITULO_DO_ACEITO: Final = "Aceito"

#: KAM-356. O botao «ver mais» da paginacao do §6.3 leva o cursor opaco no `id`
#: (`mais:{cursor}`), pela razao do `confirm:`: o titulo e um so e o `id` carrega o
#: estado. So sai com a jornada e a paginacao do Vendedor ligadas. O titulo foi
#: aprovado pelo fundador a 2026-12-21 («Aprovo «Ver mais»»).
PREFIXO_DE_MAIS: Final = "mais:"
TITULO_DE_MAIS: Final = "Ver mais"

#: KAM-392. O resumo do carrinho leva «Confirmar», «Mudar carrinho» e «Cancelar»
#: (decisao do fundador de 2026-12-23), e o segundo abre uma lista com os tres titulos
#: seguintes e o «Falar com um colega». Titulos aprovados por ele no mesmo
#: dia. No maximo 24 caracteres, o tecto de uma linha.
PREFIXO_DE_MUDAR: Final = "cart:mudar:"
TITULO_DE_MUDAR: Final = "Mudar carrinho"
TITULO_DE_CONTINUAR: Final = "Continuar a comprar"
TITULO_DE_ALTERAR: Final = "Alterar quantidades"
TITULO_DE_REMOVER: Final = "Tirar um artigo"

#: KAM-461. A pergunta «tirar ou manter?» de um artigo: o «Tirar» e o id de uma linha da lista
#: de remover, e o «Manter» mostra o carrinho como esta. Titulos aprovados a 2026-12-24.
PREFIXO_DE_TIRAR: Final = "cart:remover:"
PREFIXO_DE_MANTER: Final = "cart:ver:"
TITULO_DE_TIRAR: Final = "Tirar"
TITULO_DE_MANTER: Final = "Manter"

#: KAM-685. «Ficar com 4» ou «Juntar mais 4». Os dois levam `{cart_id}:{linha}:{total}`, com as unidades com que a
#: linha fica: um duplo toque nao soma duas vezes. O segundo leva tambem as que se juntam, que sao as do titulo.
PREFIXO_DE_FICAR: Final = "cart:ficar:"
PREFIXO_DE_SOMAR: Final = "cart:somar:"
_FICAR_OU_SOMAR: Final = re.compile(
    rf"(?:{PREFIXO_DE_FICAR}|(?P<somar>{PREFIXO_DE_SOMAR}))[A-Za-z0-9_-]{{1,64}}:[0-9]:(?(somar)[1-9][0-9]{{0,3}}:)(?P<n>[1-9][0-9]{{0,3}})"
)

#: KAM-393. Os dois botoes do lembrete do carrinho, com o id do carrinho guardado. **Quem os
#: escreve e o COM** (`services/com/src/carrinhos/lembrete.ts`), e o AGR so os le no toque. O
#: primeiro tambem se diz por escrito. Titulos aprovados a 2026-12-24.
PREFIXO_DE_RETOMAR_CARRINHO: Final = "cart:retomar:"
PREFIXO_DE_LARGAR: Final = "cart:largar:"
TITULO_DE_VER_O_CARRINHO: Final = "Ver o carrinho"
TITULO_DE_LARGAR: Final = "Esvaziar carrinho"
#: KAM-471. O mesmo «Ver o carrinho», para o carrinho da conversa: o `cart:ver:` faz o mesmo mas
#: chama-se «Manter», e o `cart:retomar:` e o de um carrinho guardado.
PREFIXO_DE_ABRIR: Final = "cart:abrir:"

#: KAM-413, *proposta*. A ultima linha das sugestoes: segue com o carrinho que se tem.
PREFIXO_DE_SEGUIR: Final = "cart:seguir:"
TITULO_DE_SEGUIR: Final = "Não, obrigado"

#: KAM-398. O resumo final leva «Alterar» no lugar do «Mudar carrinho», e abre a lista do que se
#: muda no pedido: `cart:rever:` e nao `cart:alterar:`, que e o das quantidades (KAM-392). Os
#: titulos sao *proposta* ao fundador.
PREFIXO_DE_REVER: Final = "cart:rever:"
PREFIXO_DE_MUDAR_O_PONTO: Final = "cart:ponto:"
PREFIXO_DE_MUDAR_O_NOME: Final = "cart:nome:"
TITULO_DE_REVER: Final = "Alterar"
TITULO_DE_MUDAR_O_PONTO: Final = "Ponto de levantamento"
TITULO_DO_CARRINHO: Final = "Carrinho"
TITULO_DO_NOME: Final = "Nome"

#: KAM-398. O nome do cliente nunca chega ao AGR (KAM-394): o resumo leva esta marca, e e o envio
#: que a troca pelo nome, ou tira a linha se nao o houver. **A mesma** do
#: `packages/core-ts/src/resposta/nome.ts`, tal como o tecto; um ensaio confronta-as.
MARCA_DO_NOME: Final = "[nome do cliente]"
MAXIMO_DO_NOME_ENVIADO: Final = 60
#: A da morada de entrega (KAM-395), pela mesma razao e pelo mesmo caminho: `resposta/morada.ts`.
MARCA_DA_MORADA_NO_RESUMO: Final = "[morada de entrega]"
MAXIMO_DA_MORADA_ENVIADA: Final = 200
#: KAM-576. O endereco da copia dos dados: poe-no o envio (`resposta/copia.ts`), e a chave dele nunca chega aqui.
MARCA_DA_COPIA: Final = "[endereço da cópia]"
#: O que o envio pode por no lugar de cada marca, no maximo.
_MARCAS_DO_ENVIO: Final = (
    (MARCA_DO_NOME, MAXIMO_DO_NOME_ENVIADO),
    (MARCA_DA_MORADA_NO_RESUMO, MAXIMO_DA_MORADA_ENVIADA),
)

#: KAM-398. Refazer um pedido que expirou sem pagamento, com o numero publico dele no `id`.
#: Mostra o carrinho; so o «Confirmar» dele cria a encomenda. Titulo *proposta* ao fundador.
PREFIXO_DE_REFAZER: Final = "refazer:"
TITULO_DE_REFAZER: Final = "Refazer pedido"

#: KAM-388, *proposta*. O artigo escolhido: compra-lo, ler a ficha dele, ou procurar outro.
PREFIXO_DE_COMPRAR: Final = "art:comprar:"
PREFIXO_DE_DETALHES: Final = "art:detalhes:"
BOTAO_OUTRO_PRODUTO: Final = "art:outro"

#: KAM-387, *proposta*. Uma categoria da loja, com o `id` da `policy/categorias_de_produto.yaml` e o
#: nome que o cliente le. A `outra` nao se oferece. So saem em lista, onde o titulo leva 24 caracteres.
PREFIXO_DA_CATEGORIA: Final = "cat:"
TITULO_DA_CATEGORIA: Final = {
    "moda": "Moda",
    "mercearia": "Mercearia",
    "restauracao": "Comida",
    "beleza": "Beleza",
    "electronica": "Electrónica",
    "servicos": "Serviços",
    "material_construcao": "Material de construção",
}



def titulo_da_categoria(valor: str) -> str | None:
    """O titulo de uma categoria, ou do tipo que a loja escreveu (`tipo:{texto}`, KAM-668); `None` do que nao e nosso."""
    tipo = tipo_da_loja(valor)
    if tipo is None:
        return TITULO_DA_CATEGORIA.get(valor)
    from .validador.render import MAXIMO_DO_TITULO_DE_LINHA as maximo

    return tipo if len(tipo) <= maximo else f"{tipo[: maximo - 1].rstrip(' ,/(&-')}…"


def id_da_categoria(valor: str) -> str:
    """O `id` da linha. Um tipo vai em base64: um `id` so leva letras sem acento (`FORMA_DO_BOTAO`), e o canal larga os outros.

    >>> id_da_categoria("moda"), categoria_do_id(id_da_categoria("tipo:Portáteis"))
    ('cat:moda', 'tipo:Portáteis')
    """
    tipo = tipo_da_loja(valor)
    if tipo is None:
        return f"{PREFIXO_DA_CATEGORIA}{valor}"
    return f"{PREFIXO_DA_CATEGORIA}{MARCA_DE_TIPO}{base64.urlsafe_b64encode(tipo.encode()).decode().rstrip('=')}"


def categoria_do_id(identificador: str) -> str | None:
    """A categoria, ou o tipo por extenso, de um `id` nosso; `None` de qualquer outro."""
    valor = identificador.removeprefix(PREFIXO_DA_CATEGORIA)
    if valor == identificador:
        return None
    if valor.startswith(MARCA_DE_TIPO):
        cru = valor.removeprefix(MARCA_DE_TIPO)
        try:
            valor = MARCA_DE_TIPO + base64.urlsafe_b64decode(cru + "=" * (-len(cru) % 4)).decode()
        except ValueError:
            return None
    return valor if titulo_da_categoria(valor) is not None else None


def detalhe_da_categoria(identificador: str) -> str:
    """O tipo por extenso, quando o titulo o cortou: dois compridos podem acabar com o mesmo titulo."""
    tipo = tipo_da_loja(categoria_do_id(identificador) or "")
    if tipo is None or titulo_da_categoria(f"{MARCA_DE_TIPO}{tipo}") == tipo:
        return ""
    from .validador.render import MAXIMO_DA_DESCRICAO as maximo

    return tipo if len(tipo) <= maximo else f"{tipo[: maximo - 1].rstrip()}…"


#: KAM-383, *proposta*. As opcoes que so o menu de entrada tem, e o botao que o abre. As outras do
#: menu sao as do modo degradado (`degradado/textos.py`).
OPCAO_O_QUE_VENDE: Final = "menu:vende"
OPCAO_COMPRAR: Final = "menu:comprar"
OPCAO_PROCURAR: Final = "menu:procurar"
OPCAO_VER_O_MENU: Final = "menu:ver"
#: KAM-384, *proposta*. O que se oferece a quem mandou uma imagem que nenhum passo usa.
BOTAO_PROCURAR: Final = "img:procurar"

#: KAM-409. O botao que volta a mostrar como se paga um pedido por pagar, com o numero
#: publico dele no `id`. Titulo aprovado a 2026-12-24.
PREFIXO_DE_RETOMAR: Final = "pagar:"
TITULO_DE_RETOMAR: Final = "Ver como pagar"
#: KAM-403, *proposta*. O pagamento que nao fechou: os dois mostram como se paga, o segundo com o
#: valor que falta.
PREFIXO_DE_TENTAR: Final = "tentar:"
TITULO_DE_TENTAR: Final = "Tentar outra vez"
PREFIXO_DO_RESTO: Final = "resto:"
TITULO_DO_RESTO: Final = "Pagar o que falta"
#: Abre a mesma pergunta do «Mudar pagamento» (`forma:{numero}`), com o nome que faz sentido a
#: quem o pagamento falhou.
PREFIXO_DE_OUTRO_MEIO: Final = "outro:"
TITULO_DE_OUTRO_MEIO: Final = "Outro meio"
#: Dizer que pedido se pagou (KAM-409): escolhe-o o cliente, por toque ou por regra. So sai em
#: botao, com titulo, desde o KAM-403.
PREFIXO_DE_PAGO: Final = "pago:"
TITULO_DE_PAGO: Final = "Já paguei"

#: KAM-402, *proposta*. O pagamento **desta** cobranca (`paguei:{charge_id}`), dito nas instrucoes
#: dela: um toque antigo nunca declara outra. O `pago:` de cima leva o numero do pedido.
PREFIXO_DE_PAGUEI: Final = "paguei:"
#: KAM-402, *proposta*. Um ficheiro que o cliente mandou e o comprovativo de uma cobranca:
#: `anexo:{asset_id}:{charge_id}`, ou `anexo:{asset_id}` quando ha mais do que uma e falta escolher.
PREFIXO_DO_ANEXO: Final = "anexo:"
TITULO_DO_ANEXO: Final = "É um comprovativo"

#: KAM-407, *proposta*. Volta a mostrar o comprovativo de um pedido pago, com o numero dele no `id`.
PREFIXO_DO_COMPROVATIVO: Final = "comprovativo:"
TITULO_DO_COMPROVATIVO: Final = "Ver comprovativo"

#: KAM-400. Os meios de pagamento, pela ordem do COM (`services/com/src/meios/index.ts`), com o
#: titulo de cada um, aprovados a 2026-12-24.
TITULO_DO_MEIO: Final = {
    "transferencia": "Transferência",
    "multicaixa_express": "Multicaixa Express",
    "numerario_loja": "Numerário na loja",
    "numerario_entrega": "Numerário na entrega",
}
MEIOS_DE_PAGAMENTO: Final = tuple(TITULO_DO_MEIO)
#: O meio com que se fecha um carrinho: `meio:{meio}:{cart_id}`. **Cria a encomenda**, como o
#: `confirm:`, e por isso so vale tocado.
PREFIXO_DO_MEIO: Final = "meio:"
#: O meio de um pedido ja registado: `forma:{numero_publico}` pergunta, e
#: `forma:{meio}:{numero_publico}` muda-o.
PREFIXO_DA_FORMA: Final = "forma:"
TITULO_DA_FORMA: Final = "Mudar pagamento"

#: KAM-395. A entrega: a modalidade, a zona (`zona:{id}`, da `platform.delivery_zones`) e o bairro
#: (`bairro:{resumo}`). Os titulos sao *proposta* ao fundador.
PREFIXO_DO_MODO: Final = "modo:"
MODO_DE_LEVANTAMENTO: Final = "modo:levantamento"
MODO_DE_ENTREGA: Final = "modo:entrega"
MODO_POR_MUDAR: Final = "modo:mudar"
PREFIXO_DA_ZONA: Final = "zona:"
ZONA_MAIS: Final = "zona:mais"
ZONA_OUTRA: Final = "zona:outra"
#: KAM-671. Nunca sai num ecra: e o que o «voltar» escrito vale, no bairro e na morada.
ZONA_ATRAS: Final = "zona:atras"
PREFIXO_DO_BAIRRO: Final = "bairro:"
BAIRRO_OUTRO: Final = "bairro:outro"
#: KAM-598. A resposta a «É esta a morada?».
MORADA_CERTA: Final = "morada:certa"
MORADA_OUTRA: Final = "morada:outra"
TITULOS_DA_ENTREGA: Final = {
    MODO_DE_LEVANTAMENTO: "Levantar na loja",
    MODO_DE_ENTREGA: "Entrega ao domicílio",
    MODO_POR_MUDAR: "Mudar a entrega",
    ZONA_MAIS: TITULO_DE_MAIS,
    ZONA_OUTRA: "Outra zona",
    BAIRRO_OUTRO: "Outro bairro",
    MORADA_CERTA: "Sim, é esta",
    MORADA_OUTRA: "Escrever outra",
}

#: KAM-406. O que o cliente escolhe num artigo em falta: `falta:{saida}:{falta_id}`. As saidas sao
#: as do COM (`services/com/src/preparacao/contrato.ts`), e so valem tocadas. *Proposta*.
PREFIXO_DA_FALTA: Final = "falta:"
TITULO_DA_SAIDA: Final = {
    "seguir_sem_ele": "Seguir sem ele",
    "pedir_reembolso": "Pedir reembolso",
}

#: KAM-411. A mudanca que a loja propoe numa encomenda por pagar: `corr:{resposta}:{correccao_id}`.
#: Aceitar faz outra encomenda, e por isso so vale tocado. *Proposta*.
PREFIXO_DA_CORRECCAO: Final = "corr:"
RESPOSTAS_DA_CORRECCAO: Final = {"aceitar": "Aceitar mudança", "recusar": "Manter como está"}

#: KAM-408. O novo dia de uma entrega que falhou: `dia:{numero}:{AAAA-MM-DD}:{periodo}`. As partes do
#: dia sao as do COM (`services/com/src/saida/contrato.ts`), e so valem tocadas. *Proposta*.
PREFIXO_DO_NOVO_DIA: Final = "dia:"
TITULO_DO_PERIODO: Final = {"manha": "de manhã", "tarde": "à tarde", "noite": "à noite"}
_DIAS_CURTOS: Final = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")

#: KAM-675. A resposta a «Recebeu o seu pedido?»: `recebi:sim:{numero}` ou `recebi:nao:{numero}`. Titulos *proposta*.
PREFIXO_DO_RECEBEU: Final = "recebi:"
PREFIXO_DO_RECEBI: Final = f"{PREFIXO_DO_RECEBEU}sim:"
PREFIXO_DO_NAO_RECEBI: Final = f"{PREFIXO_DO_RECEBEU}nao:"

#: KAM-399. Cancelar uma encomenda, com o numero publico dela: `desistir:{numero}` abre a pergunta,
#: e so o `desistir:sim:{numero}` a cancela. Nao comecam por `cancelar`, que e o id do carrinho.
#: Titulos *proposta* ao fundador (os dois ultimos sao os do ticket).
PREFIXO_DE_DESISTIR: Final = "desistir:"
PREFIXO_DO_SIM: Final = "desistir:sim:"
PREFIXO_DE_MANTER_ENCOMENDA: Final = "desistir:nao:"

#: KAM-394. As respostas as perguntas sobre os dados do cliente. O id nunca leva o valor.
#: Titulos *proposta* ao fundador.
PREFIXO_DOS_DADOS: Final = "dados:"
BOTAO_ESTE_NUMERO: Final = "dados:numero:whatsapp"
BOTAO_OUTRO_NUMERO: Final = "dados:numero:outro"
PREFIXO_DE_SALTAR: Final = "dados:saltar:"
BOTAO_APAGAR_DADOS: Final = "dados:apagar:sim"
BOTAO_NAO_APAGAR_DADOS: Final = "dados:apagar:nao"


def meio_e_referencia(prefixo: str, identificador: str) -> tuple[str, str] | None:
    """`(meio, referencia)` de um `{prefixo}{meio}:{referencia}` nosso, ou `None`."""
    if not identificador.startswith(prefixo):
        return None
    meio, _, referencia = identificador[len(prefixo) :].partition(":")
    return (meio, referencia) if meio in MEIOS_DE_PAGAMENTO and referencia else None


def dia_do_id(identificador: str) -> tuple[str, str, str] | None:
    """`(numero publico, dia, periodo)` de um `dia:` nosso, ou `None`."""
    partes = identificador.removeprefix(PREFIXO_DO_NOVO_DIA).split(":")
    if not identificador.startswith(PREFIXO_DO_NOVO_DIA) or len(partes) != 3:
        return None
    numero, dia, periodo = partes
    if not re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{8}", numero) or periodo not in TITULO_DO_PERIODO:
        return None
    try:
        return (numero, dia, periodo) if datetime.date.fromisoformat(dia).isoformat() == dia else None
    except ValueError:
        return None


#: KAM-432. A resposta do dono a um pedido por aceitar: `aprov:{resposta}:{order_id}`. As outras
#: respostas sao os motivos da recusa, e so saem em lista (`aprovacao_da_loja.py`).
PREFIXO_DA_APROVACAO: Final = "aprov:"
PREFIXO_DE_ACEITAR: Final = f"{PREFIXO_DA_APROVACAO}sim:"
PREFIXO_DE_RECUSAR: Final = f"{PREFIXO_DA_APROVACAO}nao:"

#: Os botoes do catalogo do dono (KAM-119) levam a ingestao no `id` (e o valor,
#: no do preco), pela razao do `confirm:`; o titulo e um por prefixo. Os
#: prefixos sao os de `catalogo/regras.py`, e um ensaio confronta-os.
TITULOS_POR_PREFIXO: Final = {
    # KAM-432, *proposta*. So o dono os ve, e o `id` leva o `order_id`.
    PREFIXO_DE_ACEITAR: "Aceitar pedido",
    PREFIXO_DE_RECUSAR: "Recusar pedido",
    # KAM-399, *proposta*. O mais comprido primeiro.
    PREFIXO_DO_SIM: "Sim, cancelar",
    PREFIXO_DE_MANTER_ENCOMENDA: "Manter pedido",
    PREFIXO_DE_DESISTIR: "Cancelar pedido",
    PREFIXO_DO_RECEBI: "Sim, recebi",
    PREFIXO_DO_NAO_RECEBI: "Não recebi",
    # KAM-388, *proposta*: o `PREFIXO_DE_COMPRAR` e o `PREFIXO_DE_DETALHES`.
    "art:comprar:": "Comprar",
    "art:detalhes:": "Ver detalhes",
    "preco:": "Sim, está certo",
    "preco_corrigir:": "Corrigir",
    "stock:": "Sim, está certo",
    "stock_corrigir:": "Corrigir",
    "mesmo_produto:": "Sim, é o mesmo",
    "outro_produto:": "Não, é outro",
    # KAM-244: uma ingestao que o screening nao chegou a decidir.
    "retomar:": "Tentar outra vez",
    # KAM-121: a legenda de um item do calendario, pela referencia `SOC-…`. O
    # titulo leva a referencia (`titulo_do_botao`); este e o de reserva.
    "legenda:": "Escrever a legenda",
}

#: O prefixo do botao de legenda do social (o `PREFIXO_DA_LEGENDA` de
#: `social/regras.py`, que um ensaio confronta).
PREFIXO_DA_LEGENDA: Final = "legenda:"


def titulo_do_botao(identificador: str) -> str:
    """O titulo de um botao. Um `id` que a tabela nao tem **levanta**.

    Enviar o `id` cru no ecra do cliente era o defeito que o `textos.py` deixou
    com credor, e escolher um titulo generico escondia um botao novo sem rotulo.
    Levantando, o turno nao acaba e repete-se ate falhar: **um botao novo sem
    titulo deixa a conversa sem resposta**. Os ensaios dos grafos usam um duplo
    de saida que nao resolve titulos, pelo que quem o apanha e a lista do
    `test_os_botoes_que_os_grafos_emitem_tem_titulo`: um botao novo entra la e
    aqui no mesmo PR.
    """
    if identificador.startswith(PREFIXO_DE_CONFIRMACAO) and len(identificador) > len(
        PREFIXO_DE_CONFIRMACAO
    ):
        return TITULO_DE_CONFIRMACAO
    if identificador.startswith(PREFIXO_DO_ACEITO) and len(identificador) > len(PREFIXO_DO_ACEITO):
        return TITULO_DO_ACEITO
    if identificador.startswith(PREFIXO_DE_MAIS) and len(identificador) > len(PREFIXO_DE_MAIS):
        return TITULO_DE_MAIS
    if identificador.startswith(PREFIXO_DE_MUDAR) and len(identificador) > len(PREFIXO_DE_MUDAR):
        return TITULO_DE_MUDAR
    if identificador.startswith(PREFIXO_DE_TIRAR) and len(identificador) > len(PREFIXO_DE_TIRAR):
        return TITULO_DE_TIRAR
    if identificador.startswith(PREFIXO_DE_MANTER) and len(identificador) > len(PREFIXO_DE_MANTER):
        return TITULO_DE_MANTER
    if (da_quantidade := _FICAR_OU_SOMAR.fullmatch(identificador)) is not None:
        return f"{'Juntar mais' if da_quantidade['somar'] else 'Ficar com'} {da_quantidade['n']}"
    if identificador.startswith(PREFIXO_DE_RETOMAR_CARRINHO) and len(identificador) > len(
        PREFIXO_DE_RETOMAR_CARRINHO
    ):
        return TITULO_DE_VER_O_CARRINHO
    if identificador.startswith(PREFIXO_DE_ABRIR) and len(identificador) > len(PREFIXO_DE_ABRIR):
        return TITULO_DE_VER_O_CARRINHO
    if identificador.startswith(PREFIXO_DE_SEGUIR) and len(identificador) > len(PREFIXO_DE_SEGUIR):
        return TITULO_DE_SEGUIR
    if identificador.startswith(PREFIXO_DE_LARGAR) and len(identificador) > len(PREFIXO_DE_LARGAR):
        return TITULO_DE_LARGAR
    if identificador.startswith(PREFIXO_DE_RETOMAR) and len(identificador) > len(PREFIXO_DE_RETOMAR):
        return TITULO_DE_RETOMAR
    for prefixo, do_pagamento in (
        (PREFIXO_DE_TENTAR, TITULO_DE_TENTAR),
        (PREFIXO_DO_RESTO, TITULO_DO_RESTO),
        (PREFIXO_DE_OUTRO_MEIO, TITULO_DE_OUTRO_MEIO),
        (PREFIXO_DE_PAGO, TITULO_DE_PAGO),
        (PREFIXO_DE_PAGUEI, TITULO_DE_PAGO),
        (PREFIXO_DO_ANEXO, TITULO_DO_ANEXO),
        (PREFIXO_DO_COMPROVATIVO, TITULO_DO_COMPROVATIVO),
    ):
        if identificador.startswith(prefixo) and len(identificador) > len(prefixo):
            return do_pagamento
    if identificador.startswith(PREFIXO_DE_REVER) and len(identificador) > len(PREFIXO_DE_REVER):
        return TITULO_DE_REVER
    if identificador.startswith(PREFIXO_DE_REFAZER) and len(identificador) > len(PREFIXO_DE_REFAZER):
        return TITULO_DE_REFAZER
    for prefixo in (PREFIXO_DO_MEIO, PREFIXO_DA_FORMA):
        do_meio = meio_e_referencia(prefixo, identificador)
        if do_meio is not None:
            return TITULO_DO_MEIO[do_meio[0]]
    if re.fullmatch(rf"{PREFIXO_DA_FORMA}[^:]+", identificador):
        return TITULO_DA_FORMA
    if identificador.startswith(PREFIXO_DA_CATEGORIA):
        titulo = titulo_da_categoria(categoria_do_id(identificador) or "")
        if titulo is not None:
            return titulo
    if identificador.startswith(PREFIXO_DA_FALTA):
        saida = identificador[len(PREFIXO_DA_FALTA) :].partition(":")[0]
        if saida in TITULO_DA_SAIDA:
            return TITULO_DA_SAIDA[saida]
    if identificador.startswith(PREFIXO_DA_CORRECCAO):
        resposta = identificador[len(PREFIXO_DA_CORRECCAO) :].partition(":")[0]
        if resposta in RESPOSTAS_DA_CORRECCAO:
            return RESPOSTAS_DA_CORRECCAO[resposta]
    if (novo_dia := dia_do_id(identificador)) is not None:
        data = datetime.date.fromisoformat(novo_dia[1])
        return f"{_DIAS_CURTOS[data.weekday()]}, {data:%d/%m}, {TITULO_DO_PERIODO[novo_dia[2]]}"
    if identificador.startswith(PREFIXO_DA_LEGENDA):
        # KAM-121: os botoes de legenda saem dois a dois, e com o mesmo titulo o
        # dono nao sabia qual era a de cada ideia (achado M4 da revisao). A
        # referencia `SOC-` e oito letras: «Legenda SOC-ABCDEFGH» tem vinte.
        referencia = identificador[len(PREFIXO_DA_LEGENDA) :]
        titulo = f"Legenda {referencia}"
        if referencia and len(titulo) <= MAXIMO_DO_TITULO:
            return titulo
    for prefixo, titulo_do_prefixo in TITULOS_POR_PREFIXO.items():
        if identificador.startswith(prefixo) and len(identificador) > len(prefixo):
            return titulo_do_prefixo
    titulo = TITULOS.get(identificador) or TITULOS_DA_ENTREGA.get(identificador)
    if titulo is None:
        raise RespostaInvalidaError(f"botao sem titulo: {identificador[:40]!r}")
    return titulo

#: A mesma linha **com** a lista seleccionavel (KAM-375, revisao `0106`): as
#: linhas `{id, titulo, descricao}` que o *renderer* montou e o titulo do botao
#: que a abre. Instrucao a parte, pela razao do *template*. Sem botoes, sem
#: *template* e sem imagem: a base recusa-os juntos (o `CHECK` da revisao).
SQL_INSERIR_COM_LISTA: Final = (
    "INSERT INTO platform.agent_replies "
    "(tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, turno_iniciado_em, "
    "lista, lista_titulo) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s) "
    "ON CONFLICT (tenant_id, chave) DO NOTHING "
    "RETURNING reply_id"
)

#: KAM-395. A mesma linha como pedido de localizacao: o botao e da Meta, e vai so com o texto.
SQL_INSERIR_COM_LOCALIZACAO: Final = (
    "INSERT INTO platform.agent_replies "
    "(tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, turno_iniciado_em, "
    "pede_localizacao) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, true) "
    "ON CONFLICT (tenant_id, chave) DO NOTHING RETURNING reply_id"
)

SQL_INSERIR: Final = (
    "INSERT INTO platform.agent_replies "
    "(tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, turno_iniciado_em) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s) "
    "ON CONFLICT (tenant_id, chave) DO NOTHING RETURNING reply_id"
)

#: A mesma linha **com** o *template* (KAM-221, revisao `0076`). Instrucao a
#: parte, e nao duas colunas a mais no `SQL_INSERIR`: a resposta de texto livre
#: de um turno continua a escrever exactamente o que escrevia, e as colunas do
#: *template* so aparecem quando quem notifica as escolheu.
SQL_INSERIR_COM_TEMPLATE: Final = (
    "INSERT INTO platform.agent_replies "
    "(tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, turno_iniciado_em, "
    "template_nome, template_parametros) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s::text[]) "
    "ON CONFLICT (tenant_id, chave) DO NOTHING "
    "RETURNING reply_id"
)

#: A mesma linha **com** a imagem (KAM-246): a chave do STO da arte, que o
#: consumidor do WhatsApp envia **antes** do texto. Instrucao a parte, pela razao
#: do *template*: a resposta de texto livre escreve exactamente o que escrevia.
#: Sem *template*: a base recusa os dois juntos (o `CHECK` da revisao do KAM-246).
SQL_INSERIR_COM_MEDIA: Final = (
    "INSERT INTO platform.agent_replies "
    "(tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, turno_iniciado_em, media_ref) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s) "
    "ON CONFLICT (tenant_id, chave) DO NOTHING "
    "RETURNING reply_id"
)

#: As classes do STO de uma imagem de resposta: a arte do modulo social (KAM-122,
#: dicionario §3.82) e a fotografia de um produto (KAM-362, §3.219). A foto do dono, um
#: documento de KYC ou o pacote de um off-boarding nao saem por aqui.
CLASSES_DA_MEDIA: Final = ("arte", "produto")


def media_da_resposta(media: str | None, tenant_id: Any) -> str | None:
    """A chave da imagem, conferida: do tenant da resposta e de uma das `CLASSES_DA_MEDIA`.

    Levanta `RespostaInvalidaError` antes da base, que repete a regra no `CHECK`
    da coluna. **E uma chave, nunca um URL**: um URL nao tem a forma.
    """
    if media is None:
        return None
    try:
        # O tenant do estado pode vir em maiusculas ou como `UUID`; a chave e em minusculas.
        partes = chave_do_ctx(Ctx(tenant_guard.normalizar_tenant(tenant_id)), media, "media")
    except (ChaveInvalidaError, ChaveForaDoTenantError, ValueError):
        raise RespostaInvalidaError("a imagem nao e uma chave do STO deste tenant") from None
    if partes.classe not in CLASSES_DA_MEDIA:
        raise RespostaInvalidaError("a imagem de uma resposta e uma arte ou a fotografia de um produto")
    return media


#: A forma de um nome de *template* da Meta: minusculas, algarismos e `_`. A
#: mesma do `agent_replies_template_nome_ck` da `0076`.
FORMA_DO_TEMPLATE: Final = re.compile(r"[a-z0-9_]{1,512}")

#: Quantos parametros um *template* desta casa leva, no maximo (*proposta*).
MAXIMO_DE_PARAMETROS: Final = 10

#: O tamanho de um parametro (*proposta*). A Meta recusa um parametro vazio, e
#: recusa uma quebra de linha ou um tab dentro dele.
MAXIMO_DO_PARAMETRO: Final = 1024

#: O `evt_emitir` da `0004`, com classe `P0` e finalidade `atendimento`: o
#: *payload* leva identificadores, nunca o texto nem o telefone.
SQL_EMITIR: Final = (
    "SELECT platform.evt_emitir(%s, 1::smallint, %s::uuid, 'conversation', %s, %s::jsonb, "
    "'P0', '{atendimento}'::text[])"
)

class RespostaInvalidaError(ValueError):
    """A resposta nao tem a forma que a tabela aceita. Levanta antes da base."""


#: O instante em que o turno em curso comecou, em UTC. `None` fora de um turno.
INICIO_DO_TURNO: contextvars.ContextVar[datetime.datetime | None] = contextvars.ContextVar(
    "kamba_agr_inicio_do_turno", default=None
)


def _agora() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


#: O canal da mensagem que o turno em curso leu (KAM-223), ou `None`.
#:
#: Posto pelo `ExecutorDeTurnos` com o `canal` da **ultima** mensagem que leu
#: da `platform.agent_messages` no lote, e reposto no fim do turno, como o
#: `INICIO_DO_TURNO`. Os nos herdam-no, e o `canal_do_turno` le-o. Um turno sem
#: mensagem lida (uma mensagem do WhatsApp que nao e `text`, que nao traz
#: `message_id`) deixa-o a `None`, e a resposta sai pelo WhatsApp.
CANAL_DO_TURNO: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "kamba_agr_canal_do_turno", default=None
)


#: Quantos avisos o gancho deste turno entregou ao dono, no WhatsApp, antes do grafo (KAM-380).
#:
#: Posto e reposto pelo `ExecutorDeTurnos`, como o `CANAL_DO_TURNO`. Fica a zero quando o gancho
#: falha ou passa do prazo, mesmo que os avisos ainda saiam noutro fio: o dono recebe entao tambem
#: a resposta de recurso, que e o lado seguro. O mesmo num turno que se repete depois de falhar, e
#: numa segunda saudacao, ja noutro turno: os avisos sairam no primeiro.
AVISOS_ENTREGUES: contextvars.ContextVar[int] = contextvars.ContextVar(
    "kamba_agr_avisos_entregues", default=0
)


def canal_por_omissao(_estado: Mapping[str, Any]) -> str:
    """O canal de uma resposta quando ninguem sabe outro: o WhatsApp.

    Ja nao e o `canal_de` do processo: desde o KAM-223 o `main()` passa o
    `canal_do_turno`, que reconhece o turno do painel. Fica como omissao da
    `SaidaPorEvento` para quem a monta sem executor (os ensaios dos grafos), e
    e o que o `canal_do_turno` devolve fora de um turno.
    """
    return CANAL_WHATSAPP


def canal_do_turno(estado: Mapping[str, Any]) -> str:
    """O canal da resposta deste turno: o da mensagem que o turno leu (KAM-223).

    Le o `CANAL_DO_TURNO`, que o executor pos. **Fora de um turno, ou num turno
    sem mensagem lida, e o WhatsApp** — a retoma do *handoff* e a decisao do
    concierge nao passam pelo executor, e sao respostas a um cliente. Um valor
    fora dos `CANAIS` tambem cai no WhatsApp: nao pode, porque a coluna da
    `agent_messages` tem o mesmo `CHECK`, e se acontecer a `emitir_resposta`
    nao recebe um canal que a tabela recusava.
    """
    canal = CANAL_DO_TURNO.get()
    if canal in CANAIS:
        return canal
    return canal_por_omissao(estado)


def _parametros_do_template(
    template: str | None, parametros: Sequence[str], botoes: Sequence[str | Mapping[str, Any]]
) -> list[str]:
    """Os parametros validados, em lista; levanta antes da base."""
    parametros = list(parametros)
    if template is None:
        if parametros:
            raise RespostaInvalidaError("parametros sem template")
        return parametros
    if not isinstance(template, str) or FORMA_DO_TEMPLATE.fullmatch(template) is None:
        raise RespostaInvalidaError("o nome do template nao tem a forma da Meta")
    if botoes:
        raise RespostaInvalidaError("um template nao leva botoes")
    if len(parametros) > MAXIMO_DE_PARAMETROS:
        raise RespostaInvalidaError("demasiados parametros no template")
    for valor in parametros:
        if (
            not isinstance(valor, str)
            or not 1 <= len(valor) <= MAXIMO_DO_PARAMETRO
            or "\n" in valor
            or "\t" in valor
        ):
            raise RespostaInvalidaError("um parametro do template sem a forma da Meta")
    return parametros


def linhas_da_lista(
    lista: Sequence[Mapping[str, Any]],
    *,
    botoes: Sequence[str | Mapping[str, Any]],
    template: str | None,
    media: str | None,
) -> list[dict[str, str]]:
    """As linhas da lista, conferidas contra os tectos da Meta; levanta antes da base.

    O *renderer* ja as montou dentro dos tectos (`validador/render.py`), e a
    porta confere outra vez porque e ela quem grava: uma linha que a Meta recusa
    so se descobria no envio, com a resposta ja dada como emitida.
    """
    from .validador.render import (
        MAXIMO_DA_DESCRICAO,
        MAXIMO_DE_LINHAS,
        MAXIMO_DO_ID_DE_LINHA,
        MAXIMO_DO_TITULO_DE_LINHA,
    )

    if not 1 <= len(lista) <= MAXIMO_DE_LINHAS:
        raise RespostaInvalidaError("uma lista tem entre uma e dez linhas")
    if botoes or template is not None or media is not None:
        raise RespostaInvalidaError("uma lista nao sai com botoes, template ou imagem")
    linhas: list[dict[str, str]] = []
    for bruta in lista:
        ident, titulo = bruta.get("id"), bruta.get("titulo")
        descricao = bruta.get("descricao")
        if (
            not isinstance(ident, str)
            or not 1 <= len(ident) <= MAXIMO_DO_ID_DE_LINHA
            or not isinstance(titulo, str)
            or not 1 <= len(titulo) <= MAXIMO_DO_TITULO_DE_LINHA
            or (descricao is not None and (not isinstance(descricao, str) or len(descricao) > MAXIMO_DA_DESCRICAO))
            or set(bruta) - {"id", "titulo", "descricao"}
        ):
            raise RespostaInvalidaError("uma linha da lista sem a forma da Meta")
        linhas.append({"id": ident, "titulo": titulo, **({"descricao": descricao} if descricao else {})})
    if len({linha["id"] for linha in linhas}) != len(linhas):
        raise RespostaInvalidaError("uma lista com dois ids iguais")
    return linhas


def _par(botao: str | Mapping[str, Any]) -> dict[str, str]:
    """`{id, titulo}` de um botao: pela tabela dos titulos, ou o que o tradutor ja traz (KAM-458)."""
    if isinstance(botao, str) and botao:
        return {"id": botao, "titulo": titulo_do_botao(botao)}
    if isinstance(botao, Mapping) and set(botao) == {"id", "titulo"}:
        ident, titulo = botao["id"], botao["titulo"]
        if (
            isinstance(ident, str)
            and 1 <= len(ident) <= MAXIMO_DO_ID_DE_BOTAO
            and isinstance(titulo, str)
            and 1 <= len(titulo) <= MAXIMO_DO_TITULO
        ):
            return {"id": ident, "titulo": titulo}
    raise RespostaInvalidaError("um botao e um identificador, ou um par com a forma da Meta")


def depois_do_envio(texto: str) -> int:
    """O tamanho do texto com o maior valor que o envio poe no lugar de cada marca (KAM-398)."""
    for marca, maximo in _MARCAS_DO_ENVIO:
        texto = texto.replace(marca, "x" * maximo)
    return len(texto)


def accao_que_cabe(
    texto: str,
    botoes: Sequence[str | Mapping[str, Any]],
    lista: Sequence[Mapping[str, Any]],
    *,
    template: str | None = None,
    media: str | None = None,
) -> tuple[tuple[Any, ...], tuple[Mapping[str, Any], ...]]:
    """`(botoes, lista)`: os botoes passam a linhas de uma lista quando o texto nao cabe com eles.

    KAM-458. A Meta recusa mais de 1024 caracteres com botoes e aceita 4096 com uma lista. As
    opcoes e os ids sao os mesmos, vai tudo numa mensagem, e **nada se corta**: partir o
    texto podia separar um total do artigo dele.

    shortcut: com imagem a base recusa a lista, e os botoes ficam como estavam; so a arte do
    social do dono o faz, porque a do produto larga-se antes (`vendedor/foto.py`). Revê-se se a
    arte passar a levar um texto comprido.
    """
    if (
        not botoes
        or lista
        or template is not None
        or media is not None
        or depois_do_envio(texto) <= MAXIMO_DO_TEXTO_COM_BOTOES
    ):
        return tuple(botoes), tuple(lista)
    return (), tuple(_par(b) for b in botoes)


def _forma(
    texto: str,
    *,
    chave: str,
    botoes: Sequence[str | Mapping[str, Any]],
    canal: str,
    template: str | None,
    parametros: Sequence[str],
) -> tuple[list[dict[str, str]], list[str]]:
    """Os pares `{id, titulo}` e os parametros validados; levanta antes da base."""
    if canal not in CANAIS:
        raise RespostaInvalidaError(f"canal fora de {CANAIS}: {canal!r}")
    if not isinstance(texto, str) or not 1 <= len(texto) <= MAXIMO_DO_TEXTO:
        raise RespostaInvalidaError("o texto tem de ter entre 1 e 4096 caracteres")
    if not isinstance(chave, str) or not 1 <= len(chave) <= MAXIMO_DA_CHAVE:
        raise RespostaInvalidaError("a chave tem de ter entre 1 e 300 caracteres")
    botoes = tuple(botoes)
    if len(botoes) > MAXIMO_DE_BOTOES:
        raise RespostaInvalidaError("no maximo tres botoes, cada um um identificador")
    pares = [_par(b) for b in botoes]
    return pares, _parametros_do_template(template, parametros, botoes)


def emitir_resposta(
    ligacao: Any,
    estado: Mapping[str, Any],
    texto: str,
    *,
    chave: str,
    botoes: Sequence[str | Mapping[str, Any]] = (),
    canal: str = CANAL_WHATSAPP,
    turno_iniciado_em: datetime.datetime | None = None,
    template: str | None = None,
    parametros: Sequence[str] = (),
    media: str | None = None,
    lista: Sequence[Mapping[str, Any]] = (),
    pede_localizacao: bool = False,
) -> str | None:
    """Grava a resposta e emite o `agent.replied`. Devolve o `reply_id`, ou `None`.

    `None` e a repeticao: a chave ja tinha uma resposta deste tenant, e nao se
    emite nada. Os identificadores vem **todos** do estado do turno, que os
    tirou da invocacao (`estado_inicial`): nenhum vem do texto.

    Com `template` (KAM-221), a resposta sai como esse *template*, com os
    `parametros` pela ordem: **valores** ja resolvidos, que o consumidor poe no
    corpo sem os ler. O `texto` continua obrigatorio: e o que a notificacao
    diria com a janela aberta, e o consumidor do WhatsApp nao o envia com o
    *template*. Um *template* nao leva botoes.

    Com `media` (KAM-246), a chave do STO da imagem: o consumidor do WhatsApp
    envia-a antes do texto, ou no cabecalho dos botoes se for a de um produto (KAM-362). Nunca com *template*.

    Com `lista` (KAM-375), as linhas da lista seleccionavel que o *renderer*
    montou: o consumidor envia-a como *interactive list*, com o
    `TITULO_DA_LISTA` no botao. Nunca com botoes, *template* ou imagem.
    """
    # A forma valida-se antes de abrir a transaccao, e outra vez no
    # `gravar_resposta`: o custo e nada, e a base nao ve uma resposta sem forma.
    # **Materializa-se uma vez**: um gerador passado aos dois chegava vazio ao
    # segundo, e a linha gravava-se sem botoes nem parametros (achado 3 da
    # revisao do KAM-226).
    botoes, parametros = tuple(botoes), tuple(parametros)
    if isinstance(texto, str):
        botoes, lista = accao_que_cabe(texto, botoes, lista, template=template, media=media)
    _forma(texto, chave=chave, botoes=botoes, canal=canal, template=template, parametros=parametros)
    _media_sem_template(media, template, estado["tenant_id"])
    lista = tuple(lista)
    if lista:
        linhas_da_lista(lista, botoes=botoes, template=template, media=media)
    with tenant_guard.tx(ligacao, estado["tenant_id"]) as cursor:
        return gravar_resposta(
            cursor,
            estado,
            texto,
            chave=chave,
            botoes=botoes,
            canal=canal,
            turno_iniciado_em=turno_iniciado_em,
            template=template,
            parametros=parametros,
            media=media,
            lista=lista,
            pede_localizacao=pede_localizacao,
        )


def _media_sem_template(media: str | None, template: str | None, tenant_id: Any) -> str | None:
    if media is not None and template is not None:
        raise RespostaInvalidaError("uma imagem nao sai com template")
    return media_da_resposta(media, tenant_id)


def gravar_resposta(
    cursor: Any,
    estado: Mapping[str, Any],
    texto: str,
    *,
    chave: str,
    botoes: Sequence[str | Mapping[str, Any]] = (),
    canal: str = CANAL_WHATSAPP,
    turno_iniciado_em: datetime.datetime | None = None,
    template: str | None = None,
    parametros: Sequence[str] = (),
    media: str | None = None,
    lista: Sequence[Mapping[str, Any]] = (),
    pede_localizacao: bool = False,
) -> str | None:
    """O `emitir_resposta` sobre um cursor **ja** dentro do `tenant_guard.tx`.

    Para quem escreve a resposta na transaccao de outra coisa (KAM-226): o
    aviso ao dono nasce na transaccao do `quote.requested`, e o `tenant_guard`
    recusa uma segunda transaccao na mesma ligacao. A forma valida-se antes do
    `INSERT`, e quem chama leva o `ROLLBACK` se ela levantar.
    """
    if isinstance(texto, str):
        botoes, lista = accao_que_cabe(texto, tuple(botoes), lista, template=template, media=media)
    pares, parametros = _forma(
        texto, chave=chave, botoes=botoes, canal=canal, template=template, parametros=parametros
    )
    tenant_id = estado["tenant_id"]
    media = _media_sem_template(media, template, tenant_id)
    linhas = linhas_da_lista(lista, botoes=botoes, template=template, media=media) if lista else None
    if pede_localizacao and (
        pares or linhas or template is not None or media is not None or len(texto) > MAXIMO_DO_TEXTO_COM_BOTOES
    ):
        raise RespostaInvalidaError("um pedido de localizacao leva so um texto curto")
    contact_id = estado["contact_id"]
    conversation_id = estado["conversation_id"]
    thread_id = estado["thread_id"]
    linha_nova = (
        tenant_id,
        chave,
        contact_id,
        conversation_id,
        canal,
        texto,
        json.dumps(pares, ensure_ascii=False),
        turno_iniciado_em,
    )
    if linhas is not None:
        cursor.execute(
            SQL_INSERIR_COM_LISTA,
            (*linha_nova, json.dumps(linhas, ensure_ascii=False), TITULO_DA_LISTA),
        )
    elif pede_localizacao:
        cursor.execute(SQL_INSERIR_COM_LOCALIZACAO, linha_nova)
    elif media is not None:
        cursor.execute(SQL_INSERIR_COM_MEDIA, (*linha_nova, media))
    elif template is None:
        cursor.execute(SQL_INSERIR, linha_nova)
    else:
        cursor.execute(SQL_INSERIR_COM_TEMPLATE, (*linha_nova, template, parametros))
    linha = cursor.fetchone()
    if linha is None:
        return None
    reply_id = str(linha[0])
    payload = {
        "reply_id": reply_id,
        "thread_id": thread_id,
        "conversation_id": str(conversation_id),
        "contact_id": str(contact_id),
        "canal": canal,
    }
    cursor.execute(
        SQL_EMITIR,
        (TIPO, tenant_id, str(conversation_id), json.dumps(payload, sort_keys=True)),
    )
    cursor.fetchone()
    return reply_id


class SaidaPorEvento:
    """A `PortaDeSaida` do grafo, ligada: grava a resposta e emite o evento.

    Substitui a `SaidaPorLigar` no `main()`. Quem a monta passa a fabrica de
    ligacoes do `kamba_app` (`ligacao.ligar_para_saida`).
    """

    __slots__ = ("_abrir", "_canal_de", "_relogio", "_aviso", "_paragem")

    def __init__(
        self,
        abrir_ligacao: Callable[[], Any],
        *,
        canal_de: Callable[[Mapping[str, Any]], str] = canal_por_omissao,
        relogio: Callable[[], datetime.datetime] = _agora,
        aviso: Callable[[str], None] | None = None,
        paragem: bool = False,
    ) -> None:
        self._paragem = paragem
        self._abrir = abrir_ligacao
        self._canal_de = canal_de
        self._relogio = relogio
        self._aviso = aviso

    @medido(Passo.ESCREVER_A_RESPOSTA)
    async def enfileirar(
        self,
        estado: Mapping[str, Any],
        texto: str,
        *,
        chave: str,
        botoes: Sequence[str | Mapping[str, Any]] = (),
        media: str | None = None,
        lista: Sequence[Mapping[str, Any]] = (),
        pede_localizacao: bool = False,
    ) -> None:
        # O inicio e o canal leem-se aqui, na tarefa do no: o `to_thread` copia
        # o contexto, mas o `INICIO_DO_TURNO` fica lido onde o turno o pos, e a
        # *thread* recebe valores e nao um `ContextVar`.
        inicio = INICIO_DO_TURNO.get() or self._relogio()
        canal = self._canal_de(estado)
        reply_id = await asyncio.to_thread(
            self._gravar, estado, texto, chave, tuple(botoes), canal, inicio, media, tuple(lista),
            pede_localizacao,
        )
        if reply_id is None and self._aviso is not None:
            # Uma repeticao nao e erro: e o turno a voltar sobre a mesma chave.
            # Conta-se para se ver quantas vezes o *shim* repete um turno que ja
            # tinha respondido.
            self._aviso("resposta_repetida")

    def _gravar(
        self,
        estado: Mapping[str, Any],
        texto: str,
        chave: str,
        botoes: Sequence[str | Mapping[str, Any]],
        canal: str,
        inicio: datetime.datetime,
        media: str | None = None,
        lista: Sequence[Mapping[str, Any]] = (),
        pede_localizacao: bool = False,
    ) -> str | None:
        """O corpo sincrono do envio, na *thread*: abre, grava e emite, fecha."""
        ligacao = self._abrir()
        try:
            if self._paragem and canal == CANAL_WHATSAPP:
                # KAM-605: numa loja parada so passam os toques de um pedido ja feito, e a resposta nao abre outra conversa.
                texto, botoes, lista = loja_parada.adaptar(
                    ligacao, estado, texto, botoes, lista, titulo_do_botao=titulo_do_botao
                )
            return emitir_resposta(
                ligacao,
                estado,
                texto,
                chave=chave,
                botoes=botoes,
                canal=canal,
                turno_iniciado_em=inicio,
                media=media,
                lista=lista,
                pede_localizacao=pede_localizacao,
            )
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — a resposta ja ficou ou ja falhou
                pass


__all__ = [
    "AGREGADO",
    "CANAIS",
    "CANAL_PAINEL",
    "AVISOS_ENTREGUES",
    "CANAL_DO_TURNO",
    "CANAL_WHATSAPP",
    "CLASSES_DA_MEDIA",
    "FINALIDADE",
    "FORMA_DO_TEMPLATE",
    "INICIO_DO_TURNO",
    "MAXIMO_DE_PARAMETROS",
    "MAXIMO_DO_PARAMETRO",
    "MAXIMO_DO_TEXTO_COM_BOTOES",
    "RespostaInvalidaError",
    "SaidaPorEvento",
    "TIPO",
    "VERSAO",
    "PREFIXO_DO_ACEITO",
    "TITULOS",
    "TITULO_DA_LISTA",
    "accao_que_cabe",
    "canal_do_turno",
    "canal_por_omissao",
    "emitir_resposta",
    "gravar_resposta",
    "linhas_da_lista",
    "media_da_resposta",
    "titulo_do_botao",
]
