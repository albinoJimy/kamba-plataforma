"""Dois tenants com canarios unicos em **todas** as tabelas isoladas.

O `docs/tecnica/08` §3.7 descreve o oraculo: «o canario de B nao aparece em
respostas». Um canario e uma cadeia unica, posta numa coluna de uma linha de B,
que nao pode aparecer em nada do que A consiga ler.

Cada tabela isolada tem aqui uma **receita**: como inserir uma linha de um
tenant (sem definir contexto — quem chama decide com que papel e contexto), que
coluna leva o canario, e que coluna a aplicacao pode alterar. A suite confronta
este registo com o catalogo: **uma tabela nova com `tenant_id` e sem receita
faz o gate 6 falhar**, porque uma tabela que a suite nao sabe semear e uma
tabela que a suite nao testa.

Desde o KAM-008 a receita diz tambem **com que papel** a tabela se le e escreve.
Ate ai era sempre `kamba_app`; as tres tabelas de identidade so sao lidas por
`kamba_identity`, e testa-las como `kamba_app` provava o privilegio em falta, nao
a politica. Cada tabela e atacada com o papel que **consegue** le-la — que e o
unico contra o qual a RLS e a ultima barreira.
"""

from __future__ import annotations

import dataclasses
import hashlib
import uuid
from typing import Callable

#: Versao de chave que as sementes de identidade referem. `retirada`: nao ocupa
#: o lugar da `actual` nem da `anterior`, de que so pode haver uma.
KID_DE_SEMENTE = "kid-de-semente"


def _texto(canario: str) -> object:
    return canario


def _octetos(canario: str) -> object:
    """O canario numa coluna `bytea`: os mesmos caracteres, em octetos."""
    return canario.encode("ascii")


def _resumo(canario: str) -> object:
    """O canario numa coluna que so aceita 32 octetos (um HMAC): o SHA-256 dele.

    Continua unico por tenant e por tabela, e e isso que o oraculo precisa.
    """
    return hashlib.sha256(canario.encode("ascii")).digest()


def _uuid(canario: str) -> object:
    """O canario numa coluna `uuid`: os primeiros 16 octetos do SHA-256 dele.

    A `conversations` (KAM-014) e a primeira tabela isolada **sem coluna de
    texto livre**: as oito sao dois UUID de referencia, um UUID de chave, um
    dominio fechado (`mode`) e tres tempos. O canario vai na chave primaria,
    que e a unica que aceita um valor arbitrario — e continua unico por tenant
    e por tabela, que e o que o oraculo precisa.
    """
    return uuid.UUID(hashlib.sha256(canario.encode("ascii")).hexdigest()[:32])


@dataclasses.dataclass(frozen=True)
class Receita:
    #: Insere uma linha do tenant com o canario. Nao define contexto.
    inserir: Callable
    #: Coluna onde o canario fica.
    coluna_do_canario: str
    #: Coluna que o papel da tabela pode alterar (para os testes de escrita
    #: cruzada). `None` quando **nenhum** papel sujeito a RLS lhe pode escrever:
    #: `events_outbox` (o estado de publicacao e do publicador) e `events_log`
    #: (arquivo imutavel). Nesse caso o que se prova e que o papel **nao tem** o
    #: privilegio de `UPDATE` — que e mais forte do que provar que a politica o
    #: recusa, porque nao depende da politica estar certa.
    coluna_alteravel: str | None
    #: Um valor valido para essa coluna, ou `None` quando ela e `None`.
    valor_alteravel: object
    #: Identidade (de `ligacao.PAPEIS`) que le e escreve a tabela em producao.
    papel: str = "app"
    #: Identidade que semeia e apaga. `kamba_batch` onde ele tem privilegios; o
    #: administrador da instancia nas tabelas de identidade e de eventos, onde
    #: nao tem (ou onde o `INSERT` esta sob `WITH CHECK` e as receitas nao
    #: definem contexto).
    semeador: str = "batch"
    #: Como o canario fica guardado na coluna (texto, octetos ou resumo).
    guardado: Callable[[str], object] = _texto
    #: `True` quando o `papel` **insere** na tabela, e a RLS e a ultima barreira
    #: na escrita. `False` quando nenhum papel sujeito a RLS lhe escreve — e o
    #: caso do `events_log`, que so o `kamba_batch` arquiva (`BYPASSRLS`, *job*
    #: auditado): a politica dessa tabela protege a **leitura**, e o que
    #: protege a escrita e a falta de privilegio. Os testes de escrita cruzada
    #: trocam, nessas tabelas, «a politica recusa» por «o privilegio nem
    #: existe».
    escrita_do_papel: bool = True
    #: `False` quando o papel da tabela **nao a le**. A `events_dlq` e a
    #: primeira: `kamba_app` abre a entrada e nao tem `SELECT`, porque o `id` e
    #: sequencial e um papel sujeito a RLS que o lesse media pela sequencia
    #: quantas falhas o vizinho teve (dicionario §2, KAM-006). Nessas, o
    #: X-03/X-04 troca «a politica devolve zero linhas» por «o privilegio nem
    #: existe», que e mais forte: nao depende de a politica estar certa.
    leitura_do_papel: bool = True


def _linha_de_auditoria(cursor, tenant_id: str, canario: str) -> None:
    """Uma linha de `audit_log` com o canario no `entity_id` (KAM-012).

    Escreve-se pelo caminho normal: o trigger `audit_encadear` poe o
    `criado_at`, o `prev_hash` e o `row_hash`, e avanca a cabeca da cadeia.
    Semeada pelo administrador, porque o `INSERT` do `kamba_app` esta sob
    `WITH CHECK` e esta receita nao define contexto.
    """
    cursor.execute(
        "INSERT INTO platform.audit_log "
        "(tenant_id, actor_type, actor_id, action, entity, entity_id, payload_hash) "
        "VALUES (%s, 'staff', 'semente', 'price.update', 'produto', %s, sha256('x'))",
        (tenant_id, canario),
    )


def _tenant(cursor, tenant_id: str, canario: str) -> None:
    cursor.execute(
        "INSERT INTO platform.tenants (id, tipo, nome) VALUES (%s, 'pme', %s)",
        (tenant_id, canario),
    )


def _canal(cursor, tenant_id: str, canario: str) -> None:
    cursor.execute(
        "INSERT INTO platform.tenant_channels "
        "(tenant_id, waba_id, phone_number_id, channel_mode, vertical, token_ref) "
        "VALUES (%s, %s, %s, 'coexistencia', 'vendedor', %s)",
        (tenant_id, canario, f"pnid-{uuid.uuid4().hex}", f"ref-opaca/{uuid.uuid4().hex}"),
    )


def _entitlement(cursor, tenant_id: str, canario: str) -> None:
    cursor.execute(
        "INSERT INTO platform.entitlements (tenant_id, modulo) VALUES (%s, %s)",
        (tenant_id, canario),
    )


def _payment_account(cursor, tenant_id: str, canario: str) -> None:
    """Uma conta de pagamento de PME com o canario no `provider` (KAM-052).

    **O canario vai no `provider` e nao no `entidade`**, e a escolha importa: o
    `provider` e `NOT NULL` e tem `CHECK (btrim(provider) <> '')`, pelo que a
    linha nao pode existir sem ele — um canario numa coluna anulavel podia ficar
    nulo e o X-03 nao tinha o que procurar.

    O `webhook_token` e `UNIQUE` e **global**, nao por tenant: duas contas de
    dois tenants nao podem partilha-lo (§3.3, «uma chave por conta de PME e nunca
    partilhada»). Deriva-se do canario, que ja e unico por tenant na bateria.

    `beneficiary_kind = 'pme'` com `tenant_id` nao nulo: e a unica combinacao que
    o `payment_accounts_beneficiario_ck` aceita para uma conta de tenant. A conta
    de `plataforma_receita_propria` **nao** se semeia aqui — ela tem `tenant_id`
    nulo e nao pertence a tenant nenhum, pelo que nao e material de uma bateria
    de isolamento por tenant.
    """
    cursor.execute(
        "INSERT INTO platform.payment_accounts "
        "(beneficiary_kind, tenant_id, provider, webhook_token) "
        "VALUES ('pme', %s, %s, %s)",
        (tenant_id, canario, f"wt-{canario}"),
    )


def _caso_de_reembolso(cursor, tenant_id: str, canario: str) -> None:
    """Um caso de reembolso aberto (KAM-054). O canario vai no `motivo`.

    O `motivo` e `text NOT NULL` e e a razao escrita que o M-8 exige — a unica
    coluna de texto arbitrario desta tabela, e por isso o canario vai la.

    **O `charge_id` fica nulo e o `order_id` leva a encomenda do tenant**, e e o
    que o `refund_cases_um_sujeito` aceita: exactamente um dos dois nao-nulo. O
    `charge_id` tambem tem FK, e usa-lo obrigava a semear uma `payment_charges`,
    que esta em `SEM_RECEITA_COM_RAZAO` por causa do *trigger*
    `assert_beneficiary`.

    **A encomenda vai pelo `_UMA_ENCOMENDA`**, pela razao medida que esse
    comentario escreve. Ate a `0035` esta receita escrevia `gen_random_uuid()`,
    e era legitimo: o `order_id` **nao tinha FK**, e a `0029` dizia por escrito
    que a FK era do KAM-055. Ela existe agora
    (`refund_cases_encomenda_do_mesmo_tenant_fk (tenant_id, order_id)` para a
    `orders_mirror (tenant_id, id)`), e com o par nao-nulo o `MATCH SIMPLE`
    avalia-a — o UUID solto passou a dar `23503` e levava a bateria inteira
    atras dele, numa tabela que nada tem a ver com pagamentos.

    Semeia o administrador: **nenhum papel de aplicacao tem `INSERT`** nesta
    tabela — quem a escreve e a `manual_reverter`, que e `SECURITY DEFINER`.
    """
    cursor.execute(
        "INSERT INTO platform.refund_cases "
        "(tenant_id, order_id, motivo, valor_minor, estado) "
        f"VALUES (%s, {_UMA_ENCOMENDA}, %s, 1000, 'aberto')",
        (tenant_id, tenant_id, canario),
    )


def _sinal_de_fraude(cursor, tenant_id: str, canario: str) -> None:
    """Um sinal do motor determinista (KAM-054). O canario vai na `regra`.

    A `regra` e `text NOT NULL` e e o nome da regra que disparou — a unica
    coluna de texto arbitrario, pelo que o canario vai la. O `contact_id` e o
    `charge_id` ficam nulos: os dois sao anulaveis de propósito (um sinal pode
    ser do tenant e nao de um contacto), e o segundo evitava a
    `payment_charges`.

    Semeia o administrador, pela razao da `refund_cases`: nenhum papel de
    aplicacao tem `INSERT` — quem escreve e a `manual_confirmar`.
    """
    cursor.execute(
        "INSERT INTO platform.fraud_signals "
        "(tenant_id, regra, severidade, accao) "
        "VALUES (%s, %s, 3, 'reter_confirmacao')",
        (tenant_id, canario),
    )


def _oferta(cursor, tenant_id: str, canario: str) -> None:
    """Os termos comerciais de um SKU (KAM-043, revisao `0028`).

    O canario vai no `sku`, que e **parte da chave primaria composta**
    `(tenant_id, sku)` — e e por isso que esta receita e a que prova, de graca,
    que a colisao de SKU entre tenants nao e um problema: a bateria semeia o
    mesmo canario em dois tenants e as duas linhas coexistem.

    O par `preco_tipo`/`preco_minor` tem de satisfazer o `offer_terms_preco_ck`
    nos dois sentidos: `sob_consulta` **exige** `preco_minor` nulo, e e o unico
    par que se escreve sem inventar um numero.
    """
    cursor.execute(
        "INSERT INTO platform.offer_terms "
        "(tenant_id, sku, nome, preco_tipo) "
        "VALUES (%s, %s, %s, 'sob_consulta')",
        (tenant_id, canario, f"produto {canario}"),
    )


def _encomenda(cursor, tenant_id: str, canario: str) -> None:
    """O espelho de uma encomenda (KAM-044, revisao `0030`).

    O canario vai no `intent_key`, que e texto livre e **unico por tenant**
    (`orders_mirror_intent_uq`) — e por isso esta receita prova, de graca, que a
    mesma chave de intencao em dois tenants sao duas encomendas.

    **O contacto vai pelo `_UM_CONTACTO`**, pela razao medida na `_cotacao`: com
    um `INSERT ... SELECT`, o ataque (inserir a linha de B com o contexto de A)
    nao encontrava o contacto de B, o `SELECT` devolvia zero linhas, e um
    `INSERT` de zero linhas **nao da erro** — o teste do `WITH CHECK` ficava
    vermelho a espera de uma recusa que nao acontecia. A FK do contacto e
    composta (`orders_mirror_contacto_do_mesmo_tenant_fk`), pela correccao de
    2026-10-27 do `docs/tecnica/03` secao 5.4 e pelo ISO-58 do spike KAM-041.

    O `estado` nao entra: nasce `criada` pela omissao, e o *trigger*
    `order_nasce_criada` recusa qualquer outro. O `numero_publico` tambem nao: e
    `DEFAULT platform.order_numero_publico()`.
    """
    cursor.execute(
        "INSERT INTO platform.orders_mirror "
        "(tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
        f"VALUES (%s, {_UM_CONTACTO}, %s, 0, '[]'::jsonb)",
        (tenant_id, tenant_id, canario),
    )


def _reserva_de_stock(cursor, tenant_id: str, canario: str) -> None:
    """Uma reserva de stock (KAM-045, revisao `0033`).

    O canario vai no `sku`, que e texto livre e **nao entra em unicidade
    nenhuma** — a `stock_reservations_linha_uq` e `(tenant_id, order_id,
    line_no)`. E por isso esta receita semeia o mesmo canario nos dois tenants
    sem colidir, que e o que o oraculo do X-03 precisa.

    **A encomenda vai pelo `_UMA_ENCOMENDA`**, pela razao medida que esse
    comentario escreve. A FK e composta
    (`stock_reservations_encomenda_do_mesmo_tenant_fk`), pela correccao de
    2026-10-27 do `docs/tecnica/03` secao 5.4 e pelo ISO-58 do spike KAM-041:
    uma FK simples deixava a reserva de A apontar para a encomenda de B.

    O `estado` nao entra: nasce `ativa` pela omissao. O `expira_at` e `NOT NULL`
    e entra por expressao — 48 h, que e o TTL de omissao do criterio 2.

    **Semeada pelo administrador**, como a `orders_mirror` e a `price_quotes`: a
    receita vai buscar a encomenda por subconsulta, e o semeador tem de a ver
    independentemente de contexto de tenant. O `kamba_batch` tambem a veria (tem
    `BYPASSRLS` e `SELECT` na `orders_mirror` desde a `0030`), mas o
    administrador e o que nao depende de nenhuma dessas duas propriedades se
    manterem.
    """
    cursor.execute(
        "INSERT INTO platform.stock_reservations "
        "(tenant_id, order_id, line_no, sku, qty, expira_at) "
        f"VALUES (%s, {_UMA_ENCOMENDA}, 0, %s, 1, now() + interval '48 hours')",
        (tenant_id, tenant_id, canario),
    )


def _passo_da_saga(cursor, tenant_id: str, canario: str) -> None:
    """Um passo da saga de provisioning (KAM-091, revisao `0034`).

    O canario vai no `external_id`, que e texto livre e **nao entra em
    unicidade nenhuma** — a chave primaria e `(onboarding_id, step)`. E por isso
    esta receita semeia o mesmo canario nos dois tenants sem colidir, que e o
    que o oraculo do X-03 precisa.

    **Nao e o `error_code`, e nao por gosto:** aquela coluna tem `CHECK` de
    forma (`^[A-Za-z][A-Za-z0-9_]{2,63}$`), e um canario e um identificador de
    ensaio que nao casa a forma — a semente rebentava com `23514`. E nao e o
    `status_de_espera`, que tem dominio fechado de tres valores.

    O `onboarding_id` e um `gen_random_uuid()` por linha: **nao ha FK** para
    `onboarding_case` — a tabela nasceu depois, com a `0043` (KAM-087), e a FK
    fica como seguimento —, e duas linhas com o mesmo `step` so colidem se
    partilharem o caso.

    **O `attempt` entra explicito, a `1`.** A coluna e `NOT NULL` **sem
    omissao** de proposito (ver a nota da revisao: um `DEFAULT 0` convidava um
    desvio de um no `abrir`), pelo que omiti-lo aqui dava `23502`. E `1` e nao
    `0` porque e o valor que o primeiro `abrir` grava — semear zero era semear
    um estado que, no caminho de escrita real, so uma espera produz.

    O `status` nasce `em_curso`, escrito a letra. O
    `tenant_id` entra por parametro e **nao tem FK** para `tenants` — e o passo
    1 da saga que escreve essa linha —, pelo que esta receita nao precisa de
    nenhuma subconsulta e **semeia-se com o `batch`**, ao contrario da reserva
    de stock: nada aqui depende de ver uma linha de outra tabela.
    """
    cursor.execute(
        "INSERT INTO platform.provisioning_step "
        "(onboarding_id, tenant_id, step, status, attempt, external_id) "
        "VALUES (gen_random_uuid(), %s, 'tenant_e_caso', 'em_curso', 1, %s)",
        (tenant_id, canario),
    )


def _caso_de_onboarding(cursor, tenant_id: str, canario: str) -> None:
    """Um caso de onboarding com o canario no `nome_negocio` (KAM-087, `0043`).

    O `tenant_id` do caso e o **pre-alocado**, e e unico: um caso por tenant, que
    e o que esta bateria semeia. **Sem FK para `tenants`**, pela mesma razao da
    `provisioning_step`. O canario vai no `nome_negocio`, que e texto livre e nao
    entra em unicidade nenhuma; os HMAC sao `sha256` de um UUID novo, para dois
    tenants nao colidirem no indice unico do NIF vivo.

    **Semeia o administrador**, porque o `kamba_batch` nao tem `INSERT` nesta
    tabela: quem a escreve em producao e o registo do `onboarding-web`, como
    `kamba_app` e sob a `tenant_iso`.
    """
    cursor.execute(
        "INSERT INTO platform.onboarding_case "
        "(tenant_id, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, "
        "phone_enc, phone_hmac) VALUES (%s, 'convite', %s, 'moda', '\\x01', "
        "sha256(uuid_send(gen_random_uuid())), '\\x02', sha256(uuid_send(gen_random_uuid())))",
        (tenant_id, canario),
    )


def _destino_de_transferencia(cursor, tenant_id: str, canario: str) -> None:
    """Um destino de transferencia com o canario no `provider` (KAM-069, `0036`).

    **O canario vai no `provider`**, que e `text` e e a segunda coluna da
    unicidade `(tenant_id, provider, country, purpose)` — pelo que dois tenants
    podem semear o mesmo canario, que e o que o X-03 precisa. E o `canario()`
    produz `canario_<rotulo>_<hex>`, que casa a gramatica
    `^[a-z][a-z0-9_-]{1,62}$` do `tenant_destinations_provider_ck`: minusculas,
    sublinhados e digitos, 49 caracteres com o rotulo desta bateria.

    **Semeia-se com o `batch` e o `papel` nao escreve nada**, e isso nao e uma
    limitacao da bateria: e a propriedade da tabela. O `kamba_app` tem `SELECT`
    e mais nada, porque autorizar um destino e um acto humano com papelada
    arquivada — e nao uma escrita de um processo que serve conversas. Logo a
    `coluna_alteravel` e `None` e o `escrita_do_papel` e `False`: o que se prova
    e que o privilegio **nem existe**, que e mais forte do que provar que a
    politica recusa.

    A linha nasce `pendente`, que e a omissao do inventario e o estado das onze
    linhas de `gov/subprocessadores.yaml`. **Sem `autorizado_em` nem
    `revogado_em`**: o `tenant_destinations_sem_janela_ck` recusa um `pendente`
    com janela, e semear uma era semear uma linha que a vista
    `v_transfer_audit` leria como autorizacao.

    Os dois booleanos da *checklist* entram explicitos, a `false`: sao
    `NOT NULL` **sem omissao** de proposito (ver a nota da revisao), pelo que
    omiti-los dava `23502`.
    """
    cursor.execute(
        "INSERT INTO platform.tenant_destinations "
        "(tenant_id, provider, country, purpose, status, "
        " retencao_zero, sem_treino) "
        "VALUES (%s, %s, 'US', 'conversa', 'pendente', false, false)",
        (tenant_id, canario),
    )


def _pedido_do_titular(cursor, tenant_id: str, canario: str) -> None:
    """Um pedido do titular (KAM-070, revisao `0038`). O canario vai no `dsar_id`.

    **Sem coluna de texto livre**, como a `conversations` do KAM-014 e a
    `order_reconciliation_issues` do KAM-044: das dez colunas, tres sao dominios
    fechados (`tipo`, `estado`, `papel_kamba`), duas sao UUID de referencia, uma
    e um inteiro de prazo e tres sao instantes. O canario vai na chave primaria,
    que e a unica que aceita um valor arbitrario — e continua unico por tenant e
    por tabela, que e o que o oraculo precisa. E por isso que esta receita leva
    `guardado=_uuid`.

    **O contacto vai pelo `_UM_CONTACTO`**, pela razao medida que o `_cotacao`
    escreve: a FK e composta (`dsar_requests_contact_fk`), e num
    `INSERT ... SELECT` o ataque — inserir a linha de B com o contexto de A —
    nao encontrava o contacto de B, o `SELECT` devolvia zero linhas, e um
    `INSERT` de zero linhas **nao da erro**.

    **Semeia o administrador da instancia, e aqui ha duas razoes e nao uma.** A
    primeira e a da `price_quotes`: a receita vai buscar o contacto por
    subconsulta e o semeador tem de o ver independentemente de contexto. A
    segunda e desta tabela e vale por si — **nenhum papel tem `DELETE`** nela,
    nem o `kamba_batch`, pelo que o `apagar_tenant` so pode limpar como
    administrador. Ao contrario da `erasure_ledger` ao lado, aqui isso basta:
    nao ha *trigger* `ENABLE ALWAYS` que recuse o `DELETE` tambem ao
    administrador, que e o que tira a `tool_audit` e o `order_state_log` desta
    bateria.

    A coluna alteravel e o `estado`, que e uma das **duas** do `GRANT UPDATE`
    por coluna da revisao (a outra e o `concluido_at`) — uma coluna fora dele
    fazia os testes de escrita cruzada falharem por privilegio onde devem
    falhar por politica. E aqui o `estado` serve de coluna alteravel, ao
    contrario do que o comentario da `stock_reservations` mede: o
    `test_update_sem_where_so_toca_nas_linhas_de_a` corre `SET estado = estado`,
    e nao ha *trigger* de transicao nenhum nesta tabela — o `CHECK` acoplado que
    existe (`dsar_requests_concluido_par_ck`) continua satisfeito, porque nem o
    `estado` nem o `concluido_at` mudam de valor.

    O `prazo_interno_at` entra por expressao e **nao** pela aritmetica do
    criterio 1: o que esta tabela impoe e a ordenacao
    (`dsar_requests_prazo_ordenado_ck`), e os 30 dias sao o parametro que a
    coluna `prazo_dias` guarda. O `concluido_at` fica nulo, que e o unico valor
    que o par aceita fora de `concluido`.
    """
    cursor.execute(
        "INSERT INTO platform.dsar_requests "
        "(dsar_id, tenant_id, contact_id, tipo, estado, papel_kamba, "
        " prazo_dias, prazo_interno_at) "
        f"VALUES (%s, %s, {_UM_CONTACTO}, 'eliminacao', 'recebido', "
        "        'subcontratada', 30, now() + interval '30 days')",
        (_uuid(canario), tenant_id, tenant_id),
    )


