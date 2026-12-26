"""O stock por ponto na conversa, em `staging` (KAM-391): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, stock_por_ponto

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
FLAGS = {"COM_PONTOS_DE_STOCK": "1", "KAMBA_PONTOS_DE_LEVANTAMENTO": "ligada"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = stock_por_ponto.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_stock_por_ponto()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                stock_por_ponto.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            stock_por_ponto.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: o COM com o stock por ponto e um Vendedor. `defeito` e o que se parte, um de cada vez."""

    def __init__(self, defeito: str = "", *, flags: dict[str, str] = FLAGS, lojas: int = 1, livres: int = 20) -> None:
        self.defeito, self.flags = defeito, flags
        self.lojas = {f"loja{n}": {"id": f"loja{n}", "versao": 1, "nome": f"Loja {n}", "activo": True,
                                   "endereco": "Rua de Ensaio, 1", "horario": []} for n in range(lojas)}
        self.pontos: dict[str, dict] = {}
        #: `ponto: [quantidade, reservada]` do artigo repartido.
        self.partes: dict[str, list[int]] = {}
        self.total, self.reservada, self.versao = livres + 2, 2, 1
        self.numerario = {"chave": "pagamento.numerario_loja", "valor": True, "daLoja": True, "versao": 3}
        self.escolhido: dict[str, str] = {}
        self.feitas: dict[str, str] = {}
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []
        self.nascidos = 0

    # ---------------------------------------------------------------------- o COM

    def artigo(self) -> dict:
        return {"sku": "stg-carregador", "versao": self.versao, "quantidade": self.total, "reservada": self.reservada,
                "pontos": [{"id": i, "quantidade": q, "reservada": r} for i, (q, r) in self.partes.items()]}

    def com(self, rota, **corpo):
        if rota.endswith("store-settings"):
            return {"itens": [dict(self.numerario)]}
        if rota.endswith("update-store-setting"):
            self.numerario.update(valor=corpo["valor"], daLoja=True, versao=corpo["versao"] + 1)
            return None
        if rota.endswith("/pickup-points"):
            return {"pontos": [dict(p) for p in self.lojas.values() if corpo["todos"] or p["activo"]]}
        if rota.endswith("save-pickup-point"):
            ident = corpo["id"] or "norte"
            self.lojas[ident] = {**{k: corpo[k] for k in ("nome", "endereco", "horario", "activo")}, "id": ident,
                                 "versao": corpo["versao"] + 1}
            return self.lojas[ident]
        if rota.endswith("save-stock-point"):
            ident = corpo["id"] or f"stock{len(self.pontos)}"
            self.pontos[ident] = {"id": ident, "versao": corpo["versao"] + 1, "nome": corpo["nome"],
                                  "activo": corpo["activo"], "levantamentoPontoId": corpo["levantamento_ponto_id"]}
            return self.pontos[ident]
        if rota.endswith("split-stock"):
            if self.defeito == "nao junta" and not corpo["pontos"]:
                return {"desfecho": "outra_versao", "artigo": self.artigo()}
            presas = {i: r for i, (_, r) in self.partes.items()}
            self.partes = {p["id"]: [p["quantidade"], presas.get(p["id"], 0)] for p in corpo["pontos"]}
            if self.partes and not presas:  # como a base: as que nao tinham ponto vao para onde ha mais
                max(self.partes.values())[1] = self.reservada
            self.total = sum(q for q, _ in self.partes.values()) or self.total
            self.versao += 1
            if self.defeito == "outro total" and presas and corpo["pontos"]:
                self.total += 1
            return {"desfecho": "gravada", "artigo": self.artigo()}
        return {"pontos": [dict(p) for p in self.pontos.values()], "artigo": self.artigo()}

    def com_artigo(self) -> list[dict]:
        servem = {self.pontos[i]["levantamentoPontoId"] for i, (q, r) in self.partes.items() if q > r}
        return [p for p in self.lojas.values() if p["activo"] and
                (p["id"] in servem or self.defeito == "mostra todas" and self.feitas)]

    # -------------------------------------------------------------- o Assistente

    def resumo(self, contacto) -> None:
        ha = self.com_artigo()
        ponto = self.lojas.get(self.escolhido.get(contacto, ""))
        if ponto is None and (len(ha) == 1 or self.defeito == "nao pergunta"):
            ponto = ha[0]
        if ponto is None:
            self.texto, self.opcoes = "Onde quer levantar?", [f"ponto:{p['id']}" for p in ha]
            return
        self.escolhido[contacto] = ponto["id"]
        self.texto, self.opcoes = f"Levantar em: {ponto['nome']}\nMorada", ["confirm:c1"]

    def receber(self, contacto, mensagem) -> None:
        if mensagem["type"] == "text":
            return self.resumo(contacto)
        toque = mensagem["interactive"]
        prefixo, _, valor = toque[toque["type"]]["id"].partition(":")
        if prefixo == "ponto":
            self.escolhido[contacto] = valor
            return self.resumo(contacto)
        daqui = next(i for i in self.partes if self.pontos[i]["levantamentoPontoId"] == self.escolhido[contacto])
        if self.partes[daqui][0] == self.partes[daqui][1] and self.defeito != "vende duas vezes":
            del self.escolhido[contacto]
            self.texto = "Nesse ponto não há tudo o que pediu. Escolha outro na lista."
            self.opcoes = [f"ponto:{p['id']}" for p in self.com_artigo()]
            return
        self.partes[daqui][1] += 1
        self.reservada += 1
        self.feitas[contacto] = next(i for i in self.partes if i != daqui) if self.defeito == "outro ponto" else daqui
        self.texto, self.opcoes = "Pedido registado.", []

    # ------------------------------------------------------------- a base e o no

    def kubectl(self, *args, **_):
        return mock.Mock(stdout=self.flags.get(str(args[-1]).split("$")[-1].strip('"'), ""), returncode=0)

    def sql(self, texto):
        if "q:de_onde" in texto:
            return [[p] for c, p in self.feitas.items() if f"'{c}'" in texto]
        return [["r", self.texto.encode().hex(), json.dumps([{"id": i, "titulo": i} for i in self.opcoes]).encode().hex()]]

    def correr(self) -> bool:
        no = self

        class Cliente:
            identificado = True  # KAM-394: os dados do cliente nao sao daqui

            def __init__(self):
                no.nascidos += 1
                self.contacto, self.escritas = f"c{no.nascidos}", []
                no.clientes.append(self)

            def consentir(self, _texto):
                pass

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.receber(self.contacto, mensagem)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": "x", "INICIO": time.monotonic(), "Falhou": Falhou, "Cliente": Cliente,
                  "clientes": self.clientes, "sql": self.sql, "kubectl": self.kubectl, "time": mock.Mock(monotonic=time.monotonic),
                  "pods_de": lambda _: ["pod/x-0"], "um": lambda t: str(sum(f"'{c}'" in t for c in self.feitas)),
                  "esperar": lambda f, _s=0: f(),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok and self.emitidos.get(passo, True))}
        exec(jornada.A_REPOR + stock_por_ponto.PECAS, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        espaco["no_com"] = self.com
        try:
            espaco["medir_o_stock_por_ponto"]()
        except Falhou:
            return False
        finally:
            self.por_repor = espaco["POR_REPOR"]
        return True

    def ligados(self) -> list[str]:
        return [p["id"] for p in (*self.lojas.values(), *self.pontos.values()) if p["activo"]]


class TestMedicao(unittest.TestCase):
    def tudo_voltou(self, no: No) -> None:
        self.assertEqual((no.ligados(), no.partes, no.numerario["valor"]), (["loja0"], {}, True))
        # Quem tem encomenda nao fica para a limpeza do G2, que falhava por ele.
        self.assertFalse(set(no.feitas) & {c.contacto for c in no.clientes})

    def test_mede_tudo_e_o_artigo_volta_a_um_so_total(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual((no.total, no.reservada, no.feitas), (22, 3, {"c1": "stock0"}))
        self.assertEqual([c.contacto for c in no.clientes], ["c2", "c3"])
        self.tudo_voltou(no)

    def test_repete_se_com_os_pontos_que_ficaram_desligados(self) -> None:
        no = No()
        self.assertTrue(no.correr())
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual((len(no.pontos), len(no.lojas)), (2, 2))

    def test_cada_defeito_reprova_no_seu_passo_e_tudo_volta(self) -> None:
        for defeito, passo in (("outro total", "o total e a soma"), ("nao pergunta", "o primeiro escolhe"),
                               ("outro ponto", "a reserva sai da loja"), ("vende duas vezes", "a ultima unidade dali"),
                               ("mostra todas", "a ultima unidade dali")):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertEqual([p for p, ok in no.emitidos.items() if not ok], [passo])
                self.tudo_voltou(no)

    def test_um_artigo_que_fica_repartido_diz_se_e_nao_impede_o_resto(self) -> None:
        no = No("nao junta")
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["o stock num so total"])
        self.assertIn("stock por ponto", no.por_repor)
        self.assertFalse(no.lojas["norte"]["activo"])

    def test_sem_a_flag_sem_um_so_ponto_ou_sem_stock_nao_se_reparte(self) -> None:
        for no in (*(No(flags={**FLAGS, f: ""}) for f in FLAGS), No(lojas=2), No(lojas=0), No(livres=2)):
            self.assertFalse(no.correr())
            self.assertEqual((no.total - no.reservada in (2, 20), no.versao, no.feitas), (True, 1, {}))


if __name__ == "__main__":
    unittest.main()
