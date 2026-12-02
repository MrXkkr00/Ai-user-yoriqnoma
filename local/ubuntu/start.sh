#!/usr/bin/env bash
# START: dasturni ishga tushiradi (avval bir marta yuklash.sh ishlagan bo'lishi kerak).
# To'xtatish: shu oynada Ctrl+C.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${YORIQNOMA_LOCAL_PORT:-8765}"
URL="http://127.0.0.1:$PORT/"

pause() { if [ -t 0 ] && [ -z "${YORIQNOMA_JIM:-}" ]; then read -r -p "Yopish uchun Enter bosing... " _ || true; fi; }

if [ ! -f "$HERE/muhit/tayyor" ]; then
  echo "Avval yuklash.sh ni ishga tushiring (bir marta)."
  pause
  exit 1
fi
# shellcheck source=/dev/null
. "$HERE/dastur/ubuntu/muhit.sh"
mkdir -p "$YORIQNOMA_VAR_DIR"

port_open() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

if port_open "$PORT"; then
  echo "$PORT-port band: dastur allaqachon ishlayapti bo'lishi mumkin. Brauzerda oching: $URL"
  pause
  exit 0
fi

# Hammasi birga to'xtaydi: Ollama, dastur va uning ishchisi
PIDS=()
stop() {
  trap - EXIT INT TERM HUP
  echo
  echo "To'xtatilmoqda..."
  for pid in "${PIDS[@]}"; do kill -TERM "$pid" 2>/dev/null; done
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    alive=0
    for pid in "${PIDS[@]}"; do kill -0 "$pid" 2>/dev/null && alive=1; done
    [ "$alive" = 0 ] && break
    sleep 1
  done
  for pid in "${PIDS[@]}"; do kill -KILL "$pid" 2>/dev/null; done
  exit 0
}
trap stop EXIT INT TERM HUP

# Model shu papkadan o'qiladi; tizimda boshqa Ollama bo'lsa ham xalaqit bermaydi (port boshqa)
if port_open 11500; then
  echo "Ollama allaqachon ishlayapti."
else
  echo "Ollama ishga tushmoqda..."
  OLLAMA_HOST=127.0.0.1:11500 OLLAMA_MODELS="$HERE/packets/model" OLLAMA_NOPRUNE=1 \
    OLLAMA_NO_CLOUD=1 HOME="$YORIQNOMA_VAR_DIR" LD_LIBRARY_PATH="" \
    "$HERE/muhit/ollama/bin/ollama" serve >"$YORIQNOMA_VAR_DIR/ollama.log" 2>&1 &
  PIDS+=($!)
  for _ in $(seq 1 60); do port_open 11500 && break; sleep 1; done
  port_open 11500 || echo "Diqqat: Ollama ishga tushmadi. Sababi: malumotlar/ollama.log"
fi

echo "Dastur ishga tushmoqda: $URL"
echo "To'xtatish: Ctrl+C"
export LD_LIBRARY_PATH="$YQ_LIBS:$YQ_LIBS/nss:$YQ_LIBS/pulseaudio"
cd "$HERE/dastur" || exit 1
"$YQ_PYTHON" ubuntu/ishga.py --no-browser &
APP=$!
PIDS+=("$APP")
# ekranli Ubuntu bo'lsa, brauzer o'zi ochiladi (tizim kutubxonalari bilan)
if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && command -v xdg-open >/dev/null; then
  (for _ in $(seq 1 60); do port_open "$PORT" && break; sleep 1; done
   env -u LD_LIBRARY_PATH xdg-open "$URL" >/dev/null 2>&1) &
fi
wait "$APP"