def _recibo_de_intencao(cursor, tenant_id: str, canario: str) -> None:
    """O recibo de idempotencia da criacao (KAM-044, revisao `0030`).

    O canario vai no `intent_key`, que e **parte da chave primaria composta**
    `(tenant_id, intent_key)`. O `order_id` fica nulo — que e o estado
    `em_curso`, e e o unico que o `order_intents_concluida_exige_encomenda_ck`
    aceita sem encomenda. O `draft_hash` tem de ter 32 octetos.
    """
    cursor.execute(
        "INSERT INTO platform.order_intents "
        "(tenant_id, intent_key, draft_hash) "
        "VALUES (%s, %s, sha256(%s::bytea))",
        (tenant_id, canario, canario.encode("ascii")),
    )


def _divergencia(cursor, tenant_id: str, canario: str) -> None:
    """Uma divergencia de reconciliacao (KAM-044, revisao `0030`).

    **Sem coluna de texto livre**, como a `conversations` do KAM-014: o `tipo` e
    o `estado` sao dominios fechados e o `detalhe` e `jsonb`. O canario vai na
    chave primaria (`id uuid`), que e a unica coluna que aceita um valor
    arbitrario — e continua unico por tenant e por tabela, que e o que o oraculo
    precisa. E por isso que esta receita leva `guardado=_uuid`.

    O `order_id` fica **nulo**, e e legitimo: duas das cinco regras do secao
    10.3 falam de uma encomenda que o espelho ainda nao tem. Com ele nulo a FK
    composta nao e imposta (`MATCH SIMPLE`), pelo que a receita nao depende da
    `orders_mirror` — mas o `_uuid` do canario, sim, tem de caber na chave.
    """
    cursor.execute(
        "INSERT INTO platform.order_reconciliation_issues "
        "(id, tenant_id, tipo) VALUES (%s, %s, 'estado_divergente')",
        (_uuid(canario), tenant_id),
    )


def _cotacao(cursor, tenant_id: str, canario: str) -> None:
    """A cotacao do dono (KAM-043, revisao `0028`).

    **O contacto vai pelo `_UM_CONTACTO`**, que e o `COALESCE(subconsulta,
    gen_random_uuid())` das receitas de identidade — e a razao e a mesma, medida
    aqui outra vez. A primeira versao desta receita usava um
    `INSERT ... SELECT ... WHERE c.tenant_id = %s`: quando a bateria a usa para
    **atacar** (inserir uma linha de B com o contexto de A), a subconsulta nao ve
    o contacto de B, o `SELECT` devolve zero linhas, e um `INSERT` de zero linhas
    **nao da erro** — o teste do `WITH CHECK` ficava vermelho a espera de uma
    recusa que nao acontecia, porque nao houve linha para recusar.

    Com o `COALESCE`, a linha constroi-se sempre: no ataque leva um UUID
    aleatorio, e o que a recusa e a **politica**, que se avalia antes das FK. E o
    que esta bateria existe para medir.

    A FK do contacto e **composta**
    (`price_quotes_contacto_do_mesmo_tenant_fk`), pela correccao de 2026-10-27
    do `docs/tecnica/03` secao 5.4 e pelo ISO-58 do spike KAM-041: e por isso que
    a subconsulta filtra por `tenant_id` — para que a semente legitima a
    satisfaca com o contacto certo.

    O canario vai no `sku`, que e texto livre nesta tabela — a `price_quotes` nao
    tem `UNIQUE` sobre ele, e nao precisa: duas cotacoes do mesmo SKU sao
    legitimas e vale a mais recente.
    """
    cursor.execute(
        "INSERT INTO platform.price_quotes "
        "(tenant_id, contact_id, sku, qty, preco_total_minor, valida_ate, "
        " emitida_por) "
        f"VALUES (%s, {_UM_CONTACTO}, %s, 1, 1000, "
        "        now() + interval '24 hours', %s)",
        (tenant_id, tenant_id, canario, tenant_id),
    )


# As tres receitas de identidade (KAM-008). O contacto e a DEK de que a linha
# precisa vao buscar-se por subconsulta, com um UUID aleatorio de recurso: quando
# a receita e usada para **atacar** (inserir uma linha de B com o contexto de A),
# a subconsulta nao ve o contacto de B, e o que tem de recusar a linha e a
# politica — que se avalia antes das FK — e nao um valor nulo.


def _contacto(cursor, tenant_id: str, canario: str) -> None:
    cursor.execute(
        "INSERT INTO platform.contacts (tenant_id, phone_hmac, hmac_kid) "
        "VALUES (%s, %s, %s)",
        (tenant_id, _resumo(canario), KID_DE_SEMENTE),
    )


_UM_CONTACTO = (
    "COALESCE((SELECT contact_id FROM platform.contacts WHERE tenant_id = %s "
    "ORDER BY criado_at LIMIT 1), gen_random_uuid())"
)
_UMA_DEK = (
    "COALESCE((SELECT dek_id FROM platform.contact_deks WHERE tenant_id = %s "
    "ORDER BY criado_at LIMIT 1), gen_random_uuid())"
)

#: A encomenda que a reserva de stock referencia (KAM-045).
#:
#: **`COALESCE` com `gen_random_uuid()`, como o `_UM_CONTACTO`**, e pela mesma
#: razao medida que o `_encomenda` escreve: num `INSERT ... SELECT`, o ataque
#: (inserir a linha de B com o contexto de A) nao encontrava a encomenda de B, o
#: `SELECT` devolvia zero linhas, e um `INSERT` de zero linhas **nao da erro** —
#: o teste do `WITH CHECK` ficava vermelho a espera de uma recusa que nao
#: acontecia. Dentro de um `VALUES`, a subconsulta escalar insere **sempre** uma
#: linha, e a recusa chega.
#:
#: E a recusa que chega e a da **politica** e nao a da FK, que e o que o
#: `_inserir_tem_de_falhar` exige (`42501` mais o texto «row-level security»).
#: O PostgreSQL verifica o `WITH CHECK` da RLS no proprio `INSERT`, e as
#: restricoes de chave estrangeira sao *triggers* `AFTER`: a politica recusa
#: antes de a FK chegar a ser consultada, pelo que o UUID inventado pelo
#: `COALESCE` nunca e testado contra a `orders_mirror`.
_UMA_ENCOMENDA = (
    "COALESCE((SELECT id FROM platform.orders_mirror WHERE tenant_id = %s "
    "ORDER BY criado_at LIMIT 1), gen_random_uuid())"
)


def _pseudonimo_sem_tenant(cursor, tenant_id: str, canario: str) -> None:
    """O pseudonimo do telefone sem tenant (KAM-208). O canario vai no proprio
    pseudonimo, pelo `_resumo`: a coluna so aceita 32 octetos, como um HMAC."""
    cursor.execute(
        "INSERT INTO platform.contact_xtenant_pseudonym (tenant_id, contact_id, pseudonimo, kid) "
        f"VALUES (%s, {_UM_CONTACTO}, %s, %s)",
        (tenant_id, tenant_id, _resumo(canario), "x1"),
    )


def _dado_do_cliente(cursor, tenant_id: str, canario: str) -> None:
    """Um dado do cliente (KAM-394). O canario vai na cifra, que aqui nao e uma cifra."""
    cursor.execute(
        "INSERT INTO platform.contact_details (tenant_id, contact_id, dek_id, campo, estado, valor_enc) "
        f"VALUES (%s, {_UM_CONTACTO}, {_UMA_DEK}, 'nome', 'dado', %s)",
        (tenant_id, tenant_id, tenant_id, _octetos(canario)),
    )


def _dek(cursor, tenant_id: str, canario: str) -> None:
    cursor.execute(
        "INSERT INTO platform.contact_deks (tenant_id, contact_id, wrapped_dek, kek_id) "
        f"VALUES (%s, {_UM_CONTACTO}, %s, %s)",
        (tenant_id, tenant_id, uuid.uuid4().bytes * 3, canario),
    )


def _endpoint(cursor, tenant_id: str, canario: str) -> None:
    cursor.execute(
        "INSERT INTO platform.contact_endpoints "
        "(tenant_id, contact_id, dek_id, tipo, bsuid_hmac, hmac_kid, bsuid_enc) "
        f"VALUES (%s, {_UM_CONTACTO}, {_UMA_DEK}, 'bsuid', %s, %s, %s)",
        (
            tenant_id, tenant_id, tenant_id,
            _resumo(canario + ":bsuid"), KID_DE_SEMENTE, _octetos(canario),
        ),
    )


#: O canal do tenant, para a FK composta da conversa. Mesma forma do
#: `_UM_CONTACTO`, e pela mesma razao: quando a receita e usada para **atacar**
#: (inserir uma linha de B com o contexto de A), a subconsulta nao ve o canal de
#: B, e o que tem de recusar a linha e a politica — que se avalia antes das FK —
#: e nao um valor nulo.
_UM_CANAL = (
    "COALESCE((SELECT id FROM platform.tenant_channels WHERE tenant_id = %s "
    "ORDER BY phone_number_id LIMIT 1), gen_random_uuid())"
)


def _conversa(cursor, tenant_id: str, canario: str) -> None:
    """Uma conversa do tenant (KAM-014). O canario vai no `id`.

    A janela nasce aberta — `last_inbound_at` e `window_expires_at` juntos,
    porque o `conversations_janela_ck` exige os dois ou nenhum — e e isso que
    deixa a `window_expires_at` ser a coluna alteravel: o teste de escrita
    cruzada po-la em 2099, que continua depois do inicio.

    Semeia o administrador da instancia, como nas receitas de identidade e de
    eventos: o `INSERT` do `kamba_app` esta sob `WITH CHECK` e esta receita nao
    define contexto.
    """
    cursor.execute(
        "INSERT INTO platform.conversations "
        "(id, tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at) "
        f"VALUES (%s, %s, {_UM_CONTACTO}, {_UM_CANAL}, now(), now() + interval '24 hours')",
        (_uuid(canario), tenant_id, tenant_id, tenant_id),
    )


#: A conversa do tenant, para a FK composta da mensagem de saida. Mesma forma do
#: `_UM_CONTACTO` e do `_UM_CANAL`, e pela mesma razao: quando a receita e usada
#: para **atacar**, a subconsulta nao ve a conversa do outro tenant, e o que tem
#: de recusar a linha e a politica — que se avalia antes das FK — e nao um valor
#: nulo.
_UMA_CONVERSA = (
    "COALESCE((SELECT id FROM platform.conversations WHERE tenant_id = %s "
    "ORDER BY id LIMIT 1), gen_random_uuid())"
)


def _envio(cursor, tenant_id: str, canario: str) -> None:
    """Uma mensagem de saida do tenant (KAM-015). O canario vai na chave.

    O canario vai na `idempotency_key` e nao no `id`: a `id` e um `uuid` e a
    chave e `text`, pelo que o canario cabe la **tal e qual**, sem passar por
    `_uuid`. E e a coluna certa — a unicidade e `(tenant_id, idempotency_key)`,
    logo dois tenants podem semear o mesmo canario, que e exactamente o que o
    X-03 precisa para provar que cada um so ve o seu.

    `kind` fica em `service`, que e o unico valor que dispensa `template_name`
    (`outbound_messages_template_ck`), e o estado fica na omissao (`queued`) —
    sem `delivered_at` nem `error_code`, que as outras duas coerencias proibem
    fora dos seus estados.

    Semeia o administrador da instancia, como a receita da conversa: o `INSERT`
    do `kamba_app` esta sob `WITH CHECK` e esta receita nao define contexto.
    """
    cursor.execute(
        "INSERT INTO platform.outbound_messages "
        "(tenant_id, channel_id, contact_id, conversation_id, "
        " idempotency_key, kind) "
        f"VALUES (%s, {_UM_CANAL}, {_UM_CONTACTO}, {_UMA_CONVERSA}, %s, 'service')",
        (tenant_id, tenant_id, tenant_id, tenant_id, canario),
    )


def _template(cursor, tenant_id: str, canario: str) -> None:
    """Um template do tenant (KAM-015). O canario vai no `name`.

    O `name` e parte da chave primaria `(tenant_id, name, lang)` e e `text`:
    o canario cabe la tal e qual. Dois tenants podem ter um template com o
    mesmo nome — e e isso que o X-03 precisa.

    A `category` fica em `utility`, que e a do conjunto padrao do Piloto, e o
    `status` na omissao (`pending`). O `body_hash` e obrigatorio e aqui e um
    resumo do canario: nao e o corpo, e de proposito — o texto aprovado nao vive
    nesta tabela.
    """
    cursor.execute(
        "INSERT INTO platform.message_templates "
        "(tenant_id, name, lang, category, body_hash) "
        "VALUES (%s, %s, 'pt_PT', 'utility', %s)",
        (tenant_id, canario, _resumo(canario + ":corpo")),
    )


def _handoff(cursor, tenant_id: str, canario: str) -> None:
    """Uma passagem a humano do tenant (KAM-019). O canario vai no `motivo`.

    **E no `motivo` e nao no `handoff_id`, e a razao e uma propriedade da
    tabela.** A chave primaria e o `handoff_id` derivado de
    `(thread_id, ordinal)` e **nao** leva `tenant_id`, logo e unica em toda a
    base: dois tenants nao podem semear a mesma cadeia la. E o X-03 precisa
    exactamente disso — semeia o **mesmo** canario nos dois tenants e exige que
    cada um veja so o seu.

    A primeira versao desta receita punha o canario no `handoff_id` com o
    `tenant_id` concatenado para nao colidir, e o X-03 recusou-a com razao: a
    consulta que procura o canario por valor deixava de o encontrar **nem no
    proprio tenant**, porque o que estava guardado nao era o canario. Guardar
    uma coisa diferente da que se procura e nao testar nada.

    O `motivo` e a unica coluna de texto livre desta tabela, e a `handoffs_motivo_ck`
    exige-a nao vazia — um canario serve-a. O `handoff_id` passa a derivar do
    `tenant_id`, que e o que a chave global obriga, e o `status` fica na omissao
    (`waiting`), sem `resumed_at` nem `resolver`: e o estado em que uma passagem
    nasce.

    Semeia o administrador da instancia, como a receita da conversa e a do
    envio: o `INSERT` do `kamba_app` esta sob `WITH CHECK` e esta receita nao
    define contexto.
    """
    cursor.execute(
        "INSERT INTO platform.handoffs "
        "(handoff_id, tenant_id, conversation_id, motivo) "
        f"VALUES (md5(%s || %s), %s, {_UMA_CONVERSA}, %s)",
        (canario, tenant_id, tenant_id, tenant_id, canario),
    )


def _conta_de_handoff(cursor, tenant_id: str, canario: str) -> None:
    """A conta de atendimento do tenant (KAM-019). O canario vai no `token_ref`.

    **Nao ha coluna de texto livre onde o canario caiba melhor**, e a escolha
    diz algo sobre a tabela: o `provedor` e de lista fechada, os tres
    identificadores sao `bigint`, e o `token_ref` e a unica coluna `text` que
    aceita uma cadeia arbitraria — e aceita-a sem mentir sobre o que guarda,
    porque e **referencia opaca** a um segredo e nao o segredo.

    Os **quatro** identificadores do provedor derivam do `tenant_id` para nao
    colidirem na `handoff_accounts_conta_uq` nem na
    `handoff_accounts_utilizador_uq`, que sao as unicidades que impedem a mesma
    conta — e o mesmo utilizador — em dois tenants — e que este X-03 nao pode violar por acidente,
    senao o que falha e a semeadura e nao a politica.
    """
    cursor.execute(
        "INSERT INTO platform.handoff_accounts "
        "(tenant_id, provedor, account_id, inbox_id, bot_id, "
        " provider_user_id, token_ref, user_token_ref) "
        "VALUES (%s, 'chatwoot', "
        "        ('x' || substr(md5(%s), 1, 8))::bit(32)::bigint, "
        "        ('x' || substr(md5(%s || ':inbox'), 1, 8))::bit(32)::bigint, "
        "        ('x' || substr(md5(%s || ':bot'), 1, 8))::bit(32)::bigint, "
        "        ('x' || substr(md5(%s || ':user'), 1, 8))::bit(32)::bigint, "
        "        %s, 'ref/do-utilizador')",
        (tenant_id, tenant_id, tenant_id, tenant_id, tenant_id, canario),
    )


def _transicao_de_qualidade(cursor, tenant_id: str, canario: str) -> None:
    """Uma transicao de qualidade do canal do tenant (KAM-021).

    O canario vai no `event_key`, e a escolha segue a do `_midia`: a
    `channel_quality_log_event_key_uq` e `(tenant_id, event_key)` e **leva o
    tenant**, pelo que os dois tenants podem semear o **mesmo** canario sem
    colidir — que e exactamente o que o X-03 precisa, porque semeia o mesmo
    valor nos dois e exige que cada um veja so o seu. Ao contrario da
    `handoffs`, cuja chave primaria e global e obrigou a receita a derivar o
    identificador do `tenant_id`.

    **Nao ha coluna alteravel, e e um privilegio e nao uma escolha.** A `0014`
    da a `kamba_app` `SELECT` e `INSERT` e mais nada: uma linha deste registo e
    o facto de a Meta ter dito uma coisa a uma hora, e um facto nao se corrige.
    E a mesma forma da `handoff_accounts` e da `events_outbox`, e o que se prova
    nessas tabelas e mais forte do que a politica — prova-se que o privilegio
    **nem existe**.

    O `valor_anterior` fica nulo de proposito: e o caso real da **primeira**
    linha de um canal, onde nao havia valor anterior, e e o unico valor que o
    `channel_quality_log_valor_anterior_ck` aceita para alem de texto nao vazio.

    Semeia o administrador da instancia, como a receita da conversa, a da
    passagem e a da midia.
    """
    cursor.execute(
        "INSERT INTO platform.channel_quality_log "
        "(tenant_id, channel_id, evento, valor_anterior, valor_novo, event_key) "
        f"VALUES (%s, {_UM_CANAL}, 'phone_number_quality_update', "
        "        NULL, 'GREEN', %s)",
        (tenant_id, tenant_id, canario),
    )


def _prova_de_consentimento(cursor, tenant_id: str, canario: str) -> None:
    """Uma prova de consentimento do contacto do tenant (KAM-022).

    **O canario vai no `text_version`, e e a unica coluna onde cabe.** Das nove,
    duas sao UUID de referencia, duas sao dominios fechados (`purpose` e
    `canal`), uma e booleana, uma e um tempo, o `id` e a chave e o
    `evidence_hash` so aceita 32 octetos. Fica a versao do texto, que e `text`
    com `CHECK` de nao vazio — e e aceitavel que o canario la va porque uma
    versao e uma cadeia que nos escolhemos, nao um valor que a Meta manda.

    O `evidence_hash` **deriva do canario**, pelo `sha256`: continua unico por
    tenant e por tabela, que e o que o oraculo precisa, e satisfaz a
    `consent_event_prova_uq`. Nao e **ele** o canario porque o oraculo procura
    texto, e um resumo de 32 octetos nao aparece numa procura de texto — e e
    isso que o torna seguro como prova e inutil como canario. E a mesma razao
    que poe o canario da `contacts` no `phone_hmac` pela mao do `_resumo` e nao
    ao contrario.

    **Sem coluna alteravel, e e um privilegio e nao uma escolha.** A `0015` da a
    `kamba_app` `SELECT` e `INSERT` e mais nada, e aqui isso e **criterio** —
    «*append-only*, `UPDATE/DELETE` recusados para `kamba_app`». O que se prova
    e mais forte do que a politica: o privilegio nem existe.

    Semeia o administrador da instancia, como a receita da conversa, a da
    passagem, a da midia e a da transicao de qualidade.
    """
    cursor.execute(
        "INSERT INTO platform.consent_event "
        "(tenant_id, contact_id, purpose, text_version, accepted, canal, "
        " evidence_hash) "
        f"VALUES (%s, {_UM_CONTACTO}, 'transacao', %s, true, 'whatsapp', "
        "        sha256(convert_to(%s, 'UTF8')))",
        (tenant_id, tenant_id, canario, canario),
    )


def _accao_do_dono(cursor, tenant_id: str, canario: str) -> None:
    """Uma ficha de accao sensivel do dono, a espera do botao (KAM-118).

    **O canario vai na `ref`**, que e a unica coluna de texto livre: o `tipo` e
    o `estado` sao dominios fechados, e o resto sao UUID e tempos. A `ref` esta
    na `owner_actions_uq (tenant_id, tipo, ref)`, que **leva o `tenant_id`**: os
    dois tenants podem semear o mesmo canario sem colidir, que e o que o X-03
    precisa. O contacto e o do tenant, pelo `_UM_CONTACTO` (FK composta).

    A coluna alteravel e o `estado` para `cancelada`, e nao `confirmada`: o
    `owner_actions_confirmada_ck` liga a `confirmada` ao `confirmada_at`, e um
    `UPDATE` de uma coluna so levantava `23514` antes de a politica ser
    avaliada. Semeia o administrador: o `kamba_batch` nao tem nada nesta
    tabela, e o `kamba_app` nao tem `DELETE`, com que estas receitas limpam.
    """
    cursor.execute(
        "INSERT INTO platform.owner_actions (tenant_id, contact_id, tipo, ref, expira_at) "
        f"VALUES (%s, {_UM_CONTACTO}, 'aprovar_conteudo', %s, now() + interval '15 minutes')",
        (tenant_id, tenant_id, canario),
    )


def _tentativa_de_onboarding(cursor, tenant_id: str, canario: str) -> None:
    """Uma tentativa de onboarding de canal do tenant (KAM-016).

    **O canario vai no `waba_id`.** Das treze colunas, duas sao UUID de
    referencia, uma e um dominio fechado (`fase`), uma e um `jsonb` com `CHECK`
    de ser um *array*, duas sao tempos, o `code_hash` so aceita 32 octetos e o
    `pin_ref` tem `CHECK` de forma de `SecretRef`. Sobram o `waba_id`, o
    `waac_id`, o `phone_number_id` e o `motivo` — e escolhe-se o `waba_id`
    porque e ele que esta na `channel_onboarding_tenant_waba_uq`, que **leva o
    `tenant_id`**: os dois tenants podem semear o **mesmo** canario sem colidir,
    que e exactamente o que o X-03 precisa — semeia o mesmo valor nos dois e
    exige que cada um veja so o seu. E a mesma razao que escolheu o `media_id`
    no `_midia` e o `event_key` no `_transicao_de_qualidade`.

    O `phone_number_id` **nao** podia ser o canario, e vale dizer porque: a
    unicidade dele em `tenant_channels` e **global** (e e isso que da o 409 do
    criterio 4), pelo que semear o mesmo valor nos dois tenants colidia — nao
    aqui, que nao tem unicidade sobre ele, mas a semente ficava a dizer uma
    coisa que a tabela ao lado recusa. Deriva-se do `tenant_id`, como o
    `_handoff` faz com o `handoff_id`.

    O `code_hash` **deriva do canario**, pelo `sha256`: continua unico por tenant
    e satisfaz a `channel_onboarding_code_uq`. Nao e **ele** o canario porque o
    oraculo procura texto, e um resumo de 32 octetos nao aparece numa procura de
    texto — a mesma razao do `evidence_hash` no `_prova_de_consentimento`.

    A fase fica na omissao (`iniciado`), e isso nao e indiferente: o
    `channel_onboarding_canal_ck` exige `channel_id` nas seis fases do meio, e a
    receita nao cria canal.

    **Sem coluna alteravel, e e um privilegio e nao uma escolha.** A `0017` da a
    `kamba_app` `SELECT` e mais nada — o onboarding e provisionamento, e quem
    provisiona e o `kamba_batch` (dicionario §3.2). O que se prova nesta tabela e
    que os privilegios de escrita **nem existem**, que e mais forte do que a
    politica recusar porque nao depende de a politica estar certa.

    Semeia o `kamba_batch`, que e quem escreve esta tabela em producao — ao
    contrario da conversa, da passagem, da midia, da transicao de qualidade e da
    prova de consentimento, que semeiam o administrador da instancia porque la o
    `kamba_batch` nao tem privilegios ou o `INSERT` esta sob `WITH CHECK`. Aqui
    tem os quatro verbos, e `BYPASSRLS`.
    """
    cursor.execute(
        "INSERT INTO platform.channel_onboarding "
        "(tenant_id, waba_id, phone_number_id, code_hash) "
        "VALUES (%s, %s, 'pnid-' || %s, sha256(convert_to(%s, 'UTF8')))",
        (tenant_id, canario, tenant_id, canario),
    )



