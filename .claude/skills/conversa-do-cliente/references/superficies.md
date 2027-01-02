# As superfícies do fluxo do cliente

Uma secção por superfície: o ficheiro e a linha da peça principal, o que faz, e a invariante que
mais se parte ali. Lido a 2026-12-15 na `publico/main` em `e8141ddb`. As linhas envelhecem,
por isso confirma-as antes de as citar. A lista completa dos ficheiros está no
[`../FILEMAP.md`](../FILEMAP.md), que tem as mesmas superfícies do G3.

## CHR (entrada da mensagem)

- **Principal:** `packages/core-ts/src/chr/chr.ts:347`, `Chr.tratar(evento)` (a classe está em `:299`).
- **Ordem:**
  1. Resolve o canal.
  2. Fluxo B.
  3. Matriz de estados.
  4. Contacto e conversa.
  5. Gatilho do cliente (`:481-492`).
  6. `ConsentGate` (`:502-563`).
  7. Entrega (`:567-587`): no modo `bot` vai ao AGR pela fila `agr-inbound`; noutro modo vai ao dono ou ao HND.

  O PARAR vale também em `humano` e em `dono` (`:517-519`).
- **Primeiro contacto:** o texto grava-se antes do gate (`:523-527`) e retoma-se no «Continuar» (`:545-557`).
- **Fila:** `jobId = sha256(tenant:wamid)` (`packages/core-ts/src/chr/invocacao.ts:68`). A semente é imutável: é o exemplo a seguir (I4).
- **Parte-se:** I1. Uma porta que recusa (o consentimento, a matriz) tem de deixar a mensagem com destino.

## Consentimento e PARAR

- **Principal:** `packages/core-ts/src/consentimento/consentimento.ts:309`, `ConsentGate.tratar`
  (a classe está em `:148`).
  - Decisões: `consentimento/decisao.ts:104-135`; `accaoDoAviso` em `:150`.
  - Só `seguir` e `registar_e_seguir` deixam o AGR correr (`:192`).
- **PARAR:**
  - `consentimento/parar.ts:50` (`PALAVRAS_DE_PARAR` = `parar`, `stop`). O `eParar` (`:79`) compara a mensagem normalizada **inteira**.
  - Grava `marketing`/`accepted=false` (`consentimento.ts:396-411`), confirma (`:466-468`) e põe a conversa em `pausada` (`:503-519`).
- **Textos:** `consentimento/textos.ts`.
  - `TEXTO_DO_SABER_MAIS` (`:20`).
  - `TEXTO_DA_CONFIRMACAO_DO_PARAR` v2 (`:40`).
  - `TEXTO_DO_AVISO_DE_PAUSA` (`:50`).
- **Aviso:**
  - Botões em `consentimento/contrato.ts:104`.
  - Tecto `AVISOS_ANTES_DO_HUMANO` em `:171`.
  - Repetição do aviso falhado a 1, 5 e 15 min (`:323`).
- **Parte-se:** P6, quando entra uma palavra nova numa lista sem procurar as outras.

## Modos da conversa e guarda

- **Principal:** `packages/core-ts/src/modos/transicoes.ts:112`, a `TABELA` Modo × Gatilho → Célula.
  - `transitar()` em `:243`.
  - As células podem ter `condicao` (`pausa_por_degradacao`, `:188-193`).
  - Modos em `packages/core-ts/src/chr/contrato.ts:111`; gatilhos em `modos/contrato.ts:67-78`.
- **Máquina:** `modos/modos.ts:187`, `MaquinaDeModos`.
  - Métodos: `disparar` (`:218`), `onOptOut` (`:284`), `pausarPorInactividade` (`:338`).
  - Ligações em `modos/ligacao.ts`: `passagemPelaMaquina` (`:183`), `voltaDasPassagens` (`:309`), `consentimentoPelaMaquina` (`:404`).
- **Prazos:** silêncio do dono 30 min, ou o que a loja escolheu com `KAMBA_DEFINICOES_DA_LOJA` (`SILENCIO_DO_DONO_MS`; `silencioDaLoja` em `modos/ligacao.ts`); sem humano 23 h (`:104`).
  **A `pausada` não tem prazo.**
- **Guarda:** `modos/guarda.ts:124`, `avaliar`; `suprimir` em `:235`, sem substituta.
- **Parte-se:** I2 (estado sem saída) e I3 (supressão muda). Um estado novo segue o molde do P2: prazo, texto ao cliente e destino da mensagem que chega.

## HND (passagem a humano)

- **Principal:** `packages/core-ts/src/hnd/provedor.ts:480`, `Handoff.openHandoff`.
  - Grava a linha antes de chamar o provedor, e é idempotente por `handoffId`.
  - `expirar` em `:429` (fecha como `timeout`); `receber` em `:590`.
  - Estados em `hnd/contrato.ts:37`.
- **Prazos:** `PRAZO_DA_PASSAGEM_MS` 23 h e `PRAZO_DA_ORFA_MS` 15 min (`packages/core-ts/src/modos/consultas.ts:410`, `:412`).
- **Anfitrião:** `services/worker-canal/src/hnd.ts:112`, `criarAppDoHnd`, com três rotas:
  - `/internal/handoff` (`:119`);
  - `/internal/modos/pausa` (`:143`);
  - `/hnd/callback/:tenantId` (`:176`).

  Os textos ao cliente estão em `services/worker-canal/src/hnd_servidor.ts:106-156`.
