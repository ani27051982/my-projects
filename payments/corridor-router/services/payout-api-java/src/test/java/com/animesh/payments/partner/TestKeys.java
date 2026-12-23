// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;

/** Makes throwaway key stores with the JDK's keytool, so no key is ever kept in the repository. */
final class TestKeys {
    static final String PASSWORD = "changeit";

    private TestKeys() {
    }

    static Path keyStore(Path folder, String alias) {
        Path store = folder.resolve(alias + ".p12");
        run("keytool", "-genkeypair", "-alias", alias, "-keyalg", "RSA", "-keysize", "2048", "-storetype", "PKCS12",
                "-keystore", store.toString(), "-storepass", PASSWORD, "-dname", "CN=" + alias, "-ext",
                "SAN=dns:localhost,ip:127.0.0.1", "-validity", "2");
        return store;
    }

    static Path trust(Path folder, Path keyStore, String alias) {
        Path certificate = folder.resolve(alias + ".pem");
        run("keytool", "-exportcert", "-rfc", "-alias", alias, "-keystore", keyStore.toString(), "-storepass",
                PASSWORD, "-file", certificate.toString());
        Path store = folder.resolve(alias + "-trust.p12");
        run("keytool", "-importcert", "-noprompt", "-alias", alias, "-storetype", "PKCS12", "-keystore",
                store.toString(), "-storepass", PASSWORD, "-file", certificate.toString());
        return store;
    }

    static void run(String... command) {
        List<String> full = new ArrayList<>(List.of(command));
        if (command[0].equals("keytool")) {
            full.set(0, Path.of(System.getProperty("java.home"), "bin", "keytool").toString());
        }
        try {
            Path log = Files.createTempFile("cmd", ".log");
            Process process = new ProcessBuilder(full).redirectErrorStream(true).redirectOutput(log.toFile()).start();
            if (process.waitFor() != 0) {
                throw new IllegalStateException(full + " failed: " + Files.readString(log));
            }
        } catch (IOException error) {
            throw new IllegalStateException(error);
        } catch (InterruptedException stopped) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(stopped);
        }
    }
}