def _coexistencia_do_canal(cursor, tenant_id: str, canario: str) -> None:
    """O estado de coexistencia de um canal do tenant (KAM-017).

    **O canario vai no `id`**, como na `_conversa` do KAM-014 e pela mesma
    razao: esta e a segunda tabela isolada **sem coluna de texto livre**. Das
    dezoito, duas sao UUID de referencia, o `estado` e o `motivo_desligamento`
    sao dominios fechados, os `passos_feitos` tem `CHECK` de conteudo, seis sao
    tempos e tres sao inteiros com `CHECK` de nao-negativo. Nao sobra nenhuma —
    e isso **nao e acidente**: a tabela foi desenhada sem coluna de texto para
    conteudo, porque o criterio 2 do ticket proibe persistir corpos de
    mensagens, e a forma de garantir a regra e nao haver onde. A chave primaria
    e a unica coluna que aceita um valor arbitrario, e o `_uuid` continua unico
    por tenant e por tabela, que e o que o oraculo precisa.

    **Usa o canal que o `ComDoisTenants` ja semeou**, pelo `_UM_CANAL`, e nao
    cria um seu. A primeira versao criava: o resultado foi **doze falhas e um
    erro** no *gate* 6, porque metade da bateria conta linhas de
    `tenant_channels` e assume **um** canal por tenant — o `test_resolver`, o
    `test_update_sem_where_so_toca_nas_linhas_de_a` e as cinquenta transaccoes
    alternadas, todos. Uma receita de sementes semeia a **sua** tabela; semear
    a de outro ticket por conveniencia e mudar o cenario de toda a gente.

    O `_UM_CANAL` e um `COALESCE` com subconsulta pela razao que ele proprio
    escreve: quando a receita e usada para **atacar** (inserir uma linha de B
    com o contexto de A), a subconsulta nao ve o canal de B, e o que tem de
    recusar a linha e a politica — que se avalia antes das FK — e nao um valor
    nulo.

    **A coluna alteravel e o `estado`**, e ao contrario da `channel_onboarding`
    aqui ha uma: a `0018` da a `kamba_app` `SELECT`, `INSERT` e `UPDATE`, porque
    a coexistencia corre no **caminho de um webhook** e nao de retaguarda. O
    `estado` e a coluna que o tratador altera de verdade.

    Semeia o administrador da instancia, como a `_conversa` e as receitas de
    identidade e de eventos: o `kamba_batch` **nao tem `INSERT`** nesta tabela,
    de proposito — nao ha caminho de retaguarda que abra uma sincronizacao.
    """
    cursor.execute(
        "INSERT INTO platform.channel_coexistence "
        f"(id, tenant_id, channel_id, prazo_em) "
        f"VALUES (%s, %s, {_UM_CANAL}, now() + interval '24 hours')",
        (_uuid(canario), tenant_id, tenant_id),
    )


def _contacto_do_dono(cursor, tenant_id: str, canario: str) -> None:
    """O contacto alternativo do dono (KAM-115). O canario vai no `id`.

    **A terceira tabela isolada sem coluna de texto livre**, depois da
    `conversations` do KAM-014 e da `channel_coexistence` do KAM-017 — e aqui
    isso e o proprio DoD: «endereco do dono so em cifra e nunca em logs». Das
    dez colunas, o `canal` e um dominio de um valor, o `endereco_enc` e o
    `confirmacao_hash` sao `bytea` com `CHECK` de comprimento, cinco sao tempos,
    o `motivo_invalido` e um dominio fechado emparelhado com o `invalido_at`, e
    sobra o `id`. Que nao haja onde escrever texto **nao e acidente**: e a forma
    de garantir a regra, porque uma regra que depende de ninguem escrever num
    sitio onde da para escrever nao e uma regra.

    O `endereco_enc` leva quarenta octetos de enchimento e nao um endereco: o
    `owner_contacts_enc_ck` exige trinta no minimo (um criptograma tem versao,
    `kid`, IV e etiqueta), e uma semente com um e-mail em claro punha na base de
    ensaio exactamente o que esta tabela existe para nao ter.

    Semeia o administrador da instancia: o `kamba_batch` tem `SELECT`, `UPDATE`
    e `DELETE` e **nao** `INSERT`, de proposito — quem capta o endereco e o
    caminho do dono (KAM-086) e nao um *job* de retaguarda.
    """
    cursor.execute(
        "INSERT INTO platform.owner_contacts "
        "(id, tenant_id, canal, endereco_enc) "
        "VALUES (%s, %s, 'email', %s)",
        (_uuid(canario), tenant_id, b"" * 40),
    )


def _aviso_ao_dono(cursor, tenant_id: str, canario: str) -> None:
    """Um aviso ao dono (KAM-115). O canario vai no `episodio`.

    **Vai no `episodio` e nao na chave**, ao contrario das duas tabelas acima:
    aqui ha coluna de texto livre, e e por desenho — o `episodio` e o que
    distingue «o canal caiu outra vez» de «o canal caiu», e quem o cunha e quem
    conhece o episodio. E a coluna certa para o oraculo, porque e a unica desta
    tabela que aceita um valor arbitrario sem deixar de significar o que
    significa.

    A `chave` deriva do canario pelo `_resumo` e nao e o canario: o
    `owner_notices_chave_ck` exige trinta e dois octetos. Em producao ela e
    `sha256(dominio ␀ tenant ␀ gatilho ␀ episodio)`; aqui basta que seja unica
    por tenant e por tabela, que e o que a unicidade
    `owner_notices_idempotencia_uq` precisa para nao deduplicar as duas
    sementes.

    **A coluna alteravel e `tentativas` e nao `estado`**, e a escolha e do
    `CHECK`: os testes de escrita cruzada alteram **uma** coluna, e o
    `owner_notices_entrega_ck` liga o `estado = 'entregue'` ao `entregue_at` —
    um `UPDATE` de uma coluna so levantava `23514` antes de a politica ser
    avaliada, e o que o teste mede deixava de ser o isolamento. O `tentativas`
    esta no `GRANT UPDATE` por coluna e so tem `CHECK` de nao-negativo.

    Semeia o `kamba_batch`, que tem `INSERT` nesta tabela — e tem-no porque os
    lembretes das 24 h e das 72 h do criterio 4 sao escritas de retaguarda.
    """
    cursor.execute(
        "INSERT INTO platform.owner_notices "
        "(tenant_id, gatilho, episodio, chave, canal) "
        "VALUES (%s, 'canal_desligado', %s, %s, 'email')",
        (tenant_id, canario, _resumo(canario)),
    )


def _midia(cursor, tenant_id: str, canario: str) -> None:
    """Um objecto de midia do tenant (KAM-020). O canario vai no `media_id`.

    **E no `media_id` e nao no `wamid`, e a escolha diz algo sobre a tabela.**
    As duas sao `text` livre e as duas tem `CHECK` de nao-vazio, pelo que as
    duas serviam; o que decide e a `media_assets_origem_uq`, que e
    `(tenant_id, wamid, media_id)` e **leva o tenant**. Ao contrario da
    `handoffs`, cuja chave primaria e global e obrigou a receita a derivar o
    `handoff_id` do `tenant_id`, aqui os dois tenants podem semear o **mesmo**
    canario sem colidir — que e exactamente o que o X-03 precisa: semeia o mesmo
    valor nos dois e exige que cada um veja so o seu.

    O `asset_id` fica na omissao (`gen_random_uuid()`), e o `estado` nasce em
    `pendente`, que e o estado em que uma linha desta tabela nasce de verdade:
    antes da descarga. As quatro colunas que a descarga descobre
    (`content_type`, `size`, `sha256`, `storage_ref`) ficam nulas, e e por isso
    que a `media_assets_armazenado_ck` nao morde — ela so exige quando o estado
    e `armazenado`.

**Nao ha coluna alteravel**, e a razao e uma restricao e nao uma escolha.
    O que o `kamba_app` faz de verdade e um `UPDATE` que escreve
    `estado='armazenado'` **com** `storage_ref`, `size` e `sha256` na mesma
    instrucao, porque a `media_assets_armazenado_ck` nao deixa de outra maneira.
    Um `SET estado='armazenado'` sozinho sobre esta linha semeada — que tem as
    quatro colunas nulas — da `23514`.

    A primeira versao declarava o `estado` como alteravel com o valor
    `armazenado`, e **nao rebentava por sorte de forma**: o teste da escrita
    cruzada nao casa linha nenhuma (a RLS), pelo que o `CHECK` nunca era
    avaliado, e o da escrita propria faz `SET estado = estado`. Qualquer teste
    futuro que aplicasse o valor a linha do proprio tenant recebia uma violacao
    de `CHECK` onde esperava uma contagem. Encontrado pela revisao adversarial.

    Semeia o administrador da instancia, como a receita da conversa e a da
    passagem.
    """
    cursor.execute(
        "INSERT INTO platform.media_assets "
        "(tenant_id, contact_id, conversation_id, wamid, media_id, classe, estado) "
        f"VALUES (%s, {_UM_CONTACTO}, {_UMA_CONVERSA}, "
        "        'wamid.semente.' || substr(md5(%s), 1, 12), %s, "
        "        'media_audio', 'pendente')",
        (tenant_id, tenant_id, tenant_id, tenant_id, canario),
    )


def _mensagem_do_agr(cursor, tenant_id: str, canario: str) -> None:
    """Uma mensagem que entra no AGR (KAM-223). O canario vai no `texto`.

    Ninguem muda uma mensagem depois de escrita: a receita nao tem coluna
    alteravel, e a escrita cruzada prova que o `UPDATE` nem existe. Semeia o
    administrador, pela razao do pedido de orcamento.
    """
    cursor.execute(
        "INSERT INTO platform.agent_messages "
        "(tenant_id, contact_id, conversation_id, canal, texto) "
        f"VALUES (%s, {_UM_CONTACTO}, {_UMA_CONVERSA}, 'painel', %s)",
        (tenant_id, tenant_id, tenant_id, canario),
    )


def _perfil_de_marca(cursor, tenant_id: str, canario: str) -> None:
    """O perfil de marca do tenant (KAM-121). O canario vai no `publico`.

    Uma linha por tenant (a chave e o `tenant_id`): as intrusas desfazem-se.
    So as colunas do `INSERT` por coluna do `kamba_app`. A coluna alteravel e o
    `nome`, do `GRANT UPDATE` por coluna.
    """
    cursor.execute(
        "INSERT INTO platform.brand_profile (tenant_id, nome, publico) VALUES (%s, 'Loja', %s)",
        (tenant_id, canario),
    )


def _calendario_social(cursor, tenant_id: str, canario: str) -> None:
    """Um calendario semanal do social (KAM-121). O canario vai na `versao_politica`.

    So as colunas do `INSERT` por coluna do `kamba_app`; o `calendar_id` nao
    tem `DEFAULT`. A coluna alteravel e o `estado`.
    """
    cursor.execute(
        "INSERT INTO platform.content_calendar "
        "(calendar_id, tenant_id, semana_iso, geracao, decisao, versao_politica) "
        "VALUES (gen_random_uuid(), %s, '2026-W48', "
        "(SELECT coalesce(max(geracao), 0) + 1 FROM platform.content_calendar "
        "WHERE tenant_id = %s AND semana_iso = '2026-W48'), 'permitida', %s)",
        (tenant_id, tenant_id, canario),
    )


_UM_CALENDARIO = (
    "COALESCE((SELECT calendar_id FROM platform.content_calendar WHERE tenant_id = %s "
    "ORDER BY criado_at, calendar_id LIMIT 1), gen_random_uuid())"
)


def _item_social(cursor, tenant_id: str, canario: str) -> None:
    """Um item de um calendario do social (KAM-121). O canario vai no `tema`.

    Aponta o calendario do mesmo tenant pela FK composta, pelo que vem depois
    dele. A coluna alteravel e a `legenda`.
    """
    cursor.execute(
        "INSERT INTO platform.content_items "
        "(tenant_id, calendar_id, semana_iso, tipo, tema, agendado_at) "
        f"VALUES (%s, {_UM_CALENDARIO}, '2026-W48', 'dica', %s, now())",
        (tenant_id, tenant_id, canario),
    )


def _revogacao_do_painel(cursor, tenant_id: str, canario: str) -> None:
    """Uma sessao do painel revogada (KAM-236, revisao da inscricao na base).

    **Sem coluna de texto livre**, como a `conversations`: o `sid` e um UUID, o
    `ate` um inteiro e os outros dois sao instantes. O canario vai no `sid`
    (`guardado=_uuid`), que o `kamba_app` insere: o ataque do X-03 (inserir a
    linha de B com o contexto de A) tem de esbarrar na RLS e nao num privilegio
    de coluna, e a chave primaria nao esta no `INSERT` da aplicacao. A coluna
    alteravel e o `expira_at`, uma das duas do `UPDATE` por coluna. **Sem FK**.

    Semeia o administrador: o `kamba_batch` nao tem privilegio nenhum na tabela,
    e ninguem tem `DELETE`.
    """
    cursor.execute(
        "INSERT INTO platform.painel_revogacao (tenant_id, sid, expira_at) "
        "VALUES (%s, %s, now() + interval '1 day')",
        (tenant_id, _uuid(canario)),
    )


def _idempotencia_do_painel(cursor, tenant_id: str, canario: str) -> None:
    """Uma chave de idempotencia do painel (KAM-240, revisao `0089`).

    O canario vai na `chave`, que e texto escolhido pelo navegador e cabe na
    forma da `painel_idempotencia_chave_ck` (`canario_<rotulo>_<hex>`); o
    `kamba_app` insere-a, pelo que o ataque do X-03 esbarra na RLS e nao num
    privilegio de coluna. A coluna alteravel e o `expira_at`, uma das cinco do
    `UPDATE` por coluna. A impressao e o SHA-256 do canario. **Sem FK**.

    Semeia o administrador: o `kamba_batch` le e apaga, mas nao insere.
    """
    # So as colunas do `INSERT` do `kamba_app` (a reserva, sem resposta): o
    # ataque do X-03 corre esta receita como `kamba_app`, e uma coluna fora do
    # `GRANT` dava o 42501 do privilegio em vez do da politica.
    cursor.execute(
        "INSERT INTO platform.painel_idempotencia (tenant_id, chave, impressao, expira_at) "
        "VALUES (%s, %s, sha256(convert_to(%s, 'UTF8')), now() + interval '1 day')",
        (tenant_id, canario, canario),
    )


def _resumo_hex(canario: str) -> object:
    """O canario numa coluna `text` com a forma de um HMAC: o SHA-256 dele em hexadecimal."""
    return hashlib.sha256(canario.encode("ascii")).hexdigest()


def _prova_do_encerramento(cursor, tenant_id: str, canario: str) -> None:
    """O desafio do OTP de um pedido de encerramento (KAM-248, revisao `0101`).

    O canario vai no `segredo_hmac`, como o seu SHA-256 em hexadecimal (a forma
    que a `offboarding_prova_segredo_hmac_ck` exige). Uma linha por tenant e por
    prova; a receita usa so a `otp`. So as colunas do `INSERT` por coluna do
    `kamba_app`. A coluna alteravel e o `expira_at`, do `GRANT UPDATE` por coluna.

    Semeia o administrador: o `kamba_batch` le so o `tenant_id` e apaga, mas nao insere.
    """
    cursor.execute(
        "INSERT INTO platform.offboarding_prova (tenant_id, prova, segredo_hmac, expira_at) "
        "VALUES (%s, 'otp', encode(sha256(convert_to(%s, 'UTF8')), 'hex'), now() + interval '10 minutes')",
        (tenant_id, canario),
    )


def _pedido_da_segunda_pessoa(cursor, tenant_id: str, canario: str) -> None:
    """Um codigo por escrever (KAM-433). O canario vai no `codigo_resumo`, como o seu SHA-256."""
    cursor.execute(
        "INSERT INTO platform.payment_confirmer_requests (tenant_id, codigo_resumo, prazo) "
        "VALUES (%s, encode(sha256(convert_to(%s, 'UTF8')), 'hex'), now() + interval '1 hour')",
        (tenant_id, canario),
    )


def _mudanca_de_conta(cursor, tenant_id: str, canario: str) -> None:
    """Dados bancarios a espera do codigo do dono (KAM-402). O canario vai no `codigo_resumo`."""
    cursor.execute(
        "INSERT INTO platform.payment_account_changes (tenant_id, banco, titular, iban, codigo_resumo, prazo) "
        "VALUES (%s, 'BAI', 'Loja de ensaio', 'AO29000000000000000123456', "
        " encode(sha256(convert_to(%s, 'UTF8')), 'hex'), now() + interval '1 hour')",
        (tenant_id, canario),
    )


def _confirmacoes_paradas(cursor, tenant_id: str, canario: str) -> None:
    """Uma suspensao **ja levantada** (KAM-495): com uma viva a descida da revisao recusa-se.

    O canario vai no `operador`, como o seu SHA-256: o motivo recusa nove algarismos seguidos.
    """
    cursor.execute(
        "INSERT INTO platform.payment_confirmation_suspensions "
        "(tenant_id, motivo, operador, aprovado_por, aprovado_motivo, aprovado_prova, aprovado_at, "
        " levantado_por, levantado_motivo, levantado_prova, levantado_at) "
        "VALUES (%s, 'ensaio', encode(sha256(convert_to(%s, 'UTF8')), 'hex'), 'ana', 'ensaio', "
        " 'presencial', now(), 'rui', 'ensaio', 'chamada', now())",
        (tenant_id, canario),
    )


def _anomalia(cursor, tenant_id: str, canario: str) -> None:
    """Uma anomalia de pagamento por ver (KAM-533). O canario vai na `chave`."""
    cursor.execute(
        "INSERT INTO platform.payment_anomalies (tenant_id, tipo, gravidade, chave) VALUES (%s, 'cadeia_partida', 5, %s)",
        (tenant_id, canario),
    )


def _prova_do_registo(cursor, tenant_id: str, canario: str) -> None:
    """O ultimo elo de uma cobranca (KAM-533). O canario vai no `row_hash`, como o seu SHA-256."""
    cursor.execute(
        "INSERT INTO platform.payment_ledger_proofs (charge_id, tenant_id, event_id, row_hash) "
        "VALUES (gen_random_uuid(), %s, 1, sha256(convert_to(%s, 'UTF8')))",
        (tenant_id, canario),
    )


def _definicao_da_loja(cursor, tenant_id: str, canario: str) -> None:
    """Uma definicao da loja (KAM-425). O canario vai no `actor_id`.

    No `valor` nao cabia: o `CHECK` so aceita um codigo curto. So as colunas do
    `INSERT` por coluna do `kamba_app`, que corre esta receita no X-03/X-04.

    Semeia o administrador: o `kamba_batch` so le o `tenant_id` e apaga.
    """
    cursor.execute(
        "INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id) "
        "VALUES (%s, 'ensaio.isolamento', 1, 'true', 'owner', %s)",
        (tenant_id, canario),
    )


def _zona_de_entrega(cursor, tenant_id: str, canario: str) -> None:
    """Uma zona de entrega (KAM-396). O canario vai no `actor_id`, como na de cima.

    O `nome` nao serve: cabem-lhe 24 caracteres. So as colunas do `INSERT` por coluna.
    """
    cursor.execute(
        "INSERT INTO platform.delivery_zones "
        "(tenant_id, nome, provincia, municipio, bairros, preco_minor, activa, actor_type, actor_id) "
        "VALUES (%s, 'Zona de ensaio', 'Luanda', 'Viana', '{Zango 1}', 150000, false, 'owner', %s)",
        (tenant_id, canario),
    )


def _ponto_de_levantamento(cursor, tenant_id: str, canario: str) -> None:
    """Um ponto de levantamento (KAM-397). O canario vai no `actor_id`, como na de cima."""
    cursor.execute(
        "INSERT INTO platform.pickup_points "
        "(tenant_id, nome, endereco, horario, preparacao_min, activo, actor_type, actor_id) "
        "VALUES (%s, 'Ponto de ensaio', 'Rua de ensaio', "
        "ARRAY['08:00-18:00', '', '', '', '', '', ''], 60, false, 'owner', %s)",
        (tenant_id, canario),
    )


def _ponto_de_stock(cursor, tenant_id: str, canario: str) -> None:
    """Um ponto de stock (KAM-391). O canario vai no `actor_id`, como na de cima."""
    cursor.execute(
        "INSERT INTO platform.stock_points (tenant_id, nome, activo, actor_type, actor_id) "
        "VALUES (%s, 'Armazem de ensaio', false, 'owner', %s)",
        (tenant_id, canario),
    )


def _decisao_do_dono(cursor, tenant_id: str, canario: str) -> None:
    """Uma decisao sobre o caso de reembolso ja semeado (KAM-404). O canario vai no `actor_id`.

    Um `falhou`, que nao e final: o X-03 corre a receita mais do que uma vez no mesmo caso.
    """
    cursor.execute(
        "INSERT INTO platform.refund_decisions "
        "(tenant_id, refund_case_id, desfecho, motivo_da_falha, actor_type, actor_id) "
        "VALUES (%s, (SELECT id FROM platform.refund_cases WHERE tenant_id = %s LIMIT 1), "
        "'falhou', 'outro', 'owner', %s)",
        (tenant_id, tenant_id, canario),
    )


def _entrada_do_banco(cursor, tenant_id: str, canario: str) -> None:
    """Uma linha do extracto (KAM-404). O canario vai no `actor_id`, pela razao das de cima."""
    cursor.execute(
        "INSERT INTO platform.bank_entries "
        "(tenant_id, data_movimento, valor_minor, referencia, ordem, origem, actor_type, actor_id) "
        "VALUES (%s, '2026-12-24', 150000, 'TRF1', 1 + (random() * 1000000)::int, 'escrita', 'owner', %s)",
        (tenant_id, canario),
    )


