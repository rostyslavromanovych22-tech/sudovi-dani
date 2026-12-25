#!/usr/bin/env python3
"""
Хто на кого посилається в практиці Верховного Суду.

Посилання в тексті — це номер справи й дата поруч: «від 28.01.2021 у справі № 380/1116/20». Враховуємо лише пари,
для яких у базі є постанова з цим номером і цією датою, тому дати рішень нижчих судів чи номери договорів відпадають самі.
Те саме рішення реєстр часто публікує двічі: коротку «вступну та резолютивну частини» й повний текст. Посилання належить повному
тексту, а кілька копій рішення, яке посилається, рахуємо один раз.

Вхід — готові бази практики (split_practice.py): docs.json, meta.json, m/ кожного року.
Результат (гілка practice-cites):
  meta.json        {docs, edges, cited, shards, generated}
  n/<база>.json    скільки рішень ВС посилаються на документ: масив за внутрішнім номером у базі
  r/<id % 512>.json  {id постанови: [id рішень, що на неї посилаються, найновіші спершу]}
  raw/<id % 512>.json  {id: [довжина тексту, "номер|РРРРММДД", ...]} — усі знайдені пари, щоб не читати тексти вдруге

Запуск: python3 split_cites.py <prev_dir> <out_dir> <назва=папка бази>... [--minutes 300] [--texts <папка .rtf.gz>]
"""
import argparse
import collections
import datetime
import json
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

from split_practice import dump, fetch, load, rtf_text

SHARDS = 512
FILES = "https://od.reyestr.court.gov.ua/files/%s.rtf"
MONTHS = "січня лютого березня квітня травня червня липня серпня вересня жовтня листопада грудня".split()
DATE = re.compile(r"(?<![\d.])(\d{1,2})(?:\.(\d{2})\.|\s+(" + "|".join(MONTHS) + r")\s+)(20\d{2})(?!\d)", re.I)
CASE = re.compile(r"(?<![\d/.-])((?:\d{1,2}[а-яіїє]?-)?(?:[а-яіїє]{1,2}-)?\d{1,6}[а-яіїє]?(?:/\d{1,6})+)(?![\d/])", re.I)
SINCE = "20171215"  # початок роботи нинішнього Верховного Суду
BEFORE, AFTER = 300, 60  # номер буває за датою через кілька справ і назву палати; дата після номера — лише через «від»


def case_key(n: str) -> str:
    """Номер без пробілів і літери наприкінці: 465/1217/16-ц і 465/1217/16 — одна справа"""
    return re.sub(r"(?<=\d)-?[а-яіїєґa-z]{1,3}$", "", re.sub(r"\s+", "", n.lower()))


def doc_case(n: str) -> str:
    """Номер справи документа. У банкрутстві він подвійний, «907/416/18(910/6341/19)»: сам спір — у дужках"""
    inner = CASE.findall(n)
    return case_key(inner[-1] if inner else n)


def refs(text: str, own: str) -> list[str]:
    """Пари «номер|дата» з тексту, крім власної справи"""
    t = re.sub(r"\s+", " ", text)
    dates = [(m.start(), m.end(), "%s%02d%02d" % (m[4], int(m[2]) if m[2] else MONTHS.index(m[3].lower()) + 1, int(m[1]))) for m in DATE.finditer(t)]
    own, out, k = {case_key(x) for x in CASE.findall(own)}, {}, 0
    for m in CASE.finditer(t):
        c = case_key(m[1])
        if c in own:
            continue
        while k < len(dates) and dates[k][1] <= m.start():
            k += 1
        if k and dates[k - 1][2] >= SINCE and m.start() - dates[k - 1][1] <= BEFORE:
            out[f"{c}|{dates[k - 1][2]}"] = 1
        if k < len(dates) and dates[k][2] >= SINCE and dates[k][0] - m.end() <= AFTER and re.fullmatch(r"[^,;]*\sвід\s*", t[m.end() : dates[k][0]]):
            out[f"{c}|{dates[k][2]}"] = 1
    return list(out)


