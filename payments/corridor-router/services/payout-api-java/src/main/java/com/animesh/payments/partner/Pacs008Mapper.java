// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import com.animesh.payments.payout.Payout;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import org.springframework.stereotype.Component;

/**
 * Builds a minimal ISO 20022 FIToFICustomerCreditTransfer (pacs.008.001.08). It carries the
 * fields partners need for a payout; a production mapper would add agents and remittance data.
 */
@Component
public class Pacs008Mapper {
    private static final String NS = "urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08";

    public Pacs008Message map(Payout payout, int attemptNo, String merchantName, Instant now) {
        String messageId = "MSG-" + payout.getId().toString().substring(0, 8) + "-" + attemptNo;
        String endToEndId = "E2E-" + payout.getId();
        String amount = payout.getAmount().setScale(2).toPlainString();
        String purpose = payout.getPurpose() == null ? "OTHER" : payout.getPurpose();
        String xml = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
                + "<Document xmlns=\"" + NS + "\"><FIToFICstmrCdtTrf>"
                + "<GrpHdr><MsgId>" + esc(messageId) + "</MsgId>"
                + "<CreDtTm>" + now.truncatedTo(ChronoUnit.SECONDS) + "</CreDtTm>"
                + "<NbOfTxs>1</NbOfTxs><SttlmInf><SttlmMtd>INDA</SttlmMtd></SttlmInf></GrpHdr>"
                + "<CdtTrfTxInf><PmtId><EndToEndId>" + esc(endToEndId) + "</EndToEndId></PmtId>"
                + "<IntrBkSttlmAmt Ccy=\"" + esc(payout.getTargetCurrency()) + "\">" + amount
                + "</IntrBkSttlmAmt><ChrgBr>SHAR</ChrgBr>"
                + "<Dbtr><Nm>" + esc(merchantName) + "</Nm></Dbtr>"
                + "<Cdtr><Nm>" + esc(payout.getBeneficiaryName()) + "</Nm></Cdtr>"
                + "<CdtrAcct><Id><Othr><Id>" + esc(payout.getBeneficiaryAccount())
                + "</Id></Othr></Id></CdtrAcct>"
                + "<Purp><Prtry>" + esc(purpose) + "</Prtry></Purp>"
                + "</CdtTrfTxInf></FIToFICstmrCdtTrf></Document>";
        return new Pacs008Message(messageId, endToEndId, payout.getAmount(), payout.getTargetCurrency(),
                merchantName, payout.getBeneficiaryName(), payout.getBeneficiaryAccount(), purpose, xml);
    }

    static String esc(String value) {
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace("\"", "&quot;").replace("'", "&apos;");
    }
}
