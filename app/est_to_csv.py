"""Pull the pushpins out of Microsoft Streets & Trips .est files.

usage: est_to_csv.py OUT.csv FILE.est [FILE.est ...]

One row per pushpin: source file, pin symbol id (the numbered pins are the
truck routes), the pin's label (item codes), item count, and the address.
"""
import csv
import re
import sys
import tempfile
from pathlib import Path

import olefile
from access_parser import AccessParser


def pins(est_path):
    # an .est is an OLE container; its UserData stream is an Access database
    ole = olefile.OleFileIO(est_path)
    data = ole.openstream("UserData").read()
    ole.close()
    with tempfile.NamedTemporaryFile(suffix=".mdb") as tmp:
        tmp.write(data)
        tmp.flush()
        table = AccessParser(tmp.name).parse_table("UD_Main")
    for i in range(len(table["UdId"])):
        render = table["RenderData"][i]
        symbol = int.from_bytes(render, "little") if render else ""
        label = table["UdName"][i] or ""
        # address parts are separated by control bytes: street, city, state, zip
        parts = [p for p in re.split(r"[\x00-\x1f]+", table["GeocodeShort"][i] or "") if p]
        # a pin dropped on the map has no geocoded address; one may be typed in its note
        # as "street" newline "city, ST zip"
        placed = not parts
        if placed:
            lines = [p.strip() for p in re.split(r"[\x00-\x1f]+", table["NoteShort"][i] or "") if p.strip()]
            m = re.match(r"^(.*?),?\s+([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", lines[1]) if len(lines) > 1 else None
            parts = [lines[0], *m.groups()] if m else lines[:1]
        parts = (parts + [""] * 4)[:4]
        items = [t for t in re.split(r"[ ,]+", label) if re.match(r"^[A-Z]+-\d+$", t)]
        lat, lon = position(table["Grid"][i], table["Precision"][i])
        yield [symbol, label, len(items)] + parts + [f"{lat:.6f}", f"{lon:.6f}", "1" if placed else ""]


def position(grid, precision):
    """Pin (lat, lon): Grid and Precision are the two halves of a 64-bit Morton code whose
    even bits are latitude and odd bits longitude, each in units of 360 / 2**32 degrees."""
    v = ((grid & 0xFFFFFFFF) << 32) | (precision & 0xFFFFFFFF)
    x = y = 0
    for b in range(32):
        x |= ((v >> 2 * b) & 1) << b
        y |= ((v >> 2 * b + 1) & 1) << b
    return x * 360 / 2**32, y * 360 / 2**32 - 360


def main(out, files):
    n = 0
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["source", "pin_symbol", "items", "item_count", "street", "city", "state", "zip",
                    "pin_lat", "pin_lon", "placed"])
        for path in files:
            for row in pins(path):
                w.writerow([Path(path).stem] + row)
                n += 1
    print(n, "pins")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
