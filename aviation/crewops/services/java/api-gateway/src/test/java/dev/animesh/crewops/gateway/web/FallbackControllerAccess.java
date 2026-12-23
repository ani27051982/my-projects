// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.web;

/** Opens package-private helpers to tests in other packages. */
public final class FallbackControllerAccess {

    private FallbackControllerAccess() {
    }

    public static String reason(Throwable cause) {
        return FallbackController.reason(cause);
    }
}
