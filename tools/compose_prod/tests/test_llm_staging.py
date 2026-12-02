"""O LLM de `staging` tem ficheiros proprios, e o `prod` nao os ve (KAM-275, linha (j) do ADR-L013).

Tres comparacoes, cada uma com canario, e nada copiado de um lado para o outro: os
fornecedores leem-se do `llm/staging/aliases.yaml` pelo mesmo gerador que escreve a
configuracao (`tools/llm_config`), e o nome da chave deriva-se pela mesma regra.

1. O LiteLLM de `staging` pede **a chave de um so fornecedor**, obrigatoria, e nenhuma
   das outras duas (criterio 3). A recusa sem ela e a do `${...:?}` do *compose*.
2. O AGR e o LiteLLM de `staging` montam a pasta de `staging`, e o AGR le-a pela
   `KAMBA_LLM_DIR`: os dois sobem juntos (divida 120).
3. O *compose* de `prod` nao monta nem nomeia nenhum dos tres ficheiros de `staging`
   (criterio 8), e o LiteLLM de `prod` monta o gerado de `prod`.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import llm_config
from compose_prod.tests.test_staging import refere_staging
from supply_chain import arvore_yaml

RAIZ = Path(__file__).resolve().parents[3]
STAGING = (RAIZ / "infra/compose/docker-compose.staging.yml").read_text(encoding="utf-8")
PROD = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")

#: Os tres ficheiros de `staging` que o criterio 8 nomeia.
FICHEIROS_DE_STAGING = (
    llm_config.STAGING.aliases,
    llm_config.STAGING.config,
    f"{llm_config.STAGING.pasta}/precos.yaml",
)

PREFIXO_DA_CHAVE = re.escape(llm_config.nome_da_chave("X")[:-1])


def _servico(compose: str, nome: str) -> tuple[arvore_yaml.Documento, dict]:
    documento = arvore_yaml.ler(compose)
    servicos = documento.mapa(documento.mapa(documento.raiz)["services"])
    return documento, documento.mapa(servicos[nome])


def _ambiente(compose: str, nome: str) -> dict[str, str]:
    documento, servico = _servico(compose, nome)
    return {k: v.texto() for k, v in documento.mapa(servico["environment"]).items()}


def _volumes(compose: str, nome: str) -> list[str]:
    documento, servico = _servico(compose, nome)
    return documento.itens(servico["volumes"]) if "volumes" in servico else []


def chaves_de_fornecedor(compose: str) -> dict[str, str]:
    """As variaveis de chave de fornecedor do `litellm`, com o valor tal como esta."""
    return {
        nome: valor
        for nome, valor in _ambiente(compose, "litellm").items()
        if re.fullmatch(PREFIXO_DA_CHAVE + r"\w+", nome)
    }


def chaves_esperadas() -> set[str]:
    dados = llm_config.ler(RAIZ, llm_config.STAGING)
    return {llm_config.nome_da_chave(str(f["fornecedor"])) for f in dados["fornecedores"]}


def desacordos_da_chave(compose: str) -> list[str]:
    """O que separa as chaves do `litellm` do que os aliases de `staging` pedem."""
    dadas, esperadas = chaves_de_fornecedor(compose), chaves_esperadas()
    achados = [f"{n}: pedida e o fornecedor nao esta nos aliases" for n in sorted(set(dadas) - esperadas)]
    achados += [f"{n}: o fornecedor dos aliases e a chave nao vem" for n in sorted(esperadas - set(dadas))]
    for nome in sorted(esperadas & set(dadas)):
        if re.fullmatch(r"\$\{" + nome + r":\?[^}]+\}", dadas[nome]) is None:
            achados.append(f"{nome}: nao e obrigatoria")
    return achados


def montagens_de_prod(compose: str) -> list[str]:
    """O que no *compose* de `prod` nomeia um ficheiro do LLM de `staging`."""
    achados = [linha for linha in refere_staging(compose) if "llm" in linha.lower()]
    achados += [
        linha.strip()
        for linha in compose.splitlines()
        if not linha.lstrip().startswith("#")
        and any(Path(f).name in linha for f in FICHEIROS_DE_STAGING if not f.endswith("litellm.config.yaml"))
    ]
    origem = [v.split(":")[0] for v in _volumes(compose, "litellm") if v.endswith(":/etc/litellm/config.yaml:ro")]
    if origem != [f"../../{llm_config.PROD.config}"]:
        achados.append(f"litellm de prod monta {origem}")
    return achados


class TestUmaSoChave(unittest.TestCase):
    def test_os_aliases_de_staging_tem_um_fornecedor(self):
        self.assertEqual(len(chaves_esperadas()), 1)

    def test_o_litellm_de_staging_pede_a_chave_desse_e_so_essa(self):
        self.assertEqual(desacordos_da_chave(STAGING), [])

    def test_canario(self):
        [nome] = chaves_esperadas()
        linha = re.search(rf"(?m)^      {nome}: .*\n", STAGING)[0]
        outra = llm_config.nome_da_chave("openai" if "anthropic" in nome else "anthropic")
        for mutacao, texto, achado in (
            ("sem a chave", STAGING.replace(linha, ""), "a chave nao vem"),
            ("com omissao", STAGING.replace(linha, linha.replace(":?", ":-")), "nao e obrigatoria"),
            ("uma segunda", STAGING.replace(linha, linha + f"      {outra}: ${{{outra}:?x}}\n"), "nao esta nos aliases"),
        ):
            with self.subTest(mutacao):
                [unico] = desacordos_da_chave(texto)
                self.assertIn(achado, unico)


class TestStagingMontaOSeu(unittest.TestCase):
    def test_o_litellm_monta_o_gerado_de_staging(self):
        self.assertIn(f"../../{llm_config.STAGING.config}:/etc/litellm/config.yaml:ro", _volumes(STAGING, "litellm"))

    def test_o_agr_le_a_pasta_de_staging(self):
        alvo = _ambiente(STAGING, "agr")["KAMBA_LLM_DIR"]
        self.assertIn(f"../../{llm_config.STAGING.pasta}:{alvo}:ro", _volumes(STAGING, "agr"))

    def test_canario(self):
        trocado = STAGING.replace(f"../../{llm_config.STAGING.config}:", f"../../{llm_config.PROD.config}:")
        self.assertNotEqual(trocado, STAGING)
        self.assertNotIn(f"../../{llm_config.STAGING.config}:/etc/litellm/config.yaml:ro", _volumes(trocado, "litellm"))
        noutro = STAGING.replace("      KAMBA_LLM_DIR: /etc/kamba/llm\n", "      KAMBA_LLM_DIR: /app/llm\n")
        self.assertNotEqual(noutro, STAGING)
        alvo = _ambiente(noutro, "agr")["KAMBA_LLM_DIR"]
        self.assertNotIn(f"../../{llm_config.STAGING.pasta}:{alvo}:ro", _volumes(noutro, "agr"))


#: As duas variaveis da excepcao do destino (KAM-274, `kamba_core.destinos.validacao`).
VARIAVEIS_DA_EXCEPCAO = ("KAMBA_DADOS_DA_LOJA", "KAMBA_VALIDACAO_DESTINO_LLM")


def excepcao_de(compose: str) -> list[str]:
    """O que separa o `agr` de `staging` da excepcao do KAM-274 para o fornecedor dos aliases."""
    ambiente = _ambiente(compose, "agr")
    [fornecedor] = {str(f["fornecedor"]) for f in llm_config.ler(RAIZ, llm_config.STAGING)["fornecedores"]}
    achados = []
    if ambiente.get("KAMBA_DADOS_DA_LOJA") != "ficticios":
        achados.append(f"KAMBA_DADOS_DA_LOJA: {ambiente.get('KAMBA_DADOS_DA_LOJA')!r}")
    if ambiente.get("KAMBA_VALIDACAO_DESTINO_LLM") != fornecedor:
        achados.append(f"KAMBA_VALIDACAO_DESTINO_LLM: {ambiente.get('KAMBA_VALIDACAO_DESTINO_LLM')!r} e nao {fornecedor}")
    return achados


def excepcao_em_prod(compose: str) -> list[str]:
    """As linhas, fora dos comentarios, em que o *compose* de `prod` nomeia uma das duas."""
    return [
        linha.strip()
        for linha in compose.splitlines()
        if not linha.lstrip().startswith("#") and any(v in linha for v in VARIAVEIS_DA_EXCEPCAO)
    ]


class TestAExcepcaoDoDestino(unittest.TestCase):
    """A excepcao do KAM-274 liga-se em `staging`, para o fornecedor dos aliases, e nunca em `prod`."""

    def test_staging_liga_a_marca_e_o_fornecedor_dos_aliases(self):
        self.assertEqual(excepcao_de(STAGING), [])

    def test_prod_nao_nomeia_nenhuma(self):
        self.assertEqual(excepcao_em_prod(PROD), [])

    def test_canario(self):
        for velho, novo in (
            ("      KAMBA_VALIDACAO_DESTINO_LLM: anthropic\n", "      KAMBA_VALIDACAO_DESTINO_LLM: openai\n"),
            ("      KAMBA_DADOS_DA_LOJA: ficticios\n", "      KAMBA_DADOS_DA_LOJA: reais\n"),
            ("      KAMBA_DADOS_DA_LOJA: ficticios\n", ""),
        ):
            with self.subTest(novo or "sem a marca"):
                self.assertEqual(STAGING.count(velho), 1)
                self.assertEqual(len(excepcao_de(STAGING.replace(velho, novo))), 1)
        config = f"      - ../../{llm_config.PROD.config}:/etc/litellm/config.yaml:ro\n"
        for linha in ("      KAMBA_DADOS_DA_LOJA: ficticios\n", "      KAMBA_VALIDACAO_DESTINO_LLM: ${X:-}\n"):
            with self.subTest(linha):
                self.assertEqual(len(excepcao_em_prod(PROD.replace(config, config + linha))), 1)


class TestProdNaoMontaOLlmDeStaging(unittest.TestCase):
    """O criterio 8 do KAM-275 e a recusa que a linha (j) do ADR-L013 pede."""

    def test_o_compose_de_prod_nao_nomeia_nenhum_dos_tres(self):
        self.assertEqual(montagens_de_prod(PROD), [])

    def test_canario(self):
        config = f"      - ../../{llm_config.PROD.config}:/etc/litellm/config.yaml:ro\n"
        self.assertEqual(PROD.count(config), 1)
        for mutacao, texto in (
            ("o gerado de staging", PROD.replace(config, config.replace("llm/", "llm/staging/", 1))),
            ("uma copia com outro nome", PROD.replace(config, config.replace("litellm.config", "staging-litellm"))),
            ("a pasta no agr", PROD.replace(config, config + "      - ../../llm/staging:/etc/kamba/llm:ro\n")),
            ("os aliases copiados", PROD.replace(config, config + "      - ../../x/aliases.yaml:/etc/kamba/llm/aliases.yaml:ro\n")),
            ("os precos copiados", PROD.replace(config, config + "      - ../../x/precos.yaml:/etc/kamba/llm/precos.yaml:ro\n")),
        ):
            with self.subTest(mutacao):
                self.assertNotEqual(texto, PROD)
                self.assertTrue(montagens_de_prod(texto))


if __name__ == "__main__":
    unittest.main()
