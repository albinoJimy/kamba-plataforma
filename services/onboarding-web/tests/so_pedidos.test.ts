/**
 * O `onboarding-web` só serve pedidos (KAM-521).
 *
 * Numa instalação há dois ao mesmo tempo durante uns segundos. Uma tarefa com hora ou um consumidor de
 * eventos posto aqui corria a dobrar: o lugar deles é o `onboarding-lote` ou o `onboarding-provisionamento`.
 *
 * Seguem-se os `import` a partir do `server.ts`, porque uma tarefa pode nascer em qualquer módulo que ele
 * carregue. O que o `core-ts` traz não se segue: procuram-se os nomes com que lá se arranca um consumidor ou
 * uma volta. Uma fábrica nova com outro nome escapa-lhe, e junta-se ao `ARRANCA`.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, relative, resolve } from "node:path";
import { it } from "node:test";
import { fileURLToPath } from "node:url";

const RAIZ = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
const FONTE = resolve(RAIZ, "services/onboarding-web/src");

const IMPORTA = /^(?:import|export)\s(?!type\b)[^;]*?from\s+"(\.[^"]+)";|^import\s+"(\.[^"]+)"|\bimport\("(\.[^"]+)"\)/gm;
const COMENTARIO = /^\s*(?:\*|\/\/|\/\*)/;
/** Relógios, e o que põe a correr um consumidor ou uma volta. */
const ARRANCA =
  /\b(?:setInterval|setTimeout|agendar|criar|criar(?:Trabalhador|Consumidor|Shim)\w*|servirRotaInterna)\(|\.correr\(|\bnew Worker\(|"(?:node:)?timers[^"]*"|\bLISTEN\b/g;

/** O que lá está e não corre no servidor, ou só corre sem a base. Um nome novo pede a mesma explicação. */
const CONHECIDOS: Record<string, string[]> = {
  // O guia em memória, sem o `onboarding-lote`: os manifestos têm sempre o endereço dele (o ensaio seguinte).
  "server.ts": ["setInterval("],
  // A classe e a rota do `onboarding-lote`; daqui só se lê o nome da credencial e dos caminhos.
  "lote/interno.ts": ["servirRotaInterna(", "agendar(", "setInterval(", ".correr("],
  // Correm no telefone de quem abre a página.
  "pagina.ts": ["setTimeout(", "setTimeout(", "setInterval("],
  "pagina_guia.ts": ["setTimeout(", "setTimeout("],
  "painel/importacao.ts": ["setTimeout("],
  "painel/assistente.ts": ["setTimeout("],
  // O prazo de um ficheiro a chegar: vive dentro do pedido e limpa-se com ele.
  "documentos/rotas.ts": ["setTimeout("],
  "documentos/pagina.ts": ["setTimeout(", "setTimeout(", "setTimeout(", "setTimeout(", "setTimeout("],
};

function carregados(entrada: string): string[] {
  const vistos = new Set<string>();
  const porVer = [entrada];
  for (let f = porVer.pop(); f !== undefined; f = porVer.pop()) {
    if (vistos.has(f)) continue;
    vistos.add(f);
    for (const m of readFileSync(f, "utf8").matchAll(IMPORTA)) porVer.push(resolve(dirname(f), (m[1] ?? m[2] ?? m[3])!));
  }
  return [...vistos];
}

it("o servidor das páginas não consome eventos nem corre tarefas com hora", () => {
  const ficheiros = carregados(resolve(FONTE, "server.ts"));
  assert.ok(ficheiros.length > 40, `só segui ${ficheiros.length} ficheiros`);
  const achados: Record<string, string[]> = {};
  for (const f of ficheiros) {
    const codigo = readFileSync(f, "utf8").split("\n").filter((l) => !COMENTARIO.test(l)).join("\n");
    const nomes = [...codigo.matchAll(ARRANCA)].map((m) => m[0]);
    if (nomes.length > 0) achados[relative(FONTE, f)] = nomes;
  }
  const ordenar = (x: Record<string, string[]>): string =>
    JSON.stringify(Object.entries(x).map(([f, n]) => [f, [...n].sort()]).sort(), null, 1);
  assert.equal(ordenar(achados), ordenar(CONHECIDOS));
});

for (const ambiente of ["staging", "prod"]) {
  it(`em ${ambiente}, o guia vai pelo lote e o estado vive na base`, () => {
    const manifesto = readFileSync(resolve(RAIZ, `infra/k3s/${ambiente}/manifestos/onboarding-web.yaml`), "utf8");
    assert.match(manifesto, /- "services\/onboarding-web\/src\/server\.ts"/);
    assert.match(manifesto, /name: "ONBOARDING_LOTE_INTERNO_URL"\n\s*value: "http:\/\/[a-z-]+:\d+"/);
    assert.match(manifesto, /ONBOARDING_APP_DB_URL=\\"\$\{ONBOARDING_APP_DB_URL:\?\}/);
  });
}
