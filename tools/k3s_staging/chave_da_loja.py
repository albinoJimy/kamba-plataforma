"""A chave da loja de ensaio aprende um modelo novo (KAM-614, KAM-607).

As chaves que ja existem nao ganham os modelos que o `infra/llm/chaves.py` passou a dar: em producao ainda nao ha loja
nenhuma, e em `staging` ha a de ensaio. Correr duas vezes nao muda nada.
"""

from __future__ import annotations

#: No Pod do LiteLLM: junta um modelo a chave da loja, e mais nada. A chave mestra nunca sai do Pod. Entrada: o alias e o modelo, um por linha.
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
alias, modelo = sys.stdin.read().split()
antes = ler()
if len(antes) != 1:
    print(json.dumps({"chaves": len(antes)})); sys.exit(0)
if modelo not in antes[0]["models"]:
    pedir("/key/update", {"key": antes[0]["token"], "models": antes[0]["models"] + [modelo]})
depois = ler()[0]
resto = ("token", "max_budget", "budget_duration", "metadata")
print(json.dumps({"chaves": 1, "modelos": sorted(depois["models"]), "resto_igual": all(depois.get(c) == antes[0].get(c) for c in resto)}))
"""

MEDICAO = f"NA_CHAVE = {NA_CHAVE!r}\n" + r'''

def juntar_a_chave(modelo):
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/litellm", "-c", "litellm", "--",
                    *(ESPEC["lancador"] + ["python", "-c", NA_CHAVE]), entrada="tenant-" + TENANT + "\n" + modelo + "\n", tempo=120)
    try:
        chave = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do LiteLLM nao respondeu (codigo %d)" % feito.returncode)
    exigir("a chave da loja chama o " + modelo, modelo in chave.get("modelos", []) and chave.get("resto_igual") is True,
           "a chave nao ficou com ele, ou mudou mais alguma coisa", **chave)
'''
