"""O gerador e o *lint* dos aliases (KAM-030, criterio 7).

O criterio 7 diz: «Alterar o modelo atras de um alias exige *bump* SemVer em
`llm/aliases.yaml` e passa pelo Gate 13; CI falha se o *hash* do ficheiro mudar
sem nova versao». A segunda metade e o que estas baterias medem; a primeira — o
Gate 13, eval golden PT-AO — **nao existe** e nasce com o KAM-040.

**O canario que importa:** `test_conteudo_mudado_sem_bump_falha`. Sem ele, um
*lint* que devolvesse sempre `[]` passava, e era exactamente o que a primeira
versao deste mecanismo fazia — o *hash* incluia a `versao` no texto que
hasheava, pelo que «mudou o conteudo e nao a versao» nunca se distinguia de
«mudou a versao». Esta e a razao de `test_o_hash_nao_depende_da_versao`.
"""

from __future__ import annotations

import pathlib
import re
import shutil
import tempfile
import unittest

import llm_config
from llm_config import cli as llm_cli


def _raiz_do_repositorio() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[3]


class _ComCopia(unittest.TestCase):
    """Cada bateria trabalha numa copia da arvore: nada toca no repositorio."""

    def setUp(self) -> None:
        origem = _raiz_do_repositorio()
        self.raiz = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)
        (self.raiz / "llm").mkdir()
        (self.raiz / "ci").mkdir()
        shutil.copy(origem / "llm" / "aliases.yaml", self.raiz / "llm" / "aliases.yaml")
        shutil.copy(origem / "llm" / "precos.yaml", self.raiz / "llm" / "precos.yaml")
        self._escrever_calado()

    def _escrever_calado(self) -> None:
        """O `escrever` diz o que fez; vinte e duas baterias dizem-no vinte e duas vezes."""
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            llm_cli.escrever(self.raiz)

    def _texto(self, rel: str) -> str:
        return (self.raiz / rel).read_text(encoding="utf-8")

    def _reescrever(self, rel: str, velho: str, novo: str) -> None:
        caminho = self.raiz / rel
        texto = caminho.read_text(encoding="utf-8")
        self.assertIn(velho, texto)
        caminho.write_bytes(texto.replace(velho, novo, 1).encode("utf-8"))


class TestOEstadoGeradoEstaEmDia(_ComCopia):
    def test_depois_de_escrever_esta_conforme(self) -> None:
        self.assertEqual(llm_cli.check(self.raiz), [])

    def test_a_config_apagada_e_achado(self) -> None:
        (self.raiz / llm_config.CONFIG).unlink()
        achados = llm_cli.check(self.raiz)
        self.assertTrue(any(llm_config.CONFIG in a for a in achados))

    def test_o_lock_apagado_e_achado(self) -> None:
        (self.raiz / llm_config.LOCK).unlink()
        achados = llm_cli.check(self.raiz)
        self.assertTrue(any(llm_config.LOCK in a for a in achados))

    def test_a_config_editada_a_mao_e_achado(self) -> None:
        """O proxy serviria um modelo que o artefacto versionado nao nomeia."""
        self._reescrever(llm_config.CONFIG, "timeout: 20", "timeout: 99")
        self.assertTrue(llm_cli.check(self.raiz))


