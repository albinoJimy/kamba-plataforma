# Runbook — uma loja aprovada que não nasceu

**Esboço** (KAM-530). Os comandos correm nos testes contra um PostgreSQL real, com um LiteLLM, um Chatwoot e um Doppler a fingir; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | A KAMBÁ aprovou o registo de uma loja, e o que ela precisa para começar não ficou criado: a loja, a chave de LLM, a conta de atendimento e os limites do plano. O dono espera, e não consegue ligar o número |
| Severidade | P2 (*proposta*) |
| Quem age | Uma pessoa com uma chave de pagamentos (§2); os segredos em falta, quem tem acesso ao Doppler (§3) |
| Alertas que apontam para aqui | `loja_aprovada_por_nascer` (P2), há dez minutos com alguma parada; `lojas_por_nascer_por_medir` (P2), sem contagem há 15 min |
| Estado | **Esboço** |

## 1. O motivo diz o que fazer

O alerta leva a etiqueta `motivo`.

| `motivo` | O que é | O que fazer |
|---|---|---|
| `escalada` | um passo falhou três vezes. Não volta a tentar sozinho | §2 |
| `sem_configuracao` | há uma loja à espera, e falta uma variável ou um segredo ao `onboarding-lote`. Nada se criou | §3 |
| `desligado` | há uma loja à espera, e a criação está desligada (`KAMBA_PROVISIONAMENTO`). **Em produção é o estado de hoje**, e ligá-la é decisão do fundador | avisa-o |
| `atrasada` | a loja espera há mais de meia hora e nenhum passo parou de vez | §4 |
| `por_desfazer` | mandou-se desfazer uma loja há mais de meia hora, e ainda há coisas por apagar | §4 |

## 2. Repetir ou desfazer

Entra com a tua chave, dentro da rede do servidor, com um prazo e uma razão:

```bash
ssh -t breakglass@<servidor> '2026-12-28T18:00:00+01:00 lojas aprovadas por nascer'
```

```text
pagamentos> por-nascer
```

Mostra o id, há quanto tempo parou, o passo, a causa e a loja.

| O passo | O que cria | Onde ver a causa |
|---|---|---|
| `tenant_e_caso` | a loja na nossa base | a base. A loja ainda não existe: o nome é o do registo |
| `chave_llm` | a chave de LLM da loja, no LiteLLM e no Doppler | o LiteLLM; o projecto `kamba-llm-chaves` |
| `conta_atendimento` | a conta do Chatwoot e os três segredos dela | o Chatwoot; o projecto `kamba-atendimento`; [`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md) |
| `entitlements` | os limites do plano | a base |

A causa é o tipo do erro, sem a mensagem. `sql_` e cinco letras é o código do PostgreSQL; `TimeoutError` e `TypeError` querem dizer que o serviço não respondeu.

| A situação | O comando |
|---|---|
| Resolveste a causa | `repetir-loja <id>`: o passo tem outras três tentativas, e o que já estava criado aproveita-se |
| A loja não é para abrir | `desfazer-loja <id>`: cancela o registo, e o lote apaga a chave, a conta e os segredos |

O motivo leva 5 a 120 letras, sem telefone nem IBAN. **Repetir sem resolver a causa** traz a loja de volta à lista ao fim de uns vinte minutos.
**Desfazer não se desfaz:** o dono tem de se registar outra vez, e ninguém o avisa. Fala com ele antes.
**O registo novo dele vai a duas pessoas:** o mesmo documento de identidade já está no registo cancelado, e a verificação trata-o como imagem reutilizada.

## 3. Falta uma configuração

Ao arrancar, o `onboarding-lote` escreve uma linha por cada falta, com o nome dela:

```text
"outcome":"provisionamento_sem_configuracao","error_code":"doppler_llm_chaves_escrita"
```

| O nome | O que é |
|---|---|
| `kamba_llm_mensalidade_usd_free` | a mensalidade do plano, em dólares. É dinheiro, e quem a diz é o fundador |
| `doppler_llm_chaves_escrita`, `doppler_atendimento_escrita` | os dois *tokens* de escrita do Doppler (ADR-L002 §7 e §11) |
| `litellm_master_key`, `chatwoot_platform_token` | segredos do ambiente |
| `kamba_llm_proxy_url`, `kamba_chatwoot_url`, `kamba_hnd_callback_url` | endereços, no *compose* |

Põe o que falta e reinicia o `onboarding-lote`: o que falta só se lê ao arrancar. As lojas à espera criam-se na primeira volta.

## 4. Atrasada, ou por desfazer

O registo do `onboarding-lote` diz `provisionamento_falhou`, com a loja e a causa. Se não diz nada, o processo está em baixo ou outro tem a loja:
cada uma corre num processo só, com uma tranca que se larga quando ele morre.

Uma loja por desfazer tenta-se de minuto a minuto até conseguir, e não gasta tentativas. Se a causa for `conta_de_outra`, a linha da loja aponta para
uma conta do Chatwoot que não tem o nome dela: **não apagues nada à mão**, abre um ticket.

`conta_por_procurar` diz que a loja se desfez sem se achar conta nenhuma, com a lista de contas do Chatwoot partida (fica assim desde a primeira
conta apagada). Pode ter ficado uma conta vazia, sem conversas. Não trava nada.

## 5. O que fica por cobrir

- O utilizador do Chatwoot de uma loja desfeita fica lá, sem conta nenhuma, como na purga.
- Uma loja com o canal já ligado e o registo cancelado não se desfaz por aqui nem conta no alerta: é do encerramento.
- Um recurso criado fora deste caminho não se encontra sozinho: a reconciliação nocturna é do KAM-537.
