// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway;

import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.NoSuchAlgorithmException;
import java.security.interfaces.RSAPrivateKey;
import java.security.interfaces.RSAPublicKey;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import java.util.Map;

import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jose.jwk.JWKSet;
import com.nimbusds.jose.jwk.RSAKey;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;

/** Signs Keycloak-shaped tokens with a key the test publishes as the realm's JWKS. */
final class Tokens {

    static final String ISSUER = "http://keycloak.test/realms/crewops";
    private static final String KID = "test-key";

    private final KeyPair realmKey = rsa();
    private final KeyPair strangerKey = rsa();

    String jwks() {
        return new JWKSet(new RSAKey.Builder((RSAPublicKey) realmKey.getPublic()).keyID(KID).build()).toString();
    }

    String valid(String subject) {
        return sign(realmKey, subject, ISSUER, Instant.now().plusSeconds(300));
    }

    String expired(String subject) {
        return sign(realmKey, subject, ISSUER, Instant.now().minusSeconds(600));
    }

    String wrongIssuer(String subject) {
        return sign(realmKey, subject, "http://evil.test/realms/crewops", Instant.now().plusSeconds(300));
    }

    String signedByStranger(String subject) {
        return sign(strangerKey, subject, ISSUER, Instant.now().plusSeconds(300));
    }

    private static String sign(KeyPair key, String subject, String issuer, Instant expires) {
        JWTClaimsSet claims = new JWTClaimsSet.Builder()
                .subject(subject).issuer(issuer)
                .issueTime(Date.from(expires.minusSeconds(900))).expirationTime(Date.from(expires))
                .claim("realm_access", Map.of("roles", List.of("controller")))
                .build();
        SignedJWT jwt = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.RS256).keyID(KID).build(), claims);
        try {
            jwt.sign(new RSASSASigner((RSAPrivateKey) key.getPrivate()));
        } catch (JOSEException e) {
            throw new IllegalStateException(e);
        }
        return jwt.serialize();
    }

    private static KeyPair rsa() {
        try {
            KeyPairGenerator g = KeyPairGenerator.getInstance("RSA");
            g.initialize(2048);
            return g.generateKeyPair();
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
