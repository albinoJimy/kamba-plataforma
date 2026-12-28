"""A resposta da loja a um pedido em `staging` (KAM-432): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import contextlib
import json
import time
import types
import unittest
from unittest import mock

from k3s_staging import aplicar, aprovacao_do_dono, carrinho, consulta, conversa, jornada, pagamento, preparacao, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
DEFINICOES = ("encomendas.aprovar", "encomendas.aprovacao_prazo_min", "pagamento.numerario_loja")


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = aprovacao_do_dono.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_aprovacao()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                aprovacao_do_dono.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            aprovacao_do_dono.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: uma encomenda por cliente, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, flag: str = "1") -> None:
        self.defeito, self.flag = defeito, flag
        self.definicoes = {c: {"chave": c, "valor": None, "daLoja": False, "versao": 0} for c in DEFINICOES}
        self.encomendas: dict[str, dict] = {}
        self.saidas: list[tuple[str, str]] = []
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []

    def com(self, rota, **corpo):
        nome = rota.removeprefix("/internal/")
        if nome == "pickup-points":
            return {"pontos": [{"endereco": "Rua de Ensaio"}]}
        if nome == "store-settings":
            return {"itens": [dict(d) for d in self.definicoes.values()]}
        if nome == "update-store-setting":
            d = self.definicoes[corpo["chave"]]
            assert corpo["versao"] == d["versao"], corpo
            if self.defeito != "nao repoe" or d["versao"] == 0:
                d.update(valor=corpo["valor"], daLoja=corpo["valor"] is not None, versao=d["versao"] + 1)
            return d
        assert nome == "decide-order" and corpo["aceite"] is False, nome
        contacto, e = next((c, x) for c, x in self.encomendas.items() if x["id"] == corpo["order_id"])
        e.update(estado="cancelada", resposta="recusada")
        if self.defeito != "cliente sem razao":
            self.saidas.append((contacto, "A loja está fechada, e não aceitou o seu pedido. Não tem nada a pagar."))
        return {"desfecho": "recusada"}

    def aceitar(self, contacto, e) -> None:
        if e["resposta"] == "recusada" and self.defeito != "aceita o recusado":
            self.texto = f"O pedido {e['numero']} já tinha sido recusado, e nada mudou."
            return
        if e["resposta"] == "confirmada" and self.defeito != "cobra duas vezes":
            self.texto = f"O pedido {e['numero']} já tinha sido aceite, e nada mudou."
            return
        e.update(resposta="confirmada", reservas=0 if self.defeito == "sem reserva" else 1)
        e["cobrancas"].append("emitida")
        self.saidas.append((contacto, f"A loja aceitou o seu pedido. Pedido: {e['numero']} Valor: 3 000 Kz"))
        self.texto = f"Pedido {e['numero']} aceite."

    def receber(self, contacto, mensagem) -> None:
        self.opcoes = []
        e = self.encomendas.get(contacto)
        if mensagem["type"] == "text":
            if "comprar" in mensagem["text"]["body"]:
                self.texto, self.opcoes = "Total: 3 000 Kz.", [("confirm:c1", "Confirmar")]
            elif e is not None:
                self.texto = "A loja ainda não respondeu ao seu pedido."
                if self.defeito == "oferece pagar":
                    self.opcoes = [(f"pagar:{e['numero']}", "Ver como pagar")]
            return
        ident = mensagem["interactive"][mensagem["interactive"]["type"]]["id"]
        if ident.startswith("aprov:sim:"):
            comprador, e = next((c, x) for c, x in self.encomendas.items() if x["id"] == ident.split(":")[2])
            self.aceitar(comprador, e)
            return
        n = len(self.encomendas) + 1
        e = self.encomendas[contacto] = {
            "id": f"e{n}", "numero": f"PED0000{n}", "estado": "criada", "resposta": "pendente", "reservas": 0,
            "cobrancas": ["emitida"] if self.defeito == "cobra antes" else []}
        self.texto = f"O seu pedido ficou registado. Falta a loja aceitá-lo. Pedido: {e['numero']} Resposta da loja até: hoje"
        if self.defeito != "dono sem aviso":
            valor = " 3 000 Kz" if self.defeito == "aviso com valor" else ""
            self.saidas.append(("dono", f"Novo pedido por aceitar: {e['numero']}{valor}"))

    def de(self, texto):
        return next(((c, x) for c, x in self.encomendas.items() if f"'{x['id']}'" in texto or f"'{c}'" in texto), (None, None))

    def sql(self, texto):
        contacto, e = self.de(texto)
        if "q:passa-o-prazo" in texto:
            if self.defeito != "a tarefa nao corre":
                e.update(estado="cancelada", resposta="expirada")
                if self.defeito != "expira calado":
                    self.saidas.append((contacto, "A loja não confirmou o seu pedido."))
            return []
        if "q:resposta" in texto:
            return [[e["estado"], e["resposta"]]]
        if "q:encomenda*/" in texto:
            return [[e["id"], e["numero"]]] if e else []
        if "q:meios" in texto:
            return [[e["numero"], "", ",".join(f"manual:{c}" for c in e["cobrancas"])]] if e else []
        if "q:saidas" in texto:
            return [[s.encode().hex()] for c, s in self.saidas if f"'{c}'" in texto]
        opcoes = [{"id": i, "titulo": t} for i, t in self.opcoes]
        return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]

    def um(self, texto):
        _, e = self.de(texto)
        if "q:relogio" in texto:
            self.saidas = []  # as saidas de antes ja nao contam
        if "q:encomendas" in texto:
            return "1" if e else "0"
        return str(e["reservas"]) if "q:reservas" in texto else "2026-12-27"

    def correr(self) -> bool:
        no = self

        class Cliente:
            def __init__(self, contacto=None):
                self.escritas = []
                self.contacto = contacto or f"c{len(no.clientes) + 1}"
                if contacto is None:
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
                  "clientes": self.clientes, "sql": self.sql, "um": self.um, "esperar": lambda f, _s=0: f(),
                  "time": mock.Mock(monotonic=time.monotonic),
                  "dono_desviado": lambda: contextlib.nullcontext(types.SimpleNamespace(ficticio=Cliente("dono"))),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok))}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO  # noqa: S102 - o guiao e nosso
             + preparacao.MEDICAO + aprovacao_do_dono.MEDICAO, espaco)
        espaco.update(no_com=self.com, flag_do_pod=lambda *_: self.flag)
        try:
            espaco["medir_a_aprovacao"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_as_definicoes_e_nao_deixa_os_contactos_a_limpeza(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual([e["resposta"] for e in no.encomendas.values()], ["confirmada", "recusada", "expirada"])
        self.assertEqual([(d["valor"], d["daLoja"]) for d in no.definicoes.values()], [(None, False)] * 3)
        self.assertEqual(no.clientes, [])

    def test_cada_defeito_reprova_no_passo_dele(self) -> None:
        for passo, defeito in (
            ("a aceitar: nada se cobra", "cobra antes"),
            ("a aceitar: o dono sabe", "dono sem aviso"),
            ("a aceitar: o dono sabe", "aviso com valor"),
            ("a consulta enquanto espera", "oferece pagar"),
            ("a cobranca nasce", "sem reserva"),
            ("o segundo toque", "cobra duas vezes"),
            ("o cliente ouve a razao", "cliente sem razao"),
            ("o botao do WhatsApp depois do painel", "aceita o recusado"),
            ("o prazo acaba", "a tarefa nao corre"),
            ("o cliente ouve que acabou", "expira calado"),
            ("reposicao", "nao repoe"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)

    def test_sem_a_flag_nao_compra(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(no.encomendas, {})


if __name__ == "__main__":
    unittest.main()
