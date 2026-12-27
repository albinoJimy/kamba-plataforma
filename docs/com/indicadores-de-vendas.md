# Os indicadores de vendas: como se calcula cada número, e o que ele não diz

| Campo | Valor |
|---|---|
| Documento | Indicadores de vendas por loja (KAM-412) |
| Versão | 1.1, **PROPOSTA** |
| Dono | Dono do painel e Dono do DAT |
| Nomes | `../../specs/02_Dicionario_de_Dados_Canonico.md` §3.130 e §3.153 |

O dono lê isto resumido no fundo da página «Vendas» do painel. Aqui está inteiro, com a fonte de cada número.

## 1. As regras de todos

- **Os dias são de Luanda**, da meia-noite à meia-noite. A base guarda as horas em UTC.
- **Hoje não entra.** Um dia a meio parecia uma quebra. As contas vão até ontem, fazem-se à 01:20 de Luanda, e a página diz até
  quando vão e quando se fizeram. Se a volta faltou, avisa.
- **«Sem dados» não é zero.** Cada fonte tem um primeiro dia. Antes dele não se sabe, e a página di-lo; se nasceu a meio dos 7 ou 30
  dias, diz «só desde». Zero quer dizer que a fonte já existia e nada aconteceu.
- **As janelas não se somam.** Uma pessoa que voltou três dias é uma pessoa em 7 dias. Por isso há contas próprias para cada dia, cada
  semana de sete dias e os trinta dias.
- **Cada volta refaz os trinta dias.** Uma encomenda de há uma semana paga hoje muda o número dessa semana.
- **Uma pessoa com duas fichas é uma pessoa.** Quando a plataforma as junta, as contas seguem a ficha que ficou.
- **Não contam** o número do dono, os que ele teve antes de trocar de telefone, nem os contactos que fizeram a conversa de ensaio da
  loja. Se o dono experimentar a loja de outro telefone, conta como cliente: não há forma de o saber.
- **Desligar e voltar a ligar deixa falhas.** Se a contagem das palavras ou os carrinhos guardados estiverem desligados só alguns dias,
  esses dias somam zero sem se saber. Sem registo nenhum em toda a janela, a página diz «sem dados».
- **Nenhuma outra loja entra.** O cálculo filtra pela loja em cada tabela, e a leitura passa pela RLS.

## 2. Cada número

| Número | Como se calcula | O que não diz |
|---|---|---|
| **Encomendas que foram pagas** (o primeiro) | Das encomendas criadas nestes dias, quantas têm hoje pagamento recebido (`paga_at`), sobre todas as criadas | As dos últimos dias ainda podem ser pagas: o número recente sobe. Uma devolvida depois de paga conta como paga. É a confirmação da loja que conta, e não o momento em que o cliente enviou o dinheiro |
| Procuraram um produto | Pessoas distintas com uma pesquisa respondida (`tool_audit`, `search_catalog`, `ok`) | Se encontraram o que queriam. Quem carregou num botão de um produto antigo não pesquisou |
| Puseram no carrinho | Pessoas distintas com um carrinho guardado criado nestes dias | Não é parte exacta da linha de cima: a pessoa pode ter procurado antes destes dias |
| Encomendaram, Pagaram | Pessoas distintas com encomenda criada, e com encomenda dessas já paga | O mesmo: o funil conta pessoas por passo, e não segue cada pessoa |
| Conversas começadas | Mensagens escritas no WhatsApp por alguém de quem não há outra nas 24 horas antes | Quem só tocou em botões ou só enviou imagens não conta. **O que se escreve enquanto uma pessoa da loja atende também não**: a `agent_messages` só guarda o que o assistente leu. Depois de dias de atendimento por uma pessoa, a primeira mensagem ao assistente conta como conversa nova |
| Pesquisas | Quantas pesquisas foram respondidas | Pedir «ver mais» conta outra vez, porque a `tool_audit` não os distingue |
| Produtos encontrados, e os mais encontrados | Cada produto da primeira página de uma pesquisa, acima do limiar de relevância. Se o assistente responde com uma pergunta («qual deles?», «em que moeda?»), não contam | Se o cliente os viu todos: quem pede logo uma quantidade vê só o que vai para o carrinho. Substitui «produtos consultados»: uma abertura da ficha não fica registada por produto |
| Carrinhos criados | Carrinhos guardados que começaram nestes dias | Um carrinho que o cliente refez logo a seguir conta duas vezes |
| Artigos nos carrinhos | As linhas que cada carrinho tem no fim, sem contar as quantidades | **Não são todos os artigos postos**: um que foi tirado não conta |
| Carrinhos abandonados | Largados, expirados ou abertos já fora do prazo, sobre esses mais os que deram encomenda | Os que ainda estão abertos, os trocados por outro, e os que ficaram por fechar a quem encomendou a seguir, ficam de fora da conta. Um carrinho de ontem ainda pode acabar em encomenda |
| Encomendas confirmadas | Encomendas criadas nestes dias. No Vendedor, a encomenda nasce quando o cliente confirma | A que o cliente trocou por uma versão corrigida (KAM-411) não conta: conta a nova |
| Canceladas, Expiradas sem pagamento | As que acabaram assim **sem terem sido pagas** | Porquê, e quem cancelou |
| Ainda por pagar | Criadas menos pagas, canceladas e expiradas | — |
| Valor médio | O total das encomendas pagas, menos o que a loja devolveu, a dividir pelas que não foram devolvidas por inteiro. Ao cêntimo, com a entrega incluída. Sem dados se todas foram devolvidas | Não se mostra o valor do que está por pagar (KAM-403) |
| Devolvido aos clientes | Das encomendas pagas criadas nestes dias: o total das devolvidas por inteiro, mais os artigos em falta (KAM-406) e as partes (KAM-411) que a loja registou como devolvidas ou deixou em crédito | O que ainda está por devolver. O dinheiro recebido a mais também não entra: nunca fez parte do total. Conta no dia da encomenda, e uma devolução feita mais de trinta dias depois já não muda a conta |
| Tempo até ao pagamento | A mediana dos segundos entre criar a encomenda e o pagamento, só das pagas | Conta até a loja confirmar. Uma loja que confirma tarde parece ter clientes lentos. No dinheiro à entrega inclui a entrega |
| Palavras mais procuradas | Ver o §3 | O que se procura **e a loja não tem** |

