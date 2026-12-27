# Runbook — um nome de produto espera por uma pessoa

**Esboço** (KAM-503). Os comandos correm nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O classificador ficou na dúvida sobre o nome de um produto. O dono leu que uma pessoa da KAMBÁ o vai ver, e o produto fica fora da venda até alguém decidir |
| Severidade | P2 (*proposta*) |
| Quem age | **Uma pessoa** com uma chave de nomes ou de pagamentos (decisão do fundador de 2026-12-26) |
| Prazo | 1 dia útil de Luanda, como o resto da fila ([`../revisao.md`](../revisao.md)) |
| Alertas que apontam para aqui | `nomes_por_rever_parados` (P2), com um nome sem caso há uma hora, um caso com 80 % do prazo gasto, ou uma decisão por aplicar há uma hora (*proposta*); `nomes_por_rever_por_medir` (P2), sem leitura há 15 min |
| Estado | **Esboço** |

## 1. Ver

Entra com a tua chave, dentro da rede do servidor, com um prazo e uma razão:

```bash
ssh -t breakglass@<servidor> '2026-12-27T18:00:00+01:00 nomes de produtos por rever'
```

Abre-se uma consola. O `ajuda` mostra os comandos e o `sair` fecha. Cada comando fica no `audit_log` antes de correr.

```text
nomes> nomes
```

Mostra os que esperam, os mais antigos primeiro: o id, o nome, a loja, a categoria dela e a regra que deu a dúvida.

## 2. Decidir

| A situação | O comando |
|---|---|
| O produto cabe nas regras, e o nome só soava mal | `aprovar-nome <id>` |
| O produto é dos que a KAMBÁ não aceita | `recusar-nome <id>` |

As regras estão em [`../../packages/core-ts/src/screening/`](../../packages/core-ts/src/screening/). **Na dúvida, fala com a loja primeiro**: aqui não há fotografia,
e uma recusa só se desfaz com outro nome. O motivo leva 5 a 120 letras, sem telefone nem IBAN; fica no registo e o dono não o lê.

A decisão vale para aquele nome, naquela loja e com a política de agora. Se o dono mudar o nome, o caso sai da lista.

## 3. O que acontece a seguir

Em minutos, o `onboarding-lote` aplica a decisão e o dono é avisado.

- **Aprovado:** o produto **não vai para a venda sozinho**. Se nasceu no WhatsApp, o aviso diz a referência a escrever, e o assistente volta a mostrar o
  resumo com o botão. Se veio de um ficheiro, o dono carrega-o outra vez.
- **Recusado:** o dono lê que o nome não foi aceite.

**O aviso sai pelo WhatsApp só com a janela de 24 h do dono aberta.** Fora dela espera, e sai quando o dono escrever; até lá vê-se no painel. Pede a
`KAMBA_AVISOS_AO_DONO` ligada no `agr` e no `onboarding-web`. **Sem ela não sai aviso nenhum**, nem depois de se ligar: o assistente diz ao dono que fale com
a KAMBÁ, e quem decide fala com a loja.

Uma loja só abre 20 casos por dia. Os outros esperam sem alerta, e entram nos dias seguintes pela ordem em que ficaram na dúvida.

## 4. Quando o alerta toca

Corre isto como administrador da base:

```sql
SELECT tenant_id, sku, desde, caso_id, caso_estado FROM platform.v_nomes_por_rever WHERE parado ORDER BY desde;
```

| O que se vê | O que é |
|---|---|
| `caso_id` vazio | o `onboarding-lote` não abriu o caso (o registo dele diz `nomes` entre os passos que falharam), ou o nome foi lido com uma política antiga e a releitura ainda não o leu outra vez: vê [`releitura-dos-conteudos.md`](releitura-dos-conteudos.md) |
| `aberto` | ninguém decidiu a tempo (§2) |
| `em_triagem_automatica` | a loja passou os 20 casos do dia há três dias, e continua a passar |
| `decidido` | a decisão não chegou ao produto: o registo do `onboarding-lote` diz `reaplicar` |

Com o `nomes_por_rever_por_medir`, o `onboarding-lote` está em baixo ou não lê a base.

## 5. Quem pode decidir

Cada pessoa tem a sua chave. Em `staging`, a linha da lista é `nomes:<código da pessoa> <tipo> <chave pública>` para quem só decide nomes; sem o `nomes:`, a
chave decide também pagamentos ([`../../infra/k3s/instalacao/README.md`](../../infra/k3s/instalacao/README.md)). Num servidor de produção, o perfil é
`nomes` ou `pagamentos` na `chaves_ssh_de_breakglass`. **Sem uma chave instalada ninguém decide, e o alerta toca ao fim de um dia útil.**
