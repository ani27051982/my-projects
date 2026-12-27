// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.animesh.payments.TestFixtures;
import com.animesh.payments.partner.PartnerResult.Status;
import com.animesh.payments.payout.Payout;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpsConfigurator;
import com.sun.net.httpserver.HttpsParameters;
import com.sun.net.httpserver.HttpsServer;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.io.IOException;
import java.math.BigDecimal;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.PublicKey;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Executors;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.ssl.DefaultSslBundleRegistry;
import org.springframework.boot.ssl.SslBundle;
import org.springframework.boot.ssl.SslStoreBundle;
import org.springframework.core.io.DefaultResourceLoader;
import org.springframework.web.client.RestClient;

/** The real connector against a partner that demands a client certificate, over real TLS. */
class HttpPartnerAdapterTest {
    private static final String REPORT = "<Document xmlns=\"urn:iso:std:iso:20022:tech:xsd:pacs.002.001.10\">"
            + "<FIToFIPmtStsRpt><TxInfAndSts><TxSts>%s</TxSts>%s</TxInfAndSts></FIToFIPmtStsRpt></Document>";
    @TempDir
    private static Path folder;
    private static Path client;
    private static Path clientTrust;
    private static Path partner;
    private static Path partnerTrust;
    private HttpsServer server;
    private String url;
    private final List<String> seen = new CopyOnWriteArrayList<>();
    private volatile PublicKey clientKey;
    private volatile int code = 200;
    private volatile String answer = "";
    private volatile long delay;
    private volatile boolean hangUp;

    private static synchronized void keys() {
        if (client == null) {
            client = TestKeys.keyStore(folder, "corridor-signing");
            clientTrust = TestKeys.trust(folder, client, "corridor-signing");
            partner = TestKeys.keyStore(folder, "partner");
            partnerTrust = TestKeys.trust(folder, partner, "partner");
        }
    }

    private static KeyStore open(Path store) throws Exception {
        return KeyStore.getInstance(store.toFile(), TestKeys.PASSWORD.toCharArray());
    }

    @BeforeEach
    void startPartner() throws Exception {
        keys();
        clientKey = open(client).getCertificate("corridor-signing").getPublicKey();
        KeyManagerFactory own = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        own.init(open(partner), TestKeys.PASSWORD.toCharArray());
        TrustManagerFactory trusted = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        trusted.init(open(clientTrust));
        SSLContext tls = SSLContext.getInstance("TLS");
        tls.init(own.getKeyManagers(), trusted.getTrustManagers(), null);
        server = HttpsServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.setHttpsConfigurator(new HttpsConfigurator(tls) {
            @Override
            public void configure(HttpsParameters parameters) {
                var ssl = tls.getDefaultSSLParameters();
                ssl.setNeedClientAuth(true);
                parameters.setSSLParameters(ssl);
            }
        });
        server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
        server.createContext("/", this::answer);
        server.start();
        url = "https://localhost:" + server.getAddress().getPort() + "/atlas";
    }

    @AfterEach
    void stopPartner() {
        server.stop(0);
    }

