"""Check an actual two-class YOLOv7 architecture with random weights on CPU.

No pretrained model or dataset is downloaded. Artifacts are untrained and must
never be deployed. Use the separate CPU export environment from the runbook.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yolov7", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--size", type=int, default=640)
    args = parser.parse_args()
    if args.size <= 0 or args.size % 32:
        parser.error("Size must be a positive multiple of 32")
    repo = args.yolov7.resolve()
    config = repo / "cfg/training/yolov7.yaml"
    if not config.is_file():
        parser.error("Missing upstream YOLOv7 custom config")
    args.output.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(repo))
    import numpy as np
    import onnx
    import onnxruntime as ort
    import torch
    from models.yolo import Model
    from adapt_onnx import adapt

    torch.manual_seed(2026)
    torch.set_num_threads(2)
    with torch.no_grad():
        model = Model(str(config), ch=3, nc=2).eval().fuse()
    model.names = ["person", "firearm"]
    model.model[-1].export = False
    model.model[-1].concat = True
    image = torch.rand(1, 3, args.size, args.size)
    with torch.no_grad():
        expected = model(image).numpy()
    raw = args.output / "UNTRAINED-decoded.onnx"
    with torch.no_grad():
        torch.onnx.export(model, image, str(raw), opset_version=12,
                          input_names=["images"], output_names=["prediction"])
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(raw), sess_options=options, providers=["CPUExecutionProvider"])
    actual = session.run(None, {"images": image.numpy()})[0]
    np.testing.assert_allclose(actual, expected, rtol=1e-4, atol=1e-3)
    converted = args.output / "UNTRAINED-frigate.onnx"
    onnx.save(adapt(onnx.load(raw), args.size), converted)
    del session
    session = ort.InferenceSession(str(converted), sess_options=options, providers=["CPUExecutionProvider"])
    result = session.run(None, {"images": image.numpy()})[0]
    if result.shape != (1, 20, 7) or not np.isfinite(result).all():
        raise RuntimeError("Invalid adapted output")
    report = {
        "purpose": "architecture/export smoke check only; random weights, no accuracy claim",
        "yolov7_commit": subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip(),
        "torch": torch.__version__, "onnx": onnx.__version__, "onnxruntime": ort.__version__,
        "numpy": np.__version__, "input_size": args.size,
        "decoded_shape": list(actual.shape), "max_absolute_error": float(np.max(np.abs(actual-expected))),
        "adapted_shape": list(result.shape), "gpu_tested": False,
    }
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
