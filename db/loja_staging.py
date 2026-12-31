"""A loja ficticia de `staging`, no cluster: canal, credencial e catalogo (KAM-276).

    python db/loja_staging.py --kubeconfig F --contexto C --env-file E semear [--sem-activar] [--telefone-da-lista N]
    python db/loja_staging.py ... conta-proxypay
    python db/loja_staging.py ... conta-manual
    python db/loja_staging.py ... dono [--contacto CONTACT_ID]
    python db/loja_staging.py ... nif
    python db/loja_staging.py ... verificar
    python db/loja_staging.py ... contar
    python db/loja_staging.py ... limpar --destruir-volumes

E outro comando que nao a semente de `dev` (`db/semente_dev.py`), que fica como esta.
Antes de abrir uma ligacao, e antes de pedir o que quer que seja ao cluster alem
de que ambiente ele e, **duas travas independentes**, e a primeira que falha
recusa com 2 e nomeia o ambiente:

    1  os valores: `KAMBA_ENV=staging` e a marca `KAMBA_DADOS_DA_LOJA=ficticios`,
       pelo `exigir_marca` do KAM-274 (ADR-L013 (a) e (b)); `prod` e `dev` recusam
    2  o cluster: `kube-system/kamba-ambiente` diz `staging` (KAM-271), lido pelo
       mesmo `exigir_cluster_de_staging` do `aplicar` (KAM-272), num `--kubeconfig`
       proprio e nunca o desta maquina

Uma variavel errada nao passa a segunda, e um cluster errado nao passa a primeira.

**O passo de dentro (`--dentro`) nao e uma porta.** So corre em `python -c`, que e
como o anfitriao o manda ao cluster, e num Pod (`KUBERNETES_SERVICE_HOST`, que o
kubelet poe e nenhum compose): `python db/loja_staging.py --dentro ...` recusa, em
qualquer imagem que traga este ficheiro (a da base copia `db/*.py`). La dentro confere
outra vez o ambiente e a marca que o anfitriao leu dos valores.

**O que cada passo faz.** `semear`: as linhas da loja, cada uma pelo papel que a
escreve; o *tenant* chega a `ativo` pelo `advance_case`; as ofertas publicam-se
pelas rotas do COM, com o *screening* real (KAM-275) e nenhuma revisao humana
inventada; espera pelo indice, que se enche pelos eventos. `verificar`: o
`clienteDaGraphPorCanal` do consumidor em execucao abre a credencial. `contar`: as
linhas da loja, por tabela. `limpar`: destroi os volumes da base, da fila e do armazenamento (ADR-L013 (b3), opcao i).
`conta-proxypay` (KAM-278, ADR-L013 (q), opcao A): a conta da loja no ProxyPay, ja em
`teste_sandbox_ok` e **antes** da activacao (depois dela, uma conta nova e um sinal de
T&S). O *token* do *webhook* gera-o o `segredos` no Secret do no (`gerados` da
configuracao do k3s), e o passo le-o de la; a chave da *sandbox* e de terceiros, e entra
pelo mesmo `segredos`. Nenhum dos dois passa por esta maquina nem se imprime.
`conta-manual` (KAM-318): a conta do `ManualProvider`, tambem antes da activacao, com as
instrucoes ao cliente de `KAMBA_LOJA_MANUAL_INSTRUCOES` nos valores (nunca versionadas).
`dono` (KAM-318, decisao 5 do fundador): lista quem escreveu a loja por WhatsApp nos ultimos
15 min (o `contact_id`, a hora e o texto, sem telefone) e promove a dono e a confirmador o
`--contacto` escolhido, ou o unico.

**O telefone com que se entra no painel** (KAM-498). O caso nasce com um telefone inventado, e o
`semear` troca-o no fim por um da lista autorizada dos SMS (`sms_destinos_autorizados`). Quem le a
lista e cifra e o `onboarding-web` em execucao, com o codigo e as chaves dele: daqui ve-se quantos
numeros ha, e nunca um. Com mais do que um, escolhe-se pela posicao (`--telefone-da-lista 2`), que
e tambem o que impede dar um numero de fora. Um telefone verdadeiro que ja la esteja fica. A troca
so se faz depois de o `tenant.provisioned` estar tratado: o consumidor `dono` le o mesmo telefone,
e com um verdadeiro passava a ser ele o dono da conversa.

**O NIF do caso** (KAM-618) nasce tambem inventado, e o `nif` troca-o por um ficticio que o painel cifra: com um que nao
abre, as chaves do registo nao se podem trocar em `staging`.

**As atestacoes** (ADR-L013 (a), opcao B, decisao do fundador de 2026-12-01) levam o
actor `sistema:loja-staging` e a evidencia `loja-staging:adr-l013-a`. A unica com
origem humana e a da categoria, `electronica`, que e a resposta do fundador. Os
produtos passam pelo *screening* real: sem modelo ficam `condicional`, e o comando
para aqui em vez de escrever uma revisao que nao houve.

**Idempotente.** Os identificadores sao constantes deste ficheiro e cada linha so
se insere se faltar. O stock so se declara ou sobe (KAM-277, 5A): uma corrida
repoe o disponivel no alvo sem libertar reserva nenhuma.

**A saida leva identificadores internos e contagens.** Nem *token*, nem
criptograma, nem senha, nem telefone, nem o identificador do numero ou da conta da
Meta, que chegam pelos valores (`KAMBA_LOJA_PHONE_NUMBER_ID`, `KAMBA_LOJA_WABA_ID`).

**Os segredos estao no no** (KAM-294). O `--env-file` leva so o que nao e segredo: o
ambiente, a marca e os identificadores da Meta. As senhas dos papeis, o token interno
do COM e o pepper le-os cada trabalho da base do Secret do no, pelo mesmo molde do
`aplicar`; do pepper, so o `kid`.

**O *token* do canal nao passa por aqui** (KAM-296). Entra pelo `segredos` do no, que o le
em claro do ambiente de la (`LOJA_TOKEN_DO_CANAL`, pela porta do Doppler) e o cifra dentro
do consumidor em execucao, com a KEK dele, para o `TENANT` desta loja; no Secret do no fica
so o criptograma, sob `KAMBA_SECRET_META_CLIENT_TOKEN__STAGING` (os `cifrados` de
`infra/k3s/staging/configuracao.yaml`). O antigo subcomando `credencial`, que lia a KEK dos
valores desta maquina e escrevia no `--env-file`, so diz isto e sai com 2.

Codigo de saida: 0 feito, 1 alguma coisa nao ficou como devia, 2 recusa.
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
from pathlib import Path
from typing import Any, ContextManager

AMBIENTE = "staging"
#: A marca de dados ficticios do KAM-274 (ADR-L013 (b4)), com o unico valor.
VARIAVEL_DA_MARCA = "KAMBA_DADOS_DA_LOJA"
MARCA = "ficticios"
ANFITRIAO_DA_BASE = "postgres"
COM = "http://com:3002"

# --------------------------------------------------------------- os valores
#
# Fixos e obviamente sinteticos. O UUID do tenant liga-se ao criptograma do
# *token*, e por isso nao muda entre corridas. Uma loja so, e nunca uma segunda.

TENANT = "00000000-0000-4000-8000-000000276001"
CANAL = "00000000-0000-4000-8000-000000276002"
CASO = "00000000-0000-4000-8000-000000276003"
DONO = "00000000-0000-4000-8000-000000276005"
KYC = "00000000-0000-4000-8000-000000276006"
DECISAO_DA_CATEGORIA = "00000000-0000-4000-8000-000000276007"
SIGNATARIO = "00000000-0000-4000-8000-000000276008"
DESAFIO_OTP = "00000000-0000-4000-8000-000000276009"
#: O controlo da verificacao: outro tenant nao abre o mesmo canal.
OUTRO_TENANT = "00000000-0000-4000-8000-0000002760ff"
#: KAM-278: a conta da loja no ProxyPay.
CONTA_PROXYPAY = "00000000-0000-4000-8000-000000278001"
#: KAM-318: a conta manual. As instrucoes (o IBAN do dono) vem dos valores, nunca daqui.
CONTA_MANUAL = "00000000-0000-4000-8000-000000318001"
VARIAVEL_DAS_INSTRUCOES = "KAMBA_LOJA_MANUAL_INSTRUCOES"
#: O passo `dono` procura quem escreveu a loja neste intervalo, e mostra este tanto do texto.
JANELA_DO_DONO_MIN = 15
TEXTO_DO_RECENTE = 80
VARIAVEL_DO_CONTACTO = "KAMBA_LOJA_CONTACTO_DO_DONO"

#: A instancia fixa da credencial: o compose so passa nomes que la estao, e o
#: nome da variavel deriva da referencia (`env.ts`).
REF_DO_CANAL = "meta_client_token/STAGING"
VARIAVEL_DO_CANAL = "KAMBA_SECRET_META_CLIENT_TOKEN__STAGING"
#: Os identificadores da Meta. Nao se versionam nem se imprimem.
#: KAM-278: a chave da *sandbox*, pela `credenciais_ref` da conta; o servico `pay` le-a.
REF_DA_CHAVE_PROXYPAY = "proxypay_api_key"
VARIAVEL_DA_CHAVE_PROXYPAY = "KAMBA_SECRET_" + "PROXYPAY_API_KEY"
#: O *token* do *webhook*, para o endereco do callback no portal do facilitador. Nenhum
#: servico o le do ambiente (resolve-se pela base): gera-o o no, no Secret dele, e quem
#: configura o portal le-o la. Por isso nao tem o prefixo dos segredos que o cofre entrega.
VARIAVEL_DO_WEBHOOK = "KAMBA_LOJA_PROXYPAY_WEBHOOK"
#: A entidade da conta de *sandbox*: vem dos valores, quando houver chaves, e nunca daqui.
VARIAVEL_DA_ENTIDADE = "KAMBA_LOJA_PROXYPAY_ENTIDADE"
_ENTIDADE = re.compile(r"[0-9]{1,10}")

VARIAVEL_DO_NUMERO = "KAMBA_LOJA_PHONE_NUMBER_ID"
VARIAVEL_DA_CONTA_META = "KAMBA_LOJA_WABA_ID"
_IDENTIFICADOR_DA_META = re.compile(r"[0-9]{6,20}")

ACTOR = "sistema:loja-staging"
EVIDENCIA = "loja-staging:adr-l013-a"
#: A decisao da categoria e a do fundador (ADR-L013 (a), opcao B).
REGRA_DA_CATEGORIA = "fundador_adr_l013_a"
VERSAO_DA_DECISAO = "1.0.0+fundador.20261201"
#: A versao da configuracao do KAM-096 (`packages/core-ts/src/confianca/config.ts`).
VERSAO_DA_CONFIANCA = "2026-11-16.1"
TECTO_DO_NIVEL_ZERO = 5_000_000

NOME_DA_LOJA = "Loja de Ensaio de Staging"
#: Da lista permitida da politica (ADR-L013 (a)); a `mercearia` da semente de dev
#: da `condicional` sem consultar o modelo.
CATEGORIA = "electronica"

#: Os limites do plano `free` do `registry/plans.yaml`, como na semente de dev; o
#: ensaio confronta-os, e confere que ficam acima do cesto de ensaio.
LIMITES = {
    "msgs_ai_mes": 1000,
    "valor_max_pedido_minor": 5_000_000,
    "manual_max_minor": 5_000_000,
    "manual_dupla_acima_minor": 2_000_000,
    "manual_daily_max_minor": 20_000_000,
    "manual_max_por_contacto_24h": 2,
}

#: (sku, nome, preco em centimos de Kz). Todas `garantido`: a loja nao tem ofertas
#: que pecam a confirmacao do dono (KAM-277, 8A). Nomes sem algarismos: um nome com
#: preco e recusado pelo renderizador do AGR.
OFERTAS = (
    ("stg-cabo", "Cabo USB tipo C", 250_000),
    ("stg-carregador", "Carregador de parede", 600_000),
    ("stg-auriculares", "Auriculares com fio", 900_000),
    # KAM-356: seis da mesma familia, para que uma pesquisa passe das cinco ofertas e mostre
    # «Ver mais» (semeadas com a aprovacao do fundador de 2026-12-22). Nao sao capas: a
    # jornada do prazo do G2 pergunta por capas e espera a loja sem elas.
    ("stg-pelicula-vidro", "Película de vidro temperado", 100_000),
    ("stg-pelicula-mate", "Película mate antirreflexo", 100_000),
    ("stg-pelicula-privacidade", "Película de privacidade", 100_000),
    ("stg-pelicula-hidrogel", "Película de hidrogel", 100_000),
    ("stg-pelicula-tablet", "Película para tablet", 100_000),
    ("stg-pelicula-relogio", "Película para relógio", 100_000),
)
STOCK_MODO = "garantido"
#: O disponivel que cada corrida repoe, subindo a quantidade e nunca a baixando.
STOCK = 20
#: O cesto de ensaio do KAM-281: ate tantas unidades de cada oferta numa encomenda.
#: O tecto manual vale para todos os pedidos (`create_order.ts`), e o de confianca
#: (`0065`) tambem: os dois ficam acima dele (o ensaio confere).
CESTO_DE_ENSAIO = 2

CAMINHO_DO_CASO = (
    "otp_enviado", "otp_confirmado", "aprovar", "saga_iniciada", "saga_concluida",
    "es_concluido", "catalogo_minimo", "activar",
)
#: A fase em que o caso fica sem o `activar` (revisao `0058`).
FASE_ANTES_DE_ACTIVAR = "aguarda_teste"
GATES = ("meta_es", "meta_pagamento", "catalogo_minimo", "consentimento", "dpa", "e2e")
DOCUMENTOS = ("dpa", "privacidade", "subprocessadores", "tos")

#: O texto do aviso de consentimento, `transacao` v1 (KAM-329). Aprovado pelo fundador a
#: 2026-12-10 («Aprovo assim»); tres frases ficam a confirmar por parecer (A-01, A-02,
#: A-08). Sem ele o `ConsentGate` falha fechado e a loja fica muda: a decisao de
#: 2026-12-10 (opcao C) semeia-o **so em staging**, e nenhuma migracao o leva a prod.
#: Aqui e nao num ficheiro a parte: o passo de dentro so tem os `db/*.py` da imagem.
TEXTO_DO_CONSENTIMENTO = (
    'Olá! Está a falar com o assistente automático de {loja}. É um programa de inteligência artificial, não uma pessoa, e funciona na plataforma KAMBÁ.\n'
    '\n'
    'Para responder às suas perguntas e tratar das suas encomendas e pagamentos, usamos o seu número ou identificador do WhatsApp, as mensagens que nos envia e os dados dos seus pedidos. Quem os vê: {loja}, a KAMBÁ, que presta este serviço à loja, e os fornecedores técnicos de que ele precisa, como o WhatsApp e o serviço de inteligência artificial, alguns fora de Angola.\n'
    '\n'
    'Não lhe enviamos promoções sem o seu pedido. Pode pedir para ver, corrigir ou apagar os seus dados, e escrever PARAR em qualquer momento.\n'
    '\n'
    'Toque em Continuar para seguir com o assistente, ou em Falar com a loja para ser atendido por uma pessoa.'
)
VERSAO_DO_CONSENTIMENTO = "1"

#: O que a loja guarda, a tabela e o papel que a conta. Os contactos contam os de
#: quem escreveu a loja; nenhum dado deles sai, so o numero de linhas.
CONTADAS = {
    "platform.contract_document": "batch",
    "platform.consent_texts": "batch",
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
    "platform.contacts": "identity",
    "platform.offer_terms": "app",
    "idx.search_doc": "app",
}
GLOBAIS = ("platform.contract_document", "platform.consent_texts", "platform.hmac_key_versions")

#: A limpeza nao corre com uma referencia ainda pagavel: sem a base, o pagamento
#: dela ficava sem stock e sem registo. *Proposta*: a folga calibra-se no KAM-281.
FOLGA_DA_REFERENCIA_H = 2
#: Os estados de onde a base ainda leva a `paga` (`next_state`, revisao `0029`): os
#: activos, e a `expirada`, pelo pagamento tardio.
ESTADOS_PAGAVEIS = ("iniciada", "emitida", "aguarda_cliente", "pendente_confirmacao", "expirada")


class Recusa(RuntimeError):
    """Uma trava, ou configuracao em falta. Saida 2. Nunca leva um valor."""


class Falha(RuntimeError):
    """A loja nao ficou como devia. Saida 1."""


#: `como(papel)` da um cursor com o papel e o contexto do tenant, e confirma ao sair.
Como = Callable[[str], ContextManager[Any]]


# ------------------------------------------------------- a trava de dentro


def exigir_dentro(ambiente: Mapping[str, str]) -> None:
    """Dentro do cluster: o ambiente e a marca outra vez, e a base da pilha.

    O `exigir_marca` nao esta na imagem da base, e esta copia so recusa: os valores
    chegam do anfitriao, que ja passou pelo de la.
    """
    valor = ambiente.get("KAMBA_ENV", "")
    if valor != AMBIENTE:
        raise Recusa(f"KAMBA_ENV={valor or '(nao definida)'}: a loja so se semeia em `{AMBIENTE}`")
    if ambiente.get(VARIAVEL_DA_MARCA) != MARCA:
        raise Recusa(f"{VARIAVEL_DA_MARCA} nao e `{MARCA}` (KAM-274)")
    if ambiente.get("KAMBA_DB_HOST", "") != ANFITRIAO_DA_BASE:
        raise Recusa(f"KAMBA_DB_HOST nao e o da pilha ({ANFITRIAO_DA_BASE})")
    if not ambiente.get("KUBERNETES_SERVICE_HOST"):
        raise Recusa("o passo de dentro so corre num Pod do cluster: use o comando no anfitriao")


def identificadores_da_meta(ambiente: Mapping[str, str]) -> tuple[str, str]:
    """O numero e a conta da Meta. Recusa pelo nome, e nunca mostra o valor."""
    lidos = []
    for nome in (VARIAVEL_DO_NUMERO, VARIAVEL_DA_CONTA_META):
        valor = ambiente.get(nome, "")
        if not _IDENTIFICADOR_DA_META.fullmatch(valor):
            raise Recusa(f"{nome} nao esta definida ou nao e um identificador da Meta")
        lidos.append(valor)
    return lidos[0], lidos[1]


# ----------------------------------------------------------------- a base


def _octetos(texto: str) -> bytes:
    """32 octetos inventados, com a forma de um HMAC. Nao sao o de dado nenhum."""
    return hashlib.sha256(f"loja-staging/{texto}".encode()).digest()


#: O telefone com que o caso nasce: um octeto que nao abre e um HMAC que nao e de numero nenhum.
TELEFONE_INVENTADO = (b"\x00", _octetos("telefone"))
#: O mesmo, para o NIF.
NIF_INVENTADO = (b"\x00", _octetos("nif"))


def semear_base(como: Como, kid: str, numero: str, conta_meta: str, activar: bool = True) -> None:
    """As linhas da loja, cada uma pelo papel que a escreve. So insere o que falta.

    As mesmas que a semente de dev mede como necessarias (KAM-266), menos a conta de
    pagamento e o confirmador, que sao do KAM-278. Com `activar=False` o caso para em
    `aguarda_teste`: a conta do KAM-278 nasce antes da activacao, sem sinal de T&S
    (ADR-L013 (q), opcao A), e a corrida seguinte activa.
    """
    with como("identity") as c:
        c.execute(
            "INSERT INTO platform.hmac_key_versions (kid, estado) SELECT %s, 'actual' "
            " WHERE NOT EXISTS (SELECT 1 FROM platform.hmac_key_versions WHERE estado = 'actual')",
            (kid,),
        )
        c.execute("SELECT kid FROM platform.hmac_key_versions WHERE estado = 'actual'")
        if c.fetchone()[0] != kid:
            raise Falha(
                "a base tem outra versao actual da chave de pesquisa do contacto: os valores nao "
                "sao os desta base, e nenhum contacto se resolve"
            )
    with como("batch") as c:
        for tipo in DOCUMENTOS:
            conteudo = f"Documento de ensaio de staging ({tipo}). [A CONFIRMAR POR PARECER]\n"
            c.execute(
                "INSERT INTO platform.contract_document (tipo, versao, sha256, conteudo, vigente_desde) "
                "SELECT %s, '0.0.1', sha256(convert_to(%s, 'UTF8')), %s, now() "
                " WHERE NOT EXISTS (SELECT 1 FROM platform.contract_document "
                "                    WHERE tipo = %s AND vigente_desde <= now())",
                (tipo, conteudo, conteudo, tipo),
            )
        # KAM-329: o texto do aviso, se ainda nao ha nenhum vigente para `transacao`.
        c.execute(
            "INSERT INTO platform.consent_texts (version, purpose, texto, hash, vigente_desde) "
            "SELECT %s, 'transacao', %s, sha256(convert_to(%s, 'UTF8')), now() "
            " WHERE NOT EXISTS (SELECT 1 FROM platform.consent_texts "
            "                    WHERE purpose = 'transacao' AND vigente_desde <= now())",
            (VERSAO_DO_CONSENTIMENTO, TEXTO_DO_CONSENTIMENTO, TEXTO_DO_CONSENTIMENTO),
        )
        c.execute(
            "INSERT INTO platform.tenants (id, tipo, nome) "
            "VALUES (%s, 'pme', %s) ON CONFLICT (id) DO NOTHING",
            (TENANT, NOME_DA_LOJA),
        )
    with como("app") as c:
        c.execute(
            "INSERT INTO platform.onboarding_case (id, tenant_id, origem, nome_negocio, "
            " categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac) "
            "VALUES (%s, %s, 'convite', %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
            (CASO, TENANT, NOME_DA_LOJA, CATEGORIA, *NIF_INVENTADO, *TELEFONE_INVENTADO),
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
        # O dono ficticio, sem telefone: e o actor da publicacao, e mais nada.
        c.execute(
            "INSERT INTO platform.contacts (contact_id, tenant_id) VALUES (%s, %s) "
            "ON CONFLICT (contact_id) DO NOTHING",
            (DONO, TENANT),
        )
    with como("batch") as c:
        c.execute(
            "INSERT INTO platform.kyc_check (id, onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, "
            " resultado, versao_regras) VALUES (%s, %s, %s, 'bi', %s, %s, 'k1_ok', '1.0.0') "
            "ON CONFLICT (id) DO NOTHING",
            (KYC, CASO, TENANT, f"t/{TENANT}/kyc_documento/loja-staging", _octetos("kyc")),
        )
        # A unica origem humana: a do fundador, que decidiu a categoria por escrito.
        c.execute(
            "INSERT INTO platform.screening_decision (id, tenant_id, onboarding_id, sujeito_tipo, "
            " sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256) "
            "VALUES (%s, %s, %s, 'categoria', %s, 'permitida', ARRAY[%s], %s, 'humano', %s) "
            "ON CONFLICT (id) DO NOTHING",
            (DECISAO_DA_CATEGORIA, TENANT, CASO, CATEGORIA, REGRA_DA_CATEGORIA, VERSAO_DA_DECISAO,
             _octetos("categoria")),
        )
        c.execute(
            "INSERT INTO platform.tenant_channels (id, tenant_id, waba_id, phone_number_id, "
            " channel_mode, vertical, origem, estado, token_ref) "
            "VALUES (%s, %s, %s, %s, 'cloud_only', 'vendedor', 'pme', 'ativo', %s) "
            "ON CONFLICT (id) DO NOTHING",
            (CANAL, TENANT, conta_meta, numero, REF_DO_CANAL),
        )
        c.execute(
            "INSERT INTO platform.entitlements (tenant_id, modulo, limites, ativo) "
            "VALUES (%s, 'vendedor', %s::jsonb, true) ON CONFLICT (tenant_id, modulo) DO NOTHING",
            (TENANT, json.dumps(LIMITES)),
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
            for evento in CAMINHO_DO_CASO[:-1]:
                c.execute("SELECT platform.advance_case(%s, %s, %s)", (CASO, evento, ACTOR))
        c.execute("SELECT fase FROM platform.onboarding_case WHERE id = %s", (CASO,))
        if activar and c.fetchone()[0] == FASE_ANTES_DE_ACTIVAR:
            # O *gate* de go-live (KAM-069, criterio 8) antes de o caso passar a
            # `ativo`: o consumidor em runtime que o KAM-371 (opcao A do fundador)
            # ligou a esta transicao. Le o estado do tenant (destinos, DPA; o mapa
            # de tratamentos nao vive numa coluna — fica `None`). Em `staging` as
            # faltas sao avisos e o caso avanca; em `prod` levantaria `GoLiveNegado`
            # aqui, antes do `advance_case` (ADR-L017).
            from kamba_core.destinos.dbapi import avisos_de_go_live
            for aviso in avisos_de_go_live(c, AMBIENTE, TENANT):
                print(f"loja_staging: aviso de go-live: {aviso}", file=sys.stderr)
            c.execute("SELECT platform.advance_case(%s, %s, %s)", (CASO, CAMINHO_DO_CASO[-1], ACTOR))
        c.execute(
            "INSERT INTO platform.trust_level (tenant_id, nivel, tecto_pedido_minor, motivo, actor, "
            " versao_config) VALUES (%s, 0, %s, 'k1_completo', %s, %s) ON CONFLICT (tenant_id) DO NOTHING",
            (TENANT, TECTO_DO_NIVEL_ZERO, ACTOR, VERSAO_DA_CONFIANCA),
        )


def provisionamento_por_tratar(como: Como) -> bool:
    """O consumidor `dono` ainda pode ler o telefone do caso? (KAM-498)

    Com dono, nao: a `definir_dono` recusa trocar o que la esta. Sem ele, espera-se que o
    `tenant.provisioned` acabe na fila de mortos, que e onde o telefone inventado o leva. Uma entrada
    `reprocessada` ainda volta ao consumidor, e nao conta.
    """
    with como("batch") as c:
        c.execute(
            "SELECT t.owner_contact_id IS NULL AND NOT EXISTS ("
            "   SELECT 1 FROM platform.events_dlq d "
            "    WHERE d.consumer = 'dono' AND d.tenant_id = t.id AND d.tipo = 'tenant.provisioned' "
            "      AND d.estado IN ('aberta', 'descartada')) "
            "  FROM platform.tenants t WHERE t.id = %s",
            (TENANT,),
        )
        linha = c.fetchone()
        return linha is not None and linha[0]


def fechar_o_provisionamento(como: Como) -> None:
    """Descarta as entradas abertas do `tenant.provisioned` desta loja, antes de o telefone mudar.

    Uma aberta reprocessa-se (`docs/runbooks/evento-na-fila-de-mortos.md`), e com o telefone ja
    verdadeiro o consumidor punha-o como dono. O dono desta loja escolhe-se com o comando `dono`.
    """
    import dlq

    with como("batch") as c:
        c.execute(
            "SELECT id FROM platform.events_dlq WHERE consumer = 'dono' AND tenant_id = %s "
            "   AND tipo = 'tenant.provisioned' AND estado = 'aberta'",
            (TENANT,),
        )
        for (entrada,) in c.fetchall():
            dlq.descartar(c, entrada, ACTOR)


#: O telefone inventado falha seis vezes antes da fila de mortos, e a escada do consumidor (`ESCADA_DO_CONSUMIDOR`,
#: em `packages/core-ts/src/eventos/consumo.ts`) soma 756 s: a espera do `semear` por omissao nao chegava.
ESPERA_DO_PROVISIONAMENTO = 900


def trocar_telefone(como: Como, cifra: str, hmac: str, espera: float) -> dict:
    """KAM-498: o telefone inventado do caso passa ao que o `onboarding-web` cifrou.

    Como `kamba_migrator`, o dono da tabela: nenhum papel de servico muda estas duas colunas (a
    `0043` so as da no `INSERT`), e e assim que tem de ficar. So troca o inventado, e na propria
    escrita: um telefone verdadeiro, posto por outra corrida ou a mao, fica como esta.
    """
    try:
        novo = (bytes.fromhex(cifra), bytes.fromhex(hmac))
    except ValueError:
        novo = (b"", b"")
    if len(novo[0]) <= 1 or len(novo[1]) != 32:
        raise Recusa("o telefone cifrado nao chegou ao passo")
    limite = time.monotonic() + espera
    while provisionamento_por_tratar(como):
        if time.monotonic() >= limite:
            raise Falha(
                "o consumidor `dono` ainda nao tratou o `tenant.provisioned`: com o telefone verdadeiro, o dono da "
                "conversa passava a ser ele. A loja ficou semeada, sem telefone de entrada: repita o `semear`"
            )
        time.sleep(2)
    fechar_o_provisionamento(como)
    with como("migrator") as c:
        c.execute(
            "UPDATE platform.onboarding_case SET phone_enc = %s, phone_hmac = %s "
            " WHERE id = %s AND tenant_id = %s AND phone_enc = %s AND phone_hmac = %s",
            (*novo, CASO, TENANT, *TELEFONE_INVENTADO),
        )
        return {"trocado": c.rowcount == 1}


def trocar_nif(como: Como, cifra: str, hmac: str) -> dict:
    """KAM-618: o NIF inventado passa ao ficticio que o `onboarding-web` cifrou. So troca o inventado, na propria escrita."""
    try:
        novo = (bytes.fromhex(cifra), bytes.fromhex(hmac))
    except ValueError:
        novo = (b"", b"")
    if len(novo[0]) <= 1 or len(novo[1]) != 32:
        raise Recusa("o NIF cifrado nao chegou ao passo")
    with como("migrator") as c:
        c.execute(
            "UPDATE platform.onboarding_case SET nif_enc = %s, nif_hmac = %s "
            " WHERE id = %s AND tenant_id = %s AND nif_enc = %s AND nif_hmac = %s",
            (*novo, CASO, TENANT, *NIF_INVENTADO),
        )
        return {"trocado": c.rowcount == 1}


def criar_conta_proxypay(como: Como, entidade: str | None, token: str) -> dict:
    """KAM-278: a conta da loja no ProxyPay, em `teste_sandbox_ok`, antes da activacao.

    Como `kamba_batch`, o unico papel que insere contas (`0027`). A linha (q) do
    ADR-L013, opcao A: e uma atestacao, sem contrato e sem pagamento real, e so
    numa loja que ainda nao activou — depois, o *trigger* da `0067` grava um sinal
    de mudanca de conta, e o comando recusa em vez de o provocar.

    O *token* do *webhook* e o do Secret do no, que o molde do passo le: **nao volta pela
    saida**, que fica no registo do `Job`. Uma conta que ja existe com outro *token* (o de
    antes do Secret, ou um Secret refeito) passa ao do Secret: um *token* que ninguem
    conhece nao serve o portal do facilitador. Com o mesmo, repetir nao muda nada.
    """
    if len(token) < 32:
        raise Recusa("o token do webhook nao chegou ao passo")
    if entidade is not None and not _ENTIDADE.fullmatch(entidade):
        raise Recusa(f"{VARIAVEL_DA_ENTIDADE} nao e um numero de entidade")
    with como("batch") as c:
        c.execute("SELECT estado FROM platform.payment_accounts WHERE id = %s", (CONTA_PROXYPAY,))
        existente = c.fetchone()
        if existente is not None:
            c.execute("UPDATE platform.payment_accounts SET webhook_token = %s "
                      " WHERE id = %s AND webhook_token IS DISTINCT FROM %s", (token, CONTA_PROXYPAY, token))
            rodado = c.rowcount == 1
            return {"conta_id": CONTA_PROXYPAY, "estado": existente[0], "criada": False, "token_rodado": rodado}
        c.execute("SELECT fase FROM platform.onboarding_case WHERE id = %s", (CASO,))
        fase = c.fetchone()
        if fase is None or fase[0] != FASE_ANTES_DE_ACTIVAR:
            raise Recusa(
                "a conta nasce antes da activacao (ADR-L013 (q), opcao A): corra `semear --sem-activar`, "
                "depois este comando, e so entao `semear`"
            )
        c.execute(
            "INSERT INTO platform.payment_accounts (id, beneficiary_kind, tenant_id, provider, entidade, "
            " credenciais_ref, webhook_token, liquidacao_destino, estado) "
            "VALUES (%s, 'pme', %s, 'proxypay_rps', %s, %s, %s, 'conta_pme_fora_plataforma', 'teste_sandbox_ok')",
            (CONTA_PROXYPAY, TENANT, entidade, REF_DA_CHAVE_PROXYPAY, token),
        )
    return {"conta_id": CONTA_PROXYPAY, "estado": "teste_sandbox_ok", "criada": True, "token_rodado": False}


def criar_conta_manual(como: Como, instrucoes: str) -> dict:
    """KAM-318: a conta manual da loja (o `ManualProvider`), para a demo sem ProxyPay.

    Antes da activacao, pela razao da `criar_conta_proxypay` (o sinal da `0067`). As
    instrucoes (para onde o cliente transfere) chegam pelos valores e nunca do
    repositorio. Uma conta que ja existe **nao** muda de instrucoes: depois da activacao
    seria uma mudanca de conta, e um sinal de T&S; a saida diz so se sao as mesmas.
    """
    instrucoes = instrucoes.strip()
    if not instrucoes:
        raise Recusa(f"{VARIAVEL_DAS_INSTRUCOES} esta vazia: o cliente nao saberia para onde pagar")
    with como("batch") as c:
        c.execute("SELECT estado, manual_instrucoes = %s FROM platform.payment_accounts WHERE id = %s",
                  (instrucoes, CONTA_MANUAL))
        existente = c.fetchone()
        if existente is not None:
            return {"conta_id": CONTA_MANUAL, "estado": existente[0], "criada": False,
                    "instrucoes_iguais": bool(existente[1])}
        c.execute("SELECT fase FROM platform.onboarding_case WHERE id = %s", (CASO,))
        fase = c.fetchone()
        if fase is None or fase[0] != FASE_ANTES_DE_ACTIVAR:
            raise Recusa(
                "a conta nasce antes da activacao (ADR-L013 (q), opcao A): corra `semear --sem-activar`, "
                "depois este comando, e so entao `semear`"
            )
        # O `webhook_token` e obrigatorio e a manual nao tem webhook: um valor que ninguem conhece.
        c.execute(
            "INSERT INTO platform.payment_accounts (id, beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado, manual_instrucoes) "
            "VALUES (%s, 'pme', %s, 'manual', gen_random_uuid()::text, 'conta_pme_fora_plataforma', 'ativo', %s)",
            (CONTA_MANUAL, TENANT, instrucoes),
        )
    return {"conta_id": CONTA_MANUAL, "estado": "ativo", "criada": True, "instrucoes_iguais": True}


def contactos_recentes(como: Como) -> list[dict]:
    """KAM-318: quem escreveu a loja por WhatsApp nos ultimos minutos, o mais recente primeiro.

    So o `contact_id`, a hora e o texto da ultima mensagem (decisao 5 do fundador,
    «hora da mensagem»): nenhum digito do telefone, e nada se decifra.
    """
    with como("app") as c:
        c.execute(
            "SELECT DISTINCT ON (m.contact_id) m.contact_id::text, m.criado_at, m.texto "
            "  FROM platform.agent_messages m "
            " WHERE m.tenant_id = %s AND m.canal = 'whatsapp' "
            "   AND m.criado_at > now() - make_interval(mins => %s) "
            " ORDER BY m.contact_id, m.criado_at DESC",
            (TENANT, JANELA_DO_DONO_MIN),
        )
        linhas = sorted(c.fetchall(), key=lambda x: x[1], reverse=True)
    # Nenhum algarismo do texto sai (achado 8 da revisao): um cliente pode ter escrito o telefone.
    return [{"contact_id": i, "hora": h.isoformat(), "texto": re.sub(r"[0-9]", "#", t[:TEXTO_DO_RECENTE])}
            for i, h, t in linhas]


def promover_dono(como: Como, contacto: str | None) -> dict:
    """KAM-318: o contacto que escreveu passa a dono e a confirmador dos pagamentos manuais.

    Escolhe-se da lista de `contactos_recentes`: o `contacto` dado, ou o unico. Sem
    escolha possivel devolve a lista e nao promove. Pela `definir_dono` com origem
    `provisionamento` (sem o bloqueio de 24 h da troca), como `kamba_identity`; uma loja
    que ja tem outro dono recusa, que trocar e a troca de telefone com OTP.
    """
    recentes = contactos_recentes(como)
    if contacto is None:
        if not recentes:
            raise Recusa(f"ninguem escreveu a loja nos ultimos {JANELA_DO_DONO_MIN} min: mande uma mensagem "
                         "do telefone do dono e corra outra vez")
        if len(recentes) > 1:
            return {"promovido": None, "recentes": recentes,
                    "seguinte": "escolha um com `dono --contacto <contact_id>`"}
        contacto = recentes[0]["contact_id"]
    elif contacto not in {r["contact_id"] for r in recentes}:
        raise Recusa(f"o contacto nao escreveu a loja nos ultimos {JANELA_DO_DONO_MIN} min")
    with como("identity") as c:
        c.execute("SELECT contact_id::text FROM platform.contacts WHERE tenant_id = %s AND papel = 'dono'",
                  (TENANT,))
        anterior = c.fetchone()
        if anterior is not None and anterior[0] != contacto:
            raise Recusa("a loja ja tem outro dono: trocar e a troca de telefone com OTP")
        c.execute("SELECT platform.definir_dono(%s, 'provisionamento', true)", (contacto,))
        c.fetchone()
    with como("batch") as c:
        c.execute(
            "INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel) VALUES (%s, %s, 'dono') "
            "ON CONFLICT (tenant_id, contact_id) DO NOTHING",
            (TENANT, contacto),
        )
    return {"promovido": contacto, "recentes": recentes}


def conferir_base(como: Como, numero: str, conta_meta: str) -> None:
    """O que um `ON CONFLICT` deixaria passar calado. Os nomes, nunca os valores.

    Um modulo desligado nao conta: a medicao do KAM-526 deixa la o `catalogo` assim.
    """
    with como("batch") as c:
        c.execute(
            "SELECT t.estado, ch.estado, ch.phone_number_id = %s, "
            "       ch.waba_id = %s, ch.token_ref, ch.vertical, "
            "       (SELECT jsonb_agg(jsonb_build_array(e.modulo, e.ativo, e.limites)) "
            "          FROM platform.entitlements e WHERE e.tenant_id = t.id AND e.ativo), "
            "       (SELECT l.tecto_pedido_minor >= %s FROM platform.trust_level l WHERE l.tenant_id = t.id) "
            "  FROM platform.tenants t JOIN platform.tenant_channels ch ON ch.tenant_id = t.id "
            " WHERE t.id = %s AND ch.id = %s",
            (numero, conta_meta, TECTO_DO_NIVEL_ZERO, TENANT, CANAL),
        )
        linha = c.fetchone()
    esperado = {
        "tenant": "ativo", "canal": "ativo", "phone_number_id": True, "waba_id": True,
        "token_ref": REF_DO_CANAL, "vertical": "vendedor", "entitlements": [["vendedor", True, LIMITES]],
        "confianca": True,
    }
    if linha is None:
        raise Falha("o tenant e o canal da loja nao existem")
    trocados = [n for (n, quer), tem in zip(esperado.items(), linha, strict=True) if tem != quer]
    if trocados:
        raise Falha("a base tem a loja com outro valor em: " + ", ".join(trocados))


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


def pagaveis(como: Como, folga_h: int = FOLGA_DA_REFERENCIA_H) -> int:
    """Cobrancas da loja que ainda se podem pagar: o prazo mais a folga nao passou."""
    with como("app") as c:
        c.execute(
            "SELECT count(*) FROM platform.payment_charges WHERE tenant_id = %s "
            "   AND estado = ANY(%s) AND valid_until + make_interval(hours => %s) > now()",
            (TENANT, list(ESTADOS_PAGAVEIS), folga_h),
        )
        return int(c.fetchone()[0])


# --------------------------------------------------------------- o catalogo


#: `chamar(rota, corpo)` fala com a API interna do COM e devolve `(estado, corpo)`.
Chamar = Callable[[str, dict], tuple[int, dict]]


def chamar_com(credencial: str, base: str = COM) -> Chamar:
    def chamar(rota: str, corpo: dict) -> tuple[int, dict]:
        pedido = urllib.request.Request(
            base + rota,
            data=json.dumps(
                {**corpo, "actor": {"kind": "dono", "id": DONO}, "trace_id": EVIDENCIA}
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
            with abrir(pedido, timeout=60) as resposta:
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
        raise Falha(f"{rota} {corpo.get('sku', corpo.get('sujeito_ref'))}: {estado} {resposta.get('erro', '')}")
    return resposta.get("valor") or {}


def semear_catalogo(como: Como, chamar: Chamar) -> None:
    """As ofertas, pelas rotas do COM, com o *screening* real. Nenhuma guarda se salta."""
    for sku, nome, preco in OFERTAS:
        with como("app") as c:
            c.execute(
                "SELECT estado, deleted_at IS NULL, nome, preco_tipo, preco_minor, categoria, stock_modo "
                "  FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s",
                (TENANT, sku),
            )
            linha = c.fetchone()
        if linha is None:
            _ok(chamar, "/internal/upsert-product-draft", {
                "sku": sku, "nome": nome, "preco_tipo": "fixo", "preco_minor": str(preco),
                "stock_modo": STOCK_MODO, "categoria": CATEGORIA,
            })
        elif linha[0] not in ("rascunho", "publicado") or list(linha[1:]) != [
            True, nome, "fixo", preco, CATEGORIA, STOCK_MODO,
        ]:
            raise Falha(f"a oferta {sku} foi mudada depois da loja, que nao a repoe (`limpar`)")
        # So este comando declara ou sobe a quantidade (KAM-277, 5A), com o papel de
        # lote, e nunca a baixa: o disponivel volta ao alvo sem libertar reserva
        # nenhuma, que com a referencia pagavel deixava pagar sem stock.
        with como("batch") as c:
            c.execute(
                "UPDATE platform.offer_terms SET stock_quantidade = stock_reservada + %s "
                " WHERE tenant_id = %s AND sku = %s "
                "   AND (stock_quantidade IS NULL OR stock_quantidade - stock_reservada < %s)",
                (STOCK, TENANT, sku, STOCK),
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
            if decisao.get("publicavel") is not True:
                # Sem revisao humana inventada (ADR-L013 (a), B): o produto fica por
                # publicar, e diz-se porque. Sem modelo (KAM-275) e `condicional`.
                raise Falha(
                    f"o screening nao publica {sku} ({decisao.get('decisao', 'sem decisao')}): "
                    "sem o modelo do KAM-275 os produtos ficam condicional"
                )
        _ok(chamar, "/internal/publish-product", {
            "sku": sku, "stock": STOCK,
            "confirmacao": {"actor_id": DONO, "em": datetime.now(timezone.utc).isoformat()},
        })


def por_indexar(como: Como) -> list[str]:
    """As ofertas publicadas sem linha visivel no indice. Uma combinacao nao a tem (KAM-389)."""
    with como("app") as c:
        c.execute(
            "SELECT o.sku FROM platform.offer_terms o "
            " WHERE o.tenant_id = %s AND o.estado = 'publicado' AND o.deleted_at IS NULL "
            "   AND o.variante_de IS NULL AND NOT EXISTS (SELECT 1 FROM idx.search_doc d WHERE d.tenant_id = o.tenant_id "
            "                      AND d.product_ref = o.sku AND d.visivel) ORDER BY o.sku",
            (TENANT,),
        )
        return [linha[0] for linha in c.fetchall()]


def esperar_indice(como: Como, espera: float) -> None:
    limite = time.monotonic() + espera
    while faltam := por_indexar(como):
        if time.monotonic() >= limite:
            raise Falha(f"o indice nao se encheu em {espera:.0f} s (faltam {', '.join(faltam)})")
        time.sleep(2)


# ---------------------------------------------------- dentro do contentor


@contextlib.contextmanager
def ligacoes() -> Iterator[Como]:
    """Uma ligacao por papel, aberta a primeira vez que se pede."""
    if Path("/app/db/ligacao.py").is_file() and "/app/db" not in sys.path:
        sys.path.insert(0, "/app/db")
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


PASSOS_DENTRO = ("semear", "semear-sem-activar", "indice", "contar", "pagaveis", "conta-proxypay",
                 "conta-manual", "dono", "telefone", "nif")


def dentro(passo: str, espera: float, kid: str, ambiente: Mapping[str, str] = os.environ) -> dict:
    exigir_dentro(ambiente)
    numero, conta_meta = ("", "")
    # O `kid` le-o o molde do Secret do no, e so ele (KAM-294): a chave nao chega ao ambiente.
    kid = kid or ambiente.get(VARIAVEL_DO_KID, "")
    if passo.startswith("semear"):
        numero, conta_meta = identificadores_da_meta(ambiente)
        if not ambiente.get("KAMBA_SECRET_COM_INTERNAL_TOKEN"):
            raise Recusa("KAMBA_SECRET_COM_INTERNAL_TOKEN nao esta definida")
        if not kid:
            raise Recusa("falta o kid da KAMBA_SECRET_PEPPER_CONTACT_HMAC")
    import pg8000.dbapi

    try:
        with ligacoes() as como:
            if passo == "semear-sem-activar":
                with como("batch") as c:
                    c.execute("SELECT pg_advisory_lock(hashtextextended('loja-staging', 0))")
                semear_base(como, kid, numero, conta_meta, activar=False)
            elif passo == "semear":
                # De sessao: duas corridas ao mesmo tempo fazem-se uma a seguir a outra.
                with como("batch") as c:
                    c.execute("SELECT pg_advisory_lock(hashtextextended('loja-staging', 0))")
                semear_base(como, kid, numero, conta_meta)
                conferir_base(como, numero, conta_meta)
                semear_catalogo(como, chamar_com(ambiente["KAMBA_SECRET_COM_INTERNAL_TOKEN"]))
            elif passo == "indice":
                esperar_indice(como, espera)
            elif passo == "pagaveis":
                return {"pagaveis": pagaveis(como), "contagens": contar(como)}
            elif passo == "conta-proxypay":
                return criar_conta_proxypay(
                    como, ambiente.get(VARIAVEL_DA_ENTIDADE) or None, ambiente.get(VARIAVEL_DO_WEBHOOK, ""))
            elif passo == "conta-manual":
                return criar_conta_manual(como, ambiente.get(VARIAVEL_DAS_INSTRUCOES, ""))
            elif passo == "telefone":
                return trocar_telefone(
                    como, ambiente.get(VARIAVEL_DA_CIFRA, ""), ambiente.get(VARIAVEL_DO_HMAC, ""),
                    max(espera, ESPERA_DO_PROVISIONAMENTO))
            elif passo == "nif":
                return trocar_nif(como, ambiente.get(VARIAVEL_DA_CIFRA, ""), ambiente.get(VARIAVEL_DO_HMAC, ""))
            elif passo == "dono":
                return promover_dono(como, ambiente.get(VARIAVEL_DO_CONTACTO) or None)
            return contar(como)
    except pg8000.dbapi.Error as erro:
        # O texto de um erro da base leva a linha recusada: so o codigo e a restricao.
        corpo = erro.args[0] if erro.args and isinstance(erro.args[0], dict) else {}
        raise Falha(f"a base recusou: {corpo.get('C', type(erro).__name__)} {corpo.get('n', '')}".rstrip()) from None


# ----------------------------------------------------------- no anfitriao

#: `python -c` nao define o `__file__`: dentro do cluster esta constante nao serve.
RAIZ = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path("/app")

#: O pepper do contacto, no Secret do no: o molde le dele so o `kid`, para esta variavel.
PEPPER = "KAMBA_SECRET_PEPPER_CONTACT_HMAC"
VARIAVEL_DO_KID = "KAMBA_LOJA_KID"

#: O cliente do consumidor em execucao, com o ambiente dele. O numero le-se da base,
#: para nao andar em argumento. O segundo caso e o controlo.
ABRIR = """
const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
const { clienteDaGraphPorCanal } = await import('@kamba/core-ts/resposta');
const pg = (await import('pg')).default;
const [tenantId, channelId, outro] = process.argv.slice(1);
const ligacao = new pg.Client({
  connectionString: process.env.KAMBA_CONSUMIDOR_DB_URL, application_name: 'loja-staging:verificar',
});
await ligacao.connect();
await ligacao.query('BEGIN');
await ligacao.query("SELECT set_config('app.tenant_id', $1, true)", [tenantId]);
const { rows } = await ligacao.query(
  'SELECT phone_number_id FROM platform.tenant_channels WHERE id = $1', [channelId]);
