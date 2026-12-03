"""O guiao da compra real com um telemovel, em `staging` (KAM-281).

    base.py         as leituras da base, num Job dentro do cluster (so leitura)
    cluster.py      as travas, a conferencia das pecas, a saude e o Job das leituras
    classificar.py  verde, vermelho, inconclusivo e invalido, por corrida e por campanha
    evidencia.py    o funil de escrita e o varrimento de dados pessoais
    cli.py          os comandos

O guiao, por passos, e `docs/runbooks/compra-real-staging.md`.
"""
