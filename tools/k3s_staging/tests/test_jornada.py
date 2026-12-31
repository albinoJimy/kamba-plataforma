"""A jornada do cliente em `staging` (KAM-351, G2): o guiao do no contra um `kubectl` falso."""

from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import hmac
import io
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from k3s_staging import aplicar, jornada, lote

RAIZ = Path(__file__).resolve().parents[3]
SEGREDO = "segredo-da-app-de-ensaio"

#: Um `kubectl` falso com uma pilha minima: cada mensagem tem a sua saida. Os segredos so existem dentro dos
#: Pods, atras do lancador (sem ele o GWY diz `SEM` e a entrada nao tem chave); ler o Secret ou escrever
#: fica anotado, e o guiao nunca o pode fazer (a trava do `aplicar`, e a conta `puxador` nao o deixa).
#: `KAMBA_AVARIA` escolhe o defeito: `sem_saida` (a I1 falha), `token` (a Graph recusa por outra razao),
#: `intruso` (outra pessoa escreve a loja na mesma hora), `repeticao` (o PARAR so tem a repeticao de um
#: aviso anterior), `aceita` (a Graph aceita: a reactivacao mede-se), `sem_rasto` (o consumidor nao conta
#: a desistencia, o defeito do KAM-353), `tardia` (uma recusa cai entre a leitura dos contadores e a da base,
#: KAM-457), `uma_sem_rasto` (a primeira recusa nunca conta, e outra cai a meio), `reinicio` (o contador do consumidor volta a zero a meio), `sem_prazo`
#: (a volta do lote nao reactiva a pausa vencida: a flag do D1 desligada), `textos_velhos` (o HND manda os
#: textos de antes: a flag do D2/D3 desligada), `volta_com_falhas` (a volta do lote regista falhas nas passagens).
#: O HMAC do BSUID escreve-se aqui a partir do `identity/cripto.ts`, e nao do guiao: e o oraculo.
KUBECTL = textwrap.dedent('''
    import base64, hashlib, hmac, json, os, re, sys, uuid
    estado_f = os.environ["KAMBA_ESTADO"]
    d = json.load(open(estado_f))
    args = sys.argv[1:]
    avaria = os.environ.get("KAMBA_AVARIA", "")
    def guardar():
        json.dump(d, open(estado_f, "w"))
    def agora():
        d["relogio"] += 1
        return "2026-12-15 08:00:%06.3f+00" % d["relogio"]
    CHAVE = b"\\x07" * 32
    def endpoint(bsuid):
        texto = "kamba.identity.v1\\0bsuid\\0" + "00000000-0000-4000-8000-000000276001" + "\\0" + bsuid
        return hmac.new(CHAVE, texto.encode(), hashlib.sha256).hexdigest()
    def novo(bsuid):
        c = str(uuid.uuid4())
        d["contactos"].append([c, agora()]); d["modo"][c] = "consentimento"; d["endpoints"][endpoint(bsuid)] = c
        return c
    def saida(contacto, codigo="100", chave=None):
        if avaria == "sem_saida":
            return
        estado = "sent" if avaria == "aceita" else "failed"
        codigo = "" if avaria == "aceita" else "10" if avaria == "token" else codigo
        d["saida"].append([str(uuid.uuid4()), contacto, estado, codigo, agora(), chave or "resp:" + uuid.uuid4().hex])
        # `uma_sem_rasto`: so a primeira nunca conta.
        perdida = avaria == "uma_sem_rasto" and len(d["saida"]) == 1
        if estado == "failed" and not avaria.startswith("sem_rasto") and not perdida:
            # Cada desistencia conta no Pod que enviou, a roda pelos seis: o consumidor, a entrada e
            # o HND, duas replicas cada. Uma G2 que lesse so um Pod via um sexto do que se contou.
            pods = ["pod/%s-%s" % (n, r) for n in ("worker-canal-consumidor", "worker-canal-entrada",
                                                   "worker-canal-hnd") for r in "ab"]
            por_pod = d.setdefault("send_failed_por_pod", {})
            pod = pods[d.get("send_failed", 0) % len(pods)]
            por_pod[pod] = por_pod.get(pod, 0) + 1
            d["send_failed"] = d.get("send_failed", 0) + 1
    d["kubectl"].append(args[:2])
    lancador = "/run/kamba/lancador.sh" in args
    if args[:1] == ["apply"] or "apply" in args:
        sys.stdin.read(); d["escritas"] += 1
    elif "kamba-ambiente" in args:
        print(os.environ.get("KAMBA_CLUSTER", "staging"), end="")
    elif "secret" in args or "secrets" in args:
        d["leu_o_secret"] = True
        print("Error from server (Forbidden): secrets is forbidden", file=sys.stderr); sys.exit(1)
    elif args[2:4] == ["get", "pods"]:
        # Duas replicas por servico, como a entrada e o HND em `staging`.
        nome = [a for a in args if a.startswith("app.kubernetes.io/name=")][0].split("=", 1)[1]
        print("pod/%s-a" % nome); print("pod/%s-b" % nome)
    elif "logs" in args:
        if avaria == "sem_rasto_nem_registo":
            sys.exit(1)
        print("linha solta que nao e JSON")
        print(json.dumps({"ts": "2026-12-24T14:10:00.000Z", "outcome": "envio_recusado", "error_code": "100",
                          "tenant_id": "SEGREDO-DO-REGISTO"}))
        print(json.dumps({"ts": "2026-12-24T14:10:01.000Z", "outcome": "enviada", "msg_id": "SEGREDO-DO-REGISTO"}))
    elif any("/metrics" in a for a in args):
        # O `/metrics` de cada Pod que envia: cada um com o que contou. No `reinicio`, o 1.o Pod do
        # consumidor volta a zero entre o `antes` e o `depois`.
        pod = [a for a in args if a.startswith("pod/")][0]
        valor = d.get("send_failed_por_pod", {}).get(pod, 0)
        if avaria == "reinicio" and pod == "pod/worker-canal-consumidor-a":
            lidas = d.get("metricas_lidas", 0); d["metricas_lidas"] = lidas + 1
            valor = 0 if lidas else valor + 5
        print('outbound_window_closed_total{motivo="SEND_FAILED"} %d' % valor)
        print('outbound_refused_total{destino="ensaio"} %d' % valor)
        print('reply_suppressed_total{motivo="sem_turno"} 0', end="")
        d.setdefault("metricas_de", []).append([a for a in args if a.startswith("pod/")][0])
        guardar()
    elif "deployment/onboarding-lote" in args:
        # A volta do lote: a passagem envelhecida pausa a conversa e o HND manda as alternativas; a conversa
        # pausada do cliente calado, sem passagem `waiting`, volta a `bot` (com a flag do prazo ligada).
        estados = d.setdefault("estado_passagem", {})
        d["voltas"] = d.get("voltas", 0) + 1
        for h, c, _ in d["passagens"]:
            if h in d.get("envelhecidas", []) and estados.get(h, "waiting") == "waiting":
                d["modo"][c] = "pausada"; estados[h] = "timeout"; saida(c, chave="hnd:%s:timeout" % h)
        for c in d.get("caladas", []):
            espera = any(estados.get(h, "waiting") == "waiting" for h, c2, _ in d["passagens"] if c2 == c)
            if d["modo"][c] == "pausada" and not espera and avaria != "sem_prazo":
                d["modo"][c] = "bot"
        print('{"outcome":"modos_inactividade_concluida"}')
        print('{"outcome":"%s"}' % ("passagens_volta_com_falhas" if avaria == "volta_com_falhas" else "passagens_volta_concluida"))
        print("feita"); guardar()
    elif any("textosDaPausa" in a for a in args):
        d.setdefault("textos_de", []).append([a for a in args if a.startswith("pod/")][0])
        print(json.dumps({"abuso": avaria != "textos_velhos", "alternativas": avaria != "textos_velhos"}), end="")
        guardar()
    elif "deployment/worker-canal-entrada" in args:
        e = json.loads(sys.stdin.read())
        print(json.dumps([endpoint(e["bsuid"])] if lancador else []))
    elif "deployment/gwy" in args:
        corpo = sys.stdin.read()
        if not lancador:
            print("SEM"); sys.exit(0)
        d["webhooks"].append(corpo)
        m = json.loads(corpo)["entry"][0]["changes"][0]["value"]["messages"][0]
        quem = m["from_user_id"]
        if avaria == "intruso" and not d["intruso"]:
            # Outra pessoa escreve a loja pela primeira vez, antes da nossa mensagem: o contacto e mais novo.
            d["intruso"] = novo("AO.1234567890")
        c = d["por_bsuid"].get(quem)
        if c is None:
            c = d["por_bsuid"][quem] = novo(quem)
        botao = m.get("interactive", {}).get("button_reply", {}).get("id")
        texto = m.get("text", {}).get("body", "")
        if botao == "continuar" and d["modo"][c] == "consentimento":
            d["consentiu"].append(c); d["modo"][c] = "bot"; d["respostas"].append([str(uuid.uuid4()), c])
        elif botao == "continuar" and d["modo"][c] == "pausada" and avaria == "aceita":
            d["modo"][c] = "bot"
        elif texto == "PARAR":
            d["modo"][c] = "pausada"
            if avaria == "repeticao":
                # A confirmacao nao sai; sai a repeticao r1 de um aviso anterior, que nao e deste passo.
                saida(c, chave="gate:aviso:" + c + ":r1")
                print("200"); guardar(); sys.exit(0)
        elif "pessoa" in texto:
            d["modo"][c] = "humano"; d["passagens"].append(["h" + uuid.uuid4().hex, c, agora()])
        saida(c)
        print("200"); guardar()
    elif "deployment/chatwoot" in args:
        ids = json.loads(sys.stdin.read())
        d["chatwoot_apagados"] += ids
        print(json.dumps({"conversas": len(ids), "mensagens_do_cliente": len(ids), "contactos": len(ids)}))
        guardar()
    elif "deployment/postgres" in args:
        q = sys.stdin.read()
        d["consultas"].append(q)
        nome = re.search(r"/\\*q:([a-z-]+)\\*/", q).group(1)
        ids = re.findall(r"'([0-9a-f-]{36})'", q)
        if nome == "canal":
            print("waba-1|tel-1")
        elif nome == "relogio":
            print(agora())
        elif nome == "contactos":
            for h in re.findall(r"decode\\('([0-9a-f]{64})', 'hex'\\)", q):
                if h in d["endpoints"]:
                    print(d["endpoints"][h])
        elif nome == "saida":
            desde = re.search(r"created_at > '([^']+)'", q).group(1)
            fora = re.search(r"idempotency_key !~ '([^']+)'", q)
            for i, c, s, cod, t, chave in d["saida"]:
                if c == ids[0] and t > desde and not (fora and re.search(fora.group(1), chave)):
                    print("|".join([i, s, cod]))
        elif nome == "modo":
            print(d["modo"].get(ids[0], ""))
        elif nome == "consentiu":
            print(int(ids[0] in d["consentiu"]))
        elif nome == "respostas":
            for r, c in d["respostas"]:
                if c == ids[0]:
                    print(r + "|conv-" + c[:8])
        elif nome in ("passagens", "todas-passagens"):
            for h, c, _ in d["passagens"]:
                if c in ids:
                    print(h + "|waiting|7" if nome == "passagens" else h)
        elif nome == "envelhecer-passagem":
            d.setdefault("envelhecidas", []).append(re.search(r"handoff_id = '([^']+)'", q).group(1))
        elif nome == "envelhecer-conversa":
            d.setdefault("caladas", []).append(ids[0])
        elif nome == "estado-passagem":
            print(d.get("estado_passagem", {}).get(re.search(r"handoff_id = '([^']+)'", q).group(1), "waiting"))
        elif nome == "alternativas":
            chave = re.search(r"idempotency_key = '([^']+)'", q).group(1)
            for i, c, s, cod, _, k in d["saida"]:
                if c == ids[0] and k == chave:
                    print("|".join([i, s, cod]))
        elif nome == "por-tratar":
            d["por_tratar"] = d.get("por_tratar", 0) + 1
            if avaria == "aviso_preso" or (avaria == "aviso_atrasado" and d["por_tratar"] in (1, 3)):
                print("painel|agent.replied|e1")
        elif nome == "limpar":
            if avaria == "limpeza_presa" and not d.get("ja_prendeu"):
                d["ja_prendeu"] = True; guardar()
                print("ERROR:  canceling statement due to lock timeout", file=sys.stderr); sys.exit(3)
            d["limpos"] += sorted(set(ids)); d["contactos"] = [x for x in d["contactos"] if x[0] not in ids]
            d["entradas_apagadas"] += re.findall(r"'(wamid\\.[^']+)'", q)
        elif nome == "falhadas":
            recusas = re.findall(r"'([0-9]+)'", q.split("IN (")[-1])
            # A recusa tardia cai sempre entre as duas leituras, seja qual for a ordem do guiao: os
            # contadores ja lidos (seis Pods antes, seis depois) e a base por ler, ou o contrario.
            cai = avaria in ("tardia", "uma_sem_rasto") and not d.get("caiu")
            d["caiu"] = True
            if cai and len(d["metricas_de"]) >= 12:
                saida(ids[0])
            print(sum(1 for _, c, s, cod, *_ in d["saida"] if c in ids and s == "failed" and cod in recusas))
            if cai and len(d["metricas_de"]) < 12:
                saida(ids[0])
        elif nome == "recusas":
            for i, c, st, cod, t, _ in d["saida"]:
                if c in ids and st == "failed":
                    print("|".join([i, t, cod]))
        elif nome == "restante":
            print(sum(1 for c, _ in d["contactos"] if c in ids))
        guardar()
''').replace("@SEGREDO@", SEGREDO)


