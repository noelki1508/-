#!/usr/bin/env python3.13
"""
카드섹션(여러 장) 생성기 — make_card.py 스타일 그대로

사용법:
  python3.13 make_carousel.py spec.json 출력폴더
spec.json 예:
  [
    {"headline": "부업 소득,|원하는데 왜 안 움직일까?", "body": "생각은 매일 하는데|*시작은 늘 내일이다.*"},
    {"headline": "...", "body": "..."}
  ]
  - 각 장에 "source"를 넣으면 하단 글씨를 바꿈 (기본 "린치핀 블랙스톤")
결과: 출력폴더/card_1.png ... card_N.png
"""
import json
import sys
from pathlib import Path

from make_card import make_card


def make_carousel(spec_path: str, out_dir: str) -> list[str]:
    cards = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, c in enumerate(cards, 1):
        p = out / f"card_{i}.png"
        make_card(c["headline"], c.get("body", ""), str(p), c.get("source", "린치핀 블랙스톤"))
        paths.append(str(p))
    return paths


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    for p in make_carousel(sys.argv[1], sys.argv[2]):
        print(p)
