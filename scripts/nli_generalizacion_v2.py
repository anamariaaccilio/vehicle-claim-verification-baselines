"""Validación de generalización del NLI (ronda C2): relatos de VALIDACIÓN reescritos con reglas nuevas, distintas de
las paráfrasis del ajuste (kernel uafeg-v2-nli) y de las plantillas del test final. Mide tipo exacto, familia y
polaridad de la afirmación principal para cada candidato. Criterio de elección: media de familia y polaridad en
esta validación reescrita (la validación original comparte plantillas con train y premia la memorización).

    python scripts/nli_generalizacion_v2.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.data.benchmark_external import (HELD_OUT_NEGATIVE, HELD_OUT_POSITIVE, HELD_OUT_PREFIXES,  # noqa: E402
                                         HELD_OUT_SUFFIXES)
from src.narrative.assertions import SentenceNLI  # noqa: E402

FAMILY = {"scratch": "surface", "paint_chip": "surface", "flaking": "surface", "dent": "structural", "crack": "structural",
          "broken_part": "structural", "missing_part": "structural", "corrosion": "chemical"}
NOVEL = [(r"(?i)no es correcto afirmar que el vehículo no presenta", "resulta evidente que el coche sufrió"),
         (r"(?i)no es correcto afirmar que el vehículo presenta", "en ningún momento el coche sufrió"),
         (r"(?i)es correcto afirmar que el vehículo no presenta", "en ningún momento el coche sufrió"),
         (r"(?i)es correcto afirmar que el vehículo presenta", "resulta evidente que el coche sufrió"),
         (r"(?i)el vehículo no está libre de", "el coche sufrió"), (r"(?i)el vehículo está libre de", "el coche jamás sufrió"),
         (r"(?i)el vehículo no presenta", "el coche jamás sufrió"), (r"(?i)el vehículo presenta", "el coche sufrió"),
         (r"^(En la imagen|Según la evidencia visual|En la fotografía del vehículo|Sobre el estado visible|Respecto al daño mostrado|"
          r"En esta descripción|En la evidencia presentada), ", "Hoy en la mañana, "),
         (r" (Se describe el estado visible|La observación se refiere al vehículo|Esta descripción corresponde al daño observado)\.",
          " Lo reporto para el trámite.")]


def rewrite(t):
    for a, b in NOVEL:
        t = re.sub(a, b, t)
    return t[0].upper() + t[1:]


def evaluate(nli, rows):
    t = f = p = 0
    for r in rows:
        asr = nli.extract(r["text"])
        if not asr:
            continue
        a = max(asr, key=lambda a: a.p[0] + a.p[2])
        t += a.damage_type in r["asserted"]
        f += FAMILY[a.damage_type] in {FAMILY[x] for x in r["asserted"]}
        p += a.polarity == r["polarity"]
    n = len(rows)
    return {"tipo_exacto": t / n, "familia": f / n, "polaridad": p / n, "criterio": (f / n + p / n) / 2, "n": n}


def main():
    data = json.loads((ROOT.parent / "_kaggle_stage/code/nli_data.json").read_text())
    held = [x.split("{")[0].strip() for x in HELD_OUT_POSITIVE + HELD_OUT_NEGATIVE] + \
        [x.strip() for x in HELD_OUT_PREFIXES + HELD_OUT_SUFFIXES if x.strip()]
    rows = []
    for r in data["val"]:
        new = rewrite(r["text"])
        assert not any(h and h in new for h in held), new
        rows.append({**r, "text": new})
    out = {"ejemplos": [r["text"] for r in rows[:5]], "candidatos": {}}
    cands = {"MoritzLaurer/mDeBERTa-v3-base-mnli-xnli": "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli",
             "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7": "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
             "joeddav/xlm-roberta-large-xnli": "joeddav/xlm-roberta-large-xnli",
             "joeddav/xlm-roberta-large-xnli + ajuste en train": str(ROOT / "artifacts/specialists_v2/nli/nli_model")}
    for name, path in cands.items():
        nli = SentenceNLI(path, threads=2)
        out["candidatos"][name] = evaluate(nli, rows)
        print(name, out["candidatos"][name], flush=True)
        del nli
    out["elegido"] = max(out["candidatos"], key=lambda k: out["candidatos"][k]["criterio"])
    (ROOT / "artifacts/specialists_v2/nli/generalizacion.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print("elegido", out["elegido"])


if __name__ == "__main__":
    main()
