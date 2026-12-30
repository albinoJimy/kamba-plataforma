# Runbook — um evento na fila de mortos

**Esboço** (KAM-429). Os comandos correm nos testes contra um PostgreSQL e uma fila reais; o
procedimento inteiro **não foi ensaiado em `staging`**, e nenhum passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | Um evento falhou de vez num consumidor e o efeito dele não se aplicou |
| Severidade | **Sev1** se o tipo for `payment.*`, `order.paid` ou `order.created` (a encomenda à espera de cobrança); uma resposta (`agent.replied`) alerta logo; as outras, depois de uma hora aberta |
| Quem age | Operação, com o papel `kamba_batch`; descartar um `payment.*`, duas pessoas com chave de pagamentos |
| Alertas que apontam para aqui | `pagamento_na_fila_de_mortos` (P1), `resposta_na_fila_de_mortos` (P2), `resposta_por_tratar_na_fila_de_mortos` (P2, KAM-006), `evento_na_fila_de_mortos` (P2), `fila_de_mortos_por_ler` (P2) — KAM-465. Vêem uma entrada nova em até cinco minutos, e calam-se em até quinze depois de ela fechar |
| O porquê de cada regra | [`../consumo.md`](../consumo.md) §5 |
| Estado | **Esboço** |

## 1. Ver

```bash
python db/dlq.py listar
```

Mostra as entradas abertas e, por baixo, as já reprocessadas que ainda não têm efeito.

**Se o alerta é o `fila_de_mortos_por_ler`**, a fila pode ter entradas que ninguém viu: corre o `listar` à mesma,
e depois vê o Pod do `worker-canal-consumidor`, que é quem a lê. Parado ou preso, também não consome.

**O alerta é um por tipo, e não por entrada.** Corre sempre o `listar`: com o alerta já ligado, uma segunda
entrada do mesmo tipo não dá outro.

**Uma resposta muda de alerta às 24 h.** Até lá é o `resposta_na_fila_de_mortos`. Depois a janela da Meta fechou e
um texto livre já não sai: passa ao `resposta_por_tratar_na_fila_de_mortos`, que fica ligado até a entrada se fechar.
O cliente continua sem resposta, e responder-lhe é da loja. Feito isso, descarta a entrada (§3).

## 2. Corrigir a causa

Reprocessar sem corrigir a causa abre uma entrada nova ao fim de seis tentativas. A coluna do erro
diz a classe da falha, e o registo do consumidor tem o resto.

**Num `payment.*`, vê primeiro o estado da encomenda.** Se já estiver paga por outro caminho, o
evento reposto conta como segundo pagamento e abre um pedido de reembolso (KAM-050).

## 3. Decidir

| A situação | O comando |
|---|---|
| A causa está corrigida e o efeito faz falta | `python db/dlq.py reprocessar <id> --operador <nome>` |
| O efeito não se deve aplicar | `python db/dlq.py descartar <id> --aprovador <nome>` |
| O mesmo, num `payment.*` | `descartar <id>` na consola de pagamentos, por duas pessoas, cada uma com a sua chave ([`pagamento-retido.md`](pagamento-retido.md) §1 diz como se entra, e `mortos` mostra-os) |

Quem decidiu fica na entrada (`resolvido_por`), com a hora. Num `payment.*`, são os códigos das duas pessoas.

## 4. Confirmar

O reconciliador põe o evento na fila em até cinco minutos. Volta a correr o `listar`:

- **já não aparece**: o efeito aplicou-se;
- **aparece em «reprocessada(s) ainda sem efeito»**: espera, ou o consumidor está parado;
- **aparece outra vez como aberta, com `id` novo**: voltou a falhar, e a causa não está corrigida;
- **passou das 24 h sem efeito**: não volta sozinha. Investiga, e manda outra vez com o mesmo
  comando.

## 5. Quando o comando recusa

A entrada fica como está e a mensagem diz porquê: já fechada (e por quem), evento fora do arquivo,
consumidor sem subscrição activa, evento já descartado, ou outra entrada aberta do mesmo evento.
Nenhuma destas se contorna à mão na base: fechar a linha com um `UPDATE` esconde um efeito que
ninguém vai aplicar.

## 6. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Emissão, em esboço (KAM-429) | Equipa KAMBÁ (redigido por agente) |
| 1.1 | Dezembro 2026 | **KAM-465**: quatro alertas apontam para aqui, e o que fazer quando a fila não é lida | Equipa KAMBÁ (redigido por agente) |
| 1.2 | Dezembro 2026 | **KAM-484**: um `payment.*` descarta-se pelo acesso de excepção, com a chave de cada pessoa | Equipa KAMBÁ (redigido por agente) |
