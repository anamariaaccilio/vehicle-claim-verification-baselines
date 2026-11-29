"""EvidencePackets v2 (Fase C6): benchmark v4 (= v3 + correcciones) y test final externo.

    python scripts/build_evidence_packets_v2.py reliability   # r v2 por especialista, SOLO en validación
    python scripts/build_evidence_packets_v2.py packets       # artifacts/packets/v2/{train,validation,test,test_final}.jsonl

Diferencias con la v1 (scripts/build_evidence_packets.py, que no se toca):
- v4: fuera las 2 fuentes de validación con gemelo en train; file_size_bytes y file_format en nulo.
- visual = detector elegido en validación en la Fase C1 (UAFEG_V2_VISUAL, archivo visual.jsonl).
- forense TruFor igual que en v1; forense v2 (inpainting) en el campo nuevo ``forensic_inpaint``.
- test_final: mismos especialistas, sin mirar ninguna métrica (solo se construyen los packets).
Las salidas de especialistas para el test final viven en artifacts/specialists_v2/test_final/.
"""
from __future__ import annotations

import argparse
import base64
import bisect
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.build_evidence_packets import FAMILY, LOCAL_EDITS, binary_entropy, iou, main_assertion, smoothed  # noqa: E402
from src.schemas.claim import ClaimRecord  # noqa: E402
from src.schemas.evidence import (CANONICAL_DAMAGE_CLASSES, BoundingBox, DamageAnnotation, ForensicResult,  # noqa: E402
                                  ImageQuality, NarrativeAssertion, NarrativeEvidence, VisualEvidence)
from src.schemas.packet import EvidencePacket  # noqa: E402

V3 = ROOT / "data/manifests/benchmark_v3/manifest.jsonl"
EXT = ROOT / "data/manifests/test_final_externo/manifest.jsonl"
V4 = yaml.safe_load((ROOT / "configs/benchmark_v4.yaml").read_text())
SPEC = ROOT / "artifacts/specialists"
SPEC_EXT = ROOT / "artifacts/specialists_v2/test_final"
VIS = Path(os.environ.get("UAFEG_V2_VISUAL", ROOT / "artifacts/specialists_v2/visual"))
NARR_V2 = os.environ.get("UAFEG_V2_NARRATIVE")  # carpeta con narrative.jsonl v2 (NLI ajustado), si se eligió en validación
INPAINT = ROOT / "artifacts/specialists_v2/forensic_inpaint/forensic_inpaint.jsonl"
OUT = Path(os.environ.get("UAFEG_V2_PACKETS_OUT", ROOT / "artifacts/packets/v2"))
RELIABILITY = OUT / "reliability_v2.json"
DENIAL = {"C1", "C5"}


def jl(p):
    return [json.loads(l) for l in Path(p).read_text().splitlines() if l.strip()]


def sha_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def claims_v4():
    drop = set(V4["exclude_sources"])
    return [c for c in jl(V3) if c["source_image_id"] not in drop]


def narrative_rows():
    dirs = [Path(NARR_V2)] if NARR_V2 else [SPEC, SPEC_EXT]
    rows = {}
    for d in dirs:
        if (d / "narrative.jsonl").exists():
            rows.update({r["text_sha256"]: r for r in jl(d / "narrative.jsonl")})
    return rows


def merged(name):
    rows = {}
    for d in (SPEC, SPEC_EXT):
        if (d / f"{name}.jsonl").exists():
            rows.update({r["image_sha256"]: r for r in jl(d / f"{name}.jsonl")})
    return rows


def maps_path(image_sha):
    for d in (SPEC / "forensic_maps", SPEC_EXT / "forensic_maps"):
        p = d / f"{image_sha}.npz"
        if p.exists():
            return p
    return None


