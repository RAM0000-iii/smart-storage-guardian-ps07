"""Portable JSON CART Random Forest inference & exact path-dependent TreeSHAP.

No Python object deserialization (`pickle`/`joblib`) is needed at runtime.
Each tree is stored as a list of nodes `[left, right, feature_idx, threshold, value, weight]`.
"""

from __future__ import annotations

import json
import math
from math import comb
from pathlib import Path
from typing import Any

import numpy as np


class Forest:
    """Pure-Python + NumPy binary CART ensemble with exact path-dependent TreeSHAP."""

    classes_ = (0, 1)

    def __init__(self, path: Path | str) -> None:
        self.trees: list[list[list[float | int]]] = json.loads(Path(path).read_text(encoding="utf-8"))

    def predict_proba(self, X: Any) -> np.ndarray:
        out: list[list[float]] = []
        if not self.trees:
            return np.zeros((len(X), 2), dtype=np.float64)
        n_trees = len(self.trees)
        for x in np.asarray(X, dtype=np.float32).tolist():
            total = 0.0
            for tree in self.trees:
                node = tree[0]
                while int(node[0]) >= 0:
                    feat_val = float(x[int(node[2])])
                    if not math.isfinite(feat_val):
                        branch = 0
                    else:
                        branch = int(feat_val > float(node[3]))
                    node = tree[int(node[branch])]
                total += float(node[4])
            p = max(0.0, min(1.0, total / n_trees))
            out.append([1.0 - p, p])
        return np.array(out, dtype=np.float64)

    def explain(self, x: Any) -> tuple[float, list[float]]:
        """Exact path-dependent TreeSHAP via leaf polynomials (`base + sum(phi) == P(y=1|x)`)."""
        vec = np.asarray(x, dtype=np.float32).tolist()
        phi = [0.0] * len(vec)
        base = 0.0
        n_trees = max(1, len(self.trees))

        def visit(tree: list[list[float | int]], i: int, path: dict[int, tuple[float, float]]) -> None:
            nonlocal base
            left, right, f, t, v, w = tree[i]
            li = int(left)
            if li >= 0:
                ri = int(right)
                fi = int(f)
                tf = float(t)
                wf = float(w)
                if wf <= 0.0:
                    visit(tree, li, path)
                    return
                a, b = path.get(fi, (1.0, 1.0))
                target_child = li if (not math.isfinite(float(vec[fi])) or vec[fi] <= tf) else ri
                for child in (li, ri):
                    cw = float(tree[child][5])
                    visit(tree, child, {**path, fi: (a * cw / wf, b * (1.0 if child == target_child else 0.0))})
                return

            scale = float(v) / n_trees
            if not scale:
                return
            base += scale * math.prod(a for a, _ in path.values())
            n = len(path)
            if n == 0:
                return
            for key, (zero, one) in path.items():
                poly = [1.0]
                for k, (a, b) in path.items():
                    if k == key:
                        continue
                    poly = [u * a + z * b for u, z in zip(poly + [0.0], [0.0] + poly)]
                phi[key] += scale * (one - zero) * sum(c / comb(n - 1, j) for j, c in enumerate(poly)) / n

        for tree in self.trees:
            visit(tree, 0, {})
        return base, phi


def export_sklearn_forest(rf_model: Any, output_path: Path | str) -> Path:
    """Serialize a trained scikit-learn binary `RandomForestClassifier` into portable `forest.json`."""
    trees_out: list[list[list[float | int]]] = []
    for estimator in rf_model.estimators_:
        t = estimator.tree_
        nodes: list[list[float | int]] = []
        for idx in range(t.node_count):
            left = int(t.children_left[idx])
            right = int(t.children_right[idx])
            feat = int(t.feature[idx])
            thresh = float(t.threshold[idx])
            counts = t.value[idx][0]
            total = float(np.sum(counts)) or 1.0
            if len(counts) > 1:
                prob_pos = float(counts[1] / total)
            else:
                sole_cls = int(rf_model.classes_[0]) if hasattr(rf_model, "classes_") and len(rf_model.classes_) else 0
                prob_pos = 1.0 if sole_cls == 1 else 0.0
            weight = float(t.weighted_n_node_samples[idx])
            nodes.append([left, right, feat, thresh, prob_pos, weight])
        trees_out.append(nodes)

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(trees_out, separators=(",", ":")), encoding="utf-8")
    return target
