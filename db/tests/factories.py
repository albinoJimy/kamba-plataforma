"""Fabricas de tenants e canais para testes. Sem dados reais.

O ticket KAM-003 pede-as em `tests/factories`; vivem em `db/tests/` porque a
convencao deste repositorio (KAM-001) e testes por pacote, e nao existe um
`tests/` na raiz. O desvio esta registado no bloco do KAM-003.

Todos os valores sao gerados e obviamente sinteticos: nenhum NIF, nome, WABA ou
`phone_number_id` aqui corresponde a uma entidade real, e nada disto e um
telefone. O `token_ref` e uma referencia opaca, como o KAM-010 o define — nunca
um token.

**Cada fabrica define o contexto de tenant antes de inserir** (KAM-004). Com a
RLS `FORCE`, um `INSERT` so passa o `WITH CHECK` se `app.tenant_id` for o tenant
da linha; para `tenants`, isso significa pre-alocar o `id`, definir o contexto e
so depois inserir — que e a sequencia que o onboarding real segue (dicionario
§3.2, «pre-alocacao do tenant»). Depois de uma fabrica correr, o contexto da
transaccao e o do tenant dessa linha.
"""

from __future__ import annotations

import hashlib
import uuid

from tests.pagamento_confirmado import SQL as SEMENTE_DO_PAGAMENTO


def _sufixo() -> str:
    return uuid.uuid4().hex[:12]


def contexto(cursor, tenant_id: str | None) -> None:
    """Define `app.tenant_id` para o resto da transaccao (equivale a `SET LOCAL`).

    `None` limpa-o: a cadeia vazia e o que a variavel vale depois de um
    `SET LOCAL` expirar, e a politica trata-a como ausencia de contexto.
    """
    cursor.execute(
        "SELECT set_config('app.tenant_id', %s, true)", (tenant_id or "",)
    )
    cursor.fetchone()


def _inserir(cursor, tabela: str, valores: dict, devolver: str | None = None):
    colunas = ", ".join(valores)
    marcadores = ", ".join(["%s"] * len(valores))
    sql = f"INSERT INTO platform.{tabela} ({colunas}) VALUES ({marcadores})"
    if devolver:
        sql += f" RETURNING {devolver}"
    cursor.execute(sql, tuple(valores.values()))
    return str(cursor.fetchone()[0]) if devolver else None


def tenant(cursor, **campos) -> str:
    """Insere um tenant e devolve o `id`. Deixa o contexto nesse tenant."""
    valores = {
        "id": str(uuid.uuid4()),
        "tipo": "pme",
        "nome": f"Loja de teste {_sufixo()}",
    }
    valores.update(campos)
    contexto(cursor, valores["id"])
    return _inserir(cursor, "tenants", valores, devolver="id")


def canal(cursor, tenant_id: str, **campos) -> str:
    """Insere um canal para o tenant e devolve o `id`. Deixa o contexto no tenant."""
    sufixo = _sufixo()
    valores = {
        "tenant_id": tenant_id,
        "waba_id": f"waba-teste-{sufixo}",
        "phone_number_id": f"pnid-teste-{sufixo}",
        "channel_mode": "coexistencia",
        "vertical": "vendedor",
        "token_ref": f"ref-opaca-de-teste/{sufixo}",
    }
    valores.update(campos)
    contexto(cursor, tenant_id)
    return _inserir(cursor, "tenant_channels", valores, devolver="id")


def entitlement(
    cursor, tenant_id: str, modulo: str = "catalogo", limites: dict | None = None,
    **campos,
) -> None:
    """Um entitlement. `limites` e um `dict`, e vai com `::jsonb` explicito.

    O `limites` tem tratamento proprio e nao entra pelo `**campos` porque uma
    cadeia enviada como parametro chega ao PostgreSQL com o tipo `text`, e
    `text` nao se converte sozinho em `jsonb` num `INSERT`. Serializa-se aqui
    e diz-se o tipo — em vez de obrigar cada teste a importar o adaptador de
    JSON do `psycopg`, que e uma dependencia a mais num ficheiro de testes
    que ate aqui so precisava de SQLSTATE.
    """
    import json

    contexto(cursor, tenant_id)
    valores = {"tenant_id": tenant_id, "modulo": modulo}
    valores.update(campos)
    nomes = list(valores)
    marcadores = ["%s"] * len(nomes)
    argumentos = list(valores.values())
    if limites is not None:
        nomes.append("limites")
        marcadores.append("%s::jsonb")
        argumentos.append(json.dumps(limites))
    cursor.execute(
        f"INSERT INTO platform.entitlements ({', '.join(nomes)}) "
        f"VALUES ({', '.join(marcadores)})",
        tuple(argumentos),
    )


