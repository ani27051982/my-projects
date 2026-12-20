// Author: Animesh Kumar Dubey
package com.animesh.commerce.security;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.oauth2.jwt.Jwt;

class SecurityConfigurationTest {
    @Test
    void mapsRealmRolesToSpringRoles() {
        Jwt jwt = jwt(Map.of("realm_access", Map.of("roles", List.of("approver", "OPS_ANALYST", 7))));
        List<String> roles = SecurityConfiguration.authorities(jwt).stream()
                .map(GrantedAuthority::getAuthority).toList();
        assertEquals(List.of("ROLE_APPROVER", "ROLE_OPS_ANALYST"), roles);
    }

    @Test
    void tokensWithoutRealmRolesGetNoAuthorities() {
        assertTrue(SecurityConfiguration.authorities(jwt(Map.of("scope", "openid"))).isEmpty());
        assertTrue(SecurityConfiguration.authorities(jwt(Map.of("realm_access", "bad"))).isEmpty());
        assertTrue(SecurityConfiguration.authorities(jwt(Map.of("realm_access", Map.of("roles", "x")))).isEmpty());
    }

    @Test
    void converterKeepsSubjectAsPrincipalName() {
        Jwt jwt = jwt(Map.of("realm_access", Map.of("roles", List.of("APPROVER"))));
        var token = new SecurityConfiguration().roleConverter().convert(jwt);
        assertEquals("user-1", token.getName());
        assertEquals(1, token.getAuthorities().size());
    }

    private static Jwt jwt(Map<String, Object> claims) {
        Jwt.Builder builder = Jwt.withTokenValue("t").header("alg", "none").subject("user-1");
        claims.forEach(builder::claim);
        return builder.build();
    }
}
