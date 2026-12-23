// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.support;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;

import java.util.Arrays;

import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.JwtRequestPostProcessor;

/** JWTs for the realm roles. */
public final class Users {

    private Users() {
    }

    public static JwtRequestPostProcessor user(String name, String... roles) {
        // MockMvc's jwt() names the principal after the subject, as RealmRolesConverter does with
        // preferred_username in production.
        return jwt().jwt(j -> j.subject(name).claim("preferred_username", name))
                .authorities(Arrays.stream(roles).map(r -> (GrantedAuthority) new SimpleGrantedAuthority("ROLE_" + r)).toList());
    }

    public static JwtRequestPostProcessor controller(String name) {
        return user(name, "controller");
    }

    public static JwtRequestPostProcessor viewer() {
        return user("vic", "viewer");
    }
}
