"""A pilha das jornadas com a loja de ensaio, as encomendas e as flags de `staging` (KAM-473).

A `Pilha` leva a loja de dev e quase nenhuma flag: serve as jornadas da conversa. Esta junta-lhe o que
as medicoes de `tools/k3s_staging` precisam, para correrem em cada PR os mesmos guioes que correm no no:

- a loja e a de `db/loja_staging.py`, com os mesmos artigos, a conta manual e um confirmador;
- os processos que faltam: o COM, o IDX e a ponte dele, a ponte do AGR, o PAY e os dois consumidores do COM;
- **as flags leem-se do compose de `staging`** (`fonte.ler`), e nao se copiam: uma flag que la se ligue
  liga-se aqui no mesmo PR.

O que **nao** e de `staging`, e porque:

- o `KAMBA_ENV` e `dev`: os outros exigem no arranque o armazenamento e o cofre;
- o *screening* de cada artigo da loja e uma decisao gravada na base: o modelo so sabe ler os que as medicoes
  `variantes` e `assistente-no-painel` criam (KAM-389, KAM-526);
- o modelo e o `ModeloFalso`, e o destino dele esta autorizado na base: `staging` usa a excepcao dos dados ficticios;
- o ProxyPay fica por ligar, como em qualquer ambiente sem a conformidade dele.
"""

from __future__ import annotations

import base64
import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ligacao
import loja_staging as loja
import subscricoes
import yaml
from tests_entrada import node
from tests_integracao.base import lancar_python, porta_livre, url_da_base
from tests_jornadas.pilha import RAIZ, Pilha

if str(RAIZ / "tools") not in sys.path:
    sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import assistente_no_painel, ficha, fonte, variantes  # noqa: E402

#: Os identificadores da Meta desta loja. Ficticios.
NUMERO = "120000000473001"
CONTA_DA_META = "100000000473001"
INSTRUCOES = "Transferencia para a conta de ensaio da loja. Envie o comprovativo por aqui."

#: Os artigos que as medicoes `variantes` e `assistente-no-painel` criam: os unicos nomes que o `ModeloFalso` classifica.
NOMES_DAS_MEDICOES = (
    re.search(r'^NOME = "(.+)"$', variantes.MEDICAO, re.M)[1],
    re.search(r'^PRODUTO = "(.+)"$', assistente_no_painel.MEDICAO, re.M)[1],
)

#: O rotulo do processo na pilha e o nome do servico no compose, quando diferem.
SERVICOS = {
    "entrada": "worker-canal-entrada",
    "hnd": "worker-canal-hnd",
    "consumidor": "worker-canal-consumidor",
    "publicador": "worker-canal-publicador",
    "agr-shim": "worker-canal-agr-shim",
    "ponte-idx": "worker-canal-ponte-idx",
    "ponte-agr": "worker-canal-ponte-agr",
}
#: O que a `Pilha` liga a mao para as jornadas dela. Aqui vale o que `staging` disser.
DAS_JORNADAS = ("KAMBA_CONTINUAR_ESCRITO", "KAMBA_TEXTOS_DA_PAUSA", "KAMBA_TEMPLATE_RETOMAR")
#: Entre duas voltas dos lembretes. Em `staging` sao cinco minutos.
ENTRE_VOLTAS_S = 5
#: Os consumidores do `onboarding-lote`, que nao corre aqui. Com a subscricao activa, a limpeza de cada guiao
#: esperava tres minutos por eles e recusava-se a apagar.
SEM_PROCESSO = ("painel", "trust")
#: O que o modelo real sempre deixou passar: uma saudacao, uma pergunta por artigos e um pedido de compra.
PASSA_SEMPRE = re.compile(r"\bol[aá]\b|\b(tem|h[aá])\b|\bquero (comprar|os?|as?|\d+)\b", re.IGNORECASE)


def e_flag(nome: str, valor: str) -> bool:
    """Uma flag de funcionalidade, e nao uma porta, um endereco ou o nome de um consumidor."""
    return valor == "ligada" or (nome.startswith("COM_") and not nome.startswith("COM_PAGAMENTOS_"))


def flags_de_staging() -> dict[str, dict[str, str]]:
    """As flags ligadas em cada servico do compose de `staging`."""
    return {
        nome: {k: v for k, v in servico.literais.items() if e_flag(k, v)}
        for nome, servico in fonte.ler(RAIZ).items()
    }


