# A instalação do k3s

| Campo | Valor |
|---|---|
| Documento | Infraestrutura — instalação do k3s do ambiente de validação |
| Versão | 1.8 |
| Data | Dezembro de 2026 |
| Ticket | KAM-271 (EPIC-08) |
| Documento-fonte | [`../../../docs/adr/ADR-L013-ambiente-de-validacao.md`](../../../docs/adr/ADR-L013-ambiente-de-validacao.md) |

Um k3s de três ou mais nós, em servidores do fundador, para `staging` e, desde o KAM-574, também para `prod`,
cada um no seu servidor. O de produção ainda não existe; o que se instala por cima dele está em
[`instalar-producao.md`](../../../docs/runbooks/instalar-producao.md). O que está aqui correu em três nós descartáveis (§6) e em nenhum servidor verdadeiro.

## 1. O que há

| Ficheiro | O que faz |
|---|---|
| [`versoes.env`](versoes.env) | A versão do k3s e do cert-manager, e as somas do binário, do arquivo de imagens e do manifesto do cert-manager |
| [`obter.py`](obter.py) | Descarrega os três e recusa o que não tiver a soma. Corre em Python 3.8 ou mais |
| [`instalar.sh`](instalar.sh) | Instala ou confirma **um** servidor. Corre como root, em cada um |
| [`acesso-de-excepcao.sh`](acesso-de-excepcao.sh) | Em `staging`, põe no servidor o portão das decisões de pagamento, com a chave de cada pessoa (KAM-484) |
| [`consola-de-producao.sh`](consola-de-producao.sh) | O mesmo em `prod`, com a ordem do fundador, duas pessoas e o SSH fechado à Internet (KAM-613) |
| [`rede-das-pessoas.sh`](rede-das-pessoas.sh) | A rede privada por onde as pessoas da KAMBÁ chegam à página dos gestores e à consola (KAM-653) |
| [`pagina-dos-gestores.sh`](pagina-dos-gestores.sh) | Liga e desliga a página dos gestores, e diz-lhe quem entra (KAM-653) |
| [`portao.sh`](portao.sh) | O que os dois fazem de igual. Não se corre sozinho |
| [`no.env.exemplo`](no.env.exemplo) | A configuração de um servidor, sem valores |
| [`manifestos/`](manifestos/) | Os discos, o registo de imagens, a entrada, o emissor do cert-manager, a rota e o ConfigMap que diz o ambiente |
| [`imagens-do-k3s.yaml`](imagens-do-k3s.yaml) | As imagens que o próprio k3s corre |
| [`imagens-do-cert-manager.yaml`](imagens-do-cert-manager.yaml) | As imagens do cert-manager por *digest*, que o `instalar.sh` põe no lugar das etiquetas do manifesto |
| [`ensaio/`](ensaio/) | O ensaio em três nós descartáveis e num nó só, em Docker |
| [`../../../tools/k3s_instalacao/`](../../../tools/k3s_instalacao/) | O comando das imagens próprias, e a suite (*gate* 4) |

## 2. O que os servidores têm de ter

- Linux amd64 com systemd, **em cgroup v2**, e `nft`, `ip`, `ss` e `openssl`. O ensaio correu em Debian 13, e o
  primeiro servidor é Ubuntu 20.04. Desde o Kubernetes 1.35 o kubelet não arranca em cgroup v1: o primeiro servidor
  passou a cgroup v2 por uma linha no GRUB e um reinício (`systemd.unified_cgroup_hierarchy=1`).
- **Com mais do que um servidor, uma rede privada entre eles**, em interface própria: do fornecedor, ou uma VPN.
  Sem ela o `instalar.sh` recusa. Pela rede privada passam a API, o etcd, a rede dos Pods (cifrada, por WireGuard) e
  o registo. **Com um só (`KAMBA_NOS=1`)**, a interface do cluster é a pública, e as regras fecham-na a tudo o que
  não estiver em `KAMBA_PORTAS_PUBLICAS`: a API, o etcd e o registo ficam só para o próprio servidor.
- **O SSH entra pela rede privada.** As regras fecham a Internet a tudo o que não estiver em
  `KAMBA_PORTAS_PUBLICAS`, e o `instalar.sh` recusa continuar se vir uma sessão SSH que ia ficar de fora, seja em que
  porta for.
