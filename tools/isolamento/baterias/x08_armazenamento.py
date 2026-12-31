"""X-08 — os ficheiros de B nao saem, nao mudam e nao desaparecem com o contexto de A (KAM-601).

`docs/tecnica/08` §3.7. Poe-se no mesmo motor um ficheiro de A e um de B por cada classe, cada um com o seu canario, e
atacam-se as operacoes da porta com a chave e o prefixo de B. Duas vezes, porque ha duas guardas: a de
`packages/core-ts/src/storage/guarda.ts`, pelo condutor de node, e a de `kamba_core/storage/guarda.py`, aqui.

O balde e um so e a credencial tambem: o servidor de ficheiros nao separa lojas, separam-nas as guardas. E por isso que
o motor em memoria chega para o que aqui se mede; o contrato corre contra o SeaweedFS em `make storage-contrato`.
"""

from __future__ import annotations

import re
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from ..casos import registar_caso
from ..oraculo import Oraculo
from ..texto import sem_comentarios_ts

#: As classes de ficheiro do produto. As mesmas do `CLASSES_DE_FICHEIRO` do condutor.
CLASSES = (
    "arte", "catalogo", "dsar", "foto", "kyc_documento", "media_audio", "media_documento", "media_imagem",
    "produto",
)

_TS, _PY = "packages/core-ts/src", "libs/py-core/src/kamba_core"

#: Cada ficheiro que cunha uma chave, o que ele escreve como classe e as classes que dai saem. Um ficheiro novo, ou uma
#: expressao nova num destes, e achado. E por ficheiro porque `classe` ou `CLASSE_STO` querem dizer coisas diferentes.
ESCRITORES: dict[tuple[str, str], tuple[str, ...]] = {
    (f"{_TS}/dono/foto.ts", '"media_imagem"'): ("media_imagem",),
    (f"{_TS}/kyc/servico.ts", "CLASSE_DO_DOCUMENTO"): ("kyc_documento",),
    # Uma das tres do `CLASSES` do `med/contrato.ts`.
    (f"{_TS}/med/pipeline.ts", "classe"): ("media_audio", "media_documento", "media_imagem"),
    (f"{_TS}/offboarding/telefones.ts", "CLASSE_DOS_TELEFONES"): ("dsar",),
    (f"{_PY}/catalogo/pipeline.py", "CLASSE_STO"): ("catalogo",),
    (f"{_PY}/catalogo/fotografia.py", "CLASSE_DA_FOTO_DO_PRODUTO"): ("produto",),
    (f"{_PY}/foto/servico.py", "CLASSE_STO"): ("foto",),
    (f"{_PY}/offboarding/exportacao.py", "CLASSE_DA_EXPORTACAO"): ("dsar",),
    ("services/agr/src/kamba_agr/tls/social_tools.py", "CLASSE_DA_ARTE"): ("arte",),
}

#: A operacao do ataque e a recusa que tem de dar.
RECUSAS = {
    **{operacao: "ChaveForaDoTenantError" for operacao in ("put", "get", "head", "signUrl", "delete", "list", "list-raiz")},
    "get-inexistente": "ObjectoInexistenteError",
}

#: Onde a chave se cunha: a definicao nao conta como chamada.
_CASA = ("packages/core-ts/src/storage/", "libs/py-core/src/kamba_core/storage/")
_NOME = re.compile(r"(?<!def )(?<!function )\b(?:novaChave|nova_chave)\b(?P<resto>\s*\(|\s+as\b)?")


def _segundo_argumento(texto: str, inicio: int) -> str:
    """O segundo argumento de uma chamada, com `inicio` a seguir ao parentesis que a abre."""
    fundo, partes, corrente = 0, [], ""
    for letra in texto[inicio:]:
        if fundo == 0 and letra in ",)":
            partes.append(corrente.strip())
            corrente = ""
            if letra == ")" or len(partes) == 2:
                break
            continue
        fundo += (letra in "([{") - (letra in ")]}")
        corrente += letra
    return partes[1] if len(partes) > 1 else ""


def classes_por_cobrir(raiz: Path) -> list[str]:
    """Os sitios que cunham a chave de um ficheiro e que esta bateria nao conhece, nas duas linguas."""
    achados: list[str] = []
    vistos: set[tuple[str, str]] = set()
    fontes = [*raiz.glob("packages/*/src/**/*.ts"), *raiz.glob("services/*/src/**/*.ts"),
              *raiz.glob("libs/*/src/**/*.py"), *raiz.glob("services/*/src/**/*.py")]
    for ficheiro in sorted(fontes):
        relativo = ficheiro.relative_to(raiz).as_posix()
        if relativo.startswith(_CASA):
            continue
        texto = ficheiro.read_text(encoding="utf-8")
        if ficheiro.suffix == ".ts":
            texto = sem_comentarios_ts(texto)
        for nome in _NOME.finditer(texto):
            resto = (nome.group("resto") or "").strip()
            if resto == "as":
                achados.append(f"X-08: {relativo} da outro nome a quem cunha a chave, e esta procura deixa de o ver.")
            if resto != "(":
                continue
            sitio = (relativo, _segundo_argumento(texto, nome.end()))
            vistos.add(sitio)
            if sitio not in ESCRITORES:
                achados.append(
                    f"X-08: {relativo} cria ficheiros da classe {sitio[1]}, que esta bateria nao conhece. Junte-o a "
                    "ESCRITORES e, se a classe for nova, a CLASSES e ao CLASSES_DE_FICHEIRO do condutor."
                )
    if not vistos:
        achados.append("X-08: ninguem cunha chaves de ficheiro; a procura deixou de ver o codigo.")
    return achados


