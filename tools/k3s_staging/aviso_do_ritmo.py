"""O aviso a quem passa das 20 mensagens num minuto, em `staging` (KAM-603).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e limpa o contacto sintetico no fim. Nao cria encomendas.

1. em cada Pod do AGR, ao mesmo tempo, um contacto novo passa das 20 mensagens num minuto, e tres textos descartam-se;
2. o contacto le **um** aviso, sem botoes: os Pods combinam-se, e nenhum repete;
3. passado o minuto que o aviso pede, o «ola» volta a ter resposta.

**Nao depende da velocidade do no.** Pelo webhook, 90 mensagens nao chegaram ao limite a 2026-12-30: com o no carregado, o
tecto de turnos da loja segurava-as. As que enchem o minuto sao reaccoes, que contam e nao pedem resposta, entregues a rota
interna de dentro de cada Pod, com a credencial dele. O processo, o limite, a base e o envio sao os verdadeiros. **O que aqui
nao se prova:** o caminho do webhook ate ao AGR, que o «ola» do fim volta a fazer. Leva cerca de dois minutos.

`python -m k3s_staging --root .. aviso-do-ritmo --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

MEDICAO = r'''
def avisos_do_ritmo(cliente):
    """`(texto, botoes)` de cada aviso deste contacto. A chave dele acaba em `:ritmo`."""
    return sql("/*q:ritmo*/ SELECT texto, jsonb_array_length(botoes) FROM platform.agent_replies "
               "WHERE tenant_id = '%s' AND contact_id = '%s' AND right(chave, 6) = ':ritmo';" % (TENANT, cliente.contacto))


# No Pod do AGR, pelo lancador: passa do limite e deixa tres textos por ler. So saem contagens.
RAJADA = r"""
import json, os, secrets, sys, threading, time, urllib.error, urllib.request
corpo, fim = json.loads(sys.stdin.read()), time.monotonic() + 45
contagem = {"ignorado": 0, "descartado": 0, "outros": []}


def entregar(tipo):
    pedido = json.dumps(dict(corpo, type=tipo, wamid="wamid.medicao-603-" + secrets.token_hex(8))).encode()
    while time.monotonic() < fim:
        try:
            with urllib.request.urlopen(urllib.request.Request(
                "http://127.0.0.1:%s/internal/turn" % os.environ.get("PORT", "8000"), data=pedido, method="POST",
                headers={"content-type": "application/json", "x-kamba-interno": os.environ["KAMBA_SECRET_AGR_INTERNAL_TOKEN"]},
            ), timeout=30) as resposta:
                return json.loads(resposta.read()).get("outcome")
        except urllib.error.HTTPError as erro:
            if erro.code != 503:
                return "http_%d" % erro.code
            time.sleep(0.3)  # o tecto de turnos da loja: a mesma mensagem volta, e so conta uma vez
    return "sem_tempo"


def encher():
    while contagem["descartado"] == 0 and time.monotonic() < fim:
        dito = entregar("reaction")
        if dito in ("ignorado", "descartado"):
            contagem[dito] += 1
        else:
            contagem["outros"].append(dito)
            return


fios = [threading.Thread(target=encher) for _ in range(3)]
for fio in fios:
    fio.start()
for fio in fios:
    fio.join()
textos = [entregar("text") for _ in range(3)] if contagem["descartado"] else []
print(json.dumps(dict(contagem, textos=textos, segundos=round(45 - fim + time.monotonic()))))
"""


def rajada(pod, corpo):
    feito = kubectl("-n", ESPACO, "exec", "-i", pod, "-c", "agr", "--",
                    *(ESPEC["lancador"] + ["python", "-c", RAJADA]), entrada=json.dumps(corpo), tempo=120)
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"codigo": feito.returncode}


def medir_o_aviso_do_ritmo():
    cliente = Cliente()
    cliente.consentir("ola")
    conversa, canal_id = sql("/*q:a-conversa*/ SELECT id, channel_id FROM platform.conversations WHERE tenant_id = '%s' "
                             "AND contact_id = '%s' ORDER BY last_inbound_at DESC NULLS LAST LIMIT 1;"
                             % (TENANT, cliente.contacto))[0]
    corpo = {"tenant_id": TENANT, "contact_id": cliente.contacto, "conversation_id": conversa, "channel_id": canal_id,
             "modo": "bot", "thread_id": TENANT + ":" + cliente.contacto, "vertical": "vendedor"}
    pods = pods_de("agr")
    with concurrent.futures.ThreadPoolExecutor(max(len(pods), 1)) as ao_mesmo_tempo:
        ditas = list(ao_mesmo_tempo.map(lambda pod: rajada(pod, corpo), pods))
    exigir("o limite atingiu-se em cada Pod", bool(ditas) and all(d.get("textos") == ["descartado"] * 3 for d in ditas),
           "inconclusivo: um dos Pods nao passou do limite, e o aviso nao se mediu", ditas=ditas)
    # `ignorado` a menos ou a mais de 20 era o limite a mudar. O consentimento ja gastou algumas.
    exigir("o limite e de 20", all(15 <= d["ignorado"] <= 20 for d in ditas), "passaram mais ou menos do que devia", ditas=ditas)
    esperar(lambda: avisos_do_ritmo(cliente), 30)
    time.sleep(5)
    vistos = avisos_do_ritmo(cliente)
    exigir("um aviso", len(vistos) == 1 and "Espere um minuto" in vistos[0][0] and str(vistos[0][1]) == "0",
           "nao saiu um aviso, e so um, sem botoes", pods=len(pods), avisos=len(vistos))
    time.sleep(65)
    r = escrever(cliente, "ola")
    exigir("passado o minuto", bool(r["opcoes"]) and "Espere um minuto" not in r["texto"], "continuou sem resposta", reply_id=r["id"])
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("aviso-do-ritmo: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_aviso_do_ritmo()\n")
    partes = "import concurrent.futures\n" + stock.MEDICAO + carrinho.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=900)
