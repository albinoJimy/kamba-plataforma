# Deploy por `release.lock`, *rolling* e reversão — procedimento de *release*

| Campo | Valor |
|---|---|
| Ticket | KAM-078 (`../../specs/EPIC-08_Topologia_Operacao.md`) |
| Âmbito | O caminho `merge → imagem assinada → staging → smoke → aprovação → produção rolling → verificação → tag`, e o que fazer quando a reversão automática não chega |
| Estado | **O deploy em `staging` corre, à mão, contra o nó k3s** (§3.1, medido a 2026-12-06). O resto é proposta: o gatilho automático é a opção C do §6.3, decidida a 2026-12-09 e por fazer (KAM-328); `prod` fica preparado e sem deploy (decisão do fundador de 2026-12-06); e o *smoke* com o número de teste espera o que o §5 diz |
| Fontes | `../tecnica/09_Topologia_Operacao_Escala.md` §6 e §7; `../../specs/01_Engineering_Standards_e_Handoff.md` §4 (gates 14 a 18) |
| Ferramenta | [`../../tools/release/`](../../tools/release/) — `python -m release <comando>` a partir de `tools/` |

> **Cada comando abaixo diz se correu, e contra quê.** «Correu na árvore» quer
> dizer que correu neste repositório, sem *host*. «Correu em `staging`» quer dizer
> que correu contra o nó k3s de `staging`, pelo túnel do operador.

---

## 1. O caminho

| Passo | Gate | O que decide | Comando | Correu? |
|---|---|---|---|---|
| *Build* por *digest* | — | cada serviço `build:` do compose de produção tem um `@sha256` | o *pipeline* escreve `ci/release/construidos.json` | **não existe** |
| `release.lock` | — | o lock tem um *digest* por serviço, sem buracos | `make release-lock` | na árvore: **recusa**, 15 serviços `build:` sem *digest* |
| Imagem | 14 | *digest*, SBOM, `cosign verify`, crítica sem *waiver* | `make ci-14` | só nos ensaios |
| *Staging* + *smoke* | 15 | a guarda primeiro; depois 20 execuções, p95 ≤ 15 s; `paga` ≤ 60 s | `make smoke-guarda` | só nos ensaios |
| Aprovação | 16 | por cada PR da release, 2 revisores com escrita se é de dinheiro, segurança ou isolamento | `make ci-16 PR="<n> <m> ..."` | na árvore, contra o #275: **recusa**, 0 de 1 |
| *Rolling* | 17 | uma réplica de cada vez; reversão automática | `python -m release staging` (§3.1) | **em `staging`**, §3.1 |
| Verificação | 18 | `/healthz`, taxa de erro, idade da fila < 2 min, sonda externa | entra no `tag` | só nos ensaios |
| *Tag* | 18 | SemVer, lock e SBOM arquivados, só com verificação verde | `python -m release tag ...` | só nos ensaios |
| *Lint* do *pipeline* | 18 | nenhum gate saltado sem ADR, aprovação ou *waiver* | `make ci-18` | na árvore: **1 achado**, §6.2 |

## 2. Antes do deploy: o lock

O `release.lock` é a lista de *digests* que se implanta, e gera-se **antes** do
deploy (o deploy é por *digest*). A *tag* SemVer só vem depois da verificação
pós-deploy — é a resolução do Contexto do bloco para a divergência entre o doc 09
§7 e o §4.

```sh
make release-lock KAMBA_COMMIT_SHA=<sha de 40> RELEASE_CONSTRUIDOS=ci/release/construidos.json
cd tools && python -m release --root .. lock diferencas ../ci/release/release.lock <lock anterior>
```

Ler o `diferencas` antes de avançar: é a lista exacta do que muda em produção. Um
serviço que muda e que ninguém esperava é para parar.

## 3. O *rolling*

Uma réplica de cada vez, por construção (`rolling.rolar`): **esvaziar →
implantar → esperar `/healthz` e métricas → retomar → a seguinte**. O GWY e os
*workers* têm duas réplicas; o prazo para ficar saudável é 60 s (*proposta*, o
mesmo da paragem graciosa). Só os serviços cuja imagem mudou entre os dois
locks são tocados.

### 3.1 Em `staging`, no k3s

O deploy é o do `k3s_staging aplicar` (as mesmas travas, a base primeiro e a pilha
depois, cada imagem nossa por *digest*), chamado pelo `release`, que lhe acrescenta a
reversão:

```sh
cd tools && python -m k3s_instalacao imagens --ambiente staging --ligar 127.0.0.1:<porta> --juncao <pasta>
cd tools && python -m release --root .. staging --ambiente staging --kubeconfig <ficheiro> --contexto <nome>     [--espera <s>] [--sonda https://<anfitrião de staging>/healthz]
```

O *kubeconfig*, a pasta da junção e o anfitrião ficam fora do repositório; chega-se à
API e ao registo por um túnel (`ssh -L <porta>:127.0.0.1:6443 -L <porta>:<IP do nó>:5000`:
o registo responde no endereço do nó, e não no `127.0.0.1` dele).

