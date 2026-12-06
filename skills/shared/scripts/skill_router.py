#!/usr/bin/env python3
"""手动查技能候选（平时每轮消息末尾会自动附，不用手动跑）。

    python skills/shared/scripts/skill_router.py "把这篇文章做成小红书图文故事"
    python skills/shared/scripts/skill_router.py "润色一下" --json

白名单在 skills/router_whitelist.json，改那里就能改候选范围。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from easel.skill_router import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
