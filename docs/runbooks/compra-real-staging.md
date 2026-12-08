# A compra real com um telemóvel, em `staging` — o guião

| Campo | Valor |
|---|---|
| Ticket | **KAM-281** — O guião da compra real com um telemóvel: o que se corre, o que se mede e o que conta como verde ([`../../specs/EPIC-08_Topologia_Operacao.md`](../../specs/EPIC-08_Topologia_Operacao.md)) |
| Versão | 1.4 |
| Ambiente | `staging`, no k3s do fundador ([`../adr/ADR-L013-ambiente-de-validacao.md`](../adr/ADR-L013-ambiente-de-validacao.md)). **Nunca `prod`**: os comandos recusam outro ambiente antes de falar com o cluster |
| Comando | `python -m compra_real` ([`../../tools/compra_real/`](../../tools/compra_real/)), a partir de `tools/`, com `PYTHONIOENCODING=utf-8` |
| Quem o corre | **Alguém que não o escreveu**: um operador, com o acesso da equipa ao cluster (linha (o) do ADR-L013), e quem testa, com o telemóvel |
| Quem testa | **Só o fundador, com o telemóvel dele** (linha (b2) do ADR-L013): o ambiente está fora de Angola e não há parecer. É risco aceite por ele, *(a confirmar por parecer)*. Qualquer outra pessoa espera pelo parecer |
| Evidência | [`../evidencia/KAM-281.md`](../evidencia/KAM-281.md) e, depois da campanha, `../evidencia/KAM-281-campanha.json` |
| Estado | **Proposta, por correr.** Os comandos têm ensaio; a campanha espera pelas chaves do fundador e pelos PR da onda |

> **O que este guião prova, e o que não prova.** Prova que uma pessoa compra pelo WhatsApp, num cluster sem
> simuladores, do primeiro «olá» ao aviso de paga, com a referência certa no telemóvel e o stock a descer uma
> vez. **Não prova um pagamento real** (é a *sandbox* do facilitador que o simula; decisão P1 do fundador) e não
> prova `prod`. A lista inteira do que fica de fora está no §6, e vai em cada exportação.

---

## 0. As regras que valem do princípio ao fim

1. **O telefone de quem testa não se escreve em lado nenhum**: nem neste guião, nem na tabela das medições, nem
   num registo, nem num chat, nem num ficheiro. Quem testa regista o telemóvel **directamente na app de teste da
   Meta**, ele próprio. O comando não o recebe e não o lê: a base guarda-o cifrado, e as leituras não o tocam.
2. **O consentimento de quem testa** é escrito e guardado **fora do repositório** (linha (b1)).
3. **Uma corrida de cada vez, e só quem testa escreve à loja.** Uma segunda pessoa na janela torna a corrida
   inválida (§4): não há como separar as duas sem ler telefones, e não se lêem.
4. **O LLM só vê o catálogo.** Nenhum passo da compra leva uma mensagem do cliente a um modelo; uma chamada a um
   modelo durante a corrida torna-a inválida (ADR-L013 §7).
5. **Nada muda em `prod`.** O diff do §7 sai vazio.
6. **A pasta da campanha fica fora do repositório.** O comando recusa uma `--pasta` dentro dele. Tudo o que lá
   entra passa pelo mesmo funil, que recusa forma de telefone antes de gravar.

Nos comandos abaixo, `<kubeconfig>` é o ficheiro de acesso próprio da campanha (nunca o da máquina), `<contexto>`
o nome do contexto dentro dele, `<pasta>` a pasta da campanha (fora de qualquer repositório; o comando recusa uma
com um `.git` acima) e `<valores>` o ficheiro de valores da loja do KAM-276 (o ambiente, a marca de dados fictícios
e os identificadores da Meta, sem segredos). Nenhum dos quatro se escreve no repositório.

```bash
cd tools
export PYTHONIOENCODING=utf-8
A="--ambiente staging --kubeconfig <kubeconfig> --contexto <contexto> --pasta <pasta>"
```

---

## 1. Antes da campanha

