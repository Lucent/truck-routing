"""Turn the routing spreadsheet's Delivery tab into a stops CSV.

usage: xlsx_to_csv.py OUT.csv ROUTING.xlsx TRUCKS

One row per stop. Rows sharing an address, or tied together by the Deliver With column, are one stop:
the item the others ride with comes first in the label. Route # 1..TRUCKS is the drawn truck;
"Sponsor N" is S route N, numbered after the regular trucks, and marks the stop a special delivery.
"""
import csv
import re
import sys

import openpyxl


def code(value):
    """'B-01' and 'tt 104' become 'B-1' and 'TT-104', the form the .est labels use."""
    m = re.match(r"\s*([A-Za-z]+)\s*-?\s*0*(\d+)", str(value or ""))
    return f"{m.group(1).upper()}-{int(m.group(2))}" if m else str(value or "").strip()


def text(value):
    """Cells come back as floats where the sheet holds a bare number: ZIP 37708.0, phone 8655551234.0."""
    if value is None:
        return ""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value).strip()


def stops(path, trucks):
    rows = openpyxl.load_workbook(path, data_only=True)["Delivery"].iter_rows(values_only=True)
    head = [text(h) for h in next(rows)]
    rows = [dict(zip(head, r)) for r in rows if r[0] is not None]
    by_code = {code(r["Code"]): r for r in rows}

    # union the rows that travel together
    lead = {c: c for c in by_code}

    def find(c):
        while lead[c] != c:
            c = lead[c]
        return c

    seen = {}
    for c, r in by_code.items():
        address = (re.sub(r"[^a-z0-9]", "", text(r["Street Address"]).lower()), text(r["ZIP"])[:5])
        with_ = code(r["Deliver With"]) if r["Deliver With"] else None
        for other in (seen.setdefault(address, c), with_):
            if other in by_code and find(other) != find(c):
                lead[find(c)] = find(other)
    groups = {}
    for c in by_code:
        groups.setdefault(find(c), []).append(c)

    for members in groups.values():
        # the main item is the one the others name in Deliver With, else the first sold row
        named = [code(by_code[c]["Deliver With"]) for c in members if by_code[c]["Deliver With"]]
        main = next((c for c in members if c in named), members[0])
        r = by_code[main]
        route = text(r["Route #"])
        sponsor = re.match(r"sponsor\s*(\d+)", route, re.I)
        yield {"items": " ".join([main] + [c for c in members if c != main]),
               "street": text(r["Street Address"]), "city": text(r["City"]), "state": text(r["State"]),
               "zip": text(r["ZIP"])[:5], "name": text(r["Purchaser Name"]), "phone": text(r["Phone Number"]),
               "was_truck": str(trucks + int(sponsor.group(1))) if sponsor else route if route.isdigit() else "",
               "special": "1" if sponsor else ""}


def main(out, path, trucks):
    rows = list(stops(path, int(trucks)))
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(len(rows), "stops from the Delivery tab")


if __name__ == "__main__":
    main(*sys.argv[1:4])
