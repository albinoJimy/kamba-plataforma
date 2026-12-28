/**
 * Gerado por `python -m contract_diff gerar`. Nao editar a mao.
 *
 * Os tipos dos payloads dos contratos de `contratos/eventos/`, e o catalogo
 * que o `validarPayload` le em execucao. Os dois sao precisos: um `as` nao
 * verifica nada em execucao, e um nome mal escrito nao da erro de compilacao
 * nenhum a quem le de um catalogo.
 *
 * O gate 7 (`make ci-7`) falha se este ficheiro estiver desactualizado.
 */

/** Payload de `agent.replied` v1. */
export interface PayloadAgentReplied {
  readonly reply_id: string;
  readonly thread_id: string;
  readonly conversation_id: string;
  readonly contact_id: string;
  readonly canal: "whatsapp" | "painel";
}

/** Payload de `agent.replied` v2. */
export interface PayloadAgentRepliedV2 {
  readonly reply_id: string;
  readonly thread_id: string;
  readonly conversation_id: string;
  readonly contact_id: string;
  readonly canal: "whatsapp" | "painel";
}

/** Payload de `billing.cycle_paid` v1. */
export interface PayloadBillingCyclePaid {
  readonly billing_cycle_id: string;
  readonly subscription_id: string;
  readonly charge_id: string;
  readonly periodo_inicio: string;
  readonly periodo_fim: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
}

/** Payload de `billing.cycle_paid` v2. */
export interface PayloadBillingCyclePaidV2 {
  readonly billing_cycle_id: string;
  readonly subscription_id: string;
  readonly charge_id: string;
  readonly periodo_inicio: string;
  readonly periodo_fim: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
}

/** Payload de `booking.cancelled` v1. */
export interface PayloadBookingCancelled {
  readonly booking_id: string;
  readonly motivo: string;
}

/** Payload de `booking.cancelled` v2. */
export interface PayloadBookingCancelledV2 {
  readonly booking_id: string;
  readonly motivo: string;
}

/** Payload de `booking.created` v1. */
export interface PayloadBookingCreated {
  readonly booking_id: string;
  readonly contact_id: string;
  readonly service_id: string;
  readonly resource_id?: string;
  readonly inicio_at: string;
  readonly fim_at: string;
}

/** Payload de `booking.created` v2. */
export interface PayloadBookingCreatedV2 {
  readonly booking_id: string;
  readonly contact_id: string;
  readonly service_id: string;
  readonly resource_id?: string;
  readonly inicio_at: string;
  readonly fim_at: string;
}

/** Payload de `booking.reminder_due` v1. */
export interface PayloadBookingReminderDue {
  readonly booking_id: string;
  readonly inicio_at: string;
}

/** Payload de `booking.reminder_due` v2. */
export interface PayloadBookingReminderDueV2 {
  readonly booking_id: string;
  readonly inicio_at: string;
}

/** Payload de `catalog.name_reviewed` v1. */
export interface PayloadCatalogNameReviewed {
  readonly sku: string;
  readonly decisao: "permitida" | "bloqueada";
}

/** Payload de `catalog.name_reviewed` v2. */
export interface PayloadCatalogNameReviewedV2 {
  readonly sku: string;
  readonly decisao: "permitida" | "bloqueada";
}

/** Payload de `catalog.price_changed` v1. */
export interface PayloadCatalogPriceChanged {
  readonly sku: string;
  readonly preco_tipo: "fixo" | "a_partir_de" | "sob_consulta";
  readonly preco_minor?: number | null;
  readonly currency: "AOA";
}

/** Payload de `catalog.price_changed` v2. */
export interface PayloadCatalogPriceChangedV2 {
  readonly sku: string;
  readonly preco_tipo: "fixo" | "a_partir_de" | "sob_consulta";
  readonly preco_minor?: number | null;
  readonly currency: "AOA";
}

/** Payload de `catalog.product_changed` v1. */
export interface PayloadCatalogProductChanged {
  readonly sku: string;
  readonly estado: "rascunho" | "publicado" | "pausado" | "arquivado";
}

/** Payload de `catalog.product_changed` v2. */
export interface PayloadCatalogProductChangedV2 {
  readonly sku: string;
  readonly estado: "rascunho" | "publicado" | "pausado" | "arquivado";
}

/** Payload de `channel.inactivity_warning` v1. */
export interface PayloadChannelInactivityWarning {
  readonly phone_number_id: string;
}

/** Payload de `channel.inactivity_warning` v2. */
export interface PayloadChannelInactivityWarningV2 {
  readonly phone_number_id: string;
}

/** Payload de `channel.updated` v1. */
export interface PayloadChannelUpdated {
  readonly phone_number_id: string;
  readonly motivo: string;
}

/** Payload de `channel.updated` v2. */
export interface PayloadChannelUpdatedV2 {
  readonly phone_number_id: string;
  readonly motivo: string;
}

/** Payload de `consent.recorded` v1. */
export interface PayloadConsentRecorded {
  readonly contact_id: string;
  readonly finalidade: "transacao" | "atendimento" | "marketing" | "analytics_agregado" | "melhoria_servico" | "sugestoes_patrocinadas" | "partilha_loja" | "partilha_parceiros";
  readonly origem: string;
}

/** Payload de `consent.recorded` v2. */
export interface PayloadConsentRecordedV2 {
  readonly contact_id: string;
  readonly finalidade: "transacao" | "atendimento" | "marketing" | "analytics_agregado" | "melhoria_servico" | "sugestoes_patrocinadas" | "partilha_loja" | "partilha_parceiros" | "partilha_estafeta" | "notificacao_dono";
  readonly origem: string;
}

/** Payload de `consent.withdrawn` v1. */
export interface PayloadConsentWithdrawn {
  readonly contact_id: string;
  readonly finalidade: "transacao" | "atendimento" | "marketing" | "analytics_agregado" | "melhoria_servico" | "sugestoes_patrocinadas" | "partilha_loja" | "partilha_parceiros";
}

