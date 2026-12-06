"""Adapt upstream YOLOv7 --grid (person, firearm) ONNX to Frigate 0.13.2 rows.

CPU reference tests verify graph semantics; TensorRT compilation remains a host
acceptance gate. Requires onnx and numpy. Input must be decoded pixel xywh,
objectness, person probability, firearm probability, in that exact order.
"""
import argparse
from pathlib import Path
import numpy as np
import onnx
from onnx import helper as h, numpy_helper as nh, TensorProto as T


def adapt(model, size=640):
    model = onnx.shape_inference.infer_shapes(model)
    if len(model.graph.output) != 1 or len(model.graph.input) != 1:
        raise ValueError("Expected one decoded output and one input")
    if next(x.version for x in model.opset_import if x.domain == "") != 12:
        raise ValueError("Use upstream YOLOv7 opset 12 --grid export")
    shape = [d.dim_value for d in model.graph.output[0].type.tensor_type.shape.dim]
    input_shape = [d.dim_value for d in model.graph.input[0].type.tensor_type.shape.dim]
    if len(shape) != 3 or shape[0] != 1 or shape[-1] != 7:
        raise ValueError(f"Expected static two-class [1,N,7] predictions, got {shape}")
    if size <= 0 or size % 32 or input_shape != [1, 3, size, size]:
        raise ValueError("Expected fixed batch-one RGB NCHW input at the specified size")
    if model.graph.output[0].type.tensor_type.elem_type != T.FLOAT:
        raise ValueError("Expected float32 predictions")
    if any(name.startswith("spweapon_") for n in model.graph.node for name in n.output):
        raise ValueError("Already adapted or reserved names present")
    raw = model.graph.output[0].name

    def const(name, value, dtype=np.float32):
        name = "spweapon_" + name
        model.graph.initializer.append(nh.from_array(np.asarray(value, dtype=dtype), name))
        return name

    def node(op, name, *inputs, **attrs):
        name = "spweapon_" + name
        model.graph.node.append(h.make_node(op, list(inputs), [name], **attrs))
        return name

    def gather(name, source, indices, axis=2):
        return node("Gather", name, source, const(name + "_idx", indices, np.int64), axis=axis)

    zero, one = const("zero", 0), const("one", 1)
    scale, two = const("scale", float(size)), const("two", 2)
    xy = node("Div", "xy", gather("raw_xy", raw, [0, 1]), scale)
    wh = node("Div", "wh", gather("raw_wh", raw, [2, 3]), scale)
    half = node("Div", "half", wh, two)
    low = node("Clip", "low", node("Sub", "low_raw", xy, half), zero, one)
    high = node("Clip", "high", node("Add", "high_raw", xy, half), zero, one)
    wh = node("Sub", "clipped_wh", high, low)
    corners = node("Concat", "corners", low, high, axis=2)
    boxes = gather("boxes", corners, [1, 0, 3, 2])  # y1,x1,y2,x2
    obj = gather("objectness", raw, [4])
    probabilities = gather("probabilities", raw, [5, 6])
    classes = node("ArgMax", "classes", probabilities, axis=2, keepdims=1)
    probability = node("ReduceMax", "probability", probabilities, axes=[2], keepdims=1)
    allowed = node("Cast", "allowed", node("Equal", "best_class", classes,
                   const("class_ids", [[[0, 1]]], np.int64)), to=T.FLOAT)
    scores = node("Mul", "scores", node("Mul", "all_scores", probabilities, obj), allowed)
    scores = node("Transpose", "nms_scores", scores, perm=[0, 2, 1])
    selected = node("NonMaxSuppression", "selected", boxes, scores,
                    const("limit", [20], np.int64), const("iou", [0.45]), const("threshold", [0.4]))
    rows = node("Concat", "rows", low, wh, obj,
                node("Cast", "float_classes", classes, to=T.FLOAT), probability, axis=2)
    rows = node("Squeeze", "flat_rows", rows, axes=[0])
    indices = node("Squeeze", "selected_indices", gather("selected_box", selected, [2], axis=1), axes=[1])
    selected_rows = node("Gather", "selected_rows", rows, indices, axis=0)
    selected_rows = node("Reshape", "selected_rows_matrix", selected_rows,
                         const("row_shape", [-1, 7], np.int64))
    # Padding makes TopK valid even for no detections; keep the globally best 20.
    padded = node("Concat", "padded", selected_rows, const("empty_rows", np.zeros((20, 7))), axis=0)
    rank = node("Mul", "rank", gather("rank_obj", padded, [4], axis=1),
                gather("rank_prob", padded, [6], axis=1))
    rank = node("Squeeze", "rank_vector", rank, axes=[1])
    model.graph.node.append(h.make_node("TopK", [rank, const("top_k", [20], np.int64)],
                                       ["spweapon_top_scores", "spweapon_top_indices"], axis=0))
    top = node("Gather", "top", padded, "spweapon_top_indices", axis=0)
    output = node("Unsqueeze", "detections", top, axes=[0])
    del model.graph.output[:]
    model.graph.output.append(h.make_tensor_value_info(output, T.FLOAT, [1, 20, 7]))
    h.set_model_props(model, {"securepulse_classes": "person,firearm",
                             "securepulse_output": "normalized_xywh_objectness_class_probability"})
    onnx.checker.check_model(model)
    return model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--size", type=int, default=640)
    args = parser.parse_args()
    if args.destination.exists():
        parser.error("Destination exists; choose a new artifact path")
    onnx.save(adapt(onnx.load(args.source), args.size), args.destination)
    print("Adapted ONNX written. Compile and verify on the target Frigate TensorRT runtime.")


if __name__ == "__main__":
    main()
