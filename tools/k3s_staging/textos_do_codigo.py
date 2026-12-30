"""Que texto do codigo por SMS chega ao telefone sem marca de spam? (KAM-573)

A 2026-12-29 o Truecaller marcava os codigos da KAMBA e nao os alertas, do mesmo remetente. Isto manda o texto de hoje e
tres outros ao **primeiro numero da lista autorizada**, com um minuto entre eles, e quem tem o telefone diz o que viu.

**Sem `--a-serio` nao sai nada**: confere no Pod do lote a chave e o numero, e mostra os textos. **Com `--a-serio`** cada texto
e um SMS verdadeiro, que **custa dinheiro**: so das 8 h as 20 h de Luanda, e so com a autorizacao de quem o recebe.
Para ao primeiro que o fornecedor nao aceite, e nunca repete sozinho. `--so 3,1` manda so esses, por essa ordem: a segunda volta
leva os que passaram e, no fim, o de hoje, para se saber que o filtro nao mudou a meio.

**Limites.** Os codigos sao inventados a cada envio e nao abrem nada. E um telefone so, e o texto de hoje vai primeiro: a aplicacao pode
aprender com ele, ou com quatro SMS em tres minutos, e marcar os seguintes. Se todos vierem marcados, repete-se um novo
sozinho, noutra altura, antes de dizer que nenhum passa. `aceite` e do fornecedor: a chegada, a marca e o som ve-os quem tem o telefone.
Nao toca na base nem na loja de ensaio. Nenhum numero sai do no.

`python -m k3s_staging --root .. textos-do-codigo --ambiente staging --ssh <destino> --chave <chave> [--so 1,2] [--a-serio]`.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

from . import aplicar, fonte, gerar, jornada, valores

#: O primeiro e o `otp_posse_telefone` de hoje (o ensaio confere-o). Os outros sao *propostas*.
TEXTOS = (
    "KAMBA: o seu codigo de confirmacao e {codigo}. Valido 5 min. Nao partilhe este codigo.",
    # Sem a frase final. So para medir: ela e o criterio 6 do KAM-116, e tira-la e decisao do fundador.
    "KAMBA: o seu codigo de confirmacao e {codigo}. Valido 5 min.",
    # Sem a palavra «codigo».
    "KAMBA: o seu numero de confirmacao e {codigo}. Valido 5 min. Nao partilhe este numero.",
    # Com uma frase antes. Muda tambem o tamanho e a posicao do numero: serve para escolher um texto, e nao para achar a causa.
    "KAMBA: fez um pedido na pagina da KAMBA. O seu codigo de confirmacao e {codigo}. Valido 5 min. Nao partilhe este codigo.",
)
INTERVALO_S = 60
TEMPO_S = 600

NO_LOTE = """
const { EnvSecretProvider } = await import("@kamba/core-ts/secrets");
const { REF_DESTINOS, chavesNoCofre, fornecedorEscolhido, numerosAutorizados, pedirSms, transporteDeSms } = await import("@kamba/core-ts/sms");
const { texto } = JSON.parse(process.env.KAMBA_ENSAIO);
const cofre = new EnvSecretProvider({ ambiente: "staging" });
const ler = (l) => l.catch(() => null);
let perfil = null;
try { perfil = fornecedorEscolhido(process.env); } catch {}
const chaves = perfil === null ? [] : await chavesNoCofre(cofre, perfil);
const numero = /^\\+244(9\\d{8})$/.exec(numerosAutorizados((await ler(cofre.get(REF_DESTINOS))) ?? "")[0] ?? "")?.[1];
const pronto = chaves.length > 0 && numero !== undefined;
const motivo = pronto && texto ? await pedirSms({ perfil, chaves, transporte: transporteDeSms({ env: process.env, url: perfil.url }) }, numero, texto) : null;
console.log(JSON.stringify({ pronto, motivo }));
"""

CORPO = r'''
import random, time

ESPACO = ESPEC["espaco"]
NA_PASTA_DO_LOTE = 'cd services/onboarding-web && KAMBA_ENSAIO="$1" exec node --input-type=module -e "$0"'


def no_lote(texto):
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/onboarding-lote", "-c", "onboarding-lote", "--",
                    *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA_DO_LOTE, ESPEC["node"], json.dumps({"texto": texto})]),
                    entrada="", tempo=60)
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return None


def dizer(numero, **resto):
    print(json.dumps(dict(resto, texto=numero)), flush=True)


def mandar_os_textos():
    a_serio, textos = ESPEC["a_serio"], ESPEC["textos"]

    def horas():
        if a_serio and not 8 <= time.gmtime(time.time() + 3600).tm_hour < 20:
            sair(2, "a serio, so das 8 h as 20 h de Luanda; o que ja saiu esta dito acima")

    horas()
    if not (no_lote("") or {}).get("pronto"):
        sair(2, "o lote nao tem fornecedor, a chave dele ou um numero autorizado: nao saiu nada")
    for i, (numero, modelo) in enumerate(textos):
        codigo = str(random.randint(100000, 999999))
        texto = modelo.replace("{codigo}", codigo)
        if not a_serio:
            dizer(numero, passo="a seco", tamanho=len(texto), corpo=texto)
            continue
        if i:
            time.sleep(ESPEC["intervalo"])
        horas()
        # Antes de gastar: com o `ssh` caido esta linha rebenta aqui, e o SMS nao sai sem ninguem o ver.
        dizer(numero, passo="vai sair", codigo=codigo, hora_utc=time.strftime("%H:%M:%S", time.gmtime()))
        lido = no_lote(texto)
        # Sem resposta do Pod, o pedido pode ter saido. Com `pronto` falso, o Pod nem o tentou.
        motivo = "sms_incerto" if lido is None else lido["motivo"] if lido["pronto"] else "lote_deixou_de_estar_pronto"
        dizer(numero, passo="mandado", aceite=motivo is None, motivo=motivo)
        if motivo is not None:
            sair(1, "parou no texto %d (%s)%s" % (numero, motivo, "; pode ter saido: ve o telefone antes de o repetir"
                                                   if motivo == "sms_incerto" else "; este nao saiu"))

mandar_os_textos()
'''


def escolher(pedido: str | None) -> list[tuple[int, str]]:
    todos = {str(n): (n, t) for n, t in enumerate(TEXTOS, 1)}
    nomes = list(todos) if pedido is None else [p.strip() for p in pedido.split(",")]
    # Um repetido na mesma corrida e quase de certeza engano, e paga-se.
    if len(set(nomes)) != len(nomes) or not set(nomes) <= set(todos):
        raise aplicar.Recusado(f"textos-do-codigo: --so quer numeros de 1 a {len(TEXTOS)}, sem repetir")
    return [todos[n] for n in nomes]


def guiao(ambiente: str, kubectl: list[str], _configuracao: dict[str, str] | None = None, *, so: str | None = None,
          a_serio: bool = False) -> str:
    """A `_configuracao` e so a forma comum dos guioes: este nao le a base."""
    # O preludio do `segredos` so ate as duas travas do ambiente: sem escrever nada e sem ler o Secret.
    preludio = valores.GUIAO[: valores.GUIAO.index("\nespaco = kubectl(")].replace('"segredos: "', '"textos-do-codigo: "')
    especificacao = {
        "ambiente": ambiente, "kubectl": kubectl, "espaco": gerar.espaco()["metadata"]["name"], "lancador": list(fonte.LANCADOR),
        "node": NO_LOTE, "textos": escolher(so), "intervalo": INTERVALO_S, "a_serio": a_serio,
    }
    return preludio.replace("@ESPEC@", base64.b64encode(json.dumps(especificacao).encode()).decode()) + "\n" + CORPO


def argumentos(analisador: argparse.ArgumentParser) -> None:
    jornada.argumentos(analisador)
    analisador.add_argument("--so", metavar="N,N", help="so estes textos, pelo numero")
    analisador.add_argument("--a-serio", action="store_true", help="manda um SMS verdadeiro por texto, que custa dinheiro")


def comando(raiz: Path, opcoes: argparse.Namespace, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    texto = guiao(opcoes.ambiente, ["k3s", "kubectl"], so=opcoes.so, a_serio=opcoes.a_serio)
    return valores.correr_no_no(transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave), texto, tempo=TEMPO_S, em_directo=True)
