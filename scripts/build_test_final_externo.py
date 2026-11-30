"""Construye y sella el test final externo (Fase B1). Ejecutar una sola vez.

    python scripts/build_test_final_externo.py build   # genera, QA, fugas contra HITL, manifiesto y lock
    python scripts/build_test_final_externo.py check   # verifica el lock (hashes de todos los archivos)

Después del commit del lock, nadie evalúa sobre este test hasta la Fase F.
"""
import argparse, hashlib, json, sys, time
from pathlib import Path
import numpy as np
import yaml
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.data import benchmark_external as ext
from src.data import claim_benchmark as base

RAW = "data/raw/cardd_test"
MAN = ROOT / "data/manifests/test_final_externo"
LOCK_NAME = "benchmark_v2_test.lock.json"
UAFEG = ROOT.parent / "uafeg"


def sha_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def cross_dataset_leakage(sources):
    """CarDD test frente a las 807 fuentes HITL: dHash (<= 12) y coseno DINOv2 (>= 0.95)."""
    import torch
    from PIL import Image
    from transformers import AutoImageProcessor, AutoModel
    audit = json.loads((ROOT / "data/manifests/benchmark_v3/dataset_audit.json").read_text())["sources"]
    E_h = np.load(ROOT / "data/qa/auditoria_v2/dinov2_embeddings.npy")
    ids_h = json.loads((ROOT / "data/qa/auditoria_v2/dinov2_ids.json").read_text())
    torch.set_num_threads(3)
    proc = AutoImageProcessor.from_pretrained("facebook/dinov2-small")
    model = AutoModel.from_pretrained("facebook/dinov2-small", dtype=torch.float32).eval()
    embs = []
    with torch.no_grad():
        for k in range(0, len(sources), 16):
            ims = [Image.open(ROOT / s["image_path"]).convert("RGB") for s in sources[k:k + 16]]
            e = model(**proc(images=ims, return_tensors="pt")).last_hidden_state[:, 0]
            embs.append(torch.nn.functional.normalize(e, dim=1).numpy())
    E = np.concatenate(embs)
    S = E @ E_h.T
    dh = {s["source_image_id"]: int(s["dhash128"], 16) for s in audit}
    hits = []
    for i, s in enumerate(sources):
        j = int(S[i].argmax())
        ham = min(((int(s["dhash128"], 16) ^ v).bit_count(), k) for k, v in dh.items())
        if S[i, j] >= 0.95 or ham[0] <= 12:
            hits.append({"cardd": s["source_image_id"], "hitl_coseno": ids_h[j], "coseno": float(S[i, j]),
                         "hitl_dhash": ham[1], "hamming_dhash128": ham[0]})
    return {"criterio": "coseno DINOv2-small >= 0.95 o Hamming dHash128 <= 12 contra las 807 fuentes HITL",
            "coseno_max_mediana": float(np.median(S.max(1))), "coseno_max_p99": float(np.quantile(S.max(1), 0.99)),
            "candidatos": hits}


def cmd_build(_):
    if (UAFEG / LOCK_NAME).exists():
        raise SystemExit("El test final ya está sellado; no se regenera.")
    t0 = time.time()
    registry = yaml.safe_load((ROOT / "configs/benchmark_conditions_v2.yaml").read_text())["conditions"]
    sources, excluded = ext.read_sources(ROOT, RAW)
    print("fuentes", len(sources), "excluidas", len(excluded), flush=True)
    leak = cross_dataset_leakage(sources)
    drop = {h["cardd"] for h in leak["candidatos"]}
    if drop:
        excluded += [{"image": d, "reason": "posible duplicado de una fuente HITL"} for d in sorted(drop)]
        sources = [s for s in sources if s["source_image_id"] not in drop]
    print("fugas HITL", len(drop), flush=True)
    claims, excl = ext.generate(ROOT, sources, registry)
    report = ext.qa(claims, sources, ROOT)
    MAN.mkdir(parents=True, exist_ok=True)
    (MAN / "manifest.jsonl").write_bytes(b"".join(base.canonical(c.model_dump(mode="json")) for c in claims))
    (MAN / "sources.json").write_text(json.dumps(sources, indent=0, ensure_ascii=False))
    (MAN / "exclusions.json").write_text(json.dumps({"sources": excluded, "variants": excl}, indent=1, ensure_ascii=False))
    (MAN / "leakage_vs_hitl.json").write_text(json.dumps(leak, indent=1))
    (MAN / "qa.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    files = sorted({c.image_path for c in claims if c.image_path} |
                   {c.transformation.parameters["mask_path"] for c in claims if "mask_path" in c.transformation.parameters})
    file_hashes = {f: sha_file(ROOT / f) for f in files}
    meta = {n: sha_file(MAN / n) for n in ("manifest.jsonl", "sources.json", "exclusions.json", "leakage_vs_hitl.json", "qa.json")}
    raw_hashes = {s["image_path"]: s["file_sha256"] for s in sources}
    import subprocess
    lock = {"nombre": "test_final_externo", "estado": "SELLADO",
            "regla": "No se evalúa ningún sistema sobre este test hasta la Fase F (una sola vez). Todo acceso se registra en uafeg/results/test_access_log.json.",
            "creado_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "generador": {"modulo": "src/data/benchmark_external.py", "version": ext.GENERATOR_VERSION, "config": ext.CONFIG,
                          "git_commit_repo_a_antes_del_sello": subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
                          "sha256_modulo": sha_file(ROOT / "src/data/benchmark_external.py")},
            "fuente": {"dataset": ext.DATASET, "licencia": "CC BY-NC 4.0 (uso académico no comercial)",
                       "uso_previo": "el split de test de CarDD se usó antes para medir el detector visual (mAP de caja), nunca para verificar reclamos"},
            "qa": report, "manifiestos_sha256": meta, "imagenes_fuente_sha256": raw_hashes,
            "archivos_generados_sha256": file_hashes, "n_archivos_generados": len(file_hashes),
            "sha256_global": hashlib.sha256("".join(f"{k}:{v}\n" for k, v in sorted({**meta, **file_hashes, **raw_hashes}.items())).encode()).hexdigest(),
            "segundos": round(time.time() - t0, 1)}
    (UAFEG / LOCK_NAME).write_text(json.dumps(lock, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps(report, indent=1, ensure_ascii=False))


def cmd_check(_):
    lock = json.loads((UAFEG / LOCK_NAME).read_text())
    bad = [n for n, h in lock["manifiestos_sha256"].items() if sha_file(MAN / n) != h]
    bad += [f for f, h in {**lock["archivos_generados_sha256"], **lock["imagenes_fuente_sha256"]}.items() if sha_file(ROOT / f) != h]
    if bad:
        raise SystemExit(f"LOCK ROTO: {len(bad)} archivos cambiaron, p. ej. {bad[:3]}")
    print("lock OK:", lock["sha256_global"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "check"])
    a = ap.parse_args()
    {"build": cmd_build, "check": cmd_check}[a.cmd](a)
