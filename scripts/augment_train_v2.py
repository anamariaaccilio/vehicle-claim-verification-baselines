"""Aumento de datos SOLO en train: paráfrasis por reglas de los relatos de train.

    python scripts/augment_train_v2.py texts      # genera las paráfrasis y corre el NLI zero-shot de referencia sobre ellas (CPU)
    python scripts/augment_train_v2.py packets    # artifacts/packets/<dir>/train_aug.jsonl: copias de los packets de train
                                                  # con el relato parafraseado (misma imagen, misma etiqueta)

Las reglas cambian verbos, sujeto y conectores sin cambiar la polaridad. Se verifica que ninguna paráfrasis contenga
las plantillas del test final externo (src/data/benchmark_external.HELD_OUT_*), para no filtrar su forma.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.data.benchmark_external import (HELD_OUT_NEGATIVE, HELD_OUT_POSITIVE, HELD_OUT_PREFIXES,  # noqa: E402
                                         HELD_OUT_SUFFIXES)

OUT = ROOT / "artifacts/specialists_v2/train_aug"
RULES = [("no es correcto afirmar que el vehículo no presenta", "es falso que el vehículo carezca de"),
         ("No es correcto afirmar que el vehículo no presenta", "Es falso que el vehículo carezca de"),
         ("no es correcto afirmar que el vehículo presenta", "es falso que el vehículo tenga"),
         ("No es correcto afirmar que el vehículo presenta", "Es falso que el vehículo tenga"),
         ("es correcto afirmar que el vehículo no presenta", "es cierto que el vehículo carece de"),
         ("Es correcto afirmar que el vehículo no presenta", "Es cierto que el vehículo carece de"),
         ("es correcto afirmar que el vehículo presenta", "es cierto que el vehículo tiene"),
         ("Es correcto afirmar que el vehículo presenta", "Es cierto que el vehículo tiene"),
         ("no está libre de", "sí tiene"), ("está libre de", "no tiene"),
         ("no presenta", "no tiene"), ("presenta", "tiene"),
         ("En la imagen, ", "En la foto, "), ("Según la evidencia visual, ", "Por lo que se ve, "),
         ("En la fotografía del vehículo, ", "En la foto del carro, "), ("Sobre el estado visible, ", "A simple vista, "),
         (" Se describe el estado visible.", " Es lo que se observa."),
         (" La observación se refiere al vehículo.", " Me refiero al carro."),
         (" Esta descripción corresponde al daño observado.", " Así quedó el daño.")]


def paraphrase(text: str, rng: random.Random) -> str:
    out = text
    for a, b in RULES:
        if a in out and rng.random() < 0.85:
            out = out.replace(a, b)
    out = out.replace("el vehículo", rng.choice(["el carro", "el vehículo", "el automóvil"]), 1)
    return out


def leaks(text: str) -> bool:
    pieces = [t.split("{")[0] for t in HELD_OUT_POSITIVE + HELD_OUT_NEGATIVE] + [p for p in HELD_OUT_PREFIXES if p] + \
             [s.strip() for s in HELD_OUT_SUFFIXES if s]
    return any(p.strip() and p.strip() in text for p in pieces)


def cmd_texts():
    rng = random.Random(0)
    v4 = __import__("yaml").safe_load((ROOT / "configs/benchmark_v4.yaml").read_text())
    rows = [json.loads(l) for l in open(ROOT / "data/manifests/benchmark_v3/manifest.jsonl")]
    texts = sorted({c["narrative_text"] for c in rows if c["split"] == "train" and c.get("narrative_text")
                    and c["source_image_id"] not in v4["exclude_sources"]})
    mapping = {}
    for t in texts:
        p = paraphrase(t, rng)
        if p != t and not leaks(p):
            mapping[t] = p
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "paraphrases.json").write_text(json.dumps(mapping, ensure_ascii=False, indent=0))
    from src.narrative.assertions import SentenceNLI
    nli = SentenceNLI(threads=2)
    with open(OUT / "narrative.jsonl", "w") as fh:
        for i, p in enumerate(sorted(set(mapping.values()))):
            fh.write(json.dumps({"text_sha256": hashlib.sha256(p.encode()).hexdigest(),
                                 "assertions": [a.as_dict() for a in nli.extract(p)]}, sort_keys=True, ensure_ascii=False) + "\n")
            if i % 100 == 0:
                print(i, len(mapping), flush=True)
    print("paráfrasis", len(mapping), "de", len(texts))


def cmd_packets():
    from src.schemas.evidence import CANONICAL_DAMAGE_CLASSES, NarrativeAssertion, NarrativeEvidence
    from src.schemas.packet import EvidencePacket
    pk = ROOT / os.environ.get("UAFEG_V2_PACKETS_OUT", "artifacts/packets/v2")
    mapping = json.loads((OUT / "paraphrases.json").read_text())
    nar = {json.loads(l)["text_sha256"]: json.loads(l) for l in open(OUT / "narrative.jsonl")}
    rel = json.loads((pk / "reliability_v2.json").read_text())
    out = []
    for line in open(pk / "train.jsonl"):
        p = EvidencePacket.model_validate_json(line)
        t = p.claim.narrative_text
        if not t or t not in mapping:
            continue
        new = mapping[t]
        asr = nar[hashlib.sha256(new.encode()).hexdigest()]["assertions"]
        raw = {k: max([a["class_nli"][k][0] for a in asr] or [0.0]) for k in CANONICAL_DAMAGE_CLASSES}
        tot = sum(raw.values())
        ev = NarrativeEvidence(raw_scores=raw, normalized_scores={k: (v / tot if tot else 0.0) for k, v in raw.items()},
                               model_name="nli", device="cpu",
                               assertions=[NarrativeAssertion(**a, reliability=rel["narrative"]["r"][a["damage_type"]]) for a in asr])
        claim = p.claim.model_copy(update={"claim_id": p.claim.claim_id + "_par", "narrative_text": new})
        out.append(p.model_copy(update={"claim": claim, "narrative": ev}).model_dump_json())
    (pk / "train_aug.jsonl").write_text("".join(json.dumps(json.loads(l), sort_keys=True, ensure_ascii=False) + "\n" for l in out))
    print("packets aumentados", len(out))


if __name__ == "__main__":
    {"texts": cmd_texts, "packets": cmd_packets}[sys.argv[1]]()
