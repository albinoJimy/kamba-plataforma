"""O canario do `compose_prod`: a prova de que o lint morde.

Um lint que passa nao diz se morde. Este repositorio ja pagou duas vezes por
confiar num verde: o gate 9 esteve sete PRs sem nada que o provasse, e o
primeiro canario do gate 3b dava verde com a lista de casos vazia
(`docs/ci.md` §3).

## Por mutacao, e nao por *fixtures*

A razao e a mesma que o `tools/env_lint/canario.py` escreve: as regras daqui
sao sobre **relacoes entre tres ficheiros** — o compose de producao, o manifesto
do conjunto reduzido e a allowlist do proxy. Uma *fixture* por regra nao e um
ficheiro, e uma arvore; trinta copias da arvore divergem da arvore real **sem
que nada avise**, e o canario passaria a verde sobre uma configuracao que ja
nao se parece com a que o gate verifica.

Por mutacao e o contrario: parte-se da arvore **real**, muda-se uma coisa, e
exige-se o achado. Prova-se que a regra morde **nesta** configuracao.

## As duas armadilhas desta forma, e como se fecham

1. **Uma mutacao que deixou de se aplicar.** A arvore muda, o texto que a
   mutacao trocava desaparece, e o caso passa a verde por nao ter medido nada.
   Dai cada mutacao ter de **encontrar o texto** que troca: se nao encontra,
   e falha com `nao se aplica`, nunca um verde.
2. **Vermelho pela regra errada.** Ser apanhada por outra regra qualquer e
   sorte, nao cobertura. Cada caso declara as regras que espera, e exige-se que
   os achados novos sejam **exactamente** essas.

E ha um terceiro fecho, o `MINIMO_POR_REGRA`: toda a regra de `lint.REGRAS` tem
de ter pelo menos um caso que a exercite. Uma regra nova sem canario falha o
canario — nao fica em silencio a espera de alguem repare.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import lint


#: O `entrypoint:` do lancador dos segredos num servico da imagem do Node
#: (KAM-260), a linha que os casos dos consumidores mutam.
LANCADOR_DO_NODE = (
    r'^    entrypoint: \["/bin/sh", "/run/kamba/lancador\.sh", '
    r'"/usr/local/bin/docker-entrypoint\.sh"\]$'
)


class NaoSeAplica(RuntimeError):
    """A mutacao ja nao encontra o texto que ia trocar."""


class Copia:
    """A arvore copiada: so o que o `varrer` le."""

    def __init__(self, raiz: Path) -> None:
        self.raiz = raiz

    def ler(self, ficheiro: str) -> str:
        caminho = self.raiz / ficheiro
        if not caminho.is_file():
            raise NaoSeAplica(f"{ficheiro} nao existe")
        return caminho.read_text(encoding="utf-8")

    def escrever(self, ficheiro: str, texto: str) -> None:
        caminho = self.raiz / ficheiro
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(texto, encoding="utf-8", newline="\n")

    def trocar(self, ficheiro: str, padrao: str, novo: str, quantas: int = 1) -> None:
        """Troca `padrao` (expressao regular) por `novo`. Exige que bata."""
        texto = self.ler(ficheiro)
        resultado, encontradas = re.subn(
            padrao, novo.replace("\\", "\\\\"), texto, count=quantas, flags=re.MULTILINE
        )
        if encontradas != quantas or resultado == texto:
            raise NaoSeAplica(
                f"{ficheiro}: /{padrao}/ bateu {encontradas} vez(es) e esperavam-se "
                f"{quantas}"
            )
        self.escrever(ficheiro, resultado)

    def trocar_no_servico(self, ficheiro: str, servico: str, padrao: str, novo: str) -> None:
        """Troca `padrao` so dentro do bloco de `servico` (KAM-293). Exige que bata uma vez.

        O «primeiro do ficheiro» deixa de ser o do servico quando outro ganha a
        mesma linha mais acima: foi o que o `gwy` fez ao `entrypoint:` do lancador.
        """
        texto = self.ler(ficheiro)
        bloco = re.search(rf"^  {re.escape(servico)}:\n(?:(?!  \S).*\n|\n)*", texto, flags=re.MULTILINE)
        if bloco is None:
            raise NaoSeAplica(f"{ficheiro}: nao ha servico `{servico}`")
        mudado, encontradas = re.subn(
            padrao, novo.replace("\\", "\\\\"), bloco[0], flags=re.MULTILINE
        )
        if encontradas != 1:
            raise NaoSeAplica(f"{ficheiro}: /{padrao}/ bateu {encontradas} vez(es) em `{servico}`, e esperava-se 1")
        self.escrever(ficheiro, texto[: bloco.start()] + mudado + texto[bloco.end() :])

    def acrescentar(self, ficheiro: str, texto: str) -> None:
        self.escrever(ficheiro, self.ler(ficheiro).rstrip("\n") + "\n" + texto)

    def apagar(self, ficheiro: str) -> None:
        caminho = self.raiz / ficheiro
        if not caminho.is_file():
            raise NaoSeAplica(f"{ficheiro} nao existe")
        caminho.unlink()


@dataclass(frozen=True)
class Caso:
    codigo: str
    #: As regras que **tem** de disparar, e as unicas que podem.
    espera: frozenset[str]
    descricao: str
    mutacao: Callable[[Copia], None]
    #: Regras que podem ou nao disparar com esta mutacao, sem falhar o caso.
    #: Usa-se onde uma mutacao realista arrasta outra regra por consequencia, e
    #: cada uso tem a razao escrita no caso.
    tolera: frozenset[str] = field(default=frozenset())


# Um servico completo, para as mutacoes que precisam de acrescentar um. Esta
# aqui para que a mutacao mude **uma** coisa: um servico acrescentado sem
# `user`, `mem_limit` e `cpus` disparava quatro regras e nao provava nenhuma.
def _servico(nome: str, extra: str = "") -> str:
    """Um servico **completo e endurecido**, para a mutacao mudar uma coisa so.

    O `cap_drop` e o `security_opt` entraram depois: sem eles, acrescentar um
    servico disparava tambem `sem-cap-drop` e `sem-no-new-privileges`, e tres
    casos deixavam de provar o que diziam provar. Foi o proprio canario a
    apanha-lo, com a regra de «as regras que declarou, e so essas».
    """
    return f"""
  {nome}:
    image: caddy:2.10.2-alpine@sha256:4c6e91c6ed0e2fa03efd5b44747b625fec79bc9cd06ac5235a779726618e530d
    read_only: true
    user: "1000:1000"
    cap_drop:
      - ALL
    security_opt:
      - no-new-privileges:true
    networks:
      - app
    mem_limit: 512m
    memswap_limit: 512m
    cpus: 0.5
    healthcheck:
      test: ["CMD", "true"]
{extra}"""


#: O URL da fila como os dois compose o escrevem desde o KAM-249.
_URL_DA_FILA = (
    "redis://:${KAMBA_SECRET_QUEUE_PASSWORD:?o cofre entrega a credencial da fila}@queue:6379"
)
_EXIGIR_A_FILA = "${KAMBA_SECRET_QUEUE_PASSWORD:?o cofre entrega a credencial da fila}"


def _casos_da_fila() -> tuple[Caso, ...]:
    """KAM-249: a fila com credencial, e todos os clientes a apresenta-la."""
    return (
        Caso(
            "fila-sem-requirepass",
            frozenset({"fila-sem-credencial"}),
            "o servidor da fila de producao arranca sem `requirepass`",
            lambda c: c.trocar(
                lint.PROD,
                r'^        requirepass "\$\$\{KAMBA_SECRET_QUEUE_PASSWORD\}"\n', "",
            ),
        ),
        # As tres que a revisao adversarial mediu a abrir a fila com o texto
        # `requirepass` ainda la, e a sonda verde.
        Caso(
            "fila-sem-stdin",
            frozenset({"fila-sem-credencial"}),
            "o `-` sai do `docker-entrypoint.sh`: o servidor nao le o stdin e arranca aberto",
            lambda c: c.trocar(
                lint.PROD, r"exec /usr/local/bin/docker-entrypoint\.sh - --appendonly",
                "exec /usr/local/bin/docker-entrypoint.sh --appendonly",
            ),
        ),
        Caso(
            "fila-requirepass-comentado",
            frozenset({"fila-sem-credencial"}),
            "em *staging*, a linha `requirepass` do *here-doc* fica comentada",
            lambda c: c.trocar(
                lint.STAGING,
                r'^        requirepass "\$\$\{KAMBA_SECRET_QUEUE_PASSWORD\}"$',
                '        # requirepass "$${KAMBA_SECRET_QUEUE_PASSWORD}"',
            ),
        ),
        Caso(
            "fila-requirepass-vazio-depois",
            frozenset({"fila-sem-credencial"}),
            'um `requirepass ""` a seguir ao certo apaga a senha',
            lambda c: c.trocar(
                lint.PROD,
                r'^(        requirepass "\$\$\{KAMBA_SECRET_QUEUE_PASSWORD\}")$',
                '        requirepass "$${KAMBA_SECRET_QUEUE_PASSWORD}"\n        requirepass ""',
            ),
        ),
        Caso(
            "fila-credencial-opcional",
            frozenset({"fila-sem-credencial"}),
            "em *staging*, a credencial da fila passa a `:-` e o compose arranca sem ela",
            lambda c: c.trocar(
                lint.STAGING,
                r"^      KAMBA_SECRET_QUEUE_PASSWORD: " + re.escape(_EXIGIR_A_FILA) + "$",
                "      KAMBA_SECRET_QUEUE_PASSWORD: ${KAMBA_SECRET_QUEUE_PASSWORD:-}",
            ),
        ),
        Caso(
            "fila-sonda-sem-credencial",
            frozenset({"fila-sem-credencial"}),
            "a sonda da fila de producao perde o `REDISCLI_AUTH`",
            lambda c: c.trocar(
                lint.PROD, r"^      REDISCLI_AUTH: " + re.escape(_EXIGIR_A_FILA) + r"\n", "",
            ),
        ),
        Caso(
            "fila-requirepass-em-argumento",
            frozenset({"fila-senha-em-argumento"}),
            "o servidor da fila recebe a senha em `--requirepass`, na linha de comando",
            lambda c: c.trocar(
                lint.PROD, r"--maxmemory-policy noeviction <<FIM$",
                '--maxmemory-policy noeviction --requirepass "$${KAMBA_SECRET_QUEUE_PASSWORD}" <<FIM',
            ),
        ),
        Caso(
            "fila-sonda-com-a-em-argumento",
            frozenset({"fila-senha-em-argumento"}),
            "a sonda da fila de *staging* passa a senha com `-a`",
            lambda c: c.trocar(
                lint.STAGING,
                r'"\$\{KAMBA_QUEUE_CLI:-valkey-cli\} ping \| grep -q PONG"',
                '"${KAMBA_QUEUE_CLI:-valkey-cli} -a $$KAMBA_SECRET_QUEUE_PASSWORD ping | grep -q PONG"',
            ),
        ),
        Caso(
            "cliente-da-fila-sem-credencial",
            frozenset({"cliente-da-fila-sem-credencial"}),
            "o primeiro `KAMBA_QUEUE_URL` de producao volta a `redis://queue:6379`",
            lambda c: c.trocar(
                lint.PROD, r"^      KAMBA_QUEUE_URL: " + re.escape(_URL_DA_FILA) + "$",
                "      KAMBA_QUEUE_URL: redis://queue:6379",
            ),
        ),
        Caso(
            "fila-sonda-sem-lancador",
            frozenset({"fila-sem-credencial"}),
            "a sonda da fila de producao deixa de passar pelo lancador e nao recebe a credencial (KAM-260)",
            lambda c: c.trocar(
                lint.PROD,
                r'"/bin/sh /run/kamba/lancador\.sh \$\{KAMBA_QUEUE_CLI:-valkey-cli\} ping',
                '"${KAMBA_QUEUE_CLI:-valkey-cli} ping',
            ),
        ),
        Caso(
            "fila-sonda-com-a-colado",
            frozenset({"fila-senha-em-argumento"}),
            "a sonda da fila de producao passa a senha com `-a` colado ao valor",
            lambda c: c.trocar(
                lint.PROD,
                r'"/bin/sh /run/kamba/lancador\.sh \$\{KAMBA_QUEUE_CLI:-valkey-cli\} ping \| grep -q PONG"',
                '"/bin/sh /run/kamba/lancador.sh ${KAMBA_QUEUE_CLI:-valkey-cli} -a$$REDISCLI_AUTH ping | grep -q PONG"',
            ),
        ),
        Caso(
            "cliente-da-fila-em-maiusculas",
            frozenset({"cliente-da-fila-sem-credencial"}),
            "o `KAMBA_REDIS_URL` do *shim* de producao passa a `redis://QUEUE:6379`, que o DNS resolve",
            lambda c: c.trocar(
                lint.PROD, r"^      KAMBA_REDIS_URL: " + re.escape(_URL_DA_FILA) + "$",
                "      KAMBA_REDIS_URL: redis://QUEUE:6379",
            ),
        ),
        Caso(
            "cliente-da-fila-por-valkey",
            frozenset({"cliente-da-fila-sem-credencial"}),
            "em *staging*, um `KAMBA_QUEUE_URL` com o esquema `valkey://` e o nome do contentor",
            lambda c: c.trocar(
                lint.STAGING, r"^      KAMBA_QUEUE_URL: " + re.escape(_URL_DA_FILA) + "$",
                "      KAMBA_QUEUE_URL: valkey://kamba-staging-queue-1:6379",
            ),
        ),
        Caso(
            "cliente-da-fila-com-senha-escrita",
            frozenset({"cliente-da-fila-sem-credencial"}),
            "o `REDIS_URL` do Chatwoot de *staging* leva uma senha escrita no ficheiro",
            lambda c: c.trocar(
                lint.STAGING, r"^      REDIS_URL: " + re.escape(_URL_DA_FILA) + "/1$",
                "      REDIS_URL: redis://:escrita-no-ficheiro@queue:6379/1",
            ),
        ),
        Caso(
            "armazenamento-sem-identidade",
            frozenset({"armazenamento-anonimo"}),
            "o `seaweedfs` de producao perde o `AWS_SECRET_ACCESS_KEY`",
            lambda c: c.trocar(lint.PROD, r"^      AWS_SECRET_ACCESS_KEY: \$\{.*\}\n", ""),
        ),
        Caso(
            "armazenamento-filer-na-rede",
            frozenset({"armazenamento-exposto"}),
            "em *staging*, o *master*, o *volume* e o *filer* voltam a todas as interfaces",
            lambda c: c.trocar(lint.STAGING, r'^      - "-ip\.bind=127\.0\.0\.1"\n', ""),
        ),
        Caso(
            "armazenamento-sem-ficheiro-das-identidades",
            frozenset({"armazenamento-sem-painel"}),
            "o `seaweedfs` de producao perde o `-s3.config`: so arranca com a identidade do ambiente",
            lambda c: c.trocar(lint.PROD, r'^      - "-s3\.config=/tmp/s3/identidades\.json"\n', ""),
        ),
        Caso(
            "painel-volta-ao-par-de-administracao",
            frozenset({"painel-com-par-de-administracao"}),
            "em *staging*, o `onboarding-web` volta a receber o par do `StorageProvider`",
            lambda c: c.trocar_no_servico(
                lint.STAGING, "onboarding-web",
                r"^      KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID: .*$",
                "      KAMBA_SECRET_STORAGE_ACCESS_KEY_ID: ${KAMBA_SECRET_STORAGE_ACCESS_KEY_ID:?o cofre}",
            ),
        ),
        Caso(
            "painel-com-o-valor-de-administracao",
            frozenset({"painel-com-par-de-administracao"}),
            "em producao, o `onboarding-web` guarda o nome do par do painel, mas com o "
            "valor do par do `StorageProvider`",
            lambda c: c.trocar_no_servico(
                lint.PROD, "onboarding-web",
                r"^      KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID: .*$",
                "      KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID: ${KAMBA_SECRET_STORAGE_ACCESS_KEY_ID:?o cofre}",
            ),
        ),
        # KAM-257: um caso por forma de perder o mTLS da 18333.
        Caso(
            "armazenamento-grpc-entrada-antiga",
            frozenset({"armazenamento-grpc-sem-mtls"}),
            "o `seaweedfs` de producao volta a entrada do KAM-249, sem o arranque do mTLS "
            "(com o passo das identidades do KAM-252, para que so o mTLS falte)",
            lambda c: c.trocar_no_servico(
                lint.PROD, "seaweedfs",
                r"^    entrypoint:\n(?:      .*\n|        .*\n)+",
                '    entrypoint: ["/bin/sh", "/run/kamba/lancador.sh", '
                '"/bin/sh", "/opt/kamba/identidades.sh", "/entrypoint.sh"]\n',
            ),
        ),
        Caso(
            "armazenamento-grpc-sem-variaveis",
            frozenset({"armazenamento-grpc-sem-mtls"}),
            "em *staging*, o arranque escreve o certificado mas nao o da ao `weed` "
            "(sem o `for` das `WEED_GRPC_*`): arranca, e a 18333 em claro",
            lambda c: c.trocar_no_servico(lint.STAGING, "seaweedfs", r"^        for c in .*\n", ""),
        ),
        Caso(
            "armazenamento-grpc-aceita-qualquer-valor",
            frozenset({"armazenamento-grpc-sem-mtls"}),
            "o `grep` que recusa um valor que nao e certificado sai do arranque de producao",
            lambda c: c.trocar_no_servico(
                lint.PROD, "seaweedfs", r"^        grep -q -- '-----BEGIN CERTIFICATE-----'.*\n", "",
            ),
        ),
        Caso(
            "armazenamento-grpc-sem-certificado-do-cofre",
            frozenset({"armazenamento-grpc-sem-certificado"}),
            "o `seaweedfs` de producao perde o `KAMBA_SECRET_STORAGE_GRPC_TLS` do `x-segredos`",
            lambda c: c.trocar_no_servico(
                lint.PROD, "seaweedfs", r"^      KAMBA_SECRET_STORAGE_GRPC_TLS: \$\{.*\}\n", "",
            ),
        ),
        Caso(
            "armazenamento-grpc-certificado-no-environment",
            frozenset({"armazenamento-grpc-sem-certificado"}),
            "em producao, os segredos do `seaweedfs` voltam ao `environment:`: o certificado e a "
            "chave ficavam no `docker inspect`",
            lambda c: c.trocar_no_servico(lint.PROD, "seaweedfs", r"^    x-segredos:\n", "    environment:\n"),
        ),
        Caso(
            "armazenamento-grpc-certificado-com-omissao",
            frozenset({"armazenamento-grpc-sem-certificado"}),
            "em *staging*, o certificado com um valor por omissao, que o arranque aceitava sem o cofre",
            lambda c: c.trocar_no_servico(
                lint.STAGING, "seaweedfs",
                r"\$\{KAMBA_SECRET_STORAGE_GRPC_TLS:\?[^}]+\}", "${KAMBA_SECRET_STORAGE_GRPC_TLS:-}",
            ),
        ),
    )


def _casos_dos_consumidores() -> tuple[Caso, ...]:
    """KAM-187: um caso por processo e por defeito, mais os dois de *staging*.

    Por processo, as duas formas do defeito que o critério 1 nomeia:

    * **falta** — o `command:` do serviço passa a correr **outro** dos quatro.
      Nenhum serviço desaparece, nenhuma rede muda e o `conjunto` continua
      certo: só a regra nova vê que ninguém corre aquele processo;
    * **`server.ts`** — o `command:` passa a correr a sonda. Dispara as duas
      metades: o serviço corre o `server.ts`, e o processo dele ficou sem quem o
      corra.

    O de *staging* tira o `command:` por inteiro: é a forma exacta do defeito
    original, um serviço desta imagem a correr o `CMD`.
    """
    casos: list[Caso] = []

    def _todas(c: Copia, padrao: str) -> int:
        """Quantas vezes o `command:` aparece. O `ponte.ts` corre em dois
        servicos (KAM-194): trocar so o primeiro deixava o outro a corre-lo, e
        o caso da falta ficava verde por nao ter tirado nada. Zero ocorrencias
        da `count=0` ao `trocar`, que nao substitui nada e levanta
        `NaoSeAplica` — a rede de seguranca do canario continua armada."""
        return len(re.findall(padrao, c.ler(lint.PROD), flags=re.MULTILINE))

    for processo in lint.CONSUMIDORES:
        curto = processo.rsplit("/", 1)[1].removesuffix(".ts")
        outro = next(p for p in lint.CONSUMIDORES if p != processo)
        padrao = rf'"{re.escape(processo)}"'
        casos.append(
            Caso(
                f"consumidor-em-falta-{curto}",
                frozenset({"consumidor-em-falta"}),
                f"o servico de `{curto}` passa a correr outro processo, e ninguem "
                "corre o seu",
                lambda c, padrao=padrao, outro=outro: c.trocar(
                    lint.PROD, padrao, f'"{outro}"', quantas=_todas(c, padrao)
                ),
                # O servico passa a correr outro processo com a porta, as
                # variaveis e o alvo do seu: a ligacao fica errada por
                # consequencia, e dizer-lo e verdade. O que o caso prova e a falta.
                tolera=frozenset({"consumidor-mal-ligado", "consumidor-sem-alvo"}),
            )
        )
        casos.append(
            Caso(
                f"consumidor-com-server-ts-{curto}",
                frozenset({"consumidor-em-falta", "consumidor-com-server-ts"}),
                f"o servico de `{curto}` passa a correr o `server.ts`",
                lambda c, padrao=padrao: c.trocar(
                    lint.PROD, padrao, f'"{lint.SONDA_DO_WORKER}"',
                    quantas=_todas(c, padrao),
                ),
            )
        )
    casos.append(
        Caso(
            "consumidor-sem-comando-em-staging",
            frozenset({"consumidor-em-falta", "consumidor-com-server-ts"}),
            "em *staging*, o servico do `entrada.ts` perde o `command:` e corre o "
            "`CMD` da imagem",
            lambda c: c.trocar(
                lint.STAGING,
                r'^    command: \["node", "services/worker-canal/src/entrada\.ts"\]\n',
                "",
            ),
        )
    )
    casos.append(
        Caso(
            "consumidor-atras-de-perfil",
            frozenset({"consumidor-em-falta"}),
            "o servico do `consumidor.ts` passa para tras de um perfil, e um "
            "arranque sem `--profile` nao o levanta",
            # Sem retro-referencia: o `trocar` escapa as barras do texto novo.
            lambda c: c.trocar(
                lint.PROD,
                r'^    command: \["node", "services/worker-canal/src/consumidor\.ts"\]$',
                '    profiles: ["consumidores"]\n'
                '    command: ["node", "services/worker-canal/src/consumidor.ts"]',
            ),
        )
    )
    # A ligacao, e nao so o comando: as mutacoes que a revisao adversarial
    # mostrou passarem pela primeira versao da regra.
    entrada_cmd = r'^    command: \["node", "services/worker-canal/src/entrada\.ts"\]$'
    consumidor_cmd = r'^    command: \["node", "services/worker-canal/src/consumidor\.ts"\]$'
    casos += [
        Caso(
            "consumidor-com-scale-zero",
            frozenset({"consumidor-em-falta"}),
            "o servico do `consumidor.ts` ganha `scale: 0` e nao arranca nenhuma replica",
            lambda c: c.trocar(
                lint.PROD, consumidor_cmd,
                '    scale: 0\n    command: ["node", "services/worker-canal/src/consumidor.ts"]',
            ),
        ),
        Caso(
            "consumidor-com-entrypoint",
            frozenset({"consumidor-mal-ligado"}),
            "o servico do `entrada.ts` troca o `entrypoint:` do lancador por outra coisa",
            # O `entrypoint:` do lancador do `entrada.ts` (KAM-260), no bloco dele: e o
            # unico `entrypoint:` que um consumidor pode ter. Ate ao KAM-293 era o
            # primeiro do ficheiro; o `gwy` passou a ter um mais acima.
            lambda c: c.trocar_no_servico(
                lint.PROD, "worker-canal-entrada", LANCADOR_DO_NODE, '    entrypoint: ["true"]'
            ),
        ),
        Caso(
            "consumidor-com-lancador-e-comando",
            frozenset({"consumidor-mal-ligado"}),
            "o `entrypoint:` do lancador ganha um comando a seguir, que corre em vez do `command:`",
            lambda c: c.trocar_no_servico(
                lint.PROD, "worker-canal-entrada", LANCADOR_DO_NODE,
                '    entrypoint: ["/bin/sh", "/run/kamba/lancador.sh", "true"]',
            ),
        ),
        Caso(
            "consumidor-porta-trocada",
            frozenset({"consumidor-mal-ligado"}),
            "o `entrada.ts` passa a escutar na 3014, e a sonda e o alvo ficam na 3013",
            lambda c: c.trocar(lint.PROD, r'^      ENTRADA_PORT: "3013"$', '      ENTRADA_PORT: "3014"'),
        ),
        Caso(
            "consumidor-sem-variavel",
            frozenset({"consumidor-mal-ligado"}),
            "o *shim* recebe a fila como `KAMBA_QUEUE_URL`, que ele nao le",
            lambda c: c.trocar(
                lint.PROD, r"^      KAMBA_REDIS_URL: " + re.escape(_URL_DA_FILA) + "$",
                "      KAMBA_QUEUE_URL: " + _URL_DA_FILA,
            ),
        ),
        Caso(
            "consumidor-com-ambiente-de-outro",
            frozenset({"consumidor-mal-ligado"}),
            "em *staging*, o `entrada.ts` declara `KAMBA_ENV: prod`",
            lambda c: c.trocar(
                lint.STAGING, r"^      KAMBA_ENV: staging\n      KAMBA_FASE: piloto$",
                "      KAMBA_ENV: prod\n      KAMBA_FASE: piloto",
            ),
        ),
        Caso(
            "consumidor-com-duas-replicas",
            frozenset({"consumidor-mal-ligado"}),
            "em *staging*, o consumidor ganha duas replicas e parte a ordem por particao",
            lambda c: c.trocar(
                lint.STAGING, consumidor_cmd,
                '    deploy:\n      replicas: 2\n'
                '    command: ["node", "services/worker-canal/src/consumidor.ts"]',
            ),
        ),
        # KAM-194: o segredo que a ponte apresenta vem **nomeado** por outra
        # variavel. Trocar o nome deixa o servico com as cinco variaveis do
        # `exigir(...)` todas cheias — so a regra do `SEGREDO_NOMEADO` ve que
        # o `KAMBA_SECRET_AGR_INTERNAL_TOKEN` nao esta la.
        Caso(
            "ponte-sem-o-segredo-que-nomeia",
            frozenset({"consumidor-mal-ligado"}),
            "a ponte do IDX passa a nomear o `agr_internal_token`, e so recebe o "
            "`KAMBA_SECRET_IDX_INTERNAL_TOKEN`",
            lambda c: c.trocar(
                lint.PROD, r"^      KAMBA_PONTE_SEGREDO: idx_internal_token$",
                "      KAMBA_PONTE_SEGREDO: agr_internal_token",
            ),
        ),
        Caso(
            "ponte-com-duas-replicas",
            frozenset({"consumidor-mal-ligado"}),
            # Em *staging*, como o do consumidor: em producao a mutacao
            # dispara tambem `replicas-divergentes` contra o manifesto.
            "em *staging*, a ponte do AGR ganha duas replicas e parte a ordem "
            "por particao",
            lambda c: c.trocar(
                lint.STAGING, r"^    # Uma replica, pela mesma razao\.$",
                "    deploy:\n      replicas: 2",
            ),
        ),
        Caso(
            "consumidor-sem-alvo-renomeado",
            frozenset({"consumidor-sem-alvo"}),
            "o `job` do *shim* e renomeado no `prometheus.yml` e sai do numerador do SLI",
            lambda c: c.trocar(lint.PROMETHEUS, r"^  - job_name: agr_shim$", "  - job_name: worker_agr_shim"),
        ),
        Caso(
            "consumidor-sem-alvo-porta",
            frozenset({"consumidor-sem-alvo"}),
            "o alvo do `entrada.ts` passa a raspar a 3014",
            lambda c: c.trocar(lint.PROMETHEUS, r"^        port: 3013$", "        port: 3014"),
        ),
    ]
    return tuple(casos)


CASOS: tuple[Caso, ...] = (
    # ------------------------------------------------- criterio 1: conjunto
    Caso(
        "servico-nao-declarado",
        frozenset({"conjunto-servico-nao-declarado"}),
        "um servico novo no compose de producao sem passar pelo manifesto",
        lambda c: c.trocar(lint.PROD, r"^services:$", "services:" + _servico("intruso")),
    ),
    Caso(
        "servico-em-falta",
        frozenset({"conjunto-servico-em-falta"}),
        "um servico `presente` no manifesto desaparece do compose",
        # O `alertmanager` e o escolhido porque nao declara destinos nem publica
        # portas: tirar outro arrastava `allowlist-*` ou `porta-publicada`.
        lambda c: c.trocar(lint.PROD, r"^  alertmanager:$", "  alertmanager-desligado:"),
        tolera=frozenset({"conjunto-servico-nao-declarado"}),
    ),
    Caso(
        "servico-pendente-presente",
        frozenset({"conjunto-servico-pendente-presente"}),
        "um servico `pendente` (Grafana, AGPL) aparece no compose de producao",
        lambda c: c.trocar(lint.PROD, r"^services:$", "services:" + _servico("grafana")),
    ),
    # ------------------------------------------------- criterio 1: denylist
    Caso(
        "denylist-minio",
        frozenset({"denylist"}),
        "o nome `minio` aparece no ficheiro de producao, num volume",
        lambda c: c.trocar(lint.PROD, r"^  prometheus-data:$", "  minio-data:"),
    ),
    Caso(
        "denylist-langfuse",
        frozenset({"denylist", "conjunto-servico-nao-declarado"}),
        "o Langfuse — que corre em *staging* — aparece em producao",
        lambda c: c.trocar(lint.PROD, r"^services:$", "services:" + _servico("langfuse")),
    ),
    Caso(
        "denylist-n8n",
        frozenset({"denylist"}),
        "o n8n aparece numa variavel de ambiente, e nao como servico",
        # A *denylist* le o texto todo e nao so os nomes dos servicos: e esta a
        # forma que um `services:` nao apanharia.
        lambda c: c.trocar(
            lint.PROD,
            r"^      LITELLM_LOCAL_MODEL_COST_MAP: \"True\"$",
            '      LITELLM_LOCAL_MODEL_COST_MAP: "True"\n'
            "      N8N_WEBHOOK_URL: http://n8n:5678/webhook",
        ),
    ),
    # -------------------------------------------------- criterio 2: imagens
    Caso(
        "imagem-por-etiqueta",
        frozenset({"imagem-por-etiqueta"}),
        "uma imagem passa a vir por etiqueta, sem `@sha256:`",
        lambda c: c.trocar(
            lint.PROD,
            r"image: prom/prometheus:v3\.7\.3@sha256:[0-9a-f]{64}",
            "image: prom/prometheus:v3.7.3",
        ),
        # O digest desaparece do compose de producao, e `staging` ainda o tem;
        # a regra de `staging` compara os dois sentidos e nao este.
        tolera=frozenset({"staging-com-outras-imagens"}),
    ),
    Caso(
        "imagem-nao-resolvida",
        frozenset({"imagem-nao-resolvida"}),
        "uma imagem depende de uma variavel sem omissao com digest",
        lambda c: c.trocar(
            lint.PROD,
            r"image: \$\{KAMBA_QUEUE_IMAGE:-valkey/valkey:[^}]+\}",
            "image: ${KAMBA_QUEUE_IMAGE}",
        ),
        tolera=frozenset({"staging-com-outras-imagens"}),
    ),
    # --------------------------------------------------- criterio 3: redes
    Caso(
        "rede-em-falta",
        # Renomear a rede faz as duas coisas, e as duas sao verdade: a `ops`
        # desaparece **e** aparece uma rede que nao e das quatro.
        frozenset({"rede-em-falta", "rede-nao-declarada"}),
        "a rede `ops` deixa de estar declarada",
        lambda c: c.trocar(lint.PROD, r"^  ops:$", "  ops-desligada:"),
    ),
    Caso(
        "data-com-rota",
        frozenset({"rede-com-rota"}),
        "a rede `data` deixa de ser `internal: true` e ganha rota para fora",
        lambda c: c.trocar(
            lint.PROD,
            r"^  data:\n    driver: bridge\n    internal: true$",
            "  data:\n    driver: bridge",
        ),
    ),
    Caso(
        "edge-sem-rota",
        frozenset({"rede-sem-rota"}),
        "a rede `edge` passa a `internal: true` e o proxy fica sem saida",
        lambda c: c.trocar(
            lint.PROD,
            r"^  edge:\n    driver: bridge$",
            "  edge:\n    driver: bridge\n    internal: true",
        ),
    ),
    Caso(
        "servico-em-edge",
        frozenset({"servico-em-edge"}),
        "o LiteLLM ganha `edge` e com ela um caminho de saida sem proxy",
        # Desde o KAM-247 o `litellm` esta em `app` e `data`; ancora-se na sonda
        # dele, porque o `chatwoot-worker` tem as mesmas redes e a mesma memoria.
        lambda c: c.trocar(
            lint.PROD,
            r"^    networks:\n      - app\n      - data\n    mem_limit: 2048m\n"
            r"    memswap_limit: 2048m\n    cpus: 1\.5\n    healthcheck:\n"
            r"      # O `/health/liveliness` nao exige",
            "    networks:\n      - app\n      - data\n      - edge\n    mem_limit: 2048m\n"
            "    memswap_limit: 2048m\n    cpus: 1.5\n    healthcheck:\n"
            "      # O `/health/liveliness` nao exige",
        ),
    ),
    # KAM-239: as redes de um servico **em mapa** (`aliases`), que a regra so
    # passou a ler na decisao da coordenacao do lote 19: uma rede proibida escrita
    # em mapa e apanhada. Sem o ramo do mapa no `r_redes_por_servico`, dava verde.
    # O resto dos dois lados (a forma de lista igual, e a falta da chave) esta no
    # `tests/test_lint.py` (`TestRedesEmMapa`).
    Caso(
        "servico-em-edge-em-mapa",
        frozenset({"servico-em-edge"}),
        "o processo de lote do onboarding ganha `edge`, escrita em mapa ao lado do alias",
        lambda c: c.trocar(
            lint.PROD,
            r"^      app:\n        aliases:\n          - onboarding-lote-interno\n      data: \{\}$",
            "      app:\n        aliases:\n          - onboarding-lote-interno\n      data: {}\n      edge: {}",
        ),
    ),
    Caso(
        "dados-fora-de-data",
        frozenset({"dados-fora-de-data"}),
        "o Postgres ganha `app` e deixa de estar sem rota de saida",
        lambda c: c.trocar(
            lint.PROD,
            r"^    networks:\n      - data\n      - atendimento-dados\n    mem_limit: 5120m$",
            "    networks:\n      - data\n      - atendimento-dados\n      - app\n    mem_limit: 5120m",
        ),
    ),
    # KAM-333, KAM-428: o Chatwoot so esta nas duas redes dele, e mais ninguem entra nelas.
    Caso(
        "servico-no-atendimento",
        frozenset({"servico-no-atendimento"}),
        "o COM ganha a `atendimento`, e um webhook do Chatwoot passa a chegar-lhe",
        lambda c: c.trocar(
            lint.PROD,
            r"^    networks:\n      - app\n      - data\n    mem_limit: 512m\n    memswap_limit: 512m\n    cpus: 1\.0$",
            "    networks:\n      - app\n      - data\n      - atendimento\n    mem_limit: 512m\n"
            "    memswap_limit: 512m\n    cpus: 1.0",
        ),
    ),
    Caso(
        "membro-fora-do-atendimento",
        frozenset({"membro-fora-do-atendimento"}),
        "o Postgres perde a `atendimento-dados`, e o Chatwoot fica sem base",
        lambda c: c.trocar(
            lint.PROD,
            r"^      - data\n      - atendimento-dados\n    mem_limit: 5120m$",
            "      - data\n    mem_limit: 5120m",
        ),
    ),
    Caso(
        "chatwoot-fora-do-atendimento",
        frozenset({"chatwoot-fora-do-atendimento"}),
        "o Chatwoot volta a `app`, onde estao o AGR, o COM e o PAY",
        lambda c: c.trocar(
            lint.PROD,
            r"^      - atendimento\n      - atendimento-dados\n    mem_limit: 3072m$",
            "      - atendimento\n      - atendimento-dados\n      - app\n    mem_limit: 3072m",
        ),
    ),
    # KAM-591: quem abre ficheiros de estranhos nao chega a mais nada.
    Caso(
        "conversor-com-outra-rede",
        frozenset({"fora-da-documentos"}),
        "o conversor ganha a `data`, onde estao a base e a fila",
        lambda c: c.trocar(
            lint.PROD,
            r"^    networks:\n      - documentos\n    # 768m",
            "    networks:\n      - documentos\n      - data\n    # 768m",
        ),
    ),
    Caso(
        "servico-na-documentos",
        frozenset({"fora-da-documentos"}),
        "o COM ganha a `documentos`, por onde passam os documentos de identidade",
        lambda c: c.trocar(
            lint.PROD,
            r"^    networks:\n      - app\n      - data\n    mem_limit: 512m\n    memswap_limit: 512m\n    cpus: 1\.0$",
            "    networks:\n      - app\n      - data\n      - documentos\n    mem_limit: 512m\n"
            "    memswap_limit: 512m\n    cpus: 1.0",
        ),
    ),
    # KAM-255: a `sto` e so da borda e do armazenamento.
    Caso(
        "servico-na-sto",
        frozenset({"servico-na-sto"}),
        "o LiteLLM ganha a `sto`, a rede por onde a borda le o armazenamento",
        lambda c: c.trocar(
            lint.PROD,
            r"^    networks:\n      - app\n      - data\n    mem_limit: 2048m\n"
            r"    memswap_limit: 2048m\n    cpus: 1\.5\n    healthcheck:\n"
            r"      # O `/health/liveliness` nao exige",
            "    networks:\n      - app\n      - data\n      - sto\n    mem_limit: 2048m\n"
            "    memswap_limit: 2048m\n    cpus: 1.5\n    healthcheck:\n"
            "      # O `/health/liveliness` nao exige",
        ),
    ),
    Caso(
        "armazenamento-fora-de-data-e-sto",
        frozenset({"dados-fora-de-data"}),
        "o armazenamento ganha `app`, alem de `data` e da `sto`",
        lambda c: c.trocar(
            lint.PROD,
            r"^    networks:\n      - data\n      - sto\n    mem_limit: 1024m$",
            "    networks:\n      - data\n      - sto\n      - app\n    mem_limit: 1024m",
        ),
    ),
    # --------------------------------------------------- criterio 3: egress
    Caso(
        "saida-sem-proxy",
        frozenset({"saida-sem-proxy"}),
        "quem declara destinos deixa de sair pelo proxy",
        lambda c: c.trocar(
            lint.PROD,
            r"^  HTTPS_PROXY: http://proxy-saida:3128$",
            "  HTTPS_PROXY: http://outro-caminho:3128",
        ),
    ),
    Caso(
        "allowlist-em-falta",
        frozenset({"allowlist-em-falta"}),
        "um destino declarado por um servico sai da allowlist do proxy",
        lambda c: c.trocar(
            lint.ALLOWLIST,
            r"^  - fqdn: graph\.facebook\.com$",
            "  - fqdn: graph.facebook.com.invalido",
        ),
        # Trocar o FQDN tira um destino **e** poe outro sem dono: as duas
        # metades da mesma mutacao, e as duas sao o defeito.
        tolera=frozenset({"allowlist-sem-dono"}),
    ),
    Caso(
        "allowlist-sem-dono",
        frozenset({"allowlist-sem-dono"}),
        "um destino entra na allowlist sem nenhum servico o declarar",
        lambda c: c.acrescentar(
            lint.ALLOWLIST,
            "  - fqdn: exfiltracao.exemplo.com\n"
            "    porta: 443\n"
            "    protocolo: https\n"
            "    razao: >-\n"
            "      Destino que nenhum servico declara — o defeito que o canario mede.\n"
            "    ticket: KAM-076\n",
        ),
    ),
    # -------------------------------------------- criterio 4: endurecimento
    Caso(
        "utilizador-root",
        frozenset({"utilizador-root"}),
        "um contentor passa a correr como root",
        lambda c: c.trocar(lint.PROD, r'^    user: "65534:65534"$', '    user: "0:0"'),
    ),
    Caso(
        "utilizador-por-omissao",
        frozenset({"utilizador-por-omissao"}),
        "um contentor deixa de declarar `user:` e corre com o da imagem",
        lambda c: c.trocar(lint.PROD, r'^    user: "65534:65534"\n', ""),
    ),
    Caso(
        "sem-limite-de-memoria",
        frozenset({"sem-limite-de-memoria"}),
        "um servico deixa de ter `mem_limit`",
        # Os dois limites saem juntos: e o defeito real (o servico fica sem
        # tecto), e um `memswap_limit` sozinho nao e o que este caso prova.
        lambda c: c.trocar(
            lint.PROD,
            r"^    mem_limit: 1024m\n    memswap_limit: 1024m\n    cpus: 0\.5$",
            "    cpus: 0.5",
        ),
    ),
    Caso(
        "sem-limite-de-cpu",
        frozenset({"sem-limite-de-cpu"}),
        "um servico deixa de ter `cpus`",
        lambda c: c.trocar(
            lint.PROD,
            r"^    mem_limit: 1024m\n    memswap_limit: 1024m\n    cpus: 0\.5$",
            "    mem_limit: 1024m\n    memswap_limit: 1024m",
        ),
    ),
    # KAM-242: cada `mem_limit` com um `memswap_limit` igual, ou seja zero de
    # *swap*. As tres formas do defeito: o `memswap_limit` em falta (o estado
    # da arvore antes do KAM-242), maior do que o limite, e `-1` (sem tecto).
    Caso(
        "swap-em-falta",
        frozenset({"memoria-com-swap"}),
        "um servico deixa de ter `memswap_limit`, e pode usar outro tanto em swap",
        lambda c: c.trocar(lint.PROD, r"^    memswap_limit: 5120m\n", ""),
    ),
    Caso(
        "swap-maior-que-o-limite",
        frozenset({"memoria-com-swap"}),
        "o `memswap_limit` passa a ser o dobro do `mem_limit`",
        lambda c: c.trocar(lint.PROD, r"^    memswap_limit: 3072m$", "    memswap_limit: 6g"),
    ),
    Caso(
        "swap-ilimitado",
        frozenset({"memoria-com-swap"}),
        "o `memswap_limit` passa a `-1`, swap sem limite",
        lambda c: c.trocar(lint.PROD, r"^    memswap_limit: 48m$", "    memswap_limit: -1"),
    ),
    Caso(
        "capacidade-acrescentada",
        frozenset({"capacidade-acrescentada"}),
        "um servico acrescenta uma capacidade que ninguem nomeou",
        lambda c: c.trocar(
            lint.PROD,
            r"^    mem_limit: 1024m$",
            "    cap_add:\n      - SYS_ADMIN\n    mem_limit: 1024m",
        ),
    ),
    # ------------------------------------------------- as fugas de isolamento
    #
    # Os cinco casos seguintes nasceram de um **buraco medido**: a primeira
    # versao deste lint passava em silencio por todos eles. O `network_mode:
    # host` e o pior — um contentor com ele nao esta em rede nenhuma do
    # compose, pelo que as quatro redes do criterio 3 deixam de o conter, e o
    # guiao dos dez destinos continuaria verde porque mede o proxy e nao aquele
    # servico.
    Caso(
        "sem-cap-drop",
        frozenset({"sem-cap-drop"}),
        "o `cap_drop: ALL` e simplesmente apagado",
        lambda c: c.trocar(lint.PROD, r"^  cap_drop:\n    - ALL\n", ""),
    ),
    Caso(
        "sem-no-new-privileges",
        frozenset({"sem-no-new-privileges"}),
        "o `no-new-privileges` e apagado e um setuid volta a poder elevar",
        lambda c: c.trocar(lint.PROD, r"^  security_opt:\n    - no-new-privileges:true\n", ""),
    ),
    Caso(
        "fuga-privileged",
        frozenset({"fuga-de-isolamento"}),
        "um servico passa a `privileged: true`",
        lambda c: c.trocar(
            lint.PROD, r"^    mem_limit: 1024m$", "    privileged: true\n    mem_limit: 1024m"
        ),
    ),
    Caso(
        "fuga-network-mode",
        frozenset({"fuga-de-isolamento"}),
        "um servico sai das quatro redes com `network_mode: host`",
        lambda c: c.trocar(
            lint.PROD, r"^    mem_limit: 1024m$", "    network_mode: host\n    mem_limit: 1024m"
        ),
    ),
    # Os cinco casos seguintes vieram todos da **revisao adversarial**, que os
    # atravessou. O mais caro era o primeiro: o `mem_limit` e por contentor e a
    # soma contava-o uma vez por servico, pelo que o GWY reservava o dobro do
    # que o bloco propoe e o conjunto passava o tecto em 922 MiB **com o lint a
    # zero achados**.
    Caso(
        "replicas-divergentes",
        frozenset({"replicas-divergentes", "sem-duas-replicas"}),
        "as replicas do compose deixam de bater com as do manifesto",
        lambda c: c.trocar(lint.PROD, r"^      replicas: 2$", "      replicas: 3"),
    ),
    Caso(
        "memoria-por-contentor",
        frozenset({"memoria-divergente"}),
        "o `mem_limit` passa a ser o total do servico em cada replica",
        lambda c: c.trocar(
            lint.PROD,
            r"^    mem_limit: 256m\n    memswap_limit: 256m\n    cpus: 1\.0$",
            "    mem_limit: 512m\n    memswap_limit: 512m\n    cpus: 1.0",
        ),
    ),
    Caso(
        "tecto-alterado",
        frozenset({"tecto-alterado"}),
        "o tecto do criterio 4 e aberto numa linha de YAML",
        # A prova circular que a revisao encontrou: os dois lados da comparacao
        # vinham do mesmo ficheiro que a regra le.
        lambda c: c.trocar(lint.MANIFESTO, r"^fraccao_maxima_pct: 80$", "fraccao_maxima_pct: 95"),
    ),
    Caso(
        "rede-nao-declarada",
        frozenset({"rede-nao-declarada"}),
        "uma quinta rede, com rota, aparece no compose",
        lambda c: c.trocar(
            lint.PROD,
            r"^  ops:\n    driver: bridge\n    internal: true$",
            "  ops:\n    driver: bridge\n    internal: true\n  fuga:\n    driver: bridge",
        ),
    ),
    Caso(
        "no-proxy-aberto",
        frozenset({"no-proxy-aberto"}),
        "um `NO_PROXY: \"*\"` tira tudo do proxy de saida",
        lambda c: c.trocar(lint.PROD, r"^  NO_PROXY: localhost.*$", '  NO_PROXY: "*"'),
    ),
    Caso(
        "fuga-socket-do-docker",
        frozenset({"fuga-de-isolamento"}),
        "um servico monta o socket do Docker e com ele a maquina",
        lambda c: c.trocar(
            lint.PROD,
            r"^      - prometheus-data:/prometheus$",
            "      - prometheus-data:/prometheus\n      - /var/run/docker.sock:/var/run/docker.sock",
        ),
    ),
    Caso(
        "memoria-divergente",
        frozenset({"memoria-divergente"}),
        "o `mem_limit` de um servico deixa de ser o do manifesto",
        # O `memswap_limit` muda com ele, senao era tambem `memoria-com-swap`.
        lambda c: c.trocar(
            lint.PROD,
            r"^    mem_limit: 1024m\n    memswap_limit: 1024m$",
            "    mem_limit: 128m\n    memswap_limit: 128m",
        ),
    ),
    Caso(
        "soma-de-memoria",
        frozenset({"soma-de-memoria", "memoria-divergente"}),
        "a soma dos limites passa os 80% da RAM do *host*",
        # O manifesto e a fonte da soma: subir um numero la e o defeito real
        # (alguem a dar folga a um servico sem olhar ao total), e arrasta a
        # divergencia face ao compose, que e a outra metade do mesmo erro.
        lambda c: c.trocar(lint.MANIFESTO, r"^    memoria_mib: 5120$", "    memoria_mib: 25600"),
    ),
    # ------------------------------------------ criterio 5: replicas, rotas
    Caso(
        "sem-duas-replicas",
        # Baixar as replicas no compose faz as duas: o criterio 5 pede 2, e o
        # manifesto (que a soma do criterio 4 usa) passa a discordar.
        frozenset({"sem-duas-replicas", "replicas-divergentes"}),
        "o GWY ou o AGR fica com uma replica so",
        lambda c: c.trocar(lint.PROD, r"^      replicas: 2$", "      replicas: 1"),
    ),
    Caso(
        "healthcheck-sem-healthz",
        frozenset({"healthcheck-sem-healthz"}),
        "a sonda de um servico de duas replicas deixa de chamar `/healthz`",
        lambda c: c.trocar(
            lint.PROD, r"fetch\('http://127\.0\.0\.1:3000/healthz'\)", "fetch('http://127.0.0.1:3000/')"
        ),
    ),
    Caso(
        "sem-healthcheck",
        frozenset({"sem-healthcheck"}),
        "um servico deixa de ter `healthcheck` e o *rolling* fica sem sinal",
        lambda c: c.trocar(
            lint.PROD,
            r"^    healthcheck:\n      test: \[\"CMD-SHELL\", \"wget -q -O /dev/null "
            r"http://127\.0\.0\.1:9090/-/healthy \|\| exit 1\"\]$",
            "    labels:\n      sem-sonda: sim",
        ),
    ),
    Caso(
        "porta-publicada",
        frozenset({"porta-publicada"}),
        "um servico que nao e o proxy TLS publica uma porta",
        # O `litellm`, pela sonda dele: desde o KAM-247 esta em `app` e em
        # `data`, e o par `networks` + `mem_limit: 2048m` deixou de ser so dele
        # (o `chatwoot-worker` tem o mesmo).
        lambda c: c.trocar(
            lint.PROD,
            r"^    networks:\n      - app\n      - data\n    mem_limit: 2048m\n"
            r"    memswap_limit: 2048m\n    cpus: 1.5\n    healthcheck:\n"
            r"      # O `/health/liveliness` nao exige",
            '    ports:\n      - "4000:4000"\n    networks:\n      - app\n      - data\n'
            '    mem_limit: 2048m\n    memswap_limit: 2048m\n    cpus: 1.5\n    healthcheck:\n'
            '      # O `/health/liveliness` nao exige',
        ),
    ),
    Caso(
        "porta-que-nao-e-443",
        frozenset({"porta-publicada"}),
        "o proxy TLS publica uma porta externa que nao e a 443",
        # A porta **externa** e a que o criterio 5 nomeia; a interna e 8443
        # porque o binario do Caddy traz uma capacidade de ficheiro (ver o
        # `caddy/Caddyfile`). A mutacao troca a externa, que e o que conta.
        lambda c: c.trocar(lint.PROD, r'^      - "443:8443"$', '      - "8080:8443"'),
    ),
    Caso(
        "admin-sem-vpn",
        frozenset({"admin-sem-vpn", "conjunto-servico-pendente-presente"}),
        "o Grafana nasce com porta publicada em vez de so por VPN",
        # A sentinela do criterio 5. Hoje nao ha Grafana no compose: este caso
        # e a prova de que a regra morde no dia em que houver.
        lambda c: c.trocar(
            lint.PROD,
            r"^services:$",
            "services:" + _servico("grafana", '    ports:\n      - "3000:3000"\n'),
        ),
    ),
    # ------------------------------------------- ADR-001 e criterio 8
    Caso(
        "chatwoot-fala-com-a-meta",
        frozenset({"chatwoot-fala-com-a-meta"}),
        "o Chatwoot ganha credenciais da Meta e com elas um caminho proprio",
        lambda c: c.trocar(
            lint.PROD,
            r'^      DISABLE_ENTERPRISE: "true"$',
            '      DISABLE_ENTERPRISE: "true"\n      WHATSAPP_APP_ID: "123"',
        ),
    ),
    Caso(
        "flag-de-licenca",
        frozenset({"flag-de-licenca"}),
        "a edicao Enterprise do Chatwoot fica activa",
        lambda c: c.trocar(
            lint.PROD, r'^      DISABLE_ENTERPRISE: "true"$', '      DISABLE_ENTERPRISE: "false"'
        ),
    ),
    # ------------------------------------------------- criterio 2: staging
    Caso(
        "staging-ausente",
        frozenset({"staging-ausente"}),
        "o compose de *staging* desaparece",
        lambda c: c.apagar(lint.STAGING),
    ),
    Caso(
        "staging-com-outras-imagens",
        frozenset({"staging-com-outras-imagens"}),
        "*staging* deixa de correr a mesma imagem que producao",
        lambda c: c.trocar(
            lint.STAGING,
            r"image: prom/prometheus:v3\.7\.3@sha256:[0-9a-f]{64}",
            "image: prom/prometheus:v3.7.3"
            "@sha256:0000000000000000000000000000000000000000000000000000000000000000",
        ),
    ),
    Caso(
        "staging-sem-perfil-obs",
        frozenset({"staging-sem-perfil-obs", "langfuse-sem-perfil"}),
        "o perfil `staging-obs` desaparece e o Langfuse fica solto",
        lambda c: c.trocar(lint.STAGING, r"^      - staging-obs$", "      - outro-perfil"),
    ),
    Caso(
        "staging-obs-com-dados-reais",
        frozenset({"staging-obs-com-dados-reais"}),
        "*staging* passa a correr com `kamba_data_class=real`",
        lambda c: c.trocar(
            lint.STAGING,
            r"^      KAMBA_DATA_CLASS: \$\{KAMBA_DATA_CLASS:-synthetic\}$",
            "      KAMBA_DATA_CLASS: real",
        ),
    ),
    # ------------------------------- KAM-187: os quatro processos do worker
    *_casos_dos_consumidores(),
    # ------------------------------------- KAM-249: a fila com credencial
    *_casos_da_fila(),
    # ------------------------------------- KAM-251: os alvos do onboarding
    Caso(
        "onboarding-sem-alvo-renomeado",
        frozenset({"onboarding-sem-alvo"}),
        "o `job` do consumidor `dono` e renomeado no `prometheus.yml`",
        lambda c: c.trocar(
            lint.PROMETHEUS, r"^  - job_name: onboarding_provisionamento$",
            "  - job_name: onboarding_dono",
        ),
    ),
    Caso(
        "onboarding-sem-alvo-porta-do-job",
        frozenset({"onboarding-sem-alvo"}),
        "o `job` do consumidor `dono` passa a raspar a 3016",
        lambda c: c.trocar(lint.PROMETHEUS, r"^        port: 3015$", "        port: 3016"),
    ),
    Caso(
        "onboarding-sem-alvo-porta-do-processo",
        frozenset({"onboarding-sem-alvo"}),
        "o `onboarding-lote` passa a escutar na 3016 e o `job` continua na 3014",
        lambda c: c.trocar(lint.PROD, r'^      LOTE_PORT: "3014"$', '      LOTE_PORT: "3016"'),
    ),
    Caso(
        "onboarding-sem-alvo-porta-em-staging",
        frozenset({"onboarding-sem-alvo"}),
        "em *staging*, o consumidor `dono` passa a escutar na 3016",
        lambda c: c.trocar(
            lint.STAGING, r'^      PROVISIONAMENTO_PORT: "3015"$', '      PROVISIONAMENTO_PORT: "3016"'
        ),
    ),
    Caso(
        "onboarding-sem-alvo-atras-de-perfil",
        frozenset({"onboarding-sem-alvo"}),
        "o consumidor `dono` passa a arrancar so com um perfil: sem contentor, o `up` nao existe",
        lambda c: c.trocar(
            lint.PROD, r'^    command: \["node", "services/onboarding-web/dist/provisionamento\.js"\]$',
            '    command: ["node", "services/onboarding-web/dist/provisionamento.js"]\n'
            '    profiles: ["desligado"]',
        ),
    ),
    Caso(
        "onboarding-sem-alvo-outro-caminho",
        frozenset({"onboarding-sem-alvo"}),
        "o `job` do consumidor `dono` passa a raspar `/healthz`",
        lambda c: c.trocar(
            lint.PROMETHEUS, r"^  - job_name: onboarding_provisionamento$",
            "  - job_name: onboarding_provisionamento\n    metrics_path: /healthz",
        ),
    ),
)

#: Toda a regra tem de ter canario. Um `lint.REGRAS` novo sem caso aqui falha o
#: canario — e nao fica em silencio a espera de que alguem repare.
#:
#: A chave e o nome da funcao da regra; o valor, os codigos de achado que ela
#: produz e que algum caso tem de exercitar.
MINIMO_POR_REGRA: dict[str, frozenset[str]] = {
    "r_conjunto": frozenset(
        {
            "conjunto-servico-nao-declarado",
            "conjunto-servico-em-falta",
            "conjunto-servico-pendente-presente",
        }
    ),
    "r_denylist": frozenset({"denylist"}),
    "r_imagens": frozenset({"imagem-por-etiqueta", "imagem-nao-resolvida"}),
    "r_redes_declaradas": frozenset(
        {"rede-em-falta", "rede-com-rota", "rede-sem-rota", "rede-nao-declarada"}
    ),
    "r_redes_por_servico": frozenset(
        {
            "servico-em-edge", "dados-fora-de-data", "servico-na-sto",
            "servico-no-atendimento", "chatwoot-fora-do-atendimento",
            "membro-fora-do-atendimento", "fora-da-documentos",
        }
    ),
    "r_saida_pelo_proxy": frozenset(
        {"saida-sem-proxy", "allowlist-em-falta", "allowlist-sem-dono", "no-proxy-aberto"}
    ),
    "r_endurecimento": frozenset(
        {
            "utilizador-root",
            "utilizador-por-omissao",
            "sem-limite-de-memoria",
            "memoria-com-swap",
            "sem-limite-de-cpu",
            "capacidade-acrescentada",
            "sem-cap-drop",
            "sem-no-new-privileges",
            "fuga-de-isolamento",
        }
    ),
    "r_memoria": frozenset(
        {"memoria-divergente", "soma-de-memoria", "replicas-divergentes", "tecto-alterado"}
    ),
    "r_replicas_e_healthz": frozenset(
        {"sem-duas-replicas", "healthcheck-sem-healthz", "sem-healthcheck"}
    ),
    "r_portas": frozenset({"porta-publicada", "admin-sem-vpn"}),
    "r_meta_so_no_gwy": frozenset({"chatwoot-fala-com-a-meta"}),
    "r_flags_de_licenca": frozenset({"flag-de-licenca"}),
    "r_staging": frozenset(
        {
            "staging-ausente",
            "staging-com-outras-imagens",
            "staging-sem-perfil-obs",
            "staging-obs-com-dados-reais",
            "langfuse-sem-perfil",
        }
    ),
    "r_consumidores": frozenset(
        {"consumidor-em-falta", "consumidor-com-server-ts", "consumidor-mal-ligado",
         "consumidor-sem-alvo"}
    ),
    "r_fila_com_credencial": frozenset(
        {"fila-sem-credencial", "fila-senha-em-argumento", "cliente-da-fila-sem-credencial"}
    ),
    "r_armazenamento_com_credencial": frozenset(
        {"armazenamento-anonimo", "armazenamento-exposto", "armazenamento-sem-painel",
         "painel-com-par-de-administracao"}
    ),
    "r_grpc_do_armazenamento_com_mtls": frozenset(
        {"armazenamento-grpc-sem-mtls", "armazenamento-grpc-sem-certificado"}
    ),
    "r_alvos_do_onboarding": frozenset({"onboarding-sem-alvo"}),
}

#: O que se copia: so o que o `varrer` le. Copiar a arvore toda levava segundos
#: por caso e nao acrescentava nada — nenhuma regra le fora daqui.
_A_COPIAR = ("infra",)
_A_COPIAR_GLOB = ("services/*/egress.yaml",)


def _copiar(origem: Path, destino: Path) -> None:
    for parte in _A_COPIAR:
        if (origem / parte).is_dir():
            shutil.copytree(origem / parte, destino / parte)
    for padrao in _A_COPIAR_GLOB:
        for caminho in origem.glob(padrao):
            alvo = destino / caminho.relative_to(origem)
            alvo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(caminho, alvo)


def correr(raiz: Path) -> tuple[list[str], dict[str, int]]:
    """Corre todos os casos. Devolve (falhas, numeros)."""
    falhas: list[str] = []
    exercitadas: set[str] = set()

    # A linha de base: a arvore real tem de estar limpa. Sem isto, um caso que
    # «da vermelho» podia estar a dar vermelho pelo que ja la estava.
    base, _ = lint.varrer(raiz)
    if base:
        return (
            [
                "a arvore real nao esta limpa, e o canario compara com ela: "
                + "; ".join(str(a) for a in base[:5])
            ],
            {"casos": len(CASOS), "cobertos": 0, "regras_exercitadas": 0,
             "regras": len(lint.REGRAS)},
        )

    for caso in CASOS:
        with tempfile.TemporaryDirectory(prefix="compose-prod-canario-") as pasta:
            destino = Path(pasta)
            _copiar(raiz, destino)
            copia = Copia(destino)
            try:
                caso.mutacao(copia)
            except NaoSeAplica as erro:
                falhas.append(
                    f"[{caso.codigo}] a mutacao nao se aplica ({erro}). Uma mutacao "
                    "que deixou de mudar nada e uma prova que deixou de existir."
                )
                continue
            try:
                achados, _ = lint.varrer(destino)
            except lint.ConfiguracaoInvalida as erro:
                # Saida 2 tambem e morder, mas nao e o que o caso declarou: um
                # ficheiro ilegivel esconde a regra que se queria provar.
                falhas.append(
                    f"[{caso.codigo}] a mutacao tornou a configuracao ilegivel "
                    f"({erro}); esperavam-se os achados {sorted(caso.espera)}"
                )
                continue
            regras = {a.regra for a in achados}
            exercitadas |= regras & caso.espera
            em_falta = caso.espera - regras
            a_mais = regras - caso.espera - caso.tolera
            if em_falta:
                falhas.append(
                    f"[{caso.codigo}] {caso.descricao}: nao disparou "
                    f"{sorted(em_falta)} (disparou {sorted(regras) or 'nada'})"
                )
            if a_mais:
                falhas.append(
                    f"[{caso.codigo}] {caso.descricao}: disparou tambem "
                    f"{sorted(a_mais)}, que o caso nao declarou. Ser apanhado por "
                    "outra regra e sorte, nao cobertura."
                )

    # O terceiro fecho: nenhuma regra sem canario.
    nomes = {regra.__name__ for regra in lint.REGRAS}
    for nome in sorted(nomes - set(MINIMO_POR_REGRA)):
        falhas.append(
            f"a regra `{nome}` nao esta em MINIMO_POR_REGRA: uma regra nova sem "
            "canario fica em silencio."
        )
    for nome in sorted(set(MINIMO_POR_REGRA) - nomes):
        falhas.append(
            f"`{nome}` esta em MINIMO_POR_REGRA e nao e uma regra de lint.REGRAS."
        )
    for nome, codigos in sorted(MINIMO_POR_REGRA.items()):
        if nome not in nomes:
            continue
        nao_provados = codigos - exercitadas
        if nao_provados:
            falhas.append(
                f"a regra `{nome}` tem os achados {sorted(nao_provados)} sem nenhum "
                "caso a prova-los."
            )

    numeros = {
        "casos": len(CASOS),
        "cobertos": len(CASOS) - len({f.split("]")[0].lstrip("[") for f in falhas if f.startswith("[")}),
        "regras_exercitadas": len(
            {nome for nome, codigos in MINIMO_POR_REGRA.items() if codigos & exercitadas}
        ),
        "regras": len(lint.REGRAS),
    }
    return falhas, numeros
