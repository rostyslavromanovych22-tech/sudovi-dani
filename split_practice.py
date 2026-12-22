#!/usr/bin/env python3
"""
Пошук практики Верховного Суду без бази даних: статичний індекс, який сайт читає невеликими файлами.

Джерело — відкриті дані ЄДРСР: documents.csv (постанови й рішення ВС) і файли рішень od.reyestr.court.gov.ua (doc_url).
Результат (гілка practice):
  meta.json         {n, shards, page, stop:[...], generated, from, to}
  docs.json         колонки за внутрішнім номером документа: id, d (дата YYYYMMDD), c (суд, індекс у courts), k (категорія), o (результат)
  m/<i // 500>.json [[номер справи, суддя, предмет, файл, 1 — рішення], ...]
  i/<шард>.json     {слово: [дельта * 4 + частота 0..3, ...]}
Щодня дописуються лише нові документи (внутрішні номери старих не змінюються).

Правила розбору слів і статей мають збігатися з src/practice.ts (перевірка: scripts/practice-parity.py).

Гілка practice — поточний рік; practice-2025, practice-2024… — такі самі бази за минулі роки, вже без оновлень (practice-archive.yml).

Запуск: python3 split_practice.py <edrsr.zip> <prev_dir> <out_dir> [--texts <папка кешу>] [--limit 4000]
"""
import argparse
import collections
import csv
import datetime
import functools
import gzip
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor

csv.field_size_limit(10_000_000)
SHARDS = 2048
PAGE = 500
COURTS = {"9901": "Верховний Суд", "9911": "КГС ВС", "9921": "КАС ВС", "9931": "КЦС ВС", "9941": "ККС ВС", "9951": "Велика Палата ВС"}
FORMS = {"2", "3"}  # постанова, рішення
UA = "SudoviZasidannya/1.0"

# ---------- RTF -> текст ----------
RTF_RE = re.compile(r"\\([a-z]{1,32})(-?\d{1,10})?[ ]?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|[\r\n]+|([^\\{}\r\n]+)")
RTF_SKIP = set(
    "fonttbl colortbl stylesheet info pict header footer headerl headerr footerl footerr listtable listoverridetable generator "
    "themedata datastore object fldinst rsidtbl xmlnstbl latentstyles colorschememapping nonshppict shpinst".split()
)


def rtf_text(raw: bytes) -> str:
    out, stack, skip, uc, pend, buf = [], [], False, 1, 0, bytearray()

    def flush():
        if buf:
            out.append(buf.decode("cp1251", "ignore"))
            buf.clear()

    for m in RTF_RE.finditer(raw.decode("latin-1")):
        w, a, hx, sym, br, tx = m.groups()
        if br == "{":
            flush()
            stack.append((skip, uc))
            pend = 0
        elif br == "}":
            flush()
            pend = 0
            if stack:
                skip, uc = stack.pop()
        elif w:
            if w in RTF_SKIP:
                skip = True
            elif skip:
                pass
            elif w in ("par", "line", "row", "sect", "page"):
                flush()
                out.append("\n")
            elif w in ("cell", "tab"):
                flush()
                out.append(" ")
            elif w == "uc":
                uc = int(a or 1)
            elif w == "u":
                flush()
                out.append(chr(int(a or 0) % 65536))
                pend = uc
            elif w in ("emdash", "endash"):
                flush()
                out.append("–")
        elif hx:
            if pend:
                pend -= 1
            elif not skip:
                buf.append(int(hx, 16))
        elif sym:
            if sym == "*":
                skip = True
            elif not skip and sym == "~":
                flush()
                out.append(" ")
            elif not skip and sym in "\\{}":
                flush()
                out.append(sym)
        elif tx and not skip:
            flush()
            if pend:
                k = min(pend, len(tx))
                tx = tx[k:]
                pend -= k
            out.append(tx.encode("latin-1").decode("cp1251", "ignore"))
    flush()
    lines = (re.sub(r"[ \t\u00a0]+", " ", x).strip() for x in "".join(out).replace("\0", "").split("\n"))
    return "\n".join(x for x in lines if x)


