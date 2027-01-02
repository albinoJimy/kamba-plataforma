# Instalar a produção, repor a versão anterior e trocar um valor

| Campo | Valor |
|---|---|
| Ticket | KAM-574 (`../../specs/EPIC-08_Topologia_Operacao.md`) |
| Âmbito | Do servidor vazio à produção instalada; a versão seguinte; voltar atrás; um valor que muda |
| Estado | **Ensaiado num cluster descartável com valores a fingir** ([`../evidencia/KAM-574.md`](../evidencia/KAM-574.md)). **Nunca correu num servidor de produção**, que ainda não existe |
| Ferramentas | [`../../tools/k3s_staging/cofre.py`](../../tools/k3s_staging/cofre.py) (os valores) e [`../../tools/release/prod.py`](../../tools/release/prod.py) (instalar e repor), a partir de `tools/` |

> **Instalar não liga nada.** Os SMS, os pagamentos, as purgas e tudo o que está desligado no *compose* de `prod` ficam
> desligados. Cada um liga-se com a ordem do fundador, num PR próprio.

## 1. Antes da primeira vez

Isto não o faz nenhum comando, e sem isto os comandos recusam ou não têm onde correr.

| O quê | Quem | Como se sabe |
|---|---|---|
| O servidor, o domínio e o certificado (D1, KAM-077, KAM-105) | o fundador | — |
| Processadores que cheguem: a conta em baixo em 4 s ou menos (*proposta*). O nó de `staging` leva 8 a 10, e lá o proxy do modelo demorou 270 s a arrancar | quem entrega o servidor | Correr a conta, com o servidor parado |
| O disco cifrado (KAM-569) | quem entrega o servidor | o `valores-de-prod` recusa sem ele |
| `/etc/kamba/ambiente` com `KAMBA_ENV=prod`, e o k3s pelo [`instalar.sh --ambiente prod`](../../infra/k3s/instalacao/README.md) | quem entrega o servidor | `kube-system/kamba-ambiente` diz `prod` |
| O cofre: o projecto `kamba`, configuração `prd`, com os nomes do §2 | o fundador | o `valores-de-prod` diz os que faltam |
| Na máquina de quem opera: o CLI do Doppler com leitura de `prd` e de `stg`, `node`, `kubectl`, `cosign` e `crane`, e os pacotes construídos (`pnpm run build`) | quem opera | — |
| Um *kubeconfig* só para isto, pelo túnel. O `~/.kube/config` recusa-se | quem opera | — |

A conta dos processadores, na imagem do `litellm` para o Python ser o mesmo (`<imagem>` é a do *compose*):

```bash
docker run --rm -i --entrypoint python <imagem> - <<'FIM'
import time
a, s = time.process_time(), 0
for i in range(20_000_000):
    s += i * i % 7
print(time.process_time() - a)
FIM
```

### Quem entra na API do cluster

A API do k3s só escuta no endereço do servidor que o `instalar.sh` recebe, e as regras de entrada fecham-na à Internet.
Entra quem tem as duas coisas: uma sessão SSH no servidor e o *kubeconfig* de administrador, que é um só
(`/etc/rancher/k3s/k3s.yaml`, legível só por `root`).

- **Em produção, essa pessoa é o fundador, e mais ninguém.** Quem tem esse ficheiro lê todos os Secrets: a cifra em
  repouso protege o disco, e não protege de quem entra na API.
- Nenhum processo fora do servidor tem uma conta. O *job* `puxar`, que instala sozinho, é só de `staging`.
- Dentro do cluster, os Pods da pilha não montam *token* da API. Têm conta própria:

| Quem | O que pode | O que isso quer dizer |
|---|---|---|
| O Traefik, que é a porta da Internet | Ler os Secrets do `kamba-entrada`, que só tem o certificado do domínio (KAM-581) | Quem o tomasse ficava com o certificado, e com o que passa por ele em claro: mensagens, códigos de entrada, sessões. Também podia mentir sobre o endereço de quem pede. As chaves da pilha não as lê |
| O cert-manager | Ler e escrever Secrets em todo o cluster | O mesmo |
| O que cria os volumes (`local-path-provisioner`) | Criar Pods que montam pastas do servidor | Vale tanto como `root` |
| O resolvedor de nomes | Ler nomes de serviços | Nada de secreto |

- Uma pessoa a mais pede uma conta com o nome dela e uma `Role`, e não uma cópia do ficheiro. Não está feito.

## 2. Os valores

```bash
python -m k3s_staging --root .. valores-de-prod --ssh root@<servidor> --chave <ficheiro>
```