**O *rolling* é o do próprio k3s.** Os serviços com duas réplicas (o `gwy`, o `agr` e os
*workers* de canal com duas) são `RollingUpdate` com `maxSurge` e `maxUnavailable` de 25%,
que com duas réplicas dá **uma réplica nova de cada vez e zero indisponíveis**: o
controlador sobe uma, espera pela sonda de prontidão (o `/healthz`), e só então manda
`SIGTERM` a uma antiga, que tem o `terminationGracePeriodSeconds` (30 s) para esvaziar.
Uma réplica nova que nunca fica pronta **nunca recebe tráfego**, e as antigas continuam a
servir. Os de uma réplica são `Recreate`: param, e voltam na imagem nova. Há cinco excepções. Uma é o
`com` (KAM-459, `SOBREPOEM` no `tools/k3s_staging/gerar.py`): sobe um novo antes de parar o
antigo, que atende mais 10 s depois do `SIGTERM` (*proposta*) e acaba os pedidos a meio dentro dos mesmos 30 s.
A segunda é o `gwy-canais` (KAM-515), que faz como o `com` e tem 180 s para acabar os pedidos a meio.
A terceira é a entrada pública, o `proxy-tls` (KAM-490): o mesmo, com os 10 s num `preStop`, e o novo só fica pronto quando a rede
dele já responde. Um `Caddyfile` que não carregue deixa o Pod novo em `CrashLoopBackOff` e o antigo a servir, e a reversão repõe o
ficheiro das rotas antes dos Deployments. A quarta é o `onboarding-web`, o painel e o registo (KAM-521): faz como o `com`, e só abre a
porta depois de a base lhe responder. O `onboarding-lote` e o `onboarding-provisionamento`, que correm as tarefas, continuam a parar. A quinta é o `litellm` (KAM-567): o antigo atende enquanto o novo arranca, que em `staging` já passou de dois minutos. A
instalação espera 360 s por ele (decisão do fundador de 2026-12-31): se vier avariado, a reversão passa dos 300 s, com o antigo a atender.
Um serviço cuja imagem, molde e valores não mudaram não é trocado: o Chatwoot só pára, e o
LiteLLM só se troca, quando a versão, a configuração ou os segredos deles mudam.
Os serviços que respondem por HTTP têm também uma sonda só de arranque (KAM-469), de 3 em 3 s até à primeira
resposta; depois vale a de prontidão, de 30 em 30 s. Se um contentor não responder em 15 minutos, o k3s
**reinicia-o**: um `restartCount` a subir de 15 em 15 minutos é um serviço que não chega a arrancar.

**A reversão.** Antes da primeira escrita, o `release` guarda a revisão e o modelo do
Pod de cada Deployment, e o modelo de cada `CronJob`. Se um serviço não fica pronto em
`--espera` segundos (120 por omissão, e não os 900 do `aplicar`: com os 900, a release
inválida ficava no ar mais do que o tecto), se o `aplicar` levanta depois de escrever, ou
se a verificação pós-deploy falha (todos prontos e actualizados, e a sonda de fora a 200),
repõe a revisão de antes de cada Deployment cujo **modelo** mudou (`rollout undo
--to-revision`), o modelo de antes, inteiro, de cada `CronJob` (um *JSON patch*
`replace`: um *merge patch* deixava as chaves novas), retira cada `CronJob` que a release
trouxe, e espera que os Deployments fiquem prontos. Compara-se o modelo e não a
anotação da revisão, que o controlador escreve depois. Antes da primeira escrita, um `Job`
descartável (`pre-puxar`) traz ao nó as imagens novas da release e é apagado no fim (KAM-422);
se não acaba em 15 min (*proposta*), nada se escreve e o desfecho é `prepull_falhou`: a release não
se repete sozinha e não há alerta; vê-se o registo do Pod do `puxar` (a imagem que não se puxou) e
um commit novo na `main` volta a tentar. A reversão por `rollout undo` deixa as sondas antigas ao
gestor `kubectl`; por isso, antes de cada `apply`, o `aplicar` troca por JSON patch a sonda que
muda de tipo, que o `apply` sozinho juntaria à nova (KAM-423). O `rollout status` de cada Deployment
espera 120 s por réplica, porque o *rolling update* troca um Pod de cada vez (KAM-424); com isso, um só
Deployment de duas réplicas que falha já faz a reversão passar dos 300 s, e o `dentro_do_prazo` di-lo. Cinco
desfechos: `prepull_falhou`, `implantado`,
`revertido`, `reversao_falhou` (um Deployment novo sem anterior, uma reposição que falha
ou não fica pronta) e `falhou_antes_dos_servicos` (nenhum Deployment nem `CronJob` mudou;
o `aplicar` pode ter corrido passos da base e tirado a marca `base-preparada`, o que se lê
no registo dele). Mede da escrita dos
serviços ao fim da reversão; o tecto é 300 s (*proposta*). Não repõe a base: as
migrações são *expand*, e o que a reversão prova é que a versão anterior corre contra o
esquema novo. Repõe primeiro os `ConfigMap` que a release mudou (KAM-490, KAM-560): os moldes dos segredos,
os ficheiros dos serviços e o lançador. O `rollout undo` não os traz, e um molde novo que peça um nome a que o Deployment anterior não
tem acesso não o deixa arrancar. Os `Service` e as políticas de rede não se repõem. Um serviço que a release trouxe de novo não tem
para onde voltar: fica no cluster, e o desfecho é `reversao_falhou` mesmo com todos os outros repostos.

**O `segredos` completo só se corre com a release dele já `implantado`** (KAM-446). Ele reescreve o Secret só com as chaves que a árvore de quem o corre conhece; uma chave que a
versão anterior ainda monte desaparece, e um Pod dela não arranca, nem na reversão. Para voltar a uma versão que pedia uma chave a mais (o `KAMBA_COMMIT_SHA`, antes do KAM-446),
corre-se primeiro o `segredos` dessa árvore. Com `--so` nada desaparece.

**Medido no nó, a 2026-12-06.** O deploy da `main` (`ddde0ed2`): `implantado`, 28
serviços prontos, 4 *jobs* agendados, a sonda de fora a 200, em 6 min 22 s (quase todo
nos passos da base). Uma release deliberadamente inválida — o `gwy` com a imagem do
`onboarding-web`, que existe no registo e não tem o programa dele —: `revertido` para a
revisão de antes em **193 s**, sem intervenção; as duas réplicas antigas do `gwy`
ficaram prontas o tempo todo, e uma sonda a `/healthz` pela borda, uma leitura a cada 4 s, aproximadamente, deu 120
de 120 a 200. Depois, 29 Deployments prontos e zero reinícios.

**Durante o *rolling*, não se implanta à mão.** Uma segunda pessoa a mexer numa
réplica tira a garantia de «uma de cada vez», que é o que permite ao AGR
reexecutar nós sem efeito duplicado.

**A consola do servidor não se actualiza com a instalação.** O `kamba-breakglass`, por onde se decidem os pagamentos retidos, é um
ficheiro do servidor e não uma imagem. CONFIRMADO em `staging` a 2026-12-30: com a release `793c599bb` instalada, a consola era a de 2026-12-29, sem
os comandos de quatro tickets. Quando uma release mexe no `infra/modules/host-base/kamba_breakglass.py`, quem administra o servidor corre
outra vez o [`acesso-de-excepcao.sh`](../../infra/k3s/instalacao/README.md), da árvore instalada e **com a lista completa das chaves**: ela substitui a anterior.
Cada instalação diz se está atrasada: `consola do servidor: a desta release`, ou um `AVISO` com o que se corre (KAM-613). Só o sabe de uma consola
posta desde esse ticket; de uma anterior avisa sempre. Em produção o guião é outro: [`instalar-producao.md`](instalar-producao.md) §8.