# ---------- слова (має збігатися з src/practice.ts) ----------
# довгі суфікси відрізаємо, лише коли лишається щонайменше 4 літери, короткі — щонайменше 3
LONG = (
    "еннями ення енням енню еннях ень аннями ання анням анню аннях ань яннями яння янням янню яннях янь іннями іння інням інню іннях "
    "ування уванням уванню увань увати ував увала ували ується уються ювання юванням юванню ювань ювати ював ювала ювали юється юються "
    "ального альної альному альним альних альними альний альна альну альне альні ений аний еного аного еним аним ться тися лися лася лось"
).split()
TAILS = (
    "остями ості остей істю ість остям остях ого ому ими ими ій ої ою ою ий их им ій ую ею єю ями ами ах ях ам ям ом ем єм ів їв ей "
    "ити ати яти іти ути ила ило или ала ало али ить ять ать ють уть ено ано ена ана ені ані ує ють ює а я о е є и і ї у ю й ь"
).split()
ENDINGS = sorted({**{x: 4 for x in LONG}, **{x: 3 for x in TAILS}}.items(), key=lambda x: (-len(x[0]), x[0]))
SHORT = {"рф", "єс"}
WORD_RE = re.compile(r"[а-яіїєґ]+|\d+")
NUMLIST = r"(?:ст\.|ст|стат[а-яіїєґ]+)?\s*(\d{1,4}(?:-\d{1,2})?(?:\s*(?:,|та|і|й)\s*(?:(?:ст\.|стат[а-яіїєґ]+)\s*)?\d{1,4}(?:-\d{1,2})?){0,25})\s*"
CODES = [
    ("цпк", "цпк|цивільного процесуального кодексу"),
    ("гпк", "гпк|господарського процесуального кодексу"),
    ("кпк", "кпк|кримінального процесуального кодексу"),
    ("кас", "касу|кас|кодексу адміністративного судочинства"),
    ("купап", "купап|кодексу україни про адміністративні правопорушення"),
    ("кзпп", "кзпп|кодексу законів про працю"),
    ("кузпб", "кузпб|кодексу україни з процедур банкрутства"),
    ("цк", "цк|цивільного кодексу"),
    ("гк", "гк|господарського кодексу"),
    ("кк", "кк|кримінального кодексу"),
    ("ск", "ск|сімейного кодексу"),
    ("зк", "зк|земельного кодексу"),
    ("пк", "пк|податкового кодексу"),
    ("мк", "мк|митного кодексу"),
    ("бк", "бк|бюджетного кодексу"),
]
CODE_RE = [(c, re.compile(r"(?:" + names + r")(?![а-яіїєґ])"), re.compile(r"(?<![\d-])" + NUMLIST + r"(?:" + names + r")(?![а-яіїєґ])")) for c, names in CODES]


def norm(text: str) -> str:
    t = text.lower().replace("ё", "е").replace("–", "-").replace("—", "-")
    t = re.sub(r"(?<=[а-яіїєґ])['’`ʼ\"](?=[яюєїй])", "", t)
    return re.sub(r"\s+", " ", t)


@functools.lru_cache(300_000)
def stem(w: str) -> str:
    if len(w) < 4 or w[0].isdigit():
        return w
    for e, least in ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= least:
            w = w[: len(w) - len(e)]
            break
    if len(w) > 4 and w[-1] == w[-2]:  # рішення — рішень
        w = w[:-1]
    if len(w) > 4 and re.search(r"[вбпм]л$", w):  # поновлення — поновити
        w = w[:-1]
    w = re.sub(r"і([бвгґджзйклмнпрстфхцчшщ])$", r"о\1", w)  # договір — договору
    return re.sub(r"([бвгґджзклмнпрстфхцчшщ])ок$", r"\1к", w) if len(w) > 4 else w  # збиток — збитки


def articles(t: str) -> list[str]:
    out = []
    for code, name, rx in CODE_RE:
        done = 0
        # спершу шукаємо назву кодексу, а номери — лише в тексті перед нею: це вдесятеро швидше
        for k in name.finditer(t):
            for m in rx.finditer(t, max(done, k.start() - 600), k.end() + 1):
                out += [n + code for n in re.findall(r"\d{1,4}(?:-\d{1,2})?", m[1])]
                done = m.end()
    return out


def tokens(text: str) -> list[str]:
    t = norm(text)
    out = articles(t)
    for w in WORD_RE.findall(t):
        if w[0].isdigit():
            if len(w) <= 4:
                out.append(w)
        elif len(w) >= 3 or w in SHORT:
            out.append(stem(w))
    return out


def shard(word: str) -> int:
    h = 2166136261
    for ch in word:
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    return h % SHARDS


