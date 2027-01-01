"""As variantes de um produto, pelo COM contra a base real (KAM-389).

O que so aqui se mede: o que a `kamba_app` escreve com a RLS, o que se vende e o que se recusa, e o que
acontece as combinacoes quando o produto muda. As regras do texto estao em `services/com/tests/variantes.test.ts`.
"""

from __future__ import annotations

import concurrent.futures
import json
import pathlib
import time
import unittest

import ligacao
from tests import factories
from tests_entrada.encomendas import SKU, EncomendasDoCom
from tests_entrada.test_entrada import esperar_por

RAIZ = pathlib.Path(__file__).resolve().parents[2]
POLO = "POLO"
EIXOS = [{"nome": "Cor", "valores": ["azul", "preto"]}, {"nome": "Tamanho", "valores": ["M", "42"]}]


def c(cor: str, tamanho: str, stock: int = 5, preco: int | None = None) -> dict:
    return {"valores": [cor, tamanho], "stock": stock, "precoMinor": preco}


class ComVariantes(EncomendasDoCom):
    FLAGS = {"COM_VARIANTES": "1", "COM_STOCK_DO_DONO": "1", "COM_FICHA_DO_PRODUTO": "1", "COM_PONTOS_DE_STOCK": "1"}

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({**cls.FLAGS, **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            " versao_politica, origem, conteudo_sha256) "
            "VALUES (%s, 'categoria', 'moda', 'permitida', ARRAY['moda'], '1.0.0+m.2', 'regra', %s)",
            (self.tenant, b"x" * 32))
        self.cursor.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, "
            "  stock_quantidade, estado, categoria) "
            "VALUES (%s, %s, 'Polo', 'fixo', 500000, 'garantido', 3, 'publicado', 'moda')", (self.tenant, POLO))

    def aprovar(self, nome: str, eixos: list[dict]) -> None:
        """Sem classificador neste processo, os textos aprova-os antes uma pessoa."""
        textos = [nome, *(f"{e['nome']}: {', '.join(e['valores'])}" for e in eixos)]
        self.assertEqual(self.chamar("screen", {
            "sujeito_tipo": "produto", "sujeito_ref": POLO, "textos": textos,
            "finalidade": "classificacao_de_catalogo", "prazo_ms": 20_000})[0], 200)
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            " versao_politica, origem, conteudo_sha256) SELECT tenant_id, sujeito_tipo, sujeito_ref, 'permitida', regras, "
            " versao_politica, 'humano', conteudo_sha256 FROM platform.screening_decision "
            " WHERE tenant_id = %s ORDER BY criado_at DESC, id DESC LIMIT 1", (self.tenant,))

    def ler(self, sku: str = POLO, actor: str = "dono") -> dict:
        codigo, resposta = self.chamar("product-variants", {"sku": sku}, actor=actor)
        self.assertEqual(codigo, 200, resposta)
        return resposta["valor"]

    def gravar(self, combinacoes: list[dict], *, eixos: list[dict] = EIXOS, nome: str = "Polo", versao: str | None = None,
               aprovar: bool = True, com=None) -> tuple[int, dict]:
        if aprovar and eixos:
            self.aprovar(nome, eixos)
        return self.chamar("save-product-variants", {
            "sku": POLO, "nome": nome, "eixos": eixos, "combinacoes": combinacoes,
            "versao": versao or self.ler()["versao"]}, com, actor="dono")

    def gravada(self, combinacoes: list[dict], **campos: object) -> dict:
        codigo, resposta = self.gravar(combinacoes, **campos)
        self.assertEqual((codigo, resposta.get("valor", {}).get("desfecho")), (200, "gravada"), f"{resposta}{self.com.diagnostico()}")
        return resposta["valor"]["variantes"]

    def recusada(self, combinacoes: list[dict], **campos: object) -> tuple:
        antes = self.linhas()
        codigo, resposta = self.gravar(combinacoes, **campos)
        self.assertEqual((codigo, resposta["valor"]["desfecho"]), (200, "recusada"), resposta)
        self.assertEqual(self.linhas(), antes, "uma recusa nao escreve nada")
        return resposta["valor"]["motivo"], resposta["valor"]["qual"]

    def linhas(self) -> dict[str, tuple]:
        self.cursor.execute(
            "SELECT sku, nome, estado, preco_tipo, preco_minor, stock_quantidade, stock_reservada FROM platform.offer_terms "
            " WHERE tenant_id = %s AND (sku = %s OR variante_de = %s) ORDER BY sku", (self.tenant, POLO, POLO))
        return {linha[0]: tuple(linha[1:]) for linha in self.cursor.fetchall()}

    def propor(self, sku: str, qty: int = 1) -> tuple[int, object]:
        codigo, resposta = self.chamar("propose-cart", {
            "contact_id": self.contacto, "draft_id": "d-1", "draft_version": 1, "entrega_modo": "levantamento",
            "linhas": [{"sku": sku, "qty": qty}]})
        return codigo, resposta.get("erro") or resposta["valor"]["total_minor"]

    def mudar(self, sku: str, sets: str) -> None:
        self.cursor.execute(f"UPDATE platform.offer_terms SET {sets} WHERE tenant_id = %s AND sku = %s", (self.tenant, sku))


