# Runbook — ligar o atendimento de uma loja

**Esboço** (KAM-448). O comando corre nos testes contra um PostgreSQL real, com um Chatwoot e um Doppler a fingir. Contra os verdadeiros correu em `staging` a 2026-12-30, numa loja que já tinha conta; criar uma conta nova continua por ver.

| Campo | Valor |
|---|---|
| Cenário | Uma loja vai abrir em produção e precisa da conta no Chatwoot e dos três segredos com que uma pessoa responde ao cliente |
| Quem age | Quem opera os servidores. Os passos do §1 são do fundador |
| Quando | Antes de a loja abrir. Em `prod` a loja não se activa enquanto faltar alguma coisa |
| Alertas que apontam para aqui | Nenhum directamente. O [`atendimento-por-configurar.md`](atendimento-por-configurar.md) manda para o §2. O `onboarding-lote` regista `activacao_sem_go_live` com `atendimento_conta`, `atendimento_chatwoot_bot_token`, `atendimento_chatwoot_user_token`, `atendimento_chatwoot_bot_secret`, `atendimento_sem_token_de_leitura` ou `atendimento_ilegivel` |
| Estado | **Esboço** |

## 1. Uma vez por ambiente (fundador)

1. Criar no Doppler um projecto só para isto, `kamba-atendimento` (*proposta*), com as configurações `stg` e `prd`. Com outro nome, dá-se em `KAMBA_ATENDIMENTO_PROJECTO`.
2. Criar dois *tokens* limitados a essa configuração, um que escreve e um que só lê. Entram no cofre do ambiente:
   - `KAMBA_SECRET_DOPPLER_ATENDIMENTO_ESCRITA`, que só o `onboarding-lote` recebe;
   - `KAMBA_SECRET_DOPPLER_ATENDIMENTO_LEITURA`, que o `worker-canal-hnd`, o `agr` e o `onboarding-lote` recebem. A activação confere por este, porque é o que quem atende usa.
   **Nenhum dos dois se guarda dentro do `kamba-atendimento`.** Um *token* de leitura lê a configuração inteira: se o de escrita lá
   estivesse, quem só pode ler passava a poder escrever. O sítio deles é o projecto do ambiente.
3. Reiniciar os três. O `worker-canal-hnd` regista `atendimento_pelo_projecto`, e o `agr` `segredos_do_atendimento` com `atendimento_do_projecto_proprio`. Se qualquer deles registar `atendimento_ilegivel`, o *token* ou o projecto estão errados, ou o Doppler não responde; `atendimento_legivel` diz que voltou.

**Em produção, antes da primeira loja,** e outra vez se o *token* da plataforma mudar:

```bash
python -m release --root .. prod atendimento --kubeconfig <ficheiro> --contexto <nome>
```

Regista no Chatwoot o *token* com que o §2 cria as contas; sem isso o `ligar` acaba em `atendimento_falhou`. Fecha também a página em que um Chatwoot novo cria o primeiro
administrador, e que tapa a de entrada (KAM-590). Repetir não muda nada.

**Em `staging`, atenção à ordem.** Os segredos da loja de teste vivem no ambiente. Com o *token* de leitura, os dois processos deixam de os procurar lá, e a passagem a uma pessoa pára.
Põe-se primeiro só o de escrita, corre-se o `ligar` da loja de teste, que os copia do Chatwoot para o projecto, e só depois se põe o de leitura.
Para recuar, esvazia-se a chave no Secret e reiniciam-se os três.

**Os dois que atendem lêem o projecto de minuto a minuto.** Uma loja acabada de ligar chega-lhes no minuto seguinte. Com o Doppler em baixo servem o que têm durante 15 minutos; depois, um pedido para falar com uma pessoa fica por abrir e a fila repete-o.

## 2. Ligar uma loja

No contentor do `onboarding-lote`, que já tem as credenciais. Nenhum segredo se escreve no comando nem aparece no ecrã:

```bash
kubectl -n kamba-prod exec deploy/onboarding-lote -- /bin/sh /run/kamba/lancador.sh \
  node services/onboarding-web/src/atendimento.ts ligar --tenant <uuid da loja>
```

Cria no Chatwoot o que faltar, grava os três segredos e confere. Escreve uma linha de registo por facto, e acaba com `atendimento_completo` e código 0. Repetir é seguro: não cria outra conta, e só troca um segredo que já não seja o do Chatwoot.
Se parar a meio, corre-se outra vez.

**A conta fica em português e com o nome da loja** (KAM-647). Numa conta que nasceu antes, o mesmo comando acerta o nome, a língua e o nome da *inbox*, sem apagar nada; corre-se também quando a loja
muda de nome. O nome acaba em `kamba-<identificador>`: **não se tira à mão**, porque é por ele que o `prod dar-acesso` e o encerramento da loja acham a conta.