/** Payload de `consent.withdrawn` v2. */
export interface PayloadConsentWithdrawnV2 {
  readonly contact_id: string;
  readonly finalidade: "transacao" | "atendimento" | "marketing" | "analytics_agregado" | "melhoria_servico" | "sugestoes_patrocinadas" | "partilha_loja" | "partilha_parceiros" | "partilha_estafeta" | "notificacao_dono";
}

/** Payload de `contact.merged` v1. */
export interface PayloadContactMerged {
  readonly contact_id: string;
  readonly merged_into: string;
}

/** Payload de `contact.merged` v2. */
export interface PayloadContactMergedV2 {
  readonly contact_id: string;
  readonly merged_into: string;
}

/** Payload de `content.approved` v1. */
export interface PayloadContentApproved {
  readonly content_item_id: string;
  readonly versao: number;
}

/** Payload de `content.approved` v2. */
export interface PayloadContentApprovedV2 {
  readonly content_item_id: string;
  readonly versao: number;
}

/** Payload de `conversation.handoff_blocked` v1. */
export interface PayloadConversationHandoffBlocked {
  readonly conversation_id: string;
}

/** Payload de `conversation.handoff_blocked` v2. */
export interface PayloadConversationHandoffBlockedV2 {
  readonly conversation_id: string;
}

/** Payload de `conversation.mode_changed` v1. */
export interface PayloadConversationModeChanged {
  readonly thread_id: string;
  readonly channel_mode: "ai" | "humano" | "desligado";
}

/** Payload de `conversation.mode_changed` v2. */
export interface PayloadConversationModeChangedV2 {
  readonly thread_id: string;
  readonly channel_mode: "ai" | "humano" | "desligado";
}

/** Payload de `conversation.mode_changed` v3. */
export interface PayloadConversationModeChangedV3 {
  readonly thread_id: string;
  readonly modo: "bot" | "dono" | "humano" | "pausada";
}

/** Payload de `conversation.notice_held` v1. */
export interface PayloadConversationNoticeHeld {
  readonly thread_id: string;
  readonly conversation_id: string;
  readonly contact_id: string;
}

/** Payload de `conversation.notice_held` v2. */
export interface PayloadConversationNoticeHeldV2 {
  readonly thread_id: string;
  readonly conversation_id: string;
  readonly contact_id: string;
}

/** Payload de `conversation.order_uncertain` v1. */
export interface PayloadConversationOrderUncertain {
  readonly thread_id: string;
  readonly conversation_id: string;
  readonly contact_id: string;
  readonly tentativa_id: string;
  readonly draft_id: string;
  readonly draft_version: number;
  readonly cart_id: string;
}

/** Payload de `conversation.order_uncertain` v2. */
export interface PayloadConversationOrderUncertainV2 {
  readonly thread_id: string;
  readonly conversation_id: string;
  readonly contact_id: string;
  readonly tentativa_id: string;
  readonly draft_id: string;
  readonly draft_version: number;
  readonly cart_id: string;
}

/** Payload de `order.cancelled` v1. */
export interface PayloadOrderCancelled {
  readonly order_id: string;
  readonly motivo: string;
}

/** Payload de `order.cancelled` v2. */
export interface PayloadOrderCancelledV2 {
  readonly order_id: string;
  readonly motivo: string;
}

/** Payload de `order.created` v1. */
export interface PayloadOrderCreated {
  readonly order_id: string;
  readonly contact_id: string;
  readonly numero_publico: string;
  readonly origem: "pme" | "plataforma";
  readonly total_minor: number;
  readonly currency: "AOA";
  readonly entrega_modo: "levantamento" | "entrega";
  readonly expira_at?: string;
  readonly linhas: readonly {
    readonly sku: string;
    readonly qty: number;
    readonly preco_minor: number;
  }[];
}

/** Payload de `order.created` v2. */
export interface PayloadOrderCreatedV2 {
  readonly order_id: string;
  readonly contact_id: string;
  readonly numero_publico: string;
  readonly origem: "pme" | "plataforma";
  readonly total_minor: number;
  readonly currency: "AOA";
  readonly entrega_modo: "levantamento" | "entrega";
  readonly expira_at?: string;
  readonly linhas: readonly {
    readonly sku: string;
    readonly qty: number;
    readonly preco_minor: number;
  }[];
}

/** Payload de `order.delivered` v1. */
export interface PayloadOrderDelivered {
  readonly order_id: string;
  readonly entrega_confirmada_por: "cliente" | "dono" | "estafeta";
}

/** Payload de `order.delivered` v2. */
export interface PayloadOrderDeliveredV2 {
  readonly order_id: string;
  readonly entrega_confirmada_por: "cliente" | "dono" | "estafeta";
}

/** Payload de `order.delivery_changed` v1. */
export interface PayloadOrderDeliveryChanged {
  readonly order_id: string;
  readonly entrega: "em_transito" | "falhada" | "entregue";
  readonly entrega_version: number;
}

/** Payload de `order.delivery_changed` v2. */
export interface PayloadOrderDeliveryChangedV2 {
  readonly order_id: string;
  readonly entrega: "em_transito" | "falhada" | "entregue";
  readonly entrega_version: number;
}

/** Payload de `order.exception` v1. */
export interface PayloadOrderException {
  readonly order_id: string;
  readonly excepcao: "pagamento_tardio_sem_stock" | "pagamento_duplicado" | "valor_divergente" | "pagamento_apos_cancelamento";
  readonly evento_pagamento_id: string;
}

/** Payload de `order.exception` v2. */
export interface PayloadOrderExceptionV2 {
  readonly order_id: string;
  readonly excepcao: "pagamento_tardio_sem_stock" | "pagamento_duplicado" | "valor_divergente" | "pagamento_apos_cancelamento";
  readonly evento_pagamento_id: string;
}

/** Payload de `order.exception` v3. */
export interface PayloadOrderExceptionV3 {
  readonly order_id: string;
  readonly excepcao: "pagamento_tardio_sem_stock" | "pagamento_duplicado" | "valor_divergente" | "pagamento_apos_cancelamento" | "artigo_em_falta";
  readonly evento_pagamento_id?: string;
  readonly falta_id?: string;
}

