"""O ensaio negativo do gate 5 (KAM-335, criterio 3).

    python db/gate5_negativo.py

Sem um dos contentores, ou com as variaveis de ligacao vazias, o gate 5 tem de
dar **vermelho** — nao verde, nem «saltado». Um gate de integracao que passasse
sem base, sem fila ou sem armazenamento media o ambiente e nao os servicos, e
ninguem daria por isso: o verde de um gate que nao falha fechado e igual ao de
um que passou.

Corre **antes** da suite positiva, em cada `make ci-5`, pela razao dos canarios
dos gates 3b, 9 e 11: uma prova de que o gate morde que so corresse no dia em
que se escreveu deixava de provar no primeiro PR que mexesse no trinco. Cinco
casos, e cada um exige um codigo de saida **diferente de zero**:

1. a suite dos servicos com as variaveis de ligacao **vazias** (base e fila);
2. a suite dos servicos com a base de pe e **sem o contentor da fila**;
3. a bateria Python do armazenamento com as variaveis `KAMBA_STORAGE_*` vazias;
4. a bateria TypeScript do armazenamento com as mesmas variaveis vazias;
5. a bateria Python do armazenamento com as variaveis dadas e **sem o
   contentor**: o *endpoint* aponta para uma porta onde ninguem escuta.

O caso 2 e o unico que levanta um contentor (o PostgreSQL, pelo `gate_bd.py`,
que o apaga no fim). A suite verifica a fila **antes** de aplicar migracoes ou
arrancar processos, pelo que o caso custa o arranque da base e pouco mais.

Vermelho **pela razao certa**: cada caso tem uma marca que a saida tem de
trazer (o nome da variavel em falta, a ligacao recusada). Um codigo diferente de
zero sem a marca — um erro de *import*, a base que nao arrancou no caso 2, um
filtro que nao casa nenhum teste — nao prova a guarda que o caso diz provar, e
conta como falha do ensaio.

Sai com 0 se os cinco derem vermelho pela razao certa; com 1 se algum der verde
ou vermelho por outra razao, que e um gate cuja guarda nao esta provada; com 2 se
nao conseguiu correr (sem Docker).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent
RAIZ = DB.parent
sys.path.insert(0, str(DB))
sys.path.insert(0, str(RAIZ / "infra" / "storage"))

import gate_bd  # noqa: E402

SUITE = "tests_integracao"

#: As variaveis de ligacao que a suite dos servicos le. Vazias, e nao ausentes:
#: «vazia» e a letra do criterio, e e o caso mais traicoeiro — uma ausencia da
#: `KeyError` em qualquer lado, uma cadeia vazia pode passar por valor.
LIGACAO_DOS_SERVICOS = (
    "KAMBA_DB_HOST",
    "KAMBA_DB_PORT",
    "KAMBA_DB_NAME",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "KAMBA_FILA_HOST",
    "KAMBA_FILA_PORT",
    "KAMBA_QUEUE_URL",
    "KAMBA_GATE_REDE",
    "KAMBA_GATE_FILA",
    "KAMBA_DB_HOST_NA_REDE",
)

LIGACAO_DO_ARMAZENAMENTO = (
    "KAMBA_STORAGE_ENDPOINT",
    "KAMBA_STORAGE_BUCKET",
    "KAMBA_STORAGE_REGION",
    "KAMBA_STORAGE_DESTINO_COUNTRY",
    "KAMBA_STORAGE_DESTINO_PROVIDER",
    "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID",
    "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY",
)

#: Um caso nao pode pendurar o gate: passar disto conta como «nao falhou
#: fechado», porque um gate que espera para sempre tambem nao diz vermelho.
LIMITE = 300


def _vazias(nomes: tuple[str, ...]) -> dict[str, str]:
    ambiente = dict(os.environ)
    ambiente.update({nome: "" for nome in nomes})
    return ambiente


#: O que corre um caso: o codigo de saida e o que ele escreveu.
Resultado = tuple[int, str]


def _codigo(comando: list[str], ambiente: dict[str, str], cwd: Path) -> Resultado:
    try:
        feito = subprocess.run(
            comando,
            cwd=cwd,
            env=ambiente,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=LIMITE,
        )
    except subprocess.TimeoutExpired:
        return 0, f"passou de {LIMITE}s"
    return feito.returncode, feito.stdout + feito.stderr


def caso_sem_variaveis_dos_servicos() -> Resultado:
    return _codigo(
        [sys.executable, "correr_suite.py", SUITE],
        _vazias(LIGACAO_DOS_SERVICOS),
        DB,
    )


def caso_sem_a_fila() -> Resultado:
    # Tira-se a fila do ambiente deste processo antes de o `gate_bd` o copiar:
    # um `KAMBA_FILA_PORT` herdado de quem chama fazia o caso medir outra fila.
    for nome in ("KAMBA_FILA_HOST", "KAMBA_FILA_PORT", "KAMBA_QUEUE_URL",
                 "KAMBA_GATE_FILA", "KAMBA_GATE_REDE"):
        os.environ.pop(nome, None)

    # A saida guarda-se ao lado: o `gate_bd` devolve so o codigo, e um 2 dele
    # (a base que nao arrancou) chega aqui sem saida nenhuma, e logo sem a marca.
    saida: list[str] = []

    def correr(ambiente: dict[str, str], suite: str) -> int:
        codigo, texto = _codigo([sys.executable, "correr_suite.py", suite], ambiente, DB)
        saida.append(texto)
        return codigo

    return gate_bd.com_contentor(SUITE, com_fila=False, correr=correr), "".join(saida)


def _bateria_python(ambiente: dict[str, str], filtro: str | None = None) -> Resultado:
    testes = RAIZ / "libs" / "py-core" / "tests" / "integracao"
    comando = [sys.executable, "-m", "unittest", "discover", "-s", str(testes), "-t", str(testes)]
    if filtro:
        comando += ["-k", filtro]
    ambiente = {**ambiente, "PYTHONPATH": str(RAIZ / "libs" / "py-core" / "src")}
    return _codigo(comando, ambiente, RAIZ)


def caso_armazenamento_python_sem_variaveis() -> Resultado:
    return _bateria_python(_vazias(LIGACAO_DO_ARMAZENAMENTO))


def caso_armazenamento_typescript_sem_variaveis() -> Resultado:
    import contrato

    ambiente = _vazias(LIGACAO_DO_ARMAZENAMENTO)
    # Sem `node`, o `comando_ts` corre a suite num contentor e reescreve o
    # *endpoint* para o anfitriao; repoe-se vazio depois, que e o caso.
    comando, ambiente_ts = contrato.comando_ts("", 0, ambiente)
    ambiente_ts["KAMBA_STORAGE_ENDPOINT"] = ""
    return _codigo(comando, ambiente_ts, contrato.TS_PACOTE)


def caso_armazenamento_sem_o_contentor() -> Resultado:
    import contrato

    porta = contrato.porta_livre()
    ambiente = dict(os.environ)
    ambiente.update(
        {
            "KAMBA_ENV": "dev",
            "KAMBA_STORAGE_ENDPOINT": f"http://127.0.0.1:{porta}",
            "KAMBA_STORAGE_BUCKET": contrato.BUCKET,
            "KAMBA_STORAGE_REGION": contrato.REGIAO,
            "KAMBA_STORAGE_DESTINO_COUNTRY": "AO",
            "KAMBA_STORAGE_DESTINO_PROVIDER": "seaweedfs_contrato",
            "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID": "kamba-negativo",
            "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY": "kamba-negativo-sem-servidor",
            "KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID": "kamba-negativo-painel",
            "KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY": "kamba-negativo-painel",
        }
    )
    # So a escrita de interoperabilidade: um pedido que nao chega a ninguem
    # chega para o caso, e a bateria inteira contra uma porta fechada so
    # repetia a mesma recusa umas dezenas de vezes.
    return _bateria_python(ambiente, "InteropEscreve")


#: (titulo, caso, marca). A marca e o texto da guarda que o caso prova: a
#: mensagem do `exigir_ambiente` (`tests_integracao/base.py`), a do `ler_config`
#: do armazenamento nas duas linguagens, e a ligacao recusada.
CASOS = (
    ("suite dos servicos com as variaveis de ligacao vazias",
     caso_sem_variaveis_dos_servicos, "KAMBA_DB_HOST, KAMBA_DB_PORT"),
    ("suite dos servicos sem o contentor da fila",
     caso_sem_a_fila, "faltam: KAMBA_FILA_PORT"),
    ("armazenamento (Python) com as variaveis vazias",
     caso_armazenamento_python_sem_variaveis, "KAMBA_STORAGE_ENDPOINT em falta"),
    ("armazenamento (TypeScript) com as variaveis vazias",
     caso_armazenamento_typescript_sem_variaveis, "KAMBA_STORAGE_ENDPOINT em falta"),
    ("armazenamento (Python) sem o contentor",
     caso_armazenamento_sem_o_contentor, "ConnectionRefusedError"),
)


def veredicto(codigo: int, saida: str, marca: str) -> str | None:
    """`None` se o caso deu vermelho pela razao certa; senao, o que correu mal."""
    if codigo == 0:
        return "VERDE: nao falha fechado"
    if marca not in saida:
        return f"vermelho sem a marca {marca!r}: a guarda nao ficou provada"
    return None


def main() -> int:
    if shutil.which("docker") is None:
        print("gate 5, ensaio negativo: falta o docker", file=sys.stderr)
        return 2
    print("==> gate 5: ensaio negativo (cada caso tem de dar vermelho)", flush=True)
    maus = []
    for titulo, caso, marca in CASOS:
        codigo, saida = caso()
        problema = veredicto(codigo, saida, marca)
        print(f"    {titulo}: codigo {codigo} - {problema or 'vermelho, como devia'}", flush=True)
        if problema:
            maus.append(titulo)
            # O fim da saida, para quem le o job: so ASCII, que o runner e a
            # consola do Windows nao concordam noutra coisa.
            print(saida[-1500:].encode("ascii", "replace").decode(), file=sys.stderr)
    if maus:
        print(
            f"gate 5: {len(maus)} caso(s) do ensaio negativo nao deram vermelho pela "
            "razao certa; a guarda deles nao esta provada.",
            file=sys.stderr,
        )
        return 1
    print("    os cinco casos dao vermelho, cada um pela sua guarda.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
