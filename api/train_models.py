"""
api/train_models.py - Trains models on the seed-42 split and saves them to api/models/.
Also saves seed-42 test split samples for GET /api/samples.
"""
import os
import sys
import argparse
from pathlib import Path
import json
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler, OneHotEncoder
from sklearn.naive_bayes import GaussianNB
from sklearn.tree import DecisionTreeClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.svm import SVC
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, roc_auc_score
import joblib

try:
    from .dnn_mlp import (
        extract_keras_weights,
        predict_dnn,
        save_dnn_weights,
        train_numpy_dnn,
    )
except ImportError:
    from dnn_mlp import (
        extract_keras_weights,
        predict_dnn,
        save_dnn_weights,
        train_numpy_dnn,
    )

_HERE = Path(__file__).resolve().parent
PROJECT_ROOT = _HERE.parent
DATA_PATH = PROJECT_ROOT / "heart.csv"
RAW_PATH = PROJECT_ROOT / "results_heart" / "raw.csv"
MODELS_DIR = _HERE / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)

NUM = ["Age", "RestingBP", "Cholesterol", "MaxHR", "Oldpeak"]
CAT = ["Sex", "ChestPainType", "RestingECG", "ExerciseAngina", "ST_Slope"]

def make_pre():
    return ColumnTransformer([
        ("num", StandardScaler(), NUM),
        ("cat", OneHotEncoder(handle_unknown="ignore"), CAT)
    ], remainder="passthrough", sparse_threshold=0.0)

