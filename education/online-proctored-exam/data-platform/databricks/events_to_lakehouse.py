"""Kafka events to Bronze, Silver and Gold tables on Databricks. Author: Animesh Kumar Dubey.

Not run in this repository: it needs Databricks, Unity Catalog and a Kafka secret. The SQL and the
schemas come from lakehouse_logic.py, which is tested. Events carry no answers, pictures or names.
"""

from lakehouse_logic import (
    ENVELOPE_DDL,
    FEATURES_PAYLOAD_DDL,
    FEATURES_TOPIC,
    OUTCOME_PAYLOAD_DDL,
    OUTCOME_TOPICS,
    SESSION_COLUMNS,
    TOPICS,
    review_features_sql,
)
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from ai_risk.features import OPTIONAL_SIGNALS

CATALOG = "exam_platform"
CHECKPOINTS = f"/Volumes/{CATALOG}/checkpoints"


def write(frame: DataFrame, table: str) -> None:
    """Append what is new since the last run, then stop. Schedule the job as often as needed."""
    (
        frame.writeStream.format("delta")
        .outputMode("append")
        .option("checkpointLocation", f"{CHECKPOINTS}/{table}")
        .trigger(availableNow=True)
        .toTable(f"{CATALOG}.{table}")
        .awaitTermination()
    )


def bronze(spark: SparkSession, bootstrap: str) -> None:
    """Every event as it arrived, with the payload kept as JSON text."""
    source = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", bootstrap)
        .option("subscribe", ",".join(TOPICS))
        .option("startingOffsets", "earliest")
        .load()
    )
    raw = F.col("value").cast("string")
    events = (
        source.withColumn("envelope", F.from_json(raw, ENVELOPE_DDL))
        .withColumn("payload", F.get_json_object(raw, "$.payload"))
        .select(
            "envelope.*",
            "payload",
            "topic",
            "partition",
            "offset",
            F.col("timestamp").alias("ingested_at"),
        )
        .filter("event_id IS NOT NULL")
    )
    write(events, "bronze.exam_events")


def silver(spark: SparkSession) -> None:
    """Typed rows without repeats: lifecycle events, session totals and review outcomes."""

    def events() -> DataFrame:
        return (
            spark.readStream.table(f"{CATALOG}.bronze.exam_events")
            .withWatermark("ingested_at", "2 days")
            .dropDuplicatesWithinWatermark(["event_id"])
        )

    write(events().drop("payload"), "silver.exam_events")
    features = (
        events()
        .filter(F.col("event_type") == FEATURES_TOPIC)
        .withColumn("data", F.from_json("payload", FEATURES_PAYLOAD_DDL))
        .select(
            "event_id",
            "tenant_id",
            "occurred_at",
            "data.attempt_id",
            "data.exam_id",
            "data.window_sequence",
            *[
                F.array_contains("data.active_signals", signal).alias(f"{signal}_active")
                for signal in OPTIONAL_SIGNALS
            ],
            *[
                F.coalesce(F.col(f"data.session.{name}"), F.lit(0.0)).alias(name)
                for name in SESSION_COLUMNS
            ],
        )
    )
    write(features, "silver.proctor_features")
    outcomes = (
        events()
        .filter(F.col("event_type").isin(*OUTCOME_TOPICS))
        .withColumn("data", F.from_json("payload", OUTCOME_PAYLOAD_DDL))
        .select(
            "event_id",
            "tenant_id",
            "occurred_at",
            "event_type",
            "data.attempt_id",
            "data.outcome",
        )
    )
    write(outcomes, "silver.review_outcomes")


def gold(spark: SparkSession) -> None:
    # Empty until a data owner adds a tenant, so nothing is used for training by default.
    spark.sql(
        f"CREATE TABLE IF NOT EXISTS {CATALOG}.governance.training_approved_tenants "
        "(tenant_id STRING, approved_by STRING, approved_at TIMESTAMP)"
    )
    spark.sql(
        f"CREATE OR REPLACE TABLE {CATALOG}.gold.approved_review_features AS "
        + review_features_sql()
    )
    spark.sql(
        f"""
        CREATE OR REPLACE TABLE {CATALOG}.gold.exam_attempt_daily AS
        SELECT tenant_id, date(occurred_at) AS event_date,
               count_if(event_type = 'exam.attempt.started.v1') AS attempts_started,
               count_if(event_type = 'exam.attempt.submitted.v1') AS attempts_submitted,
               count_if(event_type = 'review.case.opened.v1') AS review_cases
        FROM {CATALOG}.silver.exam_events
        GROUP BY tenant_id, date(occurred_at)
        """
    )


def main() -> None:
    from pyspark.dbutils import DBUtils

    spark = SparkSession.builder.appName("exam-events-lakehouse").getOrCreate()
    bronze(spark, DBUtils(spark).secrets.get("exam-platform", "kafka-bootstrap-servers"))
    silver(spark)
    gold(spark)


if __name__ == "__main__":
    main()
