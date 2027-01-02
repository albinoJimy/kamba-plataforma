# Runbook: ligar uma pessoa à rede privada e à página dos gestores

**Esboço** (KAM-653). Correu inteiro num servidor descartável, e **não foi visto em `staging`** nem por uma pessoa da equipa.

| Campo | Valor |
|---|---|
| Cenário | Uma pessoa da KAMBÁ precisa de chegar à página dos gestores, ou à consola, sem que nada disso esteja na Internet |
| Severidade | Nenhuma. Tirar um aparelho perdido é urgente: §4 |
| Quem age | **A pessoa**, no computador dela (§2), e **quem administra o servidor** (§1, §3 e §4) |
| Alertas que apontam para aqui | Nenhum |
| Estado | **Esboço**. Os nomes dos botões do WireGuard são NÃO VERIFICADO: acertam-se com a primeira pessoa. Em produção, ligar a rede ou a página é ordem do fundador |

> **São duas portas, e cada uma tem a sua chave.** A rede privada deixa o computador chegar ao servidor. A página pergunta depois quem é a pessoa.
> Uma sem a outra não abre nada.

## 1. Preparar o servidor, uma vez

1. No DNS, o nome da página leva **dois registos `A`**: o endereço público do servidor e `10.90.0.1`. Sem `AAAA`. O nome fica para sempre: as chaves
   das pessoas ficam presas a ele, e mudá-lo obriga a inscrevê-las outra vez. Aparece também na lista pública de certificados, e por isso não diz nada que não se queira público.
2. Instalar o `wireguard-tools` no servidor. Se o fornecedor tiver uma *firewall* à parte, abrir nela a porta UDP do passo 3.
3. No `no.env`, `KAMBA_PORTA_DAS_PESSOAS` (por exemplo `51830`, *proposta*) e `KAMBA_DOMINIO_DA_GESTAO`. Correr o `instalar.sh`, que abre a porta e pede o certificado.
4. Se o segundo comando do passo 5 disser que falta uma das senhas da página, em `staging` corre-se o `python -m k3s_staging segredos`, que pede a frase do
   fundador, e instala-se a versão outra vez. Em produção a página ainda não vai na versão.
5. Correr os dois comandos do §3, por esta ordem: o da rede com o primeiro aparelho, e o da página com a lista **vazia**. Sem o segundo a página está
   desligada, e a pessoa pára no passo 7 do §2.

## 2. A pessoa, no computador dela

Um passo de cada vez. O que se copia nunca é secreto, **salvo a linha que começa por `PrivateKey`: essa nunca sai do computador.**

1. Abre **wireguard.com/install** e instala o programa para o teu computador.
2. Abre o WireGuard. Escolhe **Adicionar túnel vazio** (no Windows, na seta ao lado de «Adicionar túnel»; no Mac, no sinal `+`).
3. Dá-lhe o nome `kamba`. Aparece uma linha **Chave pública** (ou *Public key*). Copia-a e manda-a a quem administra o servidor. Não mandes mais nada desse ecrã.
4. Recebes um bloco que começa por `Address`. Cola-o **por baixo** da linha `PrivateKey`, e guarda.
5. Carrega em **Activar**. Fica verde.
6. Abre no navegador o endereço que te deram. Acaba em `:8443`. Lês «Não pode entrar»: é o que se espera, porque a tua chave ainda não está na lista.
7. Na mesma página, acrescenta `/inscrever` ao endereço, escreve o teu código e escolhe o que vais decidir. O computador pede o PIN ou a impressão digital.
8. Copia a linha que a página te dá e manda-a a quem administra o servidor. Quando te disserem que já está, abre o endereço e entra com a chave.

Se no passo 7 a página disser que a chave se copia, para aí e avisa: esse computador precisa de outra chave.

Desliga o túnel quando acabares. Nada do resto da tua Internet passa por ele.

## 3. Quem administra o servidor

Os dois comandos correm no servidor, como `root`, na pasta `infra/k3s/instalacao` da versão instalada. As duas listas ficam **fora do repositório**. Corre-se sempre com a lista inteira: quem falta nela sai.

