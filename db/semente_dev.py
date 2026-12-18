"""A semente da pilha de desenvolvimento: uma loja ficticia pronta a receber mensagens (KAM-266).

    python db/semente_dev.py [--projecto nome] [--env .env] [--espera 180]

Com a pilha do `infra/compose/docker-compose.dev.yml` de pe, com o perfil
`consumidores`. Corre no anfitriao so com Docker e a biblioteca padrao, e por
esta ordem:

    1  recusa o que nao for `dev` e local (ver `recusas_do_anfitriao`)
    2  as linhas da base e o catalogo, dentro da imagem do passo `migracoes`
       (este mesmo ficheiro, com `--dentro`), que esta na rede da base
    3  o criptograma do *token* do canal, feito **dentro da imagem do consumidor**
       pela cifra do `core-ts`, acrescentado ao `.env`; e o consumidor recriado,
       que e como ele o recebe
    4  a credencial aberta pelo `clienteDaGraphPorCanal`, no contentor do
       consumidor, com o ambiente dele
    5  a espera pelo indice, que se enche pelos eventos e nao por esta semente

**As portas sao as de producao e os papeis tambem.** Nenhuma ligacao e do
administrador. O tenant chega a `ativo` pelo `advance_case` do KAM-092, as ofertas
publicam-se pelas rotas do COM (`upsert-product-draft`, `screen`,
`publish-product`), e o `catalog.product_changed` que enche o indice e o que essa
publicacao emite. Nada desliga *trigger*, RLS nem restricao.

**Idempotente.** Os identificadores sao constantes deste ficheiro e cada linha so
se insere se faltar. Repetir nao emite evento nem muda linha nenhuma.

**A saida leva identificadores e contagens.** Nem *token*, nem criptograma, nem
senha, nem telefone.

Codigo de saida: 0 semeado, 1 alguma coisa nao ficou como devia, 2 recusa ou erro
de configuracao.

Os dados sao ficticios, e o que a base obriga a cifrar leva octetos inventados.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, ContextManager

AMBIENTE = "dev"
#: O anfitriao da base na rede da pilha local. Literal: a semente nao serve outro.
ANFITRIAO_DA_BASE = "postgres"
COM = "http://com:3002"

# --------------------------------------------------------------- os valores
#
# Identificadores de dev, fixos e obviamente sinteticos. O UUID do tenant liga-se
# ao criptograma do *token*; e por isso que e fixo, e que so `dev` o usa.

TENANT = "00000000-0000-4000-8000-000000266001"
CANAL = "00000000-0000-4000-8000-000000266002"
CASO = "00000000-0000-4000-8000-000000266003"
CONTA = "00000000-0000-4000-8000-000000266004"
CONFIRMADOR = "00000000-0000-4000-8000-000000266005"
KYC = "00000000-0000-4000-8000-000000266006"
DECISAO_DA_CATEGORIA = "00000000-0000-4000-8000-000000266007"
SIGNATARIO = "00000000-0000-4000-8000-000000266008"
DESAFIO_OTP = "00000000-0000-4000-8000-000000266009"

PHONE_NUMBER_ID = "120000000266001"
WABA_ID = "100000000266001"
#: A referencia opaca do *token*. A instancia e fixa porque o compose so interpola
#: nomes que la estao, e o nome da variavel deriva dela (`env.ts`).
REF_DO_CANAL = "meta_client_token/DEV"
VARIAVEL_DO_CANAL = "KAMBA_SECRET_META_CLIENT_TOKEN__DEV"

ACTOR = "sistema:semente-dev"
EVIDENCIA = "semente-dev:ficticio"
VERSAO_DA_DECISAO = "1.0.0+semente.dev"
#: A versao da configuracao do KAM-096 (`packages/core-ts/src/confianca/config.ts`).
VERSAO_DA_CONFIANCA = "2026-11-16.1"
TECTO_DO_NIVEL_ZERO = 5_000_000

NOME_DA_LOJA = "Loja de Ensaio da Pilha de Dev"
CATEGORIA = "mercearia"

#: Os limites do plano `free` do `registry/plans.yaml`, com os quatro da
#: confirmacao manual. Copiados porque a imagem do passo nao traz o `registry/`;
#: o `db/tests/test_semente_dev.py` confronta-os.
LIMITES = {
    "msgs_ai_mes": 1000,
    "valor_max_pedido_minor": 5_000_000,
    "manual_max_minor": 5_000_000,
    "manual_dupla_acima_minor": 2_000_000,
    "manual_daily_max_minor": 20_000_000,
    "manual_max_por_contacto_24h": 2,
}

#: (sku, nome, preco em centimos de Kz). Abaixo dos 20 000 Kz da dupla verificacao,
#: para uma encomenda de uma unidade se confirmar com um so confirmador. Nomes sem
#: algarismos: um nome com preco e recusado pelo renderizador do AGR.
OFERTAS = (
    ("dev-arroz", "Arroz agulha", 450_000),
    ("dev-feijao", "Feijao manteiga", 380_000),
    ("dev-oleo", "Oleo alimentar", 520_000),
)
STOCK = 100_000

#: O caminho do caso, de `registo` a `activo`, pelos eventos do KAM-092.
CAMINHO_DO_CASO = (
    "otp_enviado", "otp_confirmado", "aprovar", "saga_iniciada", "saga_concluida",
    "es_concluido", "catalogo_minimo", "activar",
)
GATES = ("meta_es", "meta_pagamento", "catalogo_minimo", "consentimento", "dpa", "e2e")
DOCUMENTOS = ("dpa", "privacidade", "subprocessadores", "tos")

#: O que a semente escreve, a tabela e o papel que a conta.
CONTADAS = {
    "platform.contract_document": "batch",
    "platform.hmac_key_versions": "identity",
    "platform.tenants": "batch",
    "platform.tenant_channels": "batch",
    "platform.entitlements": "batch",
    "platform.contract_acceptance": "batch",
    "platform.onboarding_case": "batch",
    "platform.onboarding_gate": "batch",
    "platform.kyc_check": "batch",
    "platform.screening_decision": "batch",
    "platform.tenant_state_log": "batch",
    "platform.trust_level": "batch",
    "platform.payment_accounts": "batch",
    "platform.payment_confirmers": "batch",
    "platform.contacts": "identity",
    "platform.offer_terms": "app",
    "idx.search_doc": "app",
}


class Recusa(RuntimeError):
    """O ambiente nao e o da pilha local de dev, ou falta configuracao. Saida 2."""


class Falha(RuntimeError):
    """A semente nao ficou como devia. Saida 1."""


#: `como(papel)` da um cursor com o papel e o contexto do tenant, e confirma ao sair.
Como = Callable[[str], ContextManager[Any]]


# --------------------------------------------------------------- as recusas


def exigir_dev(ambiente: Mapping[str, str]) -> None:
    valor = ambiente.get("KAMBA_ENV", "")
    if valor != AMBIENTE:
        raise Recusa(
            f"a semente so corre com KAMBA_ENV={AMBIENTE}"
            + (f", e vale {valor!r}" if valor else ", e nao esta definida")
        )


def exigir_base_local(ambiente: Mapping[str, str]) -> None:
    if ambiente.get("KAMBA_DB_HOST", "") != ANFITRIAO_DA_BASE:
        raise Recusa(f"KAMBA_DB_HOST nao e o da pilha local ({ANFITRIAO_DA_BASE})")


# ----------------------------------------------------------------- a base


def _octetos(texto: str) -> bytes:
    """32 octetos inventados, com a forma de um HMAC. Nao sao o de dado nenhum."""
    return hashlib.sha256(f"semente-dev/{texto}".encode()).digest()


#: As tabelas semeadas que nao sao de um tenant.
GLOBAIS = ("platform.contract_document", "platform.hmac_key_versions")


def semear_base(como: Como, kid: str) -> None:
    """As linhas da loja, cada uma pelo papel que a escreve. So insere o que falta.

    O `kid` e o da `pepper_contact_hmac` do `.env`. Sem uma versao `actual` registada
    nenhum contacto se resolve, e a primeira mensagem falha no `worker-canal-entrada`
    com `SemChaveActualError`. E o que o `iniciarRotacao` (KAM-008) escreve numa base
    sem versao nenhuma.
    """
    # Primeiro: com um `.env` que nao e o deste volume, nao se escreve mais nada.
    with como("identity") as c:
        c.execute(
            "INSERT INTO platform.hmac_key_versions (kid, estado) SELECT %s, 'actual' "
            " WHERE NOT EXISTS (SELECT 1 FROM platform.hmac_key_versions WHERE estado = 'actual')",
            (kid,),
        )
        c.execute("SELECT kid FROM platform.hmac_key_versions WHERE estado = 'actual'")
        if c.fetchone()[0] != kid:
            raise Falha(
                "a base tem outra versao actual da chave de pesquisa do contacto: o `.env` "
                "mudou depois do volume, e nenhum contacto se resolve (`make nuke`)"
            )
    with como("batch") as c:
        for tipo in DOCUMENTOS:
            conteudo = f"Documento de ensaio da pilha de dev ({tipo}). [A CONFIRMAR POR PARECER]\n"
            c.execute(
                "INSERT INTO platform.contract_document (tipo, versao, sha256, conteudo, vigente_desde) "
                "SELECT %s, '0.0.1', sha256(convert_to(%s, 'UTF8')), %s, now() "
                " WHERE NOT EXISTS (SELECT 1 FROM platform.contract_document "
                "                    WHERE tipo = %s AND vigente_desde <= now())",
                (tipo, conteudo, conteudo, tipo),
            )
        c.execute(
            "INSERT INTO platform.tenants (id, tipo, nome, medusa_merchant_id, medusa_sales_channel_id) "
            "VALUES (%s, 'pme', %s, 'mer_semente_dev', 'sc_semente_dev') ON CONFLICT (id) DO NOTHING",
            (TENANT, NOME_DA_LOJA),
        )
    with como("app") as c:
        c.execute(
            "INSERT INTO platform.onboarding_case (id, tenant_id, origem, nome_negocio, "
            " categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac) "
            "VALUES (%s, %s, 'convite', %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
            (CASO, TENANT, NOME_DA_LOJA, CATEGORIA, b"\x00", _octetos("nif"), b"\x00", _octetos("telefone")),
        )
        c.execute("SELECT count(*) FROM platform.contract_acceptance WHERE onboarding_id = %s", (CASO,))
        if c.fetchone()[0] == 0:
            c.execute(
                "INSERT INTO platform.contract_acceptance (onboarding_id, tenant_id, document_id, "
                " versao, doc_sha256, signatario_ref, otp_challenge_id, evidence_hash) "
                "SELECT %s, %s, v.document_id, v.versao, v.sha256, %s, %s, ''::bytea "
                "  FROM (SELECT DISTINCT ON (tipo) document_id, versao, sha256 "
                "          FROM platform.contract_document WHERE vigente_desde <= now() "
                "         ORDER BY tipo, vigente_desde DESC) AS v",
                (CASO, TENANT, SIGNATARIO, DESAFIO_OTP),
            )
    with como("identity") as c:
        c.execute(
            "INSERT INTO platform.contacts (contact_id, tenant_id) VALUES (%s, %s) "
            "ON CONFLICT (contact_id) DO NOTHING",
            (CONFIRMADOR, TENANT),
        )
    with como("batch") as c:
        c.execute(
            "INSERT INTO platform.kyc_check (id, onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, "
            " resultado, versao_regras) VALUES (%s, %s, %s, 'bi', %s, %s, 'k1_ok', '1.0.0') "
            "ON CONFLICT (id) DO NOTHING",
            (KYC, CASO, TENANT, f"t/{TENANT}/kyc_documento/semente-dev", _octetos("kyc")),
        )
        c.execute(
            "INSERT INTO platform.screening_decision (id, tenant_id, onboarding_id, sujeito_tipo, "
            " sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256) "
            "VALUES (%s, %s, %s, 'categoria', %s, 'permitida', ARRAY['semente_dev'], %s, 'humano', %s) "
            "ON CONFLICT (id) DO NOTHING",
            (DECISAO_DA_CATEGORIA, TENANT, CASO, CATEGORIA, VERSAO_DA_DECISAO, _octetos("categoria")),
        )
        c.execute(
            "INSERT INTO platform.tenant_channels (id, tenant_id, waba_id, phone_number_id, "
            " channel_mode, vertical, origem, estado, token_ref) "
            "VALUES (%s, %s, %s, %s, 'cloud_only', 'vendedor', 'pme', 'ativo', %s) "
            "ON CONFLICT (id) DO NOTHING",
            (CANAL, TENANT, WABA_ID, PHONE_NUMBER_ID, REF_DO_CANAL),
        )
        c.execute(
            "INSERT INTO platform.entitlements (tenant_id, modulo, limites, ativo) "
            "VALUES (%s, 'vendedor', %s::jsonb, true) ON CONFLICT (tenant_id, modulo) DO NOTHING",
            (TENANT, json.dumps(LIMITES)),
        )
        # Antes da activacao: numa loja ja activa, uma conta nova e um sinal de T&S.
        c.execute(
            "INSERT INTO platform.payment_accounts (id, beneficiary_kind, tenant_id, provider, "
            " webhook_token, liquidacao_destino, estado) "
            "VALUES (%s, 'pme', %s, 'manual', gen_random_uuid()::text, 'conta_pme_fora_plataforma', "
            " 'ativo') ON CONFLICT (id) DO NOTHING",
            (CONTA, TENANT),
        )
        c.execute(
            "INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel) "
            "VALUES (%s, %s, 'dono') ON CONFLICT (tenant_id, contact_id) DO NOTHING",
            (TENANT, CONFIRMADOR),
        )
        c.execute("SELECT fase FROM platform.onboarding_case WHERE id = %s", (CASO,))
        if c.fetchone()[0] == "registo":
            # Numa transaccao so: os processos do lote nunca veem um caso a meio.
            for gate in GATES:
                c.execute(
                    "INSERT INTO platform.onboarding_gate (onboarding_id, tenant_id, gate, ok, evidencia_ref) "
                    "VALUES (%s, %s, %s, true, %s) ON CONFLICT (onboarding_id, gate) DO NOTHING",
                    (CASO, TENANT, gate, EVIDENCIA),
                )
            for evento in CAMINHO_DO_CASO:
                if evento == "activar":
                    # O *gate* de go-live (KAM-069) antes de o caso passar a `ativo`,
                    # o consumidor em runtime do KAM-371 (opcao A). Em `dev` as faltas
                    # sao avisos; o mapa de tratamentos nao vive no estado (ADR-L017).
                    from kamba_core.destinos.dbapi import avisos_de_go_live
                    for aviso in avisos_de_go_live(c, AMBIENTE, TENANT):
                        print(f"semente_dev: aviso de go-live: {aviso}", file=sys.stderr)
                c.execute("SELECT platform.advance_case(%s, %s, %s)", (CASO, evento, ACTOR))
        c.execute(
            "INSERT INTO platform.trust_level (tenant_id, nivel, tecto_pedido_minor, motivo, actor, "
            " versao_config) VALUES (%s, 0, %s, 'k1_completo', %s, %s) ON CONFLICT (tenant_id) DO NOTHING",
            (TENANT, TECTO_DO_NIVEL_ZERO, ACTOR, VERSAO_DA_CONFIANCA),
        )


def conferir_base(como: Como) -> None:
    """O que um `ON CONFLICT` deixaria passar calado: a loja tem de servir."""
    with como("batch") as c:
        c.execute(
            "SELECT t.estado, t.medusa_merchant_id IS NOT NULL, ch.estado, ch.phone_number_id, "
            "       ch.token_ref, ch.vertical, "
            "       (SELECT jsonb_agg(jsonb_build_array(e.modulo, e.ativo, e.limites)) "
            "          FROM platform.entitlements e WHERE e.tenant_id = t.id), "
            "       (SELECT a.estado || ' ' || a.provider FROM platform.payment_accounts a WHERE a.id = %s), "
            "       (SELECT p.ativo::text || ' ' || p.papel FROM platform.payment_confirmers p "
            "         WHERE p.tenant_id = t.id AND p.contact_id = %s), "
            "       (SELECT l.tecto_pedido_minor >= %s FROM platform.trust_level l WHERE l.tenant_id = t.id) "
            "  FROM platform.tenants t JOIN platform.tenant_channels ch ON ch.tenant_id = t.id "
            " WHERE t.id = %s AND ch.id = %s",
            (CONTA, CONFIRMADOR, TECTO_DO_NIVEL_ZERO, TENANT, CANAL),
        )
        linha = c.fetchone()
    esperado = {
        "tenant": "ativo", "merchant": True, "canal": "ativo", "phone_number_id": PHONE_NUMBER_ID,
        "token_ref": REF_DO_CANAL, "vertical": "vendedor", "entitlements": [["vendedor", True, LIMITES]],
        "conta": "ativo manual", "confirmador": "true dono", "confianca": True,
    }
    if linha is None:
        raise Falha("o tenant e o canal semeados nao existem")
    trocados = [n for (n, quer), tem in zip(esperado.items(), linha, strict=True) if tem != quer]
    if trocados:
        raise Falha("a base tem a loja semeada com outro valor em: " + ", ".join(trocados))


def contar(como: Como) -> dict[str, int]:
    contagens: dict[str, int] = {}
    for tabela, papel in CONTADAS.items():
        with como(papel) as c:
            if tabela in GLOBAIS:
                c.execute(f"SELECT count(*) FROM {tabela}")
            else:
                coluna = "id" if tabela == "platform.tenants" else "tenant_id"
                c.execute(f"SELECT count(*) FROM {tabela} WHERE {coluna} = %s", (TENANT,))
            contagens[tabela] = int(c.fetchone()[0])
    return contagens


# --------------------------------------------------------------- o catalogo


#: `chamar(rota, corpo)` fala com a API interna do COM e devolve `(estado, corpo)`.
Chamar = Callable[[str, dict], tuple[int, dict]]


def chamar_com(credencial: str, base: str = COM) -> Chamar:
    def chamar(rota: str, corpo: dict) -> tuple[int, dict]:
        pedido = urllib.request.Request(
            base + rota,
            data=json.dumps(
                {**corpo, "actor": {"kind": "dono", "id": CONFIRMADOR}, "trace_id": "semente-dev"}
            ).encode(),
            headers={
                "content-type": "application/json",
                "x-kamba-interno": credencial,
                "x-kamba-tenant": TENANT,
            },
            method="POST",
        )
        try:
            # Sem proxy: a credencial interna nao sai da rede da pilha.
            abrir = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
            with abrir(pedido, timeout=30) as resposta:
                return resposta.status, json.loads(resposta.read())
        except urllib.error.HTTPError as erro:
            with contextlib.suppress(ValueError):
                return erro.code, json.loads(erro.read())
            return erro.code, {}
        except OSError as erro:
            raise Falha(f"o COM nao responde ({type(erro).__name__}): a pilha esta de pe?") from None

    return chamar


def _ok(chamar: Chamar, rota: str, corpo: dict) -> dict:
    estado, resposta = chamar(rota, corpo)
    if estado != 200 or resposta.get("tipo") != "ok":
        # O codigo canonico e o estado; nunca o corpo inteiro.
        raise Falha(f"{rota} {corpo.get('sku', corpo.get('sujeito_ref'))}: {estado} {resposta.get('erro', '')}")
    return resposta.get("valor") or {}


def semear_catalogo(como: Como, chamar: Chamar) -> None:
    """As ofertas, pelas rotas do COM. Uma oferta publicada nao se publica outra vez."""
    for sku, nome, preco in OFERTAS:
        with como("app") as c:
            c.execute(
                "SELECT estado, deleted_at IS NULL, nome, preco_tipo, preco_minor, categoria "
                "  FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s",
                (TENANT, sku),
            )
            linha = c.fetchone()
        if linha is None:
            _ok(chamar, "/internal/upsert-product-draft", {
                "sku": sku, "nome": nome, "preco_tipo": "fixo", "preco_minor": str(preco),
                "stock_modo": "garantido", "categoria": CATEGORIA,
            })
        elif linha[0] not in ("rascunho", "publicado") or list(linha[1:]) != [
            True, nome, "fixo", preco, CATEGORIA,
        ]:
            raise Falha(f"a oferta {sku} foi mudada depois da semente, que nao a repoe (`make nuke`)")
        # Nenhum servico escreve a `stock_quantidade` (o `stock` da publicacao fica
        # no evento), e uma oferta `garantido` sem ela nao se reserva. A quantidade e
        # dado de loja, e so o lote tem o `UPDATE`. Antes de publicar e em todas as
        # corridas: uma que morra a meio nao deixa uma publicada sem stock.
        with como("batch") as c:
            c.execute(
                "UPDATE platform.offer_terms SET stock_quantidade = %s "
                " WHERE tenant_id = %s AND sku = %s AND stock_quantidade IS NULL",
                (STOCK, TENANT, sku),
            )
        if linha is not None and linha[0] == "publicado":
            continue
        with como("batch") as c:
            c.execute("SELECT platform.oferta_publicavel(%s, %s, %s)", (TENANT, sku, nome))
            publicavel = c.fetchone()[0] is None
        if not publicavel:
            decisao = _ok(chamar, "/internal/screen", {
                "sujeito_tipo": "produto", "sujeito_ref": sku, "textos": [nome],
                "finalidade": "classificacao_de_catalogo", "prazo_ms": 20_000,
            })
            if decisao.get("decisao") == "bloqueada":
                raise Falha(f"a politica de categorias bloqueia {sku}")
            if decisao.get("publicavel") is not True:
                # A categoria nao esta na lista da politica e o motor responde
                # `condicional` por regra, sem consultar modelo nenhum: e um caso
                # para uma pessoa. A revisao humana grava-a o lote, e so ele pode
                # (0080); a versao e a do motor, para o `assertPublishable` a contar.
                with como("batch") as c:
                    c.execute(
                        "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, "
                        " decisao, regras, versao_politica, origem, conteudo_sha256) "
                        "VALUES (%s, 'produto', %s, 'permitida', ARRAY['semente_dev'], %s, 'humano', "
                        " platform.conteudo_sha256_do_produto(%s, %s))",
                        (TENANT, sku, decisao["versao_politica"], CATEGORIA, nome),
                    )
        _ok(chamar, "/internal/publish-product", {
            "sku": sku, "stock": STOCK,
            "confirmacao": {"actor_id": CONFIRMADOR, "em": datetime.now(timezone.utc).isoformat()},
        })


def por_indexar(como: Como) -> list[str]:
    """As ofertas publicadas sem linha visivel no indice."""
    with como("app") as c:
        c.execute(
            "SELECT o.sku FROM platform.offer_terms o "
            " WHERE o.tenant_id = %s AND o.estado = 'publicado' AND o.deleted_at IS NULL "
            "   AND NOT EXISTS (SELECT 1 FROM idx.search_doc d WHERE d.tenant_id = o.tenant_id "
            "                      AND d.product_ref = o.sku AND d.visivel) ORDER BY o.sku",
            (TENANT,),
        )
        return [linha[0] for linha in c.fetchall()]


def esperar_indice(como: Como, espera: float) -> None:
    limite = time.monotonic() + espera
    while faltam := por_indexar(como):
        if time.monotonic() >= limite:
            raise Falha(
                f"o indice nao se encheu em {espera:.0f} s (faltam {', '.join(faltam)}): "
                "a pilha esta de pe com --profile consumidores?"
            )
        time.sleep(2)


# ---------------------------------------------------- dentro do contentor


@contextlib.contextmanager
def ligacoes() -> Iterator[Como]:
    """Uma ligacao por papel, aberta a primeira vez que se pede."""
    import ligacao

    abertas: dict[str, Any] = {}

    @contextlib.contextmanager
    def como(papel: str) -> Iterator[Any]:
        if papel not in abertas:
            abertas[papel] = ligacao.ligar(papel)
        conexao = abertas[papel]
        cursor = conexao.cursor()
        try:
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))
            cursor.fetchone()
            yield cursor
            conexao.commit()
        except BaseException:
            conexao.rollback()
            raise

    try:
        yield como
    finally:
        for conexao in abertas.values():
            conexao.close()


def dentro(passo: str, espera: float, kid: str, ambiente: Mapping[str, str] = os.environ) -> dict:
    exigir_dev(ambiente)
    exigir_base_local(ambiente)
    credencial = ambiente.get("KAMBA_SECRET_COM_INTERNAL_TOKEN", "")
    if passo == "semear" and not credencial:
        raise Recusa("KAMBA_SECRET_COM_INTERNAL_TOKEN nao esta definida")
    if passo == "semear" and not kid:
        raise Recusa("falta o kid da KAMBA_SECRET_PEPPER_CONTACT_HMAC")
    import pg8000.dbapi

    try:
        with ligacoes() as como:
            if passo == "semear":
                # De sessao: duas corridas ao mesmo tempo fazem-se uma a seguir a outra.
                with como("batch") as c:
                    c.execute("SELECT pg_advisory_lock(hashtextextended('semente-dev', 0))")
                semear_base(como, kid)
                conferir_base(como)
                semear_catalogo(como, chamar_com(credencial))
            else:
                esperar_indice(como, espera)
            return contar(como)
    except pg8000.dbapi.Error as erro:
        # O texto de um erro da base leva a linha recusada: so o codigo e a restricao.
        corpo = erro.args[0] if erro.args and isinstance(erro.args[0], dict) else {}
        raise Falha(f"a base recusou: {corpo.get('C', type(erro).__name__)} {corpo.get('n', '')}".rstrip()) from None


# ----------------------------------------------------------- no anfitriao

RAIZ = Path(__file__).resolve().parents[1]
COMPOSE = RAIZ / "infra" / "compose" / "docker-compose.dev.yml"
PERFIL = ("--profile", "consumidores")
PASSO_DA_BASE = "migracoes"
CONSUMIDOR = "worker-canal-consumidor"
#: Um Docker que nao e o desta maquina nao e a pilha local.
DOCKER_LOCAL = re.compile(r"unix://|npipe:////\./|tcp://(127\.0\.0\.1|localhost|\[::1\])(:|$)")

#: O `token` e ruido desta execucao, com o prefixo dos segredos de ensaio. Um
#: criptograma que ja abra fica; senao sai outro no stdout, que so este programa le.
_CIFRAR = """
const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
const o = await import('@kamba/core-ts/onboarding');
const { randomBytes } = await import('node:crypto');
const cofre = new EnvSecretProvider({ ambiente: 'dev' });
const [ref, tenant] = process.argv.slice(1);
const kids = await cofre.versions(o.REF_DA_KEK);
const anel = await cofre.getRing(o.REF_DA_KEK);
let criptograma = null;
try {
  o.decifrarToken(o.anelDaKek(anel, kids), tenant, await cofre.get(ref));
} catch {
  const kek = o.kekParaCifrar(kids[0], anel[0]);
  criptograma = o.cifrarToken(kek.chave, kek.kid, tenant, 'ensaio-' + randomBytes(24).toString('hex'));
}
process.stdout.write(JSON.stringify({ criptograma }));
"""

#: O cliente do consumidor, com o ambiente dele: a base, o cofre e a KEK. O segundo
#: caso e o controlo: outro tenant nao abre o mesmo canal.
ABRIR = """
const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
const { clienteDaGraphPorCanal } = await import('@kamba/core-ts/resposta');
const pg = (await import('pg')).default;
const [tenantId, channelId, phoneNumberId, outro] = process.argv.slice(1);
const ligacao = new pg.Client({ connectionString: process.env.KAMBA_CONSUMIDOR_DB_URL });
await ligacao.connect();
const abrir = clienteDaGraphPorCanal({ cofre: new EnvSecretProvider({ ambiente: 'dev' }) });
const medir = async (tenant) => {
  try {
    return (await abrir(ligacao, { tenantId: tenant, channelId, phoneNumberId })).constructor.name;
  } catch (e) { return e.motivo ?? e.constructor.name; }
};
const r = { canal: await medir(tenantId), outro_tenant: await medir(outro) };
await ligacao.end();
process.stdout.write(JSON.stringify(r));
"""
ABRIU = {"canal": "ClienteDaGraph", "outro_tenant": "sem_canal"}
OUTRO_TENANT = "00000000-0000-4000-8000-0000002660ff"


class Pilha:
    """O compose de dev, e mais nenhum."""

    def __init__(self, env: Path, valores: Mapping[str, str], projecto: str | None) -> None:
        self.env = env
        self.valores = valores
        self.projecto = projecto

    def correr(self, *args: str, entrada: Mapping[str, str] | None = None, tempo: float = 600) -> subprocess.CompletedProcess[str]:
        comando = ["docker", "compose"]
        if self.projecto:
            comando += ["-p", self.projecto]
        comando += ["--env-file", str(self.env), "-f", str(COMPOSE), *PERFIL, *args]
        try:
            return subprocess.run(
                comando, cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=tempo, env={**os.environ, **(entrada or {})},
            )
        except FileNotFoundError:
            raise Recusa("o docker nao esta nesta maquina") from None

    def json_de(self, *args: str, entrada: Mapping[str, str] | None = None, tempo: float = 600) -> dict:
        """A ultima linha do stdout, ou a falha com a ultima linha do stderr."""
        r = self.correr(*args, entrada=entrada, tempo=tempo)
        if r.returncode != 0:
            # A nossa linha, se for nossa; senao a ultima que nao seja o rodape do Node.
            linhas = [x for x in r.stderr.strip().splitlines() if x and not x.startswith("Node.js ")]
            nossas = [x for x in linhas if x.startswith("semente_dev: ")]
            erro = ((nossas or linhas or [""])[-1]).removeprefix("semente_dev: ")
            raise (Recusa if r.returncode == 2 else Falha)(f"saiu {r.returncode}: {erro[-300:]}")
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            raise Falha("o contentor nao devolveu o que se esperava") from None

    def na_base(self, *args: str, tempo: float = 600) -> dict:
        """Este ficheiro, dentro da imagem do passo da base, na rede dela.

        Monta-se o ficheiro desta arvore, so de leitura: a imagem pode ser anterior.
        """
        aqui = Path(__file__).resolve().as_posix()
        return self.json_de(
            "run", "--rm", "--no-deps", "-T", "-v", f"{aqui}:/app/db/semente_dev.py:ro",
            # Nomes sem valor: o docker le-os do ambiente deste processo.
            "-e", "KAMBA_ENV", "-e", "KAMBA_SECRET_COM_INTERNAL_TOKEN",
            "--entrypoint", "python", PASSO_DA_BASE, "db/semente_dev.py", *args,
            entrada={
                "KAMBA_ENV": self.valores["KAMBA_ENV"],
                "KAMBA_SECRET_COM_INTERNAL_TOKEN": self.valores.get("KAMBA_SECRET_COM_INTERNAL_TOKEN", ""),
            },
            tempo=tempo,
        )

    def no_consumidor(self, codigo: str, *args: str) -> dict:
        return self.json_de(
            "run", "--rm", "--no-deps", "-T", "-w", "/app/services/worker-canal", "--entrypoint", "node",
            CONSUMIDOR, "--input-type=module", "-e", codigo, *args, tempo=180,
        )


def _docker(*args: str) -> str:
    try:
        r = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", timeout=60)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        raise Recusa("o docker nao responde nesta maquina") from None
    if r.returncode != 0:
        raise Recusa(f"docker {args[0]}: saiu {r.returncode}")
    return r.stdout.strip()


def exigir_docker_local(anfitriao: str) -> None:
    if not DOCKER_LOCAL.match(anfitriao):
        raise Recusa("o Docker nao e o desta maquina, e a semente so corre na pilha local")


def exigir_pilha_de_dev(ficheiros: str) -> None:
    """`ficheiros` e a etiqueta que o compose poe no contentor da base.

    Um `--projecto` com o nome da pilha de outro ambiente punha a semente na rede
    dela, com o compose de dev na linha de comandos.
    """
    nomes = [PureWindowsPath(PurePosixPath(f).name).name for f in ficheiros.split(",")]
    if COMPOSE.name not in nomes or any(re.search(r"\.(staging|prod)\.", n) for n in nomes):
        raise Recusa("o postgres deste projecto nao e o da pilha de dev: levante-a primeiro (`make up`)")


def recusas_do_anfitriao(pilha: Pilha) -> None:
    exigir_dev(pilha.valores)
    exigir_docker_local(_docker("context", "inspect", "-f", "{{.Endpoints.docker.Host}}"))
    ids = pilha.correr("ps", "-q", "postgres").stdout.split()
    if len(ids) != 1:
        raise Recusa("a pilha de dev nao esta de pe (nao ha um postgres neste projecto)")
    exigir_pilha_de_dev(
        _docker("inspect", "-f", '{{index .Config.Labels "com.docker.compose.project.config_files"}}', ids[0])
    )


def guardar_token(env: Path, criptograma: str) -> None:
    """No fim do `.env`, e so no fim: vale a ultima linha de cada nome (`tools/env_dev`)."""
    octetos = env.read_bytes()
    fim = b"\r\n" if b"\r\n" in octetos else b"\n"
    texto = (b"" if octetos.endswith(b"\n") or not octetos else fim)
    texto += b"# KAM-266: o criptograma do token do canal de dev (db/semente_dev.py)." + fim
    texto += f"{VARIAVEL_DO_CANAL}={criptograma}".encode("ascii") + fim
    with open(env, "ab") as ficheiro:
        ficheiro.write(texto)


def credencial_do_canal(pilha: Pilha) -> str:
    """O criptograma no `.env` e no consumidor, e a prova de que ele o abre."""
    feito = pilha.no_consumidor(_CIFRAR, REF_DO_CANAL, TENANT)
    if feito["criptograma"] is not None:
        guardar_token(pilha.env, feito["criptograma"])
    # Recria o consumidor se o ambiente dele mudou; senao nao faz nada.
    subida = pilha.correr("up", "--detach", "--wait", "--no-deps", CONSUMIDOR)
    if subida.returncode != 0:
        raise Falha(f"o {CONSUMIDOR} nao ficou saudavel com a credencial")
    r = pilha.json_de(
        "exec", "-T", "-w", "/app/services/worker-canal", CONSUMIDOR, "node", "--input-type=module",
        "-e", ABRIR, TENANT, CANAL, PHONE_NUMBER_ID, OUTRO_TENANT, tempo=180,
    )
    if r != ABRIU:
        raise Falha(f"o clienteDaGraphPorCanal nao abre a credencial do canal: {r}")
    return "ja abria" if feito["criptograma"] is None else "cifrada"


def kid_do_pepper(valores: Mapping[str, str]) -> str:
    """So o `kid`, que fica em claro em cada linha da `contacts`; a chave nao sai daqui.

    A forma confere-se **antes** de partir o valor: um sem `:` saia inteiro para a
    linha de comandos, e o *placeholder* ficava registado como versao actual.
    """
    sys.path.insert(0, str(RAIZ / "tools"))
    from env_dev import gerar

    nome = "KAMBA_SECRET_PEPPER_CONTACT_HMAC"
    valor = valores.get(nome, "")
    if gerar.VERSIONADA[1](valor) is not None:
        raise Recusa(f"{nome} nao tem a forma <kid>:<base64>: gere o .env com tools/env_dev/gerar.py")
    return valor.partition(":")[0]


def semear(pilha: Pilha, espera: float) -> dict:
    recusas_do_anfitriao(pilha)
    pilha.na_base("--dentro", "semear", "--kid", kid_do_pepper(pilha.valores))
    credencial = credencial_do_canal(pilha)
    contagens = pilha.na_base("--dentro", "indice", "--espera", str(espera), tempo=espera + 300)
    return {
        "tenant_id": TENANT, "channel_id": CANAL, "phone_number_id": PHONE_NUMBER_ID, "waba_id": WABA_ID,
        "conta_id": CONTA, "confirmador_contact_id": CONFIRMADOR, "onboarding_id": CASO,
        "skus": [sku for sku, _, _ in OFERTAS], "credencial": credencial, "contagens": contagens,
    }


def _valores(env: Path) -> dict[str, str]:
    sys.path.insert(0, str(RAIZ / "tools"))
    from env_dev import gerar

    try:
        lidos = gerar.ler(env.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, gerar.ConfiguracaoInvalida) as erro:
        raise Recusa(f"{env.name} nao se le ({type(erro).__name__}): gere-o com tools/env_dev/gerar.py") from None
    # O ambiente do processo manda, como no compose.
    return {n: os.environ.get(n, lidos.get(n, "")) for n in {*lidos, "KAMBA_ENV"}}


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="semente_dev", description="A semente da pilha de dev (KAM-266)")
    analisador.add_argument("--env", type=Path, default=RAIZ / ".env", help="o .env da pilha")
    analisador.add_argument("--projecto", default=None, help="o nome de projecto do compose, se nao for o de omissao")
    analisador.add_argument("--espera", type=float, default=180, help="segundos a espera do indice")
    analisador.add_argument("--kid", default="", help=argparse.SUPPRESS)
    analisador.add_argument("--dentro", choices=("semear", "indice"), default=None, help=argparse.SUPPRESS)
    argumentos = analisador.parse_args(argv)
    try:
        if argumentos.dentro:
            print(json.dumps(dentro(argumentos.dentro, argumentos.espera, argumentos.kid)))
        else:
            env = argumentos.env.resolve()
            pilha = Pilha(env, _valores(env), argumentos.projecto)
            print(json.dumps(semear(pilha, argumentos.espera), indent=2))
    except Recusa as erro:
        print(f"semente_dev: {erro}", file=sys.stderr)
        return 2
    except Falha as erro:
        print(f"semente_dev: {erro}", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired:
        print("semente_dev: o docker nao respondeu a tempo", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