**Que serviços uma chave nova reinicia** (KAM-610). Só os que a lêem. Cada chave tem um número, no `ConfigMap` `kamba-staging-valores-nomes`,
que sobe quando o valor muda; um serviço troca-se quando sobe o de uma das que lê. Se o registo faltar ou vier de uma versão
anterior, trocam-se todos. O `trocar` (KAM-577) reinicia ele próprio quem lê a chave, e a instalação seguinte não o repete. Ficam de fora o `postgres` e a
fila, que não precisam. Quem mexer no
Secret à mão reinicia também à mão: o número não sobe sozinho.

## 4. A reversão

### 4.1 Automática

Se uma réplica não fica saudável no prazo — ou se a plataforma rebenta a meio de
esvaziar, implantar ou retomar —, o `rolar` repõe a imagem do lock anterior nas
réplicas que já mudou, incluindo a que falhou, pela ordem inversa e uma de cada
vez. **Pára na primeira réplica que não volta**: continuar obrigava a esvaziar
réplicas que estão a servir, e com duas réplicas isso pode deixar o serviço a
zero. As que ficam por repor continuam na imagem nova **e a servir**. Mede quanto
demorou, desde que se esvaziou a réplica que falhou; o tecto do critério é
5 min (*proposta*). Três desfechos:

| Desfecho | O que quer dizer | O que fazer |
|---|---|---|
| `implantado` | todas as réplicas na imagem nova e saudáveis | seguir para a verificação pós-deploy (§1) |
| `revertido` | voltou ao lock anterior sem intervenção | **não** tentar outra vez a mesma release; abrir o achado com o registo do `rolar` |
| `reversao_falhou` | uma réplica não voltou saudável, ou um serviço novo não tinha para onde voltar; a reversão parou aí | §4.2, agora |

### 4.2 Quando a reversão automática não chega

É P1. **Não se volta a correr o `rolar`**: o estado é misto, e uma segunda passagem
calcula as diferenças contra um lock que já não descreve o que está a correr.

1. Ler o registo do `rolar` (`reposicao-falhou <réplica>`, `sem-anterior <réplica>`,
   `excepcao ...`). Ele diz que réplicas estão em que imagem, e onde a reversão parou:
   as que vêm **antes** dessa linha na ordem inversa ainda estão na imagem nova.
2. Para cada réplica listada, reimplantar à mão a imagem do lock anterior, **pelo
   *digest*** que está no ficheiro, e não por etiqueta. Em `staging`, o registo do
   `release staging` diz a revisão de antes de cada Deployment (`repor deployment/<nome>
   na revisao <n>`), e o comando é `kubectl rollout undo deployment/<nome>
   --to-revision=<n>` com o *kubeconfig* do operador. Num *host* sem controlador
   **não existe** — depende do adaptador (§7).
   Se o registo disser `reposicao-falhou configmap/<nome>`, repõem-se esses **antes** do `undo`: um `ConfigMap` não tem
   revisões, e o registo só traz os nomes. Os `<serviço>-segredos` não têm valores e estão no
   `infra/k3s/staging/manifestos/<serviço>.yaml` do commit anterior. Aplicam-se com
   `kubectl apply --server-side --force-conflicts --field-manager kamba-staging`, e o Pod recria-se.
3. Se a réplica não arranca nem com a imagem anterior, o problema não é a release:
   é o *host*, a base ou um segredo. RB-K08 para a base, RB-K07 para segredos.
4. Fechar com o *post-mortem*, e com o *lock* que ficou a correr escrito nele.
5. O alerta `reversao_falhou` fecha-se sozinho na primeira instalação do *job* que acabe em `implantado` (KAM-562). Um conserto
   à mão não o fecha, nem um `release staging` corrido fora do cluster, que não chega ao Alertmanager: sem instalação nova, apaga-se 24 h depois de aceso. Se o registo dela disser
   `o alerta reversao_falhou nao se fechou`, a release está bem e o alerta fica até à instalação boa seguinte ou às 24 h.

## 5. O *smoke* e a guarda

A guarda (`smoke.guardar`) corre **antes** de qualquer envio, e não há caminho do
*smoke* que envie sem passar por ela. Aborta quando:

- o ambiente alvo é `prod`, ou o `meta.modo` dele é `producao`, ou não está declarado
  em `infra/envs/<ambiente>/env.yaml`;
- o projecto de segredos é o de `prod` (lido do `infra/envs/prod/env.yaml`), ou não é
  o que o próprio ambiente declara — comparados sem maiúsculas nem espaços;
- o número (comparado pelos últimos nove algarismos, para que `+999…`, `00999…` e o
  formato nacional sejam o mesmo) ou o `phone_number_id` estão nas listas de produção;
- em `staging`: **falta alguma das duas listas de produção**, ou vem vazia ou
  malformada (sem elas não se prova que o alvo não é produção), ou o alvo não diz o
  seu `phone_number_id`;
- em `dev`: o número sai do intervalo fictício `999…` do `tools/meta-sim`, ou o
  anfitrião da base da Graph é da Meta.

A lista de produção vem do projecto `prod` do cofre, lida pelo *job* com um *token*
só de leitura, e passa por ficheiro (`SMOKE_PRODUCAO=`). **Nunca se escreve no
repositório**, que é público.

Falhas da Meta classificam-se `inconclusivo`, nunca `verde`; menos de 20 execuções
medidas também. Uma resposta errada é `vermelho` mesmo com a Meta em baixo nas
outras.

**Em `staging`, hoje, a guarda aborta sempre**, e é o comportamento desenhado: as
listas de produção vêm da configuração `prd` do projecto `kamba` do cofre, que não
existe enquanto não houver produção. **Desde o KAM-344 a guarda pede o par**
(projecto, configuração), e o `--configuracao` é obrigatório; medido a 2026-12-13,
na árvore:

```text
$ python -m release --root .. smoke-guarda --ambiente staging --numero +999000000001     --phone-number-id 999000000001 --projecto kamba --configuracao stg --graph-base https://graph.facebook.com
ABORTADO: sem a lista de numeros de producao nao se prova que o alvo nao e producao
```

