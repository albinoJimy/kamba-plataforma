"""KAM-598: tres frases normais que estragavam o pedido sem ninguem dar por isso.

A conversa que entrava na morada, a lista antiga que trocava o bairro ja escolhido, e o segundo artigo de uma frase
que se calava. As opcoes abertas sao as de producao: as da ultima resposta **com opcoes**, e nao as da ultima.
"""

from __future__ import annotations

import unittest
from typing import Any, Final
from unittest import mock

from kamba_agr import saida
from kamba_agr.escolhas import Aberta, Opcao, aberta_de
from kamba_agr.moradas_de_entrega import MARCA_DA_MORADA
from kamba_agr.saidas_do_ecra import so_de_saida
from kamba_agr.verticais.vendedor import fakes, varios_artigos
from kamba_agr.verticais.vendedor.entrega import ja_respondida
from kamba_agr.verticais.vendedor.fakes import Produto
from kamba_agr.verticais.vendedor.leitura_da_entrega import ENGANO, ESPERA, FORA, FRACO, MORADA, NADA, ler
from kamba_agr.verticais.vendedor.ponto_da_compra import BAIRRO, ZONA
from kamba_agr.verticais.vendedor.ponto_da_compra import MORADA as NA_MORADA
from kamba_agr.verticais.vendedor.ponto_da_compra import CONTACTO, NOME
from kamba_agr.verticais.vendedor.textos import TEXTOS_DA_ENTREGA, TEXTOS_DO_CARRINHO
from test_carrinho_de_varias_linhas import CAMISA, PERFUME, _loja
from test_ponto_da_compra import NosPontos

PERGUNTA: Final = TEXTOS_DA_ENTREGA["e_esta_a_morada"]
#: Moradas verdadeiras sem nenhuma palavra que so se diga de um sitio.
ESTRANHAS: Final = ("quinta da Dona Rosa", "a minha tia Joana sabe")


class ComoEmProducao(NosPontos):
    def _no_ecra(self, _estado: Any) -> Any:
        saida_ = self.conversa.saida
        for (_, _, botoes), lista in reversed(list(zip(saida_.enviadas, saida_.listas, strict=True))):
            ids = [b["id"] if isinstance(b, dict) else b for b in lista or botoes]
            if ids and not so_de_saida(ids):
                pares = [b if isinstance(b, dict) else {"id": b, "titulo": saida.titulo_do_botao(b)} for b in botoes]
                return aberta_de(pares, lista)
        return None

    @property
    def morada(self) -> tuple[str | None, str | None]:
        guardada = list(self.com.moradas.values())[-1]
        return guardada.get("bairro"), guardada.get("referencia")

    def com_a_morada(self, texto: str = "Rua 9, portão azul") -> dict[str, Any]:
        self.ir_ate(NA_MORADA)
        final = self.fala(texto)
        self.assertEqual(self.ponto(final), NOME)
        return final


