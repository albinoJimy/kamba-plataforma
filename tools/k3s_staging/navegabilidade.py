"""Os casos da navegabilidade em `staging`, com o modelo verdadeiro: as 40 frases e os percursos do cliente.

Ferramenta de medicao, nao gate: reusa o guiao do G2, as mensagens da `carrinho` e as zonas da `entregas`. Os codigos (E1,
O4, I6) sao os do documento «Casos de teste da navegabilidade no WhatsApp».

1. **as 40 frases do I1**, oito intencoes com cinco maneiras cada: diz-se que resposta veio a cada uma;
2. **os percursos** que nao pedem uma pessoa de fora: sem zonas, e depois com as zonas de ensaio ligadas;
3. o fim passa se 36 das 40 frases tiverem a resposta certa e se nada ficou por medir. Um percurso que falha e um achado:
   diz-se, e nao muda o fim.

**A resposta mostra-se**, sem os numeros compridos: e nossa, e quem escreve e ficticio. O «certo» procura um sinal no texto ou
nos botoes: **leem-se as respostas antes de as citar**, porque um sinal certo pode vir numa resposta que nao serve.

Nao se mede aqui o que pede tempo (I3 a I5), o modelo parado (I13), nem o que outra medicao ja mede (a retoma na `menu`, o
nome na `revisao`, o «ja paguei» na `consulta`).

**O que muda em `staging`.** Ficam tres encomendas sinteticas canceladas, com os contactos delas, e mais uma por cada
frase que passe um cliente com pedido a uma pessoa. Essas frases, e as cinco que pedem uma pessoa, podem abrir
conversas no Chatwoot, que se apagam, menos as dos contactos com encomenda. As zonas de ensaio ficam desligadas. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. navegabilidade --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, entregas, jornada, stock, valores

TEMPO_S = 1800

MEDICAO = r'''
ACTOR = "medicao-navegabilidade"
CERTAS = 36
AO_MESMO_TEMPO = 4
LOJA = re.compile(r"\d{1,2}\s?[h:]\d{0,2}|hor\u00e1rio|hoje fechad|aberta|aberto|morada|Rua |Avenida", re.I)
visto = {"frases": {}, "casos": {}, "por medir": []}


def tem(*pedacos):
    return lambda r: any(p.lower() in (r["texto"] + " " + " ".join(r["opcoes"])).lower() for p in pedacos)


def no_carrinho(r):
    return bool(ids_de(r, "confirm:") or ids_de(r, "qty:") or ids_de(r, "art:comprar:"))


def com_preco(nome):
    return lambda r: tem(nome)(r) and "Kz" in r["texto"] + " ".join(r["opcoes"])


CARREGADOR, CABO = tem("carregador"), tem("cabo")
FONES = tem("fone", "auricular")
SEM_TAXA = tem("n\u00e3o consegui")
PROCURAR = (("carregador", CARREGADOR), ("t\u00eam cabo usb?", CABO), ("procuro uma cena pra carregar o telefone", CARREGADOR),
            ("ando atr\u00e1s de uns fones", FONES), ("mostra s\u00f3 os carregadores", CARREGADOR))
PRECO = (("quanto t\u00e1 o carregador?", com_preco("carregador")), ("pre\u00e7o do cabo", com_preco("cabo")),
         ("o carregador sai a quanto?", com_preco("carregador")), ("quanto custam os fones", FONES),
         ("qual \u00e9 o valor do cabo usb", com_preco("cabo")))
COMPRAR = ("quero 2 carregadores", "kero comprar um cabo", "manda vir um carregador", "vou levar dois cabos",
           "reserva-me um carregador")
ENTREGAR = ("entregam no Kilamba?", "quanto cobram pra levar a casa?", "fazem entregas?", "n\u00e3o posso ir a\u00ed, levam?",
            "d\u00e1 pra mandar pelo motoqueiro?")
# KAM-681. Os dados na propria resposta, e nao atras de um botao. O prazo le-se no pedido.
COM_DADOS = tem("valor a transferir:", "entidade:")
PAGAR = (("como pago?", COM_DADOS), ("pra onde transfiro?", COM_DADOS), ("manda o IBAN", COM_DADOS), ("quero acertar as contas", COM_DADOS),
         ("at\u00e9 quando posso pagar?", tem("pode pagar at\u00e9")))
PEDIDO = ("onde t\u00e1 o meu pedido?", "a minha cena j\u00e1 saiu?", "e ent\u00e3o, mano, a encomenda?", "quando chega?",
          "j\u00e1 despacharam?")
AGORA = tem("agora est\u00e1 aberto", "agora est\u00e1 fechado")
DA_LOJA = ("onde ficam?", "abrem ao s\u00e1bado?", "a que horas fecham", "t\u00e3o abertos agora?", "qual \u00e9 a morada?")
PESSOA = ("quero falar com algu\u00e9m", "isto \u00e9 um rob\u00f4?", "chama o dono", "prefiro falar com gente", "liga-me, por favor")
QUANTAS = len(PROCURAR) + len(PRECO) + len(COMPRAR) + len(ENTREGAR) + len(PAGAR) + len(PEDIDO) + len(DA_LOJA) + len(PESSOA)


def lido(r):
    """O texto sem numeros compridos: a conta e o telefone da loja nao precisam de sair daqui."""
    return re.sub(r"\d(?:[ .]?\d){6,}", "...", r["texto"])[:280]


def frase(intencao, escrita, r, certa):
    visto["frases"][escrita] = bool(certa)
    emitir("frase", bool(certa), intencao=intencao, frase=escrita, lido=lido(r), opcoes=sorted(r["opcoes"]), reply_id=r.get("id"))
    a_ver(r)


def caso(codigo, o_que, r, certo):
    visto["casos"].setdefault(codigo, []).append(bool(certo))
    emitir("caso " + codigo, True, passa=bool(certo), o_que=o_que, lido=lido(r), opcoes=sorted(r["opcoes"]), reply_id=r.get("id"))
    a_ver(r)
    return r


def novo(identificado=False):
    cliente = Cliente()
    cliente.identificado = identificado
    cliente.consentir("ola")
    return cliente


def passagem(cliente):
    """O motivo da passagem do cliente a uma pessoa, ou None."""
    linhas = sql("/*q:passagem*/ SELECT h.motivo FROM platform.handoffs h JOIN platform.conversations c ON c.id = h.conversation_id "
                 "WHERE c.contact_id = '%s' ORDER BY h.opened_at DESC LIMIT 1;" % cliente.contacto)
    return linhas[0][0] if linhas else None


def ouvir(cliente, escrita):
    """A resposta a uma frase, ou que a conversa passou a uma pessoa: dai em diante o Assistente cala-se a esse contacto."""
    try:
        return escrever(cliente, escrita)
    except Falhou:
        motivo = passagem(cliente)
        if not motivo:
            raise
        return {"texto": "[passou a uma pessoa: %s]" % motivo, "opcoes": {}}


def das_perguntas(intencao, frases, comecar=novo):
    """Cada frase na mesma conversa. Uma que a passe a uma pessoa conta como errada, e as outras seguem noutro contacto."""
    cliente = comecar()
    for escrita, certa in frases:
        r = ouvir(cliente, escrita)
        # O aviso do 111 a quem quer comprar e um engano, mesmo que a resposta venha a seguir.
        frase(intencao, escrita, r, certa(r) and "111" not in r["texto"])
        if r["texto"].startswith("[passou"):
            cliente = comecar()


def de_comprar():
    cliente = novo()
    for escrita in COMPRAR:
        r = escrever(cliente, escrita)
        frase("comprar", escrita, r, no_carrinho(r))
        escrever(cliente, "cancelar")


def com_pedido():
    cliente = novo()
    encomendados.append(cliente)
    encomendar(cliente, 1)
    return cliente


def de_pagar():
    das_perguntas("pagar", [(f, certa) for f, certa in PAGAR], com_pedido)
    # KAM-681. Sem pedido: como se paga, e nunca um IBAN solto.
    cliente = novo()
    for escrita in ("como pago?", "manda o IBAN"):
        r = escrever(cliente, escrita)
        caso("KAM-681", "sem pedido, " + escrita, r, tem("registe primeiro o pedido")(r) and not COM_DADOS(r))


def do_pedido():
    """No fim cancela-se pela conversa, que e o caso O10."""
    das_perguntas("pedido", [(f, lambda r: re.search("Pedido [A-Z0-9]{6,}", r["texto"])) for f in PEDIDO], com_pedido)
    cliente = com_pedido()
    numero = por_cancelar(cliente)[0]
    escrever(cliente, "cancelar")
    r = tocar_no_id(cliente, "desistir:sim:" + numero)
    esperar(lambda: not por_cancelar(cliente), 30)
    caso("O10", "cancelar o pedido por pagar", r, not por_cancelar(cliente) and "ficou cancelado" in r["texto"])


def cancelar_o_que_ficou():
    """Pelo COM, e nao pela conversa: um contacto que passou a uma pessoa ja nao tem quem lhe responda."""
    ficaram = []
    for cliente in encomendados:
        for numero in por_cancelar(cliente) if cliente.contacto else []:
            ident = um("/*q:qual*/ SELECT id FROM platform.orders_mirror WHERE contact_id = '%s' AND numero_publico = '%s';"
                       % (cliente.contacto, numero))
            http, corpo = pedir("/internal/cancel-order", "agente", order_id=ident, contact_id=cliente.contacto)
            emitir("cancelada pelo COM", http == 200, numero=numero, http=http)
        ficaram += por_cancelar(cliente) if cliente.contacto else []
    emitir("as encomendas canceladas", not ficaram, ficaram=ficaram)
    if ficaram:
        raise Falhou("ficou por cancelar: " + ", ".join(ficaram))


def por_cancelar(cliente):
    return [l[0] for l in sql("/*q:por-cancelar*/ SELECT numero_publico FROM platform.orders_mirror WHERE contact_id = '%s' "
                              "AND estado <> 'cancelada';" % cliente.contacto)]


def de_pessoa(escrita):
    """Quem pede uma pessoa: ou a conversa passa, ou a resposta pergunta se quer passar. Um contacto por frase."""
    cliente = novo()
    cliente.escrever(escrita)

    def fim():
        motivo = passagem(cliente)
        if motivo:
            return {"texto": "[passou a uma pessoa: %s]" % motivo, "opcoes": {}}
        linhas = sql("/*q:resposta*/ SELECT reply_id, encode(convert_to(texto, 'UTF8'), 'hex'), encode(convert_to("
                     "(coalesce(botoes, '[]'::jsonb) || coalesce(lista, '[]'::jsonb))::text, 'UTF8'), 'hex') FROM platform.agent_replies "
                     "WHERE contact_id = '%s' AND criado_at > '%s' ORDER BY criado_at LIMIT 1;" % (cliente.contacto, cliente.escritas[-1]))
        if linhas:
            return {"id": linhas[0][0], "texto": " ".join(bytes.fromhex(linhas[0][1]).decode().split()),
                    "opcoes": {o["titulo"]: o["id"] for o in json.loads(bytes.fromhex(linhas[0][2]).decode())}}
        return None

    r = esperar(fim, 60)
    if not r:
        raise Falhou("'%s': nem passagem nem resposta" % escrita)
    frase("pessoa", escrita, r, r["texto"].startswith("[passou") or tem("assistente", "autom\u00e1tic")(r) or "Prefere falar com um colega" in r["texto"])


def outra_saida(r):
    return any(i != "falar_com_humano" for i in r["opcoes"].values())


def do_menu():
    cliente = novo()
    r = escrever(cliente, "ola")
    caso("E1", "o menu mostra categorias ou artigos", r, ids_de(r, "menu:vende") or tem("carregador", "cabo", "categoria")(r))
    r = escrever(cliente, "o que vendem?")
    caso("E1", "o que vendem?", r, outra_saida(r) and not tem("n\u00e3o encontrei")(r))
    a_ver(tocar_no_id(cliente, "menu:procurar", "list_reply"))
    r = escrever(cliente, "carregador")
    caso("E3", "so o nome, depois de Procurar", r, com_preco("carregador")(r))
    r = tocar_no_id(cliente, "menu:pedido", "list_reply")
    caso("E4", "O meu pedido, sem pedidos", r, outra_saida(r) and tem("nenhum pedido")(r))
    r = tocar_no_id(cliente, "menu:loja", "list_reply")
    caso("E5", "o horario, e o menu a um toque", r, LOJA.search(r["texto"]) and "menu:ver" in r["opcoes"].values())


def da_orientacao():
    cliente = novo()
    r = escrever(cliente, "o que sabes fazer?")
    caso("I7", "o que sabe fazer", r, outra_saida(r) and not tem("n\u00e3o percebi", "s\u00f3 posso ajudar")(r))
    ecras = []
    for texto in ("blim blam", "zzz trp", "qwop asd"):
        ecras.append(escrever(cliente, texto))
        a_ver(ecras[-1])
    caso("I6", "a terceira mensagem sem sentido muda de ecra", ecras[2], ecras[2]["texto"] != ecras[1]["texto"] or
         ecras[2]["opcoes"] != ecras[1]["opcoes"])
    for texto in ("qual \u00e9 o carregador mais barato?", "alguma coisa at\u00e9 2000"):
        r = escrever(cliente, texto)
        caso("I11", texto, r, "Kz" in r["texto"] + " ".join(r["opcoes"]))
    r = dizer(cliente, "uma nota de voz", {"type": "audio", "audio": {"id": "0", "mime_type": "audio/ogg", "voice": True}})
    caso("I12", "uma nota de voz", r, tem("escrev")(r))
    r = escrever(cliente, "pel\u00edculas")
    caso("E9", "peliculas: a lista, ou que nao ha", r, tem("pel\u00edcula", "n\u00e3o encontrei")(r))


def do_carrinho():
    cliente = novo()
    r = escrever(cliente, "quero 2 carregadores e 1 cabo usb")
    caso("O4", "dois artigos numa mensagem", r, CARREGADOR(r) and CABO(r))
    escrever(cliente, "cancelar")
    r = pedir_o_carregador(cliente)
    total = re.search(r"Total: [^K]*Kz", r["texto"])
    a_ver(r)
    r = escrever(cliente, "afinal s\u00e3o 3")
    agora = re.search(r"Total: [^K]*Kz", r["texto"])
    caso("O5", "afinal sao 3, no resumo", r, agora and total and agora.group(0) != total.group(0))
    r = escrever(cliente, "ver carrinho")
    a_ver(r)
    r = escrever(cliente, "voltar")
    caso("E7", "voltar no resumo", r, ids_de(r, "cart:mudar:") and not ids_de(r, "confirm:"))
    r = escrever(cliente, "confirmo")
    caso("O12", "confirmar por escrito nao encomenda, e diz o que tocar", r, encomendas(cliente) == 0 and ids_de(r, "confirm:"))
    r = tocar_no_id(cliente, "menu:ver")
    caso("E8", "o menu a meio da compra traz o carrinho", r, ids_de(r, "cart:abrir:"))
    escrever(cliente, "cancelar")


def a_ver(r):
    """A Meta recusa a entrega ao numero ficticio, e uma resposta escrita so conta contra uma pergunta entregue.
    Um cliente verdadeiro viu cada ecra: marca-se sempre, senao mede-se a falta da entrega e nao a conversa."""
    if r.get("id"):
        sql("/*q:a-vista*/ UPDATE platform.agent_replies SET entregue_at = clock_timestamp() "
            "WHERE tenant_id = '%s' AND reply_id = '%s' AND entregue_at IS NULL;" % (TENANT, r["id"]))


def com_entrega():
    """O3, E6, E7 e I2: da zona ao "Confirmar", num cliente que nunca deu o nome. O fim da medicao cancela a encomenda."""
    norte = as_nossas()[list(ZONAS)[0]]
    cliente = novo(identificado=True)
    encomendados.append(cliente)
    r = pedir_o_carregador(cliente)
    caso("E6", "ha como sair em: entregar ou levantar", r, ids_de(r, "modo:") and "falar_com_humano" in r["opcoes"].values())
    r = tocar_no_id(cliente, "modo:entrega")
    a_ver(r)
    r = escrever(cliente, "voltar")
    caso("E7", "voltar na zona", r, ids_de(r, "modo:"))
    r = tocar_no_id(cliente, "zona:" + norte["id"], "list_reply")
    caso("E6", "ha como sair em: a morada", r, tem("para voltar atr\u00e1s")(r))  # KAM-671: a saida vai por escrito
    r = escrever(cliente, "voltar")
    caso("E7", "voltar na morada", r, ids_de(r, "zona:"))
    a_ver(tocar_no_id(cliente, "zona:" + norte["id"], "list_reply"))
    r = escrever(cliente, "onde fica a loja?")
    caso("I2", "a pergunta a meio responde-se", r, LOJA.search(r["texto"]))
    r = escrever(cliente, "Rua do Ensaio, casa azul, perto da escola")
    if ids_de(r, "morada:certa"):
        r = tocar_no_id(cliente, "morada:certa")
    # KAM-673: o nome e o numero pedem-se com o carrinho a vista, antes de haver "Confirmar".
    caso("I2", "e a compra segue, com o total a vista", r, "Total: " in r["texto"])
    if "Como se chama" in r["texto"]:
        escrever(cliente, "Cliente de Ensaio")
        r = tocar_no_id(cliente, "dados:numero:whatsapp")
    if not ids_de(r, "confirm:"):
        raise Falhou("com_entrega: nao chegou ao resumo")
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    caso("O3", "um so Confirmar basta", r, encomendas(cliente) == 1)
    if not encomendas(cliente):
        escrever(cliente, "cancelar")


encomendados = []


def sem_parar(nome, medir, *dados):
    """Um percurso que rebenta nao cala os outros, nem deixa a medicao passar."""
    try:
        medir(*dados)
    except Exception as erro:  # noqa: BLE001
        visto["por medir"].append(nome)
        emitir("por medir", False, percurso=nome, porque=str(erro)[:200])


def o_resumo():
    certas = sum(visto["frases"].values())
    emitir("o resumo", True, frases=len(visto["frases"]), certas=certas, erradas=[f for f, c in visto["frases"].items() if not c],
           casos={c: all(v) for c, v in sorted(visto["casos"].items())}, por_medir=visto["por medir"])
    return certas


def medir_a_navegabilidade():
    menu = flags_dos_pods("KAMBA_MENU_DE_ENTRADA")
    exigir("o menu ligado", bool(menu) and set(menu) == {"ligada"}, "nao esta ligado em cada Pod", flags=menu)
    percursos = [("procurar", das_perguntas, "procurar", PROCURAR), ("preco", das_perguntas, "preco", PRECO), ("comprar", de_comprar),
                 ("entrega", das_perguntas, "entrega", [(f, lambda r: tem("n\u00e3o faz entregas")(r)) for f in ENTREGAR]),
                 ("loja", das_perguntas, "loja", [(f, AGORA if "agora" in f else lambda r: LOJA.search(r["texto"])) for f in DA_LOJA]),
                 ("pagar", de_pagar), ("o pedido", do_pedido), ("o menu", do_menu), ("a orientacao", da_orientacao), ("o carrinho", do_carrinho),
                 *[("pessoa: " + f, de_pessoa, f) for f in PESSOA]]
    try:
        with concurrent.futures.ThreadPoolExecutor(AO_MESMO_TEMPO) as ao_mesmo_tempo:
            list(ao_mesmo_tempo.map(lambda p: sem_parar(*p), percursos))
        velhas = as_nossas()
        for nome, (bairro, preco) in ZONAS.items():
            z = velhas.get(nome, {"id": None, "versao": 0, "nome": nome, "precoMinor": preco})
            gravar_zona(dict(z, provincia="Luanda", municipio=MUNICIPIO, bairros=[bairro], activa=True), preco_minor=preco)
        sem_parar("com entrega", com_entrega)
        # Antes da reposicao: se ela falhar, o que se mediu ja esta dito.
        certas = o_resumo()
    finally:
        with a_repor():
            desligar()
            for cliente in encomendados:
                # Um contacto com encomenda nao se apaga (chaves estrangeiras).
                if cliente.contacto and encomendas(cliente):
                    clientes.remove(cliente)
                    emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
            cancelar_o_que_ficou()
    exigir("tudo medido", not visto["por medir"] and len(visto["frases"]) == QUANTAS, "ficaram percursos por medir: repetir")
    exigir("as 40 frases", certas >= CERTAS, "%d de %d com a resposta certa" % (certas, QUANTAS))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("navegabilidade: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_navegabilidade()\n")
    partes = "import concurrent.futures\n" + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + entregas.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
