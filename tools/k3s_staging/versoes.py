"""A versao de cada chave do Secret dos valores, para uma instalacao reiniciar so quem le o que mudou (KAM-610).

Antes havia um numero para o Secret inteiro: trocar uma chave qualquer reiniciava todos os servicos na instalacao
seguinte, o `litellm` e o Chatwoot incluidos. Agora cada chave guarda o numero da escrita em que mudou, e um servico
leva o maior dos que le. Uma escrita da sempre um numero novo: mudar uma chave que ele le muda-lhe o resumo.

O `trocar` (KAM-577) reinicia ele proprio quem le a chave, e no fim repoe o numero que ela tinha: a instalacao seguinte
nao volta a reiniciar quem ja arrancou com o valor novo. Um passo que caia a meio, ou que veja outro comando mexer nos
valores, deixa o numero novo. Ficam de fora o `postgres` e a fila, que ele nao reinicia por nao precisarem.

**Na duvida, reinicia todos**, como antes. Quem escreve deixa em `de` o numero a que as chaves se referem. Se um comando
de uma versao anterior subir o numero sem saber das chaves, os dois deixam de bater certo, e vale o do Secret inteiro.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping

#: O que os guioes que escrevem o Secret levam dentro: corre no no, em Python 3.8, e nenhum valor passa por aqui.
SUBIR = r'''
def ler_as_versoes(dados, todas):
    """(o numero do Secret, o de cada chave). Sem registo que sirva, `todas` levam o do Secret: ninguem fica para tras."""
    antes = int(dados.get("versao") or "0")
    try:
        lidas = json.loads(dados.get("versoes") or "{}")
    except ValueError:
        lidas = {}
    if not isinstance(lidas, dict) or lidas.get("de") != antes or not isinstance(lidas.get("chaves"), dict):
        lidas = {"chaves": dict.fromkeys(todas, antes)}
    return antes, dict(lidas["chaves"])


def subir_as_versoes(dados, mudaram, todas):
    """`{versao, versoes}` para o ConfigMap dos nomes, com um numero novo nas que mudaram."""
    antes, chaves = ler_as_versoes(dados, todas)
    agora = antes + (1 if mudaram else 0)
    chaves.update(dict.fromkeys(mudaram, agora))
    return {"versao": str(agora), "versoes": json.dumps({"de": agora, "chaves": chaves}, sort_keys=True)}


def mudar_os_nomes(espaco, nome, mudar):
    """Le, muda e escreve o ConfigMap dos nomes; `None` se nao deu. Outro comando que o escreva entretanto faz recomecar da
    leitura: sem isso, um apagava o numero que o outro acabara de dar."""
    for _ in range(5):
        lida = kubectl("-n", espaco, "get", "configmap", nome, "--ignore-not-found", "-o", "json")
        if lida.returncode != 0:
            continue
        lido = json.loads(lida.stdout) if lida.stdout.strip() else {}
        dados = mudar(dict(lido.get("data") or {}))
        metadados = {"name": nome, "namespace": espaco}
        if (lido.get("metadata") or {}).get("resourceVersion"):
            metadados["resourceVersion"] = lido["metadata"]["resourceVersion"]
        # KAM-333: o ConfigMap ja teve outros donos (um `kubectl patch`); sem forcar, o servidor recusava (medido em staging).
        if kubectl("apply", "--server-side", "--force-conflicts", "--field-manager", ESPEC.get("gestor") or "kamba-staging", "-f", "-",
                   entrada=json.dumps({"apiVersion": "v1", "kind": "ConfigMap", "metadata": metadados, "data": dados})).returncode == 0:
            return dados
    return None
'''


def _referencias(no: object) -> Iterator[tuple[str, str | None, bool]]:
    """(Secret, chave, opcional) de tudo o que um Pod le de um Secret; a chave e `None` se o leva inteiro."""
    if isinstance(no, Mapping):
        for campo, valor in no.items():
            if campo in ("secret", "secretKeyRef", "secretRef") and isinstance(valor, Mapping):
                nome, opcional = valor.get("secretName") or valor.get("name"), bool(valor.get("optional"))
                if campo == "secretKeyRef":
                    yield nome, valor["key"], opcional
                elif campo == "secret" and valor.get("items"):
                    yield from ((nome, i["key"], opcional) for i in valor["items"])
                else:
                    yield nome, None, opcional
            else:
                yield from _referencias(valor)
    elif isinstance(no, list):
        for item in no:
            yield from _referencias(item)


def do_servico(dados: Mapping[str, str], objectos: Iterable[Mapping], segredos: Iterable[str]) -> str:
    """O que entra no resumo dos Pods destes objectos: a maior versao das chaves que leem, ou a do Secret inteiro."""
    segredos, inteira = set(segredos), dados.get("versao", "")
    lidas = [(c, o) for nome, c, o in _referencias([o.get("spec") for o in objectos]) if nome in segredos]
    if not lidas:
        return ""
    try:
        registo = json.loads(dados.get("versoes") or "{}")
        chaves = registo["chaves"] if str(registo["de"]) == inteira else {}
        if not all(type(n) is int for n in chaves.values()):
            return inteira
    except (ValueError, KeyError, TypeError, AttributeError):
        return inteira
    # Uma chave opcional que nunca existiu nao tem numero; ganha um quando nascer, e o servico troca-se.
    if any(c is None or (c not in chaves and not opcional) for c, opcional in lidas):
        return inteira
    # KAM-653: quem so le uma que ainda nao existe nao se troca pelas outras; sem registo que valha, conta o Secret inteiro.
    return str(max((chaves[c] for c, _ in lidas if c in chaves), default="" if chaves else inteira))


__all__ = ["SUBIR", "do_servico"]