class TestAConversaNaoEntraNaMorada(ComoEmProducao):
    def test_com_a_morada_completa(self) -> None:
        for frase in ("vou ao banco fazer a transferência", "estou no hospital, já respondo", "o banco está fechado"):
            with self.subTest(frase):
                self.com_a_morada()
                final = self.fala(frase)
                self.assertEqual(self.morada, ("Cassenda", "Rua 9, portão azul"))
                self.assertEqual(self.ponto(final), NOME)
                self.assertTrue(self.texto)

    def test_o_nome_dito_com_a_quadra_le_se(self) -> None:
        """KAM-673. Ia tudo para a morada, e o nome voltava a pedir-se."""
        self.com_a_morada()
        self.assertEqual(self.ponto(self.fala("o meu nome é Ana, quadra 5 lote 12")), CONTACTO)
        self.assertEqual(self.morada, ("Cassenda", "Rua 9, portão azul"))

    def test_a_pergunta_da_rua(self) -> None:
        for frase in ("vou ao banco fazer a transferência", "continuar", "amanhã de manhã", "isso mesmo", "depois das 17h", "depois do almoço"):
            with self.subTest(frase):
                self.ir_ate(NA_MORADA)
                final = self.fala(frase)
                self.assertEqual(self.morada, ("Cassenda", None))
                self.assertEqual(self.ponto(final), NA_MORADA)

    def test_a_pergunta_do_bairro(self) -> None:
        for frase in ("vou ao banco", "continuar", "amanhã", "enganei-me no bairro", "preciso ir ao banco", "chego a casa às 18h", "só recebo na sexta", "a net está má"):
            with self.subTest(frase):
                self.ir_ate(BAIRRO)
                final = self.fala(frase)
                self.assertEqual(self.morada, (None, None))
                self.assertEqual(self.ponto(final), BAIRRO)

    def test_ao_lado_do_bairro_a_conversa_tambem_pergunta(self) -> None:
        self.ir_ate(BAIRRO)
        self.assertEqual(self.ponto(self.fala("Cassenda, vou ao banco")), NA_MORADA)
        self.assertIn(PERGUNTA, self.texto)

    def test_moradas_de_ca_guardam_se_sem_pergunta(self) -> None:
        for escrita in (
            "Rua direita da Samba", "atrás do Kero", "por cima do BFA", "casa da mãe da Joana", "Lt 7 Qd 3",
            "Av. 21, nº 4", "Bairro Hoje Ya Henda, casa 3", "depois da ponte, à esquerda", "prédio da Sonangol",
        ):
            with self.subTest(escrita):
                self.com_a_morada(escrita)
                self.assertEqual(self.morada[0], "Cassenda")

    def test_a_morada_em_bocados_continua_a_juntar_se(self) -> None:
        for bocado in ("casa 3", "ao lado da farmácia", "portão verde", "Quadra 5 lote 12"):
            with self.subTest(bocado):
                self.com_a_morada("Rua 9")
                final = self.fala(bocado)
                self.assertEqual(self.morada, ("Cassenda", f"Rua 9 / {bocado}"))
                self.assertEqual(self.ponto(final), NOME)


