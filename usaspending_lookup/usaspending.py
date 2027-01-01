"""Lookups in USAspending's current data. A refusal or an unexpected answer stops the run."""
import datetime as dt
import time

import requests

URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
GROUPS = [["A", "B", "C", "D"],
          ["IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B", "IDV_B_C", "IDV_C", "IDV_D", "IDV_E"]]
BATCH = 100


def post(body):
    """One request. A server error is retried once; a refusal or any other error stops the run."""
    response = requests.post(URL, json=body, timeout=120)
    if response.status_code >= 500:
        time.sleep(20)
        response = requests.post(URL, json=body, timeout=120)
    response.raise_for_status()
    return response.json()


def search(field, values):
    """Every award (contracts and IDVs) matching the values in one filter field: 'award_ids' or 'keywords'."""
    results = []
    for codes in GROUPS:
        page, more = 1, True
        while more:
            body = {"filters": {field: values, "award_type_codes": codes,
                                "time_period": [{"start_date": "2007-10-01", "end_date": dt.date.today().isoformat()}]},
                    "fields": ["Award ID", "Recipient Name", "Start Date"], "limit": 100, "page": page, "sort": "Award ID", "order": "asc"}
            answer = post(body)
            results += answer["results"]
            more = answer["page_metadata"]["hasNext"]
            page += 1
            time.sleep(1)
    return results


def normalize(award_id):
    return award_id.upper().replace("-", "")


def records(numbers):
    """{number: (recipient, start date or "")} for each of the numbers that has an award record."""
    wanted, found = sorted(set(numbers)), {}
    known = set(wanted)
    for i in range(0, len(wanted), BATCH):
        for row in search("award_ids", wanted[i:i + BATCH]):
            number = normalize(row["Award ID"])
            if number in known:
                found[number] = (row["Recipient Name"] or "", row["Start Date"] or "")
    return found


def keyword_hits(number):
    """Award IDs of any record that mentions the number anywhere the keyword search looks."""
    return sorted({normalize(row["Award ID"]) for row in search("keywords", [number])})
