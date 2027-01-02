"""O que os servicos de `prod` leem do ambiente, pelas formas que o codigo usa (KAM-293).

O `gwy` e o `agr` tem leitores exactos (`arranque_staging.py`, do KAM-273). Os outros
servicos com imagem construida aqui leem-se por **formas**, por decisao do fundador
de 2026-12-03 (D2, opcao B): a partir do ponto de entrada de cada um, seguindo os
*imports* relativos, este leitor recolhe

    exigir(X), exigir(env, X)            o nome e obrigatorio
    process.env[X], process.env.X        o nome e lido (pode ter omissao)
    env[X], env.X                        idem, num `env` que o codigo recebe
    obrigatorios: [...] / obrigatorios=  cada referencia e um segredo obrigatorio
    o get e o getRing do cofre, com X    cada referencia e um segredo lido
    _exigir(amb, X), amb.get(X)          as mesmas duas, em Python
    os.environ[X], os.getenv(X)          idem

com `X` um literal, uma constante (do ficheiro ou importada de um modulo relativo),
um campo de um objecto constante, ou uma lista constante espalhada (`...X`). Uma
forma de `X` que nao se conhece **levanta** (`ExigenciaPorLer`), a menos que esteja
em `DINAMICOS`, com a razao e o que ela le.

**O limite, dito por extenso:** o que uma biblioteca le de um ambiente que lhe e
passado inteiro (`Identidade.arrancar({ env })`, a configuracao do armazenamento) nao
se ve daqui. As exigencias dessas bibliotecas estao nos ensaios delas, e o compose
da-as por inteiro; este leitor nao as prova.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from compose_prod.tests.arranque_staging import ExigenciaPorLer, constantes_py, segredo
from supply_chain import arvore_yaml

RAIZ = Path(__file__).resolve().parents[3]
PY_CORE = RAIZ / "libs/py-core/src"

#: O ponto de entrada de cada servico de `prod` com imagem construida aqui, menos o
#: `gwy` e o `agr`, que tem leitor exacto. As duas pontes correm o mesmo ficheiro.
ENTRADAS = {
    "worker-canal-entrada": "services/worker-canal/src/entrada.ts",
    "worker-canal-agr-shim": "services/worker-canal/src/agr_shim.ts",
    "worker-canal-publicador": "services/worker-canal/src/publicador.ts",
    "worker-canal-consumidor": "services/worker-canal/src/consumidor.ts",
    "worker-canal-ponte-idx": "services/worker-canal/src/ponte.ts",
    "worker-canal-ponte-agr": "services/worker-canal/src/ponte.ts",
    "worker-canal-hnd": "services/worker-canal/src/hnd_servidor.ts",
    "com": "services/com/src/server.ts",
    "com-pagamentos": "services/com/src/payments/consumidor.ts",
    "com-reembolsos": "services/com/src/payments/consumidor.ts",
    "gwy-canais": "services/gwy/src/canais_servidor.ts",
    "alertas-sms": "services/onboarding-web/src/alertas_sms.ts",
    "pay": "services/pay/src/server.ts",
    "onboarding-web": "services/onboarding-web/src/server.ts",
    "onboarding-lote": "services/onboarding-web/src/lote.ts",
    "onboarding-provisionamento": "services/onboarding-web/src/provisionamento.ts",
    "copia-base": "kamba_core.backup",
    "idx": "kamba_core.idx",
    "offboarding-dados": "kamba_core.offboarding",
    "registo-pg": "kamba_core.registo_pg",
}

#: As expressoes que nao sao uma forma conhecida, por `(ficheiro, expressao)`: a razao
#: e o que leem, a partir do ambiente que o compose da ao servico. Uma expressao nova
#: fora daqui levanta.
#: A funcao recebe o ambiente do servico e um leitor das constantes do ficheiro.
DINAMICOS: dict[tuple[str, str], tuple[str, Callable[[Mapping[str, str], Callable[[str], object]], set[str]]]] = {
    ("services/worker-canal/src/ponte.ts", "configuracao.segredo"): (
        "o segredo que a ponte apresenta e o valor de KAMBA_PONTE_SEGREDO, um por alvo",
        lambda ambiente, _constante: {ambiente.get("KAMBA_PONTE_SEGREDO", "")} - {""},
    ),
    ("services/onboarding-web/src/server.ts", "nome"): (
        "o `montarGuia` le cada valor de `VARIAVEIS_DO_GUIA` num `.map`; sem um deles, o guia nao monta",
        lambda _ambiente, constante: set(dict(constante("VARIAVEIS_DO_GUIA") or {}).values()),
    ),
    ("services/onboarding-web/src/alertas_sms.ts", "destino"): (
        "o telefone de quem opera: um segredo so dele em `prod`, e o primeiro da lista de ensaio em `staging`",
        lambda ambiente, _constante: {
            "sms_alertas_destino" if ambiente.get("KAMBA_AMBIENTE") == "prod" else "sms_destinos_autorizados"
        },
    ),
    # KAM-428. As instancias por loja: nenhum compose as nomeia, e a falta de uma so para essa
    # loja (o `hnd_servidor.ts` recusa a passagem dela, e nao o arranque).
    **{
        ("services/worker-canal/src/hnd_servidor.ts", f"`{ref}/${{{var}}}`"): (
            "o segredo do Chatwoot de cada loja, pedido pelo `tenant_id`", lambda _ambiente, _constante: set(),
        )
        for ref, var in (("chatwoot_bot_secret", "t"), ("chatwoot_bot_token", "tenantId"), ("chatwoot_user_token", "tenantId"))
    },
    ("services/onboarding-web/src/lote/apagamentos.ts", "`chatwoot_user_token/${tenantId}`"): (
        "o mesmo segredo, para apagar o contacto de quem o pediu (KAM-576); a falta dele e a falha desse sitio",
        lambda _ambiente, _constante: set(),
    ),
    ("services/pay/src/server.ts", "ref"): (
        "a chave do facilitador de cada conta, pela `credenciais_ref`; em `prod` nenhuma se pede, com o ProxyPay "
        "desligado", lambda _ambiente, _constante: set(),
    ),
    ("services/pay/src/expiracao.ts", "accountId"): (
        "um `Map` das contas lidas da base, com o nome `segredos`, e nao o cofre", lambda _ambiente, _constante: set(),
    ),
    ("services/pay/src/sandbox_real.ts", "ref"): (
        "a chave da conta de ensaio, so para a corrida contra a *sandbox*", lambda _ambiente, _constante: set(),
    ),
    ("services/com/src/payments/consumidor.ts", "VARIAVEL_DA_BASE_POR_MODO[qual]"): (
        "a cadeia do modo do processo (`VARIAVEL_DA_BASE_POR_MODO` do `arranque.ts`)",
        lambda ambiente, _constante: {
            {"pagamentos": "KAMBA_COM_DB_URL", "reembolsos": "KAMBA_PAY_DB_URL"}.get(ambiente.get("COM_PAGAMENTOS_MODO", ""), "modo por conhecer")
        },
    ),
}


#: O texto de um ficheiro, em vez do disco: e por aqui que os canarios mudam o codigo.
SOBREPOR: dict[Path, str] = {}


def _ler(caminho: Path) -> str:
    return SOBREPOR.get(caminho.resolve(), None) or caminho.read_text(encoding="utf-8")


@dataclass
class Leitura:
    """O que um servico le: os obrigatorios e os opcionais, por nome de variavel."""

    exigidos: set[str] = field(default_factory=set)
    lidos: set[str] = field(default_factory=set)
    #: Os segredos obrigatorios no arranque (ja como `KAMBA_SECRET_...`).
    segredos: set[str] = field(default_factory=set)
    ficheiros: set[str] = field(default_factory=set)

    def todos(self) -> set[str]:
        return self.exigidos | self.lidos | self.segredos


# ------------------------------------------------------------------ TypeScript

_IMPORT = re.compile(r"""(?:import|export)\s[^;]*?\sfrom\s+["'](\.{1,2}/[^"']+)["']""", re.S)
_NOMEADOS = re.compile(
    r"""(?:import|export)\s*(?:type\s*)?\{([^}]*)\}\s*from\s+["']((?:\.{1,2}/|@kamba/core-ts)[^"']*)["']""", re.S
)
_TUDO = re.compile(r"""export\s*\*\s*from\s+["'](\.{1,2}/[^"']+)["']""")
#: Os pacotes do monorepo, so para resolver constantes: o que eles leem do ambiente
#: fica de fora, como diz o cabecalho.
PACOTES = {"@kamba/core-ts": RAIZ / "packages/core-ts/src"}
_CONST_TEXTO = re.compile(r"""(?m)^(?:export\s+)?const\s+([A-Z][A-Z0-9_]*)(?:\s*:\s*[^=\n]+)?\s*=\s*["']([^"'\n]*)["']""")
_CONST_LISTA = re.compile(r"""(?m)^(?:export\s+)?const\s+([A-Z][A-Z0-9_]*)(?:\s*:\s*[^=\n]+)?\s*=\s*\[([^\]]*)\]""")
_CONST_OBJECTO = re.compile(r"""(?m)^(?:export\s+)?const\s+([A-Z][A-Z0-9_]*)(?:\s*:\s*[^=\n]+)?\s*=\s*\{([^{}]*)\}""")
_CAMPO = re.compile(r"""(\w+)\s*:\s*["']([^"']*)["']""")
_EXIGIR = re.compile(r"(?<![\w.])(?<!function )exigir\(([^()]*)\)")
_PROCESS_ENV = re.compile(r"\bprocess\.env(?:\.([A-Za-z_]\w*)|\[([^\]]+)\])")
#: Um `env` ou um `ambiente` com qualquer receptor (`env`, `o.env`, `this.env`, `a.ambiente`).
_ENV = re.compile(r"(?<![\w$])((?:[A-Za-z_$][\w$]*\.)*)(?:env|ambiente)(?:\.([A-Z][A-Z0-9_]*)|\[([^\]]+)\])")
#: O nome de uma variavel por convencao do repositorio, lido de qualquer receptor.
_POR_CONVENCAO = re.compile(r"""[\w$\]\)]\[(VARIAVE(?:L|IS)_\w+(?:\.\w+)?|["']KAMBA_\w+["'])\]""")
#: `const { X } = process.env`: uma leitura que nenhuma das formas ve, e por isso levanta.
_DESESTRUTURAR = re.compile(r"\}\s*=\s*(?:process\.env|(?:[\w$]+\.)*(?:env|ambiente))\b(?!\s*[.\[(])")
#: As cabecas de funcao, para resolver o parametro de um ajudante: nomeadas e anonimas.
_CABECA_NOMEADA = re.compile(
    r"(?:function\s+([\w$]+)\s*(?:<[^>(]*>)?\(([^()]*)\)"
    r"|(?:const|let)\s+([\w$]+)\s*(?::[^=]+)?=\s*(?:async\s*)?\(([^()]*)\)\s*(?::[^=]*?)?=>)"
)
_CABECA_ANONIMA = re.compile(r"\(([^()]*)\)\s*(?::[^=()]*?)?=>|(?<![\w$.])([a-z_$][\w$]*)\s*=>")
_PEDIDO = re.compile(r"\b(?:secrets|segredos|cofre)\.(?:get|getRing)\(([^()]*)\)")
_OBRIGATORIOS = re.compile(r"\bobrigatorios\s*:")


def _resolver_ts(caminho: Path, base: Path) -> Path | None:
    texto = base.as_posix()
    for pacote, pasta in PACOTES.items():
        if texto == pacote or texto.startswith(pacote + "/"):
            alvo = (pasta / texto[len(pacote) :].lstrip("/")).resolve()
            break
    else:
        alvo = (caminho.parent / base).resolve()
    for candidato in (alvo, alvo.with_suffix(".ts"), alvo / "index.ts"):
        if candidato.suffix == ".js":
            candidato = candidato.with_suffix(".ts")
        if candidato.is_file() and candidato.suffix == ".ts":
            return candidato
    return None


def _parametros(texto: str) -> list[set[str]]:
    """Os nomes de cada parametro de primeiro nivel, um conjunto por posicao.

    Um parametro desestruturado (`[chave, nome]`) e uma posicao com varios nomes. O
    tipo (`: Record<string, string>`) e a omissao (`= 1`) ficam de fora.
    """
    posicoes: list[set[str]] = []
    for parte in _de_primeiro_nivel(texto):
        parte = parte.strip()
        if parte[:1] in "[{":
            fecho = {"[": "]", "{": "}"}[parte[0]]
            posicoes.append(set(re.findall(r"[A-Za-z_$][\w$]*", parte[: parte.find(fecho) + 1])))
        else:
            nome = re.match(r"(?:\.\.\.)?([A-Za-z_$][\w$]*)", parte)
            posicoes.append({nome[1]} if nome else set())
    return posicoes


def _de_primeiro_nivel(texto: str, angulos: bool = True) -> list[str]:
    """Partes separadas por virgulas de nivel zero. `angulos`: os `<>` de um tipo contam
    como nivel (numa lista de parametros, e nao nos argumentos, onde `=>` e `>` aparecem)."""
    abre, fecha = ("([{<", ")]}>") if angulos else ("([{", ")]}")
    partes, nivel, atual = [], 0, ""
    for c in texto:
        nivel += 1 if c in abre else -1 if c in fecha else 0
        if c == "," and nivel == 0:
            partes.append(atual)
            atual = ""
        else:
            atual += c
    return [p for p in (*partes, atual) if p.strip()]


def _argumentos(codigo: str, inicio: int) -> list[str] | None:
    """Os argumentos de uma chamada cujo `(` acaba em `inicio`, ou `None` se nao fechar."""
    nivel, fim = 1, inicio
    while nivel and fim < len(codigo):
        nivel += {"(": 1, ")": -1}.get(codigo[fim], 0)
        fim += 1
    return None if nivel else _de_primeiro_nivel(codigo[inicio : fim - 1], angulos=False)


class _ModuloTs:
    def __init__(self, caminho: Path) -> None:
        self.caminho = caminho
        self.texto = _ler(caminho)
        sem_comentarios = re.sub(r"/\*.*?\*/", "", self.texto, flags=re.S)
        self.codigo = re.sub(r"(?m)^\s*//.*$", "", sem_comentarios)
        self.textos = dict(_CONST_TEXTO.findall(self.codigo))
        self.listas = {n: c for n, c in _CONST_LISTA.findall(self.codigo)}
        self.objectos = {n: dict(_CAMPO.findall(c)) for n, c in _CONST_OBJECTO.findall(self.codigo)}
        #: nome local -> (modulo, nome la)
        self.importados: dict[str, tuple[Path, str]] = {}
        for nomes, de in _NOMEADOS.findall(self.codigo):
            alvo = _resolver_ts(caminho, Path(de))
            if alvo is None:
                continue
            for parte in re.sub(r"//[^\n]*", "", nomes).split(","):
                parte = parte.strip().removeprefix("type ").strip()
                if parte:
                    la, _, aqui = parte.partition(" as ")
                    self.importados[(aqui or la).strip()] = (alvo, la.strip())
        self.todos = [a for de in _TUDO.findall(self.codigo) if (a := _resolver_ts(caminho, Path(de))) is not None]


class _LeitorTs:
    def __init__(self, entrada: Path, ambiente: Mapping[str, str]) -> None:
        self.ambiente = ambiente
        self.raiz_do_servico = entrada.parent
        self.modulos: dict[Path, _ModuloTs] = {}
        fila = [entrada]
        while fila:
            atual = fila.pop()
            if atual in self.modulos:
                continue
            modulo = self.modulos[atual] = _ModuloTs(atual)
            for de in _IMPORT.findall(modulo.codigo):
                alvo = _resolver_ts(atual, Path(de))
                if alvo is not None and self.raiz_do_servico in alvo.parents:
                    fila.append(alvo)

    def _modulo(self, caminho: Path) -> _ModuloTs:
        if caminho not in self.modulos:
            self.modulos[caminho] = _ModuloTs(caminho)
        return self.modulos[caminho]

    def constante(self, modulo: _ModuloTs, nome: str, visto: int = 0) -> str | list[str] | dict[str, str] | None:
        if visto > 8:
            return None
        if nome in modulo.textos:
            return modulo.textos[nome]
        if nome in modulo.objectos:
            return modulo.objectos[nome]
        if nome in modulo.listas:
            valores: list[str] = []
            for parte in modulo.listas[nome].split(","):
                parte = parte.strip().removeprefix("...")
                if not parte:
                    continue
                literal = re.fullmatch(r"""["']([^"']*)["']""", parte)
                if literal:
                    valores.append(literal[1])
                    continue
                dentro = self.constante(modulo, parte, visto + 1)
                if isinstance(dentro, str):
                    valores.append(dentro)
                elif isinstance(dentro, list):
                    valores.extend(dentro)
                else:
                    return None
            return valores
        if nome in modulo.importados:
            de, la = modulo.importados[nome]
            return self.constante(self._modulo(de), la, visto + 1)
        for de in modulo.todos:
            valor = self.constante(self._modulo(de), nome, visto + 1)
            if valor is not None:
                return valor
        return None

    def nomes(self, modulo: _ModuloTs, expressao: str) -> set[str]:
        """Os valores de texto de uma expressao, ou levanta."""
        expressao = expressao.strip().removeprefix("...").strip()
        literal = re.fullmatch(r"""["']([^"']+)["']""", expressao)
        if literal:
            return {literal[1]}
        campo = re.fullmatch(r"([A-Z][A-Z0-9_]*)\.(\w+)", expressao)
        nome = campo[1] if campo else expressao
        valor = self.constante(modulo, nome) if re.fullmatch(r"[A-Z][A-Z0-9_]*", nome) else None
        if campo and isinstance(valor, dict) and campo[2] in valor:
            return {valor[campo[2]]}
        if not campo and isinstance(valor, str):
            return {valor}
        if not campo and isinstance(valor, list):
            return set(valor)
        chave = (modulo.caminho.relative_to(RAIZ).as_posix(), expressao)
        if chave in DINAMICOS:
            return DINAMICOS[chave][1](self.ambiente, lambda n: self.constante(modulo, n))
        raise ExigenciaPorLer(f"{chave[0]}: forma por ler, `{expressao}`")

    def resolver(self, modulo: _ModuloTs, expressao: str, onde: int) -> set[str]:
        """Como `nomes`, e um parametro de um ajudante pelos argumentos com que o chamam.

        O parametro e o da cabeca de funcao mais proxima antes de `onde` que o declara.
        Numa funcao nomeada, resolve-se pelos sitios onde o servico a chama; numa
        anonima (`.map(([k, nome]) => ...)`) so pelos `DINAMICOS`, e senao levanta.
        """
        try:
            return self.nomes(modulo, expressao)
        except ExigenciaPorLer:
            if not re.fullmatch(r"[a-z_$][\w$]*", expressao.strip()):
                raise
        parametro = expressao.strip()
        codigo = modulo.codigo[:onde]
        candidatas: list[tuple[int, str | None, list[set[str]]]] = []
        for c in _CABECA_NOMEADA.finditer(codigo):
            candidatas.append((c.start(), c[1] or c[3], _parametros(c[2] if c[1] else c[4])))
        for c in _CABECA_ANONIMA.finditer(codigo):
            candidatas.append((c.start(), None, _parametros(c[1] if c[1] is not None else c[2])))
        dona = max((c for c in candidatas if any(parametro in p for p in c[2])), default=None, key=lambda c: c[0])
        chave = (modulo.caminho.relative_to(RAIZ).as_posix(), parametro)
        if dona is None or dona[1] is None:
            if chave in DINAMICOS:
                return DINAMICOS[chave][1](self.ambiente, lambda n: self.constante(modulo, n))
            raise ExigenciaPorLer(f"{chave[0]}: forma por ler, `{parametro}` (sem funcao nomeada que o declare)")
        nome, posicao = dona[1], next(i for i, p in enumerate(dona[2]) if parametro in p)
        valores: set[str] = set()
        chamadas = 0
        for outro in [m for m in self.modulos.values() if self.raiz_do_servico in m.caminho.parents]:
            for chamada in re.finditer(rf"(?<![\w$.])(?<!function ){re.escape(nome)}\s*\(", outro.codigo):
                argumentos = _argumentos(outro.codigo, chamada.end())
                if argumentos is None or any(":" in a for a in argumentos):
                    continue  # a propria assinatura
                if posicao >= len(argumentos):
                    raise ExigenciaPorLer(f"{chave[0]}: `{nome}` chamada sem o argumento `{parametro}`")
                chamadas += 1
                valores |= self.nomes(outro, argumentos[posicao])
        if not chamadas:
            raise ExigenciaPorLer(f"{chave[0]}: `{nome}` recebe `{parametro}` e ninguem a chama no servico")
        return valores

    def obrigatorios(self, modulo: _ModuloTs) -> set[str]:
        refs: set[str] = set()
        for achado in _OBRIGATORIOS.finditer(modulo.codigo):
            # O valor ate a virgula, ou a chaveta, do mesmo nivel: uma lista, ou um ternario.
            nivel, fim = 0, achado.end()
            while nivel > 0 or modulo.codigo[fim] not in ",})":
                nivel += {"[": 1, "(": 1, "{": 1, "]": -1, ")": -1, "}": -1}.get(modulo.codigo[fim], 0)
                fim += 1
            corpo = modulo.codigo[achado.end() : fim]
            # Um literal comparado (`ambiente === "dev"`) e uma condicao, e nao uma referencia.
            corpo = re.sub(r"""[!=]==\s*["'][^"']*["']""", "", corpo)
            corpo = re.sub(r"""["'][^"']*["']\s*[!=]==""", "", corpo)
            # A condicao de um ternario (`TROCA_MONTA ? [...] : []`) nao e uma referencia.
            corpo = re.sub(r"[\w.]+\s*\?(?![?.])", "", corpo)
            for token in re.findall(r"""\.\.\.\s*[\w.]+|["'][^"']+["']|\b[A-Za-z_][\w.]*""", corpo):
                token = token.removeprefix("...").strip()
                if re.fullmatch(r"[a-z_]\w*", token) or token in ("null", "undefined", "true", "false"):
                    continue
                refs |= self.nomes(modulo, token)
        return refs

    def ler(self) -> Leitura:
        leitura = Leitura()
        # Os do servico, e so esses: resolver uma constante pode carregar um modulo de um pacote.
        for modulo in [m for m in self.modulos.values() if self.raiz_do_servico in m.caminho.parents]:
            leitura.ficheiros.add(modulo.caminho.relative_to(RAIZ).as_posix())
            codigo = modulo.codigo
            if _DESESTRUTURAR.search(codigo):
                raise ExigenciaPorLer(f"{modulo.caminho.relative_to(RAIZ).as_posix()}: o ambiente desestruturado")
            for achado in _EXIGIR.finditer(codigo):
                if ":" in achado[1]:
                    continue  # a assinatura `exigir(nome: string)`
                leitura.exigidos |= self.resolver(modulo, achado[1].split(",")[-1], achado.start())
            for achado in _PROCESS_ENV.finditer(codigo):
                if achado[1]:
                    leitura.lidos.add(achado[1])
                else:
                    leitura.lidos |= self.resolver(modulo, achado[2], achado.start())
            for achado in _ENV.finditer(codigo):
                if achado[1].endswith("process."):
                    continue  # o `process.env`, lido acima
                if achado[2]:
                    leitura.lidos.add(achado[2])
                else:
                    leitura.lidos |= self.resolver(modulo, achado[3], achado.start())
            for achado in _POR_CONVENCAO.finditer(codigo):
                leitura.lidos |= self.resolver(modulo, achado[1], achado.start())
            for argumento in _PEDIDO.findall(codigo):
                leitura.lidos |= {segredo(r) for r in self.nomes(modulo, argumento)}
            leitura.segredos |= {segredo(r) for r in self.obrigatorios(modulo)}
        return leitura


# ---------------------------------------------------------------------- Python

#: O ultimo nome de um receptor do ambiente: `ambiente`, `self.ambiente`, `os.environ`.
_RECEPTORES_PY = {"ambiente", "env", "environ", "fonte"}


def _receptor(no: ast.AST) -> bool:
    return ast.unparse(no).split(".")[-1] in _RECEPTORES_PY


def _por_convencao(no: ast.AST) -> bool:
    """O nome de uma variavel pela convencao do repositorio, seja qual for o receptor."""
    if isinstance(no, ast.Name):
        return no.id.startswith(("VAR_", "VARIAVEL"))
    return isinstance(no, ast.Constant) and isinstance(no.value, str) and no.value.startswith("KAMBA_")


class _LeitorPy:
    def __init__(self, pacote: str, ambiente: Mapping[str, str]) -> None:
        self.pasta = PY_CORE.joinpath(*pacote.split("."))
        self.ambiente = ambiente

    def _constantes(self) -> dict[str, object]:
        valores: dict[str, object] = {}
        for f in sorted(self.pasta.glob("*.py")):
            for nome, valor in constantes_py(f).items():
                valores.setdefault(nome, valor)
        return valores

    def _resolver(self, no: ast.AST, constantes: dict[str, object], lacos: dict[str, set[str]], onde: str) -> set[str]:
        if isinstance(no, ast.Constant) and isinstance(no.value, str):
            return {no.value}
        if isinstance(no, ast.Starred):
            return self._resolver(no.value, constantes, lacos, onde)
        if isinstance(no, ast.Name):
            if no.id in lacos:
                return lacos[no.id]
            valor = constantes.get(no.id)
            if isinstance(valor, str):
                return {valor}
            if isinstance(valor, tuple | list | set | frozenset) and all(isinstance(v, str) for v in valor):
                return set(valor)
        if isinstance(no, ast.Call) and ast.unparse(no.func) in ("list", "tuple") and len(no.args) == 1:
            return self._resolver(no.args[0], constantes, lacos, onde)
        if isinstance(no, ast.Tuple | ast.List | ast.Set):
            return set().union(*(self._resolver(e, constantes, lacos, onde) for e in no.elts)) if no.elts else set()
        chave = (onde, ast.unparse(no))
        if chave in DINAMICOS:
            return DINAMICOS[chave][1](self.ambiente, constantes.get)
        raise ExigenciaPorLer(f"{onde}: forma por ler, `{ast.unparse(no)}`")

    def ler(self) -> Leitura:
        leitura = Leitura()
        constantes = self._constantes()
        # As tuplas de constantes (`(*A, B)`) resolvem-se pelo AST, que o `literal_eval` nao le.
        for f in sorted(self.pasta.glob("*.py")):
            for no in ast.parse(_ler(f)).body:
                if isinstance(no, ast.Assign | ast.AnnAssign) and isinstance(no.value, ast.Tuple):
                    alvo = no.targets[0] if isinstance(no, ast.Assign) else no.target
                    if isinstance(alvo, ast.Name) and alvo.id not in constantes:
                        try:
                            constantes[alvo.id] = tuple(
                                self._resolver(no.value, constantes, {}, f.name)
                            )
                        except ExigenciaPorLer:
                            pass
        arvores = {f: ast.parse(_ler(f)) for f in sorted(self.pasta.glob("*.py"))}
        chamadas = [no for a in arvores.values() for no in ast.walk(a) if isinstance(no, ast.Call)]

        def parametros(funcao: ast.FunctionDef) -> dict[str, set[str]]:
            """O parametro de uma funcao do pacote, pelos argumentos com que o pacote a chama."""
            nomes = [a.arg for a in (*funcao.args.posonlyargs, *funcao.args.args)]
            valores: dict[str, set[str]] = {}
            for chamada in chamadas:
                alvo = chamada.func.attr if isinstance(chamada.func, ast.Attribute) else ast.unparse(chamada.func)
                if alvo != funcao.name:
                    continue
                pares = [*zip(nomes, chamada.args), *((k.arg, k.value) for k in chamada.keywords)]
                for nome, valor in pares:
                    try:
                        valores.setdefault(nome, set()).update(self._resolver(valor, constantes, {}, ""))
                    except ExigenciaPorLer:
                        pass
            return valores

        for f, arvore in arvores.items():
            onde = f.relative_to(RAIZ).as_posix()
            leitura.ficheiros.add(onde)
            #: no -> as variaveis dos lacos `for x in (A, B)` que o contem.
            lacos: dict[int, dict[str, set[str]]] = {}
            for laco in ast.walk(arvore):
                if isinstance(laco, ast.For) and isinstance(laco.target, ast.Name):
                    try:
                        valores = self._resolver(laco.iter, constantes, {}, onde)
                    except ExigenciaPorLer:
                        continue
                    for dentro in ast.walk(laco):
                        lacos[id(dentro)] = {**lacos.get(id(dentro), {}), laco.target.id: valores}
            #: no -> os parametros resolvidos da funcao mais interior que o contem.
            escopo: dict[int, dict[str, set[str]]] = {}
            for funcao in ast.walk(arvore):
                if isinstance(funcao, ast.FunctionDef | ast.AsyncFunctionDef):
                    # Uma funcao dentro de outra ve os parametros da de fora (o `ast.walk`
                    # visita a de fora primeiro).
                    dela = {**escopo.get(id(funcao), {}), **parametros(funcao)}
                    for dentro in ast.walk(funcao):
                        escopo[id(dentro)] = dela
            for no in ast.walk(arvore):
                lacos_aqui = {**escopo.get(id(no), {}), **lacos.get(id(no), {})}
                if isinstance(no, ast.Subscript) and (_receptor(no.value) or _por_convencao(no.slice)):
                    leitura.lidos |= self._resolver(no.slice, constantes, lacos_aqui, onde)
                if not isinstance(no, ast.Call):
                    continue
                funcao = ast.unparse(no.func)
                if funcao in ("exigir", "_exigir") and no.args:
                    leitura.exigidos |= self._resolver(no.args[-1], constantes, lacos_aqui, onde)
                elif funcao in ("os.getenv", "getenv") or (
                    isinstance(no.func, ast.Attribute) and no.func.attr in ("get", "setdefault", "pop") and no.args
                    and (_receptor(no.func.value) or _por_convencao(no.args[0]))
                ):
                    leitura.lidos |= self._resolver(no.args[0], constantes, lacos_aqui, onde)
                for k in no.keywords:
                    if k.arg == "obrigatorios":
                        refs = self._resolver(k.value, constantes, lacos_aqui, onde)
                        leitura.segredos |= {segredo(r) for r in refs}
        return leitura


def ler(servico: str, ambiente: Mapping[str, str] | None = None) -> Leitura:
    """O que o servico le. `ambiente` e o que o compose lhe da (para os `DINAMICOS`)."""
    entrada = ENTRADAS[servico]
    if entrada.endswith(".ts"):
        return _LeitorTs(RAIZ / entrada, ambiente or {}).ler()
    return _LeitorPy(entrada, ambiente or {}).ler()


# ----------------------------------------------------------------- a comparacao

#: O que o codigo le e o compose de `prod` nao da, ou da com omissao: a lista fechada
#: do criterio 3, replicada no bloco do KAM-293. `(razao, credor)`; credor `None` e
#: «assim por desenho», e nao um defeito. Uma entrada que deixe de ser achado avermelha.
LISTA_FECHADA: dict[tuple[str, str], tuple[str, str | None]] = {
    ("worker-canal-consumidor", "KAMBA_META_GRAPH_BASE"): (
        "so existe em `dev`; fora dele o consumidor recusa-a", None,
    ),
    ("worker-canal-entrada", "KAMBA_META_GRAPH_BASE"): (
        "so existe em `dev`, para o aviso ir ao Graph falso (KAM-346); fora dele a entrada recusa-a", None,
    ),
    ("onboarding-web", "KAMBA_SECRET_GWY_CANAIS_TOKEN"): (
        "so se exige com a pagina de ligar o numero, e `prod` tem-na desligada (KAM-592)", "KAM-102",
    ),
    ("com", "COM_DELIVERY_ENABLED"): ("bandeira: so «1» a liga, e esta desligada no Piloto", None),
    ("com", "COM_RESERVA_NA_CRIACAO"): ("bandeira do KAM-279: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_STOCK_DO_DONO"): ("bandeira do KAM-390: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_STOCK_DO_DONO"): ("bandeira do KAM-390: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_CODIGO_DE_BARRAS"): ("bandeira do KAM-385: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_CODIGO_DE_BARRAS"): ("bandeira do KAM-385: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_ZONAS_DE_ENTREGA"): ("bandeira do KAM-396: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_ZONAS_DE_ENTREGA"): ("bandeira do KAM-396: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_MORADA_DE_ENTREGA"): ("bandeira do KAM-395: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_MORADA_DE_ENTREGA"): ("bandeira do KAM-395: so «1» a liga, e `prod` nao a liga", None),
    ("worker-canal-entrada", "COM_MORADA_DE_ENTREGA"): (
        "bandeira do KAM-395: so «1» a liga, e `prod` nao a liga", None,
    ),
    ("worker-canal-entrada", "KAMBA_IMAGEM_DO_CLIENTE"): (
        "bandeira do KAM-384: so «ligada» a liga, e `prod` nao a liga", None,
    ),
    ("worker-canal-entrada", "KAMBA_CONTINUAR_ESCRITO"): (
        "interruptor do KAM-635: so «ligada» o liga, e `prod` nao o liga antes do parecer", None,
    ),
    ("worker-canal-entrada", "KAMBA_AVISOS_DA_META"): (
        "interruptor do KAM-441: so «ligada» o liga, e `prod` nao o liga", None,
    ),
    ("com", "COM_FICHA_DO_PRODUTO"): ("bandeira do KAM-388: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_FICHA_DO_PRODUTO"): ("bandeira do KAM-388: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_PONTOS_DE_LEVANTAMENTO"): ("bandeira do KAM-397: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_PONTOS_DE_LEVANTAMENTO"): ("bandeira do KAM-397: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_PONTOS_DE_STOCK"): ("bandeira do KAM-391: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_PONTOS_DE_STOCK"): ("bandeira do KAM-391: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_VARIANTES"): ("bandeira do KAM-389: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_VARIANTES"): ("bandeira do KAM-389: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_PREPARACAO"): ("bandeira do KAM-406: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_PREPARACAO"): ("bandeira do KAM-406: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_APROVACAO_DO_DONO"): ("bandeira do KAM-432: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_APROVACAO_DO_DONO"): ("bandeira do KAM-432: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_CANCELAMENTO"): ("bandeira do KAM-399: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_CANCELAMENTO"): ("bandeira do KAM-399: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_SAIDA_E_ENTREGA"): ("bandeira do KAM-408: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_PERGUNTA_SE_RECEBEU"): ("bandeira do KAM-675: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_SAIDA_E_ENTREGA"): ("bandeira do KAM-408: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "KAMBA_CODIGO_POR_EMAIL"): (
        "interruptor do KAM-580: so «ligada» o liga, e `prod` recusa arrancar com ele ligado",
        None,
    ),
    ("onboarding-web", "KAMBA_SAIDA_DA_LOJA"): ("interruptor do KAM-098: so «ligada» o liga, e `prod` nao o liga", None),
    ("onboarding-web", "KAMBA_AVISOS_AO_DONO"): (
        "interruptor do KAM-434: so «ligada» o liga, e `prod` nao o liga",
        None,
    ),
    ("com", "COM_PAINEL_DE_GESTAO"): ("bandeira do KAM-411: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_PAINEL_DE_GESTAO"): ("bandeira do KAM-411: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_PAINEL_DO_DIA"): ("bandeira do KAM-410: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "KAMBA_SUGESTOES"): ("interruptor do KAM-413: so «ligada» o liga, e `prod` nao o liga", None),
    ("onboarding-web", "COM_PAINEL_DO_DIA"): ("bandeira do KAM-410: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "KAMBA_CONFIRMAR_NO_PAINEL"): (
        "interruptor do KAM-410: so «ligada» o liga, e `prod` nao o liga",
        None,
    ),
    ("onboarding-web", "KAMBA_FOTO_DO_PRODUTO"): ("interruptor do KAM-362: so «ligada» o liga, e `prod` nao o liga", None),
    ("com", "COM_MEIOS_DE_PAGAMENTO"): ("lista do KAM-400: vazia por omissao, e `prod` nao a da", None),
    ("com", "COM_SEGUNDA_PESSOA"): ("bandeira do KAM-433: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_SEGUNDA_PESSOA"): ("bandeira do KAM-433: so «1» a liga, e `prod` nao a liga", None),
    ("com", "COM_REEMBOLSOS_DO_DONO"): ("bandeira do KAM-404: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-web", "COM_REEMBOLSOS_DO_DONO"): ("bandeira do KAM-404: so «1» a liga, e `prod` nao a liga", None),
    **{
        (servico, variavel): ("interruptor do KAM-393: so «ligada» o liga, e `prod` nao o liga", None)
        for servico, variavel in (
            ("com", "KAMBA_CARRINHO_GUARDADO"),
            ("com", "KAMBA_LEMBRETE_DO_CARRINHO"),
            ("onboarding-web", "KAMBA_CARRINHO_GUARDADO"),
            ("onboarding-web", "KAMBA_LEMBRETE_DO_CARRINHO"),
        )
    },
    **{
        (servico, "KAMBA_IDENTIFICACAO_DO_CLIENTE"): (
            "interruptor do KAM-394: so «ligada» o liga, e `prod` nao o liga", None,
        )
        for servico in ("com", "onboarding-web")
    },
    **{
        (servico, "KAMBA_COPIA_DOS_DADOS"): (
            "interruptor do KAM-576: so «ligada» o liga, e `prod` nao o liga", None,
        )
        for servico in ("onboarding-web", "onboarding-lote")
    },
    **{
        (servico, "KAMBA_REVISAO_DA_ENCOMENDA"): (
            "interruptor do KAM-398: so «ligada» o liga, e `prod` nao o liga", None,
        )
        for servico in ("com", "onboarding-web")
    },
    **{
        (servico, "KAMBA_COMPROVATIVO_DE_TRANSFERENCIA"): (
            "interruptor do KAM-402: so «ligada» o liga, e `prod` nao o liga", None,
        )
        for servico in ("worker-canal-entrada", "onboarding-web", "onboarding-lote")
    },
    **{
        (servico, "KAMBA_INDICADORES"): ("interruptor do KAM-412: so «ligada» o liga, e `prod` nao o liga", None)
        for servico in ("com", "onboarding-web")
    },
    # KAM-531: os dois lem o mesmo modulo; o `onboarding-web` so usa a bandeira e o parecer.
    **{
        (servico, variavel): ("so se le com a `KAMBA_DOCUMENTOS_DA_LOJA` do KAM-531 ligada, e `prod` nao a liga", None)
        for servico in ("onboarding-web", "onboarding-lote")
        for variavel in (
            "KAMBA_DOCUMENTOS_DA_LOJA", "KAMBA_DOCUMENTOS_PARECER", "KAMBA_DOCUMENTOS_DIAS_DE_GUARDA",
            "KAMBA_CONVERSOR_URL", "KAMBA_ANTIVIRUS", "KAMBA_ONBOARDING_WEB_URL",
        )
    },
    ("onboarding-lote", "KAMBA_SECRET_KEK_DOCUMENTOS_DA_LOJA"): (
        "so se le com a `KAMBA_DOCUMENTOS_DA_LOJA` do KAM-531 ligada, e `prod` nao a liga", None,
    ),
    ("onboarding-web", "KAMBA_CONTRATOS_DA_LOJA"): ("interruptor do KAM-444: so «ligada» o liga, e `prod` nao o liga", None),
    ("onboarding-lote", "KAMBA_TEMPLATES_DA_LOJA"): (
        "interruptor do KAM-550: so «ligada» o liga. Pede analises a Meta em nome de cada loja, e e o fundador que o liga", None,
    ),
    ("onboarding-lote", "KAMBA_TEMPLATES_DOS_AVISOS"): (
        "interruptor do KAM-553: so «ligada» o liga, com a `KAMBA_TEMPLATES_DA_LOJA`. E o fundador que o liga", None,
    ),
    ("com", "KAMBA_LEMBRETES"): ("interruptor do KAM-438: le-o o *job* `lembretes`, e nao o servico", None),
    ("onboarding-web", "KAMBA_LEMBRETES"): (
        "interruptor do KAM-438: so «ligada» o liga; espera pela vertical de Servicos (KAM-435)", None,
    ),
    ("com", "KAMBA_SECRET_KEK_CONTACT_DEK"): (
        "obrigatoria so com a `KAMBA_COM_IDENTITY_DB_URL`, que e opcional (KAM-206)", None,
    ),
    ("onboarding-web", "PAINEL_PRECO_MAXIMO_KZ"): ("tem omissao no codigo", None),
    ("onboarding-web", "KAMBA_AGR_URL"): (
        "a conversa do dono com o Assistente (KAM-223) nao esta ligada em `prod`", "por decidir",
    ),
    ("onboarding-web", "KAMBA_SECRET_AGR_PAINEL_TOKEN"): (
        "idem: a credencial do painel no AGR so se exige com a conversa ligada", "por decidir",
    ),
    ("onboarding-web", "ONBOARDING_IDENTITY_DB_URL"): (
        "a troca do numero do dono (KAM-217) nao esta ligada em `prod`", "por decidir",
    ),
    ("onboarding-web", "KAMBA_SECRET_PEPPER_CONTACT_HMAC"): (
        "idem: so se exige com a troca ligada", "por decidir",
    ),
    ("onboarding-web", "KAMBA_SECRET_KEK_CONTACT_DEK"): ("idem: so se exige com a troca ligada", "por decidir"),
    ("onboarding-lote", "COM_SEGUNDA_PESSOA"): ("bandeira do KAM-433: so «1» a liga, e `prod` nao a liga", None),
    ("onboarding-lote", "KAMBA_LIMITE_POR_ENTREGAR"): (
        "interruptor do KAM-676: so «ligada» o liga, e `prod` nao o liga", None,
    ),
    ("onboarding-lote", "KAMBA_COFRE_SEM_DONO"): (
        "sem ela a volta so conta; `prod` recusa a revogacao (KAM-514)", None,
    ),
    ("onboarding-lote", "KAMBA_ABANDONO_DOS_REGISTOS"): (
        "interruptor do KAM-537: so «ligado» o liga, e nenhum ambiente a liga", None,
    ),
    ("onboarding-lote", "KAMBA_CORRELACAO_ENTRE_TENANTS"): (
        "interruptor desligado por omissao, e trancado em `prod` (KAM-208)", None,
    ),
    ("onboarding-lote", "ONBOARDING_LOTE_AMOSTRAGEM_DESDE"): ("opcional: vazia, nao ha amostragem", None),
    ("com-pagamentos", "KAMBA_REEMBOLSOS"): ("o interruptor do KAM-592 e do modo `reembolsos`, e este e o outro", None),
    **{
        ("onboarding-lote", nome): ("tem omissao no codigo", None)
        for nome in ("LOTE_INTERVALO_MS", "LOTE_TRUST_INTERVALO_MS", "LOTE_OFFBOARDING_INTERVALO_MS")
    },
    ("worker-canal-hnd", "KAMBA_META_GRAPH_BASE"): ("so existe em `dev`; fora dele o HND recusa-a", None),
    ("worker-canal-hnd", "KAMBA_TEXTOS_DA_PAUSA"): (
        "os textos da pausa (KAM-353), ligados so em `staging`; sem ela ficam os anteriores", "KAM-353",
    ),
    ("pay", "KAMBA_PAY_PROXYPAY_BASE"): ("so se exige com o ProxyPay ligado, e `prod` nao o liga (KAM-428)", None),
    ("pay", "KAMBA_PAY_CONFORMIDADE"): ("idem: vazia, nenhum adaptador activa", None),
    ("pay", "KAMBA_NUMERARIO"): ("interruptor do KAM-401: so «ligada» o liga, e `prod` nao o liga", None),
    ("pay", "KAMBA_PAGAMENTOS_INCOMPLETOS"): (
        "interruptor do KAM-403: so «ligada» o liga, e `prod` nao o liga", None,
    ),
    ("pay", "KAMBA_PAY_BILLING_DB_URL"): (
        "so se exige com a `KAMBA_MENSALIDADE` ligada, e `prod` nao a liga (KAM-534)", None,
    ),
    **{
        ("pay", nome): ("a comissao, desligada por omissao: ligada sem parecer (D8) recusa arrancar (KAM-059)", None)
        for nome in ("KAMBA_COMMISSION_ENABLED", "KAMBA_COMMISSION_TENANTS", "KAMBA_COMMISSION_PARECER_REF")
    },
    **{
        ("copia-base", nome): (
            "sem destino o processo arranca e nao copia nada, e com destino e sem ela recusa arrancar (KAM-575)", "KAM-105",
        )
        for nome in (
            "KAMBA_COPIA_BUCKET", "KAMBA_COPIA_REGIAO", "KAMBA_SECRET_BACKUP_REPO_CIFRA_PASSPHRASE",
            "KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__escrita",
        )
    },
    ("copia-base", "KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__leitura"): ("so no restauro noutro servidor (RB-K08)", None),
    ("copia-base", "KAMBA_DATA_CLASS"): ("em `prod` nao se le: tudo e tratado como dados reais", None),
    ("idx", "KAMBA_IDX_REINDEX_INTERVALO_S"): ("tem omissao no codigo (60 s)", None),
    ("idx", "KAMBA_IDX_REINDEX_LOTE"): ("tem omissao no codigo", None),
    ("idx", "KAMBA_FILTROS_DA_PESQUISA"): ("interruptor do KAM-386: so «ligada» o liga, e `prod` nao o liga", None),
    ("offboarding-dados", "KAMBA_OFFBOARDING_INTERVALO_S"): ("tem omissao no codigo", None),
}


def blocos(compose: str, servico: str) -> tuple[dict[str, str], dict[str, str]]:
    """O `environment:` e o `x-segredos:` de um servico, com o texto de cada valor."""
    documento = arvore_yaml.ler(compose)
    no = documento.mapa(documento.mapa(documento.raiz)["services"])[servico]
    chaves = documento.mapa(no)
    return tuple(  # type: ignore[return-value]
        {n: v.texto() for n, v in documento.mapa(chaves[b]).items()} if b in chaves else {}
        for b in ("environment", "x-segredos")
    )


def construidos_aqui(compose: str) -> set[str]:
    documento = arvore_yaml.ler(compose)
    servicos = documento.mapa(documento.mapa(documento.raiz)["services"])
    return {n for n, no in servicos.items() if "build" in documento.mapa(no)}


def _obrigatoria(valor: str) -> bool:
    """Um valor que existe e nao cai para uma omissao: literal, ou `${X:?...}`."""
    return valor.strip() != "" and re.search(r"\$\{\w+(?!\w|:\?)", valor) is None


def faltas(compose: str, servico: str, exigidos: set[str], lidos: set[str], segredos: set[str]) -> list[str]:
    """O que o compose de `prod` nao da ao servico, por nome e motivo.

    `exigidos` e `segredos` tem de estar la sem omissao; um segredo (`KAMBA_SECRET_`)
    ou um valor que leve um so pode estar no `x-segredos:` (ADR-L002 §1, KAM-260).
    `lidos` so tem de estar la.
    """
    ambiente, ficheiro = blocos(compose, servico)
    dado = {**ambiente, **ficheiro}
    achados = []
    for nome in sorted(exigidos | lidos | segredos):
        if nome not in dado:
            achados.append(f"{nome}: em falta")
            continue
        if nome in exigidos | segredos and not _obrigatoria(dado[nome]):
            achados.append(f"{nome}: com omissao")
        # A propria variavel do cofre, e nao outra: a omissao ja se disse acima.
        if nome in segredos and not re.fullmatch(r"\$\{" + nome + r"(?::[?-][^}]*)?\}", dado[nome]):
            achados.append(f"{nome}: nao e a propria variavel do cofre")
    for nome, valor in ambiente.items():
        if nome.startswith("KAMBA_SECRET_") or "${KAMBA_SECRET_" in valor:
            achados.append(f"{nome}: segredo no `environment:`")
    return achados


def achados_do_servico(compose: str, servico: str) -> list[str]:
    """As faltas de um servico lido por formas, menos as da lista fechada."""
    ambiente, ficheiro = blocos(compose, servico)
    leitura = ler(servico, {**ambiente, **ficheiro})
    # A lista fecha a falta e a omissao, e so essas: um segredo no `environment:` ou
    # trocado por outro nao se tapa por o nome estar na lista.
    return [
        a for a in faltas(compose, servico, leitura.exigidos, leitura.lidos, leitura.segredos)
        if (servico, a.split(":")[0]) not in LISTA_FECHADA or not a.endswith((": em falta", ": com omissao"))
    ]


def entrada_do_compose(compose: str, servico: str) -> str:
    """O que o servico corre, na forma das `ENTRADAS`: o `.ts` de `src/`, ou o modulo Python.

    Le o `command:` do servico e, sem ele, o `CMD` do Dockerfile. Um `dist/x.js` e o
    `src/x.ts` compilado. Uma forma que nao se conhece levanta.
    """
    documento = arvore_yaml.ler(compose)
    chaves = documento.mapa(documento.mapa(documento.mapa(documento.raiz)["services"])[servico])
    if "command" in chaves:
        comando = json.loads(chaves["command"].texto())
    else:
        dockerfile = RAIZ / documento.mapa(chaves["build"])["dockerfile"].texto()
        cmd = re.search(r"(?m)^CMD (\[.*\])$", dockerfile.read_text(encoding="utf-8"))
        if cmd is None:
            raise ExigenciaPorLer(f"{servico}: sem `command:` e sem `CMD`")
        comando = json.loads(cmd[1])
    if comando[:2] == ["python", "-m"]:
        return comando[2]
    if comando[0] == "node" and len(comando) == 2:
        return re.sub(r"/dist/(.*)\.js$", r"/src/\1.ts", comando[1])
    raise ExigenciaPorLer(f"{servico}: comando por ler, {comando}")
