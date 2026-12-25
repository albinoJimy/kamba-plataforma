"""Base da suite das encomendas: tenants, contactos e encomendas semeadas.

O que esta suite prova e a **revisao `0030`** (KAM-044) — o grafo e o *trigger*
que o impoe, o CAS por `version`, o *trigger* diferido que exige o registo e a
autenticidade de `paga`, a imutabilidade do `lines_snapshot`, o `numero_publico`,
a RLS `FORCE` com o registo *append-only*, e as cinco regras da reconciliacao do
lado da base — e as consultas de `services/com/src/orders/consultas.ts`, lidas de
la.

**Nao prova** as funcoes puras do modulo: o predicado do grafo em TypeScript, os
payloads dos eventos e as cinco regras da reconciliacao sobre duas fotografias
medem-se em `services/com/tests/orders.*.test.ts`, sem base de dados. Medir aqui
o que nao precisa de PostgreSQL era pagar o preco de uma suite por asercoes que
correm em microssegundos.

## Porque e que as sementes sao confirmadas

Pela razao do `db/tests_produtos/base.py` e do `db/tests_pagamentos/base.py`: uma
ligacao nao ve o que outra ainda nao confirmou. As vinte transicoes concorrentes
do criterio 2 correm em vinte ligacoes proprias, e uma encomenda semeada dentro
de uma transaccao aberta era **invisivel** para as vinte — com a suite verde e
nada provado.

Por isso as sementes vao por uma ligacao de administrador em `autocommit`, e cada
teste apaga o que semeou.

## Sao **duas** ligacoes de administrador, e a razao custou 109 erros

A `semente` corre em `autocommit`: cada instrucao e a sua propria transaccao, o
que e o que faz a semente visivel as outras ligacoes — e o que torna
`SAVEPOINT` **impossivel** nela (`25P01: SAVEPOINT can only be used in
transaction blocks`).

A `ensaio` nao: e nela que corre tudo o que tem de ser **uma** transaccao, e a
transicao e o caso central. Em `autocommit`, o `UPDATE` do estado e o `INSERT`
no registo sao duas transaccoes, e o `CONSTRAINT TRIGGER` diferido corre no fim
da primeira — onde o registo ainda nao existe. A primeira versao desta base
semeava assim e a suite deu **67 `KA005`**: o *trigger* estava certo e a semente
errada, e e por isso que a nota esta aqui e nao no `docs`.

`SET CONSTRAINTS ALL IMMEDIATE` e **ALL** e nao pelo nome: `SET CONSTRAINTS
order_estado_exige_log IMMEDIATE` procura a restricao no `search_path`, e a
tabela esta em `platform` — medido, `42704 constraint does not exist` vinte e
tres vezes.

## O `order_state_log` nao se apaga, e e por desenho

O `deny_mutation` da `0029`, ligado a esta tabela pela `0030`, recusa `UPDATE`,
`DELETE` e `TRUNCATE` **a todos** — incluindo ao superutilizador que semeia. Um
registo *append-only* que o teste conseguisse apagar nao era *append-only*, e e
a mesma licao que o `db/tests_produtos/base.py` escreveu para a `audit_log`.

A limpeza nao o tenta: apaga a **encomenda**, e a FK composta do registo recusa
isso enquanto houver linhas. Por isso a ordem e `order_state_log` nunca,
`orders_mirror` so quando nao transitou, e o tenant por ultimo — na pratica, cada
teste cria o seu tenant, todas as leituras filtram por ele, e a base do *gate* 8
e descartavel.
"""

from __future__ import annotations

import json
import uuid

import ligacao
import pg8000.dbapi
from tests import factories
from tests.base import ComBase, sqlstate

#: O total de uma encomenda de teste: 12 500 Kz em unidade menor.
TOTAL = 1_250_000

#: O tecto manual do tenant de ensaio: 50 000 Kz em unidade menor, que e o
#: valor do exemplo de `docs/tecnica/03` secao 5.2. Acima do `TOTAL`, para que
#: a guarda do `pendente_confirmacao` deixe passar o caso comum.
TECTO_MANUAL = 5_000_000

