"""O que todas as etapas do Vendedor usam (KAM-427): as portas e as `Dependencias`,
a leitura do turno, a chamada as tools com repeticao e aviso, e os motivos de
passagem a pessoa.

Nao ha aqui decisao de nenhuma etapa da venda: uma regra de uma etapa vive no
ficheiro dela.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from kamba_core.idx.ajuda import marcar_codigos

from ...concierge.politica import SemPolitica
from ...degradacao import SemDegradacao
from ...tls.contexto import Confirmation, ToolContext
from ...tls.erros import (
    LIMIT_EXCEEDED,
    NOT_FOUND,
    OUT_OF_STOCK,
    PRICE_CHANGED,
    UPSTREAM_DOWN,
    UPSTREAM_TIMEOUT,
    VALIDATION_ERROR,
)
from ...validador.render import e_foto_de_produto
from .arestas import AVISOS, VERSAO_DO_GRAFO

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
        pede_localizacao: bool = False,
    ) -> None:
        """`media`, quando vem, e a chave do STO da arte do social (KAM-246).

        `lista`, quando vem, sao as linhas `{id, titulo, descricao}` da lista
        seleccionavel que o *renderer* montou (KAM-375). `pede_localizacao` poe o botao da Meta que
        a pede, e vai so com o texto (KAM-395).

        So os passa quem os tem: o `send` nao os poe quando o rascunho nao os
        traz, e uma porta mais antiga continua a servir os outros turnos.
        """
        ...


# A `HandoffIndisponivel` **mudou de casa e nao de nome** (KAM-034): esta
# definida em `kamba_agr/handoff/portas.py`, e a `entrada.py` e a `passagem.py`,
# que a apanham, importam de la o mesmo objecto. A razao esta na *docstring* daquele modulo, em duas linhas: quem a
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
    #: KAM-432. A resposta do dono a um pedido por aceitar (`aprovacao_da_loja.AprovacoesPeloCom`), que
    #: so o grafo do dono chama. `None` e nada se decide. **Nao e uma tool**: nenhum modelo a ve.
    aprovacoes: Any | None = None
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
    #: KAM-392. A flag `KAMBA_CARRINHO_DE_VARIAS_LINHAS`: um artigo novo junta-se ao
    #: carrinho em vez de o substituir, e o resumo leva a lista de o alterar. Desligada por
    #: omissao: liga-se com os textos aprovados pelo fundador e depois de medida em `staging`.
    varias_linhas: bool = False
    #: KAM-503. A flag `KAMBA_AVISOS_AO_DONO` (KAM-434): sem ela, a conversa do dono nao lhe promete
    #: um aviso que ninguem envia.
    avisos_ao_dono: bool = False
    #: KAM-397. A flag `KAMBA_PONTOS_DE_LEVANTAMENTO`: o carrinho diz onde se levanta, e pergunta
    #: se a loja tiver mais do que um ponto. Conta com as `varias_linhas` e o `tradutor`: e no
    #: `linhas.py` que se propoe outra vez com o ponto, e e o tradutor que le a resposta escrita.
    #: Desligada por omissao: liga-se com os textos aprovados, uma loja com ponto, e a medicao.
    pontos: bool = False
    #: KAM-400. A flag `KAMBA_MEIOS_DE_PAGAMENTO`: ao confirmar, o cliente escolhe como paga se a
    #: loja tiver mais do que um meio, e pode mudar enquanto nao pagou. Com as mesmas flags dos
    #: `pontos`, e desligada por omissao pelas mesmas razoes: **uma loja sem meio nenhum deixa
    #: de registar encomendas**.
    meios: bool = False
    #: KAM-395. A flag `KAMBA_ENTREGA_AO_DOMICILIO`: o cliente escolhe levantar ou receber, a zona e
    #: a morada, antes do resumo. Com as mesmas flags dos `pontos`, e desligada por omissao. Sem a
    #: porta das moradas nao vale: nao havia onde as guardar.
    entrega: bool = False
    #: KAM-395. A morada da entrega, no COM: `moradas_de_entrega.MoradasPeloCom`. **Nao e uma
    #: tool**: nenhum modelo a ve, nem ao que por ela passa.
    moradas: Any | None = None
    #: KAM-400. A porta que le e muda o meio de uma encomenda: `meios_da_encomenda.MeiosPeloCom`.
    meios_da_encomenda: Any | None = None
    #: KAM-398. A flag `KAMBA_REVISAO_DA_ENCOMENDA`: o resumo final diz o subtotal, a taxa e as
    #: condicoes da loja, o «Alterar» toma o lugar do «Mudar carrinho», e um pedido expirado
    #: refaz-se com um toque. Com as mesmas flags dos `pontos`, e desligada por omissao: os textos
    #: esperam pela aprovacao do fundador. Um botao que ja esteja no ecra trata-se sem ela.
    revisao: bool = False
    #: KAM-398. As linhas de um pedido expirado (`encomenda_expirada.EncomendasExpiradas`), ou
    #: `None` sem COM.
    encomendas_expiradas: Any | None = None
    #: KAM-458. A flag `KAMBA_TRADUTOR_DE_ESCOLHAS`: a resposta escrita volta a opcao que o
    #: cliente viu, a quantidade leva o `sku` no id, e o texto deixa de contradizer a lista.
    #: Conta com a `jornada`. Desligada por omissao. **A escolha do componente nao depende
    #: dela**: o tradutor decide-o sempre, e os ecras de antes estao fixados por ensaio.
    tradutor: bool = False
    #: KAM-458. As opcoes da ultima pergunta entregue ao cliente (`opcoes_abertas.py`), por
    #: uma leitura sincrona. `None` e nenhuma resposta escrita se liga a uma lista.
    opcoes_abertas: Callable[[Mapping[str, Any]], Any] | None = None
    #: KAM-458. O `kamba-router` a escolher entre as opcoes oferecidas, so quando as regras nao
    #: decidem: `classificador.ClassificadorDeEscolha`.
    classificador_de_escolha: Any | None = None
    #: KAM-460. As encomendas por concluir do contacto, lidas no COM
    #: (`encomendas_abertas.EncomendasAbertas`), para o «cancelar» dizer o que continua registado
    #: e para a consulta do KAM-409.
    #: `None` e o AGR sem COM, que tambem nao cria encomendas. **Nao e uma tool**: nenhum modelo a ve.
    encomendas_abertas: Any | None = None
    #: KAM-399. O cliente que cancela uma encomenda (`cancelamento_da_encomenda.CancelamentosPeloCom`).
    #: So depois do «Sim, cancelar». **Nao e uma tool**: nenhum modelo a ve.
    cancelamentos: Any | None = None
    #: KAM-399. Os botoes da ultima resposta entregue (`opcoes_abertas.leitor_da_ultima_resposta`):
    #: um «sim» escrito so cancela em resposta a pergunta. `None`, ou uma falha, e volta-se a perguntar.
    ultima_resposta: Callable[[Mapping[str, Any]], tuple[str, ...]] | None = None
    #: KAM-440. A encomenda que ficou sem resposta (`encomenda_incerta.EncomendasIncertas`): pergunta-se
    #: ao COM se existe, e a duvida fica escrita num evento que volta a perguntar. `None` com a
    #: `KAMBA_ENCOMENDA_INCERTA` desligada ou sem COM, e a conversa vai logo a uma pessoa. **Nao e uma
    #: tool**: nenhum modelo a ve.
    incertas: Any | None = None
    #: KAM-393. O carrinho guardado no COM (`carrinhos_guardados.CarrinhosGuardados`): o carrinho
    #: sobrevive a conversa, e o cliente que volta encontra-o. `None` com a
    #: `KAMBA_CARRINHO_GUARDADO` desligada ou sem COM. So vale com as `varias_linhas`. **Nao e uma
    #: tool**: nenhum modelo a ve.
    carrinhos_guardados: Any | None = None
    #: KAM-394. Os dados que o cliente da de si (`dados_do_cliente.DadosDoCliente`): sem eles a
    #: encomenda nao se cria. `None` com a `KAMBA_IDENTIFICACAO_DO_CLIENTE` desligada ou sem COM.
    #: **Nao e uma tool**: nenhum modelo a ve.
    dados_do_cliente: Any | None = None
    #: KAM-388. A ficha do produto (`ficha_do_produto.FichasDoProduto`): o artigo escolhido leva
    #: «Comprar», «Ver detalhes» e «Outro produto», e a quantidade pergunta-se depois. `None` com
    #: a `KAMBA_FICHA_DO_PRODUTO` desligada ou sem COM. So vale com a `jornada` e o `tradutor`.
    fichas: Any | None = None
    #: KAM-362. A fotografia do produto (`foto_do_produto.FotosDoProduto`): o artigo que se mostra
    #: sozinho leva a imagem. `None` com a `KAMBA_FOTO_DO_PRODUTO` desligada, e nenhuma sai.
    fotos: Any | None = None
    #: KAM-389. As variantes de um produto (`variantes_do_produto.VariantesDoProduto`): pergunta-se um
    #: eixo de cada vez, e compra-se a combinacao. `None` com a `KAMBA_VARIANTES` desligada ou sem COM. So
    #: vale com as `fichas`: e o «Comprar» delas que abre a pergunta. **Nao e uma tool**.
    variantes: Any | None = None
    #: KAM-458. O registo por loja: `(tenant_id, "{pergunta}_{como}")`.
    registar_escolha: Callable[[str, str], None] | None = None
    #: KAM-409. A cobranca de uma encomenda por pagar, a mesma leitura da mensagem da
    #: referencia: `eventos.encomenda.EncomendaPeloCom`. `None` sem COM.
    encomenda_a_pagar: Any | None = None
    #: KAM-409. A flag `KAMBA_CONSULTA_DA_ENCOMENDA`: perguntar por um pedido sem dizer qual
    #: mostra os que estao por concluir, e o «paguei» com varios por pagar tambem. Desligada
    #: por omissao. Um botao que ja esteja no ecra trata-se com ela desligada.
    consulta_da_encomenda: bool = False
    #: KAM-407. A flag `KAMBA_COMPROVATIVO_DA_VENDA`: um pedido pago oferece o comprovativo, e quem o
    #: pede por escrito vai a consulta. Desligada por omissao.
    comprovativo: bool = False
    #: KAM-402. A flag `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA`: as instrucoes de pagamento repetidas
    #: levam o «Já paguei» da cobranca. Desligada por omissao.
    comprovativo_de_transferencia: bool = False
    #: KAM-383. A flag `KAMBA_MENU_DE_ENTRADA`: uma saudacao recebe o que ficou a meio, ou o menu das
    #: cinco opcoes. Conta com a `jornada` e o `tradutor`, que le a resposta escrita. Desligada por
    #: omissao: os textos esperam pela aprovacao do fundador.
    menu_de_entrada: bool = False
    #: KAM-387. A flag `KAMBA_AJUDA_NA_PESQUISA`: uma pesquisa sem resultados oferece as categorias da
    #: loja, e um artigo esgotado as alternativas. Conta com a `jornada` e o `tradutor`, que le a
    #: resposta escrita; e com os filtros do KAM-386, que escrevem a categoria no indice: sem eles nao
    #: ha o que oferecer, e sai a resposta de sempre. Desligada por omissao.
    ajuda_na_pesquisa: bool = False
    #: KAM-385. A flag `KAMBA_CODIGO_DO_ARTIGO`: um codigo de barras escrito e uma pesquisa, se a loja
    #: tiver o artigo. Conta com a `ajuda_na_pesquisa`. Desligada por omissao.
    codigo_do_artigo: bool = False
    #: KAM-415. A flag `KAMBA_PESQUISA_POR_DESCRICAO`: «algo para passar a roupa» e uma pesquisa, ainda que
    #: nenhum modelo o diga. O que se acha decide-se no `search_catalog`. Desligada por omissao.
    pesquisa_por_descricao: bool = False
    #: KAM-587. A flag `KAMBA_ESTADO_DA_CONVERSA`: o modelo le a frase com o ponto da conversa a frente, e o
    #: que ela pode fazer decide-se no `passos.py`. Conta com a `jornada`, o `tradutor` e as `varias_linhas`,
    #: que sao quem le a resposta as perguntas que faz. Desligada por omissao.
    estado_da_conversa: bool = False
    #: KAM-413. A flag `KAMBA_SUGESTOES`: quem junta um artigo ao carrinho ve, uma vez, ate tres produtos
    #: da mesma loja. Conta com a `jornada`, o `tradutor`, que le a resposta escrita, e as `varias_linhas`,
    #: sem as quais um segundo artigo tomava o lugar do primeiro; e com os filtros do KAM-386, como a ajuda.
    #: Desligada por omissao. Um «Não, obrigado» que ja esteja no ecra trata-se com ela desligada.
    sugestoes: bool = False
    #: KAM-383. O registo por loja: `(tenant_id, acontecimento)`, um dos `ACONTECIMENTOS_DA_ENTRADA`.
    registar_entrada: Callable[[str, str], None] | None = None

    def __post_init__(self) -> None:
        if not (self.jornada and self.tradutor):
            object.__setattr__(self, "menu_de_entrada", False)
            object.__setattr__(self, "ajuda_na_pesquisa", False)
        if not self.ajuda_na_pesquisa:
            object.__setattr__(self, "codigo_do_artigo", False)
        if not (self.jornada and self.tradutor and self.varias_linhas):
            object.__setattr__(self, "sugestoes", False)
            object.__setattr__(self, "estado_da_conversa", False)
        if not self.varias_linhas:
            object.__setattr__(self, "carrinhos_guardados", None)
        if self.moradas is None or not self.varias_linhas:
            object.__setattr__(self, "entrega", False)
        if not (self.jornada and self.tradutor):
            object.__setattr__(self, "fichas", None)
        if self.fichas is None:
            object.__setattr__(self, "variantes", None)
        if self.relogio is None:
            import time

            object.__setattr__(self, "relogio", time.time)


#: O que o registo diz da entrada (KAM-383). Lista **fechada**, sem texto do cliente.
ACONTECIMENTOS_DA_ENTRADA: Final = (
    "saudacao",
    "opcao_expirada",
    "linha_retirada",
    *(f"{oque}_{como}" for oque in ("pedido", "carrinho", "categorias") for como in ("por_prazo", "upstream")),
)


def registar_entrada(deps: Dependencias, estado: Mapping[str, Any], acontecimento: str) -> None:
    """Um acontecimento da entrada no registo, so com a flag dela."""
    if acontecimento not in ACONTECIMENTOS_DA_ENTRADA:
        raise ValueError(f"{acontecimento!r} nao e um acontecimento da entrada")
    if deps.menu_de_entrada and deps.registar_entrada is not None:
        deps.registar_entrada(str(estado["tenant_id"]), acontecimento)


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


def com_codigos(deps: Dependencias, texto: str) -> str:
    """O texto como as regras o leem: com a flag do KAM-385, um codigo de barras e o nome de um artigo.

    So para ler. A pesquisa leva o que o cliente escreveu.
    """
    return marcar_codigos(texto) if deps.codigo_do_artigo else texto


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
    if not textos and estado.get("input_kind") == "location":
        return []  # KAM-395: uma localizacao nao tem texto, e a frase de ontem nao fala por ela
    from .leitura import sem_o_resumo  # o `leitura.py` importa este modulo

    textos = sem_o_resumo(textos or [_texto_do_cliente(estado)], com_carrinho=bool(estado.get("cart")))
    recusas = (estado.get("escolha_do_turno") or {}).get("recusas")
    return _sem_as_recusas(textos, recusas) if recusas else textos


#: Onde acaba uma parte do que o cliente diz: a pontuacao, ou um «quero» ou um «mas» sem ela.
_FIM_DA_CLAUSULA: Final = re.compile(
    r"[,;.!]+(?=\s|$)|\n+|\s+(?=mas\b)|(?<!não)(?<!nao)\s+(?=(?:quero|queria|prefiro|quanto|confirm\w+)\b)", re.IGNORECASE
)


def clausulas(texto: str) -> list[tuple[int, int]]:
    """`(principio, fim)` de cada parte do texto, por ordem: «não quero, quanto custa a entrega?» tem duas."""
    fins = [*((m.start(), m.end()) for m in _FIM_DA_CLAUSULA.finditer(texto)), (len(texto), len(texto))]
    partes, de = [], 0
    for ate, seguinte in fins:
        if texto[de:ate].strip():
            partes.append((de, ate))
        de = seguinte
    return partes


def _sem_as_recusas(textos: list[str], recusas: Sequence[Sequence[int]]) -> list[str]:
    """As mensagens sem o que nelas so recusava a sugestao (KAM-413); a que so recusava sai inteira."""
    ditas = {tuple(r) for r in recusas}
    restam: list[str] = []
    for i, texto in enumerate(textos):
        partes = clausulas(texto)
        ficam = [p for j, p in enumerate(partes) if (i, j) not in ditas]
        if len(ficam) == len(partes):
            restam.append(texto)
        elif ficam:
            restam.append(", ".join(texto[de:ate].strip() for de, ate in ficam))
    return restam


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


def resposta_anterior(estado: Mapping[str, Any]) -> str:
    """A `_ultima_resposta`, sem a que este turno ja deu: um turno que se repete nao responde a si proprio."""
    ids, antes = set(estado.get("mensagens_do_turno") or ()), []
    for mensagem in estado.get("messages") or ():
        if ids and (mensagem.get("id") if isinstance(mensagem, Mapping) else getattr(mensagem, "id", None)) in ids:
            break
        antes.append(mensagem)
    return _ultima_resposta({"messages": antes})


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


#: Os motivos de *handoff*. Os tres primeiros sao os `handoff_triggers` do
#: `registry/vendedor.yaml`; os dois ultimos vem das linhas do §14 («validador
#: falha 2x» e «COM/PAY/IDX indisponivel»), que mandam ao *handoff* sem serem
#: gatilho de guardrail. Lista fechada: e o que o §11 poe no `interrupt` e o que
#: um humano le para saber porque foi chamado.
MOTIVO_PEDIDO: Final = "pedido_humano"
MOTIVO_RECLAMACAO: Final = "reclamacao_grave"
MOTIVO_SENSIVEL: Final = "saude"
#: KAM-607. Quem escreve, ou alguem ao pe, pode estar em perigo. O colega e o cliente leem outra coisa.
MOTIVO_PERIGO: Final = "perigo"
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
    MOTIVO_PERIGO,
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

    KAM-357: o `media_ref` segue quando a tool o traz, e so com a forma da chave de uma
    fotografia de produto (KAM-362). Qualquer outro valor (um URL, a foto do dono) **cai** aqui,
    e a oferta degrada a so-texto, em vez de a `Oferta` levantar e o turno ir a
    *handoff* por uma imagem.
    """
    crua = {
        "sku": str(dados["sku"]),
        "nome": str(dados.get("nome", "")),
        "preco_tipo": str(dados.get("preco_tipo", "fixo")),
    }
    media_ref = dados.get("media_ref")
    if e_foto_de_produto(media_ref):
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


