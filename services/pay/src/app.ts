/**
 * O serviço de pagamentos: a sonda e o *callback* do facilitador (KAM-278).
 *
 * ```text
 * GET  /healthz                                  a sonda (KAM-001), sem credencial
 * GET  /metrics                                  as séries do consumo (KAM-449), só pela rede interna
 * POST /hooks/pay/:provider/:webhook_token       o callback (§5.1), pela borda de staging
 * ```
 *
 * O *callback* não tem credencial nossa: autentica-se pelo *token* no caminho e
 * pela assinatura do corpo **bruto**. Por isso o corpo lê-se em octetos e passa
 * assim ao `atenderCallback` — um `c.req.json()` reescrevia-o, e o HMAC deixava
 * de bater. Os códigos e o corpo uniforme são os do `hooks.ts`.
 *
 * O caminho está escrito por extenso, e não pela constante `CAMINHO_DO_HOOK`: o
 * ensaio da borda (`tools/compose_prod/tests/borda_staging.py`) lê as rotas do
 * texto, e uma variável é uma rota que ele não sabe ler. A igualdade com a
 * constante confere-a o `callback.test.ts`.
 *
 * O `/metrics` fica na mesma porta: a borda só encaminha `/hooks/pay/*`. Serve as séries do
 * `eventos/metricas.ts`, que o consumidor deste processo já conta, e as do `metricas.ts` daqui
 * (KAM-463). Etiquetas de listas fechadas, sem loja, cliente nem encomenda (`OBS-I`).
 */

import { Hono } from "hono";
import { eBaseOcupada, healthz, lerAte } from "@kamba/core-ts";
import { METRICAS } from "@kamba/core-ts/eventos";
import type { Logger } from "@kamba/core-ts/logger";
import * as pagamentos from "@kamba/core-ts/pagamentos";

import { SERVICE, VERSION } from "./meta.ts";
import { METRICAS_DO_PAY, type MetricasDoPay } from "./metricas.ts";

/** O `Content-Type` do formato de exposição do Prometheus. */
export const TIPO_DE_CONTEUDO = "text/plain; version=0.0.4; charset=utf-8";

/** O caminho do §5.1, por extenso. Ver o cabeçalho. */
export const ROTA_DO_CALLBACK = "/hooks/pay/:provider/:webhook_token";

export function criarApp(hooks?: pagamentos.DependenciasDoHook, log?: Logger, metricas: MetricasDoPay = METRICAS_DO_PAY): Hono {
  const app = new Hono();

  app.onError((erro, c) => {
    // A base não respondeu a tempo (KAM-539): o aviso não ficou guardado, e o 503 fá-lo voltar.
    if (eBaseOcupada(erro)) {
      log?.excepcao(erro, "base_ocupada");
      return c.json({ error: "unavailable" }, 503);
    }
    log?.excepcao(erro, "tratador_falhou");
    return c.json({ error: "internal" }, 500);
  });

  app.get("/healthz", (c) => c.json(healthz(SERVICE, VERSION)));
  app.get("/metrics", (c) => c.text(METRICAS.exposicao() + metricas.exposicao(), 200, { "content-type": TIPO_DE_CONTEUDO }));

  app.post("/hooks/pay/:provider/:webhook_token", async (c) => {
    if (hooks === undefined) return c.json({ error: "unavailable" }, 503);
    const cabecalhos: Record<string, string> = {};
    c.req.raw.headers.forEach((valor, nome) => {
      cabecalhos[nome] = valor;
    });
    const resposta = await pagamentos.atenderCallback(
      {
        provider: c.req.param("provider"),
        token: c.req.param("webhook_token"),
        corpo: await lerAte(c.req.raw, pagamentos.TECTO_DO_CORPO),
        cabecalhos,
      },
      hooks,
    );
    return c.json(resposta.corpo, resposta.estado);
  });

  return app;
}
