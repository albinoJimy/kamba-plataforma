/**
 * A página onde o dono fala com o Assistente dele (KAM-526).
 *
 *     GET   /painel/assistente       a página: a conversa, as fotografias e os botões
 *     POST  /painel/conversa/botao   `{"resposta", "botao"}`, um botão de uma resposta do Assistente
 *
 * A conversa e as fotografias são as rotas do `./rotas_conversa.ts`. É o Assistente **do dono**: com o
 * cliente fala-se no Chatwoot ou no WhatsApp da loja.
 *
 * **Um botão não é texto.** Escrever «sim», ou o identificador de um botão, continua a ser uma mensagem.
 * O que o dono carrega só vale se uma resposta desta conversa o mostrou, e o AGR confere-o outra vez
 * antes do grafo. O prazo e a execução única são da `owner_actions`, como no WhatsApp.
 *
 * A página pergunta pela resposta de tempos a tempos, porque ela chega por evento: de dois em dois
 * segundos no minuto a seguir a um envio, depois de quinze em quinze, e nada com a página escondida
 * (*proposta*).
 *
 * Sem a `KAMBA_ASSISTENTE_NO_PAINEL`, as duas rotas respondem 404, e o menu e a página «Canal» não a
 * mostram.
 */

import type { Hono } from "hono";

import { MAXIMO_DA_MENSAGEM } from "@kamba/core-ts/dono";

