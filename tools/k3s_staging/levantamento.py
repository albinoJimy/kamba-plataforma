"""Os pontos de levantamento em `staging` (KAM-397): o dono declara-os, e o COM da-os a escolher ou recusa com o motivo.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as chamadas do painel da `stock`, e limpa o contacto sintetico
no fim. **Escreve dois pontos da medicao na loja de ensaio** (cerca de um minuto) e desliga-os no fim: um ponto nao se apaga.

1. a flag esta ligada no COM e no painel, e o dono grava os dois pontos;
2. o carrinho sem ponto diz que falta escolher, e da os dois;
3. com um escolhido, o carrinho leva a morada, o horario e a partir de quando se levanta;
4. o dono desliga-o antes da confirmacao: nao ha encomenda, e o motivo vem com os pontos que restam;
5. as lojas activas sem ponto contam-se: com a flag do AGR ligada, cada uma deixava de registar encomendas.

**Fica um ponto ficticio na loja de ensaio** («Loja de ensaio»), se ela nao tiver nenhum: a flag do AGR precisa dele.

**Limites.** As chamadas sao as que o painel e o Vendedor fazem ao COM, com a credencial do Pod do painel: a pagina nao
se abre. **A conversa com o cliente nao se mede aqui**: a flag do AGR esta desligada ate o fundador aprovar os textos, e
a medicao dela entra no PR que a ligar. Nao se confirma uma encomenda boa, porque uma encomenda criada nao se apaga: o
ponto na encomenda mede-o o `db/tests_entrada/test_pontos_de_levantamento.py`, contra uma base real.

`python -m k3s_staging --root .. levantamento --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, entregas, jornada, stock, valores

MEDICAO = r'''
ACTOR = "medicao-KAM-397"
ENDERECOS = {"Medicao 397 norte": "Rua do Norte, 397", "Medicao 397 sul": "Rua do Sul, 397"}
HORARIO = ["08:00-18:00"] * 6 + [""]
PREPARACAO_MIN = 45
LOJA_DE_ENSAIO = "Loja de ensaio"


def gravar_ponto(p, **muda):
    corpo = {k: p[k] for k in ("id", "versao", "nome", "endereco", "horario", "activo")}
    corpo.update(contacto_publico=None, preparacao_min=PREPARACAO_MIN)
    corpo.update(muda)
    return no_com("/internal/save-pickup-point", **corpo)


def os_nossos():
    return {p["nome"]: p for p in no_com("/internal/pickup-points", todos=True)["pontos"] if p["nome"] in ENDERECOS}


def ponto_da_loja():
    """A loja de ensaio fica com um ponto dela, para a flag do AGR nao a calar."""
    activos = no_com("/internal/pickup-points", todos=False)["pontos"]
    if not [p for p in activos if p["nome"] not in ENDERECOS]:
        dela = [p for p in no_com("/internal/pickup-points", todos=True)["pontos"] if p["nome"] == LOJA_DE_ENSAIO]
        p = dela[0] if dela else {"id": None, "versao": 0, "nome": LOJA_DE_ENSAIO}
        gravar_ponto(dict(p, endereco="Rua de Ensaio, 1, Luanda", horario=HORARIO, activo=True))


def lojas_sem_ponto():
    """Quem deixava de registar encomendas com a flag do AGR ligada. So identificadores."""
    ids = um("/*q:lojas_sem_ponto*/ SELECT string_agg(t.id::text, ',') FROM platform.tenants t WHERE t.estado IN ('ativo', 'restrito') "
             "AND NOT EXISTS (SELECT 1 FROM platform.pickup_points p WHERE p.tenant_id = t.id AND p.activo);")
    lojas = sorted(i for i in (ids or "").split(",") if i)
    exigir("as lojas com ponto", TENANT not in lojas, "a loja de ensaio ficou sem ponto", sem_ponto=lojas)


def desligar_os_pontos():
    """Os dois ficam desligados, mesmo quando a medicao falha a meio."""
    for p in os_nossos().values():
        if p["activo"]:
            gravar_ponto(p, activo=False)
    ligados = sorted(n for n, p in os_nossos().items() if p["activo"])
    emitir("reposicao", not ligados, ligados=ligados)
    if ligados:
        raise Falhou("ficaram pontos da medicao ligados: " + ", ".join(ligados))


def medir_os_pontos():
    flags = {s: flag_do_pod(s, "COM_PONTOS_DE_LEVANTAMENTO") for s in ("com", "onboarding-web")}
    exigir("a flag em staging", set(flags.values()) == {"1"}, "a flag dos pontos esta desligada", flags=flags)
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        velhos = os_nossos()
        for nome, endereco in ENDERECOS.items():
            p = velhos.get(nome, {"id": None, "versao": 0, "nome": nome})
            gravar_ponto(dict(p, endereco=endereco, horario=HORARIO, activo=True))
        norte, sul = [os_nossos()[n] for n in ENDERECOS]
        exigir("o dono declara os pontos", [(p["activo"], p["endereco"], p["horario"]) for p in (norte, sul)] ==
               [(True, e, HORARIO) for e in ENDERECOS.values()], "os pontos lidos nao sao os gravados",
               ids=[norte["id"], sul["id"]])

        rascunho = {"contact_id": cliente.contacto, "draft_id": "medicao-397-" + TRACO, "draft_version": 1,
                    "entrega_modo": "levantamento", "linhas": [{"sku": ARTIGO, "qty": 1}]}

        def propor(**escolha):
            http, r = pedir("/internal/propose-cart", "agente", com_ponto=True, **escolha, **rascunho)
            if http != 200:
                raise Falhou("o carrinho para levantar foi recusado (HTTP %s, %s)" % (http, r.get("motivo") or r.get("erro")))
            return r["valor"], r["valor"].get("levantamento") or {}

        _, falta = propor()
        dados = [p["nome"] for p in falta.get("pontos") or []]
        exigir("falta escolher", falta.get("motivo") == "ponto_em_falta" and set(ENDERECOS) <= set(dados),
               "o carrinho nao deu os pontos a escolher", recusa=falta.get("motivo"), pontos=dados)
        v, onde = propor(levantamento_ponto_id=norte["id"])
        exigir("o ponto no carrinho", (onde.get("id"), onde.get("endereco"), onde.get("horario")) ==
               (norte["id"], norte["endereco"], HORARIO) and bool(onde.get("prontoDesde")),
               "o carrinho nao leva a morada, o horario e a hora", ponto=onde.get("nome"), pronto_desde=onde.get("prontoDesde"))

        gravar_ponto(norte, activo=False)
        http, r = pedir("/internal/create-order", "agente", cart_id=v["cart_id"], total_esperado_minor=v["total_minor"],
                        levantamento_ponto_id=norte["id"], **rascunho)
        feitas = int(um("/*q:encomendas*/ SELECT count(*) FROM platform.orders_mirror WHERE contact_id = '%s';"
                        % cliente.contacto) or 0)
        restam = [p["nome"] for p in r.get("pontos") or []]
        exigir("o ponto desligado", (http, r.get("motivo"), feitas) == (400, "ponto_indisponivel", 0) and
               sul["nome"] in restam and norte["nome"] not in restam, "encomendou num ponto desligado, ou nao deu os que restam",
               http=http, recusa=r.get("motivo"), pontos=restam, encomendas=feitas)
    finally:
        with a_repor():
            desligar_os_pontos()
    ponto_da_loja()
    lojas_sem_ponto()
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("levantamento: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_pontos()\n")
    # O `pedir` e o ARTIGO sao os da `entregas`; o ACTOR daqui fica por cima.
    return texto.replace(conversa.ANCORA, stock.MEDICAO + entregas.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=900)
