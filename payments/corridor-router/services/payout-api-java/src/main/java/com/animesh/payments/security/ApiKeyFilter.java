// Author: Animesh Kumar Dubey
package com.animesh.payments.security;

import com.animesh.payments.config.CorridorProperties;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Map;
import org.springframework.http.MediaType;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Identifies the merchant on every /api request, in one of two ways: an X-Api-Key header, compared in
 * constant time, or an OAuth2 client token with the role "merchant" and a merchant_id claim, which
 * Spring Security has already verified. The gateway checks callers too, but this filter decides.
 */
@Component
public class ApiKeyFilter extends OncePerRequestFilter {
    public static final String MERCHANT_ATTRIBUTE = "merchantId";
    private final Map<String, String> keys;

    public ApiKeyFilter(CorridorProperties properties) {
        this.keys = properties.security().apiKeys();
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        String uri = request.getRequestURI();
        // Operator endpoints use Keycloak tokens instead (see SecurityConfiguration).
        return !uri.startsWith("/api/") || uri.startsWith("/api/v1/admin/");
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response,
            FilterChain chain) throws ServletException, IOException {
        String key = request.getHeader("X-Api-Key");
        String merchant = key == null ? merchantFromToken() : merchantFor(key);
        if (merchant == null) {
            response.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
            response.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
            response.getWriter().write(
                    "{\"title\":\"Unauthorized\",\"status\":401,\"detail\":\"Missing or unknown credentials\"}");
            return;
        }
        request.setAttribute(MERCHANT_ATTRIBUTE, merchant);
        chain.doFilter(request, response);
    }

    private static String merchantFromToken() {
        if (SecurityContextHolder.getContext().getAuthentication() instanceof JwtAuthenticationToken token
                && token.getAuthorities().contains(new SimpleGrantedAuthority(SecurityConfiguration.MERCHANT_ROLE))) {
            String merchant = token.getToken().getClaimAsString("merchant_id");
            return merchant == null || merchant.isBlank() ? null : merchant;
        }
        return null;
    }

    private String merchantFor(String presented) {
        byte[] given = presented.getBytes(StandardCharsets.UTF_8);
        String match = null;
        for (Map.Entry<String, String> entry : keys.entrySet()) {
            if (MessageDigest.isEqual(given, entry.getKey().getBytes(StandardCharsets.UTF_8))) {
                match = entry.getValue();
            }
        }
        return match;
    }
}
