"""Uma loja nova, da aprovacao a primeira encomenda com instrucoes de pagamento (KAM-557, KAM-595).

Cada passo deste caminho ja tinha o seu ensaio, e nenhuma loja verdadeira conseguia chegar ao fim: havia passos que
ninguem chamava (KAM-541, 543, 547, 548). **Este nao chama nenhum.** Correm os servicos com o ambiente que o compose de
`staging` lhes da (`instalacao.py`), e o ensaio faz so o que fazem as pessoas: o dono no telefone e no painel, a KAMBA na
consola, o cliente no WhatsApp, e a Meta quando avisa. Um passo que ninguem chame deixa a loja parada nele, e o ensaio diz
em qual.

O que nao e verdadeiro esta no `terceiros.py` e no `documentos.py`: a Meta, o Doppler, a Kassala, o Chatwoot, o LiteLLM, o
antivirus e o armazenamento, e a leitura das letras dos documentos. **Nada disto prova o que a Meta responde a uma
aplicacao aprovada** (KAM-102).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import time
import types
import unittest
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from unittest import mock

import consentimento_staging
import ligacao
import subscricoes
from compose_prod.tests import borda_staging as borda
from tests.portao import na_consola
from tests_entrada import node
from tests_integracao import base, documentos, terceiros
from tests_integracao import test_documentos_da_loja as da_loja
from tests_integracao.base import chave_de_32, esperar_por, exigir_ambiente, url_da_base
from tests_integracao.instalacao import Instalacao
from tests_integracao.test_onboarding_web import convite
from tests_jornadas.invariantes import Cliente

from k3s_staging import jornada, loja_no_primeiro_passo, registos_parados, valores  # noqa: I001  (o `base` poe `tools/` no caminho)

#: Os que tocam no caminho. As devolucoes e o encerramento ficam de fora.
SERVICOS = (
    "gwy", "gwy-canais", "worker-canal-entrada", "worker-canal-agr-shim", "worker-canal-publicador", "worker-canal-consumidor",
    "worker-canal-ponte-idx", "worker-canal-ponte-agr", "worker-canal-hnd", "agr", "idx", "com", "conversor",
    "onboarding-web", "onboarding-lote", "onboarding-provisionamento", "pay", "com-pagamentos",
)
BASE = "kamba_loja_nova_gate8"
CONTRATOS = ("tos", "dpa", "privacidade", "subprocessadores")
CATALOGO = "sku;nome;categoria;preco_tipo;preco_kz;stock;codigo_barras\n" + "".join(
    f"LN-{i};{nome};moda;fixo;{preco};20;\n" for i, (nome, preco) in enumerate((
        ("Camisa de linho", 9000), ("Calcas de ganga", 15000), ("Vestido comprido", 18000), ("Saia curta", 7000), ("Casaco leve", 21000)), 1))


TITULAR = "Loja da Rita, Lda"
#: O algarismo de controlo esta certo, e a conta nao existe.
IBAN = "AO29000000000000000123456"
OUTRO_IBAN = "AO73000000000000000654321"


def _kek(kid: str) -> str:
    return f"{kid}:{chave_de_32()}"


class TestLojaNova(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_ambiente()
        if node.na_rede():
            raise AssertionError("o ensaio da loja nova precisa de `node` no PATH, como o CI tem")
        cls._uma_base_acabada_de_instalar()
        # Os dois passos da instalacao que nao sao uma migracao (`db/preparar_staging.py`).
        dono_das_tabelas = ligacao.ligar("migrator")
        subscricoes.semear(dono_das_tabelas)
        consentimento_staging.semear(dono_das_tabelas)
        dono_das_tabelas.close()
        cls.admin = ligacao.ligar("admin")
        cls.admin.autocommit = True
        cls.addClassCleanup(cls.admin.close)
        cls.rotas = borda.regras((node.RAIZ / "infra" / "compose" / "staging" / "Caddyfile").read_text(encoding="utf-8"))
        cls.semente = secrets.randbelow(10**7)
        cls.telefone = f"9{cls.semente:08d}"
        cls.outro = f"92{(cls.semente + 1) % 10**7:07d}"  # o telemovel de que o dono fala com a loja
        cls._terceiros()
        cls.instalacao = Instalacao(cls._cofre(), cls.de_fora, cls.saida.certificado)
        cls.addClassCleanup(cls.instalacao.parar)
        for nome in SERVICOS:
            cls.instalacao.arrancar(nome)
        cls.leitor.conversor = cls.instalacao.portas["conversor"]
        cls.instalacao.esperar()

    @classmethod
    def _uma_base_acabada_de_instalar(cls) -> None:
        """So deste ensaio: na da suite, o que os outros escreveram (a chave dos contactos, contratos) tapava um passo em falta."""
        def na_suite(comando: str) -> None:
            ligada = ligacao.ligar("admin", {**os.environ, "KAMBA_DB_NAME": da_suite})
            ligada.autocommit = True
            ligada.cursor().execute(comando)
            ligada.close()

        da_suite = os.environ["KAMBA_DB_NAME"]
        na_suite(f"DROP DATABASE IF EXISTS {BASE} WITH (FORCE)")
        na_suite(f"CREATE DATABASE {BASE}")
        cls.addClassCleanup(na_suite, f"DROP DATABASE IF EXISTS {BASE} WITH (FORCE)")
        cls.enterClassContext(mock.patch.dict(os.environ, {"KAMBA_DB_NAME": BASE}))
        cls.enterClassContext(mock.patch.object(base, "_BASE_PRONTA", False))
        base.preparar_base()

    @classmethod
    def _terceiros(cls) -> None:
        cls.app_secret, cls.triagem = secrets.token_hex(16), "sk-" + secrets.token_hex(16)
        cls.app_id = f"{secrets.randbelow(10**15):015d}"
        cls.meta = terceiros.Meta(cls.app_id, cls.app_secret)
        cls.doppler, cls.kassala = terceiros.Doppler("stg"), terceiros.Kassala(secrets.token_hex(16))
        cls.litellm = terceiros.LiteLlm("sk-" + secrets.token_hex(16), cls.triagem)
        cls.modelos = terceiros.Interno(cls.litellm)
        cls.chatwoot = terceiros.ChatwootComPlataforma(secrets.token_hex(16))
        cls.antivirus, cls.armazem, cls.leitor = documentos.Antivirus(), documentos.Armazenamento(), documentos.Leitor(0)
        cls.saida = terceiros.Saida({
            "graph.facebook.com": cls.meta, "api.doppler.com": cls.doppler, "smsapi.sudomakes.com": cls.kassala})
        cls.de_fora = {
            "proxy-saida:3128": cls.saida.porta, "litellm:4000": cls.modelos.porta, "chatwoot:3000": cls.chatwoot.porta,
            "antivirus:3310": cls.antivirus.server_address[1], "conversor:3018": cls.leitor.server_address[1]}
        for terceiro in (cls.saida, cls.chatwoot):
            cls.addClassCleanup(terceiro.parar)
        for servidor in (cls.modelos, cls.antivirus, cls.armazem, cls.leitor):
            cls.addClassCleanup(servidor.server_close)
            cls.addClassCleanup(servidor.shutdown)

    @classmethod
    def _cofre(cls) -> dict[str, str]:
        """O que o deploy tem no cofre dele. O que o compose nao declara nao chega a servico nenhum."""
        ligacoes = {
            "app": ("ONBOARDING_APP_DB_URL", "KAMBA_LOTE_APP_DB_URL", "KAMBA_ENTRADA_DB_URL", "KAMBA_CONSUMIDOR_DB_URL",
                    "KAMBA_HND_DB_URL", "KAMBA_COM_DB_URL", "KAMBA_PROVISIONAMENTO_APP_DB_URL"),
            "identity": ("ONBOARDING_IDENTITY_DB_URL", "KAMBA_LOTE_IDENTITY_DB_URL", "KAMBA_CHR_IDENTITY_DB_URL",
                         "KAMBA_CONSUMIDOR_IDENTITY_DB_URL", "KAMBA_HND_IDENTITY_DB_URL", "KAMBA_COM_IDENTITY_DB_URL",
                         "KAMBA_PROVISIONAMENTO_IDENTITY_DB_URL"),
            "batch": ("KAMBA_LOTE_DB_URL", "KAMBA_GWY_CANAIS_DB_URL", "KAMBA_PUBLICADOR_DB_URL", "KAMBA_CONSUMIDOR_OPS_DB_URL",
                      "KAMBA_COM_OPS_DB_URL"),
            "resolver": ("KAMBA_CHR_RESOLVER_DB_URL",),
            "pay_encomendas": ("KAMBA_PAY_DB_URL",), "pay_hooks": ("KAMBA_PAY_HOOKS_DB_URL",),
        }
        simples = ("AGR_INTERNAL", "AGR_PAINEL", "AGR_SCREENING", "COM_INTERNAL", "GWY_CANAIS", "HND_INTERNAL", "IDX_INTERNAL",
                   "ONBOARDING_LOTE", "META_VERIFY")
        cls.assinatura = secrets.token_bytes(32)
        cls.doppler.projectos["kamba-llm-chaves"] = {"KAMBA_SECRET_LITELLM_SCREENING_KEY": cls.triagem}
        return {
            **{nome: url_da_base(papel) for papel, nomes in ligacoes.items() for nome in nomes},
            **{n: v for n, v in os.environ.items() if re.fullmatch(r"KAMBA_SECRET_DB_\w+_PASSWORD|KAMBA_DB_NAME", n)},
            "KAMBA_QUEUE_URL": node.url_da_fila(), "KAMBA_REDIS_URL": node.url_da_fila(), "KAMBA_COMMIT_SHA": "0" * 40,
            **{f"KAMBA_SECRET_{n}_TOKEN": secrets.token_urlsafe(32) for n in simples},
            **node.chaves_de_identidade(),
            **{f"KAMBA_SECRET_KEK_{n}": _kek(f"kek-{n.lower().replace('_', '-')}") for n in (
                "TOKEN_CLIENTE", "DADOS_DO_CASO", "TELEFONE_DO_CASO", "DOCUMENTOS_DA_LOJA", "CONTACTO_DONO")},
            "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT": chave_de_32(), "KAMBA_SECRET_PEPPER_SMS_DESTINO": chave_de_32(),
            "KAMBA_SECRET_SEGREDO_INTENTS": _kek("intents"), "KAMBA_SECRET_CHAVE_DA_LIGACAO_DE_DESCARGA": secrets.token_urlsafe(48),
            "KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA": base64.b64encode(cls.assinatura).decode(),
            "KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL": cls.kassala.chave, "KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS": f"{cls.telefone},{cls.outro}",
            "KAMBA_SECRET_LITELLM_MASTER_KEY": cls.litellm.mestra,
            "KAMBA_SECRET_CHATWOOT_PLATFORM_TOKEN": cls.chatwoot.da_plataforma,
            "KAMBA_SECRET_META_APP_SECRET": cls.app_secret, "KAMBA_META_APP_ID": cls.app_id,
            "KAMBA_META_ES_CONFIG_ID": f"{secrets.randbelow(10**15):015d}", "ONBOARDING_ORIGEM": "https://ensaio.invalid",
            **{f"KAMBA_SECRET_DOPPLER_{de}_{que}": cls.doppler.credencial(projecto, escreve=que == "ESCRITA")
               for de, projecto in (("META_TOKENS", "kamba-meta-tokens"), ("ATENDIMENTO", "kamba-atendimento"),
                                    ("LLM_CHAVES", "kamba-llm-chaves")) for que in ("LEITURA", "ESCRITA")},
            "KAMBA_META_TOKENS_PROJECTO": "kamba-meta-tokens", "KAMBA_ATENDIMENTO_PROJECTO": "kamba-atendimento",
            "KAMBA_STORAGE_ENDPOINT": f"http://127.0.0.1:{cls.armazem.server_address[1]}", "KAMBA_STORAGE_BUCKET": "ensaio",
            "KAMBA_STORAGE_REGION": "ao-1", "KAMBA_STORAGE_DESTINO_COUNTRY": "AO", "KAMBA_STORAGE_DESTINO_PROVIDER": "ensaio",
            **{f"KAMBA_SECRET_STORAGE_{n}": secrets.token_hex(16) for n in (
                "ACCESS_KEY_ID", "SECRET_ACCESS_KEY", "PAINEL_ACCESS_KEY_ID", "PAINEL_SECRET_ACCESS_KEY")},
        }

    # ------------------------------------------------------------------ o que se le para dizer onde parou

    def ler(self, sql: str, *valores: object) -> list[tuple]:
        cursor = self.admin.cursor()
        cursor.execute(sql, valores)
        return [tuple(linha) for linha in cursor.fetchall()]

    def _onde_parou(self) -> str:
        """O estado da loja e o fim dos registos de quem disse um erro."""
        consultas = {
            "caso": "SELECT fase, flags FROM platform.onboarding_case", "loja": "SELECT nome, estado FROM platform.tenants",
            "documentos": "SELECT doc_tipo, resultado, flags FROM platform.kyc_check",
            "uma pessoa": "SELECT tipo, estado, motivo_codigo FROM platform.review_case",
            "guia": "SELECT estado, motivo, numero_confirmado, sincronizado, pagamento_lido FROM platform.onboarding_guia",
            "canal": "SELECT estado, motivo_restricao FROM platform.tenant_channels",
            "gates": "SELECT gate, ok, evidencia_ref FROM platform.onboarding_gate ORDER BY gate",
            "produtos": "SELECT estado, criadas, por_publicar, relatorio::text FROM platform.catalog_imports",
            "triagem": "SELECT sujeito_tipo, decisao, origem, regras FROM platform.screening_decision",
            "teste": "SELECT resultado, causa FROM platform.onboarding_smoke",
            "mortos": "SELECT tipo, consumer, erro FROM platform.events_dlq",
        }
        linhas = []
        for nome, sql in consultas.items():
            try:
                linhas.append(f"{nome}: {self.ler(sql)}")
            except Exception as erro:  # noqa: BLE001: e so diagnostico, e nao pode esconder a falha
                linhas.append(f"{nome}: {type(erro).__name__} {str(erro)[:120]}")
        linhas.append(f"saida recusada: {self.saida.recusados}; erros: {self.saida.erros + self.modelos.erros + self.chatwoot.erros}")
        pedidos = [p for s in (self.saida, self.modelos) for p in s.pedidos]
        linhas.append(f"aos terceiros: {dict.fromkeys(pedidos[-60:])}".replace(": None", ""))
        for nome, processo in self.instalacao.processos.items():
            maus = [x for x in processo.registo.read_text(encoding="utf-8", errors="replace").splitlines()
                    if re.search(r'"level":\s*"?(error|warn|fatal|[56]0)|Traceback|Error', x)]
            if maus or not processo.vivo():
                linhas.append(f"--- {nome} ({'vivo' if processo.vivo() else 'morto'})\n" + "\n".join(x[:400] for x in maus[-6:]))
        return "\n" + "\n".join(linhas)

    def ate(self, passo: str, condicao, segundos: float = 60) -> None:
        if not esperar_por(condicao, segundos):
            self.fail(f"a loja parou em «{passo}»{self._onde_parou()}")

    # ------------------------------------------------------------------ o dono

    def pedir(self, metodo: str, caminho: str, corpo=None, tipo: str = "application/json") -> tuple[int, object]:
        """Um pedido do navegador do dono, que guarda os *cookies*. So passa o que a borda de `staging` encaminha."""
        self.assertEqual(borda.destinos(self.rotas, caminho.split("?")[0]), ["onboarding-web"], f"a borda nao encaminha {caminho}")
        dados = json.dumps(corpo).encode() if isinstance(corpo, dict) else corpo
        cabecalhos = {"content-type": tipo, "cookie": "; ".join(f"{n}={v}" for n, v in self.biscoitos.items()),
                      "idempotency-key": str(uuid.uuid4())}
        ligacao_http = urllib.request.Request(
            f"http://127.0.0.1:{self.instalacao.portas['onboarding-web']}{caminho}", data=dados, method=metodo, headers=cabecalhos)
        navegador = urllib.request.build_opener(_SemSeguir())
        try:
            with navegador.open(ligacao_http, timeout=120) as r:
                codigo, lido, vindos = r.status, r.read(), r.headers.get_all("set-cookie") or []
        except urllib.error.HTTPError as erro:
            codigo, lido, vindos = erro.code, erro.read(), erro.headers.get_all("set-cookie") or []
        self.biscoitos |= dict(b.split(";")[0].split("=", 1) for b in vindos)
        try:
            return codigo, json.loads(lido)
        except ValueError:
            return codigo, lido

    def fazer(self, metodo: str, caminho: str, corpo=None, tipo: str = "application/json", codigo: int = 200):
        visto, lido = self.pedir(metodo, caminho, corpo, tipo)
        if visto != codigo:
            self.fail(f"{metodo} {caminho}: {visto} {lido!r:.300}{self._onde_parou()}")
        return lido

    def codigo_do_sms(self, ja: int, telefone: str | None = None) -> str:
        """O dono le o codigo no telefone: o SMS que chegou depois dos `ja` que la estavam."""
        achados: list[str] = []

        def chegou() -> bool:
            achados[:] = re.findall(r"(?:codigo de confirmacao e|KAMBA:) (\d+)", " ".join(self.kassala.do_telefone(telefone or self.telefone)[ja:]))
            return bool(achados)

        self.ate("o SMS com o codigo", chegou, 30)
        return achados[-1]

    # ------------------------------------------------------------------ o caminho

    def test_da_aprovacao_as_instrucoes_de_pagamento(self) -> None:
        self.biscoitos: dict[str, str] = {}
        self._a_kamba_publica_os_contratos()
        self._a_kamba_grava_a_autorizacao_da_apd()
        self._o_dono_regista_se_e_entrega_os_documentos()
        self._o_dono_aceita_os_contratos()
        ligada = self._o_dono_liga_o_numero()
        self._a_meta_sincroniza(ligada)
        self._o_dono_confirma_o_cartao()
        self._o_dono_poe_os_produtos()
        try:
            self._o_dono_faz_o_teste(ligada)
            self._um_cliente_recebe_resposta()
            self._o_dono_confirma_a_conta_por_sms()
            self._o_dono_diz_onde_se_levanta()
            self._um_cliente_encomenda_e_recebe_as_instrucoes()
            self._o_dono_passa_a_outro_numero()
            self._o_dono_muda_a_conta_pelo_whatsapp()
        except AssertionError as erro:  # o `Cliente` nao sabe dizer onde a loja parou
            raise AssertionError(f"{erro}{self._onde_parou()}") from erro
        self._as_medicoes_do_kam_537()
        self._nada_saiu_por_fora()

    def _a_kamba_publica_os_contratos(self) -> None:
        def propostos() -> bool:
            return {t for (t,) in self.ler("SELECT tipo FROM platform.contract_proposal")} == set(CONTRATOS)

        self.ate("os contratos que o lote propoe", propostos)
        for tipo, versao in self.ler("SELECT tipo, versao FROM platform.contract_proposal"):
            _, dito = na_consola("armindo", f"ver-contrato {tipo}", f"publicar-contrato {tipo} {versao} ja", "parecer do ensaio")
            self.assertIn("publicado, e ja vale", dito)

    def _a_kamba_grava_a_autorizacao_da_apd(self) -> None:
        """Duas pessoas, com o documento na mao (KAM-558). Aqui o documento e inventado: a APD nao autorizou nada (KAM-105)."""
        documento = secrets.token_hex(32)
        for finalidade in ("classificacao_de_catalogo", "conversa"):
            _, dito = na_consola("armindo", f"propor-autorizacao anthropic US {finalidade}", "ENSAIO/557", documento, "2026-12-01",
                                 "contrato de ensaio", "sim", "sim", "sim")
            self.assertIn("ficou proposta", dito)
            _, dito = na_consola("beatriz", "autorizacoes")
            [proposta] = re.findall(r"(\S{36})  FALTA OUTRA PESSOA", dito)
            _, dito = na_consola("beatriz", "autorizacoes", f"confirmar-autorizacao {proposta}", "ENSAIO/557", documento)
            self.assertIn("em vigor para todas as lojas", dito)

    def _o_dono_regista_se_e_entrega_os_documentos(self) -> None:
        nif, token = f"5{self.semente:09d}", convite(self.assinatura)
        pagina = self.fazer("GET", f"/entrar?c={token}").decode()
        desafio, bits = re.search(r'data-desafio="([^"]+)" data-dificuldade="(\d+)"', pagina).groups()
        aceite = self.fazer("POST", "/api/registo", {
            "token": token, "nome_negocio": "Loja da Rita", "categoria": "moda", "nif": nif,
            "telefone": f"+244{self.telefone}", "desafio": desafio,
            "solucao": da_loja.TestDocumentosDaLoja.provar(desafio, int(bits)), "honeypot": "", "chave": secrets.token_hex(12)})
        verificado = self.fazer("POST", "/api/otp/verificar", {"referencia": aceite["referencia"], "codigo": self.codigo_do_sms(0)})
        self.assertEqual(verificado["veredicto"], "acertou")
        [(self.registo, self.loja)] = self.ler(
            "SELECT o.onboarding_id::text, c.tenant_id::text FROM platform.onboarding_otp o "
            "JOIN platform.onboarding_case c ON c.id = o.onboarding_id ORDER BY o.usado_at DESC NULLS LAST LIMIT 1")
        papel = documentos.Papeis(self.leitor, nif, self.semente)
        for tipo in da_loja.TIPOS:
            entregue = self.fazer("POST", f"/api/documentos/{tipo}", papel(tipo), "application/octet-stream")
            self.assertTrue(entregue["aceite"], f"{tipo}: {entregue}")

    def _etapa(self) -> str:
        return self.fazer("GET", "/api/documentos")["etapa"]

    def _o_dono_aceita_os_contratos(self) -> None:
        self.ate("os documentos lidos", lambda: self._etapa() == "contratos")
        recibos = {t: self.fazer("GET", f"/api/contratos/texto/{t}")["recibo"] for t in CONTRATOS}
        ja = len(self.kassala.do_telefone(self.telefone))

        def enviado() -> bool:  # o limite por telefone deixa passar um codigo por minuto
            return self.fazer("POST", "/api/contratos/codigo", {})["enviado"]

        self.ate("o codigo dos contratos", enviado, 90)
        self.assertEqual(self.fazer("POST", "/api/contratos/aceite", {
            "codigo": self.codigo_do_sms(ja), "poderes": True, "recibos": recibos}), {"aceite": True})

    def _o_dono_liga_o_numero(self) -> dict[str, str]:
        self.ate("a loja criada e a pagina de ligar o numero", lambda: self.pedir("GET", "/ligar")[0] == 200, 90)
        resposta = self.fazer("POST", "/api/es/preflight", {
            "versao_da_app": "2.24.17", "app_aberta_recentemente": True, "numero_em_whatsapp_pessoal": False,
            "cartao_internacional": True, "dono_presente": True})
        self.assertEqual((resposta["pode_abrir"], resposta["rota"]), (True, "coexistencia"), resposta)
        self.fazer("POST", "/api/es/iniciar", {})
        ligada = self.meta.ligar_no_popup(f"+244 {self.telefone}")
        self.fazer("POST", "/api/es/concluir", ligada)
        return ligada

    def _aviso_da_meta(self, ligada: dict[str, str], campo: str, valor: dict) -> None:
        """Um aviso assinado, ao `gwy`. So chega o que a loja subscreveu."""
        conta = self.meta.contas[ligada["waba_id"]]
        self.assertIn(campo, conta["campos"], "a loja nao subscreveu o campo, e a Meta nao o mandava")
        valor = {"messaging_product": "whatsapp", "metadata": {
            "display_phone_number": conta["telefone"], "phone_number_id": ligada["phone_number_id"]}} | valor
        corpo = json.dumps({"object": "whatsapp_business_account", "entry": [
            {"id": ligada["waba_id"], "time": int(time.time()), "changes": [{"field": campo, "value": valor}]}]}).encode()
        assinatura = "sha256=" + hmac.new(self.app_secret.encode(), corpo, hashlib.sha256).hexdigest()
        pedido = urllib.request.Request(
            f"http://127.0.0.1:{self.instalacao.portas['gwy']}/wa/webhook", data=corpo, method="POST",
            headers={"content-type": "application/json", "x-hub-signature-256": assinatura})
        with urllib.request.urlopen(pedido, timeout=30) as resposta:
            self.assertEqual(resposta.status, 200)

    def _a_meta_sincroniza(self, ligada: dict[str, str]) -> None:
        pedidos = self.meta.contas[ligada["waba_id"]]["sincronizacoes"]
        self.ate("o pedido dos contactos a Meta", lambda: "smb_app_state_sync" in pedidos)
        self._aviso_da_meta(ligada, "smb_app_state_sync", {"state_sync": [
            {"type": "contact", "action": "add", "contact": {"full_name": "Cliente", "phone_number": "999000557001"},
             "metadata": {"timestamp": str(int(time.time()))}}]})
        self.ate("o pedido do historico a Meta", lambda: "history" in pedidos)
        self._aviso_da_meta(ligada, "history", {"history": [{
            "metadata": {"phase": 2, "chunk_order": 1, "progress": 100},
            "threads": [{"id": "999000557001", "messages": [{"id": "m1", "type": "text", "text": {"body": "x"}}]}]}]})
        self.ate("o numero verificado", lambda: self.fazer("GET", "/api/es/estado")["estado"] == "verificado")

    def _o_dono_confirma_o_cartao(self) -> None:
        self.fazer("POST", "/api/es/pagamento", {})

        def verde() -> bool:
            return self.ler("SELECT ok FROM platform.onboarding_gate WHERE gate = 'meta_pagamento' "
                            "AND onboarding_id = %s", self.registo) == [(True,)]

        self.ate("o cartao na Meta", verde)

    def _o_dono_poe_os_produtos(self) -> None:
        def entrou() -> bool:
            return self.pedir("GET", "/painel/entrar")[0] == 303

        self.ate("a entrada no painel", entrou, 30)
        self.fazer("POST", "/painel/importacao?publicar=1", CATALOGO.encode(), "text/csv", codigo=202)

    def _o_dono_faz_o_teste(self, ligada: dict[str, str]) -> None:
        aberto: list[dict] = []

        def abriu() -> bool:
            codigo, lido = self.pedir("POST", "/painel/teste", b"")
            aberto[:] = [lido] if codigo == 200 else []
            return bool(aberto)

        self.ate("a loja pronta para o teste", abriu, 120)
        # O `Cliente` escreve ao `gwy` sem perguntar: sem o campo, a Meta nao mandava mensagem nenhuma.
        self.assertIn("messages", self.meta.contas[ligada["waba_id"]]["campos"], "a loja nao subscreveu as mensagens")
        loja = types.SimpleNamespace(PHONE_NUMBER_ID=ligada["phone_number_id"], WABA_ID=ligada["waba_id"])
        self.rua = types.SimpleNamespace(
            LOJA=loja, ler=self.ler, app_secret=self.app_secret, porta_do_gwy=self.instalacao.portas["gwy"],
            chatwoot=self.chatwoot, enviados_ao_graph=self._recebidos)
        dono = Cliente(self.rua)
        dono.dizer("teste")
        dono.dizer(botao="continuar")
        entregues: dict[str, float] = {}
        lidas: set[str] = set()

        def activa() -> bool:
            # A Meta confirma cada mensagem que chega ao telefone, e o dono le-a uns segundos depois. Uma entrega que chegue antes de
            # o nosso envio ficar escrito perde-se (`outbound/estagio.ts`), e e a leitura que a diz outra vez.
            for envio in dono.aceites():
                mensagem = envio["mensagem"]
                if mensagem not in entregues:
                    entregues[mensagem] = time.monotonic()
                    dono.entregar(mensagem)
                elif mensagem not in lidas and time.monotonic() - entregues[mensagem] > 5:
                    lidas.add(mensagem)
                    dono.entregar(mensagem, "read")
            return self.ler("SELECT t.estado, c.estado FROM platform.tenants t JOIN platform.tenant_channels c "
                            "ON c.tenant_id = t.id WHERE c.waba_id = %s", ligada["waba_id"]) == [("ativo", "ativo")]

        self.ate("o teste do dono e a activacao", activa, 90)

    def _recebidos(self, numero: str, utilizador: str | None) -> list[dict]:
        return [e for e in list(self.meta.envios) if numero == e["corpo"].get("to")
                or (utilizador is not None and utilizador == e["corpo"].get("recipient"))]

    def _um_cliente_recebe_resposta(self) -> None:
        cliente = Cliente(self.rua)
        cliente.consentir()
        cliente.dizer("Bom dia, tem camisa?")
        self.ate("a resposta ao cliente", lambda: any("Camisa de linho" in json.dumps(e["corpo"]) for e in cliente.aceites()), 60)
        cliente.exigir_substitutas()

    def _o_dono_confirma_a_conta_por_sms(self) -> None:
        """KAM-616: o numero do dono e o da loja, porque o registo nao aceita outro, e o WhatsApp dela nao escreve a si propria."""
        pagina = self.fazer("GET", "/painel/conta-bancaria").decode()
        self.assertIn('data-codigo="sms"', pagina)
        self.assertNotIn('data-numero="da_loja"', pagina)
        dados = {"banco": "Banco de Ensaio", "titular": TITULAR, "iban": IBAN}
        ja = len(self.kassala.do_telefone(self.telefone))
        dito, _ = self.pedir("POST", "/painel/conta-bancaria", dados)
        if dito == 429:  # um codigo por minuto para cada telefone
            time.sleep(61)
            self.assertEqual(self.fazer("POST", "/painel/conta-bancaria", dados), {})
        codigo = self.codigo_do_sms(ja)
        self.assertIn(f"muda a conta da sua loja para a que acaba em {IBAN[-4:]}", self.kassala.do_telefone(self.telefone)[-1])
        [pedido] = re.findall(r'name="pedido" value="([0-9a-f-]{36})"', self.fazer("GET", "/painel/conta-bancaria").decode())
        errado = f"{(int(codigo) + 1) % 1_000_000:06d}"
        self.assertEqual(self.fazer("POST", "/painel/conta-bancaria/confirmar", {"pedido": pedido, "codigo": errado}, codigo=409)["erro"], "errado")
        self.assertEqual(self._contas(), [(None,)])
        self.fazer("POST", "/painel/conta-bancaria/confirmar", {"pedido": pedido, "codigo": codigo})
        self.assertEqual(self._contas(), [(IBAN,)])

    def _o_dono_passa_a_outro_numero(self) -> None:
        self._passa_a_hora_dos_codigos()
        novo, antigo = f"+244{self.outro}", f"+244{self.telefone}"
        self._codigo_da_troca(novo, "novo", "pendente")
        self._codigo_da_troca(antigo, "antigo", "feita", novo=novo)
        self.biscoitos.clear()  # a troca acaba as sessoes, e o dono entra com o numero novo
        time.sleep(2)  # a sessao guarda-se ao segundo, e uma do segundo da troca ainda cai com ela
        self._passa_a_hora_dos_codigos()
        ja = len(self.kassala.do_telefone(self.outro))
        bilhete = self.fazer("POST", "/painel/codigo", {"telefone": novo})["referencia"]
        self.fazer("POST", "/painel/verificar", {"referencia": bilhete, "codigo": self.codigo_do_sms(ja, self.outro)})
        self.assertNotIn('data-codigo="sms"', self.fazer("GET", "/painel/conta-bancaria").decode())
        self.dono = Cliente(self.rua, f"244{self.outro}")

    def _passa_a_hora_dos_codigos(self) -> None:
        """Um codigo por minuto e tres por hora para cada telefone, e aqui a hora nao se espera."""
        self.admin.cursor().execute("DELETE FROM platform.onboarding_contador WHERE chave LIKE 'otp:envios:%%'")

    def _codigo_da_troca(self, telefone: str, numero: str, estado: str, **mais: str) -> None:
        ja = len(self.kassala.do_telefone(telefone[4:]))
        dito, _ = self.pedir("POST", "/painel/telefone", {"telefone": telefone, "numero": numero})
        if dito == 429:  # um codigo por minuto para cada telefone, e o dos contratos acabou de sair
            time.sleep(61)
            self.fazer("POST", "/painel/telefone", {"telefone": telefone, "numero": numero})
        codigo = self.codigo_do_sms(ja, telefone[4:])
        feito = self.fazer("POST", "/painel/telefone/verificar", {"telefone": telefone, "numero": numero, "codigo": codigo, **mais})
        self.assertEqual(feito["estado"], estado)

    def _o_dono_muda_a_conta_pelo_whatsapp(self) -> None:
        dados = {"banco": "Banco de Ensaio", "titular": TITULAR, "iban": OUTRO_IBAN}
        pagina = self.fazer("GET", "/painel/conta-bancaria").decode()
        self.assertIn('data-espera="numero_novo"', pagina)
        self.assertNotIn('name="iban"', pagina)
        # Quem saltasse a pagina e pedisse o codigo na mesma ouvia a recusa.
        cedo = self.fazer("POST", "/painel/conta-bancaria", dados)["codigo"]
        self.dono.dizer(f"CONTA {cedo}", rotulo="o codigo da conta, no primeiro dia")
        # O aviso da encomenda de ha pouco chega ao numero novo na mesma altura, e pode chegar antes da resposta.
        self.ate("a recusa do primeiro dia", lambda: "há menos de 24 horas" in " ".join(self.dono.textos()), 60)
        self.assertEqual(self._contas(), [(IBAN,)], "quem mudou de numero hoje nao muda a conta")
        # O dia nao se espera: recuam-se as duas horas da troca. O dono pede outro codigo, porque o primeiro so serve uma hora.
        relogio = self.admin.cursor()
        relogio.execute(
            "UPDATE platform.contacts SET papel_mudou_at = papel_mudou_at - interval '25 hours' WHERE tenant_id = %s AND papel = 'dono'",
            (self.loja,))
        relogio.execute(
            "UPDATE platform.owner_phone_changes SET decidido_at = decidido_at - interval '25 hours' WHERE tenant_id = %s", (self.loja,))
        self.assertIn('name="iban"', self.fazer("GET", "/painel/conta-bancaria").decode())
        codigo = self.fazer("POST", "/painel/conta-bancaria", dados)["codigo"]
        self.dono.dizer(f"CONTA {codigo}", rotulo="o codigo da conta, um dia depois")
        self.ate("a conta confirmada pelo dono", lambda: self._contas() == [(OUTRO_IBAN,)], 30)

    def _contas(self) -> list[tuple]:
        return self.ler("SELECT iban FROM platform.payment_accounts WHERE tenant_id = %s AND estado = 'ativo'", self.loja)

    def _conversa(self, cliente: Cliente, *, texto: str | None = None, opcao: str | None = None) -> list[str]:
        """O cliente escreve ou toca, e devolve-se o que a ultima mensagem lhe deixa tocar."""
        cliente.dizer(texto, botao=opcao, rotulo="a compra")
        cliente.quieto()
        [(opcoes,)] = self.ler(
            "SELECT coalesce(botoes, '[]'::jsonb) || coalesce(lista, '[]'::jsonb) FROM platform.agent_replies "
            "WHERE contact_id = %s ORDER BY criado_at DESC LIMIT 1", cliente.contacto_id())
        return [o["id"] for o in opcoes]

    def _o_dono_diz_onde_se_levanta(self) -> None:
        """Sem um ponto de levantamento a loja mostra o artigo e nao regista a encomenda."""
        falta = 'data-vender="sem_ponto"'
        self.assertIn(falta, self.fazer("GET", "/painel/canal").decode())  # KAM-615
        self.fazer("POST", "/painel/pontos", {
            "id": None, "versao": 0, "nome": "Loja do Maculusso", "endereco": "Rua Fictícia, Maculusso, Luanda", "contacto": "",
            "horario": [["00:00", "00:00", "", ""]] * 7, "preparacao_min": "30", "activo": True})
        self.assertNotIn(falta, self.fazer("GET", "/painel/canal").decode())

    def _um_cliente_encomenda_e_recebe_as_instrucoes(self) -> None:
        cliente = Cliente(self.rua)
        cliente.consentir()
        o = self._conversa(cliente, texto="quero comprar camisa de linho")
        # KAM-673: com o carrinho a vista pergunta-se logo o nome, e ha um so «Confirmar».
        o = self._conversa(cliente, opcao=self._opcao(o, "cart:seguir:"))
        self.assertFalse([i for i in o if i.startswith("confirm:")])
        o = self._conversa(cliente, texto="Rita Cliente")
        o = self._conversa(cliente, opcao=self._opcao(o, "dados:numero:whatsapp"))
        self._conversa(cliente, opcao=self._opcao(o, "confirm:"))
        self.ate("as instrucoes de pagamento", lambda: any("Valor a transferir" in t for t in cliente.textos()), 90)
        [instrucoes] = [t for t in cliente.textos() if "Valor a transferir" in t]
        self.assertIn(IBAN, instrucoes.replace(" ", ""))
        self.assertIn(TITULAR, instrucoes)
        self.assertIn("Pode pagar até:", instrucoes)
        self.assertIn("9 000 Kz", instrucoes.replace("\u00a0", " "))
        self.assertEqual(self.ler(
            "SELECT c.metodo, c.estado, c.amount_minor, o.contact_id::text FROM platform.payment_charges c "
            "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id WHERE c.tenant_id = %s", self.loja),
            [("manual", "emitida", 900_000, cliente.contacto_id())])
        cliente.exigir_substitutas()

    def _opcao(self, opcoes: list[str], prefixo: str) -> str:
        achadas = [i for i in opcoes if i.startswith(prefixo)]
        self.assertEqual(len(achadas), 1, f"a conversa nao ofereceu {prefixo}: {opcoes}")
        return achadas[0]

    def _contas_e_chaves(self) -> tuple:
        """O que cada loja tem fora da nossa base: so os nomes."""
        segredos = {p: sorted(s) for p, s in self.doppler.projectos.items()}
        return sorted(c["name"] for c in self.chatwoot.contas.values()), sorted(str(c.get("key_alias")) for c in self.litellm.chaves), segredos

    def _as_medicoes_do_kam_537(self) -> None:
        """Os textos que correm em `staging` (KAM-537), com o ciclo que fez nascer a loja de cima."""
        [(loja,)] = self.ler("SELECT id::text FROM platform.tenants WHERE nome NOT LIKE 'Medicao%%'")
        lote = self.instalacao.ambiente("onboarding-lote")
        for medicao, passos in (
            (loja_no_primeiro_passo, ("a repetida nasceu inteira, pelo lote instalado", "a desfeita fechou sem loja", "a limpeza")),
            (registos_parados, ("a chave e o segredo sem loja contam", "os outros ficam onde estavam", "o lote apagou o que tinha criado", "e la fora ja nao ha nada dela", "a limpeza")),
        ):
            with self.subTest(medicao=medicao.__name__), mock.patch.object(jornada, "TENANT", loja):
                self._medir(medicao.guiao, passos, {"onboarding-lote": {n: str(v) for n, v in lote.items()}})

    def _medir(self, guiao: Callable[..., str], passos: tuple[str, ...], servicos: dict) -> None:
        falso = node.RAIZ / "db" / "tests_jornadas" / "kubectl_falso.py"
        texto = guiao("staging", [sys.executable, str(falso)], {
            **valores.Configuracao(node.RAIZ).valores, **{n: os.environ[n] for n in ("POSTGRES_USER", "KAMBA_DB_NAME")}})
        texto, trocas = re.subn(r"^SOSSEGO = \d+$", "SOSSEGO = 1", texto, flags=re.M)
        self.assertEqual(trocas, 1)
        antes = self._contas_e_chaves()
        # O proxy desta maquina, se o houver, nao e o do Pod: so vale o `proxy-saida` do ensaio.
        limpo = {n: v for n, v in os.environ.items() if not n.lower().endswith("_proxy")}
        feito = subprocess.run([sys.executable, "-"], input=texto, capture_output=True, text=True, timeout=300, env={
            **limpo, "KAMBA_PILHA_DA_LOJA": json.dumps({"contentor": os.environ["KAMBA_GATE_CONTENTOR"], "registos": {}, "servicos": servicos})})
        self.assertEqual(feito.returncode, 0, f"{feito.stdout[-4000:]}\n{feito.stderr[-1500:]}{self._onde_parou()}")
        for passo in passos:
            self.assertIn(f'"passo": "{passo}"', feito.stdout)
        self.assertNotRegex(feito.stdout, r"sk-[0-9a-f]{8}")
        self.assertEqual(self._contas_e_chaves(), antes, "a loja ficticia deixou uma conta ou uma chave")

    def _nada_saiu_por_fora(self) -> None:
        self.assertEqual(self.saida.recusados, [], "um servico pediu um destino que o proxy de staging nao deixa")
        self.assertEqual(self.saida.erros + self.modelos.erros + self.chatwoot.erros, [])
        self.assertTrue(all(p.vivo() for p in self.instalacao.processos.values()))
        segredos = {v for n, v in self.instalacao.cofre.items() if n.startswith("KAMBA_SECRET_") and len(v) >= 16}
        segredos |= {v for p in self.doppler.projectos.values() for v in p.values()}
        for nome, processo in self.instalacao.processos.items():
            escrito = processo.registo.read_text(encoding="utf-8", errors="replace")
            self.assertFalse([1 for s in segredos | {self.telefone, self.outro} if s in escrito], f"{nome}: um segredo ou o telefone no registo")


class _SemSeguir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: object) -> None:
        return None
