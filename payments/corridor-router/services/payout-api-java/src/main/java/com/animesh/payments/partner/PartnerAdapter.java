// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

/** Sends an ISO 20022 credit transfer to one partner. One implementation per real partner. */
public interface PartnerAdapter {
    PartnerResult send(String partner, Pacs008Message message);
}
