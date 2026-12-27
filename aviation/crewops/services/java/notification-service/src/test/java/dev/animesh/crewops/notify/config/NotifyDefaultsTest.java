// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.config;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.config.YamlPropertiesFactoryBean;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.io.ClassPathResource;

/** What the service does when nothing is configured. */
class NotifyDefaultsTest {

    @Test
    void withoutASecretNoServiceTokenOpensTheDoor() {
        YamlPropertiesFactoryBean yaml = new YamlPropertiesFactoryBean();
        yaml.setResources(new ClassPathResource("application.yml"));
        var properties = yaml.getObject();
        assertThat(properties).isNotNull();
        String token = new StandardEnvironment().resolvePlaceholders(properties.getProperty("crewops.notify.service-token"));
        assertThat(token).isEmpty();
        assertThat(properties.getProperty("crewops.notify.service-token-enabled")).isEqualTo("${SERVICE_TOKEN_ENABLED:false}");
    }
}
