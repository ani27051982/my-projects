// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import dev.animesh.crewops.ops.domain.RiskBoard;
import dev.animesh.crewops.ops.service.RiskBoardReader;

@RestController
@RequestMapping("/api/v1/risks")
public class RiskController {

    private final RiskBoardReader reader;

    public RiskController(RiskBoardReader reader) {
        this.reader = reader;
    }

    @GetMapping
    public RiskBoard risks() {
        return reader.latest();
    }
}
