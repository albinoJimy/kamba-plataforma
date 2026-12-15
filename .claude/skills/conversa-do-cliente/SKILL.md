---
name: conversa-do-cliente
description: O que o código da KAMBÁ promete ao cliente de WhatsApp, e onde se lê antes de lhe mexer. Usa esta skill SEMPRE que o trabalho tocar no fluxo da conversa com o cliente — o CHR (`packages/core-ts/src/chr/`), o consentimento e o PARAR (`consentimento/`), os modos da conversa e o guarda (`modos/`, bot/dono/humano/pausada), a passagem a humano (`hnd/`, `handoff`), o envio e a resposta (`outbound/`, `resposta/`, janela de 24 h, erros da Graph), o `services/worker-canal/src/`, ou os nós, o turno, o concierge e o modo degradado do AGR (`services/agr/src/kamba_agr/verticais/`, `turno.py`, `grafos.py`, `concierge/`, `handoff/`, `dono/`) —, e também quando escreveres um texto ao cliente (`MSG_*`, `TEXTO_*`), um id derivado por hash, um estado novo, uma pausa ou uma chamada entre serviços, mesmo que o pedido não diga «cliente» nem «WhatsApp». Diz que invariantes não podes partir (I1–I4), o que cada acontecimento tem de fazer ao cliente, e que ficheiro ler primeiro.
---

# A conversa do cliente

Seis defeitos travaram o fundador no WhatsApp de `staging` a 2026-12-14, e todos passaram os
*gates*: um id de um contador que colidiu, a `pausada` sem saída, uma resposta calada para
sempre, a pergunta do primeiro contacto perdida, «cancelar» no PARAR e uma confirmação do PARAR
que promete o que o código não faz. **Cada um nasceu numa costura**, por quem só via o seu
ficheiro. Esta skill encaminha: diz-te o que ler antes de mexer, e o que o resto do fluxo promete.

## As quatro invariantes

| # | Invariante | Pergunta antes de fechar |
|---|---|---|
| **I1** | Toda a mensagem do cliente tem saída útil num prazo | Que mensagem entra por aqui e não leva resposta, passagem a humano ou aviso — e em quanto tempo? |
| **I2** | Todo o modo não-bot tem saída, com prazo ou com instrução ao cliente | De que estado deixa de se sair, por relógio, gatilho ou frase que diga ao cliente o que fazer? |
| **I3** | Nenhuma resposta suprimida fica sem substituta | Que guarda, recusa ou *dedup* cala uma resposta, e o que sai em vez dela? |
| **I4** | Nenhum id deriva de um contador mutável | Que id nasce de um `*_seq`, do estado ou de uma sequência que reinicia, e o que colide quando reinicia? |

São as mesmas da estação «jornada do cliente» da `software-factory`, fundida com a estrutura
anti-bloqueio (KAM-347, #430). Os padrões que as
tornam impossíveis de partir estão no [`ADR-L015`](../../../docs/adr/ADR-L015-padroes-partilhados-do-fluxo-do-cliente.md),
aprovado pelo fundador a 2026-12-15. Os *hooks* do P1 e do P3 (`.claude/hooks/padroes_e8.py`) actuam na
edição: o P1 **recusa** em Python, porque o `id_estavel` já existe, e avisa em TS; o P3 avisa. Não veem
o que escreves pelo `Bash`.

## Vais mexer em X, lê Y

| Vais mexer em… | Lê primeiro | E confirma |
|---|---|---|
| Um acontecimento ao cliente (passagem, pausa, PARAR, janela, erro, timeout) | [`references/acontecimentos.md`](references/acontecimentos.md) | a linha do acontecimento: texto, botões, como volta |
| Os modos, o guarda, uma transição | [`references/superficies.md` § Modos](references/superficies.md#modos-da-conversa-e-guarda) | I2 e I3; a `TABELA` de `transicoes.ts` |
| O CHR ou o `worker-canal` (entrada) | [`§ CHR`](references/superficies.md#chr-entrada-da-mensagem) e [`§ worker-canal`](references/superficies.md#worker-canal) | I1: a mensagem não morre na porta |
| O consentimento ou o PARAR | [`§ Consentimento`](references/superficies.md#consentimento-e-parar) | I2; a lista de palavras não colide (P6) |
| A passagem a humano | [`§ HND`](references/superficies.md#hnd-passagem-a-humano) | I2 e I4: prazo, e o `handoff_id` |
| O envio, a resposta, a janela, a Graph | [`§ Outbound e resposta`](references/superficies.md#outbound-e-resposta) | I1 e I3: o que o cliente vê quando não sai |
| Um nó, o turno ou o modo degradado do AGR | [`§ AGR`](references/superficies.md#nos-do-agr) | I4 (ids) e I3 (o que o guarda cala) |
| Um texto ao cliente | [`§ Textos`](references/superficies.md#textos-ao-cliente) | a acção seguinte está no texto e o código a cumpre (P3, P10) |
| Onde fica um ficheiro | [`FILEMAP.md`](FILEMAP.md) | gerado; regenera-o se criares ou apagares ficheiros |

## Regras que valem já, antes dos componentes do ADR-L015

- **Um id deriva de uma semente imutável** — o `wamid` ou o `turn_id` —, nunca de um `*_seq` do
  *checkpoint* (I4; P1). O `_handoff_id` do vendedor foi o contra-exemplo, e desde o KAM-333
  usa o `id_estavel` de `libs/py-core/src/kamba_core/id_estavel.py`.
- **Um estado não-normal diz como se sai** e o texto que o diz ao cliente (I2; P2).
- **Quem cala uma resposta põe outra no lugar** (I3; P3). Uma supressão que só grava
  `suppressed_by_human` é o defeito.
- **Um texto ao cliente diz a acção seguinte, e o código faz o que ele diz** (P3, P10). Antes de
  escrever «respondemos como antes», cita o ensaio que o prova.
- **Uma palavra só tem uma intenção** (P6). Antes de acrescentar uma palavra a uma lista, procura-a
  nas outras (PARAR, botões, intenções do Vendedor).
- **Uma afirmação sobre o fluxo cita o ensaio, o comando ou o `ficheiro:linha`** (P10); sem isso é
  `NÃO VERIFICADO`. As linhas das referências foram lidas a 2026-12-14 e envelhecem: confirma-as.
