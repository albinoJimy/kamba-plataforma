"""A copia dos dados que um cliente pede na conversa, em `staging` (KAM-576, criterio 11).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as chamadas da `carrinho`, e limpa os contactos sinteticos no fim.
Demora cerca de tres minutos, a qualquer hora. Nao apaga nada de ninguem, e nao cria encomendas.

1. o cliente pede a copia: a resposta guardada tem a marca, e nunca o endereco;
2. o envio cunhou a chave ao sair: o pedido tem o resumo dela;
3. com a chave abre-se a copia, com o que ele escreveu e sem nada do outro cliente;
4. uma chave que nao existe, e a dele passados cinco minutos, nao abrem;
5. a pagina abre no endereco publico, pedida do no: um Pod nao resolve nomes de fora, de proposito.

**O que nao mede**: a Meta recusa um numero ficticio, e o endereco so existe na mensagem. Por isso o passo 3 poe no pedido o
resumo de uma chave feita aqui. O endereco a chegar ao WhatsApp ve-se num telefone verdadeiro.

`python -m k3s_staging --root .. copia-dos-dados --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

#: No `onboarding-web`, a ele proprio. Entrada: `{"chave"}`. So sai se cada texto la esta, e nunca a copia.
NODE = r"""
let entrada = '';
for await (const p of process.stdin) entrada += p;
const o = JSON.parse(entrada);
const base = `http://127.0.0.1:${process.env.PORT}/os-meus-dados`;
const r = await fetch(base, { method: 'POST', body: new URLSearchParams({ chave: o.chave, formato: 'ficheiro' }) });
const texto = await r.text();
process.stdout.write('\n' + JSON.stringify({ http: r.status, tem: o.procurar.map((t) => texto.includes(t)) }) + '\n');
"""

MEDICAO = r'''
CANARIO = "".join(chr(97 + b % 26) for b in secrets.token_bytes(12))
MARCA = "[endere\u00e7o da c\u00f3pia]"


def abrir(chave, procurar):
    feito = no_pod("onboarding-web", NODE_DA_COPIA, json.dumps({"chave": chave, "procurar": procurar}))
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o onboarding-web nao respondeu (codigo %d)" % feito.returncode)


def no_endereco_publico(origem):
    """O estado HTTP da pagina, ou o nome do erro. Pede-se do no, que tem o resolvedor dele."""
    try:
        with urllib.request.urlopen(origem.rstrip("/") + "/os-meus-dados", timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as erro:
        return erro.code
    except OSError as erro:
        return type(erro).__name__


def pedido_da_copia(cliente):
    """`[estado, tem resumo, dado ha menos de cinco minutos]`."""
    linhas = sql("/*q:copia*/ SELECT estado, copia_hash IS NOT NULL, coalesce(copia_em > now() - interval '5 minutes', false) "
                 "FROM platform.dsar_requests WHERE contact_id = '%s' AND tipo = 'exportacao';" % cliente.contacto)
    return linhas[0] if len(linhas) == 1 else None


def medir_a_copia():
    for deployment in ("agr", "onboarding-web", "onboarding-lote"):
        valor = flag_do_pod(deployment, "KAMBA_COPIA_DOS_DADOS")
        exigir("a flag no " + deployment, valor == "ligada", "esta desligada", flag=valor)
    origem = flag_do_pod("worker-canal-consumidor", "ONBOARDING_ORIGEM") or ""
    exigir("o envio sabe a origem", origem.startswith("https://"),
           "falta a ONBOARDING_ORIGEM no worker-canal-consumidor")
    ela, outro = Cliente(), Cliente()
    for cliente, letra in ((ela, "a"), (outro, "b")):
        cliente.identificado = True
        cliente.consentir("ola " + CANARIO + letra)
        no_com("/internal/save-customer-detail", contact_id=cliente.contacto, campo="nome", resposta="dado",
               valor="Ensaio " + CANARIO + letra)
    r = escrever(ela, "quero uma c\u00f3pia dos meus dados")
    exigir("a resposta guardada tem a marca e nao o endereco", MARCA in r["texto"] and "http" not in r["texto"],
           "nao a pediu, ou o endereco ficou guardado", reply_id=r["id"])
    def cunhada():
        visto = pedido_da_copia(ela)
        return visto if visto and visto[1:] == ["t", "t"] else None
    exigir("o envio deu o endereco ao sair", bool(esperar(cunhada, 90)), "o pedido nao tem o resumo", pedido=pedido_da_copia(ela))
    chave = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    def por(minutos):
        sql("/*q:por_a_chave*/ UPDATE platform.dsar_requests SET copia_hash = '\\x%s', copia_em = now() - interval '%d minutes' "
            "WHERE contact_id = '%s' AND tipo = 'exportacao';" % (hashlib.sha256(chave.encode()).hexdigest(), minutos, ela.contacto))
    por(0)
    procurar = ["ola " + CANARIO + "a", "Ensaio " + CANARIO + "a", CANARIO + "b", outro.contacto]
    visto = abrir(chave, procurar)
    exigir("a copia abre, so com o que e dela", visto["http"] == 200 and visto["tem"] == [True, True, False, False],
           "nao abriu, falta algo dela, ou ha algo do outro", visto=visto)
    publica = no_endereco_publico(origem)
    exigir("a pagina abre no endereco publico", publica == 200, "nao abriu, pedida do no: confirme de um computador", http=publica)
    exigir("uma chave que nao existe nao abre", abrir("A" * 43, procurar)["http"] == 404, "abriu")
    por(5)
    exigir("passados cinco minutos ja nao abre", abrir(chave, procurar)["http"] == 404, "abriu")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("copia-dos-dados: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_copia()\n")
    codigo = f"import base64\nimport hashlib\nimport urllib.error\nimport urllib.request\nNODE_DA_COPIA = {NODE!r}\n"
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + codigo + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
