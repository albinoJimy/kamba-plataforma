# MED — mídia recebida: descarga, armazenamento e URL interna

> Entregue pelo KAM-020. O bloco do ticket está em
> [`../specs/EPIC-02_Canais_WhatsApp_Handoff.md`](../specs/EPIC-02_Canais_WhatsApp_Handoff.md)
> e os nomes estão no §3.16 do
> [dicionário](../specs/02_Dicionario_de_Dados_Canonico.md) (emenda 1.24).

## 1. O que o MED é, em duas frases

Áudio, imagens e documentos chegam por `media_id` — um identificador, não um
ficheiro — e o MED é quem os vai buscar, valida, guarda no `StorageProvider`
(ADR-014) e registra. Serve o STT (KAM-036), o Catálogo AI (KAM-049), o KYC
(KAM-087) e o espelho para o Chatwoot (KAM-019), e nenhum deles vê o URL da
Meta nem a chave do objecto: vêem `media://{assetId}`.

## 2. O que o MED não pode fazer, e é por construção

**Uma imagem pode ser um comprovativo de pagamento e nunca é prova** (ADR-013).
Um cliente manda a fotografia de um depósito e o pagamento só muda de estado por
um evento autenticado do banco ou do facilitador — não por alguém, ou algum
modelo, ter olhado para a imagem.

O critério 8 pede «0 caminhos de código que alterem estado de pagamento a partir
de uma imagem», e a forma de o cumprir não é disciplina: é **não haver a
importação**. O `med.arquitectura.test.ts` lê a fonte e está escrito ao
contrário — enumera as importações que o MED tem e exige que cada uma esteja
numa lista de permissão com razão escrita. Uma lista de bloqueio passaria hoje
por o `pay/` ainda não existir, e isso não é uma garantia: é um acaso com data
de validade.

## 3. A tabela não tem o conteúdo, tem a chave dele

A `media_assets` é a primeira tabela do projecto cujo conteúdo **não está nela**.
O que ela guarda é onde o objecto está, o que é preciso para saber se já foi
tratado, e quando deve desaparecer.

| Coluna | O que é |
|---|---|
| `asset_id` | A chave, `uuid` gerado. É o que vai em `media://{assetId}` |
| `tenant_id`, `contact_id`, `conversation_id` | De quem, e de que conversa. As duas últimas por FK **composta** com o `tenant_id` |
| `wamid`, `media_id` | A origem: a mensagem e o objecto do lado da Meta |
| `classe` | `media_audio`, `media_imagem` ou `media_documento` |
| `content_type`, `size`, `sha256` | O que a **descarga** descobriu. Anuláveis até ela acontecer |
| `storage_ref` | A `ObjectKey` do KAM-011 |
| `estado` | `pendente`, `armazenado`, `rejeitado` ou `falhou` |
| `retain_until` | Quando o blob deve desaparecer. A purga é KAM-071 |
| `criado_at` | A convenção de todas as tabelas do §3 |

**Catorze colunas e não as onze do critério 1**, e as três a mais vêm do próprio
ticket: o `media_id`, porque o critério **2** pede a unicidade de
`(tenant_id, wamid, media_id)` e o critério 1 não o lista — a contagem de um não
fecha com a do outro; o `asset_id`, porque o critério 5 emite
`media://{asset_id}` e não havia chave de onde o tirar; e o `criado_at`.

### Nenhum URL da Meta cabe aqui

E não é por omissão: **não há coluna onde ele caiba.** O que se guarda é o
`media_id` (um identificador) e o `storage_ref` (a chave do nosso objecto). O
critério 3 pede um teste que percorra as tabelas à procura de padrões do domínio
da Meta, e a ausência de coluna é o que o faz passar **por construção** e não
por disciplina. O `media.bd.test.ts` percorre a tabela inteira convertida a
texto, coluna a coluna, e exige que não haja lá `http` nenhum.

## 4. A idempotência é da base, e não deixa órfãos

A `media_assets_origem_uq (tenant_id, wamid, media_id)` é o que torna o critério
2 uma propriedade da base. **Três colunas e não uma:** o `wamid` sozinho não
chega, porque uma mensagem pode trazer mais do que um objecto; o `media_id`
sozinho também não, porque é do lado da Meta e nada nos garante que não se repita
entre mensagens.

**E a linha escreve-se ANTES de falar com a Meta.** Os três valores da chave vêm
todos da mensagem, pelo que a linha se pode escrever sem gastar uma chamada: o
segundo chamador perde o `ON CONFLICT` e **não descarrega**.

