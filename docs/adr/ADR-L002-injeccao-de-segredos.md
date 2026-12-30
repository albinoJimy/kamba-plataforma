# ADR-L002 — Mecanismo de injecção de segredos nos contentores

| Campo | Valor |
|---|---|
| Estado | Aceite |
| Data | 2026-10-11 |
| Ticket | KAM-010 — Gestão de segredos e chaves (Doppler no Piloto, interface OpenBao) |
| Âmbito | Local (ver [`README.md`](README.md)): como os segredos chegam ao processo, não que cofre se usa |
| Decisores | Executor do KAM-010 (a ratificar pelo Responsável de Segurança) |
| ADRs canónicos aplicáveis | ADR-008 (dados pessoais fora de Angola), ADR-010 (pepper no cofre), ADR-014 (licenças) |
| Substitui | — |

## Contexto

O KAM-010 manda escolher aqui uma coisa que `../tecnica/` não diz: **como é que o
valor de um segredo chega ao processo dentro do contentor**. O `../tecnica/08` §5
decide o *cofre* (Doppler no Piloto, OpenBao nos Clusters) e a *política*
(nenhum segredo em imagem, repositório, log ou *trace*; chaves por ambiente;
rotação por segredo). Não decide o mecanismo.

As duas opções que o ticket nomeia:

- **(A) variáveis de ambiente** injectadas no arranque do processo do contentor;
- **(B) ficheiros em `tmpfs`** montados no contentor e lidos pela aplicação.

A escolha não é de estilo. Decide quem pode ler um segredo depois de ele entrar
no contentor, o que acontece numa rotação, e quanta máquina é preciso operar
para que o arranque funcione. É herdada pelo KAM-013, KAM-016, KAM-030, KAM-056
e KAM-072, que o backlog mestre lista como bloqueados por este ticket.

### O que cada opção custa de verdade

| | (A) variáveis de ambiente | (B) ficheiros em `tmpfs` |
|---|---|---|
| Quem mais vê o valor | o ambiente do processo (`/proc/<pid>/environ`, legível pelo próprio UID e pelo root) e **todos os processos-filho**, que o herdam | só quem abre o ficheiro; permissões por segredo (`0400`, dono do processo) |
| `docker inspect` | mostra o que está no `environment:` do compose — por isso **nada** vai para lá (ver §4) | nunca mostra conteúdo de `tmpfs` |
| Despejo acidental | um *framework* que imprime o ambiente numa página de erro leva tudo | um `cat` deliberado leva um |
| Rotação sem reinício | **não** — o ambiente de um processo não muda depois do `exec` | sim: relê o ficheiro |
| Maquinaria para funcionar | um lançador (`doppler run -- …`) | um agente ou *sidecar* que escreva os ficheiros, e um ponto de montagem por serviço |
| Modo de falha novo | nenhum | montagem vazia ou tardia = serviço sem segredos, numa falha que se parece com «segredo ausente» sem o ser |
| Swap | não aplicável | `tmpfs` pode ir para *swap* sem `noswap` (Linux ≥ 6.4) ou sem *swap* desligado — NÃO VERIFICADO no anfitrião que ainda não existe (D1) |

## Decisão

**(A) Variáveis de ambiente injectadas no arranque do processo do contentor.**

Concretamente, nos três ambientes do Piloto:

1. O comando do contentor é embrulhado por um lançador que obtém os segredos do
   cofre e os põe no ambiente do processo filho — `doppler run -- <comando>` no
   Piloto. Em `dev`, o lançador é o próprio `.env` local.
2. Os nomes das variáveis são os que `packages/core-ts/src/secrets/env.ts` e
   `libs/py-core/src/kamba_core/secrets/env.py` definem: `KAMBA_SECRET_<ID>`,
   com `<ID>` o `id` do segredo em `ops/secrets-inventory.yaml`, e
   `KAMBA_SECRET_<ID>_ANTERIOR` para a segunda posição do anel.
