"""O ensaio do KAM-291: o cliente que volta depois da retencao, numa pilha de dev levantada.

    python db/ensaio_volta_dev.py --projecto nome [--env .env] [--relatorio r.json]

Com a pilha do `infra/compose/docker-compose.dev.yml` de pe, com o perfil
`consumidores`, e ja semeada (`db/semente_dev.py`). Entra pelos *webhooks* do GWY,
como o `db/ensaio_compra_dev.py`, e mede as quatro combinacoes do criterio 1:

    1  um contacto novo compra: «quero comprar arroz agulha», o botao, uma encomenda
    2  a retencao do AGR apaga o *thread*: o `kamba_agr.retencao.varrer` com o
       `kamba_batch`, dentro do contentor do AGR, com o relogio 31 dias a frente
    3  com ou sem a linha da TLS: «sem» apaga a `tool_idempotency` do tenant, que
       e o que a purga pendente da politica de retencao fara
    4  o mesmo contacto volta e compra outra vez, o mesmo conteudo ou outro
       (a mesma frase, ou dois sacos em vez de um)

O que se conta: se a volta deu botao, se o botao e o mesmo da primeira compra,
quantas encomendas novas nasceram, e o que a resposta disse (registado, recusado,
ou outra coisa) — e se citou o numero da encomenda antiga.

A retencao apaga **todos** os *threads* da pilha, porque o relogio esta 31 dias a
frente: as combinacoes correm uma a uma e cada uma tem o seu contacto.

Nao corre no CI: precisa da pilha. O relatorio leva contagens e classes, e nenhum
identificador de encomenda, botao, numero nem segredo.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ensaio_compra_dev as compra  # noqa: E402
import semente_dev as semente  # noqa: E402

OUTRO = "quero comprar 2 sacos de arroz agulha"
COMBINACOES = (
    ("com_linha", "igual"),
    ("com_linha", "outro"),
    ("sem_linha", "igual"),
    ("sem_linha", "outro"),
)

#: A retencao, com o papel e a funcao do AGR, e o condutor da imagem dele
#: (`pg8000`). O relogio vai 31 dias a frente.
RETER = (
    "import datetime as d, os, pg8000.dbapi\n"
    "from kamba_agr import retencao\n"
    "l = pg8000.dbapi.connect(host='postgres', database=os.environ['KAMBA_DB_NAME'], user='kamba_batch',\n"
    "                         password=os.environ['KAMBA_SECRET_DB_BATCH_PASSWORD'])\n"
    "agora = d.datetime.now(d.timezone.utc) + d.timedelta(days=31)\n"
    "print(len(retencao.varrer(l, agora)))\n"
    "l.close()\n"
)


def reter(pilha: semente.Pilha, valores: dict[str, str]) -> int:
    """Corre a retencao do AGR e devolve quantos *threads* apagou."""
    r = pilha.correr(
        "exec", "-T", "-e", "KAMBA_DB_NAME", "-e", "KAMBA_SECRET_DB_BATCH_PASSWORD",
        "agr", "python", "-c", RETER,
        entrada={
            "KAMBA_DB_NAME": valores["KAMBA_DB_NAME"],
            "KAMBA_SECRET_DB_BATCH_PASSWORD": valores["KAMBA_SECRET_DB_BATCH_PASSWORD"],
        },
    )
    if r.returncode != 0:
        raise RuntimeError(f"a retencao saiu com {r.returncode}: {r.stderr[-400:]}")
    return int(r.stdout.strip().splitlines()[-1])


def _classe(texto: str) -> str:
    if "ficou registado" in texto:
        return "registado"
    if "ja nao esta valida" in texto:
        return "recusado"
    # Sem algarismos: a resposta pode levar um numero de encomenda.
    return "outra: " + re.sub(r"\d", "#", texto)[:80]


def comprar(base: compra.Base, cliente: compra.Cliente, contacto: str | None, texto: str,
            espera: float) -> tuple[str | None, dict]:
    """Uma proposta e um toque. Devolve o contacto e o que se mediu (o botao sai do relatorio).

    Sem `contacto`, e a primeira mensagem do cliente, e o contacto e o que ela criou.
    **A proposta e sempre o primeiro turno do *thread***, na ida e na volta: e o
    que poe as duas no mesmo ordinal, que e o caso que o criterio 1 mede.
    """
    conhecidos = base.contactos() if contacto is None else set()
    antes = len(base.respostas(contacto)) if contacto else 0
    cliente.escrever(texto)
    if contacto is None:
        contacto = base.esperar_contacto(conhecidos, espera)
        if contacto is None:
            return None, {"botao": None, "proposta": "sem contacto"}
    proposta = base.esperar_resposta(contacto, antes, espera)
    botoes = [b for b in compra._ids(proposta) if b.startswith("confirm:")]
    if len(botoes) != 1:
        return contacto, {"botao": None, "proposta": _classe((proposta or {}).get("texto", "sem resposta"))}
    encomendas = base.encomendas()
    antes = len(base.respostas(contacto))
    cliente.tocar(botoes[0])
    resposta = base.esperar_resposta(contacto, antes, espera) or {}
    return contacto, {
        "botao": botoes[0],
        "encomendas_novas": base.encomendas() - encomendas,
        "resposta": _classe(resposta.get("texto", "sem resposta")),
        "texto": resposta.get("texto", ""),
    }


def numero_da_encomenda(base: compra.Base, contacto: str) -> list[str]:
    return base.ler(
        f"SELECT numero_publico FROM platform.orders_mirror WHERE {compra.DO_TENANT} "
        f"AND contact_id = '{contacto}'"
    )


def medir_uma(base: compra.Base, pilha: semente.Pilha, valores: dict[str, str], linha: str,
              conteudo: str, espera: float, tentativas: int) -> dict:
    r: dict[str, object] = {"linha_da_tls": linha, "conteudo": conteudo}
    primeira, cliente, contacto = None, None, None
    for tentativa in range(1, tentativas + 1):
        cliente = compra.Cliente(valores)
        contacto, primeira = comprar(base, cliente, None, compra.PEDIDO, espera)
        if primeira["botao"]:
            r["tentativa"] = tentativa
            break
    if not primeira or not primeira["botao"] or cliente is None or contacto is None:
        r["primeira"] = primeira and {k: v for k, v in primeira.items() if k not in ("botao", "texto")}
        return r
    r["primeira"] = {"encomendas_novas": primeira["encomendas_novas"], "resposta": primeira["resposta"]}
    antigo = numero_da_encomenda(base, contacto)
    r["threads_apagados"] = reter(pilha, valores)
    if linha == "sem_linha":
        r["linhas_da_tls_apagadas"] = len(base.ler(
            f"DELETE FROM platform.tool_idempotency WHERE {compra.DO_TENANT} RETURNING 1"
        ))
    _, volta = comprar(base, cliente, contacto, compra.PEDIDO if conteudo == "igual" else OUTRO, espera)
    r["volta"] = {
        "deu_botao": bool(volta["botao"]),
        "mesmo_botao": volta["botao"] == primeira["botao"],
        "encomendas_novas": volta.get("encomendas_novas"),
        "resposta": volta.get("resposta") or volta.get("proposta"),
        "cita_a_encomenda_antiga": bool(antigo) and antigo[0] in volta.get("texto", ""),
    }
    return r


def avaliar(r: dict) -> bool:
    """A correccao: a volta da botao novo e uma encomenda nova, registada."""
    volta = r.get("volta") or {}
    # Sem *thread* apagado, a volta era um turno seguinte do mesmo *thread*, e a
    # compra nova nao dizia nada sobre a correccao (revisao adversarial).
    return (
        int(r.get("threads_apagados") or 0) >= 1
        and volta.get("deu_botao") is True and volta.get("mesmo_botao") is False
        and volta.get("encomendas_novas") == 1 and volta.get("resposta") == "registado"
        and volta.get("cita_a_encomenda_antiga") is False
    )


def main() -> int:
    analisador = argparse.ArgumentParser(description="O cliente que volta depois da retencao (KAM-291)")
    analisador.add_argument("--projecto", required=True)
    analisador.add_argument("--env", type=Path, default=semente.RAIZ / ".env")
    analisador.add_argument("--espera", type=float, default=90, help="segundos a espera de cada resposta")
    analisador.add_argument("--tentativas", type=int, default=3)
    analisador.add_argument("--relatorio", type=Path, default=None)
    argumentos = analisador.parse_args()
    env = argumentos.env.resolve()
    valores = dict(semente._valores(env))
    pilha = semente.Pilha(env, valores, argumentos.projecto)
    semente.recusas_do_anfitriao(pilha)
    base = compra.Base(pilha, valores)
    relatorio = {"combinacoes": []}
    for linha, conteudo in COMBINACOES:
        uma = medir_uma(base, pilha, valores, linha, conteudo, argumentos.espera, argumentos.tentativas)
        uma["compra_nova"] = avaliar(uma)
        relatorio["combinacoes"].append(uma)
    texto = json.dumps(relatorio, indent=2, ensure_ascii=False)
    print(texto)
    if argumentos.relatorio:
        argumentos.relatorio.write_text(texto + "\n", encoding="utf-8", newline="\n")
    return 0 if all(c["compra_nova"] for c in relatorio["combinacoes"]) else 1


if __name__ == "__main__":
    sys.exit(main())
