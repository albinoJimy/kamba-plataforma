# Migrações

Directório reservado pelo **KAM-001**; o conteúdo é do **KAM-003**.

As migrações do schema `platform` correm por **Alembic** (`docs/tecnica/09` §7). O padrão é **expand/contract**: acrescentar,
migrar dados, remover só numa versão posterior. Cada migração tem um `down` com corpo,
e o teste de subir/descer é o *gate* 8 (`make ci-8`).

O que o KAM-001 cria e que já se aplica aqui: o compose de desenvolvimento
levanta o PostgreSQL 18.6 com `vector` e `pg_trgm` activos e as duas bases
(`kamba_platform` e `kamba_chatwoot`) criadas vazias — ver
`infra/compose/postgres/initdb/`. O `initdb` não cria uma única tabela, de propósito:
as da `kamba_platform` são das migrações.

## Como se usa

Tudo a partir de `db/`, com a ligação configurada **só pelo ambiente** — não há
URL no `alembic.ini`, porque conteria uma palavra-passe.

```bash
python bootstrap.py                                        # como admin: cria os papéis de `ligacao.py` (e o do LiteLLM, abaixo)
python -m alembic -c migrations/alembic.ini upgrade head   # como kamba_migrator
python -m alembic -c migrations/alembic.ini downgrade base
```

| Variável | Para quê |
|---|---|
| `KAMBA_DB_HOST`, `KAMBA_DB_PORT` | Onde está a base (omissão `127.0.0.1:5432`) |
| `KAMBA_DB_NAME` | **Sem omissão**, de propósito |
| `POSTGRES_USER`, `POSTGRES_PASSWORD` | O admin da instância; só o `bootstrap.py` o usa |
| `KAMBA_SECRET_DB_MIGRATOR_PASSWORD` | `kamba_migrator` — DDL, dono das tabelas |
| `KAMBA_SECRET_DB_APP_PASSWORD` | `kamba_app` — `NOBYPASSRLS`, sem DDL |
| `KAMBA_SECRET_DB_BATCH_PASSWORD` | `kamba_batch` — `BYPASSRLS`, auditado |
| `KAMBA_SECRET_DB_RESOLVER_PASSWORD` | `kamba_resolver` — leitura estreita, antes de haver contexto (KAM-004) |
| `KAMBA_SECRET_DB_IDENTITY_PASSWORD` | `kamba_identity` — o único que lê `contact_endpoints` e `contact_deks` (KAM-008) |
| `KAMBA_SECRET_DB_AUDIT_PASSWORD` | `kamba_audit` — o único que lê `audit_log`; o `kamba_app` escreve e não lê (KAM-012) |
| `KAMBA_SECRET_DB_AGR_PASSWORD` | `kamba_agr` — o checkpointer: escreve o esquema `lg` e **não tem `USAGE` no `platform`** (KAM-026) |
| `KAMBA_SECRET_DB_PAY_HOOKS_PASSWORD` | `kamba_pay_hooks` — atende os callbacks de pagamento: grava o `payment_callbacks_inbox` (que **não tem `tenant_id`**) e resolve o `webhook_token` por função, antes de existir contexto de tenant (KAM-053) |
| `KAMBA_SECRET_DB_PAY_PASSWORD` | `kamba_pay` — o consumidor do PAY: o único com `EXECUTE` na porta que abre a `refund_cases` a partir de um `order.refund_requested`, e por isso o COM (`kamba_app`) não a abre (KAM-197) |
| `KAMBA_SECRET_DB_BREAKGLASS_PASSWORD` | `kamba_breakglass` — o portão do acesso de excepção a um *host*: `EXECUTE` na `breakglass_registar`, que escreve `breakglass.open`, `breakglass.close` e `breakglass.action` na cadeia de plataforma do `audit_log`, nas portas das decisões de pagamento (revisão `0142`), e nenhum privilégio de tabela (KAM-259, KAM-263, KAM-484) |
| `KAMBA_SECRET_DB_PAY_ENCOMENDAS_PASSWORD` | `kamba_pay_encomendas` — o serviço de pagamentos: cobra encomendas, lê só as colunas que cobrar pede, escreve o *ledger* só pela `append_payment_event`, consome o `order.created` e acha as lojas a reconciliar pela `pay_lojas_a_reconciliar`, que devolve só o tenant. Não escreve encomendas nem vê cobranças de assinatura (KAM-288) |
| `KAMBA_SECRET_DB_LITELLM_PASSWORD` | `kamba_litellm` — o papel do proxy de LLM, **fora da plataforma**: dono da base `kamba_litellm`, sem `CONNECT` na da plataforma (KAM-247). **Opcional**: sem ela o `bootstrap.py` não cria o papel nem a base, e di-lo. Em `staging` e `prod` é obrigatória, e o `bootstrap.py` corre com ela **antes** de o `litellm` arrancar, senão o proxy falha a autenticação em ciclo |
| `KAMBA_DOWNGRADE_0003_COPIA` | Só no `downgrade` da `0003` com linhas de identidade: o ficheiro **novo** onde fica a cópia lógica |
| `KAMBA_DOWNGRADE_0005_COPIA` | Idem, para a `0005` (consumo e DLQ) |
| `KAMBA_DOWNGRADE_0006_COPIA` | Idem, para a `0006`: o `downgrade` apaga o registo de auditoria, que é prova |

