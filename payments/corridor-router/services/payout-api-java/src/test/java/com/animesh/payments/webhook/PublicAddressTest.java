// Author: Animesh Kumar Dubey
package com.animesh.payments.webhook;

import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.web.client.ResourceAccessException;

class PublicAddressTest {
    @Test
    void onlyPublicAddressesPass() {
        for (String open : List.of("8.8.8.8", "100.63.0.1", "100.128.0.1", "172.15.0.1", "2606:4700::1111")) {
            assertThatCode(() -> PublicAddress.check(open)).as(open).doesNotThrowAnyException();
        }
        for (String inside : List.of("localhost", "0.0.0.0", "2130706433", "10.0.0.1", "172.16.0.1", "192.168.0.1",
                "169.254.169.254", "100.64.0.1", "224.0.0.1", "::1", "::", "fe80::1", "fd00::1", "::ffff:10.0.0.1")) {
            assertThatThrownBy(() -> PublicAddress.check(inside)).as(inside)
                    .hasMessageContaining("not a public address");
        }
        assertThatThrownBy(() -> PublicAddress.check("nobody.invalid")).isInstanceOf(ResourceAccessException.class);
    }
}