    private void answer(HttpExchange exchange) throws IOException {
        String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        String path = exchange.getRequestURI().getPath();
        String signed = body.isEmpty() ? path.replaceAll(".*/payments/([^/]+).*", "$1") : body;
        try {
            seen.add(exchange.getRequestMethod() + " " + path + " signed="
                    + MessageSignerTest.verifies(clientKey,
                            exchange.getRequestHeaders().getFirst(HttpPartnerAdapter.SIGNATURE), signed));
            Thread.sleep(delay);
        } catch (Exception error) {
            seen.add(error.toString());
        }
        if (hangUp) {
            exchange.close(); // the partner took the message and the connection broke
            return;
        }
        byte[] bytes = answer.getBytes(StandardCharsets.UTF_8);
        exchange.sendResponseHeaders(code, bytes.length == 0 ? -1 : bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    private GuardedPartnerAdapter adapter(String address, String bundle) {
        DefaultSslBundleRegistry bundles = new DefaultSslBundleRegistry();
        try {
            bundles.registerBundle("partners", SslBundle.of(SslStoreBundle.of(open(client), TestKeys.PASSWORD,
                    open(partnerTrust))));
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
        PartnerProperties settings = new PartnerProperties("http", Map.of("atlas-bank", address), bundle,
                new PartnerProperties.Signing("PKCS12", client.toUri().toString(), TestKeys.PASSWORD,
                        "corridor-signing"), Duration.ofMillis(700), Duration.ofMillis(700), 0, 0, null, null);
        return new PartnerConfiguration().partnerAdapter(settings, TestFixtures.properties(),
                CircuitBreakerRegistry.ofDefaults(), BulkheadRegistry.ofDefaults(), RestClient.builder(), bundles,
                new DefaultResourceLoader());
    }

    private static Pacs008Message message() {
        return new Pacs008Mapper().map(new Payout("m", "k", "h", BigDecimal.TEN, "INR", "EUR", null, "GOLD", "Asha",
                "ACC", Instant.EPOCH), 1, Instant.EPOCH);
    }

    private void says(String status, String rest) {
        code = 200;
        answer = REPORT.formatted(status, rest);
    }

    @Test
    void sendsSignedMessagesOverMutualTls() {
        try (GuardedPartnerAdapter adapter = adapter(url, "partners")) {
            Pacs008Message message = message();
            says("ACSC", "<ClrSysRef>REF-1</ClrSysRef>");
            PartnerResult paid = adapter.send("atlas-bank", message);
            assertThat(paid.status()).isEqualTo(Status.SETTLED);
            assertThat(paid.reference()).isEqualTo("REF-1");
            assertThat(adapter.status("atlas-bank", message.messageId()).settled()).isTrue();
            says("CANC", "");
            assertThat(adapter.cancel("atlas-bank", message.messageId()).status()).isEqualTo(Status.SOFT_FAILED);
            assertThat(seen).containsExactly("POST /atlas/payments signed=true",
                    "GET /atlas/payments/" + message.messageId() + " signed=true",
                    "POST /atlas/payments/" + message.messageId() + "/cancel signed=true");
        }
    }

    @Test
    void refusalsKeepTheirReason() {
        try (GuardedPartnerAdapter adapter = adapter(url, "partners")) {
            says("RJCT", "<StsRsnInf><Rsn><Cd>AC04</Cd></Rsn><AddtlInf>Account closed</AddtlInf></StsRsnInf>");
            PartnerResult closed = adapter.send("atlas-bank", message());
            assertThat(closed.status()).isEqualTo(Status.HARD_FAILED);
            assertThat(closed.reasonText()).isEqualTo("Account closed");
            says("RJCT", "<StsRsnInf><Rsn><Cd>TM01</Cd></Rsn></StsRsnInf>");
            assertThat(adapter.send("atlas-bank", message())).extracting(PartnerResult::status,
                    PartnerResult::reasonText).containsExactly(Status.SOFT_FAILED, "TM01");
            says("RJCT", "");
            assertThat(adapter.send("atlas-bank", message()).reasonText()).isEqualTo("Rejected, no reason given");
            says("ACSP", "");
            assertThat(adapter.send("atlas-bank", message()).status()).isEqualTo(Status.UNKNOWN);
            // The report may repeat the original payment, whose codes are no reason for a refusal.
            says("RJCT", "<StsRsnInf><Rsn><Cd>TM01</Cd></Rsn><AddtlInf>Busy</AddtlInf></StsRsnInf>"
                    + "<OrgnlTxRef><PmtTpInf><SvcLvl><Cd>SEPA</Cd></SvcLvl></PmtTpInf></OrgnlTxRef>");
            assertThat(adapter.send("atlas-bank", message())).extracting(PartnerResult::status,
                    PartnerResult::reasonText).containsExactly(Status.SOFT_FAILED, "Busy");
            says("RJCT", "<StsRsnInf><Rsn><Cd>AC04</Cd></Rsn><AddtlInf>" + "x".repeat(600)
                    + "</AddtlInf></StsRsnInf>");
            assertThat(adapter.send("atlas-bank", message()).reasonText()).as("what the table holds").hasSize(500);
            says("ACSC", "<ClrSysRef>" + "r".repeat(80) + "</ClrSysRef>");
            assertThat(adapter.send("atlas-bank", message()).reference()).hasSize(64);
            says("ACSP", "");
            answer = "<not xml";
            assertThat(adapter.send("atlas-bank", message()).status()).isEqualTo(Status.UNKNOWN);
            answer = "";
            assertThat(adapter.send("atlas-bank", message()).status()).isEqualTo(Status.UNKNOWN);
        }
    }

    @Test
    void externalEntitiesInAnAnswerAreNotRead() {
        assertThat(Pacs002.parse("<!DOCTYPE d [<!ENTITY x SYSTEM \"file:///etc/passwd\">]><d><TxSts>&x;</TxSts></d>")
                .toResult(1).status()).isEqualTo(Status.UNKNOWN);
        assertThat(Pacs002.parse("<d><TxSts>ACCC</TxSts><Other/></d>").toResult(1).status()).isEqualTo(Status.SETTLED);
    }

    @Test
    void statusCodesTellNotPaidFromUnknown() {
        try (GuardedPartnerAdapter adapter = adapter(url, "partners")) {
            Map<Integer, Status> expected = Map.of(401, Status.SOFT_FAILED, 403, Status.SOFT_FAILED,
                    429, Status.SOFT_FAILED, 503, Status.UNKNOWN, 400, Status.HARD_FAILED,
                    422, Status.HARD_FAILED, 500, Status.UNKNOWN, 502, Status.UNKNOWN, 504, Status.UNKNOWN);
            expected.forEach((http, status) -> {
                code = http;
                assertThat(adapter.send("atlas-bank", message()).status()).as("HTTP " + http).isEqualTo(status);
            });
            code = 404;
            assertThat(adapter.status("atlas-bank", "m-1").status()).isEqualTo(Status.NOT_FOUND);
            code = 503;
            assertThat(adapter.status("atlas-bank", "m-1").status()).isEqualTo(Status.UNKNOWN);
        }
    }

    @Test
    void onlyAFailedConnectionCountsAsNotSent() throws IOException {
        int closedPort;
        try (ServerSocket socket = new ServerSocket(0)) {
            closedPort = socket.getLocalPort();
        }
        try (GuardedPartnerAdapter nobody = adapter("https://localhost:" + closedPort, "partners");
                GuardedPartnerAdapter adapter = adapter(url, "partners");
                GuardedPartnerAdapter noCertificate = adapter(url, "")) {
            assertThat(nobody.send("atlas-bank", message()).status()).isEqualTo(Status.SOFT_FAILED);
            assertThat(nobody.status("atlas-bank", "m").status()).isEqualTo(Status.UNKNOWN);
            hangUp = true;
            assertThat(adapter.send("atlas-bank", message()).status()).isEqualTo(Status.UNKNOWN);
            hangUp = false;
            delay = 1500;
            assertThat(adapter.send("atlas-bank", message()).status()).isEqualTo(Status.UNKNOWN);
            delay = 0;
            int before = seen.size();
            assertThat(noCertificate.send("atlas-bank", message()).conclusive()).isFalse();
            assertThat(seen).as("a caller without our certificate reaches nothing").hasSize(before);
            assertThat(adapter.send("unlisted", message()).status()).isEqualTo(Status.SOFT_FAILED);
        }
    }

    @Test
    void everyKindOfFailedConnectionIsRecognised() {
        assertThat(HttpPartnerAdapter.neverConnected(new IOException(new java.net.UnknownHostException("x")))).isTrue();
        assertThat(HttpPartnerAdapter.neverConnected(new java.net.http.HttpConnectTimeoutException("x"))).isTrue();
        assertThat(HttpPartnerAdapter.neverConnected(new java.net.http.HttpTimeoutException("x"))).isFalse();
        RestClient broken = RestClient.builder().requestInterceptor((request, body, next) -> {
            throw new org.springframework.web.client.RestClientException("unreadable");
        }).build();
        MessageSigner signer = MessageSigner.load(new PartnerProperties.Signing("PKCS12", client.toUri().toString(),
                TestKeys.PASSWORD, "corridor-signing"), new DefaultResourceLoader());
        assertThat(new HttpPartnerAdapter(Map.of("p", "http://localhost"), broken, broken, signer)
                .send("p", message()).status()).isEqualTo(Status.UNKNOWN);
    }

    @Test
    void anUnknownModeStopsTheStart() {
        PartnerProperties settings = new PartnerProperties("fax", null, null, null, null, null, 0, 0, null, null);
        assertThatThrownBy(() -> new PartnerConfiguration().partnerAdapter(settings, TestFixtures.properties(),
                null, null, null, null, null)).hasMessageContaining("fax");
        assertThat(new PartnerProperties(" ", null, null, null, null, null, 0, 0, null, null).mode())
                .isEqualTo("simulated");
    }
}
