# Fluxo completo de vendas pelo WhatsApp — Loja com grande volume de stock (Angola)

| Campo | Valor |
|---|---|
| Produto | KAMBÁ (nome de trabalho) — plataforma WhatsApp-native de comércio conversacional para Angola |
| Documento | Produto — Fluxo de vendas pelo WhatsApp (documento-fonte, colado pelo fundador) |
| Versão | 1.0 |
| Data | Dezembro de 2026 |
| Classificação | Documento de Referência — Interno |
| Origem | Texto colado pelo fundador na sessão de 2026-12-22, guardado **sem as imagens**; o texto é o do fundador, com a forma arrumada em títulos, listas e tabelas e os exemplos condensados numa linha e marcados como ilustrativos |
| Estado | **Fonte de requisitos**, não especificação ratificada. A análise requisito a requisito está em [`../analises/ANALISE-56-fluxo-de-vendas-vendedor.md`](../analises/ANALISE-56-fluxo-de-vendas-vendedor.md) |

> **Como ler.** Este ficheiro é a fonte versionada que a ANALISE-56 numera em
> requisitos `R-NNN`. Os valores que o texto dá como exemplo (preços, «8
> unidades», «5.000 Kz», «30 minutos», «ENC-2026-000125») são **ilustrativos**
> do original, não parâmetros do produto. Uma alteração ao texto acrescenta
> linha ao controlo de versões e obriga a refazer a matriz da análise para as
> secções tocadas.

---

Para uma loja com milhares de produtos, vender pelo WhatsApp exige mais do que um chatbot que apresenta produtos e recebe encomendas. É necessário criar um pequeno sistema comercial capaz de consultar o stock, localizar produtos, gerir encomendas, acompanhar pagamentos e controlar a entrega.

A minha recomendação é desenvolver um assistente de vendas integrado com o sistema de gestão de stock, em vez de criar um fluxo baseado num catálogo estático.

O cliente deve conseguir entrar em contacto, procurar produtos, comparar opções, adicionar vários artigos ao carrinho, confirmar a encomenda, pagar e receber a confirmação, sem precisar de falar com um operador em todas as etapas.

O fluxo deve considerar a realidade angolana, nomeadamente:

- Pagamentos por Multicaixa Express e transferência bancária.
- Possibilidade de pagamento em numerário, quando a operação da loja permitir.
- Entregas ao domicílio e levantamento na loja.
- Clientes que preferem enviar mensagens de voz.
- Clientes que não conhecem a referência exacta do produto.
- Disponibilidade de stock em diferentes lojas ou armazéns.
- Necessidade de intervenção humana em situações excepcionais.

## 1. Visão geral do fluxo comercial — Jornada completa do cliente

| Etapa | Nome | Conteúdo |
|---|---|---|
| 1 | Entrada no WhatsApp | Saudação, identificação da intenção e encaminhamento. |
| 2 | Pesquisa de produtos | Pesquisa por nome, categoria, marca, referência, características ou descrição. |
| 3 | Apresentação dos resultados | Produtos disponíveis, imagens, preços, variantes e stock. |
| 4 | Selecção dos produtos | Escolha de variantes, quantidades e adição ao carrinho. |
| 5 | Gestão do carrinho | Revisão, alteração de quantidades, remoção e continuação das compras. |
| 6 | Identificação do cliente | Nome, contacto e dados necessários para a operação. |
| 7 | Entrega ou levantamento | Escolha da modalidade, localização e cálculo dos custos. |
| 8 | Resumo e confirmação da encomenda | Validação dos produtos, valores, stock e condições. |
| 9 | Pagamento | Multicaixa Express, transferência bancária ou numerário, conforme as opções disponíveis. |
| 10 | Confirmação do pagamento | Verificação da transacção e actualização automática da encomenda. |
| 11 | Conclusão da venda | Emissão de comprovativo, preparação e encaminhamento para entrega ou levantamento. |

O fluxo não deve ser totalmente linear. O cliente pode voltar à pesquisa, adicionar mais produtos, alterar quantidades ou solicitar assistência em qualquer momento, sem perder o trabalho já realizado.

## 2. Estrutura detalhada das etapas

### Etapa 01 — Entrada e recepção do cliente

Objectivo: perceber o que o cliente pretende fazer.

