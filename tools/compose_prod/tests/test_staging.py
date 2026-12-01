"""*Staging* da aos servicos o que eles exigem, e a borda chega ao que servem (KAM-273).

Nada aqui se copia de um lado para o outro: o que o arranque exige le-se do codigo
do `gwy` e do `agr`, as rotas leem-se do codigo do `gwy` e do `onboarding-web`, e o
que se compara e o `docker-compose.staging.yml` e o `staging/Caddyfile`. Cada
comparacao tem o seu canario.

O que precisa de uma pilha a correr esta no `db/ensaio_pilha_staging.py`.
"""

from __future__ import annotations

import ast
import contextlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from supply_chain import arvore_yaml

RAIZ = Path(__file__).resolve().parents[3]
COMPOSE = (RAIZ / "infra/compose/docker-compose.staging.yml").read_text(encoding="utf-8")
BORDA = (RAIZ / "infra/compose/staging/Caddyfile").read_text(encoding="utf-8")
GWY = RAIZ / "services/gwy/src"
AGR = RAIZ / "services/agr/src/kamba_agr"
ONBOARDING = RAIZ / "services/onboarding-web/src"
STORAGE = RAIZ / "libs/py-core/src/kamba_core/storage/config.py"

sys.path.insert(0, str(RAIZ / "db"))
try:
    import ligacao
    import papel_do_chatwoot
    import preparar_staging
finally:
    sys.path.remove(str(RAIZ / "db"))


def _segredo(ref: str) -> str:
    return "KAMBA_SECRET_" + ref.upper()


# --------------------------------------------------- o que o arranque exige


def _constantes_ts(*ficheiros: Path) -> dict[str, str]:
    return {
        nome: valor
        for f in ficheiros
        for nome, valor in re.findall(
            r"(?m)^(?:export )?const ([A-Z_]+) = \"([^\"]+)\";", f.read_text(encoding="utf-8")
        )
    }


def exigido_pelo_gwy() -> set[str]:
    texto = (GWY / "server.ts").read_text(encoding="utf-8")
    nomes = _constantes_ts(GWY / "server.ts", GWY / "segredos.ts")
    obrigatorios = re.search(r"obrigatorios: \[([^\]]+)\]", texto)
    assert obrigatorios is not None
    return {nomes[n] for n in re.findall(r"\bexigir\(([A-Z_]+)\)", texto)} | {
        _segredo(nomes[n.strip()]) for n in obrigatorios[1].split(",") if n.strip()
    }


def _constantes_py(ficheiro: Path) -> dict[str, object]:
    valores: dict[str, object] = {}
    for no in ast.parse(ficheiro.read_text(encoding="utf-8")).body:
        alvos = no.targets if isinstance(no, ast.Assign) else [no.target] if isinstance(no, ast.AnnAssign) else []
        for alvo in alvos:
            if isinstance(alvo, ast.Name) and no.value is not None:
                with contextlib.suppress(ValueError):
                    valores[alvo.id] = ast.literal_eval(no.value)
    return valores