> É o contrário do `ensureAccount` do HND (KAM-019), que precisava de
> identificadores que só a criação no provedor devolve — e que por isso deixa
> recurso **órfão** numa corrida, contado e registado porque não há como o
> evitar. Aqui não há órfão possível: o pior que sobra é uma linha em `pendente`,
> que é nossa e que a purga do KAM-071 vê.

É o `pendente` que o consegue, e ele **não está no ticket**: o critério nomeia
`rejeitado` e `falhou`, e este valor entrou porque sem ele a reserva não podia
existir.

### A assimetria com a `0011`, e é deliberada

A `handoff_accounts_conta_uq` recusa a mesma conta do provedor em dois *tenants*;
a `media_assets_origem_uq` **aceita** o mesmo `(wamid, media_id)`. A diferença
não é descuido:

- uma **conta** no provedor é um recurso compartilhável por erro, e dois
  *tenants* a apontar para ela era uma PME a ler as conversas da outra;
- um **`wamid`** é emitido pela Meta por mensagem, e duas PMEs com o mesmo valor
  é uma colisão do lado dela — recusar a segunda fazia a nossa base perder uma
  mensagem por um defeito que não é nosso.

Há um teste para cada sentido, e o do «aceite» existe para que apertar a
unicidade **falhe ali**, em vez de perder mensagens em produção.

## 5. A ordem dos sete passos

```text
1. traduz o `wa_type` em classe          — sem classe, nada do resto faz sentido
2. RESERVA a linha em `pendente`         — e é aqui que a idempotência acontece
3. resolve o `media_id` num URL          — a Meta, primeira de duas chamadas
4. descarrega os bytes                   — a Meta, e é a que pode falhar
5. corre a *allowlist* no tipo REAL      — e não no anunciado
6. `put` no armazenamento                — o objecto, com a chave do tenant
7. marca `armazenado` com o que se soube — content_type, size, sha256, ref
```

**O passo 5 corre no tipo da resposta.** Um `image/png` que o webhook anuncia e
que chega como outra coisa é exactamente o caso que a *allowlist* existe para
apanhar; o anúncio serve só para recusar cedo e poupar a descarga.

**O passo 6 vem antes do 7.** Se o `put` falhar, não há `storage_ref` e a linha
fica em `pendente` — recuperável. Ao contrário, a linha dizia `armazenado` e
apontava para um objecto que não existe, e o consumidor pedia `signUrl` de nada.
A `media_assets_armazenado_ck` impede essa linha de existir, mas a ordem é o que
impede a tentativa.

## 6. A *allowlist*, e os números que são *proposta*

| Classe | Tipos | Máximo |
|---|---|---|
| `media_audio` | `audio/ogg`, `audio/ogg; codecs=opus`, `audio/opus` | 16 MiB |
| `media_imagem` | `image/jpeg`, `image/png`, `image/webp` | 5 MiB |
| `media_documento` | `application/pdf` | 20 MiB |

**Os números todos aqui são *proposta*, e a razão não é cautela: a API de mídia
da Meta não tem evidência nenhuma.** O
[`E1`](tecnica/evidencia/E1_Meta_WhatsApp.md) não tem a página de referência e
**nem a lista como omissão** — não há limite de tamanho por tipo, nem tempo de
expiração do URL, nem o fluxo de duas etapas confirmado, nem os códigos de erro.

**Onde calibram:** no primeiro contacto com a API real, que é `ext:KAM-101`
(perguntas escritas à Meta) e `ext:KAM-102` (App Review). Até lá, um limite nosso
mais apertado do que o dela é inofensivo — recusa cedo o que ela recusaria tarde;
um mais largo é que faz uma descarga morrer a meio depois de gastar banda. E vão
em **configuração** e não num literal, pela razão que o KAM-015 escreveu para a
versão da Graph.

**Só PDF em documentos**, e a estreiteza é a defesa: a análise de malware e de
conteúdo activo «não consta de `docs/tecnica/`» (bloco do ticket) e fica para o
modelo de ameaças (KAM-065). Aceitar `.docx` era aceitar macros sem ter quem as
inspeccione.

### O `sticker` é imagem

Do ponto de vista do armazenamento e da retenção, um *sticker* é uma imagem. Uma
quarta classe multiplicava a política de retenção do KAM-071 sem mudar nada, e a
lista de classes é do **primeiro consumidor** — o §3.11 di-lo por escrito.