**Na pilha de desenvolvimento corre sozinho** (KAM-264): o serviço `migracoes` do
`infra/compose/docker-compose.dev.yml`, com a imagem de `db/Dockerfile`, corre os dois
primeiros comandos a cada `up`, e os serviços que abrem a base esperam por ele.

**Em `staging` corre o `db/preparar_staging.py`** (KAM-273), entre o `up` dos dados e o
`up` do resto. São seis passos, por esta ordem: o `bootstrap.py` (com a senha do
LiteLLM), o `alembic upgrade head`, as subscrições dos consumidores de pagamentos
(`db/subscricoes.py`, KAM-279 e KAM-278: configuração de implantação, e por isso não são revisão; a mesma lista serve
produção, KAM-428), o
`db/papel_do_chatwoot.py`, o
`rails db:chatwoot_prepare` na imagem do Chatwoot, e o *bucket* do STO se o `seaweedfs`
correr. O primeiro que falha pára tudo: o código é 1, o nome dele sai no `stderr` com os
que ficaram por correr, e a pilha não se levanta. Cada um é idempotente, pelo que se
corrige a causa e se corre outra vez do princípio. Um ficheiro de ambiente que o compose
leria de outra forma (um `$`, ou uma variável já no ambiente com outro valor) recusa-se com
2, antes de tudo. Os comandos estão em
`infra/README.md` §1.2, e a medição em `docs/evidencia/KAM-273.md`.

Os nomes das palavras-passe dos papéis são os que o `EnvProvider` do KAM-010 lê
(`KAMBA_SECRET_` + `id` do `ops/secrets-inventory.yaml`).

**Os papéis não são uma revisão**, e o `downgrade base` não os remove: são
globais à instância e têm de existir antes de o Alembic correr como
`kamba_migrator`. Vivem em `bootstrap.py`, que é idempotente e repõe os
atributos se alguém os tiver alterado à mão.

**A tabela `alembic_version` vive em `public`**, não em `platform`: o
`downgrade base` apaga o schema, e o Alembic escreve a versão depois disso.

**Uma revisão por PR**, com `upgrade` e `downgrade`. Prova-se com
`make ci-8` — ver `docs/ci.md` §3, *gate* 8.

**Uma tabela com `tenant_id` chama `rls.enable_tenant_rls`** na revisão que a cria
(e `disable_tenant_rls` no `downgrade`). O gate 6 falha se alguma não o fizer —
ver `docs/isolamento.md` §6, que lista os três passos de quem acrescenta uma tabela.

