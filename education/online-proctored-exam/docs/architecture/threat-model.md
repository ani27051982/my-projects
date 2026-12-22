<!-- Author: Animesh Kumar Dubey -->
# Threat model

| Threat | What stands in the way | What remains |
|---|---|---|
| A student pretends to be someone else to the API | Signed tokens, audience check, identity headers dropped. Tested with missing, forged and wrong tokens. | Nobody checks who sits at the computer |
| A user of one tenant reads another's data | Every query has the tenant from the token | Reviewers see every case in their tenant |
| A student reads the solutions | `correct_option` is left out of every answer to a student | Other students can still pass on questions |
| A delayed or repeated request destroys an answer | Rising sequence, idempotency key, unique indexes | |
| More time through a wrong clock or a reload | The server owns the deadline | |
| A changed browser sends good-looking measurements | Ranges and elapsed time are checked. A person decides. | It can't be prevented on a computer that the student controls |
| An honest student is accused | Consent, accommodations, unusable readings count zero, reasons are exact, a written decision, an appeal to a second person | The model was never tested with real students |
| Measurements leak | No pictures, sound or keys exist on the server. Deletion after 30 days, only IDs in events and logs. | Seconds of looking away are personal data too. Encrypt the disks and backups. |
| Script injection in answers, statements or policies | React escapes text. A strict content security policy allows only the app's own scripts. | |
| Written instructions hidden in a policy document | Search only returns passages. No language model reads them. | |
| An event is lost or a bad message blocks the queue | Outbox in the same transaction, leases, retries, dead letter topics, alerts | Someone has to look at dead letters |
| A pod is taken over | No root, read-only file system, no service account token, network policies between services | Kafka and MongoDB need their own passwords and encryption |
| Many students start at the same moment | Stateless services with autoscaling | There is no rate limit. Put one in the ingress. |

Not covered: a compromised sign-in service, staff who misuse their role, and attacks on the student's own computer.
