"""O lexico, o vocabulario e a versao, lidos da base (KAM-062, §4.4 e §5.3).

A normalizacao (`kamba_core.idx.normalizacao`) e pura; este modulo e quem lhe
da as entradas, dentro da transaccao do chamador e **com o contexto de tenant
dele**. Nao ha parametro de tenant em nenhuma consulta daqui: a RLS do
`idx.termo_canonico` deixa ler as entradas globais e as do tenant do contexto, e
a do `idx.search_doc` so as do tenant do contexto.

## A versao, e o que ela diz

O `idx.norm_versao` (revisao `0049`) e um registo so de acrescento: cada
escrita no `idx.termo_canonico` acrescenta uma linha, por gatilho, e diz se
afecta o indice (marca ou unidade) ou so a consulta. Daqui saem dois numeros:

* **`versao`** — a maior de todas. E a `norm_versao` que a consulta devolve, a
  que um documento reindexado grava e a chave do *cache*;
* **`versao_do_indice`** — a maior das que afectam o indice. Um documento com
  `norm_versao` abaixo dela esta desactualizado e o *worker* reindexa-o.

Alterar um sinonimo sobe a primeira e nao a segunda: nenhum documento fica
marcado (criterio 4). Sem linhas, as duas sao **1**, que e a versao com que o
KAM-061 escreveu o indice.

## O vocabulario (§5.3), e a adaptacao

O §5.3 obtem o vocabulario por `ts_stat` sobre o `fts`. O `fts` guarda
**radicais** (`portuguese_stem`), e um *typo* compara-se mal com um radical:
«frigorifico» fica `frigorif`, e a semelhanca de «frigorifco» com ele cai.
Aqui o vocabulario sao as **palavras** dos documentos visiveis do tenant — o
mesmo texto que gera o `fts`, antes do radical —, menos as palavras vazias da
configuracao `idx.kamba_pt` (as que o `fts` descarta). Por isso uma palavra do
vocabulario e uma palavra que o ramo `fts` encontra num documento visivel, e
com o `or` do `q_or` a pergunta corrigida inteira tambem: o «>= 1 candidato
apos correccao» do criterio 5 (a fronteira esta no `normalizacao`).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from .filtros import Conhecidos
from .normalizacao import Lexico, Vocabulario

#: As linhas activas do lexico que o contexto deixa ler (globais e do tenant).
SQL_LER_LEXICO: Final = """
  SELECT tenant_id::text AS tenant_id, tipo, termo, canonico, peso
    FROM idx.termo_canonico
   WHERE activo
   ORDER BY id
"""

#: As duas versoes. Sem linhas, 1 e 1: a versao do KAM-061.
SQL_LER_VERSOES: Final = """
  SELECT COALESCE(max(versao), 1) AS versao,
         COALESCE(max(versao) FILTER (WHERE afecta_indice), 1) AS versao_do_indice
    FROM idx.norm_versao
"""

#: As palavras dos documentos visiveis do tenant do contexto, com a frequencia.
#: Junta `platform.tenants` com `estado = 'ativo'` pela mesma razao da porta
#: `tn` do `idx.candidatos`: um vocabulo de um tenant fechado nao da candidato.
SQL_LER_VOCABULARIO: Final = """
  SELECT w.palavra, count(*)::int AS frequencia
    FROM idx.search_doc d
    JOIN platform.tenants t ON t.id = d.tenant_id AND t.estado = 'ativo'
   CROSS JOIN LATERAL regexp_split_to_table(
           d.nome_norm || ' ' || COALESCE(d.marca_canon, '') || ' '
           || COALESCE(d.categoria_canon, '') || ' ' || d.descr_norm, '\\s+') AS w(palavra)
   WHERE d.visivel
     AND d.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
     AND w.palavra <> ''
     AND to_tsvector('idx.kamba_pt'::regconfig, w.palavra) <> ''::tsvector
   GROUP BY w.palavra
