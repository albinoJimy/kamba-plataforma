"""Gate 8: o que cada papel **consegue**, e nao so os atributos que tem.

A primeira versao destes testes media `rolbypassrls` e pouco mais, e a revisao
adversarial mostrou o que isso deixava passar: com `GRANT kamba_batch TO
kamba_app` no bootstrap — a aplicacao a um `SET ROLE` de contornar a RLS — os
75 testes continuavam verdes. O criterio «`kamba_app` `NOBYPASSRLS`, sem DDL»
passava com a propriedade falsa.

Aqui mede-se o efeito: pertencas, a matriz exacta de privilegios por tabela e
por coluna, os privilegios por omissao, e o que acontece quando `kamba_app`
tenta o que nao deve.
"""

from __future__ import annotations

from unittest import mock

import bootstrap
import ligacao
from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    TABELAS,
    TABELAS_0001,
    TABELAS_DAT_COM_MATRIZ,
    TABELAS_SERVICOS_COM_MATRIZ,
    VIOLACAO_DE_CHECK,
    ComBase,
    alembic_ok,
)

PRIVILEGIOS_DE_TABELA = (
    "SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER",
)

#: O que cada papel tem **ao nivel da tabela** nas tres tabelas da revisao 0001.
#: `kamba_app` nao tem UPDATE de tabela: tem-no coluna a coluna (ver abaixo).
#: `kamba_resolver` nao tem **nada** ao nivel da tabela: so `SELECT` por coluna
#: (conferido em `tests_isolamento/test_resolver.py`). Esteve fora desta matriz,
#: e a revisao do KAM-004 mostrou que um `GRANT INSERT` ao resolvedor passava
#: nos dois gates. `kamba_migrator` e o dono, e tem tudo. `kamba_identity`
#: (KAM-008) nao tem nada nestas tres: nao le tenants, canais nem entitlements.
_ESPERADO_0001 = {
    "kamba_app": {"SELECT", "INSERT"},
    "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "kamba_resolver": set(),
    "kamba_identity": set(),
    # O papel de auditoria (KAM-012) le **o registo de auditoria** e mais nada.
    # Quem audita um preco le a linha de `audit_log`, que ja tem o antes e o
    # depois em hash; nao precisa da tabela de onde o preco veio, e dar-lha
    # fazia dele um segundo papel de leitura geral.
    "kamba_audit": set(),
    "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
    "public": set(),
}


def _identidade(*privilegios: str) -> dict[str, set[str]]:
    """Matriz de uma tabela da revisao 0003: so `kamba_identity` e o dono.

    `kamba_app` nao tem **nada** ao nivel da tabela — em `contacts` tem `SELECT`
    por coluna (ver `COLUNAS_POR_PAPEL`), nas outras nem isso. `kamba_batch`
    tambem nao: quem purga (KAM-071) e quem roda chaves (KAM-072) pede o que
    precisar por revisao, em vez de herdar `BYPASSRLS` sobre o cofre.
    """
    return {
        "kamba_app": set(),
        "kamba_batch": set(),
        "kamba_resolver": set(),
        "kamba_identity": set(privilegios),
        "kamba_audit": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }


#: `entitlements` deixou de ser igual as outras duas da `0001` com o KAM-009.
#:
#: A revisao `0007` revoga a `kamba_app` o `INSERT` **e** o `UPDATE`, e o
#: `INSERT` foi um critico da revisao adversarial: a primeira versao revogava
#: so o `UPDATE`, e com `WITH CHECK (tenant_id = app.tenant_id)` um tenant
#: **inseria a propria linha** com o tecto que quisesse. Nao e preciso subir o
#: proprio tecto se se pode criar um — e a regra do minimo entre modulos nao
#: protege nada quando a linha nova e a unica que declara a chave.
#:
#: A aplicacao **le** entitlements (o `checkEntitlement` do criterio 2) e
#: consome contra eles pela `ten_consumir`. Escrever e de retaguarda: KAM-091
#: provisiona, KAM-059 cobra.
_ESPERADO_ENTITLEMENTS = dict(_ESPERADO_0001, kamba_app={"SELECT"})

#: tabela -> papel -> privilegios de tabela. Cobre **todas** as tabelas de
#: `platform`: uma tabela nova sem linha aqui falha `test_a_matriz_cobre_...`.
ESPERADO_POR_TABELA = {tabela: _ESPERADO_0001 for tabela in TABELAS_0001}
ESPERADO_POR_TABELA.update(
    {
        "entitlements": _ESPERADO_ENTITLEMENTS,
        # KAM-118: o `INSERT` do `kamba_identity` na `contacts` passou a ser
        # **por coluna** (ver `COLUNAS_POR_PAPEL`), sem o `papel` nem o
        # `papel_mudou_at`: com o de tabela, um contacto podia nascer `dono`
        # por fora da `definir_dono`. Por isso a matriz de tabela diz so
        # `SELECT`.
        "contacts": _identidade("SELECT"),
        "contact_deks": _identidade("SELECT", "INSERT"),
        # O unico `DELETE` fora do `kamba_batch`: o apagamento a pedido do
        # titular e um `DELETE` verdadeiro (doc 06 §7.6), e so aqui.
        "contact_endpoints": _identidade("SELECT", "INSERT", "DELETE"),
        # KAM-394: os dados do cliente, com o mesmo apagamento. O `kamba_app` so tem
        # colunas (ver `COLUNAS_POR_PAPEL`), e nenhuma e a da cifra.
        "contact_details": _identidade("SELECT", "INSERT", "DELETE"),
        "hmac_key_versions": _identidade("SELECT", "INSERT"),
        # KAM-208 (revisao `0087`, decisao do fundador de 2026-11-21, D2): o
        # pseudonimo sem tenant e do `kamba_identity` e de mais ninguem — nem do
        # `kamba_batch`, que so o compara pela funcao `SECURITY DEFINER`. Os
        # quatro de dados porque a resolucao o escreve (`INSERT ... ON CONFLICT
        # DO UPDATE`, que le a linha que substitui) e o apaga com o numero.
        "contact_xtenant_pseudonym": _identidade("SELECT", "INSERT", "UPDATE", "DELETE"),
    }
)



