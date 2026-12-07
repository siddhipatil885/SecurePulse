"""Optional ONNX weapon detector adapter (experimental pistol/knife model).

Runs independent inference without reusing person bounding boxes or fabricating
detections when the model or onnxruntime is unavailable.
"""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

MODEL_CLASSES = ("pistol", "knife")


@dataclass(frozen=True)
class WeaponPrediction:
    label: str
    confidence: float
    box_normalized: dict[str, float]  # x, y, width, height in [0, 1]
    source_model: str = "yolov7-pistol-knife-onnx"


@dataclass(frozen=True)
class WeaponScanResult:
    available: bool
    reason: str | None
    predictions: list[WeaponPrediction]
    image_width: int = 0
    image_height: int = 0


def _letterbox(image: Image.Image, size: int = 640) -> tuple[np.ndarray, float, tuple[float, float]]:
    w, h = image.size
    scale = min(size / w, size / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    resized = image.resize((nw, nh), Image.Resampling.BILINEAR)
    canvas = Image.new("RGB", (size, size), (114, 114, 114))
    dx, dy = (size - nw) // 2, (size - nh) // 2
    canvas.paste(resized, (dx, dy))
    arr = np.asarray(canvas, dtype=np.float32).transpose(2, 0, 1)[None] / 255.0
    return np.ascontiguousarray(arr), scale, (float(dx), float(dy))


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_thr: float = 0.45) -> list[int]:
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        iou = inter / np.maximum(1e-6, areas[i] + areas[order[1:]] - inter)
        order = order[np.where(iou <= iou_thr)[0] + 1]
    return keep


class OnnxWeaponDetector:
    """Lazy-loading ONNX Runtime wrapper for the experimental pistol/knife model."""

    def __init__(self, model_path: str | Path, input_size: int = 640) -> None:
        self.model_path = Path(model_path) if model_path else None
        self.input_size = input_size
        self._session: Any = None
        self._load_error: str | None = None

    def _ensure_session(self) -> tuple[Any, str | None]:
        if self._session is not None:
            return self._session, None
        if self._load_error is not None:
            return None, self._load_error
        if self.model_path is None or not str(self.model_path).strip():
            self._load_error = "WEAPON_MODEL_PATH is not configured."
            return None, self._load_error
        if not self.model_path.is_file():
            self._load_error = f"Weapon model not found at {self.model_path}."
            return None, self._load_error
        try:
            import onnxruntime as ort
        except ImportError:
            self._load_error = "onnxruntime is not installed in this backend environment."
            return None, self._load_error
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self._session = ort.InferenceSession(
            str(self.model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        return self._session, None

    def predict(
        self,
        image_bytes: bytes,
        *,
        allowed_labels: tuple[str, ...] = ("pistol",),
        min_confidence: float = 0.5,
    ) -> WeaponScanResult:
        session, err = self._ensure_session()
        if session is None:
            return WeaponScanResult(available=False, reason=err, predictions=[])
        image = Image.open(BytesIO(image_bytes)).convert("RGB")
        orig_w, orig_h = image.size
        tensor, scale, (dx, dy) = _letterbox(image, self.input_size)
        raw = session.run(None, {session.get_inputs()[0].name: tensor})[0]
        # YOLOv7 raw export shape: [1, 25200, 5 + nc] -> [cx, cy, w, h, obj_conf, cls0, cls1]
        preds = raw[0] if raw.ndim == 3 else raw
        obj_conf = preds[:, 4]
        cls_scores = preds[:, 5:]
        cls_ids = np.argmax(cls_scores, axis=1)
        scores = obj_conf * cls_scores[np.arange(len(preds)), cls_ids]
        allowed_set = {lbl.strip().casefold() for lbl in allowed_labels if lbl.strip()}
        mask = scores >= min_confidence
        if not np.any(mask):
            return WeaponScanResult(available=True, reason=None, predictions=[], image_width=orig_w, image_height=orig_h)

        sel = preds[mask]
        sel_scores = scores[mask]
        sel_cls = cls_ids[mask]
        cx, cy, bw, bh = sel[:, 0], sel[:, 1], sel[:, 2], sel[:, 3]
        x1 = np.clip(((cx - bw / 2.0) - dx) / scale, 0.0, float(orig_w))
        y1 = np.clip(((cy - bh / 2.0) - dy) / scale, 0.0, float(orig_h))
        x2 = np.clip(((cx + bw / 2.0) - dx) / scale, 0.0, float(orig_w))
        y2 = np.clip(((cy + bh / 2.0) - dy) / scale, 0.0, float(orig_h))
        boxes_xyxy = np.stack([x1, y1, x2, y2], axis=1)

        results: list[WeaponPrediction] = []
        for cls_idx, label_name in enumerate(MODEL_CLASSES):
            if label_name not in allowed_set:
                continue
            cls_mask = sel_cls == cls_idx
            if not np.any(cls_mask):
                continue
            cls_boxes = boxes_xyxy[cls_mask]
            cls_sc = sel_scores[cls_mask]
            for keep_i in _nms(cls_boxes, cls_sc, iou_thr=0.45):
                bx1, by1, bx2, by2 = cls_boxes[keep_i]
                results.append(
                    WeaponPrediction(
                        label=label_name,
                        confidence=float(cls_sc[keep_i]),
                        box_normalized={
                            "x": float(bx1 / orig_w),
                            "y": float(by1 / orig_h),
                            "width": float((bx2 - bx1) / orig_w),
                            "height": float((by2 - by1) / orig_h),
                        },
                    )
                )
        results.sort(key=lambda item: item.confidence, reverse=True)
        return WeaponScanResult(
            available=True,
            reason=None,
            predictions=results,
            image_width=orig_w,
            image_height=orig_h,
        )