A medição original, de 2026-12-06, com o projecto que então era o de `staging` e
antes do `--configuracao`:

```text
$ python -m release --root .. smoke-guarda --ambiente staging --numero +999000000001     --phone-number-id 999000000001 --projecto staging --graph-base https://graph.facebook.com
ABORTADO: sem a lista de numeros de producao nao se prova que o alvo nao e producao
```

Aceitar listas vazias enquanto não há produção afrouxa uma guarda. **O fundador
decidiu a 2026-12-09 manter a guarda a abortar**: não se aceitam listas vazias, e o
*smoke* em `staging` espera pelas listas da configuração `prd` do cofre.

## 6. Proposta ao fundador: a ligação ao *pipeline*

**Nada disto está ligado.** Os *workflows* e o *ruleset* são do fundador; o que
segue é o texto exacto que faltaria, e as decisões que o precedem. Duas delas
foram tomadas a 2026-12-09: o gate 5 (§6.2, opção A) e o gatilho (§6.3, opção C).

### 6.1 Gate 18 no CI de PR

É o único dos cinco que não precisa de *host*, registo nem Meta. O *job* novo, ao
lado dos outros em `.github/workflows/ci.yaml`:

```yaml
  gate-18-pipeline:
    name: "gate 18 — lint do pipeline"
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-python@v6
        with:
          python-version: ${{ env.PYTHON_VERSION }}
      - run: make ci-18
```

e, no agregador `gates-em-ambito`, `gate-18-pipeline` no `needs` e o `esperados`
somado de um. Isto **acrescenta um contexto exigido** ao *ruleset* de `main`, se
for para bloquear. **Ficou vermelho até 2026-12-09** (§6.2); desde o ADR-L014 dá
zero achados, e o que falta para ligar é a decisão do fundador sobre o contexto
exigido (KAM-328).

### 6.2 O achado que o gate 18 dava

```text
.github/workflows/ci.yaml:339: o gate 5 (job `gates-reservados`) tem
`continue-on-error: true` sem ADR, aprovacao nem waiver registado
```

O gate 5 reservado não bloqueia desde o KAM-002, e o comentário por cima dele
cita o `ci/waivers.yaml` como válvula — mas não há *waiver* nenhum, e a regra
transversal do §4 pede ADR ou aprovação registada. O gate 13 da pesquisa, que
também não bloqueia, passa: cita o ADR-L012. Duas saídas, e a escolha é sua:

| Opção | O que é | Custo |
|---|---|---|
| A | um ADR local que regista «os gates reservados correm sem bloquear até o ticket que os cria», citado no comentário do *job* | uma decisão escrita, uma vez |
| B | um *waiver* em `ci/waivers.yaml` (`gate: 5`, `alvo: gates-reservados`) | renova-se de 30 em 30 dias, com aprovação nova |

**Decidido a 2026-12-09: opção A.** O registo é o
[`ADR-L014`](../adr/ADR-L014-gates-reservados-sem-bloquear.md), citado no comentário
do *job*, e o `make ci-18` passa a dar **zero achados** contra os *workflows* reais
(contra a `main` de antes dá o achado acima). O *job* do §6.1 continua por ligar:
acrescenta um contexto exigido, e o credor é o KAM-328.

Uma `# aprovacao:<quem>@<data>` solta no comentário **não serve**: a primeira versão do *lint* aceitava-a, e a revisão adversarial mostrou que é mais fraca do que o *waiver* — sem prazo, sem autor validado, e para qualquer gate, os que não admitem dispensa incluídos. Uma aprovação regista-se no `ci/waivers.yaml`.

### 6.3 Gates 14, 16 e 17: um *workflow* de *release*

Não cabem no CI de PR: correm depois do *merge*, contra o *digest* construído.
O caminho até `staging` já corre, mas **à mão**, pelo operador (§3.1). O que falta
é o gatilho automático, e esse esbarra em duas coisas medidas a 2026-12-06:

- **o gate 11 recusa qualquer `secrets.*` num *workflow*** (regra
  `chave-estatica-no-ci`, `tools/supply_chain/ci_chaves.py`): um *runner* do GitHub
  não pode guardar a chave do nó nem um *kubeconfig*;
- **a API do k3s e o registo do nó não são públicos**: a *firewall* só deixa entrar
  22, 80 e 443, e o operador chega a um e a outro por um túnel `ssh`.

Três formas de ligar, nenhuma aplicada; a escolha é sua:

| Opção | O que é | O que resolve | O que custa |
|---|---|---|---|
| A | um *runner* auto-alojado no nó, só para `push` em `main` e `workflow_dispatch`, com `environment: staging` | nenhum segredo no GitHub; o *runner* fala com a API e o registo por dentro | num repositório público, um PR de *fork* que mude o `runs-on` corre no nó se o repositório não exigir aprovação para PRs de fora; o nó precisa de construir imagens (hoje não tem Docker) |
| B | a API do k3s a aceitar o *token* OIDC do GitHub (`oidc-issuer-url` do *apiserver*), com RBAC só no espaço `kamba-staging` | é o «OIDC, sem chaves estáticas» do bloco, à letra | abre a 6443 e o registo para fora, ou por uma rota nova da borda; muda a instalação do nó (KAM-271) |
| C | puxar: o CI constrói, assina com `cosign` *keyless* (OIDC) e publica no registo de contentores do GitHub por *digest*, com o `github.token`, que a regra do gate 11 não apanha; um *job* no cluster lê o lock publicado, confere a assinatura e corre o §3.1 | nada entra no nó; o gate 14 confere a assinatura antes de implantar | as imagens passam a públicas (são de um repositório público, e não levam segredos: o gate 9 e o `inspeccao` do `compose_prod` já o provam); um componente novo no cluster, com permissões no espaço |

A recomendação era a **C**: é a única em que nada de fora chega ao nó, e é a que
liga o gate 14 de verdade. A **A** é a mais rápida de ligar, e a que pede mais
cuidado com os PRs de fora. **Decidido a 2026-12-09: opção C.** O ticket próprio é
o **KAM-328**, que começa pelas três decisões do fim desta secção.

O resto do esqueleto não muda:

1. em `push` para `main`: *build* de cada imagem nossa, *push* por *digest*;
2. `cosign sign` *keyless* com `permissions: id-token: write`; SBOM CycloneDX e
   varrimento CycloneDX por imagem em `ci/release/artefactos/`;
