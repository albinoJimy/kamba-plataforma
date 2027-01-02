"""As medicoes de `staging` que nao precisam de `staging`, em cada PR (KAM-473; gate G1, so aviso).

Cada ensaio corre o guiao inteiro de um comando de `tools/k3s_staging`, sem uma linha mudada, com o
`kubectl_falso.py` no lugar do `kubectl`. Um guiao novo entra aqui com uma linha em `GUIOES`, ou em `SO_EM_STAGING`
com a razao; sem nenhuma das duas, o primeiro ensaio falha.

**O que isto nao prova**, e continua a medir-se em `staging`: a entrega da Meta, o modelo real, o Chatwoot
real, uma instalacao, e as flags que estao mesmo nos Pods.
"""

from __future__ import annotations

import importlib
import os
import pkgutil
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from tests_jornadas.agr_apressado import PERIODO_AQUI
from tests_jornadas.partes import COM_AS_JORNADAS, EM_TODAS, NA_QUARTA, NA_TERCEIRA, PARTES, corre_aqui, parte
from tests_jornadas.pilha import RAIZ
from tests_jornadas.pilha_da_loja import PilhaDaLoja

import gate_bd
import k3s_staging  # noqa: I001  (o `pilha_da_loja` poe `tools/` no caminho)
from k3s_staging import encomendas_de_ensaio, jornada, limite, valores

