# Runbook — um pagamento retido, e parar as confirmações de uma loja

**Esboço** (KAM-433, KAM-484 e KAM-495). Os comandos correm nos testes contra um PostgreSQL real; libertar,
recusar, parar e retomar **ensaiaram-se em `staging`** a 2026-12-29, com duas chaves e uma só pessoa, e nenhum passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | A loja confirmou um pagamento manual e um limite reteve-o: o dono ouviu que a KAMBÁ verifica, e a encomenda fica por pagar até alguém decidir. Ou o WhatsApp do dono, ou da segunda pessoa, está em mãos erradas (§6) |
| Severidade | P2 (*proposta*) |
| Quem age | Quem tem uma chave de pagamentos (uma de nomes, do KAM-503, não serve aqui), cada pessoa com a sua. **Libertar um pagamento e retomar as confirmações pedem duas pessoas**; recusar e parar, uma |
| Alertas que apontam para aqui | `pagamento_retido_por_decidir` (P2), com o mais antigo à espera há mais de 4 h (*proposta*); `pagamentos_retidos_por_ler` (P2), sem leitura há 15 min; `confirmacoes_suspensas_por_decidir` (P2), com uma suspensão há mais de um dia (*proposta*); `confirmacoes_suspensas_por_ler` (P2), sem leitura há 15 min |
| Estado | **Esboço** |

## 1. Ver

Entra com a tua chave, dentro da rede do servidor, com um prazo e uma razão. O prazo leva o fuso, e vai até sete dias; pede o que precisas:

```bash
ssh -t breakglass@<servidor> '2026-12-26T18:00:00+01:00 pagamento retido da loja X'
```

Abre-se uma consola, e não uma *shell*. O `ajuda` mostra os comandos e o `sair` fecha. Cada comando fica no `audit_log` antes de correr.

```text
pagamentos> retidos
```

Mostra os que estão retidos agora, os mais antigos primeiro: o pedido, o valor, a razão (`limite_diario`
ou `limite_por_contacto`), a loja, e quem já aprovou a libertação e porquê.

**Se o alerta é o `pagamentos_retidos_por_ler`**, corre o `retidos` à mesma e vê depois o Pod do
`onboarding-lote`: é ele que lê a idade, e o registo diz `retidos_por_ler` quando a leitura falha.

**O alerta é um para todos.** Com ele já ligado, um segundo pagamento retido não dá outro.

## 2. Verificar

O que se verifica é se **o dinheiro entrou na conta da loja**, e não se a loja diz que sim: foi ela que
confirmou. Uma imagem de comprovativo não é prova. Pede à loja o movimento no extracto do banco e confere
o valor e a data. Se as confirmações da loja estão a subir de repente, pode ser o WhatsApp do dono em mãos
erradas: liga-lhe para o número da [lista de contactos da KAMBÁ](convidar-uma-loja.md) (§4), antes de libertar.

**Em numerário** não há extracto. O dono ouviu que guarde o dinheiro e que escreva outra vez no dia
seguinte; com o limite livre, a confirmação dele passa sem ninguém daqui, e a linha sai da lista.

**Se suspeitas do WhatsApp do dono, recusar não chega.** Quem o tiver pode confirmar outra vez, e com o limite
livre a confirmação passa: a retenção trava o ritmo, e não a pessoa. **Pára primeiro as confirmações da loja (§6)**
e decide depois.

## 3. Decidir

| A situação | O comando |
|---|---|
| O dinheiro entrou | `libertar <id>`, **por duas pessoas, cada uma na sua sessão** |
| O dinheiro não entrou, ou não se consegue provar | `recusar <id>` |

A consola pergunta o motivo: 5 a 300 letras, **sem telefone nem IBAN**, porque a base recusa nove algarismos seguidos.

**Quem decide é a pessoa da chave, e ninguém o escreve.** Duas chaves da mesma pessoa contam por uma. Cada um usa só a sua: emprestar a
chave é decidir em nome de quem a tem.

**Também se decide na página dos gestores** ([`../gestao.md`](../gestao.md) §4), onde estiver ligada. As aprovações somam-se: uma
pessoa aqui e outra lá libertam, e a mesma nos dois lados não. A página pede também o valor que cada uma viu entrar, e não mostra o
que a primeira escreveu. O `retidos` mostra-o: quem for a segunda verifica antes de o correr.

Se a loja repetir a mesma confirmação, a linha fica a mesma, com a idade e a aprovação já dadas. Se confirmar
**outra pessoa, ou outro valor**, nasce uma linha nova, e a aprovação antiga não conta para ela.

