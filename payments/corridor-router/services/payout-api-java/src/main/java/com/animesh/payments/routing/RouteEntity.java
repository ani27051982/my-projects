// Author: Animesh Kumar Dubey
package com.animesh.payments.routing;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.math.BigDecimal;
import java.util.Arrays;

/** One partner-and-rail combination with its price list and limits. */
@Entity
@Table(name = "route")
public class RouteEntity {
    @Id
    @Column(name = "route_id")
    private String routeId;
    private String partner;
    private String rail;
    private String corridors;
    @Column(name = "fee_bps")
    private BigDecimal feeBps;
    @Column(name = "fixed_fee")
    private BigDecimal fixedFee;
    @Column(name = "nominal_hours")
    private BigDecimal nominalHours;
    @Column(name = "max_amount")
    private BigDecimal maxAmount;
    private boolean active;

    protected RouteEntity() {
    }

    public RouteEntity(String routeId, String partner, String rail, String corridors, BigDecimal feeBps,
            BigDecimal fixedFee, BigDecimal nominalHours, BigDecimal maxAmount, boolean active) {
        this.routeId = routeId;
        this.partner = partner;
        this.rail = rail;
        this.corridors = corridors;
        this.feeBps = feeBps;
        this.fixedFee = fixedFee;
        this.nominalHours = nominalHours;
        this.maxAmount = maxAmount;
        this.active = active;
    }

    public boolean serves(String corridor, BigDecimal amount) {
        return active && amount.compareTo(maxAmount) <= 0
                && Arrays.asList(corridors.split(",")).contains(corridor);
    }

    public RouteCandidate toCandidate() {
        return new RouteCandidate(routeId, partner, rail, feeBps.doubleValue(), fixedFee.doubleValue(),
                nominalHours.doubleValue());
    }

    public String getRouteId() {
        return routeId;
    }

    public String getPartner() {
        return partner;
    }

    public String getRail() {
        return rail;
    }

    public BigDecimal getFeeBps() {
        return feeBps;
    }

    public BigDecimal getFixedFee() {
        return fixedFee;
    }

    public BigDecimal getMaxAmount() {
        return maxAmount;
    }
}
