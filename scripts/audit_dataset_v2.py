"""Auditoría exhaustiva del benchmark v3 (Fase A1 del cierre v2). No modifica v3.

    python scripts/audit_dataset_v2.py shortcuts     # atajos: modelos triviales con metadatos
    python scripts/audit_dataset_v2.py balance       # balance de clases, condiciones y daños por partición
    python scripts/audit_dataset_v2.py narratives    # diversidad léxica y plantillas
    python scripts/audit_dataset_v2.py leakage       # fugas: dHash/pHash + embeddings DINOv2 entre particiones
    python scripts/audit_dataset_v2.py labels        # calidad de etiquetas: desacuerdo detector/anotación

Salidas en data/qa/auditoria_v2/*.json. Todo lo que se reporta sale de estos archivos.
La auditoría es automática: ninguna parte cuenta como revisión humana.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BUNDLE = ROOT / "data/manifests/benchmark_v3"
OUT = ROOT / "data/qa/auditoria_v2"
LABELS = ("SUPPORTED", "SUSPICIOUS", "INSUFFICIENT")


def load_claims():
    return [json.loads(l) for l in (BUNDLE / "manifest.jsonl").read_text().splitlines()]


def save(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    print("escrito", OUT / name)


# ------------------------------------------------------------------ shortcuts
def png_info(path: Path) -> dict:
    """Rasgos de contenedor que no dependen de los píxeles."""
    data = path.read_bytes()
    out = {"ext_png": float(path.suffix.lower() == ".png"), "ext_jpg": float(path.suffix.lower() in (".jpg", ".jpeg")),
           "n_idat": float(data.count(b"IDAT")), "has_exif": float(b"Exif" in data[:4096] or b"eXIf" in data[:4096]),
           "has_text_chunk": float(b"tEXt" in data or b"iTXt" in data or b"zTXt" in data)}
    return out


def meta_features(c: dict, cache: dict) -> dict:
    f = {}
    text = c.get("narrative_text")
    f["has_text"] = float(text is not None)
    f["text_chars"] = float(len(text)) if text else 0.0
    f["text_words"] = float(len(text.split())) if text else 0.0
    f["has_image"] = float(c.get("image_path") is not None)
    if c.get("image_path"):
        p = ROOT / c["image_path"]
        if p not in cache:
            from PIL import Image
            with Image.open(p) as im:
                w, h = im.size
                mode = im.mode
            size = p.stat().st_size
            cache[p] = {"file_bytes": float(size), "width": float(w), "height": float(h), "aspect": w / h,
                        "bytes_per_pixel": size / (w * h), "mode_rgba": float(mode == "RGBA"), **png_info(p)}
        f.update(cache[p])
    return f


GROUPS = {
    "contenedor (tamaño, bytes/píxel, extensión, chunks, EXIF)": ["file_bytes", "bytes_per_pixel", "ext_png", "ext_jpg",
                                                                  "n_idat", "has_exif", "has_text_chunk", "mode_rgba"],
    "geometría (ancho, alto, aspecto)": ["width", "height", "aspect"],
    "longitud del relato (caracteres, palabras)": ["text_chars", "text_words"],
    "presencia de modalidades": ["has_text", "has_image"],
}


def cmd_shortcuts(_):
    from sklearn.ensemble import GradientBoostingClassifier
    from sklearn.metrics import balanced_accuracy_score
    claims = [c for c in load_claims() if c["condition"] != "C10"]
    cache = {}
    feats = [meta_features(c, cache) for c in claims]
    names = sorted({k for f in feats for k in f})
    X = np.array([[f.get(k, 0.0) for k in names] for f in feats], dtype=np.float64)
    split = np.array([c["split"] for c in claims])
    cond = np.array([c["condition"] for c in claims])
    lab = np.array([c["expected_label"] for c in claims])
    tr, va = split == "train", split == "validation"
    res = {"n_train": int(tr.sum()), "n_validation": int(va.sum()), "features": names, "targets": {}}

    def fit(cols, target, mask_tr=tr, mask_va=va):
        idx = [names.index(c) for c in cols]
        clf = GradientBoostingClassifier(n_estimators=150, max_depth=3, random_state=0)
        clf.fit(X[mask_tr][:, idx], target[mask_tr])
        pred = clf.predict(X[mask_va][:, idx])
        acc = float((pred == target[mask_va]).mean())
        bal = float(balanced_accuracy_score(target[mask_va], pred))
        maj = Counter(target[mask_tr]).most_common(1)[0][0]
        chance_bal = 1.0 / len(set(target[mask_tr]))
        return {"accuracy": acc, "balanced_accuracy": bal, "majority_accuracy": float((target[mask_va] == maj).mean()),
                "chance_balanced_accuracy": chance_bal}

    for tname, target in (("condicion", cond), ("clase", lab)):
        block = {}
        for g, cols in {**GROUPS, "todos los metadatos": names}.items():
            block[g] = fit(cols, target)
        res["targets"][tname] = block
    # Pruebas dirigidas, dentro de las imágenes presentes: ¿el contenedor distingue manipulado de original?
    img = np.array([c.get("image_path") is not None for c in claims])
    edited = np.isin(cond, ["C3", "C4", "C5"])
    orig = np.isin(cond, ["C0", "C1", "C6"])
    m = img & (edited | orig)
    y = np.where(edited, "editada", "original")
    res["dirigida_editada_vs_original"] = {g: fit(cols, y, tr & m, va & m) for g, cols in GROUPS.items()
                                           if g.startswith("contenedor") or g.startswith("geometría")}
    benign = cond == "C8"
    m2 = img & (benign | orig)
    y2 = np.where(benign, "C8", "original")
    res["dirigida_C8_vs_original"] = {g: fit(cols, y2, tr & m2, va & m2) for g, cols in GROUPS.items()
                                      if g.startswith("contenedor") or g.startswith("geometría")}
    # Contenedor por condición (descriptivo)
    desc = defaultdict(lambda: defaultdict(list))
    for f, c in zip(feats, claims):
        if "file_bytes" in f:
            desc[c["condition"]]["bytes_per_pixel"].append(f["bytes_per_pixel"])
            desc[c["condition"]]["ext"].append("png" if f["ext_png"] else "jpg")
    res["contenedor_por_condicion"] = {k: {"bytes_per_pixel_mediana": float(np.median(v["bytes_per_pixel"])),
                                           "extensiones": dict(Counter(v["ext"]))} for k, v in sorted(desc.items())}
    # ¿Qué rasgos llegan a los sistemas? (inspección del código del grafo y de los baselines planos)
    res["consumo_por_sistemas"] = {
        "file_size_bytes / file_format": "guardados en ImageQuality del EvidencePacket pero NO leídos por uafeg.thesis_graph "
                                         "(nodo source = resolución, nitidez, exposición, q, s) ni por flat_features",
        "B0 (reglas)": "src.fusion.features.build_feature_vector: ver campo b0_usa_tamano",
    }
    src = (ROOT / "src/fusion/features.py").read_text()
    res["b0_usa_tamano"] = bool(re.search(r"file_size", src))
    save("atajos.json", res)


# ------------------------------------------------------------------ balance
def cmd_balance(_):
    claims = load_claims()
    by = defaultdict(lambda: defaultdict(Counter))
    for c in claims:
        s = c["split"]
        by["clase"][s][c["expected_label"]] += 1
        by["condicion"][s][c["condition"]] += 1
        if c["condition"] == "C0":
            for d in c["annotated_damage_classes"]:
                by["tipo_de_dano_fuentes"][s][d] += 1
            for d in c["metadata"]["asserted_damage_classes"]:
                by["tipo_afirmado"][s][d] += 1
    sm = [json.loads(l) for l in (ROOT / "data/processed/damage_specialist/source_manifest.jsonl").read_text().splitlines()]
    for r in sm:
        for a in r["annotations"]:
            by["objetos_por_clase"][r["split"]][a["damage_class"]] += 1
    out = {k: {s: dict(sorted(c.items())) for s, c in v.items()} for k, v in by.items()}
    # chi-cuadrado de homogeneidad de la distribución de objetos por clase entre particiones
    from scipy.stats import chi2_contingency
    tests = {}
    for key in ("objetos_por_clase", "tipo_de_dano_fuentes"):
        cats = sorted({k for s in out[key].values() for k in s})
        table = np.array([[out[key][s].get(k, 0) for k in cats] for s in ("train", "validation", "test")])
        chi2, p, dof, _ = chi2_contingency(table)
        tests[key] = {"chi2": float(chi2), "p": float(p), "dof": int(dof)}
    out["homogeneidad_entre_particiones"] = tests
    save("balance.json", out)


# ------------------------------------------------------------------ narratives
def cmd_narratives(_):
    claims = [c for c in load_claims() if c.get("narrative_text")]
    texts = [c["narrative_text"] for c in claims]
    tokens = [w for t in texts for w in re.findall(r"\w+", t.lower())]
    uniq = Counter(texts)
    templ = Counter(c["provenance"]["narrative_template_id"] for c in claims)
    # Esqueleto: el texto sin el término de daño
    from src.data.claim_benchmark import DAMAGE_TERMS
    def skeleton(t):
        for term in sorted(DAMAGE_TERMS.values(), key=len, reverse=True):
            t = t.replace(term, "<DAÑO>")
        return t
    skel = Counter(skeleton(t) for t in texts)
    by_split = defaultdict(set)
    for c in claims:
        by_split[c["split"]].add(c["narrative_text"])
    out = {"n_relatos": len(texts), "textos_unicos": len(uniq), "esqueletos_unicos": len(skel),
           "tokens": len(tokens), "tipos": len(set(tokens)), "ttr": len(set(tokens)) / len(tokens),
           "plantillas_unicas": len(templ), "top_esqueletos": skel.most_common(10),
           "textos_test_vistos_en_train": len(by_split["test"] & by_split["train"]),
           "textos_test": len(by_split["test"]),
           "textos_validation_vistos_en_train": len(by_split["validation"] & by_split["train"]),
           "textos_validation": len(by_split["validation"]),
           "diagnostico": ("relatos plantillados: el texto exacto de test aparece casi siempre en train; "
                           "un clasificador de texto puede memorizar las plantillas")}
    save("relatos.json", out)


# ------------------------------------------------------------------ leakage
def phash(path: Path) -> int:
    from PIL import Image
    import cv2
    with Image.open(path) as im:
        g = np.asarray(im.convert("L").resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float32)
    d = cv2.dct(g)[:8, :8]
    bits = (d > np.median(d)).flatten()
    v = 0
    for b in bits:
        v = (v << 1) | int(b)
    return v


def cmd_leakage(args):
    import torch
    from PIL import Image
    from transformers import AutoImageProcessor, AutoModel
    audit = json.loads((BUNDLE / "dataset_audit.json").read_text())
    splits = json.loads((BUNDLE / "splits.json").read_text())["sources"]
    srcs = audit["sources"]
    ids = [s["source_image_id"] for s in srcs]
    sp = np.array([splits[i]["split"] for i in ids])
    grp = np.array([splits[i]["group_id"] for i in ids])
    ph = [phash(ROOT / s["image_path"]) for s in srcs]
    dh = [int(s["dhash128"], 16) for s in srcs]
    torch.set_num_threads(args.threads)
    name = "facebook/dinov2-small"
    proc = AutoImageProcessor.from_pretrained(name)
    model = AutoModel.from_pretrained(name, dtype=torch.float32).eval()
    embs = []
    with torch.no_grad():
        for k in range(0, len(srcs), 16):
            ims = []
            for s in srcs[k:k + 16]:
                with Image.open(ROOT / s["image_path"]) as im:
                    ims.append(im.convert("RGB"))
            out = model(**proc(images=ims, return_tensors="pt"))
            e = out.last_hidden_state[:, 0]
            embs.append(torch.nn.functional.normalize(e, dim=1).numpy())
            print(k, flush=True)
    E = np.concatenate(embs)
    S = E @ E.T
    np.fill_diagonal(S, -1)
    pairs = []
    n = len(ids)
    for i in range(n):
        for j in range(i + 1, n):
            ham_p = (ph[i] ^ ph[j]).bit_count()
            ham_d = (dh[i] ^ dh[j]).bit_count()
            if S[i, j] >= args.cos or ham_p <= 10 or ham_d <= 12:
                pairs.append({"a": ids[i], "b": ids[j], "split_a": sp[i], "split_b": sp[j],
                              "mismo_grupo": bool(grp[i] == grp[j]), "coseno_dinov2": float(S[i, j]),
                              "hamming_phash64": ham_p, "hamming_dhash128": ham_d})
    cross = [p for p in pairs if p["split_a"] != p["split_b"]]
    # distribución del vecino más cercano entre particiones distintas
    nn_cross = []
    for i in range(n):
        other = sp != sp[i]
        nn_cross.append(float(S[i, other].max()))
    out = {"modelo_embeddings": name + " (Apache-2.0), token CLS normalizado", "umbral_coseno": args.cos,
           "umbral_phash64": 10, "umbral_dhash128": 12, "n_fuentes": n,
           "pares_candidatos": len(pairs), "pares_entre_particiones": len(cross),
           "pares_entre_particiones_detalle": sorted(cross, key=lambda p: -p["coseno_dinov2"]),
           "pares_misma_particion_distinto_grupo": sum(1 for p in pairs if p["split_a"] == p["split_b"] and not p["mismo_grupo"]),
           "vecino_mas_cercano_otra_particion": {"p50": float(np.median(nn_cross)), "p99": float(np.quantile(nn_cross, 0.99)),
                                                 "max": float(max(nn_cross))}}
    np.save(OUT / "dinov2_embeddings.npy", E)
    (OUT / "dinov2_ids.json").write_text(json.dumps(ids))
    save("fugas.json", out)


# ------------------------------------------------------------------ labels
def cmd_labels(args):
    """Desacuerdo detector/anotación por imagen original (validación y test: fuera de muestra del detector).
    Señales: (a) objeto anotado sin ninguna detección de la misma clase con IoU>=0.3 (posible etiqueta espuria o
    detector débil); (b) detección con confianza >= 0.6 sin ningún objeto anotado con IoU>=0.3 (posible anotación
    faltante). Se priorizan imágenes con muchas señales para la inspección visual."""
    vis_path = Path(args.visual) if args.visual else ROOT / "artifacts/specialists_posthoc/yolo11m/visual.jsonl"
    vis = {json.loads(l)["image_sha256"]: json.loads(l) for l in vis_path.read_text().splitlines()}
    sm = {json.loads(l)["source_image_id"]: json.loads(l)
          for l in (ROOT / "data/processed/damage_specialist/source_manifest.jsonl").read_text().splitlines()}
    audit = {s["source_image_id"]: s for s in json.loads((BUNDLE / "dataset_audit.json").read_text())["sources"]}
    from scripts.build_evidence_packets import iou
    rows = []
    for sid, src in sm.items():
        a = audit[sid]
        v = vis.get(a["file_sha256"])
        if v is None:
            continue
        w, h = a["width"], a["height"]
        gts = [(x["damage_class"], [x["bbox"]["x_min"] / w, x["bbox"]["y_min"] / h, x["bbox"]["x_max"] / w, x["bbox"]["y_max"] / h])
               for x in src["annotations"]]
        dets = v["detections"]
        unmatched_gt = sum(1 for cls, b in gts if not any(d["damage_class"] == cls and iou(d["bbox_norm"], b) >= 0.3 for d in dets))
        unmatched_gt_any = sum(1 for cls, b in gts if not any(iou(d["bbox_norm"], b) >= 0.3 for d in dets))
        conf_fp = sum(1 for d in dets if d["confidence"] >= 0.6 and not any(iou(d["bbox_norm"], b) >= 0.3 for _, b in gts))
        cls_conflict = sum(1 for d in dets if d["confidence"] >= 0.6 and any(iou(d["bbox_norm"], b) >= 0.5 and cls != d["damage_class"] for cls, b in gts)
                           and not any(iou(d["bbox_norm"], b) >= 0.5 and cls == d["damage_class"] for cls, b in gts))
        rows.append({"source_image_id": sid, "split": src["split"], "n_gt": len(gts), "n_det": len(dets),
                     "gt_sin_deteccion_misma_clase": unmatched_gt, "gt_sin_deteccion_alguna": unmatched_gt_any,
                     "deteccion_confiada_sin_gt": conf_fp, "conflicto_de_clase_confiado": cls_conflict})
    def summary(rs):
        n_gt = sum(r["n_gt"] for r in rs)
        return {"imagenes": len(rs), "objetos_anotados": n_gt,
                "frac_gt_sin_deteccion_alguna": sum(r["gt_sin_deteccion_alguna"] for r in rs) / max(1, n_gt),
                "frac_gt_sin_deteccion_misma_clase": sum(r["gt_sin_deteccion_misma_clase"] for r in rs) / max(1, n_gt),
                "detecciones_confiadas_sin_gt": sum(r["deteccion_confiada_sin_gt"] for r in rs),
                "conflictos_de_clase_confiados": sum(r["conflicto_de_clase_confiado"] for r in rs),
                "imagenes_con_deteccion_confiada_sin_gt": sum(1 for r in rs if r["deteccion_confiada_sin_gt"] > 0)}
    out = {"detector": str(vis_path.relative_to(ROOT)), "criterio": cmd_labels.__doc__,
           "por_particion": {s: summary([r for r in rows if r["split"] == s]) for s in ("train", "validation", "test")},
           "fuera_de_muestra": summary([r for r in rows if r["split"] != "train"])}
    # muestra estratificada para inspección visual: por partición, 4 con más señales + 4 al azar (semilla 0)
    rng = np.random.default_rng(0)
    sample = []
    for s in ("train", "validation", "test"):
        rs = [r for r in rows if r["split"] == s]
        top = sorted(rs, key=lambda r: -(r["deteccion_confiada_sin_gt"] + r["conflicto_de_clase_confiado"]))[:4]
        rest = [r for r in rs if r not in top]
        sample += [{**r, "motivo": "más señales"} for r in top]
        sample += [{**rest[i], "motivo": "azar"} for i in rng.choice(len(rest), 4, replace=False)]
    out["muestra_inspeccion"] = sample
    out["por_imagen"] = rows
    save("etiquetas.json", out)
    if args.render:
        render(sample, audit, sm, vis)


def render(sample, audit, sm, vis):
    import cv2
    d = OUT / "inspeccion"
    d.mkdir(parents=True, exist_ok=True)
    for r in sample:
        a = audit[r["source_image_id"]]
        im = cv2.imread(str(ROOT / a["image_path"]))
        for x in sm[r["source_image_id"]]["annotations"]:
            pts = np.array(x["polygon"]["points"], dtype=np.int32)
            cv2.polylines(im, [pts], True, (0, 255, 0), 2)
            cv2.putText(im, x["damage_class"], tuple(pts[0]), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 0), 1)
        h, w = im.shape[:2]
        for det in vis[a["file_sha256"]]["detections"]:
            if det["confidence"] < 0.4:
                continue
            x1, y1, x2, y2 = (np.array(det["bbox_norm"]) * [w, h, w, h]).astype(int)
            cv2.rectangle(im, (x1, y1), (x2, y2), (0, 0, 255), 1)
            cv2.putText(im, f"{det['damage_class']} {det['confidence']:.2f}", (x1, max(10, y1 - 3)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)
        safe = re.sub(r"[^\w]+", "_", r["source_image_id"])
        cv2.imwrite(str(d / f"{r['split']}_{safe}.jpg"), im)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("step", choices=["shortcuts", "balance", "narratives", "leakage", "labels"])
    ap.add_argument("--threads", type=int, default=3)
    ap.add_argument("--cos", type=float, default=0.95)
    ap.add_argument("--visual", default=None)
    ap.add_argument("--render", action="store_true")
    args = ap.parse_args()
    {"shortcuts": cmd_shortcuts, "balance": cmd_balance, "narratives": cmd_narratives,
     "leakage": cmd_leakage, "labels": cmd_labels}[args.step](args)


if __name__ == "__main__":
    main()