- O piso do ADR-L013 (d): três nós de 8 vCPU e 16 GB. O primeiro servidor é um só, de 8 vCPU e 23 GiB.
- O relógio certo: o TLS e o etcd dependem dele.
- **A marca:** `/etc/kamba/ambiente` com a linha `KAMBA_ENV=staging` ou `KAMBA_ENV=prod`, escrita à mão por quem entrega o servidor. Sem
  ela o `instalar.sh` recusa.
- Nada mais a correr: com outro Kubernetes no servidor, ou com o `nftables.service` da distribuição ligado, recusa.
  Um k3s anterior desinstala-se antes com o `k3s-uninstall.sh` dele.
- A ufw pode ficar: as regras do procedimento vivem ao lado dela, numa tabela `nftables` própria, e fecham também o
  que a ufw não vê (uma porta de um Pod ou um `NodePort`, que entram pelo DNAT).

## 3. Instalar

Numa máquina com saída para a Internet:

```bash
python infra/k3s/instalacao/obter.py artefactos/
```

Em cada servidor, com esta pasta, a dos artefactos e um `no.env` preenchido, **fora do repositório**:

```bash
./instalar.sh --ambiente staging --config no.env --artefactos artefactos/
```

O `primeiro` deixa `/etc/kamba/juncao`: o *token* do cluster e o certificado de cliente do registo. Essa pasta
leva-se por um caminho cifrado a cada um dos outros, que a recebem com `--juncao <pasta>`, e apaga-se da cópia.
Quem a tiver entra no cluster.

**Correr outra vez** não muda nada e acaba com `mudancas=0`. Um ficheiro, uma regra ou o serviço que tenham
mudado voltam ao sítio. Uma corrida interrompida entre escrever e reiniciar deixa marca, e a seguinte acaba o que faltou. Mudar a versão é mudar o `versoes.env` e correr em cada servidor, um de cada vez; a subida
de versão não foi ensaiada.

**Reinstalar um servidor que se perdeu:** `k3s kubectl delete node <nome>` noutro nó, sistema novo, e o mesmo
comando. Os volumes desse nó perdem-se: não há réplicas. Perder o **primeiro** não está ensaiado: leva com ele o
registo e a CA, e os outros apontam para ele.

### As recusas

| O quê | Código |
|---|---|
| `--ambiente`, o `KAMBA_ENV` da configuração ou o `/etc/kamba/ambiente` do servidor que não digam os três o mesmo, `staging` ou `prod`, ou o último em falta. É o ficheiro que o `host-base` escreve num *host* de `prod` | 3 |
| Configuração em falta, desconhecida, repetida ou inválida. O ficheiro lê-se, não se executa | 2 |
| Sem rede privada; ou a rota por omissão, ou um endereço público, numa interface que não está em `KAMBA_IFS_PUBLICAS` | 2 |
| Outro Kubernetes, outro k3s, ou o `nftables.service` ligado | 1 |
| Uma soma que não bate certo | 1 |

### O portão das decisões de pagamento (KAM-484)

Com a pilha no ar, como root, num servidor:

```bash
./acesso-de-excepcao.sh --ambiente staging --chaves <ficheiro>
```

O ficheiro fica **fora do repositório**: uma linha `<pessoa> <tipo> <base64>` por chave pública. Com `nomes:<pessoa>`, a chave só decide nomes de
produtos (KAM-503); com `documentos:<pessoa>`, só vê os documentos dos registos, decide os casos deles (KAM-531) e emite convites de registo (KAM-649), e uma chave de pagamentos não os
abre; sem prefixo, decide pagamentos, nomes e se uma loja fica limitada (KAM-529), e também emite convites. Substitui a lista anterior toda, e
duas chaves da mesma pessoa levam o mesmo código. Corre-se outra vez **quando a senha do `kamba_breakglass` rodar**, porque o servidor guarda uma
cópia, e **quando uma instalação avisar que a consola não é a dela** (KAM-613), porque a instalação não a actualiza. O `--retirar` fecha o portão. O script precisa da pasta do repositório: lê o programa de `../../modules/host-base/`.

Em `prod` este guião recusa, de propósito: corre-se o `consola-de-producao.sh`, com a mesma lista
([`instalar-producao.md`](../../../docs/runbooks/instalar-producao.md) §8).