# --------------------------------------------------------------------- KAM-008
# Identidade de contacto. Nada disto e um BSUID nem um telefone: os `bytea` sao
# octetos aleatorios com o comprimento certo, e a «cifra» e ruido. Quem prova a
# cifra verdadeira e a suite `tests_identidade`, que usa o modulo real.
#
# Estas fabricas **nao definem contexto**: as tabelas de identidade nao sao
# escritas por `kamba_app`, e quem as usa escolhe o papel (o administrador da
# instancia nos testes de restricoes; `kamba_identity`, com contexto, nos de
# isolamento).

#: Versao de chave que as fabricas registam. `retirada`: nao ocupa o lugar da
#: `actual` nem da `anterior`, de que so pode haver uma.
KID_DE_TESTE = "kid-de-teste"


def versao_de_chave(cursor, kid: str = KID_DE_TESTE, estado: str = "retirada") -> str:
    cursor.execute(
        "INSERT INTO platform.hmac_key_versions (kid, estado) VALUES (%s, %s) "
        "ON CONFLICT (kid) DO NOTHING",
        (kid, estado),
    )
    return kid


def contacto(cursor, tenant_id: str, **campos) -> str:
    """Insere um contacto e devolve o `contact_id`."""
    valores = {"tenant_id": tenant_id}
    valores.update(campos)
    return _inserir(cursor, "contacts", valores, devolver="contact_id")


def pagamento_confirmado(cursor, tenant_id: str, encomenda: str, metodo: str = "hmac") -> None:
    """A prova do PAY de que esta encomenda foi paga, sem a qual ela nao passa a `paga` (KAM-044). Ver o `pagamento_confirmado.py`."""
    texto = SEMENTE_DO_PAGAMENTO.replace("__TENANT__", str(uuid.UUID(tenant_id))).replace("__ENCOMENDA__", str(uuid.UUID(encomenda)))
    cursor.execute(texto.replace("__METODO__", metodo))


def recibo_do_pagamento(cursor, tenant_id: str, encomenda: str, causa: str = "payment.confirmed", consumer: str = "com") -> str:
    """A prova e o recibo do evento, que e o que uma passagem a `paga` exige. Devolve o `event_id`."""
    pagamento_confirmado(cursor, tenant_id, encomenda, "manual" if causa == "payment.manual_confirmed" else "hmac")
    evento = str(uuid.uuid4())
    cursor.execute(
        "INSERT INTO platform.events_consumed (consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq) "
        "VALUES (%s, %s, %s, 'order', %s, 1)",
        (consumer, evento, tenant_id, encomenda),
    )
    return evento


def apagar_cobrancas(cursor, tenant_id: str) -> None:
    """Para a limpeza: as cobrancas e as contas da loja, menos as que o registo do PAY prende, que nao se apaga."""
    cursor.execute(
        "DELETE FROM platform.payment_charges c WHERE c.tenant_id = %s "
        "   AND NOT EXISTS (SELECT 1 FROM platform.payment_events e WHERE e.charge_id = c.id)", (tenant_id,)
    )
    cursor.execute(
        "DELETE FROM platform.payment_accounts a WHERE a.tenant_id = %s "
        "   AND NOT EXISTS (SELECT 1 FROM platform.payment_charges c WHERE c.account_id = a.id)", (tenant_id,)
    )


def fundir_contacto(cursor, tenant_id: str, sai: str, fica: str) -> None:
    """A lapide de uma fusao (KAM-008): `sai` aponta para `fica`. O resto da fusao nao se faz aqui."""
    cursor.execute(
        "UPDATE platform.contacts SET merged_into = %s, merged_at = now(), phone_hmac = NULL, hmac_kid = NULL "
        " WHERE tenant_id = %s AND contact_id = %s",
        (fica, tenant_id, sai),
    )


def desfazer_fusoes(cursor, tenant_id: str) -> None:
    """Para a limpeza: a `contacts_merged_fk` prende o contacto que ficou."""
    cursor.execute(
        "UPDATE platform.contacts SET merged_into = NULL, merged_at = NULL WHERE tenant_id = %s", (tenant_id,)
    )