Mensagem inicial:

> «Olá! Seja bem-vindo à nossa loja. Estamos aqui para ajudar a encontrar o que procura. O que gostaria de fazer?
> 1. Comprar produtos
> 2. Procurar um produto específico
> 3. Consultar uma encomenda
> 4. Falar com um assistente
> 5. Informações sobre a loja»

Regras:

- Identificar clientes recorrentes pelo número de telefone.
- Recuperar carrinhos e encomendas pendentes, quando existirem.
- Não obrigar o cliente a percorrer menus para procurar produtos.
- Aceitar texto livre, áudio e imagens quando tecnicamente suportados.
- Disponibilizar atendimento humano.

### Etapa 02 — Pesquisa inteligente de produtos

Não é aconselhável apresentar milhares de produtos ao cliente. O sistema deve funcionar como um motor de pesquisa comercial.

Formas de pesquisa:

| Forma | Exemplo |
|---|---|
| Nome | Televisão Samsung |
| Categoria | Electrodomésticos |
| Marca | Samsung |
| Referência | SKU-10245 |
| Características | Televisão 55 polegadas |
| Intervalo de preço | Entre 100.000 e 200.000 Kz |
| Utilização | Computador para escritório |
| Descrição livre | Quero uma máquina para lavar roupa |

Fluxo:

> «Que produto procura? Pode indicar o nome, marca, referência ou simplesmente descrever o que precisa.»
>
> «Preciso de um televisor Samsung de 55 polegadas.»
>
> «Encontrei algumas opções que correspondem à sua pesquisa. Vou apresentar as disponíveis.»

O motor de pesquisa deve:

- Consultar a base de dados de produtos.
- Considerar sinónimos e erros ortográficos.
- Interpretar descrições em linguagem natural.
- Aplicar filtros por categoria, marca, preço e características.
- Considerar apenas produtos comercializáveis.
- Consultar stock actualizado.
- Ordenar os resultados por relevância.

Se existirem muitos resultados, apresentar páginas de 3 a 5 produtos, com opção de ver mais.

### Etapa 03 — Apresentação dos produtos

Exemplo: Televisor Samsung 55" 4K, 385.000 Kz, Referência TV-SAM-055, Disponível, Stock: 8 unidades (ilustrativo). «Qual pretende adicionar ao carrinho?»

Cada produto deve ter:

- Identificador único (SKU).
- Nome comercial.
- Fotografia.
- Descrição.
- Preço de venda.
- Características técnicas.
- Variantes (tamanho, cor, modelo, capacidade, etc.).
- Quantidade disponível.
- Localização do stock, quando aplicável.
- Condições de garantia, quando aplicáveis.

Importante: o stock apresentado na pesquisa é informativo. Deve ser novamente validado quando o cliente adiciona o produto e, sobretudo, antes de confirmar a encomenda.

### Etapa 04 — Selecção e configuração do produto

Depois de escolher um produto, o assistente deve recolher as características necessárias para identificar exactamente o artigo.

Exemplo:

> «Escolheu o Televisor Samsung 55" 4K. Pretende confirmar a compra?
> Quantidade: 1 unidade. Preço unitário 385.000 Kz. Disponível.
> O que pretende fazer?
> 1. Adicionar ao carrinho
> 2. Ver detalhes técnicos
> 3. Consultar outro produto»

Se o produto tiver variantes, a escolha é obrigatória antes de avançar (tamanho, cor, capacidade, modelo ou voltagem). O sistema deve validar se a combinação seleccionada existe e tem stock.

### Etapa 05 — Gestão do carrinho de compras

Permite comprar vários produtos numa única encomenda. O carrinho deve permanecer disponível durante toda a sessão e, idealmente, ser recuperável em futuras conversas.

Exemplo: 2 artigos, linhas «1 unidade × 385.000 Kz», subtotal 480.000 Kz.

> «O que pretende fazer?
> 1. Continuar a comprar
> 2. Alterar quantidades
> 3. Remover um produto
> 4. Finalizar compra»

Regras de negócio:

- Permitir adicionar produtos de diferentes categorias.
- Permitir quantidades diferentes por produto.
- Recalcular automaticamente os valores.
- Impedir quantidades superiores ao stock disponível.
- Validar preços actualizados.
- Manter o carrinho associado ao cliente.
- Não confundir carrinho com encomenda confirmada.
- Adicionar ao carrinho não significa reservar stock.

