"""`python -m compra_real --root .. <comando>`: o guiao da compra real com um telemovel (KAM-281).

    conferir  --ambiente staging --kubeconfig F --contexto C --pasta P   nenhuma peca emulada
    saude     --ambiente staging --kubeconfig F --contexto C --pasta P   prontos, zero reinicios em 10 min
    inicio    --ambiente staging --kubeconfig F --contexto C --pasta P   o instante e o stock, antes da mensagem
    pagar     --ambiente staging --kubeconfig F --contexto C --pasta P [--cobranca ID]   o pagamento simulado (KAM-297)
    medir     --ambiente staging --kubeconfig F --contexto C --pasta P [--referencia-stdin] [--indisponivel X]
    cancelamento --ambiente staging --kubeconfig F --contexto C --pasta P   a rota do cancelamento, medida
    exportar  --pasta P --saida F                                       a campanha classificada, sem dados pessoais
    varrer    F [F ...]                                                  o ensaio sobre a evidencia arquivada

A `--pasta` e da campanha, **fora do repositorio**: guarda a conferencia, a saude, por
corrida, o `corrida-N.inicio.json`, o `corrida-N.pagamento.json` e o `corrida-N.json`, e as
medicoes do cancelamento (`cancelamento-N.json`). Tudo o que la entra passa pelo
funil do `evidencia.py`. O guiao e `docs/runbooks/compra-real-staging.md`.

Codigo de saida: 0 conforme (ou verde), 1 achados (ou nao verde), 2 recusado.
"""

from __future__ import annotations

import argparse
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from k3s_staging import aplicar

from . import base, classificar, cluster, evidencia

_CORRIDA = re.compile(r"corrida-(\d+)\.inicio\.json")


def _numeros(pasta: Path) -> list[int]:
    return sorted(int(m.group(1)) for p in pasta.glob("corrida-*.inicio.json") if (m := _CORRIDA.fullmatch(p.name)))


def _referencia(entrada) -> str | None:
    """A referencia vista no telemovel, pela entrada. Compara-se com sal, e nao se guarda."""
    if entrada is None:
        return None
    texto = "".join(entrada.readline().split())
    if not texto:
        raise cluster.Recusado("a entrada nao traz a referencia vista no telemovel")
    return texto


def _commit(raiz: Path) -> str:
    """O *commit* da arvore contra a qual se confere: fica em cada corrida."""
    r = subprocess.run(["git", "-C", str(raiz), "rev-parse", "HEAD"], capture_output=True, text=True)
    valor = r.stdout.strip()
    if r.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", valor):
        raise cluster.Recusado("nao se sabe o commit da arvore: corra o comando dentro do repositorio")
    return valor


def _dentro_de_um_repositorio(pasta: Path) -> bool:
    """Uma pasta com um `.git` acima dela: este repositorio, outro worktree ou o checkout principal."""
    return any((d / ".git").exists() for d in (pasta.resolve(), *pasta.resolve().parents))


def _sessao(raiz: Path, opcoes, cluster_de):
    return cluster.abrir(raiz, opcoes.ambiente, opcoes.kubeconfig, opcoes.contexto, opcoes.espera, cluster_de)


def _conferencia(raiz: Path, c, imagens: Path | None) -> list[dict]:
    return cluster.conferencia(raiz, c, imagens)


def conferir(raiz: Path, opcoes, cluster_de) -> int:
    c, _ = _sessao(raiz, opcoes, cluster_de)
    achados = _conferencia(raiz, c, opcoes.imagens)
    evidencia.gravar({"achados": achados}, opcoes.pasta / "conferencia.json")
    for a in achados:
        print(f"  - peca {a['peca']} ({a['onde']}): {a['razao']}")
    print("compra_real: nenhuma peca emulada" if not achados else f"compra_real: {len(achados)} achado(s): corrida invalida")
    return 1 if achados else 0


