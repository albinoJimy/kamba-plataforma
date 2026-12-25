"""Prepara, confere e repõe a loja de teste para a volta conjunta no telefone (KAM-384, 395, 398, 403, 408 e 410).

Só `staging`. Não cria clientes nem encomendas. Corre-se da raiz de uma cópia da `main` com o lote que estiver instalado, dentro da
reserva de staging:

    python volta_conjunta.py ler      --ssh kamba-staging --chave <chave>
    python volta_conjunta.py preparar --ssh kamba-staging --chave <chave>
    python volta_conjunta.py painel   --ssh kamba-staging --chave <chave>
    python volta_conjunta.py imagens  --ssh kamba-staging --chave <chave>
    python volta_conjunta.py repor    --ssh kamba-staging --chave <chave> --antes <linha «antes» do preparar>

`ler`       o dono, as flags, os meios, as zonas, o stock, o dinheiro do dia e os números de SMS. Não escreve.
`preparar`  liga as duas zonas das medições, só com a transferência como meio. Diz as definições de antes, para o `repor`.
`painel`    a loja de teste nasceu com um telefone inventado no registo, e ninguém entra no painel. Troca-o pelo PRIMEIRO número da
            lista autorizada de SMS, lido, cifrado e escrito dentro do nó: daqui nunca sai um número. O valor antigo fica num ficheiro
            do nó. `painel --desfazer` repõe-no.
`imagens`   as imagens do último cliente a escrever: estado, tamanho, prazo e quanto demoraram. Nunca a imagem nem o número.
`repor`     desliga as zonas, repõe as definições e confere que a conversa do cliente voltou ao assistente.
"""

import argparse
import json
import sys
from pathlib import Path

RAIZ = Path.cwd()
sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import carrinho, consulta, conversa, entregas, jornada, pagamento, stock, valores  # noqa: E402

CASO = "00000000-0000-4000-8000-000000276003"

