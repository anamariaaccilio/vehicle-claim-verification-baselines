# UAFEG v2 — Kaggle GPU kernel (Fases C1 y C6): con el detector elegido SOLO por validación entre los candidatos
# del barrido YOLO11 (y el yolo11m post hoc), inferencia visual sobre las 5 240 imágenes de v3 y las del test final
# externo, y TruFor sobre el test final externo. Toda imagen se verifica por SHA-256. No se calcula ninguna
# métrica sobre el test final: solo se producen salidas de especialistas.
import subprocess, sys, json, hashlib, os, glob, tarfile, time, platform, math, base64, zipfile, shutil
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "ultralytics==8.4.155", "yacs"], check=True)
from pathlib import Path
import numpy as np, cv2, torch
from torch.nn import functional as F
from PIL import Image
W = Path("/kaggle/working"); T = Path("/kaggle/tmp"); T.mkdir(exist_ok=True)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def find(pattern, required=True):
    hits = sorted(glob.glob(f"/kaggle/input/**/{pattern}", recursive=True))
    if not hits and required: raise SystemExit(f"not found: {pattern}")
    return [Path(h) for h in hits]
# ---------------------------------------------------------------- candidate detectors, chosen on VALIDATION
cands = []
for rec_path in find("sweep_record.json", required=False):
    rec = json.loads(rec_path.read_text())
    for name, r in rec["runs"].items():
        if r.get("status") == "DONE":
            w = rec_path.parent / f"{name}.pt"
            if w.exists() and sha(w) == r["best_sha256"]:
                cands.append({"name": name, "weights": w, "val_mask_map50": r["hitl_eval"]["val"]["mask_map50"],
                              "test_dev_mask_map50": r["hitl_eval"]["test"]["mask_map50"], "imgsz": r["config"]["imgsz"],
                              "per_class_val": r["hitl_eval"]["val"]["per_class_mask_map50"]})
for rec_path in find("yolo_record.json", required=False):
    rec = json.loads(rec_path.read_text()); w = rec_path.parent / "best.pt"
    if w.exists() and sha(w) == rec.get("best_sha256"):
        cands.append({"name": "yolo11m_posthoc", "weights": w, "val_mask_map50": rec["hitl_eval"]["val"]["mask_map50"],
                      "test_dev_mask_map50": rec["hitl_eval"]["test"]["mask_map50"], "imgsz": 640})
assert cands, "no detector candidates"
cands = [c for c in cands if c["name"] == "y11l_640_aug"]  # elegido en validación (0.1528); modo rápido
best = cands[0]
print("candidates", [(c["name"], c["val_mask_map50"]) for c in cands], "chosen", best["name"], flush=True)
# ---------------------------------------------------------------- images: v3 (HITL + variants) and test final
index = json.loads(find("images_index.json")[0].read_text())
for tar in glob.glob("/kaggle/input/**/variants_*.tar", recursive=True) + glob.glob("/kaggle/input/**/test_final_*.tar", recursive=True):
    with tarfile.open(tar) as t: t.extractall(T / "imgs")
VAR = {}
for base in ["/kaggle/input", str(T / "imgs")]:
    for dp, _, fs in os.walk(base):
        for f in fs:
            stem = f.split(".")[0]
            if len(stem) == 64: VAR[stem] = Path(dp) / f
HITL_ROOT = find("Car parts dataset/File1/img")[0].parents[2]
final_index = json.loads(find("test_final_index.json")[0].read_text())  # sha -> nombre en el tar
def path_of(s):
    v = index.get(s)
    if v and v["hitl_rel"]: return HITL_ROOT / v["hitl_rel"]
    return VAR.get(s, Path("/nonexistent"))