def saude(raiz: Path, opcoes, cluster_de, dormir: Callable[[float], None] = time.sleep,
          relogio: Callable[[], float] = time.monotonic) -> int:
    """Duas amostras, com os minutos medidos pelo relogio e nao pelo pedido."""
    c, _ = _sessao(raiz, opcoes, cluster_de)
    primeira = cluster.amostrar(cluster.ler_do_cluster(c, "deployments"), cluster.ler_do_cluster(c, "pods"))
    comeco = relogio()
    dormir(opcoes.minutos * 60)
    segunda = cluster.amostrar(cluster.ler_do_cluster(c, "deployments"), cluster.ler_do_cluster(c, "pods"))
    resumo = cluster.resumo_da_saude(primeira, segunda, (relogio() - comeco) / 60)
    evidencia.gravar(resumo, opcoes.pasta / "saude.json")
    for falha in resumo["falhas"]:
        print(f"  - {falha}")
    print(f"compra_real: saude {resumo['estado']}: {resumo['replicas_prontas']} de {resumo['replicas_pedidas']} "
          f"prontas, {resumo['reinicios']} reinicio(s), {resumo['minutos_entre_amostras']} min")
    return 0 if resumo["estado"] == classificar.VERDE else 1


def inicio(raiz: Path, opcoes, cluster_de) -> int:
    c, configuracao = _sessao(raiz, opcoes, cluster_de)
    numeros = _numeros(opcoes.pasta)
    if numeros and not (opcoes.pasta / f"corrida-{numeros[-1]}.json").is_file():
        raise cluster.Recusado(f"a corrida {numeros[-1]} comecou e nao foi medida: corra `medir` primeiro")
    achados = _conferencia(raiz, c, opcoes.imagens)
    lido = cluster.ler_base(raiz, c, configuracao, opcoes.imagens, "inicio")
    numero = (numeros[-1] if numeros else 0) + 1
    evidencia.gravar(lido | {"corrida": numero, "achados": achados, "commit": _commit(raiz)},
                     opcoes.pasta / f"corrida-{numero}.inicio.json")
    if achados:
        print(f"compra_real: corrida {numero} INVALIDA antes de comecar: {len(achados)} peca(s) emulada(s)")
        return 1
    print(f"compra_real: corrida {numero} aberta. Quem testa manda agora a primeira mensagem.")
    return 0


def _aberta(pasta: Path) -> int:
    numeros = _numeros(pasta)
    if not numeros or (pasta / f"corrida-{numeros[-1]}.json").is_file():
        raise cluster.Recusado("nenhuma corrida aberta: corra `inicio` primeiro")
    return numeros[-1]


def pagar(raiz: Path, opcoes, cluster_de) -> int:
    """O passo 2.7: a referencia da encomenda paga-se na *sandbox*, pelo pagamento simulado.

    Uma corrida paga-se uma vez: o `corrida-N.pagamento.json` so se grava com o pagamento
    aceite, e com ele o segundo `pagar` recusa. Uma recusa da *sandbox* nao grava, e pode
    repetir-se.
    """
    numero = _aberta(opcoes.pasta)
    destino = opcoes.pasta / f"corrida-{numero}.pagamento.json"
    if destino.is_file():
        raise cluster.Recusado(f"a corrida {numero} ja foi paga: `medir` a seguir")
    c, _ = _sessao(raiz, opcoes, cluster_de)
    saida, lido = cluster.na_sandbox(c, "pagar", *(["--cobranca", opcoes.cobranca] if opcoes.cobranca else []))
    if saida == 2:
        raise cluster.Recusado(f"a sandbox recusou: {lido['outcomes'][-1]}")
    if saida == 0:
        evidencia.gravar(lido | {"corrida": numero}, destino)
    print(f"compra_real: corrida {numero}: pagamento {'aceite' if saida == 0 else 'NAO aceite'} "
          f"({', '.join(lido['outcomes'])})")
    return saida