## 4. O que acontece a seguir

**Os avisos ao dono e o pedido à segunda pessoa só existem com a `KAMBA_SEGUNDA_PESSOA` ligada no `agr`, e o aviso
ao cliente de uma recusa com a `KAMBA_PAGAMENTOS_INCOMPLETOS`.** Sem elas, fala tu com a loja; e um pagamento acima
do limiar, mesmo libertado, não tem por onde a segunda pessoa o confirmar.

- **Libertado, até ao limiar das duas pessoas da loja:** o pedido fica pago, e o cliente é avisado como em
  qualquer pagamento. O dono ouve-o quando escrever à loja.
- **Libertado, acima do limiar:** fica a faltar a segunda pessoa da loja. O pedido a ela sai quando o dono
  escrever; diz-lhe que escreva. Se o limite ainda estiver esgotado, a confirmação dela também fica retida, e
  decide-se outra vez.
- **Recusado:** a cobrança volta a esperar pagamento. O cliente ouve que o pagamento não foi recebido, e o
  dono ouve-o quando escrever. **Se já tinha fechado por prazo**, fica fechado, e o cliente não é avisado.

**Os limites não mudam com isto.** Uma loja que os atinge todos os dias precisa de outros limites, e isso é
decisão do fundador.

## 5. Quando o comando recusa

| A mensagem | O que fazer |
|---|---|
| Já não está retido, ou já foi decidido | Volta a correr o `retidos` |
| Quem confirmou já não pode confirmar nesta loja | Só se pode recusar. Outra pessoa da loja confirma depois |
| As confirmações desta loja, ou de quem confirmou, estão paradas | Só se pode recusar, ou esperar que se retomem (§6) |
| Falta outra pessoa | A tua aprovação ficou. Entra outra, com a chave dela, e corre o mesmo comando |
| A base recusou, ou não respondeu | Corre a listagem antes de repetir: diz se ficou feito |
| Já fechou por prazo, e o valor pede duas pessoas | Só se pode recusar. A loja devolve o dinheiro, ou combina um pedido novo |

Nada disto se contorna à mão na base: um `UPDATE` na cobrança fica sem a linha do *ledger* e sem o aviso.

## 6. Parar as confirmações de uma loja (KAM-495)

**Na dúvida, pára primeiro e verifica depois.** Parar não apaga nem recusa nada: os pagamentos abertos ficam por
confirmar e não expiram. O que custa é a loja não receber por transferência nem em dinheiro até se levantar; o
Multicaixa Express continua.

```text
pagamentos> lojas <parte do nome>
pagamentos> loja <id da loja>
pagamentos> parar <id da loja>
```

**Se o WhatsApp roubado é o da segunda pessoa**, escreve `parar <id da loja> <id da pessoa>`, com o id que o `loja` mostra. O dono continua a
confirmar, e pode registar outra. Com o id do dono, pára a loja toda.

**A suspensão não impede o resto.** Quem tem o WhatsApp do dono continua a poder decidir devoluções, mudar preços e ler
conversas. Trata disso com a loja no mesmo telefonema.

**Vê o que já foi confirmado.** A suspensão não desfaz pagamentos. **Uma primeira confirmação dada pelo WhatsApp do dono antes
dela continua a contar** depois de levantada. O `loja <id>` mostra os pagamentos por confirmar e quais já a tiveram: pergunta por
esses ao dono antes de levantar. Os que não reconhecer, recusa-os ele depois de levantada, com «<número do pedido> não recebi»
(com a `KAMBA_PAGAMENTOS_INCOMPLETOS` ligada). Se o dono trocar de número, essa primeira deixa de contar. A primeira de uma segunda pessoa parada deixa logo de contar.

**Se também o painel pode estar em mãos erradas, pára a loja toda**, e não só a pessoa: quem lá entra pede o registo de outra.

**O que cada um ouve.** Quem tentar confirmar lê que as confirmações estão paradas e que fale com a KAMBÁ, sem a razão, porque
pode ser o ladrão a ler. No painel, a loja vê o mesmo. O cliente que diz que pagou ouve que a loja vai confirmar.

### Retomar

Só com o número outra vez na mão do dono, provado **por um caminho que não seja aquele WhatsApp**: `presencial`, `documento`
(a operadora diz de quem é o número) ou `chamada`, para outro telefone que a KAMBÁ já tinha.

