"""Verificacao 4 — nenhuma recusa entre servicos sem registo (padrao P5).

O defeito: o HND recusava passagens sem deixar linha (KAM-333), e o reteste de
2026-12-14 teve de ser deduzido da base. Cada caminho que devolve 4xx ou 5xx a outro
servico, ou que descarta o pedido, regista-o com o motivo no *log* de quem recusa.

**O que conta como registo:** uma chamada a um metodo de *log* (`log.warn`,
`m.log?.warn`, `logger.error`, `registo?.excepcao`...) com argumentos, no mesmo bloco e
antes da resposta. Uma metrica (`METRICAS.contar`) nao e registo: conta, mas nao diz
qual pedido nem porque. Um `if (...) return c.json(..., 400)` numa linha so conta com o
*log* na mesma linha.

**Ambito:** as `SUPERFICIES` do fluxo do cliente (`tools/lint_backlog/staging.py`, a
mesma lista do G3 e da estacao «jornada do cliente»), mais o `services/gwy/src/`, por
onde a mensagem do cliente entra. Uma recusa num ajudante (`_nao_autorizado()`) conta
uma vez, no ajudante.
"""

from __future__ import annotations

import ast
import re

from lint_backlog.staging import SUPERFICIES

from lint_cliente import fontes, ids

CODIGO = "recusa_sem_registo"
AMBITO = (*SUPERFICIES, "services/gwy/src/")
RESPOSTAS_PY = {"JSONResponse", "Response", "PlainTextResponse", "HTTPException"}
#: Um *log* de recusa: aviso ou erro. Um `info` so conta com o motivo nomeado.
METODOS_DE_LOG = {"warn", "warning", "error", "exception", "excepcao", "critical", "fatal"}
CHAVES_DO_MOTIVO = {"motivo", "outcome", "error_code", "codigo"}
SIMPLES = (ast.Return, ast.Raise, ast.Expr, ast.Assign, ast.AnnAssign)

RESPOSTA_TS = re.compile(r"\bc\.(?:json|text|body)\(")
OUTRO_ESTADO_TS = re.compile(r"\bc\.status\(\s*([1-5]\d\d)\s*\)|\bstatus:\s*([1-5]\d\d)\b")
LOG_TS = re.compile(r"\b(?:log|logger|registo)\??\.(?:warn|error|info|excepcao|fatal)\s*\(\s*[^)\s]")
DESCARTE = re.compile(r"descart")
JANELA_TS = 8


def no_ambito(rel: str) -> bool:
    return any(rel == s or rel.startswith(s) for s in AMBITO)


# --- Python ------------------------------------------------------------------


def _inteiros(no: ast.AST | None, locais: dict[str, list[ast.AST]], vistos: set[str]) -> list[int]:
    """Os estados que `no` pode valer: um literal, um `a if c else b`, ou um nome local."""
    if isinstance(no, ast.Constant) and isinstance(no.value, int) and not isinstance(no.value, bool):
        return [no.value]
    if isinstance(no, ast.IfExp):
        return _inteiros(no.body, locais, vistos) + _inteiros(no.orelse, locais, vistos)
    if isinstance(no, ast.Name) and no.id in locais and no.id not in vistos:
        vistos.add(no.id)
        return [v for valor in locais[no.id] for v in _inteiros(valor, locais, vistos)]
    return []


def _estado(no: ast.Call, locais: dict[str, list[ast.AST]]) -> int | None:
    """O maior estado possivel, pelo `status_code=`/`status=` ou pelo segundo posicional
    (o primeiro no `HTTPException`)."""
    candidatos = [k.value for k in no.keywords if k.arg in ("status_code", "status")]
    nome = no.func.attr if isinstance(no.func, ast.Attribute) else getattr(no.func, "id", "")
    posicao = 0 if nome == "HTTPException" else 1
    if len(no.args) > posicao:
        candidatos.append(no.args[posicao])
    estados = [v for c in candidatos for v in _inteiros(c, locais, set())]
    return max(estados) if estados else None


def _recusa(no: ast.AST, locais: dict[str, list[ast.AST]]) -> tuple[ast.Call, int | None] | None:
    for filho in ast.walk(no):
        if not isinstance(filho, ast.Call):
            continue
        nome = filho.func.attr if isinstance(filho.func, ast.Attribute) else getattr(filho.func, "id", "")
        if nome not in RESPOSTAS_PY:
            continue
        estado = _estado(filho, locais)
        if estado is not None and estado >= 400:
            return filho, estado
        if any(
            isinstance(c, ast.Constant) and isinstance(c.value, str) and DESCARTE.search(c.value)
            for a in filho.args
            for c in ast.walk(a)
        ):
            return filho, None
    return None


def _regista(stmt: ast.stmt) -> bool:
    """Uma instrucao `log.warning(...)` directa: um log noutro ramo nao conta."""
    if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
        return False
    c = stmt.value
    if not isinstance(c.func, ast.Attribute) or not (c.args or c.keywords):
        return False
    if re.search(r"log|registo", ast.unparse(c.func.value).lower()) is None:
        return False
    return c.func.attr in METODOS_DE_LOG or (
        c.func.attr == "info" and any(k.arg in CHAVES_DO_MOTIVO for k in c.keywords)
    )


