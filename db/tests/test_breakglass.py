"""O acesso de excepcao a um host no `audit_log` (KAM-259, KAM-263 e KAM-308; revisoes `0093` e `0099`).

Cinco coisas, contra um PostgreSQL real:

* **a porta** — o `kamba_breakglass` escreve as duas accoes de *break-glass*
  pela `breakglass_registar`, na cadeia de plataforma, e nada mais: nem outra
  accao, nem `INSERT` directo, nem leitura; e ninguem mais executa a porta;
* **o portao** — o `sessao` de `infra/modules/host-base/kamba_breakglass.py`,
  ligado a base com o papel verdadeiro: a linha de abertura esta confirmada
  **antes** de a *shell* abrir, e sem ela a *shell* nunca abre (falha fechada);
* **o encadeamento** — as duas linhas da sessao ficam elos da cadeia de
  plataforma como as outras, recalculados em Python;
* **as accoes por perfil** (KAM-263) — cada accao de uma sessao aberta escreve
  `breakglass.action` antes de correr, com o actor da sessao, e sem a linha nao
  corre; uma accao fora do perfil, um servico fora da lista e uma chave de
  revisao em `prod` recusam-se sem escrever nada. A entrada num contentor
  corre-se de verdade contra o contentor da base do ensaio. O fecho de uma
  sessao de revisao reinicia cada servico em que ela entrou, com a sua linha
  antes e sem a linha sem o reinicio (decisao do fundador de 2026-12-05);
* **a reserva e o registo local** (KAM-308) — o `kamba_breakglass` liga com as
  ligacoes dos servicos esgotadas, e um papel de servico nao; e o fecho que deixa
  servicos por reiniciar escreve-os no *journald* do host antes de sair, com 74
  se essa escrita falhar.

O portao confirma cada linha (e isso que o torna portao), pelo que estes
ensaios escrevem linhas confirmadas na cadeia de plataforma. Cada classe tira
as suas no fim e repoe a cabeca da cadeia que encontrou, pela forma do
`test_rotacao_de_chaves.py`.

O downgrade da `0093` e o da `0099` descem pelo `down_revision` lido do
ficheiro e nao exigem `em_head()` depois de recusar, pela licao do KAM-089.
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import bootstrap
import gate_bd
import ligacao
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    ComBase,
    alembic,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
    sqlstate,
)
from tests.portao import PORTAO, base_do_ensaio, bg
from tests.test_auditoria import ACCOES, CHAVE_DA_PLATAFORMA, _desligar, _religar, row_hash

RAIZ = Path(__file__).resolve().parents[2]
VERSOES = RAIZ / "db" / "migrations" / "versions"

#: A chave publica de ensaio (um par descartavel, gerado para este ensaio) e a
#: impressao que o `ssh-keygen -lf` lhe deu. O oraculo e o `ssh-keygen`, e nao
#: o codigo do portao: copiar a formula para aqui nao provava nada.
CHAVE_DE_ENSAIO = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMEzBWUe09ym3vyLX3dhSWmeb6eE8UtgunLtsIrgmF9y "
    "ensaio-kam-259"
)
IMPRESSAO_DE_ENSAIO = "SHA256:OmmXHchDo5AU/LdJfYTu56Ywd0O16y/MvtNjs3qrHvA"
#: Uma segunda chave publica de ensaio (KAM-263), de outro par descartavel, com
#: a impressao que o `ssh-keygen -lf` lhe deu.
CHAVE_DE_ENSAIO_2 = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGg7OWYiMRPBxgQ/68OUk8/Xfhw4Q5CLE/jVfKevuWhA "
    "ensaio-kam-263"
)
IMPRESSAO_DE_ENSAIO_2 = "SHA256:0K4CaFDug4O/H/mZWA9YfzAlYZizK4YgMMktrNU8FrM"


def _revisao(nome: str = "breakglass_auditado") -> tuple[str, str]:
    """`(revision, down_revision)` de uma revisao desta suite, lidos do ficheiro."""
    [ficheiro] = list(VERSOES.glob(f"*_{nome}.py"))
    texto = ficheiro.read_text(encoding="utf-8")
    revisao = re.search(r'^revision = "(\d{4})"$', texto, re.M)
    abaixo = re.search(r'^down_revision = "(\d{4})"$', texto, re.M)
    assert revisao and abaixo, "a revisao nao declara revision e down_revision"
    return revisao.group(1), abaixo.group(1)


def _sha(texto: str) -> bytes:
    return hashlib.sha256(texto.encode("utf-8")).digest()


def _actor() -> str:
    """Um actor so deste caso: e por ele que a limpeza encontra as linhas."""
    return f"SHA256:ensaio-{uuid.uuid4().hex}"


def _pedido(actor: str, **mudar) -> "bg.Pedido":
    campos = dict(
        actor=actor,
        ambiente="staging",
        host="kamba-staging-1",
        razao="revisao independente, area 6",
        prazo=datetime.now(timezone.utc) + timedelta(hours=1),
        sessao=uuid.uuid4().hex,
        perfil="operacao",
    )
    campos.update(mudar)
    return bg.Pedido(**campos)


#: As listas do host nos ensaios: as do `variables.tf`, em ponto pequeno.
LISTAS = bg.Listas(operacao=("gwy", "agr"), contentor=("gwy", "postgres"))


class _ComCadeiaDePlataforma(ComBase):
    """Guarda a cabeca da cadeia de plataforma e repoe-na no fim da classe."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._actores: list[str] = []
        conexao = ligacao.ligar("admin")
        try:
            cls._cabeca = cls._ler_cabeca(conexao.cursor())
        finally:
            conexao.close()

    @classmethod
    def tearDownClass(cls) -> None:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            _desligar(c)
            c.execute("DELETE FROM platform.audit_log WHERE actor_id = ANY(%s)", (cls._actores,))
            _religar(c)
            if cls._cabeca is None:
                c.execute(
                    "DELETE FROM platform.audit_heads WHERE chave = %s::uuid", (CHAVE_DA_PLATAFORMA,)
                )
            else:
                c.execute(
                    "UPDATE platform.audit_heads SET last_hash = %s WHERE chave = %s::uuid",
                    (cls._cabeca, CHAVE_DA_PLATAFORMA),
                )
            conexao.commit()
        finally:
            conexao.close()

    @staticmethod
    def _ler_cabeca(cursor):
        cursor.execute(
            "SELECT last_hash FROM platform.audit_heads WHERE chave = %s::uuid",
            (CHAVE_DA_PLATAFORMA,),
        )
        linha = cursor.fetchone()
        return None if linha is None else bytes(linha[0])

    def actor(self) -> str:
        actor = _actor()
        self._actores.append(actor)
        return actor

    def linhas_de(self, actor: str) -> list[tuple]:
        """As linhas confirmadas de um actor, lidas por uma ligacao **nova**."""
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute(
                "SELECT tenant_id, actor_type, actor_id, action, entity, entity_id, turn_id, "
                "       payload_hash, prev_hash, row_hash, criado_at, id "
                "  FROM platform.audit_log WHERE actor_id = %s ORDER BY id",
                (actor,),
            )
            return [tuple(linha) for linha in c.fetchall()]
        finally:
            conexao.close()

    def gravar(self):
        """O `Gravar` do portao sobre o papel verdadeiro."""
        return bg.gravar_por_ligacao(lambda: ligacao.ligar("breakglass"))

    def gravar_pelo_psql(self):
        """O `Gravar` do host: o `docker exec ... psql` no contentor da base."""
        return bg.gravar_pelo_psql(base_do_ensaio())


class TestAPorta(_ComCadeiaDePlataforma):
    """O que o `kamba_breakglass` pode, e o que mais ninguem pode."""

    def test_escreve_as_tres_accoes_na_cadeia_de_plataforma(self) -> None:
        actor = self.actor()
        gravar = self.gravar()
        gravar("breakglass.open", actor, "staging/kamba-staging-1", _sha("a"))
        gravar("breakglass.action", actor, "staging/kamba-staging-1", _sha("b"))
        gravar("breakglass.close", actor, "staging/kamba-staging-1", _sha("a"))
        self.assertEqual(
            [linha[:7] for linha in self.linhas_de(actor)],
            [
                (None, "staff", actor, "breakglass.open", "host", "staging/kamba-staging-1", None),
                (None, "staff", actor, "breakglass.action", "host", "staging/kamba-staging-1", None),
                (None, "staff", actor, "breakglass.close", "host", "staging/kamba-staging-1", None),
            ],
        )

    def test_recusa_qualquer_outra_accao(self) -> None:
        c = self.ligar("breakglass").cursor()
        for accao in ("batch.run", "price.update", "secret.revoke", "audit.read"):
            with self.subTest(accao=accao):
                self.assertErroSql(
                    VIOLACAO_DE_CHECK, c, bg.SQL_REGISTAR, (accao, "x", "staging/h", _sha("x"))
                )

    def test_nao_escreve_nem_le_a_tabela_directamente(self) -> None:
        c = self.ligar("breakglass").cursor()
        for instrucao in (
            "INSERT INTO platform.audit_log (tenant_id, actor_type, actor_id, action, entity, "
            "entity_id, turn_id, payload_hash) VALUES (NULL, 'staff', 'x', 'breakglass.open', "
            "'host', 'h', NULL, sha256('x'::bytea))",
            "SELECT count(*) FROM platform.audit_log",
            "SELECT count(*) FROM platform.audit_heads",
            "SELECT platform.audit_append(NULL, 'staff', 'x', 'breakglass.open', 'host', 'h', "
            "NULL, sha256('x'::bytea))",
        ):
            with self.subTest(instrucao=instrucao[:50]):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, c, instrucao)

    def test_so_o_kamba_breakglass_executa_a_porta(self) -> None:
        for identidade in sorted(set(ligacao.PAPEIS) - {"breakglass", "migrator"}):
            with self.subTest(identidade=identidade):
                c = self.ligar(identidade).cursor()
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE, c, bg.SQL_REGISTAR,
                    ("breakglass.open", "x", "staging/h", _sha("x")),
                )
        [(executa,)] = self.consultar(
            "SELECT has_function_privilege('public', "
            "'platform.breakglass_registar(text, text, text, bytea)', 'EXECUTE')"
        )
        self.assertFalse(executa)

    def test_o_dono_sem_a_variavel_nao_escreve_a_cadeia_de_plataforma(self) -> None:
        """A politica e do dono, so com a variavel, e so para as duas accoes."""
        c = self.ligar("migrator").cursor()
        insercao = (
            "INSERT INTO platform.audit_log (tenant_id, actor_type, actor_id, action, entity, "
            "entity_id, turn_id, payload_hash) VALUES (NULL, 'staff', 'x', %s, 'host', 'h', "
            "NULL, sha256('x'::bytea))"
        )
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, c, insercao, ("breakglass.open",))
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, c, insercao, ("breakglass.action",))
        c.execute("SELECT set_config('app.registo_breakglass', 'on', true)")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, c, insercao, ("batch.run",))
        # E so sem tenant: com a variavel ligada e a accao certa, uma linha na
        # cadeia de um tenant continua recusada (e so a `tenant_iso` a decide).
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, c,
            "INSERT INTO platform.audit_log (tenant_id, actor_type, actor_id, action, entity, "
            "entity_id, turn_id, payload_hash) VALUES (gen_random_uuid(), 'staff', 'x', "
            "'breakglass.open', 'host', 'h', NULL, sha256('x'::bytea))",
        )

    def test_a_porta_desliga_a_variavel_que_ligou(self) -> None:
        conexao = self.ligar("breakglass")
        c = conexao.cursor()
        c.execute(bg.SQL_REGISTAR, ("breakglass.open", self.actor(), "staging/h", _sha("v")))
        c.execute("SELECT current_setting('app.registo_breakglass', true)")
        self.assertEqual(c.fetchone()[0], "off")

    def test_a_porta_e_definer_com_caminho_fixo(self) -> None:
        self.assertEqual(
            self.consultar(
                "SELECT p.prosecdef, p.proconfig::text FROM pg_proc p "
                "  JOIN pg_namespace n ON n.oid = p.pronamespace "
                " WHERE n.nspname = 'platform' AND p.proname = 'breakglass_registar'"
            ),
            [(True, "{\"search_path=pg_catalog, platform\"}")],
        )

    def test_o_dominio_tem_o_fecho_e_a_accao(self) -> None:
        [(definicao,)] = self.consultar(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'audit_log_action'"
        )
        self.assertIn("'breakglass.close'", definicao)
        self.assertIn("'breakglass.action'", definicao)
        self.assertEqual(definicao.count("'::text"), len(ACCOES))

    def test_a_politica_aceita_as_tres_e_so_as_tres(self) -> None:
        """A lista da politica e a da porta, lidas da base, contra o portao."""
        [(verificacao,)] = self.consultar(
            "SELECT with_check FROM pg_policies WHERE policyname = 'breakglass_registo'"
        )
        tres = {"breakglass.open", "breakglass.close", "breakglass.action"}
        self.assertEqual(set(re.findall(r"'(breakglass\.[a-z]+)'", verificacao)), tres)
        [(corpo,)] = self.consultar(
            "SELECT prosrc FROM pg_proc WHERE proname = 'breakglass_registar'"
        )
        self.assertEqual(set(re.findall(r"'(breakglass\.[a-z]+)'", corpo)), tres)


