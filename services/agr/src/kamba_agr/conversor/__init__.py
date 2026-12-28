"""O conversor de documentos: transforma o que o dono mandou em paginas cinzentas (KAM-531).

Um servico sem segredos, sem base e sem saida para a rede, na imagem do AGR com outro comando
(`python -m kamba_agr.conversor`). Cada ficheiro abre-se num processo filho que se fecha antes de o ler
(`filho.py`): um ficheiro feito para rebentar acaba com o filho, e nao com o servico nem com o seguinte.
"""
