"""Arranque do AGR.

Escuta em `127.0.0.1` por omissao. Dentro de um contentor e preciso escutar em
`0.0.0.0` para que a rede do compose chegue ao processo, e e por isso que o
`Dockerfile` define `HOST=0.0.0.0` — mas nunca o faz o codigo por si, para que
correr o servico a mao na maquina de alguem nao abra uma porta na rede local
(`specs/01` §6, principio 7, e o DoD do KAM-001). **No AGR isto vale duas
vezes**, porque as rotas `/internal/*` existem a partir do KAM-025: o criterio 1
pede que nao estejam publicadas fora da rede interna, e a primeira linha dessa
defesa e a porta de escuta.

E o espelho de `services/*/src/server.ts` do lado Python: a regra tem de ser a
mesma nas duas linguagens, ou o `.env` passa a significar coisas diferentes em
servicos diferentes.

Tudo o que este processo escreve sai pelo `kamba_core.logger` (KAM-068,
`docs/logs.md`): `instalar` liga tambem o `logging` da biblioteca padrao — que
e por onde o uvicorn escreve — e as excepcoes por tratar. O uvicorn arranca com
`log_config=None` para **nao** instalar os seus proprios manipuladores, que
escreveriam texto livre ao lado das linhas JSON.

## A ordem do arranque, e porque e esta

O *logger* instala-se primeiro — e so ele, porque `instalar` nao le
configuracao nem abre nada —, e as guardas do ADR-002 correm **imediatamente
depois**, antes de se ler uma variavel de ambiente e antes de abrir uma porta:

1. `egresso.exigir_biblioteca_mit()` — se `langgraph_api` estiver importavel, o
   processo sai com `3` e nao serve um unico pedido. E o criterio 8 do KAM-025.
2. `egresso.exigir_sbom_mit()` — se uma distribuicao da lista de bloqueio
   estiver **instalada**, o mesmo `3`. E a segunda metade do criterio 7 do
   KAM-027, e nao e a mesma pergunta da de cima: o
   `langgraph-checkpoint-postgres` instala `langgraph.checkpoint.postgres`, que
   nenhum nome de `MODULOS_PROIBIDOS` encontraria.
3. `egresso.desligar_telemetria()` — impoe `false`, nao verifica. E o criterio 7
   do KAM-025.

Sai com codigo **3** e nao com `2`: o `2` e o de configuracao invalida, que o
KAM-001 ja usa para a porta, e os dois distinguem-se no painel de arranques. Um
codigo so dizia «nao arrancou» e nada mais.

Depois disso, o arranque pode ser lento e pode falhar: le o segredo da API
interna do cofre (`Secrets.arrancar` aborta sem ele em `prod`) e abre as duas
ligacoes. Uma falha aqui e um `return`, nunca um `uvicorn.run` a meio.
"""

from __future__ import annotations

import os
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

import uvicorn
from kamba_core import host, port
from kamba_core.destinos import (
    VARIAVEL_SINTETICOS,
    ConfiguracaoDeProdInvalida,
    ConfiguracaoSintetica,
    ConfiguracaoSinteticaInvalida,
    ValidacaoRecusada,
    exigir_ambiente,
    ler_excepcao,
)
from kamba_core.logger import Logger, codigo_com_classe, id_opaco, instalar
from kamba_core.secrets import AMBIENTES, EnvSecretProvider, Secrets
from kamba_core.storage import criar_storage_s3
from kamba_core.storage import ler_config as ler_config_do_sto

from . import egresso, eventos as evt, registo
from .admissao import Admissao, Tectos
from .catalogo.entrada import SEGREDOS_DO_STO, EntradaDaFoto
from .social import painel as painel_social
from .catalogo.visao import VisaoPeloGateway
from .api_interna import SEGREDO_DA_API, SEGREDO_DO_PAINEL, rotas
from .app import create_app
from .aviso_do_ritmo import avisador
from .checkpointer import VIAS, CheckpointerDoAgr
from .contexto import assistente_no_painel_ligado
from .conversa import leitor, leitor_da_loja, leitor_de_contacto, leitor_de_papel
from .dono.accoes import PortaDeConfirmacao
from .handoff.autenticacao import verificador
from .concierge.politica import PoliticaDeConcierge
from .concierge.hnd import RascunhoDoHnd
from .concierge.portas import PortaDeRascunho, ProvedorDeRascunhoPorLigar
from .concierge.rascunho import ServicoDeRascunho
from .concierge.servico import Decisor
from .degradacao import DetectorDeDegradacao
from .guardas.classificador import ClassificadorDeGuarda
from .verticais.vendedor.arestas import VERSAO_DO_GRAFO as VERSAO_DO_VENDEDOR
from .verticais.vendedor.apoio import TTL_DO_CARRINHO_S
from .verticais.vendedor.classificador import ClassificadorDeEscolha, ClassificadorDeIntencao
from .verticais.vendedor.entrega import separar_a_morada
from .verticais.vendedor.estado_da_venda import passo_com_o_detalhe
from .verticais.vendedor.identificacao import separar
from .verticais.vendedor.menu import so_saudou
from .grafos import (
    PoliticaDoTurno,
    PortaDeGrafos,
    PortasIncoerentesError,
    admitir,
    compilar,
    loja_do_turno,
    para_validar,
)
from .handoff.servico import ModosDoHnd, ProvedorDoHnd, ServicoDeHandoff
from .concierge.substituicao import Substituidor
from .handoff.retoma import Retomador
from .orcamento.porta import PortaDeOrcamento
from .eventos.encomenda import EncomendaPeloCom
from .eventos.ao_dono import AvisosAoDono
from .eventos.guardados import NotaPeloHnd
from .eventos.pela_resposta import NotificacaoPelaResposta
from .mensagens import LeitorDeMensagens
from .carrinhos_guardados import CarrinhosGuardados
from .dados_do_cliente import DadosDoCliente
from .encomenda_expirada import EncomendasExpiradas
from .encomenda_incerta import EncomendasIncertas
from .encomendas_abertas import EncomendasAbertas
from .ficha_do_produto import FichasDoProduto
from .foto_do_produto import FotosDoProduto
from .variantes_do_produto import VariantesDoProduto
from .aprovacao_da_loja import AprovacoesPeloCom
from .cancelamento_da_encomenda import CancelamentosPeloCom
from .meios_da_encomenda import MeiosPeloCom
from .moradas_de_entrega import MoradasPeloCom
from .nomes_dos_artigos import NomesDosArtigos
from .opcoes_abertas import leitor_da_ultima_resposta, leitor_de_opcoes
from .loja_parada import paragem_ligada
from .saida import SaidaPorEvento, canal_do_turno
from .metricas import METRICAS
from .passos_do_turno import TurnoMedido, linhas_do_registo
from .ligacao import (
    ligar_para_accoes,
    ligar_para_saida,
    ligar_para_checkpoint,
    ligar_para_concierge,
    ligar_para_eventos,
    ligar_para_handoff,
    ligar_para_leitura,
    ligar_para_llm,
    ligar_para_mensagens,
    ligar_para_o_estado_da_venda,
    ligar_para_tools,
    ligar_para_tranca,
)
from .meta import DEFAULT_PORT, SERVICE
from .tls import auditoria as tls_auditoria
from .tls.camada import ToolLayer
from .llm import aliases as llm_aliases
from .llm import destinos as llm_destinos
from .llm import precos as llm_precos
from .llm import registo as llm_registo
from .llm import screening as llm_screening
from .llm.cliente import ClienteDeLlm, PROXY_POR_OMISSAO, REF_CHAVE_VIRTUAL, VARIAVEL_DO_PROXY
from .handoff.cofre_do_atendimento import leitor_do_atendimento
from .llm.cofre_das_chaves import leitor_das_chaves
from .tls.catalogo import catalogo_do_piloto
from .tls import catalogo_tools
from .tls import orcamento_tools
from .tls import pagamento_manual
from .tls import fotografia_no_painel, pagamento_no_painel
from .verticais.vendedor.comprovativo_do_cliente import PortaDoComprovativo
from .tls.dados_bancarios import PortaDosDadosBancarios
from .tls.estado_da_venda import GuardaDoEstadoDaVenda
from .tls.registo_da_segunda import PortaComRegisto
from .tls.retidos import PortaComRetidos
from .tls.segunda_pessoa import PortaComSegundaPessoa
from .tls.embeddings import consulta_vectorial
from .tls.get_store_info import executar_com_pontos
from .tls.idx import LIMIAR_DO_RRF, LigacaoVectorial, executores_do_idx
from .tls.procura_do_dia import VARIAVEL_DOS_INDICADORES
from .tls.com import (
    SEGREDO_DO_COM,
    VARIAVEL_DA_BASE as VARIAVEL_DO_COM,
    ClienteDoCom,
    executores_do_com,
)
from .trancas import TrancaDeConversas
from .turno import ExecutorDeTurnos

#: A referencia do `secret` do *agent bot* no cofre (KAM-034, criterio 4).
#:
#: `instancias: conta` em `ops/secrets-inventory.yaml`, pelo que o nome leva a
#: instancia: `chatwoot_bot_secret/<tenant_id>`. A forma e a da
#: `litellm_virtual_key` do KAM-030, e nao a do `agr_internal_token` — que tem
#: `instancias: nenhuma` e e um valor so para o servico.
REF_SEGREDO_DO_BOT = "chatwoot_bot_secret"


class CredencialDoCom:
    """A credencial da API interna do COM, lida do cofre **quando for usada**.

    ## Porque e que isto existe, em vez de uma cadeia

    O catalogo da ToolLayer constroi-se **antes** do `Secrets.arrancar`, e nao
    por descuido: ele e a fonte da validacao (1) do §5.2, que corre com o registo
    — e o registo le-se primeiro de proposito, porque «nao ha nada a ganhar em
    descobrir uma subscricao sem consumidor **depois** de abrir sete ligacoes».
    Trocar a ordem mudava os codigos de saida que o dicionario §3.26 fixa.

    Logo os executores do COM nascem sem a credencial, e esta classe e o fio que
    a liga quando ela existir. Chamada antes disso, **levanta** — o que e um
    defeito de montagem e nao uma recusa: nenhuma tool corre antes de o arranque
    acabar, porque nenhum turno chega antes de o `uvicorn` escutar.

    E a leitura e **a cada chamada**, como no `api_interna.py`: uma rotacao do
    cofre chega sem reinicio.
    """

    __slots__ = ("_ler",)

    def __init__(self) -> None:
        self._ler: Callable[[], str] | None = None

    def ligar(self, ler: Callable[[], str]) -> None:
        self._ler = ler

    def __call__(self) -> str:
        if self._ler is None:
            raise RuntimeError(
                "a credencial do COM foi pedida antes de o arranque ler o cofre: "
                "e defeito de montagem do __main__ e nao uma recusa (KAM-178)"
            )
        return self._ler()


def _cliente_do_com(log: Logger, credencial: CredencialDoCom) -> ClienteDoCom | None:
    """O cliente da API interna do COM, se houver COM com quem falar.

    **Sem `KAMBA_COM_URL` nao se liga nada**, e isso nao e uma falha: as cinco
    entradas do Vendedor ficam `declaradas` com o credor que ja tinham, e o
    `log` de arranque di-lo na linha `toollayer_pronta` (`ligadas_N_de_11`). Um
    endereco por omissao era um AGR a tentar falar com um COM que ninguem
    configurou — e a falhar no primeiro turno de um cliente em vez de no
    arranque.

    E o mesmo cliente para as tools de comercio e para a porta do *screening*
    das condicoes do `submit_quote` (KAM-228): sem ele, as condicoes de uma
    resposta do dono recusam, e a resposta sem condicoes segue.
    """
    base = os.environ.get(VARIAVEL_DO_COM, "").strip()
    if not base:
        log.warn(outcome="com_sem_endereco")
        return None
    return ClienteDoCom(base=base, credencial=credencial)


#: O endereco do anfitriao do HND na rede interna (KAM-329).
VARIAVEL_DO_HND = "KAMBA_HND_URL"


def _provedor_do_hnd(credencial: Callable[[], str]) -> ProvedorDoHnd | None:
    """O provedor HTTP do HND, se houver anfitriao. Sem ele, a omissao degrada."""
    base = os.environ.get(VARIAVEL_DO_HND, "").strip()
    return ProvedorDoHnd(base=base, credencial=credencial) if base else None


def _modos_do_hnd(credencial: Callable[[], str]) -> ModosDoHnd | None:
    """A `PortaDeModos` pelo mesmo anfitriao (KAM-329, criterio 5). Sem ele, a pausa fica por ligar."""
    base = os.environ.get(VARIAVEL_DO_HND, "").strip()
    return ModosDoHnd(base=base, credencial=credencial) if base else None


def _nota_do_hnd(credencial: Callable[[], str]) -> NotaPeloHnd | None:
    """A nota ao colega pelo mesmo anfitriao (KAM-475). Sem ele nao ha colega a quem a dar."""
    base = os.environ.get(VARIAVEL_DO_HND, "").strip()
    return NotaPeloHnd(base=base, credencial=credencial) if base else None


def _rascunho_do_hnd(credencial: Callable[[], str]) -> PortaDeRascunho:
    """O `postDraft` pelo mesmo anfitriao (KAM-377). Sem ele, o por-ligar levanta e o prazo fecha."""
    base = os.environ.get(VARIAVEL_DO_HND, "").strip()
    return RascunhoDoHnd(base=base, credencial=credencial) if base else ProvedorDeRascunhoPorLigar()


def _executores_do_comercio(cliente: ClienteDoCom | None) -> dict[str, Any]:
    """Os executores das tools de comercio, se houver COM com quem falar."""
    return executores_do_com(cliente) if cliente is not None else {}


