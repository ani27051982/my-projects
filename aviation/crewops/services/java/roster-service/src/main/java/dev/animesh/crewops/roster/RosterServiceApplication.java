// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@ConfigurationPropertiesScan
@EnableScheduling
public class RosterServiceApplication {

    public static void main(String[] args) {
        SpringApplication.run(RosterServiceApplication.class, args);
    }
}
