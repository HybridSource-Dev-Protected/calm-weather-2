#!/usr/bin/env python3
"""
scripts/carve_sqlite_rows.py — recover deleted rows from a SQLite file.

SQLite's DELETE unlinks a cell from its b-tree but leaves the record bytes in
place until the page is reused or the file is VACUUMed. This scans every page
of a database file — live cells, freeblocks and the unallocated gap alike — for
record payloads belonging to a target table, decodes them, and writes what it
finds to a separate staging database.

It never writes to the source file. Point it at a snapshot, not at a database
an application is using.

    python scripts/carve_sqlite_rows.py SNAPSHOT.db --out recovered.db \
        --table spc_reports --table nws_tornado_warnings

How it finds records: rather than attempting a parse at all ~75M byte offsets,
it anchors on the first column value, whose shape is known per table (an
ISO date for spc_reports, an api.weather.gov alert URL for
nws_tornado_warnings), then walks back over the candidate header lengths to
find a record header that agrees with itself. That turns hours into seconds.

Recovered rows are best effort:
  * A row whose page has since been reused is gone.
  * A surviving row may be an older version of one later updated, so rows are
    deduplicated on the table's natural key, keeping the newest `fetched_at`.
  * Large records spill onto overflow pages. Columns past the spill point come
    back as NULL; the row is still reported, and `--report` counts it partial.

Nothing here should be restored into production unexamined.
"""

import argparse
import os
import re
import sqlite3
import struct
import sys

# ── SQLite record primitives ────────────────────────────────────────────────


def varint(buf, off, end):
    """Decode a SQLite big-endian varint. Returns (value, bytes_consumed)."""
    val = 0
    for i in range(9):
        if off + i >= end:
            return None, 0
        byte = buf[off + i]
        if i == 8:
            return (val << 8) | byte, 9
        val = (val << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return val, i + 1
    return None, 0


_FIXED = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 8, 7: 8, 8: 0, 9: 0}


def serial_len(stype):
    if stype in _FIXED:
        return _FIXED[stype]
    if stype >= 12:
        return (stype - 12) // 2
    return None  # 10 and 11 are reserved and never appear in a real record


def decode_value(buf, off, end, stype):
    """Decode one value. Returns (value, consumed, ok). ok=False past the page."""
    n = serial_len(stype)
    if n is None:
        return None, 0, False
    if off + n > end:
        return None, 0, False          # spilled to an overflow page
    if stype == 0:
        return None, 0, True
    if stype == 8:
        return 0, 0, True
    if stype == 9:
        return 1, 0, True
    if stype <= 6:
        return int.from_bytes(buf[off:off + n], "big", signed=True), n, True
    if stype == 7:
        return struct.unpack(">d", buf[off:off + n])[0], n, True
    if stype % 2 == 0:                  # BLOB
        return bytes(buf[off:off + n]), n, True
    try:                                # TEXT
        return buf[off:off + n].decode("utf-8"), n, True
    except UnicodeDecodeError:
        return None, n, True


def parse_at(buf, rec_start, page_end, ncols):
    """Parse a record header at `rec_start`. Returns (values, partial) or None."""
    hdr_len, n = varint(buf, rec_start, page_end)
    if not n or hdr_len is None or not (3 <= hdr_len <= 80):
        return None
    p = rec_start + n
    hdr_end = rec_start + hdr_len
    if hdr_end > page_end:
        return None
    stypes = []
    while p < hdr_end:
        st, n2 = varint(buf, p, hdr_end)
        if not n2 or st is None or st in (10, 11):
            return None
        stypes.append(st)
        p += n2
    if p != hdr_end or len(stypes) != ncols:
        return None
    values, partial = [], False
    for st in stypes:
        if partial:
            values.append(None)
            continue
        v, n3, ok = decode_value(buf, p, page_end, st)
        if not ok:
            partial = True
            values.append(None)
            continue
        values.append(v)
        p += n3
    return values, partial


# ── per-table anchors and validators ────────────────────────────────────────

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