def _portas_da_foto(entrada: Any, ambiente: str, desligados: frozenset[str]) -> dict[str, Any]:
    """As portas da foto do `PortasDoCatalogo` (KAM-231): as mesmas com e sem COM."""
    from .catalogo.descodificador import DescodificadorPillow
    from .catalogo.montagem import MODULO_DA_FOTO, EnhancePorEntitlement

    return {
        "ambiente": ambiente,
        # A oferta de «melhorar foto» com o `foto` activo (KAM-231, criterio 4).
        # KAM-127: e com o `foto` ligado no registo. O `foto` nao tem tool na
        # ToolLayer, e esta oferta e o unico sitio por onde o dono chega a ele.
        "enhance": EnhancePorEntitlement(
            evt.LeitorDeEntitlements(ligar_para_eventos).ler,
            desligado=MODULO_DA_FOTO in desligados,
        ),
        "descodificador": DescodificadorPillow(),
        "fonte_sobre": entrada.fonte_sobre,
        "storage": entrada.storage,
        "visao": entrada.visao,
        "destinos": entrada.destinos,
    }


def _portas_do_catalogo(
    credencial: CredencialDoCom,
    entrada: Any,
    ambiente: str,
    desligados: frozenset[str] = frozenset(),
    foto_falhou: Callable[[str, str], None] = lambda _tenant, _erro: None,
) -> Any:
    """As portas das quatro tools do catalogo do dono (KAM-119), que se ligam sempre, e da fotografia nova (KAM-614).

    Escrevem na nossa base (`catalog_ingestions`), como as do orcamento. O
    screening do KAM-088 e o Registo sao do COM: com `KAMBA_COM_URL`, pela
    ponte (`ScreeningPeloCom` com o sujeito `produto`, `RegistoPeloCom`); sem
    ele, pelas portas por ligar, que levantam — uma ingestao fica
    `bloqueada_categoria` com `screening_indisponivel` e nada se publica. O
    descodificador e o do Pillow (KAM-231, `catalogo/descodificador.py`) nas
    duas. A fonte (`FonteDoMed`), o STO, a visao e a porta de destinos vem da
    `EntradaDaFoto`, que o arranque liga depois do cofre e do gateway
    (`catalogo/entrada.py`); e o `ambiente` e o do processo, que decide se so
    entram imagens sinteticas (fora de `prod`, KAM-049).
    """
    from kamba_core.catalogo.screening import ScreeningPorLigar

    from .catalogo.descodificador import copia_para_o_cliente
    from .catalogo.montagem import PortasDoCatalogo
    from .tls.registo_com import RegistoPeloCom, RegistoPorLigar
    from .tls.screening import SUJEITO_DO_PRODUTO, ScreeningPeloCom

    base = os.environ.get(VARIAVEL_DO_COM, "").strip()
    if not base:
        portas = PortasDoCatalogo(
            screening=ScreeningPorLigar(),
            registo=RegistoPorLigar(),
            **_portas_da_foto(entrada, ambiente, desligados),
        )
    else:
        cliente = ClienteDoCom(base=base, credencial=credencial)
        portas = PortasDoCatalogo(
            screening=ScreeningPeloCom(cliente=cliente, sujeito_tipo=SUJEITO_DO_PRODUTO, vertical="dono"),
            registo=RegistoPeloCom(cliente=cliente),
            ficha=os.environ.get(VARIAVEL_DA_FICHA, "") == "ligada",
            copia_da_foto=copia_para_o_cliente if os.environ.get(VARIAVEL_DA_FOTO, "") == "ligada" else None,
            foto_falhou=foto_falhou,
            **_portas_da_foto(entrada, ambiente, desligados),
        )
    return portas


def _fotografia_no_painel(portas: Any) -> Any:
    """O servico da `tls/fotografia_no_painel`, ou `None` com a fotografia do produto desligada (KAM-614)."""
    if portas.copia_da_foto is None:
        return None
    from kamba_core.catalogo.fotografia import FotografiaDoProduto

    return fotografia_no_painel.FotografiaNoPainel(
        FotografiaDoProduto(
            storage=portas.storage,
            descodificador=portas.descodificador,
            destinos=portas.destinos,
            visao=portas.visao,
            lexico=portas.lexico,
            screening=portas.screening,
            ambiente=portas.ambiente,
            copia_da_foto=portas.copia_da_foto,
            aprovada=fotografia_no_painel.aprovada_por_uma_pessoa(ligar_para_accoes),
        )
    )


def _executores_do_social(credencial: CredencialDoCom) -> dict[str, Any]:
    """As quatro tools do modulo social do dono (KAM-121). **Ligam-se sempre.**

    Escrevem na nossa base (`brand_profile`, `content_calendar`,
    `content_items`). O screening do KAM-088 e do COM: com `KAMBA_COM_URL`, pela
    ponte (`ScreeningPeloCom` com o sujeito `conteudo`); sem ele, pela porta por
    ligar, que levanta — o calendario e a legenda recusam com
    `screening_indisponivel` e nada se grava. **O gerador das legendas fica por
    ligar nas duas** (`GeradorPorLigar`): o alias `social-text` nao existe, e o
    credor esta no bloco do KAM-121. O perfil e o calendario respondem sem ele.
    """
    from kamba_core.catalogo.screening import ScreeningPorLigar

    from .tls import social_tools
    from .tls.screening import SUJEITO_DO_CONTEUDO, ScreeningPeloCom
    from .tls.social import RepositorioSql

    base = os.environ.get(VARIAVEL_DO_COM, "").strip()
    screening: Any = ScreeningPorLigar()
    if base:
        cliente = ClienteDoCom(base=base, credencial=credencial)
        screening = ScreeningPeloCom(cliente=cliente, sujeito_tipo=SUJEITO_DO_CONTEUDO, vertical="dono")
    return social_tools.executores(social_tools.PortasDoSocial(repositorio=RepositorioSql, screening=screening))

#: Codigo de saida de uma guarda do ADR-002 violada. Distinto do `2` do KAM-001
#: (configuracao invalida), para que os dois se distingam num painel.
SAIDA_GUARDA_ADR002 = 3

#: Codigo de saida sem checkpointer (KAM-026, criterio 3).
#:
#: Proprio e nao o `2` da configuracao invalida, pela mesma razao que o `3` do
#: ADR-002: num painel, «o AGR nao arranca» sem dizer porque nao se diagnostica.
#: E o que distingue «falta a palavra-passe do `kamba_agr`» de «falta a porta».
SAIDA_SEM_CHECKPOINTER = 4

#: Codigo de saida com registo de verticais invalido (KAM-027, criterio 1).
#:
#: O quarto, pela mesma razao escrita acima: `2` configuracao, `3` guarda do
#: ADR-002, `4` sem checkpointer, `5` registo invalido. Sao as quatro maneiras
#: de este processo se recusar a arrancar, e cada uma manda olhar para um sitio
#: diferente — o `.env`, a imagem, o cofre da base, e `registry/`.
SAIDA_REGISTO_INVALIDO = 5

#: Codigo de saida sem auditoria de tools (KAM-028, critero 5).
#:
#: O quinto, pela mesma razao escrita acima: `2` configuracao, `3` guarda do
#: ADR-002, `4` sem checkpointer, `5` registo invalido, `6` sem auditoria. Um
#: AGR que arrancasse sem poder escrever `tool_audit` corria tools `money` sem
#: registo, que e o oposto do ADR-015 — e descobria-o no passo 7, **depois** de
#: o efeito ter acontecido.
SAIDA_SEM_AUDITORIA = 6

#: Codigo de saida sem gateway de LLM utilizavel (KAM-030).
#:
#: O **setimo**, pela mesma razao escrita acima: `2` configuracao, `3` guarda do
#: ADR-002, `4` sem checkpointer, `5` registo invalido, `6` sem auditoria de
#: tools, `7` sem gateway de LLM. Cada um manda olhar para um sitio diferente, e
#: este manda olhar para `llm/`.
#:
#: Cobre tres coisas, e as tres sao configuracao:
#:
#: * `llm/aliases.yaml` ou `llm/precos.yaml` que nao se leem;
#: * um alias com um fornecedor fora do inventario de subprocessadores — um
#:   destino de transferencia que ninguem registou (ADR-008);
#: * o papel desta ligacao sem `INSERT` nas catorze colunas de
#:   `dat.llm_call_log`.
#:
#: A guarda e a mesma ideia da do checkpointer e da da `tool_audit`, e pela mesma
#: razao: uma chamada a um modelo que corresse **sem** poder escrever a linha de
#: custo e de transferencia descobria-o depois de os dados terem saido de Angola.
#: O ADR-008 e o ADR-018 nao admitem isso, e um processo que aceita pedidos e so
#: depois descobre que nao registra perde a primeira chamada de cada reinicio em
#: silencio.
SAIDA_SEM_GATEWAY_LLM = 7

#: Codigo de saida com subscricoes por registar (KAM-038, criterio 1).
#:
#: O **oitavo**, pela mesma razao escrita acima: `2` configuracao, `3` guarda do
#: ADR-002, `4` sem checkpointer, `5` registo invalido, `6` sem auditoria de
#: tools, `7` sem gateway de LLM, `8` sem consumidores. Cada um manda olhar para
#: um sitio diferente, e este manda olhar para as `subscriptions` de
#: `registry/*.yaml`.
#:
#: Cobre as duas metades do criterio 1, que nao sao a mesma pergunta: um
#: `{tipo, versao}` **sem contrato publicado** (a validacao (4) do §5.2, que e a
#: do KAM-027 e nao uma segunda), e um tipo subscrito **sem handler** no AGR —
#: que seria um consumidor registado a marcar o evento como consumido sem
#: notificar ninguem.
SAIDA_SEM_CONSUMIDORES = 8

#: A variavel que diz o ambiente do cofre. A mesma do `entrada.ts` e do
#: `chaves.ts`; `dev` por omissao, e um valor fora dos tres **levanta** em vez
#: de cair em `dev` — um `KAMBA_ENV=producao` a servir segredos de `dev` e o
#: defeito que o `chaves.ts` do KAM-008 ja escreveu por extenso.
VARIAVEL_DE_AMBIENTE = "KAMBA_ENV"

#: KAM-358. A flag da jornada do Vendedor: so `ligada` a liga.
VARIAVEL_DA_JORNADA = "KAMBA_JORNADA_DO_VENDEDOR"

#: KAM-356. A paginacao «ver mais» do Vendedor, por cima da jornada: so `ligada`
#: a liga. Fica desligada ate a latencia da pagina de 5 estar medida no k3s.
VARIAVEL_DA_PAGINACAO = "KAMBA_PAGINACAO_DO_VENDEDOR"

#: KAM-392. O carrinho de varias linhas: so `ligada` o liga. Desligada por omissao, ate
#: o fluxo ser medido em `staging`; os textos foram aprovados pelo fundador a 2026-12-23. **O COM sobe
#: antes**: um COM que nao conheca o `recusa_por_linha` recusa o carrinho inteiro, e o cliente
#: ve so que o carrinho ficou como estava.
VARIAVEL_DAS_VARIAS_LINHAS = "KAMBA_CARRINHO_DE_VARIAS_LINHAS"

#: KAM-393. O carrinho guardado no COM, que o cliente encontra quando volta. So `ligada` a liga,
#: so com a `VARIAVEL_DAS_VARIAS_LINHAS`, e **o COM sobe antes com a mesma**: sem ela as tres
#: rotas respondem 501, e a conversa segue como se nao houvesse carrinho guardado.
VARIAVEL_DO_CARRINHO_GUARDADO = "KAMBA_CARRINHO_GUARDADO"

#: KAM-394. O Vendedor pede o nome e confirma o numero antes de criar a encomenda. A mesma
#: variavel no COM, que guarda os dados. Desligada por omissao.
VARIAVEL_DA_IDENTIFICACAO = "KAMBA_IDENTIFICACAO_DO_CLIENTE"

#: KAM-576. O cliente pede a copia dos dados dele e recebe um endereco de cinco minutos: so `ligada` a liga, com a
#: `VARIAVEL_DA_IDENTIFICACAO`. A mesma no `onboarding-web`, que serve a pagina, e no `onboarding-lote`, que a escreve; o
#: `worker-canal` poe o endereco, com a `ONBOARDING_ORIGEM`.
VARIAVEL_DA_COPIA = "KAMBA_COPIA_DOS_DADOS"

#: KAM-458. O tradutor de escolhas do Vendedor: a resposta escrita volta a opcao que o cliente
#: tem no ecra, a quantidade leva o `sku` no id, e o texto deixa de contradizer a lista. So
#: `ligada` o liga, e so com a `VARIAVEL_DA_JORNADA`, que e quem mostra as listas.
VARIAVEL_DO_TRADUTOR = "KAMBA_TRADUTOR_DE_ESCOLHAS"

