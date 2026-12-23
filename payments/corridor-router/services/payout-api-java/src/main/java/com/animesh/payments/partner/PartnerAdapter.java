// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

/**
 * Talks to payout partners. A message id identifies one payment for ever: a partner must treat a
 * second message with the same id as the same payment.
 */
public interface PartnerAdapter {
    /** Sends a pacs.008 credit transfer. No answer is {@code UNKNOWN}, never a failure. */
    PartnerResult send(String partner, Pacs008Message message);

    /** Asks what happened to a payment that was sent earlier. */
    PartnerResult status(String partner, String messageId);

    /**
     * Asks the partner to refuse this message id from now on. {@code SOFT_FAILED} means the partner
     * confirmed that it has not paid and will not pay, even if the message arrives late.
     */
    PartnerResult cancel(String partner, String messageId);
}