def cancelamento(raiz: Path, opcoes, cluster_de) -> int:
    """A rota do `cancelCharge` medida na *sandbox* (KAM-297): cria, cancela, cancela outra
    vez e tenta pagar. Cada medicao fica num `cancelamento-N.json` seu."""
    c, _ = _sessao(raiz, opcoes, cluster_de)
    saida, lido = cluster.na_sandbox(c, "cancelamento")
    if saida == 2:
        raise cluster.Recusado(f"a sandbox recusou: {lido['outcomes'][-1]}")
    n = 1 + max((int(m.group(1)) for p in opcoes.pasta.glob("cancelamento-*.json")
                 if (m := re.fullmatch(r"cancelamento-(\d+)\.json", p.name))), default=0)
    evidencia.gravar(lido | {"saida": saida}, opcoes.pasta / f"cancelamento-{n}.json")
    for outcome in lido["outcomes"]:
        print(f"  - {outcome}")
    if "sandbox_fila_por_limpar" in lido["outcomes"]:
        print("  - ficaram na fila da sandbox pagamentos desta medicao, que nao sao de cobranca nossa: "
              "a reconciliacao alerta-os como orfaos ate ops os tirar")
    print(f"compra_real: cancelamento {'verificado' if saida == 0 else 'NAO verificado'} (cancelamento-{n}.json)")
    return saida


def medir(raiz: Path, opcoes, cluster_de, entrada=None) -> int:
    numeros = _numeros(opcoes.pasta)
    if not numeros or (opcoes.pasta / f"corrida-{numeros[-1]}.json").is_file():
        raise cluster.Recusado("nenhuma corrida aberta: corra `inicio` primeiro")
    numero = numeros[-1]
    vista = _referencia(entrada if opcoes.referencia_stdin else None)
    c, configuracao = _sessao(raiz, opcoes, cluster_de)
    aberta = evidencia.ler(opcoes.pasta / f"corrida-{numero}.inicio.json")
    achados = aberta.get("achados", []) + _conferencia(raiz, c, opcoes.imagens)
    # Um sal por medicao: o resumo da referencia que sai do Job nao se parte por forca bruta
    # sem ele, e ele nao sai desta maquina a nao ser no argumento do Job, que se apaga.
    sal = secrets.token_hex(16)
    medido = cluster.ler_base(raiz, c, configuracao, opcoes.imagens, "medir", aberta["desde"], sal)
    encomenda = medido.get("encomenda") or {}
    # A referencia compara-se aqui e sai: na pasta fica o booleano, nunca o resumo.
    resumos = encomenda.pop("referencias_pagas", [])
    referencia_vista = None if vista is None or not medido.get("encomenda") else base.resumo(vista, sal) in resumos
    veredicto = classificar.classificar_corrida(aberta, medido, achados, referencia_vista, opcoes.indisponivel,
                                                opcoes.dados_reais)
    registo = {
        "corrida": numero, "medido": medido, "achados": achados, "referencia_vista_igual": referencia_vista,
        "indisponivel": opcoes.indisponivel, "dados_reais": opcoes.dados_reais, "commit": _commit(raiz),
        "veredicto": veredicto.como_dict(),
    }
    evidencia.gravar(registo, opcoes.pasta / f"corrida-{numero}.json")
    for razao in veredicto.razoes:
        print(f"  - {razao}")
    print(f"compra_real: corrida {numero}: {veredicto.estado}")
    return 0 if veredicto.estado == classificar.VERDE else 1