class TestGravar(ComVariantes):
    def test_o_produto_passa_a_vender_se_pelas_combinacoes(self) -> None:
        self.assertEqual(self.propor(POLO), (200, "500000"))
        self.gravada([c("azul", "M", 2), c("preto", "42", 1, 600_000)])
        self.assertEqual(self.linhas(), {
            "POLO": ("Polo", "publicado", "fixo", 500_000, None, 0),
            "POLO-azul-m": ("Polo (azul, M)", "publicado", "fixo", 500_000, 2, 0),
            "POLO-preto-42": ("Polo (preto, 42)", "publicado", "fixo", 600_000, 1, 0),
        })
        self.assertEqual(self.propor(POLO)[1], "VALIDATION_ERROR")
        self.assertEqual(self.propor("POLO-azul-m"), (200, "500000"))
        self.assertEqual(self.propor("POLO-azul-42")[1], "NOT_FOUND")

    def test_o_assistente_le_o_que_se_vende_sem_numeros_e_tambem_pela_combinacao(self) -> None:
        self.gravada([c("azul", "M", 2), c("preto", "42", 0)])
        lida = self.ler("POLO-azul-m", actor="agente")
        self.assertEqual((lida["sku"], [e["chave"] for e in lida["eixos"]]), (POLO, ["cor", "tamanho"]))
        self.assertEqual([(x["sku"], x["valores"], x["comStock"]) for x in lida["combinacoes"]],
                         [("POLO-azul-m", ["azul", "m"], True), ("POLO-preto-42", ["preto", "42"], False)])
        self.assertEqual(set(lida["combinacoes"][0]), {"sku", "nome", "valores", "comStock", "publicada"})
        self.assertNotIn("versao", lida)

    def test_uma_encomenda_reserva_a_combinacao_e_nao_o_produto(self) -> None:
        self.gravada([c("azul", "M", 1), c("preto", "M", 4)])
        self.criar({**self.confirmacao_de("POLO-azul-m")})
        self.assertEqual({s: x[5] for s, x in self.linhas().items()}, {"POLO": 0, "POLO-azul-m": 1, "POLO-preto-m": 0})
        self.assertFalse(next(x for x in self.ler(actor="agente")["combinacoes"] if x["sku"] == "POLO-azul-m")["comStock"])

    def confirmacao_de(self, sku: str) -> dict:
        corpo = {"contact_id": self.contacto, "draft_id": "d-2", "draft_version": 1, "entrega_modo": "levantamento",
                 "linhas": [{"sku": sku, "qty": 1}]}
        codigo, proposta = self.chamar("propose-cart", corpo)
        self.assertEqual(codigo, 200, proposta)
        return {**corpo, "cart_id": proposta["valor"]["cart_id"], "total_esperado_minor": proposta["valor"]["total_minor"]}

    def test_tirar_e_repor_uma_combinacao_e_a_mesma_linha(self) -> None:
        self.gravada([c("azul", "M"), c("preto", "M")])
        self.gravada([c("preto", "M")])
        self.assertEqual(self.linhas()["POLO-azul-m"][1], "arquivado")
        self.assertEqual(self.propor("POLO-azul-m")[1], "NOT_FOUND")
        self.gravada([c("azul", "M", 9), c("preto", "M")])
        self.assertEqual(self.linhas()["POLO-azul-m"], ("Polo (azul, M)", "publicado", "fixo", 500_000, 9, 0))

    def test_mudar_a_escrita_de_um_valor_ou_o_nome_nao_faz_outra_combinacao(self) -> None:
        self.gravada([c("azul", "M")])
        self.gravada([c("Azul", "M")], nome="Polo clássico",
                     eixos=[{"nome": "Cor", "valores": ["Azul"]}, {"nome": "Tamanho", "valores": ["M"]}])
        self.assertEqual({s: x[0] for s, x in self.linhas().items()}, {"POLO": "Polo clássico", "POLO-azul-m": "Polo clássico (Azul, M)"})

    def test_mudar_os_eixos_arquiva_as_antigas_e_sem_eixos_volta_a_simples(self) -> None:
        self.gravada([c("azul", "M")])
        self.gravada([{"valores": ["azul"], "stock": 1, "precoMinor": None}], eixos=EIXOS[:1])
        self.assertEqual({s: x[1] for s, x in self.linhas().items()}, {"POLO": "publicado", "POLO-azul": "publicado", "POLO-azul-m": "arquivado"})
        self.gravada([], eixos=[])
        self.assertEqual((self.linhas()["POLO"], self.linhas()["POLO-azul"][1]), (("Polo", "publicado", "fixo", 500_000, 0, 0), "arquivado"))

    def test_partir_um_eixo_em_dois_com_os_mesmos_codigos(self) -> None:
        """«azul M» passa a «azul» e «M»: o codigo da combinacao e o mesmo, e a linha tambem."""
        num_so = [{"nome": "Modelo", "valores": ["azul M", "preto M"]}]
        self.gravada([{"valores": ["azul M"], "stock": 4, "precoMinor": None}], eixos=num_so)
        self.mudar("POLO-azul-m", "stock_reservada = 1")
        self.gravada([c("azul", "M", 7)])
        self.assertEqual(self.linhas()["POLO-azul-m"], ("Polo (azul, M)", "publicado", "fixo", 500_000, 7, 1))
        self.gravada([{"valores": ["azul M"], "stock": 4, "precoMinor": None}], eixos=num_so)
        self.assertEqual(self.linhas()["POLO-azul-m"], ("Polo (azul M)", "publicado", "fixo", 500_000, 4, 1))

    def test_com_o_stock_por_ponto_uma_combinacao_nao_se_tira(self) -> None:
        self.gravada([c("azul", "M", 3), c("preto", "M", 3)])
        self.cursor.execute("INSERT INTO platform.stock_points (tenant_id, nome, actor_type, actor_id) "
                            "VALUES (%s, 'Armazem', 'owner', 'ensaio') RETURNING id", (self.tenant,))
        ponto = self.cursor.fetchone()[0]
        self.cursor.execute("INSERT INTO platform.stock_levels (tenant_id, sku, ponto_id, quantidade) VALUES (%s, 'POLO-azul-m', %s, 3)",
                            (self.tenant, ponto))
        self.assertEqual(self.recusada([c("preto", "M", 3)]), ("repartido", "Polo (azul, M)"))

    def test_uma_combinacao_tirada_enquanto_a_encomenda_espera_nao_se_reserva(self) -> None:
        self.gravada([c("azul", "M", 3), c("preto", "M", 3)])
        corpo = self.confirmacao_de("POLO-azul-m")
        with concurrent.futures.ThreadPoolExecutor(1) as fio, ligacao.ligar("admin") as outra:
            outra.autocommit = False
            outra.cursor().execute("UPDATE platform.offer_terms SET estado = 'arquivado' WHERE tenant_id = %s AND sku = 'POLO-azul-m'", (self.tenant,))
            criada = fio.submit(self.chamar, "create-order", corpo)
            time.sleep(1)
            self.assertFalse(criada.done(), "a encomenda tinha de esperar pela linha")
            outra.commit()
            self.assertNotEqual(criada.result(30)[0], 200)
        self.assertEqual(self.linhas()["POLO-azul-m"][5], 0)

    def test_um_carrinho_so_se_lembra_com_o_produto_a_venda(self) -> None:
        self.gravada([c("azul", "M", 3)])
        self.cursor.execute(
            "INSERT INTO platform.saved_carts (tenant_id, contact_id, draft_id, total_minor, linhas, expira_at) "
            "VALUES (%s, %s, 'd-1', 500000, '[{\"sku\": \"POLO-azul-m\", \"qty\": 1}]', now() + interval '1 day') RETURNING saved_cart_id",
            (self.tenant, self.contacto))
        carrinho = self.cursor.fetchone()[0]
        fonte = (RAIZ / "services/com/src/carrinhos/consultas.ts").read_text(encoding="utf-8")
        vende_se = fonte.split("AS parou,")[1].split(" AS vende_se")[0]
        for estado, esperado in (("publicado", True), ("pausado", False)):
            self.mudar(POLO, f"estado = '{estado}'")
            self.cursor.execute(f"SELECT {vende_se} FROM platform.saved_carts c WHERE c.saved_cart_id = %s", (carrinho,))
            self.assertEqual(self.cursor.fetchone()[0], esperado)

    def test_o_que_se_recusa_nao_escreve_nada(self) -> None:
        self.gravada([c("azul", "M", 3), c("preto", "M", 3)])
        self.mudar("POLO-azul-m", "stock_reservada = 2")
        self.assertEqual(self.recusada([c("preto", "M", 3)]), ("reservado", "Polo (azul, M)"))
        self.assertEqual(self.recusada([c("azul", "M", 1), c("preto", "M", 3)]), ("abaixo", "Polo (azul, M)"))
        self.oferta_solta("POLO-preto-42")
        self.assertEqual(self.recusada([c("azul", "M", 3), c("preto", "42")]), ("sku_ocupado", "POLO-preto-42"))
        self.mudar(POLO, "preco_minor = 0")  # KAM-630: uma combinacao sem preco herdava os 0 Kz
        self.assertEqual(self.recusada([c("azul", "M", 3), c("preto", "M", 3)])[0], "sem_preco")
        self.mudar(POLO, "categoria = categoria, preco_tipo = 'a_partir_de'")
        self.assertEqual(self.recusada([c("azul", "M", 3), c("preto", "M", 3)])[0], "sem_preco")

    def oferta_solta(self, sku: str) -> None:
        self.cursor.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, estado) "
            "VALUES (%s, %s, 'Outro', 'fixo', 1, 'indicativo', 'rascunho')", (self.tenant, sku))

    def test_um_produto_com_reservas_nao_passa_a_ter_variantes(self) -> None:
        self.mudar(POLO, "stock_reservada = 1")
        self.assertEqual(self.recusada([c("azul", "M")]), ("reservado", None))

    def test_textos_que_ninguem_leu_nao_se_gravam_e_os_proibidos_recusam_se(self) -> None:
        antes = self.linhas()
        self.assertEqual(self.gravar([c("azul", "M")], aprovar=False)[0], 503)
        self.assertEqual(self.linhas(), antes)
        proibido = [{"nome": "Sabor", "valores": ["cerveja"]}]
        # O texto dos eixos foi aprovado por uma pessoa; o nome da combinacao le-se com as regras, e nao passa.
        self.assertEqual(self.recusada([{"valores": ["cerveja"], "stock": 1, "precoMinor": None}], eixos=proibido),
                         ("textos", "Polo (cerveja)"))

    def test_so_o_dono_grava_e_uma_versao_velha_nao_escreve(self) -> None:
        lida = self.ler()["versao"]
        self.gravada([c("azul", "M")])
        codigo, resposta = self.gravar([c("preto", "M")], versao=lida)
        self.assertEqual((codigo, resposta["valor"]["desfecho"]), (409, "mudou"))
        corpo = {"sku": POLO, "nome": "Polo", "eixos": [], "combinacoes": [], "versao": self.ler()["versao"]}
        self.assertEqual(self.chamar("save-product-variants", corpo)[0], 400)

    def test_uma_venda_a_meio_nao_recusa_ao_dono_o_que_ele_escreve(self) -> None:
        self.gravada([c("azul", "M", 3)])
        lida = self.ler()["versao"]
        self.mudar("POLO-azul-m", "stock_reservada = 1, atualizado_at = now()")
        self.gravada([c("azul", "M", 4)], versao=lida)

    def test_outra_loja_nao_le_nem_grava(self) -> None:
        self.gravada([c("azul", "M")])
        versao = self.ler()["versao"]
        dela, self.tenant = self.tenant, factories.tenant(self.cursor)
        self.assertEqual(self.chamar("product-variants", {"sku": POLO}, actor="dono")[0], 404)
        self.assertEqual(self.gravar([], eixos=[], versao=versao)[0], 404)
        self.tenant = dela
        self.assertEqual(self.linhas()["POLO-azul-m"][1], "publicado")

    def test_o_que_se_escreve_fica_na_auditoria_e_no_stock_por_combinacao(self) -> None:
        self.gravada([c("azul", "M", 2)])
        self.cursor.execute("SELECT action, entity_id FROM platform.audit_log WHERE tenant_id = %s ORDER BY id", (self.tenant,))
        self.assertEqual([tuple(x) for x in self.cursor.fetchall()][-3:],
                         [("price.update", "POLO-azul-m"), ("stock.adjust", "POLO-azul-m"), ("settings.update", POLO)])
        self.cursor.execute("SELECT envelope -> 'payload' FROM platform.events_outbox WHERE tenant_id = %s "
                            "AND tipo IN ('catalog.product_changed', 'stock.adjusted') ORDER BY criado_at", (self.tenant,))
        dados = [x if isinstance(x, dict) else json.loads(x) for [x] in self.cursor.fetchall()]
        self.assertIn({"sku": POLO, "estado": "publicado"}, dados)
        self.assertIn(("POLO-azul-m", 2), [(d["sku"], d.get("qty")) for d in dados])


