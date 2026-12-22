<!-- Author: Animesh Kumar Dubey -->
# Diagrams

The pictures are rendered from the `.dot` files next to them, with `dot -Tpng -Gdpi=110 hld.dot -o hld.png`.

## As built

| Diagram | Shows |
|---|---|
| [hld](hld.png) | The services, what they store and how they talk to each other |
| [proctoring-flow](proctoring-flow.png) | From a camera picture that never leaves the device to a person's decision |
| [data-model](data-model.png) | The MongoDB collections |

## Original target design

What the platform could grow into with live video, several clouds and GPU models. **Most of it is not built.** [Implementation status](implementation-status.md) says what is.

[Deployment](target-hld-deployment.png) · [Service map](target-lld-service-map.png) · [Attempt sequence](target-lld-attempt-sequence.png) · [Data and AI pipeline](target-lld-data-ai-pipeline.png) · [MongoDB and Redis](target-lld-mongodb-redis-topology.png) · [System context](target-system-context.png) · [Domain model](target-domain-model.png) · [Trust boundaries](target-security-trust-boundaries.png)