def compute_reliability():
    narrative = narrative_rows()
    visual = {r["image_sha256"]: r for r in jl(VIS / "visual.jsonl")}
    forensic = merged("forensic")
    inpaint = {r["image_sha256"]: r for r in jl(INPAINT)}
    val = [c for c in claims_v4() if c["split"] == "validation"]
    hits, totals = defaultdict(int), defaultdict(int)
    for c in val:
        if not c.get("narrative_text"):
            continue
        a = main_assertion(narrative[hashlib.sha256(c["narrative_text"].encode()).hexdigest()]["assertions"])
        if a is None:
            continue
        expected = "denied" if c["condition"] in DENIAL else "affirmed"
        fam = {FAMILY.get(x, x) for x in c["metadata"].get("asserted_damage_classes", [])}
        totals[a["damage_type"]] += 1
        hits[a["damage_type"]] += int(FAMILY.get(a["damage_type"]) in fam and a["polarity"] == expected)
    sources = {json.loads(l)["source_image_id"]: json.loads(l)
               for l in (ROOT / "data/processed/damage_specialist/source_manifest.jsonl").read_text().splitlines()}
    tp, n = defaultdict(int), defaultdict(int)
    from PIL import Image
    for c in val:
        if c["condition"] != "C0":
            continue
        src = sources[c["source_image_id"]]
        with Image.open(ROOT / src["path"]) as im:
            w, h = im.size
        gts = [(a["damage_class"], [a["bbox"]["x_min"] / w, a["bbox"]["y_min"] / h, a["bbox"]["x_max"] / w,
                                    a["bbox"]["y_max"] / h]) for a in src["annotations"] if a.get("bbox")]
        used = set()
        for d in sorted(visual[c["transformation"]["image_sha256"]]["detections"], key=lambda d: -d["confidence"]):
            n[d["damage_class"]] += 1
            best, bj = 0.0, None
            for j, (cls, box) in enumerate(gts):
                if cls == d["damage_class"] and j not in used and iou(d["bbox_norm"], box) > best:
                    best, bj = iou(d["bbox_norm"], box), j
            if best >= 0.5:
                used.add(bj)
                tp[d["damage_class"]] += 1
    seen, ref, y, s_t, s_i = set(), [], [], [], []
    from sklearn.metrics import roc_auc_score
    for c in val:
        sha = (c.get("transformation") or {}).get("image_sha256") if c.get("image_path") else None
        if sha is None or sha in seen:
            continue
        seen.add(sha)
        ref.append(forensic[sha]["conf_mean"])
        y.append(int(c["transformation"]["operation"] in LOCAL_EDITS))
        s_t.append(forensic[sha]["score"])
        s_i.append(inpaint[sha]["score"])
    au_i = float(roc_auc_score(y, s_i))
    out = {"measured_on": "validation split of v4 only", "smoothing": "Laplace (k+1)/(n+2)",
           "narrative": {"r": {k: smoothed(hits[k], totals[k]) for k in CANONICAL_DAMAGE_CLASSES},
                         "counts": {k: [hits[k], totals[k]] for k in CANONICAL_DAMAGE_CLASSES}},
           "visual": {"r": {k: smoothed(tp[k], n[k]) for k in CANONICAL_DAMAGE_CLASSES},
                      "counts": {k: [tp[k], n[k]] for k in CANONICAL_DAMAGE_CLASSES},
                      "input_sha256": sha_file(VIS / "visual.jsonl")},
           "forensic": {"validation_conf_mean_sorted": sorted(ref), "validation_auroc_local_edit": float(roc_auc_score(y, s_t))},
           "forensic_inpaint": {"validation_auroc_local_edit": au_i, "r": max(0.0, 2 * (au_i - 0.5)),
                                "definicion_r": "r = max(0, 2 (AUROC_val - 0.5)), AUROC de ediciones locales frente al resto en validación",
                                "input_sha256": sha_file(INPAINT)}}
    OUT.mkdir(parents=True, exist_ok=True)
    RELIABILITY.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: (v["r"] if "r" in v else v.get("validation_auroc_local_edit")) for k, v in out.items()
                      if isinstance(v, dict)}, indent=1))


def forensic_result(row, rel):
    import cv2
    r = bisect.bisect_right(rel["forensic"]["validation_conf_mean_sorted"], row["conf_mean"]) / len(rel["forensic"]["validation_conf_mean_sorted"])
    loc = np.load(maps_path(row["image_sha256"]))["localization"].astype(np.float32)
    small = cv2.resize(loc, (64, 48), interpolation=cv2.INTER_AREA) > 0.5
    return ForensicResult(available=True, method="TruFor (Guillaro et al., CVPR 2023), pretrained, inference only",
                          score=row["score"], reliability=r, uncertainty=binary_entropy(row["score"]),
                          localization_area=float(small.mean()), status="MEASURED",
                          mask_64x48=base64.b64encode(np.packbits(small.astype(np.uint8), axis=None).tobytes()).decode())


