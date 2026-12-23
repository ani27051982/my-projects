// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.audit;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;

class AuditHashTest {

    @Test
    void canonicalJsonSortsKeysAtEveryLevel() {
        Map<String, Object> inner = new LinkedHashMap<>();
        inner.put("z", 1);
        inner.put("a", List.of(Map.of("y", 2, "b", 3)));
        Map<String, Object> outer = new LinkedHashMap<>();
        outer.put("k", inner);
        outer.put("c", null);

        assertThat(CanonicalJson.write(outer)).isEqualTo("{\"c\":null,\"k\":{\"a\":[{\"b\":3,\"y\":2}],\"z\":1}}");
        assertThat(CanonicalJson.write("{ \"b\": 1,  \"a\": true }")).isEqualTo("{\"a\":true,\"b\":1}");
        assertThat(CanonicalJson.write((Object) null)).isEqualTo("null");
    }

    @Test
    void hashChainLinksRows() {
        assertThat(HashChain.GENESIS).hasSize(64).matches("0+");
        String first = HashChain.next(HashChain.GENESIS, "{\"a\":1}");
        String second = HashChain.next(first, "{\"a\":2}");
        assertThat(first).hasSize(64).isNotEqualTo(second);
        assertThat(HashChain.next(HashChain.GENESIS, "{\"a\":1}")).isEqualTo(first);
        assertThat(HashChain.sha256Hex("abc"))
                .isEqualTo("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    }
}
