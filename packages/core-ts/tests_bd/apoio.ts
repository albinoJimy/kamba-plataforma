/**
 * Apoio dos testes de identidade contra um PostgreSQL real (KAM-008).
 *
 * Estes testes **não correm no gate 4**: precisam da base descartável que
 * `db/gate_bd.py --suite tests_identidade` levanta, com os papéis criados e as
 * migrações em `head`. Quem os corre é `db/tests_identidade/`, que também lê o
 * que eles deixam (os canários e a cobertura).
 *
 * Nada aqui é um dado real: os BSUID são `AO.CANARIO…`/`AO.ENSAIO…` e os
 * telefones usam o indicativo `999`, que a UIT não atribui a nenhum país.
 */

import { randomBytes, randomInt, randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";

import pg from "pg";

import {
  type ClienteDeIdentidade,
  EnvKeyProvider,
  Identidade,
  type ResultadoSql,
  gerarChaveVersionada,
} from "../src/identity/index.ts";
import {
  ambienteDeChaves,
  definirPesquisa,
  esquecerPesquisaAnterior,
  rodarPesquisa,
} from "../tests/identity.ambiente.ts";

/** A base em que estes testes aceitam correr. O mesmo trinco de `db/tests/base.py`. */
export const BASE_DESCARTAVEL = "kamba_gate8";

export type Papel = "admin" | "identity" | "app" | "batch" | "resolver" | "pay" | "breakglass";

const VARIAVEL_DA_SENHA: Record<Papel, string> = {
  admin: "POSTGRES_PASSWORD",
  identity: "KAMBA_SECRET_DB_IDENTITY_PASSWORD",
  app: "KAMBA_SECRET_DB_APP_PASSWORD",
  batch: "KAMBA_SECRET_DB_BATCH_PASSWORD",
  // KAM-014: o papel do CHR. E o unico que responde
  // `phone_number_id -> tenant` antes de haver contexto.
  resolver: "KAMBA_SECRET_DB_RESOLVER_PASSWORD",
  // KAM-534: quem abre os meses, e a consola de quem os aprova.
  pay: "KAMBA_SECRET_DB_PAY_PASSWORD",
  breakglass: "KAMBA_SECRET_DB_BREAKGLASS_PASSWORD",
};

const UTILIZADOR: Record<Exclude<Papel, "admin">, string> = {
  identity: "kamba_identity",
  app: "kamba_app",
  batch: "kamba_batch",
  resolver: "kamba_resolver",
  pay: "kamba_pay",
  breakglass: "kamba_breakglass",
};

function exigir(nome: string): string {
  const valor = process.env[nome] ?? "";
  if (valor === "") {
    throw new Error(`a variável de ambiente ${nome} não está definida`);
  }
  return valor;
}

/** A configuração de uma ligação com o papel pedido. Recusa qualquer base que não seja a descartável. */
function configuracao(papel: Papel): pg.ClientConfig {
  const base = exigir("KAMBA_DB_NAME");
  if (base !== BASE_DESCARTAVEL) {
    throw new Error(
      `KAMBA_DB_NAME não é ${BASE_DESCARTAVEL}: estes testes escrevem e apagam, ` +
        "e só correm contra a base descartável do gate",
    );
  }
  return {
    host: process.env.KAMBA_DB_HOST ?? "127.0.0.1",
    port: Number(process.env.KAMBA_DB_PORT ?? "5432"),
    database: base,
    user: papel === "admin" ? exigir("POSTGRES_USER") : UTILIZADOR[papel],
    password: exigir(VARIAVEL_DA_SENHA[papel]),
    application_name: `kamba-identidade-teste:${papel}`,
  };
}

/** Abre uma ligação com o papel pedido. Recusa qualquer base que não seja a descartável. */
export async function ligar(papel: Papel, limites: pg.ClientConfig = {}): Promise<pg.Client> {
  const cliente = new pg.Client({ ...configuracao(papel), ...limites });
  await cliente.connect();
  return cliente;
}

/** Um *pool* com o papel pedido, como o de um processo que atende pedidos concorrentes. */
export function poolDe(papel: Papel, maximo: number, limites: pg.PoolConfig = {}): pg.Pool {
  return new pg.Pool({ ...configuracao(papel), max: maximo, ...limites });
}

/**
 * O ambiente de chaves dos testes: um objecto que se pode alterar a meio, para
 * ensaiar a rotação sem tocar em `process.env`.
 */
export class ChavesDeTeste {
  readonly env: Record<string, string>;

  constructor(kid: string, epocas: readonly string[] = []) {
    this.env = ambienteDeChaves({
      ambiente: "dev",
      pesquisa: [gerarChaveVersionada(kid)],
      kek: [gerarChaveVersionada("kek-1")],
      epocas: Object.fromEntries(
        epocas.map((epoca) => [epoca, randomBytes(32).toString("base64")]),
      ),
    });
  }

  /** O cofre passa a ter `kid` como versão actual; a que era actual fica como anterior. */
  rodar(kid: string): void {
    rodarPesquisa(this.env, gerarChaveVersionada(kid));
  }

  /** O cofre deixa de ter a versão anterior. */
  esquecerAnterior(): void {
    esquecerPesquisaAnterior(this.env);
  }

  /** Desfaz um `rodar`: a que era anterior volta a ser a actual, e não fica anterior. */
  desfazerRodar(): void {
    const anterior = esquecerPesquisaAnterior(this.env);
    if (anterior !== undefined) definirPesquisa(this.env, anterior);
  }

  provedor(): EnvKeyProvider {
    return new EnvKeyProvider({ ambiente: "dev", env: this.env });
  }

  async identidade(): Promise<Identidade> {
    return Identidade.arrancar({ chaves: this.provedor(), env: this.env });
  }
}

/** Cria um tenant de ensaio (como administrador) e devolve o `id`. */
export async function criarTenant(admin: pg.Client, rotulo: string): Promise<string> {
  const id = randomUUID();
  await admin.query("INSERT INTO platform.tenants (id, tipo, nome) VALUES ($1, 'pme', $2)", [
    id,
    `Loja de ensaio ${rotulo} ${id.slice(0, 8)}`,
  ]);
  return id;
}

/** A prova do PAY de que a encomenda foi paga, sem a qual ela não passa a `paga` (KAM-044). A mesma semente do Python. */
export async function pagamentoConfirmado(admin: pg.Client, tenant: string, encomenda: string): Promise<void> {
  const ficheiro = await readFile(new URL("../../../db/tests/pagamento_confirmado.py", import.meta.url), "utf8");
  const texto = ficheiro.split('"""')[1]!;
  await admin.query(texto.replace("__TENANT__", tenant).replace("__ENCOMENDA__", encomenda).replace("__METODO__", "hmac"));
}

/**
 * Põe um tenant de ensaio em `ativo` (como administrador), com o aceite que o
 * gate da revisão `0040` exige (KAM-090).
 *
 * Desde essa revisão, `tenants.estado = 'ativo'` falha por restrição de BD sem
 * o aceite das versões vigentes dos quatro documentos — «tenant sem DPA aceite
 * não activa». O aceite passa pelo *trigger* da base como qualquer outro: a
 * hora, a evidência e a exigência da versão vigente são as dela. Se não houver
 * versão vigente de um tipo, publica-se a de ensaio (`0.0.1`, vigente desde
 * 2000), e uma versão que um ensaio publique a seguir fica mais recente. É o
 * gémeo do `aceitar_contratos_vigentes` de `db/tests/factories.py`.
 */
export async function activarTenant(admin: pg.Client, tenant: string): Promise<void> {
  await aceitarVigentes(admin, tenant);
  await admin.query("UPDATE platform.tenants SET estado = 'ativo' WHERE id = $1", [tenant]);
}

/**
 * O aceite das versões vigentes dos quatro documentos, **sem** activar: a
 * metade do `activarTenant` de que o agregador da aprovação precisa (KAM-092,
 * condição `aceite`). Publica a versão de ensaio de um tipo sem vigente.
 */
export async function aceitarVigentes(admin: pg.Client, tenant: string): Promise<void> {
  for (const tipo of ["dpa", "privacidade", "subprocessadores", "tos"]) {
    const conteudo = `Documento de ensaio (${tipo}). [A CONFIRMAR POR PARECER]\n`;
    await admin.query(
      "INSERT INTO platform.contract_document " +
        "(tipo, versao, sha256, conteudo, vigente_desde, publicado_em) " +
        "SELECT $1, '0.0.1', sha256(convert_to($2, 'UTF8')), $2, " +
        "'2000-01-01T00:00:00Z', '2000-01-01T00:00:00Z' " +
        "WHERE NOT EXISTS (SELECT 1 FROM platform.contract_document " +
        "WHERE tipo = $1 AND vigente_desde <= now()) " +
        "ON CONFLICT DO NOTHING",
      [tipo, conteudo],
    );
  }
  await admin.query(
    "INSERT INTO platform.contract_acceptance " +
      "(onboarding_id, tenant_id, document_id, versao, doc_sha256, signatario_ref, " +
      "otp_challenge_id, evidence_hash) " +
      "SELECT $1, $1, v.document_id, v.versao, v.sha256, $2, $3, ''::bytea " +
      "FROM (SELECT DISTINCT ON (tipo) document_id, versao, sha256 " +
      "FROM platform.contract_document WHERE vigente_desde <= now() " +
      "ORDER BY tipo, vigente_desde DESC) AS v " +
      "ON CONFLICT ON CONSTRAINT contract_acceptance_aceite_uq DO NOTHING",
    [tenant, randomUUID(), randomUUID()],
  );
}

/**
 * Cria um canal de ensaio e devolve o `id` e o `phone_number_id` (KAM-014).
 *
 * O `phone_number_id` e unico em toda a plataforma
 * (`tenant_channels_phone_number_id_uq`, revisao `0001`), e e isso que torna a
 * resolucao deterministica: nao ha duas linhas onde escolher.
 */
export async function criarCanal(
  admin: pg.Client,
  tenant: string,
  troca: {
    readonly vertical?: string;
    readonly origem?: string;
    readonly estado?: string;
    readonly channelMode?: string;
  } = {},
): Promise<{ readonly id: string; readonly phoneNumberId: string }> {
  const phoneNumberId = `pnid-${randomUUID()}`;
  const { rows } = await admin.query(
    "INSERT INTO platform.tenant_channels " +
      "(tenant_id, waba_id, phone_number_id, channel_mode, vertical, origem, estado, token_ref) " +
      "VALUES ($1, $2, $3, $4, $5, $6, $7, $8) RETURNING id::text AS id",
    [
      tenant,
      `waba-${randomUUID().slice(0, 8)}`,
      phoneNumberId,
      troca.channelMode ?? "coexistencia",
      troca.vertical ?? "vendedor",
      troca.origem ?? "pme",
      troca.estado ?? "ativo",
      `ref-opaca/${randomUUID()}`,
    ],
  );
  return { id: (rows[0] as { id: string }).id, phoneNumberId };
}

/** As conversas de um tenant, vistas pelo administrador. */
export async function conversasDe(
  admin: pg.Client,
  tenant: string,
): Promise<
  readonly {
    readonly id: string;
    readonly contact_id: string;
    readonly channel_id: string;
    readonly mode: string;
    readonly last_inbound_at: Date | null;
    readonly window_expires_at: Date | null;
    readonly last_human_activity_at: Date | null;
  }[]
> {
  const { rows } = await admin.query(
    "SELECT id::text AS id, contact_id::text AS contact_id, " +
      "channel_id::text AS channel_id, mode, last_inbound_at, window_expires_at, " +
      "last_human_activity_at FROM platform.conversations " +
      "WHERE tenant_id = $1 ORDER BY channel_id, id",
    [tenant],
  );
  return rows as never;
}

/** Apaga tudo o que um tenant de ensaio tem, pela ordem das FK. */
export async function apagarTenant(admin: pg.Client, tenant: string): Promise<void> {
  await admin.query("UPDATE platform.tenants SET owner_contact_id = NULL WHERE id = $1", [tenant]);
  // KAM-019: **antes** das conversas, que a `handoffs` referencia por FK
  // composta — e pela mesma razao que as duas da saida, logo abaixo: sem
  // estas linhas, o `DELETE` das conversas rebenta com `23503` no `after` do
  // ensaio, **depois** de os testes passarem, o que faz a suite ficar vermelha
  // sem nenhuma assercao ter falhado. E a terceira vez que esta funcao aprende
  // isto: `conversations` (KAM-014), saida (KAM-015), handoff (KAM-019).
  // **A quarta vez que esta funcao aprende uma tabela nova**, e a quarta pela
  // mesma razao: a `media_assets` do KAM-020 tem FK compostas para
  // `conversations` e `contacts`, pelo que apagar o tenant sem a apagar antes
  // levanta `23503`. Vem **primeiro** porque nada aponta para ela.
  // KAM-394: os dados do cliente apontam para o contacto, a DEK e a encomenda.
  await admin.query("DELETE FROM platform.contact_details WHERE tenant_id = $1", [tenant]);
  // KAM-475: os avisos guardados apontam para o contacto e a conversa.
  await admin.query("DELETE FROM platform.held_notices WHERE tenant_id = $1", [tenant]);
  // KAM-534: a régua dá uma assinatura a cada loja activa da base, e às dos outros ensaios também.
  await admin.query("DELETE FROM platform.subscriptions WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.media_assets WHERE tenant_id = $1", [
    tenant,
  ]);
  await admin.query("DELETE FROM platform.handoffs WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.handoff_accounts WHERE tenant_id = $1", [tenant]);
  // KAM-015: **antes** das conversas, que a `outbound_messages` referencia por
  // FK composta. Sem estas duas linhas, o `DELETE` das conversas rebenta com
  // `23503` no `after` do ensaio — e rebenta **depois** de os testes passarem,
  // o que faz a suite ficar vermelha sem nenhuma assercao ter falhado.
  await admin.query("DELETE FROM platform.outbound_messages WHERE tenant_id = $1", [tenant]);
  // KAM-224: a resposta do AGR, com as FK compostas para a conversa e o
  // contacto, pela mesma razao das duas da saida.
  await admin.query("DELETE FROM platform.agent_replies WHERE tenant_id = $1", [tenant]);
  // KAM-223: a mensagem que entra no AGR (FK para a conversa e o contacto) e a
  // troca de telefone do dono (FK para o contacto), pela mesma razao.
  await admin.query("DELETE FROM platform.agent_messages WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.owner_phone_changes WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.message_templates WHERE tenant_id = $1", [tenant]);
  // KAM-014: antes dos contactos e dos canais, que ela referencia.
  await admin.query("DELETE FROM platform.conversations WHERE tenant_id = $1", [tenant]);
  // E o que a emissao de `contact.merged` deixou no outbox (KAM-005). O
  // `events_outbox` nao tem FK para `contacts` — o `agregado_id` e uma
  // referencia logica, por desenho —, mas um tenant de ensaio que deixe
  // eventos para tras suja a contagem do ensaio seguinte.
  await admin.query("DELETE FROM platform.events_outbox WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.evt_agregado_seq WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.unrouted_events WHERE motivo IN ('canal_desconhecido', 'mensagem_sem_identidade')");
  // KAM-021: **antes** dos canais, que a `channel_quality_log` referencia por
  // FK composta. **E a quinta vez que esta funcao aprende uma tabela nova**, e
  // a quinta pela mesma razao — `conversations` (KAM-014), saida (KAM-015),
  // handoff (KAM-019), midia (KAM-020) e agora o registo de qualidade. A
  // repeticao e o sinal: cada tabela nova com FK para `tenant_channels` ou
  // `tenants` precisa de uma linha aqui, e quem a esquece ve a suite ficar
  // vermelha no `after`, **depois** de os testes passarem, sem nenhuma
  // assercao ter falhado.
  await admin.query("DELETE FROM platform.channel_quality_log WHERE tenant_id = $1", [
    tenant,
  ]);
  // KAM-016: **antes** dos canais, que a `channel_onboarding` referencia por FK
  // composta. E a **setima** vez que esta funcao aprende uma tabela nova, e a
  // setima pela mesma razao. A repeticao esta a dizer alguma coisa: as seis
  // notas acima descrevem o mesmo defeito seis vezes, e **o que o apanha ja nao
  // e a memoria de quem escreve** — e o `db/tests_isolamento/catalogo.py`, que
  // falha o gate 6 quando uma tabela com `tenant_id` nao esta na receita das
  // sementes. Quem acrescentar a oitava descobre-a la, e nao aqui.
  await admin.query("DELETE FROM platform.channel_onboarding WHERE tenant_id = $1", [
    tenant,
  ]);
  // KAM-017: **antes** dos canais, que a `channel_coexistence` referencia por FK
  // composta. E a **oitava**, e a nota acima previu-a por extenso — «quem
  // acrescentar a oitava descobre-a la, e nao aqui». Descobriu-se la: o
  // `db/tests_isolamento/catalogo.py` exige receita de sementes para uma tabela
  // nova com `tenant_id`, e e por ai que o gate 6 apanha quem esquecer esta
  // linha. Fica escrita na mesma, porque o gate 6 diz **que** falta e esta
  // funcao e **onde**.
  await admin.query("DELETE FROM platform.channel_coexistence WHERE tenant_id = $1", [
    tenant,
  ]);
  // KAM-115: as duas do aviso ao dono. E a **nona** e a decima, e as duas
  // referenciam so a `tenants` — nao os canais —, pelo que podiam vir em
  // qualquer ponto antes da ultima linha; ficam aqui para a lista continuar a
  // ler-se pela ordem em que os tickets entraram. A nota do KAM-016 previu-as:
  // «quem acrescentar a oitava descobre-a la, e nao aqui», e foi exactamente
  // assim — o `after` desta bateria rebentou com `23503` em
  // `owner_contacts_tenant_fk` **depois** de os testes passarem, e o processo
  // ficou pendurado porque o `after` que fecha as ligacoes nunca chegou ao fim.
  // Esse e o custo real de esquecer uma linha aqui: nao e uma falha, e um
  // ensaio que nao acaba.
  await admin.query("DELETE FROM platform.owner_notices WHERE tenant_id = $1", [
    tenant,
  ]);
  await admin.query("DELETE FROM platform.owner_contacts WHERE tenant_id = $1", [
    tenant,
  ]);
  await admin.query("DELETE FROM platform.tenant_channels WHERE tenant_id = $1", [tenant]);
  // KAM-395: a morada aponta o contacto, a chave dele e a zona.
  await admin.query("DELETE FROM platform.delivery_addresses WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.delivery_zones WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.contact_endpoints WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.contact_deks WHERE tenant_id = $1", [tenant]);
  // KAM-022: **antes** dos contactos, que a `consent_event` referencia por FK
  // composta. E a **sexta** vez que esta funcao aprende uma tabela nova, e a
  // sexta pela mesma razao — a repeticao e o sinal, e esta ja estava escrita
  // aqui pelo KAM-021: cada tabela nova com FK para `contacts`, `conversations`,
  // `tenant_channels` ou `tenants` precisa de uma linha nesta funcao, e quem a
  // esquece ve a suite ficar vermelha no `after`, **depois** de os testes
  // passarem.
  //
  // O **texto** do aviso nao se apaga por tenant e nao pode: a
  // `consent_texts` nao tem `tenant_id`, porque e um texto juridico de
  // plataforma. Quem o semeia apaga-o no proprio ensaio.
  await admin.query("DELETE FROM platform.consent_event WHERE tenant_id = $1", [
    tenant,
  ]);
  await admin.query(
    "UPDATE platform.contacts SET merged_into = NULL, merged_at = NULL WHERE tenant_id = $1",
    [tenant],
  );
  await admin.query("DELETE FROM platform.contacts WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.tenant_settings WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.tenants WHERE id = $1", [tenant]);
}

const ALFABETO = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";

function alfanumerico(comprimento: number): string {
  let saida = "";
  for (let i = 0; i < comprimento; i += 1) saida += ALFABETO[randomInt(ALFABETO.length)];
  return saida;
}

/** Um BSUID sintético com a forma que a Meta documenta (`E1` §3): `AO.` + alfanuméricos. */
export function bsuidDeEnsaio(marca = "ENSAIO"): string {
  return `AO.${marca}${alfanumerico(24)}`;
}

const TELEFONES_DADOS = new Set<string>();

/**
 * Um telefone sintético: indicativo `999` (não atribuído) e nove algarismos. Nunca o mesmo duas vezes no processo: em mil
 * sorteios, dois iguais saem cerca de uma vez em 1800 corridas, e o critério dos canários ficava vermelho sem defeito.
 */
export function telefoneDeEnsaio(): string {
  let telefone: string;
  do telefone = `999${String(randomInt(100_000_000, 999_999_999))}`;
  while (TELEFONES_DADOS.has(telefone));
  TELEFONES_DADOS.add(telefone);
  return telefone;
}

/** Um prazo de retenção no futuro, para os testes que guardam o telefone. */
export function daquiAUmAno(): Date {
  return new Date(Date.now() + 365 * 24 * 60 * 60 * 1000);
}

/** Uma instrução vista pelo espião: o texto e os parâmetros, tal como foram para a base. */
export interface Vista {
  readonly sql: string;
  readonly parametros: readonly unknown[];
}

/**
 * Um cliente que regista tudo o que passa para a base, e que pode falhar de
 * propósito numa instrução escolhida — é assim que se ensaia a «falha a meio».
 */
export class ClienteEspiao implements ClienteDeIdentidade {
  readonly vistas: Vista[] = [];
  /** Se definido, a instrução com este texto exacto lança em vez de correr. */
  falharEm: string | null = null;
  /**
   * Se definido, a instrução com este texto pára **antes** de ir para a base,
   * até `continuar()` ser chamado. `parado` resolve quando lá chegou.
   */
  pararAntesDe: string | null = null;
  readonly parado: Promise<void>;
  #chegou: () => void = () => {};
  #largar: () => void = () => {};
  readonly #espera: Promise<void>;
  readonly #cliente: pg.Client;

  constructor(cliente: pg.Client) {
    this.#cliente = cliente;
    this.parado = new Promise((resolver) => {
      this.#chegou = resolver;
    });
    this.#espera = new Promise((resolver) => {
      this.#largar = resolver;
    });
  }

  /** Deixa seguir a instrução que estava parada em `pararAntesDe`. */
  continuar(): void {
    this.#largar();
  }

  async query(sql: string, parametros: readonly unknown[] = []): Promise<ResultadoSql> {
    this.vistas.push({ sql, parametros });
    if (this.falharEm !== null && sql === this.falharEm) {
      throw new Error("falha de ensaio a meio da transacção");
    }
    if (this.pararAntesDe !== null && sql === this.pararAntesDe) {
      this.pararAntesDe = null;
      this.#chegou();
      await this.#espera;
    }
    return this.#cliente.query(sql, [...parametros]);
  }

  /** Tudo o que foi para a base, como texto: é aqui que se procura um canário. */
  emTexto(): string {
    return this.vistas
      .map(({ sql, parametros }) =>
        [
          sql,
          ...parametros.map((p) =>
            p instanceof Uint8Array ? Buffer.from(p).toString("latin1") : String(p),
          ),
        ].join("\u0000"),
      )
      .join("\n");
  }
}

