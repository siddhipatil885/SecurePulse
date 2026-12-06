"""Download the pinned CC BY 4.0 synthetic sample and split by source scene.

This small sample has no hard negatives. It is for a training-pipeline trial,
not evidence of real-camera detection accuracy. Never downloads paid data.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import random
import shutil
import urllib.parse
import urllib.request

REPOSITORY = "Simuletic/cctv-weapon-dataset"
REVISION = "399e79f8075c3fc091b85fa0819373652c66c409"


def download(path, target):
    url = f"https://huggingface.co/datasets/{REPOSITORY}/resolve/{REVISION}/{urllib.parse.quote(path)}"
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=90) as response:
        data = response.read(25_000_001)
    if len(data) > 25_000_000:
        raise ValueError(f"Unexpectedly large sample file: {path}")
    target.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def split_scenes(names):
    scenes = sorted({Path(name).stem.split("_")[0] for name in names})
    if len(scenes) < 5 or any(not scene.startswith("Scene") for scene in scenes):
        raise ValueError("Expected at least five explicitly named source scenes")
    random.Random(2026).shuffle(scenes)
    held_out = max(1, len(scenes) // 5)
    return {scene: ("test" if i < held_out else "val" if i < 2*held_out else "train")
            for i, scene in enumerate(scenes)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    source = args.output / "source"
    with urllib.request.urlopen(
        f"https://huggingface.co/api/datasets/{REPOSITORY}/revision/{REVISION}", timeout=30
    ) as response:
        metadata = json.load(response)
    if metadata["sha"] != REVISION or metadata.get("cardData", {}).get("license") != "cc-by-4.0":
        raise ValueError("Unexpected dataset revision or license metadata")
    files = {item["rfilename"] for item in metadata["siblings"]}
    images = sorted(p for p in files if p.startswith("samples/images/") and p.endswith(".png"))
    if not images:
        raise ValueError("Sample images not found")
    wanted = ["README.md"]
    for image in images:
        if len(Path(image).parts) != 3 or ".." in Path(image).parts:
            raise ValueError(f"Unexpected nested sample path: {image}")
        label = "samples/labels/" + Path(image).stem + ".txt"
        if label not in files:
            raise ValueError(f"Missing annotation: {label}")
        wanted.extend([image, label])
    def fetch(path):
        return path, download(path, source / path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        hashes = dict(pool.map(fetch, wanted))
    scenes = split_scenes(images)
    from PIL import Image
    dataset = args.output / "dataset"
    entries = []
    for image in images:
        scene = Path(image).stem.split("_")[0]
        split = scenes[scene]
        label = "samples/labels/" + Path(image).stem + ".txt"
        with Image.open(source / image) as decoded:
            decoded.verify()
        for kind, path in (("images", image), ("labels", label)):
            target = dataset / kind / split / Path(path).name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / path, target)
        entries.append({"image": image, "scene": scene, "split": split,
                        "image_sha256": hashes[image], "label_sha256": hashes[label]})
    from workflow import prepare
    counts = prepare(dataset, args.output / "data.yaml")
    manifest = {"creator": "Simuletic", "source": f"https://huggingface.co/datasets/{REPOSITORY}",
                "revision": REVISION, "license": "CC BY 4.0",
                "license_url": "https://creativecommons.org/licenses/by/4.0/",
                "modifications": "Class 1 renamed weapon -> firearm; scene-grouped train/val/test split",
                "purpose": "synthetic prototype only; not a production accuracy benchmark",
                "seed": 2026, "counts": counts, "files": entries}
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (args.output / "ATTRIBUTION.txt").write_text(
        "Synthetic CCTV sample by Simuletic, CC BY 4.0.\n"
        f"Source: {manifest['source']} at {REVISION}\n"
        "License: https://creativecommons.org/licenses/by/4.0/\n"
        f"Changes: {manifest['modifications']}\n")
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    main()
