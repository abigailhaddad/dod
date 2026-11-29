"""README.md stays short enough not to go out of date (topic_mail.checks.readme_problems): no model ids, no dollar
amounts, no numbers outside links and code, it links the Hugging Face dataset and the website, and every relative
link points at a file that exists."""
from pathlib import Path

from topic_mail import checks

ROOT = Path(__file__).resolve().parents[1]


def test_readme():
    assert not checks.readme_problems(ROOT / "README.md", must_link=[
        "https://huggingface.co/datasets/abigailhaddad/dod-daily-contracts",
        "https://data-stories.abigailhaddad.com/dod/",
        "https://data-stories.abigailhaddad.com/dod/#how"])
