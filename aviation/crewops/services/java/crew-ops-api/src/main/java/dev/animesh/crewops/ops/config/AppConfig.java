// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.config;

import java.time.Clock;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import org.springframework.boot.restclient.RestClientCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.listener.CommonErrorHandler;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;
import org.springframework.web.client.RestClient;

import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.messaging.ConsumerErrors;
import dev.animesh.crewops.common.web.CorrelationIdFilter;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import io.github.resilience4j.retry.RetryRegistry;
import io.github.resilience4j.timelimiter.TimeLimiterRegistry;
import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.ops.client.HttpRosterGateway;
import dev.animesh.crewops.ops.client.MlflowClient;
import dev.animesh.crewops.ops.client.ResilientRosterGateway;
import dev.animesh.crewops.ops.client.RestMlflowClient;
import dev.animesh.crewops.ops.client.RosterCredentials;
import dev.animesh.crewops.ops.client.RosterGateway;
import dev.animesh.crewops.ops.domain.UpstreamException;
import dev.animesh.crewops.ops.service.ModelRegistry;

/**
 * Outbound clients. The Resilience4j instances (roster-service, roster-service-read,
 * roster-service-apply, mlflow) are configured under resilience4j.* in application.yml and their
 * state is exported to /actuator/prometheus and /actuator/circuitbreakers.
 */
@Configuration(proxyBeanMethods = false)
@EnableScheduling
public class AppConfig {

    public static final String ROSTER = "roster-service";
    public static final String MLFLOW = "mlflow";

    @Bean
    Clock clock() {
        return Clock.systemUTC();
    }

    /**
     * A thread for each timer. The usual single one would stand still while the outbox waits for a Kafka or an
     * MLflow that is away, and unanswered scenarios have to expire in time.
     */
    @Bean
    ThreadPoolTaskScheduler taskScheduler() {
        ThreadPoolTaskScheduler scheduler = new ThreadPoolTaskScheduler();
        scheduler.setPoolSize(3);
        scheduler.setThreadNamePrefix("timer-");
        return scheduler;
    }

    /** Outages (roster-service included) are waited out, unreadable events go to {@code <topic>.dlq}. */
    @Bean
    CommonErrorHandler consumerErrors(KafkaTemplate<String, String> kafka, MeterRegistry meters) {
        return ConsumerErrors.handler(kafka, meters, "crew-ops-api", List.of(UpstreamException.class),
                Topics.RISK_ITEMS, Topics.RECOVERY_OPTIONS, Topics.BRIEFING_READY);
    }

    /** Runs roster-service calls under the time limiter; one virtual thread per call. */
    @Bean(destroyMethod = "close")
    ExecutorService outboundCalls() {
        return Executors.newVirtualThreadPerTaskExecutor();
    }

    @Bean
    RosterGateway rosterGateway(RestClient.Builder builder, OpsProperties props, CircuitBreakerRegistry breakers,
                                BulkheadRegistry bulkheads, TimeLimiterRegistry timeLimiters, RetryRegistry retries,
                                ExecutorService outboundCalls) {
        RestClient.Builder roster = builder.clone().requestInterceptor(switch (props.rosterAuth().mode()) {
            case CLIENT_CREDENTIALS -> RosterCredentials.clientCredentials(props.rosterAuth());
            case SERVICE_TOKEN -> RosterCredentials.serviceToken(props.rosterServiceToken());
        });
        RosterGateway http = new HttpRosterGateway(roster, props.rosterBaseUrl(), null);
        return new ResilientRosterGateway(http, breakers.circuitBreaker(ROSTER), bulkheads.bulkhead(ROSTER),
                timeLimiters.timeLimiter(ROSTER), retries.retry(ROSTER), outboundCalls);
    }

    @Bean
    MlflowClient mlflowClient(RestClient.Builder builder, OpsProperties props, Clock clock) {
        return new RestMlflowClient(builder.clone(), props.mlflowBaseUrl(), clock);
    }

    @Bean
    ModelRegistry modelRegistry(MlflowClient mlflow, CircuitBreakerRegistry breakers, Clock clock) {
        return new ModelRegistry(mlflow, breakers.circuitBreaker(MLFLOW), clock);
    }

    /** Every outbound call names this service and carries the request's correlation id. */
    @Bean
    RestClientCustomizer userAgent() {
        return b -> b.defaultHeader("User-Agent", "crew-ops-api").requestInterceptor((request, body, execution) -> {
            String id = CorrelationIdFilter.current();
            if (id != null && !request.getHeaders().containsHeader(CorrelationIdFilter.HEADER)) {
                request.getHeaders().set(CorrelationIdFilter.HEADER, id);
            }
            return execution.execute(request, body);
        });
    }
}
