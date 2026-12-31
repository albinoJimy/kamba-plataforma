"""A página pública da política de privacidade de produção (KAM-593).

    python -m pagina_publica --root .. gerar     escreve-a, ou apaga-a se não houver texto aprovado
    python -m pagina_publica --root .. check     confere-a; 0 conforme, 1 com defeitos, 2 não se leu

O texto é o do contrato `privacidade`, em `gov/contratos/`: o mesmo ficheiro, a mesma versão e o mesmo resumo que
o painel mostra ao dono. Serve-a a borda, de um ficheiro: não precisa da base nem de serviço nenhum.

**Sem texto aprovado não há ficheiro, e a borda responde 404.** Um texto de ensaio nunca se serve: a regra é a do
`packages/core-ts/src/contratos/sql.ts`, versão `0.x` ou com o marcador, e um ensaio compara as duas.
"""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import html
import json
import re
import unicodedata
from pathlib import Path

TIPO = "privacidade"
MANIFESTO = "gov/contratos/versoes.json"
APROVACOES = "gov/contratos/pagina-publica.json"
PAGINA = "infra/compose/caddy/publico/privacidade.html"
MARCADOR_DE_ENSAIO = "a confirmar por parecer"
CAMPOS = ("versao", "vigente_desde", "aprovado_por", "parecer")


class NaoSeLeu(Exception):
    """Falta um dos ficheiros, ou não tem a forma esperada."""


@dataclasses.dataclass(frozen=True)
class Texto:
    versao: str
    sha256: str
    conteudo: str

    @property
    def ensaio(self) -> bool:
        return self.versao.startswith("0.") or MARCADOR_DE_ENSAIO in self.conteudo.lower()


def canonizar(texto: str) -> str:
    """O conteúdo canónico do `versoes.ts`: NFC, `\\n`, e um só no fim."""
    return re.sub(r"\n+$", "", re.sub(r"\r\n?", "\n", unicodedata.normalize("NFC", texto))) + "\n"


def _json(raiz: Path, caminho: str) -> dict:
    try:
        return json.loads((raiz / caminho).read_text(encoding="utf-8"))
    except (OSError, ValueError) as erro:
        raise NaoSeLeu(f"{caminho}: {erro}") from erro


def _texto(raiz: Path, entrada: dict) -> Texto:
    try:
        conteudo = canonizar((raiz / entrada["ficheiro"]).read_bytes().decode("utf-8"))
        return Texto(entrada["versao"], entrada["sha256"], conteudo)
    except (OSError, KeyError, ValueError) as erro:
        raise NaoSeLeu(f"{MANIFESTO}: {erro}") from erro


def ler(raiz: Path) -> tuple[Texto, dict | None, list[str]]:
    """O texto em vigor no repositório, a aprovação dele (ou `None`) e os defeitos.

    Um rascunho mais novo não tira da página o que já está aprovado: o painel também o ignora.
    """
    entradas = [d for d in _json(raiz, MANIFESTO).get("documentos", ()) if d.get("tipo") == TIPO]
    if not entradas:
        raise NaoSeLeu(f"{MANIFESTO}: nenhum documento `{TIPO}`")
    aprovacoes = _json(raiz, APROVACOES).get("aprovacoes", [])
    aprovadas = {a.get("versao") for a in aprovacoes}
    lidas = [(e, _texto(raiz, e)) for e in reversed(entradas)]
    entrada, texto = next(((e, t) for e, t in lidas if t.versao in aprovadas or not t.ensaio), lidas[0])
    defeitos = []
    if hashlib.sha256(texto.conteudo.encode()).hexdigest() != texto.sha256:
        defeitos.append(
            f"{entrada['ficheiro']}: não é o texto da versão {texto.versao} do manifesto"
            " (um rascunho mais novo do que um texto aprovado leva um ficheiro próprio)"
        )
    for a in aprovacoes:
        if sorted(a) != sorted(CAMPOS) or not all(isinstance(v, str) and v.strip() for v in a.values()):
            defeitos.append(f"{APROVACOES}: cada aprovação leva {', '.join(CAMPOS)}, e mais nada")
            return texto, None, defeitos
        try:
            datetime.date.fromisoformat(a["vigente_desde"])
        except ValueError:
            defeitos.append(f"{APROVACOES}: a data da {a['versao']} não é AAAA-MM-DD")
    desta = [a for a in aprovacoes if a["versao"] == texto.versao]
    if len(desta) > 1:
        defeitos.append(f"{APROVACOES}: a {texto.versao} está aprovada duas vezes")
    if texto.ensaio and desta:
        defeitos.append(f"{APROVACOES}: a {texto.versao} é um texto de ensaio, e não se aprova")
    if not texto.ensaio and not desta:
        defeitos.append(f"{APROVACOES}: falta quem aprovou a {texto.versao}, e com que parecer")
    return texto, desta[0] if desta and not defeitos else None, defeitos


def _corpo(conteudo: str) -> str:
    """Só os títulos ganham forma. O resto sai como está escrito, que é o que o dono lê no painel."""
    partes = []
    for bloco in re.split(r"\n{2,}", re.sub(r"(?m)^(#{1,3} .+)$", r"\n\1\n", conteudo).strip()):
        titulo = re.fullmatch(r"(#{1,3}) (.+)", bloco)
        if titulo:
            nivel = len(titulo[1])
            partes.append(f"<h{nivel}>{html.escape(titulo[2])}</h{nivel}>")
        else:
            partes.append(f"<p>{html.escape(bloco)}</p>")
    return "\n".join(partes)


def pagina(texto: Texto, aprovacao: dict) -> str:
    dia = datetime.date.fromisoformat(aprovacao["vigente_desde"]).strftime("%d/%m/%Y")
    return f"""<!doctype html>
<!-- GERADO por `make pagina-publica` de gov/contratos/ (KAM-593). Não editar à mão. -->
<html lang="pt">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Privacidade</title>
<style>body{{font-family:system-ui,sans-serif;max-width:44rem;margin:2rem auto;padding:0 1rem;line-height:1.5}}p{{white-space:pre-wrap;overflow-wrap:anywhere}}</style>
</head>
<body>
<p>Versão {html.escape(texto.versao)}, em vigor a partir de {dia}.</p>
<main>
{_corpo(texto.conteudo)}
</main>
<p><small>Resumo do texto (SHA-256): {texto.sha256}</small></p>
</body>
</html>
"""


def conferir(raiz: Path) -> tuple[str, list[str]]:
    """(o que produção responde, os defeitos)."""
    texto, aprovacao, defeitos = ler(raiz)
    ficheiro = raiz / PAGINA
    if aprovacao is None:
        if ficheiro.exists():
            defeitos.append(f"{PAGINA}: existe sem texto aprovado; `make pagina-publica` apaga-a")
        return f"/privacidade responde 404 em produção: falta o texto do parecer (KAM-104; o que há é a {texto.versao})", defeitos
    if not ficheiro.exists() or ficheiro.read_text(encoding="utf-8") != pagina(texto, aprovacao):
        defeitos.append(f"{PAGINA}: não é a da versão {texto.versao}; corra `make pagina-publica`")
    return f"/privacidade serve em produção a versão {texto.versao}, em vigor a partir de {aprovacao['vigente_desde']}", defeitos


def gerar(raiz: Path) -> list[str]:
    texto, aprovacao, defeitos = ler(raiz)
    ficheiro = raiz / PAGINA
    if aprovacao is None:
        ficheiro.unlink(missing_ok=True)
    else:
        ficheiro.write_text(pagina(texto, aprovacao), encoding="utf-8", newline="\n")
    return defeitos
