"""As zonas de entrega em `staging` (KAM-396): o dono declara-as, e o COM soma a taxa ou recusa com o motivo.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as chamadas do painel da `stock`, e limpa o contacto sintetico
no fim. **Escreve duas zonas na loja de ensaio** (cerca de um minuto) e desliga-as no fim: uma zona nao se apaga.

1. a flag esta ligada no COM e no painel, e o dono grava as duas zonas;
2. um destino escrito casa com uma, com as duas e com nenhuma;
3. o carrinho com entrega traz o subtotal, a taxa e o total em separado, e a soma bate;
4. o dono muda a taxa: confirmar com a antiga nao encomenda, e diz que a taxa mudou, com a nova;
5. a zona desligada nao serve: recusa com o motivo, sem encomenda.

**Limites.** As chamadas sao as que o painel e o Vendedor fazem ao COM, com a credencial do Pod do painel: a pagina nao
se abre, e o cliente so ve a entrega com o KAM-395. Nao se confirma com a taxa certa, porque uma encomenda criada nao se
apaga: a taxa no total da encomenda mede-a o `db/tests_entrada/test_zonas_de_entrega.py`, contra uma base real.

`python -m k3s_staging --root .. entregas --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, stock, valores

MEDICAO = r'''
ACTOR = "medicao-KAM-396"
ARTIGO = "stg-cabo"
MUNICIPIO = "Medicao 396"
ZONAS = {"Medicao 396 norte": ("Bairro do Norte 396", 150000), "Medicao 396 sul": ("Bairro do Sul 396", 200000)}
SUBIDA = 10000


def pedir(rota, tipo, **corpo):
    """A resposta do COM tal como vem, porque aqui tambem se medem as recusas: `(http, corpo)`."""
    corpo.update(actor={"kind": tipo, "id": ACTOR}, trace_id="medicao-" + TRACO)
    feito = no_pod("onboarding-web", NODE_COM, json.dumps({"rota": rota, "tenant": TENANT, "corpo": corpo}))
    try:
        r = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do painel nao respondeu (codigo %d)" % feito.returncode)
    return r["http"], r["corpo"]


def gravar_zona(z, **muda):
    corpo = {k: z[k] for k in ("id", "versao", "nome", "provincia", "municipio", "bairros", "activa")}
    corpo.update(muda, currency="AOA", preco_minor=str(muda.get("preco_minor", z["precoMinor"])))
    return no_com("/internal/save-delivery-zone", **corpo)


def as_nossas():
    return {z["nome"]: z for z in no_com("/internal/delivery-zones", todas=True)["zonas"] if z["nome"] in ZONAS}


def destino(texto):
    d = no_com("/internal/delivery-zones", todas=False, destino=texto)["destino"]
    achadas = d.get("zonas") or ([d["zona"]] if d.get("zona") else [])
    return d["resultado"], sorted(z["nome"] for z in achadas)


def desligar():
    """As duas ficam desligadas, mesmo quando a medicao falha a meio."""
    for nome, z in as_nossas().items():
        if z["activa"]:
            gravar_zona(z, activa=False)
    ligadas = sorted(n for n, z in as_nossas().items() if z["activa"])
    emitir("reposicao", not ligadas, ligadas=ligadas)
    if ligadas:
        raise Falhou("ficaram zonas da medicao ligadas: " + ", ".join(ligadas))


def medir_as_zonas():
    flags = {s: flag_do_pod(s, "COM_ZONAS_DE_ENTREGA") for s in ("com", "onboarding-web")}
    exigir("a flag em staging", set(flags.values()) == {"1"}, "a flag das zonas esta desligada", flags=flags)
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        velhas = as_nossas()
        for nome, (bairro, preco) in ZONAS.items():
            z = velhas.get(nome, {"id": None, "versao": 0, "nome": nome, "precoMinor": preco})
            gravar_zona(dict(z, provincia="Luanda", municipio=MUNICIPIO, bairros=[bairro], activa=True), preco_minor=preco)
        norte, sul = [as_nossas()[n] for n in ZONAS]
        exigir("o dono declara as zonas", [(z["activa"], int(z["precoMinor"]), z["currency"]) for z in (norte, sul)] ==
               [(True, p, "AOA") for _, p in ZONAS.values()], "as zonas lidas nao sao as gravadas", ids=[norte["id"], sul["id"]])
        vistos = [destino("bairro do norte 396"), destino(MUNICIPIO), destino("Sitio Nenhum 396")]
        exigir("o destino escrito", vistos == [("uma", [norte["nome"]]), ("varias", sorted(ZONAS)), ("nenhuma", [])],
               "o destino nao casou como devia", vistos=vistos)

        rascunho = {"contact_id": cliente.contacto, "draft_id": "medicao-396-" + TRACO, "draft_version": 1,
                    "entrega_modo": "entrega", "entrega_zona_id": norte["id"], "linhas": [{"sku": ARTIGO, "qty": 1}]}
        http, r = pedir("/internal/propose-cart", "agente", **rascunho)
        if http != 200:
            raise Falhou("o carrinho com entrega foi recusado (HTTP %s, %s)" % (http, r.get("motivo") or r.get("erro")))
        v = r["valor"]
        soma = int(v["subtotal_minor"]) + int(v["entrega_minor"])
        exigir("a taxa no carrinho", int(v["entrega_minor"]) == int(norte["precoMinor"]) and soma == int(v["total_minor"]) and
               v["entrega_zona"]["id"] == norte["id"], "o total nao e o subtotal mais a taxa", subtotal=v["subtotal_minor"],
               entrega=v["entrega_minor"], total=v["total_minor"])

        def confirmar():
            http, r = pedir("/internal/create-order", "agente", cart_id=v["cart_id"], total_esperado_minor=v["total_minor"],
                            entrega_esperada_minor=v["entrega_minor"], **rascunho)
            feitas = int(um("/*q:encomendas*/ SELECT count(*) FROM platform.orders_mirror WHERE contact_id = '%s';"
                            % cliente.contacto) or 0)
            return http, r, feitas

        norte = gravar_zona(norte, preco_minor=int(norte["precoMinor"]) + SUBIDA)
        http, r, feitas = confirmar()
        nova = [z["precoMinor"] for z in r.get("zonas") or [] if z["id"] == norte["id"]]
        exigir("a taxa que mudou", (http, r.get("motivo"), feitas) == (409, "taxa_mudada", 0) and nova == [norte["precoMinor"]],
               "encomendou, ou nao disse a taxa nova", http=http, recusa=r.get("motivo"), taxa_nova=nova, encomendas=feitas)
        gravar_zona(norte, activa=False)
        rascunho["draft_version"] = 2
        http, r = pedir("/internal/propose-cart", "agente", **rascunho)
        oferecidas = [z["nome"] for z in r.get("zonas") or []]
        exigir("a zona desligada", (http, r.get("motivo")) == (400, "zona_indisponivel") and sul["nome"] in oferecidas and
               norte["nome"] not in oferecidas, "a zona desligada ainda serve, ou nao se deram as activas", http=http,
               recusa=r.get("motivo"), oferecidas=oferecidas)
    finally:
        with a_repor():
            desligar()
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("entregas: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_as_zonas()\n")
    # A `stock` primeiro: as chamadas do painel ao COM sao as dela, e o ACTOR daqui fica por cima.
    return texto.replace(conversa.ANCORA, stock.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