# ---------- відомості про постанову ----------
VERDICT = re.compile(r"(?:п\s*о\s*с\s*т\s*а\s*н\s*о\s*в\s*и|у\s*х\s*в\s*а\s*л\s*и|в\s*и\s*р\s*і\s*ш\s*и)\s*(?:в|л\s*а|л\s*и)\s*:", re.I)
END = r"(?=,?\s+(?:за\s+касаційн|провадження|на\s+(?:рішення|постанову|ухвалу|дії|бездіяльність)|залишен|зменшен|скасован|задоволен|відмовлен|закрит)|[;.)]?\s*\n|\.\s|\))"
SUBJ = re.compile(
    r"(?:за\s+(?:\S+\s+){0,2}(?:позов|заяв|поданн)|позовн\S+\s+заяв)[\s\S]{3,900}?[\s,](про\s+[^\n]{8,260}?)" + END, re.I
)
FILED = re.compile(r"(?:звернул\S+|пред.яви\S+)[^\n]{3,700}?(?:позов|заяв|скарг)[^\n]{0,700}?[\s,](про\s+[^\n]{8,260}?)" + END, re.I)
CRIM = re.compile(r"передбачен\S+\s+((?:ч|п|ст|част|статт|пункт)[^\n]{3,90}?(?:КК|Кримінального кодексу))", re.I)
OUTCOMES = ["", "Без змін", "Скасовано, нове рішення", "На новий розгляд", "Скасовано частково або змінено", "Провадження закрито", "Скасовано, залишено в силі рішення першої інстанції",
            "Додаткове рішення (витрати)", "У позові відмовлено", "Позов задоволено"]


def outcome(op: str) -> int:
    o = re.sub(r"\s+", " ", op.lower())[:2500]
    if re.search(r"нов\S+ (?:судов\S+ |апеляційн\S+ |касаційн\S+ )?розгляд|для продовження розгляду", o):
        return 3
    if re.search(r"скасувати", o):
        if re.search(r"залишити (?:в|у) силі", o):
            return 6
        if re.search(r"закрити (?:касаційне )?провадження|провадження[^.]{0,80}закрити", o):
            return 5
        if re.search(r"в частині|у частині|частково|в іншій частині|змінити", o):
            return 4
        return 2
    if re.search(r"змінити", o):
        return 4
    if re.search(r"закрити[^.]{0,30}провадження|провадження[^.]{0,200}закрити", o):
        return 5
    if re.search(r"без задоволення|без змін", o):
        return 1
    if re.search(r"додатков|судов\S+ витрат|правнич\S+ допомог", o):
        return 7
    if re.search(r"позов", o):
        return 8 if re.search(r"відмовити", o) else 9 if re.search(r"задовольнити", o) else 0
    return 0


def cut(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s).strip(" ,;:-–")
    if len(s) <= n:
        return s
    return s[:n].rsplit(" ", 1)[0].rstrip(" ,;:-–") + "…"


def facts(text: str) -> tuple[int, str]:
    vs = list(VERDICT.finditer(text))
    op = text[vs[-1].end() :] if vs else text[-2500:]
    head = text[:9000]
    subj = ""
    for rx in (SUBJ, CRIM, FILED):
        m = rx.search(head)
        if m:
            subj = m[1]
            break
    return outcome(op), cut(subj, 220)


def analyse(args):
    raw, _id = args
    try:
        text = rtf_text(raw)
    except Exception:
        return None
    if len(text) < 800:
        return None
    c = collections.Counter(tokens(text))
    return facts(text), {w: 0 if n == 1 else 1 if n < 4 else 2 if n < 10 else 3 for w, n in c.items()}


def list_docs(path):
    """Постанови й рішення ВС із текстом: [id, дата, суд, категорія, справа, суддя, файл, форма]"""
    with zipfile.ZipFile(path) as z:
        name = next(x for x in z.namelist() if os.path.basename(x) == "documents.csv")
        with z.open(name) as raw:
            rd = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""), delimiter="\t", quotechar='"')
            h = next(rd)
            ix = [h.index(k) for k in ("doc_id", "adjudication_date", "court_code", "category_code", "cause_num", "judge", "doc_url", "judgment_code")]
            for r in rd:
                if len(r) > ix[2] and r[ix[2]] in COURTS and len(r) > max(ix) and r[ix[7]] in FORMS and r[ix[6]]:
                    yield [r[i] for i in ix]


def fetch(url, cache):
    if cache and os.path.exists(cache):
        with gzip.open(cache) as f:
            return f.read()
    r = subprocess.run(["curl", "-fsS", "-m", "40", "--retry", "2", "-A", UA, url], capture_output=True)
    if r.returncode or not r.stdout.startswith(b"{\\rt"):
        return None
    if cache:
        with gzip.open(cache, "wb") as f:
            f.write(r.stdout)
    return r.stdout


