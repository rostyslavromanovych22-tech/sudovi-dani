#!/usr/bin/env python3
"""
Минулі редакції законів за статтями: як стаття звучала на потрібну дату.

Джерело — ті самі відкриті дані Ради: data.rada.gov.ua/laws/show/<номер>/ed<РРРРММДД>.htm віддає редакцію, чинну на цю дату. Ідемо назад:
від сьогоднішньої — до попередньої, поки не дійдемо до першої. Минулі редакції не змінюються, тож завантажуємо кожну лише раз.
Для статті зберігаємо тільки ті редакції, де змінився її текст чи назва; примітки Ради про зміни — це не текст.

Результат (гілка laws-editions):
  eds.json              {ключ: [дати редакцій від найстаршої]}
  <ключ>/n.json         {стаття: [[з дати, назва, № файлу, № у файлі], ...]} від найстаршої; назва null — статті в цей час не було (або виключено)
  <ключ>/<№>.json       [[абзаци], ...]

Запуск: python3 split_editions.py <папка: ключ/РРРРММДД.gz> <out> [--fetch] [--prev <попередня база>] [--only ck,cpk]
"""
import argparse
import datetime
import gzip
import os
import re
import subprocess
import sys
import time
import urllib.parse

from split_laws import LAWS, parse
from split_practice import dump, load

