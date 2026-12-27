"""O stock escrito pelo dono em `staging` (KAM-390): o ficheiro CSV, o painel e o que o cliente ouve.

Ferramenta de medicao, nao gate: reusa o guiao do G2 (`jornada.guiao`), como a `definicoes`, e limpa os contactos
sinteticos no fim como ele. **Muda o stock de dois produtos da loja de ensaio enquanto corre** (cerca de tres
minutos) e repoe os dois. Nao corras o `loja_staging semear` ao mesmo tempo: ele repoe o stock que aqui se mede.

1. as tres flags estao ligadas nos Pods, e nenhuma importacao esta a meio;
2. um ficheiro com um produto novo, um que existe e uma linha com o preco errado: entram duas, a terceira fica no
   relatorio e nao na base; o mesmo ficheiro outra vez nao escreve nada;
3. um cliente pesquisa a familia das peliculas; o dono poe a zero a ultima da pagina sem reservas; outro
   cliente faz a mesma pesquisa, e ela saiu da pagina ou passou para o fim, e entrou a que ficara de fora;
4. o cliente pede o artigo esgotado pelo nome: ouve que nao ha, sem carrinho e sem encomenda.

**Limites.** As escritas do dono sao as chamadas que o painel faz ao COM, com a credencial do Pod do painel: a pagina
nao se abre. A recusa abaixo do reservado nao se mede aqui (mede-a o `db/tests_entrada/test_importacao.py`). O
produto novo do ficheiro fica na loja em rascunho, sem categoria, e nenhum cliente o ve: nao ha rota que o apague.

`python -m k3s_staging --root .. stock --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, fecho, jornada, valores

MEDICAO = fecho.ENTREGA + r'''
ACTOR = "medicao-KAM-390"
DO_FICHEIRO = "stg-carregador"
NOVO = "med-390-rascunho"
MAU = "med-390-mau"
PESQUISA = "que peliculas tem?"
FLAGS = (("com", "COM_STOCK_DO_DONO", "1"), ("onboarding-web", "COM_STOCK_DO_DONO", "1"),
         ("agr", "KAMBA_ESGOTADOS_NO_FIM", "ligada"))

def flag_do_pod(deployment, nome):
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/" + deployment, "-c", deployment, "--",
                    *(ESPEC["lancador"] + ["/bin/sh", "-c", 'printf %s "$' + nome + '"']), entrada="", tempo=60)
    return feito.stdout.strip() if feito.returncode == 0 else None


def no_com(rota, **corpo):
    corpo.update(actor={"kind": "dono", "id": ACTOR}, trace_id="medicao-" + TRACO)
    feito = no_pod("onboarding-web", NODE_COM, json.dumps({"rota": rota, "tenant": TENANT, "corpo": corpo}))
    try:
        r = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do painel nao respondeu (codigo %d)" % feito.returncode)
    if r["http"] != 200:
        raise Falhou("o COM recusou %s (HTTP %s)" % (rota, r["http"]))
    return r["corpo"].get("valor")  # publicar nao devolve nenhum


#: Os segundos que uma encomenda tem de ter antes de a loja a confirmar. Duas confirmacoes a menos de 30 s da criacao sao
#: um indicio de burla (`confirmacao_suspeita`), e uma pessoa demora mais do que isto (KAM-528).
SEGUNDOS_ATE_CONFIRMAR = 35


def dar_tempo(onde):
    """O SQL que espera o que falta a encomenda mais nova de `onde`. Vai antes da confirmacao, no mesmo pedido a base."""
    return ("DO $$ BEGIN PERFORM pg_sleep(greatest(0, %d - extract(epoch FROM clock_timestamp() - max(o.criado_at)))) "
            "FROM platform.orders_mirror o WHERE o.tenant_id = '%s' AND %s; END $$; "
            % (SEGUNDOS_ATE_CONFIRMAR, TENANT, onde))


def oferta(sku):
    return no_com("/internal/get-offer", sku=sku)


def gravar_stock(sku, quantidade):
    """Como o painel: le a versao e grava so o stock, sem tocar no preco."""
    return no_com("/internal/update-offer", sku=sku, versao=oferta(sku)["versao"], stock=quantidade)


def ajustes():
    """As linhas `stock.adjust` desta corrida: o `audit_log` diz quem mudou."""
    return int(um("/*q:ajustes*/ SELECT count(*) FROM platform.audit_log WHERE tenant_id = '%s' "
                  "AND action = 'stock.adjust' AND actor_type = 'owner' AND actor_id = '%s' AND criado_at >= '%s';"
                  % (TENANT, ACTOR, COMECO)) or 0)


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def repor(antes, posto):
    """Cada quantidade de antes. So desfaz a nossa: se outra mao gravou a meio, a escolha dela fica.
    Escreve tudo antes de imprimir: com o `ssh` caido, a primeira linha impressa rebenta."""
    ficou = {}
    for sku, quantidade in posto.items():
        try:
            ficou[sku] = oferta(sku)["stockQuantidade"]
            if ficou[sku] != antes[sku] and ficou[sku] == quantidade:
                ficou[sku] = gravar_stock(sku, antes[sku])["stockQuantidade"]
        except Falhou:
            ficou[sku] = None
    for sku in ficou:
        emitir("reposicao", ficou[sku] == antes[sku], sku=sku, stock=ficou[sku], antes=antes[sku])
    por_repor = [sku for sku in ficou if ficou[sku] != antes[sku]]
    if por_repor:
        raise Falhou("o stock nao voltou ao de antes em: " + ", ".join(por_repor))


def medir_o_ficheiro(antes, posto):
    linhas = ["sku;nome;categoria;preco_tipo;preco_kz;stock", "%s;Medicao %s;;fixo;1500;5" % (NOVO, TRACO),
              "%s;;;;;%d" % (DO_FICHEIRO, antes[DO_FICHEIRO] + 1), "%s;Medicao;;fixo;12,50;5" % MAU]
    pedido = {"conteudo_base64": base64.b64encode("\n".join(linhas).encode()).decode(), "publicar": False,
              "preco_maximo_minor": "100000000", "confirmar_variacao": False, "repetir": False}
    ja_havia = um("/*q:novo*/ SELECT count(*) FROM platform.offer_terms WHERE tenant_id = '%s' AND sku = '%s';"
                  % (TENANT, NOVO)) not in ("", "0")
    posto[DO_FICHEIRO] = antes[DO_FICHEIRO] + 1
    r = no_com("/internal/import-catalog", **pedido)
    exigir("o ficheiro e aceite", r["resultado"] == "aceite", "nao foi aceite", resultado=r["resultado"])
    feita = esperar(lambda: [i for i in [no_com("/internal/get-import")] if i and i["estado"] == "concluida"], 60)
    if not feita:
        # Ainda pode escrever depois do `repor`, que le o stock de agora: o lote nao mede por cima.
        POR_REPOR.append("importacao")
        raise Falhou("a importacao nao acabou em 60 s")
    i = feita[0]
    recusadas = [[l["numero"], l["sku"], l["motivo"]] for l in i["recusadas"]]
    escritas = [i["criadas"], i["actualizadas"]]
    # Na segunda corrida o rascunho ja existe, e a linha dele actualiza-o.
    exigir("o relatorio do ficheiro", escritas == ([0, 2] if ja_havia else [1, 1]) and
           recusadas == [[4, MAU, "preco_invalido"]], "o relatorio nao e o esperado", importacao_id=i["id"],
           criadas=i["criadas"], actualizadas=i["actualizadas"], recusadas=recusadas, ja_havia=ja_havia)
    na_base = sql("/*q:ficheiro*/ SELECT sku, stock_quantidade, preco_minor, estado FROM platform.offer_terms "
                  "WHERE tenant_id = '%s' AND sku IN ('%s', '%s', '%s') ORDER BY sku;"
                  % (TENANT, NOVO, MAU, DO_FICHEIRO))
    visto = {l[0]: l[1:] for l in na_base}
    exigir("o ficheiro na base", MAU not in visto and visto.get(NOVO) == ["5", "150000", "rascunho"] and
           visto.get(DO_FICHEIRO, [None])[0] == str(antes[DO_FICHEIRO] + 1), "a base nao tem o que o ficheiro diz",
           linhas=visto)
    registos = ajustes()
    outra = no_com("/internal/import-catalog", **pedido)
    exigir("o mesmo ficheiro outra vez", outra["resultado"] == "repetida" and ajustes() == registos > 0,
           "a repeticao escreveu", resultado=outra["resultado"], ajustes=registos)


def resposta(cliente, desde):
    """`(reply_id, texto e lista, tem botao de confirmar)` da ultima resposta do AGR. O texto nunca se imprime."""
    linhas = esperar(lambda: sql(
        "/*q:resposta*/ SELECT reply_id, encode(convert_to(coalesce(texto, '') || ' ' || coalesce(lista::text, ''), "
        "'UTF8'), 'hex'), botoes::text LIKE '%%confirm:%%' FROM platform.agent_replies WHERE contact_id = '%s' "
        "AND criado_at > '%s' ORDER BY criado_at DESC LIMIT 1;" % (cliente.contacto, desde)), 60)
    if not linhas:
        raise Falhou("o AGR nao respondeu")
    return linhas[0][0], bytes.fromhex(linhas[0][1]).decode(), linhas[0][2] == "t"


def pesquisar(rotulo, familia):
    """Um contacto novo faz a pesquisa. Devolve-o, com os `sku` da resposta pela ordem em que la estao."""
    cliente = Cliente()
    cliente.consentir(PESQUISA)
    ident, corpo, _ = resposta(cliente, cliente.escritas[0])
    ordem = sorted((s for s in familia if familia[s] in corpo), key=lambda s: corpo.index(familia[s]))
    emitir(rotulo, bool(ordem), reply_id=ident, ordem=ordem)
    return cliente, ordem


def medir_a_pesquisa(antes, posto):
    # Em hexadecimal, porque os nomes levam acentos.
    familia = {l[0]: bytes.fromhex(l[1]).decode() for l in sql(
        "/*q:familia*/ SELECT sku, encode(convert_to(nome, 'UTF8'), 'hex') FROM platform.v_oferta_viva "
        "WHERE tenant_id = '%s' AND publicado AND sku LIKE 'stg-pelicula-%%' ORDER BY sku;" % TENANT)}
    _, ordem = pesquisar("a pesquisa antes", familia)
    fora = [s for s in familia if s not in ordem]
    if len(ordem) < 2 or not fora:
        raise Falhou("inconclusivo: a pagina mostra %d de %d da familia" % (len(ordem), len(familia)))
    # A ultima da pagina que se pode por a zero: o COM recusa um stock abaixo do reservado.
    for esgotar in reversed(ordem):
        actual = oferta(esgotar)
        if actual["stockQuantidade"] and actual["stockReservada"] in (0, "0"):
            break
    else:
        raise Falhou("inconclusivo: nenhuma da pagina tem stock declarado e livre de reservas")
    antes[esgotar] = actual["stockQuantidade"]
    registos = ajustes()
    posto[esgotar] = 0
    gravada = gravar_stock(esgotar, 0)
    nivel = um("/*q:nivel*/ SELECT stock_nivel FROM platform.v_oferta_viva WHERE tenant_id = '%s' AND sku = '%s';"
               % (TENANT, esgotar))
    mesmo_preco = (gravada["precoTipo"], gravada["precoMinor"]) == (actual["precoTipo"], actual["precoMinor"])
    exigir("o dono poe a zero", gravada["stockQuantidade"] == 0 and mesmo_preco and nivel == "esgotado" and
           ajustes() == registos + 1, "a quantidade, o nivel, o preco ou o registo nao batem", sku=esgotar,
           nivel=nivel, mesmo_preco=mesmo_preco, ajustes=ajustes() - registos)
    cliente, depois = pesquisar("a pesquisa depois", familia)
    desceu = esgotar not in depois or depois[-1] == esgotar
    exigir("o esgotado desce", desceu and bool(set(fora) & set(depois)), "ficou a frente de quem tem stock",
           esgotado=esgotar, antes=ordem, depois=depois)
    cliente.escrever("quero comprar " + familia[esgotar])
    cliente.exigir_saida("a compra do esgotado")
    ident, corpo, confirmar = resposta(cliente, cliente.escritas[-1])
    falta = "sem stock" in corpo or "unidades suficientes" in corpo
    encomendas = int(um("/*q:encomendas*/ SELECT count(*) FROM platform.orders_mirror WHERE contact_id = '%s';"
                        % cliente.contacto) or 0)
    exigir("o cliente ouve que nao ha", falta and not confirmar and encomendas == 0,
           "o esgotado vendia-se, ou nao se disse que falta", reply_id=ident, diz_que_falta=falta,
           nomeia_o_artigo=familia[esgotar] in corpo, botao_de_confirmar=confirmar, encomendas=encomendas)


def medir_o_stock():
    global COMECO
    COMECO = um("/*q:relogio*/ SELECT clock_timestamp();")
    flags = {"%s:%s" % (s, n): flag_do_pod(s, n) for s, n, _ in FLAGS}
    exigir("as flags em staging", all(flags["%s:%s" % (s, n)] == v for s, n, v in FLAGS), "falta uma flag", flags=flags)
    em_curso = um("/*q:em-curso*/ SELECT count(*) FROM platform.catalog_imports WHERE tenant_id = '%s' "
                  "AND estado = 'em_curso';" % TENANT)
    exigir("nenhuma importacao a meio", em_curso == "0", "ha uma em curso", em_curso=em_curso)
    antes, posto = {DO_FICHEIRO: oferta(DO_FICHEIRO)["stockQuantidade"]}, {}
    if antes[DO_FICHEIRO] is None:
        raise Falhou("inconclusivo: %s sem stock declarado, e um stock por declarar nao se repoe" % DO_FICHEIRO)
    try:
        medir_o_ficheiro(antes, posto)
        medir_a_pesquisa(antes, posto)
    finally:
        with a_repor():
            repor(antes, posto)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("stock: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_stock()\n")
    return texto.replace(conversa.ANCORA, MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
