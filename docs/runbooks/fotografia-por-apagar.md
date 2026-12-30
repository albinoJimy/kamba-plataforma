# Runbook — uma fotografia que o dono tirou continua guardada

**Esboço** (KAM-606). O SQL do §1 é o da volta, que corre nos testes contra um PostgreSQL real; o procedimento **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O dono tirou no painel a fotografia de um produto, e o ficheiro não se apagou. Os clientes já não a recebem |
| Severidade | P2 (*proposta*) |
| Quem age | Uma pessoa da operação |
| Prazo | 1 dia útil de Luanda (*proposta*) |
| Alertas que apontam para aqui | `fotografia_por_apagar`, P2 |
| Estado | **Esboço** |

## 1. O que falhou

O `onboarding-lote` apaga-as de cinco em cinco minutos, e tenta outra vez as que falharam:

```bash
kubectl -n kamba logs deploy/onboarding-lote --since=2h | grep -E 'fotografia_por_apagar|fotografias_por_apagar_por_ler'
```

| O que diz | O que fazer |
|---|---|
| `fotografia_por_apagar`, com a loja e o erro | O armazenamento recusou ou não respondeu. Ver se está de pé (`kubectl -n kamba get pods`) e se as outras escritas passam. Quando voltar, a volta seguinte acaba sozinha |
| `fotografias_por_apagar_por_ler` | A base não respondeu: [`base-sem-ligacoes.md`](base-sem-ligacoes.md) |
| nada | O processo pode estar em baixo, e então a medida também falta: `kubectl -n kamba get pods` |

Quais são, só leitura:

```sql
SELECT tenant_id, sku, foto_por_apagar_at FROM platform.offer_terms WHERE foto_por_apagar_at IS NOT NULL ORDER BY foto_por_apagar_at;
```

**Não tires a marca à mão.** É ela que diz que ainda há um ficheiro por apagar.

## 2. Depois de repor uma cópia da base

Uma cópia anterior ao dia em que o dono tirou a fotografia volta a mostrá-la aos clientes. Quem repõe avisa os donos para verem os produtos no painel.

## 3. Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | KAM-606: primeira versão, em esboço | Equipa KAMBÁ (redigido por agente) |