class TestOPortaoContraABase(_ComCadeiaDePlataforma):
    """O criterio 3: sem a linha de abertura confirmada, a shell nao abre."""

    def test_a_linha_de_abertura_esta_confirmada_antes_da_shell(self) -> None:
        actor = self.actor()
        pedido = _pedido(actor)
        visto_pela_shell: list[list[tuple]] = []

        def shell(segundos: float) -> int:
            # Uma ligacao nova so ve o que esta confirmado: e a prova de que a
            # linha nao esta so na transaccao de quem a escreveu.
            visto_pela_shell.append(self.linhas_de(actor))
            self.assertGreater(segundos, 0)
            self.assertLessEqual(segundos, 3600)
            return 7

        codigo = bg.sessao(pedido, self.gravar(), shell)

        self.assertEqual(codigo, 7)
        [na_shell] = visto_pela_shell
        self.assertEqual([linha[3] for linha in na_shell], ["breakglass.open"])
        linhas = self.linhas_de(actor)
        self.assertEqual([linha[3] for linha in linhas], ["breakglass.open", "breakglass.close"])
        for linha in linhas:
            self.assertEqual(linha[5], "staging/kamba-staging-1")
            self.assertEqual(bytes(linha[7]), bg.resumo(pedido))

    def test_sem_a_escrita_a_shell_nunca_abre(self) -> None:
        """A porta recusa o papel (EXECUTE revogado): sai com 69, sem shell e sem linha."""
        actor = self.actor()
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        c = admin.cursor()
        porta = "platform.breakglass_registar(text, text, text, bytea)"
        c.execute(f"REVOKE EXECUTE ON FUNCTION {porta} FROM kamba_breakglass")
        admin.commit()
        try:
            chamadas: list[float] = []
            codigo = bg.sessao(_pedido(actor), self.gravar(), lambda s: chamadas.append(s) or 0)
        finally:
            c.execute(f"GRANT EXECUTE ON FUNCTION {porta} TO kamba_breakglass")
            admin.commit()
        self.assertEqual(codigo, bg.SAIDA_SEM_REGISTO)
        self.assertEqual(chamadas, [])
        self.assertEqual(self.linhas_de(actor), [])

    def test_pelo_psql_do_contentor_a_linha_esta_antes_da_shell(self) -> None:
        """O transporte do host, o mesmo `docker exec ... psql`, contra a base."""
        actor = self.actor()
        pedido = _pedido(actor)
        vistas: list[list[str]] = []

        def shell(_segundos):
            vistas.append([linha[3] for linha in self.linhas_de(actor)])
            return 0

        self.assertEqual(bg.sessao(pedido, self.gravar_pelo_psql(), shell), 0)
        self.assertEqual(vistas, [["breakglass.open"]])
        linhas = self.linhas_de(actor)
        self.assertEqual([linha[3] for linha in linhas], ["breakglass.open", "breakglass.close"])
        self.assertEqual({bytes(linha[7]) for linha in linhas}, {bg.resumo(pedido)})

    def test_pelo_psql_do_contentor_uma_recusa_da_base_fecha_a_porta(self) -> None:
        """Com o `EXECUTE` revogado, o `psql` tem de sair com erro, e a shell nao abre.

        E o ensaio do `ON_ERROR_STOP` e do `check`: sem um deles, o `psql` sai
        com 0 depois do erro, ou o codigo diferente de 0 nao levanta.
        """
        actor = self.actor()
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        c = admin.cursor()
        porta = "platform.breakglass_registar(text, text, text, bytea)"
        c.execute(f"REVOKE EXECUTE ON FUNCTION {porta} FROM kamba_breakglass")
        admin.commit()
        try:
            chamadas: list[float] = []
            codigo = bg.sessao(
                _pedido(actor), self.gravar_pelo_psql(), lambda s: chamadas.append(s) or 0
            )
        finally:
            c.execute(f"GRANT EXECUTE ON FUNCTION {porta} TO kamba_breakglass")
            admin.commit()
        self.assertEqual(codigo, bg.SAIDA_SEM_REGISTO)
        self.assertEqual(chamadas, [])
        self.assertEqual(self.linhas_de(actor), [])

    def test_o_comando_do_psql_recusa_argumentos_fora_da_forma(self) -> None:
        for argumentos in (
            ("batch.run", "a", "staging/h", _sha("x")),
            ("breakglass.open", "", "staging/h", _sha("x")),
            ("breakglass.open", "a", "", _sha("x")),
            ("breakglass.open", "a", "staging/h", b"curto"),
            ("breakglass.open", "a" * 257, "staging/h", _sha("x")),
        ):
            with self.subTest(argumentos=argumentos[:3]):
                with self.assertRaises(bg.PedidoInvalido):
                    bg.variaveis_da_linha(*argumentos)
        variaveis = bg.variaveis_da_linha("breakglass.open", "a", "staging/h", _sha("x"))
        for espaco in ("", "kamba-staging"):
            comando = bg.Base("c", "b", "segredo", espaco).comando(variaveis)
            self.assertIn("ON_ERROR_STOP=1", comando)
            self.assertNotIn("segredo", " ".join(comando))
        with self.assertRaises(bg.PedidoInvalido):
            bg.Base("c", "b", "segredo").comando({"motivo": "a\x00b"})

    def test_sem_base_a_shell_nunca_abre(self) -> None:
        """A base nao responde (porta fechada): sai com 69, sem shell."""
        actor = self.actor()

        def ligar_a_lado_nenhum():
            ambiente = dict(__import__("os").environ, KAMBA_DB_PORT="1")
            return ligacao.ligar("breakglass", ambiente)

        chamadas: list[float] = []
        codigo = bg.sessao(
            _pedido(actor), bg.gravar_por_ligacao(ligar_a_lado_nenhum),
            lambda s: chamadas.append(s) or 0,
        )
        self.assertEqual(codigo, bg.SAIDA_SEM_REGISTO)
        self.assertEqual(chamadas, [])
        self.assertEqual(self.linhas_de(actor), [])

    def test_um_pedido_invalido_nao_escreve_nem_abre(self) -> None:
        agora = datetime.now(timezone.utc)
        casos = {
            "prazo-passado": dict(prazo=agora - timedelta(minutes=1)),
            "prazo-acima-do-tecto": dict(prazo=agora + timedelta(days=7, minutes=5)),
            "prazo-sem-fuso": dict(prazo=datetime.now() + timedelta(hours=1)),
            "sem-razao": dict(razao=""),
            "razao-longa": dict(razao="x" * (bg.RAZAO_MAXIMA + 1)),
            "ambiente-dev": dict(ambiente="dev"),
            "host-com-barra": dict(host="a/b"),
            "sem-sessao": dict(sessao=""),
            # KAM-263: o perfil e de um conjunto fechado, e o de revisao so
            # vale em `staging`.
            "sem-perfil": dict(perfil=""),
            "perfil-desconhecido": dict(perfil="admin"),
            "revisao-em-prod": dict(perfil="revisao", ambiente="prod"),
        }
        for nome, mudar in casos.items():
            with self.subTest(caso=nome):
                actor = self.actor()
                chamadas: list[float] = []
                codigo = bg.sessao(
                    _pedido(actor, **mudar), self.gravar(), lambda s: chamadas.append(s) or 0
                )
                self.assertEqual(codigo, bg.SAIDA_PEDIDO_INVALIDO)
                self.assertEqual(chamadas, [])
                self.assertEqual(self.linhas_de(actor), [])

    def test_o_tecto_de_sete_dias_aceita_o_limite(self) -> None:
        actor = self.actor()
        agora = datetime.now(timezone.utc)
        pedido = _pedido(actor, prazo=agora + timedelta(days=7))
        self.assertEqual(bg.sessao(pedido, self.gravar(), lambda s: 0, agora=lambda: agora), 0)
        self.assertEqual(len(self.linhas_de(actor)), 2)

    def test_uma_shell_que_rebenta_ainda_regista_o_fecho(self) -> None:
        actor = self.actor()

        def shell(_segundos):
            raise RuntimeError("a shell caiu")

        with self.assertRaises(RuntimeError):
            bg.sessao(_pedido(actor), self.gravar(), shell)
        self.assertEqual(
            [linha[3] for linha in self.linhas_de(actor)], ["breakglass.open", "breakglass.close"]
        )

    def test_o_fecho_que_nao_se_escreve_muda_o_codigo(self) -> None:
        actor = self.actor()
        verdadeiro = self.gravar()

        def gravar(accao, *resto):
            if accao == "breakglass.close":
                raise ConnectionError("a base caiu")
            verdadeiro(accao, *resto)

        self.assertEqual(bg.sessao(_pedido(actor), gravar, lambda s: 0), bg.SAIDA_FECHO_SEM_REGISTO)


class TestEncadeamento(_ComCadeiaDePlataforma):
    """O criterio 3, a segunda metade: as linhas sao elos como as outras."""

    def test_as_duas_linhas_ficam_encadeadas_na_cadeia_de_plataforma(self) -> None:
        conexao = ligacao.ligar("admin")
        self.addCleanup(conexao.close)
        antes = self._ler_cabeca(conexao.cursor())
        actor = self.actor()

        self.assertEqual(bg.sessao(_pedido(actor), self.gravar(), lambda s: 0), 0)

        abertura, fecho = self.linhas_de(actor)
        genese = bytes(32)
        self.assertEqual(bytes(abertura[8]), genese if antes is None else antes)
        self.assertEqual(bytes(fecho[8]), bytes(abertura[9]))
        for linha in (abertura, fecho):
            (tenant, actor_type, actor_id, action, entity, entity_id, turn_id,
             payload, prev, guardado, criado_at, _id) = linha
            with self.subTest(accao=action):
                self.assertEqual(
                    row_hash(bytes(prev), criado_at, tenant, actor_type, actor_id, action,
                             entity, entity_id, turn_id, bytes(payload)),
                    bytes(guardado),
                )
        c = conexao.cursor()
        conexao.rollback()
        self.assertEqual(self._ler_cabeca(c), bytes(fecho[9]))

    def test_o_comando_do_kam_074_mostra_as_duas_linhas_de_uma_chave(self) -> None:
        """O criterio 4: `python db/auditoria.py breakglass --actor <impressao>`."""
        import contextlib
        import io

        import auditoria

        actor, outro = self.actor(), self.actor()
        pedido = _pedido(actor)
        self.assertEqual(bg.sessao(pedido, self.gravar(), lambda s: 0), 0)
        self.assertEqual(bg.sessao(_pedido(outro), self.gravar(), lambda s: 0), 0)

        lote = ligacao.ligar("batch")
        self.addCleanup(lote.close)
        linhas = auditoria.sessoes_de_breakglass(lote.cursor(), actor)
        self.assertEqual(
            [(accao, entidade, resumo) for _id, _quando, accao, entidade, resumo in linhas],
            [
                ("breakglass.open", "staging/kamba-staging-1", bg.resumo(pedido).hex()),
                ("breakglass.close", "staging/kamba-staging-1", bg.resumo(pedido).hex()),
            ],
        )
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            self.assertEqual(auditoria.main(["breakglass", "--actor", actor, "--por", actor, "--motivo", "KAM-259"]), 0)
        impressas = saida.getvalue().splitlines()
        self.assertEqual(len(impressas), 2)
        self.assertIn("breakglass.open", impressas[0])
        self.assertIn("breakglass.close", impressas[1])