"""


#: O que os produtos visiveis do tenant do contexto tem escrito, e pode ser filtro (KAM-386).
SQL_LER_CONHECIDOS: Final = """
  SELECT DISTINCT x.tipo, x.valor
    FROM idx.search_doc d
    JOIN platform.tenants t ON t.id = d.tenant_id AND t.estado = 'ativo'
   CROSS JOIN LATERAL (
           SELECT 'marca' AS tipo, d.marca_canon AS valor
           UNION ALL SELECT 'categoria', d.categoria_canon
           UNION ALL SELECT 'caracteristica', unnest(d.caracteristicas_canon)
           UNION ALL SELECT 'nome', regexp_split_to_table(d.nome_norm, '\\s+')) x
   WHERE d.visivel
     AND d.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
     AND x.valor IS NOT NULL
"""


#: A marca do indice do tenant do contexto (KAM-386): muda quando se escreve ou se retira um documento.
#: `atualizado_at` e a hora do inicio da transaccao que escreveu: uma que comece antes de outra e
#: acabe depois nao muda a marca, e para essa fica o TTL.
SQL_LER_MARCA_DO_INDICE: Final = """
  SELECT count(*) AS documentos, max(d.atualizado_at) AS ultimo
    FROM idx.search_doc d
   WHERE d.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
"""


#: Sem isto, com 5 000 produtos, 400 dos 500 ms da leitura do vocabulario eram o JIT a compilar uma
#: consulta que corre em 100, e uma loja a importar produtos pagava-os a cada pesquisa. So nesta transaccao.
SQL_SEM_JIT: Final = """
  SELECT set_config('jit', 'off', true)
