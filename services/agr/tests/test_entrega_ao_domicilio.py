"""KAM-395: levantar ou receber em casa, com a flag `KAMBA_ENTREGA_AO_DOMICILIO`.

As conversas correm no grafo inteiro, sobre o duplo do COM do `test_carrinho_de_varias_linhas` com
zonas e moradas por cima. As formas sao as do `services/com/src/entregas` e `moradas`, e os
ensaios de la medem o outro lado: a cifra, a retencao e a recusa da criacao.
"""

from __future__ import annotations

import json
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import test_com
from kamba_agr import saida
from kamba_agr.escolhas import aberta_de
from kamba_agr.moradas_de_entrega import MoradaPorGuardar, MoradasPeloCom
from kamba_agr.saida import titulo_do_botao
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.verticais.vendedor import entrega
from kamba_agr.verticais.vendedor.apoio import Dependencias
from kamba_agr.verticais.vendedor.entrega import separar_a_morada
from kamba_agr.verticais.vendedor.textos import (
    FRASE_DO_AVISO,
    MSG_PEDIDO_REGISTADO,
    TEXTOS_DA_ENTREGA as TEXTOS,
    TEXTOS_DA_REVISAO as DA_REVISAO,
    TEXTOS_DO_LEVANTAMENTO as DO_PONTO,
    TEXTOS_DAS_ESCOLHAS,
    TEXTOS_DOS_ASSUNTOS,
)
from test_carrinho_de_varias_linhas import CAMISA, O_MESMO, ComDaLoja, ComVariasLinhas, _loja
from test_ponto_de_levantamento import TALATONA, VIANA as LOJA_2, ComDosPontos
from test_dados_do_cliente import NOME, ComDados, ComDosDados, T as DOS_DADOS, pelo_turno

LEVANTAR, RECEBER = "modo:levantamento", "modo:entrega"
MORADA = "Rua 21 de Janeiro, casa azul, perto do hospital geral"


def zona(n: int, nome: str, preco: int, *bairros: str) -> dict[str, Any]:
    return {
        "id": f"{n:08d}-aaaa-4aaa-8aaa-{n:012d}",
        "nome": nome,
        "provincia": "Luanda",
        "municipio": "Luanda",
        "bairros": list(bairros),
        "precoMinor": str(preco),
        "activa": True,
    }


MAIANGA = zona(1, "Maianga", 150_000, "Cassenda", "Prenda")
VIANA = zona(2, "Viana Sede", 300_000)


class ComDasEntregas(ComDaLoja):
    """O COM com zonas e moradas, que o ensaio muda a meio."""

    zonas_de_partida: tuple[dict[str, Any], ...] = (MAIANGA, VIANA)

    def __init__(self, produtos: list[Any]) -> None:
        super().__init__(produtos)
        self.zonas = [dict(z) for z in self.zonas_de_partida]
        self.levanta = True
        #: A flag do COM desligada: as opcoes nao vem.
        self.desligado = False
        #: Quantas chamadas a morada ou as zonas falham.
        self.em_baixo = 0
        self.moradas: dict[str, dict[str, Any]] = {}

    def activas(self) -> list[dict[str, Any]]:
        return [z for z in self.zonas if z["activa"]]

    def _zona(self, identificador: Any) -> dict[str, Any] | None:
        return next((z for z in self.activas() if z["id"] == identificador), None)

    def _propor(self, rota: str, corpo: dict[str, Any]) -> RespostaDoCom:
        resposta = super()._propor(rota, corpo)
        if resposta.estado != 200 or self.desligado or corpo.get("com_opcoes_de_entrega") is not True:
            return resposta
        valor = resposta.corpo["valor"]
        escolhida = self._zona(corpo.get("entrega_zona_id"))
        motivo = None
        if corpo["entrega_modo"] == "entrega" and escolhida is None:
            motivo = "zona_indisponivel" if corpo.get("entrega_zona_id") else "zona_em_falta"
        taxa = int(escolhida["precoMinor"]) if escolhida else 0
        valor.update(
            subtotal_minor=valor["total_minor"],
            entrega_minor=str(taxa),
            entrega_zona=escolhida and {"id": escolhida["id"], "nome": escolhida["nome"]},
            total_minor=str(int(valor["total_minor"]) + taxa),
            opcoes_de_entrega={
                "modalidades": [
                    *(["levantamento"] if self.levanta or not self.activas() else []),
                    *(["entrega"] if self.activas() else []),
                ],
                "zonas": self.activas(),
                "motivo": motivo,
            },
        )
        return resposta

    def _recusa(self, estado: int, erro: str, **mais: Any) -> RespostaDoCom:
        return RespostaDoCom(estado, {"tipo": "erro", "erro": erro, **mais})

    def _falta(self, morada: Mapping[str, Any]) -> str | None:
        z = self._zona(morada["zona"]) or {}
        if len(z.get("bairros", ())) > 1 and not morada["bairro"]:
            return "bairro"
        return None if morada["referencia"] or morada["pin"] else "referencia"

    def _destino(self, texto: str) -> list[dict[str, Any]]:
        return [
            z for z in self.activas() if any(n.lower() in texto.lower() for n in (z["nome"], *z["bairros"]))
        ]

    def _guardar(self, corpo: dict[str, Any]) -> RespostaDoCom:
        if self._zona(corpo["zona_id"]) is None:
            return self._recusa(400, "VALIDATION_ERROR", motivo="zona_indisponivel")
        lidas = self._destino(corpo.get("bairro") or "")
        if len(lidas) == 1 and lidas[0]["id"] != corpo["zona_id"]:
            return self._recusa(400, "VALIDATION_ERROR", motivo="bairro_de_outra_zona", zona=lidas[0])
        quem = corpo.get("morada_id")
        if quem is None:
            quem = f"{len(self.moradas) + 1:08d}-bbbb-4bbb-8bbb-000000000000"
            self.moradas[quem] = {"zona": corpo["zona_id"], "bairro": None, "referencia": None, "pin": None}
        morada = self.moradas.get(quem)
        if morada is None or morada["zona"] != corpo["zona_id"]:
            return self._recusa(404, "NOT_FOUND")
        morada["bairro"] = corpo.get("bairro") or morada["bairro"]
        # A referencia acrescenta-se, como no `juntarAMorada` da identidade.
        morada["referencia"] = " / ".join(t for t in (morada["referencia"], corpo.get("referencia")) if t) or None
        return RespostaDoCom(
            200,
            {
                "tipo": "ok",
                "valor": {
                    "morada_id": quem,
                    "falta": self._falta(morada),
                    "tem_bairro": bool(morada["bairro"]),
                    "tem_referencia": bool(morada["referencia"]),
                    "tem_pin": bool(morada["pin"]),
                },
            },
        )

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        rota = url[url.index("/internal/") :]
        if rota in ("/internal/save-delivery-address", "/internal/delivery-zones"):
            self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
            if self.em_baixo:
                self.em_baixo -= 1
                raise TimeoutError("sem resposta")
            if rota.endswith("address"):
                return self._guardar(corpo)
            lidas = self._destino(corpo["destino"])
            destino = {"resultado": ("nenhuma", "uma", "varias")[min(len(lidas), 2)]}
            if len(lidas) == 1:
                destino["zona"] = lidas[0]
            return RespostaDoCom(200, {"tipo": "ok", "valor": {"zonas": self.activas(), "destino": destino}})
        if rota == "/internal/create-order" and corpo["entrega_modo"] == "entrega":
            escolhida = self._zona(corpo.get("entrega_zona_id"))
            recusa = None
            if escolhida is None:
                recusa = self._recusa(400, "VALIDATION_ERROR", motivo="zona_indisponivel")
            elif corpo["entrega_esperada_minor"] != escolhida["precoMinor"]:
                recusa = self._recusa(409, "PRICE_CHANGED", motivo="taxa_mudada")
            elif corpo.get("morada_id") not in self.moradas or self._falta(self.moradas[corpo["morada_id"]]):
                recusa = self._recusa(400, "VALIDATION_ERROR", motivo="morada_em_falta")
            self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
            if recusa is not None:
                return recusa
            self.pedidos.pop()
            # O duplo de baixo soma so os artigos.
            artigos = int(corpo["total_esperado_minor"]) - int(escolhida["precoMinor"])
            corpo = dict(corpo, total_esperado_minor=str(artigos))
        return super().transporte(url, cabecalhos, corpo, timeout)

    def criadas(self) -> list[dict[str, Any]]:
        return [p["corpo"] for p in self.pedidos if p["rota"] == "/internal/create-order"]


