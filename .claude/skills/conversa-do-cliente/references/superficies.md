# As superfícies do fluxo do cliente

Uma secção por superfície: o ficheiro e a linha da peça principal, o que faz, e a invariante que
mais se parte ali. Lido a 2026-12-14; as linhas envelhecem, confirma-as antes de as citar. A lista
completa dos ficheiros está no [`../FILEMAP.md`](../FILEMAP.md).

## CHR (entrada da mensagem)

- **Principal:** `packages/core-ts/src/chr/chr.ts:328`, `Chr.tratar(evento)` (classe em `:280`).
- **Ordem:** resolve o canal → Fluxo B → matriz de estados → contacto e conversa → gatilho do
  cliente (`:470-473`) → `ConsentGate` (`:488-524`) → entrega: modo `bot` vai ao AGR pela fila
  `agr-inbound`; outro modo vai ao dono ou ao HND (`:527-546`). O PARAR vale também em `humano` e
  `dono` (`:494-496`).
- **Fila:** `packages/core-ts/src/chr/fila.ts`, `jobId = sha256(tenant:wamid)` (`chr/invocacao.ts:68`):
  semente imutável, o exemplo a seguir (I4).
- **Parte-se:** I1. Uma porta que recusa (consentimento, matriz) tem de deixar a mensagem com
  destino; hoje a do primeiro contacto perde-se (`chr.ts:518-523`, `:562-588`).

## Consentimento e PARAR

- **Principal:** `packages/core-ts/src/consentimento/consentimento.ts:293`, `ConsentGate.tratar`
  (classe em `:132`). Decisões: `consentimento/decisao.ts:104-135`; `accaoDoAviso` em `:150`. Só
  `seguir` e `registar_e_seguir` deixam o AGR correr (`:192`).
- **PARAR:** `consentimento/parar.ts:45` (`PALAVRAS_DE_PARAR`) e `eParar` em `:74`, que compara a
  mensagem normalizada **inteira**. Grava `marketing`/`accepted=false` (`consentimento.ts:380-397`),
  confirma (`:451-452`) e põe a conversa em `pausada` (`:478-490`).
- **Aviso:** botões em `consentimento/contrato.ts:104`; tecto `AVISOS_ANTES_DO_HUMANO` em `:171`;
  repetição do aviso falhado a 1, 5 e 15 min (`:323`).
- **Parte-se:** I2 e P6 — «cancelar» na lista; o texto da confirmação diverge do código
  ([`acontecimentos.md`](acontecimentos.md)).

## Modos da conversa e guarda

- **Principal:** `packages/core-ts/src/modos/transicoes.ts:94`, a `TABELA` Modo × Gatilho → Célula;
  `transitar()` em `:210`. Modos em `packages/core-ts/src/chr/contrato.ts:111` (`bot`, `dono`,
  `humano`, `pausada`); gatilhos em `modos/contrato.ts:67-77`.
- **Máquina:** `modos/modos.ts:185`, `MaquinaDeModos` (`disparar` `:216`, `onOptOut` `:275`,
  `pausarPorInactividade` `:329`). Ligações ao HND e ao consentimento em `modos/ligacao.ts`
  (`passagemPelaMaquina` `:182`, `consentimentoPelaMaquina` `:389`, `voltaDasPassagens` `:306`).
- **Prazos:** silêncio do dono 30 min (`modos/contrato.ts:90`); sem humano 23 h (`:104`).
  **A `pausada` não tem prazo.**
- **Guarda:** `modos/guarda.ts:119`, `avaliar`; `suprimir` em `:216`, sem substituta.
- **Parte-se:** I2 (estado sem saída) e I3 (supressão muda). Um estado novo segue o molde do P2:
  prazo, texto ao cliente e destino da mensagem que chega.

## HND (passagem a humano)

- **Principal:** `packages/core-ts/src/hnd/provedor.ts:480`, `Handoff.openHandoff` — grava a linha
  antes de chamar o provedor, idempotente por `handoffId`. `expirar` em `:429` (fecha como
  `timeout`); `receber` em `:590`. Estados em `hnd/contrato.ts:37`.
- **Prazos:** `PRAZO_DA_PASSAGEM_MS` 23 h e `PRAZO_DA_ORFA_MS` 15 min (`modos/consultas.ts:332`, `:334`).
- **Anfitrião:** `services/worker-canal/src/hnd.ts:112`, `criarAppDoHnd`: `/internal/handoff`
  (`:119`, 503 se degradada), `/internal/modos/pausa` (`:143`), `/hnd/callback/:tenantId` (`:171`).
  Textos ao cliente em `services/worker-canal/src/hnd_servidor.ts:104-130`.