await ligacao.query('COMMIT');
const phoneNumberId = rows[0]?.phone_number_id ?? '';
const abrir = clienteDaGraphPorCanal({ cofre: new EnvSecretProvider({ ambiente: 'staging' }) });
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
CONSUMIDOR = "worker-canal-consumidor"
PASTA_DO_CONSUMIDOR = "/app/services/worker-canal"
#: O `node -e` na pasta do servico, que e de onde o `@kamba/core-ts` se resolve.
NODE_NA_PASTA = f'cd {PASTA_DO_CONSUMIDOR} && exec node --input-type=module -e "$0" "$@"'

#: KAM-498: o telefone da lista autorizada, cifrado pelo codigo e com as chaves do painel em execucao.
#: Nada do que aqui falha leva o numero: um erro sai pelo nome da classe, e o segredo em falta pelo dele.
TELEFONE = """
const [tenantId, onboardingId, escolha] = process.argv.slice(1);
const dizer = (r) => process.stdout.write(JSON.stringify(r));
let ligacao;
try {
  const { EnvSecretProvider, SecretAusenteError } = await import('@kamba/core-ts/secrets');
  const { REF_DESTINOS, numerosAutorizados } = await import('@kamba/core-ts/sms');
  const i = await import('@kamba/core-ts/inscricao');
  const pg = (await import('pg')).default;
  ligacao = new pg.Client({
    connectionString: process.env.ONBOARDING_APP_DB_URL, application_name: 'loja-staging:telefone',
  });
  await ligacao.connect();
  await ligacao.query('BEGIN');
  await ligacao.query("SELECT set_config('app.tenant_id', $1, true)", [tenantId]);
  const { rows } = await ligacao.query(
    "SELECT phone_enc = decode('00', 'hex') AS inventado FROM platform.onboarding_case WHERE id = $1", [onboardingId]);
  await ligacao.query('COMMIT');
  const cofre = new EnvSecretProvider({ ambiente: 'staging' });
  let lista = '';
  try { lista = await cofre.get(REF_DESTINOS); } catch (e) { if (!(e instanceof SecretAusenteError)) throw e; }
  const escritos = numerosAutorizados(lista);
  const falta = [];
  const ler = async (ref, f) => {
    try { return await f(); } catch (e) { if (!(e instanceof SecretAusenteError)) throw e; falta.push(ref); }
  };
  const pepper = await ler('pepper_onboarding_ident', () => i.anelDoPepper(cofre));
  const kek = await ler(i.REF_KEK_DO_TELEFONE, () => i.lerAnelDoTelefone(cofre));
  // Todos, e nao so o escolhido: com um que nao serve, o envio recusa a lista inteira (`sms/escolha.ts`).
  const porHmac = new Map();
  if (falta.length === 0) for (const e of escritos) { const t = new i.Telefone(e, pepper); porHmac.set(t.hmac, t); }
  const numeros = [...porHmac.values()];
  const n = escolha === '' ? 1 : Number(escolha);
  if (rows.length > 0 && !rows[0].inventado) dizer({ estado: 'verdadeiro' });
  else if (escritos.length === 0) dizer({ estado: 'sem_lista' });
  else if (falta.length > 0) dizer({ estado: 'sem_chave', falta });
  else if (escolha === '' && numeros.length > 1) dizer({ estado: 'por_escolher', numeros: numeros.length });
  else if (!Number.isInteger(n) || n < 1 || n > numeros.length) dizer({ estado: 'fora_da_lista', numeros: numeros.length });
  else {
    const telefone = numeros[n - 1];
    const casos = await ligacao.query('SELECT id::text FROM platform.registo_casos_vivos_por_telefone($1)', [telefone.hmac]);
    const c = i.colunasDoTelefone(kek, { tenantId, onboardingId }, telefone);
    dizer({ estado: 'cifrado', cifra: c.phoneEnc.toString('hex'), hmac: c.phoneHmac.toString('hex'),
      noutra_loja: casos.rows.some((l) => l.id !== onboardingId) });
  }
} catch (e) {
  dizer({ estado: 'erro', erro: e?.constructor?.name ?? 'desconhecido' });
} finally {
  await ligacao?.end().catch(() => {});
}
"""
#: KAM-618: um NIF ficticio, cifrado pelo codigo e com as chaves do painel. Comeca por zeros: nao e de ninguem.
NIF = """
const [tenantId, onboardingId] = process.argv.slice(1);
const dizer = (r) => process.stdout.write(JSON.stringify(r));
try {
  const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
  const i = await import('@kamba/core-ts/inscricao');
  const cofre = new EnvSecretProvider({ ambiente: 'staging' });
  const nif = new i.Nif('0000276003', await i.anelDoPepper(cofre));
  const anel = i.anelDosDados('kek_dados_do_caso', await cofre.getRing('kek_dados_do_caso'));
  const cifra = i.cifrarDadoDoCaso(anel, { tenantId, onboardingId }, 'nif_enc', nif);
  dizer({ estado: 'cifrado', cifra: cifra.toString('hex'), hmac: nif.hmac });
} catch (e) {
  dizer({ estado: 'erro', erro: e?.constructor?.name ?? 'desconhecido' });
}
"""
PAINEL = "onboarding-web"
#: O criptograma e o HMAC que os passos `telefone` e `nif` leem do `Secret` do trabalho.
VARIAVEL_DA_CIFRA = "KAMBA_LOJA_TELEFONE_ENC"
VARIAVEL_DO_HMAC = "KAMBA_LOJA_TELEFONE_HMAC"
#: O que o `semear` diz do telefone de entrada. Nenhum numero, nem quantos digitos.
TELEFONE_DE_ENTRADA = {
    "posto": "posto agora: entra-se no painel com o numero escolhido da lista autorizada",
    "noutra_loja": "posto agora, mas esse numero ja e de outra loja de staging: a entrada pode abrir a mais antiga",
    "verdadeiro": "ja la estava um telefone verdadeiro, e ficou como estava",
    "sem_lista": "NINGUEM entra no painel: a lista autorizada dos SMS (sms_destinos_autorizados) esta vazia",
}