class TestAsPecasDoPortao(unittest.TestCase):
    """As funcoes puras do portao, sem base."""

    def test_a_impressao_e_a_do_ssh_keygen(self) -> None:
        self.assertEqual(
            bg.impressao_digital(f"publickey {CHAVE_DE_ENSAIO}\n"), IMPRESSAO_DE_ENSAIO
        )

    def test_sem_chave_publica_nao_ha_actor(self) -> None:
        for info in ("", "password\n", "keyboard-interactive\n", "publickey ssh-ed25519 %%%\n"):
            with self.subTest(info=info):
                with self.assertRaises(bg.PedidoInvalido):
                    bg.impressao_digital(info)

    def test_o_comando_leva_prazo_e_razao(self) -> None:
        prazo, razao = bg.ler_comando("2026-12-01T18:00:00+01:00 revisao independente, area 6")
        self.assertEqual(prazo, datetime(2026, 12, 1, 17, 0, tzinfo=timezone.utc))
        self.assertEqual(razao, "revisao independente, area 6")
        for comando in ("", "2026-12-01T18:00:00+01:00", "amanha uma razao"):
            with self.subTest(comando=comando):
                with self.assertRaises(bg.PedidoInvalido):
                    bg.ler_comando(comando)

    def test_o_resumo_muda_com_cada_campo(self) -> None:
        base = _pedido("SHA256:x", prazo=datetime(2026, 12, 1, tzinfo=timezone.utc))
        vistos = {bg.resumo(base)}
        for mudar in (
            dict(sessao=uuid.uuid4().hex),
            dict(actor="SHA256:y"), dict(ambiente="prod"), dict(host="outro"),
            dict(razao="outra"), dict(prazo=datetime(2026, 12, 2, tzinfo=timezone.utc)),
            dict(perfil="revisao"),
        ):
            with self.subTest(mudar=mudar):
                resumo = bg.resumo(_pedido(**{**base.__dict__, **mudar}))
                self.assertNotIn(resumo, vistos)
                vistos.add(resumo)
        self.assertEqual(len(bg.resumo(base)), 32)

    def test_o_resumo_nao_depende_do_fuso_do_prazo(self) -> None:
        utc = datetime(2026, 12, 1, 17, 0, tzinfo=timezone.utc)
        luanda = utc.astimezone(timezone(timedelta(hours=1)))
        sessao = uuid.uuid4().hex
        self.assertEqual(
            bg.resumo(_pedido("SHA256:x", prazo=utc, sessao=sessao)),
            bg.resumo(_pedido("SHA256:x", prazo=luanda, sessao=sessao)),
        )

    def test_a_primeira_linha_isola_o_python(self) -> None:
        """O `-I`: sem ele, o Python le os `site-packages` da casa da conta."""
        self.assertEqual(
            PORTAO.read_text(encoding="utf-8").splitlines()[0], "#!/usr/bin/python3 -I"
        )


class _ComSessaoAberta(_ComCadeiaDePlataforma):
    """Uma sessao aberta pelo portao verdadeiro, com o estado numa pasta temporaria.

    As accoes correm **de dentro** da *shell* da sessao, como no host: leem o
    estado que o portao publicou depois de escrever a abertura, pelo
    identificador da sessao, e nunca recebem o actor.
    """

    def setUp(self) -> None:
        super().setUp()
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = os.path.join(pasta.name, "sessoes")
        #: O registo local do fim (KAM-308), em vez do *journald* do host.
        self.registos: list = []

    def abrir(self, perfil: str, dentro, ambiente: str = "staging", gravar=None,
              fim=None, erro=None, registar=None) -> tuple[int, "bg.Pedido"]:
        """Abre uma sessao e chama `dentro(sessao_lida_do_estado)` a partir da shell.

        Com `fim`, o fim da sessao e o do host (`bg.fim_do_host`), e `fim(p)`
        devolve os argumentos dele que variam: `(listas, gravar, reiniciar)`,
        com o `reiniciar(servico)` a fazer de `docker restart`. Sem `fim`, so
        apaga o estado. O registo local vai para `self.registos`, ou para o
        `registar` dado.
        """
        erro = erro or sys.stderr
        pedido = _pedido(self.actor(), perfil=perfil, ambiente=ambiente)

        def shell(_segundos: float) -> int:
            dentro(bg.ler_sessao(self.pasta, pedido.sessao))
            return 0

        def retirar(p):
            if fim is None:
                bg.retirar_sessao(self.pasta, p.sessao)
                return
            listas, gravar_do_fim, reiniciar = fim(p)

            def correr_da_sessao(sessao_aberta):
                self.assertEqual(sessao_aberta, bg.sessao_do_pedido(p))

                def correr(pedido_corrido, segundos):
                    # O reinicio do fim passa pelo `Correr` da accao `reiniciar`.
                    self.assertEqual(pedido_corrido.accao, "reiniciar")
                    self.assertEqual(segundos, bg.SEGUNDOS_DO_REINICIO)
                    return reiniciar(pedido_corrido.servico)

                return correr

            bg.fim_do_host(
                self.pasta, listas, gravar_do_fim, correr_da_sessao,
                terminar=lambda _s: [], antes=lambda: None, erro=erro,
                registar=registar or (lambda s, servicos: self.registos.append((s, servicos))),
            )(p)

        codigo = bg.sessao(
            pedido, gravar or self.gravar(), shell,
            publicar=lambda p: bg.publicar_sessao(self.pasta, bg.sessao_do_pedido(p)),
            retirar=retirar, erro=erro,
        )
        return codigo, pedido

    def anotar(self, sessao_aberta):
        """O anotador do host, na pasta do ensaio."""
        return bg.anotador(self.pasta, sessao_aberta)

    def acoes_de(self, actor: str) -> list[tuple[str, bytes]]:
        return [(linha[3], bytes(linha[7])) for linha in self.linhas_de(actor)]


#: Uma accao de cada forma, por perfil.
ACCOES_DE_OPERACAO = (
    bg.PedidoDeAccao("estado"),
    bg.PedidoDeAccao("logs", "gwy"),
    bg.PedidoDeAccao("reiniciar", "agr"),
)
ACCOES_DE_REVISAO = (bg.PedidoDeAccao("contentor", "gwy"),)