VOLTA = r'''
ACTOR = "volta-no-telefone"
MEIOS = {"pagamento.transferencia": True, "pagamento.numerario_loja": False, "pagamento.numerario_entrega": False}
FLAGS = {"com": ("COM_ZONAS_DE_ENTREGA", "COM_MORADA_DE_ENTREGA", "COM_PREPARACAO", "COM_SAIDA_E_ENTREGA", "COM_PAINEL_DO_DIA"),
         "agr": ("KAMBA_ENTREGA_AO_DOMICILIO", "KAMBA_REVISAO_DA_ENCOMENDA", "KAMBA_PAGAMENTOS_INCOMPLETOS"),
         "worker-canal-entrada": ("KAMBA_IMAGEM_DO_CLIENTE", "COM_MORADA_DE_ENTREGA")}
GUARDADO = os.path.join(os.path.dirname(REGISTO_DO_DESVIO), "volta-telefone-do-caso.json")
NODE_DO_PAINEL = """
const e = JSON.parse(await new Promise((r) => { let t = ''; process.stdin.on('data', (d) => (t += d)); process.stdin.on('end', () => r(t)); }));
const { createRequire } = await import('node:module');
const { pathToFileURL } = await import('node:url');
const casa = createRequire(process.cwd() + '/services/onboarding-web/package.json');
const de = (m) => import(pathToFileURL(casa.resolve(m)).href);
const { EnvSecretProvider, SecretAusenteError } = await de('@kamba/core-ts/secrets');
const i = await de('@kamba/core-ts/inscricao');
const cofre = new EnvSecretProvider({ ambiente: 'staging' });
let lista = '';
try { lista = await cofre.get('sms_destinos_autorizados'); } catch (x) { if (!(x instanceof SecretAusenteError)) throw x; }
const numeros = lista.split(/[\\s,;]+/).filter((n) => n !== '').map((n) => (/^9\\d{8}$/.test(n) ? '+244' + n : n));
const saida = { numeros: numeros.length };
if (e.cifrar && numeros.length > 0) {
  const telefone = new i.Telefone(numeros[0], await i.anelDoPepper(cofre));
  const c = i.colunasDoTelefone(await i.lerAnelDoTelefone(cofre), { tenantId: e.tenant, onboardingId: e.caso }, telefone);
  saida.enc = c.phoneEnc.toString('hex');
  saida.hmac = c.phoneHmac.toString('hex');
}
process.stdout.write(JSON.stringify(saida));
"""


def no_painel(cifrar):
    feito = no_pod("onboarding-web", NODE_DO_PAINEL, json.dumps({"cifrar": cifrar, "tenant": TENANT, "caso": CASO}))
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do painel nao respondeu (codigo %d)" % feito.returncode)


def os_meios():
    return {i["chave"]: i for i in no_com("/internal/store-settings")["itens"] if i["chave"] in MEIOS}


def telefone_do_caso():
    return sql("/*q:caso*/ SELECT fase, encode(phone_enc, 'hex'), encode(phone_hmac, 'hex') FROM platform.onboarding_case "
               "WHERE id = '%s' AND tenant_id = '%s';" % (CASO, TENANT))[0]


def ultimo_cliente():
    """Quem escreveu por ultimo na ultima hora, sem ser o dono: `[contacto, modo]`."""
    vistos = sql("/*q:ultimo*/ SELECT m.contact_id, (SELECT string_agg(DISTINCT c.mode, ',') FROM platform.conversations c "
                 "WHERE c.tenant_id = '%s' AND c.contact_id = m.contact_id) FROM platform.agent_messages m "
                 "JOIN platform.contacts k ON k.tenant_id = m.tenant_id AND k.contact_id = m.contact_id AND k.papel <> 'dono' "
                 "WHERE m.tenant_id = '%s' AND m.canal = 'whatsapp' AND m.criado_at > now() - interval '1 hour' "
                 "GROUP BY m.contact_id ORDER BY max(m.criado_at) DESC;" % (TENANT, TENANT))
    return vistos[0] if vistos else ["", ""]


def dono_reposto():
    ok = desvio_por_repor() is None and dono_da_loja() != ""
    emitir("o dono verdadeiro", ok, desvio=desvio_por_repor() is not None)
    if not ok:
        raise Falhou("o papel de dono esta desviado por uma medicao: nao comecar a volta")


def ler():
    dono_reposto()
    for servico, nomes in FLAGS.items():
        vistas = {n: sorted(set(map(str, flags_dos_pods(n)))) if servico == "agr" else flag_do_pod(servico, n) for n in nomes}
        ligadas = all(v in ("1", "ligada", ["ligada"]) for v in vistas.values())
        emitir("flags", ligadas, servico=servico, **vistas)
    emitir("meios", True, **{k: i["valor"] for k, i in os_meios().items()})
    emitir("zonas", True, activas=sorted(z["nome"] for z in no_com("/internal/delivery-zones", todas=True)["zonas"] if z["activa"]))
    emitir("carregador", True, **{k: v for k, v in oferta("stg-carregador").items() if k in ("stock", "disponivel", "precoMinor")})
    contacto, modo = ultimo_cliente()
    quem = contacto or "00000000-0000-0000-0000-000000000000"
    dia = sql("/*q:dia*/ SELECT soma_do_dia_minor, tecto_diario_minor, confirmacoes_do_contacto, tecto_do_contacto "
              "FROM platform.manual_janela('%s', '%s', now());" % (TENANT, quem))[0]
    emitir("dinheiro do dia", True, confirmado_minor=dia[0], tecto_minor=dia[1], do_cliente=dia[2], tecto_do_cliente=dia[3],
           cliente=contacto or None, modo=modo or None)
    fase, enc, _ = telefone_do_caso()
    emitir("painel", True, fase=fase, telefone_inventado=enc == "00", numeros_autorizados=no_painel(False)["numeros"])


def preparar():
    dono_reposto()
    antes = {k: [i["valor"], i["daLoja"]] for k, i in os_meios().items()}
    emitir("antes", True, antes=json.dumps(antes))
    for chave, valor in MEIOS.items():
        if os_meios()[chave]["valor"] != valor:
            no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=os_meios()[chave]["versao"])
    velhas = as_nossas()
    for nome, (bairro, preco) in ZONAS.items():
        z = velhas.get(nome, {"id": None, "versao": 0, "nome": nome, "precoMinor": preco})
        gravar_zona(dict(z, provincia="Luanda", municipio=MUNICIPIO, bairros=[bairro], activa=True), preco_minor=preco)
    activas = sorted(z["nome"] for z in no_com("/internal/delivery-zones", todas=True)["zonas"] if z["activa"])
    ok = {k: i["valor"] for k, i in os_meios().items()} == MEIOS and activas == sorted(ZONAS)
    emitir("pronta", ok, zonas=activas, meios={k: i["valor"] for k, i in os_meios().items()})
    if not ok:
        raise Falhou("a loja nao ficou como a volta precisa: correr o `repor`")


def painel():
    fase, enc, hmac_de_antes = telefone_do_caso()
    if DESFAZER:
        if not os.path.exists(GUARDADO):
            raise Falhou("nao ha telefone guardado para repor")
        with open(GUARDADO) as f:
            novo = json.load(f)
    else:
        novo = no_painel(True)
        if not novo.get("enc"):
            raise Falhou("a lista de SMS autorizados esta vazia: as chaves ainda nao chegaram ao servico")
        if not os.path.exists(GUARDADO):
            # Fora do ecra: o criptograma e o HMAC sao de um telefone.
            with os.fdopen(os.open(GUARDADO, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                json.dump({"enc": enc, "hmac": hmac_de_antes}, f)
    sql("/*q:telefone*/ UPDATE platform.onboarding_case SET phone_enc = '\\x%s', phone_hmac = '\\x%s' "
        "WHERE id = '%s' AND tenant_id = '%s';" % (novo["enc"], novo["hmac"], CASO, TENANT))
    ok = telefone_do_caso()[1:] == [novo["enc"], novo["hmac"]]
    emitir("telefone do painel", ok, desfeito=DESFAZER, fase=fase, numeros=novo.get("numeros"))
    if not ok:
        raise Falhou("o telefone nao ficou escrito")
    if DESFAZER:
        os.remove(GUARDADO)


def imagens():
    contacto, modo = ultimo_cliente()
    if not contacto:
        raise Falhou("nenhum cliente escreveu na ultima hora")
    linhas = sql("/*q:imagens*/ SELECT classe, estado, coalesce(content_type, ''), coalesce(size, 0), "
                 "coalesce(round(extract(epoch FROM retain_until - criado_at) / 86400)::int, -1), "
                 "to_char(criado_at AT TIME ZONE 'UTC', 'HH24:MI:SS'), storage_ref IS NOT NULL, "
                 "(SELECT coalesce(round(extract(epoch FROM min(r.criado_at) - a.criado_at)::numeric, 1), -1) FROM platform.agent_replies r "
                 "WHERE r.contact_id = a.contact_id AND r.criado_at > a.criado_at) "
                 "FROM platform.media_assets a WHERE tenant_id = '%s' AND contact_id = '%s' AND criado_at > now() - interval '3 hours' "
                 "ORDER BY criado_at;" % (TENANT, contacto))
    for l in linhas:
        emitir("imagem", l[1] == "armazenado" and l[4] == "90", classe=l[0], estado=l[1], tipo=l[2], octetos=int(l[3]),
               prazo_dias=int(l[4]), hora=l[5], guardada=l[6] == "t", resposta_s=float(l[7]))
    respostas = um("/*q:respostas*/ SELECT count(*) FROM platform.agent_replies WHERE contact_id = '%s' "
                   "AND criado_at > now() - interval '3 hours';" % contacto)
    emitir("as imagens", len(linhas) > 0, imagens=len(linhas), respostas=int(respostas), cliente=contacto, modo=modo)


def repor():
    desligar()
    for chave, (valor, da_loja) in ANTES.items():
        no_com("/internal/update-store-setting", chave=chave, valor=valor if da_loja else None, versao=os_meios()[chave]["versao"])
    ficou = {k: [i["valor"], i["daLoja"]] for k, i in os_meios().items()}
    contacto, modo = ultimo_cliente()
    emitir("reposta", ficou == ANTES, meios=ficou)
    emitir("a conversa do cliente", modo in ("bot", ""), cliente=contacto or None, modo=modo or None)
    if ficou != ANTES:
        raise Falhou("as definicoes nao voltaram ao de antes")
    if modo not in ("bot", ""):
        raise Falhou("a conversa do cliente ainda esta com uma pessoa: resolve-la no Chatwoot e repetir")
'''


