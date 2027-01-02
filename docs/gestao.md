# A página dos gestores da KAMBÁ

| Campo | Valor |
|---|---|
| Documento | `docs/gestao.md` |
| Tickets | KAM-651 a KAM-658 |
| Estado | ***Proposta*.** As leituras e os ecrãs que mostram os casos (KAM-651) e a entrada com chave (KAM-652), a rede privada (KAM-653), as decisões de uma só pessoa (KAM-654), as de duas (KAM-655), os documentos dos registos (KAM-656), e as mensalidades e os custos (KAM-657) estão programados e ensaiados. Os processos `src/gestao.ts` e `src/gestao-porteiro.ts` correm em `staging` desligados, e em produção não correm |
| Âmbito | A página interna com que a equipa da KAMBÁ vê e decide o que hoje só se faz na consola do servidor: quem entra, por onde, o que se decide nela, o que fica na consola e o que se perde |
| Fontes | `docs/runbooks/caso-por-ver.md`, `docs/runbooks/pagamento-retido.md`, `docs/runbooks/instalar-producao.md` §8, `docs/evidencia/KAM-538.md` §5, `docs/tecnica/08` §5, `infra/modules/host-base/kamba_breakglass.py` |

| Aprovação | Nome | Data |
|---|---|---|
| Fundador | | |
| Responsável de Segurança | | |

O fundador pediu a página a 2027-01-01 e mandou programá-la logo. Aceitou três condições: só pela rede privada, com as
mesmas regras de duas pessoas, e com o mesmo registo de auditoria. **Não é condição para abrir a primeira loja**, e nasce
desligada em produção. Ligá-la lá é decisão dele.

---

## 1. Porque se faz

A consola é um terminal: pede uma chave SSH, comandos e identificadores copiados à mão. Serve quem a programou. A segunda
pessoa da KAMBÁ não terá formação técnica, e sem ela ninguém liberta um pagamento retido em produção. Quem decide tem de
ler o que mudou, o que verificar antes e o que faz cada resposta, sem aprender comandos.

Já houve uma página, a `/equipa` do KAM-196, retirada pelo KAM-538. Estava na entrada pública, esperava por um fornecedor de
identidade que ninguém contratou, e repetia decisões que a consola já tomava. Esta difere nos três pontos: não está na
entrada pública, não precisa de fornecedor, e chama as mesmas funções da base que a consola.

---

## 2. As peças

| Peça | O que faz | O que **não** pode |
|---|---|---|
| Página (`gestao`) | Mostra as listas e os casos, e prepara o pedido de assinatura | Decidir. O papel dela na base, `kamba_gestao`, só lê, e só depois de a leitura ficar escrita na auditoria. Não chega ao armazém dos documentos, nem abre nenhum sem a assinatura de uma pessoa |
| Porteiro (`gestao-porteiro`) | Confere a assinatura da pessoa com a lista que ele próprio lê, e chama a única função da base a que chega | Mostrar páginas, ler casos, inscrever chaves, ou executar o que o §5 deixa na consola. O papel dele, `kamba_gestao_porteiro`, não lê tabela nenhuma |
| Base | Impõe as duas pessoas diferentes, o estado do caso e a auditoria, como hoje. Lê a decisão do texto assinado, e recusa-o se não for esse que a chave assinou | Conferir a assinatura. Confia no porteiro, como confia hoje na consola |
| Lista de pessoas | Diz que chave é de quem e que perfis tem. Vive no servidor e escreve-a quem o administra | Mudar pela página |

Os nomes são *proposta*. Os dois processos usam a imagem do `onboarding-web`, com entrada própria, como o
`onboarding-lote`. **Sem lista de pessoas ninguém entra:** a página só deixa preparar uma chave, que não
abre nada até alguém a pôr na lista.

---

## 3. Como se prova quem é a pessoa

### 3.1 As formas comparadas

A medida é a chave SSH de hoje: um ficheiro no computador da pessoa. É forte contra páginas falsas. Tem uma fraqueza que se
esquece: **copia-se**, e o servidor não sabe se tem frase-passe.