3. `make ci-14 COSIGN_IDENTIDADE=<o workflow que assinou>`;
4. deploy em *staging* (§3.1), `make smoke-guarda`, o *smoke*;
5. `make ci-16 PR=<n>` (precisa de um *token* que leia as revisões do PR; que o
   `GITHUB_TOKEN` com `pull-requests: read` baste é **NÃO VERIFICADO**) e um
   `environment` do GitHub com revisores obrigatórios para `prod`;
6. em `prod`, o *rolling* e a verificação pós-deploy, e o `tag`. **Sem deploy a
   `prod`** até decisão sua (2026-12-06). **O comando existe desde o KAM-574**
   ([`instalar-producao.md`](instalar-producao.md)), e só se ensaiou num cluster descartável.

E três decisões que vêm antes do primeiro passo: o **registo** de contentores
(ligado à escolha acima), o ***scanner*** de imagens (com licença a registar em
`ci/licenses.yaml`), e as **etiquetas** `dinheiro`, `seguranca` e `isolamento` no
repositório — medido a 2026-11-25, não existia nenhuma. Sem elas o gate 16 decide só
pelos caminhos do estrato `critico` do `ci/thresholds.yaml`, que é a segunda fonte
que o `aprovacao.py` já lê.

**Estado a 2026-12-09, na primeira volta do KAM-328** (o bloco tem a medição):

- **As etiquetas existem**, criadas pela sessão com `gh label create`, por decisão
  do fundador.
- **O registo é o de contentores do GitHub**, mas a visibilidade dos pacotes não se
  muda pelo `gh`: a API REST de pacotes não tem rota para isso, e um pacote
  publicado por *workflow* nasce privado, sem herdar a visibilidade do repositório.
  A forma voltou ao fundador, que a 2026-12-10 escolheu «A: mudas na web».
- **O *scanner*** foi medido (Trivy e Grype contra uma imagem nossa). A 2026-12-10
  o fundador escolheu «Trivy + Grype relatório»: o Trivy 0.77.0, fixado pelo
  *digest*, decide o gate 14; o Grype corre como segundo varrimento, só para
  relatório, e não bloqueia. Ligar o gate 14 continua a ser decisão dele.

**Passo do fundador, depois da primeira publicação** (credor: o fundador). Em
GitHub → o repositório → *Packages*, para cada pacote que o *workflow* publicou
(sete imagens, mais a do *runner*: `agr`, `com`, `gwy`, `onboarding-web`, `pay`, `worker-canal`, `db` e `release`):
*Package settings* → *Danger Zone* → *Change visibility* → *Public* (o caminho na
interface é INDÍCIO, lido da documentação do GitHub). A mudança é só num sentido:
um pacote público não volta a privado (CONFIRMADO na mesma documentação). Até ele a fazer, o *job* do
cluster não consegue puxar as imagens, e o *deploy* falha fechado. A data e os
pacotes mudados registam-se no bloco do KAM-328.

### 6.4 O *job* que puxa (KAM-328, segunda volta)

**O que corre sozinho.** Em cada `push` para `main` que toque pelo menos um ficheiro fora de
`docs/`, `specs/` e do `README.md` da raiz (KAM-467), o *workflow*
`.github/workflows/release.yaml` faz o seguinte:

1. constrói as sete imagens nossas e publica-as por *digest*, com o `${{ github.token }}`;
2. assina-as com `cosign` *keyless*;
3. tira o SBOM e o varrimento de cada uma, com o Trivy, mais o relatório do Grype, que não bloqueia;
4. recusa uma migração nova sem `fase` (`python -m release migracoes --base <before>`);
5. gera o `release.lock` e o `release.json`;
6. publica, assina e atesta a imagem do *runner* (`kamba/release`), e move-lhe a etiqueta `staging`.

O gate 14 **não corre**: está desligado. Os artefactos ficam na disposição que o
`make ci-14` lê, para se medir à mão.

No cluster, um `CronJob` no espaço `kamba-release` corre o `python -m release puxar`:

1. confere a atestação da etiqueta `staging` e a assinatura de cada imagem, antes de
   qualquer escrita;
2. extrai a árvore do *digest* atestado;
3. corre o §3.1 com `--sem-objectos-do-cluster`;
4. corre a guarda do *smoke*, que aborta sem as listas de produção e **pára antes do
   gate 16**;
5. grava o desfecho no `ConfigMap` `kamba-release` de `kamba-staging`;
6. se o desfecho é `reversao_falhou`, emite o alerta `reversao_falhou` (P1, §4.2) ao
   Alertmanager de `staging`. Se é `implantado`, quem fecha esse alerta é o `release staging` da própria release (§4.2).

Um *digest* já tentado não se repete, nem depois de uma falha transitória: para repetir,
apagam-se as chaves `digest` **e** `corrida` desse `ConfigMap` (só com a `digest`, a frescura
recusa a mesma corrida), ou faz-se um *push* novo que não seja só de documentação. Uma atestação com a
`corrida` do *workflow* abaixo da última gravada recusa-se: mover a etiqueta `staging` para uma
release antiga não a reimplanta. Antes da primeira escrita, o *job* grava `staging: em_curso`.
Se o Pod morrer a meio (o `activeDeadlineSeconds`, um nó que cai), o *job* seguinte encontra-o,
não repete nada, grava `interrompida` e emite o `reversao_falhou` com a anotação `causa`: o
espaço pode estar misto, e o procedimento é o do §4.2.

**Quem mede reserva `staging`, e a instalação espera (KAM-468).** O `ConfigMap` `kamba-reserva` de
`kamba-staging` diz de quem é `staging` e até quando. Cada medição do `python -m k3s_staging` reserva-o ao começar e
liberta-o no fim. Enquanto a reserva durar, o *job* não escreve nada, diz quem a tem e sai com 0; na
corrida seguinte instala só a *release* mais nova. Uma instalação reserva da mesma maneira, e uma
medição que chegue a meio recusa. A reserva de uma medição caduca ao fim de 45 minutos, no máximo 60
(*proposta*); uma ilegível, ou com a hora no futuro, não bloqueia.

Um teste à mão também pode reservar. O `tomar` imprime o `id` com que se renova e se liberta:

