"""O dono publica um produto pela conversa do painel, com os botoes dela, em `staging` (KAM-526).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e o dono ficticio da `jornada`.

1. a flag esta no `agr` e no `onboarding-web`;
2. o dono ficticio escreve pelo painel, e a resposta chega ao painel;
3. com um produto por acabar, responde as perguntas e carrega nos botoes dos ecos;
4. escreve o nome do botao: nada se publica. Um botao que a resposta nao tem, e o do WhatsApp, sao recusados;
5. carrega em «Confirmar»: o produto fica a venda; carrega outra vez, e continua a haver um so.

**Limites.** Nao se abre a pagina nem se entra no painel: chama-se, no Pod do painel, a conversa que as rotas dele chamam. A
pagina ve-se num telemovel (`docs/evidencia/KAM-526.md` §6). **A fotografia tambem nao se mede**: fora de `prod` so entram
sinteticas (KAM-049), e o produto por acabar poe-se na base, como a fotografia o deixaria. O nome dele passa pelo classificador
verdadeiro.

**O que muda em `staging`.** O modulo `catalogo` da loja fica activo enquanto dura, e volta ao que estava. O produto fica
arquivado e a ingestao fica na base. **Se o processo morrer a meio**, a medicao seguinte devolve o dono, mas o modulo fica ligado e
o produto a venda: corre-a outra vez ate ao fim, e desliga o modulo no painel de operacao. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. assistente-no-painel --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

TEMPO_S = 900

MEDICAO = r'''
PRODUTO = "Capa para telemovel de ensaio"

NA_PASTA_DO_PAINEL = 'cd services/onboarding-web && exec node --input-type=module -e "$0"'
# No Pod do painel, pelo lancador: a mesma conversa que o `server.ts` monta. As credenciais nunca saem do Pod.
NODE_PAINEL = """
let t = '';
for await (const p of process.stdin) t += p;
const { faz, tenant, a, b } = JSON.parse(t);
const { default: pg } = await import('pg');
const { ConversaDoDono, conversaPeloPool, invocadorPorHttp } = await import('@kamba/core-ts/dono');
const pool = new pg.Pool({ connectionString: process.env.ONBOARDING_APP_DB_URL, max: 2 });
const invocar = invocadorPorHttp({ agr: process.env.KAMBA_AGR_URL, credencial: async () => process.env.KAMBA_SECRET_AGR_PAINEL_TOKEN });
const c = new ConversaDoDono({ ...conversaPeloPool(pool), invocar });
const r = faz === 'enviar' ? await c.enviar(tenant, a) : faz === 'carregar' ? await c.carregar(tenant, a, b) : await c.ler(tenant, null);
process.stdout.write(JSON.stringify(r));
await pool.end();
"""


def painel(faz, a=None, b=None):
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/onboarding-web", "-c", "onboarding-web", "--",
                    *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA_DO_PAINEL, NODE_PAINEL]), tempo=60,
                    entrada=json.dumps({"faz": faz, "tenant": TENANT, "a": a, "b": b}))
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do painel nao respondeu (codigo %d)" % feito.returncode)


def do_assistente():
    lidas = painel("ler")
    return [e for e in lidas if e["autor"] == "assistente"] if isinstance(lidas, list) else []


def no_painel(faz, a, b=None):
    """Uma accao do dono no painel, e a ultima resposta que lhe chegou depois dela."""
    vistas = {e["id"] for e in do_assistente()}
    feito = painel(faz, a, b)
    if not (feito.get("enviado") or feito.get("carregado")):
        raise Falhou("o painel recusou `%s`: %s" % (faz, feito.get("motivo")))
    novas = esperar(lambda: [e for e in do_assistente() if e["id"] not in vistas], 60)
    if not novas:
        raise Falhou("a resposta nao chegou ao painel")
    return novas[-1]


def botao_de(resposta, prefixo):
    ids = [b["id"] for b in resposta["botoes"] if b["id"].startswith(prefixo)]
    if not ids:
        raise Falhou("a resposta nao trouxe o botao `%s`" % prefixo)
    return ids[0]


def estado_da(ingestao):
    return um("/*q:ingestao*/ SELECT estado FROM platform.catalog_ingestions WHERE id = '%s';" % ingestao)


def ofertas_vivas(ingestao):
    return int(um("/*q:ofertas*/ SELECT count(*) FROM platform.v_oferta_viva v JOIN platform.catalog_ingestions i "
                  "ON i.tenant_id = v.tenant_id AND i.sku = v.sku WHERE i.id = '%s' AND v.publicado;" % ingestao))


def marca_da(ingestao):
    """O instante da confirmacao e a versao da oferta: uma segunda publicacao mudava um dos dois."""
    return um("/*q:marca*/ SELECT i.confirmado_at::text || '/' || i.versao || '/' || o.atualizado_at::text FROM platform.catalog_ingestions i "
              "JOIN platform.offer_terms o ON o.tenant_id = i.tenant_id AND o.sku = i.sku WHERE i.id = '%s';" % ingestao)


def publicar_pelo_painel(ingestao):
    r = no_painel("enviar", "ola")
    exigir("a conversa do painel", r["texto"] != "", "a resposta veio vazia", reply_id=r["id"])
    r = no_painel("enviar", "15 mil")
    exigir("o eco do preco", "15.000" in r["texto"] or "15 000" in r["texto"], "nao repetiu o preco", reply_id=r["id"])
    no_painel("carregar", r["id"], botao_de(r, ""))
    no_painel("enviar", "garantido")
    r = no_painel("enviar", "3")
    no_painel("carregar", r["id"], botao_de(r, ""))
    no_painel("enviar", PRODUTO + "\nelectronica\nos dois")
    r = no_painel("enviar", "nao\nsem marca\nnao")
    confirmar = botao_de(r, "confirm:")
    exigir("o resumo", PRODUTO in r["texto"] and estado_da(ingestao) == "rascunho", "nao chegou ao resumo", reply_id=r["id"],
           estado=estado_da(ingestao))

    no_painel("enviar", "Confirmar")
    exigir("escrever nao confirma", estado_da(ingestao) == "rascunho", "o texto publicou o produto", estado=estado_da(ingestao))
    inventado = painel("carregar", r["id"], "confirm:" + "0" * 8 + "-0000-4000-8000-" + "0" * 12)
    exigir("um botao inventado", inventado.get("motivo") == "nao_encontrado", "o painel aceitou-o", resposta=inventado)

    no_painel("carregar", r["id"], confirmar)
    exigir("publicado", estado_da(ingestao) == "publicada" and ofertas_vivas(ingestao) == 1, "o produto nao ficou a venda",
           estado=estado_da(ingestao))
    antes = marca_da(ingestao)
    no_painel("carregar", r["id"], confirmar)
    exigir("carregar outra vez", antes != "" and marca_da(ingestao) == antes, "a segunda vez voltou a publicar")


def recusa_o_do_whatsapp(dono):
    """O eco do preco chega ao dono no WhatsApp, e ele carrega no botao dele pelo painel: a mesma conversa, outro canal."""
    escrever(dono, "fixo")
    r = escrever(dono, "15 mil")
    botao = um("/*q:do_whatsapp*/ SELECT botoes->0->>'id' FROM platform.agent_replies WHERE reply_id = '%s' AND canal = 'whatsapp';" % r["id"])
    if not botao:
        raise Falhou("o dono nao recebeu nenhum botao no WhatsApp")
    recusado = painel("carregar", r["id"], botao)
    exigir("o botao do WhatsApp", recusado.get("motivo") == "nao_encontrado", "o painel aceitou-o", resposta=recusado)


def medir_o_assistente_no_painel():
    flags = {s: flag_do_pod(s, "KAMBA_ASSISTENTE_NO_PAINEL") for s in ("agr", "onboarding-web")}
    exigir("a flag", set(flags.values()) == {"ligada"}, "falta a flag num dos dois", flags=flags)
    antes = um("/*q:modulo*/ SELECT ativo FROM platform.entitlements WHERE tenant_id = '%s' AND modulo = 'catalogo';" % TENANT)
    with dono_desviado() as desvio:
        ingestao = ""
        try:
            escrever(desvio.ficticio, "ola")
            sql("/*q:ligar_modulo*/ INSERT INTO platform.entitlements (tenant_id, modulo, limites, ativo) VALUES ('%s', 'catalogo', '{}', true) "
                "ON CONFLICT (tenant_id, modulo) DO UPDATE SET ativo = true;" % TENANT)
            ingestao = um("/*q:por_acabar*/ INSERT INTO platform.catalog_ingestions (tenant_id, media_ref, estado, campos_em_falta, perguntas_feitas) "
                          "VALUES ('%s', 't/%s/catalogo/medicao-KAM-526', 'a_perguntar', '{preco_tipo,preco,stock_modo,stock,nome,categoria,entrega}', 1) "
                          "RETURNING id;" % (TENANT, TENANT))
            recusa_o_do_whatsapp(desvio.ficticio)
            publicar_pelo_painel(ingestao)
        finally:
            with a_repor():
                if antes != "t":
                    sql("/*q:repor_modulo*/ UPDATE platform.entitlements SET ativo = false WHERE tenant_id = '%s' AND modulo = 'catalogo';" % TENANT)
                if ingestao:
                    sql("/*q:descartar*/ UPDATE platform.catalog_ingestions SET estado = 'descartada' WHERE id = '%s' "
                        "AND estado IN ('a_perguntar', 'rascunho', 'bloqueada_categoria');" % ingestao)
                    sql("/*q:arquivar*/ UPDATE platform.offer_terms o SET estado = 'arquivado' FROM platform.catalog_ingestions i "
                        "WHERE i.id = '%s' AND o.tenant_id = i.tenant_id AND o.sku = i.sku;" % ingestao)
                    emitir("reposicao", ofertas_vivas(ingestao) == 0, ingestao=ingestao)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("assistente-no-painel: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_o_assistente_no_painel()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