#: KAM-409. A consulta das encomendas por concluir: perguntar por um pedido sem dizer qual
#: mostra os do contacto, e o «paguei» com varios por pagar tambem. So `ligada` a liga, e so
#: com os textos aprovados pelo fundador.
VARIAVEL_DA_CONSULTA_DA_ENCOMENDA = "KAMBA_CONSULTA_DA_ENCOMENDA"
#: KAM-388. O artigo escolhido leva «Comprar», «Ver detalhes» e «Outro produto», e publicar pelo
#: catalogo do dono leva a ficha ao COM: so `ligada` a liga, com a `VARIAVEL_DO_TRADUTOR` para os
#: botoes. **O COM sobe antes com a `COM_FICHA_DO_PRODUTO`**: sem ela nenhum produto tem ficha.
#: Desligada por omissao: os textos esperam pela aprovacao do fundador.
VARIAVEL_DA_FICHA = "KAMBA_FICHA_DO_PRODUTO"
#: KAM-362. O artigo que se mostra sozinho leva a fotografia dele, e publicar pelo catalogo do dono faz a copia que o
#: cliente ve: so `ligada` a liga. **A `0210`, o COM e o `worker-canal` sobem antes**: sem eles a imagem nao se guarda nem sai.
#: Desligada por omissao: a loja ainda nao tem como tirar uma fotografia depois de a publicar.
VARIAVEL_DA_FOTO = "KAMBA_FOTO_DO_PRODUTO"
#: KAM-389. Um produto com variantes pergunta a cor, o tamanho e o resto, um de cada vez, e compra-se a
#: combinacao: so `ligada` a liga, com a `VARIAVEL_DA_FICHA`. **Liga-se antes da `COM_VARIANTES`**, que e a
#: que deixa criar variantes no painel: sem ela o COM recusa a compra desses produtos.
VARIAVEL_DAS_VARIANTES = "KAMBA_VARIANTES"
#: KAM-397. O ponto de levantamento no carrinho, na confirmacao e na informacao da loja: so
#: `ligada` o liga, e so com as duas flags de que precisa. Desligada por omissao: **uma loja sem
#: ponto nenhum deixa de poder registar encomendas**, pelo que a loja configura-se antes, e os
#: textos esperam pela aprovacao do fundador.
VARIAVEL_DOS_PONTOS = "KAMBA_PONTOS_DE_LEVANTAMENTO"
#: KAM-400. O cliente escolhe o meio de pagamento ao confirmar, pode muda-lo enquanto nao pagou, e
#: o aviso de pago leva o pedido e o valor: so `ligada` o liga, com as mesmas flags do ponto.
#: Desligada por omissao: **uma loja sem forma de pagamento activa deixa de registar
#: encomendas**, e os textos esperam pela aprovacao do fundador.
VARIAVEL_DOS_MEIOS = "KAMBA_MEIOS_DE_PAGAMENTO"
#: KAM-395. O cliente escolhe levantar ou receber em casa, a zona e a morada: so `ligada` a liga, com
#: as mesmas flags do ponto. Desligada por omissao. **Liga-se depois da `COM_MORADA_DE_ENTREGA`**, no
#: `com` e no `worker-canal`: sem ela o COM nao diz o que a loja oferece, e fica o levantamento.
#: Em producao espera pelos textos aprovados e pelo parecer sobre os dados pessoais (KAM-104).
VARIAVEL_DA_ENTREGA = "KAMBA_ENTREGA_AO_DOMICILIO"

#: KAM-401. O dono confirma o dinheiro recebido pelo numero do pedido e o valor, e o cliente que
#: paga em numerario sabe ate quando: so `ligada` o liga, **com a mesma flag no `pay`**, que e
#: quem expira as cobrancas. Desligada por omissao.
VARIAVEL_DO_NUMERARIO = "KAMBA_NUMERARIO"
#: KAM-403. A loja recusa um pagamento ou recebe so uma parte, e o cliente sabe o que falta e como
#: tentar outra vez: so `ligada` o liga, **com a mesma flag no `pay`**, e so com a do numerario,
#: que e quem fecha os pedidos no prazo. Desligada por omissao.
VARIAVEL_DOS_INCOMPLETOS = "KAMBA_PAGAMENTOS_INCOMPLETOS"
#: KAM-553. Fora das 24 horas o aviso do pedido sai pela mensagem-modelo dele, se a conta da loja a tiver
#: aprovada: so `ligada` o liga. Desligada por omissao, e a parte da `KAMBA_TEMPLATES_DOS_AVISOS` do
#: `onboarding-lote`, que e quem as pede a Meta. Cada mensagem fora das 24 horas paga-se.
VARIAVEL_DOS_AVISOS_FORA_DA_JANELA = "KAMBA_AVISOS_FORA_DA_JANELA"
#: KAM-407. O aviso de pago leva o comprovativo da venda, e a consulta de um pedido pago volta a
#: mostra-lo: so `ligada` o liga. Desligada por omissao: os textos esperam pela aprovacao do
#: fundador, e a ressalva de que nao e factura, por parecer.
VARIAVEL_DO_COMPROVATIVO = "KAMBA_COMPROVATIVO_DA_VENDA"
#: KAM-402. O «Já paguei» nas instrucoes da transferencia, e o ficheiro que o cliente manda junto a
#: cobranca: so `ligada` o liga, e sempre tambem no `worker-canal-entrada`, no `onboarding-web` e no
#: `onboarding-lote`. Desligada por omissao: os textos esperam pelo fundador.
VARIAVEL_DO_COMPROVATIVO_DE_TRANSFERENCIA = "KAMBA_COMPROVATIVO_DE_TRANSFERENCIA"
#: KAM-398. O resumo final com as condicoes da loja, o «Alterar» e o «Refazer pedido»: so
#: `ligada` o liga, com as mesmas flags do ponto. **O COM sobe antes com a mesma**: sem ela o
#: prazo nao vem na proposta, e o resumo sai sem essa linha.
VARIAVEL_DA_REVISAO = "KAMBA_REVISAO_DA_ENCOMENDA"
#: KAM-416. O AGR guarda em que ponto ficou a venda no fim de cada turno: so `ligada` o liga.
#: Nao muda resposta nenhuma ao cliente. Desligada, a leitura fica com o que a conversa ja tinha.
VARIAVEL_DO_ESTADO_DA_VENDA = "KAMBA_ESTADO_DA_VENDA"
#: KAM-383. Uma saudacao recebe o pedido por pagar ou o carrinho que ficou a meio, e senao o menu das
#: cinco opcoes: so `ligada` o liga, com a `VARIAVEL_DO_TRADUTOR`. Desligada por omissao: os textos
#: esperam pela aprovacao do fundador. **Conta com a `VARIAVEL_DOS_INCOMPLETOS`**:
#: sem ela nao se sabe quem ja disse que pagou, e a retoma so oferece o carrinho.
VARIAVEL_DO_MENU_DE_ENTRADA = "KAMBA_MENU_DE_ENTRADA"

#: KAM-433. Acima do limiar das duas pessoas, a segunda confirma pelo WhatsApp: so `ligada` o
#: liga, **com a `COM_SEGUNDA_PESSOA` no `com`**, que recusa vender o que a loja nao consegue
#: confirmar. Desligada por omissao.
VARIAVEL_DA_SEGUNDA_PESSOA = "KAMBA_SEGUNDA_PESSOA"

#: KAM-390. Um produto esgotado so aparece na pesquisa quando os disponiveis nao
#: enchem a resposta, ou quando e o que casa melhor com a pergunta: so `ligada` a liga.
VARIAVEL_DOS_ESGOTADOS_NO_FIM = "KAMBA_ESGOTADOS_NO_FIM"

#: KAM-386. A marca, a categoria e as caracteristicas do pedido filtram a pesquisa: so `ligada` a
#: liga. O `idx` le a mesma variavel e escreve-as no indice: liga-se la antes.
VARIAVEL_DOS_FILTROS = "KAMBA_FILTROS_DA_PESQUISA"

#: KAM-387. Uma pesquisa sem resultados oferece as categorias da loja, um artigo esgotado as
#: alternativas, e a referencia de um artigo encontra-o: so `ligada` a liga, com a
#: `VARIAVEL_DO_TRADUTOR`, a da jornada e a `VARIAVEL_DOS_FILTROS`: sem os filtros, tocar numa categoria
#: nao acha nada.
VARIAVEL_DA_AJUDA = "KAMBA_AJUDA_NA_PESQUISA"


def ajuda_na_pesquisa_ligada() -> bool:
    ligada = os.environ.get(VARIAVEL_DA_AJUDA, "") == "ligada"
    return ligada and os.environ.get(VARIAVEL_DOS_FILTROS, "") == "ligada"


#: KAM-415. Quem diz para que serve o artigo, ou lhe chama outro nome, encontra os desse tipo, e um artigo
#: que so partilha uma palavra com a descricao deixa de sair como certo: so `ligada` a liga, com a
#: `VARIAVEL_DOS_FILTROS`, de quem usa a leitura do pedido e a regra de que um parecido nao vai ao carrinho.
VARIAVEL_DA_DESCRICAO = "KAMBA_PESQUISA_POR_DESCRICAO"


def pesquisa_por_descricao_ligada() -> bool:
    ligada = os.environ.get(VARIAVEL_DA_DESCRICAO, "") == "ligada"
    return ligada and os.environ.get(VARIAVEL_DOS_FILTROS, "") == "ligada"


#: KAM-587. O modelo le a frase com o ponto da conversa a frente, e uma frase vaga pergunta em vez de mudar o
#: carrinho ou de passar a conversa a um colega: so `ligada` a liga.
VARIAVEL_DO_ESTADO_DA_CONVERSA = "KAMBA_ESTADO_DA_CONVERSA"


#: KAM-612. Quanto demora cada passo de um turno, no registo: so `ligada` a liga. Sao umas vinte linhas por mensagem,
#: e por isso liga-se para medir e nao fica ligada em producao.
VARIAVEL_DOS_PASSOS = "KAMBA_PASSOS_DO_TURNO"


def escritor_dos_passos(log: Logger) -> Callable[[TurnoMedido], None] | None:
    if os.environ.get(VARIAVEL_DOS_PASSOS, "") != "ligada":
        return None

    def escrever(turno: TurnoMedido) -> None:
        # O `turn_id` e o `wamid`, que leva o numero do cliente dentro: vai o resumo, como nas outras linhas dele.
        turn_id = id_opaco(turno.turn_id)
        for campos in linhas_do_registo(turno):
            log.info(turn_id=turn_id, **campos)

    return escrever


#: KAM-413. Quem junta um artigo ao carrinho ve ate tres produtos da mesma loja, uma vez por carrinho: so
#: `ligada` a liga, com a jornada, a `VARIAVEL_DO_TRADUTOR`, a do carrinho de varias linhas e a
#: `VARIAVEL_DOS_FILTROS`, que escreve a categoria no indice. A loja desliga-as na definicao
#: `carrinho.sugerir`, que o painel mostra com a mesma variavel.
VARIAVEL_DAS_SUGESTOES = "KAMBA_SUGESTOES"


def sugestoes_ligadas() -> bool:
    ligada = os.environ.get(VARIAVEL_DAS_SUGESTOES, "") == "ligada"
    return ligada and os.environ.get(VARIAVEL_DOS_FILTROS, "") == "ligada"


#: KAM-385. O codigo de barras encontra o artigo, e a referencia tambem sem os hifenes: so `ligada` a
#: liga, e so com a ajuda na pesquisa, que e quem le a referencia. A base tem de levar a `0149`.
VARIAVEL_DO_CODIGO_DO_ARTIGO = "KAMBA_CODIGO_DO_ARTIGO"


def codigo_do_artigo_ligado() -> bool:
    return ajuda_na_pesquisa_ligada() and os.environ.get(VARIAVEL_DO_CODIGO_DO_ARTIGO, "") == "ligada"


#: KAM-440. A encomenda que ficou sem resposta confirma-se no COM antes de ir a uma pessoa: so `ligada`
#: a liga. O COM tem de levar a `/internal/order-by-intent`, e a base a `0152`.
VARIAVEL_DA_ENCOMENDA_INCERTA = "KAMBA_ENCOMENDA_INCERTA"

#: KAM-361. A referencia de pagamento espera pelo pedido registado, e o registo de
#: uma cobranca manual anuncia as instrucoes: so `ligada` a liga.
VARIAVEL_DO_PAGAMENTO_DEPOIS_DO_REGISTO = "KAMBA_PAGAMENTO_DEPOIS_DO_REGISTO"

#: Emenda ao KAM-318 (o «paguei» de 2026-12-16 em `staging`): o «paguei» escolhe
#: a unica cobranca `emitida`, e a referencia depois de um «qual pedido?»
#: declara-o. So `ligada` a liga.
VARIAVEL_DO_PAGUEI_ESCOLHE_O_PEDIDO = "KAMBA_PAGUEI_ESCOLHE_O_PEDIDO"

#: KAM-368 (via b do fundador, 2026-12-20): os avisos de pagamento que a janela
#: fechada do dono reteve saem quando ele volta a escrever. So `ligada` a liga.
VARIAVEL_DO_AVISO_QUANDO_VOLTA = "KAMBA_AVISO_AO_DONO_QUANDO_VOLTA"

#: KAM-434: a encomenda nova, o pagamento e o stock baixo ditos ao dono. So «ligada» a liga.
VARIAVEL_DOS_AVISOS_AO_DONO = "KAMBA_AVISOS_AO_DONO"

#: KAM-359. A flag dos dois classificadores LLM do Vendedor: so `ligada` os liga.
VARIAVEL_DOS_CLASSIFICADORES = "KAMBA_CLASSIFICADORES_DO_VENDEDOR"


def classificadores_ligados(valor: str) -> bool:
    """Se a flag liga os classificadores (KAM-359): so `ligada` os liga.

    Em todos os ambientes: o fundador decidiu o *alias* e o custo a 2026-12-16
    (D1 e D2 do bloco do KAM-359), e a recusa em `prod` do achado A3 saiu.
    """
    return valor == "ligada"


def portas_por_ligar(verticais: Any, por_vertical: Mapping[str, Mapping[str, Any]]) -> tuple[str, ...]:
    """As portas que o arranque diz por ligar (KAM-186), por vertical (KAM-359).

    Sem classificadores em vertical nenhuma, as linhas de sempre. Com eles numa,
    as outras dizem-se pelo nome (`classificador:servicos`): o Servicos e o Dono
    continuam sem modelo, e calar isso era a omissao que o KAM-186 proibe.
    """
    ids = sorted(verticais)
    linhas: list[str] = []
    for porta in ("classificador", "classificador_de_guarda"):
        faltam = [v for v in ids if porta not in por_vertical.get(v, {})]
        linhas += [porta] if len(faltam) == len(ids) else [f"{porta}:{v}" for v in faltam]
    return (*linhas, "stt")


def classificadores_do_vendedor(cliente_de_llm: Any, ligados: bool, artigos: Any = None) -> dict[str, Any]:
    """As portas `classificador` e `classificador_de_guarda` do Vendedor (KAM-359).

    Vazio com a flag desligada: as duas ficam por ligar e decidem as regras.

    `artigos` diz de que artigos da loja o cliente fala, para nao se esconderem (KAM-604).
    """
    if not ligados:
        return {}
    return {
        "classificador": ClassificadorDeIntencao(
            cliente_de_llm, artigos=artigos, versao_do_grafo=VERSAO_DO_VENDEDOR
        ),
        "classificador_de_guarda": ClassificadorDeGuarda(
            cliente_de_llm, artigos=artigos, versao_do_grafo=VERSAO_DO_VENDEDOR
        ),
    }