Cada passo diz o que se faz, quem o faz, a prova e o prazo. Um passo sem prova não está feito.

| # | Passo | Quem | O que se faz | Prova | Prazo |
|---|---|---|---|---|---|
| 1.1 | Consentimento | fundador | Escreve e guarda, fora do repositório, o consentimento para usar o telemóvel dele nesta campanha | Diz à coordenação que existe; o texto não entra aqui | antes de 1.2 |
| 1.2 | As chaves de terceiros | fundador | Põe no cofre as chaves da app de teste da Meta, do *token* do canal, da *sandbox* do facilitador e do fornecedor do LLM, e o *token* de serviço do cofre no nó (§1.2.1) | A confirmação do §1.2.1 diz `True` em cada nome; os nomes no ConfigMap dos nomes; nenhum valor sai do nó | antes de 1.3 |
| 1.3 | Os segredos e a pilha | operador | `python -m k3s_staging --root .. segredos …` no nó, com o cofre, e `python -m k3s_staging --root .. aplicar --ambiente staging --kubeconfig <kubeconfig> --contexto <contexto>` | O `aplicar` sai com 0: todos os serviços prontos | 30 min |
| 1.4 | A loja, de raiz | operador | A primeira corrida da loja usou identificadores fictícios da Meta: `python ../db/loja_staging.py … limpar --destruir-volumes`, `aplicar` outra vez (base nova), e a ordem do KAM-276 com os identificadores reais: o `provisionar-screening` do `infra/llm/chaves.py` (o `limpar` apaga também a base do LiteLLM e a chave `plataforma-screening`; um `semear` antes dela grava o `stg-cabo` como `condicional`, e essa linha *append-only* fica até à base seguinte), `semear --sem-activar`, a conta do facilitador (KAM-278), `semear`, o `segredos` outra vez se o 1.3 saiu com 1 por o consumidor ainda não correr (o *token* do canal cifra-se nele, KAM-296), `aplicar` e `verificar` | O `verificar` abre a credencial; o `contar` diz as linhas da loja | 30 min |
| 1.5 | O telemóvel na app | quem testa | Regista o próprio telemóvel como destinatário de teste na app da Meta, pela consola da Meta. O número da loja tem de ser real (um número de produção registado na WABA): o número de teste da Meta recusa o envio ao BSUID com o erro 131030, e a loja só responde por BSUID quando o tem | A primeira mensagem do §2 tem resposta | antes de 1.6 |
| 1.6 | A saúde | operador | `python -m compra_real --root .. saude $A` | `saude.json` com `estado: verde`: todos os Deployments prontos nas duas amostras, **zero reinícios** e os mesmos Pods ao fim de **10 minutos**, e uma sonda de prontidão em cada serviço (a prova de saúde dele) | 10 min |
| 1.7 | Nenhum simulador | operador | `python -m compra_real --root .. conferir $A` | `conferencia.json` sem achados (§3); com um achado, **pára aqui** | 1 min |

### 1.2.1 O cofre no nó: o Doppler e o *token* de serviço

O `segredos --doppler` corre o guião no nó com `doppler run -- python3 -` (`../../tools/k3s_staging/valores.py`):
as chaves de terceiros e as cifradas chegam-lhe pelo ambiente do nó, e **sem o `doppler` no nó não há porta para
um valor externo**, porque o `ssh` não leva o ambiente desta máquina. Decisão do fundador de 2026-12-05: o nó tem
o CLI do Doppler, e só ele, instalado pelo repositório `apt` oficial e assinado. O *token* de serviço é **só de
leitura** e do projecto de `staging`. Põe-no o fundador **directamente no nó**: o *token* nunca passa pelo chat nem
pelo repositório.

**A instalação, como `root` no nó, uma vez.** A impressão digital da chave tem de acabar em `DE2A7741A397C129`:

