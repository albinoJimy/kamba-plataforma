"""O que conta como verde, e os tres estados que nao contam (KAM-281, criterios 2 e 5)."""

from __future__ import annotations

import copy
import math
import unittest

from compra_real import classificar as k

INICIO = {
    "desde": "2026-12-02T13:00:00.000000Z",
    "stock": {
        "stg-cabo": {"quantidade": 20, "reservada": 0, "disponivel": 20},
        "stg-carregador": {"quantidade": 20, "reservada": 0, "disponivel": 20},
    },
}

VERDE = {
    "encomendas": 1,
    "contactos": 1,
    "chamadas_a_modelos": 0,
    "resposta": {"aceite_pela_meta_s": 4.2, "entregue_no_telemovel_s": 5.0},
    "stock": {
        "stg-cabo": {"quantidade": 19, "reservada": 0, "disponivel": 19},
        "stg-carregador": {"quantidade": 20, "reservada": 0, "disponivel": 20},
    },
    "encomenda": {
        "order_id": "0190c0de-0000-7000-8000-000000000001",
        "estado": "paga",
        "paga_via": "provider_autenticado",
        "quantidades": {"stg-cabo": 1},
        "paga_desde_o_pagamento_s": 3.1,
        "cobrancas": [{"charge_id": "c1", "estado": "paga", "provider": "proxypay_rps", "motivo_falha": None,
                       "elos_partidos": 0}],
        "referencia_na_mensagem": True,
        "ledger": [{"tipo_evento": "pagamento_confirmado", "authn_method": "hmac", "decisao": "aceite", "eventos": 1}],
        "order_paid": 1,
        "avisos_de_paga": 1,
        "avisos_de_paga_enviados": 1,
    },
}


def com(**mudancas) -> dict:
    """Uma copia do verde, com `encomenda.x=` ou `x=` mudados."""
    medido = copy.deepcopy(VERDE)
    for chave, valor in mudancas.items():
        alvo = medido
        partes = chave.split("__")
        for parte in partes[:-1]:
            alvo = alvo[parte]
        alvo[partes[-1]] = valor
    return medido


def corrida(medido=VERDE, achados=(), vista=True, indisponivel=None):
    return k.classificar_corrida(INICIO, medido, list(achados), vista, indisponivel)


class TestVerde(unittest.TestCase):
    def test_tudo_cumprido(self):
        self.assertEqual(corrida().estado, k.VERDE)

    def test_no_limite_ainda_e_verde(self):
        self.assertEqual(corrida(com(resposta={"entregue_no_telemovel_s": 15.0})).estado, k.VERDE)
        self.assertEqual(corrida(com(encomenda__paga_desde_o_pagamento_s=60.0)).estado, k.VERDE)

    def test_os_limites_sao_os_do_kam_078(self):
        from release.smoke import LIMITE_DA_RESPOSTA_S, LIMITE_DO_PAGAMENTO_S

        self.assertEqual((LIMITE_DA_RESPOSTA_S, LIMITE_DO_PAGAMENTO_S), (15.0, 60.0))


class TestVermelho(unittest.TestCase):
    CASOS = {
        "resposta lenta": com(resposta={"aceite_pela_meta_s": 4.0, "entregue_no_telemovel_s": 15.1}),
        "sem resposta": com(resposta={"aceite_pela_meta_s": None, "entregue_no_telemovel_s": None}),
        "aceite pela Meta e nao entregue": com(resposta={"aceite_pela_meta_s": 3.0, "entregue_no_telemovel_s": None}),
        "tempo NaN": com(resposta={"entregue_no_telemovel_s": math.nan}),
        "tempo negativo": com(resposta={"entregue_no_telemovel_s": -1.0}),
        "pago pela reconciliacao": com(encomenda__ledger=[{"tipo_evento": "pagamento_confirmado",
                                                           "authn_method": "consulta", "decisao": "aceite",
                                                           "eventos": 1}]),
        "sem confirmacao": com(encomenda__ledger=[]),
        "um aviso gravado e dois enviados": com(encomenda__avisos_de_paga_enviados=2),
        "um aviso gravado e nenhum enviado": com(encomenda__avisos_de_paga_enviados=0),
        "paga lenta": com(encomenda__paga_desde_o_pagamento_s=60.5),
        "nao paga": com(encomenda__estado="aguarda_pagamento"),
        "duas encomendas": com(encomendas=2),
        "referencia fora da mensagem": com(encomenda__referencia_na_mensagem=False),
        "dois avisos": com(encomenda__avisos_de_paga=2),
        "nenhum aviso": com(encomenda__avisos_de_paga=0),
        "dois order.paid": com(encomenda__order_paid=2),
        "cadeia partida": com(encomenda__cobrancas=[dict(VERDE["encomenda"]["cobrancas"][0], elos_partidos=1)]),
        "stock desceu duas vezes": com(stock={**VERDE["stock"], "stg-cabo": {"quantidade": 18, "reservada": 0,
                                                                            "disponivel": 18}}),
        "reserva presa": com(stock={**VERDE["stock"], "stg-cabo": {"quantidade": 20, "reservada": 1,
                                                                  "disponivel": 19}}),
        "outro sku mexeu": com(stock={**VERDE["stock"], "stg-carregador": {"quantidade": 19, "reservada": 0,
                                                                          "disponivel": 19}}),
        "nenhuma paga": com(encomenda__cobrancas=[dict(VERDE["encomenda"]["cobrancas"][0], estado="emitida")]),
    }

    def test_cada_passo_que_falha(self):
        for nome, medido in self.CASOS.items():
            with self.subTest(nome):
                self.assertEqual(corrida(medido).estado, k.VERMELHO)

    def test_a_referencia_vista_e_outra(self):
        self.assertEqual(corrida(vista=False).estado, k.VERMELHO)

    def test_sem_a_referencia_vista(self):
        self.assertEqual(corrida(vista=None).estado, k.VERMELHO)

    def test_corrida_aberta_e_nao_medida(self):
        self.assertEqual(k.classificar_corrida(INICIO, None, [], None, None).estado, k.VERMELHO)


