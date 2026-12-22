"""Verificacao 3 — nenhuma palavra com dois sentidos (padrao P6).

O defeito: «cancelar» estava nas `PALAVRAS_DE_PARAR` e era tambem o botao e o
cancelamento escrito do carrinho (KAM-343, decisao 4A). Quem queria largar um pedido
revogava o *marketing* e pausava a conversa.

Cada fonte declara uma intencao. Uma palavra — de uma lista, um id de botao ou o titulo
que o cliente le e pode escrever de volta — da achado quando:

- aparece, normalizada, em duas intencoes diferentes; ou
- uma regra escrita (expressao regular) de *outra* intencao a apanha.

As fontes leem-se do codigo, pelo nome da constante: uma fonte que desaparece da
achado, para a verificacao nunca passar em vazio.
"""

from __future__ import annotations

import re
import unicodedata

from lint_cliente import fontes

CODIGO = "palavra_com_dois_sentidos"
PARAR_TS = "packages/core-ts/src/consentimento/parar.ts"
VENDEDOR = "services/agr/src/kamba_agr/verticais/vendedor/leitura.py"
ORCAMENTO = "services/agr/src/kamba_agr/verticais/vendedor/orcamento.py"
SAIDA = "services/agr/src/kamba_agr/saida.py"
CONTRATO_TS = "packages/core-ts/src/consentimento/contrato.ts"

#: (ficheiro, constante, forma, intencao). A forma diz como se le o valor:
#: `palavras` (lista), `regra` (uma expressao), `regras` (pares nome-expressao),
#: `botoes` (mapa id -> titulo), `titulo` (um titulo so). `None` na intencao: vem do valor.
FONTES: tuple[tuple[str, str, str, str | None], ...] = (
    (PARAR_TS, "PALAVRAS_DE_PARAR", "palavras", "parar"),
    (VENDEDOR, "_CANCELAMENTO", "regra", "cancelar"),
    (VENDEDOR, "_REGRAS_DE_INTENCAO", "regras", None),
    (SAIDA, "TITULOS", "botoes", None),
    (SAIDA, "TITULO_DE_CONFIRMACAO", "titulo", "confirmar"),
    (SAIDA, "TITULO_DO_ACEITO", "titulo", "aceitar_orcamento"),
    (ORCAMENTO, "_ACEITO", "regra", "aceitar_orcamento"),
    (CONTRATO_TS, "TITULOS_DOS_BOTOES", "botoes", None),
)

#: O id de um botao -> a intencao que ele quer dizer. Dois botoes que levam a mesma
#: pessoa (o colega do Vendedor e a loja do aviso) sao a mesma intencao, e um titulo
#: igual entre eles nao e defeito. Um id fora daqui e uma intencao propria.
#: As palavras que o cliente escreve com o sentido de todos os dias, e esse sentido. Sem
#: esta lista, «sair» de volta ao PARAR passava: nenhuma fonte do codigo lhe da outro
#: sentido (revisao adversarial, achado 3). E a outra metade do defeito da decisao 4A.
SENTIDO_CORRENTE = {
    "sair": "sair",
    "cancelar": "cancelar",
    "desistir": "cancelar",
    "anular": "cancelar",
    "nao": "negar",
    "chega": "chega",
}
#: Os titulos do menu degradado (`ROTULO_DA_OPCAO`) nao sao fonte: sao os `menu:*` do
#: `TITULOS`, e um ensaio do AGR confronta-os (`test_os_rotulos_do_menu_sao_os_do_modo_degradado`).

EQUIVALENTES = {
    "falar_com_humano": "humano",
    "menu:humano": "humano",
    "falar_com_a_loja": "humano",
    "menu:pedido": "encomenda",
    "menu:loja": "info_loja",
    "cancelar": "cancelar",
}


def normalizar(texto: str) -> str:
    """A mesma do `normalizar` do `parar.ts`: sem acentos, minusculas, sem pontuacao."""
    sem = "".join(c for c in unicodedata.normalize("NFD", texto) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s]|_", " ", sem.lower()).split())