def guiao(accao: str, desfazer: bool, antes: dict, configuracao: dict[str, str]) -> str:
    texto = jornada.guiao("staging", ["k3s", "kubectl"], configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise SystemExit("o guiao do G2 mudou: rever LACO_DO_G2 e ANCORA")
    texto = texto.replace(conversa.LACO_DO_G2, f"    {accao}()\n")
    pecas = "".join(p.MEDICAO for p in (stock, carrinho, consulta, pagamento, entregas))
    pecas += f"\nCASO = {CASO!r}\nDESFAZER = {desfazer}\nANTES = {antes!r}\n" + VOLTA
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("accao", choices=("ler", "preparar", "painel", "imagens", "repor"))
    a.add_argument("--ssh", required=True)
    a.add_argument("--chave", type=Path, required=True)
    a.add_argument("--antes", help="o valor `antes` que o `preparar` disse; o `repor` pede-o")
    a.add_argument("--desfazer", action="store_true", help="com `painel`: repoe o telefone inventado")
    o = a.parse_args()
    if (o.accao == "repor") != bool(o.antes):
        a.error("--antes e do `repor`, e so dele")
    texto = guiao(o.accao, o.desfazer, json.loads(o.antes or "{}"), valores.Configuracao(RAIZ).valores)
    raise SystemExit(valores.correr_no_no(valores.transporte_ssh(o.ssh, o.chave), texto, tempo=300))
