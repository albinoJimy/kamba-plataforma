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

import type { MotivoDoFornecedor } from "@kamba/core-ts/sms";
import { Hono } from "hono";

import { VAZIO, comEnvio, comFim, comIncerto, comVistos, decidir, lerAviso, noTecto, podar, porResolver, type Estado, type Grupo } from "./regras.ts";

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
  readonly mandar: ((texto: string) => Promise<MotivoDoFornecedor | null>) | null;
  readonly ficheiro: string;
  readonly log: Registo;
  readonly agora?: () => number;
}

const eNumero = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/**
 * O estado do ficheiro. Levanta se não tem a forma dele.
 *
 * O que o KAM-527 escreveu não traz o `visto` nem o `porDizer`: conta-se como visto agora, senão a instalação que o troca,
 * que também reinicia o Prometheus, dava o SMS que isto evita.
 */
export function lerEstado(texto: string, agora: number): Estado {
  const lido = JSON.parse(texto) as Estado;
  if (!Array.isArray(lido.envios) || !lido.envios.every((e) => typeof e.chave === "string" && eNumero(e.em))) throw new TypeError("envios");
  if (!Object.values(lido.grupos).every((g) => typeof g.aceso === "boolean" && eNumero(g.ultimo))) throw new TypeError("grupos");
  const inteiro = (g: Grupo): Grupo => ({ ...g, porDizer: g.porDizer === true, visto: eNumero(g.visto) ? g.visto : agora });
  return { envios: lido.envios, grupos: Object.fromEntries(Object.entries(lido.grupos).map(([c, g]) => [c, inteiro(g)])) };
}

export interface Alertas {
  readonly receber: (corpo: unknown) => Promise<200 | 503>;
  /** Diz o que se resolveu e não voltou. Chama-se de minuto a minuto: o Alertmanager só avisa uma vez. */
  readonly rever: () => Promise<void>;
  readonly metricas: () => string;
}

export function criarAlertas(o: Opcoes): Alertas {
  const agora = o.agora ?? Date.now;
  const contas = new Map<ResultadoDoAlerta, number>(RESULTADOS.map((r) => [r, 0]));
  let estado = VAZIO;
  try {
    estado = lerEstado(readFileSync(o.ficheiro, "utf8"), agora());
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

  const contar = (r: ResultadoDoAlerta): number => contas.set(r, contas.get(r)! + 1).get(r)!;

  /** Manda um, já contado no disco: um processo que morre a meio não volta a mandar sem conta. */
  async function mandar(texto: string, alerta: string): Promise<"enviado" | "incerto" | "falhado"> {
    const motivo = o.mandar === null ? "sms_por_configurar" : await o.mandar(texto);
    if (motivo === null) o.log.info({ outcome: "alerta_enviado", error_code: alerta });
    else o.log.error({ outcome: "alerta_por_sms_falhou", error_code: motivo });
    const resultado = motivo === null ? "enviado" : motivo === "sms_incerto" ? "incerto" : "falhado";
    contar(resultado);
    return resultado;
  }

  function calar(alerta: string): void {
    contar("tecto");
    o.log.error({ outcome: "alerta_calado_pelo_tecto", error_code: alerta });
  }

  async function tratar(corpo: unknown): Promise<200 | 503> {
    const aviso = lerAviso(corpo);
    if (aviso === null) return 200;
    const antes = comVistos(estado, aviso, agora());
    const decisao = aviso.aceso ? decidir(estado, aviso, o.ambiente, agora()) : null;
    if (decisao === null || !decisao.enviar) {
      if (decisao?.porque === "tecto") calar(aviso.nome);
      else if (decisao !== null) contar("repetido");
      if (antes !== estado) guardar(antes);
      return 200;
    }
    guardar(comIncerto(antes, aviso.chave, agora()));
    const resultado = await mandar(decisao.texto, aviso.nome);
    if (resultado === "enviado") guardar(comEnvio(antes, aviso, decisao.ditos, agora()));
    if (resultado === "falhado") guardar(antes);
    return resultado === "falhado" ? 503 : 200;
  }

  async function rever(): Promise<void> {
    // Um de cada vez, com a conta do anterior já feita: todos de uma vez passavam o tecto.
    for (let r = porResolver(estado, o.ambiente, agora()); r !== null; r = porResolver(estado, o.ambiente, agora())) {
      const { chave, texto } = r;
      const nome = chave.slice(0, chave.indexOf("|"));
      // Tenta-se uma vez: saia ou não, o próximo aceso é novo.
      const fechado = comFim(estado, chave);
      if (texto === null) {
        calar(nome);
        guardar(fechado);
        continue;
      }
      guardar(comIncerto(fechado, chave, agora()));
      if ((await mandar(texto, nome)) === "falhado") guardar(fechado);
    }
  }

  // Um de cada vez: dois ao mesmo tempo liam a mesma conta e passavam os dois.
  let fila: Promise<unknown> = Promise.resolve();
  function naVez<T>(faz: () => Promise<T>): Promise<T> {
    const volta = fila.then(faz);
    fila = volta.catch(() => undefined);
    return volta;
  }
  return {
    receber: (corpo) => naVez(() => tratar(corpo)),
    rever: () => naVez(rever),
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

export function criarApp(o: Opcoes, alertas: Alertas = criarAlertas(o)): Hono {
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