def exportar(opcoes) -> int:
    """A campanha, pela ordem das corridas. Uma corrida aberta e nao medida conta, vermelha."""
    pasta = opcoes.pasta
    conferencia = pasta / "conferencia.json"
    saude_ = evidencia.ler(pasta / "saude.json") if (pasta / "saude.json").is_file() else {}
    corridas, linhas = [], []
    numeros = _numeros(pasta)
    if numeros != list(range(1, len(numeros) + 1)):
        # Uma corrida apagada da pasta muda o estado da campanha: o buraco e um achado.
        corridas.append(classificar.Veredicto(classificar.INVALIDO, (
            f"a numeracao das corridas tem buracos: {numeros}",)))
    for n in numeros:
        aberta = evidencia.ler(pasta / f"corrida-{n}.inicio.json")
        medida = pasta / f"corrida-{n}.json"
        registo = evidencia.ler(medida) if medida.is_file() else None
        if registo is None:
            veredicto = classificar.classificar_corrida(aberta, None, [], None, None)
        else:
            veredicto = classificar.Veredicto(registo["veredicto"]["estado"], tuple(registo["veredicto"]["razoes"]))
        corridas.append(veredicto)
        linhas.append(_linha(n, aberta, registo, veredicto))
    campanha = classificar.classificar_campanha(corridas, saude_.get("estado"), conferencia.is_file()
                                                and not evidencia.ler(conferencia).get("achados"))
    exportado = {
        "campanha": campanha.como_dict(),
        "saude": saude_,
        "corridas": linhas,
        "nao_provado": NAO_PROVADO,
    }
    evidencia.gravar(exportado, opcoes.saida)
    print(f"compra_real: campanha {campanha.estado} ({len(corridas)} corrida(s)); escrita em {opcoes.saida.name}")
    return 0 if campanha.estado == classificar.VERDE else 1


#: O que a campanha nao prova, mesmo verde (criterio 6 do bloco). Vai em cada exportacao.
NAO_PROVADO = (
    "pagamento real: a sandbox do facilitador simula-o (ADR-L013, P1)",
    "carga", "alta disponibilidade", "backups", "o Vendedor com LLM", "voz", "handoff", "reembolso",
    "a confirmacao do dono (KAM-277, 8A)", "a expiracao automatica da reserva (KAM-277, 9A; KAM-289)",
    "um pagamento com valor diferente: ninguem consome o payment.failed",
    "prod",
)


def _linha(n: int, aberta: dict, registo: dict | None, veredicto: classificar.Veredicto) -> dict:
    """Uma linha da tabela das medicoes: tempos, contagens e identificadores internos."""
    linha = {"corrida": n, "desde": aberta.get("desde"), "commit": aberta.get("commit"), "estado": veredicto.estado,
             "razoes": list(veredicto.razoes)}
    if registo is None:
        return linha
    m = registo["medido"]
    e = m.get("encomenda") or {}
    return linha | {
        "fim": m.get("fim"),
        "primeira_resposta_no_telemovel_s": (m.get("resposta") or {}).get("entregue_no_telemovel_s"),
        "primeira_resposta_aceite_pela_meta_s": (m.get("resposta") or {}).get("aceite_pela_meta_s"),
        "paga_s": e.get("paga_desde_o_pagamento_s"),
        "paga_desde_o_facilitador_s": e.get("paga_desde_o_facilitador_s"),
        "order_id": e.get("order_id"),
        "charge_ids": [c.get("charge_id") for c in e.get("cobrancas", [])],
        "referencia_igual": registo.get("referencia_vista_igual"),
        "referencia_na_mensagem": e.get("referencia_na_mensagem"),
        "avisos_de_paga": e.get("avisos_de_paga"),
        "avisos_de_paga_enviados": e.get("avisos_de_paga_enviados"),
        "order_paid": e.get("order_paid"),
        "stock": {sku: v.get("disponivel") for sku, v in (m.get("stock") or {}).items()},
        "ledger": e.get("ledger", []),
        "auditoria": m.get("auditoria", {}),
        "v_transfer_audit": m.get("v_transfer_audit", {}),
        "chamadas_a_modelos": m.get("chamadas_a_modelos"),
    }


def varrer(opcoes) -> int:
    achados = evidencia.varrer_ficheiros(opcoes.ficheiros)
    for a in achados:
        print(f"  - {a}")
    print(f"compra_real: {len(achados)} achado(s) com forma de dado pessoal" if achados else "compra_real: limpo")
    return 1 if achados else 0