def _opcao_do_turno(estado: Mapping[str, Any]) -> tuple[str, str] | None:
    """`(prefixo, valor)` do id de conjunto dinamico tocado neste turno, ou `None` (KAM-375)."""
    from .degradado.intencoes import opcao_seleccionada

    return opcao_seleccionada(_botao_do_turno(estado))


#: Um `numero_publico` no texto (`CLASSE_DO_NUMERO` da revisao `0030`, oito
#: caracteres). Um falso positivo nao escolhe nada: o executor so o usa se casar
#: um pedido do proprio contacto. Sem hifen a volta: `ORC-ABCDEFGH` e um orcamento.
_NUMERO_DO_PEDIDO: Final = re.compile(r"(?<![\w-])([0-9A-HJKMNP-TV-Z]{8})(?![\w-])")


def numero_do_pedido(texto: str, *, perguntado: bool = False) -> str | None:
    """O `numero_publico` que o cliente escreveu, ou `None` (KAM-426).

    Oito letras do alfabeto dele tambem fazem uma palavra («chegaram»), e oito algarismos um
    telefone ou uma data. Vale o que mistura letras e algarismos; depois, um so de letras em
    maiusculas numa frase que as nao tem todas; e, na resposta a nossa pergunta
    (`perguntado`), qualquer um que venha sozinho.

    shortcut: um numero sem algarismos (so os anteriores ao KAM-491) em minusculas a meio de uma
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


#: «12500KZS» e «10000MAH» tem a forma de um numero publico, e sao dinheiro e uma bateria.
_VALOR_EM_KZ: Final = re.compile(r"\d+(?:KZS?|AKZ|MAH)$")


def _resposta_estatica(texto: str) -> dict[str, Any]:
    """Um rascunho ja pronto, que **nao** passa pelo `validate` (linha 34).

    E por isso que nenhum destes textos leva digitos: a aresta 34 vai direita ao
    `send`, pelo que um numero aqui era um numero sem *fact* a chegar ao cliente
    por um caminho que o validador nao ve. Ha ensaio que o mede sobre todos.
    """
    return {"draft": {"blocos": (), "texto": texto, "botoes": (), "ok": True, "erros": ()}}
