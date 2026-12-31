# Runbook — há uma chave, uma conta ou um segredo que não é de loja nenhuma

**Esboço** (KAM-537). A comparação e os alertas têm ensaio; o procedimento **não foi ensaiado em `staging`**, e nenhum
passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | Uma loja desfez-se, encerrou ou parou a meio, e ficou lá fora alguma coisa dela |
| Severidade | P3 (*proposta*): nenhuma loja pára. Uma chave do modelo que ninguém usa continua a poder gastar |
| Quem age | Operação |
| Alertas que apontam para aqui | `recurso_sem_loja` (P3), há pelo menos um; `recursos_sem_loja_por_medir` (P3), uma das quatro listas não se lê inteira há 26 h (*proposta*, os dois) |
| Estado | **Esboço** |

**Nada se apaga sozinho.** O `onboarding-lote` compara no arranque e uma vez por noite, a partir das 03:00 UTC, e só conta.

## 1. Ver quais são

A etiqueta `recurso` do alerta diz de que lista é. O registo do `onboarding-lote` diz de que loja era cada um, até vinte por
lista, com o `tenant_id` e o `outcome`:

| `outcome` | O que é | Onde se vê |
|---|---|---|
| `orfao_chave_llm` | uma chave no LiteLLM, com o alias `tenant-<tenant_id>` | o LiteLLM |
| `orfao_conta_atendimento` | uma conta no Chatwoot; o `error_code` é `conta_<número>` | a Platform API do Chatwoot |
| `orfao_segredo_llm` | `KAMBA_SECRET_LITELLM_VIRTUAL_KEY__<tenant_id>` | o projecto `kamba-llm-chaves` do Doppler |
| `orfao_segredo_atendimento` | um dos três `KAMBA_SECRET_CHATWOOT_*__<tenant_id>` | o projecto `kamba-atendimento` do Doppler |

Uma linha sem `tenant_id` é de um nome que não tem a forma do de uma loja: alguém o criou à mão.

## 2. Confirmar que não é de ninguém

A contagem tem até um dia. Pergunta à base, com o administrador dela, pelo `tenant_id` da linha:

```sql
SELECT t.id, t.estado, t.deleted_at, c.fase, c.fase_at, a.account_id,
       (SELECT count(*) FROM platform.tenant_channels ch WHERE ch.tenant_id = t.id AND ch.estado NOT IN ('desligado', 'encerrado')) AS canais,
       (SELECT string_agg(f.fase || '=' || f.estado, ', ') FROM platform.offboarding_run f WHERE f.tenant_id = t.id) AS encerramento
  FROM platform.tenants t
  LEFT JOIN platform.onboarding_case c ON c.tenant_id = t.id
  LEFT JOIN platform.handoff_accounts a ON a.tenant_id = t.id AND a.provedor = 'chatwoot'
 WHERE t.id = '<tenant_id>';
```

- **Nenhuma linha**: a loja não existe nesta base. Confirma que o serviço de fora é o deste ambiente antes de tudo.
- **Uma loja aberta, com outra `account_id`**: a loja tem duas contas, e a da linha é a que ela não usa.
- **Um registo `cancelado`, `abandonado` ou `rejeitado`**: o ciclo que desfaz a loja não acabou. Vê primeiro o
  [`loja-por-nascer.md`](loja-por-nascer.md): ele repete-se sozinho, e apaga os quatro.
- **Uma loja `encerrado`**: a fase que apaga o recurso acabou, e ele ficou. Vê o [`offboarding.md`](offboarding.md).

## 3. Apagar

Apagar não tem volta, e uma conta do Chatwoot leva as conversas com ela. Faz-se um de cada vez, com o §2 a dizer que não é de
ninguém, e pela ordem: a chave do LiteLLM, o segredo dela, a conta do Chatwoot, os três segredos dela. Em `prod`, uma conta
com conversas pede o sim do fundador.

A comparação seguinte deixa de o contar. Para não esperar pela noite, reinicia o `onboarding-lote`: ele compara no arranque.

## 4. São muitos de uma vez

Quase de certeza não são restos: a base é outra, ou repôs-se uma cópia antiga e as lojas mais novas não estão nela. **Não
apagues nada** antes de o saber.

## 5. Uma das listas não se lê

A comparação repete-se de hora a hora até a lista vir inteira. O registo diz porquê, com `outcome` `orfaos_por_ler_<recurso>`,
ou `orfaos_por_ler` se foi a base:

| `error_code` | O que quer dizer |
|---|---|
| `nenhum_dos_esperados` | há lojas com o recurso criado, e a lista não traz o de nenhuma: é a de outro ambiente, ou veio vazia. **Vê primeiro se as lojas respondem** |
| `sem_papel_de_lote` | a ligação não é a do `kamba_batch`, e as lojas liam-se vazias |
| outro | o serviço não respondeu, ou a lista veio incompleta |

Sem a criação automática de lojas ligada (`KAMBA_PROVISIONAMENTO`), a `recursos_orfaos_ligado` é 0 e ninguém compara: o
processo não tem as credenciais para ler lá fora. Com ela ligada e uma variável ou um segredo em falta, o registo diz
`orfaos_por_ler` com `sem_configuracao`, e o que falta vem em `provisionamento_sem_configuracao`.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | Primeira versão, em esboço (KAM-537). | Equipa KAMBÁ (redigido por agente) |
