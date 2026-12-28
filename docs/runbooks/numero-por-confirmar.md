# Runbook — o número de uma loja por confirmar

**Esboço** (KAM-541). A consulta do §2 corre nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O dono ligou o número do WhatsApp da loja, e a KAMBÁ ainda não confirmou na Meta que é o telefone que ele provou. A loja não se activa enquanto isso não acontecer |
| Severidade | P2 (*proposta*) |
| Quem age | Uma pessoa da operação |
| Prazo | 1 dia útil de Luanda (*proposta*) |
| Alertas que apontam para aqui | `numero_da_loja_por_confirmar` e `numeros_das_lojas_por_medir`, os dois P2 |
| Estado | **Esboço** |

## 1. Porquê

O `onboarding-lote` pergunta à Meta o número de cada loja, de dez em dez minutos, até ter resposta. Vê primeiro o registo dele:

```bash
kubectl -n kamba logs deploy/onboarding-lote --since=1h | grep -E 'numero|guia_volta'
```

| O que diz | O que é | O que fazer |
|---|---|---|
| `numeros_por_conferir_sem_chave` | O processo não tem a `pepper_onboarding_ident`, e nenhum número se confirma. **É assim em produção até ela lá chegar** (`infra/paridade.yaml`) | Pôr a chave no cofre do ambiente e no processo. Em produção é decisão do fundador |
| `numero_da_loja_por_ler`, com `recusada_401` ou `recusada_403`, `sem_canal`, `sem_segredo` ou `nao_abre` | A loja não tem *token* que sirva | §2 e §3, e [`RB-K06`](RB-K06-token-ou-ligacao-invalidados.md) |
| `numero_da_loja_por_ler`, com `chave_suspeita` | Vários números não coincidem e nenhum coincide. O mais provável é a `pepper_onboarding_ident` do processo não ser a do `onboarding-web`, ou ter rodado duas vezes. Ninguém foi preso | Comparar a origem da chave nos dois processos, sem a mostrar, e reiniciar os dois. Se for a mesma, há mesmo várias lojas com o número de outra pessoa: §3 |
| `numero_da_loja_por_ler`, com `recusada_400` | A Meta não reconhece o número com esse *token*. Não se resolve sozinho | §3 |
| `numero_da_loja_por_ler`, com outro código | A Meta não respondeu, ou respondeu sem número. Repete-se sozinho | [`RB-K01`](RB-K01-meta-em-baixo.md) se durar |
| `es_numero_divergente` | Encontrou um número que não é o do dono. Não é este alerta: o caso está à espera de uma pessoa | A lista dos casos por ver |
| `numeros_por_ler` | A base não respondeu à medição | [`base-sem-ligacoes.md`](base-sem-ligacoes.md) |
| nada | O processo está em baixo, ou sem a origem do guia | `kubectl -n kamba get pods` |

## 2. Qual é a loja

Só leitura, sem mostrar o número:

```sql
SELECT g.onboarding_id, g.estado, g.numero_ligado_at, g.numero_tentado_at,
       (SELECT k.estado FROM platform.tenant_channels k
         WHERE k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id) AS canal
  FROM platform.onboarding_guia g
 WHERE g.phone_number_id IS NOT NULL AND NOT g.numero_confirmado
   AND g.estado IN ('es_concluido', 'subscrito', 'a_sincronizar')
 ORDER BY g.numero_ligado_at;
```

| O que se vê | O que é |
|---|---|
| `canal` vazio | O número do registo não é o do canal da loja, ou o canal nunca nasceu. Este número não se lê nunca: §3 |
| `estado` em `es_concluido` | O registo parou a meio da ligação, mesmo que o número já esteja confirmado: §3 |
| `numero_tentado_at` recente | O número ainda não se conseguiu ler: a razão está no registo do §1 |

**Não confirmes o número à mão.** A coluna `numero_confirmado` abre a activação de uma loja, e é a comparação que prova de quem é o número.

## 3. Quando não se resolve sozinho

**Hoje não há comando para isto.** A página de registo só deixa o dono voltar a ligar o número depois de `falhado`, de `desligado` ou de a loja estar activa, e nenhum destes casos lá está. Abre um ticket com o `onboarding_id` e o que o §1 e o §2 disseram, e avisa o dono de que a KAMBÁ está a tratar. Não mudes o estado à mão: o canal, o lugar na fila e a contagem de tentativas ficavam por acertar.

## 4. Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | KAM-541: primeira versão, em esboço | Equipa KAMBÁ (redigido por agente) |