- **O `handoff_id` do AGR:** `services/agr/src/kamba_agr/verticais/vendedor/nos.py:2939`,
  `sha256(thread_id:handoff_seq)`; o `handoff_seq` sobe em `:2984` e `:3011`. É o D1 de 2026-12-14.
- **Parte-se:** I4 (o id) e I2 (o que acontece ao cliente quando a passagem falha ou expira).

## Outbound e resposta

- **Principal:** `packages/core-ts/src/outbound/adapter.ts:215`, `Saida.enviar` — os sete passos
  estão no cabeçalho (`:8-32`). Janela: `outbound/decisao.ts:65` (`janelaAberta`), `WINDOW_CLOSED`
  em `:170`; `JANELA_MS` em `chr/contrato.ts:124`.
- **Erros da Graph:** `outbound/limites.ts:383-389` (`CODIGOS_QUE_SE_REPETEM`), `vaiRepetir` em
  `:405`; `Retry-After` em `outbound/cliente.ts:191-195`. O falhado definitivo em `adapter.ts:357-368`.
- **Resposta:** `packages/core-ts/src/resposta/efeito.ts:483` (`efeitoDoOutbound`) e
  `resposta/envio.ts:84`; um reenvio 60 s depois, com a chave `:reenvio` (`efeito.ts:168-216`).
- **Parte-se:** I1 e I3 — o que não sai não chega ao cliente nem a ninguém; o 131030 não tem linha.

## Nós do AGR

- **Principal:** `services/agr/src/kamba_agr/verticais/vendedor/grafo.py:73`, `build_graph`. Passagem:
  `handoff_prepare` (`nos.py:2945`), `handoff_wait` (`:3038`), `handoff_close` (`:3065`).
- **Turno:** `services/agr/src/kamba_agr/turno.py:271`, `ExecutorDeTurnos`; grafos em `grafos.py:248`.
- **Degradação:** `services/agr/src/kamba_agr/degradacao.py:267`; textos determinísticos em
  `verticais/vendedor/degradado/textos.py`. Falha de infra sobe como 503 e o job volta à fila.
- **Ids por contador (I4)**, medidos com `python .claude/hooks/padroes_e8.py --medir`:
  `nos.py:2559` (oferta, `turn_seq`) e `:2942` (`handoff_seq`); `concierge/maquina.py:97`
  (`draft_id`, `turn_seq`). O `maquina.py:133` também sai, mas já deriva do `turn_id`.
- **Parte-se:** I4, e I3 quando o nó envia por baixo do guarda numa conversa que já mudou de modo.

## worker-canal

- **Principal:** `services/worker-canal/src/entrada.ts:345`, `encaminhadorDaEntrada`; o «Falar com a
  loja» em `modoPeloHnd` (`:480`), com o `handoff_id` de `sha256(consentimento:tenant:wamid)`
  (`:494-495`, semente imutável). Loja ou canal suspenso: `mensagemEstatica` (`:293`).
- **Consumidor:** `services/worker-canal/src/consumidor.ts:218`.
- **Parte-se:** I1, quando a mensagem estática ou a recusa não diz ao cliente o que fazer.

## Textos ao cliente

Não há catálogo (o P3 propõe-o). Os textos são constantes, com **duplicação Python/TS à mão**:
`MSG_HUMANO_A_CAMINHO`, `MSG_DEGRADADO` e `MSG_ALTERNATIVAS` existem em `nos.py` e em
`hnd_servidor.ts`. Os principais:

- `services/agr/src/kamba_agr/verticais/vendedor/nos.py:160-254` (`MSG_NAO_ENTENDI`, `MSG_CANCELADO`,
  `MSG_DIGA_O_QUE_PROCURA`, `MSG_HUMANO_A_CAMINHO`, `MSG_DEGRADADO`, `MSG_ALTERNATIVAS`, `MSG_PAUSADA`…).
- `services/worker-canal/src/hnd_servidor.ts:104-130` e `entrada.ts:280`, `:565`.
- `packages/core-ts/src/consentimento/textos.ts:20` e `:32`; o aviso de consentimento vem da tabela
  `consent_texts`, não do código.

Antes de escrever um texto: diz a acção seguinte, e confirma que o código a cumpre, com o ensaio
(P3, P10). O *hook* do P3 avisa quando defines um `MSG_*` ou `TEXTO_*` novo.