### Rejeitado e falhou são dois estados

E a diferença é operacional: um `rejeitado` (tipo ou tamanho) pede ao cliente
outro formato e nunca melhora sozinho; um `falhou` (três tentativas sem sucesso)
é do nosso lado ou do da Meta e pode ser retomado. Juntá-los fazia o painel
mandar a PME pedir outro ficheiro quando o problema era nosso.

## 7. O URL interno, e o X-08

O TTL é o `TTL_MAXIMO_S` da porta do KAM-011, que é **300 s** — o mesmo número
que o critério 5 pede («≤ 300 s») e que o `tecnica/08` §3.8 fixa («TTL ≤ 5
min»). **Não se escreve 300 no MED**: lê-se de lá, para que mudar o limite seja
um sítio e não dois.

**E o X-08 não é uma verificação nossa.** A chave leva o *tenant* no primeiro
segmento e é a porta que levanta `ChaveForaDoTenantError` ao assinar uma chave
fora do *tenant* do `ctx`. Isso é mais forte do que um `if` nosso, porque a porta
tem bateria de contrato própria que corre contra **três** alvos, incluindo um
SeaweedFS real.

São duas fechaduras e as duas contam: a RLS não deixa **ler** a linha de outro
*tenant*, e se deixasse a porta não a assinaria. Há um teste para cada uma.

## 8. A retenção do áudio conta da criação

O critério 7 diz «`retain_until` = criação + 24 h» e o `tecnica/08` §7.5 diz
«apagar o blob após sucesso (alvo ≤ 24 h; limite de erro 72 h)». **Fica a do
critério, e é a única leitura auto-consistente:** contar da transcrição faz o
prazo **nunca chegar** quando a transcrição nunca tem sucesso — que é
precisamente o caso em que o áudio não devia ficar.

**A imagem do dono não leva prazo curto** (a de um cliente leva: §12). «Fotos de produto vivem enquanto o catálogo
viver», diz o bloco; inventar aqui um prazo era apagá-las sem ninguém decidir. A
política de retenção por classe é do KAM-071.

O gancho `onTranscribed(asset)` **agenda** e não apaga: a purga é KAM-071. O que
o MED promete é que o gancho corre com a chave certa — sem ela, quem purga não
sabe o que apagar.

## 9. As três métricas, e o que a do tempo não dá

| Métrica | Tipo | Etiqueta |
|---|---|---|
| `media_bytes_total` | *counter* | `classe` (três valores) |
| `media_rejected_total` | *counter* | `motivo` (lista fechada de três) |
| `media_download_ms` | *gauge* | nenhuma |

**Nenhuma leva identificadores.** A gramática de uma etiqueta é
`^[a-z][a-z0-9_]{1,62}$`, mas a razão não é a gramática: é a cardinalidade. O
`OBS-I` de [`seguranca/ameacas_stride.md`](seguranca/ameacas_stride.md)
proíbe-o, e um contador por *tenant* multiplica as séries pelo número de PMEs. E
a `media_bytes_total` leva a **classe** e não o `content_type`: três valores
contra uma lista que cresce sempre que a *allowlist* cresce.

**A `media_download_ms` não dá percentis.** É um *gauge* com o último valor, pela
mesma razão que o `gwy_enqueue_ms` do GWY escreveu: o formato de exposição do
Prometheus tem histogramas e estas bibliotecas não os implementam (ADR-018,
observabilidade leve no Piloto). O sufixo `_ms` do nome que o ticket fixa convida
a ler isto como uma distribuição, e **não é**. A agregação contínua é KAM-080.

**E mede-se mesmo quando a descarga falha**, de propósito: uma descarga que
demora e falha é o sinal mais útil que esta métrica dá, e medir só os sucessos
fazia um painel verde num dia em que nada chegou.

## 10. Como correr

Nesta máquina não há `make`, `node` nem `pnpm` no `PATH`.

```bash
# As três baterias do gate 4 (funções puras, a fonte e as portas)
MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd -W):/repo" -w /repo/packages/core-ts \
  node:24.21.0-trixie-slim@sha256:173f125896c3b47ddf056734c7ea789d04595a6a08769a8f78e0df642781fb66 \
  sh -c 'node --test tests/med.*.test.ts'
```

```bash
# O gate 8: as três baterias **e** o ensaio de base, com a cobertura
.venv/Scripts/python.exe db/gate_bd.py --suite tests_media
```

