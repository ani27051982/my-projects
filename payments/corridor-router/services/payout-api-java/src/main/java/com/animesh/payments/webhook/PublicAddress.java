// Author: Animesh Kumar Dubey
package com.animesh.payments.webhook;

import java.net.InetAddress;
import java.net.UnknownHostException;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClientException;

/**
 * Keeps callbacks out of our own network: a public name can lead to a private address. The name is
 * looked up right before the call. Java keeps an answer for 30 seconds, so the call almost always uses
 * the same one. Should it look again, the new address still has to prove the merchant's name over HTTPS.
 */
final class PublicAddress {
    private PublicAddress() {
    }

    static void check(String host) {
        InetAddress[] addresses;
        try {
            addresses = InetAddress.getAllByName(host);
        } catch (UnknownHostException error) {
            throw new ResourceAccessException("The receiver's host is not known", error);
        }
        for (InetAddress address : addresses) {
            if (isInternal(address)) {
                throw new RestClientException("The receiver's host is not a public address");
            }
        }
    }

    private static boolean isInternal(InetAddress address) {
        byte[] bytes = address.getAddress();
        // Two private ranges that InetAddress has no question for: 100.64.0.0/10 and fc00::/7.
        boolean shared = bytes.length == 4 ? bytes[0] == 100 && (bytes[1] & 0xc0) == 64 : (bytes[0] & 0xfe) == 0xfc;
        return shared || address.isAnyLocalAddress() || address.isLoopbackAddress() || address.isLinkLocalAddress()
                || address.isSiteLocalAddress() || address.isMulticastAddress();
    }
}
