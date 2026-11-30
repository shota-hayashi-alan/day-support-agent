"""実際のClaude APIでサンプル連絡文を抽出して表示する(手動確認用。テストからは呼ばない)。

使い方: uv run python scripts/try_extract.py samples/01_new.txt [...]
ANTHROPIC_API_KEY が必要。CLAUDE_MODEL で モデルを上書きできる。
"""
import os
import sys
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

import anthropic

from shobodan_bot.config import DEFAULT_MODEL
from shobodan_bot.extract import extract


def main() -> None:
    client = anthropic.Anthropic()
    model = os.environ.get("CLAUDE_MODEL") or DEFAULT_MODEL
    for path in sys.argv[1:]:
        text = Path(path).read_text(encoding="utf-8")
        got = extract(client, model, [(datetime.now(), text)], date.today(), [])
        print(f"=== {path}: is_notice={got.is_notice}")
        for e in got.events:
            print({k: v for k, v in asdict(e).items() if v not in (None, [], "")})


if __name__ == "__main__":
    main()