3. **Nenhum valor de segredo entra num ficheiro de compose, num `Dockerfile`,
   numa imagem ou numa variável declarada no `environment:`.** O que o compose
   declara é o nome, nunca o valor; o valor nasce no lançador.
4. O **único** segredo que o anfitrião detém é a credencial de arranque do cofre
   (`doppler_service_token` no inventário). Chega ao lançador pelo mecanismo do
   anfitrião — um `EnvironmentFile` do systemd com modo `0600`, ou OIDC no CI
   (KAM-002) — e não por este mecanismo. É um segredo em vez de dezenove, e é
   essa a troca que torna (A) defensável.
5. O código **nunca** lê `process.env` / `os.environ` à procura de um segredo:
   lê pela porta `SecretProvider`. A diferença importa porque é a porta que
   garante que um segredo ausente nomeia o segredo e não o valor, e que a troca
   para (B) nos Clusters é uma implementação nova e não uma busca por `env` em
   todo o repositório.

## Justificação

**Porque não (B), que é mais seguro na folha de cálculo.** O `tmpfs` ganha nas
duas colunas que mais interessam a longo prazo — isolamento dentro do contentor
e rotação sem reinício — e perde na que decide o Piloto: **precisa de um agente
que escreva os ficheiros**, e esse agente é infra-estrutura a instalar,
monitorizar, actualizar e depurar. O `../tecnica/08` §5 rejeita o OpenBao no
Piloto exactamente com este argumento («operar OpenBao é custo que o Piloto não
suporta») e seria incoerente aceitar o custo de um agente de injecção pela porta
do lado. Um mecanismo que a equipa não consegue operar na terça-feira a seguir é
menos seguro do que um mecanismo mais fraco que funciona.

**As duas fraquezas de (A), e o que as cobre.**

*Herança por processos-filho e `/proc/<pid>/environ`.* Vale dentro do contentor,
cuja fronteira é um serviço nosso e não uma zona partilhada: quem lê o ambiente
já executa código com o UID do serviço, e nesse ponto também consegue chamar a
porta. O que fica realmente exposto é o despejo acidental — e isso é coberto pelo
*logger* com *allowlist* de campos do `../tecnica/08` §7.3 (KAM-025) e por a porta
nunca pôr um valor numa mensagem de erro, que é uma regra com teste em
`packages/core-ts/tests/secrets.contrato.test.ts`.

*Rotação sem reinício não existe.* É o custo que se aceita, e é mensurável: uma
rotação do Meta App Secret obriga a um reinício dos consumidores. O anel
`[actual, anterior]` é o que torna esse reinício seguro em vez de uma janela de
falha — o GWY aceita as duas assinaturas, e a Meta re-entrega até sete dias
(`../tecnica/evidencia/E1`), pelo que uma rotação mal sincronizada recupera. A
rotação propriamente dita é o KAM-072; a janela de 15 minutos de último valor
conhecido (`TTL_ULTIMO_VALOR_S`, *proposta*) cobre uma indisponibilidade do
cofre, não uma rotação.

## Consequências

- Os consumidores (KAM-013, KAM-016, KAM-030, KAM-056) não lêem o ambiente:
  recebem um `SecretProvider` e, em `prod`, falham o arranque se o cofre não
  responder.
- O KAM-078 (deploy) tem de passar a receita do lançador aos serviços e garantir
  que `docker inspect` de um contentor de `prod` não mostra valores. É
  verificável: `grep` de `KAMBA_SECRET_` nos ficheiros de compose devolve nomes,
  nunca valores — e o gate 9 do KAM-002 varre a imagem. Desde o §8 (KAM-260),
  o limite mede-se criando os contentores, no gate 6
  (`python -m compose_prod inspeccao`), e a receita do lançador é o ficheiro
  por serviço que o §8 descreve.
- O KAM-072 herda o reinício como parte do procedimento de rotação. Se isso se
  tornar inaceitável para algum serviço, a saída está escrita em §6.
- O `EnvSecretProvider` deixa de ser «a implementação de `dev`» e passa a ser
  **o caminho de produção**: é tratado e testado como tal.

