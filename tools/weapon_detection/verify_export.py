"""Compare a trusted trained checkpoint and its ONNX exports on one local image.

This checks numerical agreement and the output contract, not detection accuracy.
Run in the CPU export environment, with an external upstream YOLOv7 checkout.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("yolov7", "weights", "raw", "adapted", "image", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--size", type=int, default=640)
    args = parser.parse_args()
    if args.report.exists():
        parser.error("Report path exists; choose a new path")
    sys.path.insert(0, str(args.yolov7.resolve()))
    import cv2
    import numpy as np
    import onnxruntime as ort
    import torch
    from models.experimental import attempt_load
    from utils.datasets import letterbox

    torch.set_num_threads(2)
    with torch.no_grad():
        model = attempt_load(str(args.weights.resolve()), map_location="cpu").eval()
        names = model.names
        names = [names[i] for i in range(len(names))] if isinstance(names, dict) else list(names)
        if names != ["person", "firearm"]:
            raise ValueError(f"Unexpected checkpoint class order: {names}")
        model.model[-1].export = False
        model.model[-1].concat = True
        decoded = cv2.imread(str(args.image))
        if decoded is None:
            raise ValueError("Image could not be decoded")
        decoded = letterbox(decoded, args.size, auto=False)[0]
        tensor = np.ascontiguousarray(decoded[:, :, ::-1].transpose(2, 0, 1)[None]).astype(np.float32) / 255
        expected = model(torch.from_numpy(tensor)).numpy()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    raw_session = ort.InferenceSession(str(args.raw), sess_options=options, providers=["CPUExecutionProvider"])
    actual = raw_session.run(None, {raw_session.get_inputs()[0].name: tensor})[0]
    np.testing.assert_allclose(actual, expected, rtol=1e-3, atol=1e-3)
    session = ort.InferenceSession(str(args.adapted), sess_options=options, providers=["CPUExecutionProvider"])
    output = session.run(None, {session.get_inputs()[0].name: tensor})[0]
    if output.shape != (1, 20, 7) or not np.isfinite(output).all():
        raise ValueError("Invalid adapted output")
    if np.any(output < 0) or np.any(output > 1) or not np.isin(output[..., 5], [0, 1]).all():
        raise ValueError("Output coordinates/probabilities/classes outside expected range")
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    report = {"purpose": "trained checkpoint export parity on one image, not accuracy validation",
              "classes": names, "input_size": args.size, "decoded_shape": list(actual.shape),
              "max_absolute_error": float(np.max(np.abs(actual-expected))),
              "adapted_shape": list(output.shape),
              "detections_above_adapter_threshold": int(np.count_nonzero(output[..., 4]*output[..., 6] >= .4)),
              "checkpoint_sha256": digest(args.weights), "raw_sha256": digest(args.raw),
              "adapted_sha256": digest(args.adapted), "image_sha256": digest(args.image),
              "gpu_tested": False}
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
