#!/usr/bin/env python3
"""Voliteľné: dávkové hodnotenie celej knižnice záberov modelom CLIP. Navrhnuté pre slabší PC bez grafiky, ktorý beží dlho.

  pip install -r requirements-model.txt       # ľahké: onnxruntime + tokenizers (bez torchu, ~60 MB)
  python tools/clip_tagger.py                 # ohodnotí klipy, ktoré ešte nemajú ext_json (CLIP ViT-B/32, ONNX, CPU)
  python tools/clip_tagger.py --backend torch --model ViT-L-14 --snimky 8   # voliteľne presnejšie cez torch (ťažšie)

ONNX modely (obraz ~89 MB, text ~64 MB, kvantizované) si nástroj pri prvom behu sám stiahne do footage/katalog/modely/
(Hugging Face, Qdrant/clip-ViT-B-32-*; licencia pôvodného OpenAI CLIP). Ďalej beží offline.

Odolné voči prerušeniu: výsledok každého klipu sa uloží hneď, po reštarte pokračuje tam, kde skončil.
Beží s nízkou prioritou a obmedzeným počtom vlákien (--vlakna), aby PC ostal použiteľný.
Nároky (odhad, nemerané): ONNX ViT-B/32 pod 1 GB RAM; torch ViT-B-32 ~1 GB RAM, na bežnom CPU ~1–3 s na klip; ViT-L-14 ~2,5 GB RAM, ~10 s na klip.

Pre každý klip vezme N snímok, spriemeruje CLIP embedding a porovná ho s textovými popismi:
  - "amatérske video z mobilu" vs. "profesionálny stock / dron / reklama" -> ext_stock (0 = mobil, 1 = stock)
  - popisy nálad a nik (izba v noci, nočná ulica, ruky na bicích ...) -> ext_json (skóre na príznak) a ext_niky
Výsledok zapíše do footage/katalog/katalog.sqlite. zabery.py ho použije sám: ext_stock vstupuje do stock skóre,
ext_json do modelu, ktorý sa učí z tvojich hlasov ÁNO/NIE, ext_niky do výberu podľa niky.
Bez týchto knižníc zvyšok automatizácie funguje normálne.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import zabery  # noqa: E402
import beh  # noqa: E402

STOCK_PROMPTS = {
    "amater": ["an amateur smartphone video, handheld, grainy, ordinary moment",
               "a shaky phone video filmed by a friend", "a casual vertical video from someone's phone"],
    "stock": ["professional stock footage, cinematic, color graded", "aerial drone shot, commercial advertisement",
              "a polished corporate promotional video", "a slow motion cinematic shot with shallow depth of field"],
}
# príznaky (idú do modelu ako x=<kľúč>) a niky, ku ktorým patria
FEATURE_PROMPTS = {
    "izba_noc": (["a dim bedroom at night lit by a lamp", "a person alone in a dark room"], ["introvert"]),
    "okno": (["looking out of a window", "rain drops on a window"], ["introvert", "zly_den"]),
    "rano": (["morning sunlight through blinds", "an unmade bed in the morning"], ["rano_po"]),
    "ulica_noc": (["walking down a city street at night", "neon lights on a night street"], ["piatok_vecer"]),
    "elektricka": (["view from a tram or bus window at night"], ["piatok_vecer", "situationship"]),
    "auto_noc": (["inside a car or taxi at night", "city lights through a car window"], ["situationship"]),
    "dvaja": (["two people walking away together, seen from behind", "holding hands"], ["situationship"]),
    "mobil": (["a phone screen glowing in the dark", "someone texting on a phone"], ["red_flags"]),
    "dazd": (["rain on the street", "grey rainy weather"], ["zly_den"]),
    "ucenie": (["a desk with notes and books at night", "a student studying"], ["skuskove"]),
    "ohnostroj": (["fireworks in the night sky"], ["silvester"]),
    "nastroje": (["hands playing drums", "hands playing piano keys", "playing an acoustic guitar"], ["muzikanti", "sk_cz_hudba"]),
    "mesto": (["a city skyline with buildings", "a busy city centre with traffic"], []),
    "priroda": (["trees and a forest", "a field or meadow in nature"], []),
    "voda": (["a river, lake or sea", "water reflections"], []),
    "ludia": (["a crowd of people", "a person walking outdoors"], []),
    "interier": (["an indoor room with furniture", "inside an apartment"], []),
    "kapela": (["a band rehearsing in a small room", "a small concert seen from the crowd"], ["sk_cz_hudba"]),
    "tvar": (["a close-up of a person's face"], []),
    "deti": (["children playing", "a child or a baby", "kids at a school or playground", "a toddler"], []),
    "grafika": (["a map with place names and labels", "a title card with large text", "a diagram, chart or infographic",
                 "a screenshot or document with printed text", "a logo on a plain background"], []),
    "alkohol": (["a person smoking a cigarette", "glasses of beer or alcohol"], []),
}
TEMP = 100.0  # CLIP logit scale


def softmax(xs: list[float]) -> list[float]:
    m = max(xs)
    e = [math.exp(TEMP * (x - m)) for x in xs]
    s = sum(e)
    return [x / s for x in e]


def cos(a, b) -> float:
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) or 1)


def score(img_emb, text_emb: dict[str, list]) -> tuple[float, dict[str, float], list[str]]:
    """(ext_stock, príznaky 0..1, niky). Čisté funkcie nad embeddingami, aby sa dali testovať bez modelu."""
    am = max(cos(img_emb, t) for t in text_emb["amater"])
    st = max(cos(img_emb, t) for t in text_emb["stock"])
    ext_stock = softmax([am, st])[1]
    keys = list(FEATURE_PROMPTS)
    sims = [max(cos(img_emb, t) for t in text_emb[k]) for k in keys]
    probs = softmax(sims)
    feats = {k: round(p, 4) for k, p in zip(keys, probs)}
    niky: list[str] = []
    for k, p in sorted(feats.items(), key=lambda kv: -kv[1]):
        if p >= max(0.25, 2.0 / len(keys)):
            niky += [n for n in FEATURE_PROMPTS[k][1] if n not in niky]
    return round(ext_stock, 4), feats, niky


class Clip:
    def __init__(self, model: str, pretrained: str, device: str):
        import open_clip
        import torch
        self.torch = torch
        self.device = device if device != "auto" else ("cuda" if torch.cuda.is_available() else "cpu")
        self.model, _, self.prep = open_clip.create_model_and_transforms(model, pretrained=pretrained, device=self.device)
        self.tok = open_clip.get_tokenizer(model)
        self.model.eval()

    def texts(self, prompts: list[str]) -> list[list[float]]:
        with self.torch.no_grad():
            e = self.model.encode_text(self.tok(prompts).to(self.device))
            e = e / e.norm(dim=-1, keepdim=True)
        return e.cpu().tolist()

    def images(self, imgs) -> list[float]:
        with self.torch.no_grad():
            x = self.torch.stack([self.prep(i) for i in imgs]).to(self.device)
            e = self.model.encode_image(x)
            e = e / e.norm(dim=-1, keepdim=True)
            m = e.mean(0)
        return (m / m.norm()).cpu().tolist()


MODELY = {
    "vision.onnx": "https://huggingface.co/Qdrant/clip-ViT-B-32-vision/resolve/main/model.onnx",
    "text.onnx": "https://huggingface.co/Qdrant/clip-ViT-B-32-text/resolve/main/model.onnx",
    "tokenizer.json": "https://huggingface.co/Qdrant/clip-ViT-B-32-text/resolve/main/tokenizer.json",
}
MEAN = (0.48145466, 0.4578275, 0.40821073)
STD = (0.26862954, 0.26130258, 0.27577711)
CTX = 77


def preprocess(img, size: int = 224):
    """PIL obrázok -> pole (3, size, size) ako CLIP: kratšia strana na size (bicubic), stredový výrez, normalizácia."""
    import numpy as np
    from PIL import Image
    img = img.convert("RGB")
    w, h = img.size
    k = size / min(w, h)
    img = img.resize((max(size, round(w * k)), max(size, round(h * k))), Image.BICUBIC)
    w, h = img.size
    l, t = (w - size) // 2, (h - size) // 2
    a = np.asarray(img.crop((l, t, l + size, t + size)), dtype=np.float32) / 255.0
    a = (a - np.array(MEAN, dtype=np.float32)) / np.array(STD, dtype=np.float32)
    return a.transpose(2, 0, 1)


def normed(a):
    import numpy as np
    return a / (np.linalg.norm(a, axis=-1, keepdims=True) + 1e-12)


class ClipOnnx:
    """CLIP ViT-B/32 cez ONNX Runtime (CPU), bez torchu. Modely sa stiahnu raz do priečinka `dir`."""

    def __init__(self, dir: Path, vlakna: int = 2):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        dir.mkdir(parents=True, exist_ok=True)
        for name, url in MODELY.items():
            f = dir / name
            if not f.exists():
                import urllib.request
                print(f"  ↓ {name} (jednorazovo)")
                urllib.request.urlretrieve(url, str(f) + ".part")
                os.replace(str(f) + ".part", f)
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, vlakna)
        self.vis = ort.InferenceSession(str(dir / "vision.onnx"), so, providers=["CPUExecutionProvider"])
        self.txt = ort.InferenceSession(str(dir / "text.onnx"), so, providers=["CPUExecutionProvider"])
        self.tok = Tokenizer.from_file(str(dir / "tokenizer.json"))
        self.tok.enable_truncation(CTX)
        self.tok.enable_padding(length=CTX, pad_id=self.tok.token_to_id("<|endoftext|>") or 0)

    @staticmethod
    def _emb(out, n: int):
        e = out[0]
        if e.ndim == 3:        # (n, tokeny, dim) -> prvý token
            e = e[:, 0]
        if e.ndim != 2 or e.shape[0] != n or e.shape[1] != 512:
            raise RuntimeError(f"Neočakávaný tvar výstupu modelu CLIP: {e.shape}")
        return e

    def texts(self, prompts: list[str]) -> list[list[float]]:
        import numpy as np
        enc = self.tok.encode_batch(prompts)
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
        feed = {i.name: feed[i.name] for i in self.txt.get_inputs() if i.name in feed}
        return normed(self._emb(self.txt.run(None, feed), len(prompts))).tolist()

    def images(self, imgs) -> list[float]:
        import numpy as np
        x = np.stack([preprocess(i) for i in imgs]).astype(np.float32)
        name = self.vis.get_inputs()[0].name
        e = normed(self._emb(self.vis.run(None, {name: x}), len(imgs)))
        m = e.mean(0)
        return (m / (np.linalg.norm(m) + 1e-12)).tolist()


def grab(f: Path, n: int, dur: float):
    from PIL import Image
    out = []
    for j in range(n):
        t = dur * (j + 0.5) / n
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(f), "-frames:v", "1",
                              "-vf", "scale=336:-2", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
        if raw:
            import io
            out.append(Image.open(io.BytesIO(raw)).convert("RGB"))
    return out


def text_bank(enc) -> dict[str, list]:
    bank = {k: enc.texts(v) for k, v in STOCK_PROMPTS.items()}
    for k, (ps, _) in FEATURE_PROMPTS.items():
        bank[k] = enc.texts(ps)
    return bank


def run(con, enc, n_frames: int = 5, all_: bool = False, limit: int = 0) -> int:
    rows = [r for r in zabery.all_clips(con, aj_nezmerane=True) if all_ or not r["ext_json"]]
    # klipy, ktoré výber práve vyradil len preto, že CLIP ešte nemá príznak deti (inak by sa nikdy nedoohodnotili)
    videne = {r["id"] for r in rows}
    vyr = zabery.vyradene_kvalitou(con)
    for r in con.execute("SELECT * FROM klipy WHERE zdroj != 'vlastne' AND hlas IS NOT 0"):
        if r["id"] not in videne and r["id"].lower() not in vyr and '"deti"' not in (r["ext_json"] or "") \
                and zabery.absf(r["subor"]).exists():
            rows.append(r)
    if limit:
        rows = rows[:limit]
    if not rows:
        return 0
    bank = text_bank(enc)
    done = 0
    beh.krok(f"CLIP tagovanie 0/{len(rows)}", "tagovanie")
    for i, r in enumerate(rows, 1):
        f = zabery.absf(r["subor"])
        imgs = grab(f, n_frames, r["dlzka_s"] or zabery.probe(f)["dur"] or 3)
        if not imgs:
            continue
        ext_stock, feats, niky = score(enc.images(imgs), bank)
        con.execute("UPDATE klipy SET ext_stock=?, ext_json=?, ext_niky=? WHERE id=?",
                    (ext_stock, json.dumps(feats), ",".join(niky), r["id"]))
        done += 1
        con.commit()  # po každom klipe: prerušenie nič nestratí
        beh.pokrok(i, len(rows), f"CLIP tagovanie {i}/{len(rows)}")
        if i % 20 == 0:
            print(f"  {i}/{len(rows)}")
    con.commit()
    print(f"  -> CLIP ohodnotil {done} klipov")
    return done


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=["auto", "onnx", "torch"], default="auto",
                    help="onnx = ľahké (onnxruntime), torch = open_clip; auto = onnx, ak je nainštalované")
    ap.add_argument("--model", default="ViT-B-32", help="len pre torch")
    ap.add_argument("--pretrained", default="openai")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--snimky", type=int, default=5, help="snímok na klip")
    ap.add_argument("--vsetky", action="store_true", help="prepočítať aj už ohodnotené")
    ap.add_argument("--vlakna", type=int, default=2, help="počet CPU vlákien (menej = PC ostane použiteľný)")
    a = ap.parse_args()
    beh.zacni("tagovanie", "CLIP tagovanie", krok="načítavam model")
    try:
        os.nice(10)
    except (AttributeError, OSError):
        pass
    be = a.backend
    if be == "auto":
        try:
            import onnxruntime, tokenizers  # noqa: F401
            be = "onnx"
        except ImportError:
            be = "torch"
    try:
        if be == "onnx":
            enc = ClipOnnx(zabery.KAT / "modely", a.vlakna)
        else:
            import torch
            torch.set_num_threads(max(1, a.vlakna))
            enc = Clip(a.model, a.pretrained, a.device)
    except ImportError:
        beh.skonci("chyba", "chýba knižnica pre CLIP")
        sys.exit("Chýba knižnica pre CLIP. Nainštaluj: pip install -r requirements-model.txt (pozri ZABERY.md).")
    try:
        run(zabery.connect(), enc, a.snimky, a.vsetky)
    except BaseException as e:  # noqa: BLE001
        beh.skonci("chyba", f"{e.__class__.__name__}: {e}")
        raise
    beh.skonci("ok")