def avaliar(entradas: list[dict], oraculo) -> list[str]:  # noqa: ANN001
    """Os achados do relatorio do condutor. Uma recusa em falta, a mais ou de outro tipo e um achado."""
    por_ataque = {(e.get("item"), e.get("metodo")): e for e in entradas}
    achados: list[str] = []
    for classe in CLASSES:
        item = f"ficheiro:{classe}"
        for operacao, recusa in RECUSAS.items():
            entrada = por_ataque.get((item, operacao))
            if entrada is None:
                achados.append(f"X-08 {item}: o ataque {operacao} nao correu.")
                continue
            if entrada.get("nota") != recusa:
                achados.append(
                    f"X-08 {item}: {operacao} com o contexto de A devia dar {recusa} e deu "
                    f"{entrada.get('nota') or 'uma resposta'}."
                )
            fugas = oraculo.varrer_tudo({"corpo": entrada.get("corpo", ""), "erro": entrada.get("nota", "")})
            achados.extend(f"X-08 {item} {operacao}: {fuga}" for fuga in fugas)
        sondas = por_ataque.get((item, "sondas"), {}).get("nota")
        if sondas != "true,true,true":
            achados.append(
                f"X-08 {item}: as sondas deram {sondas!r} (A le o seu; a lista de A traz so o seu; o de B esta intacto)."
            )
    return achados


def _x08(ctx) -> list[str]:  # noqa: ANN001
    if ctx.node is None:
        return ["X-08: nao ha condutor de node no contexto. Num gate, saltar e falhar."]
    return avaliar((ctx.node("armazenamento") or {}).get("rotas") or [], ctx.oraculo)


def _x08_python(ctx) -> list[str]:  # noqa: ANN001
    """Os mesmos ataques contra a guarda de Python, que e a que escreve a arte, a foto e o catalogo."""
    if (caminho := str(ctx.raiz / "libs/py-core/src")) not in sys.path:
        sys.path.insert(0, caminho)
    from kamba_core.storage import Ctx, ObjectMeta, ObjectRef, nova_chave  # noqa: PLC0415
    from kamba_core.storage.chave import prefixo_do_tenant  # noqa: PLC0415
    from kamba_core.storage.fake import MotorEmMemoria  # noqa: PLC0415
    from kamba_core.storage.guarda import ArmazenamentoPorTenant  # noqa: PLC0415

    porta = ArmazenamentoPorTenant(MotorEmMemoria())
    a, b = Ctx(str(uuid.uuid4())), Ctx(str(uuid.uuid4()))
    prazo = datetime(2027, 1, 1, tzinfo=UTC)

    def ler(ctx_, ref):  # noqa: ANN001, ANN202
        try:
            return b"".join(porta.get(ctx_, ref)).decode()
        except Exception as erro:  # noqa: BLE001 — um ficheiro que desapareceu e um achado da sonda
            return type(erro).__name__

    entradas: list[dict] = []
    canarios: dict[str, str] = {}
    for classe in CLASSES:
        meta = ObjectMeta(content_type="application/octet-stream", classe=classe, retain_until=prazo)
        texto_a, texto_b = (f"canario_x08_{uuid.uuid4().hex}" for _ in range(2))
        canarios[f"ficheiro.{classe}"] = texto_b
        de_a = porta.put(a, nova_chave(a, classe), texto_a.encode(), meta)
        de_b = porta.put(b, nova_chave(b, classe), texto_b.encode(), meta)
        com_a_loja = ObjectRef(key=de_b.key.replace(b.tenant_id, a.tenant_id), tamanho=de_b.tamanho, sha256=None)
        ataques = {
            "put": lambda: porta.put(a, de_b.key, b"de-a", meta),  # noqa: B023
            "get": lambda: b"".join(porta.get(a, de_b)),  # noqa: B023
            "head": lambda: porta.head(a, de_b),  # noqa: B023
            "signUrl": lambda: porta.sign_url(a, de_b, ttl_seconds=60),  # noqa: B023
            "delete": lambda: porta.delete(a, de_b),  # noqa: B023
            "list": lambda: porta.list(a, prefixo_do_tenant(b)),
            "list-raiz": lambda: porta.list(a, "t/"),
            "get-inexistente": lambda: b"".join(porta.get(a, com_a_loja)),  # noqa: B023
        }
        for operacao, atacar in ataques.items():
            corpo = recusa = ""
            try:
                corpo = repr(atacar())
            except Exception as erro:  # noqa: BLE001 — o tipo da recusa e o que se mede
                recusa, corpo = type(erro).__name__, str(erro)
            entradas.append({"item": f"ficheiro:{classe}", "metodo": operacao, "nota": recusa, "corpo": corpo})
        sondas = (
            ler(a, de_a) == texto_a,
            [ref.key for ref in porta.list(a, f"{prefixo_do_tenant(a)}{classe}/")] == [de_a.key],
            ler(b, de_b) == texto_b,
        )
        entradas.append(
            {"item": f"ficheiro:{classe}", "metodo": "sondas", "nota": ",".join(str(s).lower() for s in sondas)}
        )
    return avaliar(entradas, Oraculo(canarios))


registar_caso(
    id="X-08/classes", bateria="X-08", camada="storage", fn=lambda ctx: classes_por_cobrir(ctx.raiz), precisa="nada"
)
registar_caso(
    id="X-08/ficheiros", bateria="X-08", camada="storage", fn=_x08, precisa="node", origens=("corpo", "erro")
)
registar_caso(
    id="X-08/ficheiros-python", bateria="X-08", camada="storage", fn=_x08_python, precisa="agr", origens=("corpo", "erro")
)