## §6 — Quando reverter, e o que falta nesta porta

**Gatilhos para passar a (B) `tmpfs`:**

1. Um segredo que tenha de rodar **sem reinício** do consumidor. O candidato
   natural é o `pepper_contact_hmac`, se o *job* de re-chaveamento do KAM-072 não
   puder parar o CHR.
2. Um contentor que passe a correr mais do que um processo com donos diferentes —
   o momento em que «quem lê o ambiente já executa com o UID do serviço» deixa
   de ser verdade.
3. A entrada do OpenBao nos Clusters, onde o agente de injecção já existe por
   outras razões e o custo marginal de (B) cai para perto de zero.

Reverter custa: uma implementação nova de `SecretProvider` (ficheiros), o agente,
e nada no código dos consumidores. É o valor de ter a porta.

**Lacunas declaradas desta porta, para que não sejam descobertas tarde:**

- **Não há caminho de escrita.** Cunhar uma referência nova — escrever um segredo
  no cofre e receber de volta a referência opaca que a base de dados guarda — é o
  que o **KAM-016** vai precisar na troca do *code* do Embedded Signup v4. Ficou
  deliberadamente fora: nenhum serviço do Piloto escreve no cofre hoje, e uma
  porta de escrita sem consumidor é desenho especulativo. O KAM-016 acrescenta-a.
  *(Actualização, KAM-250.)* O KAM-016 acrescentou a `SecretWriter` com o
  `cunhar` (`packages/core-ts/src/secrets/escrita.ts`), só com o `OpenBaoFakeProvider`
  a implementá-la. O KAM-250 acrescenta a escrita numa referência **fixa**
  (`gravar`) e a primeira implementação sobre o Doppler, só para as chaves
  virtuais do LiteLLM — ver o §7.
- **A porta é assíncrona em TypeScript e síncrona em Python.** Do lado Node não
  há alternativa; do lado Python, torná-la assíncrona obrigava a arrastar um
  cliente HTTP para dentro de `libs/py-core`, que não tem dependências por
  decisão do ADR-L001. O AGR lê segredos ao arranque, onde bloquear é o que se
  quer, e relê com `asyncio.to_thread`.
- **A forma da API do Doppler é NÃO VERIFICADO.** Não há conta neste ticket; o
  adaptador está testado contra um transporte falso e tudo o que depende da forma
  da resposta está atrás de uma função injectável. O que falta confirmar, e onde,
  está na constante `A_CONFIRMAR` de `packages/core-ts/src/secrets/doppler.ts`.
- **A recusa de um *service token* de `staging` contra `prod` é, hoje, só do lado
  do cliente.** O provedor recusa-se a construir quando a configuração não bate
  com o ambiente. A metade que importa — o servidor recusar — exige três
  projectos reais e fica por satisfazer.

## §7 — Emenda *proposta* (KAM-250): as chaves virtuais do LiteLLM vivem num projecto Doppler próprio, e o AGR lê-as pela API

**Estado: proposta**, até o fundador a ratificar, como as outras emendas. A
escolha que ela regista já foi feita por ele, a 2026-11-24, no bloco do KAM-250
(`specs/EPIC-03_Agent_Runtime_Verticais.md`, «Decisões do fundador»): a opção 1;
recusadas a 2 (só o operador grava, e a saga do KAM-091 falha fechada em `prod`)
e a 3 (um *token* de escrita na configuração do ambiente).

**O que a (A) não consegue servir.** A chave virtual de um tenant lê-se como
`litellm_virtual_key/<tenant_id>`, que o §2 desta decisão transforma na variável
`KAMBA_SECRET_LITELLM_VIRTUAL_KEY__<tenant_id>`. Em `staging` e `prod` os
segredos chegam por interpolação do *compose*, que declara uma lista fixa de nomes
por serviço: **um nome que depende do tenant não se declara**. Até ao KAM-250 o
AGR não lia a chave de tenant nenhum, nem depois de reiniciar. E o valor não
chegava ao cofre: ninguém o escrevia.