#: O SQLSTATE da guarda do tecto manual.
TECTO_MANUAL_EXCEDIDO = "KA007"

#: As linhas de uma encomenda de teste, na forma do §5.4.
LINHAS = [
    {
        "sku": "arroz-5kg",
        "nome": "Arroz 5 kg",
        "qty": 1,
        "preco_minor": TOTAL,
        "preco_tipo": "fixo",
        "origem_preco": "offer_terms",
    }
]

#: Os **doze** estados do dicionario §3.3, que e o dominio do `CHECK`.
ESTADOS = (
    "criada",
    "aguarda_pagamento",
    "pendente_confirmacao",
    "paga",
    "expirada",
    "em_entrega",
    "entrega_falhada",
    "entregue",
    "em_disputa",
    "reembolso_pendente",
    "reembolsada",
    "cancelada",
)

#: As **doze** transicoes do nucleo, com a bandeira de cada uma. A copia e
#: deliberada e o `test_grafo` compara-a com a tabela nos dois sentidos: e a
#: unica forma de um ensaio dizer «o grafo e este» em vez de «o grafo e o que a
#: base tem».
NUCLEO = {
    ("criada", "aguarda_pagamento"): None,
    ("criada", "cancelada"): None,
    ("aguarda_pagamento", "paga"): None,
    ("aguarda_pagamento", "pendente_confirmacao"): None,
    ("aguarda_pagamento", "expirada"): None,
    ("pendente_confirmacao", "paga"): None,
    ("pendente_confirmacao", "aguarda_pagamento"): None,
    ("expirada", "aguarda_pagamento"): None,
    ("expirada", "cancelada"): None,
    ("paga", "entregue"): None,
    ("paga", "em_entrega"): "COM_DELIVERY_ENABLED",
    ("em_entrega", "entregue"): "COM_DELIVERY_ENABLED",
}

#: As **nove** do KAM-050 (revisao `0046`), copiadas pela mesma razao: as oito
#: do criterio 1 mais a `em_entrega -> entrega_falhada` do `docs/tecnica/00`
#: §6.1, sem a qual as duas que saem de `entrega_falhada` eram linhas mortas.
KAM_050 = {
    ("expirada", "paga"): None,
    ("paga", "reembolso_pendente"): None,
    ("entregue", "em_disputa"): None,
    ("em_disputa", "reembolso_pendente"): None,
    ("em_disputa", "entregue"): None,
    ("em_entrega", "entrega_falhada"): "COM_DELIVERY_ENABLED",
    ("entrega_falhada", "em_entrega"): "COM_DELIVERY_ENABLED",
    ("entrega_falhada", "reembolso_pendente"): "COM_DELIVERY_ENABLED",
    ("reembolso_pendente", "reembolsada"): None,
}

#: A do KAM-399 (revisao do cancelamento da encomenda): o cliente desiste de uma por pagar.
KAM_399 = {("aguarda_pagamento", "cancelada"): None}

#: O grafo inteiro: as vinte e duas.
GRAFO = {**NUCLEO, **KAM_050, **KAM_399}

#: A variavel de sessao que liga a entrega.
GUC_DA_ENTREGA = "app.com_delivery_enabled"

#: Os SQLSTATE da revisao `0030`.
TRANSICAO_INVALIDA = "KA003"
SNAPSHOT_IMUTAVEL = "KA004"
REGISTO_EM_FALTA = "KA005"
PAGA_SEM_EVENTO = "KA006"
#: O mesmo codigo, desde a `0046`, para `reembolsada` sem dono ou ops (KAM-050).
REEMBOLSO_SEM_ACTOR = "KA006"
#: As recusas da revisao `0071` (KAM-204): o papel que o actor nao declara, e o
#: `entregue_at` ou o `entrega_confirmada_por` mudados fora de uma entrega.
ENTREGA_RECUSADA = "23514"