# від якої дати: день, коли закон почав діяти (перша редакція — дата ухвалення); нинішні процесуальні кодекси — з 15.12.2017, доти — інші тексти з іншою нумерацією
SINCE = {"vykon": 20161005, "cpk": 20171215, "gpk": 20171215, "kas": 20171215, "ck": 20040101}
CHUNK = 40
ISO = lambda n: datetime.date(n // 10000, n // 100 % 100, n % 100)


def fetch(raw, key, today, known=(), stop=float("inf")):
    """Від сьогоднішньої редакції назад: до вже відомої (known) або до початку. Перерване завантаження продовжується з найстаршої наявної"""
    nreg, folder = LAWS[key][0][0], os.path.join(raw, key)
    os.makedirs(folder, exist_ok=True)
    have, at, tmp = {int(x[:8]) for x in os.listdir(folder)}, today, os.path.join(raw, f"{key}.tmp")
    while True:
        url = f"https://data.rada.gov.ua/laws/show/{urllib.parse.quote(nreg)}/ed{at:%Y%m%d}.htm"
        for wait in (8, 30, 60, 120, 240, 0):
            code = subprocess.run(["curl", "-sL", "--compressed", "-m", "120", "-A", "OpenData", "-o", tmp, "-w", "%{http_code}", url], capture_output=True, text=True).stdout
            if code == "200":
                with open(tmp, "rb") as f:
                    page = f.read()
                # перевантажений сервер буває віддає сторінку без тексту або обірвану — це теж відмова
                if page.rstrip().endswith(b"</html>") and page.count("Стаття".encode()) > 60:
                    break
            if code == "404":
                break
            if time.time() + wait > stop:
                return False  # час вийшов: решта — наступного разу
            time.sleep(wait)
        else:
            return False
        page = page if code == "200" else b""
        text = page.decode("utf-8", "ignore")
        m = re.search(r"Редакція станом на (\d\d)\.(\d\d)\.(\d{4})", text) or re.search(r'name="Dates" content="(\d\d)\.(\d\d)\.(\d{4})', text)
        if b"id=article" not in page or not m:
            return not known  # старішої немає; а якщо чекали на відому — відповідь непридатна
        d = datetime.date(int(m[3]), int(m[2]), int(m[1]))
        n = int(f"{d:%Y%m%d}")
        if d > at or n in known:
            return True
        with open(os.path.join(folder, f"{n}.gz"), "wb") as f:
            f.write(gzip.compress(page))
        if n in have:
            d = ISO(min(have))
            n = min(have)
        if n <= SINCE[key]:
            return True
        at = d - datetime.timedelta(1)
        time.sleep(3)


def restore(prev, key):
    """{стаття: [(з дати, назва | None, [абзаци])]} з попередньої бази"""
    rows = load(prev, f"{key}/n.json", {})
    files = {p: load(prev, f"{key}/{p}.json", []) for p in {r[2] for v in rows.values() for r in v if r[1] is not None}}
    return {n: [(r[0], r[1], files[r[2]][r[3]] if r[1] is not None else []) for r in v] for n, v in rows.items()}


def same(x):
    """Для порівняння: без приміток, пробілів, розділових знаків і регістру. Рада подеколи перенабирає текст, не змінюючи його"""
    return re.sub(r"[^\wа-яіїєґ]", "", re.sub(r"\{[^{}]*\}", "", x).lower().replace("i", "і").replace("c", "с").replace("o", "о").replace("a", "а").replace("e", "е").replace("p", "р"))


def versions(folder, key, dates, out):
    """Доповнює {стаття: [(з дати, назва | None, [абзаци])]} новішими редакціями"""
    for d in dates:
        page = gzip.open(os.path.join(folder, f"{d}.gz")).read().decode("utf-8", "ignore")
        real = {}
        for x in parse(key, [page])["arts"]:
            if x["n"] and "off" not in x and x["n"] not in real:
                real[x["n"]] = (x["t"], [str(y) for y in x["x"]])
        if len(real) < 10:
            sys.exit(f"ERROR: {key} {d}: знайдено лише {len(real)} статей")
        d = max(d, SINCE[key])
        for n in real.keys() | out.keys():
            had = out.setdefault(n, [])
            now = real.get(n)
            # статтю виключено текстом «(статтю виключено)» або лишилася порожня
            if now and not now[1] and not now[0]:
                now = None
            if now is None:
                if had and had[-1][1] is not None:
                    had.append((d, None, []))
            elif not had or had[-1][1] is None or same(had[-1][1]) != same(now[0]) or same("".join(had[-1][2])) != same("".join(now[1])):
                had.append((d, *now))
    return {n: v for n, v in out.items() if v}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("raw")
    ap.add_argument("out")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--prev", default="", help="попередня база: завантажуємо й додаємо лише новіші редакції")
    ap.add_argument("--minutes", type=float, default=0, help="межа часу на завантаження; 0 — без межі")
    ap.add_argument("--only", default=",".join(SINCE))
    a = ap.parse_args()
    eds, before = {}, load(a.prev, "eds.json", {}) if a.prev else {}
    keys, stop = a.only.split(","), float("inf")
    if a.minutes:
        stop = time.time() + a.minutes * 60
        first = datetime.date.today().toordinal() % len(keys)  # щодня починаємо з іншого закону, щоб час не забирав той самий
        keys = keys[first:] + keys[:first]
    for key in keys:
        known, folder = before.get(key, []), os.path.join(a.raw, key)
        ok = not a.fetch or fetch(a.raw, key, datetime.date.today(), known, stop)
        if not ok and not known:
            sys.exit(f"ERROR: {key}: Рада не віддала редакцій, а попередньої бази немає")
        dates = sorted(int(x[:8]) for x in os.listdir(folder)) if ok and os.path.isdir(folder) else []
        if not ok:
            print(f"УВАГА: {key}: не завантажилося, лишається попередня база")
        if known:
            dates, had = [d for d in dates if d > known[-1]], restore(a.prev, key)
        else:
            dates, had = [d for d in dates if d <= SINCE[key]][-1:] + [d for d in dates if d > SINCE[key]], {}
        arts, texts, index = versions(folder, key, dates, had), [], {}
        for n in sorted(arts, key=lambda n: [int(x) for x in n.split("-")]):
            rows = []
            for d, t, x in arts[n]:
                rows.append([d, t, len(texts) // CHUNK, len(texts) % CHUNK] if t is not None else [d, None, 0, 0])
                if t is not None:
                    texts.append(x)
            index[n] = rows
        dump(os.path.join(a.out, key, "n.json"), index)
        for p in range(0, len(texts), CHUNK):
            dump(os.path.join(a.out, key, f"{p // CHUNK}.json"), texts[p : p + CHUNK])
        eds[key] = dates = known + [max(d, SINCE[key]) for d in dates]
        print(f"{key}: редакцій {len(dates)} з {dates[0]}, статей {len(index)}, змінювалися {sum(len(x) > 1 for x in index.values())}, текстів {len(texts)}", flush=True)
    dump(os.path.join(a.out, "eds.json"), {k: eds[k] for k in SINCE if k in eds})


if __name__ == "__main__":
    main()
