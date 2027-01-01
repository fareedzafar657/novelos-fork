"""Read comic pages in memory, without extracting paths onto disk."""

import base64
import io
import os
import re
import stat
import zipfile
from pathlib import Path

from PIL import Image

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
MAX_PAGES = 300
MAX_PIXELS = 24_000_000
MAX_TOTAL = 96 * 1024 * 1024


class Refused(ValueError):
    """Only fixed, author-facing messages may cross the decoder boundary."""


def members(archive):
    items = archive.infolist()
    if len(items) > 1500 or sum(i.file_size for i in items) > MAX_TOTAL:
        raise Refused("Archive exceeds the entry or unpacking limit.")
    seen = set()
    for item in items:
        name = item.filename
        if (not name or len(name) > 512 or "\\" in name or ":" in name or name.startswith("/")
                or ".." in name.split("/") or name.casefold() in seen):
            raise Refused("Unsafe or duplicate archive path.")
        seen.add(name.casefold())
        if isinstance(item, zipfile.ZipInfo):
            if (item.flag_bits & 1 or stat.S_ISLNK(item.external_attr >> 16)
                    or item.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)):
                raise Refused("Encrypted, linked or unsupported archive entry.")
        elif item.needs_password() or item.is_symlink() or item.file_redir or item.volume:
            raise Refused("Use a single, unencrypted archive without links.")
        if not item.is_dir():
            yield item


def thumbnail(image: Image.Image) -> str:
    image.thumbnail((128, 160))
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "JPEG", quality=65)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def picture(data: bytes, name: str, budget: int) -> dict:
    with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP", "TIFF", "BMP"]) as image:
        if image.width * image.height > min(budget, MAX_PIXELS) or getattr(image, "n_frames", 1) != 1:
            raise Refused("Split large or multi-frame images into individual pages.")
        return {"locator": name, "width": image.width, "height": image.height,
                "ocr": True, "thumbnail": thumbnail(image)}


def _archive(data: bytes, ext: str):
    if ext == ".cbz":
        return zipfile.ZipFile(io.BytesIO(data))
    import rarfile

    if not data.startswith(b"Rar!\x1a\x07"):
        raise Refused("Expected a RAR comic archive.")
    if os.name == "nt":
        # Windows tar can list RAR5 files it cannot actually decompress.
        # WinRAR normally installs its decoder outside PATH.
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            folder = os.environ.get(env)
            if folder and Path(folder).is_absolute():
                decoder = Path(folder) / "WinRAR" / "UnRAR.exe"
                if decoder.is_file():
                    rarfile.UNRAR_TOOL = str(decoder)
                    break
        rarfile.BSDTAR_TOOL = "tar.exe"
    return rarfile.RarFile(io.BytesIO(data), errors="strict")


def comic(data: bytes, ext: str) -> list[dict]:
    import rarfile

    try:
        with _archive(data, ext) as archive:
            images = [i for i in members(archive) if Path(i.filename).suffix.lower() in IMAGES]
            if not 1 <= len(images) <= MAX_PAGES:
                raise Refused("Select a comic with 1 to 300 image pages.")
            images.sort(key=lambda i: [int(t) if t.isdecimal() else t.casefold()
                                       for t in re.split(r"(\d+)", i.filename)])
            pages = []
            budget = 240_000_000
            for item in images:
                if item.file_size > 25 * 1024 * 1024:
                    raise Refused("A comic page exceeds 25 MiB.")
                with archive.open(item) as stream:
                    raw = stream.read(item.file_size + 1)
                if len(raw) != item.file_size:
                    raise Refused("Incomplete archive page.")
                page = picture(raw, item.filename, budget)
                budget -= page["width"] * page["height"]
                pages.append(page)
            return pages
    except rarfile.RarCannotExec as exc:
        raise Refused("Missing CBR decoder. Install UnRAR, 7-Zip or bsdtar and retry this item.") from exc