#: O papel que cada actor declara numa entrega, copiado da `0071` (e do
#: `PAPEL_POR_ACTOR` do `services/com/src/orders/contrato.ts`) e nao importado:
#: um ensaio que lesse a regra do alvo nao a media. O `ops` nao declara nenhum.
PAPEL_POR_ACTOR = {"agente": "cliente", "dono": "dono", "sistema": "estafeta"}

#: O actor que fala pelo cliente.
ACTOR_DO_CLIENTE = "agente"

#: As duas causas autenticadas do §12 que levam a `paga`.
CAUSA_PROVIDER = "payment.confirmed"
CAUSA_MANUAL = "payment.manual_confirmed"


class ComEncomendas(ComBase):
    """Um tenant com contacto e encomendas, semeadas e confirmadas."""

    def setUp(self) -> None:
        super().setUp()
        self._admin = ligacao.ligar("admin")
        self._admin.autocommit = True
        self.semente = self._admin.cursor()
        # A segunda: transaccional, para o que tem de ser **uma** transaccao.
        # Ver a nota do modulo.
        self._ensaio = ligacao.ligar("admin")
        self.ensaio = self._ensaio.cursor()
        self._tenants: list[str] = []
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        try:
            for tenant in self._tenants:
                # Pela ordem inversa das FK. O `order_state_log` **nao** se
                # apaga (ver a nota do modulo), pelo que as encomendas que
                # transitaram ficam — e com elas o tenant, cuja FK as recusa
                # apagar. Nao acumula lixo que conte: a base e descartavel e
                # cada teste tem o seu tenant.
                for tabela in (
                    "order_reconciliation_issues",
                    "order_intents",
                    "events_outbox",
                    "events_consumed",
                    # O entitlement do tecto manual, que o `criar_tenant`
                    # semeia: a FK dele recusa apagar o tenant enquanto ele
                    # existir, e foi isso que a terceira corrida da suite
                    # mediu — 36 erros, **todos** na limpeza.
                    "entitlements",
                    # A janela do cliente que o `abrir_janela` semeia (KAM-204):
                    # a conversa prende o contacto e o canal, e sai antes deles.
                    "conversations",
                    "tenant_channels",
                ):
                    self.semente.execute(
                        f"DELETE FROM platform.{tabela} WHERE tenant_id = %s",
                        (tenant,),
                    )
                self.semente.execute(
                    "DELETE FROM platform.orders_mirror WHERE tenant_id = %s "
                    "  AND id NOT IN (SELECT order_id FROM platform.order_state_log "
                    "                  WHERE tenant_id = %s)",
                    (tenant, tenant),
                )
                self.semente.execute(
                    "DELETE FROM platform.contacts WHERE tenant_id = %s AND "
                    "contact_id NOT IN (SELECT contact_id FROM platform.orders_mirror "
                    "                    WHERE tenant_id = %s)",
                    (tenant, tenant),
                )
                self.semente.execute(
                    "DELETE FROM platform.tenants WHERE id = %s AND id NOT IN "
                    "(SELECT tenant_id FROM platform.orders_mirror)",
                    (tenant,),
                )
        finally:
            # **So as de administrador.** As de `ComBase.ligar` sao fechadas pelo
            # `tearDown`, e os `addCleanup` correm **depois** dele: fecha-las
            # aqui levantava `InterfaceError: connection is closed`.
            try:
                self._ensaio.rollback()
            except Exception:  # noqa: BLE001 — uma ligacao ja fechada nao e um erro aqui
                pass
            self._ensaio.close()
            self._admin.close()

    # --------------------------------------------------------------- sementes

    def criar_tenant(self, *, tecto_manual: int | None = TECTO_MANUAL) -> str:
        """Um tenant, com o entitlement do tecto manual se `tecto_manual` vier.

        **O entitlement nao e enfeite:** a guarda do `pendente_confirmacao`
        (§6.2) le `manual_max_minor` por `platform.ten_tecto`, e sem linha
        activa que declare a chave a funcao devolve `NULL` e o *trigger* recusa
        — que e a falha fechada do criterio 2 do KAM-009. Um tenant sem
        entitlement obtem-se com `tecto_manual=None`, e e com ele que o
        `test_pagamento` mede a recusa.
        """
        tenant = factories.tenant(self.semente)
        self._tenants.append(tenant)
        if tecto_manual is not None:
            # O `limites` vai como **`dict`**: a fabrica serializa-o e diz o
            # tipo (`::jsonb`), porque uma cadeia enviada como parametro chega
            # ao PostgreSQL como `text` e `text` nao se converte sozinho.
            factories.entitlement(
                self.semente,
                tenant,
                modulo="pagamentos",
                limites={"manual_max_minor": tecto_manual},
            )
        return tenant

    def criar_contacto(self, tenant: str) -> str:
        return factories.contacto(self.semente, tenant)

    def criar_encomenda(
        self,
        tenant: str,
        contacto: str | None = None,
        *,
        total: int = TOTAL,
        linhas: list | None = None,
        **campos,
    ) -> str:
        """Insere uma encomenda em `criada` e devolve o `id`.

        O `numero_publico` **nao** se passa: e a omissao da coluna, que e o
        `platform.order_numero_publico()`. Passa-lo aqui era o ensaio a provar
        um numero que ele proprio escolheu.
        """
        valores = {
            "tenant_id": tenant,
            "contact_id": contacto if contacto is not None else self.criar_contacto(tenant),
            "intent_key": f"ik-{uuid.uuid4().hex[:16]}",
            "total_minor": total,
            "lines_snapshot": json.dumps(LINHAS if linhas is None else linhas),
        }
        valores.update(campos)
        colunas = ", ".join(valores)
        marcadores = ", ".join("%s" for _ in valores)
        self.semente.execute(
            f"INSERT INTO platform.orders_mirror ({colunas}) "
            f"VALUES ({marcadores}) RETURNING id",
            tuple(valores.values()),
        )
        return str(self.semente.fetchone()[0])

    def levar_a(self, tenant: str, encomenda: str, estado: str) -> int:
        """Leva a encomenda ate um estado pelo caminho do grafo, e devolve a versao.

        Semeia **pelo caminho legitimo** — CAS mais registo, como o modulo faz —
        e nao com um `UPDATE` directo: o *trigger* diferido recusava o directo,
        e um ensaio que semeasse por um caminho que a base recusa estava a
        provar outra coisa.
        """
        caminhos = {
            "aguarda_pagamento": [("criada", "aguarda_pagamento", "charge.issued")],
            "pendente_confirmacao": [
                ("criada", "aguarda_pagamento", "charge.issued"),
                ("aguarda_pagamento", "pendente_confirmacao", "dono_declara"),
            ],
            "paga": [
                ("criada", "aguarda_pagamento", "charge.issued"),
                ("aguarda_pagamento", "paga", CAUSA_PROVIDER),
            ],
            "expirada": [
                ("criada", "aguarda_pagamento", "charge.issued"),
                ("aguarda_pagamento", "expirada", "ttl"),
            ],
            "cancelada": [("criada", "cancelada", "cliente_cancela")],
        }
        # Os seis do KAM-050 (revisao `0046`), pelo caminho do grafo. Os dois
        # da entrega precisam da bandeira, que se liga passo a passo: e local a
        # transaccao, e cada passo confirma a sua.
        pago = caminhos["paga"]
        caminhos["entregue"] = [*pago, ("paga", "entregue", "levantamento")]
        caminhos["em_entrega"] = [*pago, ("paga", "em_entrega", "dispatch")]
        caminhos["entrega_falhada"] = [
            *caminhos["em_entrega"],
            ("em_entrega", "entrega_falhada", "sem_sucesso"),
        ]
        caminhos["em_disputa"] = [
            *caminhos["entregue"],
            ("entregue", "em_disputa", "reclamacao"),
        ]
        caminhos["reembolso_pendente"] = [
            *pago,
            ("paga", "reembolso_pendente", "disputa"),
        ]
        caminhos["reembolsada"] = [
            *caminhos["reembolso_pendente"],
            ("reembolso_pendente", "reembolsada", "reembolso_manual_registado"),
        ]
        if estado == "criada":
            return 1
        versao = 1
        for de, para, causa in caminhos[estado]:
            if GRAFO[(de, para)] is not None:
                self.ligar_bandeira()
            versao = self.transitar(tenant, encomenda, de, para, versao, causa)
        return versao

    def abrir_janela(
        self, tenant: str, encomenda: str, contacto: str | None = None
    ) -> None:
        """Abre a janela de 24 h na conversa do contacto da encomenda (KAM-204).

        E o que o `order_entrega_exige_papel` da revisao `0071` le para aceitar
        `cliente`: o cliente escreveu nas ultimas 24 h. Idempotente pela
        unicidade `(tenant_id, contact_id, channel_id)` da conversa, que aqui e
        um canal por chamada — pelo que a segunda chamada abre outra conversa,
        o que nao muda a resposta. Com `contacto`, a conversa e desse contacto e
        nao do da encomenda (a fusao de contactos).
        """
        canal = factories.canal(self.semente, tenant)
        if contacto is not None:
            self.semente.execute(
                "INSERT INTO platform.conversations "
                "       (tenant_id, contact_id, channel_id, last_inbound_at, "
                "        window_expires_at) "
                "VALUES (%s, %s, %s, now(), now() + interval '24 hours')",
                (tenant, contacto, canal),
            )
            return
        self.semente.execute(
            "INSERT INTO platform.conversations "
            "       (tenant_id, contact_id, channel_id, last_inbound_at, "
            "        window_expires_at) "
            "SELECT tenant_id, contact_id, %s, now(), now() + interval '24 hours' "
            "  FROM platform.orders_mirror WHERE tenant_id = %s AND id = %s",
            (canal, tenant, encomenda),
        )

    def recuar_entrega(self, tenant: str, encomenda: str, intervalo: str) -> None:
        """Recua o `entregue_at` de uma encomenda entregue, so para o ensaio.

        **Com o *trigger* do instante desligado, e so nesta transaccao.** Desde a
        revisao `0071` (KAM-204) o `entregue_at` nao muda fora de uma entrada em
        `entregue`, a ninguem — e e isso que se quer. Um ensaio que precise de
        uma entrega antiga (a janela da disputa do KAM-096) desliga-o como dono,
        recua, e liga-o outra vez `ALWAYS`, na mesma transaccao: um erro a meio
        reverte os tres.

        **O `SET CONSTRAINTS ALL IMMEDIATE` nao e enfeite:** o `UPDATE` dispara os
        dois *triggers* diferidos da tabela, e com eventos pendentes o segundo
        `ALTER TABLE` recusa (`55006`). A transaccao abortada ficava entao com o
        trinco exclusivo da tabela ate a limpeza, que pendurava a suite inteira —
        e por isso a falha desfaz-se aqui, antes de levantar.
        """
        try:
            self.ensaio.execute("SET CONSTRAINTS ALL IMMEDIATE")
            self.ensaio.execute(
                "ALTER TABLE platform.orders_mirror DISABLE TRIGGER order_entrega_presa"
            )
            self.ensaio.execute(
                "UPDATE platform.orders_mirror SET entregue_at = now() - %s::interval "
                " WHERE tenant_id = %s AND id = %s",
                (intervalo, tenant, encomenda),
            )
            self.ensaio.execute(
                "ALTER TABLE platform.orders_mirror "
                "ENABLE ALWAYS TRIGGER order_entrega_presa"
            )
            self._ensaio.commit()
        except Exception:
            self._ensaio.rollback()
            raise

    def ligar_bandeira(self) -> None:
        """Liga a `COM_DELIVERY_ENABLED` **so nesta transaccao** (`set_config(..., true)`)."""
        self.ensaio.execute("SELECT set_config(%s, 'on', true)", (GUC_DA_ENTREGA,))
        self.ensaio.fetchone()

    def transitar(
        self,
        tenant: str,
        encomenda: str,
        de: str,
        para: str,
        versao: int,
        causa: str,
        *,
        actor_kind: str | None = None,
        actor_id: str | None = "ops-1",
        evento_id: str | None = None,
        cursor=None,
        confirmar: bool = True,
        papel: str | None = None,
        janela: bool = True,
    ) -> int:
        """Uma transicao pelo caminho do modulo: CAS, registo, na mesma transaccao.

        Corre na ligacao **transaccional** (ver a nota do modulo) e confirma no
        fim: e o `COMMIT` que faz o *trigger* diferido correr, e por isso o
        `confirmar` nao e uma conveniencia — e o que torna a semente igual ao
        caminho real.

        Devolve a versao nova. Levanta se o CAS nao escrever linha nenhuma — num
        ensaio de semente isso e um defeito do ensaio e nao um conflito.

        Numa entrega (KAM-204), o `papel` e o do actor (`PAPEL_POR_ACTOR`) e, se
        for `cliente`, a janela da conversa abre-se antes. Os ensaios da `0071`
        forcam um `papel` que o actor nao declara, ou `janela=False`.
        """
        alvo = self.ensaio if cursor is None else cursor
        entrega = para == "entregue" and de != "em_disputa"
        if actor_kind is None:
            # A entrega e do actor que fala pelo cliente (KAM-204): e o que as
            # suites da confianca gradual precisam, `cliente`.
            actor_kind = (
                "sistema" if para == "paga" else ACTOR_DO_CLIENTE if entrega else "ops"
            )
        if papel is None and entrega:
            papel = PAPEL_POR_ACTOR.get(actor_kind)
        if papel == "cliente" and entrega and janela:
            self.abrir_janela(tenant, encomenda)
        if evento_id is None and para == "paga":
            # **Um evento com recibo de consumo**, e nao uma cadeia qualquer: o
            # *trigger* diferido exige que o `evento_id` exista em
            # `platform.events_consumed` (KAM-006). A primeira versao desta
            # semente gerava `evt-<hex>` e o ensaio passava — foi o que a
            # revisao adversarial mediu, e o que o achado 1 fechou.
            evento_id = self.registar_consumo(tenant)
        alvo.execute(
            "UPDATE platform.orders_mirror "
            "   SET estado = %s, version = version + 1, atualizado_at = now(), "
            "       paga_at = CASE WHEN %s = 'paga' THEN now() ELSE paga_at END, "
            "       paga_via = CASE WHEN %s = 'paga' THEN %s ELSE paga_via END, "
            "       entrega_confirmada_por = COALESCE(%s, entrega_confirmada_por), "
            "       expira_at = COALESCE(expira_at, now() + interval '48 hours') "
            " WHERE tenant_id = %s AND id = %s AND version = %s AND estado = %s "
            "RETURNING version",
            (
                para,
                para,
                para,
                "provider_autenticado" if causa == CAUSA_PROVIDER else "manual_auditado",
                papel,
                tenant,
                encomenda,
                versao,
                de,
            ),
        )
        linha = alvo.fetchone()
        if linha is None:
            raise AssertionError(
                f"a semente nao conseguiu transitar {de} -> {para} na versao {versao}"
            )
        nova = int(linha[0])
        alvo.execute(
            "INSERT INTO platform.order_state_log "
            "       (tenant_id, order_id, de, para, version, causa, evento_id, "
            "        actor_kind, actor_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (tenant, encomenda, de, para, nova, causa, evento_id, actor_kind, actor_id),
        )
        if confirmar and cursor is None:
            self._ensaio.commit()
        return nova

    def tentar_transicao(
        self,
        tenant: str,
        encomenda: str,
        de: str,
        para: str,
        versao: int,
        causa: str,
        **campos,
    ) -> str | None:
        """Tenta a transicao e devolve o SQLSTATE da recusa, ou `None`.

        **O `COMMIT` esta aqui dentro de proposito**: e nele que o *trigger*
        diferido corre, e um ensaio que nao confirmasse media so as barreiras
        imediatas — o grafo e os `CHECK` — e dava verde a uma transicao que a
        base recusaria no fim.

        **E o `rollback` por recusa desfaz tambem o estado da sessao** — ver o
        aviso no `tentar`, abaixo, que vale letra por letra para este.
        """
        try:
            self.transitar(tenant, encomenda, de, para, versao, causa, **campos)
            return None
        except pg8000.dbapi.DatabaseError as erro:
            self._ensaio.rollback()
            return sqlstate(erro)

    def tentar(self, sql: str, parametros: tuple = ()) -> str | None:
        """Corre uma instrucao na ligacao transaccional e confirma, ou devolve o
        SQLSTATE da recusa.

        Sem `SAVEPOINT`: a ligacao da semente e `autocommit` e nao os aceita, e
        esta e transaccional — um `rollback` desfaz o que a instrucao tentou.

        ## O `rollback` por recusa desfaz tambem o estado da SESSAO

        E a parte que a frase acima nao dizia, e custou um dia no KAM-176. Um
        `SET` cru — nao `SET LOCAL` — feito dentro de uma transaccao e
        **revertido quando ela aborta**, e este auxiliar aborta a transaccao em
        **cada** recusa. Logo:

            NUNCA     `SET session_replication_role = replica` uma vez, antes de
                      um ciclo de varias chamadas ao `tentar`
            SEMPRE    o `SET` dentro do ciclo, e um `SHOW` a confirma-lo antes
                      de cada tentativa

        **E invisivel enquanto o ensaio tiver uma instrucao so**, que e a razao
        pela qual isto e um aviso e nao uma correccao: medido, o
        `test_em_modo_replica_o_registo_continua_append_only` tinha uma, e ao
        passar a quatro as tres ultimas ficaram a correr em `origin` — verde
        sobre a barreira que o `session_replication_role = replica` existe
        precisamente para contornar. Um ensaio de `ENABLE ALWAYS` que perca o
        modo deixa de medir o `ALWAYS` e nao avisa.

        O mesmo vale para qualquer estado de sessao posto por `SET`:
        `search_path`, `statement_timeout`, `app.tenant_id` quando escrito sem o
        terceiro argumento do `set_config` a `true`.

        **E vale igualmente para o `tentar_transicao` acima**, que aborta a
        transaccao do mesmo modo. Os dois auxiliares sao chamados de
        `test_grafo.py`, `test_isolamento.py` e `test_pagamento.py` — tres
        ficheiros, e nao os nove que uma busca por `tentar(` devolve: o
        `_tentar` do `tests_agr/test_tranca.py` e o do
        `tests_servicos/test_concorrencia.py` sao funcoes locais sem relacao com
        estas.
        """
        try:
            self.ensaio.execute(sql, parametros)
            self._ensaio.commit()
            return None
        except pg8000.dbapi.DatabaseError as erro:
            self._ensaio.rollback()
            return sqlstate(erro)

    # ---------------------------------------------------------------- leituras

    def registar_consumo(self, tenant: str, consumer: str = "com") -> str:
        """Um recibo de consumo de evento, e devolve o `event_id`.

        E o que o consumidor idempotente do KAM-006 escreve **antes** de agir
        sobre o evento: o `transition` para `paga` exige a linha, porque sem ela
        o `evento_id` do registo era texto que ninguem verifica.
        """
        evento = str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.events_consumed "
            "       (consumer, event_id, tenant_id, agregado_tipo, agregado_id, "
            "        agregado_seq) "
            "VALUES (%s, %s, %s, 'order', %s, 1)",
            (consumer, evento, tenant, evento),
        )
        return evento

    def estado_de(self, encomenda: str) -> tuple[str, int]:
        self.semente.execute(
            "SELECT estado, version FROM platform.orders_mirror WHERE id = %s",
            (encomenda,),
        )
        estado, versao = self.semente.fetchone()
        return str(estado), int(versao)

    def ligar_app(self, tenant: str):
        """Uma ligacao como `kamba_app`, com o contexto do tenant posto."""
        conexao = self.ligar("app")
        cursor = conexao.cursor()
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
        cursor.fetchone()
        return conexao, cursor