```bash
# uma linha por aparelho: <pessoa> <aparelho> <pagina|consola> <numero de 2 a 254> <chave publica>
bash rede-das-pessoas.sh --ambiente staging --config no.env --aparelhos aparelhos.txt
# uma linha por chave, tal e qual a que a pagina deu; vazia, a pagina abre e ninguem entra
bash pagina-dos-gestores.sh --ambiente staging --config no.env --pessoas pessoas.txt
```

- `pagina` dá a página e mais nada. `consola` dá também o SSH, e só se usa para quem já tem chave da consola, que passa a entrar por `breakglass@10.90.0.1`.
- O primeiro comando escreve o bloco do §2.4 para cada aparelho. Cada computador leva um número só dele, que não se reutiliza para outra pessoa.
- **Confirma por voz ou em pessoa que a chave é de quem diz ser.** Quem troca a linha a meio do caminho entra no lugar dela.
- **Uma pessoa que vê documentos e também decide pagamentos** leva o perfil `pagamentos+documentos` numa só linha. A página não o oferece: troca-se à mão o
  perfil na linha que ela deu, e o comando pede `--ordem` também em `staging`. Duas linhas da mesma pessoa com perfis diferentes recusam a lista inteira.
- Cada corrida do segundo reinicia a página: pára uns segundos, e quem lá estiver volta a entrar. A consola não dá por nada.
- Em produção juntam `--ordem '<quando e onde o fundador a deu>'`.

## 4. Um computador perdido, ou alguém que sai

Não espera por ninguém, nem em produção:

1. Tira a linha do aparelho da lista da rede e corre o primeiro comando. Os outros não caem.
2. Tira a linha da chave da lista das pessoas e corre o segundo. A sessão aberta acaba.
   Se a página estiver em baixo e o comando recusar, corre-o com `--retirar`: fecha-a a toda a gente. Em produção, voltar a ligá-la pede ordem.
3. Se a pessoa tinha chave da consola, tira-a também: em produção, [`instalar-producao.md`](instalar-producao.md) §8.

Passar um aparelho de `consola` para `pagina` tira-lhe o SSH, e também não pede ordem.

Para fechar tudo: `--retirar` em cada um dos dois. A chave do servidor fica guardada, para não se mexer em todos os computadores quando se voltar a ligar.

## 5. Quando corre mal

| O que se vê | O que fazer |
|---|---|
| O túnel está verde e a página não abre | O servidor pode não conhecer o aparelho, e o WireGuard não o diz. No túnel, «Último *handshake*» vazio: confirma que a chave pública que mandaste é a do ecrã |
| Há *handshake*, e o nome não abre | O router da casa pode esconder endereços privados (protecção «*DNS rebinding*»). Experimenta com a Internet do telemóvel. Se abrir, muda o DNS do computador para um público |
| «A ligação não é privada», ou aviso de certificado | Não continues. No servidor: `k3s kubectl -n kamba-entrada get certificate` |
| A página diz que agora não dá para ver os casos | Espera um minuto. Se for urgente, usa a consola |
| «a pagina nao aceita esta lista» | Uma linha mal copiada. O comando diz o número dela, e a lista anterior continua a valer |
| «a pagina nao subiu, e ficou desligada» | O registo que o comando mostra diz porquê. Mais comum: a senha da base. A consola continua a servir |
| A página abre, mas ao responder diz que agora não dá para responder aqui | O `gestao-porteiro`, que confere as assinaturas, está em baixo. Nada mudou. Se for urgente, usa a consola |
| «com os dois perfis, pagamentos e documentos: pede a ordem» | Alguém na lista vê documentos e decide pagamentos, e ainda lá não estava assim. É decisão do fundador (§3) |
| Os documentos de um registo «não abriram» | A chave já serviu ou passaram os cinco minutos: pede-os outra vez na mesma página. Se voltar a falhar, o `onboarding-web` ou o `onboarding-lote` está em baixo, e pela consola também não abrem |
| A página diz que não sabe se a resposta ficou, ou que desta vez não contou | A resposta pode ter ficado. A página diz onde se vê, e só depois se responde outra vez |
| A página recusa toda a gente, e o registo do serviço diz `gestao_nao_arranca` | Ligada, mas sem conseguir abrir: a senha da base mudou, ou a lista tem uma linha má. Tenta outra vez de 30 em 30 segundos, e não pára a loja |
| «a pagina nao esta de pe» | Corre com `--retirar`, e depois outra vez com a lista |
