"""As definicoes da loja em `staging` (KAM-425): o silencio do dono, do COM ate a conversa.

Ferramenta de medicao, nao gate: reusa o guiao do G2 (`jornada.guiao`), como a `conversa`, e limpa o contacto
sintetico no fim como ele. **Muda a definicao da loja de ensaio inteira enquanto corre** (cerca de dois minutos) e
repoe-na sempre: a tabela so acrescenta, por isso repor e uma versao nova com o valor de antes.

A prova e a diferenca, na mesma conversa e com o mesmo silencio de seis minutos:

1. com o prazo de antes, a mensagem do cliente deixa a conversa no dono;
2. o prazo passa a cinco minutos, pela rota do COM que o painel chama, com a credencial do Pod do painel;
3. o dono acabou de escrever: a mensagem do cliente continua a deixar a conversa no dono;
4. o dono esta calado ha seis minutos: a mensagem do cliente devolve a conversa ao Assistente, que responde.

**Limites.** A resposta do dono e simulada na linha da conversa sintetica (`mode` e `last_human_activity_at`, o que
a maquina de modos escreve), e nao por um *echo* da Meta: o canal da loja de ensaio e `cloud_only`, onde um *echo*
nao transita. Os seis minutos andam pela base, como no `jornada_do_prazo`. A pagina do painel nao se abre.

`python -m k3s_staging --root .. definicoes --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

MEDICAO = r'''
CHAVE = "atendimento.silencio_dono_min"
PRAZO_NOVO = 5
SILENCIO = 6
SERVICOS = ("com", "onboarding-web", "worker-canal-entrada")

# No Pod do painel, pelo lancador: a chamada que o painel faz ao COM. A credencial nunca sai do Pod.
NODE_COM = """
let t = '';
for await (const p of process.stdin) t += p;
const e = JSON.parse(t);
const r = await fetch(process.env.ONBOARDING_COM_INTERNO_URL.replace(/\\/+$/, '') + e.rota, {
  method: 'POST', signal: AbortSignal.timeout(15000), body: JSON.stringify(e.corpo),
  headers: { 'content-type': 'application/json', 'x-kamba-tenant': e.tenant,
             'x-kamba-interno': process.env.KAMBA_SECRET_COM_INTERNAL_TOKEN },
});
process.stdout.write(JSON.stringify({ http: r.status, corpo: await r.json() }));
"""

# So a flag. O commit nao se le daqui: o lancador sobrepoe ao da imagem o `KAMBA_COMMIT_SHA` do Secret, escrito no
# ultimo `segredos` e nao em cada instalacao. A release le-se na imagem do Pod.
NODE_FLAG = "process.stdout.write(JSON.stringify({ flag: process.env.KAMBA_DEFINICOES_DA_LOJA || null }));"


def lido_do_pod(deployment, codigo, entrada=""):
    feito = no_pod(deployment, codigo, entrada)
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod de %s nao respondeu (codigo %d)" % (deployment, feito.returncode))


def no_com(rota, **corpo):
    corpo.update(actor={"kind": "dono", "id": "medicao-KAM-425"}, trace_id="medicao-" + TRACO)
    return lido_do_pod("onboarding-web", NODE_COM, json.dumps({"rota": rota, "tenant": TENANT, "corpo": corpo}))


def definicao():
    r = no_com("/internal/store-settings")
    itens = [i for i in r["corpo"].get("valor", {}).get("itens", []) if i["chave"] == CHAVE] if r["http"] == 200 else []
    if not itens:
        raise Falhou("o COM nao deu a definicao (HTTP %s)" % r["http"])
    return itens[0]


def gravar(valor, versao):
    r = no_com("/internal/update-store-setting", chave=CHAVE, valor=valor, versao=versao)
    if r["http"] != 200:
        raise Falhou("o COM recusou a gravacao (HTTP %s)" % r["http"])
    return r["corpo"]["valor"]


def dono_respondeu(cliente, ha_minutos):
    """O que a maquina de modos escreve com a resposta do dono, so na conversa do contacto sintetico."""
    mudadas = sql("/*q:dono*/ UPDATE platform.conversations SET mode = 'dono', last_human_activity_at = "
                  "clock_timestamp() - interval '%d minutes' WHERE tenant_id = '%s' AND contact_id = '%s' "
                  "AND mode IN ('bot', 'dono') RETURNING id;" % (ha_minutos, TENANT, cliente.contacto))
    if len(mudadas) != 1:
        raise Falhou("a resposta simulada do dono mudou %d conversas, e nao uma" % len(mudadas))


def continua_no_dono(cliente, rotulo, texto):
    cliente.escrever(texto)
    desde = cliente.escritas[-1]
    lida = esperar(lambda: um("/*q:lida*/ SELECT count(*) FROM platform.conversations WHERE contact_id = '%s' "
                              "AND last_inbound_at >= to_timestamp(floor(extract(epoch FROM '%s'::timestamptz)));"
                              % (cliente.contacto, desde)) not in ("", "0"), 30)
    # Lida a mensagem, da-se ao Assistente tempo de sobra para responder, se a conversa fosse dele.
    time.sleep(15)
    respostas = int(um("/*q:respostas-desde*/ SELECT count(*) FROM platform.agent_replies WHERE contact_id = '%s' "
                       "AND criado_at > '%s';" % (cliente.contacto, desde)) or 0)
    modo = cliente.modo()
    ok = bool(lida) and modo == "dono" and respostas == 0
    emitir(rotulo, ok, contact_id=cliente.contacto, lida=bool(lida), modo=modo or None, respostas_do_agr=respostas)
    if not ok:
        raise Falhou("'%s': a conversa devia continuar no dono" % rotulo)


def repor(antes):
    """O valor de antes, numa versao nova. So desfaz a nossa: se outra pessoa gravou a meio, a escolha dela fica."""
    agora = definicao()
    if agora["versao"] == antes["versao"]:
        emitir("reposicao", True, mudou=False, versao=agora["versao"])
        return
    if agora["versao"] != antes["versao"] + 1 or agora["valor"] != PRAZO_NOVO:
        emitir("reposicao", False, versao=agora["versao"], valor=agora["valor"])
        raise Falhou("a definicao mudou por outra mao durante a medicao: nao se repos")
    depois = gravar(antes["valor"] if antes["daLoja"] else None, agora["versao"])
    igual = depois["valor"] == antes["valor"] and depois["daLoja"] == antes["daLoja"]
    emitir("reposicao", igual, mudou=True, versao=depois["versao"], valor=depois["valor"], da_loja=depois["daLoja"])
    if not igual:
        raise Falhou("a definicao nao voltou ao valor de antes")


def medir_as_definicoes():
    flags = {s: lido_do_pod(s, NODE_FLAG)["flag"] for s in SERVICOS}
    ligadas = all(f == "ligada" for f in flags.values())
    modo_do_canal = um("/*q:modo-do-canal*/ SELECT channel_mode FROM platform.tenant_channels "
                       "WHERE tenant_id = '%s' ORDER BY id LIMIT 1;" % TENANT)
    emitir("a flag em staging", ligadas, servicos=flags, canal=modo_do_canal)
    if not ligadas:
        raise Falhou("a flag KAMBA_DEFINICOES_DA_LOJA nao esta ligada nos tres servicos")
    antes = definicao()
    emitir("a definicao de antes", antes["valor"] > SILENCIO + 1, valor=antes["valor"], versao=antes["versao"],
           da_loja=antes["daLoja"])
    if antes["valor"] <= SILENCIO + 1:
        raise Falhou("o prazo de antes ja e curto: a medicao nao provava a diferenca")

    cliente = Cliente()
    cliente.consentir("Bom dia, que produtos tem?")
    dono_respondeu(cliente, SILENCIO)
    continua_no_dono(cliente, "prazo de antes, dono calado ha 6 min", "ainda estao ai?")
    try:
        nova = gravar(PRAZO_NOVO, antes["versao"])
        emitir("o prazo novo", nova["valor"] == PRAZO_NOVO, valor=nova["valor"], versao=nova["versao"])
        dono_respondeu(cliente, 0)
        continua_no_dono(cliente, "prazo novo, dono acabou de escrever", "obrigado")
        dono_respondeu(cliente, SILENCIO)
        cliente.escrever("que produtos tem?")
        cliente.exigir_modo("prazo novo, dono calado ha 6 min", "bot")
        emitir("prazo novo, dono calado ha 6 min", True, contact_id=cliente.contacto, modo="bot")
        cliente.exigir_saida("a resposta do Assistente depois do prazo novo")
        respostas = int(um("/*q:respostas-desde*/ SELECT count(*) FROM platform.agent_replies WHERE contact_id = '%s' "
                           "AND criado_at > '%s';" % (cliente.contacto, cliente.escritas[-1])) or 0)
        emitir("a resposta e do AGR", respostas > 0, respostas_do_agr=respostas)
        if not respostas:
            raise Falhou("a conversa voltou ao Assistente e ele nao respondeu")
    finally:
        with a_repor():
            repor(antes)
    registos = int(um("/*q:registo*/ SELECT count(*) FROM platform.audit_log WHERE tenant_id = '%s' "
                      "AND action = 'settings.update' AND entity_id IN ('%s:%d', '%s:%d');"
                      % (TENANT, CHAVE, antes["versao"] + 1, CHAVE, antes["versao"] + 2)) or 0)
    emitir("o registo de quem mudou", registos == 2, linhas_do_audit_log=registos)
    if registos != 2:
        raise Falhou("esperavam-se duas linhas `settings.update` no audit_log, e ha %d" % registos)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("definicoes: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_as_definicoes()\n")
    return texto.replace(conversa.ANCORA, MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