def exigido_pelo_agr() -> set[str]:
    """Os segredos do `Secrets.arrancar`, as variaveis da base e as do armazenamento."""
    arvore = ast.parse((AGR / "__main__.py").read_text(encoding="utf-8"))
    #: `nome local -> (modulo, nome la)`; nome la a `None` e o modulo inteiro.
    origem: dict[str, tuple[Path, str | None]] = {}
    for no in ast.walk(arvore):
        if isinstance(no, ast.ImportFrom) and no.level == 1:
            pasta = AGR.joinpath(*(no.module or "").split("."))
            for a in no.names:
                modulo = pasta / f"{a.name}.py"
                origem[a.asname or a.name] = (
                    (modulo, None) if modulo.is_file() else (pasta.with_suffix(".py"), a.name)
                )
    chamada = next(
        no for no in ast.walk(arvore)
        if isinstance(no, ast.Call) and ast.unparse(no.func) == "Secrets.arrancar"
    )
    lista = next(k.value for k in chamada.keywords if k.arg == "obrigatorios")
    refs: set[str] = set()
    for no in ast.walk(lista):
        if isinstance(no, ast.Attribute) and isinstance(no.value, ast.Name):
            modulo, nome = origem[no.value.id][0], no.attr
        elif isinstance(no, ast.Name) and no.id.isupper():
            modulo, nome = origem[no.id]
        else:
            continue
        valor = _constantes_py(modulo)[nome]
        refs |= {valor} if isinstance(valor, str) else set(valor)
    da_base = {v for n, v in _constantes_py(AGR / "ligacao.py").items() if n.startswith("VAR_")}
    sto = _constantes_py(STORAGE)
    do_sto = {v for n, v in sto.items() if n.startswith("VAR_")} - {sto["VAR_APD_REF"]}
    return {_segredo(r) for r in refs} | da_base | do_sto | {_constantes_py(AGR / "__main__.py")["VARIAVEL_DE_AMBIENTE"]}


def _ambiente(compose: str, servico: str) -> dict[str, str]:
    documento = arvore_yaml.ler(compose)
    servicos = documento.mapa(documento.mapa(documento.raiz)["services"])
    return {
        nome: no.texto() for nome, no in documento.mapa(documento.mapa(servicos[servico])["environment"]).items()
    }


def por_dar(compose: str, servico: str, exigido: set[str]) -> list[str]:
    """O que o servico exige e o compose nao da, ou da com valor por omissao.

    Um segredo e a propria variavel, obrigatoria: trocar dois segredos, ou dar um
    valor por omissao, e o que aqui nao passa.
    """
    dado = _ambiente(compose, servico)
    achados = []
    for nome in sorted(exigido):
        valor = dado.get(nome, "")
        if nome.startswith("KAMBA_SECRET_"):
            serve = re.fullmatch(r"\$\{" + nome + r":\?[^}]+\}", valor) is not None
        else:
            serve = valor != "" and re.search(r"\$\{\w+(?!\w|:\?)", valor) is None
        if not serve:
            achados.append(nome)
    return achados


EXIGIDO = {"gwy": exigido_pelo_gwy, "agr": exigido_pelo_agr}


class TestArranque(unittest.TestCase):
    def test_o_que_se_le_do_codigo_nao_e_vazio(self):
        """Um verde sobre nada nao prova nada: os nomes que o bloco mediu estao la."""
        self.assertEqual(
            exigido_pelo_gwy(),
            {"KAMBA_QUEUE_URL", "KAMBA_AMBIENTE", _segredo("meta_app_secret"), _segredo("meta_verify_token")},
        )
        agr = exigido_pelo_agr()
        self.assertEqual(len(agr), 16, sorted(agr))
        self.assertLessEqual(
            {_segredo("agr_internal_token"), _segredo("db_agr_password"), "KAMBA_DB_HOST", "KAMBA_ENV"}, agr
        )

    def test_o_compose_da_o_que_o_arranque_exige(self):
        for servico, ler in EXIGIDO.items():
            with self.subTest(servico):
                self.assertEqual(por_dar(COMPOSE, servico, ler()), [])

    def test_o_ambiente_e_o_de_staging(self):
        self.assertEqual(_ambiente(COMPOSE, "gwy")["KAMBA_AMBIENTE"], "staging")
        self.assertEqual(_ambiente(COMPOSE, "agr")["KAMBA_ENV"], "staging")

    def test_canario_tirar_uma_variavel_ou_dar_lhe_omissao(self):
        corpo = re.split(r"(?m)^  (?=[a-z][a-z0-9-]*:$)", COMPOSE)
        for servico, ler in EXIGIDO.items():
            bloco = next(b for b in corpo if b.startswith(f"{servico}:\n"))
            for nome in sorted(ler()):
                linha = re.search(rf"(?m)^      {nome}: .*\n", bloco)
                self.assertIsNotNone(linha, nome)
                with self.subTest(servico=servico, nome=nome, mutacao="sem a linha"):
                    sem = COMPOSE.replace(bloco, bloco.replace(linha[0], ""))
                    self.assertEqual(por_dar(sem, servico, ler()), [nome])
                if ":?" not in linha[0]:
                    continue
                with self.subTest(servico=servico, nome=nome, mutacao="com omissao"):
                    frouxa = bloco.replace(linha[0], linha[0].replace(":?", ":-"))
                    self.assertEqual(por_dar(COMPOSE.replace(bloco, frouxa), servico, ler()), [nome])

    def test_canario_dois_segredos_trocados(self):
        trocado = COMPOSE.replace("${KAMBA_SECRET_META_VERIFY_TOKEN:?", "${KAMBA_SECRET_META_APP_SECRET:?")
        self.assertNotEqual(trocado, COMPOSE)
        self.assertEqual(por_dar(trocado, "gwy", exigido_pelo_gwy()), [_segredo("meta_verify_token")])

    def test_nenhum_servico_node_sai_de_production(self):
        documento = arvore_yaml.ler(COMPOSE)
        servicos = documento.mapa(documento.mapa(documento.raiz)["services"])
        com_ambiente = [n for n, no in servicos.items() if "environment" in documento.mapa(no)]
        ambientes = {n: _ambiente(COMPOSE, n) for n in com_ambiente}
        node = {n: a for n, a in ambientes.items() if "NODE_ENV" in a}
        self.assertGreaterEqual(len(node), 11)
        self.assertEqual({n for n, a in node.items() if a["NODE_ENV"] != "production"}, set())


