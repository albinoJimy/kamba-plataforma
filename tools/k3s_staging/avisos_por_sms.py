"""O SMS ao dono em `staging` (KAM-483): um pedido que o WhatsApp nao deixa avisar da um SMS, e so um.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e o dono sintetico, a compra e a limpeza da `avisos-ao-dono`.

1. a flag esta no `onboarding-web` e no `onboarding-lote`, e o lote tem as duas chaves;
2. um contacto sintetico fica no lugar do dono, com a janela fechada, e um numero confirmado, cifrado no Pod do lote;
3. uma encomenda nova fica por dar: ao meio-dia de amanha, o codigo instalado no lote manda um SMS;
4. uma segunda volta, a mesma hora, nao manda outro.

**Limites.** O fornecedor e o falso: nao sai SMS nenhum, e mede-se a decisao, as chaves e o registo na base. O codigo
que o dono recebe para confirmar o numero nao se mede aqui: sai tambem pelo falso, e ninguem o le. As voltas correm
num processo novo dentro do Pod, com a hora dada, para a medicao servir tambem de noite.

**Com `--a-serio`** o SMS sai pelo fornecedor escolhido e **custa dinheiro**: vai para o primeiro numero da lista autorizada, lido e cifrado
dentro do Pod do lote, e nenhum numero sai do no. So das 8 h as 20 h de Luanda. Se um pagamento antigo ja esperava pelo dono,
a volta do proprio lote pode mandar um segundo. So com a autorizacao de quem o recebe. `entregue` quer dizer aceite pelo
fornecedor: a chegada, o remetente e o texto ve-os quem tem o telefone.

**O que muda em `staging`.** O papel de dono e o numero para SMS voltam ao que eram. Fica **uma encomenda sintetica** por
pagar do `stg-carregador`, com o contacto dela. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. avisos-por-sms --ambiente staging --ssh <destino> --chave <chave> [--a-serio]`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, avisos_ao_dono, carrinho, consulta, conversa, jornada, pagamento, stock, valores

TEMPO_S = 900

MEDICAO = r'''
ACTOR = "medicao-KAM-483"
# Ficticio: a serie 900 000 nao esta atribuida, e o fornecedor e o falso.
NUMERO = "+244900000483"
# Na pasta do servico, com o ambiente do Pod. A volta e a do processo, so com a hora e a loja dadas.
NO_LOTE = """
import pg from "pg";
const { lerConfiguracao, opcoesDoConjunto, smsAoDono } = await import(process.cwd() + "/src/lote/processo.ts");
const { MetricasDoSms, voltaDoSmsAoDono } = await import("@kamba/core-ts/avisos");
const { tenant, numero } = JSON.parse(process.env.KAMBA_ENSAIO);
const config = lerConfiguracao(process.env);
const lote = new pg.Pool(opcoesDoConjunto(config.urlDoLote, "lote"));
const app = new pg.Pool(opcoesDoConjunto(config.urlDaApp, "app"));
const ditos = [];
// O numero autorizado le-se e cifra-se aqui, e nunca se devolve em claro.
const primeiro = () => {
  const n = (process.env.KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS ?? "").split(/[\\s,;]+/).filter(Boolean)[0] ?? "";
  return /^9[0-9]{8}$/.test(n) ? "+244" + n : n;
};
const log = { error: (c) => ditos.push(c.outcome) };
try {
  const o = await smsAoDono({ lote, app, ambiente: config.ambiente, env: process.env, metricas: new MetricasDoSms(), log });
  if (o === null) console.log(JSON.stringify({ ligado: false, ditos }));
  else if (numero) {
    const destino = numero === "autorizado" ? primeiro() : numero;
    const cifrado = destino === "" ? null : (await o.cifra.cifrar(tenant, destino)).toString("hex");
    console.log(JSON.stringify({ ligado: true, cifrado, fornecedor: o.sms.nome, ditos }));
  }
  else {
    const so = { query: async (sql) => ({ rows: (await lote.query(sql)).rows.filter((l) => l.tenant_id === tenant) }) };
    const amanha = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
    const agora = () => new Date(amanha + "T11:00:00.000Z");
    console.log(JSON.stringify({ ligado: true, ...(await voltaDoSmsAoDono({ ...o, lote: so, agora })), ditos }));
  }
} finally {
  await Promise.all([lote.end(), app.end()]);
}
"""
NA_PASTA_DO_LOTE = 'cd services/onboarding-web && KAMBA_ENSAIO="$1" exec node --input-type=module -e "$0"'
COLUNAS = ("endereco_enc", "verificado_at", "confirmacao_hash", "confirmacao_expira_em", "confirmacao_tentativas",
           "invalido_at", "motivo_invalido", "actualizado_at")


def no_lote(**pedido):
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/onboarding-lote", "-c", "onboarding-lote", "--",
                    *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA_DO_LOTE, NO_LOTE, json.dumps(dict(pedido, tenant=TENANT))]),
                    entrada="", tempo=90)
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do lote nao respondeu (codigo %d)" % feito.returncode)


def numero_de_antes():
    """A linha do numero para SMS desta loja, tal como esta, ou `None`."""
    campos = ", ".join("quote_nullable(%s)" % c for c in COLUNAS)
    linhas = sql("/*q:numero*/ SELECT %s FROM platform.owner_contacts WHERE tenant_id = '%s' AND canal = 'sms';" % (campos, TENANT))
    return linhas[0] if linhas else None


def por_o_numero(cifrado):
    sql("/*q:por_numero*/ INSERT INTO platform.owner_contacts (tenant_id, canal, endereco_enc, verificado_at, criado_at, actualizado_at) "
        "VALUES ('%s', 'sms', '\\x%s', now(), now(), now()) ON CONFLICT (tenant_id, canal) DO UPDATE SET endereco_enc = "
        "EXCLUDED.endereco_enc, verificado_at = now(), confirmacao_hash = NULL, confirmacao_expira_em = NULL, invalido_at = NULL, "
        "motivo_invalido = NULL;" % (TENANT, cifrado))


def repor_o_numero(antes, desde):
    """Os SMS desta medicao saem da base: contavam para o tecto do dia e calavam o proximo ao dono."""
    linha = "DELETE FROM platform.owner_contacts" if antes is None else (
        "UPDATE platform.owner_contacts SET " + ", ".join("%s = %s" % par for par in zip(COLUNAS, antes)))
    sql("/*q:repor_numero*/ BEGIN; DELETE FROM platform.owner_notices WHERE tenant_id = '%s' AND canal = 'sms' AND criado_at > '%s'; "
        "%s WHERE tenant_id = '%s' AND canal = 'sms'; COMMIT;" % (TENANT, desde, linha, TENANT))


def sms_desde(desde):
    return [l[0] for l in sql("/*q:sms*/ SELECT estado FROM platform.owner_notices WHERE tenant_id = '%s' AND canal = 'sms' "
                              "AND criado_at > '%s';" % (TENANT, desde))]


def sms_da_medicao():
    """Os da volta daqui, que corre com a hora de amanha. A do proprio lote, a horas de agora, manda outro por um pagamento
    que ja esperava pelo dono: a 2026-12-25 saiu assim um segundo SMS, certo, e a medicao reprovou."""
    return [l[0] for l in sql("/*q:sms_da_medicao*/ SELECT estado FROM platform.owner_notices WHERE tenant_id = '%s' "
                              "AND canal = 'sms' AND criado_at > now() + interval '1 minute';" % TENANT)]


def medir_o_sms(cliente, dono, desde):
    por_o_numero(no_lote(numero=O_NUMERO)["cifrado"])
    fechar_a_janela(dono)
    encomenda = encomenda_nova(cliente)
    ficou = esperar(lambda: (linha_de(encomenda[0]) or [""])[0] == "guardado", 120)
    exigir("a encomenda fica por dar", bool(ficou), "o aviso nao ficou guardado", linha=linha_de(encomenda[0]))
    volta = no_lote()
    exigir("um SMS", sms_da_medicao() == ["entregue"], "nao saiu um SMS, e um so", volta=volta, sms=sms_da_medicao())
    volta = no_lote()
    exigir("e so um", sms_da_medicao() == ["entregue"] and volta.get("falhas") == 0, "a segunda volta mandou outro, ou falhou",
           volta=volta, sms=sms_da_medicao())


def medir_os_avisos_por_sms():
    flags = {s: flag_do_pod(s, "KAMBA_AVISOS_POR_SMS") for s in ("onboarding-web", "onboarding-lote")}
    exigir("a flag", set(flags.values()) == {"ligada"}, "falta a flag num dos dois", flags=flags)
    if A_SERIO and not 8 <= time.gmtime(time.time() + 3600).tm_hour < 20:
        raise Falhou("a serio, so das 8 h as 20 h de Luanda")
    lote = no_lote(numero=O_NUMERO)
    exigir("o lote esta ligado", lote["ligado"], "falta uma chave no lote", ditos=lote.get("ditos"))
    if A_SERIO:
        exigir("o fornecedor verdadeiro", lote["fornecedor"] != "fake" and bool(lote["cifrado"]),
               "o lote esta no falso, ou a lista esta vazia: nao saiu nada", ditos=lote["ditos"])
    recuperar_o_dono()
    antes, numero, desde = quem_e_o_dono(), numero_de_antes(), agora()
    dono, cliente = Cliente(), Cliente()
    try:
        for c in (dono, cliente):
            c.consentir("ola")
        if antes[0]:
            registar_o_desvio(antes[0], desde)
        dar_o_papel(dono.contacto)
        escrever(dono, "ola")
        medir_o_sms(cliente, dono, desde)
    finally:
        with a_repor():
            calados = calar_os_ensaiados([cliente])
            dar_o_papel(*antes)
            repor_o_numero(numero, desde)
            igual = quem_e_o_dono() == antes and numero_de_antes() == numero and not sms_desde(desde)
            emitir("reposicao", igual)
            if not igual:
                raise Falhou("o dono ou o numero dele nao voltaram ao que eram")
            if not calados:
                raise Falhou("ficou o aviso desta compra por dar ao dono da loja")
            esquecer_o_desvio()
            if cliente.contacto and encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str], *, a_serio: bool = False) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("avisos-por-sms: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_avisos_por_sms()\n")
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + avisos_ao_dono.MEDICAO + MEDICAO
    pecas += f"\nA_SERIO = {a_serio}\nO_NUMERO = \"autorizado\" if A_SERIO else NUMERO\n"
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def argumentos(analisador) -> None:
    jornada.argumentos(analisador)
    analisador.add_argument("--a-serio", action="store_true",
                            help="manda um SMS verdadeiro, que custa dinheiro, ao primeiro numero autorizado")


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao, a_serio=opcoes.a_serio),
                                tempo=TEMPO_S)