class TestAsAccoesContraABase(_ComSessaoAberta):
    """O registo e o perfil das accoes (KAM-263), contra a base."""

    def test_cada_accao_escreve_a_sua_linha_antes_de_correr(self) -> None:
        for perfil, pedidos in (("operacao", ACCOES_DE_OPERACAO), ("revisao", ACCOES_DE_REVISAO)):
            for pedido_de_accao in pedidos:
                with self.subTest(perfil=perfil, accao=pedido_de_accao.accao):
                    vistas: list[list[str]] = []
                    corridas: list[tuple] = []

                    def dentro(sessao_aberta):
                        def correr(pedido_corrido, segundos):
                            # Uma ligacao nova: a linha da accao ja esta confirmada.
                            vistas.append([a for a, _ in self.acoes_de(sessao_aberta.actor)])
                            corridas.append((pedido_corrido, segundos))
                            return 5

                        codigo = bg.accao(sessao_aberta, pedido_de_accao, LISTAS, self.gravar(), correr,
                                          anotar=self.anotar(sessao_aberta))
                        self.assertEqual(codigo, 5)

                    codigo, pedido = self.abrir(perfil, dentro)
                    self.assertEqual(codigo, 0)
                    self.assertEqual(vistas, [["breakglass.open", "breakglass.action"]])
                    [(pedido_corrido, segundos)] = corridas
                    self.assertEqual(pedido_corrido, pedido_de_accao)
                    self.assertGreater(segundos, 0)
                    self.assertEqual(
                        self.acoes_de(pedido.actor),
                        [
                            ("breakglass.open", bg.resumo(pedido)),
                            ("breakglass.action",
                             bg.resumo_da_accao(bg.sessao_do_pedido(pedido), pedido_de_accao)),
                            ("breakglass.close", bg.resumo(pedido)),
                        ],
                    )
                    for linha in self.linhas_de(pedido.actor):
                        self.assertEqual(linha[2], pedido.actor)
                        self.assertEqual(linha[5], "staging/kamba-staging-1")

    def _sem_a_escrita(self, gravar_da_accao) -> None:
        for perfil, pedidos in (("operacao", ACCOES_DE_OPERACAO), ("revisao", ACCOES_DE_REVISAO)):
            for pedido_de_accao in pedidos:
                with self.subTest(perfil=perfil, accao=pedido_de_accao.accao):
                    corridas: list = []

                    def dentro(sessao_aberta):
                        codigo = bg.accao(
                            sessao_aberta, pedido_de_accao, LISTAS, gravar_da_accao(),
                            lambda p, s: corridas.append(p) or 0,
                            anotar=self.anotar(sessao_aberta),
                        )
                        self.assertEqual(codigo, bg.SAIDA_SEM_REGISTO)

                    codigo, pedido = self.abrir(perfil, dentro)
                    self.assertEqual(codigo, 0)
                    self.assertEqual(corridas, [], "a accao correu sem a sua linha")
                    self.assertEqual(
                        [a for a, _ in self.acoes_de(pedido.actor)],
                        ["breakglass.open", "breakglass.close"],
                    )

    def test_sem_a_escrita_nenhuma_accao_corre(self) -> None:
        """A porta recusa o papel a meio da sessao: cada accao sai com 69 e nao corre."""
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        c = admin.cursor()
        porta = "platform.breakglass_registar(text, text, text, bytea)"
        verdadeiro = self.gravar()

        def recusado():
            def gravar(*argumentos):
                c.execute(f"REVOKE EXECUTE ON FUNCTION {porta} FROM kamba_breakglass")
                admin.commit()
                try:
                    verdadeiro(*argumentos)
                finally:
                    c.execute(f"GRANT EXECUTE ON FUNCTION {porta} TO kamba_breakglass")
                    admin.commit()
            return gravar

        self._sem_a_escrita(recusado)

    def test_pelo_psql_do_contentor_uma_recusa_fecha_cada_accao(self) -> None:
        """O transporte do host: o `psql` sai com erro, e a accao nao corre."""
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        c = admin.cursor()
        porta = "platform.breakglass_registar(text, text, text, bytea)"
        pelo_psql = self.gravar_pelo_psql()

        def recusado():
            def gravar(*argumentos):
                c.execute(f"REVOKE EXECUTE ON FUNCTION {porta} FROM kamba_breakglass")
                admin.commit()
                try:
                    pelo_psql(*argumentos)
                finally:
                    c.execute(f"GRANT EXECUTE ON FUNCTION {porta} TO kamba_breakglass")
                    admin.commit()
            return gravar

        self._sem_a_escrita(recusado)

    def test_sem_base_nenhuma_accao_corre(self) -> None:
        def sem_base():
            def ligar_a_lado_nenhum():
                return ligacao.ligar("breakglass", dict(os.environ, KAMBA_DB_PORT="1"))
            return bg.gravar_por_ligacao(ligar_a_lado_nenhum)

        self._sem_a_escrita(sem_base)

    def test_pelo_psql_do_contentor_a_linha_da_accao_esta_antes_de_correr(self) -> None:
        vistas: list = []

        def dentro(sessao_aberta):
            def correr(_pedido, _segundos):
                vistas.append([a for a, _ in self.acoes_de(sessao_aberta.actor)])
                return 0

            self.assertEqual(
                bg.accao(sessao_aberta, bg.PedidoDeAccao("logs", "gwy"), LISTAS,
                         self.gravar_pelo_psql(), correr),
                0,
            )

        self.assertEqual(self.abrir("operacao", dentro, gravar=self.gravar_pelo_psql())[0], 0)
        self.assertEqual(vistas, [["breakglass.open", "breakglass.action"]])

    def _recusada_sem_escrever(self, perfil: str, pedido_de_accao, listas=LISTAS) -> None:
        corridas: list = []

        def dentro(sessao_aberta):
            codigo = bg.accao(
                sessao_aberta, pedido_de_accao, listas, self.gravar(),
                lambda p, s: corridas.append(p) or 0,
            )
            self.assertEqual(codigo, bg.SAIDA_PEDIDO_INVALIDO)

        codigo, pedido = self.abrir(perfil, dentro)
        self.assertEqual(codigo, 0)
        self.assertEqual(corridas, [])
        self.assertEqual(
            [a for a, _ in self.acoes_de(pedido.actor)], ["breakglass.open", "breakglass.close"]
        )

    def test_uma_accao_fora_do_perfil_recusa_sem_escrever(self) -> None:
        casos = [("operacao", p) for p in ACCOES_DE_REVISAO]
        casos += [("revisao", p) for p in ACCOES_DE_OPERACAO]
        casos += [("operacao", bg.PedidoDeAccao("apagar", "gwy"))]
        for perfil, pedido_de_accao in casos:
            with self.subTest(perfil=perfil, accao=pedido_de_accao.accao):
                self._recusada_sem_escrever(perfil, pedido_de_accao)

    def test_um_servico_fora_da_lista_recusa_sem_escrever(self) -> None:
        casos = {
            # A base nunca, mesmo com a lista do host a traze-la (`LISTAS`).
            "a-base": ("revisao", bg.PedidoDeAccao("contentor", "postgres")),
            "contentor-fora-da-lista": ("revisao", bg.PedidoDeAccao("contentor", "agr")),
            "registos-fora-da-lista": ("operacao", bg.PedidoDeAccao("logs", "postgres")),
            "reinicio-fora-da-lista": ("operacao", bg.PedidoDeAccao("reiniciar", "chatwoot")),
            "servico-com-espacos": ("operacao", bg.PedidoDeAccao("logs", "gwy agr")),
            "servico-com-opcao": ("operacao", bg.PedidoDeAccao("logs", "--all")),
            "sem-servico": ("operacao", bg.PedidoDeAccao("reiniciar", "")),
            "estado-com-servico": ("operacao", bg.PedidoDeAccao("estado", "gwy")),
        }
        for nome, (perfil, pedido_de_accao) in casos.items():
            with self.subTest(caso=nome):
                self._recusada_sem_escrever(perfil, pedido_de_accao)

    def test_uma_chave_de_revisao_em_prod_nao_abre_sessao(self) -> None:
        chamadas: list = []
        pedido = _pedido(self.actor(), perfil="revisao", ambiente="prod")
        codigo = bg.sessao(
            pedido, self.gravar(), lambda s: chamadas.append(s) or 0,
            publicar=lambda p: bg.publicar_sessao(self.pasta, bg.sessao_do_pedido(p)),
        )
        self.assertEqual(codigo, bg.SAIDA_PEDIDO_INVALIDO)
        self.assertEqual(chamadas, [])
        self.assertEqual(self.linhas_de(pedido.actor), [])
        self.assertFalse(os.path.exists(self.pasta), "publicou estado sem abrir")

    def test_um_estado_de_revisao_em_prod_nao_corre_accao(self) -> None:
        """Mesmo que um estado assim existisse, a accao recusa-o sem escrever."""
        actor = self.actor()
        sessao_aberta = bg.Sessao(
            sessao=uuid.uuid4().hex, actor=actor, perfil="revisao", ambiente="prod",
            host="kamba-prod-1", prazo=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        corridas: list = []
        codigo = bg.accao(
            sessao_aberta, bg.PedidoDeAccao("contentor", "gwy"), LISTAS, self.gravar(),
            lambda p, s: corridas.append(p) or 0,
        )
        self.assertEqual(codigo, bg.SAIDA_PEDIDO_INVALIDO)
        self.assertEqual(corridas, [])
        self.assertEqual(self.linhas_de(actor), [])

    def test_uma_chave_sem_perfil_nao_abre_sessao(self) -> None:
        """O perfil vem do ficheiro do host: uma chave sem linha nao chega a pedido."""
        perfis = f"operacao {CHAVE_DE_ENSAIO}\n"
        with self.assertRaises(bg.PedidoInvalido):
            bg.perfil_da_chave(perfis, IMPRESSAO_DE_ENSAIO_2)
        actor = self.actor()
        chamadas: list = []
        codigo = bg.sessao(_pedido(actor, perfil=""), self.gravar(), lambda s: chamadas.append(s) or 0)
        self.assertEqual(codigo, bg.SAIDA_PEDIDO_INVALIDO)
        self.assertEqual(chamadas, [])
        self.assertEqual(self.linhas_de(actor), [])

    def test_depois_do_prazo_a_accao_recusa(self) -> None:
        actor = self.actor()
        sessao_aberta = bg.Sessao(
            sessao=uuid.uuid4().hex, actor=actor, perfil="operacao", ambiente="staging",
            host="kamba-staging-1", prazo=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        codigo = bg.accao(sessao_aberta, bg.PedidoDeAccao("estado"), LISTAS, self.gravar(),
                          lambda p, s: 0)
        self.assertEqual(codigo, bg.SAIDA_PEDIDO_INVALIDO)
        self.assertEqual(self.linhas_de(actor), [])

    def test_o_actor_de_cada_accao_e_o_da_sua_sessao(self) -> None:
        """Duas sessoes abertas ao mesmo tempo: cada accao fica com o actor da sua."""
        primeira: list = []

        def dentro_da_segunda(segunda):
            [sessao_1] = primeira
            # Como no host: a accao so sabe o *scope* em que corre; a sessao e
            # o actor vem do estado publicado, por `accao_de_dentro`.
            for identificador in (segunda.sessao, sessao_1.sessao):
                pedido, sessao_lida = bg.accao_de_dentro(
                    ["estado"], f"0::/system.slice/kamba-breakglass-{identificador}.scope\n",
                    self.pasta,
                )
                bg.accao(sessao_lida, pedido, LISTAS, self.gravar(), lambda p, s: 0)

        def dentro_da_primeira(sessao_1):
            primeira.append(sessao_1)
            self.abrir("operacao", dentro_da_segunda)

        _codigo, pedido_1 = self.abrir("operacao", dentro_da_primeira)
        [actor_2] = [a for a in self._actores if a != pedido_1.actor][-1:]
        self.assertEqual(
            [a for a, _ in self.acoes_de(pedido_1.actor)],
            ["breakglass.open", "breakglass.action", "breakglass.close"],
        )
        self.assertEqual(
            [a for a, _ in self.acoes_de(actor_2)],
            ["breakglass.open", "breakglass.action", "breakglass.close"],
        )

    def test_sem_a_linha_de_abertura_nao_ha_estado_para_as_accoes(self) -> None:
        """O estado que as accoes leem so se publica depois de a abertura estar escrita."""
        pedido = _pedido(self.actor())
        publicados: list = []

        def gravar(accao_, *resto):
            raise ConnectionError("a base caiu")

        codigo = bg.sessao(pedido, gravar, lambda s: 0, publicar=publicados.append)
        self.assertEqual(codigo, bg.SAIDA_SEM_REGISTO)
        self.assertEqual(publicados, [])

    def test_no_fim_da_sessao_o_estado_sai_e_a_accao_recusa(self) -> None:
        guardadas: list = []
        _codigo, pedido = self.abrir("operacao", guardadas.append)
        self.assertEqual([s.sessao for s in guardadas], [pedido.sessao])
        with self.assertRaises(bg.PedidoInvalido):
            bg.ler_sessao(self.pasta, pedido.sessao)

    def test_uma_falha_no_fim_nao_impede_o_fecho(self) -> None:
        pedido = _pedido(self.actor())

        def retirar(_p):
            raise OSError("o estado nao saiu")

        self.assertEqual(
            bg.sessao(pedido, self.gravar(), lambda s: 0, retirar=retirar), bg.SAIDA_FIM_INCOMPLETO
        )
        self.assertEqual(
            [a for a, _ in self.acoes_de(pedido.actor)], ["breakglass.open", "breakglass.close"]
        )

    def test_o_comando_do_revisor_mostra_as_accoes_de_uma_chave(self) -> None:
        """`python db/auditoria.py breakglass --actor <impressao>`, com as accoes."""
        import contextlib
        import io

        import auditoria

        def dentro(sessao_aberta):
            bg.accao(sessao_aberta, bg.PedidoDeAccao("contentor", "gwy"), LISTAS, self.gravar(),
                     lambda p, s: 0, anotar=self.anotar(sessao_aberta))

        _codigo, pedido = self.abrir("revisao", dentro)
        _codigo, outro = self.abrir("revisao", dentro)
        lote = ligacao.ligar("batch")
        self.addCleanup(lote.close)
        linhas = auditoria.sessoes_de_breakglass(lote.cursor(), pedido.actor)
        self.assertEqual(
            [(accao, entidade, resumo) for _id, _quando, accao, entidade, resumo in linhas],
            [
                ("breakglass.open", "staging/kamba-staging-1", bg.resumo(pedido).hex()),
                ("breakglass.action", "staging/kamba-staging-1",
                 bg.resumo_da_accao(bg.sessao_do_pedido(pedido),
                                    bg.PedidoDeAccao("contentor", "gwy")).hex()),
                ("breakglass.close", "staging/kamba-staging-1", bg.resumo(pedido).hex()),
            ],
        )
        self.assertNotIn(bg.resumo(outro).hex(), {linha[4] for linha in linhas})
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            self.assertEqual(auditoria.main(["breakglass", "--actor", pedido.actor, "--por", pedido.actor, "--motivo", "KAM-263"]), 0)
        self.assertEqual(
            [linha.split("\t")[2] for linha in saida.getvalue().splitlines()],
            ["breakglass.open", "breakglass.action", "breakglass.close"],
        )

    def test_a_linha_da_accao_fica_encadeada_entre_a_abertura_e_o_fecho(self) -> None:
        def dentro(sessao_aberta):
            bg.accao(sessao_aberta, bg.PedidoDeAccao("logs", "gwy"), LISTAS, self.gravar(),
                     lambda p, s: 0)

        _codigo, pedido = self.abrir("operacao", dentro)
        abertura, accao_, fecho = self.linhas_de(pedido.actor)
        self.assertEqual(bytes(accao_[8]), bytes(abertura[9]))
        self.assertEqual(bytes(fecho[8]), bytes(accao_[9]))
        (tenant, actor_type, actor_id, action, entity, entity_id, turn_id,
         payload, prev, guardado, criado_at, _id) = accao_
        self.assertEqual(
            row_hash(bytes(prev), criado_at, tenant, actor_type, actor_id, action,
                     entity, entity_id, turn_id, bytes(payload)),
            bytes(guardado),
        )


class TestOFimDaSessaoDeRevisao(_ComSessaoAberta):
    """O fecho de uma sessao de revisao reinicia os servicos em que ela entrou
    (decisao do fundador de 2026-12-05), cada um com a sua linha antes."""

    LISTAS = bg.Listas(operacao=("gwy", "agr"), contentor=("gwy", "agr", "idx", "postgres"))

    def _entrar(self, *servicos, gravar=None):
        """O `dentro` de uma sessao que entra em cada servico, pela ordem dada."""
        corridas: list = []

        def dentro(sessao_aberta):
            for servico in servicos:
                def correr(pedido_corrido, _segundos):
                    # A anotacao ja esta no disco quando a entrada corre.
                    corridas.append(
                        (pedido_corrido.servico, bg.entradas_da_sessao(self.pasta, sessao_aberta.sessao))
                    )
                    return 0

                bg.accao(sessao_aberta, bg.PedidoDeAccao("contentor", servico), self.LISTAS,
                         gravar or self.gravar(), correr, anotar=self.anotar(sessao_aberta))

        return dentro, corridas

    def test_o_fecho_reinicia_cada_servico_em_que_entrou_com_a_linha_antes(self) -> None:
        dentro, corridas = self._entrar("gwy", "agr", "gwy")
        reiniciados: list = []

        def fim(p):
            def reiniciar(servico):
                # Uma ligacao nova: a linha do reinicio ja esta confirmada.
                reiniciados.append((servico, [a for a, _ in self.acoes_de(p.actor)]))
                return 0
            return self.LISTAS, self.gravar(), reiniciar

        codigo, pedido = self.abrir("revisao", dentro, fim=fim)
        self.assertEqual(codigo, 0)
        self.assertEqual(self.registos, [], "um fecho completo nao escreve no registo local")
        self.assertEqual(
            corridas, [("gwy", ("gwy",)), ("agr", ("agr", "gwy")), ("gwy", ("agr", "gwy"))]
        )
        accoes = ["breakglass.open"] + ["breakglass.action"] * 3
        self.assertEqual(
            reiniciados,
            [("agr", accoes + ["breakglass.action"]), ("gwy", accoes + ["breakglass.action"] * 2)],
        )
        sessao_aberta = bg.sessao_do_pedido(pedido)

        def linha(accao_, servico):
            return ("breakglass.action",
                    bg.resumo_da_accao(sessao_aberta, bg.PedidoDeAccao(accao_, servico)))

        self.assertEqual(
            self.acoes_de(pedido.actor),
            [
                ("breakglass.open", bg.resumo(pedido)),
                linha("contentor", "gwy"), linha("contentor", "agr"), linha("contentor", "gwy"),
                linha("reiniciar", "agr"), linha("reiniciar", "gwy"),
                ("breakglass.close", bg.resumo(pedido)),
            ],
        )
        for linha_ in self.linhas_de(pedido.actor):
            self.assertEqual(linha_[2], pedido.actor)
        self.assertEqual(bg.entradas_da_sessao(self.pasta, pedido.sessao), ())

    def test_sem_a_linha_esse_reinicio_nao_corre_e_os_outros_seguem(self) -> None:
        """A porta recusa o papel so na primeira linha do fecho: esse servico nao
        reinicia, o seguinte reinicia com a sua, e o fecho escreve-se."""
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        c = admin.cursor()
        porta = "platform.breakglass_registar(text, text, text, bytea)"
        verdadeiro = self.gravar()
        chamadas: list = []

        def gravar_do_fim(*argumentos):
            chamadas.append(argumentos[0])
            if len(chamadas) > 1:
                return verdadeiro(*argumentos)
            c.execute(f"REVOKE EXECUTE ON FUNCTION {porta} FROM kamba_breakglass")
            admin.commit()
            try:
                verdadeiro(*argumentos)
            finally:
                c.execute(f"GRANT EXECUTE ON FUNCTION {porta} TO kamba_breakglass")
                admin.commit()

        dentro, _corridas = self._entrar("gwy", "agr")
        reiniciados: list = []
        codigo, pedido = self.abrir(
            "revisao", dentro,
            fim=lambda p: (self.LISTAS, gravar_do_fim, lambda s: reiniciados.append(s) or 0),
        )
        self.assertEqual(codigo, bg.SAIDA_FIM_INCOMPLETO)
        self.assertEqual(reiniciados, ["gwy"], "o agr reiniciou sem a sua linha")
        self.assertEqual(self.registos, [(pedido.sessao, ["agr"])])
        sessao_aberta = bg.sessao_do_pedido(pedido)
        self.assertEqual(
            self.acoes_de(pedido.actor)[-2:],
            [
                ("breakglass.action",
                 bg.resumo_da_accao(sessao_aberta, bg.PedidoDeAccao("reiniciar", "gwy"))),
                ("breakglass.close", bg.resumo(pedido)),
            ],
        )
        self.assertEqual(len(self.acoes_de(pedido.actor)), 5)

    def test_pelo_psql_do_contentor_a_linha_do_reinicio_esta_antes(self) -> None:
        """O transporte do host, no fecho."""
        dentro, _corridas = self._entrar("gwy", gravar=self.gravar_pelo_psql())
        vistas: list = []

        def fim(p):
            return self.LISTAS, self.gravar_pelo_psql(), lambda s: vistas.append(
                [a for a, _ in self.acoes_de(p.actor)]) or 0

        codigo, _pedido = self.abrir("revisao", dentro, gravar=self.gravar_pelo_psql(), fim=fim)
        self.assertEqual(codigo, 0)
        self.assertEqual(vistas, [["breakglass.open", "breakglass.action", "breakglass.action"]])

    def test_com_o_terminal_fechado_e_um_sinal_o_fecho_vai_ate_ao_fim(self) -> None:
        """Quem pediu fechou o terminal a meio do fecho: cada aviso levanta, um
        reinicio leva um sinal e outro falha. Os tres sao tentados, cada um com a
        sua linha antes, o fecho escreve-se e a saida diz que o fim ficou por
        completar."""
        class Terminal:
            """Fecha-se quando a shell acaba: dai em diante, cada escrita levanta."""
            fechado = False

            def write(self, texto):
                if self.fechado:
                    raise OSError(5, "Input/output error")
                return len(texto)

            def flush(self):
                if self.fechado:
                    raise OSError(5, "Input/output error")

        def reiniciar(servico):
            reiniciados.append(servico)
            if servico == "agr":
                raise bg._Sinal(1)
            return 1 if servico == "gwy" else 0

        reiniciados: list = []
        terminal = Terminal()
        entrar, _corridas = self._entrar("gwy", "agr", "idx")

        def dentro(sessao_aberta):
            entrar(sessao_aberta)
            terminal.fechado = True

        codigo, pedido = self.abrir(
            "revisao", dentro, erro=terminal,
            fim=lambda p: (self.LISTAS, self.gravar(), reiniciar),
        )
        self.assertEqual(codigo, bg.SAIDA_FIM_INCOMPLETO)
        self.assertEqual(reiniciados, ["agr", "gwy", "idx"])
        self.assertEqual(self.registos, [(pedido.sessao, ["agr", "gwy"])])
        self.assertEqual(
            [a for a, _ in self.acoes_de(pedido.actor)],
            ["breakglass.open"] + ["breakglass.action"] * 6 + ["breakglass.close"],
        )
        self.assertEqual(bg.entradas_da_sessao(self.pasta, pedido.sessao), ())

    def test_uma_entrada_sem_linha_ainda_reinicia_no_fecho(self) -> None:
        """A anotacao vem antes da linha da entrada: a entrada que nao se
        escreveu nao corre, e o fecho reinicia o servico na mesma, com a sua."""
        def recusado(*_argumentos):
            raise ConnectionError("a base caiu")

        dentro, corridas = self._entrar("gwy", gravar=recusado)
        reiniciados: list = []
        codigo, pedido = self.abrir(
            "revisao", dentro,
            fim=lambda p: (self.LISTAS, self.gravar(), lambda s: reiniciados.append(s) or 0),
        )
        self.assertEqual(codigo, 0)
        self.assertEqual(corridas, [])
        self.assertEqual(reiniciados, ["gwy"])
        self.assertEqual(
            [a for a, _ in self.acoes_de(pedido.actor)],
            ["breakglass.open", "breakglass.action", "breakglass.close"],
        )

    def test_sem_o_registo_local_sai_com_74_e_sem_a_linha_nao_reinicia(self) -> None:
        """KAM-308. O registo local falha, e a primeira linha do fecho tambem: o
        `agr` continua sem reinicio (decisao 5 do KAM-263), o `gwy` reinicia
        com a sua, o fecho escreve-se, e a saida e 74, e nao 71 nem 0."""
        verdadeiro = self.gravar()
        chamadas: list = []

        def gravar_do_fim(*argumentos):
            chamadas.append(argumentos[0])
            if len(chamadas) == 1:
                raise ConnectionError("a base caiu")
            return verdadeiro(*argumentos)

        def registar(identificador, servicos):
            tentados.append((identificador, servicos))
            raise OSError("o journald nao responde")

        tentados: list = []
        dentro, _corridas = self._entrar("gwy", "agr")
        reiniciados: list = []
        codigo, pedido = self.abrir(
            "revisao", dentro, registar=registar,
            fim=lambda p: (self.LISTAS, gravar_do_fim, lambda s: reiniciados.append(s) or 0),
        )
        self.assertEqual(codigo, bg.SAIDA_SEM_REGISTO_LOCAL)
        self.assertEqual(reiniciados, ["gwy"], "o agr reiniciou sem a sua linha")
        self.assertEqual(tentados, [(pedido.sessao, ["agr"])])
        self.assertEqual(
            [a for a, _ in self.acoes_de(pedido.actor)],
            ["breakglass.open"] + ["breakglass.action"] * 3 + ["breakglass.close"],
        )

    def test_com_o_fecho_completo_o_registo_local_nao_se_tenta(self) -> None:
        def registar(*_argumentos):
            raise AssertionError("o registo local correu num fecho completo")

        dentro, _corridas = self._entrar("gwy")
        codigo, _pedido = self.abrir(
            "revisao", dentro, registar=registar,
            fim=lambda p: (self.LISTAS, self.gravar(), lambda s: 0),
        )
        self.assertEqual(codigo, 0)

    def test_uma_sessao_de_operacao_nao_reinicia_nada(self) -> None:
        def dentro(sessao_aberta):
            bg.accao(sessao_aberta, bg.PedidoDeAccao("logs", "gwy"), self.LISTAS, self.gravar(),
                     lambda p, s: 0, anotar=self.anotar(sessao_aberta))

        reiniciados: list = []
        _codigo, pedido = self.abrir(
            "operacao", dentro,
            fim=lambda p: (self.LISTAS, self.gravar(), lambda s: reiniciados.append(s) or 0),
        )
        self.assertEqual(reiniciados, [])
        self.assertEqual(
            [a for a, _ in self.acoes_de(pedido.actor)],
            ["breakglass.open", "breakglass.action", "breakglass.close"],
        )

    def test_sem_a_anotacao_nao_se_entra(self) -> None:
        def falha(_servico):
            raise OSError("disco cheio")

        for nome, anotar in (("sem-anotador", None), ("anotacao-falha", falha)):
            with self.subTest(nome):
                corridas: list = []

                def dentro(sessao_aberta):
                    self.assertEqual(
                        bg.accao(sessao_aberta, bg.PedidoDeAccao("contentor", "gwy"), self.LISTAS,
                                 self.gravar(), lambda p, s: corridas.append(p) or 0,
                                 anotar=anotar),
                        bg.SAIDA_SEM_REGISTO,
                    )

                _codigo, pedido = self.abrir("revisao", dentro)
                self.assertEqual(corridas, [])
                self.assertEqual(
                    [a for a, _ in self.acoes_de(pedido.actor)],
                    ["breakglass.open", "breakglass.close"],
                )


class TestAEntradaNumContentor(unittest.TestCase):
    """A entrada num contentor, corrida de verdade contra o contentor da base do ensaio.

    O contentor e o que o `db/gate_bd.py` levanta (`KAMBA_GATE_CONTENTOR`). O
    comando e o do portao, sem tirar nem por; o programa e outro, para que a
    entrada diga quem e e o que pode dentro do contentor. NAO prova o host:
    prova que o `docker exec` que o portao monta nao da mais do que o
    utilizador pedido.
    """

    def setUp(self) -> None:
        self.contentor = os.environ.get("KAMBA_GATE_CONTENTOR")
        self.assertTrue(self.contentor, "KAMBA_GATE_CONTENTOR por definir: corre pelo db/gate_bd.py")

    def test_entra_como_o_utilizador_do_servico_sem_capacidades(self) -> None:
        sessao_id = uuid.uuid4().hex
        comando = bg.comando_da_entrada(
            self.contentor, "999:999", sessao_id, terminal=False,
            programa=("sh", "-c", f"id -u; id -g; grep '^Cap' /proc/self/status; "
                                  f"printenv {bg.MARCA}"),
        )
        saida = subprocess.run(comando, capture_output=True, text=True, timeout=60, check=True).stdout
        linhas = saida.splitlines()
        self.assertEqual(linhas[:2], ["999", "999"])
        capacidades = dict(linha.split(":\t") for linha in linhas if linha.startswith("Cap"))
        for nome in ("CapInh", "CapPrm", "CapEff", "CapAmb"):
            with self.subTest(capacidade=nome):
                self.assertEqual(int(capacidades[nome], 16), 0)
        self.assertEqual(linhas[-1], sessao_id)

    def test_o_contentor_que_corre_como_root_recusa_a_entrada(self) -> None:
        """O contentor da base do ensaio nao declara utilizador: a entrada recusa-o."""
        utilizador = subprocess.run(
            bg.comando_do_utilizador(self.contentor), capture_output=True, text=True,
            timeout=60, check=True,
        ).stdout
        with self.assertRaises(bg.PedidoInvalido):
            bg.comando_da_entrada(self.contentor, utilizador, uuid.uuid4().hex, terminal=False)


class TestAsPecasDasAccoes(unittest.TestCase):
    """As funcoes puras das accoes (KAM-263), sem base."""

    def test_o_perfil_da_chave_e_o_da_sua_linha(self) -> None:
        perfis = (
            "# perfis do host\n\n"
            f"revisao {CHAVE_DE_ENSAIO}\n"
            f"operacao {CHAVE_DE_ENSAIO_2}\n"
        )
        self.assertEqual(bg.perfil_da_chave(perfis, IMPRESSAO_DE_ENSAIO), ("revisao", ""))
        self.assertEqual(bg.perfil_da_chave(perfis, IMPRESSAO_DE_ENSAIO_2), ("operacao", ""))
        for nome, texto in {
            "sem-linha": f"operacao {CHAVE_DE_ENSAIO_2}\n",
            "dois-perfis": f"revisao {CHAVE_DE_ENSAIO}\noperacao {CHAVE_DE_ENSAIO}\n",
            "perfil-desconhecido": f"admin {CHAVE_DE_ENSAIO}\n",
            "linha-curta": "revisao ssh-ed25519\n",
            "vazio": "",
        }.items():
            with self.subTest(caso=nome):
                with self.assertRaises(bg.PedidoInvalido):
                    bg.perfil_da_chave(texto, IMPRESSAO_DE_ENSAIO)

    def test_a_sessao_vem_do_scope(self) -> None:
        sessao_id = uuid.uuid4().hex
        v2 = f"0::/system.slice/kamba-breakglass-{sessao_id}.scope\n"
        v1 = "".join(
            f"{n}:{c}:/system.slice/kamba-breakglass-{sessao_id}.scope\n"
            for n, c in ((12, "pids"), (4, "memory"), (1, "name=systemd"))
        )
        for texto in (v2, v1):
            with self.subTest(texto=texto[:20]):
                self.assertEqual(bg.sessao_do_cgroup(texto), sessao_id)
        outra = uuid.uuid4().hex
        for nome, texto in {
            "fora-da-sessao": "0::/user.slice/user-1000.slice/session-3.scope\n",
            "duas-sessoes": v2 + f"1:name=systemd:/system.slice/kamba-breakglass-{outra}.scope\n",
            "nome-parecido": f"0::/system.slice/x-kamba-breakglass-{sessao_id}.scope\n",
            "noutro-ramo": "0::/user.slice/user-1001.slice/user@1001.service/app.slice/"
                           f"kamba-breakglass-{sessao_id}.scope\n",
            "abaixo-do-scope": f"0::/system.slice/kamba-breakglass-{sessao_id}.scope/x\n",
            "v1-com-o-systemd-fora": "".join(
                f"{n}:{c}:/system.slice/kamba-breakglass-{sessao_id}.scope\n"
                for n, c in ((12, "pids"), (4, "memory"))
            ) + "1:name=systemd:/user.slice/user-1001.slice/session-3.scope\n",
            "uma-hierarquia-fora": f"0::/system.slice/kamba-breakglass-{sessao_id}.scope\n"
                                   "1:name=systemd:/user.slice/user-1001.slice/session-3.scope\n",
            "identificador-curto": "0::/system.slice/kamba-breakglass-abc.scope\n",
            "vazio": "",
        }.items():
            with self.subTest(caso=nome):
                with self.assertRaises(bg.PedidoInvalido):
                    bg.sessao_do_cgroup(texto)

    def test_a_sessao_so_abre_a_partir_de_um_login(self) -> None:
        bg.de_um_login("0::/user.slice/user-1001.slice/session-3.scope\n")
        bg.de_um_login("1:name=systemd:/user.slice/user-1001.slice/session-c2.scope\n"
                       "4:memory:/system.slice/outra.scope\n")
        for nome, texto in {
            "de-dentro-da-sessao": f"0::/system.slice/kamba-breakglass-{uuid.uuid4().hex}.scope\n",
            "do-gestor-do-utilizador": "0::/user.slice/user-1001.slice/user@1001.service/"
                                       "app.slice/x.scope\n",
            "abaixo-do-login": "0::/user.slice/user-1001.slice/session-3.scope/x\n",
            "de-um-servico": "0::/system.slice/ssh.service\n",
            "vazio": "",
        }.items():
            with self.subTest(caso=nome):
                with self.assertRaises(bg.PedidoInvalido):
                    bg.de_um_login(texto)

    def test_a_accao_de_dentro_le_a_sessao_do_scope_e_nao_dos_argumentos(self) -> None:
        with tempfile.TemporaryDirectory() as raiz:
            pasta = os.path.join(raiz, "sessoes")
            sessao_aberta = bg.sessao_do_pedido(_pedido("SHA256:x", perfil="revisao"))
            bg.publicar_sessao(pasta, sessao_aberta)
            cgroup = f"0::/system.slice/kamba-breakglass-{sessao_aberta.sessao}.scope\n"
            pedido, lida = bg.accao_de_dentro(["contentor", "gwy"], cgroup, pasta)
            self.assertEqual((pedido.accao, pedido.servico), ("contentor", "gwy"))
            self.assertEqual((lida.actor, lida.perfil), ("SHA256:x", "revisao"))
            for argumentos in ([], ["logs", "gwy", "a"]):
                with self.subTest(argumentos=argumentos):
                    with self.assertRaises(bg.PedidoInvalido):
                        bg.accao_de_dentro(argumentos, cgroup, pasta)
            with self.assertRaises(bg.PedidoInvalido):
                bg.accao_de_dentro(["estado"], f"0::/system.slice/kamba-breakglass-{uuid.uuid4().hex}.scope\n", pasta)

    def test_o_estado_publica_se_uma_vez_e_le_se_conferido(self) -> None:
        with tempfile.TemporaryDirectory() as raiz:
            pasta = os.path.join(raiz, "sessoes")
            sessao_aberta = bg.sessao_do_pedido(_pedido("SHA256:x", perfil="revisao"))
            bg.publicar_sessao(pasta, sessao_aberta)
            self.assertEqual(bg.ler_sessao(pasta, sessao_aberta.sessao), sessao_aberta.__class__(
                **{**sessao_aberta.__dict__,
                   "prazo": sessao_aberta.prazo.astimezone(timezone.utc).replace(microsecond=0)}
            ))
            with self.assertRaises(FileExistsError):
                bg.publicar_sessao(pasta, sessao_aberta)
            outra = uuid.uuid4().hex
            os.replace(
                os.path.join(pasta, f"{sessao_aberta.sessao}.json"), os.path.join(pasta, f"{outra}.json")
            )
            with self.assertRaises(bg.PedidoInvalido):
                bg.ler_sessao(pasta, outra)
            for identificador in ("", "../x", "a" * 31):
                with self.subTest(identificador=identificador):
                    with self.assertRaises(bg.PedidoInvalido):
                        bg.ler_sessao(pasta, identificador)

    def test_a_entrada_nao_acrescenta_nada(self) -> None:
        sessao_id = uuid.uuid4().hex
        comando = bg.comando_da_entrada("kamba-staging-gwy-1", "node", sessao_id, terminal=True)
        self.assertEqual(
            comando,
            ["docker", "exec", "-i", "-t", "-u", "node", "-e", f"{bg.MARCA}={sessao_id}",
             "kamba-staging-gwy-1", "/bin/sh"],
        )
        self.assertNotIn("-t", bg.comando_da_entrada("c", "node", sessao_id, terminal=False))
        for utilizador in ("", "root", "0", "00", "0:0", "root:root", "1000:0", "1000:00",
                           "node:root", " ", "a b"):
            with self.subTest(utilizador=utilizador):
                with self.assertRaises(bg.PedidoInvalido):
                    bg.comando_da_entrada("c", utilizador, sessao_id, terminal=False)
        with self.assertRaises(bg.PedidoInvalido):
            bg.comando_da_entrada("c", "node", "", terminal=False)

    def test_os_comandos_acham_os_contentores_pelas_etiquetas(self) -> None:
        self.assertEqual(
            bg.comando_dos_contentores("kamba-staging", "gwy"),
            ["docker", "ps", "--all",
             "--filter", "label=com.docker.compose.project=kamba-staging",
             "--filter", "label=com.docker.compose.service=gwy",
             "--format", "{{.Names}}"],
        )
        self.assertEqual(
            bg.comando_dos_registos("kamba-staging-gwy-1"),
            ["docker", "logs", "--tail", "500", "--timestamps", "kamba-staging-gwy-1"],
        )
        self.assertEqual(
            bg.comando_do_reinicio(["kamba-prod-gwy-1", "kamba-prod-gwy-2"]),
            ["docker", "restart", "kamba-prod-gwy-1", "kamba-prod-gwy-2"],
        )

    def test_o_resumo_da_accao_e_o_da_receita_do_revisor(self) -> None:
        """A receita do `escopo.md` §4, calculada aqui sem o portao."""
        sessao_aberta = bg.sessao_do_pedido(_pedido("SHA256:x"))
        campos = ["accao", sessao_aberta.sessao, "SHA256:x", sessao_aberta.ambiente,
                  sessao_aberta.host, "logs", "gwy"]
        texto = "[" + ",".join('"' + c + '"' for c in campos) + "]"
        self.assertEqual(
            bg.resumo_da_accao(sessao_aberta, bg.PedidoDeAccao("logs", "gwy")),
            hashlib.sha256(texto.encode("utf-8")).digest(),
        )

    def test_o_resumo_da_accao_muda_com_cada_campo(self) -> None:
        sessao_aberta = bg.sessao_do_pedido(_pedido("SHA256:x"))
        base = bg.PedidoDeAccao("logs", "gwy")
        vistos = {bg.resumo_da_accao(sessao_aberta, base), bg.resumo(_pedido("SHA256:x"))}
        for sessao_mudada, pedido_mudado in (
            (dataclasses_replace(sessao_aberta, sessao=uuid.uuid4().hex), base),
            (dataclasses_replace(sessao_aberta, actor="SHA256:y"), base),
            (dataclasses_replace(sessao_aberta, host="outro"), base),
            (dataclasses_replace(sessao_aberta, ambiente="prod"), base),
            (sessao_aberta, bg.PedidoDeAccao("reiniciar", "gwy")),
            (sessao_aberta, bg.PedidoDeAccao("logs", "agr")),
        ):
            with self.subTest(pedido=pedido_mudado):
                resumo = bg.resumo_da_accao(sessao_mudada, pedido_mudado)
                self.assertNotIn(resumo, vistos)
                vistos.add(resumo)

    def test_o_fim_da_sessao_acha_o_que_ela_lancou_e_os_filhos(self) -> None:
        """O `/proc` de um host, em ponto pequeno: so a marca exacta e a descendencia."""
        sessao_id, outra = uuid.uuid4().hex, uuid.uuid4().hex
        processos = {
            100: (1, [f"{bg.MARCA}={sessao_id}", "PATH=/bin"]),
            101: (100, ["PATH=/bin"]),
            102: (101, []),
            200: (1, [f"{bg.MARCA}={outra}"]),
            201: (1, [f"X{bg.MARCA}={sessao_id}"]),
            202: (1, [f"{bg.MARCA}={sessao_id}x"]),
            300: (1, ["PATH=/bin"]),
        }
        with tempfile.TemporaryDirectory() as raiz:
            for pid, (pai, ambiente) in processos.items():
                pasta = os.path.join(raiz, str(pid))
                os.makedirs(pasta)
                with open(os.path.join(pasta, "environ"), "wb") as ficheiro:
                    ficheiro.write(b"\0".join(v.encode() for v in ambiente) + b"\0")
                with open(os.path.join(pasta, "stat"), "w", encoding="ascii") as ficheiro:
                    ficheiro.write(f"{pid} (sh (x)) S {pai} 1 1 0 -1\n")
            os.makedirs(os.path.join(raiz, "self"))
            mortos: list = []
            self.assertEqual(
                bg.terminar_na_sessao(sessao_id, raiz, lambda pid, sinal: mortos.append((pid, sinal))),
                [100, 101, 102],
            )
            self.assertEqual(mortos, [(100, bg.SINAL_DE_MORTE), (101, bg.SINAL_DE_MORTE),
                                      (102, bg.SINAL_DE_MORTE)])

    def test_as_listas_vem_da_configuracao(self) -> None:
        self.assertEqual(
            bg.listas_da_configuracao({
                "KAMBA_BREAKGLASS_SERVICOS_OPERACAO": "gwy,agr",
                "KAMBA_BREAKGLASS_SERVICOS_CONTENTOR": "",
            }),
            bg.Listas(operacao=("gwy", "agr"), contentor=()),
        )
        self.assertEqual(bg.listas_da_configuracao({}), bg.Listas())

    def test_o_fim_reinicia_so_o_que_esta_na_lista_e_mesmo_depois_do_prazo(self) -> None:
        with tempfile.TemporaryDirectory() as raiz:
            pasta = os.path.join(raiz, "sessoes")
            sessao_aberta = bg.sessao_do_pedido(_pedido("SHA256:x", perfil="revisao"))
            sessao_aberta = dataclasses_replace(
                sessao_aberta, prazo=datetime.now(timezone.utc) - timedelta(minutes=1)
            )
            bg.publicar_sessao(pasta, sessao_aberta)
            for servico in ("gwy", "postgres", "fora", "gwy"):
                bg.anotar_entrada(pasta, sessao_aberta.sessao, servico)
            with self.assertRaises(bg.PedidoInvalido):
                bg.anotar_entrada(pasta, sessao_aberta.sessao, "../x")
            self.assertEqual(
                bg.entradas_da_sessao(pasta, sessao_aberta.sessao), ("fora", "gwy", "postgres")
            )
            with open(os.path.join(pasta, f"{sessao_aberta.sessao}.entradas"), encoding="utf-8") as f:
                self.assertEqual(f.read().splitlines(), ["gwy", "postgres", "fora"],
                                 "uma linha por servico")
            linhas: list = []
            reiniciados: list = []
            registos: list = []
            with self.assertRaises(bg.FimIncompleto) as falhou:
                bg.fim_da_sessao(
                    sessao_aberta, pasta, bg.Listas(contentor=("gwy", "postgres")),
                    lambda *a: linhas.append(a), lambda s: reiniciados.append(s) or 0,
                    terminar=lambda _s: [], registar=lambda *a: registos.append(a),
                )
            self.assertEqual(str(falhou.exception), "fora, postgres")
            self.assertNotIsInstance(falhou.exception, bg.RegistoLocalFalhou)
            self.assertEqual(registos, [(sessao_aberta.sessao, ["fora", "postgres"])])
            self.assertEqual(reiniciados, ["gwy"])
            self.assertEqual(
                linhas,
                [("breakglass.action", "SHA256:x", sessao_aberta.entidade,
                  bg.resumo_da_accao(sessao_aberta, bg.PedidoDeAccao("reiniciar", "gwy")))],
            )
            self.assertEqual(os.listdir(pasta), [])

    def test_o_fim_reinicia_mesmo_que_o_terminar_falhe_e_o_estado_sai(self) -> None:
        with tempfile.TemporaryDirectory() as raiz:
            pasta = os.path.join(raiz, "sessoes")
            sessao_aberta = bg.sessao_do_pedido(_pedido("SHA256:x", perfil="revisao"))
            bg.publicar_sessao(pasta, sessao_aberta)
            bg.anotar_entrada(pasta, sessao_aberta.sessao, "gwy")
            reiniciados: list = []

            def terminar(_s):
                raise OSError("/proc ilegivel")

            with self.assertRaises(OSError):
                bg.fim_da_sessao(
                    sessao_aberta, pasta, bg.Listas(contentor=("gwy",)), lambda *a: None,
                    lambda s: reiniciados.append(s) or 0, terminar=terminar,
                )
            self.assertEqual(reiniciados, ["gwy"])
            self.assertEqual(os.listdir(pasta), [])

    def test_entradas_acima_do_tecto_recusam_e_nao_se_cortam(self) -> None:
        with tempfile.TemporaryDirectory() as raiz:
            identificador = uuid.uuid4().hex
            with open(os.path.join(raiz, f"{identificador}.entradas"), "w", encoding="utf-8") as f:
                f.write("gwy\n" * (bg.LEITURA_MAXIMA // 4) + "idx\n")
            with self.assertRaises(bg.PedidoInvalido):
                bg.entradas_da_sessao(raiz, identificador)

    def test_o_fim_do_host_cala_os_sinais_antes_de_tudo(self) -> None:
        with tempfile.TemporaryDirectory() as raiz:
            ordem: list = []
            pedido = _pedido("SHA256:x", perfil="revisao")
            bg.fim_do_host(
                raiz, bg.Listas(), lambda *a: None, lambda s: (lambda p, seg: 0),
                terminar=lambda _s: ordem.append("terminar"), antes=lambda: ordem.append("antes"),
            )(pedido)
            self.assertEqual(ordem, ["antes", "terminar"])

    def test_com_o_terminar_e_o_registo_a_falhar_a_saida_e_a_do_registo(self) -> None:
        """KAM-308: o `terminar` falha e o registo local tambem; a falha do
        registo nao se perde atras da do `terminar`, e o estado sai."""
        with tempfile.TemporaryDirectory() as raiz:
            pasta = os.path.join(raiz, "sessoes")
            sessao_aberta = bg.sessao_do_pedido(_pedido("SHA256:x", perfil="revisao"))
            bg.publicar_sessao(pasta, sessao_aberta)
            bg.anotar_entrada(pasta, sessao_aberta.sessao, "gwy")

            def terminar(_s):
                raise OSError("/proc ilegivel")

            def registar(*_a):
                raise OSError("o journald nao responde")

            with self.assertRaises(bg.RegistoLocalFalhou) as falhou:
                bg.fim_da_sessao(
                    sessao_aberta, pasta, bg.Listas(contentor=("gwy",)), lambda *a: None,
                    lambda s: 1, terminar=terminar, registar=registar,
                )
            self.assertEqual(falhou.exception.codigo, bg.SAIDA_SEM_REGISTO_LOCAL)
            self.assertEqual(os.listdir(pasta), [])

    def test_a_saida_da_sessao_segue_a_falha_do_fim(self) -> None:
        """E a linha de fecho que falta passa a frente de tudo (70)."""
        def fecho_falha(accao_, *_resto):
            if accao_ == bg.ACCAO_FECHAR:
                raise ConnectionError("a base caiu")

        for nome, falha, gravar, esperado in (
            ("registo", bg.RegistoLocalFalhou("gwy"), lambda *a: None, bg.SAIDA_SEM_REGISTO_LOCAL),
            ("incompleto", bg.FimIncompleto("gwy"), lambda *a: None, bg.SAIDA_FIM_INCOMPLETO),
            ("outra", OSError("o estado nao saiu"), lambda *a: None, bg.SAIDA_FIM_INCOMPLETO),
            ("fecho-sem-linha", bg.RegistoLocalFalhou("gwy"), fecho_falha, bg.SAIDA_FECHO_SEM_REGISTO),
        ):
            with self.subTest(nome), open(os.devnull, "w", encoding="utf-8") as nada:
                def retirar(_p, falha=falha):
                    raise falha

                self.assertEqual(
                    bg.sessao(_pedido("SHA256:x"), gravar, lambda s: 0, retirar=retirar, erro=nada),
                    esperado,
                )

    def test_a_entrada_do_journald_so_tem_a_sessao_e_os_servicos(self) -> None:
        identificador = uuid.uuid4().hex
        dados = bg.entrada_do_journald(identificador, ["agr", "gwy"])
        campos = dict(linha.split("=", 1) for linha in dados.decode("ascii").splitlines())
        self.assertEqual(
            campos,
            {
                "MESSAGE": f"break-glass: a sessao {identificador} fechou com servicos "
                           "por reiniciar: agr,gwy",
                "PRIORITY": "3",
                "SYSLOG_IDENTIFIER": "kamba-breakglass",
                "KAMBA_BREAKGLASS_SESSAO": identificador,
                "KAMBA_BREAKGLASS_POR_REINICIAR": "agr,gwy",
            },
        )
        self.assertTrue(dados.endswith(b"\n"))

    def test_a_entrada_do_journald_recusa_o_que_nao_e_das_formas_fechadas(self) -> None:
        for nome, identificador, servicos in (
            ("sessao-curta", "abc", ["gwy"]),
            ("sem-servicos", uuid.uuid4().hex, []),
            ("campo-a-mais", uuid.uuid4().hex, ["gwy\nPRIORITY=7"]),
            ("fim-de-linha-no-servico", uuid.uuid4().hex, ["gwy\n"]),
            ("fim-de-linha-na-sessao", uuid.uuid4().hex + "\n", ["gwy"]),
            ("maiusculas", uuid.uuid4().hex, ["GWY"]),
        ):
            with self.subTest(nome), self.assertRaises(bg.PedidoInvalido):
                bg.entrada_do_journald(identificador, servicos)

    def test_o_envio_ao_journald_chega_ao_socket_e_falha_sem_ele(self) -> None:
        """Um *socket* de datagramas como o do *journald*, numa pasta temporaria.
        Sem *socket* no destino, o envio levanta `OSError`, que o fim conta como
        registo falhado. A recepcao so se mede onde ha `AF_UNIX` de
        datagramas (Linux, o CI e o host)."""
        import socket

        with tempfile.TemporaryDirectory() as raiz:
            with self.assertRaises(OSError):
                bg.enviar_ao_journald(b"MESSAGE=x\n", os.path.join(raiz, "nao-ha"))
            if sys.platform.startswith("linux"):
                destino = os.path.join(raiz, "socket")
                with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as journald:
                    journald.bind(destino)
                    dados = bg.entrada_do_journald(uuid.uuid4().hex, ["gwy"])
                    bg.enviar_ao_journald(dados, destino)
                    self.assertEqual(journald.recv(4096), dados)

    def test_um_reinicio_que_falha_conta_como_por_fazer(self) -> None:
        sessao_aberta = bg.sessao_do_pedido(_pedido("SHA256:x", perfil="revisao"))

        def rebenta(_s):
            raise subprocess.TimeoutExpired("docker", 1)

        for nome, reiniciar in (("codigo", lambda s: 1), ("excepcao", rebenta)):
            with self.subTest(nome):
                self.assertEqual(
                    bg.reiniciar_no_fecho(sessao_aberta, ("gwy",), bg.Listas(contentor=("gwy",)),
                                          lambda *a: None, reiniciar),
                    ["gwy"],
                )


class TestOModuloDoHost(unittest.TestCase):
    """O `host-base` e o portao dizem o mesmo (KAM-263). Le os ficheiros, sem host."""

    MODULO = RAIZ / "infra" / "modules" / "host-base"

    def test_o_sudoers_tem_as_accoes_do_portao_e_nenhum_coringa(self) -> None:
        principal = (self.MODULO / "main.tf").read_text(encoding="utf-8")
        accoes = set(re.findall(r'\$\{local\.programa_breakglass\} ([a-z]+)', principal))
        self.assertEqual(accoes, set(bg.ACCOES_DA_SESSAO))
        modelo = (self.MODULO / "cloud-init.yaml.tftpl").read_text(encoding="utf-8")
        [sudoers] = re.findall(r"path: /etc/sudoers\.d/kamba-breakglass\n(.*?)\n\n", modelo, re.S)
        self.assertNotIn("*", sudoers)
        self.assertEqual(sudoers.count("env_keep"), 1)
        self.assertIn("Defaults!KAMBA_BREAKGLASS env_keep", sudoers)

    def test_corre_no_python_3_8_do_primeiro_servidor(self) -> None:
        """KAM-605: um `zip(strict=True)` e um `removeprefix` passaram a revisao, e rebentavam a meio de uma accao. Correu-se
        tambem num 3.8 verdadeiro (`docs/evidencia/KAM-605.md` §3)."""
        arvore = ast.parse((self.MODULO / "kamba_breakglass.py").read_text(encoding="utf-8"), feature_version=(3, 8))
        for no in ast.walk(arvore):
            if isinstance(no, ast.Attribute):
                self.assertNotIn(no.attr, ("removeprefix", "removesuffix", "UTC"), f"linha {no.lineno}")
            if isinstance(no, ast.Call) and getattr(no.func, "id", "") == "zip":
                self.assertEqual(no.keywords, [], f"linha {no.lineno}")

    def test_a_base_fica_fora_da_entrada_nos_dois_lados(self) -> None:
        variaveis = (self.MODULO / "variables.tf").read_text(encoding="utf-8")
        [omissao] = re.findall(
            r'variable "servicos_de_contentor" \{.*?default = \[(.*?)\]', variaveis, re.S
        )
        for servico in bg.SERVICOS_SEM_ENTRADA:
            self.assertNotIn(f'"{servico}"', omissao)
            self.assertIn(f'!contains(var.servicos_de_contentor, "{servico}")', variaveis)

    def test_nenhuma_conta_do_host_le_o_diario_do_sistema(self) -> None:
        """KAM-308: o registo local fica no diario do sistema, que so root e os
        grupos `adm`, `systemd-journal` e `wheel` leem. Nenhuma conta com nome
        do `cloud-init` esta neles. (As que tem `docker` ou `sudo`, e a conta
        por omissao da imagem, ja sao root por outro caminho.)"""
        modelo = (self.MODULO / "cloud-init.yaml.tftpl").read_text(encoding="utf-8")
        [contas] = re.findall(r"\nusers:\n(.*?)\n# ---", modelo, re.S)
        grupos = set()
        for lista in re.findall(r"groups: \[(.*?)\]", contas):
            grupos.update(g.strip() for g in lista.split(","))
        self.assertTrue(grupos, "o ensaio nao leu os grupos das contas")
        self.assertEqual(grupos & {"adm", "systemd-journal", "wheel"}, set())

    def test_o_cofre_e_lido_pelo_slug_da_configuracao(self) -> None:
        """KAM-342: as configuracoes dos projectos Doppler chamam-se `stg` e `prd`."""
        principal = (self.MODULO / "main.tf").read_text(encoding="utf-8")
        [tabela] = re.findall(r"configuracao_do_cofre = \{(.*?)\}\[var\.ambiente\]", principal)
        self.assertEqual(
            dict(re.findall(r'(\w+) = "(\w+)"', tabela)),
            {"dev": "dev", "staging": "stg", "prod": "prd"},
        )
        self.assertIn("configuracao_do_cofre           = local.configuracao_do_cofre", principal)
        modelo = (self.MODULO / "cloud-init.yaml.tftpl").read_text(encoding="utf-8")
        pedidos = re.findall(r"doppler secrets get [^\n]*", modelo)
        self.assertEqual(len(pedidos), 2, "o WireGuard e o break-glass")
        for pedido in pedidos:
            self.assertIn("--config '${configuracao_do_cofre}'", pedido)
        # Nenhum outro pedido ao cofre, de outra forma, leva o nome do ambiente.
        for linha in modelo.splitlines():
            if "doppler " in linha and not linha.lstrip().startswith(("#", "echo")):
                self.assertNotIn("${ambiente}", linha)

    def test_o_perfil_de_revisao_so_existe_em_staging_nos_dois_lados(self) -> None:
        self.assertEqual(bg.AMBIENTES_DO_PERFIL["revisao"], ("staging",))
        variaveis = (self.MODULO / "variables.tf").read_text(encoding="utf-8")
        self.assertIn('var.ambiente != "prod" || alltrue([for c in var.chaves_ssh_de_breakglass : '
                      'c.perfil != "revisao"])', variaveis)
        principal = (self.MODULO / "main.tf").read_text(encoding="utf-8")
        self.assertIn('var.ambiente == "staging" ? var.servicos_de_contentor : []', principal)

    def test_a_pessoa_e_do_perfil_de_pagamentos_nos_dois_lados(self) -> None:
        """KAM-484: a mesma forma do codigo, e a linha que o portao sabe ler."""
        variaveis = (self.MODULO / "variables.tf").read_text(encoding="utf-8")
        self.assertIn('contains(["operacao", "revisao", "pagamentos", "nomes", "documentos"], c.perfil)', variaveis)
        self.assertEqual(set(bg.ACCOES_DO_PERFIL), {"operacao", "revisao", "pagamentos", "nomes", "documentos"})
        self.assertIn(f'contains(["pagamentos", "nomes", "documentos"], c.perfil) ? can(regex("^{bg._PESSOA.pattern}$", c.pessoa)) : c.pessoa == ""', variaveis)
        modelo = (self.MODULO / "cloud-init.yaml.tftpl").read_text(encoding="utf-8")
        self.assertIn('"${chave.perfil}:${chave.pessoa}"} ${chave.chave}', modelo)

    def test_o_portao_do_host_procura_a_base_no_k3s(self) -> None:
        """KAM-613: sem o espaco, o portao pedia ao Docker um contentor que o servidor nao tem."""
        principal = (self.MODULO / "main.tf").read_text(encoding="utf-8")
        self.assertRegex(principal, r'espaco_da_base +=.*"kamba-\$\{var\.ambiente\}"')
        self.assertRegex(principal, r'contentor_da_base += "postgres"')
        modelo = (self.MODULO / "cloud-init.yaml.tftpl").read_text(encoding="utf-8")
        self.assertIn("\n      KAMBA_BREAKGLASS_ESPACO=${espaco_da_base}\n", modelo)


class TestLigacoesReservadas(ComBase):
    """KAM-308: o `kamba_breakglass` liga pelas ligacoes que a base reserva."""

    COMPOSE = RAIZ / "infra" / "compose"

    def test_a_reserva_e_a_mesma_em_staging_em_prod_e_no_gate(self) -> None:
        """Os dois *compose*, o manifesto gerado do k3s de `staging` e o gate."""
        for ficheiro in (
            self.COMPOSE / "docker-compose.staging.yml",
            self.COMPOSE / "docker-compose.prod.yml",
            RAIZ / "infra" / "k3s" / "staging" / "manifestos" / "postgres.yaml",
        ):
            with self.subTest(ficheiro.name):
                texto = ficheiro.read_text(encoding="utf-8")
                self.assertEqual(
                    re.findall(r'^\s+- "?reserved_connections=(\d+)"?$', texto, re.M),
                    [str(gate_bd.LIGACOES_RESERVADAS)],
                )
        [(valor,)] = self.consultar("SHOW reserved_connections")
        self.assertEqual(int(valor), gate_bd.LIGACOES_RESERVADAS,
                         "a base do ensaio nao tem a reserva do gate_bd")

    def test_o_papel_pertence_por_heranca_e_sem_set_role(self) -> None:
        self.assertEqual(
            self.consultar(
                "SELECT a.admin_option, a.inherit_option, a.set_option FROM pg_auth_members a "
                "JOIN pg_roles g ON g.oid = a.roleid JOIN pg_roles m ON m.oid = a.member "
                "WHERE g.rolname = 'pg_use_reserved_connections' AND m.rolname = %s",
                (bg.PAPEL,),
            ),
            [(False, True, False)],
        )
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, self.ligar("breakglass").cursor(),
            "SET ROLE pg_use_reserved_connections",
        )

    def test_o_bootstrap_repoe_a_pertenca_e_as_opcoes(self) -> None:
        admin = ligacao.ligar("admin")
        admin.autocommit = True
        self.addCleanup(admin.close)
        c = admin.cursor()
        self.addCleanup(bootstrap.aplicar)
        c.execute(f"REVOKE pg_use_reserved_connections FROM {bg.PAPEL}")
        self.assertIn(
            f"pertenca garantida: {bg.PAPEL} pertence a pg_use_reserved_connections",
            bootstrap.aplicar(),
        )
        c.execute(f"GRANT pg_use_reserved_connections TO {bg.PAPEL} WITH ADMIN OPTION, SET TRUE")
        feito = bootstrap.aplicar()
        self.assertEqual(sum("pertenca revogada" in linha for linha in feito), 1)
        self.test_o_papel_pertence_por_heranca_e_sem_set_role()

    def test_com_as_ligacoes_dos_servicos_esgotadas_o_portao_ainda_liga(self) -> None:
        """Abre ligacoes do `kamba_app` ate a base recusar a seguinte com 53300.
        Ai, o `kamba_batch` tambem e recusado, e o `kamba_breakglass` liga e
        tem o `EXECUTE` da porta (a escrita mede-se nos ensaios do KAM-263)."""
        abertas: list = []

        def fechar_todas() -> None:
            for conexao in abertas:
                conexao.close()

        self.addCleanup(fechar_todas)
        [(maximo,)] = self.consultar("SHOW max_connections")
        recusa = None
        for _ in range(int(maximo) + 1):
            try:
                abertas.append(ligacao.ligar("app"))
            except Exception as erro:  # noqa: BLE001 - o codigo confere-se abaixo
                recusa = erro
                break
        self.assertIsNotNone(recusa, "a base nunca recusou uma ligacao do kamba_app")
        self.assertEqual(sqlstate(recusa), "53300", recusa)
        self.assertIn("pg_use_reserved_connections", str(recusa))
        with self.assertRaises(Exception) as servico:
            abertas.append(ligacao.ligar("batch"))
        self.assertEqual(sqlstate(servico.exception), "53300")
        portao = ligacao.ligar("breakglass")
        abertas.append(portao)
        cursor = portao.cursor()
        cursor.execute(
            "SELECT has_function_privilege(current_user, "
            "'platform.breakglass_registar(text, text, text, bytea)', 'EXECUTE')"
        )
        self.assertEqual(cursor.fetchone()[0], True)


def dataclasses_replace(objecto, **mudar):
    import dataclasses

    return dataclasses.replace(objecto, **mudar)


class TestDowngradeDoBreakglass(unittest.TestCase):
    """O `downgrade` recusa com uma linha `breakglass.close`, e sem ela desce e volta."""

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        if not em_head():
            alembic_ok("upgrade", "head")

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _admin(self):
        conexao = ligacao.ligar("admin")
        self.addCleanup(conexao.close)
        return conexao

    def _estado(self) -> tuple[bool, int, int]:
        """(o dominio tem o fecho, quantas portas, quantas politicas do dono)."""
        c = self._admin().cursor()
        c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'audit_log_action'")
        dominio = "'breakglass.close'" in c.fetchone()[0]
        c.execute("SELECT count(*) FROM pg_proc WHERE proname = 'breakglass_registar'")
        portas = c.fetchone()[0]
        c.execute("SELECT count(*) FROM pg_policies WHERE policyname = 'breakglass_registo'")
        return dominio, portas, c.fetchone()[0]

    def test_com_um_fecho_recusa_e_sem_ele_desce_e_volta(self) -> None:
        revisao, abaixo = _revisao()
        conexao = self._admin()
        c = conexao.cursor()
        c.execute(
            "SELECT last_hash FROM platform.audit_heads WHERE chave = %s::uuid", (CHAVE_DA_PLATAFORMA,)
        )
        linha = c.fetchone()
        cabeca = None if linha is None else bytes(linha[0])
        conexao.rollback()
        actor = _actor()
        bg.gravar_por_ligacao(lambda: ligacao.ligar("breakglass"))(
            "breakglass.close", actor, "staging/h", _sha("descida")
        )
        try:
            resultado = alembic("downgrade", abaixo)
            self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
            self.assertIn(f"downgrade da {revisao} recusado", resultado.stderr)
            self.assertEqual(self._estado(), (True, 1, 1), "a revisao ficou, com a linha")
        finally:
            if not em_head():
                alembic_ok("upgrade", "head")
            _desligar(c)
            c.execute("DELETE FROM platform.audit_log WHERE actor_id = %s", (actor,))
            _religar(c)
            if cabeca is None:
                c.execute("DELETE FROM platform.audit_heads WHERE chave = %s::uuid", (CHAVE_DA_PLATAFORMA,))
            else:
                c.execute(
                    "UPDATE platform.audit_heads SET last_hash = %s WHERE chave = %s::uuid",
                    (cabeca, CHAVE_DA_PLATAFORMA),
                )
            conexao.commit()
        alembic_ok("downgrade", abaixo)
        try:
            self.assertEqual(self._estado(), (False, 0, 0))
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self._estado(), (True, 1, 1))


class TestDowngradeDaAccao(unittest.TestCase):
    """O `downgrade` da `0099` recusa com uma linha `breakglass.action`, e sem ela desce e volta."""

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        if not em_head():
            alembic_ok("upgrade", "head")

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _admin(self):
        conexao = ligacao.ligar("admin")
        self.addCleanup(conexao.close)
        return conexao

    def _estado(self) -> tuple[bool, set[str], set[str], int]:
        """(o dominio tem a accao, a lista da porta, a lista da politica, quem executa)."""
        c = self._admin().cursor()
        c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'audit_log_action'")
        dominio = "'breakglass.action'" in c.fetchone()[0]
        c.execute("SELECT prosrc FROM pg_proc WHERE proname = 'breakglass_registar'")
        porta = set(re.findall(r"'(breakglass\.[a-z]+)'", c.fetchone()[0]))
        c.execute("SELECT with_check FROM pg_policies WHERE policyname = 'breakglass_registo'")
        politica = set(re.findall(r"'(breakglass\.[a-z]+)'", c.fetchone()[0]))
        c.execute(
            "SELECT has_function_privilege('kamba_breakglass', "
            "'platform.breakglass_registar(text, text, text, bytea)', 'EXECUTE')::int"
        )
        return dominio, porta, politica, c.fetchone()[0]

    def test_com_uma_accao_recusa_e_sem_ela_desce_e_volta(self) -> None:
        revisao, abaixo = _revisao("breakglass_por_perfil")
        tres = {"breakglass.open", "breakglass.close", "breakglass.action"}
        duas = tres - {"breakglass.action"}
        self.assertEqual(self._estado(), (True, tres, tres, 1))
        conexao = self._admin()
        c = conexao.cursor()
        c.execute(
            "SELECT last_hash FROM platform.audit_heads WHERE chave = %s::uuid", (CHAVE_DA_PLATAFORMA,)
        )
        linha = c.fetchone()
        cabeca = None if linha is None else bytes(linha[0])
        conexao.rollback()
        actor = _actor()
        bg.gravar_por_ligacao(lambda: ligacao.ligar("breakglass"))(
            "breakglass.action", actor, "staging/h", _sha("descida")
        )
        try:
            resultado = alembic("downgrade", abaixo)
            self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
            self.assertIn(f"downgrade da {revisao} recusado", resultado.stderr)
            self.assertEqual(self._estado(), (True, tres, tres, 1), "a revisao ficou, com a linha")
        finally:
            if not em_head():
                alembic_ok("upgrade", "head")
            _desligar(c)
            c.execute("DELETE FROM platform.audit_log WHERE actor_id = %s", (actor,))
            _religar(c)
            if cabeca is None:
                c.execute("DELETE FROM platform.audit_heads WHERE chave = %s::uuid", (CHAVE_DA_PLATAFORMA,))
            else:
                c.execute(
                    "UPDATE platform.audit_heads SET last_hash = %s WHERE chave = %s::uuid",
                    (cabeca, CHAVE_DA_PLATAFORMA),
                )
            conexao.commit()
        alembic_ok("downgrade", abaixo)
        try:
            # A descida repoe a `0093`: o fecho fica, a accao sai, e o `EXECUTE` fica.
            self.assertEqual(self._estado(), (False, duas, duas, 1))
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self._estado(), (True, tres, tres, 1))


if __name__ == "__main__":
    unittest.main()