def flags_do_job(nome: str) -> dict[str, str]:
    """As flags ligadas de um `CronJob` de `staging`, lidas do `jobs.yaml`."""
    jobs = yaml.safe_load((RAIZ / "infra" / "k3s" / "staging" / "jobs.yaml").read_text(encoding="utf-8"))["jobs"]
    job = next(j for j in jobs if j["nome"] == nome)
    return {k: v for k, v in job["ambiente"].items() if e_flag(k, str(v))}


class ModeloFalso:
    """O LiteLLM em memoria, a responder o pior caso que o modelo real ja deu.

    A guarda diz `out_of_domain`, que foi o que barrou «tira o carregador» em `staging` (KAM-392): um
    passo da compra que dependa do modelo para nao ser barrado falha aqui. So passam uma saudacao, uma
    pergunta por artigos e um pedido de compra («quero 2 cabos USB»), que as regras deixam ao modelo e o
    real nunca barrou nas medicoes. `perguntas` conta as chamadas.
    """

    def __init__(self) -> None:
        self.perguntas = 0
        falso = self

        class Tratador(BaseHTTPRequestHandler):
            def log_message(self, *_args) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                corpo = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                falso.perguntas += 1
                sistema = str((corpo.get("messages") or [{}])[0].get("content"))
                pedido = str((corpo.get("messages") or [{}])[-1].get("content"))
                guarda = "ok" if PASSA_SEMPRE.search(pedido) else "out_of_domain"
                if "Classificas produtos" in sistema and any(nome in pedido for nome in NOMES_DAS_MEDICOES):
                    palavra = json.dumps({"decisao": "permitida", "confianca": 0.99})
                else:
                    palavra = "outro" if "intencao" in sistema else "nenhum" if "opcoes" in sistema else guarda
                dados = json.dumps({
                    "id": "falso", "object": "chat.completion", "model": corpo.get("model"),
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": palavra}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
                }).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

        self._servidor = ThreadingHTTPServer(("127.0.0.1", 0), Tratador)
        self.base = f"http://127.0.0.1:{self._servidor.server_address[1]}"
        threading.Thread(target=self._servidor.serve_forever, daemon=True).start()

    def parar(self) -> None:
        self._servidor.shutdown()
        self._servidor.server_close()


