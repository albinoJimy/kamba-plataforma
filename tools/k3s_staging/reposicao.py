"""O stock da loja de ensaio, reposto antes de cada medicao de um lote (KAM-486).

Cada compra de uma medicao prende unidades que a base nao deixa libertar: a 2026-12-25 o sexto lote esgotou o
`stg-carregador`, e a `textos-da-compra` falhou por isso. O `UPDATE` e o do `semear_catalogo` de `db/loja_staging.py`, sobre
os artigos dele que estao publicados: **so sobe** a quantidade, ate haver `DISPONIVEL` livres, e nao toca nas reservas.
Escreve-se na base e nao pelo COM: assim nao fica como acto do dono, nem emite evento que lhe mande um aviso.

O texto do guiao corre no no, no **Python 3.8** dele, pelo `ssh`.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from . import aplicar, gerar, jornada, valores

#: As unidades livres com que cada medicao comeca. *Proposta*: o `STOCK` de `db/loja_staging.py`.
DISPONIVEL = 20
#: O prefixo dos artigos da loja de ensaio (`OFERTAS`). O `med-390-rascunho` que a `stock` deixa fica de fora.
PREFIXO = "stg-"
#: Quantos `OFERTAS` tem. Com menos publicados, um que falta partia a medicao que o compra.
ARTIGOS = 9
TEMPO_S = 180
MARCA = "kamba-reposicao:"

#: Se o `ssh` cair, o `psql` no Pod nao fica a espera de um trinco para escrever por cima da medicao de outra pessoa.
PRAZOS = "SET lock_timeout = '10s'; SET statement_timeout = '30s';"
#: Uma so instrucao: devolve quantos artigos ha e quais subiram. Tranca por SKU, como o COM: fora de ordem, uma encomenda
#: de dois artigos a meio dava *deadlock*.
SQL = f"""
WITH da_loja AS (
  SELECT sku FROM platform.offer_terms
   WHERE tenant_id = '{jornada.TENANT}' AND starts_with(sku, '{PREFIXO}') AND estado = 'publicado' AND deleted_at IS NULL
   ORDER BY sku FOR UPDATE
), subiu AS (
  UPDATE platform.offer_terms o SET stock_quantidade = o.stock_reservada + {DISPONIVEL}
    FROM da_loja d
   WHERE o.tenant_id = '{jornada.TENANT}' AND o.sku = d.sku
     AND (o.stock_quantidade IS NULL OR o.stock_quantidade - o.stock_reservada < {DISPONIVEL})
  RETURNING o.sku
)
SELECT (SELECT count(*) FROM da_loja), coalesce((SELECT string_agg(sku, ',' ORDER BY sku) FROM subiu), '');
"""

GUIAO = r'''
import json, subprocess, sys
e = json.loads(@ESPEC@)
feito = subprocess.run(e["kubectl"] + ["-n", e["espaco"], "exec", "-i", "deployment/postgres", "--", "psql", "-U", e["admin"],
                       "-d", e["base"], "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=terse", "-qAt", "-F", "|"],
                       input=e["sql"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
if feito.returncode != 0:
    # A ultima linha e a do `kubectl` («command terminated»), e nao diz porque.
    sys.exit("a base recusou: " + ([l for l in feito.stderr.splitlines() if "ERROR" in l] or ["codigo %d" % feito.returncode])[0][:200])
print(@MARCA@ + feito.stdout.strip())
'''


def guiao(kubectl: list[str], configuracao: dict[str, str]) -> str:
    espec = json.dumps({"kubectl": kubectl, "espaco": gerar.ESPACO, "admin": configuracao["POSTGRES_USER"],
                        "base": configuracao["KAMBA_DB_NAME"], "sql": PRAZOS + SQL})
    return GUIAO.replace("@ESPEC@", repr(espec)).replace("@MARCA@", repr(MARCA))


def repor(raiz: Path, opcoes, transporte: list[str] | None = None, correr=subprocess.run) -> list[str]:
    """Os artigos que subiram. `Recusado` se nao se soube que ficou reposto: sem isso nao se mede."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    texto = guiao(["k3s", "kubectl"], valores.Configuracao(raiz).valores)
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    try:
        feito = correr(transporte, input=texto, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TEMPO_S)
    except subprocess.TimeoutExpired:
        raise aplicar.Recusado("a reposicao do stock: o no nao respondeu a tempo") from None
    respostas = [x.removeprefix(MARCA).split("|") for x in feito.stdout.splitlines() if x.startswith(MARCA)]
    if feito.returncode != 0 or len(respostas) != 1 or len(respostas[0]) != 2:
        erros = [x for x in feito.stderr.splitlines() if x.strip() and "post-quantum" not in x]
        raise aplicar.Recusado("a reposicao do stock falhou: " + (aplicar.redigir(erros[-1])[:300] if erros else "sem resposta"))
    artigos, subiram = respostas[0]
    if not artigos.isdigit() or int(artigos) < ARTIGOS:
        raise aplicar.Recusado(f"a reposicao do stock: ha {artigos[:9]} artigos publicados, e a loja de ensaio tem {ARTIGOS}; corra o `semear` da loja")
    return [x for x in subiram.split(",") if x]
