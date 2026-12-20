// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import java.math.BigDecimal;

/** The fields of a customer credit transfer, plus its ISO 20022 pacs.008 XML. */
public record Pacs008Message(String messageId, String endToEndId, BigDecimal amount, String currency,
        String debtorName, String creditorName, String creditorAccount, String purpose, String xml) {
}
