"""Local-only recognition of the numeric readouts. No image or credential uploads."""
from __future__ import annotations
from collections import Counter
from functools import lru_cache
from io import BytesIO
import logging
import re

LOG = logging.getLogger("ga6")
_RAPID = None
_RAPID_UNAVAILABLE = False

def number(text):
    cleaned = re.sub(r"[\s,$]", "", str(text))
    if re.fullmatch(r"[0-9]{4,7}", cleaned):
        return int(cleaned)
    return None

def views(raw):
    from PIL import Image, ImageOps, ImageFilter
    import numpy as np
    import cv2
    with Image.open(BytesIO(raw)) as src:
        rgba = src.convert("RGBA")
        im = Image.new("RGBA", rgba.size, "white")
        im.alpha_composite(rgba)
        rgb = im.convert("RGB")
    rgb.thumbnail((1000, 350))
    gray = ImageOps.grayscale(rgb)
    if min(gray.size) < 4:
        return [rgb]
    a = np.asarray(gray)
    border = np.concatenate((a[0], a[-1], a[:,0], a[:,-1]))
    if np.median(border) < 115:
        gray = ImageOps.invert(gray)
    gray = ImageOps.autocontrast(gray, cutoff=1)
    scale = min(8, max(2, round(110 / max(1, gray.height))))
    large = gray.resize((gray.width * scale, gray.height * scale), Image.Resampling.LANCZOS)
    a = np.asarray(large)
    _, otsu = cv2.threshold(a, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    adaptive = cv2.adaptiveThreshold(a,255,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY,31,12)
    variants = [large, Image.fromarray(otsu), Image.fromarray(adaptive),
                large.filter(ImageFilter.MedianFilter(3)),
                large.point(lambda p: 255 if p >= 115 else 0),
                large.point(lambda p: 255 if p >= 165 else 0)]
    # Normalize the background and add room for line segmentation.
    norm = [ImageOps.expand(v, border=12, fill=255) for v in variants]
    # Color image preserves evidence lost by grayscale conversion.
    color = rgb.resize((rgb.width*scale, rgb.height*scale),Image.Resampling.BICUBIC)
    return [color, *norm]

def rapid_engine():
    global _RAPID, _RAPID_UNAVAILABLE
    if _RAPID_UNAVAILABLE:
        return None
    if _RAPID is None:
        try:
            from rapidocr import RapidOCR
            _RAPID = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": 2,
                                      "EngineConfig.onnxruntime.inter_op_num_threads": 1})
        except Exception as exc:
            LOG.warning("Second OCR engine unavailable: %s", type(exc).__name__)
            _RAPID_UNAVAILABLE = True
    return _RAPID

@lru_cache(maxsize=128)
def recognize(raw: bytes):
    from PIL import Image
    import numpy as np
    import pytesseract
    prepared = views(raw)
    tess, neural = Counter(), Counter()
    for view in prepared:
        for psm in (7, 8, 13):
            try:
                text = pytesseract.image_to_string(view, config=f"--psm {psm} -c tessedit_char_whitelist=0123456789,$", timeout=8)
                n = number(text)
                if n is not None:
                    tess[n] += 1
            except Exception:
                continue
    engine = rapid_engine()
    if engine is not None:
        for view in prepared:
            try:
                # Recognition is local. This is a single line of already-cropped text.
                arr = np.asarray(view.convert("RGB"))[:,:,::-1].copy()
                result = engine(arr, use_det=False, use_cls=False, use_rec=True)
                texts = getattr(result,"txts",None)
                scores = getattr(result,"scores",None)
                if texts is None or scores is None:
                    continue
                for txt, conf in zip(texts, scores):
                    n = number(txt)
                    if n is not None and float(conf) >= .55:
                        neural[n] += 2 if float(conf) >= .90 else 1
            except Exception:
                continue
    return tess, neural

def pick(tess, neural, bucket_ok):
    # Cap votes from correlated preprocessing variants, favor agreement between engines.
    ranked = []
    for n in set(tess) | set(neural):
        if not bucket_ok(n):
            continue
        t, r = tess[n], neural[n]
        score = min(t, 9) + min(r, 12) + (9 if t and r else 0)
        ranked.append((score, r, t, n))
    ranked.sort(reverse=True)
    if not ranked:
        return None
    score, r, t, n = ranked[0]
    if r or t >= 2:
        return n
    return None

def smoke_test():
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 30)
    for expected in (14625, 83189, 51513):
        im = Image.new("RGB",(180,48),"white")
        ImageDraw.Draw(im).text((8,4),str(expected),font=font,fill="black")
        buf = BytesIO(); im.save(buf,format="PNG")
        t,r = recognize(buf.getvalue())
        got = pick(t,r,lambda n: True)
        if got != expected:
            raise AssertionError("Synthetic OCR test failed")
        print("Synthetic OCR test passed", expected, "neural engine:", bool(r))
    if rapid_engine() is None:
        raise AssertionError("Neural OCR failed to initialize")

if __name__ == "__main__":
    smoke_test()