class TestOProdutoQueMuda(ComVariantes):
    def painel(self, sku: str, **campos: object) -> tuple[int, dict]:
        codigo, oferta = self.chamar("get-offer", {"sku": sku}, actor="dono")
        self.assertEqual(codigo, 200, oferta)
        return self.chamar("update-offer", {"sku": sku, "versao": oferta["valor"]["versao"], **campos}, actor="dono")

    def test_o_preco_do_produto_leva_as_que_tinham_o_dele(self) -> None:
        self.gravada([c("azul", "M"), c("preto", "M", 5, 600_000)])
        codigo, resposta = self.painel(POLO, preco_tipo="fixo", preco_minor="550000")
        self.assertEqual(codigo, 200, resposta)
        self.assertEqual({s: x[3] for s, x in self.linhas().items()}, {"POLO": 550_000, "POLO-azul-m": 550_000, "POLO-preto-m": 600_000})
        self.cursor.execute("SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND tipo = 'catalog.price_changed' "
                            "AND envelope -> 'payload' ->> 'sku' = 'POLO-azul-m'", (self.tenant,))
        self.assertEqual(self.cursor.fetchone()[0], 2)
        # Um preco que nao se cobra nao passa para elas: deixavam de se vender.
        self.assertEqual(self.painel(POLO, preco_tipo="a_partir_de", preco_minor="400000")[0], 200)
        self.assertEqual(self.linhas()["POLO-azul-m"][2:4], ("fixo", 550_000))

    def test_o_stock_do_produto_nao_se_escreve_e_o_da_combinacao_sim(self) -> None:
        self.gravada([c("azul", "M")])
        self.assertEqual(self.painel(POLO, stock=4)[0], 400)
        self.assertEqual(self.painel("POLO-azul-m", stock=4)[0], 200)
        self.assertEqual(self.linhas()["POLO-azul-m"][4], 4)

    def test_a_lista_do_painel_traz_o_produto_e_diz_que_tem_variantes(self) -> None:
        self.gravada([c("azul", "M")])
        codigo, resposta = self.chamar("list-offers", {}, actor="dono")
        self.assertEqual(codigo, 200)
        self.assertEqual({o["sku"]: o.get("comVariantes", False) for o in resposta["valor"]["itens"]}, {SKU: False, POLO: True})

    def test_a_conversa_do_dono_nao_muda_o_nome_nem_a_categoria_de_uma_combinacao(self) -> None:
        self.gravada([c("azul", "M")])
        rascunho = {"preco_tipo": "fixo", "preco_minor": "500000", "stock_modo": "garantido", "categoria": "moda"}
        for sku, nome, categoria, aceite in ((POLO, "Polo", "moda", 200), (POLO, "Outro", "moda", 400), ("POLO-azul-m", "Outro", "moda", 400),
                                             ("POLO-azul-m", "Polo (azul, M)", "beleza", 400)):
            with self.subTest(sku=sku, nome=nome, categoria=categoria):
                codigo, resposta = self.chamar("upsert-product-draft", {**rascunho, "sku": sku, "nome": nome, "categoria": categoria}, actor="dono")
                self.assertEqual(codigo, aceite, resposta)

    def test_a_categoria_do_produto_passa_para_as_combinacoes(self) -> None:
        self.gravada([c("azul", "M")])
        codigo, resposta = self.chamar("upsert-product-draft", {
            "sku": POLO, "nome": "Polo", "preco_tipo": "fixo", "preco_minor": "500000", "stock_modo": "garantido",
            "categoria": "beleza"}, actor="dono")
        self.assertEqual(codigo, 200, resposta)
        self.cursor.execute("SELECT DISTINCT categoria FROM platform.offer_terms WHERE tenant_id = %s AND sku LIKE 'POLO%%'", (self.tenant,))
        self.assertEqual([x[0] for x in self.cursor.fetchall()], ["beleza"])

    def test_mudar_a_categoria_espera_pela_combinacao_sem_prender_o_registo(self) -> None:
        """Quem edita uma combinacao tranca a linha dela e depois o registo da loja; a categoria faz pela mesma ordem."""
        self.gravada([c("azul", "M")])
        with concurrent.futures.ThreadPoolExecutor(1) as fio, ligacao.ligar("admin") as outra:
            outra.autocommit = False
            dela = outra.cursor()
            dela.execute("UPDATE platform.offer_terms SET stock_quantidade = 4 WHERE tenant_id = %s AND sku = 'POLO-azul-m'", (self.tenant,))
            mudada = fio.submit(self.chamar, "upsert-product-draft", {
                "sku": POLO, "nome": "Polo", "preco_tipo": "fixo", "preco_minor": "500000", "categoria": "beleza"}, actor="dono")
            time.sleep(1)
            self.assertFalse(mudada.done(), "a categoria tinha de esperar pela combinacao")
            dela.execute("SELECT platform.audit_append(%s::uuid, 'owner', 'o-dono', 'stock.adjust', 'offer_terms', 'POLO-azul-m', NULL, "
                         "sha256(convert_to('ensaio', 'UTF8')))", (self.tenant,))
            outra.commit()
            self.assertEqual(mudada.result(30)[0], 200)
        self.assertEqual(self.linhas()["POLO-azul-m"][4], 4)

    def test_com_o_produto_fora_da_venda_as_combinacoes_tambem_estao_e_voltam_com_ele(self) -> None:
        self.gravada([c("azul", "M")])
        self.mudar(POLO, "estado = 'pausado'")
        self.assertEqual(self.propor("POLO-azul-m")[1], "NOT_FOUND")
        self.assertEqual(self.chamar("product-variants", {"sku": POLO})[0], 404)
        self.mudar(POLO, "estado = 'publicado'")
        self.assertEqual(self.propor("POLO-azul-m")[0], 200)


