"""Os produtos que custam mais do que uma encomenda pode ter, ditos ao dono (KAM-683), pelo COM contra a base real."""

from __future__ import annotations

import json
import unittest

from tests import factories
from tests_entrada.encomendas import SKU, EncomendasDoCom

MEIOS = "transferencia,multicaixa_express,numerario_loja"
LIMIAR = 2_000
CONFIANCA = 5_000
PLANO = 50_000


class TestProdutosAcimaDoLimite(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com(
            {"COM_MEIOS_DE_PAGAMENTO": MEIOS, "COM_SEGUNDA_PESSOA": "1", "KAMBA_DEFINICOES_DA_LOJA": "ligada", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.limites()
        self.conta("manual")
        self.oferta(preco_minor=1_000)
        self.dono = self.pessoa("dono")

    def limites(self, plano: int = PLANO, confianca: int = CONFIANCA, por_entregar: int | None = None, limiar: int = LIMIAR) -> None:
        self.cursor.execute("DELETE FROM platform.entitlements WHERE tenant_id = %s", (self.tenant,))
        factories.entitlement(self.cursor, self.tenant, modulo="pagamentos",
                              limites={"manual_max_minor": plano, "manual_dupla_acima_minor": limiar})
        self.cursor.execute("UPDATE platform.trust_level SET tecto_pedido_minor = %s, por_entregar_max_minor = %s WHERE tenant_id = %s",
                            (confianca, por_entregar, self.tenant))

    def conta(self, provider: str) -> None:
        self.cursor.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado, manual_instrucoes) VALUES ('pme', %s, %s, gen_random_uuid()::text, "
            " 'conta_pme_fora_plataforma', 'ativo', 'Transfira para a conta 999 000 400.')", (self.tenant, provider))

    def pessoa(self, papel: str) -> str:
        contacto = factories.contacto(self.cursor, self.tenant)
        if papel == "dono":
            self.cursor.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (contacto,))
        self.cursor.execute(
            "INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel, pode_segunda_aprovacao, ativo) "
            "VALUES (%s, %s, %s, %s, true)", (self.tenant, contacto, papel, papel != "dono"))
        return contacto

    def produto(self, sku: str, preco: int | None, estado: str = "publicado", eixos: list | None = None, de: str | None = None) -> None:
        self.cursor.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, estado, eixos, variante_de, variante_valores) "
            "VALUES (%s, %s, %s, %s, %s, 'garantido', %s, %s::jsonb, %s, %s)",
            (self.tenant, sku, f"Artigo {sku}", "sob_consulta" if preco is None else "fixo", preco, estado,
             None if eixos is None else json.dumps(eixos), de, None if de is None else [sku.rsplit("-", 1)[1]]))

    def ler(self) -> tuple[dict | None, dict[str, str]]:
        """`(o limite, os produtos marcados)`."""
        codigo, lida = self.chamar("list-offers", {}, actor="dono")
        self.assertEqual(codigo, 200, lida)
        return lida["valor"].get("limite"), {o["sku"]: o["acimaDoLimite"] for o in lida["valor"]["itens"] if "acimaDoLimite" in o}

    def maximo(self) -> tuple[str, str] | None:
        limite, _ = self.ler()
        return None if limite is None else (limite["maximoMinor"], limite["porque"])

    def test_sem_nenhum_acima_a_lista_fica_como_era(self) -> None:
        self.oferta(preco_minor=LIMIAR)
        self.assertEqual(self.ler(), (None, {}))

    def test_cada_razao_diz_o_valor_que_a_loja_recebe_mesmo(self) -> None:
        self.produto("caro", 1_000_000)
        self.assertEqual(self.maximo(), (str(LIMIAR), "segunda_pessoa"))
        # Com a segunda pessoa, decide o nivel; e com um plano mais baixo, o plano.
        self.pessoa("funcionario")
        self.assertEqual(self.maximo(), (str(CONFIANCA), "confianca"))
        # Uma loja nova tem os dois iguais: subir so um nao muda nada.
        self.limites(plano=CONFIANCA)
        self.assertEqual(self.maximo(), (str(CONFIANCA), "confianca_e_plano"))
        self.limites(plano=CONFIANCA - 1)
        self.assertEqual(self.maximo(), (str(CONFIANCA - 1), "plano"))

    def test_conta_o_melhor_meio_que_a_loja_tem(self) -> None:
        self.produto("caro", 1_000_000)
        # O Multicaixa Express confirma-se sozinho: a falta da segunda pessoa nao o trava.
        self.conta("proxypay_rps")
        self.assertEqual(self.maximo(), (str(CONFIANCA), "confianca"))
        # KAM-676: com o limite do por entregar ligado, quem paga ao receber leva o do plano, se houver quem o confirme.
        self.limites(por_entregar=CONFIANCA)
        codigo, lida = self.chamar("update-store-setting", {"chave": "pagamento.numerario_loja", "valor": True, "versao": 0}, actor="dono")
        self.assertEqual(codigo, 200, lida)
        self.assertEqual(self.maximo(), (str(CONFIANCA), "segunda_pessoa"))
        self.pessoa("funcionario")
        self.assertEqual(self.maximo(), (str(PLANO), "plano"))

    def test_sem_um_valor_que_sirva_nao_se_diz_nada(self) -> None:
        self.produto("caro", 1_000_000)
        self.limites(limiar=0)
        self.assertIsNone(self.maximo())

    def test_um_limite_que_nao_se_le_nao_fecha_a_lista(self) -> None:
        self.cursor.execute("UPDATE platform.entitlements SET limites = '{\"manual_max_minor\": \"muito\"}'::jsonb WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.ler(), (None, {}))

    def test_conta_cada_produto_uma_vez_e_so_os_que_se_podem_por_a_venda(self) -> None:
        cor = [{"nome": "Cor", "valores": ["azul", "verde"]}]
        self.produto("rascunho", 9_000, "rascunho")
        self.produto("no-limite", LIMIAR)
        self.produto("retirado", 9_000, "pausado")
        self.produto("arquivado", 9_000, "arquivado")
        self.produto("consulta", None)
        # O preco do produto com combinacoes nao se compra: contam as dele.
        for sku, azul, verde, estado in (("todo", 9_000, 8_000, "publicado"), ("parte", 9_000, 1_000, "publicado"),
                                         ("nenhuma", 1_000, 1_000, "publicado"), ("guardado", 9_000, 9_000, "pausado")):
            self.produto(sku, 9_000, estado, eixos=cor)
            self.produto(f"{sku}-azul", azul, de=sku)
            self.produto(f"{sku}-verde", verde, de=sku)
        limite, marcados = self.ler()
        self.assertEqual(marcados, {"rascunho": "todo", "todo": "todo", "parte": "parte"})
        self.assertEqual((limite["produtos"], limite["emParte"]), (2, 1))

    def test_a_loja_do_lado_nao_conta(self) -> None:
        self.produto("caro", 9_000)
        self.nova_loja()
        self.assertEqual(self.ler(), (None, {}))
        self.assertEqual(self.chamar("list-offers", {}, actor="dono")[1]["valor"]["itens"][0]["sku"], SKU)


if __name__ == "__main__":
    unittest.main()
