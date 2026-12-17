"""O `.env.example` cobre o que a pilha de dev pede, e o compose espera pela base (KAM-264).

Tres fontes, e nenhuma copiada: o que o compose de dev interpola, as senhas do
`db/ligacao.py` e os `obrigatorio_em: dev` do `ops/secrets-inventory.yaml`. Cada
regra tem um canario que tira uma coisa e exige que ela falhe.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

from env_dev import gerar
from secrets_inventory import inventario as inventario_mod
from supply_chain import arvore_yaml, dockerfile
from supply_chain.compose import INTERPOLACAO

RAIZ = Path(__file__).resolve().parents[3]
COMPOSE = (RAIZ / "infra/compose/docker-compose.dev.yml").read_text(encoding="utf-8")
EXEMPLO = (RAIZ / ".env.example").read_text(encoding="utf-8")

PASSO = "migracoes"

sys.path.insert(0, str(RAIZ / "db"))
try:
    import ligacao
finally:
    sys.path.remove(str(RAIZ / "db"))


def em_falta(exemplo: str, compose: str, senhas: set[str], obrigatorios: set[str]) -> list[str]:
    """O que a pilha pede e o `.env.example` nao traz.

    Uma variavel com omissao no compose (`:-valor`) pode estar comentada
    (`# X=valor`); as outras — exigidas (`:?`), vazias (`:-`) ou nuas — tem linha.
    """
    activas = set(gerar.ler(exemplo))
    # Um espaco so: uma linha indentada (`#   X=`) e um exemplo na prosa.
    comentadas = set(re.findall(r"(?m)^# ([A-Z][A-Z0-9_]*)=", exemplo))
    sem_comentarios = "\n".join(
        linha for linha in compose.splitlines() if not linha.lstrip().startswith("#")
    )
    faltas: set[str] = set()
    for achado in INTERPOLACAO.finditer(sem_comentarios):
        nome = achado["nome"] or achado["simples"]
        tem_omissao = (achado["operador"] or "").endswith("-") and bool(achado["resto"])
        if nome not in activas and not (tem_omissao and nome in comentadas):
            faltas.add(nome)
    return sorted(faltas | ((senhas | obrigatorios) - activas))


def _obrigatorios_em_dev() -> set[str]:
    lido, erros = inventario_mod.carregar(RAIZ)
    assert not erros, erros
    return {
        f"KAMBA_SECRET_{s.id.upper()}" for s in lido.segredos if "dev" in s.obrigatorio_em
    }


SENHAS = set(ligacao.VARIAVEL_DA_SENHA.values())


class TestExemplo(unittest.TestCase):
    def setUp(self) -> None:
        self.obrigatorios = _obrigatorios_em_dev()

    def test_cobre_o_que_a_pilha_pede(self):
        # Os tres conjuntos nao sao vazios: um verde sobre nada nao prova nada.
        self.assertGreaterEqual(len(SENHAS), 11)
        self.assertGreaterEqual(len(self.obrigatorios), 15)
        self.assertEqual(em_falta(EXEMPLO, COMPOSE, SENHAS, self.obrigatorios), [])

    def test_canario_tirar_uma_variavel_falha(self):
        """Cada linha activa pedida, tirada sozinha, e nomeada."""
        pedidas = [
            nome for nome in gerar.ler(EXEMPLO)
            if nome in em_falta("", COMPOSE, SENHAS, self.obrigatorios)
        ]
        self.assertGreater(len(pedidas), 30)
        for nome in pedidas:
            with self.subTest(nome):
                sem = re.sub(rf"(?m)^{nome}=.*\n", "", EXEMPLO)
                self.assertNotEqual(sem, EXEMPLO)
                self.assertEqual(em_falta(sem, COMPOSE, SENHAS, self.obrigatorios), [nome])

    def test_canario_de_cada_fonte(self):
        novo = COMPOSE + "\n# ${NAO_CONTA}\nx: ${NOVA:?}\ny: ${OUTRA:-}\nz: ${COM_OMISSAO:-1}\n"
        self.assertEqual(
            em_falta(EXEMPLO, novo, SENHAS, self.obrigatorios), ["COM_OMISSAO", "NOVA", "OUTRA"]
        )
        # A omissao dispensa a linha activa, e so ela.
        self.assertEqual(
            em_falta(EXEMPLO + "# COM_OMISSAO=1\n# NOVA=1\n# OUTRA=\n", novo, SENHAS, self.obrigatorios),
            ["NOVA", "OUTRA"],
        )
        self.assertEqual(em_falta(EXEMPLO, COMPOSE, SENHAS | {"S"}, self.obrigatorios), ["S"])
        self.assertEqual(em_falta(EXEMPLO, COMPOSE, SENHAS, self.obrigatorios | {"O"}), ["O"])

    def test_nenhum_segredo_do_exemplo_traz_um_valor_que_sirva(self):
        """O valor e o placeholder ou vazio, e o placeholder nao passa forma nenhuma.

        A forma da senha e a opaca aceitam o texto do placeholder, e por isso o
        `conferir` recusa-o pelo valor.
        """
        for nome, valor in gerar.ler(EXEMPLO).items():
            if nome.startswith("KAMBA_SECRET_") or nome == "POSTGRES_PASSWORD":
                with self.subTest(nome):
                    self.assertIn(valor, ("", gerar.PLACEHOLDER))
                    if valor:
                        self.assertEqual(len(gerar.conferir(gerar.linhas(f"{nome}={valor}\n"))), 1)

    def test_a_forma_versionada_e_a_do_inventario(self):
        """`kid: true` no inventario e a forma `<kid>:<base64>`, e mais nenhuma."""
        lido, _ = inventario_mod.carregar(RAIZ)
        com_kid = {f"KAMBA_SECRET_{s.id.upper()}" for s in lido.segredos if s.kid}
        for nome, valor in gerar.ler(EXEMPLO).items():
            if valor == gerar.PLACEHOLDER:
                self.assertEqual(gerar.forma(nome) is gerar.VERSIONADA, nome in com_kid, nome)


# ------------------------------------------------------------------ o compose


def _servicos(texto: str) -> tuple[arvore_yaml.Documento, dict[str, dict[str, arvore_yaml.No]]]:
    documento = arvore_yaml.ler(texto)
    servicos = documento.mapa(documento.mapa(documento.raiz)["services"])
    return documento, {nome: documento.mapa(no) for nome, no in servicos.items()}


def _blocos(texto: str) -> dict[str, str]:
    """`servico -> texto do bloco`, para o que se le melhor como texto."""
    corpo = texto[texto.index("\nservices:\n"):texto.index("\nnetworks:\n")]
    partes = re.split(r"(?m)^  ([a-z][a-z0-9-]*):\n", corpo)
    return dict(zip(partes[1::2], partes[2::2], strict=True))


def sem_espera_pela_base(texto: str) -> list[str]:
    """Servicos que se ligam a base e nao esperam que o passo saia com 0."""
    espera = f"      {PASSO}:\n        condition: service_completed_successfully\n"
    return sorted(
        nome
        for nome, bloco in _blocos(texto).items()
        if nome != PASSO
        and re.search(r"(?m)^[^#\n]*(@postgres:|KAMBA_DB_HOST: postgres)", bloco)
        and espera not in bloco
    )


def _linhas_uteis(bloco: str) -> list[str]:
    return [x for x in bloco.splitlines() if x.strip() and not x.lstrip().startswith("#")]


#: O servico do passo, sem as senhas (que se comparam com o `ligacao.py`).
DO_PASSO = """\
    build:
      context: ../..
      dockerfile: db/Dockerfile
    restart: "no"
    read_only: true
    user: "nobody"
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    tmpfs:
      - /tmp:size=64m,mode=1777
    environment:
      KAMBA_DB_HOST: postgres
      KAMBA_DB_PORT: "5432"
      KAMBA_DB_NAME: ${KAMBA_DB_NAME:-kamba_platform}
      POSTGRES_USER: ${POSTGRES_USER:-kamba}
    networks:
      - data
    depends_on:
      postgres:
        condition: service_healthy
    logging: *logging