class TestInvalido(unittest.TestCase):
    def test_uma_peca_emulada(self):
        v = corrida(achados=[{"peca": "27", "onde": "worker-canal-consumidor/x", "razao": "a Graph trocada"}])
        self.assertEqual(v.estado, k.INVALIDO)
        self.assertIn("peca 27", v.razoes[0])

    def test_um_modelo_chamado_na_janela(self):
        self.assertEqual(corrida(com(chamadas_a_modelos=1)).estado, k.INVALIDO)

    def test_outra_pessoa_a_escrever(self):
        self.assertEqual(corrida(com(contactos=2)).estado, k.INVALIDO)

    def test_pago_por_outro_caminho(self):
        manual = dict(VERDE["encomenda"]["cobrancas"][0], provider="manual")
        self.assertEqual(corrida(com(encomenda__cobrancas=[manual])).estado, k.INVALIDO)
        ledger = [{"tipo_evento": "pagamento_confirmado", "authn_method": "manual", "decisao": "aceite", "eventos": 1}]
        self.assertEqual(corrida(com(encomenda__ledger=ledger)).estado, k.INVALIDO)
        self.assertEqual(corrida(com(encomenda__paga_via="manual_auditado")).estado, k.INVALIDO)

    def test_dados_reais_ditos_por_quem_testa(self):
        self.assertEqual(k.classificar_corrida(INICIO, VERDE, [], True, None, dados_reais=True).estado, k.INVALIDO)

    def test_invalido_vence_o_verde_e_o_vermelho(self):
        achado = [{"peca": "34", "onde": "meta-sim", "razao": "simulador"}]
        self.assertEqual(corrida(com(encomendas=2), achados=achado).estado, k.INVALIDO)


class TestInconclusivo(unittest.TestCase):
    def test_dito_por_quem_testa(self):
        self.assertEqual(corrida(indisponivel="meta").estado, k.INCONCLUSIVO)
        self.assertEqual(corrida(indisponivel="facilitador").estado, k.INCONCLUSIVO)

    def test_o_inconclusivo_guarda_o_que_falhou(self):
        v = corrida(com(encomenda__avisos_de_paga=2), indisponivel="meta")
        self.assertEqual(v.estado, k.INCONCLUSIVO)
        self.assertTrue(any("aviso" in r for r in v.razoes))

    def test_dito_pela_base(self):
        em_baixo = dict(VERDE["encomenda"]["cobrancas"][0], motivo_falha="provider_indisponivel")
        self.assertEqual(corrida(com(encomenda__cobrancas=[em_baixo])).estado, k.INCONCLUSIVO)

    def test_so_terceiros(self):
        with self.assertRaises(ValueError):
            corrida(indisponivel="com")


class TestCampanha(unittest.TestCase):
    V = k.Veredicto(k.VERDE, ())
    R = k.Veredicto(k.VERMELHO, ("x",))
    I = k.Veredicto(k.INCONCLUSIVO, ("x",))
    X = k.Veredicto(k.INVALIDO, ("x",))

    def campanha(self, corridas, saude=k.VERDE, conferida=True):
        return k.classificar_campanha(corridas, saude, conferida).estado

    def test_tres_verdes_seguidas(self):
        self.assertEqual(self.campanha([self.V] * 3), k.VERDE)
        self.assertEqual(self.campanha([self.R, self.V, self.V, self.V]), k.VERDE)

    def test_menos_de_tres(self):
        self.assertEqual(self.campanha([self.V] * 2), k.INCONCLUSIVO)

    def test_uma_das_ultimas_tres_falha(self):
        self.assertEqual(self.campanha([self.V, self.R, self.V]), k.VERMELHO)
        self.assertEqual(self.campanha([self.V, self.I, self.V]), k.INCONCLUSIVO)

    def test_uma_invalida_em_qualquer_ponto(self):
        self.assertEqual(self.campanha([self.X, self.V, self.V, self.V]), k.INVALIDO)

    def test_sem_saude_ou_sem_conferencia(self):
        self.assertEqual(self.campanha([self.V] * 3, saude=k.VERMELHO), k.VERMELHO)
        self.assertEqual(self.campanha([self.V] * 3, saude=None), k.VERMELHO)
        self.assertEqual(self.campanha([self.V] * 3, conferida=False), k.INVALIDO)


if __name__ == "__main__":
    unittest.main()
