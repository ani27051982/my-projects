# Author: Animesh Kumar Dubey
"""Export the trained network to ONNX for ONNX Runtime serving.

The graph is built node by node from the exported weights, so it matches the
NumPy forward pass exactly and needs no PyTorch exporter. Calibration,
Thompson sampling and guardrails stay in NumPy: ONNX Runtime only runs the
network, which is the part that grows with model size.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

from app.policy import NeuralLinearPolicy

OPSET = 17
OUTPUTS = ("embedding", "success_logit", "cost_raw", "hours_raw")


def build_model(policy: NeuralLinearPolicy) -> onnx.ModelProto:
    w = policy.weights
    in_dim = int(w["w1"].shape[1])
    embed_dim = int(w["w2"].shape[0])
    inits = [
        numpy_helper.from_array(np.asarray(w[k], dtype=np.float32), name=k)
        for k in ("w1", "b1", "w2", "b2", "ws", "bs", "wc", "bc", "wh", "bh")
    ]

    def gemm(x: str, wt: str, b: str, out: str) -> onnx.NodeProto:
        return helper.make_node("Gemm", [x, wt, b], [out], transB=1)

    nodes = [
        gemm("x", "w1", "b1", "h_pre"),
        helper.make_node("Relu", ["h_pre"], ["h"]),
        gemm("h", "w2", "b2", "z_pre"),
        helper.make_node("Relu", ["z_pre"], ["embedding"]),
        gemm("embedding", "ws", "bs", "success_logit"),
        gemm("embedding", "wc", "bc", "cost_raw"),
        gemm("embedding", "wh", "bh", "hours_raw"),
    ]
    graph = helper.make_graph(
        nodes,
        "corridor_route_net",
        [helper.make_tensor_value_info("x", TensorProto.FLOAT, ["n", in_dim])],
        [
            helper.make_tensor_value_info("embedding", TensorProto.FLOAT, ["n", embed_dim]),
            *[
                helper.make_tensor_value_info(name, TensorProto.FLOAT, ["n", 1])
                for name in OUTPUTS[1:]
            ],
        ],
        initializer=inits,
    )
    model = helper.make_model(
        graph,
        opset_imports=[helper.make_opsetid("", OPSET)],
        producer_name="corridor-router",
        doc_string=f"Route network for policy {policy.version}",
    )
    model.ir_version = 9
    onnx.checker.check_model(model)
    return model


def export(policy: NeuralLinearPolicy, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(build_model(policy), path)
    return path
