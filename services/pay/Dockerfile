# pay — imagem multi-stage (KAM-278), no molde da do `com` (KAM-001), cujo
# cabecalho explica as tres escolhas: `COPY` selectivo, compilar so `packages/`,
# e nao podar o `node_modules`. So corre em `staging` (ADR-L013, linha (m)).
ARG NODE_IMAGE=node:24.21.0-trixie-slim@sha256:173f125896c3b47ddf056734c7ea789d04595a6a08769a8f78e0df642781fb66

FROM ${NODE_IMAGE} AS deps
WORKDIR /app
# `corepack enable` passa a resolver o pnpm pelo campo `packageManager` do
# package.json, que inclui o hash de integridade da versao exacta.
RUN corepack enable

# Manifestos primeiro: a camada de instalacao so se invalida quando mudarem.
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml .npmrc ./
COPY packages/contracts/package.json packages/contracts/
COPY packages/core-ts/package.json packages/core-ts/
COPY services/pay/package.json services/pay/
RUN pnpm install --frozen-lockfile --ignore-scripts

# Fonte, e so a fonte dos pacotes que este servico usa.
COPY tsconfig.base.json ./
COPY packages/contracts packages/contracts
COPY packages/core-ts packages/core-ts
COPY services/pay services/pay
RUN pnpm run build

FROM ${NODE_IMAGE} AS runtime
WORKDIR /app
ARG KAMBA_COMMIT_SHA=unknown
# HOST=0.0.0.0 e definido aqui, e nunca no codigo: dentro do contentor e preciso
# escutar na interface da rede do compose, mas correr o servico a mao na maquina
# de alguem continua a escutar so em 127.0.0.1 (DoD do KAM-001).
ENV NODE_ENV=production \
    HOST=0.0.0.0 \
    PORT=3030 \
    KAMBA_COMMIT_SHA=${KAMBA_COMMIT_SHA}
COPY --from=deps /app ./
USER node
EXPOSE 3030
CMD ["node", "services/pay/src/server.ts"]
