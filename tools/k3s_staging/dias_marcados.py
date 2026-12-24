"""Um dia que o dono fecha, na conversa do cliente, em `staging` (KAM-474).

Ferramenta de medicao, nao gate: reusa o guiao do G2, as mensagens da `consulta` e a compra da `pontos_na_conversa`.
Corre com a loja de ensaio com um so ponto activo, o que a `levantamento` deixa, e sem dias marcados: um dia vizinho
fechado juntava-se ao da medicao na mesma frase, e o que se repoe no fim e a lista vazia.

1. a flag dos pontos esta ligada em cada Pod do AGR, e a loja tem um so ponto activo;
2. um cliente compra: o resumo diz a partir de quando se levanta;
3. o dono fecha esse dia: o carrinho passa a dizer um dia depois, e que a loja fecha nesse;
4. a morada da loja diz o mesmo dia fechado: e a outra leitura, a que nao passa pelo COM;
5. o dono desmarca, e o ponto volta a nao ter dias marcados.

**Nao fica encomenda nenhuma**, e o contacto limpa-se no fim. O dia desmarca-se mesmo quando a medicao falha a meio.

`python -m k3s_staging --root .. dias-marcados --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, levantamento, pontos_na_conversa, stock, valores

MEDICAO = r'''
import datetime, re
MESES = ("Janeiro", "Fevereiro", "Mar\u00e7o", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro",
         "Novembro", "Dezembro")


def dia_da_previsao(texto):
    """O dia de `a partir de 26/12/2026`, ou None."""
    achado = re.search(r"a partir de (\d{2})/(\d{2})/(\d{4})", texto)
    return datetime.date(*(int(n) for n in reversed(achado.groups()))) if achado else None


def marcar(ponto, dia, horas):
    """`horas` vazias fecham o dia, e a None desmarcam."""
    no_com("/internal/mark-pickup-days", pontos=[ponto["id"]], de=str(dia), ate=str(dia), horas=horas)


def medir_os_dias_marcados():
    flags = flags_dos_pods("KAMBA_PONTOS_DE_LEVANTAMENTO")
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "os pontos nao estao ligados em todos",
           flags=flags)
    activos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("a loja tem um ponto", len(activos) == 1, "a medicao pede um so ponto activo: corra antes a `levantamento`",
           activos=len(activos))
    loja = activos[0]
    exigir("o ponto sem dias marcados", loja["diasMarcados"] == [], "inconclusivo: retire no painel os dias marcados",
           dias=loja["diasMarcados"])
    cliente = Cliente()
    cliente.consentir("ola")
    r = comprar(cliente)
    prometido = dia_da_previsao(r["texto"])
    exigir("a previsao", prometido is not None, "o resumo nao diz a partir de quando se levanta", reply_id=r["id"])
    fechado = "echado a %d de %s" % (prometido.day, MESES[prometido.month - 1])
    try:
        marcar(loja, prometido, "")
        r = escrever(cliente, "ver carrinho")
        novo = dia_da_previsao(r["texto"])
        exigir("o dia fechado muda a previsao", novo is not None and novo > prometido and fechado in r["texto"],
               "continua a prometer o dia fechado, ou nao o diz", reply_id=r["id"], antes=str(prometido), depois=str(novo))
        r = escrever(cliente, "qual e a morada da loja?")
        exigir("a morada diz o dia fechado", fechado in r["texto"], "a informacao da loja nao diz o dia fechado",
               reply_id=r["id"])
    finally:
        with a_repor():
            for falta in (2, 1, 0):
                try:
                    marcar(loja, prometido, None)
                    break
                except Exception:
                    if not falta:
                        raise
                    time.sleep(5)
            dias = no_com("/internal/pickup-points", todos=False)["pontos"][0]["diasMarcados"]
            emitir("reposicao", dias == [], dias=dias)
            if dias:
                raise Falhou("o ponto ficou com dias marcados")
    r = escrever(cliente, "ver carrinho")
    exigir("desmarcado", fechado not in r["texto"] and dia_da_previsao(r["texto"]) is not None,
           "a conversa continua a dizer o dia fechado", reply_id=r["id"])
    exigir("nenhuma encomenda", encomendas(cliente) == 0, "a medicao deixou uma encomenda")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("dias-marcados: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_dias_marcados()\n")
    partes = (stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + levantamento.MEDICAO + pontos_na_conversa.MEDICAO
              + MEDICAO)
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
