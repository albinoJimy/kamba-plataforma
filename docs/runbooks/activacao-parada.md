# Runbook — uma loja passou o teste e não se activou

**Esboço** (KAM-547). A consulta do §2 corre nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O dono fez o teste, o teste passou, e a loja continua por activar. Quem lhe escrever não recebe resposta |
| Severidade | P2 (*proposta*) |
| Quem age | Uma pessoa da operação |
| Prazo | 1 dia útil de Luanda (*proposta*) |
| Alertas que apontam para aqui | `activacao_parada` e `activacoes_por_medir`, os dois P2 |
| Estado | **Esboço** |

## 1. O que falta à loja

O `onboarding-lote` tenta activar a loja de minuto a minuto, e diz o que lhe falta, com a loja, quando muda e de hora a hora:

```bash
kubectl -n kamba logs deploy/onboarding-lote --since=3h | grep -E 'activacao_sem_go_live|activacao_volta_com_falhas|activacao_parada_por_ler'
```

| O que diz | O que é | O que fazer |
|---|---|---|
| `gate_dpa` | A loja não aceitou os contratos em vigor, ou os publicados são de ensaio e em produção não contam. Qual dos dois está na evidência do §2 | `contratos:falta`: o dono aceita-os na página de registo (KAM-444). `contratos:de_ensaio`: publicar os definitivos é decisão do fundador, com o parecer (KAM-104), e faz-se com o [`publicar-contratos.md`](publicar-contratos.md) |
| `gate_consentimento` | Não há texto do aviso ao cliente em vigor, ou é de ensaio | O mesmo: publicar o texto é decisão do fundador, com o parecer (KAM-104) |
| `gate_meta_es` | O número ainda não está confirmado ou sincronizado | [`numero-por-confirmar.md`](numero-por-confirmar.md) |
| `gate_meta_pagamento` | O dono não disse que juntou o cartão, ou a Meta mostra um erro de pagamento | [`cartao-da-loja-na-meta.md`](cartao-da-loja-na-meta.md) (KAM-544) |
| `gate_catalogo_minimo` | Faltam produtos à venda. A evidência diz quantos conta | O painel do dono diz o que falta a cada um |
| `atendimento_…` | Falta a conta do Chatwoot da loja, ou um segredo dela | [`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md) |
| outro código | Falta um destino autorizado para os dados, ou o contrato do tratamento de dados | `docs/tecnica/08_Seguranca_Conformidade.md`; é decisão do fundador |
| `erro_ao_activar` | Os passos estão feitos e a base recusou activar a loja. O caso conhecido: a categoria foi bloqueada, ou uma aprovação retirada, depois de a loja ser aprovada | Ver a decisão da categoria na lista de casos ([`caso-por-ver.md`](caso-por-ver.md)); se não for isso, abrir um ticket |
| só `activacao_volta_com_falhas` | A volta deu erro antes de chegar à loja | [`base-sem-ligacoes.md`](base-sem-ligacoes.md); se a base estiver bem, abrir um ticket |
| `activacao_parada_por_ler` | A base não respondeu à medição | [`base-sem-ligacoes.md`](base-sem-ligacoes.md) |
| nada | O processo pode estar em baixo | `kubectl -n kamba get pods`. Se estiver de pé, procurar `activacao_volta_concluida` no registo: sem ela no último quarto de hora, a volta está presa, e abre-se um ticket |

## 2. Qual é a loja, e a evidência de cada passo

Só leitura:

```sql
SELECT c.id AS onboarding_id, c.tenant_id, s.fechada_em AS teste_passado_em, t.estado AS loja,
       (SELECT string_agg(g.gate || '=' || g.ok || ' (' || coalesce(g.evidencia_ref, '') || ')', ', ' ORDER BY g.gate)
          FROM platform.onboarding_gate g WHERE g.onboarding_id = c.id) AS passos
  FROM platform.onboarding_case c
  JOIN platform.tenants t ON t.id = c.tenant_id
  JOIN LATERAL (SELECT resultado, fechada_em FROM platform.onboarding_smoke
                 WHERE onboarding_id = c.id ORDER BY iniciada_em DESC, id DESC LIMIT 1) s ON s.resultado = 'ok'
 WHERE c.fase = 'aguarda_teste'
 ORDER BY s.fechada_em;
```

Um passo que não aparece na lista ainda não foi avaliado, e conta como em falta.

**Não escrevas um passo, a fase nem o estado à mão.** A loja activa-se sozinha na volta seguinte a ficar completa, e o canal liga-se com ela. Não é preciso repetir o teste.

## 3. Uma loja activa que não responde

Não é este alerta. Se o canal ficou `pendente` numa loja que já vende, a volta liga-o sozinha, e o registo diz `canais_esquecidos_ligados`. A excepção é um número que a KAMBÁ ainda não confirmou: [`numero-por-confirmar.md`](numero-por-confirmar.md).

## 4. Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | KAM-547: primeira versão, em esboço | Equipa KAMBÁ (redigido por agente) |