/** Contagens das tabelas de identidade de um tenant, vistas pelo administrador. */
export async function contar(
  admin: pg.Client,
  tenant: string,
): Promise<{ contactos: number; endpoints: number; deks: number }> {
  const { rows } = await admin.query(
    "SELECT " +
      "(SELECT count(*) FROM platform.contacts WHERE tenant_id = $1)::int AS contactos, " +
      "(SELECT count(*) FROM platform.contact_endpoints WHERE tenant_id = $1)::int AS endpoints, " +
      "(SELECT count(*) FROM platform.contact_deks WHERE tenant_id = $1)::int AS deks",
    [tenant],
  );
  return rows[0] as { contactos: number; endpoints: number; deks: number };
}

/** Uma fotografia das três tabelas de um tenant, para comparar antes e depois. */
export async function fotografia(admin: pg.Client, tenant: string): Promise<string> {
  const partes: string[] = [];
  for (const [tabela, ordem] of [
    ["contacts", "contact_id"],
    ["contact_deks", "dek_id"],
    ["contact_endpoints", "id"],
  ] as const) {
    const { rows } = await admin.query(
      `SELECT * FROM platform.${tabela} WHERE tenant_id = $1 ORDER BY ${ordem}`,
      [tenant],
    );
    partes.push(
      JSON.stringify(rows, (_chave, valor: unknown) =>
        valor !== null &&
        typeof valor === "object" &&
        (valor as { type?: unknown }).type === "Buffer"
          ? Buffer.from((valor as { data: number[] }).data).toString("hex")
          : valor,
      ),
    );
  }
  return partes.join("\n");
}