| Forma | O que ganha face à chave SSH | O que perde face à chave SSH |
|---|---|---|
| **A. Chave presa ao aparelho** (passkey que não se copia: chave física, ou a do computador se não sincronizar) | Não se copia do disco. Pede PIN ou impressão digital, e o servidor sabe que pediu. Assina cada decisão. Não funciona numa página com outro nome | A pessoa assina no navegador, e uma extensão ou a página alterada podem mostrar uma coisa e pedir a assinatura de outra. Perder o aparelho obriga a inscrever outra chave |
| **B. Passkey sincronizada** (conta Google, Apple ou gestor de palavras-passe) | Mais cómoda, e recupera-se num telemóvel novo | Quem tomar a conta Google ou Apple da pessoa fica com a chave. A segurança passa a ser a dessa conta, que a KAMBÁ não controla |
| **C. Fornecedor de identidade** com segundo factor | Gere muitas pessoas, e sai-se de tudo de uma vez | Um terceiro pode entrar por qualquer pessoa, e recupera contas por regras dele. É mais um subcontratante a declarar (a confirmar por parecer), e pode ter custo. Não assina cada decisão |
| **D. Palavra-passe e código de seis algarismos** | Não precisa de aparelho especial | Uma página falsa apanha os dois e usa-os na hora. **Mais fraca do que hoje** |
| **E. A chave SSH de hoje, por um túnel** | Nada muda na identidade | Volta a pedir o terminal, que é o que se quer tirar. Serve para ver a página em `staging` antes de haver rede privada, e mais nada |

**Proposta: a forma A, e recusar B, C e D.** É a única que não fica abaixo da chave SSH no que toca a roubar a identidade.

### 3.2 Como se recusa uma chave que se copia

Ao inscrever e em cada assinatura, o navegador diz se a chave pode existir em mais do que um aparelho (a marca `BE` do
WebAuthn). Com `BE=1`, recusa-se. Exige-se também a marca `UV`, que diz que a pessoa provou ser ela no aparelho.

- CONFIRMADO em fonte aberta (Yubico, OWASP): o significado das marcas, e que se conferem no registo e em cada entrada.
- **Limite:** a marca é dita pelo próprio autenticador. Só um certificado de fabrico (atestação) a prova. Como cada chave é
  inscrita à frente de quem administra o servidor, aceita-se a marca sem atestação. É *proposta*.
- NÃO VERIFICADO: se a chave do Windows Hello nos computadores da equipa diz `BE=0`. Versões recentes do Windows e do Edge
  também guardam passkeys sincronizadas. Mede-se no KAM-652, no computador de cada pessoa. Se disser `BE=1`, só uma chave
  física serve, e comprá-la é despesa: **decisão do fundador**.
- A verificação está escrita por nós (`src/gestao/chaves.ts`), com o `node:crypto`. As bibliotecas trazem sobretudo a atestação,
  que não usamos, e uma dúzia de dependências.
- O contador de cada chave guarda-se na memória. Depois de um reinício, aceita-se o primeiro valor que vier.
- INDÍCIO: as passkeys dos telemóveis costumam sincronizar. Decidir pelo telemóvel pedirá, por isso, uma chave física.

### 3.3 Inscrever, tirar e perder

- Inscreve-se com a pessoa presente e com ordem do fundador, pelo mesmo caminho das chaves da consola. A página só gera a
  metade pública (`/inscrever`), e quem administra o servidor escreve a linha na lista. Uma linha mal escrita fecha a página
  a toda a gente, e o registo do serviço diz qual é.
- A pessoa tem **o mesmo código** na consola e na página (`armando` é `armando` nos dois). Se fossem dois, uma pessoa contava
  por duas.
- Tirar uma chave é imediato, e não pede ordem nem segunda pessoa. A lista lê-se em cada pedido, e a sessão aberta acaba.
  Quem puser a mesma chave de volta antes de haver um pedido não a acaba: para isso, reinicia-se o processo.
- Cada pessoa deve ter duas chaves inscritas, porque não há recuperação por email nem por SMS. Sem nenhuma, decide-se na
  consola.

---

## 4. Entrar, ver e decidir

1. A pessoa liga a rede privada no aparelho. Sem ela, o nome da página não responde.
2. Entra com a chave. A sessão acaba ao fim de 15 minutos sem uso, ou de 4 horas (*proposta*).
   Entrar, falhar e sair ficam na auditoria. As falhas de quem não tem chave contam-se numa linha por minuto, até vinte.
3. Vê os casos por ordem de urgência. **Cada leitura fica na auditoria antes de aparecer.** Se não se conseguir escrever, não
   se mostra nada. São dois passos na base: um regista a leitura e confirma-se, o outro só devolve a lista se vir esse registo.
   Num passo só, quem tomasse a página podia ler e desfazer o registo. Um registo serve a lista dele durante um minuto, e
   nesse minuto pode ser lida mais do que uma vez.
   O lote passa os registos para a cadeia de auditoria em cerca de um minuto. Se parar quinze minutos, a página deixa de
   abrir leituras.
