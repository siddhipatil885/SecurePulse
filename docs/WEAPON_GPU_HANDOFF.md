# GPU handoff: SecurePulse person + firearm prototype

Start here on the teammate's Windows RTX 4050 machine with Docker Desktop in Linux
container mode. This is a training trial and integration handoff, not a request to
replace the running Frigate stack. Keep existing person detection working until
the candidate passes both firearm and person evaluation.

## What is ready

- Opt-in backend firearm classification with operator review, late-confidence
  detection, receipt deduplication and preserved incidents when source tracks end.
- Pinned synthetic sample download, scene-separated splits and annotation checks.
- A pinned GPU training image definition and one command for training, held-out
  evaluation, ONNX export and Frigate-format adaptation.
- CPU-tested architecture/export conversion and a completed three-epoch prototype.

The local prototype's held-out firearm mAP@0.5 was **0.000139** (fraction, not percent)
on only 13 firearm annotations in 18 synthetic test images. It is NOT suitable for
deployment. Three epochs verified the pipeline, not model quality. The sample lacks
hard negatives and cannot validate real-camera performance. Retain the two classes
`0 person`, `1 firearm`; do not relabel all persons as weapons.

## Transfer and repository state

The handoff ZIP contains `tools/weapon_detection/`, these runbooks and a
`backend-integration.patch`. It excludes all secrets, images and binary weights.
No GitHub push is required to transfer this ZIP. Extract it into a separate working
directory. The GPU commands below run from that directory and do not need the
backend patch applied.

For later backend integration, use a clean feature worktree in SecurePulse. The
patch was generated against base commit `6068b3e0a7f0b5e12be9b4cd8183377b3793c864`; run `git apply --check` before
applying it, and resolve any conflicts against the actual current branch. Preserve
all existing teammate changes. The patch includes the new backend classifier and
tests; run the checks in WEAPON_DETECTION.md after integration. Nothing in this
handoff authorizes changing production settings or pushing to GitHub.

## Windows PowerShell commands

Start Docker Desktop first, then run from the extracted handoff directory:

```powershell
docker run --rm --gpus all nvidia/cuda:12.2.0-base-ubuntu22.04 nvidia-smi
```

Continue only if the RTX 4050 is visible. Build and run the trial:

```powershell
docker build -t securepulse-weapon-training -f tools/weapon_detection/Dockerfile tools/weapon_detection
New-Item -ItemType Directory -Force .weapon-training | Out-Null
$weaponWork = (Resolve-Path .weapon-training).Path
docker run --rm --gpus all --shm-size=2g --mount "type=bind,source=$weaponWork,target=/work" securepulse-weapon-training --output /work/gpu-trial --epochs 30 --batch 2 --size 640
```

The output directory must be new. Choose a different name for a repeated trial;
failed logs and partial results are retained. If memory runs out, use batch 1 in a
new run. No application ports, database, camera credentials, or live MQTT broker
are mounted. The container downloads only the free pinned sample and the official
YOLOv7 starting checkpoint. No cloud training or paid data is used.

The Docker image tag/digest was checked against the registry. The Docker build and
GPU execution have NOT been run on the local Mac. The Python training path,
dataset preparation, CPU export and numerical checks were exercised locally.

## Results and next actions

Read `.weapon-training/gpu-trial/run-report.json` and the stage logs. Training logs
are written to the mounted folder while running. A completed run creates:

- `sample/manifest.json` and `sample/ATTRIBUTION.txt` with source revision, hashes,
  CC BY 4.0 attribution, scene membership and label rename.
- `runs/securepulse-person-firearm/weights/best.pt`, selected on validation data.
- `evaluation.log`, reporting the separate held-out test results.
- `best.onnx` and `prototype-frigate.onnx` beside the checkpoint.

The script leaves `deployment_ready=false` even after training succeeds. Review
per-class results and false detections on representative local camera footage,
including unarmed people and look-alike objects. Do not tune using the held-out
test scenes and then claim them as an independent benchmark.

The training container is NOT the engine-build environment. Compile the adapted
ONNX on the RTX 4050 with the exact TensorRT version used by Frigate 0.13.2, then
run `inspect_engine.py` there. Standard ONNX NMS/TopK importer compatibility is
still unverified on that runtime. See WEAPON_DETECTION.md for the exact output
contract, compilation checks, isolated staging steps and rollback.

Use `verify_export.py` in the separate CPU export environment to compare a trained
checkpoint with its ONNX exports on a known image. It checks exact class order,
numerical agreement and output bounds; it does not measure detector accuracy.

If using an AI assistant on the GPU machine, give it this directory and ask it to
follow this runbook, fix local setup issues, retain logs and report measured results.
The prior host information is already documented; no additional information round
with the other workstation is needed for this training trial.