```bash
python -m k3s_staging --root .. reserva ver      --ambiente staging --ssh <nó> --chave <chave>
python -m k3s_staging --root .. reserva tomar    … --quem <ramo> --motivo "teste no telefone" --minutos 30
python -m k3s_staging --root .. reserva renovar  … --id <id>
python -m k3s_staging --root .. reserva libertar … --id <id>
```

Uma medição corrida com `--reserva <id>` usa essa reserva, renova-a e não a liberta. Sem essa opção, recusa,
também a quem reservou. Se o `ssh` cair ou a medição for interrompida, `staging` fica reservado até
caducar, porque o guião pode continuar vivo no nó.

**As medições de um lote** correm de seguida com um só comando (KAM-470), que reserva `staging` uma vez:

```bash
python -m k3s_staging --root .. lote --medicoes carrinho,stock,entregas --ambiente staging --ssh <nó> --chave <chave> --relatorio <ficheiro.md>
```

Uma medição vermelha não impede as outras. O lote pára se a reserva se perder, se o que está instalado mudar, se uma limpeza ou
reposição falhar, ou se não se vir o fim de uma medição; o que ficou por correr aparece como «não correu» e o comando sai
com erro. Uma medição que confirma pagamentos também fica em «não correu» se não couber no que falta para o limite diário
da loja (KAM-496): a nota diz quanto falta, e as outras seguem. O limite volta ao princípio às 23:00 UTC, e não se sobe. O relatório serve de evidência: commit, hora, resultado, duração e limpeza, sem textos nem números de clientes. «Limpeza: sim» quer dizer que se limpou o que se pode apagar: algumas medições deixam uma encomenda ou um
rascunho na loja de ensaio (`docs/evidencia/KAM-470.md` §2). O lote renova a reserva a cada medição e segura `staging` até ao fim, sem tecto
próprio; para instalar antes disso há a urgente.

**Correcção urgente com a reserva activa.** Funde-se a correcção e corre-se
`reserva urgente … --commit <commit da fusão> --quem <ramo> --motivo "<ticket e razão>"`. A reserva passa para a
instalação desse commit durante 30 minutos: o *job* não a gasta na *release* anterior, e ninguém começa a
medir entretanto. A medição interrompida acaba com erro. Se outra fusão entrar por cima, repete-se com o commit novo. O
`ConfigMap` guarda o último uso (`urgente_quem`, `urgente_motivo`, `urgente_hora`), e quem o usou
escreve-o na evidência do ticket da correcção. Não interrompe uma instalação que já começou.

A reserva só trava o *job*. O `aplicar` e o `release staging` (§3.1) corridos à mão não a lêem: antes deles,
`reserva ver`. Uma medição que os apanhe vê as imagens mudadas e acaba com erro. Uma instalação que
morreu a meio deixa a reserva até caducar, no máximo duas horas: não se mede sobre um espaço misto, e a
*release* seguinte toma-a.
Só vale depois de a imagem do *job* ser instalada outra vez, porque ele não se actualiza a si próprio.

**Uma fusão só de documentação não instala (KAM-467).** Nada desses caminhos entra numa imagem
nem na árvore que o *runner* executa, e o `tools/release/tests/test_so_documentacao.py`
prende a lista a isso. Duas consequências para quem opera: o commit gravado no `ConfigMap`
`kamba-release` pode ficar atrás da `main` sem haver nada por instalar, e um *push* só de
documentação já não serve para repetir uma release falhada. Se a falha foi no *workflow*, antes de
mover a etiqueta, o envio de cada imagem já se repetiu sozinho até três vezes (KAM-621), e repete-se essa corrida no separador *Actions* («Re-run failed jobs»), que
continua a ser um `push`. Se foi no cluster, apagam-se as duas chaves, como acima. O
`workflow_dispatch` **não** serve: publica e assina, mas não move a etiqueta `staging`.

Para saber se o atraso é só de documentação, confirma-se que o `ConfigMap` diz `staging: implantado`
(o `commit` grava-se também nas tentativas que falharam) e compara-se esse `commit` com a `main`.
Sem saída, `staging` tem tudo o que há por instalar:

```bash
git fetch origin main
git diff --name-only <commit do ConfigMap> origin/main -- . ':(exclude)docs' ':(exclude)specs' ':(exclude)README.md'
```

**O que só a `main` mede.** Em PR, o *workflow* corre quando muda ele próprio,
`infra/release/`, `db/migrations/` ou `tools/release/` (KAM-336). Aí mede as revisões que o
PR acrescenta face à base, mas **não bloqueia**: não é contexto exigido. **A regra da
`fase` bloqueia pelo gate 8**, que a corre antes do `make ci-8` em todos os PRs (KAM-336, por
decisão do fundador de 2026-12-10). Um `Dockerfile` que não constrói num PR que não toque
esses caminhos deixa o `release` vermelho em `main`, sem mover a etiqueta. Quem funde vê-o
no separador *Actions*.

**Passos do operador, uma vez por instalação** (o *job* não se actualiza a si próprio):

1. O fundador muda para públicos os oito pacotes (§6.3). Sem isso, o *kubelet* não
   puxa as imagens.
2. Os objectos do cluster que o *job* não escreve (o `Namespace` e o `ClusterRole`
   e o `ClusterRoleBinding` do resolvedor) já os aplicou o deploy à mão do §3.1: o
   espaço `kamba-staging` existe (lido no nó a 2026-12-10). Se o `gerar` os mudar,
   voltam a aplicar-se à mão, pelo §3.1.
3. Aplica o `infra/k3s/release/puxar.yaml`, com a imagem do *runner* posta por
   *digest* pelo comando do cabeçalho desse ficheiro. A imagem tem de ser uma que o
   `cosign verify` confirme com a identidade do *workflow* de `main`. Repete-se
   quando a imagem que corre o *job* muda.

As permissões são só `Role`. Em `kamba-staging`, as do `aplicar`, sem `secrets`.
Desde o KAM-522 levam também `get` do `Ingress` `entrada`, para a sonda saber o nome público: quem tinha o
`puxar.yaml` aplicado aplica-o outra vez, uma só vez. Sem isso a instalação corre e a entrada fica sem sonda.
Desde o KAM-581 o nome lê-se do Service `entrada`, que as permissões de sempre já deixam ler; o do `Ingress` fica enquanto se puder voltar atrás em `staging`, até 2027-01-07 (*proposta*).
Fora desse espaço, só `get` por `resourceNames`: o `ConfigMap`
`kube-system/kamba-ambiente` e a `EndpointSlice` `default/kubernetes`. Na prática,
`pods/exec` mais criar Pods equivale a ler os Secrets do espaço (INDÍCIO).