#: Pela ordem em que correm: o `levantamento` deixa o ponto de que as compras precisam, e a `segunda_pessoa` fica para
#: o fim, porque levanta uma suspensao e durante 24 h nenhum pedido da loja expira (KAM-495): os que medem isso falhavam.
GUIOES = (
    "levantamento", "dias_marcados", "entregas", "stock", "definicoes", "carrinho", "dados_do_cliente",
    "entrega_ao_domicilio", "cancelar", "consulta", "pagamento", "numerario", "incompletos", "expirados_juntos", "paguei_qual",
    "comprovativo_sem_modelo",
    "fichas_juntas", "preparacao", "avisos_guardados", "resposta_da_pessoa", "avisos_ao_dono", "avisos_por_sms", "revisao", "pontos_na_conversa", "ficha",
    "avisos_da_meta",
    "menu", "filtros", "ajuda_na_pesquisa", "pesquisa_por_descricao",
    "reembolsos", "carrinho_guardado", "estado_da_venda", "textos_da_compra",
    "cancelar_encomenda", "pagar_a_antiga", "saida_e_entrega", "recebeu", "por_entregar", "codigo_do_artigo", "stock_por_ponto", "encomenda_incerta",
    "variantes", "sugestoes", "gestao", "avisos_fora_das_24h", "resposta_no_painel", "encomendas_de_ensaio", "assistente_no_painel",
    "aprovacao_do_dono", "retidos", "aviso_do_ritmo", "varios_clientes", "visita_a_loja",
    "segunda_pessoa",
)
#: Os guioes que so `staging` responde, e porque.
SO_EM_STAGING = {
    "escolhas": "para o `litellm` e le o registo dos Pods",
    "instalacao": "compra enquanto os Pods se trocam",
    "navegabilidade": "mede as 40 frases com o modelo verdadeiro",
    "passagem_falhada": "para o Chatwoot",
    "passagem_por_configurar": "tira um segredo do Chatwoot ao molde do HND e troca os Pods",
    "passagem_com_motivo": "para o Chatwoot",
    "corrigir_telefone": "le a conversa que o Chatwoot verdadeiro abriu, que esta pilha nao tem; a correccao corre em `tests_entrada.test_corrigir_telefone`",
    "lembretes": "troca o Pod do `com`",
    "conversa": "mede o que o modelo real responde",
    "frases": "mede o que o modelo real percebe",
    "frases_de_perigo": "mede o que o modelo real percebe, e a conversa que o Chatwoot verdadeiro abre",
    "perguntas_do_perigo": "pergunta ao modelo real, que esta pilha nao tem",
    "acesso_ao_atendimento": "entra no Chatwoot verdadeiro, que esta pilha nao tem",
    "jornada": "o gate G2: mede a instalacao, e nao o codigo",
    "atendimento": "nao mede: prepara a conta da loja no Chatwoot",
    "valores": "nao mede: gera os segredos do no",
    "purga_das_conversas": "corre a tarefa diaria num Pod e a purga do Chatwoot, que esta pilha nao tem; o SQL e a tarefa correm em `tests.test_retencao_bd`",
    "foto_do_produto": "grava a imagem pelo `onboarding-lote`, que esta pilha nao tem; quando sai prova-se em `test_foto_do_produto` do AGR e em `resposta.bd.test`",
    "trocar_a_fotografia": "le a imagem com o modelo real e espera pela volta do lote; a troca corre em `tests_entrada.test_tirar_a_fotografia`",
    "apagar_a_pedido": "espera pela volta do lote, que esta pilha nao tem; o apagamento corre em `tests_lote.test_apagamentos`",
    "copia_dos_dados": "abre a pagina pelo `onboarding-lote`, que esta pilha nao tem; a copia corre em `tests_lote.test_copia_dos_dados`",
    "textos_do_codigo": "corre no Pod do lote, que esta pilha nao tem, e so diz alguma coisa com SMS verdadeiros",
    "textos_do_parar": "le os textos que a imagem instalada tem em cada Pod da entrada; as chaves e os textos correm em `consentimento.test.ts`",
    "releitura": "espera pela tarefa de quinze em quinze minutos e pelo classificador real",
    "activacao_da_loja": "precisa do `onboarding-lote`; o guiao inteiro corre em `tests_jornadas.test_activacao`",
    "conta_confirmada": "corre depois da volta do lote, que esta pilha nao tem; o percurso corre em `tests_lote.test_conta_confirmada`",
    "numero_da_loja": "corre no Pod do lote, que esta pilha nao tem; o percurso corre em `tests_lote.test_numero_da_loja`",
    "templates_da_loja": "corre no Pod do lote, que esta pilha nao tem; o percurso corre em `tests_lote.test_templates_da_loja`",
    "sincronizacao_da_loja": "precisa do `onboarding-lote`; o guiao inteiro corre em `tests_jornadas.test_activacao`",
    "loja_no_primeiro_passo": "precisa do lote com o LiteLLM, o Chatwoot e o cofre; o guiao inteiro corre em `tests_integracao.test_loja_nova`",
    "registos_parados": "precisa do lote com o LiteLLM, o Chatwoot e o cofre; o guiao inteiro corre em `tests_integracao.test_loja_nova`",
    "registo_da_loja": "corre com o lote, o conversor e o antivirus, que esta pilha nao tem; o guiao inteiro corre em `tests_integracao.test_documentos_da_loja`",
    "registo_do_numero": "corre no Pod do `gwy-canais`, que esta pilha nao tem; o guiao inteiro corre em `tests_jornadas.test_activacao`",
    "catalogo_da_loja": "precisa do `onboarding-lote`; o guiao inteiro corre em `tests_jornadas.test_activacao`",
    "cartao_da_loja": "corre no Pod do lote, que esta pilha nao tem; o guiao inteiro corre em `tests_jornadas.test_activacao`",
    "canais": "mede os nomes de rede, a borda e a credencial do no; o percurso corre em `tests_integracao.test_gwy_canais`",
}
#: O sossego antes da limpeza: em `staging` cobre um consumidor atrasado; aqui a base deita-se fora.
SOSSEGO_AQUI = 2
#: Os dois minutos do `TECTO_DA_ESPERA_S` do AGR, e mais um para a mensagem sair.
ESPERA_DO_QUE_SAI = 180
#: Os avisos destes contactos, das conversas e das encomendas deles, que um consumidor subscrito ainda nao tratou.
SQL_POR_SAIR = """
SELECT s.consumer, o.tipo
  FROM platform.events_outbox o
  JOIN platform.evt_subscricoes s ON s.tipo = o.tipo AND s.activo AND o.envelope->'finalidades' ? s.finalidade
 WHERE EXISTS (SELECT 1 FROM (SELECT unnest(%s::text[]) AS id
                              UNION ALL SELECT id::text FROM platform.conversations WHERE contact_id::text = ANY(%s)
                              UNION ALL SELECT id::text FROM platform.orders_mirror WHERE contact_id::text = ANY(%s)) d
                WHERE strpos(o.envelope::text, d.id) > 0)
   AND NOT EXISTS (SELECT 1 FROM platform.events_consumed c WHERE c.consumer = s.consumer AND c.event_id = o.event_id)
"""
#: A volta dos lembretes corre de segundos em segundos, e nao de cinco em cinco minutos.
ESPERA_DO_JOB_AQUI = 60
TEMPO_DE_UM_GUIAO = 300
#: Para a parte toda, jornadas incluidas, a contar de quando a suite carrega: contado so daqui, somava-se ao tempo
#: das jornadas e passava o limite do `gate_bd`, que corta a suite a meio. O que sobra e para arrumar a pilha.
ORCAMENTO_S = gate_bd.TEMPO_MAXIMO_DOS_EVENTOS - 150

