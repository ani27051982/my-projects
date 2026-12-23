// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

import org.springframework.http.client.ClientHttpRequestInterceptor;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.http.converter.FormHttpMessageConverter;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.authority.AuthorityUtils;
import org.springframework.security.oauth2.client.AuthorizedClientServiceOAuth2AuthorizedClientManager;
import org.springframework.security.oauth2.client.InMemoryOAuth2AuthorizedClientService;
import org.springframework.security.oauth2.client.OAuth2AuthorizedClientProviderBuilder;
import org.springframework.security.oauth2.client.endpoint.RestClientClientCredentialsTokenResponseClient;
import org.springframework.security.oauth2.client.http.OAuth2ErrorResponseErrorHandler;
import org.springframework.security.oauth2.client.registration.ClientRegistration;
import org.springframework.security.oauth2.client.registration.InMemoryClientRegistrationRepository;
import org.springframework.security.oauth2.client.web.client.OAuth2ClientHttpRequestInterceptor;
import org.springframework.security.oauth2.core.AuthorizationGrantType;
import org.springframework.security.oauth2.core.ClientAuthenticationMethod;
import org.springframework.security.oauth2.core.http.converter.OAuth2AccessTokenResponseHttpMessageConverter;
import org.springframework.web.client.RestClient;

import dev.animesh.crewops.common.security.ServiceTokenFilter;
import dev.animesh.crewops.ops.config.OpsProperties.RosterAuth;

/**
 * How crew-ops-api proves who it is to roster-service.
 * <ul>
 *   <li>{@link #clientCredentials(RosterAuth)}: an OAuth2 client-credentials token from Keycloak for the
 *       service account of client crew-ops-api (realm role scheduler), cached until shortly before it
 *       expires. The client authenticates with its secret, or with a Kubernetes projected service
 *       account token sent as a JWT client assertion, so no static secret is shared at all.</li>
 *   <li>{@link #serviceToken(String)}: the old shared X-Service-Token, kept for local Compose only.</li>
 * </ul>
 */
public final class RosterCredentials {

    public static final String REGISTRATION = "roster-service";
    static final String JWT_BEARER = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer";
    private static final Authentication SELF = new AnonymousAuthenticationToken("crew-ops-api", "crew-ops-api",
            AuthorityUtils.createAuthorityList("ROLE_SERVICE"));

    private RosterCredentials() {
    }

    public static ClientHttpRequestInterceptor serviceToken(String token) {
        if (token == null || token.isBlank()) {
            throw new IllegalStateException("crewops.ops.roster-service-token (SERVICE_TOKEN) is required in SERVICE_TOKEN mode");
        }
        return (request, body, execution) -> {
            request.getHeaders().set(ServiceTokenFilter.HEADER, token);
            return execution.execute(request, body);
        };
    }

    public static ClientHttpRequestInterceptor clientCredentials(RosterAuth auth) {
        if (auth.tokenUri() == null || auth.tokenUri().isBlank()) {
            throw new IllegalStateException("crewops.ops.roster-auth.token-uri (OIDC_TOKEN_URI) is required in CLIENT_CREDENTIALS mode");
        }
        boolean assertion = auth.clientAssertionFile() != null && !auth.clientAssertionFile().isBlank();
        ClientRegistration.Builder registration = ClientRegistration.withRegistrationId(REGISTRATION)
                .tokenUri(auth.tokenUri())
                .clientId(auth.clientId())
                .authorizationGrantType(AuthorizationGrantType.CLIENT_CREDENTIALS)
                .clientAuthenticationMethod(assertion ? ClientAuthenticationMethod.NONE
                        : ClientAuthenticationMethod.CLIENT_SECRET_BASIC);
        if (!assertion) {
            registration.clientSecret(auth.clientSecret());
        }
        if (auth.scope() != null && !auth.scope().isBlank()) {
            registration.scope(auth.scope().split("[ ,]+"));
        }

        RestClientClientCredentialsTokenResponseClient tokens = new RestClientClientCredentialsTokenResponseClient();
        tokens.setRestClient(tokenClient(auth));
        if (assertion) {
            Path file = Path.of(auth.clientAssertionFile());
            tokens.setParametersCustomizer(params -> {
                params.set("client_id", auth.clientId());
                params.set("client_assertion_type", JWT_BEARER);
                params.set("client_assertion", read(file));
            });
        }

        var clients = new InMemoryClientRegistrationRepository(registration.build());
        var manager = new AuthorizedClientServiceOAuth2AuthorizedClientManager(clients,
                new InMemoryOAuth2AuthorizedClientService(clients));
        manager.setAuthorizedClientProvider(OAuth2AuthorizedClientProviderBuilder.builder()
                .clientCredentials(c -> c.accessTokenResponseClient(tokens)).build());

        OAuth2ClientHttpRequestInterceptor interceptor = new OAuth2ClientHttpRequestInterceptor(manager);
        interceptor.setClientRegistrationIdResolver(request -> REGISTRATION);
        // One token for the service, whoever the console user is and whichever thread makes the call.
        interceptor.setPrincipalResolver(request -> SELF);
        return interceptor;
    }

    private static RestClient tokenClient(RosterAuth auth) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(auth.timeout());
        factory.setReadTimeout(auth.timeout());
        List<HttpMessageConverter<?>> converters = List.of(new FormHttpMessageConverter(),
                new OAuth2AccessTokenResponseHttpMessageConverter());
        return RestClient.builder().requestFactory(factory).messageConverters(converters)
                .defaultStatusHandler(new OAuth2ErrorResponseErrorHandler()).build();
    }

    static String read(Path file) {
        try {
            return Files.readString(file, StandardCharsets.UTF_8).strip();
        } catch (IOException e) {
            throw new UncheckedIOException("cannot read the client assertion " + file, e);
        }
    }
}
