"""
scripts/dev.py - Unified local runner that finds a Python environment with API dependencies,
ensures seed-42 models exist, and starts FastAPI (port 8000) + Vite dev server (port 5173).
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
MODELS_DIR = PROJECT_ROOT / "api" / "models"


def _has_api_deps(python_exe: str) -> bool:
    check_code = (
        "import importlib.metadata, importlib.util, sys; "
        "pkgs = [('fastapi','fastapi'),('uvicorn','uvicorn'),('pandas','pandas'),"
        "('numpy','numpy'),('scikit-learn','sklearn'),('joblib','joblib')]; "
        "ok = all(importlib.util.find_spec(m) is not None and bool(importlib.metadata.version(p)) for p, m in pkgs); "
        "sys.exit(0 if ok else 1)"
    )
    try:
        res = subprocess.run(
            [python_exe, "-c", check_code],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
        return res.returncode == 0
    except Exception:
        return False


def find_working_python() -> str:
    """Locate a Python interpreter that has FastAPI and scikit-learn installed."""
    candidates = [sys.executable]

    # Common Windows Python installations (in case a different venv like Python 3.14 is active)
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        for ver in ("Python312", "Python313", "Python311", "Python314"):
            p = Path(local_app) / "Programs" / "Python" / ver / "python.exe"
            if p.exists():
                candidates.append(str(p))

    py_launcher = shutil.which("py")
    if py_launcher:
        for flag in ("-3.12", "-3.13", "-3.11", "-3.14"):
            try:
                out = subprocess.check_output(
                    [py_launcher, flag, "-c", "import sys; print(sys.executable)"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                ).strip()
                if out:
                    candidates.append(out)
            except Exception:
                pass

    seen = set()
    for exe in candidates:
        norm = os.path.normcase(os.path.abspath(exe))
        if norm in seen:
            continue
        seen.add(norm)
        if _has_api_deps(exe):
            return exe

    raise RuntimeError(
        "No Python interpreter with fastapi, uvicorn, pandas, numpy, scikit-learn, and joblib was found. "
        "Install dependencies with: pip install -r api/requirements.txt"
    )


def ensure_models(python_exe: str) -> None:
    required = [
        "NB.joblib",
        "DT.joblib",
        "RF.joblib",
        "SVM.joblib",
        "LR.joblib",
        "DNN_weights.npz",
        "DNN_pre.joblib",
        "schema_stats.json",
    ]
    if all((MODELS_DIR / f).exists() for f in required):
        return
    print("Missing trained model artifacts in api/models/. Training seed-42 models now...")
    subprocess.check_call([python_exe, str(PROJECT_ROOT / "api" / "train_models.py")], cwd=str(PROJECT_ROOT))


def wait_for_health(url: str = "http://127.0.0.1:8000/api/health", timeout: float = 45.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.4)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Start Heart Disease Classifier locally")
    parser.add_argument("--api-only", action="store_true", help="Start only the FastAPI backend on port 8000")
    args = parser.parse_args()

    py_exe = find_working_python()
    print(f"Using Python: {py_exe}")
    ensure_models(py_exe)

    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    env["PYTHONUNBUFFERED"] = "1"
    npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"

    if wait_for_health(timeout=1.0):
        if args.api_only:
            print("API is already healthy at http://127.0.0.1:8000/api/health")
            return 0
        if not (FRONTEND_DIR / "node_modules").exists():
            print("Installing frontend dependencies...")
            subprocess.check_call([npm_cmd, "install"], cwd=str(FRONTEND_DIR))
        print("Reusing already-running FastAPI backend at http://127.0.0.1:8000/api/health")
        return subprocess.call([npm_cmd, "run", "dev:vite"], cwd=str(FRONTEND_DIR))

    api_cmd = [
        py_exe, "-m", "uvicorn", "api.main:app",
        "--host", "127.0.0.1", "--port", "8000",
        "--reload", "--reload-dir", "api",
    ]
    if args.api_only:
        return subprocess.call(api_cmd, cwd=str(PROJECT_ROOT), env=env)

    if not (FRONTEND_DIR / "node_modules").exists():
        print("Installing frontend dependencies...")
        subprocess.check_call([npm_cmd, "install"], cwd=str(FRONTEND_DIR))

    print("Starting FastAPI backend on http://127.0.0.1:8000 ...")
    api_proc = subprocess.Popen(api_cmd, cwd=str(PROJECT_ROOT), env=env)
    vite_proc = None

    try:
        if wait_for_health():
            print("API is healthy at http://127.0.0.1:8000/api/health")
        else:
            print("Warning: API health check timed out; Vite will still start and retry.")

        print("Starting Vite frontend on http://localhost:5173 ...")
        vite_proc = subprocess.Popen([npm_cmd, "run", "dev:vite"], cwd=str(FRONTEND_DIR))

        while True:
            if api_proc.poll() is not None:
                print(f"API process exited with code {api_proc.returncode}")
                return api_proc.returncode or 1
            if vite_proc.poll() is not None:
                print(f"Vite process exited with code {vite_proc.returncode}")
                return vite_proc.returncode or 1
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nShutting down local servers...")
        return 0
    finally:
        for proc in (vite_proc, api_proc):
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
