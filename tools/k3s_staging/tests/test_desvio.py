"""Os avisos das compras de ensaio nao chegam ao dono verdadeiro (KAM-493): o papel vai a um ficticio, e volta sempre."""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import avisos_ao_dono, avisos_por_sms, jornada, numerario, segunda_pessoa

RAIZ = Path(__file__).resolve().parents[3]
AQUI = Path(jornada.__file__).parent
CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
#: As medicoes que nao desviam por inteiro, e porque.
NAO_DESVIAM = {
    "assistente_no_painel": "desvia ela propria, porque fala como o ficticio",
    "avisos_ao_dono": "poe o seu proprio ficticio no lugar do dono",
    "avisos_da_meta": "desvia ela propria, porque le o que o ficticio recebe",
    "avisos_por_sms": "poe o seu proprio ficticio no lugar do dono",
    "segunda_pessoa": "com `--com-o-telefone` o dono e o verdadeiro; sem ele, desvia o registo e a compra",
    "numerario": "com `--telefone` o dono e o verdadeiro; sem ele, desvia",
    "canais": "nao compra: nem abre conversa",
    "conversa": "nao compra",
    "frases": "nao compra",
    "activacao_da_loja": "nao compra",
    "conta_confirmada": "nao compra: nem abre conversa, e a loja e outra",
    "numero_da_loja": "nao compra: nem abre conversa",
    "templates_da_loja": "nao compra: nem abre conversa",
    "sincronizacao_da_loja": "nao compra: nem abre conversa",
    "loja_no_primeiro_passo": "nao compra: nem abre conversa",
    "registos_parados": "nao compra: nem abre conversa",
    "catalogo_da_loja": "nao compra: nem abre conversa",
    "cartao_da_loja": "nao compra: nem abre conversa",
    "registo_do_numero": "nao compra: nem abre conversa",
    "registo_da_loja": "nao compra: nem abre conversa",
    "visita_a_loja": "nao compra: nem abre conversa",
    "dados_do_cliente": "nao compra",
    "varios_clientes": "nao compra: pergunta por um artigo e nao confirma",
    "definicoes": "mede o dono verdadeiro da loja, e nao compra",
    "dias_marcados": "nao compra",
    "textos_do_parar": "nao compra",
    "filtros": "nao compra",
    "instalacao": "nada se confirma",
    "lembretes": "marcacoes, e nao encomendas",
    "passagem_falhada": "nao compra",
    "pesquisa_por_descricao": "nao compra: ve o artigo e nao confirma",
    "perguntas_do_perigo": "nao compra: so pergunta ao modelo, e nem abre conversa",
    "purga_das_conversas": "nao compra",
    "apagar_a_pedido": "nao compra",
    "copia_dos_dados": "nao compra",
    "corrigir_telefone": "nao compra",
    "releitura": "nao compra: os produtos dela estao pausados",
    "resposta_no_painel": "desvia ela propria, porque escreve como o ficticio",
    "aprovacao_do_dono": "desvia ela propria, porque responde como o ficticio",
}


class Falhou(Exception):
    pass