/** Payload de `order.exception` v4. */
export interface PayloadOrderExceptionV4 {
  readonly order_id: string;
  readonly excepcao: "pagamento_tardio_sem_stock" | "pagamento_duplicado" | "valor_divergente" | "pagamento_apos_cancelamento" | "artigo_em_falta" | "cancelamento_pedido" | "cancelamento_pela_regra" | "cancelamento_aceite" | "cancelamento_recusado";
  readonly evento_pagamento_id?: string;
  readonly falta_id?: string;
  readonly cancelamento_id?: string;
}

/** Payload de `order.exception` v5. */
export interface PayloadOrderExceptionV5 {
  readonly order_id: string;
  readonly excepcao: "pagamento_tardio_sem_stock" | "pagamento_duplicado" | "valor_divergente" | "pagamento_apos_cancelamento" | "artigo_em_falta" | "cancelamento_pedido" | "cancelamento_pela_regra" | "cancelamento_aceite" | "cancelamento_recusado" | "correccao_proposta" | "prazo_prolongado";
  readonly evento_pagamento_id?: string;
  readonly falta_id?: string;
  readonly cancelamento_id?: string;
  readonly correccao_id?: string;
}

/** Payload de `order.expired` v1. */
export interface PayloadOrderExpired {
  readonly order_id: string;
  readonly expira_at: string;
}

/** Payload de `order.expired` v2. */
export interface PayloadOrderExpiredV2 {
  readonly order_id: string;
  readonly expira_at: string;
}

/** Payload de `order.owner_confirmed` v1. */
export interface PayloadOrderOwnerConfirmed {
  readonly order_id: string;
}

/** Payload de `order.owner_confirmed` v2. */
export interface PayloadOrderOwnerConfirmedV2 {
  readonly order_id: string;
}

/** Payload de `order.paid` v1. */
export interface PayloadOrderPaid {
  readonly order_id: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly paga_via: "provider_autenticado" | "manual_auditado" | "cod_manual";
}

/** Payload de `order.paid` v2. */
export interface PayloadOrderPaidV2 {
  readonly order_id: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly paga_via: "provider_autenticado" | "manual_auditado" | "cod_manual";
}

/** Payload de `order.payment_method_changed` v1. */
export interface PayloadOrderPaymentMethodChanged {
  readonly order_id: string;
  readonly meio: "transferencia" | "multicaixa_express" | "numerario_loja" | "numerario_entrega";
}

/** Payload de `order.payment_method_changed` v2. */
export interface PayloadOrderPaymentMethodChangedV2 {
  readonly order_id: string;
  readonly meio: "transferencia" | "multicaixa_express" | "numerario_loja" | "numerario_entrega";
}

/** Payload de `order.preparation_changed` v1. */
export interface PayloadOrderPreparationChanged {
  readonly order_id: string;
  readonly preparacao: "em_preparacao" | "em_conferencia" | "pronta";
  readonly causa: "pagamento" | "loja";
}

/** Payload de `order.preparation_changed` v2. */
export interface PayloadOrderPreparationChangedV2 {
  readonly order_id: string;
  readonly preparacao: "em_preparacao" | "em_conferencia" | "pronta";
  readonly causa: "pagamento" | "loja";
}

/** Payload de `order.refund_requested` v1. */
export interface PayloadOrderRefundRequested {
  readonly order_id: string;
  readonly motivo: "pagamento_apos_cancelamento" | "pagamento_duplicado" | "disputa" | "entrega_falhada";
  readonly valor_minor: number;
  readonly currency: "AOA";
}

/** Payload de `order.refund_requested` v2. */
export interface PayloadOrderRefundRequestedV2 {
  readonly order_id: string;
  readonly motivo: "pagamento_apos_cancelamento" | "pagamento_duplicado" | "disputa" | "entrega_falhada";
  readonly valor_minor: number;
  readonly currency: "AOA";
}

/** Payload de `order.refund_requested` v3. */
export interface PayloadOrderRefundRequestedV3 {
  readonly order_id: string;
  readonly motivo: "pagamento_apos_cancelamento" | "pagamento_duplicado" | "disputa" | "entrega_falhada" | "correccao_da_loja";
  readonly valor_minor: number;
  readonly currency: "AOA";
}

/** Payload de `order.refund_resolved` v1. */
export interface PayloadOrderRefundResolved {
  readonly order_id: string;
  readonly refund_case_id: string;
  readonly desfecho: "reembolsado" | "credito" | "engano";
}

/** Payload de `order.refund_resolved` v2. */
export interface PayloadOrderRefundResolvedV2 {
  readonly order_id: string;
  readonly refund_case_id: string;
  readonly desfecho: "reembolsado" | "credito" | "engano";
}

/** Payload de `payment.confirmed` v1. */
export interface PayloadPaymentConfirmed {
  readonly order_id: string;
  readonly provider: string;
  readonly referencia: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly autenticacao: {
    readonly authn_method: "hmac" | "consulta";
    readonly authn_ok: true;
    readonly provider_event_id?: string;
  };
}

/** Payload de `payment.confirmed` v2. */
export interface PayloadPaymentConfirmedV2 {
  readonly order_id: string;
  readonly provider: string;
  readonly referencia: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly autenticacao: {
    readonly authn_method: "hmac" | "consulta";
    readonly authn_ok: true;
    readonly provider_event_id?: string;
  };
}

/** Payload de `payment.expired` v1. */
export interface PayloadPaymentExpired {
  readonly order_id: string;
  readonly provider: string;
  readonly referencia: string;
  readonly expira_at: string;
}

/** Payload de `payment.expired` v2. */
export interface PayloadPaymentExpiredV2 {
  readonly order_id: string;
  readonly provider: string;
  readonly referencia: string;
  readonly expira_at: string;
}

/** Payload de `payment.failed` v1. */
export interface PayloadPaymentFailed {
  readonly order_id: string;
  readonly provider: string;
  readonly referencia?: string;
  readonly motivo: string;
}

/** Payload de `payment.failed` v2. */
export interface PayloadPaymentFailedV2 {
  readonly order_id: string;
  readonly provider: string;
  readonly referencia?: string;
  readonly motivo: string;
}