### Etapa 06 — Identificação do cliente

Para clientes novos:

> «Para preparar a sua encomenda, preciso de alguns dados.»
> «Como se chama?»
> «Qual é o seu contacto telefónico? Podemos utilizar este número do WhatsApp?»
> «Já é cliente da nossa loja?»

| Dado | Obrigatoriedade |
|---|---|
| Nome completo | Obrigatório |
| Telefone | Obrigatório |
| Segundo contacto | Opcional |
| NIF | Conforme necessidade fiscal |
| Email | Opcional |
| Observações | Opcional |

Não é necessário recolher todos os dados logo no início. A recolha deve acompanhar a necessidade da operação.

### Etapa 07 — Entrega ou levantamento

> «Como pretende receber a encomenda?
> 1. Entrega ao domicílio
> 2. Levantamento na loja
> 3. Levantamento num ponto de recolha (se disponível)»

Entrega ao domicílio, recolher:

- Província.
- Município.
- Distrito ou bairro.
- Rua ou referência.
- Ponto de referência.
- Contacto para entrega.

Não depender exclusivamente de códigos postais ou moradas formais; aceitar referências locais (Próximo do Banco X; Ao lado do mercado; Em frente à escola; Próximo da rotunda; Bairro e zona de referência).

Calcular o custo da entrega segundo a tabela de preços da loja e a zona de destino.

Levantamento: apresentar as lojas disponíveis, morada, horário de atendimento e disponibilidade para preparar a encomenda.

### Etapa 08 — Validação e confirmação da encomenda

Antes de solicitar o pagamento, validação final. Resumo: cliente, produtos com valores, subtotal, entrega (5.000 Kz), total a pagar, local de entrega.

> «Confirma que pretende efectuar esta encomenda?
> 1. Confirmar encomenda
> 2. Alterar dados
> 3. Voltar ao carrinho»

Ao confirmar:

1. Verificar novamente o preço.
2. Verificar a disponibilidade de todas as unidades.
3. Validar a zona de entrega.
4. Calcular o total definitivo.
5. Criar o registo da encomenda.
6. Gerar um código único (sugestão ENC-2026-000125).
7. Reservar temporariamente o stock, conforme as regras da loja.

A reserva deve ter um prazo configurável (por exemplo 30 minutos para pagamento electrónico), com libertação automática quando expirar.

## 3. Etapa 09 — Processamento do pagamento

Modalidades conforme os meios suportados pela loja:

| Modalidade | Descrição |
|---|---|
| Multicaixa Express | Pagamento electrónico, mediante integração disponível |
| Transferência bancária | Para a conta da loja |
| Pagamento em numerário | Na loja ou na entrega, quando permitido |

### 9.1 Multicaixa Express

Integração com um prestador de serviços de pagamento que permita iniciar a transacção e receber a confirmação electrónica.

Fluxo:

1. O cliente selecciona Multicaixa Express.
2. O sistema cria uma intenção de pagamento.
3. O prestador disponibiliza o mecanismo de pagamento.
4. O cliente autoriza a operação no canal indicado.
5. O sistema recebe a confirmação da transacção.
6. A encomenda passa automaticamente para paga.

Mensagem:

> «A sua encomenda ENC-… está pronta para pagamento. Valor… Seleccionou Multicaixa Express. Siga as instruções… Após a confirmação bancária, receberá automaticamente a confirmação da encomenda.»

Não se deve afirmar que o pagamento foi realizado apenas porque o cliente diz que confirmou a operação.

### 9.2 Transferência bancária

Mensagem com Banco, Titular, IBAN, Valor, Referência (código da encomenda):

> «Depois da transferência, envie o comprovativo nesta conversa.»

Processo:

1. Cliente efectua a transferência.
2. Envia o comprovativo.
3. Sistema associa o comprovativo à encomenda.
4. Encomenda fica em estado «Pagamento em verificação».
5. Operador ou integração bancária valida a entrada efectiva dos fundos.
6. Sistema actualiza a encomenda para «Paga».

Regra essencial: um comprovativo enviado pelo WhatsApp não constitui confirmação de pagamento; é necessário validar a entrada efectiva do dinheiro na conta.