**O `bootstrap.py` corre antes de cada `upgrade` que introduza um papel.** A
revisão `0002` concede privilégios a `kamba_resolver`; numa base que esteja em
`0001` com os três papéis do KAM-003, o `upgrade` falha com «role does not
exist» até o `bootstrap.py` ser corrido de novo. É idempotente: corre-se sempre.
A `0003` faz o mesmo com `kamba_identity`.

**O `downgrade` da `0003` não apaga identidade em silêncio.** Apaga
`contact_endpoints`, `contact_deks`, `contacts` e `hmac_key_versions` — BSUID e
telefone cifrados que não se voltam a obter — e anula `tenants.owner_contact_id`,
que sem `contacts` ficava a apontar para nada. Com linhas em qualquer das quatro
tabelas, ou com algum tenant com dono, recusa-se a correr até
`KAMBA_DOWNGRADE_0003_COPIA` apontar para um ficheiro que ainda não exista, onde
escreve todas as linhas e os pares tenant–dono (uma por linha de JSON, os
`bytea` em base64, pela ordem em que se repõem) antes de apagar. O ficheiro não tem nada em claro que a base não tivesse, mas é dado
pessoal: guarda-se como tal. Repor as linhas a partir dele é um `INSERT` por
linha, como administrador, depois de voltar a subir — o gate 8 fá-lo e compara
octeto a octeto; não há ferramenta de reposição.

**O `upgrade` da `0003` falha com um `owner_contact_id` órfão.** Até aqui a
coluna não tinha FK nem tabela para onde apontar: qualquer valor não nulo é
órfão, e a revisão recusa-o em vez de o deixar debaixo de uma FK. Limpe-se a
coluna (ou crie-se o contacto) antes de subir.

**Privilégios: tabela a tabela, e coluna a coluna onde importa.** `kamba_app`
tem `SELECT` e `INSERT`, `UPDATE` por coluna e **nenhum `DELETE`**. Uma revisão
que crie uma tabela diz o que concede — não há `ALTER DEFAULT PRIVILEGES`, e há
um teste que o confirma. Quem acrescentar uma coluna tem de a declarar em
`db/tests/test_inventario.py`, com a resposta a «guarda dados pessoais?», e de
decidir se `kamba_app` a pode alterar (`db/tests/test_privilegios.py`).

**Funções: uma lista fechada de quem as executa** (KAM-286). O PostgreSQL dá o
`EXECUTE` de uma função nova a `PUBLIC`, e esta base não usa `ALTER DEFAULT
PRIVILEGES` (o `test_nao_ha_privilegios_por_omissao` confirma-o). Por isso a revisão que cria uma função faz, na mesma revisão:

1. `REVOKE ALL ON FUNCTION <assinatura> FROM PUBLIC`;
2. `GRANT EXECUTE` a cada papel que a chama, e a nenhum outro. Uma função
   `SECURITY INVOKER` só serve a quem tem os privilégios das tabelas que ela toca;
   uma função de *trigger* fica só com o dono, porque o PostgreSQL não verifica o
   `EXECUTE` quando um *trigger* dispara;
3. a entrada `"esquema.nome": {papéis}` em `EXECUTE_POR_FUNCAO`, no
   `db/tests/test_privilegios.py`.

O `TestExecutePorFuncao` lê o catálogo e compara-o com a lista: uma função sem
entrada, uma entrada sem função ou outro conjunto de papéis avermelha o gate 8.

**Os papéis são globais à instância.** O `bootstrap.py` redefine as três
palavras-passe para as do ambiente, sempre. Corrê-lo contra uma instância que
outros serviços usam troca-lhes as credenciais.

> **No compose de desenvolvimento**, a rede de dados é interna e não publica portas, e
> por isso o Alembic corre num contentor dentro dela: é o serviço `migracoes`, do
> KAM-264. O KAM-003 não o entregou.

