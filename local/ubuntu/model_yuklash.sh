#!/usr/bin/env bash
# OLLAMA VA MODELNI YUKLASH: Ollama dasturi va gemma4:26b modelini internetdan bitta
# packets papkasiga yuklaydi (20.3 GB).
# Bitta shu faylning o'zi yetarli. Internet kerak. Uzilib qolsa, qayta ishga tushiring:
# qolgan joyidan davom etadi.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SELF="$HERE/$(basename "${BASH_SOURCE[0]}")"
CHUNK=$((8 * 1024 * 1024))
JOBS="${YORIQNOMA_OQIM:-8}"

# sichqoncha bilan ochilgan bo'lsa, terminal oynasini o'zi ochadi
if [ ! -t 1 ] && [ -z "${YORIQNOMA_JIM:-}" ] && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  if command -v ptyxis >/dev/null; then exec ptyxis -- bash "$SELF"; fi
  if command -v gnome-terminal >/dev/null; then exec gnome-terminal -- bash "$SELF"; fi
  if command -v x-terminal-emulator >/dev/null; then exec x-terminal-emulator -e bash "$SELF"; fi
fi

finish() {
  code=$?
  if [ -t 0 ] && [ -z "${YORIQNOMA_JIM:-}" ]; then read -r -p "Yopish uchun Enter bosing... " _ || true; fi
  exit "$code"
}
trap finish EXIT
fail() { echo; echo "XATO: $1"; exit 1; }

# hammasi skript yonidagi packets papkasiga: packets/ollama va packets/model
OUT="$HERE/packets"
mkdir -p "$OUT/model/blobs" "$OUT/ollama" || fail "papka yaratib bo'lmadi: $OUT"

if command -v curl >/dev/null; then TOOL=curl
elif command -v wget >/dev/null; then TOOL=wget
else fail "curl ham, wget ham yo'q. O'rnating: sudo apt install curl"; fi

# katta fayllar: xesh, hajm, qayerga, qayerdan
BIG=(
@@BIG@@
)

echo "Ollama va gemma4:26b modeli yuklanadi: $OUT"
need=0
for row in "${BIG[@]}"; do
  read -r sha size name url <<<"$row"
  [ -f "$OUT/$name" ] || need=$((need + size))
done
free=$(($(df -Pk "$OUT" | awk 'NR==2 {print $4}') * 1024))
[ "$free" -gt "$need" ] || fail "diskda joy yetmaydi: $((need / 1000000000)) GB kerak, $((free / 1000000000)) GB bor."

# 1. kichik fayllar shu skriptning ichida
echo "[1/2] Kichik fayllar..."
sed -n '/^__KICHIK_FAYLLAR__$/,$p' "$SELF" | tail -n +2 | base64 -d | tar -xzf - -C "$OUT/model" ||
  fail "skript fayli buzilgan, uni qayta ko'chiring."

# bitta bo'lak: to'g'ri kelsa, faylning o'z joyiga yoziladi va belgilanadi
get_part() {
  url="$1" file="$2" marks="$3" i="$4" size="$5"
  from=$((i * CHUNK))
  to=$((from + CHUNK - 1))
  [ "$to" -lt "$size" ] || to=$((size - 1))
  want=$((to - from + 1))
  tmp="$marks/$i.tmp"
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    if [ "$TOOL" = curl ]; then
      curl -fsSL --connect-timeout 20 --speed-limit 1000 --speed-time 60 -r "$from-$to" -o "$tmp" "$url" 2>/dev/null
    else
      wget -q --timeout=60 --tries=1 --header="Range: bytes=$from-$to" -O "$tmp" "$url" 2>/dev/null
    fi
    if [ "$(stat -c %s "$tmp" 2>/dev/null || echo 0)" = "$want" ]; then
      dd if="$tmp" of="$file" bs=4M seek="$from" oflag=seek_bytes conv=notrunc status=none && touch "$marks/$i.ok"
      rm -f "$tmp"
      return 0
    fi
    rm -f "$tmp"
    sleep $((attempt * 2))
  done
  return 1
}
export -f get_part
export CHUNK TOOL

echo "[2/2] Katta fayllar (${#BIG[@]} ta)..."
number=0
for row in "${BIG[@]}"; do
  read -r sha size name url <<<"$row"
  number=$((number + 1))
  file="$OUT/$name"
  what="$(case "$name" in ollama/*) echo Ollama ;; *) echo model ;; esac)"
  gb="$(awk -v s="$size" 'BEGIN {printf "%.1f", s / 1e9}')"
  if [ -f "$file" ]; then
    echo "  $number-fayl, $what ($gb GB): bor"
    continue
  fi
  part="$file.yuklanmoqda"
  marks="$OUT/.bolaklar-${sha:0:12}"
  mkdir -p "$marks"
  rm -f "$marks"/*.tmp
  [ -f "$part" ] || { rm -f "$marks"/*.ok; truncate -s "$size" "$part" || fail "fayl yaratib bo'lmadi"; }
  total=$(((size + CHUNK - 1) / CHUNK))
  for ((i = 0; i < total; i++)); do [ -f "$marks/$i.ok" ] || echo "$i"; done |
    xargs -P "$JOBS" -I{} bash -c 'get_part "$@"' _ "$url" "$part" "$marks" {} "$size" &
  job=$!
  trap 'kill "$job" 2>/dev/null; pkill -P "$job" 2>/dev/null; echo; echo "To'"'"'xtatildi. Qayta ishga tushirsangiz, davom etadi."; exit 130' INT TERM
  while kill -0 "$job" 2>/dev/null; do
    done_parts=$(find "$marks" -name '*.ok' | wc -l)
    printf '\r  %s-fayl, %s (%s GB): %3d%%  ' "$number" "$what" "$gb" $((done_parts * 100 / total))
    sleep 2
  done
  wait "$job"
  trap - INT TERM
  done_parts=$(find "$marks" -name '*.ok' | wc -l)
  printf '\r  %s-fayl, %s (%s GB): %3d%%  ' "$number" "$what" "$gb" $((done_parts * 100 / total))
  [ "$done_parts" = "$total" ] || fail "internet uzildi. Shu faylni qayta ishga tushiring: davom etadi."
  printf 'tekshirilmoqda... '
  if [ "$(sha256sum "$part" | cut -d' ' -f1)" != "$sha" ]; then
    rm -rf "$marks" "$part"
    fail "fayl buzilib keldi va o'chirildi. Qayta ishga tushiring."
  fi
  mv "$part" "$file"
  rm -rf "$marks"
  echo "tayyor"
done

echo
echo "TAYYOR. Ollama va model shu papkada: $OUT"
if [ -f "$HERE/yuklash.sh" ]; then
  echo "Endi yuklash.sh ni ishga tushiring."
else
  echo "Ichidagi model va ollama papkalarini Ubuntulinux/packets ichiga ko'chiring."
fi
exit 0
__KICHIK_FAYLLAR__
@@SMALL@@