class TestAFlagDesligada(ComVariantes):
    FLAGS = {"COM_STOCK_DO_DONO": "1"}

    def test_le_se_e_nao_se_cria(self) -> None:
        self.assertEqual(self.ler()["eixos"], [])
        self.assertEqual(self.gravar([c("azul", "M")])[0], 501)


class TestAsTrancas(ComVariantes):
    def test_o_dono_grava_enquanto_se_vendem_as_combinacoes_e_ninguem_se_bloqueia(self) -> None:
        self.gravada([c("azul", "M", 500), c("preto", "M", 500)])
        self.aprovar("Polo", EIXOS)

        def vender(i: int) -> int:
            corpo = {"contact_id": self.contacto, "draft_id": f"d-{i}", "draft_version": 1, "entrega_modo": "levantamento",
                     "linhas": [{"sku": "POLO-preto-m", "qty": 1}, {"sku": "POLO-azul-m", "qty": 1}]}
            valor = self.chamar("propose-cart", corpo)[1]["valor"]
            return self.chamar("create-order", {**corpo, "cart_id": valor["cart_id"], "total_esperado_minor": valor["total_minor"]})[0]

        def gravar(i: int) -> int:
            return self.gravar([c("azul", "M", 500 + i), c("preto", "M", 500 + i)], aprovar=False)[0]

        with concurrent.futures.ThreadPoolExecutor(8) as fios:
            vendas = [fios.submit(vender, i) for i in range(24)]
            gravacoes = [fios.submit(gravar, i) for i in range(12)]
            self.assertEqual({f.result(60) for f in vendas}, {200})
            # Duas gravacoes com a mesma versao: a segunda le que mudou.
            self.assertLessEqual({f.result(60) for f in gravacoes}, {200, 409})
        self.assertEqual(self.linhas()["POLO-azul-m"][5], 24)


if __name__ == "__main__":
    unittest.main()