# ------------------------------------------------------------------- a borda


def _arvore(texto: str) -> list[tuple[str, list]]:
    """Os blocos do Caddyfile: `(cabeca, filhos)`, pela ordem."""
    raiz: list[tuple[str, list]] = []
    pilha = [raiz]
    for linha in texto.splitlines():
        limpa = linha.strip()
        if not limpa or limpa.startswith("#"):
            continue
        if limpa == "}":
            pilha.pop()
            continue
        filhos: list = []
        pilha[-1].append((limpa.removesuffix("{").strip(), filhos))
        if limpa.endswith("{"):
            pilha.append(filhos)
    assert len(pilha) == 1, "chavetas por fechar"
    return raiz


def _expandir(nos: list, fragmentos: dict[str, list]) -> list[tuple[str, list]]:
    saida: list[tuple[str, list]] = []
    for cabeca, filhos in nos:
        palavras = cabeca.split()
        if palavras[:1] == ["import"]:
            def trocar(ns: list, arg: str) -> list:
                return [(c.replace("{args[0]}", arg), trocar(f, arg)) for c, f in ns]
            saida += trocar(fragmentos[palavras[1]], palavras[2])
        else:
            saida.append((cabeca, _expandir(filhos, fragmentos)))
    return saida


Regra = tuple[str, str, str]  # (prefixo que se corta, padrao, servico)


def regras(texto: str) -> list[Regra]:
    """O que a borda encaminha. So a forma que este ficheiro usa; outra levanta."""
    arvore = _arvore(texto)
    fragmentos = {c.strip("()"): f for c, f in arvore if c.startswith("(")}
    (sitio,) = [f for c, f in arvore if c == ":8443"]

    def ler(nos: list, prefixo: str) -> list[Regra]:
        nomes = {
            c.split()[0]: c.split()[2:] for c, _ in nos if c.startswith("@") and c.split()[1] == "path"
        }
        saida: list[Regra] = []
        for cabeca, filhos in nos:
            directiva, *resto = cabeca.split()
            if directiva == "handle_path":
                assert prefixo == "" and len(resto) == 1 and resto[0].endswith("/*"), cabeca
                saida += ler(filhos, resto[0].removesuffix("/*"))
            elif directiva == "handle" and resto:
                (destino,) = [c.split()[1] for c, _ in filhos if c.split()[0] == "reverse_proxy"]
                for padrao in nomes[resto[0]] if resto[0].startswith("@") else resto:
                    saida.append((prefixo, padrao, destino.split(":")[0]))
            elif directiva == "handle":
                # O que nao e nenhum dos acima nao existe.
                assert [c for c, _ in filhos] == ["respond 404"], cabeca
            else:
                assert directiva.startswith("@") or directiva == "log", cabeca
        return saida

    return ler(_expandir(sitio, fragmentos), "")


