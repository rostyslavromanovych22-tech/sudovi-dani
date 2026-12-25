#!/usr/bin/env python3
"""
Найцитованіші постанови Верховного Суду за роки, яких немає в пошуку практики.

З архівів ЄДРСР відбирає лише ті постанови й рішення ВС, на які посилаються щонайменше N рішень із бази посилань
(raw/ гілки practice-cites, split_cites.py), і пише їхні картки в невеликий архів того самого вигляду. Далі його читає split_practice.py.

Запуск: python3 split_practice_top.py <practice-cites> <out.zip> <edrsr.zip>... [--least 3]
"""
import argparse
import collections
import csv
import io
import os
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor

from split_cites import SHARDS, doc_case
from split_practice import list_docs, load

HEAD = ["doc_id", "adjudication_date", "court_code", "category_code", "cause_num", "judge", "doc_url", "judgment_code"]


def docs_of(path):
    return [(f"{doc_case(r[4])}|{r[1][:10].replace('-', '')}", r) for r in list_docs(path)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cites")
    ap.add_argument("out")
    ap.add_argument("zips", nargs="+")
    ap.add_argument("--least", type=int, default=3)
    a = ap.parse_args()

    count, read = collections.Counter(), 0
    for s in range(SHARDS):
        for v in load(a.cites, f"raw/{s}.json", {}).values():
            read += 1
            count.update(v[1:])
    if read != load(a.cites, "meta.json", {}).get("docs"):
        sys.exit("ERROR: база посилань неповна")

    rows, total = {}, 0
    with ProcessPoolExecutor(min(len(a.zips), int(os.environ.get("CPU_WORKERS", 4)))) as cpu:
        for path, got in zip(a.zips, cpu.map(docs_of, a.zips)):
            good = [(p, r) for p, r in got if count[p] >= a.least]
            total += len(got)
            print(f"{os.path.basename(path)}: рішень ВС {len(got)}, відібрано {len(good)}", flush=True)
            # рішення, опубліковане із запізненням, може бути в архівах двох років
            rows.update((r[0], (p, r)) for p, r in good)
    if not rows:
        sys.exit("ERROR: нічого не відібрано")
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="\t", lineterminator="\n")
    w.writerow(HEAD)
    w.writerows(r for _, r in rows.values())
    with zipfile.ZipFile(a.out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("documents.csv", buf.getvalue())
    pairs = {p for p, _ in rows.values()}
    print(f"top {len(rows)} із {total}, постанов {len(pairs)}, посилань на них {sum(count[p] for p in pairs)}")


if __name__ == "__main__":
    main()