def _ler(arvore: dict[str, str]) -> tuple[list[tuple[str, str, str]], list[tuple[str, re.Pattern[str], str]], list[str]]:
    palavras: list[tuple[str, str, str]] = [  # (normalizada, intencao, origem)
        (p, i, "o sentido corrente (`SENTIDO_CORRENTE`)") for p, i in SENTIDO_CORRENTE.items()
    ]
    regras: list[tuple[str, re.Pattern[str], str]] = []
    achados: list[str] = []
    lidas: dict[str, dict] = {}
    for rel, nome, forma, intencao in FONTES:
        if rel not in lidas:
            lidas[rel] = fontes.constantes(rel, arvore.get(rel, ""))
        linha, valor = lidas[rel].get(nome, (None, None))
        origem = f"{rel}:{linha} `{nome}`"
        try:
            if forma == "palavras" and isinstance(valor, (list, tuple)):
                palavras += [(normalizar(str(p)), str(intencao), origem) for p in valor]
            elif forma == "regra" and isinstance(valor, str):
                regras.append((str(intencao), re.compile(valor, re.IGNORECASE), origem))
            elif forma == "regras" and isinstance(valor, (list, tuple)):
                regras += [(str(n), re.compile(str(p), re.IGNORECASE), origem) for n, p in valor]
            elif forma == "botoes" and isinstance(valor, dict):
                for ident, titulo in valor.items():
                    dela = EQUIVALENTES.get(str(ident), f"botao:{ident}")
                    palavras += [(normalizar(str(ident)), dela, origem), (normalizar(str(titulo)), dela, origem)]
            elif forma == "titulo" and isinstance(valor, str):
                palavras.append((normalizar(valor), str(intencao), origem))
            else:
                raise ValueError(nome)
        except (ValueError, TypeError, re.error):
            achados.append(f"{rel} fonte_desaparecida: `{nome}` nao existe, ou mudou de forma ({forma})")
    return palavras, regras, achados


def verificar(arvore: dict[str, str]) -> list[str]:
    palavras, regras, achados = _ler(arvore)
    vistos: set[tuple[str, frozenset[str]]] = set()
    por_palavra: dict[str, dict[str, str]] = {}
    for palavra, intencao, origem in palavras:
        por_palavra.setdefault(palavra, {}).setdefault(intencao, origem)
    for palavra, dela in sorted(por_palavra.items()):
        if len(dela) > 1:
            vistos.add((palavra, frozenset(dela)))
            achados.append(f"{CODIGO}: «{palavra}» e {' e '.join(f'{i} ({o})' for i, o in sorted(dela.items()))}")
    for palavra, intencao, origem in palavras:
        for outra, regra, de_onde in regras:
            chave = (palavra, frozenset({intencao, outra}))
            if outra != intencao and regra.search(palavra) and chave not in vistos:
                vistos.add(chave)
                achados.append(f"{CODIGO}: «{palavra}» e {intencao} ({origem}) e a regra de {outra} apanha-a ({de_onde})")
    return achados


#: O canario: o defeito de 2026-12-14, «cancelar» e «sair» de volta as palavras do PARAR.
CANARIO = {
    PARAR_TS: 'export const PALAVRAS_DE_PARAR = ["parar", "stop", "cancelar", "sair"] as const;\n',
    VENDEDOR: (
        '_CANCELAMENTO: Final = re.compile(r"\\b(?:cancela\\w*|desist\\w*)\\b", re.IGNORECASE)\n'
        '_REGRAS_DE_INTENCAO: Final = (("humano", r"\\bfalar com (?:um |a )?(?:colega|loja)\\b"),)\n'
    ),
    ORCAMENTO: '_ACEITO: Final = re.compile(r"\\b(?:aceito|aceite)\\b")\n',
    SAIDA: 'TITULOS: Final = {"cancelar": "Cancelar", "falar_com_humano": "Falar com um colega"}\n'
    'TITULO_DE_CONFIRMACAO: Final = "Confirmar"\nTITULO_DO_ACEITO: Final = "Aceito"\n',
    CONTRATO_TS: 'export const TITULOS_DOS_BOTOES = { continuar: "Continuar", falar_com_a_loja: "Falar com a loja" };\n',
}
CANARIO_ESPERADO = 2