class Base:
    """As tabelas do desvio em SQLite, com o SQL do guiao a correr de verdade, e a volta do `onboarding-lote`."""

    def __init__(self, pasta: str) -> None:
        self.pasta, self.hora, self.recusa, self.avisos_ate = pasta, 100, {}, 0
        self.bd = bd = sqlite3.connect(":memory:", isolation_level=None)
        bd.create_function("now", 0, lambda: self.hora)
        bd.create_function("clock_timestamp", 0, lambda: self.hora)
        bd.create_function("set_config", 3, lambda *_: "")
        bd.create_function("confirmador_do_dono", 0, lambda: 1)
        bd.executescript("""
            ATTACH ':memory:' AS platform;
            CREATE TABLE platform.contacts (tenant_id, contact_id, papel);
            CREATE TABLE platform.tenants (id, owner_contact_id);
            CREATE TABLE platform.payment_confirmers (tenant_id, contact_id UNIQUE, papel, ativo);
            CREATE TABLE platform.held_notices (tenant_id, event_id, destinatario, estado, motivo, mudado_at, criado_at INTEGER);
            CREATE TABLE platform.events_outbox (tenant_id, event_id, tipo, criado_at INTEGER);
            CREATE TABLE platform.events_consumed (consumer, event_id);
            INSERT INTO platform.contacts VALUES ('t', 'verdadeiro', 'dono'), ('t', 'outro', 'cliente');
            INSERT INTO platform.tenants VALUES ('t', 'verdadeiro');
            INSERT INTO platform.payment_confirmers VALUES ('t', 'verdadeiro', 'dono', 1);
        """)
        self.aviso("antigo", hora=1)
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []
        self.por_confirmar, self.recusadas = 0, []
        #: O ConfigMap do desvio (KAM-608): o `data`, ou `None` se ainda nao existe. E do cluster, e nao da pasta.
        self.registo: dict | None = None
        self.kubectl_recusa = 0

    def aviso(self, evento: str, hora: int | None = None, chegou: bool = True) -> None:
        hora = self.hora if hora is None else hora
        self.bd.execute("INSERT INTO platform.events_outbox VALUES ('t', ?, 'order.created', ?)", (evento, hora))
        if chegou:
            self.bd.execute("INSERT INTO platform.held_notices VALUES ('t', ?, 'dono', 'guardado', '', 0, ?)", (evento, hora))

    def volta_do_lote(self) -> None:
        """A `platform.confirmador_do_dono` da 0127."""
        self.bd.execute("UPDATE platform.payment_confirmers SET papel = 'funcionario', ativo = 0 WHERE papel = 'dono' "
                        "AND contact_id NOT IN (SELECT contact_id FROM platform.contacts WHERE papel = 'dono')")
        self.bd.execute("INSERT INTO platform.payment_confirmers SELECT 't', contact_id, 'dono', 1 FROM platform.contacts "
                        "WHERE papel = 'dono' ON CONFLICT (contact_id) DO UPDATE SET papel = 'dono', ativo = 1 "
                        "WHERE platform.payment_confirmers.papel <> 'dono'".replace("platform.payment_confirmers.papel", "papel"))

    def sql(self, texto: str) -> list[list[str]]:
        rotulo = re.search(r"/\*q:(\w+)\*/", texto).group(1)
        if self.recusa.get(rotulo):
            self.recusa[rotulo] -= 1
            raise Falhou(f"a base recusou {rotulo}")
        if rotulo == "recusar_o_que_espera":
            # O SQL corre de verdade no G1; aqui ve-se quem recusa, e quando.
            self.recusadas += [self.quem()[2][0]] * self.por_confirmar
            quantas, self.por_confirmar = self.por_confirmar, 0
            return [["t"]] * quantas
        texto = texto.replace("::text", "")
        if "BEGIN;" in texto:
            self.bd.executescript(texto.replace("platform.confirmador_do_dono()", "confirmador_do_dono()"))
            if "platform.confirmador_do_dono()" in texto:
                self.volta_do_lote()
            return []
        return [[str(v) for v in linha] for linha in self.bd.execute(texto).fetchall()]

    def quem(self) -> tuple:
        """O dono pelos tres sitios, que o `dono_da_loja` do guiao tem de ver iguais."""
        return tuple(
            tuple(l[0] for l in self.bd.execute(q)) for q in (
                "SELECT contact_id FROM platform.contacts WHERE papel = 'dono'",
                "SELECT owner_contact_id FROM platform.tenants",
                "SELECT contact_id FROM platform.payment_confirmers WHERE papel = 'dono' AND ativo"))

    def avisos(self) -> dict:
        return dict(self.bd.execute("SELECT event_id, estado FROM platform.held_notices").fetchall())

    def esperar(self, condicao, _segundos=0):
        """O tempo que passa entrega o que estava a caminho, se for para chegar."""
        if not condicao() and self.avisos_ate:
            for (evento,) in self.bd.execute("SELECT event_id FROM platform.events_outbox WHERE event_id NOT IN "
                                             "(SELECT event_id FROM platform.held_notices)").fetchall():
                self.bd.execute("INSERT INTO platform.held_notices VALUES ('t', ?, 'dono', 'guardado', '', 0, ?)", (evento, self.hora))
        return condicao()

    def kubectl(self, *args, entrada=None, tempo=None):
        if self.kubectl_recusa:
            self.kubectl_recusa -= 1
            return subprocess.CompletedProcess(args, 1, "", "")
        assert args[:2] == ("-n", "kamba-staging"), args
        if args[2] == "get":
            assert args[3:5] == ("configmap", "kamba-dono-desviado"), args
            return subprocess.CompletedProcess(args, 0, "" if self.registo is None else json.dumps({"data": self.registo}), "")
        assert args[2:4] == ("apply", "--server-side"), args
        objecto = json.loads(entrada)
        assert (objecto["kind"], objecto["metadata"]["name"]) == ("ConfigMap", "kamba-dono-desviado")
        assert all(isinstance(v, str) for v in objecto["data"].values()), "um ConfigMap so leva texto"
        self.registo = objecto["data"]
        return subprocess.CompletedProcess(args, 0, "", "")

    def espaco(self) -> dict:
        """Um processo novo sobre a mesma loja."""
        base = self

        class Cliente:
            def __init__(self) -> None:
                self.contacto = ""
                base.clientes.append(self)

            def consentir(self, _texto: str) -> None:
                if base.recusa.get("consentir"):
                    raise Falhou("sem resposta")
                self.contacto = f"ficticio{base.bd.execute('SELECT count(*) FROM platform.contacts').fetchone()[0]}"
                base.bd.execute("INSERT INTO platform.contacts VALUES ('t', ?, 'cliente')", (self.contacto,))

        espaco = {"json": json, "time": mock.Mock(), "TENANT": "t", "ESPEC": {"tenant": "t"}, "ESPACO": "kamba-staging", "kubectl": self.kubectl,
                  "Falhou": Falhou, "Cliente": Cliente, "clientes": self.clientes,
                  "sql": self.sql, "um": lambda t: (self.sql(t) or [[""]])[0][0], "esperar": self.esperar,
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok))}
        with mock.patch.dict("os.environ", {"HOME": self.pasta}):
            exec(jornada.A_REPOR + jornada.DESVIO, espaco)  # noqa: S102 - o guiao e nosso
        return espaco


