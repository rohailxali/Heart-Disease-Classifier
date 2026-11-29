"""
api/dnn_mlp.py - Lightweight pure-NumPy neural network helpers for the 64-32-16 DNN.

Allows training (when TensorFlow is absent) and zero-TensorFlow runtime inference
for the 3-hidden-layer ReLU + Sigmoid binary classifier from replicate_heart.py.
"""
from pathlib import Path
from typing import Iterable, List, Sequence, Tuple

import numpy as np


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -40.0, 40.0)))


def predict_dnn(
    X: np.ndarray,
    weights: Sequence[np.ndarray],
    biases: Sequence[np.ndarray],
) -> np.ndarray:
    """Run forward inference for dense ReLU hidden layers followed by a sigmoid output."""
    if len(weights) != len(biases) or len(weights) == 0:
        raise ValueError("weights and biases must be non-empty sequences of matching length.")

    h = np.asarray(X, dtype=np.float64)
    for w, b in zip(weights[:-1], biases[:-1]):
        h = np.maximum(0.0, h @ w + b)
    return _sigmoid(h @ weights[-1] + biases[-1]).ravel()


def train_numpy_dnn(
    X_train: np.ndarray,
    y_train: np.ndarray,
    hidden_dims: Tuple[int, ...] = (64, 32, 16),
    lr: float = 0.001,
    batch_size: int = 32,
    epochs: int = 20,
    seed: int = 42,
) -> Tuple[List[np.ndarray], List[np.ndarray]]:
    """Train a dense ReLU + Sigmoid network with Adam on binary cross-entropy loss."""
    X_arr = np.asarray(X_train, dtype=np.float64)
    y_col = np.asarray(y_train, dtype=np.float64).reshape(-1, 1)

    rng = np.random.default_rng(seed)
    dims = [X_arr.shape[1], *hidden_dims, 1]
    weights: List[np.ndarray] = []
    biases: List[np.ndarray] = []

    for fan_in, fan_out in zip(dims[:-1], dims[1:]):
        limit = np.sqrt(6.0 / (fan_in + fan_out))  # GlorotUniform initialization
        weights.append(rng.uniform(-limit, limit, size=(fan_in, fan_out)))
        biases.append(np.zeros((1, fan_out), dtype=np.float64))

    mw = [np.zeros_like(w) for w in weights]
    vw = [np.zeros_like(w) for w in weights]
    mb = [np.zeros_like(b) for b in biases]
    vb = [np.zeros_like(b) for b in biases]
    beta1, beta2, eps = 0.9, 0.999, 1e-7
    step = 0
    n_samples = len(X_arr)

    for _ in range(epochs):
        perm = rng.permutation(n_samples)
        for start in range(0, n_samples, batch_size):
            idx = perm[start : start + batch_size]
            xb = X_arr[idx]
            yb = y_col[idx]

            activations = [xb]
            pre_acts: List[np.ndarray] = []
            h = xb
            for w, b in zip(weights[:-1], biases[:-1]):
                z = h @ w + b
                pre_acts.append(z)
                h = np.maximum(0.0, z)
                activations.append(h)

            z_out = h @ weights[-1] + biases[-1]
            probs = _sigmoid(z_out)
            dz = (probs - yb) / len(xb)

            step += 1
            b1_corr = 1.0 - beta1**step
            b2_corr = 1.0 - beta2**step

            for layer_idx in range(len(weights) - 1, -1, -1):
                dw = activations[layer_idx].T @ dz
                db = dz.sum(axis=0, keepdims=True)
                if layer_idx > 0:
                    dz = (dz @ weights[layer_idx].T) * (pre_acts[layer_idx - 1] > 0.0)

                for param, grad, m_state, v_state in (
                    (weights[layer_idx], dw, mw[layer_idx], vw[layer_idx]),
                    (biases[layer_idx], db, mb[layer_idx], vb[layer_idx]),
                ):
                    m_state[:] = beta1 * m_state + (1.0 - beta1) * grad
                    v_state[:] = beta2 * v_state + (1.0 - beta2) * (grad * grad)
                    param -= lr * (m_state / b1_corr) / (np.sqrt(v_state / b2_corr) + eps)

    return weights, biases


def extract_keras_weights(keras_model) -> Tuple[List[np.ndarray], List[np.ndarray]]:
    """Extract dense kernel weights and bias vectors from a Keras Sequential model."""
    weights: List[np.ndarray] = []
    biases: List[np.ndarray] = []
    for layer in keras_model.layers:
        layer_params = layer.get_weights()
        if len(layer_params) == 2:
            w, b = layer_params
            weights.append(np.asarray(w, dtype=np.float64))
            biases.append(np.asarray(b, dtype=np.float64).reshape(1, -1))
    return weights, biases


def save_dnn_weights(
    path: Path,
    weights: Sequence[np.ndarray],
    biases: Sequence[np.ndarray],
    source: str = "numpy",
) -> None:
    """Save dense layer parameters into a lightweight compressed .npz archive."""
    payload = {"n_layers": np.array([len(weights)], dtype=np.int32), "source": np.array([source])}
    for idx, (w, b) in enumerate(zip(weights, biases)):
        payload[f"w{idx}"] = np.asarray(w, dtype=np.float32)
        payload[f"b{idx}"] = np.asarray(b, dtype=np.float32)
    np.savez_compressed(str(path), **payload)


def load_dnn_weights(path: Path) -> Tuple[List[np.ndarray], List[np.ndarray], str]:
    """Load dense layer parameters from a .npz archive saved by save_dnn_weights."""
    with np.load(str(path), allow_pickle=False) as data:
        n_layers = int(data["n_layers"][0])
        source = str(data["source"][0]) if "source" in data else "numpy"
        weights = [np.asarray(data[f"w{idx}"], dtype=np.float64) for idx in range(n_layers)]
        biases = [np.asarray(data[f"b{idx}"], dtype=np.float64) for idx in range(n_layers)]
    return weights, biases, source
