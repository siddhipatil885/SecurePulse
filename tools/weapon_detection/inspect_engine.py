"""Check binding compatibility inside the Frigate 0.13.2 TensorRT container.

This does not check detection accuracy, coordinate meaning, or class mapping.
Run only on trusted, locally built TensorRT artifacts.
"""
import argparse
import ctypes
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", type=Path)
    parser.add_argument("--size", type=int, default=640)
    args = parser.parse_args()
    import tensorrt as trt

    ctypes.CDLL("/usr/local/lib/libyolo_layer.so")
    logger = trt.Logger(trt.Logger.WARNING)
    trt.init_libnvinfer_plugins(logger, "")
    with trt.Runtime(logger) as runtime:
        engine = runtime.deserialize_cuda_engine(args.engine.read_bytes())
        if engine is None:
            raise RuntimeError("Engine could not be loaded with this GPU/TensorRT runtime")
        inputs = [name for name in engine if engine.binding_is_input(name)]
        outputs = [name for name in engine if not engine.binding_is_input(name)]
        if len(inputs) != 1 or len(outputs) != 1:
            raise ValueError("Frigate 0.13.2 requires one input and one output binding")
        shape = tuple(engine.get_binding_shape(inputs[0]))
        if shape not in {(1, 3, args.size, args.size), (3, args.size, args.size)}:
            raise ValueError(f"Expected static RGB NCHW input; got {shape}")
        if engine.get_binding_dtype(inputs[0]) not in {trt.float32, trt.float16}:
            raise ValueError("Expected float32 or float16 input")
        output_shape = tuple(engine.get_binding_shape(outputs[0]))
        if (len(output_shape) not in (3, 4) or output_shape[-1] != 7 or
                any(d <= 0 for d in output_shape) or
                engine.get_binding_dtype(outputs[0]) != trt.float32):
            raise ValueError(f"Expected static float32 output containing seven-value rows: {output_shape}")
        print("Binding checks passed only. Verify normalized top-left x,y,width,height,objectness,"
              "class_id,class_probability values using known images before deployment.")


if __name__ == "__main__":
    main()
