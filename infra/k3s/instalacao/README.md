# A instalação do k3s de `staging`

| Campo | Valor |
|---|---|
| Documento | Infraestrutura — instalação do k3s do ambiente de validação |
| Versão | 1.0 |
| Data | Dezembro de 2026 |
| Ticket | KAM-271 (EPIC-08) |
| Documento-fonte | [`../../../docs/adr/ADR-L013-ambiente-de-validacao.md`](../../../docs/adr/ADR-L013-ambiente-de-validacao.md) |

Um k3s de três ou mais nós, em servidores do fundador, **só para `staging`**. Os servidores e o domínio ainda
não chegaram. O que está aqui correu em três nós descartáveis (§6) e em nenhum servidor verdadeiro.

## 1. O que há

| Ficheiro | O que faz |
|---|---|
| [`versoes.env`](versoes.env) | A versão do k3s e as somas do binário e do arquivo de imagens dele |
| [`obter.py`](obter.py) | Descarrega os dois e recusa o que não tiver a soma |
| [`instalar.sh`](instalar.sh) | Instala ou confirma **um** servidor. Corre como root, em cada um |
| [`no.env.exemplo`](no.env.exemplo) | A configuração de um servidor, sem valores |
| [`manifestos/`](manifestos/) | Os discos, o registo de imagens, a entrada e a rota |
| [`imagens-do-k3s.yaml`](imagens-do-k3s.yaml) | As imagens que o próprio k3s corre |
| [`ensaio/`](ensaio/) | O ensaio em três nós descartáveis, em Docker |
| [`../../../tools/k3s_instalacao/`](../../../tools/k3s_instalacao/) | O comando das imagens próprias, e a suite (*gate* 4) |

## 2. O que os servidores têm de ter

- Linux amd64 com systemd, e `nft`, `ip`, `ss` e `openssl`. O ensaio correu em Debian 13.
- **Uma rede privada entre eles**, em interface própria: do fornecedor, ou uma VPN. Sem ela o `instalar.sh`
  recusa. Pela rede privada passam a API, o etcd, a rede dos Pods (cifrada, por WireGuard) e o registo.
- **O SSH entra pela rede privada.** As regras fecham a Internet a tudo o que não estiver em
  `KAMBA_PORTAS_PUBLICAS`, e o `instalar.sh` recusa continuar se vir uma sessão SSH que ia ficar de fora, seja em que
  porta for.
- O piso do ADR-L013 (d): três nós de 8 vCPU e 16 GB.
- O relógio certo: o TLS e o etcd dependem dele.
- **A marca:** `/etc/kamba/ambiente` com a linha `KAMBA_ENV=staging`, escrita à mão por quem entrega o servidor. Sem
  ela o `instalar.sh` recusa.
- Nada mais a correr: com outro Kubernetes no servidor, ou com o `nftables.service` da distribuição ligado, recusa.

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
| `--ambiente`, o `KAMBA_ENV` da configuração ou o `/etc/kamba/ambiente` do servidor diferentes de `staging`, ou o último em falta. É o ficheiro que o `host-base` escreve num *host* de `prod` | 3 |
| Configuração em falta, desconhecida, repetida ou inválida. O ficheiro lê-se, não se executa | 2 |
| Sem rede privada; ou a rota por omissão, ou um endereço público, numa interface que não está em `KAMBA_IFS_PUBLICAS` | 2 |
| Outro Kubernetes, outro k3s, ou o `nftables.service` ligado | 1 |
| Uma soma que não bate certo | 1 |

## 4. O registo e as imagens próprias

Decisão do fundador de 2026-12-01: registo próprio num dos servidores, só na rede privada. Corre no `primeiro`,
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
lá está, e reinicia o registo. A pasta de junção volta a levar-se aos outros à mão.

## 5. A entrada e os discos

- **Entrada:** Traefik no servidor com `KAMBA_ENTRADA=sim`, numa só porta, que vem da configuração. O
  certificado pede-se por TLS-ALPN-01, que não precisa da porta do HTTP. Não tem credencial do cluster: a rota lê-a de
  um ficheiro. Encaminha o domínio para o `proxy-tls` da pilha (KAM-272), que decide que
  caminhos passam. Sem domínio não há rota nem pedido de certificado.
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

Precisa de Docker com cerca de 3 GiB livres. Só toca no que tem o prefixo `kam271-`, e o `kubectl` é sempre o de
dentro do nó. A saída da corrida está em [`../../../docs/evidencia/KAM-271.md`](../../../docs/evidencia/KAM-271.md).

Aos nós do ensaio, e só a eles, desliga-se o `fsync` do etcd: o disco partilhado do Docker demora mais de 1 s por
escrita e o etcd perdia o líder. Os servidores precisam de disco próprio e rápido.

Não prova os servidores verdadeiros, o disco deles, o domínio, uma cadeia de certificado pública nem um varrimento de portas vindo
da Internet. Esses critérios esperam pelos servidores do fundador.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro de 2026 | Primeira versão (KAM-271) | Executor do KAM-271 |
