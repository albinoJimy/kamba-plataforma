"""O dono troca a fotografia de um produto pelo painel, em `staging` (KAM-614): confere-se, toma o lugar, e a anterior apaga-se.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e o desenho da `foto-do-produto`. Nao cria encomendas.

0. a loja de ensaio pode chamar o modelo que le imagens: a chave dela no LiteLLM leva o `kamba-vision`, e a linha com a
   finalidade `visao` existe (decisao do fundador de 2026-12-31, so em `staging`). Ficam feitas; repetir nao muda nada;
1. a flag esta ligada em cada Pod do AGR e no do painel;
2. o carregador da loja de ensaio tem uma fotografia, ou poe-se-lhe a da `foto-do-produto`;
3. uma imagem que nao e o desenho de ensaio recusa-se (KAM-049), e a que la estava fica;
4. o desenho entra: o AGR confere-o com a visao verdadeira, guarda a copia com uma chave nova, e o COM troca-a;
5. o mesmo envio outra vez da a mesma chave sem nova leitura da visao, e nada mais muda;
6. um cliente pergunta pelo artigo: a resposta leva a fotografia nova;
7. o `onboarding-lote` apaga a anterior em minutos.

Fica no produto o desenho de ensaio. Gasta uma leitura da visao, mais outra se a `foto-do-produto` tiver de por a primeira.

**Limite.** A pagina nao se abre: as chamadas sao as que ela faz, do Pod dela e com o codigo dela.

`python -m k3s_staging --root .. trocar-a-fotografia --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, foto_do_produto, jornada, stock, valores

#: No Pod do painel, com o codigo dele. A credencial nunca sai do Pod. Entrada: `{tenant, sku, jpeg, envio}`.
NODE = r"""
const { fotografiaPeloAgr } = await import(process.cwd() + '/services/onboarding-web/src/painel/fotografia.ts');
let entrada = '';
for await (const p of process.stdin) entrada += p;
const o = JSON.parse(entrada);
const agr = fotografiaPeloAgr({ agr: process.env.KAMBA_AGR_URL.replace(/\/+$/, ''), credencial: () => process.env.KAMBA_SECRET_AGR_PAINEL_TOKEN });
const conferida = await agr.guardar(o.tenant, o.sku, Buffer.from(o.jpeg, 'base64'), o.envio);
process.stdout.write('\n' + JSON.stringify({ flag: process.env.KAMBA_FOTO_DO_PRODUTO ?? '', ...conferida }) + '\n');
"""

#: No Pod do LiteLLM: junta o `kamba-vision` a chave da loja, e mais nada. A chave mestra nunca sai do Pod. Entrada: o alias.
NA_CHAVE = r"""
import json, os, sys, urllib.request
def pedir(rota, corpo=None):
    p = urllib.request.Request("http://127.0.0.1:4000" + rota, None if corpo is None else json.dumps(corpo).encode(),
                               {"authorization": "Bearer " + os.environ["KAMBA_SECRET_LITELLM_MASTER_KEY"], "content-type": "application/json"})
    return json.loads(urllib.request.urlopen(p, timeout=20).read())
def ler():
    pagina, todas = 1, []
    while True:
        r = pedir("/key/list?return_full_object=true&size=100&page=%d" % pagina)
        todas += r["keys"]
        if not r["keys"] or len(todas) >= r["total_count"]:
            break
        pagina += 1
    return [k for k in todas if k.get("key_alias") == alias]
alias = sys.stdin.readline().strip()
antes = ler()
if len(antes) != 1:
    print(json.dumps({"chaves": len(antes)})); sys.exit(0)
if "kamba-vision" not in antes[0]["models"]:
    pedir("/key/update", {"key": antes[0]["token"], "models": antes[0]["models"] + ["kamba-vision"]})
