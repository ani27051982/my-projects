// Author: Animesh Kumar Dubey
package com.animesh.payments.config;

import com.animesh.payments.webhook.WebhookProperties;
import java.time.Duration;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.security.oauth2.client.registration.ClientRegistrationRepository;
import org.springframework.web.client.RestClient;

/** HTTP clients. Each has its own time limits: a client without them can wait for ever. */
@Configuration
public class HttpClientConfig {
    /** Calls the route policy. Routing must stay fast, so the limit is short. */
    @Bean
    RestClient policyRestClient(RestClient.Builder builder, CorridorProperties properties,
            ObjectProvider<ClientRegistrationRepository> registrations) {
        CorridorProperties.Policy policy = properties.policy();
        RestClient.Builder client = builder.baseUrl(policy.baseUrl()).requestFactory(limited(policy.timeout()));
        if (!policy.clientRegistration().isBlank()) {
            client.requestInterceptor(new ServiceIdentity(registrations.getObject(), policy.clientRegistration(),
                    policy.timeout()));
        }
        return client.build();
    }

    /** A separate client for merchant webhooks, so a slow merchant cannot affect routing calls. */
    @Bean
    RestClient webhookRestClient(RestClient.Builder builder, WebhookProperties webhooks) {
        SimpleClientHttpRequestFactory noRedirects = new SimpleClientHttpRequestFactory() {
            @Override
            protected void prepareConnection(java.net.HttpURLConnection connection, String method)
                    throws java.io.IOException {
                super.prepareConnection(connection, method);
                connection.setInstanceFollowRedirects(false); // a receiver may not send us elsewhere
            }
        };
        noRedirects.setConnectTimeout(webhooks.timeout());
        noRedirects.setReadTimeout(webhooks.timeout());
        return builder.requestFactory(noRedirects).build();
    }

    private static SimpleClientHttpRequestFactory limited(Duration timeout) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(timeout);
        factory.setReadTimeout(timeout);
        return factory;
    }
}
