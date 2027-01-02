"""Uma decisao da pagina dos gestores faz o que a consola faz, e so com o que se assinou (KAM-654).

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import io
import json
import re
import threading
import time
import uuid
from pathlib import Path

import assinaturas
import bootstrap
import ligacao
import pg8000.dbapi
from tests.assinar import MOTIVO, PAGINA, Chave, NaPagina, limpar_assinaturas, numero, so_as_sementes
from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, alembic, alembic_ok, sqlstate
from tests.portao import bg, na_consola
from tests_pagamentos import test_retidos as retidos
from tests_pagamentos import test_uma_pessoa_decide_a_loja_por_nascer as por_nascer
from tests_pagamentos import test_uma_pessoa_decide_o_nome as nomes
from tests_pagamentos import test_uma_pessoa_decide_o_recurso as recursos
from tests_pagamentos import test_uma_pessoa_responde_aos_casos as casos
from tests_pagamentos import test_uma_pessoa_ve_a_anomalia as anomalias

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_decisoes_dos_gestores.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)


class _DosDoisLados(NaPagina):
    def igual(self, lista: str, resposta: str, semear, desfecho: str) -> None:
        """Dois casos iguais, um por cada lado: o mesmo texto e as mesmas linhas de auditoria."""
        (uma, a), (outra, b) = semear(), semear()
        alvo = uma if resposta == "parar" else a
        codigo, texto = na_consola("ana", *(["casos"] if lista == "casos" else []), f"{resposta} {alvo}", MOTIVO)
        self.assertEqual(codigo, 0, texto)
        self.assertIn(bg.DESFECHOS[desfecho][:30], texto)
        self.assertEqual(self.na_pagina(lista, b, resposta), desfecho)
        self.assertEqual(self.rasto(outra), self.rasto(uma))
        self.assertGreater(len(self.rasto(outra)), 0)
        if resposta != "parar":
            self.assertNotIn(b, na_consola("ana", lista)[1], "o que se decide na pagina ve-se na consola")


class TestOsCasos(_DosDoisLados, so_as_sementes(casos.TestResponderAosCasos)):
    def conta(self) -> tuple[str, str]:
        loja = self.loja()
        return loja, self.mudanca(loja, 2, fonte="conta")

    def test_cada_resposta_deixa_a_linha_da_consola(self) -> None:
        def preso() -> tuple[str, str]:
            loja, _reg, caso = self.preso()
            return loja, caso

        def teste() -> tuple[str, str]:
            loja = self.loja()
            return loja, self.caso(loja, "es_falhado", "smoke:sem_resposta", registo_=self.registo(loja))
        for resposta, semear, desfecho in (
            ("soltar-numero", preso, "numero_solto"), ("visto", teste, "caso_visto"),
            ("suspender-loja", self.conta, "loja_a_suspender"), ("nao-suspender", self.conta, "conta_aceite"),
            ("parar", self.conta, "loja_suspensa"),
        ):
            with self.subTest(resposta=resposta):
                self.igual("casos", resposta, semear, desfecho)

    def test_manter_preso_continua_na_lista(self) -> None:
        _loja, _reg, caso = self.preso()
        self.assertEqual(self.na_pagina("casos", caso, "manter-numero"), "numero_mantido_preso")
        self.assertIn("continua preso", na_consola("ana", "casos")[1])
        self.assertEqual(self.na_pagina("casos", caso, "soltar-numero", pessoa="rui"), "numero_solto")

    def test_as_mudancas_da_conta_aceitam_se_todas_ou_nenhuma(self) -> None:
        loja = self.loja()
        todos = [self.mudanca(loja, dias, fonte="conta") for dias in (9, 5, 2)]
        antes = self.pedido("casos", todos[1], "nao-suspender")
        novo = self.mudanca(loja, 1, fonte="nif")
        self.assertEqual(self.decide(*self.chave.assinar(antes)), "caso_mudou")
        certo = self.pedido("casos", todos[1], "nao-suspender")
        self.assertEqual([self.estado(c)[0] for c in (*todos, novo)], ["aberto"] * 4)
        self.assertEqual(self.decide(*self.chave.assinar(certo)), "conta_aceite")
        self.assertEqual([self.estado(c)[2] for c in (*todos, novo)], [["primeira:aprovar"]] * 4)
        self.assertEqual(len(self.rasto(loja)), 4)

    def test_a_consola_a_responder_a_meio_deixa_as_outras_por_responder(self) -> None:
        """A segunda mudanca decide-se na consola depois de a pagina ler a lista: a pagina espera por ela, e desfaz a primeira."""
        loja = self.loja()
        primeira, segunda = (self.mudanca(loja, dias, fonte="conta") for dias in (5, 2))
        self.semente.execute("SELECT platform.gestao_com_vista('casos')")
        ordem = [l["id"] for l in self.semente.fetchone()[0] if l["id"] in (primeira, segunda)]
        pedido = self.pedido("casos", ordem[0], "nao-suspender")
        [versao] = [l["versao"] for l in self._lidos() if l["id"] == ordem[1]]
        consola = ligacao.ligar("admin")
        self.addCleanup(consola.close)
        c = consola.cursor()
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
        c.execute("SELECT platform.revisao_caso_responder(%s, 'nao_suspender', %s, 'rui', %s)", (ordem[1], MOTIVO, versao))
        self.assertEqual(c.fetchone()[0], "conta_aceite")
        dito: list[str] = []
        pagina = threading.Thread(target=lambda: dito.append(self.decide(*self.chave.assinar(pedido))))
        pagina.start()
        self._esperar_por_um_trinco()
        consola.commit()
        pagina.join(20)
        self.assertEqual(dito, ["caso_ja_respondido"])
        self.assertEqual(self.estado(ordem[0])[0], "aberto")

    def _lidos(self) -> list[dict]:
        self.semente.execute("SELECT platform.gestao_com_vista('casos')")
        return self.semente.fetchone()[0]

    def _esperar_por_um_trinco(self) -> None:
        for _ in range(100):
            self.semente.execute("SELECT count(*) FROM pg_stat_activity WHERE usename = %s AND wait_event_type = 'Lock'", (bootstrap.PAPEL_DO_PORTEIRO,))
            if self.semente.fetchone()[0]:
                return
            time.sleep(0.05)
        self.fail("a pagina nao esperou pela consola")

    def test_mudar_o_que_a_pessoa_leu_recusa_a_resposta(self) -> None:
        loja, caso = self.conta()
        conta = self.criar_conta(loja, provider="manual")
        # Um IBAN deixado ca recusa a descida da `0143` aos outros ensaios.
        self.addCleanup(self.semente.execute, "UPDATE platform.payment_accounts SET banco = NULL, titular = NULL, iban = NULL WHERE id = %s", (conta,))
        for que, sql in (
            ("a conta de agora", "UPDATE platform.payment_accounts SET banco = 'BIC', titular = 'Loja X', iban = '%s' WHERE id = '%s'" % (casos.IBANS[0], conta)),
            ("o NIF", f"UPDATE platform.tenants SET nif = '{uuid.uuid4().int % 10**10:010d}' WHERE id = '{loja}'"),
            ("o que o caso junta", f"UPDATE platform.review_case SET motivo_interno = 'outro' WHERE id = '{caso}'"),
        ):
            pedido = self.pedido("casos", caso, "suspender-loja")
            self.semente.execute(sql)
            with self.subTest(que=que):
                self.assertEqual(self.decide(*self.chave.assinar(pedido)), "caso_mudou")
                self.assertEqual(self.estado(caso)[0], "aberto")
        # As idades e o que se vendeu entretanto nao contam.
        pedido = self.pedido("casos", caso, "suspender-loja")
        self.semente.execute("UPDATE platform.review_case SET criado_at = criado_at - interval '1 hour' WHERE id = %s", (caso,))
        self.assertEqual(self.decide(*self.chave.assinar(pedido)), "loja_a_suspender")

    def test_so_suspender_e_parar_dispensam_as_verificacoes(self) -> None:
        _loja, caso = self.conta()
        with self.assertRaises(pg8000.dbapi.Error) as erro:
            self.na_pagina("casos", caso, "nao-suspender", verificado=False)
        self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)
        self.assertEqual(self.na_pagina("casos", caso, "parar", verificado=False), "loja_suspensa")
        self.assertEqual(self.na_pagina("casos", caso, "suspender-loja", verificado=False), "loja_a_suspender")

    def test_um_numero_serve_uma_vez_mesmo_quando_a_resposta_foi_uma_recusa(self) -> None:
        _loja, _reg, caso = self.preso("aprovado")
        assinado = self.chave.assinar(self.pedido("casos", caso, "soltar-numero"))
        self.assertEqual(self.decide(*assinado), "numero_fora_do_passo")
        self.semente.execute("ALTER TABLE platform.onboarding_case DISABLE TRIGGER USER")
        self.semente.execute("UPDATE platform.onboarding_case SET fase = 'aguarda_es' WHERE id = %s", (_reg,))
        self.semente.execute("ALTER TABLE platform.onboarding_case ENABLE TRIGGER USER")
        self.assertEqual(self.decide(*assinado), "assinatura_repetida")
        self.assertEqual(self.estado(caso)[0], "aberto")
        self.assertEqual(self.na_pagina("casos", caso, "soltar-numero"), "numero_solto")

    def test_o_que_se_executa_e_o_que_se_assinou(self) -> None:
        loja, caso = self.conta()
        _outra, alheio = self.conta()
        texto, *resto = self.chave.assinar(self.pedido("casos", caso, "nao-suspender"))
        certo = json.loads(texto)
        for campo, valor in (("caso", alheio), ("vista", "0" * 64), ("loja", str(uuid.uuid4())), ("valor_minor", 1), ("resposta", "suspender-loja"),
                             ("motivo", "outro motivo"), ("numero", "x" * 40), ("pessoa", "rui"), ("verificado", False)):
            with self.subTest(campo=campo), self.assertRaises(pg8000.dbapi.Error) as erro:
                self.decide(json.dumps({**certo, campo: valor}, ensure_ascii=False, separators=(",", ":")), *resto)
            self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)
        # Assinado de verdade, mas com a loja ou o valor de outro caso.
        for campo, valor in (("loja", str(uuid.uuid4())), ("valor_minor", 1), ("vista", "0" * 64), ("vista", None)):
            with self.subTest(assinado=campo):
                self.assertEqual(self.na_pagina("casos", caso, "nao-suspender", **{campo: valor}), "caso_mudou")
        self.assertEqual(self.na_pagina("casos", str(uuid.uuid4()), "visto"), "caso_fora_da_lista")
        self.assertEqual((self.estado(caso)[0], self.rasto(loja)), ("aberto", []))

    def test_o_que_fica_na_consola_recusa_se(self) -> None:
        _loja, caso = self.conta()
        for lista, resposta in (("paradas", "libertar"), ("casos", "retomar"), ("retidos", "levantar-suspensao"),
                                ("por-nascer", "desfazer-loja"), ("mortos", "descartar"), ("nomes", "visto"), ("casos", "recusar"), ("casos", None)):
            with self.subTest(resposta=resposta), self.assertRaises(pg8000.dbapi.Error) as erro:
                self.decide(*self.chave.assinar(self.pedido("casos", caso, resposta) if lista == "casos" else self.pedido("casos", caso, resposta).replace('"lista":"casos"', f'"lista":"{lista}"')))
            self.assertEqual(sqlstate(erro.exception), PRIVILEGIO_INSUFICIENTE)


class TestOsRetidos(_DosDoisLados, so_as_sementes(retidos.TestRecusar)):
    def test_recusar_deixa_a_linha_da_consola(self) -> None:
        self.confirmar(self.cursor, self.tenant)
        primeira = self.retida
        self.assertEqual(self.decidir("recusar", "ana", motivo=MOTIVO), 0)
        na_consola_ = self.rasto(self.tenant)
        self.declarar(self.cobranca, self.cliente, f"d:{uuid.uuid4().hex}")
        segunda = self.reter(self.dono)
        self.assertNotEqual(primeira, segunda)
        self.assertEqual(self.na_pagina("retidos", segunda, "recusar"), "recusado")
        self.assertEqual(self.rasto(self.tenant), na_consola_ * 2)
        self.assertFalse(self.na_lista(segunda))

    def test_outra_pessoa_a_libertar_entretanto_muda_o_caso(self) -> None:
        pedido = self.pedido("retidos", self.retida, "recusar")
        self.decidir("libertar", "rui")
        self.assertEqual(self.decide(*self.chave.assinar(pedido)), "caso_mudou")
        self.assertTrue(self.na_lista())

    def test_parar_as_confirmacoes_da_loja_nao_olha_ao_caso(self) -> None:
        pedido = self.pedido("retidos", self.retida, "parar", verificado=False)
        self.assertEqual(self.decidir("recusar", "rui"), 0)
        self.assertEqual(self.decide(*self.chave.assinar(pedido)), "loja_suspensa")
        self.assertEqual(self.na_pagina("retidos", self.retida, "parar", loja=self.tenant), "ja_suspensa")
        self.assertIn(self.tenant, na_consola("ana", "paradas")[1])


class TestOsNomes(_DosDoisLados, so_as_sementes(nomes.TestDecidirUmNome)):
    def test_aprovar_e_recusar(self) -> None:
        for i, (resposta, desfecho) in enumerate((("aprovar-nome", "nome_aprovado"), ("recusar-nome", "nome_recusado"))):
            self.assertEqual(self.na_pagina("nomes", self.nome(f"p{i}", f"Faca {i}"), resposta), desfecho)
        na_pagina_ = self.rasto(self.loja)
        for i, resposta in enumerate(("aprovar-nome", "recusar-nome")):
            self.assertEqual(na_consola("ana", f"{resposta} {self.nome(f'c{i}', f'Machado {i}')}", MOTIVO)[0], 0)
        self.assertEqual(self.rasto(self.loja), na_pagina_ * 2)


class TestOsRecursos(_DosDoisLados, so_as_sementes(recursos.TestDecidirUmRecurso)):
    def pedir(self) -> tuple[str, str]:
        return recursos.TestDecidirUmRecurso.pedido(self)  # type: ignore[arg-type]

    def test_limitar_e_nao_limitar(self) -> None:
        for resposta, desfecho in (("nao-limitar", "limitacao_levantada"), ("limitar", "limitacao_mantida")):
            with self.subTest(resposta=resposta):
                self.igual("limitacoes", resposta, self.pedir, desfecho)

    def test_o_tempo_a_passar_nao_muda_o_que_se_leu(self) -> None:
        pedido = self.pedido("limitacoes", self.pedir()[1], "nao-limitar")
        time.sleep(1.1)
        self.assertEqual(self.decide(*self.chave.assinar(pedido)), "limitacao_levantada")


class TestAsAnomalias(_DosDoisLados, so_as_sementes(anomalias.TestVerUmaAnomalia)):
    def test_dizer_que_viu(self) -> None:
        def semear() -> tuple[str, str]:
            loja = self.criar_tenant()
            return loja, self.anomalia(loja, "pagamento_orfao", 3)
        self.igual("anomalias", "anomalia-vista", semear, "anomalia_vista")
        # As idades dela mudam a cada segundo, e nao contam.
        pedido = self.pedido("anomalias", semear()[1], "anomalia-vista")
        time.sleep(1.1)
        self.assertEqual(self.decide(*self.chave.assinar(pedido)), "anomalia_vista")


class TestPorNascer(_DosDoisLados, so_as_sementes(por_nascer.TestDecidirUmaLojaPorNascer)):
    def test_repetir(self) -> None:
        def semear() -> tuple[str, str]:
            loja, _registo, caso = self.parada()
            return loja, caso
        self.igual("por-nascer", "repetir-loja", semear, "loja_a_repetir")


class TestAsAssinaturas(NaPagina, so_as_sementes(casos.TestResponderAosCasos)):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self._limpar_a_cadeia)
        self.semente.execute("SELECT last_hash FROM platform.audit_heads WHERE tenant_id IS NULL")
        self._cabeca = (self.semente.fetchone() or [None])[0]
        self.pessoa = f"ensaio-{uuid.uuid4().hex[:8]}"

    def _limpar_a_cadeia(self) -> None:
        from tests.test_breakglass import CHAVE_DA_PLATAFORMA, _desligar, _religar
        _desligar(self.semente)
        self.semente.execute("DELETE FROM platform.audit_log WHERE actor_id = %s", (self.pessoa,))
        _religar(self.semente)
        if self._cabeca is None:
            self.semente.execute("DELETE FROM platform.audit_heads WHERE chave = %s::uuid", (CHAVE_DA_PLATAFORMA,))
        else:
            self.semente.execute("UPDATE platform.audit_heads SET last_hash = %s WHERE chave = %s::uuid", (self._cabeca, CHAVE_DA_PLATAFORMA))

    def _uma(self) -> str:
        caso = self.caso(self.loja(), "trust", casos.CONTA)
        self.assertEqual(self.na_pagina("casos", caso, "suspender-loja", pessoa=self.pessoa), "loja_a_suspender")
        return caso

    def _encadear(self) -> None:
        lote = ligacao.ligar("batch")
        self.addCleanup(lote.close)
        lote.cursor().execute("SELECT platform.gestao_leituras_encadear()")
        lote.commit()

    def _conferir(self, lista: str | None = None, pagina: str = PAGINA) -> tuple[int, str]:
        auditor = ligacao.ligar("audit")
        self.addCleanup(auditor.close)
        c = auditor.cursor()
        c.execute(assinaturas.LER, (1,))
        dito = io.StringIO()
        return assinaturas.conferir(c.fetchone()[0], pagina, assinaturas.ler_pessoas(lista if lista is not None else self.chave.linha(self.pessoa)), dito), dito.getvalue()

    def _mexer(self, sql: str) -> None:
        self.semente.execute("ALTER TABLE platform.gestao_assinaturas DISABLE TRIGGER USER")
        self.semente.execute(sql)
        self.semente.execute("ALTER TABLE platform.gestao_assinaturas ENABLE TRIGGER USER")

    def test_confere_se_mais_tarde_com_a_lista_e_a_auditoria(self) -> None:
        caso = self._uma()
        self.assertEqual(self._conferir()[0], 0)
        self.assertIn("a caminho", self._conferir()[1])
        self._encadear()
        mas, dito = self._conferir()
        self.assertEqual((mas, "a caminho" in dito, caso in dito), (0, False, True), dito)
        for que, lista, pagina in (("esta chave e desta pessoa", "", PAGINA), ("esta chave e desta pessoa", self.chave.linha("rui"), PAGINA), ("noutra pagina", None, "https://outra.test:8443")):
            with self.subTest(que=que):
                mas, dito = self._conferir(lista, pagina)
                self.assertEqual((mas, que in dito), (1, True), dito)

    def test_uma_linha_mexida_ou_apagada_ve_se(self) -> None:
        self._uma()
        self._encadear()
        outra = Chave()
        for que, mexer, repor in (
            ("foi mudada depois", "desfecho = 'conta_aceite'", "desfecho = 'loja_a_suspender'"),
            ("nao assinou este texto", "pedido = replace(pedido, 'falei', 'calei')", "pedido = replace(pedido, 'calei', 'falei')"),
            ("a assinatura nao confere", "assinatura = set_byte(assinatura, 20, get_byte(assinatura, 20) # 1)", "assinatura = set_byte(assinatura, 20, get_byte(assinatura, 20) # 1)"),
            ("esta chave e desta pessoa", f"chave_publica = '\\x{outra.publica.hex()}'", f"chave_publica = '\\x{self.chave.publica.hex()}'"),
        ):
            with self.subTest(que=que):
                self._mexer(f"UPDATE platform.gestao_assinaturas SET {mexer}")
                mas, dito = self._conferir()
                self.assertEqual((mas, que in dito), (1, True), dito)
                self._mexer(f"UPDATE platform.gestao_assinaturas SET {repor}")
                self.assertEqual(self._conferir()[0], 0)
        self._mexer("DELETE FROM platform.gestao_assinaturas")
        mas, dito = self._conferir()
        self.assertEqual((mas, "desapareceu daqui" in dito), (1, True), dito)

    def test_uma_chave_inventada_por_quem_tome_o_porteiro_nao_confere(self) -> None:
        caso = self.caso(self.loja(), "trust", casos.CONTA)
        self.assertEqual(self.decide(*Chave().assinar(self.pedido("casos", caso, "suspender-loja", pessoa=self.pessoa))), "loja_a_suspender")
        self._encadear()
        mas, dito = self._conferir()
        self.assertEqual((mas, "esta chave e desta pessoa" in dito), (1, True), dito)

    def test_uma_assinatura_guardada_para_mais_tarde_nao_confere(self) -> None:
        for ha_s in (3600, -3600):
            caso = self.caso(self.loja(), "trust", casos.CONTA)
            self.decide(*self.chave.assinar(self.pedido("casos", caso, "suspender-loja", pessoa=self.pessoa, numero=numero(ha_s))))
        mas, dito = self._conferir()
        self.assertEqual((mas, dito.count("hora em que se assinou")), (2, 2), dito)

    def test_uma_chave_que_se_copia_ou_sem_pessoa_nao_confere(self) -> None:
        for marcas in (1, 4, 5 | 8, 5 | 16):
            caso = self.caso(self.loja(), "trust", casos.CONTA)
            self.decide(*self.chave.assinar(self.pedido("casos", caso, "suspender-loja", pessoa=self.pessoa), marcas=marcas))
        mas, dito = self._conferir()
        self.assertEqual((mas, dito.count("a chave copia-se")), (4, 4), dito)

    def test_a_tabela_so_cresce_e_ninguem_lhe_chega(self) -> None:
        self._uma()
        for sql in ("UPDATE platform.gestao_assinaturas SET desfecho = 'x'", "DELETE FROM platform.gestao_assinaturas",
                    "TRUNCATE platform.gestao_assinaturas"):
            with self.subTest(sql=sql), self.assertRaises(pg8000.dbapi.Error) as erro:
                self.semente.execute(sql)
            self.assertEqual(sqlstate(erro.exception), "23000")
        self.semente.execute("SELECT r.rolname FROM pg_roles r WHERE r.rolname LIKE 'kamba%%' AND r.rolname NOT IN ('kamba_migrator') AND NOT r.rolsuper "
                             "AND (has_any_column_privilege(r.oid, 'platform.gestao_assinaturas', 'SELECT, INSERT, UPDATE') "
                             "OR has_table_privilege(r.oid, 'platform.gestao_assinaturas', 'DELETE, TRUNCATE'))")
        self.assertEqual(self.semente.fetchall(), ())

    def test_cada_papel_so_executa_o_que_lhe_cabe(self) -> None:
        self.semente.execute(
            "SELECT r.rolname, array_agg(p.proname::text ORDER BY p.proname) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "CROSS JOIN pg_roles r WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'public') "
            "AND r.rolname = ANY(%s) AND has_schema_privilege(r.oid, n.oid, 'USAGE') AND has_function_privilege(r.oid, p.oid, 'EXECUTE') GROUP BY 1",
            (list(bootstrap.PAPEIS_DA_GESTAO),))
        self.assertEqual({r: list(f) for r, f in self.semente.fetchall()}, {
            "kamba_gestao": ["gestao_entrada_registar", "gestao_leitura_abrir", "gestao_leitura_linhas"],
            "kamba_gestao_porteiro": ["gestao_decidir"]})
        self.semente.execute("SELECT count(*) FROM pg_proc p WHERE p.pronamespace = 'pg_catalog'::regnamespace AND p.proname ~ '^pg_(try_)?advisory' "
                             "AND has_function_privilege('kamba_gestao_porteiro', p.oid, 'EXECUTE')")
        self.assertEqual(self.semente.fetchone()[0], 0)

    def test_a_pagina_nao_decide_nem_finge_uma_assinatura(self) -> None:
        from tests.test_leituras_dos_gestores import _ligar_da_pagina
        pagina = _ligar_da_pagina(self)
        caso = self.caso(self.loja(), "trust", casos.CONTA)
        for sql, argumentos, estado in (
            ("SELECT platform.gestao_decidir(%s, %s, %s, %s, %s, %s)", self.chave.assinar(self.pedido("casos", caso, "suspender-loja")), PRIVILEGIO_INSUFICIENTE),
            ("SELECT platform.revisao_caso_responder(%s, 'suspender', 'x', 'ana', 'x')", (caso,), PRIVILEGIO_INSUFICIENTE),
            ("SELECT platform.gestao_assinaturas_ler(now())", (), PRIVILEGIO_INSUFICIENTE),
            ("SELECT platform.gestao_entrada_registar('assinou', 'ana', %s)", ("0" * 32,), VIOLACAO_DE_CHECK),
        ):
            with self.subTest(sql=sql), self.assertRaises(pg8000.dbapi.Error) as erro:
                pagina.cursor().execute(sql, argumentos)
            pagina.rollback()
            self.assertEqual(sqlstate(erro.exception), estado)

    def test_todos_os_desfechos_tem_texto_na_consola_ou_sao_da_pagina(self) -> None:
        self.semente.execute("SELECT prosrc FROM pg_proc WHERE proname = 'gestao_decidir'")
        corpo = self.semente.fetchone()[0]
        proprios = set(re.findall(r"(?:RETURN|v_desfecho :=) '([a-z_]+)'", corpo))
        self.assertEqual(proprios, {"assinatura_repetida", "caso_fora_da_lista", "caso_mudou", "valor_diferente", "documento_desconhecido",
                                    "mensalidade_aviso_desconhecido"})
        # E a pagina diz em portugues tudo o que a base lhe pode responder.
        self.semente.execute("SELECT string_agg(prosrc, ' ') FROM pg_proc WHERE proname = ANY(%s)", (
            ["retido_decidir", "confirmacoes_suspender", "confirmacoes_levantar", "anomalia_marcar_vista", "revisao_limitacao_decidir", "revisao_nome_decidir",
             "revisao_saga_decidir", "revisao_caso_responder", "revisao_documentos_abrir", "revisao_documentos_decidir",
             "mensalidade_aprovar", "mensalidade_nao_encontrada", "mensalidade_avisado"],))
        da_base = set(re.findall(r"'([a-z_]+)'", self.semente.fetchone()[0])) & set(bg.DESFECHOS)
        so_na_consola = {
            # Desfazer uma loja e parar uma so pessoa.
            "loja_a_desfazer", "pessoa_suspensa", "pessoa_desconhecida",
            # Uma especie de caso com o mesmo nome de um desfecho.
            "conta_confirmada"}
        textos = (Path(__file__).resolve().parents[2] / "services/onboarding-web/src/gestao/decisoes.ts").read_text(encoding="utf-8")
        da_pagina = set(re.findall(r"^  ([a-z_]+): (?:nada\(|\{ como)", textos, re.M))
        self.assertEqual(da_base - so_na_consola | proprios, da_pagina)

    def test_a_descida_recusa_se_com_decisoes_e_volta_sem_elas(self) -> None:
        self._uma()
        self.addCleanup(alembic_ok, "upgrade", "head")
        desceu = alembic("downgrade", ANTES)
        self.assertNotEqual(desceu.returncode, 0)
        self.assertIn("descer apagava a prova", desceu.stdout + desceu.stderr)
        limpar_assinaturas(self.semente)
        alembic_ok("downgrade", ANTES)
        self.semente.execute("SELECT to_regclass('platform.gestao_assinaturas'), to_regproc('platform.gestao_decidir'), "
                             "strpos(pg_get_functiondef('platform.gestao_leitura_linhas(text, uuid)'::regprocedure), 'gestao_com_vista'), "
                             "strpos(pg_get_functiondef('platform.gestao_entrada_registar(text, text, text)'::regprocedure), 'assinou')")
        self.assertEqual(tuple(self.semente.fetchone()), (None, None, 0, 0))


del _DosDoisLados