```bash
curl -sLf --retry 3 --tlsv1.2 --proto '=https' \
  'https://packages.doppler.com/public/cli/gpg.DE2A7741A397C129.key' \
  | gpg --dearmor -o /usr/share/keyrings/doppler-archive-keyring.gpg
gpg --show-keys /usr/share/keyrings/doppler-archive-keyring.gpg
echo 'deb [signed-by=/usr/share/keyrings/doppler-archive-keyring.gpg] https://packages.doppler.com/public/cli/deb/debian any-version main' \
  > /etc/apt/sources.list.d/doppler-cli.list
apt-get update && apt-get install -y doppler
doppler --version
```

**O *token*, pelo fundador, como `root` no nó.** O `read -rs` lê o *token* sem o mostrar, e o valor não entra
na linha de comando, por isso o histórico da *shell* guarda só esta linha. O `printf` é interno da *shell*, e por
isso o valor também não aparece na lista de processos:

```bash
read -rs DOPPLER_TOKEN && printf '%s' "$DOPPLER_TOKEN" | doppler configure set token --scope / && unset DOPPLER_TOKEN
```

**A confirmação, sem mostrar valor nenhum.** Sai uma linha por nome, com `True` ou `False`:

```bash
doppler run -- python3 -c 'import os; [print(n, bool(os.environ.get(n))) for n in ("KAMBA_SECRET_PROXYPAY_API_KEY", "LOJA_TOKEN_DO_CANAL")]'
```

Com `True` nos dois, o 1.3 corre com `--doppler`. O `segredos` diz só nomes e contagens. Um `False` quer dizer que
o *token* abre o projecto mas falta essa chave no cofre. Um erro do `doppler` quer dizer que o *token* não ficou
configurado ou não abre o projecto.

A leitura do *token* pela entrada (`doppler configure set token` sem o valor no argumento) é a forma que a
documentação do Doppler dá, e é INDÍCIO até à primeira corrida no nó.

---

## 2. Cada corrida — três, seguidas

Uma corrida é uma compra inteira. O operador abre-a e fecha-a; quem testa faz a compra no telemóvel. Os prazos
com **critério** são os do bloco; os outros são *proposta*, servem para quem testa saber quando esperar, e não
decidem o verde.

| # | Passo | Quem | O que se faz | Prova | Prazo |
|---|---|---|---|---|---|
| 2.1 | Abrir | operador | `python -m compra_real --root .. inicio $A`. Confere outra vez as peças (§3) e guarda o instante da base e o stock | `corrida-N.inicio.json`; sai com **1** se houver uma peça emulada, e então a corrida já é **inválida** | antes de 2.2 |
| 2.2 | A mensagem | quem testa | Manda ao número de teste da loja uma mensagem a pedir um produto da loja (um cabo, um carregador ou uns auriculares) | Uma resposta da loja no telemóvel | **15 s** (critério) |
| 2.3 | A pesquisa | quem testa | Lê a resposta: o produto, com o preço | O produto é da loja de ensaio | 15 s, *proposta* |
| 2.4 | O carrinho | quem testa | Pede **uma** unidade | A resposta traz o botão de confirmação | 15 s, *proposta* |
| 2.5 | A confirmação | quem testa | Toca no botão | Uma encomenda criada (a medição conta-a) | 15 s, *proposta* |
| 2.6 | A referência | quem testa | Espera a mensagem com a entidade, a referência e o valor, e **apenas lê** a referência | A mensagem chega | 60 s, *proposta* |
| 2.7 | O pagamento | operador | `python -m compra_real --root .. pagar $A`: o pagamento simulado da *sandbox* (E2, CONFIRMADO) sobre a referência pagável da loja, pelo comando do KAM-297, que corre no Pod do `pay` com a chave do cofre do nó e recusa fora da *sandbox* e de `staging`. Com mais do que uma referência pagável, `--cobranca <id>`. **Não se paga dinheiro** | `corrida-N.pagamento.json`, com a *sandbox* a aceitar (`POST /payments` 2xx); sem ele, o passo repete-se | assim que 2.6 chega |
| 2.8 | A `paga` | sistema | O *callback* assinado chega à borda, o ledger regista-o e a encomenda passa a `paga` | Medido em 2.10 | **60 s** depois do pagamento (critério) |
| 2.9 | O aviso | quem testa | Espera o aviso de paga | **Um** aviso no telemóvel, e não dois | 60 s, *proposta* |
| 2.10 | Fechar | operador e quem testa | `python -m compra_real --root .. medir $A --referencia-stdin`; quem testa **dita a referência que viu no telemóvel**, e o operador escreve-a na entrada do comando (nunca num argumento). Se a Meta ou o facilitador estiveram em baixo, junta-se `--indisponivel meta` ou `--indisponivel facilitador`; se entraram dados reais de loja, `--dados-reais` | `corrida-N.json`, com o estado da corrida (§4). A referência compara-se e sai: na pasta fica só se era igual | logo depois de 2.9 |