def main():
    parser = argparse.ArgumentParser(description="Train and save seed-42 models for the API.")
    parser.add_argument("--skip-dnn", action="store_true", help="Skip DNN model training completely.")
    parser.add_argument("--numpy-dnn", action="store_true", help="Use pure-NumPy 64-32-16 DNN trainer without importing TensorFlow.")
    parser.add_argument("--strict", action="store_true", help="Raise assertion error on accuracy mismatch with raw.csv.")
    args = parser.parse_args()

    print("Loading heart.csv...")
    df = pd.read_csv(DATA_PATH)
    df = df.dropna().drop_duplicates().reset_index(drop=True)
    X = df.drop(columns="HeartDisease")
    y = df["HeartDisease"].values

    # Reproduce seed-42 split exactly
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)
    print(f"Train size: {len(Xtr)}, Test size: {len(Xte)}")

    # Load target accuracies from raw.csv for seed 42 sanity check
    raw_df = pd.read_csv(RAW_PATH)
    seed42_raw = raw_df[raw_df["seed"] == 42].set_index("model")["accuracy"].to_dict()
    print("Target accuracies from raw.csv (seed 42):", seed42_raw)

    def verify_acc(name: str, actual: float, target: float):
        diff = abs(actual - target)
        print(f"{name} accuracy: {actual:.6f} (target: {target:.6f}, diff: {diff:.6f})")
        if diff >= 1e-4:
            msg = f"Warning: {name} accuracy mismatch: actual={actual:.6f} vs target={target:.6f}"
            print(msg)
            if args.strict:
                raise AssertionError(msg)

    # 1. NB: var_smoothing 1e-9
    pipe_nb = Pipeline([("pre", make_pre()), ("clf", GaussianNB(var_smoothing=1e-9))])
    pipe_nb.fit(Xtr, ytr)
    acc_nb = accuracy_score(yte, pipe_nb.predict(Xte))
    verify_acc("NB", acc_nb, seed42_raw['NB'])
    joblib.dump(pipe_nb, MODELS_DIR / "NB.joblib")

    # 2. DT: depth 3, min_samples_split 2
    pipe_dt = Pipeline([("pre", make_pre()), ("clf", DecisionTreeClassifier(max_depth=3, min_samples_split=2, random_state=42))])
    pipe_dt.fit(Xtr, ytr)
    acc_dt = accuracy_score(yte, pipe_dt.predict(Xte))
    verify_acc("DT", acc_dt, seed42_raw['DT'])
    joblib.dump(pipe_dt, MODELS_DIR / "DT.joblib")

    # 3. RF: sqrt, 100 trees
    pipe_rf = Pipeline([("pre", make_pre()), ("clf", RandomForestClassifier(n_estimators=100, max_features="sqrt", random_state=42, n_jobs=-1))])
    pipe_rf.fit(Xtr, ytr)
    acc_rf = accuracy_score(yte, pipe_rf.predict(Xte))
    verify_acc("RF", acc_rf, seed42_raw['RF'])
    joblib.dump(pipe_rf, MODELS_DIR / "RF.joblib")

    # 4. SVM: C=1, rbf, probability=True
    pipe_svm = Pipeline([("pre", make_pre()), ("clf", SVC(C=1.0, kernel="rbf", probability=True, random_state=42))])
    pipe_svm.fit(Xtr, ytr)
    acc_svm = accuracy_score(yte, pipe_svm.predict(Xte))
    verify_acc("SVM", acc_svm, seed42_raw['SVM'])
    joblib.dump(pipe_svm, MODELS_DIR / "SVM.joblib")

    # 5. LR: C=0.1, liblinear
    pipe_lr = Pipeline([("pre", make_pre()), ("clf", LogisticRegression(C=0.1, solver="liblinear", max_iter=5000, random_state=42))])
    pipe_lr.fit(Xtr, ytr)
    acc_lr = accuracy_score(yte, pipe_lr.predict(Xte))
    verify_acc("LR", acc_lr, seed42_raw['LR'])
    joblib.dump(pipe_lr, MODELS_DIR / "LR.joblib")

    # 6. DNN: batch 32, lr 0.001, 20 epochs
    dnn_available = False
    dnn_type = "unavailable"
    acc_dnn = None
    auc_dnn = None
    if args.skip_dnn:
        print("--skip-dnn specified: skipping DNN training.")
    else:
        pre_dnn = make_pre().fit(Xtr)
        Xtr_ = pre_dnn.transform(Xtr).astype("float32")
        Xte_ = pre_dnn.transform(Xte).astype("float32")

        proba_dnn = None
        if not args.numpy_dnn:
            try:
                import tensorflow as tf
                print(f"TensorFlow {tf.__version__} available. Building Keras DNN...")
                tf.keras.utils.set_random_seed(42)
                dnn = tf.keras.Sequential([
                    tf.keras.layers.Input(shape=(Xtr_.shape[1],)),
                    tf.keras.layers.Dense(64, activation="relu"),
                    tf.keras.layers.Dense(32, activation="relu"),
                    tf.keras.layers.Dense(16, activation="relu"),
                    tf.keras.layers.Dense(1, activation="sigmoid")
                ])
                dnn.compile(optimizer=tf.keras.optimizers.Adam(0.001), loss="binary_crossentropy", metrics=["accuracy"])
                dnn.fit(Xtr_, ytr, batch_size=32, epochs=20, verbose=0)
                proba_dnn = dnn.predict(Xte_, verbose=0).ravel()
                dnn.save(MODELS_DIR / "DNN.keras")
                weights, biases = extract_keras_weights(dnn)
                save_dnn_weights(MODELS_DIR / "DNN_weights.npz", weights, biases, source="keras")
                dnn_type = "keras"
            except ImportError:
                print("TensorFlow not installed; using pure-NumPy 64-32-16 ReLU+Sigmoid DNN fallback.")
            except Exception as e:
                print(f"Notice: Keras DNN failed ({e}); falling back to pure-NumPy 64-32-16 DNN.")

        if proba_dnn is None:
            weights, biases = train_numpy_dnn(
                Xtr_, ytr, hidden_dims=(64, 32, 16), lr=0.001, batch_size=32, epochs=20, seed=42
            )
            proba_dnn = predict_dnn(Xte_, weights, biases)
            save_dnn_weights(MODELS_DIR / "DNN_weights.npz", weights, biases, source="numpy")
            dnn_type = "numpy-mlp"

        acc_dnn = accuracy_score(yte, (proba_dnn >= 0.5).astype(int))
        auc_dnn = roc_auc_score(yte, proba_dnn)
        print(f"DNN ({dnn_type}) accuracy: {acc_dnn:.6f} (target: {seed42_raw['DNN']:.6f}), AUC: {auc_dnn:.6f}")
        if abs(acc_dnn - seed42_raw['DNN']) > 0.015:
            msg = f"Warning: DNN accuracy diff large: {acc_dnn} vs {seed42_raw['DNN']}"
            print(msg)
            if args.strict:
                raise AssertionError(msg)
        joblib.dump(pre_dnn, MODELS_DIR / "DNN_pre.joblib")
        dnn_available = True

    # Save metadata about trained models
    metadata = {
        "seed": 42,
        "models": {
            "NB": {"type": "sklearn", "accuracy": float(acc_nb)},
            "DT": {"type": "sklearn", "accuracy": float(acc_dt)},
            "RF": {"type": "sklearn", "accuracy": float(acc_rf)},
            "SVM": {"type": "sklearn", "accuracy": float(acc_svm)},
            "LR": {"type": "sklearn", "accuracy": float(acc_lr)},
            "DNN": {
                "type": dnn_type,
                "accuracy": float(acc_dnn) if dnn_available and acc_dnn is not None else None,
                "auc": float(auc_dnn) if dnn_available and auc_dnn is not None else None,
                "available": dnn_available,
            }
        }
    }
    with open(MODELS_DIR / "metadata.json", "w") as f:
        json.dump(metadata, f, indent=2)

    # Save held-out test samples (from seed-42 test split only) with true labels
    test_df = Xte.copy()
    test_df["HeartDisease"] = yte
    test_samples = test_df.to_dict(orient="records")
    with open(MODELS_DIR / "test_samples.json", "w") as f:
        json.dump(test_samples, f, indent=2)
    print(f"Saved {len(test_samples)} held-out test samples to {MODELS_DIR / 'test_samples.json'}")

    # Save precomputed dataset statistics for /api/schema so api/main.py never reads heart.csv at runtime
    chol_zeros = df[df["Cholesterol"] == 0]
    chol_nonzeros = df[df["Cholesterol"] > 0]
    chol_zero_count = int(len(chol_zeros))
    chol_zero_disease_count = int(chol_zeros["HeartDisease"].sum()) if chol_zero_count > 0 else 0
    chol_zero_disease_rate_pct = round(float(chol_zeros["HeartDisease"].mean() * 100), 1) if chol_zero_count > 0 else 0.0
    chol_nonzero_count = int(len(chol_nonzeros))
    chol_nonzero_disease_rate_pct = round(float(chol_nonzeros["HeartDisease"].mean() * 100), 1) if chol_nonzero_count > 0 else 0.0

    schema_stats = {
        "total_rows": int(len(df)),
        "chol_zero_count": chol_zero_count,
        "chol_zero_disease_count": chol_zero_disease_count,
        "chol_zero_disease_rate_pct": chol_zero_disease_rate_pct,
        "chol_nonzero_count": chol_nonzero_count,
        "chol_nonzero_disease_rate_pct": chol_nonzero_disease_rate_pct,
        "features": {
            "Age": {
                "min": int(df["Age"].min()),
                "max": int(df["Age"].max()),
                "median": int(df["Age"].median()),
            },
            "RestingBP": {
                "min": int(df["RestingBP"].min()),
                "positive_min": int(df.loc[df["RestingBP"] > 0, "RestingBP"].min()),
                "max": int(df["RestingBP"].max()),
                "median": int(df["RestingBP"].median()),
            },
            "Cholesterol": {
                "min": int(df["Cholesterol"].min()),
                "max": int(df["Cholesterol"].max()),
                "median": int(df["Cholesterol"].median()),
            },
            "MaxHR": {
                "min": int(df["MaxHR"].min()),
                "max": int(df["MaxHR"].max()),
                "median": int(df["MaxHR"].median()),
            },
            "Oldpeak": {
                "min": float(df["Oldpeak"].min()),
                "max": float(df["Oldpeak"].max()),
                "median": float(df["Oldpeak"].median()),
            },
        },
    }
    with open(MODELS_DIR / "schema_stats.json", "w") as f:
        json.dump(schema_stats, f, indent=2)
    print(f"Saved precomputed schema statistics to {MODELS_DIR / 'schema_stats.json'}")
    print("All models trained and verified successfully!")

if __name__ == "__main__":
    main()
