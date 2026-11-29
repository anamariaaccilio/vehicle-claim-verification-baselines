# UAFEG v2 — Kaggle GPU kernel (Fase C1): barrido YOLO11-seg con presupuesto fijo sobre HITL v3.
# Entrena en train, early stopping en validación; reporta mAP de máscara/caja en val (selección) y test HITL
# (solo informativo, test de desarrollo). Ningún dato del test final externo entra aquí.
# CONFIGS se fija al generar el kernel (ver scripts/kaggle/make_yolo_sweep.py).
import subprocess, sys, json, hashlib, os, glob, tarfile, shutil, time, platform, csv
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "ultralytics==8.4.155", "albumentations"], check=True)
from pathlib import Path
CONFIGS = json.loads(os.environ.get("UAFEG_CONFIGS", '[{"name": "y11m_640_aug", "weights": "yolo11m-seg.pt", "imgsz": 640, "batch": 16, "epochs": 250, "patience": 50, "aug": true}, {"name": "y11m_1024_aug", "weights": "yolo11m-seg.pt", "imgsz": 1024, "batch": 8, "epochs": 250, "patience": 50, "aug": true}]'))
TIME_CAP_H = 2.75  # por configuración (regla: ningún entrenamiento > 6 h)
W = Path("/kaggle/working"); W.mkdir(exist_ok=True)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def find(pattern):
    hits = sorted(glob.glob(f"/kaggle/input/**/{pattern}", recursive=True))
    if not hits: raise SystemExit(f"not found: {pattern}")
    return Path(hits[0])
index = json.loads(find("images_index.json").read_text())
HITL_ROOT = find("Car parts dataset/File1/img").parents[2]
Y = W / "yolo"; Y.mkdir(exist_ok=True)
tars = glob.glob("/kaggle/input/**/yolo_labels.tar.gz", recursive=True)
if tars:
    with tarfile.open(tars[0]) as t: t.extractall(Y)
else:
    src = find("image_map.json").parent
    shutil.copytree(src / "labels", Y / "labels"); shutil.copy(src / "image_map.json", Y / "image_map.json")
imap = json.loads((Y / "image_map.json").read_text())
by_rel = {v["hitl_rel"]: k for k, v in index.items() if v["hitl_rel"]}
bad = 0
for key, rel in imap.items():
    split, name = key.split("/", 1)
    src = HITL_ROOT / rel
    if sha(src) != by_rel[rel]: bad += 1
    d = Y / "images" / split; d.mkdir(parents=True, exist_ok=True)
    if not (d / name).exists(): os.symlink(src, d / name)
assert bad == 0, f"{bad} HITL images differ from frozen v3 hashes"
names = {0: "dent", 1: "crack", 2: "scratch", 3: "flaking", 4: "broken_part", 5: "paint_chip", 6: "missing_part", 7: "corrosion"}
import yaml
(Y / "data.yaml").write_text(yaml.safe_dump({"path": str(Y), "train": "images/train", "val": "images/validation",
                                             "test": "images/test", "names": names}))
from ultralytics import YOLO
import torch, ultralytics
RECORD = {"versions": {"python": platform.python_version(), "torch": torch.__version__, "ultralytics": ultralytics.__version__,
                       "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None},
          "hitl_images": len(imap), "hitl_sha_mismatch": bad, "time_cap_h_per_config": TIME_CAP_H, "runs": {}}
AUG = dict(hsv_h=0.02, hsv_s=0.7, hsv_v=0.5, degrees=5.0, translate=0.1, scale=0.5, perspective=0.0005,
           fliplr=0.5, mosaic=1.0, mixup=0.1, copy_paste=0.1)
for cfg in CONFIGS:
    name = cfg["name"]
    t0 = time.time()
    rec = {"config": cfg, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        model = YOLO(cfg["weights"])
        rec["base_weights_sha256"] = sha(cfg["weights"])
        def _cap(tr, t0=t0, rec=rec):
            if time.time() - t0 > TIME_CAP_H * 3600: tr.stop = True; rec["stopped_by_time_cap"] = True
        model.add_callback("on_fit_epoch_end", _cap)
        args = dict(epochs=cfg["epochs"], imgsz=cfg["imgsz"], batch=cfg["batch"], patience=cfg["patience"], seed=0,
                    deterministic=True, workers=2, optimizer="auto", pretrained=True, cos_lr=True, close_mosaic=15)
        if cfg.get("aug"): args.update(AUG)
        rec["train_args"] = args
        model.train(data=str(Y / "data.yaml"), project=str(W / "runs"), name=name, exist_ok=True, device=0, **args)
        best = W / "runs" / name / "weights" / "best.pt"
        shutil.copy(best, W / f"{name}.pt")
        rec["best_sha256"] = sha(W / f"{name}.pt")
        rec["train_seconds"] = round(time.time() - t0, 1)
        rec["epochs_run"] = sum(1 for _ in csv.DictReader(open(W / "runs" / name / "results.csv")))
        m = YOLO(str(W / f"{name}.pt"))
        res = {}
        for split in ["val", "test"]:
            r = m.val(data=str(Y / "data.yaml"), split=split, imgsz=cfg["imgsz"], batch=8, device=0, plots=False,
                      project=str(W / "runs"), name=f"eval_{name}_{split}", exist_ok=True)
            idx = list(r.ap_class_index)
            res[split] = {"mask_map50": float(r.seg.map50), "mask_map50_95": float(r.seg.map),
                          "box_map50": float(r.box.map50), "box_map50_95": float(r.box.map),
                          "per_class_mask_map50": {names[int(c)]: float(v) for c, v in zip(idx, r.seg.ap50)},
                          "per_class_box_map50": {names[int(c)]: float(v) for c, v in zip(idx, r.box.ap50)}}
            print(name, split, res[split], flush=True)
        rec["hitl_eval"] = res
        rec["status"] = "DONE"
    except Exception as e:
        import traceback; traceback.print_exc()
        rec["status"] = f"FAILED: {type(e).__name__}: {e}"
    rec["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    RECORD["runs"][name] = rec
    json.dump(RECORD, open(W / "sweep_record.json", "w"), indent=1)
    shutil.rmtree(W / "runs" / name / "weights", ignore_errors=True)
shutil.rmtree(W / "yolo", ignore_errors=True)
print("DONE")