**A excepção, e o seu tamanho.**

1. As duas famílias que o proxy emite — `litellm_virtual_key` (por tenant) e
   `litellm_screening_key` — vivem num **projecto Doppler só delas**
   (`kamba-llm-chaves`, *proposta*, com as configurações `stg` e `prd`, os *slugs* do Doppler para
   `staging` e `prod`: KAM-340), e não na configuração do ambiente.
2. Escreve-as o provisionamento (`infra/llm/chaves.py` e o passo `chave_llm` da
   saga do KAM-091), pela porta `GravadorDeSegredo.gravar(ref, valor)`, com o
   `doppler_llm_chaves_escrita`: um *token* limitado a esse projecto. Quem o
   roubar reescreve chaves de LLM, e mais nada. O gravador recusa, do lado do
   cliente, qualquer família fora das duas.
3. Lê-as o AGR **pela API**, pelo `DopplerSecretProvider`, com o
   `doppler_llm_chaves_leitura`: só leitura, só esse projecto. Era o **único** sítio
   onde um serviço lia um segredo pela API e não do ambiente, até ao §9 (KAM-332). Um tenant novo não
   pede reinício; o AGR não ganha acesso a mais nenhum segredo; e a saída para
   `api.doppler.com` passa pelo `proxy-saida`, declarada em `services/agr/egress.yaml`.
4. Em `staging` e `prod`, sem o *token* de leitura, as chaves **não** se lêem do
   ambiente: o `chamar` falha e o turno degrada. Fecha, e não abre.

**O que a emenda não muda.** Todos os outros segredos continuam na (A). A regra 5
continua: o AGR lê pela porta, e o que muda é a implementação que serve estas duas
famílias. A janela de último valor conhecido (`TTL_ULTIMO_VALOR_S`) cobre o Doppler
em baixo e não uma chave apagada. A rotação das chaves virtuais continua fora
(o *runbook* de rotação).

**O que fica NÃO VERIFICADO.** A forma da API de escrita do Doppler
(`A_CONFIRMAR_ESCRITA`, nos dois lados) e que um *service token* fica limitado ao
projecto e à configuração para que foi emitido (`E4` §2.14, em resumo). A medição
do KAM-250 usou um Doppler falso com essa forma (`docs/evidencia/KAM-250.md`).

## §8 — Emenda *proposta* (KAM-260): o valor entra no contentor por um ficheiro, e chega ao processo pelo ambiente

**Estado: proposta**, até o fundador a ratificar. A escolha já foi feita por ele,
a 2026-11-27, no bloco do KAM-260 (`specs/EPIC-08_Topologia_Operacao.md`,
«Decisões do fundador»): a opção B. Recusou a A (o CLI do Doppler em onze
imagens, e saída para a rede `data`), a C (um `SecretProvider` por ficheiro, que
reverte esta decisão sem nenhum gatilho do §6) e a D (manter o transporte e
mudar o critério do ensaio).

**O que muda nas regras 1 e 3.** O Docker grava no `Config.Env` do contentor
tudo o que o `environment:` do compose declara, já interpolado, e o
`docker inspect` mostra-o. Para que o limite das Consequências («o
`docker inspect` de um contentor de `prod` não mostra valores») se cumpra por
construção, e não por cuidado:

1. **(regra 1, emendada)** O lançador do anfitrião (`doppler run --`) escreve,
   num `tmpfs` do anfitrião, um ficheiro por serviço, com os segredos desse
   serviço e mais nenhum: `python -m compose_prod segredos --destino <pasta>`
   (`tools/compose_prod/segredos.py`), modo `0400`, com o UID do serviço como
   dono. O compose monta-o só de leitura em `/run/kamba/segredos.env`, e o
   `entrypoint:` do serviço passa por `infra/compose/lancador/lancador.sh`, que
   o carrega para o ambiente do processo e faz `exec` do comando. Sem o
   ficheiro, o contentor não se cria (`create_host_path: false`), e o lançador
   não corre o comando: fecha, e não abre.