```text
pagamentos> paradas
pagamentos> retomar <id da suspensão>
```

**O id é o da suspensão, que o `paradas` mostra, e não o da loja.** Com o da loja nada muda, e ela continua parada.

**Duas pessoas, cada uma na sua sessão.** À primeira continua parada. Se houver notícia nova entre as duas, corre outra vez o
`parar`: a primeira aprovação deixa de contar. Depois, o dono escreve «olá» à loja, para receber os
pagamentos que esperam por ele. Se a segunda pessoa tinha um registo a meio, foi cancelado: pede-se outro código no painel.

**Se o dono mudou de número**, os pagamentos que esperavam passam para o número novo, e o que o antigo confirmou a meio deixa de
contar (KAM-497). Depois da troca, ele espera um dia até poder confirmar. Passado esse dia, escreve «olá» à loja e recebe-os.
Enquanto espera nada expira, e depois tem mais um dia para responder. Se ouvir que o registo do número está atrasado, vê se o
`onboarding-lote` está a correr. Um pagamento retido que o antigo confirmou já não se liberta: recusa-se, e o dono novo confirma-o.

**Uma mensagem recusada enquanto esteve parada não vale depois.** Quem quiser confirmar escreve outra.

Trocar o dono, registar outra segunda pessoa ou o lote do onboarding não levantam nada.

### Os limites

- **Quem administra o servidor pode passar por outra pessoa**: a credencial do portão está lá, legível pelo root. A regra das duas
  pessoas vale contra quem só tem uma chave.
- **Uma pessoa com dois códigos conta por duas.** Quem escreve a lista de chaves confere que cada pessoa tem um só código.
- **A prova é o que a pessoa escreve.** A base guarda-a e não a confere.
- **O código da pessoa fica no `audit_log`**, que não se apaga: usa-se um código, e não o nome completo.
- **O cliente que já disse que pagou não tem outra saída** enquanto durar: ouve que a loja vai confirmar. Se passar de um dia, fala com
  a loja sobre esses pedidos.
- **O alerta é um para todas as lojas.** Com um já ligado, uma segunda suspensão esquecida não dá outro: corre o `paradas`.

## 7. Quem tem chave

Cada pessoa gera a sua, com frase-passe, e entrega **só a pública**. A lista é de quem administra o servidor:

- em `staging`, um ficheiro com uma linha `<pessoa> <tipo> <base64>` por chave, e o
  [`acesso-de-excepcao.sh`](../../infra/k3s/instalacao/acesso-de-excepcao.sh). O ficheiro substitui a lista toda;
- em produção, o mesmo ficheiro e o [`consola-de-producao.sh`](../../infra/k3s/instalacao/consola-de-producao.sh), que exige duas pessoas e a
  ordem do fundador ([`instalar-producao.md`](instalar-producao.md) §8). **Ainda não há nenhuma chave em produção.**

**Uma chave perdida ou roubada** tira-se da lista logo: corre-se o guião com a lista sem ela, e em produção isso não pede ordem nem outra pessoa. As sessões já abertas seguem até ao prazo que pediram: fecha-as quem administra o servidor.

Com menos de duas pessoas na lista pode parar-se e recusar-se, mas nada se liberta nem se retoma.

## 8. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Emissão, em esboço (KAM-433) | Equipa KAMBÁ (redigido por agente) |
| 1.1 | Dezembro 2026 | §6: parar e retomar as confirmações de uma loja (KAM-495) | Equipa KAMBÁ (redigido por agente) |
| 1.2 | Dezembro 2026 | §6: o dono que trocou de número recebe os pagamentos à espera (KAM-497) | Equipa KAMBÁ (redigido por agente) |
| 1.3 | Dezembro 2026 | Decide-se pelo acesso de excepção, com a chave de cada pessoa, e não por um nome escrito; §7 nova, quem tem chave (KAM-484) | Equipa KAMBÁ (redigido por agente) |
| 1.4 | Dezembro 2026 | Ensaiado em `staging` com duas chaves; §6: o `retomar` pede o id da suspensão (KAM-484) | Equipa KAMBÁ (redigido por agente) |
| 1.5 | 2026-12-30 | §7: em produção a lista põe-se com o `consola-de-producao.sh` (KAM-613) | Equipa KAMBÁ (redigido por agente) |
| 1.6 | Janeiro 2027 | §3: também se liberta, recusa, pára e retoma na página dos gestores, e as aprovações dos dois lados somam-se (KAM-655) | Equipa KAMBÁ (redigido por agente) |
