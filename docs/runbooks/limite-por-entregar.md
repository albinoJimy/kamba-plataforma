# Runbook — o limite do que está pago e por entregar

**Esboço** (KAM-676). O procedimento **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Ligar ou desligar a regra, ou perceber porque uma loja deixou de vender a quem paga antes |
| Severidade | P3 (*proposta*) |
| Quem age | Quem instala. Ligar em `prod` é **ordem do fundador** |

## 1. Antes de ligar

A regra conta tudo o que a loja tem pago e por entregar, também o que é antigo. **Uma loja que não marca as entregas pára ao quinto pedido de 50 000 Kz.** Por isso:

- a `COM_SAIDA_E_ENTREGA` e a `COM_PERGUNTA_SE_RECEBEU` têm de estar ligadas no `com`, e a `COM_REEMBOLSOS_DO_DONO` no `com` e no `onboarding-web`;
- o dono sabe marcar uma encomenda como entregue;
- nenhuma loja está já acima do limite. Como administrador da base, loja a loja:

```sql
BEGIN;
SET LOCAL app.tenant_id = '<loja>';
SELECT preso_minor, por_pagar_minor, parado FROM platform.por_entregar(NULL);
ROLLBACK;
```

## 2. Ligar e desligar

`KAMBA_LIMITE_POR_ENTREGAR=ligada` no `onboarding-lote`. A volta da confiança corre quando ele arranca, e escreve o limite em cada loja. Sem a variável, a volta seguinte tira-o, e nenhuma compra se recusa por isto. Os casos de quem diz que não recebeu continuam a chegar à KAMBÁ: dependem só da `COM_PERGUNTA_SE_RECEBEU`. Nenhum outro serviço reinicia.

## 3. Uma loja que não vende a quem paga antes

O dono vê porquê no painel, em «Canal»: chegou ao limite, ou dois clientes dizem que não receberam.

| O que se vê | O que se faz |
|---|---|
| Chegou ao limite | A loja entrega e marca a entrega. O lugar volta quando o cliente diz que recebeu, ou três dias depois |
| Chegou ao limite com muitas encomendas por pagar | Ocupam lugar até ao prazo de cada uma, mesmo que ninguém pague. Cada cliente ocupa no máximo o valor de uma encomenda: cinco clientes com 50 000 Kz cada um enchem o de uma loja nova. O dono cancela-as no painel, ou espera que expirem |
| Dois clientes dizem que não receberam | [`caso-por-ver.md`](caso-por-ver.md) §2 |

Entretanto a loja continua a vender a quem paga ao receber, se o tiver ligado. Sem isso, o cliente é passado a um colega.
