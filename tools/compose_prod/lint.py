"""O contrato do compose de producao do conjunto reduzido (KAM-076).

Verifica, por leitura, os criterios 1 a 5 e 8 do bloco KAM-076 — os que se
podem afirmar sobre um ficheiro. Os que exigem contentores a correr estao
noutro sitio, de proposito:

| Criterio | Onde se prova | Porque |
|---|---|---|
| 1 denylist, conjunto exacto | aqui | e uma propriedade do ficheiro |
| 2 imagens por digest | aqui, e `supply_chain imagens` | ver a nota abaixo |
| 3 redes isoladas, egress | aqui (a forma) e `compose_prod egress-dez` (o facto) | uma rota nao se le |
| 4 endurecimento e limites | aqui, e `supply_chain runtime` | ver a nota abaixo |
| 5 replicas, `/healthz`, portas | aqui | forma do ficheiro |
| 6 compatibilidade da fila | `docs/adr/ADR-L009-ensaio-da-valkey.md` | exige a fila a correr |
| 7 SeaweedFS (D6) | `docs/evidencia/KAM-076.md` §6 | a D6 esta aberta |
| 8 *flags* de licenca | aqui (Chatwoot, Langfuse) | a do Medusa saiu com ele (KAM-417) |

## O QUE ESTE MODULO **NAO** VERIFICA, E JA ESTA VERIFICADO

Duas coisas do criterio 4 nao tem regra aqui, e a ausencia e deliberada:

* **`read_only: true`** — o `supply_chain runtime` ja o exige em **todos** os
  servicos de **todos** os compose do repositorio (`fs-so-de-leitura`), e com
  canario proprio. Repeti-lo aqui dava duas mensagens para o mesmo defeito e
  duas regras a divergir com o tempo.
* **imagem por `@sha256:` e no inventario** — o `supply_chain imagens` ja o
  exige em todo o repositorio, com o digest lido da fonte e a entrada morta
  tambem apanhada. A regra `imagem-por-etiqueta` daqui **existe mesmo assim**,
  e e a unica duplicacao consciente: o criterio 2 do KAM-076 pede «um teste de
  CI falha caso contrario» **sobre o ficheiro de producao**, e um gate que vive
  no varrimento do repositorio inteiro nao diz, quando falha, que foi o
  ficheiro de producao que o quebrou. A mensagem diferente e o que se ganha.

## A REGRA QUE NAO MORDE HOJE, E ESTA DITO

`admin-sem-vpn` (criterio 5: «Medusa admin e Grafana so por VPN») **ve zero
servicos**: nem o `medusa` nem o `grafana` estao no compose de producao — o
primeiro saiu do Piloto (D3, KAM-417), os dois ultimos sao AGPL-3.0, que
o `ci/licenses.yaml` nega (KAM-080). E uma **sentinela**: fica verde sobre nada
e dispara no dia em que um deles nascer com `ports:`. Esta nomeada como tal na
verificacao dos criterios, e nao dada por cumprida — a forma e a mesma do
`_rotas_internas_do_com` em `tools/lint_arch/api_interna.py`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from kamba_yaml import YamlSubsetError, load_file
from supply_chain import arvore_yaml
from supply_chain import compose as compose_mod

PROD = "infra/compose/docker-compose.prod.yml"
STAGING = "infra/compose/docker-compose.staging.yml"
MANIFESTO = "infra/compose/conjunto-reduzido.yaml"
ALLOWLIST = "infra/egress/proxy-saida.yaml"
ENVOY = "infra/compose/envoy/envoy.yaml"

#: As quatro redes do `docs/tecnica/09` §3.2 regra 2, e qual delas tem rota.
#: `edge` e a unica nao-interna: e a propriedade que faz o resto funcionar.
#: A quinta, `sto`, e do KAM-255: interna, e so com os membros de `SO_NA_STO`.
REDES = {"edge": False, "app": True, "data": True, "ops": True, "sto": True,
         "atendimento": True, "atendimento-dados": True, "documentos": True}

#: KAM-255: os **unicos** membros da `sto`. A borda le por ela um objecto do
#: armazenamento por URL assinado, sem entrar em `data`, onde estao a base e a
#: fila. Um terceiro membro era um caminho da borda, ou para a borda, que esta
#: rede nao foi feita para dar.
SO_NA_STO = frozenset({"proxy-tls", "seaweedfs"})

#: Os unicos servicos que podem estar em `edge`. Um servico de aplicacao aqui
#: era um caminho para fora que ninguem registava.
SO_EM_EDGE = frozenset({"proxy-tls", "proxy-saida"})

#: Servicos de dados: estao **so** em `data`. Nao e o mesmo que estar em `data`
#: — o `gwy` tambem esta, e deve estar.
SO_EM_DATA = frozenset({"postgres", "queue", "seaweedfs"})

#: KAM-428: as duas redes do Chatwoot (KAM-333, decisao do fundador de 2026-12-11, «A»),
#: com os membros de cada uma, **nem mais nem menos**: sem a base, a fila, a borda ou o HND
#: na rede dele, o Chatwoot arranca isolado e ninguem o ve. Ele esta nas duas e em mais nenhuma: com o
#: `SAFE_FETCH_ALLOW_PRIVATE_NETWORK` ligado, um webhook de um administrador de conta
#: chega a tudo o que partilhar uma rede com ele, e o AGR, o COM e o PAY estao na `app`.
MEMBROS_DO_ATENDIMENTO = {
    "atendimento": frozenset(
        {"chatwoot", "chatwoot-worker", "onboarding-lote", "proxy-tls", "worker-canal-hnd"}
    ),
    "atendimento-dados": frozenset({"chatwoot", "chatwoot-worker", "postgres", "queue"}),
}
#: KAM-591: os **unicos** membros da `documentos`. O `conversor` e o `antivirus` abrem ficheiros feitos por estranhos,
#: e as redes deles sao estas e mais nenhuma: noutra, quem lhes tomasse o processo chegava ao que la estivesse.
NA_DOCUMENTOS = frozenset({"antivirus", "conversor", "onboarding-lote"})
REDES_DE_QUEM_ABRE = {"antivirus": frozenset({"app", "documentos"}), "conversor": frozenset({"documentos"})}
CHATWOOT = frozenset({"chatwoot", "chatwoot-worker"})

#: Criterio 5: duas replicas e `/healthz`. O bloco diz «GWY e *workers* AGR».
DUAS_REPLICAS = frozenset({"gwy", "agr"})

#: KAM-187: a imagem do `worker-canal`, e os processos (quatro, cinco desde o
#: KAM-194) que o compose de
#: producao e o de *staging* **tem** de correr com ela.
#:
#: NASCEU DE UM VERDE SOBRE UMA FILA PARADA. O manifesto declarava o
#: `worker-canal` `presente` com a razao «Consumidor da fila de entrada», e este
#: lint passava, porque conferia o **nome** do servico e nao o que ele corre: o
#: servico nao tinha `command:`, corria o `CMD` da imagem — o `server.ts`, que
#: so serve `/healthz` — e ninguem consumia a `wa-inbound`. A regra confere o
#: `command:` de cada servico construido com esta imagem.
IMAGEM_DO_WORKER = "services/worker-canal/Dockerfile"
CONSUMIDORES = (
    "services/worker-canal/src/entrada.ts",
    "services/worker-canal/src/agr_shim.ts",
    "services/worker-canal/src/publicador.ts",
    "services/worker-canal/src/consumidor.ts",
    # KAM-194: a ponte fila -> consumidor Python. Corre em **dois** servicos,
    # um por alvo (`worker-canal-ponte-idx` e `worker-canal-ponte-agr`), e a
    # regra so exige que **algum** a corra; a ligacao confere-se em cada um.
    "services/worker-canal/src/ponte.ts",
)
#: O `CMD` da imagem. Nao consome nada; um servico que o corra e uma sonda verde
#: sobre trabalho que ninguem faz.
SONDA_DO_WORKER = "services/worker-canal/src/server.ts"
PROMETHEUS = "infra/compose/prometheus/prometheus.yml"
#: Por processo: o `job` do Prometheus, a variavel e o valor da porta, as
#: variaveis que o processo **exige no arranque** (lidas do `exigir(...)` de cada
#: ficheiro de `services/worker-canal/src/`) e o maximo de replicas (`None`
#: quando escala com replicas).
PROCESSOS: dict[str, tuple[str, str, int, tuple[str, ...], int | None]] = {
    "services/worker-canal/src/entrada.ts": (
        "entrada", "ENTRADA_PORT", 3013,
        ("KAMBA_QUEUE_URL", "KAMBA_ENTRADA_DB_URL", "KAMBA_CHR_RESOLVER_DB_URL",
         "KAMBA_CHR_IDENTITY_DB_URL", "KAMBA_FASE", "KAMBA_ENV",
         "KAMBA_SECRET_PEPPER_CONTACT_HMAC", "KAMBA_SECRET_KEK_CONTACT_DEK",
         # KAM-231 (decisao do fundador de 2026-11-21, P4 A): o MED da foto do
         # dono corre neste processo, e o `midiaDaEntrada` recusa o arranque em
         # `staging` e `prod` sem os tres segredos e sem o armazenamento. A
         # `KAMBA_STORAGE_DESTINO_APD_REF` nao esta aqui: so e exigida fora de
         # `AO`, e e o `lerConfig` que o decide.
         "KAMBA_SECRET_KEK_TOKEN_CLIENTE", "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID",
         "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY", "KAMBA_STORAGE_ENDPOINT",
         "KAMBA_STORAGE_BUCKET", "KAMBA_STORAGE_REGION",
         "KAMBA_STORAGE_DESTINO_COUNTRY", "KAMBA_STORAGE_DESTINO_PROVIDER"),
        None,
    ),
    "services/worker-canal/src/agr_shim.ts": (
        "agr_shim", "AGR_SHIM_PORT", 3025,
        ("KAMBA_REDIS_URL", "KAMBA_AGR_URL", "KAMBA_ENV", "KAMBA_SECRET_AGR_INTERNAL_TOKEN"),
        None,
    ),
    "services/worker-canal/src/publicador.ts": (
        "publicador", "PUBLICADOR_PORT", 3011,
        ("KAMBA_QUEUE_URL", "KAMBA_PUBLICADOR_DB_URL"),
        None,
    ),
    "services/worker-canal/src/consumidor.ts": (
        "consumidor", "CONSUMIDOR_PORT", 3012,
        ("KAMBA_QUEUE_URL", "KAMBA_CONSUMER", "KAMBA_CONSUMIDOR_DB_URL",
         "KAMBA_CONSUMIDOR_OPS_DB_URL",
         # KAM-227: o `outbound` exige a terceira ligacao, a da identidade.
         "KAMBA_CONSUMIDOR_IDENTITY_DB_URL"),
        1,
    ),
    # Os quatro do `exigir(...)` do `ponte.ts`, mais o `KAMBA_ENV`: o processo
    # cai em `dev` sem ele, e um `dev` em producao serve segredos de `dev`. O
    # maximo e 1 pela razao do consumidor — concorrencia 1 por particao.
    "services/worker-canal/src/ponte.ts": (
        "ponte", "PONTE_PORT", 3194,
        ("KAMBA_REDIS_URL", "KAMBA_PONTE_CONSUMERS", "KAMBA_PONTE_ALVO",
         "KAMBA_PONTE_SEGREDO", "KAMBA_ENV"),
        1,
    ),
}

#: Processos cujo segredo obrigatorio vem **nomeado por outra variavel**. O
#: `ponte.ts` le em `KAMBA_PONTE_SEGREDO` o **id** do segredo que apresenta, e o
#: `Secrets.arrancar` exige `KAMBA_SECRET_<ID EM MAIUSCULAS>` no arranque. Um
#: servico que nomeie um segredo e receba outro nao arranca — ou, pior, arranca
#: com a credencial de outro alvo. A lista de ids e a `SEGREDOS_DA_PONTE` do
#: proprio `ponte.ts`.
SEGREDO_NOMEADO: dict[str, tuple[str, tuple[str, ...]]] = {
    "services/worker-canal/src/ponte.ts": (
        "KAMBA_PONTE_SEGREDO", ("agr_internal_token", "idx_internal_token"),
    ),
}

#: O unico servico que publica porta, e a unica porta. O WireGuard corre no
#: *host* (KAM-075) e nao em contentor.
QUEM_PUBLICA = {"proxy-tls": {"443"}}

#: Criterio 5, sentinela: admin que so se alcanca por VPN nao publica porta.
SO_POR_VPN = frozenset({"medusa", "grafana"})

#: Criterio 2: o perfil que **so** existe em *staging*. O Langfuse v4 corre la
#: com dados sinteticos (ADR-018) e nunca em producao.
PERFIL_OBS = "staging-obs"

#: As capacidades que cada servico pode acrescentar, por nome. Toda a pilha
#: corre com `cap_drop: ALL`; o que esta aqui e a excepcao, e tem de ser
#: nomeada uma a uma para que nenhuma entre em silencio.
#:
#: Ha **uma**, e nao e para ser usada: o `/usr/bin/caddy` traz
#: `cap_net_bind_service=ep` como capacidade de **ficheiro**, e com
#: `cap_drop: ALL` o kernel recusa **executar** o binario — medido a
#: 2026-11-03, com e sem `no-new-privileges`. O Caddy escuta em 8443, acima de
#: 1024, pelo que a capacidade fica concedida e nunca exercida.
CAPACIDADES_PERMITIDAS: dict[str, frozenset[str]] = {
    "proxy-tls": frozenset({"NET_BIND_SERVICE"}),
}

#: Chaves que, num servico, desfazem o isolamento que os criterios 3 e 4
#: constroem. **Nenhuma pode aparecer**, e nao ha excepcao nomeada: se alguma
#: vier a ser necessaria, entra aqui com a razao, como as capacidades.
#:
#: NASCEU DE UM BURACO MEDIDO. A primeira versao deste lint verificava o
#: utilizador, os limites e as capacidades acrescentadas — e **passava em
#: silencio** por `privileged: true`, por `network_mode: host`, por `pid: host`
#: e pelo `cap_drop: ALL` simplesmente apagado. O `network_mode: host` e o pior
#: dos quatro: um contentor com ele nao esta em rede nenhuma do compose, pelo
#: que as quatro redes do criterio 3 deixam de o conter — e o guiao dos dez
#: destinos continuaria verde, porque mede o proxy e nao aquele servico.
CHAVES_DE_FUGA: dict[str, str] = {
    "privileged": "um contentor privilegiado tem todas as capacidades e acesso aos dispositivos do *host*",
    "network_mode": "tira o servico das redes do compose; com `host` as quatro redes do criterio 3 deixam de o conter",
    "pid": "partilhar o espaco de PIDs do *host* deixa o contentor ver e sinalizar processos de fora",
    "ipc": "partilhar o IPC do *host* abre memoria partilhada entre o contentor e a maquina",
    "userns_mode": "desfaz o mapeamento de utilizadores, e com ele o valor de correr nao-root",
    "cgroup": "partilhar o cgroup do *host* desfaz os limites do criterio 4",
    "devices": "expor um dispositivo do *host* e expor o *host*",
    "device_cgroup_rules": "idem, pela regra de cgroup",
    # As tres seguintes vieram da revisao adversarial, que as atravessou todas.
    "dns": "um resolvedor proprio contorna o DNS do compose, e com ele a allowlist por FQDN do proxy",
    "extra_hosts": "fixar um IP para um FQDN engana a allowlist: o `:authority` continua permitido e o destino e outro",
    "dns_search": "um dominio de busca proprio muda o que um nome curto resolve",
}

#: O que **tem** de estar em todos os servicos, e o valor que conta.
#: `read_only` nao esta aqui: ja e `fs-so-de-leitura` do `supply_chain runtime`.
CAP_DROP_EXIGIDO = "ALL"
SECURITY_OPT_EXIGIDO = "no-new-privileges:true"

#: Montar isto num contentor e dar-lhe o *daemon* do Docker, e com ele a
#: maquina inteira. Nenhum servico do conjunto reduzido precisa.
SOCKET_DO_DOCKER = "/var/run/docker.sock"

#: O tecto do criterio 4, **em codigo**, para que os dois lados da comparacao
#: nao venham do mesmo ficheiro que a regra le.
#:
#: NASCEU DE UMA PROVA CIRCULAR MEDIDA. O manifesto declara `host_ram_mib` e
#: `fraccao_maxima_pct`, e a regra comparava a soma contra eles: subir
#: `fraccao_maxima_pct` de 80 para 95, ou `host_ram_mib` de 32768 para 65536,
#: punha o lint verde sobre uma pilha que nao cabe. Os numeros do criterio —
#: «<= 80% da RAM do *host* (<= 25,6 GB em 32 GB)» e o perfil P0 de 32 GB do
#: `docs/tecnica/09` §4.4 — passam a estar aqui, e o manifesto tem de concordar
#: com eles. Mudar o tecto deixa de ser uma linha de YAML: e uma alteracao de
#: codigo, que se ve numa revisao.
HOST_RAM_MIB = 32 * 1024
FRACCAO_MAXIMA_PCT = 80

#: ADR-001: o Chatwoot nunca fala com a Meta; o GWY e o unico endpoint. Estas
#: tres variaveis dao-lhe um caminho proprio para o mesmo numero.
META_NO_CHATWOOT = ("WHATSAPP_APP_ID", "WHATSAPP_CONFIGURATION_ID", "WHATSAPP_APP_SECRET")

#: Criterio 8: as *flags* de edicao paga que tem de estar inactivas, por
#: servico, e o valor que as desliga. As do Medusa sairam com ele
#: (D2 do KAM-417).
FLAGS_DE_LICENCA = {
    "chatwoot": ("DISABLE_ENTERPRISE", "true"),
    "chatwoot-worker": ("DISABLE_ENTERPRISE", "true"),
}

#: Quem sai para fora passa pelo proxy. Um servico de `app` com destinos
#: declarados e sem `HTTPS_PROXY` tem o contrato num ficheiro e a rota noutro.
VARIAVEL_DE_SAIDA = "HTTPS_PROXY"
PROXY_ESPERADO = "http://proxy-saida:3128"

_MEMORIA = re.compile(r"^(?P<numero>[0-9]+(?:\.[0-9]+)?)(?P<unidade>[kmgt]?)b?$", re.IGNORECASE)
_UNIDADES = {"": 1 / (1024 * 1024), "k": 1 / 1024, "m": 1.0, "g": 1024.0, "t": 1024.0 * 1024}


class ConfiguracaoInvalida(ValueError):
    """Um ficheiro de politica em falta ou ilegivel. Saida 2, nunca achado.

    Um manifesto que nao se le nao pode parecer um compose conforme.
    """


@dataclass(frozen=True)
class Achado:
    regra: str
    ficheiro: str
    linha: int
    mensagem: str

    def __str__(self) -> str:
        onde = f"{self.ficheiro}:{self.linha}" if self.linha else self.ficheiro
        return f"[{self.regra}] {onde}: {self.mensagem}"


@dataclass(frozen=True)
class Servico:
    """Um servico do manifesto `conjunto-reduzido.yaml`.

    `memoria_mib` e o **total do servico**; `replicas` diz por quantos
    contentores esse total se divide. A distincao custou um defeito: ver a nota
    no cabecalho do manifesto.
    """

    nome: str
    estado: str
    memoria_mib: int
    rede: str | None
    ticket: str | None
    replicas: int = 1


@dataclass
class Dados:
    raiz: Path
    #: nome -> Servico, do manifesto.
    manifesto: dict[str, Servico]
    #: nome -> razao, da *denylist*.
    proibidos: dict[str, str]
    host_ram_mib: int
    fraccao_maxima_pct: int
    #: O compose de producao, lido.
    prod: compose_mod.Compose
    #: O texto cru do compose de producao: a *denylist* le-o todo, e nao so os
    #: nomes dos servicos. Um `langfuse` num `volumes:` ou num `command:` conta.
    prod_texto: str
    #: O compose de *staging*, se existir.
    staging: compose_mod.Compose | None
    #: fqdn -> servicos que o declaram, de `egress.yaml` de quem corre em `app`.
    declarados: dict[str, set[str]]
    #: fqdn de `infra/egress/proxy-saida.yaml`.
    allowlist: set[str]


# --------------------------------------------------------------------- leitura


def _memoria_mb(texto: str) -> float | None:
    correspondencia = _MEMORIA.match(texto.strip())
    if not correspondencia:
        return None
    numero = float(correspondencia.group("numero"))
    return numero * _UNIDADES[correspondencia.group("unidade").lower()]


def _ler_manifesto(raiz: Path) -> tuple[dict[str, Servico], dict[str, str], float, float]:
    caminho = raiz / MANIFESTO
    if not caminho.is_file():
        raise ConfiguracaoInvalida(f"manifesto ausente: {MANIFESTO}")
    try:
        dados = load_file(caminho)
    except YamlSubsetError as excepcao:
        raise ConfiguracaoInvalida(f"{MANIFESTO}: ilegivel: {excepcao}") from excepcao

    servicos: dict[str, Servico] = {}
    for item in dados.get("servicos") or []:
        nome = item.get("nome")
        estado = item.get("estado")
        if not nome or estado not in ("presente", "pendente"):
            raise ConfiguracaoInvalida(
                f"{MANIFESTO}: servico sem `nome` ou com `estado` que nao e "
                f"`presente` nem `pendente`: {item!r}"
            )
        if nome in servicos:
            raise ConfiguracaoInvalida(f"{MANIFESTO}: `{nome}` declarado duas vezes")
        if estado == "pendente" and not item.get("ticket"):
            raise ConfiguracaoInvalida(
                f"{MANIFESTO}: `{nome}` esta `pendente` sem `ticket`. Um servico "
                "que falta sem ticket e um servico que ninguem vai trazer."
            )
        try:
            memoria = int(item.get("memoria_mib"))
        except (TypeError, ValueError) as excepcao:
            raise ConfiguracaoInvalida(
                f"{MANIFESTO}: `{nome}` sem `memoria_mib` legivel (inteiro, em MiB)"
            ) from excepcao
        try:
            replicas = int(item.get("replicas") or 1)
        except (TypeError, ValueError) as excepcao:
            raise ConfiguracaoInvalida(
                f"{MANIFESTO}: `{nome}` tem `replicas` ilegivel"
            ) from excepcao
        if replicas < 1:
            raise ConfiguracaoInvalida(f"{MANIFESTO}: `{nome}` tem `replicas` < 1")
        if memoria % replicas:
            raise ConfiguracaoInvalida(
                f"{MANIFESTO}: `{nome}` tem {memoria} MiB para {replicas} replicas, "
                "que nao divide em inteiros — o `mem_limit` por contentor nao daria "
                "um numero exacto e a soma deixaria de fechar."
            )
        servicos[nome] = Servico(
            nome, estado, memoria, item.get("rede"), item.get("ticket"), replicas
        )

    proibidos: dict[str, str] = {}
    for item in dados.get("proibidos") or []:
        nome = item.get("nome")
        if not nome or not item.get("adr"):
            raise ConfiguracaoInvalida(
                f"{MANIFESTO}: entrada de `proibidos` sem `nome` ou sem `adr`: {item!r}"
            )
        proibidos[nome] = item.get("razao") or ""
    if not proibidos:
        raise ConfiguracaoInvalida(
            f"{MANIFESTO}: `proibidos` vazia. Uma *denylist* vazia passa sempre, "
            "e o criterio 1 nomeia seis servicos."
        )
    if not servicos:
        raise ConfiguracaoInvalida(f"{MANIFESTO}: `servicos` vazia")

    try:
        ram = int(dados.get("host_ram_mib"))
        fraccao = int(dados.get("fraccao_maxima_pct"))
    except (TypeError, ValueError) as excepcao:
        raise ConfiguracaoInvalida(
            f"{MANIFESTO}: `host_ram_mib` ou `fraccao_maxima_pct` ilegivel"
        ) from excepcao
    if not 0 < fraccao <= 100:
        raise ConfiguracaoInvalida(
            f"{MANIFESTO}: `fraccao_maxima_pct` fora de (0, 100]"
        )
    return servicos, proibidos, ram, fraccao


def _ler_compose(raiz: Path, relativo: str, obrigatorio: bool) -> compose_mod.Compose | None:
    caminho = raiz / relativo
    if not caminho.is_file():
        if obrigatorio:
            raise ConfiguracaoInvalida(f"compose ausente: {relativo}")
        return None
    try:
        return compose_mod.ler(caminho, raiz)
    except arvore_yaml.YamlIlegivel as excepcao:
        raise ConfiguracaoInvalida(f"{relativo}: ilegivel: {excepcao}") from excepcao


def _ler_saidas(raiz: Path) -> tuple[dict[str, set[str]], set[str]]:
    """Os destinos declarados por servico, e a allowlist do proxy."""
    declarados: dict[str, set[str]] = {}
    for caminho in sorted((raiz / "infra" / "egress").glob("*.yaml")) + sorted(
        (raiz / "services").glob("*/egress.yaml")
    ):
        try:
            dados = load_file(caminho)
        except YamlSubsetError as excepcao:
            raise ConfiguracaoInvalida(f"{caminho.name}: ilegivel: {excepcao}") from excepcao
        servico = dados.get("servico")
        if not servico:
            raise ConfiguracaoInvalida(f"{caminho.name}: sem `servico`")
        for destino in dados.get("destinos") or []:
            if destino.get("so_em") == "staging":
                # KAM-428: a *sandbox* do ProxyPay. Producao nao a pede, e na
                # allowlist dela fica `allowlist-sem-dono`.
                continue
            fqdn = destino.get("fqdn")
            if fqdn:
                declarados.setdefault(servico, set()).add(fqdn)

    caminho = raiz / ALLOWLIST
    if not caminho.is_file():
        raise ConfiguracaoInvalida(f"allowlist ausente: {ALLOWLIST}")
    try:
        dados = load_file(caminho)
    except YamlSubsetError as excepcao:
        raise ConfiguracaoInvalida(f"{ALLOWLIST}: ilegivel: {excepcao}") from excepcao
    if dados.get("por_omissao") != "negar":
        raise ConfiguracaoInvalida(
            f"{ALLOWLIST}: `por_omissao` nao e `negar`. A allowlist do proxy de "
            "saida que nao negue por omissao nao e uma allowlist."
        )
    allowlist = {d.get("fqdn") for d in (dados.get("destinos") or []) if d.get("fqdn")}
    return declarados, allowlist


def ler(raiz: Path) -> Dados:
    manifesto, proibidos, ram, fraccao = _ler_manifesto(raiz)
    prod = _ler_compose(raiz, PROD, obrigatorio=True)
    assert prod is not None
    declarados, allowlist = _ler_saidas(raiz)
    return Dados(
        raiz=raiz,
        manifesto=manifesto,
        proibidos=proibidos,
        host_ram_mib=ram,
        fraccao_maxima_pct=fraccao,
        prod=prod,
        prod_texto=(raiz / PROD).read_text(encoding="utf-8"),
        staging=_ler_compose(raiz, STAGING, obrigatorio=False),
        declarados=declarados,
        allowlist=allowlist,
    )


# ---------------------------------------------------------------- utilitarios


#: Os utilitarios recebem o **ficheiro** e nao os `Dados`, de proposito: a
#: primeira versao lia sempre `dados.prod.documento`, e usada numa regra de
#: *staging* resolvia os nos de um ficheiro contra a arvore do outro. Nao dava
#: erro — dava silencio.


def _valor(ficheiro: compose_mod.Compose, chaves: dict, chave: str) -> str | None:
    no = chaves.get(chave)
    if no is None:
        return None
    return ficheiro.documento.resolver(no).texto()


def _lista(ficheiro: compose_mod.Compose, chaves: dict, chave: str) -> list[str]:
    no = chaves.get(chave)
    if no is None:
        return []
    try:
        return ficheiro.documento.itens(no)
    except arvore_yaml.YamlIlegivel:
        return []


def _submapa(ficheiro: compose_mod.Compose, chaves: dict, chave: str) -> dict:
    no = chaves.get(chave)
    if no is None:
        return {}
    try:
        return ficheiro.documento.mapa(ficheiro.documento.resolver(no))
    except arvore_yaml.YamlIlegivel:
        return {}


def _ambiente(ficheiro: compose_mod.Compose, chaves: dict) -> dict[str, str]:
    """O ambiente do processo: `environment:` e, desde o KAM-260, `x-segredos:`.

    Os segredos de `prod` chegam ao processo pelo ficheiro que o lancador carrega
    (`segredos.py`), e nao pelo `environment:` do contentor; para quem pergunta
    «que variaveis tem o processo», sao as duas.
    """
    resultado = _mapa_de_ambiente(ficheiro, chaves.get("environment"))
    resultado.update(_mapa_de_ambiente(ficheiro, chaves.get("x-segredos")))
    return resultado


def _mapa_de_ambiente(ficheiro: compose_mod.Compose, no) -> dict[str, str]:
    """Um mapa de ambiente do compose, em qualquer das duas formas."""
    if no is None:
        return {}
    documento = ficheiro.documento
    no = documento.resolver(no)
    # Forma de lista: `- NOME=valor`.
    if no.filhos and all(filho.chave is None for filho in no.filhos):
        resultado: dict[str, str] = {}
        for item in documento.itens(no):
            nome, _, valor = item.partition("=")
            resultado[nome.strip()] = valor.strip()
        return resultado
    try:
        return {
            nome: documento.resolver(filho).texto()
            for nome, filho in documento.mapa(no).items()
        }
    except arvore_yaml.YamlIlegivel:
        return {}


def _linha(chaves: dict, chave: str, por_omissao: int) -> int:
    no = chaves.get(chave)
    return no.linha if no is not None else por_omissao


def _replicas(dados: Dados, chaves: dict) -> int:
    """`deploy.replicas` do compose, ou 1. **E honrado fora de swarm** (medido)."""
    deploy = _submapa(dados.prod, chaves, "deploy")
    if "replicas" not in deploy:
        return 1
    texto = dados.prod.documento.resolver(deploy["replicas"]).texto()
    try:
        return int(texto)
    except ValueError:
        return 1


# -------------------------------------------------------------------- regras
#
# Uma funcao por regra. Cada uma devolve achados e nenhuma levanta: um ficheiro
# que nao se le e `ConfiguracaoInvalida` na leitura, nao achado numa regra.


def r_conjunto(dados: Dados) -> list[Achado]:
    """Criterio 1: o compose lista **exactamente** o conjunto reduzido."""
    achados: list[Achado] = []
    no_compose = set(dados.prod.servicos)
    presentes = {n for n, s in dados.manifesto.items() if s.estado == "presente"}
    pendentes = {n for n, s in dados.manifesto.items() if s.estado == "pendente"}

    for nome in sorted(no_compose - set(dados.manifesto)):
        achados.append(
            Achado(
                "conjunto-servico-nao-declarado", dados.prod.ficheiro,
                dados.prod.servicos[nome][0].linha,
                f"o servico `{nome}` nao consta de {MANIFESTO}. Um servico novo em "
                "producao passa pelo manifesto, com a razao e a memoria, ou nao passa.",
            )
        )
    for nome in sorted(presentes - no_compose):
        achados.append(
            Achado(
                "conjunto-servico-em-falta", MANIFESTO, 0,
                f"`{nome}` esta `presente` no manifesto e **nao** esta em "
                f"{PROD}. O criterio 1 diz «exactamente», e isto e o outro sentido.",
            )
        )
    for nome in sorted(pendentes & no_compose):
        servico = dados.manifesto[nome]
        achados.append(
            Achado(
                "conjunto-servico-pendente-presente", dados.prod.ficheiro,
                dados.prod.servicos[nome][0].linha,
                f"`{nome}` esta `pendente` no manifesto (ticket {servico.ticket}) e "
                "apareceu no compose. Se entrou, passa a `presente` com a memoria "
                "contada na soma do criterio 4.",
            )
        )
    return achados


def r_denylist(dados: Dados) -> list[Achado]:
    """Criterio 1: os seis nomes proibidos nao aparecem no ficheiro de producao.

    Le o **texto todo** e nao so os nomes dos servicos: um `langfuse` num
    `image:`, num `volumes:`, num `command:` ou numa variavel de ambiente punha
    o servico em producao tal como um `services:` o faria.

    Os comentarios **saltam-se**, e e a mesma razao do `tools/lint_arch/api_interna.py`:
    este ficheiro explica por escrito porque e que o Langfuse nao entra, e um
    *lint* que falhasse por isso proibia documentar a propria regra.

    A fronteira e por caractere nao alfanumerico, como a `tools/blocklist.yaml`:
    apanha `langfuse`, `langfuse/langfuse` e `langfuse-worker`, e nao apanha uma
    palavra que apenas contenha o nome.
    """
    achados: list[Achado] = []
    for numero, linha in enumerate(dados.prod_texto.split("\n"), start=1):
        sem_comentario = linha.split("#", 1)[0]
        if not sem_comentario.strip():
            continue
        for nome, razao in sorted(dados.proibidos.items()):
            if re.search(rf"(?:^|[^a-z0-9]){re.escape(nome)}(?:[^a-z0-9]|$)",
                         sem_comentario, re.IGNORECASE):
                achados.append(
                    Achado(
                        "denylist", dados.prod.ficheiro, numero,
                        f"`{nome}` aparece no ficheiro de producao. {razao.strip()} "
                        "Fora de producao nao e o mesmo que fora do repositorio: em "
                        "*staging* alguns destes correm, e e la que entram.",
                    )
                )
    return achados


def r_imagens(dados: Dados) -> list[Achado]:
    """Criterio 2: 100% das imagens do ficheiro de producao por `@sha256:`.

    Duplica de proposito o `supply_chain imagens` — a razao esta no cabecalho
    deste modulo: um gate do repositorio inteiro nao diz, ao falhar, que foi o
    compose de producao que o quebrou.
    """
    achados: list[Achado] = []
    documento = dados.prod.documento
    for nome, (_no, chaves) in sorted(dados.prod.servicos.items()):
        if "image" not in chaves:
            continue
        no = documento.resolver(chaves["image"])
        bruto = no.texto()
        valor, _ = compose_mod.resolver_interpolacao(bruto)
        if valor is None:
            achados.append(
                Achado(
                    "imagem-nao-resolvida", dados.prod.ficheiro, no.linha,
                    f"a imagem de `{nome}` (`{bruto}`) depende de um valor que nao "
                    "esta no repositorio. De-lhe uma omissao com digest "
                    "(`${VAR:-nome:etiqueta@sha256:...}`).",
                )
            )
            continue
        if "@sha256:" not in valor:
            achados.append(
                Achado(
                    "imagem-por-etiqueta", dados.prod.ficheiro, no.linha,
                    f"a imagem de `{nome}` (`{valor}`) vem por etiqueta e nao por "
                    "digest. Uma etiqueta pode passar a apontar para outra imagem; "
                    "leia o digest da fonte e registe-o em ci/supply-chain/imagens.yaml.",
                )
            )
    return achados


def r_redes_declaradas(dados: Dados) -> list[Achado]:
    """Criterio 3: as redes de `REDES` existem, e so `edge` tem rota para fora."""
    achados: list[Achado] = []
    documento = dados.prod.documento
    topo = documento.mapa(documento.raiz)
    if "networks" not in topo:
        return [
            Achado(
                "rede-em-falta", dados.prod.ficheiro, 0,
                "o compose de producao nao declara `networks:`. O criterio 3 pede "
                "redes isoladas.",
            )
        ]
    declaradas = documento.mapa(documento.resolver(topo["networks"]))
    for rede, interna_esperada in REDES.items():
        if rede not in declaradas:
            achados.append(
                Achado(
                    "rede-em-falta", dados.prod.ficheiro, topo["networks"].linha,
                    f"a rede `{rede}` nao esta declarada. As do `docs/tecnica/09` "
                    f"§3.2 regra 2 sao {', '.join(f'`{r}`' for r in REDES)}.",
                )
            )
            continue
        corpo = documento.mapa(documento.resolver(declaradas[rede]))
        interna = (
            documento.resolver(corpo["internal"]).texto().lower() == "true"
            if "internal" in corpo else False
        )
        if interna_esperada and not interna:
            achados.append(
                Achado(
                    "rede-com-rota", dados.prod.ficheiro, declaradas[rede].linha,
                    f"a rede `{rede}` nao e `internal: true`. Medido a 2026-11-03: "
                    "sem isto um contentor dela tem rota por omissao **e DNS** para "
                    "a Internet, e o egress deixa de passar pelo proxy.",
                )
            )
        if not interna_esperada and interna:
            achados.append(
                Achado(
                    "rede-sem-rota", dados.prod.ficheiro, declaradas[rede].linha,
                    f"a rede `{rede}` e `internal: true`. E a unica que tem de ter "
                    "rota: sem ela o `proxy-tls` nao publica 443 e o `proxy-saida` "
                    "nao tem por onde sair.",
                )
            )

    # E **nenhuma** alem das de `REDES` (quatro, e a `sto` do KAM-255). A revisao adversarial atravessou isto: uma
    # quinta rede sem `internal`, com um servico de `app` dentro, dava-lhe saida
    # directa — e o guiao dos dez destinos continuava verde, porque sonda `app`.
    for rede in sorted(set(declaradas) - set(REDES)):
        achados.append(
            Achado(
                "rede-nao-declarada", dados.prod.ficheiro, declaradas[rede].linha,
                f"a rede `{rede}` nao e uma das do `docs/tecnica/09` §3.2 "
                "regra 2. Uma rede a mais e um caminho de saida que nenhuma regra "
                "verifica e que o guiao dos dez destinos nao sonda.",
            )
        )
    return achados


def r_redes_por_servico(dados: Dados) -> list[Achado]:
    """Criterio 3: quem esta em `edge`, e quem nao sai de `data`."""
    achados: list[Achado] = []
    for nome, (no, chaves) in sorted(dados.prod.servicos.items()):
        # **As duas formas do compose**: a lista (`- app`) e o mapa (`app:` com
        # `aliases`), como o `_ligacao` ja lia. So a lista deixava
        # um servico escrito em mapa sem rede nenhuma para esta regra — um
        # «servico-sem-rede» falso, ou, pior, uma rede proibida que ninguem via.
        # A leitura muda e o criterio nao (decisao da coordenacao do lote 19,
        # 2026-11-22, no bloco do KAM-239).
        redes = set(_lista(dados.prod, chaves, "networks")) or set(
            _submapa(dados.prod, chaves, "networks")
        )
        linha = _linha(chaves, "networks", no.linha)
        if not redes:
            achados.append(
                Achado(
                    "servico-sem-rede", dados.prod.ficheiro, no.linha,
                    f"o servico `{nome}` nao declara `networks:`. Sem isso cai na "
                    "rede por omissao do compose, que tem rota para fora.",
                )
            )
            continue
        if "edge" in redes and nome not in SO_EM_EDGE:
            achados.append(
                Achado(
                    "servico-em-edge", dados.prod.ficheiro, linha,
                    f"o servico `{nome}` esta em `edge`, que e a unica rede com rota "
                    f"para fora. So {', '.join(sorted(SO_EM_EDGE))} podem estar la: "
                    "qualquer outro ganha um caminho de saida que o proxy nao registar.",
                )
            )
        # Uma rede que o topo nao declara, num servico. A `r_redes_declaradas`
        # olha para o topo; esta olha para quem as usa.
        for rede in sorted(redes - set(REDES)):
            achados.append(
                Achado(
                    "rede-nao-declarada", dados.prod.ficheiro, linha,
                    f"o servico `{nome}` esta na rede `{rede}`, que nao e uma das "
                    "do `docs/tecnica/09` §3.2. Uma rede a mais e um caminho que nenhuma regra verifica.",
                )
            )
        # O manifesto diz em que rede o servico vive; se disser uma e o compose
        # nao a tiver, uma das duas esta errada e vale saber qual.
        esperada = dados.manifesto.get(nome).rede if nome in dados.manifesto else None
        if esperada and esperada not in redes:
            achados.append(
                Achado(
                    "rede-divergente-do-manifesto", dados.prod.ficheiro, linha,
                    f"o manifesto poe `{nome}` em `{esperada}` e o compose tem-no em "
                    f"{sorted(redes)}. O manifesto e a fonte do criterio 1: divergir "
                    "aqui faz a leitura dele descrever outra topologia.",
                )
            )
        if "sto" in redes and nome not in SO_NA_STO:
            achados.append(
                Achado(
                    "servico-na-sto", dados.prod.ficheiro, linha,
                    f"o servico `{nome}` esta na rede `sto`, que e so da borda e do "
                    f"armazenamento ({', '.join(sorted(SO_NA_STO))}): a borda chegava "
                    "a ele, ou ele a borda, por uma rede que so existe para ler um "
                    "objecto por URL assinado (KAM-255).",
                )
            )
        if ("documentos" in redes) != (nome in NA_DOCUMENTOS) or redes != REDES_DE_QUEM_ABRE.get(nome, redes):
            achados.append(
                Achado(
                    "fora-da-documentos", dados.prod.ficheiro, linha,
                    f"o servico `{nome}` esta em {sorted(redes)}. A `documentos` e de "
                    f"{', '.join(sorted(NA_DOCUMENTOS))} e de mais ninguem; o `conversor` so esta nela, e o "
                    "`antivirus` nela e na `app`: abrem ficheiros feitos por estranhos (KAM-591).",
                )
            )
        for rede, membros in MEMBROS_DO_ATENDIMENTO.items():
            if nome in membros and rede not in redes and nome not in CHATWOOT:
                achados.append(
                    Achado(
                        "membro-fora-do-atendimento", dados.prod.ficheiro, linha,
                        f"o servico `{nome}` nao esta na rede `{rede}`, e o Chatwoot so "
                        "chega a ele, ou ele ao Chatwoot, por ela (KAM-333).",
                    )
                )
            if rede in redes and nome not in membros:
                achados.append(
                    Achado(
                        "servico-no-atendimento", dados.prod.ficheiro, linha,
                        f"o servico `{nome}` esta na rede `{rede}`, que e so de "
                        f"{', '.join(sorted(membros))}: um webhook do Chatwoot passava a "
                        "chegar-lhe (KAM-333).",
                    )
                )
        if nome in CHATWOOT and redes != set(MEMBROS_DO_ATENDIMENTO):
            achados.append(
                Achado(
                    "chatwoot-fora-do-atendimento", dados.prod.ficheiro, linha,
                    f"o servico `{nome}` esta em {sorted(redes)} e devia estar so em "
                    f"{sorted(MEMBROS_DO_ATENDIMENTO)}: noutra rede, um webhook de um "
                    "administrador de conta chega ao que la estiver (KAM-333).",
                )
            )
        # O `seaweedfs` esta tambem na `sto` (KAM-255), e a base e a fila na
        # `atendimento-dados` (KAM-333).
        a_mais = {"sto"} if nome in SO_NA_STO else {"atendimento-dados"}
        if nome in SO_EM_DATA and redes - a_mais != {"data"}:
            achados.append(
                Achado(
                    "dados-fora-de-data", dados.prod.ficheiro, linha,
                    f"o servico de dados `{nome}` esta em {sorted(redes)} e devia "
                    "estar so em `data`. O `docs/tecnica/09` §3.2 regra 2 poe a base "
                    "de dados sem rota de saida; juntar-lhe `app` dava-lhe uma.",
                )
            )
    return achados


def r_saida_pelo_proxy(dados: Dados) -> list[Achado]:
    """Criterio 3: quem declara destinos sai pelo proxy, e a allowlist bate."""
    achados: list[Achado] = []
    for nome, (no, chaves) in sorted(dados.prod.servicos.items()):
        if nome in SO_EM_EDGE or not dados.declarados.get(nome):
            continue
        ambiente = _ambiente(dados.prod, chaves)
        valor = ambiente.get(VARIAVEL_DE_SAIDA)
        if valor != PROXY_ESPERADO:
            achados.append(
                Achado(
                    "saida-sem-proxy", dados.prod.ficheiro, no.linha,
                    f"o servico `{nome}` declara destinos em egress.yaml e o seu "
                    f"`{VARIAVEL_DE_SAIDA}` e {valor!r} e nao {PROXY_ESPERADO!r}. "
                    "O contrato ficava num ficheiro e a rota noutro.",
                )
            )
        # `NO_PROXY: "*"` tira **tudo** do proxy, e e uma linha. A revisao
        # adversarial atravessou-a: o `saida-sem-proxy` ve o `HTTPS_PROXY`
        # correcto ao lado e nao olha para o que o desliga.
        sem_proxy = ambiente.get("NO_PROXY", "")
        entradas = {e.strip() for e in sem_proxy.split(",")}
        if "*" in entradas:
            achados.append(
                Achado(
                    "no-proxy-aberto", dados.prod.ficheiro,
                    _linha(chaves, "environment", no.linha),
                    f"o `NO_PROXY` de `{nome}` tem `*`, o que tira **todos** os "
                    "destinos do proxy de saida. O `HTTPS_PROXY` ao lado passa a ser "
                    "decoracao, e a allowlist do criterio 3 deixa de se aplicar.",
                )
            )

    # A allowlist nos dois sentidos. Nao se olha para `dados.declarados` todo:
    # so para os servicos que correm **em producao**, que sao os que o proxy
    # serve. Um destino declarado por um servico que nao esta no compose de
    # producao nao tem de estar na allowlist dele.
    em_producao = set(dados.prod.servicos) - SO_EM_EDGE
    pedidos: dict[str, set[str]] = {}
    for servico in em_producao:
        for fqdn in dados.declarados.get(servico, set()):
            pedidos.setdefault(fqdn, set()).add(servico)

    for fqdn in sorted(set(pedidos) - dados.allowlist):
        achados.append(
            Achado(
                "allowlist-em-falta", ALLOWLIST, 0,
                f"`{fqdn}` e declarado por {sorted(pedidos[fqdn])} e nao esta na "
                "allowlist do proxy. O servico declarou uma saida que o proxy "
                "recusa: o contrato mentia.",
            )
        )
    for fqdn in sorted(dados.allowlist - set(pedidos)):
        achados.append(
            Achado(
                "allowlist-sem-dono", ALLOWLIST, 0,
                f"`{fqdn}` esta na allowlist do proxy e nenhum servico de producao "
                "o declara. Um destino aprovado sem dono e o contrario de negar "
                "por omissao.",
            )
        )
    return achados


def r_endurecimento(dados: Dados) -> list[Achado]:
    """Criterio 4: utilizador nao-root, `mem_limit` e `cpus` em todos.

    E, desde o KAM-242, cada `mem_limit` com um `memswap_limit` igual
    (`memoria-com-swap`, em `_swap`): sem isso o limite nao e um tecto.

    `read_only: true` **nao** esta aqui: ja e `fs-so-de-leitura` do
    `supply_chain runtime`, em todos os compose do repositorio.
    """
    achados: list[Achado] = []
    for nome, (no, chaves) in sorted(dados.prod.servicos.items()):
        utilizador = _valor(dados.prod, chaves, "user")
        if utilizador is None:
            achados.append(
                Achado(
                    "utilizador-por-omissao", dados.prod.ficheiro, no.linha,
                    f"o servico `{nome}` nao declara `user:`. Sem isso corre com o "
                    "utilizador da imagem, que na maioria e `root`.",
                )
            )
        elif utilizador.strip().strip("\"'").split(":")[0] in ("root", "0"):
            achados.append(
                Achado(
                    "utilizador-root", dados.prod.ficheiro, _linha(chaves, "user", no.linha),
                    f"o servico `{nome}` corre como `root` (`{utilizador}`).",
                )
            )
        if "mem_limit" not in chaves:
            achados.append(
                Achado(
                    "sem-limite-de-memoria", dados.prod.ficheiro, no.linha,
                    f"o servico `{nome}` nao tem `mem_limit`. Sem limite, um servico "
                    "a crescer derruba os outros (`docs/tecnica/09` §3.2 regra 3).",
                )
            )
        else:
            achados += _swap(dados, nome, no, chaves)
        if "cpus" not in chaves:
            achados.append(
                Achado(
                    "sem-limite-de-cpu", dados.prod.ficheiro, no.linha,
                    f"o servico `{nome}` nao tem `cpus`. O criterio 4 pede os dois "
                    "limites, e 8 vCPU e o piso do perfil P0.",
                )
            )
        # Capacidades: toda a pilha corre com `cap_drop: ALL`, e cada excepcao
        # tem de estar nomeada em `CAPACIDADES_PERMITIDAS` com a razao. Sem esta
        # regra, acrescentar `SYS_ADMIN` a um contentor era uma linha que
        # nenhum gate via.
        acrescentadas = {c.strip().upper() for c in _lista(dados.prod, chaves, "cap_add")}
        permitidas = CAPACIDADES_PERMITIDAS.get(nome, frozenset())
        a_mais = acrescentadas - permitidas
        if a_mais:
            achados.append(
                Achado(
                    "capacidade-acrescentada", dados.prod.ficheiro,
                    _linha(chaves, "cap_add", no.linha),
                    f"o servico `{nome}` acrescenta {sorted(a_mais)} e isso nao esta "
                    "em CAPACIDADES_PERMITIDAS. Toda a pilha corre com "
                    "`cap_drop: ALL`; uma capacidade nova nomeia-se no lint, com a "
                    "razao, ou nao entra.",
                )
            )

        # O que tem de estar, e que a primeira versao deste lint nao exigia:
        # apagar o `cap_drop: ALL` ou o `no-new-privileges` passava em silencio.
        largadas = {c.strip().upper() for c in _lista(dados.prod, chaves, "cap_drop")}
        if CAP_DROP_EXIGIDO not in largadas:
            achados.append(
                Achado(
                    "sem-cap-drop", dados.prod.ficheiro, no.linha,
                    f"o servico `{nome}` nao tem `cap_drop: [{CAP_DROP_EXIGIDO}]`. Sem "
                    "isso corre com o conjunto de capacidades por omissao do Docker, e "
                    "o `capacidade-acrescentada` ao lado nao serve de nada: nao e "
                    "preciso **acrescentar** uma capacidade que nunca foi largada.",
                )
            )
        opcoes = {o.strip() for o in _lista(dados.prod, chaves, "security_opt")}
        if SECURITY_OPT_EXIGIDO not in opcoes:
            achados.append(
                Achado(
                    "sem-no-new-privileges", dados.prod.ficheiro, no.linha,
                    f"o servico `{nome}` nao tem `security_opt: [{SECURITY_OPT_EXIGIDO}]`. "
                    "Sem isso um binario com `setuid` dentro da imagem pode elevar "
                    "privilegio a partir de um processo nao-root.",
                )
            )

        # E o que nao pode estar. Cada uma destas desfaz o isolamento que os
        # criterios 3 e 4 constroem, e nenhuma e apanhada por outra regra.
        for chave, razao in sorted(CHAVES_DE_FUGA.items()):
            if chave not in chaves:
                continue
            valor = _valor(dados.prod, chaves, chave) or "(presente)"
            achados.append(
                Achado(
                    "fuga-de-isolamento", dados.prod.ficheiro,
                    _linha(chaves, chave, no.linha),
                    f"o servico `{nome}` declara `{chave}: {valor}`. {razao}. Nenhum "
                    "servico do conjunto reduzido precisa desta chave; se algum vier "
                    "a precisar, entra em CHAVES_DE_FUGA com a razao, como as "
                    "capacidades.",
                )
            )

        # O socket do Docker: dar o *daemon* a um contentor e dar-lhe a maquina.
        for montagem in _lista(dados.prod, chaves, "volumes"):
            if SOCKET_DO_DOCKER in montagem:
                achados.append(
                    Achado(
                        "fuga-de-isolamento", dados.prod.ficheiro,
                        _linha(chaves, "volumes", no.linha),
                        f"o servico `{nome}` monta `{SOCKET_DO_DOCKER}`. Quem fala com "
                        "o *daemon* do Docker pode levantar um contentor privilegiado, "
                        "e com ele sair de todo o isolamento deste ficheiro.",
                    )
                )
    return achados


def _swap(dados: Dados, nome: str, no, chaves: dict) -> list[Achado]:
    """KAM-242: o `memswap_limit` igual ao `mem_limit`, ou seja zero de *swap*.

    O `memswap_limit` e a memoria **mais** o *swap*. Sem ele, o Docker deixa o
    contentor usar outro tanto em *swap* se o *host* o tiver, e o `mem_limit`
    deixa de ser um tecto: o KAM-238 viu um contentor «sobreviver» sob 54m com
    19 MiB em *swap* (`docs/evidencia/KAM-238.md` §3). Compara-se o valor lido,
    e nao o texto, para que `1g` e `1024m` sejam iguais; um `-1` (*swap* sem
    tecto) ou um `0` (o mesmo que nao fixado) nao sao — os dois medidos em
    `docs/evidencia/KAM-242.md` §2.
    """
    bruto = _valor(dados.prod, chaves, "mem_limit") or ""
    bruto_swap = _valor(dados.prod, chaves, "memswap_limit")
    memoria = _memoria_mb(bruto)
    swap = _memoria_mb(bruto_swap) if bruto_swap is not None else None
    if memoria is not None and swap == memoria:
        return []
    if bruto_swap is None:
        detalhe = "nao tem `memswap_limit`"
        linha = _linha(chaves, "mem_limit", no.linha)
    else:
        detalhe = f"tem `memswap_limit: {bruto_swap}` e `mem_limit: {bruto}`"
        linha = _linha(chaves, "memswap_limit", no.linha)
    return [
        Achado(
            "memoria-com-swap", dados.prod.ficheiro, linha,
            f"o servico `{nome}` {detalhe}. O `memswap_limit` e a memoria mais o "
            "*swap*, e tem de ser **igual** ao `mem_limit` (zero de *swap*): sem "
            "isso o contentor pode usar outro tanto em *swap*, e a soma do "
            "criterio 4 mede metade do que os processos ocupam (KAM-242).",
        )
    ]


def r_memoria(dados: Dados) -> list[Achado]:
    """Criterio 4: cada limite e o do manifesto, e a soma cabe em 80% da RAM.

    A soma conta os `pendente` tambem: a memoria deles esta reservada, e um
    conjunto que so cabe porque falta metade dos servicos nao cabe.
    """
    achados: list[Achado] = []
    for nome, (no, chaves) in sorted(dados.prod.servicos.items()):
        if "mem_limit" not in chaves or nome not in dados.manifesto:
            continue
        bruto = _valor(dados.prod, chaves, "mem_limit") or ""
        medido = _memoria_mb(bruto)
        if medido is None:
            achados.append(
                Achado(
                    "memoria-ilegivel", dados.prod.ficheiro,
                    _linha(chaves, "mem_limit", no.linha),
                    f"o `mem_limit` de `{nome}` (`{bruto}`) nao se le como memoria.",
                )
            )
            continue
        servico = dados.manifesto[nome]
        # O `mem_limit` e **por contentor**; o manifesto declara o total do
        # servico. Multiplicar pelas replicas e o que o defeito do §4 da
        # evidencia ensinou: sem isto, o GWY reservava o dobro do que o bloco
        # propoe e a soma nao dava por isso.
        replicas_do_compose = _replicas(dados, chaves)
        if replicas_do_compose != servico.replicas:
            achados.append(
                Achado(
                    "replicas-divergentes", dados.prod.ficheiro, no.linha,
                    f"`{nome}` corre com {replicas_do_compose} replica(s) no compose e "
                    f"o manifesto diz {servico.replicas}. A soma do criterio 4 "
                    "multiplica o `mem_limit` pelas replicas do **manifesto**: "
                    "divergir aqui faz a soma medir outra pilha.",
                )
            )
        esperado = servico.memoria_mib / servico.replicas
        if abs(medido - esperado) > 0.5:
            achados.append(
                Achado(
                    "memoria-divergente", dados.prod.ficheiro,
                    _linha(chaves, "mem_limit", no.linha),
                    f"o `mem_limit` de `{nome}` e `{bruto}` ({medido:.0f} MiB por "
                    f"contentor) e o manifesto diz {servico.memoria_mib} MiB para "
                    f"{servico.replicas} replica(s), ou seja {esperado:.0f} MiB cada. "
                    "O `mem_limit` do compose e **por contentor**, e o "
                    "`deploy.replicas` e honrado fora de swarm: contar o total uma "
                    "vez por servico subestima a reserva no *host*.",
                )
            )

    # O manifesto tem de concordar com os numeros do criterio, que estao em
    # codigo. Sem isto, subir uma linha de YAML punha o tecto onde se quisesse.
    if (dados.host_ram_mib, dados.fraccao_maxima_pct) != (HOST_RAM_MIB, FRACCAO_MAXIMA_PCT):
        achados.append(
            Achado(
                "tecto-alterado", MANIFESTO, 0,
                f"o manifesto diz `host_ram_mib: {dados.host_ram_mib}` e "
                f"`fraccao_maxima_pct: {dados.fraccao_maxima_pct}`, e o criterio 4 fixa "
                f"{HOST_RAM_MIB} MiB (perfil P0, doc 09 §4.4) e {FRACCAO_MAXIMA_PCT}%. "
                "Os dois lados da comparacao nao podem vir do mesmo ficheiro que a "
                "regra le: mudar o tecto e alteracao de codigo, nao de YAML.",
            )
        )

    soma = sum(s.memoria_mib for s in dados.manifesto.values())
    tecto = HOST_RAM_MIB * FRACCAO_MAXIMA_PCT / 100
    if soma > tecto + 1e-9:
        achados.append(
            Achado(
                "soma-de-memoria", MANIFESTO, 0,
                f"a soma dos limites do manifesto e {soma} MiB ({soma / 1024:.2f} GiB) e "
                f"o tecto do criterio 4 e {tecto:.0f} MiB "
                f"({dados.fraccao_maxima_pct}% de {dados.host_ram_mib} MiB). "
                "Os limites sao ESTIMATIVA do bloco; "
                "quem os mede e corrige e o KAM-084.",
            )
        )
    return achados


def r_replicas_e_healthz(dados: Dados) -> list[Achado]:
    """Criterio 5: GWY e *workers* AGR com 2 replicas e `/healthz`."""
    achados: list[Achado] = []
    for nome, (no, chaves) in sorted(dados.prod.servicos.items()):
        if "healthcheck" not in chaves:
            achados.append(
                Achado(
                    "sem-healthcheck", dados.prod.ficheiro, no.linha,
                    f"o servico `{nome}` nao tem `healthcheck`. Sem ele o "
                    "`depends_on: service_healthy` de quem dele depende nao tem o "
                    "que esperar, e o *rolling* do KAM-078 nao sabe quando parar.",
                )
            )
        if nome not in DUAS_REPLICAS:
            continue
        deploy = _submapa(dados.prod, chaves, "deploy")
        replicas = (
            dados.prod.documento.resolver(deploy["replicas"]).texto()
            if "replicas" in deploy else None
        )
        if replicas != "2":
            achados.append(
                Achado(
                    "sem-duas-replicas", dados.prod.ficheiro, no.linha,
                    f"o servico `{nome}` tem `deploy.replicas` = {replicas!r} e o "
                    "criterio 5 pede 2. Sao elas que tornam o *rolling* do KAM-078 "
                    "possivel sem janela de indisponibilidade.",
                )
            )
        sonda = " ".join(_lista(dados.prod, _submapa(dados.prod, chaves, "healthcheck"), "test")) or (
            _valor(dados.prod, _submapa(dados.prod, chaves, "healthcheck"), "test") or ""
        )
        if "/healthz" not in sonda:
            achados.append(
                Achado(
                    "healthcheck-sem-healthz", dados.prod.ficheiro, no.linha,
                    f"o `healthcheck` de `{nome}` nao chama `/healthz`. O criterio 5 "
                    "nomeia a rota, e e a que o *rolling* e a sonda externa usam.",
                )
            )
    return achados


def r_portas(dados: Dados) -> list[Achado]:
    """Criterio 5: no exterior so 443; admin so por VPN (sentinela)."""
    achados: list[Achado] = []
    for nome, (no, chaves) in sorted(dados.prod.servicos.items()):
        publicadas = _lista(dados.prod, chaves, "ports")
        if not publicadas:
            continue
        if nome in SO_POR_VPN:
            achados.append(
                Achado(
                    "admin-sem-vpn", dados.prod.ficheiro, _linha(chaves, "ports", no.linha),
                    f"o servico `{nome}` publica {publicadas}. O criterio 5 diz "
                    "«Medusa admin e Grafana so por VPN»: chega-se por WireGuard, "
                    "que corre no *host* (KAM-075), e nao por porta publicada.",
                )
            )
            continue
        if nome not in QUEM_PUBLICA:
            achados.append(
                Achado(
                    "porta-publicada", dados.prod.ficheiro, _linha(chaves, "ports", no.linha),
                    f"o servico `{nome}` publica {publicadas}. O criterio 5 diz que no "
                    f"exterior so 443 e a porta UDP do WireGuard estao abertas, e quem "
                    f"publica 443 e o `proxy-tls`.",
                )
            )
            continue
        for porta in publicadas:
            externa = porta.strip().strip("\"'").split(":")[0]
            if externa not in QUEM_PUBLICA[nome]:
                achados.append(
                    Achado(
                        "porta-publicada", dados.prod.ficheiro,
                        _linha(chaves, "ports", no.linha),
                        f"o servico `{nome}` publica a porta externa {externa}, e as "
                        f"permitidas sao {sorted(QUEM_PUBLICA[nome])}.",
                    )
                )
    return achados


def r_meta_so_no_gwy(dados: Dados) -> list[Achado]:
    """ADR-001: o Chatwoot nunca fala com a Meta; o GWY e o unico endpoint."""
    achados: list[Achado] = []
    for nome in ("chatwoot", "chatwoot-worker"):
        if nome not in dados.prod.servicos:
            continue
        _no, chaves = dados.prod.servicos[nome]
        ambiente = _ambiente(dados.prod, chaves)
        for variavel in META_NO_CHATWOOT:
            if variavel in ambiente:
                achados.append(
                    Achado(
                        "chatwoot-fala-com-a-meta", dados.prod.ficheiro,
                        _linha(chaves, "environment", _no.linha),
                        f"`{nome}` tem `{variavel}`. Com as credenciais da Meta o "
                        "Chatwoot ganha um caminho proprio para o mesmo numero, e o "
                        "ADR-001 faz do GWY o unico endpoint. O Chatwoot recebe "
                        "espelho por inbox de tipo API.",
                    )
                )
    return achados


def r_flags_de_licenca(dados: Dados) -> list[Achado]:
    """Criterio 8: `enterprise/` do Chatwoot inactivo (o Medusa saiu, KAM-417)."""
    achados: list[Achado] = []
    for nome, (variavel, esperado) in sorted(FLAGS_DE_LICENCA.items()):
        if nome not in dados.prod.servicos:
            continue
        no, chaves = dados.prod.servicos[nome]
        ambiente = _ambiente(dados.prod, chaves)
        valor = ambiente.get(variavel)
        if (valor or "").strip().strip("\"'").lower() != esperado:
            achados.append(
                Achado(
                    "flag-de-licenca", dados.prod.ficheiro,
                    _linha(chaves, "environment", no.linha),
                    f"`{nome}` tem `{variavel}` = {valor!r} e devia ser {esperado!r}. "
                    "A imagem traz o codigo da edicao paga; o criterio 8 pede que "
                    "esteja inactivo, e correr codigo de uma licenca que nao temos "
                    "nao e opcao de configuracao.",
                )
            )
    return achados


def r_staging(dados: Dados) -> list[Achado]:
    """Criterio 2: as mesmas imagens, e o `staging-obs` so aqui e sem dados reais.

    Tres propriedades, e a primeira e a que da sentido as outras:

    1. **As mesmas imagens.** Todo o digest que corre em producao corre em
       *staging*. E o que faz do *smoke* do KAM-078 uma prova sobre producao e
       nao sobre outra pilha parecida.
    2. **O perfil `staging-obs` existe, e tem o Langfuse dentro.** O criterio 2
       diz que ele «so existe em *staging*»; que nao exista em producao e a
       regra `denylist`, que le o ficheiro de producao. Aqui verifica-se o outro
       lado: que existe, e que o Langfuse esta atras dele e nao solto.
    3. **Nunca com dados reais.** Os *traces* do Langfuse levam conversas, logo
       transferencia sob ADR-008. Um `kamba_data_class` com valor `real` neste
       ficheiro contradiz o criterio, e e procurado no texto todo — a variavel
       pode chegar por `environment`, por `env_file` ou por omissao de
       interpolacao, e as tres escrevem o mesmo nome.
    """
    if dados.staging is None:
        return [
            Achado(
                "staging-ausente", STAGING, 0,
                "nao ha compose de *staging*. O objectivo do KAM-076 e «o Compose de "
                "producao (e o de *staging*, com as mesmas imagens)».",
            )
        ]
    achados: list[Achado] = []
    staging = dados.staging

    def digests(ficheiro: compose_mod.Compose) -> dict[str, str]:
        """digest -> servico que o referencia."""
        encontrados: dict[str, str] = {}
        for nome, (_no, chaves) in ficheiro.servicos.items():
            if "image" not in chaves:
                continue
            valor, _ = compose_mod.resolver_interpolacao(
                ficheiro.documento.resolver(chaves["image"]).texto()
            )
            if valor and "@sha256:" in valor:
                encontrados.setdefault(valor.split("@sha256:")[1], nome)
        return encontrados

    de_staging = digests(staging)
    for digest, servico in sorted(digests(dados.prod).items()):
        if digest not in de_staging:
            achados.append(
                Achado(
                    "staging-com-outras-imagens", STAGING, 0,
                    f"o digest de `{servico}` (`sha256:{digest[:12]}...`) corre em "
                    "producao e nao aparece em *staging*. «Com as mesmas imagens» e o "
                    "que faz do *smoke* de *staging* uma prova sobre producao.",
                )
            )

    no_perfil: set[str] = set()
    for nome, (_no, chaves) in staging.servicos.items():
        if PERFIL_OBS in _lista(staging, chaves, "profiles"):
            no_perfil.add(nome)
    if not no_perfil:
        achados.append(
            Achado(
                "staging-sem-perfil-obs", STAGING, 0,
                f"nenhum servico esta no perfil `{PERFIL_OBS}`. O criterio 2 diz que "
                "o perfil «so existe em *staging*», e um perfil sem servicos nao "
                "existe em sitio nenhum.",
            )
        )

    for nome, (no, chaves) in sorted(staging.servicos.items()):
        if not re.search(r"(?:^|[^a-z0-9])langfuse(?:[^a-z0-9]|$)", nome, re.IGNORECASE):
            continue
        if nome not in no_perfil:
            achados.append(
                Achado(
                    "langfuse-sem-perfil", STAGING, no.linha,
                    f"o servico `{nome}` nao esta no perfil `{PERFIL_OBS}`. Sem o "
                    "perfil, um arranque de *staging* sem `--profile` levanta-o sempre — e "
                    "o criterio 2 poe o Langfuse atras de um perfil, nao ao lado.",
                )
            )

    texto = (dados.raiz / STAGING).read_text(encoding="utf-8")
    for numero, linha in enumerate(texto.splitlines(), start=1):
        sem_comentario = linha.split("#", 1)[0]
        limpa = sem_comentario.replace('"', "").replace("'", "").lower()
        if re.search(r"kamba_data_class\s*[:=]\s*real(?![a-z0-9_-])", limpa):
            achados.append(
                Achado(
                    "staging-obs-com-dados-reais", STAGING, numero,
                    "`kamba_data_class` vale `real` no compose de *staging*. O "
                    "criterio 2 diz que o perfil `staging-obs` «nao arranca com "
                    "`kamba_data_class=real`», e os *traces* do Langfuse levam "
                    "conversas (ADR-008).",
                )
            )
    return achados


def _comando(ficheiro: compose_mod.Compose, chaves: dict) -> list[str]:
    """O `command:` de um servico, em qualquer das duas formas do compose."""
    if "command" not in chaves:
        return []
    itens = _lista(ficheiro, chaves, "command")
    if itens:
        return itens
    return (_valor(ficheiro, chaves, "command") or "").split()


def _replicas_em(ficheiro: compose_mod.Compose, chaves: dict) -> int:
    """`deploy.replicas`, ou `scale`, ou 1 — lido do ficheiro dado, e nao de prod."""
    deploy = _submapa(ficheiro, chaves, "deploy")
    for no in (deploy.get("replicas"), chaves.get("scale")):
        if no is None:
            continue
        try:
            return int(ficheiro.documento.resolver(no).texto())
        except ValueError:
            return 1
    return 1


#: O unico `entrypoint:` que um consumidor pode ter: o lancador dos segredos
#: (KAM-260), que carrega o ficheiro e faz `exec` do `command:` — pela imagem
#: base do Node, cujo `docker-entrypoint.sh` faz `exec` de um `node ...`. Nao
#: passa por cima do comando: corre-o.
ENTRYPOINTS_DO_LANCADOR = (
    ["/bin/sh", "/run/kamba/lancador.sh"],
    ["/bin/sh", "/run/kamba/lancador.sh", "/usr/local/bin/docker-entrypoint.sh"],
)


#: Como comeca uma sonda que precisa de um segredo do ficheiro (KAM-260).
SONDA_PELO_LANCADOR = "CMD-SHELL /bin/sh /run/kamba/lancador.sh "


def _ligacao(
    ficheiro: compose_mod.Compose, chaves: dict, processo: str, ambiente: str,
    replicas: int,
) -> list[str]:
    """O que impede este servico de fazer o trabalho do processo que corre."""
    job, variavel_da_porta, porta, exigidas, maximo = PROCESSOS[processo]
    problemas: list[str] = []
    if "entrypoint" in chaves and _lista(ficheiro, chaves, "entrypoint") not in ENTRYPOINTS_DO_LANCADOR:
        problemas.append("tem `entrypoint:`, que passa por cima do `command:`")
    env = _ambiente(ficheiro, chaves)
    if env.get(variavel_da_porta) != str(porta):
        problemas.append(
            f"`{variavel_da_porta}` vale {env.get(variavel_da_porta)!r} e nao "
            f"{str(porta)!r}: a sonda e o alvo `{job}` estao na {porta}"
        )
    sonda = " ".join(_lista(ficheiro, _submapa(ficheiro, chaves, "healthcheck"), "test"))
    if f"127.0.0.1:{porta}/healthz" not in sonda:
        problemas.append(f"a sonda nao chama `127.0.0.1:{porta}/healthz`")
    for variavel in exigidas:
        if not env.get(variavel, "").strip():
            problemas.append(f"nao recebe `{variavel}`, que o processo exige no arranque")
    if processo in SEGREDO_NOMEADO:
        variavel, permitidos = SEGREDO_NOMEADO[processo]
        segredo = env.get(variavel, "").strip()
        if segredo and segredo not in permitidos:
            problemas.append(
                f"`{variavel}` nomeia {segredo!r}, fora de {list(permitidos)}: o "
                "processo recusa-o no arranque"
            )
        elif segredo and not env.get(f"KAMBA_SECRET_{segredo.upper()}", "").strip():
            problemas.append(
                f"`{variavel}` nomeia {segredo!r} e o servico nao recebe "
                f"`KAMBA_SECRET_{segredo.upper()}`, que o processo exige no arranque"
            )
    declarado = env.get("KAMBA_ENV")
    if declarado is not None and declarado != ambiente:
        problemas.append(f"declara `KAMBA_ENV: {declarado}` num compose de `{ambiente}`")
    redes = set(_lista(ficheiro, chaves, "networks")) or set(_submapa(ficheiro, chaves, "networks"))
    for rede in ("app", "data"):
        if rede not in redes:
            problemas.append(f"nao esta na rede `{rede}`")
    if maximo is not None and replicas > maximo:
        problemas.append(
            f"tem {replicas} replicas e o maximo e {maximo}: a ordem por agregado "
            "assenta em concorrencia 1 por fila de particao (`docs/eventos.md` §4)"
        )
    return problemas


def _alvo(dados: Dados, servico: str, processos: list[str]) -> list[Achado]:
    """O `job` de cada processo no `prometheus.yml`, com o nome e a porta certos."""
    caminho = dados.raiz / PROMETHEUS
    try:
        configuracao = load_file(caminho)
    except (OSError, YamlSubsetError) as excepcao:
        raise ConfiguracaoInvalida(f"{PROMETHEUS}: ilegivel: {excepcao}") from excepcao
    achados: list[Achado] = []
    for processo in processos:
        job, _var, porta, _exigidas, _maximo = PROCESSOS[processo]
        alvos = [
            descoberta
            for raspagem in configuracao.get("scrape_configs") or []
            if raspagem.get("job_name") == job
            for descoberta in raspagem.get("dns_sd_configs") or []
        ]
        if not any(
            servico in (d.get("names") or []) and d.get("port") == porta for d in alvos
        ):
            achados.append(
                Achado(
                    "consumidor-sem-alvo", PROMETHEUS, 0,
                    f"nenhum `job_name: {job}` do `prometheus.yml` aponta para "
                    f"`{servico}` na porta {porta}. O SLI-1 le `up` por `job`, e um "
                    "processo sem o seu alvo sai do numerador sem que nada fique "
                    "vermelho (KAM-187).",
                )
            )
    return achados


def r_consumidores(dados: Dados) -> list[Achado]:
    """KAM-187, criterio 1: os processos do `worker-canal` correm (cinco desde o KAM-194).

    Nos dois sentidos, em producao **e** em *staging*:

    * **`consumidor-em-falta`** — um dos processos nao e o `command:` de nenhum
      servico construido com a imagem do `worker-canal` (ou so o e atras de um
      `profiles:`, que um arranque sem `--profile` nao levanta). Ninguem consome
      a fila dele.
    * **`consumidor-com-server-ts`** — um servico desta imagem corre o
      `server.ts`, por extenso ou por nao ter `command:` (e entao corre o `CMD`
      da imagem, que e o `server.ts`). E o defeito que o KAM-187 fechou.

    * **`consumidor-mal-ligado`** — o servico corre o processo certo e nao o
      pode fazer: um `entrypoint:` que passa por cima do `command:`, a porta da
      variavel do processo diferente da da sonda, uma variavel que o processo
      exige no arranque em falta ou vazia, fora de `app` ou de `data`, um
      `KAMBA_ENV` de outro ambiente, mais de uma replica do consumidor (parte a
      ordem por particao), ou replicas diferentes entre producao e *staging*.
    * **`consumidor-sem-alvo`** — o `prometheus.yml` nao tem o `job` do
      processo a apontar para o nome do servico e para a porta dele. E esse
      `job` que o SLI-1 le: renomea-lo tirava o processo do numerador sem que
      nenhum ensaio de regras desse por isso.

    NASCEU DA REVISAO ADVERSARIAL. A primeira versao so conferia o `command:`, e
    doze mutacoes que deixavam a fila sem consumidor passavam: `scale: 0`, um
    `entrypoint:`, a porta trocada, a fila do *shim* com o nome dos outros tres,
    a rede `data` tirada, o `job` renomeado no `prometheus.yml`.

    O `config` do Compose nao entra aqui de proposito: esta regra le o
    ficheiro como o resto do lint. Que o `config` lista cada servico com o seu
    comando, e que a pilha levantada consome, mede-se no anexo do KAM-187.
    """
    achados: list[Achado] = []
    ficheiros = [(dados.prod, "prod")] + (
        [(dados.staging, "staging")] if dados.staging is not None else []
    )
    replicas_de_prod: dict[str, int] = {}
    for ficheiro, ambiente in ficheiros:
        corridos: set[str] = set()
        for nome, (no, chaves) in sorted(ficheiro.servicos.items()):
            build = _submapa(ficheiro, chaves, "build")
            dockerfile = (
                ficheiro.documento.resolver(build["dockerfile"]).texto()
                if "dockerfile" in build else ""
            )
            if dockerfile != IMAGEM_DO_WORKER:
                continue
            comando = _comando(ficheiro, chaves)
            if not comando or any(p.endswith(SONDA_DO_WORKER) for p in comando):
                porque = (
                    "nao tem `command:`, e corre o `CMD` da imagem, que e o `server.ts`"
                    if not comando else "corre o `server.ts`"
                )
                achados.append(
                    Achado(
                        "consumidor-com-server-ts", ficheiro.ficheiro, no.linha,
                        f"o servico `{nome}` {porque}. O `server.ts` so serve "
                        "`/healthz`: e um contentor verde sobre uma fila que ninguem "
                        "consome (KAM-187).",
                    )
                )
                continue
            if _lista(ficheiro, chaves, "profiles"):
                continue
            replicas = _replicas_em(ficheiro, chaves)
            if replicas < 1:
                continue
            processos = [p for p in CONSUMIDORES if any(c.endswith(p) for c in comando)]
            corridos |= set(processos)
            for processo in processos:
                for problema in _ligacao(ficheiro, chaves, processo, ambiente, replicas):
                    achados.append(
                        Achado(
                            "consumidor-mal-ligado", ficheiro.ficheiro, no.linha,
                            f"o servico `{nome}` corre `{processo}` e {problema} (KAM-187).",
                        )
                    )
            if ambiente == "prod":
                replicas_de_prod[nome] = replicas
            elif nome in replicas_de_prod and replicas_de_prod[nome] != replicas:
                achados.append(
                    Achado(
                        "consumidor-mal-ligado", ficheiro.ficheiro, no.linha,
                        f"o servico `{nome}` tem {replicas} replica(s) em *staging* e "
                        f"{replicas_de_prod[nome]} em producao. *Staging* existe para "
                        "provar o que producao corre (KAM-187).",
                    )
                )
            if ambiente == "prod":
                achados += _alvo(dados, nome, processos)
        for processo in CONSUMIDORES:
            if processo not in corridos:
                achados.append(
                    Achado(
                        "consumidor-em-falta", ficheiro.ficheiro, 0,
                        f"nenhum servico construido com `{IMAGEM_DO_WORKER}` corre "
                        f"`{processo}` sem perfil. A fila dele fica sem consumidor, e "
                        "nada mais fica vermelho: o GWY aceita e enfileira na mesma "
                        "(KAM-187).",
                    )
                )
    return achados


#: KAM-249. O servico da fila, a variavel que leva a credencial, e a forma com
#: que o compose a exige: `${VAR:?mensagem}` recusa arrancar sem ela (medido no
#: KAM-249: `docker compose config` sai 1). Um `:-` ou um valor literal nao
#: recusam nada.
FILA = "queue"
VARIAVEL_DA_FILA = "KAMBA_SECRET_QUEUE_PASSWORD"
EXIGIR_A_CREDENCIAL = re.compile(r"\$\{KAMBA_SECRET_QUEUE_PASSWORD:\?[^}]+\}")
#: Um URL que aponta para a fila. `rediss` tambem (TLS nao e credencial), e
#: `valkey(s)`, que o `opcoesDaUrl` aceita porque o `new URL` nao olha ao esquema.
#: O anfitriao sem distinguir maiusculas (o DNS do Docker resolve `QUEUE`), com o
#: ponto final de um FQDN, ou pelo nome do contentor (`<projecto>-queue-1`).
#: Achado da revisao adversarial: as quatro formas passavam sem achado.
URL_DA_FILA = re.compile(
    r"(?:rediss?|valkeys?)://(?P<credencial>[^@\s/]*@)?"
    r"(?:" + FILA + r"\.?|[\w.-]*-" + FILA + r"-\d+)(?=[:/\s]|$)",
    re.IGNORECASE,
)
#: A unica credencial aceite num URL da fila: utilizador vazio e a senha pela
#: variavel exigida. Um `redis://:literal@queue` passava a credencial **escrita
#: no ficheiro**, que e o que o ADR-L002 proibe.
CREDENCIAL_DO_URL = re.compile(r":" + EXIGIR_A_CREDENCIAL.pattern + r"@")
#: A unica linha `requirepass` que o *here-doc* pode ter.
LINHA_DO_REQUIREPASS = f'requirepass "$${{{VARIAVEL_DA_FILA}}}"'
_EXEC_DA_FILA = re.compile(
    r"^\s*exec\s+(?:/usr/local/bin/)?docker-entrypoint\.sh\s+(?P<primeiro>\S+)[^#]*?"
    r"<<-?\s*['\"]?(?P<fim>\w+)['\"]?\s*$"
)


def _comando_da_fila(comando: str) -> list[str]:
    """O que impede o servidor da fila de ler a credencial, lido da **forma** do comando.

    Procurar o texto `requirepass` nao chegava (achado da revisao adversarial,
    medido): sem o `-` o servidor nao le o stdin e arranca aberto, e uma linha
    comentada, ou um `requirepass ""` a seguir, deixam o texto la e a fila sem
    senha — com a sonda verde, porque o `valkey-cli` so avisa.
    """
    linhas = comando.splitlines()
    for indice, linha in enumerate(linhas):
        casou = _EXEC_DA_FILA.match(linha)
        if casou:
            break
    else:
        return [
            "o `command` nao entrega a configuracao ao servidor pelo stdin "
            "(`exec docker-entrypoint.sh - ... <<FIM`)"
        ]
    problemas: list[str] = []
    if casou.group("primeiro") != "-":
        problemas.append(
            f"o primeiro argumento do `docker-entrypoint.sh` e "
            f"`{casou.group('primeiro')}` e nao `-`: o servidor nao le o stdin e "
            "arranca sem `requirepass`"
        )
    corpo: list[str] = []
    for linha in linhas[indice + 1:]:
        if linha.strip() == casou.group("fim"):
            break
        corpo.append(linha.strip())
    else:
        problemas.append("o *here-doc* do `command` nao fecha")
    efectivas = [l for l in corpo if l and not l.startswith("#")]
    da_senha = [l for l in efectivas if l.split()[0].lower() == "requirepass"]
    if da_senha != [LINHA_DO_REQUIREPASS]:
        problemas.append(
            f"o *here-doc* tem de ter uma so linha `requirepass`, sem comentario e "
            f"igual a `{LINHA_DO_REQUIREPASS}`; tem {da_senha or 'nenhuma'}"
        )
    return problemas


def r_fila_com_credencial(dados: Dados) -> list[Achado]:
    """KAM-249: a fila so aceita quem apresenta credencial, e todos a apresentam.

    Tres achados, e cada um e uma forma medida de a fila voltar a abrir:

    * `fila-sem-credencial` — o servidor arranca sem `requirepass`, ou a senha
      nao vem da variavel exigida, ou a sonda nao a tem (e o contentor fica
      `unhealthy`, o que derruba quem dele depende). Foi o estado do compose ate
      ao KAM-249: qualquer membro de `data` lia e injectava trabalhos BullMQ.
    * `fila-senha-em-argumento` — `--requirepass`, `-a` ou um URL com a senha na
      linha de comando. Funciona, e deixa a senha no `cmdline` do PID 1 do
      contentor, que o `ps` do *host* mostra (medido no KAM-249).
    * `cliente-da-fila-sem-credencial` — um servico com um URL da fila que nao
      leva `:${KAMBA_SECRET_QUEUE_PASSWORD:?...}@`. Recebia `NOAUTH`: um consumidor
      parado, que na entrada de WhatsApp e mensagens que ninguem le.

    Le producao **e** *staging*: o criterio 1 do KAM-249 pede os dois.
    """
    achados: list[Achado] = []
    for relativo, ficheiro in ((PROD, dados.prod), (STAGING, dados.staging)):
        if ficheiro is None:
            continue
        servicos = ficheiro.servicos
        if FILA in servicos:
            no, chaves = servicos[FILA]
            env = _ambiente(ficheiro, chaves)
            comando = "\n".join(_comando(ficheiro, chaves))
            sonda = " ".join(_lista(ficheiro, _submapa(ficheiro, chaves, "healthcheck"), "test"))
            problemas: list[str] = []
            if not EXIGIR_A_CREDENCIAL.fullmatch(env.get(VARIAVEL_DA_FILA, "").strip()):
                problemas.append(
                    f"o `environment` nao exige `{VARIAVEL_DA_FILA}` com `${{...:?...}}`"
                )
            problemas += _comando_da_fila(comando)
            if not EXIGIR_A_CREDENCIAL.fullmatch(env.get("REDISCLI_AUTH", "").strip()):
                problemas.append(
                    "a sonda nao recebe a credencial em `REDISCLI_AUTH`, e o contentor "
                    "fica `unhealthy`"
                )
            elif "REDISCLI_AUTH" in _mapa_de_ambiente(ficheiro, chaves.get("x-segredos")) and (
                not sonda.startswith(SONDA_PELO_LANCADOR)
            ):
                # KAM-260: a sonda corre por `docker exec`, que herda o `Config.Env`
                # do contentor e **nao** o ambiente que o lancador deu ao PID 1. Com
                # a credencial no `x-segredos`, so a recebe passando pelo lancador.
                problemas.append(
                    "a credencial esta em `x-segredos` e a sonda nao passa por "
                    f"`{SONDA_PELO_LANCADOR}`: um `docker exec` nao herda o ficheiro, e "
                    "o contentor fica `unhealthy`"
                )
            for problema in problemas:
                achados.append(
                    Achado(
                        "fila-sem-credencial", relativo, no.linha,
                        f"{problema}. Sem credencial, qualquer membro de `data` le e "
                        "injecta trabalhos BullMQ, a entrada e a saida de WhatsApp "
                        "incluidas (KAM-249).",
                    )
                )
            em_argumento = re.search(r"--requirepass\b", comando) or re.search(
                # `-a` tambem colado ao valor (`-a$$X`): achado da revisao.
                r"(?:^|\s)(?:-a|--pass\b|--askpass\b)|(?:^|\s)-u\s+\S*://", sonda
            )
            if em_argumento:
                achados.append(
                    Achado(
                        "fila-senha-em-argumento", relativo, no.linha,
                        f"`{em_argumento.group(0).strip()}` poe a senha da fila na "
                        "linha de comando, legivel no `cmdline` que o `ps` do *host* "
                        "mostra. O servidor le-a do stdin e a sonda de `REDISCLI_AUTH` "
                        "(KAM-249).",
                    )
                )
        for nome, (no, chaves) in sorted(servicos.items()):
            if nome == FILA:
                continue
            for variavel, valor in sorted(_ambiente(ficheiro, chaves).items()):
                for url in URL_DA_FILA.finditer(valor):
                    credencial = url.group("credencial") or ""
                    if CREDENCIAL_DO_URL.fullmatch(credencial):
                        continue
                    achados.append(
                        Achado(
                            "cliente-da-fila-sem-credencial", relativo, no.linha,
                            f"`{nome}`: `{variavel}` liga a fila sem "
                            f"`:${{{VARIAVEL_DA_FILA}:?...}}@`. A fila responde "
                            "`NOAUTH`, e uma credencial escrita no ficheiro nao vem do "
                            "cofre (ADR-L002).",
                        )
                    )
    return achados


#: KAM-249. O par com que o `StorageProvider` assina, e o nome que o SeaweedFS
#: le para criar a identidade de administracao.
ARMAZENAMENTO = "seaweedfs"
IDENTIDADE_DO_S3 = {
    "AWS_ACCESS_KEY_ID": re.compile(r"\$\{KAMBA_SECRET_STORAGE_ACCESS_KEY_ID:\?[^}]+\}"),
    "AWS_SECRET_ACCESS_KEY": re.compile(r"\$\{KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY:\?[^}]+\}"),
}
#: O que tem de estar no `command` para que so o S3 se alcance pela rede.
SO_O_S3_NA_REDE = ("-ip.bind=127.0.0.1", "-s3.ip.bind=0.0.0.0", "-s3.port.iceberg=0",
                   "-s3.port.lance=0")
#: KAM-252 (decisao do fundador de 2026-12-05, opcao A): o par do painel, que o
#: `identidades.sh` da a identidade `painel_foto`, so de escrita na `media_imagem`.
IDENTIDADE_DO_PAINEL = {
    "KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID": re.compile(
        r"\$\{KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID:\?[^}]+\}"),
    "KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY": re.compile(
        r"\$\{KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY:\?[^}]+\}"),
}
#: O ficheiro das identidades, que o `command` le e o passo da `entrypoint` escreve.
CONFIG_DO_S3 = "-s3.config=/tmp/s3/identidades.json"
PASSO_DAS_IDENTIDADES = "/opt/kamba/identidades.sh"
#: O processo da foto do painel, e o par que ele ja nao pode ter.
PAINEL = "onboarding-web"
PAR_DO_STORAGE_PROVIDER = ("KAMBA_SECRET_STORAGE_ACCESS_KEY_ID", "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY")


def r_armazenamento_com_credencial(dados: Dados) -> list[Achado]:
    """KAM-249: o S3 do `seaweedfs` exige assinatura, e o resto nao se alcanca.

    * `armazenamento-anonimo` — sem `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`
      exigidos do cofre, a 4.48 aceita ListBuckets, PutObject e GetObject
      anonimos de qualquer membro de `data` (medido no KAM-249).
    * `armazenamento-exposto` — o *master*, o *volume* e o *filer* fora do
      *loopback*, ou o Iceberg e o Lance ligados. O *filer* da 8888 aceita
      `PUT` e `GET` anonimos em `/buckets/...` e contorna a assinatura do S3.

    * `armazenamento-sem-painel` (KAM-252) — o `seaweedfs` sem o par do painel
      vindo do cofre, sem o `-s3.config` do ficheiro das identidades, ou sem o
      passo da `entrypoint` que o escreve. Sem a identidade `painel_foto`, o
      painel so funcionava com o par de administracao.
    * `painel-com-par-de-administracao` (KAM-252) — o `onboarding-web` com o
      par do `StorageProvider`, que le, lista e apaga todos os tenants, ou com o
      par do painel que nao vem do cofre pelo nome dele (`${..._PAINEL_...:?}`).
      O painel assina com o dele.

    A 18333, o gRPC do S3, que segue o `-s3.ip.bind` e nao tem *flag* que a
    feche, ve-a a `r_grpc_do_armazenamento_com_mtls` (KAM-257). O que a
    politica do painel deixa: isso mede-o o `infra/storage/contrato.py`
    contra o servidor (`docs/evidencia/KAM-252.md`), e nao um *lint*.
    """
    achados: list[Achado] = []
    for relativo, ficheiro in ((PROD, dados.prod), (STAGING, dados.staging)):
        if ficheiro is None or ARMAZENAMENTO not in ficheiro.servicos:
            continue
        no, chaves = ficheiro.servicos[ARMAZENAMENTO]
        env = _ambiente(ficheiro, chaves)
        for variavel, forma in sorted(IDENTIDADE_DO_S3.items()):
            if not forma.fullmatch(env.get(variavel, "").strip()):
                achados.append(
                    Achado(
                        "armazenamento-anonimo", relativo, no.linha,
                        f"`{variavel}` nao vem do cofre com `${{...:?...}}`. Sem a "
                        "identidade, o S3 aceita pedidos anonimos de qualquer membro "
                        "de `data` (KAM-249).",
                    )
                )
        comando = _comando(ficheiro, chaves)
        for opcao in SO_O_S3_NA_REDE:
            if opcao not in comando:
                achados.append(
                    Achado(
                        "armazenamento-exposto", relativo, no.linha,
                        f"o `command` nao tem `{opcao}`. O *filer* da 8888 aceita "
                        "escrita e leitura anonimas e contorna a assinatura do S3; o "
                        "Iceberg e o Lance sao superficie que ninguem usa (KAM-249).",
                    )
                )
        painel: list[str] = [
            f"`{variavel}` nao vem do cofre com `${{...:?...}}`"
            for variavel, forma in sorted(IDENTIDADE_DO_PAINEL.items())
            if not forma.fullmatch(env.get(variavel, "").strip())
        ]
        if CONFIG_DO_S3 not in comando:
            painel.append(f"o `command` nao tem `{CONFIG_DO_S3}`")
        if PASSO_DAS_IDENTIDADES not in _lista(ficheiro, chaves, "entrypoint"):
            painel.append(f"a `entrypoint` nao passa pelo `{PASSO_DAS_IDENTIDADES}`")
        for problema in painel:
            achados.append(
                Achado(
                    "armazenamento-sem-painel", relativo, no.linha,
                    f"{problema}. Sem a identidade `painel_foto`, so de escrita na "
                    "`media_imagem`, o painel so assinava com o par de administracao "
                    "(KAM-252).",
                )
            )
    for relativo, ficheiro in ((PROD, dados.prod), (STAGING, dados.staging)):
        if ficheiro is None or PAINEL not in ficheiro.servicos:
            continue
        no, chaves = ficheiro.servicos[PAINEL]
        env = _ambiente(ficheiro, chaves)
        # Pelo valor, e nao so pelo nome: `..._PAINEL_ACCESS_KEY_ID:
        # ${KAMBA_SECRET_STORAGE_ACCESS_KEY_ID:?...}` dava ao painel o par de
        # administracao com o nome do dele (achado 1 da revisao do KAM-252).
        for variavel, forma in sorted(IDENTIDADE_DO_PAINEL.items()):
            if not forma.fullmatch(env.get(variavel, "").strip()):
                achados.append(
                    Achado(
                        "painel-com-par-de-administracao", relativo, no.linha,
                        f"`{PAINEL}`: `{variavel}` nao vem do cofre com "
                        f"`${{{variavel}:?...}}`. Com outro valor, o painel pode assinar "
                        "com o par do `StorageProvider`, que le, lista e apaga os "
                        "objectos de todos os tenants (KAM-252).",
                    )
                )
        for variavel in PAR_DO_STORAGE_PROVIDER:
            if variavel in env:
                achados.append(
                    Achado(
                        "painel-com-par-de-administracao", relativo, no.linha,
                        f"`{PAINEL}` tem `{variavel}`: o par do `StorageProvider` le, "
                        "lista e apaga os objectos de todos os tenants. O painel assina "
                        "com o par do painel, `KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID` "
                        "e o segredo dele (KAM-252).",
                    )
                )
    return achados


#: KAM-257. O arranque que liga o mTLS do gRPC do `seaweedfs`, como o compose o
#: escreve (o `$$` e o `$` do `sh`). Escreve o certificado do cofre no `tmpfs`,
#: confere que e um certificado e uma chave, e da-o a todos os componentes do
#: `weed server` pelas variaveis que a 4.48 le como o `security.toml`.
ARRANQUE_DO_GRPC = "\n".join((
    "set -eu",
    "umask 077",
    "mkdir -p /tmp/grpc",
    "printf '%s' \"$${KAMBA_SECRET_STORAGE_GRPC_TLS:?}\" | base64 -d > /tmp/grpc/tls.pem",
    "unset KAMBA_SECRET_STORAGE_GRPC_TLS",
    "grep -q -- '-----BEGIN CERTIFICATE-----' /tmp/grpc/tls.pem",
    "grep -q -- 'PRIVATE KEY-----' /tmp/grpc/tls.pem",
    "export WEED_GRPC_CA=/tmp/grpc/tls.pem",
    "for c in MASTER VOLUME FILER S3 CLIENT; do export \"WEED_GRPC_$${c}_CERT=/tmp/grpc/tls.pem\" "
    "\"WEED_GRPC_$${c}_KEY=/tmp/grpc/tls.pem\"; done",
    "exec \"$$@\"",
))
#: A entrada de `staging`; a de `prod` e esta depois do lancador (KAM-260). O
#: `exec "$$@"` do mTLS passa ao passo das identidades do S3 (KAM-252), que
#: escreve o ficheiro do `-s3.config` e passa ao `/entrypoint.sh` da imagem.
ENTRADA_DO_ARMAZENAMENTO = ("/bin/sh", "-c", ARRANQUE_DO_GRPC, "seaweedfs-grpc",
                            "/bin/sh", PASSO_DAS_IDENTIDADES, "/entrypoint.sh")
CERTIFICADO_DO_GRPC = re.compile(r"\$\{KAMBA_SECRET_STORAGE_GRPC_TLS:\?[^}]+\}")


def r_grpc_do_armazenamento_com_mtls(dados: Dados) -> list[Achado]:
    """KAM-257: o gRPC do S3 do `seaweedfs` (18333) so aceita quem tem o certificado.

    * `armazenamento-grpc-sem-mtls` — a `entrypoint` nao e, a letra, a que liga
      o mTLS. Compara-se a forma inteira, e nao se procura um texto: uma linha
      a menos (o `for` das variaveis, o `grep` que recusa um valor que nao e
      PEM) deixa o contentor a arrancar, e a 18333 aceita um `PutIdentity` sem
      credencial que reabre o S3 ao anonimo (medido no KAM-249, §3.4).
    * `armazenamento-grpc-sem-certificado` — `KAMBA_SECRET_STORAGE_GRPC_TLS`
      nao vem do cofre com `${...:?...}`; em `prod`, nao vem pelo `x-segredos`.
    """
    achados: list[Achado] = []
    for relativo, ficheiro, esperada in (
        (PROD, dados.prod, ("/bin/sh", "/run/kamba/lancador.sh", *ENTRADA_DO_ARMAZENAMENTO)),
        (STAGING, dados.staging, ENTRADA_DO_ARMAZENAMENTO),
    ):
        if ficheiro is None or ARMAZENAMENTO not in ficheiro.servicos:
            continue
        no, chaves = ficheiro.servicos[ARMAZENAMENTO]
        if tuple(_lista(ficheiro, chaves, "entrypoint")) != esperada:
            achados.append(
                Achado(
                    "armazenamento-grpc-sem-mtls", relativo, no.linha,
                    "a `entrypoint` do `seaweedfs` nao e a que liga o mTLS do gRPC "
                    "(`ENTRADA_DO_ARMAZENAMENTO`). Sem ele, qualquer membro de `data` "
                    "muda as identidades do S3 pela 18333, sem credencial (KAM-257).",
                )
            )
        # Em `prod`, so o `x-segredos` (KAM-260): no `environment:` o certificado e a chave
        # ficavam no `Config.Env` do contentor, legiveis por `docker inspect`.
        ambiente = (
            _mapa_de_ambiente(ficheiro, chaves.get("x-segredos"))
            if relativo == PROD else _ambiente(ficheiro, chaves)
        )
        if not CERTIFICADO_DO_GRPC.fullmatch(ambiente.get("KAMBA_SECRET_STORAGE_GRPC_TLS", "").strip()):
            achados.append(
                Achado(
                    "armazenamento-grpc-sem-certificado", relativo, no.linha,
                    "`KAMBA_SECRET_STORAGE_GRPC_TLS` nao vem do cofre com "
                    "`${...:?...}`: o certificado do mTLS do gRPC e um segredo "
                    "(ADR-L002), e sem ele o S3 nao deve arrancar (KAM-257).",
                )
            )
    return achados


#: KAM-251: os processos da imagem do `onboarding-web` que servem `/metrics` em
#: producao, com o `job` que os raspa e a variavel e o valor da porta. O
#: consumidor `dono` correu em `prod` desde o KAM-241 sem `job` nenhum, e o
#: `infra/egress/onboarding-provisionamento.yaml` dizia que era raspado: nada
#: ficou vermelho, porque a regra do KAM-187 so conhece a imagem do
#: `worker-canal`.
ALVOS_DO_ONBOARDING: dict[str, tuple[str, str, int]] = {
    "onboarding-web": ("onboarding_web", "PORT", 3003),
    "onboarding-lote": ("onboarding_lote", "LOTE_PORT", 3014),
    "onboarding-provisionamento": ("onboarding_provisionamento", "PROVISIONAMENTO_PORT", 3015),
}


def r_alvos_do_onboarding(dados: Dados) -> list[Achado]:
    """KAM-251: cada processo do onboarding em producao tem o seu `job`.

    **`onboarding-sem-alvo`**, por uma de quatro razoes:

    * o servico esta no compose de producao e nenhum `job_name` do
      `prometheus.yml` aponta para o nome dele na porta da tabela (por
      `dns_sd_configs` de `type: A`, ou por `static_configs` com
      `<servico>:<porta>`), ou o `job` raspa outro caminho que nao `/metrics`;
    * o servico so arranca atras de um `profiles:` — sem contentor o DNS nao
      devolve endereco, nao ha alvo, e o `up` **nao existe** em vez de ir a 0:
      nenhum alerta de alvo em baixo dispara;
    * a variavel da porta do servico, em producao ou em *staging*, nao vale a
      da tabela (ausente, o processo escuta na porta por omissao, que e a da
      tabela).

    E esse `up` que diz que o processo esta vivo para o Prometheus; sem ele, um
    consumidor parado ou a retentar nao se ve em `prod`, e nada fica vermelho.
    Um servico da tabela que falte no compose nao e achado daqui: o
    `r_conjunto` confere o compose contra o manifesto. Um `entrypoint:`, um
    `command:` trocado ou um processo a escutar so em `127.0.0.1` tambem nao:
    dao `up` a 0 ou a sonda `unhealthy` em execucao, que e onde se veem.
    """
    caminho = dados.raiz / PROMETHEUS
    try:
        configuracao = load_file(caminho)
    except (OSError, YamlSubsetError) as excepcao:
        raise ConfiguracaoInvalida(f"{PROMETHEUS}: ilegivel: {excepcao}") from excepcao
    ficheiros = [dados.prod] + ([dados.staging] if dados.staging is not None else [])
    achados: list[Achado] = []
    for servico, (job, variavel, porta) in sorted(ALVOS_DO_ONBOARDING.items()):
        if servico not in dados.prod.servicos:
            continue
        for ficheiro in ficheiros:
            if servico not in ficheiro.servicos:
                continue
            no, chaves = ficheiro.servicos[servico]
            escuta = _ambiente(ficheiro, chaves).get(variavel, str(porta))
            if escuta != str(porta):
                achados.append(
                    Achado(
                        "onboarding-sem-alvo", ficheiro.ficheiro, no.linha,
                        f"o servico `{servico}` tem `{variavel}` a {escuta!r} e o "
                        f"`job` `{job}` raspa a {porta} (KAM-251).",
                    )
                )
            if ficheiro is dados.prod and _lista(ficheiro, chaves, "profiles"):
                achados.append(
                    Achado(
                        "onboarding-sem-alvo", ficheiro.ficheiro, no.linha,
                        f"o servico `{servico}` so arranca com `profiles:`: sem "
                        f"contentor, o `job` `{job}` nao tem alvo e o `up` nao "
                        "existe, pelo que nenhum alerta de alvo em baixo dispara "
                        "(KAM-251).",
                    )
                )
        raspagens = [
            r for r in configuracao.get("scrape_configs") or []
            if r.get("job_name") == job and r.get("metrics_path", "/metrics") == "/metrics"
        ]
        por_dns = any(
            servico in (d.get("names") or []) and d.get("port") == porta
            and d.get("type", "SRV") == "A"
            for r in raspagens for d in r.get("dns_sd_configs") or []
        )
        por_estatico = any(
            f"{servico}:{porta}" in (s.get("targets") or [])
            for r in raspagens for s in r.get("static_configs") or []
        )
        if not (por_dns or por_estatico):
            achados.append(
                Achado(
                    "onboarding-sem-alvo", PROMETHEUS, 0,
                    f"nenhum `job_name: {job}` do `prometheus.yml` raspa o "
                    f"`/metrics` de `{servico}` na porta {porta}: o processo corre "
                    "em producao e as metricas dele nao chegam ao Prometheus "
                    "(KAM-251).",
                )
            )
    return achados

REGRAS = (
    r_conjunto,
    r_denylist,
    r_imagens,
    r_redes_declaradas,
    r_redes_por_servico,
    r_saida_pelo_proxy,
    r_endurecimento,
    r_memoria,
    r_replicas_e_healthz,
    r_portas,
    r_meta_so_no_gwy,
    r_flags_de_licenca,
    r_staging,
    r_consumidores,
    r_fila_com_credencial,
    r_armazenamento_com_credencial,
    r_grpc_do_armazenamento_com_mtls,
    r_alvos_do_onboarding,
)


def varrer(raiz: Path) -> tuple[list[Achado], dict[str, int]]:
    """Todos os achados, e **quanto** se leu.

    O segundo valor nao e decoracao: um verde sobre zero servicos le-se como
    «esta tudo bem», e e a razao pela qual o `env_lint` e o `canon_lint` pagam
    a mesma linha.
    """
    dados = ler(raiz)
    achados: list[Achado] = []
    for regra in REGRAS:
        achados += regra(dados)
    numeros = {
        "servicos": len(dados.prod.servicos),
        "presentes": sum(1 for s in dados.manifesto.values() if s.estado == "presente"),
        "pendentes": sum(1 for s in dados.manifesto.values() if s.estado == "pendente"),
        "proibidos": len(dados.proibidos),
        "destinos": len(dados.allowlist),
        "regras": len(REGRAS),
    }
    return achados, numeros