### 9.3 Numerário

- Pagamento na loja (encomenda reservada até ao levantamento).
- Pagamento na entrega (ao estafeta, se a política da loja permitir).

O estafeta ou operador deve confirmar o recebimento. O sistema só deve considerar a venda paga depois dessa confirmação.

## 4. Etapa 10 — Confirmação do pagamento

Confirmação baseada em evidência fiável:

| Método | Evidência |
|---|---|
| Multicaixa Express | Resposta confirmada do prestador |
| Transferência | Crédito efectivamente recebido ou validado pelo banco |
| Numerário na loja | Registo de recebimento |
| Numerário na entrega | Confirmação do agente de entrega |

Estados:

| Estado do pagamento |
|---|
| Pendente de pagamento |
| Pagamento em processamento |
| Pagamento em verificação |
| Pagamento confirmado |
| Pagamento recusado |
| Pagamento expirado |
| Pagamento parcialmente recebido |
| Pagamento reembolsado |

Mensagem depois da confirmação:

> «Pagamento confirmado! A sua encomenda foi paga com sucesso. Encomenda… Valor recebido… Estado: Pagamento confirmado. A nossa equipa vai agora preparar os seus produtos. Obrigado pela preferência!»

## 5. Etapa 11 — Preparação e conclusão da venda

O pagamento confirmado deve desencadear automaticamente o processo interno de preparação.

Ciclo:

1. Pagamento confirmado.
2. Separação dos produtos (armazém recebe a lista de artigos e quantidades).
3. Conferência (artigos, quantidades, variantes, estado físico).
4. Preparação (embalagem, identificação, documentação).
5. Expedição ou disponibilização.
6. Entrega ao cliente (registo da recepção e conclusão).

Mensagem:

> «A sua encomenda … está a ser preparada. Assim que estiver pronta para entrega, enviaremos uma actualização. Pode consultar o estado da encomenda através desta conversa.»

Estados operacionais:

| Estado | Significado |
|---|---|
| Confirmada | Encomenda criada |
| Paga | Pagamento validado |
| Em preparação | — |
| Em conferência | — |
| Pronta para levantamento | — |
| Em trânsito | — |
| Entregue | — |
| Cancelada | — |

## 6. Tratamento de situações excepcionais

| Situação | Tratamento |
|---|---|
| Produto sem stock | Sugerir alternativas disponíveis |
| Quantidade insuficiente | Informar a quantidade disponível |
| Produto não encontrado | Sugerir categorias ou encaminhar para operador |
| Preço alterado | Solicitar nova aceitação |
| Carrinho abandonado | Enviar lembrete, respeitando as regras de comunicação |
| Pagamento não confirmado | Manter pendente e permitir nova tentativa |
| Transferência não identificada | Reconciliação financeira |
| Pagamento duplicado | Reembolso ou regularização |
| Reserva expirada | Libertar stock e solicitar nova validação |
| Cliente quer cancelar | Verificar o estado e aplicar a política de cancelamento |
| Produto indisponível após pagamento | Bloquear expedição e iniciar resolução com o cliente |
| Falha na entrega | Reagendar ou encaminhar para atendimento |

O cliente nunca deve ter de recomeçar uma compra por causa de uma falha numa etapa posterior.

## 7. Arquitectura funcional recomendada

Separar o assistente WhatsApp dos sistemas das operações comerciais:

WhatsApp Business Platform → Orquestrador de conversação (sessão, contexto, estados, encaminhamento) → Motor de vendas (pesquisa, carrinho, stock, encomendas, pagamentos, entregas) → Sistemas externos (ERP/gestão comercial, base de stock e armazéns, bancos/PSP, logística).

| Componente | Responsabilidade |
|---|---|
| Catálogo central | Produtos, categorias, preços, variantes |
| Motor de pesquisa | Pesquisa |
| Motor de stock | Consultar e reservar |
| Motor de vendas | Carrinho, encomendas |
| Motor de pagamentos | Criar e validar |
| Gestão de clientes | Histórico, identificação |
| Gestão logística | Entregas, levantamentos |
| Backoffice | Operação e supervisão humana |
| Analytics | Conversão, vendas, desempenho |

## 8. Como gerir um stock muito grande

