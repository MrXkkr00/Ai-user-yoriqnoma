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
  "628c018404a4206493efd38e46251c154ede5141b8b8dc85c659b3b027c47379 1543547172 ollama/ollama-linux-amd64.tar.zst https://github.com/ollama/ollama/releases/download/v0.40.15/ollama-linux-amd64.tar.zst"
  "491f38afe0eb215a819c085110255fcebd6c68b4cc8e0f29168324ef3f913e32 461766752 model/blobs/sha256-491f38afe0eb215a819c085110255fcebd6c68b4cc8e0f29168324ef3f913e32 https://registry.ollama.ai/v2/library/gemma4/blobs/sha256:491f38afe0eb215a819c085110255fcebd6c68b4cc8e0f29168324ef3f913e32"
  "7e78b02d928be76d0db72d23ba011aeae7fcdd9488358fd83741a8fd10b8556d 1194828128 model/blobs/sha256-7e78b02d928be76d0db72d23ba011aeae7fcdd9488358fd83741a8fd10b8556d https://registry.ollama.ai/v2/library/gemma4/blobs/sha256:7e78b02d928be76d0db72d23ba011aeae7fcdd9488358fd83741a8fd10b8556d"
  "a8bdd07a49b895083bb1420bb895ad9ab3e3b8f7d5cc42c7582ca0fa765eede2 17074419072 model/blobs/sha256-a8bdd07a49b895083bb1420bb895ad9ab3e3b8f7d5cc42c7582ca0fa765eede2 https://registry.ollama.ai/v2/library/gemma4/blobs/sha256:a8bdd07a49b895083bb1420bb895ad9ab3e3b8f7d5cc42c7582ca0fa765eede2"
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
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