class TestFuncoes(unittest.TestCase):
    """As funcoes puras do guiao, corridas sozinhas."""

    def setUp(self) -> None:
        self.f: dict = {"json": json, "hmac": hmac, "hashlib": hashlib, "re": re, "base64": base64}
        exec(jornada.FUNCOES, self.f)  # noqa: S102 - o texto e deste modulo

    def test_o_destino_e_sintetico_por_construcao(self) -> None:
        aleatorio = random.Random(7)
        for _ in range(200):
            numero = self.f["numero_sintetico"](aleatorio)
            self.assertRegex(numero, r"^999[0-9]{9}$")
            # A Meta da BSUIDs `<pais>.<algarismos>`: `ZZ` e letras nunca sao de ninguem.
            self.assertRegex(self.f["bsuid_sintetico"](aleatorio), r"^ZZ\.KAMBA-JORNADA-[0-9a-f]{16}$")

    def test_o_desfecho_so_aceita_a_recusa_do_destino(self) -> None:
        desfecho = self.f["desfecho"]
        aceites, recusas = jornada.ACEITES, jornada.RECUSAS_DO_DESTINO
        self.assertEqual(desfecho("delivered", "", aceites, recusas), "aceite")
        self.assertEqual(desfecho("failed", "100", aceites, recusas), "recusado_pelo_destino")
        # O token, a permissao, um erro sem codigo: e falha, nao destino.
        for codigo in ("10", "190", "131000", ""):
            self.assertEqual(desfecho("failed", codigo, aceites, recusas), "falhou", codigo)
        self.assertEqual(desfecho("suppressed_by_human", "", aceites, recusas), "suprimido")
        self.assertEqual(desfecho("queued", "", aceites, recusas), "pendente")

    def test_o_corpo_leva_o_bsuid_como_a_meta(self) -> None:
        corpo = self.f["corpo_do_webhook"]("999000000001", "ZZ.x", "wamid.a", 1, {"type": "text"}, "w", "t")
        mensagem = json.loads(corpo)["entry"][0]["changes"][0]["value"]["messages"][0]
        self.assertEqual(mensagem["from_user_id"], "ZZ.x")

    def test_sem_bsuid_o_corpo_nao_traz_o_campo(self) -> None:
        corpo = self.f["corpo_do_webhook"]("999000000001", None, "wamid.a", 1, {"type": "text"}, "w", "t")
        valor = json.loads(corpo)["entry"][0]["changes"][0]["value"]
        self.assertNotIn("from_user_id", valor["messages"][0])
        self.assertNotIn("user_id", valor["contacts"][0])

    def test_o_hmac_do_bsuid_e_o_da_identidade(self) -> None:
        # Calcula-se no Pod da entrada (a chave nao sai de la), na forma do `hmacDePesquisa`: o dominio, o
        # tipo, o tenant e o valor separados por NUL. A corrida em `staging` prova o valor; isto prova a forma.
        cripto = (RAIZ / "packages" / "core-ts" / "src" / "identity" / "cripto.ts").read_text(encoding="utf-8")
        self.assertIn('const DOMINIO_DE_PESQUISA = "kamba.identity.v1";', cripto)
        self.assertIn("${DOMINIO_DE_PESQUISA}\\0${tipo}\\0${tenant}\\0", cripto)
        self.assertIn("'kamba.identity.v1\\0bsuid\\0' + e.tenant + '\\0' + e.bsuid", jornada.NODE_HMAC)
        self.assertIn(f"['{jornada.PEPPER}', '{jornada.PEPPER}_ANTERIOR']", jornada.NODE_HMAC)

    def test_a_repeticao_de_um_aviso_reconhece_se_pela_chave(self) -> None:
        # `chaveDaRepeticao` (`consentimento/contrato.ts`): `<raiz>:r<k>`, com o `:pausa` no fim.
        for chave in ("g:a:r1", "g:a:r3:pausa"):
            self.assertRegex(chave, self.f["REPETICAO"])
        for chave in ("g:a", "g:a:pausa", "resp:r1x"):
            self.assertNotRegex(chave, self.f["REPETICAO"])

    def test_o_contador_le_a_serie_da_exposicao(self) -> None:
        texto = ('# TYPE outbound_window_closed_total counter\n'
                 'outbound_window_closed_total{motivo="SEND_FAILED"} 3\n'
                 'outbound_window_closed_total{motivo="WINDOW_CLOSED"} 1\n')
        contador = self.f["contador"]
        self.assertEqual(contador(texto, "outbound_window_closed_total", "SEND_FAILED"), 3.0)
        self.assertEqual(contador(texto, "outbound_window_closed_total", "WINDOW_CLOSED"), 1.0)
        # A serie que ainda nao nasceu vale 0; e um prefixo do nome nao e o nome.
        self.assertEqual(contador(texto, "outbound_window_closed_total", "SEND"), 0.0)
        self.assertEqual(contador(texto, "outbound_window_closed", "SEND_FAILED"), 0.0)

    def test_o_contador_soma_os_pods_e_a_subida_e_pod_a_pod(self) -> None:
        # A G2 de `staging` de 2026-12-15 leu so a primeira linha: `contadas` 2 contra 9 `falhadas`.
        serie = 'outbound_window_closed_total{motivo="SEND_FAILED"} %d'
        self.assertEqual(self.f["contador"]("\n".join(serie % n for n in (2, 4, 3)),
                                            "outbound_window_closed_total", "SEND_FAILED"), 9.0)
        subida = self.f["subida"]
        antes = {"pod/a": serie % 1, "pod/b": serie % 5}
        self.assertEqual(subida(antes, {"pod/a": serie % 3, "pod/b": serie % 9},
                                "outbound_window_closed_total", "SEND_FAILED"), 6.0)
        # Um Pod novo contou tudo depois do `antes`.
        self.assertEqual(subida(antes, {"pod/a": serie % 1, "pod/b": serie % 5, "pod/c": serie % 2},
                                "outbound_window_closed_total", "SEND_FAILED"), 2.0)
        # Um Pod que reiniciou (desceu) ou desapareceu torna a medicao inconclusiva, mesmo com a soma a subir.
        self.assertIsNone(subida(antes, {"pod/a": serie % 9, "pod/b": serie % 0},
                                 "outbound_window_closed_total", "SEND_FAILED"))
        self.assertIsNone(subida(antes, {"pod/a": serie % 9}, "outbound_window_closed_total", "SEND_FAILED"))
        self.assertEqual(self.f["contador"](None, "outbound_window_closed_total", "SEND_FAILED"), 0.0)

    def test_o_uuid_valido_nao_deixa_passar_sql(self) -> None:
        self.assertTrue(self.f["uuid_valido"]("00000000-0000-4000-8000-000000276001"))
        self.assertFalse(self.f["uuid_valido"]("x' OR '1'='1"))


