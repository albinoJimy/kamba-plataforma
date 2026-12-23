---
ticket: KAM-356
data: 2026-12-22
autor: Equipa KAMBÁ (redigido por agente)
---

KAM-356: o *dataset* `golden/vendedor/v1` ganha seis conversas com a paginação ligada (`ven-ppe-013` a `ven-ppe-017` e `ven-cmp-013`), e o critério 5 passa a nomeá-las. Um caso do *golden* pode declarar `flags` (`jornada`, `paginacao`) e o que cada turno oferece (`oferece`); um caso sem elas corre o grafo por omissão, como antes. O prazo do «Ver mais» não se mede aqui, e sim no `test_ver_mais_fora_do_prazo_expira`. O bloco regista também o teste do fundador no WhatsApp a 2026-12-23: a primeira página, o toque em «Ver mais» e a segunda chegaram ao telefone. As contagens e as caixas não mudam.
