/**
 * O `alertas-sms`: recebe os P1 do Alertmanager e manda-os por SMS (KAM-527).
 *
 *     POST /alerta     o *webhook* do Alertmanager
 *     GET  /healthz    vivo
 *     GET  /metrics    as três séries de baixo
 *
 * O que responde ao Alertmanager decide se ele tenta outra vez: 503 só quando um alerta aceso ficou, de certeza, por mandar.
 *
 * O disco guarda a conta dos envios. Se não se ler ou não se escrever, o SMS sai na mesma e a conta fica em memória:
 * perder um P1 custa mais do que um SMS a mais.
 */

import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

import type { MotivoDaKassala } from "@kamba/core-ts/sms";
import { Hono } from "hono";

import { VAZIO, apagado, comEnvio, comIncerto, decidir, lerAviso, noTecto, podar, type Estado } from "./regras.ts";

export const RESULTADOS = ["enviado", "incerto", "falhado", "repetido", "tecto"] as const;
export type ResultadoDoAlerta = (typeof RESULTADOS)[number];

/** Um grupo do Alertmanager tem poucos quilobytes; este limite é o do pior caso, com todos os alvos em baixo. */
const CORPO_MAXIMO = 256 * 1024;

interface Registo {
  readonly info: (campos: { outcome: string; error_code?: string }) => void;
  readonly error: (campos: { outcome: string; error_code?: string }) => void;
}

export interface Opcoes {
  readonly ambiente: string;
  /** Manda, ou `null` se falta a chave ou o número. */
  readonly mandar: ((texto: string) => Promise<MotivoDaKassala | null>) | null;
  readonly ficheiro: string;
  readonly log: Registo;
  readonly agora?: () => number;
}

const eNumero = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** O estado do ficheiro. Levanta se não tem a forma dele. */
export function lerEstado(texto: string): Estado {
  const lido = JSON.parse(texto) as Estado;
  if (!Array.isArray(lido.envios) || !lido.envios.every((e) => typeof e.chave === "string" && eNumero(e.em))) throw new TypeError("envios");
  if (!Object.values(lido.grupos).every((g) => typeof g.aceso === "boolean" && eNumero(g.ultimo))) throw new TypeError("grupos");
  return { envios: lido.envios, grupos: lido.grupos };
}

interface Alertas {
  readonly receber: (corpo: unknown) => Promise<200 | 503>;
  readonly metricas: () => string;
}

function criarAlertas(o: Opcoes): Alertas {
  const agora = o.agora ?? Date.now;
  const contas = new Map<ResultadoDoAlerta, number>(RESULTADOS.map((r) => [r, 0]));
  let estado = VAZIO;
  try {
    estado = lerEstado(readFileSync(o.ficheiro, "utf8"));
  } catch (erro) {
    // Sem ficheiro é a primeira vez. Outra coisa perde a conta, e diz-se.
    if ((erro as NodeJS.ErrnoException).code !== "ENOENT") o.log.error({ outcome: "alertas_conta_ilegivel" });
  }

  function guardar(novo: Estado): void {
    estado = podar(novo, agora());
    try {
      mkdirSync(dirname(o.ficheiro), { recursive: true });
      writeFileSync(`${o.ficheiro}.novo`, JSON.stringify(estado));
      renameSync(`${o.ficheiro}.novo`, o.ficheiro);
    } catch {
      o.log.error({ outcome: "alertas_conta_por_guardar" });
    }
  }

  async function tratar(corpo: unknown): Promise<200 | 503> {
    const aviso = lerAviso(corpo);
    if (aviso === null) return 200;
    const contar = (r: ResultadoDoAlerta): number => contas.set(r, contas.get(r)! + 1).get(r)!;
    const decisao = decidir(estado, aviso, o.ambiente, agora());
    // O que se resolveu apaga-se mesmo que o SMS dele falhe: senão, o aceso seguinte passava por repetido.
    const antes = apagado(estado, aviso);
    if (!decisao.enviar) {
      contar(decisao.porque);
      if (decisao.porque === "tecto") o.log.error({ outcome: "alerta_calado_pelo_tecto", error_code: aviso.nome });
      if (antes !== estado) guardar(antes);
      return 200;
    }
    // Conta-se antes de mandar: um processo que morre a meio não volta a mandar sem conta.
    guardar(comIncerto(antes, aviso, agora()));
    const motivo = o.mandar === null ? "sms_por_configurar" : await o.mandar(decisao.texto);
    if (motivo === null) {
      contar("enviado");
      guardar(comEnvio(antes, aviso, decisao.ditos, agora()));
      o.log.info({ outcome: "alerta_enviado", error_code: aviso.nome });
      return 200;
    }
    o.log.error({ outcome: "alerta_por_sms_falhou", error_code: motivo });
    if (motivo === "sms_incerto") {
      contar("incerto");
      return 200;
    }
    contar("falhado");
    guardar(antes);
    return aviso.aceso ? 503 : 200;
  }

  // Um de cada vez: dois ao mesmo tempo liam a mesma conta e passavam os dois.
  let fila: Promise<unknown> = Promise.resolve();
  return {
    receber: (corpo) => {
      const volta = fila.then(() => tratar(corpo));
      fila = volta.catch(() => undefined);
      return volta;
    },
    metricas: () =>
      [
        "# TYPE alertas_sms_total counter",
        ...RESULTADOS.map((r) => `alertas_sms_total{resultado="${r}"} ${contas.get(r)}`),
        "# TYPE alertas_sms_pronto gauge",
        `alertas_sms_pronto ${o.mandar === null ? 0 : 1}`,
        "# TYPE alertas_sms_no_tecto gauge",
        `alertas_sms_no_tecto ${noTecto(estado, agora()) ? 1 : 0}`,
        "",
      ].join("\n"),
  };
}

export function criarApp(o: Opcoes): Hono {
  const alertas = criarAlertas(o);
  const app = new Hono();
  app.get("/healthz", (c) => c.json({ status: "ok" }));
  app.get("/metrics", (c) => c.text(alertas.metricas()));
  app.post("/alerta", async (c) => {
    if (!(Number(c.req.header("content-length")) <= CORPO_MAXIMO)) return c.body(null, 413);
    let corpo: unknown;
    try {
      corpo = await c.req.json();
    } catch {
      return c.body(null, 400);
    }
    return c.body(null, await alertas.receber(corpo));
  });
  return app;
}
