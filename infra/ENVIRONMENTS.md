# Matriz de ambientes

| Campo | Valor |
|---|---|
| Documento | Infraestrutura — matriz de ambientes `dev` / `staging` / `prod` |
| Versão | 1.7 |
| Data | Dezembro de 2026 |
| Classificação | Documento de Referência — Interno; **verificado por máquina** |
| Ticket | KAM-075 (EPIC-08) |
| Documento-fonte | `../docs/tecnica/09_Topologia_Operacao_Escala.md` §6 (a matriz), §4.4 (as formas de *compute*), §5.3 (portabilidade) |
| Relacionados | [`PORTABILIDADE.md`](PORTABILIDADE.md), [`README.md`](README.md), [`../docs/adr/ADR-L007-ferramenta-de-iac.md`](../docs/adr/ADR-L007-ferramenta-de-iac.md) |

> **Este documento não é uma cópia do doc 09 §6: é a sua forma verificável.**
> Cada linha abaixo tem uma **chave**, e a chave aponta para um campo de
> `envs/<ambiente>/env.yaml`. O `tools/env_lint`, dentro do gate 2, lê as duas
> superfícies e **falha quando discordam**. Uma divergência entre a tabela e a
> configuração deixou de ser possível por descuido — que é a única coisa que
> uma matriz escrita à mão não garantia.

---

## 1. Como se lê

Cada célula começa pelo **token canónico** em código inline. É esse token, e só
esse, que o `env_lint` compara com o YAML; a prosa a seguir é para quem lê.

```text
| Dados | `dados.classe` | `synthetic` | `synthetic` | `synthetic` (`real` só após D1 e APD) |
                                                        ^^^^^^^^^ comparado
                                                                   ^^^^^^^^^^^^^^^^^^ prosa
```

O token é minúsculo, sem espaços e sem acentos, de propósito: um valor que se
compara byte a byte não pode depender de como alguém escreveu «não-root».

---

## 2. As sete linhas do doc 09 §6

| Aspecto | Chave | `dev` | `staging` | `prod` |
|---|---|---|---|---|
| Dados | `dados.classe` | `synthetic` | `synthetic` — **nunca** cópia de `prod` | `synthetic` — passa a `real` só com D1 **e** `apd_ref` (§5) |
| Compute | `compute.forma` | `compose-local` | `4vcpu-16gb` — a pedido | `8vcpu-32gb` — NVMe ≥ 200 GB (doc 09 §4.4) |
| Meta | `meta.modo` | `mock` — *webhook* com corpo assinado por segredo de teste | `numero-de-teste` — WABA de teste da app Meta de *staging*; **e, na semana 1–3, 1–3 números +244 reais** para o *spike* de coexistência (H3) — ver §5.1 | `producao` — números dos clientes via Embedded Signup v4 |
| Facilitador | `facilitador.modo` | `mock` | `sandbox` — ProxyPay em `api.sandbox.proxypay.co.ao` (§4) | `producao` — por PME |
| LLM | `llm.modo` | `chave-de-teste` — *budget* mínimo | `chave-propria` — *budget* baixo | `chaves-virtuais-por-tenant` |
| Segredos | `segredos.projecto` | `local` — não reutilizáveis, sem projecto remoto | `kamba` — projecto Doppler, configuração `stg` (§7) | `kamba` — projecto Doppler, configuração `prd` (§7) |
| Acesso | `acesso.modo` | `equipa` | `equipa` | `break-glass-auditado` — registo em `audit_log` |

**As sete chaves são as sete que o critério 1 do KAM-075 nomeia** — dados,
compute, Meta, facilitador, LLM, segredos, acesso — e são as sete que o
`env_lint` verifica contra `envs/*/env.yaml`.

### 2.0 O acesso de excepção, em `staging` e em `prod` (KAM-259, KAM-263)

A linha «Acesso» fica como está: a equipa entra em `staging` como em `dev`, e
`prod` não tem acesso de equipa. **O acesso de excepção é o mesmo nos dois** — o
de quem não é da equipa em `staging` (o revisor do KAM-074) e o de `prod`, onde a
lista de chaves de administração fica vazia
([`envs/prod/main.tf`](envs/prod/main.tf)) — e passa pela conta `breakglass` do
[`modules/host-base/`](modules/host-base/), decisão do fundador de 2026-11-25
(opção A, bloco do KAM-259):

