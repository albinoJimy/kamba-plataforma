# Ferramentas

| Ferramenta | O que faz | Dependências |
|---|---|---|
| [`lint_arch/`](lint_arch/) | Lista de bloqueio, convenções de commit, de ramo e de **título de PR**, estrutura da árvore | **Apenas biblioteca padrão do Python** |
| [`pip_lock.py`](pip_lock.py) | Gera `requirements/*.txt` com `--hash=sha256:` a partir dos `.in`, e verifica que o fecho está completo | Apenas biblioteca padrão |
| [`healthz_check.py`](healthz_check.py) | Sonda `/healthz` de cada serviço e valida contra o contrato | `jsonschema` (de `requirements/tools.txt`) |
| [`supply_chain/`](supply_chain/) | Imagens por *digest*, instalação só do *lockfile*, lista de saídas por serviço, registo de licenças por versão, quarentena do Renovate — e o canário que prova que cada uma morde (KAM-067; [`docs/supply-chain.md`](../docs/supply-chain.md)) | Apenas biblioteca padrão |
| [`release/`](release/) | O caminho de *release* dos gates 14 a 18: `release.lock`, imagem (14), guarda do *smoke* (15), aprovação (16), *rolling* e reversão (17), *tag* e *lint* do *pipeline* (18). Não ligado a portão nenhum (KAM-078; [`docs/runbooks/deploy-e-reversao.md`](../docs/runbooks/deploy-e-reversao.md)) | Apenas biblioteca padrão |
| [`env_dev/`](env_dev/) | O `.env` da pilha de desenvolvimento (KAM-264): `gerar.py` escreve o que falta com a forma certa, não altera o que lá esteja e nomeia o que não serve. A suite dele compara o `.env.example` com o compose de dev, o `db/ligacao.py` e o inventário, com canário; corre no gate 4, como todas as de `tools/` | Apenas biblioteca padrão |
| [`paridade/`](paridade/) | O que corre em `staging` e não em produção, e o contrário (KAM-428): compara serviços, redes, variáveis, subscrições, jobs e rotas, lidos dos ficheiros, com a tabela [`infra/paridade.yaml`](../infra/paridade.yaml), e acusa a diferença sem linha e a linha sem diferença. `make paridade`, e `make paridade-tabela` para a lista inteira. No gate 2, em aviso. O `make abertura` escreve o que se liga para a primeira loja, por ordem, e recusa uma combinação impossível (KAM-594); não corre em gate nenhum | Apenas biblioteca padrão |
| [`pagina_publica/`](pagina_publica/) | A página `/privacidade` de produção (KAM-593), escrita do texto `privacidade` de `gov/contratos/` e só quando há aprovação registada; sem ela apaga-se, e a borda responde 404. `make pagina-publica`. O ensaio dela, no gate 4, falha se a página e o texto em vigor discordarem | Apenas biblioteca padrão |
| [`borda/`](borda/) | A borda do *host* (KAM-077): a sonda de RTT por *handshake* TCP, o relatório p50/p95 que **recusa** sair sem 24 h medidas e a verificação que o recalcula das amostras; e a leitura das regras `nftables` do `host-base` contra uma lista fechada. Não tem regra própria em nenhum *gate*; a suite dela corre no gate 4, como todas as de `tools/` | Apenas biblioteca padrão |
| [`k3s_instalacao/`](k3s_instalacao/) | O k3s de `staging` (KAM-271): o comando que constrói as imagens próprias, as envia ao registo do cluster e escreve os *digests*, e a suite da instalação. Recusa qualquer ambiente que não seja `staging`. Não tem regra própria em nenhum *gate* | Apenas biblioteca padrão, `git` e `docker` |
| [`compra_real/`](compra_real/) | O guião da compra real com um telemóvel, em `staging` (KAM-281): a conferência de que nenhuma peça é emulada, a saúde da pilha em 10 minutos, a abertura e a medição de cada corrida (as leituras da base correm num `Job`, só de leitura), a classificação em verde, vermelho, inconclusivo ou inválido, e a exportação por um funil que recusa forma de telefone. O guião é [`docs/runbooks/compra-real-staging.md`](../docs/runbooks/compra-real-staging.md). Não ligado a portão nenhum | Apenas biblioteca padrão, e o `kubectl` |
| [`blocklist.yaml`](blocklist.yaml) | A lista de bloqueio, com ADR e evidência por entrada | — |
| [`conventions.json`](conventions.json) | As convenções do §5 do Engineering Standards, numa só definição | — |
| [`githooks/`](githooks/) | `commit-msg` e `pre-push` | Apenas Python |

## Porque é que o `lint_arch` não usa bibliotecas

A verificação da lista de bloqueio tem de poder correr **antes** de qualquer
`pnpm install` ou `pip install`. Um linter que precisasse de dependências
instaladas para dizer que uma dependência é proibida chegaria sempre tarde para o
caso que interessa: o pacote malicioso que corre no `postinstall`
(`docs/tecnica/08` §4.8; E4 §2.7). Por isso `make bootstrap` corre `make lint-arch`
como primeiro passo.

O custo é [`lint_arch/yamlmini.py`](lint_arch/yamlmini.py): um leitor de um
subconjunto estrito de YAML, que recusa em voz alta tudo o que não seja a forma
exacta do ficheiro de bloqueio. Está justificado em
[`docs/adr/ADR-L001-toolchain.md`](../docs/adr/ADR-L001-toolchain.md) §6.

## Correr à mão

```bash
python -m lint_arch all                 # lista de bloqueio + estrutura
python -m lint_arch deps                # só a lista de bloqueio
python -m lint_arch branch              # nome do ramo actual
python -m lint_arch commit-msg FICHEIRO # uma mensagem de commit
python -m lint_arch pr-title "TITULO"   # o título de um PR (ou $KAMBA_PR_TITLE)
python -m lint_arch pr-title-canario    # prova que o pr-title morde

python tools/pip_lock.py --check services/agr/requirements/runtime.in
python tools/healthz_check.py gwy=3000 agr=8000
```

Precisa de `tools/` no `PYTHONPATH` (o `Makefile` põe-no lá; os hooks também).

Códigos de saída: `0` conforme, `1` achados, `2` erro de configuração. A
distinção importa — um ficheiro de bloqueio malformado não pode parecer um
repositório limpo.

## Testes

```bash
make test-py
```

44 casos, dos quais as nove *fixtures* que o KAM-001 exige: sete de bloqueio (uma
por entrada da lista) e duas de passagem. As de passagem valem tanto como as
outras — um linter que bloqueia tudo satisfaz as sete primeiras e não serve para
nada.
