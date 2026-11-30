"""Prepara los datasets privados de Kaggle de la v2 (sin credenciales; se suben con `kaggle datasets create`).

    python scripts/kaggle/stage_v2.py <dir_code> <dir_images>

dir_code   : código mínimo del NLI, nli_data.json (train/val de v4 y todos los textos), images_index.json (v3),
             test_final_index.json, trufor_lib.tar.gz y trufor_SHA256SUMS.
dir_images : test_final_images.tar con las imágenes del test final nombradas por SHA-256.
Las etiquetas del test final NO se suben: solo imágenes y textos (los especialistas no ven etiquetas).
"""
import hashlib, json, shutil, sys, tarfile
from pathlib import Path
import yaml
ROOT = Path(__file__).resolve().parents[2]
code, imgs = Path(sys.argv[1]), Path(sys.argv[2])
for d in (code, imgs):
    d.mkdir(parents=True, exist_ok=True)
for rel in ["src/__init__.py", "src/narrative/__init__.py", "src/narrative/assertions.py", "src/narrative/nli_extractor.py",
            "src/schemas/__init__.py", "src/schemas/evidence.py", "configs/labels.yaml"]:
    (code / rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / rel, code / rel)
v4 = yaml.safe_load((ROOT / "configs/benchmark_v4.yaml").read_text())
v3 = [json.loads(l) for l in open(ROOT / "data/manifests/benchmark_v3/manifest.jsonl")]
ext = [json.loads(l) for l in open(ROOT / "data/manifests/test_final_externo/manifest.jsonl")]
FAMILY = {"scratch": "surface", "paint_chip": "surface", "flaking": "surface", "dent": "structural", "crack": "structural",
          "broken_part": "structural", "missing_part": "structural", "corrosion": "chemical"}
def rows(split):
    out = {}
    for c in v3:
        if c["split"] == split and c.get("narrative_text") and c["source_image_id"] not in v4["exclude_sources"]:
            key = (c["narrative_text"], c["condition"] in ("C1", "C5"))
            out[key] = {"text": c["narrative_text"], "asserted": c["metadata"]["asserted_damage_classes"],
                        "polarity": "denied" if key[1] else "affirmed"}
    return list(out.values())
texts = sorted({c["narrative_text"] for c in v3 + ext if c.get("narrative_text")})
(code / "nli_data.json").write_text(json.dumps({"train": rows("train"), "val": rows("validation"), "all_texts": texts,
                                                "family": FAMILY}, ensure_ascii=False))
shutil.copy(Path(sys.argv[3]) / "images_index.json", code / "images_index.json") if len(sys.argv) > 3 else None
final = {}
with tarfile.open(imgs / "test_final_images.tar", "w") as t:
    for c in ext:
        if c.get("image_path"):
            s = c["transformation"]["image_sha256"]
            if s not in final:
                final[s] = s + ".png"
                t.add(ROOT / c["image_path"], final[s])
(code / "test_final_index.json").write_text(json.dumps(final, sort_keys=True))
with tarfile.open(code / "trufor_lib.tar.gz", "w:gz") as t:
    t.add(ROOT / "artifacts/forensic/trufor/TruFor-main/TruFor_train_test/lib", "TruFor_train_test/lib")
(code / "trufor_SHA256SUMS").write_text((ROOT / "artifacts/forensic/trufor/weights/SHA256SUMS").read_text())
print({"train": len(rows("train")), "val": len(rows("validation")), "textos": len(texts), "imagenes_test_final": len(final)})