- o `sshd` corre sempre o portão
  [`kamba_breakglass.py`](modules/host-base/kamba_breakglass.py) — é a *shell*
  de login da conta e o `ForceCommand` —, que pede um prazo (no máximo sete
  dias) e uma razão, e dá à sessão um identificador;
- o portão, como root, escreve `breakglass.open` no `audit_log` — o actor (a
  impressão digital da chave), o ambiente e o *host*, e o resumo da sessão, da
  razão e do prazo — e **só depois de a linha estar escrita** abre a *shell*
  como a conta, num *scope* do systemd; sem a linha, a sessão acaba sem
  *shell*;
- quando a *shell* fecha, por saída, por prazo ou por sinal, pára o *scope* e
  escreve `breakglass.close`.

O portão não abre caminho de rede: o SSH até ele entra como o resto do SSH do
*host*, só pelo `wg0` (as regras `nftables` da preparação do KAM-077).

**Os perfis (KAM-263).** Decisão do fundador de 2026-11-27 (bloco do KAM-262,
opção 3): cada chave da lista `chaves_ssh_de_breakglass` de um ambiente declara
o seu perfil, e a sessão dessa chave só faz as acções dele, além da *shell* sem
privilégios:

| Perfil | Acções | Ambientes |
|---|---|---|
| operação | o estado dos serviços, os registos de um serviço e o reinício de um serviço | `staging` e `prod` |
| revisão | a entrada num contentor, como o utilizador sem privilégios do serviço | só `staging` (o A5 do revisor do KAM-074) |
| pagamentos | ver, libertar e recusar pagamentos retidos, parar e retomar as confirmações de uma loja, e descartar um `payment.*` da fila de mortos | `staging` e `prod` |

**O perfil de pagamentos (KAM-484)** entrou pela decisão do fundador de 2026-12-25, que alarga a de 2026-11-27. Difere dos outros dois:

- não abre *shell*: abre uma consola que só aceita os comandos desta lista, e as acções não estão no `sudoers`;
- cada chave leva também o código da pessoa que a tem, e é esse que a base conta. Duas chaves da mesma pessoa contam por uma;
- libertar, retomar e descartar pedem duas pessoas, em duas sessões; recusar e parar, uma;
- quando o prazo acaba, a sessão fecha, mesmo a meio de uma pergunta.

As linhas que se seguem são dos perfis de operação e de revisão, salvo a da `breakglass.action`, que é de todos.

- cada acção corre por um comando fixo do portão, um dos que o `sudoers` da
  conta enumera, sem argumentos variáveis, e sobre um serviço de uma lista
  fechada do [`modules/host-base/`](modules/host-base/) (`servicos_de_operacao`
  e `servicos_de_contentor`, fixadas pela decisão do fundador de 2026-12-05).
  A lista da entrada num contentor nunca inclui a base, e em `prod` é vazia;
- o portão escreve `breakglass.action` no `audit_log` **antes** de a acção
  correr, com o actor da sessão aberta e o resumo da sessão, da acção e do
  serviço; sem a linha, a acção não corre;
- quando uma sessão de revisão fecha, o portão reinicia cada serviço em que
  ela entrou, e cada reinício tem a sua linha `breakglass.action` antes; sem a
  linha, esse serviço não reinicia (decisão do fundador de 2026-12-05);
- uma chave de revisão na lista de `prod` recusa-se duas vezes: a validação do
  módulo não a renderiza, e o portão não lhe abre sessão. Uma chave sem perfil
  válido também não abre sessão.

A conta continua sem grupos (nem `sudo` livre, nem `docker`), e o mecanismo é
o mesmo nos dois ambientes: o que muda é a lista de chaves e o perfil de cada
uma.

