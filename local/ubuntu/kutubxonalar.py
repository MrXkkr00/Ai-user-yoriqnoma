"""Download the Linux wheels of uv.lock into Ubuntulinux/packets/wheels (needs internet).

    python local/ubuntu/kutubxonalar.py

Run it after uv.lock changed, then run yigish.py. Every file's sha256 is checked.
Windows computers only: wheels without a platform are taken from packets/lokal when there.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

LOCAL = Path(__file__).resolve().parent.parent
OUT = LOCAL.parent / "Ubuntulinux" / "packets" / "wheels"
HAVE = LOCAL.parent / "packets" / "lokal" / "wheels"
PART = 4 << 20
# unpack Ollama's archive; time zones (a small Ubuntu has none)
EXTRA = {"zstandard": "0.25.0", "tzdata": ""}
GLIBC = (2, 28)  # the newest glibc a wheel may ask for; Ubuntu 22.04 has 2.35


def normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def fits(file: str) -> int:
    """How well a wheel fits (0: not at all)."""
    parts = file.removesuffix(".whl").split("-")
    python, abi, platform = parts[-3:]
    if platform == "any":
        return 1 if "py3" in python and abi == "none" else 0
    if "x86_64" not in platform or "manylinux" not in platform:
        return 0
    versions = [(int(a), int(b)) for a, b in re.findall(r"manylinux_(\d+)_(\d+)", platform)]
    if versions and min(versions) > GLIBC:
        return 0
    if python == "cp312" and abi == "cp312":
        return 4
    if abi == "abi3" and int(python.removeprefix("cp3").split(".")[0]) <= 12:
        return 3
    return 2 if abi == "none" and python in {"py3", "py2.py3", "cp312"} else 0


def get(url: str, start: int, end: int) -> bytes:
    for attempt in range(40):
        try:
            request = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}"})
            with urllib.request.urlopen(request, timeout=45) as answer:
                data: bytes = answer.read()
            if len(data) == end - start + 1:
                return data
        except OSError:
            pass
        time.sleep(1 + attempt % 5)
    raise SystemExit(f"yuklanmadi: {url}")


def fetch(url: str, size: int, sha256: str) -> str:
    name = url.rsplit("/", 1)[1].replace("%2B", "+")
    target = OUT / name
    for source in (target, HAVE / name):
        if source.is_file() and hashlib.sha256(source.read_bytes()).hexdigest() == sha256:
            if source != target:
                shutil.copy(source, target)
            return name
    with ThreadPoolExecutor(8) as pool:
        spans = [(i, min(size, i + PART) - 1) for i in range(0, size, PART)]
        data = b"".join(pool.map(lambda s: get(url, *s), spans))
    if hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"xesh mos emas: {name}")
    target.write_bytes(data)
    return name


def pypi(name: str, version: str) -> dict[str, Any]:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=60) as r:
        data = json.load(r)
    return {
        "version": version,
        "wheels": [
            {"url": u["url"], "size": u["size"], "hash": f"sha256:{u['digests']['sha256']}"}
            for u in data["urls"]
            if u["filename"].endswith(".whl")
        ],
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    exported = subprocess.run(
        ["uv", "export", "--frozen", "--no-dev", "--no-emit-workspace", "--no-hashes"]
        + ["--no-header", "--no-annotate"],
        cwd=LOCAL,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout
    wanted = {}
    for line in exported.splitlines():
        found = re.match(r"([A-Za-z0-9_.-]+)==([^\s;]+)", line)
        if found and "win32" not in line:
            wanted[normal(found[1])] = found[2]
    lock = tomllib.loads((LOCAL / "uv.lock").read_text(encoding="utf-8"))
    locked = {(normal(p["name"]), p.get("version", "")): p for p in lock["package"]}
    by_name = {normal(p["name"]): p for p in lock["package"]}
    chosen = []
    for name, version in EXTRA.items():
        package = by_name.get(name) or pypi(name, version)
        wanted[name] = package["version"]
        locked[name, package["version"]] = package
    for name, version in sorted(wanted.items()):
        wheels = locked[name, version].get("wheels", [])
        ranked = sorted((fits(w["url"].rsplit("/", 1)[1]), w["url"], w) for w in wheels)
        if not ranked or ranked[-1][0] == 0:
            raise SystemExit(f"{name}=={version}: Linux uchun fayl yo'q")
        chosen.append(ranked[-1][2])
    with ThreadPoolExecutor(6) as pool:
        names = list(
            pool.map(
                lambda w: fetch(w["url"], w["size"], w["hash"].removeprefix("sha256:")), chosen
            )
        )
    for old in OUT.glob("*.whl"):
        if old.name not in names:
            old.unlink()
    text = "".join(f"{n}=={v}\n" for n, v in sorted(wanted.items()))
    (OUT / "requirements.txt").write_bytes(text.encode())
    print(f"{len(names)} ta kutubxona tayyor")


main()
