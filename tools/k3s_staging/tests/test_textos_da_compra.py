"""Os textos da compra em `staging` (KAM-471): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import threading
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, textos_da_compra

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
NUMERO = "K7Q2M9X0"
TODAS = dict.fromkeys(("KAMBA_CONSULTA_DA_ENCOMENDA", "KAMBA_PONTOS_DE_LEVANTAMENTO", "KAMBA_MEIOS_DE_PAGAMENTO",
                       "KAMBA_CARRINHO_GUARDADO", "KAMBA_LEMBRETE_DO_CARRINHO"), "ligada")
COLEGA = ("falar_com_humano", "Falar com um colega")
PASSOU = "O prazo para pagar este pedido já passou."
NA_LOJA = "Pague em numerário na loja, quando for levantar o seu pedido."


#: Com a flag do KAM-401 em todos, o pedido em numerario fecha na hora, e as instrucoes dizem-na.
COM_PRAZO = {**TODAS, "KAMBA_NUMERARIO": "ligada"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = textos_da_compra.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_textos()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                textos_da_compra.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            textos_da_compra.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: a loja de ensaio, tres clientes e o Assistente. `defeito` e o que se parte, um de cada vez."""

    def __init__(self, defeito: str = "", *, pontos: int = 1, flags: dict[str, str] = TODAS) -> None:
        self.defeito, self.pontos, self.flags = defeito, pontos, flags
        self.numerario = {"chave": "pagamento.numerario_loja", "valor": False, "daLoja": False, "versao": 0}
        self.preso, self.solto = False, threading.Event()
        self.clientes: list = []
        self.emitidos: dict[str, bool] = {}
        self.actual = None
        self.so_em = ""  #: a `KAMBA_NUMERARIO` so neste servico

    # ------------------------------------------------------------- a base e o no

    def kubectl(self, *args, entrada: str = "", **_):
        if "q:prender" in entrada and self.defeito != "nao prende":
            self.preso = True
            self.solto.wait(5)
        if self.so_em and "KAMBA_NUMERARIO" in str(args) and self.so_em not in str(args):
            return mock.Mock(stdout="", returncode=0)
        return mock.Mock(stdout=self.flags.get(str(args[-1]).split("$")[-1].strip('"'), ""), returncode=0)

    def com(self, rota, **corpo):
        if rota.endswith("pickup-points"):
            return {"pontos": [{}] * self.pontos}
        if rota.endswith("store-settings"):
            return {"itens": [dict(self.numerario)]}
        self.numerario.update(valor=bool(corpo["valor"]), daLoja=corpo["valor"] is not None, versao=corpo["versao"] + 1)
        return None

    def sql(self, texto: str):
        c = next((c for c in self.clientes_todos if f"'{c.contacto}'" in texto), self.actual)
        if "q:soltar" in texto:
            self.preso = self.defeito == "nao solta"
            self.solto.set()
            return []
        if "q:passa-o-prazo" in texto and self.defeito != "o prazo nao passa":
            c.passou = True
        if "q:meios" in texto:
            return [[NUMERO, c.meio, ":".join(c.cobranca)]] if c.meio else []
        if "q:cobrancas" in texto:
            return [[NUMERO, "1", "0"]] if c.meio else []
        if "q:saidas" in texto:
            return [[s.encode().hex()] for s in c.saidas]
        if "q:confirmar" in texto:
            prepara = (self.flags.get("COM_PREPARACAO") == "1") != (self.defeito == "promete preparar")
            fim = "O pedido está pago, e já está a ser preparado." if prepara else "O pedido está pago."
            c.saidas.append(f"Recebemos o seu pagamento.\nPedido: {NUMERO}\nValor recebido: 3 000 Kz\n{fim}")
            return [["confirma", ""]]
        if "q:guardado" in texto:
            return [list(c.guardado)] if c.guardado else []
        if "q:passam-tres-horas" in texto and self.defeito != "sem lembrete":
            c.guardado[3] = "emitido"
        return [["r", c.texto.encode().hex(), json.dumps([{"id": i, "titulo": t} for i, t in c.opcoes]).encode().hex()]]

    def um(self, texto: str) -> str:
        if "q:presa" in texto:
            return "1" if self.preso else "0"
        if "q:mudanca" in texto:
            return "f"
        if "q:encomendas" in texto:
            return str(sum(bool(c.meio) for c in self.clientes_todos if f"'{c.contacto}'" in texto))
        return "2026-12-24"

    # -------------------------------------------------------------- o Assistente

    def receber(self, c, mensagem) -> None:
        c.opcoes = []
        if mensagem["type"] == "text":
            dito = mensagem["text"]["body"]
            if "comprar" in dito:
                c.guardado = ["g1", "aberto", "1", "pendente", ""]
                if self.preso:
                    c.texto, c.opcoes = "Não consegui ler o ponto.", [("cart:abrir:c1", "Ver o carrinho"), COLEGA]
                    if self.defeito == "sem o botao":
                        c.opcoes = [COLEGA]
                    return
                return self.resumo(c)
            if dito == "esvaziar":
                if self.defeito != "nao esvazia":
                    c.guardado[1], c.texto = "largado", "Está bem, esvaziei o carrinho."
                return
            if "paguei" in dito:
                c.texto, c.cobranca[1] = "Obrigado.", "pendente_confirmacao"
                return
            if self.terminou(c):
                c.texto, c.opcoes = PASSOU, [COLEGA] if self.defeito != "ainda oferece pagar" else [("pagar:" + NUMERO, "Ver como pagar"), COLEGA]
                return
            c.texto, c.opcoes = f"Pedido {NUMERO}", [("pagar:" + NUMERO, "Ver como pagar"), COLEGA]
            return
        toque = mensagem["interactive"]
        prefixo, meio, *_ = [*toque[toque["type"]]["id"].split(":"), ""]
        if prefixo == "cart":
            self.resumo(c)
        elif prefixo == "confirm" and self.numerario["valor"]:
            c.texto, c.opcoes = "Como quer pagar?", [("meio:transferencia:c1", "t"), ("meio:numerario_loja:c1", "n")]
        elif prefixo in ("confirm", "meio"):
            em_loja = prefixo == "meio"
            c.meio, c.cobranca = ("numerario_loja", ["cod", "emitida"]) if em_loja else ("transferencia", ["manual", "emitida"])
            c.instrucoes = NA_LOJA + f"\nPedido: {NUMERO}" if em_loja else "Transfira. Valor a transferir: 3 000 Kz"
            if em_loja and (self.flags.get("KAMBA_NUMERARIO") == "ligada") != (self.defeito == "prazo trocado"):
                c.instrucoes += "\nPode pagar até 25/12 às 10:00."
            c.saidas.append(c.instrucoes)
            c.texto = "Pedido registado."
        elif self.terminou(c):
            c.texto, c.opcoes = PASSOU, [COLEGA]
        else:
            c.texto = c.instrucoes

    def terminou(self, c) -> bool:
        return c.passou and (c.meio != "numerario_loja" or self.defeito == "numerario vencido")

    def resumo(self, c) -> None:
        c.texto = "O seu pedido.\nLevantar em: Maianga" if self.defeito != "sem o ponto" else "O seu pedido."
        c.opcoes = [("confirm:c1", "Confirmar")]

    # --------------------------------------------------------------------- correr

    def correr(self) -> bool:
        no = self
        no.clientes_todos = []

        class Cliente:
            identificado = True  # KAM-394: os dados do cliente nao sao daqui

            def __init__(self):
                self.contacto, self.escritas, self.saidas = f"c{len(no.clientes_todos)}", [], []
                self.meio, self.cobranca, self.passou, self.guardado = "", [], False, None
                self.texto, self.opcoes, self.instrucoes = "", [], ""
                no.clientes.append(self)
                no.clientes_todos.append(self)

            def consentir(self, _texto):
                pass

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.actual = self
                no.receber(self, mensagem)

            def exigir_saida(self, _rotulo):
                pass

        def esperar(condicao, segundos=0):
            limite = time.monotonic() + (0.5 if segundos == 20 else 0)
            while not (visto := condicao()) and time.monotonic() < limite:
                time.sleep(0.01)
            return visto

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": [], "admin": "a", "base": "b"},
                  "TENANT": "t", "TRACO": "x", "INICIO": time.monotonic(), "Falhou": Falhou, "Cliente": Cliente,
                  "clientes": self.clientes, "sql": self.sql, "um": self.um, "kubectl": self.kubectl, "time": time,
                  "pods_de": lambda _: ["pod/agr-0"], "esperar": esperar,
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + textos_da_compra.PECAS, espaco)  # noqa: S102 - o guiao e nosso
        espaco["no_com"] = self.com
        try:
            espaco["medir_os_textos"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_o_numerario_e_deixa_so_quem_se_apaga(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual((no.numerario["valor"], no.numerario["daLoja"], no.preso), (False, False, False))
        self.assertNotIn("Pode pagar até", no.clientes_todos[1].instrucoes)
        # Os dois com encomenda nao ficam para a limpeza do G2, que falhava por eles.
        self.assertEqual([c.contacto for c in no.clientes], ["c2"])

    def test_cada_defeito_reprova_no_seu_passo_e_tudo_volta(self) -> None:
        for defeito, passo in (
            ("sem o botao", "sem ler os pontos"), ("sem o ponto", "Ver o carrinho"),
            ("o prazo nao passa", "o prazo passado"), ("ainda oferece pagar", "o prazo passado"),
            ("prazo trocado", "o prazo em numerario"), ("numerario vencido", "numerario por pagar"),
            ("promete preparar", "pago em numerario"), ("sem lembrete", "o lembrete"), ("nao esvazia", "esvaziar escrito"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual([p for p, ok in no.emitidos.items() if not ok], [passo])
                self.assertEqual((no.numerario["valor"], no.numerario["daLoja"], no.preso), (False, False, False))

    def test_com_a_flag_do_kam_401_o_prazo_em_numerario_tem_de_vir(self) -> None:
        no = No(flags=COM_PRAZO)
        self.assertTrue(no.correr(), no.emitidos)
        self.assertIn("Pode pagar até", no.clientes_todos[1].instrucoes)
        self.assertFalse(no.clientes_todos[1].passou)
        no = No("prazo trocado", flags=COM_PRAZO)
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["o prazo em numerario"])

    def test_com_a_preparacao_ligada_o_aviso_de_pago_tem_de_a_dizer(self) -> None:
        ligada = {**TODAS, "COM_PREPARACAO": "1"}
        no = No(flags=ligada)
        self.assertTrue(no.correr(), no.emitidos)
        no = No("promete preparar", flags=ligada)
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["pago em numerario"])

    def test_a_flag_so_no_pay_ou_so_no_agr_reprova(self) -> None:
        for quem in ("pay", "agr"):
            with self.subTest(quem):
                no = No(flags=COM_PRAZO)
                no.so_em = quem
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos["a flag do prazo em numerario"])
                self.assertFalse(no.numerario["valor"])

    def test_a_tabela_que_nao_se_prende_ou_nao_se_solta_nao_passa(self) -> None:
        no = No("nao prende")
        self.assertFalse(no.correr())
        self.assertNotIn("sem ler os pontos", no.emitidos)
        no = No("nao solta")
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["os pontos soltos"])

    def test_sem_as_flags_ou_com_dois_pontos_nao_escreve_nada(self) -> None:
        for no in (No(flags={}), No(pontos=2), *(No(flags={**TODAS, f: ""}) for f in TODAS)):
            self.assertFalse(no.correr())
            self.assertEqual((no.clientes_todos, no.numerario["versao"]), ([], 0))


if __name__ == "__main__":
    unittest.main()
