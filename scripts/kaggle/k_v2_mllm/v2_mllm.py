# UAFEG v2 — Kaggle GPU kernel (Fase G2): AUDITORÍA AUTOMÁTICA con un MLLM sobre los 60 casos del paquete de revisión.
# NO es revisión humana. Entrada: foto y relato de cada caso (sin etiquetas). Salida: etiqueta del MLLM y respuesta cruda.
# Modelo: el primero de la lista cuya licencia declarada en Hugging Face sea Apache-2.0 o MIT.
import subprocess, sys, json, glob, time
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "qwen-vl-utils", "bitsandbytes", "accelerate"], check=False)
from pathlib import Path
import torch
from PIL import Image
W = Path("/kaggle/working")
casos = json.loads(Path(sorted(glob.glob("/kaggle/input/**/casos_mllm.json", recursive=True))[0]).read_text())
base = Path(sorted(glob.glob("/kaggle/input/**/casos_mllm.json", recursive=True))[0]).parent
if not (base / "img").exists():
    import tarfile
    t = sorted(glob.glob("/kaggle/input/**/img.tar", recursive=True))
    if t:
        with tarfile.open(t[0]) as tf: tf.extractall("/kaggle/tmp/mllm")
        base = Path("/kaggle/tmp/mllm")
from huggingface_hub import model_info
CANDS = ["Qwen/Qwen2.5-VL-7B-Instruct", "Qwen/Qwen2.5-VL-3B-Instruct", "Qwen/Qwen2-VL-2B-Instruct"]
lic = {}
chosen = None
for c in CANDS:
    try:
        info = model_info(c); l = (info.card_data or {}).get("license") if info.card_data else None
    except Exception as e:
        l = f"error {e}"
    lic[c] = l
    if str(l).lower() in ("apache-2.0", "mit") and chosen is None: chosen = c
assert chosen, lic
print("modelo", chosen, lic, flush=True)
from transformers import AutoProcessor, BitsAndBytesConfig
if "2.5" in chosen:
    from transformers import Qwen2_5_VLForConditionalGeneration as M
else:
    from transformers import Qwen2VLForConditionalGeneration as M
q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.float16) if "7B" in chosen else None
model = M.from_pretrained(chosen, torch_dtype=torch.float16, device_map="cuda", quantization_config=q).eval()
proc = AutoProcessor.from_pretrained(chosen, max_pixels=768 * 28 * 28)
INSTRUCCION = ("Eres analista de reclamos de seguros vehiculares. Recibes el relato del asegurado y una foto (puede faltar uno de los dos). "
          "Responde con UNA sola palabra: SUPPORTED si el relato describe daños que se ven en la foto y no hay señales de edición; "
          "SUSPICIOUS si el relato contradice la foto, la foto parece de otro vehículo o muestra señales de edición; "
          "INSUFFICIENT si falta el relato o la foto, o la foto no permite juzgar.\nRelato: {relato}")
rows, t0 = [], time.time()
for c in casos:
    content = []
    if c.get("foto"):
        content.append({"type": "image", "image": Image.open(base / c["foto"]).convert("RGB")})
    content.append({"type": "text", "text": INSTRUCCION.format(relato=c.get("relato") or "(sin relato)")})
    msgs = [{"role": "user", "content": content}]
    text = proc.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    imgs = [x["image"] for x in content if x["type"] == "image"]
    inp = proc(text=[text], images=imgs or None, return_tensors="pt").to("cuda")
    with torch.no_grad():
        out = model.generate(**inp, max_new_tokens=8, do_sample=False)
    ans = proc.batch_decode(out[:, inp["input_ids"].shape[1]:], skip_special_tokens=True)[0].strip()
    lab = next((k for k in ("SUSPICIOUS", "SUPPORTED", "INSUFFICIENT") if k in ans.upper()), "SIN_RESPUESTA_VALIDA")
    rows.append({"case_id": c["case_id"], "etiqueta_mllm": lab, "respuesta": ans})
    print(c["case_id"], lab, ans, flush=True)
(W / "auditoria_mllm.json").write_text(json.dumps({"tipo": "AUDITORÍA AUTOMÁTICA CON MLLM (no es revisión humana)",
    "modelo": chosen, "licencias": lic, "instruccion": INSTRUCCION, "decodificacion": "greedy, 8 tokens",
    "segundos": round(time.time() - t0, 1), "casos": rows}, indent=1, ensure_ascii=False))
print("DONE")