VERDADEIRO = (("verdadeiro",),) * 3


class TestDesvio(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.base = Base(pasta.name)
        self.espaco = self.base.espaco()

    def reposto(self) -> None:
        self.assertEqual(self.base.quem(), VERDADEIRO)
        self.assertFalse(self.base.registo)
        self.assertEqual(list(Path(self.base.pasta).iterdir()), [])

    def morrer_a_meio(self) -> None:
        """O processo desaparece com o papel desviado: nada do que esta no `__exit__` corre."""
        self.espaco["dono_desviado"]().__enter__()
        self.base.volta_do_lote()
        self.espaco = self.base.espaco()

    def test_durante_a_compra_o_dono_e_o_ficticio_e_depois_volta(self) -> None:
        with self.espaco["dono_desviado"]():
            self.assertEqual(self.base.quem(), (("ficticio2",),) * 3)
            self.base.volta_do_lote()
            self.base.aviso("compra")
        self.reposto()
        self.assertEqual(self.base.avisos(), {"antigo": "guardado", "compra": "calado"})
        self.assertEqual((self.espaco["POR_REPOR"], self.base.clientes), ([], []))
        self.assertTrue(all(self.base.emitidos.values()), self.base.emitidos)

    def test_volta_quando_a_medicao_falha_ou_e_interrompida(self) -> None:
        for erro in (Falhou, KeyboardInterrupt, BrokenPipeError):
            with self.subTest(erro=erro.__name__):
                with self.assertRaises(erro), self.espaco["dono_desviado"]():
                    raise erro("a meio")
                self.reposto()

    def test_um_aviso_a_caminho_espera_se_e_cala_se(self) -> None:
        self.base.avisos_ate = 1
        with self.espaco["dono_desviado"]():
            self.base.aviso("a caminho", chegou=False)
        self.reposto()
        self.assertEqual(self.base.avisos()["a caminho"], "calado")

    def test_um_aviso_que_nao_chega_reprova_e_para_o_lote(self) -> None:
        with self.assertRaisesRegex(Falhou, "1 aviso"), self.espaco["dono_desviado"]():
            self.base.aviso("perdido", chegou=False)
        self.reposto()
        self.assertEqual(self.espaco["POR_REPOR"], ["Falhou"])

    def test_so_se_enviou_um_aviso_ja_enviado_fica_como_esta(self) -> None:
        with self.espaco["dono_desviado"]():
            self.base.aviso("compra")
            self.base.bd.execute("UPDATE platform.held_notices SET estado = 'enviado' WHERE event_id = 'compra'")
        self.assertEqual(self.base.avisos()["compra"], "enviado")

    def test_o_ficticio_recusa_o_que_ficou_por_confirmar_antes_de_devolver_o_papel(self) -> None:
        with self.espaco["dono_desviado"]():
            self.base.por_confirmar = 2
        self.assertEqual(self.base.recusadas, ["ficticio2"] * 2)
        self.reposto()

    def test_uma_recusa_que_falha_reprova_e_devolve_o_papel_na_mesma(self) -> None:
        with self.assertRaises(Falhou), self.espaco["dono_desviado"]():
            self.base.aviso("compra")
            self.base.recusa["recusar_o_que_espera"] = 1
        self.assertEqual(self.base.avisos()["compra"], "calado")
        self.reposto()

    def test_volta_quando_os_avisos_nao_se_calam(self) -> None:
        with self.assertRaises(Falhou), self.espaco["dono_desviado"]():
            self.base.recusa["calar_o_dono"] = 1
        self.reposto()
        self.assertEqual(self.espaco["POR_REPOR"], ["Falhou"])

    def test_insiste_quando_a_base_recusa_a_reposicao(self) -> None:
        with self.espaco["dono_desviado"]():
            self.base.recusa["passar"] = 3
        self.reposto()

    def test_a_base_que_nunca_aceita_deixa_o_registo_e_a_seguinte_repoe(self) -> None:
        with self.assertRaisesRegex(Falhou, "a medicao seguinte"), self.espaco["dono_desviado"]():
            self.base.recusa["passar"] = 6
        self.assertNotEqual(self.base.quem(), VERDADEIRO)
        self.assertEqual(self.espaco["POR_REPOR"], ["Falhou"])
        self.base.espaco()["recuperar_o_dono"]()
        self.reposto()

    def test_uma_falha_a_entrada_devolve_o_papel(self) -> None:
        with mock.patch.object(self.base, "volta_do_lote"), self.assertRaisesRegex(Falhou, "nao passou"):
            with self.espaco["dono_desviado"]():
                self.fail("mediu")
        self.assertEqual(self.base.quem(), VERDADEIRO)

    def test_sem_ficticio_nao_se_mexe_no_dono(self) -> None:
        self.base.recusa["consentir"] = 1
        with self.assertRaises(Falhou), self.espaco["dono_desviado"]():
            self.fail("mediu")
        self.reposto()

    def test_um_processo_que_morreu_e_reposto_pela_medicao_seguinte(self) -> None:
        self.morrer_a_meio()
        self.base.aviso("do morto")
        with self.espaco["dono_desviado"]():
            self.assertEqual(self.base.avisos()["do morto"], "calado")
            self.assertEqual(self.base.quem(), (("ficticio3",),) * 3)
        self.reposto()

    def test_um_desvio_que_ficou_no_ficheiro_antigo_repoe_se(self) -> None:
        """Uma medicao de antes do KAM-608 que morreu a meio deixou o registo no no, e nao no cluster."""
        self.morrer_a_meio()
        registo, self.base.registo = self.base.registo, None
        (Path(self.base.pasta) / ".kamba-dono-desviado-t.json").write_text(json.dumps(registo), encoding="utf-8")
        self.base.espaco()["recuperar_o_dono"]()
        self.reposto()

    def test_sem_ler_ou_sem_escrever_o_registo_nao_se_desvia(self) -> None:
        for recusas in (1, 2):
            with self.subTest(recusas=recusas):
                original = self.base.kubectl
                pedidos: list[str] = []

                def kubectl(*args, **kw):
                    pedidos.append(args[2])
                    # A leitura, ou so a escrita.
                    self.base.kubectl_recusa = int(recusas == 1 or args[2] == "apply")
                    return original(*args, **kw)

                self.espaco["kubectl"] = kubectl
                with self.assertRaises(Falhou), self.espaco["dono_desviado"]():
                    self.fail("mediu")
                self.assertEqual(pedidos, ["get"] if recusas == 1 else ["get"] + ["apply"] * 3)

                self.reposto()

    def test_uma_recusa_do_cluster_ao_esquecer_nao_salta_o_resto_da_reposicao(self) -> None:
        self.espaco["registar_o_desvio"]("v", 1)
        self.base.kubectl_recusa = 2
        self.espaco["esquecer_o_desvio"]()
        self.assertIsNone(self.espaco["desvio_por_repor"]())

    def test_a_recuperacao_nao_devolve_o_papel_com_avisos_a_caminho(self) -> None:
        self.morrer_a_meio()
        self.base.aviso("do morto", chegou=False)
        with self.assertRaisesRegex(Falhou, "interrompida"):
            self.espaco["recuperar_o_dono"]()
        self.assertNotEqual(self.base.quem(), VERDADEIRO)

    def test_sem_um_so_dono_nos_tres_sitios_recusa_sem_mexer(self) -> None:
        self.base.bd.execute("UPDATE platform.payment_confirmers SET ativo = 0")
        with self.assertRaisesRegex(Falhou, "a quem o devolver"), self.espaco["dono_desviado"]():
            self.fail("mediu")
        self.assertEqual(self.base.quem()[:2], VERDADEIRO[:2])

    def test_quem_precisa_do_dono_verdadeiro_repoe_o_antes_de_comecar(self) -> None:
        for texto in (numerario.guiao("staging", ["k"], CONFIGURACAO, "preparar"), segunda_pessoa.MEDICAO, avisos_ao_dono.MEDICAO,
                      avisos_por_sms.MEDICAO):
            self.assertIn("    recuperar_o_dono()\n", texto)

    def test_os_tipos_sao_os_do_agr(self) -> None:
        agr = (RAIZ / "services/agr/src/kamba_agr/eventos/handlers.py").read_text(encoding="utf-8")
        espaco = self.espaco
        lidos = re.search(r"^TIPOS_PARA_O_DONO: Final = \(([^)]+)\)", agr, re.M).group(1)
        self.assertEqual(tuple(re.findall(r'"([\w.]+)"', lidos)), espaco["AVISAM_O_DONO"])

    def test_cada_medicao_desvia_ou_diz_porque_nao(self) -> None:
        medicoes = {f.stem: f.read_text(encoding="utf-8") for f in AQUI.glob("*.py") if "LACO_DO_G2, " in f.read_text(encoding="utf-8")}
        self.assertGreater(len(medicoes), 20)
        inteiras = {n for n, t in medicoes.items() if re.search(r'LACO_DO_G2, "    with dono_desviado\(\):', t)}
        self.assertEqual(set(medicoes) - inteiras, set(NAO_DESVIAM))
        for nome in ("segunda_pessoa", "numerario", "resposta_no_painel", "assistente_no_painel", "aprovacao_do_dono", "avisos_da_meta"):
            self.assertRegex(medicoes[nome], r"with dono_desviado\(\)( as \w+)?:")


if __name__ == "__main__":
    unittest.main()
