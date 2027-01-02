"""Os documentos de uma loja nova, do convite ao `tenant.approved` (KAM-531).

Os tres processos sao os que se instalam: o `onboarding-web` (`src/server.ts`), o `onboarding-lote` (`src/lote.ts`) e
o conversor (`python -m kamba_agr.conversor`). **O ensaio so faz o que faz o dono no telefone e a pessoa na consola**:
pedidos HTTP a pagina, e a consola verdadeira do acesso de excepcao. Nenhuma avaliacao se chama a mao. As duas
excepcoes ditas: o codigo do SMS tira-se do HMAC guardado, porque nao ha telefone; e o aceite dos contratos escreve-o
o ensaio, porque o ecra e do KAM-444.

As pecas de fora (antivirus, armazenamento, e a leitura das letras num runner sem `tesseract`) estao no
`documentos.py`, com o que cada uma nao mede. Os documentos sao desenhados aqui, com nomes e numeros inventados.
"""

from __future__ import annotations

import base64
import concurrent.futures
import contextlib
import hashlib
import hmac
import http.client
import http.server
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import ligacao
from tests import factories
from tests.portao import na_consola
from tests_entrada import node
from tests_integracao import documentos
from tests_integracao.base import ComServico, chave_de_32, esperar_por, lancar_python, porta_livre, url_da_base
from tests_integracao.test_onboarding_web import ASSINATURA, _kek, convite

from k3s_staging import jornada, registo_da_loja, valores  # noqa: E402, I001  (o `base` poe `tools/` no caminho)

REPO = Path(__file__).resolve().parents[2]
KUBECTL_FALSO = REPO / "db" / "tests_jornadas" / "kubectl_falso.py"
PEPPER = chave_de_32()
TIPOS = ("nif", "alvara", "bi", "banco")
MOTIVO = "vi os quatro e batem certo"