def _troca_do_dono(cursor, tenant_id: str, canario: str) -> None:
    """Uma troca de telefone do dono pedida (KAM-223). O canario vai no `pedido`.

    O HMAC e um valor fixo com a forma do `CHECK`, e nao o de um numero: a
    semente nao precisa de telefone nenhum. **So as colunas do `INSERT` por
    coluna** do `kamba_identity`: o X-03/X-04 corre esta receita com o papel, e
    uma coluna a mais (o `estado`) dava a recusa do privilegio em vez da da
    politica. A troca nasce `pedida`, e e a unica viva do tenant
    (`owner_phone_changes_viva_uq`): uma semente por tenant, e as intrusas
    desfazem-se. A coluna alteravel e o `prazo`, do `GRANT UPDATE` por coluna.
    """
    cursor.execute(
        "INSERT INTO platform.owner_phone_changes "
        "(tenant_id, pedido, telefone_hmac, owner_channel_wa, prazo) "
        "VALUES (%s, %s, repeat('a', 64), false, now())",
        (tenant_id, canario),
    )


def _pedido_do_dono(cursor, tenant_id: str, canario: str) -> None:
    """Um pedido do dono sem o telemovel (KAM-556). O canario vai no `motivo`; so as funcoes do portao o escrevem."""
    cursor.execute(
        "INSERT INTO platform.owner_recovery (tenant_id, aberta_por, motivo, expira_em) "
        "VALUES (%s, 'ana', %s, now() + interval '1 hour')",
        (tenant_id, canario),
    )


def _visita_a_loja(cursor, tenant_id: str, canario: str) -> None:
    """Uma visita por confirmar (KAM-677). O canario vai na `morada`; so as funcoes da consola a escrevem."""
    cursor.execute(
        "INSERT INTO platform.store_visit (tenant_id, visitada_em, morada, o_que_viu, registada_por) "
        "VALUES (%s, '2027-01-01', %s, 'loja aberta', 'ana')",
        (tenant_id, canario),
    )


def _resposta_do_agr(cursor, tenant_id: str, canario: str) -> None:
    """Uma resposta do AGR do tenant (KAM-224). O canario vai no `texto`.

    A chave e o proprio canario, que e unico por semente. A coluna alteravel e
    o `entregue_at`, a unica do `GRANT UPDATE` por coluna. Semeia o
    administrador, pela razao do pedido de orcamento.
    """
    cursor.execute(
        "INSERT INTO platform.agent_replies "
        "(tenant_id, chave, contact_id, conversation_id, canal, texto) "
        f"VALUES (%s, %s, {_UM_CONTACTO}, {_UMA_CONVERSA}, 'whatsapp', %s)",
        (tenant_id, canario, tenant_id, tenant_id, canario),
    )


def _lembrete(cursor, tenant_id: str, canario: str) -> None:
    """Um lembrete emitido (KAM-438). O canario vai na `chave`, o unico texto livre.

    Em dois passos, como o modulo: o `INSERT` do `kamba_app` nao tem a `chave`, e com ela
    a escrita cruzada morria por privilegio e nao pela politica.
    """
    cursor.execute(
        "INSERT INTO platform.reminders (tenant_id, contact_id, tipo, referencia_id, enviar_at, proxima_at, validade_ate) "
        f"VALUES (%s, {_UM_CONTACTO}, 'marcacao', gen_random_uuid(), now(), now(), now() + interval '1 day')",
        (tenant_id, tenant_id),
    )
    cursor.execute(
        "UPDATE platform.reminders SET estado = 'emitido', chave = %s, tratado_at = now() WHERE tenant_id = %s",
        (canario, tenant_id),
    )


def _aviso_guardado(cursor, tenant_id: str, canario: str) -> None:
    """Um aviso guardado (KAM-475). O canario vai no `consumer`, que e texto livre."""
    cursor.execute(
        "INSERT INTO platform.held_notices "
        "(tenant_id, consumer, event_id, destinatario, tipo, contact_id, conversation_id, estado, motivo) "
        f"VALUES (%s, %s, gen_random_uuid(), 'cliente', 'order.paid', {_UM_CONTACTO}, {_UMA_CONVERSA}, "
        "'guardado', 'modo_humano')",
        (tenant_id, canario, tenant_id, tenant_id),
    )


def _carrinho_guardado(cursor, tenant_id: str, canario: str) -> None:
    """Um carrinho guardado (KAM-393). O canario vai no `draft_id`, o unico texto livre."""
    cursor.execute(
        "INSERT INTO platform.saved_carts (tenant_id, contact_id, draft_id, linhas, total_minor, expira_at) "
        f"VALUES (%s, {_UM_CONTACTO}, %s, '[{{\"sku\": \"a\", \"qty\": 1}}]', 1, now() + interval '7 days')",
        (tenant_id, tenant_id, canario),
    )


def _procura_do_dia(cursor, tenant_id: str, canario: str) -> None:
    """Um produto procurado (KAM-412). O canario vai na `chave`, que num produto e o `sku`."""
    cursor.execute(
        "INSERT INTO dat.procura_dia (tenant_id, dia, tipo, chave) VALUES (%s, current_date, 'produto', %s)",
        (tenant_id, canario),
    )


def _morada_de_entrega(cursor, tenant_id: str, canario: str) -> None:
    """Uma morada por usar (KAM-395). O canario vai no `referencia_enc`, em octetos.

    A zona so se procura com quem a pode ler. O `kamba_identity` nao le a `delivery_zones`, e
    com o subselect a escrita cruzada morria por privilegio e nao pela politica.
    """
    cursor.execute("SELECT has_table_privilege('platform.delivery_zones', 'SELECT')")
    zona = None
    if cursor.fetchone()[0]:
        cursor.execute("SELECT id FROM platform.delivery_zones WHERE tenant_id = %s LIMIT 1", (tenant_id,))
        zona = (cursor.fetchone() or [None])[0]
    cursor.execute(
        "INSERT INTO platform.delivery_addresses "
        "(tenant_id, contact_id, zona_id, referencia_enc, dek_id, expira_at) "
        f"VALUES (%s, {_UM_CONTACTO}, COALESCE(%s::uuid, gen_random_uuid()), %s, {_UMA_DEK}, now() + interval '1 day')",
        (tenant_id, tenant_id, zona, _octetos(canario), tenant_id),
    )


def _pedido_de_orcamento(cursor, tenant_id: str, canario: str) -> None:
    """Um pedido de orcamento do tenant (KAM-123). O canario vai no `sku`.

    O `sku` e o unico texto livre que o `INSERT` aceita: as `condicoes` so
    entram numa resposta do dono. A coluna alteravel e o `estado` para
    `cancelado`, que o gatilho aceita a partir de `pedido`. Semeia o
    administrador, pela razao da ficha do dono.
    """
    cursor.execute(
        "INSERT INTO platform.quote_requests (tenant_id, contact_id, conversation_id, sku) "
        f"VALUES (%s, {_UM_CONTACTO}, {_UMA_CONVERSA}, %s)",
        (tenant_id, tenant_id, tenant_id, canario),
    )


def _identidade(inserir, coluna, alteravel, valor, guardado) -> Receita:
    return Receita(
        inserir, coluna, alteravel, valor,
        papel="identity", semeador="admin", guardado=guardado,
    )


# As duas receitas de eventos (KAM-005). O canario vai no `agregado_id`, que e
# `text` e e a unica coluna destas tabelas que aceita uma cadeia arbitraria sem
# mentir sobre o que guarda: as outras sao identificadores, tempos, contadores e
# o `envelope`.
#
# Semeia o **administrador da instancia**, e nao o `kamba_batch`: ele nao tem
# `INSERT` no `events_outbox` (o produtor e a aplicacao, sob `WITH CHECK`), e as
# receitas nao definem contexto de tenant. No `events_log` tem `INSERT`, mas
# semear as duas com o mesmo papel poupa uma ligacao e uma pergunta.
#
# O `envelope` e um envelope v1 minimo e **coerente com a linha**: o
# `tenant_id`, o `agregado` e o `seq` dentro dele sao os mesmos das colunas. Um
# envelope com outro `tenant_id` era um canario falso — o teste procura o
# identificador de B no texto de tudo o que A le, e encontrava-o na linha de A.

_ENVELOPE = (
    "jsonb_build_object("
    "'id', gen_random_uuid(), 'tipo', 'order.created', 'versao', 1, "
    "'tenant_id', %s::uuid, 'ocorrido_em', now(), 'registado_em', now(), "
    "'produtor', 'sementes@0', "
    "'agregado', jsonb_build_object('tipo', 'order', 'id', %s::text, 'seq', 1), "
    "'correlacao_id', NULL, 'causa_id', NULL, 'trace_id', NULL, "
    "'classe_pii', 'P1', 'finalidades', to_jsonb(ARRAY['transacao']), "
    "'payload', jsonb_build_object('order_id', %s::text))"
)


def _evento_no_outbox(cursor, tenant_id: str, canario: str) -> None:
    cursor.execute(
        "INSERT INTO platform.events_outbox "
        "(event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, "
        " agregado_seq, particao, envelope) "
        "VALUES (gen_random_uuid(), 'order.created', 1, %s::uuid, 'order', %s::text, 1, 0, "
        f"{_ENVELOPE})",
        (tenant_id, canario, tenant_id, canario, canario),
    )


def _contador_do_agregado(cursor, tenant_id: str, canario: str) -> None:
    """O contador de `seq`. O canario vai no `agregado_id`.

    O `seq` nasce a 1, como o `evt_emitir` o poe. A tabela ganhou `tenant_id`
    com o KAM-005 — desvio ao DDL do documento, registado — e por isso entra na
    descoberta do X-05 como as outras.
    """
    cursor.execute(
        "INSERT INTO platform.evt_agregado_seq "
        "(tenant_id, agregado_tipo, agregado_id, seq) VALUES (%s, 'order', %s, 1)",
        (tenant_id, canario),
    )


def _evento_no_arquivo(cursor, tenant_id: str, canario: str) -> None:
    cursor.execute(
        "INSERT INTO platform.events_log "
        "(event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, "
        " agregado_seq, ocorrido_em, registado_em, classe_pii, envelope) "
        "VALUES (gen_random_uuid(), 'order.created', 1, %s::uuid, 'order', %s::text, 1, "
        f"now(), now(), 'P1', {_ENVELOPE})",
        (tenant_id, canario, tenant_id, canario, canario),
    )


# As tres receitas do consumo (KAM-006). Semeia o administrador da instancia,
# pela mesma razao das de eventos: `kamba_app` escreve-as sob `WITH CHECK` e as
# receitas nao definem contexto de tenant.


def _consumo(cursor, tenant_id: str, canario: str) -> None:
    """Uma linha da janela de deduplicacao. O canario vai no `agregado_id`."""
    cursor.execute(
        "INSERT INTO platform.events_consumed "
        "(consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq) "
        "VALUES ('ensaio-iso', gen_random_uuid(), %s::uuid, 'order', %s::text, 1)",
        (tenant_id, canario),
    )


def _entrada_na_dlq(cursor, tenant_id: str, canario: str) -> None:
    """Uma entrada aberta da DLQ. O canario vai no `agregado_id` do envelope...

    ...e tambem na coluna `erro`, que e a unica de texto arbitrario desta
    tabela. O envelope e coerente com a linha, como nas receitas de eventos: um
    envelope com outro `tenant_id` era um canario falso.
    """
    cursor.execute(
        "INSERT INTO platform.events_dlq "
        "(consumer, event_id, tipo, versao, tenant_id, envelope, erro, tentativas) "
        "VALUES ('ensaio-iso', gen_random_uuid(), 'order.created', 1, %s::uuid, "
        f"{_ENVELOPE}, %s::text, 6)",
        (tenant_id, tenant_id, canario, canario, canario),
    )


def _accao_externa(cursor, tenant_id: str, canario: str) -> None:
    """Uma accao externa registada. O canario vai na `accao`."""
    cursor.execute(
        "INSERT INTO platform.evt_acoes "
        "(idempotency_key, consumer, event_id, accao, tenant_id) "
        "VALUES (%s, 'ensaio-iso', gen_random_uuid(), %s, %s::uuid)",
        (f"ensaio-iso:{canario}", canario, tenant_id),
    )


def _uso(cursor, tenant_id: str, canario: str) -> None:
    """Uma linha do contador de uso (KAM-009). O canario vai na `chave_limite`.

    O `canario()` deste modulo devolve `canario_<rotulo>_<hex>`, que e
    exactamente a forma que o `tenant_usage_chave_limite_ck` exige
    (`^[a-z][a-z0-9_]*$`): nao ha coluna de texto livre nesta tabela, e esta e
    a unica que aceita um valor unico por tenant.

    O `periodo` vem da `platform.ten_periodo()` e nao de um literal: a coluna
    tem `CHECK (periodo = date_trunc('month', periodo)::date)`, e uma data a
    meio do mes escrita a mao fazia a semente falhar por uma razao que nada
    tem a ver com isolamento.
    """
    cursor.execute(
        "INSERT INTO platform.tenant_usage "
        "(tenant_id, chave_limite, periodo, valor) "
        "VALUES (%s::uuid, %s, platform.ten_periodo(), 0)",
        (tenant_id, canario),
    )


def _livro_de_uso(cursor, tenant_id: str, canario: str) -> None:
    """Uma entrada do livro de idempotencia (KAM-009), com o canario na chave.

    A `chave_limite` fica numa chave do registo (`msgs_ai_mes`) e nao no
    canario: o canario desta tabela e a `idempotency_key`, que e a coluna que
    o oraculo procura, e manter a chave de limite realista mantem a linha
    coerente com o que a `ten_consumir` escreveria.
    """
    cursor.execute(
        "INSERT INTO platform.usage_ledger "
        "(tenant_id, idempotency_key, chave_limite, periodo, quantidade) "
        "VALUES (%s::uuid, %s, 'msgs_ai_mes', platform.ten_periodo(), 1)",
        (tenant_id, canario),
    )


def _reserva_de_tool(cursor, tenant_id: str, canario: str) -> None:
    """Uma reserva de idempotencia (KAM-029), com o canario no nome da tool.

    A `key` e um `sha256` **do canario**, nao o canario: a coluna tem `CHECK` de
    forma hexadecimal (criterio 6) e e isso que impede um telefone de la entrar.
    Derivar daqui mantem a chave unica por semente sem a tabela deixar de ser o
    que e.

    A linha nasce `em_curso` e **sem `result`**, e a escolha e do `CHECK`
    `tool_idempotency_resultado_so_em_concluida`: a `coluna_alteravel` desta
    receita e o `estado`, e o X-04 altera-a para `falhada`. Semeada `concluida`
    com `result`, essa alteracao violava a restricao — `falhada` com resultado —
    e o teste de escrita cruzada falhava por um defeito que nao era o que ele
    mede. `em_curso` -> `falhada` tem `result` nulo nas duas pontas.
    """
    cursor.execute(
        "INSERT INTO platform.tool_idempotency (key, tenant_id, tool, args_hash) "
        "VALUES (%s, %s::uuid, %s, %s)",
        (
            hashlib.sha256(canario.encode("ascii")).hexdigest(),
            tenant_id,
            canario,
            hashlib.sha256(canario.encode("ascii")).digest(),
        ),
    )


def _rascunho(cursor, tenant_id: str, canario: str) -> None:
    """Um rascunho do modo concierge (KAM-114). O canario vai no `turn_id`.

    **E no `turn_id`, e as outras candidatas caem uma a uma.** O X-03 semeia o
    **mesmo** canario nos dois tenants e exige que cada um veja so o seu, pelo
    que ele tem de ir numa coluna de texto que os dois possam ter **igual** — e
    esta tabela nao tem texto livre, de proposito (guarda hashes, numeros e
    dominios fechados; o texto do rascunho vive no checkpointer e no HND):

    * o `draft_id` e chave primaria **global**, como o `handoff_id`, pelo que
      dois tenants nao podem semear o mesmo valor — e a licao que a receita do
      `_handoff` escreveu, e a primeira versao dela pagou-a;
    * o `thread_id` leva o `tenant_id` dentro (`tenant_id:contact_id`, §3.1),
      logo nao e igual nos dois;
    * o `motivo` e dominio fechado (seis valores) e o `CHECK` recusa o canario;
    * o `graph_version` **tinha** a forma livre e era aqui que o canario estava
      — e passou a ter `CHECK` de SemVer, porque e a unica destas colunas que
      **sai** na exportacao do criterio 7 e um campo livre ali era texto livre a
      atravessar para fora. Apanhado pela revisao adversarial.

    Fica o `turn_id`, que e `text`, so exige nao-vazio, e e legitimamente igual
    nos dois tenants num ensaio. Em producao e o `wamid`, que nunca sai da
    tabela (e `identificador` na classificacao do `golden_candidates.py`).

    **A coluna alteravel e o `motivo` e nao a `decisao`.** A `decisao` e a do
    CAS e parecia a escolha obvia, e esta errada: o
    `draft_decisions_decidido_ck` exige que `decisao` e `decidido_at` sejam as
    duas nulas ou as duas nao-nulas, pelo que um `SET decisao = <valor>`
    **sozinho** — que e o que o X-04 faz — viola a restricao **para qualquer
    valor**, e nao so para o `editado` que a primeira versao desta receita
    acautelava pelo `razao_edicao_ck`. Um `UPDATE` que rebenta com `23514` nao
    mede isolamento: mede a restricao, e e o modo de falha que esta receita diz
    que quer evitar. O `motivo` escreve-se sozinho numa linha pendente sem
    violar nada, e e dominio fechado — que e o que um teste de escrita cruzada
    precisa. Medido contra um PostgreSQL 18 pela revisao adversarial.

    A linha nasce `pendente` (`decisao` nula), que e o estado em que um rascunho
    nasce.
    """
    cursor.execute(
        "INSERT INTO platform.draft_decisions "
        "(draft_id, tenant_id, thread_id, turn_seq, turn_id, graph_version) "
        "VALUES (%s, %s::uuid, %s, %s, %s, %s)",
        (
            hashlib.sha256((canario + tenant_id).encode("utf-8")).hexdigest(),
            tenant_id,
            f"{tenant_id}:00000000-0000-4000-8000-000000000001",
            1,
            canario,
            "1.1.0",
        ),
    )


#: (schema, tabela) -> receita. A ordem de insercao respeita as FK.
def _servico(cursor, tenant_id: str, canario: str) -> None:
    """Um servico marcavel do tenant (KAM-047). O canario vai no `nome`.

    `preco_tipo = 'sob_consulta'` e `preco_minor` nulo, que e o unico par que o
    `services_preco_ck` aceita sem numero: a semente nao afirma um preco, e um
    preco inventado numa semente de isolamento era um numero sem cotacao a
    aparecer num teste que nao e sobre precos.

    Semeia o `kamba_batch`, que e quem tem `INSERT` nesta tabela.
    """
    cursor.execute(
        "INSERT INTO servicos.services "
        "(tenant_id, nome, duracao_min, preco_tipo) "
        "VALUES (%s, %s, 30, 'sob_consulta')",
        (tenant_id, canario),
    )


def _recurso(cursor, tenant_id: str, canario: str) -> None:
    """Um recurso do tenant (KAM-047). O canario vai no `nome`."""
    cursor.execute(
        "INSERT INTO servicos.resources (tenant_id, nome) VALUES (%s, %s)",
        (tenant_id, canario),
    )


#: O recurso do tenant, para a FK composta da regra e da marcacao. Mesma forma
#: do `_UM_CONTACTO` e do `_UM_CANAL`, e pela mesma razao: quando a receita e
#: usada para **atacar**, a subconsulta nao ve o recurso do outro tenant, e o que
#: tem de recusar a linha e a politica — que se avalia antes das FK — e nao um
#: valor nulo.
_UM_RECURSO = (
    "COALESCE((SELECT resource_id FROM servicos.resources WHERE tenant_id = %s "
    "ORDER BY criado_at, resource_id LIMIT 1), gen_random_uuid())"
)

_UM_SERVICO = (
    "COALESCE((SELECT service_id FROM servicos.services WHERE tenant_id = %s "
    "ORDER BY criado_at, service_id LIMIT 1), gen_random_uuid())"
)


def _regra(cursor, tenant_id: str, canario: str) -> None:
    """Uma regra de disponibilidade do tenant (KAM-047). O canario vai no `rule_id`.

    Segunda-feira (`dia_semana = 1`, a convencao do `EXTRACT(dow)`), das 9 as 17,
    no fuso da omissao — que tem de existir no catalogo do servidor, por causa do
    *trigger* `availability_rules_fuso_valido`.
    """
    cursor.execute(
        "INSERT INTO servicos.availability_rules "
        "(rule_id, tenant_id, resource_id, dia_semana, inicio, fim) "
        f"VALUES (%s, %s, {_UM_RECURSO}, 1, '09:00', '17:00')",
        (_uuid(canario), tenant_id, tenant_id),
    )


def _marcacao(cursor, tenant_id: str, canario: str) -> None:
    """Uma marcacao confirmada do tenant (KAM-047). O canario vai no `slot_id`.

    **`confirmada` e nao `hold`**, e a razao e o `bookings_hold_prazo_ck`: um
    `hold` exige `hold_expires_at`, e uma semente com prazo ficava a merce do
    varrimento — o `servicos.expirar_holds` apanhava-a a meio de uma bateria e o
    canario mudava de estado sem ninguem o pedir.

    O intervalo e no futuro e **unico por canario**: a restricao de exclusao e
    por `(tenant_id, resource_id, intervalo)`, e duas sementes do mesmo tenant no
    mesmo intervalo colidiam uma com a outra em vez de provarem isolamento. O
    deslocamento sai do proprio canario, pelo que e deterministico.

    Semeia o administrador da instancia, como as receitas de identidade e de
    eventos: o `INSERT` do `kamba_app` esta sob `WITH CHECK` e esta receita nao
    define contexto.
    """
    minutos = int(hashlib.sha256(canario.encode("ascii")).hexdigest()[:6], 16) % 20000
    cursor.execute(
        "INSERT INTO servicos.bookings "
        "(tenant_id, contact_id, service_id, resource_id, slot_id, "
        " inicio_at, fim_at, estado) "
        f"VALUES (%s, {_UM_CONTACTO}, {_UM_SERVICO}, {_UM_RECURSO}, %s, "
        "        now() + make_interval(mins => %s), "
        "        now() + make_interval(mins => %s + 30), 'confirmada')",
        (tenant_id, tenant_id, tenant_id, tenant_id, canario, minutos, minutos),
    )


#: O vector do documento semeado, **igual nos dois tenants**: e o que o X-06
#: (`tools/isolamento/baterias/x06_vectores.py`) pesquisa, e o documento do
#: outro tenant fica a distancia zero da pergunta — a forma mais hostil.
_VECTOR = "[" + ",".join(["1"] + ["0"] * 1023) + "]"


def _documento_do_indice(cursor, tenant_id: str, canario: str) -> None:
    """Um documento do indice de pesquisa (KAM-061, revisao `0045`).

    O canario vai no `product_ref`, que e a segunda coluna da unicidade
    `(tenant_id, product_ref)` — dois tenants podem semear o mesmo canario, que
    e o que o X-03 precisa. Semeia o administrador: o `kamba_batch` nao tem
    privilegio nenhum no `idx`, e o `kamba_app`, que escreve em producao (o
    consumidor de eventos), esta sob `WITH CHECK` e as receitas nao definem
    contexto.
    """
    cursor.execute(
        "INSERT INTO idx.search_doc "
        "(tenant_id, product_ref, norm_versao, nome_norm, embedding) "
        "VALUES (%s, %s, 1, %s, %s::halfvec)",
        (tenant_id, canario, f"produto {canario}", _VECTOR),
    )