def _casa(padrao: str, caminho: str) -> bool:
    if padrao.endswith("/*"):
        return caminho.startswith(padrao[:-1])
    assert "*" not in padrao, padrao
    return caminho == padrao


def destinos(lidas: list[Regra], caminho: str) -> list[str]:
    """Os servicos para onde um pedido a este caminho vai. Mais de um e ambiguo."""
    return [
        servico for prefixo, padrao, servico in lidas
        if caminho.startswith(prefixo) and _casa(prefixo + padrao, caminho)
    ]


#: Os processos que nao sao o `server.ts` do pacote: outro servico, outra porta.
OUTROS_PROCESSOS = {
    ONBOARDING: ("lote", "lote.ts", "provisionamento", "provisionamento.ts"),
    GWY: (),
}
_ROTA = re.compile(r"\b\w+\.(?:get|post|put|patch|delete|all)\(\s*(?:[\"'`](/[^\"'`]*)[\"'`]|([A-Z_]+)\s*,)")


def rotas_de(pasta: Path) -> set[str]:
    """Os caminhos que o codigo do servico declara, com `:id` trocado por um valor."""
    ficheiros = [
        f for f in sorted(pasta.rglob("*.ts"))
        if f.relative_to(pasta).parts[0] not in OUTROS_PROCESSOS[pasta]
    ]
    constantes = _constantes_ts(*ficheiros)
    achadas = {
        directa or constantes[nome]
        for f in ficheiros
        for directa, nome in _ROTA.findall(f.read_text(encoding="utf-8"))
        if directa or constantes.get(nome, "").startswith("/")
    }
    return {re.sub(r":\w+", "x", r) for r in achadas}


#: O que um servico serve e a borda **nao** encaminha, e porque. Fechada: uma rota
#: nova sem linha na borda nem aqui avermelha, e uma linha daqui sem rota tambem.
FORA_DA_BORDA: dict[str, dict[str, str]] = {
    "gwy": {
        "/metrics": "porta interna (3010), so para o Prometheus",
        "/internal/channels": "API interna, so para o onboarding-web, na porta interna",
    },
    "onboarding-web": {
        "/healthz": "a sonda e do compose; na borda, o `/healthz` e o do gwy",
        "/metrics": "so para o Prometheus, na rede `app`",
        "/equipa/entrar": "a consola da equipa nao se monta sem o fornecedor de identidade (KAM-196)",
        "/equipa/sair": "idem",
        "/equipa/casos": "idem",
        "/equipa/casos/x": "idem",
        "/equipa/casos/x/revelar": "idem",
        "/equipa/casos/x/documentos/x": "idem",
        "/equipa/casos/x/decisao": "idem",
        "/equipa/casos/x/recurso": "idem",
        "/equipa/casos/x/recurso/decisao": "idem",
    },
}

