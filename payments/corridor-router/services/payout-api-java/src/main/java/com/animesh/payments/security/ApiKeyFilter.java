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
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Identifies the merchant from the X-Api-Key header on every /api request. Keys are compared in
 * constant time. A production system would use OAuth2 client credentials or mTLS instead.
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
        String merchant = merchantFor(request.getHeader("X-Api-Key"));
        if (merchant == null) {
            response.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
            response.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
            response.getWriter().write(
                    "{\"title\":\"Unauthorized\",\"status\":401,\"detail\":\"Missing or unknown API key\"}");
            return;
        }
        request.setAttribute(MERCHANT_ATTRIBUTE, merchant);
        chain.doFilter(request, response);
    }

    private String merchantFor(String presented) {
        if (presented == null || presented.isBlank()) {
            return null;
        }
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
