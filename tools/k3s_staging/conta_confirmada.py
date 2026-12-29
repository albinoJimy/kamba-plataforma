"""A conta que o dono confirma, numa loja cujo dono nunca mudou, em `staging` (KAM-504).

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. A loja de ensaio nao serve: as outras
medicoes trocam-lhe o dono, e a base so da por confirmada a mudanca de um dono com 30 dias. Esta loja nasce aqui:

1. a loja `Medicao KAM-504`, com o dono, os quatro aceites, o nivel 1 e uma conta manual vazia. Activa-se e volta a
   `onboarding` na mesma transaccao: a data da activacao, que e o que o sinal pede, fica, e a loja nunca chega a vender;
2. duas mudancas de conta, pedidas e confirmadas pelas duas funcoes que o painel e o AGR chamam;
3. depois da volta instalada do `onboarding-lote`, que e de hora a hora: dois sinais confirmados, nenhum do tipo antigo,
   nenhum passo, o mesmo nivel e um so caso, com os dois.

**Corre-se duas vezes.** A primeira faz as mudancas e sai a dizer que falta a volta; a segunda, uma hora depois, le.

**O que nao prova.** A pagina do painel e o codigo escrito no WhatsApp: viram-se no telefone a 2026-12-29, na loja de
ensaio (`docs/evidencia/KAM-402.md`).

**O que muda em `staging`.** A loja fica, porque um aceite e um sinal nao se apagam, e fica um caso para uma pessoa ver.
Uma loja por base: correr outra vez le a mesma, e nao cria nem muda mais nada.

`python -m k3s_staging --root .. conta-confirmada --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

MEDICAO = r'''
import hashlib

LOJA_504, CASO_504, DONO_504 = ("00000000-0000-4000-8000-00000050400%d" % n for n in (1, 2, 3))
#: As mudancas da medicao; cada uma leva o IBAN e o codigo que dela derivam.
MUDANCAS = (1, 2)


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def iban_inventado(conta):
    """Uma conta que nao existe, com os algarismos de controlo certos."""
    bban = "%021d" % conta
    return "AO%02d%s" % (98 - int(bban + "102400") % 97, bban)


def nascer():
    """Tudo numa transaccao: ou a loja fica inteira, ou nao fica."""
    sql("""/*q:nascer*/ BEGIN;
      SELECT set_config('app.tenant_id', '%(l)s', true);
      INSERT INTO platform.tenants (id, tipo, nome) VALUES ('%(l)s', 'pme', 'Medicao KAM-504');
      INSERT INTO platform.onboarding_case (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
      VALUES ('%(c)s', '%(l)s', 'cancelado', 'convite', 'Medicao KAM-504', 'mercearia', '\\x00', sha256('medicao-504-nif'), '\\x00', sha256('medicao-504-tel'));
      INSERT INTO platform.contract_acceptance (onboarding_id, tenant_id, document_id, versao, doc_sha256, signatario_ref, otp_challenge_id, evidence_hash)
      SELECT '%(c)s', '%(l)s', v.document_id, v.versao, v.sha256, gen_random_uuid(), gen_random_uuid(), ''::bytea
        FROM (SELECT DISTINCT ON (tipo) document_id, versao, sha256 FROM platform.contract_document
               WHERE vigente_desde <= now() ORDER BY tipo, vigente_desde DESC) v;
      INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, resultado, versao_regras)
      VALUES ('%(c)s', '%(l)s', 'bi', 't/%(l)s/kyc_documento/medicao-504', sha256('medicao-504-kyc'), 'k1_ok', '1.0.0');
      INSERT INTO platform.contacts (contact_id, tenant_id) VALUES ('%(d)s', '%(l)s');
      SELECT platform.definir_dono('%(d)s', 'provisionamento');
      INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, estado)
      VALUES ('pme', '%(l)s', 'manual', 'm504' || replace(gen_random_uuid()::text, '-', ''), 'ativo');
      INSERT INTO platform.trust_level (tenant_id, nivel, tecto_pedido_minor, motivo, actor, versao_config)
      VALUES ('%(l)s', 1, 15000000, 'historico_independente', 'sistema:medicao-504', '2026-11-16.1');
      UPDATE platform.tenants SET estado = 'ativo' WHERE id = '%(l)s';
      UPDATE platform.tenants SET estado = 'onboarding' WHERE id = '%(l)s';
      COMMIT;""" % {"l": LOJA_504, "c": CASO_504, "d": DONO_504})


def na_loja(chamada):
    """Uma funcao da base com a loja no contexto, na sua transaccao."""
    return um("/*q:na_loja*/ WITH c AS MATERIALIZED (SELECT set_config('app.tenant_id', '%s', true) AS t) "
              "SELECT platform.%s FROM c WHERE c.t <> '';" % (LOJA_504, chamada))


def mudar_a_conta(n):
    codigo = hashlib.sha256(("%s %d" % (TRACO, n)).encode()).hexdigest()
    pedido = na_loja("conta_bancaria_pedir('BAI', 'Medicao KAM-504', '%s', '%s')" % (iban_inventado(n), codigo))
    feito = na_loja("conta_bancaria_confirmar('%s', '%s')" % (codigo, DONO_504))
    exigir("a mudanca %d pediu-se e confirmou-se" % n, (pedido, feito) == ("pedido", "aplicado"), "a base recusou", pedido=pedido, feito=feito)


def mudancas_feitas():
    return int(um("/*q:mudancas_feitas*/ SELECT count(*) FROM platform.payment_account_changes "
                  "WHERE tenant_id = '%s' AND aplicado_at IS NOT NULL;" % LOJA_504))


def medir_a_conta_confirmada():
    if um("/*q:existe*/ SELECT count(*) FROM platform.tenants WHERE id = '%s';" % LOJA_504) == "0":
        contratos = um("/*q:contratos*/ SELECT count(DISTINCT tipo) FROM platform.contract_document WHERE vigente_desde <= now();")
        exigir("ha quatro contratos em vigor", contratos == "4", "inconclusivo: sem eles nenhuma loja se activa", contratos=contratos)
        nascer()
    visto = sql("/*q:a_loja*/ SELECT t.estado, t.primeira_activacao_at IS NOT NULL, k.papel, k.papel_mudou_at IS NULL FROM platform.tenants t "
                "JOIN platform.contacts k ON k.contact_id = t.owner_contact_id WHERE t.id = '%s';" % LOJA_504)
    exigir("a loja ja se activou, e o dono nunca mudou", visto == [["onboarding", "t", "dono", "t"]], "a loja nao serve", visto=visto)
    for n in MUDANCAS[mudancas_feitas():]:
        mudar_a_conta(n)
    sinais = sql("/*q:sinais*/ SELECT tipo, severidade, detalhe->>'primeira_conta' FROM platform.ts_signal WHERE tenant_id = '%s' ORDER BY ocorrido_em;" % LOJA_504)
    exigir("cada mudanca e um sinal confirmado, e nenhum do tipo antigo",
           sinais == [["mudanca_de_conta_confirmada", "baixa", p] for p in ("true", "false")], "a base gravou outra coisa", sinais=sinais)
    por_ver = um("/*q:por_ver*/ SELECT count(*) FROM platform.ts_signal s WHERE s.tenant_id = '%s' AND NOT EXISTS (SELECT 1 FROM platform.review_case r "
                 "WHERE r.tenant_id = s.tenant_id AND r.evidencias @> jsonb_build_array(jsonb_build_object('tipo', 'ts_signal', 'ref', s.id::text)));" % LOJA_504)
    exigir("a volta do lote ja viu os dois sinais", por_ver == "0",
           "inconclusivo: a volta e de hora a hora; corra a medicao outra vez daqui a uma hora", por_ver=por_ver)
    casos = sql("/*q:casos*/ SELECT split_part(motivo_codigo, '.', 1), recomendacao, jsonb_array_length(jsonb_path_query_array(evidencias, "
                "'$[*] ? (@.tipo == \"ts_signal\")')) FROM platform.review_case WHERE tenant_id = '%s';" % LOJA_504)
    exigir("um so caso, com as duas", casos == [["sancao_suspensao:conta_confirmada", "investigar", "2"]], "nao foi um so", casos=casos)
    ficou = sql("/*q:ficou*/ SELECT (SELECT count(*) FROM platform.ts_sanction s WHERE s.tenant_id = l.tenant_id), l.nivel, "
                "l.desde < (SELECT min(s.criado_at) FROM platform.ts_signal s WHERE s.tenant_id = l.tenant_id) "
                "FROM platform.trust_level l WHERE l.tenant_id = '%s';" % LOJA_504)
    exigir("nenhum passo, e o mesmo nivel", ficou == [["0", "1", "t"]], "a loja foi penalizada", ficou=ficou)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("conta-confirmada: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_conta_confirmada()\n")
    return texto.replace(conversa.ANCORA, MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