#: Os servicos da pilha a que a borda nao leva pedido nenhum.
SERVICOS_FORA_DA_BORDA: dict[str, str] = {
    "agr": "API interna, com credencial, na rede `app`",
    "alertmanager": "consola de operacao: sem rota pela borda (criterio 5 do KAM-076)",
    "chatwoot-worker": "nao serve HTTP",
    "com": "API interna, com credencial; o callback do facilitador e o servico de pagamentos, do KAM-278",
    "idx": "API interna, com credencial, na rede `app`",
    "langfuse": "so no perfil `staging-obs`, que nao arranca inteiro (cabecalho do compose)",
    "litellm": "so os servicos da rede `app` o chamam",
    "offboarding-dados": "so a sonda",
    "onboarding-lote": "so a sonda e as metricas",
    "onboarding-provisionamento": "so a sonda e as metricas",
    "postgres": "dados",
    "prometheus": "consola de operacao: sem rota pela borda (criterio 5 do KAM-076)",
    "proxy-saida": "a saida, e nao a entrada",
    "proxy-tls": "a propria borda",
    "queue": "dados",
    "registo-pg": "so as metricas",
    "seaweedfs": "dados",
    "worker-canal-agr-shim": "so a sonda e as metricas",
    "worker-canal-consumidor": "so a sonda e as metricas",
    "worker-canal-entrada": "so a sonda e as metricas",
    "worker-canal-ponte-agr": "so a sonda e as metricas",
    "worker-canal-ponte-idx": "so a sonda e as metricas",
    "worker-canal-publicador": "so a sonda e as metricas",
}

#: O Chatwoot e de terceiros e nao se le do codigo: aqui so o painel, como em `prod`.
#: As outras rotas dele (`/api/*`, `/auth/*`, `/cable`, `/vite/*`...) ficam fora ate
#: haver um nome proprio para ele na entrada (achado 11 do `docs/evidencia/KAM-076.md`).
DO_CHATWOOT = [("", "/app/*", "chatwoot")]

PASTAS = {"gwy": GWY, "onboarding-web": ONBOARDING}


def desacordos(borda: str, fora: dict[str, dict[str, str]]) -> list[str]:
    lidas = regras(borda)
    achados: list[str] = []
    usadas: set[Regra] = set()
    for servico, pasta in PASTAS.items():
        rotas = rotas_de(pasta)
        # O `onboarding-web` tem duas portas para as mesmas rotas (ver o Caddyfile).
        prefixos = ("", "/onboarding") if servico == "onboarding-web" else ("",)
        for rota in sorted(rotas):
            chega = [destinos(lidas, p + rota) == [servico] for p in prefixos]
            usadas |= {
                r for r in lidas for p in prefixos if r[2] == servico and _casa(r[0] + r[1], p + rota)
            }
            if rota in fora[servico]:
                if any(chega):
                    achados.append(f"{servico} {rota}: na lista fechada, e a borda encaminha-a")
            elif not all(chega):
                achados.append(f"{servico} {rota}: a borda nao a encaminha, e nao esta na lista")
        achados += [f"{servico} {r}: na lista fechada, e nao existe" for r in sorted(set(fora[servico]) - rotas)]
    achados += [f"{r[0]}{r[1]}: a borda encaminha o que ninguem serve" for r in lidas if r not in usadas and r not in DO_CHATWOOT]
    return achados