depois = ler()[0]
resto = ("token", "max_budget", "budget_duration", "metadata")
print(json.dumps({"chaves": 1, "modelos": sorted(depois["models"]), "resto_igual": all(depois.get(c) == antes[0].get(c) for c in resto)}))
"""

#: No Pod do AGR, como no KAM-363: a senha do `kamba_batch` pela entrada, nunca nos argumentos.
A_LINHA = ("IFS= read -r KAMBA_SECRET_DB_BATCH_PASSWORD; export KAMBA_SECRET_DB_BATCH_PASSWORD; "
           'exec python -m kamba_core.destinos.linha_de_validacao --loja "$0" --fornecedor anthropic --pais US '
           "--retencao-zero nao --sem-treino nao --finalidade visao")

MEDICAO = r'''
#: O que a porta de destinos guarda em memoria, com folga.
ESPERA_PELA_PORTA_S = 65


def deixar_ler():
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/litellm", "-c", "litellm", "--",
                    *(ESPEC["lancador"] + ["python", "-c", NA_CHAVE]), entrada="tenant-" + TENANT + "\n", tempo=120)
    try:
        chave = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do LiteLLM nao respondeu (codigo %d)" % feito.returncode)
    exigir("a chave da loja chama a visao", "kamba-vision" in chave.get("modelos", []) and chave.get("resto_igual") is True,
           "a chave nao ficou com ela, ou mudou mais alguma coisa", **chave)

    lido = kubectl("-n", ESPACO, "get", "secret", SEGREDO, "-o", "json", tempo=60)
    if lido.returncode != 0:
        raise Falhou("o Secret dos valores nao se leu")
    senha = base64.b64decode(json.loads(lido.stdout)["data"]["KAMBA_SECRET_DB_BATCH_PASSWORD"]).decode().strip()
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/agr", "-c", "agr", "--",
                    *(ESPEC["lancador"] + ["/bin/sh", "-c", A_LINHA, TENANT]), entrada=senha + "\n", tempo=120)
    # Um codigo do comando, e nunca o resto da saida.
    visto = re.findall(r'"(?:error_code|outcome)"\s*:\s*"([a-z_0-9]+)"', feito.stdout + feito.stderr)
    exigir("a linha da visao", feito.returncode == 0, "o comando recusou-a", visto=visto[-2:])
    if "destino_de_validacao_escrito" in visto:
        time.sleep(ESPERA_PELA_PORTA_S)


#: O `onboarding-lote` apaga de cinco em cinco minutos.
ESPERA_PELO_LOTE_S = 480


def conferir_no_agr(jpeg, envio):
    feito = no_pod("onboarding-web", NODE_DA_TROCA, json.dumps({"tenant": TENANT, "sku": SKU, "jpeg": jpeg, "envio": envio}))
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do painel nao respondeu (codigo %d)" % feito.returncode)


def por_apagar():
    return um("/*q:por_apagar*/ SELECT count(foto_por_apagar_at) FROM platform.offer_terms WHERE tenant_id = '%s' AND sku = '%s';"
              % (TENANT, SKU)).strip() != "0"


def leituras():
    return int(um("/*q:leituras*/ SELECT count(*) FROM dat.llm_call_log WHERE tenant_id = '%s' AND papel = 'vision';" % TENANT).strip())


def trocar():
    import uuid
    flags = flags_dos_pods("KAMBA_FOTO_DO_PRODUTO")
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "a fotografia nao esta ligada em todos", flags=flags)
    deixar_ler()
    por_a_foto()
    antes, tiradas = foto_do_produto(), fotos_tiradas()

    # O desenho com um octeto a mais ja nao e o de ensaio.
    r = conferir_no_agr(base64.b64encode(base64.b64decode(DESENHO) + b"\0").decode(), str(uuid.uuid4()))
    exigir("a flag no painel", r["flag"] == "ligada", "a opcao nao esta ligada no painel")
    exigir("uma que nao e de ensaio recusa-se", (r["tipo"], r.get("motivo")) == ("recusada", "so_sinteticas") and
           foto_do_produto() == antes, "entrou, ou recusou-se por outra razao", tipo=r["tipo"], motivo_do_agr=r.get("motivo"))

    envio, chaves, lidas = str(uuid.uuid4()), [], leituras()
    for vez in ("a nova confere-se", "o mesmo envio outra vez"):
        r = conferir_no_agr(DESENHO, envio)
        chaves.append(r.get("fotoRef"))
        gastas = leituras() - lidas
        exigir(vez, r["tipo"] == "guardada" and len(set(chaves)) == 1 and gastas <= 1, "o AGR nao a guardou, ou leu-a outra vez",
               tipo=r["tipo"], motivo_do_agr=r.get("motivo"), leituras=gastas)
        posta = no_com("/internal/set-product-photo", sku=SKU, foto_ref=r["fotoRef"])
        exigir(vez + ", no produto", posta["posta"] and foto_do_produto() == r["fotoRef"] != antes and
               fotos_tiradas() == tiradas + 1, "nao ficou a nova, ou a anterior nao saiu", tiradas=fotos_tiradas() - tiradas)

    cliente = Cliente()
    cliente.consentir("ola")
    r = escrever(cliente, PERGUNTA)
    exigir("o cliente ve a nova", bool(ids_de(r, "art:")) and foto_da_resposta(r) == foto_do_produto(),
           "a resposta saiu sem ela, ou com outra", reply_id=r["id"])
    exigir("o ficheiro anterior apaga-se", bool(esperar(lambda: not por_apagar(), ESPERA_PELO_LOTE_S)),
           "o lote nao o apagou a tempo")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("trocar-a-fotografia: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        trocar()\n")
    nossos = (f"import datetime\nSKU = {foto_do_produto.SKU!r}\nDESENHO = {foto_do_produto.DESENHO!r}\n"
              f"NODE_DA_FOTO = {foto_do_produto.NODE!r}\nNODE_DA_TROCA = {NODE!r}\n"
              f"NA_CHAVE = {NA_CHAVE!r}\nA_LINHA = {A_LINHA!r}\nSEGREDO = {valores.SEGREDO!r}\n")
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + nossos + foto_do_produto.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