class TestDocumentosDaLoja(ComServico):
    SERVICO = "onboarding-web"

    @classmethod
    def arrancar(cls) -> None:
        cls.antivirus, cls.armazem = documentos.Antivirus(), documentos.Armazenamento()
        cls.p_web, p_lote, p_interna, p_conversor = (porta_livre() for _ in range(4))
        cls.p_lote, cls.credencial = p_lote, secrets.token_urlsafe(32)
        cls.conversor = lancar_python("kamba_agr.conversor", {"PORT": str(p_conversor), "HOST": "127.0.0.1"}, "conversor", p_conversor)
        cls.processos.append(cls.conversor)
        cls.leitor = documentos.Leitor(p_conversor)
        comuns = {
            "KAMBA_AMBIENTE": "dev", "KAMBA_ENV": "dev", "HOST": "127.0.0.1",
            "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT": PEPPER,
            "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN": cls.credencial,
            "KAMBA_DOCUMENTOS_DA_LOJA": "ligada",
            "KAMBA_CONTRATOS_DA_LOJA": "ligada",
        }
        p_com = porta_livre()
        do_com = {
            "KAMBA_ENV": "dev", "KAMBA_COM_DB_URL": url_da_base("app"), "KAMBA_SECRET_SEGREDO_INTENTS": f"v1:{chave_de_32()}",
            "KAMBA_SECRET_COM_INTERNAL_TOKEN": secrets.token_urlsafe(32), "KAMBA_DEFINICOES_DA_LOJA": "ligada",
            "COM_MEIOS_DE_PAGAMENTO": "transferencia,numerario_loja", "COM_PONTOS_DE_LEVANTAMENTO": "1", "PORT": str(p_com), "HOST": "127.0.0.1",
        }
        cls.com = node.lancar("services/com", "src/server.ts", do_com, "documentos-com", porta=p_com)
        cls.processos.append(cls.com)
        cls.ambiente_do_web = comuns | {
            "ONBOARDING_APP_DB_URL": url_da_base("app"), "ONBOARDING_IDENTITY_DB_URL": url_da_base("identity"),
            "KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA": base64.b64encode(ASSINATURA).decode(),
            "KAMBA_SECRET_PEPPER_SMS_DESTINO": chave_de_32(),
            "KAMBA_SECRET_KEK_TELEFONE_DO_CASO": _kek("doc-tel"),
            "KAMBA_SECRET_KEK_DADOS_DO_CASO": _kek("doc-dados"),
            "ONBOARDING_LOTE_INTERNO_URL": f"http://127.0.0.1:{p_interna}",
            # O painel do dono, para a troca de numero (KAM-545) e para ligar o dinheiro (KAM-595).
            "ONBOARDING_COM_INTERNO_URL": f"http://127.0.0.1:{p_com}",
            "KAMBA_SECRET_COM_INTERNAL_TOKEN": do_com["KAMBA_SECRET_COM_INTERNAL_TOKEN"], **node.chaves_de_identidade(),
            "KAMBA_DEFINICOES_DA_LOJA": "ligada", "KAMBA_COMPROVATIVO_DE_TRANSFERENCIA": "ligada",
            "COM_PONTOS_DE_LEVANTAMENTO": "1",
            # O numero dos SMS da loja, que a troca leva consigo (KAM-552).
            "KAMBA_AVISOS_POR_SMS": "ligada", "KAMBA_SECRET_KEK_CONTACTO_DONO": _kek("doc-sms"),
            # Cada dono do ensaio vem da sua rede: o limite de registos por rede e o verdadeiro.
            "ONBOARDING_PROXIES_DE_CONFIANCA": "1",
            "PORT": str(cls.p_web),
        }
        cls.web = node.lancar("services/onboarding-web", "src/server.ts", cls.ambiente_do_web, "documentos-web", porta=cls.p_web)
        cls.ambiente_do_lote = comuns | {
            "KAMBA_LOTE_DB_URL": url_da_base("batch"), "KAMBA_LOTE_APP_DB_URL": url_da_base("app"),
            "KAMBA_QUEUE_URL": node.url_da_fila(), "LOTE_PORT": str(p_lote), "LOTE_INTERVALO_MS": "1000",
            "LOTE_INTERNO_PORT": str(p_interna), "ONBOARDING_ORIGEM": "https://ensaio.invalid",
            "KAMBA_SECRET_KEK_DOCUMENTOS_DA_LOJA": _kek("doc-kyc"),
            "KAMBA_CONVERSOR_URL": f"http://127.0.0.1:{cls.leitor.server_address[1]}",
            "KAMBA_ANTIVIRUS": f"127.0.0.1:{cls.antivirus.server_address[1]}",
            "KAMBA_ONBOARDING_WEB_URL": f"http://127.0.0.1:{cls.p_web}",
            "KAMBA_STORAGE_ENDPOINT": f"http://127.0.0.1:{cls.armazem.server_address[1]}",
            "KAMBA_STORAGE_BUCKET": "ensaio", "KAMBA_STORAGE_REGION": "ao-1",
            "KAMBA_STORAGE_DESTINO_COUNTRY": "AO", "KAMBA_STORAGE_DESTINO_PROVIDER": "ensaio",
            "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID": "ensaio", "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY": secrets.token_hex(16),
        }
        cls.lote = node.lancar("services/onboarding-web", "src/lote.ts", cls.ambiente_do_lote, "documentos-lote", porta=p_lote)
        cls.processos += [cls.web, cls.lote]
        for processo, porta in ((cls.com, p_com), (cls.conversor, p_conversor), (cls.web, cls.p_web), (cls.lote, p_lote)):
            cls.esperar_que_responda(processo, porta)

    def setUp(self) -> None:
        self.antivirus.ligado = True

    # ------------------------------------------------------------------ o dono

    def pedir(self, metodo: str, caminho: str, corpo=None, dono: str | None = None, tipo: str = "application/json",
              rede: str = "10.0.0.1") -> tuple[int, dict | bytes, dict]:
        dados = json.dumps(corpo).encode() if isinstance(corpo, dict) else corpo
        cabecalhos = {"content-type": tipo, "x-forwarded-for": rede} | ({"cookie": dono} if dono else {})
        pedido = urllib.request.Request(f"http://127.0.0.1:{self.p_web}{caminho}", data=dados, method=metodo, headers=cabecalhos)
        try:
            with urllib.request.urlopen(pedido, timeout=120) as r:
                codigo, lido, c = r.status, r.read(), dict(r.headers.items())
        except urllib.error.HTTPError as erro:
            codigo, lido, c = erro.code, erro.read(), dict(erro.headers.items())
        try:
            return codigo, json.loads(lido), c
        except ValueError:
            return codigo, lido, c

    @staticmethod
    def provar(desafio: str, bits: int) -> str:
        """O que o navegador faz antes de enviar: a prova de trabalho e o tempo minimo de preenchimento."""
        prefixo = b"kamba/onboarding/pow-prova/v1\0" + desafio.encode() + b"\0"
        time.sleep(3.1)
        return next(str(i) for i in range(1 << 26)
                    if int.from_bytes(hashlib.sha256(prefixo + str(i).encode()).digest(), "big") >> (256 - bits) == 0)

    def codigo_do_sms(self, nif: str, digitos: int = 6) -> tuple[str, str]:
        """`(o registo, o codigo)`, tirado do HMAC guardado: nao ha telefone."""
        propria = ligacao.ligar("admin")  # uma por dono: registam-se varios ao mesmo tempo
        self.addCleanup(propria.close)
        cursor = propria.cursor()
        chave = base64.b64decode(PEPPER)
        cursor.execute("SELECT o.onboarding_id::text, o.codigo_hmac FROM platform.onboarding_otp o "
                       "JOIN platform.onboarding_case c ON c.id = o.onboarding_id WHERE c.nif_hmac = %s AND o.usado_at IS NULL",
                       (hmac.new(chave, b"kamba/onboarding/nif/v1\0" + nif.encode(), hashlib.sha256).digest(),))
        registo, guardado = cursor.fetchone()
        propria.rollback()
        return registo, next(f"{n:0{digitos}d}" for n in range(10 ** digitos) if hmac.new(
            chave, f"kamba/onboarding/otp/v1\0{registo}\0{n:0{digitos}d}".encode(), "sha256").hexdigest() == guardado)

    def pedir_volta(self, nif: str) -> dict:
        rede = f"10.{secrets.randbelow(250)}.{secrets.randbelow(250)}.9"
        codigo, pagina, _ = self.pedir("GET", "/entrar/voltar", rede=rede)
        self.assertEqual(codigo, 200, self.web.diagnostico())
        desafio, bits = re.search(r'data-desafio="([^"]+)" data-dificuldade="(\d+)"', pagina.decode()).groups()
        codigo, lido, _ = self.pedir("POST", "/api/voltar", {
            "nif": nif, "desafio": desafio, "solucao": self.provar(desafio, int(bits)), "honeypot": ""}, rede=rede)
        self.assertEqual(codigo, 200, f"{lido}{self.web.diagnostico()}")
        return lido

    def voltar(self, nif: str) -> tuple[str, str]:
        """O dono volta dias depois, noutro navegador, so com o NIF e o telefone. `(registo, sessao)`."""
        self.passar_dias(nif)
        referencia = self.pedir_volta(nif)["referencia"]
        registo, certo = self.codigo_novo(nif)
        self.assertEqual(self.pedir("POST", "/api/voltar/codigo", {"referencia": referencia, "codigo": "x"})[1], {"certo": False})
        codigo, lido, cabecalhos = self.pedir("POST", "/api/voltar/codigo", {"referencia": referencia, "codigo": certo})
        self.assertEqual((codigo, lido), (200, {"certo": True}))
        return registo, cabecalhos["set-cookie"].split(";")[0]

    def passar_dias(self, nif: str) -> None:
        """O codigo do registo ja passou do prazo, e o telefone volta a poder receber um."""
        cursor = self.cursor()
        cursor.execute("DELETE FROM platform.onboarding_otp o USING platform.onboarding_case c WHERE c.id = o.onboarding_id "
                       "AND c.nif_hmac = %s", (self.do_nif(nif),))
        cursor.execute("DELETE FROM platform.onboarding_contador")

    def codigo_novo(self, nif: str) -> tuple[str, str]:
        """O SMS sai depois da resposta: espera-se por ele."""
        self.assertTrue(esperar_por(lambda: self.uma(
            "SELECT count(*) FROM platform.onboarding_otp o JOIN platform.onboarding_case c ON c.id = o.onboarding_id "
            "WHERE c.nif_hmac = %s AND o.usado_at IS NULL", self.do_nif(nif)) == 1, 10), self.web.diagnostico())
        return self.codigo_do_sms(nif)

    @staticmethod
    def do_nif(nif: str) -> bytes:
        return hmac.new(base64.b64decode(PEPPER), b"kamba/onboarding/nif/v1\0" + nif.encode(), hashlib.sha256).digest()

    def preencher(self, semente: int, categoria: str = "moda") -> tuple[str, dict]:
        """O dono abre o convite e preenche. `(o NIF, o que o registo respondeu)`."""
        rede = f"10.{secrets.randbelow(250)}.{secrets.randbelow(250)}.7"
        nif, token = f"5{semente:09d}", convite()
        codigo, pagina, _ = self.pedir("GET", f"/entrar?c={token}", rede=rede)
        self.assertEqual(codigo, 200, self.web.diagnostico())
        texto = pagina.decode()
        self.assertIn('data-documentos="1"', texto)
        desafio, bits = re.search(r'data-desafio="([^"]+)" data-dificuldade="(\d+)"', texto).groups()
        solucao = self.provar(desafio, int(bits))
        codigo, aceite, _ = self.pedir("POST", "/api/registo", {
            "token": token, "nome_negocio": "Loja da Rita", "categoria": categoria, "nif": nif,
            "telefone": f"+2449{semente:08d}", "desafio": desafio, "solucao": solucao, "honeypot": "",
            "chave": secrets.token_hex(12)}, rede=rede)
        self.assertEqual(codigo, 200, f"{aceite}{self.web.diagnostico()}")
        return nif, aceite

    def registar(self, categoria: str = "moda") -> tuple[str, str, documentos.Papeis]:
        """O dono preenche o registo e confirma o codigo. `(registo, sessao, os papeis dele)`."""
        semente = secrets.randbelow(10**7)
        nif, aceite = self.preencher(semente, categoria)
        registo, certo = self.codigo_do_sms(nif, aceite["digitos"])
        codigo, lido, cabecalhos = self.pedir("POST", "/api/otp/verificar", {"referencia": aceite["referencia"], "codigo": certo})
        self.assertEqual((codigo, lido.get("veredicto")), (200, "acertou"))
        return registo, cabecalhos["set-cookie"].split(";")[0], documentos.Papeis(self.leitor, nif, semente)

    def enviar(self, dono: str, tipo: str, ficheiro: bytes) -> dict:
        codigo, lido, _ = self.pedir("POST", f"/api/documentos/{tipo}", ficheiro, dono, "application/octet-stream")
        self.assertEqual(codigo, 200, f"{lido}{self.lote.diagnostico()}")
        return lido

    def estado(self, dono: str) -> dict:
        codigo, lido, _ = self.pedir("GET", "/api/documentos", dono=dono)
        self.assertEqual(codigo, 200, f"{lido}{self.lote.diagnostico()}")
        return lido

    def ate(self, dono: str, etapa: str) -> dict:
        self.assertTrue(esperar_por(lambda: self.estado(dono)["etapa"] == etapa, 30),
                        f"ficou em {self.estado(dono)}, e nao em {etapa}{self.lote.diagnostico()}")
        return self.estado(dono)

    # ------------------------------------------------------------------ a casa

    def uma(self, sql: str, *valores):
        cursor = self.cursor()
        cursor.execute(sql, valores)
        linha = cursor.fetchone()
        return linha[0] if linha is not None and len(linha) == 1 else linha

    def caso(self, registo: str) -> str:
        return self.uma("SELECT id::text FROM platform.review_case WHERE onboarding_id = %s ORDER BY fila_at DESC LIMIT 1", registo)

    def docs(self, pessoa: str, *linhas: str, codigo_certo: int = 0, aplicar: bool = True) -> str:
        """A consola verdadeira. O lote espera dois minutos antes de aplicar o que se decidiu nela; aqui passam logo."""
        codigo, texto = na_consola(pessoa, *linhas, perfil="documentos")
        self.assertEqual(codigo, codigo_certo, texto)
        if aplicar:
            self.aplicar()
        return texto

    def aplicar(self) -> None:
        self.cursor().execute("UPDATE platform.review_case SET efeito_pendente_at = efeito_pendente_at - interval '3 minutes' "
                              "WHERE efeito_pendente_at IS NOT NULL")

    def contratos(self, dono: str) -> dict[str, dict]:
        codigo, lido, _ = self.pedir("GET", "/api/contratos", dono=dono)
        self.assertEqual(codigo, 200, f"{lido}{self.web.diagnostico()}")
        return {c["tipo"]: c for c in lido["contratos"]}

    def abrir_contrato(self, dono: str, tipo: str) -> dict:
        codigo, lido, _ = self.pedir("GET", f"/api/contratos/texto/{tipo}", dono=dono)
        self.assertEqual(codigo, 200, f"{lido}{self.web.diagnostico()}")
        return lido

    def codigo_dos_contratos(self, registo: str, dono: str) -> str:
        """Pede o codigo na pagina e tira-o do HMAC guardado. O telefone volta antes a poder receber um."""
        cursor = self.cursor()
        cursor.execute("DELETE FROM platform.onboarding_otp WHERE onboarding_id = %s", (registo,))
        cursor.execute("DELETE FROM platform.onboarding_contador")
        self.assertEqual(self.pedir("POST", "/api/contratos/codigo", {}, dono)[1], {"enviado": True, "motivo": None})
        guardado = self.uma("SELECT codigo_hmac FROM platform.onboarding_otp WHERE onboarding_id = %s AND usado_at IS NULL", registo)
        chave = base64.b64decode(PEPPER)
        return next(c for c in (f"{n:06d}" for n in range(10**6)) if hmac.new(
            chave, f"kamba/onboarding/otp/v1\0{registo}\0{c}".encode(), "sha256").hexdigest() == guardado)

    def aceitar_contratos(self, dono: str, codigo: str, recibos: dict, **campos: object) -> dict:
        estado, lido, _ = self.pedir("POST", "/api/contratos/aceite", {"codigo": codigo, "poderes": True, "recibos": recibos, **campos}, dono)
        self.assertEqual(estado, 200, f"{lido}{self.web.diagnostico()}")
        return lido

    def assinar_contratos(self, registo: str, dono: str) -> None:
        """O que o dono faz na pagina: abre os que faltam, pede o codigo e aceita."""
        factories.publicar_versoes_de_ensaio(self.cursor())
        recibos = {t: self.abrir_contrato(dono, t)["recibo"] for t, c in self.contratos(dono).items() if c["estado"] != "aceite"}
        self.assertEqual(self.aceitar_contratos(dono, self.codigo_dos_contratos(registo, dono), recibos), {"aceite": True})

    def publicar_contrato(self, tipo: str, versao: str, texto: str) -> None:
        self.cursor().execute(
            "INSERT INTO platform.contract_document (tipo, versao, sha256, conteudo, vigente_desde) "
            "VALUES (%s, %s, sha256(convert_to(%s, 'UTF8')), %s, now())", (tipo, versao, texto, texto))

    def aprovado(self, registo: str) -> int:
        return self.uma("SELECT count(*) FROM platform.events_outbox o JOIN platform.onboarding_case c "
                        "ON c.tenant_id = o.tenant_id WHERE c.id = %s AND o.tipo = 'tenant.approved'", registo)

    def avisos(self, registo: str) -> list[tuple]:
        cursor = self.cursor()
        cursor.execute("SELECT aviso, motivo_publico, enviado_at IS NOT NULL FROM platform.onboarding_aviso "
                       "WHERE onboarding_id = %s ORDER BY criado_at", (registo,))
        return [tuple(x) for x in cursor.fetchall()]

    # ------------------------------------------------------------------ os casos

    def test_0_sem_texto_em_vigor_nao_se_aceita_nem_se_gasta_um_sms(self) -> None:
        """Primeiro da classe: depois dele ha textos publicados."""
        cursor = self.cursor()
        cursor.execute("ALTER TABLE platform.contract_acceptance DISABLE TRIGGER contract_acceptance_imutavel")
        cursor.execute("DELETE FROM platform.contract_acceptance")
        cursor.execute("ALTER TABLE platform.contract_acceptance ENABLE TRIGGER contract_acceptance_imutavel")
        cursor.execute("DELETE FROM platform.contract_document")
        registo, dono, _ = self.registar()
        self.assertEqual({c["estado"] for c in self.contratos(dono).values()}, {"sem_texto"})
        self.assertEqual(self.pedir("GET", "/api/contratos/texto/tos", dono=dono)[0], 404)
        self.assertEqual(self.pedir("POST", "/api/contratos/codigo", {}, dono)[1], {"enviado": False, "motivo": "nada_a_aceitar"})
        self.assertEqual(self.aceitar_contratos(dono, "123456", {}), {"aceite": False, "motivo": "sem_versao_vigente", "documento": "dpa"})
        # Com tres dos quatro publicados continua a faltar.
        factories.publicar_versoes_de_ensaio(cursor)
        cursor.execute("DELETE FROM platform.contract_document WHERE tipo = 'privacidade'")
        self.assertEqual(self.aceitar_contratos(dono, "123456", {})["documento"], "privacidade")
        self.assertEqual(self.uma("SELECT count(*) FROM platform.contract_acceptance WHERE onboarding_id = %s", registo), 0)

    def test_o_dono_le_aceita_e_volta_a_aceitar_uma_versao_nova(self) -> None:
        """KAM-444: um acto por documento, o texto que se mostrou, e uma versao nova que entra a meio."""
        factories.publicar_versoes_de_ensaio(self.cursor())
        registo, dono, _ = self.registar()
        outro, o_outro, _ = self.registar()
        tenant = self.uma("SELECT tenant_id::text FROM platform.onboarding_case WHERE id = %s", registo)
        lidos = {t: self.abrir_contrato(dono, t) for t in self.contratos(dono)}
        self.assertEqual(len(lidos), 4)
        for tipo, lido in lidos.items():
            self.assertEqual((lido["texto"], lido["ensaio"], lido["mudou"]), (self.uma(
                "SELECT conteudo FROM platform.contract_document WHERE tipo = %s AND vigente_desde <= now() "
                "ORDER BY vigente_desde DESC LIMIT 1", tipo), True, None))
        recibos = {t: x["recibo"] for t, x in lidos.items()}
        certo = self.codigo_dos_contratos(registo, dono)
        # O codigo certo nao chega: falta abrir um, os recibos sao de outra loja, ou falta a declaracao. Nada disso o gasta.
        for tipo in recibos:
            self.assertEqual(self.aceitar_contratos(dono, certo, {k: v for k, v in recibos.items() if k != tipo}),
                             {"aceite": False, "motivo": "documento_por_abrir", "documento": tipo})
        do_outro = {t: self.abrir_contrato(o_outro, t)["recibo"] for t in recibos}
        self.assertEqual(self.aceitar_contratos(dono, certo, do_outro)["motivo"], "documento_por_abrir")
        self.assertEqual(self.aceitar_contratos(dono, certo, recibos, poderes="true")["motivo"], "sem_declaracao")
        # O texto mudou entre abrir e aceitar: recusa, e mostra o novo.
        antes = lidos["tos"]["texto"]
        self.publicar_contrato("tos", "1.1.0", antes + "Uma linha nova. [A CONFIRMAR POR PARECER]\n")
        self.assertEqual(self.aceitar_contratos(dono, certo, recibos), {"aceite": False, "motivo": "documento_por_abrir", "documento": "tos"})
        novo = self.abrir_contrato(dono, "tos")
        self.assertEqual((novo["versao"], novo["mudou"]), ("1.1.0", None))
        recibos["tos"] = novo["recibo"]
        errado = "000000" if certo != "000000" else "111111"
        self.assertEqual(self.aceitar_contratos(dono, errado, recibos)["motivo"], "otp")
        self.assertEqual(self.aceitar_contratos(dono, certo, recibos), {"aceite": True})
        # O mesmo pedido outra vez, com o codigo ja gasto, continua a dizer que esta aceite, e nao escreve segunda linha.
        self.assertEqual(self.aceitar_contratos(dono, certo, recibos), {"aceite": True})
        self.assertEqual(self.uma("SELECT count(*), count(DISTINCT otp_challenge_id), count(ip_prefix_hash) FROM platform.contract_acceptance "
                                  "WHERE onboarding_id = %s AND tenant_id = %s", registo, tenant), [4, 1, 4])
        # E o que a activacao pergunta: nada em falta, o DPA incluido.
        self.assertEqual(self.uma("SELECT platform.contrato_em_falta(%s, true)", tenant), [])
        self.assertEqual({c["estado"] for c in self.contratos(dono).values()}, {"aceite"})
        self.assertEqual({c["estado"] for c in self.contratos(o_outro).values()}, {"por_aceitar"})
        # O que se descarrega e o que se aceitou, octeto a octeto, e outra loja nao o descarrega.
        documento = self.contratos(dono)["tos"]["aceites"][0]["documento"]
        codigo, texto, _ = self.pedir("GET", f"/api/contratos/aceites/{documento}", dono=dono)
        self.assertEqual((codigo, texto.decode()), (200, novo["texto"]))
        self.assertEqual(self.pedir("GET", f"/api/contratos/aceites/{documento}", dono=o_outro)[0], 404)
        self.assertEqual(self.pedir("GET", "/api/contratos/prova", dono=o_outro)[0], 404)
        prova = self.pedir("GET", "/api/contratos/prova", dono=dono)[1]
        self.assertEqual(prova["onboarding_id"], registo)
        self.assertIn(hashlib.sha256(texto).hexdigest(), [a["doc_sha256"] for a in prova["aceites"]])
        # Uma versao nova: so essa se volta a pedir, e diz o que mudou desde a que aceitou.
        self.publicar_contrato("tos", "1.2.0", antes + "Outra linha. [A CONFIRMAR POR PARECER]\n")
        self.assertEqual([t for t, c in self.contratos(dono).items() if c["estado"] == "versao_nova"], ["tos"])
        self.assertEqual(self.uma("SELECT platform.contrato_em_falta(%s, true)", tenant), ["tos"])
        nova = self.abrir_contrato(dono, "tos")
        self.assertEqual(nova["mudou"], {"desde": "1.1.0", "linhas": [
            {"o": "tirada", "texto": "Uma linha nova. [A CONFIRMAR POR PARECER]"}, {"o": "nova", "texto": "Outra linha. [A CONFIRMAR POR PARECER]"}]})
        self.assertEqual(self.aceitar_contratos(dono, self.codigo_dos_contratos(registo, dono), {"tos": nova["recibo"]}), {"aceite": True})
        self.assertEqual([a["versao"] for a in self.contratos(dono)["tos"]["aceites"]], ["1.2.0", "1.1.0"])
        # Um registo que acabou sem loja le o que aceitou, e ja nao aceita.
        self.por_a_fase(outro, "cancelado")
        self.assertEqual(self.aceitar_contratos(o_outro, "123456", do_outro)["motivo"], "fechado")

    def test_uma_loja_certa_aprova_se_sozinha(self) -> None:
        registo, dono, papel = self.registar()
        self.assertEqual(self.estado(dono)["documentos"], dict.fromkeys(TIPOS, "em_falta"))
        for tipo, formato in zip(TIPOS, ("JPEG", "PDF", "PNG", "JPEG"), strict=True):
            r = self.enviar(dono, tipo, papel(tipo, formato))
            self.assertEqual((r["aceite"], r.get("legivel")), (True, True), f"{tipo}: {r}")
        self.assertEqual(r["estado"]["etapa"], "contratos", self.uma(
            "SELECT array_agg(doc_tipo || ':' || resultado || ':' || flags::text) FROM platform.kyc_check WHERE onboarding_id = %s", registo))
        self.assertEqual(self.aprovado(registo), 0, "sem contratos nao ha aprovacao")
        self.assertTrue(esperar_por(lambda: self.avisos(registo) == [("falta_aceitar", None, True)], 15), self.avisos(registo))
        self.assinar_contratos(registo, dono)
        self.ate(dono, "aprovado")
        self.assertEqual(self.aprovado(registo), 1)
        self.assertTrue(esperar_por(lambda: self.avisos(registo) == [("falta_aceitar", None, True), ("aprovado", None, True)], 15),
                        self.avisos(registo))
        # Aprovada, ja nao recebe nada. E o que se guardou nao se le.
        self.assertEqual(self.enviar(dono, "bi", papel("bi"))["motivo"], "caso")
        guardados = [corpo for corpo, _ in self.armazem.objectos.values()]
        self.assertGreaterEqual(len(guardados), 4)
        self.assertFalse(any(c.startswith((b"\xff\xd8", b"%PDF", b"\x89PNG")) for c in guardados))
        # Nem o nome, nem o NIF, nem o BI, em registo nenhum.
        for processo in (self.web, self.lote, self.conversor):
            escrito = processo.registo.read_text(encoding="utf-8")
            for privado in (papel.nif, "RITA", "Rita", "004512876LA041", registo):
                self.assertNotIn(privado, escrito, processo.registo.name)

    def test_na_duvida_ve_uma_pessoa_e_o_dono_sabe(self) -> None:
        registo, dono, papel = self.registar()
        for tipo in TIPOS:
            trocas = {"NIF": "5999999999"} if tipo == "nif" else {}
            r = self.enviar(dono, tipo, papel(tipo, **trocas))
        self.assertEqual(r["estado"]["etapa"], "pessoa", r)
        caso = self.caso(registo)
        lista = self.docs("ana", "documentos")
        self.assertIn(caso, lista)
        self.assertIn("nif_divergente", lista)
        self.assertNotIn("5999999999", lista)
        # Abre o cartao do NIF pela pagina, com a chave da consola, uma vez.
        documento = self.uma("SELECT id::text FROM platform.kyc_check WHERE onboarding_id = %s AND doc_tipo = 'nif'", registo)
        [chave] = re.findall(r"/entrar/documento#([A-Za-z0-9_-]{43})", self.docs("ana", f"abrir {documento}"))
        codigo, pagina, _ = self.pedir("GET", "/entrar/documento")
        self.assertEqual(codigo, 200)
        codigo, lido, cabecalhos = self.pedir("POST", "/api/documento-aberto", {"chave": chave})
        self.assertEqual((codigo, cabecalhos["cache-control"]), (200, "no-store"))
        n = int.from_bytes(lido[:4], "big")
        [folha] = json.loads(lido[4:4 + n])["paginas"]
        self.assertEqual(len(lido), 4 + n + folha["largura"] * folha["altura"])
        self.assertEqual(self.pedir("POST", "/api/documento-aberto", {"chave": chave})[0], 404)
        # Pede outro cartao; o dono sabe, manda, e so depois se aprova.
        self.docs("ana", f"pedir-documento {caso} nif", "o numero nao e o declarado")
        self.assertEqual(self.ate(dono, "documentos")["documentos"]["nif"], "pedido")
        self.assertEqual(self.enviar(dono, "bi", papel("bi"))["motivo"], "ja_recebido")
        # O SMS sai numa volta a seguir; com o papel novo ja entregue, deixava de fazer falta e nao saia.
        self.assertTrue(esperar_por(lambda: self.avisos(registo)[-1][0::2] == ("pedir_info", True), 15), self.avisos(registo))
        novo = documentos.Papeis(self.leitor, papel.nif, papel.semente + 1)
        self.assertEqual(self.enviar(dono, "nif", novo("nif"))["estado"]["etapa"], "pessoa")
        # O NIF que nao batia pede duas pessoas, e a primeira nao chega.
        self.assertIn("falta outra pessoa", self.docs("ana", f"aprovar-caso {caso}", MOTIVO, codigo_certo=1))
        self.assertEqual(self.estado(dono)["etapa"], "pessoa")
        texto = self.docs("rui", f"aprovar-caso {caso}", MOTIVO)
        self.assertIn("aprovado:", texto)
        self.ate(dono, "contratos")
        # Quem espera por uma pessoa pode ter fechado a pagina: o aviso chega antes de assinar.
        self.assertTrue(esperar_por(lambda: self.avisos(registo)[-1][0] == "falta_aceitar", 15), self.avisos(registo))
        self.assinar_contratos(registo, dono)
        self.ate(dono, "aprovado")
        self.assertEqual(self.aprovado(registo), 1)
        self.assertTrue(esperar_por(lambda: [(a[0], a[2]) for a in self.avisos(registo)] == [
            ("pedir_info", True), ("falta_aceitar", True), ("aprovado", True)], 15), self.avisos(registo))

    def test_o_conjunto_adversarial_nunca_se_aprova_sozinho(self) -> None:
        """As classes do conjunto do KAM-087, desenhadas aqui e lidas pelo caminho verdadeiro."""
        iban_mau = documentos.iban("AO", "004400006729503010102").replace("AO", "ZZ", 1)
        classes = {
            "nif_divergente": ("nif", {"NIF": "5999999999"}),
            "alvara_expirado": ("alvara", {"VALIDADE": "31/12/2020"}),
            "iban_invalido": ("banco", {"IBAN": iban_mau}),
            "nome_titular_divergente": ("banco", {"TITULAR": "JOAQUIM PEDRO KIALA"}),
            "actividade_incoerente": ("alvara", {"ACTIVIDADE": "VENDA DE CONGELADOS"}),
        }
        with concurrent.futures.ThreadPoolExecutor(6) as fios:
            donos = list(fios.map(lambda _: self.registar(), range(len(classes) + 1)))
        for (marca, (qual, trocas)), (registo, dono, papel) in zip(classes.items(), donos, strict=False):
            with self.subTest(marca=marca):
                for tipo in TIPOS:
                    r = self.enviar(dono, tipo, papel(tipo, **(trocas if tipo == qual else {})))
                    self.assertTrue(r["aceite"], r)
                self.assertEqual(r["estado"]["etapa"], "pessoa")
                self.assertIn(marca, self.uma("SELECT motivo_interno FROM platform.review_case WHERE onboarding_id = %s", registo))
        # E a mesma fotografia noutro registo.
        registo, dono, papel = donos[-1]
        papel.semente = donos[0][2].semente
        for tipo in TIPOS:
            r = self.enviar(dono, tipo, papel(tipo))
        self.assertEqual(r["estado"]["etapa"], "pessoa")
        self.assertIn("imagem_reutilizada", self.uma("SELECT motivo_interno FROM platform.review_case WHERE onboarding_id = %s", registo))

    def test_um_alvara_por_tempo_indeterminado_vai_a_uma_pessoa(self) -> None:
        """KAM-695: os alvaras de 2023 em diante nao trazem data, e a maquina nao os aprova sozinha."""
        registo, dono, papel = self.registar()
        for tipo in TIPOS:
            linhas = ["FIRMA: LOJA DA RITA", "TITULAR: RITA MANUEL DOS SANTOS", "ACTIVIDADE: COMERCIO GERAL", "VALIDO POR TEMPO INDETERMINADO"]
            if tipo == "alvara":
                png = documentos.papel(linhas, papel.semente * 10 + 1, "PNG")
                self.leitor.textos.append((documentos._padrao(png), linhas))
                r = self.enviar(dono, tipo, png)
            else:
                r = self.enviar(dono, tipo, papel(tipo))
            self.assertTrue(r["aceite"] and r["legivel"], (tipo, r))
        self.assertEqual(r["estado"]["etapa"], "pessoa")
        self.assertIn("marcas=confianca_baixa;", self.uma("SELECT motivo_interno FROM platform.review_case WHERE onboarding_id = %s", registo))

    def test_o_que_nao_se_le_repete_se(self) -> None:
        registo, dono, papel = self.registar()
        em_branco = documentos.papel([], papel.semente * 10 + 9)
        r = self.enviar(dono, "bi", em_branco)
        self.assertEqual((r["aceite"], r["legivel"], r["estado"]["documentos"]["bi"]), (True, False, "repetir"))
        self.assertEqual(r["estado"]["tentativas"], {"bi": 2})
        r = self.enviar(dono, "bi", papel("bi"))
        self.assertEqual(r["estado"]["documentos"]["bi"], "recebido")
        self.assertEqual(self.avisos(registo), [])

    def test_ao_terceiro_que_nao_se_le_uma_pessoa_ve_o_pedido(self) -> None:
        """KAM-692: ninguem e recusado, e o caso so se abre com os quatro entregues."""
        registo, dono, papel = self.registar()
        for n, restam in enumerate((2, 1, 0)):
            e = self.enviar(dono, "nif", documentos.papel([], papel.semente * 100 + n))["estado"]
            self.assertEqual((e["etapa"], e["tentativas"]), ("documentos", {"nif": restam}))
        casos = "SELECT count(*) FROM platform.review_case WHERE onboarding_id = %s"
        # As tentativas a mais nao gastam o lugar dos outros documentos, que deixavam o registo preso.
        for n in range(3, 6):
            self.assertTrue(self.enviar(dono, "nif", documentos.papel([], papel.semente * 100 + n))["aceite"])
        self.assertEqual(self.enviar(dono, "nif", documentos.papel([], papel.semente * 100 + 6))["motivo"], "chega")
        for tipo in ("alvara", "bi"):
            self.enviar(dono, tipo, papel(tipo))
        self.assertEqual((self.estado(dono)["etapa"], self.uma(casos, registo)), ("documentos", 0))
        r = self.enviar(dono, "banco", papel("banco"))
        self.assertEqual((r["estado"]["etapa"], self.uma(casos, registo)), ("pessoa", 1), r)
        caso = self.caso(registo)
        self.assertIn("marcas=ilegivel;", self.uma("SELECT motivo_interno FROM platform.review_case WHERE id = %s", caso))
        self.assinar_contratos(registo, dono)
        self.assertFalse(esperar_por(lambda: self.aprovado(registo) > 0, 5), "aprovou-se sem ninguem ver")
        self.assertEqual(self.avisos(registo), [])
        self.docs("ana", f"aprovar-caso {caso}", MOTIVO)
        self.ate(dono, "aprovado")

    def test_a_volta_do_lote_apanha_o_ilegivel_que_ficou_por_entregar(self) -> None:
        """KAM-692: o processo morreu entre guardar o ultimo documento e abrir o caso."""
        registo, dono, papel = self.registar()
        for tipo in ("alvara", "bi", "banco"):
            self.enviar(dono, tipo, papel(tipo))
        for n in range(2):
            self.enviar(dono, "nif", documentos.papel([], papel.semente * 100 + n))
        self.cursor().execute(
            "INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, extraido_enc, flags, resultado, versao_regras, custo_micro_usd) "
            "SELECT onboarding_id, tenant_id, doc_tipo, doc_ref || 'x', sha256(doc_ref::bytea), extraido_enc, flags, resultado, versao_regras, 0 "
            "FROM platform.kyc_check WHERE onboarding_id = %s AND doc_tipo = 'nif' LIMIT 1", (registo,))
        self.assertEqual(self.ate(dono, "pessoa")["tentativas"], {"nif": 0})

    def test_a_categoria_decide_se_sozinha_ou_por_uma_pessoa(self) -> None:
        registo, dono, _ = self.registar("bebidas alcoolicas")
        e = self.ate(dono, "recusado")
        self.assertEqual((e["motivo"], e["podeRecorrer"]), ("categoria_nao_permitida", True))
        self.assertTrue(esperar_por(lambda: self.avisos(registo) == [("rejeitado", "categoria_nao_permitida", True)], 15),
                        self.avisos(registo))
        self.assertEqual(self.pedir("POST", "/api/recurso-do-registo", {}, dono)[1], {"aberto": True})
        self.assertIn(self.caso(registo), self.docs("ana", "documentos"))
        self.assertEqual(self.pedir("POST", "/api/recurso-do-registo", {}, dono)[1], {"aberto": False})
        registo, dono, papel = self.registar("artigos de feira")
        self.estado(dono)
        self.assertEqual(self.uma("SELECT tipo FROM platform.review_case WHERE onboarding_id = %s", registo), "categoria")
        for tipo in TIPOS:
            r = self.enviar(dono, tipo, papel(tipo))
        self.assertEqual(r["estado"]["etapa"], "pessoa", r)
        self.docs("ana", f"aprovar-caso {self.caso(registo)}", "vende loica e brinquedos")
        self.ate(dono, "contratos")

    def test_quem_uma_pessoa_recusou_nao_se_aprova_e_um_recurso_ganho_segue(self) -> None:
        # Tudo certo, contratos incluidos, e so falta uma pessoa ver a categoria. Ela recusa.
        registo, dono, papel = self.registar("artigos de feira")
        for tipo in TIPOS:
            self.enviar(dono, tipo, papel(tipo))
        self.assinar_contratos(registo, dono)
        caso = self.caso(registo)
        self.docs("ana", f"recusar-caso {caso}", "vende artigos contrafeitos", aplicar=False)
        # A carencia da decisao: o ciclo da varias voltas com o caso fechado e a recusa por aplicar.
        self.assertFalse(esperar_por(lambda: self.aprovado(registo) > 0, 5), "aprovou quem uma pessoa recusou")
        self.aplicar()
        self.assertTrue(self.ate(dono, "recusado")["podeRecorrer"])
        self.assertTrue(esperar_por(lambda: [(a[0], a[2]) for a in self.avisos(registo)] == [("rejeitado", True)], 15), self.avisos(registo))
        # Volta a abrir o convite com os mesmos dados: e o mesmo registo, e nao um vazio.
        self.preencher(papel.semente, "artigos de feira")
        self.assertEqual(self.uma("SELECT count(*) FROM platform.onboarding_case WHERE nif_hmac = %s", self.do_nif(papel.nif)), 1)
        self.assertEqual(self.pedir("POST", "/api/recurso-do-registo", {}, dono)[1], {"aberto": True})
        self.docs("rui", f"aprovar-caso {caso}", "vi as facturas, sao artigos dele")
        self.ate(dono, "aprovado")
        self.assertEqual(self.aprovado(registo), 1)

    def test_um_recurso_nao_se_perde_se_uma_volta_do_lote_se_meter_no_meio(self) -> None:
        """Entre reabrir o registo e abrir o caso, a volta recusava-o outra vez pela categoria, e o recurso ficava sem efeito."""
        registo, dono, _ = self.registar("bebidas alcoolicas")
        self.ate(dono, "recusado")
        cursor = self.cursor()
        cursor.execute("CREATE FUNCTION public.volta_no_meio() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                       "UPDATE platform.onboarding_case SET fase = 'rejeitado' WHERE id = NEW.onboarding_id; RETURN NEW; END $$")
        self.addCleanup(cursor.execute, "DROP FUNCTION public.volta_no_meio() CASCADE")
        cursor.execute("CREATE TRIGGER volta_no_meio BEFORE INSERT ON platform.review_case FOR EACH ROW EXECUTE FUNCTION public.volta_no_meio()")
        self.assertEqual(self.pedir("POST", "/api/recurso-do-registo", {}, dono)[1], {"aberto": True})
        self.assertEqual(self.estado(dono)["etapa"], "documentos")
        time.sleep(3)
        self.assertEqual(self.estado(dono)["etapa"], "documentos", "uma volta com o caso aberto ja nao o recusa")

    def test_um_recurso_ganho_antes_dos_documentos_volta_a_pedi_los(self) -> None:
        registo, dono, papel = self.registar("bebidas alcoolicas")
        self.ate(dono, "recusado")
        self.pedir("POST", "/api/recurso-do-registo", {}, dono)
        caso = self.caso(registo)
        self.docs("ana", f"recusar-caso {caso}", "vende bebidas sem licenca")
        self.assertTrue(self.ate(dono, "recusado")["podeRecorrer"], "da decisao de uma pessoa tambem se recorre")
        self.assertEqual(self.pedir("POST", "/api/recurso-do-registo", {}, dono)[1], {"aberto": True})
        self.docs("rui", f"aprovar-caso {caso}", "tem licenca de bebidas")
        self.ate(dono, "documentos")
        for tipo in TIPOS:
            r = self.enviar(dono, tipo, papel(tipo))
        self.assertEqual(r["estado"]["etapa"], "contratos", r)
        self.assinar_contratos(registo, dono)
        self.ate(dono, "aprovado")

    def test_o_que_uma_pessoa_viu_e_aprovou_nao_se_volta_a_pedir(self) -> None:
        registo, dono, papel = self.registar()
        for tipo in ("nif", "alvara", "banco"):
            self.enviar(dono, tipo, papel(tipo))
        for n in range(3):
            r = self.enviar(dono, "bi", documentos.papel([], papel.semente * 100 + n))
        self.assertEqual(r["estado"]["etapa"], "pessoa")
        caso = self.caso(registo)
        # Pede dois, e nao so o ultimo.
        self.docs("ana", f"pedir-documento {caso} nif", "o cartao esta cortado")
        self.docs("ana", f"pedir-documento {caso} bi", "a fotografia esta tremida")
        estado = self.ate(dono, "documentos")["documentos"]
        self.assertEqual((estado["nif"], estado["bi"]), ("pedido", "pedido"))
        novo = documentos.Papeis(self.leitor, papel.nif, papel.semente + 1)
        self.assertEqual(self.enviar(dono, "nif", novo("nif"))["estado"]["documentos"]["bi"], "pedido")
        self.assertFalse(self.enviar(dono, "bi", documentos.papel([], papel.semente * 100 + 9))["legivel"])
        # A maquina nao o le, e a pessoa le.
        codigo = 1 if self.uma("SELECT prioridade FROM platform.review_case WHERE id = %s", caso) <= 2 else 0
        self.docs("ana", f"aprovar-caso {caso}", MOTIVO, codigo_certo=codigo)
        if codigo:
            self.docs("rui", f"aprovar-caso {caso}", MOTIVO)
        self.ate(dono, "contratos")
        self.assertEqual(self.enviar(dono, "bi", papel("bi"))["motivo"], "caso")
        self.assinar_contratos(registo, dono)
        self.ate(dono, "aprovado")

    def por_a_fase(self, registo: str, fase: str) -> None:
        """O que a saga escreve (KAM-530), e a operacao ao cancelar. Aqui so se mede o que o dono fica a saber."""
        self.cursor().execute("UPDATE platform.onboarding_case SET fase = %s WHERE id = %s", (fase, registo))

    def aprovar(self, registo: str, dono: str, papel: documentos.Papeis) -> None:
        for tipo in TIPOS:
            self.enviar(dono, tipo, papel(tipo))
        self.assinar_contratos(registo, dono)
        self.ate(dono, "aprovado")

    def ate_ao_aviso(self, registo: str, *esperados: tuple) -> None:
        self.assertTrue(esperar_por(lambda: self.avisos(registo)[-len(esperados):] == list(esperados), 20),
                        f"{self.avisos(registo)}{self.lote.diagnostico()}")

    def test_dias_depois_o_dono_volta_e_ve_o_que_aconteceu(self) -> None:
        """KAM-538: com o NIF e o telefone, noutro navegador, e so o registo dele."""
        registo, dono, papel = self.registar()
        outro, _, papel_do_outro = self.registar("artigos de feira")
        self.aprovar(registo, dono, papel)
        self.assertEqual(self.voltar(papel.nif)[0], registo)
        # A loja criada, e o numero por ligar: um SMS novo, e a pagina diz o passo.
        self.por_a_fase(registo, "provisionando")
        _, sessao = self.voltar(papel.nif)
        self.assertEqual(self.estado(sessao)["etapa"], "aprovado")
        self.por_a_fase(registo, "aguarda_es")
        self.assertEqual(self.estado(sessao)["etapa"], "ligar")
        self.ate_ao_aviso(registo, ("aprovado", None, True), ("ligar_numero", None, True))
        # Na fila da Meta espera vez, e quando ela chega ha outro SMS.
        cursor = self.cursor()
        cursor.execute("INSERT INTO platform.waitlist_entry (onboarding_id, tenant_id, aprovado_em, na_fila_desde) "
                       "SELECT id, tenant_id, now(), now() FROM platform.onboarding_case WHERE id = %s", (registo,))
        self.assertEqual(self.estado(sessao)["etapa"], "vaga")
        cursor.execute("UPDATE platform.waitlist_entry SET estado = 'convidado', convite_hash = decode(repeat('ab', 32), 'hex'), "
                       "convidado_em = clock_timestamp(), convite_expira_em = now() + interval '3 days' WHERE onboarding_id = %s", (registo,))
        self.assertEqual(self.estado(sessao)["etapa"], "ligar")
        self.ate_ao_aviso(registo, ("aprovado", None, True), ("ligar_numero", None, True), ("ligar_numero", None, True))
        # Uma loja suspensa nao se diz aberta.
        self.por_a_fase(registo, "activo")
        self.assertEqual(self.estado(sessao)["etapa"], "aberta")
        cursor.execute("INSERT INTO platform.tenants (id, tipo, nome, estado) "
                       "SELECT tenant_id, 'pme', 'Loja', 'suspenso' FROM platform.onboarding_case WHERE id = %s", (registo,))
        self.assertEqual(self.estado(sessao)["etapa"], "suspensa")
        # Cancelado: ainda o encontra, com um SMS so.
        self.por_a_fase(registo, "cancelado")
        volta, sessao = self.voltar(papel.nif)
        self.assertEqual((volta, self.estado(sessao)["etapa"], self.estado(sessao)["podeRecorrer"]), (registo, "cancelado", False))
        self.ate_ao_aviso(registo, ("ligar_numero", None, True), ("cancelado", None, True))
        time.sleep(3)
        self.assertEqual(len([a for a in self.avisos(registo) if a[0] == "cancelado"]), 1)
        # Quem escreve o NIF dele noutro registo e nao confirma o telefone nao lho esconde.
        self.preencher(papel.semente)
        self.assertEqual(self.voltar(papel.nif)[0], registo)
        # O dono do outro registo entra no dele. A referencia de um nao leva o codigo do outro.
        self.assertEqual(self.voltar(papel_do_outro.nif)[0], outro)
        referencia = self.pedir_volta(papel.nif)["referencia"]
        self.passar_dias(papel_do_outro.nif)
        self.pedir_volta(papel_do_outro.nif)
        _, do_outro = self.codigo_novo(papel_do_outro.nif)
        self.assertEqual(self.pedir("POST", "/api/voltar/codigo", {"referencia": referencia, "codigo": do_outro})[1], {"certo": False})
        # E um NIF sem registo recebe a mesma resposta.
        sem = self.pedir_volta("5999999998")
        self.assertEqual((set(sem), len(sem["referencia"])), ({"referencia"}, len(referencia)))
        codigo, lido, cabecalhos = self.pedir("POST", "/api/voltar/codigo", {"referencia": sem["referencia"], "codigo": "123456"})
        self.assertEqual((codigo, lido, cabecalhos.get("set-cookie")), (200, {"certo": False}, None))

    def test_o_recurso_decidido_diz_se_ao_dono(self) -> None:
        """KAM-538: aceite ou mantido, e enquanto a decisao nao se aplicou continua a espera."""
        registo, dono, papel = self.registar("bebidas alcoolicas")
        self.ate(dono, "recusado")
        self.assertIsNone(self.estado(dono)["recurso"])
        self.pedir("POST", "/api/recurso-do-registo", {}, dono)
        caso = self.caso(registo)
        self.docs("ana", f"recusar-caso {caso}", "vende bebidas sem licenca")
        # Ninguem tinha visto: esta pessoa e a primeira instancia, e do que ela decide ainda se recorre.
        self.ate(dono, "recusado")
        self.assertIsNone(self.estado(dono)["recurso"])
        self.pedir("POST", "/api/recurso-do-registo", {}, dono)
        self.assertEqual(self.estado(dono)["etapa"], "recurso")
        self.docs("rui", f"recusar-caso {caso}", "continua sem licenca", aplicar=False)
        self.assertEqual(self.estado(dono)["etapa"], "recurso", "decidido e por aplicar ainda e uma espera")
        self.aplicar()
        e = self.ate(dono, "recusado")
        self.assertEqual((e["recurso"], e["podeRecorrer"], e["motivo"]), ("mantido", False, "categoria_nao_permitida"))
        self.ate_ao_aviso(registo, ("recurso_decidido", "categoria_nao_permitida", True))
        self.assertEqual(self.voltar(papel.nif)[0], registo)

    def test_sem_fornecedor_a_pagina_chega_e_o_aviso_espera(self) -> None:
        """KAM-538: o SMS em baixo nao muda a decisao, conta-se, e o que ficou velho ja nao sai."""
        registo, dono, papel = self.registar()
        self.aprovar(registo, dono, papel)
        self.ate_ao_aviso(registo, ("aprovado", None, True))
        self.web.parar()
        try:
            self.por_a_fase(registo, "aguarda_es")
            tentou = "SELECT tentativas > 0 FROM platform.onboarding_aviso WHERE onboarding_id = %s AND aviso = %s"
            self.assertTrue(esperar_por(lambda: self.uma(tentou, registo, "ligar_numero") is True, 20), self.lote.diagnostico())
            self.cursor().execute("UPDATE platform.onboarding_aviso SET criado_at = criado_at - interval '2 hours' "
                                  "WHERE onboarding_id = %s", (registo,))
            self.assertTrue(esperar_por(lambda: self.serie("registo_aviso_por_dar_age_seconds") > 3600, 20), self.lote.diagnostico())
            # O dono ligou o numero sem esperar pelo SMS: o aviso ja nao e verdade, e deixa de contar.
            self.por_a_fase(registo, "aguarda_catalogo")
            self.assertTrue(esperar_por(lambda: self.serie("registo_aviso_por_dar_age_seconds") < 3600, 20), "o velho deixa de contar")
            self.por_a_fase(registo, "cancelado")
            self.assertTrue(esperar_por(lambda: self.uma(tentou, registo, "cancelado") is True, 20), self.lote.diagnostico())
            self.assertEqual(self.aprovado(registo), 1, "a decisao nao se reaplica")
        finally:
            type(self).web = node.lancar("services/onboarding-web", "src/server.ts", self.ambiente_do_web, "documentos-web-2", porta=self.p_web)
            self.processos.append(self.web)
            self.esperar_que_responda(self.web, self.p_web)
        self.assertEqual(self.estado(dono)["etapa"], "cancelado")
        self.cursor().execute("UPDATE platform.onboarding_aviso SET tentado_at = now() - interval '2 hours' WHERE onboarding_id = %s", (registo,))
        self.ate_ao_aviso(registo, ("ligar_numero", None, False), ("cancelado", None, True))

    def test_quem_manda_o_sms_escreve_que_saiu(self) -> None:
        """KAM-538: o lote morre depois de pedir e antes de escrever a resposta. A linha ja diz que saiu, e so essa."""
        registo, _, _ = self.registar()
        cursor = self.cursor()
        cursor.execute("INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso, tentativas, tentado_at) "
                       "SELECT id, tenant_id, x, 6, now() + interval '1 day' FROM platform.onboarding_case, "
                       "unnest(ARRAY['aprovado', 'ligar_numero']) x WHERE id = %s RETURNING id::text", (registo,))
        alvo = self.uma("SELECT id::text FROM platform.onboarding_aviso WHERE onboarding_id = %s AND aviso = 'aprovado'", registo)
        pedido = urllib.request.Request(f"http://127.0.0.1:{self.p_web}/interno/aviso-do-registo", method="POST",
                                        data=json.dumps({"id": alvo, "onboarding_id": registo, "aviso": "aprovado", "motivo": None}).encode(),
                                        headers={"content-type": "application/json", "x-kamba-interno": self.credencial})
        with urllib.request.urlopen(pedido, timeout=20) as r:
            self.assertEqual(r.status, 200)
        self.assertEqual(sorted(self.avisos(registo)), [("aprovado", None, True), ("ligar_numero", None, False)])

    # ------------------------------------------------------------------ o numero da loja (KAM-550)

    @contextlib.contextmanager
    def com_o_guia(self):
        """O `onboarding-web` com a pagina de ligar o numero. No lugar do `gwy-canais` fica o que ele deixa na base: o canal, por activar."""
        ensaio, credencial = self, secrets.token_urlsafe(32)

        class Canais(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                pedido = json.loads(self.rfile.read(int(self.headers["content-length"])))
                certo = (self.path, self.headers["x-kamba-interno"]) == ("/internal/channels", credencial)
                if certo:
                    with contextlib.closing(ligacao.ligar("admin")) as propria:
                        cursor = propria.cursor()
                        canal = (pedido["tenant_id"], pedido["phone_number_id"], pedido["waba_id"])
                        cursor.execute("UPDATE platform.tenant_channels SET estado = 'pendente' "
                                       "WHERE tenant_id = %s AND phone_number_id = %s AND waba_id = %s RETURNING id", canal)
                        if cursor.fetchone() is None:
                            cursor.execute("INSERT INTO platform.tenant_channels (tenant_id, phone_number_id, waba_id, token_ref, channel_mode, estado, vertical) "
                                           "VALUES (%s, %s, %s, 'ensaio', 'coexistencia', 'pendente', 'vendedor')", canal)
                        propria.commit()
                self.send_response(201 if certo else 401)
                self.send_header("content-length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        canais = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Canais)
        threading.Thread(target=canais.serve_forever, daemon=True).start()
        do_guia = {
            "KAMBA_LIGAR_NUMERO": "ligada", "KAMBA_META_APP_ID": "1", "KAMBA_META_ES_CONFIG_ID": "ensaio",
            "ONBOARDING_ORIGEM": "https://ensaio.invalid", "ONBOARDING_GWY_INTERNO_URL": f"http://127.0.0.1:{canais.server_address[1]}",
            "KAMBA_SECRET_GWY_CANAIS_TOKEN": credencial,
        }

        def trocar_o_web(env: dict, nome: str) -> None:
            ensaio.web.parar()
            type(ensaio).web = node.lancar("services/onboarding-web", "src/server.ts", env, nome, porta=ensaio.p_web)
            ensaio.processos.append(ensaio.web)
            ensaio.esperar_que_responda(ensaio.web, ensaio.p_web)

        try:
            trocar_o_web(self.ambiente_do_web | do_guia, "documentos-web-guia")
            yield
        finally:
            canais.shutdown()
            canais.server_close()
            trocar_o_web(self.ambiente_do_web, "documentos-web-sem-guia")

    def ligar_o_numero(self, registo: str, dono: str, numero: str) -> None:
        """O dono carrega em «Ligar» e acaba a janela da Meta. Que o numero e o dele diz-o a Meta (KAM-541), e aqui o ensaio."""
        self.assertEqual(self.pedir("POST", "/api/es/iniciar", {}, dono)[1].get("desfecho"), "popup", self.web.diagnostico())
        codigo, lido, _ = self.pedir("POST", "/api/es/concluir", {"code": "ensaio", "waba_id": f"W{numero}", "phone_number_id": numero}, dono)
        self.assertEqual((codigo, lido.get("estado")), (200, "subscrito"), f"{lido}{self.web.diagnostico()}")
        self.cursor().execute("UPDATE platform.onboarding_guia SET numero_confirmado = true WHERE onboarding_id = %s", (registo,))

    def passar_horas(self, registo: str, horas: int) -> None:
        """So o relogio anda: as horas da ligacao e do prazo vao para tras, e nenhum estado muda."""
        def uma_so(cursor) -> None:
            cursor.execute("UPDATE platform.onboarding_guia SET iniciado_at = iniciado_at - make_interval(hours => %s), "
                           "numero_ligado_at = numero_ligado_at - make_interval(hours => %s) WHERE onboarding_id = %s", (horas, horas, registo))
            cursor.execute("UPDATE platform.channel_coexistence x SET iniciado_em = x.iniciado_em - make_interval(hours => %s), "
                           "prazo_em = x.prazo_em - make_interval(hours => %s) FROM platform.onboarding_case c "
                           "WHERE c.tenant_id = x.tenant_id AND c.id = %s", (horas, horas, registo))

        with contextlib.closing(ligacao.ligar("admin")) as propria:
            uma_so(propria.cursor())
            propria.commit()

    def guia(self, registo: str) -> tuple:
        return tuple(self.uma("SELECT estado, motivo FROM platform.onboarding_guia WHERE onboarding_id = %s", registo))

    def test_o_dono_sabe_por_sms_como_vai_a_ligacao_do_numero(self) -> None:
        """KAM-550: do convite da lista ao numero que cai, com o guia mudado so pela pagina e pela volta do lote (KAM-543)."""
        registo, dono, papel = self.registar()
        self.aprovar(registo, dono, papel)
        self.ate_ao_aviso(registo, ("aprovado", None, True))
        cursor = self.cursor()
        cursor.execute("INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', 'Loja', 'onboarding' "
                       "FROM platform.onboarding_case WHERE id = %s", (registo,))
        vagas = self.uma("SELECT es_max_por_7d FROM platform.onboarding_capacity")
        self.addCleanup(lambda: self.cursor().execute("UPDATE platform.onboarding_capacity SET es_max_por_7d = %s", (vagas,)))
        cursor.execute("UPDATE platform.onboarding_capacity SET es_max_por_7d = 0")
        self.por_a_fase(registo, "aguarda_es")
        self.ate_ao_aviso(registo, ("aprovado", None, True), ("ligar_numero", None, True))
        esperados = self.avisos(registo)
        antes = len(esperados)

        def so_mais_um(aviso: str) -> None:
            """O SMS sai, e tres voltas depois continua a ser um."""
            esperados.append((aviso, None, True))
            self.ate_ao_aviso(registo, *esperados)
            time.sleep(3)
            self.assertEqual(self.avisos(registo), esperados)
            enviados = self.web.registo.read_text(encoding="utf-8").count("aviso_do_registo_enviado")
            self.assertEqual(enviados, len(esperados) - antes, "um SMS por aviso, contado em quem o manda")

        with self.com_o_guia():
            self.assertEqual(self.pedir("POST", "/api/es/preflight", {
                "versao_da_app": "2.24.17", "app_aberta_recentemente": True, "numero_em_whatsapp_pessoal": False,
                "cartao_internacional": True, "dono_presente": True}, dono)[1].get("pode_abrir"), True, self.web.diagnostico())
            # Sem vaga na Meta fica na lista, e quem o convida e a volta do lote.
            self.assertEqual(self.pedir("POST", "/api/es/iniciar", {}, dono)[1].get("desfecho"), "lista_espera", self.web.diagnostico())
            self.assertEqual(self.estado(dono)["etapa"], "vaga")
            cursor.execute("UPDATE platform.onboarding_capacity SET es_max_por_7d = 1000")
            so_mais_um("ligar_numero")

            numero = f"10{secrets.randbelow(10**12):012d}"
            self.ligar_o_numero(registo, dono, numero)
            self.por_a_fase(registo, "aguarda_catalogo")  # a saga, logo que ha canal
            self.assertTrue(esperar_por(lambda: self.guia(registo) == ("a_sincronizar", None), 20), self.lote.diagnostico())
            self.passar_horas(registo, 11)
            time.sleep(3)
            self.assertEqual(self.avisos(registo), esperados, "as 11 horas ainda nao se diz nada")
            self.passar_horas(registo, 1)
            so_mais_um("sincronizacao_lembrete")
            # Ninguem aceitou os pedidos: o ensaio nao tem o token da loja, e nada vai a Meta.
            self.passar_horas(registo, 12)
            so_mais_um("sincronizacao_falhou")
            self.assertEqual(self.guia(registo), ("falhado", "sincronizacao_vencida"))
            self.assertEqual(self.estado(dono)["etapa"], "ligar", "a pagina para onde o SMS o manda deixa-o ligar outra vez")

            # Liga outra vez, e agora a Meta avisa que o numero caiu: o canal e o `worker-canal` que o muda.
            self.ligar_o_numero(registo, dono, numero)
            self.assertTrue(esperar_por(lambda: self.guia(registo) == ("a_sincronizar", None), 20), self.lote.diagnostico())
            cursor.execute("UPDATE platform.tenant_channels SET estado = 'desligado' WHERE phone_number_id = %s", (numero,))
            so_mais_um("reconectar")
            self.assertEqual(self.guia(registo), ("desligado", None))

            # Ligado de novo, nada mais ha a dizer.
            self.ligar_o_numero(registo, dono, numero)
            time.sleep(3)
            self.assertEqual(self.avisos(registo), esperados)

    def test_dois_extractos_do_mesmo_banco_nao_sao_o_mesmo_documento(self) -> None:
        def marcas(registo: str) -> list[str]:
            return self.uma("SELECT flags FROM platform.kyc_check WHERE onboarding_id = %s", registo)

        (r1, d1, p1), (r2, d2, p2), (r3, d3, _) = (self.registar() for _ in range(3))
        extractos = [documentos.digital(["EXTRACTO DE CONTA", f"TITULAR: DONO {p.semente}"], p.semente) for p in (p1, p2)]
        for dono, ficheiro in ((d1, extractos[0]), (d2, extractos[1]), (d3, extractos[0])):
            self.assertTrue(self.enviar(dono, "banco", ficheiro)["aceite"])
        self.assertNotIn("imagem_reutilizada", marcas(r1) + marcas(r2))
        self.assertIn("imagem_reutilizada", marcas(r3), "o mesmo ficheiro, noutro registo")

    def nascer(self, cursor) -> None:
        """O que a saga faz em `staging` com o cofre das lojas configurado: a loja, o passo dela e a fase, ainda sem o contacto do dono. A conta da-a o lote."""
        cursor.execute("INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', 'Loja da medicao', 'onboarding' "
                       "FROM platform.onboarding_case WHERE nome_negocio LIKE 'Medicao KAM-531 certo %%'")
        cursor.execute("INSERT INTO platform.provisioning_step (onboarding_id, tenant_id, step, status, attempt) SELECT id, tenant_id, "
                       "'tenant_e_caso', 'concluido', 1 FROM platform.onboarding_case WHERE nome_negocio LIKE 'Medicao KAM-531 certo %%'")
        cursor.execute("UPDATE platform.onboarding_case SET fase = 'aguarda_es' WHERE nome_negocio LIKE 'Medicao KAM-531 certo %%'")

    def desfazer(self, cursor) -> None:
        """O que a compensacao faz a loja cancelada."""
        caso = "IN (SELECT tenant_id FROM platform.onboarding_case WHERE nome_negocio LIKE 'Medicao KAM-531 certo %%')"
        cursor.execute(f"UPDATE platform.payment_accounts SET estado = 'revogado' WHERE tenant_id {caso}")
        cursor.execute(f"UPDATE platform.provisioning_step SET status = 'compensado' WHERE tenant_id {caso}")

    def test_a_medicao_de_staging_passa_com_as_duas_pessoas(self) -> None:
        """O texto que corre em `staging` (`registo-da-loja --com-pessoa`), contra estes processos. A consola e a verdadeira.

        A saga nao corre aqui: a loja nasce e desfaz-se pelas maos do ensaio, e a conta para receber da-a o lote (KAM-595)."""
        cursor = self.cursor()
        factories.publicar_versoes_de_ensaio(cursor)
        self.com_a_chave_dos_contactos()
        loja = factories.tenant(cursor)
        factories.canal(cursor, loja)
        with mock.patch.object(jornada, "TENANT", loja):
            texto = registo_da_loja.guiao("staging", [sys.executable, str(KUBECTL_FALSO)], {
                **valores.Configuracao(REPO).valores, **{n: os.environ[n] for n in ("POSTGRES_USER", "KAMBA_DB_NAME")}}, com_pessoa=True)
        for constante, aqui in (("SOSSEGO", 1), ("ESPERA_DO_LOTE", 40), ("ESPERA_DA_PESSOA", 40), ("ESPERA_DA_SAGA", 20)):
            texto, trocas = re.subn(rf"^{constante} = \d+$", f"{constante} = {aqui}", texto, flags=re.M)
            self.assertEqual(trocas, 1, constante)
        estado = {"contentor": os.environ["KAMBA_GATE_CONTENTOR"], "registos": {"onboarding-web": str(self.web.registo)},
                  "servicos": {"onboarding-web": self.ambiente_do_web, "onboarding-lote": self.ambiente_do_lote | {
                      # O processo do ensaio corre sem os SMS ao dono: so a medicao os da, na volta que pede (KAM-552).
                      n: self.ambiente_do_web[n] for n in ("KAMBA_AVISOS_POR_SMS", "KAMBA_SECRET_KEK_CONTACTO_DONO", "KAMBA_SECRET_PEPPER_SMS_DESTINO")}}}
        ordens = {"pedir-documento": ("ana",), "aprovar-caso": ("ana", "rui")}
        saida, recusas = [], iter(("ana", "rui"))
        with tempfile.TemporaryFile("w+") as erros, subprocess.Popen(
            [sys.executable, "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=erros, text=True,
            env={**os.environ, "PYTHONUNBUFFERED": "1", "KAMBA_PILHA_DA_LOJA": json.dumps(estado)}) as guiao:
            relogio = threading.Timer(400, guiao.kill)
            relogio.start()
            guiao.stdin.write(texto)
            guiao.stdin.close()
            for linha in guiao.stdout:
                saida.append(linha)
                if '"passo": "certo: aviso falta_aceitar' in linha or '"passo": "a loja nasceu com a conta para receber, vazia"' in linha:
                    # Em `staging` espera-se que o telefone volte a poder receber um codigo.
                    cursor.execute("DELETE FROM platform.onboarding_contador")
                if '"passo": "certo: aviso aprovado' in linha:
                    self.nascer(cursor)
                if '"passo": "certo: fase cancelado"' in linha:
                    self.desfazer(cursor)
                if linha.startswith(">>> "):
                    ordem = linha.split(":  ")[1].strip()
                    pessoas = ordens.get(ordem.split()[0]) or (next(recusas),)
                    for i, pessoa in enumerate(pessoas, 1):
                        self.docs(pessoa, ordem, "medicao com papeis inventados", codigo_certo=int(i < len(pessoas)))
            relogio.cancel()
            codigo = guiao.wait()
            erros.seek(0)
            self.assertEqual(codigo, 0, "".join(saida[-12:]) + erros.read()[-2000:] + self.com.diagnostico() + self.lote.diagnostico() + self.web.diagnostico())
        passos = {p["passo"]: p for p in map(json.loads, (x for x in saida if x.startswith("{")))}
        for passo in ("o antivirus recusa o EICAR", "aprovou-se sozinho, uma vez", "duvidoso: aviso pedir_info, pelo fornecedor falso",
                      "recusado: aviso recurso_decidido, pelo fornecedor falso", "ilegivel: aviso abandonado, pelo fornecedor falso",
                      "a loja nasceu com a conta para receber, vazia", "a faixa em /painel/canal", "o dono liga o dinheiro na loja",
                      "com o dinheiro ligado, sem faixa em /painel/encomendas", "falta o ponto de levantamento, em /painel/canal",
                      "um codigo errado nao muda a conta", "o codigo certo muda a conta",
                      "o SMS de um pedido a espera vai para o numero novo", "a limpeza", "a conta da loja desfeita revogou-se"):
            self.assertTrue(passos[passo]["ok"], passo)
        self.assertEqual({p for p in passos if passos[p].get("fase_escrita_a_mao")},
                         {"certo: fase activo", "certo: fase aguarda_es", "certo: fase cancelado", "ilegivel: fase abandonado"})
        # Nada fica vivo, nem a espera de ninguem.
        self.assertEqual(self.uma("SELECT count(*) FROM platform.onboarding_case c WHERE c.nome_negocio LIKE 'Medicao KAM-531 %%' AND ("
                                  "c.fase NOT IN ('cancelado', 'abandonado', 'rejeitado') OR EXISTS (SELECT 1 FROM platform.review_case r "
                                  "WHERE r.onboarding_id = c.id AND r.estado NOT IN ('decidido', 'decidido_final')))"), 0)

    def test_quem_parou_a_meio_abandona_se_e_quem_espera_por_nos_nao(self) -> None:
        parado, dono, papel = self.registar()
        self.enviar(dono, "bi", papel("bi"))
        a_espera, dono, papel = self.registar("artigos de feira")
        self.enviar(dono, "bi", papel("bi"))
        cursor = self.cursor()
        cursor.execute("SET session_replication_role = replica")
        for registo in (parado, a_espera):
            cursor.execute("UPDATE platform.onboarding_case SET fase_at = now() - interval '31 days' WHERE id = %s", (registo,))
            cursor.execute("UPDATE platform.kyc_check SET criado_at = now() - interval '31 days' WHERE onboarding_id = %s", (registo,))
        cursor.execute("SET session_replication_role = origin")
        fase = "SELECT fase FROM platform.onboarding_case WHERE id = %s"
        self.assertTrue(esperar_por(lambda: self.uma(fase, parado) == "abandonado", 15), self.lote.diagnostico())
        self.assertEqual(self.uma(fase, a_espera), "kyc_pendente")
        self.ate_ao_aviso(parado, ("abandonado", None, True))

    def test_o_que_ataca_nao_entra_e_nao_para_os_outros(self) -> None:
        registo, dono, papel = self.registar()
        bomba = b"%PDF-1.4\n" + b"1 0 obj<</Type/Catalog/Pages 1 0 R/Kids[1 0 R]/Count 999999999>>endobj\n" * 2000
        for ficheiro, motivo in (
            (b"MZ" + bytes(400), "formato"), (bomba, "formato"), (papel("bi") + documentos.EICAR, "antivirus"),
            (documentos.papel(["NOME: A"], 1, "PDF", paginas=4), "paginas"),
        ):
            with self.subTest(motivo=motivo):
                self.assertEqual(self.enviar(dono, "bi", ficheiro), {"aceite": False, "motivo": motivo})
        # Um ficheiro acima do limite: a resposta, ou a ligacao fechada a meio do envio. A pagina mede-o antes de enviar.
        with contextlib.suppress(OSError):
            self.assertEqual(self.enviar(dono, "bi", b"\xff\xd8\xff" + bytes(8 * 1024 * 1024))["motivo"], "tamanho")
        self.antivirus.ligado = False
        self.assertEqual(self.enviar(dono, "bi", papel("bi")), {"aceite": False, "motivo": "mais_tarde"})
        self.assertEqual(self.uma("SELECT count(*) FROM platform.kyc_check WHERE onboarding_id = %s", registo), 0)
        # Ao dono diz-se «mais tarde»; a nos, qual dos tres falhou.
        linhas = [json.loads(x) for x in self.lote.registo.read_text(encoding="utf-8").splitlines() if '"documento_por_receber"' in x]
        self.assertEqual([(x["error_code"], x["latency_ms"] >= 0) for x in linhas], [("AntivirusIndisponivelError", True)])
        # O incidente de 2026-12-28: a porta fechada, enquanto o antivirus nao arranca. Nao entra, nao passa por limpo, e o
        # mesmo `onboarding-lote` volta a receber quando ele abrir.
        porta = self.antivirus.parar()
        try:
            self.assertEqual(self.enviar(dono, "bi", papel("bi")), {"aceite": False, "motivo": "mais_tarde"})
            self.assertEqual(self.uma("SELECT count(*) FROM platform.kyc_check WHERE onboarding_id = %s", registo), 0)
        finally:
            type(self).antivirus = documentos.Antivirus(porta)
        self.assertTrue(self.enviar(dono, "bi", papel("bi"))["legivel"])

    def test_dois_donos_ao_mesmo_tempo_e_ninguem_ve_o_do_outro(self) -> None:
        um, outro = self.registar(), self.registar()
        # Dois donos juntos, e cada um com um ficheiro de cada vez: um registo so ocupa um lugar.
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            for tipo in ("nif", "bi"):
                feitos = list(fios.map(lambda x, t=tipo: self.enviar(x[1], t, x[2](t)), (um, outro)))
                self.assertTrue(all(r["aceite"] and r["legivel"] for r in feitos), feitos)
        for registo, dono, _ in (um, outro):
            self.assertEqual(self.uma("SELECT count(*) FROM platform.kyc_check WHERE onboarding_id = %s", registo), 2)
            self.assertEqual(self.estado(dono)["documentos"], {"nif": "recebido", "bi": "recebido", "alvara": "em_falta", "banco": "em_falta"})
        for metodo, caminho in (("GET", "/entrar/documentos"), ("GET", "/api/documentos"), ("POST", "/api/documentos/bi"),
                                ("POST", "/api/recurso-do-registo")):
            for cookie in (None, um[1][:-3] + "AAA", um[1].replace("=", "=x", 1)):
                self.assertEqual(self.pedir(metodo, caminho, b"" if metodo == "POST" else None, cookie)[0], 403, caminho)
        # O pedido nao tem onde dizer outro registo: o que se escrever a mais nao se le.
        self.assertEqual(self.pedir("GET", f"/api/documentos?id={outro[0]}", dono=um[1])[1], self.estado(um[1]))
        # E o aviso do lote nao se pede de fora.
        self.assertEqual(self.pedir("POST", "/interno/aviso-do-registo", {"id": um[0], "onboarding_id": um[0], "aviso": "aprovado"})[0], 401)

    def test_os_documentos_de_um_registo_morto_apagam_se(self) -> None:
        registo, dono, papel = self.registar()
        self.enviar(dono, "bi", papel("bi"))
        chave = self.uma("SELECT doc_ref FROM platform.kyc_check WHERE onboarding_id = %s", registo)
        self.assertTrue(any(chave in o for o in self.armazem.objectos))
        cursor = self.cursor()
        cursor.execute("SET session_replication_role = replica")  # o gatilho escreve a hora com a fase, e nao a deixa mudar
        cursor.execute("UPDATE platform.onboarding_case SET fase = 'abandonado', fase_at = now() - interval '31 days' "
                       "WHERE id = %s", (registo,))
        cursor.execute("SET session_replication_role = origin")
        self.assertTrue(esperar_por(lambda: not any(chave in o for o in self.armazem.objectos), 20), self.lote.diagnostico())
        self.assertTrue(esperar_por(lambda: self.uma(
            "SELECT extraido_enc IS NULL FROM platform.kyc_check WHERE onboarding_id = %s", registo), 10))

    def serie(self, nome: str) -> float:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.p_lote}/metrics", timeout=10) as r:
            m = re.search(rf"(?m)^{nome} ([0-9.e+-]+)$", r.read().decode())
        return float(m[1]) if m else -1.0

    def test_as_series_do_alerta_existem(self) -> None:
        def ler() -> str:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.p_lote}/metrics", timeout=10) as r:
                return r.read().decode()

        self.assertTrue(esperar_por(lambda: "antivirus_assinaturas_age_seconds" in ler(), 20), self.lote.diagnostico())
        texto = ler()
        self.assertIn("\nregisto_documentos_ligado 1\n", texto)
        # Todas as que as regras do Prometheus usam, lidas das regras: uma serie que ninguem expoe e um alerta que nao toca.
        regras = (REPO / "infra/compose/prometheus/regras/kamba.yml").read_text(encoding="utf-8")
        series = set(re.findall(r"\b(?:registo|antivirus)_[a-z_]+_age_seconds\b", regras))
        self.assertEqual(len(series), 4, series)
        for serie in series:
            self.assertRegex(texto, rf"(?m)^{serie} [0-9.e+-]+$")

    # ------------------------------------------------------------------ depois de trocar de numero (KAM-545)

    @staticmethod
    def do_codigo(referencia: str, guardado: str) -> str:
        """O codigo de seis digitos com este HMAC: nao ha telefone."""
        chave, texto = base64.b64decode(PEPPER), f"kamba/onboarding/otp/v1\0{referencia}\0"
        return next(c for c in (f"{n:06d}" for n in range(10**6))
                    if hmac.new(chave, (texto + c).encode(), "sha256").hexdigest() == guardado)

    @staticmethod
    def do_telefone(numero: str) -> str:
        return hmac.new(base64.b64decode(PEPPER), b"kamba/onboarding/telefone/v1\0" + numero.encode(), "sha256").hexdigest()

    def sem_codigos(self) -> None:
        cursor = self.cursor()
        cursor.execute("DELETE FROM platform.onboarding_otp")
        cursor.execute("DELETE FROM platform.onboarding_contador")

    def para_onde_foi(self) -> list[str]:
        """Os telefones que receberam um codigo, pelo HMAC: e a contagem de envios do proprio `Otp`."""
        cursor = self.cursor()
        cursor.execute("SELECT chave FROM platform.onboarding_contador WHERE chave LIKE 'otp:envios:%'")
        return sorted(chave.removeprefix("otp:envios:") for (chave,) in cursor.fetchall())

    def entrar_no_painel(self, numero: str) -> tuple[str | None, list[str]]:
        """O dono escreve o numero em `/painel`, noutro navegador. `(a sessao, quem recebeu o codigo)`."""
        self.sem_codigos()
        codigo, lido, _ = self.pedir("POST", "/painel/codigo", {"telefone": numero})
        self.assertEqual((codigo, list(lido)), (200, ["referencia"]), self.web.diagnostico())
        # O SMS sai depois da resposta. Quem nao tem loja tambem espera, para se ver que nao sai nada.
        esperar_por(lambda: self.uma("SELECT count(*) FROM platform.onboarding_otp WHERE usado_at IS NULL") == 1, 3)
        guardado = self.uma("SELECT onboarding_id::text, codigo_hmac FROM platform.onboarding_otp WHERE usado_at IS NULL")
        if guardado is None:
            return None, self.para_onde_foi()
        codigo, _, cabecalhos = self.pedir("POST", "/painel/verificar", {"referencia": lido["referencia"], "codigo": self.do_codigo(*guardado)})
        self.assertEqual(codigo, 200, self.web.diagnostico())
        return cabecalhos["set-cookie"].split(";")[0], self.para_onde_foi()

    def troca(self, sessao: str) -> int:
        """O que o painel responde a esta sessao: 200 se vale, 401 se acabou."""
        return self.pedir("GET", "/painel/telefone", dono=sessao)[0]

    def loja_aberta(self) -> tuple[str, str, str, str]:
        """`(registo, sessao do registo, NIF, numero)` de uma loja aberta."""
        registo, dono, papel = self.registar()
        self.cursor().execute("INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', 'Loja', 'onboarding' "
                              "FROM platform.onboarding_case WHERE id = %s", (registo,))
        self.por_a_fase(registo, "activo")
        return registo, dono, papel.nif, f"+2449{papel.semente:08d}"

    def ligar_sms(self, registo: str, sessao: str, numero: str) -> None:
        self.sem_codigos()
        self.assertEqual(self.pedir("POST", "/painel/avisos", {"telefone": numero}, sessao)[0], 200, self.web.diagnostico())
        tenant, guardado = self.uma("SELECT c.tenant_id::text, encode(c.confirmacao_hash, 'hex') FROM platform.owner_contacts c "
                                    "JOIN platform.onboarding_case o ON o.tenant_id = c.tenant_id WHERE o.id = %s", registo)
        codigo = self.do_codigo(f"sms:{tenant}", guardado)
        self.assertEqual(self.pedir("POST", "/painel/avisos/confirmar", {"codigo": codigo}, sessao)[0], 200, self.web.diagnostico())

    def com_a_chave_dos_contactos(self) -> None:
        """A versao da chave com que o processo procura contactos: em instalacao, poe-na o `onboarding-provisionamento`."""
        self.cursor().execute("INSERT INTO platform.hmac_key_versions (kid, estado) SELECT 'k-entrada', 'actual' "
                              "WHERE NOT EXISTS (SELECT 1 FROM platform.hmac_key_versions WHERE estado = 'actual')")

    def pedir_troca(self, sessao: str, novo: str) -> None:
        self.sem_codigos()
        self.com_a_chave_dos_contactos()
        self.assertEqual(self.pedir("POST", "/painel/telefone", {"telefone": novo}, sessao)[0], 200, self.web.diagnostico())
        codigo = self.do_codigo(*self.uma("SELECT desafio_chave, desafio_hmac FROM platform.owner_phone_changes "
                                          "WHERE telefone_hmac = %s AND estado = 'pedida'", self.do_telefone(novo)))
        r = self.pedir("POST", "/painel/telefone/verificar", {"telefone": novo, "codigo": codigo}, sessao)
        self.assertEqual((r[0], r[1].get("estado")), (200, "pendente"), self.web.diagnostico())

    def passar_72_horas(self, novo: str) -> None:
        self.cursor().execute("UPDATE platform.owner_phone_changes SET prazo = now() - interval '1 second' "
                              "WHERE telefone_hmac = %s AND estado = 'pendente'", (self.do_telefone(novo),))

    def test_depois_da_troca_so_o_numero_novo_entra(self) -> None:
        """KAM-545: o codigo de entrada segue o dono, e nao o telefone do registo."""
        registo, do_registo, nif, antigo = self.loja_aberta()
        novo = f"+2449{secrets.randbelow(10**7) + 5 * 10**7:08d}"
        quem_pede, _ = self.entrar_no_painel(antigo)
        outro_aparelho, _ = self.entrar_no_painel(antigo)
        self.ligar_sms(registo, quem_pede, antigo)
        self.pedir_troca(quem_pede, novo)
        # O dono sabe pelo numero que ainda e o dele: sem este aviso, quem tivesse a sessao roubada esperava em silencio.
        self.assertIn("painel_troca_aviso_enviado", self.web.diagnostico())
        # KAM-551: outro aparelho do dono ve a troca, e o estado continua a ser JSON para quem nao pede a pagina.
        self.assertEqual(self.pedir("GET", "/painel/telefone", dono=outro_aparelho)[1]["troca"]["estado"], "pendente")
        # Enquanto espera, nada muda: o antigo entra, e o novo nao.
        self.assertEqual(self.entrar_no_painel(antigo)[1], [self.do_telefone(antigo)])
        self.assertEqual(self.entrar_no_painel(novo), (None, []))
        self.assertEqual([self.troca(s) for s in (quem_pede, outro_aparelho)], [200, 200])
        self.passar_72_horas(novo)
        dos_sms = ("FROM platform.owner_contacts c JOIN platform.onboarding_case o ON o.tenant_id = c.tenant_id "
                   "WHERE o.id = %s AND c.canal = 'sms'")
        guardado, provado = self.uma(f"SELECT c.endereco_enc, c.verificado_at {dos_sms}", registo)
        # KAM-551: quem conclui escreve o numero novo, e com outro a troca nao se faz.
        self.assertEqual(self.pedir("POST", "/painel/telefone/concluir", {"telefone": antigo}, quem_pede)[:2], (409, {"erro": "novo"}))
        self.assertEqual(self.pedir("POST", "/painel/telefone/concluir", {"telefone": novo}, quem_pede)[1], {"estado": "feita"}, self.web.diagnostico())
        # KAM-552: os SMS passam ja na troca. A seguir repoe-se o que la estava, como se a passagem tivesse falhado:
        # a entrada do dono tem de a repetir, e e isso que o ultimo subTest confere.
        self.assertNotEqual(self.uma(f"SELECT c.endereco_enc {dos_sms}", registo), guardado)
        self.cursor().execute("UPDATE platform.owner_contacts SET endereco_enc = %s, verificado_at = %s WHERE canal = 'sms' "
                              "AND tenant_id = (SELECT tenant_id FROM platform.onboarding_case WHERE id = %s)", (guardado, provado, registo))
        # Feita, e ao contrario, pelos tres caminhos.
        with self.subTest("painel, numero antigo"):
            self.assertEqual(self.entrar_no_painel(antigo), (None, []))
        with self.subTest("painel, numero novo"):
            sessao, foi_para = self.entrar_no_painel(novo)
            self.assertEqual(foi_para, [self.do_telefone(novo)])
            self.assertEqual(self.troca(sessao), 200)
        with self.subTest("voltar, com o NIF"):
            volta, de_volta = self.voltar(nif)
            self.assertEqual((volta, self.para_onde_foi()), (registo, [self.do_telefone(novo)]))
        with self.subTest("os contratos"):
            self.assinar_contratos(registo, de_volta)
            self.assertEqual(self.para_onde_foi(), [self.do_telefone(novo)])
        with self.subTest("ligar"):
            self.por_a_fase(registo, "aguarda_es")
            self.sem_codigos()
            self.assertEqual(self.pedir("GET", "/painel/ligar", dono=sessao)[0], 200)
            esperar_por(lambda: self.para_onde_foi() != [], 5)
            self.assertEqual(self.para_onde_foi(), [self.do_telefone(novo)])
            self.por_a_fase(registo, "activo")
        with self.subTest("os SMS da loja (KAM-552)"):
            pagina = self.pedir("GET", "/painel/avisos", dono=sessao)[1].decode()
            self.assertIn("Os avisos por SMS estão ligados.", pagina)
            self.assertIn(f"••• ••• {novo[-3:]}", pagina)
        with self.subTest("as sessoes de antes"):
            self.assertEqual([self.troca(s) for s in (quem_pede, outro_aparelho)], [401, 401])
            self.assertEqual([self.troca(sessao), self.pedir("GET", "/api/documentos", dono=de_volta)[0]], [200, 200])
            self.assertEqual(self.pedir("GET", "/api/documentos", dono=do_registo)[0], 403)
            self.assertEqual(self.pedir("GET", "/painel/entrar", dono=do_registo)[0], 401)

    # ------------------------------------------------------------------ sem o telemovel antigo (KAM-556)

    def ver_o_bilhete(self, pessoa: str, documento: str) -> bytes:
        [chave] = re.findall(r"/entrar/documento#([A-Za-z0-9_-]{43})", self.docs(pessoa, f"abrir {documento}", aplicar=False))
        codigo, lido, _ = self.pedir("POST", "/api/documento-aberto", {"chave": chave})
        self.assertEqual(codigo, 200, self.lote.diagnostico())
        return lido

    def recuperar(self, metades: list[str], numero: str, rede: str = "10.0.0.8", **campos) -> tuple[int, dict]:
        return self.pedir("POST", "/api/recuperar", {"metade_1": metades[0], "metade_2": metades[-1], "telefone": numero, **campos},
                          rede=rede)[:2]

    def test_o_dono_sem_o_telemovel_volta_a_entrar(self) -> None:
        """Da consola a entrada com o numero novo: duas pessoas, o bilhete guardado, as 72 horas e o aviso ao antigo."""
        registo, dono, papel = self.registar()
        self.enviar(dono, "bi", papel("bi"))
        self.cursor().execute("INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', 'Loja', 'onboarding' "
                              "FROM platform.onboarding_case WHERE id = %s", (registo,))
        self.por_a_fase(registo, "activo")
        loja = self.uma("SELECT tenant_id::text FROM platform.onboarding_case WHERE id = %s", registo)
        bilhete = self.uma("SELECT id::text FROM platform.kyc_check WHERE onboarding_id = %s AND doc_tipo = 'bi'", registo)
        antigo, novo = f"+2449{papel.semente:08d}", f"+2449{secrets.randbelow(10**7) + 6 * 10**7:08d}"
        ladrao, _ = self.entrar_no_painel(antigo)
        # Enquanto ninguem abre o pedido, o bilhete de uma loja aberta nao se ve.
        self.docs("ana", f"abrir {bilhete}", codigo_certo=1, aplicar=False)
        self.docs("ana", f"abrir-recuperacao {loja}", "perdeu o telemovel na viagem", aplicar=False)
        pedido = self.uma("SELECT recovery_id::text FROM platform.owner_recovery WHERE tenant_id = %s", loja)
        metades = []
        for pessoa in ("ana", "rui"):
            self.docs(pessoa, f"confirmar-dono {pedido}", "presencial", "trouxe o bilhete original", codigo_certo=1, aplicar=False)
            self.ver_o_bilhete(pessoa, bilhete)
            texto = self.docs(pessoa, f"confirmar-dono {pedido}", "presencial", "trouxe o bilhete original", aplicar=False)
            metades += re.findall(r"[A-HJ-NP-Z2-9]{4}(?:-[A-HJ-NP-Z2-9]{4}){2}", texto)
        self.assertEqual(len(metades), 2)
        # O relogio da base pode ir a frente um segundo do do processo, e o corte e por segundo inteiro.
        self.assertTrue(esperar_por(lambda: self.troca(ladrao) == 401, 5), "quem ficou com o telemovel continua no painel")
        # Nem o reabre com a sessao do registo, que entra no painel sem codigo.
        ligada = http.client.HTTPConnection("127.0.0.1", self.p_web, timeout=30)
        self.addCleanup(ligada.close)
        ligada.request("GET", "/painel/entrar", headers={"cookie": dono, "x-forwarded-for": "10.0.0.1"})
        resposta = ligada.getresponse()
        self.assertEqual((resposta.status, resposta.getheader("set-cookie")), (401, None))
        codigo, pagina, _ = self.pedir("GET", "/entrar/recuperar")
        self.assertEqual((codigo, "/api/recuperar" in pagina.decode()), (200, True))
        self.sem_codigos()
        self.com_a_chave_dos_contactos()
        self.assertEqual(self.recuperar([metades[0], metades[0]], novo), (401, {"erro": "metades"}))
        self.assertEqual(self.recuperar([m.lower().replace("-", " ") for m in metades], novo), (200, {"estado": "codigo"}),
                         self.web.diagnostico())
        self.assertEqual(self.para_onde_foi(), [self.do_telefone(novo)])
        codigo = self.do_codigo(*self.uma("SELECT desafio_chave, desafio_hmac FROM platform.owner_phone_changes "
                                          "WHERE telefone_hmac = %s AND estado = 'pedida'", self.do_telefone(novo)))
        # O aviso ao numero antigo falha, e as 72 horas nao comecam. A visita seguinte tenta-o outra vez.
        guardado = self.uma("SELECT phone_enc FROM platform.onboarding_case WHERE id = %s", registo)
        self.cursor().execute("UPDATE platform.onboarding_case SET phone_enc = '\\x00' WHERE id = %s", (registo,))
        self.assertEqual(self.recuperar(metades, novo, codigo=codigo), (200, {"estado": "pendente", "prazo": None}), self.web.diagnostico())
        self.cursor().execute("UPDATE platform.onboarding_case SET phone_enc = %s WHERE id = %s", (guardado, registo))
        estado, lido = self.recuperar(metades, novo)
        self.assertIsNotNone(lido.get("prazo"), f"{lido}{self.web.diagnostico()}")
        self.assertEqual((estado, lido.get("estado")), (200, "pendente"), f"{lido}{self.web.diagnostico()}")
        self.assertIn("painel_troca_aviso_enviado", self.web.diagnostico())
        self.assertIsNotNone(self.uma("SELECT avisado_em FROM platform.owner_recovery WHERE recovery_id = %s", pedido))
        # Antes das 72 horas o numero novo nao entra, mesmo com o prazo da troca passado: contam desde o aviso.
        self.passar_72_horas(novo)
        self.assertEqual(self.recuperar(metades, novo)[1]["estado"], "pendente")
        self.assertEqual(self.entrar_no_painel(novo), (None, []))
        self.cursor().execute("UPDATE platform.owner_recovery SET avisado_em = avisado_em - interval '73 hours' WHERE recovery_id = %s", (pedido,))
        self.assertEqual(self.recuperar(metades, antigo), (409, {"erro": "novo"}))
        self.assertEqual(self.recuperar(metades, novo), (200, {"estado": "feita"}), self.web.diagnostico())
        # Primeiro o antigo, que espera uns segundos: o corte das sessoes e ao segundo, e uma aberta no mesmo cai.
        self.assertEqual(self.entrar_no_painel(antigo), (None, []))
        sessao, foi_para = self.entrar_no_painel(novo)
        self.assertEqual((foi_para, self.troca(sessao)), ([self.do_telefone(novo)], 200))
        # Nem o numero, nem as metades, nem o codigo ficam nos registos do processo.
        diario = self.web.diagnostico()
        for segredo in (novo, antigo, *metades):
            self.assertNotIn(segredo, diario)
