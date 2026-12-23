// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * @param expireAfter an investigation without a result after this time has failed, and may be started again
 * @param streamPoll  how often a progress stream looks for new steps
 */
@ConfigurationProperties("commerce.investigations")
public record InvestigationProperties(Duration expireAfter, Duration streamPoll) { }
