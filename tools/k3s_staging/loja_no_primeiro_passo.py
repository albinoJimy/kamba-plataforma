"""Uma loja que parou antes de existir, vista e decidida pela consola, em `staging` (KAM-537, ponto c).

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. Quatro registos ficticios, sem loja:

1. dois param no `tenant_e_caso`, e a volta **instalada** do `onboarding-lote` abre-lhes o caso; um terceiro ainda esta a
   tentar, e um quarto ja saiu da criacao;
2. a leitura `por-nascer` mostra os dois que pararam, com o passo e a causa, e nenhum dos outros;
3. manda-se repetir um e desfazer o outro, e fica escrito quem decidiu;
4. o lote instalado faz nascer o repetido, com a chave de LLM e a conta de atendimento **verdadeiras** de `staging`, e
   fecha o desfeito sem loja nenhuma;
5. no fim o que nasceu cancela-se, e o lote apaga a chave, a conta e os segredos dele.

**Limites.** A paragem escreve-se a mao: fazer a base recusar a linha tres vezes pedia mexer numa tabela que as lojas
verdadeiras usam. A falha verdadeira corre em `packages/core-ts/tests_bd/ciclo_do_provisionamento.bd.test.ts`. As leituras e
as decisoes sao as da consola, com o papel dela, mas sem a consola: a chave de uma pessoa nao entra aqui, e quem decide fica
escrito como `medicao-kam-537`. A consola inteira corre em
`db/tests_pagamentos/test_uma_pessoa_decide_a_loja_por_nascer.py`.

**O que fica em `staging`.** Os registos cancelados, as decisoes e a loja ficticia desfeita, que sao historico e nao se
apagam. Uma corrida morta a meio deixa registos `Medicao KAM-537`: correr a medicao outra vez fecha-os.

`python -m k3s_staging --root .. loja-no-primeiro-passo --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

MEDICAO = r'''
LOJA_DA_MEDICAO = "Medicao KAM-537"
QUEM_DECIDE = "medicao-kam-537"
#: O lote passa de minuto a minuto. Nascer pede tres servicos, e uma tentativa falhada espera dois minutos (*proposta*).
ESPERA_DO_LOTE = 180
ESPERA_DA_SAGA = 360


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def registo(rotulo, fase, passo, tentativa, desde="0 s"):
    """Um registo sem loja e com o primeiro passo por fazer. Sem documentos entregues, nenhum aviso sai ao dono."""
    marca = "medicao-537-%s-%s" % (rotulo, TRACO)
    return um("""/*q:registo*/ WITH c AS (
        INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
        VALUES ('%(fase)s', 'convite', '%(loja)s %(r)s', 'mercearia', decode(md5('%(m)s'), 'hex'), sha256('%(m)s'), decode(md5('%(m)s'), 'hex'),
                sha256('t%(m)s')) RETURNING id, tenant_id)
      INSERT INTO platform.provisioning_step (onboarding_id, tenant_id, step, status, attempt, error_code, atualizado_at)
      SELECT id, tenant_id, 'tenant_e_caso', '%(passo)s', %(n)d, 'medicao_kam_537', now() + interval '%(desde)s' FROM c RETURNING onboarding_id;"""
              % {"fase": fase, "loja": LOJA_DA_MEDICAO, "r": rotulo, "m": marca, "passo": passo, "n": tentativa, "desde": desde})


def por_nascer():
    """A leitura da consola, com o papel dela: so as linhas desta medicao saem daqui, para nenhum nome de loja ir ao relatorio."""
    linhas = json.loads("|".join(sql("/*q:por_nascer*/ SET ROLE kamba_breakglass; SELECT platform.breakglass_ler('por-nascer', '');")[0]))
    return [l for l in linhas if LOJA_DA_MEDICAO in json.dumps(l)]


def decidir(caso, decisao):
    """O texto da consola (`_NA_LOJA`): o contexto e a decisao na mesma transaccao, com o papel dela."""
    loja = um("/*q:loja_do_caso*/ SELECT tenant_id FROM platform.review_case WHERE id = '%s';" % caso)
    return sql("/*q:decidir*/ BEGIN; SET LOCAL ROLE kamba_breakglass; SELECT set_config('app.tenant_id', '%s', true); "
               "SELECT platform.revisao_saga_decidir('%s'::uuid, '%s', 'medicao em staging', '%s'); COMMIT;"
               % (loja, caso, decisao, QUEM_DECIDE))[-1][0]


def caso_de(onboarding):
    return um("/*q:caso_de*/ SELECT id FROM platform.review_case WHERE onboarding_id = '%s' AND tipo = 'saga' "
              "AND motivo_codigo = 'saga:tenant_e_caso';" % onboarding)


def como_esta(onboarding):
    """Fase, estado da loja, chave e conta presentes, e os passos com o estado de cada um."""
    return sql("/*q:como_esta*/ SELECT c.fase, coalesce(t.estado, 'sem loja'), t.litellm_key_id IS NOT NULL, t.chatwoot_account_id IS NOT NULL, "
               "(SELECT coalesce(string_agg(p.step || '=' || p.status, ' ' ORDER BY p.step), '') FROM platform.provisioning_step p "
               "WHERE p.onboarding_id = c.id) FROM platform.onboarding_case c LEFT JOIN platform.tenants t ON t.id = c.tenant_id "
               "WHERE c.id = '%s';" % onboarding)[0]


def quem_decidiu(onboarding):
    return sql("/*q:quem_decidiu*/ SELECT l.decisao, l.regra, (SELECT string_agg(a.actor_id, ' ') FROM platform.audit_log a "
               "WHERE a.tenant_id = r.tenant_id AND a.entity = 'review_case' AND starts_with(a.entity_id, r.id::text)) "
               "FROM platform.review_decision_log l JOIN platform.review_case r ON r.id = l.case_id WHERE r.onboarding_id = '%s';" % onboarding)


def fechar_os_ficticios():
    """Tambem os de uma corrida morta. O que tem decisao escrita e historico, e fica fechado."""
    casos = "(SELECT id FROM platform.onboarding_case WHERE nome_negocio LIKE '%s %%')" % LOJA_DA_MEDICAO
    sql("/*q:fechar_os_ficticios*/ BEGIN; "
        "UPDATE platform.onboarding_case SET fase = 'cancelado' WHERE id IN %(c)s AND fase NOT IN ('cancelado', 'abandonado', 'rejeitado'); "
        "DELETE FROM platform.review_case r WHERE r.onboarding_id IN %(c)s "
        "AND NOT EXISTS (SELECT 1 FROM platform.review_decision_log l WHERE l.case_id = r.id); COMMIT;" % {"c": casos})


def por_desfazer():
    return um("/*q:por_desfazer*/ SELECT count(*) FROM platform.provisioning_step p JOIN platform.onboarding_case c "
              "ON c.id = p.onboarding_id WHERE c.nome_negocio LIKE '%s %%' AND p.status <> 'compensado';" % LOJA_DA_MEDICAO)


def medir_o_primeiro_passo():
    fechar_os_ficticios()
    try:
        repetida, desfeita = (registo(r, "provisionando", "escalado", 3) for r in ("repetida", "desfeita"))
        # A hora no futuro segura-a: o lote so tenta outra vez dois minutos depois dela.
        a_tentar = registo("a tentar", "provisionando", "falhado", 1, "1 hour")
        registo("ja saiu", "aguarda_es", "escalado", 3)
        exigir("duas lojas paradas, escritas a mao", all(como_esta(x)[1] == "sem loja" for x in (repetida, desfeita)), "ja tinham loja")
        esperar(lambda: caso_de(repetida) and caso_de(desfeita), ESPERA_DO_LOTE)
        exigir("a volta instalada abriu os dois casos", bool(caso_de(repetida) and caso_de(desfeita)), "o lote nao os abriu")

        vistas = por_nascer()
        texto = json.dumps(vistas)
        exigir("a consola mostra as duas que pararam", len(vistas) == 2 and all(texto.count(caso_de(x)) == 1 for x in (repetida, desfeita))
               and texto.count("tenant_e_caso") == 2 and texto.count("medicao_kam_537") == 2, "nao as mostrou", quantas=len(vistas))
        exigir("e nenhuma que nao parou", "a tentar" not in texto and "ja saiu" not in texto, "mostrou um registo a mais")

        ditos = [decidir(caso_de(repetida), "repetir"), decidir(caso_de(desfeita), "desfazer")]
        exigir("repetir e desfazer aceites", ditos == ["loja_a_repetir", "loja_a_desfazer"], "a base respondeu outra coisa", ditos=ditos)
        exigir("a segunda decisao ja nao conta", decidir(caso_de(desfeita), "repetir") == "loja_por_nascer_ja_decidida", "decidiu-se duas vezes")
        escrito = [quem_decidiu(x) for x in (repetida, desfeita)]
        exigir("fica escrito quem decidiu", escrito == [[[d, "medicao em staging", QUEM_DECIDE]] for d in ("aprovar", "rejeitar")],
               "falta quem ou o motivo", escrito=escrito)
        exigir("decididas, saem da lista", por_nascer() == [], "continuam la")

        feitos = "chave_llm=concluido conta_atendimento=concluido entitlements=concluido tenant_e_caso=concluido"
        nascida = ["aguarda_es", "onboarding", "t", "t", feitos]
        esperar(lambda: como_esta(repetida) == nascida, ESPERA_DA_SAGA)
        visto = como_esta(repetida)
        exigir("a repetida nasceu inteira, pelo lote instalado", visto == nascida, "nao nasceu", visto=visto)
        fechada = ["cancelado", "sem loja", "f", "f", "tenant_e_caso=compensado"]
        esperar(lambda: como_esta(desfeita) == fechada, ESPERA_DO_LOTE)
        visto = como_esta(desfeita)
        exigir("a desfeita fechou sem loja", visto == fechada, "nao fechou", visto=visto)
        visto = como_esta(a_tentar)
        exigir("a que ainda tentava ficou como estava", visto == ["provisionando", "sem loja", "f", "f", "tenant_e_caso=falhado"], "mexeu-se", visto=visto)
    finally:
        with a_repor():
            fechar_os_ficticios()
            esperar(lambda: por_desfazer() == "0", ESPERA_DA_SAGA)
            restam = por_desfazer()
            emitir("a limpeza", restam == "0", passos_por_desfazer=restam)
            if restam != "0":
                raise Falhou("o lote ainda nao apagou a loja ficticia: volta a tentar sozinho, e ve-se em `saga_lojas_paradas`")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("loja-no-primeiro-passo: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_o_primeiro_passo()\n")
    return texto.replace(conversa.ANCORA, MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