## 3. As palavras, e porque não dizem quem as escreveu

O que o cliente escreve pode ter o nome, a morada ou o telefone dele. Por isso o texto **nunca se guarda** para isto. A pesquisa conta
só as palavras que **já estão no nome de um produto à venda na loja**. O filtro está dentro da consulta que
grava, e a tabela `dat.procura_dia` não tem contacto, conversa nem turno.

- Uma palavra só de algarismos, ou com menos de 3 caracteres, nunca conta. A tabela também a recusa.
- A descrição do produto fica de fora: é texto livre, e cabia lá quase tudo. A categoria também: o índice ainda não a tem.
- De cada pergunta contam-se as primeiras 20 palavras. Uma contagem que demore mais de 150 ms perde-se, para a resposta não esperar, e
  fica no registo do `agr` (`procura_do_dia`).
- **O caso que sobra:** um cliente chamado «Domingas» numa loja que venda «Bolo Domingas» soma um a essa palavra. O que fica é o nome
  do produto, sem dizer quem a escreveu, e só aparece a partir de 3 vezes.
- **O preço desta escolha:** não se vê o que se procura e a loja não tem. É a informação mais útil para comprar stock, mas é texto do
  cliente. O `../tecnica/06_Dados_Eventos_Analytics.md` §10.1 desenha-a para cinco pessoas diferentes ou mais. Fica para outro ticket.

## 4. A volta

O *job* `indicadores` (`../../services/com/src/indicadores/varrer.ts`) corre uma vez por dia, às 00:20 UTC, **com uma ligação à base
de cada vez**: primeiro lê que fichas são a mesma pessoa, como `kamba_app`, e depois faz as contas, como `kamba_batch`. Faz as lojas uma a uma, cada uma na sua transacção. Uma loja que falhe não pára as outras, e a volta acaba com erro.
Não se repete sozinha: a do dia seguinte refaz tudo. As linhas apagam-se ao fim de 36 meses.

## 5. Ligar e desligar

`KAMBA_INDICADORES` = `ligada` no `com`, no `agr`, no `onboarding-web` e no *job*. **Desligada por omissão**, ligada só em `staging`.
As palavras e os produtos encontrados só se contam a partir do dia em que se liga no `agr`; o resto lê-se de fontes que já existem. Os
carrinhos precisam também da `KAMBA_CARRINHO_GUARDADO`.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | **KAM-412.** Primeira versão: como se calcula cada indicador, e o que ele não diz. | Equipa KAMBÁ (redigido por agente) |
| 1.1 | Dezembro 2026 | **KAM-520.** O valor médio desconta o que a loja devolveu, e há uma linha nova, «Devolvido aos clientes». | Equipa KAMBÁ (redigido por agente) |
