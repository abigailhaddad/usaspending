"""Live check: two contracts known to be in both sources must be found by all three lookups run.py uses.

Run: python check_controls.py"""
import fpds
import usaspending

CONTROLS = ["W911QX24D0012", "W911QX26CA003"]


def main():
    records = usaspending.records(CONTROLS)
    lost = [n for n in CONTROLS
            if n not in records or n not in usaspending.keyword_hits(n) or not fpds.has_record(n)]
    if lost:
        raise SystemExit(f"lookups failed to find {lost}")
    print("all controls found")


if __name__ == "__main__":
    main()
