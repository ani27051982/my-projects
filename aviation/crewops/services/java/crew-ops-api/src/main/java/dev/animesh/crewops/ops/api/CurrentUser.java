// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import java.util.Set;
import java.util.stream.Collectors;

import org.springframework.security.core.Authentication;
import org.springframework.security.core.GrantedAuthority;

/** The caller's name and realm roles (without the ROLE_ prefix). */
record CurrentUser(String name, Set<String> roles) {

    static CurrentUser of(Authentication auth) {
        return new CurrentUser(auth.getName(), auth.getAuthorities().stream()
                .map(GrantedAuthority::getAuthority)
                .filter(a -> a.startsWith("ROLE_"))
                .map(a -> a.substring(5))
                .collect(Collectors.toUnmodifiableSet()));
    }
}
