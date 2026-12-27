// Author: Animesh Kumar Dubey
package com.animesh.gateway;

import org.springframework.core.Ordered;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.WebFilter;
import org.springframework.web.server.WebFilterChain;
import reactor.core.publisher.Mono;

/**
 * Refuses a body that arrives in chunks. The RequestSize filter goes by Content-Length, which such a body
 * does not have, so it would let one of any size through to the API.
 */
@Component
public class BodyLengthFilter implements WebFilter, Ordered {
    /** After the address limit and before Spring Security. */
    @Override
    public int getOrder() {
        return -140;
    }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, WebFilterChain chain) {
        return exchange.getRequest().getHeaders().containsHeader(HttpHeaders.TRANSFER_ENCODING)
                ? Problems.write(exchange.getResponse(), HttpStatus.LENGTH_REQUIRED, "Send the body with a Content-Length")
                : chain.filter(exchange);
    }
}
