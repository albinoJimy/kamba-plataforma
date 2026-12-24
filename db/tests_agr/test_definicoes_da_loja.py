"""A leitura em Python das definicoes da loja, contra o PostgreSQL (KAM-425, criterio 3).

A paridade com o TypeScript prova-se sem base, com os casos de `policy/`. O que so a base diz:
a lista de chaves passa pelo `pg8000`, o `jsonb` volta como inteiro, vale a versao mais alta, e
a RLS esconde a outra loja do `kamba_app`.
"""

from __future__ import annotations

from tests_agr.base import ComAgr

# O `tests_agr.base` poe o `services/agr/src` no caminho, e por isso vem antes.
from kamba_agr.eventos.consumo import LigacaoDoConsumo  # noqa: E402
from kamba_core import tenant_guard  # noqa: E402
from kamba_core.definicoes import ler_definicoes  # noqa: E402

CHAVE = "atendimento.silencio_dono_min"


class TestDefinicoesDaLoja(ComAgr):
    def _ler(self, contexto: str, tenant: str):
        ligacao = self.ligar("app")
        with tenant_guard.tx(ligacao, contexto):
            [lida] = [d for d in ler_definicoes(LigacaoDoConsumo(ligacao), tenant) if d.chave == CHAVE]
        return lida.valor, lida.versao, lida.da_loja

    def test_le_a_versao_mais_alta_desta_loja_e_so_dela(self) -> None:
        tenant, outro = self.criar_conversa().tenant_id, self.criar_conversa().tenant_id
        # Corre antes da limpeza da base, que apaga o tenant.
        self.addCleanup(self.semente.execute, "DELETE FROM platform.tenant_settings WHERE tenant_id = %s", (tenant,))
        for versao, valor in ((1, "60"), (2, "75")):
            self.semente.execute(
                "INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id) "
                "VALUES (%s, %s, %s, %s::jsonb, 'owner', 'ensaio')",
                (tenant, CHAVE, versao, valor),
            )
        self.assertEqual(self._ler(tenant, tenant), (75, 2, True))
        self.assertEqual(self._ler(outro, outro), (30, 0, False))
        # O contexto manda, mesmo com o `tenant_id` da outra no predicado.
        self.assertEqual(self._ler(outro, tenant), (30, 0, False))