"""

#: O que o arranque de cada um exige, e que o compose nao lhe dava.
DO_ARRANQUE = {
    "gwy": [
        "      KAMBA_QUEUE_URL: redis://queue:6379",
        "      KAMBA_AMBIENTE: dev",
        "      KAMBA_SECRET_META_APP_SECRET: ${KAMBA_SECRET_META_APP_SECRET:?defina-o no .env}",
        "      KAMBA_SECRET_META_VERIFY_TOKEN: ${KAMBA_SECRET_META_VERIFY_TOKEN:?defina-o no .env}",
    ],
    "agr": ["      KAMBA_SECRET_DB_AGR_PASSWORD: ${KAMBA_SECRET_DB_AGR_PASSWORD:?defina-o no .env}"],
    "postgres": [
        '      test: ["CMD-SHELL", "pg_isready -h 127.0.0.1 -U ${POSTGRES_USER:-kamba} '
        '-d ${POSTGRES_DB:-kamba_platform}"]',
    ],
}


def _diferencas(texto: str) -> list[str]:
    """O que o compose perdeu do que o passo e o arranque pedem, um item por servico."""
    blocos = {nome: _linhas_uteis(bloco) for nome, bloco in _blocos(texto).items()}
    achados = []
    senha = re.compile("      (KAMBA_SECRET_" + r"DB_\w+|POSTGRES)_PASSWORD: .*")
    if [x for x in blocos[PASSO] if not senha.fullmatch(x)] != DO_PASSO.splitlines():
        achados.append(PASSO)
    for nome, exigidas in DO_ARRANQUE.items():
        if any(exigida not in blocos[nome] for exigida in exigidas):
            achados.append(nome)
    return achados


class TestPassoDaBase(unittest.TestCase):
    def test_quem_se_liga_a_base_espera_pelo_passo(self):
        ligados = [n for n, b in _blocos(COMPOSE).items() if "@postgres:" in b or "KAMBA_DB_HOST" in b]
        self.assertGreaterEqual(len(ligados), 11)
        self.assertEqual(sem_espera_pela_base(COMPOSE), [])

    def test_canario_tirar_a_espera_falha(self):
        espera = f"      {PASSO}:\n        condition: service_completed_successfully\n"
        self.assertGreaterEqual(COMPOSE.count(espera), 10)
        for nome, bloco in _blocos(COMPOSE).items():
            if espera not in bloco:
                continue
            with self.subTest(nome):
                self.assertEqual(
                    sem_espera_pela_base(COMPOSE.replace(bloco, bloco.replace(espera, ""))), [nome]
                )
                fraca = bloco.replace(espera, espera.replace("completed_successfully", "started"))
                self.assertEqual(sem_espera_pela_base(COMPOSE.replace(bloco, fraca)), [nome])

    def test_as_senhas_do_passo_sao_as_do_ligacao(self):
        documento, servicos = _servicos(COMPOSE)
        ambiente = documento.mapa(servicos[PASSO]["environment"])
        passadas = {n for n in ambiente if n.startswith("KAMBA_SECRET_") or n == "POSTGRES_PASSWORD"}
        self.assertEqual(passadas, SENHAS)
        # E cada uma leva a sua: uma linha copiada com o nome de outra trocava senhas.
        bloco = _blocos(COMPOSE)[PASSO]
        for nome in sorted(SENHAS):
            self.assertRegex(bloco, rf"(?m)^      {nome}: \$\{{{nome}:\?[^}}]+\}}$")

    def test_a_imagem_do_passo_corre_os_dois_e_a_falha_de_um_e_a_do_passo(self):
        """As instrucoes que correm, e nao o texto: um CMD comentado nao conta."""
        lidas = dockerfile.instrucoes((RAIZ / "db/Dockerfile").read_text(encoding="utf-8"))
        ultimo = max(i for i, x in enumerate(lidas) if x.nome == "FROM")
        runtime = lidas[ultimo:]
        self.assertEqual(
            [x.argumentos for x in lidas if x.nome in ("CMD", "ENTRYPOINT")],
            ['["sh", "-c", "python db/bootstrap.py && '
             'python -m alembic -c db/migrations/alembic.ini upgrade head"]'],
        )
        self.assertEqual(
            [x.argumentos for x in runtime if x.nome == "COPY"],
            ["--from=deps /install /usr/local",
             "libs/py-core/src/kamba_core libs/py-core/src/kamba_core",
             "db/*.py db/", "db/migrations db/migrations"],
        )
        self.assertEqual([x.argumentos for x in runtime if x.nome == "WORKDIR"], ["/app"])

    def test_o_servico_do_passo(self):
        """Tudo o que muda o que ele corre, ou onde, esta aqui por inteiro."""
        self.assertEqual(_diferencas(COMPOSE), [])

    def test_canario_do_servico_do_passo_e_do_arranque(self):
        mutacoes = (
            ("      dockerfile: db/Dockerfile\n", "      dockerfile: services/agr/Dockerfile\n"),
            ("      dockerfile: db/Dockerfile\n", '      dockerfile: db/Dockerfile\n    entrypoint: ["true"]\n'),
            ("      dockerfile: db/Dockerfile\n", '      dockerfile: db/Dockerfile\n    command: ["true"]\n'),
            ('    restart: "no"\n', "    restart: unless-stopped\n"),
            ("pg_isready -h 127.0.0.1 ", "pg_isready "),
            ("      KAMBA_QUEUE_URL: redis://queue:6379\n      KAMBA_AMBIENTE: dev\n", "      KAMBA_AMBIENTE: dev\n"),
            ("      KAMBA_QUEUE_URL: redis://queue:6379\n      KAMBA_AMBIENTE: dev\n",
             "      KAMBA_QUEUE_URL: redis://queue:6379\n"),
            ("${KAMBA_SECRET_META_VERIFY_TOKEN:", "${KAMBA_SECRET_META_APP_SECRET:"),
            ("      KAMBA_SECRET_META_VERIFY_TOKEN: ${KAMBA_SECRET_META_VERIFY_TOKEN:?defina-o no .env}\n", ""),
        )
        for velho, novo in mutacoes:
            with self.subTest(velho=velho, novo=novo):
                self.assertEqual(COMPOSE.count(velho), 1)
                self.assertEqual(len(_diferencas(COMPOSE.replace(velho, novo))), 1)
        blocos = _blocos(COMPOSE)
        senha = "      KAMBA_SECRET_DB_AGR_PASSWORD: ${KAMBA_SECRET_DB_AGR_PASSWORD:?defina-o no .env}\n"
        for nome, velho, novo in (
            ("agr", senha, ""),
            (PASSO, "KAMBA_DB_HOST: postgres", "KAMBA_DB_HOST: nada"),
            (PASSO, "    depends_on:\n      postgres:\n        condition: service_healthy\n", ""),
        ):
            with self.subTest(nome, velho=velho):
                self.assertEqual(blocos[nome].count(velho), 1)
                mutado = COMPOSE.replace(blocos[nome], blocos[nome].replace(velho, novo))
                self.assertEqual(len(_diferencas(mutado)), 1)

    def test_so_o_compose_de_dev_tem_o_passo(self):
        for caminho in sorted((RAIZ / "infra/compose").glob("docker-compose*.yml")):
            if caminho.name == "docker-compose.dev.yml":
                continue
            self.assertNotIn("db/Dockerfile", caminho.read_text(encoding="utf-8"), caminho.name)


if __name__ == "__main__":
    unittest.main()