class TestBorda(unittest.TestCase):
    def test_le_as_rotas_todas(self):
        self.assertEqual(
            rotas_de(GWY), {"/wa/webhook", "/healthz", "/metrics", "/internal/channels"}
        )
        self.assertGreaterEqual(len(rotas_de(ONBOARDING)), 40)

    def test_a_borda_encaminha_o_que_os_servicos_servem(self):
        self.assertEqual(desacordos(BORDA, FORA_DA_BORDA), [])
        for servico, linhas in FORA_DA_BORDA.items():
            for rota, razao in linhas.items():
                self.assertTrue(razao.strip(), (servico, rota))

    def test_cada_servico_da_pilha_tem_rota_ou_razao(self):
        documento = arvore_yaml.ler(COMPOSE)
        servicos = set(documento.mapa(documento.mapa(documento.raiz)["services"]))
        alvos = {s for _, _, s in regras(BORDA)}
        self.assertEqual(alvos, {"gwy", "onboarding-web", "chatwoot"})
        self.assertEqual(servicos - alvos, set(SERVICOS_FORA_DA_BORDA))

    def test_staging_monta_a_sua_borda_e_prod_a_dela(self):
        self.assertIn("      - ./staging/Caddyfile:/etc/caddy/Caddyfile:ro\n", COMPOSE)
        prod = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")
        self.assertIn("      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro\n", prod)

    def test_canario_da_borda(self):
        casos = (
            (" /ligar ", " ", ["onboarding-web /ligar: a borda nao a encaminha, e nao esta na lista"]),
            (" /entrar ", " /entrar /metrics ", ["onboarding-web /metrics: na lista fechada, e a borda encaminha-a"]),
            (" /entrar ", " /entrar /inventada ", [
                "/onboarding/inventada: a borda encaminha o que ninguem serve",
                "/inventada: a borda encaminha o que ninguem serve",
            ]),
            ("handle /wa/webhook", "handle /webhooks", [
                "gwy /wa/webhook: a borda nao a encaminha, e nao esta na lista",
                "/webhooks: a borda encaminha o que ninguem serve",
            ]),
        )
        for velho, novo, esperado in casos:
            with self.subTest(novo):
                self.assertEqual(BORDA.count(velho), 1)
                self.assertEqual(desacordos(BORDA.replace(velho, novo), FORA_DA_BORDA), esperado)

    def test_canario_sem_cortar_o_prefixo(self):
        """O defeito que este ficheiro fecha: o `/onboarding/*` chega inteiro ao servico."""
        bruta = re.sub(
            r"(?s)\thandle_path /onboarding/\* \{.*?\n\t\}\n",
            "\thandle /onboarding/* {\n\t\treverse_proxy onboarding-web:3003\n\t}\n", BORDA,
        )
        self.assertNotEqual(bruta, BORDA)
        # `handle` nao corta: o padrao passa a casar o prefixo, que ninguem serve.
        achados = desacordos(bruta, FORA_DA_BORDA)
        self.assertIn("onboarding-web /metrics: na lista fechada, e a borda encaminha-a", achados)

    def test_canario_da_lista(self):
        for servico, rota in (("gwy", "/metrics"), ("onboarding-web", "/equipa/casos")):
            sem = {s: {r: x for r, x in ls.items() if (s, r) != (servico, rota)} for s, ls in FORA_DA_BORDA.items()}
            self.assertEqual(
                desacordos(BORDA, sem), [f"{servico} {rota}: a borda nao a encaminha, e nao esta na lista"]
            )
        a_mais = {**FORA_DA_BORDA, "gwy": {**FORA_DA_BORDA["gwy"], "/nao-existe": "x"}}
        self.assertEqual(desacordos(BORDA, a_mais), ["gwy /nao-existe: na lista fechada, e nao existe"])


# ------------------------------------------------------------ o passo da base


