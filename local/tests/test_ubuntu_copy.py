"""Ubuntulinux/dastur is a copy of the local program: refresh it with ubuntu/yigish.py."""

from __future__ import annotations

from pathlib import Path

import pytest

LOCAL = Path(__file__).resolve().parent.parent
COPY = LOCAL.parent / "Ubuntulinux" / "dastur"
PARTS = ["yoriqnoma_local", "projects", "runs", "settings_app", "evaluation", "templates", "static"]
PARTS += [f"packages/{name}/src" for name in ("schemas", "scanner", "core")]
SKIP = {"__pycache__", "tests", ".mypy_cache", ".ruff_cache"}


def files(root: Path) -> dict[str, bytes]:
    out = {}
    for path in root.rglob("*"):
        parts = path.relative_to(root).parts
        if path.is_file() and not SKIP & set(parts) and path.suffix != ".pyc":
            out["/".join(parts)] = path.read_bytes().replace(b"\r\n", b"\n")
    return out


@pytest.mark.skipif(not COPY.is_dir(), reason="Ubuntulinux folder is not here")
@pytest.mark.parametrize("part", PARTS)
def test_ubuntu_folder_has_the_current_code(part: str) -> None:
    ours, theirs = files(LOCAL / part), files(COPY / part)
    changed = sorted({n for n in ours | theirs if ours.get(n) != theirs.get(n)})
    assert not changed, f"run: python local/ubuntu/yigish.py ({part}: {changed[:5]})"


@pytest.mark.skipif(not COPY.is_dir(), reason="Ubuntulinux folder is not here")
@pytest.mark.parametrize("name", ["yuklash.sh", "start.sh", "OQING.txt"])
def test_ubuntu_scripts_are_current_and_have_unix_line_ends(name: str) -> None:
    script = (COPY.parent / name).read_bytes()
    assert script.replace(b"\r\n", b"\n") == (LOCAL / "ubuntu" / name).read_bytes().replace(
        b"\r\n", b"\n"
    )