Por isso o `acesso.modo` de `staging` não mudou: o modo descreve o acesso da
equipa, e o de excepção é igual nos dois ambientes que têm *host*. Os ensaios
estão em [`../db/tests/test_breakglass.py`](../db/tests/test_breakglass.py);
nenhum correu num *host*, porque nenhum existe (§6). O ambiente de validação
em k3s só serve o perfil de pagamentos, posto pelo
[`k3s/instalacao/acesso-de-excepcao.sh`](k3s/instalacao/acesso-de-excepcao.sh)
(linha (o) do [`../docs/adr/ADR-L013-ambiente-de-validacao.md`](../docs/adr/ADR-L013-ambiente-de-validacao.md)):
os outros dois são do `host-base`. Em `prod` põe-no o
[`k3s/instalacao/consola-de-producao.sh`](k3s/instalacao/consola-de-producao.sh), com
a ordem do fundador, duas pessoas e o SSH fechado à Internet (KAM-613). O `host-base`
aponta o portão para a base no k3s; as acções dos perfis de operação e de revisão
continuam a ser do Docker, e no k3s não funcionam.

### 2.1 Uma divergência de contagem, registada em vez de corrigida em silêncio

O critério 1 diz «as **7** linhas do doc 09 §6». A tabela do doc 09 §6 tem
**oito** linhas: as sete acima mais **Factura AGT**. As duas leituras possíveis
são (a) o critério conta mal, (b) o critério escolhe deliberadamente sete das
oito, e a lista entre parênteses — que nomeia exactamente estas sete — favorece
(b).

Seguiu-se a **letra do critério**: as sete nomeadas são as verificadas. A oitava
está em §3, fora do conjunto verificado, com a razão. **Não se corrigiu o
critério**: alterar um critério de aceitação não é acto de quem o executa.

---

## 3. A oitava linha do doc 09 §6, e porque não é verificada aqui

| Aspecto | `dev` | `staging` | `prod` | Porque fica fora |
|---|---|---|---|---|
| Factura AGT | Mock | Sandbox do parceiro (Vero: sandbox que não submete à AGT, **INDÍCIO**) | Produção | Não tem superfície de configuração neste ticket. O parceiro de factura e a data da fase 2 são **INDÍCIO / NÃO VERIFICADO** no doc 09 §19, ligados à **D7**; a facturação é de outro epic. Verificar um campo cujo valor depende de uma decisão aberta seria fixar a decisão |

O estado **INDÍCIO** da sandbox Vero é herdado do doc 09 §6 e não foi promovido.

---

## 4. Factos de terceiros citados nesta matriz, com o seu estado

| Afirmação | Estado | Fonte |
|---|---|---|
| Sandbox ProxyPay em `api.sandbox.proxypay.co.ao`; OPG `900000000` aceita, `900002004` dá *timeout*, `900003000` recusa | **CONFIRMADO** | doc 09 §6; bloco do KAM-075 |
| Sandbox AppyPay existe | **INDÍCIO** | doc 09 §6. Não promovido: `facilitador.sandbox_appypay` fica `indicio` no YAML, e é por isso que o `env_lint` não exige um *endpoint* para ela |
| Número de teste da Meta não prova coexistência nem Embedded Signup reais | **INDÍCIO** (confirmação escrita pendente, **D5**) | doc 09 §6, nota final |
| Preços e cotações de alojamento | **NÃO VERIFICADO** | doc 09 §19. É o que impede o critério 7 — ver §6 |

---

## 5. `kamba_data_class`: como `prod` deixa de ser sintético

O campo `dados.classe` é o `kamba_data_class` do critério 4. Tem dois valores,
`synthetic` e `real`, e a passagem de um ao outro **não é uma edição de uma
linha**: o `env_lint` recusa `real` sem as duas referências.

```yaml
dados:
  classe: real
  decisao_d1: "<referência da decisão D1: documento, data e assinatura>"
  apd_refs: ["<n.º de protocolo da APD>"]
```

Falta uma das duas, ou está vazia, e o gate 2 falha com `real-sem-d1` ou
`real-sem-apd-ref`. **Hoje os três ambientes estão em `synthetic`** e as duas
referências estão a `null` e `[]`, porque:

- a **D1** está `em branco` em `../docs/tecnica/evidencia/validacao/GoLive_Gate.md`
  linha A1, e depende de ≥ 3 cotações das quais nenhuma foi pedida;
- existem **0 de 14** destinos com `apd_ref`, pela linha B2 do mesmo documento.

