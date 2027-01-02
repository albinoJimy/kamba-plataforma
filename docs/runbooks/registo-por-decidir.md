# Runbook — uma loja nova espera pela KAMBÁ

**Esboço** (KAM-531). Os comandos correm nos testes contra um PostgreSQL real e os processos verdadeiros; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O dono entregou os documentos e a leitura automática ficou na dúvida, ou a categoria não está na lista das permitidas. O dono lê que uma pessoa da KAMBÁ está a ver |
| Severidade | P2 (*proposta*) |
| Quem age | **Uma pessoa** com uma chave de documentos; **duas**, num caso de risco alto |
| Prazo | 1 dia útil de Luanda (*proposta*, [`../revisao.md`](../revisao.md)) |
| Alertas que apontam para aqui | `registo_por_decidir_parado`, `registo_aviso_por_dar`, `registo_limpeza_parada`, `antivirus_assinaturas_antigas`, `registos_por_medir` e `antivirus_sem_resposta`, todos P2 |
| Estado | **Esboço** |

## 1. Ver

Entra com a tua chave, dentro da rede do servidor, com um prazo e uma razão:

```bash
ssh -t breakglass@<servidor> '2026-12-27T18:00:00+01:00 documentos de lojas novas'
```

```text
documentos> documentos
documentos> abrir <documento>
```

O primeiro mostra os casos que esperam, os mais antigos primeiro, com a razão da dúvida e os documentos de cada um. O segundo dá um endereço que acaba
em `/entrar/documento#…`. Junta-lhe à frente o endereço público do ambiente e abre-o no navegador: **mostra o documento uma vez, e vale cinco minutos**.
Para o veres outra vez, ou se a página disser que não conseguiu, corre o `abrir` de novo: a chave gasta-se mesmo quando o conversor está ocupado. Cada abertura fica no `audit_log` com o teu código, antes de haver endereço.

Também se faz na página dos gestores, onde estiver ligada, com o perfil `documentos` ([`../gestao.md`](../gestao.md) §4.1): uma assinatura abre os documentos de um caso, e as respostas
são as do §2. As aprovações dos dois lados somam-se, e a mesma pessoa conta uma vez.

O que se vê é uma imagem feita por nós, e não o ficheiro do dono. **Não guardes nem fotografes o ecrã.** Fecha a página no fim.

## 2. Decidir

| A situação | O comando |
|---|---|
| Os quatro documentos são da mesma empresa e pessoa, e a categoria cabe nas regras | `aprovar-caso <id>` |
| Falta um documento, ou não se lê | `pedir-documento <id> <nif, alvara, bi ou banco>` |
| São falsos, de outra pessoa, ou a KAMBÁ não aceita a categoria | `recusar-caso <id>` |

O motivo leva 5 a 100 letras, sem telefone nem IBAN. **O dono não o lê**: lê um de quatro textos fixos. Se és parte no caso (a loja é tua, ou de alguém
próximo), não o decidas; **a consola não o confere**.

`registo_incompleto` quer dizer que falta um dos quatro documentos: pede-o, ou recusa. Um que a máquina não leu conta, porque quem o vê és tu. `falta outra pessoa` quer dizer que o caso é de risco alto e
espera por uma segunda chave; se o dono mandar outro documento pelo meio, a contagem recomeça. Uma recusa tem um recurso, e quem a deu não o decide.

**Aprovar não chega para abrir a loja.** Antes de ela abrir, o número do dono tem de estar na lista de contactos da KAMBÁ, confirmado por uma chamada ([`convidar-uma-loja.md`](convidar-uma-loja.md) §4), mesmo que o registo se tenha aprovado sozinho.

O que olhar em cada razão:

