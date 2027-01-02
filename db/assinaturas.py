"""Confere as decisoes assinadas na pagina dos gestores, sem confiar na pagina nem em quem as guardou (KAM-654).

    python db/assinaturas.py --pagina https://<nome>:8443 --pessoas <ficheiro> [--dias 90]

Corre com o papel `kamba_audit`, no Pod da `leitura-da-auditoria` (RB-K10 §2). O `--pessoas` e a lista do servidor, com uma
chave por linha; `-` le-a da entrada. Escreve uma linha por decisao, e sai com 2 se alguma nao conferir.

**A conferencia esta aqui outra vez, em Python e com o `openssl`**, e nao com o codigo da pagina: um defeito nele aparecia dos
dois lados. Uma decisao confere quando:

    a assinatura     e da chave que a lista da aquela pessoa, sobre o texto que se guardou
    a pagina         e a nossa, e a pessoa provou ser ela no aparelho, com uma chave que nao se copia
    a linha          tem o resumo que a cadeia de auditoria guarda, e nenhuma das que a cadeia diz que houve falta

Uma chave que ja saiu da lista confere-se com a que ficou na linha, e diz-se: prova que o texto nao mudou, e nao de quem era
a chave. A cadeia em si confere-a o `db/auditoria.py`.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import ligacao

LER = "SELECT platform.gestao_assinaturas_ler(now() - make_interval(days => %s))"
PRESENTE, PROVOU_SER_ELA, COPIA_SE = 0x01, 0x04, 0x18


def _b64url(octetos: bytes) -> str:
    return base64.urlsafe_b64encode(octetos).rstrip(b"=").decode("ascii")


def _sha256(octetos: bytes) -> bytes:
    return hashlib.sha256(octetos).digest()


def ler_pessoas(texto: str) -> dict[str, tuple[str, bytes]]:
    """`credencial -> (pessoa, chave publica)`, da lista do servidor."""
    pessoas = {}
    for linha in texto.splitlines():
        campos = linha.split("#", 1)[0].split()
        if not campos:
            continue
        pessoa, _perfil, credencial, _alg, chave = campos
        pessoas[credencial] = (pessoa, base64.urlsafe_b64decode(chave + "=" * (-len(chave) % 4)))
    return pessoas


def _assinatura_certa(chave: bytes, dados: bytes, assinatura: bytes) -> bool:
    with tempfile.TemporaryDirectory() as pasta:
        ficheiros = {nome: Path(pasta) / nome for nome in ("chave", "dados", "assinatura")}
        for nome, octetos in (("chave", chave), ("dados", dados), ("assinatura", assinatura)):
            ficheiros[nome].write_bytes(octetos)
        feito = subprocess.run(
            ["openssl", "dgst", "-sha256", "-keyform", "DER", "-verify", str(ficheiros["chave"]),
             "-signature", str(ficheiros["assinatura"]), str(ficheiros["dados"])],
            capture_output=True, check=False)
    return feito.returncode == 0


def problemas(linha: dict, pagina: str, pessoas: dict[str, tuple[str, bytes]]) -> list[str]:
    """O que nao confere numa decisao guardada. Vazio quando esta certa."""
    chave, cliente, autenticador, assinatura = (bytes.fromhex(linha[c]) for c in ("chave_publica", "cliente", "autenticador", "assinatura"))
    pedido, dito = json.loads(linha["pedido"]), json.loads(cliente)
    achados = []
    inscrita = pessoas.get(linha["credencial"])
    if inscrita is not None and inscrita != (linha["pessoa"], chave):
        achados.append("a lista da esta chave a outra pessoa, ou outra chave a esta")
    if (pedido.get("pessoa"), pedido.get("numero")) != (linha["pessoa"], linha["numero"]):
        achados.append("a linha nao e a do texto assinado")
    if dito.get("type") != "webauthn.get" or dito.get("challenge") != _b64url(_sha256(linha["pedido"].encode("utf-8"))):
        achados.append("a chave nao assinou este texto")
    if dito.get("origin") != pagina or dito.get("crossOrigin") is True or autenticador[:32] != _sha256((urlsplit(pagina).hostname or "").encode("ascii")):
        achados.append("foi assinado noutra pagina")
    marcas = autenticador[32] if len(autenticador) >= 37 else 0
    if not marcas & PRESENTE or not marcas & PROVOU_SER_ELA or marcas & COPIA_SE:
        achados.append("a pessoa nao provou ser ela, ou a chave copia-se")
    if not _assinatura_certa(inscrita[1] if inscrita else chave, autenticador + _sha256(cliente), assinatura):
        achados.append("a assinatura nao confere")
    resumo = _sha256(b"".join((
        _sha256(linha["pedido"].encode("utf-8")), _sha256(linha["credencial"].encode("utf-8")), _sha256(chave), _sha256(cliente),
        _sha256(autenticador), _sha256(assinatura), linha["desfecho"].encode("utf-8")))).hex()[:32]
    if resumo != linha["resumo"]:
        achados.append("a linha foi mudada depois de escrita")
    if linha["na_auditoria"] == "nao":
        achados.append("a cadeia de auditoria nao tem esta decisao")
    return achados


def conferir(lido: dict, pagina: str, pessoas: dict[str, tuple[str, bytes]], saida=sys.stdout) -> int:
    """Escreve uma linha por decisao. Devolve quantas nao conferem."""
    mas = 0
    for linha in lido["assinaturas"]:
        try:
            achados = problemas(linha, pagina, pessoas)
            p = json.loads(linha["pedido"])
            que = f"{p.get('resposta')} {p.get('caso')} da loja {p.get('loja')}: {linha['desfecho']}"
        except (ValueError, AttributeError, IndexError):
            achados, que = ["nao se consegue ler"], "?"
        notas = (["a chave ja nao esta na lista"] if linha["credencial"] not in pessoas else []) + (
            ["ainda a caminho da auditoria"] if linha["na_auditoria"] == "a_caminho" else [])
        mas += bool(achados)
        print(f"{'NAO CONFERE' if achados else 'confere'}  {linha['feita_at']}  {linha['pessoa']}  {que}"
              + "".join(f"\n    {x}" for x in (*achados, *notas)), file=saida)
    for falta in lido["em_falta"]:
        mas += 1
        print(f"NAO CONFERE  {falta['em']}  {falta['pessoa']}  a decisao {falta['resumo']} esta na auditoria e desapareceu daqui", file=saida)
    print(f"{len(lido['assinaturas'])} decisoes assinadas, {mas} por explicar", file=saida)
    return mas


def main(argv: list[str] | None = None) -> int:
    opcoes = argparse.ArgumentParser(description="Confere as decisoes assinadas na pagina dos gestores.")
    opcoes.add_argument("--pagina", required=True, help="o endereco da pagina, com a porta")
    opcoes.add_argument("--pessoas", required=True, help="a lista das chaves do servidor; - le-a da entrada")
    opcoes.add_argument("--dias", type=int, default=90)
    pedido = opcoes.parse_args(argv)
    pessoas = ler_pessoas(sys.stdin.read() if pedido.pessoas == "-" else Path(pedido.pessoas).read_text(encoding="utf-8"))
    conexao = ligacao.ligar("audit")
    try:
        cursor = conexao.cursor()
        cursor.execute(LER, (pedido.dias,))
        lido = cursor.fetchone()[0]
    finally:
        conexao.close()
    return 2 if conferir(lido, pedido.pagina.rstrip("/"), pessoas) else 0


if __name__ == "__main__":
    raise SystemExit(main())
