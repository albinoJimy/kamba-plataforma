# Runbook — um cliente pediu uma pessoa, e a loja não tem o atendimento configurado

**Esboço** (KAM-447). Os estados abaixo saem dos testes; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Um cliente carregou em «Falar com a loja», ou o assistente pediu uma pessoa, e à loja falta a conta no Chatwoot ou um dos três segredos dela. Ninguém recebe o pedido até alguém os pôr |
| Severidade | P2 (*proposta*) |
| Quem age | Quem opera a plataforma. O dono já foi avisado, e só pode falar connosco. Numa loja só com Serviços não foi: ninguém lê o evento por essa vertical |
| Prazo | 23 h a contar do pedido: depois disso a passagem fecha-se, e o cliente recebe as alternativas |
| Alertas que apontam para aqui | `atendimento_por_configurar` (P2): houve uma tentativa falhada por isto nos últimos 15 minutos (*proposta*) |
| Estado | **Esboço** |

## 1. O que o cliente e o dono já sabem

O cliente leu que não o conseguimos passar a um colega, e que não sabemos quando será possível. Se escrever, o assistente volta a responder-lhe, e a passagem
cancela-se; se ainda não aceitou o tratamento, tem de tocar em «Continuar». O dono recebeu um aviso no WhatsApp; se a janela de 24 h dele está fechada, o aviso espera na página «Avisos» do painel.

## 2. Ver que loja é, e o que lhe falta

O `tenant_id` lê-se no registo do anfitrião do HND, na linha `handoff_por_configurar`. O que falta vê-se em dois sítios:

| O que falta | Onde se vê |
|---|---|
| a conta | não há linha da loja em `platform.handoff_accounts` |
| um segredo | falta `chatwoot_bot_token/<tenant>`, `chatwoot_user_token/<tenant>` ou `chatwoot_bot_secret/<tenant>` no cofre do serviço |

Se os três segredos lá estão e o alerta continua, o processo leu o cofre antes de eles chegarem: em `staging` vêm de variáveis de ambiente, e o anfitrião do
HND tem de reiniciar para os ver.

## 3. Configurar

Em `staging`, `python -m k3s_staging atendimento` cria a conta e os segredos. Em produção é o comando `ligar`
([`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md) §2, KAM-448), e o anfitrião do HND vê-os no minuto seguinte, sem reiniciar.

**Não reabras a passagem à mão.** A fila volta a tentar de cinco em cinco minutos, abre-a uma só vez, e avisa o cliente de que um colega lhe responde.

## 4. Confirmar

| O que se vê em `platform.handoffs` | O que é |
|---|---|
| `degraded`, com `external_id` | abriu-se, e o colega já a tem no Chatwoot |
| `degraded`, sem `external_id` | ainda espera pela configuração |
| `cancelled` | o cliente voltou ao assistente, ou o provedor recusou-a |
| `timeout` | passaram as 23 h |

O alerta cala-se quinze minutos depois da última tentativa falhada.