**O pedido do pagamento simulado (2.7) é o do comando do KAM-297** (`services/pay/src/sandbox.ts`): `POST /payments`
com o `reference_id` inteiro e o `amount` em texto, na forma da documentação v2 do facilitador. Essa forma é
**INDÍCIO** até a primeira corrida com as chaves: se a *sandbox* mostrar outra, o comando segue a medida, antes de a
corrida contar.

**A rota do cancelamento mede-se uma vez, antes da campanha:** `python -m compra_real --root .. cancelamento $A`
cria duas referências de 1,00 Kz e grava `cancelamento-N.json`. A de controlo paga-se, e prova a forma do pedido.
A outra cancela-se, cancela-se outra vez e tenta pagar-se. Sai com **0** (`sandbox_cancelamento_verificado`) só com
o controlo aceite, o primeiro cancelamento aceite e o pagamento da cancelada recusado. Os pagamentos aceites tiram-se
da fila no fim. Se a saída disser `sandbox_fila_por_limpar`, ficaram na fila da *sandbox* pagamentos que não são de
cobrança nossa: a reconciliação alerta-os como órfãos, e quem os destapa é ops (KAM-056, §8 regra b).

**Antes do 2.7, confirme no painel que a única referência por pagar da loja é a da corrida.** O comando paga a
única pagável e não diz qual (o *logger* não leva uuids). Uma referência de outra corrida ainda pagável seria paga
no lugar da desta. Se o `pagar` sair com `sandbox_pagar_ja_na_fila`, o pagamento anterior foi aceite e a resposta
perdeu-se: não se repete.

**Entre corridas.** Uma corrida paga desce uma unidade a um stock de vinte: as três cabem. Uma corrida que fica
por pagar prende a unidade (não há expiração automática nesta onda, 9A): o stock repõe-se com
`python ../db/loja_staging.py … semear`, que sobe a quantidade e **não liberta reservas** (KAM-276, 5A), e a
limpeza recusa enquanto uma referência da loja ainda se puder pagar (o prazo dela e duas horas de folga).

---

## 3. Nenhum simulador: o que se confere, e quando

O `conferir`, o `inicio` e o `medir` lêem do cluster as cargas (Deployments, StatefulSets, DaemonSets e
CronJobs), os ConfigMaps e os Pods — **nunca um Secret** — e comparam-nos **inteiros** com o que o `aplicar` põe
no cluster a partir da árvore do *commit* registado em cada corrida:

| Comparação | O que apanha |
|---|---|
| Cada carga contra o manifesto do mesmo nome: imagens (também dos contentores de arranque), comando, argumentos, variáveis, `envFrom`, montagens e volumes | uma peça trocada por outra imagem ou outro programa, um *proxy* de saída trocado, uma variável a mais |
| Cada ConfigMap versionado (os moldes, os ficheiros dos serviços, o do resolvedor) pelo conteúdo | um molde que muda a base do facilitador, um resolvedor que manda um nome para outro sítio |
| Uma carga a mais ou a menos, e um Pod que não seja de um Deployment nem de um passo | uma peça posta ao lado da pilha |

E dá o número da peça do §6 do ADR-L013 quando a diferença o diz:

| Sinal | Peça |
|---|---|
| Um Deployment, um Pod ou uma imagem do simulador da Meta | 34 |
| `KAMBA_META_GRAPH_BASE` num contentor, ou numa chave ou num valor de qualquer ConfigMap | 27 |
| A base do facilitador diferente da *sandbox* do `env.yaml` de `staging` | 17 |
| O adaptador do facilitador desligado | 16, 35 |

