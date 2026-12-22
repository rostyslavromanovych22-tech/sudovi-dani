#!/usr/bin/env python3
"""
Адреси файлів рішень у відкритих даних ЄДРСР: номер документа -> https://od.reyestr.court.gov.ua/files/<NN>/<hash>.rtf

Навіщо: сторінка reyestr.court.gov.ua/Review/<id> з грудня 2026 на частину запитів показує перевірку,
а файли з набору відкритих даних (поле doc_url) призначені для повторного використання й віддаються без неї.

Номери документів ідуть майже підряд, тож файл — масив записів по 17 байтів (1 байт теки + 16 байтів хешу)
на 2000 номерів: u/<id // 2000>.bin, запис № id % 2000; нулі — тексту немає.
Старі файли не змінюються, тому в гілці urls щодня додається лише нове.

Запуск: python3 split_urls.py <out_dir> <archive.zip> [<archive.zip> ...]
"""
import csv
import datetime
import io
import json
import os
import re
import sys
import zipfile

csv.field_size_limit(10_000_000)
BLOCK = 2000
REC = 17
URL_RE = re.compile(r"/files/(\d{1,3})/([0-9a-f]{32})\.rtf$", re.I)


def main():
    out, archives = sys.argv[1], sys.argv[2:]
    blocks: dict[int, bytearray] = {}
    n = odd = 0
    for path in archives:
        with zipfile.ZipFile(path) as z:
            name = next(x for x in z.namelist() if os.path.basename(x) == "documents.csv")
            with z.open(name) as raw:
                rd = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""), delimiter="\t", quotechar='"')
                header = next(rd)
                i_id, i_url = header.index("doc_id"), header.index("doc_url")
                for row in rd:
                    if len(row) <= i_url or not row[i_url]:
                        continue
                    m = URL_RE.search(row[i_url])
                    if not m or int(m[1]) > 255 or not row[i_id].isdigit():
                        odd += 1
                        continue
                    b, k = divmod(int(row[i_id]), BLOCK)
                    a = blocks.get(b)
                    if a is None:
                        a = blocks[b] = bytearray(BLOCK * REC)
                    a[k * REC : (k + 1) * REC] = bytes([int(m[1])]) + bytes.fromhex(m[2])
                    n += 1

    if n < 100_000:
        print(f"ERROR: too few urls ({n}, odd {odd}), not publishing")
        sys.exit(1)

    d = os.path.join(out, "u")
    os.makedirs(d, exist_ok=True)
    changed = 0
    for b, a in blocks.items():
        path = os.path.join(d, f"{b}.bin")
        old = b""
        if os.path.exists(path):
            with open(path, "rb") as fh:
                old = fh.read()
        if len(old) == len(a):
            # на межі років блок містить документи з різних архівів: наявні адреси не втрачаємо
            for k in range(0, len(a), REC):
                if not any(a[k : k + REC]):
                    a[k : k + REC] = old[k : k + REC]
            if a == old:
                continue
        changed += 1
        with open(path, "wb") as fh:
            fh.write(a)
    with open(os.path.join(out, "meta.json"), "w") as fh:
        json.dump({"generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "urls": n}, fh)
    print(f"changed {changed}", end=" ")
    print(f"urls {n} odd {odd} files {len(blocks)} total {len(blocks) * BLOCK * REC // 1048576}MB")


if __name__ == "__main__":
    main()
