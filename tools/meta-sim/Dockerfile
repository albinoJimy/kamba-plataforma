# O Graph falso do compose de desenvolvimento (KAM-265).
#
# So o `infra/compose/docker-compose.dev.yml` a constroi. Leva a fonte do simulador
# e mais nada: o `src/servidor.ts` nao importa pacote nenhum, e por isso nao ha
# instalacao nem `node_modules`. O Node corre o TypeScript directamente.
#
# A base vem por digest (KAM-067), o mesmo dos outros Dockerfile Node.
ARG NODE_IMAGE=node:24.21.0-trixie-slim@sha256:173f125896c3b47ddf056734c7ea789d04595a6a08769a8f78e0df642781fb66

FROM ${NODE_IMAGE}
WORKDIR /app/tools/meta-sim
# So o que o `servidor.ts` importa. O `package.json` traz o `"type": "module"`.
COPY tools/meta-sim/package.json ./
COPY tools/meta-sim/src/codigos.ts tools/meta-sim/src/graph.ts tools/meta-sim/src/semente.ts tools/meta-sim/src/servidor.ts src/
USER node
EXPOSE 3026
# O endereco e explicito: sem `--endereco`, o servidor escuta so em 127.0.0.1.
CMD ["node", "src/servidor.ts", "--porta", "3026", "--endereco", "0.0.0.0"]
