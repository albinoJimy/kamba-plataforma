/**
 * O `produtor` dos eventos (KAM-266 e KAM-282).
 *
 * O `evt_emitir` toma o `application_name` da ligação por omissão (revisão
 * `0004`), e o `lerEnvelope` recusa um `produtor` vazio. Uma ligação sem ele
 * bloqueia em silêncio todos os eventos que emite. Os processos ligam-se ao
 * importar, e por isso lê-se o texto — pela árvore sintáctica, porque uma
 * expressão regular não distingue um comentário de uma ligação.
 *
 * Varre o `src` de todos os serviços e pacotes e não só o do COM: uma
 * fábrica num pacote escapava a uma varredura por serviço.
 */

import assert from "node:assert/strict";
import { globSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

import ts from "typescript";

const RAIZ = fileURLToPath(new URL("../../../", import.meta.url));

/**
 * As ligações que **não emitem** e por isso podem não dizer o nome. Fechada: a
 * chave é o ficheiro e a variável, cada uma serve **uma** ligação, e uma entrada
 * que não sirva nenhuma falha.
 *
 * O `evt_emitir` corre com os privilégios de quem chama, e só o `kamba_app`
 * (`0004`) e o `kamba_batch` (`0058`) inserem no *outbox*.
 */
const NAO_EMITEM: Readonly<Record<string, string>> = {
  "services/com/src/payments/consumidor.ts#operacao":
    "kamba_batch: lê a evt_subscricoes no arranque e fecha-se",
  "services/worker-canal/src/consumidor.ts#operacao":
    "kamba_batch: lê a evt_subscricoes e a DLQ, e repõe na fila o que já foi emitido",
  "services/worker-canal/src/consumidor.ts#envios":
    "kamba_app: o Saida escreve na outbound_messages, e a saída não emite evento",
  "services/worker-canal/src/consumidor.ts#pool":
    "kamba_identity: sem INSERT no outbox; lê o destinatário",
  "services/worker-canal/src/consumidor.ts#cliente":
    "kamba_app: o consumo do outbound escreve na events_consumed, na events_dlq e o entregue_at da agent_replies",
  "services/worker-canal/src/entrada.ts#resolvedorBd":
    "kamba_resolver: sem INSERT no outbox; resolve o canal",
  "services/worker-canal/src/entrada.ts#identidadeBd":
    "kamba_identity: sem INSERT no outbox; quem emite a fusão é a ligação bd",
  "services/worker-canal/src/entrada.ts#cliente":
    "kamba_app: o consumo da activação só esquece o tenant na cache do CHR",
  "services/worker-canal/src/entrada.ts#deUmFicheiro":
    "kamba_app: a `med-recuperar` só marca o ficheiro na media_assets (KAM-402)",
  "services/worker-canal/src/publicador.ts#bd":
    "kamba_batch: lê o outbox, arquiva e marca; não emite",
};

interface Ligacao {
  /** `ficheiro#variável`, como na lista. */
  readonly chave: string;
  readonly onde: string;
  readonly comNome: boolean;
}

type Fontes = ReadonlyMap<string, string>;

function fontesDoRepositorio(): Fontes {
  const ficheiros = globSync(["services/*/src/**/*.ts", "packages/*/src/**/*.ts"], { cwd: RAIZ });
  return new Map(
    ficheiros.map((f) => [f.replaceAll("\\", "/"), readFileSync(`${RAIZ}/${f}`, "utf8")] as const),
  );
}

/** Uma cadeia que se vê não ser vazia: um literal, ou um molde com prefixo. */
function nomeLegivel(valor: ts.Expression): boolean {
  if (ts.isStringLiteralLike(valor)) return valor.text.trim() !== "";
  return ts.isTemplateExpression(valor) && valor.head.text.trim() !== "";
}

/** O `application_name` está nas opções? O que não se lê no texto conta como não. */
function dizONome(opcoes: ts.Expression | undefined, ajudantes: ReadonlyMap<string, ts.FunctionDeclaration>): boolean {
  if (opcoes === undefined) return false;
  if (ts.isCallExpression(opcoes)) {
    const ajudante = ts.isIdentifier(opcoes.expression) ? ajudantes.get(opcoes.expression.text) : undefined;
    // Só um corpo que é um `return`: com dois caminhos, um deles podia não o dizer.
    const corpo = ajudante?.body?.statements;
    const unico = corpo?.length === 1 ? corpo[0] : undefined;
    return unico !== undefined && ts.isReturnStatement(unico) && dizONome(unico.expression, new Map());
  }
  if (!ts.isObjectLiteralExpression(opcoes)) return false;
  let diz = false;
  for (const p of opcoes.properties) {
    // Um espalhamento depois do nome pode trocá-lo por vazio: vale o último.
    if (ts.isSpreadAssignment(p)) diz = dizONome(p.expression, ajudantes);
    else if (p.name !== undefined && ts.isComputedPropertyName(p.name)) diz = false;
    else if (p.name?.getText().replaceAll(/["']/g, "") === "application_name") {
      diz = ts.isPropertyAssignment(p) && nomeLegivel(p.initializer);
    }
  }
  return diz;
}

/** A variável em que a ligação fica, ou `?`. */
function variavelDe(no: ts.Node): string {
  for (let n = no.parent; n !== undefined && !ts.isBlock(n); n = n.parent) {
    if (ts.isVariableDeclaration(n) && ts.isIdentifier(n.name)) return n.name.text;
  }
  return "?";
}

const CLASSES = new Set(["Client", "Pool"]);

/** As ligações de um ficheiro, e as formas de usar o `pg` que a varredura não segue. */
function ler(
  ficheiro: string,
  fonte: ts.SourceFile,
  ajudantes: ReadonlyMap<string, ts.FunctionDeclaration>,
): { ligacoes: Ligacao[]; formas: string[] } {
  const espacos = new Set<string>();
  const classes = new Set<string>();
  const ligacoes: Ligacao[] = [];
  const formas: string[] = [];
  const onde = (no: ts.Node) => `${ficheiro}:${fonte.getLineAndCharacterOfPosition(no.getStart(fonte)).line + 1}`;
  const ePg = (e: ts.Node | undefined) =>
    e !== undefined && ts.isStringLiteralLike(e) && (e.text === "pg" || e.text.startsWith("pg/") || e.text === "pg-pool");

  for (const s of fonte.statements) {
    if (ts.isExportDeclaration(s) && ePg(s.moduleSpecifier) && !s.isTypeOnly) formas.push(`${onde(s)}: reexporta o pg`);
    // Em dois passos: `import { Client } from "pg"; export { Client };`.
    if (ts.isExportDeclaration(s) && !s.isTypeOnly && s.exportClause && ts.isNamedExports(s.exportClause) && !s.moduleSpecifier) {
      for (const n of s.exportClause.elements) {
        const local = (n.propertyName ?? n.name).text;
        if (!n.isTypeOnly && (classes.has(local) || espacos.has(local))) formas.push(`${onde(n)}: reexporta ${local}`);
      }
    }
    if (!ts.isImportDeclaration(s) || !ePg(s.moduleSpecifier) || s.importClause === undefined) continue;
    if (s.importClause.isTypeOnly) continue;
    if (s.importClause.name) espacos.add(s.importClause.name.text);
    const nomes = s.importClause.namedBindings;
    if (nomes && ts.isNamespaceImport(nomes)) espacos.add(nomes.name.text);
    if (nomes && ts.isNamedImports(nomes)) {
      for (const n of nomes.elements) {
        const original = (n.propertyName ?? n.name).text;
        if (n.isTypeOnly) continue;
        if (original === "default") espacos.add(n.name.text);
        else if (CLASSES.has(original)) classes.add(n.name.text);
      }
    }
  }

  /** `Client`, `Pool`, `pg.Client`, `pg.Pool`, ou o próprio `pg` em posição de valor. */
  const eClasse = (e: ts.Node): boolean =>
    (ts.isIdentifier(e) && classes.has(e.text)) ||
    (ts.isPropertyAccessExpression(e) && ts.isIdentifier(e.expression) && espacos.has(e.expression.text) && CLASSES.has(e.name.text));

  const andar = (no: ts.Node): void => {
    if (ts.isTypeNode(no) && !ts.isExpressionWithTypeArguments(no)) return;
    if (ts.isImportDeclaration(no) || ts.isExportDeclaration(no)) return;
    if (ts.isCallExpression(no)) {
      const carrega = no.expression.kind === ts.SyntaxKind.ImportKeyword || no.expression.getText(fonte) === "require";
      if (carrega && ePg(no.arguments[0])) formas.push(`${onde(no)}: carrega o pg em execução`);
    }
    if (ts.isNewExpression(no) && eClasse(no.expression)) {
      ligacoes.push({
        chave: `${ficheiro}#${variavelDe(no)}`,
        onde: onde(no),
        comNome: dizONome(no.arguments?.[0], ajudantes),
      });
      no.arguments?.forEach(andar);
      return;
    }
    if (eClasse(no)) {
      formas.push(`${onde(no)}: usa ${no.getText(fonte)} sem ser num new`);
      return;
    }
    if (ts.isPropertyAccessExpression(no)) {
      // `pg.default.Pool` e `pg.native.Client` são as mesmas classes por outro nome.
      if (ts.isIdentifier(no.expression) && espacos.has(no.expression.text)) {
        if (no.name.text !== "types") formas.push(`${onde(no)}: usa ${no.getText(fonte)}`);
        return;
      }
      return andar(no.expression);
    }
    if (ts.isIdentifier(no) && espacos.has(no.text)) formas.push(`${onde(no)}: usa ${no.text} inteiro`);
    ts.forEachChild(no, andar);
  };
  andar(fonte);
  return { ligacoes, formas };
}

function funcoesDe(fonte: ts.SourceFile, nome?: string): ts.FunctionDeclaration[] {
  return fonte.statements.filter(ts.isFunctionDeclaration).filter((s) => s.name && (nome === undefined || s.name.text === nome));
}

/**
 * Os ajudantes que um ficheiro vê: os que declara, e os que importa pelo nome do
 * mesmo `src`, se lá só houver um. Um nome igual noutro ficheiro não serve.
 */
function ajudantesDe(
  fonte: ts.SourceFile,
  doMesmoSrc: readonly (readonly [string, ts.SourceFile])[],
): ReadonlyMap<string, ts.FunctionDeclaration> {
  const ajudantes = new Map<string, ts.FunctionDeclaration>();
  for (const s of fonte.statements) {
    if (!ts.isImportDeclaration(s) || !ts.isStringLiteral(s.moduleSpecifier) || !s.moduleSpecifier.text.startsWith(".")) continue;
    const nomes = s.importClause?.namedBindings;
    if (nomes === undefined || !ts.isNamedImports(nomes)) continue;
    for (const n of nomes.elements) {
      const achadas = n.propertyName ? [] : doMesmoSrc.flatMap(([, a]) => funcoesDe(a, n.name.text));
      if (achadas.length === 1 && achadas[0]) ajudantes.set(n.name.text, achadas[0]);
    }
  }
  for (const s of funcoesDe(fonte)) if (s.name) ajudantes.set(s.name.text, s);
  return ajudantes;
}

const arvoresLidas = new Map<string, ts.SourceFile>();
/** A árvore de um texto, lida uma vez: as trocas do ensaio só mudam um ficheiro. */
function arvoreDe(ficheiro: string, texto: string): ts.SourceFile {
  const chave = `${ficheiro}:${texto}`;
  const lida = arvoresLidas.get(chave) ?? ts.createSourceFile(ficheiro, texto, ts.ScriptTarget.Latest, true);
  arvoresLidas.set(chave, lida);
  return lida;
}

/** Os problemas, um por linha. Lista vazia quer dizer conforme. */
function verificar(fontes: Fontes, excepcoes: Readonly<Record<string, string>>): string[] {
  // Só se lê o que fala do `pg` ou do nome: um ficheiro sem nenhum dos dois não
  // abre ligação nem é ajudante, e ler os outros custava o ensaio inteiro.
  const arvores = [...fontes].filter(([, t]) => /["'`]pg\b|application_name/.test(t)).map(([f, t]) => [f, arvoreDe(f, t)] as const);
  const problemas: string[] = [];
  const todas: Ligacao[] = [];
  for (const [ficheiro, fonte] of arvores) {
    const src = ficheiro.slice(0, ficheiro.indexOf("/src/") + 5);
    const { ligacoes, formas } = ler(ficheiro, fonte, ajudantesDe(fonte, arvores.filter(([o]) => o.startsWith(src))));
    todas.push(...ligacoes);
    problemas.push(...formas);
  }
  for (const l of todas) {
    if (!l.comNome && !Object.hasOwn(excepcoes, l.chave)) problemas.push(`${l.onde}: ligação sem application_name (${l.chave})`);
  }
  for (const [chave, razao] of Object.entries(excepcoes)) {
    const servidas = todas.filter((l) => l.chave === chave && !l.comNome).length;
    if (servidas !== 1) problemas.push(`entrada ${servidas === 0 ? "morta" : "ambígua"} na lista: ${chave}`);
    if (razao.trim() === "") problemas.push(`entrada sem razão na lista: ${chave}`);
  }
  return problemas;
}

const FONTES = fontesDoRepositorio();

test("KAM-282: nenhuma ligação de um serviço fica sem application_name, salvo as que não emitem", () => {
  assert.deepEqual(verificar(FONTES, NAO_EMITEM), []);
});

test("KAM-282: a varredura vê as ligações de todos os serviços que as abrem", () => {
  // Uma varredura que não encontre nada dá verde. Conta-se por outro caminho.
  const novos = [...FONTES].flatMap(([f, t]) =>
    t.split("\n").filter((l) => !/^\s*(\*|\/\/)/.test(l) && /\bnew (pg\.)?(Client|Pool)\(/.test(l)).map(() => f),
  );
  const servicos = new Set(novos.map((f) => f.split("/")[1]));
  assert.deepEqual([...servicos].sort(), ["com", "gwy", "onboarding-web", "pay", "worker-canal"]);
  // Sem lista nenhuma, o que aparece é cada entrada dela, e nada mais.
  assert.equal(verificar(FONTES, {}).length, Object.keys(NAO_EMITEM).length);
});

test("KAM-282: tirar o nome às ligações que emitem é recusado", () => {
  for (const [ficheiro, nome] of [
    ["services/com/src/server.ts", 'application_name: "com"'],
    ["services/com/src/payments/consumidor.ts", "application_name: `com:${qual}`"],
    ["services/worker-canal/src/entrada.ts", 'application_name: "worker-canal:entrada"'],
    ["services/worker-canal/src/hnd_servidor.ts", 'application_name: "worker-canal:hnd"'],
  ] as const) {
    const texto = FONTES.get(ficheiro) ?? "";
    assert.equal(texto.split(nome).length, 2, `${ficheiro} tem de ter ${nome} uma vez`);
    for (const troca of ["", 'application_name: ""']) {
      const problemas = verificar(new Map(FONTES).set(ficheiro, texto.replace(nome, troca)), NAO_EMITEM);
      // Uma entrada da lista na mesma chave pode ficar ambígua; o que não pode é calar.
      assert.ok(problemas.some((p) => p.includes(ficheiro)), `${ficheiro} com ${troca || "nada"}`);
    }
  }
});

/** O canário: cada forma que a varredura tem de recusar, e as que tem de aceitar. */
const f = (texto: string): Fontes => new Map([["services/x/src/a.ts", texto]]);
const RECUSADAS: readonly (readonly [string, string])[] = [
  ["sem opções", 'import { Client } from "pg"; const c = new Client();'],
  ["sem parênteses", 'import { Client } from "pg"; const c = new Client;'],
  ["sem nome", 'import pg from "pg"; const c = new pg.Pool({ max: 1 });'],
  ["nome vazio", 'import pg from "pg"; const c = new pg.Pool({ application_name: "" });'],
  ["nome que não se lê", 'import pg from "pg"; const c = new pg.Pool({ application_name: nome });'],
  ["nome só num comentário", 'import pg from "pg"; const c = new pg.Pool({ /* application_name: "x" */ });'],
  ["nome num objecto de dentro", 'import pg from "pg"; const c = new pg.Pool({ ssl: { application_name: "x" } });'],
  ["espalhamento por cima do nome", 'import pg from "pg"; const c = new pg.Pool({ application_name: "x", ...o });'],
  ["opções por variável", 'import pg from "pg"; const c = new pg.Pool(opcoes);'],
  ["ajudante sem nome", 'import pg from "pg"; function o() { return { max: 1 }; } const c = new pg.Pool(o());'],
  ["ajudante com dois caminhos", 'import pg from "pg"; function o(a) { if (a) return {}; return { application_name: "x" }; } const c = new pg.Pool(o(1));'],
  ["importação com outro nome", 'import { Client as Outro } from "pg"; const c = new Outro({});'],
  ["espaço de nomes", 'import * as p from "pg"; const c = new p.Client({});'],
  ["a classe numa variável", 'import pg from "pg"; const P = pg.Pool; const c = new P({});'],
  ["a classe desestruturada", 'import pg from "pg"; const { Pool } = pg; const c = new Pool({});'],
  ["a classe como argumento", 'import { Client } from "pg"; abrir(Client);'],
  ["a classe estendida", 'import { Client } from "pg"; class C extends Client {}'],
  ["importação em execução", 'const { Client } = await import("pg"); const c = new Client({});'],
  ["reexportação", 'export { Client } from "pg";'],
  ["reexportação em dois passos", 'import { Client } from "pg"; export { Client };'],
  ["reexportação do espaço de nomes", 'import pg from "pg"; export { pg as bd };'],
  ["pg.default", 'import * as pg from "pg"; const c = new pg.default.Pool({});'],
  ["pg.native", 'import pg from "pg"; const c = new pg.native.Client({});'],
  ["desestruturada de pg.default", 'import * as pg from "pg"; const { Pool } = pg.default;'],
  ["importação em execução com crases", "const { Client } = await import(`pg`);"],
  ["ajudante que é uma seta", 'import pg from "pg"; const o = () => ({ application_name: "x" }); const c = new pg.Pool(o());'],
];
const ACEITES: readonly (readonly [string, string])[] = [
  ["literal", 'import { Client } from "pg"; const c = new Client({ application_name: "x" });'],
  ["molde com prefixo", 'import { Client } from "pg"; const c = new Client({ application_name: `x:${y}` });'],
  ["ajudante", 'import pg from "pg"; function o() { return { application_name: "x" }; } const c = new pg.Pool(o());'],
  ["ajudante e nome por cima", 'import pg from "pg"; const c = new pg.Pool({ ...o(), application_name: "x" });'],
  ["só o tipo", 'import type { Client } from "pg"; import pg from "pg"; let c: pg.Pool | null = null; let d: Client;'],
  ["outro módulo", 'import { Client } from "outro"; const c = new Client();'],
  ["só um comentário", "// new Client()\nconst a = 1;"],
];

for (const [nome, texto] of RECUSADAS) {
  test(`KAM-282: canário — recusa: ${nome}`, () => assert.notDeepEqual(verificar(f(texto), {}), []));
}
for (const [nome, texto] of ACEITES) {
  test(`KAM-282: canário — aceita: ${nome}`, () => assert.deepEqual(verificar(f(texto), {}), []));
}

test("KAM-282: canário — um ajudante com o mesmo nome noutro ficheiro não serve", () => {
  const bom = 'export function o() { return { application_name: "x" }; }';
  const abre = 'import pg from "pg"; const c = new pg.Pool(o());';
  const dois = (b: string) => verificar(new Map([["services/x/src/a.ts", bom], ["services/x/src/b.ts", b]]), {}).length;
  assert.equal(dois(`import { o } from "./a.ts"; ${abre}`), 0);
  assert.equal(dois(`const o = () => ({ max: 1 }); ${abre}`), 1);
  assert.equal(dois(`import { o } from "outro"; ${abre}`), 1);
  assert.equal(dois(`import { p as o } from "./a.ts"; ${abre}`), 1);
});

test("KAM-282: canário — a lista serve uma ligação cada, e não guarda entradas mortas", () => {
  const sem = 'import { Client } from "pg"; const c = new Client({});';
  const com = 'import { Client } from "pg"; const c = new Client({ application_name: "x" });';
  const lista = { "services/x/src/a.ts#c": "não emite" };
  assert.deepEqual(verificar(f(sem), lista), []);
  assert.deepEqual(verificar(f(com), lista), ["entrada morta na lista: services/x/src/a.ts#c"]);
  assert.deepEqual(verificar(f("const a = 1;"), lista), ["entrada morta na lista: services/x/src/a.ts#c"]);
  assert.deepEqual(verificar(f(`${sem} { const c = new Client({}); }`), lista), ["entrada ambígua na lista: services/x/src/a.ts#c"]);
  assert.deepEqual(verificar(f(sem), { "services/x/src/a.ts#c": " " }), ["entrada sem razão na lista: services/x/src/a.ts#c"]);
});
