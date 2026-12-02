#!/usr/bin/env bash
# YUKLASH: birinchi safar bir marta ishga tushiriladi.
# Hammasi shu papkadagi packets/ dan o'rnatiladi: internet ham, sudo ham kerak emas.
# Tizimga hech narsa yozilmaydi: o'rnatilgan narsalar muhit/ papkasida turadi.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
P="$HERE/packets"
M="$HERE/muhit"

# xato bo'lsa, oyna darrov yopilib ketmasin (faylga ikki marta bosilganda)
finish() {
  code=$?
  if [ "$code" -ne 0 ]; then
    echo
    echo "XATO: o'rnatish tugamadi. Yuqoridagi xabarni o'qing."
  fi
  if [ -t 0 ] && [ -z "${YORIQNOMA_JIM:-}" ]; then read -r -p "Yopish uchun Enter bosing... " _ || true; fi
  exit "$code"
}
trap finish EXIT

fail() { echo "XATO: $1"; exit 1; }

[ "$(uname -s)" = "Linux" ] && [ "$(uname -m)" = "x86_64" ] || fail "Bu papka 64-bitli Ubuntu (x86_64) uchun."
GLIBC="$(getconf GNU_LIBC_VERSION | awk '{print $2}')"
[ "$(printf '2.35\n%s\n' "$GLIBC" | sort -V | head -1)" = "2.35" ] || fail "Ubuntu 22.04 yoki yangirog'i kerak."
for d in python wheels chromium libs ollama model; do
  if { [ "$d" = model ] && [ -z "$(ls -A "$P/model/blobs" 2>/dev/null)" ]; } ||
    { [ "$d" = ollama ] && [ ! -f "$P/ollama/ollama-linux-amd64.tar.zst" ]; }; then
    fail "packets/$d yo'q. Internet bo'lsa, avval yuklang: bash model_yuklash.sh"
  fi
  [ -n "$(ls -A "$P/$d" 2>/dev/null)" ] || fail "packets/$d bo'sh. Papka to'liq ko'chirilmagan, qayta ko'chiring."
done
FREE="$(df -Pk "$HERE" | awk 'NR==2 {print int($4/1048576)}')"
[ -d "$M" ] || [ "$FREE" -ge 12 ] || fail "Diskda kamida 12 GB bo'sh joy kerak (hozir $FREE GB)."

echo "[1/6] Fayllar butunligi tekshirilmoqda (bir necha daqiqa)..."
(cd "$P" && sha256sum --quiet -c SHA256SUMS) || fail "packets ichidagi fayl buzilgan. Papkani qayta ko'chiring."

# yarim qolgan o'rnatish yangisiga xalaqit bermasin
rm -rf "$M.yangi"
mkdir -p "$M.yangi"

echo "[2/6] Python o'rnatilmoqda..."
tar -xzf "$P"/python/*.tar.gz -C "$M.yangi"
PY="$M.yangi/python/bin/python3"

echo "[3/6] Kutubxonalar o'rnatilmoqda..."
"$PY" -m pip install --quiet --no-index --no-warn-script-location --disable-pip-version-check \
  --root-user-action=ignore --find-links "$P/wheels" -r "$P/wheels/requirements.txt"

echo "[4/6] Brauzer va tizim kutubxonalari o'rnatilmoqda..."
mkdir -p "$M.yangi/chromium" "$M.yangi/libs"
"$PY" - "$P/chromium" "$M.yangi/chromium" <<'PYEOF'
import sys, tarfile
from pathlib import Path
src, out = Path(sys.argv[1]), Path(sys.argv[2])
for archive in sorted(src.glob("*.tar.gz")):
    with tarfile.open(archive) as tar:
        tar.extractall(out, filter="tar")
PYEOF
for deb in "$P"/libs/*.deb; do dpkg-deb -x "$deb" "$M.yangi/libs"; done
# ba'zi paketlar /lib ga yozadi: hammasi bitta joyda bo'lsin
if [ -d "$M.yangi/libs/lib" ]; then cp -a "$M.yangi/libs/lib/." "$M.yangi/libs/usr/lib/"; fi

echo "[5/6] Ollama o'rnatilmoqda..."
"$PY" - "$P/ollama/ollama-linux-amd64.tar.zst" "$M.yangi/ollama" <<'PYEOF'
import sys, tarfile
import zstandard
with open(sys.argv[1], "rb") as raw:
    with zstandard.ZstdDecompressor().stream_reader(raw) as stream:
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            tar.extractall(sys.argv[2], filter="tar")
PYEOF

rm -rf "$M"
mv "$M.yangi" "$M"
chmod +x "$HERE/start.sh" "$HERE/yuklash.sh" 2>/dev/null || true

echo "[6/6] O'rnatilganlar tekshirilmoqda..."
# shellcheck source=/dev/null
. "$HERE/dastur/ubuntu/muhit.sh"
"$YQ_PYTHON" "$HERE/dastur/ubuntu/tekshir.py"

touch "$M/tayyor"
echo
echo "TAYYOR. Endi start.sh ni ishga tushiring."
