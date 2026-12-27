"""Os avisos da Meta sobre o numero da loja em `staging` (KAM-441), com avisos simulados e assinados como os da Meta.

Ferramenta de medicao, nao gate: reusa o guiao do G2. O aviso entra pela porta do `gwy`, e o que se le e a base:

1. a flag esta nos tres processos que enviam, e a conta da Meta da loja de ensaio nao tem outro numero;
2. um tipo que ninguem conhece fica registado e nao muda nada;
3. uma restricao de comecar conversas poe o canal `restrito`, e o dono (ficticio) le-o; outra mais antiga nao a desfaz;
4. com as respostas proibidas, o cliente escreve e nada sai; reposto o numero, a resposta sai;
5. a coexistencia suspensa desliga o canal, e a reposicao volta a liga-lo.

**Limites.** Nenhum aviso vem da Meta: mede-se o que a KAMBA faz com ele. A qualidade nao se mede, porque a Meta so a da
a quem a pergunta. Nenhum numero fica parado dez minutos, e por isso nem o SMS ao dono nem o alerta P1 saem (sao pagos).

**O que muda em `staging`.** O canal volta ao que era, com os avisos que tinha. Ficam as linhas do `channel_quality_log`,
que ninguem pode apagar. Enquanto corre, o dono verdadeiro e atendido como cliente, e a loja de ensaio nao responde durante
cerca de tres minutos. Nao corras isto durante uma instalacao nem com outra medicao.

`python -m k3s_staging --root .. avisos-da-meta --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
#: Quanto dura a proibicao de responder: tem de caducar antes de a coexistencia voltar.
PROIBICAO_S = 75
PROCESSOS = ("worker-canal-entrada", "worker-canal-consumidor", "worker-canal-hnd")


def aviso_da_meta(evento, atraso_s=0, **valor):
    """Assinado pelo Pod do `gwy`, como uma mensagem. O `atraso_s` da-lhe uma data mais antiga."""
    corpo = json.dumps({"object": "whatsapp_business_account", "entry": [{
        "id": WABA, "time": int(time.time()) - atraso_s,
        "changes": [{"field": "account_update", "value": dict(valor, event=evento, medicao=TRACO)}]}]})
    feito = no_pod("gwy", ESPEC["node"], corpo)
    if feito.returncode != 0 or feito.stdout.strip()[-3:] != "200":
        raise Falhou("o GWY recusou o aviso assinado (codigo %d)" % feito.returncode)


def restricao(tipo, segundos, atraso_s=0):
    aviso_da_meta("ACCOUNT_RESTRICTION", atraso_s, restriction_info=[
        {"restriction_type": tipo, "expiration": int(time.time()) + segundos}])


def estado_do_canal():
    return sql("/*q:estado_do_canal*/ SELECT estado, coalesce(motivo_restricao, ''), "
               "coalesce(avisos_meta->'iniciar_conversas'->>'ate', '') FROM platform.tenant_channels "
               "WHERE tenant_id = '%s' AND phone_number_id = '%s';" % (TENANT, TELEFONE_ID))[0]


def registados(texto):
    """Quantos ha ao todo: a linha guarda a data da Meta, e nao a hora a que chegou."""
    return int(um("/*q:registados*/ SELECT count(*) FROM platform.channel_quality_log WHERE tenant_id = '%s' "
                  "AND evento = 'account_update' AND starts_with(valor_novo, '%s');" % (TENANT, texto)) or 0)


def exigir_estado(rotulo, *esperado):
    esperar(lambda: tuple(estado_do_canal()[:2]) == esperado, 60)
    visto = tuple(estado_do_canal()[:2])
    exigir(rotulo, visto == esperado, "o canal nao ficou como devia", esperado=esperado, visto=visto)


def respostas_de(cliente, desde):
    return sql("/*q:respostas_de*/ SELECT r.reply_id, r.entregue_at IS NOT NULL, count(o.id) FROM platform.agent_replies r "
               "LEFT JOIN platform.outbound_messages o ON o.tenant_id = r.tenant_id AND o.idempotency_key = r.chave "
               "WHERE r.contact_id = '%s' AND r.criado_at > '%s' GROUP BY 1, 2;" % (cliente.contacto, desde))


def medir_as_restricoes(dono):
    desde = um("/*q:relogio*/ SELECT clock_timestamp();")
    antes, vistos = estado_do_canal(), registados("MEDICAO_DE_TIPO_NOVO")
    aviso_da_meta("MEDICAO_DE_TIPO_NOVO")
    exigir("um tipo desconhecido fica registado", bool(esperar(lambda: registados("MEDICAO_DE_TIPO_NOVO") > vistos, 60))
           and estado_do_canal() == antes, "nao se registou, ou mudou o canal")
    restricao("RESTRICTED_BIZ_INITIATED_MESSAGING", 3600)
    exigir_estado("nao pode comecar conversas", "restrito", "policy")
    lido = esperar(lambda: int(um("/*q:ao_dono*/ SELECT count(*) FROM platform.agent_replies WHERE contact_id = '%s' AND criado_at > '%s' "
                                  "AND position('a sua loja' in texto) > 0;" % (dono.ficticio.contacto, desde)) or 0), 360)
    exigir("o dono le-o", bool(lido), "nenhuma mensagem ao dono sobre o numero")
    ate = estado_do_canal()[2]
    vistos = registados("ACCOUNT_RESTRICTION")
    restricao("RESTRICTED_BIZ_INITIATED_MESSAGING", 7200, atraso_s=1800)
    chegou = esperar(lambda: registados("ACCOUNT_RESTRICTION") > vistos, 60)
    exigir("um aviso mais antigo nao desfaz o mais recente", bool(chegou) and estado_do_canal()[2] == ate,
           "o prazo mudou, ou o aviso nao chegou")


def medir_as_respostas(cliente):
    proibido = time.monotonic()
    restricao("RESTRICTED_CUSTOMER_INITIATED_MESSAGING", PROIBICAO_S)
    # O envio le a base de cada vez: basta que o aviso ja la esteja.
    guardado = esperar(lambda: um("/*q:proibido*/ SELECT avisos_meta->'responder'->>'activo' FROM platform.tenant_channels "
                                  "WHERE tenant_id = '%s' AND phone_number_id = '%s';" % (TENANT, TELEFONE_ID)) == "true", 20)
    exigir("nao pode responder", bool(guardado), "o aviso nao se guardou")
    cliente.escrever("quero carregador")
    desde = cliente.escritas[-1]
    presas = esperar(lambda: respostas_de(cliente, desde), PROIBICAO_S - 10)
    time.sleep(5)
    presas = respostas_de(cliente, desde)
    if time.monotonic() - proibido > PROIBICAO_S:
        raise Falhou("inconclusivo: a proibicao acabou antes de se ler a resposta; repita")
    exigir("a resposta fica por sair", bool(presas) and all(r[1] == "f" and r[2] == "0" for r in presas),
           "saiu, ou o assistente nao respondeu",
           respostas=[{"reply_id": r[0], "entregue": r[1] == "t", "envios": int(r[2])} for r in presas])
    aviso_da_meta("ACCOUNT_OFFBOARDED")
    exigir_estado("a coexistencia suspensa desliga", "desligado", "policy")
    time.sleep(max(0, PROIBICAO_S + 2 - (time.monotonic() - proibido)))
    aviso_da_meta("ACCOUNT_RECONNECTED")
    exigir_estado("a reposicao volta a ligar", "restrito", "policy")
    saiu = esperar(lambda: any(r[2] != "0" for r in respostas_de(cliente, desde)), 60)
    exigir("a resposta que faltava sai", bool(saiu), "o cliente continua sem resposta", contact_id=cliente.contacto)


def medir_os_avisos_da_meta():
    flags = {p: flag_do_pod(p, "KAMBA_AVISOS_DA_META") for p in PROCESSOS}
    exigir("a flag", set(flags.values()) == {"ligada"}, "falta a flag num dos tres", flags=flags)
    numeros = int(um("/*q:numeros*/ SELECT count(*) FROM platform.tenant_channels WHERE waba_id = '%s';" % WABA))
    exigir("um so numero nesta conta", numeros == 1, "os avisos chegavam a outro numero", numeros=numeros)
    onde = "WHERE tenant_id = '%s' AND phone_number_id = '%s'" % (TENANT, TELEFONE_ID)
    guardado = um("/*q:guardar*/ SELECT encode(convert_to(jsonb_build_object('estado', estado, 'motivo', motivo_restricao, 'avisos', "
                  "avisos_meta)::text, 'UTF8'), 'hex') FROM platform.tenant_channels %s;" % onde)
    antes = json.loads(bytes.fromhex(guardado).decode())
    exigir("a loja comeca sem avisos", antes["estado"] == "ativo" and not any(a.get("activo") for a in antes["avisos"].values()),
           "o numero ja estava parado ou limitado", estado=antes["estado"])
    cliente = Cliente()
    cliente.consentir("ola")
    with dono_desviado() as dono:
        try:
            medir_as_restricoes(dono)
            medir_as_respostas(cliente)
        finally:
            with a_repor():
                # Os avisos que a medicao deixou guardam a data dela: sem isto, um verdadeiro mais antigo perdia-se.
                sql("/*q:repor*/ UPDATE platform.tenant_channels SET estado = 'ativo', motivo_restricao = %s, "
                    "avisos_meta = convert_from(decode('%s', 'hex'), 'UTF8')::jsonb->'avisos' %s;"
                    % ("'%s'" % antes["motivo"] if antes["motivo"] else "NULL", guardado, onde))
                sql("/*q:repor_a_coexistencia*/ UPDATE platform.channel_coexistence SET motivo_desligamento = NULL, desligado_em = NULL "
                    "WHERE tenant_id = '%s' AND motivo_desligamento = 'account_offboarded';" % TENANT)
                emitir("o canal reposto", estado_do_canal()[:2] == ["ativo", antes["motivo"] or ""])
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("avisos-da-meta: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_avisos_da_meta()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