/** Payload de `payment.manual_confirmed` v1. */
export interface PayloadPaymentManualConfirmed {
  readonly order_id: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly autenticacao: {
    readonly authn_method: "manual";
    readonly authn_ok: true;
    readonly provider_event_id?: string;
  };
}

/** Payload de `payment.manual_confirmed` v2. */
export interface PayloadPaymentManualConfirmedV2 {
  readonly order_id: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly autenticacao: {
    readonly authn_method: "manual";
    readonly authn_ok: true;
    readonly provider_event_id?: string;
  };
}

/** Payload de `payment.not_completed` v1. */
export interface PayloadPaymentNotCompleted {
  readonly order_id: string;
  readonly desfecho: "recusado" | "parcial" | "sem_resposta";
}

/** Payload de `payment.not_completed` v2. */
export interface PayloadPaymentNotCompletedV2 {
  readonly order_id: string;
  readonly desfecho: "recusado" | "parcial" | "sem_resposta";
}

/** Payload de `payment.reference_failed` v1. */
export interface PayloadPaymentReferenceFailed {
  readonly order_id: string;
  readonly motivo: "sem_conta" | "tecto";
}

/** Payload de `payment.reference_failed` v2. */
export interface PayloadPaymentReferenceFailedV2 {
  readonly order_id: string;
  readonly motivo: "sem_conta" | "tecto";
}

/** Payload de `payment.reference_failed` v3. */
export interface PayloadPaymentReferenceFailedV3 {
  readonly order_id: string;
  readonly motivo: "sem_conta" | "tecto" | "falha_tecnica";
}

/** Payload de `payment.reference_issued` v1. */
export interface PayloadPaymentReferenceIssued {
  readonly order_id: string;
  readonly provider: string;
  readonly referencia: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly expira_at: string;
}

/** Payload de `payment.reference_issued` v2. */
export interface PayloadPaymentReferenceIssuedV2 {
  readonly order_id: string;
  readonly provider: string;
  readonly referencia: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly expira_at: string;
}

/** Payload de `privacy.erasure_applied` v1. */
export interface PayloadPrivacyErasureApplied {
  readonly contact_id: string;
}

/** Payload de `privacy.erasure_applied` v2. */
export interface PayloadPrivacyErasureAppliedV2 {
  readonly contact_id: string;
}

/** Payload de `privacy.erasure_requested` v1. */
export interface PayloadPrivacyErasureRequested {
  readonly contact_id: string;
}

/** Payload de `privacy.erasure_requested` v2. */
export interface PayloadPrivacyErasureRequestedV2 {
  readonly contact_id: string;
}

/** Payload de `query.handoff` v1. */
export interface PayloadQueryHandoff {
  readonly thread_id: string;
  readonly turn_id: string;
  readonly motivo: string;
}

/** Payload de `query.handoff` v2. */
export interface PayloadQueryHandoffV2 {
  readonly thread_id: string;
  readonly turn_id: string;
  readonly motivo: string;
}

/** Payload de `query.resolved` v1. */
export interface PayloadQueryResolved {
  readonly thread_id: string;
  readonly turn_id: string;
}

/** Payload de `query.resolved` v2. */
export interface PayloadQueryResolvedV2 {
  readonly thread_id: string;
  readonly turn_id: string;
}

/** Payload de `query.unresolved` v1. */
export interface PayloadQueryUnresolved {
  readonly thread_id: string;
  readonly turn_id: string;
}

/** Payload de `query.unresolved` v2. */
export interface PayloadQueryUnresolvedV2 {
  readonly thread_id: string;
  readonly turn_id: string;
}

/** Payload de `quote.requested` v1. */
export interface PayloadQuoteRequested {
  readonly quote_id: string;
  readonly contact_id: string;
  readonly sku: string;
  readonly quantidade?: number;
}

/** Payload de `quote.requested` v2. */
export interface PayloadQuoteRequestedV2 {
  readonly quote_id: string;
  readonly contact_id: string;
  readonly sku: string;
  readonly quantidade?: number;
}

/** Payload de `quote.sent` v1. */
export interface PayloadQuoteSent {
  readonly quote_id: string;
  readonly contact_id: string;
  readonly sku: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly validade_ate: string;
}

/** Payload de `quote.sent` v2. */
export interface PayloadQuoteSentV2 {
  readonly quote_id: string;
  readonly contact_id: string;
  readonly sku: string;
  readonly valor_minor: number;
  readonly currency: "AOA";
  readonly validade_ate: string;
}

/** Payload de `review.created` v1. */
export interface PayloadReviewCreated {
  readonly order_id: string;
  readonly review_id: string;
  readonly nota: number;
}

/** Payload de `review.created` v2. */
export interface PayloadReviewCreatedV2 {
  readonly order_id: string;
  readonly review_id: string;
  readonly nota: number;
}

/** Payload de `review.requested` v1. */
export interface PayloadReviewRequested {
  readonly order_id: string;
}

/** Payload de `review.requested` v2. */
export interface PayloadReviewRequestedV2 {
  readonly order_id: string;
}

/** Payload de `screening.violation_detected` v1. */
export interface PayloadScreeningViolationDetected {
  readonly sku: string;
  readonly regras: readonly string[];
  readonly versao_politica: string;
  readonly sha256: string;
}

/** Payload de `screening.violation_detected` v2. */
export interface PayloadScreeningViolationDetectedV2 {
  readonly sku: string;
  readonly regras: readonly string[];
  readonly versao_politica: string;
  readonly sha256: string;
}

/** Payload de `stock.adjusted` v1. */
export interface PayloadStockAdjusted {
  readonly sku: string;
  readonly qty: number;
  readonly motivo: string;
}

/** Payload de `stock.adjusted` v2. */
export interface PayloadStockAdjustedV2 {
  readonly sku: string;
  readonly qty: number;
  readonly motivo: string;
}

/** Payload de `stock.low` v1. */
export interface PayloadStockLow {
  readonly sku: string;
  readonly qty: number;
}