- **O `handoff_id` do AGR:** `id_estavel("handoff", thread_id:turn_id)`
  (`_handoff_id`, em `services/agr/src/kamba_agr/verticais/vendedor/passagem.py`), desde o KAM-333. O
  `handoff_seq` só conta passagens. É o D1 de 2026-12-14, fechado.
- **Parte-se:** I2, no que acontece ao cliente quando a passagem falha ou expira.

## Outbound e resposta

- **Principal:** `packages/core-ts/src/outbound/adapter.ts:215`, `Saida.enviar`. Os sete passos estão no cabeçalho (`:8-32`).
- **Janela:** `outbound/decisao.ts:65` (`janelaAberta`); `WINDOW_CLOSED` em `:170`; `JANELA_MS` em `chr/contrato.ts:124`.
- **Erros da Graph:**
  - `outbound/limites.ts:392-407` (`ACCAO_DO_CODIGO`); `vaiRepetir` em `:433`.
  - `Retry-After` em `outbound/cliente.ts:191-195`.
  - O falhado definitivo em `adapter.ts:357-368`.
- **Resposta:** `packages/core-ts/src/resposta/efeito.ts` (`efeitoDoOutbound`) e `resposta/envio.ts` (`envioPeloSaida`).
  Um desfecho que a base recusa gravar fica em `resposta/marcas.ts` (KAM-462): grava-se antes de reenviar.
  O reenvio está no `enviarUma` do `efeito.ts`, 60 s depois, ou 3 s se a Meta recusou o que a mensagem leva (KAM-680). Não se faz numa falha definitiva.
- **Parte-se:** I1 e I3. O que não sai não chega ao cliente nem a ninguém.

## Nós do AGR

- **Principal:** `services/agr/src/kamba_agr/verticais/vendedor/grafo.py:46`, `build_graph`.
  - Os nós estão em `verticais/vendedor/`, um ficheiro por etapa desde o KAM-427: `entrada.py` (`ingest`, `stt`, `guard_in`), `classificacao.py`, `pesquisa.py`, `escolha.py`, `carrinho.py`, `confirmacao.py`, `pagamento.py`, `pos_venda.py`, `orcamento.py`, `resposta.py` (`compose`), `envio.py` (`validate`, `guard_out`, `send`) e `passagem.py`. As regras de leitura estão em `leitura.py`, os textos em `textos.py` e o comum em `apoio.py`; o `nos.py` só tem a tabela dos nós.
  - Passagem: `handoff_prepare`, `handoff_wait` e `handoff_close`, em `passagem.py`.
- **Turno:** `services/agr/src/kamba_agr/turno.py:271`, `ExecutorDeTurnos`; grafos em `services/agr/src/kamba_agr/grafos.py:248`.
- **Degradação:** `services/agr/src/kamba_agr/degradacao.py:267`.
  - Textos determinísticos em `verticais/vendedor/degradado/textos.py`.
  - Uma falha de infraestrutura sobe como 503, e o job volta à fila.
- **Ids por contador (I4)**, medidos com `python .claude/hooks/padroes_e8.py --medir`:
  - `vendedor/orcamento.py`, `_id_da_oferta`: a oferta, de `turn_seq`;
  - `services/agr/src/kamba_agr/concierge/maquina.py:97`: o `draft_id`, de `turn_seq`.

  O `maquina.py:133` e o `guardas/classificador.py:92` também saem, mas já derivam do `turn_id`. Em Python, o *hook* recusa um novo, porque o `id_estavel` existe.
- **Parte-se:** I4. E também I3, quando o nó envia por baixo do guarda numa conversa que já mudou de modo.

## worker-canal

- **Principal:** `services/worker-canal/src/entrada.ts:346`, `encaminhadorDaEntrada`.
  - O «Falar com a loja» está em `modoPeloHnd` (`:481`), com o `handoff_id` de `sha256(consentimento:tenant:wamid)` (`:495-496`, semente imutável).
  - Loja ou canal suspenso: `mensagemEstatica` (`:294`).
  - Loja que não pagou a mensalidade: nada, por decisão do fundador (KAM-534). O estado da loja não muda.
- **Consumidor:** `services/worker-canal/src/consumidor.ts:205`, `efeitoDoConsumidor`.
- **Parte-se:** I1, quando a mensagem estática ou a recusa não diz ao cliente o que fazer.

## Textos ao cliente

Não há catálogo: o P3 propõe-no. Os textos são constantes, e há **duplicação Python/TS feita à
mão**: `MSG_HUMANO_A_CAMINHO`, `MSG_DEGRADADO`, `MSG_ALTERNATIVAS` e `MSG_PAUSADA`/`MSG_PAUSADA_POR_ABUSO`.
Os principais estão em:

- `services/agr/src/kamba_agr/verticais/vendedor/textos.py`;
- `services/worker-canal/src/hnd_servidor.ts:106-156`, incluindo `MSG_SEM_PASSAGEM` e `MSG_ASSISTENTE_FALHOU`;
- `services/worker-canal/src/entrada.ts:281` e `:566`;
- `packages/core-ts/src/consentimento/textos.ts:20`, `:40` e `:50`.

O aviso de consentimento vem da tabela `consent_texts`, não do código.

Antes de escrever um texto, diz nele a acção seguinte e confirma que o código a cumpre, com o
ensaio (P3, P10). O *hook* do P3 avisa quando defines um `MSG_*` ou `TEXTO_*` novo.