import { escapar, moldura, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { corpoDaReentrada, html, json, nonce, type ContextoDoPainel } from "./rotas_comum.ts";

/**
 * O guião da página. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`: o que o Assistente escreve entra
 * por `textContent`, e nunca como HTML.
 *
 * Uma fotografia de telemóvel passa muitas vezes dos 5 MB do servidor: reduz-se aqui, e sai sem os dados
 * do sítio onde foi tirada. Se o navegador não a sabe ler, segue como está e o servidor decide.
 */
export const GUIAO_DO_ASSISTENTE = String.raw`
(function () {
  var lista = document.getElementById('conversa'), saida = document.getElementById('saida');
  var f = document.getElementById('escrever'), foto = document.getElementById('foto');
  var vistas = {}, ultima = null, rapidoAte = 0, porResponder = false, aLer = false, fim = false, relogio = null;
  var ERROS = {
    sessao: 'A sessão terminou. Entre outra vez no painel.',
    sem_canal: 'Ligue primeiro o número de WhatsApp da loja, na página «Canal».',
    sem_dono: 'A loja ainda não tem o dono registado. Fale com a KAMBÁ.',
    nao_encontrado: 'Este botão já não está disponível. Escreva ao assistente o que quer fazer.',
    tipo: 'Esta fotografia não se consegue ler. Envie uma em JPEG ou PNG.',
    tamanho: 'A fotografia é grande demais. Envie uma até 5 MB.',
    a_tratar: 'Esta fotografia ainda está a ser guardada. Espere um minuto e envie-a outra vez.',
    ocupado: 'Já enviou muitas mensagens seguidas. Espere uns minutos e tente outra vez.',
    com_pessoa: 'Esta conversa passou para uma pessoa, e o assistente está parado. Fale com a KAMBÁ.',
    rede: 'Sem ligação. Tente outra vez.'
  };
  var SEM_ASSISTENTE = {
    texto: 'A mensagem ficou guardada, mas o assistente não respondeu. Envie-a outra vez daqui a pouco.',
    foto: 'A fotografia ficou guardada, mas o assistente não respondeu. Envie-a outra vez daqui a pouco.',
    botao: 'O assistente não respondeu. Carregue outra vez daqui a pouco.'
  };

  var RESPONDE = 'O assistente está a responder...';

  function dizer(texto) { saida.textContent = texto; }

  function quando(em) {
    return new Date(em).toLocaleString('pt-PT', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: 'Africa/Luanda' });
  }

  function falar(autor, texto, em) {
    var d = document.createElement('li'), quem = document.createElement('strong');
    var p = document.createElement('p'), hora = document.createElement('small');
    d.className = 'fala ' + autor;
    quem.textContent = autor === 'dono' ? 'Você' : 'Assistente';
    p.textContent = texto;
    hora.textContent = quando(em);
    d.append(quem, p, hora);
    lista.append(d);
    return d;
  }

  function mostrar(e) {
    if (vistas[e.id]) return false;
    vistas[e.id] = true;
    var d = falar(e.autor, e.texto, e.em);
    if (e.botoes.length > 0) {
      var opcoes = document.createElement('div');
      opcoes.className = 'opcoes';
      e.botoes.forEach(function (b) {
        var botao = document.createElement('button');
        botao.type = 'button';
        botao.textContent = b.titulo;
        botao.addEventListener('click', function () { carregar(e.id, b, opcoes); });
        opcoes.append(botao);
      });
      d.append(opcoes);
    }
    return true;
  }

  function marcar() {
    clearTimeout(relogio);
    if (fim || document.hidden) return;
    relogio = setTimeout(ler, Date.now() < rapidoAte ? 2000 : 15000);
  }

  function parar(erro) { fim = true; porResponder = false; dizer(ERROS[erro]); }

  async function ler() {
    if (aLer || fim) return;
    aLer = true;
    try {
      var r = await fetch('/painel/conversa' + (ultima === null ? '' : '?depois=' + ultima), { credentials: 'same-origin', signal: AbortSignal.timeout(10000) });
      var j = await r.json().catch(function () { return {}; });
      if (r.status === 401) { parar('sessao'); return; }
      if (r.status === 409 && ERROS[j.erro]) { parar(j.erro); return; }
      if (r.status === 404) { ultima = null; return; }
      if (!r.ok) throw new Error('leitura');
      var novas = j.entradas.filter(mostrar);
      if (j.entradas.length > 0) ultima = j.entradas[j.entradas.length - 1].id;
      if (novas.length > 0) lista.lastElementChild.scrollIntoView({ block: 'end' });
      if (porResponder && novas.some(function (e) { return e.autor === 'assistente'; })) { porResponder = false; dizer(''); }
      if (porResponder && Date.now() >= rapidoAte) {
        porResponder = false;
        dizer('O assistente está a demorar. A resposta aparece aqui quando chegar.');
      }
      if (saida.dataset.leitura) { delete saida.dataset.leitura; if (!porResponder) dizer(''); }
    } catch (x) {
      if (!porResponder) { saida.dataset.leitura = '1'; dizer('Não foi possível ler a conversa. Tentamos outra vez sozinhos.'); }
    } finally { aLer = false; marcar(); }
  }

  // Devolve true se o assistente recebeu. A resposta pode chegar antes de este pedido acabar, e então um erro
  // dele já não interessa: dizer «não respondeu» com a resposta à vista fazia o dono enviar outra vez.
  async function enviar(rota, tipo, corpo, que) {
    porResponder = true;
    rapidoAte = Date.now() + 60000;
    dizer(que === 'foto' ? 'A enviar a fotografia...' : RESPONDE);
    marcar();
    var erro;
    try {
      var r = await fetch(rota, { method: 'POST', credentials: 'same-origin', headers: { 'content-type': tipo }, body: corpo });
      if (r.ok) {
        rapidoAte = Date.now() + 60000;
        if (porResponder) dizer(RESPONDE);
        return true;
      }
      var j = await r.json().catch(function () { return {}; });
      if (r.status === 401) { parar('sessao'); return false; }
      erro = j.erro === 'agr' ? SEM_ASSISTENTE[que] : (ERROS[j.erro] || 'Não foi possível enviar agora. Tente outra vez daqui a pouco.');
      if (!porResponder && r.status === 502) return true;
    } catch (x) {
      if (!porResponder) return true;
      erro = ERROS.rede;
    }
    porResponder = false;
    dizer(erro);
    return false;
  }

  function prender(controlos, preso) { controlos.forEach(function (c) { c.disabled = preso; }); }

  async function carregar(resposta, b, opcoes) {
    var botoes = Array.from(opcoes.querySelectorAll('button'));
    prender(botoes, true);
    if (await enviar('/painel/conversa/botao', 'application/json', JSON.stringify({ resposta: resposta, botao: b.id }), 'botao')) {
      var nota = document.createElement('p');
      nota.textContent = 'Escolheu «' + b.titulo + '».';
      opcoes.replaceChildren(nota);
    } else { prender(botoes, false); }
  }

  f.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    var texto = f.elements.texto.value.trim();
    if (texto === '') return;
    var botao = f.querySelector('button');
    prender([botao], true);
    if (await enviar('/painel/conversa', 'application/json', JSON.stringify({ texto: texto }), 'texto') &&
      f.elements.texto.value.trim() === texto) f.elements.texto.value = '';
    prender([botao], false);
  });

  async function reduzir(ficheiro) {
    if (ficheiro.size <= 1500000 && (ficheiro.type === 'image/jpeg' || ficheiro.type === 'image/png')) return ficheiro;
    try {
      var imagem = await createImageBitmap(ficheiro);
      var escala = Math.min(1, 1600 / Math.max(imagem.width, imagem.height));
      var tela = document.createElement('canvas');
      tela.width = Math.round(imagem.width * escala);
      tela.height = Math.round(imagem.height * escala);
      var pincel = tela.getContext('2d');
      pincel.fillStyle = '#fff';
      pincel.fillRect(0, 0, tela.width, tela.height);
      pincel.drawImage(imagem, 0, 0, tela.width, tela.height);
      return (await new Promise(function (ok) { tela.toBlob(ok, 'image/jpeg', 0.85); })) || ficheiro;
    } catch (x) { return ficheiro; }
  }

  if (foto) foto.addEventListener('change', async function () {
    var ficheiro = foto.files[0];
    if (!ficheiro) return;
    prender([foto], true);
    var pronta = await reduzir(ficheiro);
    // A fotografia não é uma mensagem na base (KAM-243): esta linha é só da página.
    var linha = falar('dono', 'Enviou uma fotografia.', Date.now());
    if (!(await enviar('/painel/foto', pronta.type, pronta, 'foto'))) linha.remove();
    foto.value = '';
    prender([foto], false);
  });

  document.addEventListener('visibilitychange', function () { if (!document.hidden) ler(); });
  ler();
})();`;

const ESTILO = `
#conversa{list-style:none;padding:0;margin:12px 0}
.fala{border-radius:8px;padding:8px 12px;margin:8px 0;max-width:85%;background:#f2f2f2;overflow-wrap:anywhere}
.fala.dono{margin-left:auto;background:#e3f7ec}
.fala p{white-space:pre-wrap;margin:4px 0}
.opcoes{display:flex;flex-direction:column;gap:8px;margin-top:8px}
.opcoes button{min-height:44px}
#escrever textarea{width:100%;box-sizing:border-box}
#saida{min-height:1.5em}`;

export function paginaDoAssistente(n: string, comFoto: boolean): string {
  const foto = comFoto
    ? `<p class="cartao"><label>Fotografia de um produto, para o pôr à venda
<input id="foto" type="file" accept="image/jpeg,image/png"></label></p>`
    : "";
  return moldura(
    n,
    "Assistente",
    `<style nonce="${escapar(n)}">${ESTILO}</style>
<p>Pergunte pelas vendas, ou envie a fotografia de um produto para o pôr à venda. Para confirmar, carregue no botão da resposta: escrever «sim» não confirma.</p>
<ul id="conversa" aria-live="polite"></ul>
<p id="saida" role="status"></p>
<form id="escrever"><label>Mensagem <textarea name="texto" rows="2" maxlength="${MAXIMO_DA_MENSAGEM}" required></textarea></label>
<button type="submit">Enviar</button></form>
${foto}`,
    `<script nonce="${escapar(n)}">${GUIAO_DO_ASSISTENTE}</script>`,
  );
}

export function rotasDoAssistente(app: Hono, { opcoes, log, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  const v = opcoes.assistente === true ? opcoes.conversa : undefined;

  app.get("/painel/assistente", async (c) => {
    metricas.pedido("assistente");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("assistente", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (v === undefined) {
      falhou("assistente", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    return html(paginaDoAssistente(n, opcoes.foto !== undefined), 200, n, sessao.renovar);
  });

  app.post("/painel/conversa/botao", async (c) => {
    metricas.pedido("conversa_botao");
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("conversa_botao", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    if (v === undefined) {
      falhou("conversa_botao", "nao_encontrado");
      return json({ erro: "nao_encontrado" }, 404, sessao.renovar);
    }
    // **Só JSON**, pela razão do `PATCH`: um `<form>` de outra origem não manda `application/json`.
    const corpo = await corpoDaReentrada(c);
    if (corpo === null) {
      falhou("conversa_botao", "invalido");
      return json({ erro: "corpo" }, 400, sessao.renovar);
    }
    const r = await v.conversa.carregar(sessao.s.tenantId, corpo["resposta"], corpo["botao"]);
    if (r.carregado) {
      log?.info({ outcome: "painel_botao_carregado" });
      return json({ ok: true }, 200, sessao.renovar);
    }
    switch (r.motivo) {
      case "campo":
        falhou("conversa_botao", "invalido");
        return json({ erro: "campo" }, 400, sessao.renovar);
      case "nao_encontrado":
        falhou("conversa_botao", "nao_encontrado");
        return json({ erro: "nao_encontrado" }, 404, sessao.renovar);
      case "agr":
        falhou("conversa_botao", "indisponivel");
        return json({ erro: "agr" }, 502, sessao.renovar);
      default:
        falhou("conversa_botao", "conflito");
        return json({ erro: r.motivo }, r.motivo === "ocupado" ? 429 : 409, sessao.renovar);
    }
  });
}