class TestOBumpSemVer(_ComCopia):
    """Criterio 7, a parte que existe."""

    def _versao(self) -> str:
        """A linha da `versao` **actual** do ficheiro copiado.

        Lida e nao escrita: os ensaios fixavam `versao: "1.0.0"`, e o primeiro
        *bump* do ficheiro real (KAM-189) partia-os por uma razao que nao era
        deles.
        """
        linha = re.search(r'^versao: "[^"]*"$', self._texto("llm/aliases.yaml"), re.M)
        assert linha is not None
        return linha.group(0)

    def test_conteudo_mudado_sem_bump_falha(self) -> None:
        """O canario central deste ticket."""
        self._reescrever("llm/aliases.yaml", "    timeout: 8", "    timeout: 9")
        achados = llm_cli.check(self.raiz)
        self.assertTrue(achados)
        self.assertTrue(
            any("bump" in a.lower() or "versao" in a.lower() for a in achados),
            f"a mensagem tem de dizer o que fazer: {achados}",
        )

    def test_o_escrever_recusa_se_faltar_o_bump(self) -> None:
        """**O canario central do critério 7**, e o achado 1 da revisao adversarial.

        A primeira versao do `escrever` reescrevia o *lock* com a `versao`
        actual e o *hash* novo, pelo que o fluxo que a documentacao manda seguir
        — «mude o alias, corra `escrever`» — deixava o `check` **conforme sem
        *bump* nenhum**: trocar `por_decidir` por um modelo a serio e correr
        `escrever` dava exit 0 com a versao em 1.0.0, e o proxy passava a servir
        um modelo que o artefacto versionado nunca nomeou. O que o *lint*
        apanhava era «esqueceu-se de regenerar», que e outra coisa.
        """
        self._reescrever(
            "llm/aliases.yaml", "    modelo: por_decidir", "    modelo: claude-sonnet-5-5"
        )
        with self.assertRaises(llm_config.BumpEmFalta) as apanhado:
            self._escrever_calado()
        self.assertIn("bump", str(apanhado.exception).lower())
        # E **nao escreveu nada**: o `check` continua a acusar, em vez de passar.
        self.assertTrue(llm_cli.check(self.raiz))

    def test_o_escrever_pela_cli_devolve_1_quando_falta_o_bump(self) -> None:
        import contextlib
        import io

        self._reescrever(
            "llm/aliases.yaml", "    modelo: por_decidir", "    modelo: claude-sonnet-5-5"
        )
        erro = io.StringIO()
        with contextlib.redirect_stderr(erro):
            codigo = llm_cli.main(["--root", str(self.raiz), "escrever"])
        self.assertEqual(codigo, 1)
        self.assertIn("versao", erro.getvalue().lower())

    def test_o_escrever_passa_quando_so_o_gerado_esta_atrasado(self) -> None:
        """O caso legitimo: o conteudo nao mudou, so o ficheiro gerado faltava."""
        (self.raiz / llm_config.CONFIG).unlink()
        self._escrever_calado()
        self.assertEqual(llm_cli.check(self.raiz), [])

    def test_conteudo_mudado_com_bump_e_lock_novo_passa(self) -> None:
        self._reescrever("llm/aliases.yaml", "    timeout: 8", "    timeout: 9")
        self._reescrever("llm/aliases.yaml", self._versao(), 'versao: "99.0.0"')
        self._escrever_calado()
        self.assertEqual(llm_cli.check(self.raiz), [])

    def test_versao_mudada_sem_lock_novo_falha(self) -> None:
        """Subir a versao e metade: o *lock* tem de ir no mesmo *commit*."""
        self._reescrever("llm/aliases.yaml", self._versao(), 'versao: "99.0.0"')
        self.assertTrue(llm_cli.check(self.raiz))

    def test_o_hash_nao_depende_da_versao(self) -> None:
        """Com a versao dentro do hash, o mecanismo nao distinguia nada.

        Era o defeito da primeira versao: o cabecalho gerado nomeia a `versao`, e
        hashear o texto inteiro punha-a dentro do hash.
        """
        antes = llm_config.impressao(llm_config.ler(self.raiz))
        self._reescrever("llm/aliases.yaml", self._versao(), 'versao: "98.0.0"')
        depois = llm_config.impressao(llm_config.ler(self.raiz))
        self.assertEqual(antes, depois)

    def test_uma_versao_que_nao_e_semver_e_recusada(self) -> None:
        self._reescrever("llm/aliases.yaml", self._versao(), 'versao: "ultima"')
        with self.assertRaises(llm_config.AliasesInvalidos):
            llm_cli.check(self.raiz)


