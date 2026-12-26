# Runbook — a releitura dos conteúdos está atrasada, parada ou desistiu de um texto

**Esboço** (KAM-499). Os alertas e a tarefa têm ensaio; o procedimento **não foi ensaiado em `staging`**, e nenhum
passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | A política de conteúdos mudou, e há nomes ou fichas de produtos que ninguém leu com a nova. O que as regras proíbem já saiu; falta o que só o classificador vê |
| Severidade | P2 (*proposta*) |
| Quem age | Operação |
| Alertas que apontam para aqui | `conteudos_por_ler` (P2), há mais de 12 h; `conteudos_por_medir` (P2), ninguém mede há 15 min; `screening_gasto_alto` (P2), 3 USD em 30 dias; `conteudo_ilegivel` (P2), um texto de que se desistiu (*proposta*, os quatro) |
| Estado | **Esboço** |

## 1. Ver porque parou

O *job* corre de 15 em 15 minutos e diz numa linha como acabou:

```bash
k3s kubectl -n kamba-staging get cronjob,job | grep reanalise-do-screening
k3s kubectl -n kamba-staging logs job/<o último> -c reanalise-do-screening
```

| `outcome` | O que quer dizer | O que fazer |
|---|---|---|
| `releitura_em_dia` | não falta nada | nada; o alerta cala-se em minutos |
| `releitura_chamadas`, `releitura_tempo` | chegou ao limite da volta, e a seguinte continua | esperar; com muitas lojas demora horas, e uma mudança grande pode disparar o alerta sem haver avaria |
| `releitura_gasto` | o classificador já gastou 3 USD em 30 dias | §2 |
| `releitura_classificador_em_baixo` | não respondeu para uma loja ou mais; com três seguidas a volta pára | [`RB-K03`](RB-K03-llm-em-baixo-ou-sem-budget.md) |
| `releitura_com_textos_por_ler` | leu o resto, e sobram textos: os de lojas sem destino autorizado para o fornecedor, ou uma avaria que só apanha alguns | §3; para o destino, ver `agr_llm_destino_negado_total` |
| `releitura_nao_publicou` | leu, e não conseguiu pôr à venda um produto já aprovado; a volta seguinte tenta outra vez | se se repetir, o erro está na mesma linha, e o produto vê-se no §4 |
| `releitura_falhou` | a base, uma variável ou um defeito; as outras linhas leram-se na mesma | o erro está na mesma linha |
| nenhum *job* | a tarefa está parada de propósito, e o `conteudos_por_ler` não conta | §6 |

## 2. O gasto

**Não subas o limite sozinho.** O tecto da chave é de 5 USD por mês, foi o fundador que o fixou, e serve também os produtos novos: se se esgotar,
um produto novo não se publica. Vê primeiro quem gastou:

```sql
SELECT tenant_id, count(*), sum(custo_usd) FROM dat.llm_call_log
 WHERE papel = 'screening' AND ts > now() - interval '30 days' GROUP BY 1 ORDER BY 3 DESC LIMIT 10;
```

Uma loja muito acima das outras é o [`RB-K09`](RB-K09-flood-e-denial-of-wallet.md). Se foi a política que mudou com muitas lojas, a releitura
acaba quando a janela de 30 dias libertar gasto, ou quando o fundador subir o tecto.

## 3. Um texto que ninguém consegue ler

```sql
SELECT tenant_id, sujeito_ref, criado_at FROM platform.screening_decision
 WHERE 'classificador_desistiu' = ANY (regras) AND criado_at > now() - interval '24 hours';
```

Uma **ficha** já não sai ao cliente, e o dono lê no painel que a tem de corrigir. Um **nome** continua à venda, porque as regras o deixaram passar:
lê-o tu, e se não devia estar à venda fala com a loja. O alerta cala-se ao fim de 24 horas.

Desiste-se de três textos por dia, no máximo. **Três num dia é provavelmente uma avaria, e não três textos estranhos**: vê o registo do `agr` antes de falar
com os donos. Os outros textos ficam por decidir e voltam a tentar-se.

## 4. Um produto novo que não fica à venda

O dono vê no painel uma de três coisas (KAM-500), e a base diz a mesma:

```sql
SELECT sku, platform.oferta_publicavel(tenant_id, sku, nome) FROM platform.offer_terms
 WHERE tenant_id = '<loja>' AND estado = 'rascunho';
```

| Motivo | No painel | O que fazer |
|---|---|---|
| `por_ler` | «Nome por verificar» | ninguém o leu. A releitura lê-o; com ela parada (§6), o dono toca outra vez no botão do WhatsApp ou carrega o mesmo ficheiro, que só mexe no que está fora da venda |
| `por_rever` | «Nome por rever» | uma pessoa tem de o ler. Hoje ninguém é avisado: procura-os com esta consulta |
| `bloqueada` | «Nome recusado» | as regras não o aceitam |

## 5. Ninguém está a medir

Com o `conteudos_por_medir`, o `onboarding-lote` está em baixo ou não consegue ler a base: o registo dele diz qual, com `outcome` da leitura falhada.

## 6. Ligar a tarefa

Está ligada em `staging` desde o lote 14 (decisão do fundador de 2026-12-26, até 3 USD por mês) e **parada em produção**: gasta com o classificador de 15 em 15 minutos, e isso é ordem do fundador. Enquanto está parada, o que as regras
de uma política nova proíbem também não sai sozinho.

1. Tirar o ambiente de `RELEITURA_PARADA_EM`, em `tools/k3s_staging/ambiente.py`. É a única linha a mudar.
2. Gerar os manifestos: `python -m k3s_staging --root .. gerar`. A tarefa perde o `suspend`, e o `onboarding-lote` passa a dizer ao alerta que ela corre.
3. Instalar, e em `staging` medir: `python -m k3s_staging --root .. releitura`.

Se houver conteúdo por ler há mais de 12 horas quando se liga, o `conteudos_por_ler` dispara meia hora depois e cala-se quando a tarefa acabar.