Lê os dois cofres para a memória, recusa uma chave igual à de `staging`, e manda os valores ao servidor pela entrada do
`ssh`. Escreve só nomes. **Nada se gera no servidor**: o que falta recusa, com o nome.

- **As senhas** (`*_PASSWORD`) têm 20 ou mais letras, algarismos, `-` e `_`, com letras e algarismos. Uma mais curta não se
  tapava num registo de falha.
- **As que somos nós a gerar** (as senhas, as KEK, os *tokens* internos) não podem ser as de `staging`.
- **As formas que não são texto livre**, e que um serviço recusa ao arrancar:

| Forma | Nomes |
|---|---|
| `<versão>:<32 bytes em base64>` | os `KAMBA_SECRET_KEK_*`, `KAMBA_SECRET_PEPPER_CONTACT_HMAC`, `KAMBA_SECRET_SEGREDO_INTENTS`, `KAMBA_SECRET_OFFBOARDING_CERTIFICATE_KEY` |
| 32 bytes em base64 | `KAMBA_SECRET_PEPPER_ONBOARDING_IDENT`, `KAMBA_SECRET_PEPPER_SMS_DESTINO`, `KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA` |
| 64 hexadecimais | `KAMBA_SECRET_STORAGE_SSE_KEK`, `CHATWOOT_SECRET_KEY_BASE` |
| começa por `sk-` | `KAMBA_SECRET_LITELLM_MASTER_KEY` |
| a CA e o par do gRPC do armazenamento, numa linha | `KAMBA_SECRET_STORAGE_GRPC_TLS` |

  A lista que manda é o dicionário `GERAR` do [`valores.py`](../../tools/k3s_staging/valores.py), que os gera em `staging`.
- **`KAMBA_SECRET_STORAGE_SSE_KEK` e as `KAMBA_SECRET_KEK_*` não se trocam aqui.** Com outra, o que já se cifrou deixa de
  se ler. A troca está no [`RB-K07`](RB-K07-rotacao-de-segredos.md).

| Recusa | O que fazer |
|---|---|
| «o cluster diz ser …» | É o servidor errado. Nenhum valor chegou a sair |
| «o k3s não cifra os Secrets em repouso» | O k3s não veio do `instalar.sh`: `secrets-encryption: true` no `config.yaml` |
| «um Secret a fingir não apareceu cifrado» | O k3s diz que cifra e não cifra: reinstalar pelo `instalar.sh`, antes de haver valores |
| «o disco … não está todo cifrado», «a memória de troca» | KAM-569. Não se contorna. Um volume `btrfs` recusa-se sempre: não se sabe em quantos discos está |
| «o cluster tem de ter um nó» | Só se confere o disco deste servidor. Com mais, o comando tem de mudar |
| O `ssh` recusa o servidor | A chave dele não está no `known_hosts`: confere-se à parte, e não se aceita às cegas |
| «o cofre … não respondeu» | Autenticar o CLI, ou esperar pelo Doppler. A cópia que o CLI guarda em disco não se usa |
| «a chave … é a mesma em produção e em staging» | Emitir outra para produção no fornecedor |
| «faltam no cofre», «com um caracter que não serve» | Corrigir no cofre, e repetir |

## 3. Instalar uma versão

O *digest* está no resumo da corrida do `release` da `main` (a linha «runner»).

```bash
python -m release --root .. prod instalar --kubeconfig <ficheiro> --contexto <nome> \
  --referencia ghcr.io/<dono>/kamba/release@sha256:<digest> --versao v0.1.0 [--sonda https://<domínio>/healthz]
```

Confere a assinatura da release e de cada imagem, prepara a base, põe os serviços e espera que fiquem prontos. No fim:

| Acaba em | O que ficou | O que fazer |
|---|---|---|
| `implantado`, 0 | A versão nova, com a marca `kamba-release-vX.Y.Z` no cluster | Pôr a etiqueta no repositório, com a linha que ele imprime |
| «nada a mudar», 0 | O que já lá estava | Nada |
| `revertido`, 1 | **A versão anterior, sozinha.** Alerta `release_revertida` | Ver no registo o serviço que não ficou pronto |
| «a reversão não chegou», e depois `reposto`, 1 | **A versão anterior, sozinha**, reinstalada inteira. É o que acontece quando a versão nova traz um serviço que a anterior não tem | O mesmo |
| `falhou_antes_dos_servicos` ou `prepull_falhou`, 1 | A versão anterior, sem ter parado | O mesmo |
| `reposicao_falhou` ou `reversao_falhou`, 1 | Não se sabe. Alerta `reversao_falhou` | **Já: `prod repor`** (§4) |
| «primeira instalação por acabar», 1 | Uma produção incompleta, sem nada para onde voltar | Corrigir e repetir |
| Cortado a meio (a rede, o portátil) | O registo diz `em_curso` | **Repetir o mesmo comando.** Espera um minuto pelo sinal da outra corrida, e acaba-a |

