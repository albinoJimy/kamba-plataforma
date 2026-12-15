"""Verificacao 2 — um registo unico dos textos ao cliente (padrao P3).

Le `canon/textos-ao-cliente.yaml` e compara cada copia no codigo (TS e Python) com o
texto registado. Os codigos de achado estao no cabecalho do proprio registo. A copia
que diverge e o defeito que abriu a E4: o mesmo texto escrito a mao no AGR e no
`worker-canal`, que um ticket muda de um lado so.
"""

from __future__ import annotations

import re
from pathlib import Path

from kamba_yaml import YamlSubsetError, exigir_chaves, load

from lint_cliente import fontes

REGISTO = "canon/textos-ao-cliente.yaml"
CHAVES = {"version", "textos", "fora_do_registo"}
CHAVES_DO_TEXTO = {"id", "texto", "linhas", "accao_seguinte", "parte_de", "copias"}
CHAVES_DE_FORA = {"copia", "razao"}
#: O nome de um texto ao cliente. Alem dos `MSG_*`/`TEXTO_*` do hook, os `AVISO_*`, os
#: `MENSAGEM_*` e os `*AO_CLIENTE*`: a copia tripla do aviso da cobranca manual chamava-se
#: assim, e passava ao lado (revisao adversarial, achado 1).
NOME = re.compile(r"^(?:(?:MSG|TEXTO|AVISO|MENSAGEM)_[A-Z0-9_]+|[A-Z0-9_]*AO_CLIENTE[A-Z0-9_]*)$")


class RegistoInvalido(ValueError):
    """O registo nao se le, ou tem uma forma que esta verificacao nao conhece."""


def ler_registo(raiz: Path, texto: str | None = None) -> dict:
    """O registo, validado na forma. Publico: o `lint_arch` chama os leitores de YAML."""
    try:
        dados = load(texto if texto is not None else (raiz / REGISTO).read_text(encoding="utf-8"))
        exigir_chaves(dados, CHAVES, REGISTO, erro=RegistoInvalido)
        for entrada in dados.get("textos") or []:
            exigir_chaves(entrada, CHAVES_DO_TEXTO, f"{REGISTO}: textos", erro=RegistoInvalido)
        for entrada in dados.get("fora_do_registo") or []:
            exigir_chaves(entrada, CHAVES_DE_FORA, f"{REGISTO}: fora_do_registo", erro=RegistoInvalido)
    except (OSError, YamlSubsetError) as erro:
        raise RegistoInvalido(str(erro)) from erro
    ids = [str(e.get("id") or "") for e in dados.get("textos") or []]
    if "" in ids or len(set(ids)) != len(ids):
        raise RegistoInvalido(f"{REGISTO}: cada texto leva um `id`, e sem repetir")
    return dados


def _texto(entrada: dict) -> str:
    if entrada.get("linhas") is not None:
        return "\n".join(str(x) for x in entrada["linhas"])
    return str(entrada.get("texto") or "")


def _partir(copia: str) -> tuple[str, str]:
    caminho, _, nome = str(copia).partition("#")
    return caminho, nome


def _valor(constantes: dict, nome: str) -> tuple[int | None, object]:
    """`NOME` ou `OBJECTO.chave` (o `AVISOS.aoCliente` do `manual.ts`)."""
    base, _, chave = nome.partition(".")
    linha, valor = constantes.get(base, (None, None))
    if chave:
        valor = valor.get(chave) if isinstance(valor, dict) else None
    return linha, valor


def verificar(registo: dict, arvore: dict[str, str]) -> list[str]:
    achados: list[str] = []
    declaradas: set[str] = set()
    por_texto: dict[str, str] = {}
    lidas = {rel: fontes.constantes(rel, t) for rel, t in arvore.items()}

    for entrada in registo.get("textos") or []:
        ident, esperado = entrada["id"], _texto(entrada)
        por_texto[esperado] = ident
        if not esperado:
            achados.append(f"{REGISTO} texto_vazio: `{ident}`")
        if not entrada.get("parte_de") and not str(entrada.get("accao_seguinte") or "").strip():
            achados.append(f"{REGISTO} texto_sem_saida: `{ident}` nao declara a `accao_seguinte`")
        for copia in entrada.get("copias") or []:
            declaradas.add(copia)
            rel, nome = _partir(copia)
            linha, valor = _valor(lidas.get(rel, {}), nome)
            if not isinstance(valor, str):
                achados.append(f"{rel} copia_desaparecida: `{nome}` de `{ident}` nao existe, ou nao e um literal")
            elif valor != esperado:
                achados.append(f"{rel}:{linha} texto_divergente: `{nome}` difere de `{ident}` no registo")

    declaradas |= {str(e.get("copia")) for e in registo.get("fora_do_registo") or []}
    for rel in sorted(lidas):
        do_dono = any(d in f"/{rel}" for d in fontes.DO_DONO)
        for nome, (linha, valor) in sorted(lidas[rel].items()):
            if not isinstance(valor, str) or f"{rel}#{nome}" in declaradas:
                continue
            if valor in por_texto:
                achados.append(f"{rel}:{linha} copia_por_registar: `{nome}` e o texto de `{por_texto[valor]}`")
            elif NOME.match(nome) and not do_dono:
                achados.append(f"{rel}:{linha} texto_fora_do_registo: `{nome}`")
    return achados


#: O canario: o AGR muda o texto e o `worker-canal` fica com o antigo.
CANARIO_REGISTO = """version: 1
textos:
  - id: humano_a_caminho
    texto: "Vou passar a conversa a um colega da loja."
    accao_seguinte: "esperar pelo colega"
    copias:
      - "services/agr/src/nos.py#MSG_HUMANO_A_CAMINHO"
      - "services/worker-canal/src/hnd.ts#MSG_HUMANO_A_CAMINHO"
"""
CANARIO = {
    "services/agr/src/nos.py": 'MSG_HUMANO_A_CAMINHO = (\n    "Vou passar a conversa a um colega da loja."\n)\n',
    "services/worker-canal/src/hnd.ts": 'export const MSG_HUMANO_A_CAMINHO = "Vou passar a conversa a um colega.";\n',
}
CANARIO_ESPERADO = 1
