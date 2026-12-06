# Weapon detection integration and GPU handoff

## Current status

SecurePulse accepts opt-in firearm labels from Frigate and creates HIGH
`WEAPON_DETECTED` incidents requiring human review. Exact, case-insensitive labels
and `WEAPON_DETECTION_MIN_CONFIDENCE` (default 0.8) gate classification. The feature
is disabled by default. Detection updates can cross the confidence threshold even
without an external security engine. Person events retain their existing route. A firearm incident remains open when
the source track ends; only the operator workflow resolves it. Confidence can
first cross the threshold on either an update or final event, and newly created
incidents are published to the operator stream. Redelivered receipts are deduplicated.

This is backend integration and model preparation tooling. A three-epoch CPU trial now produced a local checkpoint and ONNX artifacts, but
its held-out accuracy is too low for use. No working TensorRT engine or real-camera
accuracy result is included. See WEAPON_GPU_HANDOFF.md for the next run.

## Selected starting point and dataset candidate

Starting checkpoint: official `yolov7_training.pt` from the
[YOLOv7 v0.1 release](https://github.com/WongKinYiu/yolov7/releases/tag/v0.1), using
[upstream custom training](https://github.com/WongKinYiu/yolov7#transfer-learning).
Use the upstream repository in a separate directory. Record its commit and the
checkpoint SHA-256 with each training run. Upstream code is GPL-3.0; retain the
applicable notices. This checkpoint is a transfer-learning starting point, not a
trained firearm detector.

Candidate research dataset: [YouTube-GDD](https://github.com/UCAS-GYX/YouTube-GDD).
Its author documents 0=person and 1=gun annotations. Rename class 1 to `firearm`
without changing numeric labels. Use the full labels, not `labels_only_gun.zip`.
The repository has an Apache-2.0 license, but source video/image reuse rights
remain to be established before adopting the images for this deployment. No
YouTube-GDD images have been downloaded or redistributed in this branch. The
separate licensed synthetic sample and official starting weights are stored only
in the ignored `.weapon-training/` directory for the local prototype trial.

The model must retain TWO classes: `0 person`, `1 firearm`. Firearms-only refers
to the weapon scope; replacing person detection with a one-class model would
remove the existing capability. A combined model still requires a person accuracy
regression check before replacement. Include unarmed-person footage and difficult
negative examples (phones, tools, umbrellas) with complete annotations.

Keep whole source videos/camera sessions in one split. The published dataset notes
that some source videos span folds, so its published split alone is insufficient
for measuring generalization to unseen scenes. The preparation script rejects
identical image content across splits; it cannot identify related video frames or
missing annotations. Inspect those separately. Keep local camera evaluation
footage outside all training and tuning sets.

## Local tooling

`tools/weapon_detection/workflow.py` validates a local YOLO dataset, writes a data
file, and invokes an external upstream checkout for training, evaluation or export.
It does not download anything. Dataset layout:

```text
dataset/
  images/{train,val,test}/...jpg
  labels/{train,val,test}/...txt
```

Each label line is `class x_center y_center width height` in normalized units.
An empty label file means a manually verified negative image. Missing files,
unknown classes, invalid boxes, missing classes per split, and exact image leakage
are rejected. Images must be decoded/visually inspected before training; this
validator checks annotations and file content hashes, not image decoding.

Run on the training host from the SecurePulse root (paths below are examples):

```bash
python tools/weapon_detection/workflow.py prepare --dataset /data/person-firearm --output /data/person-firearm.yaml
python tools/weapon_detection/workflow.py train --yolov7 /opt/yolov7 --weights /models/yolov7_training.pt --data /data/person-firearm.yaml --batch 2 --epochs 100
python tools/weapon_detection/workflow.py evaluate --yolov7 /opt/yolov7 --weights /opt/yolov7/runs/train/securepulse-person-firearm/weights/best.pt --data /data/person-firearm.yaml --batch 2
python tools/weapon_detection/workflow.py export --yolov7 /opt/yolov7 --weights /opt/yolov7/runs/train/securepulse-person-firearm/weights/best.pt
```

Use the actual run directory printed by upstream (it increments names on repeated
runs). The wrapper uses the same Python environment as the caller: install the
upstream YOLOv7 dependencies and its supported PyTorch/CUDA environment there.
Avoid replacing the backend environment with training dependencies. Batch 2 at
640 pixels is a starting setting for the 6 GB GPU, not a measured capacity claim;
reduce batch size if memory is exhausted. No training runtime is verified locally.

## Export compatibility gate — still required

The export command produces a standard grid-decoded **intermediate ONNX** file.
It is NOT deployable directly into Frigate 0.13.2. The upstream exporter catches
some failures internally; the wrapper checks for a newly created artifact, but
that is not an inference or numerical parity check.

Directly inspected [Frigate v0.13.2 TensorRT source](https://github.com/blakeblackshear/frigate/blob/v0.13.2/frigate/detectors/plugins/tensorrt.py)
requires exactly one input and ONE output binding, despite a stale postprocessing
docstring mentioning 2 or 3 outputs. The output consists of float32 rows:

```text
normalized_top_left_x, normalized_top_left_y, normalized_width,
normalized_height, objectness, class_id, class_probability
```

A standard two-class YOLO output also has seven fields but different meanings
(center coordinates in pixels and separate class probabilities). Matching its
shape is insufficient. The local `adapt_onnx.py` converter implements normalized top-left boxes,
best-class selection, per-class non-maximum suppression (IoU 0.45), confidence
filtering at 0.4, and a globally ranked, zero-padded output of 20 detections.
Its graph semantics are tested using synthetic outputs with the ONNX reference
evaluator. An actual YOLOv7 architecture with random weights also passed CPU
PyTorch/ONNX parity and adapted ONNX Runtime inference at 640 pixels. Trained-model
parity and TensorRT compilation remain unverified. Do not just rename ONNX to `.trt` or compile the raw
ONNX and assume it is compatible. Standard end-to-end exports with multiple NMS
outputs also fail this older detector's binding contract.

Install graph tooling in a separate export environment, then adapt the intermediate:

```bash
python -m pip install -r tools/weapon_detection/requirements-export.txt
python tools/weapon_detection/adapt_onnx.py /models/best.onnx /models/person-firearm-frigate.onnx --size 640
```

Only use the two-class checkpoint trained with the documented class order. Graph
shapes cannot prove class names. The converter intentionally rejects other opset,
input, or output contracts. Its ONNX uses standard NonMaxSuppression/TopK operators;
importer support and performance must be checked in the target TensorRT version.
Do not interpret passing CPU graph tests as a successful TensorRT conversion.

Compile the adapted graph using `trtexec` from the matching TensorRT SDK in the
Frigate GPU environment, keeping input and output bindings float32 even if internal
FP16 computation is enabled:

```bash
trtexec --onnx=/models/person-firearm-frigate.onnx --saveEngine=/models/person-firearm.trt --fp16
```

If `trtexec` is absent from the runtime image, use the matching SDK build environment;
do not silently use a different TensorRT release. If NMS import or dynamic selection
fails, stop and fix/validate the converter against that runtime; do not deploy the
raw graph or bypass suppression.

Compile the engine on the target RTX 4050 using the TensorRT
version in `ghcr.io/blakeblackshear/frigate:0.13.2-tensorrt`. The engine checker
must run inside that environment:

```bash
python /workspace/tools/weapon_detection/inspect_engine.py /models/person-firearm.trt --size 640
```

This checker validates bindings/dtypes only. It cannot prove coordinate semantics,
class IDs, model accuracy or numerical parity. Verify these with known annotated
images using both PyTorch and the compiled engine before any camera rollout.

## Host deployment and acceptance sequence

1. Start Docker Desktop and verify GPU passthrough without starting SecurePulse:
   `docker run --rm --gpus all nvidia/cuda:12.2.0-base-ubuntu22.04 nvidia-smi`.
2. Resolve dataset use, prepare the two-class data, train, evaluate, adapt and
   compile as above. Record hashes, source commits, class order, input size,
   TensorRT/CUDA versions, validation results and per-class metrics.
3. Use an isolated Frigate config and isolated MQTT broker/topic namespace for
   testing. Never publish synthetic detections to the production broker.
4. Configure the TensorRT image and GPU reservation with `device_ids: ['0']` and
   `capabilities: [gpu]`; do not also specify `count`. Disable automatic default
   model generation using `YOLO_MODELS=""`. Point `model.path` at the verified
   engine, use RGB/NCHW and matching dimensions, and set the custom label map to
   `{0: person, 1: firearm}`. Keep both labels in global AND camera-level track
   lists. Do not reuse person area filters for the much smaller firearm class.
5. Confirm person detections still work. Compare false alerts, missed firearms,
   person recall, inference latency, skipped frames, and GPU memory across all
   three cameras, including day/night and expected distances. Report failures;
   no fixed accuracy or speed claim is made by this branch.
6. Only then enable the backend in staging with:
   `WEAPON_DETECTION_ENABLED=true`, `WEAPON_DETECTION_LABELS=firearm`, and the
   evaluated confidence threshold. Confirm a real Frigate event creates one
   operator incident with evidence and requires review. Check new/update/end
   lifecycle handling and MQTT redelivery. Do not infer permission for automatic
   responder dispatch from a model prediction.
7. Roll back by disabling the backend flag and restoring the previously saved
   Frigate image/config/model. Restart the affected services and verify person
   detection. Keep candidate artifacts for diagnosis outside Git.

## Local verification

The focused backend suite covers label parsing, disabled/below-threshold handling,
exact matches, person routing, threshold-crossing updates and existing processor
behavior. The tooling tests cover class preservation, invalid boxes, leakage, output
coordinates, class mapping, confidence, NMS, no detections, and top-20 output limits.

```bash
PYTHONPATH=backend python -m pytest backend/tests/test_weapon_detection.py backend/tests/test_event_processor.py backend/tests/security/test_frigate_adapter.py -q
python -m unittest discover -s tools/weapon_detection -p 'test_*.py' -v
```

These tests do not exercise training, actual model inference, TensorRT, live MQTT,
physical cameras or notification delivery.

## Reproducing the CPU architecture check

The checked upstream revision is `a207844b1ce82d204ab36d87d496728d3d2348e7`.
Unlike the example in upstream's README, this revision ships
`cfg/training/yolov7.yaml`, not `yolov7-custom.yaml`. Our training wrapper uses the
shipped config; upstream overrides its class count from the two-class data file.

Use a separate Python 3.11 environment for this check. The ONNX Runtime version
below needs NumPy >=1.24.2, whereas upstream training requests NumPy <1.24; do not
install this export environment over the training environment.

```bash
python3.11 -m venv /tmp/securepulse-cpu-export
/tmp/securepulse-cpu-export/bin/python -m pip install -r tools/weapon_detection/requirements-cpu-smoke.txt
git clone https://github.com/WongKinYiu/yolov7.git /tmp/yolov7-export
git -C /tmp/yolov7-export checkout a207844b1ce82d204ab36d87d496728d3d2348e7
MPLCONFIGDIR=/tmp/securepulse-mpl XDG_CACHE_HOME=/tmp/securepulse-cache /tmp/securepulse-cpu-export/bin/python tools/weapon_detection/smoke_export.py --yolov7 /tmp/yolov7-export --output /tmp/yolov7-smoke-output --size 640
```

The output directory must be new. It contains artifacts named `UNTRAINED-*`, which
must never be deployed. The small checked-in `tools/weapon_detection/cpu_export_report.json`
records the observed versions, source revision, shapes and numerical difference.
The experiment used random weights, without datasets or pretrained weights. It
checks software compatibility, not detection accuracy, latency on the target GPU,
or a working production firearm detector.

## Dataset licensing follow-up

For an initial training-pipeline experiment there is a separately published
[Simuletic synthetic sample](https://huggingface.co/datasets/Simuletic/cctv-weapon-dataset/blob/main/README.md)
under CC BY 4.0, with `0 person` and `1 weapon` (firearms in this sample). Retain
creator/source/license attribution and document the `weapon` to `firearm` label
rename. The card reports only 141 images and no hard negatives; this is a prototype
source, not sufficient evidence for deployment readiness. Nothing from the paid
full dataset is required or purchased. Representative real camera footage and
negative examples remain necessary before operational validation. The separate
YouTube-GDD image-rights question above is unresolved; this sample's license does
not resolve rights for that other dataset.

## Local prototype result and GPU continuation

A three-epoch CPU trial at 320 pixels completed on the pinned 141-image synthetic
sample. Whole scenes were assigned to 90 training, 33 validation and 18 test images.
The held-out firearm mAP@0.5 was 0.000139 (fraction). The model is not usable as a
firearm detector; this run verifies training and artifact generation only.
The trained checkpoint passed CPU export parity on one held-out image, with no
output above the adapter's 0.4 confidence threshold on that image.

`tools/weapon_detection/prototype_trial_report.json` records exact hashes and
results. Dataset attribution, downloaded source files, checkpoints and detailed
logs are in the ignored `.weapon-training/` directory. They are not added to Git.

An upstream CPU-loss bug was reached during the first run. The retained
`yolov7-cpu.patch` changes six empty-target tensor allocations in ComputeLossOTA
from hard-coded cuda:0 to targets.device. Apply it to the pinned upstream checkout
before a CPU run. The GPU Dockerfile includes this patch as well.

Use [WEAPON_GPU_HANDOFF.md](WEAPON_GPU_HANDOFF.md) for the pinned container and
single-command 30-epoch GPU trial. GPU passthrough, the container build, TensorRT
compilation, real-camera accuracy and production notification delivery still need
verification on the teammate's device.
