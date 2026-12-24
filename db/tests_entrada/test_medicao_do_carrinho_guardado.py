"""O guiao da medicao do carrinho guardado (`tools/k3s_staging/carrinho_guardado.py`) contra a base, com o COM de producao.

O ensaio do guiao com um no falso (`tools/k3s_staging/tests/test_carrinho_guardado.py`) nao fala com a base, e as
primeiras medicoes do KAM-400 e do KAM-438 pararam em `staging` por defeitos do guiao que so ela mostra (2026-12-24).
Aqui o SQL dele corre na base, o carrinho e o preco passam pelo COM, o lembrete e o do *job*, e de noite corre o mesmo
comando que o guiao manda ao Pod. O que se finge e o cluster, o Assistente, o envio, e a hora a que o *job* adia.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import types
import uuid
from pathlib import Path

from tests_entrada import node
from tests_entrada.test_carrinho_guardado import FLAGS, ComCarrinhos

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import carrinho, carrinho_guardado, jornada, stock  # noqa: E402

ARTIGOS = {"stg-carregador": ("Carregador de parede", 600_000), "stg-cabo": ("Cabo USB tipo C", 250_000)}


class Falhou(Exception):
    pass


class TestMedicaoDoCarrinhoGuardado(ComCarrinhos):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        # Como em `staging`: com a identificacao ligada, o guiao da antes o nome e o numero (KAM-394).
        return super().lancar_com({
            "COM_STOCK_DO_DONO": "1", "KAMBA_IDENTIFICACAO_DO_CLIENTE": "ligada",
            "KAMBA_COM_IDENTITY_DB_URL": node.url_da_base("identity"), **node.chaves_de_identidade(), **segredos,
        })

    def nova_loja(self) -> None:
        super().nova_loja()
        self.passos: dict[str, bool] = {}
        self.guardado_id: str | None = None
        self.draft, self.linhas = uuid.uuid4().hex, {}
        for sku, (nome, preco) in ARTIGOS.items():
            self.cursor.execute(
                "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, "
                " stock_quantidade, estado) VALUES (%s, %s, %s, 'fixo', %s, 'garantido', 9, 'publicado')",
                (self.tenant, sku, nome, preco))

    # ----------------------------------------------------------- o Assistente, fingido

    def preco(self, sku: str) -> int:
        self.cursor.execute("SELECT preco_minor FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s", (self.tenant, sku))
        return int(self.cursor.fetchone()[0])

    def dizer(self, texto: str, botoes: dict[str, str]) -> None:
        self.cursor.execute(
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, criado_at) "
            "SELECT tenant_id, %s, contact_id, id, 'whatsapp', %s, %s::jsonb, clock_timestamp() FROM platform.conversations "
            " WHERE tenant_id = %s",
            (uuid.uuid4().hex, texto, json.dumps([{"id": i, "titulo": t} for t, i in botoes.items()]), self.tenant))

    def resumo(self, aviso: str = "") -> None:
        """Guarda como o Assistente guarda a cada mudanca, e mostra os artigos com o preco de agora."""
        precos = {sku: self.preco(sku) for sku in self.linhas}
        codigo, resposta = self.chamar("save-cart", {
            "contact_id": self.contacto, "guardado_id": self.guardado_id, "draft_id": self.draft,
            "total_minor": str(sum(precos[s] * q for s, q in self.linhas.items())),
            "linhas": [{"sku": s, "qty": q, "preco_minor": str(precos[s])} for s, q in self.linhas.items()]})
        self.assertEqual(codigo, 200, resposta)
        self.guardado_id = resposta["valor"]["guardadoId"]
        artigos = "\n".join(f"{ARTIGOS[s][0]} {precos[s] // 100:,} Kz".replace(",", " ") for s in self.linhas)
        self.dizer(f"{aviso}\n{artigos}", {"Confirmar": f"confirm:{uuid.uuid4().hex}"})

    def receber(self, mensagem: dict) -> None:
        self.cursor.execute("UPDATE platform.conversations SET last_inbound_at = now(), window_expires_at = now() + "
                            "interval '24 hours' WHERE tenant_id = %s", (self.tenant,))
        if mensagem["type"] == "interactive":
            _, accao, guardado = mensagem["interactive"]["button_reply"]["id"].split(":")
            self.assertEqual((accao, self.largar(guardado)), ("largar", True))
            self.guardado_id, self.draft, self.linhas = None, uuid.uuid4().hex, {}
            return self.dizer("Larguei o carrinho.", {})
        dito = mensagem["text"]["body"]
        if dito == "cancelar":
            self.assertTrue(self.largar(self.guardado_id))
            return self.dizer("Larguei o carrinho.", {})
        if dito == "ola":
            lido = self.ler()
            if lido is None:
                return self.dizer("Em que posso ajudar?", {})
            self.guardado_id = lido["guardadoId"]
            self.linhas = {x["sku"]: x["qty"] for x in lido["linhas"]}
            mudou = any(int(x["precoMinor"]) != self.preco(x["sku"]) for x in lido["linhas"])
            return self.resumo("O preço mudou." if mudou else "")
        self.linhas["stg-carregador" if "carregador" in dito else "stg-cabo"] = 2 if "2" in dito else 1
        return self.resumo()

    # ------------------------------------------------------------------ o que o guiao ve

    def sql(self, texto: str) -> list[list[str]]:
        if "q:enviado" in texto:  # o consumidor `outbound` nao corre aqui, mas a consulta tem de ser valida
            self.cursor.execute(texto.replace("%", "%%"))
            return [["1", "failed", "131026"] for chave, *_ in self.respostas() if chave.endswith(":reminder:carrinho")]
        for instrucao in filter(str.strip, texto.split(";")):  # o `psql` leva varias de uma vez, e o *driver* uma
            self.cursor.execute(instrucao.replace("%", "%%"))
        if self.cursor.description is None:
            return []
        return [["" if v is None else str(v) for v in linha] for linha in self.cursor.fetchall()]

    def um(self, texto: str) -> str:
        if "q:noite" in texto or "q:mudanca" in texto:
            self.sql(texto)
            return "t" if self.noite and "q:noite" in texto else "f"
        return next((linha[0] for linha in self.sql(texto)), "")

    def kubectl(self, *args, entrada: str = "", tempo: int = 0, **_):
        if "exec" not in args or "/bin/sh" not in args:
            return types.SimpleNamespace(stdout="ligada", returncode=0)
        self.voltas_a_mao += 1
        return subprocess.run(args[args.index("/bin/sh"):], cwd=RAIZ, input=entrada, timeout=tempo, capture_output=True, text=True,
                              env={**os.environ, **FLAGS, "KAMBA_ENV": "dev", "KAMBA_COM_DB_URL": node.url_da_base("app")})

    def esperar(self, condicao, *_):
        if not condicao() and not self.correu_o_job:
            self.correu_o_job = True
            if self.noite:  # o que o *job* deixa de noite; quem o decide mede-se em `services/com/tests/carrinhos.test.ts`
                self.cursor.execute(
                    "UPDATE platform.reminders SET motivo = 'HORAS_DE_SILENCIO', proxima_at = now() + interval '8 hours' "
                    " WHERE tenant_id = %s AND estado = 'pendente'", (self.tenant,))
            else:
                self.volta()
        return condicao()

    def no_com(self, rota: str, **corpo):
        codigo, resposta = self.chamar(rota.removeprefix("/internal/"), corpo, actor="dono")
        self.assertEqual(codigo, 200, resposta)
        return resposta["valor"]

    def medir(self, *, noite: bool) -> None:
        self.noite, self.voltas_a_mao, self.correu_o_job = noite, 0, False
        ensaio = self

        class Cliente:
            contacto = ensaio.contacto

            def __init__(self) -> None:
                self.escritas: list[str] = []

            def consentir(self, _texto: str) -> None:
                ensaio.consentir()

            def enviar(self, mensagem: dict) -> None:
                self.escritas.append(ensaio.um("SELECT clock_timestamp()"))
                ensaio.receber(mensagem)

            def exigir_saida(self, _rotulo: str) -> None: ...

        espaco = {
            "json": json, "base64": base64, "time": time, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": self.tenant,
            "TRACO": uuid.uuid4().hex, "Falhou": Falhou, "Cliente": Cliente, "sql": self.sql, "um": self.um,
            "kubectl": self.kubectl, "esperar": self.esperar, "FINAIS": ("recusado",), "de": lambda _l: "recusado",
            "emitir": lambda passo, ok, **_: self.passos.__setitem__(passo, ok),
        }
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + carrinho_guardado.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        # O `com` deste ensaio nao liga a identificacao do cliente (KAM-394), e o guiao pergunta por ela.
        espaco.update(no_com=self.no_com, flag_do_pod=lambda _d, nome: "" if nome == "KAMBA_IDENTIFICACAO_DO_CLIENTE" else "ligada")
        espaco["medir_o_guardado"]()

    def assertMedida(self, *passos: str) -> None:
        self.assertTrue(all(self.passos.values()), self.passos)
        self.assertLessEqual({"volta com o preco de agora", "chega a Meta uma vez", "Esvaziar carrinho larga-o",
                              "cancelar cala o lembrete", "reposicao", *passos}, set(self.passos))
        self.assertEqual(self.preco("stg-cabo"), ARTIGOS["stg-cabo"][1])
        self.assertEqual([estado for _, estado in self.carrinhos()], ["largado", "largado"])

    def test_de_dia_mede_inteira_com_o_job(self) -> None:
        self.medir(noite=False)
        self.assertMedida("o job escreve o lembrete")
        self.assertEqual(self.voltas_a_mao, 0)

    def test_de_noite_mede_inteira_com_o_comando_do_pod(self) -> None:
        self.medir(noite=True)
        self.assertMedida("de noite o job adia o lembrete", "o lembrete escreve-se sem a regra da noite")
        self.assertEqual(self.voltas_a_mao, 1)
