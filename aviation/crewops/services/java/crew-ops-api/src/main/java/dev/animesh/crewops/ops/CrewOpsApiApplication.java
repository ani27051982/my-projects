// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;

@SpringBootApplication
@ConfigurationPropertiesScan
public class CrewOpsApiApplication {

    public static void main(String[] args) {
        SpringApplication.run(CrewOpsApiApplication.class, args);
    }
}
