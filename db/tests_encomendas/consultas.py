"""As consultas do modulo `orders`, lidas do proprio TypeScript.

**Nao sao uma copia.** Uma copia prova que a copia funciona: a revisao
adversarial do KAM-009 descobriu que o SQL das bibliotecas nunca corria contra
uma base, e o `SQL_PERIODO` tinha um defeito real que ninguem media. O
`db/tests_servicos/`, o `db/tests_produtos/` e esta suite exercitam o texto que
o modulo envia.

O instrumento e o `ConsultaDoTypeScript` de `db/tests/base.py`, que guarda a
**ordem** dos marcadores `$n` e reordena os argumentos — o `pg8000` nao tem `$n`,
tem `%s`, e liga-os pela ordem em que aparecem no texto. Quem chama escreve os
argumentos **pela numeracao do documento** (`$1` primeiro, qualquer que seja o
sitio onde apareca).

A ordem crescente nao e alcancavel aqui, pela razao que o
`db/tests_produtos/consultas.py` escreve: num `UPDATE` a clausula `SET` vem antes
do `WHERE`, e o repo-base do KAM-042 exige `tenant_id = $1` depois do primeiro
`WHERE` — pelo que os marcadores do `SET` aparecem antes do `$1`, sempre.

## Os tres `INSERT` do modulo nao estao aqui

A linha de `order_state_log`, o espelho novo e a divergencia aberta entram por
`repo.inserirNoTenant`, que **constroi** o `INSERT` com a coluna do filtro. Nao
ha constante para ler, e por isso esta suite escreve os tres `INSERT` ela
propria. O que isso custa esta dito: o texto do `INSERT` do modulo nao e
exercitado aqui — e exercitado pela suite do proprio repo-base, que e quem o
constroi.
"""

from __future__ import annotations

from pathlib import Path

from tests.base import ConsultaDoTypeScript

#: O ficheiro do modulo. Tres niveis acima de `db/tests_encomendas/`.
MODULO = (
    Path(__file__).resolve().parents[2]
    / "services"
    / "com"
    / "src"
    / "orders"
    / "consultas.ts"
)


#: O ficheiro das reservas (KAM-045). Modulo proprio e nao uma secao do
#: `orders/consultas.ts`: as reservas sao do `reservations/`, como os
#: *Detalhes Tecnicos* do bloco KAM-045 escrevem.
MODULO_DAS_RESERVAS = (
    Path(__file__).resolve().parents[2]
    / "services"
    / "com"
    / "src"
    / "reservations"
    / "consultas.ts"
)


def exigir(nome: str) -> ConsultaDoTypeScript:
    """A constante do modulo, pronta para o `pg8000`. Falha se nao existir."""
    return ConsultaDoTypeScript(nome, ficheiro=MODULO)


def exigir_das_reservas(nome: str) -> ConsultaDoTypeScript:
    """O mesmo, do modulo `reservations` (KAM-045)."""
    return ConsultaDoTypeScript(nome, ficheiro=MODULO_DAS_RESERVAS)


SQL_LER = exigir("SQL_LER")
SQL_TRANSITAR = exigir("SQL_TRANSITAR")
SQL_GRAFO = exigir("SQL_GRAFO")
SQL_FECHAR_DIVERGENCIA = exigir("SQL_FECHAR_DIVERGENCIA")
SQL_DIVERGENCIAS_ABERTAS = exigir("SQL_DIVERGENCIAS_ABERTAS")
SQL_EMITIR = exigir("SQL_EMITIR")

