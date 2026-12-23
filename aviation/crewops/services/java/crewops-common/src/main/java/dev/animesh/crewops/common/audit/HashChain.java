// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.audit;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;

/**
 * SHA-256 hash chain for the append-only audit log: {@code hash = sha256(prevHash + canonicalJson)}.
 */
public final class HashChain {

    /** prev_hash of the first row. */
    public static final String GENESIS = "0".repeat(64);

    private HashChain() {
    }

    public static String next(String prevHash, String canonicalJson) {
        return sha256Hex(prevHash + canonicalJson);
    }

    public static String sha256Hex(String text) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(digest.digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 not available", e);
        }
    }
}