Isto não é um atraso deste ticket: é o estado correcto. O que este ticket
acrescenta é que passar a `real` por distracção deixou de ser possível.

> **O que este mecanismo não é.** A lógica do gate de transferência **por
> destino** é do KAM-069 e a tabela `tenant_destinations` não existe (linha D1t
> do `GoLive_Gate.md`). Aqui recusa-se o **ambiente**; lá recusa-se o
> **destino**. Marcar a linha D1t com este trabalho seria promover uma coisa a
> outra.

> **E o que este mecanismo verifica é a FORMA, não a existência da decisão.** O
> gate recusa a **ausência** de duas cadeias bem formadas; não sabe se a D1 foi
> decidida nem se o protocolo existe na APD. Um `decisao_d1:
> "D1/2026-11-02/inventada"` com um `apd_ref` inventado passa — medido em
> revisão adversarial. A barreira vale contra a **distracção**, que é o modo de
> falha real (uma linha mudada sem ninguém ver), e não contra quem queira
> contorná-la. O que impede a entrada de dados reais de verdade é o
> `GoLive_Gate.md`, que é um acto humano com assinatura, e nada em `infra/` o
> substitui. Isto está dito pela mesma razão por que o lint diz que o `apd_ref`
> é validado na forma: uma barreira cuja força não está escrita lê-se como mais
> forte do que é.

### 5.1 A cláusula dos números +244 reais, e a tensão que ela cria

A linha «Meta» do doc 09 §6 prevê, para `staging`, «na semana 1–3, **1–3
números +244 reais** para o *spike* de coexistência (H3)». Um número +244 real é
**dado pessoal**.

Isso está em tensão com a linha «Dados» do mesmo §6, que dá `staging` como
**sintético**, e com o DoD deste ticket («`dev`/`staging` sintéticos»). As duas
afirmações vivem na mesma tabela do documento-fonte.

**Não se resolve aqui, e não se esconde.** O que este ticket entrega é
`dados.classe: synthetic` em `staging`, verificado por máquina; o que não tem é
onde declarar a excepção das três semanas, porque declará-la seria decidir que
`staging` pode ter dados pessoais — e isso atravessa o ADR-008, a Lei 22/11
(Arts. 33.º–34.º) e a D5 (a disponibilidade dos números +244 é **INDÍCIO**, com
confirmação escrita pendente). É pergunta para quem conduzir o *spike* H3 e para
o parecer jurídico, não para a infraestrutura.

**Uma excepção escrita, e só uma, para o ambiente de validação (KAM-270).** O
fundador autorizou-a a 2026-12-01, e o
[`../docs/adr/ADR-L013-ambiente-de-validacao.md`](../docs/adr/ADR-L013-ambiente-de-validacao.md)
§4.1 tem-na por extenso:

- a loja é fictícia e o `dados.classe` **continua `synthetic`**; os únicos dados
  pessoais são os de quem testa a compra com o próprio telemóvel, com
  consentimento escrito guardado fora do repositório;
- os volumes destroem-se no fim de cada campanha;
- **se o ambiente estiver fora de Angola**, nenhuma campanha com telemóveis
  verdadeiros corre antes de parecer, a não ser com o telemóvel do próprio
  fundador e só com os dados dele. Ninguém confirmou a base legal disto: é risco
  aceite pelo fundador, *(a confirmar por parecer)*. Qualquer outra pessoa espera.

Isto **não** resolve a cláusula da semana 1–3 acima, que continua em aberto, e
**não** vale para `prod`.

### 5.2 O destino do LLM em `staging`: duas variáveis e uma linha (KAM-274)

A linha (h) do ADR-L013, pela forma A que o fundador decidiu a 2026-12-01. O
classificador de catálogo — e, desde o KAM-363 (2026-12-16), o `router` do Vendedor,
pela finalidade `conversa` — só chama o modelo em `staging` com as três coisas:

| Peça | Valor | Ausente | Em `prod` |
|---|---|---|---|
| `KAMBA_DADOS_DA_LOJA` | `ficticios`, e mais nenhum | Com a opção posta, o AGR não arranca | O AGR não arranca, com qualquer valor |
| `KAMBA_VALIDACAO_DESTINO_LLM` | O nome de **um** fornecedor | Tudo como antes: nega | O AGR não arranca, com qualquer valor |
| A linha da loja em `tenant_destinations` | `pendente`, escrita pelo comando | Nega | A linha sozinha nega, em qualquer ambiente |