class TestOTectoDeResposta(_ComCopia):
    """KAM-189: o `max_tokens` por alias, obrigatorio nos papeis que geram texto."""

    def test_o_ficheiro_real_tem_tecto_nos_papeis_de_texto(self) -> None:
        dados = llm_config.ler(self.raiz)
        for alias in dados["aliases"]:
            with self.subTest(alias=alias["nome"]):
                if alias["papel"] in llm_config.PAPEIS_COM_TECTO:
                    self.assertIsInstance(alias["max_tokens"], int)
                    self.assertGreater(alias["max_tokens"], 0)
                else:
                    self.assertNotIn("max_tokens", alias)

    def test_sem_tecto_no_router_e_recusado(self) -> None:
        # Renomear a chave e tira-la: as chaves de um alias nao sao lista fechada.
        self._reescrever("llm/aliases.yaml", "    max_tokens: 16", "    max_tokenz: 16")
        with self.assertRaises(llm_config.AliasesInvalidos) as apanhado:
            llm_config.ler(self.raiz)
        self.assertIn("max_tokens", str(apanhado.exception))

    def test_um_tecto_que_nao_e_inteiro_positivo_e_recusado(self) -> None:
        for valor in ("0", "-5", "muitos", "true"):
            with self.subTest(valor=valor):
                self._reescrever("llm/aliases.yaml", "    max_tokens: 16", f"    max_tokens: {valor}")
                with self.assertRaises(llm_config.AliasesInvalidos):
                    llm_config.ler(self.raiz)
                self._reescrever("llm/aliases.yaml", f"    max_tokens: {valor}", "    max_tokens: 16")

    def test_um_tecto_no_embed_e_recusado(self) -> None:
        self._reescrever(
            "llm/aliases.yaml", "    papel: embed", "    papel: embed\n    max_tokens: 16"
        )
        with self.assertRaises(llm_config.AliasesInvalidos):
            llm_config.ler(self.raiz)

    def test_mudar_o_tecto_sem_bump_falha(self) -> None:
        """O tecto entra no *hash* do *lock*: muda-lo e um *release*."""
        self._reescrever("llm/aliases.yaml", "    max_tokens: 16", "    max_tokens: 4096")
        self.assertTrue(llm_cli.check(self.raiz))
        with self.assertRaises(llm_config.BumpEmFalta):
            self._escrever_calado()


class TestAValidacaoDosAliases(_ComCopia):
    def test_um_fornecedor_fora_do_inventario_e_recusado(self) -> None:
        self._reescrever("llm/aliases.yaml", "    fornecedor: openai", "    fornecedor: cohere")
        with self.assertRaises(llm_config.AliasesInvalidos) as apanhado:
            llm_config.ler(self.raiz)
        self.assertIn("subprocessadores", str(apanhado.exception))

    def test_um_declarada_sem_credor_e_recusado(self) -> None:
        self._reescrever("llm/aliases.yaml", "    credor: KAM-040\n    razao:", "    razao:")
        with self.assertRaises(llm_config.AliasesInvalidos) as apanhado:
            llm_config.ler(self.raiz)
        self.assertIn("credor", str(apanhado.exception))

    def test_um_papel_fora_da_lista_e_recusado(self) -> None:
        self._reescrever("llm/aliases.yaml", "    papel: router", "    papel: encaminhador")
        with self.assertRaises(llm_config.AliasesInvalidos):
            llm_config.ler(self.raiz)

    def test_duas_linhas_com_a_mesma_ordem_sao_recusadas(self) -> None:
        self._reescrever("llm/aliases.yaml", "    ordem: 2", "    ordem: 1")
        with self.assertRaises(llm_config.AliasesInvalidos) as apanhado:
            llm_config.ler(self.raiz)
        self.assertIn("ordem", str(apanhado.exception))

    def test_dois_fornecedores_iguais_no_mesmo_alias_sao_recusados(self) -> None:
        """O achado 6 da revisao adversarial, e custava vinte vezes o custo real.

        O cliente descobre quem servio pelo **prefixo** da resposta, e dois
        modelos do mesmo fornecedor colapsam nesse mapa: uma chamada servida
        pelo primeiro era gravada como o segundo, com o custo do segundo. Com
        Haiku (0,10/0,50) e Sonnet (2,00/10,00) atras do mesmo `kamba-chat`, uma
        chamada de 3000/300 ficava a 0,009000 em vez de 0,000450 — e o registo
        de transferencia apontava para o modelo errado.
        """
        self._reescrever(
            "llm/aliases.yaml",
            "    fornecedor: openai\n    modelo: por_decidir\n    chave_env: LLM_KEY_P2",
            "    fornecedor: anthropic\n    modelo: por_decidir\n    chave_env: LLM_KEY_P2",
        )
        with self.assertRaises(llm_config.AliasesInvalidos) as apanhado:
            llm_config.ler(self.raiz)
        self.assertIn("fornecedor", str(apanhado.exception))


