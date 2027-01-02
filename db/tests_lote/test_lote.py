"""O processo de lote do onboarding contra o PostgreSQL do gate — KAM-198.

O processo vive em `services/onboarding-web/src/lote/` e o adaptador SQL da fila
em `packages/core-ts/src/revisao/sql.ts`; o ensaio de base de dados e
`packages/core-ts/tests_bd/lote.bd.test.ts`. Esta suite e o que o poe a correr
contra a base descartavel, com o `kamba_batch`, o `kamba_app` e o
administrador, e as migracoes em `head`.

Porque e suite propria: e **TypeScript** contra a base, como a `tests_avisos` e
a `tests_modos`, e nenhuma das baterias de `db/tests/` corre Node. E nao e na
`tests_avisos` porque o objecto e outro — aqui e a fila de revisao da `0048`, o
`onboarding_case` da `0043` e a `screening_decision` da `0044`, e o que se prova
e o processo que os junta.

**O que esta suite nao mede**, e onde se mede: a configuracao, o arranque sem
credenciais, a recusa de um papel trocado, o aviso sem via e as rotas sao do
*gate* 4 (`services/onboarding-web/tests/lote.test.ts`); a forma do trinco e
dos onboardings sobre duplos, tambem (`packages/core-ts/tests/revisao.lote.test.ts`);
o `/metrics` sem fuga e do caso `X-01/ts/lote` do *gate* 6.

**E a lista de espera do KAM-095** (`packages/core-ts/tests_bd/capacidade.bd.test.ts`)
corre aqui tambem: o adaptador SQL dela (`capacidade/sql.ts`) corre como
`kamba_batch` e e no processo de lote que vai ligar (credor KAM-092). E um
ficheiro a mais na mesma suite, e nao uma suite nova: uma suite nova e uma linha
do alvo do *gate* 8 no `Makefile`.

**E a regua de cobranca do KAM-058** (`packages/core-ts/tests_bd/regua.bd.test.ts`),
pela mesma razao: o motor corre como `kamba_batch` e suspende pelo
`transition_tenant` da `0058`, e so a base verdadeira prova a funcao.

**E o off-boarding do KAM-098** (`packages/core-ts/tests_bd/offboarding.bd.test.ts`),
pela mesma razao outra vez: o pedido, o canal e a revogacao correm como
`kamba_batch` e encerram pelo `transition_tenant` da `0058`. A limpeza do
`tenant_state_log` e a do KAM-092, no `after` do ficheiro.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.base import ComBase
from tests_lote import node

FICHEIROS = (
    "tests_bd/lote.bd.test.ts",
    "tests_bd/capacidade.bd.test.ts",
    "tests_bd/regua.bd.test.ts",
    "tests_bd/offboarding.bd.test.ts",
    # KAM-332: o resto da purga (a conta do Chatwoot e a fila) pelo processo de
    # lote, sobre o `purge_log` real e o trinco da purga Python.
    "tests_bd/offboarding_purga.bd.test.ts",
    # KAM-200: o T&S corre no processo de lote (o consumidor, as varreduras e as
    # decisoes da fila), e so a base prova a porta, o registo e os triggers.
    "tests_bd/trust.bd.test.ts",
    # KAM-203: o recalculo da confianca a correr no processo de lote. O Node
    # corre os ficheiros pela ordem do nome, nao pela desta lista: este corre
    # depois do capacidade e antes do lote, e o `after` dele apaga os casos de
    # recurso que abriu, que o `limpar` do lote.bd nao sabe apagar.
    "tests_bd/confianca.bd.test.ts",
    # KAM-504: a conta que o dono confirmou, da mudanca ao caso, com a escada e o nivel. Antes do lote.
    "tests_bd/conta_confirmada.bd.test.ts",
    # KAM-202: a activacao no processo de lote (o catalogo minimo, o teste e o
    # `activar`) e a pagina do dono a abrir a tentativa pela aplicacao.
    "tests_bd/activacao.bd.test.ts",
    # KAM-236: o registo, o OTP, os contadores e as revogacoes do painel do
    # `onboarding-web` sobre a `0084`, como `kamba_app`, e o reinicio.
    "tests_bd/inscricao.bd.test.ts",
    # KAM-240: a idempotencia do PATCH do painel sobre a `0089`, como
    # `kamba_app`, entre dois processos e depois de um reinicio.
    "tests_bd/idempotencia.bd.test.ts",
    # KAM-239: o estado do guia na `onboarding_guia`, como `kamba_app`, e a
    # lista, os gates e a fila pela rota interna do processo de lote real.
    "tests_bd/guia.bd.test.ts",
    # KAM-325: o `restrito` dos canais projectado no tenant, como `kamba_batch`,
    # pelo `transition_tenant` da `0058`. Corre depois da regua e do
    # off-boarding, os dois que deixam tenants `restrito` sem canal restrito.
    "tests_bd/restricao.bd.test.ts",
    # KAM-433: a segunda pessoa que confirma pagamentos, pela porta do painel como
    # `kamba_identity` e pela volta do lote, sobre a `0127`.
    "tests_bd/segunda_pessoa.bd.test.ts",
    # KAM-479: a re-analise de uma politica nova, com a ficha do produto, pelas
    # ligacoes do `kamba_app` e do `kamba_batch`.
    "tests_bd/reanalise.bd.test.ts",
    # KAM-499: a volta que a chama, com o gasto lido da `dat.llm_call_log`.
    "tests_bd/releitura.bd.test.ts",
    # KAM-503: o nome que fica por rever abre o caso, e a decisao chega ao produto.
    "tests_bd/nomes.bd.test.ts",
    # KAM-529: as vendas por marcar limitam a loja, o dono recorre, e a decisao chega a escada. Antes do lote.
    "tests_bd/recurso.bd.test.ts",
    # KAM-540: suspender e levantar uma loja, com o aviso ao dono, e o teste que volta a falhar. Antes do lote.
    "tests_bd/casos.bd.test.ts",
    "tests_bd/contratos_propostos.bd.test.ts",
    # KAM-514: as credenciais do cofre que nada na base aponta.
    "tests_bd/sem_dono.bd.test.ts",
    # KAM-537: as chaves, as contas e os segredos que nao sao de loja nenhuma.
    "tests_bd/orfaos.bd.test.ts",
    # KAM-537: os registos que o dono deixou parados fecham-se, e os que esperam por nos nao.
    "tests_bd/abandono.bd.test.ts",
    # KAM-448: a conta e os segredos do atendimento de cada loja, como `kamba_app`.
    "tests_bd/ligacao.bd.test.ts",
    # KAM-550: as mensagens-modelo de cada loja na Meta, e os avisos do guia ao dono.
    "tests_bd/modelos_da_meta.bd.test.ts",
)

#: Os `describe` do ficheiro: os dezanove cenarios do processo de lote partilham as
#: sementes, e a lista de espera (KAM-095) e a regua de cobranca (KAM-058) tem
#: cada uma o seu.
GRUPOS = (
    "o processo de lote contra a base",
    "a lista de espera contra a base",
    "a régua de cobrança contra a base",
    "o off-boarding contra a base",
    # KAM-248: as provas do titular na `offboarding_prova` da `0101`, como `kamba_app`.
    "as provas do titular na base (KAM-248)",
    # KAM-332: o pedido aberto pelo lote e o resto da purga.
    "o pedido aberto pelo lote com as provas que o painel consumiu (KAM-332)",
    # KAM-098: o estado do pedido, outra geração dos dados e a entrega do certificado.
    "a saída vista pelo dono, contra a base (KAM-098)",
    "o resto da purga contra a base",
    "Trust & Safety em produção contra a base",
    "a confiança gradual a correr contra a base",
    # KAM-504.
    "a conta confirmada pelo dono",
    "adversarial (f) do KAM-096, os dois lados: a recusa da base e o alerta (KAM-219)",
    "a activação no lote contra a base",
    "a inscrição na base (KAM-236)",
    # KAM-209: a varredura do preço anómalo, no ficheiro do T&S.
    "o preço anómalo contra a base (KAM-209)",
    "a idempotência do painel na base (KAM-240)",
    "o guia na base (KAM-239)",
    "a projecção do restrito contra a base (KAM-325)",
    "a segunda pessoa da loja contra a base (KAM-433)",
    "a re-analise da ficha contra a base",
    "a volta da releitura contra a base",
    "os nomes por rever contra a base (KAM-503)",
    "o recurso de uma loja limitada contra a base (KAM-529)",
    "as credenciais sem dono contra a base (KAM-514)",
    "os recursos sem loja contra a base (KAM-537)",
    "os registos parados contra a base (KAM-537)",
    "as mensagens-modelo de uma loja nova",
    "o atendimento de uma loja contra a base (KAM-448)",
    "os textos dos contratos que esta versão traz (KAM-546)",
)

#: Os testes que **tem** de ter corrido e passado, pelo nome. Sao a letra dos
#: criterios do bloco: o ciclo contra a base (2), o efeito por reaplicar e o
#: screening (2), a quota entre processos (5), e a lista que sobrevive, que o
#: servico marca, que um processo nao apaga ao outro e que o lote so ve depois
#: da carencia (2), a fase que a reaplicacao nao desfaz (achado 2 da revisao
#: adversarial), e o processo inteiro a arrancar em `prod` contra a base (1 e 3).
TESTES_OBRIGATORIOS = (
    "uma volta drena a triagem, dá o alerta atrasado uma vez e mede o que a base tem",
    "o efeito por reaplicar aplica a fase, e o aviso sem via deixa-o na lista",
    "o screening de um caso de catálogo grava como kamba_batch no tenant do caso, uma vez, e resolve",
    "a quota de uma origem aguenta vinte processos a abrir ao mesmo tempo; sem o trinco, não",
    "a lista de efeitos por reaplicar sobrevive a um reinício do processo",
    "o serviço marca o caso na base antes dos efeitos: uma decisão cujo aviso falha fica marcada",
    "o resolver de um processo não apaga a marca que outro escreveu depois de ele a ler",
    "a carência esconde do lote a marca de quem ainda está a correr os efeitos",
    "reaplicar um pedir_info não desfaz a fase que mudou depois da decisão; sem mudança, aplica-a",
    "o processo arranca em prod com as duas credenciais, serve /healthz e /metrics, e pára no SIGTERM",
    # KAM-098: um cancelamento nao se desfaz com as provas de antes.
    "um pedido cancelado não se reabre com as provas que já serviram, e reabre-se com outras",
    # KAM-339: o ensaio do criterio 4, contra a base do gate 8.
    "o kamba_app não escreve a marca, e o usado_at escrito à mão sem ela não abre (KAM-339)",
    "acertadas e depois reemitidas, as provas não abrem: a marca fica, mas a prova voltou a estar por usar (KAM-339)",
    # KAM-092: as duas portas da aprovacao, ligadas. A decisao humana e o
    # `k1_ok` passam a `aprovado` so pelo `advance_case`, com o agregador; e a
    # aprovacao automatica entra na amostra do KAM-089.
    "a decisão humana aprova pela porta: a fase passa a aprovado e sai um tenant.approved, uma vez",
    "com o aceite em falta a decisão sobe como erro, sem ficar na lista, e o varrimento aprova quando o aceite chega",
    "um k1_ok antes do aceite fica por aprovar, e o varrimento aprova e amostra quando ele chega",
    "um k1_ok com um caso de categoria por decidir não aprova, e a aprovação da categoria chega pelo varrimento",
    "o recurso aprovado sai de rejeitado pela porta, e emite uma vez",
    "uma rejeição depois de aprovado e um recurso aprovado não emitem um segundo tenant.approved",
    "o marcarFase não escreve aprovado, nem com o tipo contornado",
    "um k1_ok aprova pela porta e, sem humano, entra na amostra uma vez",
    "um k1_ok com intervenção humana não é amostrado, e com o screening em falta não aprova",
    # KAM-095: o `ListaSql` verdadeiro contra a base (criterio 9, com o
    # controlo sem tranca) e a ordem dos parametros do `transitar`.
    "vinte reservas de casos novos com uma vaga dão uma; sem a tranca do adaptador, mais",
    "convite, expiração e desistência pelo serviço escrevem cada coluna no sítio dela",
    # KAM-058 e KAM-534: a mensalidade, pelas duas voltas verdadeiras (a do `pay` como `kamba_pay` e a da regua como
    # `kamba_batch`), com as pessoas pela consola.
    "da loja activa ao mês pago: 30 dias grátis, um mês com as parcelas, dois avisos, e quem paga a tempo não pára",
    "quem não paga: o assistente pára no D+10, a loja fica como estava, e o pagamento liga-o na volta seguinte sem cobrar os dias parados",
    "um processo parado três dias, ou um SMS que não chega, atrasa a paragem: nunca saem dois avisos seguidos",
    "um envio de que não se sabe o fim não se repete, e sem número fica para uma pessoa, que o dá por dito",
    "ninguém pára por falha nossa: com o pay parado, com uma aprovação a meio, ou com a flag da paragem desligada",
    "nas horas de silêncio nada sai e ninguém pára",
    "o teste que acaba a 28, 29, 30 ou 31, e em Fevereiro: ninguém paga dias dele, nem um dia a mais",
    "um acordo soma-se à base, conta do mês seguinte e avisa-se antes; o de outra loja não se mistura",
    "um módulo só se liga com preço decidido, paga-se do mês seguinte, aguenta uma mudança de plano e desliga-se quando acaba",
    "a base sobe para todas no mês seguinte, e sem preço não se abre mês nenhum",
    "a suspensão do Trust & Safety manda: não se cobra nem se avisa, e pagar não a levanta",
    "dois processos ao mesmo tempo dão um mês, uma cobrança e um aviso",
    "a loja cujo número só vive na plataforma lê que ninguém vai responder",
    "vinte lojas pagas voltam numa volta, e as duas voltas cabem no minuto",
    # KAM-098: o off-boarding pelo codigo TypeScript, como `kamba_batch` — o
    # pedido com a dupla confirmacao (1, adversarial a), o canal pelo guarda da
    # saga (3), o cancelamento em D3 (adversarial b) e a revogacao com o
    # `tenant.closed` e o crash a meio (5 e 9).
    "o pedido exige as duas confirmações: só com a sessão é recusado e nada se escreve",
    "T&S só encerra um tenant suspenso com uma sanção de encerramento, e o titular não a cancela",
    "um pedido de T&S toma o pedido vivo do titular, que deixa de se poder cancelar",
    "o canal: cancela a subscrição, desliga o canal, e nenhuma chamada toca no WABA nem no número; o CHR deixa de encaminhar",
    "cancelado em D3: o canal volta ao que era, e nenhuma fase seguinte corre",
    "os pendentes: sem encomendas, reservas nem reembolsos abertos, a fase conclui com os telefones no STO",
    "a revogação no D7: as portas da saga, os entitlements, os canais e um tenant.closed; um crash a meio retoma",
    # KAM-248: as provas do titular sobre a base (criterio 1): o uso unico, a
    # validade, o tecto de tentativas e o pedido aberto por elas.
    "o OTP e a ligação conferem uma vez cada, e a base guarda só os resumos",
    "a ligação vencida, a de outro tenant e o token errado não conferem; o OTP esgota às cinco erradas",
    "o pedido do titular abre com as duas provas da base, e o resultado não leva nada do dono",
    "de dois acertos concorrentes do mesmo OTP, só um confere",
    # KAM-200: o consumidor (1), a escada pela porta com o evento (8 e 9), e as
    # varreduras auditadas com a mudanca de conta (2 e 5).
    "o consumidor como kamba_app: a encomenda do próprio dono dá um auto_compra e o aviso, e a reentrega é duplicada",
    "a escada humana suspende pela porta, com registo e evento, e o recurso provido reactiva",
    "uma volta das varreduras deixa uma linha batch.run por varredura, e a mudança de NIF abre um caso, uma vez, no tenant dela",
    # KAM-203: a volta diaria sobe e desce (1), a sancao chega a base sem
    # esperar pelo dia (4), a aprovacao da o nivel 0 (3), a reentrega do
    # `order.delivered` (2) e o isolamento.
    "a volta diária dá o nível 0, sobe com cinco pedidos elegíveis, a disputa aceite desce, e reexecutar não escreve",
    # KAM-439: os limites do plano pago dados pela regua.
    "KAM-439: quem passa a ter assinatura fica com os limites do plano pago, uma vez, e o que é da loja fica",
    "uma limitacao da escada automática desce o tenant na varredura seguinte, sem esperar pelo dia",
    "a varredura desce por sinal alto, e nem um aviso só nem uma limitacao com recurso provido fazem candidato",
    "um k1_ok aprova pela porta e o tenant fica no nível 0, como kamba_batch",
    "o order.delivered repetido recalcula duas vezes e escreve uma",
    "o recálculo de A nunca escreve o nível de B: nem o faz nascer, nem o desce",
    # KAM-219: o adversarial (f) do KAM-096 com os dois lados — a recusa da base
    # e o contador que a regra `confianca_tecto_escrita_recusada` le — e o
    # controlo dos Testes Requeridos, a escrita do `kamba_batch`.
    "o recalculo com o kamba_app no lugar do lote e recusado na leitura do motivo, e a recusa conta uma vez",
    "o kamba_app a escrever o tecto do proprio tenant, com o contexto dele, leva 42501 e cada tentativa conta",
    "o controlo: o mesmo recalculo como kamba_batch escreve o tecto e nao conta",
    # KAM-202: os criterios 1 e 2 contra a base, pela montagem real do lote e
    # pelo adaptador real da pagina.
    "KAM-202: o lote conta o catalogo minimo, grava o gate e tira o caso de aguarda_catalogo",
    "KAM-202: com quatro elegiveis o gate fica vermelho e o caso nao avanca",
    "KAM-202: a pagina abre a tentativa pela ligacao da aplicacao, e o lote fecha-a ok com os quatro factos",
    "KAM-202: sem entrega, o lote fecha a tentativa falhada com sem_entrega depois da janela",
    # KAM-442: a activacao passa pelo gate de go-live.
    "KAM-442: em prod, com os seis gates verdes, a loja nao se activa sem o go-live, e diz-se uma vez o que falta",
    "KAM-442: sem ambiente dito, o processo decide como em prod",
    "KAM-442: em staging avisa e activa, e uma volta de prod nao desactiva a loja",
    # KAM-550: uma vez por conta, so o texto aprovado, e so os avisos da conta que a loja usa.
    "pede-se uma vez, com o texto aprovado e o token da loja, e a aprovação lê-se na volta certa",
    "uma volta que morre entre o pedido e a escrita não pede duas vezes",
    "um aviso da conta que a loja deixou não toca na mensagem da conta nova",
    "os avisos do guia saem depois de o registo avançar sozinho",
    # KAM-514: so se revoga o que nada aponta ha um dia, e na duvida nada.
    "um segredo sem dono ha um dia e revogado e auditado; os que alguem aponta ficam",
    "uma ligacao que confirma na base entre as duas leituras, ou a seguir a elas, nao perde o segredo",
    "uma leitura que falha ou vem incompleta nao revoga nada",
    "acima do tecto nao se revoga nenhum, e diz-se",
    # KAM-537: o que nao e de loja nenhuma conta-se, e uma lista incompleta nunca da zero.
    "uma chave, uma conta e um segredo sem loja contam-se; os de tres lojas nao",
    "um nome que nao e de loja nenhuma conta-se, e a conta registada vale com qualquer nome",
    "um registo fechado sem loja so conta passado um dia, e nunca com o numero ligado",
    "numa loja encerrada a chave conta depois da revogacao, e o atendimento so depois da purga",
    "uma lista que falha nao da zero, e nao tira a contagem as outras",
    "uma lista vazia, com lojas que criaram os seus, e a de outro sitio",
    "com um papel que nao ve todas as lojas, para",
    "com os quatro contratos publicados, cada fase de espera fica com 13 dias e fecha com 15",
    "uma fase em que o dono nao pode fazer nada nunca fecha",
    "avisa ao dia 11, uma vez, e sem o aviso entregue ha tres dias nao fecha",
    "sem o telefone provado nao ha aviso",
    "um passo do dono recomeca a conta, desmente o aviso, e pede outro",
    "quem espera pela KAMBA nunca fecha",
    "um documento pedido que nao veio fecha com o caso de revisao, sem decisao escrita",
    "os contratos por aceitar so contam com os quatro publicados, e desde esse dia",
    "o tempo em que esperou por nos nao conta, e entrar com o codigo recomeca a conta",
    "um aviso velho ja nao serve: avisa-se outra vez",
    "o que se criou fica por desfazer pelo ciclo das lojas, e quem volta a tempo nao fecha",
    # KAM-513: a aprovacao do mapa, da versao viva e de outra.
    "KAM-513: em prod a loja activa-se com a aprovacao da versao viva, e nao com a de outra",
    # KAM-448: a ligacao do atendimento, a tranca entre ligacoes, duas lojas e o gate.
    "KAM-448: o kamba_app liga a loja uma vez, a linha leva so os nomes, e repetir nao escreve nada",
    "KAM-448: duas corridas ao mesmo tempo na mesma loja dao uma conta, e a outra recusa-se",
    "KAM-448: duas lojas; ligar, conferir e retirar uma nao toca na outra",
    "KAM-448: em prod o gate recusa a loja ate estar completa",
    # KAM-235: os *statuses* do simulador escrevem o `delivered_at` pelo estagio
    # do `worker-canal` (1), e o teste ponta a ponta com e sem o `ConsentGate` (3).
    "KAM-235: o delivered do simulador escreve o delivered_at pelo estagio, uma vez, e o observador da entregue",
    "KAM-235: ponta a ponta com o simulador, o ConsentGate montado e o lote fecha ok",
    "KAM-235: ponta a ponta com o simulador e sem o ConsentGate, o lote fecha falhou com sem_consentimento",
    # KAM-499: o ponto de entrada do *job*, com as ligacoes e o adaptador de producao.
    "a tarefa inteira, como o CronJob a corre: le, decide e sai com 0; sem o AGR, sai com 1",
    # KAM-500: a mesma tarefa, com o que uma importacao deixou por publicar.
    "a tarefa poe a venda o que o ficheiro do dono mandou, com a confirmacao dele, e so isso",
    # KAM-236: o registo sobrevive a um reinicio do processo, as buscas que
    # atravessam tenants so devolvem o caso e o tenant, e os contadores e as
    # revogacoes sao partilhados entre processos.
    "KAM-236: o registo cria o caso num processo e outro processo acerta o código, conclui e reconhece a chave",
    "KAM-236: o kamba_app não lê o caso de outro tenant pela tabela, e as funções só devolvem o caso e o tenant",
    "KAM-236: trinta verificações concorrentes de dois processos comparam no máximo cinco, e o código certo depois não entra",
    "KAM-236: dois registos concorrentes do mesmo NIF dão um caso, e a mesma chave concorrente também",
    "KAM-236: vinte anotações de dois processos somam vinte, e o trocarUltimo concorrente devolve null uma vez",
    "KAM-236: uma sessão revogada continua revogada depois do reinício, e o corte de um tenant não toca o outro",
    # KAM-521: os pedidos de codigo ao mesmo tempo, num servidor e em dois.
    "KAM-521: cinco pedidos de código ao mesmo tempo mandam um só SMS, com 1 servidor(es)",
    "KAM-521: cinco pedidos de código ao mesmo tempo mandam um só SMS, com 2 servidor(es)",
    "KAM-521: a reserva não passa do máximo da janela, e uma vaga volta quando a janela anda",
    # KAM-209: o preço anómalo contra a base — as 19 e 20 referências e as
    # fronteiras (Testes Requeridos), a `outra` e as sem categoria, e o
    # isolamento: a mediana atravessa tenants só pelo `kamba_batch`.
    "19 referências de outras lojas não avaliam; a 20.ª avalia, e o sinal diz só a contagem",
    "1% e 100× da mediana ficam dentro; um cêntimo para fora sinaliza",
    "as ofertas sem categoria e as da `outra` não se avaliam, e a volta conta as sem categoria",
    "doze SKUs anómalos são um sinal, e não dão aviso nem limitação só por preço",
    "uma loja com 20 ofertas a 1 Kz não fixa a mediana, e a volta conta a oferta que não avaliou",
    "a mediana atravessa tenants só pelo kamba_batch: o kamba_app vê as ofertas do seu tenant e mais nenhuma",
    "só as publicadas, não apagadas e de preço fixo são referência; o `a_partir_de` avalia-se",
    # KAM-240: dois processos com a mesma chave gravam uma vez (e o controlo em
    # memoria duas), a repeticao depois do reinicio, a mesma chave com outro
    # conteudo e noutro tenant, o que nao se guarda, a chave vencida, e a ligacao
    # de quem tem a tranca a cair.
    "KAM-240: dez pedidos com a mesma chave de dois processos gravam uma vez; em memória, duas",
    "KAM-240: a repetição depois de um reinício devolve a resposta guardada sem correr nada",
    "KAM-240: a mesma chave com outro conteúdo dá reutilizada, e noutro tenant é outra chave",
    "KAM-240: um 5xx e uma sessão revogada não ficam, o pedido que esperava corre ele, e o kamba_app não apaga",
    "KAM-240: uma chave vencida e por purgar reaproveita-se com outro conteúdo",
    "KAM-240: a ligação de quem tem a tranca cai a meio, e o outro corre; o PATCH do primeiro não é cancelado",
    # KAM-239: o estado do guia sobrevive a um reinicio, a reserva e os gates
    # chegam a base pelo lote, e a volta dos 30 minutos e do lote.
    "KAM-239: o estado do guia escrito por um processo lê-se igual noutro processo, depois do reinício",
    "KAM-239: a reserva, o meta_pagamento, o meta_es e o es_falhado chegam à base pela rota interna do lote",
    "KAM-239: o abandono dos 30 minutos corre no lote em todos os tenants, e a aplicação recusa-o pelo nome",
    # KAM-254: uma transicao com o lote em baixo chega ao gate e a fila na volta
    # seguinte, e a reconciliacao tranca o guia contra uma transicao concorrente.
    "KAM-254: uma transição feita com o lote em baixo chega ao onboarding_gate e ao review_case quando o lote volta",
    "KAM-254: a reconciliação espera por uma transição por confirmar, e escreve o gate do estado que ganhou",
    "KAM-254: a reconciliação não reabre um caso decidido, não se deixa tapar pelo teste, apaga o verde velho e não toca nos mortos",
    "KAM-254: sem via, um convite que vence duas vezes no lote real não abandona o caso nem gasta tentativa",
    # KAM-325: a projeccao, com os controlos negativos (o canal ainda ativo, os
    # estados que nao se tocam e o `kamba_app` sem o `UPDATE (estado)`).
    "KAM-325: com todos os canais restritos o tenant passa a restrito, uma vez, e volta a ativo com um canal reposto",
    "KAM-325: o último canal restrito desligado levanta a restrição; um pendente não conta como vivo",
    "KAM-325: suspenso, onboarding e um tenant sem canais não transitam",
    "KAM-325: o kamba_app continua sem escrever o estado do próprio tenant (0007)",
    # KAM-433: o registo da segunda pessoa e a retirada, com o isolamento e as recusas.
    "KAM-433: o código dá a espera, e só o lote regista, passadas as 72 h, uma vez e com rasto",
    "KAM-433: cancelar durante a espera impede o registo, e depois pode pedir-se outro código",
    "KAM-433: um código novo mata o anterior, e dez pedidos ao mesmo tempo deixam um só vivo",
    "KAM-433: quem passou a dono, ou foi apagado, durante a espera não fica registado",
    "KAM-433: sem o aviso ao dono não há prazo, e o código por usar expira",
    "KAM-433: retirar desactiva com o dono no rasto, uma vez, e registar outra vez volta a activar",
    "KAM-433: uma loja não vê, não cancela e não retira o que é de outra, e o painel não regista ninguém",
)


class TestProcessoDeLote(ComBase):
    """Corre o ensaio em Node **uma vez**, e depois olha para o que ficou."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.saida = Path(tempfile.mkdtemp(prefix="kamba-lote-"))
        cls.execucao = node.correr(
            [
                "--test",
                "--test-concurrency=1",
                "--test-reporter=tap",
                "--test-reporter-destination=stdout",
                *FICHEIROS,
            ],
            cls.saida / "lote.tap",
        )
        cls.tap = cls.execucao.stdout
        cls.escrito = cls.execucao.stdout + cls.execucao.stderr

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.saida, ignore_errors=True)
        super().tearDownClass()

    @classmethod
    def _falhas_do_tap(cls) -> str:
        linhas = cls.escrito.splitlines()
        partes: list[str] = []
        for indice, linha in enumerate(linhas):
            if re.match(r"^\s*not ok \d+ - ", linha):
                partes.append("\n".join(linhas[indice : indice + 30]))
        resumo = [l for l in linhas if re.match(r"^# (tests|pass|fail) \d+$", l)]
        return "\n\n".join([*partes, " | ".join(resumo)]) or cls.escrito[-4000:]

    def test_o_ensaio_passa(self) -> None:
        self.assertEqual(
            self.execucao.returncode,
            0,
            f"node --test saiu com {self.execucao.returncode}:\n{self._falhas_do_tap()}",
        )

    def test_nenhum_teste_foi_saltado(self) -> None:
        """Num gate, saltar e falhar — a mesma regra do `correr_suite.py`."""
        saltados = re.findall(r"^# skip (\d+)$", self.tap, re.M)
        self.assertEqual([int(n) for n in saltados] or [0], [0], f"TAP:\n{self.tap[-3000:]}")

    def test_o_grupo_correu(self) -> None:
        for grupo in GRUPOS:
            with self.subTest(grupo=grupo):
                self.assertIn(grupo, self.tap)

    def test_os_testes_obrigatorios_passaram(self) -> None:
        """Pelo nome, e com `ok` a frente: a letra do que so a base prova."""
        for nome in TESTES_OBRIGATORIOS:
            with self.subTest(teste=nome):
                self.assertRegex(self.tap, rf"(?m)^\s*ok \d+ - {re.escape(nome)}$")

    def test_a_quota_imprime_a_medicao(self) -> None:
        """O numero do controlo sai no registo: e o que a seccao de verificacao cita."""
        medida = re.search(r"\[KAM-198\] quota (\d+): com trinco (\d+) abertos, sem trinco (\d+)", self.escrito)
        self.assertIsNotNone(medida, self.escrito[-2000:])
        print(f"    {medida.group(0)}")

    def test_a_reserva_da_lista_imprime_a_medicao(self) -> None:
        """O controlo sem tranca do KAM-095: o numero que a seccao de verificacao cita."""
        medida = re.search(r"\[KAM-095\] reserva: com tranca (\d+) concedida\(s\), sem tranca (\d+)", self.escrito)
        self.assertIsNotNone(medida, self.escrito[-2000:])
        print(f"    {medida.group(0)}")

    def test_a_idempotencia_imprime_a_medicao(self) -> None:
        """O controlo em memoria do KAM-240: o numero que a seccao de verificacao cita."""
        medida = re.search(r"\[KAM-240\] dois processos: na base (\d+) gravacao\(oes\), em memoria (\d+)", self.escrito)
        self.assertIsNotNone(medida, self.escrito[-2000:])
        print(f"    {medida.group(0)}")

    def test_a_regua_imprime_as_medicoes(self) -> None:
        """O KAM-058: os onze dias contra a base e a volta da reposicao de vinte."""
        for padrao in (
            r"\[KAM-058\] onze dias, cinco voltas por dia, contra a base: \d+ ms",
            r"\[KAM-058\] reposicao: vinte tenants numa volta de \d+ ms \(intervalo \d+ ms\)",
        ):
            with self.subTest(padrao=padrao):
                medida = re.search(padrao, self.escrito)
                self.assertIsNotNone(medida, self.escrito[-2000:])
                print(f"    {medida.group(0)}")


if __name__ == "__main__":
    unittest.main()
