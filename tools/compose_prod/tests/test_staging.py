"""*Staging* da aos servicos o que eles exigem, e a borda chega ao que servem (KAM-273).

Nada aqui se copia de um lado para o outro: o que o arranque exige le-se do codigo
do `gwy` e do `agr` (`arranque_staging.py`), as rotas leem-se do codigo do `gwy` e do
`onboarding-web` (`borda_staging.py`), e o que se compara e o
`docker-compose.staging.yml` e o `staging/Caddyfile`. Cada comparacao tem o seu canario.

O que precisa de uma pilha a correr esta no `db/ensaio_pilha_staging.py`.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from compose_prod.tests import arranque_staging as arranque
from compose_prod.tests import borda_staging as borda
from supply_chain import arvore_yaml

RAIZ = Path(__file__).resolve().parents[3]
COMPOSE = (RAIZ / "infra/compose/docker-compose.staging.yml").read_text(encoding="utf-8")
BORDA = (RAIZ / "infra/compose/staging/Caddyfile").read_text(encoding="utf-8")

sys.path.insert(0, str(RAIZ / "db"))
try:
    import ligacao
    import papel_do_chatwoot
    import preparar_staging
finally:
    sys.path.remove(str(RAIZ / "db"))


FILTRO = "\t\t\trequest>uri regexp \\?.*$ ?\n"


def _servicos() -> tuple[arvore_yaml.Documento, dict]:
    documento = arvore_yaml.ler(COMPOSE)
    return documento, documento.mapa(documento.mapa(documento.raiz)["services"])


class TestArranque(unittest.TestCase):
    def test_o_que_se_le_do_codigo_nao_e_vazio(self):
        """Um verde sobre nada nao prova nada: os nomes que o bloco mediu estao la."""
        s = arranque.segredo
        self.assertEqual(
            arranque.exigido_pelo_gwy(),
            {"KAMBA_QUEUE_URL", "KAMBA_AMBIENTE", s("meta_app_secret"), s("meta_verify_token")},
        )
        agr = arranque.exigido_pelo_agr()
        self.assertEqual(len(agr), 16, sorted(agr))
        self.assertLessEqual({s("agr_internal_token"), s("db_agr_password"), "KAMBA_DB_HOST", "KAMBA_ENV"}, agr)

    def test_a_flag_das_definicoes_da_loja_e_a_mesma_nos_tres_servicos(self):
        """KAM-425: ligada no COM e no painel e desligada na entrada, o dono grava e nada muda."""
        documento, servicos = _servicos()
        com_a_flag = {}
        for nome, no in servicos.items():
            corpo = documento.mapa(no)
            ambiente = documento.mapa(corpo["environment"]) if "environment" in corpo else {}
            if "KAMBA_DEFINICOES_DA_LOJA" in ambiente:
                com_a_flag[nome] = ambiente["KAMBA_DEFINICOES_DA_LOJA"].texto()
        self.assertEqual(com_a_flag, dict.fromkeys(("com", "onboarding-web", "worker-canal-entrada"), "ligada"))

    def test_a_flag_do_stock_do_dono_e_a_mesma_nos_dois_servicos_e_com_a_reserva(self):
        """KAM-390: so no painel, o dono grava e o COM recusa; sem a reserva, o COM nao arranca."""
        ambientes = {nome: arranque.ambiente_de(COMPOSE, nome) for nome in ("com", "onboarding-web")}
        self.assertEqual({n: a.get("COM_STOCK_DO_DONO") for n, a in ambientes.items()}, dict.fromkeys(ambientes, "1"))
        self.assertEqual(ambientes["com"].get("COM_RESERVA_NA_CRIACAO"), "1")

    def test_a_flag_das_zonas_de_entrega_e_a_mesma_nos_dois_servicos(self):
        """KAM-396: so no painel, o dono grava uma zona e o COM responde que a rota nao existe."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_ZONAS_DE_ENTREGA") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})

    def test_as_flags_da_entrega_ao_domicilio_ligam_se_juntas(self):
        """KAM-395: o AGR sem o COM perguntava uma morada que ninguem guarda, e a entrada sem ela perdia o pin."""
        ambientes = {n: arranque.ambiente_de(COMPOSE, n) for n in ("agr", "com", "worker-canal-entrada", "onboarding-web")}
        self.assertEqual(ambientes["agr"].get("KAMBA_ENTREGA_AO_DOMICILIO"), "ligada")
        for servico in ("com", "worker-canal-entrada", "onboarding-web"):
            self.assertEqual(ambientes[servico].get("COM_MORADA_DE_ENTREGA"), "1", servico)
        self.assertEqual(ambientes["com"].get("COM_DELIVERY_ENABLED"), "1")
        self.assertEqual(ambientes["com"].get("COM_ZONAS_DE_ENTREGA"), "1")

    def test_a_flag_dos_pontos_de_levantamento_e_a_mesma_nos_dois_servicos(self):
        """KAM-397: o agr so a liga depois, com um ponto na loja: sem ponto nenhum, nao se compra."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_PONTOS_DE_LEVANTAMENTO") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})

    def test_a_flag_dos_pontos_de_stock_e_a_mesma_nos_dois_servicos(self):
        """KAM-391: o `com` nao arranca com ela e sem a do stock do dono."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_PONTOS_DE_STOCK") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})

    def test_as_flags_das_variantes_ligam_se_juntas(self):
        """KAM-389: sem a do agr, um produto com variantes nao se compra na conversa."""
        ambientes = {n: arranque.ambiente_de(COMPOSE, n) for n in ("com", "onboarding-web", "agr")}
        self.assertEqual([ambientes[n].get("COM_VARIANTES") for n in ("com", "onboarding-web")], ["1", "1"])
        self.assertEqual(ambientes["com"].get("COM_STOCK_DO_DONO"), "1")
        self.assertEqual((ambientes["agr"].get("KAMBA_VARIANTES"), ambientes["agr"].get("KAMBA_FICHA_DO_PRODUTO")), ("ligada", "ligada"))

    def test_a_flag_da_preparacao_e_a_mesma_nos_tres_servicos(self):
        """KAM-406: sem ela no `com-pagamentos`, uma encomenda paga nao comeca a preparar-se sozinha."""
        servicos = ("com", "com-pagamentos", "onboarding-web")
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_PREPARACAO") for n in servicos}
        self.assertEqual(flags, dict.fromkeys(servicos, "1"))

    def test_a_flag_do_cancelamento_e_a_mesma_nos_dois_servicos_e_com_os_avisos_ao_dono(self):
        """KAM-399: so no `com`, a loja nao tem onde responder; sem os avisos, nao sabe que tem de parar."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_CANCELAMENTO") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})
        self.assertEqual(arranque.ambiente_de(COMPOSE, "agr").get("KAMBA_AVISOS_AO_DONO"), "ligada")

    def test_a_flag_da_aprovacao_e_a_mesma_nos_dois_servicos_e_com_os_avisos_ao_dono(self):
        """KAM-432: so no `com`, quem so tem o painel nao responde; sem os avisos, o WhatsApp nao pergunta."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_APROVACAO_DO_DONO") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})
        self.assertEqual(arranque.ambiente_de(COMPOSE, "agr").get("KAMBA_AVISOS_AO_DONO"), "ligada")

    def test_a_flag_da_saida_e_a_mesma_nos_tres_servicos_e_com_a_preparacao(self):
        """KAM-408: sem ela no `com-pagamentos`, o dinheiro confirmado a porta nao fecha a encomenda."""
        servicos = ("com", "com-pagamentos", "onboarding-web")
        for flag in ("COM_SAIDA_E_ENTREGA", "COM_PREPARACAO"):
            flags = {n: arranque.ambiente_de(COMPOSE, n).get(flag) for n in servicos}
            self.assertEqual(flags, dict.fromkeys(servicos, "1"), flag)

    def test_as_flags_do_painel_do_dia_sao_as_mesmas_nos_dois_lados(self):
        """KAM-410: so no painel, a pagina do dia e a do pagamento respondem com uma recusa do outro servico."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_PAINEL_DO_DIA") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("KAMBA_CONFIRMAR_NO_PAINEL") for n in ("agr", "onboarding-web")}
        self.assertEqual(flags, {"agr": "ligada", "onboarding-web": "ligada"})

    def test_a_flag_do_assistente_e_a_mesma_nos_dois_lados(self):
        """KAM-526: so no painel, os botoes aparecem e o `agr` recusa-os."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("KAMBA_ASSISTENTE_NO_PAINEL") for n in ("agr", "onboarding-web")}
        self.assertEqual(flags, {"agr": "ligada", "onboarding-web": "ligada"})

    def test_a_flag_da_fotografia_e_a_mesma_nos_dois_lados(self):
        """KAM-614: so no painel, a pagina pede uma imagem que o `agr` nao confere."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("KAMBA_FOTO_DO_PRODUTO") for n in ("agr", "onboarding-web")}
        self.assertEqual(flags, {"agr": "ligada", "onboarding-web": "ligada"})

    def test_a_flag_da_gestao_e_a_mesma_nos_dois_servicos(self):
        """KAM-411: so no painel, as paginas respondem com uma recusa do `com`."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_PAINEL_DE_GESTAO") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})

    def test_a_flag_do_comprovativo_e_a_mesma_nos_quatro_servicos(self):
        """KAM-402: so no `agr`, pede-se um ficheiro que a entrada recusa ou que o dono nao consegue abrir."""
        servicos = ("agr", "worker-canal-entrada", "onboarding-web", "onboarding-lote")
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("KAMBA_COMPROVATIVO_DE_TRANSFERENCIA") for n in servicos}
        self.assertEqual(flags, dict.fromkeys(servicos, "ligada"))
        self.assertEqual(
            arranque.ambiente_de(COMPOSE, "worker-canal-entrada").get("KAMBA_IMAGEM_DO_CLIENTE"), "ligada")
        # O aviso ao dono manda-o a pagina do pagamento, que so existe com esta.
        self.assertEqual(arranque.ambiente_de(COMPOSE, "onboarding-web").get("KAMBA_CONFIRMAR_NO_PAINEL"), "ligada")

    def test_a_flag_dos_indicadores_e_a_mesma_nos_tres_servicos(self):
        """KAM-412: sem ela no `agr` ninguem conta o que se procurou, e a pagina dizia que nada se procurou."""
        servicos = ("agr", "com", "onboarding-web")
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("KAMBA_INDICADORES") for n in servicos}
        self.assertEqual(flags, dict.fromkeys(servicos, "ligada"))

    def test_a_flag_das_devolucoes_e_a_mesma_nos_dois_servicos_e_com_o_consumidor(self):
        """KAM-404: so no painel, a pagina recusa tudo; sem o consumidor, o dono decide e o caso nunca fecha."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_REEMBOLSOS_DO_DONO") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})
        self.assertIn("com-reembolsos", _servicos()[1])

    def test_o_vendedor_so_pergunta_pelo_meio_com_a_lista_do_com(self):
        """KAM-400: com o Vendedor ligado e a lista vazia, nenhuma loja tem meio e ninguem encomenda."""
        lista = arranque.ambiente_de(COMPOSE, "com").get("COM_MEIOS_DE_PAGAMENTO")
        self.assertEqual(lista, "transferencia,multicaixa_express,numerario_loja,numerario_entrega")
        self.assertEqual(arranque.ambiente_de(COMPOSE, "agr").get("KAMBA_MEIOS_DE_PAGAMENTO"), "ligada")

    def test_a_flag_do_numerario_e_a_mesma_no_agr_e_no_pay(self):
        """KAM-401: so no `pay`, o pedido fecha sem o cliente saber do prazo; so no `agr`, o prazo mente."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("KAMBA_NUMERARIO") for n in ("agr", "pay")}
        self.assertEqual(flags, {"agr": "ligada", "pay": "ligada"})

    def test_a_flag_do_sms_ao_dono_e_as_chaves_estao_no_painel_e_no_lote(self):
        """KAM-483: so no painel, o dono da o numero e nada sai; so no lote, ninguem o pode dar."""
        for nome in ("onboarding-web", "onboarding-lote"):
            ambiente = arranque.ambiente_de(COMPOSE, nome)
            self.assertEqual(ambiente.get("KAMBA_AVISOS_POR_SMS"), "ligada", nome)
            self.assertIn("KAMBA_SECRET_KEK_CONTACTO_DONO", ambiente, nome)
            self.assertIn("KAMBA_SECRET_PEPPER_SMS_DESTINO", ambiente, nome)
            # O fornecedor verdadeiro: sem a lista dos autorizados, um numero inventado podia receber um SMS a serio.
            self.assertIn("KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL", ambiente, nome)
            self.assertIn("KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS", ambiente, nome)

    def test_a_flag_da_ficha_do_produto_e_a_mesma_em_quem_a_le(self):
        """KAM-388: o AGR sem o COM le uma rota que nao existe, e nunca mostra «Ver detalhes»."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_FICHA_DO_PRODUTO") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})
        self.assertEqual(arranque.ambiente_de(COMPOSE, "agr").get("KAMBA_FICHA_DO_PRODUTO"), "ligada")

    def test_a_do_menu_de_entrada_liga_se_com_a_dos_incompletos(self):
        """KAM-383: sem a situacao da cobranca, a retoma nunca oferece o pedido por pagar."""
        agr = arranque.ambiente_de(COMPOSE, "agr")
        self.assertEqual((agr.get("KAMBA_MENU_DE_ENTRADA"), agr.get("KAMBA_PAGAMENTOS_INCOMPLETOS")), ("ligada", "ligada"))

    def test_a_flag_dos_filtros_e_a_mesma_no_agr_e_no_idx(self):
        """KAM-386: so no AGR, o indice nunca tem as caracteristicas; so no `idx`, ninguem filtra por elas."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("KAMBA_FILTROS_DA_PESQUISA") for n in ("agr", "idx")}
        self.assertEqual(flags, {"agr": "ligada", "idx": "ligada"})

    def test_a_da_ajuda_liga_se_com_a_dos_filtros(self):
        """KAM-387: sem as categorias no indice, a ajuda nunca tem nada para oferecer."""
        agr = arranque.ambiente_de(COMPOSE, "agr")
        self.assertEqual((agr.get("KAMBA_AJUDA_NA_PESQUISA"), agr.get("KAMBA_FILTROS_DA_PESQUISA")), ("ligada", "ligada"))

    def test_a_da_descricao_liga_se_com_a_dos_filtros(self):
        """KAM-415: sem os filtros, um parecido ia ao carrinho."""
        agr = arranque.ambiente_de(COMPOSE, "agr")
        self.assertEqual((agr.get("KAMBA_PESQUISA_POR_DESCRICAO"), agr.get("KAMBA_FILTROS_DA_PESQUISA")), ("ligada", "ligada"))

    def test_a_das_sugestoes_e_a_mesma_no_agr_e_no_painel_e_vem_com_a_dos_filtros(self):
        """KAM-413: so no AGR, a loja nao tem onde as desligar; sem os filtros, nao ha categorias."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("KAMBA_SUGESTOES") for n in ("agr", "onboarding-web")}
        self.assertEqual(flags, {"agr": "ligada", "onboarding-web": "ligada"})
        self.assertEqual(arranque.ambiente_de(COMPOSE, "agr").get("KAMBA_FILTROS_DA_PESQUISA"), "ligada")

    def test_a_do_codigo_de_barras_e_a_mesma_no_com_e_no_painel_e_a_do_agr_vem_com_a_ajuda(self):
        """KAM-385: so no painel, o COM ignora o codigo; no AGR, sem a ajuda ninguem o le."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("COM_CODIGO_DE_BARRAS") for n in ("com", "onboarding-web")}
        self.assertEqual(flags, {"com": "1", "onboarding-web": "1"})
        agr = arranque.ambiente_de(COMPOSE, "agr")
        self.assertEqual((agr.get("KAMBA_CODIGO_DO_ARTIGO"), agr.get("KAMBA_AJUDA_NA_PESQUISA")), ("ligada", "ligada"))

    def test_a_flag_dos_avisos_ao_dono_e_a_mesma_no_agr_e_no_painel(self):
        """KAM-434: so no AGR, o dono nao ve o que ficou por dar; so no painel, a pagina nada tem a dizer."""
        flags = {n: arranque.ambiente_de(COMPOSE, n).get("KAMBA_AVISOS_AO_DONO") for n in ("agr", "onboarding-web")}
        self.assertEqual(flags, dict.fromkeys(("agr", "onboarding-web"), "ligada"))

    def test_a_dos_incompletos_liga_se_nos_dois_com_a_do_numerario(self):
        """KAM-403: so no `agr`, o silencio da loja nunca chega ao cliente; so no `pay`, chega um aviso mudo."""
        for servico in ("agr", "pay"):
            ambiente = arranque.ambiente_de(COMPOSE, servico)
            self.assertEqual(
                (ambiente.get("KAMBA_PAGAMENTOS_INCOMPLETOS"), ambiente.get("KAMBA_NUMERARIO")), ("ligada", "ligada")
            )

    def test_a_flag_da_revisao_e_a_mesma_nos_tres_servicos(self):
        """KAM-398: so no AGR, o resumo cala o prazo; so no painel, o dono grava um prazo que nao vale."""
        servicos = [arranque.ambiente_de(COMPOSE, n) for n in ("agr", "com", "onboarding-web")]
        self.assertEqual([a.get("KAMBA_REVISAO_DA_ENCOMENDA") for a in servicos], ["ligada"] * 3)

    def test_a_segunda_pessoa_liga_se_nos_quatro_servicos(self):
        """KAM-433: so no `com`, vende-se o que ninguem consegue confirmar; so no `agr`, a loja sem ela prende o pago."""
        self.assertEqual(arranque.ambiente_de(COMPOSE, "agr").get("KAMBA_SEGUNDA_PESSOA"), "ligada")
        self.assertEqual(arranque.ambiente_de(COMPOSE, "com").get("COM_SEGUNDA_PESSOA"), "1")
        # Sem ela no painel, a loja nao tem onde registar quem confirma.
        self.assertEqual(arranque.ambiente_de(COMPOSE, "onboarding-web").get("COM_SEGUNDA_PESSOA"), "1")
        self.assertEqual(arranque.ambiente_de(COMPOSE, "onboarding-lote").get("COM_SEGUNDA_PESSOA"), "1")

    def test_as_flags_do_carrinho_guardado_sao_as_mesmas_em_quem_as_le(self):
        """KAM-393: o AGR sem o COM le uma rota que nao existe, e o COM sem o *job* marca e nao envia."""
        servicos = {n: arranque.ambiente_de(COMPOSE, n) for n in ("agr", "com", "onboarding-web")}
        self.assertEqual({a.get("KAMBA_CARRINHO_GUARDADO") for a in servicos.values()}, {"ligada"})
        for nome in ("com", "onboarding-web"):
            self.assertEqual(servicos[nome].get("KAMBA_LEMBRETE_DO_CARRINHO"), "ligada", nome)
        job = (RAIZ / "infra/k3s/staging/jobs.yaml").read_text(encoding="utf-8")
        for flag in ("KAMBA_CARRINHO_GUARDADO", "KAMBA_LEMBRETE_DO_CARRINHO"):
            self.assertIn(f"{flag}: ligada", job)

    def test_a_flag_da_identificacao_do_cliente_e_a_mesma_em_quem_a_le(self):
        """KAM-394: o AGR sem o COM, ou o COM sem o cofre, deixava todas as encomendas por criar."""
        servicos = {n: arranque.ambiente_de(COMPOSE, n) for n in ("agr", "com", "onboarding-web")}
        self.assertEqual({a.get("KAMBA_IDENTIFICACAO_DO_CLIENTE") for a in servicos.values()}, {"ligada"})
        for variavel in ("KAMBA_COM_IDENTITY_DB_URL", "KAMBA_SECRET_KEK_CONTACT_DEK"):
            self.assertIn(variavel, servicos["com"])

    def test_o_compose_da_o_que_o_arranque_exige(self):
        for servico, ler in arranque.EXIGIDO.items():
            with self.subTest(servico):
                self.assertEqual(arranque.por_dar(COMPOSE, servico, ler()), [])

    def test_o_ambiente_e_o_de_staging(self):
        self.assertEqual(arranque.ambiente_de(COMPOSE, "gwy")["KAMBA_AMBIENTE"], "staging")
        self.assertEqual(arranque.ambiente_de(COMPOSE, "agr")["KAMBA_ENV"], "staging")

    def test_canario_tirar_uma_variavel_ou_dar_lhe_omissao(self):
        corpo = re.split(r"(?m)^  (?=[a-z][a-z0-9-]*:$)", COMPOSE)
        for servico, ler in arranque.EXIGIDO.items():
            bloco = next(b for b in corpo if b.startswith(f"{servico}:\n"))
            exigido = ler()
            for nome in sorted(exigido):
                linha = re.search(rf"(?m)^      {nome}: .*\n", bloco)
                self.assertIsNotNone(linha, nome)
                with self.subTest(servico=servico, nome=nome, mutacao="sem a linha"):
                    sem = COMPOSE.replace(bloco, bloco.replace(linha[0], ""))
                    self.assertEqual(arranque.por_dar(sem, servico, exigido), [nome])
                if ":?" not in linha[0]:
                    continue
                with self.subTest(servico=servico, nome=nome, mutacao="com omissao"):
                    frouxa = bloco.replace(linha[0], linha[0].replace(":?", ":-"))
                    self.assertEqual(arranque.por_dar(COMPOSE.replace(bloco, frouxa), servico, exigido), [nome])

    def test_canario_dois_segredos_trocados(self):
        trocado = COMPOSE.replace("${KAMBA_SECRET_META_VERIFY_TOKEN:?", "${KAMBA_SECRET_META_APP_SECRET:?")
        self.assertNotEqual(trocado, COMPOSE)
        self.assertEqual(
            arranque.por_dar(trocado, "gwy", arranque.exigido_pelo_gwy()), [arranque.segredo("meta_verify_token")]
        )

    def test_uma_exigencia_por_uma_via_desconhecida_levanta(self):
        """O leitor nao passa ao lado: uma leitura nova do ambiente avermelha."""
        gwy = (arranque.GWY / "server.ts").read_text(encoding="utf-8")
        for mais in (
            'exigir("KAMBA_NOVA");', 'const x = process.env["KAMBA_NOVA"];', "const x = process.env.KAMBA_NOVA;",
            "await secrets.get(REF_NOVA);",
        ):
            with self.subTest(mais), self.assertRaises(arranque.ExigenciaPorLer):
                arranque.exigido_pelo_gwy(gwy + "\n" + mais + "\n")
        agr = (arranque.AGR / "__main__.py").read_text(encoding="utf-8")
        for mais in ('os.environ["KAMBA_NOVA"]', 'os.environ.get("KAMBA_NOVA")', 'os.getenv("KAMBA_NOVA")'):
            with self.subTest(mais), self.assertRaises(arranque.ExigenciaPorLer):
                arranque.exigido_pelo_agr(agr + "\n" + mais + "\n")
        literal = agr.replace("obrigatorios=[SEGREDO_DA_API,", 'obrigatorios=["novo", SEGREDO_DA_API,')
        self.assertNotEqual(literal, agr)
        with self.assertRaises(arranque.ExigenciaPorLer):
            arranque.exigido_pelo_agr(literal)

    def test_nenhum_servico_node_sai_de_production(self):
        documento, servicos = _servicos()
        com_ambiente = [n for n, no in servicos.items() if "environment" in documento.mapa(no)]
        ambientes = {n: arranque.ambiente_de(COMPOSE, n) for n in com_ambiente}
        node = {n: a for n, a in ambientes.items() if "NODE_ENV" in a}
        self.assertGreaterEqual(len(node), 11)
        self.assertEqual({n for n, a in node.items() if a["NODE_ENV"] != "production"}, set())