def _python(rel: str, texto: str) -> list[str]:
    raiz = fontes.arvore(rel, texto)
    if raiz is None:
        return []
    achados: dict[int, str] = {}
    ambitos = [raiz, *(n for n in ast.walk(raiz) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))]
    # Do mais interno para fora: o estado de um nome resolve-se com os locais da sua funcao.
    for ambito in reversed(ambitos):
        locais = ids._locais(ambito) if ambito is not raiz else {}
        for no in ast.walk(ambito):
            for campo in ("body", "orelse", "finalbody"):
                corpo = getattr(no, campo, None)
                if not isinstance(corpo, list):
                    continue
                for i, stmt in enumerate(corpo):
                    if not isinstance(stmt, SIMPLES):
                        continue
                    recusa = _recusa(stmt, locais)
                    if recusa is None or recusa[0].lineno in achados:
                        continue
                    chamada, estado = recusa
                    if not any(_regista(s) for s in corpo[:i]):
                        rotulo = estado if estado is not None else "descarte"
                        achados[chamada.lineno] = f"{rel}:{chamada.lineno} {CODIGO}: {rotulo} sem log com o motivo"
    return [achados[n] for n in sorted(achados)]


# --- TypeScript ---------------------------------------------------------------


def _argumentos(texto: str, i: int) -> tuple[list[str], int] | None:
    """Os argumentos de topo da chamada cujo `(` esta em `i`, e o fim; salta textos."""
    nivel, inicio, args, j = 0, i + 1, [], i
    while j < len(texto):
        c = texto[j]
        if c in "\"'`":
            fim = j + 1
            while fim < len(texto) and texto[fim] != c:
                fim += 2 if texto[fim] == "\\" else 1
            j = fim
        elif c in "([{":
            nivel += 1
        elif c in ")]}":
            nivel -= 1
            if nivel == 0:
                args.append(texto[inicio:j])
                return [a.strip() for a in args if a.strip()], j
        elif c == "," and nivel == 1:
            args.append(texto[inicio:j])
            inicio = j + 1
        j += 1
    return None


def _typescript(rel: str, texto: str) -> list[str]:
    linhas = texto.splitlines()
    recusas: dict[int, int | None] = {}  # linha (0-based) -> estado, None para descarte
    for m in RESPOSTA_TS.finditer(texto):
        lidos = _argumentos(texto, m.end() - 1)
        if lidos is None:
            continue
        args, _ = lidos
        n = fontes.linha_de(texto, m.start()) - 1
        estado = int(args[1]) if len(args) > 1 and re.fullmatch(r"[1-5]\d\d", args[1]) else None
        if estado is not None and estado >= 400:
            recusas[n] = estado
        elif args and DESCARTE.search(args[0]):
            recusas[n] = None
    for i, linha in enumerate(linhas):
        m = OUTRO_ESTADO_TS.search(linha)
        if m and int(next(g for g in m.groups() if g)) >= 400:
            recusas.setdefault(i, int(next(g for g in m.groups() if g)))
    achados = []
    for i, estado in sorted(recusas.items()):
        linha = linhas[i]
        if linha.lstrip().startswith(("//", "*")):
            continue
        registado = bool(LOG_TS.search(linha))
        # Uma guarda numa linha so (`if (...) return ...`) so conta com o log na mesma linha.
        guarda_inline = re.match(r"\s*(?:if\s*\(|.*=>\s*c\.)", linha) is not None
        j = i - 1
        while not registado and not guarda_inline and j >= max(0, i - JANELA_TS):
            anterior = linhas[j].rstrip()
            if anterior.strip() == "}" or anterior.endswith("})"):
                break  # o bloco de cima acabou: e outro caminho
            if LOG_TS.search(anterior):
                registado = True
            if anterior.endswith("{"):
                break  # o principio deste bloco
            j -= 1
        if not registado:
            achados.append(f"{rel}:{i + 1} {CODIGO}: {estado if estado else 'descarte'} sem log com o motivo")
    return achados


def verificar(arvore: dict[str, str]) -> list[str]:
    achados: list[str] = []
    for rel in sorted(arvore):
        if not no_ambito(rel):
            continue
        if rel.endswith(".py"):
            achados += _python(rel, arvore[rel])
        elif rel.endswith(tuple(fontes.EXT_TS)):
            achados += _typescript(rel, arvore[rel])
    return achados


#: O canario: a recusa muda do HND antes do KAM-333, nas duas linguagens, e a
#: registada ao lado, que nao conta.
CANARIO = {
    "services/worker-canal/src/hnd.ts": """
app.post("/internal/handoff", async (c) => {
  if (!confere) {
    return c.json({ error: "unauthorized" }, 401);
  }
  if (pedido === null) {
    m.log?.warn({ outcome: "passagem_recusada", error_code: "invalid" });
    return c.json({ error: "invalid" }, 400);
  }
});
""",
    "services/agr/src/kamba_agr/api_interna.py": """
async def turno(pedido):
    if not autenticado(pedido):
        return JSONResponse({"outcome": "nao_autorizado"}, status_code=401)
    log.warning("turno_recusado", motivo="tecto")
    return JSONResponse({"outcome": "tecto"}, status_code=503)
""",
}
CANARIO_ESPERADO = 2
