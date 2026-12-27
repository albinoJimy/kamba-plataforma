"""A encomenda que ficou sem resposta, em `staging` (KAM-440): o cliente sabe se ela existe, e nunca ha duas.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `consulta`. A falha provoca-se na base: uma tranca na
oferta do `stg-carregador` prende o COM **depois** de ele escrever a encomenda e antes de fechar a transaccao, ate o
Assistente desistir de esperar por ele.

1. **depois da escrita:** o cliente toca no Confirmar e le que se esta a confirmar; solta a tranca, a encomenda fecha-se, e o
   numero chega sem ele escrever nada, na confirmacao ou nas instrucoes para pagar. Uma encomenda, com a cobranca dela;
2. **nunca criada:** corta-se a ligacao do COM que esperava, e a encomenda desfaz-se. O cliente le que nao ficou registado
   (cerca de tres minutos, porque o COM so da um pedido por abandonado ao fim de dois), toca no Confirmar dessa mensagem, e
   fica uma so encomenda.

**O que muda em `staging`.** Enquanto a tranca dura, 90 s no maximo de cada vez, ninguem mais compra o `stg-carregador`. Ficam
**duas encomendas sinteticas** por pagar, com os contactos delas: a base nao deixa apaga-las. Demora cerca de seis minutos.
Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. encomenda-incerta --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

MEDICAO = r'''
import threading

PRENDE = "medicao-440-" + TRACO
#: O ultimo degrau da verificacao (300 s) mais o tempo da fila.
ESPERA_DA_VERIFICACAO = 360
A_CONFIRMAR = "Estou a confirmar se o seu pedido ficou registado"
FICOU = "o seu pedido ficou registado. O n\u00famero \u00e9 "
NAO_FICOU = "o seu pedido n\u00e3o ficou registado"
PRESO = ("application_name = 'com' AND EXISTS (SELECT 1 FROM pg_stat_activity m WHERE m.application_name = '%s' "
         "AND m.pid = ANY(pg_blocking_pids(a.pid)))" % PRENDE)


class oferta_presa:
    """`with oferta_presa() as presa:` a reserva do carregador espera. Solta-se sozinha aos 90 s."""

    def prender(self):
        kubectl("-n", ESPACO, "exec", "-i", "deployment/postgres", "--", "psql", "-U", ESPEC["admin"], "-d", ESPEC["base"],
                "-v", "ON_ERROR_STOP=1", "-q", tempo=120, entrada=(
                    "/*q:prender*/ SET application_name = '%s'; SET lock_timeout = '10s'; BEGIN; SELECT 1 FROM "
                    "platform.offer_terms WHERE tenant_id = '%s' AND sku = 'stg-carregador' AND deleted_at IS NULL "
                    "FOR UPDATE; SELECT pg_sleep(90); ROLLBACK;" % (PRENDE, TENANT)))

    def presa(self):
        return um("/*q:presa*/ SELECT count(*) FROM pg_stat_activity WHERE application_name = '%s' "
                  "AND wait_event = 'PgSleep';" % PRENDE) == "1"

    def a_espera(self):
        """Quantas transaccoes do COM esperam pela oferta: ja escreveram a encomenda."""
        return int(um("/*q:a-espera*/ SELECT count(*) FROM pg_stat_activity a WHERE %s;" % PRESO) or 0)

    def cortar(self):
        """O COM perde a ligacao a meio: a base desfaz a encomenda."""
        sql("/*q:cortar*/ SELECT pg_terminate_backend(a.pid) FROM pg_stat_activity a WHERE %s;" % PRESO)

    def soltar(self):
        sql("/*q:soltar*/ SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = '%s';" % PRENDE)

    def __enter__(self):
        threading.Thread(target=self.prender, daemon=True).start()
        if not esperar(self.presa, 20):
            self.soltar()
            raise Falhou("inconclusivo: a oferta nao ficou presa")
        return self

    def __exit__(self, *_):
        with a_repor():
            self.soltar()
            solta = bool(esperar(lambda: not self.presa(), 20))
            emitir("a oferta solta", solta)
            if not solta:
                raise Falhou("a oferta continua presa")
        return False


def ditas_com(cliente, trecho, desde):
    """As mensagens da verificacao com este trecho: `[(texto, ids das opcoes)]`."""
    linhas = sql("/*q:verificacao*/ SELECT encode(convert_to(texto, 'UTF8'), 'hex'), encode(convert_to("
                 "coalesce(botoes, '[]'::jsonb)::text, 'UTF8'), 'hex') FROM platform.agent_replies "
                 "WHERE contact_id = '%s' AND criado_at > '%s';" % (cliente.contacto, desde))
    lidas = [(bytes.fromhex(t).decode(), [o["id"] for o in json.loads(bytes.fromhex(b).decode())]) for t, b in linhas]
    return [l for l in lidas if trecho in l[0]]


def confirmar_sem_resposta(cliente, passo, presa):
    """Toca no Confirmar com a oferta presa. Devolve o id do botao."""
    r = pedir_o_carregador(cliente)
    exigir(passo + ": o resumo", len(ids_de(r, "confirm:")) == 1, "nao chegou ao Confirmar", reply_id=r["id"])
    botao = ids_de(r, "confirm:")[0]
    r = tocar_no_id(cliente, botao)
    exigir(passo + ": a duvida", A_CONFIRMAR in r["texto"] and not ids_de(r, "confirm:"),
           "nao disse que esta a confirmar, ou deixou pedir outra vez", reply_id=r["id"])
    esperam = presa.a_espera()
    exigir(passo + ": a falha", esperam >= 1 and encomendas(cliente) == 0,
           "inconclusivo: o COM nao ficou preso depois de escrever", a_espera=esperam, encomendas=encomendas(cliente))
    return botao


def depois_da_escrita(cliente):
    with oferta_presa() as presa:
        confirmar_sem_resposta(cliente, "depois da escrita", presa)
        desde = cliente.escritas[-1]
    # As instrucoes para pagar tambem levam o numero; se sairem antes, a verificacao cala-se.
    ditas = esperar(lambda: [d for n in cobrancas(cliente) for d in ditas_com(cliente, n, desde)], ESPERA_DA_VERIFICACAO) or []
    numeros, confirmadas = list(cobrancas(cliente)), ditas_com(cliente, FICOU, desde)
    certas = [d for d in confirmadas if FICOU + numeros[0] in d[0]] if numeros else []
    exigir("o numero sem o cliente escrever", bool(ditas) and len(numeros) == 1 and len(confirmadas) == len(certas) <= 1,
           "nao chegou o numero da encomenda, ou a confirmacao dele repetiu-se", mensagens=len(ditas),
           confirmacoes=len(confirmadas), cobrancas=len(numeros))
    emitir("quem disse o numero", True, a_verificacao=len(confirmadas), ao_todo=len(ditas))
    exigir("uma encomenda", encomendas(cliente) == 1, "nao ha exactamente uma", encomendas=encomendas(cliente))


def nunca_criada(cliente):
    with oferta_presa() as presa:
        botao = confirmar_sem_resposta(cliente, "nunca criada", presa)
        desde = cliente.escritas[-1]
        presa.cortar()
        exigir("a encomenda desfeita", bool(esperar(lambda: presa.a_espera() == 0, 20)) and encomendas(cliente) == 0,
               "a ligacao do COM nao se cortou", encomendas=encomendas(cliente))
    ditas = esperar(lambda: ditas_com(cliente, NAO_FICOU, desde), ESPERA_DA_VERIFICACAO) or []
    exigir("nao ficou registado", len(ditas) == 1 and botao in ditas[0][1] and encomendas(cliente) == 0,
           "nao o disse uma vez com o Confirmar do mesmo carrinho", mensagens=len(ditas), encomendas=encomendas(cliente))
    tocar_no_id(cliente, botao)
    esperar(lambda: encomendas(cliente) >= 1, 60)
    exigir("o mesmo carrinho confirmado", encomendas(cliente) == 1, "nao ficou exactamente uma",
           encomendas=encomendas(cliente))


def medir_a_encomenda_incerta():
    flags = flags_dos_pods("KAMBA_ENCOMENDA_INCERTA")
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "nao esta ligada em todos", flags=flags)
    escrita, desfeita = Cliente(), Cliente()
    try:
        escrita.consentir("ola")
        depois_da_escrita(escrita)
        desfeita.consentir("ola")
        nunca_criada(desfeita)
    finally:
        with a_repor():
            # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza do outro.
            for c in [c for c in (escrita, desfeita) if c.contacto and encomendas(c)]:
                clientes.remove(c)
                emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''

PECAS = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + MEDICAO


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("encomenda-incerta: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_encomenda_incerta()\n")
    return texto.replace(conversa.ANCORA, PECAS + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
