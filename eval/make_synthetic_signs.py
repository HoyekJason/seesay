"""Synthetic French signs for the evaluation (no real French signs were photographed).

Each sign is drawn with a Windows font on a wall-like background, then degraded like a phone
picture: perspective tilt, slight blur (sigma 0.6-0.9, phone-like: stronger blur makes the
quality check reject them as blurry), sensor noise, uneven light and JPEG compression. The
result is NOT a real photo — results on these images are reported separately as "synthetic".

    backend\\.venv\\Scripts\\python.exe eval\\make_synthetic_signs.py

Writes eval/synthetic/*.jpg and eval/synthetic/ground_truth.json (same format as the scene
photos: file name -> the lines of text in it). Deterministic (fixed seed).
"""

import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent / "synthetic"
FONTS = Path("C:/Windows/Fonts")
W, H = 600, 800

# (file, lines, font, text colour, sign colour, wall colour, tilt, blur, light)
SIGNS = [
    ("fr_sortie_de_secours.jpg", ["SORTIE DE SECOURS"], "arialbd.ttf", (255, 255, 255),
     (0, 128, 60), (214, 206, 190), 0.08, 0.7, 0.9),
    ("fr_salle_reunion.jpg", ["Salle de réunion", "204"], "segoeuib.ttf", (30, 30, 30),
     (235, 235, 235), (196, 170, 130), -0.06, 0.6, 1.0),
    ("fr_acces_interdit.jpg", ["ACCÈS INTERDIT", "au public"], "arialbd.ttf", (255, 255, 255),
     (190, 20, 30), (225, 225, 220), 0.12, 0.8, 0.8),
    ("fr_toilettes.jpg", ["Toilettes", "Hommes"], "bahnschrift.ttf", (20, 20, 20),
     (250, 250, 250), (150, 160, 170), -0.10, 0.7, 0.7),
    ("fr_fermer_la_porte.jpg", ["Merci de fermer la porte", "derrière vous."], "calibri.ttf",
     (25, 25, 25), (255, 250, 235), (220, 214, 200), 0.05, 0.6, 1.0),
    ("fr_defense_de_fumer.jpg", ["DÉFENSE DE FUMER"], "verdana.ttf", (200, 20, 20),
     (250, 250, 250), (205, 200, 195), -0.14, 0.6, 0.85),
]


def draw_sign(lines, font_file, text_rgb, sign_rgb, wall_rgb, rng) -> np.ndarray:
    wall = np.full((H, W, 3), wall_rgb, np.float32)
    wall += rng.normal(0, 6, (H, W, 1))  # plaster texture
    image = Image.fromarray(np.clip(wall, 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(image)
    size = 60
    while True:  # the largest size whose sign fits within 78 % of the width
        font = ImageFont.truetype(str(FONTS / font_file), size)
        boxes = [draw.textbbox((0, 0), line, font=font) for line in lines]
        text_w = max(b[2] - b[0] for b in boxes)
        if text_w + 68 <= W * 0.78 or size <= 20:
            break
        size -= 2
    line_h = max(b[3] - b[1] for b in boxes) + 18
    pad = 34
    sign_w, sign_h = text_w + 2 * pad, line_h * len(lines) + 2 * pad - 18
    x0, y0 = (W - sign_w) // 2, int(H * 0.30)
    draw.rounded_rectangle((x0, y0, x0 + sign_w, y0 + sign_h), 12, fill=sign_rgb)
    for i, (line, box) in enumerate(zip(lines, boxes, strict=True)):
        lx = x0 + (sign_w - (box[2] - box[0])) // 2 - box[0]
        draw.text((lx, y0 + pad + i * line_h - box[1]), line, font=font, fill=text_rgb)
    return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)


def camera(image: np.ndarray, tilt: float, blur: float, light: float, rng) -> np.ndarray:
    h, w = image.shape[:2]
    d = abs(tilt) * w
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    if tilt > 0:  # right side further away
        dst = np.float32([[0, 0], [w, d * 0.6], [w, h - d * 0.6], [0, h]])
    else:
        dst = np.float32([[0, d * 0.6], [w, 0], [w, h], [0, h - d * 0.6]])
    image = cv2.warpPerspective(
        image, cv2.getPerspectiveTransform(src, dst), (w, h), borderMode=cv2.BORDER_REPLICATE
    )
    image = cv2.GaussianBlur(image, (0, 0), blur)
    gradient = np.linspace(light, 1.0, w, dtype=np.float32)[None, :, None]  # uneven light
    noisy = image.astype(np.float32) * gradient + rng.normal(0, 5, image.shape)
    image = np.clip(noisy, 0, 255).astype(np.uint8)
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 70])
    assert ok
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    rng = np.random.default_rng(2026)
    truth = {}
    for name, lines, font, text_rgb, sign_rgb, wall_rgb, tilt, blur, light in SIGNS:
        image = camera(draw_sign(lines, font, text_rgb, sign_rgb, wall_rgb, rng), tilt, blur, light, rng)
        cv2.imwrite(str(OUT / name), image, [cv2.IMWRITE_JPEG_QUALITY, 92])
        truth[name] = lines
    (OUT / "ground_truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"{len(truth)} synthetic signs in {OUT}")


if __name__ == "__main__":
    main()