```bash
# O esquema e o downgrade da 0012
.venv/Scripts/python.exe db/gate_bd.py --suite tests
```

## 11. O que não está aqui, e tem dono

| O que falta | De quem é |
|---|---|
| A transcrição do áudio (STT) | KAM-036 |
| A leitura das imagens (Catálogo AI) | KAM-049 |
| O KYC a partir de documentos | KAM-087 |
| **A purga do blob**, e a política de retenção por classe | KAM-071 |
| O *crypto-shredding* por DEK de contacto | KAM-070/071 |
| A análise de malware e de conteúdo activo | KAM-065 (modelo de ameaças) |
| A remoção de EXIF/GPS da foto do dono (a do cliente faz-se: §12) | **Atribuída ao MED pelo `tecnica/03` §8.2**, e nenhum critério deste bloco a pede; o KAM-049 repete-a. Não se fez, e a decisão de onde vive é de quem aprova emendas — dívida **64** |
| O consumidor da fila que entrega ao Chatwoot | KAM-025 |
| O registo `X-08` em código (`registerCase`) | KAM-066 |
| **Os números da *allowlist*** | `ext:KAM-101` e `ext:KAM-102` — a API da Meta |
| A **deduplicação por conteúdo** (`sha256` por *tenant*), e a contagem que a acompanha | **ninguém**: os *Detalhes Técnicos* pedem-na como «opcional» e não está feita. Não há índice por `sha256` nem consulta que o procure |
| O **antivírus** e os *parsers* sem privilégios | **em dívida**: o `tecnica/08` §4.2 exige-os para o MED por escrito, e este ticket só entrega a estreiteza da *allowlist* |
| O limite de tamanho **antes** de materializar os bytes, quando a Meta não anuncia o tamanho | `ext:KAM-101` — saber se ela o anuncia |
| Uma coluna de **motivo** da rejeição, para a repetição responder a frase certa | ninguém: o critério 4 não a pede |

## 12. A imagem de um cliente (KAM-384)

Atrás da `KAMBA_IMAGEM_DO_CLIENTE`, desligada. É dado pessoal, e por isso difere da do dono:

| O que | A do dono | A do cliente |
|---|---|---|
| Prazo | nenhum: é a foto do catálogo | **90 dias** desde a recepção (*proposta*, a confirmar por parecer, KAM-104) |
| Tipos | JPEG, PNG, WebP | só JPEG e PNG, que são os que se sabem limpar |
| Metadados (EXIF, GPS, textos) | ficam no objecto (dívida 64); saem ao publicar no catálogo | **saem antes de guardar**; se a imagem não se percorre até ao fim, não se guarda |
| Tentativas à Meta | três | uma, com 5 s por pedido, porque a fila da entrada espera |
| Armazenamento em baixo ou lento | o *job* repete | espera 5 s, e a mensagem segue sem a imagem |

O prazo e a chave do objecto ficam na linha **desde a reserva**: se o processo cair entre guardar o objecto e marcar a linha, a purga
encontra-o na mesma. E a marcação nunca alonga um prazo: um pedido de apagar que chegue durante a descarga continua a valer. Se a purga já
tiver levado a linha, o MED apaga o objecto que acabou de escrever.

**O que não está provado.** A cifra em repouso do armazenamento está provada só fora de `staging` ([`evidencia/KAM-566.md`](evidencia/KAM-566.md)), e o
`tecnica/08` pede-a para conteúdo de conversas: verifica-se antes de ligar a flag em produção. O que a imagem mostra não se analisa:
um documento de identidade ou uma terceira pessoa ficam guardados como qualquer outra. Não há tecto de imagens por contacto.

**Antes de ligar em produção**, da revisão de privacidade de 2026-12-25 (o jurídico, a confirmar por parecer):

1. **A purga tem de correr.** O `retencao-e-purga` está suspenso em `prod`. Sem ele, os 90 dias e o pedido de apagar não apagam nada.
2. **A imagem tem de servir para alguma coisa.** A que é um comprovativo vê-a o dono (§12.1). As outras ninguém as vê: nem o assistente, nem
   o colega no Chatwoot. Até haver a imagem na passagem a uma pessoa, guardá-las 90 dias não tem finalidade.