def portas_do_tradutor(
    cliente_de_llm: Any, log: Any, *, ligado: bool, classificadores: bool, artigos: Any = None
) -> dict[str, Any]:
    """As portas do tradutor de escolhas (KAM-458). Vazio com a flag desligada.

    O desempate pelo modelo so com a flag dos classificadores tambem ligada: sem ela, decidem as
    regras, como no resto do Vendedor.
    """
    if not ligado:
        return {}
    return {
        "tradutor": True,
        "opcoes_abertas": leitor_de_opcoes(
            ligar_para_leitura,
            prazo_s=TTL_DO_CARRINHO_S,
            aviso=lambda: log.warn(outcome="escolhas", error_code="opcoes_por_ler"),
        ),
        # A contagem por loja: o `tenant_id` nao cabe numa etiqueta de metrica.
        "registar_escolha": lambda tenant_id, oque: log.info(
            tenant_id=tenant_id, outcome="escolha", error_code=oque
        ),
        **(
            {
                "classificador_de_escolha": ClassificadorDeEscolha(
                    cliente_de_llm, artigos=artigos, versao_do_grafo=VERSAO_DO_VENDEDOR
                )
            }
            if classificadores
            else {}
        ),
    }


def portas_da_entrada(log: Any, *, ligada: bool) -> dict[str, Any]:
    """As portas do menu de entrada e da retoma (KAM-383). Vazio com a flag desligada."""
    if not ligada:
        return {}

    return {
        "menu_de_entrada": True,
        "registar_entrada": lambda tenant_id, oque: log.info(
            tenant_id=tenant_id, outcome="entrada", error_code=oque
        ),
    }


def _ambiente(ambiente: dict[str, str] | None = None) -> str:
    valor = (ambiente if ambiente is not None else os.environ).get(
        VARIAVEL_DE_AMBIENTE, "dev"
    )
    if valor not in AMBIENTES:
        raise ValueError(f"{VARIAVEL_DE_AMBIENTE} fora de {AMBIENTES}")
    return valor


def _fechar_as_tomadas(
    trancas: Any,
    checkpointer: Any,
    tools: Any = None,
    retomador: Any = None,
    conversas_de_eventos: Any = None,
) -> Callable[[], Awaitable[None]]:
    """O que o `lifespan` corre no `SIGTERM`: fecha-as, pela ordem.

    O checkpointer depois das trancas: um turno a meio larga a tranca e **ja
    gravou** o que tinha a gravar, pelo que fechar a gravacao primeiro era
    tirar a tomada a quem ainda pode precisar dela.

    **Devolve uma corrotina, e isso nao e detalhe.** O `create_app` declara
    `ao_encerrar: Callable[[], Awaitable[None]]` e faz `await ao_encerrar()`, e
    o `TrancaDeConversas.fechar` e `async def`. A primeira versao desta funcao
    devolvia uma funcao sincrona que chamava o `fechar()` sem `await`: o
    `lifespan` emitia `lifespan.shutdown.failed`, a corrotina ficava por
    esperar, e a ligacao da tranca **nao fechava** — que e exactamente o modo
    de falha que esta funcao existe para evitar. Achado da revisao adversarial,
    e o `TestEncerramento` de `test_arranque.py` passou a liga-lo ao
    `create_app` real.
    """

    async def fechar() -> None:
        await trancas.fechar()
        # As tomadas da ToolLayer **antes** do checkpointer e depois das
        # trancas, pela mesma razao da ordem que ja estava: um turno a meio
        # larga a tranca, acaba as invocacoes que tinha em curso, e so depois
        # grava. A primeira versao do KAM-028 nao as fechava — eram as unicas
        # tomadas do processo que ficavam ao servidor para limpar. Apanhado pela
        # revisao adversarial.
        if tools is not None:
            await tools.fechar()
        # A tomada da retoma (KAM-034) fecha aqui e nao antes das trancas: uma
        # retoma a meio ainda tem de poder compensar o CAS se o grafo levantar,
        # e fechar-lhe a ligacao primeiro era deixar a passagem em `resumed` com
        # o grafo interrompido — o residuo que o `ReversaoFalhadaError` nomeia.
        if retomador is not None:
            await retomador.fechar()
        # A tomada da leitura de conversas do consumidor (KAM-038). As outras
        # duas que ele usa — a do consumo e a da DLQ — abrem e fecham por
        # entrega, pela razao escrita no `ligacao.py`; esta fica, como a da
        # leitura da palavra, e por isso e a unica que precisa de ser fechada
        # aqui. Sem isto, era a unica tomada do processo que ficava ao servidor
        # para limpar.
        if conversas_de_eventos is not None:
            await conversas_de_eventos.fechar()
        # **O gateway de LLM nao tem tomada para fechar**, e isso e o desenho
        # que a revisao adversarial obrigou: ele abre uma ligacao por chamada e
        # fecha-a no `finally`, porque o `tenant_guard.tx` e exclusivo por
        # ligacao e os turnos correm em paralelo. Uma tomada por processo perdia
        # a linha de `dat.llm_call_log` da segunda chamada concorrente.
        checkpointer.fechar()

    return fechar