/** Corre `trabalho` sobre `itens` com `n` execuções em paralelo, cada uma com o seu cliente. */
export async function emParalelo<T>(
  clientes: readonly pg.Client[],
  itens: readonly T[],
  trabalho: (cliente: pg.Client, item: T, indice: number) => Promise<void>,
): Promise<void> {
  let proximo = 0;
  await Promise.all(
    clientes.map(async (cliente) => {
      for (;;) {
        const indice = proximo;
        proximo += 1;
        const item = itens[indice];
        if (item === undefined) return;
        await trabalho(cliente, item, indice);
      }
    }),
  );
}

/**
 * Corre `trabalhos` com a linha que `trinco` tranca já trancada pelo `admin`, e
 * só a larga quando **todas** as ligações estiverem à espera dela.
 *
 * Um `Promise.all` de duas instruções pode não se sobrepor dentro do servidor: a
 * segunda lê o que a primeira já confirmou, e o ensaio de concorrência passa com
 * e sem o `FOR UPDATE` que devia medir. Aqui as duas tiram o instantâneo antes
 * de qualquer escrita. A espera é melhor-esforço e não afirma nada: se passar do
 * limite, a linha larga-se e decidem as asserções de quem chama.
 */
export async function comALinhaTrancada<T>(
  admin: pg.Client,
  trinco: { readonly sql: string; readonly valores: readonly unknown[] },
  trabalhos: readonly { readonly cliente: pg.Client; readonly correr: () => Promise<T> }[],
  limiteMs = 5_000,
): Promise<T[]> {
  const pids: number[] = [];
  for (const { cliente } of trabalhos) {
    const { rows } = await cliente.query<{ pid: number }>("SELECT pg_backend_pid() AS pid");
    pids.push(rows[0]?.pid ?? 0);
  }
  await admin.query("BEGIN");
  let resultados: Promise<T[]>;
  try {
    await admin.query(trinco.sql, [...trinco.valores]);
    resultados = Promise.all(trabalhos.map(({ correr }) => correr()));
    // Uma rejeição antes do `await` de baixo não pode derrubar o processo.
    resultados.catch(() => undefined);
    const fim = Date.now() + limiteMs;
    while (Date.now() < fim) {
      // `pg_blocking_pids` e não `pg_stat_activity`, que fica congelada dentro de
      // uma transacção.
      const { rows } = await admin.query<{ todos: boolean }>(
        "SELECT bool_and(cardinality(pg_blocking_pids(p)) > 0) AS todos FROM unnest($1::int[]) p",
        [pids],
      );
      if (rows[0]?.todos === true) break;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
  } finally {
    await admin.query("COMMIT");
  }
  return await resultados;
}

/**
 * Tira da base tudo o que é destas lojas, em qualquer tabela com `tenant_id` (KAM-537).
 *
 * Os ficheiros correm pela ordem do nome sobre a mesma base, e o `limpar` do `lote.bd` apaga todos os registos: um que
 * fique com um aviso preso parte-o. Sem *triggers* nem chaves estrangeiras, por isso a ordem não conta.
 */
export async function apagarLojas(admin: pg.Client, tenants: readonly string[]): Promise<void> {
  if (tenants.length === 0) return;
  const { rows } = await admin.query<{ tabela: string }>(
    `SELECT format('%I.%I', c.table_schema, c.table_name) AS tabela
       FROM information_schema.columns c JOIN information_schema.tables t USING (table_schema, table_name)
      WHERE c.column_name = 'tenant_id' AND c.data_type = 'uuid' AND t.table_type = 'BASE TABLE'
        AND c.table_schema NOT IN ('pg_catalog', 'information_schema')`,
  );
  await admin.query("SET session_replication_role = replica");
  try {
    for (const { tabela } of rows) {
      // Uma tabela só de juntar recusa o DELETE mesmo sem linhas: só se apaga onde as há.
      const ha = await admin.query(`SELECT 1 FROM ${tabela} WHERE tenant_id = ANY ($1::uuid[]) LIMIT 1`, [tenants]);
      if (ha.rowCount !== 0) await admin.query(`DELETE FROM ${tabela} WHERE tenant_id = ANY ($1::uuid[])`, [tenants]);
    }
    await admin.query("DELETE FROM platform.tenants WHERE id = ANY ($1::uuid[])", [tenants]);
  } finally {
    await admin.query("SET session_replication_role = origin");
  }
}
