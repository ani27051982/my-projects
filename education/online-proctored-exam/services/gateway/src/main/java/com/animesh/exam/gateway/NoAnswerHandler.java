// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import java.io.IOException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.webflux.error.ErrorWebExceptionHandler;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

/**
 * When a service behind the gateway can't be reached or answers too late, the browser gets one clear answer.
 * It keeps the student's answer and sends it again; the server recognises an answer that it already has.
 */
@Component
@Order(-2)
class NoAnswerHandler implements ErrorWebExceptionHandler {
    private static final Logger log = LoggerFactory.getLogger(NoAnswerHandler.class);

    @Override
    public Mono<Void> handle(ServerWebExchange exchange, Throwable error) {
        if (exchange.getResponse().isCommitted() || !isNoAnswer(error)) return Mono.error(error);
        log.warn("no answer from the service behind the gateway: {}", error.toString());
        exchange.getResponse().getHeaders().set(HttpHeaders.RETRY_AFTER, "5");
        return Answers.write(exchange, HttpStatus.SERVICE_UNAVAILABLE, "UNAVAILABLE", "the service did not answer; try again shortly");
    }

    private static boolean isNoAnswer(Throwable error) {
        return error instanceof IOException
                || error instanceof ResponseStatusException status && status.getStatusCode() == HttpStatus.GATEWAY_TIMEOUT;
    }
}
