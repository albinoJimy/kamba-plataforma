"""Os dados do cliente, com o `server.ts` do COM e a cifra verdadeira (KAM-394).

O que a conversa pergunta mede-se no AGR (`services/agr/tests/test_dados_do_cliente.py`). Aqui
esta o que ela pede ao COM: que campos faltam, o que se guarda e como, o que o dono ve, e que o
pedido de eliminacao apaga. Cada caso da «Ramificacao do fluxo» que toca na base tem um ensaio.
"""

from __future__ import annotations

import concurrent.futures
import json
import uuid

import ligacao
from tests import factories
from tests_entrada import node
from tests_entrada.encomendas import EncomendasDoCom

NOME, NIF, EMAIL = "Zuleica Ndembo", "5417032198", "zuleica@exemplo.ao"
OBSERVACOES = "cliente.pedir_observacoes"
OPCIONAIS = ("cliente.exigir_nif", "cliente.pedir_segundo_contacto", "cliente.pedir_email", OBSERVACOES)


class ComDados(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({
            "KAMBA_IDENTIFICACAO_DO_CLIENTE": "ligada", "KAMBA_DEFINICOES_DA_LOJA": "ligada",
            "KAMBA_COM_IDENTITY_DB_URL": node.url_da_base("identity"), **node.chaves_de_identidade(), **segredos,
        })

    def nova_loja(self) -> None:
        super().nova_loja()
        self.cursor.execute("SET session_replication_role = replica")
        self.cursor.execute("UPDATE platform.tenants SET estado = 'ativo' WHERE id = %s", (self.tenant,))
        self.cursor.execute("RESET session_replication_role")

    def ligar_na_loja(self, *chaves: str) -> None:
        for chave in chaves:
            self.cursor.execute(
                "INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id) "
                "VALUES (%s, %s, 1, 'true'::jsonb, 'owner', 'dono-1')", (self.tenant, chave))

    def falta(self) -> list[str]:
        codigo, resposta = self.chamar("customer-details", {"contact_id": self.contacto})
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        return resposta["valor"]["falta"]

    def guardar(self, campo: str, valor: str | None = None, resposta: str = "dado") -> bool:
        corpo = {"contact_id": self.contacto, "campo": campo, "resposta": resposta}
        codigo, lido = self.chamar("save-customer-detail", {**corpo, **({} if valor is None else {"valor": valor})})
        self.assertEqual(codigo, 200, f"{lido}{self.com.diagnostico()}")
        return lido["valor"]["guardado"]

    def apagar(self, **corpo) -> int:
        codigo, lido = self.chamar("delete-customer-details", {"contact_id": self.contacto, **corpo})
        self.assertEqual(codigo, 200, f"{lido}{self.com.diagnostico()}")
        return lido["valor"]["apagados"]

    def linhas(self) -> list[tuple]:
        self.cursor.execute(
            "SELECT campo, estado, valor_enc, order_id::text FROM platform.contact_details "
            " WHERE tenant_id = %s AND contact_id = %s ORDER BY campo, order_id NULLS LAST", (self.tenant, self.contacto))
        return [tuple(x) for x in self.cursor.fetchall()]

    def encomendar(self) -> str:
        antes = self.encomendas()
        self.oferta(stock_quantidade=9)
        self.criar(self.confirmacao())
        [nova] = self.encomendas() - antes
        return nova

    def encomendas(self) -> set[str]:
        self.cursor.execute("SELECT id::text FROM platform.orders_mirror WHERE tenant_id = %s", (self.tenant,))
        return {l[0] for l in self.cursor.fetchall()}

    def do_dono(self, encomenda: str) -> tuple[int, dict]:
        """O contacto como o dono o ve, com a encomenda levada pelo grafo a um estado em que ele age."""
        self.levar(encomenda, "aguarda_pagamento", "pendente_confirmacao")
        return self.chamar("order-contact", {"order_id": encomenda}, actor="dono")

    def levar(self, encomenda: str, *destinos: str) -> None:
        """A encomenda pelos estados do grafo. So sai de `criada`."""
        self.cursor.execute("SELECT estado, version FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        estado, versao = self.cursor.fetchone()
        for destino in destinos if estado == "criada" else ():
            versao += 1
            self.cursor.execute("BEGIN")
            self.cursor.execute(
                "UPDATE platform.orders_mirror SET estado = %s, version = %s, atualizado_at = now(), "
                "       expira_at = now() + interval '48 hours' WHERE tenant_id = %s AND id = %s",
                (destino, versao, self.tenant, encomenda))
            self.cursor.execute(
                "INSERT INTO platform.order_state_log "
                "       (tenant_id, order_id, de, para, causa, actor_kind, actor_id, version) "
                "VALUES (%s, %s, %s, %s, 'ensaio', 'sistema', 'ensaio', %s)",
                (self.tenant, encomenda, estado, destino, versao))
            self.cursor.execute("COMMIT")
            estado = destino


class TestGuardar(ComDados):
    def test_caminho_feliz_o_nome_fica_cifrado_e_nao_sai_no_registo(self) -> None:
        self.assertEqual(self.falta(), ["nome", "numero"])
        self.assertTrue(self.guardar("nome", f"  {NOME} "))
        self.assertTrue(self.guardar("numero", resposta="whatsapp"))
        self.assertEqual(self.falta(), [])
        numero, nome = sorted(self.linhas(), key=lambda l: l[0] != "numero")
        self.assertEqual(numero, ("numero", "whatsapp", None, None))
        self.assertEqual(nome[:2], ("nome", "dado"))
        self.assertNotIn(NOME.encode(), bytes(nome[2]))
        self.assertNotIn("Zuleica", self.com.texto())

    def test_so_se_pede_o_que_a_loja_ligou_pela_ordem(self) -> None:
        self.ligar_na_loja(*OPCIONAIS)
        self.assertEqual(self.falta(), ["nome", "numero", "nif", "segundo_contacto", "email", "observacoes"])
        for campo in ("segundo_contacto", "email", "observacoes"):
            self.assertTrue(self.guardar(campo, resposta="saltado"))
        self.assertEqual(self.falta(), ["nome", "numero", "nif"])

    def test_validacao_o_que_nao_serve_nao_se_escreve(self) -> None:
        for campo, valor in (("nome", "12345"), ("nome", " "), ("nif", "123"), ("nif", "54170321987"), ("numero", "12"),
                             ("email", "zuleica@"), ("observacoes", "x" * 501)):
            with self.subTest(campo=campo, valor=valor[:12]):
                self.assertFalse(self.guardar(campo, valor))
        for campo, resposta in (("nome", "saltado"), ("nif", "saltado"), ("numero", "saltado"), ("nome", "whatsapp"), ("morada", "dado")):
            with self.subTest(campo=campo, resposta=resposta):
                codigo, _ = self.chamar("save-customer-detail", {
                    "contact_id": self.contacto, "campo": campo, "resposta": resposta, "valor": "x"})
                self.assertEqual(codigo, 400)
        self.assertEqual(self.linhas(), [])

    def test_concorrente_dois_nomes_deixam_uma_linha_e_vale_o_ultimo(self) -> None:
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            self.assertEqual(set(ex.map(lambda n: self.guardar("nome", f"Ana {'abcdef'[n]}"), range(6))), {True})
        self.assertTrue(self.guardar("nome", NOME))
        self.assertEqual(len(self.linhas()), 1)
        self.assertEqual(self.do_dono(self.encomendar())[1]["valor"]["dados"]["nome"], NOME)

    def test_os_dados_de_um_cliente_nao_sao_de_outro_nem_de_outra_loja(self) -> None:
        self.guardar("nome", NOME)
        primeiro, loja = self.contacto, self.tenant
        self.contacto = factories.contacto(self.cursor, self.tenant)
        self.assertIn("nome", self.falta())
        self.nova_loja()
        self.contacto = primeiro  # o contacto e da outra loja
        self.assertIn("nome", self.falta())
        codigo, _ = self.chamar("save-customer-detail", {
            "contact_id": primeiro, "campo": "nome", "resposta": "dado", "valor": "Outro"})
        self.assertEqual(codigo, 404)
        self.assertEqual(self.apagar(so_observacoes=True), 0)
        self.tenant = loja
        self.assertEqual(len(self.linhas()), 1)


class TestEncomenda(ComDados):
    def test_parcial_o_nome_fica_quando_a_encomenda_falha(self) -> None:
        self.guardar("nome", NOME)
        corpo = self.confirmacao()
        self.oferta(stock_quantidade=0)
        self.recusa(corpo)
        self.assertEqual(self.contar("orders_mirror"), 0)
        self.assertEqual(self.falta(), ["numero"])

    def test_as_observacoes_ficam_da_encomenda_e_a_seguinte_pergunta_outra_vez(self) -> None:
        self.ligar_na_loja(OBSERVACOES)
        self.guardar("observacoes", "tocar a campainha azul")
        primeira = self.encomendar()
        self.assertEqual([(l[0], l[3]) for l in self.linhas()], [("observacoes", primeira)])
        self.assertIn("observacoes", self.falta())
        segunda = self.encomendar()
        self.assertEqual(self.do_dono(primeira)[1]["valor"]["dados"]["observacoes"], "tocar a campainha azul")
        self.assertIsNone(self.do_dono(segunda)[1]["valor"]["dados"])

    def test_as_observacoes_de_ha_mais_de_uma_hora_nao_se_prendem(self) -> None:
        self.ligar_na_loja(OBSERVACOES)
        self.guardar("observacoes", "de outra compra")
        self.cursor.execute(
            "UPDATE platform.contact_details SET mudado_at = now() - interval '61 minutes' WHERE tenant_id = %s", (self.tenant,))
        self.assertIn("observacoes", self.falta())
        self.encomendar()
        self.assertIsNone(self.linhas()[0][3])

    def test_o_dono_ve_a_ficha_com_os_numeros_mascarados_e_fica_na_auditoria(self) -> None:
        for campo, valor in (("nome", NOME), ("numero", "999 111 222"), ("nif", NIF), ("segundo_contacto", "+351912345678"), ("email", EMAIL)):
            self.assertTrue(self.guardar(campo, valor), campo)
        encomenda = self.encomendar()
        codigo, resposta = self.do_dono(encomenda)
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        self.assertEqual(resposta["valor"]["dados"], {
            "nome": NOME, "outroNumeroMascarado": "••• ••• 222", "segundoContactoMascarado": "••• ••• 678",
            "nif": NIF, "email": EMAIL, "observacoes": None})
        self.assertNotRegex(json.dumps(resposta), "99911|91234")
        self.cursor.execute(
            "SELECT count(*), bool_or(a::text ~ 'Zuleica|5417032198') FROM platform.audit_log a "
            " WHERE tenant_id = %s AND action = 'order.contact_view'", (self.tenant,))
        self.assertEqual(tuple(self.cursor.fetchone()), (1, False), "uma por decifra, sem valores")
        # Este contacto nao tem telefone nosso: so ha a decifra dos dados.
        self.assertIsNone(resposta["valor"]["telefoneMascarado"])
        # Quem nao e o dono nao os le, nem pelo mesmo caminho.
        self.assertNotEqual(self.chamar("order-contact", {"order_id": encomenda})[0], 200)
        self.assertNotEqual(self.chamar("order-contact", {"order_id": encomenda, "ver_numero": "numero"})[0], 200)

    def _vistos_por_inteiro(self) -> list[tuple]:
        self.cursor.execute(
            "SELECT actor_type, actor_id, entity_id, a::text ~ '99911' FROM platform.audit_log a "
            " WHERE tenant_id = %s AND action = 'order.contact_number_view'", (self.tenant,))
        return [tuple(linha) for linha in self.cursor.fetchall()]

    def test_o_numero_inteiro_so_a_pedido_do_dono_e_fica_quem_o_viu(self) -> None:
        self.assertTrue(self.guardar("nome", NOME))
        self.assertTrue(self.guardar("numero", "999 111 222"))
        encomenda = self.encomendar()
        self.do_dono(encomenda)
        self.assertEqual(self._vistos_por_inteiro(), [], "a mascara nao conta como numero visto")
        pedir = lambda campo: self.chamar("order-contact", {"order_id": encomenda, "ver_numero": campo}, actor="dono")
        codigo, resposta = pedir("numero")
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        self.assertEqual(resposta["valor"]["dados"]["numeroInteiro"], {"campo": "numero", "numero": "244999111222"})
        vistos = self._vistos_por_inteiro()
        self.assertEqual([(v[0], v[2], v[3]) for v in vistos], [("owner", encomenda, False)])
        self.assertTrue(vistos[0][1])
        # Um que o cliente nao deixou nao se inventa nem se regista, e um campo que nao e numero recusa-se.
        self.assertNotIn("numeroInteiro", pedir("segundo_contacto")[1]["valor"]["dados"])
        self.assertEqual(pedir("nif")[0], 400)
        self.assertEqual(len(self._vistos_por_inteiro()), 1)


class TestNaPreparacao(ComDados):
    """KAM-637: a Preparacao diz que ha uma observacao, sem a abrir nem a mostrar."""

    COM_A_MAIS = {"COM_PREPARACAO": "1"}

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({**cls.COM_A_MAIS, **segredos})

    def por_preparar(self, estado: str, meio: str, comecou: bool = False, **guardar) -> str:
        """Uma encomenda em numerario com a observacao que se disser. Uma `paga` exigia o evento do pagamento."""
        if guardar:
            self.guardar("observacoes", **guardar)
        encomenda = self.encomendar()
        self.levar(encomenda, "aguarda_pagamento", *([estado] if estado != "aguarda_pagamento" else []))
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET meio_pagamento = %s, entrega_modo = %s WHERE id = %s",
            (meio, "entrega" if meio == "numerario_entrega" else "levantamento", encomenda))
        if comecou:
            codigo, resposta = self.chamar(
                "transition", {"order_id": encomenda, "preparacao": "em_preparacao", "expected_version": 0}, actor="dono")
            self.assertEqual((codigo, resposta["valor"]["feito"]), (200, True), resposta)
        return encomenda

    def na_lista(self) -> tuple[dict[str, str | None], str]:
        codigo, resposta = self.chamar("preparations", {}, actor="dono")
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        return {e["orderId"]: e["observacao"] for e in resposta["valor"]["encomendas"]}, json.dumps(resposta)

    def vistas(self) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s AND action = 'order.contact_view'", (self.tenant,))
        return self.cursor.fetchone()[0]

    def test_diz_que_ha_observacao_e_quando_se_le_sem_a_mostrar(self) -> None:
        escrita = {"valor": "tocar a campainha azul"}
        esperado = {
            self.por_preparar("pendente_confirmacao", "numerario_loja", **escrita): "ver",
            # Quem saltou a pergunta tambem deixa linha, e nao escreveu nada.
            self.por_preparar("pendente_confirmacao", "numerario_loja", resposta="saltado"): None,
            self.por_preparar("pendente_confirmacao", "numerario_loja"): None,
            self.por_preparar("aguarda_pagamento", "numerario_entrega", **escrita): "ao_comecar",
            self.por_preparar("aguarda_pagamento", "numerario_entrega", comecou=True, **escrita): "ver",
            self.por_preparar("aguarda_pagamento", "numerario_loja", comecou=True, **escrita): "depois",
        }
        lidas, texto = self.na_lista()
        self.assertEqual(lidas, esperado)
        self.assertNotIn("campainha", texto)
        self.assertEqual(self.vistas(), 0, "dizer que ha nao e ve-la")
        # O que a lista promete e a regra do contacto.
        for encomenda, quando in esperado.items():
            codigo, resposta = self.chamar("order-contact", {"order_id": encomenda}, actor="dono")
            self.assertEqual(codigo == 200, quando in ("ver", None), resposta)
            if quando == "ver":
                self.assertEqual(resposta["valor"]["dados"]["observacoes"], escrita["valor"])


class TestNaPreparacaoSemIdentidade(TestNaPreparacao):
    """Sem a ligacao de identidade a lista sai, e diz que nao sabe das observacoes."""

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return EncomendasDoCom.lancar_com.__func__(
            cls, {"KAMBA_IDENTIFICACAO_DO_CLIENTE": "ligada", **cls.COM_A_MAIS, **segredos})

    def test_diz_que_ha_observacao_e_quando_se_le_sem_a_mostrar(self) -> None:
        encomenda = self.por_preparar("pendente_confirmacao", "numerario_loja")
        self.assertEqual(self.na_lista()[0], {encomenda: "por_ler"})
        self.assertIn("observacoes_da_preparacao_por_ler", self.com.texto())


class TestApagar(ComDados):
    def test_a_ficha_inteira_ja_nao_sai_por_aqui(self) -> None:
        """KAM-576. Saia sem ver a retencao legal nem a encomenda por entregar; apaga-a o lote, pelo pedido."""
        self.guardar("nome", NOME)
        for corpo in ({}, {"so_observacoes": False}):
            self.assertEqual(self.chamar("delete-customer-details", {"contact_id": self.contacto, **corpo})[0], 400)
        self.assertEqual([l[0] for l in self.linhas()], ["nome"])

    def test_largar_so_as_observacoes_deixa_o_resto(self) -> None:
        self.ligar_na_loja(OBSERVACOES)
        self.guardar("nome", NOME)
        self.guardar("observacoes", "tocar")
        self.assertEqual(self.apagar(so_observacoes=True), 1)
        self.assertEqual([l[0] for l in self.linhas()], ["nome"])


class TestTransitoria(ComDados):
    """Sem a ligacao de identidade nada se guarda, e diz-se antes de perguntar."""

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return EncomendasDoCom.lancar_com.__func__(cls, {"KAMBA_IDENTIFICACAO_DO_CLIENTE": "ligada", **segredos})

    def test_as_tres_rotas_falham_e_nada_se_escreve(self) -> None:
        dado = {"campo": "nome", "resposta": "dado", "valor": NOME}
        for rota, corpo in (("customer-details", {}), ("save-customer-detail", dado), ("delete-customer-details", {"so_observacoes": True})):
            codigo, lido = self.chamar(rota, {"contact_id": self.contacto, **corpo})
            self.assertEqual((codigo, lido.get("erro")), (503, "UPSTREAM_DOWN"), rota)
        self.assertEqual(self.linhas(), [])


class TestDesligada(ComDados):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return EncomendasDoCom.lancar_com.__func__(cls, segredos)

    def test_com_a_flag_por_ligar_as_rotas_dao_501_e_a_encomenda_nasce(self) -> None:
        for rota in ("customer-details", "save-customer-detail", "delete-customer-details"):
            self.assertEqual(self.chamar(rota, {"contact_id": self.contacto})[0], 501, rota)
        self.encomendar()


class TestPedidoDeEliminacao(ComDados):
    """A porta do AGR contra a base e o COM: o pedido fica registado, e quem apaga e o lote (KAM-576)."""

    def test_o_pedido_do_cliente_regista_se_uma_vez_e_nada_se_apaga_ainda(self) -> None:
        from kamba_agr.dados_do_cliente import DadosDoCliente, DadosPorTratar

        self.guardar("nome", NOME)
        porta = DadosDoCliente(None, abrir_ligacao=lambda: ligacao.ligar("app"))
        quem = {"tenant_id": self.tenant, "contact_id": self.contacto, "turn_id": uuid.uuid4().hex}
        for _ in range(2):
            porta.apagar(**quem)
        self.assertEqual(len(self.linhas()), 1)
        self.cursor.execute(
            "SELECT tipo, estado FROM platform.dsar_requests WHERE tenant_id = %s AND contact_id = %s", (self.tenant, self.contacto))
        self.assertEqual([tuple(x) for x in self.cursor.fetchall()], [("eliminacao", "recebido")])
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND tipo = 'privacy.erasure_requested'", (self.tenant,))
        self.assertEqual(self.cursor.fetchone()[0], 1)
        # A base em baixo: nada se diz por feito.

        def cair():
            raise OSError("base em baixo")

        with self.assertRaises(DadosPorTratar):
            DadosDoCliente(None, abrir_ligacao=cair).apagar(**quem)