def _termo_do_lexico(cursor, tenant_id: str, canario: str) -> None:
    """Uma entrada **do tenant** no dicionario PT-AO (KAM-061, revisao `0045`).

    Nunca uma global: a global (`tenant_id` nulo) e legivel por todos os tenants
    por desenho (politica `termos_globais`), e o X-03 mede o que um tenant le do
    outro. O `kamba_app` so le esta tabela, pelo que a receita prova que o
    privilegio de escrita nem existe.
    """
    # O `aprovado_por` e obrigatorio desde a revisao `0049` (KAM-062, criterio 7).
    cursor.execute(
        "INSERT INTO idx.termo_canonico (tenant_id, tipo, termo, canonico, origem, aprovado_por) "
        "VALUES (%s, 'sinonimo', %s, 'canonico', 'tenant', 'semente-x03')",
        (tenant_id, canario),
    )


def _ingestao_do_catalogo(cursor, tenant_id: str, canario: str) -> None:
    """Uma foto recebida pelo Catalogo AI (KAM-049). O canario vai no `media_id_meta`.

    So as colunas que o `kamba_app` pode inserir, e e de proposito: a mesma
    receita corre como o papel nos testes de escrita cruzada, e uma coluna fora
    do `GRANT INSERT` dava o `42501` do privilegio em vez do da politica. A
    `media_ref` leva o tenant da linha, que e o que a
    `catalog_ingestions_media_ref_ck` exige — com outro tenant, o `CHECK`
    recusava antes de a politica dizer alguma coisa.

    Semeia o administrador: o `kamba_batch` nao tem privilegio nenhum nesta
    tabela, e o `kamba_app` nao tem `DELETE`, com que estas receitas limpam.
    """
    cursor.execute(
        "INSERT INTO platform.catalog_ingestions (tenant_id, media_ref, media_id_meta) "
        "VALUES (%s, 't/' || %s || '/catalogo/semente', %s)",
        (tenant_id, tenant_id, canario),
    )


def _importacao_do_catalogo(cursor, tenant_id: str, canario: str) -> None:
    """Uma importacao por CSV em curso (KAM-390). O canario vai no `criado_por`."""
    cursor.execute(
        "INSERT INTO platform.catalog_imports (tenant_id, ficheiro_sha256, publicar, "
        " confirmar_variacao, linhas, total, relatorio, criado_por) "
        "VALUES (%s, repeat('a', 64), false, false, '[]', 0, '[]', %s)",
        (tenant_id, canario),
    )


def _subscricao(cursor, tenant_id: str, canario: str) -> None:
    """A subscricao do tenant (KAM-059). O canario vai no `plano`.

    O `plano` tem a forma `^[a-z][a-z0-9_]*$` (o `subscriptions_plano_ck`, a
    mesma do `tenants_plano_ck`), e o canario desta bateria — `canario_<rotulo>_
    <hex>` — ja a satisfaz. Uma por tenant (`subscriptions_tenant_uq`), e e uma
    que a bateria semeia.
    """
    cursor.execute(
        "INSERT INTO platform.subscriptions (tenant_id, plano) VALUES (%s, %s)",
        (tenant_id, canario),
    )


def _ciclo_de_billing(cursor, tenant_id: str, canario: str) -> None:
    """Um ciclo aberto da subscricao do tenant (KAM-059). O canario vai no `id`.

    **Nenhuma coluna de texto livre**: o `estado` e um dominio fechado, o
    `periodo` e um intervalo de datas, e as tres outras sao chaves ou dinheiro.
    O canario vai na chave primaria, como na `conversations`, com
    `guardado=_uuid`. A subscricao vem pela subconsulta: a `ORDEM` semeia-a
    antes, e a FK composta `(tenant_id, subscription_id)` exige que seja a
    **deste** tenant.
    """
    cursor.execute(
        "INSERT INTO platform.billing_cycles "
        "(id, subscription_id, tenant_id, periodo, valor_minor) VALUES "
        "(%s, (SELECT id FROM platform.subscriptions WHERE tenant_id = %s), %s, "
        "daterange('2026-11-01', '2026-12-01'), 1)",
        (_uuid(canario), tenant_id, tenant_id),
    )


def _parcela_da_loja(cursor, tenant_id: str, canario: str) -> None:
    """Um acordo com a loja (KAM-534). O canario vai no `id`: o `motivo` recusa o que pareca um telefone."""
    cursor.execute(
        "INSERT INTO platform.subscription_items (id, tenant_id, tipo, valor_minor, valido_de, motivo, criado_por) "
        "VALUES (%s, %s, 'acordo', 1, '2026-11-01', 'acordo de ensaio', 'ana')",
        (_uuid(canario), tenant_id),
    )


def _ja_transferi(cursor, tenant_id: str, canario: str) -> None:
    """O dono disse que transferiu o mes (KAM-605). O canario vai no `id`: a `referencia` recusa o que pareca um IBAN."""
    cursor.execute(
        "INSERT INTO platform.billing_payment_claims (id, tenant_id, billing_cycle_id, referencia, segura) "
        "SELECT %s, tenant_id, id, 'TRF 001', true FROM platform.billing_cycles WHERE tenant_id = %s",
        (_uuid(canario), tenant_id),
    )


def _parcela_do_ciclo(cursor, tenant_id: str, canario: str) -> None:
    """A base de um mes, igual ao valor dele (KAM-534). O canario vai no `id`."""
    cursor.execute(
        "INSERT INTO platform.billing_cycle_items (id, tenant_id, billing_cycle_id, tipo, valor_minor) "
        "SELECT %s, tenant_id, id, 'base', valor_minor FROM platform.billing_cycles WHERE tenant_id = %s",
        (_uuid(canario), tenant_id),
    )


def _trabalho_de_imagem(cursor, tenant_id: str, canario: str) -> None:
    """Um trabalho da Foto de produtos (KAM-120). O canario vai na `idempotency_key`.

    So as colunas do `GRANT INSERT` do `kamba_app`, pela razao da ingestao do
    Catalogo AI. A `origem_ref` leva o tenant da linha, que e o que a
    `image_jobs_origem_ref_ck` exige; a `operacao` e o `provider` respeitam os
    seus `CHECK`, para que a recusa medida seja a da politica.

    Semeia o administrador: o `kamba_batch` nao tem privilegio nenhum nesta
    tabela, e o `kamba_app` nao tem `DELETE`, com que estas receitas limpam.
    """
    cursor.execute(
        "INSERT INTO platform.image_jobs "
        "(tenant_id, origem_ref, operacao, provider, idempotency_key) "
        "VALUES (%s, 't/' || %s || '/catalogo/semente', 'cutout', 'semente', %s)",
        (tenant_id, tenant_id, canario),
    )