Vazia conta como presente. Em `dev` a opção recusa-se também. **Não é o
`KAMBA_DATA_CLASS`**, que fica como estava.

O comando corre com a imagem do AGR e a palavra-passe do `kamba_batch`, depois de
a loja existir e antes do primeiro *screening*:

```text
python -m kamba_core.destinos.linha_de_validacao --loja <uuid> \
    --fornecedor <nome> --pais <AA> --retencao-zero sim|nao --sem-treino sim|nao \
    --finalidade classificacao_de_catalogo|conversa|visao
python -m kamba_core.destinos.linha_de_validacao --loja <uuid> \
    --fornecedor <nome> --pais <AA> --finalidade classificacao_de_catalogo|conversa|visao --retirar
```

Os dois booleanos são o que o fornecedor confirmou, mesmo que seja «não». O
comando audita na mesma transacção, recusa fora de `staging` e sem a marca,
recusa uma base com outra loja, e retirar tem efeito em 60 s. **As variáveis
ligam-se no *compose* de `staging`, de onde nascem os manifestos (KAM-275)**, com o
fornecedor do `llm/staging/aliases.yaml`, e em nenhum ficheiro que `prod` monte: um
ensaio confere as duas coisas (`tools/compose_prod/tests/test_llm_staging.py`).

O que o fundador decidiu a 2026-12-02 para esta onda (KAM-275): o fornecedor é a
Anthropic e o modelo do *screening* o `claude-haiku-5-5` (`llm/staging/`); a chave
virtual do *screening* tem tecto de **5 USD por mês**, passado ao
`python infra/llm/chaves.py provisionar-screening` em
`KAMBA_LLM_ORCAMENTO_USD_SCREENING`; e, sem confirmação escrita do fornecedor, a linha
do comando acima vai com `--retencao-zero nao --sem-treino nao`.

---

## 6. O que esta matriz **não** diz, e porquê

| O que falta | Porque falta | Onde se resolve |
|---|---|---|
| Fornecedor e região | **D1 em branco** — acto do fundador | D1; cotações em KAM-105 |
| Custo mensal por ambiente, a partir de cotação real | O critério 7 exige-o «não do doc 09». **Não existe nenhuma cotação**: `Alojamento_Cotacoes.md` registra «Nenhuma pedida». As *etiquetas* de custo estão definidas (§7); o número não | D1; KAM-105 |
| Tempo real de um *host* novo | **Nunca se aplicou nada.** Sem conta e sem fornecedor não há `apply` nem cronómetro — ver `README.md` §5 | D1, e depois este procedimento |
| Onde fica o estado do OpenTofu | É alojamento, logo ADR-008 e D1 | D1 |

---

## 7. O que este ticket acrescenta à matriz

Estas linhas não estão no doc 09 §6. Vêm dos Detalhes Técnicos do KAM-075 e são
verificadas pelo `env_lint` como as outras.

| Aspecto | Chave | `dev` | `staging` | `prod` | Estado |
|---|---|---|---|---|---|
| TTL do DNS | `dns.ttl_segundos` | `300` | `300` | `300` | ***Proposta*** do bloco do KAM-075. Entra no passo «DNS» dos 15 min do orçamento de RTO (doc 09 §8.2). **Não foi medida nenhuma propagação** — medir é do KAM-085 |
| Etiqueta de ambiente | `custo.etiquetas.kamba_env` | `dev` | `staging` | `prod` | Etiqueta de custo por ambiente (ADR-018). Aplica-se a todo o recurso que a costura do fornecedor criar |
| Etiqueta de classe de dados | `custo.etiquetas.kamba_data_class` | `synthetic` | `synthetic` | `synthetic` | Segue `dados.classe`; o `env_lint` exige que sejam iguais, senão a etiqueta mente sobre o que o recurso guarda |
| Custo mensal | `custo.mensal_usd` | `null` | `null` | `null` | **NÃO VERIFICADO** — ver §6 |
| Restauro aceite de | `dados.restauro_de` | `[]` | `[]` | `[]` | O controlo do critério 3: `staging` com `prod` nesta lista faz o gate falhar com `restauro-de-prod` |
| Configuração do cofre | `segredos.configuracao` | `dev` | `stg` | `prd` | KAM-344, decisão do fundador de 2026-12-11 (um só projecto `kamba`, «stg e prd»). **O que separa os ambientes é o par (projecto, configuração)**: o `env_lint` exige que nenhum par se repita (`par-repetido`) e que a configuração seja a que a tabela do `modules/host-base/main.tf` pede ao ambiente (`configuracao-divergente-do-modulo`). Emenda a linha «Segredos» do doc 09 §6, que nomeia um projecto por ambiente |

