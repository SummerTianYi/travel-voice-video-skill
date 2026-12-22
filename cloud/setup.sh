#!/bin/bash
# Setup script for a Claude Code cloud environment (Ubuntu, runs once as root, then cached).
# Paste it into the environment's "Setup script". No key belongs here: see SKILL.md, 云端运行.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
HOME_DIR=/opt/travel-video
mkdir -p "$HOME_DIR"

apt-get update -qq || true
apt-get install -y -qq ffmpeg fonts-noto-cjk python3-venv
/usr/bin/python3 -m venv "$HOME_DIR/venv"
"$HOME_DIR/venv/bin/pip" install -q 'Pillow>=10.1' 'jieba>=0.42' pillow-heif fonttools

# The packaged .ttc opens on its Japanese face, so take the Simplified Chinese one out of it.
"$HOME_DIR/venv/bin/python" - "$HOME_DIR" <<'PY'
import json
import sys
from pathlib import Path

from fontTools.ttLib import TTCollection

home = Path(sys.argv[1])
source = next(Path('/usr/share/fonts').rglob('NotoSansCJK-Bold.ttc'))
face = next(f for f in TTCollection(str(source)).fonts
            if 'Noto Sans CJK SC' in (f['name'].getDebugName(1), f['name'].getDebugName(16)))
font = home / 'NotoSansCJKsc-Bold.otf'
face.save(str(font))
(home / 'config.json').write_text(json.dumps(
    {'python': str(home / 'venv/bin/python'), 'font_file': str(font), 'library': str(home / 'material_library.json')}))
PY

filters=$(ffmpeg -hide_banner -filters 2>/dev/null)
grep -q ' ass ' <<<"$filters" || { echo 'ffmpeg 缺少 libass'; exit 1; }
chmod -R a+rwX "$HOME_DIR"
echo 'travel-video environment ready'
