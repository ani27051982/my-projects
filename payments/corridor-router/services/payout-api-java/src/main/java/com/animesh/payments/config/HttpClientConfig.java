// Author: Animesh Kumar Dubey
package com.animesh.payments.config;

import com.animesh.payments.webhook.WebhookProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.client.RestClient;

/** A RestClient for the route policy service with short timeouts: routing must stay fast. */
@Configuration
public class HttpClientConfig {
    @Bean
    RestClient policyRestClient(RestClient.Builder builder, CorridorProperties properties) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(properties.policy().timeout());
        factory.setReadTimeout(properties.policy().timeout());
        return builder.baseUrl(properties.policy().baseUrl()).requestFactory(factory).build();
    }

    /** A separate client for merchant webhooks, so a slow merchant cannot affect routing calls. */
    @Bean
    RestClient webhookRestClient(RestClient.Builder builder, WebhookProperties webhooks) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(webhooks.timeout());
        factory.setReadTimeout(webhooks.timeout());
        return builder.requestFactory(factory).build();
    }
}