E na base, depois da corrida (`medir`):

| Sinal | O que quer dizer |
|---|---|
| Uma chamada a um modelo na janela | o LLM viu mais do que o catálogo |
| Mais de um contacto, além do dono, a receber resposta da loja pelo WhatsApp | não foi só quem testa |
| A cobrança por outro adaptador, a confirmação sem autenticação do facilitador, ou a `paga` por outra via | o pagamento não foi o do facilitador (o `ManualProvider`, peça 35) |

**O que a conferência não vê, e fica dito:** uma chamada a um modelo que não passe pelo registo de chamadas
(`dat.llm_call_log`), e uma segunda pessoa que escreva à loja e não receba resposta nenhuma. Uma forma de emular
que nenhuma das comparações apanhe entra no `tools/compra_real/cluster.py`, com ensaio, antes da corrida seguinte.

---

## 4. O que conta como verde, e os três estados que não contam

**Uma corrida é verde** quando cumpre tudo, e só então:

- a primeira resposta chega ao telemóvel em **15 s ou menos**: da chegada da mensagem ao GWY até a Meta dizer que a
  entregou (o tecto do KAM-078, em cada corrida e não o p95 de 20 execuções dele);
- a encomenda chega a `paga` em **60 s ou menos** depois de o *callback* do facilitador trazer o pagamento (o prazo
  do KAM-078), e o pagamento foi confirmado **pelo *callback***: apanhado só pela reconciliação, a corrida não é
  verde;
- a referência que quem testa viu no telemóvel é **igual** à da cobrança, e a mensagem enviada leva-a;
- **um** aviso de paga (gravado uma vez, e aceite pela Meta uma vez, contando o reenvio), **um** `order.paid`, e a
  cadeia do ledger intacta;
- o disponível de cada produto desce **uma vez**, e só a quantidade pedida, sem reserva presa;
- **uma** encomenda na janela.

| Estado | Quando | Conta como verde? |
|---|---|---|
| **verde** | Todos os critérios de cima, e nenhum dos de baixo | sim |
| **vermelho** | Um passo falhou: um tempo acima do tecto ou sem tempo, a encomenda fora de `paga`, a referência diferente, dois avisos, o stock errado, ou a corrida aberta e não medida | não |
| **inconclusivo** | A Meta ou o facilitador indisponíveis: dito por quem testa (`--indisponivel`) ou pela base (`provider_indisponivel`, `criacao_incerta`). As falhas que houver ficam escritas ao lado | **não** |
| **inválido** | Uma peça emulada (§3), um modelo chamado na janela, outra pessoa a escrever à loja, o pagamento por outro caminho, ou **dados reais** de loja. As travas só deixam correr num ambiente que se declara sintético e com a marca de dados fictícios da loja, e as leituras só olham para a loja fictícia; o resto não se vê por máquina, e quem testa declara-o (`--dados-reais`) | não |

**A campanha é verde** com a pilha saudável (1.6), conferida (1.7), e as **últimas três corridas seguidas
verdes**. As anteriores ficam na evidência com o estado que tiveram. Uma corrida inválida em qualquer ponto
torna a campanha inválida, e também um buraco na numeração das corridas da pasta. Os tempos medem-se na base,
pelo relógio dela: a ida do telemóvel até ao GWY é da Meta e não está no número; o tempo até a Meta aceitar a
resposta e o tempo desde o instante do facilitador vão na tabela como informação.

**A `v_transfer_audit` não tem de ficar vazia.** Lista cada chamada do *screening* do catálogo como violação, porque
não lê a finalidade de catálogo (KAM-274). A tabela leva a contagem, e não é critério.

---

## 5. O fim da campanha: exportar, e só depois destruir

As duas fases são **por esta ordem**, e a segunda não se salta:

| # | Passo | Quem | O que se faz | Prova | Prazo |
|---|---|---|---|---|---|
| 5.1 | Exportar | operador | `python -m compra_real --root .. exportar --pasta <pasta> --saida ../docs/evidencia/KAM-281-campanha.json`: a campanha classificada, com as contagens do ledger e da auditoria, os tempos e os identificadores internos | O ficheiro, gravado pelo funil; e `python -m compra_real --root .. varrer ../docs/evidencia/KAM-281-campanha.json ../docs/evidencia/KAM-281.md` sai com 0 | no dia |
| 5.2 | Destruir | operador | `python ../db/loja_staging.py --kubeconfig <kubeconfig> --contexto <contexto> --env-file <valores> limpar --destruir-volumes`: os volumes da base, da fila e do armazenamento (ADR-L013, linha (b3), opção i) | A saída diz os volumes destruídos, e o comando só acaba quando nenhum PVC nem PV deles resta no cluster | no dia, depois de 5.1; se uma referência da loja ainda se puder pagar, o comando recusa, e a destruição espera pelo fim do prazo dela (24 h) e da folga (2 h) |
| 5.3 | O resto | operador e quem testa | O operador apaga a pasta da campanha e o ficheiro de acesso; quem testa tira o telemóvel da app da Meta | Dito à coordenação | no dia |

**Porque é a destruição e não o caminho do produto:** o apagamento por contacto não apaga hoje a conversa, e a
retenção não a purga (ADR-L013, linha (b)). Só a destruição dos volumes apaga tudo, e o ledger e a auditoria vão
com ela — por isso as contagens deles exportam-se antes.

---

## 6. O que a campanha não prova, mesmo verde

- **O pagamento real.** A *sandbox* do facilitador simula-o, e conta por decisão do fundador (P1): **pagamento
  real não provado**.
- Carga, alta disponibilidade e backups (o ambiente não tem nenhum dos três; linhas (d) e (g)).
- O Vendedor com LLM (segunda onda), voz, *handoff*, reembolso.
- **A confirmação do dono** (KAM-277, 8A): a loja só tem ofertas que não a pedem.
- **A expiração automática da reserva** (KAM-277, 9A; KAM-289): uma referência por pagar prende o stock até à
  limpeza.
- **Um pagamento com valor diferente**: ninguém consome o `payment.failed`, e a encomenda fica à espera, só com
  alerta.
- **`prod`**: nada do que aqui corre fecha uma caixa do KAM-077, do KAM-078 nem do KAM-108.

---

## 7. Nada muda em `prod`

```bash
git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml \
  infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml
```

Sai vazio. Corre-se antes da campanha, sobre a árvore que se aplicou.

---

## 8. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Guião criado pelo **KAM-281**: os passos, os prazos, as provas, os quatro estados, a ordem do fim e o que fica por provar | KAM-281 |
| 1.1 | Dezembro 2026 | **KAM-296:** o passo 1.4 deixa de pedir a `credencial` da loja, que saiu; o *token* do canal entra cifrado pelo `segredos` do nó, e numa pilha de raiz corre-se outra vez depois do `aplicar` | KAM-296 |
| 1.2 | Dezembro 2026 | **KAM-297:** o passo 2.7 passa a ser o comando `pagar` (o pagamento simulado da *sandbox*, no Pod do `pay`), e a rota do cancelamento mede-se com o `cancelamento` antes da campanha. A forma do pedido continua INDÍCIO até à primeira corrida com as chaves. Escrita como 1.1 e renumerada na integração, depois do KAM-296 | KAM-297 |
| 1.3 | Dezembro 2026 | **KAM-309**, por decisão do fundador de 2026-12-05: o §1.2.1 põe o CLI do Doppler no nó pelo `apt` oficial e assinado, e diz o comando do *token* de serviço (lido sem eco e fora do histórico) e a confirmação sem valores. O 1.2 passa a pedir a confirmação | KAM-309 |
| 1.4 | Dezembro 2026 | **KAM-318**, da primeira demo com o `ManualProvider`: o 1.4 provisiona a chave do *screening* antes do `semear`, e o 1.5 pede um número real da loja, porque o de teste da Meta recusa o BSUID | KAM-318 |