---

## 8. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Novembro de 2026 | Emissão inicial, KAM-075. As sete linhas nomeadas pelo critério 1, com chave por linha e token canónico por célula, comparadas com `envs/*/env.yaml` pelo `tools/env_lint` no gate 2. A oitava linha do doc 09 §6 (Factura AGT) registada em §3 fora do conjunto verificado, com a razão e a divergência de contagem do critério declarada em §2.1. O `kamba_data_class` e as duas referências que a passagem a `real` exige em §5; o que a matriz não diz, e a razão (D1), em §6. | Equipa KAMBÁ |
| 1.1 | Novembro de 2026 | KAM-259: §2.0 nova, o acesso de excepção em `staging` e `prod` pela conta `breakglass` e o portão que escreve `breakglass.open` e `breakglass.close` no `audit_log`. As sete linhas não mudam, e o `acesso.modo` de `staging` continua `equipa`. | Equipa KAMBÁ |
| 1.2 | Dezembro de 2026 | KAM-270: o §5.1 ganha a excepção de quem testa a compra no ambiente de validação, autorizada pelo fundador a 2026-12-01 (`../docs/adr/ADR-L013-ambiente-de-validacao.md` §4.1). As sete linhas e os *tokens* não mudam, e o `dados.classe` de `staging` continua `synthetic`. | Equipa KAMBÁ |
| 1.3 | Dezembro de 2026 | KAM-274: §5.2 nova, o destino do LLM em `staging` (linha (h) do ADR-L013): as duas variáveis, a linha da loja e o comando. As sete linhas e os *tokens* não mudam | Equipa KAMBÁ |
| 1.4 | Dezembro de 2026 | KAM-275: §5.2, as duas variáveis ligam-se no *compose* de `staging`, com o fornecedor dos *aliases* de `staging`; o fornecedor, o modelo, o tecto e os dois booleanos que o fundador decidiu. As sete linhas e os *tokens* não mudam | Equipa KAMBÁ |
| 1.5 | Dezembro de 2026 | KAM-263: o §2.0 ganha os perfis do acesso de excepção (operação e revisão), as listas fechadas de serviços (decisão do fundador de 2026-12-05), a linha `breakglass.action` por acção e o reinício, no fecho de uma sessão de revisão, dos serviços em que ela entrou. As sete linhas e os *tokens* não mudam, e o `acesso.modo` dos dois ambientes também não. | Equipa KAMBÁ |
| 1.6 | Dezembro de 2026 | KAM-344: a linha «Segredos» do §2 passa a `kamba` em `staging` e em `prod`, e o §7 ganha a linha `segredos.configuracao` (`dev`, `stg`, `prd`). Decisão do fundador de 2026-12-11 («kamba (stg, prd)»; «B, ticket próprio»): um só projecto Doppler, e os ambientes separam-se pelo par (projecto, configuração), que o `env_lint` verifica. | Equipa KAMBÁ |
| 1.7 | Dezembro de 2026 | KAM-484: o §2.0 ganha o perfil de pagamentos (decisão do fundador de 2026-12-25), que em `staging` se instala no servidor do k3s. As sete linhas e os *tokens* não mudam. | Equipa KAMBÁ (redigido por agente) |
| 1.8 | Dezembro de 2026 | KAM-613: o §2.0 diz como o perfil de pagamentos se instala em `prod`, no k3s, e que as acções de Docker lá não funcionam. As sete linhas e os *tokens* não mudam. | Equipa KAMBÁ (redigido por agente) |
