"""Run with .venv/bin/python. No model downloads at bot startup."""

import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
target = root / ".venv" / "semantic"
base = "https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2/resolve/2c4055b12046f11709e9df2c122e59ffbdc2f900/"
encoder = runpy.run_path(str(root / "src/jobpilot/encoder.py"))
subprocess.run([sys.executable, "-m", "venv", target], check=True)
subprocess.run(
    [
        target / "bin/python",
        "-m",
        "pip",
        "install",
        "--only-binary=:all:",
        "--require-hashes",
        "-r",
        root / "requirements-semantic.txt",
    ],
    check=True,
)
with tempfile.TemporaryDirectory(dir=target) as tmp:
    for name, url in [
        ("model.onnx", "onnx/model_quantized.onnx"),
        ("tokenizer.json", "tokenizer.json"),
    ]:
        path = Path(tmp) / name
        subprocess.run(
            [
                "/usr/bin/curl",
                "--proto",
                "=https",
                "-fsSL",
                "--max-time",
                "300",
                base + url,
                "-o",
                path,
            ],
            check=True,
        )
        encoder["verify"](path)
        path.replace(target / name)