class TestOLintDasTarifas(_ComCopia):
    """O achado 14 da revisao adversarial: o `llm/precos.yaml` nao passava por
    maquina nenhuma antes do arranque do servico — e e o ficheiro que decide o
    `custo_usd` de toda a linha de `dat.llm_call_log`."""

    def test_o_ficheiro_real_passa(self) -> None:
        self.assertEqual(llm_cli.check(self.raiz), [])

    def test_uma_tarifa_ilegivel_e_achado(self) -> None:
        """Um `O.10` com a letra O punha o AGR a sair com **7** em producao."""
        self._reescrever("llm/precos.yaml", 'entrada: "0.10"', 'entrada: "O.10"')
        achados = llm_cli.check(self.raiz)
        self.assertTrue(achados)
        self.assertTrue(
            any("precos.yaml" in a for a in achados), achados
        )

    def test_o_ficheiro_apagado_e_achado(self) -> None:
        (self.raiz / "llm" / "precos.yaml").unlink()
        self.assertTrue(any("precos.yaml" in a for a in llm_cli.check(self.raiz)))

    def test_uma_tarifa_expirada_em_uso_e_achado(self) -> None:
        """So **em uso**: a tabela e um catalogo de candidatos (KAM-040).

        Este teste poe o `gemini-3.8-flash` — a linha com `valido_ate` — atras de
        um alias, com uma data de validade ja passada, e confirma que o *lint*
        morde. Sem o «em uso», a mesma linha reprovava o *lint* a partir de
        2027-01-01 sem nenhum alias a nomear, que era a bomba de relogio que a
        primeira versao tinha.
        """
        self._reescrever(
            "llm/precos.yaml", 'valido_ate: "2026-12-31"', 'valido_ate: "2020-01-01"'
        )
        self.assertEqual(llm_cli.check(self.raiz), [], "nao esta em uso: nao morde")
        self._reescrever(
            "llm/aliases.yaml",
            "    fornecedor: google\n    modelo: por_decidir\n    chave_env: LLM_KEY_P3\n    credor: KAM-033",
            "    fornecedor: google\n    modelo: gemini-3.8-flash\n    chave_env: LLM_KEY_P3\n    credor: KAM-033",
        )
        achados = llm_cli.check(self.raiz)
        self.assertTrue(
            any("expirada" in a for a in achados), achados
        )


