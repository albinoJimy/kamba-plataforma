"""O que muda de um ambiente para o outro quando se geram os manifestos (KAM-428).

O fundador decidiu a 2026-12-23 que a producao corre em k3s, «como em staging». O gerador
e um so, e a fonte de cada ambiente e o compose dele: o que difere entre os dois esta aqui
e nos quatro ficheiros da pasta do ambiente (`lista`, `configuracao` e, em `staging`,
`saidas` e `jobs`). As diferencas entre os dois compose tem a razao em `infra/paridade.yaml`.

**Os comandos deste pacote que falam com um cluster continuam a recusar tudo o que nao seja `staging`**, e
nada aqui os afrouxa. Quem fala com producao sao dois, com outro nome e a recusa do outro lado: o
`k3s_staging valores-de-prod` (`cofre.py`) e o `release prod` (`tools/release/prod.py`), do KAM-574.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping

#: O inventario dos *jobs* e um so, para os dois ambientes.
INVENTARIO_DOS_JOBS = "infra/k3s/staging/jobs.yaml"


@dataclasses.dataclass(frozen=True)
class Ambiente:
    nome: str
    #: O compose que descreve a pilha, e a borda que ele monta.
    compose: str
    borda_do_compose: str
    #: A lista de saidas propria, de onde se gera um Envoy proprio. `None`: o ambiente usa o
    #: `envoy.yaml` que o compose dele ja monta, gerado da allowlist de producao.
    saidas: str | None
    #: O que o manifesto diz diferente do compose, e porque: `(servico, argumento) -> argumento` e
    #: `(servico, variavel) -> (valor no compose, valor no manifesto)`.
    comandos: Mapping[tuple[str, str], str]
    literais: Mapping[tuple[str, str], tuple[str, str]]
    #: O que um *job* leva diferente do inventario, se la estiver: `variavel -> valor`.
    literais_dos_jobs: Mapping[str, str] = dataclasses.field(default_factory=dict)
    #: Os *jobs* que ficam descritos e parados (`suspend: true`), com a razao.
    suspensos: Mapping[str, str] = dataclasses.field(default_factory=dict)
    #: Os valores vem todos do cofre, e nenhum se gera no no. Um opcional que o compose le tambem
    #: entra no Secret, vazio se nao houver: sem isso, a chave anterior de uma rotacao perdia-se calada.
    tudo_do_cofre: bool = False

    @property
    def pasta(self) -> str:
        return f"infra/k3s/{self.nome}"

    @property
    def espaco(self) -> str:
        return f"kamba-{self.nome}"

    @property
    def manifestos(self) -> str:
        return f"{self.pasta}/manifestos"

    @property
    def lista(self) -> str:
        return f"{self.pasta}/lista.yaml"

    @property
    def configuracao(self) -> str:
        return f"{self.pasta}/configuracao.yaml"

    @property
    def borda(self) -> str:
        return f"{self.pasta}/Caddyfile"

    @property
    def envoy(self) -> str:
        return f"{self.pasta}/envoy.yaml" if self.saidas else "infra/compose/envoy/envoy.yaml"

    @property
    def segredo(self) -> str:
        return f"{self.espaco}-valores"

    @property
    def segredo_das_trocas(self) -> str:
        """KAM-577: as chaves anteriores e o registo de cada troca. So onde o no gera os valores.

        E outro Secret, montado como opcional: um servico arranca sem ele, e o `segredos` nunca o escreve.
        """
        return f"{self.segredo}-trocas"

    def vem_das_trocas(self, nome: str) -> bool:
        """`true` se a chave se monta do Secret das trocas; em `prod` a anterior vem do cofre com as outras."""
        return not self.tudo_do_cofre and nome.endswith("_ANTERIOR")

    @property
    def nomes_do_segredo(self) -> str:
        """O ConfigMap com os nomes das chaves e a versao dos valores: o que se le sem ler o Secret."""
        return f"{self.segredo}-nomes"

    @property
    def trocados(self) -> dict[str, str]:
        """Os ficheiros que o compose monta e que o cluster troca por um gerado."""
        borda = "./" + self.borda_do_compose.removeprefix("infra/compose/")
        return {borda: self.borda} | ({"./envoy/envoy.yaml": self.envoy} if self.saidas else {})


#: A frente do `proxy-tls` ha o Traefik do cluster (KAM-271): sao dois saltos, em qualquer ambiente.
_DOIS_SALTOS = {("onboarding-web", "ONBOARDING_PROXIES_DE_CONFIANCA"): ("1", "2")}

#: KAM-499: onde a releitura dos conteudos esta parada. **Liga-se tirando daqui o ambiente** e gerando os
#: manifestos: a tarefa arranca, e o alerta da espera passa a contar. Gasta com o classificador, e liga-la e
#: ordem do fundador, nos dois. Em `staging` deu-a a 2026-12-26, ate 3 USD por mes.
RELEITURA_PARADA_EM = ("prod",)

#: KAM-239: no compose, a rota interna do lote prende-se a um segundo nome, que so a rede `app`
#: resolve. Um Pod tem um endereco so, e o segundo nome nao separava nada: escuta no Pod, e
#: chama-se pelo nome do servico. A credencial continua obrigatoria nos dois lados.
_ROTA_DO_LOTE = {
    ("onboarding-lote", "LOTE_INTERNO_HOST"): ("onboarding-lote-interno", "0.0.0.0"),
    ("onboarding-web", "ONBOARDING_LOTE_INTERNO_URL"): (
        "http://onboarding-lote-interno:3015", "http://onboarding-lote:3015",
    ),
}


def _parada(nome: str) -> dict[str, str]:
    a_mao = {"leitura-da-auditoria": "KAM-601: so uma pessoa o corre, com um motivo; o CronJob e o molde do Job que ela cria."}
    return a_mao | ({"reanalise-do-screening": (
        "KAM-499: gasta com o classificador e tira conteudos de venda, e o custo e ordem do fundador. Em producao "
        "liga-se com a ficha do produto, e nunca depois dela."
    )} if nome in RELEITURA_PARADA_EM else {})


def _medida(nome: str) -> dict[tuple[str, str], tuple[str, str]]:
    """O `onboarding-lote` diz ao alerta que a tarefa corre."""
    return {} if nome in RELEITURA_PARADA_EM else {
        ("onboarding-lote", "KAMBA_RELEITURA_DOS_CONTEUDOS"): ("desligada", "ligada")
    }


STAGING = Ambiente(
    nome="staging",
    compose="infra/compose/docker-compose.staging.yml",
    borda_do_compose="infra/compose/staging/Caddyfile",
    saidas="infra/k3s/staging/saidas.yaml",
    comandos={
        # Linha (v) do ADR-L013: o manifesto toma o valor de `prod`.
        ("prometheus", "--storage.tsdb.retention.time=15d"): "--storage.tsdb.retention.time=31d",
    },
    literais=_DOIS_SALTOS | _ROTA_DO_LOTE | _medida("staging") | {
        # KAM-533: o mesmo, da verificacao dos pagamentos.
        ("onboarding-lote", "KAMBA_VERIFICACAO_DOS_PAGAMENTOS"): ("desligada", "ligada"),
        # KAM-044: o mesmo, da reconciliacao das encomendas.
        ("onboarding-lote", "KAMBA_RECONCILIACAO_DAS_ENCOMENDAS"): ("desligada", "ligada"),
    },
    suspensos=_parada("staging"),
)

_PAGAMENTOS_POR_LIGAR = (
    "KAM-533: tem de correr antes da primeira venda verdadeira. Liga-se com a ordem do fundador, depois de medida em "
    "staging e com quem veja as anomalias."
)

PROD = Ambiente(
    nome="prod",
    compose="infra/compose/docker-compose.prod.yml",
    borda_do_compose="infra/compose/caddy/Caddyfile",
    saidas=None,
    comandos={},
    literais=_DOIS_SALTOS | _ROTA_DO_LOTE | _medida("prod"),
    literais_dos_jobs={
        "KAMBA_ENV": "prod",
        "KAMBA_LEMBRETES": "desligada",
        "KAMBA_CARRINHO_GUARDADO": "desligada",
        "KAMBA_LEMBRETE_DO_CARRINHO": "desligada",
        "KAMBA_DEFINICOES_DA_LOJA": "desligada",
        "KAMBA_INDICADORES": "desligada",
        "KAMBA_RECONCILIACAO_DAS_ENCOMENDAS": "desligada",
        "KAMBA_VERIFICACAO_DOS_PAGAMENTOS": "desligada",
        # Uma so linha para a pilha toda: a da `configuracao.yaml` de `prod`.
        "KAMBA_DATA_CLASS": "${KAMBA_DATA_CLASS:?a configuracao de prod diz a classe dos dados}",
    },
    suspensos={
        "retencao-e-purga": (
            "Apaga dados pelos prazos da politica de retencao, que ainda sao proposta; o fundador autorizou-a so para "
            "os dados sinteticos de staging (2026-12-02), e liga-se antes de haver dados reais, com a ordem dele. As "
            "particoes dos meses seguintes nascem a parte, no `particoes-dos-meses-seguintes` (KAM-574)."
        ),
        "lembretes": (
            "KAM-438: fala com clientes, e ligar isso em producao e ordem do fundador. Sem a vertical de Servicos "
            "ligada (KAM-435) ninguem marca lembretes, e a volta nao tinha o que fazer."
        ),
        "indicadores": (
            "KAM-412: as contas de vendas do painel. Com a pagina desligada ninguem as le, e ligar em producao e ordem "
            "do fundador."
        ),
        "reconciliacao-de-encomendas": (
            "KAM-044: corrige sozinha as reservas e o stock que nao batem certo com as encomendas. Tem de correr antes da "
            "primeira venda verdadeira, e ligar em producao e ordem do fundador."
        ),
        "verificacao-dos-pagamentos": _PAGAMENTOS_POR_LIGAR,
        "anomalias-dos-pagamentos": _PAGAMENTOS_POR_LIGAR,
    } | _parada("prod"),
    tudo_do_cofre=True,
)

AMBIENTES = (STAGING, PROD)