3. **A legenda fica na `agent_messages`**, como qualquer texto do cliente, e sai com ela aos 91 dias (KAM-564).
4. O aviso ao cliente e o «Saber mais» não falam de imagens nem do prazo, e a pergunta antes de apagar os dados não as menciona.
5. A cifra em repouso por medir em `staging` (KAM-566), um tecto de imagens por contacto, e o antivírus do `tecnica/08` §4.2.
6. A exportação ao titular não inclui as imagens nem o diz, e nenhum processo aplica ainda o `privacy.erasure_requested`.
7. ~~Uma retenção legal perdia as imagens quando o contacto se fundia noutro.~~ Corrigido no KAM-570: segue as fichas que se juntam.
8. O parecer do KAM-104: fundamento, prazo, documentos de identidade, terceiros, e se quem já aceitou tem de aceitar outra vez.

### 12.1 O comprovativo de transferência (KAM-402)

Atrás da `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA`, desligada, e só com a de cima. **O ficheiro nunca é prova** (ADR-013): fica à vista da loja,
que confirma com o valor que viu na app do banco.

- **Um PDF só se guarda com uma transferência por pagar.** Até 5 MiB (*proposta*), com a marca `%PDF-` no princípio, e com o prazo de 90 dias da
  imagem. O nome do ficheiro não se lê nem se guarda.
- **Uma fotografia mandada como documento é uma imagem**, com a limpeza dos metadados e os limites dela.
- **Uma descarga que falhou repete-se fora da fila da entrada**, na `med-recuperar`: oito tentativas, a dobrar desde 30 s (*proposta*), cerca
  de uma hora. Só para quem tem uma transferência por pagar. O cliente não espera: a resposta diz que o ficheiro ainda não ficou guardado e que a loja o pode pedir outra vez. Se a fila
  não a aceitou, ou ao fim de três horas, o painel diz que não chegou.
- **O dono abre-o no painel, pela página do pagamento.** A credencial do painel só grava, e por isso é o `onboarding-lote` que lê, e só um
  ficheiro junto a uma cobrança daquela encomenda, daquela loja e dentro do prazo. A imagem abre sozinha e sem poder correr nada; o PDF descarrega-se.

**Limites.** Os metadados de um PDF (autor, programa, datas) ficam, porque nada aqui os sabe tirar. Um PDF pode trazer conteúdo activo, e não há
antivírus: por isso não se abre no navegador. À última tentativa falhada o cliente não é avisado, e o painel diz ao dono que o peça. Um ficheiro
fora do passo do pagamento que não seja um comprovativo fica guardado na mesma, porque ninguém olhou para ele.

**Antes de ligar em produção**, além da lista de cima: o parecer do KAM-104 cobre também o PDF, que traz o nome, o IBAN e às vezes o saldo de
quem pagou (a confirmar por parecer).

**Ordem de instalar:** a migração, o `worker-canal-entrada` e o `onboarding-lote`, o `onboarding-web` (com a `KAMBA_CONFIRMAR_NO_PAINEL`, porque
o ficheiro abre-se na página do pagamento) e o `agr` no fim, que é quem convida a mandar. Desliga-se ao contrário.

**Por verificar:** a repetição na `med-recuperar` com a fila verdadeira; os ensaios usam uma de imitação. Um PDF do telefone, guardado e aberto no painel.

## 13. Controlo de versões

| Versão | Data | Alteração |
|---|---|---|
| 1.0 | 2026-10-21 | Criado pelo KAM-020. |
| 1.1 | 2026-10-21 | **Depois da revisão adversarial, que trouxe vinte e nove achados.** O que esta versão corrige em prosa: «a análise de malware não consta de `tecnica/`» era **falso** (o `08` §4.2 tem antivírus e *parsers* sem privilégios para o MED); «a remoção de EXIF/GPS … registado nas dívidas» apontava para uma linha que não existia, e agora é a 64; e o §11 ganha quatro linhas do que **não** está feito e não estava declarado — a dedup por conteúdo, o antivírus, o limite antes de materializar, e a coluna de motivo. |
| 1.2 | 2026-12-25 | KAM-384: a imagem de um cliente, com prazo, sem metadados e com apagamento (§12). |
| 1.3 | 2026-12-25 | KAM-402: o PDF e a nova tentativa de descarga de um comprovativo, e quem o lê (§12.1). |
| 1.4 | 2026-12-28 | KAM-564: a `inbound_events` passou a ter purga (§12). |
| 1.5 | 2026-12-28 | KAM-570: a retenção legal segue as fichas juntas (§12). |
| 1.6 | 2026-12-28 | KAM-566: o §12 diz o que está provado da cifra em repouso. |