Ensaiado num servidor descartável, Ubuntu 20.04, com k3s 1.31.5 (`../../../docs/evidencia/KAM-484.md`), e em modo `prod`, Ubuntu 24.04, com o
k3s que se instala (`../../../docs/evidencia/KAM-613.md`). Como se usa:
[`../../../docs/runbooks/pagamento-retido.md`](../../../docs/runbooks/pagamento-retido.md).

### A rede privada das pessoas e a página dos gestores (KAM-653)

Com `KAMBA_PORTA_DAS_PESSOAS` e `KAMBA_DOMINIO_DA_GESTAO` no `no.env`, o `instalar.sh` abre a porta do WireGuard, pede o certificado da página e põe-lhe
uma entrada própria, que só escuta no `10.90.0.1`. Depois correm-se o `rede-das-pessoas.sh` e o `pagina-dos-gestores.sh`, cada um com a sua lista, **fora do
repositório**. Sem as duas chaves nada disto existe. Passo a passo, com o que faz a pessoa no computador dela:
[`rede-privada-e-pagina-dos-gestores.md`](../../../docs/runbooks/rede-privada-e-pagina-dos-gestores.md).

### Chegar ao cluster

A API não tem porta pública. Quem administra entra no servidor por SSH, com a chave dele, e usa o `k3s kubectl` de
lá, ou leva o `/etc/rancher/k3s/k3s.yaml` para um ficheiro fora do repositório e chega à API por um túnel
(`ssh -L 6443:<endereço do servidor>:6443`), com o `server:` desse ficheiro a apontar para o túnel. Nunca pelo
contexto de outro cluster desta máquina, e nunca pelo `~/.kube/config`.

### Passar um servidor à entrada separada (KAM-581)

Num servidor instalado antes do KAM-581, a rota e o certificado estão no espaço da pilha. Corre-se o `instalar.sh` desta versão, com o mesmo `no.env`,
e ele passa-os: copia o certificado em uso, espera que a rota nova esteja pronta, muda o Traefik, confere que o domínio dá esse certificado e responde
como antes, e que a API recusa os Secrets da pilha ao Traefik. Só então apaga a rota antiga. A entrada pára enquanto o Traefik se troca: 0,9 s no ensaio, mas cerca de 11 s em `staging`. Conta-se com os 11 s, e escolhe-se uma hora calma. O mesmo vale para qualquer mudança ao Deployment do Traefik, como uma versão nova: com um só servidor, o antigo tem de largar as portas antes de o novo entrar. Falhada a meio, corre-se outra vez.

**Voltar atrás** é correr o `instalar.sh` da versão anterior com o mesmo `no.env`, e o Traefik volta a ler os Secrets da pilha. O Secret `entrada-tls` do
espaço da pilha fica lá para isso, e já não se renova: serve até à data em que acaba. Apaga-se à mão uma semana depois da passagem (*proposta*): `k3s kubectl -n kamba-staging delete secret entrada-tls`.

**Nunca se tira um `Namespace` de um ficheiro de `manifestos/`:** o k3s apaga-o do cluster com tudo o que tem.

## 4. O registo e as imagens próprias

Decisão do fundador de 2026-12-01: registo próprio num dos servidores, só na rede privada; com um só servidor,
fechado pelas regras como a API. Corre no `primeiro`,
com TLS de uma CA que nasce lá, e recusa quem não traga um certificado de cliente dessa CA. O mesmo certificado
serve para puxar e para enviar; o que os manifestos correm é por *digest*.

```bash
cd tools && python -m k3s_instalacao imagens --ambiente staging --ligar <host:porta> --juncao <pasta>
```

Constrói do **commit** (a pasta de trabalho não conta), envia, e escreve `infra/k3s/imagens.local.json`, que não
se versiona e que o KAM-272 lê. A etiqueta é o resumo da árvore do git: se o registo já a tiver, não se
reconstrói, e os *digests* são os mesmos. Precisa de `git` e de `docker` com o armazém de imagens do containerd.
Não está ligado ao CI.

Os certificados valem 825 dias e o `instalar.sh` renova-os nos últimos 30, ou se não forem da CA ou do endereço que
lá está, e reinicia o registo. A pasta de junção volta a levar-se aos outros à mão. A CA faz-se com uma configuração
própria: com a do sistema, o OpenSSL 1.1.1 da Ubuntu 20.04 repetia uma extensão e a CA não validava nada (medido no
primeiro servidor). Uma CA que não se valide a si própria refaz-se.

