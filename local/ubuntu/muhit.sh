# Muhit: yuklash.sh va start.sh shu faylni o'qiydi. HERE oldindan berilgan.
# Dastur faqat shu papkadagi Python, brauzer, kutubxona va shriftlardan foydalanadi.
YQ_M="$HERE/muhit"
YQ_PYTHON="$YQ_M/python/bin/python3"
YQ_LIBS="$YQ_M/libs/usr/lib/x86_64-linux-gnu"
export PYTHONUTF8=1 PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1
export PYTHONPATH="$HERE/dastur:$HERE/dastur/packages/schemas/src:$HERE/dastur/packages/scanner/src:$HERE/dastur/packages/core/src"
export PLAYWRIGHT_BROWSERS_PATH="$YQ_M/chromium"
export PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS=1
export YORIQNOMA_VAR_DIR="$HERE/malumotlar"
export YORIQNOMA_OLLAMA_HOST="http://127.0.0.1:11500"
# Serverda proxy sozlangan bo'lsa ham, lokal manzillarga to'g'ridan-to'g'ri ulaniladi
export NO_PROXY="127.0.0.1,localhost" no_proxy="127.0.0.1,localhost"

# Shriftlar: papkadagilar va (bo'lsa) tizimdagilar
mkdir -p "$YQ_M/fontconfig"
cat > "$YQ_M/fontconfig/fonts.conf" <<XML
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>$YQ_M/libs/usr/share/fonts</dir>
  <dir>/usr/share/fonts</dir>
  <cachedir>$YQ_M/fontconfig/cache</cachedir>
  <alias><family>sans-serif</family><prefer><family>Noto Sans</family><family>DejaVu Sans</family></prefer></alias>
  <alias><family>serif</family><prefer><family>Noto Serif</family><family>DejaVu Serif</family></prefer></alias>
  <alias><family>monospace</family><prefer><family>DejaVu Sans Mono</family></prefer></alias>
  <alias><family>system-ui</family><prefer><family>Noto Sans</family></prefer></alias>
  <alias><family>Arial</family><prefer><family>Liberation Sans</family></prefer></alias>
  <alias><family>Segoe UI</family><prefer><family>Noto Sans</family></prefer></alias>
</fontconfig>
XML
export FONTCONFIG_FILE="$YQ_M/fontconfig/fonts.conf"