`prod estado` diz a versão que lá está, a anterior e a última tentativa.

**Uma migração que tira da base o que a versão instalada ainda usa recusa-se antes de escrever.** Instala-se primeiro a
versão do meio, que já não a usa. O comando acredita no que a migração declara, e só apanha à vista uma que apague ou
mude o nome de uma coluna. É a regra dos dois passos do
[`db/migrations/README.md`](../../db/migrations/README.md).

**Depois da primeira instalação, e antes da primeira loja,** corre-se o `prod atendimento`, com o mesmo `--kubeconfig` e
`--contexto`: sem ele ninguém entra no painel do atendimento. As lojas e as pessoas ligam-se depois, uma a uma
([`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md)).

## 4. Repor a versão anterior

```bash
python -m release --root .. prod repor --kubeconfig <ficheiro> --contexto <nome>
```

Reinstala a versão que o registo diz ser a anterior, com os ficheiros dela, e retira os serviços que ela não conhece.

- **A base não anda para trás**, e não precisa: as migrações da versão nova só acrescentaram.
- **Os valores ficam os de agora.** Se a causa foi um valor trocado, corrige-se no cofre e corre-se o §2 e o §3.
- Há um passo só para trás. Repor duas vezes seguidas recusa.

## 5. Um valor mudou

O §2, e depois o §3 com o mesmo *digest* e a mesma versão: os Pods que o lêem trocam-se. A troca de cada segredo, um a um, e a
ordem em que se muda no cofre, estão no [`RB-K07`](RB-K07-rotacao-de-segredos.md) §3.

## 6. Ligar uma função

Instalar não liga nada. Cada função liga-se depois, num PR próprio, **por ordem do fundador**. O que se liga, quando e com
que condição está na [`infra/paridade.yaml`](../../infra/paridade.yaml), e lê-se daqui:

```bash
cd tools
python -m paridade --root .. abertura                      # o que falta antes de abrir, e as funções por ordem
python -m paridade --root .. abertura --ligar stock,meios  # se essa combinação se pode ligar, e o que lhe falta
```

- A coluna «Pede» são as funções que têm de estar ligadas também. A combinação sem uma delas recusa-se, com o nome (sai com 1).
- A coluna «Falta» é o que ainda não está cumprido. «Só a ordem do fundador» quer dizer que os textos e a medição do ticket estão feitos.
  **Os dados da loja configuram-se antes**: por exemplo, com os pontos de levantamento ligados, uma loja sem ponto não vende.
- **Uma combinação válida não é uma combinação medida.** Em `staging` as funções mediram-se com as outras ligadas. Ligar só
  algumas é um caso que ninguém correu: mede-se primeiro em `staging` com as mesmas ligadas e as mesmas desligadas.
- Ligada uma função, tira-se a diferença da tabela no mesmo PR. O `make paridade` avisa se ela ficar para trás.
- Uma condição cumprida tira-se à mão do campo `falta`. Se o ticket dela fechar primeiro, o comando di-lo.

## 7. O que não está feito

- **Nada disto correu num servidor de produção.** Falta medir lá o tempo da instalação, a rede cifrada (WireGuard) e o
  acesso de emergência do KAM-342.
- As listas de peças das imagens (SBOM) ficam no arquivo da corrida do `release`, e não ao lado da marca: isso é o gate 18.
- A jornada do cliente não corre no fim, como em `staging`: escrevia dados de ensaio em produção.
- Um serviço que uma versão nova deixe de ter continua a correr até alguém o apagar. O `repor` retira-os; o `instalar` não.
- Se a criação das partições dos meses seguintes falhar, tocam os alertas do
  [`meses-da-base-por-criar.md`](meses-da-base-por-criar.md), mas são P3 e **não mandam mensagem a ninguém**. Cada
  instalação cria-as outra vez, com dois meses de avanço.
- As cópias da base são o KAM-575, e têm de existir antes do primeiro dado verdadeiro. O `copia-base` instala-se com o
  resto e não envia nada até haver fornecedor; até lá, o alerta `copia_arquivo_parado` toca, e é verdade. **Num servidor
  novo que substitui outro**, a base repõe-se antes de abrir a entrada aos clientes: [RB-K08](RB-K08-base-de-dados-e-restauro.md) §3.3.

## 8. A consola do servidor (KAM-613)

É por ela que uma pessoa decide um pagamento retido, confirma uma mensalidade, vê o custo por loja e
[emite o convite](convidar-uma-loja.md) sem o qual nenhum comerciante se regista. É um ficheiro do servidor: o
`prod instalar` não a põe nem a troca. No fim de cada instalação diz `consola do servidor: a desta release`, ou um `AVISO` com o que se corre.

**Pô-la é ordem do fundador**, e uma chave de pagamentos pede duas pessoas verdadeiras. Enquanto não houver a segunda, nada se decide em produção.

1. Na máquina de quem opera, no commit da versão instalada (`prod estado` diz qual), leva-se ao servidor só o que é preciso:

   ```bash
   git archive <commit> infra/k3s/instalacao infra/modules/host-base | ssh <servidor> 'mkdir -p consola && tar x -C consola'
   ```

2. No servidor, como root, com o ficheiro das chaves (a forma está no [README](../../infra/k3s/instalacao/README.md)):

   ```bash
   bash consola/infra/k3s/instalacao/consola-de-producao.sh --chaves <ficheiro> --ordem '<quando e onde o fundador a deu>'
   ```

3. Cada pessoa entra uma vez, pela rede privada ([como se liga](rede-privada-e-pagina-dos-gestores.md)), escreve `mensalidades` e `sair`. Se a sessão não abrir, a consola não está pronta.

Repete-se, **com a lista completa das chaves**, quando a instalação der o `AVISO` e quando a senha do `kamba_breakglass` mudar. Para fechar:
`--retirar`. Nem isso nem **uma lista que só tira chaves** pedem ordem: uma chave roubada tira-se logo. O que o guião recusa no resto, com o código 3 e antes de escrever:

| Recusa | O que fazer |
|---|---|
| o servidor ou o cluster não dizem `prod` | é outro servidor |
| falta a `--ordem` | pedi-la. O guião guarda-a no `ConfigMap` `kamba-consola`, e não a confere |
| as chaves de pagamentos são de uma só pessoa | esperar pela segunda. Dois códigos para a mesma pessoa passam: quem escreve a lista confere |
| o SSH está aberto à Internet | tirar a porta de `KAMBA_PORTAS_PUBLICAS`, correr o `instalar.sh` e entrar pela rede privada |
| as regras de entrada não são as do `instalar.sh` | correr o `instalar.sh`, que as repõe |

**As acções de operação** (estado, registos e reinício de um serviço) são do Docker e não funcionam no k3s, e por isso o guião não aceita chaves
desse perfil. Quem administra usa o `k3s kubectl`.

**Há uma consola por cluster.** Com mais do que um servidor, põe-se num só: o aviso não distingue dois. O guião confia nas interfaces públicas que o
`instalar.sh` conhece: depois de juntar uma ao servidor, corre-se primeiro o `instalar.sh`.

## 9. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | Primeira versão, ensaiada num cluster descartável (KAM-574) | Equipa KAMBÁ (redigido por agente) |
| 0.2 | 2026-12-29 | O que o `copia-base` faz ao instalar, e a ordem num servidor que substitui outro (KAM-575) | Equipa KAMBÁ (redigido por agente) |
| 0.3 | Dezembro 2026 | O Traefik deixa de ler os Secrets da pilha (KAM-581) | Equipa KAMBÁ (redigido por agente) |
| 0.4 | 2026-12-29 | A velocidade mínima dos processadores, como proposta (KAM-567) | Equipa KAMBÁ (redigido por agente) |
| 0.5 | 2026-12-29 | A troca de um segredo passa a apontar para o RB-K07 (KAM-577) | Equipa KAMBÁ (redigido por agente) |
| 0.6 | Dezembro 2026 | O aviso dos meses seguintes da base (KAM-582) | Equipa KAMBÁ (redigido por agente) |
| 0.7 | 2026-12-29 | Como se liga uma função, e a ordem para a primeira loja (KAM-594) | Equipa KAMBÁ (redigido por agente) |
| 0.8 | 2026-12-29 | O passo que prepara o painel do atendimento (KAM-590) | Equipa KAMBÁ (redigido por agente) |
| 0.9 | 2026-12-30 | O §7 diz que a consola do servidor não funciona nem se actualiza em produção com o k3s (KAM-464) | Equipa KAMBÁ (redigido por agente) |
| 0.10 | 2026-12-30 | O §8 diz como se põe a consola do servidor em produção; o controlo de versões passa a §9 (KAM-613) | Equipa KAMBÁ (redigido por agente) |
| 0.11 | 2027-01-01 | O §8 diz que é pela consola que se emite o convite de uma loja (KAM-649) | Equipa KAMBÁ (redigido por agente) |
| 0.12 | 2027-01-02 | O §8 aponta para o guia da rede privada (KAM-653) | Equipa KAMBÁ (redigido por agente) |