def _uuid(texto: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", texto):
        raise argparse.ArgumentTypeError("um uuid em minusculas")
    return texto


def analisador() -> argparse.ArgumentParser:
    a = argparse.ArgumentParser(prog="compra_real", description=__doc__.splitlines()[0])
    a.add_argument("--root", type=Path, default=Path("."))
    sub = a.add_subparsers(dest="comando", required=True)
    no_cluster = {}
    for nome, ajuda in (("conferir", "nenhuma peca emulada"), ("saude", "prontos e sem reinicios"),
                        ("inicio", "abre uma corrida"), ("pagar", "o pagamento simulado na sandbox"),
                        ("medir", "fecha e classifica a corrida aberta"),
                        ("cancelamento", "a rota do cancelamento, medida na sandbox")):
        p = sub.add_parser(nome, help=ajuda)
        p.add_argument("--ambiente", required=True)
        p.add_argument("--kubeconfig", type=Path, required=True)
        p.add_argument("--contexto", required=True)
        p.add_argument("--pasta", type=Path, required=True, help="a da campanha, fora do repositorio")
        p.add_argument("--imagens", type=Path, help="por omissao, o do comando das imagens (KAM-271)")
        p.add_argument("--espera", type=int, default=900)
        no_cluster[nome] = p
    no_cluster["saude"].add_argument("--minutos", type=float, default=cluster.MINUTOS_DE_SAUDE)
    no_cluster["pagar"].add_argument("--cobranca", type=_uuid,
                                     help="a cobranca a pagar, quando a loja tem mais do que uma pagavel")
    no_cluster["medir"].add_argument("--referencia-stdin", action="store_true",
                                     help="a referencia que quem testa viu no telemovel, pela entrada")
    no_cluster["medir"].add_argument("--indisponivel", choices=classificar.INDISPONIVEIS)
    no_cluster["medir"].add_argument("--dados-reais", action="store_true",
                                     help="quem testa diz que entraram dados reais de loja: a corrida e invalida")
    e = sub.add_parser("exportar", help="a campanha classificada, sem dados pessoais")
    e.add_argument("--pasta", type=Path, required=True)
    e.add_argument("--saida", type=Path, required=True)
    v = sub.add_parser("varrer", help="procura dados pessoais na evidencia arquivada")
    v.add_argument("ficheiros", type=Path, nargs="+")
    return a


def main(argv: list[str] | None = None, cluster_de=aplicar.Cluster, entrada=None) -> int:
    opcoes = analisador().parse_args(argv)
    raiz = opcoes.root.resolve()
    try:
        if opcoes.comando == "exportar":
            return exportar(opcoes)
        if opcoes.comando == "varrer":
            return varrer(opcoes)
        if _dentro_de_um_repositorio(opcoes.pasta):
            raise cluster.Recusado("a --pasta da campanha fica fora de qualquer repositorio")
        if opcoes.comando == "conferir":
            return conferir(raiz, opcoes, cluster_de)
        if opcoes.comando == "saude":
            return saude(raiz, opcoes, cluster_de)
        if opcoes.comando == "inicio":
            return inicio(raiz, opcoes, cluster_de)
        if opcoes.comando == "pagar":
            return pagar(raiz, opcoes, cluster_de)
        if opcoes.comando == "cancelamento":
            return cancelamento(raiz, opcoes, cluster_de)
        return medir(raiz, opcoes, cluster_de, entrada if entrada is not None else sys.stdin)
    except (cluster.Recusado, evidencia.EvidenciaRecusada) as erro:
        print(f"compra_real: {erro}", file=sys.stderr)
        return 2
    except (aplicar.Falhou, cluster._Passo.Falha) as erro:
        print(f"compra_real: {aplicar.redigir(str(erro))}", file=sys.stderr)
        return 1