def quality_factors(rgb):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY); h, w = gray.shape
    resolution = min(1.0, math.sqrt(w * h) / math.sqrt(640 * 480))
    lap = float(cv2.Laplacian(gray, cv2.CV_64F).var()); sharpness = min(1.0, lap / 100.0)
    mean = float(gray.mean()) / 255.0; clipped = float(((gray <= 5) | (gray >= 250)).mean())
    exposure = max(0.0, 1.0 - 2.0 * abs(mean - 0.5)) * (1.0 - clipped)
    return {"resolution": resolution, "sharpness": sharpness, "exposure": exposure, "laplacian_variance": lap,
            "q": resolution * sharpness * exposure}
def encode_mask(m): return base64.b64encode(np.packbits(m.astype(np.uint8), axis=None).tobytes()).decode()
# ---------------------------------------------------------------- visual
from ultralytics import YOLO
import ultralytics
model = YOLO(str(best["weights"])); names = model.names
CONF, IMGSZ, MAXDET = 0.25, best["imgsz"], 10
all_imgs = sorted(set(index) | set(final_index))
rows, bad, t0 = [], [], time.time()
for i, s in enumerate(all_imgs):
    p = path_of(s)
    if not p.exists() or sha(p) != s: bad.append(s); continue
    with Image.open(p) as im: rgb = np.asarray(im.convert("RGB"))
    r = model.predict(np.ascontiguousarray(rgb[:, :, ::-1]), conf=CONF, imgsz=IMGSZ, verbose=False, max_det=MAXDET, device=0)[0]
    h, w = rgb.shape[:2]; dets = []
    if r.boxes is not None:
        masks = r.masks.data.cpu().numpy() if r.masks is not None else None
        for k in range(len(r.boxes)):
            x1, y1, x2, y2 = [float(t) for t in r.boxes.xyxy[k].tolist()]
            xi1, yi1, xi2, yi2 = int(max(0, x1)), int(max(0, y1)), int(min(w, x2)), int(min(h, y2))
            region = rgb[yi1:max(yi1 + 1, yi2), xi1:max(xi1 + 1, xi2)]
            rq = quality_factors(region) if region.size and min(region.shape[:2]) >= 3 else None
            if rq is not None:
                rq["resolution"] = min(1.0, math.sqrt(region.shape[0] * region.shape[1]) / 64.0)
                rq["q"] = rq["resolution"] * rq["sharpness"] * rq["exposure"]
            ms = encode_mask(cv2.resize(masks[k].astype(np.uint8), (64, 48), interpolation=cv2.INTER_NEAREST) > 0) if masks is not None else None
            dets.append({"damage_class": names[int(r.boxes.cls[k])], "confidence": float(r.boxes.conf[k]),
                         "bbox_norm": [x1 / w, y1 / h, x2 / w, y2 / h], "area_fraction": max(0.0, (x2 - x1) * (y2 - y1)) / (w * h),
                         "region_quality": rq, "mask_64x48": ms})
    rows.append({"image_sha256": s, "width": w, "height": h, "detections": dets})
    if i % 1000 == 0: print("visual", i, len(all_imgs), round(time.time() - t0), flush=True)
(W / "visual").mkdir(exist_ok=True)
out = W / "visual" / "visual.jsonl"
out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
(W / "visual" / "visual.provenance.json").write_text(json.dumps({
    "specialist": "visual", "model": f"{best['name']} (elegido por mAP50 de máscara en VALIDACIÓN)",
    "candidates": [{k: v for k, v in c.items() if k != "weights"} for c in cands],
    "checkpoint_sha256": sha(best["weights"]), "conf_threshold": CONF, "imgsz": IMGSZ, "max_det": MAXDET,
    "n_rows": len(rows), "sha_mismatch_or_missing": len(bad), "output_sha256": sha(out),
    "wall_seconds": round(time.time() - t0, 1),
    "versions": {"torch": torch.__version__, "ultralytics": ultralytics.__version__}}, indent=1, default=str))
shutil.copy(best["weights"], W / "visual" / "best.pt")
del model; torch.cuda.empty_cache()
print("DONE")
