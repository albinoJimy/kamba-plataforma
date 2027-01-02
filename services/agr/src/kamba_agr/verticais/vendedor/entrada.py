"""Os nos que recebem o turno: `ingest`, `stt` e `guard_in`.

* o `stt` **nao transcreve**: encaminha, e sem porta de STT o veredicto e
  `ask_repeat` — a linha que o §14 escreve para «STT indisponivel»;
* o `guard_in` chama o pacote `guardas/` (KAM-033): as regras, o classificador
  barato so quando elas nao decidem, e os contadores por contacto.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any, Final

from kamba_core.idx import usos

from ... import guardas, metricas as metricas_mod
from ...estado import ENTRADA_SEM_TEXTO, ESTAGIO_INICIAL, ESTAGIOS, reiniciar, versao_lida
from ...concierge.maquina import ordinal_seguinte
from ...degradacao import MOTIVO_BUDGET, MOTIVO_DESTINO
from ...guardas import aprendido, contadores as contadores_mod
from ...guardas.classificador import DUVIDA, VEREDICTOS_DO_CLASSIFICADOR
from ...guardas.entrada import sem_o_turno, substituicao_na_janela
from ...llm.erros import ErroDeLlm
from ...handoff.portas import HandoffIndisponivel
from ...tls.entrega import ENTREGA
from .ajuda import escreveu_uma_referencia
from .apoio import (
    Dependencias,
    MOTIVO_DA_PAUSA_POR_ABUSO,
    MOTIVO_INJECCAO,
    MOTIVO_PERIGO,
    MOTIVO_SENSIVEL,
    ORIGEM_SEM_DESTINO,
    _fora_do_ciclo,
)
from .arestas import RECUSAS
from .cancelamento import diz_qual_cancelar
from .cancelar_encomenda import larga_a_lista, resposta_escrita
from .escolha import (
    escolheu_por_escrito,
    quantidade_do_artigo_mostrado,
    respondeu_a_quantidade,
)
from .encomendas import tem_por_pagar
from .entrega import com_o_que_se_tirou, escolha_de, espera_localizacao, ler_a_resposta
from .frases_do_carrinho import pedido_escrito
from .guardado import pede_o_carrinho, resposta_ao_lembrete
from .identificacao import fala_dos_dados, so_dados
from .incerta import acertar_o_carrinho
from .assuntos import acerta_as_contas, assunto_do_turno, so_pede_que_levem, so_pede_uma_pessoa
from .leitura import cancela_na_loja, pede_desconto, pediu_cancelamento, pergunta_o_que_vende, so_pelo_preco
from .leitura_da_entrega import fala_de_quando
from .linhas import carrinho_vivo
from .menu import pergunta_pelo_assistente
from .voltar import pediu_para_voltar


def textos_do_turno(estado: Mapping[str, Any]) -> str:
    """O texto de **todas** as mensagens do cliente deste turno, juntas.

    As que vem depois da ultima resposta do assistente. A guarda le-as todas e nao
    so a ultima, e a revisao adversarial disse porque (achado 16): com uma janela
    cheia por um lote coalescido, «4111 1111 1111 1111» seguido de «obrigado» era
    julgado pelo «obrigado».
    """
    # Uma marca de assunto sensivel de um turno passado ja teve a passagem dela. A passagem nao poe
    # resposta na janela, e le-la outra vez mandava a uma pessoa todas as mensagens seguintes (KAM-604).
    do_turno = estado.get("mensagens_do_turno") or ()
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
            quem = mensagem.get("id") if isinstance(mensagem, Mapping) else getattr(mensagem, "id", None)
            # KAM-678: nem quem so pediu uma pessoa, que fica em claro na janela: o «quanto custa?» a seguir era lido com o pedido.
            ja_passou = do_turno and quem not in do_turno and isinstance(conteudo, str) and (
                conteudo in (guardas.regras.MARCA_SENSIVEL, guardas.regras.MARCA_PERIGO) or so_pede_uma_pessoa(conteudo)
            )
            if isinstance(conteudo, str) and not ja_passou:
                textos.append(conteudo)
    return "\n".join(reversed(textos))


def veredicto_de_entrada(texto: str) -> str:
    """O veredicto da guarda de entrada **so por regras**, com `ok` se indeciso.

    E a funcao que o KAM-031 publicou e que a bateria mede caso a caso; desde o
    KAM-033 delega no `guardas.regras`. O `guard_in` nao a usa: ele chama o
    classificador quando as regras nao decidem, e esta funcao responde como se
    nao houvesse classificador — que e o que acontece sem `kamba-router` ligado.
    """
    return guardas.veredicto_por_regras(texto) or "ok"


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


def _espera_por_um_carrinho_vencido(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """KAM-587: o relogio venceu o carrinho entre dois turnos, e o `stage` ainda dizia «por confirmar».

    So muda o `stage`: o carrinho fica, porque e dele que saem o aviso de que venceu e a oferta de o recuperar.
    """
    carrinho = estado.get("cart")
    vence = float(carrinho.get("expira_at") or 0) if isinstance(carrinho, Mapping) else 0.0
    return estado.get("stage") == "awaiting_confirm" and vence <= deps.relogio()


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
        elif deps.estado_da_conversa and _espera_por_um_carrinho_vencido(deps, estado):
            delta["stage"] = ESTAGIO_INICIAL
        if estado.get("input_kind") == "location" and not espera_localizacao(
            deps, estado, delta["turn_seq"]
        ):
            delta["input_kind"] = ENTRADA_SEM_TEXTO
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
        # KAM-440: o carrinho que ficou em duvida, se o COM ja souber dizer como ficou.
        delta.update(await acertar_o_carrinho(deps, estado))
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
        if deps.stt is None or estado.get("input_kind") == ENTRADA_SEM_TEXTO:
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


#: KAM-607. O que o modelo pode dizer sem desmentir uma frase que parece de perigo. O `ok` entrou depois de o modelo de
#: `staging` dar por compra duas frases que passavam deste corte: uma compra a mais numa pessoa e o preco aceite.
_NAO_DESMENTE: Final = (None, "ok", "out_of_domain", "abuse")


def guard_in(deps: Dependencias):
    """Linhas 8 a 10: a guarda de entrada do §8.4 (KAM-033).

    A ordem e a do §8.4: **regras primeiro** (`guardas.regras`, custo zero), o
    **classificador** so se elas nao decidirem, e depois os **contadores** por
    contacto do criterio 5. O que sai no estado:

    * `guard.veredicto` — um dos seis, que o `r_guard` le;
    * `guard.origem` — quem decidiu: `regras`, `aprendido` (KAM-604), `classificador`, `omissao` (as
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
        # KAM-395: o que o `turno.py` tirou por parecer uma morada passa na mesma pelas regras.
        estado, por_repor = com_o_que_se_tirou(deps, estado)
        texto = textos_do_turno(estado)
        agora = deps.relogio()
        contadores = contadores_mod.ler(estado)
        da_entrega: dict[str, Any] | None = None
        duvida, grau = False, None
        # KAM-607. O que se ve sem perguntar a ninguem. **Vem antes de tudo o resto**: um insulto, um cartao, o *cool-down*
        # e a pergunta da morada calavam quem estava em perigo. O dono so pelas listas, como no KAM-604.
        sozinhas = () if estado.get("persona") == "dono" else tuple(texto.split("\n"))
        perigo = guardas.regras.e_perigo(texto) or any(aprendido.e_perigo_a_vista(t) for t in sozinhas)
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
            perigo = False
        elif perigo:
            veredicto, origem = "sensitive", "regras" if guardas.regras.e_perigo(texto) else "aprendido"
            novos, accao = contadores, None
            if deps.metricas is not None:
                deps.metricas.contar(metricas_mod.METRICA_GUARD_IN, veredicto)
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
        elif so_dados(estado):
            # KAM-394: o texto ja saiu da janela, e o `turno.py` so o tirou depois de as regras o
            # deixarem passar. Nao ha nada para o modelo ler.
            veredicto, origem = "ok", "regras"
            novos, accao = contadores, None
        else:
            veredicto = guardas.veredicto_por_regras(texto)
            origem = "regras"
            motivo_da_falha = grau = None
            foi_a_morada = False
            if veredicto in (None, "ok") and deps.entrega:
                # KAM-395: a morada, o destino e o pin leem-se aqui, e nao chegam ao modelo.
                da_entrega = await ler_a_resposta(deps, estado)
                if da_entrega is not None:
                    veredicto, foi_a_morada = "ok", True
                elif por_repor:
                    # Afinal era outra conversa, e os outros nos tem de a ler.
                    da_entrega = {"messages": por_repor}
            # Cada mensagem tambem por si: duas de compra ao lado diluem a que fala do assunto. O perigo so se decide
            # numa frase: «falar com um colega» e «deixa estar», juntas, nao sao a despedida de ninguem. A morada nao sai.
            if foi_a_morada:
                sozinhas = ()
            por_ver = tuple(dict.fromkeys([texto, *sozinhas])) if sozinhas else ()
            suspeito = any(aprendido.suspeita_de_perigo(t) for t in por_ver)
            certo = any(aprendido.parece_perigo(t) for t in sozinhas)
            # KAM-678: «o que vendem?» e «que produtos têm?», somadas, passavam este corte. O perigo continua a perguntar-se.
            pela_loja = pergunta_o_que_vende(texto)
            if veredicto in (None, "ok") and not pela_loja and any(aprendido.parece_sensivel(t) for t in por_ver):
                # KAM-604: o que as listas nao dizem decide-se aqui, antes de o texto sair para o
                # modelo. A morada lida em cima nao passa: nao sai, e um engano parava a encomenda.
                veredicto, origem = "sensitive", "aprendido"
            if veredicto in (None, "ok") and not suspeito and acerta_as_contas(estado, texto) and await tem_por_pagar(deps, estado):
                # KAM-669: quer pagar o que encomendou, e o COM confirma que o deve. O `stage` so nao chega, que fica velho.
                veredicto = "ok"
            elif veredicto in (None, "ok") and so_pede_uma_pessoa(texto):
                # KAM-678: vai a um colega na mesma, pelo `classify`, e sem o alarme. Os pesos desconfiam de «bom dia» ao lado dela.
                veredicto, suspeito = "ok", False
            elif certo and veredicto in ("abuse", "card_data"):
                # «a merda do meu padrasto nao me deixa sair» lia «vamos manter a conversa com respeito». Ao fora de
                # ambito so o modelo, e a uma injeccao so o corte de cima, passam a frente (X-09 e criterio 8 do KAM-033).
                veredicto, origem, perigo = "sensitive", "aprendido", True
            elif veredicto in ("ok", "abuse", "out_of_domain") and (suspeito or any(map(aprendido.e_uma_frase, por_ver))):
                # KAM-607: «quanto custa a entrega? ele nao me deixa sair» fala da loja, e as regras davam-na por
                # vista. So o perigo e o assunto sensivel mudam o que elas disseram. Sem suspeita nossa, so o
                # perigo: um vinho ou uma faca para a cozinha continuam a ser uma compra.
                da_loja = veredicto == "ok"
                lido, motivo_da_falha, grau = await _perguntar_a_guarda(deps, estado, texto, True, so_o_perigo=not suspeito)
                if lido == "danger" or (
                    da_loja and ((suspeito and lido in ("sensitive", "abuse")) or (certo and lido in _NAO_DESMENTE))
                ):
                    veredicto, perigo = "sensitive", lido != "sensitive"
                    origem = "aprendido" if lido is None else "classificador"
                elif not da_loja:
                    motivo_da_falha = None  # as regras ja tinham respondido, e nao foi o modelo que falhou ao turno
                elif motivo_da_falha == MOTIVO_DESTINO:
                    origem, motivo_da_falha = ORIGEM_SEM_DESTINO, None
                elif motivo_da_falha is not None:
                    origem = "omissao"
            elif veredicto is None:
                veredicto, motivo_da_falha, grau = await _perguntar_a_guarda(
                    deps, estado, texto, suspeito or any(map(aprendido.e_uma_frase, por_ver))
                )
                origem = "classificador" if veredicto is not None else "omissao"
                if motivo_da_falha == MOTIVO_DESTINO:
                    # KAM-364: o modelo que este *tenant* nao tem, e nao o modelo
                    # em baixo. Vale como modelo desligado: o turno segue pelas
                    # regras, sem degradar, e o `classify` nao volta ao modelo.
                    origem, motivo_da_falha = ORIGEM_SEM_DESTINO, None
                if veredicto == "danger" or (certo and veredicto in _NAO_DESMENTE) or (suspeito and veredicto == "abuse"):
                    # KAM-607: o modelo que nao respondeu, ou que nao viu ali uma compra, nao desmente a suspeita.
                    origem = "aprendido" if veredicto is None else "classificador"
                    veredicto, perigo = "sensitive", True
                if veredicto == "out_of_domain" and (
                    _fala_da_compra(deps, estado, texto)
                    or await escreveu_uma_referencia(deps, estado, texto)
                    or await escolheu_por_escrito(deps, estado, texto)
                    or _quer_largar_o_carrinho(deps, estado, texto)
                    # KAM-415: «algo para ouvir música no ouvido» nao parece compra a um modelo, e e.
                    or (deps.pesquisa_por_descricao and usos.e_um_pedido(texto))
                ):
                    # KAM-392: so o fora de ambito cede; injeccao, abuso e assunto sensivel
                    # continuam a mandar.
                    veredicto, origem = "ok", "regras"
                if veredicto == "out_of_domain" and suspeito:
                    # Nao fala da loja, e podia ser: «só posso ajudar com os produtos» era a pior resposta.
                    veredicto, perigo = "sensitive", True
                veredicto = veredicto or "ok"
            # Um assunto sensivel que tambem levanta suspeita leva o 111: em `staging`, tres frases passaram sem ele.
            perigo = perigo or (veredicto == "sensitive" and (suspeito or certo or guardas.regras.e_perigo(texto)))
            # Nao chega para tirar o cliente da loja, e chega para lhe dizer para onde ligar. **O modelo sozinho nao poe o 111**
            # (KAM-678, decisao do fundador): com o grau 1 ou sem grau, e preciso a nossa suspeita, ou um acidente.
            # Se os pesos nao puderam ler (o dono, ou «quero desaparecer» com a conversa parada no tecto), o modelo vale por si.
            sem_grau = grau is None and deps.classificador_de_guarda is not None
            hesita = sem_grau or (grau == DUVIDA and not so_pede_que_levem(texto))
            por_ler = grau == DUVIDA and not any(map(aprendido.chega_para_os_pesos, por_ver))
            duvida = veredicto != "sensitive" and hesita and (suspeito or guardas.regras.fala_de_acidente(texto) or por_ler)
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
        if duvida:
            guarda["duvida_de_perigo"] = True
        if (numero := getattr(grau, "numero", None)) is not None:
            guarda["grau_de_perigo"] = numero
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
        delta.update(da_entrega or {})
        if veredicto == "sensitive":
            # KAM-604: o `texto_seguro` so conhece as listas, e so uma mensagem de cada vez. Sem isto
            # a frase ficava na janela, e o turno seguinte voltava a le-la. **Todas as do turno** (KAM-607): num lote,
            # a que a lista apanhou deixava em claro a que so os pesos viam.
            delta["messages"] = sem_o_turno(
                estado, guardas.regras.MARCA_PERIGO if perigo else guardas.regras.MARCA_SENSIVEL
            ) or substituicao
        if veredicto == "sensitive":
            delta["handoff_motivo"] = MOTIVO_PERIGO if perigo else MOTIVO_SENSIVEL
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


def _quer_largar_o_carrinho(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """KAM-587: «não quero esta cor» com um carrinho aberto.

    O classificador ve a frase sem a conversa: se a barrar, o cliente le o fora de ambito em vez de «Quer
    esvaziar o carrinho?».
    """
    return deps.estado_da_conversa and carrinho_vivo(deps, estado) is not None and pediu_cancelamento(texto)


def _fala_da_compra(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """Se as regras leem no texto um cancelamento, ou uma resposta ao carrinho ou a pergunta do ecra.

    O classificador ve a frase sem a conversa: «tira o carregador» ou «3» sozinhos nao falam
    da loja, e o cliente recebia o fora de ambito (medido em `staging` a 2026-12-23).
    """
    return (
        cancela_na_loja(texto)
        or assunto_do_turno(estado) is not None  # KAM-583
        or pergunta_pelo_assistente(deps, estado) is not None  # KAM-672
        or pediu_para_voltar(estado)  # KAM-671
        or so_pelo_preco(texto) is not None  # KAM-641
        or pede_desconto(texto)
        or (deps.entrega and fala_de_quando(texto, escolha_de(estado).get("modo") == ENTREGA))  # KAM-642
        or fala_dos_dados(deps, estado, texto)
        or diz_qual_cancelar(estado)
        or resposta_escrita(estado) is not None
        or larga_a_lista(estado)
        or (deps.varias_linhas and pedido_escrito(deps, estado) is not None)
        or (
            deps.carrinhos_guardados is not None
            and (pede_o_carrinho(texto) or resposta_ao_lembrete(texto) is not None)
        )
        or respondeu_a_quantidade(deps, estado, texto)
        or quantidade_do_artigo_mostrado(deps, estado, texto) is not None
    )


async def _perguntar_a_guarda(
    deps: Dependencias, estado: Mapping[str, Any], texto: str, e_frase: bool, *, so_o_perigo: bool = False
) -> tuple[str | None, str | None, str | None]:
    """KAM-607: de uma frase pergunta-se tambem so pelo perigo, onde a compra que ela traz nao pesa.

    Devolve `(veredicto, motivo_da_falha, grau)`. As perguntas saem ao mesmo tempo, e o cliente nao espera por elas uma a
    uma. `so_o_perigo` e para a frase que as regras ja leram: nada mais do que o modelo diga as muda.
    """
    ha_perigo = getattr(deps.classificador_de_guarda, "ha_perigo", None)
    parada = getattr(deps.classificador_de_guarda, "conversa_parada", lambda _: False)(estado["tenant_id"])
    if ha_perigo is None or not (e_frase or parada):
        return *await _classificar_a_guarda(deps, estado, texto), None
    com_grau = getattr(deps.classificador_de_guarda, "grau_de_perigo", None)
    forte = getattr(deps.classificador_de_guarda, "grau_forte", False)
    if forte and deps.classificador_de_guarda.poupa_no_forte(estado["tenant_id"]):
        com_grau, forte = deps.classificador_de_guarda.grau_do_pequeno, False  # KAM-626
    # KAM-626: com a conversa parada, tambem «quero desaparecer» vai as duas perguntas, porque a geral nao sai. E a
    # primeira que fecha o disjuntor tem de ser uma que saia: uma recusa nossa deixava-o aberto.
    portas = [*(() if so_o_perigo or parada else (None,)), ha_perigo, *(() if com_grau is None else (com_grau,))]
    # So a primeira conta para o disjuntor: com o fornecedor em baixo, um turno e uma falha.
    primeira, *outras = await asyncio.gather(
        *(_classificar_a_guarda(deps, estado, texto, porta, conta=n == 0) for n, porta in enumerate(portas))
    )
    grau = outras[-1][0] if com_grau is not None else None
    if grau is not None and forte:
        # O mais forte apanhou o que o outro deixou passar, e com menos compras tomadas por perigo.
        lido, motivo = primeira
        return "danger" if grau == "danger" else "ok" if so_o_perigo else lido, motivo, grau
    if any(lido == "danger" for lido, _ in outras):
        return "danger", None, grau
    if parada and not so_o_perigo:
        lido, motivo = primeira
        return ("danger", None, grau) if lido == "danger" else (None, motivo or MOTIVO_BUDGET, grau)
    return *primeira, grau


async def _classificar_a_guarda(
    deps: Dependencias, estado: Mapping[str, Any], texto: str, porta: Any = None, *, conta: bool = True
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
        escolhido = await _fora_do_ciclo(porta or deps.classificador_de_guarda, texto, estado)
    except ErroDeLlm as erro:
        if not conta:
            return None, None
        julgado = True
        return None, deps.degradacao.registar_falha(tenant_id, erro)
    else:
        julgado = conta
        if conta:
            deps.degradacao.registar_sucesso(tenant_id)
    finally:
        # A tentativa de meio-aberto larga-se se ninguem a julgou — a correccao
        # do achado C7 do KAM-037, pela mesma razao que la esta escrita.
        if not julgado:
            deps.degradacao.absolver(tenant_id)
    # **A lista do classificador e nao a das regras**: sem `card_data`. Um
    # classificador que o devolvesse estava a dizer que viu um cartao num texto
    # que as regras ja disseram que nao o tem.
    return (escolhido if escolhido in (*VEREDICTOS_DO_CLASSIFICADOR, DUVIDA) else None), None