class TestNaDuvidaPergunta(ComoEmProducao):
    def test_uma_morada_estranha_nao_se_perde_nem_se_aceita_calada(self) -> None:
        for escrita in ESTRANHAS:
            for resposta in ("sim", "é essa mesmo", "Sim, é esta", "#morada:certa"):
                with self.subTest(escrita, resposta=resposta):
                    self.ir_ate(NA_MORADA)
                    final = self.fala(escrita)
                    self.assertIn(PERGUNTA, self.texto)
                    self.assertEqual(self.ponto(final), NA_MORADA)
                    toca = resposta[0] == "#"
                    final = self.conversa.turno(botao=resposta[1:]) if toca else self.fala(resposta)
                    self.assertEqual(self.morada, ("Cassenda", escrita))
                    self.assertEqual(self.ponto(final), NOME)

    def test_o_nao_larga_a_e_volta_a_pedir(self) -> None:
        for resposta in ("não", "Escrever outra", "#morada:outra", "enganei-me"):
            with self.subTest(resposta):
                self.ir_ate(NA_MORADA)
                self.fala(ESTRANHAS[0])
                toca = resposta[0] == "#"
                final = self.conversa.turno(botao=resposta[1:]) if toca else self.fala(resposta)
                self.assertEqual((self.ponto(final), self.morada), (BAIRRO, (None, None)))

    def test_o_que_se_escreve_a_seguir_junta_se_e_a_pergunta_volta(self) -> None:
        """Trocar calado perdia a que estava certa: era o achado 1 da revisao."""
        for bocado in ("portão verde", "Rua 9, casa 3"):
            with self.subTest(bocado):
                self.ir_ate(NA_MORADA)
                self.fala(ESTRANHAS[0])
                final = self.fala(bocado)
                self.assertIn(PERGUNTA, self.texto)
                self.assertEqual((self.ponto(final), self.morada), (NA_MORADA, ("Cassenda", f"{ESTRANHAS[0]} / {bocado}")))

    def test_as_maneiras_de_dizer_que_e(self) -> None:
        for sim in ("ya", "está certo", "certa", "confirmo a morada", "sim é essa a morada", ("sim", "obrigado")):
            with self.subTest(sim):
                self.ir_ate(NA_MORADA)
                self.fala(ESTRANHAS[0])
                self.fala("vou ao banco")
                self.assertIn(PERGUNTA, self.texto)
                final = self.fala(*sim) if isinstance(sim, tuple) else self.fala(sim)
                self.assertEqual((self.ponto(final), self.morada), (NOME, ("Cassenda", ESTRANHAS[0])))

    def test_o_sim_com_mais_na_mesma_rajada(self) -> None:
        for rajada, fica in (
            (("sim", "portão verde"), ("Cassenda", f"{ESTRANHAS[0]} / portão verde")),
            (("não", "Rua 9"), (None, "Rua 9")),
        ):
            with self.subTest(rajada):
                self.ir_ate(NA_MORADA)
                self.fala(ESTRANHAS[0])
                self.fala(*rajada)
                self.assertEqual(self.morada, fica)

    def test_uma_morada_ao_lado_de_outra_conversa_guarda_se_e_pergunta_se(self) -> None:
        for frase in ("casa 12 da tia Joana, depois ligo", "vivenda da Joana, vou sair mas a empregada recebe"):
            with self.subTest(frase):
                self.ir_ate(NA_MORADA)
                self.viu.clear()
                final = self.fala(frase)
                self.assertIn(PERGUNTA, self.texto)
                self.assertEqual(self.morada, ("Cassenda", frase))
                self.assertEqual(self.viu, [])
                self.assertNotIn("Joana", repr(final))

    def test_com_a_morada_completa_tambem_pergunta(self) -> None:
        self.com_a_morada()
        final = self.fala("estou no hospital")
        self.assertIn(PERGUNTA, self.texto)
        self.assertEqual(self.ponto(final), NA_MORADA)

    def test_um_confirmar_antigo_nao_regista_com_a_duvida_aberta(self) -> None:
        self.com_a_morada()
        self.fala("Zuleica Ndembo")
        self.conversa.turno(botao="dados:numero:whatsapp")
        confirmar = self.no_ecra("confirm:")
        self.fala("estou no hospital")
        self.conversa.turno(botao=confirmar)
        self.assertEqual(self.com.registados, {})
        self.assertIn(PERGUNTA, self.texto)

    def test_um_botao_antigo_nao_larga_uma_morada_certa(self) -> None:
        final = self.com_a_morada()
        for botao in ("morada:outra", "morada:certa"):
            final = self.conversa.turno(botao=botao)
            self.assertEqual((self.ponto(final), self.morada), (NOME, ("Cassenda", "Rua 9, portão azul")))

    def test_a_duvida_nao_leva_a_morada_ao_modelo_nem_a_janela(self) -> None:
        self.ir_ate(NA_MORADA)
        self.viu.clear()
        final = self.fala(ESTRANHAS[1])
        self.assertEqual(self.viu, [])
        self.assertNotIn("Joana", repr(final))
        self.assertIn(MARCA_DA_MORADA, repr(final["messages"]))

    def test_na_mesma_rajada_a_rua_e_o_resto_nao_perguntam(self) -> None:
        self.assertTrue(ler("Rua 9").certo)
        self.assertFalse(ler("estou no hospital").certo)
        self.assertFalse(ler(ESTRANHAS[0]).certo)


