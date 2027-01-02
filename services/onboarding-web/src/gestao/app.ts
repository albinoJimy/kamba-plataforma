/**
 * As rotas da página dos gestores (KAM-651). Aqui só se lê. Os `POST` são os da chave, em `./rotas_da_entrada.ts`
 * (KAM-652), e os das respostas, em `./rotas_das_decisoes.ts`, que não decidem: entregam ao porteiro o que a pessoa assinou (KAM-654).
 * O dos documentos, em `./documentos.ts`, traz as páginas de um que a pessoa já assinou para abrir (KAM-656).
 *
 * **Falha fechada, três vezes.** Sem quem prove a identidade (`./entrada.ts`) recusa tudo; sem a linha na auditoria não há leitura
 * (`./leituras.ts`); e se uma das listas falhar não se mostra nenhuma, porque uma página com parte dos casos lê-se como se
 * fossem todos.
 *
 * Serve-a o processo `../gestao.ts`. Nunca se monta no `app.ts`, que é público.
 */

import { Hono } from "hono";

import { SERVICE } from "../meta.ts";
import { paginaDasMensalidades, paginaDosCustos } from "./contas.ts";
import { rotaDosDocumentos } from "./documentos.ts";
import { segredoDoCookie } from "./entrada.ts";
import { paginaDaLista, paginaDoCaso } from "./pagina.ts";
import { rotasDaEntrada } from "./rotas_da_entrada.ts";
import { rotasDasDecisoes } from "./rotas_das_decisoes.ts";
import { type OpcoesDaGestao, naoHa, servir } from "./servir.ts";
import { type Lista, casosDaLista } from "./textos.ts";

export function criarGestao(pedidas: OpcoesDaGestao): Hono {
  const app = new Hono();
  const entrada = pedidas.entrada;
  const opcoes = entrada === undefined ? pedidas
    : { ...pedidas, quemE: (cabecalhos: Headers) => entrada.quemE(segredoDoCookie(cabecalhos.get("cookie"))) };
  app.get("/healthz", (c) => c.json({ status: "ok", service: SERVICE }));
  if (entrada !== undefined) rotasDaEntrada(app, entrada, opcoes.falhou);
  const decide = entrada !== undefined && opcoes.porteiro !== undefined;
  if (decide) rotasDasDecisoes(app, opcoes, entrada, opcoes.porteiro);
  const abre = decide && opcoes.documentos !== undefined;
  if (abre) rotaDosDocumentos(app, opcoes, entrada, opcoes.documentos);

  app.get("/", (c) =>
    servir(opcoes, c, async (nonce, gestor, listas) => {
      const grupos: [Lista, ReturnType<typeof casosDaLista>][] = [];
      // Uma a uma: cada abertura tranca a cadeia de auditoria da plataforma até confirmar.
      for (const lista of listas) grupos.push([lista, casosDaLista(lista, await opcoes.ler(lista, gestor), gestor.pessoa)]);
      return [200, paginaDaLista(nonce, gestor.pessoa, grupos, opcoes.agora?.() ?? new Date())];
    }));

  // Quem decide pagamentos vê também o que as lojas pagam e custam, como na consola (KAM-657).
  app.get("/mensalidades", (c) =>
    servir(opcoes, c, async (nonce, gestor, listas) =>
      listas.includes("mensalidades") ? [200, paginaDasMensalidades(nonce, gestor.pessoa, await opcoes.ler("mensalidades", gestor))] : naoHa(nonce)));
  app.get("/custos", (c) =>
    servir(opcoes, c, async (nonce, gestor, listas) =>
      listas.includes("mensalidades") ? [200, paginaDosCustos(nonce, gestor.pessoa, await opcoes.ler("custos", gestor))] : naoHa(nonce)));

  app.get("/caso/:lista/:id", (c) =>
    servir(opcoes, c, async (nonce, gestor, listas) => {
      const lista = listas.find((l) => l === c.req.param("lista"));
      if (lista === undefined) return naoHa(nonce);
      const caso = casosDaLista(lista, await opcoes.ler(lista, gestor), gestor.pessoa).find((x) => x.id === c.req.param("id"));
      return caso === undefined ? naoHa(nonce) : [200, paginaDoCaso(nonce, gestor.pessoa, caso, decide, abre)];
    }));

  app.notFound((c) => servir(opcoes, c, async (nonce) => naoHa(nonce)));
  return app;
}