4. Abre um caso e lê o que aconteceu, o que acontece se ninguém decidir, o que verificar antes, e o que faz cada resposta.
5. Escolhe, escreve o motivo, e assina com a chave. **Assina-se cada decisão**, e não a entrada: o que se assina leva o caso,
   a versão dele, a loja, o valor, a resposta e o motivo, e serve uma vez. Tem cinco minutos para assinar (*proposta*).
6. Se o caso mudou enquanto lia, nada se decide, e a página mostra o que mudou.
7. Se a decisão ainda falta aplicar, a página di-lo. Se a resposta se perdeu, diz que não sabe, e manda ver o caso. Quem entrega duas vezes
   lê que a segunda não contou e que a primeira pode ter ficado, e nunca que nada mudou.
8. A assinatura guarda-se com a decisão, e o resumo dela vai para a cadeia de auditoria. Quem a conferir mais tarde não
   precisa de confiar na página: o `db/assinaturas.py` confere-a com outro código ([RB-K10](runbooks/RB-K10-incidente-de-seguranca.md) §2).

A **versão** de um caso é um resumo do que a pessoa leu, feito pela base. As idades ficam de fora, porque mudam sozinhas, e os
totais das vendas também: uma loja que vende durante a leitura não recusa a resposta.

**Parar é fácil, soltar é difícil.** Suspender uma loja ou parar confirmações não espera pelas verificações. Libertar
dinheiro, levantar uma suspensão ou retomar pede o que a consola pede hoje: duas pessoas diferentes, ou outra que não a
primeira.

As duas pessoas impõe-nas a base, e as aprovações da consola e da página somam-se: a mesma pessoa nos dois lados conta uma vez.
Recusar e voltar a parar são de uma pessoa só, e isso lê-se antes de assinar.

A segunda pessoa vê que há uma primeira, quem foi e quando, e escreve a prova dela sem lhe ser mostrada a da primeira: a base não
a entrega à página. Ao levantar a suspensão de uma loja, o ecrã só diz que tem de ser outra pessoa, e a base recusa quem suspendeu. Se a primeira aprovar enquanto a segunda lê, ou no mesmo instante, a resposta da segunda recusa-se e ela lê outra vez. Para:

- **libertar um pagamento**, cada uma que aprova aqui escreve o valor que viu entrar. A consola não o pede. A base compara-o com o que a loja disse ter recebido, que com
  uma parte já paga não é o valor do pedido. Um valor diferente não aprova nada, e fica guardado com a assinatura;
- **retomar as confirmações**, cada uma diz qual das três provas do número viu.

Quem já aprovou lê que falta a outra, e o caso deixa de contar para ela. Depois de decidido, fica sete dias na lista (*proposta*),
só com quem decidiu.

### 4.1 Os documentos de um registo

Só quem tem o perfil `documentos` os vê. Na consola, ver documentos e decidir pagamentos são duas chaves. Na página, juntar os dois numa pessoa é o perfil
`pagamentos+documentos`: a lista di-lo, e pô-lo lá pede a ordem do fundador também em `staging`.

- **Abrir também se assina.** A página não tem forma de abrir um documento sozinha: quem a tomasse lia todos os bilhetes de identidade. Uma assinatura
  abre os documentos de um só caso. Cada um deixa a sua linha na auditoria antes de haver chave para o ver.
- A chave de cada documento sai da assinatura, serve uma vez e vale cinco minutos. O `onboarding-web` dá as páginas em píxeis, como já dava a quem
  abre pela consola, e a página passa-as ao navegador sem as guardar.
- Desenham-se no ecrã, sem botão de descarregar e sem o «Guardar imagem» do navegador. Cada um apaga-se ao sair da página e dez minutos depois de se abrir (*proposta*), e não se imprimem.
  Por isso as respostas abrem noutra janela. Se entretanto o dono mandar outro documento, a resposta recusa-se e volta-se a ver.
- Quando há dois do mesmo tipo, cada um diz se é o mais recente ou o anterior.
- Um registo decidido sai logo da lista: os sete dias do §4 são dos pagamentos e das paragens.
- O papel de auditoria lê as assinaturas, e delas sai a chave dos documentos. Uma que os abriu só lhe aparece passados os cinco minutos.
- Aprovar, recusar e pedir outro documento são as respostas da consola, com as regras dela: num risco alto aprovam duas pessoas, e quem recusou não
  decide o recurso. A lista diz a cada pessoa se já aprovou, ou se tem de ser outra.
