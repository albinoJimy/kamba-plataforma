"""O `kamba_agr` tal como corre em `staging`, com os avisos ao dono a juntarem-se em segundos (KAM-434).

O periodo e uma constante do codigo, e nao uma variavel: um ambiente nao o muda. Aqui troca-se antes de o
servico arrancar, para a medicao `avisos-ao-dono` nao esperar duas vezes cinco minutos no gate G1.
"""

import runpy

#: Da para duas compras seguidas, que e o que se quer ver juntas.
PERIODO_AQUI = 40

if __name__ == "__main__":
    from kamba_agr.eventos import ao_dono

    ao_dono.PERIODO_S = PERIODO_AQUI
    runpy.run_module("kamba_agr", run_name="__main__")