/** Payload de `stock.low` v2. */
export interface PayloadStockLowV2 {
  readonly sku: string;
  readonly qty: number;
}

/** Payload de `stock.released` v1. */
export interface PayloadStockReleased {
  readonly sku: string;
  readonly order_id: string;
  readonly qty: number;
  readonly motivo: string;
}

/** Payload de `stock.released` v2. */
export interface PayloadStockReleasedV2 {
  readonly sku: string;
  readonly order_id: string;
  readonly qty: number;
  readonly motivo: string;
}

/** Payload de `stock.reserved` v1. */
export interface PayloadStockReserved {
  readonly sku: string;
  readonly order_id: string;
  readonly qty: number;
  readonly expira_at: string;
}

/** Payload de `stock.reserved` v2. */
export interface PayloadStockReservedV2 {
  readonly sku: string;
  readonly order_id: string;
  readonly qty: number;
  readonly expira_at: string;
}

/** Payload de `tenant.activated` v1. */
export interface PayloadTenantActivated {
  readonly onboarding_id?: string;
  readonly plano?: string;
  readonly owner_active_seconds?: number;
  readonly intervencao_humana?: boolean;
}

/** Payload de `tenant.activated` v2. */
export interface PayloadTenantActivatedV2 {
  readonly onboarding_id?: string;
  readonly plano?: string;
  readonly owner_active_seconds?: number;
  readonly intervencao_humana?: boolean;
}

/** Payload de `tenant.approved` v1. */
export interface PayloadTenantApproved {
  readonly vertical: string;
  readonly plano: string;
  readonly onboarding_id?: string;
  readonly kyc_nivel?: "K1";
  readonly tecto_inicial_minor?: number;
  readonly intervencao_humana?: boolean;
  readonly currency?: "AOA";
}

/** Payload de `tenant.approved` v2. */
export interface PayloadTenantApprovedV2 {
  readonly vertical: string;
  readonly plano: string;
  readonly onboarding_id?: string;
  readonly kyc_nivel?: "K1";
  readonly tecto_inicial_minor?: number;
  readonly intervencao_humana?: boolean;
  readonly currency?: "AOA";
}

/** Payload de `tenant.closed` v1. */
export interface PayloadTenantClosed {
  readonly motivo: string;
}

/** Payload de `tenant.closed` v2. */
export interface PayloadTenantClosedV2 {
  readonly motivo: string;
}

/** Payload de `tenant.limitation_changed` v1. */
export interface PayloadTenantLimitationChanged {
  readonly mudanca: "avisada" | "aplicada" | "decidida" | "levantada" | "mantida";
}

/** Payload de `tenant.limitation_changed` v2. */
export interface PayloadTenantLimitationChangedV2 {
  readonly mudanca: "avisada" | "aplicada" | "decidida" | "levantada" | "mantida";
}

/** Payload de `tenant.provisioned` v1. */
export interface PayloadTenantProvisioned {
  readonly vertical: string;
  readonly onboarding_id?: string;
  readonly channel_id?: string;
  readonly channel_mode?: "coexistencia" | "cloud_only";
}

/** Payload de `tenant.provisioned` v2. */
export interface PayloadTenantProvisionedV2 {
  readonly vertical: string;
  readonly onboarding_id?: string;
  readonly channel_id?: string;
  readonly channel_mode?: "coexistencia" | "cloud_only";
}

/** Payload de `tenant.reactivated` v1. */
export interface PayloadTenantReactivated {
}

/** Payload de `tenant.reactivated` v2. */
export interface PayloadTenantReactivatedV2 {
}

/** Payload de `tenant.suspended` v1. */
export interface PayloadTenantSuspended {
  readonly motivo: string;
}

/** Payload de `tenant.suspended` v2. */
export interface PayloadTenantSuspendedV2 {
  readonly motivo: string;
}

/** Os campos do payload de uma versao: os que tem de vir e os que podem vir. */
export interface FormaDoPayload {
  readonly obrigatorios: readonly string[];
  readonly permitidos: readonly string[];
}

/** O que o `validarPayload` precisa de saber de cada contrato. */
export interface EntradaDoCatalogo {
  /** Todas as versoes publicadas deste tipo, por ordem crescente. */
  readonly versoes: readonly number[];
  /** A forma do payload de cada versao: pode mudar entre versoes (KAM-326). */
  readonly formas: Readonly<Record<number, FormaDoPayload>>;
}