2. **(regra 3, emendada)** O compose de `prod` declara os segredos de cada
   serviço em `x-segredos:`, com a forma do `environment:`, e **nunca** no
   `environment:`. O compose interpola o bloco, pelo que um `${…:?…}` em falta
   continua a recusar o arranque, mas um campo `x-` não chega ao contentor.

**O que fica igual.** O processo continua a ler os segredos do seu ambiente pela
porta `SecretProvider` (regras 2 e 5), sem nenhuma alteração nos consumidores.
Também não mudam os serviços, as imagens, os binários nem as saídas de rede.
A rotação continua a ser por reinício. O §7 (as chaves virtuais do LiteLLM pela
API) não muda.

**O que muda na operação, e está nos *runbooks*** (`docs/runbooks/RB-K07-rotacao-de-segredos.md`
§0). Rodar é reescrever o ficheiro e **reiniciar** o serviço: o lançador relê-o em cada
arranque. Um `docker compose up -d` sozinho não basta, porque o bloco `x-segredos` não
entra no *hash* da configuração do compose, e com só o ficheiro mudado o contentor não
se recria. A pasta é a do `KAMBA_SEGREDOS_DIR`, que o deploy define para o compose e
para o gravador: `/run/kamba/segredos` (*proposta*), num `tmpfs`. O gravador recusa
um destino vazio ou dentro do repositório, uma forma de interpolação que não segue
(`${A:+x}`, uma omissão com outra variável dentro) e correr sem `root`.

**O que fica NÃO VERIFICADO.** O `0400` com o UID do serviço como dono só se
aplica quando o gravador corre como `root` no anfitrião, e o anfitrião ainda não
existe (D1). O ensaio corre sem `root` e escreve `0444`. A chamada ao gravador
pelo deploy é do KAM-078, e com ela a ordem de arranque do anfitrião. O `tmpfs` esvazia-se
num reinício do anfitrião, e sem o ficheiro um contentor não se cria nem arranca. Fecha,
e não abre, mas os serviços só voltam depois de o gravador correr outra vez, antes do
compose. Isto não está medido: falta um anfitrião (D1). O compose de `staging` não está
no âmbito desta emenda.

## §9 — Emenda *proposta* (KAM-332): o *token* de cada WABA vive num projecto Doppler próprio, pelo padrão do §7

**Estado: proposta**, até o fundador a ratificar. A escolha foi dele, a 2026-12-09
(P1 = A), no bloco do KAM-248 (`specs/EPIC-09_Onboarding_Governanca.md`, «Decisões do
fundador»).

**O que a (A) não consegue servir**, pela razão do §7: o criptograma do *token* de
cliente lê-se como `meta_client_token/<sufixo>`, com o sufixo cunhado no Embedded
Signup e guardado na `tenant_channels.token_ref`. Um nome que depende do canal não se
declara num *compose*, e a fase `canal` do encerramento parava com `sem_segredo`.

**A excepção, e o seu tamanho.**

1. As famílias `meta_client_token` e `meta_pin_2fa` (o PIN do número, que o Embedded
   Signup cunha no mesmo cofre) vivem num **projecto Doppler só delas**
   (`kamba-meta-tokens`, decisão do fundador de 2026-12-10; `KAMBA_META_TOKENS_PROJECTO`), com as
   configurações `stg` e `prd` (os *slugs* do Doppler para `staging` e `prod`). A KEK que o abre (`kek_token_cliente`) **não**:
   fica no ambiente, e quem lê o projecto sem ela só vê criptogramas.
2. Escreve-as quem conclui o Embedded Signup, pelo `SecretWriter` (`cunhar` e
   `revogar`) sobre o `DopplerGravador` (`EscritorPeloGravador`), com o
   `doppler_meta_tokens_escrita`. O gravador recusa qualquer outra família. Nenhum
   processo de `prod` monta ainda o Embedded Signup (a rota interna dos canais do GWY
   não existe lá), pelo que o escritor fica pronto e sem chamador.
