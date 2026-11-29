"""Especialista forense v2 (Fase C3): entrenamiento, selección en validación e inferencia.

    python scripts/forensic_inpaint_v2.py train    # train v3 (C4 + aumentos Telea de cajas, solo train); elige en validación
    python scripts/forensic_inpaint_v2.py infer    # puntaje y mapa para todas las imágenes de v3 y del test final

Datos de entrenamiento (solo split train de v3):
- positivos: bloques dentro de la máscara de las variantes C4 de train y de inpaintings Telea adicionales
  (radio 3, el mismo operador de v3) de la caja envolvente de 2 polígonos anotados por foto de train, generados
  en memoria con semilla fija. Motivo: en v3 la máscara C4 es el polígono más pequeño (mediana 86 píxeles), casi
  invisible; las cajas enseñan inpaintings de tamaño realista.
- negativos: bloques fuera de las máscaras, y bloques de las fotos C0, C8 y C9 de train (controles benignos).
Selección (solo validación): configuración del boosting con mejor AUROC de imagen C4 frente a C0 en validación.
Salidas: artifacts/specialists_v2/forensic_inpaint/{model.joblib, record.json, forensic_inpaint.jsonl}.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.forensic.inpaint_detector import BLOCK, FEATURES, block_features, block_labels, image_score, mask_64x48  # noqa: E402

OUT = ROOT / "artifacts/specialists_v2/forensic_inpaint"
V3 = ROOT / "data/manifests/benchmark_v3"
EXT = ROOT / "data/manifests/test_final_externo/manifest.jsonl"
SEED = 0
BLK = 16


def load(path):
    from PIL import Image
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"))


def load_mask(path):
    from PIL import Image
    with Image.open(path) as im:
        return np.asarray(im.convert("L"))


def claims(path=V3 / "manifest.jsonl"):
    return [json.loads(l) for l in Path(path).read_text().splitlines()]


def box_inpaints(rgb, src_ann, rng, k=2):
    import cv2
    h, w = rgb.shape[:2]
    objs = [o for o in src_ann["objects"]]
    out = []
    for i in rng.choice(len(objs), size=min(k, len(objs)), replace=False):
        pts = np.asarray(objs[i]["points"]["exterior"], dtype=np.float64)
        x0, y0 = np.clip(pts.min(0), 0, [w - 1, h - 1]).astype(int)
        x1, y1 = np.clip(pts.max(0), 0, [w - 1, h - 1]).astype(int)
        if (x1 - x0) * (y1 - y0) < 64 or (x1 - x0) * (y1 - y0) > 0.25 * w * h:
            continue
        m = np.zeros((h, w), np.uint8)
        m[y0:y1 + 1, x0:x1 + 1] = 255
        out.append((cv2.inpaint(rgb, m, 3, cv2.INPAINT_TELEA), m))
    return out


def build_training(neg_per_image=40, frac_c8=0.34):
    from PIL import Image
    rng = np.random.default_rng(SEED)
    rows = [c for c in claims() if c["split"] == "train"]
    X, y = [], []
    def add(rgb, mask=None):
        f, grid = block_features(rgb, BLK)
        lab = block_labels(mask, grid, BLK, 0.25) if mask is not None else np.zeros(len(f), bool)
        pos, neg = np.flatnonzero(lab), np.flatnonzero(~lab)
        neg = rng.choice(neg, size=min(neg_per_image, len(neg)), replace=False)
        X.append(f[pos]); y.append(np.ones(len(pos)))
        X.append(f[neg]); y.append(np.zeros(len(neg)))
    t0 = time.time()
    for i, c in enumerate(rows):
        cond = c["condition"]
        if cond == "C4":
            add(load(ROOT / c["image_path"]), load_mask(ROOT / c["transformation"]["parameters"]["mask_path"]))
        elif cond == "C0":
            rgb = load(ROOT / c["image_path"])
            add(rgb)
            ann = json.loads((ROOT / c["annotation_reference"]).read_text())
            for img, m in box_inpaints(rgb, ann, rng):
                add(img, m)
        elif cond in ("C8", "C9") and c.get("image_path") and (cond == "C9" or rng.random() < frac_c8):
            add(load(ROOT / c["image_path"]))
        if i % 500 == 0:
            print(i, len(rows), round(time.time() - t0), flush=True)
    return np.concatenate(X), np.concatenate(y)


def image_scores(model, items):
    out = []
    for path in items:
        f, grid = block_features(path if isinstance(path, np.ndarray) else load(path), BLK)
        out.append(image_score(model.predict_proba(f)[:, 1]))
    return np.array(out)


def val_items(split="validation"):
    rows = [c for c in claims() if c["split"] == split and c["condition"] in ("C0", "C3", "C4", "C5")]
    seen, items = set(), []
    for c in rows:
        s = c["transformation"]["image_sha256"]
        if s in seen:
            continue
        seen.add(s)
        items.append((c["condition"], ROOT / c["image_path"]))
    return items


def val_box_items(split="validation", seed=1):
    """Inpaintings Telea de cajas (mismo operador que el aumento de train) sobre las fotos C0 de VALIDACIÓN, en memoria."""
    rng = np.random.default_rng(seed)
    out = []
    for c in claims():
        if c["split"] == split and c["condition"] == "C0":
            rgb = load(ROOT / c["image_path"])
            ann = json.loads((ROOT / c["annotation_reference"]).read_text())
            got = box_inpaints(rgb, ann, rng, k=1)
            if got:
                out.append(got[0][0])
    return out


def auroc_by_condition(scores, conds):
    from sklearn.metrics import roc_auc_score
    conds = np.array(conds)
    neg = scores[conds == "C0"]
    out = {}
    for k in ("C3", "C4", "C5", "CAJA"):
        pos = scores[conds == k]
        if len(pos):
            out[k] = float(roc_auc_score(np.r_[np.zeros(len(neg)), np.ones(len(pos))], np.r_[neg, pos]))
    return out


def cmd_train(_):
    import joblib
    from sklearn.ensemble import HistGradientBoostingClassifier
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    X, y = build_training()
    print("bloques", X.shape, "positivos", int(y.sum()), round(time.time() - t0), flush=True)
    items = val_items()
    boxes = val_box_items()
    items = items + [("CAJA", im) for im in boxes]
    conds = [c for c, _ in items]
    grid = [{"learning_rate": lr, "max_leaf_nodes": m} for lr in (0.05, 0.1) for m in (15, 31)]
    rows, best = [], None
    for cfg in grid:
        clf = HistGradientBoostingClassifier(max_iter=400, early_stopping=True, validation_fraction=0.1,
                                             class_weight="balanced", random_state=SEED, **cfg)
        clf.fit(X, y)
        sc = image_scores(clf, [p for _, p in items])
        au = auroc_by_condition(sc, conds)
        rows.append({"config": cfg, "val_auroc": au, "n_iter": int(clf.n_iter_)})
        print(cfg, au, flush=True)
        crit = (au["C4"] + au["CAJA"]) / 2
        if best is None or crit > (best[1]["C4"] + best[1]["CAJA"]) / 2:
            best = (clf, au, cfg)
    joblib.dump(best[0], OUT / "model.joblib")
    # umbral de bloque y confiabilidad fijados en validación
    sc = image_scores(best[0], [p for _, p in items])
    c0 = np.sort(sc[np.array(conds) == "C0"])
    rec = {"criterio_seleccion": "media de AUROC de imagen en VALIDACIÓN: C4 de v3 frente a C0, e inpainting Telea de cajas (fotos C0 de validación, mismo operador) frente a C0", "busqueda": rows,
           "elegida": best[2], "val_auroc": best[1], "block": BLK, "features": FEATURES,
           "n_bloques_train": int(len(y)), "n_bloques_positivos": int(y.sum()),
           "validation_c0_scores_sorted": c0.tolist(),
           "model_sha256": hashlib.sha256((OUT / "model.joblib").read_bytes()).hexdigest(),
           "wall_seconds": round(time.time() - t0, 1),
           "datos": "solo split train de v3: C4, inpaintings Telea de cajas (en memoria), C0, C8 (34 %) y C9"}
    (OUT / "record.json").write_text(json.dumps(rec, indent=1))
    print(json.dumps({k: rec[k] for k in ("elegida", "val_auroc")}, indent=1))


def cmd_infer(args):
    import bisect
    import joblib
    from scripts.build_evidence_packets import binary_entropy
    model = joblib.load(OUT / "model.joblib")
    rec = json.loads((OUT / "record.json").read_text())
    ref = rec["validation_c0_scores_sorted"]
    images = {}
    manifests = [V3 / "manifest.jsonl"] + ([EXT] if EXT.exists() and args.with_external else [])
    for m in manifests:
        for c in claims(m):
            if c.get("image_path"):
                images.setdefault(c["transformation"]["image_sha256"], c["image_path"])
    done = {}
    path = OUT / "forensic_inpaint.jsonl"
    if path.exists():
        done = {json.loads(l)["image_sha256"]: l for l in path.read_text().splitlines()}
    t0 = time.time()
    with open(path, "a") as fh:
        for i, (s, p) in enumerate(sorted(images.items())):
            if s in done:
                continue
            f, grid = block_features(load(ROOT / p), BLK)
            pr = model.predict_proba(f)[:, 1]
            score = image_score(pr)
            enc, area = mask_64x48(pr, grid)
            fh.write(json.dumps({"image_sha256": s, "score": score, "uncertainty": binary_entropy(score),
                                 "fpr_val_c0": 1.0 - bisect.bisect_left(ref, score) / len(ref),
                                 "localization_area": area, "mask_64x48": enc}, sort_keys=True) + "\n")
            if i % 500 == 0:
                print(i, len(images), round(time.time() - t0), flush=True)
    print("DONE", len(images))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["train", "infer"])
    ap.add_argument("--with-external", action="store_true")
    a = ap.parse_args()
    {"train": cmd_train, "infer": cmd_infer}[a.cmd](a)
