// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import com.animesh.payments.partner.PartnerResult.Status;
import java.io.StringReader;
import java.util.Set;
import javax.xml.XMLConstants;
import javax.xml.stream.XMLInputFactory;
import javax.xml.stream.XMLStreamConstants;
import javax.xml.stream.XMLStreamException;
import javax.xml.stream.XMLStreamReader;

/** The parts of an ISO 20022 pacs.002 status report that decide what happens to a payout. */
record Pacs002(String status, String reasonCode, String reasonText, String reference) {
    /** Refusals that say nothing about the payment itself: another route may work. */
    private static final Set<String> RETRY_ELSEWHERE = Set.of("TM01", "MS03", "AM02", "AG01", "AB05", "AB06");
    /** Column lengths of the attempt table. ISO 20022 allows less, but not every partner keeps to it. */
    private static final int TEXT_LENGTH = 500;
    private static final int REFERENCE_LENGTH = 64;
    private static final XMLInputFactory XML = secureFactory();

    private static XMLInputFactory secureFactory() {
        XMLInputFactory factory = XMLInputFactory.newDefaultFactory();
        // A partner's answer is untrusted input: no DTDs and no external entities.
        factory.setProperty(XMLInputFactory.SUPPORT_DTD, false);
        factory.setProperty(XMLInputFactory.IS_SUPPORTING_EXTERNAL_ENTITIES, false);
        factory.setProperty(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        return factory;
    }

    /** Reads a report. Anything unreadable has no status, which counts as an unknown result. */
    static Pacs002 parse(String xml) {
        String status = null;
        String code = null;
        String text = null;
        String reference = null;
        boolean inReason = false; // a full report repeats the original payment, which has codes too
        try {
            XMLStreamReader reader = XML.createXMLStreamReader(new StringReader(xml == null ? "" : xml));
            while (reader.hasNext()) {
                int event = reader.next();
                if (event == XMLStreamConstants.END_ELEMENT && "StsRsnInf".equals(reader.getLocalName())) {
                    inReason = false;
                } else if (event == XMLStreamConstants.START_ELEMENT) {
                    switch (reader.getLocalName()) {
                        case "TxSts" -> status = reader.getElementText().strip();
                        case "StsRsnInf" -> inReason = true;
                        case "Cd" -> code = inReason ? reader.getElementText().strip() : code;
                        case "AddtlInf" -> text = cut(reader.getElementText().strip(), TEXT_LENGTH);
                        case "ClrSysRef" -> reference = cut(reader.getElementText().strip(), REFERENCE_LENGTH);
                        default -> { }
                    }
                }
            }
        } catch (XMLStreamException error) {
            return new Pacs002(null, null, null, null);
        }
        return new Pacs002(status, code, text, reference);
    }

    private static String cut(String value, int length) {
        return value.length() <= length ? value : value.substring(0, length);
    }

    PartnerResult toResult(long latencyMs) {
        String reason = reasonText != null ? reasonText : reasonCode != null ? reasonCode : "Rejected, no reason given";
        return switch (status == null ? "" : status) {
            case "ACSC", "ACCC" -> new PartnerResult(Status.SETTLED, reference, null, latencyMs);
            case "RJCT", "CANC" -> new PartnerResult(
                    "CANC".equals(status) || reasonCode == null || RETRY_ELSEWHERE.contains(reasonCode)
                            ? Status.SOFT_FAILED : Status.HARD_FAILED, null, reason, latencyMs);
            default -> PartnerResult.unknown("The partner is still working on it", latencyMs);
        };
    }
}