def load(prev, p, d):
    try:
        with open(os.path.join(prev, p), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return d


def dump(path, v):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(v, f, ensure_ascii=False, separators=(",", ":"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zip")
    ap.add_argument("prev")
    ap.add_argument("out")
    ap.add_argument("--texts")
    ap.add_argument("--limit", type=int, default=4000)
    ap.add_argument("--cached-only", action="store_true", help="лише вже завантажені тексти (для перевірки)")
    ap.add_argument("--stop", help="meta.json чинної бази: ті самі загальні слова в усіх річних базах")
    a = ap.parse_args()

    meta = load(a.prev, "meta.json", {})
    docs = load(a.prev, "docs.json", {"id": [], "d": [], "c": [], "k": [], "o": []})
    n0 = len(docs["id"])
    if n0 != meta.get("n", 0):
        sys.exit(f"ERROR: попередній індекс пошкоджено: {n0} != {meta.get('n')}")
    have = set(docs["id"])
    info = [r for p in range(0, n0, PAGE) for r in load(a.prev, f"m/{p // PAGE}.json", [])]
    if len(info) != n0:
        sys.exit("ERROR: попередній індекс неповний (m/)")
    todo = sorted((r for r in list_docs(a.zip) if int(r[0]) not in have), key=lambda r: (r[1], int(r[0])))
    if a.texts:
        os.makedirs(a.texts, exist_ok=True)
    cache = lambda r: os.path.join(a.texts, f"{r[0]}.rtf.gz") if a.texts else None
    if a.cached_only:
        todo = [r for r in todo if os.path.exists(cache(r))]
    todo = todo[: a.limit]
    stop = set(meta.get("stop", []))
    if a.stop and not n0:
        with open(a.stop, encoding="utf-8") as f:
            stop = set(json.load(f)["stop"])
    post = collections.defaultdict(list)  # слово -> [(номер, частота)]
    n, bad = n0, 0
    with ThreadPoolExecutor(int(os.environ.get("NET_WORKERS", 6))) as net, ProcessPoolExecutor(int(os.environ.get("CPU_WORKERS", 4))) as cpu:
        for s in range(0, len(todo), 400):
            part = todo[s : s + 400]
            raws = list(net.map(lambda r: fetch(r[6], cache(r)), part))
            pairs = [(r, x) for r, x in zip(part, raws) if x]
            bad += len(part) - len(pairs)
            for (r, _), res in zip(pairs, cpu.map(analyse, [(x, r[0]) for r, x in pairs], chunksize=10)):
                if not res:
                    bad += 1
                    continue
                (o, subj), words = res
                docs["id"].append(int(r[0]))
                docs["d"].append(int(re.sub(r"\D", "", r[1])[:8]))
                docs["c"].append(list(COURTS).index(r[2]))
                docs["k"].append(int(r[3]) if r[3].isdigit() else 0)
                docs["o"].append(o)
                info.append([r[4], r[5], subj, r[6].split("/files/")[-1].replace(".rtf", ""), int(r[7] == "3")])
                for w, f in words.items():
                    if w not in stop:
                        post[w].append((n, f))
                n += 1
    if n0 == 0:
        if n < 1000:
            sys.exit(f"ERROR: замало документів ({n})")
        # надто часті слова не звужують пошук, а займають найбільше місця; статті кодексів лишаємо завжди
        if not a.stop:
            stop = {w for w, p in post.items() if len(p) > n * 0.6 and w.isalpha()}
        for w in stop:
            post.pop(w, None)
    by = collections.defaultdict(dict)
    for w, p in post.items():
        by[shard(w)][w] = p
    size = 0
    for sh in range(SHARDS):
        cur = load(a.prev, f"i/{sh}.json", {})
        for w, p in by.get(sh, {}).items():
            arr = cur.setdefault(w, [])
            last = sum(x >> 2 for x in arr) - 1 if arr else -1
            for i, f in p:
                arr.append((i - last) * 4 + f)
                last = i
        path = os.path.join(a.out, "i", f"{sh}.json")
        dump(path, dict(sorted(cur.items())))
        size += os.path.getsize(path)
    for p in range(0, n, PAGE):
        dump(os.path.join(a.out, "m", f"{p // PAGE}.json"), info[p : p + PAGE])
    dump(os.path.join(a.out, "docs.json"), docs)
    # from — без поодиноких давніх рішень, які реєстр опублікував із запізненням
    dump(
        os.path.join(a.out, "meta.json"),
        {"n": n, "shards": SHARDS, "page": PAGE, "stop": sorted(stop), "courts": list(COURTS.values()), "outcomes": OUTCOMES,
         "from": sorted(docs["d"])[n // 100], "to": max(docs["d"]), "generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")},
    )
    print(f"practice {n} (+{n - n0}) bad {bad} words {sum(len(v) for v in by.values())} index {size // 1048576}MB left {max(0, len(todo) - (n - n0) - bad)}")


if __name__ == "__main__":
    main()