def _desacordos(texto: str, fora=borda.FORA_DA_BORDA, rotas: dict | None = None) -> list[str]:
    rotas = {s: borda.rotas_de(p) for s, p in borda.PASTAS.items()} if rotas is None else rotas
    return borda.desacordos(texto, fora, rotas)


class TestBorda(unittest.TestCase):
    def test_le_as_rotas_todas(self):
        self.assertEqual(
            borda.chamadas_de(borda.GWY),
            {("GET", "/wa/webhook"), ("POST", "/wa/webhook"), ("GET", "/healthz"), ("GET", "/sonda"), ("GET", "/metrics"),
             ("POST", "/internal/channels")},
        )
        # A conta de hoje: um leitor que perca uma rota avermelha, e quem acrescentar
        # uma muda este numero a ver.
        self.assertEqual(len(borda.chamadas_de(borda.ONBOARDING)), 148)  # KAM-657: as mensalidades e os custos, na pagina dos gestores; KAM-656: pedir os documentos e traze-los, na pagina dos gestores; KAM-654: as tres de decidir na pagina dos gestores e as duas do porteiro; KAM-652: quatro das da chave dos gestores (a quinta e a sonda tem o nome de outras); KAM-643: a de retirar um produto da venda; KAM-651: as duas dos gestores; KAM-627: a do endereco curto do painel; KAM-614: a de por outra; KAM-616: a do codigo da conta por SMS; KAM-606: a de tirar a fotografia; KAM-098: as sete de encerrar a loja e a do certificado; KAM-605: a do «ja transferi»; KAM-534: a da mensalidade; KAM-576: as duas da copia dos dados; KAM-580: as cinco do email de entrada; KAM-556: as duas do dono sem o telemovel; KAM-444: as sete dos contratos; KAM-538: as tres de quem volta, e menos as nove da pagina da equipa; KAM-531: as sete dos documentos; KAM-432: a da resposta da loja; KAM-529: o recurso da limitacao; KAM-526: a pagina do Assistente e o botao dele; KAM-527: a dos alertas por SMS; KAM-411: as quatro da gestao; KAM-389: a das variantes; KAM-391: as tres do stock por ponto; KAM-402: as quatro do comprovativo e da conta bancaria; KAM-412: a dos indicadores; KAM-483: as quatro do SMS ao dono; KAM-399: a do cancelamento; KAM-410: a do dia e as duas do pagamento; KAM-433: as quatro da segunda pessoa; KAM-425: as duas das definicoes; KAM-390: as tres da importacao; KAM-396 e KAM-397: duas cada; KAM-404: as quatro das devolucoes; KAM-474: a dos dias marcados; KAM-406: as duas da preparacao; KAM-395: a da morada; KAM-388: a da ficha

    def test_uma_forma_de_rota_que_nao_se_le_levanta(self):
        cabeca = "const app = new Hono();\n"
        for forma in (
            'app.on("GET", "/x", f)', 'app.all("/x", f)', 'app.use("/x", f)', 'app.mount("/x", f)',
            'app.route("/pre", sub)', "app.get(`/x/${y}`, f)", "app.get(caminho, f)", "app.get(NAO_SEI, f)",
            'app.basePath("/x")', 'app.options("/x", f)',
        ):
            with self.subTest(forma), self.assertRaises(borda.RotaPorLer):
                borda.rotas_do_texto(cabeca + forma, borda.GWY / "app.ts")
        for forma, esperado in (
            ('app.get("/x/:id", f)', {("GET", "/x/x")}),
            ('app.get(\n  "/x/:id",\n  f)', {("GET", "/x/x")}),
            ('outra.on("x")', set()),
            ('// app.all("/y")', set()),
            ('app.route("/", sub)', set()),
        ):
            with self.subTest(forma):
                self.assertEqual(borda.rotas_do_texto(cabeca + forma, borda.GWY / "app.ts"), esperado)
        self.assertEqual(
            borda.rotas_do_texto(cabeca + "app.get(CAMINHO, f)", borda.GWY / "webhook.ts"), {("GET", "/wa/webhook")}
        )

    def test_a_borda_encaminha_o_que_os_servicos_servem(self):
        self.assertEqual(_desacordos(BORDA), [])
        for servico, linhas in borda.FORA_DA_BORDA.items():
            for rota, razao in linhas.items():
                self.assertTrue(razao.strip(), (servico, rota))

    def test_as_portas_sao_as_do_compose(self):
        for servico in ("gwy", "onboarding-web", "pay"):
            self.assertEqual(arranque.ambiente_de(COMPOSE, servico)["PORT"].strip('"'), borda.PORTAS[servico])
        self.assertIn('"rails", "server", "-b", "0.0.0.0", "-p", "3000"', COMPOSE)
        # KAM-310: o nginx da politica escuta onde a borda o procura.
        conf = (RAIZ / "infra/compose/staging/privacidade/default.conf").read_text(encoding="utf-8")
        self.assertIn(f"listen {borda.PORTAS['privacidade']};", conf)
        # KAM-310, decisao do fundador de 2026-12-06: o nginx nao anuncia a versao.
        self.assertIn("\n  server_tokens off;\n", conf)

    def test_cada_servico_da_pilha_tem_rota_ou_razao(self):
        alvos = {s for _, _, s in borda.regras(BORDA)}
        # O `seaweedfs` so para ler um objecto por URL assinado (KAM-255, `borda.STO`).
        self.assertEqual(alvos, {"gwy", "onboarding-web", "chatwoot", "pay", "privacidade", "seaweedfs"})
        # KAM-310: cada destino da borda e um servico do compose; sem ele, a rota dava 502.
        self.assertLessEqual(alvos, set(_servicos()[1]))
        self.assertEqual(set(_servicos()[1]) - alvos, set(borda.SERVICOS_FORA_DA_BORDA))

    def test_a_pagina_de_ligar_o_numero_tem_tudo_o_que_pede(self):
        """KAM-557. O servico so a monta com as quatro variaveis, e tres nunca la chegaram: calado, sem ela."""
        dado = arranque.ambiente_de(COMPOSE, "onboarding-web")
        texto = (borda.ONBOARDING / "server.ts").read_text(encoding="utf-8")
        bloco = re.search(r"const VARIAVEIS_DO_GUIA = \{([^}]*)\}", texto)
        quatro = re.findall(r": \"([A-Z_]+)\"", bloco[1])
        self.assertEqual(len(quatro), 4)
        self.assertLessEqual(set(quatro), set(dado))
        self.assertEqual({r for r in borda.DO_GUIA if borda.destinos(borda.regras(BORDA), r) != ["onboarding-web"]}, set())

    def test_staging_monta_a_sua_borda_e_prod_a_dela(self):
        self.assertIn("      - ./staging/Caddyfile:/etc/caddy/Caddyfile:ro\n", COMPOSE)
        prod = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")
        self.assertIn("      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro\n", prod)

    def test_canario_da_borda(self):
        casos = (
            (" /painel/foto ", " ", ["onboarding-web /painel/foto: a borda nao a encaminha, e nao esta na lista"]),
            (" /entrar ", " /entrar /metrics ", ["onboarding-web /metrics: na lista fechada, e a borda encaminha-a"]),
            (" /entrar ", " /entrar /interno/certificado-da-saida ", ["onboarding-web /interno/certificado-da-saida: na lista fechada, e a borda encaminha-a"]),
            (" /entrar ", " /entrar /inventada ", [
                "/onboarding/inventada: a borda encaminha o que ninguem serve",
                "/inventada: a borda encaminha o que ninguem serve",
            ]),
            ("handle /wa/webhook", "handle /webhooks", [
                "gwy /wa/webhook: a borda nao a encaminha, e nao esta na lista",
                "/webhooks: a borda encaminha o que ninguem serve",
            ]),
        )
        for velho, novo, esperado in casos:
            with self.subTest(novo):
                self.assertEqual(BORDA.count(velho), 1)
                self.assertEqual(_desacordos(BORDA.replace(velho, novo)), esperado)

    def test_a_privacidade_so_pelo_caminho_exacto_e_o_texto_de_ensaio_so_em_staging(self):
        """KAM-310 e KAM-593: `prod` nao tem o servico nem o texto de `staging`."""
        self.assertIn(borda.DO_PRIVACIDADE[0], borda.regras(BORDA))
        self.assertEqual(borda.destinos(borda.regras(BORDA), "/privacidade"), ["privacidade"])
        for caminho in ("/privacidade-nao-existe", "/privacidade/x", "/onboarding/privacidade"):
            with self.subTest(caminho):
                self.assertEqual(borda.destinos(borda.regras(BORDA), caminho), [])
        prod = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")
        for texto in (prod, (RAIZ / "infra/compose/caddy/Caddyfile").read_text(encoding="utf-8")):
            self.assertNotIn("privacidade:8080", texto)
            self.assertNotIn("staging/privacidade", texto)

    def test_canario_da_privacidade(self):
        rota = "\t\thandle /privacidade {\n\t\t\treverse_proxy privacidade:8080\n"
        self.assertEqual(BORDA.count(rota), 1)
        self.assertEqual(_desacordos(BORDA.replace(rota, rota.replace("/privacidade {", "/privacidade/* {"))),
                         ["/privacidade/*: a borda encaminha o que ninguem serve"])
        for nome, mexida in (
            ("o prefixo do no", rota.replace("/privacidade {", "/privacidade* {")),
            ("outra porta", rota.replace(":8080", ":80")),
        ):
            with self.subTest(nome), self.assertRaises(borda.BordaInesperada):
                borda.regras(BORDA.replace(rota, mexida))
        sem_rota = BORDA.replace(rota + "\t\t}\n", "")
        self.assertNotIn("privacidade", {s for _, _, s in borda.regras(sem_rota)})

    def test_canario_uma_rota_nova_avermelha(self):
        rotas = {s: borda.rotas_de(p) for s, p in borda.PASTAS.items()}
        rotas["onboarding-web"] |= {"/painel/interno", "/api/es/interno"}
        self.assertEqual(_desacordos(BORDA, rotas=rotas), [
            f"onboarding-web {r}: a borda nao a encaminha, e nao esta na lista"
            for r in ("/api/es/interno", "/painel/interno")
        ])

    def test_canario_o_que_o_leitor_nao_conhece_levanta(self):
        fim = "\t\thandle {\n\t\t\trespond 404\n\t\t}\n\t}\n"
        interior = "\t\t\thandle {\n\t\t\t\trespond 404\n\t\t\t}\n"
        gwy = "\t\t\treverse_proxy gwy:3000 {\n\t\t\t\tlb_policy round_robin\n\t\t\t\t#"
        self.assertEqual(BORDA.count(FILTRO), 2)
        mutacoes = {
            "a porta interna do gwy": BORDA.replace("gwy:3000", "gwy:3010"),
            "uma porta errada": BORDA.replace("onboarding-web:3003", "onboarding-web:9999"),
            "outro servico": BORDA.replace("onboarding-web:3003", "com:3002"),
            "um rewrite": BORDA.replace("\t\treverse_proxy onb", "\t\trewrite * /metrics\n\t\treverse_proxy onb"),
            "um 200 a frente do webhook": BORDA.replace(gwy, "\t\t\trespond 200\n" + gwy),
            "sem o 404 do fim": BORDA.replace(fim, "\t}\n"),
            "sem o 404 do prefixo": BORDA.replace(interior, ""),
            "um segundo sitio": BORDA + ":9000 {\n\treverse_proxy prometheus:9090\n}\n",
            "a administracao aberta": BORDA.replace("admin 127.0.0.1:2019", "admin 0.0.0.0:2019"),
            "sem a recusa da forma": re.sub(r"(?s)\t\t@forma_estranha.*?\n\t\t\}\n", "", BORDA),
            "a recusa mais fraca": BORDA.replace("|%2e", ""),
            "a recusa a encaminhar": BORDA.replace(
                "handle @forma_estranha {\n\t\t\trespond 404", "handle @forma_estranha {\n\t\t\treverse_proxy gwy:3000"),
            "sem a ordem escrita": BORDA.replace("\troute {", "\thandle {"),
            "o registo dos erros inteiro": BORDA.replace(FILTRO, "", 1),
            "o registo de acesso inteiro": BORDA[::-1].replace(FILTRO[::-1], "", 1)[::-1],
            "um asterisco a meio": BORDA.replace("/painel/entrar", "/pain*l/*"),
            "um matcher que nao e path": BORDA.replace("@{args[0]} path ", "@{args[0]} not path "),
        }
        for nome, mutada in mutacoes.items():
            with self.subTest(nome):
                self.assertNotEqual(mutada, BORDA)
                with self.assertRaises(borda.BordaInesperada):
                    borda.regras(mutada)

    def test_canario_sem_cortar_o_prefixo(self):
        """O defeito que este ficheiro fecha: o `/onboarding/*` chega inteiro ao servico."""
        inteiro = BORDA.replace("handle_path /onboarding/*", "handle /onboarding/*")
        self.assertNotEqual(inteiro, BORDA)
        with self.assertRaises(borda.BordaInesperada):
            borda.regras(inteiro)
        simples = re.sub(
            r"(?s)\t\thandle_path /onboarding/\* \{.*?\n\t\t\}\n",
            "\t\thandle /onboarding/* {\n\t\t\treverse_proxy onboarding-web:3003\n\t\t}\n", BORDA,
        )
        self.assertIn("onboarding-web /metrics: na lista fechada, e a borda encaminha-a", _desacordos(simples))

    def test_canario_da_lista(self):
        fora = borda.FORA_DA_BORDA
        for servico, rota in (("gwy", "/metrics"), ("onboarding-web", "/alerta")):
            sem = {s: {r: x for r, x in ls.items() if (s, r) != (servico, rota)} for s, ls in fora.items()}
            self.assertEqual(
                _desacordos(BORDA, sem), [f"{servico} {rota}: a borda nao a encaminha, e nao esta na lista"]
            )
        a_mais = {**fora, "gwy": {**fora["gwy"], "/nao-existe": "x"}}
        self.assertEqual(_desacordos(BORDA, a_mais), ["gwy /nao-existe: na lista fechada, e nao existe"])