| `outcome` e `error_code` | O que é |
|---|---|
| `atendimento_recusado`, `loja_desconhecida` ou `loja_encerrada` | O identificador está errado, ou a loja já saiu. Nada se criou |
| `atendimento_recusado`, `outra_corrida` | Alguém está a ligar ou a retirar a mesma loja. Espera-se e repete-se |
| `atendimento_recusado`, `sem_token_de_escrita` | Falta o §1 |
| `atendimento_recusado`, `argumentos` | O comando está mal escrito. Não se repete o que se escreveu |
| `atendimento_falhou`, `ContaIncoerenteError` | A conta registada na base não é a que o Chatwoot tem, ou há lá duas com o nome da loja. Nada se gravou. Vê-se no Chatwoot antes de repetir |
| `atendimento_falhou`, `CofreInacessivelError` | O Doppler não respondeu ou recusou o *token* |

## 3. Conferir

O mesmo comando com `verificar --tenant <uuid>`, ou só `verificar` para todas as lojas por encerrar. Diz `atendimento_completo`, ou uma linha `atendimento_em_falta` por cada nome que falta, nunca o valor, e sai com 1.
Diz que existe, e não que o Chatwoot o aceita: para isso corre-se o `ligar`, que compara os dois.

## 4. Retirar

Uma loja que se encerra não precisa disto: a purga apaga a conta e os três segredos na mesma unidade (`chatwoot.conta`), e só a dá por feita com os dois apagados. O `retirar --tenant <uuid>`
serve para uma loja que não chegou a abrir, ou para trocar segredos: apaga os três dela e só os dela, e a conta fica. Só aceita uma loja em `onboarding` ou `encerrado`: uma suspensa volta a abrir sem passar pelo gate. O `ligar` repõe-nos.
**Não revoga nada no Chatwoot:** um segredo que alguém tenha visto continua a valer lá, até se trocar no Chatwoot.

## 5. Dar e tirar o acesso a quem atende

A conta de uma loja nasce sem nenhuma pessoa. Em produção, a partir de `tools/`:

```bash
python -m release --root .. prod dar-acesso --kubeconfig <ficheiro> --contexto <nome> \
  --tenant <uuid da loja> --nome "<nome>" --email <email>
```

Escreve um endereço para a pessoa escolher a palavra-passe. Serve uma vez e dura 6 horas. **Quem o tiver entra por ela**: manda-se só à própria, e não se guarda.
Se se perder, se passar o prazo ou se ela esquecer a palavra-passe, repete-se o comando: dá outro e mata o anterior. O Chatwoot não envia emails.

- **Quem já atende noutra loja não recebe endereço**: entra com a palavra-passe que tem. Se a esqueceu, `--abre-todas-as-lojas` dá um, que abre todas as lojas dela.
- A pessoa entra em `<endereço do painel>/app/login`, vê só esta loja e não é administradora dela.
- Quem sai da loja perde o acesso com `prod tirar-acesso`, com o `--tenant` e o `--email`. A sessão que tenha aberta acaba. Um email enganado recusa.
- `prod acessos --tenant <uuid>` diz quem atende a loja.
- Um separador que a pessoa tenha aberto pode continuar ligado até o fechar (NÃO VERIFICADO). Se houver razão para o cortar já, reinicia-se o `deployment/chatwoot`.
- Quem sai de uma loja, continua noutra e volta à primeira pode ficar sem ver as conversas, se voltar logo: repete-se o `dar-acesso`.
- **Antes de encerrar uma loja, tira-se o acesso a cada pessoa que o `acessos` disser.** A purga apaga a conta e não as pessoas: o nome e o email ficavam no Chatwoot.
- «a loja nao tem conta» quer dizer que falta o §2.

## 6. O que não está visto

- A escrita no Doppler, com uma conta que já existia: **CONFIRMADO** em `staging`, a 2026-12-30 (`docs/evidencia/KAM-448.md` §4).
- Criar uma conta nova e retomar uma que ficou a meio: **CONFIRMADO** contra um Chatwoot v4.18.0 à parte (`docs/evidencia/KAM-530.md` §6). A conta nova também em `staging`; a retoma lá não se mediu.
- Ligar uma loja nova **depois** de apagar outra: a lista de contas do Chatwoot fica partida para sempre (**CONFIRMADO**), e a ligação já não depende dela, o que se viu também em `staging`.
- A memória do comando ao lado do processo, no limite do contentor (192 MiB em produção). Mede-se em `staging`, com a loja de teste.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | Esboço (KAM-448) | Equipa KAMBÁ (redigido por agente) |
| 0.2 | 2026-12-29 | Preparar o Chatwoot de produção, e dar e tirar o acesso a uma pessoa (KAM-590) | Equipa KAMBÁ (redigido por agente) |
| 0.3 | 2026-12-30 | O que se viu em `staging`, e onde não se guardam os dois *tokens* (KAM-448) | Equipa KAMBÁ (redigido por agente) |
| 0.4 | 2026-12-30 | Uma conta apagada parte a lista de contas do Chatwoot, e a ligação deixou de depender dela (KAM-530) | Equipa KAMBÁ (redigido por agente) |
| 0.5 | 2026-12-31 | Uma loja nova nasceu em `staging` depois de outra se desfazer (KAM-530) | Equipa KAMBÁ (redigido por agente) |
| 0.6 | 2027-01-01 | A conta em português e com o nome da loja, e como se acerta uma que já existe (KAM-647) | Equipa KAMBÁ (redigido por agente) |
