"""Image -> model input, in PIL + numpy only, so the API can run the SAME code without torch.

Eval view: resize the shorter side to 256, centre-crop 224, ImageNet mean/std, CHW float32.
Resizing everything to one grid also removes the raw-size cue that separates D1 from D2
(EDA finding 1: D2 is always 300x300).

Train views add field-like variation (crop, flip, rotation, colour, blur, JPEG quality) with a
seeded RNG; they are only used to extract extra training features, never for val/test.
"""

from __future__ import annotations

import io

import numpy as np
import numpy.typing as npt
from PIL import Image, ImageEnhance, ImageFilter

SIZE = 224
RESIZE = 256
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def _resize_short(img: Image.Image, short: int) -> Image.Image:
    w, h = img.size
    scale = short / min(w, h)
    return img.resize(
        (max(short, round(w * scale)), max(short, round(h * scale))), Image.Resampling.BILINEAR
    )


def _centre_crop(img: Image.Image, side: int) -> Image.Image:
    w, h = img.size
    left, top = (w - side) // 2, (h - side) // 2
    return img.crop((left, top, left + side, top + side))


def to_array(img: Image.Image) -> npt.NDArray[np.float32]:
    """224x224 RGB image -> normalised CHW float32."""
    if img.size != (SIZE, SIZE):
        raise ValueError(f"expected {SIZE}x{SIZE}, got {img.size}")
    arr = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    return np.ascontiguousarray(((arr - MEAN) / STD).transpose(2, 0, 1))


def eval_view(img: Image.Image) -> npt.NDArray[np.float32]:
    return to_array(_centre_crop(_resize_short(img.convert("RGB"), RESIZE), SIZE))


def train_view(img: Image.Image, rng: np.random.Generator) -> npt.NDArray[np.float32]:
    img = img.convert("RGB")
    w, h = img.size
    # random resized crop: 60-100 % of the area, aspect 3/4-4/3
    area = w * h * rng.uniform(0.6, 1.0)
    aspect = np.exp(rng.uniform(np.log(3 / 4), np.log(4 / 3)))
    cw = int(min(w, round(np.sqrt(area * aspect))))
    ch = int(min(h, round(np.sqrt(area / aspect))))
    left = int(rng.integers(0, w - cw + 1))
    top = int(rng.integers(0, h - ch + 1))
    img = img.crop((left, top, left + cw, top + ch)).resize((SIZE, SIZE), Image.Resampling.BILINEAR)
    if rng.random() < 0.5:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if rng.random() < 0.5:
        img = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    img = img.rotate(
        float(rng.uniform(-25, 25)), resample=Image.Resampling.BILINEAR, fillcolor=(0, 0, 0)
    )
    for enhancer in (ImageEnhance.Brightness, ImageEnhance.Contrast, ImageEnhance.Color):
        img = enhancer(img).enhance(float(rng.uniform(0.7, 1.3)))
    if rng.random() < 0.3:
        img = img.filter(ImageFilter.GaussianBlur(radius=float(rng.uniform(0.3, 1.5))))
    if rng.random() < 0.5:  # phone-like JPEG compression
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=int(rng.integers(40, 96)))
        img = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    return to_array(img)