# As oito do KAM-046: a saga do recibo de intencao e o fluxo do dono. Corridas
# em `test_idempotencia.py`, contra o mesmo motor e com o mesmo texto.
SQL_LER_INTENCAO = exigir("SQL_LER_INTENCAO")
SQL_CONCLUIR_INTENCAO = exigir("SQL_CONCLUIR_INTENCAO")
SQL_FALHAR_INTENCAO = exigir("SQL_FALHAR_INTENCAO")
SQL_RETOMAR_INTENCAO = exigir("SQL_RETOMAR_INTENCAO")
SQL_PEDIDO_POR_PAGAR = exigir("SQL_PEDIDO_POR_PAGAR")
SQL_CONFIRMACAO_DO_DONO = exigir("SQL_CONFIRMACAO_DO_DONO")
SQL_LER_CONFIRMACAO = exigir("SQL_LER_CONFIRMACAO")
# KAM-280: a leitura do varrimento do prazo do dono, em `test_prazo_do_dono.py`.
SQL_PRAZOS_DO_DONO_VENCIDOS = exigir("SQL_PRAZOS_DO_DONO_VENCIDOS")
#: KAM-289 (2A): o cancelamento por prazo da encomenda sem cobranca.
SQL_ENCOMENDAS_SEM_REFERENCIA = exigir("SQL_ENCOMENDAS_SEM_REFERENCIA")
SQL_COBRANCA_DA_ENCOMENDA_EXISTE = exigir("SQL_COBRANCA_DA_ENCOMENDA_EXISTE")
SQL_ENCOMENDA_DA_CHAVE = exigir("SQL_ENCOMENDA_DA_CHAVE")

# As duas leituras da porta (KAM-178), exercitadas em `test_leitura.py`. O
# `SQL_LISTAR` e a unica cadeia deste modulo com `COALESCE` do lado esquerdo de
# uma igualdade e com comparacao de linhas, e nenhuma das duas se prova lendo.
SQL_VISTA = exigir("SQL_VISTA")
SQL_VISTA_POR_NUMERO = exigir("SQL_VISTA_POR_NUMERO")
SQL_LISTAR = exigir("SQL_LISTAR")
SQL_MEIO_DA_ENCOMENDA = ConsultaDoTypeScript(
    "SQL_MEIO_DA_ENCOMENDA", ficheiro=MODULO.parents[1] / "meios" / "mudanca.ts"
)

# As cinco do KAM-050, exercitadas em `test_excepcoes.py`: a marca da excepcao,
# a linha de auditoria do reembolso e as tres do *savepoint* da re-reserva.
SQL_MARCAR_EXCEPCAO = exigir("SQL_MARCAR_EXCEPCAO")
SQL_AUDITAR_REEMBOLSO = exigir("SQL_AUDITAR_REEMBOLSO")
SQL_ABRIR_RERESERVA = exigir("SQL_ABRIR_RERESERVA")
SQL_DESFAZER_RERESERVA = exigir("SQL_DESFAZER_RERESERVA")
SQL_FECHAR_RERESERVA = exigir("SQL_FECHAR_RERESERVA")
# KAM-279: o recibo falhado sem stock e o *savepoint* da T2 do `createOrder`.
SQL_FALHAR_INTENCAO_SEM_STOCK = exigir("SQL_FALHAR_INTENCAO_SEM_STOCK")
SQL_ABRIR_CRIACAO = exigir("SQL_ABRIR_CRIACAO")
SQL_DESFAZER_CRIACAO = exigir("SQL_DESFAZER_CRIACAO")
SQL_FECHAR_CRIACAO = exigir("SQL_FECHAR_CRIACAO")
SQL_TRANCAR_ENCOMENDA = exigir("SQL_TRANCAR_ENCOMENDA")
SQL_LIGAR_ENTREGA = exigir("SQL_LIGAR_ENTREGA")

