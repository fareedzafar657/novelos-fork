"""Raster and CPU-only OCR work inside the isolated source decoder."""

import base64
import csv
import io
import subprocess
from itertools import groupby

from PIL import Image

from ..importer.comics import IMAGES, MAX_PIXELS, Refused, _archive, members


def page_image(raw: bytes, ext: str, page: int, locator: str) -> Image.Image:
    if ext == ".pdf":
        import pypdfium2 as pdf

        with pdf.PdfDocument(raw) as doc:
            sheet = doc[page - 1]
            bitmap = sheet.render(scale=min(3, 2048 / max(sheet.get_size())))
            return bitmap.to_pil().convert("RGB")
    if ext in {".cbz", ".cbr"}:
        with _archive(raw, ext) as archive:
            item = next(i for i in members(archive) if i.filename == locator)
            with archive.open(item) as stream:
                raw = stream.read(item.file_size + 1)
    elif ext not in IMAGES:
        raise Refused("Select a visual source.")
    with Image.open(io.BytesIO(raw)) as image:
        if image.width * image.height > MAX_PIXELS:
            raise Refused("Image exceeds the page limit.")
        image.thumbnail((2048, 2048))
        return image.convert("RGB")


def panels(image: Image.Image, rtl: bool) -> list[list[int]]:
    """Split on full white gutters. Borderless drawings stay editable as one region."""
    mask = image.convert("L").resize((256, 256)).point(lambda x: 255 if x < 205 else 0)
    result = []

    def split(rect, depth):
        x, y, right, bottom = rect
        columns, rows = mask.crop(rect).getprojection()
        if depth < 5:
            for horizontal, counts in ((True, rows), (False, columns)):
                start = 0
                gaps = []
                for ink, run in groupby(counts):
                    end = start + len(list(run))
                    if not ink and end - start >= 3 and start >= 24 and len(counts) - end >= 24:
                        gaps.append((end - start, (start + end) // 2))
                    start = end
                if gaps:
                    cut = max(gaps)[1]
                    parts = ([(x, y, right, y + cut), (x, y + cut, right, bottom)] if horizontal else
                             [(x, y, x + cut, bottom), (x + cut, y, right, bottom)])
                    for part in reversed(parts) if rtl and not horizontal else parts:
                        split(part, depth + 1)
                    return
        result.append([round(v * 1000 / 256) for v in rect])

    split((0, 0, 256, 256), 0)
    return result


def recognize(image: Image.Image, engine: str, script: str) -> dict:
    lines = []
    if engine == "rapidocr":
        from rapidocr_onnxruntime import RapidOCR

        reader = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
        items, _ = reader(image)
        for quad, text, confidence in items or []:
            xs, ys = zip(*quad, strict=True)
            lines.append((text, round(float(confidence) * 100), [min(xs), min(ys), max(xs), max(ys)]))
    else:
        buf = io.BytesIO()
        image.save(buf, "PNG")
        vertical = script == "jpn_vert"
        try:
            out = subprocess.run(["tesseract", "stdin", "stdout", "-l", script, "--psm",
                                  "5" if vertical else "6", "tsv"], input=buf.getvalue(),
                                 capture_output=True, timeout=20, check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            raise Refused("Tesseract or its selected language pack is unavailable.") from exc
        columns = {}
        for row in csv.DictReader(io.StringIO(out.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
            if row["text"].strip():
                x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
                word = (row["text"], round(float(row["conf"])), [x, y, x + w, y + h])
                if vertical:
                    # Tesseract returns words in reading order within a line. A
                    # wider glyph can start farther left than its neighbours.
                    column = tuple(row.get(k) for k in ("block_num", "par_num", "line_num"))
                    columns.setdefault(column if all(column) else (x,), []).append(word)
                else:
                    lines.append(word)
        if vertical:
            def column_position(words):
                center = sum(box[0] + box[2] for _, _, box in words) / (2 * len(words))
                return -center, words[0][2][1]

            for words in sorted(columns.values(), key=column_position):
                lines.extend(words)
    return {"text": (" " if script == "eng" else "").join(t for t, _, _ in lines),
            "confidence": min((max(0, min(100, n)) for _, n, _ in lines), default=0),
            "lines": [{"text": t, "confidence": n, "box": [int(v) for v in box]} for t, n, box in lines[:300]],
            "size": list(image.size)}


def render(raw: bytes, ext: str, options: dict) -> dict:
    image = page_image(raw, ext, options["page"], options["locator"])
    box = options["box"]
    crop = image.crop(tuple(round(v * image.size[i % 2] / 1000) for i, v in enumerate(box)))
    if min(crop.size) < 1:
        raise Refused("Choose a larger region.")
    engine = options["engine"]
    if engine in ("rapidocr", "tesseract"):
        return {"units": [recognize(crop, engine, options["script"])]}
    buf = io.BytesIO()
    crop.save(buf, format="JPEG", quality=88)
    return {"units": [{"image": base64.b64encode(buf.getvalue()).decode(),
                       "panels": panels(image, options["rtl"]) if engine == "page" else []}]}
