# Author: Animesh Kumar Dubey
"""Run the exported route network with ONNX Runtime on CPU."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import onnxruntime as ort


class OnnxNetwork:
    """Drop-in replacement for the NumPy forward pass of NeuralLinearPolicy."""

    def __init__(self, path: Path, threads: int = 1) -> None:
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self.path = path

    def run(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        z, s, c, h = self.session.run(None, {"x": np.asarray(x, dtype=np.float32)})
        return (
            z.astype(np.float64),
            s.ravel().astype(np.float64),
            c.ravel().astype(np.float64),
            h.ravel().astype(np.float64),
        )