def read(args):
    raw, own = args
    try:
        text = rtf_text(raw)
        return [len(text), *refs(text, own)]
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prev")
    ap.add_argument("out")
    ap.add_argument("bases", nargs="+", help="назва=папка: cur=b/cur 2025=b/2025")
    ap.add_argument("--minutes", type=float, default=300, help="скільки часу читати нові тексти; решта — наступного разу")
    ap.add_argument("--texts", help="кеш текстів; разом із --cached-only — для перевірки")
    ap.add_argument("--cached-only", action="store_true")
    a = ap.parse_args()

    bases, by_id, by_key = {}, {}, collections.defaultdict(set)
    for x in a.bases:
        name, path = x.split("=", 1)
        meta, docs = load(path, "meta.json", None), load(path, "docs.json", None)
        info = [r for p in range(0, meta["n"], meta["page"]) for r in load(path, f"m/{p // meta['page']}.json", [])]
        if not meta["n"] == len(docs["id"]) == len(info):
            sys.exit(f"ERROR: база {name} неповна")
        bases[name] = docs["id"]
        for i, d, r in zip(docs["id"], docs["d"], info):
            by_id.setdefault(i, (r[0], r[3], d))
            by_key[f"{doc_case(r[0])}|{d}"].add(i)

    raw = {}
    for s in range(SHARDS):
        raw.update({int(k): v for k, v in load(a.prev, f"raw/{s}.json", {}).items()})
    had = load(a.prev, "meta.json", {}).get("docs", 0)
    if len(raw) != had:
        sys.exit(f"ERROR: попередні посилання пошкоджено: {len(raw)} != {had}")

    # спершу найновіші: навіть незавершене перше наповнення вже дає користь
    todo = sorted((i for i in by_id if i not in raw), key=lambda i: -by_id[i][2])
    cache = lambda i: os.path.join(a.texts, f"{i}.rtf.gz") if a.texts else None
    if a.cached_only:
        todo = [i for i in todo if os.path.exists(cache(i))]
    stop, bad = time.time() + a.minutes * 60, 0
    with ThreadPoolExecutor(int(os.environ.get("NET_WORKERS", 10))) as net, ProcessPoolExecutor(int(os.environ.get("CPU_WORKERS", 4))) as cpu:
        for s in range(0, len(todo), 400):
            if time.time() > stop:
                break
            part = todo[s : s + 400]
            got = [(i, x) for i, x in zip(part, net.map(lambda i: fetch(FILES % by_id[i][1], cache(i)), part)) if x]
            for (i, _), res in zip(got, cpu.map(read, [(x, by_id[i][0]) for i, x in got], chunksize=10)):
                if res is not None:
                    raw[i] = res
            miss = sum(i not in raw for i in part)
            bad += miss
            # сервер не віддає тексти: краще зупинитися, ніж опублікувати порожнє (кілька нових рішень без тексту — норма)
            if len(part) >= 100 and miss > len(part) / 2:
                print(f"ERROR: не завантажилося {miss} із {len(part)} текстів", flush=True)
                if len(raw) <= had + len(part):
                    sys.exit(1)
                break  # зроблене зберігаємо, решта — наступного разу
            if s % 8000 == 0:
                print(f"{s + len(part)}/{len(todo)} bad {bad}", flush=True)

    size = lambda i: raw[i][0] if i in raw else 0
    full = {}  # пара -> документи з повним текстом (у банкрутстві за день буває кілька різних постанов в одній справі)
    for p, ids in by_key.items():
        most = max(map(size, ids))
        full[p] = [i for i in ids if size(i) >= most * 0.3] if most else [max(ids)]
    cited = collections.defaultdict(dict)
    for i in sorted(raw, key=size):  # з копій рішення лишається найповніша
        if i not in by_id:
            continue
        own = f"{doc_case(by_id[i][0])}|{by_id[i][2]}"
        for p in raw[i][1:]:
            for j in full.get(p, ()):
                cited[j][own] = i
    date = lambda i: by_id[i][2] if i in by_id else 0
    for name, ids in bases.items():
        dump(os.path.join(a.out, "n", f"{name}.json"), [len(cited.get(i, ())) for i in ids])
    shards, raws = collections.defaultdict(dict), collections.defaultdict(dict)
    for j in sorted(cited):
        shards[j % SHARDS][j] = sorted(cited[j].values(), key=lambda i: (-date(i), -i))
    for i in sorted(raw):
        raws[i % SHARDS][i] = raw[i]
    for s in range(SHARDS):
        dump(os.path.join(a.out, "r", f"{s}.json"), shards[s])
        dump(os.path.join(a.out, "raw", f"{s}.json"), raws[s])
    edges = sum(map(len, cited.values()))
    dump(
        os.path.join(a.out, "meta.json"),
        {"docs": len(raw), "edges": edges, "cited": len(cited), "shards": SHARDS, "generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")},
    )
    print(f"cites docs {len(raw)} (+{len(raw) - had}) bad {bad} left {len(by_id) - len(raw)} edges {edges} cited {len(cited)}")


if __name__ == "__main__":
    main()