## A fase de cada revisão

KAM-328, critério 7. Cada revisão nova declara, ao nível do módulo, a sua fase:

```python
fase = "expand"        # acrescenta; a versão anterior da aplicação continua a funcionar
fase = "contract"      # remove o que uma versão anterior deixou de usar
fase = "expand-only"   # acrescenta; a descida existe só para o gate 8
```

**As três fases exigem um `downgrade()` com corpo** — não só `pass`, `...` ou `raise` —,
que é o `down` que o gate 8 desce e testa: o ciclo dele vai até `base`. A `expand-only`
exige-o desde o KAM-336, por decisão do fundador de 2026-12-10 («(i) downgrade com corpo
(rec.)»). O ensaio do KAM-336 mediu que uma `expand-only` sem `downgrade()`, ou só com
`pass`, parte o gate 8, e a `expand-only` fica como marca de intenção para quem lê.
Outro valor, uma revisão nova sem `fase`, um nome fora de `NNNN_<descrição>.py` ou um
ficheiro que o `ast` não lê são achados. Verifica-o `tools/release/migracoes.py`
(`verificar(raiz, base)`), que lê as revisões pelo `ast`, sem as importar.

**Nova é a que o commit acrescenta face a uma base** (KAM-336):
`python -m release migracoes --base <commit>` lê-as do `git diff --diff-filter=A
<base>...HEAD`. As revisões que já existiam não se reescrevem — mudar o texto de uma
revisão aplicada desalinhava o ficheiro do que já correu nas bases —, e por isso as que
fundiram antes da regra (até à `0101`) ficam como estão, sem número a dispensá-las. Sem
`--base`, ou com uma base que o `git` não resolve, o comando sai 2: nunca «0 revisões
novas». **Corre no gate 8**, antes do `make ci-8`, por decisão do fundador de
2026-12-10 («(a) passo no gate 8 (rec.)»): um PR com uma revisão nova sem `fase`, ou sem
`downgrade()` com corpo, não funde. O *workflow* `release.yaml` corre-o também, em cada PR
que toque `db/migrations/` ou `tools/release/`, e em `main` antes de mover a etiqueta
`staging`.

**Em produção, uma `contract` diz também depois de que revisão** (KAM-574): `depois_de = "NNNN"`, a primeira revisão que
saiu numa versão **cujo código já não usa o que ela tira**. Não é a que trouxe o substituto, se o código ainda lia o antigo
nessa altura: isso ninguém o confere por máquina, e escreve-o quem escreve a `contract`. O `release prod` compara as revisões da versão instalada com as da nova, e só deixa passar uma
`contract` cuja `depois_de` a instalada já tenha: sem isso, a reversão automática punha de volta código que lia uma
coluna que já não existe. Sem `depois_de`, recusa. Uma `expand` em que se
veja `DROP COLUMN`, `DROP TABLE`, `RENAME` ou `SET NOT NULL` também recusa. Uma revisão que já lá está não se confere. **O gate 8 não a exige**: exigi-la
aos PRs era mudar o gate, e isso é decisão do fundador.

## Revisões

| Revisão | Ticket | O que faz |
|---|---|---|
| `0001` | KAM-003 | Schema `platform`: `tenants`, `tenant_channels`, `entitlements`, e os privilégios de `kamba_app` e `kamba_batch` |
| `0002` | KAM-004 | RLS `FORCE` e política `tenant_iso` nas três tabelas; política e colunas do `kamba_resolver` |

## O que vem a seguir

| Ticket | O que traz para aqui |
|---|---|
| KAM-003 | Schema `platform`: `tenants`, `entitlements`, `tenant_channels`, migrações reversíveis |
| KAM-004 | RLS `FORCE` por `app.tenant_id` e suite de isolamento SQL |
| KAM-005 | Outbox transaccional |
| KAM-012 | `audit_log` append-only |