class ComEntrega(ComVariasLinhas):
    COM = ComDasEntregas
    ZONAS: tuple[dict[str, Any], ...] = (MAIANGA, VIANA)
    PORTAS = {"varias_linhas": True, "jornada": True, "tradutor": True, "entrega": True}

    def nova_conversa(self, produtos: list[Any], **portas: Any) -> None:
        #: O que um modelo viu depois da compra. Fica vazio: a etapa inteira corre por regras.
        self.ao_modelo: list[str] = []

        class Porta:
            """A ligada em producao, sobre o COM do ensaio, que ainda nao existe aqui."""

            def __getattr__(_self, nome: str) -> Any:
                return getattr(MoradasPeloCom(self.com.cliente()), nome)

        def modelo(texto: str, *_: Any) -> str:
            self.ao_modelo.append(texto)
            return "outro"

        super().nova_conversa(
            produtos,
            opcoes_abertas=self._no_ecra,
            classificador=modelo,
            classificador_de_guarda=lambda t, _e: (self.ao_modelo.append(t), "ok")[1],
            **{"moradas": Porta(), **portas},
        )
        self.com.zonas = [dict(z) for z in self.ZONAS]

    def _no_ecra(self, _estado: Any) -> Any:
        saida = self.conversa.saida
        if not saida.enviadas:
            return None
        return aberta_de(
            [{"id": b, "titulo": titulo_do_botao(b)} for b in self._ids(saida.enviadas[-1][2])],
            saida.listas[-1],
        )

    @staticmethod
    def _ids(botoes: Any) -> list[str]:
        return [b if isinstance(b, str) else b["id"] for b in botoes]

    def diz(self, texto: str = "", **troca: Any) -> dict[str, Any]:
        """O texto entra como em producao: o `turno.py` tira a morada antes de o grafo a gravar."""
        if not texto or troca:
            return super().diz(texto, **troca)
        return self.escreve_lote(texto)

    def escreve_lote(self, *textos: str) -> dict[str, Any]:
        self.vezes = getattr(self, "vezes", 0) + 1
        saida = self.conversa.saida
        antes = len(saida.enviadas)
        final = pelo_turno(self.conversa, f"m{self.vezes}", textos, dados=None, morada=separar_a_morada)
        self.assertEqual(len(saida.enviadas), antes + 1, final.get("avisos"))
        self.assertTrue(final["draft"].get("ok"), final["draft"])
        self.assertIsNone(final.get("handoff"))
        return final

    def gravado(self) -> str:
        """Tudo o que o *checkpointer* guardou da conversa, em cada passo de cada turno."""
        c = self.conversa
        return repr([(p.checkpoint, p.metadata, p.pending_writes) for p in c.grafo.checkpointer.list(c.config)])

    def comprar(self) -> dict[str, Any]:
        final = self.diz("quero comprar uma camisa azul")
        # KAM-607: a compra pergunta-se a guarda. O que aqui se vigia e o que vem depois.
        self.assertEqual(self.ao_modelo, ["quero comprar uma camisa azul"])
        self.ao_modelo.clear()
        return final

    def ate_a_referencia(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.toca(f"zona:{VIANA['id']}")
        self.assertIn(TEXTOS["referencia"], self.texto)

    def confirmar(self) -> str:
        return next(b for b in self.botoes if b.startswith("confirm:"))

    def pin(self) -> dict[str, Any]:
        """O cliente mandou a localizacao; quem a guarda e a entrada do canal, antes do turno."""
        for morada in self.com.moradas.values():
            morada["pin"] = morada["pin"] or "guardado"
        return self.diz(type="location")

    @property
    def pediu_localizacao(self) -> bool:
        return self.conversa.saida.localizacoes[-1]

    def janela(self, final: Mapping[str, Any]) -> str:
        return json.dumps([str(m.content) for m in final["messages"]], ensure_ascii=False)


class TestCaminhoFeliz(ComEntrega):
    def test_da_modalidade_a_encomenda(self) -> None:
        self.comprar()
        self.assertIn(TEXTOS["qual_modalidade"], self.texto)
        self.assertEqual(self.resumo(), ["Levantar na loja", "Entrega ao domicílio", "Falar com um colega"])
        self.toca(RECEBER)
        self.assertEqual(self.texto, TEXTOS["qual_zona"])
        self.assertEqual(list(self.lista.values()), ["Maianga", "Viana Sede", "Outra zona"])
        self.assertEqual(
            [l.get("descricao") for l in self.conversa.saida.listas[-1]], ["1 500 Kz", "3 000 Kz", None]
        )
        self.toca(f"zona:{MAIANGA['id']}")
        self.assertEqual(self.texto.splitlines(), ["Taxa de entrega (Maianga): 1 500 Kz", TEXTOS["qual_bairro"]])
        self.assertEqual(list(self.lista.values()), ["Cassenda", "Prenda", "Outro bairro"])
        self.toca(next(iter(self.lista)))
        self.assertEqual(self.texto.splitlines(), ["Taxa de entrega (Maianga): 1 500 Kz", TEXTOS["referencia"]])
        self.assertTrue(self.pediu_localizacao)
        self.assertEqual((self.botoes, self.lista), ((), {}))
        final = self.diz(MORADA)
        self.assertEqual(
            self.texto.splitlines(),
            [
                "Camisa Azul - 1 unidade × 12 500 Kz",
                "Subtotal: 12 500 Kz",
                "Taxa de entrega (Maianga): 1 500 Kz",
                "Total: 14 000 Kz",
                TEXTOS["morada_guardada"],
            ],
        )
        self.assertFalse(self.pediu_localizacao)
        self.assertNotIn("hospital", self.janela(final))
        self.toca(self.confirmar())
        self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)
        (criada,) = self.com.criadas()
        (morada_id, morada), = self.com.moradas.items()
        self.assertEqual(morada, {"zona": MAIANGA["id"], "bairro": "Cassenda", "referencia": MORADA, "pin": None})
        self.assertEqual(
            {c: criada.get(c) for c in ("entrega_modo", "entrega_zona_id", "entrega_esperada_minor", "morada_id")},
            {
                "entrega_modo": "entrega",
                "entrega_zona_id": MAIANGA["id"],
                "entrega_esperada_minor": "150000",
                "morada_id": morada_id,
            },
        )
        self.assertEqual(self.ao_modelo, [])

    def test_levantar_nao_pergunta_mais_nada(self) -> None:
        self.comprar()
        self.toca(LEVANTAR)
        self.assertIn(TEXTOS["so_levantamento"], self.texto)
        self.toca(self.confirmar())
        (criada,) = self.com.criadas()
        self.assertEqual(criada["entrega_modo"], "levantamento")
        self.assertNotIn("entrega_zona_id", criada)
        self.assertEqual(self.com.moradas, {})

    def test_a_modalidade_escrita(self) -> None:
        for dito, espera in (
            ("quero que entreguem em casa", "qual_zona"),
            ("entrega", "qual_zona"),
            ("vou buscar à loja", "so_levantamento"),
        ):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.comprar()
                self.diz(dito)
                self.assertIn(TEXTOS[espera], self.texto)

    def test_o_carrinho_muda_e_a_entrega_fica(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        final = self.diz("quero 2 perfume rosa")
        self.assertIn("Taxa de entrega (Viana Sede): 3 000 Kz", self.texto)
        self.assertIn("Total: 33 501 Kz", self.texto)
        self.assertEqual(len(final["cart"]["linhas"]), 2)
        self.assertEqual(len(self.com.moradas), 1)
        self.confirmar()


class TestSoUmaSaida(ComEntrega):
    def test_loja_so_com_levantamento_nao_pergunta_e_di_lo(self) -> None:
        self.com.zonas = []
        self.comprar()
        self.assertIn(TEXTOS["so_levantamento"], self.texto)
        self.assertEqual(self.resumo(), ["Confirmar", "Mudar carrinho", "Cancelar"])
        self.toca(self.opcao("Mudar carrinho"))
        self.assertNotIn("Mudar a entrega", self.lista.values())

    def test_uma_so_zona_diz_se_com_o_preco(self) -> None:
        self.com.zonas = [dict(VIANA)]
        self.comprar()
        self.toca(RECEBER)
        self.assertEqual(self.texto.splitlines(), ["Taxa de entrega (Viana Sede): 3 000 Kz", TEXTOS["referencia"]])
        self.diz(MORADA)
        self.confirmar()

    def test_uma_so_zona_e_o_cliente_diz_que_e_noutro_sitio(self) -> None:
        for dito in ("outra zona", "é noutro sítio", "não é aí, é no Lobito"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.com.zonas = [dict(VIANA)]
                self.comprar()
                self.toca(RECEBER)
                self.diz(dito)
                self.assertIn(TEXTOS["fora_das_zonas"], self.texto)
                self.assertEqual(self.resumo(), ["Levantar na loja", "Falar com um colega"])
                self.toca(LEVANTAR)
                self.confirmar()

    def test_com_uma_so_zona_voltar_pergunta_como_quer_receber(self) -> None:
        """KAM-671. Nao ha lista de zonas onde voltar."""
        self.com.zonas = [dict(VIANA)]
        self.comprar()
        self.toca(RECEBER)
        self.diz("voltar")
        self.assertIn(LEVANTAR, self.botoes)
        self.assertNotIn(TEXTOS["fora_das_zonas"], self.texto)

    def test_loja_que_so_entrega_vai_direita_a_zona(self) -> None:
        self.com.levanta = False
        self.comprar()
        self.assertIn(TEXTOS["qual_zona"], self.texto)
        self.toca("zona:outra")
        self.assertIn(TEXTOS["ou_um_colega"], self.texto)
        self.assertEqual(self.resumo(), ["Falar com um colega"])

    def test_com_a_flag_do_com_desligada_e_o_carrinho_de_antes(self) -> None:
        self.com.desligado = True
        self.comprar()
        self.assertEqual(self.resumo(), ["Confirmar", "Mudar carrinho", "Cancelar"])
        self.toca(self.confirmar())
        self.assertEqual(self.com.criadas()[0]["entrega_modo"], "levantamento")

    def test_sem_a_porta_a_flag_nao_vale(self) -> None:
        self.assertFalse(Dependencias(tools=None, saida=None, varias_linhas=True, entrega=True).entrega)


class TestListas(ComEntrega):
    def test_dez_zonas_sao_duas_paginas_com_outra_zona_na_ultima(self) -> None:
        self.com.zonas = [zona(n, f"Zona {n}", 100_000 + n) for n in range(1, 11)]
        self.comprar()
        self.toca(RECEBER)
        self.assertEqual(list(self.lista.values()), [*(f"Zona {n}" for n in range(1, 10)), "Ver mais"])
        self.toca("zona:mais")
        self.assertEqual(list(self.lista.values()), ["Zona 10", "Outra zona"])
        self.toca("zona:outra")
        self.assertIn(TEXTOS["fora_das_zonas"], self.texto)

    def test_nove_zonas_cabem_numa_pagina(self) -> None:
        self.com.zonas = [zona(n, f"Zona {n}", 100_000) for n in range(1, 10)]
        self.comprar()
        self.toca(RECEBER)
        self.assertEqual(len(self.lista), 10)
        self.assertEqual(list(self.lista.values())[-1], "Outra zona")

    def test_nove_bairros_em_lista_e_dez_por_texto(self) -> None:
        for quantos in (9, 10):
            with self.subTest(quantos):
                self.nova_conversa(_loja())
                nomes = [f"Bairro {chr(65 + n)}" for n in range(quantos)]
                self.com.zonas = [zona(1, "Maianga", 150_000, *nomes), dict(VIANA)]
                self.comprar()
                self.toca(RECEBER)
                self.toca(f"zona:{self.com.zonas[0]['id']}")
                if quantos == 9:
                    self.assertEqual(list(self.lista.values()), [*nomes, "Outro bairro"])
                    continue
                self.assertIn(TEXTOS["escreva_o_bairro"], self.texto)
                self.assertEqual(self.lista, {})
                self.diz("Bairro C")
                self.assertEqual(next(iter(self.com.moradas.values()))["bairro"], "Bairro C")
                self.assertIn(TEXTOS["referencia"], self.texto)

    def test_outro_bairro_pede_o_nome(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.toca(f"zona:{MAIANGA['id']}")
        self.toca("bairro:outro")
        self.assertIn(TEXTOS["escreva_o_bairro"], self.texto)
        self.diz("Alvalade")
        self.assertEqual(next(iter(self.com.moradas.values()))["bairro"], "Alvalade")

    def test_o_bairro_e_a_rua_na_mesma_frase(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.toca(f"zona:{MAIANGA['id']}")
        self.diz("Cassenda, rua 5, casa azul")
        self.confirmar()
        (morada,) = self.com.moradas.values()
        self.assertEqual((morada["bairro"], morada["referencia"]), ("Cassenda", "rua 5, casa azul"))

    def test_o_bairro_de_outra_zona_muda_o_preco_e_di_lo(self) -> None:
        self.com.zonas[1]["bairros"] = ["Zango", "Estalagem"]
        self.comprar()
        self.toca(RECEBER)
        self.toca(f"zona:{MAIANGA['id']}")
        self.diz("Zango")
        self.assertIn(TEXTOS["bairro_de_outra_zona"], self.texto)
        self.assertIn("Taxa de entrega (Viana Sede): 3 000 Kz", self.texto)
        self.assertIn(TEXTOS["referencia"], self.texto)

    def test_um_bairro_que_a_loja_tirou_da_zona(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.toca(f"zona:{MAIANGA['id']}")
        self.toca(entrega.id_do_bairro(MAIANGA["id"], "Bairro Velho"))
        self.assertIn(FRASE_DO_AVISO["LISTA_ANTIGA"], self.texto)
        self.assertIn("Cassenda", self.lista.values())


class TestDestinoEscrito(ComEntrega):
    def test_o_destino_escolhe_a_zona(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        final = self.diz("é para Viana Sede")
        self.assertIn("Taxa de entrega (Viana Sede): 3 000 Kz", self.texto)
        self.assertNotIn("é para Viana", self.janela(final))
        self.assertEqual(self.ao_modelo, [])

    def test_fora_das_zonas(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.diz("Benguela")
        self.assertIn(TEXTOS["fora_das_zonas"], self.texto)
        self.assertIn(TEXTOS["ou_levantar"], self.texto)
        # E pode ainda escrever outro sitio.
        self.diz("Viana Sede")
        self.assertIn(TEXTOS["referencia"], self.texto)

    def test_na_duvida_volta_a_lista(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.diz("Maianga ou Viana Sede")
        self.assertIn(TEXTOS["varias_zonas"], self.texto)
        self.assertIn("Outra zona", self.lista.values())

    def test_outra_conversa_nao_e_um_destino(self) -> None:
        for dito in ("quanto custa o perfume rosa?", "ver carrinho", "quero um perfume rosa", "bom dia"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.comprar()
                self.toca(RECEBER)
                self.diz(dito)
                self.assertNotIn(TEXTOS["fora_das_zonas"], self.texto)


class TestValidacao(ComEntrega):
    def test_sem_referencia_nem_pin_pede_uma_coisa_de_cada_vez(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.toca(f"zona:{MAIANGA['id']}")
        self.assertNotIn(TEXTOS["referencia"], self.texto)
        self.diz("Cassenda")
        self.assertIn(TEXTOS["referencia"], self.texto)
        self.diz("ver carrinho")
        self.assertIn(TEXTOS["referencia"], self.texto)
        self.assertFalse(any(b.startswith("confirm:") for b in self.botoes))

    def test_uma_pergunta_ou_um_obrigado_nao_sao_a_morada(self) -> None:
        for dito in ("a que horas fecham?", "obrigado", "ok", "quero falar com uma pessoa"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.ate_a_referencia()
                antes = len(self.conversa.saida.enviadas)
                self.conversa.turno(dito)
                self.assertGreaterEqual(len(self.conversa.saida.enviadas), antes)
                self.assertIsNone(next(iter(self.com.moradas.values()))["referencia"])

    def test_um_comando_nao_e_a_morada_nem_o_bairro(self) -> None:
        """KAM-587: «voltar» ficava guardado como o ponto de referencia, e saia o «Confirmar»."""
        for dito in ("voltar", "Voltar atrás", "menu", "ver o menu", "sair", "ajuda", "mostra o catálogo", "ver os produtos"):
            with self.subTest(dito, passo="referencia"):
                self.nova_conversa(_loja())
                self.ate_a_referencia()
                self.diz(dito)
                self.assertIsNone(next(iter(self.com.moradas.values()))["referencia"])
                self.assertFalse(any(b.startswith("confirm:") for b in self.botoes))
            with self.subTest(dito, passo="bairro"):
                self.nova_conversa(_loja())
                self.comprar()
                self.toca(RECEBER)
                self.toca(f"zona:{MAIANGA['id']}")
                final = self.diz(dito)
                self.assertFalse(final["cart"]["entrega"].get("bairro"), final["cart"]["entrega"])

    def test_voltar_dentro_de_uma_frase_ainda_e_a_morada(self) -> None:
        self.ate_a_referencia()
        self.diz("na volta da igreja, casa azul")
        self.assertEqual(next(iter(self.com.moradas.values()))["referencia"], "na volta da igreja, casa azul")

    def test_a_morada_escrita_mais_tarde_ainda_serve(self) -> None:
        self.ate_a_referencia()
        self.diz("a que horas fecham?")
        self.ao_modelo.clear()
        self.diz(MORADA)
        self.confirmar()
        self.assertEqual(self.ao_modelo, [])

    def test_a_morada_que_demora_mais_do_que_o_carrinho(self) -> None:
        """Ramo do prazo: o carrinho venceu enquanto ele escrevia."""
        self.ate_a_referencia()
        self.conversa.relogio.agora += 3_600
        self.diz(MORADA)
        self.confirmar()
        self.assertEqual(self.ao_modelo, [])

    def test_a_morada_vencida_no_com_comeca_outra(self) -> None:
        self.ate_a_referencia()
        self.com.moradas.clear()
        self.diz(MORADA)
        self.confirmar()
        self.assertEqual([m["referencia"] for m in self.com.moradas.values()], [MORADA])

    def test_a_morada_perdida_ao_confirmar_pede_se_outra_vez(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        self.com.moradas.clear()
        self.toca(self.confirmar())
        self.assertIn(TEXTOS["morada_por_repetir"], self.texto)
        self.assertIn(TEXTOS["referencia"], self.texto)
        self.assertEqual(self.com.encomendas, {})
        self.diz(MORADA)
        self.toca(self.confirmar())
        self.assertEqual(len(self.com.encomendas), 1)


class TestOPin(ComEntrega):
    def test_o_pin_completa_a_morada(self) -> None:
        self.ate_a_referencia()
        self.pin()
        self.toca(self.confirmar())
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_pin_e_o_texto_a_seguir_sao_a_mesma_morada(self) -> None:
        for primeiro_o_pin in (True, False):
            with self.subTest(primeiro_o_pin=primeiro_o_pin):
                self.nova_conversa(_loja())
                self.ate_a_referencia()
                for passo in ("pin", "texto") if primeiro_o_pin else ("texto", "pin"):
                    self.pin() if passo == "pin" else self.diz(MORADA)
                self.confirmar()
                (morada,) = self.com.moradas.values()
                self.assertEqual((morada["pin"], morada["referencia"]), ("guardado", MORADA))
                self.assertEqual(self.ao_modelo, [])

    def test_o_pin_antes_da_zona(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.pin()
        self.assertIn(TEXTOS["pin_antes_da_zona"], self.texto)
        self.assertIn("Maianga", self.lista.values())

    def test_o_pin_nao_decide_o_bairro(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.toca(f"zona:{MAIANGA['id']}")
        self.pin()
        self.assertIn(TEXTOS["qual_bairro"], self.texto)

    def test_o_pin_que_nao_se_guardou(self) -> None:
        self.ate_a_referencia()
        self.diz(type="location")
        self.assertIn(TEXTOS["pin_por_ler"], self.texto)
        self.assertTrue(self.pediu_localizacao)


class TestFalhas(ComEntrega):
    def test_o_com_falha_ao_guardar_e_nao_se_avanca(self) -> None:
        self.ate_a_referencia()
        self.com.em_baixo = 1
        final = self.diz(MORADA)
        self.assertIn(TEXTOS["resposta_por_guardar"], self.texto)
        self.assertFalse(any(b.startswith("confirm:") for b in self.botoes))
        self.assertNotIn("hospital", self.janela(final))
        self.assertEqual(self.ao_modelo, [])
        self.diz(MORADA)
        self.confirmar()

    def test_o_com_falha_ao_comecar_a_morada(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.com.em_baixo = 1
        self.toca(f"zona:{VIANA['id']}")
        self.assertIn(TEXTOS["por_ler"], self.texto)
        self.assertEqual(self.resumo(), ["Ver o carrinho", "Falar com um colega"])
        self.toca(self.botoes[0])
        self.assertIn(TEXTOS["referencia"], self.texto)

    def test_o_com_falha_a_ler_o_destino(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.com.em_baixo = 1
        self.diz("é para Viana Sede")
        self.assertIn("Viana Sede", self.lista.values())
        self.assertIn(TEXTOS["resposta_por_guardar"], self.texto)
        self.assertIn(TEXTOS["qual_zona"], self.texto)

    def test_o_turno_repetido_nao_muda_nada(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA, wamid=O_MESMO)
        antes = self.confirmar()
        final = self.diz(MORADA, wamid=O_MESMO)
        self.assertEqual(self.confirmar(), antes)
        self.assertNotIn("hospital", self.janela(final))
        self.assertEqual(self.ao_modelo, [])

    def test_a_porta_nao_leva_o_texto_no_erro(self) -> None:
        def rebenta(*_: Any) -> Any:
            raise ValueError(MORADA)

        porta = MoradasPeloCom(test_com.ClienteDoCom(base="http://com", credencial=lambda: "x", transporte=rebenta))
        with self.assertRaises(MoradaPorGuardar) as erro:
            porta.guardar(tenant_id="t", contact_id="c", turn_id="u", zona_id="z", referencia=MORADA)
        self.assertNotIn("hospital", str(erro.exception))
        self.assertIsNone(erro.exception.__cause__)


class TestMudar(ComEntrega):
    def test_muda_para_levantamento_e_a_taxa_sai(self) -> None:
        """Ramo parcial: a morada fica no COM sem encomenda, e a retencao de la apaga-a."""
        self.ate_a_referencia()
        self.diz(MORADA)
        velho = self.confirmar()
        self.toca(self.opcao("Mudar carrinho"))
        self.toca(self.opcao("Mudar a entrega"))
        self.assertIn(TEXTOS["qual_modalidade"], self.texto)
        self.toca(LEVANTAR)
        self.assertIn("Total: 12 500 Kz", self.texto)
        self.assertNotIn("O preço mudou", self.texto)
        self.assertNotEqual(self.confirmar(), velho)
        novo = self.confirmar()
        self.toca(velho)
        self.assertEqual(self.com.encomendas, {})
        self.toca(novo)
        self.assertNotIn("morada_id", self.com.criadas()[-1])

    def _ate_levantar(self, escrito: bool = False) -> None:
        """Da a morada, e depois escolhe levantar na loja."""
        self.ate_a_referencia()
        self.diz(MORADA)
        self._muda_para(LEVANTAR, "afinal vou levantar na loja" if escrito else None)
        self.assertIn("Total: 12 500 Kz", self.texto)

    def _muda_para(self, toque: str, dito: str | None = None) -> dict[str, Any]:
        if dito is not None:
            return self.diz(dito)
        self.toca(self.opcao("Mudar carrinho"))
        self.toca(self.opcao("Mudar a entrega"))
        return self.toca(toque)

    def test_quem_volta_a_entrega_le_a_morada_que_ja_deu(self) -> None:
        """KAM-646."""
        for escrito in (False, True):
            with self.subTest(escrito=escrito):
                self.nova_conversa(_loja())
                self._ate_levantar(escrito)
                self._muda_para(RECEBER, "afinal quero que entreguem em casa" if escrito else None)
                self.assertIn(TEXTOS["e_esta_a_morada"], self.texto)
                self.toca("morada:certa")
                self.assertIn("Taxa de entrega (Viana Sede): 3 000 Kz", self.texto)
                self.toca(self.confirmar())
                (criada,) = self.com.criadas()
                self.assertIn(criada["morada_id"], self.com.moradas)
                self.assertEqual([m["referencia"] for m in self.com.moradas.values()], [MORADA])

    def test_outra_rua_em_resposta_a_morada_de_antes_fica_so_ela(self) -> None:
        self._ate_levantar()
        self._muda_para(RECEBER)
        self.assertIn(TEXTOS["e_esta_a_morada"], self.texto)
        self.diz("não, é na Rua Nova, casa 3")
        self.diz("sim")
        self.toca(self.confirmar())
        (criada,) = self.com.criadas()
        self.assertNotIn(MORADA, self.com.moradas[criada["morada_id"]]["referencia"])
        self.assertIn("Rua Nova", self.com.moradas[criada["morada_id"]]["referencia"])

    def test_quem_volta_a_entrega_e_diz_outro_sitio_nao_le_a_de_antes(self) -> None:
        self._ate_levantar()
        self._muda_para(RECEBER, "afinal quero que entreguem na Maianga")
        self.assertNotIn(TEXTOS["e_esta_a_morada"], self.texto)

    def test_a_morada_de_antes_que_ja_nao_serve_pede_se_outra_vez(self) -> None:
        self._ate_levantar()
        self._muda_para(RECEBER)
        self.toca("morada:outra")
        self.assertIn(TEXTOS["referencia"], self.texto)
        # E a que o COM ja apagou tambem.
        self.nova_conversa(_loja())
        self._ate_levantar()
        self.com.moradas.clear()
        self._muda_para(RECEBER)
        self.assertNotIn(TEXTOS["e_esta_a_morada"], self.texto)
        self.assertIn(TEXTOS["referencia"], self.texto)

    def test_quem_muda_a_entrega_sem_passar_por_levantar_ve_as_zonas(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        self._muda_para(RECEBER)
        self.assertIn(TEXTOS["qual_zona"], self.texto)

    def test_outra_zona_noutra_lista_comeca_outra_morada(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        self.toca(f"zona:{MAIANGA['id']}")
        self.assertIn(TEXTOS["qual_bairro"], self.texto)
        self.assertEqual(len(self.com.moradas), 2)

    def test_a_taxa_mudou_antes_do_confirmar(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        velho = self.confirmar()
        self.com.zonas[1]["precoMinor"] = "400000"
        self.toca(velho)
        self.assertIn("Taxa de entrega (Viana Sede): 4 000 Kz", self.texto)
        self.assertEqual(self.com.encomendas, {})
        self.assertNotEqual(self.confirmar(), velho)
        self.toca(self.confirmar())
        self.assertEqual(len(self.com.encomendas), 1)

    def test_a_zona_desligada_antes_do_confirmar(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        self.com.zonas[1]["activa"] = False
        self.com.zonas.append(zona(3, "Talatona", 200_000))
        self.toca(self.confirmar())
        self.assertIn(TEXTOS["zona_indisponivel"], self.texto)
        self.assertNotIn("Viana Sede", self.lista.values())
        self.assertEqual(self.com.encomendas, {})

    def test_a_loja_deixou_de_entregar(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        self.com.zonas = []
        self.toca(self.confirmar())
        self.assertIn(TEXTOS["sem_entrega"], self.texto)
        self.assertEqual(self.com.encomendas, {})
        self.confirmar()

    def test_o_preco_do_artigo_muda_com_a_zona_por_escolher(self) -> None:
        self.comprar()
        self.com.loja[CAMISA]["preco"] = 1_300_000
        self.toca(RECEBER)
        self.assertIn(FRASE_DO_AVISO["PRICE_CHANGED"], self.texto)
        self.assertIn(TEXTOS["qual_zona"], self.texto)


class TestAMoradaNaoFicaNaConversa(ComEntrega):
    """O LangGraph grava a entrada antes do primeiro no: o que la entrar cru fica no *checkpoint*."""

    def test_nem_a_rua_nem_o_destino_se_gravam(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.diz("é para Viana Sede")
        self.assertIn(TEXTOS["referencia"], self.texto)
        self.diz(MORADA)
        self.confirmar()
        gravado = self.gravado()
        self.assertIn("[MORADA]", gravado)
        self.assertNotIn("hospital", gravado)
        self.assertNotIn("é para Viana", gravado)

    def test_o_que_afinal_era_outra_conversa_volta_a_janela(self) -> None:
        """Fala do carrinho e nao de um sitio: os outros nos tem de o ler."""
        self.ate_a_referencia()
        final = self.diz("ver carrinho")
        self.assertIn("ver carrinho", self.janela(final))
        final = self.diz("quero 2 perfume rosa para a minha casa")
        self.assertIn("perfume rosa", self.janela(final))
        self.assertEqual(self.com.moradas, {k: dict(m, referencia=None) for k, m in self.com.moradas.items()})

    def test_um_cartao_no_lugar_da_morada_segue_as_guardas(self) -> None:
        self.ate_a_referencia()
        dito = "rua 5, o meu cartão é 4111 1111 1111 1111"
        guardado = self.conversa.grafo.get_state(self.conversa.config).values
        self.assertEqual(separar_a_morada(guardado, "outro-turno", [dito]), (False,))
        self.assertEqual(separar_a_morada(guardado, "outro-turno", [MORADA]), (True,))

    def test_um_lote_em_duas_mensagens(self) -> None:
        self.ate_a_referencia()
        self.escreve_lote("Rua 21 de Janeiro", "perto do hospital geral")
        self.confirmar()
        self.assertNotIn("hospital", self.gravado())
        (morada,) = self.com.moradas.values()
        self.assertEqual(morada["referencia"], "Rua 21 de Janeiro\nperto do hospital geral")


    def test_a_rua_ao_lado_de_um_cancelar_fica_de_fora(self) -> None:
        self.ate_a_referencia()
        self.escreve_lote("rua do hospital, portão azul", "cancelar")
        self.assertNotIn("portão azul", self.gravado())
        self.assertEqual(self.com.encomendas, {})


class TestORevisorEscreve(ComEntrega):
    """O que a revisao adversarial escreveu em cada pergunta, e o que fica guardado."""

    def referencia(self) -> str | None:
        return list(self.com.moradas.values())[-1]["referencia"]

    def test_a_pergunta_da_rua_nao_guarda_outra_conversa(self) -> None:
        for dito, espera in (
            ("afinal vou buscar à loja", "so_levantamento"),
            ("não quero entrega", "so_levantamento"),
            ("mudei de ideias", "qual_modalidade"),
            ("quero mudar a entrega", "qual_modalidade"),
            ("espera um pouco", "referencia"),
            ("não percebi", "referencia"),
            ("não sei o nome da rua", "referencia"),
            ("obrigado, já mando a localização", "referencia"),
            ("quanto é a entrega?", "referencia"),
            # KAM-505: quem esta no computador nao ve o botao, e nada disto e uma morada.
            ("não consigo ver a mensagem", "referencia"),
            ("diz para abrir a mensagem no telemóvel", "referencia"),
            ("estou no computador", "referencia"),
            ("não aparece nada", "referencia"),
            ("não está a aparecer", "referencia"),
            ("a pergunta da rua não aparece", "referencia"),
            ("não consigo ver a rua", "referencia"),
            ("está em branco", "referencia"),
            ("n consigo ver", "referencia"),
            ("não consigo enviar a localização", "referencia"),
            ("outro bairro", "qual_zona"),
            ("entregam ao domingo", None),
            ("podem entregar amanhã de manhã", None),
            ("a primeira", None),
            ("2", None),
            ("junta mais uma camisa azul", None),
            ("preciso de ajuda com sapatos", None),
        ):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.ate_a_referencia()
                self.diz(dito)
                self.assertIsNone(self.referencia())
                if espera is not None:
                    self.assertIn(TEXTOS[espera], self.texto)

    def test_do_computador_a_compra_segue_so_com_a_morada_escrita(self) -> None:
        self.ate_a_referencia()
        self.assertNotIn("botão", self.texto)
        self.diz("não consigo abrir a mensagem")
        self.assertIn(TEXTOS["referencia"], self.texto)
        self.diz("não consigo abrir, é na rua 5, casa azul")
        self.assertIn("rua 5, casa azul", self.referencia() or "")
        self.assertIsNone(list(self.com.moradas.values())[-1]["pin"])
        self.toca(self.confirmar())
        self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)

    def test_o_que_so_se_diz_de_um_sitio_guarda_se(self) -> None:
        for dito in (
            "portão azul",
            "tem uma escola amarela",
            "a minha morada é Golf 2",
            "do outro lado da rua",
            "não sei o nome da rua, mas é ao lado da escola",
            "em frente à loja do senhor João",
            # KAM-505: falam do telemovel, ou do que nao se consegue, e sao moradas.
            "por cima da loja de telemóvel",
            "o meu telemóvel é 923000000, bloco 3",
            "não dá para entrar de carro na rua do hospital",
        ):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.ate_a_referencia()
                self.diz(dito)
                self.assertEqual(self.referencia(), dito)
                self.confirmar()
                self.assertEqual(self.ao_modelo, [])

    def test_levantar_ou_receber_por_escrito_em_qualquer_passo(self) -> None:
        for passo in (RECEBER, f"zona:{MAIANGA['id']}", f"zona:{VIANA['id']}"):
            for dito in ("levantar na loja", "Levantar na loja", "prefiro levantar", "não quero receber em casa"):
                with self.subTest(passo=passo, dito=dito):
                    self.nova_conversa(_loja())
                    self.comprar()
                    self.toca(RECEBER)
                    if passo != RECEBER:
                        self.toca(passo)
                    self.diz(dito)
                    self.assertIn(TEXTOS["so_levantamento"], self.texto)
                    self.confirmar()
        self.diz("afinal quero receber em casa")
        self.assertIn(TEXTOS["qual_zona"], self.texto)

    def test_nao_quero_ir_a_loja_nao_larga_o_carrinho(self) -> None:
        self.comprar()
        final = self.diz("não quero ir à loja, quero receber em casa")
        self.assertIn(TEXTOS["qual_zona"], self.texto)
        self.assertEqual(len(final["cart"]["linhas"]), 1)

    def test_a_opcao_pelo_numero_ou_pela_ordem(self) -> None:
        for dito, zona_escolhida in (("2", VIANA), ("o segundo", VIANA), ("a primeira", MAIANGA)):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.comprar()
                self.toca(RECEBER)
                final = self.diz(dito)
                self.assertEqual(final["cart"]["entrega"]["zona_id"], zona_escolhida["id"])
        self.com.zonas = [zona(n, f"Zona {chr(64 + n)}", 100_000) for n in range(1, 11)]
        self.toca("modo:mudar")
        self.toca(RECEBER)
        self.diz("ver mais")
        self.assertEqual(list(self.lista.values()), ["Zona J", "Outra zona"])

    def test_a_morada_escrita_em_bocados_junta_se(self) -> None:
        self.ate_a_referencia()
        for dito in ("Rua da farmácia", "portão azul", "afinal é na rua da escola"):
            self.diz(dito)
            self.confirmar()
        self.assertEqual(self.referencia(), "Rua da farmácia / portão azul / afinal é na rua da escola")
        self.assertEqual(self.ao_modelo, [])
        self.assertNotIn("portão azul", self.gravado())

    def test_a_morada_e_uma_pergunta_no_mesmo_lote(self) -> None:
        self.ate_a_referencia()
        self.escreve_lote("Rua da farmácia, portão azul", "a que horas fecham?")
        self.assertEqual(self.referencia(), "Rua da farmácia, portão azul")
        self.assertIn(TEXTOS["outro_pedido"], self.texto)
        self.confirmar()
        self.assertNotIn("portão azul", self.gravado())

    def test_a_morada_e_outra_compra_na_mesma_frase(self) -> None:
        self.ate_a_referencia()
        self.diz("Rua 5, casa azul, e quero mais um perfume rosa")
        self.assertEqual(self.referencia(), "Rua 5, casa azul")
        self.assertIn(TEXTOS["outro_pedido"], self.texto)

    def test_tudo_de_uma_vez(self) -> None:
        """O que o cliente adianta nao se volta a perguntar."""
        self.comprar()
        self.escreve_lote("quero receber em casa", "Viana Sede", "rua 5, casa azul")
        self.assertEqual(self.referencia(), "rua 5, casa azul")
        self.confirmar()
        self.nova_conversa(_loja())
        self.comprar()
        self.toca(RECEBER)
        self.diz("fica no Cassenda, rua 5, casa azul")
        (morada,) = self.com.moradas.values()
        self.assertEqual((morada["bairro"], morada["referencia"]), ("Cassenda", "rua 5, casa azul"))
        self.confirmar()

    def test_a_rua_antes_da_zona_pede_se_depois(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.diz("rua da farmácia, portão azul")
        self.assertIn(TEXTOS["morada_antes_da_zona"], self.texto)
        self.assertIn("Maianga", self.lista.values())
        self.assertEqual(self.com.moradas, {})

    def test_a_rua_em_vez_do_bairro_guarda_se_e_o_bairro_pergunta_se(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.toca(f"zona:{MAIANGA['id']}")
        self.diz("Rua da farmácia, portão azul")
        (morada,) = self.com.moradas.values()
        self.assertEqual((morada["bairro"], morada["referencia"]), (None, "Rua da farmácia, portão azul"))
        self.assertIn(TEXTOS["qual_bairro"], self.texto)
        self.diz("Prenda")
        self.confirmar()

    def test_mudar_de_zona_nao_diz_que_o_preco_mudou(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.diz("é para Viana Sede")
        self.assertNotIn("O preço mudou", self.texto)
        self.diz(MORADA)
        self.assertNotIn("O preço mudou", self.texto)
        self.diz("outra zona")
        self.diz("é para o Cassenda")
        self.assertNotIn("O preço mudou", self.texto)

    def test_a_taxa_que_muda_na_mesma_zona_diz_se(self) -> None:
        self.ate_a_referencia()
        self.com.zonas[1]["precoMinor"] = "400000"
        self.diz(MORADA)
        self.assertIn("O preço mudou", self.texto)

    def test_depois_de_outra_conversa_a_zona_ainda_se_le(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.diz("a que horas fecham?")
        self.diz("Viana Sede")
        self.assertIn(TEXTOS["referencia"], self.texto)
        self.diz("a que horas fecham?")
        self.diz("outra zona")
        self.assertIn(TEXTOS["qual_zona"], self.texto)

    def test_dias_depois_ja_nao_e_a_morada(self) -> None:
        for passaram, dito in ((3_700, "Mateus da esquina larga"), (90_000, MORADA)):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.ate_a_referencia()
                self.conversa.relogio.agora += passaram
                self.diz(dito if passaram > 86_400 else "chinelos havaianas pretos")
                self.assertIsNone(self.referencia())

    def test_a_compra_seguinte_pergunta_outra_vez(self) -> None:
        for passo in ("comprada", "vencida"):
            with self.subTest(passo):
                self.nova_conversa(_loja())
                self.ate_a_referencia()
                self.diz(MORADA)
                if passo == "comprada":
                    self.toca(self.confirmar())
                else:
                    self.conversa.relogio.agora += 3_600
                self.diz("quero comprar 2 perfume rosa")
                self.assertIn(TEXTOS["qual_modalidade"], self.texto)

    def test_perguntar_se_entregam_num_sitio(self) -> None:
        self.comprar()
        self.diz("entregam em Viana Sede?")
        self.assertIn("(Viana Sede): 3 000 Kz", self.texto)
        self.nova_conversa(_loja())
        self.comprar()
        self.diz("entregam no Benfica?")
        # KAM-642: ainda nao viu onde a loja entrega, e a lista diz-lho.
        self.assertIn(TEXTOS["fora_destas_zonas"], self.texto)
        self.assertEqual(list(self.lista.values()), ["Maianga", "Viana Sede", "Outra zona"])
        self.toca("zona:outra")
        self.assertIn(TEXTOS["ou_levantar"], self.texto)

    def test_em_casa_e_a_modalidade_e_nao_um_bairro(self) -> None:
        for dito in ("em casa", "na minha casa", "prefiro em casa, por favor", "receber em casa", "quero que entreguem em casa"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.comprar()
                self.diz(dito)
                self.assertIn(TEXTOS["qual_zona"], self.texto)
                self.assertNotIn("não está nas zonas", self.texto)

    def test_o_nome_de_uma_zona_em_vez_de_receber(self) -> None:
        self.comprar()
        self.diz("Viana Sede")
        self.assertIn("(Viana Sede): 3 000 Kz", self.texto)

    def test_o_dia_da_entrega_e_com_a_loja(self) -> None:
        for dito in ("pode ser amanhã de manhã?", "amanhã de manhã", "entregam ao sábado?", "quanto tempo demora a entrega?", "quando chega?"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.ate_a_referencia()
                self.diz(dito)
                self.assertIn(TEXTOS["dia_com_a_loja"], self.texto)
                self.assertIn(TEXTOS["referencia"], self.texto, "a pergunta da rua repete-se")
                self.assertEqual(self.com.moradas and next(iter(self.com.moradas.values()))["referencia"], None)
                self.diz(MORADA)
                confirmar = self.confirmar()
                self.diz(dito)
                self.assertIn(TEXTOS_DAS_ESCOLHAS["dia_com_a_loja"], self.texto)
                # Saem outra vez com o titulo que tinham, e por isso sao dicionarios.
                self.assertIn(confirmar, self._ids(self.botoes), "a pergunta nao mudou o carrinho")
                self.toca(confirmar)
                self.assertEqual(len(self.com.criadas()), 1)

    def test_o_dia_a_pergunta_de_como_quer_receber(self) -> None:
        for dito in ("amanhã", "hoje", "pode ser amanhã", "quando chega?"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.comprar()
                self.diz(dito)
                self.assertIn(TEXTOS["dia_com_a_loja"], self.texto)
                self.assertIn(TEXTOS["qual_modalidade"], self.texto)
                self.assertIn(RECEBER, self._ids(self.botoes))

    def test_o_pedido_feito_pergunta_se_pelo_estado(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        self.toca(self.confirmar())
        for dito in ("quando chega o meu pedido?", "quando entregam o meu pedido?"):
            self.assertEqual(self.diz(dito)["intent"], "encomenda", dito)
            self.assertNotIn(TEXTOS["dia_com_a_loja"], self.texto)

    def test_uma_entrega_nao_e_um_artigo_a_juntar(self) -> None:
        self.comprar()
        self.diz("e uma entrega")
        self.assertIn(TEXTOS["qual_zona"], self.texto)

    def test_casa_depois_da_morada_mostra_o_resumo(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        confirmar = self.confirmar()
        self.diz("em casa")
        self.assertIn(confirmar, self._ids(self.botoes))
        self.assertEqual(self.referencia(), MORADA)

    def test_falar_do_dia_nao_tapa_outra_conversa(self) -> None:
        from kamba_agr.verticais.vendedor.leitura_da_entrega import fala_de_quando

        for dito in ("pago amanhã", "pago na entrega amanhã", "amanhã levo mais 2", "depois digo", "mais tarde", "quero levantar hoje",
                     "quando abrem?", "quero comprar uma camisa para amanhã", "boa tarde", "quanto custa a entrega hoje?"):
            with self.subTest(dito):
                self.assertFalse(fala_de_quando(dito, True))
        self.assertFalse(fala_de_quando("pode ser amanhã?", False), "sem a entrega escolhida nao se sabe o que")

    def test_o_preco_da_entrega_antes_de_escolher(self) -> None:
        self.comprar()
        self.diz("quanto é a entrega?")
        self.assertEqual([l.get("descricao") for l in self.conversa.saida.listas[-1]], ["1 500 Kz", "3 000 Kz", None])

    def test_loja_que_so_entrega_e_o_cliente_quer_levantar(self) -> None:
        self.com.levanta = False
        self.comprar()
        self.diz("prefiro levantar na loja")
        self.assertIn(TEXTOS["sem_levantamento"], self.texto)
        self.assertIn(TEXTOS["qual_zona"], self.texto)

    def test_a_proposta_que_falha_nao_perde_a_pergunta(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.com.avarias["/internal/propose-cart"] = [(503, "UPSTREAM_DOWN")] * 3
        self.diz("é para Viana Sede")
        self.com.avarias.clear()
        self.diz(MORADA)
        self.assertEqual((self.ao_modelo, self.referencia()), ([], MORADA))
        self.confirmar()

    def test_um_pin_sem_compra_nao_repete_a_ultima(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        self.toca(self.confirmar())
        final = self.diz(type="location")
        self.assertNotIn("Camisa Azul", self.texto)
        self.assertEqual(len(self.com.encomendas), 1, final.get("intent"))


class ComEntregaEDados(ComDasEntregas, ComDosDados):
    """O COM com as duas flags: as rotas do KAM-394 por cima das zonas e moradas."""


class TestComOsDadosDoCliente(ComDados):
    """Criterio 4: o contacto de quem recebe e o do WhatsApp, com os botoes do KAM-394."""

    COM = ComEntregaEDados
    PORTAS = ComEntrega.PORTAS

    def nova_conversa(self, produtos: Any, **portas: Any) -> None:
        caso = self

        class Porta:
            def __getattr__(_self, nome: str) -> Any:
                return getattr(MoradasPeloCom(caso.com.cliente()), nome)

        super().nova_conversa(produtos, moradas=Porta(), **portas)
        self.com.zonas = [dict(VIANA)]

    def ate_ao_nome(self) -> None:
        self.escreve("quero comprar uma camisa azul")
        self.toca(RECEBER)
        self.escreve(MORADA)
        self.assertIn("Taxa de entrega (Viana Sede): 3 000 Kz", self.texto)
        self.assertEqual((self.texto.splitlines()[-1], self.encomendas), (DOS_DADOS["nome"], 0))

    def test_a_morada_depois_o_nome_e_o_numero_do_whatsapp(self) -> None:
        self.ate_ao_nome()
        self.escreve(NOME)
        self.assertEqual(self.texto, DOS_DADOS["numero"])
        self.toca("dados:numero:whatsapp")
        self.assertIn("Taxa de entrega (Viana Sede): 3 000 Kz", self.texto)
        self.assertEqual(self.com.escritas, [("nome", "dado", NOME), ("numero", "whatsapp", None)])
        self.toca(self.opcao("Confirmar"))
        (criada,) = self.com.criadas()
        self.assertEqual(criada["morada_id"], next(iter(self.com.moradas)))
        gravado = repr([(p.checkpoint, p.pending_writes) for p in self.conversa.grafo.checkpointer.list(self.conversa.config)])
        for dito in ("hospital", NOME):
            self.assertNotIn(dito, gravado)

    def test_a_morada_na_pergunta_do_nome_nao_e_o_nome(self) -> None:
        for dito in ("portão azul", "Maria, rua da farmácia, portão azul"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.ate_ao_nome()
                self.escreve(dito)
                self.assertEqual(self.com.escritas, [])
                (morada,) = self.com.moradas.values()
                self.assertEqual(morada["referencia"], f"{MORADA} / {dito}")
                self.assertEqual(self.texto.splitlines()[-1], DOS_DADOS["nome"])
        self.escreve("João da Praça")
        self.assertEqual(self.com.escritas, [("nome", "dado", "João da Praça")])

    def test_outro_numero_para_quem_recebe(self) -> None:
        self.ate_ao_nome()
        self.escreve(NOME)
        self.toca("dados:numero:outro")
        self.escreve("923 111 222")
        self.assertIn(("numero", "dado"), [e[:2] for e in self.com.escritas])
        self.assertIn("Taxa de entrega (Viana Sede): 3 000 Kz", self.texto)

    def test_o_nome_nao_se_junta_a_morada_nem_a_morada_ao_nome(self) -> None:
        self.ate_ao_nome()
        self.escreve(NOME)
        (morada,) = self.com.moradas.values()
        self.assertEqual(morada["referencia"], MORADA)
        self.assertEqual(self.com.ficha["nome"], ("dado", NOME))


class TestMudarONomeNumaEntrega(TestComOsDadosDoCliente):
    """KAM-398: com a revisao, o nome muda-se no «Alterar» e a entrega fica como estava."""

    PORTAS = {**ComEntrega.PORTAS, "revisao": True}

    def test_o_nome_novo_volta_ao_resumo_com_a_mesma_morada(self) -> None:
        self.com.ficha = {"nome": ("dado", NOME), "numero": ("whatsapp", None)}
        self.escreve("quero comprar uma camisa azul")
        self.toca(RECEBER)
        self.escreve(MORADA)
        self.toca(self.opcao("Alterar"))
        self.assertEqual(list(self.lista.values()), ["Nome", "Mudar a entrega", "Carrinho", "Falar com um colega"])
        self.toca(self.opcao("Nome"))
        self.escreve("Domingos Kiala")
        self.assertEqual(self.com.ficha["nome"], ("dado", "Domingos Kiala"))
        self.assertIn(saida.MARCA_DO_NOME, self.texto)
        self.assertIn(saida.MARCA_DA_MORADA_NO_RESUMO, self.texto)
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])
        (morada,) = self.com.moradas.values()
        self.assertEqual(morada["referencia"], MORADA)
        self.assertEqual(self.encomendas, 0)


class TestTextos(unittest.TestCase):
    def test_nenhum_leva_algarismos(self) -> None:
        self.assertEqual([n for n, t in TEXTOS.items() if any(c.isdigit() for c in t)], [])

    def test_os_ids_validam_a_forma(self) -> None:
        for botao in ("modo:outro", "zona:", "zona:abc", "bairro:xyz", "ponto:outra", "zona:mais:1"):
            self.assertIsNone(entrega.toque_na_entrega(botao), botao)
        for botao in (LEVANTAR, "modo:mudar", "zona:mais", f"zona:{VIANA['id']}", "bairro:outro"):
            self.assertEqual(entrega.toque_na_entrega(botao), botao)


class ComDasEntregasEOsMeios(ComDasEntregas):
    """O COM que diz tambem os meios, como o verdadeiro faz com as duas flags."""

    meios: tuple[str, ...] | None = None

    def _propor(self, rota: str, corpo: dict[str, Any]) -> RespostaDoCom:
        resposta = super()._propor(rota, corpo)
        if self.meios is not None and corpo.get("com_meios") is True and resposta.estado == 200:
            resposta.corpo["valor"]["meios"] = list(self.meios)
        return resposta


class TestDesistirDoPedido(ComEntrega):
    """KAM-480. So a entrega que se paga em numerario pede que se avise a loja."""

    COM = ComDasEntregasEOsMeios
    PORTAS = {**ComEntrega.PORTAS, "revisao": True, "meios": True}

    def test_so_o_numerario_a_porta_pede_que_se_avise_a_loja(self) -> None:
        custa, nao_custa = DA_REVISAO["desistir_na_entrega"], DA_REVISAO["desistir"]
        for em_casa, meios, dita, calada in (
            (True, ("numerario_entrega",), custa, nao_custa),
            (True, ("transferencia", "numerario_entrega"), custa, nao_custa),
            (True, ("transferencia",), nao_custa, custa),
            (False, ("numerario_loja",), nao_custa, custa),
            (False, ("transferencia",), nao_custa, custa),
            # O COM de hoje nao oferece este meio a quem levanta; se o oferecer, nao ha entrega a avisar.
            (False, ("transferencia", "numerario_entrega"), nao_custa, custa),
        ):
            with self.subTest(em_casa=em_casa, meios=meios):
                self.setUp()
                self.com.meios = meios
                if em_casa:
                    self.ate_a_referencia()
                    self.diz(MORADA)
                else:
                    self.comprar()
                    self.toca(LEVANTAR)
                self.assertIn(dita, self.texto)
                self.assertNotIn(calada, self.texto)


class TestComARevisao(ComEntrega):
    """KAM-398 e KAM-395 no mesmo resumo: cada coisa diz-se uma vez, e muda-se no «Alterar»."""

    PORTAS = {**ComEntrega.PORTAS, "revisao": True}

    def ate_ao_resumo(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)

    def test_o_resumo_de_uma_entrega(self) -> None:
        self.ate_ao_resumo()
        self.assertEqual(
            self.texto.splitlines(),
            [
                "Camisa Azul - 1 unidade × 12 500 Kz",
                "Subtotal: 12 500 Kz",
                "Taxa de entrega (Viana Sede): 3 000 Kz",
                "Total: 15 500 Kz",
                f"Entrega ao domicílio: {saida.MARCA_DA_MORADA_NO_RESUMO}",
                TEXTOS["morada_guardada"],
                DA_REVISAO["desistir"],
            ],
        )

    def test_o_resumo_de_um_levantamento_di_lo_uma_vez(self) -> None:
        self.comprar()
        self.toca(LEVANTAR)
        self.assertIn(DA_REVISAO["na_loja"], self.texto)
        self.assertNotIn(TEXTOS["so_levantamento"], self.texto)

    def test_o_alterar_muda_a_entrega(self) -> None:
        self.ate_ao_resumo()
        self.toca(next(b for b in self.botoes if b.startswith("cart:rever:")))
        self.assertIn("modo:mudar", self.lista)
        self.toca("modo:mudar")
        self.assertIn(TEXTOS["qual_modalidade"], self.texto)

    def test_mudar_de_morada_ou_para_levantar_volta_ao_resumo_com_o_mesmo_carrinho(self) -> None:
        """Criterio 2 do KAM-398. A morada nova e outra, e a encomenda leva a ultima."""
        self.ate_ao_resumo()
        antes = self.conversa.grafo.get_state(self.conversa.config).values["cart"]["linhas"]
        self.toca(next(b for b in self.botoes if b.startswith("cart:rever:")))
        self.toca("modo:mudar")
        self.toca(RECEBER)
        self.toca(f"zona:{VIANA['id']}")
        final = self.diz("Rua da Farmácia, portão verde")
        self.assertEqual(list(final["cart"]["linhas"]), list(antes))
        self.assertEqual(self.texto.count(saida.MARCA_DA_MORADA_NO_RESUMO), 1)
        self.assertNotIn("portão", self.texto)
        self.toca(next(b for b in self.botoes if b.startswith("cart:rever:")))
        self.toca("modo:mudar")
        final = self.toca(LEVANTAR)
        self.assertEqual(list(final["cart"]["linhas"]), list(antes))
        self.assertNotIn(saida.MARCA_DA_MORADA_NO_RESUMO, self.texto)
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])
        self.assertEqual(self.com.criadas(), [])

    def test_a_marca_e_o_tecto_sao_os_do_envio(self) -> None:
        raiz = Path(__file__).resolve().parents[3]
        fonte = (raiz / "packages/core-ts/src/resposta/morada.ts").read_text(encoding="utf-8")
        self.assertIn(f'MARCA_DA_MORADA_NO_RESUMO = "{saida.MARCA_DA_MORADA_NO_RESUMO}"', fonte)
        self.assertIn(f"MAXIMO_DA_MORADA_ENVIADA = {saida.MAXIMO_DA_MORADA_ENVIADA};", fonte)

    def test_a_morada_conta_para_o_tecto_dos_botoes(self) -> None:
        justo = "x" * (saida.MAXIMO_DO_TEXTO_COM_BOTOES - saida.MAXIMO_DA_MORADA_ENVIADA)
        self.assertEqual(saida.accao_que_cabe(justo + saida.MARCA_DA_MORADA_NO_RESUMO, ("cancelar",), ())[1], ())
        self.assertEqual(len(saida.accao_que_cabe("x" + justo + saida.MARCA_DA_MORADA_NO_RESUMO, ("cancelar",), ())[1]), 1)


class ComEntregaEPontos(ComDasEntregas, ComDosPontos):
    def __init__(self, produtos: list[Any]) -> None:
        ComDosPontos.__init__(self, produtos)
        ComDasEntregas.__init__(self, produtos)
        self.pontos = [dict(TALATONA), dict(LOJA_2)]
        #: So a flag das moradas desligada no COM; os pontos continuam a vir.
        self.sem_entregas = False

    def _propor(self, rota: str, corpo: dict[str, Any]) -> RespostaDoCom:
        if self.sem_entregas:
            corpo = {c: v for c, v in corpo.items() if c != "com_opcoes_de_entrega"}
        return super()._propor(rota, corpo)


class TestComOsPontos(ComEntrega):
    """KAM-397: quem ia receber em casa e toca num ponto da loja passa a levantar la."""

    COM = ComEntregaEPontos
    PORTAS = {**ComEntrega.PORTAS, "pontos": True, "revisao": True}

    def test_o_ponto_so_se_pergunta_a_quem_levanta(self) -> None:
        self.comprar()
        self.assertFalse(any(i.startswith("ponto:") for i in self.lista))
        self.toca(LEVANTAR)
        self.assertTrue(any(i.startswith("ponto:") for i in self.lista))

    def test_sem_nada_para_escolher_o_resumo_diz_o_ponto(self) -> None:
        """A loja sem zonas, e o COM com a flag dele desligada: um ponto diz-se, dois perguntam-se."""
        for com_desligado in (False, True):
            for pontos in (1, 2):
                with self.subTest(com_desligado=com_desligado, pontos=pontos):
                    self.nova_conversa(_loja())
                    self.com.zonas = []
                    self.com.sem_entregas = com_desligado
                    self.com.pontos = self.com.pontos[:pontos]
                    self.comprar()
                    if pontos == 1:
                        self.assertIn("Loja Talatona", self.texto)
                        self.assertTrue(self.confirmar())
                    else:
                        self.assertTrue(any(i.startswith("ponto:") for i in self.lista))

    def test_sem_ponto_com_o_carrinho_muda_se_ou_recebe_se_em_casa(self) -> None:
        """KAM-391: dizia que a loja so faz entregas, a quem ja tinha escolhido onde levantar."""
        self.comprar()
        self.toca(LEVANTAR)
        self.toca(f"ponto:{TALATONA['id']}")
        self.com.falta_em = lambda _skus: (TALATONA["id"], LOJA_2["id"])
        self.toca(self.confirmar())
        self.assertIn(DO_PONTO["nenhum_com_o_artigo"], self.texto)
        self.assertNotIn(TEXTOS["sem_levantamento"], self.texto)
        self.toca(next(i for i in self.lista if i.startswith("modo:")))
        self.toca(RECEBER)
        self.assertNotIn("Levantar em", self.texto)

    def test_tocar_num_ponto_antigo_muda_para_levantamento(self) -> None:
        self.ate_a_referencia()
        self.diz(MORADA)
        self.toca(f"ponto:{TALATONA['id']}")
        self.assertNotIn("Taxa de entrega", self.texto)
        self.assertIn("Loja Talatona", self.texto)
        self.toca(self.confirmar())
        (criada,) = self.com.criadas()
        self.assertEqual(
            (criada["entrega_modo"], criada["levantamento_ponto_id"], criada.get("morada_id")),
            ("levantamento", TALATONA["id"], None),
        )


class TestZonaDeGraca(ComEntrega):
    ZONAS = (zona(3, "Talatona", 0),)

    def test_diz_se_a_zona_e_que_nao_se_paga(self) -> None:
        for portas in ({}, {"revisao": True}):
            with self.subTest(portas):
                self.nova_conversa(_loja(), **portas)
                self.comprar()
                self.toca(RECEBER)
                self.assertIn("Taxa de entrega (Talatona): 0 Kz", self.texto)
                self.diz(MORADA)
                self.assertIn("Taxa de entrega (Talatona): 0 Kz", self.texto)
                self.assertNotIn(DA_REVISAO["na_loja"], self.texto)
                self.assertNotIn(TEXTOS["so_levantamento"], self.texto)



class TestOPerigoNoMeioDaEntrega(ComEntrega):
    """KAM-607, achado 1 da revisao: a frase ficava gravada como referencia da morada, e ninguem a lia."""

    FRASE = "rua 5, o meu marido não me deixa sair de casa"

    def test_a_frase_nao_se_guarda_e_passa_a_uma_pessoa(self) -> None:
        self.ate_a_referencia()
        antes = dict(self.com.moradas)
        final = pelo_turno(self.conversa, "m-perigo", (self.FRASE,), dados=None, morada=separar_a_morada)
        final = final or self.conversa.grafo.get_state(self.conversa.config).values
        self.assertEqual((final["guard"]["veredicto"], final["handoff_motivo"]), ("sensitive", "perigo"))
        self.assertEqual(self.com.moradas, antes)
        self.assertNotIn("marido", str(final["messages"]) + str(final.get("cart")))

    def test_uma_morada_continua_a_ser_uma_morada(self) -> None:
        self.ate_a_referencia()
        final = pelo_turno(
            self.conversa, "m-morada", ("casa azul, se eu não estiver deixem com a vizinha",), dados=None, morada=separar_a_morada
        )
        final = final or self.conversa.grafo.get_state(self.conversa.config).values
        self.assertEqual(final["guard"]["veredicto"], "ok")


if __name__ == "__main__":
    unittest.main()
