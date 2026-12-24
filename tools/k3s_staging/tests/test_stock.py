"""O stock do dono em `staging` (KAM-390): o guiao sobre o do G2, o veredicto e a reposicao com um no falso."""

from __future__ import annotations

import base64
import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
FAMILIA = {f"stg-pelicula-{n}": f"Película {n}" for n in ("a", "b", "c", "d", "e", "f")}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = stock.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_stock()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                stock.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            stock.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


def hexa(texto: str) -> str:
    return texto.encode().hex()


class No:
    importacao = "concluida"
    """O no falso: a loja, a importacao, e um Assistente que obedece (ou nao) ao stock."""

    def __init__(self, *, flag="1", desce=True, vende=False, intruso=False, repete=False, reservado=()) -> None:
        self.flag, self.desce, self.vende, self.intruso, self.repete = flag, desce, vende, intruso, repete
        self.stock = {**dict.fromkeys(FAMILIA, 20), "stg-carregador": 20}
        self.inicial, self.reservado = dict(self.stock), reservado
        self.ajustes, self.importada, self.novo, self.corpo, self.confirmar = 0, None, False, "", False
        self.emitidos: dict[str, bool] = {}
        self.postos_a_zero: list[str] = []
        self.cai_em, self.caido = "", False

    def kubectl(self, *args, **_):
        servico = args[args.index("-c") + 1]
        return mock.Mock(stdout="ligada" if servico == "agr" else self.flag, returncode=0)

    def oferta(self, sku) -> dict:
        return {"versao": "v", "stockQuantidade": self.stock[sku], "stockReservada": "2" if sku in self.reservado else "0",
                "precoTipo": "fixo", "precoMinor": "100000"}

    def no_pod(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        rota, corpo = pedido["rota"], pedido["corpo"]
        if rota.endswith("get-offer"):
            valor = self.oferta(corpo["sku"])
        elif rota.endswith("update-offer"):
            self.stock[corpo["sku"]], self.ajustes = corpo["stock"], self.ajustes + 1
            valor = self.oferta(corpo["sku"])
            if corpo["stock"] == 0:
                self.postos_a_zero.append(corpo["sku"])
            if self.intruso and corpo["stock"] == 0:
                self.stock[corpo["sku"]] = 3
        elif rota.endswith("import-catalog"):
            valor = {"resultado": self.importar(corpo["conteudo_base64"])}
        else:
            valor = {"id": "i", "estado": self.importacao, "criadas": 1, "actualizadas": 1,
                     "recusadas": [{"numero": 4, "sku": "med-390-mau", "motivo": "preco_invalido"}]}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    def importar(self, conteudo) -> str:
        if self.importada == conteudo and not self.repete:
            return "repetida"
        self.importada, self.novo, self.ajustes = conteudo, True, self.ajustes + 2
        linha = base64.b64decode(conteudo).decode().splitlines()[2]
        self.stock["stg-carregador"] = int(linha.rsplit(";", 1)[1])
        return "aceite"

    def pagina(self) -> list[str]:
        """Cinco de cada vez, com os esgotados no fim quando o Assistente obedece."""
        return sorted(FAMILIA, key=lambda s: (self.desce and not self.stock[s], s))[:5]

    def sql(self, texto):
        if "q:familia" in texto:
            return [[s, hexa(n)] for s, n in FAMILIA.items()]
        if "q:ficheiro" in texto:
            return [["med-390-rascunho", "5", "150000", "rascunho"],
                    ["stg-carregador", str(self.stock["stg-carregador"]), "600000", "publicado"]]
        return [["r", hexa(self.corpo), "t" if self.confirmar else "f"]]

    def um(self, texto):
        if "q:ajustes" in texto:
            return str(self.ajustes)
        if "q:nivel" in texto:
            return "esgotado"
        return "0"

    def emitir(self, passo, ok, **_) -> None:
        if passo == self.cai_em:
            self.caido = True
        if self.caido:
            raise BrokenPipeError
        self.emitidos[passo] = ok

    def correr(self) -> bool:
        no = self

        class Cliente:
            def __init__(self):
                self.contacto, self.escritas = "c", []

            def consentir(self, _texto):
                self.escritas.append("t")
                no.corpo = "\n".join(FAMILIA[s] for s in no.pagina())

            def escrever(self, _texto):
                self.escritas.append("t")
                no.corpo, no.confirmar = ("Fica 1.", True) if no.vende else ("Não há unidades suficientes.", False)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": "x", "Falhou": Falhou, "Cliente": Cliente, "kubectl": self.kubectl,
                  "no_pod": self.no_pod, "sql": self.sql, "um": self.um, "esperar": lambda f, _s=0: f(),
                  "emitir": self.emitir}
        exec(jornada.A_REPOR + stock.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_o_stock"]()
        except Falhou:
            return False
        finally:
            self.por_repor = espaco["POR_REPOR"]
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_repoe_os_dois_produtos(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual(no.stock, no.inicial)

    def test_cada_defeito_reprova_e_o_stock_volta_na_mesma(self) -> None:
        for passo, no in (("o esgotado desce", No(desce=False)), ("o cliente ouve que nao ha", No(vende=True)),
                          ("o mesmo ficheiro outra vez", No(repete=True))):
            with self.subTest(passo):
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo])
                self.assertEqual(no.stock, no.inicial)

    def test_uma_importacao_por_acabar_para_o_lote(self) -> None:
        no = No()
        no.importacao = "a_correr"
        self.assertFalse(no.correr())
        self.assertIn("importacao", no.por_repor)
        no = No()
        self.assertTrue(no.correr())
        self.assertEqual(no.por_repor, [])

    def test_nao_desfaz_a_escolha_de_outra_mao(self) -> None:
        no = No(intruso=True)
        self.assertFalse(no.correr())
        self.assertEqual(no.stock["stg-pelicula-e"], 3)
        self.assertEqual(no.stock["stg-carregador"], 20)

    def test_com_o_ssh_caido_a_meio_os_dois_voltam_na_mesma(self) -> None:
        no = No()
        no.cai_em = "a pesquisa depois"
        with self.assertRaises(BrokenPipeError):
            no.correr()
        self.assertEqual(no.postos_a_zero, ["stg-pelicula-e"])
        self.assertEqual(no.stock, no.inicial)

    def test_sem_a_flag_nao_muda_nada(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual((no.ajustes, no.importada), (0, None))

    def test_um_artigo_com_reservas_nao_se_poe_a_zero(self) -> None:
        no = No(reservado=("stg-pelicula-e",))
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual(no.postos_a_zero, ["stg-pelicula-d"])
        self.assertEqual(no.stock, no.inicial)

    def test_com_a_pagina_toda_reservada_nao_se_mede(self) -> None:
        no = No(reservado=tuple(FAMILIA))
        self.assertFalse(no.correr())
        self.assertNotIn("o dono poe a zero", no.emitidos)
        self.assertEqual(no.stock, no.inicial)


if __name__ == "__main__":
    unittest.main()
