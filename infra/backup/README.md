# A cópia de segurança da base: arquivo contínuo, cópias e restauro — KAM-079 e KAM-575

Fonte: [`../../docs/tecnica/09_Topologia_Operacao_Escala.md`](../../docs/tecnica/09_Topologia_Operacao_Escala.md) §8;
[`../../docs/tecnica/08_Seguranca_Conformidade.md`](../../docs/tecnica/08_Seguranca_Conformidade.md) §6, §11 e §13 N2.
Tickets: [KAM-079](../../specs/EPIC-08_Topologia_Operacao.md) e [KAM-575](../../specs/tickets/KAM-575.md). O que se
mediu: [`../../docs/evidencia/KAM-575.md`](../../docs/evidencia/KAM-575.md).

**Está escrito e ensaiado, e não corre em produção.** Falta o fornecedor em Angola (KAM-105) e a referência da
APD. Sem eles nada sai, os alertas tocam, e perder o servidor é perder os dados.

## Como funciona

```text
postgres     fecha um segmento por minuto  →  pousa-o em /arquivo/fila (entregar-ao-pgbackrest.sh)
copia-base   de 5 em 5 segundos            →  leva a fila ao destino, cifrada, e só depois apaga
             ao domingo e nos outros dias  →  cópia completa, cópia diferencial
             de 30 em 30 dias              →  repõe a última cópia numa pasta descartável e confere-a
```

- **A base não fala com a rede nem tem as credenciais da cópia.** Se o destino cair, ela continua.
- **A fila tem limite:** 8 GiB, ou 15% de disco livre. Acima disso os segmentos deitam-se fora, fica a marca
  `perdido`, e assim que o destino volta faz-se uma cópia incremental. Entre a perda e essa cópia não se
  consegue voltar a um instante. O alerta toca aos 5 minutos, muito antes.
- **Depois de a base reiniciar**, o `archive_timeout` só conta a partir do primeiro *checkpoint*, até 5 minutos depois.
  O `copia-base` fecha o segmento ele próprio, passados 90 s sem arquivo: 2 minutos e meio no pior caso.
- **Um restauro segue a linha temporal mais nova.** Se alguém volta à base antiga depois de a reposta ter copiado, o
  processo deixa de fazer cópias e o alerta toca. O `repor.py --linha` escolhe outra.
- **Depois de um restauro** a base escreve noutra linha temporal. O processo dá por isso, manda a história da
  linha para o destino e faz logo uma cópia completa.
- **Um restauro que não chega ao último segmento guardado falha**, mesmo que a base abra: para o PostgreSQL, um
  segmento estragado ou em falta é o fim do arquivo.
- **Tudo o que falha vê-se por uma idade que cresce** (`/metrics`, porta 8226): o último segmento, a última
  cópia, a última completa e o último restauro conferido.

| Ficheiro | O que é |
|---|---|
| [`cobertura.yaml`](cobertura.yaml) | A **fonte única** dos números: ciclo, retenção, RPO e RTO, alertas, o que está coberto, para onde pode sair |
| [`pgbackrest.conf`](pgbackrest.conf) | A configuração do pgBackRest, sem segredos |
| [`postgres-arquivo.conf`](postgres-arquivo.conf) | O que liga o arquivo no PostgreSQL, igual ao `command:` do compose de produção |
| [`entregar-ao-pgbackrest.sh`](entregar-ao-pgbackrest.sh) | O que o PostgreSQL corre por cada segmento |
| [`Dockerfile`](Dockerfile) | A imagem do `copia-base`. O pgBackRest compila-se do código publicado, com a soma fixada |
| [`repor.py`](repor.py) | O comando que repõe a base noutro servidor, ou que mostra o que o destino guarda (`--ver`) |
| [`repor_no_cluster.py`](repor_no_cluster.py) | O Pod que corre o `repor.py` no cluster |
| [`repetir_apagamentos_no_cluster.py`](repetir_apagamentos_no_cluster.py) | O Pod que repete os apagamentos a pedido depois de um restauro (KAM-576) |
| [`ensaio_da_copia.py`](ensaio_da_copia.py) | O ensaio inteiro contra um destino descartável, com cada avaria |

O processo é o `kamba_core/backup/`; o procedimento de restauro, o
[RB-K08](../../docs/runbooks/RB-K08-base-de-dados-e-restauro.md).

```bash
cd tools && python -m backup_lint --root .. lint       # os ficheiros acima concordam entre si?
cd tools && python -m backup_lint --root .. canario
python infra/backup/ensaio_da_copia.py                 # tudo, cerca de 15 minutos
python infra/backup/ensaio_da_copia.py --gib 20 --tempo  # só perder o servidor, com uma base grande
```

## O que se exige ao fornecedor

1. API S3, e outra empresa ou outro sítio que não o do servidor.
2. **Versões ligadas, com uma retenção de 35 dias que a nossa credencial não encurta** (*object lock* em modo
   *compliance*).
3. Que apague sozinho as versões **que já foram substituídas ou apagadas**, 35 dias depois de o serem. **Nunca as
   actuais:** há ficheiros que só se escrevem uma vez e fazem falta sempre, como o `archive.info`.
4. Uma credencial de escrita sem o direito de apagar versões (`s3:DeleteObjectVersion`) nem de mudar a retenção.
   Passados os 35 dias de um desses ficheiros, é só isto que o defende.
5. Uma credencial só de leitura, separada, para restaurar.

**Não serve uma credencial que não possa apagar nem substituir.** O pgBackRest substitui o índice e a ligação
`latest` no fim de cada cópia, e sem isso a cópia falha. Com versões, apagar só esconde: quem roubar a credencial
não alcança o que está guardado, e o `repor.py --destino-em` lê o destino como estava antes.

## Ligar em produção

1. O endereço em `KAMBA_COPIA_ENDPOINT`, e o mesmo nome em `../egress/copia-base.yaml` e
   `../egress/proxy-saida.yaml`. O do registo dos apagamentos (`KAMBA_COPIA_STORAGE_ENDPOINT`) vai também em
   `../egress/onboarding-lote.yaml`, e o fornecedor tem de aceitar escritas que pedem cifra AES256
   (`x-amz-server-side-encryption`): no ensaio, um destino sem chave de cifra recusou-as com 500.
2. `KAMBA_COPIA_BUCKET`, `KAMBA_COPIA_REGIAO` e `KAMBA_COPIA_APD_REF`. Sem a última o processo recusa enviar: em
   produção trata tudo como dados reais.
3. No cofre, `db_copia_password`, `backup_repo_cifra_passphrase` e `backup_repo_credenciais/escrita`, e a cópia
   da chave da cifra fora do cofre ([RB-K07](../../docs/runbooks/RB-K07-rotacao-de-segredos.md) §3.6).
4. O destino em `cobertura.yaml`, e o `obrigatorio_em: [prod]` nas três entradas de `ops/secrets-inventory.yaml`.
5. O ensaio com 20 GB contra o fornecedor verdadeiro: o débito da rede dele é o que falta medir.
