---
ticket: KAM-356
data: 2026-12-22
aprovacao: fundador, 2026-12-22 (medição no k3s autorizada; flag ligada só em staging, #514; seis películas na loja de ensaio, #516)
---

KAM-356 fechado. O bloco regista as duas medições da latência no k3s: com 1 CPU, fora do alvo (p95 412/436 ms); com 2 a 3 CPU, dentro (p95 232/247 ms); 0 repetições entre páginas nas duas. Regista também a *golden* do critério 5, que é a bateria `TestPaginacaoVerMais` do grafo compilado (precedente do KAM-357), e a verificação em `staging` da release `c00349bd`: «tem película?» devolve cinco ofertas e a linha «Ver mais». Os critérios e a DoD ficam marcados. `prod` espera pela decisão do fundador.