def refere_staging(compose: str) -> list[str]:
    """As linhas, fora dos comentarios, em que o compose de `prod` nomeia *staging*."""
    return [x.strip() for x in compose.splitlines() if not x.lstrip().startswith("#") and "staging" in x.lower()]


class TestProdNaoRefereStaging(unittest.TestCase):
    """A recusa da linha (l) do ADR-L013: o compose de `prod` nao monta nada de `staging`."""

    PROD = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")

    def test_o_compose_de_prod_nao_monta_nem_refere_ficheiro_de_staging(self):
        self.assertEqual(refere_staging(self.PROD), [])

    def test_canario(self):
        borda = "      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro\n"
        self.assertEqual(self.PROD.count(borda), 1)
        for nova in (
            "      - ./staging/Caddyfile:/etc/caddy/Caddyfile:ro\n",
            "      - ./Staging/Caddyfile:/etc/caddy/Caddyfile:ro\n",
            borda + "    env_file: ../envs/staging/x.env\n",
        ):
            with self.subTest(nova):
                self.assertEqual(len(refere_staging(self.PROD.replace(borda, nova))), 1)

    # O servico de pagamentos entrou em `prod` com o KAM-428, sem nenhum meio activo: quem o
    # prende e o `test_pay_em_prod.py`.


