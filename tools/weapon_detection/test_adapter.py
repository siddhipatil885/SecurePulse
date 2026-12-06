import unittest
import importlib.util
import numpy as np
import onnx
from onnx import helper as h, numpy_helper as nh, TensorProto as T
from onnx.reference import ReferenceEvaluator
from adapt_onnx import adapt


def evaluate(predictions, runtime=False):
    predictions = np.asarray([predictions], dtype=np.float32)
    graph = h.make_graph(
        [h.make_node("Constant", [], ["prediction"], value=nh.from_array(predictions))],
        "synthetic_decoded_yolo", [h.make_tensor_value_info("images", T.FLOAT, [1, 3, 640, 640])],
        [h.make_tensor_value_info("prediction", T.FLOAT, predictions.shape)])
    model = h.make_model(graph, opset_imports=[h.make_opsetid("", 12)])
    model = adapt(model)
    if runtime:
        import onnxruntime as ort
        evaluator = ort.InferenceSession(model.SerializeToString(), providers=["CPUExecutionProvider"])
    else:
        evaluator = ReferenceEvaluator(model)
    return evaluator.run(None, {"images": np.zeros((1, 3, 640, 640), np.float32)})[0]


class AdapterTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("onnxruntime"), "Optional ONNX Runtime environment required")
    def test_runtime_agrees_with_reference_on_nonempty_output(self):
        predictions = [[320, 320, 128, 64, .9, .1, .95],
                       [321, 320, 128, 64, .8, .1, .9],
                       [320, 320, 128, 64, .8, .9, .1]]
        np.testing.assert_allclose(evaluate(predictions, runtime=True), evaluate(predictions), atol=1e-6)

    def test_coordinates_classes_scores_and_class_specific_nms(self):
        result = evaluate([
            [320, 320, 128, 64, .9, .1, .95],
            [321, 320, 128, 64, .8, .1, .9],  # duplicate firearm
            [320, 320, 128, 64, .8, .9, .1],  # overlapping person survives
        ])
        self.assertEqual(result.shape, (1, 20, 7))
        np.testing.assert_allclose(result[0, 0], [.4, .45, .2, .1, .9, 1, .95], atol=1e-6)
        np.testing.assert_allclose(result[0, 1], [.4, .45, .2, .1, .8, 0, .9], atol=1e-6)
        self.assertEqual(np.count_nonzero(result[0, :, 4]), 2)

    def test_no_detections_returns_zero_padding(self):
        result = evaluate([[320, 320, 128, 64, .1, .9, .1]])
        np.testing.assert_array_equal(result, np.zeros((1, 20, 7)))

    def test_clips_boxes_and_retains_only_best_class(self):
        result = evaluate([[0, 0, 128, 64, .9, .9, .8]])
        np.testing.assert_allclose(result[0, 0], [0, 0, .1, .05, .9, 0, .9], atol=1e-6)
        self.assertEqual(np.count_nonzero(result[0, :, 4]), 1)

    def test_caps_total_detections_at_twenty(self):
        predictions = [[10 + (i % 8)*75, 10 + (i // 8)*75, 10, 10,
                        .9, .95 if i % 2 else .1, .1 if i % 2 else .95] for i in range(30)]
        result = evaluate(predictions)
        self.assertEqual(np.count_nonzero(result[0, :, 4]), 20)


if __name__ == "__main__":
    unittest.main()
