// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.audit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.security.NoSuchAlgorithmException;

import org.junit.jupiter.api.Test;

/** Digest helper behind the audit hash chain, and canonical JSON of scalar and empty documents. */
class DigestTest {

    @Test
    void sha256IsTheChainDigest() {
        assertThat(HashChain.digestHex("SHA-256", "abc")).isEqualTo(HashChain.sha256Hex("abc"));
        assertThat(HashChain.digestHex("SHA-256", "")).isEqualTo(
                "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    }

    @Test
    void anAlgorithmTheJvmLacksIsAnIllegalState() {
        assertThatThrownBy(() -> HashChain.digestHex("SHA-NONE", "abc"))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("SHA-NONE not available")
                .hasCauseInstanceOf(NoSuchAlgorithmException.class);
    }

    @Test
    void scalarsAndEmptyContainersAreWrittenAsTheyAre() {
        assertThat(CanonicalJson.write("null")).isEqualTo("null");
        assertThat(CanonicalJson.write("42")).isEqualTo("42");
        assertThat(CanonicalJson.write("\"x\"")).isEqualTo("\"x\"");
        assertThat(CanonicalJson.write("{}")).isEqualTo("{}");
        assertThat(CanonicalJson.write("[{\"b\":{},\"a\":[]}]")).isEqualTo("[{\"a\":[],\"b\":{}}]");
    }
}
