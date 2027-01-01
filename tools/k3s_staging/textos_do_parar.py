"""Os dois textos do PARAR em `staging` (KAM-585): o «Saber mais» e a confirmacao, na versao 4.

Ferramenta de medicao, nao gate: reusa o guiao do G2. Um contacto sintetico:

1. os textos que cada Pod da entrada tem carregados sao, letra por letra, os da arvore de quem mede, e dizem a versao 4;
2. o toque em «Saber mais» poe na saida a mensagem que leva esse texto;
3. o PARAR poe na saida a confirmacao dele, uma so, e a conversa fica em `pausada`;
4. «continuar» escrito recebe o aviso de pausa, e escrito outra vez devolve a conversa ao assistente (KAM-635). A Meta
   recusa os numeros ficticios, e um aviso falhado nao conta como visto: o guiao marca-o entregue na base;
5. parado outra vez, quem escreve tres mensagens sem escolher passa a loja, com o motivo de quem nao pediu, e o toque no
   «Continuar» antigo tem resposta.

**Limites.** A base nao guarda o texto de uma mensagem do consentimento, so a chave dela: que a chave leva este texto prova-o o
`consentimento.test.ts`, com o mesmo codigo. O numero e ficticio, e a Meta recusa a entrega: ve-la num telefone e outra prova.

Nao fica nada: o contacto apaga-se no fim, como no G2.

`python -m k3s_staging --root .. textos-do-parar --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import aplicar, conversa, jornada, valores

FONTE = "packages/core-ts/src/consentimento/textos.ts"
NOMES = ("TEXTO_DO_SABER_MAIS", "TEXTO_DA_CONFIRMACAO_DO_PARAR")

#: No Pod, o modulo que a entrada executa. So saem a versao e os resumos.
NODE = r"""
const { createHash } = await import('node:crypto');
const { createRequire } = await import('node:module');
const { pathToFileURL } = await import('node:url');
const daqui = createRequire(process.cwd() + '/services/worker-canal/package.json');
const m = await import(pathToFileURL(daqui.resolve('@kamba/core-ts/consentimento')).href);
const r = (t) => createHash('sha256').update(t, 'utf8').digest('hex');
process.stdout.write('\n' + JSON.stringify({ versao: m.VERSAO_DOS_TEXTOS_DO_GATE, textos: [@NOMES@].map(r) }) + '\n');
""".replace("@NOMES@", ", ".join("m." + n for n in NOMES))

MEDICAO = r'''
def textos_do_pod(pod):
    feito = kubectl("-n", ESPACO, "exec", "-i", pod, "-c", "worker-canal-entrada", "--",
                    *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA, NODE_DO_PARAR]), entrada="", tempo=60)
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"codigo": feito.returncode}


def saidas_da_accao(cliente, accao):
    """As saidas que a ultima mensagem provocou com esta accao: a chave e `<accao>:<wamid>`, e as repeticoes acabam noutra coisa."""
    return sql("/*q:do-gate*/ SELECT id, state, coalesce(error_code::text, '') FROM platform.outbound_messages "
               "WHERE contact_id = '%s' AND right(idempotency_key, %d) = '%s';"
               % (cliente.contacto, len(accao) + 1 + len(cliente.wamids[-1]), accao + ":" + cliente.wamids[-1]))


def avisos_de_pausa(cliente):
    """Os avisos de pausa desde a ultima mensagem. A chave deles e `aviso:<conversa>:<resumo>:pausa`, sem o wamid."""
    return sql("/*q:avisos-de-pausa*/ SELECT id, state, coalesce(error_code::text, '') FROM platform.outbound_messages "
               "WHERE contact_id = '%s' AND created_at > '%s' AND idempotency_key ~ '^aviso:.*:pausa$' AND idempotency_key !~ '%s';"
               % (cliente.contacto, cliente.escritas[-1], REPETICAO))


def so_uma(cliente, rotulo, vistas, esperada):
    certo = len(vistas) == 1 and de(vistas[0]) in FINAIS
    emitir(rotulo + ": a mensagem certa", certo, contact_id=cliente.contacto, saidas=[[l[0], de(l)] for l in vistas])
    if not certo:
        raise Falhou("'%s': esperava-se uma saida de %s, e ha %d" % (rotulo, esperada, len(vistas)))


def sai_uma(cliente, rotulo, accao):
    cliente.exigir_saida(rotulo)
    so_uma(cliente, rotulo, saidas_da_accao(cliente, accao), accao)


def sai_o_aviso_de_pausa(cliente, rotulo):
    """O aviso saiu, um so, e fica entregue: a Meta recusa o numero ficticio, e um aviso `failed` nao conta como visto."""
    cliente.exigir_saida(rotulo)
    so_uma(cliente, rotulo, avisos_de_pausa(cliente), "aviso de pausa")
    # A recusa pode chegar depois do envio aceite, e desfazia a entrega: espera-se por ela antes de marcar.
    esperar(lambda: avisos_de_pausa(cliente)[0][1] == "failed", 20)
    sql("/*q:entregue*/ UPDATE platform.outbound_messages SET state = 'delivered', error_code = NULL, delivered_at = now() "
        "WHERE id = '%s' AND delivered_at IS NULL;" % avisos_de_pausa(cliente)[0][0])


def medir_os_textos_do_parar():
    lidos = {pod: textos_do_pod(pod) for pod in pods_de("worker-canal-entrada")}
    certo = bool(lidos) and all(l == DA_ARVORE for l in lidos.values())
    emitir("os textos em cada Pod", certo, versao=DA_ARVORE["versao"], pods=len(lidos))
    if not certo:
        raise Falhou("um Pod da entrada nao tem os textos desta arvore: %s" % json.dumps(lidos))
    cliente = Cliente()
    cliente.escrever("ola")
    cliente.exigir_saida("o aviso do consentimento")
    cliente.tocar("saber_mais")
    sai_uma(cliente, "Saber mais", "enviar_politica")
    cliente.escrever("PARAR")
    sai_uma(cliente, "PARAR", "registar_revogacao")
    cliente.exigir_modo("PARAR", "pausada")
    medir_a_retoma_por_escrito(cliente)


def medir_a_retoma_por_escrito(cliente):
    cliente.escrever("continuar")
    sai_o_aviso_de_pausa(cliente, "continuar sem aviso de pausa")
    cliente.exigir_modo("continuar sem aviso de pausa", "pausada")
    cliente.escrever("Continuar.")
    cliente.exigir_modo("continuar depois do aviso", "bot")
    cliente.exigir_saida("continuar depois do aviso")
    cliente.escrever("PARAR")
    cliente.exigir_modo("PARAR outra vez", "pausada")
    for texto in ("ola", "ainda estao ai"):
        cliente.escrever(texto)
        sai_o_aviso_de_pausa(cliente, "sem escolher: " + texto)
    cliente.escrever("quero continuar a compra")
    cliente.exigir_modo("tres mensagens sem escolher", "humano")
    motivos = [l[0] for l in sql(
        "/*q:motivos*/ SELECT h.motivo FROM platform.handoffs h JOIN platform.conversations c ON c.id = h.conversation_id "
        "WHERE c.contact_id = '%s';" % cliente.contacto)]
    emitir("o motivo que a loja le", motivos == ["sem_escolha_no_aviso"], contact_id=cliente.contacto, motivos=motivos)
    if motivos != ["sem_escolha_no_aviso"]:
        raise Falhou("a passagem de quem nao pediu ninguem ficou com os motivos %s" % json.dumps(motivos))
    cliente.tocar("continuar")
    sai_uma(cliente, "Continuar com a loja a responder", "ja_com_a_loja")
'''


def da_arvore(raiz: Path) -> dict[str, object]:
    """A versao e o resumo de cada texto, lidos do `textos.ts` desta arvore."""
    fonte = (raiz / FONTE).read_text(encoding="utf-8")
    versao = re.search(r'VERSAO_DOS_TEXTOS_DO_GATE = "(\d+)"', fonte)
    textos = []
    for nome in NOMES:
        achado = re.search(rf'export const {nome} =\s*(\[.*?\n\]\.join\("\\n"\)|"[^\n]*");', fonte, re.S)
        if achado is None or versao is None:
            raise aplicar.Recusado(f"textos-do-parar: nao se leu {nome} em {FONTE}")
        # Uma cadeia de aspas do TS le-se como JSON, e a lista tambem, sem a virgula do fim.
        corpo = achado[1].removesuffix('.join("\\n")')
        lido = json.loads(re.sub(r",\s*\]$", "]", corpo))
        textos.append(lido if isinstance(lido, str) else "\n".join(lido))
    return {"versao": versao[1], "textos": [hashlib.sha256(t.encode()).hexdigest() for t in textos]}


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str], textos: dict[str, object] | None = None) -> str:
    textos = textos or da_arvore(Path(__file__).resolve().parents[2])
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("textos-do-parar: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_textos_do_parar()\n")
    partes = f"NODE_DO_PARAR = {NODE!r}\nDA_ARVORE = {textos!r}\n{MEDICAO}"
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    texto = guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao, da_arvore(raiz))
    return valores.correr_no_no(transporte, texto, tempo=jornada.TEMPO_DO_GUIAO)
