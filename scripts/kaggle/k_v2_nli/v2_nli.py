# UAFEG v2 — Kaggle GPU kernel (Fase C2): especialista narrativo v2.
# Candidatos: (a) el NLI de la v1 (mDeBERTa-v3-base-mnli-xnli, zero-shot); (b) NLI multilingües más grandes o más
# entrenados, zero-shot; (c) el mejor zero-shot ajustado con las afirmaciones de TRAIN (más paráfrasis por reglas).
# Solo se usan modelos cuya licencia declarada en Hugging Face sea MIT o Apache-2.0. Selección SOLO en validación:
# media de la exactitud por familia y de la exactitud de polaridad de la afirmación principal. Luego, inferencia
# del elegido sobre todos los relatos (v3 y test final) con el mismo formato que scripts/run_specialists.py.
import subprocess, sys, json, hashlib, glob, time, random, re, os
from pathlib import Path
import numpy as np, torch
W = Path("/kaggle/working")
def find(p):
    h = sorted(glob.glob(f"/kaggle/input/**/{p}", recursive=True))
    if not h: raise SystemExit(f"not found: {p}")
    return Path(h[0])
import tarfile
if not glob.glob("/kaggle/input/**/src/narrative/assertions.py", recursive=True):
    for t in glob.glob("/kaggle/input/**/*.tar", recursive=True):
        if Path(t).name in ("src.tar", "configs.tar"):
            with tarfile.open(t) as tf: tf.extractall(Path("/kaggle/tmp/code"))
    hits = glob.glob("/kaggle/tmp/code/**/src/narrative/assertions.py", recursive=True)
    code = Path(hits[0]).parents[2]
    if not (code / "configs/labels.yaml").exists():
        cfg = glob.glob("/kaggle/tmp/code/**/labels.yaml", recursive=True)[0]
        (code / "configs").mkdir(exist_ok=True); Path(code / "configs/labels.yaml").write_text(Path(cfg).read_text())
else:
    code = find("src/narrative/assertions.py").parents[2]
sys.path.insert(0, str(code))
from src.narrative.assertions import build_assertion, split_sentences, CANONICAL_DAMAGE_CLASSES
from src.narrative.nli_extractor import load_hypotheses
HYP = load_hypotheses(code / "configs/labels.yaml")
D = json.loads(find("nli_data.json").read_text())
FAMILY = D["family"]
from huggingface_hub import model_info
from transformers import AutoModelForSequenceClassification, AutoTokenizer
CANDS = ["MoritzLaurer/mDeBERTa-v3-base-mnli-xnli", "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
         "joeddav/xlm-roberta-large-xnli"]
OK_LIC = {"mit", "apache-2.0"}
dev = "cuda"
def license_of(name):
    try:
        info = model_info(name); lic = (info.card_data or {}).get("license") if info.card_data else None
        return str(lic).lower() if lic else None
    except Exception as e:
        return f"error: {e}"
class NLI:
    def __init__(self, name, model=None, tok=None):
        self.name = name
        self.tok = tok or AutoTokenizer.from_pretrained(name)
        self.model = (model or AutoModelForSequenceClassification.from_pretrained(name, dtype=torch.float32)).to(dev).eval()
        ids = {k.lower(): v for k, v in self.model.config.label2id.items()}
        self.order = [ids["entailment"], ids["neutral"], ids["contradiction"]]
        self.cache = {}
    def scores(self, sentences):
        todo = [s for s in dict.fromkeys(sentences) if s not in self.cache]
        cls = list(CANONICAL_DAMAGE_CLASSES)
        for i in range(0, len(todo), 16):
            chunk = todo[i:i + 16]
            a = [s for s in chunk for _ in cls]; b = [HYP[k] for _ in chunk for k in cls]
            enc = self.tok(a, b, return_tensors="pt", padding=True, truncation=True).to(dev)
            with torch.inference_mode():
                pr = torch.softmax(self.model(**enc).logits.float(), -1)[:, self.order].cpu().numpy()
            for j, s in enumerate(chunk):
                self.cache[s] = {k: tuple(round(float(x), 6) for x in pr[j * len(cls) + m]) for m, k in enumerate(cls)}
    def extract(self, text):
        sents = split_sentences(text); self.scores(sents)
        return [a for a in (build_assertion(s, self.cache[s]) for s in sents) if a is not None]