class TestEnganeiMe(ComoEmProducao):
    def test_volta_a_pergunta_em_que_se_enganou(self) -> None:
        casos = (
            (NA_MORADA, "enganei-me no bairro", BAIRRO),
            (NA_MORADA, "não era isso", BAIRRO),
            (NA_MORADA, "enganei-me na zona", ZONA),
            (BAIRRO, "enganei-me na zona", ZONA),
            (BAIRRO, "não era isso", ZONA),
        )
        for ponto, frase, fica in casos:
            with self.subTest(frase, ponto=ponto):
                self.ir_ate(ponto)
                self.assertEqual(self.ponto(self.fala(frase)), fica)

    def test_o_que_emenda_vale_logo(self) -> None:
        self.ir_ate(NA_MORADA)
        final = self.fala("enganei-me no bairro, é Prenda")
        self.assertEqual((self.ponto(final), self.morada), (NA_MORADA, ("Prenda", None)))
        self.ir_ate(NA_MORADA)
        self.assertEqual(self.ponto(self.fala("enganei-me na zona, é Viana Sede")), NA_MORADA)

    def test_com_tudo_dado_so_se_disser_em_que(self) -> None:
        self.com_a_morada()
        self.assertEqual(self.ponto(self.fala("enganei-me")), NOME)
        self.assertEqual(self.ponto(self.fala("enganei-me no bairro")), BAIRRO)

    def test_o_que_manda_mais_do_que_o_engano(self) -> None:
        for ponto in (BAIRRO, NA_MORADA):
            with self.subTest(ponto):
                self.ir_ate(ponto)
                self.assertEqual(self.carrinho(self.fala("enganei-me, quero cancelar")), {})
                self.ir_ate(ponto)
                self.assertTrue(self.fala("não é isso, quero falar com uma pessoa").get("handoff"))
                self.ir_ate(ponto)
                self.assertEqual(self.carrinho(self.fala("enganei-me, quero dois perfumes rosa")), {CAMISA: 1, PERFUME: 2})
                self.assertNotIn(TEXTOS_DO_CARRINHO["faltam_artigos"], self.texto)

    def test_o_engano_no_pedido_nao_e_na_morada(self) -> None:
        for frase in ("enganei-me no artigo", "enganei-me na quantidade, são 2", "está errado o total"):
            with self.subTest(frase):
                self.ir_ate(NA_MORADA)
                self.fala(frase)
                self.assertEqual(self.morada, ("Cassenda", None))

    def test_a_emenda_de_uma_morada_completa_nao_vai_ao_modelo(self) -> None:
        self.com_a_morada("Rua 5")
        self.viu.clear()
        final = self.fala("está errada, é a casa da tia Joana")
        self.assertEqual((self.ponto(final), self.morada), (BAIRRO, (None, "é a casa da tia Joana")))
        self.assertEqual(self.viu, [])
        self.assertNotIn("Joana", repr(final))

    def test_o_que_a_frase_diz(self) -> None:
        casos = {
            "enganei-me no bairro": (ENGANO, "bairro"),
            "desculpe, enganei-me": (ENGANO, ""),
            "não é esse bairro": (ENGANO, "bairro"),
            "não me enganei, é mesmo aí": (FRACO, "não me enganei, é mesmo aí"),
            "continuar": (NADA, ""),
            # KAM-642: marcar um dia ja tem resposta (`DIA_COM_A_LOJA`); adiar continua a esperar.
            "amanhã às 10h": (FORA, ""),
            "mais tarde": (ESPERA, ""),
            "vou pagar agora": (FORA, ""),
            "Rua do Banco, vou lá ter": (MORADA, "Rua do Banco, vou lá ter"),
        }
        for frase, (tipo, texto) in casos.items():
            with self.subTest(frase):
                dito = ler(frase)
                self.assertEqual((dito.tipo, dito.texto), (tipo, texto))


