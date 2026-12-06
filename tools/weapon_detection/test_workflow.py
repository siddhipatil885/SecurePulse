import importlib.util
import tempfile
import unittest
from pathlib import Path
from fetch_sample import split_scenes

spec = importlib.util.spec_from_file_location("workflow", Path(__file__).with_name("workflow.py"))
workflow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workflow)


class DatasetValidationTests(unittest.TestCase):
    def test_scene_split_is_deterministic_and_keeps_related_frames_together(self):
        names = [f"samples/images/Scene{s}_{i}.png" for s in range(1, 11) for i in range(3)]
        first = split_scenes(names)
        self.assertEqual(first, split_scenes(list(reversed(names))))
        self.assertEqual(set(first.values()), {"train", "val", "test"})
        self.assertEqual(len(first), 10)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for split in ("train", "val", "test"):
            (self.root / "images" / split).mkdir(parents=True)
            (self.root / "labels" / split).mkdir(parents=True)
            (self.root / "images" / split / "sample.jpg").write_bytes(split.encode())
            (self.root / "labels" / split / "sample.txt").write_text(
                "0 0.5 0.5 0.5 0.5\n1 0.5 0.5 0.1 0.1\n")

    def test_preserves_both_classes(self):
        result = workflow.prepare(self.root, self.root / "data.yaml")
        self.assertEqual(result["train"]["person"], 1)
        self.assertEqual(result["train"]["firearm"], 1)

    def test_rejects_split_leakage(self):
        (self.root / "images/val/sample.jpg").write_bytes(b"train")
        with self.assertRaisesRegex(ValueError, "leaks"):
            workflow.prepare(self.root, self.root / "data.yaml")

    def test_rejects_missing_person_annotations(self):
        (self.root / "labels/train/sample.txt").write_text("1 0.5 0.5 0.1 0.1\n")
        with self.assertRaisesRegex(ValueError, "Both person"):
            workflow.prepare(self.root, self.root / "data.yaml")

    def test_rejects_nonfinite_box(self):
        (self.root / "labels/train/sample.txt").write_text("0 nan 0.5 0.1 0.1\n")
        with self.assertRaisesRegex(ValueError, "Invalid normalized"):
            workflow.prepare(self.root, self.root / "data.yaml")


if __name__ == "__main__":
    unittest.main()
