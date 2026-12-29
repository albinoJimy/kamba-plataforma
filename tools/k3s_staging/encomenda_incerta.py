"""A encomenda que ficou sem resposta, em `staging` (KAM-440): o cliente sabe se ela existe, e nunca ha duas.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `consulta`. Sao tres falhas:

1. **depois da escrita:** o COM demora 21 s a fechar a encomenda que ja escreveu, e o Assistente desiste antes (duas voltas,
   cerca de 11 s). O cliente le que se esta a confirmar; a encomenda fecha-se, e o numero chega sem ele escrever nada, na
   confirmacao ou nas instrucoes para pagar. Uma encomenda, com a cobranca dela;
2. **cortada a meio:** a mesma demora, e corta-se a ligacao do COM, como quando o Pod ou a rede caem. A encomenda desfaz-se.
   Olha-se para a base durante o toque, e nao depois da resposta: com o Assistente lento, ela chegava com a encomenda fechada;
3. **a base presa:** uma tranca na oferta do `stg-carregador` dura mais do que as duas tentativas do COM (KAM-539). Ele desiste
   e nao grava nada.

Na 2 e na 3 o cliente le uma vez que o pedido nao ficou registado (cerca de tres minutos, porque o COM so da um pedido por
abandonado ao fim de dois), toca no Confirmar dessa mensagem, e fica uma so encomenda.

**Como se demora o COM.** Nao pode ser com uma tranca: ele so espera 3 s por ela. Sao tres `trigger` que adormecem 7 s cada um,
abaixo dos 8 s de uma instrucao, e so com o contacto da medicao. A funcao deles e temporaria: quando a sessao que os pos acaba,
mesmo cortada, a base apaga-a e apaga-os com ela. Se a base cair a meio, ficam, mas ja nao adormecem ninguem passados 90 s.

**O que muda em `staging`.** Os `trigger`, enquanto dura cada uma das duas primeiras falhas. Durante cada falha, 90 s no maximo,
quem mais compre o `stg-carregador` pode ouvir «ocupado». Ficam **tres encomendas sinteticas** por pagar, com os contactos
delas: a base nao deixa apaga-las. Demora cerca de seis minutos. Nao corras isto durante uma instalacao.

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
DE_CADA_VEZ = 7
#: Com que idade da encomenda por fechar o Assistente ja desistiu dela: as duas voltas dele levam cerca de 11 s.
JA_DESISTIU = 12
#: Do toque a encomenda a meio. A falha dura 90 s.
ESPERA_DO_MEIO = 75
PRESO = ("application_name = 'com' AND EXISTS (SELECT 1 FROM pg_stat_activity m WHERE m.application_name = '%s' "
         "AND m.pid = ANY(pg_blocking_pids(a.pid)))" % PRENDE)
#: Tres instrucoes seguidas da mesma transaccao: a encomenda, a reserva e o recibo. So a primeira conhece o contacto.
ONDE = (("orders_mirror", "INSERT"), ("stock_reservations", "INSERT"), ("order_intents", "UPDATE"))


class Falha:
    """Uma falha posta por uma sessao da base, que a segura 90 s no maximo: `with Falha() as falha:`."""

    espera = PRESO

    def texto(self):
        raise NotImplementedError

    def prender(self):
        kubectl("-n", ESPACO, "exec", "-i", "deployment/postgres", "--", "psql", "-U", ESPEC["admin"], "-d", ESPEC["base"],
                "-v", "ON_ERROR_STOP=1", "-q", tempo=120, entrada=(
                    "/*q:prender*/ SET application_name = '%s'; SET lock_timeout = '10s'; %s SELECT pg_sleep(90);"
                    % (PRENDE, self.texto())))

    def presa(self):
        return um("/*q:presa*/ SELECT count(*) FROM pg_stat_activity WHERE application_name = '%s' "
                  "AND wait_event = 'PgSleep';" % PRENDE) == "1"

    def a_espera(self):
        """Quantas transaccoes do COM estao paradas pela falha: ja escreveram a encomenda."""
        return int(um("/*q:a-espera*/ SELECT count(*) FROM pg_stat_activity a WHERE %s;" % self.espera) or 0)

    def soltar(self):
        sql("/*q:soltar*/ SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = '%s';" % PRENDE)

    def solta(self):
        return not self.presa() and um(
            "/*q:restos*/ SELECT count(*) FROM pg_trigger WHERE tgname = 'medicao_440';") == "0"

    def __enter__(self):
        threading.Thread(target=self.prender, daemon=True).start()
        if not esperar(self.presa, 20):
            self.soltar()
            raise Falhou("inconclusivo: a falha nao ficou posta")
        return self

    def __exit__(self, *_):
        with a_repor():
            self.soltar()
            solta = bool(esperar(self.solta, 20))
            emitir("a falha tirada", solta)
            if not solta:
                raise Falhou("a falha continua posta")
        return False


class oferta_presa(Falha):
    """A reserva do carregador espera por uma tranca, e o COM desiste dela."""

    def texto(self):
        return ("BEGIN; SELECT 1 FROM platform.offer_terms WHERE tenant_id = '%s' AND sku = 'stg-carregador' "
                "AND deleted_at IS NULL FOR UPDATE;" % TENANT)


class com_demorado(Falha):
    """A encomenda deste cliente demora a fechar-se depois de escrita. O COM nao espera por ninguem: esta so lento."""

    espera = "application_name = 'com' AND wait_event = 'PgSleep'"

    def __init__(self, cliente):
        self.cliente = cliente

    def texto(self):
        funcao = (
            "CREATE FUNCTION pg_temp.medicao_440() RETURNS trigger LANGUAGE plpgsql AS $f$ BEGIN "
            "IF TG_TABLE_NAME = 'orders_mirror' THEN IF NEW.contact_id = '%s' THEN "
            "PERFORM set_config('kamba.medicao_440', '1', true); END IF; END IF; "
            "IF current_setting('kamba.medicao_440', true) = '1' AND clock_timestamp() < '%%s' THEN PERFORM pg_sleep(%d); "
            "END IF; RETURN NULL; END $f$;" % (self.cliente.contacto, DE_CADA_VEZ))
        funcao = funcao % um("SELECT now() + interval '90 s';")
        return funcao + " ".join(
            "CREATE TRIGGER medicao_440 AFTER %s ON platform.%s FOR EACH ROW EXECUTE FUNCTION pg_temp.medicao_440();"
            % (quando, tabela) for tabela, quando in ONDE)

    def a_meio(self, cortar):
        """As encomendas escritas e por fechar de que o Assistente ja desistiu, sem ninguem atras delas. `cortar`: o COM
        perde a ligacao na mesma instrucao, e a base desfaz a encomenda."""
        return int(um(
            "/*q:%s*/ SELECT count(*)%s FROM pg_stat_activity a WHERE %s AND clock_timestamp() - a.xact_start >= interval '%d s' "
            "AND NOT EXISTS (SELECT 1 FROM pg_stat_activity m WHERE a.pid = ANY(pg_blocking_pids(m.pid)));"
            % ("cortar" if cortar else "a-meio", " FILTER (WHERE pg_terminate_backend(a.pid))" if cortar else "",
               self.espera, JA_DESISTIU)) or 0)

    def confirmar(self, passo, botao, cortar=False):
        """Toca no Confirmar e, ao mesmo tempo, apanha a encomenda a meio."""
        vistas = []
        vigia = threading.Thread(daemon=True, target=lambda: vistas.append(
            esperar(lambda: self.a_meio(cortar), ESPERA_DO_MEIO)))
        vigia.start()
        confirmar_sem_resposta(self.cliente, passo, botao)
        vigia.join(ESPERA_DO_MEIO + 30)
        exigir(passo + ": a falha", vistas == [1], "inconclusivo: nao se apanhou o COM parado depois de escrever", a_meio=vistas)

    def __exit__(self, *erro):
        # Tirar os `trigger` espera pela encomenda a meio, e quem viesse a seguir esperava pelos dois.
        esperar(lambda: self.a_espera() == 0, 4 * DE_CADA_VEZ)
        return super().__exit__(*erro)


def ditas_com(cliente, trecho, desde):
    """As mensagens da verificacao com este trecho: `[(texto, ids das opcoes)]`."""
    linhas = sql("/*q:verificacao*/ SELECT encode(convert_to(texto, 'UTF8'), 'hex'), encode(convert_to("
                 "coalesce(botoes, '[]'::jsonb)::text, 'UTF8'), 'hex') FROM platform.agent_replies "
                 "WHERE contact_id = '%s' AND criado_at > '%s';" % (cliente.contacto, desde))
    lidas = [(bytes.fromhex(t).decode(), [o["id"] for o in json.loads(bytes.fromhex(b).decode())]) for t, b in linhas]
    return [l for l in lidas if trecho in l[0]]


def chegar_ao_confirmar(cliente, passo):
    """Antes de por a falha, que so dura 90 s. Devolve o id do botao."""
    r = pedir_o_carregador(cliente)
    exigir(passo + ": o resumo", len(ids_de(r, "confirm:")) == 1, "nao chegou ao Confirmar", reply_id=r["id"])
    return ids_de(r, "confirm:")[0]


def confirmar_sem_resposta(cliente, passo, botao):
    r = tocar_no_id(cliente, botao)
    exigir(passo + ": a duvida", A_CONFIRMAR in r["texto"] and not ids_de(r, "confirm:"),
           "nao disse que esta a confirmar, ou deixou pedir outra vez", reply_id=r["id"])


def depois_da_escrita(cliente):
    botao = chegar_ao_confirmar(cliente, "depois da escrita")
    with com_demorado(cliente) as falha:
        falha.confirmar("depois da escrita", botao)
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


def cortada_a_meio(cliente):
    botao = chegar_ao_confirmar(cliente, "cortada a meio")
    with com_demorado(cliente) as falha:
        falha.confirmar("cortada a meio", botao, cortar=True)
        exigir("a encomenda desfeita", bool(esperar(lambda: falha.a_espera() == 0, 20)) and encomendas(cliente) == 0,
               "a ligacao do COM nao se cortou", encomendas=encomendas(cliente))
    return botao


def com_a_base_presa(cliente):
    """KAM-539: o COM desiste das duas vezes, com a oferta ainda presa."""
    botao = chegar_ao_confirmar(cliente, "a base presa")
    with oferta_presa() as falha:
        confirmar_sem_resposta(cliente, "a base presa", botao)
        exigir("a base presa: o COM desistiu", bool(esperar(lambda: falha.a_espera() == 0, 20)) and falha.presa()
               and encomendas(cliente) == 0, "inconclusivo: o COM ainda espera, ou a oferta soltou-se antes",
               encomendas=encomendas(cliente))
    return botao


def nao_ficou(cliente, passo, botao):
    """O cliente sabe que nao ficou, e repete com o mesmo botao."""
    desde = cliente.escritas[-1]
    ditas = esperar(lambda: ditas_com(cliente, NAO_FICOU, desde), ESPERA_DA_VERIFICACAO) or []
    exigir(passo + ": nao ficou registado", len(ditas) == 1 and botao in ditas[0][1] and encomendas(cliente) == 0,
           "nao o disse uma vez com o Confirmar do mesmo carrinho", mensagens=len(ditas), encomendas=encomendas(cliente))
    tocar_no_id(cliente, botao)
    esperar(lambda: encomendas(cliente) >= 1, 60)
    exigir(passo + ": o mesmo carrinho confirmado", encomendas(cliente) == 1, "nao ficou exactamente uma",
           encomendas=encomendas(cliente))


def medir_a_encomenda_incerta():
    flags = flags_dos_pods("KAMBA_ENCOMENDA_INCERTA")
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "nao esta ligada em todos", flags=flags)
    todos = escrita, cortada, presa = Cliente(), Cliente(), Cliente()
    try:
        presa.consentir("ola")
        outro = com_a_base_presa(presa)
        cortada.consentir("ola")
        botao = cortada_a_meio(cortada)
        # Vai no meio de proposito: as duas de cima esperam cerca de tres minutos pela resposta.
        escrita.consentir("ola")
        depois_da_escrita(escrita)
        nao_ficou(presa, "a base presa", outro)
        nao_ficou(cortada, "cortada a meio", botao)
    finally:
        with a_repor():
            # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza dos outros.
            for c in [c for c in todos if c.contacto and encomendas(c)]:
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