class TestAListaAntiga(ComoEmProducao):
    def test_uma_posicao_nao_troca_o_que_ja_se_escolheu(self) -> None:
        for frase in ("o segundo", "2", "opção 2"):
            for pelo_meio in ((), ("onde fica a loja?",)):
                with self.subTest(frase, pelo_meio=pelo_meio):
                    self.ir_ate(NA_MORADA)
                    for outra in pelo_meio:
                        self.fala(outra)
                    final = self.fala(frase)
                    self.assertEqual(self.morada, ("Cassenda", None))
                    self.assertEqual(self.carrinho(final), {CAMISA: 1})
                    self.assertIn(TEXTOS_DA_ENTREGA["referencia"], self.texto)

    def test_a_pergunta_por_responder_continua_a_aceitar_a_posicao(self) -> None:
        for pelo_meio in ((), ("onde fica a loja?",)):
            with self.subTest(pelo_meio=pelo_meio):
                self.ir_ate(BAIRRO)
                for outra in pelo_meio:
                    self.fala(outra)
                self.fala("o segundo")
                self.assertEqual(self.morada, ("Prenda", None))

    def test_o_nome_de_outro_bairro_troca_o(self) -> None:
        for pelo_meio in ((), ("onde fica a loja?",)):
            with self.subTest(pelo_meio=pelo_meio):
                self.ir_ate(NA_MORADA)
                for outra in pelo_meio:
                    self.fala(outra)
                self.fala("Prenda")
                self.assertEqual(self.morada, ("Prenda", None))

    def test_a_lista_do_carrinho_nao_e_da_entrega(self) -> None:
        """O «Mudar a entrega» vai nela, e a lista continua aberta com a entrega completa."""
        final = self.com_a_morada()
        aberta = Aberta((Opcao("cart:alterar:x", "Mudar quantidade"), Opcao(saida.MODO_POR_MUDAR, "Mudar a entrega")), True)
        self.assertFalse(ja_respondida(final, aberta))