| A razão | O que comparar |
|---|---|
| `nif_divergente` | o NIF do documento e o que o dono escreveu no registo |
| `alvara_expirado` | a data de validade |
| `imagem_reutilizada` | a mesma fotografia apareceu noutro registo, que não é um cancelado ou abandonado do mesmo dono. Dois BI parecidos também a dão |
| `software_de_edicao` | o ficheiro passou por um editor de imagens |
| `iban_invalido`, `nome_titular_divergente` | a conta e o titular |
| `actividade_incoerente` | a actividade do alvará e a categoria da loja |
| `confianca_baixa` | leu-se mal, ou o papel não tem as etiquetas que conhecemos. Costuma ser a fotografia, e não o dono |
| `ilegivel` | três ficheiros do mesmo documento não se leram (KAM-692). **Nenhum dado dele foi conferido**: compara tu o NIF, o nome e a validade com o resto. Se também não o lês, `pedir-documento` |
| `fonte_…` | a resposta da entidade oficial (KAM-696). Nenhuma está ligada, e por isso ainda não aparece |

**Confirma o NIF com a AGT antes de aprovar** (*proposta*, KAM-696). Abre a [consulta de NIF do Portal do Contribuinte](https://portaldocontribuinte.minfin.gov.ao/consultar-nif-do-contribuinte), escreve à mão o NIF
que está no documento e compara o nome e o estado. Escreve no motivo só o resultado, por exemplo «NIF visto na AGT: activo, nome igual», sem o número. Com outro nome, ou sem registo, não aproves. **Com o NIF suspenso, não
aproves sem perguntar ao fundador**: a regra está por decidir. Se o portal não responder, tenta mais tarde. Uma consulta por caso, feita por uma pessoa: nenhum programa nosso lê aquela página.

## 3. O que acontece a seguir

Em cerca de três minutos o `onboarding-lote` aplica a decisão, a página do dono muda e sai um SMS. Aprovado, o registo segue para os contratos, e a loja
só nasce depois de o dono os aceitar. Se faltar só isso, o dono recebe um SMS a dizê-lo.

O dono volta quando quiser em `/entrar/voltar`, com o NIF e um código por SMS: lê em que ponto está o pedido, e um recusado lê o motivo e pode recorrer uma vez. **Um registo parado à espera do dono
abandona-se aos 30 dias** (*proposta*), e 30 dias depois apagam-se os documentos dele. Os de um registo cancelado também.

**Com a `KAMBA_ABANDONO_DOS_REGISTOS` ligada são 14 dias** (*proposta*, KAM-537), em qualquer passo que espere pelo dono, também depois de aprovado, enquanto a loja não tiver um número ligado. Ao dia 11 sai
um SMS, e só fecha três dias depois de ele ter saído: com os SMS parados ninguém fecha. O que já se tinha criado para a loja apaga-se sozinho. Quem espera por nós, pela Meta ou por um
documento que ainda não se avaliou não fecha, e o dono que entra com o código recomeça a conta. A regra dos 30 dias deixa de correr. **Antes de a ligar em produção**: cada aviso é um SMS pago, e ligar o número tem de já ser possível a qualquer loja (KAM-102), senão fecha-se quem não
podia avançar. Um registo que não consegue fechar diz `registos_abandonar_falhou` no registo do `onboarding-lote`, e ao fim de um dia toca o `registo_limpeza_parada`.

**O SMS só chega aos números autorizados em `staging`.** Sem fornecedor de SMS, o dono só lê a resposta no navegador em que ainda tem a sessão, porque o código para
voltar também vai por SMS. O que ficou por mandar toca o `registo_aviso_por_dar`, e sai quando o SMS voltar; o que um aviso mais novo já desmente não sai.

**Um registo que mudou de telefone não volta sozinho.** O código vai sempre para o número do registo: confirma quem é antes de fazeres seja o que for.

## 4. Quando o alerta toca

| O alerta | O que é |
|---|---|
| `registo_por_decidir_parado` | um caso espera há mais de um dia de relógio, e por isso toca ao sábado (§2). Se a lista estiver vazia, os quatro documentos entraram e a avaliação falha: o registo do `onboarding-lote` diz `documentos_avaliar_falhou` |
| `registo_aviso_por_dar` | o SMS não sai: `documentos_avisar_falhou` no `onboarding-lote`, e a razão no `onboarding-web` |
| `registo_limpeza_parada` | há documentos de um registo morto que já passaram o prazo há mais de um dia. O registo do `onboarding-lote` diz `documentos_purgar_falhou`. Costuma ser o armazenamento em baixo; a volta seguinte repete |
| `antivirus_sem_resposta` | o `antivirus` está em baixo e nenhum documento entra. Depois de reiniciar demora cerca de 15 s a responder, também com o volume vazio: começa pelas assinaturas que a imagem traz |
| `antivirus_assinaturas_antigas` | as novas não chegam. O registo do `antivirus` diz porquê, e a saída é o `database.clamav.net` no `proxy-saida`. Os documentos continuam a entrar |
| `registos_por_medir` | o `onboarding-lote` está em baixo, ou não lê a base. Se o registo dele disser `documentos_por_configurar`, falta a variável que ele nomeia e o dono lê que tente mais tarde |

**Um dono diz que a página lhe pede para tentar mais tarde.** O ficheiro não entrou por nossa causa. O registo do `onboarding-lote` diz `documento_por_receber` com o que falhou, `AntivirusIndisponivelError`,
`ConversorIndisponivelError` ou `ArmazenamentoIndisponivelError`, e em `latency_ms` quanto se esperou: muitos segundos são um serviço lento, poucos milésimos um que não está lá.

## 5. Quem pode decidir

Cada pessoa tem a sua chave. Em `staging`, a linha da lista é `documentos:<código da pessoa> <tipo> <chave pública>`
([`../../infra/k3s/instalacao/README.md`](../../infra/k3s/instalacao/README.md)). Num servidor de produção o perfil é `documentos`, na
`chaves_ssh_de_breakglass`. Quem também decide pagamentos precisa de **duas chaves**, uma em cada linha: nenhuma das duas serve a outra.
Na página dos gestores é uma só chave, com o perfil `pagamentos+documentos`, e pô-la na lista pede a ordem do fundador.
**Sem uma chave instalada ninguém decide.**

## 6. Parar tudo

Desliga a `KAMBA_DOCUMENTOS_DA_LOJA` nos dois serviços. O registo passa a dizer ao dono que a KAMBÁ o contacta, e o que já entrou fica guardado. **Com ela
desligada a limpeza também pára**: os documentos de casos mortos não se apagam até voltar.

## 7. Medir em `staging`

De dentro de `tools/`, sem outra medição a correr:

```bash
python -m k3s_staging --root .. registo-da-loja --ambiente staging --ssh <destino> --chave <chave>
python -m k3s_staging --root .. registo-da-loja --ambiente staging --ssh <destino> --chave <chave> --com-pessoa
```

**Antes:** os contratos instalados e os quatro textos em vigor ([`publicar-contratos.md`](publicar-contratos.md)). Sem eles o comando pára antes de criar registos. O segundo pede também **duas** chaves de
`documentos` instaladas, e mostra os cinco comandos a correr na consola, um de cada vez, com 25 minutos para cada (*proposta*). Basta correr um dos dois.

| O registo fictício | O que se mede | Avisos |
|---|---|---|
| certo | aprova-se sozinho, uma vez | `falta_aceitar`, `aprovado`, `ligar_numero`, `cancelado` |
| duvidoso | vai a uma pessoa pelo NIF; com `--com-pessoa`, ela pede outro cartão e duas aprovam | com pessoa, `pedir_info` e `falta_aceitar` |
| ilegível | o antivírus verdadeiro recusa o EICAR, e uma folha em branco pede-se outra vez | `abandonado` |
| recusado | a categoria recusa-se sozinha e o dono recorre; com `--com-pessoa`, a recusa mantém-se | `rejeitado`; com pessoa, `recurso_decidido` |

**Nenhum SMS é pago**: os telefones são inventados, e o comando pára se um deles estiver na lista autorizada. A saída marca com `fase_escrita_a_mao` as fases que o comando escreve, e diz no fim o que ficou por medir.

**A limpeza é do comando.** Fecha os quatro registos e espera que a loja aprovada se desfaça. Ficam na base, com o nome `Medicao KAM-531 …`, porque um aceite e uma decisão não se apagam; os documentos apagam-se
sozinhos no fim do prazo de guarda. Se morrer a meio, corre-o outra vez: começa por fechar o que ficou.