def evaluate(nli, rows):
    t = f = p = n = 0
    for r in rows:
        asr = nli.extract(r["text"]); n += 1
        if not asr: continue
        a = max(asr, key=lambda a: a.p[0] + a.p[2])
        t += a.damage_type in r["asserted"]
        f += FAMILY[a.damage_type] in {FAMILY[x] for x in r["asserted"]}
        p += a.polarity == r["polarity"]
    return {"tipo_exacto": t / n, "familia": f / n, "polaridad": p / n, "n": n, "criterio": (f / n + p / n) / 2}
REC = {"candidatos": {}, "licencias": {}}
best = None
for name in CANDS:
    lic = license_of(name); REC["licencias"][name] = lic
    if lic not in OK_LIC:
        REC["candidatos"][name] = {"status": f"DESCARTADO: licencia no verificada ({lic})"}; continue
    t0 = time.time(); nli = NLI(name); m = evaluate(nli, D["val"]); m["segundos"] = round(time.time() - t0, 1)
    REC["candidatos"][name] = m; print(name, m, flush=True)
    if best is None or m["criterio"] > REC["candidatos"][best]["criterio"]: best = name
    del nli; torch.cuda.empty_cache()
# ---------------------------------------------------------------- ajuste del mejor zero-shot en TRAIN
VERBS = [("presenta", ["tiene", "muestra", "exhibe"]), ("no presenta", ["no tiene", "no muestra", "carece de"])]
def paraphrases(text, rng):
    out = [text]
    for src, alts in VERBS[::-1]:
        if src in text:
            out.append(text.replace(src, rng.choice(alts), 1))
    return out
rng = random.Random(0)
pairs = []
for r in D["train"]:
    for txt in paraphrases(r["text"], rng):
        for s in split_sentences(txt):
            if not any(w in s.lower() for w in ("vehículo", "auto", "carrocería")): continue
            for k in CANONICAL_DAMAGE_CLASSES:
                if k in r["asserted"]:
                    lab = "entailment" if r["polarity"] == "affirmed" else "contradiction"
                else:
                    lab = "neutral"
                pairs.append((s, HYP[k], lab))
pairs = list(dict.fromkeys(pairs)); rng.shuffle(pairs)
REC["ajuste"] = {"base": best, "n_pares": len(pairs), "datos": "afirmaciones de TRAIN v4 + paráfrasis por reglas (verbo y negación)"}
tok = AutoTokenizer.from_pretrained(best)
model = AutoModelForSequenceClassification.from_pretrained(best, dtype=torch.float32).to(dev)
ids = {k.lower(): v for k, v in model.config.label2id.items()}
opt = torch.optim.AdamW(model.parameters(), lr=1e-5, weight_decay=0.01)
torch.manual_seed(0); model.train(); t0 = time.time()
for ep in range(2):
    for i in range(0, len(pairs), 32):
        b = pairs[i:i + 32]
        enc = tok([x[0] for x in b], [x[1] for x in b], return_tensors="pt", padding=True, truncation=True).to(dev)
        y = torch.tensor([ids[x[2]] for x in b], device=dev)
        loss = torch.nn.functional.cross_entropy(model(**enc).logits, y)
        opt.zero_grad(); loss.backward(); opt.step()
    print("epoch", ep, float(loss), round(time.time() - t0), flush=True)
ft = NLI(best + " (ajustado en train)", model=model, tok=tok)
m = evaluate(ft, D["val"]); m["segundos_ajuste"] = round(time.time() - t0, 1)
REC["candidatos"][best + " + ajuste en train"] = m; print("ajustado", m, flush=True)
chosen_name = best + " + ajuste en train" if m["criterio"] > REC["candidatos"][best]["criterio"] else best
chosen = ft if chosen_name.endswith("train") else NLI(best)
if chosen is ft:
    model.half().save_pretrained(W / "nli_model"); tok.save_pretrained(W / "nli_model"); model.float()
REC["elegido"] = chosen_name; REC["criterio"] = "media de exactitud por familia y de polaridad en VALIDACIÓN"
# ---------------------------------------------------------------- inferencia sobre todos los relatos
rows = []
for text in D["all_texts"]:
    rows.append({"text_sha256": hashlib.sha256(text.encode()).hexdigest(), "assertions": [a.as_dict() for a in chosen.extract(text)]})
(W / "narrative.jsonl").write_text("".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows))
REC["n_textos"] = len(rows); REC["output_sha256"] = hashlib.sha256((W / "narrative.jsonl").read_bytes()).hexdigest()
(W / "narrative.provenance.json").write_text(json.dumps({"model": chosen_name, "method": "sentence-level NLI vs 8 damage hypotheses",
                                                         "seleccion": REC}, indent=1, ensure_ascii=False))
print("DONE", chosen_name)
