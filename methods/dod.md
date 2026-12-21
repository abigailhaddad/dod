This weekly email covers the Defense Department's daily contract announcements for the previous Monday-to-Sunday week.

- Data: [war.gov/News/Contracts](https://www.war.gov/News/Contracts/), copied to a [Hugging Face dataset](https://huggingface.co/datasets/abigailhaddad/dod-daily-contracts) by [the daily scraper](https://github.com/abigailhaddad/dod/blob/main/scrape.py)
- Reading each award: dollar figure, company, corrections and competition wording are found by pattern ([digest/parse.py](https://github.com/abigailhaddad/dod/blob/main/digest/parse.py), [fields.py](https://github.com/abigailhaddad/dod/blob/main/fields.py))
- Selection: largest awards, company names not in any earlier announcement, and service or agency totals far from their usual week ([digest/facts.py](https://github.com/abigailhaddad/dod/blob/main/digest/facts.py))
- Writing: code only ([digest/render.py](https://github.com/abigailhaddad/dod/blob/main/digest/render.py))
- Checks: each quote must appear word for word in its announcement and each dollar figure must be one the code computed, or nothing is drafted or sent ([digest/render.py](https://github.com/abigailhaddad/dod/blob/main/digest/render.py)); a send needs a freshly updated dataset ([digest/run.py](https://github.com/abigailhaddad/dod/blob/main/digest/run.py))
- Caveat: the dollar figure war.gov leads with may be a contract's maximum value (its ceiling) or the value of a modification, not money spent; each figure in the email says which kind it is
