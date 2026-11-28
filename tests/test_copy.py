"""Every word a reader sees from digest/ lives in digest/text.yaml: none of it is typed into the code too, and every
text key is used. The topic name (the Buttondown tag) appears in the yaml only.

Single-word values (weekday and month names, "ceiling", "award") are skipped in the code check: they also occur in
the code as words it matches on."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from digest.text import TEXT, YAML  # noqa: E402

CODE = {p: p.read_text(encoding="utf-8") for p in (ROOT / "digest").rglob("*.py")}


def _values(v):
    if isinstance(v, list):
        for x in v:
            yield from _values(x)
    else:
        yield v


def test_no_text_typed_into_code():
    for v in [*_values(list(TEXT.values())), YAML["topic"], YAML["repo_url"]]:
        if " " not in v.strip():
            continue
        for line in v.splitlines():
            head = line.strip()[:40]
            if not head:
                continue
            for p, text in CODE.items():
                assert head not in text, f"{p.name} repeats text.yaml: {head!r}"


def test_every_text_key_is_used():
    code = "\n".join(CODE.values())
    for k in TEXT:
        assert re.search(rf"""\bt\(["']{k}["']|TEXT\[["']{k}["']\]""", code), k
