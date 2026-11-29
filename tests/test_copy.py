"""Every word a reader sees from digest/ lives in digest/text.yaml: none of it is typed into the code too, and every
text key is used (topic_mail.checks). The topic name (the Buttondown tag) appears in the yaml only. The footer's words
are topic-mail's (its text.yaml).

The code check scans the whole source, comments included (literals=False). Single-word values (weekday and month
names, "ceiling", "award") are skipped: they also occur in the code as words it matches on."""
import sys
from pathlib import Path

from topic_mail import checks

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from digest.text import TEXT, YAML  # noqa: E402

CODE = sorted((ROOT / "digest").rglob("*.py"))


def test_no_text_typed_into_code():
    assert not checks.text_in_code_problems({**TEXT, "topic": YAML["topic"], "repo_url": YAML["repo_url"]}, CODE,
                                            literals=False)


def test_every_text_key_is_used():
    assert not checks.unused_text_keys(TEXT, CODE)