#: Os volumes da limpeza: a base, a fila e o armazenamento (ADR-L013 (b3), i).
VOLUMES = ("postgres-data", "postgres-log", "queue-data", "seaweedfs-data")
#: Os Pods que os montam. Os de um `Job` acabado ficam, e nao montam nenhum.
QUEM_MONTA = "app.kubernetes.io/name in (postgres,registo-pg,queue,seaweedfs)"


def _ferramentas():
    """O `aplicar` do KAM-272 e o `exigir_marca` do KAM-274, sem copia."""
    for pasta in (RAIZ / "tools", RAIZ / "libs" / "py-core" / "src"):
        if str(pasta) not in sys.path:
            sys.path.insert(0, str(pasta))
    from k3s_staging import aplicar, fonte, gerar

    return aplicar, fonte, gerar


def exigir_os_valores(valores: Mapping[str, str]) -> None:
    """A primeira trava: o ambiente e a marca, pelo `exigir_marca` do KAM-274."""
    _ferramentas()
    from kamba_core.destinos.validacao import ValidacaoRecusada, exigir_marca

    ambiente = valores.get("KAMBA_ENV", "")
    try:
        exigir_marca(ambiente, valores)
    except ValidacaoRecusada as erro:
        raise Recusa(f"KAMBA_ENV={ambiente or '(nao definida)'}: {erro}") from None


