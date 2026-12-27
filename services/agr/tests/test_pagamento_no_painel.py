"""A confirmacao de um pagamento no painel do dono (KAM-410), sem base.

A regra da base, a auditoria e o isolamento medem-se em `db/tests_agr/test_pagamento_no_painel.py`.

**Canario**: `test_o_valor_do_dono_vai_a_porta_do_whatsapp`. Sem ele, as recusas passavam com uma
rota que recusa tudo.
"""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

from apoio import pedir
from kamba_agr.app import create_app
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.tls import pagamento_no_painel as pn

A = "11111111-1111-4111-8111-111111111111"
DONO = "33333333-3333-4333-8333-333333333333"
CHAVE = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e"
CREDENCIAL = "credencial-do-painel-de-ensaio"
NUMERO = "7K3M9QXA"
CORPO = {"tenant_id": A, "numero_publico": NUMERO, "valor": "25 000", "chave": CHAVE}


class Cursor:
    """A ligacao e o cursor num so: responde pelo SQL que recebe."""

    def __init__(self, dono: Any, feita: Any) -> None:
        self.dono, self.feita, self.ultima = dono, feita, None
        self.autocommit = False

    def cursor(self) -> Cursor:
        return self

    def execute(self, sql: str, _valores: Any = ()) -> None:
        self.ultima = {pm.SQL_DONO_DO_TENANT: self.dono, pn.SQL_DA_CHAVE: self.feita}.get(sql, (A,))

    def fetchone(self) -> Any:
        return self.ultima

    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


class Porta:
    def __init__(self, pendentes: list[pm.Pendente], numerario: Any = None, erro: Exception | None = None) -> None:
        self._pendentes, self._numerario, self._erro = pendentes, numerario, erro
        self.confirmados: list[tuple[Any, ...]] = []
        self.ditos: list[tuple[Any, ...]] = []

    async def pendentes(self, _tenant: str, _contacto: str) -> list[pm.Pendente]:
        return self._pendentes

    async def numerario(self, _tenant: str, _contacto: str, _numero: str) -> Any:
        return self._numerario

    async def confirmar(self, *argumentos: Any) -> pm.Confirmacao:
        if self._erro is not None:
            raise self._erro
        self.confirmados.append(argumentos)
        return pm.Confirmacao("confirma", None, NUMERO, estado="paga")

    async def respondido_no_painel(self, *argumentos: Any) -> None:
        self.ditos.append(argumentos)


ALVO = pm.Pendente("a1", "c1", NUMERO)
OUTRO = pm.Pendente("a2", "c2", "9ZZZZZZZ")


def pedir_a_rota(
    porta: Porta | None, corpo: Any = CORPO, *, credencial: str = CREDENCIAL, dono: Any = (DONO,), feita: Any = None
) -> tuple[int, dict[str, Any], list[str]]:
    avisos: list[str] = []
    painel = None if porta is None else pn.PagamentoNoPainel(porta, lambda: Cursor(dono, feita))
    app = create_app(rotas_internas=pn.rotas(lambda: CREDENCIAL, painel, avisos.append))
    estado, _, cru = asyncio.run(
        pedir(app, pn.ROTA, "POST", json.dumps(corpo).encode(), {"x-kamba-interno": credencial})
    )
    return estado, json.loads(cru) if cru else {}, avisos