- A base não exige ter aberto os documentos antes de aprovar. Na consola também não. O ecrã pede-o, e a auditoria mostra quem não os abriu.
- O NIF que o dono escreveu não se mostra, e o ecrã di-lo quando a dúvida é essa. Na consola também não.

### 4.2 As mensalidades e os custos

Quem tem o perfil `pagamentos` vê-os, como na consola. Os valores são os dela: as funções da base são as mesmas, e um ensaio compara as duas com os mesmos dados.

- **Confirmar um mês pede duas pessoas.** Cada uma escreve o valor que viu no extracto da KAMBÁ, e o ecrã em que o escreve não lho mostra. O caso mostra-o.
- Um mês por pagar só conta como à espera quando alguém pode fazer alguma coisa: o dono disse que transferiu, já há uma aprovação, ou há um aviso que não lhe chegou. Os outros
  lêem-se com a nota «espera pelo dono», porque nem todos os donos dizem que transferiram.
- Dizer que o dinheiro não está no extracto, ou que se falou com o dono, pede uma pessoa. Num mês com dois avisos por dar, uma resposta fecha os dois.
- A página das mensalidades mostra todas as lojas com assinatura, os acordos, e a conta onde a KAMBÁ recebe. Essa só se lê.
- A página dos custos mostra o mês que corre e o anterior, com o câmbio e o custo fixo que a consola usa quando não se lhe dizem outros. Outro mês, outro câmbio ou o custo fixo
  verdadeiro pedem-se na consola.
- O fim de um mês é o último dia dele, como o dono o lê no painel. A consola mostra o dia seguinte.
- Cada leitura fica na auditoria, também a dos custos.

### 4.3 O que não há

Não há decisões em lote,
salvo as mudanças da conta da mesma loja, que se respondem juntas desde o KAM-650.

Os textos da página são próprios, com acentos. Um ensaio compara os tipos de caso da página com os da consola, e falha se
faltar algum. Um tipo desconhecido mostra-se na mesma, com o pedido de o tratar na consola.

---

## 5. O que fica só na consola

*Proposta.* O critério: o que não tem volta, o que muda para onde vai o dinheiro, e o que muda quem manda.

| Fica na consola | Porquê |
|---|---|
| A conta onde a KAMBÁ recebe (`propor-conta`, `confirmar-conta`) | Muda para onde vai o dinheiro de todas as lojas |
| Inscrever e tirar pessoas e chaves | Quem entra na página não decide quem entra na página |
| Autorizações da APD e publicação de contratos | Valem para todas as lojas, e são raras |
| Devolver uma loja a um dono sem telemóvel | Quem enganar a KAMBÁ fica com a loja |
| `descartar` um evento de pagamento, `desfazer-loja` | Não se desfazem |
| Registos dos serviços, reinícios, entrar num contentor | São operação do servidor |

Na página ficam: casos, nomes, anomalias, limitações, lojas por nascer, pagamentos retidos, parar e retomar, documentos dos
registos, mensalidades e custos.

Do KAM-654 e do KAM-655 já lá estão todas as respostas aos casos, aprovar e recusar nomes, dar uma anomalia por vista, limitar ou não uma loja, repetir a criação de uma loja, libertar e recusar
um pagamento retido, e parar e retomar as confirmações de uma loja inteira. Parar só uma pessoa da loja faz-se na consola.
Do KAM-656, ver os documentos de um registo, aprová-lo, recusá-lo e pedir outro documento.
Do KAM-657, as mensalidades, os custos, e as três respostas a um mês por pagar. Os acordos, os módulos e o plano de uma loja mudam-se na consola.

**Emitir convites** (`convidar`) fica na consola enquanto a chave que os assina for a mesma que assina as sessões do registo.
Dar essa chave à página abria uma porta nova. Essa chave própria ainda não existe, e por isso a página só diz o comando (KAM-657).

A consola continua completa. Se a página falhar, ou se alguém a tomar, decide-se lá.

---

## 6. O que se perde em segurança

Com a página, a KAMBÁ fica com **mais** por onde ser atacada do que hoje. O que se ganha não anula isto.

