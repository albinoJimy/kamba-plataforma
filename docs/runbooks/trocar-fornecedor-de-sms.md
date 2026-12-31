# Runbook — trocar de fornecedor de SMS

**Esboço** (KAM-609). O envio por outro fornecedor está ensaiado contra um servidor inventado; a troca **não foi feita em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Deixa-se a Kassala por outro fornecedor, ou volta-se a ela |
| Quem age | O fundador contrata e guarda a chave; quem instala faz o resto |
| Alertas que apontam para aqui | Nenhum. Com o envio a falhar, começa-se pelo [`alertas-por-sms.md`](alertas-por-sms.md) |
| Hoje | A **Kassala** (`kassala`), só em `staging`. Em produção o envio está desligado |

## 1. O fornecedor serve?

Serve sem mexer em código se receber **um `POST` por SMS**, em JSON ou em formulário, por `https` na porta 443, com uma chave
fixa no corpo ou num cabeçalho, e disser na resposta se aceitou. Com SMPP, pedidos assinados, um *token* que se pede primeiro ou só `GET`,
pede código, uma vez.

Perguntar-lhe antes de assinar: se tem ambiente de teste, que remetente aparece em cada rede, onde guarda os números, que
respostas querem dizer «não mandei», e se algum 4xx pode vir de um SMS que saiu (o 408 e o 409 já contam como incertos).

## 2. O que se muda

| O quê | Onde |
|---|---|
| Como se fala com ele | uma entrada em `packages/core-ts/src/sms/fornecedores.json` |
| Qual manda | `KAMBA_SMS_PROVIDER`, no `x-sms` do `infra/compose/docker-compose.staging.yml`; depois `python -m k3s_staging --root .. gerar`, na pasta `tools` |
| Para onde se pode sair | o `fqdn` em `services/onboarding-web/egress.yaml`, `infra/egress/onboarding-lote.yaml`, `infra/egress/alertas-sms.yaml` e `infra/k3s/staging/saidas.yaml`, **antes** do `gerar`; e a lista esperada do `tools/k3s_staging/tests/test_lint.py` |
| A chave | no Doppler, `KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL`, escrita `<fornecedor>::<chave>` |
| Quem trata os números | `gov/subprocessadores.yaml` e `docs/tecnica/08` §8.3.2 (a confirmar por parecer) |

O ensaio da loja nova (`db/tests_integracao/`) simula só a Kassala: enquanto não simular o novo, falha a seguir à mudança do `x-sms`. É código de ensaio, e muda com o fornecedor.

Esquecida uma saída, ou com nomes diferentes nos três serviços, falha o ensaio `tools/compose_prod/tests/test_fornecedor_de_sms.py`.

### A entrada

```json
"fornecedor-novo": {
  "url": "https://api.exemplo/v1/sms",
  "formato": "json",
  "cabecalhos": { "Authorization": "Bearer {chave}" },
  "corpo": { "from": "KAMBA", "to": "{e164}", "text": "{texto}" },
  "resposta": {
    "aceite_http": [200, 202],
    "campo": "messages.0.status",
    "aceite": ["queued", "sent"],
    "recusado": ["rejected"],
    "chave_recusada_http": [401]
  },
  "remetente": "KAMBA",
  "remetente_por_rede": {},
  "chave_sem_nome": false
}
```

- **Marcas:** `{chave}`, `{texto}`, e o número como `{nacional}` (os nove algarismos), `{internacional}` (244 e os nove) ou `{e164}` (+244 e os nove).
- **`formato`:** `json` ou `formulario`.
- **`resposta.recusado`:** só o que quer dizer, sem dúvida, que o SMS **não saiu**. O resto fica incerto, e só os alertas graves o repetem. Pôr aqui
  um valor a mais pode mandar o mesmo SMS duas vezes. Também aceita `"negativo"`, para um número abaixo de zero.
- **`remetente`:** o que o telefone mostra. É o que as páginas do código dizem ao dono.
- Uma entrada mal escrita não arranca em produção, e em `staging` fica no fornecedor falso. O ensaio di-lo antes, com o nome do campo.

## 3. A ordem

1. **A chave primeiro.** No Doppler, a nova, com o nome à frente, em minúsculas e com **dois** `:` seguidos: com um só, a chave conta como sendo da Kassala e vai no pedido a ela. Depois `trocar --doppler`, com `preparar` e `promover`
   ([RB-K07](RB-K07-rotacao-de-segredos.md) §3.0). Ficam lá as duas, e a Kassala continua a mandar com a dela. Isto só vale com o KAM-609 instalado: o código de antes mandava a chave nova à Kassala.
2. **Instalar** a versão com as mudanças do §2.
3. **Um SMS verdadeiro**, com a autorização do fundador: `avisos-por-sms --a-serio`. Vê-se no telefone que chegou, de quem, e se veio inteiro.
4. **Só então** revogar a chave antiga na Kassala, e depois `retirar --confirmado`.

**Voltar atrás**, até ao passo 4: fundir a reversão das mudanças do §2 e instalá-la. O servidor não aceita uma versão mais velha do que a que tem.
A chave antiga ainda lá está, e volta a ser usada sem se lhe mexer. Para desistir de vez: `voltar`, `abandonar --confirmado`, e repor a antiga no Doppler.

## 4. Em produção

Além do §2 e do §3, e só com a ordem do fundador: hoje só o `alertas-sms` recebe a `KAMBA_SMS_PROVIDER` e a declaração do fornecedor no
`infra/compose/docker-compose.prod.yml`; o `onboarding-web` e o `onboarding-lote` precisam das mesmas, e ligados sem elas não arrancam. `KAMBA_SMS_COUNTRY`, `KAMBA_SMS_APD_REF` e `KAMBA_SMS_SUBPROCESSADOR_ESTADO` são **de um fornecedor**.
**A autorização de um não vale para outro, e o código não o vê**: na troca, o estado volta a `pendente` até haver autorização para o novo (a confirmar por parecer).
A saída abre-se no `infra/egress/proxy-saida.yaml`, e tira-se a do antigo.

## 5. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | Criado pelo KAM-609 | Equipa KAMBÁ (redigido por agente) |
