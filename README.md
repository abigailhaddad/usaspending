# usaspending

A pipeline that mirrors USAspending's Award Data Archive (prime contract and financial assistance bulk files) as typed Parquet on Hugging Face, and the monthly "USAspending awards" topic of the Federal Data Stories newsletter.

## Links

- Dataset: [huggingface.co/datasets/abigailhaddad/usaspending-bulk-awards](https://huggingface.co/datasets/abigailhaddad/usaspending-bulk-awards); its card has the sizes, years and columns
- Source: [USAspending Award Data Archive](https://www.usaspending.gov/download_center/award_data_archive)
- Newsletter topic and past editions: [data-stories.abigailhaddad.com/usaspending/](https://data-stories.abigailhaddad.com/usaspending/)
- How the email is made: [data-stories.abigailhaddad.com/usaspending/#how](https://data-stories.abigailhaddad.com/usaspending/#how)
- Sign up: [data-stories.abigailhaddad.com/#subscribe](https://data-stories.abigailhaddad.com/#subscribe)
- Query example: [demo.ipynb](demo.ipynb). For remote queries use the `serve/` files, one per product and fiscal year, not the per-agency raw tree; [compact_serve.py](usaspending_archive/compact_serve.py) explains why.

## How it works

- Refresh: [.github/workflows/refresh.yml](.github/workflows/refresh.yml) runs [usaspending_archive/backfill.py](usaspending_archive/backfill.py), which takes the file list from the USAspending API and converts and uploads files with a newer datestamp ([metadata/manifest.json](metadata/manifest.json))
- Serve layer: [.github/workflows/rebuild.yml](.github/workflows/rebuild.yml) runs [usaspending_archive/compact_serve.py](usaspending_archive/compact_serve.py)
- Reference tables: [.github/workflows/refresh_reference.yml](.github/workflows/refresh_reference.yml) runs [usaspending_archive/reference_data.py](usaspending_archive/reference_data.py)
- Dataset card: [usaspending_archive/dataset_card.py](usaspending_archive/dataset_card.py)
- Email: [.github/workflows/usaspending_digest.yml](.github/workflows/usaspending_digest.yml) runs [usaspending_digest/](usaspending_digest/); repeated rows it finds are listed in [reports/duplicates/](reports/duplicates/)
- Email wording (topic name, subject, every sentence of the email, the methods page and the duplicates report): [usaspending_digest/text.yaml](usaspending_digest/text.yaml)
- Award check: [.github/workflows/missing_awards.yml](.github/workflows/missing_awards.yml) runs [usaspending_missing/](usaspending_missing/) monthly, comparing large contract award notices on SAM.gov and earlier copies of the archive with what USAspending has now. The result is a run artifact
- Announcement lookup: [.github/workflows/contract_lookup.yml](.github/workflows/contract_lookup.yml) runs [usaspending_lookup/](usaspending_lookup/) monthly, looking up contract numbers from DoD's daily announcements in USAspending and FPDS
- Tests: [.github/workflows/test.yml](.github/workflows/test.yml)

Not included: subawards and account-level data (Files A, B and C), which the static archive doesn't publish.

## Running locally

```bash
pip install -r requirements-dev.txt
python -m pytest tests/ -q                                              # offline, no token needed
PYTHONPATH=. python -m usaspending_digest.run --mode dry-run --out out/  # sends nothing; builds the email only for a new
                                                                        # release, or add --release YYYYMMDD
```

## License

Code: MIT ([LICENSE](LICENSE)). The data are U.S. government works in the public domain.