class TestConfirmarNoPainel(unittest.TestCase):
    def test_o_valor_do_dono_vai_a_porta_do_whatsapp(self) -> None:
        porta = Porta([OUTRO, ALVO])
        estado, corpo, _ = pedir_a_rota(porta)
        self.assertEqual(estado, 200)
        self.assertEqual((corpo["outcome"], corpo["decisao"], corpo["estado"]), ("decidido", "confirma", "paga"))
        self.assertEqual(porta.confirmados, [(A, DONO, ALVO, f"painel.pagamento.{CHAVE}", 2_500_000)])
        # KAM-525: a pergunta que ficou no WhatsApp fecha-se com a mesma chave.
        self.assertEqual(porta.ditos, [(A, DONO, ALVO, "confirma", f"painel.pagamento.{CHAVE}")])

    def test_o_valor_le_se_como_no_whatsapp(self) -> None:
        for escrito, minor in (("25000", 2_500_000), ("25.000 Kz", 2_500_000), ("12 500,00", 1_250_000)):
            with self.subTest(escrito):
                porta = Porta([ALVO])
                self.assertEqual(pedir_a_rota(porta, {**CORPO, "valor": escrito})[0], 200)
                self.assertEqual(porta.confirmados[0][-1], minor)

    def test_um_corpo_fora_da_forma_nao_confirma(self) -> None:
        casos: list[Any] = [
            {**CORPO, "valor": v} for v in ("", "vinte", "1,500", "10 a 20 mil", f"{NUMERO} 25000", 25000)
        ]
        casos += [{**CORPO, "chave": c} for c in ("", "retido:1", CHAVE + "x")]
        casos += [{**CORPO, "numero_publico": "7k3m9qxa"}, {**CORPO, "tenant_id": "x"}, {**CORPO, "mais": "1"}, [], {}]
        casos += [{**CORPO, "valor": "2" * pn.CORPO_MAXIMO}]
        for corpo in casos:
            with self.subTest(str(corpo)[:80]):
                porta = Porta([ALVO])
                estado, resposta, _ = pedir_a_rota(porta, corpo)
                self.assertEqual((estado, resposta["outcome"]), (400, "corpo_invalido"))
                self.assertEqual(porta.confirmados, [])

    def test_sem_credencial_ou_com_a_flag_desligada_nada_corre(self) -> None:
        porta = Porta([ALVO])
        self.assertEqual(pedir_a_rota(porta, credencial="outra")[0], 401)
        self.assertEqual(porta.confirmados, [])
        estado, corpo, _ = pedir_a_rota(None)
        self.assertEqual((estado, corpo["outcome"]), (503, "painel_por_ligar"))

    def test_so_confirma_o_pedido_do_numero(self) -> None:
        for porta, dono in ((Porta([OUTRO]), (DONO,)), (Porta([ALVO]), None)):
            estado, corpo, _ = pedir_a_rota(porta, dono=dono)
            self.assertEqual((estado, corpo), (200, {"outcome": "nao_encontrado"}))
            self.assertEqual(porta.confirmados, [])

    def test_o_numerario_confirma_se_pelo_numero_sem_o_cliente_ter_dito_nada(self) -> None:
        em_maos = pm.Pendente(None, "c3", NUMERO, True)
        porta = Porta([], pm.NumerarioDoPedido(NUMERO, em_maos))
        self.assertEqual(pedir_a_rota(porta)[1]["outcome"], "decidido")
        self.assertEqual(porta.confirmados[0][2], em_maos)
        for pago, outcome in ((True, "ja_pago"), (False, "fechado")):
            porta = Porta([ALVO], pm.NumerarioDoPedido(NUMERO, None, pago))
            self.assertEqual(pedir_a_rota(porta)[1], {"outcome": outcome})
            self.assertEqual(porta.confirmados, [])

    def test_o_pedido_repetido_volta_a_cobranca_que_ja_decidiu(self) -> None:
        porta = Porta([], pm.NumerarioDoPedido(NUMERO, None, True))
        self.assertEqual(pedir_a_rota(porta, feita=("c1", "transferencia_manual"))[1]["outcome"], "decidido")
        self.assertEqual(porta.confirmados[0][2], pm.Pendente(None, "c1", NUMERO))

    def test_a_base_em_baixo_diz_se_e_fica_no_registo(self) -> None:
        estado, corpo, avisos = pedir_a_rota(Porta([ALVO], erro=RuntimeError("em baixo")))
        self.assertEqual((estado, corpo), (503, {"outcome": "pagamento_indisponivel"}))
        self.assertEqual(avisos, ["RuntimeError"])


if __name__ == "__main__":
    unittest.main()
