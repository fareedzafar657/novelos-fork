"""Bounded local source preview workers. Input is never a prompt or a chapter."""

import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

from .comics import IMAGES, MAX_PAGES, MAX_PIXELS, Refused, comic, members, picture, thumbnail
from .parse import MAX_BYTES, parse_manuscript
from .tables import sheets

MAX_RESULT = 3 * 1024 * 1024
_slots = threading.BoundedSemaphore(2)


def pdf_pages(data: bytes) -> list[dict]:
    import pypdfium2 as pdf

    pages: list[dict] = []
    with pdf.PdfDocument(data) as document:
        if not 1 <= len(document) <= MAX_PAGES:
            raise Refused("Split the PDF into groups of up to 300 pages.")
        for page in document:
            width, height = page.get_size()
            if not 1 <= min(width, height) <= max(width, height) <= 20000:
                raise Refused("Unsupported PDF dimensions.")
            text_page = page.get_textpage()
            text = text_page.get_text_bounded().strip()
            text_page.close()
            bitmap = page.render(scale=min(128 / width, 160 / height))
            pages.append({"locator": f"Page {len(pages) + 1}", "text": text, "ocr": not text,
                          "thumbnail": thumbnail(bitmap.to_pil())})
            bitmap.close()
            page.close()
    return pages


def decode(data: bytes, ext: str) -> dict:
    if not 0 < len(data) <= MAX_BYTES:
        raise Refused("Empty or oversized source.")
    if ext in {".docx", ".epub", ".xlsx"}:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for item in members(archive):
                if item.filename.lower().endswith(("vbaproject.bin", ".exe")):
                    raise Refused("Remove macros and executable files first.")
    if ext in {".md", ".markdown", ".txt", ".docx", ".epub"}:
        book = parse_manuscript(data, "source" + ext)
        return {"format": ext[1:], "warnings": book.warnings, "units": [
            {"locator": f"Chapter {i}", "title": c.title, "text": c.text}
            for i, c in enumerate(book.chapters, 1)]}
    if ext in {".csv", ".tsv", ".xlsx"}:
        units = sheets(data, ext)
    elif ext == ".pdf":
        units = pdf_pages(data)
    elif ext in IMAGES:
        units = [picture(data, "Image 1", MAX_PIXELS)]
    elif ext in {".cbz", ".cbr"}:
        units = comic(data, ext)
    else:
        raise Refused("Unsupported format. Select a supported source file.")
    return {"format": ext[1:], "units": units}


def _worker() -> None:
    import psutil

    def guard():
        process = psutil.Process()
        tick = threading.Event()
        while not tick.wait(0.1):
            if process.memory_info().rss > 512 * 1024 * 1024:
                os._exit(2)

    threading.Thread(target=guard, daemon=True).start()
    try:
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        if len(sys.argv) > 2:
            from ..services.visual_analysis import render
            result = render(raw, sys.argv[1], json.loads(sys.argv[2]))
        else:
            result = decode(raw, sys.argv[1])
        if not result["units"]:
            raise Refused("No readable units found.")
        encoded = json.dumps(result, ensure_ascii=False).encode()
        if len(encoded) > MAX_RESULT or b"\\u0000" in encoded:
            raise Refused("Split the source or remove invalid characters before previewing.")
    except Refused as exc:
        encoded = json.dumps({"error": str(exc)}).encode()
    except ImportError:
        encoded = b'{"error":"Missing decoder. Install source dependencies and retry."}'
    except Exception:
        encoded = b'{"error":"Unreadable or encrypted file. Check its format and retry."}'
    sys.stdout.buffer.write(encoded)


def preview(data: bytes, name: str, visual: dict | None = None) -> dict:
    ext = Path(name).suffix.lower()
    if not ext or len(ext) > 10 or not ext[1:].isascii() or not ext[1:].isalnum():
        raise Refused("Choose a file with a supported extension.")
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "LANG", "HOME", "USERPROFILE"}}
    if os.name == "nt" and ext == ".cbr":
        for key in ("ProgramFiles", "ProgramFiles(x86)"):
            if key in os.environ:
                env[key] = os.environ[key]
    args = [sys.executable, "-m", "server.importer.source_adapters", ext]
    if visual:
        args.append(json.dumps(visual))
        env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
        if visual["engine"] == "tesseract" and "TESSDATA_PREFIX" in os.environ:
            env["TESSDATA_PREFIX"] = os.environ["TESSDATA_PREFIX"]
    with _slots:
        try:
            out = subprocess.run(args,
                                 env=env, input=data, capture_output=True, timeout=30, check=True)
            result = json.loads(out.stdout)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise Refused("Decoder stopped or exceeded preview limits. Try a smaller file.") from exc
    if "error" in result:
        raise Refused(result["error"])
    return result


if __name__ == "__main__":
    _worker()
