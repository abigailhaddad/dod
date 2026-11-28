# dod

A scraper that copies the Defense Department's daily contract announcements from war.gov, one row per award paragraph, and the weekly "DoD contract announcements" topic of the Federal Data Stories newsletter.

## Links

- Dataset: [huggingface.co/datasets/abigailhaddad/dod-daily-contracts](https://huggingface.co/datasets/abigailhaddad/dod-daily-contracts)
- Searchable table: [dod-daily-contracts.abigailhaddad.com](https://dod-daily-contracts.abigailhaddad.com)
- Newsletter topic and past editions: [data-stories.abigailhaddad.com/dod/](https://data-stories.abigailhaddad.com/dod/)
- How the email is made: [data-stories.abigailhaddad.com/dod/#how](https://data-stories.abigailhaddad.com/dod/#how)
- Sign up: [data-stories.abigailhaddad.com/#subscribe](https://data-stories.abigailhaddad.com/#subscribe)

## How it works

- Daily scrape: [.github/workflows/daily.yml](.github/workflows/daily.yml) runs [scrape.py](scrape.py). war.gov blocks plain HTTP clients, so it drives a real browser with Playwright.
- Company and place: split off each paragraph by [fields.py](fields.py), a best-effort pattern match; see the dataset card
- Website data: [build_web_data.py](build_web_data.py) builds the file behind the searchable table ([web/](web/))
- Email: [.github/workflows/weekly_email.yml](.github/workflows/weekly_email.yml) runs [digest/](digest/)
- Email wording (topic name, subject, headings, every sentence of the email and the methods page): [digest/text.yaml](digest/text.yaml)
- Operator notes: [HANDOFF.md](HANDOFF.md)

## Running locally

```bash
pip install -r requirements.txt -r requirements-digest.txt
playwright install chromium
python3 scrape.py --max-articles 5 --dry-run   # opens Chrome; skips the upload but still writes a shard and
                                               # data/seen_articles.json, so back up data/ first
python -m digest.run --mode dry-run --out out/  # builds the email, sends nothing
pytest -q tests/test_digest.py
```

## License

Code: MIT ([LICENSE](LICENSE)). The announcements are U.S. government works in the public domain.