def main() -> int:
    # O *logger* primeiro, e as guardas do ADR-002 **imediatamente** depois.
    #
    # A primeira versao fazia o contrario, com um `print` para o caso de a
    # guarda morder, e a razao escrita era que «uma guarda que so corresse
    # depois de haver registo era uma guarda que depende de o registo
    # arrancar». O *gate* 2 recusou o `print` (`log_policy lint`,
    # `print_directo`) e tinha razao em dois sentidos: o `instalar` nao le
    # configuracao nenhuma nem abre nada, e nao pode falhar por `langgraph_api`
    # estar importavel — logo a dependencia que a frase invocava nao existe —, e
    # uma recusa sem linha de registo e uma recusa que nao se audita. O que
    # importa e que as guardas correm **antes** de se ler uma variavel de
    # ambiente e antes de abrir uma porta, e isso mantem-se (ha um teste).
    log = instalar(SERVICE)
    try:
        egresso.exigir_biblioteca_mit()
        egresso.exigir_sbom_mit()
    except egresso.ModuloProibidoError as exc:
        # O nome do modulo e constante deste codigo e cabe em `error_code`; a
        # mensagem nao tem conteudo de ninguem.
        log.excepcao(exc, "biblioteca_proibida")
        return SAIDA_GUARDA_ADR002
    telemetria = egresso.desligar_telemetria()

    if telemetria:
        # So o **nome** da variavel, nunca o valor que lá estava: um
        # `LANGSMITH_TRACING` pode trazer uma chave colada por engano. O campo
        # `error_code` e o que a *allowlist* do `docs/tecnica/08` §7.3 tem para
        # um identificador deste tipo.
        for variavel in sorted(telemetria):
            log.info(outcome="telemetria_desligada", error_code=variavel.lower())

    try:
        listen_host, listen_port = host(), port(DEFAULT_PORT)
        tectos = Tectos.do_ambiente()
        ambiente = _ambiente()
    except ValueError as exc:
        # So o codigo e a classe. A mensagem de `port()` repete o valor de
        # `PORT`, e um valor de ambiente errado pode ser qualquer coisa.
        log.excepcao(exc, "arranque_invalido")
        return 2

    # **A excepcao do ambiente de validacao (KAM-274, ADR-L013 (h)).** Le-se aqui,
    # antes de abrir o que quer que seja: em `prod`, a opcao ou a marca presentes,
    # com qualquer valor, recusam o arranque, e o codigo nomeia a variavel.
    try:
        excepcao_de_validacao = ler_excepcao(ambiente, os.environ)
    except ValidacaoRecusada as exc:
        log.excepcao(exc, exc.codigo)
        return 2

    # **O ficheiro dos ambientes sinteticos do go-live (KAM-069 criterio 8, KAM-366).**
    # Em `prod` declara-lo recusa o arranque; fora dele le-se ja, para que um
    # ficheiro ilegivel falhe o deploy e nao a primeira activacao.
    try:
        exigir_ambiente(ambiente, os.environ)
        if ConfiguracaoSintetica.ler(os.environ) is not None:
            log.info(outcome="golive_sintetico_carregado")
    except ConfiguracaoDeProdInvalida as exc:
        log.excepcao(exc, f"{VARIAVEL_SINTETICOS.lower()}_em_prod")
        return 2
    except ConfiguracaoSinteticaInvalida as exc:
        log.excepcao(exc, f"{VARIAVEL_SINTETICOS.lower()}_invalida")
        return 2

    # **O registo das verticais valida-se aqui, e invalido falha o deploy**
    # (KAM-027, criterio 1; `docs/tecnica/02` §5.2). E a primeira coisa depois
    # da configuracao porque e a mais barata — le ficheiros do disco, nao abre
    # tomada nenhuma — e porque nao ha nada a ganhar em descobrir um
    # `registry/vendedor.yaml` errado **depois** de abrir tres ligacoes.
    #
    # Os caminhos sao relativos ao directorio de trabalho, que no contentor e
    # `/app`: e por isso que o `Dockerfile` passou a ter um `COPY registry`.
    #
    # A raiz contra a qual se resolve um *dataset* golden e a **pasta acima do
    # registo**, e nao o directorio de trabalho: assim um `KAMBA_REGISTRY_DIR`
    # absoluto move as duas coisas juntas. Duas raizes independentes eram um
    # registo lido de um sitio e um golden procurado noutro.
    #
    # **O catalogo da ToolLayer entra aqui, e e isso que fecha a validacao (1)**
    # (KAM-028). O `registry/gates.yaml` ja nao tem a linha `tools: { modo:
    # aviso }`: a validacao corre em `bloqueio`, confronta as onze tools que as
    # duas verticais declaram contra este catalogo, e recusa o arranque se
    # alguma nao existir ou se alguma expuser `tenant_id`, `merchant_id`,
    # `seller` ou `account` no esquema que o modelo ve.
    #
    # E a **mesma** instancia que a camada usa, mais abaixo. Duas instancias
    # eram duas listas de tools a poder divergir, com a validacao a conferir uma
    # e o `invoke` a executar a outra.
    pasta = registo.directorio_do_registo()
    # KAM-127: os modulos de entrada abatidos (`registry/modulos_entrada.yaml`,
    # `activo: false`). Leem-se aqui, antes do catalogo, porque a oferta da foto
    # se monta com ele; a ToolLayer recebe-os mais abaixo. Um interruptor
    # ilegivel e o mesmo codigo de saida de um registo invalido.
    try:
        desligados = registo.modulos_desligados(pasta)
    except (registo.RegistoInvalidoError, registo.FicheiroIlegivelError) as exc:
        log.excepcao(exc, "registo_invalido")
        return SAIDA_REGISTO_INVALIDO
    # A credencial do COM e lida do cofre mais abaixo e liga-se a este objecto
    # quando o for: ver a `CredencialDoCom`.
    credencial_do_com = CredencialDoCom()
    # KAM-231. O STO, a visao e a porta de destinos da foto ligam-se depois do
    # cofre e do gateway: ver a `EntradaDaFoto`.
    entrada_da_foto = EntradaDaFoto()
    # O `search_catalog` liga-se **sempre** (KAM-061): o indice vive na base da
    # plataforma, a que o AGR ja tem tomada, e nao depende de variavel nenhuma.
    # O vector da pergunta (KAM-063) liga-se mais abaixo, com o cliente do
    # gateway; ate la, e sem modelo escolhido, a pesquisa e lexical.
    ligacao_vectorial = LigacaoVectorial()
    cliente_do_com = _cliente_do_com(log, credencial_do_com)
    paguei_escolhe_o_pedido = os.environ.get(VARIAVEL_DO_PAGUEI_ESCOLHE_O_PEDIDO, "") == "ligada"
    aviso_quando_volta = os.environ.get(VARIAVEL_DO_AVISO_QUANDO_VOLTA, "") == "ligada"

    # KAM-397: so com o carrinho de varias linhas e o tradutor, que exige a jornada.
    carrinho_com_escolhas = (
        os.environ.get(VARIAVEL_DAS_VARIAS_LINHAS, "") == "ligada"
        and os.environ.get(VARIAVEL_DO_TRADUTOR, "") == "ligada"
        and os.environ.get(VARIAVEL_DA_JORNADA, "") == "ligada"
    )
    pontos = carrinho_com_escolhas and os.environ.get(VARIAVEL_DOS_PONTOS, "") == "ligada"
    meios = carrinho_com_escolhas and os.environ.get(VARIAVEL_DOS_MEIOS, "") == "ligada"
    numerario = os.environ.get(VARIAVEL_DO_NUMERARIO, "") == "ligada"
    incompletos = numerario and os.environ.get(VARIAVEL_DOS_INCOMPLETOS, "") == "ligada"
    comprovativo = os.environ.get(VARIAVEL_DO_COMPROVATIVO, "") == "ligada"
    de_transferencia = os.environ.get(VARIAVEL_DO_COMPROVATIVO_DE_TRANSFERENCIA, "") == "ligada"
    revisao = carrinho_com_escolhas and os.environ.get(VARIAVEL_DA_REVISAO, "") == "ligada"

    def aviso_ao_dono(motivo: str) -> None:
        # KAM-368, criterio 1: so o motivo, sem telefone nem texto.
        log.warn(outcome="aviso_ao_dono", error_code=motivo)
    portas_do_catalogo = _portas_do_catalogo(
        credencial_do_com,
        entrada_da_foto,
        ambiente,
        desligados,
        lambda tenant_id, erro: log.warn(tenant_id=tenant_id, outcome="foto_do_produto_falhou", error_code=erro),
    )
    catalogo = catalogo_do_piloto(
        {
            **_executores_do_comercio(cliente_do_com),
            **executores_do_idx(
                ligacao_vectorial,
                esgotados_no_fim=os.environ.get(VARIAVEL_DOS_ESGOTADOS_NO_FIM, "") == "ligada",
                com_filtros=os.environ.get(VARIAVEL_DOS_FILTROS, "") == "ligada",
                com_referencia=ajuda_na_pesquisa_ligada(),
                com_codigo=codigo_do_artigo_ligado(),
                por_descricao=pesquisa_por_descricao_ligada(),
                descricao_sem_tempo=lambda: log.warn(outcome="pesquisa_por_descricao", error_code="sem_tempo"),
                # KAM-412: o que se procurou, sem o texto do cliente.
                contar_procura=(
                    (lambda erro: log.warn(outcome="procura_do_dia", error_code=codigo_com_classe("contagem_perdida", erro)))
                    if os.environ.get(VARIAVEL_DOS_INDICADORES, "") == "ligada"
                    else None
                ),
            ),
            # KAM-397. A `get_store_info` que tambem le os pontos de levantamento.
            **({"get_store_info": executar_com_pontos} if pontos else {}),
            # KAM-220. As duas do Orcamento expresso escrevem na nossa base, como
            # a `get_store_info` le dela: ligam-se sempre.
            # KAM-228: a porta do `screen` das condicoes, pelo mesmo cliente.
            **orcamento_tools.executores(cliente_do_com=cliente_do_com, aviso=aviso_ao_dono),
            # KAM-318. O «paguei» do pagamento manual escreve na nossa base (a
            # `manual_declarar` da `0032`, a `owner_actions` e o aviso ao dono):
            # liga-se sempre, como o orcamento.
            **pagamento_manual.executores(
                escolher_por_declarar=paguei_escolhe_o_pedido,
                com_prazo=numerario,
                incompletos=incompletos,
                comprovativo=de_transferencia,
                aviso=aviso_ao_dono,
            ),
            # KAM-119. As quatro do catalogo do dono: ver o `_portas_do_catalogo`.
            **catalogo_tools.executores(portas_do_catalogo),
            # KAM-121. As quatro do social: ver o `_executores_do_social`.
            **_executores_do_social(credencial_do_com),
        }
    )
    # **A validacao (3) corre a serio desde o KAM-186**: o `construir_grafo`
    # compila o alvo `graph` de cada `registry/<id>.yaml` e confere os seis nos
    # obrigatorios, e as duas linhas `grafo: { modo: aviso }` sairam do
    # `registry/gates.yaml`. Um alvo que nao importa e codigo de saida 5.
    ambiente_do_registo = registo.AmbienteDoRegisto.do_repositorio(
        pasta.parent, catalogo=catalogo, construir_grafo=para_validar
    )
    # **O `AgentRegistry` e o que resolve cada turno** (KAM-027, criterio 6):
    # vertical por contexto e entitlement activo. O leitor de entitlements e o
    # do KAM-038, uma ligacao por leitura em `tenant_guard.tx`, e nao abre nada
    # aqui — a primeira leitura e a do primeiro turno.
    agentes = registo.AgentRegistry(
        evt.LeitorDeEntitlements(ligar_para_eventos).ler, metricas=METRICAS
    )
    try:
        adiadas = agentes.load_all(ambiente_do_registo, pasta)
    except (registo.RegistoInvalidoError, registo.FicheiroIlegivelError) as exc:
        log.excepcao(exc, "registo_invalido")
        return SAIDA_REGISTO_INVALIDO
    verticais = dict(agentes.verticais)

    # **Um consumidor por cada `subscriptions`, e o arranque reprova se faltar
    # um** (KAM-038, criterio 1). Duas verificacoes e nao uma, porque nao sao a
    # mesma pergunta: a primeira e a validacao (4) do §5.2 — **a do KAM-027**,
    # partilhada e nao copiada — e prova que o par `{tipo, versao}` tem contrato
    # publicado; a segunda prova que ha **codigo** para ele. Uma subscricao com
    # contrato e sem *handler* era um consumidor registado a marcar o evento
    # como consumido e a nao notificar ninguem.
    #
    # Corre aqui, ao lado do registo, porque e da mesma natureza — le ficheiros
    # e nao abre tomada nenhuma — e porque nao ha nada a ganhar em descobrir uma
    # subscricao sem consumidor **depois** de abrir sete ligacoes.
    try:
        subscricoes = evt.consumidores(verticais, ambiente_do_registo)
        evt.exigir_handlers(subscricoes)
    except (evt.SubscricoesInvalidasError, evt.SemHandlerError) as exc:
        log.excepcao(exc, "subscricoes_invalidas")
        return SAIDA_SEM_CONSUMIDORES
    log.info(
        outcome="consumidores_de_eventos",
        error_code=f"consumidores_{len(evt.nomes_dos_consumidores(subscricoes))}"
        f"_subscricoes_{len(subscricoes)}",
    )

    # As validacoes em modo `aviso` — hoje so a do golden, que espera pelo
    # KAM-040 (`registry/gates.yaml`). A do KAM-028 saiu com o catalogo, e as do
    # grafo sairam com o KAM-186. Um `aviso` que nao aparece no
    # registo de arranque e uma validacao adiada em silencio, que e o que o
    # critero 8 existe para fechar.
    #
    # Uma linha por par (validacao, credor) e nao por vertical: o `error_code`
    # e a `Adiada.codigo()`, que e o identificador que a *allowlist* de
    # `docs/tecnica/08` §7.3 aceita. A prosa do problema **nao** cabe ali — foi
    # a primeira versao disto e a *allowlist* deixava-a cair em silencio.
    for codigo in sorted({adiada.codigo() for adiada in adiadas}):
        log.warn(outcome="registo_validacao_adiada", error_code=codigo)

    try:
        segredos = Secrets.arrancar(
            servico=SERVICE,
            provider=EnvSecretProvider(ambiente),
            # KAM-231 (P4, opcao A): os do STO, onde o inventario os declara
            # obrigatorios (`staging` e `prod`).
            obrigatorios=[SEGREDO_DA_API, SEGREDO_DO_COM]
            + ([] if ambiente == "dev" else list(SEGREDOS_DO_STO))
            # KAM-246 (Q3 = A): a chave da ligacao de descarga do painel, onde o
            # inventario a declara obrigatoria (`staging` e `prod`).
            + ([] if ambiente == "dev" else [painel_social.SEGREDO_DA_LIGACAO]),
        )
        if pagamento_no_painel.ligado() or assistente_no_painel_ligado():
            # KAM-507 e KAM-526: sem a credencial, o painel respondia 401 ao dono, em silencio.
            segredos.get(SEGREDO_DO_PAINEL)  # kamba:secrets-inventory dinamico a constante SEGREDO_DO_PAINEL do api_interna.py e o dono do nome em codigo
    except Exception as exc:  # noqa: BLE001 — qualquer falha de cofre aborta
        log.excepcao(exc, "cofre_indisponivel")
        return 2
    # A partir daqui os executores do COM tem credencial. Antes disto nenhum
    # corre: nenhum turno chega antes de o `uvicorn` escutar.
    credencial_do_com.ligar(lambda: segredos.get(SEGREDO_DO_COM))  # kamba:secrets-inventory dinamico a constante SEGREDO_DO_COM do tls/com.py e a dona do nome; alcanca com_internal_token

    # **Sem checkpointer durável o AGR nao arranca** (KAM-026, criterio 3; o
    # `docs/tecnica/02` §11 regra 6 di-lo por extenso: «sem checkpointer
    # duravel o `interrupt()` perde-se»). A guarda e abrir a ligacao **aqui**,
    # no arranque, e nao a primeira vez que um turno precisar dela: um processo
    # que aceita pedidos e so depois descobre que nao consegue gravar estado
    # perde o primeiro handoff de cada reinicio, e perde-o em silencio.
    #
    # Abrir a ligacao prova as duas metades que importam — a palavra-passe do
    # `kamba_agr` existe, e o servidor responde. Nao prova que o esquema `lg`
    # esta na revisao certa: isso e do `gate` 8, e por-lo aqui era o servico a
    # correr migracoes, que a `0020` recusa pelo nome.
    try:
        checkpointer = CheckpointerDoAgr(
            ligar_para_checkpoint(),
            # KAM-429: a do arranque nao e a unica. Sem isto, um reinicio do
            # PostgreSQL deixava esta replica sem estado ate alguem a reiniciar.
            abrir_ligacao=ligar_para_checkpoint,
            vias=VIAS,
            metricas=METRICAS,
        )
    except Exception as exc:  # noqa: BLE001 — qualquer falha aborta o arranque
        log.excepcao(exc, "checkpointer_indisponivel")
        return SAIDA_SEM_CHECKPOINTER

    # **Sem auditoria de tools o AGR nao arranca** (KAM-028, critero 5). A
    # guarda e a mesma ideia da do checkpointer, pela mesma razao: o passo 7 do
    # `docs/tecnica/02` §6.1 corre **depois** da chamada ao backend, pelo que um
    # privilegio em falta so se descobre com um efeito de `money` ja feito e sem
    # registo. Confirma-se no arranque e **nao se escreve nada** — a tabela e
    # *append-only* e uma linha de ensaio ficava la a contar como invocacao numa
    # tabela cuja cobertura e critero de aceitacao.
    try:
        ligacao_das_tools = ligar_para_tools()
        tls_auditoria.confirmar(ligacao_das_tools)
        ligacao_das_tools.close()
    except Exception as exc:  # noqa: BLE001 — qualquer falha aborta o arranque
        log.excepcao(exc, "auditoria_de_tools_indisponivel")
        return SAIDA_SEM_AUDITORIA

    # A camada constroi-se **aqui** e nao no grafo, por duas razoes.
    #
    # Os tectos do §6.5 e os numeros do disjuntor lem-se do ambiente ao
    # construir, e levantam num valor que nao serve: construida no arranque, um
    # `KAMBA_TLS_TIMEOUT_READ_MS=dois` e codigo de saida `2` ao subir, e nao uma
    # excepcao a meio da primeira conversa. E o disjuntor conta falhas
    # **consecutivas por backend**, que e estado do processo: uma instancia por
    # grafo construido dava a cada vertical um contador proprio, e dois
    # contadores a metade do caminho nunca abrem.
    #
    # A tomada abre-se a primeira invocacao e nao agora: a do arranque fechou-se
    # acima, e uma ligacao guardada daqui ate ao primeiro turno e uma ligacao
    # que o servidor pode ter fechado entretanto.
    #
    # **Quem a invoca e o grafo, que e o KAM-031 e o KAM-035**: e esta instancia
    # que o `build_graph(deps)` do §5.2 recebe, ligada mais abaixo (KAM-186) —
    # a mesma nas duas verticais, pela razao do disjuntor escrita acima.
    # KAM-127: os modulos de entrada abatidos (lidos acima, com a `pasta`)
    # recusam-se no passo 2, a todos os tenants.
    tools = ToolLayer(
        catalogo,
        abrir_ligacao=ligar_para_tools,
        metricas=METRICAS,
        modulos_desligados=desligados,
    )
    # **O `error_code` tem forma, e esta linha nao a tinha.** A *allowlist* do
    # `docs/tecnica/08` §7.3 aceita uma sequencia de palavras com ate tres
    # digitos no fim de cada uma (`http_404`, `sha256`), e
    # `ligadas_1_de_11_read_2000ms` nao casa — o `2000ms` e digitos seguidos de
    # letras. Em modo normal a linha saia **sem** `error_code` e contava
    # `log_field_rejected_total`; com `KAMBA_LOG_ESTRITO=1` levantava
    # `CampoRejeitado` e o `main()` abortava. Apanhado pela revisao adversarial.
    #
    # Os tectos nao vao nesta linha: quem os quer le-os do ambiente, e o que
    # aqui importa e quantas tools respondem.
    log.info(
        outcome="toollayer_pronta",
        error_code=f"ligadas_{len(catalogo.ligadas())}_de_{len(catalogo.nomes())}",
    )

    # **Sem gateway de LLM utilizavel o AGR nao arranca** (KAM-030). Tres
    # verificacoes, pela ordem em que custam: os dois ficheiros de `llm/`, que
    # nao tocam na rede; e depois a ligacao que escreve `dat.llm_call_log`.
    #
    # A ligacao fica **aberta** e e a do cliente: ao contrario da guarda da
    # `tool_audit`, que abre, confirma e fecha, aqui a tomada e a mesma que vai
    # escrever — a camada de tools abre a sua a cada invocacao e esta e uma por
    # processo, fechada no `ao_encerrar`.
    pasta_do_llm = Path(os.environ.get(llm_aliases.VARIAVEL_DA_PASTA, "llm"))
    try:
        aliases = llm_aliases.ler(pasta_do_llm)
        precos = llm_precos.carregar(pasta_do_llm)
    except (llm_aliases.AliasesIndisponiveis, llm_precos.PrecoInvalido) as exc:
        log.excepcao(exc, "llm_configuracao_invalida")
        return SAIDA_SEM_GATEWAY_LLM
    try:
        llm_precos.sem_expirados(
            precos,
            # Os pares `(fornecedor, modelo)` que os aliases nomeiam. Hoje
            # nenhum tem linha de preco (o modelo e `por_decidir`), pelo que
            # isto nao recusa nada — e e o que se quer: a tabela e um catalogo
            # de candidatos e so o que se vai cobrar tem de estar valido.
            {
                (fornecedor, modelo)
                for alias in aliases.values()
                for fornecedor, modelo in zip(
                    alias.fornecedores, alias.modelos, strict=True
                )
            },
        )
    except llm_precos.PrecoInvalido as exc:
        log.excepcao(exc, "llm_tarifa_expirada")
        return SAIDA_SEM_GATEWAY_LLM
    # A guarda abre, confirma e **fecha**, como a da `tool_audit`: a ligacao de
    # execucao e uma **por chamada** (ver o `_escrever` do `cliente.py`), porque
    # o `tenant_guard.tx` e exclusivo por ligacao e o AGR corre turnos em
    # paralelo. Uma ligacao guardada daqui ate a primeira chamada era tambem uma
    # ligacao que o servidor pode ter fechado entretanto.
    try:
        ligacao_de_ensaio = ligar_para_llm()
        try:
            llm_registo.confirmar(ligacao_de_ensaio)
        finally:
            ligacao_de_ensaio.close()
    except Exception as exc:  # noqa: BLE001 — qualquer falha aborta o arranque
        log.excepcao(exc, "llm_call_log_indisponivel")
        return SAIDA_SEM_GATEWAY_LLM

    # **A porta real, sobre `platform.tenant_destinations` (KAM-069).** A
    # ligacao e a mesma do registo de chamadas — uma por chamada, aberta dentro
    # de `tenant_guard.tx` e fechada —, e a *cache* de 60 s da porta faz com que
    # so se abra quando a decisao nao esta la.
    #
    # O `confirmar` acima ja provou que esta ligacao responde; se nao
    # respondesse, o arranque tinha abortado com `SAIDA_SEM_GATEWAY_LLM`. Sem
    # ligacao a porta devolvida seria a `NegaTudoAteKam069`, que e a **mais**
    # restritiva — a ausencia de base nunca afrouxa o *gate*.
    destinos = llm_destinos.arrancar(ambiente, ligar_para_llm, excepcao_de_validacao)
    # **O aviso em `staging` nao e enfeite.** O criterio 8 do KAM-030 diz «so
    # dados sinteticos em `staging`», e nenhum codigo consegue verificar que os
    # dados sao sinteticos. Um aviso por arranque torna a condicao visivel; o
    # silencio lia-se como garantia.
    #
    # **Em `prod` o que se diz mudou com o KAM-069**, e e a diferenca que
    # importa: ja nao e «nega tudo», e «nega o que nao esta autorizado». Hoje
    # isso e tudo na pratica — o `ext:KAM-105` fechou com 0 de 14 destinos com
    # `apd_ref` —, mas por falta de autorizacao e nao por falta de barreira, e
    # as duas coisas resolvem-se de maneiras diferentes.
    if ambiente == llm_destinos.AMBIENTE_PROD:
        log.warn(outcome="llm_destinos", error_code="so_destino_autorizado")
    else:
        log.warn(outcome="llm_destinos", error_code="so_dados_sinteticos")
    if excepcao_de_validacao is not None:
        log.warn(outcome="llm_destinos", error_code="excepcao_de_validacao_ligada")
    # **As chaves virtuais leem-se do projecto Doppler delas (KAM-250)**, e nao
    # do ambiente: a do tenant tem a instancia no nome
    # (`litellm_virtual_key/<tenant_id>`) e nenhum compose a consegue declarar.
    # Decisao do fundador de 2026-11-24; o desenho e a falha fechada estao em
    # `llm/cofre_das_chaves.py`.
    ler_chave, motivo_das_chaves = leitor_das_chaves(ambiente, segredos, servico=SERVICE)
    ler_do_atendimento, motivo_do_atendimento = leitor_do_atendimento(
        ambiente,
        segredos,
        servico=SERVICE,
        ao_mudar=lambda codigo: log.warn(outcome="atendimento_ilegivel", error_code=codigo)
        if codigo
        else log.info(outcome="atendimento_legivel"),
    )
    log.info(outcome="segredos_do_atendimento", error_code=motivo_do_atendimento)
    log.info(outcome="llm_chaves", error_code=motivo_das_chaves)
    cliente_de_llm = ClienteDeLlm(
        aliases=aliases,
        tabela_de_precos=precos,
        porta_de_destinos=destinos,
        abrir_ligacao=ligar_para_llm,
        # A chave virtual do tenant vem do cofre, com a instancia no nome
        # (`litellm_virtual_key/<tenant_id>`, `ops/secrets-inventory.yaml`). Nao
        # e obrigatoria no arranque: ela existe por tenant e o arranque nao sabe
        # que tenants ha.
        chave_virtual=lambda tenant_id: ler_chave(
            f"{REF_CHAVE_VIRTUAL}/{tenant_id}"
        ),
        url_do_proxy=os.environ.get(VARIAVEL_DO_PROXY, PROXY_POR_OMISSAO),
        metricas=METRICAS,
    )
    # **O grafo recebe-o pelos dois classificadores do Vendedor** (KAM-359), so com
    # `KAMBA_CLASSIFICADORES_DO_VENDEDOR=ligada`: o `classificador` do §15.1 e o
    # `classificador_de_guarda` do KAM-033, com o disjuntor por *tenant* do
    # KAM-037 nos nos que os chamam. Desligada, ficam por ligar (a linha
    # `grafo_porta_por_ligar` mais abaixo) e decidem as regras. O *alias* e o
    # custo por turno sao decisoes do fundador (bloco do KAM-359).
    valor_da_flag = os.environ.get(VARIAVEL_DOS_CLASSIFICADORES, "")
    dados_do_cliente = (
        DadosDoCliente(
            cliente_do_com,
            abrir_ligacao=ligar_para_accoes,
            aviso=lambda motivo: log.warn(outcome="dados_do_cliente", error_code=motivo),
            com_copia=os.environ.get(VARIAVEL_DA_COPIA, "") == "ligada",
        )
        if cliente_do_com is not None
        and os.environ.get(VARIAVEL_DA_IDENTIFICACAO, "") == "ligada"
        else None
    )
    artigos = NomesDosArtigos(
        ligar_para_leitura, aviso=lambda: log.warn(outcome="artigos", error_code="artigos_por_ler")
    )
    portas_do_vendedor = classificadores_do_vendedor(
        cliente_de_llm, classificadores_ligados(valor_da_flag), artigos
    )
    log.info(
        outcome="llm_gateway_pronto",
        error_code=f"papeis_{len(cliente_de_llm.papeis())}",
    )
    # **O classificador de screening do GOV (KAM-195)**: o mesmo gateway — a
    # mesma porta de destinos, o mesmo registo e a mesma tabela de precos —,
    # com a chave da **plataforma** e nao a do tenant. A do tenant nasce no
    # `tenant.approved` e o screening corre antes dele. A chave nao e
    # obrigatoria no arranque: sem ela no cofre, o `chamar` falha, grava a linha
    # e o GOV le `condicional`.
    classificador_de_screening = llm_screening.ClassificadorDeScreening(
        ClienteDeLlm(
            aliases=aliases,
            tabela_de_precos=precos,
            porta_de_destinos=destinos,
            abrir_ligacao=ligar_para_llm,
            chave_virtual=lambda _tenant_id: ler_chave(  # kamba:secrets-inventory dinamico a constante REF_CHAVE_DO_SCREENING do llm/screening.py e o dono do nome em codigo
                llm_screening.REF_CHAVE_DO_SCREENING
            ),
            url_do_proxy=os.environ.get(VARIAVEL_DO_PROXY, PROXY_POR_OMISSAO),
            metricas=METRICAS,
        ),
        aliases[llm_screening.PAPEL],
    )
    # **O vector da pergunta (KAM-063)**, pela mesma porta de destinos que o
    # gateway. Sem modelo no `kamba-embed` fica por ligar e a pesquisa e lexical
    # — e diz-se no arranque, que o silencio lia-se como modo hibrido.
    vectorial = consulta_vectorial(cliente_de_llm, destinos)
    ligacao_vectorial.ligar(vectorial)

    # **A entrada da foto (KAM-231)**: o STO para a `FonteDoMed` e para a foto
    # limpa, a visao pelo `ClienteDeLlm.ver` e a mesma porta de destinos do
    # gateway. Decisao do fundador de 2026-11-21 (P4, opcao A): em `staging` e
    # `prod` sem o STO o AGR nao arranca; em `dev` a foto fica por ligar, e o
    # dono e avisado.
    config_do_sto = None
    try:
        config_do_sto = ler_config_do_sto(ambiente=ambiente)
        armazenamento = criar_storage_s3(config=config_do_sto, secrets=segredos)
    except Exception as exc:  # noqa: BLE001 — a falha de configuracao e o desfecho
        if ambiente != "dev":
            log.excepcao(exc, "sto_indisponivel")
            return 2
        armazenamento = None
    entrada_da_foto.ligar(
        storage=armazenamento,
        visao=VisaoPeloGateway(cliente_de_llm) if armazenamento is not None else None,
        destinos=destinos,
    )
    log.info(
        outcome="catalogo_foto",
        error_code="foto_ligada" if armazenamento is not None else "foto_por_ligar_sem_sto",
    )
    # **A pagina Social do painel (KAM-246)**: o AGR le os itens e o STO, e
    # assina e abre a ligacao de 24 h, pelo `onboarding-web` (Q2 = A). Sem o
    # STO, as duas rotas respondem 503 `painel_por_ligar` (so em `dev`: nos
    # outros ambientes o arranque ja recusou acima).
    # Os URLs que o navegador abre assinam-se com o endpoint publico do STO, e
    # **nunca** com o interno (decisao do fundador de 2026-11-23, A): sem ele, fora
    # de `dev`, as duas rotas respondem 503, e o arranque di-lo.
    assinador_do_painel = (
        painel_social.assinador_publico(
            armazenamento=armazenamento, config=config_do_sto, segredos=segredos, ambiente=ambiente
        )
        if armazenamento is not None and config_do_sto is not None
        else None
    )
    log.info(
        outcome="social_painel",
        error_code="assinador_publico_ligado"
        if assinador_do_painel is not None
        else "painel_por_ligar_sem_endpoint_publico",
    )
    painel_do_social = (
        painel_social.PainelDoSocial(
            itens=painel_social.itens_pela_base(ligar_para_mensagens),
            assinador=assinador_do_painel,
            chaves=painel_social.anel_da_ligacao(
                lambda: segredos.get_ring(painel_social.SEGREDO_DA_LIGACAO)  # kamba:secrets-inventory dinamico a constante SEGREDO_DA_LIGACAO do social/painel.py e o dono do nome em codigo
            ),
        )
        if armazenamento is not None
        else None
    )
    log.info(
        outcome="idx_embeddings",
        error_code="hibrido_ligado" if vectorial is not None else "so_lexical_sem_modelo",
    )

    # O *handoff* (KAM-034). Sao tres pecas:
    #
    # * o `ServicoDeHandoff` e a porta `hnd` que o `build_graph` recebe, e
    #   constroi-se com as outras portas do grafo, mais abaixo (KAM-186). O
    #   provedor HTTP do HND e o `ProvedorDoHnd` (KAM-329), com `KAMBA_HND_URL`;
    #   sem ela, a omissao e o `ProvedorPorLigar`, que **levanta**
    #   `HandoffIndisponivel` — a degradacao do `docs/tecnica/01` §11.5 e nao
    #   uma omissao silenciosa;
    # * o `Retomador` entra em `/internal/resume`;
    # * a varredura dos prazos nao se constroi aqui, porque **nao ha
    #   agendador** nesta fase (a mesma linha que o `retencao.py` do KAM-026
    #   escreveu): o corpo da varredura e o `Prazos.varrer`, o credor e o
    #   *scheduler* do EVT, e agendar sem agendador era escrever um que ninguem
    #   pediu.
    admissao = Admissao(tectos=tectos)
    trancas = TrancaDeConversas(ligar_para_tranca, antes_de_tomar=checkpointer.renovar)

    # **As portas do grafo** (KAM-186, criterio 5). Cada uma tinha uma omissao
    # nas `Dependencias` que **nao faz nada** — `SemPolitica`, `SemDegradacao`,
    # `hnd=None`, `_admite_sempre`, `checkpointer=None` —, e um arranque com a
    # porta esquecida e verde. Por isso estao todas aqui, num so dicionario que
    # a bateria le, e cada uma tem ensaio que fica vermelho com ela na omissao.
    #
    # A `PoliticaDeConcierge` le-se da base em **cada turno**, sem *cache*, e e
    # isso que faz desactiva-la ter efeito no turno seguinte (criterio 8 do
    # KAM-114); o leitor e o do KAM-038, que corre em `tenant_guard.tx` com o
    # *tenant* de quem chama e **falha fechado**. O `ServicoDeRascunho` vai com
    # ela, sempre: a politica sem servico e o `P3` do `ADR-L005`, e o
    # `compilar` recusa o par (criterio 8). Vai embrulhada na `PoliticaDoTurno`,
    # que a le **fora** da *event loop*, na resolucao do turno: o `send` e
    # `async` e a leitura e sincrona (ver `grafos.py`).
    # KAM-329: com `KAMBA_HND_URL`, o pedido de humano vai ao anfitriao do HND,
    # que abre a passagem e dispara `handoff_pedido` na maquina; sem ela, o
    # `ProvedorPorLigar` degrada, como antes. A pausa (handoff degradado, abuso)
    # vai ao mesmo anfitriao, como `pausa_do_assistente` (emenda 1.171).
    credencial_do_hnd = lambda: segredos.get(SEGREDO_DA_API)  # noqa: E731 kamba:secrets-inventory dinamico a constante SEGREDO_DA_API do api_interna.py e a dona do nome; alcanca agr_internal_token
    provedor_do_hnd = _provedor_do_hnd(credencial_do_hnd)
    modos_do_hnd = _modos_do_hnd(credencial_do_hnd)
    pagamento_depois_do_registo = (
        os.environ.get(VARIAVEL_DO_PAGAMENTO_DEPOIS_DO_REGISTO, "") == "ligada"
    )
    # A cobranca de uma encomenda: para o consumidor de eventos (KAM-284) e para o «Retomar
    # pagamento» do Vendedor (KAM-409).
    com_segunda_pessoa = os.environ.get(VARIAVEL_DA_SEGUNDA_PESSOA, "") == "ligada"
    encomendas_pelo_com = (
        None
        if cliente_do_com is None
        else EncomendaPeloCom(
            cliente_do_com,
            numerario_com_prazo=numerario,
            incompletos=incompletos,
            comprovativo=comprovativo,
            aviso=lambda motivo: log.warn(outcome="comprovativo", error_code=motivo),
        )
    )
    encomendas_incertas = (
        None
        if cliente_do_com is None
        else EncomendasIncertas(
            cliente_do_com,
            ligar_para_eventos,
            aviso=lambda motivo: log.info(outcome="encomenda_incerta", error_code=motivo),
        )
    )
    portas_do_grafo = {
        "tools": tools,
        # KAM-224: a resposta do turno grava-se na `agent_replies` e sai como
        # `agent.replied` pela `evt_emitir`, numa transaccao so. A
        # `SaidaPorLigar` deixou de ser a porta do processo (decisao 2 do
        # fundador de 2026-11-19, bloco do KAM-217).
        "saida": SaidaPorEvento(
            ligar_para_saida,
            # KAM-223: o canal da resposta e o da mensagem que o turno leu
            # (`painel` ou `whatsapp`), que o executor poe no `CANAL_DO_TURNO`.
            canal_de=canal_do_turno,
            aviso=lambda motivo: log.info(outcome="saida", error_code=motivo),
            paragem=paragem_ligada(os.environ),
        ),
        "hnd": ServicoDeHandoff(provedor_do_hnd, modos_do_hnd, metricas=METRICAS, log=log),
        "modos": modos_do_hnd,
        "metricas": METRICAS,
        "admitir": admitir,
        # KAM-235: o nome da loja na apresentacao, lido pela `PortaDeGrafos`
        # antes do turno (`nome_da_loja`, mais abaixo).
        "loja": loja_do_turno,
        "checkpointer": checkpointer,
        "concierge": PoliticaDoTurno(
            PoliticaDeConcierge(evt.LeitorDeEntitlements(ligar_para_eventos).ler)
        ),
        "rascunho": ServicoDeRascunho(
            abrir_ligacao=ligar_para_concierge,
            provedor=_rascunho_do_hnd(credencial_do_hnd),
            metricas=METRICAS,
        ),
        "degradacao": DetectorDeDegradacao(admissao=admissao, metricas=METRICAS),
        # KAM-211, criterio «Botao»: o no `confirm` do grafo do dono chama o
        # portao das accoes sensiveis, uma ligacao `kamba_app` por confirmacao,
        # com nome proprio porque escreve.
        "accoes_do_dono": PortaDeConfirmacao(ligar_para_accoes),
        # KAM-123: o envio da proposta de orcamento depois do botao, pela mesma
        # ligacao das accoes (escreve). KAM-221: a proposta sai pela resposta do
        # KAM-224 (`agent_replies` e `agent.replied`), numa ligacao da saida;
        # com a janela fechada ainda nada sai, ate a revisao do `template_nome`.
        # KAM-127: com o `orcamento` abatido no registo, a porta nao oferece o
        # botao, nao envia e nao liberta a janela.
        "orcamentos": PortaDeOrcamento(
            ligar_para_accoes,
            saida=NotificacaoPelaResposta(ligar_para_saida),
            desligado="orcamento" in desligados,
        ),
        # KAM-318: a confirmacao do pagamento manual pelo valor do dono, no no
        # `confirm` do grafo do dono, pela mesma ligacao das accoes (escreve: a
        # `manual_confirmar` e o fecho da `owner_actions`).
        "pagamentos_manuais": pagamento_manual.PortaDePagamentoManual(
            ligar_para_accoes,
            aviso=lambda motivo: log.warn(outcome="frase_do_registo", error_code=motivo),
            entrega_quando_volta=aviso_quando_volta,
            aviso_ao_dono=aviso_ao_dono,
            numerario=numerario,
            incompletos=incompletos,
        ),
        # O limiar do `retrieve` e o do pontuador que o `search_catalog` usa.
        # Ligado o indice real (KAM-061), e o `LIMIAR_DO_RRF` de `tls/idx.py`, e
        # nao o `LIMIAR_IDX` do duplo — que comparado com um RRF mandava toda a
        # pesquisa para o `unknown_reply`.
        "limiar_idx": LIMIAR_DO_RRF,
        # KAM-358: a saudacao, o ultimo artigo e o passo seguinte do Vendedor,
        # com textos propostos ao fundador. Desligada por omissao.
        "jornada": os.environ.get(VARIAVEL_DA_JORNADA, "") == "ligada",
        # KAM-356: a paginacao «ver mais», gate de latencia antes de ligar.
        "paginacao": os.environ.get(VARIAVEL_DA_PAGINACAO, "") == "ligada",
        "pontos": pontos,
        "meios": meios,
        "entrega": carrinho_com_escolhas and os.environ.get(VARIAVEL_DA_ENTREGA, "") == "ligada",
        "moradas": None if cliente_do_com is None else MoradasPeloCom(cliente_do_com),
        "revisao": revisao,
        "encomendas_expiradas": None
        if cliente_do_com is None
        else EncomendasExpiradas(cliente_do_com),
        # KAM-399. Sem flag deste lado: so se oferece cancelar o que o COM diz que se cancela.
        "cancelamentos": None if cliente_do_com is None else CancelamentosPeloCom(cliente_do_com),
        # KAM-432. Tambem sem flag: um pedido so espera pela loja se o COM lhe deu um prazo.
        "aprovacoes": None if cliente_do_com is None else AprovacoesPeloCom(cliente_do_com),
        "ultima_resposta": leitor_da_ultima_resposta(ligar_para_leitura, prazo_s=TTL_DO_CARRINHO_S),
        "meios_da_encomenda": None if cliente_do_com is None else MeiosPeloCom(cliente_do_com),
        "avisos_ao_dono": os.environ.get(VARIAVEL_DOS_AVISOS_AO_DONO, "") == "ligada",
        "varias_linhas": os.environ.get(VARIAVEL_DAS_VARIAS_LINHAS, "") == "ligada",
        "carrinhos_guardados": CarrinhosGuardados(
            cliente_do_com,
            aviso=lambda motivo: log.warn(outcome="carrinho_guardado", error_code=motivo),
        )
        if cliente_do_com is not None
        and os.environ.get(VARIAVEL_DO_CARRINHO_GUARDADO, "") == "ligada"
        else None,
        "incertas": encomendas_incertas
        if os.environ.get(VARIAVEL_DA_ENCOMENDA_INCERTA, "") == "ligada"
        else None,
        "dados_do_cliente": dados_do_cliente,
        **portas_do_tradutor(
            cliente_de_llm,
            log,
            ligado=os.environ.get(VARIAVEL_DO_TRADUTOR, "") == "ligada"
            and os.environ.get(VARIAVEL_DA_JORNADA, "") == "ligada",
            classificadores=classificadores_ligados(valor_da_flag),
            artigos=artigos,
        ),
        **portas_da_entrada(
            log, ligada=os.environ.get(VARIAVEL_DO_MENU_DE_ENTRADA, "") == "ligada"
        ),
        "ajuda_na_pesquisa": ajuda_na_pesquisa_ligada(),
        "pesquisa_por_descricao": pesquisa_por_descricao_ligada(),
        "estado_da_conversa": os.environ.get(VARIAVEL_DO_ESTADO_DA_CONVERSA, "") == "ligada",
        "sugestoes": sugestoes_ligadas(),
        "codigo_do_artigo": codigo_do_artigo_ligado(),
        # KAM-361: o texto do pedido registado de uma cobranca manual, proposto
        # ao fundador. Desligada por omissao.
        "pagamento_depois_do_registo": pagamento_depois_do_registo,
        # Emenda ao KAM-318: a mesma flag do executor do `declarar_pagamento`,
        # para o `order_status` declarar a referencia depois de um «qual pedido?».
        "paguei_escolhe_o_pedido": paguei_escolhe_o_pedido,
        # KAM-409 (a primeira tambem e do KAM-460: o «cancelar» diz que encomendas continuam). Sem COM ficam por ligar.
        "encomendas_abertas": None
        if cliente_do_com is None
        else EncomendasAbertas(cliente_do_com, incompletos=incompletos),
        "encomenda_a_pagar": encomendas_pelo_com,
        "fichas": FichasDoProduto(cliente_do_com)
        if cliente_do_com is not None and os.environ.get(VARIAVEL_DA_FICHA, "") == "ligada"
        else None,
        "fotos": FotosDoProduto(ligar_para_leitura) if os.environ.get(VARIAVEL_DA_FOTO, "") == "ligada" else None,
        "variantes": VariantesDoProduto(cliente_do_com)
        if cliente_do_com is not None and os.environ.get(VARIAVEL_DAS_VARIANTES, "") == "ligada"
        else None,
        "comprovativo": comprovativo,
        "comprovativo_de_transferencia": de_transferencia,
        "consulta_da_encomenda": os.environ.get(VARIAVEL_DA_CONSULTA_DA_ENCOMENDA, "") == "ligada",
    }
    if com_segunda_pessoa:
        portas_do_grafo["pagamentos_manuais"] = PortaComRetidos(
            PortaComRegisto(PortaComSegundaPessoa(portas_do_grafo["pagamentos_manuais"]))
        )
    try:
        grafos_do_processo = compilar(
            verticais, portas_do_grafo, por_vertical={"vendedor": portas_do_vendedor}
        )
    except PortasIncoerentesError as exc:
        log.excepcao(exc, "portas_incoerentes")
        return 2
    porta_de_grafos = PortaDeGrafos(
        registo=agentes,
        grafos=grafos_do_processo,
        checkpointer=checkpointer,
        contacto_bloqueado=leitor_de_contacto(ligar_para_leitura),
        # KAM-211, «Retoma»: a retoma resolve o grafo pelo papel de agora.
        papel_do_contacto=leitor_de_papel(ligar_para_leitura),
        # KAM-235: o `tenants.nome` da apresentacao, pela ligacao de leitura.
        nome_da_loja=leitor_da_loja(ligar_para_leitura),
        politica=portas_do_grafo["concierge"],
    )
    log.info(outcome="grafos_ligados", error_code=f"verticais_{len(grafos_do_processo)}")
    # **O que fica por ligar diz-se, porta a porta.** Nenhuma destas finge: o
    # `stt` sem porta da `ask_repeat` (KAM-036), os
    # dois classificadores sem porta deixam decidir as regras, e os `modos` sao
    # o KAM-018. Uma porta por ligar que nao aparece no registo de arranque e
    # uma omissao silenciosa, que e o que o DoD do KAM-186 proibe.
    por_ligar = portas_por_ligar(verticais, {"vendedor": portas_do_vendedor})
    for porta in por_ligar + (("modos",) if modos_do_hnd is None else ()):
        log.warn(outcome="grafo_porta_por_ligar", error_code=porta)

    # KAM-114. O `Decisor` entra em `/internal/draft-decision` e o
    # `Substituidor` entra no `ExecutorDeTurnos` (criterio 5).
    #
    # A varredura dos rascunhos nao se constroi aqui, pela mesma linha do
    # `Prazos` do KAM-034 e do `retencao.py` do KAM-026: **nao ha agendador**
    # nesta fase, o corpo e o `Varredura.varrer`, e o credor e o *scheduler* do
    # EVT (KAM-071).
    #
    # **A retoma e a decisao recebem a porta por `thread_id`, e o turno a da
    # invocacao** (KAM-186, criterio 4). Sao duas resolucoes e nao uma: a
    # retoma nao tem invocacao — o corpo de `/internal/resume` sao tres campos
    # —, e a vertical de uma *thread* que espera e a do grafo que a
    # interrompeu, que quem sabe e o *checkpoint*. As duas resolvem-se **antes**
    # do CAS, e sem grafo a rota responde 503 sem escrever nada.
    decisor_de_rascunhos = Decisor(
        abrir_ligacao=ligar_para_concierge,
        grafos=porta_de_grafos.da_thread,
        metricas=METRICAS,
    )
    substituidor_de_rascunhos = Substituidor(
        abrir_ligacao=ligar_para_concierge,
        decidir_pelo_sistema=decisor_de_rascunhos.decidir_pelo_sistema,
    )
    retomador = Retomador(
        abrir_ligacao=ligar_para_handoff,
        grafos=porta_de_grafos.da_thread,
        metricas=METRICAS,
    )
    # O consumidor de eventos (KAM-038). As portas que ainda nao existem ficam
    # por omissao e **nenhuma delas finge**: o HND nao faz nada (KAM-019), e a
    # resolucao do contacto de um agregado que nao e `order` **levanta**
    # (KAM-047) — pelo que um evento de marcacao que fale com o cliente esgota a
    # escada e abre entrada na DLQ, que e o alarme certo.
    #
    # **O leitor de entitlements nao tem omissao**, e por isso constroi-se
    # aqui: e ele que decide **qual** das verticais consome o evento deste
    # *tenant*, e sem ele as duas consumiam os mesmos dois eventos de pagamento
    # — duas mensagens ao mesmo cliente sobre o mesmo pagamento.
    # **Sem subscricoes nao se liga a rota**, e nesse caso `/internal/event`
    # responde 503 com `Retry-After` — «o evento nao se consome agora e fica na
    # fila». Um consumidor sem consumidores devolvia 200 «tratado» sem escrever
    # linha nenhuma, e o evento desaparecia em silencio. Achado da revisao
    # adversarial.
    #
    # **KAM-284: o cliente e a encomenda ligam-se.** A porta do cliente passa a
    # ser a resposta do AGR (`NotificacaoPelaResposta`, KAM-221 sobre o KAM-224),
    # a mesma da proposta de orcamento: com a janela aberta sai o texto, com ela
    # fechada o *template*, e fora do modo `bot` nada. E, havendo COM, a
    # encomenda le-se nele (`EncomendaPeloCom`): o contacto de um agregado
    # `order` e a cobranca da referencia, sem telefone. Sem COM ficam as
    # omissoes que levantam, e a escada leva a entrega a DLQ.
    avisos_ao_dono = (
        AvisosAoDono(
            ligar_para_eventos,
            metricas=METRICAS,
            aviso=lambda motivo: log.info(outcome="aviso_ao_dono", error_code=motivo),
        )
        if os.environ.get(VARIAVEL_DOS_AVISOS_AO_DONO, "") == "ligada"
        else None
    )
    conversas_de_eventos = evt.LeitorDeConversas(ligar_para_eventos)
    consumidor_de_eventos = None if not subscricoes else evt.ConsumidorDeEventos(
        tabela=subscricoes,
        trancas=trancas,
        conversas=conversas_de_eventos,
        abrir_ligacao=ligar_para_eventos,
        fila_de_mortos=evt.FilaDeMortos(
            ligar_para_eventos,
            metricas=METRICAS,
            aviso=lambda onde, motivo: log.warn(outcome=onde, error_code=motivo),
        ),
        notificador=evt.Notificador(
            cliente=NotificacaoPelaResposta(ligar_para_saida, paragem=paragem_ligada(os.environ)),
            dono=avisos_ao_dono,
            metricas=METRICAS,
            aviso=lambda onde, desfecho: log.warn(outcome=onde, error_code=desfecho),
        ),
        contactos=encomendas_pelo_com,
        encomendas=encomendas_pelo_com,
        ler_entitlement=evt.LeitorDeEntitlements(ligar_para_eventos).ler,
        metricas=METRICAS,
        aviso=lambda onde, desfecho: log.warn(outcome=onde, error_code=desfecho),
        pagamento_depois_do_registo=pagamento_depois_do_registo,
        meios=meios,
        revisao=revisao,
        incompletos=incompletos,
        ja_paguei=de_transferencia,
        comprovativo=comprovativo,
        ha_outro_meio=MeiosPeloCom(cliente_do_com).ha_outro
        if meios and cliente_do_com is not None
        else None,
        fora_da_janela=os.environ.get(VARIAVEL_DOS_AVISOS_FORA_DA_JANELA, "") == "ligada",
        hnd=portas_do_grafo["hnd"],
        nota=_nota_do_hnd(credencial_do_hnd),
        por_confirmar=encomendas_incertas,
    )

    mensagens_com_codigo = (
        portas_do_grafo["pagamentos_manuais"].segunda_pessoa_escreveu if com_segunda_pessoa else None
    )
    if de_transferencia:
        # KAM-402: o «CONTA <codigo>» do dono, a frente das da segunda pessoa.
        mensagens_com_codigo = PortaDosDadosBancarios(
            ligar_para_accoes,
            aviso=lambda motivo: log.info(outcome="dados_bancarios", error_code=motivo),
            seguinte=mensagens_com_codigo,
        ).escreveu
    executor = ExecutorDeTurnos(
        trancas=trancas,
        escrever_os_passos=escritor_dos_passos(log),
        ler_palavra=leitor(ligar_para_leitura),
        # A porta do turno (KAM-186): resolve a vertical pelo registo e pelo
        # entitlement, le a admissao, e devolve o grafo dela. Uma vertical
        # recusada acaba em `servico_indisponivel`, com 200 — nao volta a fila.
        grafos=porta_de_grafos.do_turno,
        # O reencaminhamento ao HND e o KAM-019; a porta e esta, e o criterio 6
        # mede a **decisao** de reencaminhar, nao a entrega.
        reencaminhar=_hnd_por_ligar,
        admissao=admissao,
        # KAM-114, criterio 5: o *echo* do dono ou o handoff fecham um rascunho
        # pendente. Esta ligado **agora** — nao depende do AgentRegistry, porque
        # o gatilho esta no `Palavra.do_humano` e nao no grafo.
        substituir_rascunhos=substituidor_de_rascunhos.substituir,
        # KAM-223: o texto do turno, lido pelo `message_id` da
        # `platform.agent_messages`, com uma ligacao `kamba_app` por leitura.
        ler_mensagem=LeitorDeMensagens(ligar_para_mensagens).ler,
        # KAM-243: a foto de um turno do painel, lida pela mesma ligacao, com a
        # prova de que o contacto e o dono (achado 1 da revisao adversarial).
        ler_foto_do_painel=LeitorDeMensagens(ligar_para_mensagens).foto_do_painel,
        # KAM-526: o botao carregado no painel, com a prova de que foi la que o dono o viu.
        ler_botao_do_painel=LeitorDeMensagens(ligar_para_mensagens).botao_do_painel,
        separar_dados=None
        if dados_do_cliente is None
        else lambda guardado, turn_id, textos: separar(guardado, turn_id, textos, time.time()),
        separar_morada=separar_a_morada if portas_do_grafo["entrega"] else None,
        # KAM-221, criterio 2: a mensagem de um cliente liberta as propostas
        # dele em `aguarda_janela`, pela mesma porta do envio.
        # KAM-368: e a mensagem do dono entrega os avisos de pagamento retidos.
        ao_cliente_escrever=_em_sequencia(
            portas_do_grafo["orcamentos"].libertar,
            portas_do_grafo["pagamentos_manuais"].ao_dono_escrever,
            *(() if avisos_ao_dono is None else (avisos_ao_dono.ao_dono_escrever,)),
        ),
        # KAM-433: a segunda confirmacao de um pagamento nao entra no grafo do cliente.
        segunda_pessoa=mensagens_com_codigo,
        # KAM-402: antes do grafo, por regra. Com a flag desligada, tudo segue como ate aqui.
        comprovativos=PortaDoComprovativo(
            ligar_para_accoes,
            aviso=lambda motivo: log.info(outcome="comprovativo_do_cliente", error_code=motivo),
            aviso_ao_dono=aviso_ao_dono,
            incompletos=incompletos,
            com_prazo=numerario,
        ).tratar
        if de_transferencia
        else None,
        ao_acabar=GuardaDoEstadoDaVenda(
            ligar_para_o_estado_da_venda,
            passo_com_o_detalhe,
            aviso=lambda motivo: log.warn(outcome="estado_da_venda", error_code=motivo),
            # KAM-445: onde estava quem voltou a saudar. So com a retoma ligada.
            voltou=so_saudou if portas_do_grafo.get("menu_de_entrada") else (lambda _fim: False),
            retomou=lambda tenant_id, estado: log.info(
                tenant_id=tenant_id, outcome="retoma", error_code=estado
            ),
        ).ao_acabar
        if os.environ.get(VARIAVEL_DO_ESTADO_DA_VENDA, "") == "ligada"
        else None,
    )
    aplicacao = create_app(
        rotas_internas=[
            *rotas(
                credencial=lambda: segredos.get(SEGREDO_DA_API),  # kamba:secrets-inventory dinamico a constante SEGREDO_DA_API do api_interna.py e a dona do nome; alcanca agr_internal_token
                executar=executor.correr,
                admissao=admissao,
                trancas=trancas,
                retomar=retomador.retomar,
                # O `secret` do *agent bot* do HND (KAM-034, criterio 4). E **por
                # *tenant*** — uma conta Chatwoot por PME, logo um bot e um segredo
                # por PME —, e por isso a referencia leva a instancia no nome, como
                # a `litellm_virtual_key` do KAM-030. Nao e obrigatoria no arranque
                # pela mesma razao: ela existe por *tenant* e o arranque nao sabe
                # que *tenants* ha. Uma referencia que nao existe faz o
                # `verificador` recusar com `secret_errado`, que e a falha fechada.
                # KAM-448: le-se do projecto dos segredos do atendimento, se o
                # *token* dele estiver no ambiente; sem ele, do ambiente, como antes.
                verificar_bot=verificador(
                    lambda tenant_id: ler_do_atendimento(f"{REF_SEGREDO_DO_BOT}/{tenant_id}")  # kamba:secrets-inventory dinamico a constante REF_SEGREDO_DO_BOT deste ficheiro e a dona do nome; alcanca chatwoot_bot_secret, uma instancia por conta, pedida pelo tenant_id
                ),
                aviso=lambda motivo: log.warn(outcome="admissao", error_code=motivo),
                # KAM-603: quem passa do ritmo sabe-o, uma vez por excesso.
                avisar_o_cliente=avisador(
                    ligar_para_saida,
                    aviso=lambda motivo: log.info(outcome="admissao", error_code=motivo),
                ),
                # A terceira rota (KAM-038). Sem ela, `/internal/event` responde 503
                # e o evento fica na fila — e o que a omissao de `rotas` faz.
                eventos=consumidor_de_eventos,
                # A quarta rota (KAM-114). Sem ela, `/internal/draft-decision`
                # levanta `DecisaoNaoImplementadaError` — e **nao** devolve 200 a
                # fingir que decidiu, que ali e o pior desfecho possivel: o HND
                # marcava o rascunho como tratado, nenhuma mensagem saia e nem um
                # `expirado` ficava registado.
                decidir=decisor_de_rascunhos.decidir,
                # KAM-223. A credencial propria do `onboarding-web`, so para o
                # `/internal/turn` e so para o turno do dono com `message_id`.
                # Obrigatoria no arranque so com o pagamento no painel (KAM-507).
                # Le-se a cada pedido: sem ela o painel leva 401 — fecha, nunca abre.
                credencial_do_painel=lambda: segredos.get(SEGREDO_DO_PAINEL),  # kamba:secrets-inventory dinamico a constante SEGREDO_DO_PAINEL do api_interna.py e o dono do nome em codigo
            ),
            # As duas da pagina Social do painel (KAM-246), com a credencial do
            # painel, como o turno do dono: sem ela no cofre, 401.
            *painel_social.rotas(
                credencial=lambda: segredos.get(SEGREDO_DO_PAINEL),  # kamba:secrets-inventory dinamico a constante SEGREDO_DO_PAINEL do api_interna.py e o dono do nome em codigo
                painel=painel_do_social,
            ),
            # A fotografia nova de um produto (KAM-614): a imagem confere-se aqui, e quem a poe no produto e o painel.
            *fotografia_no_painel.rotas(
                credencial=lambda: segredos.get(SEGREDO_DO_PAINEL),  # kamba:secrets-inventory dinamico a constante SEGREDO_DO_PAINEL do api_interna.py e o dono do nome em codigo
                painel=_fotografia_no_painel(portas_do_catalogo),
                aviso=lambda motivo: log.warn(outcome="fotografia_no_painel", error_code=motivo),
            ),
            # A confirmacao de um pagamento no painel do dono (KAM-410), pela porta do turno dele.
            *pagamento_no_painel.rotas(
                credencial=lambda: segredos.get(SEGREDO_DO_PAINEL),  # kamba:secrets-inventory dinamico a constante SEGREDO_DO_PAINEL do api_interna.py e o dono do nome em codigo
                painel=pagamento_no_painel.PagamentoNoPainel(
                    portas_do_grafo["pagamentos_manuais"], ligar_para_accoes
                )
                if os.environ.get(pagamento_no_painel.VARIAVEL_DE_CONFIRMAR_NO_PAINEL, "") == "ligada"
                else None,
                aviso=lambda motivo: log.warn(outcome="pagamento_no_painel", error_code=motivo),
            ),
            # A quinta rota (KAM-195), com credencial propria: ver a nota do
            # `llm/screening.py`. Sem a credencial no cofre, responde 401.
            *llm_screening.rotas(
                credencial=lambda: segredos.get(llm_screening.SEGREDO_DA_ROTA),  # kamba:secrets-inventory dinamico a constante SEGREDO_DA_ROTA do llm/screening.py e o dono do nome em codigo
                classificar=classificador_de_screening,
                folga_s=llm_screening.folga_de_fila_s(aliases[llm_screening.PAPEL]),
                minimo_s=llm_screening.minimo_s(aliases[llm_screening.PAPEL]),
            ),
        ],
        # As duas ligacoes fecham-se no encerramento do processo, e **havia aqui
        # uma lacuna**: o `TrancaDeConversas.fechar()` existia e nao tinha
        # chamador nenhum em producao (achado da revisao adversarial). Corre no
        # `lifespan`, que o uvicorn fecha em `SIGTERM` — o sinal com que um
        # orquestrador para um contentor. Fechar a tomada larga as trancas que
        # ela tivesse, o que importa: sem isto, as trancas de um processo que
        # para ficam ate o PostgreSQL notar a tomada fechada, e o *worker* que
        # recebe os *jobs* a seguir espera por elas sem razao.
        # As trancas **e** o checkpointer: sao as tres tomadas que este
        # processo abre, e nenhuma se fecha sozinha. O checkpointer e o que os
        # dois grafos recebem no `compile(checkpointer=...)` (KAM-186), e e o
        # mesmo que a porta por `thread_id` le — um so objecto, uma so tomada.
        ao_encerrar=_fechar_as_tomadas(
            trancas, checkpointer, tools, retomador, conversas_de_eventos
        ),
    )

    # O anfitriao e a porta nao estao na *allowlist* de `docs/tecnica/08` §7.3.
    log.info(outcome="service_started")
    uvicorn.run(
        aplicacao,
        host=listen_host,
        port=listen_port,
        log_level="info",
        log_config=None,
        access_log=False,
    )
    return 0


