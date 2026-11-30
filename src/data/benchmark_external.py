"""Test final externo (Fase B1 del cierre v2): reclamos C0-C10 sobre el split de test de CarDD.

Mismos operadores y parámetros que la v3 (copy-move de 24 px, inpainting Telea de radio 3,
JPEG 95 con PSNR >= 35 dB, redimensionado 1.25, recorte 5 %, desenfoque 0.15 con varianza
laplaciana <= 1, inversión RGB local para C10). Diferencias declaradas:

- Regiones de daño = cajas de CarDD rasterizadas (el espejo con licencia clara solo trae cajas).
- Contenedor único (corrección v4): toda imagen, incluida la original de C0, se guarda como PNG
  con compresión 9 y sin metadatos; la variante JPEG de C8 se decodifica y se guarda en PNG.
- Relatos con plantillas NUEVAS (HELD_OUT_*), que no aparecen en v3.
- Todo es split "test"; C10 incluido para todas las fuentes.

Los reclamos son controlados (intervenciones experimentales), nunca verdad de fraude.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFilter

from src.data import claim_benchmark as base
from src.data.duplicate_audit import group_sources, image_fingerprints
from src.schemas.claim import ClaimProvenance, ClaimRecord, ClaimTransformation

GENERATOR_VERSION = "ext-1.0.0"
DATASET = "CarDD test (espejo Kaggle gabrielfcarvalho/cardd-with-yolo-annotations-images-labels)"
CARDD_NAMES = ["dent", "scratch", "crack", "glass shatter", "lamp broken", "tire flat"]
CARDD_TO_HITL = {"dent": "dent", "scratch": "scratch", "crack": "crack", "glass shatter": "broken_part",
                 "lamp broken": "broken_part", "tire flat": None}
OUT_IMAGES = "data/processed/test_final_externo"

# Plantillas nuevas: ninguna coincide con base.POSITIVE/NEGATIVE ni con benchmark_v3.POSITIVE/NEGATIVE/PREFIXES/SUFFIXES.
HELD_OUT_POSITIVE = ("Mi vehículo quedó con {damage}.", "Declaro que el auto sufrió {damage}.",
                     "Tras el choque aparecieron {damage} en la carrocería.", "Se pueden ver {damage} en mi auto.")
HELD_OUT_NEGATIVE = ("Mi vehículo no quedó con {damage}.", "Declaro que el auto no sufrió {damage}.",
                     "Tras el choque no aparecieron {damage} en la carrocería.", "No se ven {damage} en mi auto.")
HELD_OUT_PREFIXES = ("", "Para el reporte del siniestro: ", "Según mi declaración, ", "Como informé al asesor, ")
HELD_OUT_SUFFIXES = ("", " Adjunto la fotografía tomada ese día.", " Solicito la evaluación del caso.")

CONFIG = {"generator_version": GENERATOR_VERSION, "seed": 2026, "jpeg_quality": 95, "jpeg_min_psnr_db": 35.0,
          "blur_radius_fraction": 0.15, "blur_max_laplacian_variance": 1.0, "copy_patch_size": 24,
          "inpaint_radius": 3, "resize_scale": 1.25, "crop_margin_fraction": 0.05, "png_compression_level": 9,
          "near_duplicate_hamming_threshold": 6,
          "conditions": [f"C{i}" for i in range(11)]}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def png(array: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(array).save(buf, format="PNG", compress_level=CONFIG["png_compression_level"])
    return buf.getvalue()


def read_sources(root: Path, raw: str) -> tuple[list[dict], list[dict]]:
    images = sorted((root / raw / "test/images").glob("*.jpg"))
    sources, excluded = [], []
    for p in images:
        lab = root / raw / "test/labels" / (p.stem + ".txt")
        if not lab.exists():
            excluded.append({"image": p.name, "reason": "sin archivo de etiquetas"})
            continue
        boxes = []
        for line in lab.read_text().split("\n"):
            if not line.strip():
                continue
            k, cx, cy, w, h = line.split()[:5]
            boxes.append({"cardd_class": CARDD_NAMES[int(k)], "cxcywh": [float(cx), float(cy), float(w), float(h)]})
        classes = []
        for b in boxes:
            m = CARDD_TO_HITL[b["cardd_class"]]
            if m and m not in classes:
                classes.append(m)
        if not classes:
            excluded.append({"image": p.name, "reason": "sin clases mapeables (solo tire flat o vacío)"})
            continue
        fp = image_fingerprints(p)
        sources.append({"source_image_id": f"cardd:{p.stem}", "image_path": p.relative_to(root).as_posix(),
                        "annotation_reference": lab.relative_to(root).as_posix(),
                        "annotation_sha256": sha(lab.read_bytes()), "boxes": boxes,
                        "damage_classes": sorted(classes), **fp})
    return sources, excluded


def box_masks(source: dict) -> list[tuple[int, np.ndarray, str | None]]:
    h, w = source["height"], source["width"]
    out = []
    for i, b in enumerate(source["boxes"]):
        cx, cy, bw, bh = b["cxcywh"]
        x0, y0 = max(0, int(round((cx - bw / 2) * w))), max(0, int(round((cy - bh / 2) * h)))
        x1, y1 = min(w, int(round((cx + bw / 2) * w))), min(h, int(round((cy + bh / 2) * h)))
        m = np.zeros((h, w), np.uint8)
        m[y0:y1, x0:x1] = 255
        if m.any():
            out.append((i, m, CARDD_TO_HITL[b["cardd_class"]]))
    return out


def narrative(source: dict, contradiction: bool) -> tuple[str, str, str]:
    seed, sid, classes = CONFIG["seed"], source["source_image_id"], source["damage_classes"]
    target = classes[base.stable_index(sid, seed, "ext-target", len(classes))]
    i = base.stable_index(sid, seed, "ext-template", len(HELD_OUT_POSITIVE))
    p = base.stable_index(sid, seed, "ext-prefix", len(HELD_OUT_PREFIXES))
    s = base.stable_index(sid, seed, "ext-suffix", len(HELD_OUT_SUFFIXES))
    sentence = (HELD_OUT_NEGATIVE if contradiction else HELD_OUT_POSITIVE)[i].format(damage=base.DAMAGE_TERMS[target])
    if HELD_OUT_PREFIXES[p] and not HELD_OUT_PREFIXES[p].endswith(": "):
        sentence = sentence[0].lower() + sentence[1:]
    return HELD_OUT_PREFIXES[p] + sentence + HELD_OUT_SUFFIXES[s], f"ext-{i}-{p}-{s}", target


def localized(original: np.ndarray, source: dict, condition: str) -> tuple[tuple | None, dict]:
    masks = box_masks(source)
    mappable = [m for m in masks if m[2] is not None]
    index, selected, _ = min(mappable, key=lambda t: (int(np.count_nonzero(t[1])), t[0]))
    union = np.maximum.reduce([m for _, m, _ in masks])
    params = {"annotation_object_index": index, "mask_selection": "caja de daño mapeable más pequeña; desempate por índice",
              "region_type": "caja CarDD rasterizada", "human_realism_review": "NOT PERFORMED"}
    if condition in ("C3", "C5"):
        ys, xs = np.nonzero(selected)
        c = len(xs) // 2
        h, w = selected.shape
        size = min(CONFIG["copy_patch_size"], h, w)
        sx = max(0, min(int(xs[c]) - size // 2, w - size))
        sy = max(0, min(int(ys[c]) - size // 2, h - size))
        cands = [(x, y) for y in range(0, h - size + 1, size) for x in range(0, w - size + 1, size)
                 if not union[y:y + size, x:x + size].any()
                 and (x + size <= sx or sx + size <= x or y + size <= sy or sy + size <= y)]
        if not cands:
            return None, {"reason": "No copy destination outside all original damage boxes"}
        dx, dy = cands[base.stable_index(source["source_image_id"], CONFIG["seed"], "copy-destination", len(cands))]
        mask = np.zeros_like(selected)
        mask[dy:dy + size, dx:dx + size] = 255
        result = original.copy()
        result[dy:dy + size, dx:dx + size] = original[sy:sy + size, sx:sx + size]
        params.update(source_box=[sx, sy, sx + size, sy + size], destination_box=[dx, dy, dx + size, dy + size],
                      original_damage_pixels_preserved=True)
        op = "localized_copy_move"
    elif condition == "C4":
        mask = selected
        result = cv2.inpaint(original, mask, CONFIG["inpaint_radius"], cv2.INPAINT_TELEA)
        params.update(algorithm="OpenCV INPAINT_TELEA", radius=CONFIG["inpaint_radius"], damage_removal_verified=False)
        op = "damage_mask_inpainting"
    elif condition == "C10":
        mask = selected
        result = original.copy()
        result[mask > 0] = 255 - original[mask > 0]
        params.update(held_out_family="localized_rgb_inversion", allowed_split="test")
        op = "localized_rgb_inversion"
    else:
        raise ValueError(condition)
    changed = np.any(original != result, axis=2)
    if not changed.any() or np.any(changed & (mask == 0)):
        return None, {"reason": "La transformación no cambió píxeles dentro de su máscara"}
    params.update(changed_pixels=int(changed.sum()), mask_pixels=int(np.count_nonzero(mask)),
                  changed_fraction=float(changed.mean()))
    return (result, mask, op), params


def claim_id(source: dict, condition: str, subtype: str | None = None) -> str:
    ident = {"generator_version": GENERATOR_VERSION, "source_image_id": source["source_image_id"],
             "source_sha256": source["file_sha256"], "condition": condition, "subtype": subtype,
             "config": CONFIG}
    return "ext_" + sha(base.canonical(ident))[:24]


def generate(root: Path, sources: list[dict], registry: dict) -> tuple[list[ClaimRecord], list[dict]]:
    groups = group_sources(sources, CONFIG["near_duplicate_hamming_threshold"])
    group_of = {sid: "extgrp:" + g for sid, g in groups["source_to_group"].items()}
    def write(name: str, content: bytes) -> str:
        rel = f"{OUT_IMAGES}/{name}"
        base.write_verified(root / rel, content)
        return rel

    ordered = sorted(sources, key=lambda s: s["source_image_id"])

    def one(s):
        claims, excl = [], []
        sid = s["source_image_id"]
        with Image.open(root / s["image_path"]) as im:
            original = np.asarray(im.convert("RGB")).copy()
        text_pos, template, target = narrative(s, False)
        text_neg, _, _ = narrative(s, True)
        prov = ClaimProvenance(dataset=DATASET, dataset_version=1, source_group_id=group_of[sid],
                               source_image_path=s["image_path"], source_image_sha256=s["file_sha256"],
                               annotation_sha256=s["annotation_sha256"], generator_version=GENERATOR_VERSION,
                               seed=CONFIG["seed"], narrative_template_id=template)
        parent = claim_id(s, "C0")
        orig_png = png(original)
        orig_rel = write(f"{parent}.png", orig_png)

        def emit(condition, image_rel, image_sha, text, op, params, subtype=None, donors=()):
            cid = parent if condition == "C0" else claim_id(s, condition, subtype)
            claims.append(ClaimRecord(
                schema_version="0.3.0", claim_id=cid, source_image_id=sid, image_path=image_rel, narrative_text=text,
                expected_label=registry[condition]["expected_label"], condition=condition, split="test",
                annotation_reference=s["annotation_reference"], annotated_damage_classes=s["damage_classes"],
                parent_claim_id=None if condition == "C0" else parent, provenance=prov,
                metadata={"asserted_damage_classes": [target], "external_test": True,
                          "narrative_templates": "held_out", "container": "PNG compress 9, sin metadatos"},
                transformation=ClaimTransformation(operation=op, parameters={**params, **({"subtype": subtype} if subtype else {})},
                                                   seed=CONFIG["seed"], image_sha256=image_sha,
                                                   donor_source_image_ids=list(donors))))
            return cid

        osha = sha(orig_png)
        emit("C0", orig_rel, osha, text_pos, "identity", {})
        emit("C1", orig_rel, osha, text_neg, "narrative_contradiction", {"denied_annotated_class": target})
        # C2: imagen de otra fuente de otro grupo
        cands = [o for o in ordered if group_of[o["source_image_id"]] != group_of[sid]]
        donor = cands[base.stable_index(sid, CONFIG["seed"], "image-substitution", len(cands))]
        with Image.open(root / donor["image_path"]) as im:
            dpng = png(np.asarray(im.convert("RGB")))
        cid = claim_id(s, "C2")
        emit("C2", write(f"{cid}.png", dpng), sha(dpng), text_pos, "same_split_image_substitution",
             {"donor_annotation_reference": donor["annotation_reference"], "donor_image_sha256": donor["file_sha256"],
              "semantics": "sustitución controlada; contradicción visual no garantizada"}, donors=[donor["source_image_id"]])
        for condition in ("C3", "C4", "C5", "C10"):
            res, params = localized(original, s, condition)
            if res is None:
                excl.append({"source_image_id": sid, "condition": condition, **params})
                continue
            pix, mask, op = res
            cid = claim_id(s, condition)
            content, mcontent = png(pix), png(mask)
            rel = write(f"{cid}.png", content)
            params.update(mask_path=write(f"{cid}.mask.png", mcontent), mask_sha256=sha(mcontent))
            text = text_neg if condition == "C5" else text_pos
            if condition == "C5":
                params["denied_annotated_class"] = target
            emit(condition, rel, sha(content), text, op, params)
        emit("C6", orig_rel, osha, None, "remove_narrative", {})
        emit("C7", None, None, text_pos, "remove_image", {})
        # C8: JPEG (decodificado y guardado en PNG), redimensionado y recorte
        pil = Image.fromarray(original)
        buf = io.BytesIO()
        pil.save(buf, format="JPEG", quality=CONFIG["jpeg_quality"], subsampling=0)
        dec = np.asarray(Image.open(io.BytesIO(buf.getvalue())).convert("RGB"))
        mse = float(np.mean((original.astype(np.float64) - dec) ** 2))
        psnr = 100.0 if mse == 0 else 10 * math.log10(255 ** 2 / mse)
        if psnr >= CONFIG["jpeg_min_psnr_db"]:
            c = png(dec)
            cid = claim_id(s, "C8", "C8_JPEG")
            emit("C8", write(f"{cid}.png", c), sha(c), text_pos, "jpeg_recompression",
                 {"quality": CONFIG["jpeg_quality"], "psnr_db": round(psnr, 6)}, subtype="C8_JPEG")
        else:
            excl.append({"source_image_id": sid, "condition": "C8", "subtype": "C8_JPEG", "psnr_db": psnr})
        h, w = original.shape[:2]
        new = (round(w * CONFIG["resize_scale"]), round(h * CONFIG["resize_scale"]))
        c = png(np.asarray(pil.resize(new, Image.Resampling.LANCZOS)))
        cid = claim_id(s, "C8", "C8_RESIZE")
        emit("C8", write(f"{cid}.png", c), sha(c), text_pos, "benign_resize",
             {"original_size": [w, h], "output_size": list(new), "all_damage_regions_retained": True}, subtype="C8_RESIZE")
        union = np.maximum.reduce([m for _, m, _ in box_masks(s)]) > 0
        ys, xs = np.nonzero(union)
        mf = CONFIG["crop_margin_fraction"]
        box = (min(int(xs.min()), int(w * mf)), min(int(ys.min()), int(h * mf)),
               max(int(xs.max()) + 1, w - int(w * mf)), max(int(ys.max()) + 1, h - int(h * mf)))
        if box == (0, 0, w, h):
            excl.append({"source_image_id": sid, "condition": "C8", "subtype": "C8_CROP",
                         "reason": "el daño toca todos los bordes"})
        else:
            c = png(np.asarray(pil.crop(box)))
            cid = claim_id(s, "C8", "C8_CROP")
            emit("C8", write(f"{cid}.png", c), sha(c), text_pos, "benign_crop",
                 {"crop_box": list(box), "all_damage_regions_retained": True}, subtype="C8_CROP")
        # C9: desenfoque con la misma compuerta de v3
        radius = CONFIG["blur_radius_fraction"] * min(w, h)
        blurred = np.asarray(pil.filter(ImageFilter.GaussianBlur(radius=radius)))
        var = float(cv2.Laplacian(cv2.cvtColor(blurred, cv2.COLOR_RGB2GRAY), cv2.CV_64F).var())
        if var <= CONFIG["blur_max_laplacian_variance"]:
            c = png(blurred)
            cid = claim_id(s, "C9")
            emit("C9", write(f"{cid}.png", c), sha(c), text_pos, "gaussian_blur",
                 {"radius_fraction": CONFIG["blur_radius_fraction"], "laplacian_variance": round(var, 6)})
        else:
            excl.append({"source_image_id": sid, "condition": "C9", "laplacian_variance": var,
                         "reason": "no pasa la compuerta de desenfoque (igual que v3)"})
        return claims, excl

    from concurrent.futures import ThreadPoolExecutor
    claims, excl = [], []
    with ThreadPoolExecutor(max_workers=3) as ex:  # orden de salida = orden de fuentes: determinista
        for k, (c, e) in enumerate(ex.map(one, ordered), 1):
            claims += c
            excl += e
            if k % 25 == 0:
                print(f"{k}/{len(ordered)} fuentes", flush=True)
    return claims, excl


def qa(claims: list[ClaimRecord], sources: list[dict], root: Path) -> dict:
    need = lambda ok, msg: (_ for _ in ()).throw(ValueError(msg)) if not ok else None
    ids = [c.claim_id for c in claims]
    need(len(ids) == len(set(ids)), "claim_id duplicado")
    for c in claims:
        if c.image_path:
            need(sha((root / c.image_path).read_bytes()) == c.transformation.image_sha256, f"hash {c.claim_id}")
            need(c.image_path.endswith(".png"), "contenedor no canónico")
        p = c.transformation.parameters
        if c.condition in ("C3", "C4", "C5", "C10"):
            need(p["changed_pixels"] > 0 and p["mask_pixels"] >= p["changed_pixels"], "área cambiada inválida")
    from src.data.benchmark_v3 import NEGATIVE, POSITIVE, PREFIXES, SUFFIXES
    v3_strings = set(POSITIVE) | set(NEGATIVE) | set(base.POSITIVE) | set(base.NEGATIVE)
    held = set(HELD_OUT_POSITIVE) | set(HELD_OUT_NEGATIVE)
    need(not (held & v3_strings), "plantilla del test externo repetida de v3")
    need(not (set(p for p in HELD_OUT_PREFIXES if p) & set(p for p in PREFIXES if p)), "prefijo repetido")
    need(not (set(s for s in HELD_OUT_SUFFIXES if s) & set(s for s in SUFFIXES if s)), "sufijo repetido")
    return {"result": "PASS", "claims": len(claims), "sources": len(sources),
            "conditions": dict(sorted(Counter(c.condition for c in claims).items(), key=lambda x: int(x[0][1:]))),
            "labels": dict(Counter(c.expected_label.value for c in claims)),
            "c8_subtypes": dict(Counter(c.transformation.parameters.get("subtype") for c in claims if c.condition == "C8")),
            "damage_classes_sources": dict(Counter(k for s in sources for k in s["damage_classes"])),
            "human_review": "NOT PERFORMED"}