def _nomes_dos_servicos(texto: str) -> set[str]:
    corpo = texto.partition("\nservices:\n")[2]
    for fim in ("\nvolumes:\n", "\nnetworks:\n", "\nsecrets:\n"):
        corpo = corpo.split(fim)[0]
    return set(re.findall(r"(?m)^  ([a-z][a-z0-9-]*):\s*$", corpo))


# ------------------------------------------------------------ o passo da base


class TestPassoDaBase(unittest.TestCase):
    def test_a_ordem(self):
        self.assertEqual(
            list(preparar_staging.PASSOS), ["bootstrap", "alembic", "subscricoes", "consentimento", "papel", "chatwoot", "bucket"]
        )

    def test_o_primeiro_que_falha_para_tudo_e_diz_o_que_falta(self):
        nomes = list(preparar_staging.PASSOS)
        for i, mau in enumerate(nomes):
            corridos: list[str] = []

            def passo(nome: str, mau: str = mau, corridos: list[str] = corridos):
                def correr(_pilha):
                    corridos.append(nome)
                    if nome == mau:
                        raise preparar_staging.Falha("saiu com 1")
                    return "feito"
                return correr

            erro = io.StringIO()
            with contextlib.redirect_stderr(erro), contextlib.redirect_stdout(io.StringIO()):
                codigo = preparar_staging.preparar(None, {n: passo(n) for n in nomes})
            with self.subTest(mau):
                self.assertEqual((codigo, corridos), (1, nomes[: i + 1]))
                self.assertIn(f"`{mau}` falhou", erro.getvalue())
                for por_correr in nomes[i + 1:]:
                    self.assertIn(por_correr, erro.getvalue())

    def _pilha(self, texto: str) -> preparar_staging.Pilha:
        pasta = tempfile.TemporaryDirectory(prefix="kam273-")
        self.addCleanup(pasta.cleanup)
        env = Path(pasta.name) / "staging.env"
        env.write_text(texto, encoding="utf-8", newline="\n")
        return preparar_staging.Pilha(env, "ensaio")

    def _correr(self, f, pilha, *respostas):
        """Corre o passo com o `subprocess` trocado, e devolve os comandos e o resultado."""
        feitas = [mock.Mock(returncode=c, stdout=s, stderr=e) for c, s, e in respostas]
        with mock.patch("subprocess.run", side_effect=feitas) as correr:
            try:
                resultado: object = f(pilha)
            except preparar_staging.Falha as falha:
                resultado = falha
        self.assertEqual(correr.call_count, len(respostas))
        return correr.call_args_list, resultado

    def test_os_valores_vao_pelo_ambiente_e_so_os_que_o_passo_le(self):
        nomes = preparar_staging.DO_BOOTSTRAP
        pilha = self._pilha("".join(f"{n}=valor-{i}\n" for i, n in enumerate(nomes)) + "OUTRA=nao-vai\n")
        chamadas, _ = self._correr(preparar_staging.bootstrap, pilha, (0, "", ""))
        comando, ambiente = chamadas[0].args[0], chamadas[0].kwargs["env"]
        self.assertEqual([x for x in comando if "valor-" in x], [])
        self.assertEqual({n: ambiente[n] for n in nomes}, {n: f"valor-{i}" for i, n in enumerate(nomes)})
        self.assertNotIn("OUTRA", comando)
        self.assertEqual({comando[i + 1] for i, x in enumerate(comando) if x == "-e"} & set(nomes), set(nomes))

    def test_as_senhas_da_pagina_dos_gestores_vao_se_la_estiverem(self):
        base = "".join(f"{n}=valor\n" for n in preparar_staging.DO_BOOTSTRAP)
        for nome in ("KAMBA_SECRET_" + "DB_GESTAO_PASSWORD", "KAMBA_SECRET_" + "DB_GESTAO_PORTEIRO_PASSWORD"):
            for texto, vai in ((base, False), (base + f"{nome}=x\n", True)):
                with self.subTest(nome=nome, vai=vai):
                    chamadas, _ = self._correr(preparar_staging.bootstrap, self._pilha(texto), (0, "", ""))
                    self.assertEqual(nome in chamadas[0].args[0], vai)

    def test_o_bootstrap_leva_as_senhas_todas_e_a_do_litellm(self):
        self.assertLessEqual(set(ligacao.VARIAVEL_DA_SENHA.values()), set(preparar_staging.DO_BOOTSTRAP))
        self.assertIn(preparar_staging.SENHA_DO_LITELLM, preparar_staging.DO_BOOTSTRAP)

    def test_uma_variavel_em_falta_e_uma_falha_antes_do_docker(self):
        _, falha = self._correr(preparar_staging.alembic, self._pilha("KAMBA_DB_NAME=x\n"))
        self.assertIn("MIGRATOR", str(falha))

    def test_o_que_o_compose_leria_de_outra_forma_recusa_se_pelo_nome(self):
        for texto, nome in (("A=ab$cd\n", "A"), ('B="a\\"b"\n', "B"), ("C=${OUTRA:-z}\n", "C")):
            with self.subTest(texto), self.assertRaises(preparar_staging.AmbienteRecusado) as capturado:
                preparar_staging.ler_ambiente(texto, {})
            self.assertIn(nome, str(capturado.exception))
            self.assertNotIn("cd", str(capturado.exception))
        with self.assertRaises(preparar_staging.AmbienteRecusado) as capturado:
            preparar_staging.ler_ambiente("X=do-ficheiro\nY=1\n", {"X": "do-processo", "Y": "1"})
        self.assertIn("X", str(capturado.exception))
        self.assertNotIn("Y", str(capturado.exception))
        self.assertNotIn("do-", str(capturado.exception))
        self.assertEqual(preparar_staging.ler_ambiente("X='a b'\n", {"X": "a b"}), {"X": "a b"})

    def test_o_main_recusa_o_ficheiro_com_2_e_sem_docker(self):
        with tempfile.TemporaryDirectory(prefix="kam273-") as pasta:
            env = Path(pasta) / "x.env"
            env.write_text("A=ab$cd\n", encoding="utf-8", newline="\n")
            erro = io.StringIO()
            with mock.patch("subprocess.run") as correr, contextlib.redirect_stderr(erro):
                self.assertEqual(preparar_staging.main(["--env-file", str(env)]), 2)
            correr.assert_not_called()
            self.assertNotIn("ab", erro.getvalue().replace("nao se", ""))

    def test_o_que_um_passo_imprime_sai_sem_os_valores(self):
        pilha = self._pilha("KAMBA_DB_NAME=x\nFILA=segredo-da-fila\n" + preparar_staging.DO_ALEMBIC[1] + "=outro-segredo\n")
        _, falha = self._correr(preparar_staging.alembic, pilha, (1, "redis://:segredo-da-fila@q", "outro-segredo"))
        self.assertIn("saiu com 1", str(falha))
        self.assertNotIn("segredo", str(falha))

    def test_um_tempo_esgotado_e_uma_falha_sem_o_comando(self):
        pilha = self._pilha("X=1\n")
        with mock.patch("subprocess.run", side_effect=preparar_staging.subprocess.TimeoutExpired("cmd-x", 1)):
            with self.assertRaises(preparar_staging.Falha) as capturado:
                pilha.exigir(["docker", "x"])
        self.assertNotIn("cmd-x", str(capturado.exception))

    CHATWOOT = "POSTGRES_USER=a\n"

    def test_o_chatwoot_sem_a_semente_e_uma_falha(self):
        pilha = self._pilha(self.CHATWOOT)
        chamadas, falha = self._correr(preparar_staging.chatwoot, pilha, (0, "", ""), (0, "0\n", ""))
        self.assertIn("db:chatwoot_prepare", chamadas[0].args[0])
        self.assertIsInstance(falha, preparar_staging.Falha)
        _, feito = self._correr(preparar_staging.chatwoot, pilha, (0, "", ""), (0, "87\n", ""))
        self.assertEqual(feito, "chatwoot: preparado, 87 configuracoes de instalacao")
        _, falha = self._correr(preparar_staging.chatwoot, pilha, (1, "", "nao"))
        self.assertIsInstance(falha, preparar_staging.Falha)

    def test_o_bucket(self):
        f = preparar_staging.bucket
        nosso = "KAMBA_STORAGE_ENDPOINT=http://seaweedfs:8333\nKAMBA_STORAGE_BUCKET=kamba-x\n"
        lista, outra = (0, "  kamba-x\tsize:0\n", ""), (0, "  kamba-y\tsize:0\n", "")
        corre = (0, "abc\n", "")
        # Fora da pilha: nada a fazer, e nada se corre.
        self.assertIn("nao e o `seaweedfs`", self._correr(f, self._pilha(nosso.replace("//seaweedfs", "//fora")))[1])
        self.assertIsInstance(self._correr(f, self._pilha(nosso), (0, "", ""))[1], preparar_staging.Falha)
        self.assertEqual(self._correr(f, self._pilha(nosso), corre, lista)[1], "bucket: nada a mudar")
        chamadas, feito = self._correr(f, self._pilha(nosso), corre, outra, (0, "", ""), lista)
        self.assertEqual(feito, "bucket: criado")
        self.assertIn("s3.bucket.create -name kamba-x", chamadas[2].args[0][-1])
        # KAM-257: o `weed shell` leva o certificado de cliente do gRPC, o que a `entrypoint` escreve,
        # e um `timeout`. Sem ele o `exec` fica parado (medido: 91 s sem saida).
        for chamada in (chamadas[1], chamadas[2], chamadas[3]):
            linha = chamada.args[0][-1]
            for x in ("CA", "CLIENT_CERT", "CLIENT_KEY"):
                self.assertIn(f"WEED_GRPC_{x}=/tmp/grpc/tls.pem ", linha)
            self.assertRegex(linha, r"\| [^|]*timeout \d+ weed shell ")
        compose = (RAIZ / "infra" / "compose" / "docker-compose.staging.yml").read_text(encoding="utf-8")
        self.assertIn("> /tmp/grpc/tls.pem", compose)
        self.assertIsInstance(
            self._correr(f, self._pilha(nosso), corre, outra, (0, "", ""), outra)[1], preparar_staging.Falha
        )
        mau = self._pilha(nosso.replace("kamba-x", "Mau'nome"))
        self.assertIsInstance(self._correr(f, mau, corre)[1], preparar_staging.Falha)


