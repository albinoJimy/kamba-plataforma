"""O aviso que espera pelo colega, em `staging` (KAM-475): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from k3s_staging import aplicar, avisos_guardados, carrinho, consulta, conversa, jornada, pagamento, preparacao, stock
from k3s_staging.tests import test_preparacao as base

PAGO, PASSO = "order.paid", "order.preparation_changed"


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = avisos_guardados.guiao("staging", ["k"], base.CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_avisos_guardados()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                avisos_guardados.guiao("staging", ["k"], base.CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            avisos_guardados.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class No(base.No):
    """O no falso da `preparacao`, com o colega: o que nao sai fica em `guardados` ate ele resolver."""

    def __init__(self, defeito: str = "", *, flag: str = "1", comprovativo: str = "") -> None:
        super().__init__(defeito, flag=flag)
        self.comprovativo = comprovativo
        self.modo, self.guardados, self.notas, self.apagadas = "bot", {}, 0, []

    def guardar(self, tipo: str) -> None:
        if self.defeito == "fala por cima":
            self.saidas.append("O pedido foi pago.")
        if self.defeito != "nao guarda":
            self.guardados[tipo] = ["guardado", "modo_humano", "f" if self.defeito == "sem nota" else "t"]
            self.notas += tipo == PASSO

    def pedir_humano(self, _cliente) -> str:
        self.modo = "humano"
        return "passagem-1"

    def com(self, rota, **corpo):
        if rota == "/internal/get-order":
            espera = any(g[0] == "guardado" for g in self.guardados.values())
            return {"clientePorAvisar": True} if espera and self.defeito != "painel calado" else {}
        antes = list(self.saidas)
        feito = super().com(rota, **corpo)
        if rota == "/internal/transition" and feito["feito"]:
            self.saidas = antes
            self.guardar(PASSO)
        return feito

    def kubectl(self, *argumentos, entrada, tempo):  # noqa: ARG002 - a forma do `kubectl` do guiao
        pedido = json.loads(entrada)
        if isinstance(pedido, list):
            self.apagadas += pedido
            return SimpleNamespace(returncode=0, stdout='{"conversas": 1}\n')
        if pedido["resolver"]:
            self.resolver(pedido["numero"])
        return SimpleNamespace(returncode=0, stdout=json.dumps({"conversa": True, "notas": self.notas, "prontas": 1,
                                                                     "lida": self.defeito != "a nota da passagem em codigo"}))

    def resolver(self, numero: str) -> None:
        self.modo = "bot"
        sai_o_de_pago = self.comprovativo == "ligada" and self.defeito != "sem o comprovativo"
        if sai_o_de_pago:
            self.saidas.append(f"Recebemos o seu pagamento. Comprovativo do pedido {numero}")
        if self.defeito != "nao sai na volta":
            self.saidas.append(f"O seu pedido está pronto para levantar. Pedido: {numero} Morada: {base.MORADA}")
        if self.defeito == "saem os dois":
            self.saidas.append("O pedido foi pago.")
        for tipo, guardado in self.guardados.items():
            guardado[:2] = ["enviado", "conversa_voltou"] if tipo == PASSO or sai_o_de_pago else ["calado", "substituido"]
        if self.defeito == "um por dar":
            self.guardados[PAGO][0] = "guardado"

    def sql(self, texto):
        if "q:guardados" in texto:
            return [[t, *g] for t, g in self.guardados.items()]
        if "q:ao_cliente" in texto:
            return [[str(len(self.saidas)), "1" if self.defeito == "envia por cima" else "0",
                     "1" if self.defeito == "travado a tempo" else "0"]]
        if "q:confirmar" in texto:
            super().sql(texto)
            self.saidas = []
            self.guardar(PAGO)
            return [["confirma", ""]]
        return super().sql(texto)

    def correr(self) -> bool:
        no = self

        class Cliente:
            def __init__(self) -> None:
                self.escritas, self.contacto = [], "c1"
                no.clientes.append(self)

            def consentir(self, _texto) -> None:
                pass

            def enviar(self, mensagem) -> None:
                self.escritas.append("t")
                no.receber(self.contacto, mensagem)

            def exigir_saida(self, _rotulo) -> None:
                pass

            def modo(self) -> str:
                return no.modo

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": [], "ruby": "limpar"}, "TENANT": "t",
                  "TRACO": "x", "INICIO": time.monotonic(), "Falhou": base.Falhou, "Cliente": Cliente,
                  "clientes": self.clientes, "sql": self.sql, "um": self.um, "esperar": lambda f, _s=0: f(),
                  "time": mock.Mock(monotonic=time.monotonic), "kubectl": self.kubectl, "pedir_humano": self.pedir_humano,
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok))}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO  # noqa: S102 - o guiao e nosso
             + preparacao.MEDICAO + avisos_guardados.MEDICAO, espaco)
        espaco.update(no_com=self.com, flag_do_pod=lambda *_: self.flag, flags_dos_pods=lambda _flag: [self.comprovativo])
        try:
            espaco["medir_os_avisos_guardados"]()
        except base.Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_apaga_a_conversa_do_chatwoot(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual(no.apagadas, ["passagem-1"])
        self.assertEqual(no.clientes, [])

    def test_cada_defeito_reprova_no_passo_dele(self) -> None:
        for passo, defeito in (
            ("a nota da passagem diz o motivo e o pedido", "a nota da passagem em codigo"),
            ("guardados e anotados", "nao guarda"),
            ("guardados e anotados", "sem nota"),
            ("por avisar no painel", "painel calado"),
            ("nada ao cliente", "fala por cima"),
            ("nada ao cliente", "envia por cima"),
            ("o aviso na volta", "nao sai na volta"),
            ("os outros calam-se", "um por dar"),
            ("uma so mensagem", "saem os dois"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)

    def test_com_o_comprovativo_o_de_pago_tambem_sai(self) -> None:
        no = No(comprovativo="ligada")
        self.assertTrue(no.correr(), no.emitidos)
        no = No("sem o comprovativo", comprovativo="ligada")
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["o comprovativo na volta"], no.emitidos)

    def test_uma_mensagem_travada_a_tempo_nao_reprova(self) -> None:
        """Os dados para pagar que ja iam a sair quando o colega entrou: a linha existe e o cliente nao os recebe."""
        no = No("travado a tempo")
        self.assertTrue(no.correr(), no.emitidos)

    def test_sem_a_flag_nao_compra(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(no.encomendas, {})


if __name__ == "__main__":
    unittest.main()
