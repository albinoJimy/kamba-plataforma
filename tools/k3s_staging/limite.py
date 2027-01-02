"""O que a loja de ensaio ainda aceita, lido antes de cada medicao de um lote: o limite diario de confirmacoes (KAM-496) e os
produtos novos, que uma limitacao de Trust & Safety recusa (KAM-528).

A base retem uma confirmacao manual que passe do `manual_daily_max_minor` da loja, e o dia dela e o de Luanda. A 2026-12-25
um dia de medicoes gastou-o, e a `segunda-pessoa` ficou vermelha por isso e nao pelo que mede. **Aqui so se le**: o limite e a
proteccao que a loja verdadeira vai ter, e nao sobe nem se contorna.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from . import aplicar, jornada, reposicao

MARCA = "kamba-limite:"
#: A meia-noite de Luanda, que nao muda de hora.
O_DIA_MUDA = "23:00 UTC"

#: O que cada medicao confirma na loja, em centimos de Kz. Medido, e nao estimado: o G1 corre cada uma e compara
#: (`db/tests_jornadas/test_medicoes.py`). Uma que confirme e nao esteja aqui reprova o `tests/test_limite.py`.
GASTO_MINOR = {
    "avisos-guardados": 600_000,
    "cancelar-encomenda": 600_000,
    "comprovativo-sem-modelo": 600_000,
    "entrega-ao-domicilio": 750_000,
    "fichas-juntas": 600_000,
    "gestao": 600_000,
    "incompletos": 600_000,
    "numerario": 600_000,
    "pagamento": 1_200_000,
    "preparacao": 1_200_000,
    "resposta-no-painel": 1_200_000,
    "retidos": 1_800_000,
    "saida-e-entrega": 2_100_000,
    "segunda-pessoa": 2_400_000,
    "textos-da-compra": 600_000,
}

SQL = f"""
SELECT tecto_diario_minor - soma_do_dia_minor FROM platform.manual_janela('{jornada.TENANT}'::uuid, NULL::uuid);
"""


MARCA_DA_LIMITACAO = "kamba-limitacao:"
#: As medicoes que escrevem um produto novo. Uma que o faca e nao esteja aqui reprova o `tests/test_limite.py`.
CRIAM_PRODUTOS = frozenset({"releitura", "stock", "variantes"})
#: A mesma pergunta que o *trigger* `platform.ts_limitacao_do_catalogo` faz antes de recusar. So se le: nada aqui a levanta.
SQL_DA_LIMITACAO = f"""
SELECT EXISTS (SELECT 1 FROM platform.ts_sanction s
                WHERE s.tenant_id = '{jornada.TENANT}'::uuid AND s.recurso_de IS NULL
                  AND s.passo IN ('limitacao', 'suspensao', 'encerramento')
                  AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction r
                                   WHERE r.tenant_id = s.tenant_id AND r.recurso_de = s.id AND r.recurso_estado = 'provido'));
"""


def falta(raiz: Path, opcoes, transporte: list[str] | None = None, correr=subprocess.run) -> int:
    """Os centimos que a loja ainda pode confirmar hoje. Negativo se o limite desceu depois de gasto."""
    (lido,) = reposicao.na_base(raiz, opcoes, SQL, MARCA, "a leitura do limite diario", 1, transporte, correr)
    if not re.fullmatch(r"-?\d+", lido):
        raise aplicar.Recusado("a leitura do limite diario: a loja nao tem limite, e sem ele a base retem tudo")
    return int(lido)


def limitada(raiz: Path, opcoes, transporte: list[str] | None = None, correr=subprocess.run) -> bool:
    """A base recusa produtos novos a loja de ensaio?"""
    (lido,) = reposicao.na_base(raiz, opcoes, SQL_DA_LIMITACAO, MARCA_DA_LIMITACAO, "a leitura da limitacao", 1, transporte, correr)
    if lido not in ("t", "f"):
        raise aplicar.Recusado("a leitura da limitacao: a base respondeu outra coisa")
    return lido == "t"


def porque_nao_cria(medicao: str, ler) -> str:
    """Vazio se a medicao pode comecar. `ler` so se chama para as que criam produtos."""
    if medicao not in CRIAM_PRODUTOS:
        return ""
    try:
        recusa = ler()
    except (aplicar.Recusado, OSError) as erro:
        print(f"lote: {erro}", file=sys.stderr, flush=True)
        return "não se soube se a loja aceita produtos novos"
    return "a loja está limitada por Trust & Safety, e a base recusa-lhe produtos novos" if recusa else ""


def kz(minor: int) -> str:
    inteiro, resto = divmod(minor, 100)
    return f"{inteiro:,}".replace(",", " ") + (f".{resto:02d}" if resto else "") + " Kz"


def porque_nao_cabe(medicao: str, ler) -> str:
    """Vazio se a medicao pode comecar. `ler` so se chama para as que confirmam pagamentos."""
    precisa = GASTO_MINOR.get(medicao, 0)
    if not precisa:
        return ""
    try:
        resta = ler()
    except (aplicar.Recusado, OSError) as erro:
        # Como na reposicao: a causa fica no registo de quem corre, e o relatorio leva so o que lhe cabe.
        print(f"lote: {erro}", file=sys.stderr, flush=True)
        return "não se soube quanto falta para o limite diário da loja"
    print(f"lote: faltam {kz(max(resta, 0))} para o limite diario da loja, e {medicao} precisa de {kz(precisa)}", flush=True)
    if resta >= precisa:
        return ""
    return f"precisa de {kz(precisa)} e faltam {kz(max(resta, 0))} para o limite diário da loja; o dia muda às {O_DIA_MUDA}"