Não colocar o catálogo no contexto do modelo. Catálogo numa base própria com pesquisa optimizada. A IA interpreta a intenção e transforma-a numa pesquisa estruturada (ex.: `{"category":"frigorificos","brand":"Samsung","max_price":500000,"currency":"AOA","availability":"in_stock"}`). O motor devolve só os relevantes; a IA apresenta e ajuda a escolher. A IA interpreta e conversa; o sistema comercial executa as operações e garante a consistência.

Também:

- Pesquisa por SKU e código de barras.
- Pesquisa semântica para descrições livres.
- Índice actualizado sempre que um produto ou preço muda.
- Stock por armazém ou filial.
- Reserva de stock transaccional.
- Controlo de concorrência (não vender a última unidade a dois clientes).
- Registo de todas as alterações de preço e stock.

## 9. Gestão dos estados da conversa

Estados explícitos:

| Código | Estado |
|---|---|
| S01 | Atendimento inicial |
| S02 | Identificação da intenção |
| S03 | Pesquisa de produtos |
| S04 | Apresentação de resultados |
| S05 | Selecção de produto |
| S06 | Configuração de produto |
| S07 | Carrinho |
| S08 | Identificação do cliente |
| S09 | Escolha da entrega |
| S10 | Revisão da encomenda |
| S11 | Confirmação da encomenda |
| S12 | Selecção do pagamento |
| S13 | Pagamento pendente |
| S14 | Pagamento em verificação |
| S15 | Pagamento confirmado |
| S16 | Preparação da encomenda |
| S17 | Expedição / levantamento |
| S18 | Venda concluída |
| S19 | Cancelamento |
| S20 | Atendimento humano |

O estado da conversa deve ser separado do estado da encomenda e do estado do pagamento; não confundir as três máquinas de estados.

## 10. Backoffice de gestão de vendas

Painel: encomendas hoje, pagamentos pendentes, vendas confirmadas, em preparação; fila operacional (encomenda, estado, valor).

Deve permitir:

- Consultar todas as encomendas.
- Acompanhar pagamentos.
- Validar transferências.
- Gerir reservas.
- Corrigir encomendas com autorização.
- Acompanhar stock.
- Gerir entregas.
- Assumir conversas do WhatsApp.
- Consultar o histórico completo do cliente.
- Identificar vendas perdidas e carrinhos abandonados.

## 11. Indicadores de desempenho

| Indicador |
|---|
| Conversas iniciadas |
| Pesquisas realizadas |
| Produtos consultados |
| Produtos adicionados |
| Carrinhos criados |
| Encomendas confirmadas |
| Pagamentos concluídos |
| Encomendas canceladas |
| Valor médio da encomenda |
| Tempo até ao pagamento |
| Taxa de abandono |
| Produtos mais procurados |

Particularmente importante: conversão entre encomenda confirmada e pagamento recebido.

## 12. Estratégia de implementação

| Bloco | Nome | Conteúdo |
|---|---|---|
| 1 | Catálogo e pesquisa | Importação do stock existente; categorias e referências; motor de pesquisa; apresentação; disponibilidade |
| 2 | Processo comercial | Carrinho; identificação de clientes; encomendas; reserva de stock; entrega e levantamento |
| 3 | Pagamentos | Multicaixa Express; transferência; validação; reconciliação financeira; confirmação automática |
| 4 | Operação e inteligência | Backoffice; atendimento humano; gestão logística; indicadores; recuperação de carrinhos; recomendações de produtos |

## 13. Decisões a fechar

1. Gestão do stock: ERP, sistema de facturação ou Excel?
2. Modelo de venda: várias categorias ou uma específica?
3. Automatização: chatbot autónomo com operador só para excepções, ou etapas sempre aprovadas por um funcionário?

Recomendação: começar pelo motor de catálogo, pesquisa e stock.

---

## Tabela de aprovação

| Papel | Nome | Assinatura | Data |
|---|---|---|---|
| Fundador (autor do texto) |  |  |  |
| Responsável de Produto |  |  |  |

---

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Guardado no repositório a partir do texto colado pelo fundador a 2026-12-22, sem as imagens, como fonte versionada da ANALISE-56 (KAM-382). | Equipa KAMBÁ (redigido por agente) |
