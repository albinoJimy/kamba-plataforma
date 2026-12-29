# Runbook — uma pessoa decide se uma loja fica limitada

**Esboço** (KAM-529). Os comandos correm nos testes contra um PostgreSQL real. Em `staging` ensaiou-se a 2026-12-29 o recurso de uma limitação automática,
aceite com `nao-limitar` (o lote aplicou-o cerca de dez minutos depois); `limitar` e as vendas por marcar **não foram ensaiados em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Um de dois. **O recurso:** a escada automática limitou uma loja, e o dono carregou em «Pedir que uma pessoa reveja» no painel; ela não põe produtos novos à venda até alguém decidir. **As vendas por marcar:** uma loja tem vendas pagas que não deu por entregues, em número que antes a limitava; nada a impede de vender até alguém decidir |
| Severidade | P2 (*proposta*) |
| Quem age | **Uma pessoa** com uma chave de pagamentos. Uma de nomes (KAM-503) não serve aqui |
| Prazo | 1 dia útil de Luanda, como o resto da fila ([`../revisao.md`](../revisao.md)) |
| Alertas que apontam para aqui | `limitacoes_por_decidir_paradas` (P2): um caso por entrar na fila há uma hora, um com 80 % do prazo gasto, ou uma decisão tomada há uma hora e ainda por aplicar (*proposta*) |
| Estado | **Esboço** |

## 1. Ver

Entra com a tua chave, dentro da rede do servidor, com um prazo e uma razão:

```bash
ssh -t breakglass@<servidor> '2026-12-28T18:00:00+01:00 lojas limitadas por rever'
```

```text
pagamentos> limitacoes
```

Mostra os que esperam, os mais antigos primeiro: o id, a loja, se recorreu ou se tem vendas por marcar, e quantos sinais de cada tipo teve nos últimos 180 dias.

| O sinal | O que quer dizer |
|---|---|
| `nao_entrega` | uma venda paga há mais de sete dias que a loja não deu por entregue. **Uma loja honesta fá-lo sem saber.** Sozinhas não limitam (decisão do fundador de 2026-12-27); com outro sinal, contam. **Quem burla também só se vê aqui**: não há outro travão até decidires |
| `confirmacao_suspeita` | pagamentos confirmados pelo dono com um padrão estranho |
| `mudanca_de_conta` | o NIF ou a conta bancária mudou sem o dono o confirmar |
| `auto_compra`, `burla_provavel`, `queixa_recorrente` | vê os casos `trust` da loja antes de decidir ([`trust-e-safety.md`](trust-e-safety.md)) |

## 2. Decidir

| A situação | O comando |
|---|---|
| A loja existe, vende e entrega; faltou-lhe marcar | `nao-limitar <id>`: levanta a limitação, ou não a aplica |
| Há clientes sem o que pagaram, ou a loja não explica os sinais | `limitar <id>`: limita a loja, ou mantém-na limitada |

**Fala com a loja primeiro**: o recurso não traz texto dela, para não trazer dados de clientes. O motivo leva 5 a 120 letras, sem telefone nem IBAN;
fica no registo e o dono não o lê. **Não lhe digas que contas a regra faz** (KAM-097, critério 9).

**Antes de limitar, pensa duas vezes.** Cada limitação só tem um recurso, e a consola não levanta depois uma que se manteve: hoje só um ticket o faz. Da que
tu decides aqui o dono também recorre, e **quem a decide é outra pessoa** (§5).

## 3. O que acontece a seguir

Em minutos, o `onboarding-lote` aplica a decisão. O histórico não se apaga: fica uma linha nova na `ts_sanction`, e quem decidiu no `audit_log`.

- **Não limitar, num recurso:** a loja volta a pôr produtos à venda, e o valor máximo por pedido volta ao do nível dela.
- **Limitar, num recurso:** a limitação fica, e a página do painel diz que uma pessoa a reviu.
- **Não limitar, nas vendas por marcar:** nada muda na loja, e estas vendas não voltam a abrir caso. As seguintes abrem outro, no mínimo trinta dias depois
  deste (*proposta*).
- **Limitar, nas vendas por marcar:** a loja deixa de pôr produtos novos à venda, e o painel diz ao dono que foi uma pessoa.

O dono lê a resposta na página «Canal». Com a `KAMBA_AVISOS_AO_DONO` ligada, lê-a também no WhatsApp, dentro da janela de 24 h dele.

**Levantar uma limitação põe a loja a zero.** Os sinais que já tinha deixam de contar para a escada (decisão do fundador de 2026-12-27), e só os seguintes a
podem limitar outra vez. Ficam guardados, e tu continuas a vê-los na lista. **Se te enganares numa loja que burla, ela recomeça do princípio.** Nas vendas por
marcar não é assim: não limitar deixa-as a contar, se aparecer um sinal de outro tipo.

Diz à loja que marque cada entrega: a página das encomendas do painel diz-lhe quantas faltam.

## 4. Quando o alerta toca

Corre isto como administrador da base:

```sql
SELECT tenant_id, caso_id, caso_estado, pedido_at FROM platform.v_limitacoes_por_decidir WHERE parado ORDER BY pedido_at;
```

| O que se vê | O que é |
|---|---|
| `em_triagem_automatica` | o `onboarding-lote` não o pôs na fila: o registo dele diz `drenar` entre os passos que falharam |
| `aberto` | ninguém decidiu a tempo (§2) |
| `decidido` | a decisão não chegou à escada: o registo do `onboarding-lote` diz `reaplicar`. Ele tenta outra vez a cada volta, e o alerta continua até conseguir (KAM-542) |

Se o `onboarding-lote` estiver em baixo não há contagem nenhuma: quem o diz é o `nomes_por_rever_por_medir` ([`nome-por-rever.md`](nome-por-rever.md)).

## 5. O recurso de uma limitação que uma pessoa decidiu

O dono pede-o no mesmo botão, e aparece na mesma lista. A consola recusa-o a quem limitou a loja (`foste tu que limitaste`): **com uma só chave de pagamentos
activa, este recurso não tem quem o decida**, e o alerta do §4 toca.

Uma loja com vendas por marcar que entretanto ficou limitada só aparece uma vez, pelo recurso. Levantada a limitação, o caso das vendas volta à lista.