class TestDoisArtigosNaFrase(ComoEmProducao):
    def diz(self, *frases: str) -> dict[str, Any]:
        self.nova_conversa(_loja())
        final: dict[str, Any] = {}
        for frase in frases:
            final = self.fala(frase)
        return final

    def test_entram_os_dois_com_a_quantidade_de_cada_um(self) -> None:
        casos = {
            "quero comprar uma camisa azul e um perfume rosa": (1, 1),
            "quero comprar 2 camisas azul e 3 perfumes rosa": (2, 3),
            "quero comprar uma camisa azul\num perfume rosa": (1, 1),
            "quero comprar uma camisa azul, dois perfumes rosa": (1, 2),
            "vou levar uma camisa azul e um perfume rosa": (1, 1),
            "bom dia, quero comprar 2 camisa azul e 1 perfume rosa": (2, 1),
            "quero comprar uma camisa azul e um perfume rosa para a minha mãe, obrigado": (1, 1),
            "quero comprar uma camisa azul e um perfume rosa, quanto fica?": (1, 1),
            "quero uma camisa azul e perfume rosa": (1, 1),
            "quero 1 camisa azul 1 perfume rosa": (1, 1),
            # KAM-631: o modo de receber e a hora nao sao parte do nome.
            "boa tarde quero 2 camisas azul e 1 perfume rosa pra levantar hoje": (2, 1),
            "quero 2 camisas azul para levantar e 1 perfume rosa": (2, 1),
            "quero 2 camisas azul e 1 perfume rosa para entrega em casa amanhã de manhã": (2, 1),
            "quero 2 camisas azul e 1 perfume rosa pra ir buscar na loja à tarde": (2, 1),
            "quero 2 camisas azul e 1 perfume rosa pra levantar na sexta às 15h": (2, 1),
            "quero para levar hoje 2 camisas azul e 1 perfume rosa": (2, 1),
        }
        for frase, (camisas, perfumes) in casos.items():
            with self.subTest(frase):
                self.assertEqual(self.carrinho(self.diz(frase)), {CAMISA: camisas, PERFUME: perfumes})
                self.assertNotIn(TEXTOS_DO_CARRINHO["faltam_artigos"], self.texto)

    def test_a_frase_dos_testes_exploratorios(self) -> None:
        """KAM-631: «carregadores» nao casava com «Carregador», e «pra levantar hoje» entrava no nome do cabo.

        O indice a serio le os plurais e o duplo nao. Com o indice: `test_indice.py` da `tests_produtos`.
        """
        cruas = fakes._palavras
        duplo = mock.patch.object(fakes, "_palavras", lambda t: [p.removesuffix("es") for p in cruas(t)])
        duplo.start()
        self.addCleanup(duplo.stop)
        loja = [Produto("car", "Carregador de parede", "fixo", 600_000, 24), Produto("cab", "Cabo USB tipo C", "fixo", 250_000, 20)]
        for frase in (
            "boa tarde quero 2 carregadores e 1 cabo usb pra levantar hoje",
            "quero 2 carregadores e 1 cabo usb",
            "quero 2 carregadores de parede, 1 cabo usb",
        ):
            with self.subTest(frase):
                self.nova_conversa(loja)
                self.assertEqual(self.carrinho(self.fala(frase)), {"car": 2, "cab": 1})
                self.assertNotIn(TEXTOS_DO_CARRINHO["faltam_artigos"], self.texto)

    def test_o_numero_que_descreve_o_artigo_nao_e_outro_pedido(self) -> None:
        """Achado da revisao: «1 suporte para 2 televisores» juntava dois televisores ao carrinho."""
        for frase in (
            "quero 1 suporte para 2 televisores", "quero 1 mochila para levar 2 computadores",
            "1 extensão para 4 carregadores", "1 faqueiro com 6 colheres", "1 faqueiro com seis colheres",
        ):
            with self.subTest(frase):
                self.assertEqual(varios_artigos.talvez_varios(frase), (frase,))
                self.assertEqual(varios_artigos.pedidos_da_frase(frase), (frase,))

        frase = "quero 1 suporte para 2 televisores e 1 cabo usb"
        self.assertEqual(varios_artigos.pedidos_da_frase(frase), ("quero 1 suporte para 2 televisores", "1 cabo usb"))

    def test_um_nome_com_para_entrega_nao_ganha_ao_outro(self) -> None:
        sacos = [Produto("e", "Camisa para entrega", "fixo", 100, 9), Produto("l", "Camisa escolar", "fixo", 100, 9),
                 Produto("c", "Cabo USB", "fixo", 100, 9)]
        self.nova_conversa(sacos)
        self.assertEqual(self.carrinho(self.fala("quero 2 camisas e 1 cabo usb")), {"c": 1})
        self.assertIn(TEXTOS_DO_CARRINHO["faltam_artigos"], self.texto)

    def test_os_plurais(self) -> None:
        for pedido, nome in (
            ("2 carregadores", "Carregador de parede"), ("3 garrafões", "Garrafão de água"), ("2 pães", "Pão"), ("2 telemóveis", "Telemóvel"),
            ("2 colares", "Colar"), ("4 luzes", "Luz de tecto"), ("2 nuvens", "Nuvem"), ("2 torres", "Torre"), ("2 chaves", "Chave"),
        ):
            with self.subTest(pedido):
                self.assertTrue(varios_artigos.diz_o_artigo(pedido, nome))
        self.assertFalse(varios_artigos.diz_o_artigo("2 carregadores", "Cabo para carregador"))

    def test_juntam_se_ao_que_la_estava_e_o_turno_repetido_nao_soma(self) -> None:
        final = self.diz("quero comprar uma camisa azul", "quero comprar um perfume rosa e mais uma camisa azul")
        self.assertEqual(self.carrinho(final), {CAMISA: 2, PERFUME: 1})

    def test_o_que_nao_se_acha_diz_se(self) -> None:
        for frase in ("quero comprar uma camisa azul e um telemóvel", "quero comprar uma camisa azul e uma preta"):
            with self.subTest(frase):
                self.assertEqual(self.carrinho(self.diz(frase)), {CAMISA: 1})
                self.assertIn(TEXTOS_DO_CARRINHO["faltam_artigos"], self.texto)

    def test_uma_saudacao_nao_e_um_artigo(self) -> None:
        for frase in ("bom dia, quero uma camisa azul", "Olá mano, quero uma camisa azul", "quero uma camisa azul para amanhã"):
            with self.subTest(frase):
                self.assertEqual(self.carrinho(self.diz(frase)), {CAMISA: 1})
                self.assertNotIn(TEXTOS_DO_CARRINHO["faltam_artigos"], self.texto)

    def test_acima_do_maximo_juntam_se_os_primeiros_e_diz_se(self) -> None:
        final = self.diz("quero uma camisa azul, um perfume rosa, uma tv, um rádio, um bidão, um telemóvel")
        self.assertEqual(self.carrinho(final), {CAMISA: 1, PERFUME: 1})
        self.assertIn(TEXTOS_DO_CARRINHO["faltam_artigos"], self.texto)

    def test_uma_medida_nao_sao_sacos(self) -> None:
        self.nova_conversa([*_loja(), Produto("a25", "Arroz 25 kg", "fixo", 100_000, 50)])
        self.assertEqual(self.carrinho(self.fala("quero 5 kg de arroz e 1 camisa azul")), {CAMISA: 1})
        self.assertIn(TEXTOS_DO_CARRINHO["faltam_artigos"], self.texto)

    def test_e_o_que_se_pede_a_seguir_junta_se(self) -> None:
        final = self.diz("quero comprar uma camisa azul e um telemóvel", "quero comprar perfume rosa")
        self.assertEqual(self.carrinho(final), {CAMISA: 1, PERFUME: 1})

    def test_um_artigo_com_e_no_nome_e_um_so(self) -> None:
        self.nova_conversa([*_loja(), Produto("kit", "Conjunto de uma panela e uma tampa", "fixo", 100_000, 5)])
        self.assertEqual(self.carrinho(self.fala("quero comprar o conjunto de uma panela e uma tampa")), {"kit": 1})

    def test_o_que_se_parte(self) -> None:
        casos = {
            "quero comprar uma camisa azul": 1,
            "quero comprar uma camisa azul, 2 unidades": 1,
            "quero comprar uma camisa preta e branca": 1,
            "tem uma camisa azul e um perfume?": 1,
            "2 camisas e mais 1 saia, 3 perfumes": 3,
        }
        for frase, partes in casos.items():
            with self.subTest(frase):
                self.assertEqual(len(varios_artigos.pedidos_da_frase(frase)), partes)

    def test_so_o_nome_inteiro_junta(self) -> None:
        casos = (
            ("uma camisa azul", "Camisa Azul", True),
            ("2 camisas azuis", "Camisa Azul", True),
            ("um perfume", "Perfume Rosa", True),
            ("uma preta", "Saia Preta", False),
            ("uma branca", "Meia Branca", False),
            ("uma camisa preta", "Camisa Azul", False),
            ("um", "Camisa Azul", False),
        )
        for pedido, nome, serve in casos:
            with self.subTest(pedido, nome=nome):
                self.assertIs(varios_artigos.diz_o_artigo(pedido, nome), serve)

    def test_dois_que_servem_por_igual_nao_se_adivinham(self) -> None:
        self.nova_conversa([Produto("c1", "Camisa Azul Escura", "fixo", 100, 5), Produto("c2", "Camisa Azul Clara", "fixo", 100, 5)])
        """Fica o que ja acontece a quem pede um so, e diz-se que falta outro."""
        final = self.fala("quero comprar uma camisa azul e um perfume")
        self.assertEqual(self.carrinho(final), {"c1": 1})
        self.assertIn(TEXTOS_DO_CARRINHO["faltam_artigos"], self.texto)
        self.nova_conversa([Produto("c1", "Camisa Azul Escura", "fixo", 100, 5), Produto("c2", "Camisa Azul Clara", "fixo", 100, 5)])
        self.assertEqual(self.carrinho(self.fala("quero comprar uma camisa azul")), {"c1": 1})


if __name__ == "__main__":
    unittest.main()