def dek(cursor, tenant_id: str, contact_id: str, **campos) -> str:
    """Insere uma DEK embrulhada (ruido) e devolve o `dek_id`."""
    valores = {
        "tenant_id": tenant_id,
        "contact_id": contact_id,
        "wrapped_dek": uuid.uuid4().bytes * 3,
        "kek_id": "kek-de-teste",
    }
    valores.update(campos)
    return _inserir(cursor, "contact_deks", valores, devolver="dek_id")


def endpoint_bsuid(cursor, tenant_id: str, contact_id: str, dek_id: str, **campos) -> str:
    """Insere um endpoint de BSUID e devolve o `id`. Regista a versao de chave."""
    valores = {
        "tenant_id": tenant_id,
        "contact_id": contact_id,
        "dek_id": dek_id,
        "tipo": "bsuid",
        "bsuid_hmac": uuid.uuid4().bytes * 2,
        "hmac_kid": KID_DE_TESTE,
        "bsuid_enc": uuid.uuid4().bytes * 4,
    }
    valores.update(campos)
    if valores.get("hmac_kid") == KID_DE_TESTE:
        versao_de_chave(cursor)
    return _inserir(cursor, "contact_endpoints", valores, devolver="id")


def endpoint_telefone(cursor, tenant_id: str, contact_id: str, dek_id: str, **campos) -> str:
    """Insere um endpoint de telefone (cifra de ruido) e devolve o `id`."""
    valores = {
        "tenant_id": tenant_id,
        "contact_id": contact_id,
        "dek_id": dek_id,
        "tipo": "telefone",
        "phone_enc": uuid.uuid4().bytes * 4,
        "finalidade": "entrega",
        "expira_at": "2099-01-01T00:00:00+00:00",
    }
    valores.update(campos)
    return _inserir(cursor, "contact_endpoints", valores, devolver="id")


#: As versoes de ensaio dos quatro documentos do KAM-090. **Publicadas so se
#: nao houver versao vigente desse tipo**, e com uma `vigente_desde` no ano 2000:
#: qualquer versao que um ensaio publique a seguir fica mais recente e passa a
#: ser a vigente — que e o que os ensaios de versao nova precisam.
VERSAO_DE_ENSAIO = "0.0.1"
VIGENCIA_DE_ENSAIO = "2000-01-01T00:00:00+00:00"


def aceitar_contratos_vigentes(cursor, tenant_id: str) -> None:
    """Grava o aceite das versoes vigentes dos quatro documentos (KAM-090).

    Desde a revisao `0040`, `tenants.estado = 'ativo'` falha por restricao de
    BD sem esse aceite — «tenant sem DPA aceite nao activa». Um ensaio de outro
    ticket que precise de um tenant `ativo` chama isto antes do `UPDATE`.

    Corre como **administrador**: publica (o que so o `kamba_batch` faz) e
    aceita (o que so o `kamba_app` faz) na mesma transaccao. Passa pelo
    *trigger* do aceite como qualquer outro `INSERT` — a hora, a evidencia e a
    exigencia da versao vigente sao as da base, e nao deste auxiliar. O
    `onboarding_id` e o proprio `tenant_id`: um caso por tenant.

    As duas metades estao separadas (`publicar_versoes_de_ensaio` e
    `aceitar_vigentes`) para quem crie o tenant pela ligacao da **aplicacao**:
    ela aceita mas nao publica, pelo que as versoes se publicam antes por uma
    ligacao de administrador que confirme.
    """
    publicar_versoes_de_ensaio(cursor)
    aceitar_vigentes(cursor, tenant_id)


def publicar_versoes_de_ensaio(cursor) -> None:
    """Publica a versao de ensaio de cada tipo que nao tenha versao vigente."""
    for tipo in ("dpa", "privacidade", "subprocessadores", "tos"):
        conteudo = f"Documento de ensaio ({tipo}). [A CONFIRMAR POR PARECER]\n"
        cursor.execute(
            """
            INSERT INTO platform.contract_document
                   (tipo, versao, sha256, conteudo, vigente_desde, publicado_em)
            SELECT %s, %s, sha256(convert_to(%s, 'UTF8')), %s, %s, %s
             WHERE NOT EXISTS (
                     SELECT 1 FROM platform.contract_document
                      WHERE tipo = %s AND vigente_desde <= now())
            ON CONFLICT DO NOTHING
            """,
            (
                tipo, VERSAO_DE_ENSAIO, conteudo, conteudo,
                VIGENCIA_DE_ENSAIO, VIGENCIA_DE_ENSAIO, tipo,
            ),
        )