def exigir_o_cluster(cluster) -> None:
    """A segunda trava: o que o cluster diz que e, e que nenhuma variavel decide."""
    aplicar, _, _ = _ferramentas()
    try:
        aplicar.exigir_cluster_de_staging(cluster)
    except aplicar.Recusado as erro:
        raise Recusa(str(erro)) from None
    except aplicar.Falhou as erro:
        raise Recusa(f"o cluster nao responde a pergunta do ambiente ({erro})") from None


class _Passo:
    """O que a `PilhaDoCluster` do `aplicar` pede a quem a usa."""

    Falha = Falha
    PERFIL_DO_STO: tuple[str, ...] = ()


class Loja:
    """Os passos no cluster, depois das duas travas."""

    def __init__(self, cluster, valores: dict[str, str], imagens: dict[str, str], servicos: dict) -> None:
        aplicar, _, gerar = _ferramentas()
        self.cluster = cluster
        self.valores = valores
        self.imagens = imagens
        self.servicos = servicos
        resolvedor = cluster.exigir("get", "service", gerar.DNS, "-o", "jsonpath={.spec.clusterIP}").strip()
        self.pilha = aplicar.PilhaDoCluster(cluster, _Passo, None, imagens, servicos, resolvedor)
        # De onde vem cada valor que a pilha le (KAM-294): os segredos estao no Secret do no, e daqui
        # so se sabe o nome deles.
        from k3s_staging import valores as valores_do_no

        self.configuracao = valores_do_no.Configuracao(RAIZ)
        self.do_no = {
            n for n, (tipo, _) in valores_do_no.Classificacao(RAIZ, servicos, self.configuracao).base.items()
            if tipo == "gerado"
        }
        self.feitos = 0

    # -------------------------------------------------- os trabalhos

    def _trabalho(self, imagem: str, comando: list[str], dono: tuple[int, int], memoria: list,
                  redes: tuple[str, ...], recursos: dict, ambiente: dict[str, str],
                  do_no: list[str] | None = None) -> str:
        """Um `Job` com o endurecimento do `aplicar`, e com nome proprio (`loja-N`).

        O nome nao e o dos passos do `aplicar` (`passo-N`), que um `Job` com o mesmo nome
        apagava a meio. O `Secret` e o `Job` saem no fim, e com o `Job` o registo dele.
        O que o `aplicar` imprime vai para o `stderr`; o `stdout` e so o resultado.

        Com `do_no`, o trabalho monta tambem essas chaves do Secret do no, onde o molde do
        `aplicar` as le (KAM-294), e espera que a base responda. O `Secret` proprio leva so
        o que esta maquina sabe e as leituras: nenhum valor do no passa por aqui.
        """
        aplicar, _, _ = _ferramentas()
        self.feitos += 1
        nome = f"loja-{self.feitos}"
        texto = aplicar.segredos.conteudo(ambiente)
        if do_no is None:
            objecto = aplicar.trabalho(nome, imagem, comando, self.pilha.resolvedor, dono, memoria, redes, recursos)
        else:
            objecto = aplicar.trabalho(nome, imagem, comando, self.pilha.resolvedor, dono, memoria, redes, recursos,
                                       do_no, self.pilha.servicos["postgres"].imagem)
            # O molde do `aplicar` e um ConfigMap; o desta loja leva os identificadores, e vai num Secret.
            for volume in objecto["spec"]["template"]["spec"]["volumes"]:
                for fonte_ in volume.get("projected", {}).get("sources", []):
                    if fonte_.get("configMap", {}).get("name") == f"{nome}-segredos":
                        fonte_.pop("configMap")
                        fonte_["secret"] = {"name": f"{nome}-segredos"}
            texto += molde_do_no(do_no)
        segredo = aplicar._segredo(f"{nome}-segredos", texto)
        tirar = sorted({v for v in ambiente.values() if len(v) >= 8} | {
            v for v in self.valores.values() if len(v) >= 8}, key=len, reverse=True)
        try:
            with contextlib.redirect_stdout(sys.stderr):
                self.cluster.exigir("delete", "job", nome, "--ignore-not-found", "--cascade=foreground", "--wait=true")
                self.cluster.aplicar([segredo, objecto])
                return self.pilha._esperar(nome)
        except aplicar.Falhou as erro:
            saida = erro.saida
            for valor in tirar:
                saida = saida.replace(valor, "***")
            raise Falha(f"{erro}\n{saida[-1500:]}") from None
        finally:
            for tipo, quem in (("secret", f"{nome}-segredos"), ("job", nome)):
                saiu = self.cluster.tentar("delete", tipo, quem, "--ignore-not-found")
                if saiu is None or saiu.returncode != 0:
                    print(f"loja_staging: o {tipo} `{quem}` ficou no cluster: apague-o", file=sys.stderr)

    @staticmethod
    def _json(saida: str) -> dict:
        try:
            return json.loads(saida.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            raise Falha("o trabalho nao devolveu o que se esperava") from None

    def na_base(self, *args: str, extra: Mapping[str, str] | None = None) -> dict:
        """Este ficheiro, na imagem da base, nas redes da base e do COM.

        Vai em `python -c`: a imagem do cluster pode ser anterior a ele, e assim corre
        o que esta nesta arvore.
        """
        import ligacao

        _, _, gerar = _ferramentas()
        # Do Secret do no (KAM-294): as senhas dos papeis e, para semear, o token do COM e o pepper.
        # A do dono da tabela so nos passos que trocam o telefone (KAM-498) e o NIF (KAM-618), e com ela mais nenhuma que nao use.
        papeis = ("batch", "migrator") if args[1] in ("telefone", "nif") else ("batch", "identity", "app")
        do_no = [ligacao.VARIAVEL_DA_SENHA[p] for p in papeis]
        # Desta maquina: nada que seja segredo.
        daqui: list[str] = []
        if args[1].startswith("semear"):
            do_no += ["KAMBA_SECRET_COM_INTERNAL_TOKEN", PEPPER]
            daqui += [VARIAVEL_DO_NUMERO, VARIAVEL_DA_CONTA_META]
        if args[1] == "conta-proxypay":
            # KAM-278: o token do webhook e do Secret do no; a entidade nao e segredo, e vem
            # dos valores, quando la esta.
            do_no.append(VARIAVEL_DO_WEBHOOK)
            if self.valores.get(VARIAVEL_DA_ENTIDADE):
                daqui.append(VARIAVEL_DA_ENTIDADE)
        if args[1] == "conta-manual":
            # KAM-318: as instrucoes ao cliente nao sao segredo do no, e nao se versionam.
            daqui.append(VARIAVEL_DAS_INSTRUCOES)
        sem_origem = [n for n in do_no if n not in self.do_no]
        if sem_origem:
            raise Recusa("o Secret do no nao tem: " + ", ".join(sem_origem))
        # E o que o no tem de facto, pelos nomes que o `segredos` escreve ao lado do Secret (o
        # Secret nunca se le daqui): uma chave que a configuracao ja pede e o no ainda nao gerou
        # deixava o Pod sem montar ate ao fim do prazo do `Job` (achado da revisao do KAM-278).
        from k3s_staging import valores as valores_do_no

        no_no = set(self.cluster.exigir(
            "get", "configmap", valores_do_no.NOMES, "--ignore-not-found", "-o", "jsonpath={.data.nomes}").split())
        por_gerar = [n for n in do_no if n not in no_no]
        if por_gerar:
            raise Recusa("o Secret do no nao tem: " + ", ".join(por_gerar) + "; corra antes o `segredos` no no")
        em_falta = [n for n in daqui if not self.valores.get(n)]
        if em_falta:
            raise Recusa("faltam nos valores: " + ", ".join(em_falta))
        ambiente = {n: self.valores[n] for n in daqui} | {
            "KAMBA_DB_NAME": self.configuracao.valores["KAMBA_DB_NAME"],
            "KAMBA_DB_HOST": ANFITRIAO_DA_BASE, "KAMBA_DB_PORT": "5432",
            # Os que o anfitriao leu e a primeira trava aceitou, e nao constantes: la
            # dentro confere-se o que ele viu.
            "KAMBA_ENV": self.valores.get("KAMBA_ENV", ""),
            VARIAVEL_DA_MARCA: self.valores.get(VARIAVEL_DA_MARCA, ""),
        } | dict(extra or {})
        fonte_deste = (RAIZ / "db" / "loja_staging.py").read_text(encoding="utf-8")
        ninguem = 65534
        return self._json(self._trabalho(
            self.imagens["db/Dockerfile"], ["python", "-c", fonte_deste, *args], (ninguem, ninguem),
            [("/tmp", "64Mi")], ("data", "app"), gerar.recursos(512, "0.5"), ambiente, do_no,
        ))

    # -------------------------------------------------- os comandos

    def telefone_da_lista(self, escolha: int | None) -> dict:
        """KAM-498: o que o painel diz do telefone do caso, e o da lista ja cifrado se for preciso.

        Pergunta-se antes de semear: uma escolha que falta ou que nao serve recusa sem gravar nada.
        """
        # O `$0` do `sh` e o codigo; o resto sao os argumentos dele. Nenhum e um numero de telefone.
        na_pasta = f'cd /app/services/{PAINEL} && exec node --input-type=module -e "$0" "$@"'
        try:
            r = self._json(self.pilha.exigir([
                "exec", "-T", PAINEL, "/bin/sh", "/run/kamba/lancador.sh",
                "/bin/sh", "-c", na_pasta, TELEFONE, TENANT, CASO, "" if escolha is None else str(escolha),
            ]))
        except Falha:
            # Sem a saida do Pod: e o unico sitio por onde um numero podia passar.
            raise Falha(f"o `{PAINEL}` nao respondeu a pergunta do telefone de entrada") from None
        estado = r.get("estado")
        if estado in ("por_escolher", "fora_da_lista"):
            porque = "ha mais do que um numero" if estado == "por_escolher" else "essa posicao nao existe"
            raise Recusa(f"{porque} na lista autorizada dos SMS: diga --telefone-da-lista de 1 a {r.get('numeros')}, "
                         "pela ordem em que la estao")
        if estado == "sem_chave":
            raise Recusa(f"o `{PAINEL}` nao tem: " + ", ".join(map(str, r.get("falta", []))))
        if estado not in ("cifrado", "verdadeiro", "sem_lista"):
            raise Falha(f"o `{PAINEL}` nao cifrou o telefone de entrada ({r.get('erro', 'resposta inesperada')})")
        return r

    def semear(self, espera: float, activar: bool = True, escolha: int | None = None) -> dict:
        if not activar:
            if escolha is not None:
                raise Recusa("--telefone-da-lista e do `semear` que activa: e ele que troca o telefone")
            contagens = self.na_base("--dentro", "semear-sem-activar")
            return {
                "tenant_id": TENANT, "onboarding_id": CASO, "fase": FASE_ANTES_DE_ACTIVAR,
                "linhas_guardadas": sum(contagens.values()), "contagens": contagens,
                "seguinte": "a conta do KAM-278; depois, `semear`, que activa",
            }
        telefone = self.telefone_da_lista(escolha)
        self.na_base("--dentro", "semear")
        contagens = self.na_base("--dentro", "indice", "--espera", str(espera))
        estado = telefone["estado"]
        if estado == "cifrado":
            feito = self.na_base("--dentro", "telefone", "--espera", str(espera), extra={
                VARIAVEL_DA_CIFRA: telefone["cifra"], VARIAVEL_DO_HMAC: telefone["hmac"]})
            posto = "noutra_loja" if telefone.get("noutra_loja") else "posto"
            estado = posto if feito.get("trocado") else "verdadeiro"
        return {
            "telefone_de_entrada": TELEFONE_DE_ENTRADA[estado],
            "tenant_id": TENANT, "channel_id": CANAL, "onboarding_id": CASO, "dono_contact_id": DONO,
            "categoria": CATEGORIA, "skus": [sku for sku, _, _ in OFERTAS],
            "linhas_guardadas": sum(contagens.values()), "contagens": contagens,
        }

    def nif(self) -> dict:
        """KAM-618: o NIF do caso passa a abrir com as chaves do painel. Repetir nao muda nada."""
        na_pasta = f'cd /app/services/{PAINEL} && exec node --input-type=module -e "$0" "$@"'
        try:
            r = self._json(self.pilha.exigir([
                "exec", "-T", PAINEL, "/bin/sh", "/run/kamba/lancador.sh", "/bin/sh", "-c", na_pasta, NIF, TENANT, CASO]))
        except Falha:
            raise Falha(f"o `{PAINEL}` nao respondeu ao pedido do NIF") from None
        if r.get("estado") != "cifrado":
            raise Falha(f"o `{PAINEL}` nao cifrou o NIF ({r.get('erro', 'resposta inesperada')})")
        feito = self.na_base("--dentro", "nif", extra={VARIAVEL_DA_CIFRA: r["cifra"], VARIAVEL_DO_HMAC: r["hmac"]})
        return {"nif": "posto agora: ficticio, e abre com as chaves do painel" if feito.get("trocado")
                else "ja nao era o inventado, e ficou como estava"}

    def conta_proxypay(self) -> dict:
        """KAM-278: a conta, com o *token* do Secret do no. Nada se escreve nesta maquina."""
        feito = self.na_base("--dentro", "conta-proxypay")
        return {
            "conta_id": feito.get("conta_id"),
            "estado": feito.get("estado"),
            "criada": feito.get("criada"),
            "token_rodado": feito.get("token_rodado"),
            "seguinte": "`semear` (activa); a chave da sandbox entra pelo `segredos` no no "
                        f"({VARIAVEL_DA_CHAVE_PROXYPAY}, de terceiros); com ela, a suite de conformidade e o "
                        "KAMBA_PAY_CONFORMIDADE da configuracao do k3s; depois, o aplicar do KAM-272",
        }

    def conta_manual(self) -> dict:
        """KAM-318: a conta manual, com as instrucoes dos valores. A saida nao as repete."""
        feito = self.na_base("--dentro", "conta-manual")
        return {k: feito.get(k) for k in ("conta_id", "estado", "criada", "instrucoes_iguais")} | {
            "seguinte": "`semear` (activa); depois, `dono` com o telefone do dono a escrever a loja"}

    def dono(self, contacto: str | None) -> dict:
        """KAM-318: promove a dono quem escreveu a loja (decisao 5 do fundador)."""
        return self.na_base("--dentro", "dono", extra={VARIAVEL_DO_CONTACTO: contacto} if contacto else None)

    def verificar(self) -> dict:
        r = self._json(self.pilha.exigir([
            "exec", "-T", CONSUMIDOR, "/bin/sh", "/run/kamba/lancador.sh",
            "/bin/sh", "-c", NODE_NA_PASTA, ABRIR, TENANT, CANAL, OUTRO_TENANT,
        ]))
        if r != ABRIU:
            raise Falha(f"o clienteDaGraphPorCanal do consumidor nao abre a credencial: {r}")
        return {"verificado": r}

    def contar(self) -> dict:
        contagens = self.na_base("--dentro", "contar")
        return {"linhas_guardadas": sum(contagens.values()), "contagens": contagens}

    def limpar(self, espera: int) -> dict:
        _, _, gerar = _ferramentas()
        replicas = self.cluster.exigir("get", "deployment", "postgres", "--ignore-not-found",
                                       "-o", "jsonpath={.spec.replicas}").strip()
        if replicas == "0":
            # Uma limpeza anterior parou a meio, depois de parar a base: sem ela nenhum
            # pagamento se regista, e o que falta e acabar.
            antes = {"pagaveis": 0, "contagens": {}}
        else:
            antes = self.na_base("--dentro", "pagaveis")
        if antes["pagaveis"]:
            raise Recusa(
                f"{antes['pagaveis']} cobranca(s) da loja ainda se podem pagar (prazo mais "
                f"{FOLGA_DA_REFERENCIA_H} h): a limpeza espera por elas"
            )
        c = self.cluster
        c.exigir("delete", "configmap", gerar.MARCA, "--ignore-not-found")
        c.exigir("scale", "deployment", "--all", "--replicas=0")
        c.exigir("wait", "--for=delete", "pod", "-l", QUEM_MONTA, f"--timeout={espera}s", tempo=espera + 60)
        c.exigir("delete", "pvc", *VOLUMES, "--ignore-not-found", "--wait=true", tempo=espera + 60)
        # O PV sai depois do PVC: o provisionador apaga-o, e leva uns segundos.
        fim = time.monotonic() + espera
        while (restam := volumes_que_restam(c)) and time.monotonic() < fim:
            time.sleep(2)
        if restam:
            raise Falha("os volumes nao sairam todos do cluster: " + ", ".join(restam))
        return {
            "linhas_antes": sum(antes["contagens"].values()), "contagens_antes": antes["contagens"],
            "volumes_destruidos": list(VOLUMES),
            "seguinte": "o aplicar do KAM-272 prepara uma base nova; depois, `semear`",
        }


def volumes_que_restam(cluster) -> list[str]:
    """Os PVC e os PV dos volumes da limpeza que ainda existem, pelo nome do pedido."""
    _, _, gerar = _ferramentas()
    pedidos = json.loads(cluster.exigir("get", "pvc", "-o", "json"))["items"]
    discos = json.loads(cluster.exigir("get", "pv", "-o", "json"))["items"]
    restam = [f"pvc/{p['metadata']['name']}" for p in pedidos if p["metadata"]["name"] in VOLUMES]
    for d in discos:
        ref = d.get("spec", {}).get("claimRef") or {}
        if ref.get("namespace") == gerar.ESPACO and ref.get("name") in VOLUMES:
            restam.append(f"pv/{d['metadata']['name']} ({ref['name']}, {d.get('status', {}).get('phase')})")
    return restam


def molde_do_no(chaves: list[str]) -> str:
    """As leituras do Secret do no, como as do molde do `aplicar` (KAM-294), sem nenhum valor.

    Do pepper le-se so o `kid`, que fica em claro em cada linha da `contacts`: a chave
    nao chega ao ambiente do passo. Uma chave vazia ou em falta para o lancador.
    """
    _ferramentas()
    from k3s_staging import valores as valores_do_no

    linhas = []
    for n in chaves:
        if n == PEPPER:
            linhas += [f"IFS=: read -r {VARIAVEL_DO_KID} _resto < {valores_do_no.PASTA}/{n} || :",
                       "unset _resto", f'{VARIAVEL_DO_KID}="${{{VARIAVEL_DO_KID}:?}}"']
        else:
            linhas += [f"IFS= read -r {n} < {valores_do_no.PASTA}/{n} || :", f'{n}="${{{n}:?}}"']
    return "".join(linha + "\n" for linha in linhas)


#: O que o antigo `credencial` diz agora (KAM-296), antes de ler o que quer que seja.
CREDENCIAL_SAIU = (
    "a `credencial` saiu (KAM-296): o token do canal ja nao passa por esta maquina nem pelo --env-file. "
    "Entra cifrado pelo `segredos` no no: com LOJA_TOKEN_DO_CANAL no ambiente de la (o Doppler, "
    "`segredos --doppler`), o guiao cifra-o no consumidor com a KEK dele e guarda so o criptograma em "
    f"{VARIAVEL_DO_CANAL}; depois, o `aplicar` e o `verificar`"
)


def correr(opcoes: argparse.Namespace, cluster_de=None) -> dict:
    aplicar, fonte, _ = _ferramentas()
    try:
        valores = aplicar.ler_valores(RAIZ, opcoes.env_file)
    except aplicar.Recusado as erro:
        raise Recusa(str(erro)) from None
    exigir_os_valores(valores)  # trava 1
    try:
        aplicar.exigir_ficheiro_proprio(opcoes.kubeconfig)
    except aplicar.Recusado as erro:
        raise Recusa(str(erro)) from None
    servicos = fonte.ler(RAIZ)
    try:
        imagens = aplicar.ler_imagens(RAIZ, opcoes.imagens, servicos.values())
        # KAM-350: so o que ja fundiu corre em staging; antes de falar com o cluster
        aplicar.exigir_na_principal(RAIZ, imagens)
    except aplicar.Recusado as erro:
        raise Recusa(str(erro)) from None
    cluster = (cluster_de or aplicar.Cluster)(opcoes.kubeconfig, opcoes.contexto, opcoes.espera)
    exigir_o_cluster(cluster)  # trava 2
    loja = Loja(cluster, valores, imagens, servicos)
    if opcoes.comando == "semear":
        return loja.semear(opcoes.espera, activar=not opcoes.sem_activar, escolha=opcoes.telefone_da_lista)
    if opcoes.comando == "conta-proxypay":
        return loja.conta_proxypay()
    if opcoes.comando == "nif":
        return loja.nif()
    if opcoes.comando == "conta-manual":
        return loja.conta_manual()
    if opcoes.comando == "dono":
        return loja.dono(opcoes.contacto)
    if opcoes.comando == "verificar":
        return loja.verificar()
    if opcoes.comando == "contar":
        return loja.contar()
    if not opcoes.destruir_volumes:
        raise Recusa("a limpeza destroi os volumes da base, da fila e do armazenamento: diga --destruir-volumes")
    return loja.limpar(opcoes.espera)


def posicao(texto: str) -> int:
    """A posicao na lista. Quem se engana escreve aqui o telefone, e a recusa nao o repete."""
    if not re.fullmatch(r"[1-9][0-9]?", texto):
        raise argparse.ArgumentTypeError("e a posicao na lista (1, 2, ...), e nunca o numero de telefone")
    return int(texto)


def analisador() -> argparse.ArgumentParser:
    a = argparse.ArgumentParser(prog="loja_staging", description="A loja ficticia de staging (KAM-276)")
    a.add_argument("--kubeconfig", type=Path)
    a.add_argument("--contexto")
    a.add_argument("--env-file", type=Path, help="sem ele, os valores sao os do ambiente deste processo")
    a.add_argument("--imagens", type=Path, help="por omissao, o do comando das imagens (KAM-271)")
    a.add_argument("--espera", type=int, default=600, help="segundos a espera do indice e da limpeza")
    a.add_argument("--kid", default="", help=argparse.SUPPRESS)
    a.add_argument("--dentro", choices=PASSOS_DENTRO, default=None, help=argparse.SUPPRESS)
    sub = a.add_subparsers(dest="comando")
    semear = sub.add_parser("semear", help="a loja, o canal e o catalogo")
    semear.add_argument("--sem-activar", action="store_true",
                        help="para antes do activar, para a conta do KAM-278 nascer antes (ADR-L013 (q))")
    semear.add_argument("--telefone-da-lista", type=posicao, metavar="N",
                        help="a posicao, na lista autorizada dos SMS, do telefone que entra no painel (KAM-498); "
                             "so e preciso com mais do que um. O numero nunca se escreve aqui")
    # KAM-296: so para dizer por onde o token entra agora; as opcoes antigas aceitam-se e nao se leem (`main`).
    sub.add_parser("credencial", help="saiu: o token do canal entra pelo `segredos` no no (KAM-296)")
    sub.add_parser("conta-proxypay", help="a conta da loja no ProxyPay, antes da activacao (KAM-278)")
    sub.add_parser("conta-manual", help="a conta manual da loja, antes da activacao (KAM-318)")
    sub.add_parser("nif", help="o NIF do caso passa a abrir, para as chaves do registo se poderem trocar (KAM-618)")
    dono = sub.add_parser("dono", help="promove a dono quem escreveu a loja nos ultimos 15 min (KAM-318)")
    dono.add_argument("--contacto", help="o contact_id escolhido da lista, quando ha mais do que um")
    sub.add_parser("verificar", help="o consumidor abre a credencial")
    sub.add_parser("contar", help="as linhas da loja")
    limpa = sub.add_parser("limpar", help="destroi os volumes da base, da fila e do armazenamento")
    limpa.add_argument("--destruir-volumes", action="store_true")
    return a


def main(argv: list[str] | None = None, cluster_de=None) -> int:
    a = analisador()
    opcoes, antigas = a.parse_known_args(argv)
    if antigas and opcoes.comando != "credencial":
        # Sem os valores: um telefone escrito com espacos chega aqui aos bocados.
        nomes = [x.partition("=")[0] for x in antigas if x.startswith("--")]
        a.error("argumentos que nao se conhecem: " + (" ".join(nomes) or f"{len(antigas)} a mais"))
    try:
        if opcoes.dentro:
            if "__file__" in globals():
                raise Recusa("o passo de dentro nao se corre pelo ficheiro: use o comando no anfitriao")
            print(json.dumps(dentro(opcoes.dentro, opcoes.espera, opcoes.kid)))
            return 0
        if opcoes.comando == "credencial":
            raise Recusa(CREDENCIAL_SAIU)
        if opcoes.comando is None or opcoes.kubeconfig is None or not opcoes.contexto:
            raise Recusa("diga o comando, o --kubeconfig e o --contexto")
        print(json.dumps(correr(opcoes, cluster_de), indent=2))
    except Recusa as erro:
        print(f"loja_staging: {erro}", file=sys.stderr)
        return 2
    except Falha as erro:
        print(f"loja_staging: {erro}", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired:
        print("loja_staging: o cluster nao respondeu a tempo", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