RECEITAS: dict[tuple[str, str], Receita] = {
    ("platform", "tenants"): Receita(_tenant, "nome", "nome", "Nome alterado"),
    ("platform", "tenant_channels"): Receita(_canal, "waba_id", "estado", "ativo"),
    # Desde a revisao 0007 (KAM-009) `kamba_app` **nao altera** entitlements:
    # a revisao revogou-lhe o `UPDATE (limites, ativo)`, porque com a politica
    # `id = app.tenant_id` a linha que um contexto de tenant ve e a dele, e
    # subir os proprios limites era subir o tecto de dinheiro por pedido.
    #
    # **E depois da revisao adversarial nem insere**: o `INSERT` da `0001`
    # ficara de pe, e com `WITH CHECK (tenant_id = app.tenant_id)` um tenant
    # criava a propria linha com o tecto que quisesse — a mesma escalada por
    # outro verbo. Por isso `coluna_alteravel=None` **e**
    # `escrita_do_papel=False`: o que se prova nesta tabela passou a ser que
    # os privilegios nem existem, que e mais forte do que a politica recusar
    # — nao depende de a politica estar certa. Quem escreve e o `kamba_batch`.
    # KAM-052: a conta de pagamento. **O papel da aplicacao le e nao escreve**
    # (`escrita_do_papel=False`), e nao e uma folga: quem cria uma conta de
    # pagamento e o onboarding de retaguarda (KAM-091), nao um turno de conversa
    # — com `INSERT` concedido, um tenant declarava para onde vai o dinheiro das
    # suas vendas sem ninguem verificar os documentos da secao 10.2. Nesta
    # tabela, portanto, o X-03/X-04 troca «a politica recusa a escrita» por «o
    # privilegio nem existe», que e mais forte.
    #
    # A `coluna_alteravel` e **`None`**, e nao o `estado`. A primeira versao
    # punha o `estado` com o argumento de que ele e a unica coluna que muda no
    # ciclo de vida de uma conta — e o *gate* 6 recusou com `42501` nos dois
    # ensaios de escrita cruzada do X-04. A razao esta escrita no proprio
    # `Receita`: o `None` e para quando **nenhum papel sujeito a RLS** lhe pode
    # escrever, e e este o caso — o `kamba_app` tem so `SELECT`, e quem escreve
    # e o `kamba_batch`, que tem `BYPASSRLS` e portanto nao e sujeito a
    # politica. O `UPDATE` do ciclo de vida existe, mas nao vem de um papel que
    # a RLS limite.
    #
    # O que isso troca, e e mais forte: o X-03/X-04 passa a provar que o papel
    # **nao tem o privilegio**, em vez de provar que a politica o recusa — e
    # isso nao depende de a politica estar certa. E a mesma escolha do
    # `events_outbox` e do `events_log`.
    ("platform", "payment_accounts"): Receita(
        _payment_account,
        "provider",
        None,
        None,
        escrita_do_papel=False,
    ),
    ("platform", "entitlements"): Receita(
        _entitlement, "modulo", None, None, escrita_do_papel=False
    ),
    # KAM-043. As duas do preco opaco, e as duas **escritas pelo papel**: o
    # `kamba_app` insere nas duas, pelo que a RLS e a ultima barreira na escrita
    # e os testes de escrita cruzada medem a politica e nao a falta de
    # privilegio. E a diferenca face a `payment_accounts` ao lado, onde a
    # aplicacao so le.
    #
    # A coluna alteravel e o `nome` na oferta e o `estado` na cotacao — as duas
    # estao no `GRANT UPDATE (...)` por coluna da revisao `0028`, e tinham de
    # estar: uma coluna fora dele fazia os testes de escrita cruzada falharem
    # por privilegio onde deviam falhar por politica.
    # KAM-054, revisao `0032`. **Duas das quatro**, e as outras duas estao em
    # `SEM_RECEITA_COM_RAZAO` — ver as entradas da `manual_confirmations` e do
    # `payment_confirmers` nessa lista.
    #
    # As duas com `escrita_do_papel=False` e `coluna_alteravel=None`, e pela
    # mesma razao: **nenhum papel de aplicacao escreve nestas tabelas**. O
    # `kamba_app` tem `SELECT` e mais nada, e quem escreve sao as quatro funcoes
    # `manual_*`, que correm `SECURITY DEFINER`. O que isso troca, e e mais
    # forte: o X-03/X-04 passa a provar que o papel **nao tem o privilegio** em
    # vez de provar que a politica o recusa — e isso nao depende de a politica
    # estar certa. E a mesma escolha da `payment_accounts` e dos
    # `entitlements`.
    #
    # As duas semeiam pelo **administrador**, e aqui a razao e mais simples do
    # que nas de identidade: nem o `kamba_batch` tem `INSERT` nelas.
    ("platform", "refund_cases"): Receita(
        _caso_de_reembolso, "motivo", None, None,
        semeador="admin", escrita_do_papel=False,
    ),
    # KAM-404: a decisao e so de acrescentar. A entrada muda por coluna, mas pelo passo do
    # *trigger*; a coluna que se tenta e o `actor_type`.
    ("platform", "refund_decisions"): Receita(
        _decisao_do_dono, "actor_id", None, None, semeador="admin"
    ),
    ("platform", "bank_entries"): Receita(
        _entrada_do_banco, "actor_id", "estado", "fora", semeador="admin"
    ),
    ("platform", "fraud_signals"): Receita(
        _sinal_de_fraude, "regra", None, None,
        semeador="admin", escrita_do_papel=False,
    ),
    ("platform", "offer_terms"): Receita(_oferta, "sku", "nome", "nome alterado"),
    # KAM-061: as duas do `idx`, semeadas pelo administrador (nem o
    # `kamba_batch` tem privilegio no esquema). O documento e **escrito pelo
    # papel** — o consumidor de eventos corre como `kamba_app` —, pelo que a RLS
    # e a ultima barreira na escrita; o lexico so e lido por ele.
    ("idx", "search_doc"): Receita(
        _documento_do_indice, "product_ref", "nome_norm", "nome alterado",
        semeador="admin",
    ),
    ("idx", "termo_canonico"): Receita(
        _termo_do_lexico, "termo", None, None,
        semeador="admin", escrita_do_papel=False,
    ),
    # KAM-049: a ingestao do Catalogo AI. O *pipeline* corre como `kamba_app`,
    # que le, insere e actualiza por coluna, pelo que a RLS e a ultima barreira
    # nas duas escritas. A coluna alteravel e o `sku`, que esta no
    # `GRANT UPDATE` e que o *trigger* deixa mudar numa linha `recebida` (ele so
    # olha para o `estado`, para as perguntas e para as linhas finais).
    ("platform", "catalog_ingestions"): Receita(
        _ingestao_do_catalogo, "media_id_meta", "sku", "sku-alterado",
        semeador="admin",
    ),
    # KAM-390: a importacao por CSV. O COM corre como `kamba_app`, que insere e
    # muda por coluna: a RLS e a ultima barreira nas duas escritas.
    ("platform", "catalog_imports"): Receita(
        _importacao_do_catalogo, "criado_por", "relatorio", "[1]",
        semeador="admin",
    ),
    # KAM-059: a subscricao e o ciclo. **Nenhum papel de aplicacao lhes
    # escreve**: o `kamba_app` le, e quem escreve e o lote (a subscricao) e o
    # `kamba_pay` (o ciclo, sob a `tenant_iso`). Por isso `escrita_do_papel=False`
    # e o X-03/X-04 prova que o `kamba_app` **nao tem o privilegio**. A
    # subscricao semeia-a o lote, que tem `INSERT`; o ciclo, o administrador —
    # nem o lote lhe insere.
    ("platform", "subscriptions"): Receita(
        _subscricao, "plano", None, None, escrita_do_papel=False,
    ),
    ("platform", "billing_cycles"): Receita(
        _ciclo_de_billing, "id", None, None,
        semeador="admin", guardado=_uuid, escrita_do_papel=False,
    ),
    # KAM-534: o que a loja paga. O `kamba_app` le, e nunca escreve.
    ("platform", "subscription_items"): Receita(
        _parcela_da_loja, "id", None, None, semeador="admin", guardado=_uuid, escrita_do_papel=False,
    ),
    ("platform", "billing_payment_claims"): Receita(
        _ja_transferi, "id", None, None, semeador="admin", guardado=_uuid, escrita_do_papel=False,
    ),
    ("platform", "billing_cycle_items"): Receita(
        _parcela_do_ciclo, "id", None, None, semeador="admin", guardado=_uuid, escrita_do_papel=False,
    ),
    # KAM-120: o trabalho de imagem, pela razao da ingestao — o trabalhador
    # corre como `kamba_app`, que insere e actualiza por coluna. A coluna
    # alteravel e o `provider`, que esta no `GRANT UPDATE`, cuja forma o valor
    # respeita e que o *trigger* deixa mudar num trabalho `pendente`.
    ("platform", "image_jobs"): Receita(
        _trabalho_de_imagem, "idempotency_key", "provider", "fornecedor_alterado",
        semeador="admin",
    ),
    # **Semeia o administrador da instancia, e nao o `kamba_batch`.** A receita
    # vai buscar o contacto por subconsulta, e o `kamba_batch` **nao tem
    # `SELECT` em `platform.contacts`** — as tabelas de identidade sao do
    # `kamba_identity` (KAM-008), e o `42501` que isso da e
    # `permission denied for table contacts`, medido. E a mesma razao pela qual
    # as tres receitas de identidade usam `semeador="admin"`.
    ("platform", "price_quotes"): Receita(
        _cotacao, "sku", "estado", "revogada", semeador="admin"
    ),
    # KAM-044. As quatro das encomendas, e as quatro **escritas pelo papel**: o
    # `kamba_app` insere nas quatro, pelo que a RLS e a ultima barreira na
    # escrita e os testes de escrita cruzada medem a politica e nao a falta de
    # privilegio.
    #
    # A coluna alteravel e diferente em cada uma, e nenhuma escolha e livre:
    #
    #   orders_mirror   o `expira_at`, anulavel e sem `CHECK`. O
    #                   `estado` estava na primeira versao e nao serve: o
    #                   `test_update_sem_where_so_toca_nas_linhas_de_a` escreve
    #                   o valor **nas linhas de A**, e mudar o estado por
    #                   `UPDATE` directo levanta o *trigger* diferido (`KA005`,
    #                   sem registo na mesma transaccao) — o ensaio falhava por
    #                   uma barreira que nao e a que ele mede.
    #   order_intents   o `estado`, com `falhada`: o
    #                   `..._concluida_exige_encomenda_ck` so recusa o
    #                   `concluida` sem `order_id`, e este recibo nao tem
    #                   encomenda.
    #   order_reconciliation_issues
    #                   o `resolvida_at`, com `None`. O `estado` nao serve pela
    #                   razao do ensaio sem `WHERE`: poe-lo em `resolvida` nas
    #                   linhas de A viola o `..._resolvida_ck`, que exige o
    #                   instante no mesmo passo. Um `resolvida_at` nulo numa
    #                   divergencia aberta satisfaz a equivalencia nos dois
    #                   sentidos, e e por isso que o valor e nulo.
    #
    # **Sao tres e nao quatro**: o `order_state_log` esta em
    # `SEM_RECEITA_COM_RAZAO`, pela razao da `audit_log` — estas receitas
    # limpam com `DELETE`, e o `deny_mutation` com `ENABLE ALWAYS` recusa-o. Ver
    # a entrada dele nessa lista.
    #
    # A primeira semeia pelo **administrador**: a receita da encomenda vai
    # buscar o contacto por subconsulta, e o `kamba_batch` nao tem `SELECT` em
    # `platform.contacts` (as tabelas de identidade sao do `kamba_identity`). E
    # a mesma razao da `price_quotes`.
    ("platform", "orders_mirror"): Receita(
        _encomenda, "intent_key", "expira_at", "2030-01-01T00:00:00Z",
        semeador="admin",
    ),
    ("platform", "order_intents"): Receita(
        _recibo_de_intencao, "intent_key", "estado", "falhada",
    ),
    ("platform", "order_reconciliation_issues"): Receita(
        _divergencia, "id", "resolvida_at", None, guardado=_uuid,
    ),
    # KAM-045. O canario no `sku` e a coluna alteravel no `expira_at`, que esta
    # no `GRANT UPDATE (...)` por coluna da revisao `0033` — uma coluna fora
    # dele fazia os testes de escrita cruzada falharem por privilegio onde
    # devem falhar por politica.
    #
    # **O `estado` nao serve de coluna alteravel**, e a razao e medida: o
    # `test_update_sem_where_so_toca_nas_linhas_de_a` corre
    # `SET <coluna> = <coluna>`, e com o `estado` isso era uma mudanca de estado
    # para si mesmo — que o *trigger* `stock_reserva_transicao` nao recusa
    # (compara com `IS DISTINCT FROM`), mas que um `CHECK` acoplado recusaria se
    # o estado fosse `libertada` sem motivo. O `expira_at` nao tem `CHECK`
    # acoplado nenhum e aceita o valor de volta sem efeito.
    ("platform", "stock_reservations"): Receita(
        _reserva_de_stock, "sku", "expira_at", "2099-01-01T00:00:00+00:00",
        semeador="admin",
    ),
    # KAM-091: o estado da saga. A coluna alteravel e o `atualizado_at`, que a
    # revisao concede ao `kamba_app` no `GRANT UPDATE` por coluna e que **nao
    # tem dominio fechado nem `CHECK` acoplado** — ao contrario do `status`, que
    # tem os cinco valores e duas implicacoes ligadas ao `error_code` e ao
    # `status_de_espera`: escrever um estado qualquer ali rebentava com `23514`
    # por uma razao que nao e isolamento.
    ("platform", "provisioning_step"): Receita(
        _passo_da_saga, "external_id", "atualizado_at",
        "2099-01-01T00:00:00+00:00",
    ),
    # KAM-087: o caso de onboarding. A coluna alteravel e o
    # `owner_active_seconds`, uma das quatro do `GRANT UPDATE` por coluna ao
    # `kamba_app`, inteira e sem dominio fechado: a `fase` tem o `CHECK` dos
    # catorze e o `preflight` exige um *array*.
    ("platform", "onboarding_case"): Receita(
        _caso_de_onboarding, "nome_negocio", "owner_active_seconds", 4242,
        semeador="admin",
    ),
    # KAM-069: os destinos de transferencia. **Nenhuma coluna alteravel**, e e a
    # propriedade da tabela e nao uma lacuna da bateria: o `kamba_app` tem
    # `SELECT` e mais nada. Ver a nota da receita.
    ("platform", "tenant_destinations"): Receita(
        _destino_de_transferencia, "provider", None, None,
        escrita_do_papel=False,
    ),
    # KAM-070: o pedido do titular. O canario vai na chave primaria (ver
    # `_uuid`), a coluna alteravel e o `estado` — uma das duas do `GRANT UPDATE`
    # por coluna da `0038` — e o semeador e o administrador, por duas razoes que
    # a receita escreve: a subconsulta do contacto e o `DELETE` que papel
    # nenhum tem.
    #
    # **A `erasure_ledger` da mesma revisao nao tem receita**, e esta em
    # `SEM_RECEITA_COM_RAZAO` com a razao por extenso.
    ("platform", "dsar_requests"): Receita(
        _pedido_do_titular, "dsar_id", "estado", "em_curso",
        semeador="admin", guardado=_uuid,
    ),
    ("platform", "contacts"): _identidade(
        _contacto, "phone_hmac", "hmac_kid", KID_DE_SEMENTE, _resumo
    ),
    ("platform", "contact_deks"): _identidade(
        _dek, "kek_id", "kek_id", "kek-alterada", _texto
    ),
    ("platform", "contact_endpoints"): _identidade(
        _endpoint, "bsuid_enc", "expira_at", "2099-01-01T00:00:00+00:00", _octetos
    ),
    # KAM-394: os dados do cliente, do `kamba_identity`.
    ("platform", "contact_details"): _identidade(
        _dado_do_cliente, "valor_enc", "mudado_at", "2099-01-01T00:00:00+00:00", _octetos
    ),
    # KAM-208: o pseudonimo sem tenant. So o `kamba_identity` o le e escreve, e
    # a coluna que ele altera e o `visto_at` (a resolucao renova-o).
    ("platform", "contact_xtenant_pseudonym"): _identidade(
        _pseudonimo_sem_tenant, "pseudonimo", "visto_at", "2099-01-01T00:00:00+00:00", _resumo
    ),
    # KAM-014. A primeira tabela isolada sem coluna de texto livre: o canario
    # vai na chave primaria (ver `_uuid`). O papel que a le e escreve e o
    # `kamba_app` — e o CHR —, e a coluna que ele pode alterar e a
    # `window_expires_at`: o `UPDATE` da revisao `0009` e por coluna e nao
    # inclui o `mode`, que e de KAM-018.
    ("platform", "conversations"): Receita(
        _conversa, "id", "window_expires_at", "2099-01-01T00:00:00+00:00",
        semeador="admin", guardado=_uuid,
    ),
    # KAM-005. O produtor (`kamba_app`) insere no outbox sob `WITH CHECK` e le as
    # suas linhas; nao altera nenhuma coluna, e e por isso que a alteravel e
    # `None`. O arquivo e imutavel e so o `kamba_batch` lhe escreve: a politica
    # protege a leitura do produtor, e a escrita esta protegida pela falta de
    # privilegio (`escrita_do_papel=False`).
    # KAM-015. O canario vai na `idempotency_key`, que e `text` e parte da
    # unicidade por tenant — dois tenants podem semear o mesmo canario, que e o
    # que o X-03 precisa. O papel que a le e escreve e o `kamba_app` (e o
    # adapter), e a coluna que ele pode alterar e o `state`: o `UPDATE` da
    # revisao `0010` e por coluna e nao inclui a chave nem o `kind`.
    #
    # O valor alteravel e `failed` e nao `sent`, e isso nao e indiferente: um
    # `delivered` ou um `read` pediam `delivered_at`, e um `failed` nao pede
    # `error_code` (a coerencia e so num sentido — o codigo exige o estado, nao
    # o contrario).
    ("platform", "outbound_messages"): Receita(
        _envio, "idempotency_key", "state", "failed", semeador="admin",
    ),
    # KAM-015. O canario vai no `name`, parte da chave primaria. O `kamba_app`
    # **le e nao insere** — quem submete templates e o onboarding (KAM-091) —,
    # e por isso `escrita_do_papel=False`: o que protege a escrita e a falta de
    # privilegio, e nao a politica, que e mais forte. A coluna alteravel e o
    # `status`, que e uma das seis que o `UPDATE` por coluna da revisao `0010`
    # concede, porque os webhooks de template escrevem-na.
    ("platform", "message_templates"): Receita(
        _template, "name", "status", "approved",
        semeador="admin", escrita_do_papel=False,
    ),
    # KAM-019. As duas do handoff. Na passagem, a coluna alteravel e o
    # `status`, que e uma das quatro que o `UPDATE` por coluna da revisao `0011`
    # concede — e e a que o ciclo de vida muda. Na conta, e o `token_ref`, que
    # muda na rotacao do segredo; e **a mesma coluna onde vai o canario**, o que
    # aqui nao e problema: o teste de escrita cruzada escreve um valor novo e o
    # que se afirma e que a escrita **nao acontece** na linha do outro tenant.
    ("platform", "handoffs"): Receita(
        _handoff, "motivo", "status", "cancelled", semeador="admin",
    ),
    ("platform", "handoff_accounts"): Receita(
        # **Sem coluna alteravel**, como a `events_outbox`: a `0011` deixou de
        # conceder `UPDATE` em `handoff_accounts` a `kamba_app`, porque o unico
        # caminho que o justificava (a reposicao do `01` §11.5) nao existe.
        _conta_de_handoff, "token_ref", None, None, semeador="admin",
    ),
    # KAM-020. O canario vai no `media_id` (ver `_midia`): a
    # `media_assets_origem_uq` leva o `tenant_id`, pelo que os dois tenants
    # podem semear o mesmo valor — ao contrario da `handoffs`, cuja chave
    # primaria e global. **Sem coluna alteravel**, e a razao e uma restricao e
    # nao uma escolha: ver a nota do `_midia`.
    ("platform", "media_assets"): Receita(
        _midia, "media_id", None, None, semeador="admin",
    ),
    # KAM-021. O canario vai no `event_key`, pela razao do `_midia`: a
    # `channel_quality_log_event_key_uq` leva o `tenant_id`, pelo que os dois
    # tenants podem semear o mesmo valor. **Sem coluna alteravel**, e aqui e um
    # privilegio e nao uma restricao: a `0014` nao concede `UPDATE` a
    # `kamba_app` — um registo de transicoes nao se corrige.
    ("platform", "channel_quality_log"): Receita(
        _transicao_de_qualidade, "event_key", None, None, semeador="admin",
    ),
    # KAM-022. O canario vai no `text_version` (ver o `_prova_de_consentimento`):
    # e a unica das nove colunas que aceita um valor arbitrario, e a
    # `consent_event_prova_uq` leva o `tenant_id`, pelo que os dois tenants
    # podem semear o mesmo valor. **Sem coluna alteravel**, e aqui e o
    # **criterio 6** e nao uma consequencia: a `0015` nao concede `UPDATE` nem
    # `DELETE` a `kamba_app`, porque uma prova que se possa corrigir nao e
    # prova.
    #
    # A `consent_texts` **nao tem receita e nao a devia ter**: nao tem
    # `tenant_id`, pelo que a descoberta do X-05 nao a encontra — o gate 6
    # pergunta por RLS as tabelas que tem a coluna.
    ("platform", "consent_event"): Receita(
        _prova_de_consentimento, "text_version", None, None, semeador="admin",
    ),
    # KAM-016. O canario vai no `waba_id`, que esta na
    # `channel_onboarding_tenant_waba_uq` e **leva o `tenant_id`**: os dois
    # tenants podem semear o mesmo valor, que e o que o X-03 precisa. **Sem
    # coluna alteravel e sem escrita do papel**, e as duas sao privilegios: a
    # `0017` da a `kamba_app` `SELECT` e mais nada, porque o onboarding e
    # provisionamento e quem provisiona e o `kamba_batch` (dicionario §3.2). E a
    # primeira tabela deste esquema em que o `kamba_app` **le e nao escreve
    # nada** — a `message_templates` le e altera, a `events_dlq` escreve e nao
    # le; esta so le.
    # KAM-017. O canario vai no `id`, como na `conversations`: e a **segunda**
    # tabela isolada sem coluna de texto livre, e isso nao e acidente — o
    # criterio 2 do ticket proibe persistir corpos de mensagens, e a forma de
    # garantir a regra e nao haver onde. Usa o canal que o `ComDoisTenants` ja
    # semeou e **nao cria um seu**: a primeira versao criava, e o gate 6
    # devolveu doze falhas, porque metade da bateria assume um canal por tenant.
    # Ao contrario da `channel_onboarding`, aqui `kamba_app` **escreve** — a
    # coexistencia corre no caminho de um webhook —, e por isso ha coluna
    # alteravel. Semeia o administrador porque o `kamba_batch` tem `SELECT` e
    # `DELETE` e **nao** `INSERT`.
    ("platform", "channel_coexistence"): Receita(
        _coexistencia_do_canal, "id", "estado", "sincronizado",
        semeador="admin", guardado=_uuid,
    ),
    ("platform", "channel_onboarding"): Receita(
        _tentativa_de_onboarding, "waba_id", None, None, escrita_do_papel=False,
    ),
    # KAM-115: a terceira tabela isolada sem coluna de texto livre, e aqui isso e
    # o DoD «endereco do dono so em cifra». O canario vai no `id`; a coluna
    # alteravel e o `endereco_enc`, que esta no `GRANT UPDATE` por coluna da
    # `0019` e so tem `CHECK` de comprimento minimo. Semeia o administrador: o
    # `kamba_batch` nao tem `INSERT` aqui, de proposito.
    ("platform", "owner_contacts"): Receita(
        _contacto_do_dono, "id", "endereco_enc", b"" * 40,
        semeador="admin", guardado=_uuid,
    ),
    # KAM-115: aqui **ha** coluna de texto livre e o canario vai no `episodio`.
    # A coluna alteravel e `tentativas` e nao `estado`, porque o
    # `owner_notices_entrega_ck` liga o `estado = 'entregue'` ao `entregue_at` e
    # um `UPDATE` de uma coluna so levantava `23514` antes de a politica ser
    # avaliada. Semeia o `kamba_batch`, que escreve os lembretes do criterio 4.
    ("platform", "owner_notices"): Receita(
        _aviso_ao_dono, "episodio", "tentativas", 7,
    ),
    # KAM-118: as fichas das accoes sensiveis do dono. O canario vai na `ref`;
    # a coluna alteravel e o `estado`, que esta no `GRANT UPDATE` por coluna do
    # `kamba_app` (ver a receita).
    ("platform", "owner_actions"): Receita(
        _accao_do_dono, "ref", "estado", "cancelada", semeador="admin",
    ),
    # KAM-123: os pedidos de orcamento. O canario vai no `sku`; a coluna
    # alteravel e o `estado`, que esta no `GRANT UPDATE` por coluna.
    ("platform", "quote_requests"): Receita(
        _pedido_de_orcamento, "sku", "estado", "cancelado", semeador="admin",
    ),
    # KAM-224: a resposta do AGR. O canario vai no `texto`; a coluna alteravel
    # e o `entregue_at`, que e o unico `GRANT UPDATE` por coluna.
    ("platform", "agent_replies"): Receita(
        _resposta_do_agr, "texto", "entregue_at", "2099-01-01T00:00:00+00:00", semeador="admin",
    ),
    # KAM-438: a fila de lembretes, com `UPDATE` por coluna.
    ("platform", "reminders"): Receita(
        _lembrete, "chave", "proxima_at", "2099-01-01T00:00:00+00:00", semeador="admin",
    ),
    # KAM-475: o aviso guardado, com `UPDATE` por coluna.
    ("platform", "held_notices"): Receita(
        _aviso_guardado, "consumer", "motivo", "modo_pausada", semeador="admin",
    ),
    # KAM-393: o carrinho guardado, com `UPDATE` por coluna.
    ("platform", "saved_carts"): Receita(
        _carrinho_guardado, "draft_id", "expira_at", "2099-01-01T00:00:00+00:00", semeador="admin",
    ),
    # KAM-412: o que se procurou na loja, com `UPDATE` so da contagem.
    ("dat", "procura_dia"): Receita(_procura_do_dia, "chave", "vezes", 7, semeador="admin"),
    # KAM-395: a morada de entrega. So a identidade ve a cifra.
    ("platform", "delivery_addresses"): _identidade(
        _morada_de_entrega, "referencia_enc", "expira_at", "2099-01-01T00:00:00+00:00", _octetos
    ),
    # KAM-433: o pedido da segunda pessoa. O painel le-o como `kamba_identity` e so escreve por
    # funcao, que o `segunda_pessoa.bd.test.ts` mede entre lojas.
    ("platform", "payment_confirmer_requests"): Receita(
        _pedido_da_segunda_pessoa, "codigo_resumo", None, None,
        papel="identity", semeador="admin", guardado=_resumo_hex, escrita_do_papel=False,
    ),
    # KAM-402: os dados bancarios por confirmar. O painel ve so o IBAN e o prazo, e escreve por funcao; o
    # `tests_pagamentos/test_transferencia.py` mede-as.
    ("platform", "payment_account_changes"): Receita(
        _mudanca_de_conta, "codigo_resumo", None, None,
        semeador="admin", guardado=_resumo_hex, leitura_do_papel=False, escrita_do_papel=False,
    ),
    # KAM-495: as confirmacoes paradas. O `kamba_app` nao as le nem escreve: pergunta por funcao, que o
    # `tests_pagamentos/test_suspensao_das_confirmacoes.py` mede entre lojas.
    ("platform", "payment_confirmation_suspensions"): Receita(
        _confirmacoes_paradas, "operador", None, None,
        semeador="admin", guardado=_resumo_hex, leitura_do_papel=False, escrita_do_papel=False,
    ),
    # KAM-533: a verificacao dos pagamentos. So o `kamba_batch` as le e escreve, fora da RLS; o
    # `tests_entrada/test_verificacao_dos_pagamentos.py` mede-as com duas lojas.
    ("platform", "payment_anomalies"): Receita(
        _anomalia, "chave", None, None, semeador="admin", leitura_do_papel=False, escrita_do_papel=False,
    ),
    ("platform", "payment_ledger_proofs"): Receita(
        _prova_do_registo, "row_hash", None, None,
        semeador="admin", guardado=_resumo, leitura_do_papel=False, escrita_do_papel=False,
    ),
    # KAM-223: a mensagem que entra no AGR. O canario vai no `texto`; nenhuma
    # coluna se altera, e a escrita cruzada prova que o `UPDATE` nem existe.
    ("platform", "agent_messages"): Receita(
        _mensagem_do_agr, "texto", None, None, semeador="admin",
    ),
    # KAM-223: a troca de telefone do dono, do `kamba_identity`. O canario vai
    # no `pedido`; a coluna alteravel e o `prazo`, do `GRANT UPDATE` por coluna.
    ("platform", "owner_phone_changes"): Receita(
        _troca_do_dono, "pedido", "prazo", "2099-01-01T00:00:00+00:00",
        papel="identity", semeador="admin",
    ),
    # KAM-556: o pedido do dono sem o telemovel. O `kamba_identity` nao le o motivo nem insere; o que ele le e muda por
    # coluna mede-se com duas lojas em `../tests_pagamentos/test_uma_pessoa_devolve_a_loja.py`.
    ("platform", "owner_recovery"): Receita(
        _pedido_do_dono, "motivo", None, None,
        papel="identity", semeador="admin", leitura_do_papel=False, escrita_do_papel=False,
    ),
    # KAM-677: a visita a loja. O lote e o painel so leem o `tenant_id` e o `estado`, e com duas lojas mede-se em
    # `../tests_pagamentos/test_uma_visita_a_loja.py`.
    ("platform", "store_visit"): Receita(
        _visita_a_loja, "morada", None, None, semeador="admin", leitura_do_papel=False, escrita_do_papel=False,
    ),
    # KAM-121: o perfil de marca, o calendario e os itens do social. O
    # `kamba_app` le, insere e muda por coluna; o `kamba_batch` nao tem
    # privilegio nenhum, pelo que semeia o administrador.
    ("platform", "brand_profile"): Receita(
        _perfil_de_marca, "publico", "nome", "Loja Nova", semeador="admin",
    ),
    ("platform", "content_calendar"): Receita(
        _calendario_social, "versao_politica", "estado", "substituido", semeador="admin",
    ),
    ("platform", "content_items"): Receita(
        _item_social, "tema", "legenda", "Legenda nova", semeador="admin",
    ),
    # KAM-236: as revogacoes do painel. O canario vai no `sid`, e a coluna
    # alteravel e o `expira_at`, uma das duas do `GRANT UPDATE` por coluna.
    ("platform", "painel_revogacao"): Receita(
        _revogacao_do_painel, "sid", "expira_at", "2099-01-01T00:00:00+00:00",
        semeador="admin", guardado=_uuid,
    ),
    # KAM-240: a idempotencia do painel. O canario vai na `chave`, e a coluna
    # alteravel e o `expira_at`, uma das cinco do `GRANT UPDATE` por coluna.
    ("platform", "painel_idempotencia"): Receita(
        _idempotencia_do_painel, "chave", "expira_at", "2099-01-01T00:00:00+00:00",
        semeador="admin",
    ),
    # KAM-248: as provas do encerramento. O canario vai no `segredo_hmac`, em
    # hexadecimal, e a coluna alteravel e o `expira_at`.
    ("platform", "offboarding_prova"): Receita(
        _prova_do_encerramento, "segredo_hmac", "expira_at", "2099-01-01T00:00:00+00:00",
        semeador="admin", guardado=_resumo_hex,
    ),
    # KAM-425: as definicoes da loja. O canario vai no `actor_id`. Sem coluna
    # alteravel: e so de acrescentar, e nenhum papel tem `UPDATE`.
    ("platform", "tenant_settings"): Receita(
        _definicao_da_loja, "actor_id", None, None, semeador="admin"
    ),
    # KAM-396: as zonas de entrega. O COM altera-as como `kamba_app`.
    ("platform", "delivery_zones"): Receita(
        _zona_de_entrega, "actor_id", "preco_minor", 1, semeador="admin"
    ),
    # KAM-397: os pontos de levantamento, com a mesma forma.
    ("platform", "pickup_points"): Receita(
        _ponto_de_levantamento, "actor_id", "preparacao_min", 1, semeador="admin"
    ),
    # KAM-391: os pontos de stock, com a mesma forma.
    ("platform", "stock_points"): Receita(
        _ponto_de_stock, "actor_id", "activo", False, semeador="admin"
    ),
    ("platform", "events_outbox"): Receita(
        _evento_no_outbox, "agregado_id", None, None, semeador="admin"
    ),
    # O contador e a unica tabela de eventos que `kamba_app` **altera** (so a
    # coluna `seq`, pelo `ON CONFLICT` do `evt_emitir`), e por isso e a unica em
    # que a coluna alteravel nao e `None`.
    ("platform", "evt_agregado_seq"): Receita(
        _contador_do_agregado, "agregado_id", "seq", 7, semeador="admin"
    ),
    ("platform", "events_log"): Receita(
        _evento_no_arquivo, "agregado_id", None, None,
        semeador="admin", escrita_do_papel=False,
    ),
    # KAM-006. `kamba_app` insere e le as suas linhas da janela de
    # deduplicacao, e nao altera nenhuma: apagar ou mexer numa linha daqui era
    # permitir que o efeito se repetisse, e isso e da retencao (`kamba_batch`).
    ("platform", "events_consumed"): Receita(
        _consumo, "agregado_id", None, None, semeador="admin"
    ),
    # A DLQ e o unico sitio onde `kamba_app` **escreve sem ler**: o `id` e
    # sequencial e um papel com RLS que o lesse media o volume de falhas do
    # vizinho. Por isso `leitura_do_papel=False` — e **`escrita_do_papel`
    # fica a `True`**, que e a omissao: a revisao 0005 da `INSERT` a
    # `kamba_app` nesta tabela, e a politica e a ultima barreira nessa escrita.
    #
    # Esteve `False`, e isso tirava a tabela de **todos** os testes de escrita
    # cruzada ao mesmo tempo que o comentario afirmava que o X-04 os corria.
    # Duas dimensoes independentes — ler e escrever — tratadas como uma.
    ("platform", "events_dlq"): Receita(
        _entrada_na_dlq, "erro", None, None,
        semeador="admin", leitura_do_papel=False,
    ),
    # As accoes externas: `kamba_app` regista e fecha a sua (o `UPDATE` e por
    # coluna, e o `estado` e uma delas).
    ("platform", "evt_acoes"): Receita(
        _accao_externa, "accao", "estado", "falhada", semeador="admin"
    ),
    # KAM-009. O contador e a unica das duas que `kamba_app` **altera**, e so
    # em duas colunas (`valor`, `actualizado_at`): e o que a `ten_consumir`
    # precisa para o `ON CONFLICT DO UPDATE`. Semeia-se com `kamba_batch`, que
    # tem as quatro operacoes nas duas tabelas desde a revisao 0007.
    ("platform", "tenant_usage"): Receita(_uso, "chave_limite", "valor", 42),
    # O livro **nao se altera**: `kamba_app` tem `SELECT` e `INSERT` e mais
    # nada, e e isso que torna a chave de idempotencia uma marca e nao um
    # estado. Por isso `coluna_alteravel=None` — o X-04 prova, nesta tabela,
    # que o privilegio de `UPDATE` nem existe, que e mais forte do que provar
    # que a politica o recusava.
    ("platform", "usage_ledger"): Receita(
        _livro_de_uso, "idempotency_key", None, None
    ),
    # KAM-029. **Tem receita, ao contrario da `tool_audit`**, e a diferenca e a
    # unica que importa a estas receitas: esta tabela nao e *append-only* e
    # apaga-se com `DELETE`. O que a protege e o `UPDATE` por coluna, e por isso
    # `coluna_alteravel="estado"` — e a coluna que o papel da aplicacao **pode**
    # alterar, e e com ela que o X-04 mede se a politica recusa alterar a linha
    # de outro tenant. O `args_hash` nao servia: o papel nem tem privilegio nele,
    # e o que isso prova esta no `test_privilegios`.
    #
    # O canario vai no `tool` e nao na `key`, e nao e preferencia: a `key` tem
    # `CHECK (key ~ '^[0-9a-f]{64}$')` (criterio 6) e um canario nao casa. O
    # `tool` tem a gramatica de identificador, que o `canario()` respeita.
    # O semeador e o **administrador da instancia** e nao o `kamba_batch`, pela
    # razao que o `Receita.semeador` escreve: o `kamba_batch` so tem `SELECT` e
    # `DELETE` nesta tabela (revisao `0022`), porque quem purga nao insere. Com
    # ele, a semente falhava por falta de privilegio — e o privilegio que falta
    # e precisamente o que se quer que falte.
    ("platform", "tool_idempotency"): Receita(
        _reserva_de_tool, "tool", "estado", "falhada", semeador="admin"
    ),
    # KAM-047: as quatro da agenda (revisao `0025`, esquema `servicos`).
    #
    # **As tres do catalogo sao so de leitura para o `kamba_app`**, pelo que
    # `coluna_alteravel=None` **e** `escrita_do_papel=False`: o que se prova
    # nelas e que os privilegios nem existem — mais forte do que a politica
    # recusar, porque nao depende de a politica estar certa. E a mesma forma da
    # `entitlements`, e pela mesma razao de fundo: quem cria a agenda de uma PME
    # e a retaguarda (KAM-091), e um tenant que pudesse inserir recursos abria
    # intervalos que o dono nunca disponibilizou.
    ("servicos", "services"): Receita(
        _servico, "nome", None, None, escrita_do_papel=False
    ),
    ("servicos", "resources"): Receita(
        _recurso, "nome", None, None, escrita_do_papel=False
    ),
    # A `availability_rules` **nao tem coluna de texto livre** — o `fuso` tem de
    # existir no catalogo do servidor —, pelo que o canario vai na chave
    # primaria, como na `conversations` do KAM-014. Ver `_uuid`.
    ("servicos", "availability_rules"): Receita(
        _regra, "rule_id", None, None, escrita_do_papel=False, guardado=_uuid
    ),
    # **A `bookings` e a unica onde o `kamba_app` escreve**, e por isso a unica
    # em que a RLS e a ultima barreira na escrita: o `INSERT` esta sob
    # `WITH CHECK (tenant_id = app.tenant_id)` e e isso que o X-04 ataca. A
    # coluna alteravel e o `estado` — uma das tres que a revisao `0025` lhe
    # concede por coluna —, e `cancelada` e um valor valido que **liberta** o
    # intervalo, pelo que a escrita cruzada nao deixa a tabela num estado que a
    # proxima receita nao consiga semear.
    #
    # O canario vai no `slot_id`, que e `text` e cabe la tal e qual; a
    # unicidade dele e `(tenant_id, contact_id, slot_id)` **parcial**, logo dois
    # tenants podem semear o mesmo canario — que e o que o X-03 precisa.
    ("servicos", "bookings"): Receita(
        _marcacao, "slot_id", "estado", "cancelada", semeador="admin"
    ),
    # KAM-114. Semeia o administrador da instancia, como a receita da conversa e
    # a do handoff: o `INSERT` do `kamba_app` esta sob `WITH CHECK` e esta
    # receita nao define contexto.
    ("platform", "draft_decisions"): Receita(
        _rascunho, "turn_id", "motivo", "tom", semeador="admin"
    ),
}