FALSO = RAIZ / "db" / "tests_jornadas" / "kubectl_falso.py"

_PILHA: PilhaDaLoja | None = None
_CASA = tempfile.TemporaryDirectory()
_FIM = time.monotonic() + ORCAMENTO_S


def setUpModule() -> None:  # noqa: N802
    global _PILHA
    _PILHA = PilhaDaLoja()


def tearDownModule() -> None:  # noqa: N802
    if _PILHA is not None:
        _PILHA.parar()


def confirmado() -> int:
    """O que a loja ja confirmou, como a `platform.manual_janela` o soma, mas sem o dia: uma corrida pode passar a meia-noite."""
    ((soma,),) = _PILHA.ler(
        "SELECT coalesce(sum(c.amount_minor), 0)::bigint FROM platform.payment_charges c WHERE c.id IN ("
        "SELECT m.charge_id FROM platform.manual_confirmations m WHERE m.tenant_id = %s "
        "AND m.fase IN ('confirmacao', 'segunda_aprovacao') AND m.decisao = 'confirma' AND m.valor_bate)", jornada.TENANT)
    return soma


def por_confirmar() -> list[tuple]:
    """Um pagamento que fica a espera da loja chega ao dono verdadeiro quando ele escreve, e dispara um alerta ao fim de horas."""
    return _PILHA.ler("SELECT order_id::text FROM platform.payment_charges WHERE tenant_id = %s AND estado = 'pendente_confirmacao'",
                      jornada.TENANT)


def pagas_por_entregar() -> list[str]:
    """Sete dias depois, cada uma e um sinal `nao_entrega` na escada de risco da loja (KAM-528)."""
    return [i for (i,) in _PILHA.ler("SELECT id::text FROM platform.orders_mirror WHERE tenant_id = %s AND estado = 'paga' "
                                     "AND entregue_at IS NULL", jornada.TENANT)]


def trocar(texto: str, padrao: str, novo: str) -> str:
    """Uma adaptacao ao ensaio. Estao todas no `guiao_de`; o resto do guiao corre como em `staging`."""
    texto, trocas = re.subn(padrao, novo, texto, flags=re.M)
    if trocas != 1:
        raise AssertionError(f"um guiao de `staging` mudou: reveja {padrao}")
    return texto


def guiao_de(nome: str, *partes: str) -> str:
    kubectl = [sys.executable, str(FALSO)]
    base = {nome: os.environ[nome] for nome in ("POSTGRES_USER", "KAMBA_DB_NAME")}
    texto = importlib.import_module(f"k3s_staging.{nome}").guiao("staging", kubectl, {**valores.Configuracao(RAIZ).valores, **base}, *partes)
    texto = trocar(texto, r"^SOSSEGO = \d+$", f"SOSSEGO = {SOSSEGO_AQUI}")
    if "\nSEGUNDOS_ATE_CONFIRMAR = " in texto:
        # Meio minuto por confirmacao nao cabe no prazo da parte; que cada uma o espera, ve-o o `test_fecho`, e o SQL o `test_limite_do_lote`.
        texto = trocar(texto, r"^SEGUNDOS_ATE_CONFIRMAR = \d+$", "SEGUNDOS_ATE_CONFIRMAR = 0")
    if nome in ("carrinho_guardado", "textos_da_compra"):
        # A espera junto as 08:00 e as 20:00 cobre as voltas de cinco minutos de `staging`; aqui sao de segundos.
        for hora in ("07", "19"):
            texto = trocar(texto, f"'{hora}:40'", f"'{hora}:58'")
        texto = trocar(texto, r"^ESPERA_DO_JOB = \d+$", f"ESPERA_DO_JOB = {ESPERA_DO_JOB_AQUI}")
        texto = trocar(texto, r"^    chegou_a_hora\(cliente\)\n(?=    feito = kubectl)",
                       f"    import fcntl; trinco = open({_PILHA.trinco!r}, 'w'); fcntl.flock(trinco, fcntl.LOCK_EX)\n"
                       "    chegou_a_hora(cliente)\n")
    if nome == "visita_a_loja":
        # Esta pilha nao tem o `onboarding-lote`: escreve-se o que a varredura dele escreve. Que ele o faz, ve-o o `confianca.bd.test`.
        texto = trocar(texto, r"^    esperar_pela_varredura\(\)$", "    por_no_nivel(1, 'recalibracao')")
    if nome == "por_entregar":
        # Pela mesma razao, o recalculo que a entrega dispara escreve-se aqui.
        texto = trocar(texto, r"^    esperar_pelo_recalculo\(\)$", "    por_confianca(tecto, 'NULL')")
    if nome == "comprovativo_sem_modelo":
        # Aqui o AGR nao tem o limite de memoria do Pod, e sem ele a medicao recusa.
        texto = trocar(texto, r"^livre = folga\(\)$", "livre = None")
    if nome == "expirados_juntos":
        for hora in ("07", "19"):
            texto = trocar(texto, f"'{hora}:50'", f"'{hora}:58'")
    return texto


