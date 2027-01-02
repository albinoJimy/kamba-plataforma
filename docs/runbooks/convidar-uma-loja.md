# Runbook: convidar um comerciante a registar a loja

**Esboço** (KAM-649). O comando corre nos testes, e a página do registo aceita a ligação que ele dá; **não foi visto em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Um comerciante vai abrir uma loja, e a página do registo (`/entrar`) só abre com um convite |
| Severidade | Nenhuma. Sem isto, não se regista ninguém |
| Quem age | **Uma pessoa** da KAMBÁ, com a chave dela da consola de pagamentos ou de documentos |
| Alertas que apontam para aqui | Nenhum |
| Estado | **Esboço**. Os 7 dias e o máximo de 30 são *proposta* |

> **O convite só abre o formulário.** Quem se regista prova o telefone por SMS, entrega os documentos e passa pela avaliação. Convidar não aprova nada.

## 1. Emitir

```bash
ssh -t breakglass@<servidor> '2027-01-04T18:00:00+01:00 documentos: convidar um comerciante'
```

```text
documentos> convidar
documentos> convidar contabilista 15
```

1. `convidar` dá uma ligação de 7 dias. Pode dizer-se de onde vem, `convite`, `contabilista` ou `anuncio`, e os dias, de 1 a 30.
2. A consola mostra a ligação e até quando vale, em hora de Luanda. **Mostra-a uma vez e não a guarda.** Se a perderes, emite outra.
3. Manda-a ao comerciante pelo contacto que já tens dele. Não a ponhas num grupo nem numa página.

Não escrevas o nome, o telefone nem o NIF do comerciante na razão da sessão. Não é preciso, e o que se escreve na linha do `ssh` pode ficar nos registos do servidor.

## 2. O que convém saber

- **Quem tiver a ligação pode usá-la, e mais do que uma vez**, até ao fim do prazo. Não fica presa a uma pessoa.
- **Não se anula uma só.** Se uma foi parar a mãos erradas, deixa-se acabar o prazo. Só trocar a chave as anula a todas, e a troca normal espera 30 dias: [`RB-K07`](RB-K07-rotacao-de-segredos.md) §3.11.
- Por isso o prazo é curto por omissão. Pede mais dias só quando houver razão.

## 3. Quem emitiu

Cada convite deixa uma linha no `audit_log` **antes** de a ligação aparecer. Diz a origem, até quando vale e quem o pediu, e não diz a ligação nem o comerciante:

```text
breakglass.action   prod/<servidor>/convite/contabilista/ate/2027-01-19T17:05:00Z/por/ana
```

Se a linha não se escrever, não há convite. Uma linha pode não ter convite, se a consola falhou a seguir; o contrário não acontece.

## 4. Guardar o número do dono

A KAMBÁ tem de conseguir ligar ao dono numa hora, se a conta da loja mudar sem prova de ter sido ele ([`caso-por-ver.md`](caso-por-ver.md) §2). O sistema guarda o número do registo cifrado e **não o mostra a ninguém**. Por isso há uma **lista de contactos da KAMBÁ**, fora do sistema (*proposta*, KAM-688):

1. **Escreve-o uma pessoa com chave de pagamentos**, antes de a loja abrir: o nome da loja, o nome do dono e o número que ele diz ter usado no registo. Quem convidou e não tem essa chave passa-lho em pessoa ou por chamada. Mais nada se escreve: nem NIF, nem IBAN, nem documentos.
2. **Essa pessoa liga para o número** e fala com o dono. Sem a chamada, a loja não abre. A chamada prova que ele atende ali, e não que é o número do registo: isso o sistema não o mostra.
3. **Guarda-se onde só entra quem tem chave de pagamentos**, e onde se consiga abrir a meio da noite. Não no repositório, num grupo de WhatsApp ou no correio.
4. **Só se muda em pessoa ou por videochamada com o bilhete**, como no [`dono-sem-telemovel.md`](dono-sem-telemovel.md) §1. Nem uma mensagem nem uma chamada do número antigo chegam: quem roubou o telemóvel também o atende. Diz ao dono, quando a loja abre, que avise a KAMBÁ se mudar de número no painel: o sistema não nos avisa.
5. Quando a loja sai, apaga-se a linha.

**Atender não prova que é o dono.** Numa conta que mudou, o que conta é ele dizer, sem ajuda, os números certos.

A lista tem dados pessoais: o que se diz ao dono sobre ela está a confirmar por parecer.

## 5. Quando corre mal

| O que se vê | O que fazer |
|---|---|
| «nao conheco este comando» | A consola do servidor é de uma versão anterior. Actualizá-la é ordem do fundador: em produção, [`instalar-producao.md`](instalar-producao.md) §8; em `staging`, o `acesso-de-excepcao.sh` do [README](../../infra/k3s/instalacao/README.md) |
| «nao ha convite: nao li do cluster…» | Repete uma vez: o cluster pode não ter respondido. Se continuar, falta no servidor a chave `segredo_onboarding_assinatura` ou o endereço do registo (`ONBOARDING_ORIGEM`), ou um dos dois está mal escrito. Diz-se só a classe do erro, para a chave nunca aparecer |
| O comerciante lê que a ligação já não serve | Passou do prazo, foi cortada ao copiar, ou a chave mudou. Emite outra |
| O comerciante já confirmou o telefone e perdeu a ligação | Não precisa de convite: volta em `/entrar/voltar` com o NIF, e o código vai por SMS para o telefone com que se registou |
| Perdeu-a antes de confirmar o telefone, mesmo com o formulário enviado | Emite outra. Em `/entrar/voltar` ficava à espera de um SMS que não sai |
| Enganou-se no telefone e o código não chega | Corrige o número no formulário e carrega em «Continuar»: o código vai para o novo (KAM-662). Se já fechou a página, emite outra ligação e ele preenche outra vez |
| O número está certo e o código não chega, ou diz sempre que não está certo | Pode haver outro registo com este NIF e um telefone já confirmado: o código vai para esse. Pergunta-lhe se alguém da empresa já começou o registo. Se ninguém começou, é um NIF usado por outra pessoa: passa o caso a quem trata do código, sem dizer ao comerciante de quem é o telefone |
