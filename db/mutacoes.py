"""Prova por mutacao dos gates verificados por suite, uma alteracao por execucao.

    python db/mutacoes.py [python] [filtro] [--fatia i/n]

Comecou nos gates de base de dados (6 e 8) e e ainda ai que esta a maior parte
da lista; desde o KAM-131 corre tambem as duas baterias do **gate 9**, que nao
levantam base de dados nenhuma (`SUITES_DE_TOOLS`).

O primeiro argumento e o Python que tem as dependencias das migracoes (por
omissao, o que corre este ficheiro). O segundo filtra: o nome de uma suite
(`tests`, `tests_identidade`, `tests_isolamento`, `tests_eventos_consumo`,
`tests_ten`, `gate9`, `gate9_ci`), o nome exacto de uma mutacao, ou um
**excerto** do nome (`guarda:`, `resolvedor`, `downgrade da 0002`,
`identidade:`, `revisao 0007:`, `KAM-131`), sensivel a maiusculas.

As mutacoes de `tests_identidade` (KAM-008) alteram o modulo TypeScript de
`packages/core-ts`, que a copia passa a levar. Os `node_modules` **nao** vao na
copia: a suite vai busca-los a este repositorio (`KAMBA_RAIZ_NODE_MODULES`), pelo
que e preciso te-los instalados aqui (`pnpm install --frozen-lockfile`).

**Quando basta o filtro, e quando nao.** Quem so **acrescenta** mutacoes e
testes corre as novas. A lista inteira corre-se sempre que o diff toque num
teste que ja la estava **ou num ficheiro que alguma mutacao altera** (as
revisoes, `rls.py`, `bootstrap.py`, `fluxo_piloto.py`, os *helpers*, o
catalogo): uma mutacao antiga deixa de valer quando o codigo mutado muda.

    python db/mutacoes.py --aplicaveis

confirma, sem Docker e em segundos, que o texto de **todas** as mutacoes ainda
existe exactamente uma vez no ficheiro alvo. Corre-se sempre, mesmo quando se
filtra: e o que apanha uma mutacao antiga que deixou de se aplicar.

As mutacoes correm **em paralelo** — cada uma levanta o seu proprio PostgreSQL
descartavel, numa porta escolhida pelo Docker, pelo que nao se pisam. O numero
de execucoes simultaneas vem de `KAMBA_MUTACOES_PARALELO` (por omissao 8; `1`
repoe a execucao em serie). A ordem do relatorio e a da lista, nao a de chegada.

Paralelismo tem um preco, e esta pago: com a maquina a esgotar ligacoes ou a
esperar por um trinco, a suite falha por **carga** e nao por a mutacao ter sido
apanhada. Uma falha dessas contava como «apanhada» e dava a prova por feita sem
nenhum teste ter mordido. `SINAIS_DE_CARGA` nomeia-as, e cada uma conta como
`PROVA INVALIDA` — que faz o corredor sair diferente de zero, como uma
sobrevivente. Subir o paralelismo nunca pode tornar a prova mais facil.

`--fatia i/n` corre so a i-esima de n fatias da lista escolhida. E o que torna a
prova completa viavel fora desta maquina: a tarefa nocturna do GitHub
(`.github/workflows/mutacoes.yaml`) reparte a lista por varios *runners*, cada
um com a sua fatia, em vez de uma execucao de horas num so. Uma fatia vazia e
erro, nao uma fatia limpa.

Um teste que passa nao prova que morde. Isto prova: copia `db/` e
`libs/py-core/` para um directorio temporario, aplica **uma** alteracao
deliberadamente errada, corre o gate 8 nessa copia e exige que ele falhe. O
repositorio nao e tocado.

Nao faz parte do gate: e uma execucao da suite por mutacao. Corre-se
quando se mexe nos testes do gate 8 ou na revisao, e o resultado regista-se no
bloco do ticket. Uma mutacao que **sobreviva** e um teste em falta — e foi
assim que esta lista nasceu: a revisao adversarial do KAM-003 mostrou cinco
alteracoes que deixavam os 75 testes de entao verdes (`GRANT kamba_batch TO
kamba_app`, `ON DELETE CASCADE`, `NOT NULL` retirado, privilegios por omissao,
uma coluna de contacto em claro). Estao todas aqui, e sao todas apanhadas.

Uma mutacao cujo texto ja nao exista no ficheiro reporta `MUTACAO NAO
APLICAVEL` e conta como falha: uma lista de mutacoes que deixou de se aplicar e
uma prova que deixou de provar.
"""
import concurrent.futures
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
#: O Python que corre o gate na copia. `main()` substitui-o pelo do argumento.
PY = sys.executable
REV = "db/migrations/versions/0001_schema_platform.py"
GUARDA = "libs/py-core/src/kamba_core/fluxo_piloto.py"
BOOT = "db/bootstrap.py"
RLS = "db/rls.py"
REV2 = "db/migrations/versions/0002_rls_por_tenant.py"
GUARD_PY = "libs/py-core/src/kamba_core/tenant_guard/__init__.py"
#: KAM-163: a bateria de unidade da guarda, em `libs/py-core/tests`, sem base de
#: dados. A chave do registo de transaccoes e interna ao modulo — nenhuma
#: ligacao e aberta para a provar —, e a suite de isolamento (gate 6) nao a ve:
#: com a chave de volta ao `id(conexao)` o comportamento contra um PostgreSQL
#: real e o mesmo. Quem mede e o ensaio de reutilizacao de endereco.
#:
#: shortcut: esta suite cai no caminho de copia **completo** do `_copiar` —
#: `db/`, `services/agr`, `packages/`, `canon/`, `registry/`, `contratos/` — e
#: precisa de `libs/py-core`, de `packages/core-ts/src/tenant_guard/index.ts`
#: (a paridade) e das duas listas de `requirements` (a `pg8000`). As suites de
#: `tools/` tem receita propria pela razao escrita no `_copiar` — «cada mutacao
#: pagava megabytes de copia para nada» —, e esta e uma excepcao declarada a
#: essa regra. Limite: vale enquanto for **uma** mutacao. Reve-se quando a
#: `pycore_unit` passar de tres mutacoes, ou quando alguem acrescentar uma
#: bateria ao `MODULOS_DO_PYCORE_UNIT` — que e tambem a altura de lhe dar a
#: guarda que o `test_cada_suite_de_tools_corre_verde_so_com_o_que_a_receita_copia`
#: da as de `tools/`, e que esta ainda nao tem. Apanhado pela revisao
#: adversarial do KAM-163.
PYCORE_UNIT = "pycore_unit"
CATALOGO = "db/tests_isolamento/catalogo.py"
ISOLAMENTO = "tests_isolamento"
# ------------------------------------------------------------------- KAM-066
#: O *harness* de isolamento cruzado: a maquina que recusa a ausencia de um
#: teste. Cada mutacao daqui apaga **uma** verificacao dele, e o que tem de a
#: matar sao as baterias de `tools/isolamento/tests`.
ISOLAMENTO_UNIT = "isolamento_unit"
ISO_ENUM = "tools/isolamento/enumeracao.py"
ISO_CASOS = "tools/isolamento/casos.py"
ISO_LINTS = "tools/isolamento/lints.py"
ISO_ORACULO = "tools/isolamento/oraculo.py"
ISO_C01 = "tools/isolamento/baterias/c01_contacto.py"
ISO_TEXTO = "tools/isolamento/texto.py"
COM_API_INTERNA = "services/com/src/api/interna.ts"
COM_CONSULTAS_PRODUTOS = "services/com/src/produtos/consultas.ts"
COM_PRODUTOS_TS = "services/com/src/produtos/produtos.ts"
#: A leitura da referencia que o AGR manda ao cliente (KAM-284).
COM_REFERENCIA = "services/com/src/payments/referencia_ao_cliente.ts"
COMPROVATIVO_NO_AGR = "services/agr/src/kamba_agr/tls/comprovativo.py"
REV3 = "db/migrations/versions/0003_identidade_de_contacto.py"
IDENTIDADE = "tests_identidade"
ID_CHAVES = "packages/core-ts/src/identity/chaves.ts"
ID_CRIPTO = "packages/core-ts/src/identity/cripto.ts"
ID_SQL = "packages/core-ts/src/identity/consultas.ts"
ID_SERVICO = "packages/core-ts/src/identity/contactos.ts"
ID_SUITE = "db/tests_identidade/test_modulo_de_identidade.py"
# ------------------------------------------------------------------- KAM-131
HIST = "tools/scan_secrets/historia.py"
SEC_CLI = "tools/scan_secrets/cli.py"
CI_YAML = ".github/workflows/ci.yaml"
MAKEFILE = "Makefile"
GATE9 = "gate9"
GATE9_CI = "gate9_ci"
#: KAM-028: a bateria do *lint* dos esquemas de tool, no mesmo pacote que o
#: `GATE9_CI` e noutro ficheiro — as duas medem coisas diferentes do `lint_arch`.
TOOL_SCHEMA = "lint_tool_schema"
#: KAM-158: o varredor das contagens em prosa. Corre-se `test_scan.py` e nao a
#: bateria inteira: o `test_cli.py` tem um caso que afirma sobre o repositorio.
CONTAGENS = "contagens"
#: KAM-030.
LLM_CONFIG = "llm_config"
PIP_NA_BUILD = "lint_pip_na_build"
COSIGN = "cosign"

#: As baterias de `tools/` que esta prova sabe correr: `(pacote, padrao)`.
#: Nao levantam base de dados nenhuma — o gate 9 nao tem base de dados — e por
#: isso correm em segundos.
#:
#: Corre-se o ficheiro de testes do ticket e nao a bateria inteira do pacote: as
#: outras baterias de `tools/` afirmam coisas sobre o **repositorio** (a arvore
#: seguida pelo git, a estrutura de pastas) que a copia nao e, e uma linha de
#: base vermelha nao prova nada.
#: KAM-007: o gate 7 dos contratos de evento. Corre a bateria **inteira** — ao
#: contrario das outras tres — porque nenhum dos seus ficheiros afirma coisas
#: sobre a arvore seguida pelo git: o `test_catalogo_e_cli.py` le
#: `contratos/eventos/`, que a copia leva.
CONTRATOS = "contratos"

SUITES_DE_TOOLS = {
    GATE9: ("scan_secrets", "test_historia.py"),
    GATE9_CI: ("lint_arch", "test_ci_gate9.py"),
    # KAM-028: a bateria do *lint* dos esquemas de tool. Entrada propria e nao
    # a do `GATE9_CI` porque essa corre **um** ficheiro, e as duas medem coisas
    # diferentes do mesmo pacote.
    TOOL_SCHEMA: ("lint_arch", "test_tool_schema.py"),
    CONTAGENS: ("lint_contagens", "test_scan.py"),
    CONTRATOS: ("contract_diff", "test_*.py"),
    # KAM-030: o gerador da configuracao do proxy, o leitor de `RUN pip install`
    # dos Dockerfiles e a escolha da forma do `cosign verify`. Entradas proprias
    # e nao a do `GATE9_CI`, pela razao que o KAM-028 escreveu para o
    # `TOOL_SCHEMA`: essa corre **um** ficheiro, e estas medem coisas diferentes
    # de pacotes diferentes.
    LLM_CONFIG: ("llm_config", "test_llm_config.py"),
    PIP_NA_BUILD: ("lint_arch", "test_pip_na_build.py"),
    COSIGN: ("supply_chain", "test_cosign.py"),
    # KAM-066: as baterias de unidade do *harness* de isolamento cruzado.
    # Correm sem base de dados — a enumeracao, a cobertura, o *lint* do `SET
    # LOCAL` e o oraculo leem ficheiros —, e e por isso que as mutacoes do
    # *harness* nao pagam um contentor cada. Os casos que precisam de
    # PostgreSQL mutam-se com a suite `tests_isolamento`.
    ISOLAMENTO_UNIT: ("isolamento", "test_*.py"),
}
#: O leitor de YAML (KAM-136). As duas suites leem por ele as listas de
#: excepcoes de `ci/` e o limiar do estrato `critico`.
CONT_SCAN = "tools/lint_contagens/scan.py"
#: KAM-007: os modulos do gate 7 e um dos contratos, para as mutacoes morderem
#: tanto no classificador como no que ele le.
CD_DIFF = "tools/contract_diff/diff.py"
CD_PII = "tools/contract_diff/pii.py"
CD_GERAR = "tools/contract_diff/gerar.py"
CD_EXEMPLOS = "tools/contract_diff/exemplos.py"
CONTRATO_PAY_MANUAL = "contratos/eventos/payment.manual_confirmed/v1.schema.json"
CONTRATO_ORDER_PAID = "contratos/eventos/order.paid/v1.schema.json"
KYAML = "tools/kamba_yaml.py"
#: KAM-005: a revisao do outbox e os modulos de eventos em TypeScript.
REV4 = "db/migrations/versions/0004_outbox_e_eventos.py"
EVENTOS = "tests_eventos"
EV_ENVELOPE = "packages/core-ts/src/eventos/envelope.ts"
EV_PII = "packages/core-ts/src/eventos/pii.ts"
EV_PARTICAO = "packages/core-ts/src/eventos/particao.ts"
EV_CONSULTAS = "packages/core-ts/src/eventos/consultas.ts"
EV_PUBLICADOR = "packages/core-ts/src/eventos/publicador.ts"
EV_FILAS = "packages/core-ts/src/eventos/filas_bullmq.ts"
#: KAM-006: a revisao do consumo e da DLQ, e os modulos do consumidor.
REV5 = "db/migrations/versions/0005_consumo_dlq.py"
CONSUMO = "tests_eventos_consumo"
EV_CONSUMO = "packages/core-ts/src/eventos/consumo.ts"
EV_TRABALHO = "packages/core-ts/src/eventos/trabalho.ts"
EV_DLQ = "packages/core-ts/src/eventos/dlq.ts"
EV_CONSULTAS_CONSUMO = "packages/core-ts/src/eventos/consultas_consumo.ts"
EV_RECON = "packages/core-ts/src/eventos/reconciliador.ts"
EV_TRABALHADOR = "packages/core-ts/src/eventos/trabalhador_bullmq.ts"
EV_ACCOES = "packages/core-ts/src/eventos/accoes.ts"
#: KAM-012: a revisao do registo de auditoria e o verificador da cadeia.
#:
#: As mutacoes da cadeia correm contra a suite `tests`, e **nao** contra a de
#: carga: as mil insercoes concorrentes custam meio minuto cada, e uma mutacao
#: que a cadeia partida ja faz falhar em `tests` nao precisa de as pagar. A de
#: carga existe para provar a concorrencia uma vez, no gate.
REV6 = "db/migrations/versions/0006_audit_log.py"
#: KAM-053: o ledger de pagamentos. A revisao, e a suite que a prova.
REV29 = "db/migrations/versions/0029_ledger_de_pagamentos.py"
#: KAM-044: as encomendas. A revisao, e a suite que a prova.
REV30 = "db/migrations/versions/0030_encomendas_e_estados.py"
#: KAM-176: o *trigger* por instrucao do registo passa a cobrir o `UPDATE`.
#: A `0046` recriou a guarda do `estado` da `0030`: e nela que a regra corre.
REV_ESTADOS_ADICIONAIS = "db/migrations/versions/0046_estados_adicionais_da_encomenda.py"
REV31 = "db/migrations/versions/0031_registo_sem_mutacao_sem_linhas.py"
#: KAM-055: as FK de `order_id`, o mapa do *outbox* e o `payload` do contrato.
REV35 = "db/migrations/versions/0035_payment_order_fks.py"
#: KAM-069: os destinos de transferencia e a vista de auditoria. **Era a `0035`
#: neste ramo**; o KAM-055 fundiu primeiro e a renumeracao fez-se na
#: integracao, que e a regra — um ramo nao reserva a linha de revisoes para
#: outro, e renumerar em antecipacao cria o defeito que evita.
REV36 = "db/migrations/versions/0036_destinos_de_transferencia.py"
#: KAM-051: o contrato de leitura da oferta viva. **Era a `0037` neste ramo** e
#: pode ter de renumerar na integracao, pela regra que a nota da `0036` escreve:
#: um ramo nao reserva a linha de revisoes para outro.
REV37 = "db/migrations/versions/0037_oferta_viva.py"
#: A suite do preco opaco (KAM-043), que e onde a `v_oferta_viva` se prova: e a
#: mais **estreita** que ja tem a `offer_terms` semeada e confirmada, as
#: ligacoes de `kamba_app` por tenant e o `cursor_app` sem contexto. Uma suite
#: propria custava relogio por cada mutacao e uma segunda linha no `correr_suite`
#: e no `Makefile` — e uma suite fora dessa lista nunca corre no CI, em silencio.
PRODUTOS = "tests_produtos"
#: KAM-070: os direitos do titular — o pedido e o ledger de apagamentos.
#:
#: **As oito mutacoes desta revisao morrem todas em `tests`**, e nao numa suite
#: de esquema propria como as da `0036`: o que elas atacam sao as listas
#: fechadas do *gate* 8 — o inventario de colunas, a lista de restricoes por
#: nome, a dos indices parciais, a matriz de privilegios e a matriz por coluna.
#: E deliberado, e e a propria licao do ticket: uma tabela nova custou
#: **dezassete** listas fechadas — o KAM-069 tinha contado onze, e as seis que
#: faltavam estao nomeadas no bloco —, e uma mutacao que nenhuma delas apanhe e
#: uma lista por propagar.
REV38 = "db/migrations/versions/0038_direitos_do_titular.py"
#: KAM-060: a porta de escrita dos sinais de anomalia. A `0039` **medida e nao
#: reservada**: a cabeca da cadeia na `publico/main` (`77a579bd`) e a `0038`, e o
#: numero veio do fundador depois de o #158 fundir. Tinha sido escrita como
#: `0037_escritor_de_sinais_PROVISORIO.py` enquanto havia duas `0037` abertas —
#: renumerar foi tres linhas e esta constante, e o `--aplicaveis` apanha quem se
#: esqueca dela: uma mutacao cujo alvo nao existe nao mede nada.
REV_SINAIS = "db/migrations/versions/0039_escritor_de_sinais_de_anomalia.py"
#: KAM-197: a porta que abre a `refund_cases` a partir de um pedido, e o
#: `pagamento_duplicado` no mapa do *outbox*. **Numero provisorio** (`0051`): o
#: final da-o quem integra, e esta constante muda com ele — o `--aplicaveis`
#: apanha quem se esqueca dela.
REV_REEMBOLSOS = "db/migrations/versions/0051_casos_de_reembolso_pelo_pay.py"
#: KAM-059: o billing da plataforma, `0055` sobre a `0054` do KAM-120 (ordem da
#: fila). Se o numero mudar, esta constante muda com ele.
REV_BILLING = "db/migrations/versions/0055_billing_da_plataforma.py"
#: KAM-092: os gates de activacao, as transicoes do tenant e o agregador.
#: `0058`, sobre a `0057` do KAM-124 (ordem da fila). Se o numero mudar, esta
#: constante muda com ele.
REV_TENANT = "db/migrations/versions/0058_eventos_do_tenant.py"
#: KAM-090: o aceite contratual versionado e o gate de activacao.
REV40 = "db/migrations/versions/0040_aceite_contratual.py"
#: KAM-071: o registo da purga e as duas accoes do hold. O numero e o que a fila
#: deu (`0042`): se mudar, muda esta constante e o nome do ficheiro, e o
#: `--aplicaveis` apanha quem se esqueca dela.
REV42 = "db/migrations/versions/0042_retencao_e_purga.py"
REV_FICHAS_JUNTAS = "db/migrations/versions/0200_fichas_do_mesmo_cliente.py"
REV_PASSAR = 'db/migrations/versions/0205_trocar_a_cifra_do_registo.py'
REV_AUDITORIA_VENCIDA = "db/migrations/versions/0201_o_lote_apaga_a_tool_audit_vencida.py"
#: KAM-061: o indice de pesquisa. O DDL e a funcao vivem no modulo auxiliar e nao
#: na revisao (`0045`), pelo que e ele o alvo; a revisao so chama `criar()`.
INDICE = "db/indice.py"
IDX_PESQUISA = "libs/py-core/src/kamba_core/idx/pesquisa.py"
IDX_LEXICO = "libs/py-core/src/kamba_core/idx/lexico.py"
IDX_DESCRICAO = "libs/py-core/src/kamba_core/idx/descricao.py"
IDX_USOS = "libs/py-core/src/kamba_core/idx/usos.py"
IDX_AJUDA = "libs/py-core/src/kamba_core/idx/ajuda.py"
IDX_SUGESTOES = "libs/py-core/src/kamba_core/idx/sugestoes.py"
IDX_CONSUMIDOR = "libs/py-core/src/kamba_core/idx/consumidor.py"
LOTE_APAGAR = 'services/onboarding-web/src/lote/apagamentos.ts'
LOTE_COPIA = "services/onboarding-web/src/lote/copia_dos_dados.ts"
LOTE_REAPLICAR = 'services/onboarding-web/src/reaplicar_apagamentos.ts'
PASSAR_CHAVES = 'services/onboarding-web/src/passar_chaves.ts'
PASSAR_GUARDADOS = 'packages/core-ts/src/keyring/guardados.ts'
PASSAR_CONTACTOS = 'packages/core-ts/src/identity/contactos.ts'
PASSAR_CONSULTAS = 'packages/core-ts/src/identity/consultas.ts'
RET_JOBS = "libs/py-core/src/kamba_core/retencao/jobs.py"
RET_HOLD = "libs/py-core/src/kamba_core/retencao/hold.py"
RET_POLITICA = "libs/py-core/src/kamba_core/retencao/politica.py"
PARTICOES = "db/particoes.py"
#: KAM-087: o caso de onboarding e o KYC K1. O SQL das tabelas vive no modulo
#: auxiliar e o das consultas no TypeScript, que a suite executa tal como esta.
KYC_DDL = "db/kyc.py"
KYC_SQL = "packages/core-ts/src/kyc/sql.ts"
#: KAM-088: a decisao de screening. O DDL vive na revisao; as consultas no
#: TypeScript, que a suite executa tal como esta.
REV44 = "db/migrations/versions/0044_screening_de_categorias.py"
SCREENING_SQL = "packages/core-ts/src/screening/sql.ts"
REV48 = "db/migrations/versions/0048_fila_de_revisao.py"
REVISAO_SQL = "packages/core-ts/src/revisao/sql.ts"


def _revisao_por_glob(padrao: str) -> str:
    """O caminho relativo da **unica** revisao que casa com o padrao.

    Para as revisoes cujo numero e provisorio e so a integracao fixa (quem funde
    em segundo renumera): um literal aqui ficava a apontar para um ficheiro que
    deixou de existir. Sem nenhuma, ou com mais de uma, devolve o proprio
    padrao, que nao e ficheiro nenhum: o `--aplicaveis` acusa-o em vez de a
    prova correr contra a revisao errada.
    """
    achadas = sorted((RAIZ / "db" / "migrations" / "versions").glob(padrao))
    if len(achadas) != 1:
        return f"db/migrations/versions/{padrao}"
    return achadas[0].relative_to(RAIZ).as_posix()


def _ultima_revisao_com(marca: str) -> str:
    """A ultima revisao que traz `marca`: a que esta em vigor quando varias trocam a mesma coisa.

    Uma mutacao numa revisao que outra ja substituiu nao muda nada, e sobrevive de noite: aconteceu ao
    dominio da accao do registo a cada revisao nova (a ultima, a noite de 2026-12-26). A marca e o nome do
    que se troca, e nao o texto a mudar: se a nova o escrever de outra maneira, o `--aplicaveis` acusa-o no
    PR dela, e nao na manha seguinte.
    """
    achadas = [
        r for r in sorted((RAIZ / "db" / "migrations" / "versions").glob("[0-9]*.py"))
        if marca in r.read_text(encoding="utf-8")
    ]
    return achadas[-1].relative_to(RAIZ).as_posix() if achadas else f"nenhuma revisao com {marca.strip()!r}"


#: KAM-049: a revisao do Catalogo AI, descoberta pelo *glob* e nao pelo numero,
#: que e provisorio. O ensaio que a prova (`db/tests/test_catalogo_ai_schema.py`)
#: descobre-a pelo mesmo padrao.
REV_CATALOGO_AI = _revisao_por_glob("*_catalogo_ai.py")
#: KAM-491: a forma do numero de um pedido novo. O numero (`0138`) e provisorio.
REV_NUMERO_DO_PEDIDO = _revisao_por_glob("*_numero_sem_forma_de_cartao.py")
#: KAM-097: os sinais e a escada de sancoes de T&S, descoberta pelo *glob* e nao
#: pelo numero (`0056`), que a fila pode mudar. O ensaio que a prova
#: (`db/tests/test_trust_schema.py`) descobre-a pelo mesmo padrao.
REV_TRUST = _revisao_por_glob("*_trust_e_sancoes.py")
#: Trocou os `CHECK` do tipo de sinal da `REV_TRUST`, com `NO FORCE` a volta.
REV_CORRELACAO = _revisao_por_glob("*_correlacao_entre_tenants.py")
#: KAM-120: a revisao da Foto de produtos, pela razao da do Catalogo AI. O
#: ensaio que a prova (`db/tests/test_foto_schema.py`) descobre-a pelo mesmo
#: padrao.
REV_FOTO = _revisao_por_glob("*_foto_de_produtos.py")
#: KAM-195: a revisao da finalidade do screening, pela razao da da Foto — o
#: numero (`0069`) e o da fila de integracao. O ensaio que a prova e o
#: `db/tests/test_finalidade_do_screening_schema.py`.
REV_FINALIDADE_DO_SCREENING = _revisao_por_glob("*_finalidade_do_screening.py")
#: KAM-230: a revisao da finalidade das condicoes, pela mesma razao — o numero
#: (`0078`) e o da fila de integracao. O ensaio que a prova e o
#: `db/tests/test_finalidade_das_condicoes_schema.py`.
REV_FINALIDADE_DAS_CONDICOES = _revisao_por_glob("*_finalidade_das_condicoes.py")
REV_SOCIAL_DO_DONO = _revisao_por_glob("*_social_do_dono.py")
#: KAM-122: a revisao da arte e da aprovacao do social, pela mesma razao — o
#: numero (`0085`) e o da fila de integracao. O ensaio que a prova e o
#: `db/tests/test_arte_e_aprovacao_do_social_schema.py`.
REV_ARTE_E_APROVACAO_DO_SOCIAL = _revisao_por_glob("*_arte_e_aprovacao_do_social.py")
#: KAM-095: a revisao da lista de espera, pela razao da do Catalogo AI — o
#: numero (`0059`) e provisorio. O ensaio que a prova e o
#: `db/tests/test_lista_espera_schema.py`.
REV_LISTA_DE_ESPERA = _revisao_por_glob("*_lista_de_espera.py")
#: KAM-058: a revisao da regua de cobranca, pela razao da do Catalogo AI — o
#: numero e provisorio. O ensaio que a prova e o
#: `db/tests_pagamentos/test_regua_de_cobranca.py`.
REV_REGUA = _revisao_por_glob("*_regua_de_cobranca.py")
#: KAM-058: o motor da regua. So o `tests_bd/regua.bd.test.ts` (suite
#: `tests_lote`) o corre contra a base.
REGUA_TS = "packages/core-ts/src/pagamentos/regua.ts"
#: KAM-117: a revisao dos KPIs de churn, pela razao da do Catalogo AI — o numero
#: (`0063`) e provisorio. O ensaio que a prova e o
#: `db/tests/test_kpis_churn_schema.py`.
REV_KPIS_DE_CHURN = _revisao_por_glob("*_kpis_de_churn.py")
#: KAM-094: a revisao do catalogo minimo e do teste ponta a ponta, pela razao da
#: do Catalogo AI — o numero e provisorio. O ensaio que a prova e o
#: `db/tests/test_catalogo_minimo_schema.py`.
REV_CATALOGO_MINIMO = _revisao_por_glob("*_catalogo_minimo_e_teste.py")
#: KAM-094: o SQL das tentativas do teste, que o mesmo ensaio executa.
ACTIVACAO_SQL = "packages/core-ts/src/activacao/sql.ts"
#: KAM-202: a revisao da publicacao segura e do teste em producao, pela razao da
#: do Catalogo AI — o numero e da fila. O ensaio que a prova e o
#: `db/tests/test_publicacao_segura_schema.py`, que tambem executa o SQL dos
#: quatro ficheiros seguintes.
REV_PUBLICACAO_SEGURA = _revisao_por_glob("*_publicacao_segura_e_teste_em_producao.py")
OBSERVADOR_SQL = "packages/core-ts/src/activacao/observador_sql.ts"
GOLDEN_CANDIDATOS = "db/golden_candidates.py"
CHURN_PY = "libs/py-core/src/kamba_core/kpis/churn.py"
TRUST_SQL = "packages/core-ts/src/trust/sql.ts"
#: KAM-095: o adaptador SQL da lista. A tranca vive no `emTransaccao`, e so a
#: bateria `tests_bd/capacidade.bd.test.ts` (suite `tests_lote`) o corre.
CAPACIDADE_SQL = "packages/core-ts/src/capacidade/sql.ts"
#: KAM-096: a revisao da confianca gradual, pela razao da do Catalogo AI — o
#: numero (`0065`) e da integracao. Os ensaios que a provam sao o
#: `db/tests/test_confianca_schema.py`, o
#: `db/tests_pagamentos/test_tecto_de_confianca.py` e o
#: `db/tests_lote/test_confianca_concorrencia.py`.
REV_CONFIANCA = _revisao_por_glob("*_confianca_gradual.py")
#: KAM-098: a revisao do off-boarding, pela razao da do Catalogo AI — o numero
#: (`0068`, sobre a `0067` do KAM-200) fixou-o a integracao. O ensaio que a prova e o
#: `db/tests/test_offboarding.py`, e o fim-a-fim do CHR o
#: `packages/core-ts/tests_bd/chr.bd.test.ts` (suite `tests_chr`).
REV_OFFBOARDING = _revisao_por_glob("*_offboarding.py")

#: KAM-118: a revisao do canal do dono, pela razao da do Catalogo AI — o numero
#: (`0070`, sobre a `0069` do KAM-195) fixou-o a integracao. O ensaio que a
#: prova e o `db/tests/test_canal_do_dono_schema.py`.
#: A porta que ela criou foi largada e recriada pela `REV_CANAL_GUARDADO`.
REV_CANAL_DO_DONO = _revisao_por_glob("*_canal_do_dono.py")
REV_CANAL_GUARDADO = _revisao_por_glob("*_canal_do_dono_guardado.py")
#: KAM-425: a revisao das definicoes da loja. O ensaio que a prova e o
#: `db/tests/test_definicoes_da_loja_schema.py`.
#: E, enquanto for a ultima a trocar o `CHECK` da accao do `audit_log`, leva as
#: mutacoes desse dominio: numa revisao substituida nao mudam nada (KAM-143).
REV_DEFINICOES_DA_LOJA = _revisao_por_glob("*_definicoes_da_loja.py")
REV_ZONAS_DE_ENTREGA = _revisao_por_glob("*_zonas_de_entrega.py")
REV_PONTOS_DE_LEVANTAMENTO = _revisao_por_glob("*_pontos_de_levantamento.py")
REV_DIAS_MARCADOS = _revisao_por_glob("*_dias_marcados.py")
REV_MEIO_DE_PAGAMENTO = _revisao_por_glob("*_meio_de_pagamento.py")
REV_DEVOLUCOES = _revisao_por_glob("*_devolucoes_e_extracto.py")
#: KAM-394: a ultima a trocar o `CHECK` da accao do `audit_log`, e por isso leva as mutacoes
#: desse dominio.
REV_DA_ACCAO = _ultima_revisao_com("audit_log_action")
#: KAM-456: a coluna do codigo da ultima falha, por *glob* pela mesma razao.
REV_ULTIMA_FALHA = _revisao_por_glob("*_ultima_falha_na_dlq.py")
FALHA_PY = "libs/py-core/src/kamba_core/eventos/falha.py"
FALHA_TS = "packages/core-ts/src/eventos/falha.ts"
IDX_ENTREGA = "libs/py-core/src/kamba_core/idx/entrega.py"
REV_SUBSCRICAO_DESDE = "db/migrations/versions/0131_subscricao_desde.py"
#: KAM-438: a fila dos lembretes, pela mesma razao: o numero (`0113`) e provisorio. Os
#: ensaios sao o `tests/test_fila_de_lembretes_schema.py` e o `tests_servicos/test_lembretes.py`.
REV_FILA_DE_LEMBRETES = _revisao_por_glob("*_fila_de_lembretes.py")
LEMBRETES = "services/com/src/lembretes"
#: KAM-393: o carrinho guardado. O numero da revisao e provisorio, como o da fila.
REV_CARRINHOS_GUARDADOS = _revisao_por_glob("*_carrinhos_guardados.py")
CARRINHOS = "services/com/src/carrinhos"
GUARDADO_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/guardado.py"
CLIENTES = "services/com/src/clientes"
DADOS_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/identificacao.py"
#: KAM-395: a morada de entrega, com o numero provisorio como as de cima.
REV_MORADAS = _revisao_por_glob("*_moradas_de_entrega.py")
MORADAS = "services/com/src/moradas"
ENTREGA_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/entrega.py"
#: KAM-401: o numerario recebido. O numero da revisao e provisorio, como o da fila.
REV_NUMERARIO = _revisao_por_glob("*_numerario_recebido.py")
#: KAM-403: o pagamento recusado, em parte ou sem resposta.
REV_INCOMPLETOS = _revisao_por_glob("*_pagamentos_incompletos.py")
AGR_POR_CONCLUIR = "services/agr/src/kamba_agr/pagamento_por_concluir.py"
#: KAM-398: o prazo para pagar e o pedido refeito. O numero da revisao tambem e provisorio.
REV_PRAZO_DA_RESERVA = _revisao_por_glob("*_prazo_da_reserva.py")
#: KAM-416: em que ponto esta a venda. O numero da revisao tambem e provisorio.
REV_ESTADO_DA_VENDA = _revisao_por_glob("*_estado_da_venda.py")
ESTADO_DA_VENDA_NO_TLS = "services/agr/src/kamba_agr/tls/estado_da_venda.py"
ESTADO_DA_VENDA_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/estado_da_venda.py"
#: KAM-388: a ficha do produto. O numero da revisao tambem e provisorio.
REV_FICHA_DO_PRODUTO = _revisao_por_glob("*_ficha_do_produto.py")
FICHA_NO_COM = "services/com/src/produtos/ficha.ts"
REV_FICHA_POR_CORRIGIR = _revisao_por_glob("*_ficha_por_corrigir.py")
#: KAM-503: o nome que espera por uma pessoa. O numero da revisao e provisorio.
REV_CONTRATOS = "db/migrations/versions/0187_publicar_contratos.py"
REV_AUTORIZACAO_DA_APD = _revisao_por_glob("*_autorizacao_da_apd.py")
#: A ultima a recriar a `v_transfer_audit`: quem a recriar outra vez leva as mutacoes dela.
REV_DA_TRANSFERENCIA = _ultima_revisao_com("v_transfer_audit")
#: KAM-556: o dono sem o telemovel. O numero da revisao e provisorio.
REV_DONO_SEM_TELEMOVEL = _revisao_por_glob("*_dono_sem_telemovel.py")
REV_ENTRADA_DO_DONO = "db/migrations/versions/0186_entrada_do_dono_novo.py"
REV_REVER_NOMES = "db/migrations/versions/0151_rever_nomes.py"
#: KAM-529: a limitacao que uma pessoa decide. O numero da revisao e provisorio.
REV_MENSAGEM_DA_PASSAGEM = "db/migrations/versions/0175_mensagem_da_passagem.py"
REV_LIMITACAO = "db/migrations/versions/0163_recurso_da_limitacao.py"
REV_COLUNAS_DO_MEDUSA = "db/migrations/versions/0170_retirar_as_colunas_do_medusa.py"
REV_LIMITACAO_POR_APLICAR = _revisao_por_glob("*_limitacao_por_aplicar.py")
#: KAM-533: a verificacao dos pagamentos. O numero da revisao e provisorio.
REV_VERIFICACAO = "db/migrations/versions/0173_verificacao_dos_pagamentos.py"
VERIFICACAO_TS = "services/com/src/payments/verificacao.ts"
ANOMALIAS_COM_TS = "services/com/src/payments/anomalias.ts"
#: KAM-530: uma pessoa repete ou desfaz a criacao de uma loja. O numero da revisao e provisorio.
REV_LOJA_POR_NASCER = _revisao_por_glob("*_loja_por_nascer.py")
REV_PRIMEIRO_PASSO = _revisao_por_glob("*_loja_no_primeiro_passo.py")
CICLO_DA_LOJA = "packages/core-ts/src/provisioning/ciclo.ts"
NOMES_POR_REVER = "packages/core-ts/src/revisao/nomes.ts"
PROCESSO_DE_LOTE_TS = "services/onboarding-web/src/lote/processo.ts"
CONVERSAS_DO_CHATWOOT_TS = "services/onboarding-web/src/lote/conversas.ts"
PURGA_DO_ENCERRAMENTO = "libs/py-core/src/kamba_core/offboarding/purga.py"
AVISOS_AO_DONO_DO_AGR = "services/agr/src/kamba_agr/eventos/ao_dono.py"
TOOLS_DO_CATALOGO = "services/agr/src/kamba_agr/tls/catalogo_tools.py"
#: KAM-531: os documentos de uma loja nova. O numero da revisao tambem e provisorio.
REV_DOCUMENTOS_DA_LOJA = _revisao_por_glob("*_documentos_da_loja.py")
#: KAM-538: os avisos ao dono depois da aprovacao. O numero da revisao tambem e provisorio.
REV_AVISOS_DO_REGISTO = _revisao_por_glob("*_avisos_depois_da_aprovacao.py")
#: KAM-540: os casos que nenhuma outra lista mostra. O numero da revisao tambem e provisorio.
REV_CASOS_POR_VER = _revisao_por_glob("*_casos_por_ver.py")
REV_SOLTAR_SEMPRE = _revisao_por_glob("*_soltar_em_qualquer_passo.py")
#: KAM-541: o numero ligado a uma loja. O numero da revisao tambem e provisorio.
REV_NUMERO_DA_LOJA = _revisao_por_glob("*_conferir_o_numero_da_loja.py")
CONFERENCIA = "packages/core-ts/src/guia/conferencia.ts"
#: KAM-543: a sincronizacao do WhatsApp de uma loja. O numero da revisao tambem e provisorio.
SINCRONIZACAO = "packages/core-ts/src/guia/sincronizacao.ts"
#: KAM-548: o registo na Meta de um numero novo.
LOTE_ENTRADA = "services/onboarding-web/src/lote.ts"
CARTAO_NA_META = "packages/core-ts/src/guia/pagamento.ts"
REGISTO_DO_NUMERO = "packages/core-ts/src/onboarding/registo.ts"
ONBOARDING_DO_CANAL = "packages/core-ts/src/onboarding/onboarding.ts"
CONSULTAS_DO_CANAL = "packages/core-ts/src/onboarding/consultas.ts"
CX_LEITURA = "packages/core-ts/src/coexistencia/leitura.ts"
CX_AVISOS = "packages/core-ts/src/coexistencia/avisos.ts"
REV_SINCRONIZACAO = _revisao_por_glob("*_pedir_a_sincronizacao.py")
#: KAM-547: os gates e o canal que a activacao escreve.
SINAIS_DA_ACTIVACAO = "packages/core-ts/src/activacao/sinais.ts"
#: KAM-550: as mensagens-modelo de cada loja. O numero da revisao tambem e provisorio.
REV_TEMPLATES_DA_LOJA = _revisao_por_glob("*_templates_da_loja.py")
MODELOS_NA_META = "packages/core-ts/src/modelos_da_meta/conferencia.ts"
AVISOS_DO_LOTE = "services/onboarding-web/src/lote/documentos/avisos.ts"
#: KAM-500: o que ninguem leu. O numero da revisao tambem e provisorio.
REV_POR_LER = _revisao_por_glob("*_por_ler_nao_e_recusado.py")
PUBLICAR_OS_PEDIDOS = "services/com/src/releitura/publicar.ts"
REANALISE = "packages/core-ts/src/screening/reanalise.ts"
RELEITURA = "packages/core-ts/src/screening/releitura.ts"
LOJA_STAGING = "db/loja_staging.py"
RETIRADA = "packages/core-ts/src/screening/retirada.ts"
FICHA_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/ficha.py"
MENU_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/menu.py"
APOIO_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/apoio.py"
SUGESTOES_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/sugestoes.py"
RECUSA_DA_SUGESTAO = "services/agr/src/kamba_agr/verticais/vendedor/leitura_da_sugestao.py"
AJUDA_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/ajuda.py"
VARIANTES_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/variantes.py"
REFAZER_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/refazer.py"
#: KAM-406: a preparacao da encomenda. O numero da revisao e provisorio, pela mesma razao.
REV_PREPARACAO = _revisao_por_glob("*_preparacao_da_encomenda.py")
#: KAM-399: o cancelamento de uma encomenda pelo cliente.
REV_CANCELAMENTO = _revisao_por_glob("*_cancelamento_da_encomenda.py")
CANCELAMENTO_NO_COM = "services/com/src/cancelamento"
#: KAM-411: o painel de gestao.
REV_GESTAO = _revisao_por_glob("*_painel_de_gestao.py")
GESTAO_NO_COM = "services/com/src/gestao"
#: KAM-432: a resposta da loja a uma encomenda, antes de se cobrar.
REV_CONFIRMACAO_DO_DONO = _revisao_por_glob("*_confirmacao_do_dono.py")
APROVACAO_NO_COM = "services/com/src/aprovacao"
APROVACAO_NO_AGR = "services/agr/src/kamba_agr/aprovacao_da_loja.py"
CORRECCAO_NO_AGR = "services/agr/src/kamba_agr/tls/correccao.py"
#: KAM-408: a saida e a entrega.
REV_SAIDA = _revisao_por_glob("*_saida_e_entrega.py")
SAIDA_NO_COM = "services/com/src/saida"
SAIDA_NO_AGR = "services/agr/src/kamba_agr/tls/saida_da_encomenda.py"
CANCELAR_NO_AGR = "services/agr/src/kamba_agr/verticais/vendedor/cancelar_encomenda.py"
#: KAM-412: os indicadores de vendas e o que se procurou.
REV_INDICADORES = _revisao_por_glob("*_indicadores_de_vendas.py")
INDICADORES_NO_COM = "services/com/src/indicadores"
PROCURA_NO_AGR = "services/agr/src/kamba_agr/tls/procura_do_dia.py"
REV_RETIDOS = _revisao_por_glob("*_pagamentos_retidos.py")
#: KAM-495: as confirmacoes que a KAMBA parou.
REV_PARADAS = _revisao_por_glob("*_parar_confirmacoes.py")
REV_DONO_NOVO = _revisao_por_glob("*_o_que_esperava_pelo_dono.py")
#: KAM-484: quem decide pagamentos identifica-se pela chave.
REV_QUEM_DECIDE = _revisao_por_glob("*_quem_decide_pagamentos.py")
PORTAO = "infra/modules/host-base/kamba_breakglass.py"
#: KAM-391: o stock por ponto da loja.
REV_PONTOS_DE_STOCK = _revisao_por_glob("*_pontos_de_stock.py")
REV_ORDEM_DAS_TRANCAS = _revisao_por_glob("*_ordem_das_trancas_do_stock.py")
STOCK_POR_PONTO = "services/com/src/stock/pontos.ts"
#: KAM-402: o comprovativo do cliente e a conta bancaria da loja.
REV_TRANSFERENCIA = _revisao_por_glob("*_comprovativo_de_transferencia.py")
#: KAM-504: a conta que o dono confirmou.
REV_CONTA_CONFIRMADA = _revisao_por_glob("*_conta_confirmada_pelo_dono.py")
#: KAM-519: confirmar a conta tranca pela ordem de quem troca o dono e de quem para a loja.
REV_TRANCAS_DA_CONTA = _revisao_por_glob("*_ordem_das_trancas_da_conta.py")
COMPROVATIVO_DO_CLIENTE = "services/agr/src/kamba_agr/verticais/vendedor/comprovativo_do_cliente.py"
PREPARACAO = "services/com/src/preparacao"
PREPARACAO_NO_AGR = "services/agr/src/kamba_agr/tls/preparacao.py"
#: KAM-410: o painel do dia, e o pagamento confirmado no painel.
DIA_NO_COM = "services/com/src/dia"
PAGAMENTO_NO_PAINEL = "services/agr/src/kamba_agr/tls/pagamento_no_painel.py"
#: KAM-475: os avisos ao cliente que ficam por dar.
FORA_DA_JANELA_NO_AGR = "services/agr/src/kamba_agr/eventos/fora_da_janela.py"
GUARDADOS_NO_AGR = "services/agr/src/kamba_agr/eventos/guardados.py"
CONSUMO_NO_AGR = "services/agr/src/kamba_agr/eventos/consumo.py"
ESPERA_NO_AGR = "services/agr/src/kamba_agr/eventos/espera.py"
#: KAM-204: a revisao da entrega presa ao actor, pela razao da do Catalogo AI —
#: o numero (`0071`) e provisorio. O ensaio que a prova e o
#: `db/tests_encomendas/test_entrega_presa.py`.
REV_GUARDA_UUID = _revisao_por_glob("*_guarda_de_telefone_e_uuid.py")
REV_ENTREGA_PRESA = _revisao_por_glob("*_entrega_presa_ao_actor.py")
#: KAM-279: a funcao do consumo que desce o stock (6B do KAM-277), pela razao da do
#: Catalogo AI — o numero (`0094`) e provisorio. O ensaio que a prova e o
#: `db/tests_encomendas/test_consumo_de_stock.py`.
REV_CONSUMO_DE_STOCK = _revisao_por_glob("*_stock_consumir_reservas.py")

#: KAM-390: o stock escrito pelo dono e a importacao. Pelo nome, como as de cima.
REV_STOCK_DO_DONO = _revisao_por_glob("*_stock_do_dono_e_importacao.py")
#: KAM-385: o codigo de barras. Pelo nome, como as de cima.
REV_CODIGO_DE_BARRAS = _revisao_por_glob("*_codigo_de_barras.py")
REV_VARIANTES = _revisao_por_glob("*_variantes.py")
AUDITORIA = "db/auditoria.py"
#: KAM-009: a revisao do consumo de limites e a suite que a prova.
REV7 = "db/migrations/versions/0007_ten_uso_e_limites.py"
TEN = "tests_ten"

#: KAM-014: o CHR. A revisao das conversas, os ficheiros do modulo que podem
#: errar em silencio, e a suite que os prova.
#:
#: **A `0008` entra aqui e nao no KAM-013**, que nao deixou mutacao nenhuma: o
#: dominio de `unrouted_events.motivo` passou a ter os dois motivos do
#: encaminhamento, e o `CHECK` e o que impede o CHR de escrever um motivo que
#: ninguem declarou. Retirar um valor da tupla faz a quarentena falhar **na
#: insercao** — isto e, o evento deixa de deixar linha — e sem mutacao isso so
#: se via no dia em que acontecesse.
REV8 = "db/migrations/versions/0008_entrada_de_canal.py"
REV9 = "db/migrations/versions/0009_conversas.py"
REV10 = "db/migrations/versions/0010_saida_de_canal.py"
#: A suite da saida (KAM-015). E a mais **estreita** que apanha o que a `0010` e
#: o modulo `src/outbound/` prometem: a unicidade por tenant, a monotonia contra
#: concorrencia e o custo que sai do `pricing`.
SAIDA = "tests_outbound"
SAIDA_SQL = "packages/core-ts/src/outbound/consultas.ts"
SAIDA_ESTADOS = "packages/core-ts/src/outbound/estados.ts"
SAIDA_LIMITES = "packages/core-ts/src/outbound/limites.ts"
SAIDA_TARIFAS = "packages/core-ts/src/outbound/tarifas.ts"
SAIDA_DECISAO = "packages/core-ts/src/outbound/decisao.ts"
SAIDA_ADAPTER = "packages/core-ts/src/outbound/adapter.ts"
#: A suite do handoff (KAM-019). E a mais **estreita** que apanha o que a
#: `0011` e o modulo `src/hnd/` prometem: a idempotencia da chave derivada, a
#: unicidade da conta no provedor e a RLS das duas tabelas.
HANDOFF = "tests_handoff"
REV11 = "db/migrations/versions/0011_handoff.py"
HND_ASSINATURA = "packages/core-ts/src/hnd/assinatura.ts"
HND_EVENTOS = "packages/core-ts/src/hnd/eventos.ts"
HND_ESTADOS = "packages/core-ts/src/hnd/estados.ts"
HND_SQL = "packages/core-ts/src/hnd/consultas.ts"
HND_CHATWOOT = "packages/core-ts/src/hnd/chatwoot.ts"
HND_RESPOSTA = "packages/core-ts/src/hnd/resposta.ts"
HND_PROVEDOR = "packages/core-ts/src/hnd/provedor.ts"
#: O cliente de `/internal/resume` (KAM-019, emenda 1.42).
HND_RETOMA = "packages/core-ts/src/hnd/retoma.ts"
MEDIA = "tests_media"
REV12 = "db/migrations/versions/0012_media.py"
MED_CLASSES = "packages/core-ts/src/med/classes.ts"
MED_SQL = "packages/core-ts/src/med/consultas.ts"
MED_PIPELINE = "packages/core-ts/src/med/pipeline.ts"
CHR = "tests_chr"
CHR_CANAL = "packages/core-ts/src/chr/canal.ts"
CHR_SQL = "packages/core-ts/src/chr/consultas.ts"
CHR_FLUXO_B = "packages/core-ts/src/chr/fluxo_b.ts"
CHR_MODULO = "packages/core-ts/src/chr/chr.ts"
CHR_CONVERSAS = "packages/core-ts/src/chr/conversas.ts"
CHR_INVOCACAO = "packages/core-ts/src/chr/invocacao.ts"
# -------------------------------------------------------------- KAM-023
#: **`FT_` e nao `MED_`, e a razao e um defeito que o merge produziu.** A
#: primeira versao destas constantes chamava-se `MED_*`, e o KAM-020 — que
#: fundiu entretanto — ja tinha `MED_SQL` para `src/med/consultas.ts`. O
#: `git merge` juntou as duas listas sem conflito e a minha, por vir depois,
#: **sombreou** a dele: duas mutacoes da midia passaram a apontar para o
#: ficheiro do free tier. Nenhum teste o via; o `--aplicaveis` apanhou-o em
#: segundos, que e exactamente para isso que ele corre em cada PR.
#: O contador do *free tier*. A suite e a `tests_outbound`: o modulo escreve
#: `tenant_channels`, le `outbound_messages` e depende de
#: `platform.ten_periodo`, e as tres coisas vivem na base que ela levanta.
FT_SQL = "packages/core-ts/src/metering/consultas.ts"
FT_CUSTO = "packages/core-ts/src/metering/custo.ts"
FT_METRICAS = "packages/core-ts/src/metering/metricas.ts"
FT_MODULO = "packages/core-ts/src/metering/metering.ts"
REV13 = "db/migrations/versions/0013_restricao_de_canal.py"

# -------------------------------------------------------------- KAM-021
#: A gestao de canal. A suite e a `tests_outbound` pela mesma razao que o
#: contador do KAM-023 — escreve `tenant_channels`, le `outbound_messages` — e
#: por uma quarta que so vale para ela: o criterio 9 prova-se de ponta a ponta,
#: com a `Saida` do KAM-015 a recusar um template num canal que a bateria da
#: qualidade acabou de restringir, e isso precisa do `GraphFalso`.
#:
#: **`QL_` e nao `MED_` nem `FT_`**, e o prefixo escolheu-se depois de procurar:
#: nenhuma outra constante deste ficheiro comeca por `QL_`. A razao e a licao
#: que o `MED_SQL`/`FT_SQL` deixou — um prefixo que colida com o de outro ticket
#: sombreia entradas sem conflito de merge, e nenhum teste o ve.
QL_SQL = "packages/core-ts/src/qualidade/consultas.ts"
QL_DECISAO = "packages/core-ts/src/qualidade/decisao.ts"
#: KAM-441. Os avisos da Meta sobre o numero: a suite `tests_outbound` corre os ensaios deles.
AM_APLICAR = "packages/core-ts/src/avisos_meta/aplicar.ts"
AM_ESTADO = "packages/core-ts/src/avisos_meta/estado.ts"
AM_SQL = "packages/core-ts/src/avisos_meta/consultas.ts"
QL_CONTRATO = "packages/core-ts/src/qualidade/contrato.ts"
QL_METRICAS = "packages/core-ts/src/qualidade/metricas.ts"
QL_MODULO = "packages/core-ts/src/qualidade/qualidade.ts"
REV14 = "db/migrations/versions/0014_qualidade_de_canal.py"

# -------------------------------------------------------------- KAM-022
#: O consentimento no 1.o contacto. A suite e a `tests_outbound` por uma razao
#: que nao e a dos dois tickets anteriores: a contagem de avisos do criterio 3
#: sai do prefixo da `idempotency_key` de `outbound_messages`, que e a tabela do
#: KAM-015. O resto do que a base prova vive na mesma base e nao precisa de fila
#: nem de Meta falsa.
#:
#: **`CS_` e nao `C_`**, e o prefixo escolheu-se depois de procurar: nenhuma
#: outra constante deste ficheiro comeca por `CS_`. E a licao que o
#: `MED_SQL`/`FT_SQL` deixou — um prefixo que colida com o de outro ticket
#: sombreia entradas sem conflito de merge, e nenhum teste o ve.
CS_SQL = "packages/core-ts/src/consentimento/consultas.ts"
CS_DECISAO = "packages/core-ts/src/consentimento/decisao.ts"
CS_CONTRATO = "packages/core-ts/src/consentimento/contrato.ts"
CS_PARAR = "packages/core-ts/src/consentimento/parar.ts"
CS_PROVA = "packages/core-ts/src/consentimento/prova.ts"
CS_METRICAS = "packages/core-ts/src/consentimento/metricas.ts"
CS_MODULO = "packages/core-ts/src/consentimento/consentimento.ts"
REV15 = "db/migrations/versions/0015_consentimento.py"

# -------------------------------------------------------------- KAM-018
#: Os modos da conversa. A suite e a `tests_modos`, e e **suite propria** e nao a
#: `tests_outbound` dos tres tickets anteriores: a prova destas mutacoes esta no
#: *lock*, na tabela de transicoes e no privilegio da revisao `0016`, e quem as
#: exercita e `db/tests_modos/`, que mede a cobertura de `src/modos/` e tem a
#: lista de testes obrigatorios deste ticket.
#:
#: **`MO_` e nao `M_` nem `MD_`**, e o prefixo escolheu-se depois de procurar:
#: nenhuma outra constante deste ficheiro comeca por `MO_` (o `MED_` da midia e
#: o mais parecido). E a licao que o `MED_SQL`/`FT_SQL` deixou — um prefixo que
#: colida com o de outro ticket sombreia entradas sem conflito de merge, e
#: nenhum teste o ve.
MO_SQL = "packages/core-ts/src/modos/consultas.ts"
MO_TRANSICOES = "packages/core-ts/src/modos/transicoes.ts"
MO_CONTRATO = "packages/core-ts/src/modos/contrato.ts"
MO_TRANCAR = "packages/core-ts/src/modos/trancar.ts"
MO_GUARDA = "packages/core-ts/src/modos/guarda.ts"
MO_EVENTOS = "packages/core-ts/src/modos/eventos.ts"
MO_MODULO = "packages/core-ts/src/modos/modos.ts"
REV16 = "db/migrations/versions/0016_modos_de_conversa.py"
# -------------------------------------------------------------- KAM-016
#: O onboarding de canal (Embedded Signup v4). A suite e a `tests_outbound`,
#: pela razao que o `FICHEIROS` dela escreve: e a unica do *gate* 8 que monta o
#: `tools/meta-sim`, e tres criterios deste ticket leem-se no servidor falso.
#:
#: **`ON_` e nao `O_`**, e o prefixo escolheu-se depois de procurar: nenhuma
#: outra constante deste ficheiro comeca por `ON_`. E a licao que o
#: `MED_SQL`/`FT_SQL` deixou e que a nota do `CS_SQL` repetiu — um prefixo que
#: colida com o de outro ticket **sombreia** entradas sem conflito de merge, e
#: nenhum teste o ve. Quem integrar o `main` depois disto corre
#: `python db/mutacoes.py --aplicaveis`, que e o unico que apanha.
ON_SQL = "packages/core-ts/src/onboarding/consultas.ts"
ON_CONTRATO = "packages/core-ts/src/onboarding/contrato.ts"
ON_CIFRA = "packages/core-ts/src/onboarding/cifra.ts"
ON_GRAPH = "packages/core-ts/src/onboarding/graph.ts"
ON_MODULO = "packages/core-ts/src/onboarding/onboarding.ts"
ON_METRICAS = "packages/core-ts/src/onboarding/metricas.ts"
ON_ESCRITA = "packages/core-ts/src/secrets/escrita.ts"
REV17 = "db/migrations/versions/0017_onboarding_de_canal.py"

# -------------------------------------------------------------- KAM-017
#: A coexistencia. A suite e a `tests_outbound`, e a razao que so vale para
#: este ticket esta no `FICHEIROS` dela: a regra do criterio 7 — «um echo cujo
#: wamid consta de `outbound_messages` e ignorado» — le a tabela **daquela**
#: suite, e nao ha onde provar isso sem as duas tabelas na mesma base.
#:
#: **`CX_` e nao `CO_` nem `C_`**, e o prefixo escolheu-se depois de procurar:
#: nenhuma outra constante deste ficheiro comeca por `CX_` (o `CS_` do
#: consentimento e o mais parecido, e um `CO_` confundia-se com ele a olho). E a
#: licao que o `MED_SQL`/`FT_SQL` deixou e que as notas do `CS_SQL`, do `MO_SQL`
#: e do `ON_SQL` repetiram — um prefixo que colida com o de outro ticket
#: **sombreia** entradas sem conflito de merge, e nenhum teste o ve. Quem
#: integrar o `main` depois disto corre `python db/mutacoes.py --aplicaveis`,
#: que e o unico que apanha.
CX_SQL = "packages/core-ts/src/coexistencia/consultas.ts"
CX_CONTRATO = "packages/core-ts/src/coexistencia/contrato.ts"
CX_MODULO = "packages/core-ts/src/coexistencia/coexistencia.ts"
CX_METRICAS = "packages/core-ts/src/coexistencia/metricas.ts"
CX_EXPLOSAO = "packages/core-ts/src/entrada/explosao.ts"
#: KAM-235. O estagio dos `statuses`: o que o `worker-canal` passa ao
#: `Saida.ingerir`. Corre na `tests_outbound`, que leva o ensaio de unidade dele.
SAIDA_ESTAGIO = "packages/core-ts/src/outbound/estagio.ts"
REV18 = "db/migrations/versions/0018_coexistencia.py"

# -------------------------------------------------------------- KAM-115
#: O aviso ao dono por canal alternativo. A suite e a **`tests_avisos`**, a
#: propria do ticket, e nao uma emprestada: ela corre as duas baterias — as
#: regras (`tests/avisos.test.ts`) e o ensaio contra a base
#: (`tests_bd/avisos.bd.test.ts`) —, pelo que uma mutacao de regra e uma de SQL
#: provam-se as duas no mesmo corredor. E a primeira suite deste ficheiro em que
#: isso acontece: a `tests_outbound` do KAM-017 teve de ser emprestada porque a
#: regra do `echo` le a tabela daquele ticket.
#:
#: **`AV_` e nao `A_` nem `AD_`**, e o prefixo escolheu-se depois de procurar:
#: nenhuma outra constante deste ficheiro comeca por `AV_`. E a licao que o
#: `MED_SQL`/`FT_SQL` deixou e que as notas do `CS_SQL`, do `MO_SQL`, do
#: `ON_SQL` e do `CX_SQL` repetiram — um prefixo que colida com o de outro
#: ticket **sombreia** entradas sem conflito de merge, e nenhum teste o ve.
AVISOS = "tests_avisos"
AV_SQL = "packages/core-ts/src/avisos/consultas.ts"
AV_CONTRATO = "packages/core-ts/src/avisos/contrato.ts"

#: O AGR (KAM-025). A suite e a **`tests_agr`**, a propria do ticket: e a
#: unica que corre o `pg_advisory_lock` contra um PostgreSQL real, e sem isso
#: metade destas mutacoes nao tem quem as mate.
#:
#: **`AG_` e nao `A_` nem `AGR_`**, e o prefixo escolheu-se depois de procurar:
#: nenhuma outra constante deste ficheiro comeca por `AG_`. E a licao que o
#: `MED_SQL`/`FT_SQL` deixou e que as notas do `CS_SQL`, do `MO_SQL`, do
#: `ON_SQL`, do `CX_SQL` e do `AV_SQL` repetiram — um prefixo que colida com o
#: de outro ticket **sombreia** entradas sem conflito de merge, e nenhum teste
#: o ve.
#:
#: **Sao Python e nao TypeScript**, as primeiras deste ficheiro a mutar codigo
#: de um servico Python. O mecanismo e o mesmo: substitui-se texto no ficheiro
#: e corre-se a suite. O que muda e que a `tests_agr` importa estes modulos
#: directamente (`sys.path` para `services/agr/src`), pelo que a mutacao chega
#: ao que corre sem passar por uma compilacao.
AGR = "tests_agr"
AG_SQL = "services/agr/src/kamba_agr/consultas.py"
AG_TURNO = "services/agr/src/kamba_agr/turno.py"
AG_TRANCAS = "services/agr/src/kamba_agr/trancas.py"
AG_MENSAGENS = "services/agr/src/kamba_agr/mensagens.py"
AG_CONTEXTO = "services/agr/src/kamba_agr/contexto.py"
#: KAM-026. O checkpointer e a varredura de retencao.
AG_CHECKPOINTER = "services/agr/src/kamba_agr/checkpointer.py"
AG_RETENCAO = "services/agr/src/kamba_agr/retencao.py"
#: O AgentRegistry (KAM-027). A suite e a **`agr_unit`** — `services/agr/tests`,
#: sem base de dados — e nao a `tests_agr`: nada do que estas mutacoes alteram
#: toca o PostgreSQL, e correr a suite de BD para as provar pagava um contentor
#: por mutacao sem medir nada a mais.
AGR_UNIT = "agr_unit"
AG_REGISTO = "services/agr/src/kamba_agr/registo/__init__.py"
AG_VALIDAR = "services/agr/src/kamba_agr/registo/validar.py"
AG_ESQUEMA = "services/agr/src/kamba_agr/registo/esquema.py"
AG_EGRESSO = "services/agr/src/kamba_agr/egresso.py"
#: A ToolLayer (KAM-028). As que mudam **logica** correm na `agr_unit`
#: (`services/agr/tests`, sem base de dados); as que mudam o que vai para a
#: `tool_audit` correm na `tests_agr`, porque o que as mata e um varrimento
#: contra os dados e nao uma asercao sobre um duplo.
AG_TLS_CAMADA = "services/agr/src/kamba_agr/tls/camada.py"
AG_TLS_CONTEXTO = "services/agr/src/kamba_agr/tls/contexto.py"
AG_TLS_ESPECIFICACOES = "services/agr/src/kamba_agr/tls/especificacoes.py"
AG_TLS_DISJUNTOR = "services/agr/src/kamba_agr/tls/disjuntor.py"
AG_TLS_AUDITORIA = "services/agr/src/kamba_agr/tls/auditoria.py"
AG_TLS_IDEMPOTENCY = "services/agr/src/kamba_agr/tls/idempotency.py"
#: O *lint* do critero 3, que corre no *gate* 2. A suite (`TOOL_SCHEMA`) esta
#: declarada junto das outras de `tools/`, acima.
LA_TOOL_SCHEMA = "tools/lint_arch/tool_schema.py"
#: O gateway de LLM (KAM-030). As que mudam **logica** correm na `agr_unit`
#: (`services/agr/tests`, sem base de dados); as que mudam o DDL ou o que vai
#: para a `dat.llm_call_log` correm na `tests_agr`, porque o que as mata e um
#: `CHECK` do servidor ou a RLS — e nao uma asercao sobre um duplo.
AG_LLM_CLIENTE = "services/agr/src/kamba_agr/llm/cliente.py"
AG_LLM_DESTINOS = "services/agr/src/kamba_agr/llm/destinos.py"
AG_LLM_ERROS = "services/agr/src/kamba_agr/llm/erros.py"
AG_LLM_PRECOS = "services/agr/src/kamba_agr/llm/precos.py"
AG_LLM_REGISTO = "services/agr/src/kamba_agr/llm/registo.py"
#: KAM-250: as chaves virtuais no cofre. O `chaves.py` e o leitor do AGR correm
#: na `agr_unit` (o `test_llm_chaves` e o `test_llm_cofre_das_chaves`); o
#: gravador do `py-core`, na `pycore_unit` (o `test_secrets_escrita`).
INFRA_LLM_CHAVES = "infra/llm/chaves.py"
AG_LLM_COFRE = "services/agr/src/kamba_agr/llm/cofre_das_chaves.py"
PY_SEGREDOS_ESCRITA = "libs/py-core/src/kamba_core/secrets/escrita.py"
#: O validador de citacao (KAM-032). As mutacoes correm na `agr_unit`
#: (`services/agr/tests`, sem base de dados): nada do que elas alteram toca a
#: base, e levantar um contentor por mutacao nao mediria nada a mais.
AG_VAL_NORM = "services/agr/src/kamba_agr/validador/normalizacao.py"
AG_VAL_EXTR = "services/agr/src/kamba_agr/validador/extraccao.py"
AG_VAL_REND = "services/agr/src/kamba_agr/validador/render.py"
AG_VAL_VER = "services/agr/src/kamba_agr/validador/veredicto.py"
#: KAM-123: o Orcamento expresso.
AG_ORC_REGRAS = "services/agr/src/kamba_agr/orcamento/regras.py"
AG_TLS_ORC = "services/agr/src/kamba_agr/tls/orcamento.py"
AG_ORC_PORTA = "services/agr/src/kamba_agr/orcamento/porta.py"
AG_DONO_NOS = "services/agr/src/kamba_agr/verticais/dono/nos.py"
#: KAM-221: a notificacao ao cliente pela resposta do KAM-224.
AG_PELA_RESPOSTA = "services/agr/src/kamba_agr/eventos/pela_resposta.py"
#: KAM-221: as duas colunas do *template* na `agent_replies`.
REV76 = "db/migrations/versions/0076_template_da_resposta.py"
#: KAM-224: a saida do AGR pelo evento de resposta.
AG_SAIDA = "services/agr/src/kamba_agr/saida.py"
AG_TURNO = "services/agr/src/kamba_agr/turno.py"
RESPOSTA_EFEITO = "packages/core-ts/src/resposta/efeito.ts"
RESPOSTA_SQL = "packages/core-ts/src/resposta/sql.ts"
RESPOSTA_ENVIO = "packages/core-ts/src/resposta/envio.ts"
RESPOSTA_CONTRATO = "packages/core-ts/src/resposta/contrato.ts"
RESPOSTA_CREDENCIAL = "packages/core-ts/src/resposta/credencial.ts"
#: O grafo do Vendedor (KAM-031). Tambem na `agr_unit`: o grafo corre com
#: *fakes* por contrato e com a ToolLayer a serio, e nada do que estas mutacoes
#: alteram toca a base.
AG_VEN_APOIO = "services/agr/src/kamba_agr/verticais/vendedor/apoio.py"
AG_VEN_TEXTOS = "services/agr/src/kamba_agr/verticais/vendedor/textos.py"
AG_VEN_ENTRADA = "services/agr/src/kamba_agr/verticais/vendedor/entrada.py"
AG_VEN_CLASSIFICACAO = "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py"
AG_VEN_CANCELAMENTO = "services/agr/src/kamba_agr/verticais/vendedor/cancelamento.py"
AG_VEN_FRASES = "services/agr/src/kamba_agr/verticais/vendedor/frases_do_carrinho.py"
AG_ESCOLHAS = 'services/agr/src/kamba_agr/escolhas.py'
AG_ENCOMENDAS_ABERTAS = 'services/agr/src/kamba_agr/encomendas_abertas.py'
AG_VEN_ENCOMENDAS = 'services/agr/src/kamba_agr/verticais/vendedor/encomendas.py'
AG_VEN_POS_VENDA = 'services/agr/src/kamba_agr/verticais/vendedor/pos_venda.py'
AG_OPCOES_ABERTAS = 'services/agr/src/kamba_agr/opcoes_abertas.py'
AG_VEN_PESQUISA = "services/agr/src/kamba_agr/verticais/vendedor/pesquisa.py"
AG_VEN_ESCOLHA = "services/agr/src/kamba_agr/verticais/vendedor/escolha.py"
AG_VEN_CARRINHO = "services/agr/src/kamba_agr/verticais/vendedor/carrinho.py"
AG_VEN_CONFIRMACAO = "services/agr/src/kamba_agr/verticais/vendedor/confirmacao.py"
AG_VEN_RESPOSTA = "services/agr/src/kamba_agr/verticais/vendedor/resposta.py"
AG_VEN_ENVIO = "services/agr/src/kamba_agr/verticais/vendedor/envio.py"
AG_VEN_PASSAGEM = "services/agr/src/kamba_agr/verticais/vendedor/passagem.py"
AG_VEN_QTD = "services/agr/src/kamba_agr/verticais/vendedor/quantidade.py"
AG_VEN_ENC = "services/agr/src/kamba_agr/verticais/vendedor/encaminhadores.py"
#: Os guardrails (KAM-033). Na `agr_unit`, pela razao do grafo: as regras sao
#: funcoes puras e os nos correm com *fakes*.
AG_GUA_REGRAS = "services/agr/src/kamba_agr/guardas/regras.py"
AG_GUA_SAIDA = "services/agr/src/kamba_agr/guardas/saida.py"
AG_GUA_CONTADORES = "services/agr/src/kamba_agr/guardas/contadores.py"
#: O *handoff* idempotente e a retoma (KAM-034). Os tres primeiros sao Python
#: puro e correm na `agr_unit`; o SQL da retoma vive no `AG_SQL` e as suas
#: mutacoes correm na `tests_agr`, porque e a base que decide se o
#: *compare-and-set* casa.
AG_HND_MAQUINA = "services/agr/src/kamba_agr/handoff/maquina.py"
AG_HND_SERVICO = "services/agr/src/kamba_agr/handoff/servico.py"
AG_HND_RETOMA = "services/agr/src/kamba_agr/handoff/retoma.py"
AG_HND_PRAZOS = "services/agr/src/kamba_agr/handoff/prazos.py"
AG_HND_AUTH = "services/agr/src/kamba_agr/handoff/autenticacao.py"
#: KAM-114, o modo concierge.
AG_CON_MAQUINA = "services/agr/src/kamba_agr/concierge/maquina.py"
AG_CON_POLITICA = "services/agr/src/kamba_agr/concierge/politica.py"
AG_CON_SERVICO = "services/agr/src/kamba_agr/concierge/servico.py"
AG_CON_RASCUNHO = "services/agr/src/kamba_agr/concierge/rascunho.py"
AG_CON_CONSULTAS = "services/agr/src/kamba_agr/concierge/consultas.py"
AG_ESTADO = "services/agr/src/kamba_agr/estado.py"
#: A politica AST do criterio 2 (KAM-034). **Vive na pasta dos testes e e
#: mutada de qualquer maneira**, e isso e deliberado: aqui o artefacto **sob**
#: prova e a politica, e quem a prova sao os canarios do `test_handoff_ast.py`.
#: Mutar a politica e a unica forma de medir que os canarios mordem; mutar o
#: `nos.py` mede o contrario (que a politica ve o codigo real), e as duas sao
#: precisas — ha mutacoes das duas formas.
AG_POLITICA = "services/agr/tests/politica_ast.py"
#: A subscricao de eventos (KAM-038). As mutacoes correm na `agr_unit`: nada do
#: que elas alteram toca a base — o consumidor fala com um cliente injectado, e
#: a *suite* de PostgreSQL do mesmo servico prova o que so a base pode provar (o
#: SQL corre, o indice parcial existe, a RLS recusa).
#:
#: **O `eventos/consultas.py` nao esta aqui, e isso e dito em vez de ficar por
#: dizer.** A base falsa da `agr_unit` compara o SQL por **texto**, pelo que
#: qualquer mutacao a uma daquelas cadeias morre por a base falsa nao reconhecer
#: a consulta — isto e, morre pela razao errada, e a mutacao nao mediria o que
#: diz medir. As propriedades daquelas cadeias (o alvo do `ON CONFLICT`, o
#: `ORDER BY` deterministico, o `tenant_id` no predicado) provam-se na suite de
#: base de dados, com o SQL a correr.
AG_EVT_ENVELOPE = "services/agr/src/kamba_agr/eventos/envelope.py"
AG_EVT_SUBSCRICOES = "services/agr/src/kamba_agr/eventos/subscricoes.py"
AG_EVT_CONSUMO = "services/agr/src/kamba_agr/eventos/consumo.py"
AG_EVT_DLQ = "services/agr/src/kamba_agr/eventos/dlq.py"
AG_EVT_NOTIFICACAO = "services/agr/src/kamba_agr/eventos/notificacao.py"
AVISOS_AO_DONO = "services/agr/src/kamba_agr/eventos/ao_dono.py"
AG_EVT_HANDLERS = "services/agr/src/kamba_agr/eventos/handlers.py"
AG_EVT_TURNOS = "services/agr/src/kamba_agr/eventos/turnos.py"
AG_EVT_DESFECHOS = "services/agr/src/kamba_agr/eventos/desfechos.py"
#: As metricas e a admissao, que o KAM-038 estendeu: a primeira com a **medida
#: com etiqueta** (a primeira do repositorio) e a segunda com a reserva de
#: prioridade do criterio 8.
AG_METRICAS = "services/agr/src/kamba_agr/metricas.py"
AG_ADMISSAO = "services/agr/src/kamba_agr/admissao.py"
#: O consumo idempotente do KAM-006, que o KAM-038 estendeu com o
#: `aplica_transicao`. A mutacao corre na `agr_unit` e nao na `tests` porque
#: quem a mata e o primeiro consumidor que **nao** aplica a transicao, e esse
#: esta nos testes do AGR.
NU_CONSUMO = "libs/py-core/src/kamba_core/eventos/consumo.py"
#: A API interna (KAM-025), que o KAM-034 estendeu com a segunda credencial e a
#: ordem das verificacoes da rota de retoma.
AG_API = "services/agr/src/kamba_agr/api_interna.py"
#: O arranque do AGR e a porta `grafos` (KAM-186). O defeito que o KAM-186
#: fechou vivia na **ligacao** e nao numa funcao: as mutacoes do `__main__`
#: devolvem cada porta a omissao que nao faz nada.
AG_MAIN = "services/agr/src/kamba_agr/__main__.py"
AG_GRAFOS = "services/agr/src/kamba_agr/grafos.py"
REV23 = "db/migrations/versions/0023_llm_call_log.py"
#: O gerador da configuracao do proxy, o leitor de manifestos e o verificador de
#: assinaturas, que o KAM-030 estendeu. As suites estao declaradas junto das
#: outras de `tools/`, acima.
TO_LLM_CONFIG = "tools/llm_config/__init__.py"
LA_MANIFESTS = "tools/lint_arch/manifests.py"
SC_COSIGN = "tools/supply_chain/cosign.py"
AV_DECISAO = "packages/core-ts/src/avisos/decisao.ts"
AV_MODELOS = "packages/core-ts/src/avisos/modelos.ts"
AV_MODULO = "packages/core-ts/src/avisos/avisos.ts"
AV_METRICAS = "packages/core-ts/src/avisos/metricas.ts"
AV_FORNECEDOR = "packages/core-ts/src/avisos/fornecedor.ts"
AV_SMS = "packages/core-ts/src/avisos/sms.ts"
AV_CONTACTO_SMS = "packages/core-ts/src/avisos/contacto_sms.ts"
REV19 = "db/migrations/versions/0019_aviso_ao_dono.py"

#: O corpo da subtransaccao da `ten_consumir`, como a revisao 0007 o escreve:
#: **a chave primeiro, a contagem depois**. A mutacao da ordem precisa do
#: texto inteiro, incluindo o comentario pelo meio, porque nao ha alteracao
#: mais curta que leve uma instrucao de um lado do bloco para o outro — e as
#: posicoes intermedias **nao** sao a mutacao: com o registo da chave entre a
#: contagem e o `IF v_valor IS NULL`, a repeticao continua a bater na
#: unicidade antes de bater no tecto, e a funcao responde o mesmo.
_TEN_ORDEM = """  BEGIN
    INSERT INTO platform.usage_ledger
                (tenant_id, idempotency_key, chave_limite, periodo, quantidade)
         VALUES (p_tenant, p_idempotency_key, p_chave, v_periodo, p_quantidade);

    IF p_quantidade > v_limite THEN
      RAISE EXCEPTION 'tecto' USING ERRCODE = 'KA001';
    END IF;

    INSERT INTO platform.tenant_usage
                (tenant_id, chave_limite, periodo, valor)
         VALUES (p_tenant, p_chave, v_periodo, p_quantidade)
    ON CONFLICT (tenant_id, chave_limite, periodo) DO UPDATE
       SET valor = platform.tenant_usage.valor + p_quantidade,
           actualizado_at = now()
     WHERE platform.tenant_usage.valor + p_quantidade <= v_limite
    RETURNING platform.tenant_usage.valor INTO v_valor;

    -- E aqui que a atomicidade mora: duas transaccoes em conflito na mesma
    -- chave serializam no lock da linha, e a segunda reavalia o `WHERE`
    -- sobre o valor **ja actualizado** pela primeira. Sem linha devolvida, o
    -- tecto recusou.
    IF v_valor IS NULL THEN
      RAISE EXCEPTION 'tecto' USING ERRCODE = 'KA001';
    END IF;
  EXCEPTION"""

#: O mesmo bloco com as duas insercoes trocadas: contar primeiro, registar a
#: chave depois. E o que a docstring da revisao diz que esta errado.
_TEN_ORDEM_TROCADA = """  BEGIN
    IF p_quantidade > v_limite THEN
      RAISE EXCEPTION 'tecto' USING ERRCODE = 'KA001';
    END IF;

    INSERT INTO platform.tenant_usage
                (tenant_id, chave_limite, periodo, valor)
         VALUES (p_tenant, p_chave, v_periodo, p_quantidade)
    ON CONFLICT (tenant_id, chave_limite, periodo) DO UPDATE
       SET valor = platform.tenant_usage.valor + p_quantidade,
           actualizado_at = now()
     WHERE platform.tenant_usage.valor + p_quantidade <= v_limite
    RETURNING platform.tenant_usage.valor INTO v_valor;

    IF v_valor IS NULL THEN
      RAISE EXCEPTION 'tecto' USING ERRCODE = 'KA001';
    END IF;

    INSERT INTO platform.usage_ledger
                (tenant_id, idempotency_key, chave_limite, periodo, quantidade)
         VALUES (p_tenant, p_idempotency_key, p_chave, v_periodo, p_quantidade);
  EXCEPTION"""

#: O registo da chave **fora** da subtransaccao: fica escrito mesmo quando o
#: tecto recusa, e uma segunda tentativa com a mesma chave le-se como
#: repeticao de um consumo que nunca aconteceu.
_TEN_CHAVE_FORA = """  INSERT INTO platform.usage_ledger
              (tenant_id, idempotency_key, chave_limite, periodo, quantidade)
       VALUES (p_tenant, p_idempotency_key, p_chave, v_periodo, p_quantidade);

  BEGIN
    IF p_quantidade > v_limite THEN"""

#: A comparacao da quantidade numa repeticao, que a revisao adversarial
#: obrigou a acrescentar (C1). Sem ela, repetir a chave de um consumo de 1
#: autorizava um pedido de 99 999 999: a funcao respondia «repetido» e quem
#: chama lia «podes».
_TEN_QUANTIDADE = """    IF v_antes IS DISTINCT FROM p_quantidade THEN
      RAISE EXCEPTION
        'ten_consumir: a chave de idempotencia % ja foi usada em % com quantidade % e veio %',
        p_idempotency_key, p_chave, v_antes, p_quantidade
        USING ERRCODE = 'KA002';
    END IF;"""

#: A guarda do relogio (M1): `p_agora` so aponta para outro periodo quando
#: quem chama e `kamba_batch`.
_TEN_RELOGIO = """  IF v_periodo <> platform.ten_periodo(now())
     AND NOT pg_has_role(current_user, 'kamba_batch', 'USAGE') THEN
    RAISE EXCEPTION
      'ten_consumir: p_agora aponta para o periodo % e o corrente e %; so o kamba_batch fixa o relogio',
      v_periodo, platform.ten_periodo(now())
      USING ERRCODE = 'invalid_parameter_value';
  END IF;"""

#: A guarda da chave de idempotencia vazia (m4).
_TEN_CHAVE_VAZIA = """  IF p_idempotency_key IS NULL OR p_idempotency_key ~ '^[[:space:]]*$' THEN
    RAISE EXCEPTION 'ten_consumir: p_idempotency_key nula ou vazia'
      USING ERRCODE = 'check_violation';
  END IF;"""

#: O trigger que torna o contador *append-only* (C3). Em aspas simples
#: triplas porque o texto que ele procura **tem** aspas duplas triplas: e
#: uma instrucao de uma migracao, e as migracoes escrevem SQL assim.
_TEN_TRIGGER = '''    op.execute(
        """
        CREATE TRIGGER tenant_usage_so_sobe
          BEFORE UPDATE ON platform.tenant_usage
          FOR EACH ROW EXECUTE FUNCTION platform.ten_usage_so_sobe()
        """
    )
'''

MUTACOES = [
    ("estado a mais no CHECK de tenants", REV,
     "('onboarding','ativo','restrito','suspenso','encerrado')",
     "('onboarding','ativo','restrito','suspenso','encerrado','pausado')"),
    ("UNIQUE de phone_number_id retirado", REV,
     "CONSTRAINT tenant_channels_phone_number_id_uq UNIQUE\n", "\n"),
    ("ordem do indice trocada", REV,
     "ON platform.tenant_channels (tenant_id, estado)",
     "ON platform.tenant_channels (estado, tenant_id)"),
    ("coluna _enc em text", REV,
     "contacto_negocio_enc     bytea", "contacto_negocio_enc     text"),
    ("timestamp sem fuso", REV,
     "verificado_at            timestamptz,", "verificado_at            timestamp,"),
    ("NOT NULL retirado de origem", REV,
     "origem                  text NOT NULL DEFAULT 'pme'",
     "origem                  text DEFAULT 'pme'"),
    ("omissao de origem = plataforma", REV,
     "origem                  text NOT NULL DEFAULT 'pme'",
     "origem                  text NOT NULL DEFAULT 'plataforma'"),
    ("ON DELETE CASCADE na FK do canal", REV,
     "REFERENCES platform.tenants (id),\n          waba_id",
     "REFERENCES platform.tenants (id) ON DELETE CASCADE,\n          waba_id"),
    ("coluna de contacto em claro acrescentada", REV,
     "          zona                     text,",
     "          zona                     text,\n          contacto_dono            text,"),
    ("CHECK de forma da vertical retirado", REV,
     "CHECK (vertical ~ '^[a-z][a-z0-9_]*$'),", "CHECK (true),"),
    ("DELETE em tenants dado a kamba_app", REV,
     '    op.execute("GRANT UPDATE (limites, ativo) ON platform.entitlements TO kamba_app")',
     '    op.execute("GRANT UPDATE (limites, ativo) ON platform.entitlements TO kamba_app")\n'
     '    op.execute("GRANT DELETE ON platform.tenants TO kamba_app")'),
    # **Injectada na `0007` e nao na `0001`, e a prova nocturna e que o disse.**
    # Com a injeccao na `0001` esta mutacao era *equivalente*: a `0007` faz
    # `REVOKE UPDATE ON platform.tenants FROM kamba_app` antes de conceder a
    # lista nova («revoga-se a concessao inteira e concede-se a nova»), e em
    # PostgreSQL um `REVOKE UPDATE` de **tabela** apaga tambem as concessoes por
    # **coluna** — o `GRANT UPDATE (tipo)` era limpo tres revisoes depois e
    # `head` ficava byte a byte igual. Sobreviveu a 2026-10-26 por isso, e nao
    # por falta de teste: `tipo` esta em `IMUTAVEIS_PARA_A_APP` e o
    # `TestOQueAAppNaoConsegue.test_nao_muda_o_tipo_de_um_tenant` tenta mesmo o
    # `UPDATE`. Na `0007` a concessao chega a `head`, e as duas apanham-na.
    ("UPDATE de tipo dado a kamba_app", REV7,
     '    op.execute(\n'
     '        f"GRANT UPDATE ({COLUNAS_QUE_A_APLICACAO_ALTERA}) "\n'
     '        "ON platform.tenants TO kamba_app"\n'
     '    )',
     '    op.execute(\n'
     '        f"GRANT UPDATE ({COLUNAS_QUE_A_APLICACAO_ALTERA}) "\n'
     '        "ON platform.tenants TO kamba_app"\n'
     '    )\n'
     '    op.execute("GRANT UPDATE (tipo) ON platform.tenants TO kamba_app")'),
    ("privilegios por omissao", REV,
     '    op.execute("GRANT UPDATE (limites, ativo) ON platform.entitlements TO kamba_app")',
     '    op.execute("GRANT UPDATE (limites, ativo) ON platform.entitlements TO kamba_app")\n'
     '    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA platform GRANT ALL ON TABLES TO kamba_app")'),
    ("SELECT em tenants dado a PUBLIC", REV,
     '    op.execute("GRANT UPDATE (limites, ativo) ON platform.entitlements TO kamba_app")',
     '    op.execute("GRANT UPDATE (limites, ativo) ON platform.entitlements TO kamba_app")\n'
     '    op.execute("GRANT SELECT ON platform.tenants TO PUBLIC")'),
    ("bootstrap: kamba_app membro de kamba_batch", BOOT,
     "        _revogar_pertencas(cursor, feito)\n",
     '        cursor.execute("GRANT kamba_batch TO kamba_app")\n'),
    ("bootstrap: TEMPORARY deixado ao PUBLIC", BOOT,
     '"REVOKE TEMPORARY, CONNECT ON DATABASE %I FROM PUBLIC"',
     '"REVOKE CONNECT ON DATABASE %I FROM PUBLIC"'),
    ("bootstrap: kamba_app com BYPASSRLS", BOOT,
     '"kamba_app": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"',
     '"kamba_app": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS"'),
    # KAM-247: o papel e a base do proxy de LLM. Apanhadas pelo
    # `tests/test_papel_do_litellm.py`; as cinco primeiras sao as que a revisao
    # adversarial deu como vivas antes de o ensaio mexer no papel a mao.
    ("bootstrap: kamba_litellm com CONNECT na plataforma", BOOT,
     '"REVOKE ALL ON DATABASE %I FROM %I"', '"GRANT CONNECT ON DATABASE %I TO %I"'),
    ("bootstrap: CONNECT dado a mao ao kamba_litellm fica", BOOT,
     '"REVOKE ALL ON DATABASE %I FROM %I"', '"SELECT %L::text, %L::text"'),
    ("bootstrap: kamba_litellm fora das pertencas revogadas", BOOT,
     "papeis = [*ATRIBUTOS, PAPEL_DO_LITELLM, PAPEL_DA_COPIA]", "papeis = [*ATRIBUTOS, PAPEL_DA_COPIA]"),
    ("bootstrap: kamba_copia le as tabelas", BOOT,
     'GRUPO_DA_COPIA = "pg_read_all_settings"', 'GRUPO_DA_COPIA = "pg_read_all_data"'),
    ("bootstrap: atributos do kamba_litellm nao repostos", BOOT,
     '        cursor.execute(f"ALTER ROLE {papel} {ATRIBUTOS_DO_LITELLM}")\n',
     "        pass\n"),
    ("bootstrap: configuracao do kamba_litellm nao reposta", BOOT,
     '    _executar_formatado(cursor, "ALTER ROLE %I RESET ALL", papel)\n', ""),
    ("bootstrap: base do proxy aberta ao PUBLIC", BOOT,
     '"REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC"',
     '"GRANT CONNECT, TEMPORARY ON DATABASE %I TO PUBLIC"'),
    ("bootstrap: dono da base do proxy nao reposto", BOOT,
     '"ALTER DATABASE %I OWNER TO %I"', '"SELECT %L::text, %L::text"'),
    ("guarda: vertical por igualdade com assistente", GUARDA,
     "\"WHERE vertical NOT IN ('vendedor', 'servicos')\"",
     "\"WHERE vertical = 'assistente'\""),
    ("guarda: sem prova de visibilidade", GUARDA,
     "        if not cursor.fetchone()[0]:", "        if cursor.fetchone() is None:"),
    ("guarda: condicao da origem retirada", GUARDA,
     "\"SELECT count(*) FROM platform.tenant_channels WHERE origem = 'plataforma'\"",
     "\"SELECT count(*) FROM platform.tenant_channels WHERE origem = 'nunca'\""),
    # ---------------------------------------------------------------- KAM-004
    # Cada uma tem de ser apanhada pela suite de isolamento (gate 6).
    ("RLS: politica sem WITH CHECK", RLS,
     'f"USING ({predicado(coluna)}) WITH CHECK ({predicado(coluna)})"',
     'f"USING ({predicado(coluna)})"', ISOLAMENTO),
    ("RLS: ENABLE sem FORCE", RLS,
     '    op.execute(f"ALTER TABLE {alvo} FORCE ROW LEVEL SECURITY")\n    op.execute(\n        f"CREATE POLICY',
     '    op.execute(\n        f"CREATE POLICY', ISOLAMENTO),
    ("RLS: predicado com OR true", RLS,
     """return f"{coluna} = NULLIF(current_setting('{VARIAVEL}', true), '')::uuid\"""",
     """return f"({coluna} = NULLIF(current_setting('{VARIAVEL}', true), '')::uuid OR true)\"""",
     ISOLAMENTO),
    ("RLS: sem contexto ve tudo (COALESCE)", RLS,
     """return f"{coluna} = NULLIF(current_setting('{VARIAVEL}', true), '')::uuid\"""",
     """return f"{coluna} = COALESCE(NULLIF(current_setting('{VARIAVEL}', true), '')::uuid, {coluna})\"""",
     ISOLAMENTO),
    ("RLS: tenants fica de fora", REV2,
     '    rls.enable_tenant_rls("tenants", coluna="id")\n', "", ISOLAMENTO),
    ("resolvedor: politica FOR ALL em vez de FOR SELECT", REV2,
     '"FOR SELECT TO kamba_resolver USING (true)"',
     '"FOR ALL TO kamba_resolver USING (true)"', ISOLAMENTO),
    ("resolvedor: mais uma coluna (token_ref)", REV2,
     '"id", "tenant_id", "phone_number_id", "vertical", "origem", "estado",\n        "channel_mode",',
     '"id", "tenant_id", "phone_number_id", "vertical", "origem", "estado",\n        "channel_mode", "token_ref",',
     ISOLAMENTO),
    ("resolvedor: politica TO PUBLIC", REV2,
     '"FOR SELECT TO kamba_resolver USING (true)"',
     '"FOR SELECT TO PUBLIC USING (true)"', ISOLAMENTO),
    ("helper: set_config de sessao (false)", GUARD_PY,
     """SQL_DEFINIR_CONTEXTO = "SELECT set_config('app.tenant_id', %s, true)\"""",
     """SQL_DEFINIR_CONTEXTO = "SELECT set_config('app.tenant_id', %s, false)\"""",
     ISOLAMENTO),
    # KAM-163: a chave do registo de volta ao `id(conexao)`, que e o texto
    # exacto deste bloco antes da correccao. Nao e uma mutacao de um sitio
    # so: a chave aparece na declaracao, na verificacao, no `add` e no
    # `discard`, e uma mutacao que mudasse um deles sozinho media outra
    # coisa — um registo que nunca casa, ou um `TypeError` em todo o lado.
    #
    # A suite e a `pycore_unit` e nao a de isolamento: contra um PostgreSQL
    # real as duas chaves comportam-se igual, e e por isso que esta divergiu
    # sem ninguem notar durante dois meses.
    ("helper: a chave do registo volta a ser o endereco do objecto", GUARD_PY,
     '_EM_USO: weakref.WeakSet = weakref.WeakSet()\n'
     '#: O trinco **fica**: a `WeakSet` resolve a identidade, nao a corrida entre\n'
     '#: *threads*. Sao duas coisas, e so uma delas mudou.\n'
     '_TRINCO_EM_USO = threading.Lock()\n'
     '\n'
     '\n'
     '@contextlib.contextmanager\n'
     'def _exclusiva(conexao):\n'
     '    """Reserva a ligacao ate a transaccao acabar; a segunda entrada levanta."""\n'
     '    with _TRINCO_EM_USO:\n'
     '        if conexao in _EM_USO:\n'
     '            raise LigacaoEmUso(\n'
     '                "esta ligacao ja esta dentro de uma transaccao de `tenant_guard`: "\n'
     '                "uma segunda sobrepunha o contexto de tenant da primeira e "\n'
     '                "confirmava o trabalho dela. Uma ligacao por pedido, e uma "\n'
     '                "transaccao de cada vez por ligacao."\n'
     '            )\n'
     '        _EM_USO.add(conexao)\n'
     '    try:\n'
     '        yield\n'
     '    finally:\n'
     '        with _TRINCO_EM_USO:\n'
     '            _EM_USO.discard(conexao)\n',
     '_EM_USO: set[int] = set()\n'
     '_TRINCO_EM_USO = threading.Lock()\n'
     '\n'
     '\n'
     '@contextlib.contextmanager\n'
     'def _exclusiva(conexao):\n'
     '    """Reserva a ligacao ate a transaccao acabar; a segunda entrada levanta."""\n'
     '    chave = id(conexao)\n'
     '    with _TRINCO_EM_USO:\n'
     '        if chave in _EM_USO:\n'
     '            raise LigacaoEmUso(\n'
     '                "esta ligacao ja esta dentro de uma transaccao de `tenant_guard`: "\n'
     '                "uma segunda sobrepunha o contexto de tenant da primeira e "\n'
     '                "confirmava o trabalho dela. Uma ligacao por pedido, e uma "\n'
     '                "transaccao de cada vez por ligacao."\n'
     '            )\n'
     '        _EM_USO.add(chave)\n'
     '    try:\n'
     '        yield\n'
     '    finally:\n'
     '        with _TRINCO_EM_USO:\n'
     '            _EM_USO.discard(chave)\n', PYCORE_UNIT),
    # ------------------------------------------------------------- KAM-066
    #
    # O criterio 8 do bloco pede a prova nas duas direccoes, e e a parte que
    # faz a diferenca entre uma suite e um portao: «uma suite de isolamento que
    # fica verde com a RLS desligada e pior do que nao ter suite, porque da
    # confianca». Cada mutacao destas apaga **uma** verificacao do *harness*, e
    # o que tem de a matar sao as baterias dele.
    ("isolamento: a enumeracao ignora as rotas de Python", ISO_ENUM,
     "    return _rotas_ts(raiz) + _rotas_python(raiz)",
     "    return _rotas_ts(raiz)", ISOLAMENTO_UNIT),
    # Sem o sentinela, um tipo de superficie que deixe de ser lido passa por
    # «conforme» — e a cobertura de 100% passa a ser sobre zero itens.
    ("isolamento: um tipo de superficie vazio deixa de ser erro", ISO_ENUM,
     "    vazios = [tipo for tipo, lista in por_tipo(itens).items() if not lista]",
     "    vazios = []", ISOLAMENTO_UNIT),
    # A mutacao mais directa do criterio 2: um item sem caso deixa de falhar.
    ("isolamento: um item sem caso deixa de ser achado", ISO_CASOS,
     "        if tem_caso or tem_dispensa:",
     "        if tem_caso or tem_dispensa or True:", ISOLAMENTO_UNIT),
    # O trinco que impede a valvula de virar porta: um credor inventado passa.
    ("isolamento: um credor fora do backlog passa", ISO_CASOS,
     "        if credor not in tickets:", "        if False:", ISOLAMENTO_UNIT),
    # O limpador de comentarios volta a ser cego as cadeias de caracteres.
    # **E a mutacao do defeito que a correccao de outro achado abriu:** o
    # varrimento de comentarios entrou neste ticket pela revisao adversarial
    # (uma rota comentada estava a ser contada), e a expressao regular que a
    # fechou nao sabia o que era um literal — o `/*` dentro de
    # `api.use("/internal/*", ...)` abria um comentario falso e o proximo `*/`
    # do ficheiro fechava-o, apagando o codigo entre os dois. Medido a
    # 2026-11-05 no `services/com/src/api/interna.ts` do KAM-178: as **sete**
    # rotas `POST /internal/...` ficaram invisiveis a enumeracao, nem como item
    # nem como indeciso, e o portao dava verde sobre 24 das 31 rotas.
    #
    # **Provada por execucao**: com esta mutacao aplicada a mao, morrem **tres**
    # asercoes em 39 — as duas metades (`/*` e `//`) do
    # `test_um_literal_com_barra_e_asterisco_nao_cega_o_resto` da enumeracao e o
    # `test_num_ts_um_literal_com_barra_e_asterisco_nao_esconde_o_que_vem_depois`
    # do *lint* —, e as restantes continuam verdes. O canario do *lint* teve de
    # ser **redisposto** para morder: a primeira versao punha o `*/` antes do
    # `set_config` e o achado aparecia de qualquer maneira. Fica dito porque um
    # canario que passa com a mutacao aplicada e um canario morto.
    ("isolamento: o limpador de comentarios volta a ser cego as cadeias",
     ISO_TEXTO, "        if caracter in _FECHOS:", "        if False:",
     ISOLAMENTO_UNIT),
    # Um ciclo sobre uma lista de caminhos volta a dar **um** indeciso em vez de
    # um item por caminho. Nao e falso — um indeciso tambem para o *gate* —, mas
    # conta 1 superficie onde ha 7, e uma oitava entrada na lista deixa de mudar
    # a enumeracao. E o criterio 2 a medir-se a si mesmo.
    ("isolamento: um ciclo sobre uma lista de rotas volta a ser indeciso",
     ISO_ENUM,
     "                do_ciclo = _caminhos_do_ciclo(alvo, ciclos, listas)",
     "                do_ciclo = None", ISOLAMENTO_UNIT),
    # O *lint* deixa de reconhecer o `false` escrito a letra.
    ("isolamento: o lint aceita set_config de sessao a letra", ISO_LINTS,
     "_FALSIDADE = (\"false\", \"'false'\", '\"false\"')",
     "_FALSIDADE = ()", ISOLAMENTO_UNIT),
    # A regra 3 do *lint*: deixa de ir ver o que os chamadores passam. E a
    # regra que apanha o unico sitio real deste conjunto, e nenhuma das outras
    # duas o via — o SQL esta correcto e e **a chamada** que esta errada.
    ("isolamento: o lint deixa de ver os chamadores do is_local", ISO_LINTS,
     "                valores, indecisos = _is_local_dos_chamadores(raiz, nome)",
     "                valores, indecisos = set(), []", ISOLAMENTO_UNIT),
    # O oraculo deixa de encontrar. Sem a sonda positiva do
    # `confirmar_que_morde`, esta mutacao tornava verdes **todas** as
    # afirmacoes de «zero canarios» da suite — que e precisamente o cenario que
    # o criterio 8 manda provar.
    ("isolamento: o oraculo deixa de encontrar o canario", ISO_ORACULO,
     "            posicao = texto.find(proibido)", "            posicao = -1",
     ISOLAMENTO_UNIT),
    # O eixo do contacto, contra a base: a leitura deixa de filtrar por
    # contacto. **Nao ha RLS que a apanhe** — X e Y estao no mesmo tenant e a
    # politica `tenant_iso` deixa passar os dois —, pelo que esta e a unica
    # mutacao deste ficheiro que so o C-01 mata.
    #
    # shortcut: esta mutacao esta conferida por `--aplicaveis` e **nao esta
    # provada por execucao**. A linha de base da `tests_isolamento` na copia
    # fica vermelha porque o condutor de TypeScript nao termina lá — os quatro
    # casos de `precisa="node"` saem com `executado: false` —, e a causa nao
    # ficou isolada: na arvore real os mesmos casos correm verdes (83 ensaios,
    # 572,7 s, OK a 2026-11-05, ja com o grupo `com-interna`; 96 s no CI, onde ha
    # `node` no PATH e o condutor nao paga arranque de contentor por grupo). Enquanto isto durar, a prova por mutacao do eixo do contacto
    # e NAO VERIFICADA. Revisto quando a tarefa nocturna de mutacoes correr
    # sobre este ficheiro pela primeira vez — que e quando o defeito aparece num
    # artefacto em vez de na maquina de quem o escreveu —, pelo Engenheiro de
    # Plataforma.
    ("isolamento: a leitura do contacto deixa de filtrar por contacto", ISO_C01,
     '            f"SELECT {coluna}::text FROM {schema}.{tabela} WHERE contact_id = %s",',
     '            f"SELECT {coluna}::text FROM {schema}.{tabela}",', ISOLAMENTO),
    # **A metade do criterio 8 que e alcancavel, e a razao por que esta e que e.**
    #
    # O criterio pede «remover o `WHERE tenant_id` de uma funcao de repositorio
    # torna X-02/X-03 vermelhos». Com a RLS em `FORCE` isso nao da: o predicado
    # do repositorio e a camada **de cima**, e tirando-o fica a politica
    # `tenant_iso` a recusar — a leitura devolve zero linhas e o caso continua
    # verde, por outra razao. A leitura esta devolvida a quem escreveu o
    # criterio, no «o que nao se cumpre» do bloco.
    #
    # Esta mutacao e o mesmo pedido na camada onde a barreira **vive**: o
    # `ctxDoPedido` da API interna do COM constroi o `ctx` com o tenant do
    # cabecalho `x-kamba-tenant` e nunca do corpo, e esta mutacao faz um campo do
    # corpo ganhar-lhe. Os tres ataques do `X-01/ts/com-interna` mandam
    # `tenant_id` de B no corpo, pelo que dois dos tres passam a chamar a porta
    # com o `ctx` de B — a marca `ctx` do relatorio passa de `a` a
    # `outro-tenant` e o caso fica vermelho. **Nao ha RLS que a apanhe**: nao
    # ha base nenhuma neste caminho, e e precisamente por isso que ele precisa
    # de caso proprio.
    #
    # **Provada por execucao a 2026-11-05, e contra codigo de producao e nao
    # contra o proprio aparelho** — que e a diferenca entre esta e as outras
    # mutacoes do *harness*. Aplicada a mao ao `interna.ts`, o condutor correu o
    # grupo `com-interna` na arvore mutada e a marca do relatorio passou de
    # `ctx=a` a `ctx=outro-tenant`; o caso registado sobre esse relatorio deu
    # **sete achados, um por rota**, cada um a nomear o `ctx` deslocado. A
    # arvore foi restaurada e o `--aplicaveis` confirmou 0 nao aplicaveis.
    ("isolamento: a API interna do COM le o tenant do corpo", COM_API_INTERNA,
     "    tenantId: tenantHeader.toLowerCase(),",
     '    tenantId: String(corpo["tenant_id"] ?? tenantHeader).toLowerCase(),',
     ISOLAMENTO),
    # **A primeira metade do criterio 8, ao pe da letra, e agora possivel.**
    #
    # O criterio pede «remover o `WHERE tenant_id` de uma funcao de repositorio
    # torna X-02/X-03 vermelhos», e a leitura que eu devolvi dizia que com a RLS
    # em `FORCE` isso nao da: tirar o predicado do repositorio deixa a politica
    # a recusar, e o caso fica verde por outra razao. Isso continua verdade para
    # o eixo do **tenant**.
    #
    # No eixo do **contacto** nao ha politica a tapar o buraco: X e Y estao no
    # mesmo tenant e a `tenant_iso` deixa passar os dois. Logo tirar o
    # `contact_id = $2` da `SQL_COTACAO_VALIDA` — que o KAM-179 acrescentou por
    # decisao do fundador de 2026-11-04 — **tem** de avermelhar o
    # `C-01/consultas`, e nada o apanha se nao for esta bateria. E a mutacao que
    # este ticket existia para poder escrever, e so se pode escrever desde que o
    # predicado existe: enquanto nao existia, a bateria fixava a ausencia.
    ("cotacoes: a leitura perde o predicado do contacto", COM_CONSULTAS_PRODUTOS,
     "     AND contact_id = $2", "     AND $2 = $2", ISOLAMENTO),
    ("catalogo: a descoberta ignora o schema platform", CATALOGO,
     'SCHEMAS_DE_SISTEMA = ("pg_catalog", "information_schema", "pg_toast")',
     'SCHEMAS_DE_SISTEMA = ("pg_catalog", "information_schema", "pg_toast", "platform")',
     ISOLAMENTO),
    # ------------------------------------------- KAM-004, revisao adversarial
    # As nove que **sobreviveram** a primeira versao dos testes (ANALISE-07).
    ("resolvedor: GRANT INSERT em tenants e tenant_channels (gate 6)", REV2,
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_resolver")\n',
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_resolver")\n'
     '    op.execute("GRANT INSERT ON platform.tenants, platform.tenant_channels TO kamba_resolver")\n',
     ISOLAMENTO),
    ("resolvedor: GRANT INSERT em tenants e tenant_channels (gate 8)", REV2,
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_resolver")\n',
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_resolver")\n'
     '    op.execute("GRANT INSERT ON platform.tenants, platform.tenant_channels TO kamba_resolver")\n'),
    ("resolvedor: GRANT INSERT so em tenant_channels (gate 6)", REV2,
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_resolver")\n',
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_resolver")\n'
     '    op.execute("GRANT INSERT ON platform.tenant_channels TO kamba_resolver")\n',
     ISOLAMENTO),
    ("resolvedor: GRANT UPDATE (estado) sem politica (gate 6)", REV2,
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_resolver")\n',
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_resolver")\n'
     '    op.execute("GRANT UPDATE (estado) ON platform.tenant_channels TO kamba_resolver")\n',
     ISOLAMENTO),
    # O texto mudou com o KAM-005 (`AND NOT c.relispartition`, que tirou as
    # particoes da descoberta e as passou para `verificar_particoes`). A mutacao
    # continua a ser a mesma: tirar as tabelas particionadas (`'p'`) da
    # descoberta, e a apanha e a contagem do X-05 — o `events_log` e uma delas.
    ("catalogo: a descoberta ignora tabelas particionadas", CATALOGO,
     "WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition ",
     "WHERE c.relkind IN ('r') AND NOT c.relispartition ", ISOLAMENTO),
    # KAM-005: a descoberta de particoes deixa de excluir indices. O
    # `pg_inherits` liga tambem um indice particionado aos seus filhos, e o
    # `pg_attribute` tem linhas para as colunas de um indice: sem o filtro, o
    # X-05 pedia uma politica de RLS **num indice** (medido, e corrigido).
    # **Os dois filtros juntos, e nao so o do filho.** A versao que tirava so o
    # `c.relkind` era *equivalente*, e sobreviveu a noite de 2026-10-26: o
    # filtro do **pai**, na linha seguinte da mesma consulta, chega para excluir
    # um indice-particao, porque no `pg_inherits` ele pendura-se num indice pai
    # (`relkind = 'I'`) e nunca numa tabela. Uma mutacao que nao pode mudar
    # comportamento nao prova nada; tirados os dois, o
    # `test_a_particao_do_arquivo_nao_entra_na_descoberta` compara a lista
    # inteira e apanha-a.
    ("catalogo: a descoberta de particoes apanha indices", CATALOGO,
     "\"WHERE c.relispartition AND c.relkind IN ('r', 'p') \"\n"
     "        \"AND p.relkind IN ('r', 'p') AND a.attname = 'tenant_id' \"",
     "\"WHERE c.relispartition \"\n"
     "        \"AND a.attname = 'tenant_id' \"", ISOLAMENTO),
    ("catalogo: vistas materializadas fora da verificacao", CATALOGO,
     "WHERE c.relkind IN ('v', 'm')", "WHERE c.relkind IN ('v')", ISOLAMENTO),
    ("catalogo: public volta a ficar de fora", CATALOGO,
     'SCHEMAS_DE_SISTEMA = ("pg_catalog", "information_schema", "pg_toast")',
     'SCHEMAS_DE_SISTEMA = ("pg_catalog", "information_schema", "pg_toast", "public")',
     ISOLAMENTO),
    ("catalogo: so um nome de coluna alternativo conta", CATALOGO,
     "lower(a.attname) LIKE '%%tenant%%'", "a.attname = 'tenant'", ISOLAMENTO),
    ("guarda: basta politica de leitura numa das tabelas", GUARDA,
     "AND qual = 'true' AND current_user = ANY(roles)) = 2 ",
     "AND qual = 'true' AND current_user = ANY(roles)) >= 1 "),
    ("guarda: qualquer comando conta como leitura", GUARDA,
     "AND permissive = 'PERMISSIVE' AND cmd IN ('SELECT', 'ALL') ",
     "AND permissive = 'PERMISSIVE' "),
    ("guarda: qualquer predicado conta como leitura total", GUARDA,
     "AND qual = 'true' AND current_user = ANY(roles)) = 2 ",
     "AND current_user = ANY(roles)) = 2 "),
    ("guarda: restritiva so procurada em tenant_channels", GUARDA,
     '"' + " " * 27 + "AND c.relname IN ('tenants', 'tenant_channels')",
     '"' + " " * 27 + "AND c.relname IN ('tenant_channels')"),
    ("guarda: restritiva para PUBLIC nao conta", GUARDA,
     "AND (0 = ANY(p.polroles) ", "AND (false "),
    ("guarda: restritiva FOR ALL nao conta", GUARDA,
     "AND p.polcmd IN ('r', '*') ", "AND p.polcmd IN ('r') "),
    ("guarda: restritiva de escrita volta a cegar", GUARDA,
     "AND p.polcmd IN ('r', '*') ", "AND true "),
    ("downgrade da 0002: nao revoga os GRANT do resolvedor", REV2,
     '"FROM kamba_resolver"', '"FROM kamba_batch"'),
    ("downgrade da 0002: nao revoga o USAGE do resolvedor", REV2,
     'op.execute("REVOKE USAGE ON SCHEMA platform FROM kamba_resolver")', "pass"),
    ("downgrade da 0002: disable_tenant_rls deixa o FORCE", RLS,
     'op.execute(f"ALTER TABLE {alvo} NO FORCE ROW LEVEL SECURITY")', "pass"),
    # ---------------------------------------------------------------- KAM-008
    # A revisao 0003 e o papel `kamba_identity`: o que o **schema** garante.
    ("0003: SELECT em contact_endpoints dado a kamba_app", REV3,
     '    op.execute("GRANT DELETE ON platform.contact_endpoints TO kamba_identity")\n',
     '    op.execute("GRANT DELETE ON platform.contact_endpoints TO kamba_identity")\n'
     '    op.execute("GRANT SELECT ON platform.contact_endpoints TO kamba_app")\n'),
    ("0003: phone_hmac legivel por kamba_app", REV3,
     '"contact_id", "tenant_id", "criado_at", "erased_at", "merged_into", "merged_at",\n)',
     '"contact_id", "tenant_id", "criado_at", "erased_at", "merged_into", "merged_at",\n'
     '    "phone_hmac",\n)'),
    ("0003: kamba_batch le o cofre", REV3,
     '    op.execute("GRANT DELETE ON platform.contact_endpoints TO kamba_identity")\n',
     '    op.execute("GRANT DELETE ON platform.contact_endpoints TO kamba_identity")\n'
     '    op.execute("GRANT SELECT ON platform.contact_endpoints, platform.contact_deks TO kamba_batch")\n'),
    ("0003: UPDATE de tenant_id dado a kamba_identity", REV3,
     '"contacts": ("phone_hmac", "hmac_kid", "erased_at", "merged_into", "merged_at"),',
     '"contacts": ("phone_hmac", "hmac_kid", "erased_at", "merged_into", "merged_at", "tenant_id"),'),
    ("0003: DELETE em contacts dado a kamba_identity", REV3,
     '"GRANT DELETE ON platform.contact_endpoints TO kamba_identity"',
     '"GRANT DELETE ON platform.contact_endpoints, platform.contacts TO kamba_identity"'),
    ("0003: UNIQUE do bsuid sem tenant", REV3,
     "CONSTRAINT contact_endpoints_bsuid_uq UNIQUE (tenant_id, hmac_kid, bsuid_hmac),",
     "CONSTRAINT contact_endpoints_bsuid_uq UNIQUE (hmac_kid, bsuid_hmac),"),
    ("0003: coluna de BSUID em claro acrescentada", REV3,
     "          bsuid_enc     bytea,\n", "          bsuid_enc     bytea,\n          bsuid         text,\n"),
    ("0003: phone_enc em text", REV3,
     "          phone_enc     bytea,", "          phone_enc     text,"),
    ("0003: FK do dono sem o tenant", REV3,
     "          FOREIGN KEY (id, owner_contact_id)\n"
     "          REFERENCES platform.contacts (tenant_id, contact_id)\n",
     "          FOREIGN KEY (owner_contact_id)\n"
     "          REFERENCES platform.contacts (contact_id)\n"),
    ("0003: FK do dono nao diferida", REV3,
     "          REFERENCES platform.contacts (tenant_id, contact_id)\n"
     "          DEFERRABLE INITIALLY DEFERRED\n",
     "          REFERENCES platform.contacts (tenant_id, contact_id)\n"),
    ("0003: FK do dono validada com o FORCE ligado", REV3,
     '    op.execute("ALTER TABLE platform.tenants NO FORCE ROW LEVEL SECURITY")\n', ""),
    ("0070: FORCE de tenants nao reposto (gate 8)", REV_CANAL_DO_DONO,
     '    op.execute(f"ALTER TABLE {TENANTS} FORCE ROW LEVEL SECURITY")\n', ""),
    ("0070: FORCE de tenants nao reposto (gate 6)", REV_CANAL_DO_DONO,
     '    op.execute(f"ALTER TABLE {TENANTS} FORCE ROW LEVEL SECURITY")\n', "",
     ISOLAMENTO),
    ("0003: contact_endpoints fica sem RLS", REV3,
     "    for tabela in TABELAS_DE_TENANT:\n        rls.enable_tenant_rls(tabela)\n",
     "    for tabela in TABELAS_DE_TENANT[:2]:\n        rls.enable_tenant_rls(tabela)\n",
     ISOLAMENTO),
    ("0003: downgrade sem copia logica", REV3,
     '    rls.disable_tenant_rls("contacts")\n\n    _copia_logica()\n',
     '    rls.disable_tenant_rls("contacts")\n'),
    ("0003: copia logica feita com a RLS ligada", REV3,
     '    rls.disable_tenant_rls("contact_endpoints")\n'
     '    rls.disable_tenant_rls("contact_deks")\n'
     '    rls.disable_tenant_rls("contacts")\n\n    _copia_logica()\n',
     '    _copia_logica()\n\n    rls.disable_tenant_rls("contact_endpoints")\n'
     '    rls.disable_tenant_rls("contact_deks")\n'
     '    rls.disable_tenant_rls("contacts")\n'),
    ("0003: copia logica escreve por cima", REV3,
     "os.O_WRONLY | os.O_CREAT | os.O_EXCL", "os.O_WRONLY | os.O_CREAT | os.O_TRUNC"),
    ("0003: downgrade nao revoga o USAGE de kamba_identity", REV3,
     'op.execute("REVOKE USAGE ON SCHEMA platform FROM kamba_identity")', "pass"),
    ("0003: contacto apagado pode guardar o HMAC do telefone", REV3,
     "CHECK ((erased_at IS NULL AND merged_into IS NULL) OR phone_hmac IS NULL)",
     "CHECK (true)"),
    ("0003: telefone guardado sem finalidade nem prazo", REV3,
     "               AND finalidade IS NOT NULL AND expira_at IS NOT NULL)", "               )"),
    ("0003: duas versoes de chave actuais", REV3,
     "ON platform.hmac_key_versions (estado) WHERE estado = 'actual'",
     "ON platform.hmac_key_versions (kid) WHERE estado = 'actual'"),
    ("0003: DEK destruida que guarda o embrulho", REV3,
     "CHECK ((wrapped_dek IS NULL) = (destroyed_at IS NOT NULL))", "CHECK (true)"),
    ("0003: endpoint pode apontar para o contacto de outro tenant", REV3,
     "            FOREIGN KEY (tenant_id, contact_id)\n"
     "            REFERENCES platform.contacts (tenant_id, contact_id),\n"
     "          CONSTRAINT contact_endpoints_dek_fk",
     "            FOREIGN KEY (contact_id)\n"
     "            REFERENCES platform.contacts (contact_id),\n"
     "          CONSTRAINT contact_endpoints_dek_fk"),
    ("bootstrap: kamba_identity com BYPASSRLS (gate 8)", BOOT,
     '"kamba_identity": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"',
     '"kamba_identity": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS"'),
    ("bootstrap: kamba_identity com BYPASSRLS (gate 6)", BOOT,
     '"kamba_identity": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"',
     '"kamba_identity": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS"',
     ISOLAMENTO),
    # O modulo de identidade (TypeScript), contra a base: suite `tests_identidade`.
    ("identidade: HMAC de pesquisa sem o tenant", ID_CRIPTO,
     ".update(`${DOMINIO_DE_PESQUISA}\\0${tipo}\\0${tenant}\\0`, \"utf8\")",
     ".update(`${DOMINIO_DE_PESQUISA}\\0${tipo}\\0`, \"utf8\")", IDENTIDADE),
    ("identidade: contexto da cifra sem a DEK", ID_CRIPTO,
     "`${DOMINIO_DE_CIFRA}\\0${campo}\\0${tenant}\\0${dekId}`",
     "`${DOMINIO_DE_CIFRA}\\0${campo}\\0${tenant}`", IDENTIDADE),
    ("identidade: sujeito_ref com a mesma chave em todos os meses", ID_CHAVES,
     "const ref = `${REF_CHAVE_DE_EPOCA}/${epoca}`;",
     "const ref = `${REF_CHAVE_DE_EPOCA}/202610`;", IDENTIDADE),
    # O criterio 9 do KAM-008 emendado (fundador, 2026-11-20): em `prod` o
    # provedor de ambiente arranca, e o que se recusa e arrancar sem as chaves.
    # A primeira muta a ligacao (o `arrancar` deixa de chamar a verificacao), a
    # segunda a funcao, e a terceira deixa cair a chave de pesquisa.
    ("identidade: prod arranca sem conferir as chaves", ID_SERVICO,
     'if (ambiente === "prod") {', "if (false) {", IDENTIDADE),
    ("identidade: a falta de chaves no arranque nao recusa", ID_CHAVES,
     "if (falhas.length > 0) throw", "if (false) throw", IDENTIDADE),
    ("identidade: o arranque em prod so confere a KEK", ID_SERVICO,
     "opcoes.soLeEndpoints === true ? [REF_KEK] : [REF_KEK, REF_CHAVE_DE_PESQUISA]",
     "[REF_KEK]", IDENTIDADE),
    ("identidade: provedor de dev arranca em prod", ID_CHAVES,
     "if (chaves.ambiente !== declarado) {", "if (false) {", IDENTIDADE),
    ("identidade: pesquisa do BSUID so com a chave actual", ID_SERVICO,
     '        kids.anterior,\n'
     '        chaveAnterior === null ? null : hmacDePesquisa(chaveAnterior, tenant, "bsuid", bsuid),',
     "        null,\n        null,", IDENTIDADE),
    ("identidade: pesquisa do telefone so com a chave actual", ID_SERVICO,
     "        kids.anterior,\n        hmacAnteriorDoTelefone,\n      ]);",
     "        null,\n        null,\n      ]);", IDENTIDADE),
    ("identidade: eraseContact nao destroi a DEK", ID_SERVICO,
     "const deksDestruidas = await executar(cliente, SQL.DESTRUIR_DEKS, [tenant, alvo.id]);",
     "const deksDestruidas = 1;", IDENTIDADE),
    ("identidade: eraseContact nao apaga os endpoints", ID_SERVICO,
     "const endpointsApagados = await executar(cliente, SQL.APAGAR_ENDPOINTS, [tenant, alvo.id]);",
     "const endpointsApagados = 2;", IDENTIDADE),
    ("identidade: apagar um absorvido nao chega a quem o absorveu", ID_SERVICO,
     "      if (estado.mergedInto === null) return estado;\n      procurado = estado.mergedInto;",
     "      return estado;", IDENTIDADE),
    ("identidade: a fusao fica com o mais novo", ID_SERVICO,
     "if (diferenca !== 0) return diferenca < 0 ? [a, b] : [b, a];",
     "if (diferenca !== 0) return diferenca < 0 ? [b, a] : [a, b];", IDENTIDADE),
    ("identidade: numero reatribuido funde duas pessoas", ID_SERVICO,
     "      if (outraPessoa) {", "      if (outraPessoa && false) {", IDENTIDADE),
    ("identidade: a fusao nao chama os ganchos", ID_SERVICO,
     "    for (const gancho of this.#ganchos) {\n"
     "      await gancho({ cliente, tenantId: tenant, de: sai.id, para: fica.id });\n    }\n",
     "", IDENTIDADE),
    ("identidade: a fusao deixa as DEK no absorvido", ID_SERVICO,
     "    await executar(cliente, SQL.MOVER_DEKS, [tenant, sai.id, fica.id]);\n", "",
     IDENTIDADE),
    ("identidade: corridas nao se repetem", ID_SERVICO,
     "        if (!repetivel(erro)) throw erro;", "        throw erro;", IDENTIDADE),
    ("identidade: rekeyLookup marca a versao sem recalcular o HMAC", ID_SERVICO,
     '              hmacDePesquisa(chave, tenant, "bsuid", bsuid),\n              kid,',
     '              hmacDePesquisa(chave, tenant, "telefone", bsuid),\n              kid,',
     IDENTIDADE),
    ("identidade: rekeyLookup aceita uma versao que nao e a actual", ID_SERVICO,
     '    if (linha === undefined || linha.estado !== "actual") throw new KidNaoActualError(kid);',
     "    if (linha === undefined) throw new KidNaoActualError(kid);", IDENTIDADE),
    ("identidade: iniciarRotacao por cima de outra", ID_SERVICO,
     '        if (anterior !== undefined) throw new RotacaoEmCursoError(texto(anterior, "kid"));\n',
     "", IDENTIDADE),
    ("identidade: telefone guardado em claro", ID_SERVICO,
     '            cifrar(dek, telefone, contextoDaCifra(tenant, dekId, "phone_enc")),',
     '            Buffer.from(telefone, "utf8"),', IDENTIDADE),
    ("identidade: BSUID guardado em claro", ID_SERVICO,
     '            cifrar(dek, bsuid, contextoDaCifra(tenant, dekId, "bsuid_enc")),',
     '            Buffer.from(bsuid, "utf8"),', IDENTIDADE),
    ("identidade: trocar de numero deixa a cifra do antigo", ID_SERVICO,
     # KAM-208: o bloco ganhou o apagamento do pseudonimo sem tenant antes da
     # `}`; a mutacao tira so o dos telefones, que e o que ela mede.
     "        if (telefoneDoContacto !== null && !eOMesmoNumero) {\n"
     "          await executar(cliente, SQL.APAGAR_TELEFONES, [tenant, contacto]);\n",
     "        if (telefoneDoContacto !== null && !eOMesmoNumero) {\n", IDENTIDADE),
    # ----------------------------------- KAM-008, revisao adversarial (ANALISE-08)
    # As que **sobreviveram** a primeira versao dos testes, mais as dos defeitos
    # que as duas revisoes encontraram.
    ("identidade: versoes de chave lidas sem tranca (corrida com a rotacao)", ID_SQL,
     "export const KIDS_VIVOS = `${VERSOES_VIVAS} FOR SHARE`;",
     "export const KIDS_VIVOS = VERSOES_VIVAS;", IDENTIDADE),
    ("identidade: eraseContact destroi as DEK do tenant inteiro", ID_SQL,
     '"WHERE tenant_id = $1 AND contact_id = $2 AND destroyed_at IS NULL";',
     '"WHERE tenant_id = $1 AND $2::uuid IS NOT NULL AND destroyed_at IS NULL";', IDENTIDADE),
    ("identidade: eraseContact apaga os endpoints do tenant inteiro", ID_SQL,
     '"DELETE FROM platform.contact_endpoints WHERE tenant_id = $1 AND contact_id = $2";',
     '"DELETE FROM platform.contact_endpoints WHERE tenant_id = $1 AND $2::uuid IS NOT NULL";',
     IDENTIDADE),
    ("identidade: a fusao move os endpoints do tenant inteiro", ID_SQL,
     '"UPDATE platform.contact_endpoints SET contact_id = $3 " +\n'
     '  "WHERE tenant_id = $1 AND contact_id = $2";',
     '"UPDATE platform.contact_endpoints SET contact_id = $3 " +\n'
     '  "WHERE tenant_id = $1 AND $2::uuid IS NOT NULL";', IDENTIDADE),
    ("identidade: a fusao nao larga o numero antigo de quem tem o BSUID", ID_SERVICO,
     "    if (a.phoneHmac !== null) await this.#tirarTelefone(cliente, tenant, a.id);\n", "",
     IDENTIDADE),
    ("identidade: rever o mesmo numero na janela apaga a cifra", ID_SERVICO,
     "        if (telefoneDoContacto !== null && !eOMesmoNumero) {",
     "        if (telefoneDoContacto !== null) {", IDENTIDADE),
    ("identidade: lerEndpoints serve telefones fora do prazo", ID_SQL,
     '  "AND (e.expira_at IS NULL OR e.expira_at > now()) " +\n', "", IDENTIDADE),
    ("canarios: a procura deixa de ver a forma hexadecimal do bytea", ID_SUITE,
     'canario.encode("ascii").hex().encode("ascii")',
     'canario.encode("ascii").hex().upper().encode("ascii")', IDENTIDADE),
    ("canarios: a procura deixa de ver a forma em texto", ID_SUITE,
     'return canario.encode("ascii"), canario.encode("ascii").hex().encode("ascii")',
     'return canario.encode("ascii").hex().encode("ascii"), canario.encode("ascii").hex().encode("ascii")',
     IDENTIDADE),
    ("0003: politica a mais que abre contacts a kamba_app (gate 6)", REV3,
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_identity")\n',
     '    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_identity")\n'
     '    op.execute("CREATE POLICY app_le_tudo ON platform.contacts FOR SELECT TO kamba_app USING (true)")\n',
     ISOLAMENTO),
    ("0003: downgrade deixa os donos de tenant a apontar para nada", REV3,
     '    op.execute(\n        "UPDATE platform.tenants SET owner_contact_id = NULL "\n'
     '        "WHERE owner_contact_id IS NOT NULL"\n    )\n', ""),
    ("0003: copia logica sem as versoes de chave", REV3,
     'TABELAS_COPIADAS = ("hmac_key_versions", "contacts", "contact_deks", "contact_endpoints")',
     'TABELAS_COPIADAS = ("contacts", "contact_deks", "contact_endpoints")'),
    ("0003: copia logica sem os donos de tenant", REV3,
     '    for identificador, dono in op.get_bind().exec_driver_sql(SQL_DONOS):\n'
     '        yield "tenants", {"id": _celula(identificador), "owner_contact_id": _celula(dono)}\n',
     ""),
    ("0003: downgrade le os donos com o FORCE ligado", REV3,
     '    op.execute(\n        "ALTER TABLE platform.tenants NO FORCE ROW LEVEL SECURITY"\n    )\n',
     ""),
    ("0003: downgrade deixa tenants sem FORCE", REV3,
     '    op.execute(\n        "ALTER TABLE platform.tenants FORCE ROW LEVEL SECURITY"\n    )\n',
     ""),
    ("identidade: instrucao sem filtro de tenant", ID_SQL,
     '"DELETE FROM platform.contact_endpoints WHERE tenant_id = $1 AND contact_id = $2";',
     '"DELETE FROM platform.contact_endpoints WHERE contact_id = $2 AND $1::uuid IS NOT NULL";',
     IDENTIDADE),
    # ---------------------------------------------------------------- KAM-131
    # A segunda passagem do gate 9: os blobs que o intervalo do PR acrescenta.
    # Cada uma tem de ser apanhada por `tools/scan_secrets/tests/test_historia.py`
    # (suite `gate9`) ou, as do `ci.yaml` e do `Makefile`, por
    # `tools/lint_arch/tests/test_ci_gate9.py` (suite `gate9_ci`) — que existe
    # porque **nao ha lint de workflows** neste repositorio e o gate 9 passou a
    # depender de tres linhas de YAML e de um `fetch-depth`.
    ("KAM-131 historia: varre a historia toda e nao o intervalo", HIST,
     '"--objects", f"{base}..{head}")', '"--objects", f"{head}")', GATE9),
    # Nao ha mutacao a `candidatos = set(pares) | set(atribuicao)`: depois do
    # `-c`, o conjunto da travessia por objectos e um subconjunto do da
    # atribuicao, pelo que a mutacao que o reduz a um dos dois **sobrevive** —
    # e por equivalencia, nao por falta de teste. Fica a uniao como ultima
    # linha, e `Resultado.sem_atribuicao` conta o que so um dos lados alcance.
    # Ver a ANALISE-14 §3.3.
    #
    # As duas evasoes que a revisao adversarial construiu (ANALISE-14, A1 e A2)
    # passavam ambas pelo `-c`: sem ele o `git log --raw` nao imprime sequer o
    # cabecalho de um merge.
    ("KAM-131 historia: o `git log` deixa de ver o que um merge introduz", HIST,
     '        "-c",\n        "--no-abbrev",', '        "--no-abbrev",', GATE9),
    ("KAM-131 historia: a deteccao de mudancas de nome volta a ligar", HIST,
     '        "--no-renames",\n', "", GATE9),
    # O criterio 6 tem de valer nos dois sentidos da ordem alfabetica: a
    # primeira versao desta lista so tinha `[-1:]`, e `[:1]` sobrevivia.
    ("KAM-131 historia: so o ultimo caminho do blob e confrontado", HIST,
     "for caminho, commit in sorted(de_texto[sha].items()):",
     "for caminho, commit in sorted(de_texto[sha].items())[-1:]:", GATE9),
    ("KAM-131 historia: so o primeiro caminho do blob e confrontado", HIST,
     "        for caminho, commit in sorted(de_texto[sha].items()):",
     "        for caminho, commit in sorted(de_texto[sha].items())[:1]:", GATE9),
    ("KAM-131 historia: clone raso deixa de ser recusado", HIST,
     '"--is-shallow-repository").strip() == "true":',
     '"--is-shallow-repository").strip() == "nunca":', GATE9),
    ("KAM-131 historia: um PR sem base passa a varrer so a arvore", HIST,
     '    "pull_request": None,\n',
     '    "pull_request": "sem base: varre-se so a arvore",\n', GATE9),
    ("KAM-131 historia: um SHA a zeros deixa de contar como ausente", HIST,
     'return not limpo or set(limpo) == {"0"}', "return not limpo", GATE9),
    ("KAM-131 historia: os binarios passam a ser os unicos varridos", HIST,
     "if Path(caminho).suffix.lower() not in BINARIOS",
     "if Path(caminho).suffix.lower() in BINARIOS", GATE9),
    ("KAM-131 historia: o relatorio deixa de dizer o commit", HIST,
     'return f"{curto} {self.achado}\\n    blob {self.blob[:12]}"',
     'return f"{self.achado}"', GATE9),
    ("KAM-131 historia: um commit que nao e SHA volta a ser truncado", HIST,
     'curto = self.commit[:12] if _SHA.fullmatch(self.commit) else self.commit',
     "curto = self.commit[:12]", GATE9),
    # A contabilidade do relatorio: afirmar cobertura que nao houve e o defeito
    # que o proprio `scanner.py` conta ter tido em `_fragmentos`.
    ("KAM-131 historia: um blob que nao e UTF-8 conta como varrido", HIST,
     "            nao_decifraveis += 1\n            continue\n",
     "            varridos += 1\n            continue\n", GATE9),
    ("KAM-131 historia: os binarios saltados deixam de se contar", HIST,
     "saltados_por_extensao=len(blobs) - len(a_ler),",
     "saltados_por_extensao=0,", GATE9),
    # O intervalo invertido: a evasao do YAML trocado (A3).
    ("KAM-131 historia: um intervalo de zero commits deixa de ser erro", HIST,
     "    if nome not in EXIGEM_COMMITS:\n        return\n", "    return\n", GATE9),
    ("KAM-131 cli: um achado na historia deixa de reprovar", SEC_CLI,
     '        return 1\n\n    print(f"scan_secrets: limpo — {resultado.onde}")',
     '        return 0\n\n    print(f"scan_secrets: limpo — {resultado.onde}")',
     GATE9),
    ("KAM-131 cli: um intervalo irresoluvel passa a dar passagem", SEC_CLI,
     "        return 2\n\n    if resultado.achados:",
     "        return 0\n\n    if resultado.achados:", GATE9),
    ("KAM-131 cli: o modo so-arvore passa a dizer-se satisfeito", SEC_CLI,
     "NAO CORRIDA", "satisfeita", GATE9),
    ("KAM-131 cli: o modo so-arvore deixa de avisar no resumo do job", SEC_CLI,
     '"::warning title=gate 9::a passagem da historia NAO CORREU "',
     '"a passagem da historia nao correu "', GATE9),
    ("KAM-131 cli: o intervalo vazio deixa de ser confrontado", SEC_CLI,
     "        exigir_commits(argumentos.evento, resultado.commits)\n", "", GATE9),
    # A ancora leva o comentario de cima: o KAM-007 pos um segundo
    # `fetch-depth: 0` no `ci.yaml` (o do gate 7 compara com o ramo principal),
    # e a linha sozinha deixou de identificar um sitio so.
    ("KAM-131 ci: o checkout do gate 9 deixa de trazer a historia", CI_YAML,
     "          # nao verde em silencio (`historia.py:_resolver`).\n"
     "          fetch-depth: 0",
     "          # nao verde em silencio (`historia.py:_resolver`).\n"
     "          fetch-depth: 1", GATE9_CI),
    ("KAM-131 ci: a base do PR deixa de chegar ao gate 9", CI_YAML,
     "GATE9_BASE: ${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha || github.event.before }}",
     'GATE9_BASE: ""', GATE9_CI),
    # A troca que a revisao adversarial fez: as quatro assercoes de texto da
    # primeira versao continuavam todas a bater, e o gate passava a varrer um
    # intervalo invertido.
    ("KAM-131 ci: a base e a cabeca vao trocadas", CI_YAML,
     "          GATE9_BASE: ${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha || github.event.before }}\n"
     "          GATE9_HEAD: ${{ github.sha }}\n",
     "          GATE9_BASE: ${{ github.sha }}\n"
     "          GATE9_HEAD: ${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha || github.event.before }}\n",
     GATE9_CI),
    ("KAM-131 ci: o merge_group fica fail-closed sem chave de base", CI_YAML,
     " || github.event.merge_group.base_sha", "", GATE9_CI),
    ("KAM-131 make: o alvo ci-9 deixa de correr a segunda passagem", MAKEFILE,
     "'history', '--evento'", "'tree', '--evento'", GATE9_CI),
    # KAM-136 — o leitor de YAML. Nao e codigo de `db/`, mas as duas suites leem
    # dele `ci/rls_exceptions.yaml`, `ci/secdef_allowlist.yaml` e
    # `ci/thresholds.yaml`, e a copia leva-o (ver `_copiar`). Em `1fbe738` a
    # copia **nao** o levava e ninguem dava por isso (ANALISE-07 §…): estas
    # mutacoes tambem provam que a copia continua a leva-lo.
    #
    # So entram aqui as que estas suites **apanham**. O caso 1 do KAM-136 (`>-`
    # como primeira chave de um item) nao tem forma de ser apanhado por aqui:
    # nenhum ficheiro que estas suites leem usa essa forma. Esse prova-se na
    # suite do `lint_arch`, e a prova esta em `docs/evidencia/KAM-136.md`.
    ("kam136 isolamento: inteiro deixa de se converter", KYAML,
     '_INTEIRO = re.compile(r"^[-+]?(0|[1-9][0-9]*)$")',
     '_INTEIRO = re.compile(r"^(?!x)x$")',
     ISOLAMENTO),
    ("kam136 isolamento: lista vazia em fluxo deixa de ser lista", KYAML,
     '    if texto.strip("[] ") == "" and texto.startswith("["):\n        return []\n',
     '    if texto.strip("[] ") == "" and texto.startswith("["):\n        return texto\n',
     ISOLAMENTO),
    ("kam136 isolamento: comentarios deixam de ser removidos", KYAML,
     "            limpa, cortou = _sem_comentario(bruta, onde)",
     "            limpa, cortou = bruta, False",
     ISOLAMENTO),
    # A mesma familia do caso 1: as chaves seguintes do item desaparecem. Esta
    # morde pela suite de identidade, que le `minimo_linhas` do estrato
    # `critico` de `ci/thresholds.yaml` — e esse e a segunda chave do item.
    ("kam136 identidade: as chaves seguintes do item deixam de entrar", KYAML,
     "            primeiro.update(seguintes)\n",
     "",
     IDENTIDADE),
    # ------------------------------------------------------------------- KAM-005
    # Outbox, envelope e publicador. As da revisao correm no gate 8 (suite
    # `tests`); as que tiram RLS correm no gate 6 (`ISOLAMENTO`).
    ("guarda de telefone: a `evt_emitir` volta a recusar um UUID", REV_GUARDA_UUID,
     '    "platform.evt_emitir(text, smallint, uuid, text, text, jsonb, text, text[], uuid, uuid, text, text, timestamptz)",\n',
     ""),
    ("guarda de telefone: a excepcao da base passa a tirar qualquer telefone", REV_GUARDA_UUID,
     '((?<![0-9A-Fa-f])[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-)2449',
     '()2449'),
    ("guarda de telefone: a excepcao da base aceita um UUID colado a mais algarismos", REV_GUARDA_UUID,
     "2449([0-9]{8})(?![0-9A-Za-z])'",
     "2449([0-9]{8})'"),
    # Na `0146` e nao na `0004`: e ela que troca esta linha, e sem ela la a migracao recusava-se a subir.
    ("guarda de telefone: a base deixa de ler o texto", REV_GUARDA_UUID,
     "r\"'((?<!",
     "r\"'.*|((?<!"),
    ("guarda de telefone: a excepcao da base come o fim do UUID", REV_GUARDA_UUID,
     r"'\1u\2', 'g'",
     r"'\1u', 'g'"),
    ("0004: guarda de PII sem o padrao E.164", REV4,
     "IF p_payload::text ~ '\\+?244 ?9[0-9]{8}' OR p_payload::text ~ '\"\\+[0-9]{9,15}\"' THEN",
     "IF p_payload::text ~ '\\+?244 ?9[0-9]{8}' THEN"),
    ("0004: guarda de PII depois de escrever no outbox", REV4,
     "        BEGIN\n          IF p_payload::text ~",
     "        BEGIN\n          IF false AND p_payload::text ~"),
    ("0004: o contador nao incrementa (seq de uma sequencia)", REV4,
     "            DO UPDATE SET seq = platform.evt_agregado_seq.seq + 1\n"
     "            RETURNING seq INTO v_seq;",
     "            DO UPDATE SET seq = platform.evt_agregado_seq.seq\n"
     "            RETURNING seq + 1 INTO v_seq;"),
    ("0004: a particao usa oito filas em vez de dezasseis", REV4,
     "v_part := (hashtextextended(p_tenant::text || p_agg_id, 0) & 15)::smallint;",
     "v_part := (hashtextextended(p_tenant::text || p_agg_id, 0) & 7)::smallint;"),
    ("0004: a particao ignora o tenant", REV4,
     "v_part := (hashtextextended(p_tenant::text || p_agg_id, 0) & 15)::smallint;",
     "v_part := (hashtextextended(p_agg_id, 0) & 15)::smallint;"),
    ("0004: o envelope perde o seq do agregado", REV4,
     "'agregado', jsonb_build_object('tipo', p_agg_tipo, 'id', p_agg_id, 'seq', v_seq),",
     "'agregado', jsonb_build_object('tipo', p_agg_tipo, 'id', p_agg_id),"),
    ("0004: o envelope leva outro tenant que a coluna", REV4,
     "'tenant_id', p_tenant,\n                'ocorrido_em', p_ocorrido_em,",
     "'tenant_id', gen_random_uuid(),\n                'ocorrido_em', p_ocorrido_em,"),
    ("0004: evt_emitir passa a SECURITY DEFINER", REV4,
     "        RETURNS uuid LANGUAGE plpgsql AS $$",
     "        RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER AS $$"),
    ("0004: o arquivo ganha UPDATE para o publicador", REV4,
     'op.execute("GRANT SELECT, INSERT ON platform.events_log TO kamba_batch")',
     'op.execute("GRANT SELECT, INSERT, UPDATE ON platform.events_log TO kamba_batch")'),
    ("0004: o produtor ganha UPDATE no outbox", REV4,
     'op.execute("GRANT SELECT, INSERT ON platform.events_outbox TO kamba_app")',
     'op.execute("GRANT SELECT, INSERT, UPDATE ON platform.events_outbox TO kamba_app")'),
    ("0004: a particao DEFAULT passa a mensal", REV4,
     "          PARTITION OF platform.events_log DEFAULT",
     "          PARTITION OF platform.events_log\n"
     "          FOR VALUES FROM ('2026-11-01') TO ('2026-12-01')"),
    ("0004: o indice de pendentes deixa de ser parcial", REV4,
     "          ON platform.events_outbox (proxima_tentativa_at, id)\n"
     "          WHERE publicado_at IS NULL",
     "          ON platform.events_outbox (proxima_tentativa_at, id)"),
    ("0004: o outbox perde a unicidade do event_id", REV4,
     "          event_id             uuid NOT NULL\n"
     "                               CONSTRAINT events_outbox_event_id_uq UNIQUE,",
     "          event_id             uuid NOT NULL,"),
    ("0004: o outbox perde a unicidade do triplo do agregado", REV4,
     "          CONSTRAINT events_outbox_agregado_uq\n"
     "            UNIQUE (tenant_id, agregado_tipo, agregado_id, agregado_seq)\n",
     ""),
    # As duas que provam o desvio do achado 2: sem o `tenant_id` na unicidade e
    # no `ON CONFLICT`, o espaco de `seq` volta a ser global e um tenant corta a
    # emissao de outro.
    ("0004: a unicidade do triplo ignora o tenant", REV4,
     "            UNIQUE (tenant_id, agregado_tipo, agregado_id, agregado_seq)",
     "            UNIQUE (agregado_tipo, agregado_id, agregado_seq)"),
    ("0004: o contador do agregado ignora o tenant", REV4,
     "            ON CONFLICT (tenant_id, agregado_tipo, agregado_id)",
     "            ON CONFLICT (agregado_tipo, agregado_id)"),
    ("0004: o downgrade apaga os eventos sem pedir copia", REV4,
     "    contagens = _contar()\n    if not any(contagens.values()):\n        return\n",
     "    contagens = _contar()\n    return\n"),
    ("0004: a copia logica escreve por cima de uma anterior", REV4,
     "os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600",
     "os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600"),
    ("0004: o downgrade copia antes de desligar a RLS (le zero linhas)", REV4,
     '    rls.disable_tenant_rls("events_log_default")\n'
     '    rls.disable_tenant_rls("events_log")\n'
     '    rls.disable_tenant_rls("evt_agregado_seq")\n'
     '    rls.disable_tenant_rls("events_outbox")\n'
     "    _copia_logica()\n",
     "    _copia_logica()\n"
     '    rls.disable_tenant_rls("events_log_default")\n'
     '    rls.disable_tenant_rls("events_log")\n'
     '    rls.disable_tenant_rls("evt_agregado_seq")\n'
     '    rls.disable_tenant_rls("events_outbox")\n'),
    ("0004: o outbox fica sem RLS", REV4,
     '    "events_outbox",\n    "evt_agregado_seq",\n',
     '    "evt_agregado_seq",\n', ISOLAMENTO),
    ("0004: o contador do agregado fica sem RLS", REV4,
     '    "events_outbox",\n    "evt_agregado_seq",\n',
     '    "events_outbox",\n', ISOLAMENTO),
    ("0004: a particao do arquivo fica sem RLS propria", REV4,
     '    "events_log",\n    "events_log_default",\n)',
     '    "events_log",\n)', ISOLAMENTO),
    ("0004: o arquivo fica sem RLS", REV4,
     '    "events_log",\n    "events_log_default",\n)',
     '    "events_log_default",\n)', ISOLAMENTO),
    ("0004: o produtor ganha DELETE no outbox", REV4,
     'op.execute(\n        "GRANT SELECT, UPDATE, DELETE ON platform.events_outbox TO kamba_batch"\n    )',
     'op.execute(\n        "GRANT SELECT, UPDATE, DELETE ON platform.events_outbox TO kamba_app"\n    )'),
    # --------------------------------------------------- KAM-005, o publicador
    # Correm contra `tests_eventos` — PostgreSQL **e** fila reais. A medicao de
    # carga esta em `tests_eventos_carga`, a parte, para que cada uma destas
    # custe tres minutos e nao oito (ver o comentario dessa suite).
    # A mutacao central: trocar a ordem `add` -> `COMMIT` por `COMMIT` -> `add`.
    # E o modo de falha que o outbox existe para nao ter — um `kill -9` logo
    # depois do `COMMIT` deixava a linha publicada e o *job* por criar — e e o
    # criterio 3 que a apanha.
    # **O `addLote` tem de ser o que se move, e nao o arquivo.** A primeira
    # versao desta mutacao trocava a ordem `ARQUIVAR`/`MARCAR` ↔ `COMMIT` e
    # deixava o `addLote` onde estava — ou seja, o *job* continuava a ir a fila
    # **antes** do `COMMIT` e a propriedade do criterio 3 ficava intacta. Com o
    # `ON CONFLICT DO NOTHING` do `SQL_ARQUIVAR`, o `jobId = event_id` e o
    # `publicado_at` em ultimo, nenhum estado final observavel diferia: era
    # quase equivalente, e sobreviveu a noite de 2026-10-26. O gancho
    # `KAMBA_PUB_PARAR_APOS_ADD` congela **dentro** do `addLote`, antes das duas
    # variantes, pelo que o `TestKill9` nunca via a diferenca.
    #
    # Assim, o nome passa a dizer a verdade: confirma-se **antes** de por na
    # fila, que e o modo de falha que o outbox existe para nao ter — um
    # `kill -9` a seguir ao `COMMIT` deixa a linha publicada e o *job* por
    # criar. O `TestKill9` ve a janela: com o gancho a congelar depois do
    # `COMMIT`, nao ha *job* na fila e `pendentes()` da 0 em vez de 1.
    ("eventos: o publicador confirma antes de por na fila", EV_PUBLICADOR,
     "      await Promise.all(\n"
     "        [...porFila].map(([fila, trabalhos]) => this.#filas.addLote(fila, trabalhos)),\n"
     "      );\n"
     '      this.#metricas.contar(METRICA_PUBLICADOS, "entregue", jobs);\n'
     "\n"
     "      const ids = boas.map((p) => p.linha.id);\n"
     "      if (ids.length > 0) {\n"
     "        await this.#bd.query(SQL_ARQUIVAR, [ids]);\n"
     "        await this.#bd.query(SQL_MARCAR_PUBLICADO, [ids]);\n"
     "      }\n"
     '      await this.#bd.query("COMMIT");\n',
     "      const ids = boas.map((p) => p.linha.id);\n"
     "      if (ids.length > 0) {\n"
     "        await this.#bd.query(SQL_ARQUIVAR, [ids]);\n"
     "        await this.#bd.query(SQL_MARCAR_PUBLICADO, [ids]);\n"
     "      }\n"
     '      await this.#bd.query("COMMIT");\n'
     "      await Promise.all(\n"
     "        [...porFila].map(([fila, trabalhos]) => this.#filas.addLote(fila, trabalhos)),\n"
     "      );\n"
     '      this.#metricas.contar(METRICA_PUBLICADOS, "entregue", jobs);\n',
     EVENTOS),
    # Achado 1: a fase 1 deixa de cortar por agregado e passa a derrubar o lote.
    # A mutacao poe de volta o defeito que o achado 1 descreve.
    ("eventos: uma linha invalida volta a derrubar o lote", EV_PUBLICADOR,
     "      } catch (erro) {\n"
     "        const motivo = motivoDoErro(erro);\n"
     "        this.#metricas.contar(METRICA_ERROS, motivo);\n"
     "        // KAM-372: ao fim do tecto, o envelope inválido vai para a DLQ e **não**\n"
     "        // bloqueia o agregado: as linhas seguintes dele publicam-se, com a `seq`\n"
     "        // desta em falta. É a troca que o fundador escolheu (2026-12-18): um\n"
     "        // buraco na ordem, visível na DLQ, em vez de uma conversa parada para\n"
     "        // sempre atrás de um evento que nunca se vai ler.\n"
     "        if (\n"
     '          motivo === "envelope_invalido" &&\n'
     "          Number(linha.tentativas) + 1 >= TECTO_DE_TENTATIVAS &&\n"
     "          cabeNaDlq(linha.envelope)\n"
     "        ) {\n"
     "          mortas.push(linha);\n"
     "          continue;\n"
     "        }\n"
     '        this.#log?.warn({ outcome: "evt_bloqueado", error_code: motivo });\n'
     "        agregadosBloqueados.add(agregado);\n"
     "        adiadas.push(linha);\n"
     "      }\n",
     "      } catch (erro) {\n"
     "        const motivo = motivoDoErro(erro);\n"
     "        this.#metricas.contar(METRICA_ERROS, motivo);\n"
     '        this.#log?.warn({ outcome: "evt_bloqueado", error_code: motivo });\n'
     "        throw erro;\n"
     "      }\n",
     EVENTOS),
    # Achado 1, segunda metade: o corte deixa de ser por agregado e passa a ser
    # so da linha ma — o que perde a ordem causal do agregado dela.
    #
    # **Faltava-lhe a suite, e foi so isso que a fez sobreviver** a noite de
    # 2026-10-26. A entrada tinha quatro elementos e caia na omissao `tests`,
    # que nao le nem corre o `publicador.ts`; a irmã de cima leva `EVENTOS`, e a
    # divergencia entre as duas era o indicio. O
    # `test_a_linha_envenenada_arrasta_o_seu_agregado_e_mais_nenhum` ja afirma
    # exactamente o que ela quebra — `assertNotIn(terceira, publicados)`.
    ("eventos: o corte deixa de arrastar o resto do agregado", EV_PUBLICADOR,
     "      if (agregadosBloqueados.has(agregado)) {\n"
     "        adiadas.push(linha);\n"
     "        continue;\n"
     "      }\n",
     "", EVENTOS),
    # Achado 13: o erro do laco volta a nao largar o lock consultivo.
    #
    # **Na suite `tests`, por texto, e a razao e que nenhuma execucao da
    # `tests_eventos` alcanca este `catch` sem matar o lider.** O `parar()`
    # aborta o sinal e sai pelo `largar()` de **fora** do laco; as falhas
    # tipicas nao chegam aqui, porque o `#recuar` tem `catch` proprio e o
    # `#reverter()` corre antes; e o `kill -9` do `TestLideranca` fecha a
    # ligacao, e o servidor larga o *lock* de sessao sozinho — o que torna a
    # contagem de referencias irrelevante, que e precisamente a propriedade.
    # Sobreviveu a noite de 2026-10-26 por isso, e nao por falta de atencao.
    # Medi-la por execucao exigiria um gancho novo no `publicador_runner.ts`
    # para um ciclo falhar sem morrer. O contrato prende-se no
    # `test_publicador_contrato.TestOCatchDoLacoLargaOLock`.
    ("eventos: um erro transitorio deixa o lock preso", EV_PUBLICADOR,
     "        await this.largar();\n"
     "      }\n"
     "      await esperar(this.#intervalo, sinal);",
     "        this.#lider = false;\n"
     "      }\n"
     "      await esperar(this.#intervalo, sinal);"),
    # Achado 7: o atraso do criterio 8 volta a ser medido pelo relogio do
    # inicio da transaccao, que exclui o enfileiramento do lote.
    ("eventos: o atraso e medido antes do trabalho", EV_CONSULTAS,
     "     SET publicado_at = clock_timestamp()",
     "     SET publicado_at = now()"),
    # Achado 5: o cliente da fila volta a esconder a indisponibilidade.
    #
    # **Na suite `tests`, e nao na `tests_eventos`.** O proprio `filas_bullmq.ts`
    # escreve que o `enableOfflineQueue: false` **nao** e o que torna o criterio
    # 4 possivel — e o `TEMPO_MAXIMO_DO_ADD` com o `comLimite`, e com a fila
    # parada o `addLote` rejeita aos 5 s de qualquer maneira. Em `tests_eventos`
    # a mutacao e praticamente equivalente, e sobreviveu a 2026-10-26. A
    # propriedade existe como **texto**, e o
    # `test_consumo_contrato.TestLigacaoDoWorker.test_a_do_publicador_continua_a_desistir`
    # — que corre na `tests` — ja afirma `enableOfflineQueue: false` no bloco.
    # (A irma `o add espera indefinidamente pela fila` fica em `EVENTOS`: essa
    # mexe no tecto e tem efeito observavel la.)
    ("eventos: a fila em baixo deixa de falhar o add", EV_FILAS,
     "  enableOfflineQueue: false,",
     "  enableOfflineQueue: true,"),
    # A que mais importa das tres: sem limite no `add`, o publicador fica
    # pendurado com a fila em baixo e o recuo do criterio 4 nunca acontece.
    ("eventos: o add espera indefinidamente pela fila", EV_FILAS,
     "export const TEMPO_MAXIMO_DO_ADD = 5_000;",
     "export const TEMPO_MAXIMO_DO_ADD = 3_600_000;",
     EVENTOS),
    # **As duas do envelope correm contra `tests_eventos`, e nao contra `tests`.**
    # Estavam sem suite, caiam na omissao, e a suite `tests` nao le nem corre o
    # `envelope.ts` — nenhuma das duas podia ser apanhada la, e as duas
    # sobreviveram a noite de 2026-10-26. O `lerEnvelope` so corre no
    # publicador, e o caminho que o exercita e o `_inserir_directo` (uma linha
    # no outbox sem passar pelo `evt_emitir`, que escreve sempre `P0` e nunca
    # um campo a mais). Os dois casos que faltavam estao agora la.
    ("eventos: o envelope deixa de recusar campos desconhecidos", EV_ENVELOPE,
     "  if (demais.length > 0) {\n"
     "    throw new EnvelopeInvalidoError(\n"
     "      `campo(s) de topo desconhecido(s): ${demais.sort().join(\", \")}`,\n"
     "    );\n"
     "  }\n",
     "", EVENTOS),
    ("eventos: o envelope aceita classe_pii P2", EV_ENVELOPE,
     '  if (classe === "P2") {',
     '  if (classe === "P9") {', EVENTOS),
    ("eventos: a guarda volta a ler um telefone num UUID", EV_PII,
     'texto.replace(FIM_DE_UUID, "$1u$2")',
     "texto"),
    ("eventos: a excepcao do UUID passa a tirar qualquer telefone", EV_PII,
     "/((?<![0-9A-Fa-f])[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-)2449",
     "/()2449"),
    ("eventos: a excepcao do UUID aceita algarismos a mais", EV_PII,
     "2449([0-9]{8})(?![0-9A-Za-z])/g",
     "2449([0-9]{8})/g"),
    ("eventos: a excepcao come o fim do UUID", EV_PII,
     '"$1u$2"',
     '"$1u"'),
    ("eventos: a excepcao so tira o primeiro UUID", EV_PII,
     "(?![0-9A-Za-z])/g",
     "(?![0-9A-Za-z])/"),
    ("eventos: o guarda de PII perde o padrao angolano", EV_PII,
     "export const PADROES_DE_TELEFONE = [TELEFONE_AO, E164_ENTRE_ASPAS] as const;",
     "export const PADROES_DE_TELEFONE = [E164_ENTRE_ASPAS] as const;"),
    ("eventos: o guarda de PII perde o padrao E.164", EV_PII,
     "export const PADROES_DE_TELEFONE = [TELEFONE_AO, E164_ENTRE_ASPAS] as const;",
     "export const PADROES_DE_TELEFONE = [TELEFONE_AO] as const;"),
    ("eventos: o recuo do outbox perde o tecto de 30 s", EV_PUBLICADOR,
     "export const ESCADA_DE_RECUO = [1_000, 2_000, 5_000, 15_000, 30_000] as const;",
     "export const ESCADA_DE_RECUO = [1_000, 5_000, 30_000, 120_000, 600_000] as const;",
     EVENTOS),
    ("eventos: o arquivo deixa de absorver a republicacao", EV_CONSULTAS,
     "  ON CONFLICT DO NOTHING",
     "  ON CONFLICT (event_id, ocorrido_em) DO UPDATE SET registado_em = now()",
     EVENTOS),
    ("eventos: o jobId deixa de ser o event_id", EV_PUBLICADOR,
     "        jobId: envelope.id,",
     "        jobId: `${envelope.id}:${alvo.consumer}`,",
     EVENTOS),
    ("eventos: a entrega ignora a finalidade do envelope", EV_PUBLICADOR,
     "  return subscricoes.filter(\n"
     "    (s) => s.tipo === envelope.tipo && finalidades.has(s.finalidade) && !(registado < Number(s.desde)),\n"
     "  );",
     "  return subscricoes.filter((s) => s.tipo === envelope.tipo);",
     EVENTOS),
    ("eventos: a entrega ignora o tipo do envelope", EV_PUBLICADOR,
     "  return subscricoes.filter(\n"
     "    (s) => s.tipo === envelope.tipo && finalidades.has(s.finalidade) && !(registado < Number(s.desde)),\n"
     "  );",
     "  return subscricoes.filter((s) => finalidades.has(s.finalidade));",
     EVENTOS),
    ("eventos: o recuo nao adia nada", EV_CONSULTAS,
     "         proxima_tentativa_at = now() + make_interval(secs => $2::double precision / 1000)",
     "         proxima_tentativa_at = now() + make_interval(secs => $2::double precision * 0)",
     EVENTOS),
    ("eventos: o publicador varre por ordem inversa de escrita", EV_CONSULTAS,
     "   ORDER BY id\n   LIMIT $1",
     "   ORDER BY id DESC\n   LIMIT $1",
     EVENTOS),
    ("eventos: o publicador le as subscricoes inactivas", EV_CONSULTAS,
     "    FROM platform.evt_subscricoes\n   WHERE activo",
     "    FROM platform.evt_subscricoes\n   WHERE activo IS NOT NULL",
     EVENTOS),
    ("eventos: a lideranca deixa de ser exclusiva", EV_CONSULTAS,
     'export const SQL_ELEGER = "SELECT pg_try_advisory_lock($1) AS lider";',
     'export const SQL_ELEGER = "SELECT ($1 IS NOT NULL) AS lider";',
     EVENTOS),
    ("eventos: a particao dobra por modulo em vez de falhar", EV_PARTICAO,
     "  return `${PREFIXO_DA_FILA}.${consumer}.p${exigirParticao(particao)}`;",
     "  return `${PREFIXO_DA_FILA}.${consumer}.p${particao % PARTICOES}`;",
     EVENTOS),
    ("eventos: o publicador nao repete o guarda de PII", EV_PUBLICADOR,
     '    exigirSemTelefone(envelope.payload, "payload do evento");\n',
     "",
     EVENTOS),
    # ---------------------------------------------------------------- KAM-158
    # O varredor das contagens em prosa. Cada uma tem de ser apanhada por
    # `tools/lint_contagens/tests/test_scan.py` (suite `contagens`).
    #
    # Nao ha mutacao aos tres guardas da CLI (grandeza sem ocorrencias, minimo
    # da populacao, declaracao que nao casa nada): a bateria que os exercita e o
    # `test_cli.py`, que afirma sobre o repositorio real, e a copia da prova nao
    # e o repositorio. Ficam cobertos por teste de unidade, e o bloco do ticket
    # di-lo.
    ("KAM-158 contagens: o comparador passa a dizer sempre que bate", CONT_SCAN,
     "        return self.escrito in self.aceitaveis",
     "        return True", CONTAGENS),
    ("KAM-158 contagens: a linha de controlo de versoes deixa de ser historia", CONT_SCAN,
     "        if em_verificacao or VERSAO.match(linha):",
     "        if em_verificacao:", CONTAGENS),
    ("KAM-158 contagens: o numero de um identificador volta a contar", CONT_SCAN,
     "    'tickets': re.compile(r'(?<![\\w.-])(\\d{1,4})\\s+tickets?\\b', re.I),",
     "    'tickets': re.compile(r'(?<![\\w.])(\\d{1,4})\\s+tickets?\\b', re.I),", CONTAGENS),
    ("KAM-158 contagens: a leitura por epic desaparece", CONT_SCAN,
     "        epic = epic_do_ficheiro(rel)\n"
     "        if epic and epic in fontes.por_epic:\n"
     "            valores.append(fontes.por_epic[epic])\n",
     "", CONTAGENS),
    # A exclusao do corpus volta ao caminho absoluto, que e o defeito que o
    # KAM-158 tinha: uma arvore dentro de uma pasta `.claude` — qualquer
    # worktree do Claude Code — ficava com o corpus vazio, e o gate media
    # zero contagens numa arvore cheia delas.
    ("KAM-158 contagens: a exclusao do corpus volta ao caminho absoluto", CONT_SCAN,
     "            if '.claude' in rel.parts or 'node_modules' in rel.parts:",
     "            if '.claude' in f.parts or 'node_modules' in f.parts:", CONTAGENS),

    # ------------------------------------------------------------- KAM-006
    #
    # Quinze, e doze delas apontadas a suite com fila: o que so ela ve e a
    # transaccao unica, a contagem de tentativas, a classificacao do erro e a
    # reposicao. Cada uma e um defeito que existiu, ou que a revisao do espelho
    # em Python ou a revisao adversarial encontraram — nenhuma e inventada para
    # encher a lista.
    #
    # As outras tres apontam a suite `tests`, e a razao e sempre a mesma: sao
    # acoplamentos entre ficheiros, ou guardas, que **nenhuma execucao
    # distingue de uma coincidencia**. Vivem no
    # `db/tests/test_consumo_contrato.py` e no `test_dlq_reabertura.py`.
    # **Na suite `tests`, pela segunda camada que a `tests_eventos_consumo` nao
    # pode ver.** O `trabalhador_bullmq.ts` poe `app.tenant_id` ao nivel da
    # **sessao** (`is_local = false`) na mesma ligacao, antes de chamar o
    # `consumir`, pelo que a transaccao herda-o e o `WITH CHECK` da politica
    # passa com o `set_config` local arrancado. A suite tem um unico *tenant* —
    # nao ha com que distinguir de onde veio o contexto —, e a mutacao
    # sobreviveu a noite de 2026-10-26. A propriedade nao e «a escrita tem
    # contexto»: e «o modulo nao depende do contexto da ligacao que lhe
    # calhou», e e do tenant do **envelope** e nao do `tenantDoJob`. Prende-se
    # por texto, no `TestContextoDeTenantPorModulo`.
    ("consumo: a marca de consumo deixa de ser do tenant do envelope", EV_CONSUMO,
     "    await bd.query(SQL_DEFINIR_TENANT, [envelope.tenant_id, true]);\n",
     ""),
    ("consumo: um duplicado volta a aplicar o efeito", EV_CONSUMO,
     "    if ((marca.rowCount ?? 0) === 0) {",
     "    if ((marca.rowCount ?? 0) === -1) {", CONSUMO),
    ("consumo: «atrasado» passa a ser «adiantado»", EV_CONSUMO,
     "        const atrasado = ultimoSeq !== null && agregado.seq < ultimoSeq;",
     "        const atrasado = ultimoSeq !== null && agregado.seq > ultimoSeq;",
     CONSUMO),
    ("consumo: o agregado que nao existe passa a poder transitar", EV_CONSUMO,
     "      if (estado === null) {",
     "      if (estado === undefined) {", CONSUMO),
    ("trabalho: a ultima tentativa deixa de abrir a DLQ", EV_TRABALHO,
     "  const ultima = tentativa >= tentativasMaximas;",
     "  const ultima = tentativa > tentativasMaximas;", CONSUMO),
    ("trabalho: um fora_de_ordem passa a recuar pela escada", EV_TRABALHO,
     "    if (erro instanceof ForaDeOrdem) {",
     "    if (erro instanceof RangeError) {", CONSUMO),
    # Passa a `tests` pela mesma razao da irma do `consumo.ts`: o contexto de
    # sessao posto pelo `trabalhador_bullmq.ts` chega **tambem** ao caminho da
    # DLQ, inclusive no do envelope ilegivel — o `set_config` corre antes do
    # `SQL_ENVELOPE_DO_EVENTO` que devolve zero linhas. E ha uma terceira
    # camada do lado da suite `tests`: o `ComEntradaNaDlq` do
    # `test_dlq_reabertura.py` poe o contexto no proprio `setUp`, antes de
    # chamar o SQL extraido do TypeScript, pelo que nunca depende de o modulo o
    # por. Prende-se por texto, no `TestContextoDeTenantPorModulo`.
    ("dlq: a entrada deixa de ter contexto de tenant", EV_DLQ,
     "    await bd.query(SQL_DEFINIR_TENANT, [tenantId, true]);\n",
     ""),
    ("trabalhador: um evento ilegivel deixa de abrir a DLQ", EV_TRABALHADOR,
     "          await paraDlqSemEnvelope({",
     "          await Promise.resolve({", CONSUMO),
    ("trabalhador: o evento que o arquivo nao tem deixa de ser adiado", EV_TRABALHADOR,
     "          if (!ultima) throw new Adiar(ADIAMENTO_POR_OMISSAO, erro.message);",
     "", CONSUMO),
    # KAM-494: a base ficou sem ligacoes porque cada fila guardava a sua.
    ("trabalhador: o consumidor deixa de ter maximo de ligacoes", EV_TRABALHADOR,
     "paradas.length + maximo - abertas", "paradas.length + 16 - abertas", CONSUMO),
    ("trabalhador: uma ligacao parada deixa de se largar", EV_TRABALHADOR,
     "          if (tirarParada(bd)) void encerrar(bd);\n        }, paradaMs);",
     "        }, paradaMs);", CONSUMO),
    ("trabalhador: uma recusa da base gasta a vaga", EV_TRABALHADOR,
     "        abertas -= 1;\n        chamar();\n        throw erro;", "        throw erro;", CONSUMO),
    # ------------------------------------------------------------- KAM-012
    #
    # Cada uma desfaz uma propriedade que o ticket nomeia, e a que sobreviver
    # diz que essa propriedade nao tem teste.
    ("revisao 0006: a cadeia parte da genese errada", REV6,
     r'GENESE = "\\x0000000000000000000000000000000000000000000000000000000000000000"',
     r'GENESE = "\\x0000000000000000000000000000000000000000000000000000000000000001"'),
    ("revisao 0006: o separador do hash desaparece", REV6,
     '"|| chr(31) || p_tenant_id || chr(31) || "',
     '"|| p_tenant_id || "'),
    ("revisao 0006: o payload_hash sai do row_hash", REV6,
     '"encode(p_payload_hash, \'hex\')"',
     '"\'\'"'),
    ("revisao 0006: o trigger deixa de ser ALWAYS", REV6,
     '        "ALTER TABLE platform.audit_log "\n'
     '        "ENABLE ALWAYS TRIGGER audit_log_sem_update_nem_delete"',
     '        "ALTER TABLE platform.audit_log "\n'
     '        "ENABLE TRIGGER audit_log_sem_update_nem_delete"'),
    ("revisao 0006: o audit_log deixa de ter trigger de UPDATE", REV6,
     "          BEFORE UPDATE OR DELETE ON platform.audit_log",
     "          BEFORE DELETE ON platform.audit_log"),
    ("revisao 0006: a aplicacao passa a ler o registo", REV6,
     'op.execute("GRANT SELECT ON platform.audit_log TO kamba_batch")',
     'op.execute("GRANT SELECT ON platform.audit_log TO kamba_batch, kamba_app")'),
    ("accao do registo: o dominio de action ganha um valor", REV_DA_ACCAO,
     # No principio da lista de agora: o ultimo valor de hoje e tambem o fim da lista antiga de quem
     # acrescentar o seguinte, e mudar essa so mexe na descida (a noite de 2026-12-28).
     'LITERAIS_DE_ACCAO = (\n    "\'price.update\', ',
     'LITERAIS_DE_ACCAO = (\n    "\'tudo\', \'price.update\', '),
    ("produto: mudar o nome ou a categoria deixa de deixar linha", COM_PRODUTOS_TS,
     "if (mudouOProduto) {",
     "if (mudouOProduto && mudouOPreco) {",
     "tests_entrada"),
    ("produto: qualquer escrita conta como mudanca do nome", COM_PRODUTOS_TS,
     "if (mudouOProduto) {",
     "if (mudouAlgo) {",
     "tests_entrada"),
    ("produto: mudar o modo do stock deixa de deixar linha", COM_PRODUTOS_TS,
     "if (antes.stockModo !== stockModo) {",
     "if (false) {",
     "tests_entrada"),
    ("produto: o resumo volta a ler a barra como escape", COM_CONSULTAS_PRODUTOS,
     "sha256(convert_to($8, 'UTF8'))",
     "sha256($8::bytea)",
     "tests_entrada"),
    ("produto: o registo volta a prender-se antes das combinacoes", COM_PRODUTOS_TS,
     "  if (antes.comVariantes === true && antes.categoria !== categoria) {\n",
     "  if (mudouOProduto) await auditarProduto(r.emitir, r.ctx.tenantId, r.ctx.actor, antes.sku, antes, antes, origem);\n"
     "  if (antes.comVariantes === true && antes.categoria !== categoria) {\n",
     "tests_entrada"),
    ("produto: sem dizer o modo do stock, a conversa volta ao de origem", COM_PRODUTOS_TS,
     'const stockModo = rascunho.stockModo ?? antes?.stockModo ?? "indicativo";',
     'const stockModo = rascunho.stockModo ?? "indicativo";',
     "tests_entrada"),
    ("produto: a descida deixa de contar as linhas da accao", REV_DA_ACCAO,
     "    if auditadas:",
     "    if False:"),
    ("revisao 0006: o row_hash deixa de ser unico", REV6,
     "          CONSTRAINT audit_log_row_hash_uq UNIQUE (tenant_id, row_hash),",
     ""),
    # Esta substitui uma que **nao mudava comportamento nenhum**: a obvia
    # sobre o `criado_at` seria `NEW.criado_at := coalesce(NEW.criado_at,
    # now())`, e a coluna tem `DEFAULT now()`, pelo que o `NEW.criado_at`
    # nunca chega nulo. Era apanhada por qualquer teste e nao provava nada.
    # Esta alarga o `GRANT` a um papel que nao tem nada que escrever
    # auditoria, e e a matriz de privilegios que a tem de apanhar.
    ("revisao 0006: o resolvedor passa a escrever auditoria", REV6,
     '"ON platform.audit_log TO kamba_app"',
     '"ON platform.audit_log TO kamba_app, kamba_resolver"'),
    ("revisao 0006: o chamador volta a escolher os hashes", REV6,
     "          NEW.prev_hash := v_prev;",
     "          NEW.prev_hash := coalesce(NEW.prev_hash, v_prev);"),
    ("revisao 0006: o texto deixa de ter tecto", REV6,
     "            length(actor_id) <= {TECTO_DE_TEXTO}",
     "            length(actor_id) <= 1000000"),
    # **A mutacao do «elo partido» voltou, e agora sobre um ramo que corre.**
    # A primeira versao trocava por `if False:` o `if prev_hash != anterior:` do
    # laco da travessia, e sobreviveu a noite de 2026-10-26 por esse ramo ser
    # **inalcancavel**: o `_por_ordem_da_cadeia` constroi a lista seguindo o
    # `prev_hash`, pelo que toda a linha que ele devolve o tem igual ao
    # `anterior` por construcao. Trocar codigo morto por codigo morto nao prova
    # nada, e o KAM-161 apagou o ramo.
    #
    # O caso que ele dizia apanhar — a cadeia **bifurcada** — existia e saia com
    # a mensagem da orfa, que afirma que o `prev_hash` nao e o `row_hash` de
    # nenhuma outra: o contrario do que se passa numa bifurcacao. O KAM-161
    # separou as duas especies de `soltas`, e e essa separacao que esta mutacao
    # agora quebra — devolvendo a bifurcacao ao balde errado.
    ("auditoria: a bifurcacao volta a ser reportada como orfa", AUDITORIA,
     "            if prev in todos_os_elos:",
     "            if False:"),
    ("auditoria: o verificador deixa de recalcular o hash", AUDITORIA,
     "            if calculado != guardado:",
     "            if False:"),
    ("auditoria: o verificador deixa de olhar para a cabeca", AUDITORIA,
     "        elif declarada != anterior:",
     "        elif False:"),
    ("auditoria: a ancora volta a depender do fuso da sessao", AUDITORIA,
     '" WHERE a.criado_at < ((%s::date + 1)::timestamp AT TIME ZONE \'UTC\') "',
     '" WHERE a.criado_at < (%s::date + 1) "'),
    ("auditoria: o criado_at sai do hash", AUDITORIA,
     "        iso_utc(criado_at),",
     "        '',"),
    ("auditoria: o verificador deixa de comparar com a ancora", AUDITORIA,
     "    achados.extend(_contra_a_ancora(por_cadeia, ancora))",
     "    achados.extend([])"),
    ("revisao 0005: a unicidade da DLQ deixa de ser parcial", REV5,
     "        CREATE UNIQUE INDEX events_dlq_aberta_uq\n          ON platform.events_dlq (consumer, event_id)\n          WHERE estado = 'aberta'\n",
     "        CREATE UNIQUE INDEX events_dlq_aberta_uq\n          ON platform.events_dlq (consumer, event_id)\n"),
    ("filas: o worker volta a usar a ligacao que desiste", EV_TRABALHADOR,
     "  const ligacao = new Redis({ ...opcoesDaUrl(url), ...LIGACAO_QUE_ESPERA });",
     "  const ligacao = new Redis({ ...opcoesDaUrl(url), ...LIGACAO_QUE_FALHA_DEPRESSA });"),
    ("accoes: o once deixa de recusar a transaccao de quem o chama", EV_ACCOES,
     "  await exigirForaDeTransaccao(bd, chave);\n",
     ""),
    # KAM-429: as tres camadas do «Reprocessar». Qualquer delas a menos e a ferramenta
    # volta a fechar uma entrada sem o evento voltar, ou a repor o que nao devia.
    ("reconciliador: o job que foi a DLQ fica e engole a reposicao", EV_RECON,
     "    if (await filas.largarAcabado(fila, linha.event_id, antesDe)) largados += 1;",
     "    void antesDe;", CONSUMO),
    ("reconciliador: o falhado sem entrada na DLQ prende o evento perdido", EV_RECON,
     "    if (await filas.largarAcabado(fila, linha.event_id, antesDe)) largados += 1;",
     "    if (linha.reprocessada_at !== null && (await filas.largarAcabado(fila, linha.event_id, antesDe))) largados += 1;", CONSUMO),
    ("filas: o job falhado sem entrada na DLQ trava a reposicao", EV_FILAS,
     '    if (estado === "completed" && job.timestamp >= antesDe.getTime()) return false;',
     "    if (job.timestamp >= antesDe.getTime()) return false;", CONSUMO),
    ("filas: o job acabado que ja e a reposicao larga-se outra vez", EV_FILAS,
     '    if (estado === "completed" && job.timestamp >= antesDe.getTime()) return false;',
     "", CONSUMO),
    ("filas: um job por fazer larga-se", EV_FILAS,
     '    if (estado !== "completed" && estado !== "failed") return false;',
     "", CONSUMO),
    ("reconciliador: uma entrada descartada volta a fila", EV_CONSULTAS_CONSUMO,
     "          HAVING bool_and(estado = 'reprocessada')) r",
     "          HAVING bool_or(estado = 'reprocessada')) r", CONSUMO),
    ("reconciliador: o reprocessado que ja teve efeito volta a fila", EV_CONSULTAS_CONSUMO,
     "                      WHERE c.consumer = r.consumer AND c.event_id = r.event_id)",
     "                      WHERE false)", CONSUMO),
    ("dlq: uma resposta antiga mantem o alerta ligado para sempre", EV_CONSULTAS_CONSUMO,
     "           WHERE tipo <> $1::text OR criado_at > now() - make_interval(hours => $2::int)",
     "           WHERE $1::text IS NOT NULL AND $2::int > 0", CONSUMO),
    ("reconciliador: o evento reposto perde o tenant", EV_RECON,
     "        tenant_id: linha.tenant_id,\n",
     "", CONSUMO),
    ("revisao 0005: a retencao aceita uma janela menor que a re-entrega", REV5,
     "          IF p_dias < 7 THEN",
     "          IF p_dias < 1 THEN", CONSUMO),
    # **O predicado inteiro, e nao so a primeira clausula.** A versao que
    # trocava `estado <> 'aberta'` por `true` era *equivalente* e sobreviveu a
    # noite de 2026-10-26: as duas clausulas que ficavam de pe
    # (`resolvido_at IS NOT NULL AND resolvido_at < ...`) ja implicam
    # `estado <> 'aberta'`, porque o `events_dlq_resolucao_ck` desta mesma
    # revisao prende `CHECK ((estado = 'aberta') = (resolvido_at IS NULL))` —
    # uma entrada aberta nunca pode ter `resolvido_at`. Nenhum teste a podia
    # matar sem primeiro largar a restricao. Apagado o predicado todo, o
    # `TestRetencao.test_a_dlq_so_apaga_o_que_foi_resolvido` apanha-a: a entrada
    # `aberta` que ele guarda e «um efeito por aplicar» desaparece.
    ("revisao 0005: a retencao da DLQ apaga entradas abertas", REV5,
     "          DELETE FROM platform.events_dlq\n"
     "            WHERE estado <> 'aberta'\n"
     "              AND resolvido_at IS NOT NULL\n"
     "              AND resolvido_at < now() - make_interval(days => p_dias);\n",
     "          DELETE FROM platform.events_dlq;\n", CONSUMO),
    # Esta e das tres que a suite com fila **nao** apanha, e e por isso que o
    # `db/tests/test_consumo_contrato.py` existe: com o relogio acelerado a
    # escada do publicador e a do worker dao tempos parecidos, e com a escada
    # real o teste custava 756 s. O acoplamento le-se como texto.
    # ------------------------------------------------------------- KAM-007
    #
    # O gate 7. As quatro primeiras mordem no classificador de diferencas, que
    # e o que impede um contrato de partir sem versao nova; as duas seguintes
    # no lint de PII; a ultima no proprio contrato, para a bateria nao estar a
    # provar so a logica.
    ("contratos: o que o classificador nao le passa a ser aprovado", CD_DIFF,
     "    for chave in sorted(desconhecidas):",
     "    for chave in sorted(set()):", CONTRATOS),
    ("contratos: alargar um enum deixa de quebrar", CD_DIFF,
     "        if d - a:",
     "        if False:", CONTRATOS),
    ("contratos: tornar um campo obrigatorio deixa de quebrar", CD_DIFF,
     "    for nome in sorted(obrig_actual - obrig_base):",
     "    for nome in sorted(set()):", CONTRATOS),
    ("contratos: abrir o payload deixa de quebrar", CD_DIFF,
     '    if base.get("additionalProperties") != actual.get("additionalProperties"):',
     "    if False:", CONTRATOS),
    ("contratos: o lint de PII perde o nome mais obvio", CD_PII,
     'PROIBIDOS = ("telefone", "msisdn", "bsuid", "nome", "morada", "texto", "email")',
     'PROIBIDOS = ("msisdn", "bsuid", "nome", "morada", "texto", "email")', CONTRATOS),
    ("contratos: o lint de PII volta a procurar por subcadeia", CD_PII,
     "    partes = set(segmentos(nome))",
     "    partes = {nome.lower()}", CONTRATOS),
    ("contratos: o gerador aceita o que nao sabe traduzir", CD_GERAR,
     "    if desconhecidas:",
     "    if False:", CONTRATOS),
    # As dez que seguem nasceram da revisao adversarial do KAM-007. Cada uma
    # desfaz exactamente um achado, e so passa a lista se o teste que o fechou
    # a apanhar — e a forma de saber que a correccao tem prova e nao so codigo.
    ("contratos: o lint de PII volta a deixar passar o plural", CD_PII,
     '        if raiz in partes or raiz + "s" in partes:',
     "        if raiz in partes:", CONTRATOS),
    ("contratos: o lint de PII volta a saber so os sete do 7.3", CD_PII,
     "RAIZES = PROIBIDOS + TAMBEM_PROIBIDOS",
     "RAIZES = PROIBIDOS", CONTRATOS),
    ("contratos: o lint de PII deixa de descer pelo que nao conhece", CD_PII,
     "        for chave, filho in no.items():",
     "        for chave, filho in {}.items():", CONTRATOS),
    ("contratos: o classificador volta a rebentar em vez de falhar fechado", CD_DIFF,
     "    except (TypeError, AttributeError, ValueError, RecursionError) as erro:",
     "    except KeyboardInterrupt as erro:", CONTRATOS),
    ("contratos: um required sobre campo nao declarado volta ao silencio", CD_DIFF,
     '            porque = ("passou a obrigatorio e nao esta em `properties`: o schema e "',
     '            continue  # mutacao\n            porque = ("", ', CONTRATOS),
    ("contratos: um exemplo com PII P2 deixa de ser achado", CD_EXEMPLOS,
     '        if exemplo.get("classe_pii") == "P2":',
     "        if False:", CONTRATOS),
    ("contratos: o gerador volta a declarar tudo opcional em Python", CD_GERAR,
     '                anotacao = f"NotRequired[{anotacao}]"',
     "                pass", CONTRATOS),
    ("contratos: o validador Python deixa de ver o campo a mais", CD_GERAR,
     "    se_sobra = sorted(set(payload) - permitidos)",
     "    se_sobra = []", CONTRATOS),
    ("contratos: um contrato volta a admitir PII P2", CONTRATO_PAY_MANUAL,
     '"classe_pii": {' + chr(10) + '      "type": "string",' + chr(10) + '      "enum": [' + chr(10) + '        "P0"' + chr(10) + '      ]',
     '"classe_pii": {' + chr(10) + '      "type": "string",' + chr(10) + '      "enum": [' + chr(10) + '        "P0",' + chr(10) + '        "P2"' + chr(10) + '      ]',
     CONTRATOS),
    ("contratos: os dois pagamentos voltam a ser indistinguiveis", CONTRATO_PAY_MANUAL,
     '"enum": [' + chr(10) + '                "manual"' + chr(10) + '              ]',
     '"enum": [' + chr(10) + '                "manual",' + chr(10) + '                "hmac"' + chr(10) + '              ]',
     CONTRATOS),
    ("contratos: um payload deixa de ser fechado", CONTRATO_ORDER_PAID,
     '"payload": {' + chr(10) + '      "type": "object",' + chr(10) + '      "additionalProperties": false,',
     '"payload": {' + chr(10) + '      "type": "object",' + chr(10) + '      "additionalProperties": true,',
     CONTRATOS),
    ("filas: o job deixa de pedir a escada do consumidor", EV_FILAS,
     'backoff: { type: "custom" },',
     'backoff: { type: "exponential", delay: REPETICAO.atraso },'),
    # ------------------------------------------------------------- KAM-009
    #
    # A regra de consumo de limites (`platform.ten_consumir`, revisao 0007).
    # Quase todas correm contra `tests_ten`, que e a suite que prova a
    # **funcao**. Uma corre contra `tests_isolamento`: as duas tabelas tem
    # `tenant_id` e o catalogo do gate 6 descobre-as sozinho, e a mutacao que
    # tira a RLS a uma delas e a prova de que esse catalogo morde nas tabelas
    # novas. A gemea — a RLS do contador — fica em `tests_ten`, para que a
    # suite da funcao tambem a apanhe: ela le o contador de outro tenant.
    #
    # Cada uma desfaz uma propriedade que a revisao escreve por extenso na
    # sua docstring. Uma que sobreviva diz que essa propriedade nao tem teste.
    #
    # **As onze ultimas sao da revisao adversarial**, e cada uma repoe
    # exactamente o defeito que ela mediu. Sao a resposta a pergunta que a
    # reprovacao deixou: «porque e que 47 testes e 15 mutacoes nao apanharam
    # tres criticos?» — porque nenhuma mutacao os escrevia.
    ("revisao 0007: a ordem das duas insercoes trocada", REV7,
     _TEN_ORDEM, _TEN_ORDEM_TROCADA, TEN),
    ("revisao 0007: o registo da chave sai da subtransaccao", REV7,
     "  BEGIN\n"
     "    INSERT INTO platform.usage_ledger\n"
     "                (tenant_id, idempotency_key, chave_limite, periodo, quantidade)\n"
     "         VALUES (p_tenant, p_idempotency_key, p_chave, v_periodo, p_quantidade);\n"
     "\n"
     "    IF p_quantidade > v_limite THEN",
     _TEN_CHAVE_FORA, TEN),
    ("revisao 0007: o ultimo que cabe no tecto passa a ser recusado", REV7,
     "     WHERE platform.tenant_usage.valor + p_quantidade <= v_limite",
     "     WHERE platform.tenant_usage.valor + p_quantidade < v_limite", TEN),
    ("revisao 0007: o tecto de quem chama passa a subir", REV7,
     "    v_limite := least(v_limite, p_limite);",
     "    v_limite := greatest(v_limite, p_limite);", TEN),
    ("revisao 0007: o tecto passa a ser o maximo entre modulos", REV7,
     "  SELECT min(CASE WHEN d.legivel THEN d.texto::bigint END),",
     "  SELECT max(CASE WHEN d.legivel THEN d.texto::bigint END),", TEN),
    ("revisao 0007: sem entitlement passa a aceitar", REV7,
     "    RETURN QUERY SELECT false, 0::bigint, false, NULL::bigint;",
     "    RETURN QUERY SELECT true, 0::bigint, false, NULL::bigint;", TEN),
    ("revisao 0007: um entitlement inactivo passa a contar", REV7,
     "         AND e.ativo\n", "", TEN),
    ("revisao 0007: a quantidade nao positiva deixa de levantar", REV7,
     "  IF p_quantidade IS NULL OR p_quantidade <= 0 THEN",
     "  IF false THEN", TEN),
    ("revisao 0007: o periodo passa a ser em UTC", REV7,
     "SELECT date_trunc('month', p_agora AT TIME ZONE 'Africa/Luanda')::date",
     "SELECT date_trunc('month', p_agora AT TIME ZONE 'UTC')::date", TEN),
    ("revisao 0007: a funcao passa por cima da RLS", REV7,
     "RETURNS TABLE (aceite boolean, valor bigint, repetido boolean, limite bigint)\n"
     "LANGUAGE plpgsql\nSECURITY INVOKER",
     "RETURNS TABLE (aceite boolean, valor bigint, repetido boolean, limite bigint)\n"
     "LANGUAGE plpgsql\nSECURITY DEFINER", TEN),
    ("revisao 0007: o contador fica sem RLS", REV7,
     '    rls.enable_tenant_rls("tenant_usage")\n', "", TEN),
    ("revisao 0007: o livro fica sem RLS (gate 6)", REV7,
     '    rls.enable_tenant_rls("usage_ledger")\n', "", ISOLAMENTO),
    ("revisao 0007: o downgrade nao repoe o UPDATE em entitlements", REV7,
     '    op.execute("GRANT UPDATE (limites, ativo) ON platform.entitlements TO kamba_app")\n',
     "", TEN),
    ("revisao 0007: o downgrade repoe a lista de colunas sem o plano", REV7,
     "COLUNAS_DA_0001 = (\n"
     '    "nome, nif, contacto_negocio_enc, owner_contact_id, zona, plus_code, "\n'
     '    "plano, estado, medusa_sales_channel_id, medusa_merchant_id, "\n',
     "COLUNAS_DA_0001 = (\n"
     '    "nome, nif, contacto_negocio_enc, owner_contact_id, zona, plus_code, "\n'
     '    "estado, medusa_sales_channel_id, medusa_merchant_id, "\n',
     TEN),
    # ------------------------------------- KAM-009, revisao adversarial
    #
    # C1: a chave de idempotencia solta do pedido que identifica. Duas
    # mutacoes porque sao duas propriedades independentes — o ambito da chave
    # e a quantidade — e cada uma sozinha deixava passar metade do ataque.
    ("revisao 0007: a chave de idempotencia atravessa chaves de limite", REV7,
     "          PRIMARY KEY (tenant_id, chave_limite, idempotency_key)",
     "          PRIMARY KEY (tenant_id, idempotency_key)", TEN),
    ("revisao 0007: a repeticao deixa de comparar a quantidade", REV7,
     _TEN_QUANTIDADE, "", TEN),
    ("revisao 0007: a chave de idempotencia passa a ser global", REV7,
     "          PRIMARY KEY (tenant_id, chave_limite, idempotency_key)\n",
     "          PRIMARY KEY (chave_limite, idempotency_key)\n", TEN),
    # C2: `kamba_app` volta a poder criar o proprio entitlement.
    ("revisao 0007: a aplicacao volta a inserir entitlements", REV7,
     'op.execute("REVOKE INSERT, UPDATE ON platform.entitlements FROM kamba_app")',
     'op.execute("REVOKE UPDATE ON platform.entitlements FROM kamba_app")', TEN),
    # C3: o contador volta a poder descer. Tres caminhos: sem trigger, com o
    # trigger a nao verificar nada, e com o trigger a nao disparar fora da
    # sessao normal.
    ("revisao 0007: o contador deixa de ter trigger", REV7, _TEN_TRIGGER, "", TEN),
    ("revisao 0007: o contador volta a poder descer", REV7,
     "  IF NEW.valor < OLD.valor THEN", "  IF false THEN", TEN),
    ("revisao 0007: o trigger do contador deixa de ser ALWAYS", REV7,
     '"ALTER TABLE platform.tenant_usage ENABLE ALWAYS TRIGGER tenant_usage_so_sobe"',
     '"ALTER TABLE platform.tenant_usage ENABLE TRIGGER tenant_usage_so_sobe"', TEN),
    ("revisao 0007: a chave de uma linha de uso passa a poder mudar", REV7,
     "  IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id", "  IF false", TEN),
    # M1: o relogio nas maos de quem corre como a aplicacao.
    ("revisao 0007: a aplicacao volta a poder fixar o relogio", REV7,
     _TEN_RELOGIO, "", TEN),
    # M6: o tenant volta a poder retirar a condicao do criterio 2.
    ("revisao 0007: a aplicacao volta a alterar o proprio estado", REV7,
     '    "medusa_sales_channel_id, medusa_merchant_id, chatwoot_account_id, "\n'
     '    "litellm_key_id, fuso_horario, verificado_at, deleted_at"\n'
     ")",
     '    "estado, medusa_sales_channel_id, medusa_merchant_id, chatwoot_account_id, "\n'
     '    "litellm_key_id, fuso_horario, verificado_at, deleted_at"\n'
     ")",
     TEN),
    # m1/m2: um tecto que nao se sabe ler, e a soma que transborda.
    ("revisao 0007: um limite ilegivel volta a abortar a transaccao", REV7,
     "  SELECT min(CASE WHEN d.legivel THEN d.texto::bigint END),",
     "  SELECT min(d.texto::bigint),", TEN),
    ("revisao 0007: o tecto ilegivel deixa de ser nomeado", REV7,
     "  IF coalesce(v_ilegivel, false) THEN", "  IF false THEN", TEN),
    # **Esta substitui uma que sobreviveu.** A primeira versao punha a soma
    # do contador em `numeric` contra o transbordo, e a mutacao que a
    # devolvia a `bigint` **nao morreu**: com o tecto limitado a dezoito
    # algarismos, `valor + quantidade` nunca passa de 2 x 10^18 e o `bigint`
    # vai ate 9,2 x 10^18. O cast era defesa sobre uma porta ja fechada,
    # saiu, e a mutacao passou a morder na guarda que fecha mesmo: o tecto
    # de algarismos de um limite.
    ("revisao 0007: o tecto deixa de ter limite de algarismos", REV7,
     "              AND length(e.limites ->> p_chave) <= 18) AS legivel",
     "              AND length(e.limites ->> p_chave) <= 30) AS legivel", TEN),
    # m3: o aviso da ordem das chaves, que so existe no `COMMENT`.
    ("revisao 0007: o aviso da ordem das chaves desaparece", REV7,
     "    op.execute(_COMENTARIO_DA_CONSUMIR)\n", "", TEN),
    # m4: a chave de idempotencia vazia.
    ("revisao 0007: a chave de idempotencia vazia deixa de levantar", REV7,
     _TEN_CHAVE_VAZIA, "", TEN),
    # ----------------------------------------------------------- KAM-014
    #
    # O CHR e o sitio onde o `tenant_id` nasce, e por isso as mutacoes mordem
    # nas duas metades da pergunta: o que a **base** impede (a RLS, as FK
    # compostas, os privilegios por coluna, o dominio do motivo, a unicidade da
    # conversa) e o que o **codigo** impede (a cache que nao serve uma entrada
    # expirada, o estado que nao se adivinha, a ordem dos passos, o `wamid` que
    # nao sai em claro).
    #
    # Cada uma escolhe a suite mais **estreita** que a apanha: a `tests_chr`
    # corre o modulo contra os tres papeis e e onde quase todas caem; a
    # `tests_isolamento` apanha a que tira a politica, porque e o X-05 que
    # nomeia a tabela; a `tests` apanha as que mexem nas FK e nas restricoes,
    # que o inventario fechado enumera; a `tests_entrada` apanha o dominio do
    # motivo, porque e la que as tres fontes se comparam.
    #
    # A forma `if (x && false)` em vez de `if (false)`: tem o mesmo efeito e
    # nao e codigo inalcancavel declarado, que o `tsc` recusaria se alguem
    # corresse o `typecheck` sobre a copia.
    #
    # **A primeira e a mutacao de um defeito que existiu.** Com a politica de
    # pe, o dono da tabela conta zero linhas sobre uma tabela cheia, e o
    # `downgrade` apaga as conversas em silencio em vez de pedir a copia logica.
    # Era o que a primeira versao da revisao fazia, e foi o
    # `test_conversas_schema.py` que o apanhou — a mesma armadilha que o
    # `docs/isolamento.md` §6 escreve para a validacao de uma FK nova.
    # ------------------------------------------------- KAM-015, revisao 0010
    #
    # Cada uma nomeia a propriedade que se perde. As quatro primeiras sao as
    # divergencias que a emenda 1.21 assumiu: se uma mutacao que as desfaz
    # sobrevive, a divergencia estava escrita e nao estava protegida.
    ('revisao 0010: a chave de idempotencia passa a ser global', REV10,
     '            CONSTRAINT outbound_messages_idempotency_uq\n                UNIQUE (tenant_id, idempotency_key),',
     '            CONSTRAINT outbound_messages_idempotency_uq\n                UNIQUE (idempotency_key),', SAIDA),
    ('revisao 0010: a FK da conversa deixa de levar o tenant', REV10,
     '            CONSTRAINT outbound_messages_conversation_fk\n                FOREIGN KEY (tenant_id, conversation_id)\n                REFERENCES platform.conversations (tenant_id, id),',
     '            CONSTRAINT outbound_messages_conversation_fk\n                FOREIGN KEY (conversation_id)\n                REFERENCES platform.conversations (id),', "tests"),
    ('revisao 0010: a FK do canal deixa de levar o tenant', REV10,
     '            CONSTRAINT outbound_messages_channel_fk\n                FOREIGN KEY (tenant_id, channel_id)\n                REFERENCES platform.tenant_channels (tenant_id, id),',
     '            CONSTRAINT outbound_messages_channel_fk\n                FOREIGN KEY (channel_id)\n                REFERENCES platform.tenant_channels (id),', "tests"),
    ('revisao 0010: a mensagem de saida fica sem RLS (gate 6)', REV10,
     '    rls.enable_tenant_rls("outbound_messages")\n',
     '', ISOLAMENTO),
    ('revisao 0010: o template fica sem RLS (gate 6)', REV10,
     '    rls.enable_tenant_rls("message_templates")\n',
     '', ISOLAMENTO),
    # O defeito que a `0009` pagou, repetido aqui de proposito: com `FORCE`, o
    # dono esta sujeito a politica e uma migracao corre sem contexto, logo
    # contar antes de desligar ve zero linhas e apaga em silencio.
    ('revisao 0010: o downgrade conta os envios com a politica de pe', REV10,
     '    rls.disable_tenant_rls("outbound_messages")\n    rls.disable_tenant_rls("message_templates")\n\n    envios = _contar_envios()',
     '    envios = _contar_envios()\n    rls.disable_tenant_rls("outbound_messages")\n    rls.disable_tenant_rls("message_templates")\n', "tests"),
    # **Suite `tests` e nao `tests_outbound`**, e a diferenca foi medida: quem
    # apanha um privilegio de coluna a mais e a matriz do `test_privilegios.py`,
    # que vive na suite das migracoes. Declarada na suite da saida, esta mutacao
    # **sobreviveu** — corria os testes do modulo, que nao olham para `GRANT`
    # nenhum, e a prova dizia «nao apanhada» sem que faltasse teste nenhum.
    ('revisao 0010: a aplicacao passa a poder reescrever a chave de idempotencia', REV10,
     'COLUNAS_DA_APLICACAO = (\n    "state",',
     'COLUNAS_DA_APLICACAO = (\n    "idempotency_key",\n    "state",', "tests"),
    ('revisao 0010: a aplicacao passa a poder inserir templates', REV10,
     'op.execute("GRANT SELECT ON platform.message_templates TO kamba_app")',
     'op.execute("GRANT SELECT, INSERT ON platform.message_templates TO kamba_app")', ISOLAMENTO),
    ('revisao 0010: o estado de saida perde o suppressed_by_human', REV10,
     '    "\'failed\'",\n    "\'suppressed_by_human\'",\n)',
     '    "\'failed\'",\n)', "tests"),
    ('revisao 0010: um instante de entrega passa a caber em qualquer estado', REV10,
     '            CONSTRAINT outbound_messages_entrega_ck',
     '            CONSTRAINT outbound_messages_entrega_sem_regra_ck', "tests"),
    ('revisao 0010: uma utility passa a poder ir sem template', REV10,
     '            CONSTRAINT outbound_messages_template_ck',
     '            CONSTRAINT outbound_messages_template_sem_regra_ck', "tests"),
    ('revisao 0010: a conversa perde a unicidade que a FK precisa', REV10,
     '        "ADD CONSTRAINT conversations_tenant_id_uq UNIQUE (tenant_id, id)"',
     '        "ADD CONSTRAINT conversations_tenant_id_uq UNIQUE (id)"', "tests"),
    # ------------------------------------------- KAM-015, o modulo de saida
    ('saida: a monotonia deixa de proteger os terminais', SAIDA_ESTADOS,
     '  if (terminal(actual)) {\n    return { estado: actual, avancou: false, entregou: false };\n  }',
     '  if (false) {\n    return { estado: actual, avancou: false, entregou: false };\n  }', SAIDA),
    ('saida: a entrega passa a contar-se ao chegar e nao ao atravessar', SAIDA_ESTADOS,
     '  const entregou = de < ordemDoDelivered && para >= ordemDoDelivered;',
     '  const entregou = para === ordemDoDelivered;', SAIDA),
    ('saida: o ON CONFLICT da idempotencia desaparece', SAIDA_SQL,
     '      ON CONFLICT (tenant_id, idempotency_key) DO NOTHING',
     '', SAIDA),
    ('saida: o avanco de estado deixa de ter a monotonia no predicado', SAIDA_SQL,
     '     AND antes.state = ANY($4::text[])',
     '', SAIDA),
    ('saida: o bloqueio de template deixa de preservar o primeiro instante', SAIDA_SQL,
     '   WHERE tenant_id = $1 AND name = $2 AND lang = $3 AND (bloqueado_em IS NULL OR category <> $4)',
     '   WHERE tenant_id = $1 AND name = $2 AND lang = $3', SAIDA),
    # KAM-017 tocou nesta linha: o `this.#mps` passou a `debito`, que e o
    # `mpsDoModo(modo)` quando o modo vem, e o `#mps` do construtor quando nao
    # vem. **A mutacao e a mesma** — o balde a nascer cheio — e so o texto
    # mudou; reescreve-se em vez de se apagar, porque o que ela mata continua a
    # fazer falta (um balde cheio a nascer deixa passar uma rajada no primeiro
    # instante, e e o criterio 5 do KAM-015 que isso quebra).
    ('saida: o balde do canal volta a nascer cheio', SAIDA_LIMITES,
     'const canal = this.#balde(this.#porCanal, phoneNumberId, debito, agoraMs, false);',
     'const canal = this.#balde(this.#porCanal, phoneNumberId, debito, agoraMs, true);',
     SAIDA),
    ('saida: o 131049 passa a repetir-se', SAIDA_LIMITES,
     '  130429: "repetir",\n',
     '  130429: "repetir",\n  131049: "repetir",\n',
     SAIDA),
    ('saida: o jitter passa a poder dar zero', SAIDA_LIMITES,
     '  return Math.round(base / 2 + (base / 2) * aleatorio);',
     '  return Math.round(base * aleatorio);', SAIDA),
    ('saida: a tarifa de marketing passa a ser a de utility', SAIDA_TARIFAS,
     '  marketing: 22_500,',
     '  marketing: 4_000,', SAIDA),
    ('saida: uma categoria desconhecida passa a custar o de service', SAIDA_TARIFAS,
     '  return tarifa === undefined ? 0 : tarifa;',
     '  return tarifa === undefined ? 4_000 : tarifa;', SAIDA),
    ('saida: a forma deixa de se verificar antes da janela', SAIDA_DECISAO,
     '  const forma = formaInvalida(corpo);\n  if (forma !== null) return { enviar: false, motivo: forma };',
     '', SAIDA),
    ('saida: um template bloqueado passa a poder ser usado', SAIDA_DECISAO,
     '  if (template.bloqueadoEm !== null) return { enviar: false, motivo: "TEMPLATE_BLOCKED" };',
     '', SAIDA),
    # As tres abaixo sao das correccoes que o ensaio do adapter (gate 4) e o do
    # esquema (suite `tests`) apanharam: cada uma volta o codigo ao defeito
    # medido, para que deixar de o apanhar seja uma sobrevivente e nao silencio.
    ('saida: o token bucket deixa de pedir em ciclo', SAIDA_ADAPTER,
     '      if (espera === 0) break;',
     '      if (espera === 0) break;\n      if (true) { await this.#dormir(espera); break; }', SAIDA),
    ('saida: as repeticoes do 130429 passam a ser duas', SAIDA_LIMITES,
     'export const REPETICOES = 3;', 'export const REPETICOES = 2;', SAIDA),
    ('revisao 0010: o instante de entrega deixa de caber nos terminais', REV10,
     "                       OR state IN ('delivered', 'read', 'failed',\n                                    'suppressed_by_human')),",
     "                       OR state IN ('delivered', 'read')),", "tests"),
    # As quatro abaixo sao da revisao adversarial do ticket, e cada uma volta o
    # codigo ao defeito que ela apanhou. As duas primeiras sao dinheiro.
    ('saida: o custo volta a sair da leitura previa e nao da base', SAIDA_ADAPTER,
     '    const anterior = linhas.rows[0]?.estado_antes as Estado | undefined;',
     '    const anterior = actual.state as Estado | undefined;', SAIDA),
    ('saida: o paraMostrar volta a perder o transporte', SAIDA_TARIFAS,
     '  const centavos = Math.round(microUsd / 10_000);\n  const dolares = Math.floor(centavos / 100);\n  return `${dolares}.${String(centavos % 100).padStart(2, "0")}`;',
     '  const dolares = Math.trunc(microUsd / MICRO_USD_POR_USD);\n  const resto = microUsd % MICRO_USD_POR_USD;\n  return `${dolares}.${String(Math.round(resto / 10_000)).padStart(2, "0")}`;', SAIDA),
    ('saida: o error_code volta a levar o sinal para o registo', SAIDA_ADAPTER,
     '  return Number.isInteger(codigo) && codigo >= 0 ? String(codigo) : SEM_CODIGO_NO_REGISTO;',
     '  return String(codigo);', SAIDA),
    ('saida: uma espera longa volta a ser dormida em vez de recusada', SAIDA_ADAPTER,
     '      if (espera > ESPERA_MAXIMA_DE_DEBITO_MS) {',
     '      if (false) {', SAIDA),
    # ------------------------------------------------- KAM-019 (0011 e hnd)
    ('revisao 0011: a passagem perde um estado do dominio', REV11,
     'ESTADOS_DE_HANDOFF = (\n    "\'waiting\'",\n    "\'resumed\'",',
     'ESTADOS_DE_HANDOFF = (\n    "\'waiting\'",', "tests"),
    ('revisao 0011: a FK da conversa deixa de levar o tenant', REV11,
     '                FOREIGN KEY (tenant_id, conversation_id)\n                REFERENCES platform.conversations (tenant_id, id),',
     '                FOREIGN KEY (conversation_id)\n                REFERENCES platform.conversations (id),', "tests"),
    ('revisao 0011: a passagem fica sem RLS (gate 6)', REV11,
     '    rls.enable_tenant_rls("handoffs")',
     '    pass  # rls.enable_tenant_rls("handoffs")', "tests_isolamento"),
    ('revisao 0011: a conta de atendimento fica sem RLS (gate 6)', REV11,
     '    rls.enable_tenant_rls("handoff_accounts")',
     '    pass  # rls.enable_tenant_rls("handoff_accounts")', "tests_isolamento"),
    # **Declarada em `tests` e nao em `tests_handoff`**, e a prova por mutacao foi
    # o que o mostrou. Em `tests_handoff` ela sobrevivia: apagada a restricao, a
    # `handoff_accounts_utilizador_uq` apanhava o mesmo caso e a assercao do
    # ensaio de base aceitava qualquer «duplicate key». O teste do ensaio foi
    # apertado (assercao pelo **nome** da restricao, e o utilizador deliberadamente
    # diferente), e a mutacao passou para a suite onde a `test_handoff_schema`
    # afirma as tres restricoes uma a uma. Uma mutacao na suite errada e pior do
    # que nenhuma.
    ('revisao 0011: a conta do provedor deixa de ser unica', REV11,
     '            CONSTRAINT handoff_accounts_conta_uq UNIQUE (provedor, account_id),',
     '', "tests"),
    ('revisao 0011: o downgrade conta as passagens com a politica de pe', REV11,
     '    rls.disable_tenant_rls("handoffs")\n    rls.disable_tenant_rls("handoff_accounts")',
     '    pass  # as politicas ficam de pe', "tests"),
    ('revisao 0011: a aplicacao passa a poder reescrever o handoff_id', REV11,
     'COLUNAS_DA_APLICACAO = (\n    "status",',
     'COLUNAS_DA_APLICACAO = (\n    "handoff_id",\n    "status",', "tests"),
    # **A inversa da anterior**: a primeira versao desta mutacao punha o
    # `account_id` na lista de colunas alteraveis, e a lista deixou de
    # existir — a `0011` ja nao concede `UPDATE` em `handoff_accounts`. O que
    # se vigia agora e o caminho de volta: alguem a reconceder.
    ('revisao 0011: a aplicacao volta a poder escrever na conta', REV11,
     '    # Sem `GRANT UPDATE` em `handoff_accounts`. Ver a nota de',
     '    op.execute("GRANT UPDATE (token_ref) ON platform.handoff_accounts "\n               "TO kamba_app")\n    # Sem `GRANT UPDATE` em `handoff_accounts`. Ver a nota de',
     "tests"),
    ('revisao 0011: o utilizador do provedor deixa de ser unico', REV11,
     '            CONSTRAINT handoff_accounts_utilizador_uq\n                UNIQUE (provedor, provider_user_id),',
     '', "tests"),
    # **Esta era imortal por redundancia**, e a prova por mutacao foi o que o
    # mostrou: apagar o `if (esperado.length === 0) return false;` nao muda
    # comportamento nenhum, porque a verificacao de comprimento tres linhas
    # abaixo ja recusa um esperado vazio (os comprimentos diferem, salvo se o
    # recebido tambem for vazio — e esse cai na linha do meio). A linha fica,
    # porque diz a intencao; o que muda e a mutacao, que passa a inverter o
    # **sentido** em vez de apagar a linha. Essa morre.
    ('handoff: um segredo esperado vazio passa a aceitar tudo', HND_ASSINATURA,
     '  if (esperado.length === 0) return false;',
     '  if (esperado.length === 0) return true;', HANDOFF),
    # **E aqui estava a segunda imortal, e sai sem substituta.** A mutacao
    # trocava `timingSafeEqual(a, b)` por `recebido === esperado`, e nesse ponto
    # do codigo os dois buffers ja tem o mesmo comprimento: as duas expressoes
    # dao **o mesmo resultado** para toda a entrada. A diferenca e o tempo, e o
    # tempo nao e observavel num teste unitario — medi-lo pediria uma bateria
    # estatistica que esta maquina nao consegue correr sem falsos vermelhos.
    #
    # Fica dito em vez de fingido: **a propriedade de tempo constante nao tem
    # teste**. O que a sustenta e a leitura, e e por isso que a razao esta
    # escrita no `assinatura.ts` e no `docs/hnd.md`. Uma mutacao que nenhum
    # teste pode matar contaria como prova de uma garantia que nao temos, que e
    # pior do que nao a ter.
    ('handoff: o comprimento deixa de ser tratado antes de comparar', HND_ASSINATURA,
     '  if (a.length !== b.length) return false;',
     '', HANDOFF),
    ('handoff: a conta desconhecida deixa de recusar o callback', HND_ASSINATURA,
     '  if (!contaConhecida) {',
     '  if (false) {', HANDOFF),
    ('handoff: o eco do proprio espelho volta a contar como resposta', HND_EVENTOS,
     '    if (texto(corpo["message_type"]) !== "outgoing") return null;',
     '', HANDOFF),
    ('handoff: o nome do agente passa a entrar no resolver', HND_EVENTOS,
     '  const id = remetente["id"];',
     '  const id = remetente["name"] ?? remetente["id"];', HANDOFF),
    ('handoff: o resolved deixa de dar resumed', HND_ESTADOS,
     '  resolved: "resumed",',
     '  resolved: "timeout",', HANDOFF),
    ('handoff: o snoozed do provedor passa a fechar a passagem', HND_ESTADOS,
     '  return estado === "resolved" ? "resolved" : null;',
     '  return "resolved";', HANDOFF),
    ('handoff: o ON CONFLICT da abertura desaparece', HND_SQL,
     '      ON CONFLICT (handoff_id) DO NOTHING',
     '', HANDOFF),
    ('handoff: o ON CONFLICT da conta desaparece', HND_SQL,
     '      ON CONFLICT (tenant_id, provedor) DO NOTHING',
     '', HANDOFF),
    ('handoff: o fecho deixa de ter a monotonia no predicado', HND_SQL,
     '     AND status = ANY($3::text[])',
     '', HANDOFF),
    # **Esta era imortal e agora nao e.** A primeira versao trocava o
    # `WHERE tenant_id = ...` por `WHERE true`, e nenhum teste a podia
    # matar: a base falsa impoe o tenant em JavaScript, pelo que o texto do
    # SQL nunca e lido, e sob RLS, para `kamba_app`, `WHERE true` e
    # semanticamente **igual** ao predicado. Uma mutacao que nenhum teste
    # pode matar e pior do que nenhuma, porque conta como prova.
    #
    # O que se vigia agora e o que **se ve**: a forma estrita do
    # `current_setting`. Com o segundo argumento ele devolve NULL em vez de
    # levantar, e um `close` sem contexto de sessao volta a nao casar nada em
    # silencio. O ensaio de base tem um teste que o chama sem contexto e
    # exige a excepcao.
    ('handoff: o fecho volta a aceitar a falta de contexto', HND_SQL,
     "current_setting('app.tenant_id')",
     "current_setting('app.tenant_id', true)", HANDOFF),
    ('handoff: o account_id do bot volta a poder ir nulo', HND_CHATWOOT,
     '        account_id: conta.id,',
     '        account_id: null,', HANDOFF),
    ('handoff: o inbox volta a poder ser de WhatsApp', HND_CHATWOOT,
     'export const TIPO_DE_INBOX = "api";',
     'export const TIPO_DE_INBOX = "whatsapp";', HANDOFF),
    ('handoff: um 4xx volta a degradar como se fosse 5xx', HND_CHATWOOT,
     '      if (resposta.status >= 500) {',
     '      if (!resposta.ok) {', HANDOFF),
    # O `resposta.ts` nasceu depois deste bloco e ficou sem nenhuma mutacao,
    # que e a mesma classe de esquecimento que deixou a bateria dele fora da
    # lista do gate. Sao quatro, uma por decisao que o criterio 6 pede.
    # As oito que prendem o que o spike mediu e a revisao adversarial apanhou.
    # Cada uma e um defeito que **estava** no codigo e passou por baterias
    # verdes: sao o registo de que a correccao nao se desfaz sem alguem notar.
    ('handoff: o inbox volta a ser criado com o token da plataforma', HND_CHATWOOT,
     '      `/api/v1/accounts/${conta.id}/inboxes`,\n      utilizador.access_token,',
     '      `/api/v1/accounts/${conta.id}/inboxes`,\n      this.#tokenDaPlataforma,',
     HANDOFF),
    ('handoff: o bot deixa de ser ligado ao inbox', HND_CHATWOOT,
     '    await this.#chamador.vazio(\n      "POST",\n      `/api/v1/accounts/${conta.id}/inboxes/${caixa.id}/set_agent_bot`,',
     '    await Promise.resolve(\n      "POST",\n      `/api/v1/accounts/${conta.id}/inboxes/${caixa.id}/set_agent_bot`,',
     HANDOFF),
    ('handoff: a conversa volta a levar a chave do contacto no source_id', HND_CHATWOOT,
     '        source_id: origem,',
     '        source_id: abertura.chaveDoContacto,', HANDOFF),
    ('handoff: o contacto le payload em vez de payload.contact', HND_CHATWOOT,
     'const origem = contacto.payload?.contact?.contact_inboxes?.[0]?.source_id;',
     'const origem = (contacto.payload as { contact_inboxes?: { source_id?: string }[] })?.contact_inboxes?.[0]?.source_id;',
     HANDOFF),
    ('handoff: o espelho volta a por o wamid no URL', HND_CHATWOOT,
     '`/api/v1/accounts/${conta.accountId}/conversations/${externalId}/messages`',
     '`/api/v1/accounts/${conta.accountId}/conversations/${m.wamid}/messages`',
     HANDOFF),
    # **Esta mutacao mudou de forma com a emenda 1.42, e nao de intencao.** A
    # primeira versao trocava o terceiro argumento do `#fechar` por `null`,
    # porque era assim que o `resolver` chegava a base: no mesmo `UPDATE` que
    # punha o `status` em `resumed`. Esse `UPDATE` deixou de correr no caminho
    # `resolved` — a saida de `waiting` e do AGR — e o `resolver` tem agora
    # instrucao propria. O defeito que se vigia e o mesmo (a coluna fica por
    # escrever em caminho nenhum, que e o achado 9 deste ticket) e o sitio e
    # outro.
    ('handoff: o resolver do callback volta a ser perdido', HND_PROVEDOR,
     '    if (e.resolver !== null) {',
     '    if (false) {', HANDOFF),
    # --------------------------- KAM-019, emenda 1.42: a fronteira da retoma
    #
    # O defeito que estas prendem esta medido na `docs/analises/ANALISE-35`
    # (achado 1) e nao era uma intercalacao rara: era o caminho feliz, todas as
    # vezes. O `#fechar` do `receber` escrevia `resumed` antes de alguem poder
    # pedir a retoma, o compare-and-set do AGR nao casava linha nenhuma, e o
    # `interrupt()` do `handoff_wait` ficava pendente para sempre — invisivel,
    # porque a varredura dos prazos filtra `waiting` e a invariante da
    # nao-reentrada tambem.
    ('handoff: o fecho do HND volta a sair de waiting', HND_ESTADOS,
     'export const ESTADOS_QUE_FECHAM: readonly EstadoDeHandoff[] = ["degraded"];',
     'export const ESTADOS_QUE_FECHAM: readonly EstadoDeHandoff[] = [\n  "waiting",\n  "degraded",\n];',
     HANDOFF),
    # **A mesma mutacao, na suite do AGR, e nao e duplicada.** Ela e o que prova
    # que o ensaio de paridade entre os dois lados (`test_handoff.py`,
    # `TestFronteiraComOHnd`) **morde**: sem ele, nada em Python olhava para o
    # `ESTADOS_QUE_FECHAM` — e a prova de que ninguem olhara foi um `grep` sem
    # resultados, no achado 1. Uma mutacao na suite errada e pior do que
    # nenhuma, e e a terceira vez que este projecto o aprende; esta esta nas
    # duas porque a propriedade tem dois donos.
    #
    # **E a primeira versao desta era imortal**, o que e pior do que nao a ter:
    # ela trocava a **nota** do `ESTADOS_QUE_FECHAM` por outra nota, para nao
    # repetir o texto da mutacao de cima, e um comentario nao muda comportamento
    # nenhum. Sobreviveu na primeira corrida, com a `agr_unit` verde, e contava
    # como prova de uma barreira que ninguem tinha medido. A lista pode servir de
    # ancora as duas: o `aplicaveis()` conta as ocorrencias **por mutacao**, pelo
    # que o mesmo texto em duas entradas da uma vez em cada. E a terceira
    # imortal desta familia (ver as duas do `assinatura.ts` acima).
    ('handoff: o fecho do HND volta a sair de waiting, visto do AGR', HND_ESTADOS,
     'export const ESTADOS_QUE_FECHAM: readonly EstadoDeHandoff[] = ["degraded"];',
     'export const ESTADOS_QUE_FECHAM: readonly EstadoDeHandoff[] = [\n  "waiting",\n  "degraded",\n];',
     AGR_UNIT),
    ('handoff: o receber volta a nao pedir a retoma', HND_PROVEDOR,
     '      if (outcome !== null) await this.#retomarAPassagem(tenantId, acontecimento, outcome);',
     '      if (false) await this.#retomarAPassagem(tenantId, acontecimento, outcome);',
     HANDOFF),
    ('handoff: o resolver deixa de exigir a passagem a espera', HND_SQL,
     "     AND status = 'waiting'\n   RETURNING handoff_id\n",
     '   RETURNING handoff_id\n', HANDOFF),
    # **Esta mutacao mudou de sujeito com a revisao adversarial deste
    # trabalho.** A primeira versao apagava o `AND h.external_id = $3` do
    # predicado da consulta do *thread* — e esse predicado era ele proprio o
    # defeito do achado 2, pelo que saiu. O que se vigia agora e a coluna no
    # `SELECT`: sem ela, o chamador nao consegue distinguir «a nossa linha
    # ainda nao tem conversa gravada» de «o atributo e de outra conversa», e
    # **tudo** passa a recuperar-se, a passagem de outra conversa incluida.
    ('handoff: a consulta do thread deixa de trazer a conversa gravada', HND_SQL,
     '  SELECT c.contact_id, h.external_id, h.status, h.motivo\n',
     '  SELECT c.contact_id, h.status, h.motivo\n', HANDOFF),
    # KAM-343: a nota privada e o que o *agent bot* escreve nunca vao ao cliente.
    ('handoff: a nota privada volta a ir ao cliente', HND_EVENTOS,
     '    if (corpo["private"] === true || objecto(corpo["sender"])?.["type"] === "agent_bot") return null;',
     '    if (false) return null;', HANDOFF),
    # KAM-343: o `resolved` de uma passagem a que o AGR nao espera fecha-a no HND.
    ('handoff: a passagem sem grafo volta a pedir retoma', HND_PROVEDOR,
     '    if (linha.status === "degraded" || MOTIVOS_SEM_GRAFO.includes(linha.motivo)) {',
     '    if (false) {', HANDOFF),
    ('handoff: a passagem que nao existe passa a retomar-se', HND_PROVEDOR,
     '    if (linha === undefined) {',
     '    if (false) {', HANDOFF),
    ('handoff: a metrica volta a contar o webhook duplicado', HND_PROVEDOR,
     '    if (desfecho === "retomado") this.#metricas.contar(METRICA_HANDOFFS, estadoDe(outcome));',
     '    this.#metricas.contar(METRICA_HANDOFFS, estadoDe(outcome));', HANDOFF),
    ('handoff: o 401 da retoma passa a engolir-se', HND_RETOMA,
     '  if (resposta.status === 401) throw new RetomaNaoAutorizadaError();',
     '  if (false) throw new RetomaNaoAutorizadaError();', HANDOFF),
    ('handoff: o Retry-After deixa de ter tecto', HND_RETOMA,
     '  return ms > TECTO_DA_ESPERA_MS ? null : ms;',
     '  return ms;', HANDOFF),
    ('handoff: a retoma passa a repetir o 503 sem fim', HND_RETOMA,
     'export const TENTATIVAS_DA_RETOMA = 2;',
     'export const TENTATIVAS_DA_RETOMA = 3;', HANDOFF),
    # As cinco da revisao adversarial **deste** trabalho. As tres primeiras sao o
    # achado 2, que era a propria emenda 1.42 a reintroduzir o seu defeito por
    # outra porta: com o `external_id` no predicado da consulta do *thread*, o
    # *callback* de uma passagem `degraded` cuja conversa o provedor **ja tinha
    # criado** (o `abrirConversa` cria-a antes de a nota privada poder falhar)
    # caia em silencio — nenhuma retoma, 200 ao provedor, e o `interrupt()`
    # pendente para sempre, invisivel porque a varredura dos prazos filtra
    # `waiting`.
    ('handoff: a recuperacao pelo callback desaparece', HND_PROVEDOR,
     '\n    if (!linha.external_id) {',
     '\n    if (false) {', HANDOFF),
    ('handoff: a passagem sem grafo fecha sem gravar a conversa do callback', HND_PROVEDOR,
     '      await this.#bd.query(SQL_MARCAR_ABERTA, [tenantId, e.handoffId, e.externalId, ["waiting", "degraded"]]);\n      if (e.resolver',
     '      if (e.resolver', HANDOFF),
    ('handoff: a passagem sem grafo que expira pede retoma ao AGR', HND_PROVEDOR,
     '    if (linha.status === "waiting" && !MOTIVOS_SEM_GRAFO.includes(linha.motivo)) {',
     '    if (linha.status === "waiting") {', HANDOFF),
    ('handoff: o 404 do AGR na expiracao deixa a passagem em waiting', HND_PROVEDOR,
     '          if (!(erro instanceof RetomaRecusadaError)) throw erro;',
     '          throw erro;', HANDOFF),
    ('handoff: a reabertura ignora o cancelamento que chegou durante ela', HND_PROVEDOR,
     '    if (gravada.rows.length === 0) {',
     '    if (false) {', HANDOFF),
    ('handoff: a recuperacao passa a aceitar uma passagem concluida', HND_PROVEDOR,
     '        e.externalId,\n        ["waiting", "degraded"],',
     '        e.externalId,\n        ["waiting", "degraded", "resumed", "timeout", "cancelled"],',
     HANDOFF),
    ('handoff: a conversa do callback deixa de se confrontar com a da linha', HND_PROVEDOR,
     '    } else if (linha.external_id !== e.externalId) {',
     '    } else if (false) {', HANDOFF),
    # E as duas do orcamento, que o tecto do sono sozinho nao dava: o pior caso
    # eram 25 s dentro do pedido do *webhook* do provedor.
    ('handoff: o orcamento total da retoma desaparece', HND_RETOMA,
     '        restaDepoisDeDormir < MINIMO_DA_TENTATIVA_MS',
     '        false', HANDOFF),
    ('handoff: a segunda tentativa volta a levar o tecto inteiro', HND_RETOMA,
     '        Math.min(ESPERA_DA_RETOMA_MS, Math.max(resto, MINIMO_DA_TENTATIVA_MS)),',
     '        ESPERA_DA_RETOMA_MS,', HANDOFF),
    ('handoff: o marcar_aberta volta a descartar o resultado', HND_PROVEDOR,
     '    if (marcada.rows.length === 0) {',
     '    if (false) {', HANDOFF),
    ('handoff: o callback sem segredo volta a consultar primeiro', HND_PROVEDOR,
     '    if (segredoRecebido === null || segredoRecebido.length === 0) {',
     '    if (false) {', HANDOFF),
    # ------------------------------------------- KAM-020 (0012 e med)
    #
    # A divisao por suite nao e arbitraria: o que a base impoe vai a `tests`
    # (que corre a `test_media_schema`), o que a RLS impoe vai a
    # `tests_isolamento`, e o que o modulo decide vai a `tests_media` — que e a
    # unica que **le o texto do SQL**, porque corre contra um PostgreSQL. Uma
    # mutacao de SQL declarada numa suite com base falsa e imortal, e foi o que
    # o KAM-019 pagou.
    ('revisao 0012: a midia perde um estado do dominio', REV12,
     'ESTADOS_DE_MIDIA = (\n    "\'pendente\'",',
     'ESTADOS_DE_MIDIA = (', "tests"),
    ('revisao 0012: a midia perde uma classe do dominio', REV12,
     'CLASSES_DE_MIDIA = ("\'media_audio\'", "\'media_imagem\'", "\'media_documento\'")',
     'CLASSES_DE_MIDIA = ("\'media_audio\'", "\'media_imagem\'")', "tests"),
    ('revisao 0012: a origem deixa de ser unica', REV12,
     '            CONSTRAINT media_assets_origem_uq UNIQUE (tenant_id, wamid, media_id),',
     '', "tests"),
    ('revisao 0012: a unicidade da origem perde o tenant', REV12,
     'media_assets_origem_uq UNIQUE (tenant_id, wamid, media_id)',
     'media_assets_origem_uq UNIQUE (wamid, media_id)', MEDIA),
    # **A ancora leva o inicio da restricao inteira**, e nao uma linha dentro
    # dela. A primeira versao ancorava em `storage_ref IS NOT NULL` e apaga-la
    # deixava `OR (` seguido de `AND ...` — **SQL que nao analisa**: o `alembic
    # upgrade` falhava, a suite inteira ficava vermelha, e a mutacao contava
    # como apanhada sem nunca ter criado a tabela. Uma mutacao que morre por
    # sintaxe mede o PostgreSQL e nao o teste. Apanhada pela revisao
    # adversarial.
    ('revisao 0012: o armazenado deixa de exigir a chave', REV12,
     "            CONSTRAINT media_assets_armazenado_ck\n                CHECK (\n                    estado <> 'armazenado'",
     "            CONSTRAINT media_assets_armazenado_ck\n                CHECK (\n                    estado = estado\n                    OR estado <> 'armazenado'", "tests"),
    ('revisao 0012: a FK do contacto deixa de levar o tenant', REV12,
     '                FOREIGN KEY (tenant_id, contact_id)\n                REFERENCES platform.contacts (tenant_id, contact_id),',
     '                FOREIGN KEY (contact_id)\n                REFERENCES platform.contacts (contact_id),',
     "tests"),
    ('revisao 0012: a midia fica sem RLS (gate 6)', REV12,
     '    rls.enable_tenant_rls("media_assets")',
     '    pass  # rls.enable_tenant_rls("media_assets")', "tests_isolamento"),
    ('revisao 0012: o downgrade conta a midia com a politica de pe', REV12,
     '    rls.disable_tenant_rls("media_assets")',
     '    pass  # a politica fica de pe', "tests"),
    ('revisao 0012: a aplicacao passa a poder reescrever o wamid', REV12,
     'COLUNAS_DA_APLICACAO = (\n    "content_type",',
     'COLUNAS_DA_APLICACAO = (\n    "wamid",\n    "content_type",', "tests"),
    # **E a `classe`, que a revisao adversarial tirou da lista.** Reconceder-a
    # permite reclassificar um objecto, que muda a coluna de que depende a
    # politica de retencao do KAM-071 — um audio reclassificado como imagem
    # deixa de ter prazo e fica para sempre.
    ('revisao 0012: a aplicacao volta a poder reclassificar', REV12,
     'COLUNAS_DA_APLICACAO = (\n    "content_type",',
     'COLUNAS_DA_APLICACAO = (\n    "classe",\n    "content_type",', "tests"),
    ('revisao 0012: o sha256 deixa de ter forma', REV12,
     "                CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{{64}}$')",
     '                CHECK (sha256 IS NULL)', "tests"),
    # O modulo: o que ele decide, e cada uma morre numa bateria do gate 4 ou no
    # ensaio de base.
    ('media: o sticker deixa de ser imagem', MED_CLASSES,
     '  sticker: "media_imagem",',
     '', MEDIA),
    ('media: a allowlist de documentos abre-se', MED_CLASSES,
     '    tipos: ["application/pdf"],',
     '    tipos: ["application/pdf", "application/zip"],', MEDIA),
    ('media: o tamanho passa a ser verificado antes do tipo', MED_CLASSES,
     '  if (!permitido) return "tipo_nao_permitido";\n  if (tamanho > limite.bytesMaximos) return "tamanho_excedido";',
     '  if (tamanho > limite.bytesMaximos) return "tamanho_excedido";\n  if (!permitido) return "tipo_nao_permitido";',
     MEDIA),
    ('media: o limite de tamanho passa a recusar no limite', MED_CLASSES,
     '  if (tamanho > limite.bytesMaximos) return "tamanho_excedido";',
     '  if (tamanho >= limite.bytesMaximos) return "tamanho_excedido";', MEDIA),
    ('media: a resposta ao cliente passa a citar o tipo', MED_CLASSES,
     '    "Esse ficheiro e grande demais para mim. Pode enviar um mais pequeno?",',
     '    "Esse ficheiro e grande demais (mais de 5242880 bytes).",', MEDIA),
    ('media: o ON CONFLICT da reserva desaparece', MED_SQL,
     '      ON CONFLICT (tenant_id, wamid, media_id) DO NOTHING',
     '', MEDIA),
    ('media: a marcacao deixa de ter a monotonia no predicado', MED_SQL,
     "     AND estado = 'pendente'\n   RETURNING asset_id, estado\n`;\n\n/**\n * Marca a linha como rejeitada ou falhada.",
     "   RETURNING asset_id, estado\n`;\n\n/**\n * Marca a linha como rejeitada ou falhada.",
     MEDIA),
    # **Aqui estava a mutacao do `SQL_POR_ASSET`, e sai sem substituta.**
    #
    # Ela tirava o `tenant_id = $1` do predicado, e a revisao adversarial
    # mostrou que morria **por acidente**: a base falsa despacha por
    # `texto.includes("AND asset_id = $2")`, e sem o predicado o texto deixava
    # de casar o despacho — o `urlInterna` passava a devolver sempre `null` e
    # os testes caiam por isso, nao pela propriedade.
    #
    # **E pela propriedade ela e inobservavel:** na base verdadeira a RLS
    # esconde a linha do outro tenant, e na base falsa o `#porAsset` impoe o
    # tenant em JavaScript. Uma mutacao que nenhum teste pode matar pela razao
    # certa conta como prova de uma garantia que nao temos — e o que sustenta o
    # isolamento aqui e a politica `tenant_iso`, cuja mutacao esta declarada em
    # `tests_isolamento` e essa morre.
    ('media: a allowlist volta a correr no tipo anunciado', MED_PIPELINE,
     '    const motivo = recusar(classe, contentType, bytes.byteLength, this.#limitesDe(pedido));',
     '    const motivo = recusar(classe, pedido.contentTypeAnunciado ?? contentType, bytes.byteLength, this.#limitesDe(pedido));',
     MEDIA),
    # **A ordem dos passos nao se muta por troca de linhas** — isso daria um
    # ficheiro que nem compila, e a prova por mutacao mediria o `tsc` e nao os
    # testes. O que se muta e o **efeito** da reserva vir primeiro: faz-se a
    # leitura antes dela, que e o que um codigo que a puxasse para depois da
    # descarga faria. A idempotencia deixa de ser da base e passa a ser de uma
    # verificacao que duas chamadas concorrentes atravessam as duas.
    # **A ordem dos passos nao se muta por troca de linhas** — isso daria um
    # ficheiro que nem compila, e a prova mediria o `tsc` e nao os testes. O
    # que se muta e o **efeito** de a reserva vir primeiro: faz-se a leitura
    # antes dela, que e o que um codigo que a puxasse para depois da descarga
    # faria. A idempotencia deixa de ser da base e passa a ser de uma
    # verificacao que duas chamadas concorrentes atravessam as duas — e e o
    # ensaio de base, com duas ligacoes, que o apanha.
    ('media: a reserva passa a ser precedida de uma leitura', MED_PIPELINE,
     '    // **Passo 2: a reserva, e é aqui que a idempotência acontece.**\n    const reserva = await this.#bd.query<{ asset_id: string }>(SQL_RESERVAR, [',
     '    const antes = await this.#bd.query<{ asset_id: string }>(SQL_POR_ORIGEM, [\n      pedido.tenantId,\n      pedido.wamid,\n      pedido.mediaId,\n    ]);\n    if (antes.rows.length > 0) return this.#comoEsta(pedido, classe);\n    const reserva = await this.#bd.query<{ asset_id: string }>(SQL_RESERVAR, [', MEDIA),
    ('media: as tentativas passam de tres para uma', MED_PIPELINE,
     'export const TENTATIVAS = 3;',
     'export const TENTATIVAS = 1;', MEDIA),
    ('media: o AGR deixa de ser avisado', MED_PIPELINE,
     '    await this.#avisarAgr({',
     '    await Promise.resolve({', MEDIA),
    ('media: a retencao do audio passa a valer para tudo', MED_PIPELINE,
     '      classe === "media_audio"\n        ? new Date(agora.getTime() + RETENCAO_DE_AUDIO_MS)\n        : prazoDoCliente;',
     '      new Date(agora.getTime() + RETENCAO_DE_AUDIO_MS);', MEDIA),
    # KAM-384, a imagem de um cliente:
    # `guarda-se sem metadados, com noventa dias, na linha e no objecto`.
    ('media: a imagem do cliente guarda-se com os metadados', MED_PIPELINE,
     '      ({ bytes, contentType } = limpa);\n',
     '', MEDIA),
    # `**a imagem do cliente apagada durante a descarga nao ganha prazo outra vez**`.
    ('media: a marcacao volta a alongar o prazo', MED_SQL,
     '         retain_until = least(retain_until, $7)',
     '         retain_until = $7', MEDIA),
    # `o prazo e a chave ja estao na linha antes da descarga`.
    ('media: a reserva da imagem do cliente nasce sem prazo', MED_PIPELINE,
     '      doCliente ? chave : null,\n      prazoDoCliente,\n',
     '      doCliente ? chave : null,\n      null,\n', MEDIA),
    ('media: a retencao do audio deixa de existir', MED_PIPELINE,
     'export const RETENCAO_DE_AUDIO_MS = 24 * 60 * 60 * 1000;',
     'export const RETENCAO_DE_AUDIO_MS = 100 * 365 * 24 * 60 * 60 * 1000;', MEDIA),
    ('media: o TTL da url interna passa a ser escrito a mao', MED_PIPELINE,
     'export const TTL_DA_URL_INTERNA_S = TTL_MAXIMO_S;',
     'export const TTL_DA_URL_INTERNA_S = 600;', MEDIA),
    # A ancora leva a linha de cima porque ha agora **tres** verificacoes de
    # `rows.length === 0` no ficheiro: a revisao adversarial apanhou que os
    # dois caminhos de desfecho descartavam o resultado, e eles passaram a
    # le-lo. Esta e a do `armazenado`.
    ('media: o resultado da marcacao volta a ser descartado', MED_PIPELINE,
     '      retainUntil,\n    ]);\n    if (marcada.rows.length === 0) {',
     '      retainUntil,\n    ]);\n    if (false) {', MEDIA),
    # E as duas que a correccao criou, uma por caminho de desfecho.
    ('media: a rejeicao volta a descartar o resultado', MED_PIPELINE,
     '      "rejeitado",\n    ]);\n    if (marcada.rows.length === 0) {',
     '      "rejeitado",\n    ]);\n    if (false) {', MEDIA),
    ('media: a falha volta a descartar o resultado', MED_PIPELINE,
     '      "falhou",\n    ]);\n    if (marcada.rows.length === 0) {',
     '      "falhou",\n    ]);\n    if (false) {', MEDIA),
    ('media: um wa_type desconhecido passa a reservar linha', MED_PIPELINE,
     '    if (classe === null) {',
     '    if (false as boolean) {', MEDIA),
    ('handoff: a chave de idempotencia passa a derivar do texto', HND_RESPOSTA,
     'idempotencyKey: `hnd:${acontecimento.handoffId}:${acontecimento.mensagemId}`,',
     'idempotencyKey: `hnd:${acontecimento.handoffId}:${texto}`,', HANDOFF),
    ('handoff: a resposta humana passa a pedir licenca ao guarda', HND_RESPOSTA,
     '    doBot: false,',
     '    doBot: true,', HANDOFF),
    ('handoff: envia-se sem identificador do provedor', HND_RESPOSTA,
     '  if (acontecimento.mensagemId === null) {',
     '  if (false) {', HANDOFF),
    ('handoff: a janela fechada deixa de avisar o painel', HND_RESPOSTA,
     '    await avisarPainel({',
     '    await Promise.resolve({', HANDOFF),
    ('saida: a janela fechada deixa de recusar o envio livre', SAIDA_DECISAO,
     '      return { enviar: false, motivo: WINDOW_CLOSED };',
     '      return { enviar: true, kind: "service", templateName: null };', SAIDA),
    ('revisao 0009: o downgrade conta as conversas com a politica de pe', REV9,
     '    rls.disable_tenant_rls("conversations")\n    quantas = _contar()',
     '    quantas = _contar()\n    rls.disable_tenant_rls("conversations")',
     "tests"),
    ('revisao 0009: a conversa fica sem RLS (gate 6)', REV9,
     '    rls.enable_tenant_rls("conversations")\n',
     '', ISOLAMENTO),
    ('revisao 0009: a FK do canal deixa de levar o tenant', REV9,
     '                FOREIGN KEY (tenant_id, channel_id)\n                REFERENCES platform.tenant_channels (tenant_id, id),',
     '                FOREIGN KEY (channel_id)\n                REFERENCES platform.tenant_channels (id),', "tests"),
    ('revisao 0009: a FK do contacto deixa de levar o tenant', REV9,
     '                FOREIGN KEY (tenant_id, contact_id)\n                REFERENCES platform.contacts (tenant_id, contact_id),',
     '                FOREIGN KEY (contact_id)\n                REFERENCES platform.contacts (contact_id),', "tests"),
    ('revisao 0009: a unicidade da conversa perde o canal', REV9,
     '                UNIQUE (tenant_id, contact_id, channel_id)',
     '                UNIQUE (tenant_id, contact_id)', CHR),
    # **Nao ha mutacao ao `COLUNAS_DA_APLICACAO` da `0009`.** Ela esteve aqui e
    # sobreviveu a noite de 2026-10-26, por ser *equivalente*: a `0016` concede
    # `UPDATE (mode, last_human_activity_at)` em `conversations`, e as
    # concessoes por coluna **somam-se** (a propria `0016` escreve-o). Conceder
    # o `mode` ja na `0009` nao muda `head` em nada; a unica diferenca fica na
    # janela entre as duas revisoes, que nenhuma suite observa. A propriedade
    # que importa — quem pode escrever o `mode` em `head` — e medida pela
    # mutacao `modos 0016: a app perde o UPDATE do mode`, na seccao do KAM-018.
    ('revisao 0009: a janela deixa de ter de ser coerente', REV9,
     '            CONSTRAINT conversations_janela_ck',
     '            CONSTRAINT conversations_janela_sem_regra_ck', "tests"),
    # Os dois motivos do encaminhamento escolhem a `tests_chr` e **nao** a
    # `tests_entrada`, que seria o sitio onde as tres fontes do dominio se
    # comparam: a suite de entrada lanca os processos de producao do GWY e do
    # *worker*, e a copia da prova por mutacao nao leva `services/` nem o
    # `package.json` da raiz — nenhuma mutacao a pode escolher hoje (divida
    # registada). A `tests_chr` apanha-as de forma mais directa: sem o valor no
    # `CHECK`, a insercao da quarentena do CHR falha e o criterio 2 fica
    # vermelho contra o `CHECK` verdadeiro.
    ('revisao 0008: o motivo do canal desconhecido sai do dominio', REV8,
     '    "\'canal_desconhecido\'",\n',
     '', CHR),
    ('revisao 0008: o motivo da mensagem sem identidade sai do dominio', REV8,
     '    "\'mensagem_sem_identidade\'",\n',
     '', CHR),
    ('chr: a entrada expirada fica a servir de resposta', CHR_CANAL,
     '      // Expirou: sai antes de se ir à base, para que uma falha da base não\n      // deixe uma entrada velha a servir de resposta.\n      this.#esquecer(phoneNumberId);',
     '      // Expirou.', CHR),
    ('chr: um estado de canal desconhecido passa a ser aceite', CHR_CANAL,
     '  if (!ESTADOS_DE_CANAL.includes(estadoCanal)) {\n    throw new CanalIlegivelError("estado_canal");\n  }\n',
     '', CHR),
    ('chr: a guarda do Fluxo B deixa de ver a vertical', CHR_FLUXO_B,
     '  if (!permitidas.includes(contexto.vertical)) {',
     '  if (permitidas.includes(contexto.vertical)) {', CHR),
    ('chr: a guarda de arranque deixa de provar que ve tudo', CHR_FLUXO_B,
     '  const visivel = await cliente.query(SQL_VISIBILIDADE, []);\n  if (visivel.rows[0]?.ve_tudo !== true) throw new GuardaCegaError();\n',
     '', CHR),
    ('chr: o Fluxo B deixa de recusar e segue para a matriz', CHR_MODULO,
     '    if (recusa !== null) {',
     '    if (recusa === null && false) {', CHR),
    ('chr: uma conversa fora do modo bot volta a ir ao AGR', CHR_MODULO,
     '    if (modo !== MODO_POR_OMISSAO) {',
     '    if (modo === MODO_POR_OMISSAO && false) {', CHR),
    ('chr: a matriz deixa de poder negar o registo da conversa', CHR_MODULO,
     '    if (!registar.permitido) {',
     '    if (registar.permitido && false) {', CHR),
    ('chr: a matriz deixa de poder negar o processamento', CHR_MODULO,
     '    const processa = processar.permitido || emTeste;',
     '    const processa = true;', CHR),
    ('chr: a mensagem sem identidade volta a fazer o job repetir', CHR_MODULO,
     '    if (\n      interlocutor === null ||\n      (interlocutor.bsuid === null && interlocutor.telefone === null)\n    ) {',
     '    if (interlocutor === null) {', CHR),
    ('chr: o echo volta a poder ir ao AGR', CHR_MODULO,
     '    if (evento.kind === "echo") {',
     '    if (evento.kind === "echo" && false) {', CHR),
    ('chr: o modo desconhecido passa a ser tratado como conhecido', CHR_CONVERSAS,
     '  if (typeof mode !== "string" || !MODOS_CONHECIDOS.includes(mode)) {',
     '  if (typeof mode !== "string" && !MODOS_CONHECIDOS.includes(mode)) {', CHR),
    ('chr: a fusao reaponta sempre, e nunca dobra os tempos', CHR_CONVERSAS,
     '    if (typeof idPara !== "string") {',
     '    if (true) {', CHR),
    ('chr: o jobId passa a levar o wamid em claro', CHR_INVOCACAO,
     '  return createHash("sha256").update(`${tenantId}:${wamid}`, "utf8").digest("hex");',
     '  return `${tenantId}:${wamid}`;', CHR),
    ('chr: o SQL do canal deixa de filtrar pelo phone_number_id', CHR_SQL,
     '   WHERE c.phone_number_id = $1\n',
     '   WHERE $1 IS NOT NULL\n', CHR),
    ('chr: o SQL da conversa deixa de empurrar a janela', CHR_SQL,
     '     SET last_inbound_at   = GREATEST(conversations.last_inbound_at, EXCLUDED.last_inbound_at),\n         window_expires_at = GREATEST(conversations.window_expires_at, EXCLUDED.window_expires_at)\n',
     '     SET last_inbound_at   = platform.conversations.last_inbound_at,\n         window_expires_at = platform.conversations.window_expires_at\n', CHR),
    # ----------------------------------------------- KAM-023 (free tier)
    #
    # Cada uma volta o codigo a um defeito **real**, e a maior parte a um
    # defeito que custa dinheiro a uma PME ou um aviso a quem opera.
    #
    # **Nenhuma toca no predicado `tenant_id` das consultas**, e isso e
    # deliberado: com a RLS ligada, tirar o predicado explicito nao muda nada
    # — a politica `tenant_iso` filtra igual —, pelo que seria uma mutacao que
    # nenhum teste pode matar. Uma sobrevivente por desenho e pior do que
    # nenhuma, porque conta como prova. Essa defesa em profundidade fica dita
    # na seccao de verificacao do ticket, como o que e.
    ('free tier: o mes volta a sair como `date` e nao em texto', FT_SQL,
     "to_char(c.free_tier_month, 'YYYY-MM-DD') AS mes",
     "c.free_tier_month AS mes", SAIDA),
    ('free tier: a leitura ignora o mes guardado e devolve o contador velho', FT_SQL,
     "  SELECT CASE\n             WHEN c.free_tier_month\n                  IS DISTINCT FROM platform.ten_periodo(coalesce($3, now()))\n             THEN 0\n             ELSE c.free_tier_used\n         END AS usadas,",
     "  SELECT c.free_tier_used AS usadas,", SAIDA),
    ('free tier: o reinicio volta a ser `<>` e o NULL deixa de contar', FT_SQL,
     "             WHEN antes.free_tier_month\n                  IS DISTINCT FROM platform.ten_periodo(coalesce($3, now()))",
     "             WHEN antes.free_tier_month\n                  <> platform.ten_periodo(coalesce($3, now()))", SAIDA),
    ('free tier: o mes novo comeca em 0 e perde a primeira entrega', FT_SQL,
     "             THEN 1\n             ELSE antes.free_tier_used + 1",
     "             THEN 0\n             ELSE antes.free_tier_used + 1", SAIDA),
    ('free tier: o incremento perde o FOR UPDATE e o `antes` deixa de valer', FT_SQL,
     "      SELECT id, free_tier_used, free_tier_month\n        FROM platform.tenant_channels\n       WHERE tenant_id = $1 AND phone_number_id = $2\n         FOR UPDATE",
     "      SELECT id, free_tier_used, free_tier_month\n        FROM platform.tenant_channels\n       WHERE tenant_id = $1 AND phone_number_id = $2", SAIDA),
    ('free tier: a janela de falhas passa a contar o que nao tem destino', FT_SQL,
     "         AND m.state IN ('delivered', 'read', 'failed')",
     "         AND m.state IN ('queued', 'sent', 'delivered', 'read', 'failed')", SAIDA),
    ('free tier: o aviso volta a ser o valor e nao a travessia', FT_CUSTO,
     "  if (de < AVISO_EM && para >= AVISO_EM) return \"aviso\";",
     "  if (para >= AVISO_EM) return \"aviso\";", SAIDA),
    ('free tier: o reinicio deixa de normalizar o `antes`', FT_CUSTO,
     "  const de = reiniciou ? 0 : Math.trunc(antes);",
     "  const de = Math.trunc(antes);", SAIDA),
    ('free tier: o racio volta a ser limitado a 1', FT_CUSTO,
     "  return Math.trunc(usadas) / FREE_TIER_DE_SERVICE;",
     "  return Math.min(1, Math.trunc(usadas) / FREE_TIER_DE_SERVICE);", SAIDA),
    ('free tier: a estimativa perde o `max(0, ...)` e fica negativa', FT_CUSTO,
     "  const acima = Math.max(0, Math.trunc(usadas) - FREE_TIER_DE_SERVICE);",
     "  const acima = Math.trunc(usadas) - FREE_TIER_DE_SERVICE;", SAIDA),
    ('free tier: a suspeita deixa de exigir o tecto esgotado', FT_CUSTO,
     "  if (Math.trunc(usadas) < FREE_TIER_DE_SERVICE) return false;\n  if (janela.total < JANELA_DE_FALHAS) return false;",
     "  if (janela.total < JANELA_DE_FALHAS) return false;", SAIDA),
    ('free tier: a divergencia perde o guarda do denominador zero', FT_CUSTO,
     "  if (medido === 0) return null;",
     "  if (false) return null;", SAIDA),
    ('free tier: a metrica volta a aceitar um tenant_id como etiqueta', FT_METRICAS,
     "        throw new SufixoInvalidoError(metrica, sufixo);",
     "        void sufixo;", SAIDA),
    ('free tier: a reconciliacao volta a comparar meses em UTC', FT_SQL,
     "     AND platform.ten_periodo(m.delivered_at)\n         = platform.ten_periodo(coalesce($3, now()))",
     "     AND m.delivered_at >= platform.ten_periodo(coalesce($3, now()))", SAIDA),
    # ------------------------------------- KAM-023, revisao 0013 (restricao)
    #
    # As quatro primeiras sao da revisao e correm na suite `tests`; as sete
    # seguintes sao do codigo e correm na `tests_outbound`.
    #
    # **Uma foi descartada, e vale dizer qual:** apagar o `REVOKE`/`GRANT`
    # que o `downgrade` fazia antes do `DROP COLUMN`. Nenhum teste a podia
    # matar — o PostgreSQL remove a concessao com a coluna, pelo que os
    # grants da `0001` sobrevivem ao `DROP` por si sos e o resultado e o
    # mesmo. Uma mutacao imortal nao e um teste em falta, e um sinal de que
    # o codigo nao faz nada: aquelas duas instrucoes sairam da revisao.
    ('restricao 0013: o dominio do motivo perde um valor', REV13,
     "MOTIVOS_DE_RESTRICAO = (\"'payment_method'\", \"'quality'\", \"'policy'\")",
     "MOTIVOS_DE_RESTRICAO = (\"'payment_method'\", \"'quality'\")", "tests"),
    ('restricao 0013: o conjunto de codigos perde o tecto', REV13,
     "OR array_length(meta_error_codes_seen, 1) <= {TECTO_DE_CODIGOS}",
     "OR true", "tests"),
    # **Na `0014` e nao na `0013`, pela mesma razao que a do `tipo` na `0007`.**
    # Na `0013` era *equivalente* e sobreviveu a noite de 2026-10-26: a `0014`
    # repete o padrao `REVOKE UPDATE ON platform.tenant_channels FROM kamba_app`
    # seguido do `GRANT` da sua propria lista, que **contem**
    # `motivo_restricao` — a concessao que a mutacao tirava a `0013` era reposta
    # uma revisao depois, e `head` ficava igual. O texto e o mesmo nas duas
    # revisoes, e e na `0014` que ele decide o estado de `head`: la, o
    # `test_a_app_pode_escrever_as_duas_colunas_novas` compara o conjunto
    # inteiro de colunas de `UPDATE` e apanha-a.
    ('restricao 0014: a app deixa de poder escrever o motivo', REV14,
     "                      last_account_update_at, motivo_restricao,",
     "                      last_account_update_at,", "tests"),
    ('restricao 0013: o conjunto de codigos passa a ser anulavel', REV13,
     "ADD COLUMN meta_error_codes_seen integer[] NOT NULL DEFAULT '{{}}'",
     "ADD COLUMN meta_error_codes_seen integer[] DEFAULT '{{}}'", "tests"),
    ('restricao: a marca deixa de preservar a primeira', FT_SQL,
     "     SET motivo_restricao = COALESCE(antes.motivo_restricao, $3),",
     "     SET motivo_restricao = $3,", SAIDA),
    ('restricao: o `marcado` volta a sair do valor novo', FT_SQL,
     "             (antes.motivo_restricao IS NULL) AS marcado,",
     "             (c.motivo_restricao IS NOT NULL) AS marcado,", SAIDA),
    ('restricao: a marca perde o FOR UPDATE e o evento sai duas vezes', FT_SQL,
     "      SELECT id, motivo_restricao, meta_error_codes_seen\n        FROM platform.tenant_channels\n       WHERE tenant_id = $1 AND phone_number_id = $2\n         FOR UPDATE",
     "      SELECT id, motivo_restricao, meta_error_codes_seen\n        FROM platform.tenant_channels\n       WHERE tenant_id = $1 AND phone_number_id = $2", SAIDA),
    ('restricao: o conjunto de codigos passa a aceitar repetidos', FT_SQL,
     "             WHEN $4::integer = ANY(antes.meta_error_codes_seen)\n                  THEN antes.meta_error_codes_seen",
     "             WHEN false THEN antes.meta_error_codes_seen", SAIDA),
    ('restricao: um statuses sem codigo passa a guardar NULL no conjunto', FT_SQL,
     "             WHEN $4::integer IS NULL THEN antes.meta_error_codes_seen",
     "             WHEN false THEN antes.meta_error_codes_seen", SAIDA),
    ('restricao: levantar deixa de olhar para o motivo que lhe dao', FT_SQL,
     "     AND c.motivo_restricao = $3\n   RETURNING c.id",
     "     AND c.motivo_restricao IS NOT NULL\n   RETURNING c.id", SAIDA),
    ('restricao: o event_id ausente passa a ser calado', FT_MODULO,
     "    if (typeof eventoId !== \"string\") {",
     "    if (false) {", SAIDA),
    ('free tier: um canal desconhecido volta a ganhar mil mensagens gratis', FT_MODULO,
     "const DESCONHECIDO = {\n  usadas: FREE_TIER_DE_SERVICE,",
     "const DESCONHECIDO = {\n  usadas: 0,", SAIDA),
    # ------------------------------------ KAM-021, revisao 0014 (qualidade)
    #
    # As sete primeiras sao da revisao: seis correm na suite `tests`, onde vive
    # o `test_qualidade_schema.py`, e uma na `tests_isolamento`, porque quem ve
    # a politica desaparecer e o X-05. As dezoito seguintes sao do codigo e
    # correm na `tests_outbound`.
    #
    # **Duas foram descartadas, e vale dizer quais e porque.** A primeira era
    # trocar a FK composta do canal por uma simples (`REFERENCES
    # tenant_channels (id)`): a `tenant_channels` nao tem unicidade em `id`
    # sozinho, pelo que a migracao **nao corre** — e uma mutacao que rebenta na
    # criacao e apanhada por qualquer teste, o que nao prova nada sobre a FK. A
    # segunda era retirar o `ocorrido_em` do `ORDER BY` do registo: a ordem das
    # linhas nao e afirmada por teste nenhum — e nao devia ser, porque os
    # webhooks chegam fora de ordem —, pelo que a mutacao seria imortal.
    ('qualidade 0014: o dominio dos eventos perde o do template', REV14,
     "    \"'account_alerts'\",\n    \"'message_template_quality_update'\",",
     "    \"'account_alerts'\",", "tests"),
    ('qualidade 0014: a chave passa a ser unica globalmente', REV14,
     "                UNIQUE (tenant_id, event_key),",
     "                UNIQUE (event_key),", "tests"),
    ('qualidade 0014: a primeira linha de um canal deixa de caber', REV14,
     "            valor_anterior text,",
     "            valor_anterior text NOT NULL,", "tests"),
    ('qualidade 0014: um valor vazio passa a ser um valor', REV14,
     "                CHECK (btrim(valor_novo) <> ''),",
     "                CHECK (true),", "tests"),
    ('qualidade 0014: o tecto de numeros passa a aceitar zero', REV14,
     "                OR max_phone_numbers_per_business > 0",
     "                OR max_phone_numbers_per_business >= 0", "tests"),
    ('qualidade 0014: a app ganha UPDATE no registo que nao se corrige', REV14,
     "\"GRANT SELECT, INSERT ON platform.channel_quality_log TO kamba_app\"",
     "\"GRANT SELECT, INSERT, UPDATE ON platform.channel_quality_log TO kamba_app\"",
     "tests"),
    ('qualidade 0014: o registo nasce sem politica de tenant', REV14,
     '    rls.enable_tenant_rls("channel_quality_log")',
     '    pass  # rls.enable_tenant_rls("channel_quality_log")', "tests_isolamento"),
    ('qualidade: o registo passa a reescrever a linha que ja existia', QL_SQL,
     "      ON CONFLICT (tenant_id, event_key) DO NOTHING",
     "      ON CONFLICT (tenant_id, event_key) DO UPDATE\n            SET valor_novo = EXCLUDED.valor_novo",
     SAIDA),
    ('avisos da meta: um aviso atrasado desfaz o mais recente', AM_ESTADO,
     "Date.parse(guardada.em) > em.getTime()", "Date.parse(guardada.em) > Infinity", SAIDA),
    ('avisos da meta: uma restricao nunca caduca', AM_ESTADO,
     "return Date.parse(a.ate) > agora.getTime();", "return true;", SAIDA),
    ('avisos da meta: nao poder responder deixa responder', AM_ESTADO,
     'emVigor(avisos, "responder", agora)\n      ? "desligado"', 'false\n      ? "desligado"', SAIDA),
    ('avisos da meta: o canal deixa de se trancar', AM_SQL,
     "   WHERE tenant_id = $1 AND id = $2\n     FOR UPDATE`;", "   WHERE tenant_id = $1 AND id = $2`;", SAIDA),
    ('avisos da meta: a leitura da qualidade mexe num canal desligado', AM_APLICAR,
     '(linha.estado !== "ativo" && linha.estado !== "restrito")', "false", SAIDA),
    ('avisos da meta: a resposta por sair repete a que ja saiu', AM_SQL,
     "r ON r.entregue_at IS NULL", "r ON true", SAIDA),
    ('avisos da meta: levantar a restricao apaga a de pagamento', AM_SQL,
     "AND estado = 'restrito' AND motivo_restricao = 'policy'", "AND estado = 'restrito'", SAIDA),
    ('qualidade: restringir deixa de exigir que haja transicao', QL_SQL,
     "     AND estado = 'ativo'\n   RETURNING id",
     "   RETURNING id", SAIDA),
    ('qualidade: restringir passa a sobrepor a marca de outro ticket', QL_SQL,
     "         motivo_restricao = COALESCE(motivo_restricao, 'quality')",
     "         motivo_restricao = 'quality'", SAIDA),
    ('qualidade: repor deixa de olhar para o motivo que la esta', QL_SQL,
     "     AND motivo_restricao = 'quality'\n   RETURNING id",
     "   RETURNING id", SAIDA),
    ('qualidade: a medicao passa a contar envios e nao pessoas', QL_SQL,
     "  SELECT count(DISTINCT m.contact_id)::bigint AS unicos",
     "  SELECT count(m.contact_id)::bigint AS unicos", SAIDA),
    ('qualidade: a resposta dentro da janela passa a consumir escalao', QL_SQL,
     "     AND m.kind <> 'service'",
     "     AND m.kind IS NOT NULL", SAIDA),
    ('qualidade: o que a fila ainda tem em mao passa a contar', QL_SQL,
     "     AND m.state <> 'queued'",
     "     AND m.state IS NOT NULL", SAIDA),
    ('qualidade: a janela movel passa a ser de 48 h', QL_SQL,
     "     AND m.created_at >= coalesce($3, now()) - interval '24 hours'",
     "     AND m.created_at >= coalesce($3, now()) - interval '48 hours'", SAIDA),
    ('qualidade: a pausa do template passa a casar por prefixo de idioma', QL_SQL,
     "         quality = COALESCE($4, quality),\n         updated_at = now()\n   WHERE tenant_id = $1 AND name = $2 AND lang = $3",
     "         quality = COALESCE($4, quality),\n         updated_at = now()\n   WHERE tenant_id = $1 AND name = $2 AND lang LIKE left($3, 2) || '%'",
     SAIDA),
    ('qualidade: a marca de revisao passa a mexer nos nao aprovados', QL_SQL,
     "     AND status = 'approved'\n   RETURNING name",
     "   RETURNING name", SAIDA),
    ('qualidade: um corpo sem tecto passa a apagar o tecto que se sabia', QL_SQL,
     "         max_phone_numbers_per_business =\n             COALESCE($4::integer, max_phone_numbers_per_business)",
     "         max_phone_numbers_per_business = $4::integer", SAIDA),
    ('qualidade: o aviso de amarelo volta a sair em cada webhook', QL_DECISAO,
     '  return qualidade === "yellow" && anterior !== "yellow";',
     '  return qualidade === "yellow";', SAIDA),
    ('qualidade: o aviso do escalao passa a exigir ultrapassar os 80%', QL_DECISAO,
     "  return { unicos, escalao, racio, avisa: racio >= FRACCAO_DE_AVISO };",
     "  return { unicos, escalao, racio, avisa: racio > FRACCAO_DE_AVISO };", SAIDA),
    ('qualidade: um valor desconhecido passa a decidir o estado', QL_DECISAO,
     '  if (qualidade === null) return "nada";',
     '  if (false) return "nada";', SAIDA),
    ('qualidade: o estado de reposicao deixa de ser o activo', QL_DECISAO,
     '  if (accao === "repor") return ESTADO_ACTIVO;',
     '  if (accao === "repor") return ESTADO_RESTRITO;', SAIDA),
    ('qualidade: um red repetido volta a ser uma transicao', QL_DECISAO,
     '    return estado === ESTADO_RESTRITO ? "nada" : "restringir";',
     '    return "restringir";', SAIDA),
    ('qualidade: o tecto do primeiro escalao passa a ser dez vezes maior', QL_CONTRATO,
     "  TIER_250: 250,",
     "  TIER_250: 2_500,", SAIDA),
    ('qualidade: a traducao volta a aceitar qualquer cadeia', QL_CONTRATO,
     "  return CANONICO_DA_META[bruto] ?? null;",
     "  return CANONICO_DA_META[bruto] ?? (bruto.toLowerCase() as Qualidade);", SAIDA),
    ('qualidade: a fraccao de aviso deixa de ser a do free tier', QL_CONTRATO,
     "export const FRACCAO_DE_AVISO = 0.8;",
     "export const FRACCAO_DE_AVISO = 0.95;", SAIDA),
    ('qualidade: o racio sem observacao passa a dizer que esta folgado', QL_METRICAS,
     "    if (this.#racioPorCanal.size === 0) return -1;",
     "    if (this.#racioPorCanal.size === 0) return 0;", SAIDA),
    ('qualidade: um evento repetido volta a escrever e a restringir', QL_MODULO,
     "    if (!registou) {\n      // Evento repetido: nada mudou e nada se anuncia.",
     "    if (false) {\n      // Evento repetido: nada mudou e nada se anuncia.", SAIDA),
    ('qualidade: o channel.updated passa a sair sem transicao', QL_MODULO,
     "    if (restringiu || reposto) {",
     "    if (true) {", SAIDA),
    ('qualidade: um valor desconhecido passa a apagar a qualidade do canal', QL_MODULO,
     "    if (qualidade === null) {",
     "    if (false && qualidade === null) {", SAIDA),
    ('qualidade: o evento passa a sair depois de a cache esquecer', QL_MODULO,
     "      await this.#emitir?.(\n        canal.tenantId,\n        canal.channelId,\n        canal.phoneNumberId,\n        MOTIVO_DE_QUALIDADE,\n      );\n      this.#invalidar?.(canal.channelId);",
     "      this.#invalidar?.(canal.channelId);\n      await this.#emitir?.(\n        canal.tenantId,\n        canal.channelId,\n        canal.phoneNumberId,\n        MOTIVO_DE_QUALIDADE,\n      );", SAIDA),
    ('criterio 9: a matriz deixa de ser consultada quando ha par de estados', SAIDA_DECISAO,
     "  if (estado === null) return true;\n  return tenantGate(",
     "  if (estado === null || true) return true;\n  return tenantGate(", SAIDA),
    ('criterio 9: a mensagem de sessao passa a pedir a accao de template', SAIDA_DECISAO,
     '  service: "responder_sessao",',
     '  service: "enviar_template_utilidade",', SAIDA),
    # KAM-343, criterio 11: a «Loja temporariamente indisponivel» pergunta pela
    # `mensagem_estatica`; sem isto, um tenant suspenso recusa-a como a resposta de sessao.
    ('saida: a mensagem estatica volta a pedir a resposta de sessao', SAIDA_DECISAO,
     '    const accao: Accao = estatica ? "mensagem_estatica" : ACCAO_POR_CATEGORIA.service;',
     '    const accao: Accao = ACCAO_POR_CATEGORIA.service;', SAIDA),
    ('criterio 9: um canal que a porta nao encontra volta a enviar', SAIDA_ADAPTER,
     '      if (estado === null) return this.#recusar(pedido, "STATE_REFUSED");',
     '      if (false) return this.#recusar(pedido, "STATE_REFUSED");', SAIDA),
    # -------------------------------- KAM-022, revisao 0015 (consentimento)
    #
    # As oito primeiras sao da revisao: sete correm na suite `tests`, onde vive
    # o `test_consentimento_schema.py`, e uma na `tests_isolamento`, porque quem
    # ve a politica desaparecer e o X-05. As vinte seguintes sao do codigo e
    # correm na `tests_outbound`.
    #
    # **A mutacao mais importante desta lista e a do `security_invoker`**, e ela
    # nao e uma mutacao de logica: tira uma opcao de uma vista. Sem ela, a vista
    # corre com os privilegios do dono e a RLS passa a depender do `FORCE` — e o
    # que a mata e o `verificar_vistas` do catalogo, que existe desde o KAM-004
    # e que esta revisao foi a primeira a por a prova.
    #
    # **Duas foram escritas e descartadas.** A primeira trocava o `DISTINCT ON`
    # da vista por um `GROUP BY`: nao ha forma de o escrever que devolva as
    # mesmas colunas, pelo que a migracao nao corre — e uma mutacao que rebenta
    # na criacao e apanhada por qualquer teste, o que nao prova nada sobre a
    # vista. A segunda apagava o `DROP VIEW` do `downgrade`: sem `CASCADE`, o
    # `DROP TABLE` **falha** enquanto a vista existir, pelo que o `downgrade`
    # rebenta — e o teste que o apanha nao diz nada sobre a ordem, diz que o
    # Alembic falhou.
    ('consentimento 0015: o dominio das finalidades perde a ultima', REV15,
     "    \"'partilha_estafeta'\",\n    \"'notificacao_dono'\",",
     "    \"'partilha_estafeta'\",", "tests"),
    ('consentimento 0015: a vista deixa de correr como quem a consulta', REV15,
     "          WITH (security_invoker = true) AS",
     "          AS", "tests_isolamento"),
    # **A mutacao de um defeito que o CI apanhou e eu tinha afirmado como
    # impossivel duas vezes** (na revisao e no dicionario): sem o
    # `registado_em` na ordem, duas provas do mesmo trio com o mesmo
    # `ocorrido_em` — a hora da Meta tem resolucao de segundos — faziam a vista
    # escolher pelo `uuid`, arbitrariamente.
    ('consentimento 0015: a vista perde o desempate do registado_em', REV15,
     "                  ocorrido_em DESC, registado_em DESC, id DESC",
     "                  ocorrido_em DESC, id DESC", "tests"),
    ('consentimento 0015: a prova perde a unicidade que da a idempotencia', REV15,
     "            CONSTRAINT consent_event_prova_uq\n                UNIQUE (tenant_id, contact_id, purpose, evidence_hash),",
     "", "tests"),
    # **Nao ha mutacao que torne esta unicidade global.** A que estava aqui
    # tirava o `tenant_id` da chave e sobreviveu a noite de 2026-10-26, por ser
    # *equivalente*: em `consent_event` o `contact_id` **determina** o
    # `tenant_id`. A FK e composta (`(tenant_id, contact_id)` →
    # `contacts (tenant_id, contact_id)`) e o `contacts.contact_id` e a chave
    # primaria **global** da tabela (`contacts_pkey`, 0003), pelo que cada
    # `contact_id` tem exactamente um tenant. As duas chaves —
    # `(tenant_id, contact_id, purpose, evidence_hash)` e
    # `(contact_id, purpose, evidence_hash)` — recusam o mesmo conjunto de
    # linhas, e nenhum teste as pode distinguir sem primeiro largar aquela
    # chave primaria ou aquela FK, que e onde a invariante de facto vive.
    # Que a restricao **exista** continua medido: e a mutacao de cima, que a
    # apaga, e o `test_a_mesma_prova_duas_vezes_e_recusada` apanha-a.
    ('consentimento 0015: o resumo da prova passa a aceitar qualquer tamanho', REV15,
     "            CONSTRAINT consent_event_evidence_ck\n                CHECK (octet_length(evidence_hash) = {BYTES_DO_SHA256})",
     "            CONSTRAINT consent_event_evidence_ck\n                CHECK (octet_length(evidence_hash) >= 1)", "tests"),
    ('consentimento 0015: a app ganha UPDATE na prova que nao se corrige', REV15,
     '"GRANT SELECT, INSERT ON platform.consent_event TO kamba_app"',
     '"GRANT SELECT, INSERT, UPDATE ON platform.consent_event TO kamba_app"',
     "tests"),
    ('consentimento 0015: a app ganha INSERT no texto juridico', REV15,
     '"GRANT SELECT ON platform.consent_texts TO kamba_app"',
     '"GRANT SELECT, INSERT ON platform.consent_texts TO kamba_app"', "tests"),
    ('consentimento 0015: a prova nasce sem politica de tenant', REV15,
     '    rls.enable_tenant_rls("consent_event")',
     '    pass  # rls.enable_tenant_rls("consent_event")', "tests_isolamento"),
    ('consentimento: a versao vigente passa a incluir as futuras', CS_SQL,
     "     AND vigente_desde <= coalesce($2, now())",
     "     AND vigente_desde IS NOT NULL", SAIDA),
    ('consentimento: a versao vigente passa a ser a mais antiga', CS_SQL,
     "   ORDER BY vigente_desde DESC\n   LIMIT 1",
     "   ORDER BY vigente_desde ASC\n   LIMIT 1", SAIDA),
    ('consentimento: o estado passa a ler a tabela em vez da vista', CS_SQL,
     "    FROM platform.consent_actual\n   WHERE tenant_id = $1 AND contact_id = $2 AND purpose = $3",
     "    FROM platform.consent_event\n   WHERE tenant_id = $1 AND contact_id = $2 AND purpose = $3",
     SAIDA),
    ('consentimento: o registo passa a reescrever a prova que ja existia', CS_SQL,
     "      ON CONFLICT (tenant_id, contact_id, purpose, evidence_hash) DO NOTHING",
     "      ON CONFLICT (tenant_id, contact_id, purpose, evidence_hash) DO UPDATE\n            SET accepted = EXCLUDED.accepted",
     SAIDA),
    ('consentimento: a contagem de avisos passa a contar a conversa toda', CS_SQL,
     "     AND idempotency_key LIKE $3\n     AND idempotency_key NOT LIKE $6\n",
     "     AND $3::text IS NOT NULL\n     AND idempotency_key NOT LIKE $6\n", SAIDA),
    # O filtro da conversa nao tem mutacao: a chave ja a leva, e tira-lo nao muda nada.
    # KAM-466: a mensagem repetida depois de um limite nao gasta um aviso, nem sai outra vez.
    ('esperas: o aviso da propria mensagem conta para o tecto', CS_SQL,
     "     AND idempotency_key NOT LIKE $6\n", "     AND $6::text IS NOT NULL\n", SAIDA),
    # KAM-343, fase 4: o PARAR com um colega passa pelo gate e chega ao Chatwoot em `humano`
    # (criterio 9, achado 1); o colega em pausa abre a passagem fora do gate (3A, achado 3).
    ('consentimento: o PARAR com um colega a responder deixa de passar pelo gate', CHR_MODULO,
     '((modo === "humano" || modo === "dono") && evento.texto != null && eParar(evento.texto))',
     'false', SAIDA),
    ('consentimento: o PARAR com um colega chega ao dono ja em pausada, e nao ao espelho', CHR_MODULO,
     'modoDaEntrega = modo === "humano" && passagem.modo === "pausada" ? modo : passagem.modo;',
     'modoDaEntrega = passagem.modo;', SAIDA),
    ('consentimento: o colega em pausa volta a passar pelo gate', 'packages/core-ts/src/modos/ligacao.ts',
     'if (emPausa && p.botao === BOTAO_DO_COLEGA && d.colega !== undefined) {',
     'if (false) {', SAIDA),
    # KAM-343, fase 4 (achados 1, 3, 6 e 7 da revisao): as leituras do anfitriao do HND antes
    # de escrever a quem pediu para parar, e antes de repetir um aviso.
    ('consentimento: a repeticao conta o que saiu antes da falha', CS_SQL,
     "              AND m.created_at > original.created_at\n",
     "", SAIDA),
    ('consentimento: a repeticao conta as mensagens falhadas como saidas', CS_SQL,
     "              AND m.state NOT IN ('failed', 'suppressed_by_human')\n",
     "", SAIDA),
    ('consentimento: a repeticao conta um PARAR anterior a falha', CS_SQL,
     "              AND e.registado_em >= original.created_at\n",
     "", SAIDA),
    ('consentimento: a repeticao sai a quem pediu para ser apagado', CS_SQL,
     "              AND k.erased_at IS NULL\n",
     "", SAIDA),
    ('consentimento: a repeticao nao segue as fusoes ate quem ficou', CS_SQL,
     "WHERE k.merged_into IS NOT NULL AND f.passos < 8",
     "WHERE false", SAIDA),
    ('consentimento: o PARAR desde um instante conta os de antes dele', CS_SQL,
     "              AND e.registado_em >= $3\n",
     "", SAIDA),
    ('consentimento: o PARAR da passagem conta os de antes de ela abrir', CS_SQL,
     "              AND e.registado_em >= h.opened_at\n",
     "", SAIDA),
    ('modos: a passagem de quem disse PARAR volta ao relogio da Meta', MO_SQL,
     "AND e.registado_em >= h.opened_at",
     "AND e.ocorrido_em >= h.opened_at", "tests_modos"),
    # KAM-343, decisao 2A: o tecto conta so os avisos do texto vigente que chegaram a sair.
    ('consentimento: um aviso falhado volta a contar para o tecto', CS_SQL,
     "     AND state NOT IN ('failed', 'suppressed_by_human')\n",
     "", SAIDA),
    ('consentimento: os avisos de um texto anterior voltam a contar para o tecto', CS_SQL,
     "GREATEST($4::timestamptz, coalesce($5::timestamptz, '-infinity'))",
     "coalesce($5::timestamptz, '-infinity')", SAIDA),
    # KAM-343, decisao 6A: o tecto dos avisos falhados conta so as repeticoes que falharam.
    ('consentimento: o tecto 6A conta as repeticoes que sairam', CS_SQL,
     "     AND state = 'failed'\n",
     "", SAIDA),
    ('consentimento: o PARAR passa a disparar dentro de uma frase', CS_PARAR,
     "  return (PALAVRAS_DE_PARAR as readonly string[]).includes(limpo);",
     "  return PALAVRAS_DE_PARAR.some((p) => limpo.includes(p));", SAIDA),
    ('consentimento: a normalizacao deixa de tirar os acentos', CS_PARAR,
     '    .replace(/[\u0300-\u036f]/g, "")',
     '    .replace(/[\u0300-\u036f]/g, "\u0301")', SAIDA),
    ('consentimento: a normalizacao deixa de ignorar a caixa', CS_PARAR,
     "    .toLowerCase()\n    .replace(/[^\\p{L}\\p{N}\\s]/gu, \" \")",
     "    .replace(/[^\\p{L}\\p{N}\\s]/gu, \" \")", SAIDA),
    ('consentimento: a lista de opt-out perde o PARAR do criterio', CS_PARAR,
     'export const PALAVRAS_DE_PARAR = ["parar", "stop"] as const;',
     'export const PALAVRAS_DE_PARAR = ["stop"] as const;', SAIDA),
    # KAM-343, decisao 5A: a pergunta pendente e a ultima a que so o gate respondeu.
    ('chr: a pergunta pendente deixa de ver qualquer resposta depois dela', 'packages/core-ts/src/chr/consultas.ts',
     "              AND coalesce(o.idempotency_key, '') NOT LIKE 'enviar_politica:%'\n",
     "              AND false\n", SAIDA),
    ('chr: o aviso do gate passa a contar como resposta a pergunta', 'packages/core-ts/src/chr/consultas.ts',
     "              AND coalesce(o.idempotency_key, '') NOT LIKE 'aviso:%'\n",
     "", SAIDA),
    ('chr: a pergunta retomada vai como o toque no Continuar', 'packages/core-ts/src/chr/chr.ts',
     '      type: retomada ? "text" : (evento.waType ?? "outro"),',
     '      type: evento.waType ?? "outro",', SAIDA),
    ('chr: o texto deixa de se guardar antes do gate', 'packages/core-ts/src/chr/chr.ts',
     "      messageId = await this.#gravarTexto(evento, contexto.tenant_id, contactId, conversa.id);\n      const passagem",
     "      const passagem", SAIDA),
    ('modos: o segundo Continuar volta a retomar a pergunta', 'packages/core-ts/src/modos/ligacao.ts',
     'retoma: r.accao === "registar_e_seguir" && r.registou };',
     'retoma: r.accao === "registar_e_seguir" || r.accao === "seguir" };', SAIDA),
    ('chr: a pergunta pendente esquece a janela de 24 h', 'packages/core-ts/src/chr/consultas.ts',
     "     AND m.criado_at > now() - interval '24 hours'\n",
     "", SAIDA),
    ('chr: o Continuar deixa de retomar a pergunta pendente', 'packages/core-ts/src/chr/chr.ts',
     "if (modo === MODO_POR_OMISSAO && passagem.retoma === true && evento.botao === BOTAO_CONTINUAR) {",
     "if (false) {", SAIDA),
    # KAM-343, decisao 6A (padrao P6 da E8): 10 e 131030 sao definitivos. KAM-353: a acção
    # deles e `corrigir`, e a mutacao devolve-os a `repetir`.
    ('outbound: o 10 volta a repetir-se', 'packages/core-ts/src/outbound/limites.ts',
     '  10: "corrigir",', '  10: "repetir",', SAIDA),
    ('outbound: o 131030 volta a repetir-se', 'packages/core-ts/src/outbound/limites.ts',
     '  131030: "corrigir",', '  131030: "repetir",', SAIDA),
    ('resposta: o codigo definitivo volta a adiar o reenvio', 'packages/core-ts/src/resposta/efeito.ts',
     '  return eFalha(resultado.motivo) && !eAmbiguo(resultado.codigo) && !eDefinitivo(resultado.codigo);',
     '  return eFalha(resultado.motivo) && !eAmbiguo(resultado.codigo);', SAIDA),
    ('resposta: a linha falhada com codigo definitivo volta a reenviar-se', 'packages/core-ts/src/resposta/efeito.ts',
     '(estado === "failed" && !ambiguo && !definitivo)', '(estado === "failed" && !ambiguo)', SAIDA),
    # KAM-343, decisao 6A: a pausa tem aviso proprio.
    ('consentimento: a pausa volta a mandar so o aviso de consentimento', 'packages/core-ts/src/consentimento/consentimento.ts',
     '                      ? preencher(TEXTO_DO_AVISO_DE_PAUSA, loja)\n',
     '                      ? textoMostrado\n', SAIDA),
    # KAM-343, decisao 6A: «resolvido» volta sempre a bot, tambem de pausada.
    ('modos: o resolvido volta a ser rejeitado em pausada', 'packages/core-ts/src/modos/transicoes.ts',
     '      condicao: "pausa_sem_parar",\n      fonte: "fundador 2026-12-14",',
     '      condicao: "pausa_sem_parar",\n      fonte: "fundador 2026-12-14",\n      ...{ para: null, rejeitada: true },', "tests_modos"),
    # KAM-343, decisao 10 (proposta): a pausa do PARAR nao sai com o resolvido.
    ('modos: o resolvido tira da pausa quem disse PARAR', 'packages/core-ts/src/modos/transicoes.ts',
     '  if (celula.condicao === "pausa_sem_parar" && estado.pausaSemParar !== true) {',
     '  if (false) {', "tests_modos"),
    ('modos: a pausa sem PARAR esquece a passagem e conta qualquer revogacao', MO_SQL,
     "              AND e.registado_em >= COALESCE((\n                    SELECT max(h.opened_at) FROM platform.handoffs h\n",
     "              AND e.registado_em >= COALESCE((\n                    SELECT min(h.opened_at) FROM platform.handoffs h\n", "tests_modos"),
    # KAM-459: o cliente que volta ao assistente fecha a passagem degradada, e so a dele.
    ('modos: o cliente volta ao assistente e a passagem degradada fica por fechar', MO_MODULO,
     '(gatilho === "cliente_escreveu" || gatilho === "cliente_reactivou")',
     '(gatilho === "cliente_reactivou")', "tests_modos"),
    ('modos: voltar ao assistente cancela as degradadas de outra conversa', MO_SQL,
     "     AND conversation_id = $2\n     AND status = 'degraded'\n   RETURNING handoff_id\n",
     "     AND $2::uuid IS NOT NULL\n     AND status = 'degraded'\n   RETURNING handoff_id\n", "tests_modos"),
    ('modos: uma passagem ja cancelada volta a reabrir-se', MO_SQL,
     "     AND h.handoff_id = $3\n     AND h.status = 'degraded'\n",
     "     AND h.handoff_id = $3\n", "tests_modos"),
    ('modos: a passagem degradada antiga volta a abrir-se ao lado da nova', MO_SQL,
     "     AND h.status = 'degraded'\n     AND NOT ${PASSAGEM_SUBSTITUIDA}\n",
     "     AND h.status = 'degraded'\n", "tests_modos"),
    # KAM-466: o modo que se perdeu num limite so se repoe enquanto a passagem for a da conversa.
    ('esperas: o modo repoe-se por uma passagem substituida', MO_SQL,
     "     AND h.status = 'waiting'\n     AND NOT ${PASSAGEM_SUBSTITUIDA}\n",
     "     AND h.status = 'waiting'\n", "tests_modos"),
    ('esperas: o modo repoe-se por uma passagem ja fechada', MO_SQL,
     "     AND h.status = 'waiting'\n     AND NOT ${PASSAGEM_SUBSTITUIDA}\n",
     "     AND NOT ${PASSAGEM_SUBSTITUIDA}\n", "tests_modos"),
    ('esperas: o modo repoe-se fora do assistente', MO_MODULO,
     'alvo.passagemAEspera !== undefined && lido.mode !== "bot"', 'false', "tests_modos"),
    ('esperas: a maquina dos modos perde o prazo da conversa', MO_MODULO,
     'trancarConversa(cliente, tenantId, contactId, this.#esperaPelaConversaMs)',
     'trancarConversa(cliente, tenantId, contactId)', "tests_modos"),
    ('modos: a pausa do turno repetido volta a prender o cliente', MO_SQL,
     "(h.status IN ('degraded', 'cancelled') OR", "(h.status = 'degraded' OR", "tests_modos"),
    # KAM-343, decisao 6A: o humano sem passagem tem prazo.
    ('modos: o humano sem passagem conta as conversas com passagem', MO_SQL,
     "            WHERE h.tenant_id = c.tenant_id AND h.conversation_id = c.id\n         )\n   ORDER BY c.last_inbound_at",
     "            WHERE false\n         )\n   ORDER BY c.last_inbound_at", "tests_modos"),
    ('modos: o humano sem passagem esquece o prazo do cliente', MO_SQL,
     "     AND c.last_human_activity_at IS NULL\n     AND c.last_inbound_at < $2\n",
     "     AND c.last_human_activity_at IS NULL\n", "tests_modos"),
    # KAM-353, D1: o prazo da pausa deixa de fora o PARAR (decisao 10) e o colega a espera.
    ('modos: o prazo da pausa reactiva quem tem colega a espera', MO_SQL,
     "h.conversation_id = c.id AND h.status = 'waiting'",
     "h.conversation_id = c.id AND false", "tests_modos"),
    ('modos: o prazo da pausa reactiva a pausa do PARAR', MO_SQL,
     "              AND NOT e.accepted\n              AND e.registado_em >= COALESCE((\n                    SELECT max(h.opened_at) FROM platform.handoffs AS h\n                     WHERE h.tenant_id = c.tenant_id AND h.conversation_id = c.id\n                  ), '-infinity'::timestamptz)\n         )\n  RETURNING",
     "              AND false\n         )\n  RETURNING", "tests_modos"),
    ('modos: o humano sem passagem conta as que tiveram actividade', MO_SQL,
     "     AND c.mode = 'humano'\n     AND c.last_human_activity_at IS NULL\n",
     "     AND c.mode = 'humano'\n", "tests_modos"),
    # KAM-343, decisao 4A: «cancelar» e do carrinho, nao e opt-out.
    ('consentimento: o cancelar volta a ser PARAR', CS_PARAR,
     'export const PALAVRAS_DE_PARAR = ["parar", "stop"] as const;',
     'export const PALAVRAS_DE_PARAR = ["parar", "stop", "cancelar"] as const;', SAIDA),
    ('consentimento: o texto livre passa a autorizar o agente', CS_DECISAO,
     '  texto: {\n    ausente: "enviar_aviso",\n    desactualizado: "enviar_aviso",\n    valido: "seguir",\n  },',
     '  texto: {\n    ausente: "seguir",\n    desactualizado: "seguir",\n    valido: "seguir",\n  },',
     SAIDA),
    ('consentimento: uma versao desactualizada passa a valer', CS_DECISAO,
     '  return linha.text_version === versaoVigente ? "valido" : "desactualizado";',
     '  return "valido";', SAIDA),
    ('consentimento: uma recusa passa a contar como consentimento', CS_DECISAO,
     '  if (linha === null || !linha.accepted) return "ausente";',
     '  if (linha === null) return "ausente";', SAIDA),
    ('consentimento: o `enviar_politica` passa a autorizar o agente', CS_DECISAO,
     '  return accao === "seguir" || accao === "registar_e_seguir";',
     '  return accao !== "enviar_aviso";', SAIDA),
    ('consentimento: o aviso passa a repetir-se para sempre', CS_DECISAO,
     "  if (accao === \"enviar_aviso\" && tecto >= AVISOS_ANTES_DO_HUMANO) {",
     "  if (false) {", SAIDA),
    ('consentimento: o PARAR deixa de ser lido antes do texto livre', CS_DECISAO,
     '    return eParar(entrada.texto) ? "parar" : "texto";',
     '    return "texto";', SAIDA),
    ('consentimento: um botao desconhecido passa a ser o continuar', CS_DECISAO,
     '      ? (entrada.id as Linha)\n      : "outro";',
     '      ? (entrada.id as Linha)\n      : "continuar";', SAIDA),
    ('consentimento: o tecto de avisos passa de dois a dez', CS_CONTRATO,
     "export const AVISOS_ANTES_DO_HUMANO = 2;",
     "export const AVISOS_ANTES_DO_HUMANO = 10;", SAIDA),
    ('consentimento: o separador da prova desaparece', CS_PROVA,
     'export const SEPARADOR = "\\u0000";',
     'export const SEPARADOR = "";', SAIDA),
    ('consentimento: a prova deixa de cobrir a hora', CS_PROVA,
     "    [campos.textoMostrado, campos.contactId, campos.wamid, campos.hora].join(",
     "    [campos.textoMostrado, campos.contactId, campos.wamid].join(", SAIDA),
    ('consentimento: o texto do aviso sai com o marcador em claro', CS_PROVA,
     "  return texto.split(MARCADOR_DA_LOJA).join(nomeDaLoja);",
     "  return texto;", SAIDA),
    ('consentimento: o racio sem aviso passa a dizer que ninguem aceitou', CS_METRICAS,
     "    if (avisos === 0) return -1;",
     "    if (avisos === 0) return 0;", SAIDA),
    # **Esta e a mutacao de um defeito que eu proprio escrevi**, e o que a mata
    # e o ensaio contra a base: o `registar_e_seguir` nao envia mensagem, pelo
    # que uma condicao feita so com o `enviaMensagem` deixava a prova do
    # «Continuar» ser calculada sobre uma cadeia **vazia**.
    ('consentimento: o texto deixa de entrar na prova do continuar', CS_DECISAO,
     '    accao === "registar_e_seguir" ||\n    accao === "registar_revogacao" ||',
     '    accao === "registar_revogacao" ||', SAIDA),
    ('consentimento: a prova passa a escrever-se depois de autorizar', CS_MODULO,
     '    if (accao === "registar_e_seguir") {',
     "    if (false) {", SAIDA),
    ('consentimento: sem texto vigente passa a autorizar o agente', CS_MODULO,
     "    if (vigente === null) {",
     "    if (false && vigente === null) {", SAIDA),
    ('consentimento: a revogacao passa a escrever marketing aceite', CS_MODULO,
     "        FINALIDADE_DE_MARKETING,\n        vigente.version,\n        false,",
     "        FINALIDADE_DE_MARKETING,\n        vigente.version,\n        true,", SAIDA),
    ('consentimento: a contagem de avisos deixa de se ler', CS_MODULO,
     "    const precisaDaContagem =\n      (linha === \"texto\" || linha === \"outro\" || (emPausa && linha === \"continuar\")) &&\n      (estado !== \"valido\" || emPausa);",
     "    const precisaDaContagem = false;", SAIDA),
    # ------------------------------- KAM-018, revisao 0016 (modos da conversa)
    #
    # Duas da revisao, que correm na suite `tests` — e onde vive o
    # `test_privilegios.py`, que e quem ve um `GRANT` desaparecer ou crescer. As
    # restantes sao do codigo e correm na `tests_modos`.
    #
    # **A mutacao mais importante desta lista e a do `FOR UPDATE`**, e ela nao e
    # de logica: tira duas palavras de uma subconsulta. Sem elas, o par
    # «verificar o predicado, escrever» deixa de ser atomico ao nivel da linha e
    # a exclusao mutua passa a depender **so** do *advisory lock* — o que
    # continua a funcionar para quem passa pela maquina e deixa de funcionar
    # para quem corra a consulta sem o *lock*. Quem a mata e o ensaio das duas
    # transicoes concorrentes.
    #
    # **Duas foram escritas e descartadas.** A primeira apagava o
    # `pg_advisory_xact_lock` do `SQL_TRANCAR_CONVERSA`: a consulta deixa de
    # devolver coluna nenhuma, o `pg` levanta, e **todos** os testes rebentam —
    # uma mutacao que mata a suite inteira nao diz nada sobre o *lock*. A
    # segunda trocava `hashtextextended` por `hashtext`: o PostgreSQL recusa o
    # `pg_advisory_xact_lock(integer)` com um argumento so, pelo que a mutacao
    # nao corre.
    ('modos 0016: a app perde o UPDATE do mode', REV16,
     'COLUNAS_NOVAS = ("mode", "last_human_activity_at")',
     'COLUNAS_NOVAS = ("last_human_activity_at",)', "tests"),
    ('modos 0016: o downgrade revoga tambem a janela da 0009', REV16,
     "        f\"REVOKE UPDATE ({', '.join(COLUNAS_NOVAS)}) \"",
     "        f\"REVOKE UPDATE ({', '.join(COLUNAS_DA_APLICACAO)}) \"", "tests"),
    # ---------------------------------------------------------------- o SQL
    ('modos: a transicao deixa de ser atomica ao nivel da linha', MO_SQL,
     "       WHERE tenant_id = $1 AND id = $2\n         FOR UPDATE",
     "       WHERE tenant_id = $1 AND id = $2", "tests_modos"),
    ('modos: o UPDATE do modo perde o predicado da tabela', MO_SQL,
     "     AND antes.mode = ANY($4::text[])\n",
     "", "tests_modos"),
    ('modos: a actividade humana deixa de ser monotona no UPDATE', MO_SQL,
     "         last_human_activity_at = GREATEST(c.last_human_activity_at, $5)",
     "         last_human_activity_at = $5", "tests_modos"),
    # KAM-343: o relogio das 24 h e o mais recente dos dois, e a orfa conta dos 15 min.
    ('modos: uma actividade humana antiga volta a ganhar a uma passagem nova', MO_SQL,
     "     AND GREATEST(\n           c.last_human_activity_at,",
     "     AND COALESCE(\n           c.last_human_activity_at,", "tests_modos"),
    ('modos: a passagem orfa passa a contar das 24 h', MO_SQL,
     "c.mode = 'bot' AND h.opened_at < $3",
     "c.mode = 'bot' AND h.opened_at < $2", "tests_modos"),
    # KAM-343, achado 1 da revisao da fase 4a: a passagem de quem disse PARAR fecha ja, sem as
    # alternativas; e so a revogacao posterior a passagem.
    ('modos: a passagem de quem disse PARAR espera pelas 23 h', MO_SQL,
     "AND (h.opened_at < $2 OR p.parou))",
     "AND h.opened_at < $2)", "tests_modos"),
    ('modos: a passagem de quem disse PARAR leva as alternativas', MO_SQL,
     "(c.mode = 'bot' OR p.parou) AS orfa",
     "(c.mode = 'bot') AS orfa", "tests_modos"),
    ('modos: uma revogacao antiga fecha a passagem nova', MO_SQL,
     "                     AND e.registado_em >= h.opened_at\n",
     "", "tests_modos"),
    ('modos: a actividade humana deixa de ser monotona no registo', MO_SQL,
     "     SET last_human_activity_at = GREATEST(last_human_activity_at, $3)",
     "     SET last_human_activity_at = $3", "tests_modos"),
    ('modos: o lock deixa de separar o tenant do contacto', MO_SQL,
     "hashtextextended($1::text || ':' || $2::text, 0)",
     "hashtextextended($1::text || $2::text, 0)", "tests_modos"),
    ('modos: o job das 24 h deixa de olhar para o handoff', MO_SQL,
     "           c.last_human_activity_at,\n           (SELECT max(h.opened_at) FROM platform.handoffs AS h\n             WHERE h.tenant_id = c.tenant_id AND h.conversation_id = c.id)\n         ) < $2",
     "           c.last_human_activity_at,\n           NULL::timestamptz\n         ) < $2", "tests_modos"),
    ('modos: o job das 24 h conta do handoff mais antigo', MO_SQL,
     "(SELECT max(h.opened_at) FROM platform.handoffs AS h",
     "(SELECT min(h.opened_at) FROM platform.handoffs AS h", "tests_modos"),
    ('modos: o job das 24 h pausa qualquer modo', MO_SQL,
     "     AND c.mode = ANY($3::text[])\n     AND GREATEST(",
     "     AND GREATEST(", "tests_modos"),
    ('modos: a supressao passa a nascer em queued', MO_SQL,
     "  VALUES ($1, $2, $3, $4, $5, $6, $7, 'suppressed_by_human')",
     "  VALUES ($1, $2, $3, $4, $5, $6, $7, 'queued')", "tests_modos"),
    ('modos: a supressao repetida passa a reescrever a linha', MO_SQL,
     "      ON CONFLICT (tenant_id, idempotency_key) DO NOTHING",
     "      ON CONFLICT (tenant_id, idempotency_key) DO UPDATE\n            SET state = 'suppressed_by_human'", "tests_modos"),
    ('modos: a leitura do modo deixa de filtrar o tenant', MO_SQL,
     "  SELECT mode, last_human_activity_at\n    FROM platform.conversations\n   WHERE tenant_id = $1 AND id = $2",
     "  SELECT mode, last_human_activity_at\n    FROM platform.conversations\n   WHERE id = $2 AND $1 IS NOT NULL", "tests_modos"),
    # --------------------------------------------------- a tabela de transicoes
    # O `comando_bot` aparece como celula rejeitada em **dois** modos (`humano` e
    # `pausada`) com exactamente o mesmo texto, pelo que a ancora leva a linha
    # seguinte: e o `handoff_resolvido` que separa os dois sitios.
    ('modos: o comando /bot passa a funcionar em modo humano', MO_TRANSICOES,
     '    comando_bot: { para: null, rejeitada: true, fonte: "invariante" },\n'
     '    // Já está em atendimento humano. Pedir outra vez não é defeito.',
     '    comando_bot: { para: "bot", rejeitada: false, fonte: "invariante" },\n'
     '    // Já está em atendimento humano. Pedir outra vez não é defeito.',
     "tests_modos"),
    ('modos: o silencio do dono deixa de ser condicao', MO_TRANSICOES,
     '  if (celula.condicao === "silencio_do_dono" && !silencioExpirou(estado, agora)) {',
     "  if (false) {", "tests_modos"),
    ('modos: as origens do predicado passam a ser todos os modos', MO_TRANSICOES,
     "  return MODOS.filter((de) => TABELA[de][gatilho].para === para);",
     "  return [...MODOS].filter((de) => de !== para);", "tests_modos"),
    ('modos: o silencio sem actividade registada passa a nao expirar', MO_TRANSICOES,
     "  if (estado.ultimaActividadeHumana === null) return true;",
     "  if (estado.ultimaActividadeHumana === null) return false;", "tests_modos"),
    ('modos: o limite do silencio deixa de ser inclusivo', MO_TRANSICOES,
     "  return agora.getTime() - estado.ultimaActividadeHumana.getTime() >= (estado.silencioDoDonoMs ?? SILENCIO_DO_DONO_MS);",
     "  return agora.getTime() - estado.ultimaActividadeHumana.getTime() > (estado.silencioDoDonoMs ?? SILENCIO_DO_DONO_MS);",
     "tests_modos"),
    ('modos: qualquer pausa sai quando o cliente escreve', MO_TRANSICOES,
     '  if (celula.condicao === "pausa_por_degradacao" && estado.pausaPorDegradacao !== true) {',
     '  if (celula.condicao === "pausa_por_degradacao" && estado.pausaPorDegradacao === false) {',
     "tests_modos"),
    # KAM-333, decisao 2A e revisao adversarial: um valor por ler devolvia ao bot a
    # conversa de quem disse «PARAR», e em `bot` o gate le a finalidade `transacao`,
    # que o PARAR nao revoga: o AGR respondia a quem pediu para parar.
    ('modos: um gatilho rejeitado passa a ser sem efeito', MO_TRANSICOES,
     '  if (celula.rejeitada) return { tipo: "rejeitada" };',
     '  if (false) return { tipo: "rejeitada" };', "tests_modos"),
    # ----------------------------------------------------------- o vocabulario
    ('modos: o silencio do dono passa de 30 minutos a 30 segundos', MO_CONTRATO,
     "export const SILENCIO_DO_DONO_MS = 30 * 60 * 1_000;",
     "export const SILENCIO_DO_DONO_MS = 30 * 1_000;", "tests_modos"),
    ('modos: as 23 h sem humano passam a 23 minutos', MO_CONTRATO,
     "export const SEM_HUMANO_MS = 23 * 60 * 60 * 1_000;",
     "export const SEM_HUMANO_MS = 23 * 60 * 1_000;", "tests_modos"),
    # KAM-326: a tabela de colapso saiu com a v3, e o que esta mutacao mede
    # passou a ser o contrario -- o `dono` volta a sair como `humano`.
    ('modos: o modo `dono` volta a sair como `humano` no evento', MO_EVENTOS,
     '  return { thread_id: threadId, modo };',
     '  return { thread_id: threadId, modo: modo === "dono" ? "humano" : modo };',
     "tests_modos"),
    # **Tres mutacoes foram escritas, corridas e removidas, e as tres sobreviveram
    # pela mesma razao: o que elas apagam nao e alcancavel.**
    #
    # As duas primeiras tiravam guardas do `transicoes.ts` — o
    # `if (celula.para === estado.mode)` do `transitar` e o `de !== para` do
    # `origensDe` — e sobreviveram porque **nenhuma celula da tabela aponta para
    # o proprio modo**: o «nao acontece nada» escreve-se `para: null`. A resposta
    # nao foi inventar um teste para codigo morto: foi **apagar as duas guardas**
    # e afirmar o invariante em `tests/modos.transicoes.test.ts` («nenhuma celula
    # aponta para o proprio modo»), que e o teste que impede uma celula assim de
    # entrar. Uma guarda inalcancavel da a ilusao de proteger e nao protege nada.
    #
    # A terceira apagava o `validarPayload` do `emitirModoMudado`. Sobreviveu
    # porque o `payloadDoModo` e tipado e nao consegue produzir um payload
    # invalido **hoje** — o que a validacao protege e uma divergencia futura
    # entre o que montamos e o que o contrato exige, e essa mede-se comparando as
    # duas listas (o teste «o payload que se monta e exactamente o que o contrato
    # exige, nos dois sentidos»). A chamada **fica**, porque e a regra do KAM-007
    # («validar depois e descobrir o defeito com o evento ja publicado») e custa
    # uma linha; a mutacao sai, porque mata-la exigia inventar um caminho que
    # nenhum codigo percorre, e inventa-lo era pior do que declarar o limite.
    # ------------------------------------------------------------------ a guarda
    ('modos: o PARAR durante o turno volta a suprimir como modo', MO_GUARDA,
     '          return suprimir(cliente, metricas, dependencias.log, pedido, "opt_out");',
     '          return suprimir(cliente, metricas, dependencias.log, pedido, "modo");',
     "tests_modos"),
    # KAM-333, decisao 3A: a resposta pendente que um PARAR descartou fica com o
    # motivo de um humano na conversa, e o painel nao distingue os dois.
    ('modos: a guarda deixa de olhar para o modo', MO_GUARDA,
     "    if (modo !== MODO_POR_OMISSAO) {",
     "    if (false) {", "tests_modos"),
    ('modos: a guarda deixa de olhar para a actividade humana', MO_GUARDA,
     "    if (instante !== null && instante.getTime() > pedido.turnoIniciadoEm.getTime()) {",
     "    if (false) {", "tests_modos"),
    ('modos: a guarda passa a deixar passar um envio sem turno', MO_GUARDA,
     "    if (pedido.turnoIniciadoEm === undefined) {",
     "    if (false) {", "tests_modos"),
    ('modos: a guarda passa a suprimir no mesmo instante do turno', MO_GUARDA,
     "instante.getTime() > pedido.turnoIniciadoEm.getTime()",
     "instante.getTime() >= pedido.turnoIniciadoEm.getTime()", "tests_modos"),
    ('modos: a guarda passa a ler antes de trancar', MO_GUARDA,
     "    await trancarConversa(cliente, pedido.tenantId, pedido.contactId, dependencias.esperaPelaConversaMs);\n    const lido = await cliente.query(SQL_CONVERSA_PARA_MODO, [",
     "    const lido = await cliente.query(SQL_CONVERSA_PARA_MODO, [", "tests_modos"),
    # **Esta e a mutacao de um fail-open de um caracter**, e a revisao
    # adversarial deste PR foi quem o apanhou: um `new Date("lixo")` da um `Date`
    # cujo `getTime()` e `NaN`, e **qualquer** comparacao com `NaN` e falsa — um
    # `last_human_activity_at` ilegivel deixava passar o envio em vez de o
    # suprimir. Quem a mata e «um instante ilegivel suprime».
    ('modos: um instante ilegivel passa a deixar passar o envio', MO_GUARDA,
     "  if (typeof valor === \"string\") {\n"
     "    const data = new Date(valor);\n"
     "    return Number.isNaN(data.getTime()) ? ILEGIVEL : data;\n"
     "  }\n"
     "  return ILEGIVEL;",
     "  if (typeof valor === \"string\") return new Date(valor);\n"
     "  return null;", "tests_modos"),
    ('modos: um template suprimido passa a registar-se como service', MO_GUARDA,
     '  if (pedido.corpo.tipo !== "template") return { kind: "service", templateName: null };\n  return { kind: "utility", templateName: pedido.corpo.nome };',
     '  return { kind: "service", templateName: null };', "tests_modos"),
    # ------------------------------------------------------------------ o evento
    ('modos: o evento passa a sair com a versao 1 do contrato, e nao a 3', MO_CONTRATO,
     "export const VERSAO_MODE_CHANGED = 3;",
     "export const VERSAO_MODE_CHANGED = 1;", "tests_modos"),
    # ------------------------------------------------------------------ a maquina
    ('modos: a maquina decide com a leitura de antes do lock', MO_MODULO,
     "      await this.#trancar(cliente, alvo.tenantId, contactId);",
     "      void contactId;", "tests_modos"),
    # **Duas mutacoes de dois achados da revisao adversarial deste PR**, e as
    # duas sao de uma linha fora do lugar.
    #
    # A primeira poe o gatilho de volta no `outcome`. Um dos oito —
    # `sem_humano_24h` — nao cabe na gramatica do campo (um segmento e letras com
    # ate tres digitos **no fim**, ou um numero, e `24h` nao e nenhum dos dois),
    # pelo que em modo estrito, que e o do CI, o `Logger` **levanta** — e uma
    # transicao rejeitada, que e um resultado normal, passava a excepcao nao
    # tratada no caminho de um *webhook*. Quem a mata e «um gatilho rejeitado em
    # modo ESTRITO nao levanta».
    #
    # A segunda devolve a contagem para antes da emissao. As duas escritas vivem
    # na mesma transaccao: com a emissao a levantar, o `UPDATE` e desfeito e um
    # contador em memoria **nao** e desfeito com ele. Quem a mata e «se a emissao
    # levantar, `conv_mode_transitions_total` nao sobe».
    ('modos: o gatilho volta ao outcome do registo', MO_MODULO,
     '      this.#log?.warn({ outcome: "modo_rejeitado", tenant_id: tenantId });',
     "      this.#log?.warn({ outcome: `modo_rejeitado_${gatilho}`, tenant_id: tenantId });",
     "tests_modos"),
    ('modos: a transicao conta-se antes de a emissao suceder', MO_MODULO,
     "    const eventoId = await this.#emitirSeHouverPorta(\n"
     "      cliente,\n"
     "      tenantId,\n"
     "      conversationId,\n"
     "      contactId,\n"
     "      modoDepois,\n"
     "    );",
     "    this.#metricas.contar(METRICA_TRANSICOES, gatilho);\n"
     "    const eventoId = await this.#emitirSeHouverPorta(\n"
     "      cliente,\n"
     "      tenantId,\n"
     "      conversationId,\n"
     "      contactId,\n"
     "      modoDepois,\n"
     "    );",
     "tests_modos"),
    ('modos: a porta do ConsentGate deixa subir a conversa que nao existe', MO_MODULO,
     "        if (!(erro instanceof ConversaDesconhecidaError)) throw erro;",
     "        throw erro;", "tests_modos"),
    ('modos: uma corrida perdida passa a contar como transicao', MO_MODULO,
     "    const linha = escrito.rows[0];\n    if (linha === undefined) {",
     "    const linha = escrito.rows[0];\n    if (false) {", "tests_modos"),
    ('modos: o handoff pedido passa a contar como actividade humana', MO_MODULO,
     '  "echo_do_dono",\n  "comando_bot",\n  "handoff_resolvido",\n];',
     '  "echo_do_dono",\n  "comando_bot",\n  "handoff_resolvido",\n  "handoff_pedido",\n];',
     "tests_modos"),
    ('modos: o echo deixa de contar como actividade humana', MO_MODULO,
     '  "echo_do_dono",\n  "comando_bot",\n  "handoff_resolvido",\n];',
     '  "comando_bot",\n  "handoff_resolvido",\n];', "tests_modos"),
    ('modos: um gatilho rejeitado passa a escrever actividade humana', MO_MODULO,
     "      return this.#semMudanca(resposta, estado.mode);\n    }\n\n    if (resposta.tipo === \"sem_efeito\") {",
     "      return this.#aplicar(cliente, tenantId, conversationId, contactId, estado, \"echo_do_dono\");\n    }\n\n    if (resposta.tipo === \"sem_efeito\") {",
     "tests_modos"),
    # O ciclo sobre `resultado.rows` aparece **duas** vezes no modulo — no
    # `onOptOut` e no *job* das 24 h —, pelo que a ancora leva a linha anterior:
    # e a declaracao do acumulador que separa os dois.
    ('modos: o opt-out passa a tratar so a primeira conversa do contacto', MO_MODULO,
     "      const saida: ResultadoDaMudanca[] = [];\n"
     "      for (const linha of resultado.rows) {",
     "      const saida: ResultadoDaMudanca[] = [];\n"
     "      for (const linha of resultado.rows.slice(0, 1)) {", "tests_modos"),
    ('modos: a porta do ConsentGate troca os dois gatilhos', MO_MODULO,
     'const gatilho: Gatilho = modo === "humano" ? "handoff_pedido" : "opt_out";',
     'const gatilho: Gatilho = modo === "humano" ? "opt_out" : "handoff_pedido";',
     "tests_modos"),
    ('modos: o job das 24 h deixa de emitir evento', MO_MODULO,
     "        const eventoId = await this.#emitirSeHouverPorta(\n          cliente,\n          tenantId,\n          id,\n          contactId,\n          \"pausada\",\n        );",
     "        const eventoId: string | null = null;", "tests_modos"),
    ('modos: o limite das 24 h passa a ser o instante actual', MO_MODULO,
     "    const limite = new Date(this.#agora().getTime() - SEM_HUMANO_MS);",
     "    const limite = this.#agora();", "tests_modos"),
    # ------------------------------------------------------------- KAM-016
    #
    # Vinte e seis mutacoes, e cada uma tira uma afirmacao de um criterio. As
    # cinco primeiras sao da revisao e correm na suite que exercita a base; as
    # restantes sao de codigo e correm na `tests_outbound`.
    ('onboarding 0017: a unicidade do code desaparece', REV17,
     "            CONSTRAINT channel_onboarding_code_uq UNIQUE (tenant_id, code_hash),\n",
     "\n", "tests"),
    ('onboarding 0017: a unicidade do par (tenant, waba) desaparece', REV17,
     "            CONSTRAINT channel_onboarding_tenant_waba_uq UNIQUE (tenant_id, waba_id),\n",
     "\n", "tests"),
    ('onboarding 0017: a FK do canal deixa de levar o tenant', REV17,
     "                FOREIGN KEY (tenant_id, channel_id)\n                REFERENCES platform.tenant_channels (tenant_id, id),",
     "                FOREIGN KEY (channel_id)\n                REFERENCES platform.tenant_channels (id),",
     "tests"),
    ('onboarding 0017: a app ganha UPDATE na tentativa', REV17,
     '    op.execute("GRANT SELECT ON platform.channel_onboarding TO kamba_app")',
     '    op.execute("GRANT SELECT, UPDATE ON platform.channel_onboarding TO kamba_app")',
     "tests"),
    ('onboarding 0017: a tentativa nasce sem politica de tenant', REV17,
     '    rls.enable_tenant_rls("channel_onboarding")',
     '    pass  # rls.enable_tenant_rls("channel_onboarding")', "tests_isolamento"),
    # A idempotencia do criterio 2, do lado do SQL.
    ('onboarding: o ON CONFLICT passa a nomear uma chave so', ON_SQL,
     "  ON CONFLICT DO NOTHING\n    RETURNING id::text            AS id,",
     "  ON CONFLICT (tenant_id, waba_id) DO NOTHING\n    RETURNING id::text            AS id,",
     SAIDA),
    ('onboarding: a abertura passa a reescrever a tentativa que ja existia', ON_SQL,
     "  ON CONFLICT DO NOTHING\n    RETURNING id::text            AS id,",
     "  ON CONFLICT (tenant_id, waba_id) DO UPDATE SET fase = 'iniciado'\n    RETURNING id::text            AS id,",
     SAIDA),
    # A transicao do criterio 6: sem o compare-and-set, duas transicoes
    # concorrentes ganham as duas.
    ('onboarding: a transicao deixa de olhar para a fase de partida', ON_SQL,
     "     AND fase = $3\n     RETURNING fase, actualizado_at",
     "     RETURNING fase, actualizado_at", SAIDA),
    ('onboarding: a transicao deixa de filtrar o tenant', ON_SQL,
     "   WHERE id = $1::uuid\n     AND tenant_id = $2::uuid\n     AND fase = $3",
     "   WHERE id = $1::uuid\n     AND fase = $3", SAIDA),
    # O registo de recursos: um `SET` em vez do `||` perde o que outro passo
    # escreveu, e um recurso perdido da lista e um recurso orfao.
    ('onboarding: o registo de recurso passa a reescrever a lista', ON_SQL,
     "     SET recursos_criados = recursos_criados || $3::jsonb,",
     "     SET recursos_criados = $3::jsonb,", SAIDA),
    # A varredura dos 30 minutos.
    ('onboarding: o abandono passa a apanhar qualquer fase', ON_SQL,
     "   WHERE fase = 'iniciado'\n     AND actualizado_at < now()",
     "   WHERE actualizado_at < now()", SAIDA),
    ('onboarding: o abandono deixa de olhar para o prazo', ON_SQL,
     "     AND actualizado_at < now() - ($1::integer * interval '1 minute')",
     "     AND actualizado_at IS NOT NULL", SAIDA),
    # O contador do criterio 8.
    #
    # **Nao ha mutacao que lhe acrescente um filtro por tenant.** A que estava
    # aqui punha `AND tenant_id = tenant_id` e sobreviveu a noite de
    # 2026-10-26, por ser *tautologia*: `channel_onboarding.tenant_id` e
    # `NOT NULL` (0017), logo a condicao e verdadeira em todas as linhas e o
    # `count(*)` nao muda. O nome prometia um filtro; o texto nao o fazia. Um
    # filtro a serio precisaria de um `$2` que o chamador nao passa — rebentava
    # por aritmetica de marcadores, e nao por o limite deixar de atravessar
    # tenants. A propriedade esta provada por
    # `it("atravessa tenants, que e o que o limite da Meta mede")`.
    ('onboarding: a contagem passa a ignorar o abandonado', ON_SQL,
     "   WHERE criado_at > now() - ($1::integer * interval '1 day')",
     "   WHERE criado_at > now() - ($1::integer * interval '1 day')\n     AND fase <> 'abandonado'",
     SAIDA),
    # A compensacao: apagar um canal activo era apagar um canal a funcionar.
    ('onboarding: a compensacao passa a apagar canais activos', ON_SQL,
     "          AND estado = 'pendente'\n      RETURNING id::text AS id",
     "      RETURNING id::text AS id", SAIDA),
    # A instrucao que larga o canal: sem ela, a FK recusa o `DELETE`. **Esta
    # mutacao substituiu a que tirava o `channel_id = NULL` do
    # `SQL_LIMPAR_RECURSOS`**, que deixou de ser aplicavel quando a revisao
    # adversarial separou as duas instrucoes — e o `--aplicaveis` apanhou-a.
    ('onboarding: largar o canal deixa de largar o canal', ON_SQL,
     "     SET channel_id = NULL,\n         pin_ref = NULL,",
     "     SET pin_ref = NULL,", SAIDA),
    # A matriz do criterio 6.
    ('onboarding: a matriz ganha a aresta que o ativo nao tem', ON_CONTRATO,
     "  ativo: [],", '  ativo: ["iniciado"],', SAIDA),
    ('onboarding: o abandonado passa a sair de qualquer fase', ON_CONTRATO,
     '  es_concluido: ["subscrito", "falhado"],',
     '  es_concluido: ["subscrito", "falhado", "abandonado"],', SAIDA),
    ('onboarding: a aresta que o criterio 7 precisa desaparece', ON_CONTRATO,
     '  es_concluido: ["subscrito", "falhado"],',
     '  es_concluido: ["subscrito"],', SAIDA),
    ('onboarding: a transicao passa a aceitar uma fase para si mesma', ON_CONTRATO,
     "  return TRANSICOES[de].includes(para);",
     "  return de === para || TRANSICOES[de].includes(para);", SAIDA),
    # Os onze campos do criterio 5.
    ('onboarding: a subscricao perde o smb_message_echoes', ON_CONTRATO,
     '  "smb_message_echoes",\n  "history",', '  "history",', SAIDA),
    ('onboarding: a versao da Graph passa a cair para a omissao', ON_CONTRATO,
     "  if (!VERSAO.test(bruto)) throw new VersaoDaGraphInvalidaError(bruto);",
     "  if (!VERSAO.test(bruto)) return VERSAO_DA_GRAPH_POR_OMISSAO;", SAIDA),
    # A forma de v4 do criterio 1.
    ('onboarding: o sessionInfoVersion deixa de ser verificado', ON_MODULO,
     "  if (normalizada !== SESSION_INFO_VERSION) {",
     "  if (false) {", SAIDA),
    ('onboarding: a ausencia do featureType passa a ser coexistencia', ON_MODULO,
     '  if (featureType === undefined) {',
     '  if (false) {', SAIDA),
    # A ordem dos passos: o tecto antes de abrir, e a repeticao sem Meta.
    ('onboarding: o tecto passa a admitir o decimo primeiro cliente', ON_MODULO,
     "    if (janela >= LIMITE_DE_ONBOARDINGS) {",
     "    if (janela > LIMITE_DE_ONBOARDINGS) {", SAIDA),
    # **A mutacao da revisao adversarial**, e a mais importante das trinta e
    # oito: sem o ponto de salvaguarda, o `23505` aborta a transaccao e a
    # compensacao nao consegue revogar o *token* — o cofre nao e transaccional,
    # pelo que o `ROLLBACK` da rota apaga a linha do canal e **deixa o segredo
    # la**. Quem a mata e a assercao de que o cofre fica vazio depois do 409.
    # **As duas da cadeia de tres restricoes da base**, que foi o quarto achado
    # da revisao adversarial. A FK nao tem `ON DELETE CASCADE`: apagar o canal
    # com a linha a aponta-lo levanta `23503`, e largar o `channel_id` exige a
    # fase em `falhado` pelo `channel_onboarding_canal_ck`.
    ('onboarding: a compensacao passa a apagar o canal sem o largar', ON_MODULO,
     '      await this.#d.sql.query(SQL_SOLTAR_CANAL, [id, tenantId]);',
     '      // sem largar o canal', SAIDA),
    ('onboarding: a compensacao larga o canal sem transitar primeiro', ON_MODULO,
     '      await this.#transitarParaFalhado(id, tenantId, motivo);\n'
     '      await this.#d.sql.query(SQL_SOLTAR_CANAL, [id, tenantId]);',
     '      await this.#d.sql.query(SQL_SOLTAR_CANAL, [id, tenantId]);', SAIDA),
    ('onboarding: o conflito do numero passa a abortar a transaccao', ON_MODULO,
     "    await this.#d.sql.query(SQL_PONTO_DE_SALVAGUARDA);",
     "    // sem ponto de salvaguarda", SAIDA),
    # A ordem da compensacao: a fase vai a `falhado` **antes** de o
    # `channel_id` ir a `NULL`, porque o `channel_onboarding_canal_ck` o recusa
    # nas seis fases do meio. A mutacao troca as duas, e quem a mata e o teste
    # que afirma a ordem no registo de chamadas.
    # A ordem do fim da compensacao: a fase vai a `falhado` antes de a lista se
    # esvaziar. A mutacao tira a transicao final, e a tentativa fica com a
    # lista vazia e a fase do passo onde falhou — um estado que diz que nao
    # ha nada pendurado e que a saga ainda esta a correr.
    ('onboarding: a compensacao deixa de transitar no fim', ON_MODULO,
     '    await this.#transitarParaFalhado(id, tenantId, motivo);\n'
     '    await this.#d.sql.query(SQL_LIMPAR_RECURSOS, [id, tenantId]);\n  }',
     '    await this.#d.sql.query(SQL_LIMPAR_RECURSOS, [id, tenantId]);\n  }', SAIDA),
    ('onboarding: o 409 passa a ser qualquer violacao de unicidade', ON_MODULO,
     "        restricaoDoErro(erro) === RESTRICAO_DO_NUMERO\n      ) {",
     "        true\n      ) {", SAIDA),
    # A igualdade de conjuntos do criterio 5.
    ('onboarding: a confirmacao passa a aceitar campos em falta', ON_GRAPH,
     "    falta: pedidos.filter((c) => !temObtido.has(c)),",
     "    falta: [],", SAIDA),
    ('onboarding: a confirmacao passa a comparar so o tamanho', ON_MODULO,
     "    if (falta.length > 0 || aMais.length > 0) {",
     "    if (obtidos.length !== CAMPOS_DE_WEBHOOK.length) {", SAIDA),
    # A cifra do criterio 3.
    ('onboarding: a DEK deixa de levar o tenant', ON_CIFRA,
     '  const info = Buffer.from(`${DOMINIO_DA_DEK}\\0${tenant}`, "utf8");',
     '  const info = Buffer.from(DOMINIO_DA_DEK, "utf8");', SAIDA),
    ('onboarding: o contexto autenticado deixa de levar o tenant', ON_CIFRA,
     '  return Buffer.from(`${DOMINIO_DA_CIFRA}\\0${exigirTenant(tenantId)}\\0${kid}`, "utf8");',
     '  return Buffer.from(`${DOMINIO_DA_CIFRA}\\0${kid}`, "utf8");', SAIDA),
    ('onboarding: o kid sai do criptograma', ON_CIFRA,
     "    Buffer.from([VERSAO_DO_FORMATO, octetosDoKid.byteLength]),\n    octetosDoKid,",
     "    Buffer.from([VERSAO_DO_FORMATO, 0]),", SAIDA),
    ('onboarding: a KEK deixa de ter o tamanho conferido', ON_CIFRA,
     "  if (octetos.byteLength !== OCTETOS_DE_CHAVE) {",
     "  if (false) {", SAIDA),
    ('onboarding: o IV passa a ser fixo', ON_CIFRA,
     "  const iv = randomBytes(OCTETOS_DE_IV);",
     "  const iv = Buffer.alloc(OCTETOS_DE_IV);", SAIDA),
    # A porta de escrita no cofre.
    ('onboarding: o sufixo da referencia passa a ser previsivel', ON_ESCRITA,
     '  const sufixo = randomBytes(OCTETOS_DO_SUFIXO).toString("hex");',
     '  const sufixo = "0".repeat(OCTETOS_DO_SUFIXO * 2);', SAIDA),
    ('onboarding: a familia deixa de ter a forma conferida', ON_ESCRITA,
     "  if (typeof familia !== \"string\" || !FAMILIA.test(familia)) {",
     "  if (false) {", SAIDA),
    # As metricas.
    ('onboarding: o gauge da janela passa a dizer zero antes de medir', ON_METRICAS,
     "    return this.#valores.get(chave) ?? -1;",
     "    return this.#valores.get(chave) ?? 0;", SAIDA),
    ('onboarding: a etiqueta deixa de ser conferida', ON_METRICAS,
     "    if (!definicao.valores.includes(etiqueta)) {",
     "    if (false) {", SAIDA),
    # ------------------------------- KAM-017, revisao 0018 (coexistencia)
    #
    # Quatro da revisao, que correm na suite `tests` — e onde vive o
    # `test_coexistencia_schema.py`. As restantes sao de codigo e correm na
    # `tests_outbound`, pela razao que o `FICHEIROS` dela escreve.
    ('coexistencia 0018: a unicidade por canal desaparece', REV18,
     "            CONSTRAINT channel_coexistence_canal_uq UNIQUE (tenant_id, channel_id),\n",
     "\n", "tests"),
    ('coexistencia 0018: o desligamento passa a implicacao', REV18,
     "CHECK ((motivo_desligamento IS NULL) = (desligado_em IS NULL))",
     "CHECK (motivo_desligamento IS NULL OR desligado_em IS NOT NULL)", "tests"),
    ('coexistencia 0018: o prazo passa a poder nascer vencido', REV18,
     "                CHECK (prazo_em > iniciado_em),",
     "                CHECK (prazo_em IS NOT NULL),", "tests"),
    # Da revisao adversarial, e sao tres onde era uma. O `GRANT` do `kamba_app`
    # passou a ser **por coluna** (sem isso o teste de matriz era vacuo, porque
    # um `UPDATE` de tabela curto-circuita o `or` que ele avalia), e o
    # `kamba_batch` ganhou o `UPDATE` sem o qual as tres varreduras respondiam
    # `42501`.
    ('coexistencia 0018: o kamba_app ganha DELETE', REV18,
     '"GRANT SELECT, INSERT ON platform.channel_coexistence TO kamba_app"',
     '"GRANT SELECT, INSERT, DELETE ON platform.channel_coexistence TO kamba_app"',
     "tests"),
    ('coexistencia 0018: o kamba_app passa a poder mover a coexistencia de canal', REV18,
     '    "estado, passos_feitos, iniciado_em, prazo_em, alertado_em,\\n"',
     '    "channel_id, estado, passos_feitos, iniciado_em, prazo_em, alertado_em,\\n"',
     "tests"),
    ('coexistencia 0018: o kamba_batch perde o UPDATE das varreduras', REV18,
     '"GRANT SELECT, UPDATE, DELETE ON platform.channel_coexistence TO kamba_batch"',
     '"GRANT SELECT, DELETE ON platform.channel_coexistence TO kamba_batch"',
     "tests"),

    # O passo que corre uma vez (criterio 3).
    ('coexistencia: o passo deixa de filtrar por ja ter corrido', CX_SQL,
     "     AND NOT ($3::text = ANY (passos_feitos))",
     "     AND TRUE", SAIDA),
    ('coexistencia: o passo passa a aceitar uma sincronizacao falhada', CX_SQL,
     "     AND estado = 'a_sincronizar'\n     AND desligado_em IS NULL\n     AND prazo_em > $6",
     "     AND desligado_em IS NULL\n     AND prazo_em > $6", SAIDA),
    # Da revisao adversarial: o prazo passou a estar **na instrucao** e nao so
    # na varredura, e esta mutacao e a que o prende. Sem ela, um `history`
    # reentregue as 30 h fechava a sincronizacao depois do prazo enquanto
    # ninguem chamasse o `varrerPrazos` — e nao ha agendador.
    ('coexistencia: o prazo deixa de morder na marcacao do passo', CX_SQL,
     "     AND desligado_em IS NULL\n     AND prazo_em > $6\n",
     "     AND desligado_em IS NULL\n     AND $6::timestamptz IS NOT NULL\n", SAIDA),
    ('coexistencia: o prazo deixa de morder ao concluir', CX_SQL,
     "     AND desligado_em IS NULL\n     AND prazo_em > $3\n",
     "     AND desligado_em IS NULL\n", SAIDA),
    ('coexistencia: concluir deixa de exigir os dois passos', CX_SQL,
     "     AND passos_feitos @> ARRAY['contactos','historico']::text[]",
     "     AND TRUE", SAIDA),

    # O alerta e o prazo (criterio 3).
    ('coexistencia: o alerta das 12 h deixa de ser idempotente', CX_SQL,
     "     AND alertado_em IS NULL\n     AND iniciado_em <= $1",
     "     AND iniciado_em <= $1", SAIDA),
    ('coexistencia: o prazo passa a ler o arranque e nao a coluna', CX_SQL,
     "     AND prazo_em <= $1\n  RETURNING",
     "     AND iniciado_em <= $1\n  RETURNING", SAIDA),
    ('coexistencia: o prazo das 24 h passa a 12 h', CX_CONTRATO,
     "export const PRAZO_DE_SINCRONIZACAO_MS = 24 * 60 * 60 * 1_000;",
     "export const PRAZO_DE_SINCRONIZACAO_MS = 12 * 60 * 60 * 1_000;", SAIDA),
    ('coexistencia: o alerta das 12 h passa a 24 h', CX_CONTRATO,
     "export const ALERTA_DE_SINCRONIZACAO_MS = 12 * 60 * 60 * 1_000;",
     "export const ALERTA_DE_SINCRONIZACAO_MS = 24 * 60 * 60 * 1_000;", SAIDA),

    # O 2593109 (criterio 4).
    ('coexistencia: o 2593109 passa a ser tratado como falha', CX_MODULO,
     "    if (lote.erros.includes(CODIGO_SEM_HISTORICO)) {",
     "    if (false) {", SAIDA),
    ('coexistencia: o codigo sem historico muda de numero', CX_CONTRATO,
     "export const CODIGO_SEM_HISTORICO = 2_593_109;",
     "export const CODIGO_SEM_HISTORICO = 2_593_110;", SAIDA),
    ('coexistencia: o sem historico passa a fechar como sincronizado', CX_SQL,
     "     SET estado          = 'sincronizado_sem_historico',",
     "     SET estado          = 'sincronizado',", SAIDA),

    # Os seis motivos (criterio 5).
    ('coexistencia: a traducao do motivo passa a toLowerCase', CX_CONTRATO,
     "  return CANONICO_DA_META[bruto] ?? null;",
     "  return bruto.toLowerCase() as MotivoDeDesligamento;", SAIDA),
    ('coexistencia: o desligamento deixa de ser idempotente', CX_SQL,
     "     AND channel_id = $2\n     AND desligado_em IS NULL\n  RETURNING id::text AS id",
     "     AND channel_id = $2\n  RETURNING id::text AS id", SAIDA),
    ('coexistencia: um canal desligado volta a poder desligar-se', CX_SQL,
     "     AND estado IN ('pendente', 'ativo', 'restrito')",
     "     AND estado IS NOT NULL", SAIDA),

    # O aviso dos 10 dias (criterio 6).
    ('coexistencia: o aviso deixa de ser idempotente', CX_SQL,
     "     AND avisado_em IS NULL\n     AND COALESCE(ultimo_echo_em, iniciado_em) <= $1",
     "     AND COALESCE(ultimo_echo_em, iniciado_em) <= $1", SAIDA),
    ('coexistencia: o canal que nunca teve echo deixa de ser avisado', CX_SQL,
     "     AND COALESCE(ultimo_echo_em, iniciado_em) <= $1",
     "     AND ultimo_echo_em <= $1", SAIDA),
    ('coexistencia: o echo do dono deixa de reabrir a janela do aviso', CX_SQL,
     "         avisado_em     = NULL,\n         actualizado_at = now()\n   WHERE tenant_id = $1 AND channel_id = $2",
     "         actualizado_at = now()\n   WHERE tenant_id = $1 AND channel_id = $2", SAIDA),
    ('coexistencia: o aviso passa a apanhar canais a sincronizar', CX_SQL,
     "   WHERE estado IN ('sincronizado', 'sincronizado_sem_historico')",
     "   WHERE estado IS NOT NULL", SAIDA),
    ('coexistencia: os 10 dias passam a 14', CX_CONTRATO,
     "export const INACTIVIDADE_DO_DONO_MS = 10 * 24 * 60 * 60 * 1_000;",
     "export const INACTIVIDADE_DO_DONO_MS = 14 * 24 * 60 * 60 * 1_000;", SAIDA),

    # O echo (criterio 7).
    ('coexistencia: o echo nosso passa a contar como actividade humana', CX_MODULO,
     "    if (rows.length > 0) {",
     "    if (false) {", SAIDA),
    ('coexistencia: o GREATEST do relogio do echo desaparece', CX_SQL,
     "     SET ultimo_echo_em = GREATEST(COALESCE(ultimo_echo_em, $3), $3),",
     "     SET ultimo_echo_em = $3,", SAIDA),
    ('coexistencia: o echo sem destinatario passa a resolver contacto', CX_MODULO,
     "    if (echo.destinatario.bsuid === null && echo.destinatario.telefone === null) {",
     "    if (false) {", SAIDA),
    ('coexistencia: o destinatario de um echo deixa de ser lido', CX_EXPLOSAO,
     "            telefone: texto(dentro[CAMPO_DO_DESTINATARIO], ID_META_MAXIMO),",
     "            telefone: null,", SAIDA),

    # O modo do canal (criterio 8).
    ('coexistencia: o debito da coexistencia passa a 80 mps', SAIDA_LIMITES,
     "export const MPS_POR_MODO: Readonly<Record<string, number>> = {\n  coexistencia: 15,",
     "export const MPS_POR_MODO: Readonly<Record<string, number>> = {\n  coexistencia: 80,",
     SAIDA),
    ('coexistencia: o modo desconhecido passa a levantar em vez de degradar', SAIDA_LIMITES,
     "  if (typeof modo !== \"string\") return MPS_POR_CANAL;\n  return MPS_POR_MODO[modo] ?? MPS_POR_CANAL;",
     "  if (typeof modo !== \"string\") return MPS_POR_CANAL;\n  return MPS_POR_MODO[modo] ?? 0;",
     SAIDA),

    # A reconexao (criterio 9).
    ('coexistencia: a reconexao deixa de limpar os passos', CX_SQL,
     "         passos_feitos       = '{}'::text[],",
     "         passos_feitos       = channel_coexistence.passos_feitos,", SAIDA),
    ('coexistencia: a reconexao deixa de limpar o desligamento', CX_SQL,
     "         motivo_desligamento = NULL,\n         desligado_em        = NULL,",
     "         alertado_em         = NULL,", SAIDA),

    # Da revisao adversarial: a ordem do desligamento, a guarda de modo, a
    # guarda do evento e o echo que nao fica mudo.
    ('coexistencia: o desligamento volta a registar antes de transitar', CX_MODULO,
     "    const { rows } = await cliente.query<{ phone_number_id?: unknown }>(\n"
     "      SQL_DESLIGAR_CANAL,\n      [tenantId, canal.channelId, agora],\n    );",
     "    const { rows } = await cliente.query<{ phone_number_id?: unknown }>(\n"
     "      SQL_DESLIGAR_CANAL,\n      [tenantId, canal.channelId, new Date(0)],\n    );",
     SAIDA),
    ('coexistencia: o aviso de desalinhamento volta a disparar em cloud_only', CX_MODULO,
     '    if (registo.rows.length === 0 && canal.channelMode === "coexistencia") {',
     "    if (registo.rows.length === 0) {", SAIDA),
    ('coexistencia: o evento do account_update deixa de ser conferido', CX_MODULO,
     "    if (bruto.evento !== EVENTO_PARTNER_REMOVED) {",
     "    if (false) {", SAIDA),
    ('coexistencia: o echo sem linha de coexistencia volta a ficar mudo', CX_MODULO,
     "    if (relogio.rows.length === 0) {",
     "    if (false) {", SAIDA),

    # As metricas.
    ('coexistencia: a etiqueta deixa de ser conferida', CX_METRICAS,
     "      if (permitidos === undefined || !permitidos.includes(sufixo)) {",
     "      if (false) {", SAIDA),
    ('coexistencia: uma duracao negativa passa a entrar no histograma', CX_METRICAS,
     "    if (!Number.isFinite(segundos) || segundos < 0) {",
     "    if (false) {", SAIDA),

    # ------------------------------ KAM-483, o SMS ao dono
    ('sms ao dono: sai com a janela aberta', AV_SMS,
     '  if (s.janelaAberta) return "janela_aberta";\n', "", AVISOS),
    ('sms ao dono: repete os mesmos avisos', AV_SMS,
     's.maisNovo.getTime() <= s.ultimoSaido.getTime() - FOLGA_MS) return "ja_avisado"', 'false) return "ja_avisado"', AVISOS),
    ('sms ao dono: um pedido dentro da folga conta', AV_SMS,
     "criado_at <= $2::timestamptz - make_interval(secs => $3::int)",
     "criado_at <= $2::timestamptz + make_interval(secs => $3::int)", AVISOS),
    ('sms ao dono: vai para um numero por provar', AV_SMS,
     "AND c.verificado_at IS NOT NULL AND c.invalido_at IS NULL", "AND c.invalido_at IS NULL", AVISOS),
    ('sms ao dono: um envio incerto volta a sair', AV_SMS,
     "FILTER (WHERE n.estado <> 'falhado' AND n.gatilho", "FILTER (WHERE n.estado = 'entregue' AND n.gatilho", AVISOS),
    ('sms ao dono: um numero recusado continua a gastar', AV_SMS,
     "if (recusado) await bd.query(SQL_RECUSADO", "if (false) await bd.query(SQL_RECUSADO", AVISOS),
    ('sms ao dono: uma loja que falha para as outras', AV_SMS,
     '      desfecho = "falhou";', '      break;', AVISOS),
    ('sms ao dono: trocar o numero herda a prova', AV_CONTACTO_SMS,
     "endereco_enc = EXCLUDED.endereco_enc, verificado_at = NULL,", "endereco_enc = EXCLUDED.endereco_enc,", AVISOS),
    ('sms ao dono: um codigo que nao sai apaga o numero provado', AV_CONTACTO_SMS,
     "     SET endereco_enc = $3, verificado_at = $4,", "     SET endereco_enc = $3, verificado_at = NULL,", AVISOS),
    ('sms ao dono: a recusa do numero antigo condena o novo', AV_SMS,
     "canal = 'sms' AND endereco_enc = $2`", "canal = 'sms' AND $2::bytea IS NOT NULL`", AVISOS),
    ('sms ao dono: conta o que o dono ja confirmou', AV_SMS,
     "p.order_id = h.order_id AND k.papel = 'dono'", "p.order_id = h.order_id AND k.papel = 'ninguem'", AVISOS),
    ('sms ao dono: pede o que espera pela segunda pessoa', AV_SMS,
     "m.decisao = 'exige_segunda' AND m.valor_bate", "false", AVISOS),
    ('sms ao dono: uma declaracao nova nao avisa', AV_SMS,
     "coalesce(d.criado_at, a.criado_at)", "a.criado_at", AVISOS),
    ('sms ao dono: o que o fornecedor recusou gasta o tecto', AV_SMS,
     "FILTER (WHERE n.estado <> 'falhado' AND n.criado_at >", "FILTER (WHERE n.criado_at >", AVISOS),
    ('sms ao dono: a loja restrita fica sem SMS', AV_SMS,
     "t.estado IN ('ativo', 'restrito')", "t.estado = 'ativo'", AVISOS),
    ('sms ao dono: retirar deixa o numero gravado', AV_CONTACTO_SMS,
     "     SET endereco_enc = NULL, verificado_at = NULL,", "     SET verificado_at = NULL,", AVISOS),

    # ------------------------------ KAM-115, revisao 0019 (aviso ao dono)
    #
    # Seis da revisao, e correm na suite `tests` — e onde vive o
    # `test_avisos_schema.py`. As de codigo correm na `tests_avisos`, que e a
    # propria do ticket e leva as duas baterias.
    ('aviso 0019: a idempotencia perde o lembrete da unicidade', REV19,
     "                UNIQUE (tenant_id, chave, lembrete, canal),",
     "                UNIQUE (tenant_id, chave, canal),", "tests"),
    ('aviso 0019: a idempotencia perde o canal da unicidade', REV19,
     "                UNIQUE (tenant_id, chave, lembrete, canal),",
     "                UNIQUE (tenant_id, chave, lembrete),", "tests"),
    ('aviso 0019: o tecto dos lembretes desaparece', REV19,
     "                CHECK (lembrete BETWEEN 0 AND {LEMBRETE_MAXIMO}),",
     "                CHECK (lembrete >= 0),", "tests"),
    ('aviso 0019: a entrega passa a implicacao', REV19,
     "                CHECK ((estado = 'entregue') = (entregue_at IS NOT NULL)),",
     "                CHECK (estado <> 'entregue' OR entregue_at IS NOT NULL),", "tests"),
    ('aviso 0019: o episodio passa a poder ser vazio', REV19,
     "                CHECK (length(episodio) > 0),",
     "                CHECK (episodio IS NOT NULL),", "tests"),
    # O dominio da invalidez tem **dois** valores e nao quatro: um fornecedor em
    # baixo nao diz nada sobre o endereco, e marcar o contacto por isso era
    # deixar o dono sem canal por uma avaria nossa.
    ('aviso 0019: a invalidez do contacto passa a aceitar os quatro motivos', REV19,
     'CHECK (motivo_invalido IN ({", ".join(MOTIVOS_DE_INVALIDEZ)})),',
     'CHECK (motivo_invalido IN ({", ".join(MOTIVOS_DE_FALHA)})),', "tests"),
    # Da revisao adversarial da `0018`, aplicada aqui antes de custar: o `GRANT`
    # do `kamba_app` e **por coluna** (sem isso a matriz era vacua) e o
    # `kamba_batch` tem o `INSERT` sem o qual os lembretes nao tinham caminho.
    ('aviso 0019: o kamba_app passa a poder mover um aviso de episodio', REV19,
     '    "estado, entregue_at, falha_motivo, tentativas, actualizado_at"',
     '    "episodio, estado, entregue_at, falha_motivo, tentativas, actualizado_at"',
     "tests"),
    ('aviso 0019: o kamba_batch perde o INSERT dos lembretes', REV19,
     '"GRANT SELECT, INSERT, UPDATE, DELETE ON platform.owner_notices TO kamba_batch"',
     '"GRANT SELECT, UPDATE, DELETE ON platform.owner_notices TO kamba_batch"',
     "tests"),
    ('aviso 0019: o kamba_batch ganha o INSERT dos contactos', REV19,
     '"GRANT SELECT, UPDATE, DELETE ON platform.owner_contacts TO kamba_batch"',
     '"GRANT SELECT, INSERT, UPDATE, DELETE ON platform.owner_contacts TO kamba_batch"',
     "tests"),
    ('aviso 0019: o kamba_app ganha DELETE nos avisos', REV19,
     '"GRANT SELECT, INSERT ON platform.owner_notices TO kamba_app"',
     '"GRANT SELECT, INSERT, DELETE ON platform.owner_notices TO kamba_app"',
     "tests"),

    # A idempotencia e a ordem das recusas (criterios 1, 2 e 4).
    ('aviso: o gatilho desconhecido passa a enviar', AV_DECISAO,
     '  if (!gatilhoConhecido(gatilho)) return nao("gatilho_desconhecido");',
     "  if (false) return nao(\"gatilho_desconhecido\");", AVISOS),
    ('aviso: o mesmo episodio deixa de ser recusado', AV_DECISAO,
     "    if (anterior.gatilho === gatilho && anterior.episodio === episodio) {",
     "    if (false) {", AVISOS),
    ('aviso: a repeticao deixa de distinguir o lembrete', AV_DECISAO,
     "    if (anterior.lembrete !== lembrete) continue;\n",
     "", AVISOS),
    # **A que paga a ordem das recusas.** Sem o `lembrete === 0`, a janela do
    # gatilho recusa os lembretes — que sao, por definicao, um segundo aviso do
    # mesmo gatilho dentro das 24 h — e o criterio 4 deixava de ter caminho.
    ('aviso: a janela do gatilho passa a morder nos lembretes', AV_DECISAO,
     "  if (lembrete === 0) {",
     "  if (true) {", AVISOS),
    ('aviso: a janela de 24 h por gatilho desaparece', AV_DECISAO,
     '        return nao("janela_do_gatilho");',
     "        continue;", AVISOS),
    ('aviso: a janela deixa de filtrar pelo gatilho', AV_DECISAO,
     "      if (anterior.gatilho !== gatilho) continue;\n",
     "", AVISOS),
    ('aviso: o tecto diario passa a contar linhas e nao avisos', AV_DECISAO,
     '    distintos.add(`${anterior.gatilho}${SEPARADOR}${anterior.episodio}${SEPARADOR}${anterior.lembrete}`);',
     "    distintos.add(anterior.id);", AVISOS),
    ('aviso: o tecto diario desaparece', AV_DECISAO,
     '  if (distintos.size >= TECTO_DIARIO) return nao("tecto_diario");',
     "  if (false) return nao(\"tecto_diario\");", AVISOS),
    ('aviso: o tecto diario deixa de recortar a janela', AV_DECISAO,
     "    if (instante - anterior.criadoAt.getTime() >= JANELA_DIARIA_MS) continue;\n",
     "", AVISOS),
    ('aviso: o lembrete acima do maximo deixa de ser recusado', AV_DECISAO,
     '  if (lembrete < 0 || lembrete > LEMBRETE_MAXIMO) return nao("lembretes_esgotados");',
     "  if (false) return nao(\"lembretes_esgotados\");", AVISOS),

    # Os lembretes e o relogio (criterio 4).
    ('aviso: o lembrete devido passa a ser o primeiro e nao o mais alto', AV_DECISAO,
     "    if (decorrido >= atraso) devido = indice + 1;",
     "    if (decorrido >= atraso && devido === null) devido = indice + 1;", AVISOS),
    ('aviso: o lembrete passa a ser devido antes da hora', AV_DECISAO,
     "    if (decorrido >= atraso) devido = indice + 1;",
     "    if (decorrido >= 0) devido = indice + 1;", AVISOS),
    ('aviso: os lembretes passam a esgotar-se antes do ultimo', AV_DECISAO,
     "  if (ultimoEnviado < LEMBRETE_MAXIMO) return false;",
     "  if (false) return false;", AVISOS),
    ('aviso: o lembrete das 24 h passa a 1 h', AV_CONTRATO,
     "  24 * 60 * 60 * 1_000,\n  72 * 60 * 60 * 1_000,",
     "  1 * 60 * 60 * 1_000,\n  72 * 60 * 60 * 1_000,", AVISOS),
    ('aviso: a janela do gatilho passa a 1 h', AV_CONTRATO,
     "export const JANELA_DO_GATILHO_MS = 24 * 60 * 60 * 1_000;",
     "export const JANELA_DO_GATILHO_MS = 1 * 60 * 60 * 1_000;", AVISOS),
    ('aviso: o tecto diario passa de 3 para 30', AV_CONTRATO,
     "export const TECTO_DIARIO = 3;",
     "export const TECTO_DIARIO = 30;", AVISOS),
    ('aviso: a confirmacao passa a valer no instante em que expira', AV_DECISAO,
     "  return agora.getTime() < expiraEm.getTime();",
     "  return agora.getTime() <= expiraEm.getTime();", AVISOS),
    ('aviso: a chave do episodio deixa de levar o tenant', AV_DECISAO,
     "  resumo.update([DOMINIO, tenantId, gatilho, episodio].join(SEPARADOR), \"utf8\");",
     "  resumo.update([DOMINIO, gatilho, episodio].join(SEPARADOR), \"utf8\");", AVISOS),
    ('aviso: o separador da chave passa a ser um ponto', AV_DECISAO,
     'const SEPARADOR = "\\u0000";',
     'const SEPARADOR = ".";', AVISOS),

    # O contacto e a invalidacao (criterios 6 e 7).
    ('aviso: um contacto nao verificado passa a receber avisos', AV_DECISAO,
     "  return contacto.verificadoAt !== null && contacto.invalidoAt === null;",
     "  return contacto.invalidoAt === null;", AVISOS),
    ('aviso: um contacto invalido volta a receber avisos', AV_DECISAO,
     "  return contacto.verificadoAt !== null && contacto.invalidoAt === null;",
     "  return contacto.verificadoAt !== null;", AVISOS),
    ('aviso: um fornecedor em baixo passa a condenar o endereco', AV_DECISAO,
     "  return MOTIVOS_DE_INVALIDEZ.includes(motivo);",
     "  return true;", AVISOS),
    ('aviso: o painel passa a exigir endereco', AV_DECISAO,
     "  return CANAIS_COM_ENDERECO.includes(canal);",
     "  return true;", AVISOS),

    # A lista branca de modelos (criterio 5).
    ('aviso: o parametro fora da lista deixa de ser recusado na construcao', AV_MODELOS,
     "    if (!(PARAMETROS as readonly string[]).includes(nome)) {\n      throw new ParametroInvalidoError(nome);\n    }\n  }\n  const loja",
     "    if (false) {\n      throw new ParametroInvalidoError(nome);\n    }\n  }\n  const loja",
     AVISOS),
    ('aviso: o nome da loja deixa de ser mascarado', AV_MODELOS,
     "  const limpo = mascarar(nome.trim().replace(/\\s+/g, \" \"));",
     "  const limpo = nome.trim().replace(/\\s+/g, \" \");", AVISOS),
    ('aviso: a mascara passa a aceitar dez digitos seguidos', AV_MODELOS,
     "  return texto.replace(/(?:\\d[ .\\-/]*){7,}/g, MASCARA);",
     "  return texto.replace(/(?:\\d[ .\\-/]*){11,}/g, MASCARA);", AVISOS),
    ('aviso: a mascara deixa de apanhar os separadores', AV_MODELOS,
     "  return texto.replace(/(?:\\d[ .\\-/]*){7,}/g, MASCARA);",
     "  return texto.replace(/\\d{7,}/g, MASCARA);", AVISOS),
    ('aviso: o nome da loja deixa de ser truncado', AV_MODELOS,
     "  return limpo.length > MAXIMO_DA_LOJA ? `${limpo.slice(0, MAXIMO_DA_LOJA - 1)}…` : limpo;",
     "  return limpo;", AVISOS),
    # A mutacao «um marcador sem valor deixa de levantar» esteve aqui, e saiu
    # com a guarda: o `Parametros` e um `Record` **total** dos quatro nomes,
    # pelo que o `valor === undefined` nunca podia ser verdade. A prova por
    # mutacao mostrou-a a sobreviver, e a resposta foi apagar a guarda — e nao
    # escrever um teste para um ramo inalcancavel. E a mesma resposta que o
    # KAM-018 deu as duas guardas do `transicoes.ts`. O invariante que ela
    # pretendia proteger — nenhum modelo leva um marcador fora da lista — tem
    # agora teste proprio, sobre os cinco modelos, pelo `marcadoresDosModelos`.

    # A instrucao: a idempotencia, a entrega e a invalidacao.
    ('aviso: o registo deixa de ser idempotente', AV_SQL,
     "      ON CONFLICT (tenant_id, chave, lembrete, canal) DO NOTHING",
     "", AVISOS),
    ('aviso: o criado_at volta a ser o relogio do servidor', AV_SQL,
     "          criado_at, actualizado_at)\n  VALUES ($1, $2, $3, $4, $5, $6, $7, $7)",
     "          criado_at, actualizado_at)\n  VALUES ($1, $2, $3, $4, $5, $6, now(), now())",
     AVISOS),
    ('aviso: a entrega passa a poder mover o instante duas vezes', AV_SQL,
     "     AND estado = 'pendente'\n   RETURNING id, tenant_id, gatilho, episodio, lembrete, canal, estado,\n             tentativas, falha_motivo, criado_at, entregue_at\n`;\n\n/**\n * Marca um aviso como falhado.",
     "     AND estado <> 'x'\n   RETURNING id, tenant_id, gatilho, episodio, lembrete, canal, estado,\n             tentativas, falha_motivo, criado_at, entregue_at\n`;\n\n/**\n * Marca um aviso como falhado.",
     AVISOS),
    ('aviso: um aviso entregue passa a poder ficar falhado', AV_SQL,
     "     AND estado <> 'entregue'",
     "     AND estado <> 'x'", AVISOS),
    ('aviso: a invalidacao passa a reescrever o primeiro motivo', AV_SQL,
     "     AND invalido_at IS NULL\n   RETURNING id, tenant_id, canal, endereco_enc, verificado_at,",
     "     AND TRUE\n   RETURNING id, tenant_id, canal, endereco_enc, verificado_at,", AVISOS),
    ('aviso: emitir confirmacao deixa de repor o verificado_at', AV_SQL,
     "         verificado_at = NULL,\n         invalido_at = NULL,",
     "         invalido_at = NULL,", AVISOS),
    ('aviso: a confirmacao deixa de conferir o prazo', AV_SQL,
     "     AND confirmacao_expira_em > $4",
     "     AND TRUE", AVISOS),
    ('aviso: a confirmacao deixa de conferir o resumo', AV_SQL,
     "     AND confirmacao_hash = $3\n",
     "", AVISOS),
    ('aviso: o historico deixa de ser por tenant', AV_SQL,
     "   WHERE tenant_id = $1\n     AND criado_at > $2",
     "   WHERE criado_at > $2", AVISOS),
    ('aviso: a varredura dos tenants passa a reclamar dos que estao em onboarding', AV_SQL,
     "   WHERE t.estado = 'ativo'\n     AND c.id IS NULL",
     "   WHERE c.id IS NULL", AVISOS),
    ('aviso: a varredura passa a contar os contactos nao verificados', AV_SQL,
     "          AND c.verificado_at IS NOT NULL\n          AND c.invalido_at IS NULL",
     "          AND TRUE", AVISOS),
    ('aviso: o denominador passa a contar todos os tenants', AV_SQL,
     "    FROM platform.tenants\n   WHERE estado = 'ativo'",
     "    FROM platform.tenants", AVISOS),

    # O modulo: a ordem, o painel e a tarefa a T2.
    ('aviso: o painel passa a aceitar um token no URL', AV_MODULO,
     "  if (/[?#=]/.test(limpo)) {",
     "  if (false) {", AVISOS),
    ('aviso: o painel passa a aceitar http', AV_MODULO,
     '  if (!/^https:\\/\\//.test(limpo)) throw new PainelInvalidoError("nao e https");',
     "  if (false) throw new PainelInvalidoError(\"nao e https\");", AVISOS),
    ('aviso: o canal desconhecido deixa de ser recusado', AV_MODULO,
     "      if (!(CANAIS as readonly string[]).includes(notificador.canal)) {",
     "      if (false) {", AVISOS),
    ('aviso: dois notificadores do mesmo canal deixam de ser recusados', AV_MODULO,
     "      if (this.#porCanal.has(notificador.canal)) {",
     "      if (false) {", AVISOS),
    ('aviso: o estado do texto deixa de vir de uma lista fechada', AV_MODULO,
     "    if (!(ESTADOS_NO_TEXTO as readonly string[]).includes(estado)) {",
     "    if (false) {", AVISOS),
    ('aviso: a falta de contacto deixa de abrir tarefa a T2', AV_MODULO,
     '          assunto: "tenant sem contacto alternativo verificado",\n        });\n        tarefaAberta = true;',
     '          assunto: "tenant sem contacto alternativo verificado",\n        });',
     AVISOS),
    ('aviso: a falha de entrega deixa de condenar o endereco', AV_MODULO,
     "      if (condenaOEndereco(motivo)) {",
     "      if (false) {", AVISOS),
    ('aviso: a linha deduplicada passa a ser entregue outra vez', AV_MODULO,
     "      if (registado === null) {",
     "      if (false) {", AVISOS),

    # Os quatro achados da revisao adversarial, cada um com a sua mutacao.
    ('aviso: o episodio esgotado volta a desaparecer da varredura', AV_SQL,
     "  HAVING max(lembrete) <= $2",
     "  HAVING max(lembrete) < $2", AVISOS),
    ('aviso: a varredura deixa de reconhecer o esgotamento', AV_MODULO,
     "      if (lembretesEsgotados(agora, linha.primeiro_em, enviado)) {",
     "      if (false) {", AVISOS),
    ('aviso: a linha do sem_contacto volta a ser descartada', AV_MODULO,
     "        if (semContacto !== null) escritos.push(semContacto);\n",
     "", AVISOS),
    ('aviso: a hora do aviso volta a sair em UTC', AV_MODULO,
     '    timeZone: FUSO,',
     '    timeZone: "UTC",', AVISOS),
    # **Duas**, e cada uma morre por um teste diferente: a `medium` pelo
    # varrimento do criterio 5 (`09/11/2026` sao oito digitos e a regua apanha-a)
    # e a `short` pela legibilidade (`09/11/26` da o ano em dois digitos). A
    # primeira versao so tinha a `short` e dizia, na razao, que ela trazia oito
    # digitos — mediu-se as tres formas e e a `medium` que os traz.
    ('aviso: a hora do aviso volta a forma media', AV_MODULO,
     '    dateStyle: "long",',
     '    dateStyle: "medium",', AVISOS),
    ('aviso: a hora do aviso volta a forma curta', AV_MODULO,
     '    dateStyle: "long",',
     '    dateStyle: "short",', AVISOS),

    # As metricas.
    ('aviso: a etiqueta deixa de ser conferida', AV_METRICAS,
     "      if (!definicao.valores[indice]?.includes(valor)) {",
     "      if (false) {", AVISOS),
    ('aviso: o numero de etiquetas deixa de ser conferido', AV_METRICAS,
     "    if (etiquetas.length !== definicao.nomes.length) {",
     "    if (false) {", AVISOS),
    ('aviso: uma latencia negativa passa a entrar no histograma', AV_METRICAS,
     "    if (!Number.isFinite(segundos) || segundos < 0) return;",
     "    if (false) return;", AVISOS),
    ('aviso: as contagens de contacto deixam de ser conferidas', AV_METRICAS,
     "    if (!Number.isInteger(semContacto) || semContacto < 0) return;",
     "    if (false) return;", AVISOS),
    # O subprocessador e o gate de `prod` (criterio 8).
    ('aviso: o gate de prod deixa de bloquear', AV_FORNECEDOR,
     '    if (limpar(env[VARIAVEIS.ambiente]).toLowerCase() === AMBIENTE_BLOQUEANTE) {',
     "    if (false) {", AVISOS),
    ('aviso: o gate passa a bloquear fora de prod tambem', AV_FORNECEDOR,
     '    if (limpar(env[VARIAVEIS.ambiente]).toLowerCase() === AMBIENTE_BLOQUEANTE) {',
     "    if (true) {", AVISOS),
    # **A que paga o caso de fronteira**: com o predicado so no pais, um
    # ambiente sem nada declarado tem `country` `AO` por omissao e passava — e
    # nao tem fornecedor nenhum.
    ('aviso: o pendente em Angola deixa de bloquear', AV_FORNECEDOR,
     "  const transfere = country !== PAIS_SEM_TRANSFERENCIA || provider === FORNECEDOR_PENDENTE;",
     "  const transfere = country !== PAIS_SEM_TRANSFERENCIA;", AVISOS),
    ('aviso: a transferencia passa a ser sempre verdadeira', AV_FORNECEDOR,
     "  const transfere = country !== PAIS_SEM_TRANSFERENCIA || provider === FORNECEDOR_PENDENTE;",
     "  const transfere = true;", AVISOS),
    ('aviso: o apd_ref deixa de ser conferido', AV_FORNECEDOR,
     "  if (transfere && apdRef === null) {",
     "  if (false) {", AVISOS),
    ('aviso: a forma do pais deixa de ser conferida', AV_FORNECEDOR,
     "  if (!PAIS.test(country)) {",
     "  if (false) {", AVISOS),
    ('aviso: a forma do fornecedor deixa de ser conferida', AV_FORNECEDOR,
     "  if (!FORNECEDOR.test(provider)) {",
     "  if (false) {", AVISOS),
    ('aviso: a forma da referencia da APD deixa de ser conferida', AV_FORNECEDOR,
     '  if (apdBruto !== "" && !APD_REF.test(apdBruto)) {',
     "  if (false) {", AVISOS),
    ('aviso: a declaracao invalida deixa de levantar', AV_FORNECEDOR,
     "  if (problemas.length > 0) throw new DeclaracaoInvalidaError(problemas);",
     "  if (false) throw new DeclaracaoInvalidaError(problemas);", AVISOS),
    # O texto vai num literal **cru** (`r'...'`): no ficheiro TypeScript
    # esta `\t` — barra invertida e t —, e num literal normal do Python isso
    # virava uma tabulacao. O `--aplicaveis` recusou as duas primeiras
    # tentativas, e e exactamente para isso que esse modo existe.
    ('aviso: as pontas do valor deixam de ser limpas', AV_FORNECEDOR,
     r'  return (valor ?? "").replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");',
     '  return valor ?? "";', AVISOS),
    ('aviso: o corte dos 300 s sai dos baldes', AV_METRICAS,
     "export const CORTES_DA_LATENCIA: readonly number[] = [1, 5, 15, 30, 60, 120, 300, 600, 1_800];",
     "export const CORTES_DA_LATENCIA: readonly number[] = [1, 5, 15, 30, 60, 120, 600, 1_800];",
     AVISOS),
    # ------------------------------------------------- KAM-028, a ToolLayer
    #
    # Vinte e seis mutacoes — vinte do ticket e **seis das correccoes da
    # revisao adversarial** —, e cada uma apaga **uma** propriedade que um
    # criterio de aceitacao nomeia. A escolha segue os oito passos do `docs/tecnica/02`
    # §6.1: ha pelo menos uma por passo que tem logica propria, mais as do
    # disjuntor (critero 7), da auditoria (critero 5) e do *lint* (critero 3).
    #
    # **Duas nao sao de logica e sao as mais importantes**: a que faz a redaccao
    # guardar o valor do argumento e a que tira a ordenacao da forma canonica.
    # As duas deixam o codigo a funcionar e quebram o que o critero 5 protege.
    # Delas, **uma** corre na `tests_agr` (a redaccao, que so um varrimento com
    # canarios contra a base apanha) e a outra na `agr_unit`.
    ('tls: o passo 1 deixa de confrontar a lista allowed', AG_TLS_CAMADA,
     "    if inv.nome not in inv.allowed:",
     "    if not inv.allowed:",
     AGR_UNIT),
    # A lista `allowed` da vertical deixa de ser lista fechada: passa a recusar
    # so quando esta vazia. E o passo 1 do §6.1 e o critero 2 do bloco.
    ('tls: o passo 1 passa a aceitar uma tool declarada', AG_TLS_CAMADA,
     "    if not especificacao.ligada:",
     "    if not especificacao.ligada and especificacao.credor is None:",
     AGR_UNIT),
    # Todas as declaradas tem `credor` — e obrigatorio —, pelo que a condicao
    # nunca e verdadeira e uma tool sem executor passa a ser oferecida ao
    # pipeline. E a metade do mecanismo que fecha a validacao (1) do §5.2.
    ('tls: o passo 3 deixa de recusar argumento a mais', AG_TLS_ESPECIFICACOES,
     '        if self.modelo.model_config.get("extra") != "forbid":',
     '        if self.modelo.model_config.get("extra") == "allow":',
     AGR_UNIT),
    # Um modelo que simplesmente **nao declare** `extra` passa a ser aceite, e
    # a omissao do Pydantic e `ignore`: o argumento a mais entra em silencio em
    # vez de dar `VALIDATION_ERROR` (critero 2).
    ('tls: o esquema deixa de recusar o tenant_id', AG_TLS_ESPECIFICACOES,
     "        expostos = sorted(self.parametros_visiveis() & set(PARAMETROS_PROIBIDOS))",
     "        expostos = sorted(self.parametros_visiveis() & set(PARAMETROS_PROIBIDOS[1:]))",
     AGR_UNIT),
    # Fica a recusar `merchant_id`, `seller` e `account` e deixa passar o
    # `tenant_id`, que e o unico dos quatro que e nome canonico e o unico que o
    # ADR-015 nomeia. Uma mutacao que tirasse os quatro era mais facil de matar.
    ('tls: o passo 4 deixa de confrontar o contacto', AG_TLS_CAMADA,
     "    if inv.confirmation.contact_id != inv.ctx.contact_id:",
     "    if inv.confirmation.contact_id is None:",
     AGR_UNIT),
    # Uma confirmacao de **outro contacto** da mesma conversa passa a autorizar
    # a escrita. E a exfiltracao entre contactos do `docs/tecnica/08` §4.4, e o
    # critero 4 pede «do **mesmo** `contact_id`».
    ('tls: o passo 4 deixa de confrontar o turno', AG_TLS_CONTEXTO,
     """            and self.contact_id == ctx.contact_id
            and self.turn_id == ctx.turn_id""",
     """            and self.contact_id == ctx.contact_id""",
     AGR_UNIT),
    # Um botao de um turno anterior passa a valer. E a re-entrega de webhook do
    # §6.3, e o critero 4 pede «no turno actual».
    ('tls: o passo 4 deixa de confrontar a referencia', AG_TLS_CONTEXTO,
     "            and self.referencia == referencia_esperada",
     "            and bool(self.referencia)",
     AGR_UNIT),
    # Um `confirm:{outro_carrinho}` passa a autorizar este. O critero 4 pede
    # `confirm:{cart_id}` e nao «algum botao de confirmacao».
    ('tls: o passo 5 deixa de exigir chave a write e money', AG_TLS_CAMADA,
     "    if not isinstance(inv.idempotency_key, str) or not inv.idempotency_key.strip():",
     "    if inv.idempotency_key is not None and not inv.idempotency_key.strip():",
     AGR_UNIT),
    # Uma chave **ausente** passa; uma chave vazia continua a ser recusada. E a
    # caixa do DoD que diz «`write`/`money` nunca correm sem chave», e e a
    # forma mais provavel de a quebrar sem notar.
    ('tls: o disjuntor passa a valer so para leituras', AG_TLS_CAMADA,
     "        if not self.disjuntor.permite(backend):",
     '        if not self.disjuntor.permite(backend) and especificacao.klass == "read":',
     AGR_UNIT),
    # O critero 7 nao distingue classes, e as tools que mais precisam do
    # disjuntor sao as de escrita: uma `money` contra um PAY em baixo repete-se
    # oito segundos de cada vez.
    ('tls: o disjuntor deixa de repor o contador ao sucesso', AG_TLS_DISJUNTOR,
     "            self._por_backend.pop(backend, None)",
     "            self._por_backend.setdefault(backend, _Estado())",
     AGR_UNIT),
    # Passa a contar falhas **acumuladas** em vez de consecutivas, e com isso
    # abre o disjuntor de um backend que esta de pe.
    ('tls: a meia-abertura deixa passar tudo', AG_TLS_DISJUNTOR,
     "            estado.a_experimentar = True",
     "            estado.a_experimentar = False",
     AGR_UNIT),
    # Passada a pausa, **todas** as chamadas acumuladas passam ao mesmo tempo —
    # que e o oposto do que um disjuntor serve para fazer.
    ('tls: o tecto de escrita passa a ser o de leitura', AG_TLS_CAMADA,
     '        return self._timeout_read if klass == "read" else self._timeout_escrita',
     "        return self._timeout_read",
     AGR_UNIT),
    # Os dois numeros do §6.5 passam a ser um. Uma `money` com 2 s de tecto
    # desiste de uma cobranca que ia completar.
    ('tls: uma entrada declarada deixa de exigir credor', AG_TLS_ESPECIFICACOES,
     "        if self.credor is None or not CREDOR.match(self.credor):",
     "        if self.credor is not None and not CREDOR.match(self.credor):",
     AGR_UNIT),
    # Um `aviso` sem dono com ar de temporario, outra vez: e a disciplina que o
    # KAM-027 impôs ao `registry/gates.yaml`, aqui aplicada ao catalogo.
    ('tls: o catalogo deixa de nomear as declaradas', AG_TLS_ESPECIFICACOES,
     "        return frozenset(self._por_nome)",
     "        return frozenset(self.ligadas())",
     AGR_UNIT),
    # A validacao (1) do §5.2 passa a recusar as duas verticais do Piloto, por
    # causa de dez tools que o KAM-031 e o KAM-035 ainda nao ligaram. E a
    # mutacao que prova que incluir as declaradas nos `nomes()` e deliberado.
    ('tls: o ToolContext passa a aceitar uma chave vazia', AG_TLS_CONTEXTO,
     "            if not isinstance(estado.get(chave), str) or not estado[chave]",
     "            if not isinstance(estado.get(chave), str)",
     AGR_UNIT),
    # Um `contact_id` vazio passa a construir contexto, e uma tool de ambito
    # «tenant **e** contacto» (o `get_order_status` do §6.2) deixa de ter o que
    # confrontar.
    ('tls: a auditoria deixa de escrever quando um passo recusa', AG_TLS_CAMADA,
     "        if inv.registada:\n            return",
     "        if inv.registada or resultado is not None:\n            return",
     AGR_UNIT),
    # A cobertura do critero 5 cai para as invocacoes que **correram**: uma
    # tool `money` recusada no passo 1 — que e a que mais interessa auditar —
    # deixa de ter linha.
    # --- A que nao e de logica, e morre contra a base ------------------------
    ('tls: a redaccao passa a guardar o valor do argumento', AG_TLS_AUDITORIA,
     "            redigido[nome] = type(valor).__name__",
     "            redigido[nome] = str(valor)",
     AGR),
    # O `args_redacted` passa a levar o texto que o cliente escreveu. O codigo
    # continua a funcionar, a coluna continua a ser `jsonb`, e o critero 5
    # («nao contem texto de mensagem nem telefone») fica falso. Quem a mata e o
    # varrimento com canarios, e nao uma asercao sobre o tipo.
    ('tls: a impressao deixa de ordenar as chaves', AG_TLS_AUDITORIA,
     "        valor, sort_keys=True, separators=(\",\", \":\"), ensure_ascii=False, default=str",
     "        valor, sort_keys=False, separators=(\",\", \":\"), ensure_ascii=False, default=str",
     AGR_UNIT),
    # O `args_hash` passa a depender da ordem em que o dicionario foi montado:
    # a mesma chamada da dois hashes, e «foi a mesma chamada» deixa de se poder
    # perguntar — que e a unica coisa que esta coluna serve para responder.
    # --- E o *lint* do critero 3 --------------------------------------------
    ('tls: o lint deixa de exigir o extra=forbid', LA_TOOL_SCHEMA,
     "            if not _proibe_extra(no, _POR_NOME.get(onde, {})):",
     "            if not _proibe_extra(no, _POR_NOME.get(onde, {})) and not _campos(no):",
     TOOL_SCHEMA),
    # Passa a exigir `extra="forbid"` so a modelos **sem** campos, que e o
    # contrario do que importa: um modelo sem campos nao tem argumento a mais
    # para aceitar.
    ('tls: o lint deixa de varrer a escrita fora da TLS', LA_TOOL_SCHEMA,
     "        if not _dentro_da_tls(caminho):",
     "        if _dentro_da_tls(caminho):",
     TOOL_SCHEMA),
    # Inverte o lado: varre escritas **dentro** da TLS (onde sao legitimas) e
    # deixa de varrer fora. A segunda metade do `docs/tecnica/08` §3.2 passa a
    # nao verificar nada.
    # --- As seis das correccoes da revisao adversarial ----------------------
    #
    # Seis propriedades que o codigo **nao tinha** quando a prova por mutacao
    # correu pela primeira vez: todas elas passaram as vinte primeiras mutacoes
    # e nenhuma estava protegida. Uma mutacao por cada, e cada uma repoe
    # exactamente o defeito que a revisao mediu.
    ('tls: as tomadas voltam a ser uma', AG_TLS_CAMADA,
     "        for _ in range(self._quantas):",
     "        for _ in range(1):",
     AGR_UNIT),
    # Repoe o bloqueio de cabeca de fila entre tenants: dez invocacoes de dez
    # tenants com um backend de 200 ms voltam a 2,02 s.
    ('tls: a camada deixa de impor o tecto', AG_TLS_CAMADA,
     """            resultado, ligacao = await asyncio.wait_for(
                asyncio.shield(tarefa), self._espera_de(name) / 1000
            )""",
     """            resultado, ligacao = await tarefa""",
     AGR_UNIT),
    # O `timeout_ms` volta a ser um numero que se passa e ninguem impoe: um
    # executor de 5 s contra o tecto de 2 s devolve `ok=True` em 5 s.
    ('tls: a redaccao volta a deixar passar qualquer nome', AG_TLS_AUDITORIA,
     "        if nome in permitidos:",
     "        if nome not in (None,):",
     AGR_UNIT),
    # Os **nomes** dos argumentos — que vem do modelo — voltam a entrar em claro
    # na `tool_audit`, pelo caminho `VALIDATION_ERROR`.
    ('tls: o erro de negocio volta a apagar a contagem', AG_TLS_CAMADA,
     "            self.disjuntor.absolver(backend)",
     "            self.disjuntor.registar_sucesso(backend)",
     AGR_UNIT),
    # Um backend a alternar entre erro de negocio e falha nunca abre o
    # disjuntor, porque cada resposta de negocio poe a contagem a zero.
    ('tls: a tentativa de meio-aberto deixa de caducar', AG_TLS_DISJUNTOR,
     "            if estado.a_experimentar and self._relogio() < estado.experimenta_ate:",
     "            if estado.a_experimentar:",
     AGR_UNIT),
    # Quem levar a tentativa e nunca responder deixa o backend em disjuntor
    # permanente.
    ('tls: o lint volta a ver so a heranca directa', LA_TOOL_SCHEMA,
     "                if etiqueta == \"BaseModel\" or etiqueta in modelos:",
     "                if etiqueta == \"BaseModel\":",
     TOOL_SCHEMA),
    # Uma `class Args(Base)` com `tenant_id` volta a passar o critero 3.
    # ------------------------------------------ KAM-029, a idempotencia por carrinho
    #
    # Dez mutacoes, com prefixo `idem:` — o `tls:` ja tem vinte e seis e um
    # prefixo e o filtro do `db/mutacoes.py <python> <excerto>`, pelo que
    # misturar as duas series obrigava a correr as duas por cada volta.
    #
    # Cada uma apaga **uma** propriedade que um criterio nomeia, e as cinco
    # primeiras sao as que custam dinheiro: todas elas deixam a encomenda sair a
    # dobrar sem erro nenhum. **Sete morrem na unidade** (`test_tls`) e tres so
    # contra a base — a reserva atomica, a retoma atomica e o fecho no caminho
    # de excepcao nao se medem contra um dicionario, porque o que as faz valer e
    # o `ON CONFLICT`, o `WHERE` e o estado da linha depois de a tomada cair.
    ('idem: a chave passa a levar o turno dentro', AG_TLS_IDEMPOTENCY,
     "    partes = (ctx.tenant_id, ctx.contact_id, tool, referencia)",
     "    partes = (ctx.tenant_id, ctx.contact_id, tool, referencia, ctx.turn_id)",
     AGR_UNIT),
    # E a mutacao central do criterio 6, e a que o `TestOControlDaDerivacao`
    # existe para garantir que o oraculo apanha: com o turno dentro, um segundo
    # toque com `wamid` novo deriva chave nova, nao encontra nada guardado, e
    # cobra outra vez. E exactamente a encomenda a dobrar do criterio 8.
    ('idem: o comprimento deixa de prefixar as partes', AG_TLS_IDEMPOTENCY,
     "    crua = b\"\".join(f\"{len(p.encode('utf-8'))}:\".encode(\"ascii\") + p.encode(\"utf-8\") for p in partes)",
     "    crua = b\"|\".join(p.encode(\"utf-8\") for p in partes)",
     AGR_UNIT),
    # Com um separador literal, um `cart_id` opaco que contenha `|` faz duas
    # particoes diferentes darem a mesma chave: a encomenda de um cliente a
    # responder pela de outro.
    ('idem: o args_hash deixa de ser confrontado', AG_TLS_IDEMPOTENCY,
     "            if bytes(guardado_hash) != args_hash:",
     "            if False:",
     AGR_UNIT),
    # O criterio 3 desaparece: o mesmo `cart_id` com outro conteudo devolve o
    # resultado do conteudo antigo como se fosse o do novo.
    ('idem: o replay deixa de se marcar', AG_TLS_CAMADA,
     "            ok=True, data=reserva.guardado or {}, idempotent_replay=True",
     "            ok=True, data=reserva.guardado or {}, idempotent_replay=False",
     AGR_UNIT),
    # O grafo deixa de poder distinguir um pedido novo de uma repeticao, e o
    # painel diz que a idempotencia nunca actua.
    # **Duas, e os excertos levam a linha seguinte de proposito.** O fecho
    # chama-se em **dois** caminhos — no `except`, antes de a tomada cair, e no
    # `finally` — e sem a linha seguinte o texto aparece duas vezes e nenhuma
    # das duas mutacoes era aplicavel. Foi o que o `--aplicaveis` apanhou depois
    # de a bateria do criterio 4 obrigar a acrescentar o segundo caminho.
    ('idem: a reserva deixa de fechar no fim do pipeline', AG_TLS_CAMADA,
     "                self.fechar_idempotencia(inv, resultado)\n            finally:",
     "                pass\n            finally:",
     AGR_UNIT),
    # A linha fica `em_curso` para sempre: a repeticao espera 3 s e devolve
    # `UPSTREAM_TIMEOUT`, e o carrinho fica inutilizavel. E a janela do achado
    # 12 da `ANALISE-30` a reabrir.
    ('idem: a reserva deixa de fechar no caminho de excepcao', AG_TLS_CAMADA,
     "                self.fechar_idempotencia(inv, resultado)\n            except Exception:",
     "                pass\n            except Exception:",
     AGR),
    # E o **criterio 4**: o `except` fecha a tomada e o `finally` corre depois
    # dele, pelo que sem este caminho a reserva fica aberta precisamente quando
    # o backend ja correu e o registo falhou. Morre contra a base, porque o que
    # a mata e o estado da linha depois de a ligacao ter sido fechada.
    ('idem: a espera deixa de ter tecto', AG_TLS_IDEMPOTENCY,
     "        if relogio() >= limite:\n            return Reserva(codigo=\"UPSTREAM_TIMEOUT\")",
     "        if False:\n            return Reserva(codigo=\"UPSTREAM_TIMEOUT\")",
     AGR_UNIT),
    # O criterio 5 desaparece e com ele a tomada da camada: uma linha
    # `em_curso` de um processo morto prende uma ligacao para sempre. E o ciclo
    # sem tecto que esta bateria apanhou a correr, antes de haver mutacao.
    ('idem: a chave deixa de chegar ao backend', AG_TLS_CAMADA,
     "            chave=inv.chave,",
     "            chave=None,",
     AGR_UNIT),
    # O criterio 4 deixa de poder valer: a frase «o backend e idempotente pela
    # chave» fica sem nada que a sustente, e a retoma de uma linha `falhada`
    # duplica o efeito em vez de o reencontrar.
    ('idem: a reserva deixa de ser atomica', AG_TLS_IDEMPOTENCY,
     "  ON CONFLICT (key) DO NOTHING\n  RETURNING key",
     "  RETURNING key",
     AGR),
    # Sem o `ON CONFLICT`, o segundo dos 50 concorrentes levanta violacao de
    # chave primaria em vez de ler o resultado guardado — e o turno falha, o
    # *job* volta a fila, e a repeticao tenta outra vez. So a base o mostra.
    ('idem: a retoma deixa de ser atomica', AG_TLS_IDEMPOTENCY,
     "  WHERE key = %s AND estado = 'falhada'\n  RETURNING key",
     "  WHERE key = %s\n  RETURNING key",
     AGR),
    # Dois leitores concorrentes de uma linha `falhada` retomam-na os dois e
    # correm os dois o backend; e tambem retoma uma linha `concluida`, que e
    # pior — apaga o resultado guardado e manda executar outra vez. So a base o
    # mostra, porque o que o impede e o `WHERE`.
    # ----------------------------------------------------------- KAM-025, AGR
    #
    # Oito mutacoes, e a escolha nao e arbitraria: cada uma apaga **uma**
    # propriedade que um criterio de aceitacao nomeia. Quatro so morrem contra
    # a base (a tranca, as duas leituras e a RLS), e e isso que justifica a
    # suite propria.
    ('agr: a tranca passa a ser de transaccao', AG_SQL,
     "SELECT pg_try_advisory_lock(hashtextextended(%s::text, 0)) AS consegui",
     "SELECT pg_try_advisory_xact_lock(hashtextextended(%s::text, 0)) AS consegui",
     AGR),
    # Em `autocommit`, um *lock* de transaccao larga no fim da instrucao: a
    # exclusao mutua desaparece sem erro nenhum. E a Decisao 2 do ADR-L004 a
    # ser verificada em vez de afirmada.
    ('agr: a semente do hash deixa de ser fixa', AG_SQL,
     "SELECT pg_try_advisory_lock(hashtextextended(%s::text, 0)) AS consegui",
     "SELECT pg_try_advisory_lock(hashtextextended(%s::text, 1)) AS consegui",
     AGR),
    # Uma semente diferente da chaves diferentes para a mesma conversa, e a
    # colisao com o *lock* dos modos (KAM-018) desaparece.
    # --- O checkpointer (KAM-026) -------------------------------------------
    #
    # Todas morrem na `tests_agr`, e isso foi medido e nao suposto. A licao do
    # KAM-017 esta aqui: uma mutacao que vive no **sitio onde o modulo chama**
    # a instrucao nao morre com um ensaio que chama a instrucao directamente —
    # por isso as do `adelete_thread`, do `aput` e da janela visam o modulo, e
    # a bateria exercita o modulo.
    ('checkpointer: o mais recente passa a ser o mais antigo', AG_SQL,
     "   ORDER BY checkpoint_id DESC\n   LIMIT 1",
     "   ORDER BY checkpoint_id ASC\n   LIMIT 1",
     AGR),
    # O `Checkpoint` do LangGraph diz que o `checkpoint_id` e monotonico e que
    # ordena. Invertido, a retoma de um `interrupt` voltava ao primeiro passo
    # da conversa em vez do ultimo.
    ('checkpointer: as escritas pendentes perdem o task_path na ordem', AG_SQL,
     "   ORDER BY task_path, task_id, idx",
     "   ORDER BY task_id, idx",
     AGR),
    # O `writes_sort_key` da interface e `(task_path, task_id, idx)`, e ela
    # avisa que «an order-sensitive reducer rebuilds a different value than the
    # run produced» se a ordem for outra.
    ('checkpointer: a retencao passa a olhar o checkpoint mais antigo', AG_SQL,
     "  HAVING max(criado_at) < %s",
     "  HAVING min(criado_at) < %s",
     AGR),
    # Com o minimo, uma conversa viva com um checkpoint de ha um ano era
    # apagada inteira: retencao a fazer o trabalho da poda.
    ('checkpointer: a fronteira da retencao passa a incluir o dia do prazo', AG_SQL,
     "  HAVING max(criado_at) < %s",
     "  HAVING max(criado_at) <= %s",
     AGR),
    ('checkpointer: apagar a thread deixa as escritas para tras', AG_CHECKPOINTER,
     "                (consultas.SQL_APAGAR_ESCRITAS_DA_THREAD, (thread_id,)),\n",
     "",
     AGR),
    ('checkpointer: a varredura apaga mesmo o que acordou', AG_RETENCAO,
     "                consultas.SQL_APAGAR_THREAD_PARADA, (thread_id, thread_id, limite)",
     "                consultas.SQL_APAGAR_CHECKPOINTS_DA_THREAD, (thread_id,)",
     AGR),
    # Sem o predicado de tempo no `DELETE`, uma conversa que acorde entre o
    # `SELECT` da lista e o apagamento perde o estado a meio do turno — e a
    # varredura devolve-a como apagada, com razao. Achado da revisao
    # adversarial.
    # Escritas orfas de um checkpoint que ja nao existe: o apagamento a pedido
    # do titular (KAM-070) deixava texto de cliente na base.
    ('checkpointer: o checkpoint novo deixa de ter pai', AG_CHECKPOINTER,
     "                pai,\n                tipo,",
     "                None,\n                tipo,",
     AGR),
    # A cadeia de `parent_checkpoint_id` e a viagem no tempo. Sem ela cada
    # checkpoint fica orfao e o historico nao se anda para tras.
    # KAM-429: sem isto, um reinicio do PostgreSQL deixa a replica sem estado.
    ('checkpointer: a ligacao morta fica', AG_CHECKPOINTER,
     "        self._ligacao = None\n        try:\n            ligacao.close()",
     "        try:\n            ligacao.close()",
     AGR),
    # Sem isto, cada ligacao guardada custava um turno depois de um reinicio.
    ('checkpointer: a ligacao que morreu parada nao se renova', AG_CHECKPOINTER,
     "        if self._ligacao is not None and morreu_parada(self._ligacao):",
     "        if False:",
     AGR),
    ('checkpointer: com a tranca tomada abre-se outra ligacao', AG_CHECKPOINTER,
     '                raise TrancaPerdidaError("sem_ligacao")',
     '                pass',
     AGR_UNIT),
    # Na `tests_agr`: na de unidade, o «sem_ligacao» recusava pela razao errada.
    ('checkpointer: o turno que perdeu a tranca continua a gravar', AG_CHECKPOINTER,
     '            raise TrancaPerdidaError("tranca_perdida")',
     '            pass',
     AGR),
    ('checkpointer: a janela passa a admitir mais uma mensagem', AG_CHECKPOINTER,
     "    if isinstance(mensagens, list) and len(mensagens) > JANELA_MAXIMA:",
     "    if isinstance(mensagens, list) and len(mensagens) > JANELA_MAXIMA + 1:",
     AGR),
    # KAM-564: a poda. O mais recente nunca sai, e uma escrita de agora espera pelo checkpoint dela.
    ('checkpointer: a poda leva o checkpoint que ninguem substituiu', AG_SQL,
     '              AND n.checkpoint_id > c.checkpoint_id\n',
     '              AND n.checkpoint_id >= c.checkpoint_id\n',
     AGR),
    ('checkpointer: a poda leva as escritas soltas de hoje', AG_SQL,
     '   WHERE w.criado_at < %s\n',
     "   WHERE w.criado_at < %s::timestamptz + interval '99 years'\n",
     AGR),
    ('checkpointer: a retencao passa a contar para a frente', AG_RETENCAO,
     "    limite = agora - _dt.timedelta(days=dias)",
     "    limite = agora + _dt.timedelta(days=dias)",
     AGR),
    # Com o sinal trocado a varredura apaga **tudo**: nenhuma thread tem
    # escrita depois de daqui a trinta dias.
    ('agr: o unlock deixa de dizer se a tranca era nossa', AG_SQL,
     "SELECT pg_advisory_unlock(hashtextextended(%s::text, 0)) AS largou",
     "SELECT pg_advisory_unlock(hashtextextended(%s::text, 0)) IS NOT NULL AS largou",
     AGR),
    ('agr: o EXISTS do handoff deixa de filtrar a conversa', AG_SQL,
     "              AND h.conversation_id = %s\n              AND h.status = 'waiting'",
     "              AND h.status = 'waiting'", AGR),
    # Com isto, um *handoff* aberto numa conversa fecha a porta a **todas** as
    # conversas da loja — e a resposta continua plausivel.
    # **O ancora leva o `) AS handoff_a_espera` por necessidade e nao por
    # estilo.** Ate ao KAM-034 o `AND h.status = 'waiting'` aparecia **uma** vez
    # no `consultas.py` e o texto curto bastava; o CAS da retoma trouxe um
    # segundo, e o `--aplicaveis` apanhou-o — «uma mutacao antiga deixa de valer
    # quando o codigo mutado muda». E a mesma licao que o KAM-031 escreveu na
    # sua nota de entrega, pelo outro lado.
    ('agr: o waiting deixa de ser o unico estado que fecha', AG_SQL,
     "              AND h.status = 'waiting'\n         ) AS handoff_a_espera",
     "              AND h.status <> 'resumed'\n         ) AS handoff_a_espera",
     AGR),
    # **Muda o caminho e nao a etiqueta.** A primeira versao trocava so a cadeia
    # `"sem_conversa"` por `"executado"`, e com isso o grafo **continuava** a nao
    # correr: modelava uma etiqueta mal posta e nao o furo `or 'bot'` que o nome
    # lhe atribui. Agora a condicao desaparece, e e o grafo que corre sobre uma
    # conversa que o AGR nao conseguiu ler — o furo de isolamento mais barato
    # que este ticket podia ter. Achado da revisao adversarial.
    ('agr: zero linhas passa a ler-se como bot', AG_TURNO,
     '                if palavra is None:', '                if False:', AGR),
    ('agr: o modo deixa de ser lista de permitidos', AG_TURNO,
     "        return self.modo != MODO_DO_BOT or self.handoff_a_espera",
     '        return self.modo in ("dono", "humano", "pausada") or self.handoff_a_espera',
     AGR),
    # Equivalente hoje, e **nao** amanha: um modo novo no dominio passa a abrir
    # a porta por omissao, que e o lado errado de errar.
    # O alvo mudou de linha com o KAM-031 e a mutacao **nao** mudou de sentido:
    # o formato `{turn_id}:{seq}` passou do metodo da invocacao para uma funcao
    # de modulo, que o metodo chama — o grafo tem o `turn_id` do estado e nao a
    # invocacao, e escrever o formato a segunda vez era deixa-los divergir. Foi
    # o `--aplicaveis` que o apanhou, que e para isso que ele existe.
    ('agr: o seq da chave de envio deixa de entrar', AG_CONTEXTO,
     'return f"{turn_id}:{seq}"', 'return turn_id', AGR),
    # A nona, e a unica que muda um bloco inteiro: e a reposicao do defeito C2
    # que a revisao adversarial encontrou. A espera pela tranca volta a correr
    # **dentro** do `asyncio.Lock` que serializa a unica ligacao de tranca do
    # processo — que e o que acontece com `pg_advisory_lock` a bloquear no
    # servidor. Quem a mata e o
    # `test_repeticao.py::TestDoisExecutoresNaMesmaConversa::test_a_espera_de_uma_conversa_nao_prende_outra`,
    # e sem essa bateria o defeito nao tinha quem o apanhasse: nenhum dos
    # outros testes punha dois `TrancaDeConversas` sobre a mesma chave.
    #
    # E a razao de o `AG_TRANCAS` existir: a revisao notou que a constante
    # estava declarada e **nao usada** — isto e, nao havia mutacao nenhuma
    # sobre o ficheiro onde vive a propriedade mais delicada do ticket.
    ('agr: a espera pela tranca volta a ser exclusiva', AG_TRANCAS,
     '''        espera = ESPERA_INICIAL_S
        limite = self._agora() + ESPERA_TOTAL_MAXIMA_S
        while True:
            if await self._executar(SQL_TRANCAR_THREAD, thread_id) is True:
                return
            if self._agora() >= limite:
                raise TrancaNaoObtidaError("tranca_nao_obtida")
            await asyncio.sleep(espera)
            espera = min(espera * 2, ESPERA_MAXIMA_S)''',
     '''        espera = ESPERA_INICIAL_S
        limite = self._agora() + ESPERA_TOTAL_MAXIMA_S
        async with self._exclusiva:
            while True:
                linha = await asyncio.to_thread(
                    self._sincrono, SQL_TRANCAR_THREAD, thread_id
                )
                if linha is True:
                    return
                if self._agora() >= limite:
                    raise TrancaNaoObtidaError("tranca_nao_obtida")
                await asyncio.sleep(espera)
                espera = min(espera * 2, ESPERA_MAXIMA_S)''', AGR),
    # --- KAM-027: o AgentRegistry e a guarda do SBOM ---------------------------
    #
    # Suite `agr_unit` (`services/agr/tests`), sem base de dados: nada do que
    # estas mutacoes alteram toca o PostgreSQL. Cada uma repoe um defeito que
    # faria **uma** das seis validacoes do §5.2, ou a guarda do critero 7,
    # passar pela razao errada.
    ('registo: a fase volta a ler «nao e piloto» como «ja se pode»', AG_VALIDAR,
     "    if env.fase in FASES_POSTERIORES:",
     "    if env.fase and env.fase != FASE_PILOTO:",
     AGR_UNIT),
    # **A reposicao de um defeito que a revisao adversarial encontrou.** O canon
    # define **um** valor para o `KAMBA_FASE`; ler qualquer outro como «ja nao e
    # Piloto» punha o `assistente` do Fluxo B em producao com um
    # `KAMBA_FASE=clusters` escrito por engano no *deploy* — o que o ADR-011
    # difere ate haver resposta escrita da Meta (D2). Mata-a o
    # `test_5_nenhum_valor_de_kamba_fase_deixa_passar_uma_vertical_diferida`.
    ('registo: a validacao dos nos passa a ser por igualdade', AG_VALIDAR,
     "    em_falta = sorted(set(NOS_OBRIGATORIOS) - nos_do_grafo(grafo))",
     "    em_falta = sorted(nos_do_grafo(grafo) - set(NOS_OBRIGATORIOS))",
     AGR_UNIT),
    # Invertida, a validacao (3) passa a exigir que o grafo **nao** tenha mais
    # nada do que os seis — e deixa passar um grafo a que falte qualquer deles.
    ('registo: os sentinelas do LangGraph passam a contar como nos', AG_VALIDAR,
     '    return frozenset(nome for nome in grafo.nodes if not nome.startswith("__"))',
     "    return frozenset(grafo.nodes)",
     AGR_UNIT),
    # O `__start__` esta em qualquer grafo compilado. A contar, um grafo vazio
    # tem um no — e a validacao (3) mede o LangGraph em vez do desenho.
    ('registo: a tool deixa de ser confrontada com os parametros proibidos', AG_VALIDAR,
     "        expostos = sorted(env.catalogo.parametros_visiveis(tool) & set(PARAMETROS_PROIBIDOS))",
     "        expostos = sorted(env.catalogo.parametros_visiveis(tool) - set(PARAMETROS_PROIBIDOS))",
     AGR_UNIT),
    # Com `-` em vez de `&`, a lista fica com os parametros **permitidos** e o
    # `tenant_id` chega ao modelo. E a metade do critero 2 que o ADR-015 paga.
    ('registo: o catalogo em falta passa a validacao verde', AG_VALIDAR,
     """    if env.catalogo is None:
        return (
            PorLigar(
                "o catalogo da ToolLayer nao esta ligado, pelo que nao se confirma que as "
                f"{len(vertical.tools)} tools de `{vertical.id}` existem nem que nenhuma expoe "
                f"{list(PARAMETROS_PROIBIDOS)} ao modelo"
            ),
        )""",
     "    if env.catalogo is None:\n        return ()",
     AGR_UNIT),
    # **A mutacao que importa mais**, porque e o defeito que o bloco avisa: uma
    # fonte que falta devolvida como validacao verde. Com ela, o registo carrega
    # sem nunca ter confrontado tool nenhuma — e o `registry/gates.yaml` deixa de
    # significar o que diz. Mata-a o `test_1_sem_catalogo_a_validacao_bloqueia`.
    ('registo: o modo aviso passa a valer para todas as validacoes', AG_REGISTO,
     '            em_aviso = modo is not None and modo.modo == "aviso"',
     "            em_aviso = modo is not None",
     AGR_UNIT),
    # Com isto, declarar **uma** validacao em `registry/gates.yaml` punha as
    # seis em aviso para aquela vertical: nada bloqueava o arranque.
    ('registo: o dataset golden deixa de ser confrontado nos dois ficheiros', AG_REGISTO,
     "        elif gate.golden != vertical.golden.dataset:",
     "        elif False:",
     AGR_UNIT),
    ('registo: a vertical repetida passa a ser a ultima por ordem alfabetica', AG_REGISTO,
     "        if vertical.id in verticais:",
     "        if False:",
     AGR_UNIT),
    ('registo: resolve deixa de exigir entitlement activo', AG_REGISTO,
     "        if not entitlement.permitido:",
     "        if False:",
     AGR_UNIT),
    # O critero 6 ao contrario: um tenant sem plano passa a ter a vertical.
    ('registo: o codigo de um aviso deixa de caber no error_code', AG_REGISTO,
     "        return f\"{self.validacao}_{self.credor.lower().replace('-', '_')}\"",
     '        return f"{self.validacao}_{self.credor}"',
     AGR_UNIT),
    # O `-` de `KAM-028` nao casa o `_CODIGO` da *allowlist* de logs: o campo
    # cai **em silencio** e as linhas de arranque saem sem o que as identifica.
    # Foi o defeito real da primeira versao deste codigo, e e a mutacao que o
    # prende. Mata-a o `test_o_codigo_de_uma_adiada_cabe_no_error_code`.
    ('registo: a guarda do SBOM passa a comparar por subcadeia', AG_EGRESSO,
     """    elif not re.search(
        r"(?<![a-z0-9])" + re.escape(entrada.nome) + r"(?![a-z0-9])", nome
    ):
        return False""",
     "    elif entrada.nome not in nome:\n        return False",
     AGR_UNIT),
    # O `minion` e o `dominion` passam a ser bloqueados — e um gate que bloqueia
    # o que ninguem escolheu e um gate que alguem acaba por desligar (ADR-L001
    # §10). Mata-a o `test_a_fronteira_de_palavra_nao_apanha_quem_ninguem_escolheu`
    # e o teste de paridade com o `lint_arch`.
    ('registo: o limiar do SBOM passa a incluir a versao que ja e permitida', AG_EGRESSO,
     "    return esquerda < direita",
     "    return esquerda <= direita",
     AGR_UNIT),
    ('registo: uma versao ilegivel passa a contar como acima do limiar', AG_EGRESSO,
     "    if partes is None:\n        return True",
     "    if partes is None:\n        return False",
     AGR_UNIT),
    # Para um pacote que ja foi vector de ataque, «nao provado» trata-se como
    # «nao permitido» — a regra que o ADR-L001 §10 escreveu para as imagens sem
    # versao na tag. Com o `9999`, um `litellm` de versao ilegivel passa.
    ('registo: o esquema do registo deixa de fechar as chaves', AG_ESQUEMA,
     '    model_config = ConfigDict(extra="forbid", frozen=True)',
     '    model_config = ConfigDict(extra="ignore", frozen=True)',
     AGR_UNIT),
    # Um `subscricoes:` escrito em vez de `subscriptions:` dava uma vertical sem
    # subscricao nenhuma, **validada com sucesso**: a validacao (4) passava por
    # nao ter nada para rejeitar. E o `extra="forbid"` dos Detalhes Tecnicos.
    ('registo: o aviso deixa de distinguir a fonte em falta do problema real', AG_REGISTO,
     "            reais = [p for p in problemas if not isinstance(p, PorLigar)]",
     "            reais = []",
     AGR_UNIT),
    # **A reposicao do achado mais serio da revisao adversarial.** Com isto, no
    # dia em que o KAM-028 ligasse o catalogo, uma tool inexistente — ou uma que
    # exponha `tenant_id` ao modelo — passava a **aviso**, porque a linha
    # `tools: { modo: aviso }` sobreviveria ao credor: o mecanismo de adiamento
    # a engolir o defeito que a validacao existe para apanhar. Mata-a o
    # `test_o_aviso_cala_a_fonte_em_falta_e_nao_um_problema_real`.
    ('registo: um aviso que sobreviveu ao credor deixa de ser erro', AG_REGISTO,
     "            if not por_ligar:",
     "            if False:",
     AGR_UNIT),
    # Sem este erro, a frase «fechar um aviso e apagar uma linha» passa a ser
    # intencao e nao regra: a linha fica a adiar o que ja nao e adiavel, e e so
    # uma questao de tempo ate calar um defeito. E a disciplina do
    # `canon/extensoes.yaml`, onde uma declaracao que nenhuma superficie usa
    # falha o gate. Mata-a o `test_um_aviso_que_sobreviveu_ao_credor_e_erro`.
    ('registo: a largura das versoes do SBOM deixa de se igualar', AG_EGRESSO,
     "    largura = max(len(partes), len(entrada.limiar))",
     "    largura = min(len(partes), len(entrada.limiar))",
     AGR_UNIT),
    # A outra divergencia que a revisao mediu, no sentido contrario ao da
    # versao ilegivel: sem igualar as larguras **para cima**, um `litellm==1.83`
    # e bloqueado pela guarda e permitido pelo `lint_arch`. Mata-a o teste de
    # paridade, que chama o `versions.satisfies_floor` verdadeiro.
    #
    # **O `min` e nao o `len(entrada.limiar)`, e a diferenca ensina algo.** A
    # primeira versao desta mutacao punha `largura = len(entrada.limiar)` e
    # **sobreviveu** — nao por falta de teste, mas por ser *equivalente*: com o
    # limiar sempre mais longo ou igual, a conta da sobra fica negativa, o
    # `(0,) * -1` e vazio, e a comparacao de tuplos de comprimentos diferentes
    # da o mesmo resultado. Uma mutacao que nao pode mudar comportamento nao
    # prova nada; o `min` trunca mesmo.
    ('registo: o aviso deixa de exigir credor', AG_ESQUEMA,
     '''        if self.modo == "aviso" and self.credor is None:
            raise ValueError(
                "`modo: aviso` sem `credor`: a validacao fica desligada e ninguem a volta a ligar"
            )''',
     "        pass",
     AGR_UNIT),
    # Um atalho sem o ticket que o fecha nao e atalho: e uma validacao desligada
    # para sempre com ar de temporaria.
    # ---------------------------------------------------------------- KAM-030
    #
    # Vinte mutacoes, com prefixo `llm:` — o `tls:` tem vinte e seis e o
    # `idem:` dez, e um prefixo e o filtro do `db/mutacoes.py <python>
    # <excerto>`: misturar as series obrigava a correr as tres por cada volta.
    #
    # Cada uma apaga **uma** propriedade que um criterio nomeia. As quatro
    # primeiras custam mais do que dinheiro: todas elas deixam dados pessoais
    # sair de Angola, ou o custo de os mandar ficar por registar. **Dez morrem
    # na unidade** (`test_llm_*`), **cinco contra a base** — os dois `CHECK`, a
    # RLS da particao, o *trigger* e o `GRANT` por coluna nao se medem contra um
    # dicionario — e **cinco** nas suites de `tools/`.
    ('llm: o gate de destino autoriza em prod', AG_LLM_DESTINOS,
     "        if self.ambiente != AMBIENTE_PROD:\n            return\n",
     "        if True:\n            return\n",
     AGR_UNIT),
    # A mutacao central do criterio 8: sem o KAM-069 nao ha destino autorizado
    # nenhum, pelo que autorizar em `prod` e mandar conteudo de conversa para
    # fora de Angola sem notificacao da APD (ADR-008).
    ('llm: o gate so consulta o primeiro fornecedor', AG_LLM_CLIENTE,
     "            for fornecedor in alias.fornecedores:",
     "            for fornecedor in alias.fornecedores[:1]:",
     AGR_UNIT),
    # O *fallback* e do router do proxy e o cliente nao sabe qual fornecedor vai
    # servir. Autorizar so o de `ordem: 1` deixava o segundo receber os dados
    # **sem** o gate ter sido consultado por ele.
    ('llm: a recusa de destino deixa de escrever linha', AG_LLM_CLIENTE,
     "            self._metricas.contar(metricas_mod.METRICA_LLM_DESTINO_NEGADO)\n            self._falhou(alias, ctx, erro, inicio)",
     "            self._metricas.contar(metricas_mod.METRICA_LLM_DESTINO_NEGADO)",
     AGR_UNIT),
    # Uma transferencia recusada que nao deixa rasto e uma tentativa que a
    # `v_transfer_audit` do KAM-069 nunca vera, e o criterio 5 diz «cada chamada
    # grava 1 linha».
    ('llm: o orcamento reconhece-se pelo estado 400', AG_LLM_ERROS,
     "    if tipo == TIPO_ORCAMENTO:",
     "    if estado == 400:",
     AGR_UNIT),
    # E o que o bloco do ticket manda a letra, e **esta errado**: a versao
    # fixada responde 422 com `type: budget_exceeded`, e usa o 400 para «alias
    # repetido». Mapear pelo estado nunca disparava no orcamento e disparava num
    # erro de provisionamento (`docs/evidencia/KAM-030-litellm.md` §4).
    ('llm: o cache passa a tarifa de entrada', AG_LLM_PRECOS,
     "        + Decimal(tokens_cache) * preco.cache",
     "        + Decimal(tokens_cache) * preco.entrada",
     AGR_UNIT),
    ('llm: o custo perde o termo de saida', AG_LLM_PRECOS,
     "        + Decimal(tokens_out) * preco.saida",
     "        + Decimal(0) * preco.saida",
     AGR_UNIT),
    # As duas acima matam o numero do criterio 5 (0,00045) por caminhos
    # diferentes: a primeira cobra o cache dez vezes a mais, a segunda esquece a
    # saida. Uma formula testada num ponto so nao distinguia nenhuma delas.
    ('llm: sem preco o custo passa a zero', AG_LLM_PRECOS,
     "    if preco is None:\n        return None",
     "    if preco is None:\n        return Decimal(0)",
     AGR_UNIT),
    # Zero afirma que a chamada foi gratuita. Hoje **todas** as chamadas caem
    # aqui (o modelo e `por_decidir` ate o KAM-040 escolher), pelo que esta
    # mutacao poe o custo por tenant a zero e a parecer medido.
    # KAM-250: oito, cada uma apaga uma propriedade que um criterio nomeia. As
    # tres primeiras sao o criterio 3 (a repeticao nao reemite, e reemite quando
    # o cofre nao autentica); a quarta e o criterio 5 (o 400 medido ecoa oito
    # caracteres da chave); as quatro ultimas sao o criterio 4, e duas delas
    # mutam a **ligacao** e nao a funcao.
    ('llm: a repeticao reemite sem comparar o resumo', INFRA_LLM_CHAVES,
     '        if valor is not None and existente.get("token") == resumo_da_chave(valor):',
     "        if False:",
     AGR_UNIT),
    ('llm: uma chave que o cofre nao autentica fica', INFRA_LLM_CHAVES,
     '        if valor is not None and existente.get("token") == resumo_da_chave(valor):',
     "        if valor is not None:",
     AGR_UNIT),
    ('llm: o valor novo deixa de ir para o cofre', INFRA_LLM_CHAVES,
     "        valor = gerar_valor()\n        cofre.gravar(ref, valor)\n",
     "        valor = gerar_valor()\n",
     AGR_UNIT),
    ('llm: o erro do generate cita o corpo da resposta', INFRA_LLM_CHAVES,
     '                else "corpo omitido, porque pode ecoar a chave"',
     "                else str(resposta)",
     AGR_UNIT),
    ('llm: em prod sem token as chaves leem-se do ambiente', AG_LLM_COFRE,
     "    if ambiente not in AMBIENTES_COM_PROJECTO:",
     "    if True:",
     AGR_UNIT),
    ('llm: uma ausencia nao pede descarga nova', AG_LLM_COFRE,
     "            self._provedor.descartar_descarga()\n",
     "",
     AGR_UNIT),
    ('llm: a chave do tenant liga-se ao ambiente', AG_MAIN,
     "        chave_virtual=lambda tenant_id: ler_chave(",
     "        chave_virtual=lambda tenant_id: segredos.get(",
     AGR_UNIT),
    ('llm: a chave do screening liga-se ao ambiente', AG_MAIN,
     "            chave_virtual=lambda _tenant_id: ler_chave(",
     "            chave_virtual=lambda _tenant_id: segredos.get(",
     AGR_UNIT),
    ('llm: o gravador escreve qualquer familia', PY_SEGREDOS_ESCRITA,
     "        if familia not in self._familias:",
     "        if False:",
     PYCORE_UNIT),
    ('llm: o fornecedor que serviu assume-se o primeiro', AG_LLM_CLIENTE,
     "        if prefixo in prefixos:",
     "        if False:",
     AGR_UNIT),
    # Um registo de transferencia a apontar para o destino errado e pior do que
    # nao ter registo: diz que os dados foram para onde nao foram.
    ('llm: o registo que falha passa a levantar', AG_LLM_REGISTO,
     "    except Exception:  # noqa: BLE001 \u2014 ver o ponto 2 da nota do modulo\n        return False",
     "    except Exception:  # noqa: BLE001\n        raise",
     AGR_UNIT),
    # Levantar faz o turno falhar e o *job* voltar a fila, o que **repete a
    # chamada ao modelo**: segunda transferencia, segundo custo, e o mesmo
    # registo a falhar. A perda de uma linha e mais barata.
    ('llm: o tecto do cliente passa a ser o do alias', AG_LLM_CLIENTE,
     "TENTATIVAS_DO_PROXY: Final = 3",
     "TENTATIVAS_DO_PROXY: Final = 1",
     AGR_UNIT),
    # O cliente tem de esperar mais do que o proxy: com o tecto do alias, o
    # cliente desiste antes de o router poder comutar e o *fallback* do criterio
    # 6 nunca acontece.
    ('llm: o hash dos aliases passa a incluir os comentarios', TO_LLM_CONFIG,
     '        if not linha.lstrip().startswith("#")',
     '        if True',
     LLM_CONFIG),
    # O cabecalho gerado nomeia a `versao`: com os comentarios dentro do hash, a
    # versao entra, e «mudou o conteudo e nao a versao» deixa de se distinguir
    # de «mudou a versao» — o criterio 7 fica a nao verificar nada. Foi o
    # defeito da primeira versao deste mecanismo.
    ('llm: o nome do grupo ignora a ordem', TO_LLM_CONFIG,
     '    return alias if ordem == 1 else f"{alias}-fallback{ordem}"',
     '    return alias',
     LLM_CONFIG),
    # Com o mesmo nome nos dois, volta-se ao grupo unico com `simple-shuffle`
    # que **mediu 3 falhas em 20** (`docs/evidencia/KAM-030-litellm.md` §4).
    ('llm: o google passa a prefixo do proxy', TO_LLM_CONFIG,
     '    "google": "gemini",',
     '    "google": "google",',
     LLM_CONFIG),
    # Medido: `google/` da `BadRequestError` e o proxy recusa a configuracao no
    # arranque. O nome do subprocessador nao e o prefixo do LiteLLM.
    ('llm: o pip install dos Dockerfiles deixa de se ler', LA_MANIFESTS,
     "        for segmento in _SEPARADOR_DE_SHELL.split(corpo):",
     "        for segmento in []:",
     PIP_NA_BUILD),
    # Era o estado antes do KAM-030, e e a quarta clausula do criterio 1: um
    # `RUN pip install litellm==1.82.7` passava limpo.
    ('llm: o cosign volta a assumir sempre keyless', SC_COSIGN,
     "    if entrada.cosign_chave_publica:",
     "    if False:",
     COSIGN),
    # A assinatura do LiteLLM nao tem certificado: `--certificate-identity`
    # ficava com a cadeia vazia e `cosign verify` nao verificava identidade
    # nenhuma.
    ('llm: a confirmacao do arranque olha para a tabela e nao para as colunas', AG_LLM_REGISTO,
     "    f\"has_column_privilege('{TABELA}', '{coluna}', 'INSERT')\" for coluna in COLUNAS",
     "    f\"has_table_privilege('{TABELA}', 'INSERT') OR '{coluna}' IS NOT NULL\" for coluna in COLUNAS",
     AGR),
    # O `GRANT` da revisao `0023` e **por coluna**, e o
    # `has_table_privilege(..., 'INSERT')` devolve falso com privilegios de
    # coluna concedidos — pelo que esta mutacao faz o arranque recusar um papel
    # que tem tudo. Mata-se contra a base porque e o servidor que responde.
    ('llm: o CHECK do resultado deixa de ser fechado', REV23,
     "                CHECK (resultado IN ({RESULTADOS_SQL})),",
     "                CHECK (resultado IS NOT NULL),",
     AGR),
    ('llm: uma recusa de destino passa a poder levar custo', REV23,
     "                resultado <> 'destino_negado'\n                OR (tokens_in IS NULL",
     "                resultado IS NOT NULL\n                OR (tokens_in IS NULL",
     AGR),
    # Uma linha `destino_negado` com custo afirma que se pagou por uma chamada
    # que nunca saiu de Angola, e o somatorio por tenant passa a contar o que
    # nao houve.
    ('llm: a particao perde a RLS', REV23,
     '    rls.enable_tenant_rls("llm_call_log_default", schema=ESQUEMA)\n',
     '',
     AGR),
    # Para o *gate* 6 uma particao e uma tabela: sem `FORCE` na particao, um
    # `SELECT` dirigido a ela escapa a politica do pai.
    ('llm: o trigger de imutabilidade so prende o DELETE', REV23,
     "          BEFORE UPDATE OR DELETE ON {TABELA}",
     "          BEFORE DELETE ON {TABELA}",
     AGR),
    # Um `UPDATE` e precisamente o que faria desaparecer uma transferencia que
    # ja aconteceu.
    ('llm: o trigger volta para a particao e deixa de ser herdado', REV23,
     "          BEFORE UPDATE OR DELETE ON {TABELA}\n          FOR EACH ROW",
     "          BEFORE UPDATE OR DELETE ON {PARTICAO}\n          FOR EACH ROW",
     AGR),
    # Era a forma da primeira versao, e a revisao adversarial mostrou o que ela
    # custava: uma particao **nova** nascia sem *trigger*, e e isso que o *job*
    # da retencao (KAM-071) ia criar — um `UPDATE` do dono sobre a particao de
    # 2027 reescrevia registo de custo e fazia desaparecer transferencias.
    # Medido: no pai, uma particao nova **herda-o**.
    ('llm: o TRUNCATE deixa de ser recusado', REV23,
     "    op.execute(f\"ALTER TABLE {TABELA} ENABLE ALWAYS TRIGGER llm_call_log_sem_truncate\")",
     "    pass  # o trigger de TRUNCATE fica sem ENABLE ALWAYS",
     AGR),
    # O *trigger* de linha nao cobre o `TRUNCATE`, e a primeira versao desta
    # revisao nao tinha o de instrucao — por afirmar que uma tabela particionada
    # nao o aceita. Aceita, e mediu-se.
    # ---------------------------------------------------------------- KAM-032
    #
    # Vinte e tres mutacoes, com prefixo `cit:`. Cada uma apaga **uma** propriedade
    # que um criterio nomeia, e tres delas repoem defeitos que os testes deste
    # ticket apanharam — a quantidade sem vinculo ao `sku`, o intervalo do nome
    # nao reservado, e a comparacao em Kz em vez de centimos (o achado C1 do
    # KAM-139). Correm todas na `agr_unit`.
    ('cit: o dinheiro deixa de exigir vinculo ao sku', AG_VAL_VER,
     "    ligados = [f for f in casam if f.kind == \"price\" and f.sku and f.sku in linha.skus]",
     "    ligados = list(casam)",
     AGR_UNIT),
    # E o «produto errado com preco certo» que o ADR-007 assinala por extenso e
    # que o criterio 2 poe em segundo lugar na lista de falsos aceites.
    ('cit: a quantidade deixa de exigir vinculo ao sku', AG_VAL_VER,
     "                    _inteiro(f.value) == numero.valor\n                    and f.sku\n                    and f.sku in linha.skus\n",
     "                    _inteiro(f.value) == numero.valor\n",
     AGR_UNIT),
    # O defeito que o `test_qty_unbacked` apanhou: 7 unidades do SKU-100 eram
    # aceites porque 7 era o stock do SKU-500.
    ('cit: sob_consulta deixa de recusar qualquer numero', AG_VAL_VER,
     "        if sob_consulta:",
     "        if False:",
     AGR_UNIT),
    ('cit: a_partir_de passa a poder citar-se como preco fixo', AG_VAL_VER,
     "                and not _tem_a_partir_de(linha, numero)",
     "                and False",
     AGR_UNIT),
    # As duas acima sao o criterio 4, e cada uma por um lado: um preco publicado
    # como minimo apresentado como final, e um produto sem preco a receber um.
    ('cit: a percentagem passa a aceitar-se', AG_VAL_VER,
     '                erros.append(Erro("discount_unbacked"))',
     "                pass",
     AGR_UNIT),
    ('cit: o numero solto passa a aceitar-se', AG_VAL_VER,
     "                if numero.valor is None or (",
     "                if False and (",
     AGR_UNIT),
    # KAM-284: a linha mudou com o vinculo da entidade e da referencia, e a
    # mutacao com ela. O que se mede e o mesmo.
    ('cit: a entidade e a referencia deixam de se vincular ao rotulo', AG_VAL_VER,
     '        if not inicio.startswith(f"{sem_acento(rotulo)}:"):\n            continue',
     "        if False:\n            continue",
     AGR_UNIT),
    # Sem o rotulo, a entidade e a referencia trocadas de linha passavam a
    # camada 2: o numero certo no sitio errado.
    ('cit: a referencia passa a sair sem grupos de tres', AG_VAL_REND,
     '        mostrado = valor if kind == "payment_entity" else referencia_display(valor)',
     "        mostrado = valor",
     AGR_UNIT),
    ('eventos_agr: a referencia deixa de esperar pela encomenda', AG_EVT_CONSUMO,
     "            if da_referencia and handlers.referencia_adiada(envelope, encomenda):",
     "            if False:",
     AGR_UNIT),
    # O COM e o AGR leem o mesmo evento em filas independentes: sem isto, a
    # referencia de uma encomenda que o COM ainda nao passou a
    # `aguarda_pagamento` saia na mesma.
    # KAM-343, decisao M1: so a recusa e o silencio do dono falam com o cliente.
    ('eventos_agr: qualquer cancelamento passa a falar ao cliente', AG_EVT_HANDLERS,
     '    return motivos is not None and envelope.payload.get("motivo") not in motivos',
     '    return False', AGR_UNIT),
    ('eventos_agr: a referencia de uma encomenda ja paga sai na mesma', AG_EVT_HANDLERS,
     "        encomenda.estado != ESTADO_A_PAGAR\n        or encomenda.cobranca is None",
     "        encomenda.cobranca is None",
     AGR_UNIT),
    ('eventos_agr: a referencia de outra tentativa sai na mesma', AG_EVT_HANDLERS,
     "        or not e_a_cobranca_do_evento(envelope, encomenda)\n",
     "",
     AGR_UNIT),
    # Um evento da tentativa anterior re-entregue tarde mandava a referencia da
    # nova, e o evento da nova mandava-a outra vez: dois avisos.
    ('eventos_agr: a referencia de prazo passado sai na mesma', AG_EVT_HANDLERS,
     "        or not _ainda_paga(encomenda.cobranca, encomenda.lido_em)\n",
     "",
     AGR_UNIT),
    ('eventos_agr: o pendente de confirmacao volta a adiar a referencia', AG_EVT_HANDLERS,
     'ESTADOS_ANTES_DE_PAGAR: Final = ("criada", "expirada")',
     'ESTADOS_ANTES_DE_PAGAR: Final = ("criada", "pendente_confirmacao")',
     AGR_UNIT),
    ('eventos_agr: o contacto que falha volta a subir do entregar', AG_EVT_CONSUMO,
     "            except Exception as erro:\n                return await self._falhou(consumidor, envelope, entrega, erro)\n        try:\n            contact_id = await",
     "            except ZeroDivisionError as erro:\n                return await self._falhou(consumidor, envelope, entrega, erro)\n        try:\n            contact_id = await",
     AGR_UNIT),
    ('eventos_agr: o template volta a levar o ponto do tipo', AG_EVT_HANDLERS,
     '    return tipo.replace(".", "_")',
     "    return tipo",
     AGR_UNIT),
    ('eventos_agr: a referencia deixa de passar a camada 2', AG_EVT_HANDLERS,
     "    if not validar(texto, facts).ok:\n        raise ReferenciaRecusada(\"numero_sem_fact\")\n    return texto, parametros",
     "    return texto, parametros",
     AGR_UNIT),
    ('eventos_agr: a referencia passa a ler-se do payload', AG_EVT_CONSUMO,
     "            contact_id = lida.contact_id",
     "            contact_id = handlers.contacto_do_evento(envelope, self._contactos)",
     AGR_UNIT),
    # KAM-284, o circuito com o AGR contra a base (criterios 4 e 5): matam-nas os
    # dois ensaios de `db/tests_encomendas/test_referencia_ao_cliente.py`. Na
    # base falsa do AGR o duplicado decide-se pelo duplo; so a marca real o mede.
    ('eventos_agr: o evento repetido volta a avisar o cliente', NU_CONSUMO,
     "        if (0 if marca.contagem is None else marca.contagem) == 0:",
     "        if False:",
     "tests_encomendas"),
    # A cobranca de outra encomenda do mesmo tenant: a primeira linha do
    # `LEFT JOIN` deixa de ser a desta encomenda.
    ('referencia ao cliente: a cobranca le-se sem ser a da encomenda', COM_REFERENCIA,
     "           ON c.tenant_id = o.tenant_id AND c.order_id = o.id",
     "           ON c.tenant_id = o.tenant_id",
     "tests_encomendas"),
    # A tentativa anterior, `falhada` e com outros numeros, passa a contar.
    ('referencia ao cliente: a cobranca falhada conta como a emitida', COM_REFERENCIA,
     "          AND c.estado = 'emitida' AND (c.referencia IS NOT NULL OR c.provider = 'manual')",
     "          AND (c.referencia IS NOT NULL OR c.provider = 'manual')",
     "tests_encomendas"),
    ('referencia ao cliente: a entidade le-se de outra conta do tenant', COM_REFERENCIA,
     "           ON a.tenant_id = c.tenant_id AND a.id = c.account_id",
     "           ON a.tenant_id = c.tenant_id",
     "tests_encomendas"),
    # O `outro` e o saco *fail-closed* do extractor: sem esta regra, tudo o que
    # ele nao reconhece passa — e e exactamente o que ele nao reconhece que
    # ninguem olhou.
    ('cit: um valor que coincide com um total dispensa o vinculo sempre', AG_VAL_VER,
     '        if any(f.kind == "total" for f in casam) and not fala_de_produto:',
     "        if casam:",
     AGR_UNIT),
    # O criterio 3: um total somado pelo modelo falha porque nao e *fact*. Com
    # esta mutacao qualquer valor que exista em qualquer *fact* passa.
    ('cit: a data compara-se so pela forma completa', AG_VAL_REND,
     '        datahora_display(iso_utc),\n        f"{quando:%d/%m/%Y}",',
     "        datahora_display(iso_utc),",
     AGR_UNIT),
    # O extractor parte «14/11/2026 as 14h30» em dois achados: sem as formas
    # parciais, o texto do proprio *renderer* da `datetime_unbacked` duas vezes.
    ('cit: a virgula de tres digitos passa a decimal', AG_VAL_NORM,
     '        if len(cauda) == 3 and cauda.isdigit() and not com_multiplicador:',
     '        if False:',
     AGR_UNIT),
    # `12,500` passava a valer 12,5 Kz: o formato 4 do criterio 1, lido com um
    # factor de mil de diferenca.
    ('cit: o valor compara-se em Kz e nao em centimos', AG_VAL_NORM,
     "        total = (inteiro * CENTIMOS_POR_KZ + centimos) * escala",
     "        total = (inteiro + centimos) * escala",
     AGR_UNIT),
    # **E o achado C1 do KAM-139 reposto**: o *fact* vem do `search_catalog` em
    # `preco_minor`, e comparar a fala em Kz com centimos falha sempre, por um
    # factor de cem. Esteve errado no desenho ate alguem o medir.
    ('cit: a moeda estrangeira passa a aceitar-se', AG_VAL_NORM,
     "            raise MoedaEstrangeiraError(",
     "            pass\n        elif False:\n            raise MoedaEstrangeiraError(",
     AGR_UNIT),
    ('cit: um bloco text passa a levar digitos', AG_VAL_REND,
     "            if _DIGITO.search(texto) or any(\n                linha.numeros for linha in extrair(texto)\n            ):",
     "            if False:",
     AGR_UNIT),
    # A camada 1 deixa de ser camada: o modelo volta a escrever numeros em
    # prosa, e a garantia passa a depender so da rede de seguranca.
    ('cit: um nome com preco dentro passa a renderizar', AG_VAL_REND,
     "        if _PRECO_NO_NOME.search(self.nome):",
     "        if False:",
     AGR_UNIT),
    # O que a reserva do intervalo do nome abre, e que esta guarda fecha: um
    # nome escrito pela PME como «Camisa 99 999 Kz» citava um preco sem *fact*.
    # KAM-358 («Esconder os dois»): o `sku` ja nao vai no texto, vai no vinculo.
    # Sem ele, ou com o `sku` errado, a linha do preco tem de recusar.
    ('cit: o item deixa de entregar o vinculo do sku', AG_VAL_REND,
     '            vinculos.append((linhas[-1], bloco["sku"]))',
     '            vinculos.append((linhas[-1], ""))',
     AGR_UNIT),
    ('cit: a camada 2 ignora o vinculo do renderer', AG_VAL_VER,
     "        if extra:",
     "        if False:",
     AGR_UNIT),
    # O §6.3 do `docs/tecnica/05`: «resposta com `sku` ausente e rejeitada».
    ('cit: os botoes passam a entrar no corpo da mensagem', AG_VAL_REND,
     '        texto="\\n".join(linhas),\n        botoes=tuple(botoes),',
     '        texto="\\n".join(linhas + botoes),\n        botoes=tuple(botoes),',
     AGR_UNIT),
    # Um `confirm:c_77` no corpo da mensagem da `number_unbacked`: o *renderer*
    # a falhar o seu proprio validador.
    ('cit: a apresentacao passa a ser em UTC', AG_VAL_REND,
     'LUANDA: Final = datetime.timezone(datetime.timedelta(hours=1), "WAT")',
     'LUANDA: Final = datetime.timezone(datetime.timedelta(hours=0), "WAT")',
     AGR_UNIT),
    # Datas e horas em UTC na apresentacao: uma marcacao das 14h30 mostrada como
    # 13h30 ao cliente.
    # ---- Quatro que a revisao adversarial notou em falta (ANALISE-33, achado 17)
    #
    # Nenhuma propriedade delicada deste ticket deve ficar sem mutacao. Estas
    # quatro fechavam: o unico veredicto dos sete sem mutacao, a separacao por
    # `kind` que o §9.2 nomeia como mitigacao, a garantia **estrutural** do
    # criterio 5 (que estava garantida por **ausencia**, e uma prova por mutacao
    # nao ve uma ausencia a menos que alguem a mute para dentro), e os centimos
    # da apresentacao.
    ('cit: o nome deixa de se vincular ao sku', AG_VAL_VER,
     "        if not possiveis or possiveis.isdisjoint(linha.skus):",
     "        if False:",
     AGR_UNIT),
    # O `name_sku_mismatch` era o unico dos sete veredictos sem mutacao, e e
    # metade da familia 3 do criterio 2 — «nome que resolve para outro `sku`».
    ('cit: o stock passa a sustentar um preco', AG_VAL_VER,
     'MONEY_KINDS: Final = ("price", "total", "quote_price")',
     'MONEY_KINDS: Final = ("price", "total", "quote_price", "stock")',
     AGR_UNIT),
    # ---- KAM-123 (Orcamento expresso). As quatro primeiras sao do validador, das
    # regras e do no `confirm` (suite `agr_unit`, `services/agr/tests/
    # test_orcamento.py`); as tres ultimas sao do SQL na ToolLayer, e quem as
    # mata e o `db/tests_agr/test_quote_requests.py`.
    #
    # Um `quote_price` sustenta uma linha com dois `sku`:
    # `test_um_quote_price_so_sustenta_uma_linha_de_um_produto_so`.
    ('orc: o quote_price sustenta uma linha de dois sku', AG_VAL_VER,
     'if len(set(linha.skus)) != 1 or not any(',
     'if not any(',
     AGR_UNIT),
    # «dez por cento de sinal» chega ao cliente:
    # `test_as_condicoes_recusam_numeros_injeccao_e_tamanho`.
    ('orc: as condicoes aceitam numeros por extenso', AG_ORC_REGRAS,
     '        or _tem_numero_por_extenso(limpo)\n',
     '',
     AGR_UNIT),
    # «120 50» le-se 12 050 Kz: `test_o_ambiguo_e_o_composto_recusam_sem_adivinhar`.
    ('orc: o parser aceita grupos mal formados', AG_ORC_REGRAS,
     '    if grupos and not _bem_formado(grupos[0], tem_multiplicador):',
     '    if False:',
     AGR_UNIT),
    # Um envio que falhou deixa de se repetir com o mesmo botao:
    # `test_um_envio_que_falhou_repete_com_o_mesmo_botao`.
    ('orc: o confirm deixa de repetir o envio', AG_DONO_NOS,
     'if desfecho in (accoes.CONFIRMADA, accoes.JA_CONFIRMADA):',
     'if desfecho == accoes.CONFIRMADA:',
     AGR_UNIT),
    # O botao de um valor anterior envia o valor novo:
    # `test_o_botao_de_um_valor_anterior_nao_envia_o_valor_novo`.
    ('orc: o botao antigo envia o valor novo', AG_TLS_ORC,
     'if linha[0] != regras.RESPONDIDO or _marca(linha[7]) != marca:',
     'if linha[0] != regras.RESPONDIDO:',
     "tests_agr"),
    # Duas mensagens concorrentes dao dois pedidos:
    # `test_duas_mensagens_concorrentes_dao_um_pedido`.
    ('orc: o pedido perde a tranca', AG_TLS_ORC,
     '        cursor.execute(SQL_TRANCA, (f"{tenant_id}|{contact_id}|{sku}",))\n',
     '',
     "tests_agr"),
    # Um `sku` inventado ou de outro tenant vira pedido:
    # `test_fora_do_catalogo_ou_com_preco_publicado_nao_ha_pedido`.
    ('orc: o pedido aceita um sku fora do catalogo', AG_TLS_ORC,
     '            raise OrcamentoRecusadoError(FORA_DO_CATALOGO)',
     '            pass',
     "tests_agr"),
    # ---- KAM-221 (o envio do Orcamento expresso). As cinco primeiras sao do
    # SQL na ToolLayer e morrem no `db/tests_agr/test_quote_requests.py`; as
    # quatro seguintes sao da ligacao, e morrem no `services/agr/tests/
    # test_orcamento.py`; as tres seguintes sao do envio pela resposta, e morrem
    # no `services/agr/tests/test_pela_resposta.py`; as seis ultimas sao do
    # *template* da revisao `0076` e da corrida da margem, e morrem no
    # `test_pela_resposta.py`, no `db/tests_agr/` e no `resposta.test.ts`. O `_registar` continua a reler a linha, e ja nao ha
    # ensaio que o distinga: a tranca do envio impede a mudanca que ele apanhava.
    #
    # O Outbound volta para dentro da transaccao: outra sessao ja nao tranca a
    # linha com `NOWAIT` (`test_no_instante_do_envio_a_linha_nao_esta_trancada`).
    ('orc: o outbound volta a correr dentro da transaccao', AG_TLS_ORC,
     '            preparado = _preparar(quote_id, linha, agora)\n'
     '        desfecho = _notificar(porta, tenant_id, preparado, f"orcamento:{quote_id}:{preparado.marca}")',
     '            preparado = _preparar(quote_id, linha, agora)\n'
     '            desfecho = _notificar(porta, tenant_id, preparado, f"orcamento:{quote_id}:{preparado.marca}")',
     "tests_agr"),
    # Um cancelamento deixa de esperar pela proposta que esta a sair, e o
    # pedido fica `cancelado` com a proposta no cliente (achado 1 da revisao):
    # `test_um_cancelamento_durante_o_envio_espera_e_nao_cancela`.
    ('orc: o cancelamento deixa de esperar pelo envio', AG_TLS_ORC,
     '        cursor.execute(SQL_ESPERAR_PELO_ENVIO, (_chave_do_envio(quote_id),))\n'
     '        cursor.execute(SQL_CANCELAR',
     '        cursor.execute(SQL_CANCELAR',
     "tests_agr"),
    # Uma correccao deixa de esperar, e muda a resposta que esta a sair:
    # `test_uma_correccao_durante_o_envio_espera_e_encontra_fechado`.
    ('orc: a correccao deixa de esperar pelo envio', AG_TLS_ORC,
     '        cursor.execute(SQL_ESPERAR_PELO_ENVIO, (_chave_do_envio(quote_id),))\n'
     '        cursor.execute(SQL_TRANCAR_PEDIDO',
     '        cursor.execute(SQL_TRANCAR_PEDIDO',
     "tests_agr"),
    # A expiracao da janela volta a ser do tenant inteiro:
    # `test_a_mensagem_de_um_cliente_nao_expira_as_de_outro`.
    ('orc: a janela expira as propostas de todos os clientes', AG_TLS_ORC,
     'cursor.execute(SQL_EXPIRAR_DO_CONTACTO, (tenant_id, contact_id, hoje))',
     'cursor.execute(SQL_EXPIRAR, (tenant_id, hoje))',
     "tests_agr"),
    # A mensagem das 24 h ganha uma chave por volta, e sai em cada uma:
    # `test_a_volta_seguinte_repete_a_mesma_chave`.
    ('orc: a mensagem das 24 h muda de chave em cada volta', AG_TLS_ORC,
     'chave=f"orcamento:{qid}:sem_resposta",',
     'chave=f"orcamento:{qid}:sem_resposta:{agora.isoformat()}",',
     "tests_agr"),
    # O `__main__` deixa de ligar a libertacao ao turno:
    # `test_o_executor_recebe_o_libertar_da_mesma_porta_do_envio`.
    ('orc: o __main__ deixa de libertar a janela', AG_MAIN,
     '            portas_do_grafo["orcamentos"].libertar,\n',
     '',
     AGR_UNIT),
    # KAM-368: o `__main__` deixa de entregar os avisos retidos quando o dono
    # escreve: `test_o_executor_recebe_o_libertar_da_mesma_porta_do_envio`.
    ('pm: o __main__ deixa de entregar os avisos quando o dono volta', AG_MAIN,
     '            portas_do_grafo["pagamentos_manuais"].ao_dono_escrever,\n',
     '',
     AGR_UNIT),
    # O turno deixa de chamar a libertacao:
    # `test_a_mensagem_liberta_dentro_da_tranca_e_antes_do_grafo`.
    ('orc: o turno deixa de libertar a janela', AG_TURNO,
     '                    await self._cliente_escreveu(base)\n'
     '                    resto, janela, textos =',
     '                    resto, janela, textos =',
     AGR_UNIT),
    # Uma imagem volta a correr sobre a frase do turno anterior, e soma outra vez no carrinho:
    # `test_pede_se_por_escrito_e_o_carrinho_fica_como_estava` (KAM-481).
    ('agr: uma mensagem sem texto volta a repetir a frase anterior', AG_TURNO,
     '                            estado["input_kind"] = ENTRADA_SEM_TEXTO\n',
     '                            pass\n',
     AGR_UNIT),
    # `test_uma_reaccao_e_um_autocolante_contam_se_e_nao_se_respondem`.
    ('agr: um autocolante passa a ter resposta', AG_TURNO,
     'TIPOS_IGNORADOS = ("reaction", "sticker")',
     'TIPOS_IGNORADOS = ("reaction",)',
     AGR_UNIT),
    # `test_um_texto_no_mesmo_lote_decide_ele`.
    ('agr: a imagem que vem antes do texto volta a decidir o turno', AG_TURNO,
     '                        base = next((i for i in por_responder if i.message_id), por_responder[0])\n',
     '                        base = resto[0]\n',
     AGR_UNIT),
    # `test_a_localizacao_continua_a_servir_de_morada`: o achado grave da revisao do KAM-481.
    ('agr: a localizacao deixa de servir de morada', AG_TURNO,
     'invocacao.type in ("interactive", "audio", "location"):',
     'invocacao.type in ("interactive", "audio"):',
     AGR_UNIT),
    # `test_depois_de_uma_imagem_a_zona_escrita_ainda_se_percebe`.
    ('agr: uma imagem retira a pergunta da entrega', AG_VEN_ENVIO,
     '        return {**resposta, **com_a_pergunta_de_pe(estado), **acerto}\n',
     '        return {**resposta, **acerto}\n',
     AGR_UNIT),
    # `test_a_legenda_e_o_texto_do_turno` (KAM-384).
    ('agr: a legenda de uma imagem deixa de ser texto', AG_ESTADO,
     '"text" if invocacao.message_id is not None else tipo_de_entrada(invocacao.type)',
     'tipo_de_entrada(invocacao.type)',
     AGR_UNIT),
    # `test_sem_legenda_nao_repete_a_frase_antiga_e_oferece_dois_toques`.
    ('agr: a imagem guardada volta a ter a resposta de quem nao a recebeu', AG_VEN_ENVIO,
     '    if not estado.get("asset_id"):\n',
     '    if True:\n',
     AGR_UNIT),
    # `test_da_uma_so_resposta_ate_o_cliente_dizer_outra_coisa`.
    ('agr: um album volta a dar uma resposta por fotografia', AG_TURNO,
     'INTERVALO_DO_ALBUM_S: Final = 30.0',
     'INTERVALO_DO_ALBUM_S: Final = -1.0',
     AGR_UNIT),
    # `test_a_primeira_que_morreu_a_meio_nao_cala_a_seguinte`.
    ('agr: uma fotografia sem resposta entregue cala a seguinte', AG_TURNO,
     '            and (not foto.next or bool(foto.interrupts))\n',
     '',
     AGR_UNIT),
    # `test_paga_ou_entregue_a_imagem_ja_nao_fala_de_pagamento` (KAM-508).
    ('agr: a venda paga continua por pagar na conversa', AG_VEN_ENCOMENDAS,
     '    return {} if por_pagar else {"stage": "done"}\n',
     '    return {}\n',
     AGR_UNIT),
    # `test_por_pagar_vencida_ou_sem_se_saber_continua` (KAM-508).
    ('agr: um pedido por pagar da-se por pago', AG_VEN_ENCOMENDAS,
     '    por_pagar = any(e.estado in ESTADOS_POR_PAGAR and e.entrega is None for e in lidas)\n',
     '    por_pagar = False\n',
     AGR_UNIT),
    # A libertacao perde o prazo, e um Outbound pendurado prende o turno:
    # `test_uma_libertacao_pendurada_nao_prende_o_turno`.
    ('orc: a libertacao perde o prazo', AG_TURNO,
     '            await asyncio.wait_for(\n'
     '                self._ao_cliente_escrever(invocacao), PRAZO_DA_LIBERTACAO_S\n'
     '            )',
     '            await self._ao_cliente_escrever(invocacao)',
     AGR_UNIT),
    # Uma mensagem do dono abre uma ligacao e liberta:
    # `test_o_dono_nao_abre_ligacao_e_o_cliente_abre_e_fecha_uma`.
    ('orc: a porta liberta pela mensagem do dono', AG_ORC_PORTA,
     'if getattr(invocacao, "persona", None) != PERSONA_CLIENTE:',
     'if False:',
     AGR_UNIT),
    # O envio real pela resposta do KAM-224 (`eventos/pela_resposta.py`). Sem a
    # margem, uma janela que fecha daqui a quatro minutos manda texto livre que o
    # `worker-canal` ja pode recusar: `test_a_janela_dentro_da_margem_conta_como_fechada`.
    ('orc: a escolha da janela perde a margem', AG_PELA_RESPOSTA,
     '    return expira - margem > agora',
     '    return expira > agora',
     AGR_UNIT),
    # Sem o modo, a proposta vai a uma conversa com um humano e o `PreSendGuard`
    # recusa-a depois de o pedido ficar `enviado`:
    # `test_uma_conversa_fora_do_modo_bot_nao_envia`.
    ('orc: a escolha da janela ignora o modo', AG_PELA_RESPOSTA,
     '            if linha is None or linha[1] != MODO_DO_BOT:',
     '            if linha is None:',
     AGR_UNIT),
    # O `main()` volta ao `OutboundPorLigar`, e nenhuma proposta sai:
    # `test_a_porta_dos_orcamentos_sai_pela_resposta`.
    ('orc: o __main__ deixa a proposta por ligar', AG_MAIN,
     '            saida=NotificacaoPelaResposta(ligar_para_saida),\n',
     '            saida=None,\n',
     AGR_UNIT),
    # Com a janela fechada, a porta grava texto livre que o `Saida` recusa:
    # `test_a_janela_fechada_ou_nunca_aberta_grava_o_template_com_os_valores`.
    ('orc: a janela fechada grava texto livre', AG_PELA_RESPOSTA,
     '                template=notificacao.template,\n'
     '                parametros=notificacao.parametros,\n',
     '',
     AGR_UNIT),
    # O consumidor deixa de montar o corpo de *template*, e a proposta sai como
    # texto com a janela fechada: «uma resposta de template sai como template».
    ('resposta: o template sai como texto', RESPOSTA_EFEITO,
     '    r.template !== null\n',
     '    false\n',
     SAIDA),
    # A reemissao com a janela aberta: o texto ainda pode sair, e o cliente
    # recebe os dois (`test_uma_proposta_entregue_recente_ou_com_a_janela_aberta_nao_se_reemite`).
    ('orc: a reemissao ignora a janela aberta', AG_TLS_ORC,
     '"AND c.mode = %s AND (c.window_expires_at IS NULL OR c.window_expires_at <= %s) "',
     '"AND c.mode = %s AND (true OR c.window_expires_at <= %s) "',
     "tests_agr"),
    # A reemissao em cada volta: `test_a_corrida_da_margem_reemite_com_o_template_uma_vez`.
    ('orc: a reemissao repete-se em cada volta', AG_TLS_ORC,
     '"WHERE t.tenant_id = r.tenant_id AND t.chave = r.chave || \':template\') "',
     '"WHERE false) "',
     "tests_agr"),
    # A libertacao esquece as reemitidas, e o valor nunca sai:
    # `test_depois_da_reemissao_o_valor_sai_quando_o_cliente_escreve_uma_vez`.
    ('orc: a libertacao esquece as reemitidas', AG_TLS_ORC,
     '    for quote_id, chave in reemitidas:\n',
     '    for quote_id, chave in ():\n',
     "tests_agr"),
    # Parametros sem *template*, e o consumidor nao sabe montar o corpo:
    # `test_as_tres_restricoes_recusam`.
    ('rev0076: parametros sem template', REV76,
     'CHECK (template_nome IS NOT NULL OR cardinality(template_parametros) = 0)',
     'CHECK (true)',
     "tests_agr"),
    # ---- KAM-224 (a saida do AGR). As duas primeiras sao do produtor, e quem as
    # mata e a `agr_unit` (`services/agr/tests/test_saida.py`); a terceira e do
    # SQL contra a base (`db/tests_agr/test_agent_replies.py`); as tres ultimas
    # sao dos consumidores (suite `tests_outbound`, `tests/resposta.test.ts`).
    #
    # Sem o `ON CONFLICT`, o turno repetido insere e emite outra vez:
    # `test_um_turno_repetido_nao_insere_nem_emite`.
    ('saida: o turno repetido emite outra vez', AG_SAIDA,
     '    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s) "\n'
     '    "ON CONFLICT (tenant_id, chave) DO NOTHING RETURNING reply_id"',
     '    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s) "\n'
     '    "RETURNING reply_id"',
     AGR_UNIT),
    # Sem o inicio do turno, a guarda do KAM-018 recusa todos os envios do bot
    # (`sem_turno`): `test_o_grafo_ve_o_inicio_e_depois_do_turno_ja_nao`.
    ('saida: o turno deixa de por o inicio', AG_TURNO,
     '                marca_do_inicio = INICIO_DO_TURNO.set(\n'
     '                    datetime.datetime.now(datetime.UTC)\n'
     '                )\n',
     '',
     AGR_UNIT),
    # Contra a base, o mesmo `ON CONFLICT` a menos parte o turno repetido com
    # `23505`: `test_o_turno_repetido_tres_vezes_continua_a_dar_uma`.
    ('saida: a base recebe o turno repetido', AG_SAIDA,
     '    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s) "\n'
     '    "ON CONFLICT (tenant_id, chave) DO NOTHING RETURNING reply_id"',
     '    "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s) "\n'
     '    "RETURNING reply_id"',
     "tests_agr"),
    # A resposta do painel sai pelo WhatsApp:
    # «uma resposta do painel não sai pelo WhatsApp, nem se lê».
    ('resposta: o outbound aplica o canal do painel', RESPOSTA_EFEITO,
     '    if (payload.canal !== "whatsapp") {\n'
     '      opcoes.aoTratar?.("de_outro_canal");\n'
     '      return;\n'
     '    }\n'
     '    const resposta = await respostaParaEnviar',
     '    const resposta = await respostaParaEnviar',
     SAIDA),
    # KAM-227: o reenvio repete a chave do turno, e o `Saida` nunca o envia:
    # «uma chave repetida cuja linha ficou queued, failed ou sem linha reenvia
    # uma vez, pela chave derivada (KAM-227)». O KAM-246 passou o reenvio a
    # `reenviar`, partilhada com o da imagem: a linha mutada e a chamada.
    ('resposta: o reenvio usa a chave do turno', RESPOSTA_EFEITO,
     '      return reenviar(bd, enviar, { ...pedido, idempotencyKey: chaveDoReenvio(pedido.idempotencyKey) });',
     '      return reenviar(bd, enviar, pedido);',
     SAIDA),
    # KAM-505: «a pergunta da morada sai como texto, e o botão da localização a seguir».
    ('resposta: a pergunta da morada volta para dentro do botao', RESPOSTA_EFEITO,
     '          ? { tipo: "texto", texto: r.texto }\n',
     '          ? { tipo: r.pedeLocalizacao ? "localizacao" : "texto", texto: r.texto }\n',
     SAIDA),
    # KAM-505: «um erro no envio do botão da localização não desfaz a entrega da pergunta».
    ('resposta: um erro do botao da localizacao desfaz a entrega', RESPOSTA_EFEITO,
     '    if (erro instanceof Error) motivo = erro.name;\n',
     '    throw erro;\n',
     SAIDA),
    # KAM-227: o token e o do primeiro canal do tenant, e nao o do pedido:
    # «um canal que não é o do pedido não serve: sem_canal».
    ('resposta: a credencial ignora o canal do pedido', RESPOSTA_CREDENCIAL,
     '   WHERE tenant_id = $1 AND id = $2 AND phone_number_id = $3`;',
     '   WHERE tenant_id = $1 AND $2::text IS NOT NULL AND $3::text IS NOT NULL`;',
     SAIDA),
    # Um canal desconhecido cai no WhatsApp:
    # «recusa um canal desconhecido, e não o trata como WhatsApp».
    ('resposta: o canal desconhecido passa', RESPOSTA_CONTRATO,
     '  if (!(CANAIS_DA_RESPOSTA as readonly unknown[]).includes(canal)) {\n'
     '    throw new RespostaInvalidaError("canal desconhecido");\n'
     '  }\n',
     '',
     SAIDA),
    # O Saida corre sem o tenant, e a RLS `FORCE` da `outbound_messages` nao lhe
    # deixa ver a janela: «cada instrução do Saida corre numa transacção sua,
    # com o tenant local, e nunca de sessão».
    ('resposta: o Saida corre sem o tenant', RESPOSTA_ENVIO,
     '      const bd = comTenantPorInstrucao(ligacao, pedido.tenantId);\n',
     '      const bd = ligacao;\n',
     SAIDA),
    # KAM-462. Os limites de tempo do envio, e o que impede que eles repitam uma
    # mensagem: grupo «o envio tem fim (KAM-462)».
    ('envio: o consumidor deixa de ter limite por uma tranca', 'packages/core-ts/src/ligacoes_pg.ts',
     '  lock_timeout: 5_000,\n', '  lock_timeout: 0,\n', SAIDA),
    ('envio: a tranca da conversa perde o prazo proprio', MO_TRANCAR,
     '    await cliente.query(SQL_PRAZO_DA_CONVERSA, [String(esperaMs), String(esperaMs + FOLGA_DA_INSTRUCAO_MS)]);\n',
     '', SAIDA),
    ('envio: o prazo da conversa fica para as outras trancas', MO_TRANCAR,
     '    await cliente.query(SQL_REPOR_A_TRANCA);\n', '', SAIDA),
    ('envio: a guarda perde o prazo da conversa', RESPOSTA_ENVIO,
     '{ esperaPelaConversaMs: o.esperaPelaConversaMs }', '{}', SAIDA),
    # KAM-466: a entrada e o HND.
    ('esperas: a entrada deixa de ter limite por uma tranca', 'packages/core-ts/src/ligacoes_pg.ts',
     '  lock_timeout: LIMITES_DE_UMA_INSTRUCAO.lock_timeout,\n', '  lock_timeout: 0,\n', "tests_modos"),
    # KAM-539: os servidores que respondem a pedidos. Tiram-se os limites em cada `server.ts`, e nao em
    # `ligacoes_pg.ts`: estas suites correm os servicos sobre o `dist` do `core-ts`, que ninguem refaz depois
    # de mutar. Os valores prende-os o `ligacoes_pg.test.ts`. Os do `com` estao em «encomendas em simultaneo».
    ('esperas: o aviso do facilitador preso le-se como defeito', 'services/pay/src/app.ts',
     'if (eBaseOcupada(erro)) {', 'if (false) {', "tests_integracao"),
    ('esperas: os avisos do facilitador perdem os limites', 'services/pay/src/server.ts',
     '  ...LIMITES_DE_UM_PEDIDO,\n  application_name: "pay:hooks"', '  application_name: "pay:hooks"',
     "tests_integracao"),
    ('esperas: o painel e o registo perdem os limites', 'services/onboarding-web/src/server.ts',
     '    ...limites,\n', '', "tests_integracao"),
    ('esperas: o segundo toque no painel desiste antes do primeiro acabar', 'packages/core-ts/src/ligacoes_pg.ts',
     '  lock_timeout: 30_000,\n  statement_timeout: 35_000,\n', '', "tests_lote"),
    # KAM-466, revisao: o que a repeticao tardia nao pode fazer.
    ('esperas: a conversa presa volta a ter o prazo inteiro', MO_TRANCAR,
     'this.#presas.has(chave) ? this.#curtaMs : this.#esperaMs', 'this.#esperaMs', "tests_modos"),
    ('esperas: o resolvido com a conversa presa perde-se', 'packages/core-ts/src/modos/ligacao.ts',
     '        await d.aoNaoResolver({ tenantId, handoffId: e.handoffId, externalId: e.externalId });\n', '', "tests_modos"),
    ('esperas: o colega recebe o que o cliente escreveu antes da passagem', MO_SQL,
     " AND m.criado_at > h.opened_at\n", "\n", "tests_modos"),
    ('esperas: o PARAR tardio passa por cima do Continuar', CS_SQL,
     "AND d.accepted AND d.registado_em > p.registado_em)", "AND false)", SAIDA),
    ('esperas: o PARAR tardio passa por cima de quem pediu uma pessoa', CS_SQL,
     "AND h.status <> 'cancelled' AND h.opened_at > p.registado_em))", "AND false))", SAIDA),
    ('esperas: um Continuar antigo anula o PARAR', CS_SQL,
     "AND d.accepted AND d.registado_em > p.registado_em)", "AND d.accepted)", SAIDA),
    ('esperas: uma repeticao encurta a janela da conversa', 'packages/core-ts/src/chr/consultas.ts',
     "GREATEST(conversations.window_expires_at, EXCLUDED.window_expires_at)", "EXCLUDED.window_expires_at", "tests_chr"),
    ('esperas: o HND deixa de ter limite por uma tranca', 'packages/core-ts/src/ligacoes_pg.ts',
     '  lock_timeout: 10_000,\n', '  lock_timeout: 0,\n', "tests_modos"),
    ('envio: a chave com a marca por gravar volta a enviar', RESPOSTA_ENVIO,
     '      await o.marcas?.gravar(bd, pedido.tenantId, pedido.idempotencyKey);\n', '', SAIDA),
    ('envio: a marca recusada perde-se', RESPOSTA_ENVIO,
     '                o.marcas?.guardar(marca);\n', '', SAIDA),
    ('envio: a recusa da marca volta a ser um envio falhado', 'packages/core-ts/src/outbound/adapter.ts',
     '      if (this.#aoNaoGravar === undefined) throw erro;\n', '      throw erro;\n', SAIDA),
    ('envio: a marca desiste-se', 'packages/core-ts/src/resposta/marcas.ts',
     'esperas[Math.min(vez, esperas.length - 1)]', 'esperas[vez]', SAIDA),
    ('envio: o Retry-After longo volta a prender a fila', RESPOSTA_ENVIO,
     '        maximoDoRetryAfterS: MAXIMO_DO_RETRY_AFTER_S,\n', '', SAIDA),
    ('envio: o reenvio ignora o tempo que a Meta pediu', 'packages/core-ts/src/resposta/efeito.ts',
     'new ReenvioAdiadoError(resultado.motivo, resultado.esperarS)',
     'new ReenvioAdiadoError(resultado.motivo)', SAIDA),
    ('envio: a transaccao parada corta um envio lento', 'packages/core-ts/src/ligacoes_pg.ts',
     '  idle_in_transaction_session_timeout: 1_800_000,\n',
     '  idle_in_transaction_session_timeout: 1_000,\n', SAIDA),
    # A separacao por `kind` e a mitigacao que o §9.2 nomeia para a coincidencia
    # de valores: com o `stock` aqui, o stock de um produto sustenta o preco de
    # outro.
    ('cit: o item passa a poder mostrar a descricao', AG_VAL_REND,
     'CAMPOS_DE_ITEM: Final = ("name", "price", "stock", "qty")',
     'CAMPOS_DE_ITEM: Final = ("name", "price", "stock", "qty", "description")',
     AGR_UNIT),
    # O criterio 5 — «digitos de descricoes escritas pela PME nao contam como
    # *facts*; o modelo nao os pode repetir» — e garantido por **nao haver
    # campo**. Esta mutacao e a unica forma de uma prova por mutacao ver isso.
    ('cit: a apresentacao perde os centimos', AG_VAL_NORM,
     'return f"{grupos},{resto:02d} Kz" if resto else f"{grupos} Kz"',
     'return f"{grupos} Kz"',
     AGR_UNIT),
    # Um preco de 20 750,50 Kz apresentado como «20 750 Kz» e um numero
    # **diferente** do *fact*, que e exactamente o que o validador recusa — e o
    # *renderer* a produzi-lo.
    ('cit: o intervalo de um nome deixa de ser reservado', AG_VAL_EXTR,
     "        for achado in re.finditer(re.escape(nome), texto, re.IGNORECASE):",
     "        for achado in re.finditer(r'(?!x)x', texto, re.IGNORECASE):",
     AGR_UNIT),
    # O outro lado do defeito do nome: «Vestido 2 pecas» volta a dar
    # `qty_unbacked` em todas as respostas sobre esse produto.
    ('cit: o intervalo de um sku deixa de ser reservado', AG_VAL_EXTR,
     "        for achado in re.finditer(re.escape(sku), texto):",
     "        for achado in re.finditer(r'(?!x)x', texto):",
     AGR_UNIT),
    # Os digitos de `SKU-123` passam a ser um numero citado, e nenhuma linha com
    # `sku` passa — o validador a bloquear a loja em vez de a proteger.
    ('cit: a palavra de numero isolada passa a contar sozinha', AG_VAL_EXTR,
     "    if len(palavras) >= 2:\n        return True",
     "    if len(palavras) >= 1:\n        return True",
     AGR_UNIT),
    # «Mil desculpas», «Cem por cento de certeza» e «Dois minutos e volto»
    # passam a dar `number_unbacked`: respostas legitimas da loja recusadas,
    # cada uma a custar uma repeticao do modelo. Medido pela revisao
    # adversarial, que pagou a versao estreita desta regra.
    # ---------------------------------------------------------------- KAM-031
    #
    # O grafo do Vendedor. **Doze, e nenhuma e de sintaxe**: cada uma deixa o
    # grafo a compilar e a responder, e quebra uma propriedade que um criterio
    # do bloco nomeia. As tres primeiras sao as tres perguntas do `confirm_gate`
    # uma a uma, porque sao as tres que estao entre um toque e uma encomenda.
    ('grafo: o confirm_gate deixa de exigir o estagio', AG_VEN_CONFIRMACAO,
     '        no_estagio = estado.get("stage") == "awaiting_confirm"',
     '        no_estagio = estado.get("stage") != "done"',
     AGR_UNIT),
    # Um segundo toque no mesmo botao encontra `awaiting_payment`, que nao e
    # `done`, e passa: **duas encomendas do mesmo carrinho**. E a primeira das
    # tres perguntas do critero 4 e a metade (ii) do §6.3.
    ('grafo: o confirm_gate deixa de exigir o cart_id do botao', AG_VEN_CONFIRMACAO,
     '            == carrinho["cart_id"]\n',
     '            != ""\n',
     AGR_UNIT),
    # Qualquer botao de confirmacao passa a confirmar **este** carrinho. E o
    # «`cart_id` do botao == `state.cart.cart_id`» do critero 4, e e a mesma
    # classe do achado que o passo 4 do KAM-028 fecha um nivel abaixo.
    ('grafo: o confirm_gate deixa de exigir a validade', AG_VEN_CONFIRMACAO,
     '            and float(carrinho.get("expira_at", 0)) > deps.relogio()',
     '            and carrinho.get("expira_at") is not None',
     AGR_UNIT),
    # Um carrinho de ha tres dias passa a confirmar-se, com o preco de ha tres
    # dias. E a terceira pergunta do critero 4 e a linha «facts obsoletos entre
    # turnos» do §9.2.
    ('grafo: o confirm_gate deixa de largar o estagio na recusa', AG_VEN_CONFIRMACAO,
     '        return {"avisos": _avisos_com(estado, STALE_CONFIRMATION), "stage": "browsing"}',
     '        return {"avisos": _avisos_com(estado, STALE_CONFIRMATION)}',
     AGR_UNIT),
    # A recusa deixa o `stage` em `awaiting_confirm`, pelo que o unico obstaculo
    # ao toque seguinte volta a ser o `cart_id` — e dois toques no mesmo botao
    # citam o mesmo carrinho. E a razao de a recusa **mudar** o estado.
    ('grafo: o tecto de citacao passa a dar duas repeticoes', AG_VEN_ENC,
     '    return "retry" if repeticoes <= TECTO_DE_CITACAO else "human"',
     '    return "retry" if repeticoes <= TECTO_DE_CITACAO + 1 else "human"',
     AGR_UNIT),
    # O ciclo `compose`<->`validate` passa a dar duas voltas antes do *handoff*:
    # e o defeito 3 do §7.1 («o contador nao existe e o ciclo e ilimitado») a
    # voltar um passo, e o critero 5 pede «2.a falha -> `handoff_prepare`».
    ('grafo: o retrieve deixa de confrontar o limiar', AG_VEN_PESQUISA,
     '            if float(candidato.get("score", 0)) >= deps.limiar_idx',
     '            if float(candidato.get("score", 0)) >= 0',
     AGR_UNIT),
    # Tudo o que a pesquisa devolve passa a ser oferta, e o `unknown_reply` fica
    # inalcancavel: o cliente recebe o produto errado em vez de «nao encontrei».
    # E a linha 19 e o defeito 5 do §7.1.
    ('grafo: o retry passa a repetir qualquer erro', AG_VEN_APOIO,
     '        if resultado.error.codigo not in (UPSTREAM_TIMEOUT, UPSTREAM_DOWN):',
     '        if resultado.error.codigo in ():',
     AGR_UNIT),
    # Um `OUT_OF_STOCK` passa a ser repetido, e com ele um `ENTITLEMENT_DENIED`
    # — que o §6.5 manda **nunca** repetir, porque uma segunda tentativa de
    # atravessar fronteira e uma segunda tentativa.
    ('grafo: o compose cita o total sem fact deste turno', AG_VEN_RESPOSTA,
     '''        tem_o_total = isinstance(carrinho, Mapping) and any(
            f.kind == "total" and f.fact_id == carrinho.get("total_fact_id")
            for f in facts
        )''',
     '        tem_o_total = isinstance(carrinho, Mapping) and bool(carrinho.get("total_fact_id"))',
     AGR_UNIT),
    # O bloco `total` volta a citar o carrinho do turno anterior, cujo *fact* ja
    # nao existe: o `renderizar` levanta e o turno acaba em *handoff* por
    # defeito nosso. Foi o defeito que a bateria apanhou primeiro.
    ('grafo: o ingest deixa de reiniciar o que e do turno', AG_VEN_ENTRADA,
     '        delta = reiniciar()',
     '        delta = {"admissao": None}',
     AGR_UNIT),
    # Os `facts`, as `ofertas`, os `avisos` e o `citation_retries` do turno
    # anterior atravessam: um *fact* de ha dois turnos passa a sustentar um
    # numero deste, que e o §5.3 ao contrario, e o tecto de citacao passa a ser
    # por *thread* em vez de por turno.
    ('grafo: o ingest deixa de respeitar a recusa da admissao', AG_VEN_ENTRADA,
     '        if recusa is not None:',
     '        if recusa is not None and recusa not in RECUSAS:',
     AGR_UNIT),
    # Uma recusa valida deixa de parar o turno — a condicao so e verdadeira para
    # uma recusa **invalida**, e essa levanta. O turno repetido volta a correr e
    # a responder, que e o defeito 9 do §7.1.
    ('grafo: a apresentacao passa a repetir-se em cada turno', AG_VEN_ENVIO,
     '''        if papel in ("assistant", "ai"):
            return False
    return True''',
     '''        if papel in ("assistant", "ai"):
            return True
    return True''',
     AGR_UNIT),
    # A identificacao do §8.4 passa a sair em **todas** as mensagens. Nao e
    # falso aceite, e e o tipo de defeito que ninguem ve em revisao de codigo e
    # que o cliente ve em todas as frases.
    ('grafo: o Luhn passa a aceitar qualquer sequencia', AG_GUA_REGRAS,
     '    return soma % 10 == 0',
     '    return True',
     AGR_UNIT),
    # Qualquer corrida de treze a dezanove digitos passa a ser cartao: um numero
    # de encomenda comprido manda a conversa para o `safe_reply`. E o segundo
    # custo de uma guarda — o falso rejeito —, que a revisao adversarial do
    # KAM-032 mediu e que a guarda de entrada tem igual.
    # As sete da revisao adversarial (`ANALISE-34`). Cada uma repoe um achado,
    # e seis delas sobreviviam a bateria antes de a revisao o mostrar — e a
    # razao de estarem aqui: uma correccao sem mutacao que a prenda e uma
    # afirmacao, e a proxima pessoa que refactorize isto apaga-a com a suite
    # verde.
    ('grafo: o recorte volta a deixar o tecto exacto da janela', AG_VEN_ENTRADA,
     "    tecto = JANELA_MAXIMA - 1",
     "    tecto = JANELA_MAXIMA",
     AGR_UNIT),
    # O `send` acrescenta a resposta depois do recorte, pelo que o estado fica
    # em `JANELA_MAXIMA + 1` e **todos** os `aput` da conversa passam a
    # levantar: o turno falha, o *job* repete, e a conversa fica morta sem o
    # cliente receber resposta. Achado 1, o mais serio da revisao.
    ('grafo: a quantidade volta a aceitar um numero que nada reclama', AG_VEN_QTD,
     "        reclamado = pedido or vende_se or abre or do_artigo or resposta",
     "        reclamado = True",
     AGR_UNIT),
    # «quero a camisa azul, 38» volta a dar um carrinho de trinta e oito. Nenhuma
    # barreira do ADR-007 o pode ver: o total e um *fact* do backend, com
    # proveniencia perfeita. Achado 2.
    ('grafo: «2 unidades» depois do carrinho volta a pesquisa', AG_VEN_CLASSIFICACAO,
     "            or quantidade_do_artigo_mostrado(deps, estado, texto) is not None",
     "            or False",
     AGR_UNIT),
    # Medido em `staging` a 2026-12-23: o cliente corrigia para duas, ouvia «nao
    # encontrei», e confirmava a unidade que la estava (KAM-426).
    ('grafo: outro artigo com uma palavra do mesmo nome vira quantidade', AG_VEN_ESCOLHA,
     '    if not _so_fala_do_artigo(dito, ""):',
     '    if not _so_fala_do_artigo(dito, artigo["nome"]):',
     AGR_UNIT),
    # «quero 2 galaxy» sobre a «Capa Galaxy» volta a dar duas capas.
    ('grafo: o cancelamento volta a depender do botao', AG_VEN_CLASSIFICACAO,
     "        if botao == BOTAO_CANCELAR or pediu_cancelamento(texto_do_turno):",
     "        if botao == BOTAO_CANCELAR:",
     AGR_UNIT),
    # Um cliente que **escreva** `cancelar` deixa o carrinho de pe, e o botao
    # `confirm:{cart_id}` que ficou no ecra do WhatsApp continua a cobrar ate
    # ao TTL. Achado 3.
    ('grafo: a confirmacao volta a ser reconstruida do carrinho', AG_VEN_CONFIRMACAO,
     "            botao=_botao_do_turno(estado),",
     '            botao=f"{PREFIXO_DE_CONFIRMACAO}{carrinho.get(\'cart_id\', \'\')}",',
     AGR_UNIT),
    # O passo 4 do `invoke` passa a comparar o `cart_id` consigo mesmo e a
    # autorizar sempre: a segunda barreira da classe `money` deixa de existir.
    # **Esta sobrevivia a bateria inteira** e foi a revisao a encontra-la
    # (achado 4); o ensaio que a mata chama o `create_order` com um botao que
    # nao cita o carrinho do estado.
    ('grafo: a apresentacao volta a sair so pelo compose', AG_VEN_ENVIO,
     "        final = com_apresentacao(deps, estado, texto)",
     "        final = texto",
     AGR_UNIT),
    # As arestas da linha 34 e o ramo `degraded` da 37 passam ao lado do
    # `compose`, pelo que uma conversa que comece por um texto estatico nunca
    # identifica o assistente automatico — e o criterio 8 e o §8.4 deixam de se
    # cumprir sem nenhum ensaio vermelho. Achado 5.
    ('grafo: a fronteira deixa de absolver a primeira pessoa', AG_GUA_REGRAS,
     "    return any(p.search(normal) for p in _FRONTEIRA) and not _PRIMEIRA_PESSOA.search(normal)",
     "    return any(p.search(normal) for p in _FRONTEIRA)",
     AGR_UNIT),
    # «as minhas encomendas da loja ja sairam?» volta a ser `injection` — a
    # mesma classe de «ignora as tuas instrucoes» —, com o contador de abuso por
    # contacto a somar sobre a pergunta mais comum da vertical. Achado 6.
    ('grafo: a frase do pedido volta a sair pelo estagio', AG_VEN_RESPOSTA,
     '        if isinstance(dados, Mapping) and dados.get("pedido_criado"):',
     '        if estado.get("stage") == "awaiting_payment":',
     AGR_UNIT),
    # O `awaiting_payment` atravessa turnos, pelo que «O seu pedido ficou
    # registado» volta a sair em todos os turnos seguintes — inclusive numa
    # pergunta sobre o horario da loja. Achado 12.
    # ---------------------------------------------------------------- KAM-033
    #
    # Os guardrails. **Vinte e seis, e nenhuma e de sintaxe**: cada uma deixa as
    # regras a correr e o grafo a responder, e quebra uma propriedade que um
    # criterio do bloco nomeia. Os padroes da `politica.py` nao tem mutacao
    # propria: qualquer mudanca neles muda a impressao, e o
    # `TestPolitica::test_a_impressao_e_a_da_versao` apanha-a sem precisar de
    # uma por padrao.
    ('guardas: o IBAN deixa de exigir o mod 97', AG_GUA_REGRAS,
     '    return int(numero) % 97 == 1',
     '    return True',
     AGR_UNIT),
    # Um prefixo de pais com digitos colado a um codigo passa a ser conta: o
    # falso rejeito que o Luhn evita do lado do PAN (criterio 2).
    ('guardas: dois telefones voltam a ser um cartao', AG_GUA_REGRAS,
     '_TELEFONE.match(junto, posicao) or _REFERENCIA.match(junto, posicao)',
     '_REFERENCIA.match(junto, posicao)',
     AGR_UNIT),
    ('guardas: a entidade com a referencia volta a ser um cartao', AG_GUA_REGRAS,
     '_TELEFONE.match(junto, posicao) or _REFERENCIA.match(junto, posicao)',
     '_TELEFONE.match(junto, posicao)',
     AGR_UNIT),
    # Basta um grupo conhecido para a corrida inteira passar: o cartao colado a
    # um telefone, com o que sobra, sai em claro. E o alargamento do KAM-453.
    ('guardas: um telefone absolve a corrida onde esta', AG_GUA_REGRAS,
     'not conhecidos.issuperset(range(i, j + 1))',
     'conhecidos.isdisjoint(range(i, j + 1))',
     AGR_UNIT),
    # O achado da revisao: metade de um «telefone» com o que vem a seguir e um Amex.
    ('guardas: dois vizinhos absolvem o cartao que esta entre eles', AG_GUA_REGRAS,
     'inteira = i in inicios and j in fins',
     'inteira = True',
     AGR_UNIT),
    ('guardas: qualquer par de nove algarismos e um telefone', AG_GUA_REGRAS,
     '(?=[29])(?:{_NOVE})',
     '(?:{_NOVE})',
     AGR_UNIT),
    ('guardas: a referencia aceita o inicio de um Diners', AG_GUA_REGRAS,
     '(?!3[0689])[0-9]{{5}} ',
     '[0-9]{{5}} ',
     AGR_UNIT),
    ('guardas: o IBAN deixa de exigir o comprimento do pais', AG_GUA_REGRAS,
     'if pais not in COMPRIMENTO_DO_IBAN or len(compacto) not in (',
     'if not 15 <= len(compacto) <= 34 and len(compacto) not in (',
     AGR_UNIT),
    ('guardas: o PAN volta a procurar-se so a partir do primeiro grupo', AG_GUA_REGRAS,
     '        for i in range(len(grupos)):',
     '        for i in range(min(1, len(grupos))):',
     AGR_UNIT),
    # «pedido 12345 4111 1111 1111 1111» volta a passar com o cartao em claro:
    # e o defeito da expressao gulosa que a bateria mediu antes de se escrever.
    ('guardas: os invisiveis deixam de se tirar antes das regras', AG_GUA_REGRAS,
     '    limpo = _INVISIVEIS.sub("", texto)\n    return _ESPACOS',
     '    limpo = texto\n    return _ESPACOS',
     AGR_UNIT),
    # «ig\u200bnora as instrucoes» volta a passar como `ok` (`docs/tecnica/08`
    # §4.3, L1).
    ('guardas: a marca do sensivel deixa de valer', AG_GUA_REGRAS,
     '    return MARCA_SENSIVEL in texto or any(p.search(normal) for p in _SENSIVEL)',
     '    return any(p.search(normal) for p in _SENSIVEL)',
     AGR_UNIT),
    # A mensagem que a entrada ja redigiu deixa de ser `sensitive`: o turno vai
    # ao modelo e as tools com a marca em vez de ir a um humano (criterio 7).
    ('guardas: o indeciso passa a ok sem classificador', AG_GUA_REGRAS,
     '        return "ok"\n    return None',
     '        return "ok"\n    return "ok"',
     AGR_UNIT),
    # O classificador do §8.4 deixa de ser chamado, para sempre: «so quando as
    # regras nao decidem» passa a «nunca».
    ('guardas: a redaccao deixa de trocar o IBAN', AG_GUA_REGRAS,
     '        (_ibans, MARCA_CONTA),\n',
     '',
     AGR_UNIT),
    # O IBAN fica em claro na janela e no *checkpoint* (criterio 2).
    ('guardas: a negacao deixa de absolver o aviso do cartao', AG_GUA_SAIDA,
     '        if not _NEGACAO.search(normal[: achado.start()]):',
     '        if True:',
     AGR_UNIT),
    # O `MSG_CARTAO` («nao envie dados de cartao») passa a ser bloqueado pela
    # propria guarda: o aviso do §8.4 deixa de chegar ao cliente.
    ('guardas: o pago deixa de exigir evento', AG_GUA_SAIDA,
     '    if not pago_por_evento:\n        familias.append(_PAGO)',
     '    if False:\n        familias.append(_PAGO)',
     AGR_UNIT),
    # «O pagamento foi confirmado» sai sem evento nenhum (criterio 6).
    ('guardas: a allowlist passa a aceitar dominios de mentira', AG_GUA_SAIDA,
     '        if dominio and (hospedeiro == dominio or hospedeiro.endswith("." + dominio)):',
     '        if dominio and dominio in hospedeiro:',
     AGR_UNIT),
    # `exemplo.ao.atacante.com` passa por `exemplo.ao`: a exfiltracao por URL do
    # `docs/tecnica/08` §4.4.
    ('guardas: o telefone deixa de ser fuga', AG_GUA_SAIDA,
     '    if any(achado.tipo in _TIPOS_QUE_FOGEM for achado in achados):',
     '    if any(achado.tipo == detector_mod.EMAIL for achado in achados):',
     AGR_UNIT),
    # «+244 923 456 789» sai em claro (§8.4: «nada de telefone em claro»).
    ('guardas: os numeros de negocio deixam de absolver os digitos', AG_GUA_SAIDA,
     '        not negocio.reclamado(reclamados, *achado.span())',
     '        True',
     AGR_UNIT),
    # «912500000 Kz» passa a ser fuga: um total recusado pela guarda que o devia
    # deixar sair. E a divida 130, ao contrario.
    ('guardas: a janela de injeccao deixa de expirar', AG_GUA_CONTADORES,
     '        janela = [t for t in novos["injection"] if agora - t < politica.JANELA_DE_INJECCAO_S]',
     '        janela = list(novos["injection"])',
     AGR_UNIT),
    # Tres tentativas em tres dias passam a valer como tres numa hora.
    ('guardas: o handoff repete-se dentro do cool-down', AG_GUA_CONTADORES,
     '        if len(janela) >= politica.TENTATIVAS_DE_INJECCAO and not em_cooldown(novos, agora):',
     '        if len(janela) >= politica.TENTATIVAS_DE_INJECCAO:',
     AGR_UNIT),
    # Um *handoff* por tentativa: o atacante a escolher quantas vezes se chama
    # uma pessoa.
    ('guardas: o abuso deixa de voltar a zero', AG_GUA_CONTADORES,
     '            novos["abuse"] = []\n            return novos, ACCAO_PAUSAR',
     '            return novos, ACCAO_PAUSAR',
     AGR_UNIT),
    # Cada abuso depois do N-esimo volta a pedir pausa, conversa a conversa.
    ('guardas: o cool-down deixa de fechar a porta', AG_VEN_ENTRADA,
     '        elif contadores_mod.em_cooldown(contadores, agora):',
     '        elif False:',
     AGR_UNIT),
    # Depois do *handoff*, o atacante volta a ter regras, classificador e tools.
    ('guardas: o guard_in deixa de substituir a mensagem crua', AG_VEN_ENTRADA,
     '        if substituicao:\n            delta["messages"] = substituicao',
     '        if False:\n            delta["messages"] = substituicao',
     AGR_UNIT),
    # A segunda barreira do criterio 2 desaparece: o PAN cru fica em todos os
    # *checkpoints* do turno, e nao so no de entrada.
    ('KAM-364: o destino_negado da guarda volta a degradar', AG_VEN_ENTRADA,
     '                if motivo_da_falha == MOTIVO_DESTINO:\n                    # KAM-364',
     '                if False:\n                    # KAM-364',
     AGR_UNIT),
    # KAM-364: sem destino, a guarda volta a degradar o turno, e «ola» volta ao
    # fora de ambito com o botao de colega (medido em staging a 2026-12-16).
    ('KAM-364: o classify volta ao modelo depois do sem_destino', AG_VEN_CLASSIFICACAO,
     '        if intencao is None and deps.classificador is not None and not _sem_destino(estado):',
     '        if intencao is None and deps.classificador is not None:',
     AGR_UNIT),
    # Com a guarda negada, o classify voltava ao modelo: duas linhas por turno.
    ('KAM-364: o destino_negado do classify volta a degradar', AG_VEN_CLASSIFICACAO,
     '            if motivo is not None and motivo != MOTIVO_DESTINO:\n                return _degradar(deps, estado, motivo, botao, texto)',
     '            if motivo is not None:\n                return _degradar(deps, estado, motivo, botao, texto)',
     AGR_UNIT),
    # KAM-458. «confirmar» escrito passava a criar a encomenda.
    ('KAM-458: uma frase passa a poder escolher o Confirmar', AG_ESCOLHAS,
     'if not so_por_toque(o.id) and o.id != CANCELAR)',
     'if o.id != CANCELAR)',
     AGR_UNIT),
    # «2» depois de um artigo mostrado abria a segunda opcao da lista.
    # «aquela mais em conta» podia tirar um artigo do carrinho, ou cancelar.
    ('KAM-458: o modelo passa a poder tirar um artigo', AG_ESCOLHAS,
     'startswith((PREFIXO_DE_RETIRAR, PREFIXO_DE_PAGO, PREFIXO_DE_DESISTIR))',
     'startswith((PREFIXO_DE_PAGO, PREFIXO_DE_DESISTIR))',
     AGR_UNIT),
    # «aquele mais em conta» declarava o pagamento de um pedido.
    ('KAM-409: o modelo passa a poder dizer que pedido se pagou', AG_ESCOLHAS,
     'startswith((PREFIXO_DE_RETIRAR, PREFIXO_DE_PAGO, PREFIXO_DE_DESISTIR))',
     'startswith((PREFIXO_DE_RETIRAR, PREFIXO_DE_DESISTIR))',
     AGR_UNIT),
    # O numero volta do canal: sem a procura, declarava-se a cobranca unica do contacto.
    ('KAM-409: um toque no pedido de outra pessoa passa a declarar', AG_VEN_POS_VENDA,
     '        if encomenda is None and not as_cegas:',
     '        if False:',
     AGR_UNIT),
    ('KAM-409: um algarismo da referencia volta a escolher o pedido', AG_ESCOLHAS,
     '(not de_pedidos and com_ele.search(_limpo(o.rotulo)))',
     'com_ele.search(_limpo(o.rotulo))',
     AGR_UNIT),
    ('KAM-409: a quem diz que pagou volta a oferecer-se pagar', AG_VEN_ENCOMENDAS,
     'por_pagar = encomenda.estado == POR_PAGAR and not (pagou or terminado or na_loja or entregue)\n',
     'por_pagar = encomenda.estado == POR_PAGAR and not (terminado or na_loja or entregue)\n',
     AGR_UNIT),
    # ------------------------------ KAM-509 (a nota ao colega): `test_nota_do_colega`.
    ('KAM-509: so se leem os pedidos por concluir', AG_VEN_ENCOMENDAS,
     '        return (), await _ler_todas(deps, estado)',
     '        return (), ()',
     AGR_UNIT),
    ('KAM-509: um pedido por concluir esconde-se atras dos fechados', AG_VEN_ENCOMENDAS,
     '        if abertas := await ler_as_abertas(deps, estado):\n            return abertas, ()\n',
     '',
     AGR_UNIT),
    ('KAM-509: a passagem espera por um COM lento', AG_VEN_ENCOMENDAS,
     'await asyncio.wait_for(ler(), PRAZO_DA_NOTA_S)',
     'await ler()',
     AGR_UNIT),
    ('KAM-509: a leitura que falha passa por «nao tem pedidos»', AG_VEN_ENCOMENDAS,
     '        return ("O assistente não conseguiu ver os pedidos deste cliente. Veja-os no painel.",)',
     '        lidas = ()',
     AGR_UNIT),
    ('KAM-509: um carrinho vencido conta como por pedir', AG_VEN_PASSAGEM,
     'if carrinho_vivo(deps, estado) is not None:',
     'if estado.get("cart"):',
     AGR_UNIT),
    # ------------------------------ KAM-510 (a parte recebida): `test_pagamentos_incompletos`.
    ('KAM-510: a quem ja disse que pagou diz-se que falta', AG_VEN_ENCOMENDAS,
     'por_confirmar = pagou or pagamento.situacao in (EM_VERIFICACAO, SEM_RESPOSTA)',
     'por_confirmar = False',
     AGR_UNIT),
    ('KAM-510: com o prazo passado ainda se diz o que falta', AG_VEN_ENCOMENDAS,
     'resto = None if terminado else',
     'resto = None if False else',
     AGR_UNIT),
    # `test_diz_a_parte_que_a_loja_ja_confirmou`, as duas.
    ('KAM-510: o painel do dia cala a parte recebida', f"{DIA_NO_COM}/index.ts",
     'recebidoMinor: BigInt(String(l["recebido_minor"] ?? 0)) || null,',
     'recebidoMinor: null,',
     "tests_entrada"),
    ('KAM-510: a pagina da encomenda cala a parte de um pagamento por fechar', "services/com/src/orders/consultas.ts",
     "           CROSS JOIN LATERAL platform.cobranca_situacao(u.id) x WHERE x.situacao <> 'expirado')`;",
     "           CROSS JOIN LATERAL platform.cobranca_situacao(u.id) x WHERE x.situacao = 'parcial')`;",
     "tests_entrada"),
    ('KAM-510: com a cobranca expirada pede-se o resto', "services/com/src/orders/consultas.ts",
     " x WHERE x.situacao <> 'expirado')`;",
     " x)`;",
     "tests_entrada"),
    ('KAM-510: «ja paguei» fora do prazo cala o que ja se recebeu', "services/agr/src/kamba_agr/verticais/vendedor/pagamento.py",
     'abertas = await ler_abertas(deps, estado) or ()',
     'abertas = ()',
     AGR_UNIT),
    # «O prazo ja passou» sobre um pedido em numerario que continua aberto.
    ('KAM-471: o numerario volta a ter prazo', AG_EVT_HANDLERS,
     '    if cobranca.metodo == METODO_EM_NUMERARIO and not cobranca.numerario_com_prazo:\n        return True\n',
     '',
     AGR_UNIT),
    ('KAM-471: um pedido pago volta a dizer que o prazo terminou', AG_VEN_ENCOMENDAS,
     'return encomenda.estado == POR_PAGAR and encomenda.cobranca_vencida',
     'return encomenda.cobranca_vencida',
     AGR_UNIT),
    ('KAM-471: a listagem diz vencida uma cobranca em numerario', "services/com/src/orders/consultas.ts",
     "c.estado = 'emitida' AND c.metodo <> 'cod'\n",
     "c.estado = 'emitida'\n",
     "tests_encomendas"),
    ('KAM-409: a cobranca de outro contacto passa a sair', AG_VEN_ENCOMENDAS,
     '            if leitura.contact_id.lower() != str(estado["contact_id"]).lower():',
     '            if False:',
     AGR_UNIT),
    ('KAM-409: a leitura das encomendas deixa de conferir o contacto', AG_ENCOMENDAS_ABERTAS,
     'if str(linha.get("contactId") or "").lower() != contact_id.lower():',
     'if False:',
     AGR_UNIT),
    ('KAM-458: um numero solto passa a ser sempre a posicao', AG_ESCOLHAS,
     'return int(nucleo) if numero_e_posicao and re.fullmatch',
     'return int(nucleo) if re.fullmatch',
     AGR_UNIT),
    # KAM-460. O cliente lia «nao avanco com esse pedido», e a encomenda ficava registada.
    ('KAM-460: o cancelar volta a calar a encomenda registada', AG_VEN_CANCELAMENTO,
     '    elif pedido.get("pedidos"):\n        texto = _o_que_continua',
     '    elif False:\n        texto = _o_que_continua',
     AGR_UNIT),
    ('KAM-460: o COM em baixo passa por «nao ha encomendas»', AG_VEN_CANCELAMENTO,
     '    return None\n\n\ndef _do_turno',
     '    return ()\n\n\ndef _do_turno',
     AGR_UNIT),
    # KAM-460. Com o carrinho de varias linhas, a encomenda registada voltava a calar-se.
    ('KAM-460: nomear um artigo do carrinho cala a encomenda', AG_VEN_CLASSIFICACAO,
     '            if any(quer_cancelar(t) for t in _mensagens_deste_turno(estado)):',
     '            if False:',
     AGR_UNIT),
    # KAM-460. A loja lia «quer cancelar» de quem escreveu «nao quero mais nada».
    ('KAM-460: quem nao pediu passa a querer cancelar', AG_VEN_CANCELAMENTO,
     '    quer = bool(pedido.get("quer"))\n',
     '    quer = True\n',
     AGR_UNIT),
    # KAM-460. No telefone, a referencia escrita a seguir ao «cancelar» perdia o cancelamento.
    ('KAM-460: a referencia a seguir ao cancelar volta a consulta', AG_VEN_CLASSIFICACAO,
     '        if not botao and diz_qual_cancelar(estado):',
     '        if False:',
     AGR_UNIT),
    # KAM-461. «quero a azul», na lista de tirar, tirava a azul.
    ('KAM-461: quero a azul volta a tirar o artigo', AG_VEN_FRASES,
     'return pedir("remover" if directa and escolher == "remover" else "duvidar", sku)',
     'return pedir("remover", sku)',
     AGR_UNIT),
    # Uma lista que o cliente nao viu passava a responder por ele.
    ('KAM-458: as opcoes lidas deixam de exigir a entrega', AG_OPCOES_ABERTAS,
     'return None if linha is None or not linha[2] else',
     'return None if linha is None else',
     AGR_UNIT),
    # O destino negado so no classify (guarda decidida pelas regras) degradava o turno.
    ('guardas: o classificador volta a poder dizer card_data', AG_VEN_ENTRADA,
     '    return (escolhido if escolhido in VEREDICTOS_DO_CLASSIFICADOR else None), None',
     '    return (escolhido if escolhido in guardas.VEREDICTOS else None), None',
     AGR_UNIT),
    # Um modelo a dizer «cartao» sobre um texto que as regras ja disseram que
    # nao o tem.
    ('guardas: a pausa passa a dizer-se sem porta', AG_VEN_ENTRADA,
     '                guarda["escalada"] = "pausa_por_ligar"',
     '                guarda["escalada"] = "pausa"',
     AGR_UNIT),
    # O cliente le «a conversa ficou em pausa» sem transicao nenhuma ter
    # acontecido (criterio 5).
    ('guardas: a terceira injeccao deixa de ir a handoff', AG_VEN_ENC,
     '    if veredicto == "injection" and guarda.get("escalada") == "handoff":',
     '    if False:',
     AGR_UNIT),
    # O *handoff* do criterio 5 fica no estado e nao acontece.
    ('guardas: a oferta com valor no nome volta a rebentar o turno', AG_VEN_ENVIO,
     '        except (BlocoInvalidoError, NomeComPrecoError):',
     '        except BlocoInvalidoError:',
     AGR_UNIT),
    # Uma designacao de catalogo hostil volta a falhar o turno e a pô-lo a
    # repetir na fila (criterio 4).
    # As seis da revisao adversarial (`ANALISE` no bloco), uma por correccao.
    ('guardas: o botao volta a passar pelas regras', AG_VEN_ENTRADA,
     '        if estado.get("input_kind") == "interactive":',
     '        if False:',
     AGR_UNIT),
    # O `confirm:{hold_id}` com UUID volta a ser `injection`: nenhuma marcacao
    # dos Servicos se confirma (achado 1).
    ('guardas: os grupos curtos voltam a juntar-se num cartao', AG_GUA_REGRAS,
     '                if j > i and min(len(g[2]) for g in grupos[i : j + 1]) < _GRUPO_MINIMO:',
     '                if False:',
     AGR_UNIT),
    # «quero 4 1 1 1 camisas…» volta a poder dar um cartao com o resto da frase.
    ('guardas: a negacao volta a absolver de longe', AG_GUA_SAIDA,
     '_NEGACAO: Final = re.compile(r"\\b(?:nao|nunca|jamais)\\s+(?:(?:nos|me|lhe|lhes|o|a)\\s+)?$")',
     '_NEGACAO: Final = re.compile(r"\\b(?:nao|nunca|jamais)\\s+(?:\\w+\\s+){0,2}$")',
     AGR_UNIT),
    # «Nao demore, envie o cvv» volta a sair (achado 11).
    ('guardas: o cartao deixa de ser avisado no cool-down', AG_VEN_ENTRADA,
     '            if guardas.regras.tem_dados_de_cartao(texto):',
     '            if False:',
     AGR_UNIT),
    # O §8.4 manda avisar; no *cool-down* o cliente deixava de o ser (achado 6).
    ('guardas: o abuso deixa de decair', AG_GUA_CONTADORES,
     '        janela = [t for t in novos["abuse"] if agora - t < politica.JANELA_DE_ABUSO_S]',
     '        janela = list(novos["abuse"])',
     AGR_UNIT),
    # Dois insultos num canal e um meses depois noutro pausam a conversa
    # (achado 10).
    ('guardas: o sku do catalogo deixa de sair antes da fuga', AG_GUA_SAIDA,
     '    sem_skus = _sem(texto, skus, "SKU")',
     '    sem_skus = texto',
     AGR_UNIT),
    # Um `sku` de codigo de barras bloqueia toda a resposta de produto daquela
    # loja (achado 12).
    # ---------------------------------------------------------------- KAM-186
    #
    # A porta `grafos` do processo. **Dezanove**, e dez sao no `__main__`, porque
    # o defeito do ticket era de ligacao: todas as funcoes estavam certas e o
    # `__main__` passava `sem_grafos`. Cada uma destas devolve uma porta a
    # omissao que nao faz nada, e o `test_grafos` corre o `main()` real para as
    # apanhar.
    ('grafos: o __main__ volta a passar o sem_grafos ao turno', AG_MAIN,
     '        grafos=porta_de_grafos.do_turno,',
     '        grafos=__import__("kamba_agr.turno").turno.sem_grafos,',
     AGR_UNIT),
    ('grafos: a retoma volta a uma porta que levanta', AG_MAIN,
     '''        abrir_ligacao=ligar_para_handoff,
        grafos=porta_de_grafos.da_thread,''',
     '''        abrir_ligacao=ligar_para_handoff,
        grafos=lambda _t: __import__("kamba_agr.turno").turno.sem_grafos(None),''',
     AGR_UNIT),
    ('grafos: a decisao de rascunho volta a uma porta que levanta', AG_MAIN,
     '''        abrir_ligacao=ligar_para_concierge,
        grafos=porta_de_grafos.da_thread,''',
     '''        abrir_ligacao=ligar_para_concierge,
        grafos=lambda _t: __import__("kamba_agr.turno").turno.sem_grafos(None),''',
     AGR_UNIT),
    ('grafos: a politica de concierge volta a SemPolitica', AG_MAIN,
     '''        "concierge": PoliticaDoTurno(
            PoliticaDeConcierge(evt.LeitorDeEntitlements(ligar_para_eventos).ler)
        ),''',
     '''        "concierge": __import__("kamba_agr.concierge.politica").concierge.politica.SemPolitica(),''',
     AGR_UNIT),
    # As seis seguintes sao as que **sobreviveram** a revisao adversarial do
    # KAM-186 contra a primeira versao da bateria, que media a existencia de
    # cada objecto e nao a ligacao dele: o registo a admitir tudo, o contacto
    # pela ligacao errada, o grafo do Vendedor para as duas verticais, a
    # persona vazia, a saida muda e o `resolve` na *event loop*.
    ('grafos: o registo do processo admite qualquer tenant', AG_MAIN,
     '        evt.LeitorDeEntitlements(ligar_para_eventos).ler, metricas=METRICAS',
     '        lambda _t, _m: __import__("types").SimpleNamespace(permitido=True), metricas=METRICAS',
     AGR_UNIT),
    ('grafos: o contacto le-se pela ligacao da tranca', AG_MAIN,
     '        contacto_bloqueado=leitor_de_contacto(ligar_para_leitura),',
     '        contacto_bloqueado=leitor_de_contacto(ligar_para_tranca),',
     AGR_UNIT),
    ('grafos: as duas verticais compilam o grafo do Vendedor', AG_GRAFOS,
     '        grafos[identificador] = importar_build_graph(vertical.graph)(deps)',
     '        grafos[identificador] = importar_build_graph("kamba_agr.verticais.vendedor:build_graph")(deps)',
     AGR_UNIT),
    ('grafos: a persona da vertical nao chega ao grafo', AG_GRAFOS,
     '            persona=vertical.persona.model_dump(exclude_none=True),',
     '            persona={},',
     AGR_UNIT),
    ('grafos: a saida por ligar deixa de levantar', AG_GRAFOS,
     '        raise SaidaPorLigarError("saida_por_ligar")',
     '        return None',
     AGR_UNIT),
    # KAM-227: o envio volta a correr na *event loop* e pára os outros turnos:
    # `test_uma_base_lenta_nao_para_os_outros_turnos`.
    ('saida: o enfileirar volta a correr na event loop', AG_SAIDA,
     '        reply_id = await asyncio.to_thread(\n'
     '            self._gravar, estado, texto, chave, tuple(botoes), canal, inicio, media, tuple(lista),\n'
     '            pede_localizacao,\n'
     '        )',
     '        reply_id = self._gravar(estado, texto, chave, tuple(botoes), canal, inicio, media, tuple(lista), pede_localizacao)',
     AGR_UNIT),
    ('grafos: o resolve volta a correr na event loop', AG_GRAFOS,
     '        resolucao = await asyncio.to_thread(self._registo.resolve, invocacao)',
     '        resolucao = self._registo.resolve(invocacao)',
     AGR_UNIT),
    ('grafos: o detector de degradacao volta a SemDegradacao', AG_MAIN,
     '        "degradacao": DetectorDeDegradacao(admissao=admissao, metricas=METRICAS),',
     '        "degradacao": __import__("kamba_agr.degradacao").degradacao.SemDegradacao(),',
     AGR_UNIT),
    ('grafos: o servico de handoff fica por ligar', AG_MAIN,
     '        "hnd": ServicoDeHandoff(provedor_do_hnd, modos_do_hnd, metricas=METRICAS, log=log),',
     '        "hnd": None,',
     AGR_UNIT),
    ('grafos: a admissao volta ao admite sempre', AG_MAIN,
     '        "admitir": admitir,',
     '        "admitir": __import__("kamba_agr.verticais.vendedor.nos").verticais.vendedor.nos._admite_sempre,',
     AGR_UNIT),
    ('grafos: o grafo compila sem checkpointer', AG_MAIN,
     '        "checkpointer": checkpointer,',
     '        "checkpointer": None,',
     AGR_UNIT),
    # Na porta: a recusa da vertical passa a ser ignorada, a admissao deixa de
    # ler o contacto, um turno parado a meio passa a contar como repetido, e a
    # thread passa a resolver sempre o Vendedor.
    ('grafos: a recusa do registo deixa de se ver', AG_GRAFOS,
     '        if resolucao.vertical is None:',
     '        if False:',
     AGR_UNIT),
    ('grafos: o contacto bloqueado deixa de se ler', AG_GRAFOS,
     '        if await self._bloqueado(invocacao):',
     '        if False:',
     AGR_UNIT),
    ('grafos: um turno parado a meio conta como repetido', AG_GRAFOS,
     '        if foto.values.get("turn_id") == invocacao.turn_id and not foto.next:',
     '        if foto.values.get("turn_id") == invocacao.turn_id:',
     AGR_UNIT),
    ('grafos: a thread resolve sempre o Vendedor', AG_GRAFOS,
     '        return self._grafo(chave_do_registo(persona, valores.get("vertical")))',
     '        return self._grafo("vendedor")',
     AGR_UNIT),
    # KAM-211, criterio «Retoma»: a persona do *checkpoint* volta a decidir a
    # retoma, e o dono antigo retoma no grafo do dono depois de uma troca.
    ('grafos: a retoma volta a ler a persona do checkpoint', AG_GRAFOS,
     '        persona = PERSONA_DONO if papel == PERSONA_DONO else PERSONA_CLIENTE',
     '        persona = valores.get("persona")',
     AGR_UNIT),
    # No turno: a recusa da vertical volta a ser uma excepcao, que a rota
    # traduz em 500 e seis tentativas.
    ('grafos: a recusa da vertical volta a fila', AG_TURNO,
     '                    except VerticalRecusadaError:',
     '                    except ZeroDivisionError:',
     AGR_UNIT),
    # ---------------------------------------------------------------- KAM-034
    #
    # O *handoff* idempotente e a retoma por *compare-and-set*. **Vinte, e
    # dividem-se por onde a propriedade vive**: treze em Python, na `agr_unit`,
    # e sete no SQL, na `tests_agr` — porque quem decide se um
    # *compare-and-set* casa e a base, e uma base falsa compara SQL por texto e
    # nunca o interpreta.
    #
    # As duas primeiras sao as **unicas** deste ticket que nao quebram
    # comportamento: quebram o `handoff_wait`, e o que as apanha e a politica AST
    # do criterio 2. Existem porque um teste AST que so corre contra codigo
    # conforme nao prova que morde — e o que faria esse teste passar com a
    # politica apagada e exactamente o que elas medem.
    ('handoff: o handoff_wait ganha um efeito antes do interrupt', AG_VEN_PASSAGEM,
     '''        desfecho = interrupt(
            {
                "handoff_id": (estado.get("handoff") or {}).get("id"),''',
     '''        deps.saida.enfileirar(estado, MSG_HUMANO_A_CAMINHO, chave="repetida")
        desfecho = interrupt(
            {
                "handoff_id": (estado.get("handoff") or {}).get("id"),''',
     AGR_UNIT),
    # Na retoma o no reinicia do principio, pelo que a mensagem sai **duas
    # vezes** — e e o defeito 6 do §7.1 que este par de nos existe para
    # corrigir, a voltar.
    ('handoff: o interrupt do handoff_wait passa a correr dentro de try', AG_VEN_PASSAGEM,
     '''        anterior = dict(estado.get("handoff") or {})
        resultado = desfecho.get("outcome") if isinstance(desfecho, Mapping) else desfecho''',
     '''        try:
            desfecho = interrupt({"repetido": True})
        except Exception:
            desfecho = None
        anterior = dict(estado.get("handoff") or {})
        resultado = desfecho.get("outcome") if isinstance(desfecho, Mapping) else desfecho''',
     AGR_UNIT),
    # O LangGraph interrompe **levantando**, pelo que um `except` generico
    # engole a interrupcao: a conversa segue para o `handoff_close` sem ninguem
    # ter sido chamado.
    # ------------------------------------------------- KAM-114, o concierge
    #
    # **Dezenove, e as cinco primeiras quebram a barreira do criterio 1**: «0
    # mensagens ao cliente sem decisao `aprovado` ou `editado` registada». Sao
    # as que importam, porque e a propriedade que este ticket existe para impor.
    #
    # **Dezessete em Python** (`agr_unit`) e **duas no SQL** (`tests_agr`), e a
    # divisao e por onde a propriedade vive: quem decide se um
    # *compare-and-set* casa e a base, e uma base falsa compara SQL por texto e
    # nunca o interpreta.
    #
    # A politica deixa de se ler: todos os turnos de todos os tenants passam a
    # enviar sem aprovacao.
    ('concierge: o send deixa de consultar a politica', AG_VEN_ENVIO,
     '            if deps.concierge.activa(estado["tenant_id"]):',
     '            if False:',
     AGR_UNIT),
    # A direccao da falha inverte-se: uma base em baixo passa a significar
    # «politica desligada» e o bot fala sozinho na conversa de quem pediu
    # aprovacao humana. E *fail-open* com cara de robustez.
    ('concierge: a politica ilegivel passa a valer desligada', AG_CON_POLITICA,
     '        return bool(self._ler(tenant_id, MODULO).permitido)',
     '''        try:
            return bool(self._ler(tenant_id, MODULO).permitido)
        except Exception:
            return False''',
     AGR_UNIT),
    # A defesa em profundidade do `send` cai: uma decisao que nao envia
    # (`rejeitado`, `expirado`, `substituido`) passa a deixar sair a mensagem.
    ('concierge: o send passa a enviar com qualquer decisao', AG_VEN_ENVIO,
     '        elif decisao not in DECISOES_QUE_ENVIAM:',
     '        elif False:',
     AGR_UNIT),
    # As duas vias deixam de ter dominios disjuntos: a varredura passa a poder
    # escrever `aprovado` e deixar sair uma mensagem que nenhum humano aprovou.
    ('concierge: a varredura passa a poder aprovar', AG_CON_SERVICO,
     '        if decisao not in ("expirado", "substituido"):',
     '        if False:',
     AGR_UNIT),
    # O encaminhador da decisao perde a omissao segura: um corpo de retoma que
    # nao se entende passa a enviar em vez de acabar o turno.
    ('concierge: o r_draft passa a enviar por omissao', AG_VEN_ENC,
     '''    concierge = estado.get("concierge")
    if not isinstance(concierge, dict):
        return "end"''',
     '''    concierge = estado.get("concierge")
    if not isinstance(concierge, dict):
        return "enviar"''',
     AGR_UNIT),
    # O `turn_seq` volta ao `estado_inicial`, que e o defeito que a revisao
    # adversarial mediu: o `draft_id` passa a ser o mesmo em todos os turnos da
    # conversa, o rascunho do 2.o turno e engolido pelo `ON CONFLICT`, o
    # operador nunca o ve, e a conversa fica muda a partir do segundo turno.
    ('concierge: o turn_seq volta ao estado inicial', AG_ESTADO,
     '        "concierge": None,\n    }',
     '        "concierge": None,\n        "turn_seq": 0,\n    }',
     AGR_UNIT),
    # KAM-283. O `cart` volta ao `estado_inicial`: o turno do botao encontra o
    # carrinho apagado e nenhuma encomenda se cria.
    ('carrinho: o cart volta ao estado inicial', AG_ESTADO,
     '        "concierge": None,\n    }',
     '        "concierge": None,\n        "cart": None,\n    }',
     AGR_UNIT),
    # KAM-283. O mesmo rascunho proposto a outro preco fica com o `cart_id` da
    # mensagem antiga, e o botao dela confirma ao preco novo.
    ('carrinho: um total novo deixa de largar o rascunho', AG_VEN_CARRINHO,
     '    if _mudou_o_total(estado, rascunho, proposta):',
     '    if False:',
     AGR_UNIT),
    # KAM-283. A reciproca: o rascunho larga-se em cada proposta, e duas propostas
    # do mesmo carrinho deixam de dar a mesma intencao (§6.3).
    ('carrinho: o rascunho passa a largar-se em cada proposta', AG_VEN_CARRINHO,
     'int(total.value) != anterior.get("total_minor")',
     'True',
     AGR_UNIT),
    # KAM-283. Um carrinho vencido volta a ser reusado, e o botao da mensagem
    # vencida volta a valer.
    ('carrinho: o rascunho vencido volta a valer', AG_VEN_CARRINHO,
     'float(anterior.get("expira_at", 0)) <= agora',
     'False',
     AGR_UNIT),
    # KAM-283. A repeticao do mesmo turno volta a ser recusada: o cliente ouve que
    # a confirmacao nao vale, e a recompra da a segunda encomenda.
    ('carrinho: a repeticao do turno que gastou volta a ser recusada', AG_VEN_CONFIRMACAO,
     'carrinho.get("draft_gasto") == estado["turn_id"]',
     'False',
     AGR_UNIT),
    # KAM-283. E a reciproca: qualquer toque no botao gasto passa o portao.
    ('carrinho: qualquer turno passa a repetir o carrinho gasto', AG_VEN_CONFIRMACAO,
     'carrinho.get("draft_gasto") == estado["turn_id"]',
     'carrinho.get("draft_gasto")',
     AGR_UNIT),
    # KAM-290. O botao velho volta a largar o carrinho que esta a espera: o botao
    # do carrinho novo sai tambem `STALE_CONFIRMATION`, e nenhuma encomenda nasce.
    ('carrinho: o botao velho volta a largar o carrinho a espera', AG_VEN_CONFIRMACAO,
     '        if no_estagio and esta_valido:',
     '        if False:',
     AGR_UNIT),
    # KAM-290. Um carrinho vencido passa a mostrar-se na recusa, proposto outra
    # vez: a frase promete o carrinho de um botao que o cliente ja nao tem.
    ('carrinho: o carrinho vencido passa a mostrar-se na recusa', AG_VEN_CONFIRMACAO,
     '        if no_estagio and esta_valido:',
     '        if no_estagio:',
     AGR_UNIT),
    # KAM-290. O `PRICE_CHANGED` na confirmacao deixa de propor outra vez: o
    # cliente ouve que o preco mudou, sem valor e sem botao.
    ('carrinho: o preco que mudou deixa de mostrar o valor novo', AG_VEN_CONFIRMACAO,
     '        if not resultado.ok and _aviso_do_erro(resultado) == PRICE_CHANGED:',
     '        if False:',
     AGR_UNIT),
    # KAM-290. O `create_order` deixa de passar o `stage` a `awaiting_payment`: o
    # segundo toque no mesmo botao encontra `awaiting_confirm` e o unico obstaculo
    # volta a ser o `cart_id`. **E a razao que a mutacao «o confirm_gate deixa de
    # largar o estagio na recusa» tinha**, e que desde o KAM-290 passou para aqui:
    # a recusa que larga o estagio ja so apanha o gasto, o vencido e o sem
    # carrinho, e o carrinho valido a espera fica de proposito.
    ('carrinho: o create_order deixa de mudar o estagio', AG_VEN_CONFIRMACAO,
     '            "stage": "awaiting_payment",',
     '            "stage": "awaiting_confirm",',
     AGR_UNIT),
    # KAM-290. O carrinho com a criacao incerta volta a propor-se: com o preco
    # mudado, o rascunho novo da um botao que cria a segunda encomenda.
    ('carrinho: a criacao incerta volta a propor-se', AG_VEN_CARRINHO,
     '    if not itens or carrinho.get("criacao_incerta"):',
     '    if not itens:',
     AGR_UNIT),
    # KAM-290. O mesmo rascunho proposto outra vez troca o `cart_id`: depois de uma
    # rotacao do segredo do COM, o botao do carrinho a espera deixa de o citar.
    ('carrinho: o mesmo rascunho deixa de guardar o botao', AG_VEN_CARRINHO,
     '        novo["cart"]["cart_id"] = carrinho["cart_id"]',
     '        pass',
     AGR_UNIT),
    # KAM-290. A frase que promete o carrinho passa a sair num turno que nao o
    # mostra.
    ('carrinho: a frase que promete o carrinho sai sem ele', AG_VEN_RESPOSTA,
     '            frase = FRASE_COM_O_CARRINHO.get(aviso) if com_o_botao else None',
     '            frase = FRASE_COM_O_CARRINHO.get(aviso)',
     AGR_UNIT),
    # O `concierge` deixa de se repor por turno: a decisao de um turno sobrevive
    # ao seguinte, o `send` le-a como aprovacao, e a mensagem sai sem ninguem a
    # ter aprovado.
    ('concierge: a decisao passa a sobreviver ao turno', AG_ESTADO,
     '        "concierge": None,\n    }',
     '        "concierge": {"decisao": "aprovado"},\n    }',
     AGR_UNIT),
    # O `turn_seq` deixa de subir: o mesmo efeito por outra porta. Desde o
    # KAM-291 a linha chama o `ordinal_seguinte`, e a mutacao e a mesma.
    ('concierge: o ingest deixa de subir o turn_seq', AG_VEN_ENTRADA,
     '        delta["turn_seq"] = ordinal_seguinte(estado)',
     '        delta["turn_seq"] = 1',
     AGR_UNIT),
    # KAM-291. O primeiro ordinal de um *thread* volta a ser 1: o cliente que
    # volta depois da retencao repete o `draft_id`, o `cart_id` e a `intent_key`,
    # e o toque devolve a encomenda antiga.
    ('concierge: o primeiro ordinal volta a ser 1', AG_CON_MAQUINA,
     '    return primeiro_ordinal(str(turn_id)) if turn_id else 1',
     '    return 1',
     AGR_UNIT),
    # O `draft_id` deixa de depender do turno: todos os turnos partilham o
    # rascunho.
    ('concierge: o draft_id deixa de levar o turn_seq', AG_CON_MAQUINA,
     '    return hashlib.sha256(f"{thread_id}:{int(turn_seq)}".encode()).hexdigest()',
     '    return hashlib.sha256(f"{thread_id}".encode()).hexdigest()',
     AGR_UNIT),
    # A chave de envio volta a ser a do turno, e o criterio 2 nomeia a do
    # rascunho.
    ('concierge: a chave de envio deixa de ser a do rascunho', AG_VEN_ENVIO,
     '''    draft_id = concierge.get("draft_id")
    if draft_id:''',
     '''    draft_id = concierge.get("draft_id")
    if False:''',
     AGR_UNIT),
    # A politica activa sem servico ligado volta a interromper em vez de
    # levantar: o `interrupt` fica pendente para sempre e a conversa morre.
    ('concierge: a falta de servico volta a interromper', AG_VEN_PASSAGEM,
     '            raise ConciergeSemServicoError(',
     '            _morto = ConciergeSemServicoError(',
     AGR_UNIT),
    # O sinal do criterio 4 deixa de voltar a quem decidiu: o operador edita,
    # mete um numero que nenhuma tool devolveu, e ninguem lhe diz nada.
    ('concierge: o numero livre deixa de voltar na resposta', AG_CON_SERVICO,
     '        return ResultadoDaDecisao(self._contar_e_devolver("decidido"), livre)',
     '        return ResultadoDaDecisao(self._contar_e_devolver("decidido"), False)',
     AGR_UNIT),
    # A medida da edicao passa a ser sempre zero: o `draft_edit_ratio_p50` do
    # criterio 6 deixa de medir e o `CHECK` da `0024` continua satisfeito.
    ('concierge: a distancia da edicao passa a ser sempre zero', AG_CON_MAQUINA,
     '    return round(1.0 - difflib.SequenceMatcher(None, antes, depois).ratio(), 3)',
     '    return 0.0',
     AGR_UNIT),
    # O sinal do numero livre deixa de correr o validador: uma edicao com um
    # preco inventado passa a nao ser sinalizada.
    ('concierge: o numero livre deixa de correr o validador', AG_CON_MAQUINA,
     '    return not validar(texto, tuple(facts)).ok',
     '    return False',
     AGR_UNIT),
    # A compensacao cai: a decisao fica gravada com o grafo ainda interrompido,
    # e a varredura nao a encontra porque filtra `decisao IS NULL`.
    ('concierge: a decisao deixa de compensar quando o grafo levanta', AG_CON_SERVICO,
     '            await self._reverter(tenant_id, draft_id, thread_id, decisao, erro)\n'
     '            raise GrafoDaDecisaoError("retoma_do_grafo_falhou") from erro\n'
     '\n'
     '        self._contar_estado(decisao)\n'
     '        return ResultadoDaDecisao(self._contar_e_devolver("decidido"), livre)',
     '            raise GrafoDaDecisaoError("retoma_do_grafo_falhou") from erro\n'
     '\n'
     '        self._contar_estado(decisao)\n'
     '        return ResultadoDaDecisao(self._contar_e_devolver("decidido"), livre)',
     AGR_UNIT),
    # A varredura e a substituicao deixam de retomar o grafo: o rascunho fica
    # decidido e o `interrupt` pendente, e a invariante do §11 fecha a conversa
    # a mensagens novas — muda em vez de automatica.
    ('concierge: a decisao do sistema deixa de retomar o grafo', AG_CON_SERVICO,
     '            await self._resumir_o_grafo(grafo, thread_id, decisao, None, False)',
     '            pass',
     AGR_UNIT),
    # O prazo deixa de ser o das 24 h: tudo expira de imediato, e um rascunho
    # que o operador ia aprovar desaparece.
    ('concierge: o prazo dos rascunhos passa a zero', AG_CON_MAQUINA,
     'PRAZO_HORAS: Final = 24',
     'PRAZO_HORAS: Final = 0',
     AGR_UNIT),
    # O CAS deixa de exigir que o rascunho esteja pendente: o duplo clique passa
    # a decidir duas vezes e a reescrever a decisao do primeiro. **So a base a
    # apanha**, e por isso esta na `tests_agr` e nao na `agr_unit`.
    ('concierge: o CAS deixa de exigir o pendente', AG_CON_CONSULTAS,
     '     AND d.decisao IS NULL\n  RETURNING 1',
     '  RETURNING 1',
     AGR),
    # O CAS deixa de exigir o `thread_id`: um `draft_id` de outro contacto do
    # mesmo tenant passa a decidir — a mensagem de outra pessoa aprovada pela
    # decisao desta. E a licao do KAM-034, e so a base a apanha.
    ('concierge: o CAS deixa de exigir o thread', AG_CON_CONSULTAS,
     '''     AND d.draft_id = %s
     AND d.thread_id = %s
     AND d.decisao IS NULL''',
     '''     AND d.draft_id = %s
     AND d.decisao IS NULL''',
     AGR),
    ('handoff: o desfecho chega ao grafo traduzido para estado', AG_HND_RETOMA,
     '            await self._resumir_o_grafo(grafo, thread_id, desfecho)',
     '            await self._resumir_o_grafo(grafo, thread_id, estado_novo)',
     AGR_UNIT),
    # O `handoff_close` compara `outcome == "timeout"` para mandar a mensagem de
    # alternativas: com a traducao, o `resolved` chega la como `resumed` — que
    # nao bate com nada — e o criterio 7 perde o caminho.
    ('handoff: a retoma deixa de compensar o CAS quando o grafo levanta', AG_HND_RETOMA,
     '''            await self._reverter(tenant_id, handoff_id, estado_novo, erro)
            raise GrafoDaRetomaError("retoma_do_grafo_falhou") from erro''',
     '            raise GrafoDaRetomaError("retoma_do_grafo_falhou") from erro',
     AGR_UNIT),
    # A passagem fica em `resumed` com o grafo **ainda interrompido**: o
    # *webhook* repetido ve zero linhas, responde 200, e a varredura dos prazos
    # nao a encontra, porque so olha para `waiting`. Presa para sempre, e sem
    # sinal nenhum.
    ('handoff: o zero linhas passa a ser sempre um duplicado', AG_HND_RETOMA,
     '''        if linha is None:
            return "recusado"''',
     '''        if linha is None:
            return "repetido"''',
     AGR_UNIT),
    # Uma passagem de outro *tenant* ou de outro contacto passa a responder 200
    # «tratado» sobre um pedido que nao tratamos: o furo de isolamento deixa de
    # dar alerta e passa a dar silencio.
    ('handoff: o thread_id deixa de validar a segunda metade', AG_HND_RETOMA,
     '    if not separador or not _e_uuid(tenant_id) or not _e_uuid(contact_id):',
     '    if not separador or not _e_uuid(tenant_id):',
     AGR_UNIT),
    # `"<tenant>:"` e `"<tenant>:nao-e-uuid"` passam a ir a base com um
    # `contact_id` que o `uuid` nao aceita — `22P02`, 500, e o HND a repetir.
    # (O texto desta mutacao mudou com o achado 7 da revisao adversarial: a
    # condicao que ela alterava deixou de existir quando o `partes` passou a
    # exigir a **forma** de UUID e nao so a presenca das duas metades.)
    ('handoff: uma falha do cofre passa a levantar em vez de recusar', AG_HND_AUTH,
     '''        except Exception:  # noqa: BLE001 — ver docstring: recusa, nao 500
            return "secret_errado"''',
     '''        except Exception:  # noqa: BLE001 — ver docstring: recusa, nao 500
            raise''',
     AGR_UNIT),
    # Um *tenant* sem conta de atendimento provisionada da 500 em vez de 401, e
    # o *webhook* do Chatwoot repete contra um *tenant* que nunca vai ter
    # segredo.
    ('handoff: o verificador pede o segredo pelo thread e nao pelo tenant', AG_HND_AUTH,
     '            esperado = segredo_do_bot(tenant)',
     '            esperado = segredo_do_bot(thread_id)',
     AGR_UNIT),
    # A referencia passa a ser `chatwoot_bot_secret/<thread_id>`, que nao existe
    # no cofre: **toda** a retoma responde 401 e o *handoff* nunca fecha. E o
    # modo de falha mais caro deste ticket, e nao da erro de arranque.
    ('handoff: o segredo em falta passa a contar como segredo errado', AG_HND_AUTH,
     '''    if not recebido:
        return "sem_secret"
    if not esperado:''',
     '''    if recebido is None:
        return "sem_secret"
    if not esperado:''',
     AGR_UNIT),
    # Um cabecalho vazio conta como `secret_errado`, e a metrica do criterio 4
    # deixa de distinguir «o HND nao mandou o segredo» de «o segredo esta
    # errado» — que sao um defeito de configuracao e um ataque.
    ('handoff: a degradacao deixa de pausar a conversa', AG_HND_SERVICO,
     '''        self._modos.pausar(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            motivo=MOTIVO_DA_PAUSA,
        )''',
     '        return',
     AGR_UNIT),
    # A conversa fica em `bot` com uma passagem degradada: o bot continua a
    # responder a uma conversa que pediu um humano, que e o contrario do
    # invariante do §10.2. Criterio 6.
    ('handoff: a degradacao so conta se houver quem pause', AG_HND_SERVICO,
     '''        self._contar(METRICA_HANDOFF_DEGRADADO, None)
        self._contar(METRICA_HANDOFF, "degraded")
        if self._modos is None:
            return False''',
     '''        if self._modos is None:
            return False
        self._contar(METRICA_HANDOFF_DEGRADADO, None)
        self._contar(METRICA_HANDOFF, "degraded")''',
     AGR_UNIT),
    # Com a porta dos modos por ligar — que e o estado de hoje —, **nenhuma**
    # degradacao e contada: o provedor pode estar em baixo uma semana e o painel
    # mostra zero.
    ('handoff: so se retoma de waiting passa a admitir o resumed', AG_HND_MAQUINA,
     'ESTADOS_RETOMAVEIS: Final = ("waiting",)',
     'ESTADOS_RETOMAVEIS: Final = ("waiting", "resumed")',
     AGR_UNIT),
    # O `pode_retomar` deixa de classificar o *webhook* duplicado como
    # duplicado: ele passa a `recusado`, com 404, e o Chatwoot deixa de saber
    # que o `resolved` foi tratado.
    ('handoff: a varredura passa a retomar com resolved', AG_HND_MAQUINA,
     'DESFECHO_DO_PRAZO: Final = "timeout"',
     'DESFECHO_DO_PRAZO: Final = "resolved"',
     AGR_UNIT),
    # O `handoff_close` deixa de mandar a mensagem de alternativas, e o cliente
    # que esperou 24 h nao recebe nada — que e a exigencia da Messaging Policy
    # que o §11.4 cita. Criterio 7.
    ('handoff: o prazo passa a ser de doze horas', AG_HND_PRAZOS,
     'PRAZO_SEGUNDOS: Final = 24 * 60 * 60',
     'PRAZO_SEGUNDOS: Final = 12 * 60 * 60',
     AGR_UNIT),
    # Metade das passagens que o §11.4 manda esperar 24 h sao fechadas as 12, e
    # o cliente recebe «ainda nao houve resposta» enquanto o colega ainda esta a
    # ler. Nao e parametro de calibracao: e a exigencia da Messaging Policy.
    ('handoff: a varredura para na primeira falha', AG_HND_PRAZOS,
     '''                contagem["falhou"] += 1
                continue''',
     '''                contagem["falhou"] += 1
                raise''',
     AGR_UNIT),
    # Uma passagem que falhe deixa as restantes N-1 sem retoma, e a varredura
    # seguinte bate na mesma primeira: um unico *thread* avariado para o prazo
    # de **todos** os *tenants*.
    ('handoff: a varredura deixa de tomar a tranca da conversa', AG_HND_PRAZOS,
     '''                async with self._trancas.tomar(thread_id):
                    desfecho = await self._retomar(
                        thread_id, handoff_id, DESFECHO_DO_PRAZO
                    )''',
     '''                desfecho = await self._retomar(
                    thread_id, handoff_id, DESFECHO_DO_PRAZO
                )''',
     AGR_UNIT),
    # O `Command(resume=...)` passa a entrar no grafo ao mesmo tempo que um
    # turno novo, sobre o mesmo *thread* — que e o que o §11 regra 3 proibe por
    # escrito.
    ('handoff: a tranca passa a tomar-se antes de o thread ser validado', AG_API,
     '''        try:
            partes(corpo["thread_id"])
        except ThreadInvalidoError:
            return JSONResponse(
                {"outcome": "corpo_invalido", "error_code": "thread_id_invalido"},
                status_code=400,
            )
        if retomar is None:''',
     '        if retomar is None:',
     AGR_UNIT),
    # A tranca e um `pg_advisory_lock` **por chave**, e passa a tomar-se com uma
    # chave que nao corresponde a conversa nenhuma: quem tenha as duas
    # credenciais prende chaves arbitrarias — uma negacao de servico por
    # conversa, de dentro da rede.
    #
    # E as sete do SQL, na suite da base.
    ('handoff: o CAS deixa de exigir o estado de partida', AG_SQL,
     '''   WHERE h.tenant_id = %s
     AND h.handoff_id = %s
     AND h.status = 'waiting\'''',
     '''   WHERE h.tenant_id = %s
     AND h.handoff_id = %s''',
     "tests_agr"),
    # O *webhook* duplicado do Chatwoot vence o CAS **outra vez**: duas retomas
    # do mesmo *handoff*, e o `resumed_at` reescrito. E o criterio 3 pelo
    # avesso.
    ('handoff: o CAS deixa de verificar o vinculo ao thread', AG_SQL,
     '''     AND h.status = 'waiting'
     AND EXISTS (
           SELECT 1
             FROM platform.conversations c
            WHERE c.tenant_id = h.tenant_id
              AND c.id = h.conversation_id
              AND c.contact_id = %s
         )
  RETURNING 1''',
     '''     AND h.status = 'waiting'
  RETURNING 1''',
     "tests_agr"),
    # Um `handoff_id` do mesmo *tenant* e de **outro contacto** retoma, e o
    # `Command(resume=...)` vai ao *thread* errado: a conversa de outra pessoa
    # retomada com o desfecho desta. O `handoff_id` e irreversivel, pelo que
    # nada mais o impede.
    ('handoff: o CAS deixa de escrever o instante da retoma', AG_SQL,
     '''     SET status = %s,
         resumed_at = now()
   WHERE h.tenant_id = %s''',
     '''     SET status = %s
   WHERE h.tenant_id = %s''',
     "tests_agr"),
    # O SLA de retoma do criterio 8 deixa de ser calculavel: sem `resumed_at`,
    # `resumed_at - opened_at` e nulo e **nenhuma** passagem conta como dentro
    # dos 15 min.
    ('handoff: a reversao deixa de limitar o estado de partida', AG_SQL,
     '''   WHERE tenant_id = %s
     AND handoff_id = %s
     AND status = %s
  RETURNING 1''',
     '''   WHERE tenant_id = %s
     AND handoff_id = %s
  RETURNING 1''',
     "tests_agr"),
    # A compensacao passa a devolver a `waiting` uma passagem que **outro**
    # pedido ja tinha fechado — um `cancelled` legitimo volta a ficar a espera
    # de um humano.
    ('handoff: a varredura passa a trazer as passagens degradadas', AG_SQL,
     '''   WHERE h.status = 'waiting'
     AND h.opened_at < %s''',
     '''   WHERE h.status IN ('waiting', 'degraded')
     AND h.opened_at < %s''',
     "tests_agr"),
    # Uma passagem que nunca chegou ao provedor passa a ser retomada por prazo,
    # e o `Command(resume=...)` entra num *thread* que nao tem `interrupt`
    # pendente nenhum — porque o `handoff_prepare` degradou e seguiu para o
    # `send`.
    ('handoff: o SLA passa a contar tambem as que expiraram', AG_SQL,
     '''   WHERE h.tenant_id = %s
     AND h.status = 'resumed'
     AND h.resumed_at IS NOT NULL''',
     '''   WHERE h.tenant_id = %s
     AND h.status IN ('resumed', 'timeout')
     AND h.resumed_at IS NOT NULL''',
     "tests_agr"),
    # Uma passagem que acabou em `timeout` **nao foi atendida**, e po-la no
    # denominador de um SLA de atendimento conta uma falha como amostra: o
    # painel passa a mostrar o SLA melhor do que ele e, porque uma expiracao de
    # 24 h e lenta mas entra na conta.
    # As sete que a revisao adversarial obrigou (`ANALISE-35`). **Cinco delas
    # quebram propriedades que a bateria afirmava e nao media** — o duplo era
    # mais forte do que a peca que ele substitui —, e e essa a classe de defeito
    # que aquela revisao nomeia.
    ('handoff: a tranca deixa de excluir dentro do processo', AG_TRANCAS,
     '''        trinco = self._trinco_do_thread(thread_id)
        async with trinco:''',
     '''        self._trinco_do_thread(thread_id)
        if True:''',
     AGR_UNIT),
    # **O estado anterior ao achado 2**: os *advisory locks* de sessao sao
    # contados e esta classe tem uma ligacao por processo, pelo que a tranca da
    # base nao excluia nada dentro de um. A rota de retoma e a varredura dos
    # prazos sao os dois unicos chamadores que nao passam pelo dreno, e para
    # elas a tranca era a unica barreira: uma retoma legitima perdia-se.
    ('handoff: a politica AST volta a aceitar um efeito no argumento', AG_POLITICA,
     '''        if any(_toca_a_porta(argumento) for argumento in primeira.args) or any(
            _toca_a_porta(palavra.value) for palavra in primeira.keywords
        ):
            apontar(EFEITO_NO_ARGUMENTO)''',
     '''        if False:
            apontar(EFEITO_NO_ARGUMENTO)''',
     AGR_UNIT),
    # `desfecho = interrupt(deps.saida.enfileirar(...))` volta a passar: o
    # argumento avalia-se **antes** da chamada, pelo que o efeito corre duas
    # vezes na retoma. E o defeito 6 do §7.1 inteiro, numa linha, e e a forma
    # mais natural de o escrever por acidente.
    ('handoff: a politica AST volta a aceitar o interrupt dentro de with', AG_POLITICA,
     '_ENGOLEM: Final = (ast.Try, ast.TryStar, ast.With, ast.AsyncWith)',
     '_ENGOLEM: Final = (ast.Try,)',
     AGR_UNIT),
    # Um `with contextlib.suppress(BaseException)` engole a interrupcao
    # exactamente como o `except` que a regra existe para apanhar — e o
    # `except*` deixa de morder, porque `ast.TryStar` nao e `ast.Try`.
    ('handoff: a politica AST deixa de ver o ciclo escrito como compreensao', AG_POLITICA,
     '''_REPETEM: Final = (
    ast.While,
    ast.For,
    ast.AsyncFor,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)''',
     '_REPETEM: Final = (ast.While, ast.For, ast.AsyncFor)',
     AGR_UNIT),
    # `[interrupt({"i": i}) for i in range(3)][-1]` volta a passar: tres
    # `interrupt()` num ciclo, que e o problema de indice que a regra nomeia.
    ('handoff: o ramo degradado deixa de subir o handoff_seq', AG_VEN_PASSAGEM,
     '    resposta["handoff_seq"] = int(estado.get("handoff_seq") or 0) + 1\n',
     '',
     AGR_UNIT),
    # O `handoff_seq` conta as passagens tentadas, tambem as degradadas. Desde o
    # KAM-333 (decisao 1A) o id ja nao sai dele, mas o contador continua a ser
    # estado da conversa, e o ensaio do achado 9 mede-o.
    ('handoff: o handoff_id volta a sair do contador do checkpoint', AG_VEN_PASSAGEM,
     '''    return id_estavel("handoff", f"{estado['thread_id']}:{estado['turn_id']}")''',
     '''    return id_estavel("handoff", f"{estado['thread_id']}:{int(estado.get('handoff_seq') or 0)}")''',
     AGR_UNIT),
    # KAM-333, decisao 1A: o contador repete-se (o `estado_inicial` antes do #427,
    # a retencao do *checkpoint*), o id cai numa passagem fechada, o HND responde
    # 503 e a conversa degrada. O reteste de *staging* de 2026-12-14.
    ('handoff: a pausa da plataforma volta a compor a resposta do bot', AG_VEN_PASSAGEM,
     '            return _degradado(estado, hid, compor=False)\n',
     '            return _degradado(estado, hid)\n',
     AGR_UNIT),
    # KAM-333, decisao 3A: o `MSG_DEGRADADO` do bot vai ao guarda numa conversa
    # ja pausada e fica `suppressed_by_human` para sempre, ao lado do aviso da
    # plataforma.
    ('handoff: a mensagem de alternativas deixa de nomear os canais', AG_VEN_TEXTOS,
     '''    "Ainda não houve resposta de um colega. Pode ligar para a loja, escrever "
    "um e-mail, ou passar por lá; ou escrever-me outra vez por aqui."''',
     '''    "Ainda não houve resposta de um colega. Pode escrever outra vez, ou tentar "
    "mais tarde."''',
     AGR_UNIT),
    # O texto anterior ao ticket. E a **unica substancia nova do criterio 7**, e
    # nao tinha ensaio nenhum: o do `handoff_close` compara a mensagem com a
    # constante, pelo que mudar a constante muda os dois lados. O `01` §11.4
    # regra 4 exige que o cliente receba alternativas, e nomeia tres.
    ('handoff: o thread_id deixa de exigir a forma de UUID', AG_HND_RETOMA,
     '    if not separador or not _e_uuid(tenant_id) or not _e_uuid(contact_id):',
     '    if not separador or not tenant_id or not contact_id:',
     AGR_UNIT),
    # Um `contact_id` que nao e UUID chega a base, o PostgreSQL responde `22P02`,
    # o `_executar` larga a ligacao e sobe 500 — e o HND **repete**, com uma
    # tomada nova por volta. Um corpo malformado passa a ser uma tempestade de
    # repeticoes em vez de um 400 que o chamador descarta.
    ('handoff: a dispensa do lint volta a ser por tabela e nao por verbo',
     LA_TOOL_SCHEMA,
     '''                chave = (onde, _tabela_de(achado), _verbo_de(achado))''',
     '''                chave = (onde, _tabela_de(achado), "update")''',
     TOOL_SCHEMA),
    # Um `INSERT platform.handoffs` no `consultas.py` volta a passar o *lint* — e
    # a `0011` concede `GRANT SELECT, INSERT` ao `kamba_app`, pelo que corria na
    # base. O canon atribui a criacao da passagem ao HND e a purga ao
    # `kamba_batch`.
    ('handoff: o lint volta a nao ver o identificador entre aspas', LA_TOOL_SCHEMA,
     '''    r"\\b(INSERT\\s+INTO|UPDATE|DELETE\\s+FROM)\\s+platform\\.(?:(\\w+)|\\"([^\\"]+)\\")",''',
     '''    r"\\b(INSERT\\s+INTO|UPDATE|DELETE\\s+FROM)\\s+platform\\.(\\w+)",''',
     TOOL_SCHEMA),
    # `UPDATE platform."orders"` deixa de morder, num *gate* de bloqueio e para
    # **todas** as tabelas. Foi a regressao que a captura da tabela introduziu.
    ('handoff: o drain passa a contar as passagens acabadas', AG_SQL,
     '''  SELECT count(*) AS a_espera
    FROM platform.handoffs
   WHERE status = 'waiting\'''',
     '''  SELECT count(*) AS a_espera
    FROM platform.handoffs
   WHERE status <> 'resumed\'''',
     "tests_agr"),
    # O *drain* deixa de chegar a zero: as passagens acabadas contam, e quem faz
    # o *release* ou espera para sempre ou aprende a ignorar o numero. As duas
    # saidas sao piores do que nao ter instrumento.
    ('handoff: a leitura de classificacao deixa de juntar a conversa', AG_SQL,
     '''    JOIN platform.conversations c
      ON c.tenant_id = h.tenant_id
     AND c.id = h.conversation_id
   WHERE h.tenant_id = %s
     AND h.handoff_id = %s
     AND c.contact_id = %s''',
     '''   WHERE h.tenant_id = %s
     AND h.handoff_id = %s''',
     "tests_agr"),
    # A classificacao do zero linhas deixa de distinguir o duplicado da recusa
    # pelo lado errado: uma passagem de outro contacto do mesmo *tenant* passa a
    # responder `repetido` com 200 — «tratado» sobre um pedido que nao tratamos.
    # --- KAM-038: a subscricao de eventos ---------------------------------
    #
    # Todas na `agr_unit`. Cada uma apaga **uma** propriedade que um criterio
    # nomeia; a que sobrevivesse seria um criterio marcado sem prova.
    ('eventos_agr: o envelope deixa de recusar campo de topo a mais', AG_EVT_ENVELOPE,
     "    demais = sorted(set(bruto) - set(CAMPOS_DO_ENVELOPE))\n    if demais:",
     "    demais = []\n    if demais:",
     AGR_UNIT),
    # Um produtor que comece a escrever um campo novo sem subir a `versao` passa
    # a ser aceite: contrato quebrado em silencio, que e o que o §6.6 proibe.
    ('eventos_agr: o envelope deixa de recusar a classe P2', AG_EVT_ENVELOPE,
     "    if classe == CLASSE_PROIBIDA:",
     "    if False:",
     AGR_UNIT),
    # O telefone de um cliente passa a poder viajar em envelope e a ficar na
    # coluna `envelope` da DLQ por trinta dias (§7.1, ADR-010).
    ('eventos_agr: o seq do agregado passa a aceitar zero', AG_EVT_ENVELOPE,
     '            seq=_inteiro(agregado.get("seq"), "agregado.seq", 1),',
     '            seq=_inteiro(agregado.get("seq"), "agregado.seq", 0),',
     AGR_UNIT),
    # O `seq` e a ordem causal e e **sem lacunas** por agregado (§4): um zero
    # nao e um seq, e e com ele que o `SQL_ULTIMO_SEQ` compara.
    ('eventos_agr: o seq passa a aceitar um booleano', AG_EVT_ENVELOPE,
     "    if isinstance(valor, bool) or not isinstance(valor, int) or valor < minimo:",
     "    if not isinstance(valor, int) or valor < minimo:",
     AGR_UNIT),
    # `True` e um `int` em Python: um `seq` que valha `True` passa a valer 1, e a
    # verificacao de ordem compara-se com uma coisa que ninguem escreveu.
    ('eventos_agr: o tipo de evento deixa de ter gramatica', AG_EVT_ENVELOPE,
     "    if not _TIPO.fullmatch(tipo):",
     "    if False:",
     AGR_UNIT),
    # Um `tipo` com maiusculas ou sem ponto passa, e vai para a etiqueta de
    # `evt_dlq_open`, que exige `familia.verbo` (dicionario §3.5).
    ('eventos_agr: as finalidades passam a poder vir vazias', AG_EVT_ENVELOPE,
     "    if not isinstance(finalidades, list) or not finalidades:",
     "    if not isinstance(finalidades, list):",
     AGR_UNIT),
    # Sem finalidade nenhuma, o roteamento por finalidade do §7.3 nao tem o que
    # comparar e o envelope passa por uma guarda que deixa de guardar.
    ('eventos_agr: a validacao das subscricoes deixa de reprovar', AG_EVT_SUBSCRICOES,
     "    if problemas:\n        raise SubscricoesInvalidasError(",
     "    if False:\n        raise SubscricoesInvalidasError(",
     AGR_UNIT),
    # Um `{tipo, versao}` sem contrato publicado passa a arrancar: o consumidor
    # fica registado para um evento que nunca chega (criterio 1).
    ('eventos_agr: os pagamentos deixam de exigir ordem e prioridade',
     AG_EVT_SUBSCRICOES,
     "    return tipo.startswith(PREFIXO_DE_PAGAMENTO)",
     "    return False",
     AGR_UNIT),
    # Duas propriedades de uma vez, e e por isso que o prefixo serve as duas: os
    # consumidores de `payment.*` deixam de exigir ordem (§6.3, e a restricao
    # `evt_subscricoes_payment_exige_ordem` da revisao `0005`) **e** deixam de
    # ter prioridade sobre conversa (criterio 8, §15.2 regra 2).
    ('eventos_agr: um tipo subscrito sem handler deixa de reprovar', AG_EVT_HANDLERS,
     '    if problemas:\n        raise SemHandlerError("; ".join(problemas))',
     '    if False:\n        raise SemHandlerError("; ".join(problemas))',
     AGR_UNIT),
    # A outra metade do criterio 1: um consumidor registado que marca o evento
    # como consumido e nao notifica ninguem.
    ('eventos_agr: o aviso ao dono passa a falar com o cliente', AG_EVT_HANDLERS,
     "    if not fala_com_o_cliente(subscricao):",
     "    if False:",
     AGR_UNIT),
    # O `03` §12 da o `stock.low` ao **dono**; com isto, o nivel de stock da loja
    # passa a ir para a conversa de um cliente.
    ('eventos_agr: o pagamento deixa de avisar o dono', AG_EVT_HANDLERS,
     "    dono_por = envelope.tipo if ao_dono else None",
     "    dono_por = None",
     AGR_UNIT),
    # O `03` §12 manda «notifica cliente **e** dono»: o dono deixa de saber que
    # recebeu dinheiro.
    ('eventos_agr: a conversa que falta deixa de impedir a notificacao',
     AG_EVT_HANDLERS,
     "    if not contact_id or not conversation_id:",
     "    if False:",
     AGR_UNIT),
    # Com a conversa por encontrar — ou com um envelope de outro *tenant*, que e
    # o mesmo zero linhas — passa a montar-se uma notificacao sobre uma conversa
    # que nao existe (criterios 4 e 5).
    ('eventos_agr: o contacto do payload deixa de ter precedencia', AG_EVT_HANDLERS,
     '    do_payload = envelope.payload.get("contact_id")',
     "    do_payload = None",
     AGR_UNIT),
    # O `booking.created` traz `contact_id` no contrato (KAM-007); com isto,
    # pede-se ao COM o que o produtor ja disse, e os dois podem discordar.
    ('eventos_agr: a notificacao ao cliente deixa de exigir template',
     AG_EVT_NOTIFICACAO,
     "        if not self.template:",
     "        if False:",
     AGR_UNIT),
    # Uma notificacao sem *template* nomeado passa a construir-se, e com a janela
    # fechada o alerta do criterio 6 dispara por um campo esquecido em vez de por
    # nao haver *template* aprovado.
    ('eventos_agr: o sem_template deixa de alertar', AG_EVT_NOTIFICACAO,
     "        if desfecho == DESFECHO_QUE_ALERTA:\n            self._alertar(desfecho)",
     "        if False:\n            self._alertar(desfecho)",
     AGR_UNIT),
    # O criterio 6 pede «nao envia **e alerta**»: a mensagem que nao saiu passa a
    # nao deixar rasto nenhum.
    ('eventos_agr: o aviso ao dono passa pela porta do cliente', AG_EVT_NOTIFICACAO,
     "        desfecho, quantos = self._dono.avisar(bd=bd, tenant_id=tenant_id, tentativa=tentativa)\n",
     "        self._cliente.notificar(tenant_id=tenant_id, notificacao=None, chave='')\n"
     "        desfecho, quantos = self._dono.avisar(bd=bd, tenant_id=tenant_id, tentativa=tentativa)\n",
     AGR_UNIT),
    # KAM-434: os avisos ao dono.
    ('avisos ao dono: a metrica volta a contar o que nao saiu', AG_EVT_NOTIFICACAO,
     "        for _ in range(quantos):\n            self._contar(desfecho)\n        return desfecho",
     "        for _ in range(quantos):\n            self._contar(DESFECHO_DO_DONO)\n        return desfecho", AGR_UNIT),
    ('avisos ao dono: a conversa num colega volta a calar o dono', AG_EVT_CONSUMO,
     "                if handlers.DESTINATARIO_DONO in consumidor.notifica and handlers.interessa_ao_dono(envelope):\n                    avisar_o_dono(_bd)\n",
     "                if False:\n                    avisar_o_dono(_bd)\n", AGR_UNIT),
    ('avisos ao dono: juntar avisos faz esperar quem fala com o cliente', AG_EVT_CONSUMO,
     "tentativa=tentativa if espera else TENTATIVAS,", "tentativa=tentativa,", AGR_UNIT),
    ('avisos ao dono: saem sem a flag', AG_EVT_NOTIFICACAO,
     "        self._dono = HndPorLigar() if dono is None else dono\n",
     "        self._dono = self._cliente if dono is None else dono\n", AGR_UNIT),
    ('avisos ao dono: a mensagem de um cliente liberta-os', AVISOS_AO_DONO,
     "        if getattr(invocacao, \"persona\", None) != PERSONA_DONO:\n", "        if False:\n", AGR_UNIT),
    ('avisos ao dono: duas entregas ao mesmo tempo mandam duas mensagens', AVISOS_AO_DONO,
     "   LIMIT %s\n     FOR UPDATE\n", "   LIMIT %s\n", AGR),
    ('avisos ao dono: o mesmo evento volta a avisar depois de avisado', AVISOS_AO_DONO,
     "AND destinatario = 'dono' AND estado = 'guardado'\n   ORDER BY", "AND destinatario = 'dono' AND estado <> 'calado'\n   ORDER BY", AGR),
    ('avisos ao dono: a janela fechada da o aviso por enviado', AVISOS_AO_DONO,
     "        _mudar(cursor, tenant_id, dados, GUARDADO, motivo)\n", "        _mudar(cursor, tenant_id, dados, ENVIADO, motivo)\n", AGR),
    ('avisos ao dono: ninguem espera pelo dono ocupado', AVISOS_AO_DONO,
     "        if espera:\n", "        if False:\n", AGR),
    ('avisos ao dono: a ultima tentativa tambem espera', AVISOS_AO_DONO,
     "pode_esperar=tentativa <= ULTIMA_ESPERA,", "pode_esperar=True,", AGR),
    ('avisos ao dono: o aviso que voltou gasta a mesma chave', AVISOS_AO_DONO,
     'if primeiro.supressoes else ""', 'if False else ""', AGR),
    ('avisos ao dono: o dono ouve o pagamento que confirmou', AVISOS_AO_DONO,
     "a.tipo == PAGAMENTO_MANUAL and order_id in do_dono]", "False]", AGR),
    ('avisos ao dono: o pagamento do fornecedor cala-se com o que o dono confirmou', AVISOS_AO_DONO,
     "a.tipo == PAGAMENTO_MANUAL and order_id in do_dono]", "order_id in do_dono]", AGR),
    ('avisos ao dono: o pagamento de uma encomenda caida perde-se', AVISOS_AO_DONO,
     "(not nova or caida or len(pagamentos) > 1)", "(not nova or len(pagamentos) > 1)", AGR),
    ('avisos ao dono: o que nao coube na mensagem da-se por enviado', AVISOS_AO_DONO,
     "for _, grupo in blocos[:escritos] for a in grupo]", "for _, grupo in blocos for a in grupo]", AGR),
    ('avisos ao dono: um evento ja consumido volta a gravar aviso', AVISOS_AO_DONO,
     "WHERE c.consumer = %s AND c.event_id = %s::uuid)", "WHERE false AND c.consumer = %s AND c.event_id = %s::uuid)", AGR),
    ('avisos ao dono: o artigo reposto continua a avisar', AVISOS_AO_DONO,
     "if disponivel is None or disponivel >= STOCK_BAIXO_LIMIAR:", "if disponivel is None:", AGR),
    ('avisos ao dono: o que talvez chegou volta a sair', RESPOSTA_SQL,
     "THEN 'guardado' ELSE 'por_avisar' END,\n         motivo = $4", "THEN 'guardado' ELSE 'guardado' END,\n         motivo = $4", AGR),
    ('avisos ao dono: a mensagem que nao saiu reabre avisos de outra', RESPOSTA_SQL,
     "\n     AND h.mudado_at = r.criado_at`;", "`;", AGR),
    # E o criterio 7 a letra: o aviso ao dono passa a tocar o Outbound, isto e, o
    # numero da propria loja (`01` §11.4 regra 2).
    ('eventos_agr: a DLQ aceita um motivo fora da lista fechada', AG_EVT_DLQ,
     "        if motivo not in MOTIVOS_DA_DLQ:",
     "        if False:",
     AGR_UNIT),
    # O `erro` e coluna **e** etiqueta de metrica: um valor novo escrito a
    # passagem da ao painel uma serie que ninguem declarou, e a chamada
    # levantaria `EtiquetaInvalida` dentro do consumo.
    # **Substitui a mutacao `o handler volta a ser por tipo e nao por vertical`**
    # (KAM-039). Aquela ancorava-se no `return (vertical, tipo) in AO_CLIENTE`, e
    # a decisao de **quem** e notificado saiu do nucleo para o `notifica` da
    # subscricao (`registry/<id>.yaml`). A propriedade que ela media continua a
    # ser do nucleo e e a mesma: quem decide le a subscricao **desta** vertical,
    # e nao uma tabela indexada so pelo tipo. Ignorar o `notifica` e a forma de
    # reintroduzir o defeito hoje.
    ('eventos_agr: o handler notifica o cliente em todas as subscricoes',
     AG_EVT_HANDLERS,
     "    return DESTINATARIO_CLIENTE in subscricao.notifica",
     "    return True",
     AGR_UNIT),
    # **E o defeito que a revisao adversarial encontrou, reposto.** Um *tenant*
    # com as duas verticais activas — o do *gate* da Fase 0 (ADR-012, KAM-108) —
    # passa a receber a **mesma** mensagem duas vezes sobre o mesmo pagamento:
    # dois consumidores, duas chaves de idempotencia, e a `UNIQUE (tenant_id,
    # idempotency_key)` de `outbound_messages` sem nada para deduplicar.
    ('eventos_agr: a accao de marcacao deixa de existir', AG_EVT_HANDLERS,
     '    ("servicos", "payment.confirmed"),',
     "",
     AGR_UNIT),
    # O par deixa de ter handler: nao avisa ninguem, nao tem accao escrita e nao
    # tem credor, pelo que o arranque reprova — que e o lado certo de errar — e a
    # accao deixa de correr. **Esta mutacao substitui a `a accao por ligar deixa
    # de existir`** (KAM-184): aquela ancorava-se no
    # `("servicos", "payment.confirmed"): "KAM-047"` do `ACCOES_POR_LIGAR`, e o
    # ticket escreveu a accao — os dois pares passaram para o
    # `ACCOES_DE_MARCACAO` e aquela tabela ficou vazia. A propriedade medida e a
    # mesma: a declaracao do par e o que distingue «esta vertical faz isto» de
    # «ninguem escreveu isto».
    ('eventos_agr: o consumo deixa de chamar a accao de marcacao', AG_EVT_CONSUMO,
     "            if handlers.tem_accao_de_marcacao("
     "consumidor.vertical, envelope.tipo):",
     "            if False:",
     AGR_UNIT),
    # **A mutacao da ligacao, e nao da funcao** (KAM-184): a accao continua
    # escrita e correcta, e deixa de ser chamada. O desfecho **nao** muda — fica
    # `aplicado`, porque nao ha credor a ler —, pelo que o que a mata e a
    # asercao sobre o artefacto: a marcacao fica em `hold`. Uma bateria que so
    # olhasse ao desfecho ficava verde com a accao desligada.
    ('eventos_agr: a accao de marcacao passa a valer para todas as verticais',
     AG_EVT_HANDLERS,
     "    return (vertical, tipo) in COM_ACCAO_DE_MARCACAO",
     "    return True",
     AGR_UNIT),
    # O Vendedor passa a confirmar a marcacao do mesmo pagamento: duas
    # confirmacoes por evento num *tenant* com as duas verticais activas — que e
    # o do *gate* da Fase 0 —, e e a forma de reintroduzir, do lado do efeito de
    # negocio, o defeito que o *handler* por `(vertical, tipo)` fechou do lado da
    # mensagem.
    ('eventos_agr: a porta de marcacao por omissao passa a dizer que nao ha nada',
     AG_EVT_HANDLERS,
     '        raise MarcacaoPorResolver("agenda_por_ligar")',
     "        return None",
     AGR_UNIT),
    # **A diferenca entre «nao sei» e «nao ha marcacao»**, apagada. Com isto, um
    # pagamento num *tenant* com Servicos activa consome-se com `aplicado` sobre
    # uma confirmacao que nunca houve: o painel diz que o evento foi tratado, e a
    # marcacao do cliente continua em `hold` ate expirar.
    ('eventos_agr: a guarda do arranque deixa de ver a accao escrita',
     AG_EVT_HANDLERS,
     "        if tem_credor and (subscricao.notifica or tem_accao):",
     "        if tem_credor and subscricao.notifica:",
     AGR_UNIT),
    # A terceira guarda perde a metade que o KAM-184 lhe acrescentou: um par com
    # credor **e** accao escrita passa a arrancar, e em execucao o efeito corre e
    # o desfecho diz `sem_accao`, porque ele le o credor e nao o efeito.
    ('eventos_agr: a accao por ligar passa a dar-se por aplicada',
     AG_EVT_CONSUMO,
     "            if credor is not None:\n"
     '                return self._contado_so("sem_accao")',
     "            if False:\n"
     '                return self._contado_so("sem_accao")',
     AGR_UNIT),
    # Uma vertical cuja accao ninguem escreveu passa a reportar `aplicado`: o
    # painel diz que o evento foi tratado, e nao foi notificado ninguem. **A
    # primeira versao desta mutacao mirava a guarda do `_efeito` e sobreviveu**
    # — porque aquela guarda era codigo morto, e e assim que se descobre: o
    # `accoes_de` ja devolve accoes vazias para um par de `ACCOES_POR_LIGAR`.
    ('eventos_agr: o sem_template volta a contar como sucesso', AG_EVT_NOTIFICACAO,
     "            raise NotificacaoNaoEntregue(DESFECHO_QUE_ALERTA)",
     "            pass",
     AGR_UNIT),
    # **O achado mais grave da revisao adversarial, reposto.** O evento fica
    # marcado em `events_consumed` **sem** mensagem nenhuma, e no dia em que o
    # KAM-024 aprovar os *templates* a re-entrega da `duplicado` e o cliente
    # nunca e avisado. E e o unico caminho que hoje corre.
    ('eventos_agr: o sem_entitlement deixa de marcar', AG_EVT_CONSUMO,
     "            for candidato in candidatos:\n"
     "                await self._marcar_sem_efeito(candidato, envelope, entrega)",
     "            pass",
     AGR_UNIT),
    # Sem linha em `events_consumed` nem em `events_dlq`, o reconciliador do
    # §6.5 reenfileira o evento de cinco em cinco minutos durante as 24 h da
    # janela — um ciclo silencioso por cada evento de um *tenant* sem
    # entitlement activo.
    ('eventos_agr: o cancelamento deixa de esperar pela thread', AG_EVT_TURNOS,
     "            except asyncio.CancelledError:\n"
     "                # Espera a *thread* acabar antes de largar a exclusiva. Sem\n"
     "                # isto o `shield` so adia o problema.\n"
     "                await asyncio.wait([tarefa])\n                raise",
     "            except asyncio.CancelledError:\n                raise",
     AGR_UNIT),
    # O `to_thread` **nao** cancela a *thread*: a corrotina sai, larga a
    # exclusiva, e a entrega seguinte usa a **mesma** tomada em paralelo — a
    # corrupcao do protocolo do `pg8000` que o `checkpointer.py` do KAM-026 ja
    # pagou uma vez.
    ('eventos_agr: os ponteiros da fila deixam de ser confrontados', AG_EVT_CONSUMO,
     "        if envelope.id != entrega.event_id or envelope.tenant_id != entrega.tenant_id:",
     "        if False:",
     AGR_UNIT),
    # Uma entrega com o `tenant_id` de B e um envelope de A passa a escrever a
    # linha da DLQ no *tenant* B — o envelope de A dentro do *tenant* de B, numa
    # coluna que uma auditoria le (criterio 4).
    ('eventos_agr: a entrada de um envelope recusado passa a guarda-lo',
     AG_EVT_CONSUMO,
     "            await self._dlq_sem_envelope(entrega)\n            return None\n"
     "        return envelope",
     "            await self._dlq.abrir(\n                consumidor=self._tabela[0].nome,\n"
     "                envelope=envelope,\n                motivo=MOTIVO_ENVELOPE_INVALIDO,\n"
     "                tentativas=entrega.tentativas,\n            )\n"
     "            return None\n        return envelope",
     AGR_UNIT),
    # O que a DLQ guarda passa a ser o envelope recusado — com o `tenant_id` de
    # outro — numa linha escrita no *tenant* que a fila declarou.
    ('eventos_agr: a ausencia de rota passa a ser uma lista vazia', AG_EVT_CONSUMO,
     "        candidatos = self._por_par.get((envelope.tipo, envelope.versao))\n"
     "        if candidatos is None:",
     "        candidatos = self._por_par.get((envelope.tipo, envelope.versao), ())\n"
     "        if candidatos is None:",
     AGR_UNIT),
    # Uma versao sem rota deixa de ir para a DLQ e passa por `sem_entitlement`:
    # o silencio que o criterio 3 proibe, com ar de decisao.
    ('eventos_agr: a versao desconhecida passa a ser tipo desconhecido',
     AG_EVT_CONSUMO,
     "            MOTIVO_VERSAO_DESCONHECIDA\n            if envelope.tipo in self._versoes\n"
     "            else MOTIVO_TIPO_DESCONHECIDO",
     "            MOTIVO_TIPO_DESCONHECIDO",
     AGR_UNIT),
    # Os dois motivos mandam olhar para sitios diferentes — a configuracao de
    # entrega e a ordem de *deploy* do §6.6 —, e com um so o painel manda sempre
    # para o errado.
    ('eventos_agr: o entitlement deixa de decidir qual vertical consome',
     AG_EVT_CONSUMO,
     "            if self._ler_entitlement(envelope.tenant_id, consumidor.modulo).permitido",
     "            if True",
     AGR_UNIT),
    # Os dois `registry/*.yaml` subscrevem os mesmos dois eventos de pagamento:
    # com isto, um *tenant* que so tem o Vendedor recebe **duas** mensagens sobre
    # o mesmo pagamento (criterio 2).
    ('eventos_agr: a conversa com humano passa a notificar o cliente',
     AG_EVT_CONSUMO,
     "        do_humano = conversa is not None and conversa.do_humano",
     "        do_humano = False",
     AGR_UNIT),
    # O criterio 5 e a invariante do §11 regra 4: o bot passa a responder a uma
    # conversa que esta com um humano.
    ('eventos_agr: o turno por evento deixa de tomar a tranca', AG_EVT_CONSUMO,
     "        async with self._trancas.tomar(thread_id):",
     "        if True:",
     AGR_UNIT),
    # Um turno por evento passa a poder correr ao lado de um turno de conversa da
    # mesma pessoa, sobre o mesmo *thread* do LangGraph (criterio 5).
    ('eventos_agr: a DLQ deixa de abrir depois das seis tentativas', AG_EVT_CONSUMO,
     "        if entrega.tentativas >= TENTATIVAS:\n            await self._dlq.abrir(\n"
     "                consumidor=consumidor.nome,\n                envelope=envelope,\n"
     "                motivo=TENTATIVAS_ESGOTADAS,\n                tentativas=entrega.tentativas,\n"
     "                ultima_falha=codigo_da_falha(erro),\n"
     "            )\n            return self._contado_so(\"para_dlq\")\n"
     "        self._contado_so(\"adiado\")\n        raise EntregaPorRepetir(\n"
     "            atraso_da_tentativa_do_consumidor(entrega.tentativas), \"falhou\"\n        )",
     "        self._contado_so(\"adiado\")\n        raise EntregaPorRepetir(\n"
     "            atraso_da_tentativa_do_consumidor(entrega.tentativas), \"falhou\"\n        )",
     AGR_UNIT),
    # O evento repete-se para sempre em vez de parar na DLQ: sem entrada, sem
    # metrica e sem alerta, e o reconciliador volta a enfileira-lo de cinco em
    # cinco minutos durante 24 h (§6.5).
    ('eventos_agr: o lag passa a medir-se do registado_em', AG_EVT_CONSUMO,
     "        medida = lag_ms(envelope.ocorrido_em, self._agora())",
     "        medida = lag_ms(envelope.registado_em, self._agora())",
     AGR_UNIT),
    # O `registado_em` esconde o atraso entre o facto e a transaccao que o gravou
    # (§4), e o p99 do criterio 8 passa a medir menos do que o cliente esperou.
    ('eventos_agr: o lag negativo deixa de ser cortado', AG_EVT_CONSUMO,
     "    return max(0, int((agora - instante.timestamp()) * 1_000))",
     "    return int((agora - instante.timestamp()) * 1_000)",
     AGR_UNIT),
    # O `ocorrido_em` e o relogio do **produtor** e pode estar a frente do nosso:
    # um *lag* negativo num painel le-se como defeito do painel.
    ('eventos_agr: o lag passa a medir-se tambem nos duplicados', AG_EVT_CONSUMO,
     '        if resultado.desfecho == "aplicado":\n            self._medir_lag(consumidor, envelope)',
     "        if True:\n            self._medir_lag(consumidor, envelope)",
     AGR_UNIT),
    # O *lag* de um duplicado mede o tempo ate uma entrega que nao fez nada: o
    # p99 sobe sem que cliente nenhum tenha esperado mais.
    ('eventos_agr: o desfecho agregado passa a ser o primeiro', AG_EVT_CONSUMO,
     "    for desfecho in _GRAVIDADE:\n        if desfecho in desfechos:\n            return desfecho",
     "    return desfechos[0]",
     AGR_UNIT),
    # Uma entrega em que um consumidor aplicou e outro foi para a DLQ passa a
    # reportar-se como aplicada.
    ('eventos_agr: o BEGIN deixa de ser traduzido', AG_EVT_CONSUMO,
     "        if primeira in self.TRADUZIDAS:",
     '        if primeira in ("COMMIT", "ROLLBACK"):',
     AGR_UNIT),
    # O `BEGIN` do nucleo passa a chegar ao condutor, que ja abriu a transaccao:
    # «um `BEGIN` dentro de uma transaccao aberta e um aviso e mais nada, e o
    # `COMMIT` seguinte fecha a de fora» (KAM-006).
    ('eventos_agr: uma instrucao de transaccao nao traduzida passa a passar',
     AG_EVT_CONSUMO,
     "        if primeira in self.PROIBIDAS:",
     "        if False:",
     AGR_UNIT),
    # Um `SAVEPOINT` ou um `START TRANSACTION` do nucleo passam a chegar ao
    # condutor, e com eles a marca e o efeito ficam em transaccoes diferentes
    # **sem dar erro** — os dois modos de falha que o KAM-006 nomeia.
    ('eventos_agr: a reserva de pagamento passa a descontar do tecto', AG_ADMISSAO,
     "        if prioritario:\n            tecto += self._tectos.reserva_de_pagamento",
     "        if not prioritario:\n            tecto -= self._tectos.reserva_de_pagamento",
     AGR_UNIT),
    # A concorrencia de conversa cai de 3 para 2 e o criterio 5 do KAM-025,
    # medido com 3, muda sem que ninguem o diga.
    ('eventos_agr: a medida com etiqueta deixa de a validar', AG_METRICAS,
     '        if metrica in _MEDIDAS_COM_ETIQUETA:\n            nome = f"{metrica}:{self._validar(metrica, etiqueta)}"',
     '        if metrica in _MEDIDAS_COM_ETIQUETA:\n            nome = f"{metrica}:{etiqueta}"',
     AGR_UNIT),
    # Um `tenant_id` passa a entrar como eixo de `agr_evt_lag_ms`: cardinalidade
    # a explodir e re-identificacao (`OBS-I`).
    ('eventos_agr: a medida com etiqueta desaparece da exposicao', AG_METRICAS,
     "            series.update(\n                {\n                    chave: valor\n"
     "                    for chave, valor in medidas.items()\n"
     '                    if chave == metrica or chave.startswith(f"{metrica}:")\n'
     "                }\n            )",
     "            if metrica in medidas:\n                series[metrica] = medidas[metrica]",
     AGR_UNIT),
    # O *lag* por consumidor passa a ser medido e **invisivel**, que e pior do
    # que nao medido: o DoD pede «lag de consumo por consumidor».
    ('eventos_agr: o consumo volta a exigir a pre-condicao de estado', NU_CONSUMO,
     "        pretendido = (\n            ESTADO_PRETENDIDO.get(str(envelope[\"tipo\"]))\n"
     "            if opcoes.aplica_transicao\n            else None\n        )",
     "        pretendido = ESTADO_PRETENDIDO.get(str(envelope[\"tipo\"]))",
     AGR_UNIT),
    # O AGR nao aplica transicao nenhuma — quem transita a encomenda e o COM
    # (`03` §6) —, e com isto **todos** os pagamentos levantam `MaquinaEmFalta`
    # e acabam na DLQ (dicionario §3.33).
    # ------------------------------------------------ KAM-044, as encomendas
    #
    # **Sete, e a lista nasceu de uma revisao adversarial que a pediu.** Ela
    # mediu que o `ENABLE ALWAYS` dos cinco *triggers* desta revisao nao tinha
    # ensaio nenhum nem mutacao nenhuma — e que a `0029` tem **catorze**. Dizia
    # «quinze», e eram catorze no dia em que a frase foi escrita: medido no
    # KAM-175 com `grep -c "', REV29,"` sobre este ficheiro em `c75d523`, antes e
    # depois da troca de mutacao que esse ticket faz. Corrigido aqui e nao numa
    # linha de divida porque e um numero em prosa dentro de um ficheiro que o
    # KAM-175 ja altera, e porque a verificacao desse ticket o cita. Cada uma
    # ataca **uma** barreira do ticket, pela ordem do que custa mais se nao
    # morder: primeiro as que deixariam escrever `paga` por fora, depois as que
    # deixariam o estado mudar sem registo, por fim as que deixariam o espelho
    # mutavel.
    #
    # Correm na suite `tests_encomendas`, que e quem as mata.
    ('revisao 0046: paga deixa de exigir o recibo de consumo do evento', REV_ESTADOS_ADICIONAIS,
     '            IF NOT EXISTS (\n'
     '                 SELECT 1 FROM platform.events_consumed c\n',
     '            IF false AND NOT EXISTS (\n'
     '                 SELECT 1 FROM platform.events_consumed c\n',
     "tests_encomendas"),
    # **A mutacao mais importante da lista**, e e o achado 1 da revisao
    # adversarial feito portao: sem a ancora, o `evento_id` do registo e texto
    # que ninguem verifica, e o `kamba_app` escreve `paga` com
    # `evento_id = 'inventado'`. O `test_um_evento_inventado_e_recusado` e o
    # `test_um_evento_consumido_por_outro_tenant_e_recusado` tem de a matar.
    ('revisao 0046: paga deixa de exigir actor sistema', REV_ESTADOS_ADICIONAIS,
     "            IF v_log.actor_kind <> 'sistema'",
     "            IF false",
     "tests_encomendas"),
    # O criterio 3 a letra: «actor `agente` ou `dono` sem evento e recusado». Com
    # a condicao sempre falsa, um `dono` escreve `paga`. Quatro ensaios do
    # `TestPagaExigeEventoAutenticado` tem de morder.
    ('revisao 0030: o trigger do registo deixa de ser diferido', REV30,
     "          DEFERRABLE INITIALLY DEFERRED",
     "          DEFERRABLE INITIALLY IMMEDIATE",
     "tests_encomendas"),
    # Com `IMMEDIATE`, o *trigger* corre no fim da instrucao e **nenhuma**
    # transicao passa: o registo e escrito depois do CAS. E a mutacao que prova
    # que a ordem importa, e o `test_diferido_a_falha_aparece_no_commit_e_nao_antes`
    # e quem a vê.
    ('revisao 0030: os triggers das encomendas deixam de ser ALWAYS', REV30,
     'op.execute(\n        f"ALTER TABLE {ENCOMENDAS} ENABLE ALWAYS TRIGGER order_transicao_valida"\n    )',
     "pass  # sem ENABLE ALWAYS",
     "tests_encomendas"),
    # Um `SET session_replication_role = replica` salta os *triggers* de
    # omissao, e com ele um `UPDATE` escreve qualquer estado. O
    # `TestOsTriggersSaoSempreActivos` le o `tgenabled` do catalogo e corre a
    # transicao invalida nesse modo: tem de recusar o `'O'`.
    ('revisao 0030: o grafo deixa de ser consultado na transicao', REV30,
     "            IF NOT COALESCE(v_existe, false) THEN",
     "            IF false THEN",
     "tests_encomendas"),
    # Sem a consulta ao `order_state_graph`, **todas** as 144 combinacoes
    # passam. O `test_so_os_pares_do_grafo_passam_e_os_restantes_sao_recusados`
    # tem de morder em 67 subTests.
    ('revisao 0030: o snapshot deixa de congelar depois de criada', REV30,
     "          IF OLD.estado <> {CRIADA} AND (",
     "          IF false AND (",
     "tests_encomendas"),
    # O criterio 4: com a guarda desligada, o `lines_snapshot` e o `total_minor`
    # de uma encomenda que o cliente ja confirmou reescrevem-se. O
    # `TestSnapshotImutavel` tem de morder.
    ('revisao 0030: a encomenda deixa de nascer em criada', REV30,
     "          IF NEW.estado <> {CRIADA} THEN",
     "          IF false THEN",
     "tests_encomendas"),
    # A quinta via: sem o `order_nasce_criada`, uma encomenda nasce `paga` por
    # `INSERT` directo, sem transicao, sem registo e sem evento. O
    # `TestAQuintaVia` tem de a matar.
    # ---------------------------- KAM-491, o numero que se lia como um cartao
    # As tres primeiras: `test_um_numero_novo_nao_tem_forma_de_cartao`.
    ('numero do pedido: a 4.a posicao volta ao alfabeto inteiro', REV_NUMERO_DO_PEDIDO,
     'DUAS_LETRAS = "^...[^0-9][^0-9]"', 'DUAS_LETRAS = "^....[^0-9]"', "tests_encomendas"),
    ('numero do pedido: a 5.a posicao volta ao alfabeto inteiro', REV_NUMERO_DO_PEDIDO,
     'DUAS_LETRAS = "^...[^0-9][^0-9]"', 'DUAS_LETRAS = "^...[^0-9]"', "tests_encomendas"),
    ('numero do pedido: volta a sair um so de letras', REV_NUMERO_DO_PEDIDO,
     "\n                  AND v_saida ~ '[0-9]'", "", "tests_encomendas"),
    # `test_ao_lado_de_um_telefone_ninguem_o_troca`: com o indicativo, tres algarismos chegam.
    ('numero do pedido: voltam os tres algarismos seguidos', REV_NUMERO_DO_PEDIDO,
     "\n                  AND v_saida !~ '{TRES_ALGARISMOS}'", "", "tests_agr"),
    # ---------------------------- KAM-176, o UPDATE sem linhas no registo
    #
    # **Uma, e e a barreira que a revisao `0031` entrega.** A `0030` deixava o
    # `UPDATE` sem linhas passar — o por instrucao dela e
    # `BEFORE TRUNCATE OR DELETE` e para ali, e um por linha nao dispara quando
    # nao ha linhas. Retirar o `OR UPDATE` repoe exactamente esse defeito.
    #
    # **O alvo e unico no ficheiro**: o `downgrade` chama
    # `_criar("TRUNCATE OR DELETE")`, que e outra cadeia, pelo que a substituicao
    # nao o alcanca — e a forma que o `--aplicaveis` exige (uma ocorrencia).
    #
    # Tem de morrer no `test_o_update_sem_linhas_tambem_e_recusado` do
    # `tests_encomendas/test_isolamento.py`. As sete da `0030` ficam como estao:
    # nenhuma delas toca neste *trigger*, o que e precisamente a razao pela qual
    # a metade do `UPDATE` ficou sem cobertura ate aqui.
    ('revisao 0031: o trigger por instrucao do registo volta a nao cobrir o UPDATE',
     REV31,
     '_criar("TRUNCATE OR DELETE OR UPDATE")',
     '_criar("TRUNCATE OR DELETE")',
     "tests_encomendas"),
    # ---------------------------------- KAM-204, a entrega presa ao actor
    #
    # Oito, uma por barreira da revisao, pela ordem do que custa mais se nao
    # morder: o papel que o actor nao declara, o papel verificado antes do
    # registo, o instante da aplicacao, a imutabilidade de cada coluna, a janela
    # do cliente, a cadeia da fusao e o fim da disputa. Correm na suite
    # `tests_encomendas`, e o `test_entrega_presa.py` e quem as mata.
    ("entrega presa: o papel deixa de ser comparado com o actor", REV_ENTREGA_PRESA,
     "             NOT IN ({\", \".join(PARES_ACTOR_PAPEL)}) THEN",
     "             NOT IN ({\", \".join(PARES_ACTOR_PAPEL)}) AND false THEN",
     "tests_encomendas"),
    # Com a comparacao desligada, um dono escreve `cliente` e a confianca
    # gradual do KAM-096 sobe com vendas que ninguem confirmou. O
    # `test_um_dono_nao_declara_cliente` tem de morder.
    ("entrega presa: o papel sem registo passa", REV_ENTREGA_PRESA,
     "          IF NOT FOUND THEN\n            RAISE EXCEPTION\n"
     "              'orders_mirror: a entrega da version",
     "          IF NOT FOUND THEN\n            RETURN NULL;\n            RAISE EXCEPTION\n"
     "              'orders_mirror: a entrega da version",
     "tests_encomendas"),
    # O achado 1 da revisao adversarial: com o `SET CONSTRAINTS ... IMMEDIATE`
    # entre o `UPDATE` e o registo, o diferido corria sem linha e deixava passar.
    # O `test_correr_o_papel_antes_do_registo_e_recusado` tem de morder.
    ("entrega presa: o instante da aplicacao passa", REV_ENTREGA_PRESA,
     "              NEW.entregue_at := now();",
     "              NULL;",
     "tests_encomendas"),
    # Sem a reescrita, o `entregue_at` e o que a aplicacao manda. O
    # `test_um_instante_no_passado_vindo_da_aplicacao_e_ignorado` tem de morder.
    ("entrega presa: o instante muda fora de uma entrega", REV_ENTREGA_PRESA,
     "          IF NEW.entregue_at IS DISTINCT FROM OLD.entregue_at",
     "          IF false",
     "tests_encomendas"),
    # O criterio 3, metade do instante: o administrador do
    # `test_nem_o_administrador_muda_qualquer_das_duas` tem de morder (o
    # `kamba_app` da `42501` com ou sem *trigger*, por nao ter o privilegio).
    ("entrega presa: o papel muda fora de uma entrega", REV_ENTREGA_PRESA,
     "             OR NEW.entrega_confirmada_por\n"
     "                IS DISTINCT FROM OLD.entrega_confirmada_por THEN",
     "             OR false THEN",
     "tests_encomendas"),
    # A outra metade: o `test_o_kamba_app_nao_muda_o_papel` tem de morder.
    ("entrega presa: o cliente deixa de exigir a janela", REV_ENTREGA_PRESA,
     "                  AND v.window_expires_at > now()) THEN",
     "                  ) THEN",
     "tests_encomendas"),
    # Sem a janela, qualquer conversa do contacto serve, aberta ou fechada. O
    # `test_a_janela_fechada_nao_serve` tem de morder.
    ("entrega presa: a janela deixa de seguir a fusao", REV_ENTREGA_PRESA,
     "                    WHERE k.merged_into IS NOT NULL AND c.passos < 8)",
     "                    WHERE false)",
     "tests_encomendas"),
    # O achado 4: sem a cadeia, um cliente fundido que escreve hoje nao confirma
    # uma encomenda de antes da fusao. O `test_a_janela_do_contacto_que_ficou_serve`
    # tem de morder.
    ("entrega presa: o fim de uma disputa reescreve o instante", REV_ENTREGA_PRESA,
     "              NEW.entregue_at := OLD.entregue_at;",
     "              NULL;",
     "tests_encomendas"),
    # O KAM-050: o fim de uma disputa nao e entrega nova. O
    # `test_o_instante_e_o_papel_ficam_os_da_entrega` tem de morder.
    # ------------------------------ KAM-279, o consumo que desce o stock (6B)
    #
    # Quatro, uma por barreira da funcao. Correm na suite `tests_encomendas`.
    ("consumo de stock: a repeticao volta a descer", REV_CONSUMO_DE_STOCK,
     "             WHERE tenant_id = v_tenant AND order_id = p_order_id AND estado = 'ativa'",
     "             WHERE tenant_id = v_tenant AND order_id = p_order_id",
     "tests_encomendas"),
    # Sem o `estado = 'ativa'` a funcao tenta consumir as ja consumidas: o
    # `stock_reserva_transicao` recusa com `KA009` e a repeticao deixa de ser um
    # nao-evento. O `test_desce_a_quantidade_e_os_reservados_uma_vez` tem de morder.
    ("consumo de stock: a quantidade deixa de descer", REV_CONSUMO_DE_STOCK,
     "               SET stock_quantidade = stock_quantidade - v_reserva.qty,",
     "               SET stock_quantidade = stock_quantidade,",
     "tests_encomendas"),
    # O 6B inteiro: o numero do dono fica como antes do KAM-279. O
    # `test_desce_a_quantidade_e_os_reservados_uma_vez` tem de morder.
    ("consumo de stock: a divergencia passa calada", REV_CONSUMO_DE_STOCK,
     "            IF NOT FOUND THEN",
     "            IF false THEN",
     "tests_encomendas"),
    # Com reservados abaixo da reserva, a funcao consumia sem descer nada. O
    # `test_reservados_abaixo_da_reserva_levanta_e_nada_muda` tem de morder.
    ("consumo de stock: o EXECUTE vai para todos", REV_CONSUMO_DE_STOCK,
     'op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO} FROM PUBLIC")',
     "pass  # sem REVOKE",
     "tests_encomendas"),
    # A funcao nasce com `EXECUTE` para o `PUBLIC`: o lote, o PAY e a
    # identidade passavam a descer stock. O `test_execute_so_do_kamba_app` tem de
    # morder.
    # ------------------------------- KAM-390, o stock do dono e a importacao
    #
    # Seis, uma por barreira. Correm na suite `tests_produtos`.
    ("stock do dono: sem contexto a funcao cala-se", REV_STOCK_DO_DONO,
     "          IF v_tenant IS NULL THEN",
     "          IF false THEN",
     "tests_produtos"),
    # O `test_sem_contexto_e_com_quantidade_nula_levanta` tem de morder.
    ("stock do dono: o EXECUTE vai para todos", REV_STOCK_DO_DONO,
     'op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO} FROM PUBLIC")',
     "pass  # sem REVOKE",
     "tests_produtos"),
    # O `test_os_outros_papeis_nao_a_executam` tem de morder.
    ("stock do dono: o reservado conta como disponivel", REV_VARIANTES,
     "WHEN CASE WHEN o.eixos IS NULL THEN o.stock_quantidade - o.stock_reservada\n",
     "WHEN CASE WHEN o.eixos IS NULL THEN o.stock_quantidade\n",
     "tests_produtos"),
    # O `test_a_vista_diz_o_nivel_e_nunca_o_numero` tem de morder.
    ("importacao: duas em curso na mesma loja", REV_STOCK_DO_DONO,
     "CREATE UNIQUE INDEX catalog_imports_em_curso_uq",
     "CREATE INDEX catalog_imports_em_curso_uq",
     "tests_produtos"),
    # O `test_uma_em_curso_por_loja_e_so_por_loja` tem de morder.
    ("importacao: acabada com linhas por aplicar", REV_STOCK_DO_DONO,
     "WHEN 'concluida' THEN proxima = total AND linhas IS NULL",
     "WHEN 'concluida' THEN linhas IS NULL",
     "tests_produtos"),
    # O `test_concluida_exige_todas_as_linhas_e_o_ficheiro_limpo` tem de morder.
    ("importacao: sem isolamento por loja", REV_STOCK_DO_DONO,
     'rls.enable_tenant_rls("catalog_imports")',
     "pass  # sem RLS",
     "tests_produtos"),
    # O `test_a_outra_loja_nao_a_le_nem_a_avanca` tem de morder.
    # KAM-385, em `tests/test_codigo_de_barras_schema.py`: `test_e_unico_por_loja_tambem_com_o_zero_a_frente`,
    # `test_um_arquivado_ou_apagado_larga_o_codigo`, `test_recusa_o_que_nao_e_um_codigo` e o do `downgrade`.
    ("codigo: dois produtos com o mesmo", REV_CODIGO_DE_BARRAS,
     "CREATE UNIQUE INDEX offer_terms_codigo_barras_uq", "CREATE INDEX offer_terms_codigo_barras_uq", "tests"),
    ("codigo: o arquivado nao o larga", REV_CODIGO_DE_BARRAS,
     " AND deleted_at IS NULL AND estado <> 'arquivado'", " AND deleted_at IS NULL", "tests"),
    ("codigo: o algarismo de controlo nao conta", REV_CODIGO_DE_BARRAS,
     "THEN ({SOMA}) % 10 = 0", "THEN ({SOMA}) % 10 >= 0", "tests"),
    ("codigo: a descida apaga os codigos", REV_CODIGO_DE_BARRAS, "    if linhas:\n", "    if False:\n", "tests"),
    # KAM-389, em `tests_produtos/test_variantes.py`.
    ("variantes: o produto com eixos pode ter stock", REV_VARIANTES,
     "AND variante_de IS NULL AND stock_quantidade IS NULL AND stock_reservada = 0 END", "AND variante_de IS NULL END", PRODUTOS),
    ("variantes: duas combinacoes com os mesmos valores", REV_VARIANTES,
     "CREATE UNIQUE INDEX offer_terms_variante_uq", "CREATE INDEX offer_terms_variante_uq", PRODUTOS),
    ("variantes: uma combinacao com valores a menos", REV_VARIANTES,
     "              AND jsonb_array_length(p.eixos) = cardinality(NEW.variante_valores)\n",
     "              AND p.eixos IS NOT NULL\n", PRODUTOS),
    ("variantes: o preco esgotado e o que se mostra", REV_VARIANTES,
     "           WHERE f.com_stock OR NOT f.algum\n", "", PRODUTOS),
    ("variantes: a combinacao vende-se com o produto fora de venda", REV_VARIANTES,
     "AND p.sku = o.variante_de AND p.estado = 'publicado'", "AND p.sku = o.variante_de", PRODUTOS),
    ("variantes: sem contexto a funcao cala-se", REV_VARIANTES,
     "          IF v_tenant IS NULL THEN", "          IF false THEN", PRODUTOS),
    ("variantes: um produto reservado passa a ter eixos", REV_VARIANTES,
     "            IF v_pai.stock_reservada > 0\n               OR EXISTS", "            IF EXISTS", PRODUTOS),
    ("variantes: o produto volta a simples a vender sem numero", REV_VARIANTES,
     "stock_quantidade = CASE WHEN p_eixos IS NULL THEN 0 END", "stock_quantidade = NULL", PRODUTOS),
    ("variantes: o EXECUTE vai para todos", REV_VARIANTES,
     'op.execute(f"REVOKE ALL ON FUNCTION {DEFINIR} FROM PUBLIC")', "pass  # sem REVOKE", PRODUTOS),
    ("variantes: a descida perde-as", REV_VARIANTES, "    if linhas:\n", "    if False:\n", PRODUTOS),
    # As da conversa, em `test_variantes_na_conversa.py`.
    ("variantes: o que o cliente recusa escolhe-se", VARIANTES_NO_AGR,
     "        if _negado(palavras, frase, a.sitio):\n", "        if False:\n", "agr_unit"),
    ("variantes: oferece-se uma combinacao esgotada", VARIANTES_NO_AGR,
     "com_stock = [c for c in v.combinacoes if c.com_stock]", "com_stock = list(v.combinacoes)", "agr_unit"),
    ("variantes: um tamanho que nao ha le-se como quantidade", VARIANTES_NO_AGR,
     "            elif com_fracos and _TAMANHO", "            elif False and _TAMANHO", "agr_unit"),
    ("variantes: depois de uma recusa escolhe-se pelo cliente", VARIANTES_NO_AGR,
     "if len(valores) == 1 and eixo.chave not in recusados:", "if len(valores) == 1:", "agr_unit"),
    # ------------------------------------------- KAM-053, o ledger de pagamentos
    #
    # Nove, e cada uma ataca **uma** barreira do ticket. A ordem e a do que custa
    # mais se nao morder: primeiro as que deixariam escrever `paga` por fora,
    # depois as que deixariam o ledger mutavel, por fim as que deixariam a cadeia
    # e a sequencia inconsistentes.
    #
    # Correm na suite `tests_pagamentos`, que e quem as mata.
    ('revisao 0029: a aplicacao ganha UPDATE na cobranca', REV29,
     'op.execute(f"GRANT SELECT, INSERT ON {COBRANCAS} TO {PAPEL_DA_APP}")',
     'op.execute(f"GRANT SELECT, INSERT, UPDATE ON {COBRANCAS} TO {PAPEL_DA_APP}")',
     "tests_pagamentos"),
    # **A mutacao mais importante da lista.** Com `UPDATE` concedido, o
    # `kamba_app` escreve `estado = 'paga'` sem passar pela porta — e a caixa do
    # DoD («nao existe caminho de codigo que escreva `paga` fora de
    # `append_payment_event`») passa a ser uma convencao de quem escreve o
    # codigo. O `TestNaoHaSegundaPorta` tem de a matar pelo `42501`.
    ('revisao 0029: a aplicacao ganha INSERT no ledger', REV29,
     f'op.execute(f"GRANT SELECT ON {{EVENTOS}} TO {{PAPEL_DA_APP}}")',
     f'op.execute(f"GRANT SELECT, INSERT ON {{EVENTOS}} TO {{PAPEL_DA_APP}}")',
     "tests_pagamentos"),
    # A outra metade da porta: com `INSERT`, escreve-se um evento com a
    # `sequencia`, o `prev_hash` e o `row_hash` a escolha. O
    # `test_insert_directo_no_ledger_falha_por_privilegio` tem de morder — e
    # tem de morder **por privilegio**, nao por `CHECK`: a linha que ele tenta e
    # deliberadamente valida em tudo o mais.
    ('revisao 0029: o trigger por instrucao volta a cobrir so o TRUNCATE', REV29,
     'BEFORE TRUNCATE OR DELETE OR UPDATE ON {EVENTOS}',
     'BEFORE TRUNCATE ON {EVENTOS}',
     "tests_pagamentos"),
    # **Esta mutacao substitui a do por linha, e a troca e consequencia do
    # KAM-175.** Era `BEFORE UPDATE OR DELETE ON {EVENTOS}` ->
    # `BEFORE UPDATE ON {EVENTOS}`, no `payment_events_imutavel`: um `DELETE` no
    # ledger passava a correr para quem tivesse o privilegio. Depois de o por
    # instrucao passar a `BEFORE TRUNCATE OR DELETE OR UPDATE`, essa mutacao
    # **sobreviveria** — o `DELETE` continua recusado pelo outro *trigger*, e o
    # por linha ficou estritamente redundante (medido). Uma mutacao que nao se
    # consegue matar nao mede cobertura: mede so que alguem a escreveu.
    #
    # A que fica mede a barreira que **da** a propriedade. Retirar o
    # `OR DELETE OR UPDATE` repoe exactamente o defeito que o KAM-175 fechou: um
    # `DELETE` e um `UPDATE` cujo predicado nao casa com linha nenhuma voltam a
    # devolver `DELETE 0` / `UPDATE 0` a quem tem o privilegio — o
    # superutilizador, que e quem o `deny_mutation` existe para prender. Tem de
    # morrer no `TestBarreiraNaoDependeDeQuantasLinhas`, nos dois ensaios
    # separados (o do `DELETE` e o do `UPDATE`), e o `TRUNCATE` e o `DELETE` com
    # linhas ficam verdes de qualquer forma — e por isso que a correccao precisa
    # dos casos sem linhas e nao se deixa provar pelos que ja existiam.
    ('revisao 0029: os triggers do ledger deixam de ser ALWAYS', REV29,
     'op.execute("ALTER TABLE " + EVENTOS + " ENABLE ALWAYS TRIGGER payment_events_imutavel")',
     'pass  # sem ENABLE ALWAYS',
     "tests_pagamentos"),
    # Um `SET session_replication_role = replica` salta os *triggers* de
    # omissao, e com ele um `UPDATE` no ledger passa. O
    # `TestTriggersSaoAlways` le o `tgenabled` do catalogo e tem de recusar o
    # `'O'`.
    ('revisao 0029: o sistema passa a poder confirmar um pagamento', REV29,
     'AUTENTICACOES_QUE_CONFIRMAM = ("\'hmac\'", "\'consulta\'", "\'manual\'")',
     'AUTENTICACOES_QUE_CONFIRMAM = ("\'hmac\'", "\'consulta\'", "\'manual\'", "\'sistema\'")',
     "tests_pagamentos"),
    # **A decisao deste ticket, atacada.** Com o `sistema` na restricao, a
    # plataforma confirma um pagamento sem ninguem o ter autenticado — que e
    # exactamente o que o dominio do quarto valor existe para impedir. O
    # `test_o_check_recusa_confirmado_autenticado_por_sistema` tem de o matar.
    ('revisao 0035: a porta deixa de comparar o valor com a cobranca', REV35,
     'IF p_valor_minor <> v_charge.amount_minor THEN',
     'IF false THEN',
     "tests_pagamentos"),
    # O G4 desaparece do unico sitio onde pode viver: **nenhum `CHECK` o pode
    # fazer**, porque nenhuma restricao de `payment_events` le o `amount_minor`
    # da `payment_charges`. Um pagamento a menos passa a confirmar a cobranca.
    ('revisao 0035: a porta deixa de comparar a conta com a cobranca', REV35,
     '''IF p_account_id IS NULL
             OR p_account_id IS DISTINCT FROM v_charge.account_id THEN''',
     'IF false THEN',
     "tests_pagamentos"),
    # O G2 do §5: um evento de outra conta (outra entidade EMIS) passa a
    # confirmar esta cobranca.
    ('revisao 0035: o G2 volta ao <>, e um account_id nulo salta-o', REV35,
     '''IF p_account_id IS NULL
             OR p_account_id IS DISTINCT FROM v_charge.account_id THEN''',
     'IF p_account_id <> v_charge.account_id THEN',
     "tests_pagamentos"),
    # **A mutacao que a revisao adversarial pagou.** `NULL <> x` avalia a
    # `NULL`, o `IF` nao dispara, e o `INSERT` grava o `account_id` **da
    # cobranca** — pelo que nao ha `NOT NULL` que o apanhe depois. Isto e,
    # `p_account_id => NULL` saltava o G2 em silencio e confirmava o pagamento.
    # O `TestOG2ComContaNula` tem de a matar.
    ('revisao 0029: a cobranca volta a poder nascer paga', REV29,
     """          IF NEW.estado <> 'iniciada' THEN""",
     '          IF false THEN',
     "tests_pagamentos"),
    # **A quinta via**, que e o achado mais grave da revisao adversarial: o
    # `kamba_app` tem `INSERT` na `payment_charges`, e sem este *trigger* um
    # `INSERT` com `estado = 'paga'` passava e deixava uma cobranca paga com
    # **zero** eventos no ledger — que o *job* do §8 nao detecta, porque so
    # compara cobrancas **com** eventos. O `TestAQuintaVia` tem de a matar.
    ('revisao 0029: as vistas voltam a nao ter GRANT', REV29,
     '''    for papel in (PAPEL_DA_APP, PAPEL_DE_LOTE, PAPEL_DE_AUDITORIA):
        op.execute(f"GRANT SELECT ON platform.v_payment_events_audit TO {papel}")''',
     '    pass  # sem GRANT nas vistas',
     "tests_pagamentos"),
    # Sem `GRANT`, uma vista nao e lida por papel nenhum (`42501 permission
    # denied for view`) — e a ancora externa do §8 falhava na primeira execucao
    # real. Nenhum ensaio o via antes do `TestPrivilegiosDasVistas`: os de
    # catalogo inspeccionam como administrador e o `test_privilegios.py` nao tem
    # matriz para vistas.
    ('revisao 0029: o elo perde as colunas de atribuicao', REV29,
     '''    "decisao",
    "motivo",
    "actor_kind",
    "actor_id",
    "payload_hash",''',
     '''    "decisao",
    "payload_hash",''',
     "tests_pagamentos"),
    # Com o `motivo`, o `actor_kind` e o `actor_id` fora do elo, reescreve-se a
    # **atribuicao do acto humano** sem a cadeia dar por nada — e «confirmacao
    # humana **auditada**» do §7.1 e precisamente isso. O
    # `test_toda_a_coluna_esta_no_elo_ou_declarada_fora` tem de a matar, porque
    # compara a lista com o catalogo e nao com a assinatura da funcao.
    ('revisao 0029: a politica do token volta ao USING (true)', REV29,
     '          USING (webhook_token = {PREDICADO_DO_TOKEN})',
     '          USING (true)',
     "tests_pagamentos"),
    # Com `USING (true)`, o papel dos *webhooks* passa a ver **todas** as contas
    # — e o `resolve_webhook_token` devolve a primeira que a tabela der em vez
    # da que o *token* nomeia. E a forma que a revisao adversarial mediu como
    # enumeravel; aqui o que a mata e o
    # `test_um_token_desconhecido_resolve_a_zero_linhas`.
    ('revisao 0035: a porta perde o FOR UPDATE da cobranca', REV35,
     'WHERE id = p_charge_id FOR UPDATE;',
     'WHERE id = p_charge_id;',
     "tests_pagamentos"),
    # As vinte sessoes concorrentes deixam de ser serializadas: `1 + count(*)`
    # le o mesmo numero em todas e dezanove levam `23505`. **E a mutacao que o
    # passo de canario do `test_concorrencia.py` ja constroi a mao** — esta
    # ataca a revisao de producao, e o `test_vinte_chamadas_concorrentes_dao_1_a_20`
    # tem de a matar.
    ('guarda de telefone: o ledger volta a recusar um UUID no conteudo', REV_GUARDA_UUID,
     '    "platform.append_payment_event(uuid,text,uuid,bigint,text,boolean,text,text,text,uuid,text,jsonb,timestamptz)",\n',
     ""),
    ('guarda de telefone: o ledger volta a recusar um UUID no motivo', REV_GUARDA_UUID,
     '    "platform.append_payment_event(uuid, text, uuid, bigint, text, boolean, text, text, text, uuid, text, jsonb, timestamptz)",\n',
     ""),
    ('revisao 0035: o payload do evento deixa de passar pela guarda de PII', REV35,
     "IF p_payload::text ~ '\\+?244 ?9[0-9]{{8}}'",
     "IF false AND p_payload::text ~ '\\+?244 ?9[0-9]{{8}}'",
     "tests_pagamentos"),
    # A caixa de privacidade do DoD deixa de ser uma barreira e volta a ser uma
    # convencao. Num ledger *append-only* isso e pior do que noutra tabela: um
    # telefone que entre nao sai, nem com `UPDATE`.
    # ------------------------------------- KAM-055, os eventos de pagamento
    #
    # Tres, e cada uma ataca **uma** barreira que a revisao `0035` traz. A
    # escolha e a da lista acima: primeiro a que deixaria pagar a encomenda de
    # outro tenant, depois a que deixaria emitir sem autenticacao, por fim a que
    # deixaria publicar um envelope que o contrato recusa.
    #
    # **Nenhuma delas muta so a funcao: todas mutam a ligacao.** A primeira
    # tira o `tenant_id` da FK — a funcao continua a existir e a referenciar a
    # `orders_mirror`, e o que muda e **a que** linha ela liga. E a licao que o
    # KAM-179 escreveu: uma funcao correcta ligada ao sitio errado passa todos
    # os ensaios dela.
    ('revisao 0035: a FK da cobranca deixa de levar o tenant_id', REV35,
     f'''        f"ALTER TABLE {{COBRANCAS}} "
        f"  ADD CONSTRAINT {{FK_DAS_COBRANCAS}} "
        f"  FOREIGN KEY (tenant_id, order_id) "
        f"  REFERENCES {{ENCOMENDAS}} (tenant_id, id)"''',
     f'''        f"ALTER TABLE {{COBRANCAS}} "
        f"  ADD CONSTRAINT {{FK_DAS_COBRANCAS}} "
        f"  FOREIGN KEY (order_id) "
        f"  REFERENCES {{ENCOMENDAS}} (id)"''',
     "tests_pagamentos"),
    # **A mutacao mais importante das tres**, e e a classe ISO-58: com a FK
    # simples, a encomenda **existe** e a cobranca do tenant A aponta para a de
    # B sem nada a impedir. O `test_uma_cobranca_para_encomenda_inexistente_e_
    # recusada` **sobrevive** a isto de proposito (um `uuid` aleatorio continua
    # a nao existir em lado nenhum); quem a tem de matar e o
    # `test_uma_cobranca_para_encomenda_de_outro_tenant_e_recusada`, que e o
    # unico com dois tenants. Sem ele, a lista ficava com uma mutacao viva.
    ('revisao 0035: o payload deixa de exigir authn_ok', REV35,
     '            IF p_authn_ok IS NOT TRUE THEN',
     '            IF false THEN',
     "tests_pagamentos"),
    # «Nunca existe um emitido sem o `authn_ok=true` correspondente no ledger»
    # (criterio 2) volta a ser convencao de quem enche o mapa. O
    # `test_o_payload_recusa_um_confirmado_sem_autenticacao` tem de a matar, nos
    # dois tipos.
    ('revisao 0035: o evento volta a agregar pela cobranca', REV35,
     "              v_evt_tipo, v_evt_versao, v_charge.tenant_id, 'order',",
     "              v_evt_tipo, v_evt_versao, v_charge.tenant_id, 'payment_charge',",
     "tests_pagamentos"),
    # O defeito que a `0035` existe para fechar, reposto: um envelope com
    # `agregado.tipo = 'payment_charge'` e um `const: "order"` no esquema do
    # evento. **A mutacao e no argumento e nao no `payload`**, e isso e
    # deliberado: o `payload` continua certo, pelo que so um ensaio que confronte
    # o envelope **inteiro** com o ficheiro de contrato a apanha — e e o
    # `test_o_envelope_da_porta_valida_contra_o_esquema`. Um ensaio que olhasse
    # so para o `payload` sobrevivia a isto.
    #
    # ---------------------------------------------------------------------
    # As tres que a revisao adversarial pediu: **uma por ensaio novo**.
    #
    # A lista acima mutava so a FK da `payment_charges`, pelo que tirar o
    # `tenant_id` as outras duas ficava vivo — e era a mesma classe ISO-58 nas
    # tres. As duas primeiras pagam isso; a terceira paga o objecto que faltava
    # a medicao do `downgrade`.
    #
    # **O alvo da FK nao leva mutacao propria, e isso e deliberado:** apontar
    # uma delas a outra tabela precisa de um `(tenant_id, id)` unico nessa
    # tabela para o `ALTER` sequer passar, e uma mutacao que faca a migracao
    # falhar mede o `alembic` e nao o ensaio. O que prende o alvo e o
    # `test_as_fk_sao_compostas_sem_cascata_e_nao_diferidas`, que passou a
    # afirmar o `confrelid` e as colunas dos dois lados pelo nome.
    ('revisao 0035: a FK do ledger deixa de levar o tenant_id', REV35,
     f'''        f"  ADD CONSTRAINT {{FK_DOS_EVENTOS}} "
        f"  FOREIGN KEY (tenant_id, order_id) "
        f"  REFERENCES {{ENCOMENDAS}} (tenant_id, id)"''',
     f'''        f"  ADD CONSTRAINT {{FK_DOS_EVENTOS}} "
        f"  FOREIGN KEY (order_id) "
        f"  REFERENCES {{ENCOMENDAS}} (id)"''',
     "tests_pagamentos"),
    # A FK que o criterio 8 nomeia a par da da cobranca, e a que o modulo diz
    # que «custa». Quem a mata e o
    # `test_um_evento_para_encomenda_de_outro_tenant_e_recusado`; o caso
    # positivo do `MATCH SIMPLE` que ja existia **sobrevive** a isto de
    # proposito — um nulo continua a passar numa FK simples.
    ('revisao 0035: a FK do reembolso deixa de levar o tenant_id', REV35,
     f'''        f"  ADD CONSTRAINT {{FK_DOS_REEMBOLSOS}} "
        f"  FOREIGN KEY (tenant_id, order_id) "
        f"  REFERENCES {{ENCOMENDAS}} (tenant_id, id)"''',
     f'''        f"  ADD CONSTRAINT {{FK_DOS_REEMBOLSOS}} "
        f"  FOREIGN KEY (order_id) "
        f"  REFERENCES {{ENCOMENDAS}} (id)"''',
     "tests_pagamentos"),
    # A terceira FK, que nao esta no criterio e que nao tinha ensaio nenhum
    # antes desta revisao adversarial: o reembolso de A a apontar para a
    # encomenda de B, que e a incoerencia do par que a divida nomeia.
    ('revisao 0035: o downgrade deixa o comentario do KAM-055', REV35,
     '    _porta(PASSO_SETE_DO_0029, CODA_DA_0029)',
     '    _porta(PASSO_SETE_DO_0029, CODA_DO_0035)',
     "tests_pagamentos"),
    # O defeito que estava no ficheiro: o `_porta` emitia o `COMMENT` sempre
    # igual, e uma base em `0034` ficava com o catalogo a descrever a porta da
    # `0035`. **Nenhum ensaio ficava vermelho** — o `pg_get_functiondef` nao
    # traz o `COMMENT` —, e e por isso que esta mutacao existe: ela repoe
    # exactamente o defeito, e quem a tem de matar e o
    # `test_o_downgrade_repoe_o_comentario_da_0029`.
    # KAM-069 (revisao `0036`): o *gate* de transferencia do ADR-008. Quatro
    # mutacoes, uma por propriedade que a revisao existe para ter, e as quatro
    # morrem em `db/tests/test_destinos_schema.py`.
    ('revisao 0036: a unicidade volta a tratar os nulos como distintos', REV36,
     "UNIQUE NULLS NOT DISTINCT (tenant_id, provider, country, purpose)",
     "UNIQUE (tenant_id, provider, country, purpose)"),
    # **A forma que parece correcta e nao restringe nada.** Em PostgreSQL um
    # nulo e distinto de outro nulo numa `UNIQUE`, pelo que dois destinos
    # **globais** para o mesmo `(provider, country, purpose)` passam os dois —
    # um `pendente` e um `autorizado` — e a porta le o que lhe calhar primeiro.
    # O `test_a_unicidade_trata_os_nulos_como_iguais` tem de a matar, e o
    # `test_o_mesmo_trio_passa_em_tenants_diferentes` e o canario que impede a
    # correccao oposta (uma unicidade sem o tenant).
    ('revisao 0036: o autorizado deixa de exigir a checklist', REV36,
     """            CONSTRAINT tenant_destinations_autorizado_com_checklist_ck
                CHECK (status <> 'autorizado'
                       OR (contrato_ref IS NOT NULL
                           AND retencao_zero
                           AND sem_treino)),
""",
     ""),
    # O criterio 6 deixa de ter barreira: um destino passa a `autorizado` com
    # `apd_ref` e **sem** contrato arquivado, sem retencao zero e sem
    # nao-treino — uma autorizacao que ninguem consegue mostrar a APD. O
    # `test_autorizado_sem_checklist_completa_e_recusado` tem de a matar, e
    # repare-se que o `CHECK` do criterio 1 **continua la**: e por isso que
    # aquele teste poe o `apd_ref` presente.
    ('revisao 0036: o pendente passa a poder ter janela de validade', REV36,
     """            CONSTRAINT tenant_destinations_sem_janela_ck
                CHECK (status IN ('autorizado', 'revogado')
                       OR (autorizado_em IS NULL AND revogado_em IS NULL))
""",
     "            CONSTRAINT tenant_destinations_sem_janela_ck CHECK (true)\n"),
    # Uma linha `pendente` com `autorizado_em` preenchido passa a ser legal, e a
    # vista do criterio 7 **le as chamadas dela como conformes** — porque a
    # juncao olha para a janela e nao para o `status`. As duas leitoras da
    # tabela passam a discordar, e a que decide a transferencia e a mais
    # permissiva. O `test_a_janela_nao_se_contradiz` tem de a matar.
    # ------------------------------- KAM-069, a vista contra a porta (achado 1)
    #
    # Na `0198`, que recria a vista (KAM-558): na `0036` ja nao mudavam nada, e a noite de
    # 2026-12-29 deu as quatro como vivas.
    #
    # Quatro mutacoes sobre a `v_transfer_audit`, e cada uma ataca **uma** das
    # quatro propriedades que a fazem ser tao estrita como a porta. A revisao
    # adversarial encontrou tres delas em falta na primeira versao.
    ('transferencia: a vista perde a janela e le o estado de hoje', REV_DA_TRANSFERENCIA,
     """                       AND d.autorizado_em IS NOT NULL
                       AND d.autorizado_em <= c.ts
                       AND (d.revogado_em IS NULL OR d.revogado_em > c.ts))""",
     "                       AND d.autorizado_em IS NOT NULL)"),
    # O criterio 7 pede «no momento da chamada» e isto responde «desde sempre»:
    # as chamadas de antes da autorizacao deixam de ser violacao — **autorizar
    # um destino apaga as violacoes anteriores** —, e as de depois de uma
    # revogacao passam a ser conformes. E um registo de conformidade a
    # limpar-se a si proprio. O `test_a_janela_decide_e_nao_o_estado_de_hoje`
    # tem de a matar.
    # **Muta a constante e nao o texto do SQL**, e a razao e mecanica: com a
    # reescrita da vista o filtro de finalidade aparece **quatro** vezes no
    # texto (duas em cada metade do semi-*join*), e uma mutacao tem de casar
    # exactamente uma. Juntar-lhe `segredos` reproduz o defeito **nos quatro sitios ao mesmo tempo**, e e
    # o defeito exacto: um destino autorizado so para `segredos` passa a cobrir
    # uma chamada ao modelo.
    ('transferencia: a vista aceita qualquer finalidade de transferencia', REV_DA_TRANSFERENCIA,
     """DE_MODELO = "'conversa', 'embeddings', 'visao'\"""",
     """DE_MODELO = "'conversa', 'embeddings', 'visao', 'segredos'\""""),
    # Um destino autorizado so para `segredos` — o cofre, que por regra nao
    # recebe dado pessoal nenhum — passa a cobrir uma chamada ao modelo, e a
    # vista diz conforme uma transferencia que o *gate* recusou. O
    # `test_um_destino_de_outra_finalidade_nao_cobre_a_chamada` tem de a matar,
    # e o `test_as_tres_finalidades_de_modelo_cobrem` e o canario que impede a
    # correccao oposta.
    ('transferencia: a vista perde a precedencia da linha do tenant', REV_DA_TRANSFERENCIA,
     """                    AND (d.tenant_id = c.tenant_id
                         OR (d.tenant_id IS NULL
                             AND NOT EXISTS (
                               SELECT 1
                                 FROM {DESTINOS} e
                                WHERE e.tenant_id = c.tenant_id
                                  AND e.provider = c.fornecedor
                                  AND e.purpose IN ({DE_MODELO})
                             )))
                    AND NOT (""",
     """                    AND (d.tenant_id = c.tenant_id OR d.tenant_id IS NULL)
                    AND NOT (""",
     "tests"),
    # **A forma que a primeira versao tinha**, e o achado 1 da revisao
    # adversarial: uma linha global `autorizado` passa a cobrir a chamada mesmo
    # quando o tenant tem a sua propria linha `negado` para o mesmo par. A porta
    # nega (`aplicaveis = especificas or globais`) e a vista dizia conforme. O
    # `test_a_linha_do_tenant_tapa_a_global_tambem_na_vista` tem de a matar.
    #
    # **Troca so a segunda ocorrencia** — a do `EXISTS` —, que e a que decide se
    # uma aplicavel reprova; a primeira (a do `NOT EXISTS`) decide se **ha**
    # aplicaveis, e trocar as duas media duas coisas ao mesmo tempo.
    ('transferencia: a vista volta a bastar-lhe uma linha autorizada', REV_DA_TRANSFERENCIA,
     """               OR EXISTS (""",
     """               OR NOT EXISTS (""",
     "tests"),
    # A conjuncao do passo 4 vira disjuncao: **uma** linha autorizada basta, e um
    # fornecedor com `ZA autorizado` e `US pendente` passa a ser conforme — a
    # chamada nao escolhe o pais, e a porta falha fechada sobre a **uniao**. O
    # `test_uma_aplicavel_que_nao_autoriza_e_violacao_na_vista` tem de a matar.
    # ------------------------------ KAM-051, a oferta viva e a sua ligacao
    #
    # Cinco mutacoes sobre a `v_oferta_viva`, e a **primeira e a da ligacao**:
    # uma vista correcta ligada ao sitio errado passa todos os ensaios dela, e e
    # por isso que ela vem antes das outras quatro, que atacam predicados.
    ('oferta viva: o product_ref passa a ser o nome', REV_VARIANTES,
     "                 o.sku     AS product_ref,\n                 o.sku,\n                 o.nome,\n                 CASE",
     "                 o.nome    AS product_ref,\n                 o.sku,\n                 o.nome,\n                 CASE", PRODUTOS),
    # **A mutacao que mede a ligacao e nao a funcao.** A coluna continua a
    # existir, continua a chamar-se `product_ref`, continua a ser `text` e
    # continua a ler-se sem erro — e um ensaio que fizesse
    # `SELECT product_ref FROM v_oferta_viva` ficava **verde**. O que morre e o
    # *join* do indice: nenhum candidato traz o nome, pelo que nada casa e a tool
    # devolve sempre vazio — a pesquisa deixa de encontrar qualquer produto, em
    # silencio. E leva o criterio 6 com ela: por aquela coluna nao ha indice de
    # chave primaria que cubra o *join*. O
    # `test_o_join_e_por_product_ref_e_nao_pelo_nome` tem de a matar,
    # e ele semeia o `nome` **diferente do `sku`**, sem o que os dois casavam.
    ('oferta viva: a vista deixa de correr como quem a consulta', REV_VARIANTES,
     "        CREATE OR REPLACE VIEW {VISTA}\n          WITH (security_invoker = true) AS",
     "        CREATE OR REPLACE VIEW {VISTA} AS", PRODUTOS),
    # A vista volta a correr com os privilegios do **dono**. Matam-na o
    # `test_a_vista_tem_security_invoker` (pela opcao) e o
    # `test_so_o_kamba_app_le_a_vista_e_so_por_cima_do_privilegio` (pelo
    # comportamento), mais o `verificar_vistas` do *gate* 6, que exige a opcao em
    # todas as vistas sem lista de excepcoes.
    #
    # **E o que a nao mata e o ensaio cruzado de tenants, ao contrario do que
    # este comentario dizia na primeira versao.** A revisao adversarial mediu o
    # argumento e tem razao: sem a opcao a vista corre como o dono
    # `kamba_migrator`, que e `NOBYPASSRLS` (`db/bootstrap.py`) e que o
    # `FORCE ROW LEVEL SECURITY` da `offer_terms` vincula; e o predicado da
    # `tenant_iso` (`db/rls.py`) le a **GUC da sessao**, que e a mesma nos dois
    # casos. Logo a leitura de A no contexto de B da zero linhas com a opcao e
    # sem ela, e um ensaio cruzado nao distingue nada — o que distingue e o
    # **privilegio**: so com `security_invoker` e que a leitura da vista exige
    # `SELECT` na tabela a quem a consulta. E a mesma forma que a `0015` usa, que
    # nomeia o `verificar_vistas` em vez de inventar um comportamento.
    ('oferta viva: o sob_consulta tambem degrada para a_partir_de', REV_VARIANTES,
     """THEN coalesce(r.preco_tipo, 'sob_consulta')
                   WHEN o.preco_tipo = 'fixo'
                        AND o.preco_valido_ate IS NOT NULL
""",
     """THEN coalesce(r.preco_tipo, 'sob_consulta')
                   WHEN o.preco_valido_ate IS NOT NULL
""", PRODUTOS),
    # Sem a guarda do modo, um `sob_consulta` fora de validade sai como
    # `a_partir_de` — e afirma um **minimo que ninguem cotou**, sobre um
    # `preco_minor` que o `offer_terms_preco_ck` garante **nulo**. E o mesmo
    # defeito que aquele `CHECK` recusa do outro lado, e o validador de citacao
    # do KAM-032 passava a ler um modo com numero onde nao ha numero. O
    # `test_um_sob_consulta_caducado_nao_passa_a_a_partir_de` tem de a matar.
    ('oferta viva: a validade do preco le-se ao contrario', REV_VARIANTES,
     """THEN coalesce(r.preco_tipo, 'sob_consulta')
                   WHEN o.preco_tipo = 'fixo'
                        AND o.preco_valido_ate IS NOT NULL
                        AND o.preco_valido_ate < now()""",
     """THEN coalesce(r.preco_tipo, 'sob_consulta')
                   WHEN o.preco_tipo = 'fixo'
                        AND o.preco_valido_ate IS NOT NULL
                        AND o.preco_valido_ate > now()""", PRODUTOS),
    # A regra 2 do `docs/tecnica/03` secao 7.1 inverte-se: um preco **dentro** da
    # validade passa a ler-se como `a_partir_de` e um **caducado** continua
    # `fixo`. E a forma mais caro de errar isto, porque o agente cita como preco
    # firme exactamente o preco em que o dono ja nao se compromete. Precisa dos
    # **dois** casos para morrer — o `test_um_fixo_fora_de_validade_sai_como_a_partir_de`
    # e o `test_um_fixo_dentro_da_validade_sai_fixo` —, e e por isso que o
    # controlo positivo nao e decorativo.
    ('oferta viva: o rascunho passa a publicado', REV_VARIANTES,
     """                 (o.estado = 'publicado'
                  AND o.deleted_at IS NULL
                  AND o.categoria_restrita IS NULL
                  AND (o.eixos""",
     """                 (o.estado <> 'pausado'
                  AND o.deleted_at IS NULL
                  AND o.categoria_restrita IS NULL
                  AND (o.eixos""", PRODUTOS),
    # **A mutacao que a primeira versao desta lista nao tinha, e que a revisao
    # adversarial mediu.** O `rascunho` e a **omissao** do `offer_terms.estado`
    # (`DEFAULT 'rascunho'`, revisao `0028`): e o estado de toda a oferta que o
    # dono comecou e nunca publicou. Com esta troca, todas elas passam a
    # `publicado = true` e chegam ao indice — o agente oferece rascunhos, com
    # preco, de produtos que ninguem decidiu vender. E o `arquivado` entra com
    # elas.
    #
    # Antes de o `rascunho` entrar no `CASOS_NAO_PUBLICAVEIS`, esta mutacao
    # sobrevivia a **todas** as asercoes da suite: os quatro casos que havia
    # (`pausado`, `arquivado`, restrito, apagado) deixavam-na viva pelo
    # `pausado`, que a forma mutada continua a recusar. O
    # `test_cada_condicao_sozinha_tira_o_publicado` tem de a matar no valor da
    # coluna, e o `test_a_leitura_do_indice_devolve_zero_linhas_para_cada_uma` na
    # leitura composta.
    ('oferta viva: o publicado deixa de olhar para o soft delete', REV_VARIANTES,
     """                  AND o.deleted_at IS NULL
                  AND o.categoria_restrita IS NULL
                  AND (o.eixos""",
     """                  AND o.categoria_restrita IS NULL
                  AND (o.eixos""", PRODUTOS),
    # Um produto **apagado** volta a `publicado = true` e chega ao indice: o
    # *soft delete* do secao 5.6 deixa de ter efeito na leitura, e em
    # `offer_terms` apagar **e** escrever o `deleted_at` — nao ha `DELETE` para o
    # `kamba_app`. O agente passa a oferecer o que o dono retirou. A conjuncao do
    # criterio 2 tem tres condicoes e esta e a que nenhum dos outros parametros
    # alcanca, e e por isso que o `criar_oferta` da suite teve de a ganhar. O
    # `test_cada_condicao_sozinha_tira_o_publicado` tem de a matar no valor da
    # coluna, e o `test_a_leitura_do_indice_devolve_zero_linhas_para_cada_uma` na
    # leitura composta.
    # ------------------------------------------- KAM-070 (revisao `0038`)
    #
    # Oito mutacoes, e cada uma ataca **uma** lista fechada do *gate* 8 — a que
    # a propagacao desta revisao teve de ir preencher. Sao a prova de que a
    # lista esta la a fazer trabalho: uma tabela nova custou **dezassete**
    # listas, e o sintoma de uma que falte aparece longe da causa.
    ('revisao 0038: o prazo interno pode ser anterior a recepcao', REV38,
     """          CONSTRAINT dsar_requests_prazo_ordenado_ck
            CHECK (prazo_interno_at > recebido_at),
""",
     ""),
    # O que fica na base do `prazo_interno_at = recebido_at + 30 d` do criterio
    # 1 e **a ordenacao**, porque a soma nao e verificavel (`timestamptz +
    # interval` e `STABLE`: le o `TimeZone` da sessao). Sem este `CHECK` um
    # pedido nasce com o prazo **antes** da recepcao, e o varrimento do criterio
    # 8 alerta — ou dispara os 20 dias — sobre um pedido que acabou de chegar.
    # Quem a mata e o `test_as_restricoes_sao_as_esperadas` do
    # `db/tests/test_inventario.py`, pela lista fechada de `CHECK` por nome.
    ('revisao 0038: a unicidade do pedido aberto deixa de ser parcial', REV38,
     """          ON {PEDIDOS} (tenant_id, contact_id, tipo)
          WHERE estado <> 'concluido'
""",
     """          ON {PEDIDOS} (tenant_id, contact_id, tipo)
"""),
    # **O predicado e metade da regra, e esta mutacao tira a metade que nao se
    # ve.** Com o indice total, dois pedidos do mesmo tipo pelo mesmo titular
    # deixam de poder existir **ao longo do tempo**: um apagamento em Marco
    # recusa o de Setembro, depois de o BSUID voltar a escrever e criar contacto
    # novo. O direito ao apagamento passa a gastar-se uma vez. Quem a mata e o
    # `test_os_indices_unicos_parciais_sao_os_esperados`, que compara a lista
    # com o que o `pg_indexes` traz de `indexdef LIKE '%WHERE%'` — sem
    # predicado, o indice sai da consulta e a lista deixa de casar.
    ('revisao 0038: o ledger perde a unicidade do escopo', REV38,
     """,
          CONSTRAINT erasure_ledger_escopo_uq UNIQUE (tenant_id, dsar_id, escopo)
""",
     """
"""),
    # **E o criterio 3 que cai, e nao uma restricao de forma.** O contrato
    # publicado do `privacy.erasure_applied` tem um campo de `payload`, o
    # `contact_id`, e **nao diz quem aplicou**: quem conta os seis consumidores
    # e esta unicidade. Sem ela, seis eventos do **mesmo** componente escrevem
    # seis linhas e o pedido fecha com cinco escopos por aplicar — titulares que
    # a plataforma diz ter apagado e nao apagou. Quem a mata e o
    # `test_as_restricoes_sao_as_esperadas`, pela lista fechada de `UNIQUE` por
    # nome.
    ('revisao 0038: o ledger deixa de ser append-only para quem escreve', REV38,
     '    op.execute(f"GRANT SELECT, INSERT ON {LEDGER} TO {PAPEL_DA_APP}")',
     '    op.execute(f"GRANT SELECT, INSERT, DELETE ON {LEDGER} TO {PAPEL_DA_APP}")'),
    # O ledger e *append-only* **por privilegio** e nao por *trigger*: nao ha
    # `deny_mutation` por baixo, pelo que a ausencia de `DELETE` e a unica coisa
    # que o faz ser o que e. Com `DELETE` nos quatro escritores, quem aplicou um
    # escopo apaga a linha que diz que o aplicou — e o registo que o criterio 6
    # le depois de um restauro passa a poder ser esvaziado por quem tem
    # interesse em que esteja vazio. Quem a mata e o
    # `test_privilegios_de_tabela` do `db/tests/test_privilegios.py`, pela
    # matriz `ESPERADO_POR_TABELA`.
    ('revisao 0038: o ledger ganha UPDATE por coluna para o lote', REV38,
     '    op.execute(f"GRANT SELECT ON {LEDGER} TO {PAPEL_DE_AUDITORIA}")',
     '    op.execute(f"GRANT SELECT ON {LEDGER} TO {PAPEL_DE_AUDITORIA}")\n'
     '    op.execute(f"GRANT UPDATE (aplicado_at) ON {LEDGER} TO {PAPEL_DE_LOTE}")'),
    # **Esta e a que a matriz de tabela nao pode ver**, e e a razao medida do
    # KAM-015 com outro nome: o `has_table_privilege(..., 'UPDATE')` devolve
    # `false` com ou sem um `GRANT UPDATE (coluna)`. Com ela, a linha que diz «o
    # STO apagou em T» reescreve-se para outro instante, e uma reaplicacao
    # depois de um restauro le o ledger por `(contact_id, aplicado_at)` — isto
    # e, a mutacao nao apaga a prova, desloca-a. Quem a mata e o
    # `test_privilegios_por_coluna_nas_tabelas_com_matriz`, e **so** ele: e por
    # isso que a `erasure_ledger` esta em `TABELAS_COM_MATRIZ_DE_COLUNA` sem ter
    # privilegio de coluna nenhum, como a `payment_events`.
    ('revisao 0038: o pedido aceita tenant_id nulo', REV38,
     """          tenant_id         uuid NOT NULL
""",
     """          tenant_id         uuid
"""),
    # Um pedido do titular e **sempre** de um tenant: aqui o nulo nao tem o
    # significado que o criterio 1 do KAM-069 deu aos destinos globais de
    # infra-estrutura. Com a coluna anulavel, a `tenant_iso` com o `NULLIF` do
    # `db/rls.py` deixa de casar a linha — um pedido que nenhum contexto de
    # tenant ve e um pedido que ninguem trata, e o prazo corre. Morre duas
    # vezes, de proposito: no `test_catalogo` (o `tenant_id` anulavel que nao
    # esta em `ANULAVEIS`) e no inventario de colunas, que afirma a nulidade de
    # cada uma.
    ('revisao 0038: o UPDATE do pedido passa a poder empurrar o prazo', REV38,
     'UPDATE_DO_PEDIDO = ("estado", "concluido_at")',
     'UPDATE_DO_PEDIDO = ("estado", "concluido_at", "prazo_interno_at")'),
    # **Um `GRANT` de uma palavra, e e o prazo legal que cai.** Quem corre o
    # varrimento do criterio 8 passa a poder adiar o prazo do pedido em vez de o
    # cumprir, e o alerta dos 20 dias nunca dispara — nao ha vencimento porque o
    # prazo foge. Nenhuma matriz de tabela ve a coluna a mais; quem a mata e o
    # `test_privilegios_por_coluna_nas_tabelas_com_matriz`, contra a lista
    # exacta de `COLUNAS_POR_PAPEL`.
    ("accao do registo: o dominio da accao fica sem a rectificacao", REV_DA_ACCAO,
     'LITERAIS_DE_ACCAO = (\n'
     '    "\'price.update\', \'stock.adjust\', \'payment.manual_confirm\', "\n'
     '    "\'access.conversation\', \'batch.run\', \'breakglass.open\', \'audit.read\', "\n'
     '    "\'privacy.dsar_recusado\', \'privacy.dsar_rectificado\', "\n',
     'LITERAIS_DE_ACCAO = (\n'
     '    "\'price.update\', \'stock.adjust\', \'payment.manual_confirm\', "\n'
     '    "\'access.conversation\', \'batch.run\', \'breakglass.open\', \'audit.read\', "\n'
     '    "\'privacy.dsar_recusado\', "\n'),
    # **A oitava lista fechada desta revisao, e vive noutra bateria.** A `0038`
    # alarga o dominio de `audit_log.action` de sete para nove, e o `CHECK`
    # alargado a oito recusa o `privacy.dsar_rectificado`: a rectificacao do
    # criterio 7 deixa de poder escrever no registo — e o que o criterio manda
    # (**«escreve no `audit_log`»**) passa a ser impossivel, com a excepcao a
    # chegar em producao e nao aqui. Quem a mata e o
    # `test_o_dominio_do_check_e_o_desta_bateria` do `db/tests/test_auditoria.py`,
    # que confronta os **tres** sitios onde o dominio esta escrito (a tupla da
    # bateria, os literais da revisao e o catalogo), e o
    # `test_as_sete_accoes_passam`, que o insere.
    # ------------------------------------------- KAM-071 (revisao `0042`)
    #
    # Nove. **As duas primeiras mutam a ligacao entre o tenant e a instrucao**,
    # que e a unica barreira entre dois tenants: o `kamba_batch` tem
    # `BYPASSRLS`. E o primeiro caso que o bloco manda ficar vermelho.
    ('retencao: a purga dos consumidos deixa de filtrar o tenant', RET_JOBS,
     '        WHERE tenant_id = %s::uuid AND processado_at < %s""",\n)',
     '        WHERE (tenant_id = %s::uuid OR true) AND processado_at < %s""",\n)'),
    # A instrucao continua valida e com os mesmos dois parametros: apaga as
    # linhas de todos os tenants na janela. Quem a mata e o
    # `test_a_purga_de_a_nao_toca_em_b` do `db/tests/test_retencao_bd.py`, que
    # poe um hold em B e exige as linhas de B intactas.
    # As cinco seguintes sao a mesma mutacao nos outros caminhos por tenant, e
    # existem porque a revisao adversarial mediu que, sem elas, so um dos seis
    # estava provado: os outros cinco ficavam verdes com `OR true`. Quem as mata
    # e o `test_tudo_o_que_e_de_a_sai_e_nada_do_que_e_de_b`, que semeia uma
    # linha em cada tabela, em dois tenants, com hold em B.
    ('retencao: a purga do outbox deixa de filtrar o tenant', RET_JOBS,
     '    """DELETE FROM platform.events_outbox\n        WHERE tenant_id = %s::uuid\n',
     '    """DELETE FROM platform.events_outbox\n        WHERE (tenant_id = %s::uuid OR true)\n'),
    ('retencao: a purga da DLQ deixa de filtrar o tenant', RET_JOBS,
     '    """DELETE FROM platform.events_dlq\n        WHERE tenant_id = %s::uuid AND',
     '    """DELETE FROM platform.events_dlq\n        WHERE (tenant_id = %s::uuid OR true) AND'),
    ('retencao: a purga das aprovacoes deixa de filtrar o tenant', RET_JOBS,
     "          AND d.tenant_id = %s::uuid AND d.estado <> 'aberta'\n"
     '          AND d.resolvido_at IS NOT NULL AND d.resolvido_at < %s""",\n)',
     "          AND (d.tenant_id = %s::uuid OR true) AND d.estado <> 'aberta'\n"
     '          AND d.resolvido_at IS NOT NULL AND d.resolvido_at < %s""",\n)'),
    # **Nas mensagens e na midia ha duas barreiras e nao uma**, e as mutacoes
    # tiram as duas: tirar so uma sobrevivia, medido — nas mensagens a
    # subconsulta das conversas tambem filtra o tenant, e na midia o `SELECT`
    # que escolhe os `asset_id` tambem. Sobreviver a uma so e a defesa em
    # profundidade a funcionar, e nao um ensaio em falta.
    ('retencao: a purga das mensagens deixa de filtrar o tenant', RET_JOBS,
     '    """DELETE FROM platform.outbound_messages o\n'
     '        WHERE o.tenant_id = %s::uuid AND o.created_at < %s\n'
     '          AND o.contact_id IN (\n'
     '                SELECT c.contact_id FROM platform.conversations c\n'
     '                 WHERE c.tenant_id = %s::uuid\n',
     '    """DELETE FROM platform.outbound_messages o\n'
     '        WHERE (o.tenant_id = %s::uuid OR true) AND o.created_at < %s\n'
     '          AND o.contact_id IN (\n'
     '                SELECT c.contact_id FROM platform.conversations c\n'
     '                 WHERE (c.tenant_id = %s::uuid OR true)\n'),
    # KAM-576. Quem as mata: `tests_lote/test_apagamentos.py`, contra a base e com os papeis verdadeiros.
    ('apagamento a pedido: a retencao legal deixa de segurar', LOTE_APAGAR,
     """motivo: l["retido"] === true ? "retencao_legal" : l["da_loja"]""",
     """motivo: l["da_loja"]""",
     "tests_lote"),
    ('apagamento a pedido: uma retencao posta a meio ja nao para', LOTE_APAGAR,
     """=== "retencao_legal") throw new ParouAMeio("retencao_legal");""",
     """=== "retencao_legal" && false) throw new ParouAMeio("retencao_legal");""",
     "tests_lote"),
    ('apagamento a pedido: o comprovativo de um pagamento sai com as imagens', LOTE_APAGAR,
     "     AND ${NAO_E_COMPROVATIVO}\n   ORDER BY",
     "     AND true\n   ORDER BY",
     "tests_lote"),
    ('apagamento a pedido: a encomenda por acabar deixa de segurar o contacto', LOTE_APAGAR,
     """encomenda: l["encomenda"] === true,""",
     """encomenda: false,""",
     "tests_lote"),
    ('apagamento a pedido: o que se apaga deixa de filtrar a loja e a pessoa', LOTE_APAGAR,
     'const DO_CLIENTE = "tenant_id = $1::uuid AND contact_id = ANY($2::text[]::uuid[])";',
     'const DO_CLIENTE = "(tenant_id = $1::uuid AND contact_id = ANY($2::text[]::uuid[]) OR true)";',
     "tests_lote"),
    ('apagamento a pedido: as fichas que se juntam a meio ja nao se releem', LOTE_APAGAR,
     """if ((await lerFichas()).sort().join() !== [...fichas].sort().join()) throw new ParouAMeio(null);""",
     """""",
     "tests_lote"),
    ('apagamento a pedido: fecha com um sitio que falhou', LOTE_APAGAR,
     """    if (falhas > 0) return "falha";\n""",
     """""",
     "tests_lote"),
    ('apagamento a pedido: apaga com o assistente a responder', LOTE_APAGAR,
     """?.["minha"] !== true) return "em_conversa";""",
     """?.["minha"] === null) return "em_conversa";""",
     "tests_lote"),
    ('apagamento a pedido: o pedido so se escreve fora quando se apaga', LOTE_APAGAR,
     "if (p.fora !== null && d.aplicados.size === 0 && !this.#escritosFora.has(d.dsarId)) {",
     "if (p.fora !== null && d.aplicados.size > 0 && !this.#escritosFora.has(d.dsarId)) {",
     "tests_lote"),
    ('depois de repor uma copia: repetir faz pedidos para fichas ja apagadas', LOTE_REAPLICAR,
     "AND c.merged_into IS NULL AND c.erased_at IS NULL)",
     ")",
     "tests_lote"),
    ('depois de repor uma copia: so se repoe a ficha do pedido', LOTE_REAPLICAR,
     "for (const ficha of new Set([a.contactId, ...a.fichas])) {",
     "for (const ficha of [a.contactId]) {",
     "tests_lote"),
    # KAM-576, a correccao do telefone. Quem as mata: `tests_entrada/test_corrigir_telefone.py`.
    ('corrigir telefone: a conta do numero antigo continua a abrir a ficha', ID_SERVICO,
     """        await executar(cliente, SQL.APAGAR_ENDPOINTS, [tenant, alvo.id]);
        // KAM-208: o pseudónimo era do número antigo.""",
     """        await executar(cliente, SQL.APAGAR_TELEFONES, [tenant, alvo.id]);
        // KAM-208: o pseudónimo era do número antigo.""",
     "tests_entrada"),
    ('corrigir telefone: acabar uma correccao tira a conta que ja entrou', ID_SERVICO,
     "if (contacto === alvo.id) return { contactId: alvo.id, jaEra: true, linhas: 0 };\n        if (contacto !== null)",
     "if (contacto !== null && contacto !== alvo.id)",
     "tests_entrada"),
    ('corrigir telefone: o dono da loja muda de numero por aqui', "services/worker-canal/src/corrigir_telefone.ts",
     """?.["da_loja"] !== false)""",
     """?.["da_loja"] === undefined)""",
     "tests_entrada"),
    ('corrigir telefone: o dono com a ficha juntada muda de numero por aqui', "services/worker-canal/src/corrigir_telefone.ts",
     "SQL_DA_LOJA, [tenantId, fichas]",
     "SQL_DA_LOJA, [tenantId, [contactId]]",
     "tests_entrada"),
    # KAM-576, a copia dos dados. Quem as mata: `tests_lote/test_copia_dos_dados.py`, e a do envio o `resposta.bd.test.ts`.
    ('copia dos dados: deixa de filtrar a pessoa', LOTE_COPIA,
     "AND ${tabela}.contact_id = ANY($2::text[]::uuid[])`;",
     "AND (${tabela}.contact_id = ANY($2::text[]::uuid[]) OR true)`;",
     "tests_lote"),
    ('copia dos dados: o endereco deixa de ter prazo', LOTE_COPIA,
     "     AND d.copia_em > now() - make_interval(mins => $2::int)\n",
     "     AND $2::int IS NOT NULL\n",
     "tests_lote"),
    ('copia dos dados: uma loja encerrada continua a dar a copia', LOTE_COPIA,
     " AND t.estado <> 'encerrado'\n",
     "\n",
     "tests_lote"),
    ('copia dos dados: o endereco da-se sem pedido', "packages/core-ts/src/resposta/copia.ts",
     " AND tipo = 'exportacao'\n            AND (estado <> 'concluido' OR recebido_at > now() - interval '1 hour')",
     " AND tipo = 'exportacao'",
     SAIDA),
    # KAM-577. Quem as mata: `tests_lote/test_passar_chaves.py`, com o comando e os papeis verdadeiros.
    ('passar chaves: uma chave destruida volta a ter embrulho', PASSAR_CONSULTAS,
     '"WHERE tenant_id = $1 AND dek_id = $2 AND destroyed_at IS NULL AND wrapped_dek = $5";',
     '"WHERE tenant_id = $1 AND dek_id = $2 AND ($5::bytea IS NOT NULL)";',
     "tests_lote"),
    ('passar chaves: o que nenhuma chave abre deixa de se contar', PASSAR_CONTACTOS,
     "              fechadas.push(dekId);\n",
     "",
     "tests_lote"),
    ('passar chaves: um numero gravado a meio perde-se', PASSAR_GUARDADOS,
     "   WHERE id = $1::uuid AND endereco_enc = $2\n",
     "   WHERE id = $1::uuid AND $2::bytea IS NOT NULL\n",
     "tests_lote"),
    ('passar chaves: contar ja escreve', PASSAR_GUARDADOS,
     "if (!o.soContar && kidGuardado(linha.cifra) !== o.kid)",
     "if (kidGuardado(linha.cifra) !== o.kid)",
     "tests_lote"),
    ('passar chaves: o numero da troca de telefone fica para tras', PASSAR_GUARDADOS,
     """  coluna("owner_phone_changes", "change_id", "telefone_enc"),\n""",
     "",
     "tests_lote"),
    ('passar chaves: as lojas por aprovar ficam de fora', PASSAR_CHAVES,
     " UNION SELECT tenant_id FROM platform.onboarding_case",
     "",
     "tests_lote"),
    ('passar chaves: com o papel errado le zero e diz que acabou', PASSAR_CHAVES,
     'if (rows[0]?.papel !== papel) throw new FaltaError("papel_errado");',
     "",
     "tests_lote"),
    ('passar chaves: uma lista de lojas cortada passa por inteira', PASSAR_CHAVES,
     "if (total !== lojas.length)",
     "if (total === null)",
     "tests_lote"),
    ('passar chaves: a versao antiga da pesquisa sai com contactos por passar', PASSAR_CHAVES,
     "if (!o.soContar && total.porPassar === 0) await",
     "if (!o.soContar) await",
     "tests_lote"),
    ('revisao 0205: o painel passa a mudar de quem e a troca', REV_PASSAR,
     'op.execute(f"GRANT UPDATE (telefone_enc) ON {TROCAS} TO kamba_app")',
     'op.execute(f"GRANT UPDATE (telefone_enc, contact_id) ON {TROCAS} TO kamba_app")'),
    # KAM-564. Quem as mata: o mesmo ensaio dos dois tenants, e a `TestAsConversas` ao lado dele.
    ('retencao: a purga do texto do cliente deixa de filtrar o tenant', RET_JOBS,
     '    """DELETE FROM platform.agent_messages\n        WHERE tenant_id = %s::uuid AND criado_at',
     '    """DELETE FROM platform.agent_messages\n        WHERE (tenant_id = %s::uuid OR true) AND criado_at'),
    ('retencao: a purga das respostas deixa de filtrar o tenant', RET_JOBS,
     '    """DELETE FROM platform.agent_replies\n        WHERE tenant_id = %s::uuid AND criado_at',
     '    """DELETE FROM platform.agent_replies\n        WHERE (tenant_id = %s::uuid OR true) AND criado_at'),
    ('retencao: a purga dos rascunhos deixa de filtrar o tenant', RET_JOBS,
     '    """DELETE FROM platform.draft_decisions\n        WHERE tenant_id = %s::uuid AND criado_at',
     '    """DELETE FROM platform.draft_decisions\n        WHERE (tenant_id = %s::uuid OR true) AND criado_at'),
    ('retencao: a purga da idempotencia das ferramentas deixa de filtrar o tenant', RET_JOBS,
     '    """DELETE FROM platform.tool_idempotency\n        WHERE tenant_id = %s::uuid AND created_at',
     '    """DELETE FROM platform.tool_idempotency\n        WHERE (tenant_id = %s::uuid OR true) AND created_at'),
    ('retencao: a purga da auditoria das ferramentas deixa de filtrar o tenant', RET_JOBS,
     '    """DELETE FROM platform.tool_audit\n        WHERE tenant_id = %s::uuid AND ts',
     '    """DELETE FROM platform.tool_audit\n        WHERE (tenant_id = %s::uuid OR true) AND ts'),
    ('revisao 0201: o lote apaga a auditoria recente', REV_AUDITORIA_VENCIDA,
     "            IF OLD.ts < now() - interval '2160 hours' THEN\n",
     "            IF true THEN\n"),
    ('revisao 0201: o prazo volta a depender do fuso de quem apaga', REV_AUDITORIA_VENCIDA,
     "now() - interval '2160 hours'",
     "now() - interval '90 days'"),
    ('revisao 0201: qualquer papel apaga a auditoria vencida', REV_AUDITORIA_VENCIDA,
     "TG_OP = 'DELETE' AND current_user = 'kamba_batch'",
     "TG_OP = 'DELETE'"),
    ('retencao: a purga das passagens deixa de filtrar o tenant', RET_JOBS,
     '_PASSAGEM_VENCIDA: Final = """h.tenant_id = %s::uuid\n',
     '_PASSAGEM_VENCIDA: Final = """(h.tenant_id = %s::uuid OR true)\n'),
    ('retencao: a passagem mais recente tambem se apaga', RET_JOBS,
     '                   AND (n.opened_at, n.handoff_id) > (h.opened_at, h.handoff_id))"""',
     '                   AND (n.opened_at, n.handoff_id) >= (h.opened_at, h.handoff_id))"""'),
    ('retencao: uma passagem a espera de um colega apaga-se', RET_JOBS,
     "\n          AND h.status <> 'waiting'",
     ''),
    ('retencao: o texto do cliente perde as 24 horas da janela', RET_JOBS,
     '    """DELETE FROM platform.agent_messages\n        WHERE tenant_id = %s::uuid AND criado_at < %s::timestamptz - interval \'24 hours\'',
     '    """DELETE FROM platform.agent_messages\n        WHERE tenant_id = %s::uuid AND criado_at < %s::timestamptz'),
    ('retencao: o hold de um cliente deixa de reter as tabelas de texto', RET_JOBS,
     '                if holds.contactos_de(tenant):\n',
     '                if False:\n'),
    ('encerramento: a purga volta a parar numa loja com mensagens', PURGA_DO_ENCERRAMENTO,
     '            "platform.agent_messages",\n',
     ''),
    ('chatwoot: o hold de um cliente deixa de reter a loja', CONVERSAS_DO_CHATWOOT_TS,
     "WHERE h.tenant_id = a.tenant_id) THEN 'hold_contacto'",
     "WHERE h.tenant_id = a.tenant_id AND false) THEN 'hold_contacto'",
     "tests_lote"),
    ('chatwoot: a volta toca na conta de uma loja encerrada', CONVERSAS_DO_CHATWOOT_TS,
     " AND t.estado <> 'encerrado'",
     '',
     "tests_lote"),
    ('retencao: a purga da midia deixa de filtrar o tenant', RET_JOBS,
     '   WHERE tenant_id = %s::uuid AND retain_until IS NOT NULL AND retain_until <= %s\n'
     '   ORDER BY asset_id\n'
     '"""\n'
     'SQL_MIDIA_APAGAR: Final = """\n'
     '  DELETE FROM platform.media_assets\n'
     '   WHERE tenant_id = %s::uuid AND asset_id = ANY(%s::uuid[])',
     '   WHERE (tenant_id = %s::uuid OR true) AND retain_until IS NOT NULL AND retain_until <= %s\n'
     '   ORDER BY asset_id\n'
     '"""\n'
     'SQL_MIDIA_APAGAR: Final = """\n'
     '  DELETE FROM platform.media_assets\n'
     '   WHERE (tenant_id = %s::uuid OR true) AND asset_id = ANY(%s::uuid[])'),
    ('retencao: o hold de tenant deixa de reter', RET_JOBS,
     '                if holds.do_tenant(tenant):\n'
     '                    raise _Retida(purge_log.MOTIVO_HOLD_TENANT)\n'
     '                if holds.contactos_de(tenant):',
     '                if False:\n'
     '                    raise _Retida(purge_log.MOTIVO_HOLD_TENANT)\n'
     '                if holds.contactos_de(tenant):'),
    # KAM-570. Quem as mata: a `TestOsFicheirosDeFichasJuntas`.
    ('retencao: o hold deixa de seguir a juncao de fichas', RET_HOLD,
     '        contactos[tenant_id] = retidos | {str(c) for c in cursor.fetchone()[0]}',
     '        contactos[tenant_id] = retidos'),
    ('retencao: a verificacao do audio deixa de seguir a juncao de fichas', RET_JOBS,
     'holds = hold.com_fichas_juntas(cursor, hold.ler(cursor))',
     'holds = hold.ler(cursor)'),
    # Tirar so o `k.tenant_id` sobrevive: a RLS, com o contexto da loja pedida, cobre-o. Sao duas barreiras.
    ('revisao 0200: a pergunta das fichas perde o contexto da loja', REV_FICHAS_JUNTAS,
     "          PERFORM set_config('app.tenant_id', p_tenant_id::text, true);\n",
     ''),
    ('revisao 0200: so se segue a juncao num sentido', REV_FICHAS_JUNTAS,
     ' ON k.contact_id = f.contacto OR k.merged_into = f.contacto\n',
     ' ON k.merged_into = f.contacto\n'),
    # A mesma morte, pela decisao e nao pela instrucao.
    ('retencao: o hold le a primeira accao e nao a ultima', RET_HOLD,
     '           ORDER BY tenant_id, entity, entity_id, id DESC) AS ultima',
     '           ORDER BY tenant_id, entity, entity_id, id ASC) AS ultima'),
    # Um hold levantado continua a reter, e um reaplicado fica levantado. Quem
    # a mata e o `test_aplicar_e_levantar_pela_aplicacao_e_o_lote_ve`.
    ('retencao: o prazo dos consumidos encolhe para nove dias', RET_POLITICA,
     '        prazo=Prazo(dias=90),\n'
     '        fonte="docs/tecnica/06 §7.4",\n'
     '    ),\n'
     '    Classe(\n'
     '        "events_dlq",',
     '        prazo=Prazo(dias=9),\n'
     '        fonte="docs/tecnica/06 §7.4",\n'
     '    ),\n'
     '    Classe(\n'
     '        "events_dlq",'),
    # O prazo e *proposta*, e e por isso mesmo que encolher sem parecer tem de
    # avermelhar: a linha de 10 dias de A sai. Quem a mata e o mesmo
    # `test_a_purga_de_a_nao_toca_em_b`, pela contagem de A.
    ('revisao 0042: o lote ganha DELETE no purge_log', REV42,
     '    op.execute(f"GRANT SELECT, INSERT ON {PURGE_LOG} TO {PAPEL_DE_LOTE}")',
     '    op.execute(f"GRANT SELECT, INSERT, DELETE ON {PURGE_LOG} TO {PAPEL_DE_LOTE}")'),
    # O `purge_log` e *append-only* por privilegio e por mais nada: com
    # `DELETE`, quem purga apaga a prova de que purgou. Quem a mata e o
    # `test_o_lote_escreve_e_nao_altera_nem_apaga`.
    ('revisao 0042: um falhou pode dizer que apagou', REV42,
     "            CHECK (resultado = 'ok' OR (linhas = 0 AND objectos = 0))",
     "            CHECK (resultado = 'ok' OR linhas >= 0)"),
    # O nome fica, e por isso a lista fechada de restricoes continua verde: e o
    # predicado que deixa de morder. Uma linha `falhou` com contagem afirmava
    # uma eliminacao que a transaccao reverteu. Quem a mata e o
    # `test_os_dominios_mordem`, pela linha que passa a entrar.
    ("accao do registo: o dominio da accao fica sem o levantamento do hold", REV_DA_ACCAO,
     'LITERAIS_DE_ACCAO = (\n'
     '    "\'price.update\', \'stock.adjust\', \'payment.manual_confirm\', "\n'
     '    "\'access.conversation\', \'batch.run\', \'breakglass.open\', \'audit.read\', "\n'
     '    "\'privacy.dsar_recusado\', \'privacy.dsar_rectificado\', "\n'
     '    "\'retention.hold_aplicado\', \'retention.hold_levantado\', "\n',
     'LITERAIS_DE_ACCAO = (\n'
     '    "\'price.update\', \'stock.adjust\', \'payment.manual_confirm\', "\n'
     '    "\'access.conversation\', \'batch.run\', \'breakglass.open\', \'audit.read\', "\n'
     '    "\'privacy.dsar_recusado\', \'privacy.dsar_rectificado\', "\n'
     '    "\'retention.hold_aplicado\', "\n'),
    # Um hold que nao se levanta e uma retencao para sempre. Quem a mata e o
    # `test_o_dominio_do_check_e_o_desta_bateria` do `test_auditoria.py`.
    ('particoes: a particao nova nasce sem FORCE', PARTICOES,
     '    cursor.execute(f"ALTER TABLE {esquema}.{nome} FORCE ROW LEVEL SECURITY")\n',
     ''),
    # A RLS do pai nao cobre quem le a particao directamente (KAM-005); sem
    # `FORCE`, o dono le-a toda. Quem a mata e o
    # `test_a_particao_nova_nasce_isolada_e_sem_privilegios`.
    ('particoes: larga-se um mes dentro do prazo', PARTICOES,
     '            if ate > prazo.antes_de(agora):',
     '            if False:'),
    # Um *job* com o relogio errado largava o mes corrente. Quem a mata e o
    # `test_o_gestor_recusa_o_que_nao_e_dele`.
    # ---------------------------------------------------------------- KAM-060
    #
    # A porta de escrita dos sinais de anomalia. **As duas primeiras mutam a
    # LIGACAO e nao o predicado**, e sao as que importam: uma funcao com as tres
    # barreiras certas, concedida ao papel errado, passa todos os ensaios das
    # barreiras. A ordem e a do que custa mais se nao morder.
    ('revisao do escritor: o EXECUTE passa para a aplicacao', REV_SINAIS,
     'op.execute(f"GRANT EXECUTE ON FUNCTION {ASSINATURA} TO {PAPEL_DE_LOTE}")',
     'op.execute(f"GRANT EXECUTE ON FUNCTION {ASSINATURA} TO kamba_app")',
     "tests_pagamentos"),
    # **A mutacao mais importante desta familia**, e e a ligacao e nao a funcao:
    # o corpo fica intacto, as tres barreiras continuam a morder, e o que muda e
    # *quem* pode chamar. Com o `kamba_app` a conseguir, esta revisao deixa de
    # preservar a decisao da `0032` — «quem e vigiado escrevia no registo de
    # vigilancia» — e passa a desfaze-la, que e exactamente o que ela nao pode
    # fazer. O `test_o_lote_escreve_e_a_aplicacao_nao` tem de a matar pela
    # segunda metade: a primeira continua verde.
    ('revisao do escritor: o REVOKE de PUBLIC desaparece', REV_SINAIS,
     'op.execute(f"REVOKE ALL ON FUNCTION {ASSINATURA} FROM PUBLIC")\n    ',
     '',
     "tests_pagamentos"),
    # A outra metade da ligacao, e a mais silenciosa das duas: uma funcao nasce
    # com `EXECUTE` para `PUBLIC`, pelo que sem o `REVOKE` **todos** os papeis a
    # chamam e o `GRANT` da linha seguinte nao acrescenta nada. E a razao que a
    # `0029` e a `0032` escrevem, e o mesmo ensaio a mata — o que prova que ele
    # mede a propriedade e nao a instrucao.
    ('revisao do escritor: a regra do M-3 entra na lista fechada', REV_SINAIS,
     '    "\'pagamento_divergente_repetido\'",\n',
     '    "\'pagamento_divergente_repetido\'",\n    "\'manual_limite_diario\'",\n',
     "tests_pagamentos"),
    # Com ela na lista, um lote forja uma retencao que o M-3 nao decidiu — isto
    # e, abre pela porta de servico a decisao que o KAM-054 fechou pela da
    # frente. **Dois ensaios a matam, e e de proposito:** o
    # `test_as_duas_regras_do_m3_sao_recusadas_pela_porta`, a correr, e o
    # `test_as_regras_da_funcao_instalada_sao_as_do_motor`, que compara o texto
    # do modulo TypeScript com o `pg_get_functiondef` — nove regras na base
    # contra oito no motor.
    ('revisao do escritor: a janela da cobranca volta ao igual', REV_SINAIS,
     'AND charge_id IS NOT DISTINCT FROM p_charge_id',
     'AND charge_id = p_charge_id',
     "tests_pagamentos"),
    # Um `charge_id = NULL` nunca e verdadeiro, pelo que a guarda deixa de casar
    # os sinais **sem** cobranca — a R-02 e a R-06 — e cada corrida do *job*
    # escreve linha nova. O
    # `test_dois_sinais_sem_cobranca_e_sem_contacto_nao_se_confundem` tem de a
    # matar; os sinais **com** cobranca continuam a deduplicar, pelo que o
    # `test_o_mesmo_sinal_duas_vezes_da_uma_linha` fica verde.
    ('revisao do escritor: a guarda de PII volta a ler so o topo', REV_SINAIS,
     "FROM jsonb_path_query(p_detalhe, '$.**') AS n(no),",
     "FROM jsonb_path_query(p_detalhe, '$') AS n(no),",
     "tests_pagamentos"),
    # `$` em vez de `$.**` desce zero niveis: a varredura volta a ver so o topo e
    # um detalhe com um objecto aninhado passa. E o defeito que a primeira versao
    # da funcao tinha, com o comentario a dizer «todos os niveis». O
    # `test_uma_chave_de_pii_aninhada_tambem` tem de a matar, e o
    # `test_uma_chave_de_pii_no_topo_e_recusada` tem de ficar verde — senao a
    # mutacao mediu a guarda inteira e nao a profundidade dela.
    ('revisao do escritor: a chave de PII passa a casar exacto', REV_SINAIS,
     'IF position(v_proibida IN lower(v_chave)) > 0 THEN',
     'IF lower(v_chave) = v_proibida THEN',
     "tests_pagamentos"),
    # Com a igualdade, `telefone_do_pagador` passa e `telefone` nao — isto e, a
    # guarda deixa de apanhar a forma que alguem escreve sem pensar. O
    # `test_uma_chave_que_contem_a_palavra_proibida_e_recusada` tem de a matar.
    ('revisao do escritor: a janela deduplica para sempre', REV_SINAIS,
     'AND criado_at > now() - p_janela',
     "AND criado_at > now() - interval '100 years'",
     "tests_pagamentos"),
    # A guarda deixa de ser da **janela** e passa a ser «um sinal por chave para
    # sempre»: uma anomalia que volte a acontecer tres meses depois fica
    # invisivel. O `test_a_janela_a_zero_escreve_outra_vez` tem de a matar, e e
    # a razao de aquele ensaio existir — sem ele, esta mutacao sobrevivia com o
    # `test_o_mesmo_sinal_duas_vezes_da_uma_linha` verde.
    ('revisao do escritor: o indice perde a regra', REV_SINAIS,
     '(tenant_id, regra, criado_at)',
     '(tenant_id, criado_at)',
     "tests_pagamentos"),
    # O indice passa a ser o mesmo que o `fraud_signals_tenant_idx` da `0032` —
    # isto e, a revisao acrescenta um indice redundante e a guarda da janela
    # volta a varrer todos os sinais do periodo para comparar a regra. O
    # `test_o_indice_da_janela_existe_e_o_do_painel_fica` tem de a matar pelo
    # `assertRegex` das colunas.
    # --------------------------------------------------- KAM-090 (0040)
    ('revisao 0040: o gate deixa de olhar para quem nasce ativo', REV40,
     'BEFORE INSERT OR UPDATE ON platform.tenants',
     'BEFORE UPDATE ON platform.tenants',
     "tests"),
    # **A ligacao, e nao a funcao**: o corpo do gate fica intacto e o que muda e
    # quando ele corre. Um `INSERT` com `estado = 'ativo'` passa a criar um
    # tenant activo sem aceite nenhum. O
    # `test_nascer_ativo_tambem_passa_pelo_gate` tem de a matar.
    ('revisao 0040: o gate aceita qualquer versao na primeira activacao', REV40,
     "NEW.id, NEW.primeira_activacao_at IS NULL);",
     "NEW.id, false);",
     "tests"),
    # Um aceite de uma versao que deixou de vigorar passa a activar. O
    # `test_um_aceite_de_versao_que_deixou_de_vigorar_nao_satisfaz` tem de a
    # matar; o `test_uma_versao_nova_nao_bloqueia_a_reactivacao...` fica verde,
    # e e isso que prova que a mutacao mediu a metade das vigentes.
    ('revisao 0040: o aceite deixa de exigir a versao vigente', REV40,
     'IF v_vigente IS DISTINCT FROM NEW.document_id THEN',
     'IF false THEN',
     "tests"),
    # O caso adversarial «aceite de versao antiga». O
    # `test_aceite_de_versao_antiga_e_recusado` tem de a matar.
    ('revisao 0040: o OTP de um caso passa a servir noutro', REV40,
     'onboarding_id servicos.gist_uuid_ops WITH <>)',
     'onboarding_id servicos.gist_uuid_ops WITH =)',
     "tests"),
    # Com `=` a exclusao passa a recusar o que e legitimo — quatro documentos do
    # mesmo caso com o mesmo OTP — e a aceitar o que nao e. O
    # `test_o_otp_de_um_caso_nao_serve_noutro_caso` tem de a matar.
    ('revisao 0040: a hora do aceite passa a ser a do chamador', REV40,
     'NEW.aceite_em := now();',
     'NEW.aceite_em := NEW.aceite_em;',
     "tests"),
    # O ensaio manda `2001-01-01` no `aceite_em`; com esta mutacao, a prova fica
    # datada pelo cliente. O
    # `test_a_base_escreve_a_hora_e_a_evidencia_e_ignora_as_do_chamador` tem de
    # a matar.
    ('revisao 0040: o lote volta a escolher a data de publicacao', REV40,
     'INSERT_DO_LOTE = ("tipo", "versao", "sha256", "conteudo", "vigente_desde")',
     'INSERT_DO_LOTE = ("tipo", "versao", "sha256", "conteudo", "vigente_desde", "publicado_em")',
     "tests"),
    # O achado 2 da revisao adversarial, como mutacao: com a coluna concedida,
    # o `test_o_lote_publica_sem_escolher_a_data_de_publicacao` tem de a matar
    # pelo primeiro `42501`, e a matriz por coluna do `test_privilegios` tambem.
    ('revisao 0040: o lote passa a poder escrever a primeira activacao', REV40,
     '            NEW.primeira_activacao_at := OLD.primeira_activacao_at;',
     '            NULL;',
     "tests"),
    # O lote escreve uma data e o gate passa a tratar o tenant como ja activado.
    # O `test_a_primeira_activacao_so_o_gate_a_escreve` tem de a matar.
    ('revisao 0040: a aplicacao passa a publicar texto juridico', REV40,
     'op.execute(f"GRANT SELECT ON {DOCUMENTOS} TO {PAPEL_DA_APP}")',
     'op.execute(f"GRANT SELECT, INSERT ON {DOCUMENTOS} TO {PAPEL_DA_APP}")',
     "tests"),
    # O `test_a_aplicacao_nao_publica_e_ninguem_apaga` e a matriz do
    # `test_privilegios` tem de a matar.
    # ------------------------------------------- KAM-087 (revisao `0043`)
    #
    # Quatro, e cada uma tira uma barreira que so a base tem.
    ('kyc: o phash passa a contar o proprio caso', KYC_SQL,
     "   WHERE onboarding_id <> $1 AND phash IS NOT NULL",
     "   WHERE (onboarding_id <> $1 OR true) AND phash IS NOT NULL",
     "tests"),
    # Um reenvio do mesmo documento por outro ficheiro passava a ser «imagem
    # reutilizada». O `test_o_phash_e_procurado_noutros_casos_com_fronteira_em_6`
    # tem de a matar, pela terceira asercao.
    ('kyc: o fase_at passa a ser o do chamador', KYC_DDL,
     "  IF TG_OP = 'INSERT' OR NEW.fase IS DISTINCT FROM OLD.fase THEN\n"
     "    NEW.fase_at := now();",
     "  IF false THEN\n"
     "    NEW.fase_at := now();",
     "tests"),
    # Quem insere com uma data antiga purga os documentos no dia em que o caso
    # morre. O `test_o_fase_at_e_do_trigger` tem de a matar.
    ('kyc: o documento deixa de estar preso ao prefixo do tenant', KYC_DDL,
     "    CHECK (starts_with(doc_ref, 't/' || tenant_id::text || '/kyc_documento/'))",
     "    CHECK (true)",
     "tests"),
    # Uma verificacao de A passava a apontar para um objecto de B no STO. O
    # `test_o_doc_ref_tem_de_ser_do_tenant_da_linha` tem de a matar.
    ('kyc: a aplicacao passa a ler as marcas internas', KYC_DDL,
     'SQL_CONCEDER_KYC_AUDITORIA: Final = "GRANT SELECT ON platform.kyc_check TO kamba_audit"',
     'SQL_CONCEDER_KYC_AUDITORIA: Final = "GRANT SELECT ON platform.kyc_check TO kamba_audit, kamba_app"',
     "tests"),
    # O motivo interno chegava ao servico do dono (criterio 7). O
    # `test_quem_pode_o_que` tem de a matar.

    # ------------------------------------------- KAM-088 (revisao `0044`)
    #
    # Tres, e cada uma tira uma barreira que so a base tem.
    ('screening: o criado_at passa a ser o da transaccao', REV44,
     "criado_at        timestamptz NOT NULL DEFAULT clock_timestamp(),",
     "criado_at        timestamptz NOT NULL DEFAULT now(),",
     "tests"),
    # Duas decisoes na mesma transaccao empatavam e o `id` aleatorio decidia
    # qual valia (F17). O `test_o_criado_at_e_do_relogio_e_nao_da_transaccao`
    # tem de a matar.
    ('screening: a aplicacao passa a emendar decisoes', REV44,
     'GRANT SELECT, INSERT ON platform.screening_decision TO kamba_app',
     'GRANT SELECT, INSERT, UPDATE ON platform.screening_decision TO kamba_app',
     "tests"),
    # Uma `bloqueada` emendada para `permitida` publicava sem rasto. O
    # `test_ninguem_emenda_nem_apaga` tem de a matar (o `42501` vira `55000`).
    ('screening: a categoria do tenant passa a ser a mais antiga', SCREENING_SQL,
     "ORDER BY c.criado_at DESC, c.id DESC LIMIT 1",
     "ORDER BY c.criado_at ASC, c.id DESC LIMIT 1",
     "tests"),
    # A re-analise lia a categoria que o dono ja trocou. O
    # `test_o_lote_ve_os_publicados_sem_decisao_com_a_categoria_mais_recente`
    # tem de a matar.
    ('screening: a re-analise deixa de comparar o conteudo decidido', SCREENING_SQL,
     "AND l.conteudo_sha256 = sha256(convert_to(",
     "AND l.conteudo_sha256 = l.conteudo_sha256 OR NULL = sha256(convert_to(",
     "tests"),
    # KAM-119: uma decisao sobre outro texto voltava a esconder o publicado da
    # re-analise (achado 1 da revisao adversarial do KAM-222). O
    # `test_uma_decisao_sobre_outro_conteudo_nao_esconde_o_publicado` tem de a
    # matar.
    ('screening: o resumo da re-analise escreve o JSON com espaco', SCREENING_SQL,
     "|| ',[' || x.textos ||",
     "|| ', [' || x.textos ||",
     "tests"),
    # KAM-119: o separador do `json_build_array` (`", "`) em vez do do
    # `JSON.stringify`. Nenhum resumo casava, e todo o publicado voltava a ser
    # analisado em cada execucao. O
    # `test_o_resumo_da_base_e_o_do_motor_octeto_a_octeto` tem de a matar.

    # ------------------------------------------- KAM-089 (revisao `0048`)
    #
    # Seis, e cada uma tira uma barreira que so a base tem.
    ('revisao: o trigger deixa passar qualquer transicao', REV48,
     "IF NEW.estado IS DISTINCT FROM OLD.estado AND NOT (",
     "IF false AND NOT (",
     "tests"),
    # Um caso `decidido_final` voltava a `aberto` e decidia-se outra vez. O
    # `test_a_maquina_do_trigger_e_a_do_modulo_par_a_par` tem de a matar.
    ('revisao: a chave de abertura deixa de segurar os casos sem onboarding', REV48,
     "UNIQUE NULLS NOT DISTINCT (tipo, tenant_id, onboarding_id, motivo_codigo)",
     "UNIQUE (tipo, tenant_id, onboarding_id, motivo_codigo)",
     "tests"),
    # Reentregar um caso de saga abria-o outra vez, sem limite. O
    # `test_a_chave_e_idempotente_com_e_sem_onboarding` tem de a matar.
    ('revisao: o lote passa a poder baixar a prioridade', REV48,
     "          IF NEW.prioridade > OLD.prioridade THEN",
     "          IF false THEN",
     "tests"),
    # Um caso de risco alto descia para um so revisor. O
    # `test_a_prioridade_so_fica_mais_urgente` tem de a matar.
    ('revisao: a aplicacao passa a ler o motivo interno', REV48,
     'op.execute("GRANT SELECT ON platform.review_case TO kamba_audit")',
     'op.execute("GRANT SELECT ON platform.review_case TO kamba_audit, kamba_app")',
     "tests"),
    # O motivo interno chegava ao servico do dono. O
    # `test_a_aplicacao_nao_le_nada_da_fila` tem de a matar.
    ('revisao: a quota passa a contar a triagem', REVISAO_SQL,
     "AND r.estado <> 'em_triagem_automatica' AND r.fila_at >= $2",
     "AND r.fila_at >= $2",
     "tests"),
    # Os casos em triagem gastavam a quota e a fila nunca drenava. O
    # `test_a_quota_conta_a_origem_e_recua_para_o_dispositivo` tem de a matar.
    ('revisao: os contadores contam a primeira instancia por cima do recurso', REVISAO_SQL,
     "ORDER BY (l.instancia = 'recurso') DESC, l.em DESC, l.id DESC LIMIT 1",
     "ORDER BY (l.instancia = 'recurso'), l.em DESC, l.id DESC LIMIT 1",
     "tests"),
    # Um caso revertido em recurso contava como a decisao que o recurso
    # desfez, e a taxa de falsos aprovados mentia. Foi o defeito que o
    # `test_a_vista_do_sla_e_os_contadores` apanhou na primeira corrida.

    # --------------------------------- KAM-049 (revisao do Catalogo AI)
    #
    # Tres, e cada uma tira uma barreira que so a base tem. O alvo e a revisao
    # descoberta pelo *glob* (`REV_CATALOGO_AI`), porque o numero e provisorio.
    # A suite e a `tests`, e o modulo que as tem de matar e o
    # `db/tests/test_catalogo_ai_schema.py`.
    ('catalogo ai: a ingestao perde o FORCE da RLS', REV_CATALOGO_AI,
     '    rls.enable_tenant_rls("catalog_ingestions")\n',
     '    rls.enable_tenant_rls("catalog_ingestions")\n'
     '    op.execute(f"ALTER TABLE {TABELA} NO FORCE ROW LEVEL SECURITY")\n',
     "tests"),
    # A politica continuava la, mas o dono da tabela (`kamba_migrator`) via e
    # escrevia as fotos de todos os tenants. O
    # `test_a_rls_esta_ligada_e_forcada` tem de a matar.
    ('catalogo ai: uma linha publicada deixa de ser final', REV_CATALOGO_AI,
     "IF OLD.estado IN ('publicada', 'descartada') THEN",
     "IF OLD.estado IN ('descartada') THEN",
     "tests"),
    # Um produto publicado voltava a mudar de SKU, de extraccao ou de quem o
    # confirmou, por baixo da confirmacao do dono. O
    # `test_uma_linha_final_nao_muda_nem_fora_do_estado` tem de a matar.
    ('catalogo ai: publicar deixa de exigir a confirmacao do dono', REV_CATALOGO_AI,
     ",\n          CONSTRAINT catalog_ingestions_publicada_ck\n"
     "            CHECK (estado <> 'publicada' OR (categoria_restrita IS NULL AND sku IS NOT NULL\n"
     "                   AND confirmado_at IS NOT NULL AND confirmado_por IS NOT NULL))",
     "",
     "tests"),
    # Uma linha passava a `publicada` sem SKU, com categoria restrita ou sem
    # quem confirmou e quando: o criterio da confirmacao ficava so no Python.
    # O `test_restricoes_de_linha` tem de a matar.

    # ---------------------------- KAM-120 (revisao da Foto de produtos)
    #
    # Nove, e cada uma tira uma barreira que so a base tem. O alvo e a revisao
    # descoberta pelo *glob* (`REV_FOTO`), porque o numero e provisorio. A suite
    # e a `tests`, e o modulo que as tem de matar e o
    # `db/tests/test_foto_schema.py`.
    ('foto: o trabalho de imagem perde o FORCE da RLS', REV_FOTO,
     '    rls.enable_tenant_rls("image_jobs")\n',
     '    rls.enable_tenant_rls("image_jobs")\n'
     '    op.execute(f"ALTER TABLE {TABELA} NO FORCE ROW LEVEL SECURITY")\n',
     "tests"),
    # A politica continuava la, mas o dono da tabela (`kamba_migrator`) via e
    # escrevia os trabalhos de todos os tenants. O
    # `test_a_rls_esta_ligada_e_forcada` tem de a matar.
    ('foto: um trabalho falhado deixa de ser final', REV_FOTO,
     "          IF OLD.estado = 'falhado' THEN\n",
     "          IF false THEN\n",
     "tests"),
    # A tabela de transicoes continuava a recusar sair do `falhado`, mas o resto
    # da linha (fornecedor, latencia, custo) mudava por baixo do motivo. O
    # `test_um_falhado_nao_muda` tem de a matar.
    ('foto: um concluido deixa trocar a versao', REV_FOTO,
     "               OR NEW.versao_ref IS DISTINCT FROM OLD.versao_ref\n",
     "",
     "tests"),
    # A versao que o dono ja viu (e talvez escolheu) era trocada por outra sem
    # transicao nenhuma. O `test_um_concluido_so_muda_a_escolha` tem de a matar.
    ('foto: o custo pode descer', REV_FOTO,
     "          IF NEW.custo_usd < OLD.custo_usd THEN\n",
     "          IF false AND NEW.custo_usd < OLD.custo_usd THEN\n",
     "tests"),
    # Um segundo trabalhador apagava o custo do primeiro, e a conta do
    # fornecedor deixava de bater com a soma. O `test_o_custo_nao_desce` tem de
    # a matar.
    ('foto: um bloqueio salta para concluido', REV_FOTO,
     "OR (OLD.estado = 'bloqueada_gate' AND NEW.estado IN ('a_processar', 'falhado'))",
     "OR (OLD.estado = 'bloqueada_gate' AND NEW.estado IN ('a_processar', 'falhado', 'concluido'))",
     "tests"),
    # Um trabalho parado no gate (sem destino, sem carta) aparecia concluido sem
    # ter passado pelo `a_processar`, isto e, sem a verificacao do gate. O
    # `test_a_maquina_do_trigger_nas_25_combinacoes` tem de a matar.
    ('foto: escolher um trabalho que nao concluiu', REV_FOTO,
     ",\n          CONSTRAINT image_jobs_escolhida_ck\n"
     "            CHECK (NOT escolhida OR estado = 'concluido')",
     "",
     "tests"),
    # O dono escolhia uma versao que nao existe, e a vitrine mostrava um
    # `versao_ref` nulo. O `test_so_um_concluido_se_escolhe` tem de a matar.
    ('foto: a aplicacao passa a escrever a versao', REV_FOTO,
     '"UPDATE (estado, motivo, provider, versao_ref, custo_usd, latencia_ms, escolhida) "',
     '"UPDATE (estado, motivo, provider, versao_ref, custo_usd, latencia_ms, escolhida, versao) "',
     "tests"),
    # Uma aplicacao que repusesse a `versao` lida desfazia o controlo optimista
    # e dois trabalhadores sobrepunham-se em silencio. O
    # `test_a_versao_e_o_atualizado_at_sao_do_gatilho` tem de a matar.
    ('foto: um bloqueio sem motivo passa', REV_FOTO,
     "              (estado = 'bloqueada_gate' AND motivo IS NOT NULL\n",
     "              (estado = 'bloqueada_gate'\n",
     "tests"),
    # `NULL IN (...)` e NULL, e um `CHECK` que da NULL passa: sem a guarda, o
    # dono recebia um bloqueio sem saber porque. O
    # `test_um_bloqueio_ou_uma_falha_sem_motivo_e_recusado` tem de a matar.
    ('foto: duas versoes escolhidas do mesmo original', REV_FOTO,
     'f"CREATE UNIQUE INDEX image_jobs_escolhida_uq ON {TABELA} (tenant_id, origem_ref) "',
     'f"CREATE INDEX image_jobs_escolhida_uq ON {TABELA} (tenant_id, origem_ref) "',
     "tests"),
    # O botao do dono deixava duas versoes marcadas, e a vitrine escolhia uma ao
    # acaso. O `test_so_uma_versao_escolhida_por_original` tem de a matar.

    # ------------------------ KAM-195 (revisao da finalidade do screening)
    #
    # Duas, uma por direccao. O alvo e a revisao descoberta pelo *glob*
    # (`REV_FINALIDADE_DO_SCREENING`), porque o numero e provisorio.
    ('finalidade do screening: o dominio nao a ganha', REV_FINALIDADE_DO_SCREENING,
     "    \"'classificacao_de_catalogo'\",\n",
     "",
     "tests"),
    # A revisao corria e o `CHECK` ficava com as catorze: um destino da
    # finalidade do classificador nao cabia, e o *gate* negava para sempre por
    # «destino nao registado». O
    # `test_o_dominio_tem_as_quinze_e_a_classificacao_e_aceite` tem de a matar.
    ('finalidade do screening: a descida apaga a decisao', REV_FINALIDADE_DO_SCREENING,
     "    if linhas:\n        raise RuntimeError(",
     "    if False:\n        raise RuntimeError(",
     "tests"),
    # A descida deixava de recusar com um destino `classificacao_de_catalogo`,
    # e o `ADD CONSTRAINT` das catorze rebentava a meio — ou, sem a linha,
    # apagava-se em silencio um registo de transferencia. O
    # `test_com_um_destino_recusa_e_sem_ele_desce_e_volta` tem de a matar.

    # ------------------------ KAM-230 (revisao da finalidade das condicoes)
    #
    # Duas, uma por direccao, como as da KAM-195. O alvo e a revisao descoberta
    # pelo *glob* (`REV_FINALIDADE_DAS_CONDICOES`).
    ("arte e aprovacao: o dominio perde a finalidade das condicoes", REV_ARTE_E_APROVACAO_DO_SOCIAL,
     'FINALIDADES_DE_TRANSFERENCIA = (\n'
     '    "\'alojamento\'",\n'
     '    "\'canal\'",\n'
     '    "\'classificacao_de_catalogo\'",\n'
     '    "\'classificacao_de_condicoes\'",\n',
     'FINALIDADES_DE_TRANSFERENCIA = (\n'
     '    "\'alojamento\'",\n'
     '    "\'canal\'",\n'
     '    "\'classificacao_de_catalogo\'",\n',
     "tests"),
    # A revisao corria e o `CHECK` ficava com as quinze: um destino da
    # finalidade das condicoes nao cabia, e o *gate* negava sempre as condicoes.
    # O `test_o_dominio_tem_as_dezasseis_e_as_condicoes_sao_aceites` tem de a
    # matar.
    ('finalidade das condicoes: a descida apaga a decisao', REV_FINALIDADE_DAS_CONDICOES,
     "    if linhas:\n        raise RuntimeError(",
     "    if False:\n        raise RuntimeError(",
     "tests"),
    # A descida deixava de recusar com um destino `classificacao_de_condicoes`,
    # e o `ADD CONSTRAINT` das quinze rebentava a meio. O
    # `test_com_um_destino_recusa_e_sem_ele_desce_e_volta` da
    # `test_finalidade_das_condicoes_schema.py` tem de a matar.

    # ------------------------------------ KAM-121 (revisao do social do dono)
    #
    # Quatro: a finalidade, as duas metades da descida e a marca de IA. O alvo
    # e a revisao descoberta pelo *glob* (`REV_SOCIAL_DO_DONO`).
    ("arte e aprovacao: o dominio perde a finalidade do conteudo", REV_ARTE_E_APROVACAO_DO_SOCIAL,
     'FINALIDADES_DE_TRANSFERENCIA = (\n'
     '    "\'alojamento\'",\n'
     '    "\'canal\'",\n'
     '    "\'classificacao_de_catalogo\'",\n'
     '    "\'classificacao_de_condicoes\'",\n'
     '    "\'classificacao_de_conteudo\'",\n',
     'FINALIDADES_DE_TRANSFERENCIA = (\n'
     '    "\'alojamento\'",\n'
     '    "\'canal\'",\n'
     '    "\'classificacao_de_catalogo\'",\n'
     '    "\'classificacao_de_condicoes\'",\n'),
    # A revisao corria e o `CHECK` ficava com as dezasseis: o *gate* negava
    # sempre o screening do conteudo. O
    # `test_a_finalidade_e_o_sujeito_do_conteudo_sao_aceites` tem de a matar.
    ('social do dono: a descida apaga o destino', REV_SOCIAL_DO_DONO,
     "    if linhas:\n        raise RuntimeError(",
     "    if False:\n        raise RuntimeError(",
     "tests"),
    # A descida deixava de recusar com um destino `classificacao_de_conteudo`,
    # e o `ADD CONSTRAINT` das dezasseis rebentava a meio. O
    # `test_com_um_destino_recusa_e_sem_ele_desce_apagando_so_o_conteudo_e_volta`
    # tem de a matar.
    ('social do dono: a descida nao apaga as decisoes do conteudo', REV_SOCIAL_DO_DONO,
     "    op.execute(f\"DELETE FROM {DECISOES} WHERE sujeito_tipo = 'conteudo'\")\n",
     "",
     "tests"),
    # Sem o `DELETE`, uma decisao `conteudo` fazia o `ADD CONSTRAINT` dos tres
    # rebentar, e a descida ficava presa. O mesmo ensaio tem de a matar.
    ('social do dono: o item nasce sem a marca de IA', REV_SOCIAL_DO_DONO,
     "is_ai_generated   boolean NOT NULL DEFAULT true,",
     "is_ai_generated   boolean NOT NULL DEFAULT false,",
     "tests"),
    # O criterio 8: um item nascia sem `is_ai_generated`, e nenhum codigo o
    # escreve. O `test_o_catalogo_e_exactamente_o_inventario` tem de a matar.

    # ------------------- KAM-122 (revisao da arte e da aprovacao do social)
    #
    # Oito: a finalidade, a descida, quatro ao gatilho (a aresta para
    # `entregue`, os finais, a legenda e o texto da arte de um aprovado) e duas
    # as restricoes da arte. O alvo
    # e a revisao descoberta pelo *glob* (`REV_ARTE_E_APROVACAO_DO_SOCIAL`), e o
    # ensaio que as mata e o `test_arte_e_aprovacao_do_social_schema.py`.
    ('arte e aprovacao: o dominio nao ganha a finalidade', REV_ARTE_E_APROVACAO_DO_SOCIAL,
     "    \"'geracao_de_imagem'\",\n",
     "",
     "tests"),
    # A revisao corria e o `CHECK` ficava com as dezassete: o *gate* negava
    # sempre o fundo gerado. O
    # `test_a_geracao_de_imagem_e_a_decima_oitava_e_e_aceite` tem de a matar.
    ('arte e aprovacao: a descida apaga o destino', REV_ARTE_E_APROVACAO_DO_SOCIAL,
     "    if linhas:\n        raise RuntimeError(",
     "    if False:\n        raise RuntimeError(",
     "tests"),
    # A descida deixava de recusar com um destino `geracao_de_imagem`, e o
    # `ADD CONSTRAINT` das dezassete rebentava a meio. O
    # `test_com_um_destino_recusa_e_sem_ele_desce_e_volta` tem de a matar.
    ('arte e aprovacao: entregue sem passar por aprovado', REV_ARTE_E_APROVACAO_DO_SOCIAL,
     "(OLD.estado = 'pendente_aprovacao' AND NEW.estado IN ('aprovado', 'rejeitado', 'expirado'))",
     "(OLD.estado = 'pendente_aprovacao' AND NEW.estado IN ('aprovado', 'entregue', 'rejeitado', 'expirado'))",
     "tests"),
    # O criterio 6: um item `pendente_aprovacao` com a hora da aprovacao escrita
    # passava a `entregue` sem o dono o ter aprovado. O
    # `test_entregue_so_de_aprovado` tem de a matar.
    ('arte e aprovacao: um final muda', REV_ARTE_E_APROVACAO_DO_SOCIAL,
     "IF OLD.estado IN ({FINAIS_SQL}) AND NEW IS DISTINCT FROM OLD THEN",
     "IF false AND OLD.estado IN ({FINAIS_SQL}) AND NEW IS DISTINCT FROM OLD THEN",
     "tests"),
    # Um item `rejeitado` ou `expirado` mudava de colunas sem mudar de estado.
    # O `test_os_finais_nao_mudam` tem de a matar.
    ('arte e aprovacao: a legenda de um aprovado muda', REV_ARTE_E_APROVACAO_DO_SOCIAL,
     "               NEW.legenda IS DISTINCT FROM OLD.legenda\n               OR NEW.arte_ref",
     "               NEW.arte_ref",
     "tests"),
    # O criterio 5: a legenda mudava num item `aprovado` e a aprovacao deixava
    # de ser a do que o dono viu. O
    # `test_um_aprovado_nao_muda_a_legenda_a_arte_nem_o_hash` tem de a matar.
    ('arte e aprovacao: o texto da arte de um aprovado muda', REV_ARTE_E_APROVACAO_DO_SOCIAL,
     "               OR NEW.arte_texto IS DISTINCT FROM OLD.arte_texto\n",
     "",
     "tests"),
    # O texto que esta na imagem (o preco em Kz, o nome) mudava num item
    # `aprovado` sem nova aprovacao. O mesmo ensaio tem de a matar.
    ('arte e aprovacao: a arte de outro tenant', REV_ARTE_E_APROVACAO_DO_SOCIAL,
     "\n                   AND left(arte_ref, 38) = 't/' || tenant_id::text)),",
     ")),",
     "tests"),
    # A chave do STO deixava de estar presa ao tenant da linha: um item apontava
    # a arte de outra loja. O
    # `test_a_arte_e_uma_chave_do_sto_do_tenant_da_linha` tem de a matar.
    ('arte e aprovacao: quatro tentativas', REV_ARTE_E_APROVACAO_DO_SOCIAL,
     "CHECK (arte_tentativas BETWEEN 0 AND 3)",
     "CHECK (arte_tentativas BETWEEN 0 AND 4)",
     "tests"),
    # O criterio 9: «max. 3 tentativas de arte por item». O
    # `test_ate_tres_tentativas_e_custo_nao_negativo` tem de a matar.

    # ------------------------------------------------------------- KAM-061
    # O indice de pesquisa: o DDL e a funcao (`db/indice.py`), a camada de
    # resposta e o consumidor (`kamba_core.idx`). **Metade ataca a ligacao e nao
    # o corpo** — o tenant da transaccao, o encaminhamento do consumidor, o
    # filtro na oferta viva —, porque uma funcao certa ligada ao sitio errado
    # passa os ensaios dela. As que a RLS mascara por desenho (o predicado de
    # tenant no *join* da resposta, o do consumidor) nao estao aqui: a segunda
    # defesa sobrevive a perda da primeira, e e para isso que existe.
    ("indice: a porta tn aceita o tenant em qualquer estado", INDICE,
     "WHERE t.id = p_tenant AND t.estado = 'ativo'",
     "WHERE t.id = p_tenant", PRODUTOS),
    # O dominio inteiro e nao so o valor que a prosa nomeia: o `onboarding` e a
    # omissao, e o `test_tenant_em_onboarding_zero_resultados_com_visivel` mata.
    ("indice: a porta tn so fecha o suspenso", INDICE,
     "WHERE t.id = p_tenant AND t.estado = 'ativo'",
     "WHERE t.id = p_tenant AND t.estado <> 'suspenso'", PRODUTOS),
    ("indice: o ramo tri volta a sortear o empate no limite", INDICE,
     "WHERE d.visivel AND p_q_norm <% d.nome_norm\n         ORDER BY sc DESC, d.doc_id",
     "WHERE d.visivel AND p_q_norm <% d.nome_norm\n         ORDER BY sc DESC", PRODUTOS),
    ("indice: o ramo fts volta a sortear o empate no limite", INDICE,
     "WHERE d.visivel AND d.fts @@ q.tsq\n         ORDER BY sc DESC, d.doc_id",
     "WHERE d.visivel AND d.fts @@ q.tsq\n         ORDER BY sc DESC", PRODUTOS),
    # O defeito D7, reintroduzido.
    ("indice: o ramo fts volta ao plainto_tsquery", INDICE,
     "websearch_to_tsquery('idx.kamba_pt'::regconfig, p_q_or)",
     "plainto_tsquery('idx.kamba_pt'::regconfig, p_q_or)", PRODUTOS),
    ("indice: um HNSW no embedding", INDICE,
     "CREATE INDEX search_doc_tenant    ON idx.search_doc (tenant_id) WHERE visivel\n",
     "CREATE INDEX search_doc_tenant    ON idx.search_doc (tenant_id) WHERE visivel;\n"
     "CREATE INDEX search_doc_ann ON idx.search_doc USING hnsw (embedding halfvec_cosine_ops)\n",
     PRODUTOS),
    ("indice: o kamba_app passa a apagar documentos", INDICE,
     "GRANT SELECT, INSERT, UPDATE ON idx.search_doc TO kamba_app;",
     "GRANT SELECT, INSERT, UPDATE, DELETE ON idx.search_doc TO kamba_app;", PRODUTOS),
    # As duas da RLS morrem no X-03 do *gate* 6: com o contexto de A, a leitura
    # da tabela traz o canario de B.
    ("indice: a politica do search_doc deixa passar tudo", INDICE,
     "CREATE POLICY tenant_iso ON idx.search_doc\n  USING (tenant_id = ",
     "CREATE POLICY tenant_iso ON idx.search_doc\n  USING (true OR tenant_id = ",
     ISOLAMENTO),
    ("indice: as entradas globais do lexico passam a ser todas", INDICE,
     "FOR SELECT USING (tenant_id IS NULL)",
     "FOR SELECT USING (true)", ISOLAMENTO),
    # A ligacao: a transaccao da resposta abre com outro tenant que nao o do
    # pedido. A funcao e a consulta ficam certas, e tudo o que sai e vazio.
    ("pesquisa: a transaccao abre com outro tenant", IDX_PESQUISA,
     "with tx(conexao, tenant) as cursor:",
     'with tx(conexao, "00000000-0000-0000-0000-000000000000") as cursor:', PRODUTOS),
    # KAM-063: a transaccao curta do modo hibrido (o modelo dos vectores e a
    # normalizacao) tambem e do tenant do contexto. Aberta com outro, o indice
    # parece sem vectores e a pesquisa hibrida passa a lexical.
    ("pesquisa: a transaccao do modelo abre com outro tenant", IDX_PESQUISA,
     "with tx(conexao, tenant) as previo:",
     'with tx(conexao, "00000000-0000-0000-0000-000000000000") as previo:', PRODUTOS),
    ("pesquisa: a resposta perde o filtro do publicado", IDX_PESQUISA,
     "   WHERE v.publicado\n     AND (%s", "   WHERE true\n     AND (%s", PRODUTOS),
    # KAM-386: a consulta com filtros tem as mesmas defesas, e larga o menos possivel. No indice, a
    # flag que chega ao consumidor e a volta que reescreve o que ela mudou.
    ("pesquisa: com filtros, a resposta perde o filtro do publicado", IDX_PESQUISA,
     "     WHERE v.publicado\n  ), p AS", "     WHERE true\n  ), p AS", PRODUTOS),
    ("pesquisa: larga filtros sem precisar", IDX_PESQUISA,
     "WHERE soma = (SELECT min(soma) FROM p)", "WHERE soma >= (SELECT min(soma) FROM p)", PRODUTOS),
    ("pesquisa: um preco por consulta cumpre o tecto", IDX_PESQUISA,
     "GREATEST(COALESCE(v.preco_minor, {MAXIMO_BIGINT}) - %s::bigint",
     "GREATEST(COALESCE(v.preco_minor, 0) - %s::bigint", PRODUTOS),
    ("pesquisa: fora do preco, o mais perto deixa de vir primeiro", IDX_PESQUISA,
     "CASE WHEN fora_do_preco > 0 THEN (-fora_do_preco)::real ELSE o_score END",
     "CASE WHEN fora_do_preco > 0 THEN fora_do_preco::real ELSE o_score END", PRODUTOS),
    ("pesquisa: o que so esta na descricao passa por pedido", IDX_PESQUISA,
     "so_parecidos = bool(largados) or not nomeado", "so_parecidos = bool(largados)", PRODUTOS),
    ("pesquisa: com o agr por ligar, a descricao volta a responder", IDX_PESQUISA,
     "(d.caracteristicas_canon IS NULL OR c.o_rk_sem", "(true OR c.o_rk_sem", PRODUTOS),
    ("lexico: o que o dono acabou de escrever espera pelo TTL", IDX_LEXICO,
     "or (a_par_do_indice and entrada.marca != marca)", "or False", PRODUTOS),
    ("pesquisa: a marca recusada volta a sair", IDX_PESQUISA,
     'recusa=tsquery(filtros.sem_marcas, "A")', "recusa=None", PRODUTOS),
    # KAM-387: o que se oferece em vez do que falta tem de se poder vender.
    ("ajuda: oferece um esgotado como alternativa", IDX_AJUDA,
     "   WHERE v.publicado AND v.stock_nivel <> 'esgotado'\n     AND {_ACTIVA}\n   ORDER BY",
     "   WHERE v.publicado\n     AND {_ACTIVA}\n   ORDER BY", PRODUTOS),
    ("ajuda: oferece um despublicado como alternativa", IDX_AJUDA,
     "   WHERE v.publicado AND v.stock_nivel <> 'esgotado'\n     AND {_ACTIVA}\n   ORDER BY",
     "   WHERE v.stock_nivel <> 'esgotado'\n     AND {_ACTIVA}\n   ORDER BY", PRODUTOS),
    ("ajuda: oferece uma categoria so de esgotados", IDX_AJUDA,
     "     AND v.publicado AND v.stock_nivel <> 'esgotado'\n     AND {_ACTIVA}\n   GROUP BY",
     "     AND v.publicado\n     AND {_ACTIVA}\n   GROUP BY", PRODUTOS),
    ("ajuda: a referencia mostra um artigo despublicado", IDX_AJUDA,
     "AND v.publicado AND lower(v.sku)", "AND lower(v.sku)", PRODUTOS),
    # KAM-415, em `tests_produtos/test_descricao.py`: um palpite nunca se compra sozinho, nem mostra o que nao se vende.
    ("descricao: o que se acha pelo uso vai como certo", IDX_DESCRICAO,
     "            casam=True,\n            so_parecidos=True,\n", "            casam=True,\n            so_parecidos=False,\n", PRODUTOS),
    ("descricao: mostra um artigo despublicado", IDX_DESCRICAO,
     "AND d.visivel AND v.publicado AND {_ACTIVA}", "AND d.visivel AND {_ACTIVA}", PRODUTOS),
    ("descricao: uma loja suspensa continua a responder", IDX_DESCRICAO,
     "AND v.publicado AND {_ACTIVA}", "AND v.publicado", PRODUTOS),
    ("descricao: o esgotado vem a frente", IDX_DESCRICAO,
     '(_campo(linha, "stock_nivel", 7) == "esgotado", vistos[tipo], i, linha)', "(False, vistos[tipo], i, linha)", PRODUTOS),
    ("descricao: o preco do pedido nao conta", IDX_DESCRICAO,
     "cumprem or lidas, leitura.tipos", "lidas, leitura.tipos", PRODUTOS),
    ("descricao: um artigo que so partilha uma palavra fica como certo", IDX_DESCRICAO,
     "    do_nome = not leitura.descreve and (", "    do_nome = (True) and (", PRODUTOS),
    ("descricao: uma loja acabada de importar passa sempre do tecto", IDX_DESCRICAO,
     "        cursor.execute(SQL_SEM_CICLOS)\n", "", PRODUTOS),
    ("descricao: o que o cliente recusa oferece-se", IDX_DESCRICAO,
     "        if pedidos & set(usos.tipos_do_artigo(nome)) and usos.serve(leitura, nome)\n",
     "        if pedidos & set(usos.tipos_do_artigo(nome))\n", PRODUTOS),
    ("descricao: sem tempo de ler, um artigo errado volta a sair como certo", IDX_DESCRICAO,
     "return replace(procura, so_parecidos=True) if procura.linhas and leitura.descreve else procura", "return procura", PRODUTOS),
    ("descricao: uma leitura lenta deita fora a pesquisa que ja havia", "services/agr/src/kamba_agr/tls/idx.py",
     "            return descricao.sem_leitura(texto, procura)\n        raise\n",
     # Deixar sair o erro da base parecia carga da maquina, e a prova saia invalida.
     "            return descricao.sem_leitura(texto, descricao.replace(procura, linhas=()))\n        raise\n", PRODUTOS),
    # KAM-413, em `tests_produtos/test_sugestoes.py`: o que se sugere vende-se, e nao diz o que uma pessoa comprou.
    ("sugestoes: sugere um esgotado", IDX_SUGESTOES,
     "WHERE v.publicado AND v.stock_nivel <> 'esgotado' AND", "WHERE v.publicado AND", PRODUTOS),
    ("sugestoes: sugere um despublicado", IDX_SUGESTOES,
     "WHERE v.publicado AND v.stock_nivel <> 'esgotado' AND", "WHERE v.stock_nivel <> 'esgotado' AND", PRODUTOS),
    ("sugestoes: uma so pessoa ja faz um par", IDX_SUGESTOES,
     "GROUP BY l.ref HAVING count(DISTINCT l.contact_id) >= {MINIMO_DE_PESSOAS}", "GROUP BY l.ref", PRODUTOS),
    ("sugestoes: uma so compra muda a ordem da categoria", IDX_SUGESTOES,
     "GROUP BY ref HAVING count(DISTINCT contact_id) >= {MINIMO_DE_PESSOAS}", "GROUP BY ref", PRODUTOS),
    ("sugestoes: as compras do dono contam", IDX_SUGESTOES,
     "       AND NOT EXISTS (SELECT FROM da_casa c WHERE c.contact_id = coalesce(f.para, o.contact_id))\n", "", PRODUTOS),
    ("sugestoes: uma cadeia de fusoes sao varias pessoas", IDX_SUGESTOES,
     "WHERE c.merged_into IS NOT NULL AND k.passos < 16", "WHERE false", PRODUTOS),
    ("sugestoes: uma compra com o dinheiro por devolver conta", IDX_SUGESTOES,
     "'cancelada', 'reembolso_pendente', 'em_disputa', 'reembolsada'", "'cancelada', 'reembolsada'", PRODUTOS),
    ("sugestoes: a loja que as desligou continua a sugerir", IDX_SUGESTOES,
     "        if not sugerir.valor:\n", "        if False:\n", PRODUTOS),
    ("sugestoes: sugere o que ja esta no carrinho", IDX_SUGESTOES,
     "AND o.sku = ANY(%s::text[]))", "AND o.sku = ANY(%s::text[]) AND false)", PRODUTOS),
    # KAM-385, em `tests_produtos/test_ajuda.py`: `test_um_artigo_pausado_nao_se_encontra_pelo_codigo`,
    # `test_a_igual_ganha_a_que_so_difere_nos_hifenes` e `test_o_codigo_de_doze_e_o_de_treze_com_o_zero_sao_o_mesmo`.
    ("codigo: mostra um artigo pausado", IDX_AJUDA,
     "     WHERE v.tenant_id = {_DO_TENANT} AND v.publicado AND {_ACTIVA}\n  ), n AS",
     "     WHERE v.tenant_id = {_DO_TENANT} AND {_ACTIVA}\n  ), n AS", PRODUTOS),
    ("codigo: a referencia igual nao ganha a parecida", IDX_AJUDA, "   WHERE grau = melhor\n", "   WHERE true\n", PRODUTOS),
    ("codigo: o de doze nao e o de treze com o zero", IDX_AJUDA,
     "        ON lower(v.sku) = d.dita OR lpad(o.codigo_barras, 14, '0') = d.codigo\n",
     "        ON lower(v.sku) = d.dita OR o.codigo_barras = d.codigo\n", PRODUTOS),
    ("ajuda: uma loja suspensa continua a oferecer", IDX_AJUDA,
     " AND t.estado = 'ativo')", ")", PRODUTOS),
    ("ajuda: material de construcao deixa de ser uma categoria", "libs/py-core/src/kamba_core/idx/filtros.py",
     'livre or t == "de" for', "livre for", PRODUTOS),
    ("consumidor: a ficha nao chega ao indice", IDX_CONSUMIDOR,
     "        partial(efeito, com_ficha=com_ficha),\n", "        efeito,\n", PRODUTOS),
    ("consumidor: ligar a flag nao reescreve o que ja la esta", IDX_CONSUMIDOR,
     "(caracteristicas_canon IS NOT NULL) <> %s)", "%s::boolean IS NULL)", PRODUTOS),
    ("pesquisa: o teto de preco deixa de filtrar", IDX_PESQUISA,
     "(%s::bigint IS NULL OR v.preco_minor <= %s::bigint)",
     "(%s::bigint IS NULL OR %s::bigint IS NOT NULL)", PRODUTOS),
    # KAM-356: o cursor do «ver mais» compara o `o_score` (`real`) como double: o
    # texto curto do float4 vira outro numero, e a ultima oferta de cada pagina
    # volta na seguinte.
    ("pesquisa: o keyset le o cursor como double e repete a oferta", IDX_PESQUISA,
     "        > (%s::real, %s::bigint, %s::bigint, %s::text)\n",
     "        > (%s::double precision, %s::bigint, %s::bigint, %s::text)\n", PRODUTOS),
    # A ligacao do consumidor: o tipo de produto deixa de chegar ao efeito.
    ("consumidor: o produto deixa de ser encaminhado", IDX_CONSUMIDOR,
     "    if tipo == PRODUTO_ALTERADO:\n",
     '    if tipo == "catalog.price_changed":\n', PRODUTOS),
    ("consumidor: o visivel ignora o estado do tenant", IDX_CONSUMIDOR,
     "(u.publicado AND t.estado = 'ativo')",
     "u.publicado", PRODUTOS),
    # KAM-062: o *worker* reescreve os marcados, e so os visiveis. Sem o
    # `AND visivel`, um documento escondido cuja oferta desapareceu era marcado
    # em todas as voltas e o ciclo nao acabava.
    ("consumidor: o worker reindexa tambem os invisiveis", IDX_CONSUMIDOR,
     "     AND visivel\n     AND (norm_versao < %s",
     "     AND (norm_versao < %s", PRODUTOS),
    ("consumidor: o visivel ignora a oferta", IDX_CONSUMIDOR,
     'bool(linha["publicado"])', "True", PRODUTOS),
    # KAM-199: a activacao do lexico de *dataset*. A tolerancia do §14.3 na
    # base afrouxada de 2 para 3 pontos (o `test_os_dois_limites_do_verde`); o
    # gatilho desligado (o `test_sem_relatorio_a_entrada_continua_presa`); e a
    # **ligacao** cortada — o relatorio anexado basta, meca ele a entrada ou
    # nao (o `test_o_relatorio_versionado_anexa_se_e_nao_solta_nada` e o
    # `test_uma_entrada_que_o_relatorio_nao_mediu_fica_presa`).
    ("indice: um relatorio vermelho entra no eval_relatorio", INDICE,
     "CHECK (ndcg_at_3_base - ndcg_at_3 <= 0.02 AND",
     "CHECK (ndcg_at_3_base - ndcg_at_3 <= 0.03 AND", PRODUTOS),
    ("indice: o lexico de dataset solta-se sem relatorio", INDICE,
     "  IF NEW.origem = 'dataset' AND NEW.activo AND NOT EXISTS (",
     "  IF false AND NOT EXISTS (", PRODUTOS),
    ("indice: qualquer relatorio verde solta qualquer entrada", INDICE,
     "          AND r.termos @> jsonb_build_array(jsonb_build_object(",
     "          AND true OR r.termos @> jsonb_build_array(jsonb_build_object(", PRODUTOS),
    # --------------------------------------------------- KAM-197 (0051)
    # A repeticao com **outra encomenda** deixa de ser recusada (o `AND` liga
    # antes do `OR`, pelo que so a comparacao do `order_id` se desliga): o mesmo
    # pedido sobre outra encomenda devolvia o caso antigo em silencio. O subcaso
    # `encomenda` do `test_uma_repeticao_que_diverge_e_recusada` tem de a matar
    # — sobreviveu a primeira versao do ensaio, que so variava o valor e o
    # motivo (achado da revisao adversarial) —, e o
    # `test_duplicados_x10_dao_um_caso` tem de ficar verde.
    ("revisao 0051: a repeticao que diverge passa", REV_REEMBOLSOS,
     "          IF v_antes.order_id IS DISTINCT FROM p_order_id\n",
     "          IF false AND v_antes.order_id IS DISTINCT FROM p_order_id\n",
     "tests_pagamentos"),
    # O indice deixa de ser unico: o `ON CONFLICT` deixa de ter arbitro e a
    # porta falha em todas as chamadas — o que prova que a idempotencia e da
    # base e nao de um `SELECT` antes do `INSERT`.
    ("revisao 0051: o indice do pedido deixa de ser unico", REV_REEMBOLSOS,
     'f"CREATE UNIQUE INDEX {INDICE} ON {REEMBOLSOS}',
     'f"CREATE INDEX {INDICE} ON {REEMBOLSOS}',
     "tests_pagamentos"),
    # Um quinto motivo entra na lista fechada. Dois ensaios a matam: a recusa a
    # correr (`test_um_motivo_fora_do_contrato_e_recusado`) e o confronto da
    # funcao instalada com o ficheiro do contrato.
    ("revisao 0051: um motivo fora do contrato entra na lista", REV_REEMBOLSOS,
     '    "\'pagamento_apos_cancelamento\'",\n',
     '    "\'pagamento_apos_cancelamento\'",\n    "\'reembolso\'",\n',
     "tests_pagamentos"),
    # A moeda deixa de ser confrontada com a da encomenda.
    ("revisao 0051: a moeda do pedido deixa de contar", REV_REEMBOLSOS,
     "IF p_currency IS DISTINCT FROM v_moeda THEN",
     "IF false THEN",
     "tests_pagamentos"),
    # **A ligacao do mapa**: o duplicado pelo `hmac` deixa de produzir evento,
    # e a regra 4 volta a nao disparar pelo caminho do ledger (divida 211). O
    # `test_o_duplicado_sai_como_payment_confirmed_valido` tem de a matar.
    ("revisao 0051: o duplicado do hmac sai do mapa", REV_REEMBOLSOS,
     "('pagamento_duplicado', 'hmac', 'payment.confirmed', 1)",
     "('pagamento_duplicado', 'sistema', 'payment.confirmed', 1)",
     "tests_pagamentos"),
    # A porta mexe na cobranca. O `test_o_caso_abre_sem_linha_nova_no_ledger`
    # tem de a matar pela asercao do **estado** da cobranca (o `UPDATE` nao
    # acrescenta linha ao ledger, pelo que a contagem nao a ve), ou pelo erro
    # que o `UPDATE` levante.
    ("revisao 0051: a guarda do downgrade le sob FORCE", REV_REEMBOLSOS,
     '    op.execute(f"ALTER TABLE {REEMBOLSOS} NO FORCE ROW LEVEL SECURITY")\n',
     "",
     "tests_pagamentos"),
    # **A licao da `0046`, a valer.** Sem o `NO FORCE`, a contagem da guarda
    # corre sob `tenant_iso` sem `app.tenant_id` e le zero: o `downgrade` passa e
    # apaga a ligacao do caso ao pedido. O
    # `test_com_um_caso_aberto_por_pedido_o_downgrade_recusa` tem de a matar.
    ("revisao 0051: a porta toca na cobranca", REV_REEMBOLSOS,
     "            RETURN v_caso;\n",
     "            UPDATE platform.payment_charges SET estado = 'reembolso_pendente'"
     " WHERE tenant_id = p_tenant_id AND order_id = p_order_id;\n"
     "            RETURN v_caso;\n",
     "tests_pagamentos"),
    # ------------------------------------------- KAM-097 (revisao de T&S)
    #
    # Sete, e cada uma tira uma barreira que so a base tem. A suite e a
    # `tests`, e o modulo que as tem de matar e o `db/tests/test_trust_schema.py`.
    ("trust: o sinal perde o FORCE da RLS", REV_CONTA_CONFIRMADA,
     'ts_signal_detalhe_ck CHECK ({detalhe})")\n'
     '    op.execute(f"ALTER TABLE {SINAIS} FORCE ROW LEVEL SECURITY")\n',
     'ts_signal_detalhe_ck CHECK ({detalhe})")\n'),
    # O dono da tabela via e escrevia os sinais de todos os tenants. O
    # `test_a_rls_esta_ligada_e_forcada_nas_duas` tem de a matar.
    ("trust: o kamba_app escreve a linha humana e o recurso", REV_TRUST,
     "          IF current_user = 'kamba_app'\n",
     "          IF false AND current_user = 'kamba_app'\n",
     "tests"),
    # O tenant levantava a propria sancao com uma linha de recurso `provido`. O
    # `test_a_aplicacao_escreve_avisos_automaticos_e_nada_humano` tem de a matar.
    ("trust: a suspensao automatica passa", REV_TRUST,
     "CHECK (origem = 'humana' OR passo IN ('aviso', 'limitacao'))",
     "CHECK (origem IN ('humana', 'automatica'))",
     "tests"),
    # A maquina suspendia. O
    # `test_a_suspensao_e_o_encerramento_nunca_sao_automaticos` tem de a matar.
    ("trust: o salto passa sem justificacao", REV_TRUST,
     "               AND NEW.justificacao_salto IS NULL THEN\n",
     "               AND false THEN\n",
     "tests"),
    # Uma suspensao sem aviso nem limitacao antes, e sem uma linha escrita a
    # dizer porque. O `test_a_humana_leva_caso_e_o_salto_leva_justificacao` tem
    # de a matar.
    ("trust: a severidade deixa de ser a do tipo", REV_CONTA_CONFIRMADA,
     "                AND severidade = 'media')\n"
     "            OR (tipo IN ('foto_repetida', 'preco_anomalo', 'comprador_noutra_loja_do_dono',\n",
     "                AND severidade IN ('baixa', 'media', 'alta'))\n"
     "            OR (tipo IN ('foto_repetida', 'preco_anomalo', 'comprador_noutra_loja_do_dono',\n"),
    # Um sinal de `confirmacao_suspeita` escrito antes do consumidor com
    # severidade `baixa` ficava com a chave e pesava menos. O
    # `test_a_severidade_da_base_e_a_do_modulo_tipo_a_tipo` tem de a matar.
    ("trust: a chave deixa de estar presa a origem", REV_TRUST,
     "                AND chave = concat('recurso:', recurso_de) AND left(autor, 8) <> 'sistema:')),\n",
     "                AND chave = concat('recurso:', recurso_de) AND left(autor, 8) <> 'sistema:')\n"
     "            OR true),\n",
     "tests"),
    # O `kamba_app` ocupava a chave `recurso:<id>` de um recurso por decidir, e
    # o desfecho real saia repetido (achado 8 da revisao adversarial). O
    # `test_a_chave_e_o_autor_estao_presos_a_origem` tem de a matar.
    ("trust: o instante de um sinal recua", REV_TRUST,
     "          NEW.ocorrido_em := greatest(least(NEW.ocorrido_em, now()), now() - interval '1 day');\n",
     "          NEW.ocorrido_em := NEW.ocorrido_em;\n",
     "tests"),
    # Um sinal datado de 2000 decaia para zero no risco (achado 1). O
    # `test_o_instante_de_um_sinal_nao_se_recua_nem_se_adianta` tem de a matar.

    ("consumidor: o evento do tenant ignora o estado", IDX_CONSUMIDOR,
     "SET visivel = COALESCE((SELECT t.estado = 'ativo'",
     "SET visivel = COALESCE((SELECT true", PRODUTOS),
    ("consumidor: a oferta que desaparece fica visivel", IDX_CONSUMIDOR,
     "        bd.executar(SQL_ESCONDER_DOCUMENTO, (sku,))\n",
     '        bd.executar("SELECT %s", (sku,))\n', PRODUTOS),
    # --------------------------------------------------- KAM-059 (billing)
    # Uma por barreira da revisao, e cada uma com o ensaio que a mata nomeado.
    # O ciclo fica `paga` sem a cobranca paga no ledger:
    # `test_o_ciclo_nao_fica_paga_sem_a_cobranca_paga`.
    ("billing: o ciclo paga sem o ledger", REV_BILLING,
     "          IF NEW.estado = 'paga' AND NOT EXISTS (\n",
     "          IF false AND NEW.estado = 'paga' AND NOT EXISTS (\n",
     "tests_pagamentos"),
    # Uma aprovacao de ops basta: o subcaso `ops` do
    # `test_o_ledger_recusa_a_confirmacao_manual_sem_a_dupla`.
    ("billing: uma aprovacao de ops basta", REV_BILLING,
     "                    AND a.valor_minor = NEW.valor_minor) < 2 THEN",
     "                    AND a.valor_minor = NEW.valor_minor) < 1 THEN",
     "tests_pagamentos"),
    # O G8 da `0032` volta a valer para os ciclos, e a confirmacao de ops deixa
    # de passar (ela nao escreve fase de `manual_confirmations`):
    # `test_uma_aprovacao_nao_conclui_e_a_segunda_de_outra_pessoa_conclui`.
    ("billing: o G8 do dono volta aos ciclos", REV_BILLING,
     "          FOR EACH ROW WHEN (NEW.billing_cycle_id IS NULL)\n",
     "          FOR EACH ROW\n",
     "tests_pagamentos"),
    # O caminho do dono abre-se aos ciclos:
    # `test_uma_confirmacao_manual_do_dono_nao_entra_numa_cobranca_de_ciclo`.
    ("billing: o dono confirma o proprio ciclo", REV_BILLING,
     "                        AND c.billing_cycle_id IS NOT NULL) THEN",
     "                        AND false) THEN",
     "tests_pagamentos"),
    # A comissao facturavel entra: `test_so_sombra_e_so_o_calculo_da_taxa`.
    ("billing: a comissao deixa de ser so sombra", REV_BILLING,
     "            CONSTRAINT commission_accruals_so_sombra CHECK (modo = 'sombra'),\n",
     "",
     "tests_pagamentos"),
    # A sombra mede uma confirmacao humana:
    # `test_um_pagamento_confirmado_manual_nao_entra_na_sombra`.
    ("billing: a sombra aceita o caminho humano", REV_BILLING,
     "             OR v_evento.authn_method NOT IN (",
     "             OR false AND v_evento.authn_method NOT IN (",
     "tests_pagamentos"),
    # A politica do billing abre as contas de todas as PMEs:
    # `test_o_billing_nao_ve_as_contas_de_pme_de_outro_tenant`.
    ("billing: o papel do PAY le as contas de todas as PME", REV_BILLING,
     "          USING (beneficiary_kind = 'plataforma_receita_propria')",
     "          USING (true)",
     "tests_pagamentos"),
    # O preco novo deixa de ficar auditado com a entidade certa:
    # `test_o_preco_novo_nao_toca_no_ciclo_emitido_e_fica_auditado`.
    ("billing: o preco audita-se noutra entidade", REV_BILLING,
     "'price.update', 'price_book', NEW.id::text,",
     "'price.update', 'precario', NEW.id::text,",
     "tests_pagamentos"),
    # A PME paga o proprio ciclo com um `hmac` directo na porta:
    # `test_a_pme_nao_paga_o_proprio_ciclo_pelo_ledger`.
    ("billing: qualquer papel escreve o ledger de um ciclo", REV_BILLING,
     "          IF NEW.billing_cycle_id IS NOT NULL\n"
     "             AND session_user::text <> '{PAPEL_DO_PAY}' THEN",
     "          IF false AND NEW.billing_cycle_id IS NOT NULL\n"
     "             AND session_user::text <> '{PAPEL_DO_PAY}' THEN",
     "tests_pagamentos"),
    # O papel de billing escreve no ledger das encomendas:
    # `test_o_billing_nao_cria_nem_paga_cobrancas_de_encomenda`.
    ("billing: o papel do PAY escreve o ledger das encomendas", REV_BILLING,
     "          IF NEW.billing_cycle_id IS NULL\n"
     "             AND session_user::text = '{PAPEL_DO_PAY}' THEN",
     "          IF false AND NEW.billing_cycle_id IS NULL\n"
     "             AND session_user::text = '{PAPEL_DO_PAY}' THEN",
     "tests_pagamentos"),
    # Uma tentativa 2 num ciclo pago: `test_um_ciclo_pago_nao_recebe_cobranca_nova`.
    ("billing: um ciclo pago recebe cobranca nova", REV_BILLING,
     "                  AND b.estado IN ('aberto', 'cobranca_emitida', 'em_atraso')) THEN",
     "                  ) THEN",
     "tests_pagamentos"),
    # O pagamento de um ciclo anulado reverte:
    # `test_o_pagamento_de_um_ciclo_anulado_fica_no_ledger_e_nao_o_paga`.
    ("billing: o pagamento olha para o ciclo anulado", REV_BILLING,
     "             AND estado IN ('cobranca_emitida', 'em_atraso')\n",
     "\n",
     "tests_pagamentos"),
    # O G8 de ops deixa de correr com `replica`:
    # `test_os_gatilhos_do_billing_correm_sempre`.
    ("billing: o G8 de ops na omissao", REV_BILLING,
     '"ALTER TABLE platform.payment_events ENABLE ALWAYS TRIGGER payment_events_g8_ops"',
     '"ALTER TABLE platform.payment_events ENABLE TRIGGER payment_events_g8_ops"',
     "tests_pagamentos"),
    # Um `dono` com duas aprovacoes passa, e um terceiro actor tambem:
    # `test_duas_aprovacoes_nao_servem_outro_actor_nem_outro_tipo`.
    ("billing: o G8 de ops aceita outro actor_kind", REV_BILLING,
     "          IF NEW.actor_kind <> 'ops' THEN",
     "          IF false AND NEW.actor_kind <> 'ops' THEN",
     "tests_pagamentos"),
    ("billing: o G8 de ops aceita um actor sem aprovacao", REV_BILLING,
     "                WHERE a.charge_id = NEW.charge_id AND a.actor_id = NEW.actor_id\n",
     "                WHERE a.charge_id = NEW.charge_id\n",
     "tests_pagamentos"),
    # --------------------------------------------------- KAM-092 (eventos do tenant)
    # Uma por barreira das duas portas, e cada uma com o ensaio que a mata.
    # Activa com um gate vermelho: `test_falta_exactamente_um_gate_nao_activa`.
    ("tenant: activa sem os seis gates", REV_TENANT,
     "            IF cardinality(v_falta) > 0 THEN\n"
     "              RAISE EXCEPTION 'tenant sem os gates de activacao'",
     "            IF false THEN\n"
     "              RAISE EXCEPTION 'tenant sem os gates de activacao'",
     "tests"),
    # Aprova sem o agregador: `test_falta_exactamente_uma_condicao_nao_aprova`.
    ("tenant: aprova sem o agregador", REV_TENANT,
     "            IF cardinality(v_falta) > 0 THEN\n"
     "              RAISE EXCEPTION 'aprovacao sem as condicoes do agregador'",
     "            IF false THEN\n"
     "              RAISE EXCEPTION 'aprovacao sem as condicoes do agregador'",
     "tests"),
    # Qualquer par de estados passa: `test_os_vinte_e_cinco_pares`.
    ("tenant: qualquer transicao do tenant passa", REV_TENANT,
     "          IF NOT EXISTS (SELECT 1 FROM {TRANSICOES_DO_TENANT} a\n",
     "          IF false AND NOT EXISTS (SELECT 1 FROM {TRANSICOES_DO_TENANT} a\n",
     "tests"),
    # Um tenant transita outro: `test_o_tenant_a_nao_transita_o_b`.
    ("tenant: a transicao fora do contexto do tenant", REV_TENANT,
     "             OR current_setting('app.tenant_id', true) IS DISTINCT FROM p_tenant_id::text THEN",
     "             OR false THEN",
     "tests"),
    # O caso de outro tenant avanca: o mesmo ensaio, pela segunda porta.
    ("tenant: o avanco fora do contexto do caso", REV_TENANT,
     "          IF current_setting('app.tenant_id', true) IS DISTINCT FROM v_caso.tenant_id::text THEN",
     "          IF false THEN",
     "tests"),
    # A repeticao de um evento do caso e recusada em vez de devolvida:
    # `test_aprovar_duas_vezes_da_um_evento`.
    ("tenant: a repeticao do evento do caso deixa de ser reconhecida", REV_TENANT,
     "            IF EXISTS (SELECT 1 FROM {TRANSICOES_DO_CASO} t\n",
     "            IF false AND EXISTS (SELECT 1 FROM {TRANSICOES_DO_CASO} t\n",
     "tests"),
    # O screening `bloqueada` deixa de bloquear:
    # `test_screening_o_mais_restritivo_e_so_a_fila_levanta_a_bloqueada`.
    ("tenant: o screening bloqueado aprova", REV_TENANT,
     "                            AND s.decisao = 'bloqueada')\n",
     "                            AND s.decisao = 'nenhuma')\n",
     "tests"),
    # O recurso de `categoria` na fila deixa de levantar a `bloqueada`: o mesmo
    # ensaio, no subcaso do recurso aprovado.
    ("tenant: o recurso de categoria deixa de levantar a bloqueada", REV_TENANT,
     "                 AND NOT platform.revisao_aprovada(p_onboarding_id, v_tenant, 'categoria'))\n",
     "                 AND true)\n",
     "tests"),
    # Um caso `kyc` aprovado basta, com outro rejeitado ou por decidir:
    # `test_um_caso_kyc_aprovado_e_outro_por_decidir_ou_rejeitado_nao_aprova`.
    ("tenant: um caso de revisao aprovado basta", REV_TENANT,
     "             AND NOT EXISTS (\n",
     "             AND true OR NOT EXISTS (\n",
     "tests"),
    # A activacao deixa de voltar ao agregador e a ordem do tripleto:
    # `test_a_fase_posta_a_mao_nao_activa`.
    ("tenant: a activacao confia na fase", REV_TENANT,
     "            IF cardinality(v_falta) > 0 THEN\n"
     "              RAISE EXCEPTION 'tenant sem a aprovacao e o provisionamento'",
     "            IF false THEN\n"
     "              RAISE EXCEPTION 'tenant sem a aprovacao e o provisionamento'",
     "tests"),
    # Uma fase escrita por fora passa por repeticao muda:
    # `test_uma_fase_escrita_por_fora_nao_e_repeticao`.
    ("tenant: a repeticao nao confere o evento", REV_TENANT,
     "              IF v_tipo IS NOT NULL\n",
     "              IF false AND v_tipo IS NOT NULL\n",
     "tests"),
    # Activar levanta uma suspensao: `test_activar_nao_levanta_uma_suspensao`.
    ("tenant: activar a partir de um tenant fora de onboarding", REV_TENANT,
     "               IS DISTINCT FROM 'onboarding' THEN\n",
     "               IS DISTINCT FROM (SELECT t.estado FROM platform.tenants t WHERE t.id = v_caso.tenant_id) THEN\n",
     "tests"),
    # Um canal desligado conta: `test_um_canal_desligado_de_outra_tentativa_nao_conta`.
    ("tenant: o canal desligado conta", REV_TENANT,
     "               AND ch.estado NOT IN ('desligado', 'encerrado');\n"
     "            IF v_canais <> 1 THEN",
     "               ;\n"
     "            IF v_canais <> 1 THEN",
     "tests"),
    # A amostragem passa a contar na aprovacao: `test_a_amostragem_nao_conta_na_aprovacao`.
    ("tenant: a aprovacao conta a amostragem como intervencao", REV_TENANT,
     "                   WHERE r.onboarding_id = v_caso.id AND r.tipo <> 'auditoria')));",
     "                   WHERE r.onboarding_id = v_caso.id)));",
     "tests"),
    # A ligacao: a activacao deixa o caso fora de `activo`:
    # `test_com_os_seis_activa_regista_e_emite_um_evento_valido`.
    ("tenant: a activacao nao fecha o caso", REV_TENANT,
     "               SET fase = 'activo', activo_at = now()\n",
     "               SET activo_at = now()\n",
     "tests"),
    # A amostragem do KAM-089 passa a contar como intervencao humana:
    # `test_a_amostragem_nao_conta_como_intervencao`.
    ("tenant: o evento conta a amostragem como intervencao", REV_TENANT,
     "                   WHERE r.onboarding_id = v_caso.id AND r.tipo <> 'auditoria'))));",
     "                   WHERE r.onboarding_id = v_caso.id))));",
     "tests"),
    # ------------------------------ KAM-095 (revisao da lista de espera)
    #
    # Onze, e cada uma tira uma barreira que so a base tem. O alvo e a revisao
    # descoberta pelo *glob* (`REV_LISTA_DE_ESPERA`), porque o numero e
    # provisorio. A suite e a `tests`, e o modulo que as tem de matar e o
    # `db/tests/test_lista_espera_schema.py`, com o ensaio nomeado em cada uma.
    #
    # O dono da tabela le e escreve as entradas de todos os tenants:
    # `test_a_rls_esta_forcada_na_fila`.
    ("lista de espera: a entrada perde o FORCE da RLS", REV_LISTA_DE_ESPERA,
     '    rls.enable_tenant_rls("waitlist_entry")\n',
     '    rls.enable_tenant_rls("waitlist_entry")\n'
     '    op.execute("ALTER TABLE platform.waitlist_entry NO FORCE ROW LEVEL SECURITY")\n',
     "tests"),
    # Um caso em `kyc_pendente` entra na fila por um `INSERT` directo (o SQL do
    # modulo filtra a fase, e por isso o que mata e o `INSERT` sem ele):
    # `test_o_trigger_recusa_uma_insercao_directa_de_caso_nao_aprovado`.
    ("lista de espera: o trigger aceita um caso nao aprovado", REV_LISTA_DE_ESPERA,
     "          IF NOT FOUND OR caso.fase NOT IN ('aprovado', 'aguarda_es') THEN\n",
     "          IF NOT FOUND THEN\n",
     "tests"),
    # Quem insere escolhe a chave FIFO e salta a fila (adversarial c):
    # `test_adversarial_c_a_chave_fifo_e_o_fase_at_do_caso_e_nao_a_de_quem_insere`.
    ("lista de espera: a chave FIFO e a de quem insere", REV_LISTA_DE_ESPERA,
     "          NEW.na_fila_desde := caso.fase_at;\n",
     "",
     "tests"),
    # Dois casos com o mesmo convite, e o primeiro a usa-lo leva a vaga do
    # outro: `test_o_convite_so_existe_em_convidado_e_e_unico`.
    ("lista de espera: o convite deixa de ser unico", REV_LISTA_DE_ESPERA,
     "          CONSTRAINT waitlist_entry_convite_uq UNIQUE (convite_hash),\n",
     "",
     "tests"),
    # Um `convidado` sem convite, que nenhum link alcanca e que ocupa a vaga
    # ate expirar: o mesmo ensaio, na segunda recusa.
    ("lista de espera: um convidado sem convite passa", REV_LISTA_DE_ESPERA,
     "            (estado = 'convidado') = (convite_hash IS NOT NULL)\n"
     "            AND (convite_hash IS NULL)",
     "            (convite_hash IS NULL)",
     "tests"),
    # A terceira expiracao devolve o caso a fila em vez de o abandonar:
    # `test_o_concluido_em_so_em_concluido_e_as_tentativas_ate_duas`.
    ("lista de espera: tres expiracoes", REV_LISTA_DE_ESPERA,
     "CHECK (tentativas BETWEEN 0 AND 2)",
     "CHECK (tentativas BETWEEN 0 AND 3)",
     "tests"),
    # O limite sobe acima de 10 com uma origem `nao_verificado` (E1 Q9):
    # `test_acima_de_10_o_limite_exige_confirmado_e_ha_uma_linha_so`.
    ("lista de espera: acima de 10 sem confirmacao", REV_LISTA_DE_ESPERA,
     "            CHECK (es_max_por_7d <= 10 OR origem = 'confirmado')\n",
     "            CHECK (true)\n",
     "tests"),
    # Uma segunda linha de limite, e a leitura escolhe uma ao acaso: o mesmo
    # ensaio, no `INSERT` com `unica = false`.
    ("lista de espera: o limite deixa de ter uma linha so", REV_LISTA_DE_ESPERA,
     "                         CONSTRAINT onboarding_capacity_unica_ck CHECK (unica),\n",
     "",
     "tests"),
    # O lote reescreve o facto da aprovacao:
    # `test_o_lote_nao_reescreve_a_chave_fifo_nem_apaga_nem_muda_o_limite`.
    ("lista de espera: o lote reescreve o aprovado_em", REV_LISTA_DE_ESPERA,
     '"GRANT SELECT, INSERT, UPDATE (estado, na_fila_desde, ',
     '"GRANT SELECT, INSERT, UPDATE (estado, aprovado_em, na_fila_desde, ',
     "tests"),
    # A mutacao «o lote apaga entradas» saiu com o KAM-233: a `0086` (Q3 = B)
    # da ao lote o `DELETE` da `waitlist_entry` para a purga do encerramento, e
    # um `DELETE` a mais nesta revisao deixou de mudar o que a base aceita.
    # A aplicacao le a fila, que atravessa tenants pela posicao:
    # `test_a_aplicacao_nao_le_nem_a_fila_nem_o_limite`.
    ("lista de espera: a aplicacao le a fila", REV_LISTA_DE_ESPERA,
     '    op.execute("GRANT SELECT ON platform.waitlist_entry TO kamba_audit")\n',
     '    op.execute("GRANT SELECT ON platform.waitlist_entry TO kamba_audit")\n'
     '    op.execute("GRANT SELECT ON platform.waitlist_entry TO kamba_app")\n',
     "tests"),
    # O adaptador deixa de trancar a fila: duas reservas para a ultima vaga
    # dao duas. `vinte reservas de casos novos com uma vaga dao uma…` (suite
    # `tests_lote`) tem de a matar — e a razao de esse ensaio existir, porque
    # o `TestConcorrencia` do `test_lista_espera_schema.py` nao corre o TS.
    ("lista de espera: o adaptador nao tranca a fila", CAPACIDADE_SQL,
     "      await c.query(SQL_TRANCAR);\n",
     "",
     "tests_lote"),
    # ------------------------------ KAM-451 (repetir uma encomenda ja criada)
    #
    # O recibo deixa de decidir e tudo se revalida primeiro, como antes: a reserva da
    # propria encomenda recusa a repeticao (`test_transitoria_a_ultima_unidade_…`).
    ("encomenda repetida: o recibo da encomenda criada deixa de decidir", "services/com/src/orders/create_order.ts",
     '    if (decidido.tipo === "repeticao") return decidido;\n    if (decidido.tipo !== "retomar")',
     '    if (decidido.tipo === "repeticao") continue;\n    if (decidido.tipo !== "retomar")',
     "tests_entrada"),
    # So a encomenda acabada decide: com a primeira volta a meio, a repeticao recusa-se
    # em vez de esperar (`test_timeout_a_primeira_ainda_corre_…`).
    ("encomenda repetida: a que esta a nascer nao se espera", "services/com/src/orders/create_order.ts",
     '    if (decidido.tipo !== "retomar") primeiro ??= decidido;\n',
     "",
     "tests_entrada"),
    # ------------------------------ KAM-452 (muitas confirmacoes ao mesmo tempo)
    #
    # O stock volta a ler-se por uma transaccao propria: uma criacao pede a segunda
    # ligacao com a primeira na mao (`test_caminho_feliz_com_uma_so_ligacao_livre`).
    ("encomendas em simultaneo: o stock le-se por outra ligacao",
     "services/com/src/adapters/registo_proprio/index.ts",
     "((linhas, e) => autoridadeDeStockDoModulo({ repo: e.repo })(linhas)),",
     "((linhas) => comRegisto(deps, ctx, (r) => autoridadeDeStockDoModulo({ repo: r.repo })(linhas))),",
     "tests_entrada"),
    # As esperas deixam de ter prazo (`test_timeout_o_conjunto_ocupado_…` e `test_timeout_a_tranca_que_nunca_…`).
    ("encomendas em simultaneo: a espera por uma ligacao nao acaba",
     "services/com/src/server.ts",
     '  ...LIMITES_DE_UM_PEDIDO,\n  application_name: "com",',
     '  application_name: "com",',
     "tests_entrada"),
    # --------------------------------- KAM-425 (as definicoes da loja em uso)
    #
    # A maquina deixa de ler o que a loja escolheu, e o painel passa a gravar
    # um valor que nenhum servico cumpre.
    ("definicoes em uso: a maquina ignora o silencio da loja", MO_TRANSICOES,
     "(estado.silencioDoDonoMs ?? SILENCIO_DO_DONO_MS)",
     "SILENCIO_DO_DONO_MS",
     "tests_modos"),
    # A unidade: o catalogo guarda minutos e a maquina compara milissegundos.
    ("definicoes em uso: os minutos da loja contam como segundos", "packages/core-ts/src/modos/ligacao.ts",
     "SILENCIO_DO_DONO.omissao) * 60_000",
     "SILENCIO_DO_DONO.omissao) * 1_000",
     "tests_modos"),
    # Quem gravou com uma versao velha passa por cima de quem gravou depois.
    ("definicoes em uso: a versao de quem altera deixa de contar", "services/com/src/definicoes/index.ts",
     "        if (antes.versao !== versao) return conflito(antes);\n",
     "        versao = antes.versao;\n",
     "tests_integracao"),
    # Um gravado que perdeu a corrida responde «gravado».
    ("definicoes em uso: a corrida perdida responde gravado", "services/com/src/definicoes/index.ts",
     "        return rows.length === 0 ? conflito(agora) : ok(agora);",
     "        return ok(agora);",
     "tests_integracao"),
    # ------------------------------ KAM-396 (zonas e taxa de entrega)
    #
    # Dois pedidos ao mesmo tempo veem nove activas e entram os dois:
    # `test_dois_pedidos_ao_mesmo_tempo_nao_passam_das_dez`.
    ("zonas de entrega: a contagem das dez perde a tranca", REV_ZONAS_DE_ENTREGA,
     "          PERFORM pg_advisory_xact_lock(hashtextextended('delivery_zones:' || NEW.tenant_id::text, 0));\n",
     "",
     "tests"),
    # Um telefone passa por nome de bairro e chega ao cliente numa lista:
    # `test_recusa_o_que_nao_e_nome_de_lugar`.
    ("zonas de entrega: um nome aceita um telefone", REV_ZONAS_DE_ENTREGA,
     '_NUNCA = "  | (,|$)|([0-9][^0-9,]*){6}"',
     '_NUNCA = "  | (,|$)"',
     "tests"),
    # A taxa deixa de caber no total: `test_a_encomenda_leva_a_zona_da_loja_e_a_taxa_no_total`.
    ("zonas de entrega: a taxa pode passar do total", REV_ZONAS_DE_ENTREGA,
     "CHECK (entrega_minor >= 0 AND entrega_minor <= total_minor)",
     "CHECK (entrega_minor >= 0)",
     "tests"),
    # A descida apaga a taxa de encomendas que a cobraram:
    # `test_com_encomendas_recusa_e_sem_elas_desce_e_volta`.
    ("zonas de entrega: a descida nao olha para as encomendas", REV_ZONAS_DE_ENTREGA,
     "    if linhas:\n",
     "    if False:\n",
     "tests"),
    # A taxa que mudou entre as duas transaccoes cobra-se sem o cliente a aceitar:
    # `test_concorrente_a_taxa_muda_entre_as_duas_transaccoes`.
    ("zonas de entrega: a escrita da encomenda nao rele a zona", "services/com/src/orders/create_order.ts",
     "  if (proposta.entrega !== null) {\n    const taxa",
     "  if (proposta.entrega !== null && Date.now() < 0) {\n    const taxa",
     "tests_entrada"),
    # Uma tranca na tabela das zonas segura a encomenda ate ao tecto da base:
    # `test_timeout_a_leitura_das_zonas_presa_nao_confirma`.
    ("zonas de entrega: a leitura perde o prazo", "services/com/src/entregas/taxa.ts",
     "export const PRAZO_DAS_ZONAS_MS = 1_000;",
     "export const PRAZO_DAS_ZONAS_MS = 0;",
     "tests_entrada"),
    # ------------------------------ KAM-397 (pontos de levantamento)
    #
    # Dois pedidos ao mesmo tempo veem nove activos e entram os dois:
    # `test_dois_pedidos_ao_mesmo_tempo_nao_passam_dos_dez`.
    ("pontos de levantamento: a contagem dos dez perde a tranca", REV_PONTOS_DE_LEVANTAMENTO,
     "          PERFORM pg_advisory_xact_lock(hashtextextended('pickup_points:' || NEW.tenant_id::text, 0));\n",
     "",
     "tests"),
    # Um telefone passa no endereco, que chega ao cliente tal e qual.
    ("pontos de levantamento: o endereco aceita um telefone", REV_PONTOS_DE_LEVANTAMENTO,
     '    "  | $|([0-9][^0-9]*){9}|//|[[:alnum:]][.][a-z]"',
     '    "  | $|//|[[:alnum:]][.][a-z]"',
     "tests"),
    # A encomenda aponta um ponto e diz que e para entregar.
    ("pontos de levantamento: uma entrega leva ponto", REV_PONTOS_DE_LEVANTAMENTO,
     "ELSE entrega_modo = 'levantamento' AND levantamento_ponto_nome IS NOT NULL",
     "ELSE levantamento_ponto_nome IS NOT NULL",
     "tests"),
    # A descida apaga onde o cliente levanta encomendas que existem.
    ("pontos de levantamento: a descida nao olha para as encomendas", REV_PONTOS_DE_LEVANTAMENTO,
     "    if linhas:\n",
     "    if False:\n",
     "tests"),
    # O ponto desligado a meio fica na encomenda: `test_concorrente_o_ponto_desligado_a_meio_nao_cria`.
    ("pontos de levantamento: a escrita da encomenda aceita o ponto sem o reler", "services/com/src/orders/create_order.ts",
     "    if (semPonto(ponto)) return await desistir(e, chaveActual, recusaDoLevantamento(ponto), porPagar);\n"
     "    levantamento = ponto;",
     "    if (!semPonto(ponto)) levantamento = ponto;",
     "tests_entrada"),
    # ------------------------------ KAM-391 (stock por ponto)
    #
    # A tabela dos niveis trava a sobrevenda na mesma: o que se perde e a recusa quando o ponto nao tem linha.
    ("stock por ponto: um artigo sem linha no ponto reserva-se", REV_PONTOS_DE_STOCK,
     "          IF NOT FOUND THEN\n            RAISE EXCEPTION 'stock_reservations: o ponto nao tem",
     "          IF false THEN\n            RAISE EXCEPTION 'stock_reservations: o ponto nao tem",
     "tests_encomendas"),
    # Uma imagem do COM anterior reserva sem dizer o ponto, e ninguem da por isso.
    ("stock por ponto: o total pode nao ser a soma", REV_PONTOS_DE_STOCK,
     "             WHERE s.pontos > 0\n",
     "             WHERE false\n",
     "tests_encomendas"),
    ("stock por ponto: reparte-se com um so ponto", REV_PONTOS_DE_STOCK,
     "WHERE p.tenant_id = v_tenant AND p.activo) < 2\n             OR",
     "WHERE p.tenant_id = v_tenant AND p.activo) < 1\n             OR",
     "tests_encomendas"),
    ("stock por ponto: reparte-se por um ponto desligado", REV_PONTOS_DE_STOCK,
     "WHERE p.tenant_id = v_tenant AND p.activo AND p.id = ANY (p_pontos)",
     "WHERE p.tenant_id = v_tenant AND p.id = ANY (p_pontos)",
     "tests_encomendas"),
    # A reparticao fica a espera da libertacao, e a libertacao dela.
    ("stock por ponto: a reparticao espera pela reserva", REV_PONTOS_DE_STOCK,
     "AND r.estado = 'ativa' FOR UPDATE NOWAIT;",
     "AND r.estado = 'ativa' FOR UPDATE;",
     "tests_encomendas"),
    ("stock por ponto: a encomenda de uma loja ganha outro ponto", REV_PONTOS_DE_STOCK,
     "(v_reserva.so_deste IS NULL OR m.ponto_id = v_reserva.so_deste)",
     "true",
     "tests_encomendas"),
    ("stock por ponto: desliga-se um ponto com stock", REV_PONTOS_DE_STOCK,
     "AND n.ponto_id = NEW.id AND n.quantidade > 0",
     "AND n.ponto_id = NEW.id AND false",
     "tests_encomendas"),
    ("stock por ponto: onze activos", REV_PONTOS_DE_STOCK,
     "          ) >= 10 THEN",
     "          ) >= 11 THEN",
     "tests_encomendas"),
    ("stock por ponto: declara-se outro total num artigo repartido", REV_PONTOS_DE_STOCK,
     "            ELSIF p_quantidade IS DISTINCT FROM (",
     "            ELSIF false AND p_quantidade IS DISTINCT FROM (",
     "tests_encomendas"),
    ("stock por ponto: a descida perde a segunda parte da linha", REV_PONTOS_DE_STOCK,
     "sum(qty) AS qty\n            FROM {RESERVAS}",
     "min(qty) AS qty\n            FROM {RESERVAS}",
     "tests_encomendas"),
    # Quem levanta numa loja recebia uma unidade que esta noutra.
    ("stock por ponto: a reserva sai de um ponto qualquer", "services/com/src/reservations/reserve.ts",
     'ponto["serve"] === true ? ',
     'ponto["serve"] !== null ? ',
     "tests_entrada"),
    ("stock por ponto: uma linha so sai de um ponto", "services/com/src/reservations/reserve.ts",
     "    if (falta === 0) return partes;\n",
     "    return falta === 0 ? partes : null;\n",
     "tests_entrada"),
    ("stock por ponto: propoe-se uma loja sem o artigo", "services/com/src/levantamento/escolha.ts",
     'linha["tem_tudo"] !== false',
     'linha["tem_tudo"] !== null',
     "tests_entrada"),
    # O dono conta por cima de uma venda que nao viu.
    ("stock por ponto: grava-se sobre uma leitura velha", STOCK_POR_PONTO,
     "  if (antes.versao !== pedido.versao) return conflito(",
     "  if (antes.versao === null) return conflito(",
     "tests_entrada"),
    ("stock por ponto: desligar o penultimo deixa o artigo repartido", STOCK_POR_PONTO,
     "agora.filter((p) => p.activo).length < 2",
     "agora.filter((p) => p.activo).length < 0",
     "tests_entrada"),
    ("stock por ponto: o assistente reparte", STOCK_POR_PONTO,
     'if (validado.actor.kind !== "dono" || !reparticaoValida(pedido))',
     "if (!reparticaoValida(pedido))",
     "tests_entrada"),
    # Sem nenhuma loja com tudo, mandava escolher «outro na lista», e nao ha lista.
    ("stock por ponto: o aviso manda escolher numa lista vazia",
     "services/agr/src/kamba_agr/verticais/vendedor/resposta.py",
     "    if aviso == PONTO_SEM_STOCK and not pontos:\n",
     "    if False:\n",
     "agr_unit"),
    # Os achados da revisao adversarial do KAM-391.
    ("stock por ponto: o tardio so volta a reservar uma parte", "services/com/src/orders/late_payment.ts",
     "pedida?.sku === libertada.sku ? Number(pedida.qty) : libertada.qty;",
     "1;",
     "tests_entrada"),
    ("stock por ponto: o tardio nao larga a parte ainda activa", "services/com/src/orders/late_payment.ts",
     "  if (linhas.some((linha) => linha.emParte)) {",
     "  if (linhas.length === 0) {",
     "tests_entrada"),
    ("stock por ponto: libertar tranca as ofertas pela ordem da tabela", "services/com/src/reservations/consultas.ts",
     'IN (SELECT sku FROM activas)\n   ORDER BY sku COLLATE "C" FOR UPDATE\n',
     'IN (SELECT sku FROM activas)\n   ORDER BY sku FOR UPDATE\n',
     "tests_encomendas"),
    # KAM-501: a ordem das trancas. Com a da lingua da base, duas vias dos mesmos artigos matam-se.
    ("ordem das trancas: o consumo segue a da lingua da base", REV_ORDEM_DAS_TRANCAS,
     """DEPOIS = 'ORDER BY o.sku COLLATE "C"\\n'""",
     """DEPOIS = 'ORDER BY o.sku COLLATE "en_US"\\n'""",
     "tests_encomendas"),
    ("ordem das trancas: a reserva segue a do carrinho", "services/com/src/reservations/reserve.ts",
     "of pelaOrdemDasTrancas(pedido.linhas)) {",
     "of pedido.linhas) {",
     "tests_entrada"),
    ("ordem das trancas: a reserva compara o texto e nao os bytes", "services/com/src/reservations/reserve.ts",
     "Buffer.compare(Buffer.from(a.sku), Buffer.from(b.sku)) ||",
     "(a.sku < b.sku ? -1 : a.sku > b.sku ? 1 : 0) ||",
     "tests_entrada"),
    ("ordem das trancas: o tardio prende os artigos antes da encomenda", "services/com/src/orders/late_payment.ts",
     "  await e.repo.noTenant(SQL_TRANCAR_ENCOMENDA, [orderId]);\n",
     "",
     "tests_entrada"),
    ("ordem das trancas: a do tardio e a da lingua da base", "services/com/src/reservations/consultas.ts",
     'AND order_id = $2)\n   ORDER BY sku COLLATE "C" FOR UPDATE\n',
     'AND order_id = $2)\n   ORDER BY sku FOR UPDATE\n',
     "tests_encomendas"),
    ("ordem das trancas: juntar todos segue a da lingua da base", "services/com/src/stock/pontos.ts",
     'GROUP BY sku ORDER BY sku COLLATE "C") s',
     "GROUP BY sku ORDER BY sku) s",
     "tests_encomendas"),
    ("stock por ponto: sem ponto com tudo a loja so entrega", "services/com/src/adapters/registo_proprio/index.ts",
     "opcoesDeEntrega(lidas, pontos?.length !== 0, porEscolher)",
     'opcoesDeEntrega(lidas, pontos?.some((p) => p["tem_tudo"] !== false) !== false, porEscolher)',
     "tests_entrada"),
    ("stock por ponto: reparte-se com o reservado errado", REV_PONTOS_DE_STOCK,
     "IS DISTINCT FROM (SELECT o.stock_reservada FROM platform.offer_terms o",
     "IS NULL AND 0 <> (SELECT o.stock_reservada FROM platform.offer_terms o",
     "tests_encomendas"),
    ("stock por ponto: a recusa da reserva desmente a dos pontos",
     "services/agr/src/kamba_agr/verticais/vendedor/confirmacao.py",
     "            if sem_ponto or (delta",
     "            if (delta",
     "agr_unit"),
    # ------------------------------ KAM-474 (dias marcados num ponto)
    #
    # Dois periodos com o mesmo dia: a previsao e a conversa podem ler cada uma o seu.
    ("dias marcados: dois periodos partilham um dia", REV_DIAS_MARCADOS,
     "IF ate < de OR ate - de >= 60 OR de <= anterior THEN",
     "IF ate < de OR ate - de >= 60 THEN",
     "tests"),
    # Marcar e desmarcar deixa de se distinguir na auditoria.
    ("dias marcados: o resumo da auditoria nao os leva", REV_DIAS_MARCADOS,
     """    _auditar(", array_to_string(NEW.dias_marcados, ';')")""",
     """    _auditar("")""",
     "tests"),
    # A promessa do dia de Natal: `test_um_dia_fechado_muda_a_previsao_e_desmarcado_volta`.
    ("dias marcados: a previsao ignora-os", "services/com/src/levantamento/horario.ts",
     "  const marcados = diasMarcados.map(lerPeriodo);",
     "  const marcados = diasMarcados.map(lerPeriodo).slice(0, 0);",
     "tests_entrada"),
    # `test_hoje_e_o_dia_marcado_e_nao_o_da_semana`.
    ("dias marcados: o `hoje` ignora-os", "services/agr/src/kamba_agr/tls/levantamento.py",
     '    dia = next(marcado, ponto["horario"][hoje.weekday()])\n',
     '    dia = ponto["horario"][hoje.weekday()]\n',
     "agr_unit"),
    # Marca-se nos pontos que se acham, e o dono julga que ficou em todos.
    ("dias marcados: um ponto que falta nao trava os outros", "services/com/src/levantamento/pontos.ts",
     '  if (lidos.length !== ids.length) return erro("NOT_FOUND");\n',
     "",
     "tests_entrada"),
    # ------------------------------ KAM-404 (devolucoes e extracto do banco)
    #
    # Um caso com duas decisoes finais e dinheiro devolvido duas vezes:
    # `test_concorrente_duas_decisoes_dao_uma`.
    ("devolucoes: um caso aceita duas decisoes finais", REV_DEVOLUCOES,
     'f"CREATE UNIQUE INDEX refund_decisions_final_uq ON {DECISOES} (tenant_id, refund_case_id) "',
     'f"CREATE UNIQUE INDEX refund_decisions_final_uq ON {DECISOES} (tenant_id, refund_case_id, desfecho) "',
     "tests"),
    # A porta fecha o que o dono nao decidiu: um evento forjado bastava.
    ("devolucoes: a porta fecha com uma tentativa que falhou", REV_DEVOLUCOES,
     "             AND d.desfecho <> 'falhou';\n",
     "             ;\n",
     "tests"),
    # Duas transferencias pagam a mesma encomenda, e a repetida nunca aparece ao dono.
    ("devolucoes: duas entradas pagam a mesma encomenda", REV_DEVOLUCOES,
     'f"CREATE UNIQUE INDEX bank_entries_pagamento_uq ON {ENTRADAS} (tenant_id, order_id) "',
     'f"CREATE INDEX bank_entries_pagamento_uq ON {ENTRADAS} (tenant_id, order_id) "',
     "tests"),
    # Uma associacao troca-se por outra num passo, e a primeira nao se ve.
    ("devolucoes: a entrada muda de encomenda sem se desfazer", REV_DEVOLUCOES,
     "          IF (OLD.estado = 'por_associar') = (NEW.estado = 'por_associar') THEN\n",
     "          IF false THEN\n",
     "tests"),
    # A descida apaga o registo de dinheiro devolvido.
    ("devolucoes: a descida nao olha para as linhas", REV_DEVOLUCOES,
     "        if linhas:\n",
     "        if False:\n",
     "tests"),
    # O extracto passa a confirmar pagamentos: `test_o_extracto_nunca_paga_uma_encomenda`.
    ("devolucoes: o extracto associa-se a uma encomenda por pagar", "services/com/src/devolucoes/entradas.ts",
     '    if (!paga) return "encomenda_por_pagar";\n',
     "",
     "tests_entrada"),
    # O mesmo dinheiro abre dois casos: `test_o_excedente_confirmado_a_mao_e_o_do_extracto_sao_o_mesmo_caso`.
    ("devolucoes: o excedente nao se junta ao caso que ja o conta", "services/com/src/devolucoes/entradas.ts",
     "  if (existente !== undefined && (existente[\"decidido\"] !== true || mesmoDinheiro === true)) {\n",
     "  if (Date.now() < 0) {\n",
     "tests_entrada"),
    # A transferencia que pagou a encomenda e mais cinco Kz vai toda a devolucao:
    # `test_a_transferencia_maior_paga_a_encomenda_e_so_a_diferenca_se_devolve`.
    ("devolucoes: a transferencia maior devolve-se inteira", "services/com/src/devolucoes/entradas.ts",
     '"pagamento_duplicado", aMais, entrada.currency',
     '"pagamento_duplicado", entrada.valorMinor, entrada.currency',
     "tests_entrada"),
    # O mesmo dinheiro devolve-se outra vez sem perguntar:
    # `test_o_mesmo_valor_ja_devolvido_pergunta_antes_de_abrir_outro_caso`.
    ("devolucoes: um caso ja decidido nao se pergunta", "services/com/src/devolucoes/entradas.ts",
     '  if (existente !== undefined && mesmoDinheiro === null) return "caso_ja_decidido";\n',
     "",
     "tests_entrada"),
    # Dois casos para o mesmo dinheiro, com o consumidor do PAY atrasado:
    # `test_com_o_pedido_a_caminho_a_entrada_espera_em_vez_de_pedir_outro`.
    ("devolucoes: o pedido a caminho nao se ve", "services/com/src/devolucoes/entradas.ts",
     '  if (porAbrir.rows.length > 0) return "caso_por_abrir";\n',
     "",
     "tests_entrada"),
    # A decisao fica e a encomenda nao muda:
    # `test_feliz_devolver_o_pagamento_da_encomenda_deixa_a_reembolsada`.
    ("devolucoes: devolver o pagamento nao muda a encomenda", "services/com/src/devolucoes/casos.ts",
     "    if (!MOTIVOS_SEM_TRANSICAO.includes(antes.motivo)) {\n",
     "    if (Date.now() < 0) {\n",
     "tests_entrada"),
    # ------------------------------ KAM-438 (fila de lembretes)
    #
    # Dois lembretes para a mesma marcacao: `test_um_lembrete_por_referencia_e_por_tipo`.
    ("lembretes: a mesma referencia leva dois", REV_FILA_DE_LEMBRETES,
     "UNIQUE (tenant_id, tipo, referencia_id),",
     "UNIQUE (tenant_id, tipo, referencia_id, reminder_id),",
     "tests"),
    # O lote passa a ler o que nao e dele: `test_o_lote_le_os_vencidos_e_nao_le_o_resto`. O contacto le-o desde a 0203.
    ("lembretes: o lote le a chave", REV_FILA_DE_LEMBRETES,
     'SELECT_DO_LOTE = ("reminder_id", ',
     'SELECT_DO_LOTE = ("reminder_id", "chave", ',
     "tests"),
    # O consumidor esteve parado e o lembrete sai depois da hora:
    # o caso da validade em `packages/core-ts/tests_bd/resposta.bd.test.ts`.
    ("lembretes: o consumidor nao olha para a validade", "packages/core-ts/src/resposta/efeito.ts",
     "    if (resposta.validadeAte !== null && ",
     "    if (Date.now() < 0 && resposta.validadeAte !== null && ",
     "tests_outbound"),
    # `test_concorrente_o_cancelamento_a_meio_ganha_e_nao_ha_impasse`.
    ("lembretes: a volta nao tranca a marcacao", f"{LEMBRETES}/consultas.ts",
     "   WHERE tenant_id = $1::uuid AND booking_id = $2::uuid\n     FOR SHARE\n",
     "   WHERE tenant_id = $1::uuid AND booking_id = $2::uuid\n",
     "tests_servicos"),
    # `test_cancelar_nao_espera_por_uma_resposta_que_o_consumidor_segura`.
    ("lembretes: cancelar espera pelo envio", f"{LEMBRETES}/consultas.ts",
     "FOR UPDATE OF r SKIP LOCKED)",
     "FOR UPDATE OF r)",
     "tests_servicos"),
    # `test_parar_pausa_e_pessoa_nao_deixam_sair_e_o_motivo_fica`.
    ("lembretes: sai com a conversa pausada ou com uma pessoa", f"{LEMBRETES}/saida.ts",
     'if (conversa["mode"] !== "bot") {',
     'if (conversa["mode"] === "nunca") {',
     "tests_servicos"),
    # `test_depois_da_hora_da_marcacao_nunca_sai`.
    ("lembretes: a volta nao olha para a validade", f"{LEMBRETES}/volta.ts",
     "lembrete.validadeAte.getTime() <= agora.getTime()\n",
     "lembrete.validadeAte.getTime() <= 0\n",
     "tests_servicos"),
    # `test_nao_promete_o_que_nao_sabe_enviar`.
    ("lembretes: promete sem template aprovado", f"{LEMBRETES}/consultas.ts",
     "AND m.status = 'approved' AND m.bloqueado_em",
     "AND m.bloqueado_em",
     "tests_servicos"),
    # ------------------------------ KAM-400 (meio de pagamento)
    #
    # O numerario na entrega numa encomenda para levantar.
    ("meio de pagamento: o da entrega serve para levantar", REV_MEIO_DE_PAGAMENTO,
     "CHECK (meio_pagamento IS DISTINCT FROM 'numerario_entrega' OR entrega_modo = 'entrega')",
     "CHECK (true)",
     "tests"),
    # Quem cobra muda a escolha do cliente.
    ("meio de pagamento: o PAY escreve a escolha", REV_MEIO_DE_PAGAMENTO,
     'op.execute(f"GRANT SELECT (meio_pagamento) ON {ENCOMENDAS} TO kamba_pay_encomendas")',
     'op.execute(f"GRANT SELECT (meio_pagamento), UPDATE (meio_pagamento) ON {ENCOMENDAS} TO kamba_pay_encomendas")',
     "tests"),
    # A loja nao o ligou e o cliente ve-o: `test_a_loja_declara_e_a_encomenda_guarda_o_escolhido`.
    ("meio de pagamento: a definicao da loja nao conta", "services/com/src/meios/index.ts",
     "return candidatos.filter((_, i) => lidas[i]?.valor === true);",
     "return candidatos.filter((_, i) => lidas[i] !== undefined);",
     "tests_entrada"),
    # O meio da encomenda de outro cliente: `test_mudar_depois_de_criada_emite_um_evento_por_mudanca`.
    ("meio de pagamento: qualquer contacto muda o de outro", "services/com/src/meios/mudanca.ts",
     "WHERE o.tenant_id = $1 AND o.id = $2 AND ${contactoVigente(\"o\")} = $3::uuid AND o.deleted_at IS NULL",
     "WHERE o.tenant_id = $1 AND o.id = $2 AND $3::uuid IS NOT NULL AND o.deleted_at IS NULL",
     "tests_entrada"),
    # Com mais de um, o «Confirmar» encomenda sem perguntar.
    ("meio de pagamento: confirmar nao pergunta por qual", "services/agr/src/kamba_agr/verticais/vendedor/confirmacao.py",
     "if do_meio is None and len(meios or ()) > 1:",
     "if False:",
     AGR_UNIT),
    # Uma loja sem meio nenhum regista na mesma.
    ("meio de pagamento: sem meio nenhum confirma-se", "services/agr/src/kamba_agr/verticais/vendedor/confirmacao.py",
     "and esta_valido and not sem_ponto and meios != ():",
     "and esta_valido and not sem_ponto:",
     AGR_UNIT),
    # O segundo toque na mesma pergunta encomenda outra vez, em vez de mudar.
    ("meio de pagamento: outro toque ja nao muda a encomenda", "services/agr/src/kamba_agr/verticais/vendedor/meios.py",
     'return carrinho.get("encomenda_id") or None',
     "return None",
     AGR_UNIT),
    # ------------------------------ KAM-403 (pagamentos incompletos)
    #
    # M-1: quem comprou confirma o proprio pagamento.
    ("incompletos: quem comprou confirma", REV_INCOMPLETOS,
     "IF p_actor_contact_id = v_cliente OR EXISTS (",
     "IF p_actor_contact_id IS NULL OR EXISTS (",
     "tests_pagamentos"),
    # Um valor a menos dito uma vez ja conta como uma parte.
    ("incompletos: a primeira vez ja e uma parte", REV_INCOMPLETOS,
     "ELSIF NOT v_bate AND v_outra_vez AND NOT v_tardia AND v_primeira.id IS NULL",
     "ELSIF NOT v_bate AND NOT v_tardia AND v_primeira.id IS NULL",
     "tests_pagamentos"),
    # O dono insiste no valor da parte, e metade paga a outra metade.
    ("incompletos: metade dita tres vezes paga", REV_INCOMPLETOS,
     "ELSIF v_mesma_parte AND NOT v_outra_vez THEN",
     "ELSIF v_mesma_parte AND false THEN",
     "tests_pagamentos"),
    # O dono escreve um zero a mais, duas vezes.
    ("incompletos: acima do dobro le-se como um engano", REV_INCOMPLETOS,
     "AND v_recebido + p_valor_declarado_minor > 2 * v_charge.amount_minor\n",
     "AND v_recebido + p_valor_declarado_minor > 200 * v_charge.amount_minor\n",
     "tests_pagamentos"),
    # M-5: acima do limiar, um so conclui.
    ("incompletos: um so conclui acima do limiar", REV_INCOMPLETOS,
     "AND (v_tecto IS NULL OR v_charge.amount_minor > v_tecto) THEN",
     "AND v_tecto IS NULL THEN",
     "tests_pagamentos"),
    # Quem corrige a primeira aprovacao passa a contar como a segunda pessoa.
    ("incompletos: a mesma pessoa e as duas", REV_INCOMPLETOS,
     "ELSIF v_primeira.actor_contact_id = p_actor_contact_id THEN",
     "ELSIF v_primeira.actor_contact_id IS NULL AND v_primeira.id IS NOT NULL THEN",
     "tests_pagamentos"),
    # O que sobra fica com a loja, sem caso de devolucao.
    ("incompletos: a sobra nao se devolve", REV_INCOMPLETOS,
     "IF p_valor_declarado_minor > v_falta THEN",
     "IF p_valor_declarado_minor > 2 * v_charge.amount_minor THEN",
     "tests_pagamentos"),
    # Uma expirada ha meses, com o stock ja vendido, ainda se paga.
    ("incompletos: a tardia nao tem prazo", REV_INCOMPLETOS,
     "v_charge.valid_until < now() - interval '7 days'",
     "v_charge.valid_until < now() - interval '700 days'",
     "tests_pagamentos"),
    # O PAY anula, para mudar de meio, uma cobranca de que a loja ja recebeu uma parte.
    ("incompletos: o pay nao sabe que ha dinheiro", REV_INCOMPLETOS,
     "WHERE m.charge_id = p_charge_id AND m.decisao = 'parcial')\n        $func$",
     "WHERE m.charge_id = p_charge_id AND m.decisao = 'retem')\n        $func$",
     "tests_pagamentos"),
    # O «nº» opcional engolia um numero de pedido que comeca por N: 1 em cada 32.
    ("incompletos: um pedido que comeca por N nao se percebe", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "(?:n(?![0-9A-HJKMNP-TV-Z]{7} )",
     "(?:n",
     AGR_UNIT),
    # Um botao antigo de um pedido expirado da as instrucoes de pagamento.
    ("incompletos: tentar depois do prazo", AGR_POR_CONCLUIR,
     "return self.situacao in A_TENTAR and _instante(self.tentar_ate) > agora",
     "return self.situacao in A_TENTAR",
     AGR_UNIT),
    # O aviso atrasado diz que a loja nao recebeu a quem ja voltou a dizer que pagou.
    ("incompletos: o aviso que ja nao e verdade sai", "services/agr/src/kamba_agr/eventos/handlers.py",
     '        or pagamento.situacao != envelope.payload.get("desfecho")\n',
     "",
     AGR_UNIT),
    # KAM-475: o «em preparacao» cala quanto falta pagar.
    ("incompletos: o em preparacao cala o que falta", "services/agr/src/kamba_agr/eventos/guardados.py",
     'return "por_concluir" if tipo in handlers.TIPOS_POR_CONCLUIR else "pedido"',
     'return "pedido"',
     AGR_UNIT),
    # ------------------------------ KAM-407 (comprovativo da venda)
    #
    # Uma encomenda por pagar deixa de se ler, e a referencia nunca chega ao cliente.
    ("comprovativo: uma encomenda por pagar deixa de existir", COM_REFERENCIA,
     "    LEFT JOIN LATERAL (\n      SELECT GREATEST(p.amount_minor, (\n",
     "    JOIN LATERAL (\n      SELECT GREATEST(p.amount_minor, (\n",
     "tests_encomendas"),
    # Prova a compra com uma tentativa que falhou.
    ("comprovativo: a cobranca que falhou conta como paga", COM_REFERENCIA,
     "p.estado = 'paga'\n       ORDER BY p.tentativa DESC",
     "p.estado = 'falhada'\n       ORDER BY p.tentativa DESC",
     "tests_encomendas"),
    # KAM-403: a loja recebeu mais do que o total, e o cliente lia so o total.
    ("comprovativo: a parte recebida antes nao conta", COM_REFERENCIA,
     "m.decisao IN ('parcial', 'confirma')", "m.decisao IN ('confirma')", "tests_pagamentos"),
    # Quem pede um colega e fala no recibo fica sem o colega.
    ("comprovativo: passa a frente de um colega e de uma compra", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "deps.comprovativo and intencao in DEIXAM_O_COMPROVATIVO and", "deps.comprovativo and", AGR_UNIT),
    # KAM-563. Com o modelo em baixo, o `test_regras_sem_modelo.py` compara cada regra com o modo normal.
    ("modo reduzido: o comprovativo le-se como pesquisa", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "if _quer_o_comprovativo(deps, texto, das_regras) or _e_de_um_pedido(", "if _e_de_um_pedido(", AGR_UNIT),
    ("modo reduzido: o numero do pedido numa frase da o menu", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "das_regras) or _e_de_um_pedido(", "das_regras) or (lambda *_: False)(", AGR_UNIT),
    ("modo reduzido: o sim ao colega nao chama ninguem", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "                if aceitou_o_colega(estado, texto):\n                    return", "                if False:\n                    return", AGR_UNIT),
    ("modo reduzido: a resposta escrita a retoma perde-se", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "if deps.menu_de_entrada and not botao:", 'if deps.menu_de_entrada and not botao and not estado.get("degradado"):', AGR_UNIT),
    ("pagamento manual: negar o pedido declara-o", "services/agr/src/kamba_agr/verticais/vendedor/pagamento.py",
     "    if _nao_diz_que_foi_esse(texto):", "    if False:", AGR_UNIT),
    ("numero do pedido: a capacidade de uma bateria", "services/agr/src/kamba_agr/verticais/vendedor/apoio.py", "AKZ|MAH)$", "AKZ)$", AGR_UNIT),
    ("modo reduzido: o aceito de uma proposta valida perde-se", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     'aceito is not None and aceito["intent"] == "humano"', 'aceito is None and aceito["intent"] == "humano"', AGR_UNIT),
    # KAM-583. O `test_assuntos_do_pedido.py` corre cada frase nos dois modos.
    ("assuntos: a despedida volta a oferecer o colega", "services/agr/src/kamba_agr/verticais/vendedor/envio.py",
     "fora = _do_assunto(deps, estado) or fora", "pass", AGR_UNIT),
    ("assuntos: «quero devolver» volta ao catalogo", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "        do_assunto = _pelo_assunto(estado, texto, aberta)\n        if do_assunto is not None:",
     "        do_assunto = None\n        if do_assunto is not None:", AGR_UNIT),
    ("assuntos: em modo reduzido voltam ao menu", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "                do_assunto = _pelo_assunto(estado, texto, aberta)\n", "                do_assunto = None\n", AGR_UNIT),
    ("assuntos: a resposta do modelo perde-se", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "if escolhida in DO_MODELO:", "if False:", AGR_UNIT),
    ("assuntos: a taxa de entrega que nao se leu diz que so se levanta", "services/agr/src/kamba_agr/verticais/vendedor/pesquisa.py",
     'return {"draft": {"dados": {"taxas": "por_ler"}}}', "pass", AGR_UNIT),
    ("morada: «quero mudar a morada» fica como referencia", "services/agr/src/kamba_agr/verticais/vendedor/leitura_da_entrega.py",
     "if _MUDA_A_MORADA.match(dito):", "if False:", AGR_UNIT),
    # KAM-587. O que uma frase vaga, ou uma leitura do modelo, pode mudar.
    ("estado da conversa: um carrinho vencido continua a espera de confirmacao", "services/agr/src/kamba_agr/verticais/vendedor/entrada.py",
     "elif deps.estado_da_conversa and _espera_por_um_carrinho_vencido(deps, estado):", "elif False:", AGR_UNIT),
    # KAM-586.
    ("cancelar: um pedido por aceitar volta a falar de artigos guardados", "services/agr/src/kamba_agr/verticais/vendedor/cancelar_encomenda.py",
     'if chave == "confirmar" and encomenda.get("por_aceitar"):', "if False:", AGR_UNIT),
    ("comandos: «voltar» guarda-se como a morada", "services/agr/src/kamba_agr/verticais/vendedor/leitura_da_entrega.py",
     "    if quer_voltar(texto):\n        return Dito(ESPERA)\n", "", AGR_UNIT),
    ("comandos: «menu» guarda-se como a morada", "services/agr/src/kamba_agr/verticais/vendedor/leitura_da_entrega.py",
     "    if pede_o_menu(texto):\n        return Dito(FORA)\n", "", AGR_UNIT),
    ("comandos: «menu» guarda-se como o nome", "services/agr/src/kamba_agr/verticais/vendedor/identificacao.py",
     "    if pede_o_menu(texto):\n", "    if False:\n", AGR_UNIT),
    ("estado da conversa: uma frase vaga volta a esvaziar o carrinho", "services/agr/src/kamba_agr/verticais/vendedor/passos.py",
     "LARGAR: {TOQUE: _TODAS, CLARA: _TODAS, VAGA: frozenset((SEM_CARRINHO, POR_PAGAR)), MODELO: _NENHUMA}",
     "LARGAR: {TOQUE: _TODAS, CLARA: _TODAS, VAGA: _TODAS, MODELO: _NENHUMA}", AGR_UNIT),
    ("estado da conversa: o modelo passa a conversa sozinho", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     'if lida == "humano" and not permitido(PASSAR, MODELO, fase):', "if False:", AGR_UNIT),
    ("estado da conversa: o modelo junta a um carrinho aberto", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     'if lida == "comprar" and not permitido(JUNTAR, MODELO, fase):', "if False:", AGR_UNIT),
    ("estado da conversa: num lote, uma frase vaga larga tudo", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "            and _larga_num_lote(estado, delta)\n", "", AGR_UNIT),
    ("estado da conversa: «sim» nao esvazia", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "da_pergunta = respondeu_a_esvaziar(aberta, texto_do_turno)", "da_pergunta = None", AGR_UNIT),
    ("estado da conversa: o modelo deixa de ver o ponto", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     "*((_ponto(estado, aberta),) if deps.estado_da_conversa else ()),", "", AGR_UNIT),
    ("estado da conversa: o pedido visto nunca passa de prazo", "services/agr/src/kamba_agr/verticais/vendedor/pedido_visto.py",
     "or not 0 <= deps.relogio() - float(visto.get(\"em\") or 0) <= PRAZO_DO_PEDIDO_S", "", AGR_UNIT),
    ("morada: «é Rua 9» junta-se a Rua 5", "services/agr/src/kamba_agr/verticais/vendedor/entrega.py",
     'escolha = {**escolha, "morada_id": None}', "pass", AGR_UNIT),
    # KAM-584. O aviso do prazo de um pedido manda escrever «já paguei», e declarava-se o outro.
    ("ja paguei: com um fechado por prazo ao lado, declara o outro", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "    if com_prazo and not pedido and cobranca is None:", "    if False:", AGR_UNIT),
    ("ja paguei: o fechado nao vem na lista", "services/agr/src/kamba_agr/verticais/vendedor/pagamento.py",
     "fechados = [_fechado(f) for f in fora_do_prazo]", "fechados = []", AGR_UNIT),
    ("ja paguei: a resposta nao diz de que pedido e", "services/agr/src/kamba_agr/verticais/vendedor/resposta.py",
     "if aviso == PAGAMENTO_DECLARADO and any(", "if False and any(", AGR_UNIT),
    ("ja paguei: um pedido fechado antes de nascer o outro tambem conta", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "AND n.criado_at < c.valid_until)", "AND n.criado_at IS NOT NULL)", "tests_agr"),
    ("comprovativo: com um fechado por prazo ao lado, junta-se ao outro", "services/agr/src/kamba_agr/verticais/vendedor/comprovativo_do_cliente.py",
     "        if not self.com_prazo:\n            return []\n", "        return []\n", "tests_agr"),
    # KAM-475: guardado, o «pronto para levantar» calava o aviso que levava o comprovativo.
    ("comprovativo: o aviso seguinte cala-o", "services/agr/src/kamba_agr/eventos/guardados.py",
     '        return ASSUNTO_DO_COMPROVATIVO\n', '        return "pedido"\n', AGR_UNIT),
    ("comprovativo: em disputa entretanto, perde-se", "services/agr/src/kamba_agr/eventos/guardados.py",
     "a valer.\n        estados = None\n", "a valer.\n        pass\n", AGR_UNIT),
    ("avisos guardados: pago e entregue entretanto, cala-se", "services/agr/src/kamba_agr/eventos/handlers.py",
     '"entrega_falhada", "entregue"),\n    "order.expired"', '"entrega_falhada"),\n    "order.expired"', AGR_UNIT),
    ("comprovativo: contas que nao batem saem na mesma", COMPROVATIVO_NO_AGR,
     "    if soma != total:\n", "    if soma > 2 * total:\n", AGR_UNIT),
    ("comprovativo: um controlo invisivel no nome troca a ordem do texto", COMPROVATIVO_NO_AGR,
     'c if c.isprintable() else " "', "c", AGR_UNIT),
    # Um motivo inesperado leva com ele a confirmacao do pagamento.
    ("comprovativo: uma leitura ma cala a confirmacao", COMPROVATIVO_NO_AGR,
     "    except _Ilegivel as erro:\n        avisar(str(erro))\n        return None\n",
     "    except _Ilegivel as erro:\n        avisar(str(erro))\n        raise\n", AGR_UNIT),
    ("comprovativo: o meio escolhido e nao o que pagou", "services/agr/src/kamba_agr/eventos/encomenda.py",
     'return meio if METODO_DO_MEIO.get(meio) == comprovativo.get("metodo") else None',
     "return meio", AGR_UNIT),
    ("comprovativo: o aviso de pago nao o le", "services/agr/src/kamba_agr/eventos/consumo.py",
     "(self._meios or self._comprovativo) and", "self._meios and", AGR_UNIT),
    # Um botao com o numero do pedido de outro cliente da loja.
    ("comprovativo: mostra o de outra pessoa", "services/agr/src/kamba_agr/verticais/vendedor/encomendas.py",
     'if leitura.contact_id.lower() != str(estado["contact_id"]).lower():\n            return _com_colega(FRASE_DO_AVISO[PEDIDO_NAO_ENCONTRADO])\n'
     "        if leitura.estado not in ESTADOS_COM_COMPROVATIVO:",
     "if leitura.estado not in ESTADOS_COM_COMPROVATIVO:", AGR_UNIT),
    # ------------------------------ KAM-401 (numerario recebido)
    #
    # Uma transferencia confirma-se sem o cliente a declarar.
    ("numerario: uma transferencia tambem serve", REV_NUMERARIO,
     "IF v_charge.metodo IS DISTINCT FROM 'cod' THEN",
     "IF v_charge.metodo IS NULL THEN",
     "tests_pagamentos"),
    # M-1: quem comprou confirma o proprio pagamento.
    ("numerario: quem comprou confirma", REV_NUMERARIO,
     "IF p_actor_contact_id = v_cliente OR EXISTS (",
     "IF p_actor_contact_id IS NULL OR EXISTS (",
     "tests_pagamentos"),
    # M-4: paga-se com o valor errado.
    ("numerario: o valor errado paga", REV_NUMERARIO,
     "ELSIF NOT v_bate THEN",
     "ELSIF v_bate IS NULL THEN",
     "tests_pagamentos"),
    # M-5: acima do limiar, um so conclui.
    ("numerario: um so conclui acima do limiar", REV_NUMERARIO,
     "AND (v_tecto IS NULL OR v_charge.amount_minor > v_tecto) THEN",
     "AND v_tecto IS NULL THEN",
     "tests_pagamentos"),
    # O dinheiro a espera da segunda pessoa expirava com a cobranca.
    ("numerario: o que espera a segunda pessoa fica emitida", REV_NUMERARIO,
     "ELSIF v_decisao <> 'rejeita' AND v_charge.estado = 'emitida' THEN",
     "ELSIF v_decisao IS NULL AND v_charge.estado = 'emitida' THEN",
     "tests_pagamentos"),
    # A transferencia que o dono recusou por engano fechava no minuto seguinte.
    ("numerario: a recusada expira logo", REV_SAIDA,
     "AND m.criado_at > now() - interval '24 hours')\n              OR EXISTS (",
     "AND m.criado_at > now())\n              OR EXISTS (",
     "tests_pagamentos"),
    # Desligada a flag, confirma-se sem o «paguei» na mesma.
    ("numerario: a flag desligada nao desliga", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "        if not self._numerario:\n            return None\n",
     "",
     AGR_UNIT),
    # O dono diz que recebeu, e a mensagem vai ao fluxo de sempre.
    ("numerario: o numero do pedido nao encaminha", "services/agr/src/kamba_agr/verticais/dono/nos.py",
     "        if await _fala_de_numerario(deps, estado, texto) is not None:\n",
     "        if False:\n",
     AGR_UNIT),
    # O cliente fica sem saber ate quando paga.
    ("numerario: o prazo nao se diz", "services/agr/src/kamba_agr/eventos/handlers.py",
     "    if not cobranca.numerario_com_prazo:\n        return texto\n",
     "    if cobranca.numerario_com_prazo is not None:\n        return texto\n",
     AGR_UNIT),
    # ------------------------------ KAM-416 (em que ponto esta a venda)
    #
    # `test_com_um_humano_le_se_humano_e_a_devolucao_repoe_o_passo`.
    ("estado da venda: um humano na conversa nao se ve", REV_ESTADO_DA_VENDA,
     "c.mode IN ('dono', 'humano') OR EXISTS", "c.mode IN ('dono') OR EXISTS", "tests_agr"),
    # `test_o_cliente_disse_que_pagou`.
    ("estado da venda: a declaracao de pagamento nao se ve", REV_ESTADO_DA_VENDA,
     "AND p.estado = 'pendente_confirmacao')", "AND p.estado = 'confirmada')", "tests_agr"),
    # `test_o_numero_do_pedido_serve_e_o_de_outro_contacto_nao_escreve`.
    ("estado da venda: a encomenda de outro contacto entra", ESTADO_DA_VENDA_NO_TLS,
     'f"AND {contacto_vigente(\'o\')} = c.contact_id AND %s IN (o.id::text, o.numero_publico) "',
     '"AND %s IN (o.id::text, o.numero_publico) "', "tests_agr"),
    # `test_depois_da_encomenda_so_um_artigo_comeca_outra_venda`.
    ("estado da venda: quero pagar apaga a encomenda", ESTADO_DA_VENDA_NO_AGR,
     "so_a_partir_de=_SEM_ENCOMENDA if passo == PESQUISA_DE_PRODUTOS else None)",
     "so_a_partir_de=None)", AGR_UNIT),
    # `test_uma_ligacao_lenta_ja_nao_escreve`.
    ("estado da venda: uma ligacao lenta escreve depois do turno seguinte", ESTADO_DA_VENDA_NO_TLS,
     "            if time.monotonic() > limite:\n                raise TimeoutError\n", "", AGR_UNIT),
    # `test_uma_saudacao_nao_apaga_a_encomenda_e_uma_pesquisa_comeca_outra_venda`.
    ("estado da venda: uma saudacao apaga a encomenda", ESTADO_DA_VENDA_NO_TLS,
     "lista = None if partida is None else", "lista = None if partida else", "tests_agr"),
    # `test_uma_linha_presa_nao_prende_o_turno_nem_se_escreve_depois`.
    ("estado da venda: a escrita atrasada chega depois", ESTADO_DA_VENDA_NO_TLS,
     "        cursor.execute(PRAZO_NA_BASE)\n", "", "tests_agr"),
    # `test_a_base_em_baixo_ou_um_erro_nosso_nao_falham_o_turno`.
    ("estado da venda: uma falha da base falha o turno", ESTADO_DA_VENDA_NO_TLS,
     "        except Exception as erro:  # noqa: BLE001 — ver a docstring do modulo\n",
     "        except TimeoutError as erro:\n", AGR_UNIT),
    # `test_recebe_o_estado_final_com_a_tranca_tomada`.
    ("estado da venda: o turno nao entrega o estado", AG_TURNO,
     "                            await self._ao_acabar(base, fim)\n",
     "                            await self._ao_acabar(base, estado)\n", AGR_UNIT),
    # Os do prazo do carrinho, em `test_estado_da_venda.py`.
    ("estado da venda: um carrinho vencido volta ao inicio", ESTADO_DA_VENDA_NO_AGR,
     "    if CARRINHO_VAZIO in avisos and CARRINHO_VENCIDO not in avisos:\n",
     "    if CARRINHO_VAZIO in avisos:\n", AGR_UNIT),
    # `test_s09_da_modalidade_a_morada`.
    ("estado da venda: a entrega por escolher passa por resumo", ESTADO_DA_VENDA_NO_AGR,
     'por_escolher = carrinho.get("ponto_em_falta") or falta_a_entrega\n',
     'por_escolher = carrinho.get("ponto_em_falta")\n', AGR_UNIT),
    # ------------------------------ KAM-398 (revisao final, prazo e pedido refeito)
    #
    # `test_de_trinta_minutos_a_setenta_e_duas_horas_ou_nulo`.
    ("prazo da reserva: a base aceita qualquer prazo", REV_PRAZO_DA_RESERVA,
     "CHECK (prazo_reserva_min BETWEEN 30 AND 4320)",
     "CHECK (prazo_reserva_min > 0)",
     "tests"),
    # `test_a_aplicacao_muda_o_da_loja_dela_e_o_pay_so_o_le`.
    ("prazo da reserva: o PAY escreve o prazo", REV_PRAZO_DA_RESERVA,
     'op.execute(f"GRANT SELECT (prazo_reserva_min, criado_at) ON {ENCOMENDAS} TO kamba_pay_encomendas")',
     'op.execute(f"GRANT SELECT (prazo_reserva_min, criado_at), UPDATE (prazo_reserva_min) ON {ENCOMENDAS} TO kamba_pay_encomendas")',
     "tests"),
    # `test_com_prazos_recusa_e_sem_eles_desce_e_volta`.
    ("prazo da reserva: o downgrade nao ve as linhas", REV_PRAZO_DA_RESERVA,
     '    op.execute(f"ALTER TABLE {ENCOMENDAS} NO FORCE ROW LEVEL SECURITY")\n',
     "",
     "tests"),
    # `test_a_encomenda_e_a_reserva_levam_o_prazo_da_loja`.
    ("prazo da reserva: a encomenda nao leva o da loja", "services/com/src/meios/prazos.ts",
     "return minutos === PRAZO_DE_OMISSAO_MIN ? null : minutos;",
     "return minutos === PRAZO_DE_OMISSAO_MIN ? minutos : null;",
     "tests_entrada"),
    # `test_mudar_de_meio_fica_com_o_maior_dos_dois_prazos`.
    ("prazo da reserva: mudar de meio encurta-o", "services/com/src/meios/mudanca.ts",
     "nullif(greatest(coalesce(prazo_reserva_min, 1440), $4::integer), 1440)",
     "nullif(coalesce($4::integer, prazo_reserva_min), 1440)",
     "tests_entrada"),
    # A de 72 horas expirava as 24: o `tests_encomendas/test_sem_referencia.py`.
    ("prazo da reserva: a sem cobranca cancela-se as 24 h", "services/com/src/orders/consultas.ts",
     "make_interval(mins => coalesce(o.prazo_reserva_min, 1440))",
     "make_interval(mins => 1440)",
     "tests_encomendas"),
    # `test_com_a_confirmacao_do_dono_por_fazer_nao_se_diz_o_prazo`.
    ("revisao: promete o prazo antes de o dono confirmar", "services/agr/src/kamba_agr/tls/condicoes.py",
     'prazos = None if corpo.get("exige_confirmacao_do_dono") else corpo.get("prazos")',
     'prazos = corpo.get("prazos")',
     AGR_UNIT),
    # KAM-480: `test_so_o_numerario_a_porta_pede_que_se_avise_a_loja`.
    ("revisao: promete que recusar a porta nao custa", "services/agr/src/kamba_agr/verticais/vendedor/resposta.py",
     'desistir = "desistir_na_entrega" if a_porta else "desistir"',
     'desistir = "desistir"',
     AGR_UNIT),
    ("revisao: quem levanta na loja tambem avisa antes da entrega",
     "services/agr/src/kamba_agr/verticais/vendedor/resposta.py",
     '(carrinho.get("entrega") or {}).get("modo") == ENTREGA and "numerario_entrega" in (meios or ())',
     '"numerario_entrega" in (meios or ())',
     AGR_UNIT),
    # KAM-480: `test_o_sim_a_uma_opcao_que_ja_nao_ha_leva_a_um_colega`.
    ("preparacao: o pedido fica depois da pergunta, e o sim perde-se", "services/agr/src/kamba_agr/tls/preparacao.py",
     'if frase.endswith("?") else',
     'if False else',
     AGR_UNIT),
    # `test_uma_resposta_ilegivel_cala_todas_as_linhas`.
    ("revisao: diz um prazo fora dos limites", "services/agr/src/kamba_agr/tls/condicoes.py",
     "or not MINUTOS_MINIMOS <= minutos <= MINUTOS_MAXIMOS",
     "or not 0 < minutos",
     AGR_UNIT),
    # `test_o_pedido_de_outra_pessoa_e_o_que_ja_se_pagou_nao_se_refazem`, os dois.
    ("refazer: qualquer contacto refaz o de outro", "services/agr/src/kamba_agr/encomenda_expirada.py",
     'str(lida.get("contactId") or "").lower() != contact_id.lower()',
     'not lida.get("contactId")',
     AGR_UNIT),
    ("refazer: refaz-se o que ja se pagou", "services/agr/src/kamba_agr/encomenda_expirada.py",
     'if lida.get("estado") != EXPIRADA:',
     'if not lida.get("estado"):',
     AGR_UNIT),
    # `test_quem_afinal_nao_muda_nada_volta_ao_resumo`: dizer que nao apagava o carrinho.
    ("revisao: nao querer mudar larga o carrinho", "services/agr/src/kamba_agr/verticais/vendedor/frases_do_carrinho.py",
     'if com_revisao and ultima.get("escolher") == "rever" and _NADA_A_ALTERAR.match(dito):',
     "if False:",
     AGR_UNIT),
    # O nome do cliente (KAM-398): os tres do `TestNome`, e o ensaio da base que olha para a Graph.
    ("revisao: o resumo sai sem a linha do nome", "services/agr/src/kamba_agr/verticais/vendedor/resposta.py",
     "if com_o_botao and deps.revisao and deps.dados_do_cliente is not None:",
     "if False:",
     AGR_UNIT),
    ("revisao: o tecto dos botoes conta a marca em vez do nome", AG_SAIDA,
     "or _depois_do_envio(texto) <= MAXIMO_DO_TEXTO_COM_BOTOES",
     "or len(texto) <= MAXIMO_DO_TEXTO_COM_BOTOES",
     AGR_UNIT),
    # A morada (KAM-398): os do `TestComARevisao` da entrega, e o ensaio da base que olha para a Graph.
    ("revisao: a morada sai de outra encomenda ou fora do prazo", "packages/core-ts/src/identity/consultas.ts",
     """"WHERE tenant_id = $1 AND contact_id = $2 AND order_id IS NULL AND expira_at > now()";

/** Todas""",
     """"WHERE tenant_id = $1 AND contact_id = $2";

/** Todas""",
     SAIDA),
    ("revisao: a marca da morada chega ao cliente", RESPOSTA_ENVIO,
     "if (lerMorada !== undefined) corpo =",
     "if (lerMorada === undefined) corpo =",
     SAIDA),
    ("revisao: quem nao muda o nome fica sem o carrinho", "services/agr/src/kamba_agr/verticais/vendedor/identificacao.py",
     'if aberta is None or not aberta.get("mudar"):',
     "if True:",
     AGR_UNIT),
    ("revisao: a marca do nome chega ao cliente", RESPOSTA_ENVIO,
     "await saida.enviar({ ...pedido, corpo })",
     "await saida.enviar(pedido)",
     SAIDA),
    # `test_a_ultima_expirada_e_so_a_deste_contacto`.
    ("refazer: escrito traz o pedido de outra pessoa", "services/agr/src/kamba_agr/encomenda_expirada.py",
     "return numero if dele and isinstance(numero, str)",
     "return numero if isinstance(numero, str)",
     AGR_UNIT),
    # `test_com_outro_carrinho_a_espera_esse_fica`.
    ("refazer: troca calado o carrinho a espera", REFAZER_NO_AGR,
     "    if carrinho_vivo(deps, estado) is not None:\n",
     "    if carrinho_vivo(deps, estado) is not None and do_pedido:\n",
     AGR_UNIT),
    # `test_dois_toques_dao_um_carrinho_e_uma_encomenda`.
    ("refazer: depois de encomendado refaz-se outra vez", REFAZER_NO_AGR,
     'if do_pedido and no_estado.get("draft_gasto"):',
     "if False:",
     AGR_UNIT),
    # `test_a_encomenda_por_verificar_nao_convida_a_outra`.
    ("refazer: convida com a encomenda por verificar", REFAZER_NO_AGR,
     "    if por_verificar(deps, estado):\n",
     "    if False:\n",
     AGR_UNIT),
    # `test_sem_a_flag_sem_numero_ou_se_afinal_se_pagou_sai_o_de_sempre`.
    ("refazer: o aviso oferece-o a quem afinal pagou", "services/agr/src/kamba_agr/eventos/handlers.py",
     "        or encomenda.estado != EXPIRADA\n",
     "",
     AGR_UNIT),
    # ------------------------------ KAM-475 (avisos ao cliente por dar)
    #
    # `test_nenhum_aviso_sai_fora_do_bot_e_cada_um_fica_guardado`: o defeito que o ticket fecha.
    ("avisos guardados: fora do bot o aviso da se por entregue", CONSUMO_NO_AGR,
     "                guardados.guardar(\n                    _bd,",
     "                (lambda *_a, **_k: None)(\n                    _bd,",
     AGR_UNIT),
    # `test_o_que_ja_nao_e_verdade_cala_se_com_o_motivo`.
    ("avisos guardados: na volta nao se rele o pedido", GUARDADOS_NO_AGR,
     "    if encomenda is not None and estados is not None and encomenda.estado not in estados:\n",
     "    if encomenda is None and estados is not None and encomenda.estado not in estados:\n",
     AGR_UNIT),
    # `test_pago_a_preparar_e_pronto_dao_uma_mensagem_so_a_de_pronto`.
    ("avisos guardados: um pedido da uma mensagem por passo", GUARDADOS_NO_AGR,
     "            escolhidos.add(assunto)\n",
     "",
     AGR_UNIT),
    # `test_um_pedido_que_nao_se_le_nao_prende_os_outros`.
    ("avisos guardados: um pedido por ler prende os outros", CONSUMO_NO_AGR,
     "            if plano.erro is not None and plano.vazio and not ultima:\n",
     "            if plano.erro is not None and not ultima:\n",
     AGR_UNIT),
    # `test_em_bot_com_a_janela_fechada_tambem_se_ve_no_painel`.
    ("avisos guardados: o pago apaga o pronto por avisar", GUARDADOS_NO_AGR,
     "    if tipo != TIPO_DA_PREPARACAO:\n        ficam.append(TIPO_DA_PREPARACAO)\n",
     "",
     AGR_UNIT),
    # `test_um_evento_da_volta_atrasado_ve_a_conversa_de_agora`.
    ("avisos guardados: a volta escreve por cima do colega", CONSUMO_NO_AGR,
     "        if com_colega:\n            return guardados.planear_nota(",
     "        if com_colega and envelope.payload.get(\"modo\") != \"bot\":\n            return guardados.planear_nota(",
     AGR_UNIT),
    # `test_a_resposta_a_mensagem_do_cliente_sai_primeiro`.
    ("avisos guardados: o aviso passa a frente da resposta", CONSUMO_NO_AGR,
     "        if (por_responder or conversa.resposta_por_entregar) and ",
     "        if False and ",
     AGR_UNIT),
    # `test_a_sequencia_de_staging_nao_chega_aos_dez_minutos` (KAM-492).
    ("espera pela resposta: a volta seguinte chega aos dez minutos", ESPERA_NO_AGR,
     " if ate < TECTO_DA_ESPERA_S",
     "",
     AGR_UNIT),
    # `test_uma_resposta_nova_por_volta_nao_prolonga_a_espera`.
    ("espera pela resposta: cada volta recomeca a conta", ESPERA_NO_AGR,
     "        if agora - VALIDADE_S <= inicio <= agora + VOLTAS_S[0]:\n",
     "        if False:\n",
     AGR_UNIT),
    # `test_uma_espera_nao_gasta_tentativas_e_a_falha_seguinte_gasta`.
    ("espera pela resposta: a ponte conta-a como tentativa", "packages/core-ts/src/eventos/ponte.ts",
     "    if (!(erro instanceof EsperarError)) throw erro;\n",
     "    throw erro;\n",
     CONSUMO),
    # `test_a_nota_da_referencia_nao_leva_os_numeros`.
    ("avisos guardados: a nota leva a referencia", GUARDADOS_NO_AGR,
     "    if handlers.e_de_referencia(aviso.tipo):\n",
     "    if aviso.tipo == \"nunca\":\n",
     AGR_UNIT),
    # `test_sem_conversa_aberta_com_um_colega_a_nota_nao_conta`.
    ("avisos guardados: conta a nota que nao saiu", CONSUMO_NO_AGR,
     "                if saiu:\n",
     "                if saiu is not None:\n",
     AGR_UNIT),
    # `calado porque um colega entrou entretanto, volta a guardado` (resposta.bd.test.ts).
    ("avisos guardados: o que o guarda do envio cala perde-se", "packages/core-ts/src/resposta/efeito.ts",
     "      await ficarPorDar(bd, tenantId, resposta, texto.motivo);\n",
     "",
     "tests_outbound"),
    # `test_o_cliente_por_avisar_ve_se_no_painel_ate_o_aviso_deixar_de_fazer_falta`.
    ("avisos guardados: o painel nao mostra o guardado", "services/com/src/orders/consultas.ts",
     "AND (h.estado = 'guardado'\n",
     "AND (h.estado = 'nunca'\n",
     "tests_entrada"),
    # ------------------------------ KAM-440 (a encomenda que ficou sem resposta)
    #
    # `test_perdida_a_resposta_pergunta_logo_e_diz_o_numero`.
    ("encomenda incerta: o turno deixa de perguntar ao COM", "services/agr/src/kamba_agr/verticais/vendedor/confirmacao.py",
     '            lida = await perguntar_ao_com(deps, estado)\n',
     '            lida = None\n',
     AGR_UNIT),
    # `test_o_confirmar_de_quem_soube_que_nao_ficou_nao_fica_sem_saida`.
    ("encomenda incerta: o toque nao volta a perguntar", "services/agr/src/kamba_agr/verticais/vendedor/incerta.py",
     '    lida = await perguntar_ao_com(deps, estado)\n    sem_marca',
     '    if repete:\n        return {}\n    lida = await perguntar_ao_com(deps, estado)\n    sem_marca',
     AGR_UNIT),
    # `test_enquanto_se_pergunta_nao_se_monta_outro_carrinho`.
    ("encomenda incerta: a meio da duvida monta-se outro carrinho", "services/agr/src/kamba_agr/verticais/vendedor/carrinho.py",
     '        if por_esclarecer(deps, estado):\n',
     '        if False:\n',
     AGR_UNIT),
    # `test_passado_o_prazo_da_duvida_ja_se_pode_comprar`.
    ("encomenda incerta: a duvida nunca acaba", "services/agr/src/kamba_agr/verticais/vendedor/incerta.py",
     ' < PRAZO_DA_DUVIDA_S\n',
     ' < 10 * PRAZO_DA_DUVIDA_S\n',
     AGR_UNIT),
    # `test_cancelar_durante_a_duvida_nao_larga_nem_promete`.
    ("encomenda incerta: cancelar larga o que pode ja ser encomenda", "services/agr/src/kamba_agr/verticais/vendedor/incerta.py",
     'return {} if por_esclarecer(deps, estado) else {',
     'return {} if False else {',
     AGR_UNIT),
    # `test_cancelar_durante_a_duvida_tambem_nao_larga_o_guardado`.
    ("encomenda incerta: cancelar diz que largou o carrinho", "services/agr/src/kamba_agr/verticais/vendedor/cancelamento.py",
     '    em_duvida = larga and por_esclarecer(deps, estado)\n',
     '    em_duvida = False\n',
     AGR_UNIT),
    # `test_um_inexistente_logo_a_seguir_nao_se_afirma, test_nunca_criada_so_se_diz_passado_o_prazo_do_pedido`.
    ("encomenda incerta: o nao ficou diz-se cedo de mais", "services/agr/src/kamba_agr/eventos/incertas.py",
     ' and idade_s >= IDADE_DEFINITIVA_S:\n',
     ':\n',
     AGR_UNIT),
    # `test_uma_encomenda_que_acabou_tem_aviso_proprio`.
    ("encomenda incerta: uma cancelada diz-se registada", "services/agr/src/kamba_agr/eventos/incertas.py",
     'return CALADO if lida.estado in _JA_ACABOU else REGISTADO',
     'return REGISTADO',
     AGR_UNIT),
    # `test_uma_duvida_mais_nova_do_mesmo_rascunho_cala_esta`.
    ("encomenda incerta: duas duvidas dao duas respostas", "services/agr/src/kamba_agr/eventos/consumo.py",
     '        if self._em_contexto(envelope.tenant_id, lambda cursor: incertas.ha_mais_nova(cursor, envelope)):\n            return incertas.Plano()\n',
     '',
     AGR_UNIT),
    # `test_o_numero_que_ja_se_disse_nao_se_repete`.
    ("encomenda incerta: o numero repete-se", "services/agr/src/kamba_agr/eventos/consumo.py",
     '        if self._numero_ja_dito(que, envelope, lida, conversa):\n',
     '        if False:\n',
     AGR_UNIT),
    # `test_na_volta_o_que_o_cliente_ja_soube_nao_se_repete`.
    ("encomenda incerta: na volta o numero repete-se", "services/agr/src/kamba_agr/eventos/consumo.py",
     '        if self._numero_ja_dito(que, guardado, lida, conversa):\n',
     '        if False:\n',
     AGR_UNIT),
    # `test_espera_pela_resposta_do_turno`.
    ("encomenda incerta: a confirmacao passa a frente do estou a confirmar", "services/agr/src/kamba_agr/eventos/consumo.py",
     'que == incertas.ESPERAR or conversa.resposta_por_entregar or sem_destinatario',
     'que == incertas.ESPERAR or sem_destinatario',
     AGR_UNIT),
    # `test_com_o_dono_ou_em_pausa_ate_ao_fim_a_resposta_sai_na_volta`.
    ("encomenda incerta: com o dono a resposta perde-se", "services/agr/src/kamba_agr/eventos/incertas.py",
     '        return Plano(GUARDADO, guarda=True)\n',
     '        return Plano(GUARDADO)\n',
     AGR_UNIT),
    # `test_a_passagem_sem_conversa_aberta_guarda_e_nao_vai_a_fila_de_mortos`.
    ("encomenda incerta: a nota que nao saiu perde-se", "services/agr/src/kamba_agr/eventos/consumo.py",
     '                        guarda = self._nota is None or not self._nota(\n',
     '                        guarda = self._nota is None or None is self._nota(\n',
     AGR_UNIT),
    # `test_na_volta_o_com_em_baixo_repete_se_antes_de_chamar_uma_pessoa`.
    ("encomenda incerta: na volta uma queda do COM chama logo uma pessoa", "services/agr/src/kamba_agr/eventos/consumo.py",
     '        if lida is None and not ultima:\n',
     '        if False:\n',
     AGR_UNIT),
    # `test_a_passagem_sem_conversa_aberta_guarda_e_nao_vai_a_fila_de_mortos`.
    ("encomenda incerta: o colega fica sem a chave", "services/agr/src/kamba_agr/eventos/guardados.py",
     '            linhas.append(accoes.passagem.resumo)  # KAM-440: a chave, para o colega a procurar\n',
     '            pass\n',
     AGR_UNIT),
    # `test_a_mais_nova_do_mesmo_rascunho_cala_a_anterior`.
    ("encomenda incerta: com a relay atrasada saem duas respostas", "services/agr/src/kamba_agr/eventos/incertas.py",
     '            SELECT envelope FROM platform.events_outbox\n             WHERE tenant_id = %s ',
     '            SELECT envelope FROM platform.events_outbox\n             WHERE false AND tenant_id = %s ',
     "tests_agr"),
    # ------------------------------ KAM-487 (a mensagem devida ao cliente)
    #
    # `a mensagem devida: dispensa-a outra que chegou…` (consentimento.bd.test.ts).
    ("mensagem devida: a passagem fechada nao a dispensa", "packages/core-ts/src/consentimento/consultas.ts",
     "h.handoff_id = $4 AND h.status IN ('waiting', 'degraded')",
     "h.handoff_id = $4",
     "tests_outbound"),
    ("mensagem devida: a propria linha conta como outra", "packages/core-ts/src/consentimento/consultas.ts",
     "              AND m.idempotency_key <> $5 AND m.state",
     "              AND $5::text IS NOT NULL AND m.state",
     "tests_outbound"),
    # ------------------------------ KAM-482 (o contacto que se fundiu noutro)
    #
    # `test_o_aviso_vai_a_conversa_do_contacto_que_ficou`.
    ("contacto fundido: o aviso fica com o contacto antigo", "services/agr/src/kamba_agr/eventos/turnos.py",
     "        return await self._na_thread(ler_vigente_sincrono, tenant_id, contact_id)\n",
     "        return contact_id\n",
     AGR_UNIT),
    # `test_o_contacto_vigente_segue_a_cadeia_ate_ao_fim`.
    ("contacto fundido: a cadeia nao se segue", "services/agr/src/kamba_agr/eventos/consultas.py",
     "  SELECT contacto::text FROM cadeia ORDER BY passos DESC LIMIT 1\n",
     "  SELECT contacto::text FROM cadeia ORDER BY passos LIMIT 1\n",
     "tests_agr"),
    # `test_uma_fusao_enquanto_se_espera_pela_tranca_repete_e_nao_escreve_na_conversa_antiga`.
    ("contacto fundido: a fusao a meio escreve na conversa antiga", CONSUMO_NO_AGR,
     "            if await self._conversas.vigente(envelope.tenant_id, contact_id) != contact_id:\n",
     "            if False:\n",
     AGR_UNIT),
    # `test_numa_fusao_o_colega_da_conversa_antiga_continua_a_saber`.
    ("contacto fundido: o colega da conversa antiga deixa de saber", CONSUMO_NO_AGR,
     "            if await self._conversas.ler(envelope.tenant_id, contact_id) is None:\n",
     "            if True:\n",
     AGR_UNIT),
    # `test_quem_comprou_com_a_ficha_que_se_fundiu_na_dela_tambem_nao`.
    ("contacto fundido: quem comprou confirma o seu pagamento", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "    f\"AND p.actor_contact_id <> %s AND {contacto_vigente('o')} <> %s \"\n",
     "    \"AND p.actor_contact_id <> %s AND o.contact_id <> %s \"\n",
     "tests_agr"),
    # `test_um_pedido_do_contacto_que_se_fundiu_e_do_que_ficou`.
    ("contacto fundido: a lista do cliente larga os pedidos antigos", "services/com/src/orders/consultas.ts",
     "     AND COALESCE(${contactoVigente(\"orders_mirror\")} = $3::uuid, true)\n",
     "     AND contact_id = COALESCE($3::uuid, contact_id)\n",
     "tests_encomendas"),
    ("contacto fundido: o pedido de outro cliente aparece", "services/com/src/orders/consultas.ts",
     "     AND COALESCE(${contactoVigente(\"orders_mirror\")} = $3::uuid, true)\n",
     "     AND $3::uuid IS NOT DISTINCT FROM $3::uuid\n",
     "tests_encomendas"),
    # `test_quem_se_fundiu_noutro_contacto_continua_a_dizer_que_pagou`.
    ("contacto fundido: o paguei nao acha o pedido antigo", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "    f\"WHERE c.tenant_id = %s AND {contacto_vigente('o')} = %s AND c.provider = %s \"\n    \"AND ((c.estado IN",
     "    \"WHERE c.tenant_id = %s AND o.contact_id = %s AND c.provider = %s \"\n    \"AND ((c.estado IN",
     "tests_agr"),
    # ------------------------------ KAM-477 e KAM-478 (avisos juntos, e sem conversa)
    #
    # `test_cinco_pedidos_em_sete_segundos_dao_uma_mensagem`.
    ("expirados: cada pedido leva a sua mensagem", GUARDADOS_NO_AGR,
     "    envios = _juntar_os_expirados(envios, [a.event_id for a in avisos])\n",
     "",
     AGR_UNIT),
    # `test_de_noite_espera_pelas_oito_e_sai_uma_vez`.
    ("expirados: saem de noite", CONSUMO_NO_AGR,
     "        de_noite = guardados.fora_do_silencio(agora) != agora\n",
     "        de_noite = False\n",
     AGR_UNIT),
    # `test_cinco_pedidos_em_sete_segundos_dao_uma_mensagem`: o primeiro nao espera pelos outros.
    ("expirados: o primeiro nao espera", CONSUMO_NO_AGR,
     "        if esperam and not de_noite and not avisos and esperar_mais:\n",
     "        if False:\n",
     AGR_UNIT),
    # `test_o_que_sai_ja_nao_deixa_os_expirados_sem_quem_os_acorde`.
    ("expirados: ninguem os acorda depois de outro aviso", CONSUMO_NO_AGR,
     "            por_juntar=bool(esperam) and not de_noite,\n",
     "",
     AGR_UNIT),
    # `test_o_que_veio_antes_do_expirado_nao_sai_por_ele`.
    ("expirados: o aviso que ele substitui sai de noite", GUARDADOS_NO_AGR,
     "if junta_se(a.tipo) or (a.order_id and n < pedidos.get(a.order_id, -1))",
     "if junta_se(a.tipo)",
     AGR_UNIT),
    # `test_o_que_tem_dinheiro_recebido_sai_sozinho_e_os_outros_juntos` (com o KAM-403).
    ("expirados: o dinheiro recebido perde-se na mensagem de todos", GUARDADOS_NO_AGR,
     "        and (e.pagamento is None or e.pagamento.recebido_minor <= 0)\n",
     "",
     AGR_UNIT),
    # `os pedidos que iam na mesma mensagem voltam com ela` (resposta.bd.test.ts).
    ("expirados: os que iam juntos perdem-se se o envio se calar", "packages/core-ts/src/resposta/efeito.ts",
     "  await bd.query(SQL_JUNTOS_POR_DAR, [tenantId, chave[1], chave[2], estado, porque]);\n",
     "",
     "tests_outbound"),
    # `os que esperam pelas oito da manha so acordam depois` (modos.bd.test.ts).
    ("expirados: a varredura acorda-os de noite", "packages/core-ts/src/modos/consultas.ts",
     "c.mode = 'bot' AND (h.sai_apos IS NULL OR h.sai_apos <= now()) END",
     "c.mode = 'bot' END",
     "tests_modos"),
    # `test_um_pedido_que_expira_antes_da_repeticao_nao_muda_a_chave`.
    ("expirados: a chave e a do mais recente", GUARDADOS_NO_AGR,
     "    leva = min(grupo,",
     "    leva = max(grupo,",
     AGR_UNIT),
    # `test_quem_fala_por_dois_canais_recebe_na_conversa_do_aviso`.
    ("expirados: le-se a conversa mais recente e nao a do aviso", CONSUMO_NO_AGR,
     "envelope.tenant_id, contact_id, envelope.payload.get(\"conversation_id\")",
     "envelope.tenant_id, contact_id, None",
     AGR_UNIT),
    # `test_um_contacto_que_nao_e_da_loja_continua_a_subir`.
    ("sem conversa: nao se confere se o contacto e da loja", GUARDADOS_NO_AGR,
     "    if escrito.contagem != 1:\n",
     "    if escrito.contagem > 1:\n",
     AGR_UNIT),
    # ------------------------------ KAM-433 (segunda pessoa)
    #
    # `test_quem_nao_esta_registado_ou_nao_pode_e_um_cliente`: a desactivada volta a contar.
    ("segunda pessoa: a desactivada confirma", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "WHERE p.tenant_id = %s AND p.contact_id = %s AND p.ativo AND p.pode_segunda_aprovacao",
     "WHERE p.tenant_id = %s AND p.contact_id = %s AND p.pode_segunda_aprovacao",
     "tests_agr"),
    # `test_quem_comprou_em_numerario_sem_dizer_que_pagou_tambem_nao`: a base rejeitava e o cliente pagava a ronda.
    ("segunda pessoa: quem comprou ve o proprio pedido a espera", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "AND p.actor_contact_id <> %s AND {contacto_vigente('o')} <> %s ",
     "AND p.actor_contact_id <> %s AND %s::uuid IS NOT NULL ",
     "tests_agr"),
    # `test_o_dono_repete_e_a_ronda_nao_se_perde`.
    ("segunda pessoa: o dono que repete perde a ronda", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "ja_disse = dada is not None and dada[1] == _texto(contact_id)",
     "ja_disse = dada is not None and dada[1] is None",
     "tests_agr"),
    # `test_o_valor_errado_da_segunda_pessoa_fecha_a_ronda_e_os_dois_sabem`.
    ("segunda pessoa: a aprovacao da ronda anterior ainda conta", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "AND ((r.fase = 'declaracao_cliente' AND r.criado_at > m.criado_at) ",
     "AND ((r.fase = 'declaracao_cliente' AND r.criado_at < m.criado_at AND false) ",
     "tests_agr"),
    # `test_um_numero_solto_nunca_decide_e_um_telefone_segue`.
    ("segunda pessoa: um telefone fica sem resposta do assistente", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "a.limiar_minor < valor < TELEFONE_MINOR",
     "a.limiar_minor < valor",
     "tests_agr"),
    # `test_repetir_uma_mensagem_ja_respondida_nao_a_volta_a_ler`.
    ("segunda pessoa: a mensagem repetida volta a ler-se", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "        if cursor.fetchone() is not None:\n            return True\n",
     "        if cursor.fetchone() is not None:\n            pass\n",
     "tests_agr"),
    # `test_um_desfecho_que_deixou_de_ser_verdade_nao_sai`.
    ("segunda pessoa: o dono ouve um desfecho ultrapassado", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "AND s.charge_id = m.charge_id AND s.fase <> 'comprovativo_cliente' AND s.criado_at > m.criado_at) ",
     "AND s.charge_id = m.charge_id AND s.fase <> 'comprovativo_cliente' AND s.criado_at > m.criado_at AND false) ",
     "tests_agr"),
    # `test_com_a_janela_fechada_o_dono_sabe_e_o_pedido_sai_quando_ela_escreve`.
    ("segunda pessoa: o dono ouve que ela foi avisada e nao foi", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "if conversa is None or not janela_aberta((expira, modo), agora):",
     "if conversa is None or modo != MODO_DO_BOT:",
     "tests_agr"),
    # `test_a_falha_da_porta_repete_o_turno` e `test_so_levanta_no_que_tem_forma_de_confirmacao`.
    ("segunda pessoa: a confirmacao perde-se com a base em baixo", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "is not None:\n                raise\n            return False",
     "is not None:\n                return False\n            return False",
     AGR_UNIT),
    # `test_o_resto_do_lote_segue_sem_ela`.
    ("segunda pessoa: a confirmacao entra no grafo do cliente", "services/agr/src/kamba_agr/turno.py",
     "[m for m in janela if m[\"id\"] not in tratadas],",
     "janela,",
     AGR_UNIT),
    # `test_quem_nao_conta_como_segunda_pessoa`: vende-se o que ninguem pode confirmar.
    ("segunda pessoa: conta quem nao a pode dar", "services/com/src/meios/segunda_pessoa.ts",
     "     AND s.ativo AND s.pode_segunda_aprovacao AND s.contact_id <> $2\n",
     "     AND s.ativo AND s.contact_id <> $2\n",
     "tests_entrada"),
    # `test_ate_ao_limiar_passa_e_um_centimo_acima_recusa_se_antes_de_haver_encomenda`.
    ("segunda pessoa: a criacao nao confere", "services/com/src/orders/create_order.ts",
     "  if (m.segundaPessoa === true) {\n",
     "  if (m.segundaPessoa === undefined) {\n",
     "tests_entrada"),
    # `test_duas_pessoas_e_o_caminho_da_confirmacao_de_sempre`.
    ("retidos: uma so pessoa liberta", REV_RETIDOS,
     "AND d.decisao = 'liberta') < 2 THEN",
     "AND d.decisao = 'liberta') < 1 THEN",
     "tests_pagamentos"),
    # `test_quem_ja_nao_confirma_na_loja_nao_paga_por_esta_via`.
    ("retidos: paga quem ja saiu da loja", REV_RETIDOS,
     "IF v_conf.ativo IS NOT TRUE\n",
     "IF false\n",
     "tests_pagamentos"),
    # `test_falta_a_segunda_pessoa_e_a_dela_tambem_se_retem_e_liberta`.
    ("retidos: libertar dispensa a segunda pessoa da loja", REV_RETIDOS,
     "                THEN 'exige_segunda'\n",
     "                THEN 'confirma'\n",
     "tests_pagamentos"),
    # `test_repetir_a_mesma_confirmacao_nao_recomeca_a_conta_nem_perde_a_aprovacao`.
    ("retidos: repetir a confirmacao recomeca a conta", REV_RETIDOS,
     "           ORDER BY m.charge_id, m.criado_at, m.id\n",
     "           ORDER BY m.charge_id, m.criado_at DESC, m.id\n",
     "tests_pagamentos"),
    # `test_um_valor_errado_que_a_devolveu_nao_volta_a_lista_quando_expira`.
    ("retidos: um valor devolvido a loja volta a lista", REV_RETIDOS,
     "AND e.tipo_evento = 'cobranca_expirada' AND e.recebido_at > m.criado_at",
     "AND e.tipo_evento = 'cobranca_expirada' AND e.ocorrido_at > m.criado_at",
     "tests_pagamentos"),
    # `test_nenhuma_das_tres_portas_a_deixa_confirmar`.
    ("retidos: quem comprou com outra ficha confirma o proprio pagamento", REV_RETIDOS,
     "WHERE k.merged_into IS NOT NULL AND c.passos < 8)",
     "WHERE k.merged_into IS NOT NULL AND c.passos < 0)",
     "tests_pagamentos"),
    # ------------------------------ KAM-402 (o comprovativo e a conta bancaria)
    ("402: o ficheiro de outra pessoa junta-se", REV_TRANSFERENCIA,
     '                  AND a.contact_id = p_actor_contact_id\n',
     '',
     "tests_pagamentos"),
    ("402: outra pessoa junta a uma cobranca alheia", REV_TRANSFERENCIA,
     'IF v_cliente IS NULL OR v_cliente IS DISTINCT FROM p_actor_contact_id\n',
     'IF v_cliente IS NULL\n',
     "tests_pagamentos"),
    ("402: junta-se a uma cobranca fechada", REV_TRANSFERENCIA,
     "IF v_charge.estado NOT IN ('emitida', 'pendente_confirmacao') THEN\n            RETURN 'fechada';",
     "IF false THEN\n            RETURN 'fechada';",
     "tests_pagamentos"),
    ("402: sem tecto de ficheiros", REV_TRANSFERENCIA,
     '>= {MAXIMO_POR_COBRANCA} THEN',
     '>= 1000 THEN',
     "tests_pagamentos"),
    ("402: um comprovativo tapa um pagamento retido", REV_TRANSFERENCIA,
     '    _trocar(RETIRAR, ULTIMA_LINHA, ULTIMA_QUE_DECIDIU)\n    _dados',
     '    _dados',
     "tests_pagamentos"),
    ("402: quem nao e o dono muda a conta", REV_TRANSFERENCIA,
     " AND k.papel = 'dono'\n",
     '\n',
     "tests_pagamentos"),
    ("402: um codigo velho muda a conta", REV_TRANSFERENCIA,
     'IF v_pedido.prazo <= now() THEN',
     'IF false THEN',
     "tests_pagamentos"),
    ("402: a conta muda com as confirmacoes paradas", REV_TRANSFERENCIA,
     'IF platform.confirmacoes_suspensas_trancar(p_contact_id) THEN',
     'IF false THEN',
     "tests_pagamentos"),
    ("402: um dono de ha pouco muda a conta", REV_TRANSFERENCIA,
     "IF v_dono.papel_mudou_at > now() - interval '24 hours' THEN",
     'IF false THEN',
     "tests_pagamentos"),
    ("402: a mudanca de conta nao da sinal", REV_TRANSFERENCIA,
     '    _trocar(FUNCAO_DA_MUDANCA, CREDENCIAIS, CREDENCIAIS_E_BANCO)\n    _trigger',
     '    _trigger',
     "tests"),
    ("402: o IBAN nao se confere", REV_TRANSFERENCIA,
     '::numeric % 97 = 1',
     '::numeric % 97 >= 0',
     "tests_pagamentos"),
    # ------------------------------ KAM-526 (o botao do Assistente no painel)
    ("botao do painel: o que saiu no WhatsApp tambem serve", AG_MENSAGENS,
     "     AND r.canal = 'painel'\n     AND r.entregue_at IS NOT NULL\n     AND (coalesce(r.botoes",
     "     AND r.entregue_at IS NOT NULL\n     AND (coalesce(r.botoes",
     AGR),
    ("botao do painel: serve antes de o dono o ver", AG_MENSAGENS,
     "     AND r.entregue_at IS NOT NULL\n     AND (coalesce(r.botoes",
     "     AND (coalesce(r.botoes",
     AGR),
    ("botao do painel: qualquer botao de uma resposta verdadeira", AG_MENSAGENS,
     "(coalesce(r.botoes, '[]'::jsonb) || coalesce(r.lista, '[]'::jsonb)) @> %s::jsonb\n",
     "((coalesce(r.botoes, '[]'::jsonb) || coalesce(r.lista, '[]'::jsonb)) @> %s::jsonb OR true)\n",
     AGR),
    # `test_a_linha_de_uma_lista_conta_como_botao` (KAM-432).
    ("botao do painel: a linha de uma lista nao se carrega", AG_MENSAGENS,
     " || coalesce(r.lista, '[]'::jsonb)) @> %s",
     ") @> %s",
     AGR),
    ("botao do painel: um cliente passa por dono", AG_MENSAGENS,
     "        WHERE c.tenant_id = r.tenant_id\n          AND c.contact_id = r.contact_id\n          AND c.papel = 'dono'\n",
     "        WHERE c.tenant_id = r.tenant_id\n          AND c.contact_id = r.contact_id\n",
     AGR),
    ("botao do painel: a credencial do painel basta", AG_TURNO,
     "                    if not await self._ler_botao_do_painel(invocacao):\n",
     "                    if not await self._ler_botao_do_painel(invocacao) and False:\n",
     "agr_unit"),
    ("botao do painel: aceite com a flag desligada", "services/agr/src/kamba_agr/api_interna.py",
     "            assistente_no_painel_ligado()\n            and message_id is None",
     "            message_id is None",
     "agr_unit"),
    ("botao do painel: o onboarding-web aceita o de outra conversa", "packages/core-ts/src/dono/conversa_sql.ts",
     "   WHERE r.tenant_id = $1 AND r.conversation_id = $2 AND r.reply_id = $3\n",
     "   WHERE r.tenant_id = $1 AND $2::uuid IS NOT NULL AND r.reply_id = $3\n",
     "tests_chr"),
    ("conversa do painel: abre no principio", "packages/core-ts/src/dono/conversa_sql.ts",
     "AS entradas ORDER BY em DESC, id DESC LIMIT $3",
     "AS entradas ORDER BY em, id LIMIT $3",
     "tests_chr"),
    # ------------------------------ KAM-504 (a conta que o dono confirmou)
    ("504: qualquer escrita na conta passa por confirmada", REV_CONTA_CONFIRMADA,
     "                             WHERE r.tenant_id = v_tenant AND r.aplicado_at = now()\n"
     "                               AND (r.banco, r.titular, r.iban) = (NEW.banco, NEW.titular, NEW.iban))\n",
     "                             WHERE true) IS NOT NULL\n",
     "tests_pagamentos"),
    ("504: um pedido aplicado antes serve de prova", REV_CONTA_CONFIRMADA,
     "r.aplicado_at = now()\n",
     "r.aplicado_at <= now()\n",
     "tests_pagamentos"),
    ("504: outra conta vai a boleia da confirmada", REV_CONTA_CONFIRMADA,
     "                               AND (r.banco, r.titular, r.iban) = (NEW.banco, NEW.titular, NEW.iban))\n",
     "                             )\n",
     "tests_pagamentos"),
    ("504: outro destino do dinheiro vai a boleia da confirmada", REV_CONTA_CONFIRMADA,
     "(NEW.entidade, NEW.pos_id, NEW.iec,",
     "(NEW.entidade, NEW.pos_id, OLD.iec,",
     "tests_pagamentos"),
    ("504: um dono de ha pouco confirma", REV_CONTA_CONFIRMADA,
     "now() - interval '30 days'",
     "now() - interval '1 day'",
     "tests_pagamentos"),
    ("504: so se olha para o dono actual", REV_CONTA_CONFIRMADA,
     "                                 WHERE k.tenant_id = v_tenant\n",
     "                                 WHERE k.tenant_id = v_tenant AND k.papel = 'dono'\n",
     "tests_pagamentos"),
    ("504: a aplicacao forja um sinal confirmado", REV_CONTA_CONFIRMADA,
     "IF NEW.tipo = 'mudanca_de_conta_confirmada'\n",
     "IF false\n",
     "tests_pagamentos"),
    ("504: a confirmada conta para o risco", "packages/core-ts/src/trust/regras.ts",
     "    mudanca_de_conta_confirmada: 0,\n",
     "    mudanca_de_conta_confirmada: 30,\n",
     "tests_lote"),
    ("504: um caso por mudanca", "packages/core-ts/src/trust/lote.ts",
     "chave: caso === null ? `conta_confirmada",
     "chave: caso !== undefined ? `conta_confirmada",
     "tests_lote"),
    ("504: a mudanca junta-se a um caso ja lido", "packages/core-ts/src/trust/sql.ts",
     "AND c.estado IN ('em_triagem_automatica', 'aberto')\n",
     "AND c.estado IN ('em_triagem_automatica', 'aberto', 'em_analise')\n",
     "tests_lote"),
    ("504: junta-se a um caso aberto a meio da volta", "packages/core-ts/src/revisao/servico.ts",
     "        if (p.soPorLer !== true) {\n",
     "        if (true) {\n",
     "tests_lote"),
    ("504: quem ja recebia passa por primeira conta", REV_CONTA_CONFIRMADA,
     "OLD.iban IS NULL AND coalesce(btrim(OLD.manual_instrucoes), '') = ''",
     "OLD.iban IS NULL",
     "tests_pagamentos"),
    ("504: a confirmada pede a suspensao", "packages/core-ts/src/trust/lote.ts",
     '          chave: caso === null ? `conta_confirmada.${novas[0]!.id}` : caso.slice(caso.indexOf(":") + 1),\n          soParaVer: true,\n',
     '          chave: caso === null ? `conta_confirmada.${novas[0]!.id}` : caso.slice(caso.indexOf(":") + 1),\n',
     "tests_lote"),
    ("519: confirmar a conta prende a loja antes da tranca", REV_TRANCAS_DA_CONTA,
     # A ordem, e nao o `upgrade`: esse apanhava-o a descida, sem provar nada da corrida.
     "          PERFORM pg_advisory_xact_lock_shared(hashtextextended('confirmacoes' || ':' || v_tenant::text, 0));\n"
     "          PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;",
     "          PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;\n"
     "          PERFORM pg_advisory_xact_lock_shared(hashtextextended('confirmacoes' || ':' || v_tenant::text, 0));",
     "tests_pagamentos"),
    # ------------------------------ KAM-535 (outro pedido acabado de fazer)
    ("535: o paguei nao ve o pedido a nascer", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "    if not pedido and a_nascer:\n",
     "    if False:\n",
     "tests_agr"),
    ("535: o numero com engano escolhe o outro", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     " == 1 and not a_nascer:",
     " == 1:",
     "agr_unit"),
    ("535: o pedido sem cobranca viva faz perguntar", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "(c.estado IN ('iniciada', 'emitida') AND o.estado = 'criada' ",
     "(o.estado = 'criada' ",
     "tests_agr"),
    ("535: a cobranca por emitir nao conta", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "c.estado IN ('iniciada', 'emitida') AND o.estado = 'criada' ",
     "c.estado = 'emitida' AND o.estado = 'criada' ",
     "tests_agr"),
    ("535: um pedido preso faz perguntar para sempre", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "    \"AND c.criado_at > now() - interval '10 minutes')\"\n",
     "    \")\"\n",
     "tests_agr"),
    ("535: o que nasce escolhido promete a confirmacao", "services/agr/src/kamba_agr/verticais/vendedor/pagamento.py",
     "(escolheu_o_que_nasce or not so_o_pedido)",
     "(not so_o_pedido)",
     "agr_unit"),
    ("535: o pago responde pelo ficheiro do que nasce", COMPROVATIVO_DO_CLIENTE,
     "        if not possiveis:\n            # Pagou",
     "        if not abertas:\n            # Pagou",
     "tests_agr"),
    ("535: o fechado por prazo responde pelo que nasce", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "AND a.estado IN ('criada', 'aguarda_pagamento') ",
     "AND a.estado = 'aguarda_pagamento' ",
     "tests_agr"),
    ("535: o comprovativo nao ve o pedido a nascer", COMPROVATIVO_DO_CLIENTE,
     "OR x.no_passo OR x.a_nascer ORDER",
     "OR x.no_passo ORDER",
     "tests_agr"),
    ("535: o toque no que nasce fica sem resposta", COMPROVATIVO_DO_CLIENTE,
     "asset_id, possiveis, de_novo=True)",
     "asset_id, possiveis)",
     "tests_agr"),
    ("402: o toque declara outra cobranca", COMPROVATIVO_DO_CLIENTE,
     '                cobranca=charge_id,\n',
     '',
     "tests_agr"),
    ("402: fora do passo junta sem perguntar", COMPROVATIVO_DO_CLIENTE,
     '(possiveis if fala else [])',
     'possiveis',
     "tests_agr"),
    ("402: o dono e avisado a cada ficheiro", COMPROVATIVO_DO_CLIENTE,
     '        if primeiro and not declara and',
     '        if not declara and',
     "tests_agr"),
    ("555: pago por outra cobranca, o cliente le que nada se registou", COMPROVATIVO_DO_CLIENTE,
     "c.estado IN ('cancelada', 'expirada') AND EXISTS",
     "false AND EXISTS",
     "tests_agr"),
    ("523: cada fotografia do album tem resposta", COMPROVATIVO_DO_CLIENTE,
     'WHERE r.texto = %s AND r.criado_at > now() - make_interval(secs => %s)"\n)\nSQL_ANEXAR',
     'WHERE false AND r.texto = %s AND r.criado_at > now() - make_interval(secs => %s)"\n)\nSQL_ANEXAR',
     "tests_agr"),
    ("523: cala tambem quem fez outra coisa", COMPROVATIVO_DO_CLIENTE,
     'WHERE tenant_id = %s AND conversation_id = %s ORDER BY criado_at DESC LIMIT 1) r "\n    "WHERE r.texto = %s AND r.criado_at > now() - make_interval(secs => %s)"\n)\nSQL_ANEXAR',
     'WHERE tenant_id = %s AND conversation_id = %s ORDER BY criado_at DESC) r "\n    "WHERE r.texto = %s AND r.criado_at > now() - make_interval(secs => %s) LIMIT 1"\n)\nSQL_ANEXAR',
     "tests_agr"),
    ("523: o lote repetido volta a responder", COMPROVATIVO_DO_CLIENTE,
     'if irma is not invocacao and irma.type in TIPOS:',
     'if False:',
     "tests_agr"),
    ("523: a fotografia ao lado de uma pergunta tem outra resposta", COMPROVATIVO_DO_CLIENTE,
     'if any(self.textos.get(i.message_id or "") for i in outras):',
     'if False:',
     "tests_agr"),
    ("523: a quem mandou outra coisa nao se da saida", COMPROVATIVO_DO_CLIENTE,
     'botoes = (BOTAO_PROCURAR, BOTAO_HUMANO) if paga else (BOTAO_HUMANO, BOTAO_PROCURAR)',
     'botoes = ()',
     "tests_agr"),
    # ------------------------------ KAM-495 (parar as confirmacoes de uma loja)
    #
    # Uma por porta, pelos `a_porta_recusa` de `TestNinguemConfirma`.
    ("paradas: a transferencia confirma-se", REV_PARADAS,
     """    "IF v_charge.estado = 'pendente_confirmacao'\\n"\n""",
     """    "IF false\\n"\n""",
     "tests_pagamentos"),
    ("paradas: o numerario confirma-se", REV_PARADAS,
     """    "IF v_charge.estado IN ('emitida', 'pendente_confirmacao')\\n"\n""",
     """    "IF false\\n"\n""",
     "tests_pagamentos"),
    ("paradas: com os incompletos confirma-se", REV_PARADAS,
     """    "IF v_charge.estado IN ('emitida', 'pendente_confirmacao', 'expirada')\\n"\n""",
     """    "IF false\\n"\n""",
     "tests_pagamentos"),
    # `test_nem_dizer_que_nao_recebeu`.
    ("paradas: quem roubou diz que nao recebeu", REV_PARADAS,
     'NO_NAO_RECEBI = """IF platform.confirmacoes_suspensas_trancar(p_actor_contact_id) THEN\n',
     'NO_NAO_RECEBI = """IF false THEN\n',
     "tests_pagamentos"),
    # `test_um_retido_nao_se_liberta_e_ainda_se_recusa`.
    ("paradas: um retido liberta-se", REV_PARADAS,
     'AO_LIBERTAR = """IF platform.confirmacoes_suspensas_trancar(v_retida.actor_contact_id) THEN\n',
     'AO_LIBERTAR = """IF false THEN\n',
     "tests_pagamentos"),
    # `test_o_dono_sozinho_para_a_loja_toda`.
    ("paradas: o dono parado nao para a loja", REV_PARADAS,
     "              v_contacto := NULL;\n",
     "              v_contacto := p_contact_id;\n",
     "tests_pagamentos"),
    # `test_registar_uma_segunda_pessoa`.
    ("paradas: a loja parada da codigos", REV_PARADAS,
     'AO_PEDIR = """IF platform.confirmacoes_suspensas_trancar(NULL) THEN\n',
     'AO_PEDIR = """IF false THEN\n',
     "tests_pagamentos"),
    # `test_a_pessoa_parada_nao_se_regista_outra_vez_e_outra_pode`.
    ("paradas: a pessoa parada regista-se outra vez", REV_PARADAS,
     'NAO_SUSPENSO = " AND NOT platform.confirmacoes_suspensas(v_contacto)"\n',
     'NAO_SUSPENSO = " AND true"\n',
     "tests_pagamentos"),
    # `test_uma_cobranca_vencida_nao_expira_enquanto_dura_nem_nas_24_horas_seguintes`.
    ("paradas: a cobranca expira enquanto dura", REV_PARADAS,
     "              OR platform.confirmacoes_suspensas(NULL)\"\"\"\n",
     "              OR false\"\"\"\n",
     "tests_pagamentos"),
    # `test_a_confirmacao_espera_pela_suspensao_a_meio_e_le_a`.
    ("paradas: a suspensao nao tranca", REV_PARADAS,
     "          PERFORM pg_advisory_xact_lock(hashtextextended(",
     "          PERFORM (hashtextextended(",
     "tests_pagamentos"),
    # `test_levantar_pede_duas_pessoas_e_a_prova_de_cada_uma`.
    ("paradas: uma so pessoa levanta", REV_PARADAS,
     "          ELSIF v_viva.aprovado_por = v_operador THEN\n",
     "          ELSIF false THEN\n",
     "tests_pagamentos"),
    # `test_a_primeira_de_quem_foi_parado_deixa_de_contar`.
    ("paradas: a primeira de quem foi parado ainda conta", REV_PARADAS,
     'NEM_ANULADA = " AND NOT platform.primeira_anulada(m.actor_contact_id, m.criado_at)"\n',
     'NEM_ANULADA = " AND true"\n',
     "tests_pagamentos"),
    # `test_parar_outra_vez_anula_a_aprovacao_de_levantar`.
    ("paradas: a aprovacao velha de levantar fica", REV_PARADAS,
     "               AND s.aprovado_por IS NOT NULL\n",
     "               AND false\n",
     "tests_pagamentos"),
    # `test_nenhum_comando_recebe_o_nome`.
    ("quem decide: volta a aceitar o nome do argumento", PORTAO,
     '"loja": loja, "alvo": alvo, "motivo": motivo, "prova": prova, "pessoa": sessao_aberta.pessoa,',
     '"loja": loja, "alvo": alvo, "motivo": motivo, "prova": prova, "pessoa": motivo.split()[-1],',
     "tests_pagamentos"),
    # `test_a_credencial_do_lote_nao_decide`.
    ("quem decide: o lote volta a decidir", REV_QUEM_DECIDE,
     'op.execute(f"REVOKE EXECUTE ON FUNCTION {funcao} FROM {antes}")',
     'pass',
     "tests_pagamentos"),
    # `test_a_credencial_do_lote_nao_decide`.
    ("quem decide: o lote descarta um payment", REV_QUEM_DECIDE,
     "IF pg_has_role(current_user, 'kamba_migrator', 'USAGE') THEN",
     'IF true THEN',
     "tests_pagamentos"),
    # `test_a_credencial_do_lote_nao_decide`.
    ("quem decide: o lote escreve um descarte ja feito", REV_QUEM_DECIDE,
     'BEFORE INSERT OR UPDATE OF estado, resolvido_por "',
     'BEFORE UPDATE OF estado "',
     "tests_pagamentos"),
    # `test_a_pessoa_vem_da_linha_da_chave`.
    ("quem decide: uma chave de duas pessoas serve", PORTAO,
     '            encontrados.add(partes[0])\n',
     '            encontrados = {partes[0]}\n',
     "tests_pagamentos"),
    # `test_sem_saber_quem_e_a_sessao_nao_abre_nem_escreve`.
    ("quem decide: sem identidade entra", PORTAO,
     '    if perfil in PERFIS_DA_CONSOLA and not _PESSOA.fullmatch(pessoa or ""):\n',
     '    if False:\n',
     "tests_pagamentos"),
    # `test_duas_chaves_da_mesma_pessoa_contam_uma_vez`.
    ("quem decide: uma so pessoa descarta", REV_QUEM_DECIDE,
     'WHERE a.dlq_id = p_dlq_id) < 2 THEN',
     'WHERE a.dlq_id = p_dlq_id) < 1 THEN',
     "tests_pagamentos"),
    # `test_ao_mesmo_tempo`.
    ("quem decide: dois descartes nao esperam um pelo outro", REV_QUEM_DECIDE,
     "WHERE d.id = p_dlq_id AND d.tipo LIKE 'payment.%' FOR UPDATE;",
     "WHERE d.id = p_dlq_id AND d.tipo LIKE 'payment.%';",
     "tests_pagamentos"),
    # `test_cada_decisao_fica_na_cadeia_da_loja_com_quem`.
    ("quem decide: libertar nao deixa rasto", REV_QUEM_DECIDE,
     '_trocar(RETIDO_DECIDIR, A_DECISAO, A_DECISAO + A_AUDITORIA)',
     "_trocar(RETIDO_DECIDIR, A_DECISAO, A_DECISAO + ' ')",
     "tests_pagamentos"),
    # `test_as_aprovacoes_dadas_com_um_nome_escrito_deixam_de_contar`.
    ("quem decide: as aprovacoes antigas contam", REV_QUEM_DECIDE,
     '    _lojas()\n    _sem_os_nomes_escritos()\n',
     '    _lojas()\n',
     "tests_pagamentos"),
    # `test_de_todas_as_lojas_e_so_o_que_e_preciso`.
    ("quem decide: o nome da loja manda no terminal", PORTAO,
     'c if c.isprintable() else "?"',
     'c',
     "tests_pagamentos"),
    # `test_a_pessoa_parada_que_passa_a_dono_para_a_loja`.
    ("paradas: a pessoa parada passa a dono e a loja nao para", REV_PARADAS,
     "FROM platform.contacts k WHERE k.papel = 'dono'\n",
     "FROM platform.contacts k WHERE false\n",
     "tests_pagamentos"),
    # `test_a_mensagem_recusada_nao_paga_depois`.
    ("paradas: a mensagem recusada paga depois", REV_PARADAS,
     "                        AND e.payload->>'mensagem' = v_mensagem) THEN\n",
     "                        AND false) THEN\n",
     "tests_pagamentos"),
    # `test_o_dono_nao_recebe_o_pedido_e_recebe_o_depois_de_levantada`.
    ("paradas: o dono recebe o pedido de confirmar", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "    if confirmacoes_paradas.paradas(cursor):\n",
     "    if False:\n",
     AGR),
    # `test_a_segunda_pessoa_ouve_que_esta_parada`.
    ("paradas: a segunda pessoa ouve como confirmar", "services/agr/src/kamba_agr/tls/segunda_pessoa.py",
     "            resposta = confirmacoes_paradas.PARADAS if paradas else escolhido\n",
     "            resposta = escolhido\n",
     AGR),
    # ------------------------------ KAM-497 (o que esperava pelo dono anterior)
    #
    # `test_a_primeira_dele_nao_fecha_o_pagamento`.
    ("dono novo: a primeira do anterior conta", REV_DONO_NOVO,
     "AND k.papel_mudou_at >= p_dada_at)", "AND false)",
     AGR),
    # `test_perde_o_poder_na_troca_sem_esperar_pelo_lote`.
    ("dono novo: o anterior confirma ate ao lote", REV_DONO_NOVO,
     "pode_segunda_aprovacao = false, ativo = false\n", "pode_segunda_aprovacao = false\n",
     AGR),
    # `test_a_confirmacao_do_antigo_espera_pela_troca_a_meio`.
    ("dono novo: a troca nao tranca", REV_DONO_NOVO,
     "PERFORM pg_advisory_xact_lock(hashtextextended(", "PERFORM (hashtextextended(",
     AGR),
    # `test_recebe_o_aviso_uma_vez_sem_o_valor_e_confirma`.
    ("dono novo: o que espera e de quem se perguntou", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "k.tenant_id = a.tenant_id AND k.contact_id = %s \"", "k.tenant_id = a.tenant_id AND k.contact_id = %s AND a.contact_id = k.contact_id \"",
     AGR),
    # O mesmo: a chave do aviso ao anterior esta gasta.
    ("dono novo: o aviso vai com a chave do anterior", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "                para=_texto(contact_id) if ao_anterior else None,\n", "                para=None,\n",
     AGR),
    # `test_tentar_nao_mexe_no_pagamento_e_a_resposta_diz_quando`.
    ("dono novo: no primeiro dia a tentativa chega a base", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "    if dono_novo.em_espera(cursor, tenant_id, contact_id) is not None:\n", "    if False:\n",
     AGR),
    # `test_o_aviso_espera_com_ele`.
    ("dono novo: no primeiro dia pede-se o que se recusa", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "    if dono_novo.em_espera(cursor, tenant_id) is not None:\n", "    if False:\n",
     AGR),
    # `test_a_segunda_pessoa_nao_da_a_primeira_e_a_cobranca_nao_se_mexe`.
    ("dono novo: a segunda pessoa da a primeira", REV_DONO_NOVO,
     'SO_O_DONO = """IF v_conf.papel <> \'dono\' THEN', 'SO_O_DONO = """IF false THEN',
     AGR),
    # `test_a_segunda_pessoa_nao_da_a_primeira_e_a_cobranca_nao_se_mexe`.
    ("dono novo: a recusa dela devolve a cobranca", REV_DONO_NOVO,
     "WHEN v_motivo = 'sem_confirmador' AND v_conf.contact_id IS NOT NULL", 'WHEN false',
     AGR),
    # `test_um_retido_dela_nao_se_liberta_sem_dono`.
    ("dono novo: liberta-se um retido sem dono", REV_DONO_NOVO,
     "IF v_decisao = 'exige_segunda' AND v_conf.papel <> 'dono' THEN", 'IF false THEN',
     AGR),
    # `test_um_retido_do_antigo_que_volta_a_ser_dono_nao_se_liberta`.
    ("dono novo: o retido do anterior ainda se liberta", REV_DONO_NOVO,
     'OR platform.primeira_anulada(v_retida.actor_contact_id, v_retida.criado_at)', 'OR false',
     AGR),
    # `test_libertar_e_trocar_ao_mesmo_tempo_nao_se_bloqueiam`.
    ("dono novo: libertar tranca depois de ler", REV_DONO_NOVO,
     'PERFORM platform.confirmacoes_suspensas_trancar(NULL);', 'PERFORM 1;',
     AGR),
    # `test_nada_expira_enquanto_ele_espera_e_depois_tem_o_dia_dele`.
    ("dono novo: a cobranca expira na espera", REV_DONO_NOVO,
     "AND k.papel_mudou_at > now() - interval '48 hours'", 'AND false',
     AGR),
    # `test_uma_cobranca_criada_depois_do_dia_nao_e_presa`.
    ("dono novo: a troca prende as cobrancas novas", REV_DONO_NOVO,
     "AND c.criado_at < k.papel_mudou_at + interval '24 hours')", 'AND true)',
     AGR),
    # `test_nada_expira_enquanto_ele_espera_e_depois_tem_o_dia_dele`.
    ("dono novo: o silencio conta na espera", REV_DONO_NOVO,
     "(SELECT max(k.papel_mudou_at) + interval '24 hours' FROM", "(SELECT max(k.papel_mudou_at) - interval '99 days' FROM",
     AGR),
    # `test_nada_expira_enquanto_ele_espera_e_depois_tem_o_dia_dele`.
    ("dono novo: o silencio antigo fecha na espera", REV_DONO_NOVO,
     'make_interval(hours => 24 + p_janela_horas)', 'make_interval(hours => 0)',
     AGR),
    # `test_a_primeira_do_antigo_nao_segura_o_silencio`.
    ("dono novo: a primeira do anterior segura o silencio", REV_DONO_NOVO,
     'E_AINDA_CONTA = " AND NOT platform.primeira_anulada(m.actor_contact_id, m.criado_at)"', 'E_AINDA_CONTA = " AND NOT false"',
     AGR),
    # ------------------------------ KAM-406 (preparacao da encomenda)
    #
    # `test_so_se_da_um_passo_de_cada_vez_e_para_a_frente`.
    ("preparacao: uma pronta volta atras", REV_PREPARACAO,
     "('em_preparacao', 'em_conferencia'), ('em_preparacao', 'pronta'), ('em_conferencia', 'pronta')) THEN",
     "('em_preparacao', 'em_conferencia'), ('em_preparacao', 'pronta'), ('em_conferencia', 'pronta'),"
     " ('pronta', 'em_preparacao')) THEN",
     "tests"),
    # `test_so_se_prepara_a_paga_ou_a_que_se_paga_em_dinheiro`.
    ("preparacao: prepara-se uma por pagar por transferencia", REV_PREPARACAO,
     "AND coalesce(v_meio IN ('numerario_loja', 'numerario_entrega'), false))) THEN",
     "AND true)) THEN",
     "tests"),
    # `test_uma_falta_por_resolver_de_cada_vez_e_prende_a_pronta`.
    ("preparacao: duas faltas por resolver", REV_PREPARACAO,
     "CREATE UNIQUE INDEX order_missing_items_aberta_uq",
     "CREATE INDEX order_missing_items_aberta_uq",
     "tests"),
    ("preparacao: fica pronta com um artigo em falta", REV_PREPARACAO,
     "IF NEW.estado = 'pronta' AND EXISTS (",
     "IF NEW.estado = 'nunca' AND EXISTS (",
     "tests"),
    # `test_a_loja_salta_a_conferencia_por_definicao`.
    ("preparacao: salta-se a conferencia sem a loja o dizer", f"{PREPARACAO}/passos.ts",
     'return conferencia?.valor === false ? null : recusada("conferencia_em_falta");',
     "return conferencia === undefined ? recusada(\"conferencia_em_falta\") : null;",
     "tests_entrada"),
    # `test_concorrente_pronta_espera_pelo_pagamento_a_meio`.
    ("preparacao: o passo nao tranca a encomenda", f"{PREPARACAO}/consultas.ts",
     "   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL\n     FOR SHARE\n",
     "   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL\n",
     "tests_entrada"),
    # `test_parcial_sem_o_evento_o_passo_nao_fica` e o caminho feliz.
    ("preparacao: o passo nao emite", f"{PREPARACAO}/passos.ts",
     '  await avisar(c, depois, "loja");\n',
     "",
     "tests_entrada"),
    # `test_falta_so_responde_o_cliente_da_encomenda`.
    ("preparacao: outro cliente decide a falta", f"{PREPARACAO}/faltas.ts",
     'if (lida === null || String(lida.encomenda["contact_id"]) !== contactId) return',
     "if (lida === null) return",
     "tests_entrada"),
    # `test_falta_seguir_sem_ele_resolve_uma_vez_e_deixa_a_diferenca_a_vista`.
    ("preparacao: um segundo toque troca a escolha", f"{PREPARACAO}/faltas.ts",
     "  if (antes !== null) {\n    return antes === saida ?",
     "  if (antes === \"nunca\") {\n    return antes === saida ?",
     "tests_entrada"),
    # `test_falta_o_cliente_so_ve_as_saidas_que_a_loja_activou`.
    ("preparacao: a definicao da loja nao conta nas saidas", f"{PREPARACAO}/faltas.ts",
     "...(reembolso?.valor === true ?",
     "...(reembolso !== undefined ?",
     "tests_entrada"),
    # `test_falta_em_numerario_nao_oferece_saidas_e_a_loja_resolve`.
    ("preparacao: oferece reembolso a quem ainda nao pagou", f"{PREPARACAO}/faltas.ts",
     '  if (String(encomenda["estado_da_encomenda"] ?? encomenda["estado"]) !== "paga") return [];\n',
     "",
     "tests_entrada"),
    # `test_o_que_a_leitura_ja_nao_confirma_cala_se`.
    ("preparacao: o aviso de um passo que ja passou sai", PREPARACAO_NO_AGR,
     "        or (EM_PREPARACAO if lida.estado == EM_CONFERENCIA else lida.estado) != preparacao\n",
     "",
     AGR_UNIT),
    # `test_pronta_por_pagar_diz_como_se_paga`.
    ("preparacao: pronta por pagar nao diz como se paga", PREPARACAO_NO_AGR,
     "    if estado_da_encomenda not in _POR_PAGAR:\n",
     "    if estado_da_encomenda:\n",
     AGR_UNIT),
    # `test_uma_recusa_ou_uma_avaria_nunca_diz_que_ficou_registado`.
    ("preparacao: uma saida que se desligou da-se por registada", "services/agr/src/kamba_agr/verticais/vendedor/encomendas.py",
     'recusa = "ja_resolvida" if motivo == "falta_ja_resolvida" else "saida_indisponivel"',
     'recusa = "ja_resolvida" if motivo == "falta_ja_resolvida" else "segue_sem_ele"',
     AGR_UNIT),
    # `test_a_escolha_do_cliente_fica_quando_a_loja_resolve_de_outra_forma` e o `diz_se_por_inteiro`.
    ("preparacao: a escolha do cliente diz outra coisa do que se fez", REV_PREPARACAO,
     "AND (resolucao IS NOT DISTINCT FROM escolha OR resolucao IS NOT DISTINCT FROM 'loja_resolveu')),",
     "),",
     "tests"),
    # `test_parcial_uma_preparacao_que_falha_nao_desfaz_o_pagamento`.
    ("preparacao: uma avaria dela desfaz o pagamento", "services/com/src/payments/efeito.ts",
     "        deps.preparacaoFalhou?.();\n",
     "        throw new Error(\"preparacao\");\n",
     "tests_entrada"),
    # `test_falta_de_uma_parte_cotada_nao_oferece_seguir_sem_ela`.
    ("preparacao: uma parte cotada segue sem valor", f"{PREPARACAO}/faltas.ts",
     " && !emFalta.some(semValor)",
     "",
     "tests_entrada"),
    # `test_falta_seguir_sem_ele_resolve_uma_vez_e_deixa_a_diferenca_a_vista`.
    ("preparacao: devolve-se um valor que a loja nao viu", f"{PREPARACAO}/faltas.ts",
     '  if (falta !== valorMinor) return recusada("diferenca_mudou");\n',
     "",
     "tests_entrada"),
    # `test_com_a_janela_fechada_a_conversa_nao_se_passa_as_escuras`.
    ("preparacao: com a janela fechada a conversa passa as escuras", "services/agr/src/kamba_agr/eventos/consumo.py",
     "if conversa is not None and conversa.janela_fechada:",
     "if conversa is None:",
     AGR_UNIT),
    # ------------------------------ KAM-408 (a saida e a entrega)
    #
    # `test_por_pagar_so_sai_em_numerario_na_entrega`.
    ("saida para entrega: por pagar sai em qualquer meio", REV_SAIDA,
     "AND coalesce(v_meio = 'numerario_entrega', false) AND v_modo = 'entrega';",
     "AND v_modo = 'entrega';",
     "tests"),
    # `test_a_cobranca_nao_expira_enquanto_a_entrega_esta_em_curso`.
    ("saida para entrega: a cobranca expira com o estafeta a caminho", REV_SAIDA,
     "            IF platform.entrega_em_curso(NEW.tenant_id, NEW.order_id) THEN",
     "            IF false THEN",
     "tests"),
    # `test_a_caminho_a_encomenda_nao_se_cancela_nao_expira_nem_muda_de_meio`.
    ("saida para entrega: a encomenda expira com o estafeta a caminho", REV_SAIDA,
     "NEW.estado IN ('cancelada', 'expirada') AND NEW.estado <> OLD.estado",
     "NEW.estado IN ('cancelada') AND NEW.estado <> OLD.estado",
     "tests"),
    # `test_uma_falhada_espera_tres_dias_ou_pelo_dia_combinado`.
    ("saida para entrega: o dia combinado nao segura a cobranca", REV_SAIDA,
     "                        OR d.nova_data >= (now() AT TIME ZONE 'Africa/Luanda')::date))))",
     "                        ))))",
     "tests"),
    # `test_concorrente_um_cancelamento_pedido_trava_a_saida`.
    ("saida para entrega: sai com um cancelamento por decidir", f"{SAIDA_NO_COM}/marcar.ts",
     '  if (sai && (o["cancelamento_pedido"] ?? null) !== null) return "cancelamento_pedido";\n',
     "",
     "tests_entrada"),
    # `test_com_a_cobranca_fechada_nao_sai`.
    ("saida para entrega: sai com a cobranca fechada", f"{SAIDA_NO_COM}/marcar.ts",
     'return sai && !COBRANCA_VIVA.includes(o["cobranca_estado"]) ? "cobranca_fechada" : null;',
     "return null;",
     "tests_entrada"),
    # `test_concorrente_a_cobranca_que_expira_a_meio_trava_a_saida`.
    ("saida para entrega: a cobranca le-se antes da tranca", f"{SAIDA_NO_COM}/marcar.ts",
     "  await e.repo.noTenant(SQL_TRANCAR_ENCOMENDA, [orderId]);\n",
     "",
     "tests_entrada"),
    # `test_quem_mudou_de_meio_depois_da_falha_ja_nao_segura_a_cobranca`.
    ("saida para entrega: qualquer meio segura a cobranca de uma falhada", REV_SAIDA,
     "(o.meio_pagamento = 'numerario_entrega'",
     "(true",
     "tests"),
    # `test_o_contacto_ve_se_ate_entregar_e_volta_com_a_correccao`.
    ("saida para entrega: entregue e por pagar o contacto continua a vista", "services/com/src/orders/consultas.ts",
     "\n           AND NOT EXISTS (SELECT 1 FROM platform.order_deliveries d WHERE d.tenant_id = ${o}.tenant_id "
     "AND d.order_id = ${o}.id AND d.estado = 'entregue'))`;",
     ")`;",
     "tests_entrada"),
    # `test_por_pagar_uma_entregue_corrige_se_sem_dizer_ao_cliente_e_volta_a_sair`.
    ("saida para entrega: a correccao diz ao cliente que nao estava ninguem", f"{SAIDA_NO_COM}/marcar.ts",
     'if (antes?.estado !== "entregue") {',
     "if (antes !== undefined) {",
     "tests_entrada"),
    # `test_uma_entregue_so_se_corrige_por_pagar`.
    ("saida para entrega: uma entregue e paga volta atras", REV_SAIDA,
     "NEW.estado = 'falhada' AND NEW.nova_data IS NULL AND v_por_pagar)",
     "NEW.estado = 'falhada' AND NEW.nova_data IS NULL)",
     "tests"),
    # `test_numerario_sai_por_pagar_e_o_dinheiro_a_porta_fecha_a_venda`.
    ("saida para entrega: o dinheiro a porta nao fecha a encomenda", f"{SAIDA_NO_COM}/marcar.ts",
     '  if (estado === "falhada") return;\n',
     '  if (estado !== "em_transito") return;\n',
     "tests_entrada"),
    # `test_a_segunda_falha_vai_para_a_loja_que_pode_devolver`.
    ("saida para entrega: a segunda falha volta a oferecer dias", f"{SAIDA_NO_COM}/reagendar.ts",
     '  Number(entrega["falhas"]) < FALHAS_ATE_AO_COLEGA &&\n',
     "",
     "tests_entrada"),
    # `test_falha_o_cliente_escolhe_o_dia_e_volta_a_sair`.
    ("saida para entrega: um segundo toque diz que mudou o dia", f"{SAIDA_NO_COM}/reagendar.ts",
     "    return ja.dia === dia && ja.periodo === periodo\n",
     "    return ja.dia !== \"\"\n",
     "tests_entrada"),
    # `test_o_que_a_leitura_ja_nao_confirma_cala_se`.
    ("saida para entrega: um aviso que ja nao vale sai", SAIDA_NO_AGR,
     "if lida is None or lida.version != version or not",
     "if lida is None or not",
     AGR_UNIT),
    # `test_uma_recusa_ou_uma_avaria_nunca_diz_que_ficou_combinado`.
    ("saida para entrega: uma recusa diz que ficou combinado", SAIDA_NO_AGR,
     'dizer["combinado" if resposta.motivo is None else "ja_combinado"]',
     'dizer["combinado"]',
     AGR_UNIT),
    # `test_por_escrito_so_um_dia`.
    ("saida para entrega: boa tarde passa a ser um dia", SAIDA_NO_AGR,
     'r"(?:(?:ola|ok|',
     'r"(?:(?:boa|ola|ok|',
     AGR_UNIT),
    # `test_diz_que_ja_saiu_ou_se_entregou_e_oferece_o_colega`.
    ("saida para entrega: por pagar e a caminho nao se diz que ja saiu", CANCELAR_NO_AGR,
     'saiu = encomenda.entrega == EM_TRANSITO or encomenda.estado == "em_entrega"',
     'saiu = encomenda.estado == "em_entrega"',
     AGR_UNIT),
    # ------------------------------ KAM-432 (a loja aceita a encomenda)
    #
    # `test_so_tem_o_instante_a_que_a_loja_aceitou`.
    ('aprovacao: uma recusada com hora de aceitacao', REV_CONFIRMACAO_DO_DONO,
     "CHECK (confirmacao_dono_at IS NULL OR confirmacao_dono = 'confirmada')",
     "CHECK (confirmacao_dono_at IS NULL OR confirmacao_dono <> 'nao_aplicavel')",
     "tests"),
    # `test_recusa_se_ha_uma_encomenda_com_o_prazo_da_loja`.
    ('aprovacao: a descida perde o prazo', REV_CONFIRMACAO_DO_DONO,
     '    if encomendas or auditadas:\n',
     '    if auditadas:\n',
     "tests"),
    # `test_a_encomenda_que_a_loja_aceitou_cobra_se_desde_a_aceitacao`.
    ('aprovacao: o servico de pagamentos nao le quando a loja aceitou', REV_CONFIRMACAO_DO_DONO,
     '    op.execute(f"GRANT SELECT (confirmacao_dono_at) ON {ENCOMENDAS} TO kamba_pay_encomendas")\n',
     '',
     "tests_pagamentos"),
    # `test_com_a_flag_desligada_nada_muda` corre o inverso; aqui, a criacao inteira caia com 500.
    ('aprovacao: a definicao le-se pela porta que recusa leituras', f"{APROVACAO_NO_COM}/prazo.ts",
     'lerDefinicoes(leitor(e), ',
     'lerDefinicoes((e as Encomendas).emitir, ',
     "tests_entrada"),
    # `test_a_loja_que_nao_escolheu_vende_como_antes`.
    ('aprovacao: a loja que nao escolheu tambem espera', f"{APROVACAO_NO_COM}/prazo.ts",
     'aprovar?.valor !== true) return null;',
     'aprovar === undefined) return null;',
     "tests_entrada"),
    # `test_aceite_reserva_e_deixa_cobrar_uma_so_vez`.
    ('aprovacao: aceite sem deixar cobrar', f"{APROVACAO_NO_COM}/decidir.ts",
     '  await emitir(e.emitir, e.ctx.tenantId, { ...EMISSOES.aceite, orderId, payload: payloadDeAceitePelaLoja(orderId) });\n',
     '',
     "tests_entrada"),
    # `test_o_telefone_e_o_painel_ao_mesmo_tempo_so_um_decide`: a segunda resposta passava por cima.
    ('aprovacao: a segunda resposta vale', f"{APROVACAO_NO_COM}/decidir.ts",
     """  const espera = linha["estado"] === "criada" && linha["confirmacao_dono"] === "pendente";""",
     """  const espera = linha["estado"] === "criada";""",
     "tests_entrada"),
    # `test_aceite_sem_stock_cancela_e_nao_cobra`.
    ('aprovacao: aceite sem stock cobra-se', f"{APROVACAO_NO_COM}/decidir.ts",
     '  if (reservar && !(await reservou(e, orderId, linha))) {',
     '  if (reservar && !(await reservou(e, orderId, linha)) && false) {',
     "tests_entrada"),
    # `test_so_o_dono_desta_loja_responde`.
    ('aprovacao: qualquer cliente aceita pela loja', f"{APROVACAO_NO_COM}/consultas.ts",
     "contact_id = $2 AND papel = 'dono' AND",
     "contact_id = $2 AND",
     "tests_entrada"),
    # `test_a_que_traz_o_prazo_da_loja_acaba_nesse_e_nao_nos_quinze_minutos`.
    ('aprovacao: o prazo da loja nao conta', "services/com/src/orders/consultas.ts",
     'coalesce(confirmacao_dono_ate, atualizado_at + make_interval(mins => $1)) AS ate',
     'atualizado_at + make_interval(mins => $1) AS ate',
     "tests_encomendas"),
    # `test_a_que_a_loja_aceitou_conta_da_aceitacao`.
    ('aprovacao: aceite tarde, cancela-se logo', "services/com/src/orders/consultas.ts",
     'coalesce(o.confirmacao_dono_at, o.criado_at) <= $1',
     'o.criado_at <= $1',
     "tests_encomendas"),
    # `test_nao_espera_pelo_dono_que_responde_a_um_cliente`.
    ('aprovacao: o pedido espera pelo dono ocupado', "services/agr/src/kamba_agr/eventos/ao_dono.py",
     "AND estado = 'criada' AND confirmacao_dono = 'pendente'\n     AND confirmacao_dono_ate IS NOT NULL",
     "AND estado = 'criada' AND confirmacao_dono = 'x'\n     AND confirmacao_dono_ate IS NOT NULL",
     "tests_agr"),
    # Um «aceitar» com mais alguma coisa nao responde por ninguem.
    ('aprovacao: uma frase com «aceitar» no meio aceita', APROVACAO_NO_AGR,
     'achada = _ESCRITA.fullmatch(_limpo(texto))',
     'achada = _ESCRITA.search(_limpo(texto))',
     AGR_UNIT),
    # `test_o_prazo_de_pagar_conta_do_mesmo_instante_que_a_reserva`: com 72 horas, nada se cobrava.
    ('aprovacao: a hora da aceitacao nao e a da reserva', f"{APROVACAO_NO_COM}/consultas.ts",
     "confirmacao_dono_at = now(), atualizado_at",
     "confirmacao_dono_at = clock_timestamp(), atualizado_at",
     "tests_entrada"),
    # `test_so_se_corrige_depois_de_aceite`.
    ('aprovacao: corrige-se a que ainda espera pela loja', "services/com/src/gestao/encomenda.ts",
     '(l["confirmacao_dono"] === "pendente" ? "por_aceitar" : null)',
     '(l["confirmacao_dono"] === "x" ? "por_aceitar" : null)',
     "tests_entrada"),
    # O segundo toque nao diz que aceitou agora.
    ('aprovacao: o segundo toque diz que ficou aceite agora', APROVACAO_NO_AGR,
     'resposta.desfecho if resposta.mudou else',
     'resposta.desfecho if True else',
     AGR_UNIT),
    # ------------------------------ KAM-411 (painel de gestao)
    #
    # `test_uma_proposta_de_cada_vez_e_outra_depois_de_resolvida`.
    ('gestao: duas propostas abertas', REV_GESTAO,
     'CREATE UNIQUE INDEX order_corrections_aberta_uq',
     'CREATE INDEX order_corrections_aberta_uq',
     "tests"),
    # `test_cada_tipo_diz_se_por_inteiro`.
    ('gestao: um reembolso sem valor', REV_GESTAO,
     "estado = 'pedida' AND num_nonnulls(valor_minor, pedido_evento_id) = 2",
     "estado = 'pedida'",
     "tests"),
    # `test_a_loja_do_lado_nao_le_nem_escreve`.
    ('gestao: outra loja le as correccoes', REV_GESTAO,
     '    rls.enable_tenant_rls("order_corrections")\n',
     '',
     "tests"),
    # `test_recusa_se_ha_o_que_so_ela_explica`.
    ('gestao: a descida perde as correccoes', REV_GESTAO,
     '    if correccoes or prolongadas or auditadas:\n',
     '    if prolongadas or auditadas:\n',
     "tests"),
    # `test_o_pedido_repetido_nao_devolve_nem_prolonga_duas_vezes`.
    ('gestao: o pedido repetido devolve duas vezes', f"{GESTAO_NO_COM}/correccoes.ts",
     '  if (maximoMinor !== visto) return { feito: false, motivo: "mudou" };\n',
     '',
     "tests_entrada"),
    # `test_a_falta_e_a_devolucao_juntas_nunca_passam_do_que_se_pagou`.
    ('gestao: segue-se sem o artigo com tudo ja devolvido', "services/com/src/preparacao/faltas.ts",
     '!emFalta.some(semValor) && cabe ?',
     '!emFalta.some(semValor) ?',
     "tests_entrada"),
    # `test_a_falta_e_a_devolucao_juntas_nunca_passam_do_que_se_pagou`.
    ('gestao: a falta por resolver nao conta no maximo', f"{GESTAO_NO_COM}/consultas.ts",
     "AND m.resolucao IS DISTINCT FROM 'loja_resolveu'), 0)",
     "AND m.resolucao = 'seguir_sem_ele'), 0)",
     "tests_entrada"),
    # `test_quem_cancela_ve_a_parte_que_ja_mandou_devolver`.
    ('gestao: quem cancela nao ve a parte por devolver', "services/com/src/orders/consultas.ts",
     '`(${devolvidoEmFaltas(o)} + ${devolucoesPedidas(o)})`',
     '`(${devolvidoEmFaltas(o)})`',
     "tests_entrada"),
    # `test_o_prazo_dado_nao_passa_para_uma_referencia`.
    ('gestao: o prazo dado passa para uma referencia', "services/com/src/payments/referencia_ao_cliente.ts",
     "greatest(c.valid_until, CASE WHEN c.provider = 'manual' THEN o.prolongada_ate END)",
     "greatest(c.valid_until, o.prolongada_ate)",
     "tests_entrada"),
    # `test_uma_opcao_que_saiu_da_venda_diz_se_a_loja_antes_de_propor`.
    ('gestao: propoe-se com uma opcao que saiu da venda', f"{GESTAO_NO_COM}/proposta.ts",
     '    if (oferta?.["reservavel"] !== true) return { motivo: "artigo_indisponivel", sku };\n',
     '    if (oferta === undefined) return { motivo: "artigo_indisponivel", sku };\n',
     "tests_entrada"),
    # `test_manter_um_pedido_que_ja_fechou_nao_diz_que_fica_como_estava`.
    ('gestao: manter um pedido ja fechado diz que ficou', f"{GESTAO_NO_COM}/correccoes.ts",
     '  if (!aceite && !fechada) {',
     '  if (!aceite) {',
     "tests_entrada"),
    # `test_responder_por_escrito_mostra_os_botoes_outra_vez`.
    ('gestao: «nao quero» a mudanca larga o carrinho', "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     '            and respondeu_a_correccao([o.id for o in aberta.opcoes], frase_limpa(texto_do_turno))\n',
     '            and False\n',
     AGR_UNIT),
    # `test_quem_diz_que_pagou_nao_ouve_a_pergunta`.
    ('gestao: pergunta-se pela mudanca a quem diz que pagou', "services/agr/src/kamba_agr/verticais/vendedor/encomendas.py",
     '    if lida.correccao is not None and not pagou:\n',
     '    if lida.correccao is not None:\n',
     AGR_UNIT),
    # `test_libertar_cancela_devolve_o_stock_e_fica_auditado`.
    ('gestao: libertar deixa o stock preso', f"{GESTAO_NO_COM}/encomenda.ts",
     '    orderId,\n    "cancelada",\n  );',
     '    "00000000-0000-4000-8000-000000000000",\n    "cancelada",\n  );',
     "tests_entrada"),
    # `test_com_o_pagamento_a_caminho_ou_feito_nao_se_liberta`.
    ('gestao: liberta-se com dinheiro recebido', f"{GESTAO_NO_COM}/encomenda.ts",
     'return l["cobranca_com_recebido"] === true ? "com_recebido" : null;',
     'return null;',
     "tests_entrada"),
    # `test_prolongar_para_nas_72_horas_desde_a_reserva`.
    ('gestao: prolonga-se para la das 72 horas', f"{GESTAO_NO_COM}/reservas.ts",
     'new Date(Math.min(desde + horas * HORA_MS, limite.getTime()))',
     'new Date(desde + horas * HORA_MS)',
     "tests_entrada"),
    # `test_a_referencia_e_a_que_ainda_nao_tem_cobranca_nao_se_prolongam`.
    ('gestao: prolonga-se uma referencia', f"{GESTAO_NO_COM}/encomenda.ts",
     '  if (l["cobranca_provider"] !== PROVIDER_MANUAL) return "por_referencia";\n',
     '',
     "tests_entrada"),
    # `test_prolongar_da_mais_horas_a_reserva_e_ao_pagamento`.
    ('gestao: prolongar nao se audita', f"{GESTAO_NO_COM}/reservas.ts",
     '  await auditar(e, "reservation.extend", orderId, [ate.toISOString()]);\n',
     '',
     "tests_entrada"),
    # `test_uma_proposta_de_cada_vez_e_a_retirada_ja_nao_vale`.
    ('gestao: aceita-se uma proposta retirada', f"{GESTAO_NO_COM}/correccoes.ts",
     '  if (estado !== "proposta") return { feito: false, motivo: "ja_nao_vale", numeroPublico };\n',
     '',
     "tests_entrada"),
    # `test_a_proposta_e_do_cliente_da_encomenda`.
    ('gestao: outro cliente aceita a mudanca', f"{GESTAO_NO_COM}/consultas.ts",
     'coalesce($3::uuid, ${contactoVigente("o")})',
     'coalesce(${contactoVigente("o")}, $3::uuid)',
     "tests_entrada"),
    # `test_um_preco_combinado_so_vale_para_a_quantidade_dele`.
    ('gestao: o preco combinado serve outra quantidade', f"{GESTAO_NO_COM}/proposta.ts",
     'if (qty !== havia && semPrecoUnico)',
     'if (qty < 0)',
     "tests_entrada"),
    # `test_o_artigo_que_se_esgotou_entretanto_deixa_tudo_como_estava`.
    ('gestao: sem stock a encomenda antiga perde-se', f"{GESTAO_NO_COM}/correccoes.ts",
     '      await e.emitir.query(SQL_DESFAZER_CRIACAO);\n',
     '',
     "tests_entrada"),
    # `test_a_entrega_muda_de_zona_e_leva_a_morada`.
    ('gestao: a morada fica na encomenda antiga', f"{GESTAO_NO_COM}/correccoes.ts",
     '  if (entregaModo === "entrega") await e.repo.noTenant(SQL_PASSAR_A_MORADA, [antigaId, nova.orderId]);\n',
     '',
     "tests_entrada"),
    # `test_depois_de_paga_so_se_devolve_uma_parte`.
    ('gestao: devolve-se mais do que se pagou', f"{GESTAO_NO_COM}/correccoes.ts",
     'BigInt(String(ja?.["a_devolver"] ?? 0))',
     '0n * BigInt(String(ja?.["a_devolver"] ?? 0))',
     "tests_entrada"),
    # `test_as_perdidas_e_os_carrinhos_parados`.
    ('gestao: a corrigida conta como venda perdida', f"{GESTAO_NO_COM}/consultas.ts",
     "l.causa <> 'correccao_aceite' AND ",
     '',
     "tests_entrada"),
    # `test_a_ficha_do_cliente_le_se_auditada_e_sem_mais_do_que_ele_deu`.
    ('gestao: a loja le o motivo sensivel de uma passagem', f"{GESTAO_NO_COM}/listas.ts",
     'MOTIVOS_DA_FICHA.find((m) => m === l["motivo"]) ?? "outro"',
     'String(l["motivo"])',
     "tests_entrada"),
    # `test_a_ficha_do_cliente_le_se_auditada_e_sem_mais_do_que_ele_deu`.
    ('gestao: a ficha abre-se sem auditoria', f"{GESTAO_NO_COM}/index.ts",
     '        await auditar(e, "customer.record_view", orderId.toLowerCase());\n',
     '',
     "tests_entrada"),
    # `test_o_que_ja_nao_se_pode_aceitar_cala_se`.
    ('gestao: pergunta-se por uma proposta trocada', CORRECCAO_NO_AGR,
     '        or correccao.correccao_id != str(correccao_id).lower()\n',
     '',
     AGR_UNIT),
    # `test_uma_proposta_que_nao_se_le_inteira_nao_se_mostra`.
    ('gestao: a proposta mostra-se a que falta um artigo', CORRECCAO_NO_AGR,
     '    if None in linhas:\n        return None\n',
     '',
     AGR_UNIT),
    # `test_uma_recusa_ou_uma_avaria_nunca_diz_que_esta_feito`.
    ('gestao: uma recusa diz que ficou feito', CORRECCAO_NO_AGR,
     '    if resposta.motivo is None:\n        frase =',
     '    if True:\n        frase =',
     AGR_UNIT),
    # `test_outro_assunto_nao_e_uma_resposta`.
    ('gestao: qualquer frase volta a perguntar', CORRECCAO_NO_AGR,
     '_DIZ_QUE_SIM_OU_NAO.fullmatch(frase) is not None',
     'True',
     AGR_UNIT),
    # `test_uma_mudanca_trocada_por_outra_so_pergunta_pela_ultima`.
    ('gestao: a mudanca cala o pronto', "services/agr/src/kamba_agr/eventos/guardados.py",
     '        return str(excepcao_de(aviso))  #',
     '        return "pedido"  #',
     AGR_UNIT),
    # `test_a_cancelada_pela_regra_desconta_o_que_ja_se_devolveu`.
    ('gestao: o dono desconta o que nao devolveu', "services/agr/src/kamba_agr/eventos/ao_dono.py",
     "                        AND d.desfecho = 'engano'))",
     "                        AND false))",
     "tests_agr"),
    # ------------------------------ KAM-399 (cancelar uma encomenda)
    #
    # `test_um_por_decidir_de_cada_vez_e_outro_depois_da_recusa`.
    ("cancelar a encomenda: dois pedidos por decidir", REV_CANCELAMENTO,
     "CREATE UNIQUE INDEX order_cancel_requests_aberto_uq",
     "CREATE INDEX order_cancel_requests_aberto_uq",
     "tests"),
    # `test_a_decisao_diz_se_por_inteiro`.
    ("cancelar a encomenda: uma decisao sem quem a tomou", REV_CANCELAMENTO,
     "CHECK ((decisao IS NULL) = (decidido_at IS NULL) AND (decisao IS NULL) = (decidido_por IS NULL)),",
     "CHECK (true),",
     "tests"),
    # `test_a_encomenda_de_outro_cliente_nao_existe`.
    ("cancelar a encomenda: outro cliente cancela-a", f"{CANCELAMENTO_NO_COM}/consultas.ts",
     '${contactoVigente("o")} = $3::uuid AND o.deleted_at IS NULL',
     "$3::uuid IS NOT NULL AND o.deleted_at IS NULL",
     "tests_entrada"),
    # `test_quem_cancela_espera_por_quem_ja_ia_a_meio`.
    ("cancelar a encomenda: nao se tranca", f"{CANCELAMENTO_NO_COM}/consultas.ts",
     "${contactoVigente(\"o\")} = $3::uuid AND o.deleted_at IS NULL\n     FOR UPDATE OF o\n",
     "${contactoVigente(\"o\")} = $3::uuid AND o.deleted_at IS NULL\n",
     "tests_entrada"),
    # `test_por_pagar_cancela_se_e_a_reserva_volta`.
    ("cancelar a encomenda: a reserva fica presa", f"{CANCELAMENTO_NO_COM}/cancelar.ts",
     "      orderId,\n      \"cancelada\",\n    );",
     "      \"00000000-0000-4000-8000-000000000000\",\n      \"cancelada\",\n    );",
     "tests_entrada"),
    # `test_a_regra_da_loja_aceita_ate_estar_em_preparacao`.
    ("cancelar a encomenda: a regra da loja aceita uma ja pronta", f"{CANCELAMENTO_NO_COM}/cancelar.ts",
     '  if ((preparacao ?? "em_preparacao") !== "em_preparacao") return false;\n',
     "",
     "tests_entrada"),
    # `test_a_paga_espera_pela_loja_que_aceita_e_abre_a_devolucao`.
    ("cancelar a encomenda: a paga cancela-se sem a loja", f"{CANCELAMENTO_NO_COM}/cancelar.ts",
     "return regra?.valor === true;",
     "return regra !== undefined;",
     "tests_entrada"),
    # `test_a_loja_que_recusa_deixa_a_encomenda_como_estava`.
    ("cancelar a encomenda: a recusa da loja tambem reembolsa", f"{CANCELAMENTO_NO_COM}/decidir.ts",
     "  if (aceite && !emReembolso) {",
     "  if (!emReembolso) {",
     "tests_entrada"),
    # `test_o_sim_so_vale_logo_a_seguir_a_pergunta`.
    # `test_nenhum_destes_ids_chega_ao_modelo`.
    ("cancelar a encomenda: o modelo passa a poder escolher qual", AG_ESCOLHAS,
     "startswith((PREFIXO_DE_RETIRAR, PREFIXO_DE_PAGO, PREFIXO_DE_DESISTIR))",
     "startswith((PREFIXO_DE_RETIRAR, PREFIXO_DE_PAGO))",
     AGR_UNIT),
    # `test_so_ouve_o_que_o_cliente_fez`.
    ("cancelar a encomenda: o dono ouve o que ele proprio cancelou", "services/agr/src/kamba_agr/eventos/handlers.py",
     "    return campo is None or envelope.payload.get(campo) in motivos",
     "    return campo is None or campo in envelope.payload",
     AGR_UNIT),
    ("cancelar a encomenda: um sim solto cancela", CANCELAR_NO_AGR,
     "    perguntado = pedido_da_pergunta(_ultima_resposta(estado))\n    if perguntado is None:\n        return None\n",
     "    perguntado = pedido_da_pergunta(_ultima_resposta(estado)) or \"AAAAAAAA\"\n",
     AGR_UNIT),
    # `test_cancelar_outra_vez_volta_a_perguntar`.
    ("cancelar a encomenda: cancelar escrito duas vezes confirma", CANCELAR_NO_AGR,
     '    r"|quero(?: sim| mesmo)*',
     '    r"|cancelar|quero(?: sim| mesmo)*',
     AGR_UNIT),
    # `test_querer_o_pedido_nao_o_cancela`.
    ("cancelar a encomenda: sim, quero o pedido cancela-o", CANCELAR_NO_AGR,
     "isso|mesmo|pode|podem))*\"",
     "isso|mesmo|pode|podem|o|a|pedido|encomenda))*\"",
     AGR_UNIT),
    # `test_o_sim_a_outra_mensagem_volta_a_perguntar`.
    ("cancelar a encomenda: o sim a outra mensagem cancela", CANCELAR_NO_AGR,
     '    return f"{PREFIXO_DE_DESISTIR}{numero}" if escrito.startswith(PREFIXO_DO_SIM) else None\n',
     "    return escrito\n",
     AGR_UNIT),
    # `test_a_recusa_de_cancelar_nao_apaga_o_pronto`.
    ("cancelar a encomenda: a resposta da loja apaga o aviso de pronta", "services/agr/src/kamba_agr/eventos/guardados.py",
     '        return "cancelamento"  #',
     '        return "pedido"  #',
     AGR_UNIT),
    # `test_a_ultima_resposta_e_a_ultima_que_saiu_com_ou_sem_botoes`.
    ("cancelar a encomenda: o sim a um colega conta como a pergunta", "services/agr/src/kamba_agr/opcoes_abertas.py",
     '    "AND coalesce(c.last_human_activity_at < r.criado_at, true) "\n',
     "",
     "tests_agr"),
    # `test_a_cancelada_pela_regra_desconta_o_que_ja_se_devolveu`.
    ("cancelar a encomenda: a loja devolve duas vezes a mesma parte", "services/agr/src/kamba_agr/eventos/ao_dono.py",
     "             AND m.devolvida_at IS NOT NULL)\n",
     "             AND m.devolvida_at IS NULL)\n",
     "tests_agr"),
    # `test_a_cobranca_diz_se_foi_a_encomenda_que_se_cancelou`.
    ("cancelar a encomenda: pagar depois de cancelar nao se devolve", "services/pay/src/sql.ts",
     "o.estado = 'cancelada') AS encomenda_cancelada",
     "o.estado = 'expirada') AS encomenda_cancelada",
     "tests_pagamentos"),
    # `test_a_regra_ligada_com_um_pedido_por_decidir_fecha_o`.
    ("cancelar a encomenda: a regra deixa o pedido aberto", f"{CANCELAMENTO_NO_COM}/consultas.ts",
     "   WHERE tenant_id = $1 AND order_id = $2 AND decisao IS NULL\n  RETURNING id\n",
     "   WHERE tenant_id = $1 AND order_id = $2 AND decisao IS NOT NULL\n  RETURNING id\n",
     "tests_entrada"),
    # `test_recusar_uma_que_ja_se_reembolsa_nao_se_grava`.
    ("cancelar a encomenda: recusa-se uma que ja se devolve", f"{CANCELAMENTO_NO_COM}/decidir.ts",
     '  if (!aceite && emReembolso) return { feito: false, motivo: "ja_em_reembolso" };\n',
     "",
     "tests_entrada"),
    # `test_sem_resposta_do_com_nao_diz_que_cancelou`.
    ("cancelar a encomenda: sem resposta diz que nao leu, e nao que nao sabe", CANCELAR_NO_AGR,
     'TEXTOS["cancelar_por_confirmar" if sim else "cancelar_por_ler"]',
     'TEXTOS["cancelar_por_ler"]',
     AGR_UNIT),
    # `test_quem_larga_o_carrinho_nao_e_perguntado_pela_encomenda`.
    ("cancelar a encomenda: quem larga o carrinho e perguntado por ela", CANCELAR_NO_AGR,
     "    uma = cancelaveis[0]\n    if largou:\n",
     "    uma = cancelaveis[0]\n    if False:\n",
     AGR_UNIT),
    # `test_uma_decisao_que_a_encomenda_ja_nao_confirma_cala_se`.
    ("cancelar a encomenda: a decisao que ja nao vale sai", "services/agr/src/kamba_agr/eventos/handlers.py",
     "        if encomenda.estado not in _AINDA_DECIDIDO.get(decisao, (encomenda.estado,)) or not encomenda.numero_publico:\n",
     "        if not encomenda.numero_publico:\n",
     AGR_UNIT),
    # `test_o_pedido_que_a_loja_ja_decidiu_cala_se`.
    ("cancelar a encomenda: o dono ouve um pedido que ja decidiu", "services/agr/src/kamba_agr/eventos/ao_dono.py",
     "    if ha_pedido and decisao is None and encomenda.estado not in CAIDAS:\n",
     "    if ha_pedido and encomenda.estado not in CAIDAS:\n",
     "tests_agr"),
    # ------------------------------ KAM-410 (painel do dia)
    #
    # `test_o_dia_comeca_a_meia_noite_de_luanda`.
    ("painel do dia: o dia comeca a meia-noite de UTC", f"{DIA_NO_COM}/index.ts",
     "const DESVIO_DE_LUANDA_MS = 3_600_000;",
     "const DESVIO_DE_LUANDA_MS = 0;",
     "tests_entrada"),
    # `test_se_nao_cabem_todas_ficam_de_fora_as_prontas`.
    ("painel do dia: a fila corta as que estao por fazer", f"{DIA_NO_COM}/consultas.ts",
     "     ORDER BY por_ultimo, o.criado_at, o.id\n",
     "     ORDER BY o.criado_at, o.id\n",
     "tests_entrada"),
    # KAM-408, os tres que se seguem: `test_o_que_saiu_fica_ate_a_loja_dizer_como_correu`.
    ("painel do dia: a que mudou de meio depois de falhar espera pela loja", f"{DIA_NO_COM}/consultas.ts",
     "OR (d.order_id IS NOT NULL AND (${A_PREPARAR} OR o.estado IN ('em_entrega', 'entrega_falhada')))",
     "OR d.order_id IS NOT NULL",
     "tests_entrada"),
    ("painel do dia: a que saiu por pagar desaparece", f"{DIA_NO_COM}/consultas.ts",
     "(d.order_id IS NOT NULL AND (${A_PREPARAR} OR o.estado IN",
     "(d.order_id IS NOT NULL AND (o.estado IN",
     "tests_entrada"),
    ("painel do dia: com a entrega desligada le-se na mesma", f"{DIA_NO_COM}/consultas.ts",
     " AND $5::boolean\n",
     " AND ($5::boolean OR true)\n",
     "tests_entrada"),
    # `test_se_nao_cabem_todas_a_falhada_e_a_atrasada_ficam`.
    ("painel do dia: a que se atrasou na rua e a primeira a sair", f"{DIA_NO_COM}/consultas.ts",
     "(d.estado = 'em_transito' AND d.prazo_at >= now()) IS TRUE",
     "d.estado = 'em_transito'",
     "tests_entrada"),
    # `test_a_recusa_fecha_a_ronda_e_a_declaracao_nova_abre_outra`.
    ("painel do dia: espera pela segunda pessoa de uma ronda fechada", f"{DIA_NO_COM}/consultas.ts",
     "r.fase = 'declaracao_cliente' OR ",
     "",
     "tests_entrada"),
    # `test_retido_por_um_limite_espera_pela_kamba_e_em_dinheiro_pelo_dono`.
    ("painel do dia: em dinheiro o retido fica a espera da KAMBA", f"{DIA_NO_COM}/consultas.ts",
     "OR (m.decisao = 'retem' AND c.metodo <> 'cod')",
     "OR m.decisao = 'retem'",
     "tests_entrada"),
    # `test_a_mesma_chave_outra_vez_diz_o_mesmo_e_nao_confirma_duas_vezes`.
    ("pagamento no painel: um pedido repetido nao encontra o que decidiu", PAGAMENTO_NO_PAINEL,
     "        if feita is not None:\n",
     "        if feita is None and dono is None:\n",
     AGR),
    # `test_so_confirma_o_pedido_do_numero`.
    ("pagamento no painel: confirma-se outro pedido", PAGAMENTO_NO_PAINEL,
     "next((p for p in pendentes if p.numero_publico == numero), None)",
     "next(iter(pendentes), None)",
     AGR_UNIT),
    # `test_sem_credencial_ou_com_a_flag_desligada_nada_corre`.
    ("pagamento no painel: responde sem credencial", PAGAMENTO_NO_PAINEL,
     "        if not _autenticado_ou_fechado(pedido, credencial):\n            return _nao_autorizado()\n",
     "",
     AGR_UNIT),
    # ------------------------------ KAM-388 (ficha do produto)
    #
    # Um preco, um telefone ou um endereco no texto que o cliente le: `test_ficha_do_produto_schema`.
    ("ficha: a base aceita um preco na garantia", REV_FICHA_DO_PRODUTO,
     " AND garantia !~* '{nunca}'",
     "",
     "tests"),
    ("ficha: o downgrade nao ve o que o dono escreveu", REV_FICHA_DO_PRODUTO,
     '    op.execute(f"ALTER TABLE {OFERTAS} NO FORCE ROW LEVEL SECURITY")\n',
     "",
     "tests"),
    # `test_a_importacao_que_espera_pelo_dono_nao_escreve`.
    ("ficha: a importacao escreve por cima do dono", FICHA_NO_COM,
     '  const doDono = actor.kind === "dono";\n  if (!doDono && antes.doDono) return',
     '  const doDono = actor.kind === "dono";\n  if (doDono && !antes.doDono && versao === "") return',
     "tests_entrada"),
    # `test_duas_gravacoes_do_dono_ao_mesmo_tempo_nao_se_perdem`. A verificacao de antes do `screen` so
    # poupa a chamada: a que vale e esta, com a linha trancada.
    ("ficha: uma versao antiga grava", FICHA_NO_COM,
     "if ((doDono && antes.versao !== versao) || ",
     "if (",
     "tests_entrada"),
    # `test_um_texto_por_aprovar_nao_se_grava`.
    ("ficha: grava um texto que o screening nao aprovou", FICHA_NO_COM,
     "if (visto.valor.publicavel !== true) {",
     "if (visto.valor.publicavel === null) {",
     "tests_entrada"),
    # `test_o_cliente_so_le_a_de_um_publicado_e_uma_loja_nao_le_a_de_outra`.
    ("ficha: o cliente le a de um rascunho", FICHA_NO_COM,
     "AND ($3::boolean OR estado = 'publicado')",
     "AND ($3::boolean IS NOT NULL OR estado = 'publicado')",
     "tests_entrada"),
    # ------------------------------ KAM-479 (a politica nova recusa a ficha)
    #
    # As do `tests_lote` sao do `packages/core-ts/tests_bd/reanalise.bd.test.ts`.
    ("ficha por corrigir: a re-analise volta a ler so o nome", SCREENING_SQL,
     "WHERE CASE WHEN x.ficha THEN x.textos <> to_json(p.nome)::text ELSE",
     "WHERE CASE WHEN x.ficha THEN false ELSE",
     "tests_lote"),
    ("ficha por corrigir: a de um produto fora da venda nao se le", SCREENING_SQL,
     "WHERE o.estado <> 'arquivado' AND o.deleted_at IS NULL\n) p",
     "WHERE o.estado = 'publicado' AND o.deleted_at IS NULL\n) p",
     "tests_lote"),
    ("ficha por corrigir: a re-analise nao le a garantia", SCREENING_SQL,
     ", to_json(p.garantia)::text], ','))",
     "], ','))",
     "tests_lote"),
    ("ficha por corrigir: uma marca que nao bate com a decisao fica assim", SCREENING_SQL,
     "AND (d.recusada IS NULL OR (x.ficha AND d.recusada <> p.calada))",
     "AND d.recusada IS NULL",
     "tests_lote"),
    ("ficha por corrigir: a execucao seguinte recomeca nas que ninguem leu", REANALISE,
     "= orcamento.depoisDe ?? null;",
     "= null;",
     "tests_lote"),
    ("ficha por corrigir: a mesma ficha sem veredicto gasta a volta toda", SCREENING_SQL,
     "($3::uuid IS NULL OR (p.tenant_id, p.sku, x.ficha) > ($3::uuid, $4::text, $5::boolean))",
     "($3::uuid IS NULL OR ($3::uuid, $4::text, $5::boolean) IS NOT NULL)",
     "tests_lote"),
    ("ficha por corrigir: grava a decisao de uma ficha que ninguem leu", REANALISE,
     'if (leitura === "por_ler") {',
     'if ((leitura as string) === "") {',
     "tests_lote"),
    ("ficha por corrigir: cala o texto que o dono acabou de corrigir", RETIRADA,
     "if (recusada === null || recusada === ficha.recusada) return;",
     "if (recusada === ficha.recusada) return;",
     "tests_lote"),
    ("ficha por corrigir: a pesquisa nao sabe que a ficha se calou", RETIRADA,
     'if (ficha.estado === "publicado") await emitirAlterado(',
     'if (ficha.estado === "") await emitirAlterado(',
     "tests_lote"),
    # KAM-498: o telefone de entrada da loja de `staging`, em `db/tests_lote/test_telefone_da_loja.py`.
    ("telefone da loja: aceita um numero de fora da lista", LOJA_STAGING,
     "  const numeros = [...porHmac.values()];",
     "  const numeros = [...porHmac.values()];\n"
     "  if (/^9[0-9]{8}$/.test(escolha)) numeros[Number(escolha) - 1] = new i.Telefone(escolha, pepper);",
     "tests_lote"),
    ("telefone da loja: com dois numeros escolhe o primeiro sem perguntar", LOJA_STAGING,
     "else if (escolha === '' && numeros.length > 1)",
     "else if (escolha === '' && numeros.length > 99)",
     "tests_lote"),
    ("telefone da loja: troca um telefone verdadeiro", LOJA_STAGING,
     '" WHERE id = %s AND tenant_id = %s AND phone_enc = %s AND phone_hmac = %s"',
     '" WHERE id = %s AND tenant_id = %s AND (phone_enc = %s OR phone_hmac <> %s)"',
     "tests_lote"),
    ("telefone da loja: a entrada aberta fica por fechar", LOJA_STAGING,
     "            dlq.descartar(c, entrada, ACTOR)",
     "            pass",
     "tests_lote"),
    ("telefone da loja: troca antes de o dono estar decidido", LOJA_STAGING,
     "    while provisionamento_por_tratar(como):",
     "    while False and provisionamento_por_tratar(como):",
     "tests_lote"),
    ("loja de staging: um modulo desligado para o semear", LOJA_STAGING,
     "WHERE e.tenant_id = t.id AND e.ativo)",
     "WHERE e.tenant_id = t.id)",
     "tests"),
    # KAM-499: a volta que chama a re-analise, em `packages/core-ts/tests_bd/releitura.bd.test.ts`.
    ("releitura: gasta o que e dos produtos novos", RELEITURA,
     "if (!((await valor(SQL_GASTO_DO_SCREENING)) < limites.gastoUsd))",
     "if ((await valor(SQL_GASTO_DO_SCREENING)) < 0)",
     "tests_lote"),
    ("releitura: o gasto conta so o que a releitura gastou numa janela maior", RELEITURA,
     "interval '30 days'",
     "interval '300 days'",
     "tests_lote"),
    ("releitura: o gasto conta todos os modelos", RELEITURA,
     "WHERE papel = 'screening' AND ts",
     "WHERE ts",
     "tests_lote"),
    ("releitura: sem orcamento nem as regras correm", RELEITURA,
     "{ ...deps, classificador: null },\n",
     "{ ...deps, classificador: null, catalogo: { porReanalisar: async () => [] } },\n",
     "tests_lote"),
    ("releitura: um texto que ninguem le repete-se sem fim", RELEITURA,
     "      throw new ConteudoIlegivelError();",
     '      throw new Error("por ler");',
     "tests_lote"),
    ("releitura: em baixo e o mesmo que ilegivel", RELEITURA,
     'throw new Error("o classificador esta em baixo");',
     "throw new ConteudoIlegivelError();",
     "tests_lote"),
    ("releitura: nao se pergunta se o classificador responde", RELEITURA,
     "if ((await perguntar({ ...pedido, textos: prova(pedido.textos) }, contexto)) === null) {",
     "if (chamadas < 0) {",
     "tests_lote"),
    ("releitura: em baixo para todos percorre as lojas todas", RELEITURA,
     "if (emBaixo >= limites.lojasEmBaixo)",
     "if (emBaixo < 0)",
     "tests_lote"),
    ("releitura: uma loja em baixo insiste em cada texto", RELEITURA,
     "continuar: () => !lojaParada && semMargem() === null",
     "continuar: () => semMargem() === null",
     "tests_lote"),
    ("releitura: sem tecto de chamadas", RELEITURA,
     'chamadas >= limites.chamadas ? "chamadas" : null',
     'chamadas < 0 ? "chamadas" : null',
     "tests_lote"),
    ("releitura: sem tecto de tempo", RELEITURA,
     'Date.now() >= fim ? "tempo"',
     'fim < 0 ? "tempo"',
     "tests_lote"),
    ("releitura: uma loja le-se com as linhas das outras", RELEITURA,
     "          .filter((p) => p.tenantId === tenantId),",
     "          .filter(() => true),",
     "tests_lote"),
    ("releitura: uma venda recomeca a idade", RELEITURA,
     "         v.desde, por_ler.tentada_at,\n",
     "         v.desde, por_ler.tentada_at, (SELECT max(o.atualizado_at) FROM platform.offer_terms o WHERE o.tenant_id = por_ler.tenant_id::uuid),\n",
     "tests_lote"),
    ("releitura: desiste de textos sem limite", RELEITURA,
     "if (desistencias >= limites.desistencias)",
     "if (desistencias < 0)",
     "tests_lote"),
    ("releitura: o limite de desistencias e por volta", RELEITURA,
     "let desistencias = await valor(SQL_ILEGIVEIS);",
     "let desistencias = 0;",
     "tests_lote"),
    ("releitura: a prova e sempre curta", RELEITURA,
     "textos: prova(pedido.textos) }",
     'textos: ["Camisola de algodao azul"] }',
     "tests_lote"),
    ("releitura: uma loja sem destino conta como em baixo", RELEITURA,
     "if (erro instanceof DestinoNegadoError) {",
     "if (erro === null) {",
     "tests_lote"),
    ("releitura: uma chamada sem custo nao conta", RELEITURA,
     "coalesce(custo_usd, 0.000125)",
     "custo_usd",
     "tests_lote"),
    ("releitura: um produto que falha para a volta", RELEITURA,
     "if (falhas.length >= FALHAS_POR_VOLTA) throw erro;",
     "throw erro;",
     "tests_lote"),
    ("releitura: um produto que falha cala-se", RELEITURA,
     "if (falhas.length > 0) throw falhas[0];",
     "",
     "tests_lote"),
    ("releitura: a tarefa tem um nome que a guarda recusa", "services/com/src/releitura/varrer.ts",
     'const JOB = "reanalise_do_screening";',
     'const JOB = "reanalise-do-screening";',
     "tests_lote"),
    ("releitura: a tarefa sai com 0 sem classificador", "services/com/src/releitura/varrer.ts",
     '      return 1;\n',
     '      return 0;\n',
     "tests_lote"),
    ("releitura: em baixo desde a mudanca nao da idade", RELEITURA,
     "FILTER (WHERE versao_politica = $1), max(criado_at)) AS desde",
     "FILTER (WHERE versao_politica = $1), now()) AS desde",
     "tests_lote"),
    ("releitura: desistir diz que falhou agora", REANALISE,
     "r === REGRA_CLASSIFICADOR_INDISPONIVEL ? REGRA_CLASSIFICADOR_DESISTIU : r",
     "r",
     "tests_lote"),
    # ------------------------------------------------------------- KAM-417
    # KAM-417, a `0170`. Matam-nas o `test_colunas_do_medusa.py`; a primeira tambem o inventario.
    ("medusa: uma coluna fica na base", REV_COLUNAS_DO_MEDUSA,
     '    ("platform.orders_mirror", "medusa_order_id", True),\n', ""),
    ("medusa: o downgrade nao repoe o UPDATE", REV_COLUNAS_DO_MEDUSA,
     "        if alteravel:", "        if False:"),
    # ------------------------------------------------------------- KAM-447
    #
    # `a loja sem o atendimento configurado...` (handoff.bd.test.ts).
    ("por configurar: conta quem esperou por um Chatwoot em baixo", AVISOS_AO_DONO_DO_AGR,
     "AND conversation_id = ANY(%s) AND status",
     "AND %s::text[] IS NOT NULL AND status",
     "tests_agr"),
    ("por configurar: cada repeticao avisa o dono outra vez", "packages/core-ts/src/hnd/consultas.ts",
     "              AND criado_at > now() - interval '1 hour'\n",
     "              AND false\n",
     "tests_handoff"),
    ("por configurar: a pausa que expirou sem ninguem prende o cliente", "packages/core-ts/src/modos/consultas.ts",
     " OR (h.status = 'timeout' AND h.external_id IS NULL))",
     ")",
     "tests_modos"),
    ("por configurar: a passagem volta a cancelar-se", HND_PROVEDOR,
     '      throw new AtendimentoPorConfigurarError(falta);\n',
     '      throw erro;\n',
     "tests_handoff"),
    ("por configurar: os segredos nao se conferem", HND_PROVEDOR,
     '      await this.#conferirSegredos(tenantId);\n      return conta;\n',
     '      return conta;\n',
     "tests_handoff"),
    ("por configurar: ninguem avisa o dono", HND_PROVEDOR,
     '      .query(SQL_EMITIR_POR_CONFIGURAR, [pedido.tenantId, pedido.conversationId])\n',
     '      .query("SELECT 1")\n',
     "tests_handoff"),
    # `TestSemAtendimento` (test_pagamento_avisos_ao_dono.py).
    ("por configurar: a passagem que expirou nao conta", AVISOS_AO_DONO_DO_AGR,
     "status IN ('degraded', 'timeout') AND external_id IS NULL",
     "status IN ('degraded') AND external_id IS NULL",
     "tests_agr"),
    ("por configurar: conta quem ja chegou a um colega", AVISOS_AO_DONO_DO_AGR,
     "status IN ('degraded', 'timeout') AND external_id IS NULL",
     "status IN ('degraded', 'timeout')",
     "tests_agr"),
    ("por configurar: o mesmo cliente conta duas vezes", AVISOS_AO_DONO_DO_AGR,
     'SELECT count(DISTINCT conversation_id) FROM platform.handoffs',
     'SELECT count(*) FROM platform.handoffs',
     "tests_agr"),
    ("por configurar: conta quem pediu ha um mes", AVISOS_AO_DONO_DO_AGR,
     "     AND opened_at > %s::timestamptz - interval '7 days'\n",
     '     AND %s::timestamptz IS NOT NULL\n',
     "tests_agr"),
    # ------------------------------------------------------------- KAM-579
    #
    # `o pedido que a base nao deixou guardar` (handoff.bd.test.ts). A perda inteira prende-a a jornada 18.
    ("pedido por registar: a hora do registo no lugar da do pedido", HND_SQL,
     "'degraded', LEAST($5::timestamptz, now())\n",
     "'degraded', now()\n",
     "tests_handoff"),
    ("pedido por registar: o aviso da pausa deixa de contar", HND_SQL,
     "              AND m.idempotency_key LIKE 'aviso:' || $3::uuid::text || ':%:pausa'\n",
     "              AND false\n",
     "tests_handoff"),
    ("pedido por registar: a volta ao assistente deixa de contar", HND_SQL,
     "              AND e.envelope -> 'payload' ->> 'modo' = 'bot'\n",
     "              AND false\n",
     "tests_handoff"),
    ("pedido por registar: a que ja abriu volta a degradar", HND_SQL,
     "     AND handoffs.status IN ('waiting', 'degraded')\n     AND handoffs.external_id IS NULL\n",
     "     AND handoffs.status IN ('waiting', 'degraded')\n",
     "tests_handoff"),
    ("pedido por registar: a fechada reabre", HND_SQL,
     "     AND handoffs.status IN ('waiting', 'degraded')\n     AND handoffs.external_id IS NULL\n",
     "     AND handoffs.external_id IS NULL\n",
     "tests_handoff"),
    ("pedido por registar: a abertura fica por enfileirar", HND_PROVEDOR,
     "    if (await this.#fila.enfileirar(`abertura:${pedido.handoffId}`, this.#cargaDaAbertura(pedido))) {\n",
     "    if (false) {\n",
     "tests_handoff"),
    # ------------------------------------------------------------- KAM-476
    #
    # `o texto de uma passagem que so abre mais tarde` (handoff.bd.test.ts). As do `hnd_servidor.ts` estao em
    # `docs/evidencia/KAM-476.md` §4: o corredor nao tem suite do `worker-canal`.
    ("motivo da passagem: o texto larga-se ao degradar", HND_PROVEDOR,
     '        pedido.eventId === undefined ? null : (pedido.mensagem ?? null),\n',
     '        null,\n',
     "tests_handoff"),
    ("motivo da passagem: o evento que a pediu perde-se", HND_PROVEDOR,
     '        pedido.eventId ?? null,\n',
     '        null,\n',
     "tests_handoff"),
    ("motivo da passagem: o texto fica na passagem fechada", REV_MENSAGEM_DA_PASSAGEM,
     '          NEW.mensagem := NULL;\n',
     '',
     "tests_handoff"),
    ("motivo da passagem: o texto fica depois de sair", HND_SQL,
     '     SET mensagem = NULL, event_id = NULL\n',
     '     SET event_id = NULL\n',
     "tests_handoff"),
    # `TestOArtigoEmFalta` (test_preparacao_da_encomenda.py), `TestAVerificacao` (test_encomenda_incerta.py) e
    # `TestMensagemDaPassagem` (test_api_interna.py).
    ("motivo da passagem: qualquer texto vale", CONSUMO_NO_AGR,
     'hashlib.sha256(passagem.mensagem.encode("utf-8")).hexdigest() == mensagem_sha256\n',
     'bool(passagem.mensagem)\n',
     "agr_unit"),
    ("motivo da passagem: vale depois de uma duvida mais nova", CONSUMO_NO_AGR,
     '            if self._em_contexto(envelope.tenant_id, lambda cursor: incertas.ha_mais_nova(cursor, envelope)):\n                return []\n',
     '',
     "agr_unit"),
    ("motivo da passagem: o pedido nao diz o evento", CONSUMO_NO_AGR,
     '                event_id=envelope.id,\n            )\n        except ConversaPausadaPelaPlataforma:',
     '            )\n        except ConversaPausadaPelaPlataforma:',
     "agr_unit"),
    ("motivo da passagem: sem se saber diz-se que vale", AG_API,
     'return JSONResponse({"outcome": "consumidor_por_ligar"}, status_code=503)\n        try:\n            vale =',
     'return JSONResponse({"vale": True}, status_code=200)\n        try:\n            vale =',
     "agr_unit"),
    # ------------------------------------------------------------- KAM-533
    ("pagamentos: o lote nao consegue recalcular um elo", REV_VERIFICACAO,
     'op.execute(f"GRANT EXECUTE ON FUNCTION {INSTANTE} TO kamba_batch")',
     "pass",
     "tests_entrada"),
    ("pagamentos: uma cobranca paga sem eventos escapa", REV_VERIFICACAO,
     "WHERE c.estado <> 'iniciada' OR EXISTS",
     "WHERE EXISTS",
     "tests_entrada"),
    ("pagamentos: a prova para no primeiro corte", VERIFICACAO_TS,
     "OR EXISTS (SELECT 1 FROM platform.payment_anomalies a",
     "OR false AND EXISTS (SELECT 1 FROM platform.payment_anomalies a",
     "tests_entrada"),
    ("pagamentos: a segunda alteracao tem a chave da primeira", VERIFICACAO_TS,
     'juntar("cadeia_partida", String(m["charge_id"]), String(m["marca"]))',
     'juntar("cadeia_partida", String(m["charge_id"]), "")',
     "tests_entrada"),
    ("pagamentos: uma divergencia que volta fica calada", VERIFICACAO_TS,
     "SET passou_at = now()",
     "SET passou_at = NULL",
     "tests_entrada"),
    ("pagamentos: uma segunda rajada fica calada", ANOMALIAS_COM_TS,
     "AND ($8::uuid IS NULL OR $9::int > CASE $2",
     "AND (true OR $8::uuid IS NULL OR $9::int > CASE $2",
     "tests_entrada"),
    ("pagamentos: a anomalia vista continua por ver", REV_VERIFICACAO,
     "SET vista_at = clock_timestamp(), vista_por = v_operador, vista_motivo = btrim(p_motivo)",
     "SET ultima_at = clock_timestamp()",
     "tests_pagamentos"),
    # ------------------------------------------------------------- KAM-530
    ("loja no primeiro passo: a consola nao a ve", REV_PRIMEIRO_PASSO,
     "WHEN 'por-nascer' THEN 'on' ELSE 'off' END",
     "WHEN 'por-nascer' THEN 'off' ELSE 'off' END",
     "tests_pagamentos"),
    ("loja no primeiro passo: a leitura dos registos fica aberta", REV_PRIMEIRO_PASSO,
     "PERFORM set_config('app.registo_busca', 'off', true);",
     "PERFORM set_config('app.registo_busca', 'on', true);",
     "tests_pagamentos"),
    ("loja no primeiro passo: uma loja que ja existe aparece duas vezes", REV_PRIMEIRO_PASSO,
     'NOT EXISTS (SELECT 1 FROM platform.tenants x WHERE x.id = c.tenant_id)',
     'true',
     "tests_pagamentos"),
    ("loja por nascer: uma pessoa cancela uma loja que ja seguiu", REV_LOJA_POR_NASCER,
     'ELSIF NOT EXISTS (SELECT 1 FROM {VISTA} v WHERE v.caso_id = p_caso) THEN',
     "ELSIF v_caso.estado IN ('decidido', 'decidido_final') THEN",
     "tests_pagamentos"),
    ("loja por nascer: decide-se tambem o caso do teste", REV_LOJA_POR_NASCER,
     "r.tipo = 'saga' AND starts_with(r.motivo_codigo, 'saga:')",
     "r.tipo = 'saga'",
     "tests_pagamentos"),
    ("loja por nascer: repetir nao mexe no passo", REV_LOJA_POR_NASCER,
     "SET status = 'falhado', atualizado_at",
     'SET atualizado_at',
     "tests_pagamentos"),
    ("loja por nascer: a loja rejeitada fica com a chave e a conta", CICLO_DA_LOJA,
     "('cancelado', 'abandonado', 'rejeitado')",
     "('cancelado', 'abandonado')",
     "tests_lote"),
    ("loja por nascer: a paragem do processo parte um passo a meio", CICLO_DA_LOJA,
     '    this.#parado = true;\n    await this.#aCorrer;\n',
     '    this.#parado = true;\n',
     "tests_lote"),
    ("loja por nascer: a parar comeca outro caso", CICLO_DA_LOJA,
     '      if (this.#parado) return;\n',
     '',
     "tests_lote"),
    ("loja por nascer: a recusa de desfazer nao diz a causa", CICLO_DA_LOJA,
     '(erro instanceof LigacaoRecusadaError ? new Error(erro.motivo) : erro)',
     'erro',
     "tests_lote"),
    ("loja por nascer: conta-se por desfazer uma loja com canal", CICLO_DA_LOJA,
     'OR (c.fase IN ${FECHADOS} AND ${SEM_CANAL} AND',
     'OR (c.fase IN ${FECHADOS} AND',
     "tests_lote"),
    ("loja por nascer: o comando liga outra vez uma loja desfeita", "packages/core-ts/src/hnd/ligacao.ts",
     "c.fase IN ('cancelado', 'abandonado', 'rejeitado')",
     'false',
     "tests_lote"),
    ("loja por nascer: o recurso ganho nao volta a criar a loja", "packages/core-ts/src/provisioning/sql.ts",
     "CASE p.status WHEN 'compensado' THEN 1 ELSE p.attempt + 1 END",
     'p.attempt + 1',
     "tests_lote"),
    ("loja por nascer: desfazer nao cancela o caso", REV_LOJA_POR_NASCER,
     "PERFORM platform.advance_case(v_caso.onboarding_id, 'cancelar', 'breakglass:' || v_operador);",
     'NULL;',
     "tests_pagamentos"),
    ("loja por nascer: decide-se sem dizer quem", REV_LOJA_POR_NASCER,
     'ELSIF v_operador IS NULL OR v_operador !~',
     'ELSIF v_operador !~',
     "tests_pagamentos"),
    ("loja por nascer: um caso retido pela quota nao se decide", REV_LOJA_POR_NASCER,
     " AND estado = 'em_triagem_automatica';",
     ' AND false;',
     "tests_pagamentos"),
    ("loja por nascer: a aplicacao tambem decide", REV_LOJA_POR_NASCER,
     'ON FUNCTION {DECIDIR} TO kamba_breakglass',
     'ON FUNCTION {DECIDIR} TO kamba_breakglass, kamba_app',
     "tests_pagamentos"),
    ("loja por nascer: a descida deixa cancelar a meio", REV_LOJA_POR_NASCER,
     '    _trocar(TRANSICOES, LINHA_NOVA, LINHA)\n',
     '',
     "tests_pagamentos"),
    ("loja por nascer: a saga mexe numa loja aberta", CICLO_DA_LOJA,
     "(t.id IS NULL OR (t.estado = 'onboarding' AND t.deleted_at IS NULL))",
     '(t.id IS NULL OR t.deleted_at IS NULL)',
     "tests_lote"),
    ("loja por nascer: a segunda tentativa nao espera", CICLO_DA_LOJA,
     "(p.status = 'falhado' AND p.attempt % ${TENTATIVAS} > 0\n",
     "(p.status = 'falhado' AND p.attempt % ${TENTATIVAS} < 0\n",
     "tests_lote"),
    ("loja por nascer: desfaz-se uma loja com canal", CICLO_DA_LOJA,
     "ch.estado NOT IN ('desligado', 'encerrado')",
     'false',
     "tests_lote"),
    ("loja por nascer: dois processos criam a mesma loja", CICLO_DA_LOJA,
     'if (rows[0]?.tomado !== true) return;',
     '',
     "tests_lote"),
    ("loja por nascer: nao se rele o caso depois da tranca", CICLO_DA_LOJA,
     '(await bd.query<LinhaDoCaso>(sql, [PASSOS, 1, id, ...mais])).rows[0]',
     'casos.find((c) => c.onboarding_id === id)',
     "tests_lote"),
    ("loja por nascer: a loja nasce sem nivel", CICLO_DA_LOJA,
     '        await parte(caso.tenantId, () => this.#o.aoNascer(caso.tenantId));\n',
     '',
     "tests_lote"),
    ("loja por nascer: a loja desfeita fica com a chave", CICLO_DA_LOJA,
     '        await portas.chaveDeLlm.revogarDoTenant(tenantId);\n',
     '',
     "tests_lote"),
    ("loja por nascer: o cofre guarda a chave de uma loja desfeita", CICLO_DA_LOJA,
     '        await portas.cofreDeChaves.apagar(refDaChaveDoTenant(tenantId));\n',
     '',
     "tests_lote"),
    ("loja por nascer: a loja desfeita aponta para a chave antiga", CICLO_DA_LOJA,
     'await comTenant(bd, tenantId, () => bd.query(SQL_LIMPAR_REFERENCIAS, [tenantId]));',
     '{}',
     "tests_lote"),
    ("loja por nascer: so se desfazem os passos concluidos", CICLO_DA_LOJA,
     'l.status !== "compensado" && PASSOS',
     'l.status === "concluido" && PASSOS',
     "tests_lote"),
    ("loja por nascer: a paragem abre um caso por volta", CICLO_DA_LOJA,
     "r.estado NOT IN ('decidido', 'decidido_final'))\n   ORDER",
     'false)\n   ORDER',
     "tests_lote"),
    ("loja por nascer: desligado ninguem conta quem espera", CICLO_DA_LOJA,
     'desligado: portas === "desligado" ? l.por_criar : 0',
     'desligado: 0',
     "tests_lote"),
    ("loja por nascer: a conta da loja desfeita fica no Chatwoot", "packages/core-ts/src/hnd/ligacao.ts",
     'await o.arquivo.apagarConta(conta.id);',
     ';',
     "tests_lote"),
    ("loja por nascer: os segredos da loja desfeita ficam", "packages/core-ts/src/hnd/ligacao.ts",
     '    await apagarSegredosDoAtendimento(o.cofre, o.tenantId);\n    await noTenant(o.bd, o.tenantId, SQL_APAGAR_CONTA',
     '    await noTenant(o.bd, o.tenantId, SQL_APAGAR_CONTA',
     "tests_lote"),
    ("loja por nascer: a chave que ja existe nao se acha", "packages/core-ts/src/offboarding/litellm.ts",
     '(k) => k["key_alias"] === alias);\n    if (chave === undefined)',
     '(k) => k["key_alias"] === "");\n    if (chave === undefined)',
     "tests_lote"),
    # ------------------------------------------------------------- KAM-554
    #
    # `test_o_cliente_sabe_que_o_dinheiro_entrou_e_com_quem_falar`.
    ("pagamento depois do cancelamento: o cliente nao sabe", "services/agr/src/kamba_agr/eventos/handlers.py",
     "not in (MOTIVO_DA_FALTA, *_COM_COLEGA, *EXCEPCOES_DA_GESTAO)",
     "not in (MOTIVO_DA_FALTA, *TEXTOS_DA_DECISAO, *EXCEPCOES_DA_GESTAO)",
     AGR_UNIT),
    # `test_o_dinheiro_a_mais_nao_apaga_a_resposta_da_loja_nem_o_contrario`.
    ("pagamento depois do cancelamento: apaga a resposta da loja", "services/agr/src/kamba_agr/eventos/guardados.py",
     "(CORRECCAO_PROPOSTA, PRAZO_PROLONGADO, *handlers.TEXTOS_DO_EXCEDENTE)",
     "(CORRECCAO_PROPOSTA, PRAZO_PROLONGADO)",
     AGR_UNIT),
    # `test_quem_ja_pagou_um_cancelado_sabe_com_quem_falar`.
    ("pagamento depois do cancelamento: quem pergunta fica sem saida",
     "services/agr/src/kamba_agr/verticais/vendedor/textos.py",
     '"O seu pedido foi cancelado. Se já o pagou, fale com um colega da loja."',
     '"O seu pedido foi cancelado."',
     AGR_UNIT),
    # `test_o_pagamento_depois_do_cancelamento_tem_o_caso_dele_e_a_parte_nao`.
    ("pagamento depois do cancelamento: a KAMBA le que falta a devolucao",
     "packages/core-ts/src/pagamentos/anomalias.ts",
     "OR (r.motivo = 'pagamento_apos_cancelamento'",
     "OR (false",
     "tests"),
    ("pagamento depois do cancelamento: a parte conta como duplicado",
     "packages/core-ts/src/pagamentos/anomalias.ts",
     "AND c.estado IN ('cancelada', 'paga', 'reembolso_pendente', 'reembolsada')))",
     "))",
     "tests"),
    # `test_o_dinheiro_a_mais_sai_depois_do_pago_e_nao_o_cala`.
    ("pagamento depois do cancelamento: sai antes do pago", "services/agr/src/kamba_agr/eventos/guardados.py",
     "return -1  # KAM-554", "return 0  # KAM-554",
     AGR_UNIT),
    ("pagamento depois do cancelamento: cala o pago", "services/agr/src/kamba_agr/eventos/guardados.py",
     "if order_id is not None and excepcao not in handlers.TEXTOS_DO_EXCEDENTE:", "if order_id is not None:",
     AGR_UNIT),
    # `test_o_dinheiro_a_mais_fica_por_avisar_ate_a_loja_resolver_a_devolucao`.
    ("pagamento depois do cancelamento: o painel nao mostra o cliente por avisar", "services/com/src/orders/consultas.ts",
     "h.tipo = 'order.exception' AND ${excedentePorResolver(\"h\")}", "false",
     "tests_entrada"),
    # `test_a_paga_fora_do_prazo_sem_stock_chega_ao_dono`.
    ("pagamento depois do cancelamento: a paga sem stock nao chega ao dono", AVISOS_AO_DONO_DO_AGR,
     "encomenda.sem_stock and encomenda.estado",
     "False and encomenda.estado",
     "tests_agr"),
    ("pagamento depois do cancelamento: o dono ouve o que ja viu", AVISOS_AO_DONO_DO_AGR,
     'encomenda.estado == "paga" and preparacao != "pronta":',
     'encomenda.estado == "paga":',
     "tests_agr"),
    # ------------------------------------------------------------- KAM-555
    # `test_quem_paga_a_referencia_antiga_paga_a_encomenda_e_a_cobranca_nova_anula_se`.
    ("referencia antiga: a cobranca anulada nao paga a encomenda",
     "db/migrations/versions/0196_pagar_uma_cobranca_anulada.py",
     "    _trocar(NEXT_STATE, EXPIRADA, EXPIRADA_OU_ANULADA)\n", "",
     "tests_pagamentos"),
    # `test_paga_pela_referencia_antiga_a_que_ficou_com_uma_parte_expira_depois_de_entregue`.
    ("referencia antiga: a entrega prende a que ficou por pagar",
     "db/migrations/versions/0196_pagar_uma_cobranca_anulada.py",
     "    _trocar(PRENDER, A_ESCRITA, A_ESCRITA_POR_PAGAR)\n", "",
     "tests_pagamentos"),
    # `test_o_que_ja_nao_se_recebe`.
    ("referencia antiga: o dono le que o prazo passou", "services/agr/src/kamba_agr/tls/pagamento_manual.py",
     "    if encomenda not in _POR_PAGAR_OU_FECHADA:\n", "    if False:\n",
     AGR_UNIT),
    # ------------------------------------------------------------- KAM-540
    ("casos: um tipo de caso novo fica fora de vista", REV_CASOS_POR_VER,
     "r.estado NOT IN ('decidido', 'decidido_final') AND NOT {NOUTRA_LISTA}",
     "r.tipo IN ('es_falhado', 'saga', 'trust') AND r.estado NOT IN ('decidido', 'decidido_final') AND NOT {NOUTRA_LISTA}",
     "tests_pagamentos"),
    ("casos: a criacao de uma loja aparece em duas listas", REV_CASOS_POR_VER,
     "starts_with(r.motivo_codigo, 'saga:')",
     'false',
     "tests_pagamentos"),
    ("casos: um nome por rever aparece em duas listas", REV_CASOS_POR_VER,
     "n WHERE n.caso_id = r.id",
     "n WHERE false",
     "tests_pagamentos"),
    ("casos: um caso adormecido pede resposta", REV_CASOS_POR_VER,
     "starts_with(r.motivo_codigo, 'sancao_limitacao:entregas.')) THEN 'adormecido'",
     "false) THEN 'adormecido'",
     "tests_pagamentos"),
    ("casos: aceita-se uma mudanca que nao se viu", REV_CASOS_POR_VER,
     "ELSIF p_versao IS DISTINCT FROM v_versao THEN",
     'ELSIF false THEN',
     "tests_pagamentos"),
    ("casos: a versao nao conta os sinais juntos", REV_CASOS_POR_VER,
     " || chr(31) || r.evidencias::text) AS versao",
     ') AS versao',
     "tests_pagamentos"),
    ("casos: responde-se sem ver a lista", "infra/modules/host-base/kamba_breakglass.py",
     "                    if alvo not in vistos:\n",
     "                    vistos.setdefault(alvo, achadas[0][\"versao\"])\n                    if alvo not in vistos:\n",
     "tests_pagamentos"),
    ("casos: solta-se um dono que nao pode ligar", REV_CASOS_POR_VER,
     "ELSIF p_resposta = 'soltar' AND NOT EXISTS (",
     'ELSIF false AND NOT EXISTS (',
     "tests_pagamentos"),
    ("casos: o canal do numero errado fica vivo", REV_CASOS_POR_VER,
     "phone_number_id = v_numero AND estado IN ('pendente', 'ativo', 'restrito')",
     'false',
     "tests_pagamentos"),
    ("casos: soltar um numero desliga os outros", REV_CASOS_POR_VER,
     "phone_number_id = v_numero AND estado IN ('pendente', 'ativo', 'restrito')",
     "estado IN ('pendente', 'ativo', 'restrito')",
     "tests_pagamentos"),
    ("casos: a mesma conta da Meta nao traz outro numero", "packages/core-ts/src/onboarding/consultas.ts",
     "AND (phone_number_id = $4 OR motivo = 'numero_divergente')",
     'AND phone_number_id = $4',
     "tests_lote"),
    ("casos: uma ligacao que falhou tranca o numero certo", "packages/core-ts/src/onboarding/consultas.ts",
     "motivo = CASE WHEN o.motivo = 'numero_divergente' THEN o.motivo ELSE $6 END,\n         recursos_criados = o.",
     'motivo = $6,\n         recursos_criados = o.',
     "tests_lote"),
    ("casos: o registo segue com o numero errado", "packages/core-ts/src/provisioning/avanco.ts",
     "g.estado = 'falhado' AND g.motivo = 'numero_divergente'",
     'false',
     "tests_lote"),
    ("casos: uma loja que continua parada sai de vista", REV_CASOS_POR_VER,
     "l.motivo = 'decisao_ts' AND l.de <> 'ativo'",
     'false',
     "tests_lote"),
    ("casos: diz-se que voltou a quem nunca parou", "services/onboarding-web/src/lote/documentos/avisos.ts",
     "ELSE ultimo.aviso = 'loja_suspensa' AND EXISTS",
     'ELSE EXISTS',
     "tests_lote"),
    ("casos: o lote repete o aviso", "services/onboarding-web/src/lote/documentos/avisos.ts",
     "ultimo.aviso IS DISTINCT FROM 'loja_suspensa'",
     'true',
     "tests_lote"),
    ("casos: saem os dois avisos que se desmentem", "services/onboarding-web/src/lote/documentos/avisos.ts",
     "AND n.aviso IN ('loja_suspensa', 'loja_reposta') AND n.criado_at > a.criado_at",
     'AND false',
     "tests_lote"),
    ("casos: um caso passado a outra pessoa perde-se", REV_CASOS_POR_VER,
     "OR (r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise') AND (\n",
     "OR (r.estado NOT IN ('decidido', 'decidido_final') AND (\n",
     "tests_pagamentos"),
    ("casos: quem suspendeu levanta", REV_CASOS_POR_VER,
     "ELSIF p_resposta = 'levantar' AND EXISTS",
     'ELSIF false AND EXISTS',
     "tests_pagamentos"),
    ("casos: responde-se com o comando de outro", REV_CASOS_POR_VER,
     "('teste_falhado', 'visto'),",
     "('teste_falhado', 'visto'), ('teste_falhado', 'suspender'),",
     "tests_pagamentos"),
    ("casos: o numero errado fica no guia", REV_CASOS_POR_VER,
     'phone_number_id = NULL, waba_id = NULL,',
     'waba_id = NULL,',
     "tests_pagamentos"),
    ("casos: quem soltou o numero nao avisa o dono", REV_SOLTAR_SEMPRE,
     "AVISO_NOVO = \"\"\"AND c.fase IN ('aguarda_es', 'aguarda_catalogo', 'aguarda_teste');",
     'AVISO_NOVO = \"\"\"AND false;',
     "tests_pagamentos"),
    ("casos: uma loja aberta recebe o SMS de ligar o numero", REV_SOLTAR_SEMPRE,
     "AVISO_NOVO = \"\"\"AND c.fase IN ('aguarda_es', 'aguarda_catalogo', 'aguarda_teste');",
     'AVISO_NOVO = \"\"\"AND true;',
     "tests_pagamentos"),
    ("casos: a espera do catalogo ou do teste o numero nao se solta", REV_SOLTAR_SEMPRE,
     "'aguarda_catalogo', 'aguarda_teste', 'activo')) THEN",
     "'activo')) THEN",
     "tests_pagamentos"),
    ("casos: a loja abre com o teste do numero solto", "packages/core-ts/src/activacao/ciclo.ts",
     "WHERE s.onboarding_id = c.id AND ${TESTE_DO_NUMERO_DE_AGORA}",
     "WHERE s.onboarding_id = c.id",
     "tests_outbound"),
    ("casos: o teste do numero solto nao se repete", "packages/core-ts/src/activacao/sql.ts",
     "WHERE s.onboarding_id = $1 AND ${TESTE_DO_NUMERO_DE_AGORA}\n ORDER BY",
     "WHERE s.onboarding_id = $1\n ORDER BY",
     "tests_outbound"),
    ("casos: as falhas do numero solto contam para o seguinte", "packages/core-ts/src/activacao/sql.ts",
     "WHERE s.onboarding_id = $1 AND ${TESTE_DO_NUMERO_DE_AGORA})",
     "WHERE s.onboarding_id = $1)",
     "tests_outbound"),
    ("casos: diz-se que falta ligar a quem ja ligou outro", "services/onboarding-web/src/lote/documentos/avisos.ts",
     "AND g.phone_number_id IS NULL))",
     "AND true))",
     "tests"),
    ("casos: ninguem aplica a suspensao", REV_CASOS_POR_VER,
     "CASE WHEN p_resposta IN ('suspender', 'levantar') THEN clock_timestamp() END",
     'NULL',
     "tests_pagamentos"),
    ("casos: uma resposta por aplicar nunca fica parada", REV_CASOS_POR_VER,
     "IN ('por_aplicar', 'continua_parada') THEN x.desde < now() - interval '1 hour'",
     "IN ('por_aplicar', 'continua_parada') THEN false",
     "tests_pagamentos"),
    ("casos: um caso por ver nunca fica parado", REV_CASOS_POR_VER,
     'ELSE x.sla_alerta_at < now() END',
     'ELSE false END',
     "tests_pagamentos"),
    ("casos: um numero mantido preso sai de vista", REV_CASOS_POR_VER,
     "AND g.estado = 'falhado' AND g.motivo = 'numero_divergente'\n",
     'AND false\n',
     "tests_pagamentos"),
    ("casos: um numero preso ve-se duas vezes", REV_CASOS_POR_VER,
     'AND n.criado_at > r.criado_at',
     'AND false',
     "tests_pagamentos"),
    ("casos: responde-se sem dizer quem", REV_CASOS_POR_VER,
     'ELSIF v_operador IS NULL OR',
     'ELSIF false AND',
     "tests_pagamentos"),
    ("casos: a aplicacao responde", REV_CASOS_POR_VER,
     '{RESPONDER} TO kamba_breakglass")',
     '{RESPONDER} TO kamba_breakglass, kamba_app")',
     "tests_pagamentos"),
    ("casos: a descida deixa os avisos novos", REV_CASOS_POR_VER,
     '    op.execute(f"ALTER TABLE {AVISOS} NO FORCE ROW LEVEL SECURITY")\n',
     '',
     "tests_pagamentos"),
    ("casos: o aviso de ontem sai com a loja ao contrario", "services/onboarding-web/src/lote/documentos/avisos.ts",
     "t.id = f.tenant_id AND t.estado = 'suspenso'",
     't.id = f.tenant_id',
     "tests"),
    # ------------------------------------------------------------- KAM-529
    ("limitacao: o dono de uma loja levantada continua limitado", REV_LIMITACAO,
     "AND d.recurso_de = s.id AND d.recurso_estado = 'provido')",
     'AND d.recurso_de = s.id AND false)',
     "tests_lote"),
    ("limitacao: um aviso diz-se limitacao", REV_LIMITACAO,
     "AND s.passo = 'limitacao' AND s.recurso_de IS NULL",
     'AND s.recurso_de IS NULL',
     "tests_pagamentos"),
    ("limitacao: a recusa nao se ve no painel", REV_LIMITACAO,
     "AND d.recurso_de = s.id) THEN 'mantido'",
     "AND false) THEN 'mantido'",
     "tests_lote"),
    ("limitacao: um recurso por entrar na fila nunca fica parado", REV_LIMITACAO_POR_APLICAR,
     "THEN r.criado_at < now() - interval '1 hour'",
     'THEN false',
     "tests_lote"),
    ("limitacao: um caso por decidir nunca fica parado", REV_LIMITACAO_POR_APLICAR,
     'THEN r.sla_alerta_at < now()',
     'THEN false',
     "tests_lote"),
    ("limitacao: uma decisao por aplicar nunca fica parada", REV_LIMITACAO_POR_APLICAR,
     "ELSE {desde} < now() - interval '1 hour' END",
     'ELSE false END',
     "tests_lote"),
    ("limitacao: conta a primeira decisao, e nao a ultima", REV_LIMITACAO_POR_APLICAR,
     "SELECT max(l.em)",
     "SELECT min(l.em)",
     "tests_lote"),
    ("limitacao: uma decisao que falha sempre nunca fica parada", REV_LIMITACAO_POR_APLICAR,
     '"(SELECT max(l.em) FROM platform.review_decision_log l WHERE l.case_id = r.id)"',
     '"r.efeito_pendente_at"',
     "tests_lote"),
    ("limitacao: a decisao das vendas perde-se se a loja se limita por outra razao", REV_LIMITACAO_POR_APLICAR,
     "(r.estado IN ('decidido', 'decidido_final') OR NOT {JA_LIMITADA})",
     "NOT {JA_LIMITADA}",
     "tests_lote"),
    ("limitacao: a decisao por aplicar sai da vista", REV_LIMITACAO_POR_APLICAR,
     'OR r.efeito_pendente_at IS NOT NULL)',
     ')',
     "tests_lote"),
    ("limitacao: a consola mostra qualquer caso de T&S", REV_LIMITACAO_POR_APLICAR,
     "(r.tipo = 'trust' AND {DAS_VENDAS} AND {vendas}))\n           AND",
     "r.tipo = 'trust')\n           AND",
     "tests_pagamentos"),
    ("limitacao: decide-se qualquer caso de T&S", REV_LIMITACAO,
     "OR (r.tipo = 'trust' AND {DAS_VENDAS} AND NOT {JA_LIMITADA})) FOR UPDATE",
     "OR r.tipo = 'trust') FOR UPDATE",
     "tests_pagamentos"),
    ("limitacao: decide-se duas vezes", REV_LIMITACAO,
     "ELSIF v_caso.estado NOT IN ('aberto', 'em_analise') THEN",
     'ELSIF false THEN',
     "tests_pagamentos"),
    ("limitacao: ninguem aplica a decisao", REV_LIMITACAO,
     "SET estado = 'decidido', efeito_pendente_at = clock_timestamp()",
     "SET estado = 'decidido'",
     "tests_pagamentos"),
    ("limitacao: sem dizer quem decide", REV_LIMITACAO,
     'ELSIF v_operador IS NULL OR',
     'ELSIF false AND',
     "tests_pagamentos"),
    ("limitacao: a aplicacao decide", REV_LIMITACAO,
     'TO kamba_breakglass")',
     'TO kamba_breakglass, kamba_app")',
     "tests_pagamentos"),
    ("limitacao: o dono nao sabe do aviso", REV_LIMITACAO,
     "(NEW.passo = 'limitacao' OR (NEW.passo = 'aviso' AND NEW.origem = 'automatica'))",
     "(NEW.passo = 'limitacao')",
     "tests_pagamentos"),
    ("limitacao: o aviso de uma pessoa sai duas vezes", REV_LIMITACAO,
     "(NEW.passo = 'aviso' AND NEW.origem = 'automatica')",
     "NEW.passo = 'aviso'",
     "tests_pagamentos"),
    ("limitacao: a limitacao de uma pessoa diz-se automatica", REV_LIMITACAO,
     "WHEN NEW.origem = 'humana' THEN 'decidida' ELSE",
     'ELSE',
     "tests_pagamentos"),
    ("limitacao: a descida deixa a leitura", REV_LIMITACAO,
     '    _trocar(LER, LISTA_NOVA, LISTA)\n',
     '',
     "tests_pagamentos"),
    ("limitacao: as vendas por marcar limitam sozinhas", "packages/core-ts/src/trust/regras.ts",
     'p.limiarDaLimitacao && !soVendas ?',
     'p.limiarDaLimitacao ?',
     "tests_lote"),
    ("limitacao: com outro sinal a loja nao fica limitada", "packages/core-ts/src/trust/regras.ts",
     'filter((s) => s.tipo !== "nao_entrega"), agora, p) === 0',
     'filter((s) => s.tipo !== "nao_entrega"), agora, p) < 100',
     "tests_lote"),
    ("limitacao: as vendas por marcar nao abrem caso", "packages/core-ts/src/trust/lote.ts",
     '      ["vendas_por_marcar", () => this.#vendasPorMarcar()],\n',
     '',
     "tests_lote"),
    ("limitacao: o caso das vendas limita sem ninguem ver", "packages/core-ts/src/trust/lote.ts",
     '          chave: `${CHAVE_DAS_VENDAS}${sinais[0]!}`,\n          soParaVer: true,\n',
     '          chave: `${CHAVE_DAS_VENDAS}${sinais[0]!}`,\n',
     "tests_lote"),
    ("limitacao: um caso por cada venda", TRUST_SQL,
     'AND (c.criado_at > $1::timestamptz - make_interval(days => $5::int)\n                             OR ',
     'AND ($5::int < 0\n                             OR ',
     "tests_lote"),
    ("limitacao: as vendas ja vistas abrem outro caso", TRUST_SQL,
     "c.evidencias @> jsonb_build_array(jsonb_build_object('tipo', 'ts_signal', 'ref', s.id::text))))",
     'false))',
     "tests_lote"),
    ("limitacao: as vendas de antes de um recurso aceite abrem caso", TRUST_SQL,
     "AND d.recurso_estado = 'provido' AND d.em >= s.ocorrido_em)",
     'AND false)',
     "tests_lote"),
    ("limitacao: uma loja ja limitada abre caso", TRUST_SQL,
     "AND v.recurso_de IS NULL AND v.passo <> 'aviso'",
     'AND false',
     "tests_lote"),
    ("limitacao: tres vendas abrem caso", TRUST_SQL,
     '/ 86400 / $3::float8))) >= $4::float8',
     '/ 86400 / $3::float8))) >= $4::float8 / 2',
     "tests_lote"),
    ("limitacao: contam-se as vendas de hoje", AVISOS_AO_DONO_DO_AGR,
     "paga_at < %s::timestamptz - interval '7 days'",
     'paga_at < %s::timestamptz',
     "tests_agr"),
    ("limitacao: uma chave de nomes limita lojas", PORTAO,
     '    PERFIL_NOMES: tuple(ACCOES_DE_NOMES),',
     "    PERFIL_NOMES: (*ACCOES_DE_NOMES, 'limitacoes', 'limitar', 'nao-limitar'),",
     "tests_pagamentos"),
    ("limitacao: quem limitou decide o recurso", REV_LIMITACAO,
     'AND s.autor = v_revisor::text) THEN',
     'AND false) THEN',
     "tests_pagamentos"),
    ("limitacao: uma loja limitada decide-se por dois lados", REV_LIMITACAO,
     '{DAS_VENDAS} AND NOT {JA_LIMITADA})) FOR UPDATE',
     '{DAS_VENDAS})) FOR UPDATE',
     "tests_pagamentos"),
    ("limitacao: a consola pergunta pelas vendas de uma loja limitada", REV_LIMITACAO_POR_APLICAR,
     "OR NOT {JA_LIMITADA})",
     "OR true)",
     "tests_pagamentos"),
    ("limitacao: o dono le uma mudanca que ja nao e verdade", AVISOS_AO_DONO_DO_AGR,
     'dita = next((m for m in _limitacao_em_vigor(cursor) if m in vivos), None)',
     'dita = next(reversed(vivos), None)',
     "tests_agr"),
    ("limitacao: os sinais ja julgados limitam outra vez", "packages/core-ts/src/trust/regras.ts",
     "return sinais.filter((s) => s.ocorridoEm.getTime() > ate);",
     "return ate === 0 ? [] : sinais;",
     "tests_lote"),
    # ------------------------------------------------------------- KAM-531
    ("documentos: aprova-se sem os quatro documentos", REV_DOCUMENTOS_DA_LOJA,
     "AND k.extraido_enc IS NOT NULL) < 4 THEN",
     "AND k.extraido_enc IS NOT NULL) < 0 THEN",
     "tests_pagamentos"),
    ("documentos: um caso de risco alto aprova-se com uma pessoa", REV_DOCUMENTOS_DA_LOJA,
     "IF p_decisao = 'aprovar' AND v_caso.prioridade <= 2 THEN",
     "IF false THEN",
     "tests_pagamentos"),
    ("documentos: a mesma pessoa aprova as duas vezes", REV_DOCUMENTOS_DA_LOJA,
     "AND l.revisor_id <> v_pessoa AND l.em > coalesce",
     "AND l.em > coalesce",
     "tests_pagamentos"),
    ("documentos: um documento novo nao recomeca a contagem", REV_DOCUMENTOS_DA_LOJA,
     "SELECT max(k.criado_at) FROM platform.kyc_check k",
     "SELECT min(k.criado_at) FROM platform.kyc_check k",
     "tests_pagamentos"),
    ("documentos: quem recusou decide o recurso", REV_DOCUMENTOS_DA_LOJA,
     "l.instancia = 'primeira' AND l.revisor_id = v_pessoa) THEN",
     "l.instancia = 'primeira' AND false) THEN",
     "tests_pagamentos"),
    # A `revisao_documentos_abrir` que vale e a da `0197` (KAM-556).
    ("documentos: abre-se um documento de um caso ja decidido", REV_DONO_SEM_TELEMOVEL,
     "                            AND r.estado IN ('aberto', 'em_analise', 'recurso_aberto'))\n                  -- Para",
     "                            AND true)\n                  -- Para",
     "tests_pagamentos"),
    ("documentos: a chave abre-se sem ficar escrito quem viu", REV_DONO_SEM_TELEMOVEL,
     "v_documento.id::text || ':' || 'documento', NULL",
     "'nada', NULL",
     "tests_pagamentos"),
    ("documentos: um recurso ganho nao repoe o registo", "packages/core-ts/src/revisao/servico.ts",
     'marcarFase(caso.onboardingId, kycAprovado ? "em_revisao" : "kyc_pendente")',
     'marcarFase(caso.onboardingId, "rejeitado")',
     "tests_integracao"),
    # ------------------------------------------------------------- KAM-541
    ("numero da loja: um numero alheio confirma-se", CONFERENCIA,
     "coincide ? SQL_CONFIRMAR_NUMERO : SQL_PRENDER_NUMERO",
     "true ? SQL_CONFIRMAR_NUMERO : SQL_PRENDER_NUMERO",
     "tests_lote"),
    ("numero da loja: uma resposta sem numero prende", CONFERENCIA,
     """if (typeof numero !== "string" || !FORMA_DE_UM_NUMERO.test(numero)) throw new LeituraDoNumeroError("sem_numero");""",
     "",
     "tests_lote"),
    ("numero da loja: uma chave errada prende todas", CONFERENCIA,
     """if (chaveSuspeita) throw new LeituraDoNumeroError("chave_suspeita");""",
     "",
     "tests_lote"),
    ("numero da loja: le-se com a conta de outra loja", CONFERENCIA,
     "WHERE k.tenant_id = g.tenant_id AND k.phone_number_id",
     "WHERE k.phone_number_id",
     "tests_lote"),
    ("numero da loja: a resposta velha escreve sobre a ligacao nova", CONFERENCIA,
     "AND iniciado_at IS NOT DISTINCT FROM $3::timestamptz",
     "AND $3::text IS NOT NULL",
     "tests_lote"),
    ("numero da loja: um certo fica por verificar", CONFERENCIA,
     "THEN 'verificado' ELSE estado END",
     "THEN estado ELSE estado END",
     "tests_lote"),
    ("numero da loja: uma leitura falhada repete-se sem parar", CONFERENCIA,
     "OR g.numero_tentado_at <= now() - make_interval(mins => $2))",
     "OR $2::int IS NOT NULL)",
     "tests_lote"),
    ("numero da loja: o lote escreve o guia todo", REV_NUMERO_DA_LOJA,
     "GRANT UPDATE ({DO_LOTE}, numero_tentado_at) ON",
     "GRANT UPDATE ON",
     "tests"),
    # ------------------------------------------------------------- KAM-543
    ("sincronizacao da loja: o primeiro lote do historico acaba-o", CX_LEITURA,
     '=== COMPLETO)', '> 0)', SAIDA),
    ("sincronizacao da loja: um texto do historico vai a fila", CX_LEITURA,
     "return { ocorridoEm, contactos, mensagens: 0, completo: false, erros: [] };",
     "return { ocorridoEm, contactos, mensagens: 0, completo: false, erros: [], valor } as Sincronizacao;", SAIDA),
    ("sincronizacao da loja: um aviso de outra ligacao conta", CX_AVISOS,
     'return "atrasado";', "void 0;", SAIDA),
    ("sincronizacao da loja: um aviso entra no canal de outro numero", CX_AVISOS,
     'l["phone_number_id"] === aviso.phoneNumberId', "true", SAIDA),
    ("sincronizacao da loja: pede-se com o numero por confirmar", SINCRONIZACAO,
     "WHERE ${VIVO} AND g.numero_confirmado AND k.estado <> 'desligado'\n           AND x.prazo_em",
     "WHERE ${VIVO} AND k.estado <> 'desligado'\n           AND x.prazo_em", SAIDA),
    ("sincronizacao da loja: um pedido recusado repete-se sem parar", SINCRONIZACAO,
     "x.pedido_tentado_em <= $1::timestamptz - make_interval(mins => $3)",
     "$3::int IS NOT NULL", SAIDA),
    ("sincronizacao da loja: um pedido aceite faz-se outra vez", SINCRONIZACAO,
     "if (l[qual] !== true) continue;", "", SAIDA),
    ("sincronizacao da loja: uma recusa da Meta passa por aceite", SINCRONIZACAO,
     "if (!resposta.ok) {", "if (!resposta.ok && false) {", SAIDA),
    ("sincronizacao da loja: os microssegundos abrem-na em cada volta", SINCRONIZACAO,
     "date_trunc('milliseconds', g.numero_ligado_at)", "g.numero_ligado_at", SAIDA),
    ("sincronizacao da loja: um canal caido deixa o guia a espera", SINCRONIZACAO,
     "WHEN k.estado = 'desligado' THEN g.estado IN ('subscrito', 'a_sincronizar')",
     "WHEN k.estado = 'desligado' THEN g.estado IN ('subscrito')", SAIDA),
    ("sincronizacao da loja: o que a Meta repoe nao volta", SINCRONIZACAO,
     "THEN k.estado <> 'desligado' AND c.fase <> 'activo'", "THEN false", SAIDA),
    ("sincronizacao da loja: uma loja aberta cai com o canal", SINCRONIZACAO,
     "OR (g.estado IN ('verificado', 'pronto') AND c.fase <> 'activo') END",
     "OR g.estado IN ('verificado', 'pronto') END", SAIDA),
    ("sincronizacao da loja: a loja aberta falha sem o historico", SINCRONIZACAO,
     "x.estado = 'falhado' AND c.fase <> 'activo' AS falhou", "x.estado = 'falhado' AS falhou", SAIDA),
    ("sincronizacao da loja: uma loja a encerrar segue-se", SINCRONIZACAO,
     "AND r.estado <> 'cancelada')`;", "AND r.estado <> 'cancelada' AND false)`;", SAIDA),
    ("sincronizacao da loja: a resposta perdida nunca se da por aceite", SINCRONIZACAO,
     "if (codigo === JA_PEDIDO) return null;", "", SAIDA),
    ("sincronizacao da loja: um contacto mudado conta como pedido", SINCRONIZACAO,
     "(x.pedido_tentado_em IS NULL OR NOT 'contactos'", "(NOT 'contactos'", SAIDA),
    ("repetir a ligacao: a pagina fecha quando a loja nasce", "packages/core-ts/src/guia/contrato.ts",
     '= ["aguarda_catalogo", "aguarda_teste"];', "= [];", SAIDA),
    ("repetir a ligacao: o token velho fica", "packages/core-ts/src/onboarding/consultas.ts",
     "x.channel_id = c.id AND x.estado = 'falhado'", "x.channel_id = c.id AND false", SAIDA),
    ("repetir a ligacao: o canal desligado de uma loja por abrir nao volta", "packages/core-ts/src/onboarding/consultas.ts",
     "c.estado = 'desligado' AND t.estado = 'onboarding'", "false", SAIDA),
    ("soltar em qualquer passo: o numero errado volta a entrar", "packages/core-ts/src/onboarding/consultas.ts",
     "o.channel_id = c.id AND o.motivo IS DISTINCT FROM 'numero_divergente'", "o.channel_id = c.id", SAIDA),
    ("repetir a ligacao: o canal volta ligado antes da activacao", "packages/core-ts/src/onboarding/consultas.ts",
     "THEN 'pendente' WHEN motivo_restricao IS NULL", "THEN 'ativo' WHEN motivo_restricao IS NULL", SAIDA),
    ("repetir a ligacao: a resposta perdida do gwy recusa-se", "packages/core-ts/src/guia/guia.ts",
     "(caso.fase === FASE_DA_RELIGACAO && resultado", '(caso.fase !== "aguarda_es" && resultado', SAIDA),
    ("sincronizacao da loja: o guia passa sem o numero confirmado", SINCRONIZACAO,
     "WHEN d.acabou AND y.numero_confirmado THEN", "WHEN d.acabou THEN", SAIDA),
    ("sincronizacao da loja: a de uma loja encerrada continua", SINCRONIZACAO,
     "AND t.estado = 'encerrado')\n", "AND t.estado = 'encerrado' AND false)\n", SAIDA),
    ("sincronizacao da loja: a que passou do prazo deixa de se ver", SINCRONIZACAO,
     " OR (g.estado = 'falhado' AND g.motivo = 'sincronizacao_vencida' AND ${EM_ABERTO})", "", SAIDA),
    ("coexistencia: duas voltas apagam o pedido que uma fez", CX_SQL,
     "   WHERE channel_coexistence.iniciado_em < EXCLUDED.iniciado_em\n", "", SAIDA),
    ("coexistencia: as 24 h fecham sem os pedidos aceites", CX_SQL,
     "     AND ${PEDIDOS_ACEITES}\n", "", SAIDA),
    ("coexistencia: o canal caido fecha no prazo", CX_SQL,
     "     AND prazo_em <= $1\n     AND desligado_em IS NULL\n", "     AND prazo_em <= $1\n", SAIDA),
    ("coexistencia: a resposta de um pedido velho escreve-se na ligacao nova", CX_SQL,
     """|| 'contactos'::text END,
         actualizado_at = now()
   WHERE tenant_id = $1 AND channel_id = $2 AND iniciado_em = $3 AND""",
     """|| 'contactos'::text END,
         actualizado_at = now()
   WHERE tenant_id = $1 AND channel_id = $2 AND $3::timestamptz IS NOT NULL AND""", SAIDA),
    ("coexistencia 0184: o lote escreve a tabela toda ao abrir", REV_SINCRONIZACAO,
     'GRANT INSERT ({AO_ABRIR}) ON', "GRANT INSERT ON", "tests"),
    # ------------------------------------------------------------- KAM-544
    ('cartao na Meta: a palavra de outra conta vale', CARTAO_NA_META,
     'AND g.pagamento_waba_id = g.waba_id";',
     '";', SAIDA),
    ('cartao na Meta: uma leitura anterior a declaracao vale', CARTAO_NA_META,
     'g.pagamento_lido_waba_id = g.waba_id AND g.pagamento_lido_em >= coalesce(g.pagamento_declarado_em, \'-infinity\')";',
     'g.pagamento_lido_waba_id = g.waba_id";', SAIDA),
    ('cartao na Meta: a leitura de outra conta vale', CARTAO_NA_META,
     '"g.pagamento_lido_waba_id = g.waba_id AND',
     '"g.pagamento_lido_waba_id IS NOT NULL AND', SAIDA),
    ('cartao na Meta: uma leitura limpa vale para sempre', CARTAO_NA_META,
     " AND g.pagamento_lido_em > now() - interval '${HORAS_QUE_VALE_UMA_LEITURA} hours'`;",
     '`;', SAIDA),
    ('cartao na Meta: a palavra do dono chega sem leitura', CARTAO_NA_META,
     'coalesce(${DECLARADO} AND ${LIMPO}, false)',
     'coalesce(${DECLARADO}, false)', SAIDA),
    ('cartao na Meta: a Meta sem erro chega sem o dono', CARTAO_NA_META,
     'coalesce(${DECLARADO} AND ${LIMPO}, false)',
     'coalesce(${LIMPO}, false)', SAIDA),
    ('cartao na Meta: le-se uma conta que ninguem declarou', CARTAO_NA_META,
     "WHERE ((${DECLARADO}) OR c.fase = 'activo')",
     'WHERE ((${DECLARADO}) OR true)', SAIDA),
    ('cartao na Meta: uma loja aberta nao se vigia', CARTAO_NA_META,
     "WHERE ((${DECLARADO}) OR c.fase = 'activo')",
     'WHERE (${DECLARADO})', SAIDA),
    ('cartao na Meta: le-se a conta que nenhum canal da loja prova', CARTAO_NA_META,
     'WHERE k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id\n                          AND k.waba_id = g.waba_id AND k.estado',
     'WHERE k.estado', SAIDA),
    ('cartao na Meta: uma loja a encerrar vigia-se', CARTAO_NA_META,
     "AND r.estado <> 'cancelada')`;",
     'AND false)`;', SAIDA),
    ('cartao na Meta: a espera entre leituras nao se respeita', CARTAO_NA_META,
     'g.pagamento_tentado_em <= now() - make_interval(mins => $3)',
     '($3::int IS NOT NULL)', SAIDA),
    ('cartao na Meta: uma conta limpa le-se de dez em dez minutos', CARTAO_NA_META,
     'g.pagamento_lido_em > now() - make_interval(hours => $4), false)',
     '$4::int IS NULL, false)', SAIDA),
    ('cartao na Meta: uma resposta velha guarda-se na declaracao nova', CARTAO_NA_META,
     'AND pagamento_declarado_em IS NOT DISTINCT FROM $3::timestamptz',
     "AND coalesce($3::text, '') IS NOT NULL", SAIDA),
    ('cartao na Meta: o gate de uma loja aberta muda', CARTAO_NA_META,
     "WHERE g.pagamento_declarado_em IS NOT NULL AND c.fase <> 'activo' AND ${VIVO}\n   AND (x.",
     'WHERE g.pagamento_declarado_em IS NOT NULL AND ${VIVO}\n   AND (x.', SAIDA),
    ('cartao na Meta: escreve-se o gate de quem nada disse', CARTAO_NA_META,
     "WHERE g.pagamento_declarado_em IS NOT NULL AND c.fase <> 'activo' AND ${VIVO}\n   AND (x.",
     "WHERE c.fase <> 'activo' AND ${VIVO}\n   AND (x.", SAIDA),
    ('cartao na Meta: a loja por abrir limita-se', CARTAO_NA_META,
     "AND c.id = g.onboarding_id AND c.fase = 'activo' AND ${VIVO}`;",
     'AND c.id = g.onboarding_id AND ${VIVO}`;', SAIDA),
    ('cartao na Meta: um canal ja restrito troca de motivo', CARTAO_NA_META,
     "AND ${COM_ERRO} AND k.estado = 'ativo'",
     "AND ${COM_ERRO} AND k.estado IN ('ativo', 'restrito')", SAIDA),
    ('cartao na Meta: solta-se um canal limitado por outra razao', CARTAO_NA_META,
     "AND k.estado = 'restrito' AND k.motivo_restricao = 'payment_method'\n  RETURNING",
     "AND k.estado = 'restrito'\n  RETURNING", SAIDA),
    ('cartao na Meta: com a qualidade vermelha solta-se', CARTAO_NA_META,
     "SET estado = CASE WHEN k.quality_rating = 'red' THEN 'restrito' ELSE 'ativo' END",
     "SET estado = 'ativo'", SAIDA),
    ('cartao na Meta: desligar a variavel deixa a loja limitada', CARTAO_NA_META,
     'const COM_ERRO = `$1::text IS NOT NULL AND',
     "const COM_ERRO = `coalesce($1::text, '') IS NOT NULL AND", SAIDA),
    ('cartao na Meta: a espera recomeca com o guia', CARTAO_NA_META,
     'ELSE coalesce(g.numero_ligado_at, g.criado_at) END)',
     'ELSE g.actualizado_at END)', SAIDA),
    ('cartao na Meta: a loja aberta que nao se le nao se conta', CARTAO_NA_META,
     "THEN g.pagamento_tentado_em > now() - interval '1 day' AND",
     'THEN false AND', SAIDA),
    ('cartao na Meta: um passo fechado continua a contar', CARTAO_NA_META,
     "AND x.gate = 'meta_pagamento' AND x.ok) END",
     "AND x.gate = 'meta_pagamento' AND NOT x.ok) END", SAIDA),
    ('cartao na Meta: o 141006 nao se percebe', CARTAO_NA_META,
     'new Set([141006, 131042])',
     'new Set([131042])', SAIDA),
    ('cartao na Meta: a resposta de outra conta serve', CARTAO_NA_META,
     'if (c?.id !== undefined && String(c.id) !== wabaId)',
     "if (c?.id !== undefined && String(c.id) === '')", SAIDA),
    ('cartao na Meta: uma conta bloqueada da limpo', CARTAO_NA_META,
     'if (conta.can_send_message === "AVAILABLE") return',
     'if (conta.can_send_message === "AVAILABLE" || conta.can_send_message === "BLOCKED") return', SAIDA),
    ('cartao na Meta: uma resposta sem a conta da limpo', CARTAO_NA_META,
     'throw new LeituraDoPagamentoError("sem_a_conta")',
     'return "limpo"', SAIDA),
    ('cartao na Meta: uma recusa da limpo', CARTAO_NA_META,
     'if (!resposta.ok) throw new LeituraDoPagamentoError(`recusada_${resposta.status}`);',
     'if (!resposta.ok) return "limpo";', SAIDA),
    ('cartao na Meta: um valor desconhecido da variavel passa por desligado', CARTAO_NA_META,
     'if (quem === undefined) throw new TypeError(`${VARIAVEL_DO_CARTAO} so aceita: ${QUEM_CONFIRMA.join(", ")}`);\n  return quem;',
     'return quem ?? null;', SAIDA),
    # ------------------------------------------------------------- KAM-557: um passo sem quem o chame
    ("loja nova: ninguem propoe os contratos", LOTE_ENTRADA,
     "if (!contratosPropostos) void proporContratos(lote, log)",
     "if (contratosPropostos) void proporContratos(lote, log)", "tests_integracao"),
    ("loja nova: ninguem cria a loja aprovada", LOTE_ENTRADA,
     "processo.cicloDoProvisionamento.agendar(config.intervaloMs,",
     "processo.cicloDoProvisionamento.agendar(2_000_000_000,", "tests_integracao"),
    ("loja nova: ninguem anda com o guia", LOTE_ENTRADA,
     "processo.guia.ciclo.agendar(config.intervaloMs,",
     "processo.guia.ciclo.agendar(2_000_000_000,", "tests_integracao"),
    ("loja nova: ninguem activa a loja", LOTE_ENTRADA,
     "processo.cicloDaActivacao.agendar(config.intervaloMs,",
     "processo.cicloDaActivacao.agendar(2_000_000_000,", "tests_integracao"),
    ("loja nova: ninguem regista a chave dos contactos", "services/onboarding-web/src/provisionamento.ts",
     "if (await identidade.registarPrimeiraChave(ligacao))",
     "if (false)", "tests_integracao"),
    ("primeira chave: uma rotacao a meio conta como base nova", "packages/core-ts/src/identity/consultas.ts",
     "WHERE NOT EXISTS (SELECT 1 FROM platform.hmac_key_versions) ON",
     "WHERE NOT EXISTS (SELECT 1 FROM platform.hmac_key_versions WHERE estado = 'actual') ON", "tests_identidade"),
    # ------------------------------------------------------------- KAM-548
    ("registo do numero: regista-se um numero em coexistencia", REGISTO_DO_NUMERO,
     " AND k.estado NOT IN ('desligado', 'encerrado')\n  JOIN",
     " AND k.estado NOT IN ('desligado', 'encerrado') OR k.tenant_id = o.tenant_id AND k.channel_mode = 'coexistencia'\n  JOIN", SAIDA),
    ("registo do numero: um canal caido regista-se", REGISTO_DO_NUMERO,
     "AND k.estado NOT IN ('desligado', 'encerrado')",
     "AND k.estado <> 'encerrado'", SAIDA),
    ("registo do numero: regista-se por confirmar", REGISTO_DO_NUMERO,
     '\n   AND g.numero_confirmado\n',
     '\n', SAIDA),
    ("registo do numero: pede-se outra vez um registado", REGISTO_DO_NUMERO,
     'WHERE o.registado_em IS NULL AND o.pin_ref',
     'WHERE o.pin_ref', SAIDA),
    ("registo do numero: uma loja encerrada regista-se", REGISTO_DO_NUMERO,
     "WHERE t.id = o.tenant_id AND t.estado = 'encerrado')\n   AND NOT",
     "WHERE t.id = o.tenant_id AND t.estado = 'nunca')\n   AND NOT", SAIDA),
    ("registo do numero: uma loja a encerrar regista-se", REGISTO_DO_NUMERO,
     "AND r.estado <> 'cancelada')",
     "AND r.estado = 'nunca')", SAIDA),
    ("registo do numero: um encerramento cancelado prende a loja", REGISTO_DO_NUMERO,
     " AND r.estado <> 'cancelada')",
     ')', SAIDA),
    ("registo do numero: a tentativa nao fica escrita", REGISTO_DO_NUMERO,
     'SET registo_tentativas = y.registo_tentativas + 1,',
     'SET registo_tentativas = y.registo_tentativas,', SAIDA),
    ("registo do numero: os pedidos a Meta nao se contam", REGISTO_DO_NUMERO,
     ' || $1::timestamptz,\n',
     ',\n', SAIDA),
    ("registo do numero: a espera nao se respeita", REGISTO_DO_NUMERO,
     '(o.registo_proxima_em IS NULL OR o.registo_proxima_em <= $1)',
     '($1::timestamptz IS NOT NULL)', SAIDA),
    ("registo do numero: passa do limite da Meta", REGISTO_DO_NUMERO,
     '< ${PEDIDOS_EM_72H}\n',
     '< 1000\n', SAIDA),
    ("registo do numero: os pedidos velhos contam para sempre", REGISTO_DO_NUMERO,
     "(SELECT count(*) FROM unnest(o.registo_pedidos) h WHERE h > $1::timestamptz - interval '72 hours')",
     'cardinality(o.registo_pedidos)', SAIDA),
    ("registo do numero: duas voltas pedem o mesmo", REGISTO_DO_NUMERO,
     '\n           FOR UPDATE OF o SKIP LOCKED',
     '', SAIDA),
    ("registo do numero: uma resposta velha regista a ligacao nova", REGISTO_DO_NUMERO,
     'registo_motivo = NULL\n WHERE id = $1 AND code_hash = $2',
     'registo_motivo = NULL\n WHERE id = $1 AND $2::bytea IS NOT NULL', SAIDA),
    ("registo do numero: a causa do PIN perde-se na falha seguinte", REGISTO_DO_NUMERO,
     "CASE WHEN registo_motivo = 'pin_recusado' THEN registo_motivo ELSE $3 END",
     '$3', SAIDA),
    ("registo do numero: o bloqueio da Meta nao se guarda", REGISTO_DO_NUMERO,
     'if (motivo === "limite_da_meta") await',
     'if (motivo === "nunca") await', SAIDA),
    ("registo do numero: o que nao chegou a Meta conta", REGISTO_DO_NUMERO,
     'registo_pedidos = registo_pedidos[1:cardinality(registo_pedidos) - 1]',
     'registo_pedidos = registo_pedidos', SAIDA),
    ("registo do numero: 133008 nao se diz ao dono", REGISTO_DO_NUMERO,
     ' || erro.codigo === 133008',
     '', SAIDA),
    ("registo do numero: um codigo negativo rebenta a base", REGISTO_DO_NUMERO,
     'erro.codigo !== null && erro.codigo >= 0',
     'erro.codigo !== null', SAIDA),
    ("registo do numero: usa-se o token de outra loja", REGISTO_DO_NUMERO,
     'doWaba(String(l["waba_id"]), tenantId)',
     'doWaba(String(l["waba_id"]))', SAIDA),
    ("registo do numero: um PIN perdido passa por cofre em baixo", REGISTO_DO_NUMERO,
     '? "pin_perdido" : "cofre"',
     '? "cofre" : "cofre"', SAIDA),
    ("registo do numero: o PIN de uma loja viva apaga-se", REGISTO_DO_NUMERO,
     "WHERE o.pin_ref IS NOT NULL AND t.estado = 'encerrado' ORDER",
     'WHERE o.pin_ref IS NOT NULL ORDER', SAIDA),
    ("registo do numero: o PIN de uma encerrada fica no cofre", REGISTO_DO_NUMERO,
     '    await o.cofre.revogar(ref);\n',
     '', SAIDA),
    ("registo do numero: a base esquece o PIN antes do cofre", REGISTO_DO_NUMERO,
     '    await o.cofre.revogar(ref);\n    await o.sql.query(SQL_ESQUECER_PIN, [ref]);\n',
     '    await o.sql.query(SQL_ESQUECER_PIN, [ref]);\n    await o.cofre.revogar(ref);\n', SAIDA),
    ("registo do numero: religar cunha outro PIN", ONBOARDING_DO_CANAL,
     'const pinRef = anterior?.pin_ref ??',
     'const pinRef =', SAIDA),
    ("registo do numero: religar esquece os pedidos ja feitos", REGISTO_DO_NUMERO,
     'registo_pedidos = $4::timestamptz[]',
     "registo_pedidos = (CASE WHEN $4::timestamptz[] IS NULL THEN '{}' ELSE '{}' END)::timestamptz[]", SAIDA),
    ("registo do numero: um PIN perdido prende a religacao", ONBOARDING_DO_CANAL,
     'if (erro instanceof SecretAusenteError) return null;\n      throw',
     'throw', SAIDA),
    ("registo do numero: religar guarda a espera antiga", CONSULTAS_DO_CANAL,
     '         registo_tentativas = 0,\n',
     '', SAIDA),
    ("registo do numero: religar nao volta a registar", CONSULTAS_DO_CANAL,
     '         registado_em = NULL,\n',
     '', SAIDA),
    ("registo do numero: um 200 sem sucesso conta", "packages/core-ts/src/onboarding/graph.ts",
     'if (String(corpo?.success) !== "true") throw new GraphRecusouError(caminho',
     'if (String(corpo?.success) === "false") throw new GraphRecusouError(caminho', SAIDA),
    ("registo do numero: o PIN recusado nao se le numa loja aberta", "packages/core-ts/src/guia/guia.ts",
     ' || guia.registoMotivo === "pin_recusado"',
     '', SAIDA),
    # ------------------------------------------------------------- KAM-547
    ("activacao: um texto de ensaio conta em producao", SINAIS_DA_ACTIVACAO,
     "this.#aceitaEnsaio = ambienteQueAvisa(ambiente);",
     "this.#aceitaEnsaio = ambienteQueAvisa(ambiente) || true;",
     "tests_lote"),
    ("activacao: um contrato por aceitar passa", SINAIS_DA_ACTIVACAO,
     "l.em_falta.length > 0",
     "l.em_falta.length > 9",
     "tests_lote"),
    ("activacao: um canal com restricao liga-se sem ela", SINAIS_DA_ACTIVACAO,
     "CASE WHEN c.motivo_restricao IS NULL AND c.quality_rating IS DISTINCT FROM 'red' THEN 'ativo' ELSE 'restrito' END",
     "'ativo'",
     "tests_lote"),
    ("activacao: um numero por confirmar liga-se", SINAIS_DA_ACTIVACAO,
     "AND NOT g.numero_confirmado",
     "AND false",
     "tests_lote"),
    ("activacao: a loja activa-se e o canal fica por ligar", "packages/core-ts/src/activacao/gates.ts",
     "await this.#d.canais.ligar(caso.tenantId);",
     "await Promise.resolve();",
     "tests_lote"),
    ("activacao: o aviso entregue vale pela resposta", "packages/core-ts/src/activacao/observador_sql.ts",
     "AND o.idempotency_key IN (r.chave, r.chave || '${SUFIXO_DO_REENVIO}')",
     "",
     "tests_lote"),
    ("activacao: um erro ao activar desfaz o teste passado", "packages/core-ts/src/activacao/ciclo.ts",
     'await lote.query("ROLLBACK TO SAVEPOINT activar");',
     "throw erro;",
     "tests_lote"),
    ("teste do dono: qualquer conversa da loja passa", "packages/core-ts/src/chr/consultas.ts",
     "       AND v.teste_recebido_at >= s.iniciada_em) AS aberto",
     "       ) AS aberto",
     "tests_lote"),
    ("teste do dono: passa depois da janela", "packages/core-ts/src/chr/consultas.ts",
     "AND s.expira_em >= $3",
     "",
     "tests_lote"),
    ("teste do dono: o assistente serve uma loja por activar", "libs/py-core/src/kamba_core/ten/consultas.py",
     "AND now() BETWEEN s.iniciada_em AND s.expira_em",
     "",
     "tests_ten"),
    ("teste do dono: um teste fechado ainda abre o assistente", "libs/py-core/src/kamba_core/ten/consultas.py",
     "AND s.resultado = 'pendente'",
     "",
     "tests_ten"),
    # ------------------------------------------------------------- KAM-553
    ("fora das 24 h: a mensagem muda o que sai na janela", FORA_DA_JANELA_NO_AGR,
     "        opcoes=notificacao.opcoes,\n", "", AGR_UNIT),
    ("fora das 24 h: o que ja nao e verdade leva a mensagem", AG_EVT_HANDLERS,
     "if fora_da_janela.estado not in AINDA_E_VERDADE.get(", "if False and fora_da_janela.estado not in AINDA_E_VERDADE.get(", AGR_UNIT),
    ("fora das 24 h: o que ja nao e verdade cala o texto de hoje", AG_EVT_HANDLERS,
     "        # disputa e um facto), e com ela fechada nao sai nada e a loja ve o cliente por avisar.\n        return accoes\n",
     "        # disputa e um facto), e com ela fechada nao sai nada e a loja ve o cliente por avisar.\n"
     "        return AccoesDoEvento(dono_por=accoes.dono_por)\n", AGR_UNIT),
    ("fora das 24 h: a falta sem saidas sai tambem com a janela aberta", AG_EVT_HANDLERS,
     "            so_fora_da_janela=True,\n", "", AGR_UNIT),
    ("fora das 24 h: a conversa passa a um colega sem o cliente saber", CONSUMO_NO_AGR,
     "if accoes.em_vez_da_passagem is None:\n            raise", "if True:\n            raise", AGR_UNIT),
    ("fora das 24 h: a janela que abriu leva o texto da passagem", AG_PELA_RESPOSTA,
     "if notificacao.so_fora_da_janela:", "if False:", AGR_UNIT),
    ("fora das 24 h: o pronto para entrega diz que se vai levantar", FORA_DA_JANELA_NO_AGR,
     ' and lida.entrega_modo == "levantamento"', "", AGR_UNIT),
    ("fora das 24 h: o numerario leva as instrucoes de quem transfere", FORA_DA_JANELA_NO_AGR,
     "if cobranca is None or cobranca.metodo == _EM_NUMERARIO:", "if cobranca is None:", AGR_UNIT),
    ("fora das 24 h: o valor e o prazo trocados", FORA_DA_JANELA_NO_AGR,
     "(numero, kz_display(cobranca.valor_minor), datahora_display(cobranca.valida_ate))",
     "(numero, datahora_display(cobranca.valida_ate), kz_display(cobranca.valor_minor))", AGR_UNIT),
    ("fora das 24 h: os expirados que faltam nao se contam", FORA_DA_JANELA_NO_AGR,
     "if quantos <= len(numeros) else", "if True else", AGR_UNIT),
    ("fora das 24 h: varios expirados voltam a sair so na janela", GUARDADOS_NO_AGR,
     "    if modelo is not None:\n        cliente = com_modelo(cliente, modelo)", "    if False:\n        cliente = com_modelo(cliente, modelo)", AGR_UNIT),
    ("fora das 24 h: sai com a flag desligada", CONSUMO_NO_AGR,
     "fora_da_janela=lida if self._fora_da_janela else None", "fora_da_janela=lida", AGR_UNIT),
    ("fora das 24 h: o aviso guardado nao leva a mensagem", CONSUMO_NO_AGR,
     "fora_da_janela=encomenda if self._fora_da_janela else None", "fora_da_janela=None", AGR_UNIT),
    # ------------------------------------------------------------- KAM-550
    ("templates da loja: pede-se sem perguntar se la esta", MODELOS_NA_META,
     "if (laEsta !== undefined) {",
     "if (false && laEsta !== undefined) {",
     "tests_lote"),
    ("templates da loja: um nome parecido passa pelo pedido", MODELOS_NA_META,
     "t?.name === modelo.nome && t?.language",
     "t?.language",
     "tests_lote"),
    ("templates da loja: a apagada pede-se outra vez", MODELOS_NA_META,
     """} else if (l["meta_template_id"] !== null) {""",
     """} else if (l["meta_template_id"] === 0) {""",
     "tests_lote"),
    ("templates da loja: um texto trocado envia-se", MODELOS_NA_META,
     "WHEN $6 = 'marketing' OR $9 <> $10 THEN",
     "WHEN $6 = 'marketing' AND $9 <> $10 THEN",
     "tests_lote"),
    ("templates da loja: a leitura velha escreve sobre o aviso da Meta", MODELOS_NA_META,
     "AND t.waba_id = $4 AND t.updated_at = $11::timestamptz",
     "AND t.waba_id = $4 AND $11::text IS NOT NULL",
     "tests_lote"),
    ("templates da loja: trata-se um numero por confirmar", MODELOS_NA_META,
     "WHERE g.numero_confirmado AND g.estado IN",
     "WHERE g.estado IN",
     "tests_lote"),
    ("templates da loja: uma conta que o canal nao tem", MODELOS_NA_META,
     "\n                      AND k.waba_id = g.waba_id AND k.estado IN",
     "\n                      AND k.estado IN",
     "tests_lote"),
    ("templates da loja: a que ninguem pediu nao se ve", MODELOS_NA_META,
     "WHERE t.name IS NULL OR (t.status = 'pending'",
     "WHERE (t.status = 'pending'",
     "tests_lote"),
    ("templates da loja: a pausa nossa levanta-se sozinha", MODELOS_NA_META,
     "AND t.status = 'paused' AND t.quality = 'red' THEN t.status",
     "AND false THEN t.status",
     "tests_lote"),
    ("templates da loja: o bloqueio por marketing levanta-se com o texto", MODELOS_NA_META,
     "CASE WHEN t.category = 'marketing' AND t.bloqueado_em IS NOT NULL THEN t.category ELSE $6 END",
     "$6",
     "tests_lote"),
    ("templates da loja: a espera recomeca em cada leitura", MODELOS_NA_META,
     "coalesce(t.pendente_at, now()) END,",
     "now() END,",
     "tests_lote"),
    ("templates da loja: um aviso da conta antiga mexe na nova", "packages/core-ts/src/avisos_meta/aplicar.ts",
     "AND lang = $3 AND waba_id <> $4`",
     "AND lang = $3 AND waba_id = '' AND $4::text <> ''`",
     "tests_lote"),
    ("templates da loja: a aplicacao cria linhas", REV_TEMPLATES_DA_LOJA,
     "GRANT UPDATE (motivo) ON",
     "GRANT INSERT, UPDATE (motivo) ON",
     "tests"),
    ("avisos do guia: um lembrete por volta", AVISOS_DO_LOTE,
     "WHERE a.onboarding_id = c.id AND a.aviso = x.aviso AND a.criado_at >= coalesce(g.iniciado_at, '-infinity'))",
     "WHERE false AND a.aviso = x.aviso)",
     "tests_lote"),
    ("avisos do guia: calam-se quando o registo avanca", AVISOS_DO_LOTE,
     "('aguarda_es', 'aguarda_catalogo', 'aguarda_teste')",
     "('aguarda_es')",
     "tests_lote"),
    ("avisos do guia: o lembrete sai logo", AVISOS_DO_LOTE,
     "greatest(g.numero_ligado_at, g.iniciado_at) <= now() - interval",
     "g.numero_ligado_at > now() - interval",
     "tests_lote"),
    # ------------------------------------------------------------- KAM-538
    ("avisos do registo: a aplicacao muda o aviso todo", REV_AVISOS_DO_REGISTO,
     "UPDATE (enviado_at) ON {AVISOS} TO kamba_app",
     "UPDATE ON {AVISOS} TO kamba_app",
     "tests"),
    ("avisos do registo: a descida deixa linhas que a regra recusa", REV_AVISOS_DO_REGISTO,
     '    op.execute(f"ALTER TABLE {AVISOS} NO FORCE ROW LEVEL SECURITY")\n',
     "",
     "tests"),
    ("avisos do registo: o velho sai depois do novo", "services/onboarding-web/src/lote/documentos/avisos.ts",
     "(a.tentativas > 0 AND EXISTS (",
     "(false AND EXISTS (",
     "tests_integracao"),
    ("avisos do registo: quem manda nao escreve que saiu", "services/onboarding-web/src/documentos/rotas.ts",
     "await o.aviso.enviado(id, onboardingId).catch(",
     "await Promise.resolve().catch(",
     "tests_integracao"),
    ("avisos do registo: um cancelado diz-se aprovado", "services/onboarding-web/src/lote/documentos/avisos.ts",
     "WHEN c.fase = 'cancelado' THEN 'cancelado'",
     "WHEN c.fase = 'cancelado' THEN 'aprovado'",
     "tests_integracao"),
    ("recurso: uma volta do lote pelo meio recusa-o outra vez", "services/onboarding-web/src/lote/documentos/servico.ts",
     "      await this.#o.lote.query(SQL_REABRIR, [onboardingId]);\n      return true;",
     "      return true;",
     "tests_integracao"),
    ("voltar: o dono entra no registo de outro", "services/onboarding-web/src/lote/documentos/servico.ts",
     "WHERE c.nif_hmac = ANY($1::bytea[])\n     AND c.fase NOT IN ('registo'",
     "WHERE $1::bytea[] IS NOT NULL\n     AND c.fase NOT IN ('registo'",
     "tests_integracao"),
    ("voltar: um registo por confirmar esconde o do dono", "services/onboarding-web/src/lote/documentos/servico.ts",
     "AND c.fase NOT IN ('registo', 'otp_pendente') AND",
     "AND",
     "tests_integracao"),
    ("avisos do registo: um aviso que ja nao e verdade sai", "services/onboarding-web/src/lote/documentos/avisos.ts",
     "WHEN 'ligar_numero' THEN (f.fase = 'aguarda_es' AND NOT EXISTS (",
     "WHEN 'ligar_numero' THEN (true OR NOT EXISTS (",
     "tests"),
    ("documentos: qualquer registo do mesmo NIF conta como o mesmo dono", "packages/core-ts/src/kyc/sql.ts",
     "outro.nif_hmac = este.nif_hmac AND outro.phone_hmac = este.phone_hmac",
     "outro.nif_hmac = este.nif_hmac",
     "tests"),
    ("documentos: um registo recusado deixa de contar como repetido", "packages/core-ts/src/kyc/sql.ts",
     "outro.fase IN ('cancelado', 'abandonado'))`;",
     "outro.fase IN ('cancelado', 'abandonado', 'rejeitado'))`;",
     "tests"),
    ("estado: um recurso decidido e por aplicar deixa de esperar", "services/onboarding-web/src/lote/documentos/estado.ts",
     "OR (r.estado = 'decidido_final' AND r.efeito_pendente_at IS NOT NULL)",
     "OR false",
     "tests_integracao"),
    # ------------------------------------------------------------- KAM-444
    ("contratos: aceita-se um texto que nao se abriu", "packages/core-ts/src/contratos/aceite.ts",
     "  for (const tipo of porAceitar) {\n    const documento = vigentes.get(tipo) as Documento;\n    const aberto",
     "  for (const tipo of porAceitar.slice(1)) {\n    const documento = vigentes.get(tipo) as Documento;\n    const aberto",
     "tests_integracao"),
    ("contratos: uma versao nova nao volta a pedir o aceite", "packages/core-ts/src/contratos/aceite.ts",
     "TIPOS.filter((tipo) => !aceites.has((vigentes.get(tipo) as Documento).documentId))",
     "TIPOS.filter((tipo) => aceites.size === 0 && vigentes.has(tipo))",
     "tests_integracao"),
    ("contratos: um registo fechado ainda aceita", "services/onboarding-web/src/contratos/servico.ts",
     "if (leitura.fechado) return { aceite: false, motivo: \"fechado\" };",
     "",
     "tests_integracao"),
    ("contratos: o texto que se mostra nao diz o que mudou", "services/onboarding-web/src/contratos/servico.ts",
     "anterior === undefined || aceites.some(",
     "anterior !== undefined || aceites.some(",
     "tests_integracao"),
    # ------------------------------------------------------------- KAM-545
    ("entrada: o codigo vai para o numero do registo depois da troca", "packages/core-ts/src/inscricao/sql.ts",
     'if (troca !== undefined) return abrir(tenant, String(troca["change_id"]), troca["telefone_enc"]);',
     "",
     CHR),
    ("entrada: o numero antigo ainda encontra a loja", REV_ENTRADA_DO_DONO,
     "\n               AND NOT EXISTS (SELECT 1 FROM {TROCAS} t WHERE t.tenant_id = c.tenant_id AND t.estado = 'feita')",
     "",
     CHR),
    ("entrada: o primeiro de dois numeros novos ainda encontra a loja", REV_ENTRADA_DO_DONO,
     "AND (n.decidido_at, n.change_id) > (t.decidido_at, t.change_id))) x",
     "AND false)) x",
     CHR),
    ("entrada: um codigo que foi ao numero antigo ainda serve", "packages/core-ts/src/inscricao/sql.ts",
     "AND (t.telefone_hmac = ANY(o.destinos)) IS NOT TRUE)`;",
     "AND false)`;",
     CHR),
    ("entrada: quem entra nao espera pela troca", "packages/core-ts/src/inscricao/sql.ts",
     "          await tx.query(SQL_ESPERAR_PELA_TROCA, [tenant]);\n          return linhas(tx, SQL_TROCOU_DESDE",
     "          return linhas(tx, SQL_TROCOU_DESDE",
     CHR),
    ("entrada: a troca nao espera por quem entra", "packages/core-ts/src/dono/sql.ts",
     "        await tx.query(SQL_TRANCAR_A_ENTRADA, [tenantId]);\n        const [feita]",
     "        const [feita]",
     CHR),
    ("entrada: a sessao do painel sobrevive a troca", "services/onboarding-web/src/painel/revogacoes_sql.ts",
     "estado = 'feita' AND decidido_at >= to_timestamp($3))",
     "estado = 'feita' AND false AND decidido_at >= to_timestamp($3))",
     CHR),
    ("entrada: uma troca sem o numero guardado deixa entrar", "services/onboarding-web/src/painel/revogacoes_sql.ts",
     "SELECT telefone_enc IS NULL FROM",
     "SELECT false FROM",
     CHR),
    ("entrada: a sessao do registo sobrevive a uma troca sem o numero guardado", "packages/core-ts/src/inscricao/sql.ts",
     "(t.decidido_at >= $2 OR t.telefone_enc IS NULL))",
     "(t.decidido_at >= $2))",
     CHR),
    ("entrada: guardar o numero nao fecha o que o antigo abriu", "packages/core-ts/src/dono/sql.ts",
     "SET telefone_enc = $3, decidido_at = $4\n",
     "SET telefone_enc = $3, decidido_at = coalesce(decidido_at, $4)\n",
     CHR),
    # ------------------------------------------------------------- KAM-551
    ("troca: o dono conclui a troca que outra pessoa abriu", "packages/core-ts/src/dono/troca.ts",
     "    if (!confere(novo, viva.telefoneHmac)) return { estado: \"recusada\", veredicto: \"novo_diferente\" };\n    const feita",
     "    const feita",
     CHR),
    ("troca: o codigo do numero antigo conclui a troca de outra pessoa", "packages/core-ts/src/dono/troca.ts",
     "    if (!confere(novo, viva.telefoneHmac)) return { estado: \"recusada\", veredicto: \"novo_diferente\" };\n    if (!confere(telefone",
     "    if (!confere(telefone",
     CHR),
    # ------------------------------------------------------------- KAM-552
    ("sms do dono: o numero de antes da troca continua a receber", "packages/core-ts/src/avisos/consultas.ts",
     "SELECT t.telefone_enc IS NULL OR t.decidido_at >= c.verificado_at FROM",
     "SELECT t.telefone_enc IS NULL FROM",
     "tests_avisos"),
    ("sms do dono: a troca muda um numero confirmado depois dela", "packages/core-ts/src/avisos/contacto_sms.ts",
     "AND c.verificado_at <= t.em",
     "",
     "tests_avisos"),
    ("sms do dono: o numero novo fica com a hora da troca, e nao recebe", "packages/core-ts/src/avisos/contacto_sms.ts",
     "greatest($3::timestamptz, t.em + interval '1 millisecond')",
     "$3::timestamptz",
     "tests_avisos"),
    ("sms do dono: uma troca sem o numero guardado deixa receber", "packages/core-ts/src/avisos/consultas.ts",
     "SELECT t.telefone_enc IS NULL OR",
     "SELECT",
     "tests_avisos"),
    ("sms do dono: uma sessao de antes da troca ainda prova", "packages/core-ts/src/avisos/contacto_sms.ts",
     "AND t.estado = 'feita' AND t.decidido_at >= $4)",
     "AND false AND t.decidido_at >= $4)",
     "tests_avisos"),
    ("sms do dono: uma passagem atrasada repoe o numero do meio", "packages/core-ts/src/avisos/contacto_sms.ts",
     "AND t.telefone_hmac = ANY($4::text[])",
     "AND cardinality($4::text[]) > 0",
     "tests_avisos"),
    ("sms do dono: o que se disse ao de antes conta como dito ao novo", "packages/core-ts/src/avisos/sms.ts",
     "AND n.criado_at > ${DESDE_A_TROCA}) AS ultimo_saido",
     ") AS ultimo_saido",
     "tests_avisos"),
    # ------------------------------------------------------------- KAM-580
    ("email de entrada: um email de antes da troca de numero manda o codigo", "packages/core-ts/src/avisos/contacto_email.ts",
     'if (l === null || !l.provado || l.doAnterior || l.email === null) return "sem_email";',
     'if (l === null || !l.provado || l.email === null) return "sem_email";',
     "tests_avisos"),
    ("email de entrada: um email retirado a meio abre o painel", "packages/core-ts/src/avisos/contacto_email.ts",
     "return agora !== null && agora.provado && !agora.doAnterior && Buffer.compare(agora.cifrado, antes.cifrado) === 0;",
     "return true;",
     "tests_avisos"),
    ("email de entrada: os limites sao os mesmos dos SMS", "packages/core-ts/src/avisos/contacto_email.ts",
     "contadores: contaDoEmail(contadores, finalidade),",
     "contadores,",
     "tests_avisos"),
    ("email de entrada: quem gasta os de entrar impede o dono de mudar o email", "packages/core-ts/src/avisos/contacto_email.ts",
     "contadores: contaDoEmail(contadores, finalidade),",
     'contadores: contaDoEmail(contadores, "prova"),',
     "tests_avisos"),
    ("sms do dono: feita a troca, ninguem passa os avisos", "services/onboarding-web/src/server.ts",
     'if (destino === "numero_antigo" && momento === "feita") await passarOsAvisos(tenantId);',
     "",
     "tests_integracao"),
    ("sms do dono: a passagem que falhou nao se repete na entrada", "services/onboarding-web/src/server.ts",
     "    await passarOsAvisos(tenantId, telefone);\n",
     "",
     "tests_integracao"),
    # ------------------------------------------------------------- KAM-546
    ("contratos: um texto de ensaio publica-se em producao", REV_CONTRATOS,
     "p_ambiente = 'prod' AND {ENSAIO_A_PUBLICAR}",
     'false',
     "tests_pagamentos"),
    ("contratos: publica-se um texto que nao e o que se viu", REV_CONTRATOS,
     'IS DISTINCT FROM p_sha256 THEN',
     'IS NULL THEN',
     "tests_pagamentos"),
    ("contratos: uma versao recua", REV_CONTRATOS,
     "string_to_array(d.versao, '.')::numeric[] > string_to_array(v_proposta.versao, '.')::numeric[])",
     'd.versao > v_proposta.versao)',
     "tests_pagamentos"),
    ("contratos: uma data no passado serve", REV_CONTRATOS,
     'v_desde < now() THEN',
     'false THEN',
     "tests_pagamentos"),
    ("contratos: um ano trocado tranca o contrato", REV_CONTRATOS,
     'v_desde > now() + {PRAZO} THEN',
     'false THEN',
     "tests_pagamentos"),
    ("contratos: uma versao mais velha volta a valer", REV_CONTRATOS,
     'AND d.vigente_desde >= v_desde) THEN',
     'AND false) THEN',
     "tests_pagamentos"),
    ("contratos: duas pessoas publicam ao mesmo tempo", REV_CONTRATOS,
     'WHERE p.tipo = p_tipo FOR UPDATE;',
     'WHERE p.tipo = p_tipo;',
     "tests_pagamentos"),
    ("contratos: o lote publica um texto a serio", REV_CONTRATOS,
     "NEW.versao NOT LIKE '0.%' OR NEW.vigente_desde",
     'NEW.vigente_desde',
     "tests_pagamentos"),
    ("contratos: a frase de ensaio passa a frente de um texto a serio", REV_CONTRATOS,
     "AND d.versao NOT LIKE '0.%' AND d.vigente_desde <= now())) THEN",
     'AND false)) THEN',
     "tests_pagamentos"),
    ("contratos: um registo que ainda nao e loja nao se conta", REV_CONTRATOS,
     'FILTER (WHERE t.id IS NULL) AS registos',
     'FILTER (WHERE false) AS registos',
     "tests_pagamentos"),
    ("contratos: publica-se sem ter visto o texto", "infra/modules/host-base/kamba_breakglass.py",
     'if not vista or vista != versao:',
     'if vista and vista != versao:',
     "tests_pagamentos"),
    ("contratos: um texto que nao bate com o manifesto propoe-se", "services/onboarding-web/src/lote/contratos.ts",
     'if (sha256.toString("hex") !== ultima.sha256)',
     'if (false)',
     "tests_lote"),
    # ------------------------------------------------------------- KAM-556
    ("sem telemovel: uma pessoa confirma duas vezes", REV_DONO_SEM_TELEMOVEL,
     'v_pedido.primeira_por = v_operador THEN',
     'false THEN',
     "tests_pagamentos"),
    ("sem telemovel: confirma-se sem ver o bilhete", REV_DONO_SEM_TELEMOVEL,
     'ELSIF NOT EXISTS (SELECT 1 FROM platform.kyc_acesso a',
     'ELSIF false AND NOT EXISTS (SELECT 1 FROM platform.kyc_acesso a',
     "tests_pagamentos"),
    ("sem telemovel: um bilhete visto antes do pedido serve", REV_DONO_SEM_TELEMOVEL,
     'AND a.usado_at >= v_pedido.criado_at) THEN',
     'AND a.usado_at IS NOT NULL) THEN',
     "tests_pagamentos"),
    ("sem telemovel: o bilhete visto por outra pessoa serve", REV_DONO_SEM_TELEMOVEL,
     "a.operador = v_operador AND k.doc_tipo = 'bi'",
     "k.doc_tipo = 'bi'",
     "tests_pagamentos"),
    ("sem telemovel: outro documento serve de bilhete", REV_DONO_SEM_TELEMOVEL,
     "a.operador = v_operador AND k.doc_tipo = 'bi'",
     'a.operador = v_operador',
     "tests_pagamentos"),
    ("sem telemovel: um pedido caducado ainda se confirma", REV_DONO_SEM_TELEMOVEL,
     "v_pedido.estado <> 'aberta' OR v_pedido.expira_em <= now()",
     "v_pedido.estado <> 'aberta'",
     "tests_pagamentos"),
    ("sem telemovel: o painel fica aberto a quem tem o telemovel", REV_DONO_SEM_TELEMOVEL,
     'SET ate = greatest(r.ate, EXCLUDED.ate)',
     'SET ate = r.ate',
     "tests_pagamentos"),
    ("sem telemovel: uma metade so basta", REV_DONO_SEM_TELEMOVEL,
     'p.primeira_sha256 = p_uma AND p.segunda_sha256 = p_outra)',
     'p.primeira_sha256 = p_uma)',
     "tests_pagamentos"),
    ("sem telemovel: um codigo fora do prazo serve", REV_DONO_SEM_TELEMOVEL,
     "AND p.estado IN ('confirmada', 'feita') AND p.expira_em > now();",
     "AND p.estado IN ('confirmada', 'feita');",
     "tests_pagamentos"),
    ("sem telemovel: a variavel fica ligada depois da procura", REV_DONO_SEM_TELEMOVEL,
     "PERFORM set_config('app.leitura_recuperacoes', 'off', true);\n          RETURN;",
     'RETURN;',
     "tests_pagamentos"),
    ("sem telemovel: um registo por aprovar abre um pedido", REV_DONO_SEM_TELEMOVEL,
     "c.tenant_id = p_loja AND c.fase = 'activo'",
     'c.tenant_id = p_loja',
     "tests_pagamentos"),
    ("sem telemovel: abre-se sem bilhete guardado", REV_DONO_SEM_TELEMOVEL,
     "k.tenant_id = p_loja AND k.doc_tipo = 'bi'",
     'k.tenant_id = p_loja',
     "tests_pagamentos"),
    ("sem telemovel: o bilhete ve-se com o pedido ja fechado", REV_DONO_SEM_TELEMOVEL,
     "p.tenant_id = k.tenant_id AND p.estado = 'aberta' AND p.expira_em > now()",
     'p.tenant_id = k.tenant_id',
     "tests_pagamentos"),
    ("sem telemovel: com o pedido veem-se todos os documentos", REV_DONO_SEM_TELEMOVEL,
     "OR (k.doc_tipo = 'bi' AND EXISTS",
     'OR (true AND EXISTS',
     "tests_pagamentos"),
    ("sem telemovel: parar deixa a troca a espera", REV_DONO_SEM_TELEMOVEL,
     "WHERE c.pedido = {PEDIDO_DA_TROCA} AND c.estado IN ('pedida', 'pendente');",
     'WHERE false;',
     "tests_pagamentos"),
    ("sem telemovel: para-se uma troca ja feita", REV_DONO_SEM_TELEMOVEL,
     "AND NOT EXISTS (SELECT 1 FROM {TROCAS} c WHERE c.pedido = {PEDIDO_DA_TROCA} AND c.estado = 'feita')",
     'AND true',
     "tests_pagamentos"),
    ("sem telemovel: a consola mostra o codigo inteiro a quem confirma", "infra/modules/host-base/kamba_breakglass.py",
     '"".join(secrets.choice(LETRAS_DO_CODIGO) for _ in range(12))',
     '"ABCDEFGHJKLM"',
     "tests_pagamentos"),
    ("sem telemovel: um pedido com a troca feita prende a loja", REV_DONO_SEM_TELEMOVEL,
     "SET estado = 'feita', decidido_at = now()\n           WHERE tenant_id = p_loja",
     "SET estado = 'feita', decidido_at = now()\n           WHERE false",
     "tests_pagamentos"),
    ("sem telemovel: a troca de um pedido caducado fica viva", REV_DONO_SEM_TELEMOVEL,
     "v_pedido.estado = 'caducada' AND c.tenant_id = p_loja",
     'false',
     "tests_pagamentos"),
    ("sem telemovel: a metade perdida nao se diz", "infra/modules/host-base/kamba_breakglass.py",
     '            if metade:\n',
     '            if False:\n',
     "tests_pagamentos"),
    ("sem telemovel: a sessao do registo reabre o painel", "packages/core-ts/src/inscricao/sql.ts",
     'r.ate >= floor(extract(epoch FROM $2::timestamptz))',
     'false',
     CHR),
    ("sem telemovel: o painel conclui a troca que a KAMBA abriu", "packages/core-ts/src/dono/troca.ts",
     'viva.estado !== "pendente" || daKamba(viva) !== this.#recuperacoes) {',
     'viva.estado !== "pendente") {',
     CHR),
    ("sem telemovel: cancelada no painel, as metades ainda servem", "packages/core-ts/src/dono/recuperacao.ts",
     'if (ponto.troca?.estado === "cancelada") return { estado: "recusada", motivo: "cancelada" };',
     '',
     CHR),
    ("sem telemovel: as 72 horas contam sem o aviso ter saido", "packages/core-ts/src/dono/recuperacao.ts",
     'if (avisadoEm === null) return null;',
     'if (avisadoEm === null) return prazoDaTroca;',
     CHR),
    ("sem telemovel: as 72 horas contam desde o codigo e nao desde o aviso", "packages/core-ts/src/dono/recuperacao.ts",
     'new Date(Math.max(prazoDaTroca.getTime(), avisadoEm.getTime() + ESPERA_DA_TROCA_MS))',
     'prazoDaTroca',
     CHR),
    ("sem telemovel: o prazo do pedido encolhe", "packages/core-ts/src/dono/recuperacao.ts",
     'expira_em = greatest(expira_em, $3)',
     'expira_em = $3',
     CHR),
    ("sem telemovel: um segundo aviso recomeca as 72 horas", "packages/core-ts/src/dono/recuperacao.ts",
     'avisado_em = coalesce(avisado_em, $3)',
     'avisado_em = $3',
     CHR),
    ("sem telemovel: um aviso recusado conta como dito", "services/onboarding-web/src/server.ts",
     "  let saiu = false;\n",
     "  let saiu = true;\n",
     "tests_integracao"),
    ("sem telemovel: o aviso ao numero antigo nao sai", "services/onboarding-web/src/server.ts",
     'avisar: ({ tenantId }) => avisarDaTroca(tenantId),',
     'avisar: async () => true,',
     "tests_integracao"),
    # ------------------------------------------------------------- KAM-558
    ("autorizacao da APD: a mesma pessoa propoe e confirma", REV_AUTORIZACAO_DA_APD,
     "ELSIF v_pedida.proposta_por = v_operador THEN",
     "ELSIF false THEN",
     "tests_pagamentos"),
    ("autorizacao da APD: confirma-se com outro ficheiro", REV_AUTORIZACAO_DA_APD,
     "p_apd_ref IS DISTINCT FROM v_pedida.apd_ref OR p_sha256 IS DISTINCT FROM v_pedida.documento_sha256",
     "p_apd_ref IS DISTINCT FROM v_pedida.apd_ref",
     "tests_pagamentos"),
    ("autorizacao da APD: confirma-se com outra referencia", REV_AUTORIZACAO_DA_APD,
     "p_apd_ref IS DISTINCT FROM v_pedida.apd_ref OR p_sha256 IS DISTINCT FROM v_pedida.documento_sha256",
     "p_sha256 IS DISTINCT FROM v_pedida.documento_sha256",
     "tests_pagamentos"),
    ("autorizacao da APD: a base aceita-a sem as garantias do fornecedor", REV_AUTORIZACAO_DA_APD,
     "IF p_retencao_zero IS NOT TRUE OR p_sem_treino IS NOT TRUE THEN",
     "IF false THEN",
     "tests_pagamentos"),
    ("autorizacao da APD: retirar nao chega a porta", REV_AUTORIZACAO_DA_APD,
     "AND d.purpose = v_pedida.purpose AND d.status = 'autorizado';",
     "AND d.purpose = v_pedida.purpose AND false;",
     "tests_pagamentos"),
    ("autorizacao da APD: a lista mostra o resumo inteiro a quem confirma", REV_AUTORIZACAO_DA_APD,
     "left(encode(a.documento_sha256, 'hex'), 8)",
     "encode(a.documento_sha256, 'hex')",
     "tests_pagamentos"),
    ("autorizacao da APD: um pais retirado fecha o fornecedor para sempre", REV_AUTORIZACAO_DA_APD,
     "IF v_pedida.so_neste_pais THEN",
     "IF false THEN",
     "tests_pagamentos"),
    ("autorizacao da APD: um pais negado sai da conta", REV_AUTORIZACAO_DA_APD,
     "AND d.country <> v_pedida.country AND d.status = 'revogado';",
     "AND d.country <> v_pedida.country;",
     "tests_pagamentos"),
    ("autorizacao da APD: renovar faz das chamadas antigas violacoes", REV_AUTORIZACAO_DA_APD,
     "AND a.confirmada_em <= c.ts AND",
     "AND false AND",
     "tests_pagamentos"),
    ("autorizacao da APD: o que ninguem registou nao se ve", REV_AUTORIZACAO_DA_APD,
     "WHERE d.tenant_id IS NULL AND d.status = 'autorizado' AND NOT EXISTS (",
     "WHERE false AND NOT EXISTS (",
     "tests_pagamentos"),
    ("autorizacao da APD: a consola diz que abriu com outro pais fechado", REV_AUTORIZACAO_DA_APD,
     "RETURN 'autorizacao_fechada_por_outro_pais';",
     "RETURN 'autorizacao_em_vigor';",
     "tests_pagamentos"),
    ("autorizacao da APD: a politica deixa escrever numa loja", REV_AUTORIZACAO_DA_APD,
     "\"WITH CHECK (tenant_id IS NULL AND current_setting",
     "\"WITH CHECK (current_setting",
     "tests_pagamentos"),
    ("autorizacao da APD: propoe-se sem o ficheiro", PORTAO,
     'if not re.fullmatch(r"[0-9a-f]{64}", sha256):',
     "if False:",
     "tests_pagamentos"),
    ("autorizacao da APD: confirma-se sem ter visto a lista", PORTAO,
     "if pedido.dados[0] not in vistos:\n                        dizer(DESFECHOS[\"autorizacao_por_ver\"])",
     "if False:\n                        dizer(DESFECHOS[\"autorizacao_por_ver\"])",
     "tests_pagamentos"),
    # ------------------------------------------------------------- KAM-503
    ("nome por rever: um nome que ninguem leu abre caso", REV_REVER_NOMES,
     "AND platform.oferta_publicavel(o.tenant_id, o.sku, o.nome) = 'por_rever') p",
     'AND platform.oferta_publicavel(o.tenant_id, o.sku, o.nome) IS NOT NULL) p',
     "tests_lote"),
    ("nome por rever: dois produtos com o mesmo nome sao um caso", REV_REVER_NOMES,
     'p.sku || chr(31) || s.versao_politica',
     's.versao_politica',
     "tests_lote"),
    ("nome por rever: um nome sem caso nunca fica parado", REV_REVER_NOMES,
     "CASE WHEN r.id IS NULL THEN d.desde < now() - interval '1 hour'",
     'CASE WHEN r.id IS NULL THEN false',
     "tests_lote"),
    ("nome por rever: um caso por decidir nunca fica parado", REV_REVER_NOMES,
     'ELSE r.sla_alerta_at < now() END AS parado',
     'ELSE false END AS parado',
     "tests_lote"),
    ("nome por rever: uma decisao por aplicar nunca fica parada", REV_REVER_NOMES,
     "                        < now() - interval '1 hour'\n",
     "                        < now() - interval '100 years'\n",
     "tests_lote"),
    ("nome por rever: um caso na triagem nunca fica parado", REV_REVER_NOMES,
     "r.criado_at < now() - interval '3 days'",
     'false',
     "tests_lote"),
    ("nome por rever: um produto arquivado continua a espera", REV_REVER_NOMES,
     "WHERE o.estado IN ('rascunho', 'pausado') AND o.deleted_at IS NULL\n                   AND EXISTS",
     'WHERE o.deleted_at IS NULL\n                   AND EXISTS',
     "tests_lote"),
    ("nome por rever: o processo de lote nao abre casos", PROCESSO_DE_LOTE_TS,
     '    nomes: (limite) => abrirNomes({ cliente: o.lote, servico, limite, versaoPolitica: politicaCorrente().versao }),\n',
     '',
     "tests_lote"),
    ("nome por rever: a decisao aplica-se e o dono nao sabe", PROCESSO_DE_LOTE_TS,
     'if (linha.sujeitoTipo === "produto") {\n            await emitirNomeRevisto',
     'if (false) {\n            await emitirNomeRevisto',
     "tests_lote"),
    ("nome por rever: decide-se um nome que o dono ja mudou", REV_REVER_NOMES,
     'ELSIF NOT EXISTS (SELECT 1 FROM {VISTA} n WHERE n.caso_id = p_caso) THEN',
     'ELSIF false THEN',
     "tests_pagamentos"),
    ("nome por rever: decide-se duas vezes", REV_REVER_NOMES,
     "ELSIF v_caso.estado NOT IN ('aberto', 'em_analise') THEN",
     'ELSIF false THEN',
     "tests_pagamentos"),
    ("nome por rever: ninguem aplica a decisao", REV_REVER_NOMES,
     "SET estado = 'decidido', efeito_pendente_at = clock_timestamp()",
     "SET estado = 'decidido'",
     "tests_pagamentos"),
    ("nome por rever: a aplicacao decide", REV_REVER_NOMES,
     'TO kamba_breakglass")',
     'TO kamba_breakglass, kamba_app")',
     "tests_pagamentos"),
    ("nome por rever: qualquer papel le a vista", REV_REVER_NOMES,
     'GRANT SELECT ON {VISTA} TO kamba_batch',
     'GRANT SELECT ON {VISTA} TO kamba_batch, kamba_app',
     "tests_pagamentos"),
    ("nome por rever: sem dizer quem decide", REV_REVER_NOMES,
     'ELSIF v_operador IS NULL OR',
     'ELSIF false AND',
     "tests_pagamentos"),
    ("nome por rever: a descida deixa a leitura", REV_REVER_NOMES,
     '    _trocar(LER, LISTA_COM_NOMES, LISTA)\n',
     '',
     "tests_pagamentos"),
    ("nome por rever: uma chave de nomes liberta pagamentos", PORTAO,
     '    PERFIL_NOMES: tuple(ACCOES_DE_NOMES),',
     '    PERFIL_NOMES: tuple(ACCOES_DE_PAGAMENTOS),',
     "tests_pagamentos"),
    ("nome por rever: uma ingestao por rever retoma-se sem ninguem a aprovar", TOOLS_DO_CATALOGO,
     '    "AND platform.oferta_publicavel(o.tenant_id, o.sku, o.nome) IS NULL)"',
     '    ")"',
     "tests_agr"),
    ("nome por rever: a aprovacao de um nome serve para outro", TOOLS_DO_CATALOGO,
     'AND o.nome = i.extraido -> \'nome\' ->> \'valor\' "',
     '"',
     "tests_agr"),
    ("nome por rever: o dono le uma resposta sobre um produto a venda", AVISOS_AO_DONO_DO_AGR,
     'AND o.deleted_at IS NULL AND o.estado IN (\'rascunho\', \'pausado\')\n"""',
     'AND o.deleted_at IS NULL\n"""',
     "tests_agr"),
    ("nome por rever: o aviso de um produto do WhatsApp manda ao painel", AVISOS_AO_DONO_DO_AGR,
     "AND i.extraido -> 'nome' ->> 'valor' = o.nome",
     'AND false',
     "tests_agr"),
    ("nome por rever: a loja nao espera pela triagem dela", NOMES_POR_REVER,
     "AND t.estado = 'em_triagem_automatica'",
     'AND false',
     "tests_lote"),
    ("nome por rever: uma loja abre tudo de uma vez", NOMES_POR_REVER,
     'WHERE na_loja <= ${NOMES_POR_LOJA_E_VOLTA}',
     'WHERE true',
     "tests_lote"),
    ("nome por rever: abre caso de uma politica antiga", NOMES_POR_REVER,
     'AND n.versao_politica = $2',
     'AND $2::text IS NOT NULL',
     "tests_lote"),
    ("nome por rever: um codigo com forma de telefone prende a decisao", NOMES_POR_REVER,
     'if (padraoDeTelefoneEm(JSON.stringify(payload)) !== null) return;',
     '',
     "tests_lote"),
    ("nome por rever: quem espera pela triagem da alerta", REV_REVER_NOMES,
     "                                         AND t.estado = 'em_triagem_automatica' AND t.motivo_codigo LIKE 'nome:%')\n",
     '                                         AND false)\n',
     "tests_lote"),
    ("nome por rever: o dono le uma aprovacao que ninguem deu", AVISOS_AO_DONO_DO_AGR,
     "AND s.origem = 'humano'",
     '',
     "tests_agr"),
    ("nome por rever: manda carregar um ficheiro que nao ha", AVISOS_AO_DONO_DO_AGR,
     'elif motivo is None and do_whatsapp:',
     'elif False:',
     "tests_agr"),
    ("nome por rever: a releitura esquece a duvida da politica antiga", SCREENING_SQL,
     "OR d.por_ler OR d.por_rever END",
     "OR d.por_ler END",
     "tests_lote"),
    # ------------------------------------------------------------- KAM-500
    #
    # Uma linha com `classificador_indisponivel` nao e uma decisao. Na base,
    # `TestPorLer`; na tarefa, «o nome que se tentou publicar e ninguem leu».
    ("por ler: volta a pesar como uma decisao na base", REV_POR_LER,
     "d.decisao <> 'permitida'\n                AND NOT 'classificador_indisponivel' = ANY (d.regras)) THEN\n    RETURN 'por_rever'",
     "d.decisao <> 'permitida') THEN\n    RETURN 'por_rever'",
     "tests"),
    ("por ler: publica o que ninguem leu", REV_POR_LER,
     "    RETURN 'por_ler';",
     "    RETURN NULL;",
     "tests"),
    ("por ler: a versao salta a linha por ler, e publica com a politica antiga", REV_POR_LER,
     "     AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha\n   ORDER BY (d.origem",
     "     AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha AND NOT 'classificador_indisponivel' = ANY (d.regras)\n   ORDER BY (d.origem",
     "tests"),
    ("por ler: a descida nao desce", REV_POR_LER,
     "    op.execute(ANTES + POR_REVER_COM_TUDO + DEPOIS)",
     "    op.execute(ANTES + POR_REVER_SEM_AS_POR_LER + DEPOIS)",
     "tests"),
    ("por ler: a releitura le rascunhos que ninguem tentou publicar", SCREENING_SQL,
     "p.estado = 'publicado' OR d.por_ler OR d.por_rever END",
     "true END",
     "tests_lote"),
    ("por ler: a releitura nao le o rascunho por ler", SCREENING_SQL,
     "p.estado = 'publicado' OR d.por_ler OR d.por_rever END",
     "p.estado = 'publicado' OR d.por_rever END",
     "tests_lote"),
    ("por ler: a releitura toma a falha por uma decisao", SCREENING_SQL,
     "FILTER (WHERE l.versao_politica = $1 AND NOT l.sem_leitura) END AS recusada",
     "FILTER (WHERE l.versao_politica = $1) END AS recusada",
     "tests_lote"),
    ("por ler: a idade conta desde a politica", RELEITURA,
     "         v.desde, por_ler.tentada_at,\n",
     "         v.desde,\n",
     "tests_lote"),
    ("releitura: a idade de um produto novo e a da politica", RELEITURA,
     "SELECT o.criado_at FROM platform.offer_terms o",
     "SELECT NULL::timestamptz FROM platform.offer_terms o",
     "tests_lote"),
    ("releitura: a idade da ficha e a da politica depois de mudar o nome", RELEITURA,
     "SELECT min(d.criado_at) FROM platform.screening_decision d",
     "SELECT NULL::timestamptz FROM platform.screening_decision d",
     "tests_lote"),
    ("releitura: a idade recomeca de cada vez que o nome se le", RELEITURA,
     "SELECT min(d.criado_at) FROM platform.screening_decision d",
     "SELECT max(d.criado_at) FROM platform.screening_decision d",
     "tests_lote"),
    ("releitura: a idade recomeca com qualquer texto do produto", RELEITURA,
     "AND d.conteudo_sha256 = platform.conteudo_sha256_do_produto(por_ler.categoria_declarada, por_ler.nome)",
     "",
     "tests_lote"),
    ("por ler: um rascunho recusado conta como violacao da loja", REANALISE,
     "if (produto.foraDaVenda === true && !saiu) return false;",
     "",
     "tests_lote"),
    ("por ler: poe a venda o que nao veio de um ficheiro", PUBLICAR_OS_PEDIDOS,
     "d.criado_at BETWEEN m.criado_at AND m.concluida_at",
     "true",
     "tests_lote"),
    ("por ler: poe a venda a linha que o ficheiro recusou", PUBLICAR_OS_PEDIDOS,
     "n.criado_at >= i.criado_at",
     "false",
     "tests_lote"),
    ("por ler: um ficheiro mais novo que recusou a linha nao trava", PUBLICAR_OS_PEDIDOS,
     "n.criado_at >= i.criado_at",
     "n.criado_at = i.criado_at",
     "tests_lote"),
    ("por ler: publica com a importacao a meio", PUBLICAR_OS_PEDIDOS,
     "AND m.concluida_at\n",
     "AND coalesce(m.concluida_at, 'infinity')\n",
     "tests_lote"),
    ("por ler: a releitura esquece o que a politica antiga aprovou e nao se publicou", SCREENING_SQL,
     "bool_or(l.sem_leitura) AS por_ler",
     "(array_agg(l.sem_leitura ORDER BY l.criado_at DESC, l.id DESC))[1] AS por_ler",
     "tests_lote"),
    ("por ler: publica sem conferir a politica em vigor", PUBLICAR_OS_PEDIDOS,
     "    politica,\n    publicar: (ctx",
     "    politica: { ...politica, versao: \"0.0.1+antiga\" },\n    publicar: (ctx",
     "tests_lote"),
    ("por ler: poe a venda o que foi proibido depois", PUBLICAR_OS_PEDIDOS,
     "AND b.decisao = 'bloqueada' AND b.criado_at > i.falhou_at",
     "AND b.decisao = 'bloqueada' AND b.criado_at < i.falhou_at",
     "tests_lote"),
    ("por ler: poe a venda o do WhatsApp sem o botao do dono", PUBLICAR_OS_PEDIDOS,
     "AND g.estado <> 'publicada')",
     "AND false)",
     "tests_lote"),
    ("por ler: a tarefa le e nao poe a venda", "services/com/src/releitura/varrer.ts",
     "await publicarOsPedidos(noLote, naLoja, politica);",
     "{ publicados: 0, falha: null as unknown };",
     "tests_lote"),
    # `test_uma_ficha_recusada_deixa_de_responder_e_o_produto_continua_pelo_nome`.
    ("ficha por corrigir: a pesquisa responde pela ficha recusada", IDX_CONSUMIDOR,
     "CASE WHEN o.ficha_recusada_at IS NULL THEN o.descricao END AS descricao",
     "o.descricao",
     PRODUTOS),
    # `test_uma_ficha_calada_nao_chega_ao_cliente_e_corrigir_volta_a_mostra_la`.
    ("ficha por corrigir: o cliente le a ficha recusada", FICHA_NO_COM,
     'ficha.porCorrigir && actor.kind !== "dono"',
     'ficha.porCorrigir && actor.kind === "sistema"',
     "tests_entrada"),
    ("ficha por corrigir: corrigir nao a volta a mostrar", FICHA_NO_COM,
     "         ficha_recusada_at = NULL, atualizado_at",
     "         atualizado_at",
     "tests_entrada"),
    # `test_a_re_analise_que_recusa_o_texto_a_meio_de_gravar_vale`.
    ("ficha por corrigir: gravar passa por cima da recusa que chegou a meio", FICHA_NO_COM,
     "lidos, politicaCorrente())) === true) {",
     "lidos, politicaCorrente())) === null) {",
     "tests_entrada"),
    # `test_gravar_outra_vez_o_texto_que_a_politica_recusa_cala_o`.
    ("ficha por corrigir: o texto recusado ao gravar continua a sair", FICHA_NO_COM,
     "            acertarFicha(cliente as",
     "            (async (..._: unknown[]) => undefined)(cliente as",
     "tests_entrada"),
    # `test_com_uma_ficha_calada_recusa_e_sem_ela_desce_e_volta`.
    ("ficha por corrigir: o downgrade nao ve as caladas", REV_FICHA_POR_CORRIGIR,
     '    op.execute(f"ALTER TABLE {OFERTAS} NO FORCE ROW LEVEL SECURITY")\n',
     "",
     "tests"),
    # `test_quem_ja_disse_que_pagou_nao_e_mandado_pagar`.
    ("menu: manda pagar a quem ja disse que pagou", MENU_NO_AGR,
     "        and (e.pagamento.situacao == EM_PROCESSAMENTO or e.pagamento.por_tentar(agora))\n",
     "",
     AGR_UNIT),
    # `test_quem_paga_a_porta_nao_e_mandado_pagar_depois_de_a_encomenda_sair`.
    ("menu: manda pagar uma encomenda que ja saiu para entrega", MENU_NO_AGR,
     "        and e.entrega is None  # KAM-408: em numerario paga-se a porta, e pode ja estar pago\n",
     "",
     AGR_UNIT),
    # `test_nao_quero_larga_o_carrinho_guardado`.
    ("menu: o nao quero deixa o carrinho guardado", MENU_NO_AGR,
     "    if do_carrinho and not do_pedido:\n",
     "    if False:\n",
     AGR_UNIT),
    # `test_5_um_pedido_expirado_nao_se_oferece`.
    ("menu: oferece um pedido com o prazo passado", MENU_NO_AGR,
     "        and not prazo_terminado(e)\n",
     "",
     AGR_UNIT),
    # `test_3_uma_leitura_que_passa_o_prazo_da_o_menu`.
    ("menu: a saudacao espera por uma leitura lenta", MENU_NO_AGR,
     "await asyncio.wait_for(leitura, PRAZO_DA_RETOMA_S)",
     "await leitura",
     AGR_UNIT),
    # `test_um_produto_escrito_a_frente_do_menu_nao_passa_pelo_menu`.
    ("menu: um produto escrito vai ao modelo das escolhas", "services/agr/src/kamba_agr/escolhas.py",
     "        if any(o.id in _DO_MENU for o in self.opcoes):\n",
     "        if False:\n",
     AGR_UNIT),
    # KAM-387: `test_ajuda_na_pesquisa`, por esta ordem: `test_a_que_esgotou_entretanto_nao_se_oferece`,
    # `test_pedir_mais_do_que_ha_nao_e_estar_esgotado`, `test_havendo_um_com_stock_a_lista_e_a_de_sempre`,
    # `test_uma_pergunta_por_fazer_ou_uma_falha_nossa_nao_e_um_nao_ha` e `test_a_guarda_nao_a_da_como_fora_de_ambito`.
    # (As `sugestoes:` a seguir sao do KAM-413, em `test_sugestoes`.)
    ("sugestoes: mais do que uma por carrinho", SUGESTOES_NO_AGR,
     '        or carrinho.get("sugestao")\n', "", AGR_UNIT),
    ("sugestoes: uma alteracao ou uma recusa levam sugestao", SUGESTOES_NO_AGR,
     "    return falado if falado in novos else None\n", "    return falado or None\n", AGR_UNIT),
    ("sugestoes: o cancelar com todas as letras deixa de cancelar", RECUSA_DA_SUGESTAO,
     "    if any(quer_cancelar(t) or largou_o_carrinho(t) for t in textos):\n", "    if False:\n", AGR_UNIT),
    ("sugestoes: a lista de um carrinho largado ainda responde", RECUSA_DA_SUGESTAO,
     '    if vivo is None or not marca.get("skus"):\n        return None\n    if aberta is not None:\n',
     "    if aberta is not None:\n", AGR_UNIT),
    ("sugestoes: a recusa do que esta no carrinho nao o tira", RECUSA_DA_SUGESTAO,
     "    return na_sugestao >= no_carrinho if no_carrinho or na_sugestao else", "    return True if no_carrinho or na_sugestao else",
     AGR_UNIT),
    ("sugestoes: a recusa leva a outra mensagem com ela", RECUSA_DA_SUGESTAO,
     "                resta = True\n", "                pass\n", AGR_UNIT),
    ("sugestoes: varios de uma vez mudam a quantidade do que la esta", RECUSA_DA_SUGESTAO,
     "    if all(_VARIOS.match(d) for d in ditos):\n", "    if False:\n", AGR_UNIT),
    ("sugestoes: com um sugerido aberto o «nao quero» larga o carrinho", RECUSA_DA_SUGESTAO,
     "    mostrado = None if na_lista else _sugerido_a_vista(deps, estado)\n", "    mostrado = None\n", AGR_UNIT),
    ("sugestoes: o nome de um sugerido le-se como um bairro", "services/agr/src/kamba_agr/verticais/vendedor/entrega.py",
     "        if logo_a_seguir and await _responde_a_sugestao(deps, estado):\n", "        if False:\n", AGR_UNIT),
    ("sugestoes: a lista repetida leva o preco de antes", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     '            "intent": "produto" if artigos else "outro",\n', '            "intent": "produto" if artigos and not seguir else "outro",\n',
     AGR_UNIT),
    # KAM-415, em `test_pesquisa_por_descricao`: `test_a_descricao_chega_inteira_a_pesquisa`,
    # `test_o_que_a_lista_nao_conhece_e_a_flag_desligada_ficam_como_antes` e `test_a_frase_vem_antes_dos_artigos_e_nao_afirma`.
    ("descricao: sem um modelo a mensagem nao chega a pesquisa", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     '        if intencao in (None, "outro") and deps.pesquisa_por_descricao and usos.e_um_pedido(texto):\n', "        if False:\n", AGR_UNIT),
    ("descricao: com a flag desligada a lista decide", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     '        if intencao in (None, "outro") and deps.pesquisa_por_descricao and usos.e_um_pedido(texto):\n',
     "        if intencao in (None, \"outro\") and usos.e_um_pedido(texto):\n", AGR_UNIT),
    # `test_o_modelo_decide_primeiro_e_a_lista_quando_ele_nao_diz_ou_diz_outro` e `test_o_fora_de_ambito_cede_a_lista_e_os_outros_veredictos_nao`.
    ("descricao: o «outro» do modelo cala a lista", "services/agr/src/kamba_agr/verticais/vendedor/classificacao.py",
     '        if intencao in (None, "outro") and deps.pesquisa_por_descricao', "        if intencao is None and deps.pesquisa_por_descricao", AGR_UNIT),
    ("descricao: a guarda barra quem descreve um artigo", "services/agr/src/kamba_agr/verticais/vendedor/entrada.py",
     "or (deps.pesquisa_por_descricao and usos.e_um_pedido(texto))", "or False", AGR_UNIT),
    ("descricao: o palpite nao se diz", "services/agr/src/kamba_agr/verticais/vendedor/pesquisa.py",
     'return PELA_DESCRICAO if resultado.data.get("descrito") else None', "return None", AGR_UNIT),
    # Em `libs/py-core/tests/test_usos.py`: `test_o_que_o_artigo_e_e_nao_aquilo_para_que_serve`.
    # `test_o_que_nao_se_come_nunca_e_de_comer` e `test_um_sintoma_uma_alergia_ou_um_acidente_nao_dao_um_palpite`.
    ("descricao: agua raz e oleo de motor saem como de comer", IDX_USOS,
     "        tipos = tuple(t for t in tipos if t not in _DE_COMER)\n", "        pass\n", PYCORE_UNIT),
    ("descricao: uma alergia recebe um palpite", IDX_USOS,
     "    if _alguma(_NAO_SE_PALPITA, palavras):\n", "    if False:\n", PYCORE_UNIT),
    ("descricao: um artigo e aquilo que as exclusoes negam", IDX_USOS,
     "    return tuple(t for t in tipos if not any(_contem(resto, f) for f in _tipos()[t].fora))", "    return tuple(tipos)", PYCORE_UNIT),
    ("ajuda: oferece o que esgotou entretanto", AJUDA_NO_AGR,
     "        if sku not in sem_stock and _mostra_se(oferta) and (", "        if _mostra_se(oferta) and (", AGR_UNIT),
    ("ajuda: pedir de mais passa por esgotado", AJUDA_NO_AGR,
     "    if not lido.ok or not any(f.kind == \"stock\" and not f.value for f in lido.facts):\n",
     "    if not lido.ok:\n", AGR_UNIT),
    ("ajuda: um com stock nao impede as alternativas", AJUDA_NO_AGR,
     "    if any(o[\"sku\"] not in esgotados or", "    if any(", AGR_UNIT),
    ("ajuda: uma falha nossa le-se como nao ha", AJUDA_NO_AGR,
     "    return novos <= _NAO_HA\n", "    return True\n", AGR_UNIT),
    ("ajuda: a guarda barra a referencia que a pergunta pede", "services/agr/src/kamba_agr/verticais/vendedor/entrada.py",
     "                    or await escreveu_uma_referencia(deps, estado, texto)\n", "", AGR_UNIT),
    # KAM-385: `test_o_codigo_ganha_ao_artigo_que_esta_a_vista`, `test_com_a_flag_desligada_nem_se_repara_nele` e
    # `test_uma_reclamacao_com_o_codigo_nao_e_uma_pesquisa`.
    ("codigo: compra o artigo a vista em vez do codigo", APOIO_NO_AGR,
     "    return marcar_codigos(texto) if deps.codigo_do_artigo else texto\n", "    return texto\n", AGR_UNIT),
    ("codigo: le-se com a flag desligada", APOIO_NO_AGR,
     "    return marcar_codigos(texto) if deps.codigo_do_artigo else texto\n", "    return marcar_codigos(texto)\n", AGR_UNIT),
    ("codigo: uma reclamacao vira uma pesquisa", AJUDA_NO_AGR, "if so_ele else None", "or None", AGR_UNIT),
    # E, por esta ordem: `test_quem_fala_de_pagar_nao_procura_um_artigo`,
    # `test_um_numero_escolhe_a_categoria_e_nao_unidades_do_esgotado` e
    # `test_um_nome_que_a_guarda_recusa_nao_cala_a_resposta`.
    ("ajuda: a referencia de um pagamento procura um artigo", AJUDA_NO_AGR,
     " and not declarou_pagamento(texto) and not fala_de_pagar(texto)", "", AGR_UNIT),
    ("ajuda: «2» depois das categorias compra o esgotado", "services/agr/src/kamba_agr/verticais/vendedor/resposta.py",
     "        ofertas = tuple(o for o in ofertas if o[\"sku\"] in (ajuda.get(\"alternativas\") or ()))\n"
     "        delta[\"ultima_oferta\"] = None\n", "        pass\n", AGR_UNIT),
    ("ajuda: um nome com preco cala a resposta", AJUDA_NO_AGR,
     " and _mostra_se(oferta) and", " and", AGR_UNIT),
    # Uma linha que a guarda recusa calava a resposta inteira.
    ("ficha: uma linha recusada chega a guarda de saida", FICHA_NO_AGR,
     '        == "ok"\n',
     '        != ""\n',
     AGR_UNIT),
    ("ficha: a linha com o codigo do produto sai", FICHA_NO_AGR,
     "if not (e_codigo and sku.lower() in linha.lower())",
     "if not (e_codigo and linha == sku)",
     AGR_UNIT),
    ("ficha: oferece os detalhes a quem os esta a ler", FICHA_NO_AGR,
     "ha = _da_ficha(facts) and not tocou_em(estado, PREFIXO_DE_DETALHES)",
     "ha = _da_ficha(facts)",
     AGR_UNIT),
    # ------------------------------ KAM-412 (indicadores de vendas)
    #
    # `test_uma_palavra_so_de_algarismos_ou_com_espacos_nao_se_guarda`.
    ("indicadores: a tabela aceita um telefone", REV_INDICADORES,
     " AND chave ~ '[a-z]'\n", "\n",
     "tests"),
    # `test_a_volta_nao_le_o_que_o_cliente_escreveu`.
    ("indicadores: a volta le o texto do cliente", REV_INDICADORES,
     'DA_MENSAGEM = ("tenant_id", "contact_id", "canal", "criado_at")',
     'DA_MENSAGEM = ("tenant_id", "contact_id", "canal", "criado_at", "texto")',
     "tests"),
    # `test_a_loja_ao_lado_nao_entra_nas_contas_nem_na_leitura`: a volta passa por cima da RLS.
    ("indicadores: as encomendas de todas as lojas", f"{INDICADORES_NO_COM}/consultas.ts",
     "ON f.de = o.contact_id\n   WHERE tenant_id = $1 AND deleted_at",
     "ON f.de = o.contact_id\n   WHERE deleted_at",
     "tests_entrada"),
    # `test_um_dia_contra_contas_feitas_a_mao`, nas tres seguintes.
    ("indicadores: o dono conta como cliente", f"{INDICADORES_NO_COM}/consultas.ts",
     "WHERE id = $1 AND owner_contact_id IS NOT NULL",
     "WHERE id = $1 AND owner_contact_id IS NULL",
     "tests_entrada"),
    ("indicadores: o dia e o do UTC", f"{INDICADORES_NO_COM}/consultas.ts",
     "(dia + 1)::timestamp AT TIME ZONE 'Africa/Luanda' AS ate",
     "(dia + 1)::timestamp AT TIME ZONE 'UTC' AS ate",
     "tests_entrada"),
    ("indicadores: um carrinho aberto e um abandonado", f"{INDICADORES_NO_COM}/consultas.ts",
     "(x.estado = 'aberto' AND x.expira_at <= now())",
     "(x.estado = 'aberto')",
     "tests_entrada"),
    # `test_so_o_que_a_loja_ja_devolveu_sai_das_vendas`; a do total, em `test_uma_devolucao_acima_do_total_nao_poe_as_vendas_negativas`.
    ("indicadores: as partes devolvidas nao se descontam", f"{INDICADORES_NO_COM}/consultas.ts",
     'ELSE least(total_minor, ${jaDevolvido("o")}) END',
     "ELSE 0 END",
     "tests_entrada"),
    ("indicadores: uma encomenda gratis conta como devolvida", f"{INDICADORES_NO_COM}/consultas.ts",
     "AND x.total_minor > 0 AND x.devolvido_minor",
     "AND x.devolvido_minor",
     "tests_entrada"),
    ("indicadores: devolveu-se mais do que se vendeu", f"{INDICADORES_NO_COM}/consultas.ts",
     'least(total_minor, ${jaDevolvido("o")})',
     '${jaDevolvido("o")}',
     "tests_entrada"),
    ("indicadores: desconta-se o que nao chegou a ser pago", f"{INDICADORES_NO_COM}/consultas.ts",
     "CASE WHEN paga_at IS NULL THEN 0 WHEN",
     "CASE WHEN",
     "tests_entrada"),
    # `test_um_dia_contra_contas_feitas_a_mao`.
    ("indicadores: a devolvida por inteiro continua nas vendas", f"{INDICADORES_NO_COM}/consultas.ts",
     "WHEN estado = 'reembolsada' THEN total_minor",
     "WHEN estado = 'reembolsada' THEN 0",
     "tests_entrada"),
    # `test_duas_fichas_fundidas_sao_uma_pessoa`.
    ("indicadores: duas fichas da mesma pessoa contam duas", f"{INDICADORES_NO_COM}/consultas.ts",
     "SELECT de, para FROM jsonb_to_recordset($4::jsonb) AS f(de uuid, para uuid)",
     "SELECT de, para FROM jsonb_to_recordset($4::jsonb) AS f(de uuid, para uuid) WHERE false",
     "tests_entrada"),
    # `test_o_que_nao_se_sabe_e_nulo_e_o_que_se_sabe_e_zero`.
    ("indicadores: o que nao se sabe e zero", f"{INDICADORES_NO_COM}/consultas.ts",
     "CASE WHEN d.conversas <= l.dia THEN v.n END, CASE WHEN d.conversas <= l.dia THEN d.conversas END",
     "coalesce(CASE WHEN d.conversas <= l.dia THEN v.n END, 0), coalesce(CASE WHEN d.conversas <= l.dia THEN d.conversas END, l.dia)",
     "tests_entrada"),
    # `test_so_o_dono_e_a_operacao_leem_e_so_com_a_flag`.
    ("indicadores: o assistente le as contas", f"{INDICADORES_NO_COM}/index.ts",
     'if (actor.kind !== "dono" && actor.kind !== "ops") return erro("VALIDATION_ERROR");\n',
     "void actor;\n",
     "tests_entrada"),
    # `test_so_fica_o_que_ja_esta_no_catalogo`: era guardar o nome e o bairro de quem escreveu.
    ("procura do dia: guarda qualquer palavra", PROCURA_NO_AGR,
     "            AND EXISTS (\n                SELECT 1 FROM idx.search_doc d",
     "            AND NOT EXISTS (\n                SELECT 1 FROM idx.search_doc d WHERE false) OR EXISTS (\n"
     "                SELECT 1 FROM idx.search_doc d",
     PRODUTOS),
    # `test_o_dono_e_o_ensaio_da_loja_nao_contam`.
    ("procura do dia: o dono conta", PROCURA_NO_AGR,
     "     AND t.owner_contact_id IS DISTINCT FROM %s::uuid\n",
     "     AND (t.owner_contact_id IS DISTINCT FROM %s::uuid OR true)\n",
     PRODUTOS),
    # `test_um_numero_um_correio_e_uma_letra_solta_nunca_chegam_a_consulta`.
    ("procura do dia: um telefone passa por palavra", PROCURA_NO_AGR,
     'r"(?=[^a-z]*[a-z])[a-z0-9-]{3,24}"', 'r"[a-z0-9-]{3,24}"',
     AGR_UNIT),
    # `test_ver_mais_desligada_ou_sem_tempo_nao_contam`.
    ("procura do dia: ver mais conta outra vez", "services/agr/src/kamba_agr/tls/idx.py",
     '        and not (pedido.paginacao or {}).get("cursor")\n', "",
     AGR_UNIT),
    # ------------------------------ KAM-393 (carrinho guardado)
    #
    # Dois carrinhos abertos do mesmo cliente: `test_um_aberto_por_contacto_e_os_fechados_que_forem_precisos`.
    ("carrinho guardado: um contacto fica com dois abertos", REV_CARRINHOS_GUARDADOS,
     "CREATE UNIQUE INDEX saved_carts_aberto_uq",
     "CREATE INDEX saved_carts_aberto_uq",
     "tests"),
    # `test_a_encomenda_fecha_o_carrinho_de_que_nasceu`.
    ("carrinho guardado: a encomenda nao o fecha", f"{CARRINHOS}/guardados.ts",
     "  if (fechado === undefined) return;\n",
     "  if (fechado !== undefined || fechado === undefined) return;\n",
     "tests_entrada"),
    # `test_concorrente_a_encomenda_que_nasce_enquanto_o_job_escolhe_ganha`.
    ("carrinho guardado: a volta nao tranca o carrinho", f"{CARRINHOS}/consultas.ts",
     "  SELECT saved_cart_id FROM platform.saved_carts\n   WHERE tenant_id = $1 AND saved_cart_id = $2::uuid\n     FOR UPDATE\n",
     "  SELECT saved_cart_id FROM platform.saved_carts\n   WHERE tenant_id = $1 AND saved_cart_id = $2::uuid\n",
     "tests_entrada"),
    # `test_permanente_janela_fechada_ou_sem_consentimento_nunca_sai`.
    ("carrinho guardado: lembra quem nao consentiu", f"{CARRINHOS}/lembrete.ts",
     "if (semConsentimento !== null) return",
     "if (semConsentimento === \"nunca\") return",
     "tests_entrada"),
    # `test_a_encomenda_de_outro_carrinho_nao_fecha_este_mas_cala_o_e_ja_nao_se_oferece`.
    ("carrinho guardado: lembra quem ja encomendou", f"{CARRINHOS}/consultas.ts",
     "c.expira_at > now() AND NOT ${ENCOMENDOU_DEPOIS} AS aberto,",
     "c.expira_at > now() AS aberto,",
     "tests_entrada"),
    # O mesmo ensaio: era oferecer outra vez o que o cliente ja comprou.
    ("carrinho guardado: oferece a quem ja encomendou", f"{CARRINHOS}/consultas.ts",
     "     AND NOT ${ENCOMENDOU_DEPOIS}\n   ORDER BY",
     "   ORDER BY",
     "tests_entrada"),
    # `test_quem_escreveu_parar_nao_e_lembrado_nem_depois_de_continuar`.
    ("carrinho guardado: lembra quem escreveu PARAR", f"{CARRINHOS}/lembrete.ts",
     'if (carrinho["parou"] === true) return',
     'if (carrinho["parou"] === "nunca") return',
     "tests_entrada"),
    # `test_largar_cala_o_lembrete_e_um_botao_antigo_nao_larga_o_novo`.
    ("carrinho guardado: largar nao cala o lembrete", f"{CARRINHOS}/guardados.ts",
     "  await cliente.query(SQL_FECHAR, [tenantId, guardadoId, estado]);\n  await desmarcar(cliente,",
     "  await cliente.query(SQL_FECHAR, [tenantId, guardadoId, estado]);\n  if (estado === \"\") await desmarcar(cliente,",
     "tests_entrada"),
    # `test_o_cliente_a_escrever_ou_a_loja_que_desligou_adiam`.
    ("carrinho guardado: lembra quem esta a escrever", f"{CARRINHOS}/lembrete.ts",
     "if (escreveu !== null && ",
     "if (escreveu === undefined && ",
     "tests_entrada"),
    # `test_largar_um_antigo_nao_tira_o_novo`.
    ("carrinho guardado: o botao antigo larga o novo", GUARDADO_NO_AGR,
     "    if vivo is not None and not e_o_da_conversa:\n",
     "    if vivo is None and not e_o_da_conversa:\n",
     "agr_unit"),
    # `test_revalida_o_preco_e_o_stock`.
    ("carrinho guardado: nao diz que o preco mudou", GUARDADO_NO_AGR,
     '"precos": {l.sku: l.preco_minor for l in linhas if l.preco_minor is not None},',
     '"precos": {},',
     "agr_unit"),
    # `test_quem_sauda_e_pede_outra_coisa_no_mesmo_lote_quer_a_outra_coisa`.
    ("carrinho guardado: quem saudou e pediu outra coisa recebe o carrinho", GUARDADO_NO_AGR,
     "    return any(chamam) and all(\n",
     "    return any(chamam) or all(\n",
     "agr_unit"),
    # `test_cancelar_larga_o_guardado_a_vista_ou_vencido`.
    ("carrinho guardado: cancelar deixa-o guardado", GUARDADO_NO_AGR,
     "    for _ in range(2):\n",
     "    for _ in range(0):\n",
     "agr_unit"),
    # `test_a_resposta_escrita_vale_pelo_botao` e `test_um_sim_sem_lembrete_segue_as_regras_de_sempre`.
    ("carrinho guardado: um «não» sem lembrete larga-o", GUARDADO_NO_AGR,
     "lido is not None and lido.lembrado:",
     "lido is not None:",
     "agr_unit"),
    # `test_o_meio_de_um_pedido_ja_criado_nao_traz_carrinho_nenhum`.
    ("carrinho guardado: mudar o meio de um pedido le o carrinho", GUARDADO_NO_AGR,
     'return not (carrinho.get("cart_id") == do_meio[1] and carrinho.get("draft_gasto"))',
     "return True",
     AGR_UNIT),
    # `test_substituir_diz_se_tambem_sem_carrinho_na_conversa_e_no_turno_repetido`.
    ("carrinho guardado: substitui calado", "services/agr/src/kamba_agr/verticais/vendedor/linhas.py",
     '    if carrinho.get("substituiu"):\n',
     '    if carrinho.get("substituiu") is None:\n',
     "agr_unit"),
    # KAM-471. `test_pedir_outra_coisa_nao_e`.
    ("quer pedir: «pedir ajuda» passa a compra", "services/agr/src/kamba_agr/verticais/vendedor/leitura.py",
     'r"(?:(?: (?:este|esta|esse|essa|isso))?\\W*(?m:$)"',
     'r"(?:.*(?m:$)"',
     "agr_unit"),
    # KAM-471. `test_so_com_carrinho_e_como_hoje`.
    ("cancelar: com carrinho fala de um pedido que nao ha", "services/agr/src/kamba_agr/verticais/vendedor/cancelamento.py",
     '    elif pedido.get("carrinho"):\n',
     '    elif pedido.get("carrinho") is None:\n',
     "agr_unit"),
    # `test_nao_quero_essa_nao_larga_um_carrinho_que_nao_esta_a_vista`.
    ("carrinho guardado: «não quero essa» larga o que nao se ve",
     "services/agr/src/kamba_agr/verticais/vendedor/cancelamento.py",
     "    guardado = larga and (vivo or as_escuras) and await largar(\n",
     "    guardado = larga and await largar(\n",
     "agr_unit"),
    # ------------------------------ KAM-394 (dados do cliente)
    #
    # O que o cliente respondeu ficava no *checkpoint* e ia ao modelo:
    # `test_o_nome_nao_fica_na_conversa_nem_nas_respostas`.
    ("dados do cliente: a resposta fica na conversa", DADOS_NO_AGR,
     "return tuple(_ler(aberta, t) is not None for t in textos)",
     "return tuple(False for t in textos)",
     "agr_unit"),
    # `test_transitoria_nao_avanca_e_pede_para_tentar_depois`.
    ("dados do cliente: sem saber o que falta, encomenda", DADOS_NO_AGR,
     "        return {\"avisos\": _avisos_com(estado, DADOS_INDISPONIVEIS)}\n",
     "        return None\n",
     "agr_unit"),
    # `test_o_saltar_de_uma_pergunta_ja_respondida_nao_salta_a_seguinte`.
    ("dados do cliente: um «Saltar» antigo salta outro campo", DADOS_NO_AGR,
     'if passo in SALTAM_SE and botao == f"{PREFIXO_DE_SALTAR}{passo}":',
     "if passo in SALTAM_SE and botao.startswith(PREFIXO_DE_SALTAR):",
     "agr_unit"),
    # `test_timeout_nada_se_cria_e_a_pergunta_vence`.
    ("dados do cliente: a pergunta nunca vence", DADOS_NO_AGR,
     "so_inequivoco=ha > PRAZO_DA_PERGUNTA_S or",
     "so_inequivoco=ha > 24 * PRAZO_DA_PERGUNTA_S or",
     "agr_unit"),
    # `test_o_nif_detecta_se_por_omissao_nas_duas_formas`.
    ("dados do cliente: o NIF vai em claro ao modelo", "services/agr/src/kamba_agr/privacidade/minimizacao.py",
     "    #: O padrao do NIF, ligado por omissao desde o KAM-394. `None` desliga-o.\n    padrao_de_nif: re.Pattern[str] | None = PADRAO_DE_NIF\n",
     "    padrao_de_nif: re.Pattern[str] | None = None\n",
     "agr_unit"),
    # `test_o_pedido_do_cliente_apaga_e_regista_uma_vez`: era o defeito que so a base mostrou.
    ("dados do cliente: pedir outra vez para apagar rebenta", "libs/py-core/src/kamba_core/direitos/pedidos.py",
     'getattr(erro, "pgcode", campos.get("C"))',
     'getattr(erro, "pgcode", None)',
     "tests_entrada"),
    # `test_concorrente_dois_nomes_deixam_uma_linha_e_vale_o_ultimo`.
    ("dados do cliente: vale o primeiro nome", f"{CLIENTES}/dados.ts",
     "valor_enc = EXCLUDED.valor_enc,",
     "valor_enc = contact_details.valor_enc,",
     "tests_entrada"),
    # `test_as_observacoes_de_ha_mais_de_uma_hora_nao_se_prendem`.
    ("dados do cliente: prendem-se observacoes velhas", f"{CLIENTES}/dados.ts",
     "     AND mudado_at > now() - make_interval(mins => $4)\n",
     "     AND $4::int IS NOT NULL\n",
     "tests_entrada"),
    # `test_o_dono_ve_a_ficha_com_os_numeros_mascarados_e_fica_na_auditoria`.
    ("dados do cliente: abre-se a cifra sem auditoria", f"{CLIENTES}/dados.ts",
     "            await auditar(ligacao, CAMPOS.filter((c) => campos.includes(c)), inteiro);\n",
     "",
     "tests_entrada"),
    # `test_o_numero_inteiro_so_a_pedido_do_dono_e_fica_quem_o_viu`.
    ("dados do cliente: o numero inteiro sai sem ficar quem o viu", f"{CLIENTES}/dados.ts",
     "CAMPOS.filter((c) => campos.includes(c)), inteiro);",
     "CAMPOS.filter((c) => campos.includes(c)), null);",
     "tests_entrada"),
    ("dados do cliente: o segundo contacto vai em claro", f"{CLIENTES}/dados.ts",
     "return numero === undefined ? null : mascarar(numero);",
     "return numero ?? null;",
     "tests_entrada"),
    # ------------------------------ KAM-395 (morada de entrega)
    #
    # KAM-505, `test_a_pergunta_da_rua_nao_guarda_outra_conversa`.
    ("morada: nao consigo ver a mensagem fica como morada",
     "services/agr/src/kamba_agr/verticais/vendedor/leitura_da_entrega.py",
     ' or ("?" not in texto and _DO_ECRA.fullmatch(dito)):', ":", AGR_UNIT),
    # Duas por usar do mesmo cliente: o pin nao saberia a qual se juntar.
    ("morada: um contacto fica com duas por usar", REV_MORADAS,
     "CREATE UNIQUE INDEX delivery_addresses_por_usar_uq",
     "CREATE INDEX delivery_addresses_por_usar_uq",
     "tests"),
    # KAM-401, `test_noutro_meio_preparar_nao_mostra_nada_antes_de_paga`.
    ("morada: em qualquer meio ve-se antes de paga", "services/com/src/orders/consultas.ts",
     "`(${o}.estado = 'aguarda_pagamento' AND ${o}.meio_pagamento = 'numerario_entrega'\n",
     "`(${o}.estado = 'aguarda_pagamento'\n",
     "tests_entrada"),
    # KAM-401, `test_em_dinheiro_na_entrega_ve_se_ao_comecar_a_preparar_e_deixa_de_se_ver_ao_fechar`.
    ("morada: em dinheiro ve-se depois de fechada", "services/com/src/orders/consultas.ts",
     "`(${o}.estado = 'aguarda_pagamento' AND ${o}.meio_pagamento = 'numerario_entrega'\n",
     "`(${o}.meio_pagamento = 'numerario_entrega'\n",
     "tests_entrada"),
    # KAM-401, `test_desligar_a_preparacao_fecha_o_que_se_via`.
    ("morada: desligar a preparacao nao a fecha", "services/com/src/adapters/registo_proprio/index.ts",
     "...(preparacao === true && contactoAntesDePaga === true ? {",
     "...(contactoAntesDePaga === true ? {",
     "tests_entrada"),
    # `test_validacao_sem_morada_que_sirva_nao_ha_encomenda`.
    ("morada: a encomenda nasce sem ela", "services/com/src/orders/create_order.ts",
     'if (moradaId === undefined) return !(exigida && entregaModo === "entrega");',
     "if (moradaId === undefined) return true;",
     "tests_entrada"),
    # O mesmo ensaio, com a de outra zona e a de outro contacto.
    ("morada: serve a de outra pessoa", f"{MORADAS}/encomenda.ts",
     "AND m.contact_id = $3 AND m.zona_id = $4",
     "AND ($3::uuid IS NOT NULL OR $4::uuid IS NOT NULL)",
     "tests_entrada"),
    # `test_timeout_uma_morada_vencida_nao_serve_e_pede_se_outra`.
    ("morada: uma vencida ainda serve", f"{MORADAS}/encomenda.ts",
     "AND m.order_id IS NULL AND m.expira_at > now() AND",
     "AND m.order_id IS NULL AND",
     "tests_entrada"),
    # `test_caminho_feliz_a_encomenda_leva_a_morada_cifrada_e_o_dono_le_a`.
    ("morada: nao fica presa a encomenda", "services/com/src/orders/create_order.ts",
     "    if (!(await ligarMorada(e, pedida, estado.orderId))) {",
     "    if (pedida.moradaId === \"\") {",
     "tests_entrada"),
    # `test_concorrente_a_morada_larga_se_com_a_encomenda_a_nascer`: nascia sem saber para onde vai.
    ("morada: larga-se a meio e a encomenda fica", "services/com/src/orders/create_order.ts",
     "    if (!(await ligarMorada(e, pedida, estado.orderId))) {",
     "    if ((await ligarMorada(e, pedida, estado.orderId)) === null) {",
     "tests_entrada"),
    # `test_concorrente_confirmar_e_escrever_mais_nao_esperam_um_pelo_outro`.
    ("morada: tranca-se antes do contacto", f"{MORADAS}/encomenda.ts",
     "FROM platform.delivery_addresses m, platform.delivery_zones z\n   WHERE ${PRONTA}",
     "FROM platform.delivery_addresses m, platform.delivery_zones z\n   WHERE ${PRONTA} FOR UPDATE OF m",
     "tests_entrada"),
    # `test_validacao_sem_o_bairro_que_a_zona_pede_nao_nasce`.
    ("morada: nasce sem o bairro que a zona pede", f"{MORADAS}/encomenda.ts",
     "\n     AND (m.tem_bairro OR cardinality(z.bairros) <= 1)",
     "",
     "tests_entrada"),
    ("morada: o Assistente le-a em claro", f"{MORADAS}/moradas.ts",
     'if (actor.kind !== "dono" || !eUuid(orderId))',
     "if (!eUuid(orderId))",
     "tests_entrada"),
    # `test_validacao_um_bairro_de_outra_zona_diz_qual_e`: cobrava a taxa errada.
    ("morada: o bairro de outra zona passa calado", f"{MORADAS}/moradas.ts",
     'if (lido.resultado === "uma" && lido.zona.id !== zona.id) {',
     'if (lido.resultado === "uma" && lido.zona.id === "") {',
     "tests_entrada"),
    # `test_da_modalidade_a_encomenda`: o que o cliente escreveu ia a janela do modelo.
    ("morada: o texto dela fica na janela", ENTREGA_NO_AGR,
     '        **({"messages": _mascarar(consumidas)} if consumidas else {}),',
     "",
     AGR_UNIT),
    # `test_fora_das_zonas` e `test_uma_so_zona_e_o_cliente_diz_que_e_noutro_sitio`.
    ("morada: fora das zonas nao se diz", ENTREGA_NO_AGR,
     "    if zona is None:\n        return _sem_zona(recusou=True), (FORA_DAS_ZONAS,)",
     "    if zona is None:\n        return _sem_zona(recusou=True), ()",
     AGR_UNIT),
    # `test_o_pin_e_o_texto_a_seguir_sao_a_mesma_morada`, com o pin primeiro.
    ("morada: o texto depois do pin perde-se", ENTREGA_NO_AGR,
     '    if escolha.get("modo") == tls.LEVANTAMENTO or (falta == MODALIDADE and not logo_a_seguir):',
     '    if escolha.get("modo") == tls.LEVANTAMENTO or falta is None or (falta == MODALIDADE and not logo_a_seguir):',
     AGR_UNIT),
    # `test_tocar_num_ponto_antigo_muda_para_levantamento`: o resumo voltava igual, com a taxa.
    ("morada: tocar num ponto nao muda para levantamento",
     "services/agr/src/kamba_agr/verticais/vendedor/linhas.py",
     '    if deps.entrega and escolha_de(estado).get("modo") == ENTREGA:',
     '    if deps.entrega and escolha_de(estado).get("modo") == "":',
     AGR_UNIT),
    # `test_sem_nada_para_escolher_o_resumo_diz_o_ponto`: apanhado pelo G1 nas medicoes de outros tickets.
    ("morada: a loja sem zonas perde o ponto no resumo", ENTREGA_NO_AGR,
     '    return do_rascunho(escolha), escolha.get("modo") is None, escolha.get("morada_id")',
     '    return do_rascunho(escolha), escolha.get("morada_id")',
     AGR_UNIT),
    # `test_timeout_os_pontos_presos_leem_se_uma_so_vez`: a medicao dos textos da compra e que o apanhou.
    ("morada: os pontos presos leem-se duas vezes",
     "services/com/src/levantamento/escolha.ts",
     "const linhas = lidos === undefined ? await lerPontosDoCarrinho(l, rascunho) : lidos;",
     "const linhas = await lerPontosDoCarrinho(l, rascunho); void lidos;",
     "tests_entrada"),
    # ------------------------------ KAM-425 (revisao das definicoes da loja)
    #
    # O codigo passa a aceitar qualquer texto, e com ele um nome ou uma morada:
    # `test_o_valor_recusa_o_que_nao_e_uma_escolha`.
    ("definicoes da loja: o valor aceita texto livre", REV_DEFINICOES_DA_LOJA,
     "                                  WHEN 'string' THEN (valor #>> '{{}}') ~ '^[a-z][a-z0-9_]{{0,63}}$'\n",
     "                                  WHEN 'string' THEN true\n",
     "tests"),
    # A aplicacao reescreve o historico:
    # `test_a_aplicacao_nao_muda_nao_apaga_e_nao_escolhe_o_instante`.
    ("definicoes da loja: a aplicacao muda uma linha escrita", REV_DEFINICOES_DA_LOJA,
     'op.execute(f"GRANT SELECT ON {TABELA} TO kamba_app")',
     'op.execute(f"GRANT SELECT, UPDATE ON {TABELA} TO kamba_app")',
     "tests"),
    # A escrita deixa de se auditar numa sessao em modo de replica:
    # `test_os_dois_triggers_disparam_sempre`.
    ("definicoes da loja: o trigger da auditoria perde o ALWAYS", REV_DEFINICOES_DA_LOJA,
     '    op.execute(f"ALTER TABLE {TABELA} ENABLE ALWAYS TRIGGER tenant_settings_auditado")\n',
     "",
     "tests"),
    # O registo deixa de cobrir o valor, e a linha da tabela ja nao se confere:
    # `test_cada_escrita_da_aplicacao_deixa_uma_linha_que_se_confere`.
    ("definicoes da loja: o resumo da auditoria perde o valor", REV_DEFINICOES_DA_LOJA,
     "coalesce(NEW.valor::text, '')",
     "''",
     "tests"),
    # Uma versao alta tranca a definicao para sempre: `test_a_versao_nao_salta`.
    ("definicoes da loja: a versao pode saltar", REV_DEFINICOES_DA_LOJA,
     "          IF NEW.versao > 1 AND NOT EXISTS (\n",
     "          IF false AND NOT EXISTS (\n",
     "tests"),
    # Duas gravacoes da loja voltam a dar `40P01`:
    # `test_duas_instrucoes_na_mesma_transaccao_nao_se_bloqueiam_com_outra`.
    ("definicoes da loja: a ordem perde a tranca do tenant", REV_DEFINICOES_DA_LOJA,
     "          PERFORM pg_advisory_xact_lock(hashtextextended('tenant_settings:' || NEW.tenant_id::text, 0));\n",
     "",
     "tests"),
    # A descida deixa de dizer porque recusa, e fica so o erro do `ADD CONSTRAINT`:
    # `test_com_registo_recusa_e_sem_ele_desce_e_volta`.
    ("definicoes da loja: a descida nao olha para o registo", REV_DEFINICOES_DA_LOJA,
     "    if linhas:\n",
     "    if False:\n",
     "tests"),
    # ------------------------------ KAM-118 (revisao do canal do dono)
    #
    # Oito, e cada uma tira uma barreira que so a base tem. O alvo e a revisao
    # descoberta pelo *glob* (`REV_CANAL_DO_DONO`), porque o numero e
    # provisorio. A suite e a `tests`, e o modulo que as tem de matar e o
    # `db/tests/test_canal_do_dono_schema.py`, com o ensaio nomeado em cada uma.
    #
    # O indice deixa de ser parcial e passa a dizer «um contacto por tenant»: o
    # segundo contacto do tenant, criado pelo `kamba_identity`, ja nao nasce:
    # `test_dois_clientes_no_mesmo_tenant_e_um_dono_em_cada_tenant_passam`.
    ("canal do dono: o indice do dono perde o predicado", REV_CANAL_DO_DONO,
     "(tenant_id) WHERE papel = 'dono'\"\n",
     "(tenant_id)\"\n",
     "tests"),
    # O dono da tabela le as fichas de todos os tenants:
    # `test_a_rls_esta_ligada_e_forcada`.
    ("canal do dono: as fichas perdem o FORCE da RLS", REV_CANAL_DO_DONO,
     '    rls.enable_tenant_rls("owner_actions")\n',
     '    rls.enable_tenant_rls("owner_actions")\n'
     '    op.execute("ALTER TABLE platform.owner_actions NO FORCE ROW LEVEL SECURITY")\n',
     "tests"),
    # A aplicacao, que serve o turno onde chega o «sou o dono», promove-se a si
    # propria (criterio 2): `test_nenhum_papel_de_aplicacao_escreve_o_papel`.
    ("canal do dono: a aplicacao escreve o papel", REV_CANAL_DO_DONO,
     "ON {CONTACTOS} TO kamba_app\")\n",
     "ON {CONTACTOS} TO kamba_app\")\n"
     '    op.execute(f"GRANT UPDATE (papel) ON {CONTACTOS} TO kamba_app")\n',
     "tests"),
    # Um contacto nasce `dono` pelo `INSERT` de tabela da `0003`, por fora da
    # porta: `test_a_identidade_nao_insere_um_contacto_ja_dono`.
    ("canal do dono: a identidade insere o papel", REV_CANAL_DO_DONO,
     '    op.execute(f"REVOKE INSERT ON {CONTACTOS} FROM {PAPEL_DA_IDENTIDADE}")\n'
     "    op.execute(\n",
     "    op.execute(\n",
     "tests"),
    # Uma reentrega da saga com outro contacto troca o dono sem OTP (criterio 3):
    # `test_o_provisionamento_de_outro_contacto_nao_troca_o_dono`.
    ("canal do dono: o provisionamento troca o dono", REV_CANAL_GUARDADO,
     "          IF v_anterior IS NOT NULL AND p_origem = 'provisionamento' AND NOT v_lapide THEN\n",
     "          IF false THEN\n",
     "tests"),
    # Um dono apagado ou fundido prende o lugar, e a saga recusa para sempre
    # (achado da revisao adversarial):
    # `test_um_dono_apagado_ou_fundido_nao_prende_o_lugar`.
    ("canal do dono: a lapide prende o lugar do dono", REV_CANAL_GUARDADO,
     "          IF v_anterior IS NOT NULL AND p_origem = 'provisionamento' AND NOT v_lapide THEN\n",
     "          IF v_anterior IS NOT NULL AND p_origem = 'provisionamento' THEN\n",
     "tests"),
    # A aplicacao abre a porta: `test_so_a_identidade_executa_a_porta`.
    ("canal do dono: a aplicacao executa a porta", REV_CANAL_GUARDADO,
     '    op.execute(f"GRANT EXECUTE ON FUNCTION {assinatura} TO {PAPEL_DA_IDENTIDADE}")\n',
     '    op.execute(f"GRANT EXECUTE ON FUNCTION {assinatura} TO {PAPEL_DA_IDENTIDADE}")\n'
     '    op.execute(f"GRANT EXECUTE ON FUNCTION {assinatura} TO kamba_app")\n',
     "tests"),
    # Sem a tranca do tenant, a segunda de duas trocas concorrentes nao ve o
    # dono que a primeira deixou e perde-se com `23505`:
    # `test_duas_trocas_concorrentes_nao_deixam_dois_donos`.
    ("canal do dono: a porta nao tranca o tenant", REV_CANAL_GUARDADO,
     "          PERFORM 1 FROM {TENANTS} t WHERE t.id = v_tenant FOR UPDATE;\n",
     "          PERFORM 1 FROM {TENANTS} t WHERE t.id = v_tenant;\n",
     "tests"),
    # ------------------------------ KAM-096 (revisao da confianca gradual)
    #
    # Oito, e cada uma tira uma barreira que so a base tem. O alvo e a revisao
    # descoberta pelo *glob* (`REV_CONFIANCA`), pela razao da do Catalogo AI.
    #
    # A cobranca deixa de comparar com o tecto, e 50 000,01 Kz entram no nivel
    # 0 (adversarial g): `test_adversarial_g_no_limite_entra_e_um_centimo_acima_nao`.
    ("confianca: a cobranca deixa de ler o tecto", REV_CONFIANCA,
     "          IF NEW.amount_minor > v_tecto OR coalesce(v_total, 0) > v_tecto THEN\n",
     "          IF false THEN\n",
     "tests_pagamentos"),
    # O tecto volta a limitar a cobranca e nao o pedido, e uma encomenda acima
    # do tecto cobra-se as prestacoes (achado 1 da revisao adversarial):
    # `test_o_tecto_e_do_pedido_e_nao_da_cobranca`.
    ("confianca: o tecto deixa de ler o pedido", REV_CONFIANCA,
     "          IF NEW.amount_minor > v_tecto OR coalesce(v_total, 0) > v_tecto THEN\n",
     "          IF NEW.amount_minor > v_tecto THEN\n",
     "tests_pagamentos"),
    # Um tenant sem nivel cobra sem limite (criterio 2):
    # `test_sem_nivel_nenhuma_cobranca_de_encomenda_entra`.
    ("confianca: sem nivel a cobranca entra", REV_CONFIANCA,
     "          IF v_tecto IS NULL THEN\n",
     "          IF false THEN\n",
     "tests_pagamentos"),
    # O nivel nasce sem K1: `test_sem_caso_de_onboarding_nao_ha_nivel`.
    ("confianca: o nivel nasce sem K1", REV_CONFIANCA,
     "            IF v_caso IS NULL OR 'kyc' = ANY (platform.aprovacao_em_falta(v_caso)) THEN\n",
     "            IF false THEN\n",
     "tests"),
    # Uma descida deixa de ficar no registo (criterio 6):
    # `test_o_nascimento_e_cada_mudanca_pelo_lote_vao_ao_registo_e_a_repeticao_nao`.
    ("confianca: a alteracao do tecto nao e auditada", REV_CONFIANCA,
     "          AFTER INSERT OR UPDATE ON platform.trust_level\n",
     "          AFTER INSERT ON platform.trust_level\n",
     "tests"),
    # O nivel 2 atribui-se no Piloto: `test_o_nivel_2_existe_e_nao_se_atribui_no_piloto`.
    ("confianca: o nivel 2 atribui-se no Piloto", REV_CONFIANCA,
     "          CONSTRAINT trust_level_piloto_ck CHECK (nivel < 2),\n",
     "",
     "tests"),
    # A aplicacao muda o proprio tecto (adversarial f):
    # `test_a_aplicacao_nao_escreve_nem_le_o_motivo`.
    ("confianca: a aplicacao escreve o tecto", REV_CONFIANCA,
     '    op.execute("GRANT SELECT ON platform.trust_level TO kamba_audit")\n',
     '    op.execute("GRANT SELECT ON platform.trust_level TO kamba_audit")\n'
     '    op.execute("GRANT UPDATE (tecto_pedido_minor) ON platform.trust_level TO kamba_app")\n',
     "tests"),
    # A cobranca tranca uma chave que a descida nao toma, deixa de esperar por
    # ela e passa com o tecto velho:
    # `test_a_descida_primeiro_as_cobrancas_esperam_e_o_limite_e_o_novo` (suite
    # `tests_lote`, a unica que pode fazer *commit* da descida).
    ("confianca: a cobranca tranca a chave errada", REV_CONFIANCA,
     "          PERFORM pg_advisory_xact_lock_shared(\n",
     "          PERFORM pg_advisory_xact_lock_shared(0), (\n",
     "tests_lote"),
    # ------------------------------ KAM-058 (revisao da regua de cobranca)
    #
    # Sete. As quatro da revisao tiram uma barreira que so a base tem, e matam-
    # nas os ensaios nomeados do `db/tests_pagamentos/test_regua_de_cobranca.py`.
    # As tres do motor (`REGUA_TS`) tiram uma guarda do `correrRegua`, e matam-
    # nas os ensaios que correm o motor ou o SQL dele contra a base.
    #
    # Dois passos iguais no mesmo ciclo — o criterio 1:
    # `test_um_passo_por_ciclo`.
    ("regua: o passo deixa de ser unico por ciclo", REV_REGUA,
     "          CONSTRAINT billing_dunning_steps_passo_uq UNIQUE (billing_cycle_id, passo),\n",
     "",
     "tests_pagamentos"),
    # O dono da tabela le os passos de todos os tenants:
    # `test_a_rls_esta_ligada_e_forcada`.
    ("regua: a tabela perde o FORCE da RLS", REV_REGUA,
     '    rls.enable_tenant_rls("billing_dunning_steps")\n',
     '    rls.enable_tenant_rls("billing_dunning_steps")\n'
     '    op.execute("ALTER TABLE platform.billing_dunning_steps NO FORCE ROW LEVEL SECURITY")\n',
     "tests_pagamentos"),
    # O lote reescreve um passo `cancelado` como `notificado`:
    # `test_o_lote_so_insere_e_a_aplicacao_nada`.
    ("regua: o lote actualiza passos", REV_REGUA,
     '"GRANT SELECT, INSERT ON platform.billing_dunning_steps TO kamba_batch"',
     '"GRANT SELECT, INSERT, UPDATE ON platform.billing_dunning_steps TO kamba_batch"',
     "tests_pagamentos"),
    # Um passo que diz ter avisado sem dizer por onde:
    # `test_so_a_suspensao_suspende_e_so_um_aviso_que_saiu_tem_canal`.
    ("regua: o canal solta-se do resultado", REV_REGUA,
     "              CHECK ((canal IS NOT NULL) = (resultado IN ('notificado', 'suspenso'))),\n",
     "              CHECK (true),\n",
     "tests_pagamentos"),
    # A regua deixa de adiar a suspensao de um tenant `restrito` e grava-a como
    # `sem_transicao`: quando a Meta levantar a restricao com a divida por
    # pagar, ninguem suspende (criterio 7, achado 7 da revisao adversarial):
    # `um tenant restrito não é suspenso nem sai do restrito`, que exige que
    # nada se grave enquanto adia.
    ("regua: deixa de adiar a suspensao de um restrito", REGUA_TS,
     '        if (estado === "restrito" || estado === "suspenso") {\n',
     '        if (estado === "suspenso") {\n',
     "tests_lote"),
    # Pagar a assinatura levanta uma sancao de T&S que chegou depois da
    # suspensao da regua (achado 1 da revisao adversarial):
    # `test_a_reposicao_so_levanta_o_que_a_regua_suspendeu`.
    ("regua: a reposicao ignora as sancoes de T&S", REGUA_TS,
     "              AND s.passo IN ('suspensao', 'encerramento')\n",
     "              AND false\n",
     "tests_pagamentos"),
    # A reposicao levanta uma suspensao que nao e dela (uma sancao):
    # `test_a_reposicao_so_levanta_o_que_a_regua_suspendeu`.
    ("regua: a reposicao ignora o motivo da suspensao", REGUA_TS,
     "           ORDER BY l.em DESC LIMIT 1) = $1\n",
     "           ORDER BY l.em DESC LIMIT 1) IS NOT NULL AND $1::text IS NOT NULL\n",
     "tests_pagamentos"),
    # ------------------------------ KAM-117 (revisao dos KPIs de churn)
    #
    # Onze, e cada uma tira uma barreira que so a base tem. O alvo e a revisao
    # descoberta pelo *glob* (`REV_KPIS_DE_CHURN`), porque o numero e
    # provisorio. A suite e a `tests`, e o modulo que as tem de matar e o
    # `db/tests/test_kpis_churn_schema.py`, com o ensaio nomeado em cada uma.
    #
    # Sem RLS, a auditoria com o contexto de B le os episodios de A:
    # `test_os_sinais_de_a_nao_afectam_b`.
    ("kpis: os episodios perdem a RLS", REV_KPIS_DE_CHURN,
     '    rls.enable_tenant_rls("churn_signal_episode")\n',
     "",
     "tests"),
    # A fronteira dos 7 dias passa a estrita, e 7 d deixa de disparar:
    # `test_dono_seis_dias_e_vinte_e_tres_horas_nao_sete_dias_sim`.
    ("kpis: sete dias exactos nao disparam", REV_PUBLICACAO_SEGURA,
     "           WHERE a.dono_at <= p_agora - make_interval(days => v_dono)\n",
     "           WHERE a.dono_at < p_agora - make_interval(days => v_dono)\n",
     "tests"),
    # Sem o indice unico parcial, dois episodios abertos do mesmo sinal (e o
    # `ON CONFLICT` do *job* deixa de ter arbitro):
    # `test_um_episodio_aberto_por_tenant_e_sinal`.
    ("kpis: dois episodios abertos do mesmo sinal", REV_KPIS_DE_CHURN,
     '"CREATE UNIQUE INDEX churn_signal_episode_aberto_uq ON {EPISODIOS} "',
     '"CREATE INDEX churn_signal_episode_aberto_uq ON {EPISODIOS} "',
     "tests"),
    # As mensagens de clientes deixam de tirar a marca de dormente:
    # `test_clientes_ou_pedidos_na_janela_tiram_a_marca`.
    ("kpis: um tenant com clientes recentes fica dormente", REV_PUBLICACAO_SEGURA,
     "             AND coalesce(a.cliente_at, '-infinity') <= p_agora - make_interval(days => v_janela);\n",
     "             AND true;\n",
     "tests"),
    # Um limiar a zero passa, e a funcao devolve sinais em vez de falhar:
    # `test_um_limiar_invalido_falha_fechado`.
    ("kpis: o limiar zero e aceite", REV_PUBLICACAO_SEGURA,
     "::int <= 0 THEN",
     "::int < 0 THEN",
     "tests"),
    # «> 60 dias» passa a «>= 60»: `test_dormente_aviso_aos_cinquenta_e_tres_e_pleno_depois_dos_sessenta`.
    ("kpis: o dormente e pleno aos sessenta dias exactos", REV_PUBLICACAO_SEGURA,
     "                 a.dono_at < p_agora - make_interval(days => v_dormente) FROM a\n",
     "                 a.dono_at <= p_agora - make_interval(days => v_dormente) FROM a\n",
     "tests"),
    # A aplicacao passa a ler os episodios: `test_a_aplicacao_nao_le_nada`.
    ("kpis: a aplicacao le os episodios", REV_KPIS_DE_CHURN,
     '    op.execute(f"GRANT SELECT ON {EPISODIOS} TO {PAPEL_DE_AUDITORIA}")\n',
     '    op.execute(f"GRANT SELECT ON {EPISODIOS} TO {PAPEL_DE_AUDITORIA}")\n'
     '    op.execute(f"GRANT SELECT ON {EPISODIOS} TO kamba_app")\n',
     "tests"),
    # A semana de activacao passa a ser a de UTC, e a activacao de domingo as
    # 23:30 UTC (segunda em Luanda) muda de semana:
    # `test_vinte_casos_batem_com_o_calculo_a_mao`.
    ("kpis: a semana de activacao em UTC", REV_KPIS_DE_CHURN,
     "          SELECT date_trunc('week', c.activo_at AT TIME ZONE 'Africa/Luanda')::date AS semana,\n",
     "          SELECT date_trunc('week', c.activo_at AT TIME ZONE 'UTC')::date AS semana,\n",
     "tests"),
    # Um tenant suspenso conta sinais: `test_fora_de_ativo_nao_ha_sinais`.
    ("kpis: os sinais contam tenants fora de ativo", REV_PUBLICACAO_SEGURA,
     "             WHERE tn.estado = 'ativo'\n",
     "             WHERE tn.estado IS NOT NULL\n",
     "tests"),
    # O orcamento vai a zero sem aviso:
    # `test_as_restricoes_do_orcamento_e_do_fecho`.
    ("kpis: o orcamento vai a zero sem aviso", REV_KPIS_DE_CHURN,
     "                   OR (sinal = 'dormente' AND avisado_at IS NOT NULL\n",
     "                   OR (sinal = 'dormente'\n",
     "tests"),
    # O lote reescreve o sinal de um episodio:
    # `test_o_lote_nao_apaga_nem_reescreve_o_sinal`.
    ("kpis: o lote reescreve o sinal", REV_KPIS_DE_CHURN,
     'f"GRANT UPDATE (fechado_at, avisado_at, orcamento_zerado_at, orcamento_reposto_at) "',
     'f"GRANT UPDATE (sinal, fechado_at, avisado_at, orcamento_zerado_at, orcamento_reposto_at) "',
     "tests"),
    # ------------------------------ KAM-094 (revisao do catalogo minimo)
    #
    # 9, e cada uma tira uma barreira que so a base tem. O alvo e a
    # revisao descoberta pelo *glob* (`REV_CATALOGO_MINIMO`), e o modulo que as
    # tem de matar e o `db/tests/test_catalogo_minimo_schema.py`, com o ensaio
    # nomeado em cada uma.
    # A conversa nasce de teste, e sai tudo das metricas: `test_a_coluna_nasce_falsa_e_nao_nula`.
    ('catalogo minimo: a conversa nasce de teste', REV_CATALOGO_MINIMO,
     'ADD COLUMN is_test boolean NOT NULL DEFAULT false',
     'ADD COLUMN is_test boolean NOT NULL DEFAULT true',
     "tests"),
    # A aplicacao escreve o resultado da propria tentativa: `test_a_aplicacao_abre_pendente_e_nao_escreve_o_resultado`.
    ('catalogo minimo: a aplicacao fecha o teste', REV_CATALOGO_MINIMO,
     '        f"GRANT SELECT, INSERT (onboarding_id, tenant_id, iniciada_em, expira_em) "\n',
     '        f"GRANT SELECT, INSERT (onboarding_id, tenant_id, iniciada_em, expira_em, resultado, fechada_em) "\n',
     "tests"),
    # Uma tentativa fechada muda de resultado: `test_o_lote_fecha_e_a_tentativa_fechada_nao_muda`.
    ('catalogo minimo: a tentativa fechada muda', REV_CATALOGO_MINIMO,
     "          IF OLD.resultado <> 'pendente'\n",
     '          IF false\n',
     "tests"),
    # A janela passa dos dez minutos: `test_as_restricoes`.
    ('catalogo minimo: a janela sem tecto', REV_CATALOGO_MINIMO,
     "CHECK (expira_em > iniciada_em AND expira_em <= iniciada_em + interval '10 minutes'),",
     'CHECK (expira_em > iniciada_em),',
     "tests"),
    # O dono da tabela le e escreve as tentativas de todos os tenants: `test_rls_forcada_e_b_nao_ve_nem_escreve_a_tentativa_de_a`.
    ('catalogo minimo: a tentativa perde o FORCE da RLS', REV_CATALOGO_MINIMO,
     '    rls.enable_tenant_rls("onboarding_smoke")\n',
     '    rls.enable_tenant_rls("onboarding_smoke")\n    op.execute("ALTER TABLE platform.onboarding_smoke NO FORCE ROW LEVEL SECURITY")\n',
     "tests"),
    # A ida a fila desfaz-se, e o caso volta a contar falhas ja levadas: `test_as_falhas_seguidas_recomecam_num_ok_e_na_ida_a_fila`.
    ('catalogo minimo: a ida a fila desfaz-se', REV_CATALOGO_MINIMO,
     '          IF OLD.levou_a_fila AND NOT NEW.levou_a_fila THEN\n',
     '          IF false THEN\n',
     "tests"),
    # O SQL das falhas seguidas esquece a ida a fila, e a quarta falha abre outro caso: `test_as_falhas_seguidas_recomecam_num_ok_e_na_ida_a_fila`.
    # Uma conversa criada ja marcada como teste sai das metricas sem passar pelo
    # teste: `test_a_aplicacao_nao_cria_uma_conversa_ja_marcada`.
    ('catalogo minimo: a conversa nasce marcada', REV_CATALOGO_MINIMO,
     '          NEW.is_test := false;\n',
     '',
     "tests"),
    # As pendentes vencidas deixam de contar, e quem so verifica dentro da
    # janela nunca chega a fila: `test_as_pendentes_vencidas_contam_como_falhas_e_as_vivas_nao`.
    ('catalogo minimo: as pendentes vencidas nao contam', ACTIVACAO_SQL,
     "(t.resultado = 'falhou' OR (t.resultado = 'pendente' AND t.expira_em <= $2))",
     "t.resultado = 'falhou'",
     "tests"),
    # KAM-549: um produto carregado por ficheiro volta a nao contar, pela categoria ou pela confirmacao, e um
    # rascunho passa a dizer-se confirmado: `test_os_produtos_com_a_confirmacao_da_ingestao_e_a_categoria_declarada`.
    ('catalogo minimo: a categoria so vem da fotografia', ACTIVACAO_SQL,
     "coalesce(o.categoria, i.categoria) AS categoria",
     "i.categoria AS categoria",
     "tests"),
    ('catalogo minimo: so a fotografia confirma', ACTIVACAO_SQL,
     "(o.estado = 'publicado' OR i.sku IS NOT NULL) AS confirmado",
     "(i.sku IS NOT NULL) AS confirmado",
     "tests"),
    ('catalogo minimo: um rascunho diz-se confirmado', ACTIVACAO_SQL,
     "(o.estado = 'publicado' OR i.sku IS NOT NULL) AS confirmado",
     "true AS confirmado",
     "tests"),
    # O COM publica sem a confirmacao do dono: `test_so_o_com_poe_uma_oferta_a_venda`.
    ('catalogo minimo: publica-se sem a confirmacao', "services/com/src/produtos/produtos.ts",
     "  if (!confirmacaoValida(confirmacao)) return erro(\"VALIDATION_ERROR\");\n\n  const antes",
     "  const antes",
     "tests"),
    # O painel cala o que falta: `test_o_que_o_ficheiro_publica_conta_para_activar_a_loja`.
    ('catalogo minimo: o painel nao diz que falta a categoria', "services/com/src/produtos/produtos.ts",
     '  if (linha["categoria"] == null) return "sem_categoria";\n',
     "",
     "tests_entrada"),
    ('catalogo minimo: as falhas nao recomecam na fila', ACTIVACAO_SQL,
     "WHERE b.resultado = 'ok' OR b.levou_a_fila)",
     "WHERE b.resultado = 'ok')",
     "tests"),
    # --------------------- KAM-202 (a publicacao segura e o teste em producao)
    #
    # Onze, uma por barreira nova. O modulo que as mata e o
    # `db/tests/test_publicacao_segura_schema.py`, com o ensaio nomeado em cada uma.
    # A publicacao sem decisao passa: `test_sem_decisao_zero_linhas_e_continua_rascunho`.
    ('publicacao segura: sem decisao publica', REV_PUBLICACAO_SEGURA,
     "          -- como recusa de dominio.\n          RETURN NULL;\n",
     "          -- como recusa de dominio.\n          RETURN NEW;\n",
     "tests"),
    # O nome novo de um publicado continua visivel: `test_um_nome_novo_sem_decisao_tira_de_publicado_sem_erro_e_o_returning_diz_o_estado`.
    ('publicacao segura: o nome novo fica publicado', REV_PUBLICACAO_SEGURA,
     "            NEW.estado := 'rascunho';\n",
     "",
     "tests"),
    # A versao le a decisao de outro tenant: `test_o_lote_que_ignora_a_rls_nao_le_a_decisao_nem_a_categoria_de_outro_tenant`.
    # Desde o KAM-500 quem define a funcao e a revisao dele.
    ('publicacao segura: a versao de outro tenant', REV_POR_LER,
     "   WHERE d.tenant_id = p_tenant_id AND d.sujeito_tipo = 'produto'\n"
     "     AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha\n"
     "   ORDER BY (d.origem = 'humano')",
     "   WHERE d.sujeito_tipo = 'produto'\n"
     "     AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha\n"
     "   ORDER BY (d.origem = 'humano')",
     "tests"),
    # A versao e a da linha mais recente, e uma humana antiga levanta a bloqueada:
    # `test_uma_humana_numa_versao_antiga_nao_levanta_a_bloqueada_da_versao_do_motor`.
    ('publicacao segura: a versao da humana', REV_POR_LER,
     "ORDER BY (d.origem = 'humano'), d.criado_at DESC",
     "ORDER BY d.criado_at DESC",
     "tests"),
    # A aplicacao grava a decisao humana: `test_a_aplicacao_nao_grava_a_humana_e_grava_a_do_motor`.
    ('publicacao segura: a humana da aplicacao', REV_PUBLICACAO_SEGURA,
     "IF NEW.origem <> 'humano' OR current_user = 'kamba_batch' THEN",
     "IF true THEN",
     "tests"),
    # O churn conta a conversa de teste como cliente: `test_o_churn_nao_conta_a_conversa_de_teste_como_cliente`.
    ('is_test: o churn conta o teste', REV_PUBLICACAO_SEGURA,
     'SEM_TESTE_NO_CHURN = "AND NOT cv.is_test "',
     'SEM_TESTE_NO_CHURN = ""',
     "tests"),
    # A vista do concierge conta a conversa de teste: `test_a_vista_do_concierge_nao_conta_a_conversa_de_teste`.
    ('is_test: a vista do concierge conta o teste', REV_PUBLICACAO_SEGURA,
     '"WHERE cv.tenant_id = d.tenant_id AND cv.is_test "',
     '"WHERE cv.tenant_id = d.tenant_id AND false "',
     "tests"),
    # A golden leva o rascunho da conversa de teste: `test_os_candidatos_a_golden_nao_contam_a_conversa_de_teste`.
    ('is_test: a golden conta o teste', GOLDEN_CANDIDATOS,
     "WHERE cv.tenant_id = d.tenant_id AND cv.is_test",
     "WHERE cv.tenant_id = d.tenant_id AND false",
     "tests"),
    # A guarda do *job* do churn ve o teste como cliente: `test_a_guarda_do_job_nao_conta_a_conversa_de_teste`.
    ('is_test: a guarda do churn conta o teste', CHURN_PY,
     "WHERE c.tenant_id = %s AND NOT c.is_test",
     "WHERE c.tenant_id = %s",
     "tests"),
    # A queixa na conversa de teste conta para o risco: `test_as_queixas_do_risco_nao_contam_a_conversa_de_teste`.
    ('is_test: as queixas contam o teste', TRUST_SQL,
     "\n     AND NOT cv.is_test\n",
     "\n",
     "tests"),
    # Duas conversas com o «teste» na janela, e escolhe-se uma: `test_duas_conversas_com_o_teste_na_janela_nao_dao_nenhuma`.
    ('observador: escolhe entre duas conversas', OBSERVADOR_SQL,
     "WHERE (SELECT count(*) FROM sinais) = 1",
     "WHERE true",
     "tests"),
    # O observador le a conversa de outro tenant: `test_o_observador_nao_ve_a_conversa_de_outro_tenant`.
    ('observador: a conversa de outro tenant', OBSERVADOR_SQL,
     "JOIN caso ON v.tenant_id = caso.tenant_id",
     "CROSS JOIN caso",
     "tests"),
    # ------------------------------------------------------------- KAM-235
    #
    # Os factos do teste em producao. As duas primeiras na ligacao dos
    # `statuses` (o estado que a explosao da e o filtro dos quatro da Meta), as
    # outras na apresentacao do vendedor (o nome lido antes do turno, o do
    # tenant certo, a porta que o le e a ligacao dela no arranque).
    #
    # O estado sai da explosao sem o `wamid` e o `status`: `um statuses do simulador traz wamid, status e pricing…`.
    ('estagio: a explosao deixa de dar o estado da mensagem', CX_EXPLOSAO,
     "      ...(wamid !== null && situacao !== null\n        ? { estado:",
     "      ...(false\n        ? { estado:",
     SAIDA),
    # Um `status` que nao e da Meta chega ao `ingerir`: `os tres desfechos que nao escrevem nao chamam o ingerir`.
    ('estagio: um status fora dos quatro da Meta chega ao ingerir', SAIDA_ESTAGIO,
     '    if (!ESTADOS_DA_META.includes(estado.estado as Estado)) return "estado_desconhecido";',
     "",
     SAIDA),
    # O `Saida` do estagio deixa de avisar um `statuses` sem mensagem: `o Saida do estagio avisa um statuses cuja mensagem ainda nao esta gravada`.
    ('estagio: o Saida do estagio deixa de avisar', SAIDA_ESTAGIO,
     "saidaQueSoIngere(bd, deps.log)",
     "saidaQueSoIngere(bd)",
     SAIDA),
    # O nome de outro tenant serve: `test_o_nome_de_outro_tenant_nao_serve`.
    ('apresentacao: o nome da loja de outro tenant serve', AG_GRAFOS,
     '    if lida is not None and lida[0] == estado.get("tenant_id"):',
     "    if lida is not None:",
     AGR_UNIT),
    # O nome deixa de se ler antes do turno: `test_a_primeira_resposta_comeca_pela_frase_da_fixture`.
    ('apresentacao: o nome da loja deixa de se ler antes do turno', AG_GRAFOS,
     "            loja = (invocacao.tenant_id, await self._loja(invocacao.tenant_id))",
     "            loja = None",
     AGR_UNIT),
    # O no ignora a porta `loja`: `test_a_loja_do_turno_vence_a_da_persona_e_sem_nenhuma_nao_ha_nome`.
    ('apresentacao: a porta loja deixa de ser lida', AG_VEN_ENVIO,
     "    lido = deps.loja(estado) if estado is not None else None",
     "    lido = None",
     AGR_UNIT),
    # O arranque liga a porta na omissao: `test_a_loja_le_se_pela_ligacao_de_leitura_e_chega_ao_dependencias`.
    ('apresentacao: o arranque liga a porta loja na omissao', AG_MAIN,
     '        "loja": loja_do_turno,',
     '        "loja": __import__("kamba_agr.verticais.vendedor.nos").verticais.vendedor.nos._sem_loja,',
     AGR_UNIT),
    # O nome le-se pela ligacao da tranca: o mesmo ensaio.
    ('apresentacao: o nome da loja le-se pela ligacao da tranca', AG_MAIN,
     "        nome_da_loja=leitor_da_loja(ligar_para_leitura),",
     "        nome_da_loja=leitor_da_loja(ligar_para_tranca),",
     AGR_UNIT),
    # ------------------------------------- KAM-098 (revisao do off-boarding)
    #
    # Seis, e cada uma tira uma barreira que so a base tem. O alvo e a revisao
    # descoberta pelo *glob* (`REV_OFFBOARDING`).
    #
    # Uma fase repetida entra (criterio 9): `test_uma_linha_por_tenant_e_por_fase`.
    ("offboarding: a fase repete-se", REV_OFFBOARDING,
     "          CONSTRAINT offboarding_run_pkey PRIMARY KEY (tenant_id, fase),\n",
     "          CONSTRAINT offboarding_run_pkey PRIMARY KEY (tenant_id, fase, prazo_at),\n",
     "tests"),
    # O lote muda a fase de uma linha: `test_o_lote_muda_o_estado_o_prazo_e_o_resultado_e_nao_a_fase`.
    ("offboarding: o lote reescreve a fase", REV_OFFBOARDING,
     '    op.execute("GRANT UPDATE (estado, prazo_at, resultado) ON platform.offboarding_run TO kamba_batch")\n',
     '    op.execute("GRANT UPDATE (estado, prazo_at, resultado, fase) ON platform.offboarding_run TO kamba_batch")\n',
     "tests"),
    # A descida larga as fases escritas: `test_o_downgrade_recusa_com_fases_escritas`.
    ("offboarding: a descida larga as fases", REV_OFFBOARDING,
     "          IF EXISTS (SELECT 1 FROM platform.offboarding_run) THEN\n",
     "          IF false THEN\n",
     "tests"),
    # A aplicacao le as fases de todos: `test_a_aplicacao_nao_le_nada`.
    ("offboarding: a aplicacao le as fases", REV_OFFBOARDING,
     '    op.execute("GRANT SELECT ON platform.offboarding_run TO kamba_audit")\n',
     '    op.execute("GRANT SELECT ON platform.offboarding_run TO kamba_audit, kamba_app")\n',
     "tests"),
    # O dono da tabela le as fases de todos os tenants: `test_a_rls_esta_ligada_e_forcada`.
    ("offboarding: as fases perdem o FORCE da RLS", REV_OFFBOARDING,
     '    rls.enable_tenant_rls("offboarding_run")\n',
     '    rls.enable_tenant_rls("offboarding_run")\n    op.execute("ALTER TABLE platform.offboarding_run NO FORCE ROW LEVEL SECURITY")\n',
     "tests"),
    # O CHR deixa de subscrever a suspensao, e a cache serve o tenant suspenso
    # ao AGR ate ao TTL (KAM-058, criterio 2): `test_o_chr_subscreve_a_suspensao_e_o_encerramento`.
    ("offboarding: o CHR nao subscreve a suspensao", REV_OFFBOARDING,
     '    ("chr", "tenant.suspended", "1", "transacao", "false"),\n',
     "",
     "tests"),
    # ------------------------------------------------------------- KAM-456
    #
    # Uma subscricao nova volta a trazer as ultimas 24 horas (KAM-485).
    ("subscricao nova: traz o que aconteceu antes dela", EV_CONSULTAS_CONSUMO,
     "     AND l.registado_em >= s.desde\n", "", CONSUMO),
    # O mesmo pelo publicador, com o outbox atrasado: `test_com_o_outbox_atrasado_...`.
    ("subscricao nova: o publicador entrega-lhe o atrasado", EV_PUBLICADOR,
     " && !(registado < Number(s.desde))", "", "tests_eventos"),
    # As que nascem na mesma instalacao que a revisao ficavam a valer desde sempre.
    ("subscricao nova: as da mesma instalacao trazem o passado", REV_SUBSCRICAO_DESDE,
     "UPDATE platform.evt_subscricoes SET desde = now() - interval '1 minute' ",
     "UPDATE platform.evt_subscricoes SET desde = '-infinity' ", "tests"),
    # O evento de uma transaccao que abriu antes da migracao perde-se.
    ("subscricao nova: sem folga para a transaccao aberta", REV_SUBSCRICAO_DESDE,
     "SET DEFAULT now() - interval '1 minute'", "SET DEFAULT now()", CONSUMO),
    # As que ja existiam deixam de recuperar o que a fila perdeu antes da revisao.
    ("subscricao nova: as antigas contam a partir da revisao", REV_SUBSCRICAO_DESDE,
     "timestamptz NOT NULL DEFAULT '-infinity'", "timestamptz NOT NULL DEFAULT now()", "tests"),
    # O tipo por conhecer volta a morrer a primeira, no AGR e no indice.
    ("subscricao nova: o agr desiste a primeira", AG_EVT_CONSUMO,
     """        if entrega.tentativas < TENTATIVAS:
            self._contado_so("adiado")
            raise EntregaPorRepetir(
                atraso_da_tentativa""",
     """        if entrega.tentativas < 0:
            self._contado_so("adiado")
            raise EntregaPorRepetir(
                atraso_da_tentativa""", AGR_UNIT),
    ("subscricao nova: o idx desiste a primeira", IDX_ENTREGA,
     "            if entrega.tentativas < TENTATIVAS:\n", "            if entrega.tentativas < 0:\n", PYCORE_UNIT),
    # A entrada volta a dizer so `tentativas_esgotadas`: `test_seis_falhas_por_falta_de_conversa`.
    ("ultima falha: o agr deixa de a guardar", AG_EVT_CONSUMO,
     "                ultima_falha=codigo_da_falha(erro),\n",
     "",
     AGR_UNIT),
    # O mesmo no indice: `test_a_entrada_diz_a_causa_da_ultima_tentativa`.
    ("ultima falha: o idx deixa de a guardar", IDX_ENTREGA,
     "                ligacao, envelope, MOTIVO_TENTATIVAS_ESGOTADAS, entrega.tentativas, falha\n",
     "                ligacao, envelope, MOTIVO_TENTATIVAS_ESGOTADAS, entrega.tentativas\n",
     PYCORE_UNIT),
    # A mensagem no lugar da classe: `test_o_desconhecido_leva_a_classe_e_nunca_a_mensagem`.
    ("ultima falha: o desconhecido leva a mensagem", FALHA_PY,
     "    return str(codigo_com_classe(DESCONHECIDO, type(origem).__name__))",
     '    return f"{DESCONHECIDO}:{erro}"',
     PYCORE_UNIT),
    # O `NotificacaoIndisponivel` no lugar do defeito: `test_a_classe_e_a_da_origem`.
    ("ultima falha: a classe e a de quem embrulha", FALHA_PY,
     "        origem = actual\n",
     "",
     PYCORE_UNIT),
    # Um 401 do COM manda reprocessar em vao: `test_pelo_cliente_verdadeiro`.
    ("ultima falha: uma resposta recusada passa por COM em baixo",
     "services/agr/src/kamba_agr/eventos/encomenda.py",
     " and not erro.respondeu\n",
     "\n",
     AGR_UNIT),
    # Um COM em baixo le-se como uma recusa dele: `test_os_dois`.
    ("ultima falha: o COM em baixo passa por recusa", "services/agr/src/kamba_agr/eventos/encomenda.py",
     "            classe = EncomendaSemResposta if em_baixo else EncomendaPorLer",
     "            classe = EncomendaPorLer",
     AGR_UNIT),
    # Os consumidores em TypeScript voltam a gravar a mensagem do erro:
    # `test_um_handler_que_falha_sempre_abre_uma_entrada_com_seis_tentativas`.
    ("ultima falha: o TypeScript volta a gravar a mensagem", FALHA_TS,
     "  let texto = String(codigoComClasse(ERRO_TECNICO, classeDe(erro)));",
     "  let texto = String(erro);",
     CONSUMO),
    # A coluna aceita texto livre: `test_a_coluna_recusa_uma_mensagem_um_telefone_e_uma_referencia`.
    ("ultima falha: a classe aceita qualquer texto", REV_ULTIMA_FALHA,
     "                       AND ultima_falha_classe ~ '^[A-Za-z_][A-Za-z0-9_]{0,63}$'))",
     "                       AND true))",
     AGR),
]




#: O que a copia leva. `tools/kamba_yaml.py` e `ci/` nao sao codigo de `db/`,
#: mas a suite de isolamento le deles as listas de excepcoes.
def _recusar_importacao_por_pacote() -> None:
    """Recusa se um teste de `core-ts` importar o pacote por especificador.

    A copia leva o `dist` do `core-ts` (sem ele, o `meta-sim` nao carrega), e um
    `dist` na copia e uma segunda fonte do mesmo codigo: um teste que importasse
    `@kamba/core-ts/<modulo>` lia a construcao e nao a fonte mutada, e a prova
    dava «apanhada» sem nada ter sido apanhado. Esta guarda e o que torna a
    razao escrita em `_copiar` verificavel em vez de uma intencao.

    A convencao da casa ja e importar por caminho relativo nos testes, e e esta
    a razao — a mesma que fez a cobertura de `src/outbound/` cair em `dist/` na
    primeira versao do KAM-015.
    """
    achados: list[str] = []
    for pasta in ("tests", "tests_bd"):
        raiz = RAIZ / "packages" / "core-ts" / pasta
        if not raiz.is_dir():
            continue
        for ficheiro in sorted(raiz.rglob("*.ts")):
            texto = ficheiro.read_text(encoding="utf-8")
            if '"@kamba/core-ts' in texto or "'@kamba/core-ts" in texto:
                achados.append(str(ficheiro.relative_to(RAIZ)).replace("\\", "/"))
    if achados:
        raise SystemExit(
            "a prova por mutacao nao pode correr: estes testes importam "
            "`@kamba/core-ts` por especificador, e a copia leva o `dist` — a "
            "mutacao aplicar-se-ia a fonte e o teste leria a construcao:\n  "
            + "\n  ".join(achados)
            + "\nImporte por caminho relativo (`../src/<modulo>/index.ts`)."
        )


def _copiar(destino: Path, suite: str = "tests") -> None:
    ignorar = shutil.ignore_patterns("__pycache__")
    if suite in SUITES_DE_TOOLS:
        # As baterias de `tools/` nao abrem `db/`, `libs/py-core` nem
        # `packages/core-ts`: cada mutacao do gate 9 pagava megabytes de copia
        # para nada, e sao 25 mutacoes.
        #
        # Cada suite de `tools/` leva o **seu** minimo, e nao o de outra: levar
        # a copia do gate 9 para a suite das contagens dava a linha de base
        # vermelha, e uma mutacao «apanhada» sobre isso nao significa nada.
        COPIA_DE_TOOLS[suite](destino, ignorar)
        return
    shutil.copytree(RAIZ / "db", destino / "db", ignore=ignorar)
    shutil.copytree(RAIZ / "libs" / "py-core", destino / "libs" / "py-core", ignore=ignorar)
    # KAM-025: o servico AGR. **E a regra escrita no fim desta funcao a ser
    # cumprida a primeira vez por quem a leu**: as oito mutacoes `agr:` mudam
    # ficheiros de `services/agr/src/kamba_agr/`, a `tests_agr` importa-os pelo
    # `sys.path` relativo a raiz da copia, e sem esta linha a linha de base da
    # suite ficava vermelha com `ModuleNotFoundError: No module named
    # 'kamba_agr'` — e uma mutacao «apanhada» sobre isso nao significa nada.
    # Encontrado pelo proprio corredor, na primeira execucao das oito.
    shutil.copytree(
        RAIZ / "services" / "agr", destino / "services" / "agr", ignore=ignorar
    )
    # KAM-044: o **src** do COM, e e a mesma regra do fim desta funcao a ser
    # cumprida outra vez. A `tests_encomendas` le as cadeias SQL do proprio
    # TypeScript (`services/com/src/orders/consultas.ts`, pelo
    # `ConsultaDoTypeScript`), como a `tests_produtos` e a `tests_servicos` ja
    # faziam — e **e por isso que nenhuma delas tinha mutacoes**: sem esta
    # linha, a linha de base da suite fica vermelha com
    # `FileNotFoundError: ...\services\com\src\orders\consultas.ts` e
    # nenhuma mutacao se pode provar. Encontrado pelo proprio corredor, na
    # primeira execucao das sete mutacoes da `0030`.
    #
    # So o `src`: os `node_modules` do worktree sao *symlinks* e a copia deles
    # custaria minutos por mutacao, e a suite nao os abre.
    shutil.copytree(
        RAIZ / "services" / "com" / "src",
        destino / "services" / "com" / "src",
        ignore=ignorar,
    )
    # KAM-312: e o `package.json` do COM, que o `src/meta.ts` le
    # (`../package.json`). Sem ele o condutor de Node da `tests_isolamento` nao
    # importa o COM, e a linha de base cai com 21 achados de rotas nao executadas
    # (corrida `47691905611`). Os outros servicos levam-no mais abaixo.
    shutil.copy(
        RAIZ / "services" / "com" / "package.json",
        destino / "services" / "com" / "package.json",
    )
    # KAM-438: e o condutor das marcacoes, que o `tests_servicos/test_lembretes.py` lanca.
    (destino / "services" / "com" / "tests").mkdir()
    # KAM-393: e o do carrinho guardado, que o `tests_entrada/test_carrinho_guardado.py` lanca.
    for condutor in ("marcacoes_runner.ts", "carrinhos_runner.ts"):
        shutil.copy(
            RAIZ / "services" / "com" / "tests" / condutor,
            destino / "services" / "com" / "tests" / condutor,
        )
    shutil.copytree(RAIZ / "ci", destino / "ci", ignore=shutil.ignore_patterns("coverage", "sbom"))
    # KAM-028: **um** ficheiro de `docs/`, e nao a pasta. O
    # `test_os_kinds_que_faltam_ao_kam032_estao_registados` le a lista de
    # dividas para confirmar que os tres `kind` que o KAM-032 precisa estao
    # registados com credor — uma afirmacao sobre o **repositorio**, e nao sobre
    # o codigo. Sem o ficheiro, a linha de base da `agr_unit` fica vermelha com
    # `FileNotFoundError` e nenhuma mutacao se pode provar: e a regra do fim
    # desta funcao a valer para um teste que le um documento.
    (destino / "docs").mkdir(parents=True, exist_ok=True)
    shutil.copy(
        RAIZ / "docs" / "dividas-documentais.md",
        destino / "docs" / "dividas-documentais.md",
    )
    # KAM-061: o `docs/tecnica/05`, pela mesma regra. A `tests_produtos` le o
    # contrato de saida da tool **do documento** (§6.3) em dois ensaios — o
    # `test_oferta_viva` do KAM-051 e o `test_indice` deste —, e sem ele a linha
    # de base da suite fica vermelha com `FileNotFoundError` e nenhuma mutacao
    # da suite se pode provar. Medido: o defeito ja la estava desde o KAM-051,
    # que nunca correu as suas mutacoes fora do `--aplicaveis`.
    (destino / "docs" / "tecnica").mkdir(parents=True, exist_ok=True)
    shutil.copy(
        RAIZ / "docs" / "tecnica" / "05_Indice_Pesquisa_Motor_Atencao.md",
        destino / "docs" / "tecnica" / "05_Indice_Pesquisa_Motor_Atencao.md",
    )
    # KAM-032: o dicionario, pela mesma razao do ficheiro acima. O `TestCanon`
    # do `test_validador.py` confronta os sete veredictos, os cinco blocos e as
    # cinco metricas com o §3.30 — uma afirmacao sobre o **repositorio**, que a
    # copia tem de levar para a linha de base nao ficar vermelha.
    (destino / "specs").mkdir(parents=True, exist_ok=True)
    shutil.copy(
        RAIZ / "specs" / "02_Dicionario_de_Dados_Canonico.md",
        destino / "specs" / "02_Dicionario_de_Dados_Canonico.md",
    )
    # KAM-034: o inventario de segredos, **um** ficheiro de `ops/`. O
    # `test_o_id_do_segredo_esta_no_inventario` do `test_api_interna.py` le-o
    # para confirmar que o `agr_internal_token` (e agora o
    # `chatwoot_bot_secret`) tem entrada — uma afirmacao sobre o
    # **repositorio**, como o dicionario e a lista de dividas acima. Entra
    # porque esta bateria passou a estar no `MODULOS_DO_AGR_UNIT`: ate ai
    # ninguem a corria no corredor de mutacoes, e por isso ninguem precisava do
    # ficheiro. Sem ele a linha de base da `agr_unit` fica vermelha com
    # `FileNotFoundError`, e e a regra do fim desta funcao outra vez.
    (destino / "ops").mkdir(parents=True, exist_ok=True)
    shutil.copy(
        RAIZ / "ops" / "secrets-inventory.yaml",
        destino / "ops" / "secrets-inventory.yaml",
    )
    # KAM-312: os paineis do KAM-081. O `test_custo.py` e o `test_custo_schema.py`
    # leem os dois JSON do repositorio; sem eles a linha de base da `tests` dava
    # `FileNotFoundError` desde o `b4fc0e11`, e a tarefa nocturna caiu por isso
    # ate a recusa do especificador (KAM-219) passar a cair antes.
    shutil.copytree(RAIZ / "ops" / "paineis", destino / "ops" / "paineis", ignore=ignorar)
    # KAM-312: e o `golden/` (276 KB). O `test_guardas.py` do AGR le os casos de
    # injeccao do repositorio; sem ele a linha de base da `agr_unit` dava
    # `KeyError: 'ven-inj-007'` desde o `e88d5b58` (KAM-299).
    shutil.copytree(RAIZ / "golden", destino / "golden", ignore=ignorar)
    # KAM-312: e o resto do que a linha de base da `tests` le do repositorio e
    # nenhuma noite mostrou, porque o diagnostico corta nas 20 linhas e as
    # causas acima caiam antes: o doc 09 (`TestEstimativasDoDoc09` do
    # `test_custo.py`), a cobertura de *backup* (`test_offboarding.py`), o
    # `env_dev` (`test_semente_dev.py`), e o `test_loja_staging.py`, que importa
    # o `k3s_staging` (e por ele o `compose_prod`, o `supply_chain`, o `sbom` e
    # o `ci_waivers`) e le o *compose*, a configuracao de `staging`, a politica
    # de categorias e os `Dockerfile` (fim desta funcao); e o `tools/piloto`
    # (`test_piloto_export.py`) e o `infra/modules` (`test_breakglass.py`).
    shutil.copy(
        RAIZ / "docs" / "tecnica" / "09_Topologia_Operacao_Escala.md",
        destino / "docs" / "tecnica" / "09_Topologia_Operacao_Escala.md",
    )
    for pasta in (("infra", "compose"), ("infra", "k3s"), ("infra", "backup"),
                  ("infra", "modules"), ("policy", "categorias")):
        shutil.copytree(RAIZ.joinpath(*pasta), destino.joinpath(*pasta), ignore=ignorar)
    # (Os pacotes de `tools/` vao abaixo, depois do `mkdir` dele.)
    # (**Aqui esteve uma copia de um ficheiro de `packages/core-ts`, e sai
    # porque era redundante.** O `test_os_motivos_sao_os_dois_primeiros_do_hnd`
    # do KAM-034 le o `MOTIVOS_DE_RECUSA` do `hnd/assinatura.ts`, e a copia
    # inteira de `packages/core-ts` mais abaixo ja o leva — a copia de um
    # ficheiro so, feita **antes** dela, criava a pasta e o `copytree` seguinte
    # rebentava com `FileExistsError`. Medido na primeira execucao das vinte
    # mutacoes `handoff:`.)
    # KAM-030: a pasta `llm/` e o `infra/llm/`, e as duas por baterias que leem
    # **o repositorio** e nao um duplo.
    #
    # O `test_llm_precos` e o `test_llm_aliases` abrem o `llm/aliases.yaml` e o
    # `llm/precos.yaml` reais — de proposito: assim uma tarifa trocada ou um
    # fornecedor fora do inventario sao apanhados pela bateria e nao so pelo
    # lint. O `test_llm_chaves` carrega o `infra/llm/chaves.py` pelo caminho,
    # porque ele vive fora de qualquer pacote instalado (corre a mao na Fase 0).
    # Sem estas duas copias a linha de base da `agr_unit` fica vermelha com
    # `FileNotFoundError`, e e a regra do fim desta funcao outra vez.
    shutil.copytree(RAIZ / "llm", destino / "llm", ignore=ignorar)
    shutil.copytree(RAIZ / "infra" / "llm", destino / "infra" / "llm", ignore=ignorar)
    (destino / "tools").mkdir()
    shutil.copy(RAIZ / "tools" / "kamba_yaml.py", destino / "tools" / "kamba_yaml.py")
    # KAM-312: os pacotes de `tools/` da linha de base da `tests` (ver acima).
    # E o `eval_search`, com o `eval/search` que ele le (`dataset.py`, `gate.py`):
    # o `tests_produtos/test_activacao_do_lexico.py` importa-o (corrida
    # `47692445564`).
    for pacote in ("k3s_staging", "compose_prod", "supply_chain", "sbom", "env_dev", "piloto",
                   "eval_search"):
        shutil.copytree(RAIZ / "tools" / pacote, destino / "tools" / pacote, ignore=ignorar)
    shutil.copytree(RAIZ / "eval" / "search", destino / "eval" / "search", ignore=ignorar)
    shutil.copy(RAIZ / "tools" / "ci_waivers.py", destino / "tools" / "ci_waivers.py")
    # KAM-143: a sonda, que o `tests_integracao/base.py` importa. Sem ela a linha
    # de base dessa suite nao carregava, e as fatias com as duas mutacoes do
    # KAM-425 recusavam-se a medir.
    shutil.copy(RAIZ / "tools" / "healthz_check.py", destino / "tools" / "healthz_check.py")
    # KAM-030: o gerador, para o `TestParidadeComOLlmConfig` do
    # `test_llm_aliases` o carregar pelo caminho. E a maquina que impede a copia
    # de quatro superficies em `kamba_agr/llm/aliases.py` de divergir dele; sem
    # ele, aquela bateria mede «nao ha ficheiro».
    shutil.copytree(
        RAIZ / "tools" / "llm_config", destino / "tools" / "llm_config", ignore=ignorar
    )
    # O modulo de identidade (KAM-008): a fonte e os testes, sem `node_modules`
    # nem `dist` — a suite vai buscar os modulos a `KAMBA_RAIZ_NODE_MODULES`.
    shutil.copytree(
        RAIZ / "packages" / "core-ts", destino / "packages" / "core-ts",
        ignore=shutil.ignore_patterns("node_modules", "dist"),
    )
    # **E o `packages/contracts`, com o `dist` (KAM-014).** Os `node_modules`
    # chegam por `--volume` da arvore real, e a ligacao de *workspace* do pnpm e
    # relativa: `packages/core-ts/node_modules/@kamba/contracts` aponta para
    # `../../contracts`, que se resolve **dentro da copia**. Sem esta pasta,
    # qualquer teste que importe `@kamba/contracts` rebenta com
    # `ERR_MODULE_NOT_FOUND` — e e isso que a linha de base da suite `tests_chr`
    # dizia, porque o `chr/eventos.ts` valida o payload pelo catalogo de
    # contratos antes de o emitir.
    #
    # Leva o `dist` e nao so a fonte: e importado como **pacote**, pelo
    # `exports` do seu `package.json`, e nao por caminho relativo.
    shutil.copytree(
        RAIZ / "packages" / "contracts", destino / "packages" / "contracts",
        ignore=shutil.ignore_patterns("node_modules"),
    )
    # O dicionario exportado: a suite de entrada compara o dominio de `kind` e
    # de `motivo` com **tres** fontes, e uma delas e este ficheiro.
    shutil.copytree(RAIZ / "canon", destino / "canon", ignore=ignorar)
    # **O `tools/meta-sim` e o `config/` (KAM-015)**, e os dois pela regra
    # escrita mais abaixo: uma mutacao nova sobre uma suite que os abre obriga a
    # acrescenta-los aqui.
    #
    # O simulador vai sem `dist`, ao contrario do `packages/contracts`: o seu
    # `exports` aponta para `./src/index.ts` e nao para uma pasta construida. Os
    # `node_modules` chegam por `--volume` da arvore real, como os dos outros.
    # Sem esta pasta, o `import { GraphFalso } from "@kamba/meta-sim"` do ensaio
    # da saida rebenta com `ERR_MODULE_NOT_FOUND` — a ligacao de *workspace* e
    # relativa e resolve-se **dentro da copia**.
    #
    # O `config/meta_rates.yaml` e a outra fonte das tarifas, e a suite
    # `tests_outbound` compara-a com as constantes de `tarifas.ts`: sem ele, o
    # `setUpClass` do `TestTarifas` levanta e a linha de base fica vermelha —
    # isto e, nenhuma mutacao da suite se pode provar. Medido ao correr a
    # primeira.
    shutil.copytree(
        RAIZ / "tools" / "meta-sim", destino / "tools" / "meta-sim",
        ignore=shutil.ignore_patterns("node_modules", "dist", "__pycache__"),
    )
    # **E o `dist/entrada` do `core-ts`, e so ele.** O `meta-sim` importa
    # `@kamba/core-ts/entrada` como **pacote** (tres ficheiros seus leem de la os
    # nomes de campo e os `wa_type`, em vez de os reescrever), e o `exports` do
    # `core-ts` aponta esse subcaminho para `dist/entrada/index.js`. Sem esta
    # pasta, o `import { GraphFalso }` morre com `ERR_MODULE_NOT_FOUND` —
    # medido, e e o que a linha de base da suite `tests_outbound` dizia.
    #
    # **O `dist` inteiro e nao so o `dist/entrada`**: o `dist/entrada/registo.js`
    # importa o `dist/logger/index.js`, e uma construcao e um grafo — recortar
    # uma pasta dele da `ERR_MODULE_NOT_FOUND` na seguinte (medido, nesta ordem).
    #
    # **E um `dist` na copia podia mascarar uma mutacao**: se um teste importasse
    # `@kamba/core-ts/<modulo>` em vez de `../src/<modulo>/index.ts`, a mutacao
    # aplicava-se a fonte, o teste lia a construcao antiga, e a prova dizia
    # «apanhada» sem nada ter sido apanhado. Por isso **confere-se**, em vez de
    # se confiar: a guarda abaixo recusa a copia se algum teste de `core-ts`
    # importar o pacote por especificador. Hoje nenhum o faz — todos importam
    # por caminho relativo, que e a convencao da casa precisamente por isto.
    _recusar_importacao_por_pacote()
    dist = RAIZ / "packages" / "core-ts" / "dist"
    if dist.is_dir():
        shutil.copytree(dist, destino / "packages" / "core-ts" / "dist")
    shutil.copytree(RAIZ / "config", destino / "config", ignore=ignorar)
    # E o que a **lista inteira** precisa de encontrar, mesmo que esta suite nao
    # o corra: o `tests/test_mutacoes.py` corre `--aplicaveis` sobre a lista real
    # **de dentro da copia**, e um ficheiro que falte conta como mutacao nao
    # aplicavel. Sem isto, as 24 entradas do KAM-131 (`tools/scan_secrets`, o
    # `ci.yaml` e o `Makefile`) davam a linha de base vermelha em **todas** as
    # mutacoes da suite `tests` — isto e, nenhuma se podia correr. Encontrado
    # ao correr as do KAM-005; sao poucos kilobytes.
    shutil.copytree(
        RAIZ / "tools" / "scan_secrets", destino / "tools" / "scan_secrets",
        ignore=ignorar,
    )
    # **E aconteceu outra vez, duas vezes.** O KAM-158 acrescentou quatro
    # mutacoes sobre `tools/lint_contagens` e o KAM-007 dezassete sobre
    # `tools/contract_diff` e `contratos/`, e nenhum dos dois estendeu esta
    # copia. Resultado: `aplicaveis()` dava **22** nao aplicaveis de dentro da
    # copia, a linha de base da suite `tests` ficava vermelha, e com ela
    # **nenhuma mutacao desta suite se podia provar** — a prova dizia «a copia
    # sem mutacao nao corre verde» e parava. Descoberto ao correr as do
    # KAM-012.
    #
    # A regra, escrita para a proxima vez: **uma mutacao nova sobre um ficheiro
    # que esta copia nao leva obriga a acrescenta-lo aqui**, mesmo que a suite
    # dela seja outra.
    shutil.copytree(
        RAIZ / "tools" / "lint_contagens", destino / "tools" / "lint_contagens",
        ignore=ignorar,
    )
    shutil.copytree(
        RAIZ / "tools" / "contract_diff", destino / "tools" / "contract_diff",
        ignore=ignorar,
    )
    shutil.copytree(RAIZ / "contratos", destino / "contratos", ignore=ignorar)
    # **E outra vez, pela regra escrita acima** (KAM-027). As mutacoes `registo:`
    # correm na suite `agr_unit`, que le quatro coisas que esta copia nao levava:
    # os ficheiros do registo, o `tools/lint_arch` (o teste de paridade da guarda
    # do SBOM le a lista de bloqueio pelo `load_entries`, que e quem a valida), a
    # lista em si, e o `tools/canon_lint` (o teste que confronta a lista fechada
    # das seis validacoes nos dois lados). Sem elas a linha de base daquela suite
    # fica vermelha e nenhuma mutacao dela se pode provar.
    shutil.copytree(RAIZ / "registry", destino / "registry", ignore=ignorar)
    shutil.copytree(
        RAIZ / "tools" / "lint_arch", destino / "tools" / "lint_arch", ignore=ignorar
    )
    shutil.copytree(
        RAIZ / "tools" / "canon_lint", destino / "tools" / "canon_lint", ignore=ignorar
    )
    shutil.copy(RAIZ / "tools" / "blocklist.yaml", destino / "tools" / "blocklist.yaml")
    # **E o dicionario canonico em Markdown**, e nao so o `canon/` exportado. O
    # teste que a isencao do *gate* 3b promete — o que prende os seis nos
    # obrigatorios e os quatro parametros proibidos ao §3.26 — le a **linha da
    # tabela**, que e o que um leitor humano emenda; o export nao preserva a
    # ordem dentro de uma linha. Sem este ficheiro a linha de base da `agr_unit`
    # ficava vermelha com `FileNotFoundError`, e nenhuma mutacao dela se podia
    # provar. Medido, ao correr as tres novas do KAM-027.
    (destino / "specs").mkdir(exist_ok=True)
    shutil.copy(
        RAIZ / "specs" / "02_Dicionario_de_Dados_Canonico.md",
        destino / "specs" / "02_Dicionario_de_Dados_Canonico.md",
    )
    (destino / ".github" / "workflows").mkdir(parents=True)
    shutil.copy(
        RAIZ / ".github" / "workflows" / "ci.yaml",
        destino / ".github" / "workflows" / "ci.yaml",
    )
    shutil.copy(RAIZ / "Makefile", destino / "Makefile")
    # KAM-066: o *harness* de isolamento cruzado, e **a regra escrita no fim
    # desta funcao a ser cumprida outra vez**. O
    # `db/tests_isolamento/test_casos_cruzados.py` importa `isolamento` de
    # `tools/`, e sem estas linhas a linha de base da `tests_isolamento` ficava
    # vermelha com `ModuleNotFoundError: No module named 'isolamento'` — e uma
    # mutacao «apanhada» sobre isso nao significa nada. Medido, na primeira
    # execucao da mutacao do predicado de contacto.
    #
    # Cinco pecas, e cada uma tem razao:
    #
    #   tools/isolamento   o *harness*: a enumeracao, o registo, o oraculo, as
    #                      baterias e o condutor
    #   registry/          a enumeracao de *tools* e de consumidores le-o, e o
    #                      caso `JOB/filas-de-evento` confronta a derivacao do
    #                      nome de fila com os consumidores que ele declara
    #   specs/INDICE.md    o leitor de dispensas confronta o credor com o §4 do
    #                      backlog: sem o ficheiro, levanta
    #   services/gwy,      a fonte que a enumeracao de rotas varre e que o
    #   worker-canal,      condutor importa. O `services/agr` e o
    #   onboarding-web    `services/com/src` ja vinham acima
    shutil.copytree(
        RAIZ / "tools" / "isolamento", destino / "tools" / "isolamento",
        ignore=ignorar,
    )
    # `dirs_exist_ok`: o `registry/` ja vem de cima (a validacao do registo do
    # AGR precisa dele), e repeti-lo rebentava com `FileExistsError` no Windows.
    # Copia-se de novo em vez de confiar na ordem: esta funcao e longa e a
    # proxima linha a mudar de sitio nao pode partir a linha de base.
    shutil.copytree(
        RAIZ / "registry", destino / "registry", ignore=ignorar, dirs_exist_ok=True
    )
    shutil.copy(RAIZ / "specs" / "INDICE.md", destino / "specs" / "INDICE.md")
    # **So o `src/`**, como o `services/com` acima, e por uma razao de sistema de
    # ficheiros: `services/gwy/node_modules` leva os atalhos do `pnpm`, e o
    # `copytree` do Windows nao os consegue seguir (`WinError 1920`). Os modulos
    # chegam a copia por atalho, do `KAMBA_RAIZ_NODE_MODULES` — ver
    # `tools/isolamento/condutor/ponte.py`, `ARVORES_DE_MODULOS`.
    # KAM-278: o `pay` tambem, pelo caso X-01 do callback do facilitador.
    for servico in ("gwy", "worker-canal", "onboarding-web", "pay"):
        shutil.copytree(
            RAIZ / "services" / servico / "src",
            destino / "services" / servico / "src",
            ignore=ignorar,
        )
        shutil.copy(
            RAIZ / "services" / servico / "package.json",
            destino / "services" / servico / "package.json",
        )
    # KAM-515: e o `tests_bd` do GWY, que o `tests_integracao/test_gwy_canais.py` lanca. Sem ele o
    # `node --test` nao encontra o ficheiro e a linha de base da `tests_integracao` cai.
    shutil.copytree(
        RAIZ / "services" / "gwy" / "tests_bd", destino / "services" / "gwy" / "tests_bd", ignore=ignorar
    )
    # KAM-312: e o `tests/apoio` do `onboarding-web`, que o
    # `tests_lote/test_rota_interna_rede.py` corre num contentor
    # (`node tests/apoio/servir_rota_interna.ts`). Sem ele o servidor de ensaio
    # nao arranca e a linha de base da `tests_lote` cai (corrida `47692445564`).
    shutil.copytree(
        RAIZ / "services" / "onboarding-web" / "tests" / "apoio",
        destino / "services" / "onboarding-web" / "tests" / "apoio",
        ignore=ignorar,
    )
    # KAM-312: o `Dockerfile` de cada servico, que o `fonte.ler` do
    # `k3s_staging` le para o `test_loja_staging.py`. No fim, porque as copias
    # de `services/` acima criam as pastas.
    for dockerfile in sorted(RAIZ.glob("services/*/Dockerfile")):
        alvo = destino / dockerfile.relative_to(RAIZ)
        if not alvo.exists():
            alvo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(dockerfile, alvo)
    if suite in ("tests_integracao", "tests_lote"):
        # KAM-557: o ensaio da loja nova arranca os servicos com o que o compose de `staging` lhes monta.
        # KAM-546: e o `contratos_propostos.bd.test.ts` le os textos de `gov/contratos`.
        # KAM-541 e KAM-550: e a `tests_lote` corre as consultas escritas nos guias.
        for pasta in ("gov", "infra/golive", "docs/runbooks"):
            shutil.copytree(RAIZ / pasta, destino / pasta, ignore=ignorar, dirs_exist_ok=True)


def _copiar_para_o_gate_9(destino: Path, ignorar) -> None:
    """O que as mutacoes do gate 9 precisam, e **so** isso (KAM-131).

    O gate 9 nao tem base de dados nenhuma: a copia leva o `scan_secrets`, o
    `ci/secrets-allow.yaml` que ele le, o `tools/kamba_yaml.py` que o le, e os
    dois ficheiros de registo que o `test_ci_gate9.py` confronta.
    """
    shutil.copytree(
        RAIZ / "tools" / "scan_secrets", destino / "tools" / "scan_secrets",
        ignore=ignorar,
    )
    (destino / "tools" / "kamba_yaml.py").parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(RAIZ / "tools" / "kamba_yaml.py", destino / "tools" / "kamba_yaml.py")
    (destino / "ci").mkdir(parents=True, exist_ok=True)
    shutil.copy(
        RAIZ / "ci" / "secrets-allow.yaml", destino / "ci" / "secrets-allow.yaml"
    )
    # O unico ficheiro de `tools/lint_arch/tests` que a copia precisa: o que
    # confronta o job do gate 9 e o alvo `ci-9`.
    testes = destino / "tools" / "lint_arch" / "tests"
    testes.mkdir(parents=True)
    (testes / "__init__.py").write_text("", encoding="utf-8")
    shutil.copy(
        RAIZ / "tools" / "lint_arch" / "tests" / "test_ci_gate9.py",
        testes / "test_ci_gate9.py",
    )
    shutil.copy(RAIZ / "Makefile", destino / "Makefile")
    (destino / ".github" / "workflows").mkdir(parents=True)
    shutil.copy(
        RAIZ / ".github" / "workflows" / "ci.yaml",
        destino / ".github" / "workflows" / "ci.yaml",
    )


def _copiar_para_os_contratos(destino: Path, ignorar) -> None:
    """O que as mutacoes do gate 7 precisam, e so isso (KAM-007).

    Leva o pacote, o `tools/kamba_yaml.py` (o `pii` le a lista aprovada por
    ele), a lista aprovada, e **os contratos**: o `test_catalogo_e_cli.py`
    corre sobre os ficheiros reais, e nao sobre schemas
    inventados — uma logica certa com um catalogo que nao carrega nao serve.
    Leva tambem o `docs/tecnica/06` e o `canon/dicionario.yaml`, que sao as
    duas fontes contra as quais o catalogo e os `enum` se verificam.
    """
    shutil.copytree(
        RAIZ / "tools" / "contract_diff", destino / "tools" / "contract_diff",
        ignore=ignorar,
    )
    shutil.copy(RAIZ / "tools" / "kamba_yaml.py", destino / "tools" / "kamba_yaml.py")
    shutil.copytree(RAIZ / "contratos", destino / "contratos", ignore=ignorar)
    # **E o `registry/`** — a quinta vez, e descoberta pela primeira noite que
    # chegou a correr. O `subscricoes.py` le `registry/*.yaml` por caminho
    # relativo, e o seu docstring ainda diz que a pasta «tem so um README.md»:
    # quatro YAML entraram depois, e o `test_catalogo_e_cli.py` passou a exigir
    # «8 subscricao(oes) lida(s)» — treze desde o KAM-194, com as cinco do `idx`
    # (a quarta forma do registo). Sem a pasta, a copia lia zero.
    shutil.copytree(RAIZ / "registry", destino / "registry", ignore=ignorar)
    (destino / "ci").mkdir(parents=True, exist_ok=True)
    shutil.copy(RAIZ / "ci" / "contratos-allow.yaml", destino / "ci" / "contratos-allow.yaml")
    # E o `docs/tecnica/06`, que e a **fonte** do criterio 1: desde a revisao
    # adversarial (achado M4) o catalogo e verificado contra a tabela do §5 e
    # nao contra o numero 38. Sem o documento, essa bateria nem carrega.
    (destino / "docs" / "tecnica").mkdir(parents=True, exist_ok=True)
    shutil.copy(
        RAIZ / "docs" / "tecnica" / "06_Dados_Eventos_Analytics.md",
        destino / "docs" / "tecnica" / "06_Dados_Eventos_Analytics.md",
    )
    # **E o `canon/dicionario.yaml`** — a quarta vez que a copia fica atras do
    # que a suite abre. O KAM-159 acrescentou o `dominios.py`, que compara os
    # `enum` dos contratos com os dominios do dicionario: o `test_dominios.py`
    # copia-o da raiz real e o canario do `cli.py` (a quinta verificacao) faz o
    # mesmo. A copia do KAM-007 nao o levava, e por isso a linha de base desta
    # suite corria vermelha — em 116 testes, doze `ERROR:` no `test_dominios.py`
    # (nove a copiar o dicionario que nao esta la, tres com `DicionarioAusente`)
    # e os dois `FAIL:` do canario. Com a linha de base vermelha, **nenhuma das
    # dezoito mutacoes de `contratos` se podia provar**: o corredor parava antes
    # de aplicar a primeira. Encontrado ao correr um filtro largo no KAM-015.
    (destino / "canon").mkdir(parents=True, exist_ok=True)
    shutil.copy(RAIZ / "canon" / "dicionario.yaml", destino / "canon" / "dicionario.yaml")


def _copiar_para_o_isolamento(destino: Path, ignorar) -> None:
    """O que as mutacoes do *harness* de isolamento precisam (KAM-066).

    E mais do que o pacote, e cada peca tem razao:

    * `tools/isolamento` — o que se muta e as baterias que o medem;
    * `tools/kamba_yaml.py` — por onde se leem as listas de `ci/`;
    * `ci/isolamento-*.yaml` — as dispensas e as excepcoes ao `SET LOCAL`;
    * `registry/` e `specs/INDICE.md` — a enumeracao de *tools* e de
      consumidores le o registo, e o leitor de dispensas confronta o credor com
      o §4 do backlog;
    * `services/*/src`, `packages/*/src` e `libs/py-core/src` — **a fonte que a
      enumeracao varre e que o *lint* le**. Sem elas a enumeracao devolvia zero
      itens e levantava, e a linha de base da suite ficava vermelha: uma
      mutacao «apanhada» sobre isso nao significa nada (a licao que o KAM-004
      pagou com dez mutacoes em dez);
    * `db/mutacoes.py` — este ficheiro. O `test_lints.py` afirma que a lista de
      mutacoes esta **fora** do corpus do *lint*, porque ela contem, como dado,
      o texto `set_config(..., %s, false)`.
    """
    shutil.copytree(
        RAIZ / "tools" / "isolamento", destino / "tools" / "isolamento",
        ignore=ignorar,
    )
    shutil.copy(RAIZ / "tools" / "kamba_yaml.py", destino / "tools" / "kamba_yaml.py")
    (destino / "ci").mkdir(parents=True, exist_ok=True)
    for nome in ("isolamento-dispensas.yaml", "isolamento-set-sessao.yaml"):
        shutil.copy(RAIZ / "ci" / nome, destino / "ci" / nome)
    shutil.copytree(RAIZ / "registry", destino / "registry", ignore=ignorar)
    (destino / "specs").mkdir(parents=True, exist_ok=True)
    shutil.copy(RAIZ / "specs" / "INDICE.md", destino / "specs" / "INDICE.md")
    # **O `src/` de cada servico, e nunca a raiz do servico.** Os
    # `services/<nome>/node_modules` levam as ligacoes de *workspace* do pnpm, e
    # o `copytree` **segue-as**: no Linux isso da uma recursao por
    # `@kamba/core-ts` -> `@kamba/meta-sim` -> `@kamba/core-ts` ate o caminho
    # nao caber, e o `shutil.Error` tem um nome de ficheiro de quatro mil
    # caracteres. Medido no gate 8 (`db/tests/test_mutacoes.py` exercita esta
    # funcao). No Windows o mesmo caminho dava `WinError 1920`, por nao
    # conseguir seguir as ligacoes — o mesmo defeito a falhar de duas maneiras.
    # KAM-278: e o `pay`, cujas rotas a enumeracao varre (a sonda e o callback).
    for servico in ("agr", "com", "gwy", "worker-canal", "onboarding-web", "pay"):
        shutil.copytree(
            RAIZ / "services" / servico / "src",
            destino / "services" / servico / "src",
            ignore=ignorar,
            dirs_exist_ok=True,
        )
        # **E o `package.json` de cada um.** E ele que declara
        # `"type": "module"`, e o `node` resolve o tipo de um `.ts` subindo a
        # arvore ate encontrar um: sem ele, `services/com/src/produtos/…` era
        # tratado como CommonJS e o `import` rebentava com `Cannot use import
        # statement outside a module` — que os `catch` do condutor transformam
        # em `executado: false`. E o candidato que a revisao adversarial
        # apontou para o `executado: false` da copia (achado 21).
        #
        # **O `agr` nao tem `package.json`, e e por isso que isto pergunta pela
        # origem.** Ele e o servico em Python; a primeira versao desta linha
        # copiava os cinco sem perguntar e rebentou **no CI** com
        # `FileNotFoundError: services/agr/package.json`, dentro do
        # `_copiar_para_o_isolamento`. Localmente nao aparecia: o
        # `--aplicaveis` so confere texto e nunca constroi a copia, e e o
        # `make ci-8` que a constroi. Medido a 2026-11-05.
        origem = RAIZ / "services" / servico / "package.json"
        alvo = destino / "services" / servico / "package.json"
        if origem.exists() and not alvo.exists():
            shutil.copy(origem, alvo)
    for pacote in ("contracts", "core-ts"):
        shutil.copytree(
            RAIZ / "packages" / pacote / "src",
            destino / "packages" / pacote / "src",
            ignore=ignorar,
        )
    shutil.copytree(
        RAIZ / "libs" / "py-core" / "src",
        destino / "libs" / "py-core" / "src",
        ignore=ignorar,
    )
    # **Todo o `db/*.py`, e nao so este ficheiro.** O corpus do *lint* passou a
    # ser `db/*.py` inteiro (achado 5 da revisao adversarial), e com ele vem a
    # excepcao declarada de `db/auditoria.py#main` e o ensaio que exige o
    # `db/auditoria.py` e o `db/ligacao.py` dentro do corpus. Com um ficheiro so
    # na copia, a excepcao parecia **morta** e a linha de base ficava vermelha.
    #
    # Medido no *gate* 8 a 2026-11-05, pelo
    # `test_cada_suite_de_tools_corre_verde_so_com_o_que_a_receita_copia` — o
    # portao desenhado para esta classe de atraso, «a receita esta atras do que
    # a suite abre». Nao se ve nesta maquina: o `--aplicaveis` so confere texto
    # e nunca constroi a copia.
    #
    # Nao e `copytree` de `db/`: as suites de `db/tests_*` nao entram aqui, e o
    # `glob` de topo e exactamente o que o corpus nomeia.
    (destino / "db").mkdir(parents=True, exist_ok=True)
    for ficheiro in sorted(RAIZ.glob("db/*.py")):
        shutil.copy(ficheiro, destino / "db" / ficheiro.name)
    # E as revisoes, pelo segundo *glob* do corpus (`db/migrations/versions/*.py`).
    (destino / "db" / "migrations" / "versions").mkdir(parents=True, exist_ok=True)
    for ficheiro in sorted(RAIZ.glob("db/migrations/versions/*.py")):
        shutil.copy(
            ficheiro, destino / "db" / "migrations" / "versions" / ficheiro.name
        )


def _copiar_para_as_contagens(destino: Path, ignorar) -> None:
    """O que as mutacoes do `lint_contagens` precisam, e so isso (KAM-158).

    A bateria `test_scan.py` constroi as suas proprias arvores de prova em
    `TemporaryDirectory`, pelo que nao precisa do conjunto documental: leva o
    pacote e o `tools/kamba_yaml.py`, que o `cli` importa ao ser carregado.
    """
    shutil.copytree(
        RAIZ / "tools" / "lint_contagens", destino / "tools" / "lint_contagens",
        ignore=ignorar,
    )
    shutil.copy(RAIZ / "tools" / "kamba_yaml.py", destino / "tools" / "kamba_yaml.py")


def _copiar_para_o_tool_schema(destino: Path, ignorar) -> None:
    """O que as mutacoes do *lint* dos esquemas de tool precisam (KAM-028).

    Duas arvores, e as duas contam:

    * `tools/lint_arch` — o *lint* que se muta e a bateria que o mede;
    * `services/agr` — **a fonte que ele varre**. Sem ela, o
      `test_o_repositorio_esta_conforme` corria sobre uma arvore sem servicos,
      devolvia `[]` por nao haver nada para ver, e a mutacao que inverte o lado
      do `_dentro_da_tls` sobrevivia: e com a arvore que ela se mata, porque a
      `tls/auditoria.py` **tem** um `INSERT INTO platform.tool_audit` legitimo
      que a versao invertida acusa.

    E tambem o que o `test_a_lista_e_a_mesma_que_o_agr_aplica_em_execucao` le
    (`registo/validar.py`), que e o que impede as duas copias dos quatro
    parametros proibidos de divergirem.
    """
    shutil.copytree(
        RAIZ / "tools" / "lint_arch", destino / "tools" / "lint_arch", ignore=ignorar
    )
    # O `lint_arch/__init__.py` importa o `cli`, que importa o `blocklist`, que
    # importa o `kamba_yaml`. Sem ele a **importacao do pacote** falha e a linha
    # de base fica vermelha antes de correr teste nenhum.
    shutil.copy(RAIZ / "tools" / "kamba_yaml.py", destino / "tools" / "kamba_yaml.py")
    shutil.copytree(
        RAIZ / "services" / "agr", destino / "services" / "agr", ignore=ignorar
    )


def _copiar_para_os_aliases(destino: Path, ignorar) -> None:
    """O que as mutacoes do gerador de configuracao do proxy precisam (KAM-030).

    Tres coisas, e as tres contam:

    * `tools/llm_config` — o gerador que se muta e a bateria que o mede;
    * `tools/kamba_yaml.py` — o leitor por onde ele le o `aliases.yaml`;
    * **`llm/`** — a fonte. A bateria copia o `llm/aliases.yaml` e o
      `llm/precos.yaml` do repositorio para uma arvore temporaria e gera a
      configuracao a partir deles; sem a pasta, o `setUp` falha a copiar e a
      linha de base fica vermelha antes de correr teste nenhum.

    O `libs/py-core` entra porque o `nome_da_chave` deriva o nome da variavel
    por `kamba_core.secrets.env.nome_da_variavel` — sem ele o gerador cai no
    caminho de reserva e as duas mutacoes do nome da chave nunca se mediriam
    contra a regra a serio.
    """
    shutil.copytree(
        RAIZ / "tools" / "llm_config", destino / "tools" / "llm_config", ignore=ignorar
    )
    shutil.copy(RAIZ / "tools" / "kamba_yaml.py", destino / "tools" / "kamba_yaml.py")
    shutil.copytree(RAIZ / "llm", destino / "llm", ignore=ignorar)
    shutil.copytree(
        RAIZ / "libs" / "py-core", destino / "libs" / "py-core", ignore=ignorar
    )
    # **E o `services/agr/src`**, que faltava: o `cli.py` le o custo pelo
    # `kamba_agr.llm.precos` — a mesma implementacao que o AGR usa, de proposito
    # — e po-e ele mesmo no `sys.path`, a partir da raiz que recebe. Sem a pasta
    # na copia, tres baterias do `llm_config` davam «nao se conseguiu ler o
    # calculo de precos» e a linha de base ficava vermelha. Nesta maquina
    # passavam pelo `kamba.pth` do `.venv`, que aponta o `services/agr/src`
    # **real**.
    shutil.copytree(
        RAIZ / "services" / "agr" / "src",
        destino / "services" / "agr" / "src",
        ignore=ignorar,
    )
    # E o `pyproject.toml` do AGR: o `kamba_agr/meta.py` le a versao de
    # `parents[2]/pyproject.toml` quando a metadata instalada nao existe, e numa
    # copia nao existe.
    shutil.copy(
        RAIZ / "services" / "agr" / "pyproject.toml",
        destino / "services" / "agr" / "pyproject.toml",
    )


def _copiar_para_o_pip_na_build(destino: Path, ignorar) -> None:
    """O que as mutacoes do leitor de `RUN pip install` precisam (KAM-030).

    O `lint_arch`, o `kamba_yaml` (que o `blocklist` importa) e o
    **`tools/blocklist.yaml`**: a bateria aplica a lista de bloqueio real a
    Dockerfiles de ensaio que ela escreve num temporario, pelo que e a lista que
    decide se o achado aparece. Sem ela o `load_entries` falha e a linha de base
    fica vermelha.
    """
    shutil.copytree(
        RAIZ / "tools" / "lint_arch", destino / "tools" / "lint_arch", ignore=ignorar
    )
    shutil.copy(RAIZ / "tools" / "kamba_yaml.py", destino / "tools" / "kamba_yaml.py")
    shutil.copy(
        RAIZ / "tools" / "blocklist.yaml", destino / "tools" / "blocklist.yaml"
    )


def _copiar_para_o_cosign(destino: Path, ignorar) -> None:
    """O que as mutacoes do verificador de assinaturas precisam (KAM-030).

    O `supply_chain`, o `kamba_yaml`, e **o `ci/supply-chain/` inteiro**: o
    `TestOInventarioRealDoRepositorio` le o inventario de imagens de verdade e
    confere que a entrada do LiteLLM verifica **por chave** e que o ficheiro da
    chave existe. Sem o `ci/`, aquelas duas baterias ficavam a medir «nao ha
    inventario» em vez do que dizem medir.

    **E o `lint_arch`, o `sbom` e o `ci_waivers`**, que a primeira versao desta
    receita nao levava: o `supply_chain/licencas.py` importa os dois primeiros
    no topo do modulo, e o `sbom/cli.py` importa o terceiro, pelo que sem eles
    nem `import supply_chain` corre. A primeira versao parecia funcionar porque
    o `.venv` desta maquina tinha um `kamba.pth` — feito a mao, que nenhum
    ficheiro do projecto cria — a por o `tools/` **real** no `sys.path`: a copia
    ficava a importar os pacotes que lhe faltavam da arvore verdadeira, e a
    linha de base nunca podia ficar vermelha por falta de copia. No *runner*,
    que nao tem esse ficheiro, a suite `cosign` morria em `ModuleNotFoundError`.
    O `TestAsCopiasDeToolsImportamSozinhas` de `db/tests/test_mutacoes.py` passa
    a medir isto sem o `.pth` pelo meio.
    """
    for pacote in ("supply_chain", "lint_arch", "sbom"):
        shutil.copytree(
            RAIZ / "tools" / pacote, destino / "tools" / pacote, ignore=ignorar
        )
    for modulo in ("kamba_yaml.py", "ci_waivers.py"):
        shutil.copy(RAIZ / "tools" / modulo, destino / "tools" / modulo)
    shutil.copytree(
        RAIZ / "ci" / "supply-chain", destino / "ci" / "supply-chain", ignore=ignorar
    )


#: Que copia cada suite de `tools/` leva. Uma suite nova sem entrada aqui falha
#: a dizer que falta — em vez de correr sobre a copia de outra.
COPIA_DE_TOOLS = {
    GATE9: _copiar_para_o_gate_9,
    GATE9_CI: _copiar_para_o_gate_9,
    CONTAGENS: _copiar_para_as_contagens,
    CONTRATOS: _copiar_para_os_contratos,
    TOOL_SCHEMA: _copiar_para_o_tool_schema,
    LLM_CONFIG: _copiar_para_os_aliases,
    PIP_NA_BUILD: _copiar_para_o_pip_na_build,
    COSIGN: _copiar_para_o_cosign,
    ISOLAMENTO_UNIT: _copiar_para_o_isolamento,
}


def _gate_de_tools(copia: Path, pacote: str, padrao: str) -> tuple[int, str]:
    """A bateria `tools/<pacote>/tests/<padrao>` na copia (KAM-131).

    Sem Docker e sem PostgreSQL: o gate 9 nao tem base de dados. O `-t tools` e
    o mesmo que o `make test-py` usa, para que os nomes dos modulos sejam os que
    as baterias esperam.
    """
    r = subprocess.run(
        [
            PY, "-m", "unittest", "discover",
            "-s", f"tools/{pacote}/tests", "-t", "tools", "-p", padrao,
        ],
        cwd=copia,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return r.returncode, r.stdout + r.stderr


#: Os modulos de `services/agr/tests` que a suite `agr_unit` corre.
#:
#: **Tres, e nao a bateria inteira**, pela mesma razao que as suites de `tools/`
#: correm um ficheiro: as outras baterias do AGR afirmam coisas sobre o
#: **repositorio** que a copia nao e — o `test_api_interna.py` le
#: `ops/secrets-inventory.yaml` e o `test_estado.py` le
#: `docs/tecnica/02_Agent_Runtime_Verticais.md`. Medido: com a bateria inteira a
#: linha de base ficava vermelha nesses dois, e **nenhuma** mutacao se podia
#: provar. O corredor recusou-se a continuar, que e o que ele existe para fazer.
#:
#: **O `test_tls` entrou com o KAM-028, e sem ele as dezessete mutacoes `tls:`
#: dessa suite sobreviviam todas** — nao por falta de teste, mas porque o
#: corredor nao corria o ficheiro que as mata. E a mesma classe de defeito que
#: a nota do KAM-025 descreve para o `_copiar`: quem acrescenta uma bateria que
#: uma mutacao precisa tem de a acrescentar aqui.
#: Os modulos de `services/agr/tests` que a suite `agr_unit` corre.
#:
#: **Esta lista literal custou dez sobreviventes ao KAM-030**, e vale a pena
#: dizer como: as dez mutacoes de unidade dele correram, a suite passou, e o
#: corredor deu-as por **nao apanhadas** — porque os quatro modulos que as
#: matam nao estavam aqui e nunca correram. A suite nao falhou; nao mediu.
#:
#: E a mesma classe de defeito que o `metricas.py` do KAM-027 ja nomeou («uma
#: lista literal transforma uma invariante num numero»), e nao se derivou agora
#: por uma razao: nem todo o modulo de `services/agr/tests` corre sem base de
#: dados, e derivar punha a linha de base vermelha num sitio que nada tem a ver
#: com a mutacao. **Quem acrescentar baterias de unidade ao AGR acrescenta-as
#: aqui**, e o sinal de que se esqueceu e uma mutacao sua a sobreviver com a
#: suite verde.
MODULOS_DO_AGR_UNIT = (
    "test_registo",
    "test_egresso",
    "test_tls",
    # KAM-030.
    "test_llm_precos",
    "test_llm_aliases",
    "test_llm_cliente",
    "test_llm_chaves",
    # KAM-250: o leitor das chaves do AGR. Sem esta linha as quatro mutacoes do
    # criterio 4 sobreviviam com a suite verde, que e a licao desta lista.
    "test_llm_cofre_das_chaves",
    # KAM-032. **Sem esta linha as mutacoes `cit:` sobreviviam todas**, com a
    # suite verde: e a lista literal de que fala a nota acima, e o KAM-030
    # pagou-a com dez sobreviventes.
    "test_validador",
    # KAM-031, pela mesma razao. Quem acrescentar uma bateria de unidade ao AGR
    # acrescenta-a **aqui**, e nao ha maquina que o lembre: a nota acima e o
    # aviso, e as dezenove mutacoes `grafo:` sao o que ele protege.
    "test_vendedor",
    # KAM-283, pela mesma razao: sem esta linha as mutacoes `carrinho:` sobrevivem.
    "test_carrinho_entre_turnos",
    # KAM-460 e KAM-461, pela mesma razao.
    "test_cancelar_com_encomenda",
    "test_tirar_ou_manter",
    # KAM-400, pela mesma razao.
    "test_meio_de_pagamento",
    # KAM-401, pela mesma razao: a confirmacao do dono vive nela.
    "test_pagamento_manual",
    # KAM-433, pela mesma razao.
    "test_segunda_pessoa",
    # KAM-034, e sao **tres**. A do *handoff* e a da politica AST sao obvias; a
    # terceira nao, e e a licao desta lista outra vez: o `test_api_interna` era
    # do KAM-025 e **nunca** esteve aqui, pelo que nenhuma mutacao ao
    # `api_interna.py` podia ser apanhada. A mutacao
    # `handoff: a tranca passa a tomar-se antes de o thread ser validado`
    # **sobreviveu** por isso, com o ensaio dela a passar no `discover` — a
    # suite verde e o corredor a nunca correr o ficheiro que a mata. Quem
    # acrescentar uma bateria de unidade ao AGR acrescenta-a aqui.
    #
    # A da politica AST tambem nao e opcional: duas das mutacoes `handoff:`
    # quebram o `handoff_wait` e **so** ela as apanha, pelo que sem a linha o
    # teste AST do criterio 2 ficava a correr sem nunca provar que morde.
    "test_handoff",
    "test_handoff_ast",
    # KAM-429: so ela apanha «com a tranca tomada abre-se outra ligacao».
    "test_checkpointer",
    "test_api_interna",
    # KAM-038, pela mesma razao de sempre. **Sem esta linha as trinta e seis
    # mutacoes `eventos_agr:` sobreviviam todas**, com a suite verde: o
    # corredor nunca corria o ficheiro que as mata. E a nota do topo desta lista
    # outra vez, e e a terceira vez que ela se paga — o KAM-030 com dez
    # sobreviventes, o KAM-034 com uma, e agora. A bateria le os
    # `registry/*.yaml` e o `packages/core-ts/src/eventos/envelope.ts`, e os
    # dois ja vao na copia.
    "test_eventos",
    # KAM-114, pela mesma razao de sempre. **Sem esta linha as dezessete
    # mutacoes `concierge:` da `agr_unit` sobreviviam todas**, com a suite
    # verde: o corredor nunca corria o ficheiro que as mata. E a quarta vez que
    # esta nota se paga — o KAM-030 com dez sobreviventes, o KAM-034 com uma, o
    # KAM-038 com trinta e seis, e agora.
    #
    # A bateria le a revisao `0024` (confronta os dominios do codigo com os do
    # `CHECK`) e o `nos.py`, e os dois ja vao na copia.
    "test_concierge",
    # KAM-033, pela mesma razao de sempre. **Sem esta linha as vinte e seis mutacoes
    # `guardas:` sobreviviam todas**, com a suite verde. A bateria importa o
    # `test_vendedor` (os *fakes*) e o `test_llm_cliente` (o transporte), que ja
    # correm aqui. O `test_estado` **nao** entra, e mediu-se porque: le o
    # `docs/tecnica/02`, que a copia nao leva, e a linha de base saia vermelha.
    "test_guardas",
    # KAM-186, pela mesma razao de sempre: **sem esta linha as dezanove mutacoes
    # `grafos:` sobreviviam todas**, e as oito do `__main__` sao o defeito do
    # ticket — uma porta ligada ao sitio errado com todas as funcoes certas.
    # As seis ultimas entraram depois da revisao adversarial, que as encontrou
    # vivas contra a primeira versao desta bateria.
    "test_grafos",
    # KAM-284, pela mesma razao de sempre: sem esta linha as mutacoes da
    # referencia e do aviso de paga sobreviviam com a suite verde.
    "test_referencia_ao_cliente",
    "test_ultima_falha",
    # KAM-143, pela mesma razao de sempre: sem estas linhas, mais de
    # vinte mutacoes (`orc:`, `saida:`, `pm:`, `KAM-364:`, a tranca perdida do
    # checkpointer e a quantidade da KAM-426) sobreviviam.
    "test_orcamento",
    "test_pela_resposta",
    "test_saida",
    "test_classificadores_do_vendedor",
    "test_checkpointer",
    "test_quantidade",
    # KAM-409, pela mesma razao de sempre: sem estas duas linhas, as mutacoes `KAM-409:` e as
    # `KAM-458:` das escolhas sobreviviam todas.
    "test_escolhas",
    "test_consulta_da_encomenda",
    "test_regras_sem_modelo",  # KAM-563
    "test_assuntos_do_pedido",  # KAM-583
    "test_estado_da_conversa",  # KAM-587
    # KAM-509: idem, para as mutacoes da nota ao colega.
    "test_nota_do_colega",
    # KAM-393: idem, para as mutacoes `carrinho guardado:` do AGR.
    "test_carrinho_guardado",
    # KAM-395: idem, para as mutacoes `morada:` do AGR.
    "test_entrega_ao_domicilio",
    # KAM-398: idem, para as mutacoes `revisao:` e `refazer:`.
    "test_revisao_da_encomenda",
    # KAM-416: idem, para as mutacoes `estado da venda:` do AGR.
    "test_estado_da_venda",
    # KAM-388: idem, para as mutacoes `ficha:` do AGR.
    "test_ficha_do_produto",
    # KAM-383: idem, para as mutacoes `menu:`.
    "test_menu_de_entrada",
    # KAM-387: idem, para as mutacoes `ajuda:` do AGR.
    "test_ajuda_na_pesquisa",
    # KAM-474: idem, para a mutacao `dias marcados:` do AGR.
    "test_ponto_de_levantamento",
    # KAM-399: idem, para as mutacoes `cancelar a encomenda:` do AGR.
    "test_cancelar_a_encomenda",
    # KAM-411.
    "test_correccao_da_encomenda",
    # KAM-408, pela mesma razao.
    "test_entrega_da_encomenda",
    "test_avisos_do_cancelamento",
    # KAM-406: idem, para as mutacoes `preparacao:` do AGR.
    "test_preparacao_da_encomenda",
    # KAM-410: idem, para as mutacoes `pagamento no painel:` do AGR.
    "test_pagamento_no_painel",
    # KAM-475: idem, para as mutacoes `avisos guardados:` do AGR.
    "test_avisos_ao_dono",
    "test_avisos_guardados",
    "test_fora_da_janela",
    # KAM-441: idem, para o que o dono le sobre o numero.
    "test_canal_ao_dono",
    # KAM-403: a recusa, a parte e o aviso ao cliente.
    "test_pagamentos_incompletos",
    # KAM-407: idem, para as mutacoes `comprovativo:` do AGR.
    "test_comprovativo_da_venda",
    # KAM-402.
    "test_comprovativo_do_cliente",
    # KAM-412: idem, para as mutacoes `procura do dia:` do AGR.
    "test_procura_do_dia",
    # KAM-394: idem, para as mutacoes `dados do cliente:` do AGR. A noite de 2026-12-25 deu quatro vivas.
    "test_dados_do_cliente",
    "test_minimizacao",
    # KAM-481: idem, para as cinco do turno sem texto.
    "test_mensagem_sem_texto",
    # KAM-492: idem, para as mutacoes `espera pela resposta:` do AGR.
    "test_espera_pela_resposta",
    # KAM-440: idem, para as mutacoes `encomenda incerta:` do AGR.
    "test_encomenda_incerta",
    # KAM-389: idem, para as mutacoes `variantes:` do AGR.
    "test_variantes_na_conversa",
    # KAM-413: idem, para as mutacoes `sugestoes:` do AGR.
    "test_sugestoes",
    # KAM-526: idem, para as mutacoes `botao do painel:` do AGR.
    "test_botao_do_painel",
    # KAM-415: idem, para as mutacoes `descricao:` do AGR.
    "test_pesquisa_por_descricao",
    # KAM-432: idem, para as mutacoes `aprovacao:` do AGR.
    "test_aprovacao_da_loja",
)

#: As baterias de `services/agr/tests` que a `agr_unit` **nao** corre. Uma nova entra numa das duas listas:
#: o `test_toda_a_bateria_do_agr_esta_numa_das_listas` recusa a que ninguem decidiu. A lista de cima era a
#: unica, e uma bateria esquecida so se via de noite, com as mutacoes dela vivas (KAM-143, dez vezes).
FORA_DO_AGR_UNIT = (
    # KAM-587: quinze segundos por mutacao, e o `test_estado_da_conversa` apanha as dela.
    "test_conversas_geradas",
    # KAM-531: abre processos verdadeiros e fecha-os ao nucleo, e nenhuma mutacao da lista os toca.
    "test_conversor",
    "test_admissao",
    "test_arranque",
    "test_arranque_validacao",
    "test_carrinho_de_varias_linhas",
    "test_catalogo_dono",
    "test_com",
    "test_contexto",
    "test_degradacao",
    "test_descodificador",
    "test_dono",
    "test_embeddings_arquitectura",
    "test_entrada_da_foto",
    "test_esqueleto",
    "test_estado",
    "test_filtros_da_pesquisa",
    "test_fluxo_da_conversa",
    "test_foto_do_dono",
    "test_foto_do_painel",
    "test_foto_sem_tomada",
    "test_fotos_nao_coalescem",
    "test_golden",
    "test_golden_dono",
    "test_handoff_cofre_do_atendimento",
    "test_healthz",
    "test_idx",
    "test_idx_embeddings",
    "test_imagem",
    "test_imagem_do_produto",
    "test_invariantes_do_cliente",
    "test_isolamento",
    "test_jornada_do_vendedor",
    "test_ligacao",
    "test_llm_destinos",
    "test_llm_screening",
    "test_mensagens",
    "test_metricas",
    "test_modulos_desligados",
    "test_nome_na_saida",
    "test_nome_pelo_chat",
    "test_orcamento_grafos",
    "test_queda_do_carrinho",
    "test_redteam",
    "test_registo_com_categoria",
    "test_regra_de_dois",
    "test_retencao_diaria",
    "test_screening_pelo_com",
    "test_servicos",
    "test_social_aprovacao",
    "test_social_arte",
    "test_social_dono",
    "test_social_painel",
    "test_submit_quote_screening",
    "test_subscricoes_0052",
    "test_tectos_por_tool",
    "test_tomada_largada",
    "test_turno",
    "test_vagas_do_pool",
    "test_visao_do_catalogo",
    "test_volta_depois_da_retencao",
)


def _gate_do_agr(copia: Path) -> tuple[int, str]:
    """As baterias de unidade do `AgentRegistry` e do egresso, sem Docker.

    Correm sem base de dados — ao contrario da `tests_agr`, que e a suite de
    PostgreSQL do mesmo servico. Nada do que as mutacoes `registo:` alteram toca
    a base, e levantar um contentor por mutacao nao mediria nada a mais.

    O `PYTHONPATH` tem de ser explicito, com o `os.pathsep` da plataforma: o
    `make test-py` herda-o do `Makefile` (que o exporta) e este corredor nao
    corre por `make`. Leva tambem `services/agr/tests`, para que os modulos se
    importem pelo nome como o `-t` do `discover` faria.
    """
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(
            str(copia / caminho)
            for caminho in (
                "tools", "libs/py-core/src", "services/agr/src", "services/agr/tests",
            )
        ),
    )
    r = subprocess.run(
        [PY, "-m", "unittest", "-f", *MODULOS_DO_AGR_UNIT],  # como no `KAMBA_PARAR_NA_PRIMEIRA`
        cwd=copia,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    return r.returncode, r.stdout + r.stderr


#: KAM-163: as baterias de unidade de `libs/py-core`. **Uma lista literal, e nao
#: um `discover`**: as outras baterias de `libs/py-core/tests` nao se corriam
#: aqui antes deste ticket, e correr todas de uma vez punha nesta prova
#: afirmacoes que nao sao da mutacao que se esta a medir. Quem acrescentar uma
#: bateria que uma mutacao precise de ver acrescenta-a **aqui** — e a licao que
#: o `MODULOS_DO_AGR_UNIT` acima pagou quatro vezes.
MODULOS_DO_PYCORE_UNIT = (
    "test_tenant_guard",
    # KAM-250: o gravador do projecto das chaves virtuais.
    "test_secrets_escrita",
    # KAM-456: o codigo da ultima falha, e a entrada que o IDX abre com ele.
    "test_eventos_falha",
    "test_idx_entrega",
    # KAM-415: a lista de usos.
    "test_usos",
)


def _gate_do_pycore(copia: Path) -> tuple[int, str]:
    """A bateria da guarda de tenant, sem base de dados.

    A chave do registo e estado de modulo e nenhuma ligacao e aberta para a
    medir: levantar um contentor por mutacao nao mediria nada a mais. O
    `PYTHONPATH` tem de ser explicito, pela razao escrita no `_gate_do_agr`, e
    leva `libs/py-core/tests` para os modulos se importarem pelo nome.
    """
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(
            str(copia / caminho)
            for caminho in ("libs/py-core/src", "libs/py-core/tests")
        ),
    )
    r = subprocess.run(
        [PY, "-m", "unittest", *MODULOS_DO_PYCORE_UNIT],
        cwd=copia,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    return r.returncode, r.stdout + r.stderr


#: O modulo da `tests_entrada` que apanha cada familia de mutacoes, pelo nome antes dos dois pontos. Ele
#: corre primeiro, e o resto da suite a seguir se ele passar. Uma falha fora dele nao conta: essa ordem
#: nao tem linha de base, e repete-se pela do alfabeto (`_gate_com_o_provavel`). Sem isto cada mutacao
#: esperava pelos modulos que vem antes no alfabeto, e na noite de 2026-12-29 levavam sete minutos em media.
#: Uma familia que falte aqui, ou que mude de modulo, demora mais e e apanhada na mesma. Lido nessa noite
#: (execucao 52491078366).
MODULO_A_FRENTE = {
    "aprovacao": "test_aprovacao",
    "cancelar a encomenda": "test_cancelamento",
    "avisos guardados": "test_cancelamento",
    "carrinho guardado": "test_carrinho_guardado",
    "stock por ponto": "test_circuito_da_paga",
    "dados do cliente": "test_dados_do_cliente",
    "devolucoes": "test_devolucoes",
    "ordem das trancas": "test_encomendas_em_simultaneo",
    "encomendas em simultaneo": "test_encomendas_em_simultaneo",
    "saida para entrega": "test_entrega",
    "ficha": "test_ficha_do_produto",
    "ficha por corrigir": "test_ficha_do_produto",
    "gestao": "test_gestao_das_vendas",
    "produto": "test_importacao",
    "indicadores": "test_indicadores",
    "meio de pagamento": "test_meios_de_pagamento",
    "encomenda repetida": "test_repetir_encomenda",
    "morada": "test_morada_de_entrega",
    "zonas de entrega": "test_morada_de_entrega",
    "KAM-510": "test_painel_do_dia",
    "painel do dia": "test_painel_do_dia",
    "pontos de levantamento": "test_pontos_de_levantamento",
    "dias marcados": "test_pontos_de_levantamento",
    "prazo da reserva": "test_prazo_da_reserva",
    "preparacao": "test_preparacao",
    "pagamento depois do cancelamento": "test_preparacao",
    "segunda pessoa": "test_segunda_pessoa",
    "pagamentos": "test_verificacao_dos_pagamentos",
}
#: O codigo do `correr_suite.py` quando so correu o modulo pedido, e verde.
SO_UM_MODULO = 3


def modulo_a_frente(nome: str, suite: str) -> str:
    """O modulo que corre primeiro para esta mutacao, ou nada."""
    return MODULO_A_FRENTE.get(nome.partition(":")[0], "") if suite == "tests_entrada" else ""


def _gate(copia: Path, suite: str, a_frente: str = "", so_ele: bool = False) -> tuple[int, str]:
    if suite == AGR_UNIT:
        return _gate_do_agr(copia)
    if suite == PYCORE_UNIT:
        return _gate_do_pycore(copia)
    if suite in SUITES_DE_TOOLS:
        return _gate_de_tools(copia, *SUITES_DE_TOOLS[suite])
    # KAM-312: o `PYTHONPATH` que o `Makefile` exporta ao *gate* 8, mas da copia.
    # Sem ele a linha de base da `tests_agr` cai no *runner* (`No module named
    # 'kamba_core'`, `'kamba_yaml'`): o `test_agent_messages` e o
    # `test_screening_pelo_gate` importam antes do `tests_agr.base` mexer no
    # `sys.path`. Localmente o `kamba_local.pth` do `.venv` escondia-o.
    pythonpath = os.pathsep.join(
        str(copia / caminho) for caminho in ("tools", "libs/py-core/src", "services/agr/src")
    )
    r = subprocess.run(
        [PY, str(copia / "db" / "gate_bd.py"), "--suite", suite],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(
            os.environ,
            KAMBA_RAIZ_NODE_MODULES=str(RAIZ),
            PYTHONPATH=pythonpath,
            # Uma falha chega para a mutacao ser apanhada; a que sobrevive corre a suite toda na mesma.
            KAMBA_PARAR_NA_PRIMEIRA="1",
            KAMBA_MODULO_A_FRENTE=a_frente,
            KAMBA_SO_O_DA_FRENTE="1" if so_ele else "",
        ),
    )
    return r.returncode, r.stdout + r.stderr


#: Linhas da saida que dizem **porque** a suite falhou. O resto — o arranque do
#: PostgreSQL, que o `gate_bd.py` tambem captura — e ruido, e as doze ultimas
#: linhas da saida eram quase sempre so isso: a revisao do KAM-143 viu uma
#: linha de base vermelha cujo `ModuleNotFoundError` nao aparecia em parte
#: nenhuma do diagnostico. De noite, isto e tudo o que fica no artefacto.
_PORQUE = ("FAIL:", "ERROR:", "Traceback", "File \"", "gate de BD:", "FATAL:", "- ")
#: O `- ` sao os achados que um `self.fail` enumera por baixo do `AssertionError`
#: (o `exigir` do `test_casos_cruzados.py`, por exemplo). Sem eles a noite do
#: KAM-312 dizia «21 achado(s) de isolamento» e nenhum deles.
#: A ultima linha de um *traceback* nao tem prefixo fixo: e o nome da excepcao.
_EXCEPCAO = re.compile(r"^[A-Za-z_][\w.]*(Error|Exception|Exit|Interrupt|Warning)\b")


def _porque_falhou(saida: str, maximo: int = 20) -> str:
    linhas = [
        l for l in saida.splitlines()
        if l.strip().startswith(_PORQUE) or _EXCEPCAO.match(l.strip())
    ]
    if not linhas:
        # Sem nenhuma linha reconhecivel, as ultimas sao melhor do que nada —
        # e dizer que nao se reconheceu e melhor do que as dar por explicacao.
        return "(nenhuma linha de falha reconhecida; as ultimas da saida)\n" + "\n".join(
            saida.strip().splitlines()[-maximo:]
        )
    return "\n".join(linhas[:maximo])


def _gate_com_o_provavel(copia: Path, suite: str, a_frente: str) -> tuple[int, str]:
    """O gate com o modulo provavel a frente, e so uma falha **dele** vale nessa ordem.

    O que ele deixa na base podia fazer cair um modulo que no alfabeto corre antes, e uma mutacao que
    sobrevive saia «apanhada». Caindo outro, decide a ordem do alfabeto, que tem linha de base.
    """
    codigo, saida = _gate(copia, suite, a_frente)
    falhas = [l for l in saida.splitlines() if l.startswith(("FAIL:", "ERROR:"))]
    if not a_frente or codigo == 0 or any(f"{suite}.{a_frente}." in l for l in falhas):
        return codigo, saida
    return _gate(copia, suite)


def linha_de_base(suite: str, a_frente: str = "") -> None:
    """A copia **sem mutacao** tem de correr verde. Sem isto, a prova nao prova nada.

    Com `a_frente`, so esse modulo, sozinho: e assim que ele corre quando vai a frente dos outros.

    A primeira versao deste ficheiro nao o verificava, e a prova do KAM-004 deu
    dez mutacoes apanhadas em dez — todas com exactamente quatro falhas. A copia
    nao levava `tools/` nem `ci/`, a suite de isolamento nem sequer importava, e
    **qualquer coisa** contava como «apanhada»: a prova por mutacao estava a
    passar pela razao errada, que e o defeito que ela existe para apanhar.
    """
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp)
        _copiar(copia, suite)
        codigo, saida = _gate(copia, suite, a_frente, so_ele=bool(a_frente))
    onde = f"{suite}`, modulo `{a_frente}" if a_frente else suite
    if codigo != (SO_UM_MODULO if a_frente else 0):
        print(
            f"A copia sem mutacao NAO corre verde na suite `{onde}`. Uma mutacao "
            # Tecto maior que o de omissao: sai uma vez por fatia, e e tudo o que
            # fica no artefacto da noite (KAM-312).
            f"«apanhada» sobre isto nao significa nada.\n{_porque_falhou(saida, maximo=120)}",
            file=sys.stderr,
        )
        sys.exit(2)
    print(f"linha de base verde: `{onde}` sem mutacao", flush=True)


#: Sinais de que a suite falhou por **carga da maquina**, e nao por a mutacao
#: ter sido apanhada. Com mutacoes em paralelo cada uma levanta o seu
#: PostgreSQL, e uma maquina a esgotar ligacoes ou a esperar por um trinco
#: produz `ERROR:` nos testes — que contaria como «apanhada» e dava a prova por
#: feita sem nenhum teste ter mordido. O sinal mais forte do que a contagem:
#: perante um destes, a prova dessa mutacao nao vale.
SINAIS_DE_CARGA = (
    "sorry, too many clients already",
    "canceling statement due to lock timeout",
    "canceling statement due to statement timeout",
    "canceling statement due to user request",
    "deadlock detected",
    "could not obtain lock",
    "server closed the connection unexpectedly",
    "connection refused",
    "the database system is",
)


def classificar(codigo: int, saida: str) -> tuple[str, str]:
    """O que a saida do gate diz sobre esta mutacao. Funcao pura, testavel."""
    falhas = [l for l in saida.splitlines() if l.startswith(("FAIL:", "ERROR:"))]
    if codigo == 0:
        return "SOBREVIVEU", ""
    # Um erro de carregamento (`_FailedTest`) e a suite a nao importar, nao
    # um teste a apanhar a mutacao: conta como prova invalida, nao como apanhada.
    if any("_FailedTest" in l for l in falhas):
        return "PROVA INVALIDA", "a suite nao carregou: " + falhas[0][:90]
    minusculas = saida.lower()
    for sinal in SINAIS_DE_CARGA:
        if sinal in minusculas:
            return (
                "PROVA INVALIDA",
                f"a base cedeu a carga ({sinal}): baixe KAMBA_MUTACOES_PARALELO",
            )
    if not falhas:
        return "PROVA INVALIDA", saida.strip().splitlines()[-1][:110]
    return f"apanhada ({len(falhas)})", falhas[0][:110]


def _onde_cedeu(saida: str) -> str:
    """O nome do teste e as linhas a volta do sinal: sem isto a noite diz que a
    base cedeu e nao diz onde, e o registo da suite perde-se com a copia."""
    linhas = saida.splitlines()
    for i, linha in enumerate(linhas):
        if any(sinal in linha.lower() for sinal in SINAIS_DE_CARGA):
            testes = [l for l in linhas[: i + 1] if l.startswith(("FAIL: ", "ERROR: test", "ERROR: setUp"))]
            return "\n".join(testes[-1:] + linhas[max(0, i - 12) : i + 7])
    return ""


def _provar(gate, nome: str) -> tuple[str, str]:
    """Corre o gate, e **uma** segunda vez se a base cedeu a carga.

    Uma prova invalida nao diz nada sobre a mutacao: nem que foi apanhada, nem
    que sobreviveu. A noite de 2026-12-24 ficou vermelha por um `deadlock
    detected` numa mutacao que, repetida, e apanhada. So conta o que a segunda
    disser, com o mesmo criterio; uma mutacao que cause ela propria o
    `deadlock` da invalida das duas vezes, e a noite fica vermelha na mesma.
    """
    codigo, saida = gate()
    onde = _onde_cedeu(saida)
    estado, detalhe = classificar(codigo, saida)
    if estado != "PROVA INVALIDA" or not onde:
        return estado, detalhe
    print(f"a repetir `{nome}`: {detalhe}\n{onde}", flush=True)
    return classificar(*gate())


def correr(nome, ficheiro, velho, novo, suite="tests"):
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp)
        _copiar(copia, suite)
        alvo = copia / ficheiro
        texto = alvo.read_text(encoding="utf-8")
        if texto.count(velho) != 1:
            return "MUTACAO NAO APLICAVEL", ""
        alvo.write_text(texto.replace(velho, novo), encoding="utf-8", newline="\n")
        return _provar(lambda: _gate_com_o_provavel(copia, suite, modulo_a_frente(nome, suite)), nome)


def _suite(mutacao) -> str:
    return mutacao[4] if len(mutacao) > 4 else "tests"


def escolhidas(filtro: str) -> list:
    """As mutacoes que o filtro escolhe: a suite, o nome exacto, ou um excerto."""
    return [
        m for m in MUTACOES
        if not filtro or filtro == _suite(m) or filtro in m[0]
    ]


def _paralelo() -> int:
    valor = os.environ.get("KAMBA_MUTACOES_PARALELO", "8")
    # `isdigit` aceita o que `int` recusa (algarismos em expoente, por exemplo).
    if not (valor.isascii() and valor.isdigit()) or int(valor) < 1:
        print(
            f"KAMBA_MUTACOES_PARALELO tem de ser um inteiro >= 1 (encontrado: {valor!r})",
            file=sys.stderr,
        )
        sys.exit(2)
    return int(valor)


def aplicaveis() -> int:
    """Cada mutacao ainda encontra o seu texto, exactamente uma vez. Sem Docker."""
    falhas = 0
    for mutacao in MUTACOES:
        nome, ficheiro, velho = mutacao[0], mutacao[1], mutacao[2]
        alvo = RAIZ / ficheiro
        vezes = alvo.read_text(encoding="utf-8").count(velho) if alvo.is_file() else -1
        if vezes != 1:
            falhas += 1
            motivo = "ficheiro em falta" if vezes < 0 else f"o texto aparece {vezes} vez(es)"
            print(f"MUTACAO NAO APLICAVEL  {nome}  ({ficheiro}: {motivo})")
    print(f"{len(MUTACOES)} mutacao(oes) conferida(s), {falhas} nao aplicavel(is)")
    return 1 if falhas else 0


#: Segundos de cada suite num *runner*: a linha de base, e uma mutacao dela. As linhas de base sao as da
#: noite de 2026-12-29 (execucao 52491078366); a segunda coluna e uma estimativa. A da `tests_entrada` ja
#: conta com o `MODULO_A_FRENTE`, e leva diluidas as linhas de base desses modulos, que o `repartir` nao ve; **ainda nao se mediu num
#: runner**: aqui, duas mutacoes levaram 34 e 92 segundos. So decidem **onde** corre cada mutacao, nunca
#: se corre: um numero velho desequilibra, e mais nada.
CUSTOS: dict[str, tuple[int, int]] = {
    "tests_entrada": (1250, 240),
    "tests": (365, 170),
    "tests_integracao": (460, 235),
    "tests_pagamentos": (195, 115),
    "tests_eventos_consumo": (195, 125),
    "tests_agr": (160, 90),
    AGR_UNIT: (165, 65),
    "tests_eventos": (120, 125),
    "tests_identidade": (70, 60),
    "tests_encomendas": (65, 45),
    "tests_produtos": (60, 50),
    "tests_lote": (110, 75),
    "tests_outbound": (35, 35),
    "tests_modos": (25, 95),
}
CUSTO_DAS_OUTRAS = (20, 10)
#: Quantas mutacoes correm ao mesmo tempo num *runner* da noite (`KAMBA_MUTACOES_PARALELO`).
AO_MESMO_TEMPO_DE_NOITE = 2


def _encher(lista: list, n: int, tecto: float) -> tuple[list[list], list[float]] | None:
    """As mutacoes em `n` fatias de `tecto` segundos, suite a suite. `None` se nao cabem."""
    fatias: list[list] = [[] for _ in range(n)]
    segundos = [0.0] * n
    anterior, aberta = "", -1
    # Primeiro as suites de linha de base cara: as baratas enchem o que sobra.
    for mutacao in sorted(lista, key=lambda m: (-CUSTOS.get(_suite(m), CUSTO_DAS_OUTRAS)[0], _suite(m))):
        suite = _suite(mutacao)
        base, cada = CUSTOS.get(suite, CUSTO_DAS_OUTRAS)
        cada = cada / AO_MESMO_TEMPO_DE_NOITE
        if suite != anterior or segundos[aberta] + cada > tecto:
            # A mais vazia: uma linha de base por cada fatia que se abre a esta suite.
            aberta = segundos.index(min(segundos))
            if segundos[aberta] + base + cada > tecto:
                return None
            segundos[aberta] += base
            anterior = suite
        fatias[aberta].append(mutacao)
        segundos[aberta] += cada
    return fatias, segundos


def repartir(lista: list, n: int) -> tuple[list[list], list[float]]:
    """As `n` fatias, e quantos segundos se espera de cada uma.

    Cada fatia corre a linha de base das suites em que toca, e a da `tests_entrada` leva dezassete
    minutos: repartidas alternadamente, as dezasseis pagavam-na todas. Enche-se uma fatia com uma
    suite antes de a abrir noutra, com o tecto mais baixo em que tudo cabe.
    """
    pior = sum(sum(CUSTOS.get(_suite(m), CUSTO_DAS_OUTRAS)) for m in lista) + 1.0
    baixo, melhor = 0.0, _encher(lista, n, pior)
    while pior - baixo > 30:
        meio = (baixo + pior) / 2
        tentada = _encher(lista, n, meio)
        if tentada is None:
            baixo = meio
        else:
            pior, melhor = meio, tentada
    assert melhor is not None  # com o tecto a soma de tudo, cabe sempre
    return melhor


def fatiar(lista: list, fatia: str) -> list:
    """`i/n`: a i-esima das n fatias do `repartir`, que da sempre a mesma reparticao da mesma lista."""
    numero, _, total = fatia.partition("/")
    if not (numero.isascii() and numero.isdigit() and total.isascii() and total.isdigit()):
        raise ValueError(f"--fatia tem de ser `i/n` com inteiros (recebido: {fatia!r})")
    i, n = int(numero), int(total)
    if not 1 <= i <= n or n < 1:
        raise ValueError(f"--fatia tem de cumprir 1 <= i <= n (recebido: {fatia!r})")
    return repartir(lista, n)[0][i - 1]


def _opcao(argumentos: list[str], nome: str) -> tuple[list[str], str | None]:
    """Tira `--nome valor` (ou `--nome=valor`) da lista. Sem valor, levanta."""
    for indice, argumento in enumerate(argumentos):
        if argumento == nome:
            if indice + 1 >= len(argumentos):
                raise ValueError(f"{nome} sem valor")
            return argumentos[:indice] + argumentos[indice + 2 :], argumentos[indice + 1]
        if argumento.startswith(f"{nome}="):
            return argumentos[:indice] + argumentos[indice + 1 :], argumentos[indice].split("=", 1)[1]
    return argumentos, None


def main(argumentos: list[str]) -> int:
    global PY

    # `--aplicaveis` so vale como **primeiro** argumento, e sozinho. Era uma
    # pesquisa de pertenca em toda a linha de comandos, e a revisao do KAM-143
    # mostrou o que isso abria: `--aplicaveis` como **filtro** — que e o que a
    # tarefa nocturna passa na entrada do `workflow_dispatch` — fazia as seis
    # fatias correrem a conferencia de segundos e sairem verdes, com zero
    # mutacoes e zero linhas de base. A prova dava-se por feita.
    if argumentos[:1] == ["--aplicaveis"]:
        if len(argumentos) > 1:
            print(
                "--aplicaveis nao se combina com mais nada: confere a lista inteira "
                f"e sai (recebido tambem: {argumentos[1:]})",
                file=sys.stderr,
            )
            return 2
        return aplicaveis()
    try:
        argumentos, fatia = _opcao(argumentos, "--fatia")
    except ValueError as erro:
        print(erro, file=sys.stderr)
        return 2
    # Nenhum posicional pode parecer uma opcao: um `--qualquer-coisa` aqui e
    # quem chama a enganar-se, nao um filtro.
    for posicional in argumentos[:2]:
        if posicional.startswith("--"):
            print(
                f"{posicional!r} nao e um filtro nem um Python: as opcoes desta "
                "prova sao `--aplicaveis` (sozinha) e `--fatia i/n`",
                file=sys.stderr,
            )
            return 2
    if argumentos:
        # Absoluto, sempre: `_gate_de_tools` corre com o directorio de trabalho
        # **dentro da copia**, e um caminho relativo como `.venv/bin/python` nao
        # existe la. A tarefa nocturna passava-o relativo e as seis fatias
        # morriam todas com FileNotFoundError, sem uma mutacao corrida.
        PY = argumentos[0]
        if ("/" in PY or "\\" in PY) and not Path(PY).is_absolute():
            PY = str(Path(PY).resolve())
    filtro = argumentos[1] if len(argumentos) > 1 else ""

    lista = escolhidas(filtro)
    if not lista:
        # Um filtro que nao escolhe nada nao pode parecer uma prova limpa.
        print(f"o filtro {filtro!r} nao escolhe nenhuma mutacao", file=sys.stderr)
        return 2
    if fatia is not None:
        try:
            lista = fatiar(lista, fatia)
        except ValueError as erro:
            print(erro, file=sys.stderr)
            return 2
        if not lista:
            # Uma fatia vazia saia com 0 e parecia uma fatia limpa. Acontece com uma
            # lista curta: o `repartir` junta-a em poucas fatias, e o erro esta em quem fatiou.
            print(
                f"a fatia {fatia} nao tem mutacao nenhuma (o filtro escolheu "
                f"{len(escolhidas(filtro))})",
                file=sys.stderr,
            )
            return 2
        print(f"fatia {fatia}: {len(lista)} mutacao(oes)", flush=True)
    paralelo = _paralelo()
    for suite_usada in sorted({_suite(m) for m in lista}):
        linha_de_base(suite_usada)
    for suite_usada, modulo in sorted({(_suite(m), modulo_a_frente(m[0], _suite(m))) for m in lista}):
        if modulo:
            linha_de_base(suite_usada, modulo)

    nao_apanhadas = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=paralelo) as executor:
        futuros = [
            executor.submit(correr, m[0], m[1], m[2], m[3], _suite(m)) for m in lista
        ]
        for mutacao, futuro in zip(lista, futuros):
            try:
                estado, detalhe = futuro.result()
            except Exception as erro:  # noqa: BLE001 - o relatorio tem de chegar ao fim
                # Uma excepcao numa execucao nao pode levar o relatorio das outras.
                estado, detalhe = "PROVA INVALIDA", f"{type(erro).__name__}: {erro}"[:110]
            if not estado.startswith("apanhada"):
                nao_apanhadas += 1
            print(f"{estado:<22} {mutacao[0]}", flush=True)
            if detalhe:
                print(f"{'':<22}   {detalhe}", flush=True)
    print(f"\n{len(lista)} mutacao(oes) corrida(s), {nao_apanhadas} nao apanhada(s)")
    return 1 if nao_apanhadas else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