### 6.5 O *job* que mede (KAM-608)

Só em `staging`. Um `CronJob` no espaço `kamba-medir` corre o `python -m release medir` de cinco em cinco minutos: se há uma
*release* nova `implantado` e ninguém tem a reserva, confere-lhe a atestação, corre o lote que ela pede e publica o relatório num
comentário da *issue* 819.

**Pedir uma medição.** No PR do lote, **acrescenta-se** um pedido ao fim do `infra/k3s/staging/medicoes.json`:

```json
[
  {"pedido": "lote-65", "medicoes": ["menu"]},
  {"pedido": "lote-66", "medicoes": ["carrinho", "frases"]}
]
```

Os que lá estão ficam até terem relatório: se duas *releases* se seguirem, a segunda ainda traz o pedido da primeira. Medem-se um a um, por
ordem, e o relatório diz em que commit. Um nome já medido não se repete: para medir outra vez, põe-se outro. `python -m k3s_staging --root .. pedido` diz se o ficheiro serve.
As medições que pedem uma pessoa recusam-se, com a razão (`FORA`, em `tools/k3s_staging/no_servidor.py`), e correm como no §3.1.

**Passos do operador, uma vez por instalação** (este *job* também não se actualiza a si próprio):

1. No nó, confirma que não ficou nenhum desvio antigo: `ls ~/.kamba-dono-desviado-*.json` não mostra nada. Se mostrar, corre
   primeiro do PC uma medição que compre, que repõe o dono e apaga o ficheiro.
2. Aplica o `infra/k3s/release/medir.yaml` com o comando do cabeçalho do `puxar.yaml`, com a mesma imagem por *digest*.
3. Põe a chave do GitHub, de um ficheiro: `kubectl -n kamba-medir create secret generic medir-github --from-file=chave=<ficheiro>`, e
   apaga o ficheiro. É uma chave *fine-grained*, com prazo, só deste repositório e só com `Issues: Read and write`.

**Se as medições pararem.** Um *workflow* do GitHub, o `vigia-das-medicoes`, lê a *issue* 819 de três em três horas e avisa lá, uma vez por
motivo: um pedido sem relatório 12 horas depois de fundido, ou a chave a caducar dentro de 14 dias. Está fora do servidor de propósito, para também
dar por um servidor calado. O dia em que a chave caduca vem no fim de cada relatório.

**Trocar a chave**, antes de caducar: apaga-se o `Secret` e repete-se o passo 3. Uma chave caducada não perde relatórios, mas nada mais se
mede até haver outra.

**Parar.** `kubectl -n kamba-medir patch cronjob medir -p '{"spec":{"suspend":true}}'`. Uma medição em curso acaba. Para a
parar também, apaga-se o `Job`: ela tem até 10 minutos para repor a loja e publicar o que fez. Um `--force`, ou o nó a desligar-se de repente, salta a
limpeza.

**Se o relatório diz «Não se sabe como acabou»**, o Pod morreu ou o cluster não guardou o resultado. A reserva caduca sozinha, a medição seguinte repõe o dono da loja, e o
resto que tenha ficado lê-se na loja de teste.

**Retirar tudo:** `kubectl delete namespace kamba-medir`, e em `kamba-staging` e `kube-system` o `Role` e o `RoleBinding` `medidor`. A chave
revoga-se no GitHub.

## 7. O que não está feito, e porquê

| O quê | Porque | Credor |
|---|---|---|
| Adaptador de *host* do `rolar` (esvaziar, implantar, sondar uma réplica), fora do k3s | Em `staging` o *rolling* é o do k3s (§3.1); o `rolar` fica para um *host* sem controlador, que não há | KAM-077 (D1, D12) |
| O ensaio de 1.500 mensagens a 5 msg/s sob *rolling* | A conta está feita (`rolling.reconciliar`, `make ci-17`). Em `staging` não há simuladores (decisão de 2026-12-01), e 1.500 mensagens assinadas fariam o agente responder 1.500 vezes pela Graph real. O fundador decidiu a 2026-12-09 adiá-lo até haver número | KAM-102 |
| O fio ponta a ponta contra o `meta-sim` | O `worker-canal` monta o cliente da Graph sem base configurável (`clienteDaGraphPorCanal({ cofre })`), pelo que uma resposta sai sempre para `graph.facebook.com`. Tornar a base configurável é uma porta de saída nova — eixo de segurança, decisão a tomar antes | coordenação / fundador |
| Gate 15 ao número real (≤ 15 s, p95 de 20) | Não há número de teste da app Meta de *staging* | KAM-102 |
| `paga` via sandbox ProxyPay | Credenciais do sandbox | KAM-056 |
| Alerta para `reversao_falhou` | Aceso pelo `puxar` (§6.4) a 2026-12-28 (INDÍCIO: relato de quem instalou); fechado pela instalação boa de 2026-12-29 (§4.2) | KAM-328, KAM-562 |
| O gatilho automático `merge → staging` | Escrito (§6.4): o *workflow* e o *job* que puxa. Falta a primeira corrida em `main`, a visibilidade dos pacotes (o fundador) e a instalação do *job* (o operador, dito antes à coordenação) | KAM-328 |
| O *smoke* em `staging` | A guarda aborta sem as listas de produção, e o fundador decidiu a 2026-12-09 mantê-la assim (§5) | o fundador, ao criar o projecto `prod` do cofre |

