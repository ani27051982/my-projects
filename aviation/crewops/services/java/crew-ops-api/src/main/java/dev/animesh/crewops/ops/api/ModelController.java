// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import dev.animesh.crewops.ops.domain.ModelInfo;
import dev.animesh.crewops.ops.service.ModelRegistry;

/** Which model version is champion; answers with the last known version when MLflow is down. */
@RestController
@RequestMapping("/api/v1/models")
public class ModelController {

    private final ModelRegistry models;

    public ModelController(ModelRegistry models) {
        this.models = models;
    }

    @GetMapping("/{name}/champion")
    public ModelInfo champion(@PathVariable String name) {
        return models.champion(name);
    }
}