class Medicoes(unittest.TestCase):
    def test_00_cada_guiao_corre_aqui_ou_diz_porque_nao(self) -> None:
        modulos = {
            m.name: importlib.import_module(f"k3s_staging.{m.name}")
            for m in pkgutil.iter_modules(k3s_staging.__path__) if m.name != "__main__"
        }
        medicoes = {nome for nome, m in modulos.items() if hasattr(m, "comando") and hasattr(m, "guiao")}
        self.assertEqual(medicoes, {*GUIOES, *SO_EM_STAGING})

    def test_00_as_partes_juntas_correm_todos_os_guioes(self) -> None:
        partes = {p: {g for g in GUIOES if corre_aqui(g, p)} for p in PARTES}
        self.assertEqual(set().union(*partes.values()), set(GUIOES))
        for guiao in GUIOES:
            em = [p for p in PARTES if guiao in partes[p]]
            self.assertEqual(len(em), len(PARTES) if guiao in EM_TODAS else 1, f"{guiao} corre nas partes {em}")
        escolhidos = [*COM_AS_JORNADAS, *NA_TERCEIRA, *NA_QUARTA, *EM_TODAS]
        self.assertEqual({*escolhidos} - set(GUIOES), set(), "um nome que ja nao existe")
        self.assertEqual(len(escolhidos), len({*escolhidos}), "um guiao em duas listas")
        self.assertEqual(GUIOES[-1], "segunda_pessoa", "depois dela nenhum pedido da loja expira durante 24 h")

    def test_00_um_pedido_desconhecido_ao_kubectl_falha(self) -> None:
        feito = subprocess.run(
            [sys.executable, str(FALSO), "-n", "kamba-staging", "scale", "deployment/agr"],
            capture_output=True, text=True, env={**os.environ, "KAMBA_PILHA_DA_LOJA": _PILHA.estado()},
        )
        self.assertEqual(feito.returncode, 64)
        self.assertIn("scale", feito.stderr)

    def correr(self, nome: str) -> None:
        self.correr_o_texto(nome, guiao_de(nome))
        self.assertEqual(por_confirmar(), [], f"{nome} deixa pagamentos por confirmar ao dono verdadeiro")
        self.assertEqual(pagas_por_entregar(), [], f"{nome} deixa encomendas pagas e por entregar")

    def correr_o_texto(self, nome: str, texto: str, gasto: int | None = None) -> str:
        prazo = min(TEMPO_DE_UM_GUIAO, _FIM - time.monotonic())
        if prazo <= 0:
            self.fail(f"{nome} nao correu: o que veio antes gastou os {ORCAMENTO_S} s da parte")
        _PILHA.repor_o_stock()
        antes = confirmado()
        with subprocess.Popen(
            [sys.executable, "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            # O `HOME` e da pilha: o registo do dono desviado (KAM-493) de uma corrida morta nao entra na seguinte.
            env={**os.environ, "KAMBA_PILHA_DA_LOJA": _PILHA.estado(), "HOME": _CASA.name},
        ) as processo:
            try:
                saida, erros = processo.communicate(texto, timeout=prazo)
                fim = f"saiu com {processo.returncode}"
            except subprocess.TimeoutExpired:
                # Interrompido, o guiao ainda repoe a loja: morto, deixava a definicao dele aos que vem a seguir.
                processo.send_signal(signal.SIGINT)
                try:
                    saida, erros = processo.communicate(timeout=60)
                except subprocess.TimeoutExpired:
                    processo.kill()
                    saida, erros = processo.communicate()
                fim = f"nao acabou em {prazo:.0f} s"
        if processo.returncode != 0:
            self.fail(f"{nome} {fim}\n{saida[-3000:]}\n{erros[-2000:]}"
                      f"{_PILHA.diagnostico() if os.environ.get('DIAG') else ''}")
        esperado = limite.GASTO_MINOR.get(nome.replace("_", "-"), 0) if gasto is None else gasto
        self.assertEqual(confirmado() - antes, esperado,
                         f"{nome} confirma outro valor: acerte o `GASTO_MINOR` do `limite.py`")
        return saida


def _ensaio(nome: str):
    def correr(self) -> None:
        self.correr(nome)

    correr.__doc__ = f"`k3s_staging {nome.replace('_', '-')}` contra a pilha."
    return correr


def _sem_nada_por_sair(self, contactos: list[str]) -> None:
    """As instrucoes para pagar esperam pela resposta anterior ate dois minutos (KAM-492), e a medicao acaba antes. Uma que
    saia depois de se marcar o contacto como recusado e aceite pelo WhatsApp falso, e ele volta a ser um telefone.

    Procuram-se tambem pela encomenda: o evento das instrucoes nao diz de quem e, e o `SQL_POR_TRATAR` nao o via."""
    fim, limpo = time.monotonic() + ESPERA_DO_QUE_SAI, None
    while limpo is None or time.monotonic() - limpo < SOSSEGO_AQUI:
        faltam = _PILHA.ler(SQL_POR_SAIR, contactos, contactos, contactos)
        limpo = None if faltam else limpo or time.monotonic()
        if faltam and time.monotonic() >= fim:
            self.fail(f"ao fim de {ESPERA_DO_QUE_SAI} s ha avisos por tratar: {faltam[:5]}")
        time.sleep(0.5)


def _as_antigas_fecham_se(self) -> None:
    """Uma medicao de antes do KAM-528 deixa uma encomenda paga. So se entrega quando a Graph recusou o contacto dela."""
    self.correr_o_texto("pagamento", trocar(guiao_de("pagamento"), r"^AO_FIM.append\(entregar_o_pago\)$", ""))
    antigas = pagas_por_entregar()
    self.assertTrue(antigas, "a `pagamento` ja nao deixa nada pago: este ensaio nao prova nada")
    fechar = guiao_de("encomendas_de_ensaio")
    espaco = {"TENANT": jornada.TENANT, "ESPEC": {"aceites": jornada.ACEITES}, "sql": _PILHA.ler}
    exec(encomendas_de_ensaio.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
    ficticias = lambda: {f for _, f in espaco["antigas"]()}  # noqa: E731
    contactos = [c for (c,) in _PILHA.ler("SELECT DISTINCT contact_id::text FROM platform.orders_mirror WHERE id::text = ANY(%s)", antigas)]
    mensagens = "UPDATE platform.outbound_messages SET state = %s, error_code = %s WHERE contact_id::text = ANY(%s) RETURNING id"
    # O WhatsApp falso aceita tudo, como o de um telefone verdadeiro.
    self.assertEqual(ficticias(), {False})
    _sem_nada_por_sair(self, contactos)
    uma = _PILHA.ler(mensagens, "failed", 100, contactos)[0][0]
    self.assertEqual(ficticias(), {True})
    for estado, codigo in (("delivered", None), ("failed", 131030)):
        _PILHA.ler("UPDATE platform.outbound_messages SET state = %s, error_code = %s WHERE id = %s RETURNING id", estado, codigo, uma)
        self.assertEqual(ficticias(), {False}, f"uma {estado} {codigo} e de um telefone")
    ((outro,),) = _PILHA.ler("SELECT owner_contact_id::text FROM platform.tenants WHERE id = %s", jornada.TENANT)
    _PILHA.ler(mensagens, "failed", 100, contactos)
    fundir = ("UPDATE platform.contacts SET merged_into = %s, merged_at = %s, phone_hmac = NULL, hmac_kid = NULL "
              "WHERE contact_id::text = ANY(%s) RETURNING 1")
    _PILHA.ler(fundir, outro, "now", contactos)
    self.assertEqual(ficticias(), {False}, "quem recebe os avisos e a ficha que ficou")
    self.assertIn(f'"ficam_de_fora": {len(antigas)}', self.correr_o_texto("encomendas_de_ensaio", fechar))
    self.assertEqual(pagas_por_entregar(), antigas)
    _PILHA.ler(fundir, None, None, contactos)
    self.assertIn(f'"entregues": {len(antigas)}', self.correr_o_texto("encomendas_de_ensaio", fechar))
    self.assertEqual(pagas_por_entregar(), [])

    # E um pagamento por confirmar, como os que ficaram de antes de cada medicao recusar os dela.
    self.correr_o_texto("consulta", trocar(guiao_de("consulta"), r"^    recusar_o_que_espera\(desde\)$", ""))
    ((deixado,),) = por_confirmar()
    self.assertIn('"recusadas": 0', self.correr_o_texto("encomendas_de_ensaio", fechar))
    self.assertEqual(por_confirmar(), [[deixado]], "o de um telefone nao se recusa")
    ((contacto,),) = _PILHA.ler("SELECT contact_id::text FROM platform.orders_mirror WHERE id::text = %s", deixado)
    _sem_nada_por_sair(self, [contacto])
    _PILHA.ler(mensagens, "failed", 100, [contacto])
    self.assertIn('"recusadas": 1', self.correr_o_texto("encomendas_de_ensaio", fechar))
    self.assertEqual(por_confirmar(), [])


def _o_ensaio_a_dois(self) -> None:
    """O `preparar` deixa dois retidos ao fim da corrida, e o `conferir` so passa com o que duas pessoas fizeram na consola."""
    self.correr_o_texto("retidos", guiao_de("retidos", "preparar"), gasto=1_200_000)
    libertar, recusar = [i for (i,) in _PILHA.ler("SELECT confirmacao_id::text FROM platform.pagamentos_retidos() "
                                                  "WHERE tenant_id = %s ORDER BY retido_at", jornada.TENANT)]
    contexto = "WITH c AS MATERIALIZED (SELECT set_config('app.tenant_id', %s, true)) SELECT "
    def na_consola(chamada: str, *valores_: str) -> str:
        return _PILHA.ler(contexto + chamada + " FROM c", jornada.TENANT, *valores_)[0][0]
    decidir = "platform.retido_decidir(%s, %s, 'ensaio na consola', %s)"
    self.assertEqual([na_consola(decidir, libertar, "liberta", q) for q in ("ana", "ana", "rui")],
                     ["falta_outra_pessoa", "falta_outra_pessoa", "pago"])
    self.assertEqual(na_consola(decidir, recusar, "recusa", "rui"), "recusado")
    na_consola("platform.confirmacoes_suspender(NULL, 'ensaio na consola', %s)", "ana")
    ((parada,),) = _PILHA.ler("SELECT id::text FROM platform.payment_confirmation_suspensions WHERE tenant_id = %s "
                              "AND levantado_at IS NULL", jornada.TENANT)
    levantar = "platform.confirmacoes_levantar(%s, 'ensaio na consola', 'presencial', %s)"
    self.assertEqual([na_consola(levantar, parada, q) for q in ("ana", "rui")], ["falta_outra_pessoa", "levantada"])
    self.correr_o_texto("retidos", guiao_de("retidos", "conferir"), gasto=0)
    self.assertEqual(por_confirmar(), [])
    self.assertEqual(pagas_por_entregar(), [])
    self.assertEqual(_PILHA.ler("SELECT 1 FROM platform.payment_confirmers WHERE tenant_id = %s AND ativo AND papel <> 'dono'",
                                jornada.TENANT), [])


for _i, _nome in enumerate(GUIOES, 1):
    if corre_aqui(_nome, parte()):
        setattr(Medicoes, f"test_{_i:02d}_{_nome}", _ensaio(_nome))
if corre_aqui("encomendas_de_ensaio", parte()):
    setattr(Medicoes, "test_98_as_antigas_fecham_se", _as_antigas_fecham_se)
if corre_aqui("retidos", parte()):
    # Depois da `segunda_pessoa`, pela mesma razao: levanta uma suspensao.
    setattr(Medicoes, "test_98_o_ensaio_a_dois", _o_ensaio_a_dois)


def _o_modelo_foi_consultado(self) -> None:
    """Sem isto, um AGR que deixasse de chegar ao modelo punha os guioes verdes pelas regras."""
    self.assertGreater(_PILHA.modelo.perguntas, 0)


setattr(Medicoes, "test_99_o_modelo_falso_foi_consultado", _o_modelo_foi_consultado)