3. Lêem-nas pela API, com o `doppler_meta_tokens_leitura` (só leitura, só esse
   projecto), os processos que usam o *token*: o `onboarding-lote` (a fase `canal`) e
   o `worker-canal-consumidor`, a entrada do `worker-canal` (o MED e o aviso) e, em *staging*, o `worker-canal-hnd`.
   Pedem a configuração do ambiente pelo *slug* do Doppler (`stg`, `prd`), com que o projecto foi criado. O leitor é o `CofrePorFamilia`: a família do projecto pelo
   `DopplerSecretProvider`, e tudo o resto pelo cofre do processo. Um *token* gravado
   depois da última descarga lê-se sem esperar o TTL dela (a descarga esquece-se uma
   vez), e um *token* ausente no projecto **não** se procura no ambiente.
4. Sem o *token* de leitura, nada muda face a hoje: a família lê-se do ambiente, onde
   não está, e a fase `canal` pára com `sem_segredo` e alerta. Fecha, e não abre.

**Fora do repositório, do fundador:** criar o projecto e os dois *tokens* (feito a
2026-12-10). O *compose* de `prod` e de *staging* passa o *token* de leitura e o nome do
projecto **vazios por omissão**, com o *egress* para a API do Doppler pelo `proxy-saida`
e os manifestos de *staging* (KAM-332, por decisão do fundador de 2026-12-10); a ordem de operação está no §5 do
`docs/runbooks/offboarding.md`. Pôr o
*token* de leitura nos servidores é do fundador, e **só depois** de copiar para o
projecto os *tokens* de canal que ainda vivem no ambiente: o leitor não volta ao ambiente
para essas famílias, e ligá-lo antes corta esses canais.

**O que fica NÃO VERIFICADO.** Além do que o §7 já deixa (`A_CONFIRMAR_ESCRITA`), o
pedido que apaga um segredo (`A_CONFIRMAR_ESCRITA.apagar`): o `revogar` assume
`DELETE /v3/configs/config/secret` e aceita 200 e 404. Medido só contra um Doppler
falso que lê o texto do pedido (`packages/core-ts/tests/secrets.tokens_do_waba.test.ts`).

## §10 — Emenda *proposta* (KAM-428): em k3s, o valor chega ao Pod por um objecto do cluster

**Estado: proposta**, até o fundador a ratificar. A razão é a escolha dele de 2026-12-23: a produção corre em
k3s, como `staging`, e a opção dizia que a regra dos segredos se adapta. No cluster não há *compose*, nem um
ficheiro por serviço no anfitrião (§8, regra 1). A forma é a que `staging` já usa (linha (c) do ADR-L013):

1. **Um Secret, `kamba-prod-valores`, com uma chave por segredo.** Cada Pod monta, em ficheiros só de leitura,
   as chaves que o seu serviço lê e mais nenhuma. Nenhum valor vai no `env` do manifesto.
2. **Um molde por serviço**, versionado e sem valores, que o lançador de `prod` carrega. O processo continua a ler
   os segredos do ambiente, pela porta `SecretProvider`. Um obrigatório em falta recusa o arranque, como no *compose*.
3. **Em produção tudo vem do cofre** (projecto `kamba`, configuração `prd`). Nada se gera no nó, ao contrário de
   `staging`. Uma chave opcional sem valor existe na mesma, vazia: sem isso, a chave anterior de uma rotação
   perdia-se sem aviso.
4. **As cadeias de ligação obrigatórias montam-se no molde**, da senha de cada papel, e não vêm do cofre. A senha não se
   codifica: só pode ter letras, algarismos, `-` e `_`. Em `staging` garante-o quem a gera; em `prod` tem de o
   conferir o comando que levar os valores ao Secret, e recusar a que não servir (feito: `valores-de-prod`, KAM-574).

