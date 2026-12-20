// Author: Animesh Kumar Dubey
package com.animesh.payments;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;

/** Entry point of the payout API that owns payouts, compliance and money movement. */
@SpringBootApplication
@ConfigurationPropertiesScan
public class PayoutApiApplication {
    public static void main(String[] args) {
        SpringApplication.run(PayoutApiApplication.class, args);
    }
}
