"""`python -m kamba_agr.retencao_diaria` — a purga e as particoes, uma volta e sai (KAM-280).

O corpo e o `kamba_core.retencao.jobs.executar` do KAM-071; este ficheiro so o liga, e e
o que faltava para alguem o chamar a horas. Em `staging` chama-o o `CronJob`
`retencao-e-purga`, todos os dias as 03:00 UTC (`infra/k3s/staging/jobs.yaml`, decisao do
fundador de 2026-12-02, opcao A); em `prod` o `CronJob` esta descrito e
parado (`infra/k3s/prod/`, KAM-428), a espera da ordem do fundador.

```text
kamba_batch      a purga, uma transaccao por unidade (o `BYPASSRLS` que os holds exigem)
kamba_migrator   as particoes M+1 e M+2 (`db/particoes.py`, que vai na imagem do AGR)
S3               a midia vencida (`ttl_sto`)
lg               a varredura do checkpointer (`kamba_agr.retencao.varrer`), como delegado
```

**Apaga dados pelos prazos da politica, que ainda sao *propostas*** (`politica.py`); em
`staging` os dados sao sinteticos, e foi isso que se disse ao fundador antes de ele decidir.
O prazo fiscal nao esta verificado, pelo que nada fiscal se apaga (`anos_fiscais=None`).

Saida: **0** a volta correu sem unidade falhada; **1** alguma unidade falhou (o Sev2 do
criterio 5 do KAM-071) ou a volta nao correu; **2** configuracao em falta.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

from kamba_core.retencao import jobs

from . import retencao

#: O nome no registo e no `application_name`.
SERVICO: Final = "retencao-diaria"

VAR_AMBIENTE: Final = "KAMBA_ENV"
VAR_HOST: Final = "KAMBA_DB_HOST"
VAR_PORTA: Final = "KAMBA_DB_PORT"
VAR_BASE: Final = "KAMBA_DB_NAME"
#: A purga.
PAPEL_DO_LOTE: Final = "kamba_batch"
VAR_SENHA_DO_LOTE: Final = "KAMBA_SECRET_DB_BATCH_PASSWORD"
#: As particoes: o dono das tabelas particionadas.
PAPEL_DO_DONO: Final = "kamba_migrator"
VAR_SENHA_DO_DONO: Final = "KAMBA_SECRET_DB_MIGRATOR_PASSWORD"
#: Os segredos do armazenamento, pelo cofre.
SEGREDOS_DO_ARMAZENAMENTO: Final = ("storage_access_key_id", "storage_secret_access_key")

#: A pasta `db/`: na arvore e na imagem (`/app/db`), quatro niveis acima deste ficheiro.
PASTA_DA_BASE: Final = Path(__file__).resolve().parents[4] / "db"


class ConfiguracaoEmFalta(RuntimeError):
    """Falta uma variavel. A mensagem diz qual, e nunca o valor."""


def _exigir(ambiente: Mapping[str, str], nome: str) -> str:
    valor = (ambiente.get(nome) or "").strip()
    if not valor:
        raise ConfiguracaoEmFalta(f"a variavel de ambiente {nome} nao esta definida (ou esta vazia)")
    return valor


def ligador(ambiente: Mapping[str, str], papel: str, var_senha: str) -> Callable[[], Any]:
    """Uma fabrica de ligacoes do `pg8000` com o papel. Confere as variaveis ja, e liga depois."""
    for nome in (VAR_BASE, var_senha):
        _exigir(ambiente, nome)
    porta = ambiente.get(VAR_PORTA, "5432")
    if not porta.isdigit():
        raise ConfiguracaoEmFalta(f"{VAR_PORTA} tem de ser um numero de porta")

    def ligar() -> Any:
        import pg8000.dbapi

        ligacao = pg8000.dbapi.connect(
            user=papel,
            password=_exigir(ambiente, var_senha),
            host=ambiente.get(VAR_HOST, "127.0.0.1"),
            port=int(porta),
            database=_exigir(ambiente, VAR_BASE),
            application_name=f"kamba-{SERVICO}",
        )
        ligacao.autocommit = False
        return ligacao

    return ligar


def gestor_de_particoes(abrir_dono: Callable[[], Any], pasta: Path = PASTA_DA_BASE) -> Any:
    """O `db/particoes.py`, lido da pasta da base. Levanta se a imagem nao o trouxer."""
    if not (pasta / "particoes.py").is_file():
        raise ConfiguracaoEmFalta(f"falta {pasta / 'particoes.py'}: a imagem tem de o copiar")
    if str(pasta) not in sys.path:
        sys.path.insert(0, str(pasta))
    import particoes  # noqa: PLC0415 - so existe com a pasta da base no caminho

    return particoes.GestorDeParticoes(abrir_dono)


def montar(
    ambiente: Mapping[str, str],
    armazenamento: Any,
    *,
    agora: datetime | None = None,
    particoes: Callable[[Callable[[], Any]], Any] = gestor_de_particoes,
) -> jobs.Execucao:
    """A execucao da volta: os dois papeis, o armazenamento, as particoes e o delegado do `lg`."""
    abrir_lote = ligador(ambiente, PAPEL_DO_LOTE, VAR_SENHA_DO_LOTE)
    abrir_dono = ligador(ambiente, PAPEL_DO_DONO, VAR_SENHA_DO_DONO)
    return jobs.Execucao(
        abrir_ligacao=abrir_lote,
        agora=agora or datetime.now(timezone.utc),
        storage=armazenamento,
        particoes=particoes(abrir_dono),
        delegados={"lg_checkpoints": jobs.contar_lista(retencao.varrer)},
    )


def desfecho(relatorio: jobs.Relatorio) -> tuple[int, str]:
    """(codigo de saida, `outcome`): uma unidade falhada e o Sev2, e sai com 1."""
    return (1, "retencao_com_falhas") if relatorio.sev2 else (0, "retencao_ok")


def main(ambiente: Mapping[str, str] | None = None) -> int:  # pragma: no cover - so ligacoes
    from kamba_core.logger import instalar
    from kamba_core.secrets import EnvSecretProvider, Secrets
    from kamba_core.storage import criar_storage_s3
    from kamba_core.storage.config import ler_config

    ambiente = os.environ if ambiente is None else ambiente
    log = instalar(SERVICO)
    try:
        nome = _exigir(ambiente, VAR_AMBIENTE)
        segredos = Secrets.arrancar(
            servico=SERVICO, provider=EnvSecretProvider(nome, ambiente), obrigatorios=list(SEGREDOS_DO_ARMAZENAMENTO),
        )
        armazenamento = criar_storage_s3(config=ler_config(ambiente=nome, env=ambiente), secrets=segredos)
        execucao = montar(ambiente, armazenamento)
    except Exception as exc:  # noqa: BLE001 - qualquer falha de arranque aborta
        log.excepcao(exc, "arranque_invalido")
        return 2
    try:
        relatorio = jobs.executar(execucao)
    except Exception as exc:  # noqa: BLE001 - a volta nao correu
        log.excepcao(exc, "retencao_falhou")
        return 1
    codigo, outcome = desfecho(relatorio)
    if codigo:
        log.error(outcome=outcome, error_code="unidade_falhada")
    else:
        log.info(outcome=outcome)
    return codigo


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
