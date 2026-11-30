"""Genera los dos kernels del barrido YOLO11 (Fase C1) con su lista de configuraciones fija."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
SWEEP = {
    "a": [{"name": "y11m_640_aug", "weights": "yolo11m-seg.pt", "imgsz": 640, "batch": 16, "epochs": 250, "patience": 50, "aug": True},
          {"name": "y11m_1024_aug", "weights": "yolo11m-seg.pt", "imgsz": 1024, "batch": 8, "epochs": 250, "patience": 50, "aug": True}],
    "b": [{"name": "y11l_640_aug", "weights": "yolo11l-seg.pt", "imgsz": 640, "batch": 16, "epochs": 250, "patience": 50, "aug": True},
          {"name": "y11l_1024_aug", "weights": "yolo11l-seg.pt", "imgsz": 1024, "batch": 6, "epochs": 250, "patience": 50, "aug": True}],
}
src = (HERE / "k_yolo_sweep/yolo_sweep.py").read_text()
for k, cfgs in SWEEP.items():
    d = HERE / f"k_yolo_sweep_{k}"
    d.mkdir(exist_ok=True)
    (d / "yolo_sweep.py").write_text(src.replace('"__CONFIGS__"', repr(json.dumps(cfgs))))
    meta = {"id": f"anamaria203/uafeg-v2-yolo-sweep-{k}", "title": f"uafeg-v2-yolo-sweep-{k}", "code_file": "yolo_sweep.py",
            "language": "python", "kernel_type": "script", "is_private": True, "enable_gpu": True, "enable_internet": True,
            "dataset_sources": ["anamaria203/uafeg-v3-code", "humansintheloop/car-parts-and-car-damages"],
            "competition_sources": [], "kernel_sources": [], "machine_shape": "NvidiaTeslaT4"}
    (d / "kernel-metadata.json").write_text(json.dumps(meta, indent=1))
    print(d)
