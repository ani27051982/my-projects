// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.security;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Instant;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.jwt.Jwt;

class SecurityHelpersTest {

    @AfterEach
    void clear() {
        SecurityContextHolder.clearContext();
    }

    private static Jwt jwt(Map<String, Object> claims) {
        Jwt.Builder b = Jwt.withTokenValue("t").header("alg", "none").subject("sub-1")
                .issuedAt(Instant.now()).expiresAt(Instant.now().plusSeconds(60));
        claims.forEach(b::claim);
        return b.build();
    }

    @Test
    void mapsRealmRolesAndPreferredUsername() {
        var token = new RealmRolesConverter().convert(jwt(Map.of(
                "preferred_username", "ops-anna", "realm_access", Map.of("roles", List.of("controller", "viewer")))));
        assertThat(token.getName()).isEqualTo("ops-anna");
        assertThat(token.getAuthorities()).extracting(GrantedAuthority::getAuthority)
                .containsExactly("ROLE_controller", "ROLE_viewer");
    }

    @Test
    void fallsBackToSubjectAndNoRoles() {
        Jwt plain = jwt(Map.of("preferred_username", " "));
        assertThat(RealmRolesConverter.username(plain)).isEqualTo("sub-1");
        assertThat(RealmRolesConverter.authorities(plain)).isEmpty();
        assertThat(RealmRolesConverter.authorities(jwt(Map.of("realm_access", Map.of("x", 1))))).isEmpty();
        assertThat(RealmRolesConverter.username(jwt(Map.of()))).isEqualTo("sub-1");
    }

    @Test
    void matchingTokenAuthenticatesAsService() throws Exception {
        var filter = new ServiceTokenFilter("s3cret", List.of("scheduler"));
        var request = new MockHttpServletRequest();
        request.addHeader(ServiceTokenFilter.HEADER, "s3cret");
        var chain = new MockFilterChain();

        filter.doFilter(request, new MockHttpServletResponse(), chain);

        assertThat(chain.getRequest()).isNotNull();
        var auth = SecurityContextHolder.getContext().getAuthentication();
        assertThat(auth.getName()).isEqualTo("service");
        assertThat(auth.getAuthorities()).extracting(GrantedAuthority::getAuthority).containsExactly("ROLE_scheduler");
    }

    @Test
    void wrongTokenIsRejected() throws Exception {
        var filter = new ServiceTokenFilter("s3cret", List.of("scheduler"));
        var request = new MockHttpServletRequest();
        request.addHeader(ServiceTokenFilter.HEADER, "nope");
        var response = new MockHttpServletResponse();
        var chain = new MockFilterChain();

        filter.doFilter(request, response, chain);

        assertThat(response.getStatus()).isEqualTo(401);
        assertThat(chain.getRequest()).isNull();
    }

    @Test
    void headerIsIgnoredWithoutAConfiguredTokenOrWhenAbsent() throws Exception {
        var request = new MockHttpServletRequest();
        request.addHeader(ServiceTokenFilter.HEADER, "anything");
        var chain = new MockFilterChain();
        new ServiceTokenFilter(" ", List.of("scheduler")).doFilter(request, new MockHttpServletResponse(), chain);
        assertThat(chain.getRequest()).isNotNull();
        assertThat(SecurityContextHolder.getContext().getAuthentication()).isNull();

        var chain2 = new MockFilterChain();
        new ServiceTokenFilter(null, List.of()).doFilter(new MockHttpServletRequest(), new MockHttpServletResponse(), chain2);
        new ServiceTokenFilter("x", List.of()).doFilter(new MockHttpServletRequest(), new MockHttpServletResponse(), new MockFilterChain());
        assertThat(chain2.getRequest()).isNotNull();
    }
}
