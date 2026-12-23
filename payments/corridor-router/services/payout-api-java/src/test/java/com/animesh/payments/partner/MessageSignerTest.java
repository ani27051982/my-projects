// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.PublicKey;
import java.security.Security;
import java.security.Signature;
import java.util.Base64;
import java.util.List;
import java.util.Optional;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.core.io.DefaultResourceLoader;
import org.springframework.util.FileSystemUtils;

class MessageSignerTest {
    private static final Base64.Encoder URL = Base64.getUrlEncoder().withoutPadding();
    @TempDir
    private Path folder;

    static boolean verifies(PublicKey key, String jws, String body) throws Exception {
        String[] parts = jws.split("\\.", -1);
        assertThat(parts).hasSize(3);
        assertThat(parts[1]).as("the body is detached").isEmpty();
        Signature check = Signature.getInstance("SHA256withRSA");
        check.initVerify(key);
        check.update((parts[0] + "." + URL.encodeToString(body.getBytes(StandardCharsets.UTF_8)))
                .getBytes(StandardCharsets.US_ASCII));
        return check.verify(Base64.getUrlDecoder().decode(parts[2]));
    }

    private static MessageSigner load(String type, String location, String alias) {
        return MessageSigner.load(new PartnerProperties.Signing(type, location, TestKeys.PASSWORD, alias),
                new DefaultResourceLoader());
    }

    @Test
    void signsWithAKeyFromAFile() throws Exception {
        Path store = TestKeys.keyStore(folder, "corridor-signing");
        String jws = load("PKCS12", store.toUri().toString(), "corridor-signing").sign("<Document>é</Document>");
        PublicKey key = KeyStore.getInstance(store.toFile(), TestKeys.PASSWORD.toCharArray())
                .getCertificate("corridor-signing").getPublicKey();
        assertThat(verifies(key, jws, "<Document>é</Document>")).isTrue();
        assertThat(verifies(key, jws, "<Document>changed</Document>")).isFalse();
        assertThat(new String(Base64.getUrlDecoder().decode(jws.split("\\.")[0]), StandardCharsets.UTF_8))
                .contains("RS256").contains("corridor-signing");
    }

    @Test
    void refusesAMissingKeyOrFile() {
        Path store = TestKeys.keyStore(folder, "someone-else");
        String location = store.toUri().toString();
        assertThatThrownBy(() -> load("PKCS12", location, "corridor-signing"))
                .isInstanceOf(IllegalStateException.class).hasRootCauseMessage("No private key called corridor-signing");
        assertThatThrownBy(() -> load("PKCS12", folder.resolve("none.p12").toUri().toString(), "x"))
                .hasMessageContaining("signing key x");
        assertThat(new PartnerProperties.Signing(null, "x", null, "a").type()).isEqualTo("PKCS12");
    }

    /** SoftHSM is a hardware security module in software: the key is made inside it and cannot leave. */
    @Test
    void signsInsideAHardwareSecurityModule() throws Exception {
        Optional<Path> library = List.of("/usr/lib/softhsm/libsofthsm2.so", "/opt/homebrew/lib/softhsm/libsofthsm2.so")
                .stream().map(Path::of).filter(Files::exists).findFirst();
        Assumptions.assumeTrue(library.isPresent(), "SoftHSM is not installed (apt-get install softhsm2)");
        // The library finds its configuration through an environment variable, which pom.xml sets.
        Path conf = Path.of(System.getenv("SOFTHSM2_CONF"));
        FileSystemUtils.deleteRecursively(conf.getParent());
        Path tokens = Files.createDirectories(conf.resolveSibling("tokens"));
        Files.writeString(conf, "directories.tokendir = " + tokens + "\n");
        String label = "corridor-" + System.nanoTime();
        TestKeys.run("softhsm2-util", "--init-token", "--free", "--label", label, "--pin", TestKeys.PASSWORD,
                "--so-pin", TestKeys.PASSWORD);
        Path pkcs11 = Files.writeString(folder.resolve("pkcs11.cfg"),
                "name = " + label + "\nlibrary = " + library.get() + "\nslotListIndex = 0\n");
        TestKeys.run("keytool", "-genkeypair", "-alias", "corridor-signing", "-keyalg", "RSA", "-keysize", "2048",
                "-storetype", "PKCS11", "-keystore", "NONE", "-storepass", TestKeys.PASSWORD, "-dname", "CN=hsm",
                "-providerClass", "sun.security.pkcs11.SunPKCS11", "-providerArg", pkcs11.toString());
        String jws = load("PKCS11", pkcs11.toString(), "corridor-signing").sign("body");
        var provider = Security.getProvider("SunPKCS11").configure(pkcs11.toString());
        KeyStore hsm = KeyStore.getInstance("PKCS11", provider);
        hsm.load(null, TestKeys.PASSWORD.toCharArray());
        assertThat(verifies(hsm.getCertificate("corridor-signing").getPublicKey(), jws, "body")).isTrue();
        assertThat(hsm.getKey("corridor-signing", null).getEncoded()).as("the key cannot be read out").isNull();
    }
}