"""


@dataclass(frozen=True)
class Versoes:
    """As duas versoes do `idx.norm_versao` (ver a nota do modulo)."""

    versao: int
    versao_do_indice: int


def consultar(bd: Any, sql: str, parametros: tuple[object, ...] = ()) -> list[dict[str, Any]]:
    """As linhas de uma leitura, por um `ClienteSql` (KAM-006) ou por um cursor.

    O consumidor de eventos fala por `executar(...).linhas`; a camada de
    resposta, pelo cursor do `tenant_guard.tx`. A leitura e a mesma.
    """
    if hasattr(bd, "executar"):
        return [dict(linha) for linha in bd.executar(sql, parametros).linhas]
    bd.execute(sql, parametros)
    linhas = bd.fetchall()
    nomes = [coluna[0] for coluna in bd.description]
    return [
        dict(linha) if isinstance(linha, dict) else dict(zip(nomes, linha, strict=True))
        for linha in linhas
    ]


def ler_versoes(bd: Any) -> Versoes:
    """As duas versoes, na transaccao do chamador."""
    linha = consultar(bd, SQL_LER_VERSOES)[0]
    return Versoes(int(linha["versao"]), int(linha["versao_do_indice"]))


def ler_lexico(bd: Any, tenant_id: object, versao: int) -> Lexico:
    """O lexico do tenant do contexto, ja com a precedencia aplicada."""
    return Lexico.de_linhas(consultar(bd, SQL_LER_LEXICO), tenant_id, norm_versao=versao)


def ler_vocabulario(bd: Any) -> Vocabulario:
    """O vocabulario do tenant do contexto (§5.3, com a adaptacao da nota)."""
    linhas = consultar(bd, SQL_LER_VOCABULARIO)
    return Vocabulario.de_frequencias({str(l["palavra"]): int(l["frequencia"]) for l in linhas})


#: O TTL do *cache*, em segundos. **Proposta**: o vocabulario muda com o
#: catalogo e nao com a versao, e 60 s e o atraso com que um produto novo passa
#: a corrigir *typos*. O lexico e invalidado pela versao, nao pelo TTL. Com os filtros do pedido
#: (KAM-386) o indice mudado invalida tudo: um valor que o *cache* nao conhece nao filtra.
TTL_DO_CACHE_S: Final = 60.0

#: Quantos tenants o *cache* guarda. **Proposta**: o Piloto tem dezenas.
MAXIMO_DE_TENANTS_NO_CACHE: Final = 256


@dataclass
class _Entrada:
    versao: int
    lexico: Lexico
    vocabulario: Vocabulario
    lido_em: float
    conhecidos: Conhecidos | None = None
    marca: tuple[Any, ...] | None = None


class Cache:
    """Lexico e vocabulario por tenant, com TTL e invalidados pela versao.

    Cada leitura paga **uma** consulta (as versoes); o lexico e o vocabulario so
    se releem quando a versao muda ou o TTL passa. O relogio entra por
    parametro, para o ensaio o controlar.

    Com `a_par_do_indice` (os filtros do KAM-386) paga outra consulta, a marca do indice, e rele
    tudo quando ela muda. Sem isto, o que o dono acabava de escrever na ficha ficava ate 60 s por
    encontrar, com o documento ja no indice.
    """

    def __init__(
        self,
        ttl_s: float = TTL_DO_CACHE_S,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_s = ttl_s
        self._relogio = relogio
        self._por_tenant: dict[str, _Entrada] = {}

    def entradas(
        self, cursor: Any, tenant_id: object, *, a_par_do_indice: bool = False
    ) -> tuple[Lexico, Vocabulario]:
        """O lexico e o vocabulario do tenant, do *cache* ou da base."""
        chave = str(tenant_id)
        versao = ler_versoes(cursor).versao
        # A marca le-se antes do vocabulario: um documento escrito pelo meio rele-se na proxima.
        marca = (
            tuple(consultar(cursor, SQL_LER_MARCA_DO_INDICE)[0].values()) if a_par_do_indice else None
        )
        agora = self._relogio()
        entrada = self._por_tenant.get(chave)
        if (
            entrada is None
            or entrada.versao != versao
            or agora - entrada.lido_em > self._ttl_s
            or (a_par_do_indice and entrada.marca != marca)
        ):
            if a_par_do_indice:
                consultar(cursor, SQL_SEM_JIT)
            entrada = _Entrada(
                versao=versao,
                lexico=ler_lexico(cursor, tenant_id, versao),
                vocabulario=ler_vocabulario(cursor),
                lido_em=agora,
                marca=marca,
            )
            self._por_tenant.pop(chave, None)
            self._por_tenant[chave] = entrada
            # Um tecto, para o *cache* nao crescer com o numero de tenants: sai
            # o lido ha mais tempo (a ordem de insercao do `dict`).
            while len(self._por_tenant) > MAXIMO_DE_TENANTS_NO_CACHE:
                self._por_tenant.pop(next(iter(self._por_tenant)))
        return entrada.lexico, entrada.vocabulario

    def conhecidos(self, cursor: Any, tenant_id: object) -> Conhecidos:
        """O que pode ser filtro nesta loja, lido uma vez por entrada do *cache*.

        Le-se a parte das `entradas`, que correm antes na mesma transaccao: com os filtros
        desligados ninguem paga esta consulta.
        """
        entrada = self._por_tenant.get(str(tenant_id))
        if entrada is not None and entrada.conhecidos is not None:
            return entrada.conhecidos
        # Outro fio pode ter tirado a entrada do *cache* entretanto: le-se, e nao se guarda.
        lexico = entrada.lexico if entrada is not None else self.entradas(cursor, tenant_id)[0]
        vazias = frozenset(p for termo in lexico.do_tipo("stopword") for p in termo if len(termo) == 1)
        conhecidos = Conhecidos.de_valores(
            ((str(l["tipo"]), str(l["valor"])) for l in consultar(cursor, SQL_LER_CONHECIDOS)), vazias
        )
        if entrada is not None:
            entrada.conhecidos = conhecidos
        return conhecidos


#: O *cache* do processo. Um por processo, e nao partilhado entre processos:
#: cada um invalida-o pela versao que le.
CACHE: Final = Cache()
