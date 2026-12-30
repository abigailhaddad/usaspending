# Award check: the columns of awards.csv

Each run compares large awards announced on SAM.gov, and earlier copies of the archive, with what USAspending has now. How it decides what to list is in [run.py](run.py). The columns after `source` say what else public files show about each award; each is filled by the same rule for every award.

| Column | Rule |
|---|---|
| `status` | `missing`; `in FPDS only`, often a loading gap; or `set aside`, with the likely explanation in `note`: the notice names several companies or none, the office has no awards or few of its announced ones in USAspending, or the company has another award that looks like the one meant (near number or same value, or the same office and type signed within 60 days), or the purchase was cancelled or awarded again |
| `kind` | `announced` on SAM.gov, or `removed` since an earlier copy of the archive |
| `in_fpds`, `order_in_fpds` | FPDS's public feed has the number, or an order that names it as its vehicle |
| `notices` | How many SAM.gov notices in the years read print the number anywhere. With two or more, a one-off typing mistake is unlikely |
| `modification` | The first notice with a modification number (`P0` and four digits) beside it |
| `order` | The first notice whose award field puts an order under it |
| `same_award` | Another number announced for the same purchase, company and amount. Two notices are for the same purchase if they share a solicitation number, or an office and a title |
| `cancelled` | The first later notice for the same purchase that reports something cancelled, rescinded, withdrawn or terminated. It can be about a replacement contract, so read it |
| `later_award` | The first later notice for the same purchase with a different award number. Many solicitations lead to several awards, so this alone sets nothing aside |
| `near_number` | The closest number the same company holds, at most two characters away. Offices number in sequence, so this is often just a neighbour |
| `account_rows` | Fiscal years in which the agency's account data has spending for the number that matches no award record |
| `account_checked` | Fiscal years of account data read so far; blank means none yet, not that nothing was found |
| `office_announced`, `office_missing` | The office's announced awards in this run, and how many are missing |
| `others_missing_pct` | The same share for every other office together |
| `office_p` | One-sided Fisher's exact test of the two, multiplied by the number of offices compared. Blank for an office with fewer awards than [evidence.py](evidence.py) asks for |
