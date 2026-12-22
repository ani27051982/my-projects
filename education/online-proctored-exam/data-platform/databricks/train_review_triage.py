"""Train the risk model on human-reviewed sessions on Databricks. Author: Animesh Kumar Dubey.

Not run in this repository, since it needs Databricks and real reviewed data. It uses the same
features, training code and release gate as `python -m ai_risk.train`. A model that passes is
logged to MLflow as a candidate. A person decides whether it is ever used.
"""

import mlflow
from lakehouse_logic import reviewed_datasets
from pyspark.sql import SparkSession

from ai_risk.evaluation import release_gate
from ai_risk.train import train_and_evaluate


def main() -> None:
    spark = SparkSession.builder.getOrCreate()
    reviewed = spark.table("exam_platform.gold.approved_review_features").toPandas()
    data = reviewed_datasets({name: reviewed[name].to_numpy() for name in reviewed.columns})
    model, report = train_and_evaluate(
        data["train"], data["calibration"], data["test"], data_note="human-reviewed"
    )
    failures = release_gate(report)
    with mlflow.start_run(run_name=report["model_version"]):
        mlflow.log_params({"seed": report["seed"], "data": report["data"], **report["limits"]})
        for name in ("auprc", "roc_auc", "recall", "fpr", "brier", "ece"):
            mlflow.log_metric(name, report["models"]["additive"][name]["value"])
        mlflow.set_tag("release_gate", "failed" if failures else "passed")
        mlflow.set_tag("approval", "a person must approve this model before it is used")
        mlflow.log_dict(report, "report.json")
        if not failures:
            mlflow.log_dict(model, "risk_model.json")
    if failures:
        raise SystemExit("Not released: " + "; ".join(failures))


if __name__ == "__main__":
    main()
