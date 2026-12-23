// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.domain;

import java.time.Instant;

import com.fasterxml.jackson.annotation.JsonIgnore;

import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

/**
 * A message to one crew member about one roster change, stored in MongoDB collection
 * crew_messages. (option_id, crew_id) is unique, so a redelivered event never sends twice.
 */
@Document(CrewMessage.COLLECTION)
public record CrewMessage(@Id @JsonIgnore String id,
                          @Field("message_id") String messageId,
                          @Field("crew_id") String crewId,
                          @Field("option_id") String optionId,
                          @Field("roster_version") long rosterVersion,
                          @Field("text") String text,
                          @Field("channel") String channel,
                          @Field("status") MessageStatus status,
                          @Field("attempts") int attempts,
                          @Field("next_attempt_at") Instant nextAttemptAt,
                          @Field("created_at") Instant createdAt,
                          @Field("sent_at") Instant sentAt,
                          @Field("acked_at") Instant ackedAt,
                          @Field("escalated") boolean escalated) {

    public static final String COLLECTION = "crew_messages";
    public static final String SANDBOX = "sandbox";

    public static CrewMessage pending(String messageId, String crewId, String optionId, long rosterVersion,
                                      String text, Instant now) {
        return new CrewMessage(null, messageId, crewId, optionId, rosterVersion, text, SANDBOX, MessageStatus.PENDING,
                0, now, now, null, null, false);
    }
}
