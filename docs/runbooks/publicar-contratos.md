# Runbook — publicar os textos dos contratos

**Esboço** (KAM-546). Os comandos correm nos testes contra um PostgreSQL real; o procedimento **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Há um texto novo de um dos quatro contratos, com o parecer, e é preciso que passe a valer |
| Severidade | Nenhuma: é trabalho planeado. Sem os quatro textos publicados, nenhuma loja nova se activa |
| Quem age | Uma pessoa com uma chave de pagamentos. **Em produção, a decisão é do fundador, com o parecer** *(a confirmar por parecer)* |
| Alertas que apontam para aqui | Nenhum. Chega-se aqui pelo [`activacao-parada.md`](activacao-parada.md) (`gate_dpa`) |
| Estado | **Esboço** |

## 1. Antes: o texto entra no repositório

1. O texto vai para `gov/contratos/`, e uma entrada nova para `gov/contratos/versoes.json`, com a versão e o `sha256`. Um texto novo leva sempre um número novo.
2. A lista de subprocessadores não se escreve à mão: gera-se do inventário.
3. Um texto a sério tem a versão `1.0.0` ou maior e não diz «a confirmar por parecer». Os outros são de ensaio, e em produção não se publicam.
4. O PR entra, e a versão instala-se. Ao arrancar, o `onboarding-lote` confere cada texto com o manifesto e deixa-o na base **por publicar**. O registo dele diz `contratos_propostos`.
5. **O `privacidade` é também a página pública** `/privacidade` de produção (KAM-593). No mesmo PR, uma entrada em `gov/contratos/pagina-publica.json` com a versão, a data em que passa a valer, quem a aprovou (o papel, e não o nome) e a referência do parecer; depois `make pagina-publica`. Sem ela a CI falha. **Instala-se no dia dessa data, e publica-se logo a seguir com `ja` (§2):** a página muda quando se instala, e a base quando se publica. Um rascunho mais novo leva um ficheiro próprio em `gov/contratos/`, para não apagar o texto em vigor.

## 2. Publicar

```bash
ssh -t breakglass@<servidor> '2026-12-28T18:00:00+01:00 publicar os contratos'
```

```text
pagamentos> contratos
pagamentos> ver-contrato tos
pagamentos> publicar-contrato tos 1.0.0 2027-01-15
```

- `contratos` diz o que está por publicar, o resumo de cada texto, a última versão publicada, e quantas lojas e registos voltam a ter de o aceitar.
- `ver-contrato` mostra o texto inteiro. **Sem o ver nesta sessão, não se publica.** Compara o `sha256` com o de `gov/contratos/versoes.json` do *commit* instalado: é a prova de que o texto é o que o parecer viu.
- `publicar-contrato` leva a versão que leste e a data: `ja`, ou um dia, que começa às 00:00 de Luanda. Pede a referência do parecer; em `staging`, a razão.

**Não se desfaz.** Uma versão publicada não se muda nem se apaga, nem a que ainda não começou a valer: só se substitui por outra, que tem de começar **depois** dela. Confirma o ano antes de carregar.
Por isso não se marca para mais de 90 dias (*proposta*).

## 3. O que muda para as lojas

| Quem | O que acontece |
|---|---|
| Uma loja que já vende | Continua a vender. O painel mostra que há um texto novo por aceitar, se a página dos contratos estiver ligada |
| Uma loja nova | Só se activa depois de aceitar a versão que vale nesse momento |
| Um registo a meio | Volta a aceitar o texto que mudou |

Nenhum dono é avisado por mensagem: é o critério 6 do KAM-090, por fazer.

## 4. Quando recusa

| O que diz | O que fazer |
|---|---|
| «ainda não deixou aqui este texto» | O registo do `onboarding-lote` diz `contratos_por_propor`. `error_code` `Error` é um texto que falta ou não bate com o manifesto: corrige-se com um PR. Outro erro é a base, e ele volta a tentar sozinho |
| «instalou-se outro texto depois de o ver» | `ver-contrato` outra vez |
| «já está publicada com outro texto» | Alguém mudou o texto sem mudar a versão. PR com um número novo |
| «já está publicada uma versão mais nova» | A versão instalada é mais velha do que a base. Quase sempre é uma reversão, e não há nada a fazer |
| «é um texto de ensaio» | Falta o parecer. Não se contorna |

## 5. O que fica por cobrir

- Ninguém compara a página pública com a base: a CI compara-a com o repositório. Depois de publicar, abre `/privacidade` e confere a versão com a do painel.
- `prod repor` devolve a página da versão anterior, e a publicação na base não se desfaz. Se a reposição atravessar um texto novo, corrige-se com uma instalação nova, no próprio dia.
- A base não confere o parecer: guarda a referência que escreveste, o teu nome e a hora.
- Quem publica em produção decide o que os donos aceitam. Basta uma pessoa, e pedir duas é decisão do fundador.
