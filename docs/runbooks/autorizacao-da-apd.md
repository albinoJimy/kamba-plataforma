# Runbook — registar a autorização da APD para um fornecedor

**Esboço** (KAM-558). Os comandos correm nos testes contra um PostgreSQL real; o procedimento **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | A APD autorizou o envio de dados a um fornecedor, e é preciso que o sistema o saiba. Ou deixou de o autorizar |
| Severidade | Nenhuma ao registar: é trabalho planeado. **Retirar afecta todas as lojas** |
| Quem age | **Duas pessoas** com chave de pagamentos, cada uma com o documento. Para retirar basta uma |
| Alertas que apontam para aqui | Nenhum. Chega-se aqui quando nenhum produto de uma loja nova se aprova |
| Estado | **Esboço**. O que a APD exige é *(a confirmar por parecer)* |

> **Sem o documento da APD não se regista nada**, nem para experimentar. O sistema não sabe se o documento é verdadeiro: são as duas pessoas que respondem por isso.
> Em `staging` há outro caminho, só para dados fictícios, por loja: `infra/ENVIRONMENTS.md` §5.2.

## 1. Antes

1. As duas pessoas têm o mesmo ficheiro, recebido da APD ou de quem trata do processo. A segunda não o recebe da primeira.
2. Cada uma tira o resumo do ficheiro no computador dela: `sha256sum autorizacao.pdf`.
3. O fornecedor confirmou por escrito que não guarda o que lhe mandamos e que não treina modelos com isso.
4. O nome do fornecedor e o país são os do inventário, à letra: um nome diferente não abre nada (`gov/subprocessadores.yaml`).

## 2. A primeira pessoa propõe

```bash
ssh -t breakglass@<servidor> '2026-12-28T18:00:00+01:00 autorizacao da APD'
```

```text
pagamentos> autorizacoes
pagamentos> propor-autorizacao <fornecedor> <pais> <finalidade>
```

Pede a referência que está no documento, o resumo do ficheiro, a data, a referência do contrato com o fornecedor, as duas garantias, e se o fornecedor trata estes dados só nesse país. Nada muda ainda.

**A última pergunta conta.** O sistema não sabe de que país o fornecedor responde, e por isso exige que todos os países registados dele estejam autorizados. Um «sim» tira da conta os que já foram retirados. Só se responde «sim» com o contrato ou uma declaração dele à frente.

Cada finalidade é uma autorização. Uma loja precisa de duas: `classificacao_de_catalogo`, sem a qual nenhum produto novo se aprova e a loja não abre, e `conversa`. A lista diz quais não têm nenhum fornecedor.

## 3. A segunda pessoa confirma

```text
pagamentos> autorizacoes
pagamentos> confirmar-autorizacao <id>
```

1. Compara o que a lista mostra com o documento: fornecedor, país, para quê, data.
2. Escreve a referência e o resumo **do ficheiro dela**. A lista só mostra o princípio do resumo, de propósito.

Se disser que o fornecedor **continua fechado**, há outro país dele por autorizar: §5. Senão, passa a valer para todas as lojas dentro de um minuto, incluindo as que ainda vão nascer. Uma decisão própria de uma loja continua a mandar nessa loja.

## 4. Retirar

```text
pagamentos> retirar-autorizacao <id>
```

Uma pessoa chega, porque só fecha. **Vale para todas as lojas** dentro de um minuto, menos para uma loja com decisão própria, que manda nela. Fecha o fornecedor em todos os países, e não só naquele:

| Finalidade | O que acontece |
|---|---|
| `classificacao_de_catalogo` | O que está à venda continua, menos um produto a que o dono mude o nome, que sai da venda. Nenhum produto novo se aprova, e nenhuma loja nova abre |
| `conversa` | O assistente responde só pelas palavras que as regras conhecem. Quanto custa um artigo e os botões continuam. A uma frase que as regras não percebam, responde «Só posso ajudar com os produtos, os preços e os pedidos desta loja. Prefere falar com um colega da loja?» |

Avisa quem atende: podem chegar mais conversas aos colegas. Para voltar atrás são outra vez precisas duas pessoas.

## 5. Quando recusa

| O que diz | O que fazer |
|---|---|
| «a referência ou o ficheiro não são os de quem a propôs» | Comparem os dois documentos. Se forem diferentes, parem e descubram porquê |
| «foi esta chave que a propôs» | Falta outra pessoa. Emprestar a chave é o que isto impede |
| «já há uma proposta igual à espera» | `autorizacoes` mostra-a. Se estiver errada, `retirar-autorizacao` faz desistir dela |
| «já há uma autorização em vigor» | Um documento novo só entra depois de retirar o antigo. Entre os dois, as lojas ficam sem o fornecedor |
| «continua FECHADO», ou «MAS NADA SAI» na lista | Falta autorização noutro país. Se o fornecedor já não trata lá estes dados e o país foi retirado, retirem a que vale e registem-na outra vez a responder «sim» à última pergunta. Se o país está negado ou por tratar, não se contorna |
| «EM VIGOR, SEM REGISTO» na lista | Foi escrita por outro caminho, sem documento aqui. Descubram qual; se ninguém o souber, `retirar-autorizacao` fecha-a |
