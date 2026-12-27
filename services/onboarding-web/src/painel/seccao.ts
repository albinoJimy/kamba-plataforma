/**
 * O guião de uma secção da página do produto que se grava à parte, como a ficha (KAM-388) e o
 * stock por ponto (KAM-391). O formulário tem a classe `nome`, o `data-sku` e o `data-versao`, e
 * grava em `POST /painel/produtos/:id/<nome>`.
 */

/**
 * `corpo` são as linhas do objecto que se envia, com `e` os campos e `ev` o evento. A chave é uma
 * por conteúdo, como no `guiaoDaLista`. Recarrega no fim: a versão é a do produto, e o formulário
 * do preço também a leva.
 */
export function guiaoDaSeccao(nome: string, corpo: readonly string[]): string {
  return [
    "document.querySelectorAll('form." + nome + "').forEach(function (f) {",
    "  var saida = f.querySelector('.saida');",
    "  var botao = f.querySelector('button[type=submit]');",
    "  var ultimo = '', chave = '';",
    "  f.addEventListener('submit', async function (ev) {",
    "    ev.preventDefault();",
    "    var e = f.elements;",
    "    var corpo = JSON.stringify({ versao: f.dataset.versao,",
    ...corpo.map((linha) => "      " + linha),
    "    });",
    "    if (corpo !== ultimo) { ultimo = corpo; chave = crypto.randomUUID(); }",
    "    botao.disabled = true;",
    "    saida.textContent = 'A gravar...';",
    "    try {",
    "      var r = await fetch('/painel/produtos/' + encodeURIComponent(f.dataset.sku) + '/" + nome + "', {",
    "        method: 'POST', credentials: 'same-origin',",
    "        headers: { 'content-type': 'application/json', 'idempotency-key': chave }, body: corpo });",
    "      if (r.ok) { window.location.reload(); return; }",
    "      var j = await r.json().catch(function () { return {}; });",
    "      saida.textContent = j.texto || 'Não foi possível gravar.';",
    "    } catch (x) {",
    "      saida.textContent = 'Sem ligação. Tente outra vez.';",
    "    } finally { botao.disabled = false; }",
    "  });",
    "});",
  ].join("\n");
}
