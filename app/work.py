"""The heavy work, each task in a process of its own.

usage: work.py TASK ARGS...

The web server is standard library only and stays small. Anything that needs Valhalla, DuckDB,
ReportLab or openpyxl is a task here: run(task, ...) starts this file as a child process, waits,
and the memory goes back when the child exits. Results are files in the job folder.
"""
import subprocess
import sys
from pathlib import Path


def run(task, *args):
    subprocess.run([sys.executable, __file__, task, *map(str, args)], check=True, stdout=subprocess.DEVNULL)


def geocode(folder):
    """Locate every stop that has no coordinates yet."""
    from job import Job
    Job(folder).geocode()


def times(folder):
    """Drive times between the depot and every located stop, into matrix.json."""
    from job import Job
    Job(folder).build_times()


def webmap(folder, href):
    """The route map's markup, into map.html. href is where a stop's link leads, given its truck."""
    import map as maps
    from job import Job
    (Path(folder) / "map.html").write_text(maps.html(Job(folder), href))


def pdf(folder):
    """Every printout, into the job's pdf folder."""
    import pdf as printouts
    from job import Job
    printouts.write_all(Job(folder))


def convert(source, out, trucks="0"):
    """A routing spreadsheet or Streets & Trips file as a stops CSV."""
    if source.endswith(".xlsx"):
        import xlsx_to_csv
        xlsx_to_csv.main(out, source, int(trucks))
    else:
        import est_to_csv
        est_to_csv.main(out, [source])


def items(source, out):
    """What the routing spreadsheet says about the items themselves, into items.json: the unsold ones
    (its Avaliable tab, spelled as the sheet spells it) and every item's designer."""
    import json
    import openpyxl
    from xlsx_to_csv import code, text
    book = openpyxl.load_workbook(source, read_only=True, data_only=True)

    def rows(tab):
        cells = book[tab].iter_rows(values_only=True)
        head = [text(h) for h in next(cells)]
        return [dict(zip(head, r)) for r in cells if r and r[0] is not None]

    unsold = rows(next(t for t in book.sheetnames if t.lower().startswith("ava")))
    Path(out).write_text(json.dumps({
        "unsold": [{"code": code(r["Code"]), "designer": text(r["Designer"]), "inv": text(r["INV."])} for r in unsold],
        "designers": {code(r["Code"]): text(r["Designer"]) for r in rows("Sold") + unsold}}))


if __name__ == "__main__":
    {"geocode": geocode, "times": times, "map": webmap, "pdf": pdf, "convert": convert, "items": items}[sys.argv[1]](*sys.argv[2:])