| Perde-se | O que o limita | O que sobra |
|---|---|---|
| Há mais um servidor de páginas, com dependências de terceiros | Rede privada, papel que só lê, decisão noutro processo | Quem tomar conta da página lê tudo o que ela lê, e fica na auditoria em nome de quem tiver sessão aberta |
| O navegador e as extensões vêem o que a pessoa vê | Nada de conteúdo externo, e recomendação de um perfil do navegador sem extensões | Uma extensão maliciosa pode mudar o que se lê |
| Não há um ecrã de confiança na assinatura: a chave não mostra o que assina | A página não decide sem uma assinatura, uma por decisão, e a segunda pessoa vê o caso no aparelho dela | **Uma página comprometida pode mostrar um caso e fazer assinar outro.** Nem precisa do caso: pode dar uma decisão a assinar a quem julga que está só a **entrar**, porque o gesto é o mesmo. Com a página tomada, enganam-se as duas pessoas. Fica o rasto: o texto assinado diz o que foi, e a pessoa pode negá-lo |
| É mais fácil aprovar sem verificar | Motivo obrigatório, prova escrita por cada pessoa, o valor visto sem a página o sugerir, sem decisões em lote | Ninguém impede quem quiser carregar sem ler, nem quem copie o valor do pedido, que se lê no caso. Na consola, a segunda pessoa continua a ler o que a primeira escreveu |
| Uma sessão aberta num computador destrancado mostra os casos | A sessão acaba sozinha, e decidir pede a chave outra vez | Quem lá se sentar lê até a sessão acabar |
| Os documentos dos donos passam pela página, pelo `onboarding-web` e pelo navegador de quem os vê | Uma assinatura por caso, chaves de uma só vez, nada em cache, e a página só recebe o que alguém assinou para ver | Quem tomar a página fica com o que se abrir enquanto lá estiver, e pode trocar o caso numa assinatura. O `onboarding-web`, que é público, vê as chaves e as imagens, como já via com a consola. Ninguém impede uma fotografia ao ecrã, nem quem saiba tirar a imagem do navegador |
| A rede privada tem de existir para pessoas, e cada aparelho dela é uma porta | Cada aparelho só chega ao nome da página, e tira-se um a um | O ficheiro da rede privada copia-se. Sozinho não entra na página |
| Quem tomar a página pode tentar prender o que a consola usa, e a consola é o recurso para esse dia | A página não escreve na cadeia de auditoria, não chega aos trincos da base, e tem um tecto de quatro ligações que não pode mudar. Ensaiado com as quatro a prender | Gasta processador e disco da base, como qualquer serviço. Uma leitura chega à cadeia de auditoria cerca de um minuto depois |
| Quem toma o porteiro decide por quem quiser | Não está em entrada nenhuma, e só tem as decisões da lista. Uma chave inventada, ou uma assinatura entregue fora da hora, ficam guardadas, e o `db/assinaturas.py` acusa-as com a lista de todas as chaves que o servidor já teve | Até alguém conferir, é o mesmo que hoje acontece a quem toma a credencial da consola |
| A porta do porteiro está na rede da base, e outros serviços dessa rede chegam a ela | Sem a assinatura de alguém da lista recusa tudo, e não diz nada de nenhum caso | Quem lá chegar pode pedir números e mandar pedidos maus, que gastam processador |

**Ganha-se** que a chave deixe de ser um ficheiro que se copia, e uma assinatura por decisão, que hoje não existe: na
consola, a pessoa é a palavra do servidor.

**Root no servidor continua a poder tudo.** A página não melhora nem piora isso.

O revisor de segurança externo (KAM-074) tem de ver a página antes de ela se ligar em produção. Até lá, este desenho
**não se dá por seguro**.

---

## 7. A rede privada

Programada no KAM-653. Faz falta **com ou sem a página**: o `instalar.sh` recusa SSH aberto à Internet em produção, e sem rede privada a consola também
não se alcança lá. O guia é o [`runbooks/rede-privada-e-pagina-dos-gestores.md`](runbooks/rede-privada-e-pagina-dos-gestores.md).