def _em_sequencia(*ganchos: Callable[[Any], Awaitable[Any]]) -> Callable[[Any], Awaitable[int]]:
    """Os ganchos do `ao_cliente_escrever`, um depois do outro: cada um escolhe a persona.

    Uma falha num nao impede o seguinte (KAM-368): o aviso ao dono nao depende
    da libertacao das propostas do cliente.

    Devolve a soma do que os do dono entregaram (KAM-380). O `libertar` devolve uma lista, e so
    trabalha na mensagem de um cliente: nao conta.
    """

    async def correr(invocacao: Any) -> int:
        entregues = 0
        for gancho in ganchos:
            try:
                saidos = await gancho(invocacao)
            except Exception:  # noqa: BLE001 — a razao do `_cliente_escreveu` do `turno.py`
                continue
            if isinstance(saidos, int):
                entregues += saidos
        return entregues

    correr.ganchos = ganchos  # type: ignore[attr-defined]  # o ensaio do arranque le-os
    return correr


async def _hnd_por_ligar(_invocacoes) -> None:
    """A porta do HND, por ligar. KAM-019 entrega o provedor.

    Nao levanta: o criterio 6 pede que a mensagem **nao entre no grafo** e seja
    reencaminhada, e a parte que este ticket entrega e a decisao. Levantar aqui
    fazia o turno falhar e o *job* repetir-se sobre uma conversa que
    continuaria em `pausada` — uma repeticao sem fim para dizer sempre o mesmo.
    O que isto deixa e um reencaminhamento que nao reencaminha, e e por isso que
    a caixa do criterio 6 se marca sobre a decisao e a secção de verificacao do
    bloco diz exactamente isso.
    """
    return None


if __name__ == "__main__":
    raise SystemExit(main())
