"""Make or refresh the folder ``Ubuntulinux/`` next to ``local/`` (run on the developer's PC).

    python local/ubuntu/yigish.py

It copies the program into ``Ubuntulinux/dastur`` and writes ``yuklash.sh`` and
``start.sh``. It downloads nothing: what stands in ``packets/`` is kept, and the script
says when something there is missing or does not match ``uv.lock``.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

LOCAL = Path(__file__).resolve().parent.parent
OUT = LOCAL.parent / "Ubuntulinux"
PACKETS = OUT / "packets"
CODE = ["yoriqnoma_local", "projects", "runs", "settings_app", "templates", "static"]
LIBRARIES = ["schemas", "scanner", "core"]
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "tests", ".mypy_cache", ".ruff_cache")
# what only Windows needs, and what the Ubuntu folder adds to uv.lock
OLLAMA_URL = "https://github.com/ollama/ollama/releases/download/v0.40.15"
MODEL_URL = "https://registry.ollama.ai/v2/library/gemma4/blobs"
SMALL = 1 << 20  # smaller model files travel inside model_yuklash.sh
WINDOWS_ONLY = {"colorama"}
EXTRA = {"zstandard", "tzdata"}
# the list that stands in git instead of the files: folder -> (what it is, where it is from)
LIST = "ROYXAT.txt"
WHAT = {
    "python": ("Python 3.12", "github.com/astral-sh/python-build-standalone (20261026)"),
    "wheels": ("Python kutubxonalari", "pypi.org: python local/ubuntu/kutubxonalar.py"),
    "chromium": ("Brauzer", "cdn.playwright.dev (Playwright 1.64.1, Linux headless shell)"),
    "libs": ("Tizim kutubxonalari va shriftlar", "archive.ubuntu.com (Ubuntu 22.04, amd64)"),
    "ollama": ("Ollama 0.40.15", "github.com/ollama/ollama/releases/tag/v0.40.15"),
    "model": ("gemma4:26b modeli", "ollama pull gemma4:26b, keyin ~/.ollama/models"),
}


def code() -> None:
    target = OUT / "dastur"
    if target.exists():
        shutil.rmtree(target)
    for name in CODE:
        shutil.copytree(LOCAL / name, target / name, ignore=IGNORE)
    for name in LIBRARIES:
        shutil.copytree(
            LOCAL / "packages" / name / "src", target / "packages" / name / "src", ignore=IGNORE
        )
    shutil.copy(LOCAL / "manage.py", target / "manage.py")
    (target / "ubuntu").mkdir()
    for name in ("muhit.sh", "ishga.py", "tekshir.py"):
        unix(LOCAL / "ubuntu" / name, target / "ubuntu" / name)
    for name in ("yuklash.sh", "start.sh", "OQING.txt"):
        unix(LOCAL / "ubuntu" / name, OUT / name)


def model_script() -> None:
    """model_yuklash.sh: one file that downloads Ollama and the model (small files inside it)."""
    model = PACKETS / "model"
    files = sorted(p for p in model.rglob("*") if p.is_file())
    big = [p for p in files if p.stat().st_size >= SMALL]
    packed = io.BytesIO()
    with gzip.GzipFile(fileobj=packed, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            for path in files:
                if path in big:
                    continue
                entry = tarfile.TarInfo(path.relative_to(model).as_posix())
                entry.size = path.stat().st_size
                tar.addfile(entry, io.BytesIO(path.read_bytes()))
    ollama = PACKETS / "ollama" / "ollama-linux-amd64.tar.zst"
    with ollama.open("rb") as fh:
        digest = hashlib.file_digest(fh, "sha256").hexdigest()
    rows = f'  "{digest} {ollama.stat().st_size} ollama/{ollama.name} {OLLAMA_URL}/{ollama.name}"'
    for path in big:
        sha = path.name.removeprefix("sha256-")
        rows += (
            f'\n  "{sha} {path.stat().st_size} model/blobs/{path.name} {MODEL_URL}/sha256:{sha}"'
        )
    text = (LOCAL / "ubuntu" / "model_yuklash.sh").read_text(encoding="utf-8")
    text = text.replace("@@BIG@@", rows)
    text = text.replace("@@SMALL@@", base64.encodebytes(packed.getvalue()).decode().strip())
    (OUT / "model_yuklash.sh").write_bytes(text.replace("\r\n", "\n").encode())


def unix(source: Path, target: Path) -> None:
    """Linux does not run a script with Windows line ends."""
    target.write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))


def chromium(archive: Path, revision: str) -> None:
    """Playwright's zip -> tar.gz in the layout Playwright looks for (keeps the run bits)."""
    out = PACKETS / "chromium" / f"chromium_headless_shell-{revision}.tar.gz"
    base = f"chromium_headless_shell-{revision}"
    with zipfile.ZipFile(archive) as zf, tarfile.open(out, "w:gz") as tar:
        for info in zf.infolist():
            if info.is_dir():
                continue
            entry = tarfile.TarInfo(f"{base}/{info.filename}")
            entry.size = info.file_size
            entry.mode = (info.external_attr >> 16) & 0o777 or 0o644
            with zf.open(info) as fh:
                tar.addfile(entry, fh)
        done = tarfile.TarInfo(f"{base}/INSTALLATION_COMPLETE")
        tar.addfile(done)


def normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def problems() -> list[str]:
    out: list[str] = []
    wanted_file = PACKETS / "wheels" / "requirements.txt"
    wanted = {}
    for line in wanted_file.read_text(encoding="utf-8").splitlines():
        if "==" in line:
            name, version = line.split("==")
            wanted[normal(name)] = version.strip()
    lock = tomllib.loads((LOCAL / "uv.lock").read_text(encoding="utf-8"))
    locked = {normal(p["name"]): p.get("version", "") for p in lock["package"]}
    for name, version in wanted.items():
        if name not in EXTRA and locked.get(name) != version:
            out.append(f"{name}: packets'da {version}, uv.lock'da {locked.get(name)}")
        found = [
            w
            for w in (PACKETS / "wheels").glob("*.whl")
            if normal(w.name.split("-")[0]) == name and w.name.split("-")[1] == version
        ]
        if not found:
            out.append(f"{name}=={version} fayli yo'q")
    if WINDOWS_ONLY & set(wanted):
        out.append("requirements.txt ichida faqat Windows uchun kutubxona bor")
    driver = LOCAL / ".venv" / "Lib" / "site-packages" / "playwright" / "driver"
    for path in driver.rglob("browsers.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        revision = next(
            b["revision"] for b in data["browsers"] if b["name"] == "chromium-headless-shell"
        )
        if not list((PACKETS / "chromium").glob(f"*-{revision}.tar.gz")):
            out.append(f"chromium {revision} yo'q")
    for name in ("python", "libs", "ollama", "model"):
        if not any((PACKETS / name).iterdir()):
            out.append(f"packets/{name} bo'sh")
    return out


def checksums() -> None:
    """yuklash.sh checks every file: a copy to the server may be cut short."""
    lines = []
    listed: dict[str, list[str]] = {name: [] for name in WHAT}
    skip = {"SHA256SUMS", LIST}
    for path in sorted(p for p in PACKETS.rglob("*") if p.is_file() and p.name not in skip):
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            while chunk := fh.read(1 << 22):
                digest.update(chunk)
        name = path.relative_to(PACKETS).as_posix()
        lines.append(f"{digest.hexdigest()}  {name}\n")
        size = path.stat().st_size
        listed[name.split("/")[0]].append(f"  {name}  ({size:,} bayt)\n".replace(",", " "))
    (PACKETS / "SHA256SUMS").write_bytes("".join(lines).encode())
    text = (
        "PACKETS PAPKASIDAGI FAYLLAR\n\n"
        "Bu fayllar katta (jami 20 GB), shuning uchun GitHub'da yo'q: bu yerda faqat nomlari.\n"
        "Ular to'plangan kompyuterdagi Ubuntulinux/packets papkasida turadi. yuklash.sh ishlashi\n"
        "uchun hammasi shu joyda bo'lishi kerak.\n"
    )
    for folder, (what, source) in WHAT.items():
        text += f"\n{folder}/  -  {what}\n  Manba: {source}\n" + "".join(listed[folder])
    (PACKETS / LIST).write_bytes(text.encode())


def main() -> None:
    if len(sys.argv) == 4 and sys.argv[1] == "chromium":
        chromium(Path(sys.argv[2]), sys.argv[3])
        return
    code()
    found = problems()
    for line in found:
        print("!!", line)
    if found:
        raise SystemExit("packets to'liq emas")
    checksums()
    model_script()
    print(f"Tayyor: {OUT}")


main()
