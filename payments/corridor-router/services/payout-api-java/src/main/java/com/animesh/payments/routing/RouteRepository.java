// Author: Animesh Kumar Dubey
package com.animesh.payments.routing;

import java.math.BigDecimal;
import java.util.Comparator;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;

public interface RouteRepository extends JpaRepository<RouteEntity, String> {
    /** Routes that serve this corridor and amount, in a stable order. */
    default List<RouteEntity> allowedRoutes(String corridor, BigDecimal amount) {
        return findAll().stream()
                .filter(route -> route.serves(corridor, amount))
                .sorted(Comparator.comparing(RouteEntity::getRouteId))
                .toList();
    }
}
