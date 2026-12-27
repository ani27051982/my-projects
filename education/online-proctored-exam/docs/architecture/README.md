<!-- Author: Animesh Kumar Dubey -->
# Diagrams

## As built

| Diagram | Shows |
|---|---|
| [hld](hld.png) | The services, what they store and how they talk to each other |
| [proctoring-flow](proctoring-flow.png) | From a camera picture that never leaves the device to a person's decision |
| [lld-components](lld-components.png) | The classes and modules that a request passes |
| [lld-data-model](lld-data-model.png) | The MongoDB collections, the Kafka topics and the three request lanes |
| [lld-question-bank-sequence](lld-question-bank-sequence.png) | How every student gets a paper of their own |
| [lld-overload-sequence](lld-overload-sequence.png) | What happens to a save, a measurement and a list in a busy minute |

## Original target design

What the platform could grow into with live video, several clouds and GPU models. **Most of it is not built.** These pictures were drawn from the `.dot` files next to them. The color key was added to the pictures afterwards, so it is missing when you draw one again. [Implementation status](implementation-status.md) says what is.

[Deployment](target-hld-deployment.png) · [Service map](target-lld-service-map.png) · [Attempt sequence](target-lld-attempt-sequence.png) · [Data and AI pipeline](target-lld-data-ai-pipeline.png) · [MongoDB and Redis](target-lld-mongodb-redis-topology.png) · [System context](target-system-context.png) · [Domain model](target-domain-model.png) · [Trust boundaries](target-security-trust-boundaries.png)