def _uso(**por_papel: set[str]) -> dict[str, set[str]]:
    """Matriz de uma tabela da revisao 0007 (KAM-009).

    O dono tem tudo; o `kamba_batch` tambem, porque e quem purga um periodo
    fechado; `kamba_resolver`, `kamba_identity` e `kamba_audit` **nada** — o
    resolvedor corre antes de haver contexto, a identidade nao sabe de
    limites, e quem audita le o `audit_log` e nao os contadores.
    """
    base = {
        "kamba_app": set(),
        # Os quatro de dados, e nao `PRIVILEGIOS_DE_TABELA` inteiro: o
        # `TRUNCATE` esvazia uma tabela sem passar por RLS nem por trigger, o
        # `REFERENCES` deixa criar FK para ela, e o `TRIGGER` deixa pendurar
        # codigo que corre em cada escrita. Nenhum dos tres e preciso para
        # purgar um periodo fechado, e o `kamba_batch` tem exactamente estes
        # quatro em todas as outras tabelas desde a `0001`.
        "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }
    base.update(por_papel)
    return base


def _idempotencia(**por_papel: set[str]) -> dict[str, set[str]]:
    """Matriz da `tool_idempotency` (revisao 0022, KAM-029).

    Helper proprio e nao o `_uso` nem o `_auditoria`, porque nenhum dos dois
    diz a verdade sobre esta tabela: o `_uso` da ao `kamba_batch` os quatro
    privilegios de dados e aqui ele so purga, e o `_auditoria` poe o
    `kamba_app` a zero e aqui ele le — sem leitura nao ha *replay*.
    """
    base = {
        "kamba_app": {"SELECT"},
        "kamba_batch": {"SELECT", "DELETE"},
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }
    base.update(por_papel)
    return base


def _auditoria(**por_papel: set[str]) -> dict[str, set[str]]:
    """Matriz de uma tabela da revisao 0006 (KAM-012).

    O dono tem tudo — **e nem assim altera ou apaga**: o privilegio e de
    tabela, e o que o impede e o *trigger* `ENABLE ALWAYS`, que esta bateria
    nao ve. O `test_auditoria.py` e que o prova.
    """
    base = {
        "kamba_app": set(),
        "kamba_batch": set(),
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }
    base.update(por_papel)
    return base


ESPERADO_POR_TABELA.update(
    {
        # **Quem escreve nao le.** O criterio 8 do KAM-012 pede que a leitura
        # do registo seja recusada ao papel da aplicacao, e e por isso que o
        # `kamba_app` tem `INSERT` e nao tem `SELECT`. O `kamba_batch` escreve
        # as accoes de plataforma e le a cadeia inteira para a verificar de
        # noite. **Ninguem tem `DELETE` nem `UPDATE`**:
        # a retencao depende de um prazo fiscal NAO VERIFICADO (dicionario §4,
        # KAM-071), e uma funcao de limpeza contra um prazo por confirmar apaga
        # prova que a lei pode exigir.
        # O `INSERT` do `kamba_app` e do `kamba_batch` e **por coluna** desde o
        # redesenho: sem `criado_at`, sem `prev_hash`, sem `row_hash`. Um
        # privilegio por coluna nao aparece nesta matriz de tabela — aparece em
        # `COLUNAS_POR_PAPEL`, e e la que se le o que falta. Com `INSERT` de
        # tabela inteira, quem escreve forjava uma linha encadeada com a data a
        # escolha (achado C1 da revisao adversarial).
        # KAM-601: o `kamba_audit` perdeu o `SELECT`. Le pelas duas portas
        # `audit_leitura_*` da `0207`, que deixam registo antes de mostrar.
        "audit_log": _auditoria(
            kamba_batch={"SELECT"},
        ),
        # A cabeca da cadeia nao e o registo: guarda um hash opaco por tenant,
        # e quem escreve precisa de a ler e de a avancar. O `UPDATE` e **por
        # coluna** (`last_hash`), pelo que nao aparece nesta matriz de tabela —
        # aparece em `COLUNAS_POR_PAPEL`. O `kamba_audit` **nao** lhe toca: quem
        # audita recalcula a cadeia a partir do `audit_log`, e uma cabeca que o
        # auditor leia e um valor em que ele poderia passar a confiar.
        # **Nenhum papel de aplicacao lhe escreve.** So o trigger
        # `audit_encadear`, que e `SECURITY DEFINER` e corre como o dono. O
        # `kamba_batch` le-a porque verificar a cadeia
        # exige-a: sem a cabeca, apagar as ultimas N linhas deixa-a consistente
        # consigo propria.
        "audit_heads": _auditoria(
            kamba_batch={"SELECT"},
        ),
        # KAM-009. O `UPDATE` de `tenant_usage` e **por coluna** (`valor`,
        # `actualizado_at`), pelo que nao aparece nesta matriz de tabela —
        # aparece em `COLUNAS_POR_PAPEL`. O `usage_ledger` **nao tem `UPDATE`
        # nenhum**: uma linha dele e o facto de uma chamada ter acontecido, e
        # reescrever um facto nao e corrigir, e apagar.
        #
        # E **nenhum dos dois tem `DELETE` para a aplicacao**, nem sequer
        # para o livro. A primeira versao da funcao desfazia a chave de
        # idempotencia com um `DELETE` quando o tecto recusava; o desfazer
        # passou a ser o rollback de uma subtransaccao, e com isso o
        # privilegio deixou de ser preciso. Quem apaga e o `kamba_batch`, na
        # retencao.
        "tenant_usage": _uso(kamba_app={"SELECT", "INSERT"}),
        "usage_ledger": _uso(kamba_app={"SELECT", "INSERT"}),
    }
)


def _entrada(**por_papel: set[str]) -> dict[str, set[str]]:
    """Matriz de uma tabela da revisao 0008 (KAM-013).

    O dono tem tudo; o `kamba_batch` tem os quatro de dados, porque e quem
    purga a quarentena e quem a tria; `kamba_resolver`, `kamba_identity` e
    `kamba_audit` **nada** — o resolvedor corre depois desta escrita e nao
    antes, a identidade nao sabe de webhooks, e quem audita le o `audit_log`.
    """
    base = {
        "kamba_app": set(),
        "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }
    base.update(por_papel)
    return base


ESPERADO_POR_TABELA.update(
    {
        # KAM-013. O `SELECT` do `kamba_app` **e preciso**: o
        # `INSERT ... ON CONFLICT DO NOTHING RETURNING id` e o que distingue
        # uma linha nova de um duplicado, e o PostgreSQL exige `SELECT` na
        # coluna devolvida. A objeccao que levou o `events_dlq` (KAM-006) a nao
        # ter `SELECT` — «um `id` sequencial mede o volume do vizinho» — nao se
        # aplica: aqui o `id` e `gen_random_uuid()` e a tabela nao tem dado de
        # tenant nenhum. O `UPDATE` e **por coluna** (`processado_at`), pelo que
        # nao aparece nesta matriz de tabela.
        "inbound_events": _entrada(kamba_app={"SELECT", "INSERT"}),
        # **Escreve e nao le**, como o `audit_log` — mas aqui por privacidade e
        # nao por nao-repudio: a coluna `payload` guarda o corpo bruto do
        # webhook, que pode levar telefone e texto de mensagem, e quem o
        # escreve nao precisa de o ler. Le quem opera, que e `kamba_batch`.
        # Sem `SELECT`, o `SQL_QUARENTENA` tambem nao pode usar `RETURNING` — e
        # nao usa: a quarentena nao tem de distinguir uma entrada nova de um
        # duplicado, basta nao duplicar.
        #
        # **Nem `UPDATE` nenhum**: quem tria uma quarentena e quem opera.
        "unrouted_events": _entrada(kamba_app={"INSERT"}),
    }
)


def _conversa(**por_papel: set[str]) -> dict[str, set[str]]:
    """Matriz da tabela da revisao 0009 (KAM-014).

    O dono tem tudo; o `kamba_batch` tem os quatro de dados, porque e quem
    purga (KAM-071). O `kamba_resolver` **nada**: ele responde a pergunta
    `phone_number_id -> tenant` antes de haver contexto, e uma conversa so
    existe depois de o contexto existir. O `kamba_audit` tambem nada.
    """
    base = {
        "kamba_app": set(),
        "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }
    base.update(por_papel)
    return base


ESPERADO_POR_TABELA.update(
    {
        # KAM-014. A primeira tabela do caminho do webhook com `tenant_id`, e
        # por isso a primeira com RLS: as duas da `0008` nao o tem por desenho,
        # porque o tenant so nasce no CHR.
        #
        # O `kamba_app` le e insere. O `SELECT` **e preciso**: o CHR le o `mode`
        # da conversa, e e o `mode` que decide se a mensagem vai ao AGR
        # (`docs/tecnica/01` §10.2) — e o `INSERT ... ON CONFLICT DO UPDATE ...
        # RETURNING` exige `SELECT` nas colunas devolvidas e nos elementos da
        # inferencia. O `UPDATE` e **por coluna** (`last_inbound_at`,
        # `window_expires_at`), pelo que nao aparece nesta matriz — aparece em
        # `COLUNAS_POR_PAPEL`, e e la que se ve que o `mode` **nao** esta: as
        # transicoes de modo sao KAM-018, e um `UPDATE (mode)` concedido aqui
        # era a aplicacao a poder silenciar uma conversa sem o protocolo desse
        # ticket.
        #
        # O `kamba_identity` aparece a vazio nesta matriz **e tem privilegios**:
        # sao todos por coluna. E o gancho `onContactMerge` do KAM-008 que
        # reaponta as conversas do contacto absorvido, e corre dentro da
        # transacao da fusao, com a ligacao e o contexto que o modulo de
        # identidade abriu — faze-lo por fora quebrava a atomicidade que esse
        # modulo garante. Nem `INSERT` nem `DELETE`: nao cria conversas, e
        # quando o contacto que fica ja tem uma conversa no mesmo canal as duas
        # nao se fundem numa linha (a `UNIQUE` recusa-o) — dobram-se os tempos
        # na que fica e a outra pendura-se na lapide.
        "conversations": _conversa(kamba_app={"SELECT", "INSERT"}),
    }
)


def _saida(**por_papel: set[str]) -> dict[str, set[str]]:
    """Matriz das duas tabelas da revisao 0010 (KAM-015).

    A mesma forma da `_conversa`, e pela mesma razao em cada papel: o dono tem
    tudo, o `kamba_batch` tem os quatro de dados porque e quem purga (KAM-071),
    e o `kamba_resolver`, o `kamba_identity` e o `kamba_audit` **nada** — o
    resolvedor responde antes de haver contexto, a identidade nao sabe de
    envios, e quem audita le o `audit_log`.
    """
    base = {
        "kamba_app": set(),
        "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }
    base.update(por_papel)
    return base


ESPERADO_POR_TABELA.update(
    {
        # KAM-015. O `kamba_app` le e insere. O `SELECT` **e preciso**: o
        # adapter le a linha para saber se a chave ja passou (idempotencia) e
        # para recusar um estado que ande para tras (monotonia), e o
        # `INSERT ... ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
        # RETURNING` exige `SELECT` nos elementos da inferencia — a licao que a
        # `0008` escreveu para o `SQL_QUARENTENA`.
        #
        # O `UPDATE` e **por coluna** e por isso nao aparece aqui: esta em
        # `COLUNAS_POR_PAPEL`, e e la que se ve o que **nao** esta — a
        # `idempotency_key`, o `kind` e os quatro identificadores. Reescrever a
        # chave de uma linha que passou e faze-la voltar a passar.
        "outbound_messages": _saida(kamba_app={"SELECT", "INSERT"}),
        # KAM-015. **`SELECT` sem `INSERT`**, e e a diferenca que importa nesta
        # revisao: o adapter **le** os templates para decidir com a janela
        # fechada e **bloqueia** um que seja recategorizado, mas nao cria
        # nenhum. Quem submete o conjunto padrao por tenant e o onboarding
        # (KAM-091), e e esse ticket que pede o `INSERT`. Um `INSERT` concedido
        # aqui era a aplicacao a poder inventar um template aprovado que a Meta
        # nunca viu.
        "message_templates": _saida(kamba_app={"SELECT"}),
    }
)


def _handoff(**por_papel: set[str]) -> dict[str, set[str]]:
    """Matriz das duas tabelas da revisao 0011 (KAM-019).

    A mesma forma da `_saida`, e pela mesma razao em cada papel: o dono tem
    tudo, o `kamba_batch` tem os quatro de dados porque e quem purga (KAM-071),
    e o `kamba_resolver`, o `kamba_identity` e o `kamba_audit` **nada** — o
    resolvedor responde antes de haver contexto, a identidade nao sabe de
    passagens, e quem audita le o `audit_log`.
    """
    base = {
        "kamba_app": set(),
        "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }
    base.update(por_papel)
    return base


ESPERADO_POR_TABELA.update(
    {
        # KAM-019. O `kamba_app` le e insere nas duas, e o `UPDATE` e **por
        # coluna** (ver `COLUNAS_POR_PAPEL`).
        #
        # O `SELECT` de tabela e preciso nas duas e nao e generoso: o
        # `openHandoff` le a linha para saber se a passagem ja abriu
        # (idempotencia) e o `INSERT ... ON CONFLICT (handoff_id) DO NOTHING
        # RETURNING` exige `SELECT` na coluna de inferencia — a licao que a
        # `0008` escreveu para o `SQL_QUARENTENA`.
        "handoffs": _handoff(kamba_app={"SELECT", "INSERT"}),
        # **`INSERT` tambem aqui, ao contrario dos `message_templates` da
        # `0010`.** A diferenca e quem cria: um template e submetido pelo
        # onboarding (KAM-091), mas uma conta de atendimento e criada pelo
        # proprio `ensureAccount`, que corre no HND. Negar-lhe o `INSERT` era
        # entregar um criterio que nao pode passar.
        "handoff_accounts": _handoff(kamba_app={"SELECT", "INSERT"}),
        # KAM-020: a mesma forma, e o `kamba_app` tem **tres** verbos e nao
        # dois. O `UPDATE` tem chamador, ao contrario do que a `0011` tentou: a
        # linha nasce em `pendente` com o que a mensagem traz, e so depois da
        # descarga e do `put` e que se sabe o `content_type` real, o `size`, o
        # `sha256` e o `storage_ref`. Sao duas instrucoes **de proposito** — e e
        # isso que faz a idempotencia ser da base e nao do codigo.
        # **`UPDATE` nao entra aqui**, e a razao e a forma do teste: a matriz
        # de tabela le `information_schema.table_privileges`, e um `GRANT
        # UPDATE (coluna)` **nao** aparece la — aparece na matriz de coluna,
        # que esta mais abaixo. Declara-lo aqui fazia o teste exigir um
        # privilegio de tabela que a revisao nao concede, e foi o que a
        # primeira versao fez: treze falhas, sete delas so por isto.
        # KAM-021: o registo das transicoes. `SELECT` e `INSERT` e mais nada,
        # como a `media_assets` — e aqui o `UPDATE` **nao existe de todo**,
        # nem de tabela nem de coluna: uma linha deste registo e o facto de a
        # Meta ter dito uma coisa a uma hora, e um facto nao se corrige.
        "channel_quality_log": _handoff(kamba_app={"SELECT", "INSERT"}),
        "media_assets": _handoff(kamba_app={"SELECT", "INSERT"}),
        # KAM-022: a prova de consentimento. `SELECT` e `INSERT` e mais nada,
        # como o `channel_quality_log` — e aqui o *append-only* e **criterio**
        # e nao consequencia: «`UPDATE/DELETE` recusados para `kamba_app`». Uma
        # prova de consentimento que se possa corrigir nao e prova.
        "consent_event": _handoff(kamba_app={"SELECT", "INSERT"}),
        # O texto do aviso: a aplicacao **le** e nao escreve. Quem publica uma
        # versao nova e operacao, com o papel de administracao — e e por isso
        # que o `kamba_batch` tem os quatro. Dar `INSERT` a aplicacao deixava o
        # caminho que serve clientes publicar um texto juridico.
        "consent_texts": _handoff(kamba_app={"SELECT"}),
        # KAM-016: a tentativa de onboarding. **`SELECT` e mais nada**, e e a
        # primeira tabela deste esquema em que `kamba_app` **le e nao escreve**:
        # a `message_templates` le e altera, a `events_dlq` escreve e nao le,
        # esta so le. A razao e que o onboarding de um canal e
        # **provisionamento**, e o dicionario §3.2 ja lho atribuiu — «quem os
        # altera e o kamba_batch — provisionamento (KAM-091) e cobranca
        # (KAM-059) sao de retaguarda e ja la correm». O `SELECT` existe porque
        # o painel da loja le em que fase esta o seu canal (KAM-093).
        "channel_onboarding": _handoff(kamba_app={"SELECT"}),
        # KAM-017: o estado de coexistencia. **`kamba_app` escreve**, e e a
        # diferenca face a linha acima: o onboarding e provisionamento e corre
        # de retaguarda, mas a coexistencia corre no **caminho de um webhook** —
        # um `echo` chega, um `history` chega —, e quem trata webhooks e o
        # `worker-canal` com o papel `kamba_app` sob RLS `FORCE`. Dar isto ao
        # `kamba_batch` obrigava o tratador de um webhook a mudar de papel a
        # meio. **Sem `DELETE`**, pela regra da `0001`: «soft delete: estado,
        # nunca DELETE».
        "channel_coexistence": _handoff(
            # **Sem `UPDATE` de tabela**, e e isso que torna a matriz de coluna
            # abaixo significativa: o `test_privilegios_por_coluna_nas_tabelas_
            # com_matriz` compara `de_tabela or coluna in por_coluna`, e um
            # `UPDATE` de tabela curto-circuita o `or` — a lista nunca era
            # confrontada. Achado da revisao adversarial, e e o mesmo que a
            # `channel_onboarding` evita por `kamba_app` nao ter `UPDATE` de
            # todo.
            kamba_app={"SELECT", "INSERT"},
            # **Com `UPDATE`**, e e indispensavel: as tres varreduras do
            # criterio 3 e do 6 sao `UPDATE` **sem `tenant_id` no predicado**,
            # pelo que so correm com `BYPASSRLS` — e o `kamba_batch` e o unico
            # papel que o tem (`db/bootstrap.py`). Sem isto respondiam `42501`.
            kamba_batch={"SELECT", "UPDATE", "DELETE"},
        ),
        # KAM-115. As duas do aviso ao dono, e as duas **sem `UPDATE` de
        # tabela** para o `kamba_app`, pela razao que a `0018` pagou: o
        # `test_privilegios_por_coluna_nas_tabelas_com_matriz` compara
        # `de_tabela or coluna in por_coluna`, e um `UPDATE` de tabela
        # curto-circuita o `or` — a lista de colunas nunca era confrontada.
        "owner_contacts": _handoff(
            kamba_app={"SELECT", "INSERT"},
            # **Sem `INSERT` para o `kamba_batch`**, e e a unica assimetria entre
            # as duas tabelas deste ticket: quem capta o endereco e o caminho do
            # dono (KAM-086) e nao um *job* de retaguarda. O que o `kamba_batch`
            # faz aqui e a varredura do criterio 6 — os tenants `ativo` sem
            # contacto verificado —, que e `SELECT`, e marcar invalido o que
            # deu *bounce*, que e `UPDATE` **sem `tenant_id` no predicado** e so
            # corre com `BYPASSRLS`.
            kamba_batch={"SELECT", "UPDATE", "DELETE"},
        ),
        "owner_notices": _handoff(
            kamba_app={"SELECT", "INSERT"},
            # **Com `INSERT`**, ao contrario da tabela acima: os lembretes das
            # 24 h e das 72 h do criterio 4 sao escritas de retaguarda, e sem
            # `INSERT` o «lembretes se o estado persiste» nao tinha caminho
            # executavel — so decisao escrita. E a mesma classe de achado que a
            # revisao adversarial da `0018` mediu nas varreduras dela.
            kamba_batch={"SELECT", "INSERT", "UPDATE", "DELETE"},
        ),
    }
)


def _eventos(**por_papel: set[str]) -> dict[str, set[str]]:
    """Matriz de uma tabela da revisao 0004 (KAM-005).

    O dono tem tudo; `kamba_resolver` e `kamba_identity` **nada** — nao produzem
    nem consomem eventos; `public` nada. O que varia e `kamba_app` (o produtor e
    quem consome) e `kamba_batch` (o publicador, o reconciliador, a operacao da
    DLQ e a retencao), e cada tabela diz o seu.
    """
    base = {
        "kamba_app": set(),
        "kamba_batch": set(),
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }
    base.update(por_papel)
    return base


ESPERADO_POR_TABELA.update(
    {
        # O produtor insere (sob `WITH CHECK`: o `tenant_id` tem de ser o do
        # contexto) e le as **suas** linhas; nao tem `UPDATE` — o estado de
        # publicacao e do publicador — nem `DELETE`. O `kamba_batch` publica
        # (`SELECT`, `UPDATE`) e purga o publicado (`DELETE`, 7 dias,
        # `docs/tecnica/06` §7.4).
        #
        # **O `kamba_batch` insere desde a revisao dos eventos do tenant
        # (KAM-092)**: as portas `transition_tenant` e `advance_case` correm
        # como ele — e o unico papel com `UPDATE` em `tenants.estado` — e
        # emitem na mesma transaccao.
        "events_outbox": _eventos(
            kamba_app={"SELECT", "INSERT"},
            kamba_batch={"SELECT", "INSERT", "UPDATE", "DELETE"},
        ),
        # O contador do `evt_emitir`, que corre como quem chama: o produtor
        # precisa de `INSERT` e `SELECT` de tabela, e de `UPDATE` **so na coluna
        # `seq`** (ver `COLUNAS_POR_PAPEL`). Mudar `agregado_tipo` ou
        # `agregado_id` era reescrever a chave de outro agregado. O
        # `kamba_batch` pela mesma razao do *outbox* (KAM-092).
        "evt_agregado_seq": _eventos(
            kamba_app={"SELECT", "INSERT"}, kamba_batch={"SELECT", "INSERT"}
        ),
        # Configuracao de entrega. Quem a le e o publicador; quem a escreve e
        # uma revisao ou um *job* nomeado, com o privilegio pedido no ticket que
        # o criar (KAM-006 em diante).
        "evt_subscricoes": _eventos(kamba_batch={"SELECT"}),
        # Arquivo imutavel: **ninguem** tem `UPDATE` nem `DELETE`. O produtor le
        # o historico das suas linhas (a politica `tenant_iso` filtra-o); o
        # publicador arquiva.
        "events_log": _eventos(
            kamba_app={"SELECT"}, kamba_batch={"SELECT", "INSERT"}
        ),
        # A particao nao herda privilegios do pai — mediu-se: uma particao nova
        # nasce com `relacl` vazio. Fica assim de proposito: quem acede, acede
        # pelo pai, e e la que a politica e os privilegios valem. Uma concessao
        # aqui era um caminho directo que a RLS do pai nao cobre.
        "events_log_default": _eventos(),
        # ------------------------------------------------- KAM-006 (0005)
        # Quem consome escreve a sua linha e le-a (a politica filtra-a); **nao**
        # tem `UPDATE` nem `DELETE`: apagar uma linha de deduplicacao e permitir
        # que o efeito se repita, e isso e da retencao, que corre como
        # `kamba_batch`.
        "events_consumed": _eventos(
            kamba_app={"SELECT", "INSERT"},
            kamba_batch={"SELECT", "DELETE"},
        ),
        # A DLQ e o unico sitio onde `kamba_app` escreve **sem** poder ler a
        # tabela, e e deliberado por duas razoes: o `id` e sequencial, e um
        # papel sujeito a RLS que o lesse media pela sequencia quantas falhas o
        # vizinho teve (dicionario §2); e sem `UPDATE` nem `DELETE`, quem
        # consome nao pode resolver uma entrada sozinho — que e a regra dos dois
        # aprovadores a valer tambem contra codigo, e nao so contra pessoas. Le
        # a tabela e fecha quem opera, que e `kamba_batch`.
        "events_dlq": _eventos(
            # `INSERT` de tabela; o `SELECT` e de **uma coluna** e esta no
            # `COLUNAS_POR_PAPEL`, porque declara-lo aqui dizia que `kamba_app`
            # le o `id` — que e exactamente o que nao pode.
            kamba_app={"INSERT"},
            # Sem `UPDATE` **de tabela**: o que `kamba_batch` tem e `UPDATE` por
            # coluna, e so do desfecho (ver `COLUNAS_POR_PAPEL`). E a mesma
            # forma do `evt_agregado_seq`: um privilegio de coluna nao se
            # declara aqui, ou a matriz de tabela diria que ele altera o
            # envelope e o erro — que sao o registo do que aconteceu.
            # KAM-372 (`0105`): e o `INSERT`, porque o publicador corre como
            # `kamba_batch` e poe na DLQ o envelope que recusa ao fim do tecto.
            kamba_batch={"SELECT", "INSERT", "DELETE"},
        ),
        # As aprovacoes de descarte sao acto de operacao: `kamba_app` nao as ve.
        "evt_dlq_aprovacoes": _eventos(
            kamba_batch={"SELECT", "INSERT", "DELETE"},
        ),
        # As accoes externas: quem consome registra e fecha a sua (o `UPDATE` e
        # por coluna, ver `COLUNAS_POR_PAPEL`); a operacao le.
        "evt_acoes": _eventos(
            kamba_app={"SELECT", "INSERT"},
            kamba_batch={"SELECT"},
        ),
    }
)

ESPERADO_POR_TABELA.update(
    {
        # ------------------------------------------------- KAM-028 (0021)
        #
        # **Quem escreve nao le**, como na `audit_log` e pela mesma razao: quem
        # produz o registo nao e quem o audita, e um `SELECT` concedido ao
        # processo que corre os turnos era um caminho para o conteudo do registo
        # voltar a um turno. Quem le e o `kamba_audit` e o `kamba_batch`.
        #
        # O `kamba_app` aparece aqui **vazio** porque o `INSERT` dele e por
        # coluna — sem `id` e sem `ts` — e um privilegio de coluna nao se
        # declara nesta matriz: esta em `COLUNAS_POR_PAPEL`. Declara-lo aqui
        # dizia que ele escolhe o instante da sua propria linha de auditoria.
        #
        # **Ninguem tem `UPDATE`**, e o `DELETE` e so do `kamba_batch`, para a
        # purga (KAM-564): o *trigger* so lhe deixa sair o que tem mais de 90
        # dias. O `kamba_migrator` tem tudo porque e o dono: o privilegio de tabela nao mostra o *append-only*, e
        # quem o impoe e o *trigger* `ENABLE ALWAYS`, que esta bateria nao ve.
        # Prova-se em `db/tests_agr/test_tool_audit.py`.
        "tool_audit": _auditoria(
            kamba_batch={"SELECT", "DELETE"},
            kamba_audit={"SELECT"},
        ),
        # KAM-030: o registo de chamadas a modelos (revisao `0023`), no esquema
        # `dat`. A matriz e a mesma da `tool_audit`, e por uma razao que nao e
        # simetria: as duas sao *append-only* e nas duas **quem escreve nao le**
        # — um `SELECT` concedido ao processo que escreve e um caminho para o
        # custo de outro *tenant* voltar a um turno.
        #
        # O `kamba_batch` le e **nao apaga**: a retencao desta tabela e um `DROP`
        # de particao (`docs/tecnica/06` §9.3), que exige ser dono.
        #
        # O `kamba_app` aparece sem nada de tabela e com `INSERT` **por coluna**
        # em `COLUNAS_POR_PAPEL`, que e onde a afirmacao que importa vive.
        # Prova-se em `db/tests_agr/test_llm_call_log.py`.
        "llm_call_log": _auditoria(
            kamba_batch={"SELECT"},
            kamba_audit={"SELECT"},
        ),
        # KAM-412: as contas escreve-as o lote, e a aplicacao so as le.
        "agg_tenant_dia": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # KAM-412: a aplicacao conta (por coluna, em `COLUNAS_POR_PAPEL`) e nao apaga.
        "procura_dia": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT", "DELETE"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # KAM-029: a barreira de idempotencia (revisao `0022`).
        #
        # **Nao e uma tabela de auditoria e nao usa o `_auditoria`**: ali
        # ninguem altera nada e e o *trigger* que o impoe; aqui o protocolo do
        # §6.3 **tem** de alterar — `em_curso` -> `concluida` — e o que o
        # protege e o `UPDATE` por coluna, que esta matriz nao ve. Por isso ela
        # esta tambem em `TABELAS_COM_MATRIZ_DE_COLUNA`, e e la que a afirmacao
        # que importa vive.
        #
        # O `kamba_app` aparece com `SELECT` e mais nada, e o `SELECT` **esta**
        # aqui ao contrario da `tool_audit`: ali um `SELECT` era um caminho para
        # o conteudo de um registo voltar a um turno, aqui a leitura e a funcao
        # — sem ela nao ha *replay*. O `INSERT` e o `UPDATE` dele sao por coluna.
        #
        # O `kamba_batch` tem `SELECT, DELETE` e nao os quatro de dados que tem
        # nas tabelas do `_uso`: quem purga nao insere nem altera. O
        # `kamba_audit` nao tem nada, pela razao que o `_uso` escreveu para os
        # contadores — quem audita le o `audit_log`.
        "tool_idempotency": _idempotencia(),
        # KAM-114 (0024). **O `kamba_app` tem so `SELECT` ao nivel da tabela**, e
        # isso nao e um privilegio a menos: o `INSERT` e o `UPDATE` dele sao
        # **por coluna** (seis em cada), e o `has_table_privilege` que esta
        # matriz usa nao conta privilegio de coluna — a mesma forma da
        # `tool_idempotency` e da `dat.llm_call_log`. A leitura ele tem porque o
        # *compare-and-set* precisa de classificar o seu proprio rascunho (o
        # duplo clique contra a recusa) e a varredura precisa de o encontrar.
        #
        # **Sem `DELETE` para o `kamba_app`**, e com `DELETE` para o
        # `kamba_batch`: a retencao e do lote (KAM-071) e uma decisao gravada nao
        # se apaga a pedido de quem a produziu — a razao que a `0005` escreveu
        # para o consumidor da DLQ. O lote tem tambem `UPDATE`, porque e ele que
        # atravessa *tenants* na varredura dos prazos.
        #
        # O `kamba_audit` le, e e ele que le a vista `v_draft_metrics`: quem
        # produz as decisoes nao e quem as audita (KAM-030).
        "draft_decisions": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT", "UPDATE", "DELETE"},
            "kamba_audit": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # KAM-052: a conta de pagamento (revisao `0027`).
        #
        # **O `kamba_app` **le** e nao escreve**, e isso distingue esta tabela da
        # `bookings` do `servicos`. Quem cria e altera uma conta de pagamento e o
        # onboarding de retaguarda (KAM-091) e o fluxo de activacao do
        # `docs/tecnica/04` secao 10.2, nao um turno de conversa. Com `INSERT`
        # concedido e `WITH CHECK (tenant_id = app.tenant_id)`, um tenant criava
        # as proprias contas — isto e, declarava para onde vai o dinheiro das
        # suas vendas sem ninguem verificar os documentos que a secao 10.2
        # recolhe. E a mesma escolha que a `0007` fez ao tirar `INSERT` em
        # `entitlements` a este papel, e que a `0025` fez para o catalogo da
        # agenda.
        #
        # **E ninguem apaga.** Encerrar uma conta e `estado = 'revogado'` (secao
        # 10.2); um `DELETE` concedido tornava o historico de beneficiarios
        # reescrivel, que e exactamente o que a G-1 existe para poder auditar.
        #
        # **O `kamba_batch` apaga**, e a primeira versao desta matriz nao lhe dava
        # `DELETE`: o *gate* 6 recusou com `42501` em dez `tearDownClass`, porque
        # o semeador da bateria de isolamento nao conseguia limpar o que semeou.
        # Nao e uma folga — e a regra que a `0025` ja escreve por extenso («quem
        # apaga e o `kamba_batch`, que e o papel da retencao (KAM-071) e o
        # semeador das baterias de isolamento») e que o dicionario §2 ressalva
        # («soft delete: estado, nunca `DELETE`, **salvo purga prevista**»).
        #
        # **O `kamba_audit` le**, porque «para onde foi o dinheiro desta venda» e
        # uma pergunta de auditoria. O `GRANT` nao o poe acima da RLS: ele nao
        # tem `BYPASSRLS` (so o `kamba_batch` tem), pelo que ve as contas do
        # tenant cujo contexto tiver e **nao** ve a de `tenant_id` nulo.
        "payment_accounts": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_audit": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # ------------------------------------------------- KAM-043 (0028)
        #
        # **O `kamba_app` escreve, e isso distingue estas duas da
        # `payment_accounts` acima e das tabelas do `dat`.** Ali o papel da
        # aplicacao le (ou insere e nao le), porque quem produz um registo de
        # custo ou quem consome uma conta nao e quem a cria. Aqui os termos de
        # uma oferta **sao** o estado de negocio que a porta
        # `CommerceRegistry` le e escreve — o `upsertProductDraft`, o
        # `publishProduct` e o ajuste de preco e de stock sao todos dele —, e
        # e a RLS `FORCE` que o limita as linhas do tenant.
        #
        # **E nao apaga em nenhuma das duas.** Em `offer_terms` apagar e
        # escrever `deleted_at` (o secao 5.6 manda soft delete nas ofertas), e
        # em `price_quotes` uma cotacao emitida e **prova** do preco que o dono
        # deu: revoga-se pelo `estado`, e um `DELETE` concedido tornava-a
        # reescrivel sem deixar rasto. Quem apaga e o `kamba_batch`, que e o
        # papel da retencao (KAM-071).
        #
        # O `kamba_audit` nao ganha nada: ele le o `audit_log`, e o que este
        # modulo escreve la ja o cobre. Um `SELECT` no catalogo dava-lhe o
        # preco de cada loja, que nao e o que ele audita.
        "offer_terms": {
            # **Sem `UPDATE` aqui, e nao e falta:** o `UPDATE` das duas tabelas
            # e **por coluna** (ver a revisao `0028`), e o
            # `has_table_privilege` so ve concessoes de tabela. O que prende as
            # colunas e o `test_o_update_e_por_coluna_nas_duas` de
            # `db/tests_produtos/test_contrato.py`, que as percorre uma a uma
            # nos dois sentidos.
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # O `UPDATE` da cotacao e **por coluna**, e so o `estado` — ver a
        # revisao `0028`.
        "price_quotes": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # ------------------------------------------------- KAM-044 (0030)
        #
        # As cinco das encomendas. **Sem `UPDATE` de tabela em tres delas**, e
        # nao e falta: o `UPDATE` da `orders_mirror`, do `order_intents` e do
        # `order_reconciliation_issues` e **por coluna** (ver a revisao `0030`),
        # e o `has_table_privilege` so ve concessoes de tabela — quem as prende
        # uma a uma e o `test_o_update_e_por_coluna` da classe
        # `TestPrivilegiosPorColuna` de `db/tests_encomendas/test_isolamento.py`
        # — **o caminho que esta nota dava nao existia**, e foi a revisao
        # adversarial que o mediu.
        "orders_mirror": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "order_intents": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # KAM-045 (0033): a reserva de stock.
        #
        # **Sem `DELETE` para o `kamba_app`**, e e o criterio 6 por construcao:
        # uma reserva nao se apaga, **liberta-se com motivo**. Apagar era perder
        # a razao pela qual o stock voltou, que e o que a reconciliacao da regra
        # 4 do §10.3 le. O `UPDATE` que ele tem e **por coluna** — oito, no
        # `GRANT UPDATE (...)` da revisao —, e esta matriz ve o privilegio de
        # tabela e nao a lista de colunas: a lista esta no `test_contrato` do
        # `tests_produtos` para a oferta e no inventario para esta.
        #
        # O `kamba_batch` tem os quatro: e ele que varre (o *job* do criterio 4)
        # e que semeia as baterias de isolamento, com `BYPASSRLS` por atributo.
        "stock_reservations": {
            # **Sem `UPDATE` aqui, e isso nao e uma omissao: e o que o `GRANT`
            # por coluna significa nesta matriz.** A revisao concede
            # `UPDATE (estado, motivo, expira_at, ...)` — oito colunas —, e o
            # `has_table_privilege(..., 'UPDATE')` que esta matriz le devolve
            # **false** para um privilegio so de coluna. E exactamente como o
            # `orders_mirror` esta modelado, pela mesma razao: a `0030` tambem
            # lhe da `UPDATE` por coluna e esta matriz diz `{SELECT, INSERT}`.
            #
            # Quem ve a lista de colunas e o inventario e o `test_contrato` do
            # `tests_produtos`, que leem o `has_column_privilege`. Medido: pôr
            # `UPDATE` aqui da `AssertionError: False != True`.
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # **`SELECT` e `INSERT` e mais nada, nos dois papeis**, e e o criterio 6
        # a letra («so `INSERT` para `kamba_app`»). O `kamba_batch` tambem nao
        # tem `UPDATE` nem `DELETE` aqui, ao contrario das outras quatro: o
        # `deny_mutation` da `0029` recusa-os de qualquer forma, e conceder um
        # privilegio que um *trigger* anula escrevia no catalogo uma permissao
        # que nao existe.
        #
        # O `SELECT` do `kamba_app` **nao e um alargamento**: e o *trigger*
        # diferido `order_estado_exige_log` que le esta tabela, como invocador,
        # e sem o privilegio nenhuma transicao confirmava. Vale tambem a razao
        # que a `0004` escreveu para o outbox — sem um papel sujeito a RLS que a
        # leia, a politica nunca e exercida.
        "order_state_log": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # O grafo e **referencia**: a aplicacao le-o e quem o escreve e uma
        # revisao. As transicoes validas de um sistema nao sao configuracao de
        # tenant, e um `INSERT` concedido aqui deixava o caminho da aplicacao
        # declarar valida uma transicao que o §6.2 nao tem.
        "order_state_graph": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "order_reconciliation_issues": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_audit": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O `kamba_agr` (KAM-026) nao tem privilegio nenhum em `platform`, em nenhuma
#: tabela — e isso **e** o criterio 4 do bloco, nao uma omissao.
#:
#: Entra por aqui e nao nas nove matrizes a mao por duas razoes. A entrada e a
#: mesma nas nove, e nove copias de `set()` escondem a afirmacao em vez de a
#: fazerem; e o dia em que ele ganhar privilegio em alguma, a excepcao aparece
#: contra **esta** linha, que diz que ele nao tem nenhum. A nove copias, a
#: excepcao era indistinguivel de uma distraccao.
#:
#: O que o `lg` lhe concede esta na revisao `0020` e prova-se na bateria do
#: KAM-026, nao aqui: esta matriz e de `platform`.
#:
#: **A revisao `0038` (KAM-070) nao e excepcao a esta linha, e por decisao.** Uma
#: primeira versao dela dava ao `kamba_agr` `SELECT` na `dsar_requests` e
#: `SELECT, INSERT` na `erasure_ledger`, porque o criterio 3 daquele bloco nomeia
#: o AGR como um dos seis consumidores do `privacy.erasure_requested`. **Saiu.**
#: Afrouxar o criterio de outro ticket a partir de um terceiro nao e decisao de
#: quem implementa o terceiro, e «o dia em que ele ganhar privilegio em alguma»
#: e um dia que o KAM-026 decide, nao este.
#:
#: O consumidor do AGR escreve a linha do ledger pela ligacao de **aplicacao**,
#: que tem `SELECT, INSERT` nas duas tabelas. A fronteira continua a ser a que
#: esta linha afirma: o `kamba_agr` alcanca o `lg` e mais nada, e aplicar um
#: apagamento no `platform` nao e trabalho de *checkpointer*.
PAPEIS_SEM_NADA_EM_PLATFORM = ("kamba_agr",)

#: O `kamba_pay_hooks` (KAM-053) nao tem privilegio nenhum em **nenhuma** das
#: tabelas declaradas acima — tem-nos so nas da revisao `0029`, que se declaram
#: depois desta compreensao.
#:
#: **Numa constante propria e nao dentro do `PAPEIS_SEM_NADA_EM_PLATFORM`**, e a
#: diferenca nao e estilo: aquela linha afirma «este papel nao alcanca o
#: `platform`», que e o criterio 4 do KAM-026 e continua a ser verdade; esta
#: afirma «este papel alcanca o `platform` **so** pelas tabelas de pagamento».
#: Juntar os dois numa so fazia a primeira afirmacao falsa a partir do momento
#: em que a segunda tabela aparecesse, e a excepcao do `kamba_pay_hooks` ficava
#: indistinguivel de uma distraccao.
#:
#: O que ele alcanca esta tres blocos abaixo, e e pouco de proposito: `SELECT,
#: INSERT` e `UPDATE` de quatro colunas no `payment_callbacks_inbox` — que nao
#: tem `tenant_id` —, `SELECT` de sete colunas na `payment_accounts` (em
#: `COLUNAS_POR_PAPEL`, porque um `GRANT` por coluna nao aparece nesta matriz),
#: e nada na `payment_charges`, no `payment_events` nem na `payment_outbox_map`
#: — e as quatro entram em `TABELAS_COM_MATRIZ_DE_COLUNA`, que e onde a
#: ausencia se afirma coluna a coluna, para os oito papeis.
#: **Nao executa a porta do ledger**: ele corre antes de haver contexto de
#: tenant, a RLS recusar-lhe-ia a cobranca de qualquer forma, e dar-lhe
#: `EXECUTE` era deixar na matriz um privilegio que nao se pode usar.
PAPEIS_SO_NAS_TABELAS_DE_PAGAMENTO = ("kamba_pay_hooks",)

ESPERADO_POR_TABELA = {
    tabela: dict(
        por_papel,
        **{
            p: set()
            for p in (
                *PAPEIS_SEM_NADA_EM_PLATFORM,
                *PAPEIS_SO_NAS_TABELAS_DE_PAGAMENTO,
            )
        },
    )
    for tabela, por_papel in ESPERADO_POR_TABELA.items()
}


def _pagamentos(**por_papel: set[str]) -> dict[str, set[str]]:
    """Matriz de uma tabela da revisao `0029` (KAM-053).

    Helper proprio e nao o `_uso` nem o `_auditoria`, e a razao e o papel novo:
    as duas familias acima foram escritas antes de o `kamba_pay_hooks` existir e
    nao o nomeiam, e as quatro tabelas desta revisao sao as unicas do esquema em
    que ele aparece com algo. Declara-se **depois** da compreensao do
    `PAPEIS_SO_NAS_TABELAS_DE_PAGAMENTO`, que e o que faz dele o zero em todas
    as outras — pela mesma forma que o `_agenda` do `servicos`.

    Omissoes: ninguem tem nada, e o que cada papel tem escreve-se por extenso em
    cada tabela. **O `kamba_migrator` tem tudo porque e o dono**, como em todas
    as matrizes, e isso nao mostra o *append-only* do ledger: quem o impoe e o
    `deny_mutation` com `ENABLE ALWAYS`, que esta bateria nao ve e que recusa
    tambem ao dono e ao superutilizador.
    """
    return {
        "kamba_app": set(),
        "kamba_batch": set(),
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_agr": set(),
        "kamba_pay_hooks": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
        **por_papel,
    }


ESPERADO_POR_TABELA.update(
    {
        # ------------------------------------------------- KAM-053 (0029)
        #
        # **Ninguem tem `UPDATE` em `payment_charges`, e e a barreira que o DoD
        # do bloco mede.** O `estado` muda **so** pela projeccao da
        # `append_payment_event`, que e `SECURITY DEFINER` e corre como o dono.
        # Com `UPDATE` concedido a qualquer papel havia um caminho para escrever
        # `paga` sem passar pela porta — isto e, o ticket inteiro deixava de ter
        # objecto. A ausencia aqui nao e uma folga a preencher: e a afirmacao.
        #
        # **Esta linha so a afirma a meias, e e por isso que a tabela esta
        # tambem em `TABELAS_COM_MATRIZ_DE_COLUNA`:** o
        # `has_table_privilege(..., 'UPDATE')` devolve `false` com ou sem um
        # `GRANT UPDATE (estado)` por coluna, pelo que a barreira caia por um
        # `GRANT` de uma palavra que esta matriz nao ve. E ali que ela se
        # afirma, coluna a coluna e nos dois sentidos.
        #
        # **O `kamba_app` tem `INSERT`, ao contrario da `payment_accounts` da
        # `0027`.** Uma cobranca nasce num turno de conversa (o `createOrder` do
        # COM) e uma conta de pagamento nasce no onboarding de retaguarda — e e
        # essa a diferenca. O que prende a escrita sao duas coisas que esta
        # matriz nao ve: o `WITH CHECK` da `tenant_iso`, que prende o
        # `tenant_id` ao contexto, e o *trigger* `assert_beneficiary` (G-1), que
        # prende o beneficiario e recusa **antes** da politica.
        #
        # **O `kamba_batch` apaga e o `kamba_app` nao**, pela regra que a `0025`
        # escreveu e a `0027` repetiu: quem apaga e o papel da retencao
        # (KAM-071) e o semeador das baterias. **O `kamba_audit` le**, porque
        # «quanto se pediu e em que estado ficou» e pergunta de auditoria.
        #
        # **O `kamba_pay_hooks` nao tem nada aqui**, e isso e o secao 5.1: ele
        # grava a entrega e devolve 2xx; quem toca na cobranca e o *worker*, que
        # corre como `kamba_app` com o contexto resolvido.
        "payment_charges": _pagamentos(
            kamba_app={"SELECT", "INSERT"},
            kamba_batch={"SELECT", "INSERT", "DELETE"},
            kamba_audit={"SELECT"},
        ),
        # O inbox. **O `kamba_app` nao entra, e e a unica tabela de `platform` em
        # que isso acontece por causa da RLS que ela nao tem**: sem `tenant_id`
        # nao ha politica, pelo que um `SELECT` do papel da aplicacao lia os
        # callbacks de **todas** as PMEs. O que a isola e o papel, e nao a
        # politica — e por isso o papel e estreito.
        #
        # **O `UPDATE` nao esta nesta matriz e existe**: e por coluna, quatro
        # colunas, e esta em `COLUNAS_POR_PAPEL`. O que fica de fora delas e a
        # afirmacao — o `body`, o `body_hash`, os `headers`, o `source_ip` e o
        # `recebido_at` nao se reescrevem, e e isso que faz do inbox uma prova
        # em vez de um registo de trabalho.
        #
        # **O `kamba_pay_hooks` insere e o `kamba_batch` nao**, e e deliberado:
        # quem grava a entrega e quem a recebe. O lote le, marca o desfecho do
        # que processou e apaga na retencao.
        #
        # O `kamba_audit` nao ganha nada: ele le o `audit_log` e o ledger, e o
        # corpo cru de um callback nao e o que ele audita — e a mesma razao
        # pela qual ele nao le o catalogo da `0028`.
        "payment_callbacks_inbox": _pagamentos(
            kamba_pay_hooks={"SELECT", "INSERT"},
            kamba_batch={"SELECT", "DELETE"},
        ),
        # O ledger. **Ninguem tem `INSERT`, e e metade da porta**: sem
        # privilegio, um `INSERT` directo falha com `42501` antes de chegar a um
        # `CHECK`. A outra metade e o `deny_mutation`, que recusa
        # `UPDATE`/`DELETE`/`TRUNCATE` **a todos** incluindo ao dono e ao
        # superutilizador — e e a razao de a imutabilidade nao ser so uma matriz
        # de privilegios. Esta linha prende o que a matriz **pode** prender: que
        # nao apareca um `INSERT` concedido a alguem.
        #
        # Os tres que leem leem por tres razoes diferentes: o `kamba_app`
        # porque o *worker* precisa de ver o que ja registou (a sequencia, o
        # ultimo estado), o `kamba_batch` porque a reconciliacao do secao 8 e
        # dele, e o `kamba_audit` porque «esta cadeia esta intacta» e uma
        # pergunta de auditoria.
        #
        # O `kamba_pay_hooks` **nao** le: ele nao sabe de que tenant e o
        # callback no instante em que o grava, e um papel sem contexto a ler um
        # ledger com RLS lia zero linhas — um privilegio que nao se pode usar.
        "payment_events": _pagamentos(
            kamba_app={"SELECT"},
            kamba_batch={"SELECT"},
            kamba_audit={"SELECT"},
        ),
        # O mapeamento `(tipo_evento, authn_method) -> tipo EVT`. Configuracao
        # **global**, como a `evt_subscricoes` da `0004`, e com a mesma forma de
        # matriz: a aplicacao le (e ela que decide se publica evento de dominio)
        # e o lote escreve, porque encher a tabela e provisionamento.
        #
        # **Fica vazia nesta revisao** — o conteudo e do KAM-055 —, e a matriz
        # declara-se igual: um privilegio que so se concede quando a tabela
        # tiver linhas e um privilegio que ninguem reve.
        "payment_outbox_map": _pagamentos(
            kamba_app={"SELECT"},
            kamba_batch={"SELECT", "INSERT", "DELETE"},
        ),
    }
)


def _agenda(*privilegios_da_app: str) -> dict[str, set[str]]:
    """Matriz de uma tabela do `servicos` (KAM-047, revisao `0025`).

    **O `kamba_app` escreve nesta agenda, e isso distingue este esquema do
    `dat`.** Ali o papel da aplicacao insere e nao le, porque quem produz um
    registo de custo nao e quem o audita. Aqui a agenda **e** o estado de
    negocio que a TLS le e escreve a cada turno: sem `SELECT` nao havia
    disponibilidade para calcular, e e a RLS que o limita as linhas do tenant —
    o que faz dela uma barreira exercida e nao decoracao.

    **Quatro papeis nao tem nada, nem `USAGE` no esquema**, e a ausencia e a
    afirmacao: o `kamba_resolver` resolve canais, o `kamba_identity` guarda o
    cofre de contactos, o `kamba_audit` le a `audit_log`, e o `kamba_agr` guarda
    o estado das conversas. Nenhum deles tem razao para chegar a agenda de
    ninguem, e e a mesma escolha que o KAM-026 fez ao deixar o `kamba_agr` sem
    `USAGE` no `platform`.

    **O `kamba_batch` tem `DELETE` e o `kamba_app` nao.** Cancelar e um `UPDATE`
    do estado — a restricao de exclusao e parcial, pelo que a linha deixa de
    ocupar o intervalo sem ser apagada —, e um `DELETE` concedido a aplicacao
    tornava a agenda reescrevivel sem deixar rasto. Quem apaga e o papel da
    retencao (KAM-071) e o semeador das baterias de isolamento.
    """
    return {
        "kamba_app": set(privilegios_da_app),
        "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_agr": set(),
        # KAM-053: a mao e nao pela compreensao do
        # `PAPEIS_SO_NAS_TABELAS_DE_PAGAMENTO`, que corre **antes** deste
        # helper — a mesma razao pela qual o `kamba_agr` tambem esta escrito
        # aqui. O papel dos *webhooks* de pagamento nao tem `USAGE` no
        # `servicos`, pelo que nao alcanca a agenda de ninguem: o que ele
        # atende e um callback de pagamento, e uma marcacao nao e um pagamento.
        "kamba_pay_hooks": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }


ESPERADO_POR_TABELA.update(
    {
        # O catalogo e **so de leitura** para a aplicacao: quem cria a agenda de
        # uma PME e o onboarding de retaguarda (KAM-091). E a mesma razao pela
        # qual a `0007` tirou `INSERT` em `entitlements` a este papel — com
        # `WITH CHECK (tenant_id = app.tenant_id)` um tenant criava as proprias
        # linhas, e aqui isso significava inventar recursos para abrir
        # intervalos que o dono nunca disponibilizou.
        "services": _agenda("SELECT"),
        "resources": _agenda("SELECT"),
        "availability_rules": _agenda("SELECT"),
        # **`SELECT, INSERT` e nao `UPDATE`.** O `UPDATE` existe, e e por
        # coluna: `has_table_privilege(..., 'UPDATE')` devolve `false` com ou
        # sem `GRANT UPDATE (coluna)`, e por isso a matriz de coluna cobre esta
        # tabela (ver `TABELAS_COM_MATRIZ_DE_COLUNA`).
        "bookings": _agenda("SELECT", "INSERT"),
    }
)

ESPERADO_POR_TABELA.update(
    {
        # ------------------------------------------------- KAM-054 (0032)
        #
        # **A aplicacao le as quatro e nao escreve nenhuma.** E a mesma escolha
        # da `payment_accounts` na `0027` — «quem provisiona nao e um turno de
        # conversa» —, e aqui vale duas vezes, porque em duas delas o `INSERT`
        # desfazia uma guarda e nao so uma convencao:
        #
        #   payment_confirmers    com `INSERT`, um tenant acrescentava-se a si
        #     proprio a lista de quem pode confirmar: a guarda do M-1 era um
        #     `INSERT`. O `WITH CHECK (tenant_id = app.tenant_id)` da
        #     `tenant_iso` **nao** o impedia — a linha que ele criava era do
        #     proprio tenant, que e precisamente o problema. E a mesma escalada
        #     por outro verbo que a `0007` fechou nos `entitlements`
        #   manual_confirmations com `INSERT`, escrevia-se uma
        #     `declaracao_cliente` com o `actor_contact_id` a escolha — e a
        #     `manual_confirmar` descobre quem e o cliente **lendo** essa fase.
        #     Quem a pudesse escrever escolhia quem o cliente e, o que abre a
        #     fraude mais obvia deste caminho: o cliente a confirmar o proprio
        #     pagamento
        #   refund_cases         com `INSERT`, abria-se um caso de reembolso sem
        #     reversao e sem evento no ledger — a «abuso de reembolso» do secao 9
        #   fraud_signals        com `INSERT`, quem e vigiado escrevia no registo
        #     de vigilancia
        #
        # O que a aplicacao precisa de escrever, escreve pelas quatro funcoes
        # `manual_*`, que sao `SECURITY DEFINER` e tem as regras dentro. **O que
        # se prova nesta matriz, portanto, nao e que a politica recusa: e que o
        # privilegio nem existe**, que e mais forte — nao depende de a politica
        # estar certa.
        #
        # **O `kamba_batch` escreve duas e nao as quatro.** O ciclo de vida que
        # corre fora de um turno e a lista de confirmadores (o onboarding de
        # retaguarda, KAM-091) e o fecho de um caso de reembolso, que a PME
        # executa fora da plataforma e alguem tem de registar. Nas outras duas
        # nao tem `UPDATE` nenhum: sao **registos**, e um registo que se corrige
        # nao e um registo.
        #
        # O `UPDATE` dos dois que o tem **nao esta nesta matriz**: e por coluna,
        # e por isso as duas tabelas entram em `TABELAS_COM_MATRIZ_DE_COLUNA`.
        #
        # **O `kamba_audit` le as quatro**, e e a primeira familia em que ele
        # tem tudo: quem confirmou, com que valor declarado, que limite retido e
        # que caso aberto sao exactamente as perguntas de uma auditoria de
        # dinheiro. **O `kamba_pay_hooks` nao tem nada**: um callback nao toca na
        # via humana, e e esse o ponto do ADR-013.
        "payment_confirmers": _pagamentos(
            kamba_app={"SELECT"},
            kamba_batch={"SELECT", "INSERT", "DELETE"},
            kamba_audit={"SELECT"},
        ),
        "manual_confirmations": _pagamentos(
            kamba_app={"SELECT"},
            kamba_batch={"SELECT"},
            kamba_audit={"SELECT"},
        ),
        "refund_cases": _pagamentos(
            kamba_app={"SELECT"},
            kamba_batch={"SELECT"},
            kamba_audit={"SELECT"},
        ),
        "fraud_signals": _pagamentos(
            kamba_app={"SELECT"},
            kamba_batch={"SELECT"},
            kamba_audit={"SELECT"},
        ),
    }
)

ESPERADO_POR_TABELA.update(
    {
        # ------------------------------------------------- KAM-091 (0034)
        #
        # O estado da saga de provisioning. **Os nove papeis por extenso e nao
        # um helper**: esta entrada declara-se depois da compreensao que injecta
        # o `PAPEIS_SEM_NADA_EM_PLATFORM` e o
        # `PAPEIS_SO_NAS_TABELAS_DE_PAGAMENTO`, pelo que nao herda os zeros
        # deles — e o `_pagamentos` nao serve, porque e o helper das quatro
        # tabelas da `0029` e usa-lo aqui dizia que esta era uma delas.
        #
        # **`SELECT, INSERT` para o `kamba_app`, e o `UPDATE` que ele tem e por
        # coluna** — seis, no `GRANT UPDATE (...)` da revisao. Esta matriz le o
        # `has_table_privilege(..., 'UPDATE')`, que devolve **false** para um
        # privilegio so de coluna; a lista de colunas esta no
        # `COLUNAS_POR_PAPEL`, e por isso a tabela entra tambem em
        # `TABELAS_COM_MATRIZ_DE_COLUNA`. E exactamente como o `bookings` esta
        # modelado, e pela mesma razao.
        #
        # **E a aplicacao escreve aqui, ao contrario das quatro da `0032`.** A
        # razao esta nos *Testes Requeridos* do bloco: «a saga corre sob
        # `app.tenant_id` do caso», logo e um papel sujeito a RLS que grava o
        # estado dos passos — nao um *job* de plataforma.
        #
        # **Sem `DELETE` para o `kamba_app`**, e e o criterio 3 por construcao:
        # um passo nao se apaga, compensa-se. Apagar a linha era perder a
        # distincao entre «foi desfeito» e «nunca correu», que e a razao pela
        # qual o `compensado` existe como estado proprio — e sem ela a
        # reconciliacao nocturna classificava um recurso compensado como
        # `externo_em_falta` e voltava a cria-lo.
        #
        # O `kamba_batch` tem os quatro: e ele que corre a reconciliacao, que
        # atravessa tenants (`BYPASSRLS` por atributo), e que semeia as baterias
        # de isolamento.
        "provisioning_step": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: KAM-069 (revisao `0036`): os destinos de transferencia.
#:
#: **O `kamba_app` le e nao escreve, e e a diferenca que importa nesta tabela.**
#: Autorizar um destino e um acto humano com papelada arquivada — contrato,
#: retencao zero, nao-treino, numero de procedimento da APD — e nao uma escrita
#: de um processo que serve conversas. Sem `INSERT` nem `UPDATE`, a *porta* de
#: destinos nao consegue autorizar-se a si propria: um defeito no servico que
#: serve o turno nao pode abrir um destino.
#:
#: E ao contrario do `provisioning_step` logo acima, aqui **nao** ha matriz por
#: coluna: nao se conceder `UPDATE` nenhum e mais forte do que conceder seis
#: colunas, pelo que esta tabela nao entra em `TABELAS_COM_MATRIZ_DE_COLUNA` —
#: nao ha `GRANT UPDATE (coluna)` onde uma coluna a mais se pudesse esconder.
#:
#: **O `kamba_audit` le**, e entra porque «para onde foram os dados deste
#: tenant» e uma pergunta de auditoria: e ele que le a vista `v_transfer_audit`,
#: que com `security_invoker` exige privilegio nas duas tabelas por baixo. Nao o
#: poe acima da RLS — o `kamba_audit` **nao** tem `BYPASSRLS` (so o
#: `kamba_batch` tem), pelo que ve o tenant do seu contexto e as linhas globais.
#:
#: O `kamba_batch` tem os quatro: e ele que escreve um destino autorizado quando
#: a APD responder, e que semeia as baterias de isolamento.
ESPERADO_POR_TABELA.update(
    {
        "tenant_destinations": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: KAM-070 (revisao `0038`): os direitos do titular.
#:
#: **Os nove papeis por extenso nas duas, pela razao do `provisioning_step`**:
#: estas entradas declaram-se depois da compreensao que injecta o
#: `PAPEIS_SEM_NADA_EM_PLATFORM` e o `PAPEIS_SO_NAS_TABELAS_DE_PAGAMENTO`, pelo
#: que nao herdam os zeros deles — e aqui isso nao e so forma, e o ponto
#: seguinte.
#:
#: **O `kamba_agr` continua com zero nas duas**, e e a emenda que a revisao do
#: lote obrigou. A nota do `PAPEIS_SEM_NADA_EM_PLATFORM` acima afirma «em nenhuma
#: tabela», e essa frase **e** o criterio 4 do KAM-026: dar-lhe aqui `SELECT` e
#: `INSERT` tornava-a falsa a partir desta revisao, e quem decide afrouxar o
#: criterio de um ticket nao e quem implementa outro.
#:
#: O escopo `agr` do criterio 3 do KAM-070 nao fica sem aplicador por isso: o
#: consumidor do AGR escreve a sua linha pela ligacao de **aplicacao**, que tem
#: `SELECT, INSERT` nas duas. O que ele nao faz e alcancar o `platform` pelo
#: papel do *checkpointer*.
ESPERADO_POR_TABELA.update(
    {
        "dsar_requests": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": {"SELECT"},
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "erasure_ledger": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": {"SELECT", "INSERT"},
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O aceite contratual (KAM-090, revisao `0040`). **Ninguem tem `UPDATE` nem
#: `DELETE` em nenhuma das duas**, e e o que as faz *append-only*.
#:
#: A versao publicada **publica-se pelo lote** e le-se por todos os que a
#: servem ou auditam: dar `INSERT` a aplicacao deixava o caminho que serve
#: clientes publicar um texto juridico — a razao da `consent_texts`. A prova
#: **escreve-se pela aplicacao**, que serve o ecra de aceite, e passa pelo
#: *trigger* que exige a versao vigente; o lote **le-a** porque e ele que muda
#: `tenants.estado`, e o gate corre com os olhos de quem invoca. O `kamba_agr`
#: nao entra, pela razao do `PAPEIS_SEM_NADA_EM_PLATFORM`.
ESPERADO_POR_TABELA.update(
    {
        "contract_document": {
            "kamba_app": {"SELECT"},
            # `INSERT` por coluna, e por isso nao aparece aqui: esta em
            # `COLUNAS_POR_PAPEL`, sem o `publicado_em`.
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # KAM-651: so as funcoes da pagina dos gestores e do lote.
        "gestao_leituras": {
            "kamba_app": set(),
            "kamba_batch": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # KAM-652: so as funcoes da pagina dos gestores e do lote.
        "gestao_entradas": {
            "kamba_app": set(),
            "kamba_batch": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # KAM-654: so a porta das decisoes assinadas, e a leitura da auditoria.
        "gestao_assinaturas": {
            "kamba_app": set(),
            "kamba_batch": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # KAM-546: so o lote propoe; quem publica passa pela `contrato_publicar`.
        "contract_proposal": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT", "UPDATE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        # KAM-558: so as funcoes escrevem; a auditoria le.
        "destination_authorization": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "contract_acceptance": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O caso de onboarding e a verificacao K1 (KAM-087, revisao `0043`). Os
#: `UPDATE` sao **por coluna** e nao aparecem nesta matriz de tabela: o
#: `kamba_app` altera a `fase`, as `flags`, o `owner_active_seconds` e o
#: `preflight`; o `kamba_identity` passa as tres colunas cifradas e as duas de
#: pesquisa para a chave actual, e le do caso so essas e as que dizem de quem sao (KAM-577 e KAM-618); o lote altera a `fase`, as `flags`, o `preflight` e o
#: `activo_at`, e na verificacao o `resultado`, o `score`, as `flags` e o
#: `extraido_enc`. **Ninguem apaga**, e a aplicacao **nao alcanca** o
#: `kyc_check`: as marcas sao o motivo interno do criterio 7.
ESPERADO_POR_TABELA.update(
    {
        "onboarding_case": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "kyc_check": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O aviso ao dono de um registo e a chave com que uma pessoa abre um documento (KAM-531, revisao dos
#: documentos da loja). So o lote: escreve o aviso, gasta a chave e apaga os dois na purga. A chave escreve-a
#: so a `revisao_documentos_abrir`.
ESPERADO_POR_TABELA.update(
    {
        tabela: {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        }
        for tabela in ("onboarding_aviso", "kyc_acesso")
    }
)

#: A decisao de screening (KAM-088, revisao `0044`). **Append-only por
#: privilegio e por *trigger***: a aplicacao corre o `screen` e escreve, o
#: lote le para a re-analise do catalogo, a auditoria le, e ninguem altera
#: nem apaga. O recurso humano e uma linha nova.
ESPERADO_POR_TABELA.update(
    {
        "screening_decision": {
            "kamba_app": {"SELECT", "INSERT"},
            # KAM-202, criterio 6: a decisao humana grava-a o lote, e so ele
            # (*trigger* `screening_decision_humano_so_do_lote`).
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: A fila de revisao (KAM-089, revisao `0048`). **So o lote e a auditoria**: a
#: fila atravessa tenants e corre como `kamba_batch`, e o `kamba_app` nao tem
#: nada — o motivo interno e so do T&S, e um defeito no `onboarding-web` nao o
#: mostra ao dono. O caso tem `UPDATE` **por coluna** (ver `COLUNAS_POR_PAPEL`);
#: o registo de decisoes e *append-only* por privilegio e por *trigger*.
ESPERADO_POR_TABELA.update(
    {
        "review_case": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "review_decision_log": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os eventos do tenant (KAM-092). **Os gates so o lote os escreve**: sao a
#: condicao da activacao, e um contexto de tenant que os pusesse a verde
#: activava-se a si proprio — a aplicacao le-os (o painel do dono), e o
#: `UPDATE` do lote e por coluna (ver `COLUNAS_POR_PAPEL`). **O registo de
#: estados e append-only** por privilegio e por *trigger*: o lote escreve e le
#: pela `transition_tenant`, a auditoria le sob a `tenant_iso`, e a aplicacao
#: nao lhe chega.
ESPERADO_POR_TABELA.update(
    {
        "onboarding_gate": {
            "kamba_app": {"SELECT"},
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"SELECT", "INSERT", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "tenant_state_log": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: A ingestao do Catalogo AI (KAM-049, revisao do Catalogo AI). **So a
#: aplicacao**: o *pipeline* corre como `kamba_app`, com o contexto do tenant,
#: e le a tabela inteira mas insere e actualiza **por coluna** (ver
#: `COLUNAS_POR_PAPEL`) — por isso a matriz de tabela diz so `SELECT`. **Ninguem
#: apaga**: uma ingestao descarta-se pelo estado, e a purga da retencao e
#: trabalho de outro ticket. Nem o lote nem a auditoria a alcancam hoje.
ESPERADO_POR_TABELA.update(
    {
        "catalog_ingestions": {
            "kamba_app": {"SELECT"},
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O trabalho de imagem da Foto de produtos (KAM-120, revisao da Foto de
#: produtos). **So a aplicacao**, pela razao da ingestao: o trabalhador corre
#: como `kamba_app`, com o contexto do tenant, le a tabela inteira e insere e
#: actualiza **por coluna** (ver `COLUNAS_POR_PAPEL`). **Ninguem apaga**: o
#: original e a versao vivem no STO e expiram pelo `retain_until`, e a linha
#: sai com a relacao do tenant (KAM-071).
ESPERADO_POR_TABELA.update(
    {
        "image_jobs": {
            "kamba_app": {"SELECT"},
            # KAM-124: a consolidacao do custo de imagem le a tabela (revisao
            # do custo dos modulos). Leitura e mais nada.
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"SELECT", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: A resposta do AGR (KAM-224, revisao da resposta do AGR). **So a aplicacao**:
#: o AGR insere como `kamba_app`, e os dois consumidores (o `worker-canal` e o
#: lote do `onboarding-web`) leem e marcam a entrega, tambem como `kamba_app`
#: (ver `COLUNAS_POR_PAPEL`). So a purga apaga (KAM-564).
ESPERADO_POR_TABELA.update(
    {
        "agent_replies": {
            "kamba_app": {"SELECT"},
            # KAM-564 (`0199`): a purga aos 90 dias. Nunca o texto.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O social do dono (KAM-121). As tres tabelas sao **so da aplicacao**: o AGR
#: le, insere e muda por coluna como `kamba_app`; ninguem apaga (a purga e a
#: do encerramento). Ver `COLUNAS_POR_PAPEL`.
ESPERADO_POR_TABELA.update(
    {
        "brand_profile": {
            "kamba_app": {"SELECT"},
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "content_calendar": {
            "kamba_app": {"SELECT"},
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "content_items": {
            "kamba_app": {"SELECT"},
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O canal do dono pelo painel (KAM-223). A mensagem que entra no AGR e **so da
#: aplicacao**: o `onboarding-web` insere pela segunda ligacao dele, o CHR
#: insere a do WhatsApp (KAM-232) e o AGR le, todos como `kamba_app`; ninguem
#: muda nem apaga. A troca de telefone e
#: **so do `kamba_identity`**, que e o papel da `definir_dono`: a troca de
#: estado e a porta correm na mesma transaccao. Ver `COLUNAS_POR_PAPEL`.
ESPERADO_POR_TABELA.update(
    {
        "agent_messages": {
            "kamba_app": {"SELECT"},
            # KAM-564 (`0199`): a purga aos 90 dias. Nunca o texto.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "owner_phone_changes": {
            "kamba_app": set(),
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": {"SELECT"},
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: A visita a uma loja (KAM-677). Escrevem-na so as funcoes da consola; o recalculo e o painel leem por coluna se ha uma que valha, e
#: **ninguem a apaga**.
ESPERADO_POR_TABELA["store_visit"] = {
    "kamba_app": set(),
    "kamba_batch": set(),
    "kamba_resolver": set(),
    "kamba_identity": set(),
    "kamba_audit": set(),
    "kamba_agr": set(),
    "kamba_pay_hooks": set(),
    "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
    "public": set(),
}

#: O pedido do dono sem o telemovel (KAM-556). Quem o escreve sao as funcoes do portao; o `kamba_identity` le e muda por
#: coluna, e o lote so o apaga na purga.
ESPERADO_POR_TABELA["owner_recovery"] = {
    "kamba_app": set(),
    "kamba_batch": {"DELETE"},
    "kamba_resolver": set(),
    "kamba_identity": set(),
    "kamba_audit": set(),
    "kamba_agr": set(),
    "kamba_pay_hooks": set(),
    "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
    "public": set(),
}

#: A inscricao na base (KAM-236). As tres sao **da aplicacao**: o
#: `onboarding-web` le e escreve como `kamba_app`, com o `INSERT` e o `UPDATE`
#: por coluna no desafio e nas revogacoes (ver `COLUNAS_POR_PAPEL`), e
#: **ninguem da aplicacao apaga** (dicionario §2): o desafio marca-se usado, e
#: as revogacoes nao saem. Os contadores sao a excepcao do lote: o `INSERT` e de
#: tabela (a chave e o `ON CONFLICT`), e quem apaga as chaves paradas e o
#: executor da retencao, como `kamba_batch` (`CAMINHO_CONTADORES_DO_REGISTO`).
ESPERADO_POR_TABELA.update(
    {
        "onboarding_otp": {
            "kamba_app": {"SELECT"},
            # KAM-248 (decisao do fundador de 2026-12-09, P4 = A): a purga apaga.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "onboarding_contador": {
            "kamba_app": {"SELECT", "INSERT"},
            "kamba_batch": {"SELECT", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "painel_revogacao": {
            "kamba_app": {"SELECT"},
            # KAM-248 (decisao do fundador de 2026-12-09, P4 = A): a purga apaga.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: A idempotencia do painel (KAM-240). **Da aplicacao**: o `onboarding-web` le,
#: reserva e grava a resposta como `kamba_app`, por coluna (ver
#: `COLUNAS_POR_PAPEL`), e **nao apaga** (dicionario §2): uma chave vencida
#: reaproveita-se pelo `UPDATE`. Quem apaga as vencidas e o executor da
#: retencao, como `kamba_batch` (`CAMINHO_IDEMPOTENCIA_DO_PAINEL`).
ESPERADO_POR_TABELA.update(
    {
        "painel_idempotencia": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: As definicoes da loja (KAM-425). **Da aplicacao**, e so de acrescentar: le,
#: insere por coluna (ver `COLUNAS_POR_PAPEL`) e nao muda nem apaga. Quem apaga
#: e a purga do encerramento, como `kamba_batch`, que so le o `tenant_id`.
ESPERADO_POR_TABELA.update(
    {
        "tenant_settings": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: As zonas de entrega (KAM-396). **Da aplicacao**, por coluna: o COM le, cria e
#: altera como `kamba_app`. **Ninguem apaga**, nem o lote: ha encomendas que as
#: apontam, e a tabela e catalogo, como a `offer_terms`.
ESPERADO_POR_TABELA.update(
    {
        "delivery_zones": {
            "kamba_app": {"SELECT"},
            "kamba_batch": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os pontos de levantamento (KAM-397), com os privilegios da `delivery_zones`.
ESPERADO_POR_TABELA.update(
    {
        "pickup_points": {
            "kamba_app": {"SELECT"},
            "kamba_batch": set(),
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        }
    }
)

#: Os pontos de stock (KAM-391), com os privilegios da `pickup_points`. A quantidade de cada um so as
#: funcoes a escrevem; o reservado move-o o gatilho da reserva, com o papel de quem reserva ou liberta.
ESPERADO_POR_TABELA.update(
    {
        tabela: {
            "kamba_app": {"SELECT"},
            "kamba_batch": lote,
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        }
        for tabela, lote in (("stock_points", set()), ("stock_levels", {"SELECT"}))
    }
)

#: A fila de lembretes (KAM-438). **Da aplicacao**, por coluna: o COM marca e fecha
#: como `kamba_app`. O `kamba_batch` le quem venceu, e apaga no encerramento.
ESPERADO_POR_TABELA.update(
    {
        "reminders": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os pedidos da segunda pessoa (KAM-433). O painel (`kamba_identity`) le, e abre e cancela por
#: funcao. **O `kamba_app` nao tem nada**: so diz, por funcao, que contacto escreveu o codigo.
ESPERADO_POR_TABELA.update(
    {
        "payment_confirmer_requests": {
            "kamba_app": set(),
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": {"SELECT"},
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os dados bancarios por confirmar (KAM-402). O painel ve por coluna o que mostra, e **nao o resumo do
#: codigo**; escrever, so por funcao.
ESPERADO_POR_TABELA.update(
    {
        "payment_account_changes": {
            "kamba_app": set(),
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O que a operacao decidiu de um pagamento retido (KAM-433). O lote e a auditoria so leem:
#: escreve a `retido_decidir`, e ninguem muda nem apaga.
ESPERADO_POR_TABELA.update(
    {
        "retained_payment_reviews": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: As confirmacoes que a KAMBA parou (KAM-495). O lote e a auditoria so leem; o resto pergunta por
#: funcao se esta parada, e nao fica a saber porque.
ESPERADO_POR_TABELA.update(
    {
        "payment_confirmation_suspensions": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: A verificacao dos pagamentos (KAM-533): o lote le, e escreve por coluna. Quem viu uma anomalia entra
#: so pela `anomalia_marcar_vista`.
ESPERADO_POR_TABELA.update(
    {
        "payment_anomalies": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "payment_checks": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "payment_ledger_proofs": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os avisos guardados (KAM-475). **Da aplicacao**, por coluna. O `kamba_batch` so le o
#: `tenant_id` do `DELETE` da purga.
ESPERADO_POR_TABELA.update(
    {
        "held_notices": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os carrinhos guardados (KAM-393). **Da aplicacao**, por coluna: o COM guarda e fecha
#: como `kamba_app`, e nao apaga. O `kamba_batch` so le o `tenant_id` do `DELETE` da purga.
ESPERADO_POR_TABELA.update(
    {
        "saved_carts": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: As moradas de entrega (KAM-395). Escreve-as e apaga-as a identidade; a aplicacao le so o
#: que nao e cifra, por coluna, e o lote apaga as vencidas.
ESPERADO_POR_TABELA.update(
    {
        "delivery_addresses": {
            "kamba_app": set(),
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": {"SELECT", "DELETE"},
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: As devolucoes e o extracto (KAM-404). O COM le e escreve como `kamba_app`, por
#: coluna; a auditoria e o lote leem, como nas dos pagamentos. **Ninguem apaga**.
ESPERADO_POR_TABELA.update(
    {
        tabela: {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        }
        for tabela in ("refund_decisions", "bank_entries")
    }
)

#: A preparacao da encomenda (KAM-406). O COM le e escreve como `kamba_app`, por coluna; o
#: lote le, para o pacote do titular. **Ninguem apaga**: seguem o prazo fiscal da encomenda.
ESPERADO_POR_TABELA.update(
    {
        tabela: {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        }
        # KAM-399: os pedidos de cancelar uma encomenda paga seguem a mesma regra, e a entrega (KAM-408).
        for tabela in (
            "order_preparations", "order_preparation_log", "order_missing_items", "order_cancel_requests",
            "order_deliveries", "order_delivery_log",
            # KAM-411: o que a loja quer mudar numa encomenda, pela mesma regra.
            "order_corrections",
        )
    }
)

#: KAM-514: so o lote, que a escreve, a le e esquece o que ganhou dono. Nem o `kamba_app` le: diz que nomes ha no cofre.
ESPERADO_POR_TABELA.update(
    {
        "cofre_sem_dono": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT", "UPDATE", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        }
    }
)

#: As importacoes por CSV (KAM-390). **Da aplicacao**, por coluna: o COM cria,
#: avanca e fecha como `kamba_app`, e nao apaga. Quem apaga e a purga do
#: encerramento, como `kamba_batch`, que so le o `tenant_id`.
ESPERADO_POR_TABELA.update(
    {
        "catalog_imports": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: As provas do encerramento (KAM-248). **Da aplicacao**: o pedido de
#: encerramento emite e confere os dois desafios como `kamba_app`, por coluna (ver
#: `COLUNAS_POR_PAPEL`), e **nao apaga** (dicionario §2): marca o `usado_at`. Quem
#: apaga e a purga do encerramento, como `kamba_batch`, que so le o `tenant_id`.
ESPERADO_POR_TABELA.update(
    {
        "offboarding_prova": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O guia na base (KAM-239). **Da aplicacao e do lote**: o `onboarding-web` le
#: e escreve o estado do guia como `kamba_app`, com o `INSERT` e o `UPDATE` por
#: coluna (ver `COLUNAS_POR_PAPEL`), e o `onboarding-lote` le e muda so o estado,
#: como `kamba_batch`, na volta dos 30 minutos. **A aplicacao nao apaga** (§2): o
#: guia sai pela purga do encerramento, como `kamba_batch`, desde o KAM-248.
ESPERADO_POR_TABELA.update(
    {
        "onboarding_guia": {
            "kamba_app": {"SELECT"},
            # KAM-248 (decisao do fundador de 2026-12-09, P4 = A): a purga apaga.
            "kamba_batch": {"SELECT", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os pedidos de orcamento (KAM-123, revisao do Orcamento expresso). **So a
#: aplicacao**: o AGR corre como `kamba_app`, le, insere e actualiza por coluna
#: (ver `COLUNAS_POR_PAPEL`). **Ninguem apaga**: um pedido fecha-se pelo
#: `estado`.
ESPERADO_POR_TABELA.update(
    {
        "quote_requests": {
            "kamba_app": {"SELECT"},
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O registo da purga (KAM-071, revisao `0042`). **Append-only por privilegio,
#: e por mais nada**: o lote escreve e le, a auditoria le, e ninguem tem
#: `UPDATE` nem `DELETE` — nem o lote, que e quem purga e por isso o ultimo que
#: devia poder apagar a prova de que purgou. A aplicacao nao alcanca a tabela.
ESPERADO_POR_TABELA.update(
    {
        "purge_log": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os sinais e as sancoes de Trust & Safety (KAM-097, revisao de T&S).
#: *Append-only* por privilegio e por *trigger*: ninguem tem `UPDATE` nem
#: `DELETE`. O **lote** escreve e le tudo (a fila de revisao grava as sancoes
#: humanas; as varreduras gravam os sinais que atravessam tenants). A
#: **aplicacao** e o consumidor de eventos: insere, e le **por coluna** so o que
#: a escada precisa (ver `COLUNAS_POR_PAPEL`) — por isso a matriz de tabela diz
#: so `INSERT`. A auditoria le.
ESPERADO_POR_TABELA.update(
    {
        tabela: {
            "kamba_app": {"INSERT"},
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        }
        for tabela in ("ts_signal", "ts_sanction")
    }
)

#: O custo por modulo de entrada (KAM-124, revisao do custo dos modulos).
#:
#: * o **ledger** e so de acrescentar: o lote le e insere **por coluna** (ver
#:   `COLUNAS_POR_PAPEL`), pela funcao `module_cost_gravar`; a aplicacao le o seu
#:   tenant (a guarda de orcamento e o `get_usage`); **ninguem** actualiza nem
#:   apaga, e os gatilhos `ENABLE ALWAYS` recusam-no tambem ao dono;
#: * os **precos de teste** sao do lote, que os substitui inteiros (apaga e
#:   insere); a aplicacao nao os ve.
ESPERADO_POR_TABELA.update(
    {
        "module_cost_ledger": {
            "kamba_app": {"SELECT"},
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "module_test_prices": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O experimento dos modulos de entrada (KAM-127). As duas tabelas sao do lote,
#: so de acrescentar: `SELECT` e `INSERT`, e nenhum `UPDATE` nem `DELETE` — os
#: gatilhos `ENABLE ALWAYS` recusam-nos tambem ao dono. A aplicacao nao as ve.
ESPERADO_POR_TABELA.update(
    {
        tabela: {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        }
        for tabela in ("module_decisions", "module_experiment_exclusions")
    }
)

#: O billing da plataforma (KAM-059, revisao do billing). Quem escreve e o
#: `kamba_pay`, que nao aparece aqui: o papel do PAY declara-se de uma vez, no
#: `PRIVILEGIOS_DO_PAY` abaixo.
#:
#: * o **precario** so se acrescenta: o lote insere (com o actor da sessao, que
#:   o gatilho manda para o `audit_log`), a auditoria le, e ninguem actualiza
#:   nem apaga;
#: * a **subscricao** e do lote — e quem muda o plano, com os `entitlements` —, e
#:   a aplicacao e a auditoria leem sob a `tenant_iso`;
#: * o **ciclo**, a **sombra** e as **aprovacoes de ops**: a aplicacao e a
#:   auditoria leem, e o lote le e apaga (o semeador das baterias de isolamento
#:   e a retencao), sem escrever. Nenhum papel tem `UPDATE` na sombra nem nas
#:   aprovacoes: as duas sao *append-only* por privilegio.
def _billing(**por_papel: set[str]) -> dict[str, set[str]]:
    base = {
        "kamba_app": set(),
        "kamba_batch": set(),
        "kamba_resolver": set(),
        "kamba_identity": set(),
        "kamba_audit": set(),
        "kamba_agr": set(),
        "kamba_pay_hooks": set(),
        "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
        "public": set(),
    }
    base.update(por_papel)
    return base


ESPERADO_POR_TABELA.update(
    {
        # KAM-534: o painel mostra a base antes de haver mes aberto.
        "price_book": _billing(
            kamba_app={"SELECT"}, kamba_batch={"SELECT", "INSERT"}, kamba_audit={"SELECT"}
        ),
        "subscriptions": _billing(
            kamba_app={"SELECT"},
            kamba_batch={"SELECT", "INSERT", "UPDATE", "DELETE"},
            kamba_audit={"SELECT"},
        ),
        "billing_cycles": _billing(
            kamba_app={"SELECT"}, kamba_batch={"SELECT", "DELETE"}, kamba_audit={"SELECT"}
        ),
        # KAM-534: a loja, o billing, o lote e a auditoria leem o que a loja paga. So as funcoes da consola escrevem os
        # acordos, e so o `kamba_pay` (no `ESPERADO_DO_PAY`) as parcelas de um mes. A conta da KAMBA so a auditoria a le.
        "subscription_items": _billing(kamba_app={"SELECT"}, kamba_batch={"SELECT"}, kamba_audit={"SELECT"}),
        "billing_cycle_items": _billing(kamba_app={"SELECT"}, kamba_batch={"SELECT"}, kamba_audit={"SELECT"}),
        # KAM-605: escrevem-na so a funcao do dono e a da consola.
        "billing_payment_claims": _billing(kamba_app={"SELECT"}, kamba_batch={"SELECT"}, kamba_audit={"SELECT"}),
        "billing_account_changes": _billing(kamba_audit={"SELECT"}),
        "billing_checks": _billing(kamba_batch={"SELECT"}),
        "commission_accruals": _billing(
            kamba_app={"SELECT"}, kamba_batch={"SELECT", "DELETE"}, kamba_audit={"SELECT"}
        ),
        "billing_ops_approvals": _billing(
            kamba_app={"SELECT"}, kamba_batch={"SELECT", "DELETE"}, kamba_audit={"SELECT"}
        ),
    }
)

#: A lista de espera do limite de onboarding (KAM-095, revisao da lista de
#: espera). **So o lote e a auditoria**, pela razao da fila de revisao: a vaga e
#: a posicao sao contas sobre a fila inteira, que atravessa tenants, e correm
#: como `kamba_batch`; o `kamba_app` nao tem nada. A entrada tem `UPDATE` **por
#: coluna** (ver `COLUNAS_POR_PAPEL`), sem o `aprovado_em` nem o `tenant_id`.
#: **Ninguem apaga** nenhuma das duas: a desistencia e um estado. O limite
#: le-se pelo lote e pela auditoria, e muda-o o dono do esquema.
ESPERADO_POR_TABELA.update(
    {
        "waitlist_entry": {
            "kamba_app": set(),
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"SELECT", "INSERT", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
        "onboarding_capacity": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os passos da regua de cobranca (KAM-058, revisao da regua). **So o lote
#: escreve, e so `INSERT`** (desde o KAM-534, tambem se o aviso chegou ao dono): um passo e um facto, nao se edita nem se apaga, e a
#: unicidade `(billing_cycle_id, passo)` so vale se ninguem o reescrever. A
#: auditoria le. O `kamba_app` **nao tem nada**: o painel do dono nao mostra a
#: regua no Piloto, e um privilegio que ninguem usa e uma superficie. Entra na
#: matriz de coluna pela mesma razao: um `GRANT UPDATE (resultado)` ao lote
#: transformava um passo `cancelado` num `notificado` sem rasto.
ESPERADO_POR_TABELA.update(
    {
        "billing_dunning_steps": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: Os episodios de churn e de dormente (KAM-117, revisao dos KPIs de churn).
#: **So o lote escreve e a auditoria le**: o *job* corre como `kamba_batch` e a
#: T2 le os sinais pela auditoria; o `kamba_app` nao tem nada. O `UPDATE` e
#: **por coluna** (ver `COLUNAS_POR_PAPEL`): o fecho, o aviso e as duas marcas
#: do orcamento, e nunca o sinal, o tenant ou o instante da abertura. **Ninguem
#: apaga.**
ESPERADO_POR_TABELA.update(
    {
        "churn_signal_episode": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: As tentativas do teste ponta a ponta (KAM-094, revisao do catalogo minimo).
#: **A aplicacao abre e so o lote fecha**: o `kamba_app` tem `INSERT` **por
#: coluna** (o caso, o tenant e a janela; ver `COLUNAS_POR_PAPEL`), sem o
#: `resultado`, que nasce `pendente`; o `kamba_batch` tem `UPDATE` por coluna no
#: fecho, porque o mesmo passo marca o gate `e2e`, que so o lote escreve.
#: **Ninguem apaga**.
ESPERADO_POR_TABELA.update(
    {
        "onboarding_smoke": {
            "kamba_app": {"SELECT"},
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"SELECT", "DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O nivel de confianca (KAM-096, revisao da confianca gradual). **So o lote
#: escreve**, e o `UPDATE` e por coluna (ver `COLUNAS_POR_PAPEL`), sem o
#: `tenant_id` nem a `currency`. A **aplicacao** le por coluna so o tecto do seu
#: tenant — e o que o *trigger* `payment_charges_dentro_do_tecto` le quando ela
#: escreve uma cobranca —, e por isso a matriz de tabela lhe diz vazio. **Sem
#: `INSERT` nem `UPDATE` para a aplicacao**: o tenant nao muda o proprio tecto
#: por nenhuma via (criterio 7, adversarial f). Ninguem apaga.
ESPERADO_POR_TABELA.update(
    {
        "trust_level": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: As accoes sensiveis do dono (KAM-118, revisao do canal do dono). A
#: **aplicacao** cria a ficha e le-a; fecha-a por coluna (ver
#: `COLUNAS_POR_PAPEL`), so o desfecho. **Ninguem apaga**: uma ficha fecha-se
#: pelo `estado`. O `kamba_resolver` **nao lhe toca** — e o teste de isolamento
#: do bloco —, e o `kamba_audit` tambem nao: le o `audit_log` de quem executa a
#: accao.
ESPERADO_POR_TABELA.update(
    {
        "owner_actions": {
            "kamba_app": {"SELECT", "INSERT"},
            # KAM-233 (`0086`, decisao do fundador de 2026-11-21, Q3 = B): o
            # `DELETE` da purga do off-boarding.
            "kamba_batch": {"DELETE"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": set(),
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: As fases do off-boarding (KAM-098, revisao do off-boarding). **So o lote
#: escreve**: `INSERT`, e `UPDATE` por coluna (ver `COLUNAS_POR_PAPEL`), so do
#: `estado`, do `prazo_at` (a reabertura de um pedido cancelado) e do
#: `resultado` — o tenant e a fase de uma linha nao se reescrevem. A auditoria le.
#: O `kamba_app` **nao tem nada**: nao ha painel do encerramento. Ninguem apaga.
ESPERADO_POR_TABELA.update(
    {
        "offboarding_run": {
            "kamba_app": set(),
            "kamba_batch": {"SELECT", "INSERT"},
            "kamba_resolver": set(),
            "kamba_identity": set(),
            "kamba_audit": {"SELECT"},
            "kamba_agr": set(),
            "kamba_pay_hooks": set(),
            "kamba_migrator": set(PRIVILEGIOS_DE_TABELA),
            "public": set(),
        },
    }
)

#: O `kamba_pay` (KAM-197) em **todas** as tabelas, de uma vez e no fim.
#:
#: E o consumidor do PAY, e consumir pede tres tabelas e mais nenhuma: le o
#: envelope no `events_log` (o `SQL_ENVELOPE_DO_EVENTO` do trabalhador), grava
#: o recibo em `events_consumed` (que e a primeira camada da idempotencia) e
#: escreve na DLQ quando o efeito falha — com as tres colunas de leitura que o
#: `ON CONFLICT` do `paraDlq()` pede, no `COLUNAS_POR_PAPEL`. **Nada na
#: `refund_cases`**: abre-a pela porta `SECURITY DEFINER`, e o `EXECUTE` dela
#: mede-se em `tests_pagamentos/test_reembolsos_do_pay.py`, que afirma que o
#: `kamba_app` leva `42501`.
#:
#: **Uma compreensao no fim e nao uma linha por tabela**, pela razao do
#: `PAPEIS_SO_NAS_TABELAS_DE_PAGAMENTO`: o zero e a regra, e as tres excepcoes
#: escrevem-se aqui por extenso.
PRIVILEGIOS_DO_PAY = {
    "events_log": {"SELECT"},
    "events_consumed": {"SELECT", "INSERT"},
    "events_dlq": {"INSERT"},
    # KAM-059: o billing. Le o precario e as subscricoes de todos (a politica
    # `pay_billing_subscricoes`), abre ciclos e cobrancas sob a `tenant_iso`,
    # le o ledger (a sombra e o G8 de ops) e escreve a sombra e as aprovacoes.
    # O `UPDATE` do ciclo e **so** do `estado`, no `COLUNAS_POR_PAPEL`; e da
    # `payment_accounts` le **cinco** colunas, tambem la.
    "price_book": {"SELECT"},
    "subscriptions": {"SELECT"},
    "billing_cycles": {"SELECT", "INSERT"},
    # KAM-534: as parcelas de um mes, o que as decide, e a hora de cada tarefa.
    "billing_cycle_items": {"SELECT", "INSERT"},
    "subscription_items": {"SELECT"},
    "billing_checks": {"SELECT"},
    "commission_accruals": {"SELECT", "INSERT"},
    "billing_ops_approvals": {"SELECT", "INSERT"},
    "payment_charges": {"SELECT"},
    "payment_events": {"SELECT"},
}
ESPERADO_POR_TABELA = {
    tabela: dict(por_papel, kamba_pay=PRIVILEGIOS_DO_PAY.get(tabela, set()))
    for tabela, por_papel in ESPERADO_POR_TABELA.items()
}

#: O `kamba_breakglass` (KAM-259) em **todas** as tabelas: nada. Escreve as duas
#: accoes de *break-glass* pela porta `SECURITY DEFINER` da revisao `0093`, e o
#: `EXECUTE` dela mede-se em `test_breakglass.py`, que afirma tambem que ele nao
#: insere nem le o `audit_log` directamente. A forma e a do `kamba_pay`: uma
#: compreensao no fim, porque o zero e a regra.
ESPERADO_POR_TABELA = {
    tabela: dict(por_papel, kamba_breakglass=set())
    for tabela, por_papel in ESPERADO_POR_TABELA.items()
}

#: O `kamba_pay_encomendas` (KAM-288, decisao 1A do fundador de 2026-12-03) em
#: **todas** as tabelas. De tabela inteira, so o consumo do `order.created`,
#: igual ao do `kamba_pay`: o envelope no `events_log`, o recibo em
#: `events_consumed` e a DLQ. O resto e **por coluna**, no `COLUNAS_POR_PAPEL` —
#: a encomenda, a conta, o tecto, a cobranca e as quatro colunas do G7 do
#: ledger —, e e la que se ve o que **nao** esta: o `billing_cycle_id` no
#: `INSERT` da cobranca, o `webhook_token` da conta e qualquer escrita na
#: encomenda. A forma e a do `kamba_pay`: uma compreensao no fim, porque o zero e
#: a regra.
PRIVILEGIOS_DO_PAY_ENCOMENDAS = {
    "events_log": {"SELECT"},
    "events_consumed": {"SELECT", "INSERT"},
    "events_dlq": {"INSERT"},
    # KAM-343 (`0103`): emite o `payment.reference_failed` pelo `evt_emitir`, que
    # corre como quem chama — o que o `kamba_batch` recebeu na `0058`, sem ler o *outbox*.
    "events_outbox": {"INSERT"},
    "evt_agregado_seq": {"SELECT", "INSERT"},
}
ESPERADO_POR_TABELA = {
    tabela: dict(
        por_papel, kamba_pay_encomendas=PRIVILEGIOS_DO_PAY_ENCOMENDAS.get(tabela, set())
    )
    for tabela, por_papel in ESPERADO_POR_TABELA.items()
}

#: (papel, tabela, privilegio) -> colunas concedidas **por coluna** nas tabelas
#: da revisao 0003. O que nao esta aqui nao tem privilegio de coluna nenhum.
COLUNAS_POR_PAPEL = {
    # KAM-070: **duas** colunas, e os dois papeis que as tem concedidas tem a
    # mesma lista — o `kamba_app` fecha o pedido que recebeu, e o `kamba_batch`
    # varre prazos e aplica o escopo `dat`.
    #
    # O que fica **fora** e o que define o pedido, e cada uma por uma razao:
    # mudar o `tipo` de um pedido em curso e um pedido novo, mudar o
    # `contact_id` e dar os dados de um titular a outro, e o `prazo_interno_at`
    # tambem nao entra — um prazo legal que se pode empurrar nao e um prazo. O
    # `recebido_at` e quando chegou.
    #
    # E o que uma coluna a mais daria e a razao medida do KAM-015 com outro
    # nome: um `GRANT UPDATE (prazo_interno_at)` deixava quem corre o
    # varrimento adiar o prazo do pedido em vez de o cumprir, e o alerta dos 20
    # dias do criterio 8 nunca disparava. Nenhuma matriz de tabela ve isso — o
    # `has_table_privilege(..., 'UPDATE')` devolve `false` com ou sem o `GRANT`
    # por coluna.
    ("kamba_app", "dsar_requests", "UPDATE"): {"estado", "concluido_at", "copia_hash", "copia_em"},
    ("kamba_batch", "dsar_requests", "UPDATE"): {"estado", "concluido_at", "espera_motivo"},
    # KAM-054: tres colunas em cada uma das duas, e sao o ciclo de vida.
    #
    # No `payment_confirmers`, as que ficam **fora** sao o `tenant_id` e o
    # `contact_id` — a chave —, e isso e a propriedade: mover um confirmador
    # de tenant ou de contacto e reatribuir quem pode confirmar, e nao um
    # `UPDATE`. Retirar um funcionario e `ativo = false`.
    #
    # Na `refund_cases`, ficam fora o `tenant_id`, o `order_id`, o
    # `charge_id`, o `motivo`, o `valor_minor` e o `criado_at`: o montante e
    # a razao de um caso sao o que ele **e**, e a reescrita deles e a «abuso
    # de reembolso» da tabela do secao 9.
    ("kamba_batch", "payment_confirmers", "UPDATE"): {
        "papel", "pode_segunda_aprovacao", "ativo",
    },
    ("kamba_batch", "refund_cases", "UPDATE"): {
        "estado", "prova_ref", "fechado_at",
    },
    # KAM-118: mais o `papel` e o `papel_mudou_at`. O CHR decide a persona pelo
    # `papel`, e o portao das accoes sensiveis le o `papel_mudou_at` (o bloqueio
    # de 24 h depois de uma troca). Ler, e nada mais: o papel so muda pela
    # `definir_dono`, que o `kamba_app` nao executa.
    ("kamba_app", "contacts", "SELECT"): {
        "contact_id", "tenant_id", "criado_at", "erased_at", "merged_into", "merged_at",
        "papel", "papel_mudou_at",
    },
    # KAM-118: o `INSERT` e por coluna, e as duas que faltam sao a propriedade.
    # Um contacto nasce `cliente` pelo `DEFAULT`, e so a porta o promove.
    ("kamba_identity", "contacts", "INSERT"): {
        "contact_id", "tenant_id", "phone_hmac", "hmac_kid", "criado_at",
        "erased_at", "merged_into", "merged_at",
    },
    ("kamba_identity", "contacts", "UPDATE"): {
        "phone_hmac", "hmac_kid", "erased_at", "merged_into", "merged_at",
    },
    ("kamba_identity", "contact_endpoints", "UPDATE"): {
        "contact_id", "bsuid_hmac", "hmac_kid", "phone_enc", "dek_id",
        "recolhido_at", "expira_at",
    },
    # KAM-394 (revisao dos dados do cliente). O `kamba_app` ve que ha observacoes por prender e
    # prende-as a encomenda; a cifra e o estado nao os le.
    ("kamba_identity", "contact_details", "UPDATE"): {
        "contact_id", "estado", "valor_enc", "dek_id", "mudado_at",
    },
    ("kamba_app", "contact_details", "SELECT"): {
        "tenant_id", "contact_id", "campo", "order_id", "mudado_at",
    },
    ("kamba_app", "contact_details", "UPDATE"): {"order_id"},
    ("kamba_identity", "contact_deks", "UPDATE"): {
        "contact_id", "wrapped_dek", "kek_id", "destroyed_at",
    },
    ("kamba_identity", "hmac_key_versions", "UPDATE"): {"estado"},
    # KAM-005: o `evt_emitir` faz `ON CONFLICT ... DO UPDATE SET seq = seq + 1`,
    # e corre como quem chama. E o unico `UPDATE` de `kamba_app` nas tabelas de
    # eventos, e e **uma** coluna.
    ("kamba_app", "evt_agregado_seq", "UPDATE"): {"seq"},
    # KAM-092: o lote emite pelas portas do tenant, pela mesma razao.
    ("kamba_batch", "evt_agregado_seq", "UPDATE"): {"seq"},
    ("kamba_pay_encomendas", "evt_agregado_seq", "UPDATE"): {"seq"},
    # KAM-006: o `once(key, fn)` fecha a accao que ele proprio abriu, e so o
    # desfecho. Mudar `consumer`, `event_id` ou `accao` era reescrever a chave
    # de idempotencia de outra accao.
    ("kamba_app", "evt_acoes", "UPDATE"): {"estado", "resultado", "concluido_at"},
    # E a operacao fecha a entrada da DLQ, tambem so o desfecho: o envelope e o
    # erro sao o registo do que aconteceu, e nao se reescrevem.
    ("kamba_batch", "events_dlq", "UPDATE"): {"estado", "resolvido_at", "resolvido_por"},
    # KAM-012: a cabeca da cadeia avanca, e so o hash. Mudar o `tenant_id`
    # de uma cabeca era mudar de cadeia a meio; a `chave` e gerada e nem o
    # dono a escreve.
    # KAM-012: o `INSERT` e por coluna, e as tres que faltam sao a propriedade
    # — `criado_at`, `prev_hash` e `row_hash` sao do trigger, e quem insere nao
    # as escolhe.
    ("kamba_app", "audit_log", "INSERT"): {
        "tenant_id", "actor_type", "actor_id", "action", "entity", "entity_id",
        "turn_id", "payload_hash",
    },
    ("kamba_batch", "audit_log", "INSERT"): {
        "tenant_id", "actor_type", "actor_id", "action", "entity", "entity_id",
        "turn_id", "payload_hash",
    },
    # KAM-206 (revisao `0082`, decisao do fundador de 2026-11-20): o
    # `kamba_identity` escreve a linha `order.contact_view` na transaccao da
    # decifra, pelo `audit_append`. As mesmas oito, e sem `SELECT`.
    ("kamba_identity", "audit_log", "INSERT"): {
        "tenant_id", "actor_type", "actor_id", "action", "entity", "entity_id",
        "turn_id", "payload_hash",
    },
    # KAM-090: o lote publica as versoes **sem** o `publicado_em` nem o
    # `document_id`. A data de publicacao e a omissao `now()`, e e isso que da
    # dentes ao `contract_document_sem_retroactivo_ck`: com a coluna concedida,
    # o lote publicava hoje um DPA que «vigorava» ha um ano — medido pela
    # revisao adversarial.
    ("kamba_batch", "contract_document", "INSERT"): {
        "tipo", "versao", "sha256", "conteudo", "vigente_desde",
    },
    # KAM-028: as dezoito colunas que quem invoca escreve — todas menos o `id`
    # (identidade) e o `ts` (`DEFAULT now()`). O `ts` fica de fora mesmo com o
    # `DEFAULT` a reescreve-lo na mesma: uma coluna que nenhum chamador pode
    # escrever e uma coluna que nenhum chamador tenta escrever, e o instante de
    # uma linha de auditoria nao e do chamador.
    ("kamba_app", "tool_audit", "INSERT"): {
        "tenant_id", "contact_id", "conversation_id", "turn_id", "run_id",
        "vertical", "graph_version", "tool", "tool_version", "klass",
        "args_hash", "args_redacted", "idempotency_key", "status", "error_code",
        "result_hash", "fact_ids", "latency_ms",
    },
    # KAM-006: tres colunas, e nenhuma por gosto. O `ON CONFLICT (consumer,
    # event_id) WHERE estado = 'aberta'` do `paraDlq()` precisa dos dois
    # elementos de inferencia **e** do predicado para o PostgreSQL achar o
    # indice parcial, e as tres entram na verificacao de privilegios como
    # leitura — medido contra o PG 18.6, com `SELECT (estado)` sozinho a nao
    # chegar. O `id` continua fechado, que e a propriedade que importa: a RLS
    # ja limita este papel as linhas do seu tenant, e o que uma sequencia
    # revelaria e o volume do vizinho.
    ("kamba_app", "events_dlq", "SELECT"): {"consumer", "event_id", "estado"},
    # KAM-197: o consumidor do PAY escreve na DLQ pelo mesmo `paraDlq()`, e
    # precisa das mesmas tres colunas e de nenhuma outra.
    ("kamba_pay", "events_dlq", "SELECT"): {"consumer", "event_id", "estado"},
    # KAM-288: o servico de pagamentos consome pelo mesmo trabalhador.
    ("kamba_pay_encomendas", "events_dlq", "SELECT"): {"consumer", "event_id", "estado"},
    # KAM-013: uma coluna, e e a unica que o *worker* escreve depois de
    # inserir. Mudar `kind` ou `event_key` era reescrever a chave de
    # deduplicacao de um evento que ja passou — isto e, fazer com que ele
    # volte a passar. E o `processado_at` existe por causa da janela entre
    # registar e encaminhar: ver `packages/core-ts/src/entrada/registo.ts`.
    ("kamba_app", "inbound_events", "UPDATE"): {"processado_at"},
    # KAM-013: duas colunas, e nao e uma concessao — e o que o
    # `ON CONFLICT (kind, event_key)` do `SQL_QUARENTENA` exige. O PostgreSQL
    # trata os elementos da clausula de inferencia como leitura, e sem eles a
    # insercao falha com 42501 (medido: a quarentena ficava a zero). E a mesma
    # licao do `events_dlq` acima. **O `payload` continua fechado**, que e a
    # propriedade que importa: e a coluna que pode levar telefone e texto.
    ("kamba_app", "unrouted_events", "SELECT"): {"kind", "event_key"},
    # KAM-014 e KAM-018: **quatro** colunas, e eram duas. As duas da `0009` sao
    # as que o CHR escreve em cada entrada — a janela de 24 h abre-se com a
    # mensagem que chega. As outras duas chegam com a revisao `0016`, e sao as
    # que a maquina de modos escreve: a `0009` deixou-as de fora de proposito
    # («as transicoes sao KAM-018, e e esse ticket que pede o privilegio»), e o
    # protocolo que ela exigia existe agora (`docs/modos-conversa.md`).
    #
    # **As quatro que continuam fora sao o que importa**: `id`, `tenant_id`,
    # `contact_id` e `channel_id`. Alterar qualquer uma por esta via e
    # reescrever a identidade da conversa — mover uma conversa de contacto e de
    # canal —, e quem a reaponta numa fusao e o `kamba_identity`, dentro da
    # transaccao da fusao.
    ("kamba_app", "conversations", "UPDATE"): {
        "mode",
        "last_human_activity_at",
        "last_inbound_at",
        "window_expires_at",
        # KAM-202: o sinal do teste, que o CHR grava.
        "teste_recebido_at",
        # KAM-416: o passo da venda, que o AGR grava no fim do turno.
        "estado_da_venda",
        "venda_order_id",
        # KAM-620: a escolha de continuar com o assistente, que o CHR grava.
        "assistente_escolhido_at",
    },
    # KAM-202: a `v_draft_metrics` e `security_invoker` e passou a excluir a
    # conversa de teste; quem a le como auditoria precisa destas tres, e so
    # destas.
    ("kamba_audit", "conversations", "SELECT"): {"tenant_id", "contact_id", "is_test"},
    # KAM-015. Cinco colunas, e sao as que o ciclo de vida muda depois de a
    # linha existir. **O que nao esta aqui e o que importa**: `tenant_id`,
    # `channel_id`, `contact_id`, `conversation_id`, `idempotency_key`, `kind`,
    # `template_name` e `created_at`. Reescrever a `idempotency_key` de uma
    # linha que passou e faze-la voltar a passar — a mesma frase que a `0008`
    # escreveu para o `kind`/`event_key` — e mudar o `kind` depois do envio e
    # reescrever quanto a mensagem custou.
    ("kamba_app", "outbound_messages", "UPDATE"): {
        "state",
        "wamid",
        "pricing",
        "error_code",
        "delivered_at",
    },
    # KAM-015. Seis, e todas vem de **fora**: os tres webhooks de template
    # escrevem `status`, `category` e `quality`; o `meta_template_id` chega na
    # submissao; o `bloqueado_em` e a regra de bloqueio do criterio 9; e o
    # `updated_at` acompanha os outros. **Sem `tenant_id`, `name`, `lang` nem
    # `body_hash`**: os tres primeiros sao a chave primaria — altera-los e fazer
    # o template ser outro — e o `body_hash` e o que permite dizer «o corpo
    # aprovado nao e o corpo que estamos a enviar».
    ("kamba_app", "message_templates", "UPDATE"): {
        # KAM-550: o motivo de uma recusa chega nos avisos da Meta. A conta e a hora da tentativa sao do lote.
        "motivo",
        "status",
        "category",
        "quality",
        "meta_template_id",
        "bloqueado_em",
        "updated_at",
    },
    # KAM-019. Quatro colunas na passagem, e sao as que o ciclo de vida muda
    # depois de a linha existir. **O que nao esta aqui e o que importa**: o
    # `handoff_id` (reescrever a chave de idempotencia de uma passagem que
    # abriu e faze-la voltar a abrir), o `tenant_id`, o `conversation_id`, o
    # `motivo` — mudar o motivo depois de alguem ter sido chamado e reescrever
    # porque e que foi — e o `opened_at`.
    ("kamba_app", "handoffs", "UPDATE"): {
        "status",
        # KAM-476: escrevem-se ao degradar, e largam-se depois de o cliente ser avisado.
        "mensagem",
        "event_id",
        "external_id",
        "resumed_at",
        "resolver",
    },
    # KAM-019: **nenhuma**, e a entrada fica aqui a dizer isso em vez de
    # desaparecer. A primeira versao da `0011` concedia `UPDATE (inbox_id,
    # bot_id, token_ref, updated_at)`, justificado por o `ensureAccount` «repor»
    # uma conta em falta (`docs/tecnica/01` §11.5) — e a revisao adversarial
    # mediu que esse caminho **nao existe**: o `ensureAccount` faz SELECT,
    # criarConta e INSERT. Era um privilegio de escrita aberto para um caminho
    # inexistente, que e o que a `0009` recusou por escrito. O conjunto vazio
    # afirma a ausencia: se alguem voltar a conceder, este teste falha.
    ("kamba_app", "handoff_accounts", "UPDATE"): set(),
    # KAM-020: **seis** na midia, e a primeira versao tinha sete. A revisao
    # adversarial apanhou a setima: a `classe` **nao** e escrita pelo modulo —
    # ela deriva do `wa_type` na reserva e nao muda —, e conceder `UPDATE` sobre
    # ela permitia reclassificar um objecto, que muda a coluna de que depende a
    # politica de retencao do KAM-071. Era um privilegio sem chamador, o critério
    # pelo qual a `0011` deixou a sua lista vazia. O
    # `asset_id`, o `tenant_id`, o `wamid` e o `media_id` **nao** estao: sao a
    # identidade da linha, e uma identidade que se reescreve nao e identidade —
    # alem de que reescrever o `wamid` ou o `media_id` furava a
    # `media_assets_origem_uq`, que e a idempotencia do criterio 2. O
    # `contact_id` e o `conversation_id` tambem nao: a mensagem veio de uma
    # conversa e nao muda de conversa, e deixa-los alteraveis permitia mover um
    # objecto de midia para outra conversa do **mesmo** tenant, que a FK nao
    # impede e que ninguem precisa.
    # KAM-021. **Conjunto vazio, e e uma afirmacao e nao uma omissao:** a
    # `0014` nao concede `UPDATE` nenhum em `channel_quality_log` a
    # `kamba_app`. E a mesma forma que a `0011` usou para a
    # `handoff_accounts`, e o que ela prova e mais forte do que uma politica:
    # o privilegio **nem existe**, pelo que nao depende de a RLS estar certa.
    ("kamba_app", "channel_quality_log", "UPDATE"): set(),
    # KAM-022. **Dois conjuntos vazios, e sao o criterio 6 escrito em
    # privilegios:** a `0015` nao concede `UPDATE` nenhum nas duas tabelas a
    # `kamba_app`. Na `consent_event` porque uma prova append-only que se possa
    # corrigir nao e prova; na `consent_texts` porque editar o texto de uma
    # versao ja mostrada era reescrever o que um cliente viu — e a `hash` da
    # linha existe exactamente para se poder dizer que isso nao aconteceu.
    ("kamba_app", "consent_event", "UPDATE"): set(),
    ("kamba_app", "consent_texts", "UPDATE"): set(),
    # KAM-016. **Conjunto vazio, e e o desenho do ticket em privilegios:** a
    # `0017` nao concede `UPDATE` nenhum a `kamba_app`. Quem escreve esta tabela
    # e o `kamba_batch`, e nao e precaucao — sao tres consequencias medidas: o
    # contador `es_onboardings_7d` **atravessa tenants** e so corre com
    # `BYPASSRLS`; a compensacao do criterio 7 **apaga** a linha de
    # `tenant_channels` que o passo anterior criou, e `kamba_app` nao tem
    # `DELETE` em tabela nenhuma desde a `0001`; e o que protege a escrita passa
    # a ser a falta de privilegio, que e mais forte do que a politica recusar.
    ("kamba_app", "channel_onboarding", "UPDATE"): set(),
    # KAM-017. **Todas as colunas de estado, e nenhuma das tres chaves.** O
    # `id`, o `tenant_id` e o `channel_id` ficam de fora pela razao de sempre:
    # mover uma coexistencia de canal ou de tenant era entregar o estado de
    # sincronizacao de um negocio a outro, e a unicidade
    # `(tenant_id, channel_id)` deixava de significar o que significa. O
    # `criado_at` tambem: e registo.
    ("kamba_app", "channel_coexistence", "UPDATE"): {
        "estado",
        "passos_feitos",
        "iniciado_em",
        "prazo_em",
        "alertado_em",
        "concluido_em",
        "contactos_vistos",
        "mensagens_vistas",
        "meta_error_code",
        "ultimo_echo_em",
        "avisado_em",
        "motivo_desligamento",
        "desligado_em",
        "actualizado_at",
    },
    # KAM-115. **O desfecho, e nada mais.** Nem a `chave`, nem o `gatilho`, nem
    # o `episodio`, nem o `lembrete`, nem o `canal`: mover qualquer um deles era
    # fazer um aviso passar por outro, e a
    # `owner_notices_idempotencia_uq (tenant_id, chave, lembrete, canal)`
    # deixava de significar o que significa — o mesmo evento voltava a ser
    # avisado por se lhe ter mudado uma coluna da chave. O `criado_at` fica de
    # fora porque e registo, e e dele que os dois limites do criterio 4 contam.
    ("kamba_app", "owner_notices", "UPDATE"): {
        "estado",
        "entregue_at",
        "falha_motivo",
        "tentativas",
        "actualizado_at",
    },
    # KAM-115. O `endereco_enc` **esta aqui** e o `canal` nao: trocar o endereco
    # e o que o dono faz quando muda de e-mail (o KAM-086 escreve-o por este
    # papel), e trocar o canal era transformar um e-mail num painel — que nao
    # tem endereco. A verificacao e a invalidacao sao as duas escritas deste
    # ticket, e as duas sao colunas desta lista.
    ("kamba_app", "owner_contacts", "UPDATE"): {
        "endereco_enc",
        "verificado_at",
        "confirmacao_hash",
        "confirmacao_expira_em",
        # KAM-483 (0132): as tentativas do codigo do SMS.
        "confirmacao_tentativas",
        "invalido_at",
        "motivo_invalido",
        "actualizado_at",
    },
    ("kamba_app", "media_assets", "UPDATE"): {
        "content_type",
        "size",
        "sha256",
        "storage_ref",
        "estado",
        "retain_until",
    },
    # KAM-384 (revisao da midia na identidade): o apagamento acaba o prazo, e a fusao muda o
    # contacto. Sem `storage_ref`, `wamid` nem `media_id`, que ela nao precisa de ler.
    ("kamba_identity", "media_assets", "SELECT"): {"tenant_id", "contact_id", "retain_until"},
    ("kamba_identity", "media_assets", "UPDATE"): {"contact_id", "retain_until"},
    # KAM-014, e e tudo o que o gancho de fusao do KAM-008 precisa: le para
    # encontrar a colisao (o contacto que fica ja tem conversa neste canal?) e
    # para dobrar os tempos, e escreve o `contact_id` e os tres tempos. **Sem
    # `mode`**: uma fusao de contactos nao muda quem tem a palavra numa
    # conversa.
    ("kamba_identity", "conversations", "SELECT"): {
        "id", "tenant_id", "contact_id", "channel_id",
        "last_inbound_at", "window_expires_at", "last_human_activity_at",
    },
    ("kamba_identity", "conversations", "UPDATE"): {
        "contact_id", "last_inbound_at", "window_expires_at", "last_human_activity_at",
    },
    # KAM-029: as duas metades do protocolo do §6.3, e as duas sao **listas
    # exactas** por uma razao que o KAM-015 mediu e esta no
    # `TABELAS_COM_MATRIZ_DE_COLUNA`.
    #
    # No `INSERT` nao entra o `estado` — vem da omissao, `em_curso` — nem o
    # `created_at`: e por ele que a retencao apaga, e um chamador que o
    # escolhesse escolhia quando e que a sua reserva deixava de existir.
    #
    # No `UPDATE` so entram o desfecho e o resultado. **O `args_hash` nao, e e
    # a linha que importa deste ticket**: e a coluna que a recusa do criterio 3
    # compara, e quem a pudesse reescrever contornava a recusa que ela existe
    # para accionar. A `key` tambem nao: e a chave primaria, e reescreve-la era
    # transferir uma reserva de um carrinho para outro.
    ("kamba_app", "tool_idempotency", "INSERT"): {
        "key", "tenant_id", "tool", "args_hash",
    },
    ("kamba_app", "tool_idempotency", "UPDATE"): {"estado", "result"},
    # KAM-028, declarada pelo KAM-029 (divida 111). As **dezoito** colunas do
    # `COLUNAS_ESCRITAS_PELO_CHAMADOR` da revisao `0021`, e a lista e exacta: o
    # que importa aqui e o que **nao** esta nela — o `id` e o `ts`, que sao a
    # ordem e o instante da linha de auditoria, e nenhum dos dois e do chamador.
    #
    # **Nao ha `UPDATE` nem `DELETE` nenhum**, de ninguem, e a ausencia e a
    # afirmacao: a tabela e *append-only*, e quem o impoe sao as tres camadas da
    # `0021` (o `REVOKE`, o *trigger* e o `ENABLE ALWAYS`). Esta lista prende a
    # quarta coisa que elas nao veem, que e um privilegio de **coluna** a mais.
    ("kamba_app", "tool_audit", "INSERT"): {
        "tenant_id", "contact_id", "conversation_id", "turn_id", "run_id",
        "vertical", "graph_version", "tool", "tool_version", "klass",
        "args_hash", "args_redacted", "idempotency_key", "status", "error_code",
        "result_hash", "fact_ids", "latency_ms",
    },
    # KAM-030. As **catorze** colunas do `COLUNAS_DO_CHAMADOR` da revisao
    # `0023`, pela mesma razao com que a linha acima entrou: a
    # `dat.llm_call_log` tem `INSERT` **por coluna** e uma coluna a mais naquele
    # `GRANT` era invisivel em qualquer matriz de tabela. Foi o `fix` do
    # KAM-029 que fechou a divida 111 a declarar a vizinha, e esta tem a mesma
    # forma: declarar so uma delas era deixar a outra com o mesmo buraco.
    #
    # O que a lista prende e o que **nao** esta nela: o `id` e o `ts`. Um
    # `GRANT INSERT (ts)` punha o chamador a escolher o instante da sua propria
    # linha de custo — e com ele podia escrever uma chamada de hoje numa
    # particao de outro mes, o que faz o somatorio por *tenant* e a
    # `v_transfer_audit` do KAM-069 olharem para o sitio errado. Um
    # `GRANT INSERT (id)` deixava-o escolher a ordem.
    #
    # **Nao ha `UPDATE` nem `DELETE` nenhum, de ninguem**, e a ausencia e a
    # afirmacao: a tabela e *append-only*.
    ("kamba_app", "llm_call_log", "INSERT"): {
        "tenant_id", "trace_id", "vertical", "no_grafo", "papel",
        "graph_version", "modelo", "fornecedor", "tokens_in", "tokens_out",
        "tokens_cache", "custo_usd", "latencia_ms", "resultado",
    },
    # KAM-047: o `UPDATE` da aplicacao em `servicos.bookings` e **tres colunas**,
    # e o que fica de fora e a afirmacao. Nao inclui `tenant_id`, `contact_id`,
    # `service_id`, `resource_id`, `slot_id` nem `hold_id`: mudar qualquer um
    # deles era transformar a marcacao de um contacto na marcacao de outro, ou
    # reescrever a chave de idempotencia de uma confirmacao alheia. Nao inclui o
    # `inicio_at`/`fim_at`, e essa e a que importa mais — remarcar **e** cancelar
    # mais inserir, e um `UPDATE` do intervalo movia a linha de um intervalo para
    # outro sem passar pela restricao de exclusao do novo, que e precisamente a
    # barreira do criterio 1. Nao inclui o `criado_at`, que e historico.
    ("kamba_app", "bookings", "UPDATE"): {"estado", "hold_expires_at", "version"},
    # KAM-091: as **seis** colunas do `UPDATE_DA_APP` da revisao `0034`, e o que
    # fica de fora e a afirmacao. Nao inclui o `onboarding_id` nem o `step`, que
    # sao a chave primaria — mudar um deles era transformar o passo de um caso
    # no passo de outro, e o `abrir` reabre o par que ja existe em vez de o
    # mover. Nao inclui o `tenant_id`: ele e **pre-alocado** e nao tem FK para
    # `tenants`, pelo que nada no catalogo apanharia uma linha movida para outro
    # tenant — e com `WITH CHECK (tenant_id = app.tenant_id)` a `tenant_iso`
    # recusa escrever para fora, mas nao recusa reescrever a coluna com o
    # proprio valor de outro caso. Nao inclui o `criado_at`, que e historico.
    ("kamba_app", "provisioning_step", "UPDATE"): {
        "status",
        "attempt",
        "external_id",
        "error_code",
        "status_de_espera",
        "atualizado_at",
    },
    # KAM-049 (revisao do Catalogo AI): o `INSERT` da aplicacao e so a
    # identidade da foto — uma linha nasce `recebida`, e um `INSERT (estado)`
    # deixava-a nascer `publicada` sem confirmacao. O `UPDATE` e o resto, **menos
    # a identidade** (`id`, `tenant_id`, `media_ref`, `media_id_meta`), o
    # `criado_at` e **a `versao` e o `atualizado_at`, que sao do *trigger***: a
    # versao e o que o repositorio compara para nao perder uma escrita, e uma
    # aplicacao que a pudesse escrever podia repeti-la.
    ("kamba_app", "catalog_ingestions", "INSERT"): {
        "id", "tenant_id", "media_ref", "media_id_meta", "phash",
    },
    # KAM-097: a varredura da foto repetida le tres colunas da ingestao, e so
    # elas — o `extraido` e os media ficam fora do lote.
    # KAM-127: e o experimento dos modulos le mais duas — o `estado` e o
    # `confirmado_at` —, o produto publicado e quando, que e o resultado de valor
    # do `catalogo`. Continua sem o `extraido`, sem os media e sem o sku.
    ("kamba_batch", "catalog_ingestions", "SELECT"): {
        "id", "tenant_id", "phash", "estado", "confirmado_at",
    },
    # KAM-233 (`0086`): a purga do off-boarding le das operacionais so o
    # `tenant_id` do `DELETE ... WHERE tenant_id = %s`. O `BYPASSRLS` do lote
    # nao lhe da a marca, o pedido, o conteudo nem as accoes do dono.
    ("kamba_batch", "owner_actions", "SELECT"): {"tenant_id"},
    ("kamba_batch", "owner_phone_changes", "SELECT"): {"tenant_id"},
    ("kamba_batch", "quote_requests", "SELECT"): {"tenant_id", "contact_id", "conversation_id"},
    ("kamba_batch", "brand_profile", "SELECT"): {"tenant_id"},
    ("kamba_batch", "content_calendar", "SELECT"): {"tenant_id"},
    ("kamba_batch", "content_items", "SELECT"): {"tenant_id"},
    # KAM-248 (`0101`): a purga do encerramento le das provas, do desafio do OTP
    # e das revogacoes so o `tenant_id`. O guia nao entra: o lote ja o le inteiro.
    ("kamba_batch", "offboarding_prova", "SELECT"): {"tenant_id"},
    # KAM-390 (revisao do stock do dono). O ficheiro, as opcoes e quem o carregou
    # fixam-se ao inserir; a aplicacao so avanca a marca, as contagens e o fim.
    ("kamba_batch", "catalog_imports", "SELECT"): {"tenant_id"},
    ("kamba_app", "catalog_imports", "INSERT"): {
        "tenant_id", "ficheiro_sha256", "publicar", "confirmar_variacao",
        "linhas", "total", "relatorio", "criado_por",
    },
    ("kamba_app", "catalog_imports", "UPDATE"): {
        "linhas", "proxima", "criadas", "actualizadas", "iguais", "por_publicar",
        "relatorio", "estado", "atualizado_at", "concluida_at",
    },
    # KAM-537 (`0218`): e quando o dono entrou com o codigo, para nao fechar o registo de quem voltou. Nunca o HMAC.
    ("kamba_batch", "onboarding_otp", "SELECT"): {"tenant_id", "onboarding_id", "usado_at", "expira_at"},
    ("kamba_batch", "painel_revogacao", "SELECT"): {"tenant_id"},
    # KAM-396 (revisao das zonas de entrega). A moeda e os instantes sao da base, e
    # a zona nao muda de loja nem de `id`.
    ("kamba_app", "delivery_zones", "INSERT"): {
        "tenant_id", "nome", "provincia", "municipio", "bairros", "preco_minor", "activa",
        "actor_type", "actor_id",
    },
    ("kamba_app", "delivery_zones", "UPDATE"): {
        "nome", "provincia", "municipio", "bairros", "preco_minor", "activa",
        "actor_type", "actor_id",
    },
    # KAM-397 (revisao dos pontos de levantamento). Os instantes e a versao sao da base.
    # A purga do encerramento limpa o ponto, e nao o apaga.
    ("kamba_batch", "pickup_points", "SELECT"): {"tenant_id", "id", "activo"},
    ("kamba_batch", "pickup_points", "UPDATE"): {
        "endereco", "contacto_publico", "activo", "actor_type", "actor_id",
    },
    ("kamba_app", "pickup_points", "INSERT"): {
        "tenant_id", "nome", "endereco", "contacto_publico", "horario", "dias_marcados", "preparacao_min", "activo",
        "actor_type", "actor_id",
    },
    ("kamba_app", "pickup_points", "UPDATE"): {
        "nome", "endereco", "contacto_publico", "horario", "dias_marcados", "preparacao_min", "activo",
        "actor_type", "actor_id",
    },
    # KAM-391 (revisao dos pontos de stock). A versao e da base, e a quantidade das funcoes.
    ("kamba_app", "stock_points", "INSERT"): {
        "tenant_id", "nome", "levantamento_ponto_id", "activo", "actor_type", "actor_id",
    },
    ("kamba_app", "stock_points", "UPDATE"): {
        "nome", "levantamento_ponto_id", "activo", "actor_type", "actor_id",
    },
    ("kamba_app", "stock_levels", "UPDATE"): {"reservada", "atualizado_at"},
    ("kamba_batch", "stock_levels", "UPDATE"): {"reservada", "atualizado_at"},
    # KAM-404 (revisao das devolucoes e do extracto). A decisao nao se altera, e da entrada
    # so muda a associacao: o dia, o valor e a referencia sao o que o banco disse.
    ("kamba_app", "refund_decisions", "INSERT"): {
        "tenant_id", "refund_case_id", "desfecho", "motivo_da_falha", "prova_ref", "actor_type", "actor_id",
    },
    ("kamba_app", "bank_entries", "INSERT"): {
        "tenant_id", "data_movimento", "valor_minor", "referencia", "ordem", "origem", "actor_type", "actor_id",
    },
    ("kamba_app", "bank_entries", "UPDATE"): {
        "estado", "order_id", "pedido_evento_id", "abriu_caso", "actor_type", "actor_id",
    },
    # KAM-438 (revisao da fila de lembretes). O que se lembra e a quem nao muda
    # depois de marcado; o lote le o que precisa para achar os vencidos.
    ("kamba_app", "reminders", "INSERT"): {
        "tenant_id", "contact_id", "tipo", "referencia_id", "enviar_at", "proxima_at", "validade_ate",
    },
    ("kamba_app", "reminders", "UPDATE"): {
        "enviar_at", "proxima_at", "validade_ate", "estado", "motivo", "chave", "tratado_at", "atualizado_at",
    },
    ("kamba_batch", "reminders", "SELECT"): {
        "contact_id",
        "reminder_id", "tenant_id", "tipo", "referencia_id", "estado", "proxima_at",
    },
    # KAM-433 (revisao da segunda pessoa). O painel so le: com `INSERT` ou `UPDATE` nos pedidos
    # escolhia o prazo e o estado, e na `payment_confirmers` registava sem espera.
    ("kamba_batch", "payment_confirmer_requests", "SELECT"): {"id", "tenant_id", "estado", "prazo"},
    ("kamba_batch", "payment_confirmer_requests", "UPDATE"): {"estado", "decidido_at"},
    ("kamba_identity", "payment_confirmers", "SELECT"): {
        "tenant_id", "contact_id", "papel", "pode_segunda_aprovacao", "ativo", "criado_at",
    },
    # KAM-402 (revisao do comprovativo de transferencia).
    ("kamba_batch", "payment_account_changes", "SELECT"): {"id", "tenant_id"},
    ("kamba_identity", "payment_account_changes", "SELECT"): {"id", "tenant_id", "iban", "prazo", "sms_prazo", "aplicado_at"},
    ("kamba_identity", "payment_accounts", "SELECT"): {
        "tenant_id", "provider", "estado", "banco", "titular", "iban",
        # KAM-595 (0206): se a conta diz para onde transferir.
        "com_instrucoes",
    },
    # KAM-393 (revisao dos carrinhos guardados). De quem e o carrinho nao muda.
    ("kamba_app", "saved_carts", "INSERT"): {
        "tenant_id", "contact_id", "draft_id", "linhas", "total_minor", "expira_at",
    },
    ("kamba_app", "saved_carts", "UPDATE"): {
        "draft_id", "linhas", "total_minor", "expira_at", "mexido_at", "estado", "order_id", "fechado_at",
    },
    # KAM-412: o que os indicadores contam. Nem o `order_id`, nem o total.
    ("kamba_batch", "saved_carts", "SELECT"): {
        "tenant_id", "contact_id", "linhas", "estado", "criado_at", "mexido_at", "expira_at",
    },
    # KAM-412: quem escreveu e quando. **Nunca o `texto`.**
    ("kamba_batch", "agent_messages", "SELECT"): {"tenant_id", "contact_id", "conversation_id", "canal", "criado_at"},
    # KAM-564: so o predicado da purga. **Nunca o `texto`.**
    ("kamba_batch", "agent_replies", "SELECT"): {"tenant_id", "contact_id", "conversation_id", "criado_at"},
    # KAM-412: conta uma vez, e soma. O `vezes` de uma linha nova e sempre um.
    ("kamba_app", "procura_dia", "INSERT"): {"tenant_id", "dia", "tipo", "chave"},
    ("kamba_app", "procura_dia", "UPDATE"): {"vezes"},
    # KAM-533 (revisao da verificacao dos pagamentos). O lote abre uma anomalia e acerta-lhe a hora; quem a viu nao.
    ("kamba_batch", "payment_anomalies", "INSERT"): {"tenant_id", "tipo", "gravidade", "chave", "charge_id", "signal_id"},
    ("kamba_batch", "payment_anomalies", "UPDATE"): {"ultima_at", "passou_at"},
    ("kamba_batch", "payment_checks", "UPDATE"): {"ultima_at", "ultima_ok_at"},
    # KAM-534: a hora de cada tarefa, e so se o aviso chegou ao dono. O passo, o resultado e o ciclo nao mudam.
    ("kamba_batch", "billing_checks", "UPDATE"): {"ultima_at", "ultima_ok_at"},
    ("kamba_pay", "billing_checks", "UPDATE"): {"ultima_at", "ultima_ok_at"},
    ("kamba_batch", "billing_dunning_steps", "UPDATE"): {"executado_at", "canal", "entregue_at", "entregue_por"},
    ("kamba_app", "billing_dunning_steps", "SELECT"): {"tenant_id", "billing_cycle_id", "passo", "entregue_at"},
    ("kamba_batch", "payment_ledger_proofs", "UPDATE"): {"event_id", "row_hash", "provada_at"},
    # KAM-475 (revisao dos avisos guardados). De quem e o aviso, e de que evento, nao muda.
    ("kamba_app", "held_notices", "INSERT"): {
        "tenant_id", "consumer", "event_id", "destinatario", "tipo", "order_id", "contact_id", "conversation_id",
        "estado", "motivo", "supressoes", "sai_apos",
    },
    ("kamba_app", "held_notices", "UPDATE"): {
        "estado", "motivo", "supressoes", "nota_at", "mudado_at", "sai_apos", "junto_a",
    },
    ("kamba_batch", "held_notices", "SELECT"): {"tenant_id", "contact_id", "conversation_id"},
    # KAM-406 (revisao da preparacao da encomenda). O prazo e de quem e a encomenda nao mudam,
    # e do registo so se acrescenta.
    ("kamba_app", "order_preparations", "INSERT"): {
        "tenant_id", "order_id", "prazo_at", "causa", "evento_id", "actor_kind", "actor_id",
    },
    ("kamba_app", "order_preparations", "UPDATE"): {
        "estado", "version", "causa", "evento_id", "actor_kind", "actor_id",
    },
    ("kamba_app", "order_preparation_log", "INSERT"): {
        "tenant_id", "order_id", "de", "para", "version", "causa", "evento_id", "actor_kind", "actor_id",
    },
    ("kamba_app", "order_missing_items", "INSERT"): {
        "tenant_id", "order_id", "linhas", "valor_minor", "actor_kind", "actor_id",
    },
    ("kamba_app", "order_missing_items", "UPDATE"): {
        "resolucao", "resolvida_at", "resolvida_por", "escolha", "escolhida_at", "devolvida_at",
        "devolvida_por",
    },
    # KAM-399 (revisao do cancelamento da encomenda).
    ("kamba_app", "order_cancel_requests", "INSERT"): {
        "tenant_id", "order_id", "decisao", "decidido_at", "decidido_por",
    },
    ("kamba_app", "order_cancel_requests", "UPDATE"): {"decisao", "decidido_at", "decidido_por"},
    # KAM-411 (revisao do painel de gestao). O que se propos nao se muda: resolve-se.
    ("kamba_app", "order_corrections", "INSERT"): {
        "tenant_id", "order_id", "tipo", "motivo", "estado", "linhas", "entrega_modo", "entrega_zona_id",
        "entrega_zona_nome", "entrega_minor", "levantamento_ponto_id", "levantamento_ponto_nome",
        "total_minor", "valor_minor", "currency", "pedido_evento_id", "actor_kind", "actor_id",
    },
    ("kamba_app", "order_corrections", "UPDATE"): {"estado", "resolvida_at", "nova_order_id"},
    # KAM-408 (revisao da saida e da entrega). As horas e a conta das falhas escreve-as o gatilho, e
    # do registo so se acrescenta.
    ("kamba_app", "order_deliveries", "INSERT"): {
        "tenant_id", "order_id", "estado", "prazo_at", "recebido_por", "actor_kind", "actor_id",
    },
    ("kamba_app", "order_deliveries", "UPDATE"): {
        "estado", "version", "prazo_at", "motivo_falha", "recebido_por", "nova_data", "novo_periodo",
        "actor_kind", "actor_id",
        # KAM-675: o que o cliente respondeu ao «recebeu?». A hora escreve-a o gatilho.
        "recebeu",
    },
    ("kamba_app", "order_delivery_log", "INSERT"): {
        "tenant_id", "order_id", "version", "de", "para", "motivo_falha", "recebido_por", "nova_data",
        "novo_periodo", "actor_kind", "actor_id", "recebeu", "respondeu_at",
    },
    # KAM-395 (revisao das moradas de entrega). O COM nao ve as cifras, e so liga a morada a
    # encomenda; quem a escreve e a identidade.
    ("kamba_app", "delivery_addresses", "SELECT"): {
        "address_id", "tenant_id", "contact_id", "zona_id", "tem_bairro", "tem_referencia", "tem_pin",
        "order_id", "criado_at", "mexido_at", "expira_at",
    },
    ("kamba_app", "delivery_addresses", "UPDATE"): {"order_id", "expira_at"},
    ("kamba_identity", "delivery_addresses", "INSERT"): {
        "tenant_id", "contact_id", "zona_id", "bairro_enc", "referencia_enc", "pin_enc", "dek_id", "expira_at",
    },
    ("kamba_identity", "delivery_addresses", "UPDATE"): {
        "contact_id", "zona_id", "bairro_enc", "referencia_enc", "pin_enc", "dek_id", "mexido_at", "expira_at",
    },
    ("kamba_batch", "delivery_addresses", "SELECT"): {"tenant_id", "expira_at"},
    # KAM-425 (revisao das definicoes da loja). O instante nao se escolhe: o
    # `criado_at` e do servidor. O lote le so o `tenant_id` do `DELETE` da purga.
    ("kamba_app", "tenant_settings", "INSERT"): {
        "tenant_id", "chave", "versao", "valor", "actor_type", "actor_id",
    },
    ("kamba_batch", "tenant_settings", "SELECT"): {"tenant_id"},
    # O servico de pagamentos le o valor em vigor, e nao quem o mudou nem quando.
    ("kamba_pay_encomendas", "tenant_settings", "SELECT"): {"tenant_id", "chave", "versao", "valor"},
    # KAM-248 (revisao das provas do encerramento). O desafio insere-se com o
    # tenant e a prova; emitir de novo substitui o HMAC e o prazo, a resposta
    # errada soma uma tentativa, e o acerto ou o esgotamento marcam o `usado_at`.
    ("kamba_app", "offboarding_prova", "INSERT"): {
        "tenant_id", "prova", "segredo_hmac", "expira_at", "tentativas",
    },
    ("kamba_app", "offboarding_prova", "UPDATE"): {
        "segredo_hmac", "expira_at", "tentativas", "usado_at",
    },
    # KAM-097: o consumidor de T&S le dos sinais e das sancoes so o que a escada
    # e a idempotencia precisam. **Nao le** o `detalhe`, o `motivo_interno`, a
    # `regra`, os `sinais`, o `autor`, o `case_id` nem a `justificacao_salto`: a
    # heuristica e so do T&S, e o *trigger* da escada so precisa do passo e dos
    # recursos.
    ("kamba_app", "ts_signal", "SELECT"): {
        "id", "tenant_id", "tipo", "severidade", "ref_evento", "ocorrido_em",
    },
    ("kamba_app", "ts_sanction", "SELECT"): {
        "id", "tenant_id", "chave", "passo", "origem", "motivo_publico",
        "recurso_de", "recurso_estado", "em",
    },
    ("kamba_app", "catalog_ingestions", "UPDATE"): {
        "estado", "phash", "extraido", "campos_em_falta", "perguntas_feitas",
        "categoria_restrita", "sku", "custo_llm_usd", "confirmado_at",
        "confirmado_por", "ultima_mensagem_id",
    },
    # KAM-120 (revisao da Foto de produtos): o `INSERT` da aplicacao e so a
    # identidade do pedido — um trabalho nasce `pendente`, e um `INSERT
    # (estado)` deixava-o nascer `concluido` sem passar pelo fornecedor; o
    # `gerado_por_ia` e gerado e nao se insere. O `UPDATE` e o resultado,
    # **menos a identidade** (`image_job_id`, `tenant_id`, `origem_ref`,
    # `operacao`, `idempotency_key`, `sintetica`), o `aviso_at`, o `criado_at`
    # e **a `versao` e o `atualizado_at`, que sao do *trigger***, pela razao da
    # ingestao.
    ("kamba_app", "image_jobs", "INSERT"): {
        "image_job_id", "tenant_id", "origem_ref", "operacao", "provider",
        "idempotency_key", "sintetica", "aviso_at",
    },
    ("kamba_app", "image_jobs", "UPDATE"): {
        "estado", "motivo", "provider", "versao_ref", "custo_usd",
        "latencia_ms", "escolhida",
    },
    # KAM-124 (revisao do custo dos modulos): o `INSERT` do lote no ledger e o
    # da funcao `module_cost_gravar`, que e `SECURITY INVOKER` — as nove colunas
    # que ela escreve, e **nao** o `id`, que e gerado.
    ("kamba_batch", "module_cost_ledger", "INSERT"): {
        "tenant_id", "modulo", "rubrica", "custo_usd", "custo_minor",
        "fx_aoa_per_usd", "ref", "idempotency_key", "ocorrido_em",
    },
    # KAM-053: as **quatro** colunas do `UPDATE_DO_INBOX` da revisao `0029`, e a
    # lista e exacta nos dois sentidos. As duas entradas sao iguais de proposito
    # — o `kamba_pay_hooks` marca o desfecho do que acabou de receber e o
    # `kamba_batch` marca o do que processou —, e o que importa e o que **nao**
    # esta nelas: o `body`, o `body_hash`, os `headers`, o `source_ip` e o
    # `recebido_at`. O que entrou pela rede nao se reescreve, e e isso que faz
    # do inbox uma prova em vez de um registo de trabalho.
    #
    # Um `GRANT UPDATE (body)` a mais era invisivel em qualquer matriz de
    # tabela — ali o inbox diz `{"SELECT", "INSERT"}` para o papel dos hooks —,
    # e com ele quem atende a rede reescrevia o corpo **depois** de o HMAC ter
    # sido verificado: a assinatura passava a valer sobre um corpo que ja nao e
    # o que chegou. E a razao medida no KAM-015 com outro nome de coluna, e aqui
    # a consequencia e pior do que reescrever uma chave de idempotencia.
    #
    # O `id` tambem nao esta: e `GENERATED ALWAYS AS IDENTITY` e e a ordem por
    # que o *worker* varre o que falta processar.
    ("kamba_pay_hooks", "payment_callbacks_inbox", "UPDATE"): {
        "estado", "processado_at", "erro", "authn_ok",
    },
    ("kamba_batch", "payment_callbacks_inbox", "UPDATE"): {
        "estado", "processado_at", "erro", "authn_ok",
    },
    # KAM-053: as **seis** colunas da `payment_accounts` que o papel dos
    # *webhooks* le. E tudo o que a `resolve_webhook_token` devolve, e e tudo o
    # que ele precisa para resolver `webhook_token -> conta` antes de existir
    # contexto de tenant (secao 5.1).
    #
    # **O `webhook_token` nao esta aqui, e e a correccao mais consequente desta
    # entrada.** Ele esteve, e a revisao adversarial mediu o que isso custava:
    # com `SELECT` na coluna do segredo e uma politica `USING (true)` — que e o
    # que o `SECURITY INVOKER` obriga a ter —, este papel fazia
    # `SELECT webhook_token FROM platform.payment_accounts` e **enumerava** o
    # segredo de callback de todas as PMEs. Medido: 36 linhas e 36 *tokens*, sem
    # contexto de tenant. Para os facilitadores sem assinatura (OPG, EMIS,
    # MoMenu) o *token* e a **unica** credencial do callback (secao 5).
    #
    # ## Como se compara uma coluna sem ter `SELECT` nela
    #
    # A politica `pay_hooks_token` passou a carregar o predicado:
    #
    #     USING (webhook_token = NULLIF(current_setting('app.webhook_token',
    #                                                   true), ''))
    #
    # A expressao de uma politica e definida pelo **dono** da tabela, e os
    # privilegios de coluna conferem-se contra as colunas que a **consulta**
    # referencia — nao contra as que a politica referencia. Logo o papel compara
    # o `webhook_token` sem o poder ler: sem *token*, zero linhas; com um
    # *token*, uma. Nao ha enumeracao porque nao ha consulta que devolva mais do
    # que a linha que quem pergunta ja identificou.
    #
    # **Tres versoes, e as duas primeiras falharam por razoes opostas:** uma
    # segunda `SECURITY DEFINER` nao funciona (corre como o dono, que e
    # `NOBYPASSRLS`, e o `FORCE` prende-o — zero linhas), e o `INVOKER` com
    # `USING (true)` funciona e abre a enumeracao. A terceira resolve as duas, e
    # deixa a lista aprovada de `ci/secdef_allowlist.yaml` com **uma** entrada,
    # que e o que o DoD do bloco pede.
    #
    # O que continua de fora pela mesma razao de sempre: o `credenciais_ref` (o
    # caminho no cofre para as credenciais do facilitador daquela PME), o
    # `manual_instrucoes` (o IBAN ou a carteira que o dono escreveu), o
    # `liquidacao_destino`, o `iec` e o `checklist`.
    #
    # Dito sem eufemismo, porque e o que esta lista existe para nao esconder:
    # com um *token* valido, este papel le seis colunas da conta **desse**
    # *token*, seja de que tenant for. E a leitura que o secao 5.1 exige —
    # resolver um *token* opaco sem saber de quem e — e o papel nao chega a mais
    # nada: nao le cobrancas, nao le o ledger, e nao executa a porta.
    ("kamba_pay_hooks", "payment_accounts", "SELECT"): {
        "id", "tenant_id", "provider", "entidade", "pos_id", "estado",
    },
    # KAM-059: o billing le **cinco** colunas da conta — as que o
    # `assert_beneficiary` (`INVOKER`) compara e as que o *job* escolhe. Sem o
    # `webhook_token`, o `credenciais_ref`, os identificadores EMIS e as
    # `manual_instrucoes`, pela licao da `0029`: uma coluna a mais era o
    # segredo de callback de todas as PMEs.
    ("kamba_pay", "payment_accounts", "SELECT"): {
        "id", "beneficiary_kind", "tenant_id", "provider", "estado",
        # KAM-534: para onde se transfere, que fica escrito no mes que se abre.
        "banco", "titular", "iban", "criado_at",
    },
    # KAM-059: o ciclo muda de estado e de mais nada. O grafo e o `paga` atado
    # ao ledger sao do gatilho `billing_cycles_transicao`; esta linha prende que
    # o valor e o periodo nem sequer se podem tentar.
    ("kamba_pay", "billing_cycles", "UPDATE"): {"estado"},
    # KAM-059: o billing cria cobrancas **de ciclo** e de mais nada. O `INSERT`
    # e por coluna e **sem `order_id`**: com o de tabela, o papel criava uma
    # cobranca de encomenda na conta de uma PME de qualquer tenant (revisao
    # adversarial). O `payment_charges_um_sujeito` faz o resto — sem `order_id`,
    # o `billing_cycle_id` e obrigatorio.
    ("kamba_pay", "payment_charges", "INSERT"): {
        "id", "tenant_id", "billing_cycle_id", "tentativa", "account_id", "provider",
        "metodo", "referencia", "amount_minor", "currency", "valid_until",
    },
    # KAM-288 (0097): o servico de pagamentos, decisao 1A do fundador. O espelho
    # do `kamba_pay`: cobra **encomendas** e de mais nada, com o `INSERT` por
    # coluna **sem o `billing_cycle_id`** (a politica restritiva
    # `pay_encomendas_sem_ciclos` tira-lhe tambem a leitura das cobrancas de
    # assinatura da propria loja). A referencia entra no `INSERT`, porque
    # ninguem tem `UPDATE` na cobranca.
    ("kamba_pay_encomendas", "payment_charges", "INSERT"): {
        "id", "tenant_id", "order_id", "tentativa", "account_id", "provider",
        "metodo", "referencia", "amount_minor", "currency", "valid_until",
    },
    ("kamba_pay_encomendas", "payment_charges", "SELECT"): {
        "id", "tenant_id", "order_id", "tentativa", "account_id", "provider",
        "metodo", "referencia", "amount_minor", "currency", "valid_until", "estado",
    },
    # O G7 e mais nada: o servico nao le o payload, os hashes nem o actor.
    ("kamba_pay_encomendas", "payment_events", "SELECT"): {
        "provider", "account_id", "provider_event_id", "tipo_evento",
    },
    # A conta da loja: as que cobrar e verificar o callback pedem, e o
    # `beneficiary_kind` que o G-1 (`INVOKER`) compara. **Sem o
    # `webhook_token`**, nem os dados de liquidacao, nem o `checklist`.
    ("kamba_pay_encomendas", "payment_accounts", "SELECT"): {
        "id", "tenant_id", "provider", "estado", "beneficiary_kind", "entidade",
        "pos_id", "credenciais_ref",
        # KAM-595 (0206): se a conta diz para onde transferir, sem dizer para onde.
        "com_instrucoes",
    },
    # A encomenda: so leitura, e so o que a emissao e o gatilho do tecto leem.
    ("kamba_pay_encomendas", "orders_mirror", "SELECT"): {
        "id", "tenant_id", "total_minor", "currency", "estado", "confirmacao_dono",
        "numero_publico",
        # KAM-400 (0114): por onde o cliente quer pagar.
        "meio_pagamento",
        # KAM-398 (0118): quanto tempo a loja deu para pagar, e desde quando.
        "prazo_reserva_min", "criado_at",
        # KAM-432 (0166): quando a loja aceitou, que e de quando se conta o prazo.
        "confirmacao_dono_at",
    },
    ("kamba_pay_encomendas", "trust_level", "SELECT"): {
        "tenant_id", "tecto_pedido_minor", "currency", "por_entregar_max_minor",
    },
    # KAM-318 (0100): as tres colunas que a `ten_tecto` (`INVOKER`) le, e mais
    # nenhuma — o `modulo` e o resto da linha nao sao do servico de pagamentos.
    ("kamba_pay_encomendas", "entitlements", "SELECT"): {"tenant_id", "ativo", "limites"},
    # KAM-089 (0048): o lote muda o estado e o prazo de um caso, e reforca um
    # caso pendente com o que a porta sabe agora — a prioridade, o motivo
    # interno, as evidencias e a recomendacao (um KYC que volta a decidir depois
    # de um `pedir_info`). O que fica **fora** e o que o caso **e**: o `tipo`, o
    # `onboarding_id`, o `tenant_id` e o `motivo_codigo` (a chave de abertura —
    # mudar um deles abria um segundo caso por cima do primeiro) e o motivo
    # publico, que e o que o dono le. **A prioridade so fica mais urgente**, e
    # quem o impoe e o *trigger* e nao esta matriz: e ela que decide se aprovar
    # pede dois revisores, e baixa-la era tirar um.
    #
    # KAM-198 (0053): e a marca de «efeito por aplicar», que o servico escreve
    # antes dos efeitos e o lote limpa depois de os reaplicar.
    ("kamba_batch", "review_case", "UPDATE"): {
        "estado", "prioridade", "motivo_interno", "evidencias", "recomendacao",
        "fila_at", "sla_alerta_at", "sla_due_at", "sla_alertado_at",
        "efeito_pendente_at",
    },
    # KAM-092: o lote poe um gate a verde ou a vermelho com a evidencia; nao
    # muda de que caso, de que tenant nem que gate e (a chave), e o `em` e do
    # *trigger*.
    ("kamba_batch", "onboarding_gate", "UPDATE"): {"ok", "evidencia_ref"},
    # KAM-095 (revisao da lista de espera): o lote move a entrada pela fila e
    # mais nada. **Fora**: a identidade (`onboarding_id`, `tenant_id`), o
    # `aprovado_em` — o facto que o *trigger* tira do `fase_at` do caso, e que
    # reescrito saltava a fila (adversarial c) — e o `criado_em`, que e a base
    # do tempo medio de espera do criterio 8.
    # KAM-096 (revisao da confianca gradual): o lote muda o nivel, o tecto e
    # quem e porque. **Fora**: o `tenant_id` (a chave) e a `currency`, que e
    # `AOA` por `CHECK`. As datas estao na lista, mas quem as escreve e o
    # *trigger* `trust_level_guardar`, que ignora o que o lote mandar.
    # KAM-098 (revisao do off-boarding): o lote muda o estado e o resultado de
    # uma fase, e mais nada.
    ("kamba_batch", "offboarding_run", "UPDATE"): {"estado", "prazo_at", "resultado"},
    ("kamba_batch", "trust_level", "UPDATE"): {
        "nivel", "tecto_pedido_minor", "motivo", "actor", "versao_config",
        "desde", "alterado_em", "por_entregar_max_minor",
    },
    # A aplicacao le so o tecto do seu tenant: o motivo, o actor e a versao sao
    # da T&S e do lote.
    ("kamba_app", "trust_level", "SELECT"): {
        "tenant_id", "nivel", "tecto_pedido_minor", "currency", "por_entregar_max_minor",
    },
    # KAM-677: so se ha uma visita que valha. A morada, e quem la foi, leem-se na consola.
    ("kamba_app", "store_visit", "SELECT"): {"tenant_id", "estado"},
    ("kamba_batch", "store_visit", "SELECT"): {"tenant_id", "estado"},
    ("kamba_batch", "waitlist_entry", "UPDATE"): {
        "estado", "na_fila_desde", "convite_hash", "convidado_em",
        "convite_expira_em", "tentativas", "concluido_em",
    },
    # KAM-117: o *job* fecha o episodio e marca o orcamento. **Fora**: o sinal,
    # o tenant e o `aberto_at` — reescrever qualquer um mudava de que episodio
    # se fala, e o indice unico parcial deixava de dizer «um por tenant e sinal».
    ("kamba_batch", "churn_signal_episode", "UPDATE"): {
        "fechado_at", "avisado_at", "orcamento_zerado_at", "orcamento_reposto_at",
    },
    # KAM-094 (revisao do catalogo minimo): a pagina do dono abre a tentativa
    # com o caso, o tenant e a janela, e mais nada — **fora** o `resultado`, que
    # e o que activava a loja se a aplicacao o escrevesse. O lote fecha-a.
    ("kamba_app", "onboarding_smoke", "INSERT"): {
        "onboarding_id", "tenant_id", "iniciada_em", "expira_em",
    },
    ("kamba_batch", "onboarding_smoke", "UPDATE"): {
        "resultado", "causa", "fechada_em", "levou_a_fila",
    },
    # KAM-118 (revisao do canal do dono): a aplicacao fecha a ficha, e so o
    # desfecho. **Fora**: o `contact_id` (confirmava-se a ficha de outro
    # contacto), o `tipo` e a `ref` (confirmava-se outra accao) e o `expira_at`
    # (empurrava-se o prazo de 15 min do botao, *proposta*).
    ("kamba_app", "owner_actions", "UPDATE"): {"estado", "confirmada_at"},
    # KAM-123 (revisao do Orcamento expresso): o `INSERT` da aplicacao e so a
    # identidade do pedido — nasce `pedido` e sem valor; um `INSERT
    # (valor_minor)` deixava-o nascer com preco que o dono nao deu. O `UPDATE`
    # e o estado e a resposta do dono, **menos a identidade** e o `criado_at`,
    # que e o relogio da janela de repeticao.
    # KAM-224 (revisao da resposta do AGR): o `INSERT` da aplicacao e o
    # conteudo da resposta, sem o `reply_id` nem o `criado_at`, que vem do
    # `DEFAULT`, e sem o `entregue_at`, que nasce vazio. O `UPDATE` e **so** o
    # `entregue_at`: uma resposta emitida nao muda de texto nem de canal.
    # KAM-221 (0076): o *template* e os valores dos parametros entram no
    # `INSERT`, ao lado do texto; o `UPDATE` continua so o `entregue_at`.
    # KAM-246 (0092): a chave da arte (`media_ref`) entra no `INSERT`, e o
    # `UPDATE` continua so o `entregue_at`.
    # KAM-375 (0106): a lista e o titulo do botao entram no `INSERT`; o
    # `UPDATE` continua so o `entregue_at`. KAM-438: a `validade_ate` nos dois,
    # porque um cancelamento encurta a de um lembrete que ainda nao saiu.
    ("kamba_app", "agent_replies", "INSERT"): {
        "tenant_id", "chave", "contact_id", "conversation_id", "canal", "texto",
        "botoes", "turno_iniciado_em", "template_nome", "template_parametros",
        "media_ref", "lista", "lista_titulo", "validade_ate", "pede_localizacao",
    },
    ("kamba_app", "agent_replies", "UPDATE"): {"entregue_at", "passo_da_venda", "validade_ate"},
    # KAM-223 (revisao do canal do dono pelo painel): a mensagem insere-se
    # sem o `criado_at`, que vem do `DEFAULT`, e nao muda. KAM-232 (revisao
    # `0083`): o `message_id` tambem, porque o CHR grava o do WhatsApp
    # deterministico e com `ON CONFLICT DO NOTHING`; o painel deixa-o ao
    # `DEFAULT`.
    ("kamba_app", "agent_messages", "INSERT"): {
        "message_id", "tenant_id", "contact_id", "conversation_id", "canal", "texto",
    },
    # A troca insere a identidade do pedido e o canal do numero pedido, que
    # nao mudam depois; o `UPDATE` e o estado, o prazo, o contacto, o HMAC do
    # antigo e o desafio.
    # KAM-236 (revisao da inscricao na base). O desafio insere-se com o caso e
    # o tenant, e muda so o HMAC, o prazo, as tentativas e o `usado_at` (o
    # `apagar` da porta); os contadores mudam os instantes e o
    # `actualizado_at`, nunca a chave; uma revogacao insere-se com a sessao ou o
    # corte, e so o corte sobe.
    ("kamba_app", "onboarding_otp", "INSERT"): {
        "onboarding_id", "tenant_id", "codigo_hmac", "expira_at", "tentativas", "destinos",
    },
    ("kamba_app", "onboarding_otp", "UPDATE"): {
        "codigo_hmac", "expira_at", "tentativas", "usado_at", "destinos",
    },
    ("kamba_app", "onboarding_contador", "UPDATE"): {"instantes", "actualizado_at"},
    ("kamba_app", "painel_revogacao", "INSERT"): {"tenant_id", "sid", "ate", "expira_at"},
    ("kamba_app", "painel_revogacao", "UPDATE"): {"ate", "expira_at"},
    ("kamba_app", "painel_idempotencia", "INSERT"): {
        "tenant_id", "chave", "impressao", "criado_at", "expira_at",
    },
    ("kamba_app", "painel_idempotencia", "UPDATE"): {
        "impressao", "estado", "corpo", "criado_at", "expira_at",
    },
    # KAM-239 (revisao do guia na base). O guia insere-se com o caso e o
    # tenant, e o resto nasce pelos `DEFAULT`; o `UPDATE` da aplicacao sao as
    # transicoes, o instante do pre-voo e os dois factos do `verificado`. O
    # lote muda o estado, no abandono dos popups vencidos, e escreve o que a Meta
    # disse do numero (KAM-541, 0182) e que a sincronizacao acabou (KAM-543, 0184).
    ("kamba_app", "onboarding_guia", "INSERT"): {"onboarding_id", "tenant_id"},
    ("kamba_app", "onboarding_guia", "UPDATE"): {
        "estado", "preflight_at", "iniciado_at", "motivo", "tentativa_id",
        "phone_number_id", "numero_ligado_at", "waba_id", "numero_confirmado", "sincronizado",
        "actualizado_at",
        # KAM-544 (0185): a declaracao do dono. O que a Meta mostrou so o lote o escreve.
        "pagamento_declarado_em", "pagamento_declarado_por", "pagamento_waba_id", "pagamento_tentado_em",
    },
    ("kamba_batch", "onboarding_guia", "UPDATE"): {
        "estado", "actualizado_at", "numero_confirmado", "motivo", "numero_tentado_at", "sincronizado",
        "pagamento_lido", "pagamento_lido_em", "pagamento_lido_waba_id", "pagamento_tentado_em",
    },
    # KAM-543 (0184): o lote abre a sincronizacao de uma loja.
    ("kamba_batch", "channel_coexistence", "INSERT"): {
        "tenant_id", "channel_id", "estado", "iniciado_em", "prazo_em",
    },
    # KAM-531 (revisao dos documentos da loja). A chave so se marca usada.
    ("kamba_batch", "onboarding_aviso", "INSERT"): {"onboarding_id", "tenant_id", "aviso", "motivo_publico"},
    ("kamba_batch", "onboarding_aviso", "UPDATE"): {"enviado_at", "tentativas", "tentado_at"},
    # KAM-538 (0178): quem manda o SMS escreve que ele saiu, e mais nada. Sem ler o aviso nem o motivo.
    ("kamba_app", "onboarding_aviso", "SELECT"): {"id", "onboarding_id", "tenant_id", "enviado_at"},
    ("kamba_app", "onboarding_aviso", "UPDATE"): {"enviado_at"},
    ("kamba_batch", "kyc_acesso", "UPDATE"): {"usado_at"},
    # KAM-556 (revisao do dono sem o telemovel). Nem as pessoas, nem as notas, nem os resumos das metades.
    ("kamba_identity", "owner_recovery", "SELECT"): {"recovery_id", "tenant_id", "estado", "expira_em", "avisado_em"},
    ("kamba_identity", "owner_recovery", "UPDATE"): {"estado", "expira_em", "avisado_em", "decidido_at"},
    ("kamba_batch", "owner_recovery", "SELECT"): {"tenant_id"},
    # KAM-545: o que decide a entrada. Nem o desafio, nem o numero antigo, e nenhuma escrita.
    ("kamba_app", "owner_phone_changes", "SELECT"): {
        "change_id", "tenant_id", "telefone_hmac", "estado", "decidido_at", "telefone_enc",
    },
    # KAM-577 e KAM-618: passar a cifra e a pesquisa do registo para a chave actual, com o papel que ja troca o numero do dono.
    ("kamba_identity", "onboarding_case", "SELECT"): {
        "id", "tenant_id", "phone_enc", "nif_enc", "email_enc", "nif_hmac", "phone_hmac",
    },
    ("kamba_identity", "onboarding_case", "UPDATE"): {"phone_enc", "nif_enc", "email_enc", "nif_hmac", "phone_hmac"},
    ("kamba_identity", "owner_phone_changes", "INSERT"): {
        "tenant_id", "pedido", "telefone_hmac", "owner_channel_wa", "prazo",
    },
    ("kamba_identity", "owner_phone_changes", "UPDATE"): {
        "estado", "prazo", "contact_id", "antigo_hmac", "desafio_chave", "desafio_hmac",
        "desafio_expira_em", "desafio_tentativas", "decidido_at", "telefone_enc", "telefone_hmac",
    },
    # KAM-121 (revisao do social do dono). O perfil insere-se com os campos da
    # conversa e muda-os, sem o `tenant_id` nem o `criado_at`. O calendario
    # muda so de `estado`. O item insere-se sem a `legenda`, a arte nem o
    # `estado`, e **nunca** muda o `is_ai_generated`, o tenant, as chaves nem
    # as horas de criacao.
    ("kamba_app", "brand_profile", "INSERT"): {
        "tenant_id", "nome", "categoria", "tom", "cores", "publico", "slots_preferidos", "factos",
        "versao",
    },
    ("kamba_app", "brand_profile", "UPDATE"): {
        "nome", "categoria", "tom", "cores", "publico", "slots_preferidos", "factos",
        "logo_asset_id", "versao", "atualizado_at",
        # KAM-122: a hora dos termos da primeira entrega.
        "termos_entrega_at",
    },
    ("kamba_app", "content_calendar", "INSERT"): {
        "calendar_id", "tenant_id", "semana_iso", "geracao", "decisao", "versao_politica",
    },
    ("kamba_app", "content_calendar", "UPDATE"): {"estado"},
    ("kamba_app", "content_items", "INSERT"): {
        "content_item_id", "tenant_id", "calendar_id", "semana_iso", "tipo", "tema",
        "agendado_at", "revisao_reforcada", "versao_politica",
    },
    ("kamba_app", "content_items", "UPDATE"): {
        "legenda", "art_asset_id", "estado", "revisao_reforcada", "versao_politica", "versao",
        "atualizado_at",
        # KAM-122 (revisao da arte e da aprovacao do social): as colunas da arte
        # e da aprovacao, que o AGR escreve num item que ja existe. Nenhum
        # `INSERT` novo, e continua sem `UPDATE` no `is_ai_generated`.
        "arte_ref", "arte_sha256", "arte_fundo", "arte_texto", "arte_formato", "arte_tentativas",
        "arte_custo_usd", "aprovacao_hash", "aprovado_at", "entregue_at",
    },
    ("kamba_app", "quote_requests", "INSERT"): {
        "tenant_id", "contact_id", "conversation_id", "sku", "quantidade",
    },
    ("kamba_app", "quote_requests", "UPDATE"): {
        "estado", "valor_minor", "validade_ate", "condicoes", "respondido_at", "enviado_at",
    },
}
PRIVILEGIOS_DE_COLUNA =("SELECT", "INSERT", "UPDATE", "REFERENCES")

#: Em que esquema vive cada tabela da matriz. **Omissao `platform`**, porque era
#: onde viviam todas: o KAM-030 trouxe a primeira de outro esquema
#: (`dat.llm_call_log`), e sem isto a consulta da matriz procurava-a em
#: `platform`, nao encontrava coluna nenhuma e a bateria falhava com
#: «llm_call_log sem colunas» — o que e o comportamento certo de um inventario
#: que nao sabe onde a tabela esta, e nao um falso negativo.
ESQUEMA_DA_TABELA = {
    "llm_call_log": "dat",
    "agg_tenant_dia": "dat",
    "procura_dia": "dat",
    # KAM-047: as quatro da agenda (revisao `0025`).
    "services": "servicos",
    "resources": "servicos",
    "availability_rules": "servicos",
    "bookings": "servicos",
}


def esquema_de(tabela: str) -> str:
    return ESQUEMA_DA_TABELA.get(tabela, "platform")

#: As tabelas cuja matriz se confere **coluna a coluna**, nos dois sentidos: as
#: quatro da identidade (KAM-008) e as cinco de eventos (KAM-005). Sao as que
#: tem privilegios por coluna, ou onde um privilegio de coluna a mais seria
#: invisivel na matriz de tabela.
TABELAS_COM_MATRIZ_DE_COLUNA = (
    # KAM-070 (0038): as duas, e cada uma pela razao oposta da outra.
    #
    # A `dsar_requests` tem `UPDATE` **por coluna** para dois papeis — duas
    # colunas, em `COLUNAS_POR_PAPEL` — e entra pela razao do
    # `provisioning_step`: a matriz de tabela nao ve um privilegio de coluna, e
    # uma coluna a mais naquele `GRANT` era invisivel nela. O que uma coluna a
    # mais daria esta escrito na entrada: com o `prazo_interno_at` concedido, o
    # prazo do criterio 1 passa a poder ser empurrado por quem o devia cumprir.
    #
    # A `erasure_ledger` entra **sem ter privilegio de coluna nenhum**, pela
    # razao da `payment_events` e com a mesma forca: o que se prende e a
    # **ausencia**. Ninguem tem `UPDATE` nem `DELETE` nesta tabela, e e so isso
    # que a faz *append-only* — nao ha *trigger* `deny_mutation` por baixo. Um
    # `GRANT UPDATE (aplicado_at) ON erasure_ledger TO kamba_batch` nao aparece
    # no `has_table_privilege`, e com ele a linha que diz «o STO apagou em T»
    # passa a poder ser reescrita para outro instante: o registo de apagamentos
    # que o criterio 6 le depois de um restauro deixa de ser prova de nada, e
    # nenhuma matriz de tabela diz uma palavra.
    "dsar_requests",
    "erasure_ledger",
    # KAM-090 (0040): as duas **sem privilegio de coluna nenhum**, pela razao
    # da `erasure_ledger`: o que se prende e a **ausencia**. Um
    # `GRANT UPDATE (conteudo) ON contract_document` nao aparece no
    # `has_table_privilege` — o *trigger* recusava-o mesmo assim, mas o
    # `GRANT UPDATE (aceite_em) ON contract_acceptance` nao tem *trigger* por
    # baixo, e reescrevia a hora de uma prova.
    "contract_acceptance",
    "contract_document",
    # KAM-091 (0034): o estado da saga. Tem `UPDATE` **por coluna** para o
    # `kamba_app` — seis —, e entra aqui porque uma coluna a mais naquele
    # `GRANT` era **invisivel** na matriz de tabela: o
    # `has_table_privilege(..., 'UPDATE')` devolve `false` com ou sem
    # `GRANT UPDATE (coluna)`.
    #
    # E o que uma coluna a mais daria e exactamente o que a revisao recusa: um
    # `GRANT UPDATE (tenant_id)` deixava a aplicacao mover a linha de um caso
    # para o tenant de outro, e nada no catalogo o apanharia — esta tabela nao
    # tem FK para `tenants`, porque e o passo 1 da saga que escreve essa linha.
    "provisioning_step",
    # KAM-049: a ingestao do Catalogo AI, pela razao do `provisioning_step`. Um
    # `GRANT UPDATE (versao)` ou `(media_ref)` a mais era invisivel na matriz de
    # tabela, e qualquer um dos dois desfazia uma garantia da revisao.
    "catalog_ingestions",
    # KAM-059: o ciclo, pela razao do `provisioning_step`. Um
    # `GRANT UPDATE (valor_minor)` a mais era invisivel na matriz de tabela; o
    # gatilho recusava-o, mas a matriz e quem diz que ele nao foi concedido.
    "billing_cycles",
    # KAM-120: o trabalho de imagem, pela mesma razao. Um `GRANT UPDATE
    # (origem_ref)` ou `(versao)` a mais era invisivel na matriz de tabela, e o
    # primeiro trocava o original de um trabalho ja processado.
    "image_jobs",
    # KAM-097: as duas de T&S, porque a aplicacao as le **por coluna**, e uma
    # coluna a mais (o `motivo_interno`) era invisivel na matriz de tabela.
    "ts_signal",
    "ts_sanction",
    # KAM-124: o ledger de custo, pela mesma razao. Um `GRANT INSERT (id)` ou
    # um `GRANT UPDATE (custo_usd)` a mais era invisivel na matriz de tabela.
    "module_cost_ledger",
    # KAM-095: a entrada da lista de espera tem `UPDATE` por coluna para o lote.
    # Um `GRANT UPDATE (aprovado_em)` a mais era invisivel na matriz de tabela, e
    # com ele o lote reescrevia o facto da aprovacao. O limite entra pela razao
    # das de eventos: ninguem o actualiza, e um `GRANT UPDATE (es_max_por_7d)`
    # ao lote mudava o limite sem passar pelo dono do esquema.
    "waitlist_entry",
    "onboarding_capacity",
    # KAM-058: os passos da regua, so `INSERT`. Ver o `ESPERADO_POR_TABELA`.
    "billing_dunning_steps",
    # KAM-534: um `GRANT UPDATE (valor_minor)` a mais mudava um mes ja cobrado, ou o que a loja paga sem registo.
    "billing_cycle_items",
    "subscription_items",
    "billing_checks",
    "billing_account_changes",
    # KAM-605: um `GRANT UPDATE (segura)` a mais deixava a loja decidir se o assistente dela para.
    "billing_payment_claims",
    # KAM-117: o episodio de churn tem `UPDATE` por coluna para o lote. Um
    # `GRANT UPDATE (sinal)` a mais era invisivel na matriz de tabela.
    "churn_signal_episode",
    # KAM-094: a tentativa do teste tem `INSERT` por coluna para a aplicacao e
    # `UPDATE` por coluna para o lote. Um `GRANT INSERT (resultado)` a mais era
    # invisivel na matriz de tabela, e com ele a loja testava-se a si propria.
    "onboarding_smoke",
    # KAM-096: o nivel tem `UPDATE` por coluna para o lote e `SELECT` por coluna
    # para a aplicacao. Um `GRANT UPDATE (tenant_id)` ou um `GRANT SELECT
    # (motivo)` a aplicacao era invisivel na matriz de tabela.
    "trust_level",
    # KAM-098: as fases do off-boarding, com `UPDATE` por coluna para o lote. Um
    # `GRANT UPDATE (fase)` mudava a fase de uma linha e era invisivel na matriz.
    "offboarding_run",
    # KAM-118: a ficha tem `UPDATE` por coluna para a aplicacao. Um `GRANT
    # UPDATE (expira_at)` a mais era invisivel na matriz de tabela, e com ele o
    # botao nunca expirava.
    "owner_actions",
    # KAM-123: o pedido de orcamento tem `INSERT` e `UPDATE` por coluna. Um
    # `GRANT UPDATE (sku)` a mais era invisivel na matriz de tabela, e com ele
    # a proposta saia para outro produto.
    "quote_requests",
    # KAM-224: a resposta do AGR tem `INSERT` e `UPDATE` por coluna. Um
    # `GRANT UPDATE (texto)` a mais deixava mudar o que o cliente vai ler depois
    # de o evento ter saido.
    "agent_replies",
    # KAM-223: as duas do canal do dono pelo painel tem `INSERT` (e a troca
    # `UPDATE`) por coluna. Um `GRANT UPDATE (telefone_hmac)` a mais deixava
    # trocar o numero depois de o codigo o ter provado.
    "agent_messages",
    "owner_phone_changes",
    # KAM-677: um `GRANT UPDATE (estado)` a mais dava uma visita confirmada sem pessoa nenhuma.
    "store_visit",
    # KAM-556: um `GRANT UPDATE (segunda_por)` a mais dispensava a segunda pessoa.
    "owner_recovery",
    # KAM-121: as tres do social do dono tem `INSERT` e `UPDATE` por coluna. Um
    # `GRANT UPDATE (is_ai_generated)` a mais deixava apagar a marca de IA.
    "brand_profile",
    "content_calendar",
    "content_items",
    # KAM-054 (0032): as quatro. Duas tem privilegio por coluna — o
    # `payment_confirmers` (`papel`, `pode_segunda_aprovacao`, `ativo`) e a
    # `refund_cases` (`estado`, `prova_ref`, `fechado_at`) —, e as outras duas
    # entram pela mesma razao das de eventos: um `GRANT UPDATE (coluna)` a mais
    # seria **invisivel** na matriz de tabela, e numa delas isso e a diferenca
    # entre um registo e um rascunho.
    "payment_confirmers",
    "manual_confirmations",
    "refund_cases",
    "fraud_signals",
    # KAM-089 (0048): o caso de revisao tem `UPDATE` por coluna para o lote,
    # e o registo de decisoes entra pela razao das de eventos.
    "review_case",
    "review_decision_log",
    # KAM-092: o gate tem `UPDATE` por coluna para o lote, invisivel na matriz
    # de tabela; o registo de estados entra pela razao das de eventos — um
    # `GRANT UPDATE (motivo)` a mais reescrevia a razao de uma suspensao.
    "onboarding_gate",
    "tenant_state_log",
    "contacts",
    "contact_deks",
    "contact_endpoints",
    "hmac_key_versions",
    "events_outbox",
    "evt_agregado_seq",
    "evt_subscricoes",
    "events_log",
    "events_log_default",
    # KAM-006: as quatro do consumo. Duas tem privilegio por coluna
    # (`evt_acoes` e `events_dlq`), e as outras duas entram pela mesma razao das
    # de eventos — um privilegio de coluna a mais seria invisivel na matriz de
    # tabela.
    "events_consumed",
    "events_dlq",
    "evt_dlq_aprovacoes",
    "evt_acoes",
    # KAM-012: as duas da auditoria. O `audit_log` **tem** privilegio por
    # coluna — o `INSERT` e sem `criado_at` nem hashes, e e isso que impede
    # quem escreve de forjar uma linha encadeada com a data a escolha. O
    # `audit_heads` entra pela mesma razao das de eventos: um privilegio de
    # coluna a mais nela seria invisivel na matriz de tabela, e escrever na
    # cabeca da cadeia e exactamente o que ninguem pode.
    "audit_log",
    "audit_heads",
    # KAM-013: as duas da entrada. O `inbound_events` **tem** privilegio por
    # coluna (o `UPDATE` e so `processado_at`); o `unrouted_events` entra pela
    # mesma razao das de eventos — um `GRANT SELECT (payload)` ao `kamba_app`
    # seria invisivel na matriz de tabela, e e exactamente o que ninguem pode.
    "inbound_events",
    "unrouted_events",
    # KAM-015: as duas da saida, e entram por uma razao **medida**. A mutacao
    # «a aplicacao passa a poder reescrever a chave de idempotencia» —
    # acrescentar `idempotency_key` as colunas de `UPDATE` de `kamba_app` —
    # **sobreviveu** a primeira volta da prova: a matriz de tabela nao ve um
    # privilegio de coluna a mais, e a verificacao por coluna que havia
    # confirmava que as cinco declaradas estavam concedidas sem exigir que nao
    # houvesse uma sexta. Reescrever a `idempotency_key` de uma linha que passou
    # e faze-la voltar a passar — a idempotencia deste ticket inteiro cai por
    # um `GRANT` de uma palavra.
    "outbound_messages",
    "message_templates",
    # KAM-019: as duas do handoff, pela mesma razao medida no KAM-015 — a
    # matriz de tabela nao ve um privilegio de coluna a mais, e uma mutacao que
    # acrescente uma coluna ao `GRANT UPDATE` sobrevive sem isto.
    "handoffs",
    "handoff_accounts",
    "media_assets",
    # KAM-021: pela mesma razao — a matriz de tabela nao ve um privilegio de
    # coluna a mais, nem a **ausencia** de um.
    "channel_quality_log",
    # KAM-022: as duas, pela mesma razao.
    "consent_event",
    "consent_texts",
    # KAM-016: pela mesma razao, e aqui o que se prende e a **ausencia** de
    # qualquer `UPDATE` — uma mutacao que acrescente um `GRANT UPDATE (fase)` a
    # `kamba_app` sobrevive sem esta linha, e com ela morre.
    "channel_onboarding",
    # KAM-017: pela mesma razao, e aqui o que se prende e a **presenca** da
    # lista exacta — uma mutacao que acrescente o `channel_id` ao `GRANT UPDATE`
    # sobrevive sem esta linha, e com ela morre.
    "channel_coexistence",
    # KAM-029: e **a mesma razao medida no KAM-015**, com outro nome de coluna.
    # Ali era «a aplicacao passa a poder reescrever a chave de idempotencia»;
    # aqui e o `args_hash`, e a consequencia e pior: a recusa
    # `INTENT_REUSED_WITH_DIFFERENT_CONTENT` do criterio 3 existe para apanhar
    # um `cart_id` reutilizado com outro conteudo, e um `GRANT UPDATE
    # (args_hash)` a mais deixava quem a ia accionar reescrever a prova e
    # passar. Nenhuma matriz de tabela ve isso.
    "tool_idempotency",
    # KAM-028, posta aqui pelo KAM-029 (divida **111**): a `tool_audit` tem
    # `INSERT` **por coluna** desde que nasceu e nunca entrou nesta lista, pelo
    # que uma coluna a mais naquele `GRANT` era invisivel em qualquer matriz.
    #
    # E o que uma coluna a mais daria e exactamente o que a propria revisao
    # `0021` escreve que ninguem pode: um `GRANT INSERT (ts)` punha o chamador a
    # escolher o instante da sua propria linha de auditoria («uma coluna que
    # nenhum chamador pode escrever e uma coluna que nenhum chamador tenta
    # escrever — e o `ts` de uma linha de auditoria nao e do chamador»), e um
    # `GRANT INSERT (id)` deixava-o escolher a ordem, que e o que torna a
    # cobertura do critero 5 daquele ticket ponderavel.
    #
    # Encontrada a declarar a `tool_idempotency` e a olhar para a vizinha.
    "tool_audit",
    # KAM-030, pela mesma razao e no mesmo dia: a `dat.llm_call_log` nasce com
    # `INSERT` por coluna, e entrar aqui de inicio e mais barato do que uma
    # divida a fechar tres linhas de versao depois.
    "llm_call_log",
    # KAM-412: a contagem escreve-se por coluna.
    "procura_dia",
    # KAM-014 e KAM-018, e esta entrou **medida**, como a `outbound_messages`.
    # A matriz de `conversations` esta escrita em `COLUNAS_POR_PAPEL` desde o
    # KAM-018, com as quatro colunas de `UPDATE` do `kamba_app` e um comentario
    # longo sobre as quatro que ficam de fora — e **nunca foi lida**, porque a
    # tabela nao estava nesta lista. Dados mortos: o
    # `test_privilegios_por_coluna_nas_tabelas_com_matriz` so itera esta tupla.
    #
    # O preco esta medido: a mutacao `modos 0016: a app perde o UPDATE do mode`
    # — tirar o `mode` das colunas que a `0016` concede — **sobreviveu** a noite
    # de 2026-10-26. A matriz de tabela nao a podia ver (ali `conversations` diz
    # `{"SELECT", "INSERT"}`, e o `has_table_privilege` devolve `false` para
    # `UPDATE` com ou sem o `GRANT` por coluna), e nenhum teste da suite `tests`
    # tentava um `UPDATE platform.conversations`. Com esta linha, a entrada
    # passa a ser afirmada nos **dois** sentidos, e cobre tambem o par de
    # `kamba_identity`, hoje igualmente morto.
    #
    # A propria `0016` aponta para um ficheiro que nao existe —
    # «Medido em `db/tests/test_modos_privilegios.py`» — e e essa a raiz.
    "conversations",
    # KAM-047: a `servicos.bookings` nasce com `UPDATE` **por coluna**, e entra
    # aqui de inicio pela razao que a `llm_call_log` escreveu — e mais uma, que e
    # desta tabela. O que uma coluna a mais daria: com `inicio_at` ou `fim_at` no
    # `GRANT`, a aplicacao movia uma marcacao de um intervalo para outro com um
    # `UPDATE`, e a restricao de exclusao do intervalo novo **nao** era
    # confrontada pela via que o codigo usa — a barreira do criterio 1 cai por um
    # `GRANT` de uma palavra, sem que matriz de tabela nenhuma o veja.
    #
    # As outras tres de `servicos` **nao** entram: nao tem privilegio de coluna
    # nenhum, e uma linha de matriz de coluna para uma tabela cujos `GRANT` sao
    # todos ao nivel da tabela repetia o que a matriz de tabela ja afirma.
    "bookings",
    # KAM-053: as **tres** tabelas que a revisao `0029` traz a esta lista, e
    # cada uma por uma razao diferente.
    #
    # O `payment_callbacks_inbox` tem `UPDATE` **por coluna** para dois papeis,
    # e o que uma coluna a mais daria esta escrito em `COLUNAS_POR_PAPEL`: com
    # o `body` no `GRANT`, quem atende a rede reescrevia o corpo depois de o
    # HMAC ter sido verificado. Nenhuma matriz de tabela ve isso.
    #
    # A `payment_accounts` **entra agora e nao na `0027`**, e e a divida 111
    # outra vez: ali os `GRANT` eram todos ao nivel da tabela e a linha nao
    # fazia falta; a `0029` da-lhe o primeiro `GRANT` por coluna — as sete do
    # `kamba_pay_hooks` —, e sem esta entrada um `GRANT SELECT
    # (credenciais_ref)` a mais era invisivel em qualquer matriz. E a coluna
    # que guarda o caminho das credenciais do facilitador, lida pelo papel que
    # atende a rede.
    #
    # A `payment_events` entra **sem ter privilegio de coluna nenhum**, pela
    # razao das de eventos e com a forca com que ela aqui vale mais: o que se
    # prende e a **ausencia**. Ninguem tem `INSERT` nesta tabela, e um
    # `GRANT INSERT (tenant_id, charge_id, ...)` por coluna a `kamba_app` nao
    # aparecia no `has_table_privilege` — abria uma segunda porta de escrita no
    # ledger sem que a matriz de tabela, o `deny_mutation` ou o
    # `secdef_allowlist` dissessem nada. E a porta que este ticket existe para
    # nao ter.
    #
    # A `payment_charges` entra pela **mesma** razao da `payment_events`, e a
    # primeira versao desta lista deixou-a de fora a escrever que a matriz de
    # tabela bastava. Nao basta, e e o defeito exacto que esta lista existe para
    # apanhar: um `GRANT UPDATE (estado) ON payment_charges TO kamba_app` nao
    # aparece no `has_table_privilege`, e com ele a aplicacao escrevia `paga`
    # sem passar pela `append_payment_event` — a barreira que o DoD do bloco
    # mede («nao existe caminho de codigo que escreva `paga` fora de
    # `append_payment_event`») cai por um `GRANT` de uma palavra, e nenhuma das
    # tres camadas da revisao a ve (o `deny_mutation` e da `payment_events`,
    # nao desta).
    #
    # A `payment_outbox_map` entra pela razao das de eventos: nenhum papel tem
    # `UPDATE` nela — encher a tabela e `INSERT` do lote, corrigir uma linha e
    # apagar e inserir — e um privilegio de coluna a mais era invisivel.
    "payment_callbacks_inbox",
    "payment_accounts",
    "payment_charges",
    "payment_events",
    "payment_outbox_map",
    # KAM-248: as provas do encerramento tem `INSERT` e `UPDATE` por coluna para a
    # aplicacao e `SELECT (tenant_id)` para o lote. Um `GRANT UPDATE (prova)` a
    # mais trocava o OTP pelo e-mail depois de emitido, e um `GRANT SELECT
    # (segredo_hmac)` ao lote era invisivel na matriz de tabela. As tres a que a
    # `0101` da o `DELETE` entram pela mesma razao: o `SELECT (tenant_id)` do lote
    # no desafio e nas revogacoes nao se via em matriz nenhuma.
    "offboarding_prova",
    "onboarding_otp",
    "painel_revogacao",
    "onboarding_guia",
    # KAM-531: um `GRANT UPDATE (expira_at)` a mais dava ao lote uma chave que nao acaba.
    "kyc_acesso",
    "onboarding_aviso",
    # KAM-425: um `GRANT UPDATE (valor)` a mais reescrevia o historico de quem
    # mudou o que, e um `GRANT INSERT (criado_at)` deixava-o datar para tras.
    "tenant_settings",
    # KAM-390: um `GRANT UPDATE (criado_por)` a mais mudava quem responde pelos
    # precos na auditoria de uma importacao em curso.
    "catalog_imports",
    # KAM-396: um `GRANT UPDATE (tenant_id)` a mais dava a zona de uma loja a outra.
    "delivery_zones",
    # KAM-397: o mesmo, com o ponto de levantamento.
    "pickup_points",
    # KAM-391: um `GRANT UPDATE (quantidade)` a mais dava a aplicacao subir o stock de um ponto.
    "stock_points",
    "stock_levels",
    # KAM-404: um `GRANT UPDATE (desfecho)` a mais reescrevia o que o dono decidiu, e um
    # `GRANT UPDATE (valor_minor)` o que o banco disse.
    "refund_decisions",
    "bank_entries",
    # KAM-438: um `GRANT UPDATE (contact_id)` a mais mandava o lembrete de um
    # cliente a outro.
    "reminders",
    # KAM-393: um `GRANT UPDATE (contact_id)` a mais dava o carrinho de um cliente a outro.
    "saved_carts",
    # KAM-433: um `GRANT UPDATE (prazo)` a mais deixava o painel encurtar as 72 h.
    "payment_confirmer_requests",
    # KAM-433: um `GRANT INSERT (operador)` a mais dava ao lote a aprovacao da outra pessoa.
    "retained_payment_reviews",
    # KAM-402: um `GRANT UPDATE (iban)` a mais mudava a conta depois de o dono ler o codigo.
    "payment_account_changes",
    # KAM-495: um `GRANT UPDATE (levantado_at)` a mais dava ao lote o levantar sozinho.
    "payment_confirmation_suspensions",
    # KAM-533: um `GRANT UPDATE (vista_at)` a mais calava uma anomalia sem ninguem a ver, e um
    # `GRANT UPDATE (tenant_id)` na prova dava-a a outra loja.
    "payment_anomalies",
    "payment_checks",
    "payment_ledger_proofs",
    # KAM-394: um `GRANT SELECT (valor_enc)` a mais punha a cifra ao alcance da aplicacao.
    "contact_details",
    # KAM-406: um `GRANT UPDATE (order_id)` a mais dava a preparacao de uma encomenda a outra.
    "order_preparations",
    "order_preparation_log",
    "order_missing_items",
    # KAM-399: um `GRANT UPDATE (order_id)` a mais dava o pedido de uma encomenda a outra.
    "order_cancel_requests",
    # KAM-411: um `GRANT UPDATE (total_minor)` a mais mudava o que o cliente ja leu.
    "order_corrections",
    # KAM-408: um `GRANT UPDATE (falhas)` a mais apagava a segunda falha.
    "order_deliveries",
    "order_delivery_log",
    # KAM-395: um `GRANT UPDATE (contact_id)` a mais dava a morada de um cliente a outro.
    "delivery_addresses",
    # KAM-475: um `GRANT UPDATE (contact_id)` a mais mandava o aviso de um cliente a outro.
    "held_notices",
)

#: Colunas que `kamba_app` **nao** pode alterar depois do insert, e porque.
#:
#: **As tres do KAM-009 sao de outra natureza das que ja ca estavam.** As
#: anteriores sao identidade, chave ou costura: coisas que nao se alteram
#: porque alterar nao faz sentido. Estas tres nao se alteram porque, se se
#: alterassem, **um tenant decidia o proprio tecto** — a politica de `tenants`
#: e por `id = app.tenant_id` (KAM-004), pelo que a linha que um contexto de
#: tenant ve e a dele. Com `UPDATE (plano)` subia o plano; com
#: `UPDATE (limites, ativo)` em `entitlements` subia os limites ou desligava o
#: entitlement. Sao a unica coisa entre um tenant e o tecto de dinheiro por
#: pedido (ADR-013, ADR-015).
#:
#: Estava «por decidir» desde a emenda 1.4 do dicionario e ficou decidido na
#: 1.17.
#:
#: **O `estado` juntou-se-lhes na revisao adversarial, e nao por simetria.** A
#: primeira versao deixou-o alteravel, escrevendo que retira-lo seria decidir
#: o KAM-091 de fora dele. A revisao mediu a consequencia que essa razao nao
#: dizia: `UPDATE platform.tenants SET estado = 'ativo'` com o proprio
#: contexto passa, e o consumo seguinte e aceite. O criterio 2 manda negar um
#: tenant `onboarding`, `suspenso` ou `encerrado` — e o sujeito da condicao
#: nao pode ser quem a retira. O `verificado_at` fica alteravel: nao e entrada
#: de decisao nenhuma, e volta ao §4 com dono.
IMUTAVEIS_PARA_A_APP = {
    "tenants": {
        "id",         # identidade
        "tipo",       # costura do Fluxo B: `platform` -> `pme` tirava-o da vista da guarda
        "criado_at",  # registo
        "plano",      # KAM-009: o plano manda nos entitlements; quem o altera e o batch
        "estado",     # KAM-009: e a condicao do criterio 2; o sujeito nao a retira
        # KAM-090: so o *trigger* do gate a escreve; com ela o tenant fingia
        # que ja tinha estado activo e saltava a exigencia das versoes vigentes.
        "primeira_activacao_at",
        # KAM-097: a auto-compra compara o comprador com o dono, e o dono
        # anulava-o antes de comprar a si proprio. Escreve-o o provisioning.
        "owner_contact_id",
        # KAM-216: o canal do dono. So a `definir_dono` o escreve, quando o dono
        # muda; com ele o servico punha o painel a mandar o dono para o WhatsApp.
        "owner_channel_wa",
    },
    "tenant_channels": {
        "id",         # identidade
        "tenant_id",  # mover um canal de tenant entregava mensagens de um negocio a outro
        "origem",     # costura do Fluxo B
    },
    "entitlements": {
        "tenant_id",  # chave
        "modulo",     # chave
        "limites",    # KAM-009: subir o proprio tecto
        "ativo",      # KAM-009: desligar o proprio entitlement e o fail-closed com ele
    },
    # KAM-009. O contador so se altera pelo caminho que o faz cumprir o tecto:
    # `valor` e `actualizado_at`, e a funcao `platform.ten_consumir`. O resto
    # e chave.
    "tenant_usage": {
        "tenant_id",
        "chave_limite",
        "periodo",
    },
    # O livro **nao se altera de todo**: uma linha dele e o facto de uma
    # chamada ter acontecido. Reescrever a `quantidade` depois do facto era
    # reescrever o consumo; mudar a `chave_limite` era move-lo de contador.
    # A aplicacao insere e apaga (o desfazer da propria transaccao, quando o
    # tecto recusa), e nao actualiza.
    "usage_ledger": {
        "tenant_id",
        "idempotency_key",
        "chave_limite",
        "periodo",
        "quantidade",
        "criado_at",
    },
    # KAM-013. So `processado_at` se altera, e e o que fecha a janela entre
    # registar e encaminhar. Tudo o mais e a identidade do evento: mudar
    # `kind` ou `event_key` era fazer um evento ja tratado voltar a passar.
    "inbound_events": {
        "id",
        "kind",
        "event_key",
        "waba_id",
        "phone_number_id",
        "recebido_at",
    },
    # A quarentena **nao se altera de todo** pela aplicacao: uma linha dela e
    # o facto de um corpo nao ter encaixado, e quem a tria e quem opera.
    "unrouted_events": {
        "id",
        "kind",
        "event_key",
        "waba_id",
        "phone_number_id",
        "motivo",
        "payload",
        "recebido_at",
        "processado_at",
    },
}


class TestPertencas(ComBase):
    def test_nenhum_dos_tres_papeis_pertence_a_outro_nem_tem_membros(self) -> None:
        """Alem das `PERTENCAS` do bootstrap, que sao uma (KAM-308): o
        `kamba_breakglass` em `pg_use_reserved_connections`."""
        linhas = self.consultar(
            "SELECT g.rolname, m.rolname FROM pg_auth_members a "
            "JOIN pg_roles g ON g.oid = a.roleid JOIN pg_roles m ON m.oid = a.member "
            "WHERE g.rolname = ANY(%s) OR m.rolname = ANY(%s)",
            (list(ligacao.PAPEIS.values()), list(ligacao.PAPEIS.values())),
        )
        self.assertEqual(linhas, [("pg_use_reserved_connections", "kamba_breakglass")])

    def test_o_bootstrap_revoga_uma_pertenca_posta_a_mao(self) -> None:
        """`GRANT kamba_batch TO kamba_app` e o atalho para contornar a RLS."""
        admin = ligacao.ligar("admin")
        admin.autocommit = True
        try:
            cursor = admin.cursor()
            cursor.execute("GRANT kamba_batch TO kamba_app")
            cursor.execute("GRANT kamba_migrator TO kamba_app")
            feito = bootstrap.aplicar()
            self.assertEqual(sum("pertenca revogada" in linha for linha in feito), 2)
            cursor.execute(
                "SELECT count(*) FROM pg_auth_members a "
                "JOIN pg_roles m ON m.oid = a.member WHERE m.rolname = 'kamba_app'"
            )
            self.assertEqual(cursor.fetchone()[0], 0)
        finally:
            admin.close()

    def test_kamba_app_nao_assume_outro_papel(self) -> None:
        cursor = self.ligar("app").cursor()
        # KAM-197: e o `kamba_pay` tambem. Um `SET ROLE kamba_pay` dava ao COM
        # a porta que abre a `refund_cases`, que e exactamente o que o papel
        # existe para lhe negar.
        for papel in ("kamba_migrator", "kamba_batch", "kamba_pay"):
            with self.subTest(papel=papel):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, f"SET ROLE {papel}")

    def test_o_bootstrap_apaga_configuracao_posta_a_mao(self) -> None:
        admin = ligacao.ligar("admin")
        admin.autocommit = True
        try:
            cursor = admin.cursor()
            cursor.execute("ALTER ROLE kamba_app SET search_path = intrusa, public")
            bootstrap.aplicar()
            cursor.execute(
                "SELECT rolconfig FROM pg_roles WHERE rolname = 'kamba_app'"
            )
            self.assertIsNone(cursor.fetchone()[0])
        finally:
            admin.close()


class TestMatrizDePrivilegios(ComBase):
    """A matriz exacta: nem um privilegio a menos, nem um a mais."""

    def test_privilegios_de_tabela(self) -> None:
        # Uma so ligacao para a matriz inteira: uma por celula esgotava as do servidor.
        cursor = self.ligar("admin").cursor()
        for tabela in TABELAS:
            for papel, esperados in ESPERADO_POR_TABELA[tabela].items():
                for privilegio in PRIVILEGIOS_DE_TABELA:
                    with self.subTest(papel=papel, tabela=tabela, privilegio=privilegio):
                        cursor.execute(
                            "SELECT has_table_privilege(%s, %s, %s)",
                            (papel, f"platform.{tabela}", privilegio),
                        )
                        self.assertEqual(cursor.fetchone()[0], privilegio in esperados)

    def test_privilegios_de_tabela_no_servicos(self) -> None:
        """A matriz exacta das quatro da agenda (KAM-047), nos dois sentidos.

        Num teste proprio e nao dentro do `test_privilegios_de_tabela`: aquele
        itera `TABELAS` e qualifica com `platform.`, e as destas vivem noutro
        esquema. O `esquema_de` ja sabe onde; o que faltava era quem iterasse.

        Mede tambem o `USAGE` no esquema, que uma matriz de tabela nao ve: sem
        ele um `GRANT SELECT` nao serve de nada, e **com** ele a mais um papel
        ganha a lista de tabelas de um esquema que nao e dele.
        """
        cursor = self.ligar("admin").cursor()
        for tabela in TABELAS_SERVICOS_COM_MATRIZ:
            esquema = esquema_de(tabela)
            for papel, esperados in ESPERADO_POR_TABELA[tabela].items():
                for privilegio in PRIVILEGIOS_DE_TABELA:
                    with self.subTest(papel=papel, tabela=tabela, privilegio=privilegio):
                        cursor.execute(
                            "SELECT has_table_privilege(%s, %s, %s)",
                            (papel, f"{esquema}.{tabela}", privilegio),
                        )
                        self.assertEqual(cursor.fetchone()[0], privilegio in esperados)

        # Só os dois papéis que escrevem ou leem a agenda têm `USAGE`.
        for papel in (*sorted(ligacao.PAPEIS.values()), "public"):
            with self.subTest(papel=papel, privilegio="USAGE no esquema"):
                cursor.execute(
                    "SELECT has_schema_privilege(%s, 'servicos', 'USAGE')", (papel,)
                )
                esperado = papel in ("kamba_app", "kamba_batch", "kamba_migrator")
                self.assertEqual(cursor.fetchone()[0], esperado)
            with self.subTest(papel=papel, privilegio="CREATE no esquema"):
                cursor.execute(
                    "SELECT has_schema_privilege(%s, 'servicos', 'CREATE')", (papel,)
                )
                self.assertEqual(cursor.fetchone()[0], papel == "kamba_migrator")

    def test_so_a_app_executa_o_varrimento_dos_holds(self) -> None:
        """`servicos.expirar_holds` e do `kamba_app`, e de ninguem mais.

        **Nem do `kamba_batch`**, que seria o palpite natural para um
        varrimento. A razao e o outbox: a funcao emite `booking.cancelled` por
        `platform.evt_emitir`, e o `EXECUTE` dessa funcao foi **so** do
        `kamba_app` desde a `0004` (ele e o produtor) ate a revisao dos eventos
        do tenant (KAM-092), que o deu tambem ao `kamba_batch` para as portas do
        tenant. Quando o varrimento nasceu, como `kamba_batch` falhava no
        `evt_emitir` depois de ja ter alterado o estado — e ficavam holds
        libertados sem evento nenhum, que e exactamente o que o criterio 3 pede
        que nao aconteca. Corre na aplicacao, sob o contexto do tenant, e e isso
        que este ensaio prende.

        **E nao do `PUBLIC`**, que e a omissao do PostgreSQL para cada funcao
        nova: deixa-la assim dava a um papel sem privilegio em `bookings` uma
        forma de a tentar alterar — recusada pela RLS, mas o caminho nao tem de
        existir.
        """
        linhas = self.consultar(
            "SELECT r.papel, has_function_privilege("
            "         r.papel, 'servicos.expirar_holds(integer)', 'EXECUTE') "
            "  FROM unnest(%s::text[]) AS r(papel) ORDER BY r.papel",
            (list((*sorted(ligacao.PAPEIS.values()), "public")),),
        )
        concedidos = {papel for papel, pode in linhas if pode}
        self.assertEqual(concedidos, {"kamba_app", "kamba_migrator"})

    def test_a_matriz_cobre_todos_os_papeis_do_bootstrap(self) -> None:
        """Um papel novo que ninguem ponha na matriz e um papel por medir."""
        # **O inventario da matriz passou a ter duas origens** (KAM-030): as do
        # `platform` e as do `dat`. A `dat.llm_call_log` tem `GRANT INSERT` por
        # coluna e por isso precisa de linha aqui — e a licao da divida 111, que
        # o `fix` do KAM-029 fechou para a `tool_audit` tres linhas de versao
        # antes. A particao nao entra: nao tem privilegio proprio nenhum.
        # **E passou a ter tres** (KAM-047): as do `platform`, a do `dat` e as
        # quatro do `servicos`. As quatro entram todas, ao contrario do `dat`
        # onde a particao fica de fora: as quatro tem privilegios concedidos
        # **por tabela**, e tres delas tem conjuntos diferentes (ver
        # `_agenda`). Uma tabela nova de `servicos` sem linha aqui falha este
        # teste, que e o proposito — «um papel novo que ninguem ponha na matriz
        # e um papel por medir», e vale igual para uma tabela nova.
        self.assertEqual(
            set(ESPERADO_POR_TABELA),
            set(TABELAS)
            | set(TABELAS_DAT_COM_MATRIZ)
            | set(TABELAS_SERVICOS_COM_MATRIZ),
        )
        for tabela, por_papel in ESPERADO_POR_TABELA.items():
            with self.subTest(tabela=tabela):
                self.assertEqual(
                    set(por_papel) - {"public"}, set(ligacao.PAPEIS.values())
                )

    def test_privilegios_por_coluna_nas_tabelas_com_matriz(self) -> None:
        """Coluna a coluna, nos dois sentidos, para todos os papeis menos o dono.

        `has_column_privilege` tambem responde `true` quando o privilegio e de
        tabela; por isso o esperado e a uniao dos dois. Um `GRANT UPDATE
        (tenant_id)` a `kamba_identity`, um `GRANT SELECT (phone_hmac)` a
        `kamba_app`, ou um `GRANT UPDATE (publicado_at)` a `kamba_app` no outbox
        (KAM-005), aparece aqui como uma coluna a mais.
        """
        # Uma consulta **por tabela**, e nao uma por celula: com as cinco
        # tabelas de eventos (KAM-005) a matriz passou a ter perto de 2 500
        # celulas, e uma ida a base por celula levava a suite ao limite de
        # tempo do gate. O `unnest` cruzado devolve a matriz inteira de uma vez;
        # as asercoes sao as mesmas, celula a celula.
        # Os papeis vem do `ligacao.PAPEIS` e nao de uma tupla escrita a mao:
        # o `kamba_audit` (KAM-012) nasceu e esta lista nao o acompanhou, e um
        # papel que falte aqui e um papel a quem se pode conceder uma coluna
        # sem ninguem ver. E a mesma licao do `EXECUTE` para `PUBLIC`.
        papeis = (*sorted(ligacao.PAPEIS.values()), "public")
        cursor = self.ligar("admin").cursor()
        for tabela in TABELAS_COM_MATRIZ_DE_COLUNA:
            esquema = esquema_de(tabela)
            cursor.execute(
                "SELECT r.papel, c.column_name::text, p.priv, "
                "       has_column_privilege(r.papel, %s, c.column_name, p.priv) "
                "  FROM unnest(%s::text[]) AS r(papel) "
                " CROSS JOIN unnest(%s::text[]) AS p(priv) "
                " CROSS JOIN information_schema.columns c "
                " WHERE c.table_schema = %s AND c.table_name = %s",
                (
                    f"{esquema}.{tabela}",
                    list(papeis),
                    list(PRIVILEGIOS_DE_COLUNA),
                    esquema,
                    tabela,
                ),
            )
            matriz = {(p, c, v): bool(tem) for p, c, v, tem in cursor.fetchall()}
            colunas = sorted({c for _, c, _ in matriz})
            self.assertTrue(colunas, f"{tabela} sem colunas")
            for papel in papeis:
                for privilegio in PRIVILEGIOS_DE_COLUNA:
                    de_tabela = privilegio in ESPERADO_POR_TABELA[tabela][papel]
                    por_coluna = COLUNAS_POR_PAPEL.get((papel, tabela, privilegio), set())
                    self.assertTrue(por_coluna <= set(colunas), "coluna inexistente na matriz")
                    for coluna in colunas:
                        with self.subTest(
                            papel=papel, coluna=f"{tabela}.{coluna}", privilegio=privilegio
                        ):
                            self.assertEqual(
                                matriz[(papel, coluna, privilegio)],
                                de_tabela or coluna in por_coluna,
                            )

    def test_ninguem_pode_passar_privilegios_adiante(self) -> None:
        """Nenhum papel pode re-conceder o que tem: `WITH GRANT OPTION` a zero.

        **Uma consulta, e nao uma por celula**, e isto foi medido. A primeira
        versao abria uma ligacao por `(papel, tabela)` — o `consultar` abre uma
        e so a fecha no `tearDown` — e com as duas tabelas da `0011` as quatro
        vezes vinte e sete passaram do `max_connections` da base descartavel:
        oito celulas morriam com `53300 sorry, too many clients already`, que
        nao e um privilegio a mais nem a menos, e a suite ficava vermelha sobre
        **nada**. Era um defeito latente a espera de uma tabela nova, e e a
        mesma licao que o `test_privilegios_por_coluna_nas_tabelas_com_matriz`
        ja tinha escrito para a matriz de colunas.

        A asserçao e sobre a **lista** dos que teem a opcao, e nao celula a
        celula com `subTest`: a mensagem de falha passa a nomear todos os
        infractores de uma vez, em vez de um por linha de relatorio.
        """
        papeis = ("kamba_app", "kamba_batch", "kamba_resolver", "kamba_identity")
        linhas = self.consultar(
            "SELECT r.papel, t.tabela, "
            "       has_table_privilege(r.papel, 'platform.' || t.tabela, "
            "                           'SELECT WITH GRANT OPTION') "
            "  FROM unnest(%s::text[]) AS r(papel) "
            " CROSS JOIN unnest(%s::text[]) AS t(tabela)",
            (list(papeis), list(TABELAS)),
        )
        self.assertEqual(len(linhas), len(papeis) * len(TABELAS))
        self.assertEqual([(p, t) for p, t, tem in linhas if tem], [])

    def test_update_por_coluna_da_app(self) -> None:
        """Todas as colunas menos as imutaveis — e a lista confere-se nos dois sentidos."""
        for tabela, imutaveis in IMUTAVEIS_PARA_A_APP.items():
            colunas = self.consultar(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'platform' AND table_name = %s",
                (tabela,),
            )
            nomes = {c for (c,) in colunas}
            self.assertTrue(imutaveis <= nomes, f"coluna imutavel inexistente em {tabela}")
            for coluna in sorted(nomes):
                with self.subTest(coluna=f"{tabela}.{coluna}"):
                    pode = self.consultar(
                        "SELECT has_column_privilege('kamba_app', %s, %s, 'UPDATE')",
                        (f"platform.{tabela}", coluna),
                    )[0][0]
                    self.assertEqual(pode, coluna not in imutaveis)

    def test_nao_ha_privilegios_por_omissao(self) -> None:
        """Sem `ALTER DEFAULT PRIVILEGES`: uma tabela nova nao nasce acessivel."""
        self.assertEqual(self.consultar("SELECT count(*) FROM pg_default_acl"), [(0,)])

    def test_public_nao_tem_nada_na_base(self) -> None:
        base = ligacao.alvo().base
        linhas = self.consultar(
            "SELECT has_database_privilege('public', %s, 'TEMPORARY'), "
            "has_database_privilege('public', %s, 'CONNECT'), "
            "has_database_privilege('kamba_app', %s, 'CONNECT'), "
            "has_database_privilege('kamba_app', %s, 'TEMPORARY'), "
            "has_database_privilege('kamba_app', %s, 'CREATE')",
            (base, base, base, base, base),
        )
        self.assertEqual(linhas, [(False, False, True, False, False)])


class TestOQueAAppNaoConsegue(ComBase):
    """O efeito, tentado: cada uma destas instrucoes era aceite na primeira versao."""

    def setUp(self) -> None:
        super().setUp()
        # **As sementes deixaram de ir pela ligacao da aplicacao.** Desde a
        # revisao adversarial do KAM-009 ela nao tem `INSERT` em
        # `entitlements`, e semear com ela era semear com o privilegio que
        # esta classe existe para provar que nao existe. Vao por uma ligacao
        # de administrador em `autocommit`, e apagam-se no fim.
        self._semente = ligacao.ligar("admin")
        self._semente.autocommit = True
        semente = self._semente.cursor()
        self.tenant = factories.tenant(semente)
        self.canal = factories.canal(semente, self.tenant)
        factories.entitlement(semente, self.tenant, limites={"msgs_ai_mes": 10})
        self.addCleanup(self._apagar_a_semente)

        self.conexao = self.ligar("app")
        self.cursor = self.conexao.cursor()
        # O contexto vinha da fabrica, que agora corre noutra ligacao.
        factories.contexto(self.cursor, self.tenant)

    def _apagar_a_semente(self) -> None:
        cursor = self._semente.cursor()
        try:
            for tabela in (
                "usage_ledger", "tenant_usage", "entitlements", "tenant_channels"
            ):
                cursor.execute(
                    f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,)
                )
            cursor.execute(
                "DELETE FROM platform.tenants WHERE id = %s", (self.tenant,)
            )
        finally:
            self._semente.close()

    def test_nao_apaga_linhas_de_tabela_nenhuma(self) -> None:
        """Dicionario §2: «soft delete: estado, nunca DELETE». Nas sete tabelas."""
        for tabela in TABELAS:
            with self.subTest(tabela=tabela):
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE, self.cursor, f"DELETE FROM platform.{tabela}"
                )

    def test_nao_muda_o_tipo_de_um_tenant(self) -> None:
        """Um tenant `platform` que passasse a `pme` saia da vista da guarda."""
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE,
            self.cursor,
            "UPDATE platform.tenants SET tipo = 'courier' WHERE id = %s",
            (self.tenant,),
        )

    def test_nao_move_um_canal_para_outro_tenant(self) -> None:
        outro = factories.tenant(self.cursor)
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE,
            self.cursor,
            "UPDATE platform.tenant_channels SET tenant_id = %s WHERE id = %s",
            (outro, self.canal),
        )

    def test_nao_muda_a_origem_de_um_canal(self) -> None:
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE,
            self.cursor,
            "UPDATE platform.tenant_channels SET origem = 'plataforma' WHERE id = %s",
            (self.canal,),
        )

    def test_nao_cria_tabelas_temporarias(self) -> None:
        """O criterio diz «`CREATE TABLE` sob `kamba_app` falha», sem excepcao."""
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, self.cursor, "CREATE TEMP TABLE t_app (x integer)"
        )

    def test_continua_a_poder_o_que_deve(self) -> None:
        """A correccao nao pode ter tirado a aplicacao o que ela precisa."""
        # O `estado` **saiu** desta lista com a revisao adversarial: a
        # aplicacao continua a alterar o nome e o resto do perfil, e quem
        # mexe no estado do tenant e o `kamba_batch` (ver
        # `test_nao_consegue_retirar_a_condicao_do_criterio_2`).
        self.cursor.execute(
            "UPDATE platform.tenants SET nome = 'Outro nome' WHERE id = %s",
            (self.tenant,),
        )
        self.cursor.execute(
            "UPDATE platform.tenant_channels SET estado = 'ativo', "
            "quality_rating = 'GREEN' WHERE id = %s",
            (self.canal,),
        )
        # O `UPDATE` de `entitlements` **saiu daqui com o KAM-009**, e a
        # substituicao nao e cosmetica: o que a aplicacao precisa de poder
        # fazer com entitlements e **consumir contra eles**, nao reescreve-los.
        # Quem os reescreve e o `kamba_batch` — ver `TestOBatch` abaixo.
        self.cursor.execute(
            "SELECT aceite, valor FROM platform.ten_consumir("
            "  %s, 'msgs_ai_mes', 1, %s)",
            (self.tenant, f"canario-{self.tenant}"),
        )
        aceite, valor = self.cursor.fetchone()
        self.assertTrue(aceite, "a aplicacao tem de conseguir consumir um limite")
        self.assertEqual(valor, 1)
        self.cursor.execute(
            "SELECT count(*) FROM platform.tenant_channels WHERE tenant_id = %s",
            (self.tenant,),
        )
        self.assertEqual(self.cursor.fetchone()[0], 1)

    def test_nao_consegue_subir_o_proprio_tecto(self) -> None:
        """A decisao do KAM-009, pelo lado que interessa.

        Nao basta que o `has_column_privilege` diga nao: o que isto mede e o
        que acontece quando a aplicacao **tenta**, com o seu proprio contexto
        de tenant, que e o caso real — a politica de `tenants` e por
        `id = app.tenant_id`, pelo que a linha que ela ve e a dela.

        **O `INSERT` estava em falta, e era um critico.** Esta lista tinha
        tres `UPDATE`s e nenhum `INSERT`, e a revisao adversarial mediu a
        porta que isso deixava aberta: com `WITH CHECK (tenant_id =
        app.tenant_id)`, um tenant **insere a propria linha** de
        `entitlements` com o tecto que quiser, e um pedido de 500 000 000 que
        era negado passa a ser aceite. Nao e preciso subir o proprio tecto se
        se pode criar um. Um teste que so sabe nomear um verbo prova um
        verbo.
        """
        for instrucao, argumentos in (
            ("UPDATE platform.tenants SET plano = 'ilimitado' WHERE id = %s",
             (self.tenant,)),
            ("UPDATE platform.entitlements SET limites = '{\"msgs_ai_mes\": 999999}'::jsonb "
             "WHERE tenant_id = %s", (self.tenant,)),
            ("UPDATE platform.entitlements SET ativo = false WHERE tenant_id = %s",
             (self.tenant,)),
            # O critico: criar um entitlement em vez de alterar o que ha.
            ("INSERT INTO platform.entitlements (tenant_id, modulo, limites, ativo) "
             "VALUES (%s, 'auto', '{\"valor_max_pedido_minor\": 900000000000}'::jsonb, true)",
             (self.tenant,)),
            # E a variante que nem precisa de nomear um modulo novo: declarar
            # uma chave que nenhum modulo activo declarava, onde o minimo de
            # um conjunto de um elemento e esse elemento.
            ("INSERT INTO platform.entitlements (tenant_id, modulo, limites) "
             "VALUES (%s, 'catalogo', '{\"msgs_ai_mes\": 999999}'::jsonb)",
             (self.tenant,)),
        ):
            with self.subTest(instrucao=instrucao.split(" SET ")[0][:48]):
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE, self.cursor, instrucao, argumentos
                )

    def test_nao_consegue_retirar_a_condicao_do_criterio_2(self) -> None:
        """Um tenant `suspenso` nao se reactiva a si proprio.

        O criterio 2 manda negar `onboarding`, `suspenso` e `encerrado`. A
        revisao adversarial mediu que a aplicacao fazia
        `UPDATE platform.tenants SET estado = 'ativo'` com o proprio
        contexto e o consumo seguinte era aceite: o sujeito da condicao
        retirava a condicao. O `UPDATE (estado)` saiu da lista da `0007`.
        """
        for estado in ("ativo", "onboarding", "encerrado"):
            with self.subTest(estado=estado):
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE,
                    self.cursor,
                    "UPDATE platform.tenants SET estado = %s WHERE id = %s",
                    (estado, self.tenant),
                )

    def test_nao_consegue_zerar_o_proprio_contador(self) -> None:
        """O terceiro critico: `UPDATE (valor)` nao diz em que direccao.

        A aplicacao precisa de `UPDATE (valor, actualizado_at)` para o
        `ON CONFLICT DO UPDATE` da `ten_consumir`; o privilegio nao sabe
        exprimir «so sobe», e o trigger `tenant_usage_so_sobe` sabe. Sem ele,
        medido: consumir dez contra um tecto de dez, pôr o contador a zero, e
        consumir outros dez.
        """
        self.cursor.execute(
            "SELECT aceite FROM platform.ten_consumir(%s, 'msgs_ai_mes', 10, %s)",
            (self.tenant, f"zerar-{self.tenant}"),
        )
        self.assertTrue(self.cursor.fetchone()[0])
        for instrucao in (
            "UPDATE platform.tenant_usage SET valor = 0",
            "UPDATE platform.tenant_usage SET valor = valor - 1",
        ):
            with self.subTest(instrucao=instrucao):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.cursor, instrucao)
        # E o caminho legitimo continua aberto: subir.
        self.cursor.execute("UPDATE platform.tenant_usage SET valor = valor")
        self.cursor.execute(
            "SELECT valor FROM platform.tenant_usage WHERE tenant_id = %s",
            (self.tenant,),
        )
        self.assertEqual(self.cursor.fetchone()[0], 10)


class TestOBatch(ComBase):
    def test_apaga_e_altera_tudo(self) -> None:
        """Retencao e correccoes sao do `kamba_batch`, auditado (doc 08 §3.3)."""
        cursor = self.ligar("batch").cursor()
        tenant = factories.tenant(cursor, tipo="platform")
        factories.entitlement(cursor, tenant)
        cursor.execute("UPDATE platform.tenants SET tipo = 'pme' WHERE id = %s", (tenant,))
        cursor.execute("DELETE FROM platform.entitlements WHERE tenant_id = %s", (tenant,))
        cursor.execute("DELETE FROM platform.tenants WHERE id = %s", (tenant,))


#: **Quem executa cada funcao da base, e mais ninguem** (KAM-286).
#:
#: Uma entrada por funcao, com a chave `esquema.nome`, dos esquemas que as
#: revisoes criam; as funcoes de extensoes (`vector`, `pg_trgm`) nao entram,
#: porque nao sao desta base. O valor sao os papeis com `EXECUTE` **alem do
#: dono** (`kamba_migrator`, que o tem sempre). `public` nunca aparece: nenhuma
#: funcao da plataforma fica com a omissao do PostgreSQL, que da o `EXECUTE` a
#: todos os papeis da instancia.
#:
#: As funcoes de *trigger* ficam com `set()`: o PostgreSQL nao verifica o
#: `EXECUTE` quando um *trigger* dispara, e uma funcao de *trigger* nao se chama
#: directamente.
#:
#: **Uma revisao que cria uma funcao acrescenta aqui a sua entrada** — e o que
#: o `db/migrations/README.md` pede. Sem ela, o
#: `TestExecutePorFuncao.test_cada_funcao_tem_exactamente_os_papeis_da_lista`
#: avermelha: uma funcao a mais, a menos ou com outro papel e uma divergencia.
EXECUTE_POR_FUNCAO: dict[str, set[str]] = {
    # dat
    "dat.llm_call_log_imutavel": set(),
    # idx
    "idx.candidatos": {"kamba_app"},
    "idx.f_exigir_termo_medido": set(),
    "idx.f_recusar_alteracao_de_relatorio": set(),
    "idx.f_recusar_alteracao_de_versao": set(),
    "idx.f_registar_norm_versao": set(),
    "idx.f_unaccent": {"kamba_app"},
    # platform
    # KAM-663.
    "platform.abandono_por_passo": {"kamba_app"},
    "platform.abrir_caso_de_reembolso": {"kamba_pay"},
    "platform.advance_case": {"kamba_batch"},
    "platform.append_payment_event": {"kamba_app", "kamba_pay", "kamba_pay_encomendas"},
    "platform.aprovacao_em_falta": {"kamba_batch"},
    "platform.assert_beneficiary": set(),
    "platform.audit_append": {"kamba_app", "kamba_batch", "kamba_identity"},
    "platform.audit_encadear": set(),
    # KAM-601: so quem audita, e a leitura fica no registo.
    "platform.audit_leitura_abrir": {"kamba_audit"},
    "platform.audit_leitura_linhas": {"kamba_audit"},
    "platform.audit_log_imutavel": set(),
    "platform.audit_row_hash": {"kamba_audit", "kamba_batch"},
    "platform.bank_entries_auditar": set(),
    "platform.bank_entries_guardar": set(),
    "platform.billing_cobranca_de_ciclo_vivo": set(),
    "platform.billing_confirmar_ops": {"kamba_pay"},
    "platform.billing_cycle_pagar": set(),
    "platform.billing_cycle_transitar": set(),
    "platform.billing_papel_no_ledger": set(),
    # KAM-484: o portao do acesso de excepcao le e decide pagamentos, e mais ninguem.
    "platform.breakglass_ler": {"kamba_breakglass"},
    "platform.breakglass_registar": {"kamba_breakglass"},
    # KAM-651: a pagina dos gestores abre uma leitura e le-a. E escreve quem entra (KAM-652).
    "platform.gestao_leitura_abrir": {"kamba_gestao"},
    "platform.gestao_leitura_linhas": {"kamba_gestao"},
    "platform.gestao_entrada_registar": {"kamba_gestao"},
    "platform.gestao_leituras_encadear": {"kamba_batch"},
    # KAM-654: as decisoes assinadas entram por uma porta, e a auditoria confere-as.
    "platform.gestao_decidir": {"kamba_gestao_porteiro"},
    "platform.gestao_assinaturas_ler": {"kamba_audit"},
    "platform.gestao_com_vista": set(),
    "platform.gestao_mensalidades": set(),
    "platform.gestao_custos": set(),
    "platform.gestao_decididos": set(),
    "platform.gestao_assinaturas_imutavel": set(),
    "platform.canais_com_aviso": {"kamba_resolver"},
    "platform.canais_do_waba": {"kamba_resolver"},
    "platform.dlq_descartar_pagamento": {"kamba_breakglass"},
    "platform.dlq_pagamento_pela_porta": set(),
    "platform.catalog_ingestions_transicao": set(),
    "platform.churn_dono_at": {"kamba_batch"},
    "platform.churn_sinais": {"kamba_batch"},
    "platform.commission_accrual_verificar": set(),
    # KAM-433: a prova e o aviso sao do AGR, o registo do lote, e o pedido e a retirada do painel.
    "platform.conta_bancaria_cancelar": {"kamba_identity"},
    "platform.conta_bancaria_confirmar": {"kamba_app"},
    "platform.conta_bancaria_pedir": {"kamba_identity"},
    # KAM-616: so quem tem o numero da loja, e a segunda chama a `conta_bancaria_confirmar` por dentro.
    "platform.conta_bancaria_confirmar_por_sms": {"kamba_identity"},
    "platform.conta_bancaria_sms_guardar": {"kamba_identity"},
    "platform.dono_no_numero_da_loja": {"kamba_identity"},
    "platform.confirmador_avisado": {"kamba_app"},
    "platform.confirmador_cancelar": {"kamba_identity"},
    "platform.confirmador_do_dono": {"kamba_batch"},
    "platform.confirmador_pedir": {"kamba_identity"},
    "platform.confirmador_por_avisar": {"kamba_app"},
    "platform.confirmador_provar": {"kamba_app"},
    "platform.confirmador_registar": {"kamba_batch"},
    "platform.confirmador_retirar": {"kamba_identity"},
    "platform.contact_xtenant_esquecer": set(),
    "platform.contact_xtenant_purgar": {"kamba_batch"},
    "platform.content_items_transicao": set(),
    "platform.conteudo_sha256_do_produto": {"kamba_app", "kamba_batch"},
    "platform.contract_acceptance_imutavel": set(),
    "platform.contract_acceptance_preparar": set(),
    "platform.contract_document_imutavel": set(),
    "platform.contrato_em_falta": {"kamba_app", "kamba_audit", "kamba_batch"},
    "platform.contrato_evidencia": {"kamba_app"},
    "platform.conversations_is_test_nasce_falso": set(),
    "platform.definir_dono": {"kamba_identity"},
    "platform.delivery_zones_auditar": set(),
    "platform.delivery_zones_guardar": set(),
    "platform.deny_mutation": set(),
    "platform.dpa_em_falta": {"kamba_batch"},
    # KAM-416.
    "platform.estado_da_venda": {"kamba_app"},
    "platform.evento_emitido": {"kamba_batch"},
    "platform.evt_emitir": {"kamba_app", "kamba_batch", "kamba_pay_encomendas"},
    "platform.evt_limpar_consumidos": {"kamba_batch"},
    "platform.evt_limpar_dlq": {"kamba_batch"},
    "platform.exigir_dupla_de_ops": set(),
    "platform.exigir_fase_manual": set(),
    "platform.experimento_coorte": {"kamba_batch"},
    "platform.experimento_h10": {"kamba_batch"},
    "platform.experimento_h11": {"kamba_batch"},
    "platform.experimento_so_acrescenta": set(),
    "platform.experimento_valores": {"kamba_batch"},
    "platform.fechar_caso_de_reembolso": {"kamba_pay"},
    "platform.guia_caso_por_phone_number_id": {"kamba_app"},
    "platform.handoffs_largar_mensagem": set(),
    "platform.image_jobs_transicao": set(),
    "platform.iban_angolano": {"kamba_batch"},
    "platform.loja_a_encerrar": {"kamba_app"},
    "platform.manual_anexar": {"kamba_app"},
    "platform.manual_confirmar": {"kamba_app"},
    "platform.manual_declarar": {"kamba_app"},
    "platform.manual_expirar_confirmacao": {"kamba_app", "kamba_batch"},
    "platform.manual_janela": {"kamba_app", "kamba_batch"},
    "platform.manual_reverter": {"kamba_app"},
    "platform.manual_so_encomenda": set(),
    "platform.module_cost_gravar": {"kamba_batch"},
    "platform.module_cost_ledger_recusar": set(),
    "platform.next_state": {"kamba_app", "kamba_batch"},
    "platform.numerario_receber": {"kamba_app"},
    "platform.cobranca_manual_em_conversa": {"kamba_pay_encomendas"},
    # KAM-403 (revisao dos pagamentos incompletos): o canal recebe e recusa, o `pay` so pergunta.
    # KAM-433: o alerta e a lista leem pelo papel do lote. Decidir e do portao (KAM-484).
    "platform.pagamentos_retidos": {"kamba_batch"},
    "platform.retido_decidir": {"kamba_breakglass"},
    "platform.revisao_nome_decidir": {"kamba_breakglass"},
    # KAM-529: o dono ve e recorre pelo painel, e uma pessoa decide.
    "platform.loja_limitacao": {"kamba_app"},
    "platform.loja_recorrer_da_limitacao": {"kamba_app"},
    "platform.revisao_limitacao_decidir": {"kamba_breakglass"},
    # KAM-540: uma pessoa responde aos casos que nenhuma outra lista mostra.
    "platform.revisao_caso_responder": {"kamba_breakglass"},
    # KAM-650: o que mudou na conta de uma loja; so a `breakglass_ler` a chama, como dona.
    "platform.caso_da_conta": set(),
    # KAM-546: uma pessoa publica os contratos; a do lote e de *trigger*.
    "platform.contratos_por_publicar": {"kamba_breakglass"},
    "platform.contrato_publicar": {"kamba_breakglass"},
    "platform.contract_document_do_lote": set(),
    # KAM-533: o lote le o que a verificacao precisa, e uma pessoa diz que viu.
    "platform.anomalia_marcar_vista": {"kamba_breakglass"},
    "platform.confirmadores_das_anomalias": {"kamba_batch"},
    "platform.projeccoes_divergentes": {"kamba_batch"},
    # KAM-081: o custo de cada loja, na consola.
    "platform.custo_das_lojas_ler": {"kamba_breakglass"},
    # KAM-534: a mensalidade. As tres primeiras sao da base; as outras, da consola.
    "platform.mensalidade_parcelas": {"kamba_app", "kamba_pay", "kamba_batch"},
    "platform.mensalidade_proximo_inicio": {"kamba_app", "kamba_pay", "kamba_batch"},
    "platform.billing_parcelas_somam": set(),
    "platform.mensalidades_ler": {"kamba_breakglass"},
    "platform.mensalidade_aprovar": {"kamba_breakglass"},
    "platform.mensalidade_acrescentar": {"kamba_breakglass"},
    "platform.mensalidade_acabar": {"kamba_breakglass"},
    # KAM-439: o plano de uma loja.
    "platform.loja_mudar_plano": {"kamba_breakglass"},
    "platform.mensalidade_avisado": {"kamba_breakglass"},
    # KAM-605: o dono diz que transferiu, e uma pessoa responde.
    "platform.mensalidade_declarar": {"kamba_app"},
    "platform.mensalidade_declaracoes_ler": {"kamba_breakglass"},
    "platform.mensalidade_nao_encontrada": {"kamba_breakglass"},
    "platform.mensalidade_conta_propor": {"kamba_breakglass"},
    "platform.mensalidade_conta_confirmar": {"kamba_breakglass"},
    # KAM-556: duas pessoas devolvem a loja ao dono, e so quem lhe troca o numero procura o codigo.
    "platform.dono_recuperacoes_ler": {"kamba_breakglass"},
    "platform.dono_recuperacao_abrir": {"kamba_breakglass"},
    "platform.dono_recuperacao_confirmar": {"kamba_breakglass"},
    "platform.dono_recuperacao_parar": {"kamba_breakglass"},
    "platform.dono_recuperacao_procurar": {"kamba_identity"},
    # KAM-558: duas pessoas gravam a autorizacao da APD.
    # KAM-677: duas pessoas dizem que a loja existe, e onde.
    "platform.visitas_ler": {"kamba_breakglass"},
    "platform.visita_registar": {"kamba_breakglass"},
    "platform.visita_confirmar": {"kamba_breakglass"},
    "platform.visita_anular": {"kamba_breakglass"},
    "platform.autorizacoes_ler": {"kamba_breakglass"},
    "platform.autorizacao_propor": {"kamba_breakglass"},
    "platform.autorizacao_confirmar": {"kamba_breakglass"},
    "platform.autorizacao_retirar": {"kamba_breakglass"},
    "platform.revisao_documentos_ler": {"kamba_breakglass"},
    "platform.revisao_documentos_abrir": {"kamba_breakglass"},
    "platform.revisao_documentos_decidir": {"kamba_breakglass"},
    # KAM-530: uma pessoa repete ou desfaz a criacao de uma loja que parou.
    "platform.revisao_saga_decidir": {"kamba_breakglass"},
    # KAM-495 (revisao das confirmacoes paradas): a operacao para e levanta; a aplicacao e o painel so
    # perguntam se esta parada.
    "platform.confirmacao_parada": set(),
    "platform.primeira_anulada": {"kamba_app"},
    "platform.confirmacoes_levantar": {"kamba_breakglass"},
    "platform.confirmacoes_suspender": {"kamba_breakglass"},
    "platform.confirmacoes_suspensas": {"kamba_app", "kamba_identity"},
    "platform.confirmacoes_suspensas_trancar": set(),
    # KAM-570 (`0200`): so os identificadores das fichas juntas as que o lote ja tem. A `contacts` continua fechada.
    "platform.fichas_do_mesmo_cliente": {"kamba_batch"},
    # KAM-676: o que a loja tem pago e por entregar, e se mais uma cabe.
    "platform.por_entregar": {"kamba_app"},
    "platform.por_entregar_cabe": {"kamba_app", "kamba_pay_encomendas"},
    "platform.caso_do_nao_recebi": set(),
    "platform.especie_do_nao_recebi": {"kamba_batch"},
    "platform.pagamento_manual_receber": {"kamba_app"},
    "platform.pagamento_manual_recusar": {"kamba_app"},
    "platform.confirmacao_manual_por_responder": {"kamba_pay_encomendas"},
    "platform.confirmacao_manual_sem_resposta": {"kamba_pay_encomendas"},
    "platform.cobranca_com_recebido": {"kamba_pay_encomendas"},
    "platform.cobranca_situacao": {"kamba_app"},
    "platform.offer_terms_variante_do_pai": set(),
    "platform.oferta_publicavel": {"kamba_app", "kamba_batch"},
    # KAM-339 (0102): o painel consome a ligacao e grava a marca de acerto.
    "platform.offboarding_acertar": {"kamba_app"},
    "platform.offer_terms_categoria_na_publicacao": set(),
    "platform.offer_terms_publicacao_segura": set(),
    "platform.onboarding_case_fase_at": set(),
    "platform.onboarding_gate_em": set(),
    "platform.onboarding_gates_em_falta": {"kamba_app", "kamba_batch"},
    "platform.onboarding_smoke_transicao": set(),
    "platform.onboarding_transicoes": {"kamba_batch"},
    # KAM-408 (revisao da saida e da entrega).
    "platform.entrega_em_curso": {"kamba_app"},
    "platform.order_deliveries_guardar": set(),
    "platform.order_deliveries_nao_recebeu": set(),
    "platform.order_deliveries_prender_cobranca": set(),
    "platform.order_deliveries_prender_encomenda": set(),
    "platform.order_deliveries_registar": set(),
    "platform.order_entrega_exige_papel": set(),
    "platform.order_entrega_presa": set(),
    "platform.order_estado_exige_log": set(),
    "platform.order_paga_exige_prova": set(),
    "platform.order_nasce_criada": set(),
    "platform.order_numero_publico": {"kamba_app", "kamba_batch"},
    "platform.order_preparations_guardar": set(),
    "platform.order_preparations_registar": set(),
    "platform.order_transicao_valida": set(),
    "platform.pay_lojas_a_reconciliar": {"kamba_pay_encomendas"},
    "platform.payment_charge_dentro_do_tecto": set(),
    "platform.payment_charge_nasce_iniciada": set(),
    "platform.payment_event_row_hash": {"kamba_batch"},
    "platform.payment_evt_payload": set(),
    # KAM-533: a verificacao do registo recalcula cada elo com ela.
    "platform.payment_instante": {"kamba_batch"},
    "platform.pickup_points_auditar": set(),
    "platform.pickup_points_dias_guardar": set(),
    "platform.pickup_points_guardar": set(),
    "platform.price_book_auditar": set(),
    "platform.quote_requests_transicao": set(),
    "platform.rebuild_charge_state": {"kamba_audit", "kamba_batch"},
    "platform.refund_decisions_auditar": set(),
    "platform.registar_sinal_de_anomalia": {"kamba_batch"},
    "platform.registo_caso_por_chave": {"kamba_app"},
    "platform.registo_caso_vivo_por_nif": {"kamba_app"},
    "platform.registo_casos_do_dono": {"kamba_app"},
    "platform.registo_casos_vivos_por_telefone": {"kamba_app"},
    "platform.registo_contar_por_dispositivo": {"kamba_app"},
    "platform.registo_tenant_do_caso": {"kamba_app"},
    "platform.resolve_webhook_token": {"kamba_pay_hooks"},
    "platform.review_case_transicao": set(),
    "platform.review_decision_log_imutavel": set(),
    "platform.revisao_aprovada": {"kamba_batch"},
    "platform.screening_decision_humano_so_do_lote": set(),
    "platform.screening_decision_imutavel": set(),
    "platform.resumo_das_variantes": {"kamba_app", "kamba_batch"},
    "platform.stock_consumir_reservas": {"kamba_app"},
    "platform.stock_declarar": {"kamba_app"},
    "platform.stock_points_auditar": set(),
    "platform.stock_points_guardar": set(),
    "platform.stock_pontos_conferir": set(),
    "platform.stock_repartir": {"kamba_app"},
    "platform.stock_reserva_no_ponto": set(),
    "platform.stock_reserva_transicao_valida": set(),
    "platform.ten_consumir": {"kamba_app", "kamba_batch"},
    "platform.ten_periodo": {"kamba_app", "kamba_batch"},
    "platform.variantes_definir": {"kamba_app"},
    # KAM-318 (0100): o `pay` le o `manual_max_minor` do `ManualProvider`.
    "platform.ten_tecto": {"kamba_app", "kamba_batch", "kamba_pay_encomendas"},
    "platform.ten_usage_so_sobe": set(),
    "platform.tenant_state_log_imutavel": set(),
    "platform.tenant_transicoes": {"kamba_batch"},
    "platform.tenant_settings_auditar": set(),
    "platform.tenant_settings_ordenar": set(),
    "platform.tenants_exige_aceite": set(),
    "platform.tool_audit_imutavel": set(),
    "platform.transition_tenant": {"kamba_batch"},
    "platform.trust_level_auditar": set(),
    "platform.trust_level_guardar": set(),
    "platform.ts_compradores_noutra_loja_do_dono": {"kamba_batch"},
    "platform.ts_imutavel": set(),
    "platform.ts_limitacao_do_catalogo": set(),
    "platform.ts_limitacao_mudou": set(),
    "platform.ts_mudanca_de_conta": set(),
    "platform.ts_sanction_regras": set(),
    "platform.ts_signal_confirmada": set(),
    "platform.ts_signal_instante": set(),
    "platform.verify_ledger_chain": {"kamba_audit", "kamba_batch"},
    "platform.waitlist_entry_do_caso": set(),
    # servicos
    "servicos.expirar_holds": {"kamba_app"},
    "servicos.validar_fuso": set(),
}

#: Funcoes do catalogo, lidas da ACL e nao do texto das migracoes. A omissao
#: (`proacl` nulo) le-se pelo `acldefault`, que e o dono e o `PUBLIC`.
_SQL_EXECUTE_NO_CATALOGO = r"""
SELECT n.nspname || '.' || p.proname,
       pg_get_userbyid(p.proowner),
       coalesce(array(
         SELECT CASE a.grantee WHEN 0 THEN 'public'
                ELSE pg_get_userbyid(a.grantee) END
           FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
          WHERE a.privilege_type = 'EXECUTE' AND a.grantee <> p.proowner
          ORDER BY 1), '{}')
  FROM pg_proc p
  JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
   AND n.nspname NOT LIKE 'pg\_%'
   AND NOT EXISTS (SELECT 1 FROM pg_depend d
                    WHERE d.classid = 'pg_proc'::regclass
                      AND d.objid = p.oid AND d.deptype = 'e')
 ORDER BY 1
"""


def execute_no_catalogo(cursor) -> list[tuple[str, str, set[str]]]:
    """`(funcao, dono, papeis com EXECUTE alem do dono)`, lido do catalogo."""
    cursor.execute(_SQL_EXECUTE_NO_CATALOGO)
    return [(chave, dono, set(concedidos)) for chave, dono, concedidos in cursor.fetchall()]


def divergencias_de_execute(cursor) -> list[tuple[str, str, str]]:
    """O catalogo contra `EXECUTE_POR_FUNCAO`: `(tipo, funcao, detalhe)`.

    Vazio quando batem. Os tipos: `a mais` (funcao sem entrada), `a menos`
    (entrada sem funcao), `sobrecarga` (duas funcoes com o mesmo nome, que a
    chave nao distingue), `dono` (outro dono que nao o `kamba_migrator`) e
    `papeis` (outro conjunto de papeis com `EXECUTE`).
    """
    vistas: dict[str, set[str]] = {}
    achados: list[tuple[str, str, str]] = []
    for chave, dono, concedidos in execute_no_catalogo(cursor):
        if chave in vistas:
            achados.append(("sobrecarga", chave, ""))
            continue
        vistas[chave] = set(concedidos)
        if dono != "kamba_migrator":
            achados.append(("dono", chave, dono))
        if chave not in EXECUTE_POR_FUNCAO:
            achados.append(("a mais", chave, ", ".join(sorted(concedidos))))
        elif vistas[chave] != EXECUTE_POR_FUNCAO[chave]:
            achados.append(
                ("papeis", chave, f"{sorted(vistas[chave])} != "
                 f"{sorted(EXECUTE_POR_FUNCAO[chave])}")
            )
    for chave in sorted(set(EXECUTE_POR_FUNCAO) - set(vistas)):
        achados.append(("a menos", chave, ""))
    return achados


class TestExecutePorFuncao(ComBase):
    """Cada funcao da base tem uma lista fechada de quem a executa (KAM-286)."""

    def test_cada_funcao_tem_exactamente_os_papeis_da_lista(self) -> None:
        cursor = self.ligar("admin").cursor()
        self.assertEqual(divergencias_de_execute(cursor), [])

    def test_a_lista_nao_tem_public(self) -> None:
        """Nenhuma entrada da a omissao a todos: seria a lista a dar-lhe razao."""
        self.assertEqual(
            sorted(f for f, papeis in EXECUTE_POR_FUNCAO.items() if "public" in papeis),
            [],
        )

    def test_canario_funcao_sem_entrada_avermelha(self) -> None:
        """Uma funcao nova, criada aqui e desfeita no fim, sem entrada na lista."""
        cursor = self.ligar("admin").cursor()
        cursor.execute(
            "CREATE FUNCTION platform.canario_kam286() RETURNS integer "
            "LANGUAGE sql AS 'SELECT 1'"
        )
        # Com o dono do admin que a criou, a mesma funcao e tambem de outro dono.
        self.assertIn(
            ("dono", "platform.canario_kam286"),
            [(tipo, funcao) for tipo, funcao, _ in divergencias_de_execute(cursor)],
        )
        cursor.execute("ALTER FUNCTION platform.canario_kam286() OWNER TO kamba_migrator")
        self.assertIn(
            ("a mais", "platform.canario_kam286", "public"),
            divergencias_de_execute(cursor),
        )

    def test_canario_sobrecarga_avermelha(self) -> None:
        """Uma segunda funcao com o nome de uma da lista, que a chave nao separa."""
        cursor = self.ligar("admin").cursor()
        cursor.execute(
            "CREATE FUNCTION platform.ten_periodo(integer) RETURNS integer "
            "LANGUAGE sql AS 'SELECT 1'"
        )
        cursor.execute("ALTER FUNCTION platform.ten_periodo(integer) OWNER TO kamba_migrator")
        cursor.execute("REVOKE ALL ON FUNCTION platform.ten_periodo(integer) FROM PUBLIC")
        self.assertIn(
            ("sobrecarga", "platform.ten_periodo", ""), divergencias_de_execute(cursor)
        )

    def test_canario_entrada_sem_funcao_avermelha(self) -> None:
        """Uma entrada na lista que o catalogo nao tem: a lista a afirmar o que nao ha."""
        cursor = self.ligar("admin").cursor()
        with mock.patch.dict(EXECUTE_POR_FUNCAO, {"platform.canario_kam286": set()}):
            self.assertEqual(
                divergencias_de_execute(cursor),
                [("a menos", "platform.canario_kam286", "")],
            )

    def test_canario_permissao_a_mais_avermelha(self) -> None:
        """Um `GRANT` a mais numa funcao que esta na lista, desfeito no fim."""
        cursor = self.ligar("admin").cursor()
        cursor.execute(
            "GRANT EXECUTE ON FUNCTION platform.ten_periodo(timestamptz) TO kamba_identity"
        )
        self.assertIn(
            ("papeis", "platform.ten_periodo",
             "['kamba_app', 'kamba_batch', 'kamba_identity'] != "
             "['kamba_app', 'kamba_batch']"),
            divergencias_de_execute(cursor),
        )

    def test_canario_permissao_a_menos_avermelha(self) -> None:
        """E um `REVOKE` a um chamador, que e a outra metade do mesmo defeito."""
        cursor = self.ligar("admin").cursor()
        cursor.execute(
            "REVOKE EXECUTE ON FUNCTION platform.order_numero_publico() FROM kamba_batch"
        )
        self.assertIn(
            ("papeis", "platform.order_numero_publico",
             "['kamba_app'] != ['kamba_app', 'kamba_batch']"),
            divergencias_de_execute(cursor),
        )

    def _divergencias_numa_ligacao_propria(self) -> list[tuple[str, str, str]]:
        """Abre, le e fecha: o Alembic nao pode esperar por uma transaccao aberta."""
        conexao = ligacao.ligar("admin")
        try:
            return divergencias_de_execute(conexao.cursor())
        finally:
            conexao.rollback()
            conexao.close()

    def test_a_descida_da_0096_repoe_a_0095_e_a_subida_volta_a_fechar(self) -> None:
        """A revisao do KAM-286 desce para o estado da `0095` e volta a subir.

        Desce **ate a `0095`** e nao um passo: com uma revisao nova por cima, o
        Alembic desce-a primeiro, e a base fica na `0095` na mesma. Por isso
        so se afirmam as dezasseis funcoes da `0096`, papel a papel, e nao a
        lista inteira, que pode ter entradas de revisoes posteriores.
        """
        alembic_ok("downgrade", "0095")
        try:
            conexao = ligacao.ligar("admin")
            try:
                cursor = conexao.cursor()
                cursor.execute("SELECT version_num FROM public.alembic_version")
                self.assertEqual([tuple(linha) for linha in cursor.fetchall()], [("0095",)])
            finally:
                conexao.rollback()
                conexao.close()
            conexao = ligacao.ligar("admin")
            try:
                medido = {
                    funcao: papeis
                    for funcao, _, papeis in execute_no_catalogo(conexao.cursor())
                    if funcao in EXECUTE_NA_0095
                }
            finally:
                conexao.rollback()
                conexao.close()
            self.assertEqual(medido, EXECUTE_NA_0095)
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self._divergencias_numa_ligacao_propria(), [])


#: O `EXECUTE` das funcoes da revisao `0096` (KAM-286) numa base descida ate a
#: `0095`: e o que o `downgrade` dela tem de repor, papel a papel.
EXECUTE_NA_0095 = {
    "platform.contrato_evidencia": {"public"},
    "platform.evt_emitir": {"kamba_app", "kamba_batch", "public"},
    "platform.evt_limpar_consumidos": {"kamba_batch", "public"},
    "platform.evt_limpar_dlq": {"kamba_batch", "public"},
    "platform.onboarding_case_fase_at": {"public"},
    "platform.order_entrega_exige_papel": {"public"},
    "platform.order_entrega_presa": {"public"},
    "platform.order_estado_exige_log": {"public"},
    "platform.order_nasce_criada": {"public"},
    "platform.order_numero_publico": {"kamba_app", "public"},
    "platform.order_transicao_valida": {"public"},
    "platform.stock_reserva_transicao_valida": {"public"},
    "platform.ten_consumir": {"kamba_app", "kamba_batch", "public"},
    "platform.ten_periodo": {"kamba_app", "kamba_batch", "public"},
    "platform.ten_tecto": {"kamba_app", "kamba_batch", "public"},
    "platform.ten_usage_so_sobe": {"public"},
}
