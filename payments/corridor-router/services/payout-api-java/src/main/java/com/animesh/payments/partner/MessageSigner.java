// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.Provider;
import java.security.Security;
import java.security.Signature;
import java.util.Base64;
import org.springframework.core.io.ResourceLoader;

/**
 * Signs messages to partners as a detached JSON Web Signature (RFC 7515, RS256). The private key is
 * read from a Java key store: a PKCS12 file, or a hardware security module through PKCS#11, in which
 * case the key never leaves the device and only the digest is sent to it.
 */
public final class MessageSigner {
    private static final Base64.Encoder URL = Base64.getUrlEncoder().withoutPadding();
    private final PrivateKey key;
    private final Provider provider;
    private final String header;

    private MessageSigner(PrivateKey key, Provider provider, String keyId) {
        this.key = key;
        this.provider = provider;
        this.header = URL.encodeToString(
                ("{\"alg\":\"RS256\",\"kid\":\"" + keyId + "\"}").getBytes(StandardCharsets.UTF_8));
    }

    /** @param config key store location, type and entry; type PKCS11 needs a SunPKCS11 config file */
    public static MessageSigner load(PartnerProperties.Signing config, ResourceLoader resources) {
        char[] password = config.password().toCharArray();
        try {
            if ("PKCS11".equalsIgnoreCase(config.type())) {
                Provider hsm = Security.getProvider("SunPKCS11").configure(config.location());
                KeyStore store = KeyStore.getInstance("PKCS11", hsm);
                store.load(null, password);
                return new MessageSigner(privateKey(store, config.alias(), password), hsm, config.alias());
            }
            KeyStore store = KeyStore.getInstance(config.type());
            try (InputStream in = resources.getResource(config.location()).getInputStream()) {
                store.load(in, password);
            }
            return new MessageSigner(privateKey(store, config.alias(), password), null, config.alias());
        } catch (GeneralSecurityException | IOException error) {
            throw new IllegalStateException("Could not open the signing key " + config.alias(), error);
        }
    }

    private static PrivateKey privateKey(KeyStore store, String alias, char[] password)
            throws GeneralSecurityException {
        if (!(store.getKey(alias, password) instanceof PrivateKey key)) {
            throw new GeneralSecurityException("No private key called " + alias);
        }
        return key;
    }

    /** Returns {@code header..signature}; the receiver puts the body it got back in the middle. */
    public String sign(String body) {
        String payload = URL.encodeToString(body.getBytes(StandardCharsets.UTF_8));
        try {
            Signature signature = provider == null ? Signature.getInstance("SHA256withRSA")
                    : Signature.getInstance("SHA256withRSA", provider);
            signature.initSign(key);
            signature.update((header + "." + payload).getBytes(StandardCharsets.US_ASCII));
            return header + ".." + URL.encodeToString(signature.sign());
        } catch (GeneralSecurityException error) {
            throw new IllegalStateException("Could not sign the message", error);
        }
    }
}