def aceitar_vigentes(cursor, tenant_id: str) -> None:
    """Grava o aceite das versoes vigentes, pelo papel do `cursor`."""
    cursor.execute(
        """
        INSERT INTO platform.contract_acceptance
               (onboarding_id, tenant_id, document_id, versao, doc_sha256,
                signatario_ref, otp_challenge_id, evidence_hash)
        SELECT %s, %s, v.document_id, v.versao, v.sha256, %s, %s, ''::bytea
          FROM (SELECT DISTINCT ON (tipo) document_id, versao, sha256
                  FROM platform.contract_document
                 WHERE vigente_desde <= now()
                 ORDER BY tipo, vigente_desde DESC) AS v
        ON CONFLICT ON CONSTRAINT contract_acceptance_aceite_uq DO NOTHING
        """,
        (tenant_id, tenant_id, str(uuid.uuid4()), str(uuid.uuid4())),
    )


#: O tecto do nivel 0 da configuracao do KAM-096 (50 000 Kz), em unidade menor.
TECTO_DO_NIVEL_ZERO = 5_000_000

#: A versao da configuracao que as sementes declaram. Tem a forma do
#: `trust_level_versao_config_ck`; o valor e de ensaio.
VERSAO_DA_CONFIGURACAO_DE_ENSAIO = "2026-11-16.1"


def _sha(texto: str) -> bytes:
    return hashlib.sha256(texto.encode("utf-8")).digest()


def confianca(cursor, tenant_id: str, nivel: int = 0, tecto: int = TECTO_DO_NIVEL_ZERO) -> None:
    """O K1 completo e o nivel de confianca de um tenant (KAM-096).

    Sem nivel, a `payment_charges_dentro_do_tecto` recusa qualquer cobranca de
    encomenda do tenant; e o `trust_level_guardar` so deixa nascer o nivel com
    o K1 completo. Esta semente e o caminho de escrita que as duas restricoes
    exigem: o caso de onboarding do tenant, uma verificacao `k1_ok` e a linha
    de nivel, pelo papel do `cursor` (o administrador, nas suites). Repetida
    sobre o mesmo tenant nao faz nada.

    **Abaixo da revisao da confianca tambem nao faz nada**: os ensaios de
    `downgrade` de outras revisoes (a `0051`, a `0055`) semeiam tenants com a base
    descida, onde nao ha tabela nem *trigger* que a exija.
    """
    cursor.execute("SELECT to_regclass('platform.trust_level') IS NULL")
    if cursor.fetchone()[0]:
        return
    cursor.execute("SELECT 1 FROM platform.trust_level WHERE tenant_id = %s", (tenant_id,))
    if cursor.fetchone() is not None:
        return
    cursor.execute("SELECT id::text FROM platform.onboarding_case WHERE tenant_id = %s", (tenant_id,))
    linha = cursor.fetchone()
    if linha is None:
        cursor.execute(
            "INSERT INTO platform.onboarding_case "
            "(tenant_id, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, "
            " phone_enc, phone_hmac, fase) "
            "VALUES (%s, 'convite', 'negocio de ensaio', 'moda', %s, %s, %s, %s, "
            " 'activo') RETURNING id::text",
            (tenant_id, b"\x01", _sha(str(uuid.uuid4())), b"\x02", _sha(str(uuid.uuid4()))),
        )
        linha = cursor.fetchone()
    cursor.execute(
        "INSERT INTO platform.kyc_check "
        "(onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, resultado, versao_regras) "
        "VALUES (%s, %s, 'bi', %s, %s, 'k1_ok', '1.0.0')",
        (linha[0], tenant_id, f"t/{tenant_id}/kyc_documento/2026/11/{uuid.uuid4()}",
         _sha(str(uuid.uuid4()))),
    )
    cursor.execute(
        "INSERT INTO platform.trust_level "
        "(tenant_id, nivel, tecto_pedido_minor, motivo, actor, versao_config) "
        "VALUES (%s, %s, %s, 'k1_completo', 'sistema:ensaio', %s)",
        (tenant_id, nivel, tecto, VERSAO_DA_CONFIGURACAO_DE_ENSAIO),
    )