class TestPapelDoChatwoot(unittest.TestCase):
    BOM = {
        "CHATWOOT_DB_USER": "chatwoot_ensaio", "CHATWOOT_DB_PASSWORD": "x", "POSTGRES_USER": "admin_chatwoot",
        "KAMBA_DB_NAME": "kamba_platform", "POSTGRES_DB": "outra_chatwoot",
    }

    def test_a_omissao_da_base(self):
        self.assertEqual(papel_do_chatwoot._ler(self.BOM), ("chatwoot_ensaio", "x", "kamba_chatwoot"))

    def test_recusa_antes_de_ligar(self):
        maus = [
            {"CHATWOOT_DB_USER": ""}, {"CHATWOOT_DB_PASSWORD": ""},
            {"CHATWOOT_DB_USER": "admin_chatwoot"}, {"CHATWOOT_DB_USER": "postgres"},
            {"CHATWOOT_DB_USER": "medusa"}, {"CHATWOOT_DB_USER": 'chatwoot"; DROP'},
            {"CHATWOOT_DB_USER": "Chatwoot"}, {"CHATWOOT_DB_USER": "kamba_litellm"},
            {"CHATWOOT_DB": "kamba_platform"}, {"CHATWOOT_DB": "kamba_litellm"}, {"CHATWOOT_DB": "base_de_outro"},
            {"CHATWOOT_DB": "postgres"}, {"CHATWOOT_DB": "outra_chatwoot"},
            {"KAMBA_DB_NAME": "kamba_chatwoot"},
            *({"CHATWOOT_DB_USER": p} for p in ligacao.PAPEIS.values()),
        ]
        for mau in maus:
            with self.subTest(mau), mock.patch.object(ligacao, "ligar") as ligar:
                with self.assertRaises(papel_do_chatwoot.Recusa):
                    papel_do_chatwoot.aplicar({**self.BOM, **mau})
                ligar.assert_not_called()

    def test_reconhece_o_verificador_da_mesma_senha_e_so_o_dela(self):
        guardado = papel_do_chatwoot.bootstrap.verificador_scram("senha-de-ensaio")
        self.assertTrue(papel_do_chatwoot._e_a_mesma(guardado, "senha-de-ensaio"))
        self.assertFalse(papel_do_chatwoot._e_a_mesma(guardado, "outra"))
        for mau in (None, "", "md5abc", guardado.replace("4096", "1024")):
            self.assertFalse(papel_do_chatwoot._e_a_mesma(mau, "senha-de-ensaio"))

    def test_o_main_sai_com_2_e_so_diz_nomes(self):
        erro = io.StringIO()
        with mock.patch.dict(os.environ, {**self.BOM, "CHATWOOT_DB_USER": "valor-mau"}, clear=True):
            with contextlib.redirect_stderr(erro):
                self.assertEqual(papel_do_chatwoot.main(), 2)
        self.assertIn("CHATWOOT_DB_USER", erro.getvalue())
        self.assertNotIn("valor-mau", erro.getvalue())


if __name__ == "__main__":
    unittest.main()
