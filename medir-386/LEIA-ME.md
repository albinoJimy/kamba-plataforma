# Medir a latência da pesquisa com filtros em staging (KAM-386, critério 5)

Um Job com um PostgreSQL descartável no mesmo Pod. Não liga à base da loja, não monta nenhum Secret e não abre rede: tudo por `127.0.0.1`. As palavras-passe geram-se no Pod.

**Antes:** o lote 10 instalado (a imagem da base tem de ser a dele) e nenhuma outra medição a correr, porque divide o processador do nó.

```sh
ssh -i <chave> <destino> 'mkdir -p /tmp/kam-386'
scp -i <chave> medir.sh medir-indice-386.yaml <destino>:/tmp/kam-386/
ssh -i <chave> <destino> 'cd /tmp/kam-386 && sh medir.sh'
scp -i <chave> <destino>:/tmp/kam-386/kam-386-latencia.json .
ssh -i <chave> <destino> 'rm -r /tmp/kam-386'
```

- **Imagem:** a do `db/Dockerfile` que o CronJob `verificacao-da-auditoria` usa; o guião lê-a de lá. `IMAGEM=…` à frente do `sh` muda-a. Os dois ficheiros de `db/tests` que ela não traz vão num ConfigMap, tirados da `main` em 0081e8f8.
- **Passa** com `dentro_do_alvo: true` nos dois modos (p95 até 300 ms), `repeticoes_entre_paginas: 0` e código 0.
- **Demora** menos de dois minutos no ensaio; o tecto do Job são 25 minutos. A base usou 500 MB de memória, com um tecto de 1,5 GB.
- **Limpeza:** o guião apaga o Job, o Pod e o ConfigMap no fim, também se falhar. À mão: `k3s kubectl -n kamba-staging delete job/medir-indice-386 configmap/medir-indice-386`.

Ensaiado a 25/12 num k3s v1.37.2 local, com o espaço em `restricted`: completo em 98 s, p95 de 80 ms nos dois modos.
