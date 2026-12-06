FROM pytorch/pytorch:2.0.1-cuda11.7-cudnn8-runtime@sha256:82e0d379a5dedd6303c89eda57bcc434c40be11f249ddfadfd5673b84351e806

RUN apt-get update && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-training.txt /opt/weapon/requirements-training.txt
RUN python -m pip install --no-cache-dir -r /opt/weapon/requirements-training.txt
RUN git clone https://github.com/WongKinYiu/yolov7.git /opt/yolov7 \
    && git -C /opt/yolov7 checkout a207844b1ce82d204ab36d87d496728d3d2348e7
COPY yolov7-cpu.patch /opt/weapon/yolov7-cpu.patch
RUN git -C /opt/yolov7 apply --check /opt/weapon/yolov7-cpu.patch \
    && git -C /opt/yolov7 apply /opt/weapon/yolov7-cpu.patch
COPY *.py /opt/weapon/
ENV WANDB_MODE=disabled OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 MPLCONFIGDIR=/tmp/matplotlib XDG_CACHE_HOME=/tmp/cache
WORKDIR /opt/weapon
ENTRYPOINT ["python", "/opt/weapon/run_gpu_trial.py"]