## 5. A entrada e os discos

- **Entrada:** Traefik no servidor com `KAMBA_ENTRADA=sim`, nas portas do HTTPS e do HTTP que vêm da configuração.
  Encaminha o domínio, só pelo HTTPS, para o `proxy-tls` da pilha (KAM-272), que decide que caminhos passam; pela
  porta do HTTP só passa o desafio do cert-manager. Lê `Ingress` e `Secret`, e só no `kamba-entrada`, que tem a rota e o certificado e nada da pilha
  (KAM-581); fora dele só lê os nós e as `IngressClass`. Chega ao `proxy-tls` pelo endereço fixo 10.43.0.81, do Service `entrada` da pilha. Sem domínio não há rota nem pedido de certificado.
- **Certificado:** o cert-manager v1.21.3, com um `ClusterIssuer` ACME por HTTP-01 pelo Traefik (decisão do fundador
  de 2026-12-02). A conta ACME pode vir de uma chave preservada (`KAMBA_ACME_CONTA`, um ficheiro fora do repositório
  com o `tls.key`): só a chave sai dele.
- **Discos:** `local-path`, por omissão do cluster. Um volume vive no disco do nó onde nasceu, e o Pod dele só corre
  nesse nó. Não há backups (ADR-L013 (g)). Apagar um PVC apaga os dados.
- **Segredos do cluster:** cifrados em repouso (`secrets-encryption`).
- **Saídas do cluster que não passam pelo proxy** (ADR-L013 (t)): o servidor ACME e os registos públicos de onde os
  nós puxam imagens de terceiros, por *digest*. A lista fechada por FQDN não se impõe na rede do servidor: as regras
  fecham o que entra, e não o que sai.

## 6. O ensaio, e o que ele não prova

```bash
python infra/k3s/instalacao/ensaio/ensaio.py          # todos os passos; o último limpa
python infra/k3s/instalacao/ensaio/ensaio.py volumes  # um só
```

Precisa de Docker com cerca de 3 GiB livres, e de 4 para o nó só ao mesmo tempo. Só toca no que tem o prefixo `kam271-`, e o `kubectl` é sempre o de
dentro do nó. A saída da corrida está em [`../../../docs/evidencia/KAM-271.md`](../../../docs/evidencia/KAM-271.md).

Aos nós do ensaio, e só a eles, desliga-se o `fsync` do etcd: o disco partilhado do Docker demora mais de 1 s por
escrita e o etcd perdia o líder. Os servidores precisam de disco próprio e rápido.

Não prova os servidores verdadeiros, o disco deles, o domínio, uma cadeia de certificado pública nem um varrimento de
portas vindo da Internet. Isso mediu-se no primeiro servidor do fundador (§9 do anexo).

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro de 2026 | Primeira versão (KAM-271) | Executor do KAM-271 |
| 1.1 | Dezembro 2026 | O primeiro servidor: um nó só (`KAMBA_NOS=1`), o cert-manager por HTTP-01, cgroup v2, e a CA do registo feita com configuração própria | Executor do KAM-271 |
| 1.2 | Dezembro 2026 | O portão das decisões de pagamento, `acesso-de-excepcao.sh` | KAM-484 (redigido por agente) |
| 1.3 | Dezembro 2026 | O `instalar.sh` aceita `prod`: a opção, a configuração e a marca do servidor têm de dizer o mesmo | Equipa KAMBÁ (redigido por agente) |
| 1.4 | Dezembro 2026 | A rota e o certificado no `kamba-entrada`, o único espaço cujos Secrets o Traefik lê (KAM-581) | Equipa KAMBÁ (redigido por agente) |
| 1.5 | 2026-12-30 | O portão corre-se outra vez quando uma release mexe no programa da consola | KAM-464 (redigido por agente) |
| 1.6 | 2026-12-30 | A consola em `prod`, `consola-de-producao.sh`, e o que os dois guiões partilham, `portao.sh` | KAM-613 (redigido por agente) |
| 1.7 | 2026-12-31 | O tempo que a entrada pára ao passar ao `kamba-entrada`, medido em `staging`: cerca de 11 s | KAM-581 (redigido por agente) |
| 1.8 | 2027-01-02 | A rede privada das pessoas e a página dos gestores. O cabeçalho estava na 1.4 | KAM-653 (redigido por agente) |
