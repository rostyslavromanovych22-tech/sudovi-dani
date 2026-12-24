#!/usr/bin/env python3
"""
Маленькі файли «усе про справу» — щоб застосунок і сайт відкривали й перевіряли справи майже миттєво.

Файли s/, d/, p/ нарізано за судом і роком: у великих судах це 2–11 МБ заради кількох рядків однієї справи.
Тут ті самі рядки розкладено за номером справи на 65 536 приблизно однакових файлів (десятки КБ, стиснені — близько 10 КБ):

  <hh>/<hhhh>.json, де hhhh = fnv1a32("757/10048/24") % 65536 у hex, hh — перші два знаки
  { "757/10048/24": { "s": [засідання], "d": [документи], "p": [[номер, [учасники, опис, дата, стадія]]] } }

Ключ — номер без літери в кінці: «757/10048/24» і «757/10048/24-ц» лежать поруч. Рядки s і d — як у split.py і split_docs.py.
Хеш має збігатися з src/api.ts (caseFile).

Запуск: python3 split_cases.py <тека гілки data> <out_dir> [--consume]
  --consume — видаляти вхідні файли після читання (на сервері GitHub мало місця)
"""
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone

ROOT_RE = re.compile(r"^\s*(\d+/\d+/\d{2})")
CONSUME = "--consume" in sys.argv
PARTS = 64  # проміжні файли, щоб не тримати все в пам'яті


def fnv(key: str) -> int:
    h = 0x811C9DC5
    for b in key.encode("utf-8"):
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h % 65536


def rows(src: str, kind: str):
    """(номер, рядок) з усіх файлів s/, d/ або p/"""
    folder = os.path.join(src, kind)
    for fn in os.listdir(folder):
        if not fn.endswith(".json") or fn == "index.json":
            continue
        with open(os.path.join(folder, fn), encoding="utf-8") as fh:
            data = json.load(fh)
        if CONSUME:
            os.remove(os.path.join(folder, fn))
        if kind == "p":
            for number, value in data.items():
                yield number, [number, value]
        else:
            for row in data:
                yield row[1], row


def main():
    src, out = sys.argv[1], sys.argv[2]
    tmp = os.path.join(out, "_tmp")
    os.makedirs(tmp, exist_ok=True)
    count = {"s": 0, "d": 0, "p": 0}
    parts = [open(os.path.join(tmp, str(i)), "w", encoding="utf-8") for i in range(PARTS)]
    for kind in count:
        for number, row in rows(src, kind):
            count[kind] += 1  # рахуємо все прочитане: рядки з нестандартним номером не мають зупиняти публікацію
            m = ROOT_RE.match(number)
            if not m:
                continue
            h = fnv(m.group(1))
            parts[h * PARTS // 65536].write(f"{h:04x}{kind}{m.group(1)}\t{json.dumps(row, ensure_ascii=False, separators=(',', ':'))}\n")
    for f in parts:
        f.close()

    with open(os.path.join(src, "meta.json"), encoding="utf-8") as fh:
        meta = json.load(fh)
    # захист від неповних даних: краще лишити попередню публікацію
    if count["s"] < meta["rows_kept"] or count["p"] < meta["parties_cases"] or count["d"] < 100_000:
        print(f"ERROR: неповні дані {count}, не публікую")
        sys.exit(1)

    files = size = biggest = 0
    for i in range(PARTS):
        path = os.path.join(tmp, str(i))
        buckets: dict[str, dict[str, dict[str, list]]] = {}
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                number, row = line[5:].rstrip("\n").split("\t", 1)
                buckets.setdefault(line[:4], {}).setdefault(number, {}).setdefault(line[4], []).append(row)
        os.remove(path)
        for h, cases in buckets.items():
            os.makedirs(os.path.join(out, h[:2]), exist_ok=True)
            text = "{" + ",".join(
                f'"{n}":{{' + ",".join(f'"{k}":[{",".join(r)}]' for k, r in by.items()) + "}" for n, by in cases.items()
            ) + "}"
            with open(os.path.join(out, h[:2], f"{h}.json"), "w", encoding="utf-8") as fh:
                fh.write(text)
            files += 1
            size += len(text)
            biggest = max(biggest, len(text))
    shutil.rmtree(tmp)
    with open(os.path.join(out, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump({**meta, "case_files": files, "cases_published": datetime.now(timezone.utc).isoformat(timespec="seconds")}, fh, ensure_ascii=False, indent=1)
    print(f"cases: {files} files, {size // 1048576}M chars, max {biggest // 1024}K chars, rows {count}")


if __name__ == "__main__":
    main()
