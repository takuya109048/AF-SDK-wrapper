"""docs/usage.md の Python の例を疑似 AF SDK で実行し、直後の出力例と一致することを確認する。

ガイドの例が実装と食い違わないようにするための文書テスト。「# 本番環境のみ」で始まる例
（load_afsdk() を呼ぶもの）は実行しない。例は上から順に、同じ名前空間で実行する。
"""

import contextlib
import io
import re
from dataclasses import dataclass
from pathlib import Path

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "usage.md"
PRODUCTION_ONLY = "# 本番環境のみ"
_FENCE = re.compile(r"^```(\w*)\n(.*?)^```$", re.MULTILINE | re.DOTALL)


@dataclass(frozen=True)
class Block:
    language: str
    code: str


def code_blocks(text: str) -> list[Block]:
    return [Block(match[1], match[2]) for match in _FENCE.finditer(text)]


def test_code_blocks_are_parsed() -> None:
    text = "a\n```python\nprint(1)\n```\n\n```text\n1\n```\n"
    assert code_blocks(text) == [Block("python", "print(1)\n"), Block("text", "1\n")]


def test_usage_guide_examples_run_on_fake_afsdk() -> None:
    blocks = code_blocks(GUIDE.read_text(encoding="utf-8"))
    namespace: dict[str, object] = {}
    executed = 0
    for index, block in enumerate(blocks):
        if block.language != "python" or block.code.startswith(PRODUCTION_ONLY):
            continue
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exec(compile(block.code, f"{GUIDE.name}[{index}]", "exec"), namespace)
        executed += 1
        following = blocks[index + 1] if index + 1 < len(blocks) else None
        if following is not None and following.language == "text":
            assert output.getvalue() == following.code, f"block {index}"
        else:
            assert output.getvalue() == "", f"block {index} prints but has no output example"
    assert executed >= 5