class TestGuiao(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        (self.pasta / "kubectl.py").write_text(KUBECTL, encoding="utf-8")
        self.estado = self.pasta / "estado.json"

    def correr(self, acerto: int = 2, **ambiente: str) -> subprocess.CompletedProcess[str]:
        self.estado.write_text(json.dumps({
            "relogio": 0, "webhooks": [], "contactos": [], "por_bsuid": {}, "modo": {}, "consentiu": [],
            "respostas": [], "passagens": [], "saida": [], "consultas": [], "limpos": [], "chatwoot_apagados": [],
            "endpoints": {}, "intruso": None, "entradas_apagadas": [], "kubectl": [], "escritas": 0,
            "leu_o_secret": False,
        }))
        configuracao = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
        texto = jornada.guiao("staging", [sys.executable, str(self.pasta / "kubectl.py")], configuracao)
        # O prazo da I1 encurta-se no ensaio: a avaria espera-o inteiro.
        texto = texto.replace("PRAZO = ESPEC[\"prazo\"]", "PRAZO = 2").replace("ACERTO = 30", f"ACERTO = {acerto}").replace("time.sleep(5)", "pass")
        texto = texto.replace("ESPERA_DOS_AVISOS = 180", "ESPERA_DOS_AVISOS = 1").replace("SOSSEGO = 30", "SOSSEGO = 0.5")
        return subprocess.run(
            [sys.executable, "-"], input=texto, capture_output=True, text=True, timeout=300,
            env={**os.environ, "KAMBA_ESTADO": str(self.estado), **ambiente},
        )

    def lido(self) -> dict:
        return json.loads(self.estado.read_text())

    def traco(self, feito: subprocess.CompletedProcess[str]) -> list[dict]:
        return [json.loads(linha) for linha in feito.stdout.splitlines() if linha.startswith("{")]

    def test_uma_reposicao_que_falha_chega_ao_lote(self) -> None:
        """KAM-470: o elo entre o `a_repor()` de uma medicao e o que faz parar o lote, no guiao inteiro."""
        original = jornada.guiao

        def guiao(*args):
            texto = original(*args)
            inicio = texto.index("    antes = metricas()\n    for jornada in")
            fim = texto.index("except Falhou as erro:", inicio)
            return texto[:inicio] + "    with a_repor():\n        raise Falhou('nao voltou')\n" + texto[fim:]

        with mock.patch.object(jornada, "guiao", guiao):
            feito = self.correr()
        self.assertEqual(feito.returncode, 1, feito.stderr)
        self.assertIs(self.traco(feito)[-1]["reposto"], False)
        self.assertIs(lote.limpou(feito.stdout), False)

    def test_um_contacto_que_nao_se_leu_nao_conta_como_limpo(self) -> None:
        original = jornada.guiao

        def guiao(*args):
            texto = original(*args)
            inicio = texto.index("    antes = metricas()\n    for jornada in")
            fim = texto.index("except Falhou as erro:", inicio)
            troca = "    c = Cliente(); c.wamids.append('w'); c._novo = lambda: None\n    esperar = lambda f, s: f()\n"
            return texto[:inicio] + troca + texto[fim:]

        with mock.patch.object(jornada, "guiao", guiao):
            feito = self.correr()
        self.assertEqual(feito.returncode, 1, feito.stderr)
        self.assertIn("1 cliente(s)", self.traco(feito)[-1]["limpeza"]["erro"])
        self.assertIs(lote.limpou(feito.stdout), False)

    def test_passa_e_limpa_os_tres_contactos(self) -> None:
        feito = self.correr()
        self.assertEqual(feito.returncode, 0, feito.stderr)
        fim = self.traco(feito)[-1]
        self.assertEqual((fim["passo"], fim["resultado"]), ("fim", "passou"))
        self.assertEqual(fim["limpeza"]["contactos"], 3)
        self.assertEqual(fim["limpeza"]["contactos_restantes"], 0)
        self.assertIs(fim["reposto"], True)
        self.assertIs(lote.limpou(feito.stdout), True, "o lote le o `fim` do guiao verdadeiro")
        d = self.lido()
        self.assertEqual(len(d["limpos"]), 3)
        # As duas passagens (a do humano e a do prazo) saem do Chatwoot.
        self.assertEqual(len(d["chatwoot_apagados"]), 2)
        # A reactivacao, com o destino a recusar, fica por medir e di-lo.
        reactivacao = [p for p in self.traco(feito) if p["passo"] == "reactivacao"][0]
        self.assertIn("por_medir", reactivacao)
        # A entrada de cada mensagem sai tambem, pelo `wamid`.
        wamids = [json.loads(c)["entry"][0]["changes"][0]["value"]["messages"][0]["id"] for c in d["webhooks"]]
        self.assertEqual(sorted(d["entradas_apagadas"]), sorted(wamids))

    def test_a_limpeza_presa_por_uma_resposta_atrasada_repete_e_acaba(self) -> None:
        feito = self.correr(KAMBA_AVARIA="limpeza_presa")
        self.assertEqual(feito.returncode, 0, feito.stderr)
        d = self.lido()
        limpezas = [q for q in d["consultas"] if "/*q:limpar*/" in q]
        self.assertEqual((len(limpezas), len(d["limpos"])), (2, 3))
        # Os prazos sao da base e desta transaccao: o `tempo` do `kubectl` deixava o DELETE vivo la dentro.
        for limpeza in limpezas:
            self.assertRegex(limpeza, r"BEGIN;\nSET LOCAL lock_timeout = '5s';\nSET LOCAL statement_timeout = '15s';\n")

    def test_a_limpeza_espera_pelos_avisos_e_so_depois_apaga(self) -> None:
        # Por tratar, limpo, por tratar outra vez (a resposta que ainda ia nascer), e so entao duas leituras limpas.
        feito = self.correr(KAMBA_AVARIA="aviso_atrasado")
        self.assertEqual(feito.returncode, 0, feito.stderr)
        d = self.lido()
        nomes = [re.search(r"/\*q:([a-z-]+)\*/", q).group(1) for q in d["consultas"]]
        self.assertGreater(nomes.count("por-tratar"), 4)
        # Junto do DELETE: a ultima leitura e a consulta antes dele, e as passagens (o Chatwoot) ja ficaram para tras.
        self.assertEqual(nomes[nomes.index("limpar") - 1], "por-tratar")
        self.assertLess(nomes.index("todas-passagens"), nomes.index("por-tratar"))
        self.assertEqual(len(d["limpos"]), 3)

    def test_um_aviso_que_ninguem_trata_sai_com_erro_e_nao_apaga(self) -> None:
        feito = self.correr(KAMBA_AVARIA="aviso_preso")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("nada se apagou na base: 1 aviso(s) por tratar ao fim de 1 s (painel agent.replied e1)", feito.stderr)
        d = self.lido()
        self.assertEqual(d["limpos"], [])
        # Quem ficou diz-se, para se apagar depois; a fila das pessoas no Chatwoot ja saiu.
        self.assertTrue(all(c in feito.stderr for c, _ in d["contactos"]))
        self.assertEqual(len(d["chatwoot_apagados"]), 2)

    def test_a_limpeza_apaga_pela_ordem_em_que_o_consumidor_tranca(self) -> None:
        # O consumidor tranca a `agent_replies` e so depois escreve na `outbound_messages`, por outra ligacao.
        sql = (RAIZ / "packages" / "core-ts" / "src" / "resposta" / "sql.ts").read_text(encoding="utf-8")
        self.assertIn("FOR UPDATE OF r`;", sql)
        self.assertEqual(jornada.LIMPEZA[0], "agent_replies")
        self.assertIn("outbound_messages", jornada.LIMPEZA)

    def test_cada_desistencia_da_graph_conta(self) -> None:
        # KAM-353 (P6): o destino sintetico e recusado; cada linha `failed` sobe o contador do Pod que a
        # enviou, e o falso espalha-as pelos seis: so a soma de todos da as `falhadas`.
        feito = self.correr()
        self.assertEqual(feito.returncode, 0, feito.stderr)
        passo = [p for p in self.traco(feito) if p["passo"] == "desistencia com rasto"][0]
        self.assertTrue(passo["ok"])
        self.assertGreater(passo["falhadas"], 0)
        self.assertEqual(passo["contadas"], passo["falhadas"])
        # KAM-622: ve-se de que lado contaram, e o do cliente, que acende o alerta, fica a zero.
        self.assertEqual((passo["como_ensaio"], passo["como_cliente"]), (passo["falhadas"], 0))
        # Todos os Pods dos tres processos que enviam, antes e depois.
        self.assertEqual(sorted(set(self.lido()["metricas_de"])),
                         sorted("pod/%s-%s" % (n, p) for n in ("worker-canal-consumidor", "worker-canal-entrada",
                                                               "worker-canal-hnd") for p in "ab"))

    def test_o_servico_reconhece_o_destino_que_o_guiao_inventa_e_so_esse(self) -> None:
        # KAM-622: a forma esta escrita dos dois lados. Se o guiao mudar a dele, o alerta volta a acender em
        # cada verificacao; se a do servico alargar, pode calar um cliente.
        ts = (RAIZ / "packages/core-ts/src/outbound/ensaio.ts").read_text(encoding="utf-8")
        forma = re.search(r"BSUID_DE_ENSAIO = /(.+)/;", ts).group(1)
        self.assertEqual(forma, r"^ZZ\.KAMBA-JORNADA-[0-9a-f]{16}$")
        espaco = {"json": json, "re": re}
        exec(jornada.FUNCOES, espaco)  # noqa: S102 - o proprio guiao, como nos outros ensaios
        for semente in range(20):
            self.assertRegex(espaco["bsuid_sintetico"](random.Random(semente)), forma)
        self.assertEqual(espaco["contador"]('m{destino="cliente"} 2\nm{motivo="cliente"} 5\n', "m", "cliente", "destino"), 2.0)

    def test_uma_recusa_entre_as_duas_leituras_nao_e_falso_alarme(self) -> None:
        # KAM-457: 5 das 9 instalacoes de 2026-12-23 ficaram vermelhas por uma recusa a menos.
        feito = self.correr(KAMBA_AVARIA="tardia")
        self.assertEqual(feito.returncode, 0, feito.stderr)
        traco = self.traco(feito)
        medidas = [p for p in traco if p["passo"] == "desistencia com rasto"][0]["medidas"]
        self.assertEqual([base - contadas for base, contadas in medidas], [1, 0])
        self.assertIn("os textos aprovados no HND", [p["passo"] for p in traco])

    def test_uma_primeira_leitura_demorada_repete_na_mesma(self) -> None:
        # A G2 de 2026-12-24, 14:06 UTC: a primeira leitura gastou o prazo todo, e nao houve segunda.
        for avaria, codigo in (("tardia", 0), ("sem_rasto", 1)):
            with self.subTest(avaria=avaria):
                feito = self.correr(acerto=0, KAMBA_AVARIA=avaria)
                self.assertEqual(feito.returncode, codigo, feito.stderr)
                passo = [p for p in self.traco(feito) if p["passo"] == "desistencia com rasto"][0]
                self.assertEqual(len(passo["medidas"]), 2)

    def test_a_falha_escreve_a_prova_antes_de_limpar(self) -> None:
        # 2026-12-24: a limpeza apagou duas vezes o que dizia se a recusa se perdeu ou contou tarde.
        feito = self.correr(acerto=0, KAMBA_AVARIA="sem_rasto")
        self.assertEqual(feito.returncode, 1)
        traco = self.traco(feito)
        passos = [p["passo"] for p in traco]
        self.assertLess(passos.index("prova da desistencia"), passos.index("fim"))
        passo, prova = (next(p for p in traco if p["passo"] == nome)
                        for nome in ("desistencia com rasto", "prova da desistencia"))
        # As leituras do veredicto e mais uma, que e so prova.
        self.assertEqual(len(prova["leituras"]), len(passo["medidas"]) + 1)
        for leitura in prova["leituras"]:
            self.assertEqual((leitura["recusas_na_base"], leitura["contadas"]), (passo["falhadas"], 0))
            self.assertRegex(leitura["base_lida_em"], r"^20\d\d-.*Z$")
            self.assertEqual(len(leitura["pods"]), 6)
            self.assertTrue(all(p["lido_em"] and p["subiu"] == 0 for p in leitura["pods"].values()))
        self.assertEqual(len(prova["recusas"]), passo["falhadas"])
        for recusa in prova["recusas"]:
            self.assertEqual(sorted(recusa), ["codigo", "criada_em", "outbound_id"])
        self.assertEqual(prova["registo"]["pod/worker-canal-hnd-a"], [["2026-12-24T14:10:00.000Z", "100"]])
        # Do registo so saem a hora e o codigo; e nenhum destino sintetico.
        self.assertNotIn("SEGREDO-DO-REGISTO", feito.stdout + feito.stderr)
        self.assertNotRegex(json.dumps(prova), r"999\d{9}|KAMBA-JORNADA|wamid")

    def test_sem_o_registo_dos_pods_a_falha_e_a_mesma(self) -> None:
        # Sem o registo dos Pods a prova diz `null`, e a jornada continua vermelha pela mesma razao.
        feito = self.correr(acerto=0, KAMBA_AVARIA="sem_rasto_nem_registo")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("P6:", feito.stderr)
        prova = next(p for p in self.traco(feito) if p["passo"] == "prova da desistencia")
        self.assertEqual(set(prova["registo"].values()), {None})
        self.assertEqual(len(self.lido()["limpos"]), 3)

    def test_uma_jornada_verde_nao_escreve_a_prova(self) -> None:
        self.assertNotIn("prova da desistencia", [p["passo"] for p in self.traco(self.correr())])

    def test_uma_recusa_tardia_nao_tapa_uma_que_nunca_contou(self) -> None:
        feito = self.correr(KAMBA_AVARIA="uma_sem_rasto")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("P6:", feito.stderr)

    def test_uma_desistencia_sem_rasto_falha_e_limpa_na_mesma(self) -> None:
        feito = self.correr(KAMBA_AVARIA="sem_rasto")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("P6:", feito.stderr)
        self.assertEqual(len(self.lido()["limpos"]), 3)

    def test_o_prazo_da_pausa_e_as_alternativas_medem_se(self) -> None:
        # KAM-360 (D1 e D3 do KAM-353): duas voltas do lote, as alternativas pela chave delas, e a conversa
        # do cliente calado de volta a `bot`. So as datas do contacto sintetico recuam.
        feito = self.correr()
        self.assertEqual(feito.returncode, 0, feito.stderr)
        passos = {p["passo"]: p for p in self.traco(feito)}
        for passo in ("as alternativas", "os textos aprovados no HND", "prazo da pausa"):
            self.assertTrue(passos[passo]["ok"], passo)
        self.assertEqual(passos["prazo da pausa"]["modo"], "bot")
        d = self.lido()
        self.assertEqual(d["voltas"], 2)
        self.assertEqual(sorted(d["textos_de"]), ["pod/worker-canal-hnd-a", "pod/worker-canal-hnd-b"])
        contacto = passos["prazo da pausa"]["contact_id"]
        recuos = [q for q in d["consultas"] if "/*q:envelhecer-" in q]
        self.assertEqual(len(recuos), 2)
        self.assertIn("WHERE contact_id = '%s';" % contacto, recuos[1])
        self.assertIn("AND status = 'waiting';", recuos[0])
        # Passa os 24 h do prazo da pausa e os 23 h da passagem: um recuo mais curto nao prova nada.
        for recuo in recuos:
            self.assertIn("- interval '25 hours'", recuo)
        # Os textos conferem-se depois da medicao das desistencias: um OOM do HND nao a deixa inconclusiva.
        ordem = [p["passo"] for p in self.traco(feito)]
        self.assertLess(ordem.index("desistencia com rasto"), ordem.index("os textos aprovados no HND"))

    def test_os_comandos_dos_pods_sao_os_da_volta_e_dos_textos(self) -> None:
        # O falso nao corre o que vai ao Pod: o que la corre afirma-se aqui. O `NODE_TEXTOS` correu contra o
        # `hnd_servidor.ts` real no Docker (flag ligada: true/true; desligada: false/false).
        self.assertIn('KAMBA_APP_DB_URL="$KAMBA_LOTE_APP_DB_URL"', jornada.VOLTA)
        self.assertIn("node services/onboarding-web/tests/apoio/volta_dos_modos.ts", jornada.VOLTA)
        self.assertTrue((RAIZ / "services" / "onboarding-web" / "tests" / "apoio" / "volta_dos_modos.ts").is_file())
        self.assertIn("const t = m.textosDaPausa();", jornada.NODE_TEXTOS)
        self.assertIn("t.abuso === m.TEXTOS_APROVADOS.pausaPorAbuso", jornada.NODE_TEXTOS)
        self.assertIn("t.alternativas === m.TEXTOS_APROVADOS.alternativas", jornada.NODE_TEXTOS)
        hnd = (RAIZ / "services" / "worker-canal" / "src" / "hnd_servidor.ts").read_text(encoding="utf-8")
        self.assertIn("export function textosDaPausa(ambiente", hnd)
        self.assertIn("if (import.meta.main)", hnd)

    def test_uma_volta_com_falhas_nas_passagens_falha_logo(self) -> None:
        feito = self.correr(KAMBA_AVARIA="volta_com_falhas")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("a volta do lote nao acabou bem", feito.stderr)

    def test_sem_o_prazo_ligado_a_pausa_vencida_falha_o_d1(self) -> None:
        feito = self.correr(KAMBA_AVARIA="sem_prazo")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("D1:", feito.stderr)
        self.assertEqual(len(self.lido()["limpos"]), 3)

    def test_um_hnd_com_os_textos_de_antes_falha_o_d2_e_o_d3(self) -> None:
        feito = self.correr(KAMBA_AVARIA="textos_velhos")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("D2/D3:", feito.stderr)
        passo = [p for p in self.traco(feito) if p["passo"] == "os textos aprovados no HND"][0]
        self.assertFalse(passo["ok"])

    def test_o_pod_que_reinicia_a_meio_e_inconclusivo_e_nao_verde(self) -> None:
        feito = self.correr(KAMBA_AVARIA="reinicio")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("inconclusivo", feito.stderr)

    def test_outra_pessoa_a_escrever_nao_e_o_contacto_nem_se_apaga(self) -> None:
        feito = self.correr(KAMBA_AVARIA="intruso")
        self.assertEqual(feito.returncode, 0, feito.stderr)
        d = self.lido()
        self.assertNotIn(d["intruso"], d["limpos"])
        self.assertIn(d["intruso"], [c for c, _ in d["contactos"]])

    def test_a_repeticao_de_um_aviso_anterior_nao_cumpre_a_i1(self) -> None:
        feito = self.correr(KAMBA_AVARIA="repeticao")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("I1: 'PARAR'", feito.stderr)

    def test_com_a_graph_a_aceitar_a_reactivacao_mede_se(self) -> None:
        feito = self.correr(KAMBA_AVARIA="aceita")
        self.assertEqual(feito.returncode, 0, feito.stderr)
        reactivacao = [p for p in self.traco(feito) if p["passo"] == "reactivacao"][0]
        self.assertEqual(reactivacao["modo"], "bot")
        self.assertNotIn("por_medir", reactivacao)

    def test_o_traco_nao_leva_telefone_wamid_nem_texto(self) -> None:
        feito = self.correr()
        d = self.lido()
        segredos_do_traco = {SEGREDO}
        for corpo in d["webhooks"]:
            valor = json.loads(corpo)["entry"][0]["changes"][0]["value"]
            m = valor["messages"][0]
            segredos_do_traco |= {m["from"], m["id"], m["from_user_id"]}
            # O "PARAR" e tambem o nome do passo, uma constante da jornada: os outros textos nao aparecem.
            if "text" in m and m["text"]["body"] != "PARAR":
                segredos_do_traco.add(m["text"]["body"])
        saida = feito.stdout + feito.stderr
        for valor in segredos_do_traco:
            self.assertNotIn(valor, saida)

    def test_sem_saida_falha_a_i1_e_limpa_na_mesma(self) -> None:
        feito = self.correr(KAMBA_AVARIA="sem_saida")
        self.assertEqual(feito.returncode, 1)
        self.assertIn("I1:", feito.stderr)
        self.assertEqual(len(self.lido()["limpos"]), 1)

    def test_outra_recusa_da_graph_e_falha(self) -> None:
        feito = self.correr(KAMBA_AVARIA="token")
        self.assertEqual(feito.returncode, 1)
        falhado = [p for p in self.traco(feito) if p["ok"] is False][0]
        self.assertEqual(falhado["saida"][0]["desfecho"], "falhou")

    def test_nunca_le_o_secret_nem_escreve_no_cluster(self) -> None:
        # A trava do `aplicar`, e o que a conta `puxador` pode: o G2 corre no Pod do `puxar` (KAM-351).
        feito = self.correr()
        self.assertEqual(feito.returncode, 0, feito.stderr)
        d = self.lido()
        self.assertFalse(d["leu_o_secret"])
        self.assertEqual(d["escritas"], 0)

    def test_um_cluster_que_nao_e_staging_recusa_antes_de_injectar(self) -> None:
        feito = self.correr(KAMBA_CLUSTER="prod")
        self.assertEqual(feito.returncode, 2)
        self.assertEqual(self.lido()["webhooks"], [])


class TestG2(unittest.TestCase):
    """O G2 no `aplicar`: em aviso, e o «podes testar» so com a jornada verde."""

    def correr_g2(self, codigo: int, **opcoes) -> tuple[int, str]:
        saida = io.StringIO()
        destino = argparse.Namespace(ambiente="staging", **opcoes)
        with redirect_stdout(saida):
            feito = aplicar.g2(RAIZ, destino, correr_jornada=lambda _r, _o: codigo)
        return feito, saida.getvalue()

    def test_verde_diz_podes_testar(self) -> None:
        _, texto = self.correr_g2(0, kubeconfig=Path("k"), contexto="c")
        self.assertIn(aplicar.PODES_TESTAR, texto)

    def test_vermelho_nao_deixa_testar(self) -> None:
        codigo, texto = self.correr_g2(1, kubeconfig=Path("k"), contexto="c")
        self.assertEqual(codigo, 1)
        self.assertNotIn(aplicar.PODES_TESTAR, texto)
        self.assertIn(aplicar.NAO_TESTES, texto)

    def test_corre_sempre_com_o_kubectl_do_aplicar(self) -> None:
        # Sem `ssh`: o `aplicar` so tem o `--kubeconfig` e o `--contexto`, e e com eles que a jornada corre.
        vistos = []
        destino = argparse.Namespace(ambiente="staging", kubeconfig=Path("k"), contexto="c")
        with redirect_stdout(io.StringIO()):
            aplicar.g2(RAIZ, destino, correr_jornada=lambda _r, o: vistos.append(o) or 0)
        self.assertEqual([(o.ambiente, o.kubeconfig, o.contexto) for o in vistos], [("staging", Path("k"), "c")])

    def test_com_o_kubeconfig_o_guiao_corre_aqui_com_esse_kubectl(self) -> None:
        with tempfile.TemporaryDirectory() as pasta:
            lido = Path(pasta) / "guiao.py"
            copiar = [sys.executable, "-c", f"import sys; open({str(lido)!r}, 'w').write(sys.stdin.read())"]
            destino = argparse.Namespace(ambiente="staging", kubeconfig=Path("kc"), contexto="ctx")
            self.assertEqual(jornada.comando(RAIZ, destino, transporte=copiar), 0)
            texto = lido.read_text(encoding="utf-8")
        espec = json.loads(base64.b64decode(re.search(r'b64decode\("([^"]+)"\)', texto).group(1)))
        self.assertEqual(espec["kubectl"], ["kubectl", "--kubeconfig", "kc", "--context", "ctx"])

    def test_uma_excepcao_da_jornada_nao_sobe_ao_aplicar(self) -> None:
        def rebenta(_r, _o):
            raise FileNotFoundError("ssh")

        saida = io.StringIO()
        destino = argparse.Namespace(ambiente="staging", kubeconfig=Path("k"), contexto="c")
        with redirect_stdout(saida), redirect_stderr(io.StringIO()):
            self.assertEqual(aplicar.g2(RAIZ, destino, correr_jornada=rebenta), 1)
        self.assertIn(aplicar.NAO_TESTES, saida.getvalue())

    def test_o_aplicar_nao_muda_de_codigo_pelo_g2(self) -> None:
        # Em aviso (KAM-351): o `correr` devolve o do `_aplicar` e chama o G2 so depois de um 0.
        fonte = (RAIZ / "tools" / "k3s_staging" / "aplicar.py").read_text(encoding="utf-8")
        self.assertIn("    if feito == 0:\n        g2(raiz, opcoes)\n    return feito\n", fonte)


class TestOFim(unittest.TestCase):
    """O fecho do guiao, que todas as medicoes herdam (KAM-614): so diz que passou o que passou."""

    def fechar(self, medir) -> tuple[dict, BaseException, list[str]]:
        fecho = jornada.guiao("staging", ["k"], {"POSTGRES_USER": "a", "KAMBA_DB_NAME": "b"})
        fecho = fecho[fecho.index('resultado, codigo = "passou", 0'):]
        feito: list[str] = []
        visto: dict = {}

        class Falhou(Exception):
            pass

        def jornada_do_parar() -> None:
            if isinstance(medir, str):
                raise Falhou(medir)
            if medir is not None:
                raise medir

        espaco = dict.fromkeys(("jornada_do_humano", "jornada_do_prazo", "jornada_dos_textos", "metricas"), mock.Mock(__name__="j"))
        espaco |= {
            "Falhou": Falhou, "jornada_do_parar": jornada_do_parar, "jornada_da_desistencia": mock.Mock(), "sys": sys, "time": time,
            "INICIO": 0.0, "POR_REPOR": [], "AO_FIM": [lambda: feito.append("ao fim") or True],
            "limpar": lambda: feito.append("limpar") or {"contactos_restantes": 0},
            "emitir": lambda passo, ok, **ids: visto.update({passo: {"ok": ok, **ids}}),
        }
        with redirect_stderr(io.StringIO()), self.assertRaises(BaseException) as saiu:
            # Compilado antes: um `exec` do texto, com um KeyboardInterrupt la dentro, faz o Python sair 130 no fim da suite.
            exec(compile(fecho, "<fecho>", "exec"), espaco)  # noqa: S102 - o texto e deste modulo
        return visto["fim"], saiu.exception, feito

    def test_um_erro_do_proprio_guiao_nao_diz_que_passou_e_limpa_na_mesma(self) -> None:
        for erro in (TypeError("argumento repetido"), KeyError("x"), KeyboardInterrupt()):
            fim, saiu, feito = self.fechar(erro)
            self.assertEqual((fim["ok"], fim["resultado"], feito), (False, "falhou", ["ao fim", "limpar"]))
            self.assertIs(saiu, erro, "o erro tem de se ver, e o codigo de saida nao e zero")

    def test_o_que_passou_e_o_que_falhou_ficam_como_estavam(self) -> None:
        for medir, ok, resultado, codigo in ((None, True, "passou", 0), ("um passo", False, "falhou", 1)):
            fim, saiu, feito = self.fechar(medir)
            self.assertEqual((fim["ok"], fim["resultado"], feito), (ok, resultado, ["ao fim", "limpar"]))
            self.assertEqual((type(saiu), saiu.code), (SystemExit, codigo))

    def test_nenhuma_medicao_repete_um_argumento_do_exigir(self) -> None:
        """`exigir(rotulo, ok, motivo, **visto)` da o `visto` ao `emitir(passo, ok, **ids)`: um campo com um destes nomes rebenta."""
        proibidos = {"exigir": ("rotulo", "passo", "ok", "motivo", "porque"), "emitir": ("passo", "ok")}
        vistos, repetidos = 0, []
        for ficheiro in sorted((RAIZ / "tools" / "k3s_staging").glob("*.py")):
            for no in ast.walk(ast.parse(ficheiro.read_text(encoding="utf-8"))):
                if not (isinstance(no, ast.Constant) and isinstance(no.value, str) and "exigir(" in no.value):
                    continue
                try:
                    guiao = ast.parse(no.value)
                except SyntaxError:
                    continue  # prosa
                for chamada in ast.walk(guiao):
                    if isinstance(chamada, ast.Call) and getattr(chamada.func, "id", "") in proibidos:
                        vistos += 1
                        repetidos += [f"{ficheiro.name}: {k.arg}" for k in chamada.keywords
                                      if k.arg in proibidos[chamada.func.id]]
        self.assertGreater(vistos, 300, "a procura deixou de ver as medicoes")
        self.assertEqual(repetidos, [])


class TestConstantes(unittest.TestCase):
    def test_o_guiao_e_ascii(self) -> None:
        # O `ssh` manda-o em UTF-8, mas o `python3 -` do no e a consola daqui leem o que lhes da a gana.
        jornada.guiao("staging", ["k"], {"POSTGRES_USER": "a", "KAMBA_DB_NAME": "b"}).encode("ascii")

    def test_o_tenant_e_o_da_loja_de_ensaio(self) -> None:
        texto = (RAIZ / "db" / "loja_staging.py").read_text(encoding="utf-8")
        self.assertIn(f'TENANT = "{jornada.TENANT}"', texto)

    def test_o_prazo_e_o_da_i1_do_g1(self) -> None:
        texto = (RAIZ / "db" / "tests_jornadas" / "invariantes.py").read_text(encoding="utf-8")
        self.assertIn(f"PRAZO_DA_SAIDA_S = {jornada.PRAZO_DA_SAIDA_S}", texto)


if __name__ == "__main__":
    unittest.main()