def build_packets():
    rel = json.loads(RELIABILITY.read_text())
    narrative = narrative_rows()
    quality, forensic = merged("quality"), merged("forensic")
    visual = {r["image_sha256"]: r for r in jl(VIS / "visual.jsonl")}
    inpaint = {r["image_sha256"]: r for r in jl(INPAINT)}
    vis_prov = json.loads((VIS / "visual.provenance.json").read_text()) if (VIS / "visual.provenance.json").exists() else {}
    by_split = defaultdict(list)
    with_final = EXT.exists() and not os.environ.get("UAFEG_V2_WITHOUT_FINAL")
    rows = [(c, c["split"]) for c in claims_v4()] + ([(c, "test_final") for c in jl(EXT)] if with_final else [])
    missing = defaultdict(int)
    for c, split in sorted(rows, key=lambda t: t[0]["claim_id"]):
        record = ClaimRecord.model_validate(c)
        narrative_ev = visual_ev = quality_ev = forensic_ev = inpaint_ev = None
        prov = {"seed": 0, "text_sha256": None, "image_sha256": None}
        if c.get("narrative_text"):
            ts = hashlib.sha256(c["narrative_text"].encode()).hexdigest()
            prov["text_sha256"] = ts
            assertions = narrative[ts]["assertions"]
            raw = {k: max([a["class_nli"][k][0] for a in assertions] or [0.0]) for k in CANONICAL_DAMAGE_CLASSES}
            tot = sum(raw.values())
            narrative_ev = NarrativeEvidence(raw_scores=raw, normalized_scores={k: (v / tot if tot else 0.0) for k, v in raw.items()},
                                             model_name="nli", device="cpu",
                                             assertions=[NarrativeAssertion(**a, reliability=rel["narrative"]["r"][a["damage_type"]])
                                                         for a in assertions])
        if c.get("image_path"):
            s = c["transformation"]["image_sha256"]
            prov["image_sha256"] = s
            q = quality[s]
            quality_ev = ImageQuality(width=q["width"], height=q["height"], aspect_ratio=q["width"] / q["height"],
                                      file_size_bytes=None, file_format=None, laplacian_variance=q["laplacian_variance"],
                                      quality_q=q["q"], quality_factors={k: q[k] for k in ("resolution", "sharpness", "exposure")},
                                      source_s=q["s"], source_s_status=q["s_status"])
            v = visual[s]
            dets = []
            for d in v["detections"]:
                rq = d["region_quality"]
                x1, y1, x2, y2 = d["bbox_norm"]
                dets.append(DamageAnnotation(
                    damage_class=d["damage_class"], confidence=d["confidence"],
                    bbox=BoundingBox(x_min=x1 * v["width"], y_min=y1 * v["height"], x_max=x2 * v["width"], y_max=y2 * v["height"]),
                    bbox_norm=tuple(d["bbox_norm"]), area_fraction=min(1.0, d["area_fraction"]),
                    uncertainty=binary_entropy(d["confidence"]), reliability=rel["visual"]["r"][d["damage_class"]],
                    region_quality=(rq["q"] if rq else None),
                    region_quality_factors=({k: rq[k] for k in ("resolution", "sharpness", "exposure")} if rq else None),
                    coverage=1.0, mask_64x48=d["mask_64x48"]))
            visual_ev = VisualEvidence(detections=dets, model_name=vis_prov.get("model", "visual v2"),
                                       image_width=v["width"], image_height=v["height"])
            forensic_ev = forensic_result(forensic[s], rel) if s in forensic else ForensicResult(available=False, status="NOT_RUN")
            if s not in forensic:
                missing["trufor"] += 1
            if s in inpaint:
                r = inpaint[s]
                inpaint_ev = ForensicResult(available=True, method="detector de inpainting v2 (inconsistencia de ruido local)",
                                            score=r["score"], reliability=rel["forensic_inpaint"]["r"],
                                            uncertainty=r["uncertainty"], localization_area=r["localization_area"],
                                            mask_64x48=r["mask_64x48"], status="MEASURED")
            else:
                missing["inpaint"] += 1
        by_split[split].append(EvidencePacket(claim=record, narrative=narrative_ev, visual=visual_ev,
                                              image_quality=quality_ev, forensic=forensic_ev,
                                              forensic_inpaint=inpaint_ev, provenance=prov).model_dump_json())
    OUT.mkdir(parents=True, exist_ok=True)
    files = {}
    for split, lines in sorted(by_split.items()):
        p = OUT / f"{split}.jsonl"
        p.write_text("".join(json.dumps(json.loads(l), sort_keys=True, ensure_ascii=False) + "\n" for l in lines))
        files[f"{split}.jsonl"] = {"sha256": sha_file(p), "n_packets": len(lines)}
    man = {"benchmark_version": V4["benchmark_version"], "files": files, "missing": dict(missing),
           "v4_exclusions": V4["exclude_sources"], "reliability_sha256": sha_file(RELIABILITY),
           "visual_dir": str(VIS.relative_to(ROOT)), "narrative": NARR_V2 or "v1 (mDeBERTa zero-shot)",
           "visual_provenance": {k: vis_prov.get(k) for k in ("model", "checkpoint_sha256", "output_sha256")}}
    (OUT / "packets_manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n")
    print(json.dumps(files, indent=1), dict(missing))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["reliability", "packets"])
    a = ap.parse_args()
    compute_reliability() if a.step == "reliability" else build_packets()