class PilhaDaLoja(Pilha):
    LOJA = loja
    #: Outra conta: a base recusa a mesma em dois *tenants*, e a loja de dev pode la estar.
    CONTA = {"account_id": 473, "inbox_id": 473, "bot_id": 473, "provider_user_id": 473}

    #: Os avisos ao dono juntam-se em segundos, e nao em cinco minutos (KAM-434).
    MODULO_DO_AGR = "db.tests_jornadas.agr_apressado"

    def __init__(self) -> None:
        # Um rotulo que nao esteja aqui levanta: uma flag que se perca pelo nome nao se via.
        self._de_staging = {**flags_de_staging(), "lembretes": flags_do_job("lembretes")}
        self.modelo = ModeloFalso()
        self.porta_do_com = porta_livre()
        self._parou = threading.Event()
        #: Quem o tem corre a volta dos lembretes sozinho: a medicao da noite nao pode ter outra pelo meio.
        self.trinco = os.path.join(tempfile.mkdtemp(prefix="kamba-g1-"), "lembretes")
        self._lembretes: threading.Thread | None = None
        try:
            super().__init__()
        except BaseException:
            self.modelo.parar()
            raise

    def _ambiente_de(self, rotulo: str, extra: dict[str, str]) -> dict[str, str]:
        return super()._ambiente_de(rotulo, {k: v for k, v in extra.items() if k not in DAS_JORNADAS})

    def _flags(self, rotulo: str) -> dict[str, str]:
        com = f"http://127.0.0.1:{self.porta_do_com}"
        proprias = {
            "agr": {
                "KAMBA_COM_URL": com,
                "KAMBA_LLM_PROXY_URL": self.modelo.base,
                "KAMBA_LLM_DIR": str(RAIZ / "llm" / "staging"),
                f"KAMBA_SECRET_LITELLM_VIRTUAL_KEY__{loja.TENANT.replace('-', '_')}": "sk-ensaio",
                "KAMBA_SECRET_LITELLM_SCREENING_KEY": "sk-ensaio",
            },
        }
        return {**self._de_staging[SERVICOS.get(rotulo, rotulo)], **proprias.get(rotulo, {})}

    # -- a semente -------------------------------------------------------

    def _semear_a_loja(self, como, kid: str) -> None:
        # A conta nasce antes da activacao, como em `staging` (ADR-L013 (q)).
        loja.semear_base(como, kid, NUMERO, CONTA_DA_META, activar=False)
        loja.criar_conta_manual(como, INSTRUCOES)
        loja.semear_base(como, kid, NUMERO, CONTA_DA_META)
        loja.conferir_base(como, NUMERO, CONTA_DA_META)
        with como("identity") as c:
            # Sem dono, uma declaracao de pagamento nao se faz. Em `staging` promove-o o `loja_staging.py dono`.
            c.execute("SELECT platform.definir_dono(%s, 'provisionamento', true)", (loja.DONO,))
        with como("batch") as c:
            c.execute(
                "INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel) VALUES (%s, %s, 'dono') "
                "ON CONFLICT (tenant_id, contact_id) DO NOTHING",
                (loja.TENANT, loja.DONO),
            )
        # Fora de `staging` a excepcao dos dados ficticios nao existe, e sem destino o AGR nao chega ao modelo falso.
        self.admin.cursor().execute(
            "INSERT INTO platform.tenant_destinations (tenant_id, provider, country, purpose, status, apd_ref, "
            " contrato_ref, retencao_zero, sem_treino, autorizado_em) "
            "SELECT %s, 'anthropic', 'US', finalidade, 'autorizado', 'ensaio', 'ensaio', true, true, "
            " now() - interval '1 day' FROM unnest(ARRAY['conversa', 'classificacao_de_catalogo']) finalidade",
            (loja.TENANT,),
        )
        migrador = ligacao.ligar("migrator")
        try:
            subscricoes.semear(migrador)
            migrador.cursor().execute(
                "UPDATE platform.evt_subscricoes SET activo = false WHERE consumer = ANY(%s)", (list(SEM_PROCESSO),)
            )
            # KAM-526: a unica coisa que o consumidor `painel` faz e dizer que a resposta chegou. Aqui di-lo a base.
            migrador.cursor().execute(
                "CREATE FUNCTION platform.ensaio_entrega_ao_painel() RETURNS trigger LANGUAGE plpgsql AS "
                "$$ BEGIN NEW.entregue_at := now(); RETURN NEW; END $$;"
                "CREATE TRIGGER ensaio_entrega_ao_painel BEFORE INSERT ON platform.agent_replies "
                "FOR EACH ROW WHEN (NEW.canal = 'painel') EXECUTE FUNCTION platform.ensaio_entrega_ao_painel()"
            )
            migrador.commit()
        finally:
            migrador.close()

    def _chamar_o_com(self) -> loja.Chamar:
        return loja.chamar_com(self.ambiente["KAMBA_SECRET_COM_INTERNAL_TOKEN"], f"http://127.0.0.1:{self.porta_do_com}")

    def repor_o_stock(self) -> None:
        """O que o `loja_staging` faz a cada instalacao. As compras de todos os guioes nao cabem nas 20 unidades."""
        with loja.ligacoes() as como:
            loja.semear_catalogo(como, self._chamar_o_com())

    def _semear_o_catalogo(self) -> None:
        chamar = self._chamar_o_com()
        with loja.ligacoes() as como:
            for sku, nome, preco in loja.OFERTAS:
                loja._ok(chamar, "/internal/upsert-product-draft", {
                    "sku": sku, "nome": nome, "preco_tipo": "fixo", "preco_minor": str(preco),
                    "stock_modo": loja.STOCK_MODO, "categoria": loja.CATEGORIA,
                })
                decisao = loja._ok(chamar, "/internal/screen", {
                    "sujeito_tipo": "produto", "sujeito_ref": sku, "textos": [nome],
                    "finalidade": "classificacao_de_catalogo", "prazo_ms": 20_000,
                })
                with como("batch") as c:
                    c.execute(
                        "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, "
                        " regras, versao_politica, origem, conteudo_sha256) VALUES (%s, 'produto', %s, 'permitida', "
                        " ARRAY['pilha_da_loja'], %s, 'humano', platform.conteudo_sha256_do_produto(%s, %s))",
                        (loja.TENANT, sku, decisao["versao_politica"], loja.CATEGORIA, nome),
                    )
            self._aprovar_a_ficha(como, chamar)
            loja.semear_catalogo(como, chamar)
            loja.esperar_indice(como, 60)

    def _aprovar_a_ficha(self, como, chamar) -> None:
        """KAM-388: a ficha que a medicao escreve. Os textos vao pela ordem do `produtos/ficha.ts`."""
        d = ficha.DETALHES
        linhas = "; ".join(f"{c['nome']}: {c['valor']}" for c in d["caracteristicas"])
        nome = next(n for sku, n, _ in loja.OFERTAS if sku == ficha.SKU)
        loja._ok(chamar, "/internal/screen", {
            "sujeito_tipo": "produto", "sujeito_ref": ficha.SKU, "textos": [nome, d["descricao"], linhas, d["garantia"]],
            "finalidade": "classificacao_de_catalogo", "prazo_ms": 20_000,
        })
        with como("batch") as c:
            c.execute(
                "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
                " versao_politica, origem, conteudo_sha256) SELECT tenant_id, sujeito_tipo, sujeito_ref, 'permitida', "
                " regras, versao_politica, 'humano', conteudo_sha256 FROM platform.screening_decision "
                " WHERE tenant_id = %s AND sujeito_ref = %s ORDER BY criado_at DESC, id DESC LIMIT 1",
                (loja.TENANT, ficha.SKU),
            )

    # -- os processos ----------------------------------------------------

    def _arrancar(self) -> None:
        # As pontes e o COM entram na mesma ordem de `staging`: a base, o COM, e quem o chama.
        idx = secrets.token_hex(16)
        self.ambiente.update({
            "KAMBA_SECRET_SEGREDO_INTENTS": self.ambiente["KAMBA_SECRET_KEK_CONTACT_DEK"].replace("kek-", "intents-", 1),
            "KAMBA_SECRET_IDX_INTERNAL_TOKEN": idx,
            "KAMBA_SECRET_AGR_SCREENING_TOKEN": secrets.token_hex(16),
        })
        self._servir("services/com", "src/server.ts", "com", {
            "KAMBA_COM_DB_URL": url_da_base("app"), "KAMBA_COM_IDENTITY_DB_URL": url_da_base("identity"),
            "KAMBA_AGR_URL": f"http://127.0.0.1:{self.porta_do_agr}",
        }, "PORT", self.porta_do_com)
        super()._arrancar()
        porta = porta_livre()
        processo = lancar_python("kamba_core.idx", self._ambiente_de("idx", {"IDX_PORT": str(porta), "HOST": "127.0.0.1"}),
                                 "idx", porta)
        self.processos.append(processo)
        self._esperar(processo, porta)
        ponte = "src/ponte.ts"
        for rotulo, consumidores, alvo, segredo in (
            ("ponte-idx", "idx", porta, "idx_internal_token"),
            ("ponte-agr", "agr_vendedor,agr_servicos", self.porta_do_agr, "agr_internal_token"),
        ):
            self._servir("services/worker-canal", ponte, rotulo, {
                "KAMBA_REDIS_URL": node.url_da_fila(), "KAMBA_PONTE_CONSUMERS": consumidores,
                "KAMBA_PONTE_ALVO": f"http://127.0.0.1:{alvo}", "KAMBA_PONTE_SEGREDO": segredo,
            }, "PONTE_PORT")
        self._servir("services/pay", "src/server.ts", "pay", {
            "KAMBA_PAY_DB_URL": url_da_base("pay_encomendas"), "KAMBA_PAY_HOOKS_DB_URL": url_da_base("pay_hooks"),
        })
        consumidor = "src/payments/consumidor.ts"
        self._servir("services/com", consumidor, "com-pagamentos", {
            "COM_PAGAMENTOS_MODO": "pagamentos", "KAMBA_COM_PAGAMENTOS_CONSUMER": "com_pagamentos",
            "KAMBA_COM_DB_URL": url_da_base("app"), "KAMBA_COM_OPS_DB_URL": url_da_base("batch"),
        }, "COM_PAGAMENTOS_PORT")
        self._servir("services/com", consumidor, "com-reembolsos", {
            "COM_PAGAMENTOS_MODO": "reembolsos", "KAMBA_COM_PAGAMENTOS_CONSUMER": "com_reembolsos",
            "KAMBA_REEMBOLSOS": "ligada",
            "KAMBA_PAY_DB_URL": node.url_da_base("pay"), "KAMBA_COM_OPS_DB_URL": url_da_base("batch"),
        }, "COM_PAGAMENTOS_PORT")
        # O painel nao corre: as medicoes so usam o ambiente dele, para chamar o COM e o AGR como ele os chama.
        self._ambiente_de("onboarding-web", {
            "ONBOARDING_COM_INTERNO_URL": f"http://127.0.0.1:{self.porta_do_com}",
            "KAMBA_AGR_URL": f"http://127.0.0.1:{self.porta_do_agr}",
            "ONBOARDING_APP_DB_URL": node.url_da_base("app"),
        })
        # O lote tambem nao: a `avisos-por-sms` corre a volta dele num processo seu (KAM-483).
        self._ambiente_de("onboarding-lote", {
            "KAMBA_AMBIENTE": "dev", "KAMBA_LOTE_DB_URL": url_da_base("batch"),
            "KAMBA_LOTE_APP_DB_URL": url_da_base("app"),
            "KAMBA_QUEUE_URL": node.url_da_fila(),
            "KAMBA_SECRET_KEK_CONTACTO_DONO": self.ambiente["KAMBA_SECRET_KEK_CONTACT_DEK"].replace("kek-", "dono-", 1),
            "KAMBA_SECRET_PEPPER_SMS_DESTINO": base64.b64encode(secrets.token_bytes(32)).decode(),
        })
        self._semear_o_catalogo()
        self._lembretes = threading.Thread(target=self._varrer_os_lembretes, daemon=True)
        self._lembretes.start()

    def _varrer_os_lembretes(self) -> None:
        """O `CronJob` dos lembretes, com as flags dele, de poucos em poucos segundos em vez de cinco minutos."""
        ambiente = self._ambiente_de("lembretes", {
            "KAMBA_COM_DB_URL": url_da_base("app"), "KAMBA_COM_OPS_DB_URL": url_da_base("batch"),
        })
        while not self._parou.wait(ENTRE_VOLTAS_S):
            with open(self.trinco, "w") as trinco:
                fcntl.flock(trinco, fcntl.LOCK_EX)
                subprocess.run(["node", "services/com/src/lembretes/varrer.ts"], cwd=RAIZ,
                               env={**os.environ, **ambiente}, capture_output=True, timeout=60)
            # KAM-432: o `CronJob` do prazo da resposta da loja.
            subprocess.run(["node", "services/com/src/orders/varrer_prazo_do_dono.ts"], cwd=RAIZ,
                           env={**os.environ, **ambiente}, capture_output=True, timeout=60)
            # KAM-433: a volta do `onboarding-lote`, que aqui nao corre, para a segunda pessoa passar a contar.
            subprocess.run(["node", "services/onboarding-web/tests/apoio/volta_do_registo.ts"], cwd=RAIZ,
                           env={**os.environ, "KAMBA_LOTE_DB_URL": url_da_base("batch")}, capture_output=True, timeout=60)

    def _servir(self, pasta: str, guiao: str, rotulo: str, extra: dict[str, str], variavel: str = "PORT",
                porta: int | None = None) -> None:
        porta = porta or porta_livre()
        self._esperar(self._node(pasta, guiao, {**extra, variavel: str(porta), "HOST": "127.0.0.1"}, rotulo, porta), porta)

    def parar(self) -> None:
        self._parou.set()
        if self._lembretes is not None:
            self._lembretes.join(60)
        super().parar()
        self.modelo.parar()

    # -- o que o `kubectl` falso precisa de saber ---------------------------

    def estado(self) -> str:
        """Para o `kubectl_falso.py`: o contentor da base, e o ambiente e o registo de cada servico, em JSON."""
        nomes = {SERVICOS.get(rotulo, rotulo): ambiente for rotulo, ambiente in self.ambientes.items()}
        # `kamba-<rotulo>-<acaso>.log`
        rotulos = {p.registo.stem.removeprefix("kamba-").rsplit("-", 1)[0]: str(p.registo) for p in self.processos}
        registos = {SERVICOS.get(rotulo, rotulo): registo for rotulo, registo in rotulos.items()}
        self.chatwoot.hnd = (self.porta_do_hnd, self.LOJA.TENANT, self.segredo_do_bot)
        return json.dumps({"contentor": os.environ["KAMBA_GATE_CONTENTOR"], "servicos": nomes, "registos": registos,
                           "chatwoot": self.chatwoot.base})