class TestPassoDaBase(unittest.TestCase):
    def test_a_ordem(self):
        self.assertEqual(
            list(preparar_staging.PASSOS), ["bootstrap", "alembic", "papel", "chatwoot", "bucket"]
        )

    def test_o_primeiro_que_falha_para_tudo_e_diz_o_que_falta(self):
        nomes = list(preparar_staging.PASSOS)
        for i, mau in enumerate(nomes):
            corridos: list[str] = []

            def passo(nome: str, mau: str = mau, corridos: list[str] = corridos):
                def correr(_pilha):
                    corridos.append(nome)
                    if nome == mau:
                        raise preparar_staging.Falha("saiu com 1")
                    return "feito"
                return correr

            erro = io.StringIO()
            with contextlib.redirect_stderr(erro), contextlib.redirect_stdout(io.StringIO()):
                codigo = preparar_staging.preparar(None, {n: passo(n) for n in nomes})
            with self.subTest(mau):
                self.assertEqual((codigo, corridos), (1, nomes[: i + 1]))
                self.assertIn(f"`{mau}` falhou", erro.getvalue())
                for por_correr in nomes[i + 1:]:
                    self.assertIn(por_correr, erro.getvalue())

    def _pilha(self, texto: str) -> preparar_staging.Pilha:
        pasta = tempfile.TemporaryDirectory(prefix="kam273-")
        self.addCleanup(pasta.cleanup)
        env = Path(pasta.name) / "staging.env"
        env.write_text(texto, encoding="utf-8", newline="\n")
        return preparar_staging.Pilha(env, "ensaio")

    def test_os_valores_vao_pelo_ambiente_e_so_os_que_o_passo_le(self):
        nomes = preparar_staging.DO_BOOTSTRAP
        pilha = self._pilha("".join(f"{n}=valor-{i}\n" for i, n in enumerate(nomes)) + "OUTRA=nao-vai\n")
        with mock.patch("subprocess.run") as correr:
            correr.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            preparar_staging.bootstrap(pilha)
        comando, ambiente = correr.call_args.args[0], correr.call_args.kwargs["env"]
        self.assertEqual([x for x in comando if x.startswith("valor-") or "=valor" in x], [])
        self.assertEqual({n: ambiente[n] for n in nomes}, {n: f"valor-{i}" for i, n in enumerate(nomes)})
        self.assertNotIn("OUTRA", comando)
        self.assertEqual({comando[i + 1] for i, x in enumerate(comando) if x == "-e"} & set(nomes), set(nomes))

    def test_o_bootstrap_leva_as_senhas_todas_e_a_do_litellm(self):
        self.assertLessEqual(set(ligacao.VARIAVEL_DA_SENHA.values()), set(preparar_staging.DO_BOOTSTRAP))
        self.assertIn(preparar_staging.SENHA_DO_LITELLM, preparar_staging.DO_BOOTSTRAP)

    def test_uma_variavel_em_falta_e_uma_falha_antes_do_docker(self):
        pilha = self._pilha("KAMBA_DB_NAME=x\n")
        with mock.patch("subprocess.run") as correr, self.assertRaises(preparar_staging.Falha) as capturado:
            preparar_staging.alembic(pilha)
        correr.assert_not_called()
        self.assertIn("MIGRATOR", str(capturado.exception))


class TestPapelDoChatwoot(unittest.TestCase):
    BOM = {
        "CHATWOOT_DB_USER": "chatwoot_ensaio", "CHATWOOT_DB_PASSWORD": "x", "POSTGRES_USER": "admin",
        "KAMBA_DB_NAME": "kamba_platform",
    }

    def test_a_omissao_da_base(self):
        self.assertEqual(papel_do_chatwoot._ler(self.BOM), ("chatwoot_ensaio", "x", "kamba_chatwoot"))

    def test_recusa_antes_de_ligar(self):
        maus = [
            {"CHATWOOT_DB_USER": ""}, {"CHATWOOT_DB_PASSWORD": ""},
            {"CHATWOOT_DB_USER": "admin"}, {"CHATWOOT_DB_USER": "postgres"}, {"CHATWOOT_DB_USER": "pg_monitor"},
            {"CHATWOOT_DB_USER": 'x"; DROP'}, {"CHATWOOT_DB": "kamba_platform"}, {"CHATWOOT_DB": "kamba_litellm"},
            {"CHATWOOT_DB": "postgres"}, {"CHATWOOT_DB_USER": "kamba_litellm"},
            *({"CHATWOOT_DB_USER": p} for p in ligacao.PAPEIS.values()),
        ]
        for mau in maus:
            with self.subTest(mau), mock.patch.object(ligacao, "ligar") as ligar:
                with self.assertRaises(papel_do_chatwoot.Recusa):
                    papel_do_chatwoot.aplicar({**self.BOM, **mau})
                ligar.assert_not_called()

    def test_reconhece_o_verificador_da_mesma_senha_e_so_o_dela(self):
        guardado = papel_do_chatwoot.bootstrap.verificador_scram("senha-de-ensaio")
        self.assertTrue(papel_do_chatwoot._e_a_mesma(guardado, "senha-de-ensaio"))
        self.assertFalse(papel_do_chatwoot._e_a_mesma(guardado, "outra"))
        for mau in (None, "", "md5abc", guardado.replace("4096", "1024")):
            self.assertFalse(papel_do_chatwoot._e_a_mesma(mau, "senha-de-ensaio"))


if __name__ == "__main__":
    unittest.main()