class TestAConfiguracaoGerada(_ComCopia):
    """O que o proxy vai ler. Os numeros do criterio 3, e o *fallback* medido."""

    def setUp(self) -> None:
        super().setUp()
        self.config = self._texto(llm_config.CONFIG)

    def test_os_tres_router_settings(self) -> None:
        for linha in ("num_retries: 1", "allowed_fails: 3", "cooldown_time: 30"):
            with self.subTest(linha=linha):
                self.assertIn(linha, self.config)

    def test_os_dois_tectos(self) -> None:
        self.assertIn("timeout: 8", self.config)
        self.assertIn("timeout: 20", self.config)

    def test_o_fallback_e_entre_grupos_distintos(self) -> None:
        """Medido: um grupo so, com `simple-shuffle`, falhou 3 de 20 corridas.

        Ver `docs/evidencia/KAM-030-litellm.md` §4. Um `fallbacks` que apontasse
        um grupo a si mesmo era decoracao.
        """
        self.assertIn("- kamba-chat: [kamba-chat-fallback2]", self.config)
        self.assertNotIn("- kamba-chat: [kamba-chat]", self.config)
        self.assertIn("model_name: kamba-chat-fallback2", self.config)

    def test_o_google_vai_como_gemini(self) -> None:
        """Medido: `google/` da `BadRequestError` na versao fixada."""
        self.assertIn("model: gemini/", self.config)
        self.assertNotIn("model: google/", self.config)

    def test_nenhum_segredo_na_config(self) -> None:
        """So nomes de variavel; o valor vive no cofre (KAM-010)."""
        self.assertIn("api_key: os.environ/", self.config)
        self.assertIn("master_key: os.environ/", self.config)
        for suspeito in ("sk-", "Bearer ", "password"):
            self.assertNotIn(suspeito, self.config)

    def test_sem_registos_de_gasto_no_proxy(self) -> None:
        """KAM-247: com base, o proxy guarda chaves e gasto, e nao uma linha por chamada."""
        self.assertIn("general_settings:\n  master_key: os.environ/", self.config)
        self.assertIn("\n  disable_spend_logs: true\n", self.config)

    def test_o_nome_da_chave_e_do_inventario(self) -> None:
        """`llm_provider_key/<provedor>`, como `ops/secrets-inventory.yaml` diz."""
        self.assertIn("os.environ/KAMBA_SECRET_LLM_PROVIDER_KEY__anthropic", self.config)
        self.assertIn("os.environ/KAMBA_SECRET_LITELLM_MASTER_KEY", self.config)

    def test_o_registo_de_mensagens_fica_desligado(self) -> None:
        self.assertIn("turn_off_message_logging: true", self.config)

    def test_e_determinista(self) -> None:
        """Duas geracoes dao o mesmo texto, senao o *lock* nunca assentava."""
        primeiro = self._texto(llm_config.CONFIG)
        self._escrever_calado()
        self.assertEqual(primeiro, self._texto(llm_config.CONFIG))

    def test_cada_alias_tem_uma_entrada_com_o_seu_nome(self) -> None:
        for alias in (
            "kamba-router", "kamba-chat", "kamba-vision", "kamba-embed", "screening-nano", "kamba-guarda"
        ):
            with self.subTest(alias=alias):
                self.assertIn(f"model_name: {alias}\n", self.config)