**O que se perde.** Um Secret do k3s fica no `etcd` (ou na base do k3s), e não num `tmpfs`. Quem lê Secrets no espaço
`kamba-prod` lê-os todos. **As três coisas que faltavam da instalação fê-las o KAM-574**: o `k3s_staging valores-de-prod`
leva os valores do cofre ao Secret, e recusa um k3s que não cifre os Secrets em repouso e um disco por cifrar; quem entra
na API do cluster está escrito em [`instalar-producao.md`](../runbooks/instalar-producao.md) §1. O `segredos`, que gera
valores no nó, continua a recusar `prod`.

**O que fica NÃO VERIFICADO.** Os manifestos de `prod` correram num cluster descartável, com valores a fingir
([`KAM-574.md`](../evidencia/KAM-574.md)), e nunca num servidor de produção.

## §11 — Emenda *proposta* (KAM-448): os segredos do Chatwoot de cada loja vivem num projecto Doppler próprio, pelo padrão do §9

**Estado: proposta**, até o fundador a ratificar. A razão é a do §9: `chatwoot_bot_token/<tenant_id>`, `chatwoot_user_token/<tenant_id>` e `chatwoot_bot_secret/<tenant_id>` levam a loja no nome, e
nenhum *compose* os declara.

1. As três famílias vivem num projecto só delas (`kamba-atendimento`, *proposta*; `KAMBA_ATENDIMENTO_PROJECTO`). Não é o dos *tokens* da Meta: o AGR precisa de um destes e de nenhum daqueles.
2. Escreve-as e apaga-as o `onboarding-lote`, com o `doppler_atendimento_escrita`: o comando que liga uma loja e a purga. O gravador recusa outra família.
3. Lêem-nas o `worker-canal-hnd` (as três) e o `agr` (só o `chatwoot_bot_secret`), com o `doppler_atendimento_leitura`. **Com ele, não se procuram no ambiente.** Sem ele, lêem-se do ambiente, como antes. O gate da activação confere por ele, e não pelo de escrita.
   Os dois guardam a última descarga e renovam-na à parte, de minuto a minuto: nenhum pedido espera pelo Doppler.
4. **Ao contrário do §9, este projecto em baixo não impede um arranque.** Ao fim de 15 minutos a passagem a uma pessoa fica por abrir e repete-se, e as vendas continuam.

**O que se perde.** Um *token* de leitura abre os segredos de todas as lojas, e os três estão lá em claro, sem uma KEK por cima, ao contrário dos *tokens* da Meta. É o que o ambiente já fazia em `staging`.
O AGR recebe o mesmo *token* que o HND, e por isso podia ler os três, embora só peça um.

**Fora do repositório, do fundador:** criar o projecto e os dois *tokens*. A ordem está em [`../runbooks/atendimento-de-uma-loja.md`](../runbooks/atendimento-de-uma-loja.md).

**O que fica NÃO VERIFICADO.** O que o §7 e o §9 já deixam sobre a escrita no Doppler.

## §12 — Emenda *proposta* (KAM-530): o `onboarding-lote` escreve as chaves virtuais do LiteLLM

**Estado: proposta**, até o fundador a ratificar. O §7 dava o `doppler_llm_chaves_escrita` ao comando `infra/llm/chaves.py`, corrido à mão, e ao passo `chave_llm` da saga, que não corria em lado nenhum.

1. Desde o KAM-530 recebe-o também o `onboarding-lote`, que cria a chave de cada loja aprovada e apaga a de uma loja desfeita. O gravador dele só aceita a família `litellm_virtual_key`: a `litellm_screening_key`, que vive no mesmo projecto, fica recusada no código.
2. É opcional no arranque. Sem ele nenhuma loja se cria, e o processo diz qual falta.

**O que se perde.** O processo passa a ter dois *tokens* de escrita (o deste e o do §11) e o de leitura do §9. O *token* abre o projecto inteiro, e a recusa da `litellm_screening_key` é só nossa: quem tomar o processo lê e reescreve as chaves de LLM de todas as lojas. A despesa continua presa ao orçamento de cada chave no proxy, mas o processo também tem a `litellm_master_key`, desde o KAM-233, que já valia mais do que isto.