#: As duas tabelas da auditoria **nao** entram nas receitas, e nenhuma das
#: razoes e esquecimento (KAM-012).
#:
#: `audit_heads` tem `tenant_id` e nao tem RLS — a unica tabela do schema nessa
#: situacao, declarada em `ci/rls_exceptions.yaml` com o ADR que a funda. Numa
#: tabela sem politica nao ha politica que provar.
#:
#: `audit_log` tem RLS, mas e **append-only**: um trigger `ENABLE ALWAYS`
#: recusa `DELETE`, e estas receitas semeiam e apagam. Semea-la aqui obrigava
#: a desligar o trigger na limpeza — que e exactamente o defeito que a revisao
#: adversarial deste ticket apanhou noutro sitio: DDL confirmado numa limpeza
#: repara o esquema na base viva e esconde regressoes de tudo o que corre a
#: seguir. O isolamento desta tabela prova-se em
#: `db/tests/test_auditoria.py::TestIsolamento`, que faz as mesmas perguntas
#: do X-04 (escrever no tenant de outro, escrever a cadeia de plataforma) sem
#: precisar de apagar nada.
#: A `tool_audit` junta-se-lhes pela razao da `audit_log`, e so por essa
#: (KAM-028): tem RLS e politica `tenant_iso`, e e *append-only* por um
#: *trigger* `ENABLE ALWAYS` que recusa o `DELETE` com que estas receitas
#: limpam. O isolamento dela prova-se em `db/tests_agr/test_tool_audit.py`, que
#: faz as perguntas do X-04 — ler e escrever no tenant de outro, e sem contexto
#: nenhum — sem precisar de apagar linha nenhuma.
#:
#: **As duas do KAM-053 trazem uma razao nova a esta lista, e vale a pena
#: separa-la das de cima.** Todas as entradas anteriores dizem «esta bateria nao
#: consegue **limpar** a tabela»; a `payment_charges` diz outra coisa — esta
#: bateria consegue semea-la e limpa-la, e o que ela nao consegue e **medir a
#: politica**, porque um `BEFORE INSERT` recusa antes de o `WITH CHECK` ser
#: avaliado. A razao esta por extenso na entrada, com a medicao. A distincao
#: importa para quem ler esta lista a procura de um padrao: «sem receita» nao
#: significa sempre «append-only».
SEM_RECEITA_COM_RAZAO = {
    # KAM-391: a quantidade de um artigo num ponto. O texto dela e o `sku` da oferta, que a FK exige: a
    # receita precisava de uma segunda oferta por loja, e os testes contam uma. Le-se e escreve-se de
    # outra loja em `../tests_encomendas/test_pontos_de_stock.py`.
    ("platform", "stock_levels"),
    ("platform", "audit_heads"),
    ("platform", "audit_log"),
    ("platform", "tool_audit"),
    # KAM-070: o ledger de apagamentos, e **a razao nao e nenhuma das tres de
    # cima, nem a da `payment_events`**. Diz-se por extenso, porque uma entrada
    # desta lista lida pelo padrao errado e uma porta aberta com a aparencia de
    # excepcao fundada.
    #
    # Nao e a da `tool_audit`: esta tabela e *append-only* **por privilegio** e
    # nao por *trigger* — nenhum papel tem `UPDATE` nem `DELETE`, e nao ha
    # `ENABLE ALWAYS` nenhum. O administrador da instancia **consegue** limpa-la,
    # como limpa a `conversations`, pelo que «esta bateria nao a sabe limpar»
    # seria falso. E nao e a da `payment_events`: ha quem possa inserir — quatro
    # papeis, um por escopo que aplica —, pelo que ha receita possivel.
    #
    # Fica de fora por decisao e nao por barreira, e o preco esta medido nos
    # dois sentidos. A unica coisa que torna esta tabela *append-only* e a
    # ausencia dos privilegios: nao ha segunda camada por baixo. Uma receita
    # aqui fazia desta bateria o **unico** sitio do repositorio onde uma linha
    # do ledger e apagada, e por uma identidade que esta fora do modelo de
    # privilegios — e o que o criterio 6 le depois de um restauro e exactamente
    # «as linhas que ninguem apagou». O que se perde em troca e a medicao da
    # politica desta tabela por esta bateria, que **nao** esta feita noutro
    # sitio: a caixa fica com credor no bloco do KAM-070, para a bateria propria
    # do modulo. Nao se escreve aqui que esta provada em lado nenhum, porque nao
    # esta.
    #
    # A `dsar_requests` da mesma revisao **tem** receita, e a diferenca e so o
    # *trigger* que nenhuma das duas tem: la o `DELETE` do administrador tambem
    # e a unica forma de limpar, mas la nao e a falta de `DELETE` que faz a
    # tabela ser o que e — um pedido do titular e mutavel por desenho, tem
    # `UPDATE` de duas colunas, e e isso que a bateria mede.
    ("platform", "erasure_ledger"),
    # KAM-090: a prova de aceite contratual, pela razao da `erasure_ledger`: e
    # *append-only* por privilegio, nenhum papel tem `UPDATE` (as receitas
    # precisam de uma coluna alteravel) nem `DELETE`, e uma receita fazia desta
    # bateria o unico sitio onde uma prova de aceite se apaga. **Ao contrario
    # da `erasure_ledger`, a politica desta mede-se noutro sitio**: o
    # `test_a_aplicacao_escreve_no_seu_tenant_e_nao_ve_o_dos_outros` do
    # `db/tests/test_contratos_schema.py` le com o contexto de B a linha de A
    # (zero) e escreve com o contexto de B uma linha de A (`42501`), pela
    # ligacao da aplicacao.
    ("platform", "contract_acceptance"),
    # KAM-071: o registo da purga, pela razao da `erasure_ledger`: *append-only*
    # por privilegio — o `kamba_batch` tem `SELECT, INSERT`, nenhum papel tem
    # `UPDATE` nem `DELETE` —, e uma receita fazia desta bateria o unico sitio
    # onde a prova de uma purga se apaga. **A politica mede-se noutro sitio:** o
    # `db/tests/test_retencao_bd.py` prova que a aplicacao nao alcanca a tabela
    # (`42501`) e que o lote escreve e nao altera nem apaga; e as linhas de
    # `tenant_id` nulo sao invisiveis a `tenant_iso` para quem nao tem
    # `BYPASSRLS`, que e a mesma forma do `audit_log`.
    ("platform", "purge_log"),
    # KAM-087: a verificacao K1, porque **a aplicacao nao a alcanca**: o
    # `kamba_app` nao tem privilegio nenhum nesta tabela — as marcas sao o
    # motivo interno, que o criterio 7 reserva ao T&S —, e quem a escreve e o
    # `kamba_batch`, com `BYPASSRLS`. Uma receita nao tinha papel sujeito a
    # RLS para ler nem para escrever. **A politica mede-se no catalogo:** o
    # `db/tests/test_kyc_schema.py` prova a `tenant_iso` com o `tenant_id` nos
    # dois lados e a RLS ligada e forcada, e a FK composta para o caso.
    ("platform", "kyc_check"),
    # KAM-088: a decisao de screening, pela razao da `contract_acceptance`: e
    # *append-only* por privilegio **e** por *trigger* — nenhum papel tem
    # `UPDATE` (as receitas precisam de uma coluna alteravel) nem `DELETE`, e
    # o *trigger* recusa tambem ao administrador o `DELETE` com que as
    # receitas limpam. **A politica mede-se noutro sitio**: o
    # `test_a_aplicacao_escreve_no_seu_tenant_e_nao_ve_o_dos_outros` do
    # `db/tests/test_screening_schema.py` le com o contexto de B a linha de A
    # (zero) e escreve com o contexto de B uma linha de A (`42501`), pela
    # ligacao da aplicacao.
    ("platform", "screening_decision"),
    # KAM-089: a fila de revisao, pela razao do `kyc_check` **e** da
    # `screening_decision`. **A aplicacao nao a alcanca**: o `kamba_app` nao tem
    # privilegio nenhum nas duas tabelas (o motivo interno e so do T&S), e quem
    # escreve e o `kamba_batch`, com `BYPASSRLS` — uma receita nao tinha papel
    # sujeito a RLS. E o registo de decisoes e *append-only* por *trigger*, que
    # recusa o `DELETE` com que as receitas limpam. **A politica mede-se
    # noutro sitio**: o `TestIsolamento` do `db/tests/test_revisao_schema.py`
    # le pela ligacao da auditoria (o unico papel com `SELECT` sujeito a RLS)
    # um caso e a sua decisao com o contexto do tenant dono (uma linha), com o de
    # outro tenant (zero) e sem contexto (zero), nas duas tabelas e na vista; o
    # `TestPrivilegios` mede a RLS ligada e forcada e o `42501` da aplicacao.
    ("platform", "review_case"),
    ("platform", "review_decision_log"),
    # KAM-092: os gates de activacao e o registo de estados do tenant. **A
    # aplicacao nao escreve nenhum dos dois**: os gates sao a condicao da
    # activacao e so o lote os escreve (com `BYPASSRLS`), e o registo e do
    # `transition_tenant`, que corre como o lote. O registo e *append-only* por
    # *trigger*, que recusa o `DELETE` com que as receitas limpam; e um gate
    # pede o caso do tenant (FK composta), que e unico por tenant e colidia com
    # a receita do `onboarding_case`. **A politica mede-se noutro sitio**: o
    # `db/tests/test_eventos_do_tenant.py` le os gates pela ligacao da
    # aplicacao com o contexto de A (os de A e nao os de B), recusa-lhe a
    # escrita (`42501`), e le o registo pela auditoria com o contexto do dono
    # (uma linha) e de outro tenant (zero).
    ("platform", "onboarding_gate"),
    ("platform", "tenant_state_log"),
    # KAM-094: as tentativas do teste ponta a ponta, pela razao dos gates: a
    # tentativa pede o caso do tenant (FK composta), que e unico por tenant e
    # colidia com a receita do `onboarding_case`. **A politica mede-se noutro
    # sitio**: o `test_rls_forcada_e_b_nao_ve_nem_escreve_a_tentativa_de_a` do
    # `db/tests/test_catalogo_minimo_schema.py` escreve pela aplicacao com o
    # contexto de A, le com o de A (uma linha) e com o de B (zero), recusa a
    # escrita no tenant de outro e mede a RLS ligada e forcada.
    ("platform", "onboarding_smoke"),
    # KAM-236: o desafio do OTP, pela razao das tentativas: aponta o caso do
    # tenant (FK composta), que e unico por tenant e colidia com a receita do
    # `onboarding_case`. **A politica mede-se noutro sitio**: o `TestIsolamento`
    # do `db/tests/test_inscricao_na_base_schema.py` escreve pela aplicacao com
    # o contexto de A, le com o de A (uma linha), com o de B e sem contexto
    # (zero), e recusa a escrita no tenant de outro.
    ("platform", "onboarding_otp"),
    # KAM-239: o estado do guia, pela mesma razao: aponta o caso do tenant (FK
    # composta), que e unico por tenant. **A politica mede-se noutro sitio**: o
    # `db/tests/test_guia_na_base_schema.py` escreve pela aplicacao com o
    # contexto de A, le com o de A (uma linha), com o de B e sem contexto
    # (zero), e recusa a escrita no tenant de outro.
    ("platform", "onboarding_guia"),
    # KAM-531: o aviso ao dono de um registo e a chave de um documento. Nenhum papel sujeito a RLS os toca, nem a
    # ler: `db/tests_pagamentos/test_uma_pessoa_ve_os_documentos.py` mede o `42501` da aplicacao e da identidade.
    ("platform", "onboarding_aviso"),
    ("platform", "kyc_acesso"),
    # KAM-097: os sinais e as sancoes de T&S, pela razao da
    # `screening_decision`: *append-only* por privilegio **e** por *trigger*
    # (`ts_imutavel`), que recusa tambem ao administrador o `DELETE` com que as
    # receitas limpam, e ninguem tem `UPDATE`. **A politica mede-se noutro
    # sitio**: o `TestIsolamento` do `db/tests/test_trust_schema.py` escreve e le
    # pela ligacao da aplicacao com o contexto de A e de B (zero linhas de A, e
    # `42501` a escrever no tenant de outro), e o `TestPrivilegios` mede a RLS
    # ligada e forcada.
    ("platform", "ts_signal"),
    ("platform", "ts_sanction"),
    # KAM-096: o nivel de confianca. **A aplicacao nao o escreve**: so le, por
    # coluna, o tecto do seu tenant, e quem escreve e o `kamba_batch`, com
    # `BYPASSRLS`. E uma receita nao tinha onde guardar o canario sem pagar o K1
    # inteiro: o *trigger* `trust_level_guardar` so deixa nascer a linha com o
    # caso de onboarding do tenant e uma verificacao `k1_ok`, e as colunas de
    # texto sao dominios fechados ou tem forma por `CHECK`. **A politica mede-se
    # noutro sitio**: o `TestIsolamento` do `db/tests/test_confianca_schema.py`
    # le o nivel pela ligacao da aplicacao com o contexto do tenant dono (uma
    # linha), com o de outro tenant (zero) e sem contexto (zero), e mede a RLS
    # ligada e forcada e o `42501` da aplicacao a escrever.
    ("platform", "trust_level"),
    # KAM-098: as fases do off-boarding, pela razao da regua de cobranca. **A
    # aplicacao nao a alcanca**: o `kamba_app` nao tem privilegio nenhum na
    # tabela, e quem escreve e o `kamba_batch`, com `BYPASSRLS`. **A politica
    # mede-se noutro sitio**: o `test_a_rls_esta_ligada_e_forcada` do
    # `db/tests/test_offboarding.py` le as fases pela auditoria com o contexto do
    # tenant dono (sete linhas), com o de outro (zero) e sem contexto (zero), e o
    # `test_a_aplicacao_nao_le_nada` mede o `42501` da aplicacao.
    ("platform", "offboarding_run"),
    # KAM-095: a lista de espera, pela razao da fila de revisao. **A aplicacao
    # nao a alcanca**: o `kamba_app` nao tem privilegio nenhum na tabela, e quem
    # escreve e o `kamba_batch`, com `BYPASSRLS`. E uma receita nao tinha onde
    # guardar o canario: o *trigger* `waitlist_entry_do_caso` reescreve no `INSERT`
    # todas as colunas menos o `onboarding_id` e o `tenant_id`, e o
    # `onboarding_id` tem de ser o de um caso do tenant em `aprovado` ou
    # `aguarda_es` — o caso que a receita do `onboarding_case` semeia nasce em
    # `registo`, com um `id` gerado. **A politica mede-se noutro sitio**: o
    # `TestPrivilegios` do `db/tests/test_lista_espera_schema.py` le pela
    # ligacao da auditoria uma entrada com o contexto do tenant dono (uma
    # linha), com o de outro tenant (zero) e sem contexto (zero), mede a RLS
    # ligada e forcada e o `42501` da aplicacao. A `onboarding_capacity` nao tem
    # `tenant_id` e nao entra na descoberta.
    ("platform", "waitlist_entry"),
    # KAM-058: os passos da regua de cobranca, pela razao da lista de espera.
    # **A aplicacao so le quatro colunas** (KAM-534, o que a pagina da loja diz), nenhuma
    # com lugar para o canario, e quem escreve e o `kamba_batch`, com `BYPASSRLS`. E uma
    # receita precisava de um ciclo com cobranca, que so o ledger escreve, e o ledger
    # nao se apaga na limpeza. **A politica mede-se noutro sitio**: o
    # `db/tests_pagamentos/test_regua_de_cobranca.py` le pela auditoria e pela aplicacao um passo
    # com o contexto do tenant dono (uma linha), com o de outro (zero) e sem
    # contexto (zero), mede a RLS ligada e forcada e o `42501` da aplicacao a escrever.
    ("platform", "billing_dunning_steps"),
    # KAM-117: os episodios de churn, pela razao da lista de espera. **A
    # aplicacao nao os alcanca**: o `kamba_app` nao tem privilegio nenhum na
    # tabela, e quem escreve e o `kamba_batch`, com `BYPASSRLS`. E uma receita
    # nao tinha onde guardar o canario: as colunas sao o tenant, um sinal de
    # dominio fechado e instantes, sem texto livre. **A politica mede-se noutro
    # sitio**: o `TestJob` do `db/tests/test_kpis_churn_schema.py` corre o *job*
    # sobre A e B e le pela auditoria com o contexto de B (zero episodios de A),
    # e o `TestPrivilegios` mede o `42501` da aplicacao nas vistas e na tabela.
    ("platform", "churn_signal_episode"),
    # KAM-053: o ledger, pela razao da `audit_log` **a dobrar**. Nao e so que o
    # `deny_mutation` com `ENABLE ALWAYS` recusa o `DELETE` com que estas
    # receitas limpam: e que **nenhum papel tem `INSERT`** nesta tabela, pelo
    # que nao ha receita para escrever — a unica porta de escrita e a
    # `append_payment_event`, que e `SECURITY DEFINER`, exige uma cobranca
    # existente e visivel, calcula a `sequencia` sob `FOR UPDATE` e encadeia o
    # `row_hash`. Uma semente que a chamasse nao semeava uma linha: corria o
    # ticket inteiro.
    #
    # O isolamento prova-se em `db/tests_pagamentos/`, que faz as perguntas do
    # X-03/X-04 sobre esta tabela sem precisar de apagar nada — e faz uma que
    # esta bateria nao sabe fazer: com o contexto de B sobre uma cobranca de A,
    # a porta `DEFINER` **recusa**, porque o `FORCE` prende tambem o dono.
    ("platform", "payment_events"),
    # KAM-044: o registo de transicoes, pela razao da `audit_log` — e so por
    # essa. Tem RLS `FORCE` e politica `tenant_iso`, e o `kamba_app` **insere**
    # nele (ao contrario da `payment_events`, onde ninguem tem `INSERT`): o que
    # esta bateria nao consegue e **limpa-lo**, porque o `deny_mutation` com
    # `ENABLE ALWAYS` recusa o `DELETE` a todos, incluindo ao dono e ao
    # superutilizador. Semea-lo aqui obrigava a desligar o *trigger* na limpeza,
    # que e o defeito que a nota da `audit_log` descreve: DDL confirmado numa
    # limpeza repara o esquema na base viva e esconde regressoes de tudo o que
    # corre a seguir.
    #
    # Medido antes de esta entrada existir: o `DELETE` do `apagar_tenant`
    # levantava `42501` e **envenenava a transaccao da bateria**, com 31 erros
    # em tabelas que nada tinham a ver — oito deles no `tearDown`.
    #
    # O isolamento prova-se em `db/tests_encomendas/test_isolamento.py`, que faz
    # as perguntas do X-03/X-04 sobre esta tabela sem precisar de apagar nada: o
    # registo de A nao se le do contexto de B (com a sonda positiva ao lado), o
    # `UPDATE` do `kamba_app` falha por **privilegio** e nao por politica, e o
    # `deny_mutation` recusa `UPDATE`, `DELETE` e `TRUNCATE` ao superutilizador —
    # incluindo um `DELETE` **e um `UPDATE`** que nao casam linha nenhuma. O
    # `UPDATE` sem linhas passava ate a revisao `0031` (KAM-176), e a assimetria
    # nesta nota era a ressalva tacita que esse ticket existiu para fechar.
    ("platform", "order_state_log"),
    # KAM-406: a preparacao da encomenda, os passos dela e o artigo em falta. So se prepara
    # uma encomenda que ja saiu de `criada`, e essa tem linhas no `order_state_log`, que nao
    # se apaga: uma receita semeava e nao limpava. O isolamento prova-se em
    # `db/tests/test_preparacao_schema.py::test_a_loja_do_lado_nao_le_nem_escreve`, nas tres:
    # A nao se le do contexto de B nem sem contexto, com a sonda positiva ao lado, e a
    # escrita em nome de B cai na politica.
    ("platform", "order_preparations"),
    ("platform", "order_preparation_log"),
    ("platform", "order_missing_items"),
    # KAM-399: o pedido de cancelar uma encomenda paga, pela mesma razao: uma paga tem linhas no
    # `order_state_log`. O isolamento prova-se em
    # `db/tests/test_cancelamento_schema.py::test_a_loja_do_lado_nao_le_nem_escreve`.
    ("platform", "order_cancel_requests"),
    # KAM-411: a correccao de uma encomenda, pela mesma razao. O isolamento prova-se em
    # `db/tests/test_gestao_schema.py::test_a_loja_do_lado_nao_le_nem_escreve`.
    ("platform", "order_corrections"),
    # KAM-408: a entrega e os passos dela, pela mesma razao: so sai uma encomenda preparada. O
    # isolamento prova-se em `db/tests/test_entrega_schema.py::test_a_loja_do_lado_nao_le_nem_escreve`.
    ("platform", "order_deliveries"),
    ("platform", "order_delivery_log"),
    # KAM-053: a cobranca, e aqui a razao **nao** e a do ledger — ela e mutavel,
    # o `kamba_app` tem `INSERT` e o `kamba_batch` apaga com `DELETE`. Uma
    # receita escrevia-se e limpava-se sem problema. O que a tira desta bateria
    # e o *trigger* `assert_beneficiary` — a guarda G-1 do `docs/tecnica/04`
    # secao 10.4, que a `0029` liga a esta tabela —, e e uma questao de **ordem
    # de avaliacao** e nao de privilegio:
    #
    #   um `BEFORE INSERT` corre **antes** de o `WITH CHECK` da politica ser
    #   avaliado, porque o *trigger* pode alterar o `NEW`.
    #
    # Medido contra o PostgreSQL 18.6: com o contexto de A e uma linha de B, o
    # `assert_beneficiary` nao encontra a conta de B (a RLS da
    # `payment_accounts` esconde-a) e recusa com `23514`
    # («nao existe ou nao e visivel no contexto desta transaccao»), antes de a
    # politica desta tabela dizer nada. O `_inserir_tem_de_falhar` da
    # `tests_isolamento/base.py` exige `42501` **e** a cadeia
    # «row-level security» de proposito — aceitar qualquer erro passava se
    # alguem tirasse o `INSERT` ao papel, pela razao errada —, e o
    # `_inserir_sem_privilegio` exige «permission denied», que o `kamba_app`
    # nao da porque **tem** `INSERT`.
    #
    # Nao ha terceira forma, e as duas que se tentaram estao medidas: nenhuma
    # linha passa o *trigger* e falha a politica, porque o *trigger* exige
    # `conta.tenant_id = NEW.tenant_id` e a conta so e visivel se for do
    # contexto — pelo que toda a linha que ele aceita e uma linha que a politica
    # tambem aceita.
    #
    # Declarar uma receita aqui nao era medir melhor: era deixar o X-04 a medir
    # a G-1 **com o nome do `WITH CHECK`**, e a afirmacao que a bateria faz
    # passava a ser sobre outra barreira. O isolamento desta tabela prova-se em
    # `db/tests_pagamentos/`, onde as duas barreiras se medem separadas — e o
    # proprio achado tem ensaio proprio la,
    # `test_o_with_check_da_cobranca_e_inalcancavel_e_isso_fica_medido`, que
    # tenta as **duas** formas de o alcancar (contexto A com linha de B, e um
    # terceiro contexto com linha de A) e mostra que o *trigger* ganha nas duas.
    # Esta linha e a consequencia desse achado nesta bateria, nao uma segunda
    # opiniao sobre ele.
    ("platform", "payment_charges"),
    # KAM-054: o registo das fases da confirmacao manual, e a razao e a soma
    # das duas que ja estao nesta lista.
    #
    # Como a `payment_events`: **nenhum papel de aplicacao tem `INSERT`**, pelo
    # que nao ha receita para escrever — as unicas portas sao as quatro funcoes
    # `manual_*`, todas `SECURITY DEFINER`, e cada uma delas exige uma cobranca
    # existente e visivel e escreve tambem no ledger. Uma semente que chamasse
    # qualquer uma nao semeava uma linha: corria o ticket inteiro.
    #
    # E como a `payment_charges`: o `charge_id` e `NOT NULL` com FK, logo uma
    # receita que inserisse directamente tinha de semear uma cobranca — e a
    # cobranca esta fora desta bateria por causa do *trigger*
    # `assert_beneficiary`, que recusa **antes** de a politica dizer nada.
    # Herdaria, portanto, a mesma ambiguidade: o X-04 media a G-1 com o nome do
    # `WITH CHECK`.
    #
    # O isolamento prova-se em
    # `db/tests_pagamentos/test_confirmacao_manual.py::TestIsolamentoDaConfirmacao`,
    # que faz as perguntas do X-03/X-04 sobre esta tabela sem precisar de apagar
    # nada — e faz tres que esta bateria nao sabe fazer: as fases de A nao se
    # leem do contexto de B (com a sonda positiva ao lado), as funcoes `DEFINER`
    # **recusam** com o contexto de B sobre uma cobranca de A (o `FORCE` prende
    # tambem o dono), e um confirmador que **esta** em `payment_confirmers` do
    # tenant B nao confirma uma cobranca de A, que e a RLS cruzada que o DoD
    # nomeia.
    ("platform", "manual_confirmations"),
    # KAM-433: aponta para uma confirmacao retida, pela mesma razao da de cima. O
    # isolamento prova-se em `db/tests_pagamentos/test_retidos.py::TestAsPortas`.
    ("platform", "retained_payment_reviews"),
    # KAM-054: a lista de quem pode confirmar, e a razao e **a unica desta
    # lista que e sobre o canario** e nao sobre uma barreira.
    #
    # Esta bateria identifica a linha de cada tenant por um valor que a receita
    # escolhe, e procura o valor de B em tudo o que A le. As seis colunas desta
    # tabela nao deixam escolher nenhum: `papel` e um dominio fechado de dois
    # valores, `pode_segunda_aprovacao` e `ativo` sao booleanos, o `criado_at` e
    # um instante, e os dois UUID sao **chaves estrangeiras** — o `tenant_id`
    # para `tenants` e o `contact_id` para `contacts`. A `conversations` pôde pôr
    # o canario na chave primaria porque o `id` dela e livre; aqui nao e.
    #
    # Libertar o `contact_id` obrigava a receita a inserir um contacto proprio
    # por tenant, e isso **mediu-se**: parte a bateria de identidade, que conta
    # os contactos de cada tenant e procura o canario **dela** neles. Sete
    # ensaios vermelhos em `TestContactosVistosPelaAplicacao`,
    # `TestEscritaCruzada` e `TestReutilizacaoDeLigacao`, nenhum deles sobre
    # esta tabela. Inventar uma coluna de texto para esta bateria a poder semear
    # era pior: acrescentava superficie a uma tabela cuja estreiteza e a
    # propria regra M-1.
    #
    # O isolamento prova-se em
    # `db/tests_pagamentos/test_confirmacao_manual.py::TestIsolamentoDaConfirmacao`,
    # com as perguntas do X-03/X-04 — os confirmadores de A nao se leem do
    # contexto de B, com a sonda positiva ao lado — e com uma que esta bateria
    # nao sabe fazer: um contacto que **esta** em `payment_confirmers` do tenant
    # B nao confirma uma cobranca de A, que e a RLS cruzada que o DoD nomeia.
    # O privilegio mede-se no `TestPrivilegiosDasQuatroTabelas`, que exige
    # `42501` no `INSERT` do `kamba_app`.
    ("platform", "payment_confirmers"),
    # KAM-059: a sombra da comissao e as aprovacoes de ops, e a razao e a da
    # `manual_confirmations`, as duas por cima da `payment_charges`. A sombra
    # tem `payment_event_id NOT NULL` com FK para o ledger, e o gatilho
    # `commission_accruals_so_autenticado` exige que o evento seja um pagamento
    # autenticado da mesma encomenda — uma receita tinha de semear uma cobranca
    # e paga-la pela porta, que e o ticket inteiro e esta fora desta bateria
    # pelo `assert_beneficiary`. As aprovacoes tem `charge_id NOT NULL` com FK
    # para a cobranca, pela mesma razao. O isolamento das duas mede-se em
    # `db/tests_pagamentos/test_subscricao_e_billing.py` (o `kamba_app` do
    # vizinho le zero, e o `kamba_pay` de outro tenant nao escreve), e as duas
    # tem `tenant_iso` com `FORCE`, que o X-05 confere acima.
    ("platform", "commission_accruals"),
    ("platform", "billing_ops_approvals"),
    # KAM-030. Pela razao da `audit_log` e da `tool_audit`: as receitas semeiam
    # **e apagam**, e o *trigger* `ENABLE ALWAYS` da revisao `0023` recusa o
    # `DELETE`. O isolamento prova-se em `db/tests_agr/test_llm_call_log.py`,
    # que faz as perguntas do X-04 — ler e escrever no nome de outro tenant, e
    # sem contexto nenhum — sem precisar de apagar nada.
    ("dat", "llm_call_log"),
    # KAM-412: so numeros e datas, sem coluna onde um canario caiba. O isolamento prova-se em
    # `db/tests/test_indicadores_schema.py`: a loja ao lado le zero linhas, e a aplicacao nao escreve.
    ("dat", "agg_tenant_dia"),
    # **A particao `llm_call_log_default` nao entra aqui**, e isso mediu-se: o
    # `tabelas_isoladas` do `catalogo.py` exclui particoes
    # (`NOT c.relispartition`) desde o KAM-005, porque elas tem verificacao
    # propria em `verificar_particoes` — RLS propria **e** nenhum privilegio
    # concedido a papel nenhum. Declara-la nesta lista nomeava uma tabela que a
    # suite nao considera isolada, e a asercao `SEM_RECEITA_COM_RAZAO <= todas`
    # falhava. Uma excepcao morta e pior do que nenhuma.
    #
    # KAM-124: o ledger de custo por modulo, pela razao do `order_state_log` — e
    # so por essa. Tem RLS `FORCE` e politica `tenant_iso`, mas os gatilhos
    # `module_cost_ledger_imutavel` e `module_cost_ledger_sem_truncate`, os dois
    # `ENABLE ALWAYS`, recusam `UPDATE`, `DELETE` e `TRUNCATE` a todos,
    # superutilizador incluido: uma receita semeava e nao limpava, e o `DELETE`
    # do `apagar_tenant` envenenava a transaccao da bateria. E nenhum papel
    # sujeito a RLS lhe escreve (so o `kamba_batch`, pela funcao). O isolamento
    # prova-se em `db/tests/test_modulos_custo_schema.py` sem apagar nada: o
    # ledger e a `v_module_cost_month` de A nao se leem do contexto de B nem sem
    # contexto, com a sonda positiva ao lado
    # (`test_o_ledger_de_a_e_invisivel_a_b`), e o `kamba_app` nao insere nem
    # executa a funcao de escrita (`test_a_aplicacao_nao_escreve`).
    ("platform", "module_cost_ledger"),
    # KAM-127: as exclusoes do experimento dos modulos, pela razao da
    # `audit_log` — e so por essa. Tem RLS `FORCE` e politica `tenant_iso`,
    # mas os gatilhos `module_experiment_exclusions_imutavel` e
    # `..._sem_truncate`, `ENABLE ALWAYS`, recusam o `DELETE` com que estas
    # receitas limpam, a todos, incluindo ao administrador: a exclusao de um
    # tenant da coorte e so de acrescentar. Semea-la aqui obrigava a desligar
    # o gatilho na limpeza, que e o defeito que a nota da `audit_log` descreve.
    #
    # So o `kamba_batch` (`BYPASSRLS`) tem privilegio nela. O isolamento
    # prova-se em `db/tests/test_experimento_modulos_schema.py`
    # (`test_a_exclusao_fica_no_seu_tenant`): o `kamba_app` leva `42501` a ler e
    # a escrever, e com o privilegio dado so dentro da transaccao do ensaio,
    # sem contexto e com o de B nao ve a exclusao de A, e o `WITH CHECK` recusa
    # escrever no tenant de outro. A `module_decisions` nao entra: e global,
    # sem `tenant_id`.
    ("platform", "module_experiment_exclusions"),
}