class TestOConjuntoDeStaging(_ComCopia):
    """Os ficheiros de `staging` passam pelo mesmo gerador e *lint* (KAM-275)."""

    STAGING = llm_config.STAGING

    def setUp(self) -> None:
        super().setUp()
        # O gerado de `prod` desta copia, escrito **antes** de haver `staging`:
        # e contra ele que o `test_os_de_prod_nao_mudam` compara, e nao contra a
        # arvore real, que a receita do gate 8 nao copia inteira (o `ci/`).
        self.prod_sem_staging = {
            rel: self._texto(rel) for rel in (llm_config.CONFIG, llm_config.LOCK)
        }
        origem = _raiz_do_repositorio() / self.STAGING.pasta
        (self.raiz / self.STAGING.pasta).mkdir()
        for nome in ("aliases.yaml", "precos.yaml"):
            shutil.copy(origem / nome, self.raiz / self.STAGING.pasta / nome)
        self._escrever_calado()

    def test_o_real_esta_em_dia(self) -> None:
        """Os ficheiros versionados de `staging` sao os que o gerador escreve."""
        raiz = _raiz_do_repositorio()
        for rel in (self.STAGING.config, self.STAGING.lock):
            with self.subTest(rel):
                self.assertEqual(self._texto(rel), (raiz / rel).read_text(encoding="utf-8"))

    def test_os_de_prod_nao_mudam(self) -> None:
        """Escrever com `staging` presente deixa o gerado de `prod` como estava sem ele."""
        for rel, antes in self.prod_sem_staging.items():
            with self.subTest(rel):
                self.assertEqual(self._texto(rel), antes)

    def test_conforme(self) -> None:
        self.assertEqual(llm_cli.check(self.raiz), [])

    def test_sem_a_fonte_de_staging_so_se_le_prod(self) -> None:
        (self.raiz / self.STAGING.aliases).unlink()
        self.assertEqual(llm_cli.check(self.raiz), [])

    def test_um_segundo_fornecedor_e_recusado(self) -> None:
        self._reescrever(
            self.STAGING.aliases,
            "  - alias: kamba-chat\n    ordem: 1\n    fornecedor: anthropic\n",
            "  - alias: kamba-chat\n    ordem: 1\n    fornecedor: openai\n",
        )
        with self.assertRaisesRegex(llm_config.AliasesInvalidos, "um so fornecedor"):
            llm_cli.check(self.raiz)

    def test_em_prod_dois_fornecedores_continuam_a_passar(self) -> None:
        dados = llm_config.ler(self.raiz)
        self.assertGreater(len({f["fornecedor"] for f in dados["fornecedores"]}), 1)

    def test_conteudo_mudado_sem_bump_falha(self) -> None:
        """O canario do criterio 7, no *lock* de `staging`."""
        self._reescrever(self.STAGING.aliases, "    timeout: 5\n", "    timeout: 6\n")
        achados = llm_cli.check(self.raiz)
        self.assertTrue(any(self.STAGING.aliases in a and "versao" in a for a in achados), achados)

    def test_o_escrever_recusa_se_faltar_o_bump(self) -> None:
        self._reescrever(self.STAGING.aliases, "    timeout: 5\n", "    timeout: 6\n")
        with self.assertRaises(llm_config.BumpEmFalta):
            llm_cli.escrever(self.raiz)

    def test_o_gerado_de_staging_editado_e_achado(self) -> None:
        self._reescrever(self.STAGING.config, "timeout: 5", "timeout: 50")
        self.assertTrue(any(self.STAGING.config in a for a in llm_cli.check(self.raiz)))

    def test_o_screening_leva_as_duas_opcoes_do_modelo(self) -> None:
        """O modelo do fundador e o que o proxy tira do pedido (KAM-275, medido)."""
        texto = self._texto(self.STAGING.config)
        entrada = texto[texto.index("  - model_name: screening-nano\n"):].split("    model_info:")[0]
        self.assertIn("model: anthropic/claude-haiku-5-5\n", entrada)
        self.assertIn('      additional_drop_params: ["temperature"]\n', entrada)
        self.assertIn('      thinking: {"type": "disabled"}\n', entrada)
        self.assertEqual(texto.count("additional_drop_params"), 2, "so no screening-nano e no kamba-vision")

    def test_prod_so_cala_o_router_e_o_guarda(self) -> None:
        # KAM-359, D1 do fundador: o `kamba-router` de prod e o Haiku 5.5, com o
        # raciocinio desligado (o tecto de 16 tokens e de uma palavra).
        texto = self._texto(llm_config.CONFIG)
        self.assertNotIn("additional_drop_params", texto)
        self.assertEqual(texto.count("thinking"), 2)
        # KAM-607: o Sonnet 5.5 do `kamba-guarda` recusa o `disabled`, e cala-se assim.
        self.assertEqual(texto.count('{"type": "between_tools"}'), 1)

    def test_tirar_uma_opcao_sem_bump_falha(self) -> None:
        """O canario: a opcao entra no *hash*, e muda-la e um *release*."""
        self._reescrever(self.STAGING.aliases, "    sem_raciocinio: true\n", "")
        self.assertTrue(any("versao" in a for a in llm_cli.check(self.raiz)))

    def test_uma_opcao_que_nao_e_true_e_recusada(self) -> None:
        for valor in ("false", "1", "sim"):
            with self.subTest(valor):
                self._reescrever(self.STAGING.aliases, "    sem_temperatura: true\n", f"    sem_temperatura: {valor}\n")
                with self.assertRaisesRegex(llm_config.AliasesInvalidos, "sem_temperatura"):
                    llm_config.ler(self.raiz, self.STAGING)
                self._reescrever(self.STAGING.aliases, f"    sem_temperatura: {valor}\n", "    sem_temperatura: true\n")

    def _com_regiao(self, valor: str) -> None:
        self._reescrever(
            self.STAGING.aliases, "    sem_temperatura: true\n", f"    sem_temperatura: true\n    regiao: {valor}\n"
        )

    def test_a_regiao_vai_so_na_linha_que_a_pede(self) -> None:
        """KAM-565: o `inference_geo` da Anthropic, na forma que o proxy passa ao corpo."""
        self.assertNotIn("inference_geo", self._texto(self.STAGING.config))
        self._com_regiao("us")
        texto = llm_config.render(llm_config.ler(self.raiz, self.STAGING), self.STAGING)
        entrada = texto[texto.index("  - model_name: screening-nano\n"):].split("    model_info:")[0]
        self.assertIn("      inference_geo: us\n", entrada)
        self.assertEqual(texto.count("inference_geo"), 1)

    def test_ligar_a_regiao_sem_bump_falha(self) -> None:
        self._com_regiao("us")
        self.assertTrue(any("versao" in a for a in llm_cli.check(self.raiz)))

    def test_a_regiao_sem_o_factor_no_preco_e_achado(self) -> None:
        self._com_regiao("us")
        precos = self.raiz / self.STAGING.pasta / "precos.yaml"
        for factor, achado in (("1.1", False), ("1", True), ("11", True)):
            with self.subTest(factor):
                precos.write_text(re.sub(r'factor_us: ".*"', f'factor_us: "{factor}"', precos.read_text("utf-8")), "utf-8")
                self.assertEqual(any("factor_us" in a for a in llm_cli.check(self.raiz)), achado)

    def _tarifa_no_config(self) -> set[str]:
        self.assertEqual(llm_cli.escrever(self.raiz), 0)
        texto = (self.raiz / self.STAGING.config).read_text("utf-8")
        # So o screening: o `kamba-guarda` de staging e outro modelo, com outra tarifa (KAM-607).
        texto = texto[texto.index("  - model_name: screening-nano\n"):]
        return set(re.findall(r"^      (\w*cost\w*: .*)$", texto, re.MULTILINE))

    def test_o_proxy_recebe_a_tarifa_do_modelo(self) -> None:
        # KAM-567: sem ela o LiteLLM contava zero, e o tecto da chave nunca travava.
        self.assertEqual(
            self._tarifa_no_config(),
            {
                "input_cost_per_token: 0.0000001",
                "cache_read_input_token_cost: 0.00000001",
                "output_cost_per_token: 0.0000005",
            },
        )

    def test_a_tarifa_da_regiao_leva_o_factor(self) -> None:
        self._com_regiao("us")
        self._reescrever(f"{self.STAGING.pasta}/aliases.yaml", 'versao: "1.6.0"', 'versao: "1.7.0"')
        self.assertIn("input_cost_per_token: 0.00000011", self._tarifa_no_config())

    def test_um_modelo_sem_tarifa_e_recusado(self) -> None:
        self._reescrever(f"{self.STAGING.pasta}/precos.yaml", "modelo: claude-haiku-5-5", "modelo: outro")
        with self.assertRaisesRegex(llm_config.AliasesInvalidos, "tecto de gasto"):
            llm_cli.escrever(self.raiz)

    def test_uma_tarifa_que_muda_pede_escrever_e_nao_bump(self) -> None:
        self._reescrever(f"{self.STAGING.pasta}/precos.yaml", 'entrada: "0.10"', 'entrada: "0.20"')
        self.assertTrue(any("precos.yaml" in x for x in llm_cli.check(self.raiz)))
        self.assertIn("input_cost_per_token: 0.0000002", self._tarifa_no_config())
        self.assertEqual(llm_cli.check(self.raiz), [])

    def test_uma_regiao_que_nao_existe_no_fornecedor_e_recusada(self) -> None:
        self._com_regiao("eu")
        with self.assertRaisesRegex(llm_config.AliasesInvalidos, "regiao: eu"):
            llm_config.ler(self.raiz, self.STAGING)

    def test_a_regiao_num_fornecedor_que_a_ignora_e_recusada(self) -> None:
        linha = "    fornecedor: openai\n"
        self._reescrever(llm_config.ALIASES, linha, linha + "    regiao: us\n")
        with self.assertRaisesRegex(llm_config.AliasesInvalidos, "openai"):
            llm_config.ler(self.raiz)

    def test_os_precos_de_staging_passam_pelo_lint(self) -> None:
        self._reescrever(f"{self.STAGING.pasta}/precos.yaml", 'entrada: "0.10"', 'entrada: "O.10"')
        self.assertTrue(any(self.STAGING.pasta in a for a in llm_cli.check(self.raiz)))


if __name__ == "__main__":
    unittest.main()
