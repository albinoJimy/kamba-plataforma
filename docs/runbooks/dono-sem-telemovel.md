# Runbook — o dono que perdeu o telemóvel

**Esboço** (KAM-556). Os comandos correm nos testes contra um PostgreSQL real; o procedimento **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Um dono de uma loja aberta perdeu o número e já não entra no painel |
| Severidade | Alta para esse dono. A loja continua a vender |
| Quem age | **Duas pessoas** da KAMBÁ, cada uma com a chave dela da consola de documentos |
| Alertas que apontam para aqui | Nenhum. Chega-se aqui porque o dono nos procura |
| Estado | **Esboço**. O que se pergunta e quando se recusa é *proposta* |

> **Quem pede isto pode estar a roubar a loja.** Na dúvida, recusa. Um dono à espera mais um dia é melhor do que uma loja entregue a outra pessoa.

## 1. Antes de abrir

1. **Há um caminho mais simples?** Se a operadora lhe der um cartão novo com o mesmo número, ou se ele ainda tiver uma sessão do painel aberta, não precisas disto. No painel, «Número do dono» muda o número.
2. **Diz-lhe para bloquear o cartão antigo na operadora.** Quem o tiver ainda entra no painel e cancela a mudança.
3. **Confirma quem é.** Só servem duas maneiras: em pessoa, ou por videochamada. Uma chamada de voz, uma fotografia do bilhete ou uma mensagem não servem.

| O que ver | O que perguntar |
|---|---|
| A cara da pessoa é a do bilhete guardado | O nome completo e a data de nascimento, ditos por ela e sem lhe mostrares o bilhete |
| O bilhete que tem na mão é o guardado, ou um mais novo com o mesmo número | O que vende, e quando abriu a loja |
| Na videochamada, que vira a cara para os dois lados e mexe o bilhete quando lho pedes | Como e quando perdeu o telemóvel |

**Recusa, e pára o pedido, se:** a cara não é a do bilhete; não quer mostrar a cara ou o bilhete original; diz que é da família, sócio ou empregado do dono; tem pressa e não aceita as 72 horas; pede-te a parte do código da outra pessoa; ou alguém lhe dita as respostas.

## 2. Na consola

```bash
ssh -t breakglass@<servidor> '2026-12-28T18:00:00+01:00 documentos: o dono da loja perdeu o telemovel'
```

```text
documentos> lojas rita
documentos> abrir-recuperacao <loja>
documentos> recuperacoes
documentos> abrir <documento>
documentos> confirmar-dono <id>
```

1. Uma pessoa acha a loja com `lojas` e abre o pedido. Nada muda na loja. Há 24 horas para o confirmar.
2. `recuperacoes` mostra o id do pedido e o do bilhete. `abrir` dá um endereço que serve uma vez, durante cinco minutos.
3. Com o bilhete à frente, faz o §1 e só depois `confirmar-dono`. Pede como confirmaste (`presencial` ou `videochamada`) e uma nota, sem telefones nem números de documentos.
4. A consola mostra **a tua metade do código, uma só vez**. Diz-la ao dono de viva voz, na mesma conversa. Não a escrevas em lado nenhum, nem a digas à outra pessoa.
5. **A outra pessoa faz tudo outra vez**, com a chave dela e a sua própria conversa com o dono. Não confirma por a primeira ter confirmado.

A segunda confirmação fecha o painel em todos os aparelhos.

## 3. O que o dono faz

1. Em `/entrar/recuperar`, no endereço do registo da KAMBÁ, escreve as duas partes do código e o número novo. Tem 48 horas.
2. Escreve o código que recebe por SMS no número novo. O número antigo recebe um aviso, e começam as 72 horas.
3. Passadas as 72 horas, volta à mesma página com as duas partes e o número novo. **A mudança não se faz sozinha.** Tem sete dias para voltar.
4. Entra no painel com o número novo. Durante um dia não pode confirmar pagamentos.
5. **Quem conduziu o pedido muda o número na [lista de contactos da KAMBÁ](convidar-uma-loja.md) (§4)**, no dia em que a troca se faz. Sem isso, na próxima vez liga-se para o telemóvel perdido.

## 4. Parar

`parar-recuperacao <id>`, com a razão. Basta uma pessoa. Pára-se até a mudança se fazer, e as metades deixam de servir. O dono não é avisado: diz-lho.

## 5. Quando corre mal

| O que se vê | O que fazer |
|---|---|
| «esta loja não tem o bilhete do dono guardado» | Por aqui não há com que comparar. Não se contorna: abre um ticket |
| «não há nenhuma loja aberta com este id» | A loja ainda não abriu, ou já fechou. Se o registo está a meio, cancela-se e recomeça-se com o número novo |
| A base não respondeu depois de `confirmar-dono` | `recuperacoes`. Se diz que confirmaste, a tua metade perdeu-se: pára o pedido e abre outro |
| «falta sair o aviso ao número antigo» | O SMS falhou. O dono volta à página no dia seguinte, e ela tenta outra vez. Se passar de um dia, vê o fornecedor de SMS. **Não há maneira de saltar o aviso**: se o fornecedor recusar sempre esse número, leva o caso ao fundador |
| «a troca foi cancelada no painel» | Alguém ainda entrou na loja: o dono, que desistiu, ou quem tem o cartão antigo. Pára o pedido e fala com o dono. Antes de abrir outro, confirma que o cartão está bloqueado |
| O dono diz que a página responde «o código não está certo» | `recuperacoes`. Se o pedido não aparece, passou do prazo ou foi parado: abre outro. Se aparece, uma das partes está mal escrita |
| O dono diz que não pediu nada, e recebeu o SMS | **Pára o pedido já.** Alguém enganou duas pessoas: é um incidente, e as duas notas dizem como |

## 6. O que fica escrito, e o que fica por cobrir

- Quem abriu, quem confirmou, como e quando fica no `audit_log`, e quem viu o bilhete também. As metades não: a base só tem o resumo delas.
- Quem tem a chave de documentos pode abrir um pedido e ver sozinho o bilhete do dono. Fica escrito, e o dono não é avisado.
- Se quem roubou o telemóvel ainda recebe SMS no cartão antigo, cancela a mudança as vezes que quiser. Só a operadora resolve isso.