| Escolha | Porquê |
|---|---|
| WireGuard no próprio servidor, só para pessoas, separado do que cifra o tráfego entre nós | Sem subcontratante nem custo. Cada aparelho tem a sua chave, que nasce nele e nunca vai para o servidor |
| Dois perfis: `pagina` e `consola` | Quem só decide casos não chega ao SSH. Nenhum dos dois chega à base, à API do k3s, aos Pods ou a outro aparelho |
| Outro Traefik, que só escuta no endereço da rede privada, com a sua classe de rotas | Um erro na entrada pública não publica a página. Só ele chega ao processo, e só quem vem pela rede privada chega a ele: as políticas de rede recusam o público nos dois |
| O nome tem dois endereços, o público e o `10.90.0.1`, e a porta é a 8443 | O certificado sai pelo HTTP-01 que já existe, sem dar acesso ao DNS a nenhum programa. No público, a 8443 recusa logo |
| Ligada e sem conseguir abrir, a página responde à sonda e recusa o resto | Uma senha trocada ou uma lista má nunca prendem a instalação da pilha |
| O que liga a página vive no servidor, e não na versão que se instala | Uma instalação não a liga nem a desliga. Em produção, a versão nem a traz até o fundador a mandar juntar |

CONFIRMADO no código do Let's Encrypt (Boulder, `va/dns.go`): os endereços privados de um nome são ignorados, e a prova faz-se pelo público.

**O que se aceita:**

- O nome da página fica na lista pública de certificados. Diz que existe, e não deixa lá chegar.
- Há uma porta UDP aberta à Internet. O WireGuard não responde a quem não tem chave.
- O WireGuard prova o aparelho e não a pessoa. Quem rouba um computador destrancado chega à página, e pára na chave dela.
- Quem é `root` no servidor escreve as duas listas, e por isso pode pôr uma chave no lugar de outra pessoa. É o limite da consola de hoje.
- Alguns routers escondem endereços privados de um nome público. O guia diz como se vê e como se contorna.
- As duas entradas usam a mesma conta do cluster, porque o certificado se prova pela pública. Quem tomasse o Traefik público lia a chave do certificado da
  página. Para a usar tinha ainda de estar no caminho entre a pessoa e o servidor, que vai cifrado.
- A página partilha com a base a rede `data`. Quem tomasse o processo dela chegava à porta da base, com o papel que só lê.
- A senha do `kamba_gestao` não se troca pelo `trocar` (KAM-577). Em caso de fuga, `--retirar` fecha a página, e a troca faz-se à mão.
- NÃO VERIFICADO: o Firefox, o Safari e o Windows com os dois endereços. Só se ensaiou o Chromium.

---

## 8. Por decidir

| Pergunta | De quem | Quando |
|---|---|---|
| Comprar chaves físicas, se as dos computadores não servirem ou se quiser decidir pelo telemóvel | Fundador: é despesa | Depois da medição do KAM-652 |
| Aceitar chaves sincronizadas (forma B), que é mais cómodo e mais fraco | Fundador: muda a segurança. A proposta é não | Só se a forma A não servir |
| Ligar em produção | Fundador | Depois do KAM-658 e da revisão externa |
| A lista do §5 | *Proposta*; muda-se depois | — |

---

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Janeiro 2027 | Emissão (KAM-651): o desenho da página, em *proposta*, com a comparação das formas de provar a identidade e o que se perde em segurança. | Equipa KAMBÁ (redigido por agente) |
| 1.1 | Janeiro 2027 | §4: a leitura em dois passos, e porquê. Estado: as leituras e os ecrãs estão programados (KAM-651). | Equipa KAMBÁ (redigido por agente) |
| 1.2 | Janeiro 2027 | §2, §3 e §4: a entrada com chave está programada (KAM-652), com os limites dela. | Equipa KAMBÁ (redigido por agente) |
| 1.3 | Janeiro 2027 | §7: a rede privada, a entrada própria e o certificado, com o que se aceita (KAM-653). | Equipa KAMBÁ (redigido por agente) |
| 1.4 | Janeiro 2027 | §2, §4, §5 e §6: as decisões de uma pessoa estão programadas, com a assinatura de cada uma e o que se aceita (KAM-654). | Equipa KAMBÁ (redigido por agente) |
| 1.5 | Janeiro 2027 | §4, §5 e §6: as decisões de duas pessoas estão programadas, com o valor visto e a prova de cada uma (KAM-655). | Equipa KAMBÁ (redigido por agente) |
| 1.6 | Janeiro 2027 | §2, §4.1, §5 e §6: os documentos de um registo abrem-se e decidem-se na página, com uma assinatura por caso (KAM-656). | Equipa KAMBÁ (redigido por agente) |
| 1.7 | Janeiro 2027 | §4.2 e §5: as mensalidades e os custos lêem-se na página, e um mês confirma-se lá por duas pessoas (KAM-657). | Equipa KAMBÁ (redigido por agente) |