TABLES = {
    "spc_reports": {
        "ncols": 16,
        # id is INTEGER PRIMARY KEY: stored in the rowid, NULL in the record, so
        # the value area begins with report_date.
        "anchor": re.compile(rb"(?:19|20)\d{2}-[01]\d-[0-3]\d"),
        "key": lambda v: (v[1], v[3], v[4], v[2]),   # UNIQUE(report_date,lat,lon,report_time)
        "stamp": 14,                                  # fetched_at
        "drop_cols": ("id",),                         # let SQLite reassign
        "valid": lambda v: (
            isinstance(v[1], str) and DATE_RE.match(v[1])
            and isinstance(v[3], (int, float)) and 15 <= v[3] <= 72
            and isinstance(v[4], (int, float)) and -180 <= v[4] <= -50
            and (v[5] is None or (isinstance(v[5], str) and len(v[5]) <= 4))
            and (v[7] is None or (isinstance(v[7], str) and len(v[7]) <= 6))
        ),
    },
    "nws_tornado_warnings": {
        "ncols": 15,
        "anchor": re.compile(rb"https://api\.weather\.gov/alerts/"),
        "key": lambda v: (v[0],),                     # id TEXT PRIMARY KEY
        "stamp": 11,                                  # fetched_at
        "drop_cols": (),
        "valid": lambda v: (
            isinstance(v[0], str) and v[0].startswith("https://api.weather.gov/alerts/")
            and isinstance(v[1], str) and 0 < len(v[1]) <= 120
            and (v[10] is None or (isinstance(v[10], str) and DATE_RE.match(v[10])))
            and (v[7] is None or isinstance(v[7], (int, float)))
        ),
    },
}


def carve(raw, page_size, spec):
    ncols = spec["ncols"]
    found, partial_n, seen = {}, 0, 0
    for m in spec["anchor"].finditer(raw):
        value_start = m.start()
        page_no = value_start // page_size
        page_end = min(len(raw), (page_no + 1) * page_size)
        # The value area begins at the anchor, so the header ends there:
        #   rec_start + hdr_len == value_start
        for hdr_len in range(ncols + 1, 2 * ncols + 12):
            rec_start = value_start - hdr_len
            if rec_start < page_no * page_size:
                break
            first = raw[rec_start]
            if first & 0x80 or first != hdr_len:   # 1-byte varint that equals hdr_len
                continue
            got = parse_at(raw, rec_start, page_end, ncols)
            if not got:
                continue
            values, partial = got
            try:
                if not spec["valid"](values):
                    continue
            except Exception:
                continue
            seen += 1
            if partial:
                partial_n += 1
            k = spec["key"](values)
            prev = found.get(k)
            if prev is None:
                found[k] = values
            else:
                a, b = values[spec["stamp"]], prev[spec["stamp"]]
                if isinstance(a, str) and isinstance(b, str) and a > b:
                    found[k] = values
                elif prev[spec["stamp"]] is None and a is not None:
                    found[k] = values
            break
    return list(found.values()), seen, partial_n


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="database file to carve (use a snapshot)")
    ap.add_argument("--out", required=True, help="staging database for recovered rows")
    ap.add_argument("--table", action="append", required=True, choices=sorted(TABLES),
                    help="table to recover (repeatable)")
    args = ap.parse_args()

    if os.path.exists(args.out):
        sys.exit(f"refusing to overwrite {args.out}")

    src = sqlite3.connect(f"file:{args.source}?mode=ro", uri=True)
    page_size = src.execute("PRAGMA page_size").fetchone()[0]
    raw = open(args.source, "rb").read()
    out = sqlite3.connect(args.out)

    for table in args.table:
        spec = TABLES[table]
        ddl = src.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
        out.execute(ddl)
        cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
        live = src.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

        rows, seen, partial_n = carve(raw, page_size, spec)

        keep = [c for c in cols if c not in spec["drop_cols"]]
        idx = [cols.index(c) for c in keep]
        ph = ",".join("?" * len(keep))
        ins = 0
        for v in rows:
            try:
                out.execute(f"INSERT OR REPLACE INTO {table} ({','.join(keep)}) VALUES ({ph})",
                            [v[i] for i in idx])
                ins += 1
            except Exception:
                pass
        out.commit()
        datecol = "report_date" if table == "spc_reports" else "warning_date"
        lo, hi = out.execute(f"SELECT MIN({datecol}), MAX({datecol}) FROM {table}").fetchone()
        print(f"{table}: {live} live in source -> {ins} distinct rows recovered "
              f"({seen} candidates, {partial_n} truncated by overflow), {lo} .. {hi}")

    out.close()
    print(f"\nstaging database: {args.out}")
    print("Inspect it before restoring anything into production.")


if __name__ == "__main__":
    main()
