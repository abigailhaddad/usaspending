# Contract announcement lookup

Looks up contract numbers from DoD's daily contract announcements in USAspending and FPDS.

- Announcements: [abigailhaddad/dod-daily-contracts](https://huggingface.co/datasets/abigailhaddad/dod-daily-contracts)
- Which ones: paragraphs matching a keyword in [config.json](config.json), announced in the year ending 100 days ago (DoD data is published after 90 days)
- Run: [.github/workflows/contract_lookup.yml](../.github/workflows/contract_lookup.yml), monthly
- Output: [not_found.csv](not_found.csv) and [reports/](reports/)

The output is automated and has not been reviewed. A number not being found does not say why: announcements contain
mistyped numbers, and [FAR 4.606](https://www.acquisition.gov/far/4.606) lets agencies leave some contracts out.

## Running locally

```bash
pip install -r requirements.txt
python test_offline.py      # offline
python check_controls.py    # live
python run.py
```
