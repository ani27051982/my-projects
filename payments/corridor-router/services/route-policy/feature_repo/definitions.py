# Author: Animesh Kumar Dubey
"""Feast definitions: route health, pushed by the outcome worker, read by the route policy."""

from datetime import timedelta

from feast import Entity, FeatureView, Field, FileSource, PushSource
from feast.types import Float64, Int64

route = Entity(name="route", join_keys=["route_id"], description="A partner on a rail")

route_health_history = FileSource(
    name="route_health_history",
    path="data/route_health.parquet",
    timestamp_field="event_timestamp",
)

route_health_push = PushSource(name="route_health_push", batch_source=route_health_history)

route_health = FeatureView(
    name="route_health",
    entities=[route],
    ttl=timedelta(days=1),
    schema=[
        Field(name="success_ewma", dtype=Float64),
        Field(name="cusum", dtype=Float64),
        Field(name="state_code", dtype=Int64),
        Field(name="observations", dtype=Int64),
        Field(name="updated_at", dtype=Float64),
    ],
    online=True,
    source=route_health_push,
    tags={"owner": "corridor-router"},
)
