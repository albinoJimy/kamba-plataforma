"""O que conta como verde no guiao da compra real (KAM-281), e os tres estados que nao contam.

Uma corrida e uma compra feita por quem testa, com o telemovel, do primeiro «ola» ao
aviso de paga. Classifica-se pelo que a base registou (`base.medir`), pela conferencia
das pecas (`cluster.conferir`) e por tres coisas que so a pessoa sabe: a referencia que
viu no telemovel, se a Meta ou o facilitador estiveram em baixo, e se entraram dados
reais de loja.

    invalido      uma peca emulada, um modelo chamado na janela, outra pessoa a escrever
                  a loja, o pagamento por outro caminho que nao o facilitador, ou dados
                  reais de loja ditos por quem testa
    inconclusivo  a Meta ou o facilitador indisponiveis, ditos por quem testa ou pela base
    vermelho      um passo que falhou
    verde         todos os criterios do bloco, e nenhum dos de cima

**A ordem e esta, e nao outra:** uma corrida invalida nao e vermelha nem verde, porque
nao mediu o produto; e uma inconclusiva nao e vermelha, porque a falha nao e nossa. Mas
nenhuma das tres conta como verde.

Os limites sao os do KAM-078, importados do sitio onde ja vivem
(`tools/release/smoke.py`) e nao recopiados: 15 s para a primeira resposta, em cada
corrida e nao o p95 de 20 execucoes, e 60 s para a `paga` depois do pagamento.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping, Sequence

from release.smoke import LIMITE_DA_RESPOSTA_S, LIMITE_DO_PAGAMENTO_S

VERDE, VERMELHO, INCONCLUSIVO, INVALIDO = "verde", "vermelho", "inconclusivo", "invalido"

#: Tres corridas seguidas (criterio 2 do bloco).
CORRIDAS = 3

#: O que quem testa pode declarar em baixo. So terceiros: o resto e nosso.
INDISPONIVEIS = ("meta", "facilitador")

#: Os motivos de falha de uma cobranca que dizem que o facilitador nao respondeu
#: (`payment_charges.motivo_falha`, dicionario §3.42).
FACILITADOR_EM_BAIXO = ("provider_indisponivel", "criacao_incerta")

#: O *callback* do facilitador, que e o caminho que a onda prova (pecas 20 e 21). Uma
#: confirmacao por `consulta` e a reconciliacao a apanhar o que o *callback* nao trouxe:
#: e autenticada, e conta como pagamento do facilitador, mas a corrida nao e verde.
CALLBACK = "hmac"

#: O unico caminho que esta onda prova: o facilitador, autenticado (ADR-013). Os dois
#: adaptadores do ProxyPay, pelos identificadores do `core-ts`
#: (`packages/core-ts/src/pagamentos/proxypay/rps.ts` e `opg.ts`).
PROVIDERS = ("proxypay_rps", "proxypay_opg")
PAGA_VIA = "provider_autenticado"
AUTENTICADOS = ("hmac", "consulta")


@dataclasses.dataclass(frozen=True)
class Veredicto:
    estado: str
    razoes: tuple[str, ...]

    def como_dict(self) -> dict:
        return {"estado": self.estado, "razoes": list(self.razoes)}


def _tempo(valor, limite: float, nome: str) -> str | None:
    """`None` se o tempo cumpre. Um tempo que nao e um tempo e erro de medicao, e vermelho."""
    if not isinstance(valor, (int, float)) or isinstance(valor, bool) or not math.isfinite(valor) or valor < 0:
        return f"{nome}: sem tempo medido ({valor!r})"
    if valor > limite:
        return f"{nome}: {valor:.1f} s > {limite:g} s"
    return None


def _invalidez(medido: Mapping, achados: Sequence[Mapping]) -> list[str]:
    razoes = [f"peca {a['peca']} ({a['onde']}): {a['razao']}" for a in achados]
    if medido.get("chamadas_a_modelos", 0):
        razoes.append(f"{medido['chamadas_a_modelos']} chamada(s) a modelos na janela: o LLM so ve o catalogo")
    if medido.get("contactos", 0) > 1:
        razoes.append(f"{medido['contactos']} contactos a escrever a loja: so quem testa")
    encomenda = medido.get("encomenda") or {}
    for c in encomenda.get("cobrancas", []):
        if c.get("provider") not in PROVIDERS:
            razoes.append(f"cobranca {c.get('charge_id')} por `{c.get('provider')}` e nao pelo facilitador")
    for e in encomenda.get("ledger", []):
        if e.get("tipo_evento") == "pagamento_confirmado" and e.get("authn_method") not in AUTENTICADOS:
            razoes.append(f"pagamento confirmado por `{e.get('authn_method')}`: so o facilitador conta")
    if encomenda.get("estado") == "paga" and encomenda.get("paga_via") != PAGA_VIA:
        razoes.append(f"`paga` por `{encomenda.get('paga_via')}`")
    return razoes


def _stock(inicio: Mapping, fim: Mapping, quantidades: Mapping[str, int]) -> list[str]:
    """O disponivel desce uma vez, e so a quantidade pedida; nada fica reservado."""
    razoes = []
    if not quantidades:
        return ["a encomenda nao diz que SKU nem que quantidade"]
    for sku in sorted(set(inicio) | set(fim)):
        antes, depois = inicio.get(sku) or {}, fim.get(sku) or {}
        pedida = quantidades.get(sku, 0)
        if antes.get("disponivel") is None or depois.get("disponivel") is None:
            if pedida:
                razoes.append(f"{sku}: sem quantidade declarada")
            continue
        desceu = antes["disponivel"] - depois["disponivel"]
        if desceu != pedida:
            razoes.append(f"{sku}: o disponivel desceu {desceu}, e a encomenda pediu {pedida}")
        if depois.get("reservada") != antes.get("reservada"):
            razoes.append(f"{sku}: a reserva passou de {antes.get('reservada')} a {depois.get('reservada')}")
    for sku in sorted(set(quantidades) - set(inicio) - set(fim)):
        razoes.append(f"{sku}: pedido, e nao e da loja")
    return razoes


def _falhas(inicio: Mapping, medido: Mapping, referencia_vista: bool | None) -> list[str]:
    razoes = []
    if medido.get("encomendas") != 1:
        razoes.append(f"{medido.get('encomendas')} encomenda(s) na janela, e a corrida e uma")
    # Ate ao telemovel, e nao so ate a Meta aceitar: o KAM-078 mede «envia e recebe».
    resposta = (medido.get("resposta") or {}).get("entregue_no_telemovel_s")
    if (r := _tempo(resposta, LIMITE_DA_RESPOSTA_S, "primeira resposta no telemovel")) is not None:
        razoes.append(r)
    encomenda = medido.get("encomenda")
    if not encomenda:
        return razoes
    if encomenda.get("estado") != "paga":
        razoes.append(f"a encomenda acabou em `{encomenda.get('estado')}` e nao em `paga`")
    if (r := _tempo(encomenda.get("paga_desde_o_pagamento_s"), LIMITE_DO_PAGAMENTO_S, "`paga`")) is not None:
        razoes.append(r)
    pelo_callback = [e for e in encomenda.get("ledger", []) if e.get("tipo_evento") == "pagamento_confirmado"
                     and e.get("decisao") == "aceite" and e.get("authn_method") == CALLBACK]
    if not pelo_callback:
        razoes.append("o pagamento nao foi confirmado pelo callback do facilitador (so pela reconciliacao, ou nada)")
    pagas = [c for c in encomenda.get("cobrancas", []) if c.get("estado") == "paga"]
    if len(pagas) != 1:
        razoes.append(f"{len(pagas)} cobranca(s) pagas, e a corrida paga uma")
    if referencia_vista is None:
        razoes.append("quem testa nao deu a referencia que viu no telemovel")
    elif not referencia_vista:
        razoes.append("a referencia vista no telemovel nao e a da cobranca")
    if not encomenda.get("referencia_na_mensagem"):
        razoes.append("nenhuma resposta ao cliente leva a referencia da cobranca")
    if encomenda.get("avisos_de_paga") != 1:
        razoes.append(f"{encomenda.get('avisos_de_paga')} aviso(s) de paga gravados, e e um")
    if encomenda.get("avisos_de_paga_enviados") != 1:
        razoes.append(f"{encomenda.get('avisos_de_paga_enviados')} aviso(s) de paga aceites pela Meta, e e um")
    if encomenda.get("order_paid") != 1:
        razoes.append(f"{encomenda.get('order_paid')} `order.paid`, e e um")
    partidos = sum(c.get("elos_partidos", 0) for c in encomenda.get("cobrancas", []))
    if partidos:
        razoes.append(f"{partidos} elo(s) partidos na cadeia do ledger")
    razoes += _stock(inicio.get("stock") or {}, medido.get("stock") or {}, encomenda.get("quantidades") or {})
    return razoes


def classificar_corrida(inicio: Mapping, medido: Mapping | None, achados: Sequence[Mapping],
                        referencia_vista: bool | None, indisponivel: str | None,
                        dados_reais: bool = False) -> Veredicto:
    """Uma corrida. `achados` junta as conferencias do inicio e do fim."""
    if indisponivel is not None and indisponivel not in INDISPONIVEIS:
        raise ValueError(f"indisponivel: {indisponivel!r}")
    if medido is None:
        return Veredicto(VERMELHO, ("a corrida comecou e nao foi medida",))
    invalida = _invalidez(medido, achados)
    if dados_reais:
        invalida.append("dados reais de loja, ditos por quem testa")
    if invalida:
        return Veredicto(INVALIDO, tuple(invalida))
    em_baixo = []
    if indisponivel:
        em_baixo.append(f"{indisponivel} indisponivel, dito por quem testa")
    for c in (medido.get("encomenda") or {}).get("cobrancas", []):
        if c.get("motivo_falha") in FACILITADOR_EM_BAIXO:
            em_baixo.append(f"cobranca {c.get('charge_id')}: `{c['motivo_falha']}`")
    falhas = _falhas(inicio, medido, referencia_vista)
    if em_baixo:
        # As falhas ficam escritas: o inconclusivo diz porque, e nao apaga o que falhou.
        return Veredicto(INCONCLUSIVO, tuple(em_baixo + [f"e falhou: {f}" for f in falhas]))
    if falhas:
        return Veredicto(VERMELHO, tuple(falhas))
    return Veredicto(VERDE, ("todos os criterios",))


def classificar_campanha(corridas: Sequence[Veredicto], saude: str | None, conferida: bool) -> Veredicto:
    """Verde e: a pilha saudavel, e as ultimas tres corridas, seguidas, verdes.

    As anteriores nao se apagam: ficam na evidencia com o estado que tiveram. Uma corrida
    invalida em qualquer ponto torna a campanha invalida, porque diz que a pilha nao era
    a do produto.
    """
    if not conferida:
        return Veredicto(INVALIDO, ("a pilha nao foi conferida, ou a conferencia tem achados",))
    if any(c.estado == INVALIDO for c in corridas):
        return Veredicto(INVALIDO, tuple(f"corrida {i}: invalida" for i, c in enumerate(corridas, 1)
                                         if c.estado == INVALIDO))
    if saude != VERDE:
        return Veredicto(VERMELHO, (f"a saude da pilha nao e verde ({saude})",))
    if len(corridas) < CORRIDAS:
        return Veredicto(INCONCLUSIVO, (f"{len(corridas)} corrida(s) de {CORRIDAS}",))
    ultimas = corridas[-CORRIDAS:]
    if all(c.estado == VERDE for c in ultimas):
        return Veredicto(VERDE, (f"as ultimas {CORRIDAS} corridas, seguidas, verdes",))
    estado = VERMELHO if any(c.estado == VERMELHO for c in ultimas) else INCONCLUSIVO
    return Veredicto(estado, tuple(
        f"corrida {len(corridas) - CORRIDAS + i}: {c.estado}" for i, c in enumerate(ultimas, 1) if c.estado != VERDE
    ))