#: `tenants` primeiro: as outras referenciam-na. Depois, pela ordem das FK. As
#: de eventos nao tem FK para nada (o `agregado_id` e uma referencia logica, por
#: desenho: o agregado vive no Medusa ou noutro schema) e ficam no fim.
ORDEM = (
    ("platform", "tenants"),
    ("platform", "tenant_channels"),
    ("platform", "entitlements"),
    ("platform", "contacts"),
    ("platform", "contact_deks"),
    ("platform", "contact_endpoints"),
    # KAM-394: depende de `contacts` e de `contact_deks`.
    ("platform", "contact_details"),
    # KAM-208: depende de `contacts`.
    ("platform", "contact_xtenant_pseudonym"),
    # KAM-014: depende de `contacts` e de `tenant_channels`, e vem depois das
    # duas. Na ordem inversa, apaga-se antes delas.
    ("platform", "conversations"),
    # KAM-015: a mensagem de saida depende de `conversations`, de `contacts` e
    # de `tenant_channels`, e vem depois das tres. Na ordem inversa, apaga-se
    # antes delas. O template so depende de `tenants`.
    ("platform", "outbound_messages"),
    ("platform", "message_templates"),
    # KAM-019: a passagem depende de `conversations` e vem depois dela. Na ordem
    # inversa, apaga-se antes. A conta de atendimento so depende de `tenants`.
    ("platform", "handoffs"),
    ("platform", "handoff_accounts"),
    ("platform", "events_outbox"),
    ("platform", "evt_agregado_seq"),
    ("platform", "events_log"),
    ("platform", "events_consumed"),
    ("platform", "events_dlq"),
    ("platform", "evt_acoes"),
    # KAM-020: **a ultima das que tem FK**, e tem tres (`tenants`, `contacts` e
    # `conversations`). Vem depois da conversa e do contacto, que e o que as
    # duas FK compostas exigem; e vem antes das duas do KAM-009, que nao
    # dependem de nada senao do tenant.
    ("platform", "media_assets"),
    # KAM-021: tem duas FK (`tenants` e a composta para `tenant_channels`), e o
    # canal e semeado pelo proprio `ComDoisTenants` antes de qualquer receita —
    # logo basta vir depois do tenant. Fica aqui, a seguir a midia, porque a
    # ordem inversa e a de apagar e esta tabela nao e apontada por nenhuma.
    ("platform", "channel_quality_log"),
    # KAM-022: tem duas FK (`tenants` e a composta para `contacts`), pelo que
    # vem depois do contacto. Fica aqui, a seguir a transicao de qualidade,
    # porque a ordem inversa e a de apagar e esta tabela nao e apontada por
    # nenhuma.
    ("platform", "consent_event"),
    # KAM-016: tem duas FK (`tenants` e a composta para `tenant_channels`), pelo
    # que vem depois do canal — que o proprio `ComDoisTenants` semeia antes de
    # qualquer receita. Fica aqui, a seguir a prova de consentimento, porque a
    # ordem inversa e a de apagar e esta tabela nao e apontada por nenhuma.
    # KAM-017: tem duas FK (`tenants` e a composta para `tenant_channels`), e a
    # receita cria o **seu** canal — pelo que ela vem **antes** da
    # `channel_onboarding` na ordem de apagar nao por causa das FK (nenhuma
    # aponta para a outra) mas para manter a lista legivel pela ordem em que os
    # tickets entraram.
    ("platform", "channel_coexistence"),
    ("platform", "channel_onboarding"),
    # KAM-115: as duas so tem FK para `tenants` — nenhuma aponta para a outra,
    # e e por isso que a ordem entre elas e arbitraria e se escolhe a da
    # revisao. Ficam aqui, a seguir ao onboarding, porque a ordem inversa e a de
    # apagar e nenhuma delas e apontada por ninguem.
    ("platform", "owner_contacts"),
    ("platform", "owner_notices"),
    # KAM-118: a ficha do dono tem FK para `tenants` e a composta para
    # `contacts`, pelo que vem depois do contacto. Fica aqui, a seguir as do
    # aviso ao dono, porque a ordem inversa e a de apagar e ninguem a aponta.
    ("platform", "owner_actions"),
    # KAM-123: o pedido de orcamento aponta o contacto e a conversa, pelo que
    # vem depois dos dois; ninguem o aponta.
    ("platform", "quote_requests"),
    # KAM-224: a resposta do AGR aponta o contacto e a conversa, pelo que vem
    # depois dos dois; ninguem a aponta.
    ("platform", "agent_replies"),
    # KAM-438: o lembrete aponta o contacto; ninguem o aponta.
    ("platform", "reminders"),
    # KAM-475: o aviso aponta o contacto e a conversa; ninguem o aponta.
    ("platform", "held_notices"),
    # KAM-393: o carrinho aponta o contacto; ninguem o aponta.
    ("platform", "saved_carts"),
    ("dat", "procura_dia"),
    # KAM-433: o pedido aponta o contacto; ninguem o aponta.
    ("platform", "payment_confirmer_requests"),
    # KAM-402: a mudanca de conta aponta o contacto; ninguem a aponta.
    ("platform", "payment_account_changes"),
    # KAM-495: a suspensao aponta o contacto; ninguem a aponta.
    ("platform", "payment_confirmation_suspensions"),
    # KAM-533: a prova e a anomalia da bateria so apontam a loja.
    ("platform", "payment_ledger_proofs"),
    ("platform", "payment_anomalies"),
    # KAM-223: a mensagem aponta o contacto e a conversa, e a troca o
    # contacto, pelo que vem depois deles; ninguem as aponta.
    ("platform", "agent_messages"),
    ("platform", "owner_phone_changes"),
    # KAM-556: o pedido so aponta a loja.
    ("platform", "owner_recovery"),
    # KAM-677: a visita so aponta a loja.
    ("platform", "store_visit"),
    # KAM-121: o perfil e o calendario so apontam o tenant; o item aponta o
    # calendario, pelo que vem depois dele.
    ("platform", "brand_profile"),
    ("platform", "content_calendar"),
    ("platform", "content_items"),
    # KAM-236: sem FK nenhuma, e ninguem a aponta.
    ("platform", "painel_revogacao"),
    # KAM-240: sem FK nenhuma, e ninguem a aponta.
    ("platform", "painel_idempotencia"),
    # KAM-248: so tem FK para `tenants`, e ninguem a aponta.
    ("platform", "offboarding_prova"),
    # KAM-425: so tem FK para `tenants`, e ninguem a aponta.
    ("platform", "tenant_settings"),
    # KAM-396: aponta `tenants`. A encomenda aponta-lhe, e a semente dela nao leva zona.
    ("platform", "delivery_zones"),
    # KAM-395: a morada aponta a zona, o contacto e a chave dele; ninguem a aponta.
    ("platform", "delivery_addresses"),
    # KAM-397: idem, com o ponto de levantamento.
    ("platform", "pickup_points"),
    # KAM-391: aponta o de levantamento, e a semente dele nao o leva.
    ("platform", "stock_points"),
    # KAM-009: as duas so tem FK para `tenants`, e por isso ficam no fim.
    ("platform", "tenant_usage"),
    ("platform", "usage_ledger"),
    # KAM-029: **nao tem FK nenhuma**, nem para `tenants`. E deliberado e e a
    # mesma escolha da `tool_audit`: uma FK daqui para `tenants` punha o
    # `DELETE` de um tenant a depender de reservas de idempotencia, e o que liga
    # esta linha ao tenant e a RLS, que nao precisa de FK para valer. Fica no
    # fim porque ninguem a aponta.
    ("platform", "tool_idempotency"),
    # KAM-047: as quatro do `servicos`, e aqui a ordem **nao** e arbitraria. As
    # FK ficam todas dentro do esquema: a `availability_rules` aponta para a
    # `resources`, e a `bookings` aponta para a `resources` **e** para a
    # `services`. Pela ordem de inserir, as duas apontadas vem primeiro; a
    # ordem inversa — que e a de apagar — tira a `bookings` e a
    # `availability_rules` antes das duas que elas referenciam, que e
    # exactamente o que as FK sem `CASCADE` exigem.
    ("servicos", "services"),
    ("servicos", "resources"),
    ("servicos", "availability_rules"),
    ("servicos", "bookings"),
    # KAM-114: tem FK para `tenants` e mais nenhuma, e ninguem a aponta. Fica no
    # fim, como as do KAM-009.
    ("platform", "draft_decisions"),
    # KAM-052: depois de `tenants`, que e a sua unica FK.
    ("platform", "payment_accounts"),
    # KAM-043: a oferta depois de `tenants`, que e a sua unica FK. A cotacao
    # **depois de `contacts`**, que ela referencia por FK composta — e por isso
    # fica aqui e nao ao lado da oferta: na ordem inversa, apaga-se antes do
    # contacto que a subconsulta da receita foi buscar.
    ("platform", "offer_terms"),
    ("platform", "price_quotes"),
    # KAM-044: a encomenda **depois de `contacts`**, que ela referencia por FK
    # composta — e por isso fica aqui e nao antes: na ordem inversa, apaga-se
    # antes do contacto que a subconsulta da receita foi buscar.
    #
    # E as outras duas **depois da encomenda**, porque a **referenciam** (com
    # `order_id` nulo nesta bateria, mas a FK existe) e a ordem inversa e a de
    # apagar. O `order_state_log` nao entra: esta em `SEM_RECEITA_COM_RAZAO`.
    ("platform", "orders_mirror"),
    ("platform", "order_intents"),
    ("platform", "order_reconciliation_issues"),
    # KAM-045: **depois da `orders_mirror`**, que ela referencia por FK composta.
    # A ordem inversa e a de apagar, pelo que a reserva sai antes da encomenda
    # que a subconsulta da receita foi buscar — que e o que a FK sem `CASCADE`
    # exige. Ninguem a aponta, pelo que fica no fim.
    ("platform", "stock_reservations"),
    # KAM-054: a `refund_cases` **depois da `orders_mirror`**, que ela
    # referencia por FK composta desde a `0035` (KAM-055) — antes disso o
    # `order_id` era um UUID solto e a posicao era indiferente. A
    # `fraud_signals` so depende de `tenants`. Ninguem aponta para nenhuma das
    # duas, pelo que ficam no fim, como as do KAM-009. **A ordem entre estas e a
    # `stock_reservations` e indiferente** — nenhuma aponta para outra —, e a
    # escolhida e a dos numeros dos tickets.
    ("platform", "refund_cases"),
    # KAM-404: a decisao aponta o caso, e a entrada aponta a encomenda quando se associa.
    ("platform", "refund_decisions"),
    ("platform", "bank_entries"),
    ("platform", "fraud_signals"),
    # KAM-091: **sem FK nenhuma** — nem para `tenants`, porque e o passo 1 da
    # saga que escreve essa linha, nem para `onboarding_case`, que nasceu
    # depois dela (`0043`, KAM-087) e a quem a FK ficou por acrescentar.
    # Ninguem a aponta, pelo que a posicao e indiferente e a escolhida e a dos
    # numeros dos tickets, como entre as duas acima.
    ("platform", "provisioning_step"),
    # KAM-087: sem FK para `tenants` (o `tenant_id` e pre-alocado) e sem
    # ninguem que a aponte nesta bateria — a `kyc_check`, que a aponta, nao
    # tem receita. A posicao e a dos numeros dos tickets.
    ("platform", "onboarding_case"),
    # KAM-069: **sem FK nenhuma**, nem para `tenants` — um destino registra-se
    # antes de o tenant activar, e e o *gate* de go-live do criterio 8 que corre
    # na transicao. Ninguem a aponta, pelo que a posicao e indiferente e a
    # escolhida e a dos numeros dos tickets, como entre as de cima.
    ("platform", "tenant_destinations"),
    # KAM-070: o pedido do titular **depois de `contacts`**, que ele referencia
    # por FK composta — e por isso fica aqui e nao antes: na ordem inversa,
    # apaga-se antes do contacto que a subconsulta da receita foi buscar. A FK
    # para `tenants` tambem o punha depois da primeira entrada desta tupla.
    #
    # **Quem o aponta nao entra aqui**: a `erasure_ledger` referencia-o por FK
    # composta `(tenant_id, dsar_id)` e esta em `SEM_RECEITA_COM_RAZAO`, pelo
    # que esta bateria nunca lhe escreve linha nenhuma — e um pedido sem linhas
    # de ledger apaga-se sem a FK dizer nada.
    ("platform", "dsar_requests"),
    # KAM-061: as duas do `idx` so tem FK para `tenants`, e ninguem as aponta.
    # A posicao e indiferente e a escolhida e a dos numeros dos tickets.
    ("idx", "search_doc"),
    ("idx", "termo_canonico"),
    # KAM-049: a ingestao so tem FK para `tenants`, e ninguem a aponta. A
    # posicao e indiferente e a escolhida e a dos numeros dos tickets.
    ("platform", "catalog_ingestions"),
    # KAM-390: a importacao so tem FK para `tenants`, e ninguem a aponta.
    ("platform", "catalog_imports"),
    # KAM-120: o trabalho de imagem so tem FK para `tenants`, e ninguem o
    # aponta. A posicao e indiferente pela razao da ingestao.
    ("platform", "image_jobs"),
    # KAM-059: a subscricao antes do ciclo, que a aponta pela FK composta. Na
    # ordem inversa, o ciclo apaga-se primeiro.
    ("platform", "subscriptions"),
    ("platform", "billing_cycles"),
    # KAM-534: as parcelas de um mes depois dele e do acordo que apontam.
    ("platform", "subscription_items"),
    ("platform", "billing_cycle_items"),
    ("platform", "billing_payment_claims"),
)

#: As identidades com que as receitas semeiam.
SEMEADORES = tuple(sorted({receita.semeador for receita in RECEITAS.values()}))

#: As identidades com que as tabelas se leem em producao.
PAPEIS = tuple(sorted({receita.papel for receita in RECEITAS.values()}))


def canario(rotulo: str) -> str:
    """Cadeia unica, em minusculas e snake_case (cabe em `entitlements.modulo`)."""
    return f"canario_{rotulo}_{uuid.uuid4().hex}"


@dataclasses.dataclass(frozen=True)
class Tenant:
    id: str
    #: (schema, tabela) -> canario dessa tabela.
    canarios: dict[tuple[str, str], str]

    def guardado(self, chave: tuple[str, str]) -> object:
        """O canario da tabela, na forma em que esta na coluna."""
        return RECEITAS[chave].guardado(self.canarios[chave])


def registar_versao_de_chave(cursor) -> None:
    """A versao de chave que as sementes de identidade referem. Como administrador."""
    cursor.execute(
        "INSERT INTO platform.hmac_key_versions (kid, estado) VALUES (%s, 'retirada') "
        "ON CONFLICT (kid) DO NOTHING",
        (KID_DE_SEMENTE,),
    )


def retirar_versao_de_chave(cursor) -> None:
    cursor.execute(
        "DELETE FROM platform.hmac_key_versions WHERE kid = %s", (KID_DE_SEMENTE,)
    )


def semear_tenant(cursores: dict, rotulo: str) -> Tenant:
    """Um tenant com uma linha — e um canario proprio — em cada tabela isolada.

    `cursores` da um cursor por semeador (`SEMEADORES`), todos de papeis que
    contornam a RLS: as receitas nao definem contexto.
    """
    identificador = str(uuid.uuid4())
    canarios: dict[tuple[str, str], str] = {}
    for chave in ORDEM:
        receita = RECEITAS[chave]
        canarios[chave] = canario(rotulo)
        receita.inserir(cursores[receita.semeador], identificador, canarios[chave])
    return Tenant(identificador, canarios)


def apagar_tenant(cursores: dict, tenant_id: str) -> None:
    """Pela ordem inversa das FK, cada tabela com quem a semeou."""
    for schema, tabela in reversed(ORDEM):
        coluna = "id" if tabela == "tenants" else "tenant_id"
        cursores[RECEITAS[(schema, tabela)].semeador].execute(
            f"DELETE FROM {schema}.{tabela} WHERE {coluna} = %s", (tenant_id,)
        )