# As doze das reservas de stock (KAM-045), do modulo `reservations`. Corridas em
# `test_reservas.py`, `test_expiracao.py` e `test_idempotencia_de_reservas.py`.
SQL_LER_OFERTA = exigir_das_reservas("SQL_LER_OFERTA")
SQL_RESERVAR = exigir_das_reservas("SQL_RESERVAR")
SQL_LIVRES_POR_PONTO = exigir_das_reservas("SQL_LIVRES_POR_PONTO")
SQL_DEVOLVER_STOCK = exigir_das_reservas("SQL_DEVOLVER_STOCK")
SQL_LER_RESERVAS = exigir_das_reservas("SQL_LER_RESERVAS")
SQL_CONSUMIR = exigir_das_reservas("SQL_CONSUMIR")
SQL_TRANCAR_PARA_LIBERTAR = exigir_das_reservas("SQL_TRANCAR_PARA_LIBERTAR")
SQL_TRANCAR_OFERTAS_DA_ENCOMENDA = exigir_das_reservas("SQL_TRANCAR_OFERTAS_DA_ENCOMENDA")
SQL_LIBERTAR = exigir_das_reservas("SQL_LIBERTAR")
SQL_LIBERTAR_UMA = exigir_das_reservas("SQL_LIBERTAR_UMA")
SQL_CONFIRMAR = exigir_das_reservas("SQL_CONFIRMAR")
SQL_ESTENDER = exigir_das_reservas("SQL_ESTENDER")
SQL_VENCIDAS = exigir_das_reservas("SQL_VENCIDAS")
SQL_ACTIVAS_POR_TENANT = exigir_das_reservas("SQL_ACTIVAS_POR_TENANT")
SQL_ATRASO_DA_LIBERTACAO = exigir_das_reservas("SQL_ATRASO_DA_LIBERTACAO")

#: As doze das reservas, para o ensaio de cobertura do contrato **nos dois
#: sentidos**: o `CONSULTAS_DAS_RESERVAS` do TypeScript tem de ter exactamente
#: estes nomes, e cada um tem de ser exercitado por alguma suite.
EXERCITADAS_DAS_RESERVAS = (
    "SQL_LER_OFERTA",
    "SQL_RESERVAR",
    "SQL_LIVRES_POR_PONTO",
    "SQL_DEVOLVER_STOCK",
    "SQL_LER_RESERVAS",
    "SQL_CONSUMIR",
    "SQL_TRANCAR_OFERTAS_DA_ENCOMENDA",
    "SQL_TRANCAR_PARA_LIBERTAR",
    "SQL_LIBERTAR",
    "SQL_LIBERTAR_UMA",
    "SQL_CONFIRMAR",
    "SQL_ESTENDER",
    "SQL_VENCIDAS",
    "SQL_ACTIVAS_POR_TENANT",
    "SQL_ATRASO_DA_LIBERTACAO",
)

#: As que a suite exercita contra a base, para o teste de cobertura do contrato.
#:
#: **Nos dois sentidos**, como o `test_contrato` do KAM-047 e do KAM-043: uma
#: consulta do modulo que ninguem exercite entra sem ser provada, e um nome
#: nesta lista que o modulo nao tenha e uma declaracao morta. Foi assim que o
#: `SQL_GRELHA` do KAM-047 chegou com um defeito que nenhuma bateria tocava.
EXERCITADAS = (
    "SQL_LER",
    "SQL_TRANSITAR",
    "SQL_GRAFO",
    "SQL_FECHAR_DIVERGENCIA",
    "SQL_DIVERGENCIAS_ABERTAS",
    "SQL_EMITIR",
    "SQL_LER_INTENCAO",
    "SQL_CONCLUIR_INTENCAO",
    "SQL_FALHAR_INTENCAO",
    "SQL_RETOMAR_INTENCAO",
    "SQL_PEDIDO_POR_PAGAR",
    "SQL_CONFIRMACAO_DO_DONO",
    "SQL_LER_CONFIRMACAO",
    "SQL_PRAZOS_DO_DONO_VENCIDOS",
    "SQL_ENCOMENDAS_SEM_REFERENCIA",
    "SQL_COBRANCA_DA_ENCOMENDA_EXISTE",
    "SQL_ENCOMENDA_DA_CHAVE",
    "SQL_VISTA",
    "SQL_VISTA_POR_NUMERO",
    "SQL_LISTAR",
    "SQL_MARCAR_EXCEPCAO",
    "SQL_AUDITAR_REEMBOLSO",
    "SQL_ABRIR_RERESERVA",
    "SQL_DESFAZER_RERESERVA",
    "SQL_FECHAR_RERESERVA",
    "SQL_FALHAR_INTENCAO_SEM_STOCK",
    "SQL_ABRIR_CRIACAO",
    "SQL_DESFAZER_CRIACAO",
    "SQL_FECHAR_CRIACAO",
    "SQL_TRANCAR_ENCOMENDA",
    "SQL_LIGAR_ENTREGA",
)