/** Todos os contratos, por tipo. A lista e fechada: um tipo fora dela e desconhecido. */
export const CATALOGO = {
  "agent.replied": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["canal", "contact_id", "conversation_id", "reply_id", "thread_id"],
        permitidos: ["canal", "contact_id", "conversation_id", "reply_id", "thread_id"],
      },
      2: {
        obrigatorios: ["canal", "contact_id", "conversation_id", "reply_id", "thread_id"],
        permitidos: ["canal", "contact_id", "conversation_id", "reply_id", "thread_id"],
      },
    },
  },
  "billing.cycle_paid": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["billing_cycle_id", "charge_id", "currency", "periodo_fim", "periodo_inicio", "subscription_id", "valor_minor"],
        permitidos: ["billing_cycle_id", "charge_id", "currency", "periodo_fim", "periodo_inicio", "subscription_id", "valor_minor"],
      },
      2: {
        obrigatorios: ["billing_cycle_id", "charge_id", "currency", "periodo_fim", "periodo_inicio", "subscription_id", "valor_minor"],
        permitidos: ["billing_cycle_id", "charge_id", "currency", "periodo_fim", "periodo_inicio", "subscription_id", "valor_minor"],
      },
    },
  },
  "booking.cancelled": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["booking_id", "motivo"],
        permitidos: ["booking_id", "motivo"],
      },
      2: {
        obrigatorios: ["booking_id", "motivo"],
        permitidos: ["booking_id", "motivo"],
      },
    },
  },
  "booking.created": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["booking_id", "contact_id", "fim_at", "inicio_at", "service_id"],
        permitidos: ["booking_id", "contact_id", "fim_at", "inicio_at", "resource_id", "service_id"],
      },
      2: {
        obrigatorios: ["booking_id", "contact_id", "fim_at", "inicio_at", "service_id"],
        permitidos: ["booking_id", "contact_id", "fim_at", "inicio_at", "resource_id", "service_id"],
      },
    },
  },
  "booking.reminder_due": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["booking_id", "inicio_at"],
        permitidos: ["booking_id", "inicio_at"],
      },
      2: {
        obrigatorios: ["booking_id", "inicio_at"],
        permitidos: ["booking_id", "inicio_at"],
      },
    },
  },
  "catalog.name_reviewed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["decisao", "sku"],
        permitidos: ["decisao", "sku"],
      },
      2: {
        obrigatorios: ["decisao", "sku"],
        permitidos: ["decisao", "sku"],
      },
    },
  },
  "catalog.price_changed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["currency", "preco_tipo", "sku"],
        permitidos: ["currency", "preco_minor", "preco_tipo", "sku"],
      },
      2: {
        obrigatorios: ["currency", "preco_tipo", "sku"],
        permitidos: ["currency", "preco_minor", "preco_tipo", "sku"],
      },
    },
  },
  "catalog.product_changed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["estado", "sku"],
        permitidos: ["estado", "sku"],
      },
      2: {
        obrigatorios: ["estado", "sku"],
        permitidos: ["estado", "sku"],
      },
    },
  },
  "channel.inactivity_warning": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["phone_number_id"],
        permitidos: ["phone_number_id"],
      },
      2: {
        obrigatorios: ["phone_number_id"],
        permitidos: ["phone_number_id"],
      },
    },
  },
  "channel.updated": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["motivo", "phone_number_id"],
        permitidos: ["motivo", "phone_number_id"],
      },
      2: {
        obrigatorios: ["motivo", "phone_number_id"],
        permitidos: ["motivo", "phone_number_id"],
      },
    },
  },
  "consent.recorded": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["contact_id", "finalidade", "origem"],
        permitidos: ["contact_id", "finalidade", "origem"],
      },
      2: {
        obrigatorios: ["contact_id", "finalidade", "origem"],
        permitidos: ["contact_id", "finalidade", "origem"],
      },
    },
  },
  "consent.withdrawn": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["contact_id", "finalidade"],
        permitidos: ["contact_id", "finalidade"],
      },
      2: {
        obrigatorios: ["contact_id", "finalidade"],
        permitidos: ["contact_id", "finalidade"],
      },
    },
  },
  "contact.merged": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["contact_id", "merged_into"],
        permitidos: ["contact_id", "merged_into"],
      },
      2: {
        obrigatorios: ["contact_id", "merged_into"],
        permitidos: ["contact_id", "merged_into"],
      },
    },
  },
  "content.approved": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["content_item_id", "versao"],
        permitidos: ["content_item_id", "versao"],
      },
      2: {
        obrigatorios: ["content_item_id", "versao"],
        permitidos: ["content_item_id", "versao"],
      },
    },
  },
  "conversation.handoff_blocked": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["conversation_id"],
        permitidos: ["conversation_id"],
      },
      2: {
        obrigatorios: ["conversation_id"],
        permitidos: ["conversation_id"],
      },
    },
  },
  "conversation.mode_changed": {
    versoes: [1, 2, 3],
    formas: {
      1: {
        obrigatorios: ["channel_mode", "thread_id"],
        permitidos: ["channel_mode", "thread_id"],
      },
      2: {
        obrigatorios: ["channel_mode", "thread_id"],
        permitidos: ["channel_mode", "thread_id"],
      },
      3: {
        obrigatorios: ["modo", "thread_id"],
        permitidos: ["modo", "thread_id"],
      },
    },
  },
  "conversation.notice_held": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["contact_id", "conversation_id", "thread_id"],
        permitidos: ["contact_id", "conversation_id", "thread_id"],
      },
      2: {
        obrigatorios: ["contact_id", "conversation_id", "thread_id"],
        permitidos: ["contact_id", "conversation_id", "thread_id"],
      },
    },
  },
  "conversation.order_uncertain": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["cart_id", "contact_id", "conversation_id", "draft_id", "draft_version", "tentativa_id", "thread_id"],
        permitidos: ["cart_id", "contact_id", "conversation_id", "draft_id", "draft_version", "tentativa_id", "thread_id"],
      },
      2: {
        obrigatorios: ["cart_id", "contact_id", "conversation_id", "draft_id", "draft_version", "tentativa_id", "thread_id"],
        permitidos: ["cart_id", "contact_id", "conversation_id", "draft_id", "draft_version", "tentativa_id", "thread_id"],
      },
    },
  },
  "order.cancelled": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["motivo", "order_id"],
        permitidos: ["motivo", "order_id"],
      },
      2: {
        obrigatorios: ["motivo", "order_id"],
        permitidos: ["motivo", "order_id"],
      },
    },
  },
  "order.created": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["contact_id", "currency", "entrega_modo", "linhas", "numero_publico", "order_id", "origem", "total_minor"],
        permitidos: ["contact_id", "currency", "entrega_modo", "expira_at", "linhas", "numero_publico", "order_id", "origem", "total_minor"],
      },
      2: {
        obrigatorios: ["contact_id", "currency", "entrega_modo", "linhas", "numero_publico", "order_id", "origem", "total_minor"],
        permitidos: ["contact_id", "currency", "entrega_modo", "expira_at", "linhas", "numero_publico", "order_id", "origem", "total_minor"],
      },
    },
  },
  "order.delivered": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["entrega_confirmada_por", "order_id"],
        permitidos: ["entrega_confirmada_por", "order_id"],
      },
      2: {
        obrigatorios: ["entrega_confirmada_por", "order_id"],
        permitidos: ["entrega_confirmada_por", "order_id"],
      },
    },
  },
  "order.delivery_changed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["entrega", "entrega_version", "order_id"],
        permitidos: ["entrega", "entrega_version", "order_id"],
      },
      2: {
        obrigatorios: ["entrega", "entrega_version", "order_id"],
        permitidos: ["entrega", "entrega_version", "order_id"],
      },
    },
  },
  "order.exception": {
    versoes: [1, 2, 3, 4, 5],
    formas: {
      1: {
        obrigatorios: ["evento_pagamento_id", "excepcao", "order_id"],
        permitidos: ["evento_pagamento_id", "excepcao", "order_id"],
      },
      2: {
        obrigatorios: ["evento_pagamento_id", "excepcao", "order_id"],
        permitidos: ["evento_pagamento_id", "excepcao", "order_id"],
      },
      3: {
        obrigatorios: ["excepcao", "order_id"],
        permitidos: ["evento_pagamento_id", "excepcao", "falta_id", "order_id"],
      },
      4: {
        obrigatorios: ["excepcao", "order_id"],
        permitidos: ["cancelamento_id", "evento_pagamento_id", "excepcao", "falta_id", "order_id"],
      },
      5: {
        obrigatorios: ["excepcao", "order_id"],
        permitidos: ["cancelamento_id", "correccao_id", "evento_pagamento_id", "excepcao", "falta_id", "order_id"],
      },
    },
  },
  "order.expired": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["expira_at", "order_id"],
        permitidos: ["expira_at", "order_id"],
      },
      2: {
        obrigatorios: ["expira_at", "order_id"],
        permitidos: ["expira_at", "order_id"],
      },
    },
  },
  "order.owner_confirmed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["order_id"],
        permitidos: ["order_id"],
      },
      2: {
        obrigatorios: ["order_id"],
        permitidos: ["order_id"],
      },
    },
  },
  "order.paid": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["currency", "order_id", "paga_via", "valor_minor"],
        permitidos: ["currency", "order_id", "paga_via", "valor_minor"],
      },
      2: {
        obrigatorios: ["currency", "order_id", "paga_via", "valor_minor"],
        permitidos: ["currency", "order_id", "paga_via", "valor_minor"],
      },
    },
  },
  "order.payment_method_changed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["meio", "order_id"],
        permitidos: ["meio", "order_id"],
      },
      2: {
        obrigatorios: ["meio", "order_id"],
        permitidos: ["meio", "order_id"],
      },
    },
  },
  "order.preparation_changed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["causa", "order_id", "preparacao"],
        permitidos: ["causa", "order_id", "preparacao"],
      },
      2: {
        obrigatorios: ["causa", "order_id", "preparacao"],
        permitidos: ["causa", "order_id", "preparacao"],
      },
    },
  },
  "order.refund_requested": {
    versoes: [1, 2, 3],
    formas: {
      1: {
        obrigatorios: ["currency", "motivo", "order_id", "valor_minor"],
        permitidos: ["currency", "motivo", "order_id", "valor_minor"],
      },
      2: {
        obrigatorios: ["currency", "motivo", "order_id", "valor_minor"],
        permitidos: ["currency", "motivo", "order_id", "valor_minor"],
      },
      3: {
        obrigatorios: ["currency", "motivo", "order_id", "valor_minor"],
        permitidos: ["currency", "motivo", "order_id", "valor_minor"],
      },
    },
  },
  "order.refund_resolved": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["desfecho", "order_id", "refund_case_id"],
        permitidos: ["desfecho", "order_id", "refund_case_id"],
      },
      2: {
        obrigatorios: ["desfecho", "order_id", "refund_case_id"],
        permitidos: ["desfecho", "order_id", "refund_case_id"],
      },
    },
  },
  "payment.confirmed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["autenticacao", "currency", "order_id", "provider", "referencia", "valor_minor"],
        permitidos: ["autenticacao", "currency", "order_id", "provider", "referencia", "valor_minor"],
      },
      2: {
        obrigatorios: ["autenticacao", "currency", "order_id", "provider", "referencia", "valor_minor"],
        permitidos: ["autenticacao", "currency", "order_id", "provider", "referencia", "valor_minor"],
      },
    },
  },
  "payment.expired": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["expira_at", "order_id", "provider", "referencia"],
        permitidos: ["expira_at", "order_id", "provider", "referencia"],
      },
      2: {
        obrigatorios: ["expira_at", "order_id", "provider", "referencia"],
        permitidos: ["expira_at", "order_id", "provider", "referencia"],
      },
    },
  },
  "payment.failed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["motivo", "order_id", "provider"],
        permitidos: ["motivo", "order_id", "provider", "referencia"],
      },
      2: {
        obrigatorios: ["motivo", "order_id", "provider"],
        permitidos: ["motivo", "order_id", "provider", "referencia"],
      },
    },
  },
  "payment.manual_confirmed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["autenticacao", "currency", "order_id", "valor_minor"],
        permitidos: ["autenticacao", "currency", "order_id", "valor_minor"],
      },
      2: {
        obrigatorios: ["autenticacao", "currency", "order_id", "valor_minor"],
        permitidos: ["autenticacao", "currency", "order_id", "valor_minor"],
      },
    },
  },
  "payment.not_completed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["desfecho", "order_id"],
        permitidos: ["desfecho", "order_id"],
      },
      2: {
        obrigatorios: ["desfecho", "order_id"],
        permitidos: ["desfecho", "order_id"],
      },
    },
  },
  "payment.reference_failed": {
    versoes: [1, 2, 3],
    formas: {
      1: {
        obrigatorios: ["motivo", "order_id"],
        permitidos: ["motivo", "order_id"],
      },
      2: {
        obrigatorios: ["motivo", "order_id"],
        permitidos: ["motivo", "order_id"],
      },
      3: {
        obrigatorios: ["motivo", "order_id"],
        permitidos: ["motivo", "order_id"],
      },
    },
  },
  "payment.reference_issued": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["currency", "expira_at", "order_id", "provider", "referencia", "valor_minor"],
        permitidos: ["currency", "expira_at", "order_id", "provider", "referencia", "valor_minor"],
      },
      2: {
        obrigatorios: ["currency", "expira_at", "order_id", "provider", "referencia", "valor_minor"],
        permitidos: ["currency", "expira_at", "order_id", "provider", "referencia", "valor_minor"],
      },
    },
  },
  "privacy.erasure_applied": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["contact_id"],
        permitidos: ["contact_id"],
      },
      2: {
        obrigatorios: ["contact_id"],
        permitidos: ["contact_id"],
      },
    },
  },
  "privacy.erasure_requested": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["contact_id"],
        permitidos: ["contact_id"],
      },
      2: {
        obrigatorios: ["contact_id"],
        permitidos: ["contact_id"],
      },
    },
  },
  "query.handoff": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["motivo", "thread_id", "turn_id"],
        permitidos: ["motivo", "thread_id", "turn_id"],
      },
      2: {
        obrigatorios: ["motivo", "thread_id", "turn_id"],
        permitidos: ["motivo", "thread_id", "turn_id"],
      },
    },
  },
  "query.resolved": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["thread_id", "turn_id"],
        permitidos: ["thread_id", "turn_id"],
      },
      2: {
        obrigatorios: ["thread_id", "turn_id"],
        permitidos: ["thread_id", "turn_id"],
      },
    },
  },
  "query.unresolved": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["thread_id", "turn_id"],
        permitidos: ["thread_id", "turn_id"],
      },
      2: {
        obrigatorios: ["thread_id", "turn_id"],
        permitidos: ["thread_id", "turn_id"],
      },
    },
  },
  "quote.requested": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["contact_id", "quote_id", "sku"],
        permitidos: ["contact_id", "quantidade", "quote_id", "sku"],
      },
      2: {
        obrigatorios: ["contact_id", "quote_id", "sku"],
        permitidos: ["contact_id", "quantidade", "quote_id", "sku"],
      },
    },
  },
  "quote.sent": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["contact_id", "currency", "quote_id", "sku", "validade_ate", "valor_minor"],
        permitidos: ["contact_id", "currency", "quote_id", "sku", "validade_ate", "valor_minor"],
      },
      2: {
        obrigatorios: ["contact_id", "currency", "quote_id", "sku", "validade_ate", "valor_minor"],
        permitidos: ["contact_id", "currency", "quote_id", "sku", "validade_ate", "valor_minor"],
      },
    },
  },
  "review.created": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["nota", "order_id", "review_id"],
        permitidos: ["nota", "order_id", "review_id"],
      },
      2: {
        obrigatorios: ["nota", "order_id", "review_id"],
        permitidos: ["nota", "order_id", "review_id"],
      },
    },
  },
  "review.requested": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["order_id"],
        permitidos: ["order_id"],
      },
      2: {
        obrigatorios: ["order_id"],
        permitidos: ["order_id"],
      },
    },
  },
  "screening.violation_detected": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["regras", "sha256", "sku", "versao_politica"],
        permitidos: ["regras", "sha256", "sku", "versao_politica"],
      },
      2: {
        obrigatorios: ["regras", "sha256", "sku", "versao_politica"],
        permitidos: ["regras", "sha256", "sku", "versao_politica"],
      },
    },
  },
  "stock.adjusted": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["motivo", "qty", "sku"],
        permitidos: ["motivo", "qty", "sku"],
      },
      2: {
        obrigatorios: ["motivo", "qty", "sku"],
        permitidos: ["motivo", "qty", "sku"],
      },
    },
  },
  "stock.low": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["qty", "sku"],
        permitidos: ["qty", "sku"],
      },
      2: {
        obrigatorios: ["qty", "sku"],
        permitidos: ["qty", "sku"],
      },
    },
  },
  "stock.released": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["motivo", "order_id", "qty", "sku"],
        permitidos: ["motivo", "order_id", "qty", "sku"],
      },
      2: {
        obrigatorios: ["motivo", "order_id", "qty", "sku"],
        permitidos: ["motivo", "order_id", "qty", "sku"],
      },
    },
  },
  "stock.reserved": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["expira_at", "order_id", "qty", "sku"],
        permitidos: ["expira_at", "order_id", "qty", "sku"],
      },
      2: {
        obrigatorios: ["expira_at", "order_id", "qty", "sku"],
        permitidos: ["expira_at", "order_id", "qty", "sku"],
      },
    },
  },
  "tenant.activated": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: [],
        permitidos: ["intervencao_humana", "onboarding_id", "owner_active_seconds", "plano"],
      },
      2: {
        obrigatorios: [],
        permitidos: ["intervencao_humana", "onboarding_id", "owner_active_seconds", "plano"],
      },
    },
  },
  "tenant.approved": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["plano", "vertical"],
        permitidos: ["currency", "intervencao_humana", "kyc_nivel", "onboarding_id", "plano", "tecto_inicial_minor", "vertical"],
      },
      2: {
        obrigatorios: ["plano", "vertical"],
        permitidos: ["currency", "intervencao_humana", "kyc_nivel", "onboarding_id", "plano", "tecto_inicial_minor", "vertical"],
      },
    },
  },
  "tenant.closed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["motivo"],
        permitidos: ["motivo"],
      },
      2: {
        obrigatorios: ["motivo"],
        permitidos: ["motivo"],
      },
    },
  },
  "tenant.limitation_changed": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["mudanca"],
        permitidos: ["mudanca"],
      },
      2: {
        obrigatorios: ["mudanca"],
        permitidos: ["mudanca"],
      },
    },
  },
  "tenant.provisioned": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["vertical"],
        permitidos: ["channel_id", "channel_mode", "onboarding_id", "vertical"],
      },
      2: {
        obrigatorios: ["vertical"],
        permitidos: ["channel_id", "channel_mode", "onboarding_id", "vertical"],
      },
    },
  },
  "tenant.reactivated": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: [],
        permitidos: [],
      },
      2: {
        obrigatorios: [],
        permitidos: [],
      },
    },
  },
  "tenant.suspended": {
    versoes: [1, 2],
    formas: {
      1: {
        obrigatorios: ["motivo"],
        permitidos: ["motivo"],
      },
      2: {
        obrigatorios: ["motivo"],
        permitidos: ["motivo"],
      },
    },
  },
} as const satisfies Record<string, EntradaDoCatalogo>;

/** Os tipos de evento que tem contrato. */
export type TipoDeEvento = keyof typeof CATALOGO;
