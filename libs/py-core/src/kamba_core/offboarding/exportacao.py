"""A fase `exportacao` do off-boarding (KAM-098, criterio 4).

O pacote do titular: clientes, encomendas, conversas, consentimentos, a lista
dos ficheiros no STO e o catalogo (quando ha fonte), em **JSON e CSV**, com um
manifesto que leva o `sha256` de cada ficheiro, num ZIP reproduzivel que fica no
STO. A ligacao ao titular vale 24 h (*proposta*) e cada geracao e auditada; uma
geracao nova faz-se a pedido.

## As consultas correm com o papel da aplicacao e o contexto do tenant

O bloco: «consulta sob `app.tenant_id`». A ligacao e a do `kamba_app`, a
transaccao e o `tenant_guard.tx` (que define o contexto), e **cada consulta
filtra tambem pelo tenant** no texto: com a RLS `FORCE`, a politica `tenant_iso`
ja da zero linhas de outro tenant, e o predicado no texto e a segunda barreira,
a que vale se alguem correr isto com o papel errado (o `kamba_batch` contorna a
RLS). O isolamento mede-se pelo ensaio cruzado (exportacao de A sem nada de B).

## Os telefones dos clientes chegam pelo STO (KAM-233)

Decisoes do fundador de 2026-11-21 (Q2 = B) e de 2026-11-22 (Q2b = A). A
decifra e do TypeScript: no fecho da fase `pendentes`, o processo de lote le
cada contacto pelo `lerEndpoints` do cofre, com a linha de `audit_log` na
transaccao da decifra, e grava um objecto JSON com os tres campos exportaveis
(`contact_id`, `finalidade`, `telefone`) no STO do tenant, na classe `dsar`, a
expirar no prazo da purga. A fase guarda a chave no resultado. **Esta exportacao
le o objecto por essa chave, e exige-o**: sem ela, a fase recusa, em vez de
gerar um pacote sem os telefones que parecia completo. O objecto nao entra nos
`objectos/` do pacote (a listagem salta a classe `dsar`), e sai na purga com o
resto do STO do tenant. **O custo aceite** e uma segunda copia em claro no STO
ate a purga, igual a que o ZIP ja leva.

## O que nao sai, e e lacuna declarada

* **O BSUID dos clientes.** E um identificador da Meta, e nao um dado do titular;
  o processo de lote nao o decifra (`soTelefones`).
* **Os dados que os clientes deram** (`platform.contact_details`, KAM-394): o nome, o NIF e o
  email de cada um. A loja ve-os no painel, encomenda a encomenda; por no pacote e decisao por
  tomar (a confirmar por parecer), e o credor esta no ticket.
* **As moradas de entrega** (`platform.delivery_addresses`, KAM-395), pela mesma razao e com o
  mesmo credor.
* **Um catalogo externo**, quando nao ha fonte: a D3 fechou pelo registo proprio
  (opcao C, 2026-12-22) e nao ha outro registo de produtos. Com `fonte_do_catalogo`, entra; sem ela, o manifesto diz
  `indisponivel` com a razao, em vez de um ficheiro vazio que parecia um
  catalogo sem produtos. **O que a plataforma guarda do catalogo sai sempre**
  (KAM-218): as `ofertas` (a `offer_terms`, termos comerciais por SKU), as
  `zonas_de_entrega` (KAM-396), os `pontos_de_levantamento` (KAM-397),
  os `pontos_de_stock` e o `stock_por_ponto` (KAM-391),
  as `devolucoes` e as `entradas_do_banco` (KAM-404), as `preparacoes` e os
  `artigos_em_falta` (KAM-406), os `pedidos_de_cancelamento` (KAM-399),
  as `entregas` (KAM-408), as `correccoes` (KAM-411) e os `aceites` (a prova de aceite do KAM-090).
* **O que se falou com um colega da loja**, e o que passou dos 90 dias (KAM-564). O texto que o
  assistente leu e o que respondeu saem em `mensagens` desde o KAM-098; o de um colega vive so no
  Chatwoot, e a loja le-o la enquanto a conta existir. As mensagens podem trazer o que o cliente
  la escreveu, incluindo uma morada (a confirmar por parecer, com as duas de cima).
* **Os ficheiros em si, acima de um tecto**: o pacote leva a lista dos objectos
  do tenant no STO (chave e tamanho) e, desde o KAM-210, **os bytes** de cada um
  em `objectos/<chave>`, com o `sha256` no manifesto. Acima de
  `TECTO_DOS_BYTES` (*proposta*) os bytes nao entram, e o manifesto di-lo em
  `indisponiveis` com a razao, em vez de um pacote que nao cabe num pedido ou
  de uma exportacao que nunca acaba (e com ela a revogacao, que a espera).
* **Os bytes de um objecto com a chave fora da forma canonica** (KAM-304): a
  guarda do armazenamento recusa le-lo, e a exportacao nao a contorna. A chave
  e o tamanho vao em `ficheiros.json`, o manifesto diz `objectos/<chave>` em
  `indisponiveis` com a razao, a fase conta-os em `objectos_fora_da_forma`, e
  o resto do pacote sai.

## A suspensao nao bloqueia a exportacao (KAM-058, criterio 7)

Esta funcao **nao le o estado do tenant**: exporta de um tenant `ativo`,
`suspenso` ou `encerrado`, porque o que a autoriza e o pedido verificado e os
pendentes fechados, e nao o estado. E o que o encerramento por decisao de T&S
(`suspenso -> encerrado`) precisa, e e o que o KAM-058 deixou por ensaiar.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
import re
import zipfile
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from .. import tenant_guard
from ..direitos.exportacao import CLASSE_DA_EXPORTACAO, documento, resumo
from ..storage.chave import nova_chave, partes_da_chave
from ..storage.guarda import LIMITE_MAXIMO_DE_LISTAGEM, tem_a_forma_canonica
from ..storage.port import TTL_MAXIMO_S, Ctx, ObjectMeta, ObjectRef, StorageProvider
from .contrato import (
    FaseForaDeOrdem,
    LigacaoRecusada,
    auditar,
    exigir_concluida,
    exigir_pedido_vivo,
    ler_fases,
    marcar,
)

#: A versao do manifesto, em SemVer (bloco: «formato estruturado estavel»). Sobe
#: o *major* quando um campo muda de sentido ou sai; o *minor* quando entra um.
#: 1.1.0 (KAM-210): os bytes dos objectos do STO em `objectos/<chave>`.
#: 1.3.0 (KAM-233): a coleccao `telefones`.
#: 1.2.0 (KAM-218): as coleccoes `ofertas` e `aceites`.
#: 1.4.0 (KAM-396): a coleccao `zonas_de_entrega`, e a taxa nas `encomendas`.
#: 1.5.0 (KAM-397): a coleccao `pontos_de_levantamento`, e o ponto nas `encomendas`.
#: 1.6.0 (KAM-404): as coleccoes `devolucoes` e `entradas_do_banco`.
#: 1.7.0 (KAM-400): o meio de pagamento nas `encomendas`.
#: 1.8.0 (KAM-474): os dias marcados nos `pontos_de_levantamento`.
#: 1.9.0 (KAM-406): as coleccoes `preparacoes` e `artigos_em_falta`.
#: 1.10.0 (KAM-388): a ficha do produto nas `ofertas`.
#: 1.11.0 (KAM-399): a coleccao `pedidos_de_cancelamento`.
#: 1.12.0 (KAM-408): a coleccao `entregas`.
#: 1.13.0 (KAM-391): as coleccoes `pontos_de_stock` e `stock_por_ponto`.
#: 1.14.0 (KAM-385): o codigo de barras nas `ofertas`.
#: 1.15.0 (KAM-389): os eixos e as combinacoes nas `ofertas`.
#: 1.16.0 (KAM-411): a coleccao `correccoes`.
#: 1.17.0 (KAM-098): a coleccao `mensagens`.
#: 1.18.0 (KAM-675): a coleccao `respostas_da_entrega`.
#: O KAM-304 nao sobe a versao: `indisponiveis` ganha valores (um
#: `objectos/<chave>` por objecto com a chave fora da forma canonica), e nenhum
#: campo entra nem muda de sentido.
VERSAO_DO_MANIFESTO: Final = "1.18.0"

#: O tecto dos bytes dos objectos dentro do pacote. *Proposta*, sem medicao: o
#: pacote monta-se em memoria no processo dos dados. Acima dele, os bytes ficam
#: de fora e o manifesto di-lo (`RAZAO_ACIMA_DO_TECTO`).
#:
#: **48 MiB, e nao os 256 do KAM-210** (achado 3 da revisao adversarial do
#: KAM-218). Os bytes vivem tres vezes ao mesmo tempo — os `conteudos`, a copia
#: no ZIP e o ZIP inteiro — e o processo tem 256 MiB no *compose*, que e o que a
#: folga do orcamento de memoria de producao comporta (o `conjunto-reduzido`
#: estava a 358 MiB do tecto dos 80%). Com 256 MiB de tecto, um tenant com 60 MiB
#: de fotos matava o processo por falta de memoria em cada volta, e a exportacao
#: nunca concluia.
#: shortcut: os bytes acima de 48 MiB ficam fora do pacote; reve-se quando o
#: pacote passar a escrever-se em fluxo para o STO, ou com a primeira medicao.
TECTO_DOS_BYTES: Final = 48 * 1024 * 1024

#: A razao dos bytes em falta, quando passam do tecto.
RAZAO_ACIMA_DO_TECTO: Final = (
    "os objectos do armazenamento passam o tecto do pacote; a lista vai em ficheiros.json "
    "e cada objecto pede-se a parte"
)

#: A razao dos bytes em falta de um objecto com a chave fora da forma canonica
#: (KAM-304): a guarda do armazenamento recusa le-lo, e a exportacao nao a
#: contorna. A chave e o tamanho vao em ficheiros.json, como os outros.
RAZAO_FORA_DA_FORMA: Final = (
    "a chave do objecto nao tem a forma canonica do armazenamento; a chave e o tamanho "
    "vao em ficheiros.json, e os bytes nao se leem"
)

#: Quanto vale a ligacao ao titular. *Proposta* (bloco: «24 h»).
VALIDADE_DA_LIGACAO: Final = timedelta(hours=24)

#: O instante dentro do ZIP. Fixo, para o mesmo conteudo dar o mesmo `sha256`.
_INSTANTE_DO_ZIP: Final = (1980, 1, 1, 0, 0, 0)

#: As coleccoes que vem da base, pela ordem do manifesto, com a consulta de cada
#: uma. **Cada consulta filtra pelo tenant no texto** (ver a nota do modulo), e
#: um ensaio itera este mapa e exige o predicado em todas.
COLECCOES: Final[Mapping[str, str]] = {
    "clientes": """
      SELECT contact_id, criado_at, erased_at, merged_into, merged_at
        FROM platform.contacts
       WHERE tenant_id = %s::uuid
       ORDER BY criado_at, contact_id
    """,
    "encomendas": """
      SELECT id, contact_id, numero_publico, estado, total_minor, currency,
             lines_snapshot, entrega_modo, entrega_zona_nome, entrega_minor,
             levantamento_ponto_nome, meio_pagamento, paga_at, paga_via, entregue_at, deleted_at, criado_at
        FROM platform.orders_mirror
       WHERE tenant_id = %s::uuid
       ORDER BY criado_at, id
    """,
    "conversas": """
      SELECT id, contact_id, channel_id, mode, last_inbound_at, window_expires_at
        FROM platform.conversations
       WHERE tenant_id = %s::uuid
       ORDER BY id
    """,
    # KAM-098: o texto das conversas, o que o assistente leu e o que respondeu. Os botoes sao
    # os da resposta. Apagam-se aos 90 dias (KAM-564), e so sai o que ainda ca esta.
    "mensagens": """
      SELECT conversation_id, contact_id, canal, de, texto, botoes, criado_at
        FROM (
          SELECT conversation_id, contact_id, canal, 'cliente' AS de, texto, NULL::jsonb AS botoes, criado_at, tenant_id
            FROM platform.agent_messages
          UNION ALL
          SELECT conversation_id, contact_id, canal, 'assistente', texto, botoes, criado_at, tenant_id
            FROM platform.agent_replies
        ) t
       WHERE tenant_id = %s::uuid
       ORDER BY criado_at, conversation_id, de
    """,
    "consentimentos": """
      SELECT contact_id, purpose, accepted, text_version, ocorrido_em
        FROM platform.consent_actual
       WHERE tenant_id = %s::uuid
       ORDER BY contact_id, purpose
    """,
    # KAM-218: as ofertas do tenant — o que a plataforma guarda do catalogo
    # (os termos comerciais por SKU, a revisao `0028`). Um registo de produtos
    # externo nao existe (D3, opcao C), e continua `indisponivel` no
    # manifesto (`RAZAO_SEM_CATALOGO`): estas linhas nao fingem ser ele. As
    # apagadas e as arquivadas saem tambem, com a coluna que o diz — sao
    # dados do titular.
    "ofertas": """
      SELECT sku, nome, preco_tipo, preco_minor, currency, preco_valido_ate,
             stock_modo, stock_verificado_at, estado, criado_at, atualizado_at,
             deleted_at, descricao, caracteristicas, garantia, codigo_barras,
             eixos, variante_de, variante_valores
        FROM platform.offer_terms
       WHERE tenant_id = %s::uuid
       ORDER BY sku
    """,
    # KAM-396: as zonas de entrega que a loja declarou, com as desligadas. As
    # encomendas citam-nas pelo nome.
    "zonas_de_entrega": """
      SELECT nome, provincia, municipio, bairros, preco_minor, currency, activa,
             criado_at, atualizado_at
        FROM platform.delivery_zones
       WHERE tenant_id = %s::uuid
       ORDER BY criado_at, id
    """,
    # KAM-397: os pontos onde o cliente levanta, com os desligados.
    "pontos_de_levantamento": """
      SELECT nome, endereco, contacto_publico, horario, dias_marcados, preparacao_min, activo,
             criado_at, atualizado_at
        FROM platform.pickup_points
       WHERE tenant_id = %s::uuid
       ORDER BY criado_at, id
    """,
    # KAM-391: os sitios onde a loja tem stock, e quanto ha de cada artigo em cada um.
    "pontos_de_stock": """
      SELECT s.nome, p.nome AS ponto_de_levantamento, s.activo, s.criado_at, s.atualizado_at
        FROM (SELECT * FROM platform.stock_points WHERE tenant_id = %s::uuid) s
        LEFT JOIN platform.pickup_points p ON p.tenant_id = s.tenant_id AND p.id = s.levantamento_ponto_id
       ORDER BY s.criado_at, s.id
    """,
    "stock_por_ponto": """
      SELECT n.sku, s.nome AS ponto, n.quantidade, n.reservada, n.atualizado_at
        FROM (SELECT * FROM platform.stock_levels WHERE tenant_id = %s::uuid) n
        JOIN platform.stock_points s ON s.tenant_id = n.tenant_id AND s.id = n.ponto_id
       ORDER BY n.sku, s.nome, n.ponto_id
    """,
    # KAM-404: o que a loja decidiu devolver, com as tentativas que falharam, e o extracto
    # do banco que ela carregou.
    "devolucoes": """
      SELECT o.numero_publico, c.motivo, c.valor_minor, o.currency, c.estado, c.criado_at, c.fechado_at,
             d.desfecho, d.motivo_da_falha, d.prova_ref, d.criado_at AS decidido_at
        FROM (SELECT * FROM platform.refund_cases WHERE tenant_id = %s::uuid) c
        LEFT JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id
        LEFT JOIN platform.refund_decisions d ON d.tenant_id = c.tenant_id AND d.refund_case_id = c.id
       ORDER BY c.criado_at, c.id, d.criado_at, d.id
    """,
    "entradas_do_banco": """
      SELECT b.data_movimento, b.valor_minor, b.currency, b.referencia, b.origem, b.estado,
             o.numero_publico, b.criado_at, b.atualizado_at
        FROM (SELECT * FROM platform.bank_entries WHERE tenant_id = %s::uuid) b
        LEFT JOIN platform.orders_mirror o ON o.tenant_id = b.tenant_id AND o.id = b.order_id
       ORDER BY b.data_movimento, b.criado_at, b.id
    """,
    # KAM-406: a preparacao de cada encomenda, passo a passo, e o que faltou.
    "preparacoes": """
      SELECT o.numero_publico, p.version, p.de, p.para, p.causa, p.criado_at
        FROM (SELECT * FROM platform.order_preparation_log WHERE tenant_id = %s::uuid) p
        LEFT JOIN platform.orders_mirror o ON o.tenant_id = p.tenant_id AND o.id = p.order_id
       ORDER BY p.criado_at, p.order_id, p.version
    """,
    "artigos_em_falta": """
      SELECT o.numero_publico, f.linhas, f.valor_minor, o.currency, f.resolucao, f.resolvida_at,
             f.devolvida_at, f.criada_at
        FROM (SELECT * FROM platform.order_missing_items WHERE tenant_id = %s::uuid) f
        LEFT JOIN platform.orders_mirror o ON o.tenant_id = f.tenant_id AND o.id = f.order_id
       ORDER BY f.criada_at, f.id
    """,
    # KAM-399: os clientes que pediram para cancelar uma encomenda paga, e a decisao.
    "pedidos_de_cancelamento": """
      SELECT o.numero_publico, r.pedido_at, r.decisao, r.decidido_at
        FROM (SELECT * FROM platform.order_cancel_requests WHERE tenant_id = %s::uuid) r
        LEFT JOIN platform.orders_mirror o ON o.tenant_id = r.tenant_id AND o.id = r.order_id
       ORDER BY r.pedido_at, r.id
    """,
    # KAM-408: cada saida, entrega e falha, passo a passo.
    "entregas": """
      SELECT o.numero_publico, e.version, e.de, e.para, e.motivo_falha, e.recebido_por,
             e.nova_data, e.novo_periodo, e.criado_at, e.recebeu, e.respondeu_at
        FROM (SELECT * FROM platform.order_delivery_log WHERE tenant_id = %s::uuid) e
        LEFT JOIN platform.orders_mirror o ON o.tenant_id = e.tenant_id AND o.id = e.order_id
       ORDER BY e.criado_at, e.order_id, e.version
    """,
    # KAM-675: o que o cliente respondeu a pergunta «recebeu o seu pedido?».
    "respostas_da_entrega": """
      SELECT o.numero_publico, d.recebeu, d.respondeu_at
        FROM (SELECT * FROM platform.order_deliveries WHERE tenant_id = %s::uuid) d
        LEFT JOIN platform.orders_mirror o ON o.tenant_id = d.tenant_id AND o.id = d.order_id
       WHERE d.recebeu IS NOT NULL
       ORDER BY d.respondeu_at, d.order_id
    """,
    # KAM-411: o que a loja quis mudar numa encomenda, e o que o cliente respondeu.
    "correccoes": """
      SELECT o.numero_publico, r.tipo, r.motivo, r.estado, r.linhas, r.entrega_modo, r.entrega_zona_nome,
             r.entrega_minor, r.levantamento_ponto_nome, r.total_minor, r.valor_minor, r.currency,
             n.numero_publico AS numero_novo, r.criado_at, r.resolvida_at
        FROM (SELECT * FROM platform.order_corrections WHERE tenant_id = %s::uuid) r
        LEFT JOIN platform.orders_mirror o ON o.tenant_id = r.tenant_id AND o.id = r.order_id
        LEFT JOIN platform.orders_mirror n ON n.tenant_id = r.tenant_id AND n.id = r.nova_order_id
       ORDER BY r.criado_at, r.id
    """,
    # KAM-218: a prova de aceite do KAM-090 — cada documento aceite, a versao,
    # o `sha256` do texto e o `evidence_hash` que o `CHECK` da `0040` amarra ao
    # signatario, ao instante e ao desafio do OTP. O prefixo do IP fica de
    # fora: e um resumo de rede, e nao prova nada a quem recebe o pacote.
    "aceites": """
      SELECT document_id, versao, doc_sha256, signatario_ref, otp_challenge_id,
             aceite_em, evidence_hash
        FROM platform.contract_acceptance
       WHERE tenant_id = %s::uuid
       ORDER BY aceite_em, document_id, versao
    """,
}

#: A razao do catalogo em falta, quando nao ha fonte.
RAZAO_SEM_CATALOGO: Final = (
    "esta plataforma nao tem um catalogo externo de produtos; "
    "os termos comerciais por SKU saem em ofertas"
)

#: A coleccao dos telefones, e os tres campos dela, por esta ordem (KAM-233).
COLECCAO_DOS_TELEFONES: Final = "telefones"
CAMPOS_DOS_TELEFONES: Final = ("contact_id", "finalidade", "telefone")


def ler_telefones(armazenamento: StorageProvider, tenant_id: str, chave: str) -> list[dict[str, Any]]:
    """O objecto que o processo de lote gravou, pela chave da fase `pendentes`.

    **Recusa o que nao e dele**: um documento de outra coleccao, de outro
    tenant, ou uma linha com um campo a mais ou a menos. A chave passa pela
    guarda do STO com o contexto do tenant, que recusa uma chave de outro.
    """
    corpo = b"".join(armazenamento.get(Ctx(tenant_id), ObjectRef(chave, 0)))
    try:
        doc = json.loads(corpo.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as erro:
        raise FaseForaDeOrdem("o objecto dos telefones nao e JSON") from erro
    if not isinstance(doc, dict) or doc.get("coleccao") != COLECCAO_DOS_TELEFONES or doc.get("tenant_id") != tenant_id:
        raise FaseForaDeOrdem("o objecto dos telefones nao e a coleccao deste tenant")
    linhas = doc.get("linhas")
    if not isinstance(linhas, list):
        raise FaseForaDeOrdem("o objecto dos telefones nao tem linhas")
    saida: list[dict[str, Any]] = []
    for linha in linhas:
        if not isinstance(linha, dict) or tuple(sorted(linha)) != tuple(sorted(CAMPOS_DOS_TELEFONES)):
            raise FaseForaDeOrdem("uma linha dos telefones nao tem os tres campos exportaveis")
        saida.append({campo: str(linha[campo]) for campo in CAMPOS_DOS_TELEFONES})
    return saida


#: A fonte do catalogo: o tenant, e as linhas. Nenhuma implementacao ainda.
FonteDoCatalogo = Callable[[str], Sequence[Mapping[str, Any]]]
AbrirLigacao = Callable[[], Any]


def _linhas(cursor: Any) -> list[dict[str, Any]]:
    colunas = [d[0] for d in cursor.description]
    return [dict(zip(colunas, linha, strict=True)) for linha in cursor.fetchall()]


NUMERO: Final = re.compile(r"[+-][0-9]+(?:[.,][0-9]+)?")


def _valor_csv(valor: Any) -> str:
    if valor is None:
        return ""
    if isinstance(valor, (dict, list)):
        return json.dumps(valor, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    if isinstance(valor, datetime):
        return valor.isoformat()
    if isinstance(valor, (bytes, bytearray, memoryview)):
        return bytes(valor).hex()
    texto = str(valor)
    # KAM-098: um cliente pode escrever `=HYPERLINK(...)`, e a folha de calculo do dono corria-o. Os numeros ficam: um
    # telefone comeca por `+`. O JSON leva o texto tal como e.
    if texto[:1] in ("=", "+", "-", "@", "\t", "\r") and not NUMERO.fullmatch(texto):
        return "'" + texto
    return texto


def _csv(linhas: Sequence[Mapping[str, Any]]) -> bytes:
    colunas = sorted({c for linha in linhas for c in linha})
    saida = io.StringIO()
    escritor = csv.writer(saida, lineterminator="\n")
    escritor.writerow(colunas)
    for linha in linhas:
        escritor.writerow([_valor_csv(linha.get(c)) for c in colunas])
    return saida.getvalue().encode("utf-8")


def montar_pacote(
    tenant_id: str,
    coleccoes: Mapping[str, Sequence[Mapping[str, Any]]],
    objectos: Sequence[ObjectRef],
    gerado_at: datetime,
    *,
    indisponiveis: Mapping[str, str] | None = None,
    conteudos: Mapping[str, bytes] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """O ZIP e o manifesto. Puro e reproduzivel: o mesmo conteudo da o mesmo `sha256`.

    Cada coleccao sai em `<nome>.json` (documento canonico) e `<nome>.csv`; a
    lista dos objectos do STO em `ficheiros.json`, e os bytes de cada um (quando
    `conteudos` os traz) em `objectos/<chave>`. O manifesto leva, por
    ficheiro, o nome, o `sha256` e os bytes, e por coleccao o numero de linhas.
    O `sha256` do pacote calcula quem o recebe sobre o ZIP inteiro; o do
    manifesto vai no `resultado` da fase.
    """
    ficheiros: dict[str, bytes] = {}
    contagens: dict[str, int] = {}
    for nome, linhas in coleccoes.items():
        ficheiros[f"{nome}.json"] = documento({"coleccao": nome, "linhas": list(linhas)})
        ficheiros[f"{nome}.csv"] = _csv(linhas)
        contagens[nome] = len(linhas)
    lista = [{"chave": str(o.key), "bytes": o.tamanho} for o in sorted(objectos, key=lambda o: str(o.key))]
    ficheiros["ficheiros.json"] = documento({"coleccao": "ficheiros", "linhas": lista})
    contagens["ficheiros"] = len(lista)
    for chave, conteudo in (conteudos or {}).items():
        ficheiros[f"objectos/{chave}"] = bytes(conteudo)
    manifesto = {
        "versao": VERSAO_DO_MANIFESTO,
        "tenant_id": tenant_id,
        "gerado_at": gerado_at.isoformat(),
        "coleccoes": contagens,
        "indisponiveis": [
            {"coleccao": c, "razao": r} for c, r in sorted((indisponiveis or {}).items())
        ],
        "ficheiros": [
            {"nome": n, "sha256": resumo(b), "bytes": len(b)} for n, b in sorted(ficheiros.items())
        ],
    }
    corpo = io.BytesIO()
    with zipfile.ZipFile(corpo, "w", compression=zipfile.ZIP_DEFLATED) as zipado:
        for nome, conteudo in [("manifesto.json", documento(manifesto)), *sorted(ficheiros.items())]:
            info = zipfile.ZipInfo(nome, date_time=_INSTANTE_DO_ZIP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zipado.writestr(info, conteudo)
    return corpo.getvalue(), manifesto


def exportar(
    abrir_batch: AbrirLigacao,
    abrir_app: AbrirLigacao,
    tenant_id: str,
    armazenamento: StorageProvider,
    agora: datetime,
    *,
    fonte_do_catalogo: FonteDoCatalogo | None = None,
) -> dict[str, Any]:
    """Gera o pacote do tenant e conclui a fase `exportacao` (uma geracao nova a cada chamada).

    Exige o pedido vivo e os pendentes concluidos («sem pendentes, a exportacao
    arranca»), e recusa depois da purga (ja nao ha o que exportar). Devolve a
    referencia do pacote, o `sha256` do pacote e o do manifesto.
    """
    tenant_id = tenant_guard.normalizar_tenant(tenant_id)

    def antes(cursor: Any) -> Any:
        fases = ler_fases(cursor, tenant_id)
        exigir_pedido_vivo(fases, "exportacao")
        exigir_concluida(fases, "pendentes", "exportacao")
        if fases["purga"].estado == "concluida":
            raise FaseForaDeOrdem("a fase exportacao nao pode correr: a purga ja correu")
        telefones = fases["pendentes"].resultado.get("telefones")
        chave = telefones.get("chave") if isinstance(telefones, dict) else None
        if not isinstance(chave, str) or not chave:
            # KAM-233: a fase `pendentes` fecha so com os telefones entregues; uma
            # fechada sem eles e de antes do KAM-233, e o pacote ficava sem eles.
            raise FaseForaDeOrdem("a fase exportacao nao pode correr: a fase pendentes nao entregou os telefones")
        return fases["purga"].prazo_at, chave

    expira, chave_dos_telefones = _em_batch(abrir_batch, "offboarding_exportacao", antes)

    ligacao = abrir_app()
    try:
        with tenant_guard.tx(ligacao, tenant_id) as cursor:
            coleccoes: dict[str, list[dict[str, Any]]] = {}
            for nome, sql in COLECCOES.items():
                cursor.execute(sql, (tenant_id,))
                coleccoes[nome] = _linhas(cursor)
    finally:
        ligacao.close()

    coleccoes[COLECCAO_DOS_TELEFONES] = ler_telefones(armazenamento, tenant_id, chave_dos_telefones)

    indisponiveis: dict[str, str] = {}
    if fonte_do_catalogo is None:
        indisponiveis["catalogo"] = RAZAO_SEM_CATALOGO
    else:
        coleccoes["catalogo"] = [dict(linha) for linha in fonte_do_catalogo(tenant_id)]

    ctx = Ctx(tenant_id)
    objectos = [
        # Ate ao maximo da guarda, e nao o limite por omissao de 1 000 (achado 5):
        # a listagem recusa acima dele, e a exportacao falhava em todas as voltas.
        # shortcut: acima de 10 000 objectos a exportacao falha e a fase fica
        # parada, com alerta; revê-se com a paginacao da porta do armazenamento.
        o for o in armazenamento.list(ctx, f"t/{tenant_id}/", limite=LIMITE_MAXIMO_DE_LISTAGEM)
        # Os pacotes de geracoes anteriores nao entram no seguinte: so os da
        # classe da exportacao, e nao uma chave fora da forma que diga `dsar`.
        if not (tem_a_forma_canonica(o.key) and partes_da_chave(o.key).classe == CLASSE_DA_EXPORTACAO)
    ]
    # KAM-304: uma chave fora da forma canonica fica na lista e no manifesto, e
    # os bytes dela nao se leem (a guarda recusa-a); o resto do pacote sai.
    legiveis = [o for o in objectos if tem_a_forma_canonica(o.key)]
    fora = [o for o in objectos if not tem_a_forma_canonica(o.key)]
    for o in fora:
        indisponiveis[f"objectos/{o.key}"] = RAZAO_FORA_DA_FORMA
    conteudos: dict[str, bytes] = {}
    if sum(max(o.tamanho, 0) for o in legiveis) > TECTO_DOS_BYTES:
        indisponiveis["objectos"] = RAZAO_ACIMA_DO_TECTO
    else:
        for o in legiveis:
            conteudos[str(o.key)] = b"".join(armazenamento.get(ctx, o))
    pacote, manifesto = montar_pacote(
        tenant_id, coleccoes, objectos, agora, indisponiveis=indisponiveis, conteudos=conteudos
    )
    ref = armazenamento.put(
        ctx,
        nova_chave(ctx, CLASSE_DA_EXPORTACAO, agora),
        pacote,
        # O pacote nao sobrevive a purga: expira no prazo dela.
        ObjectMeta("application/zip", CLASSE_DA_EXPORTACAO, expira),
    )
    sha_pacote = resumo(pacote)
    sha_manifesto = resumo(documento(manifesto))

    def depois(cursor: Any) -> int:
        fases = ler_fases(cursor, tenant_id)
        # Um cancelamento que acabou enquanto o pacote se montava ganha: nao se
        # marca concluida uma fase de um pedido cancelado (achado 5).
        exigir_pedido_vivo(fases, "exportacao")
        anterior = fases["exportacao"].resultado
        geracao = int(anterior.get("geracoes", 0)) + 1
        marcar(cursor, tenant_id, "exportacao", "concluida", {
            "geracoes": geracao,
            "versao_do_manifesto": VERSAO_DO_MANIFESTO,
            "sha256": sha_pacote,
            "manifesto_sha256": sha_manifesto,
            "chave": str(ref.key),
            "gerado_at": agora.isoformat(),
            "objectos_fora_da_forma": len(fora),
        })
        auditar(cursor, tenant_id, "exportacao", f"geracao:{geracao}:{sha_pacote}")
        return geracao

    geracao = _em_batch(abrir_batch, "offboarding_exportacao", depois)
    return {
        "ref": ref,
        "sha256": sha_pacote,
        "manifesto_sha256": sha_manifesto,
        "geracao": geracao,
        "manifesto": manifesto,
    }


def _em_batch(abrir: AbrirLigacao, job: str, trabalho: Callable[[Any], Any]) -> Any:
    ligacao = abrir()
    try:
        with tenant_guard.tx_batch(ligacao, job) as cursor:
            return trabalho(cursor)
    finally:
        ligacao.close()


# ------------------------------------------------------------------ a ligacao


def _b64(dados: bytes) -> str:
    return base64.urlsafe_b64encode(dados).rstrip(b"=").decode("ascii")


def _de_b64(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def ligacao_assinada(chave_hmac: bytes, tenant_id: str, chave_do_objecto: str, agora: datetime) -> str:
    """A ligacao de 24 h ao pacote: um *token* HMAC-SHA256 com o tenant, o objecto e a validade.

    **Nao e o URL do STO**, que o `sign_url` limita a `TTL_MAXIMO_S` (5 min) e
    bem: o *token* e o que o titular guarda por 24 h, e cada abertura assina um
    URL novo de 5 min (`abrir_ligacao`). Gerar outra ligacao e chamar isto outra
    vez; a anterior continua ate expirar.
    """
    if len(chave_hmac) < 32:
        raise ValueError("a chave da ligacao tem pelo menos 32 bytes")
    corpo = documento({
        "t": tenant_guard.normalizar_tenant(tenant_id),
        "k": chave_do_objecto,
        "e": int((agora + VALIDADE_DA_LIGACAO).timestamp()),
    })
    mac = hmac.new(chave_hmac, corpo, hashlib.sha256).digest()
    return f"{_b64(corpo)}.{_b64(mac)}"


def abrir_ligacao(
    chave_hmac: bytes,
    token: str,
    tenant_do_pedido: str,
    agora: datetime,
    armazenamento: StorageProvider,
) -> str:
    """O URL do STO para um *token* valido; `LigacaoRecusada` (403) para todos os outros.

    Recusa, sem dizer qual das razoes: a assinatura nao confere, o *token* e de
    outro tenant, ou expirou. Dizer qual ensinava a quem forja o que mudar.
    """
    try:
        corpo_b64, mac_b64 = token.split(".", 1)
        corpo, mac = _de_b64(corpo_b64), _de_b64(mac_b64)
        esperado = hmac.new(chave_hmac, corpo, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, esperado):
            raise LigacaoRecusada("ligacao recusada")
        dados = json.loads(corpo)
        tenant = tenant_guard.normalizar_tenant(tenant_do_pedido)
        if dados["t"] != tenant or int(dados["e"]) <= int(agora.timestamp()):
            raise LigacaoRecusada("ligacao recusada")
    except LigacaoRecusada:
        raise
    except Exception as erro:  # noqa: BLE001 — um token ilegivel e um 403, nao um 500
        raise LigacaoRecusada("ligacao recusada") from erro
    return armazenamento.sign_url(Ctx(tenant), ObjectRef(dados["k"], 0), ttl_seconds=TTL_MAXIMO_S)


__all__ = [
    "COLECCOES",
    "RAZAO_ACIMA_DO_TECTO",
    "RAZAO_FORA_DA_FORMA",
    "RAZAO_SEM_CATALOGO",
    "TECTO_DOS_BYTES",
    "VALIDADE_DA_LIGACAO",
    "VERSAO_DO_MANIFESTO",
    "abrir_ligacao",
    "exportar",
    "ligacao_assinada",
    "montar_pacote",
]
