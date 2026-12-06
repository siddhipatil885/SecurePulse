"""Container entrypoint for a reproducible synthetic GPU training trial.

Downloads public sample data and official starting weights. Does not access
Frigate, MQTT, application credentials or production services.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import urllib.request

CHECKPOINT_URL = "https://github.com/WongKinYiu/yolov7/releases/download/v0.1/yolov7_training.pt"
CHECKPOINT_SHA256 = "54c0651ef2d866584f9dcdcbd2a60c9f8fb0ee9e444af3dfd67b8c1e023f75f4"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch", type=int, default=2)
    parser.add_argument("--size", type=int, default=640)
    args = parser.parse_args()
    if args.epochs < 1 or args.batch < 1 or args.size <= 0 or args.size % 32:
        parser.error("Positive epochs/batch and a size divisible by 32 are required")
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("NVIDIA GPU unavailable inside container; fix Docker GPU passthrough first")
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    repo = Path("/opt/yolov7")
    toolkit = Path(__file__).resolve().parent
    report = {"status": "started", "deployment_ready": False,
              "purpose": "synthetic training trial; real-camera validation still required",
              "gpu": torch.cuda.get_device_name(0), "torch": torch.__version__,
              "cuda": torch.version.cuda, "epochs": args.epochs, "batch": args.batch,
              "size": args.size, "checkpoint_source": CHECKPOINT_URL,
              "checkpoint_sha256": CHECKPOINT_SHA256,
              "yolov7_commit": subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()}
    def save():
        (root / "run-report.json").write_text(json.dumps(report, indent=2) + "\n")
    def run(stage, script, *arguments):
        report["stage"] = stage
        save()
        print(f"Starting {stage}; log: {root / (stage + '.log')}", flush=True)
        with (root / (stage + ".log")).open("w") as log:
            subprocess.run([sys.executable, str(toolkit / script), *map(str, arguments)],
                           stdout=log, stderr=subprocess.STDOUT, check=True)
    save()
    try:
        run("dataset", "fetch_sample.py", "--output", root / "sample")
        weights = root / "yolov7_training.pt"
        with urllib.request.urlopen(CHECKPOINT_URL, timeout=120) as response, weights.open("wb") as target:
            size = 0
            while chunk := response.read(1024*1024):
                size += len(chunk)
                if size > 100_000_000:
                    raise ValueError("Starting checkpoint exceeds expected size limit")
                target.write(chunk)
        if hashlib.sha256(weights.read_bytes()).hexdigest() != CHECKPOINT_SHA256:
            raise ValueError("Starting checkpoint checksum mismatch")
        data = root / "sample/data.yaml"
        common = ["--yolov7", repo, "--size", args.size]
        run("training", "workflow.py", "train", *common, "--weights", weights,
            "--data", data, "--epochs", args.epochs, "--batch", args.batch,
            "--workers", 0, "--device", "0", "--project", root / "runs")
        best = root / "runs/securepulse-person-firearm/weights/best.pt"
        if not best.is_file():
            raise RuntimeError("Training finished without the expected checkpoint")
        run("evaluation", "workflow.py", "evaluate", *common, "--weights", best,
            "--data", data, "--batch", args.batch, "--device", "0", "--project", root / "evaluation")
        run("export", "workflow.py", "export", *common, "--weights", best)
        adapted = best.with_name("prototype-frigate.onnx")
        run("adapt", "adapt_onnx.py", best.with_suffix(".onnx"), adapted, "--size", args.size)
        report.update(status="completed", stage="awaiting_model_review_and_TensorRT_validation",
                      best_checkpoint=str(best), adapted_onnx=str(adapted),
                      trained_checkpoint_sha256=hashlib.sha256(best.read_bytes()).hexdigest(),
                      adapted_onnx_sha256=hashlib.sha256(adapted.read_bytes()).hexdigest())
        save()
        print(json.dumps(report, indent=2), flush=True)
    except Exception as error:
        report.update(status="failed", error=str(error))
        save()
        raise


if __name__ == "__main__":
    main()