## 8. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Novembro 2026 | Primeira versão, na preparação do KAM-078 (lote 24): o caminho, o *rolling*, a reversão automática e a manual, a guarda do *smoke*, e a proposta de ligação ao fundador. Nunca ensaiado contra um *host* | Equipa KAMBÁ |
| 0.2 | Dezembro 2026 | O deploy em `staging` pelo `python -m release staging` (§3.1): o `aplicar` do k3s com reversão automática para a revisão de antes, medido contra o nó. O gatilho automático passa a três opções ao fundador, com o conflito do gate 11 (§6.3) | Equipa KAMBÁ |
| 0.3 | Dezembro 2026 | As decisões do fundador de 2026-12-09: o gate 5 pela opção A (ADR-L014, §6.2), o gatilho pela opção C com ticket próprio (KAM-328, §6.3), a guarda do *smoke* a abortar em `staging` (§5) e o ensaio das 1.500 mensagens adiado para o KAM-102 (§7) | Equipa KAMBÁ |
| 0.4 | Dezembro 2026 | A primeira volta do KAM-328 (§6.3): as etiquetas criadas, a visibilidade dos pacotes devolvida ao fundador (não há rota na API para a mudar) e o *scanner* medido e proposto. O gate 5 ganha dono, o KAM-335. As respostas do fundador de 2026-12-10 (Trivy com o Grype só para relatório; a visibilidade mudada por ele na web, com o passo dele no §6.3). A segunda volta: o §6.4, o *workflow* de *release* e o *job* que puxa, por instalar | Equipa KAMBÁ |
| 0.5 | Dezembro 2026 | O KAM-336 no §6.4: o *workflow* de *release* corre também em PR que toque `db/migrations/` ou `tools/release/`, e a regra da `fase` mede as revisões que o commit acrescenta face a uma base (`--base`), sem número a dispensar as antigas. Num PR não bloqueia | Equipa KAMBÁ |
| 0.6 | Dezembro 2026 | Escrita como 0.6; renumera-se na integração se outra fundir antes. O §6.4 com a decisão do fundador de 2026-12-10 no KAM-336, «(a) passo no gate 8 (rec.)»: a regra da `fase` bloqueia pelo gate 8 em todos os PRs | Equipa KAMBÁ |
| 0.7 | Dezembro 2026 | Escrita como 0.7; renumera-se na integração se outra fundir antes. O §5 com o KAM-344: a guarda do *smoke* pede o par (projecto, configuração), com `--projecto kamba --configuracao stg`, e as listas de produção vêm da configuração `prd` do projecto `kamba`. O comando de 2026-12-06 fica como medição histórica; o de agora foi medido a 2026-12-13 e dá o mesmo `ABORTADO` | Equipa KAMBÁ |
| 0.8 | Dezembro 2026 | O KAM-422 no §3.1: o `Job` `pre-puxar` traz as imagens novas ao nó antes da primeira escrita e sai no fim, e o quinto desfecho, `prepull_falhou`; decisão do fundador de 2026-12-22, «Pré-puxar (Recomendado)» | Equipa KAMBÁ |
| 0.9 | Dezembro 2026 | O KAM-423 no §3.1: antes do `apply`, a sonda que muda de tipo troca-se por JSON patch, porque o `rollout undo` a deixa a outro gestor; decisão do fundador de 2026-12-22, «Patch da sonda (1)» | Equipa KAMBÁ |
| 1.0 | Dezembro 2026 | O KAM-424 no §3.1: a espera do `rollout status` é por réplica; decisão do fundador de 2026-12-22, «ESPERA_S por réplica» | Equipa KAMBÁ |
| 1.1 | Dezembro 2026 | O KAM-459 no §3.1: o `com` troca-se sem parar, e a espera pela base usa a imagem do `postgres`, para uma release não trocar o Chatwoot nem o LiteLLM sem eles terem mudado | Equipa KAMBÁ |
| 1.2 | Dezembro 2026 | O KAM-467 no §6.4: uma fusão só com `docs/`, `specs/` e o `README.md` da raiz não publica nem instala em `staging`; como se lê o atraso e como se repete uma release falhada | Equipa KAMBÁ |
| 1.3 | Dezembro 2026 | O KAM-468 no §6.4: a reserva de `staging`, com prazo, entre quem mede e o *job* que instala, e como se instala uma correcção urgente | Equipa KAMBÁ |
| 1.4 | Dezembro 2026 | O KAM-469 no §3.1: a sonda só de arranque dos serviços que respondem por HTTP, e o reinício que ela pode causar | Equipa KAMBÁ |
| 1.5 | Dezembro 2026 | O KAM-470 no §6.4: o comando que corre as medições de um lote de seguida | Equipa KAMBÁ |
| 1.6 | Dezembro 2026 | O KAM-490 no §3.1: a entrada pública troca-se sem parar, e a reversão repõe-lhe o ficheiro das rotas | Equipa KAMBÁ |
| 1.7 | Dezembro 2026 | O KAM-521 no §3.1: o painel e o registo trocam-se sem parar | Equipa KAMBÁ |
| 1.8 | Dezembro 2026 | O KAM-522 no §6.4: a conta que instala passa a ler o nome público | Equipa KAMBÁ |
| 1.9 | Dezembro 2026 | O KAM-446 no §3.1: quando se corre o `segredos` completo, e o que fazer antes de voltar a uma versão que pedia uma chave a mais | Equipa KAMBÁ |
| 1.10 | Dezembro 2026 | O KAM-560 nos §3.1 e §4.2: a reversão repõe todos os `ConfigMap` que a release mudou, e como se repõem à mão | Equipa KAMBÁ |
| 1.11 | Dezembro 2026 | O KAM-562 nos §4.2, §6.4 e §7: uma instalação que acaba em `implantado` fecha o alerta `reversao_falhou` | Equipa KAMBÁ |
| 1.12 | Dezembro 2026 | O KAM-574: o deploy de `prod` tem comando e procedimento próprios, em [`instalar-producao.md`](instalar-producao.md) | Equipa KAMBÁ |
| 1.13 | Dezembro 2026 | O KAM-608 no §6.5: o *job* que mede em `staging` sem o PC de ninguém, como se lhe pede uma medição e como se instala | Equipa KAMBÁ |
| 1.14 | Dezembro 2026 | O KAM-610 no §3.1: uma chave nova só reinicia os serviços que a lêem | Equipa KAMBÁ (redigido por agente) |
| 1.15 | Dezembro 2026 | O KAM-567 no §3.1: o proxy do modelo troca-se sem parar | Equipa KAMBÁ (redigido por agente) |
| 1.16 | 2026-12-30 | O §3.1 diz que a consola do servidor não se actualiza com a instalação, e como se actualiza (KAM-464) | Equipa KAMBÁ (redigido por agente) |
| 1.17 | 2026-12-30 | O §3.1 diz que cada instalação avisa quando a consola do servidor está atrasada (KAM-613) | Equipa KAMBÁ (redigido por agente) |
