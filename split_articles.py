#!/usr/bin/env python3
"""
Практика під статтею закону: які з найцитованіших постанов Верховного Суду справді про цю статтю.

Статтю згадують мимохідь у тисячах постанов («керуючись статтями 400, 409 ЦПК»), тож самої згадки мало. Рахуємо згадки лише там, де говорить
сам Верховний Суд, і зважуємо на рідкість: постанова належить до статті, якщо та — серед головних у її мотивах. Далі — за цитованістю.

Вхід: тексти постанов (<id>.txt), sel.json {top: [id], by: {id: [справа, файл, РРРРММДД, суд, 1 — рішення, предмет]}, cnt: {id: скільки рішень посилаються}}, база законів (laws.json, a.json).
Результат (гілка practice-articles):
  a/<ключ закону>/<номер // 5>.json  {стаття: [[id, справа, РРРРММДД, суд, посилань, файл, 1 — рішення, предмет, позиція, місце], ...]}
      найвагоміші спершу, до LIMIT; позиція — яка з позицій постанови (split_positions.py) про цю статтю, -1 — жодна;
      місце — що сама постанова каже про статтю, її словами (порожнє, коли є позиція або надійного місця немає)

Запуск: python3 split_articles.py <тексти> <sel.json> <база законів> <база позицій> <out>
"""
import collections
import json
import math
import os
import re
import subprocess
import sys

from split_departs import sentences
from split_positions import FACTS, OPINION, PARTY, REJECT, clean, grams
from split_practice import CODES, NUMLIST, WORD_RE, dump, stem
from split_practice import norm as plain

LIMIT = 10
PAGE = 5
SHARE = 0.34  # вага статті проти найвагомішої статті цієї постанови
KEYS = {"цпк": "cpk", "гпк": "gpk", "кпк": "kpk", "кас": "kas", "купап": "kupap", "кзпп": "kzpp", "кузпб": "kuzpb", "цк": "ck", "гк": "gk", "кк": "kk", "ск": "sk", "зк": "zk", "пк": "pk", "мк": "mk", "бк": "bk"}
ROMAN = {"12": "XII", "13": "XIII", "14": "III", "15": "IV", "16": "V", "17": "VI", "18": "VII", "19": "VIII", "20": "IX"}
# інші закони з тією самою назвою, що діяли раніше: нумерація статей там своя
NAMESAKES = {"vykon": ("606-XIV", "1404-VIII"), "sudoustr": ("2453-VI", "1402-VIII"), "sluzhba": ("4050-VI|3723-XII", "889-VIII"), "prokur": ("1789-XII", "1697-VII")}
# новий закон із назвою старого, за яким склалася майже вся практика: рахуємо, лише коли в тексті є номер саме нового
RENEWED = {"at": "2465-IX", "strah": "1909-IX", "avtostrah": "3720-IX", "orendamaina": "157-IX"}
NUMS = re.compile(r"\d{1,4}(?:-\d{1,2})?")
# «ЦПК України (у редакції, чинній до 15 грудня 2017 року)», «ЦПК України 2004 року»: нумерація інша
OLD = re.compile(r"[^.;]{0,25}(?:(?:у|в) редакції[^.;)]{0,60}?(?:до 15|2004|1991|2005)|200[45] року|1991 року|1963|1960)")
OWN = re.compile(r"^\W*(?:[IVХX\d.]+\s*)?(?:позиція (?:верховного|великої)|мотив\S* (?:,? ?з яких|верховного|суду|частин)|мотивувальна|оцінка (?:аргумент|доводів|суду)|висновки (?:верховного|великої)|джерела права|нормативне|застосування норм|норми права|норми матеріального|щодо )", re.I)


def norm(t):
    t = t.lower().replace("ё", "е").replace("–", "-").replace("—", "-")
    t = re.sub(r"[’`ʼ‘´]", "'", t)
    return re.sub(r"(?<=\d)\s*-\s*(?=\d{1,2}(?!\d))", "-", re.sub(r"\s+", " ", t))


def names(laws):
    """Один вираз на всі назви: кодекси, Конституція, Конвенція, «закону України «Про …»», «закону № 1404-VIII» → ключ закону"""
    parts, key = [], {}

    def add(k, rx):
        g = f"g{len(parts)}"
        key[g] = k
        parts.append(f"(?P<{g}>{rx})")

    titles, numbers = [], {}
    for law in laws:
        if law["s"]:
            continue
        titles.append((re.escape(norm(law["t"])), law["k"]))
        conv = ROMAN.get(law["id"].split("-")[-1])
        if conv:
            numbers[f"{law['id'].split('-')[0]}-{conv.lower()}"] = law["k"]
    for c, x in CODES:
        if c in KEYS:
            add(KEYS[c], x)
    add("konst", "конституції")
    add("konv", "конвенції")
    for t, k in titles:
        add(k, rf"закону (?:україни )?(?:від [^«\"]{{4,40}} )?(?:№ ?\S+ )?[«\"]{t}[»\"]")
    for n, k in numbers.items():
        add(k, rf"закону (?:україни )?(?:від [\d.]+ (?:року )?)?№ ?{n}\b")
    return re.compile(r"(?<![а-яіїєґ])(?:" + "|".join(parts) + r")(?![а-яіїєґ])"), key


def own_part(text):
    """Мотиви самого Верховного Суду: від відповідного заголовка, а без нього — останні дві третини"""
    lines = text.split("\n")
    at = next((i for i, x in enumerate(lines) if i > len(lines) * 0.12 and len(x) < 160 and OWN.match(x)), len(lines) // 3)
    return "\n".join(lines[at:])


BEFORE = re.compile(r"(?<![\d.,/-])" + NUMLIST + r"$")


COURT = re.compile(r"верховн\S+ суд|велик\S+ палат|колегі\S+ суддів|(?<![а-яіїєґ])суд (?:\S+ )?(?:зазнач|вваж|виснов|наголош|зверт|виход)", re.I)
SENSE = re.compile(r"отже|таким чином|відтак|з огляду на|висновк|тлумач|аналіз|за змістом|системн|означає|слід розуміти|застосову|поширю|не поширю", re.I)
ROUTINE = re.compile(r"керуючись|п о с т а н о в|постановив|ухвалив|залишити без (?:змін|задоволення)|межі розгляду|касаційн\S+ скарг\S* (?:подан|надійш|задовол)|відкри\S+ касаційн|ОСОБА_|ІНФОРМАЦІЯ_|засуджен|вирок", re.I)
# переказ рішень нижчих судів, обставини цієї справи або лише постановка питання — це не висновок про статтю
RETOLD = re.compile(r"мотиву(?:вав|ючи)|(?:апеляційн|місцев|господарськ)\S+ суд\S* (?:\S+ ){0,3}?(?:послав|зазнач|вказ|застосув|виходи|дійш|встанов)|суди (?:перш|апел|попер|дійшл|встанов|не |правильн|помилк)|суд\S* (?:перш|апел|попер)|встановлен\S+ суд|неоднаков|має вирішити|переда(?:ти|чі|но) справ|не довед|доведено|немає підстав|(?:викладен|наведен|сформульован|міст)\S*,? (?:\S+ )?[ув] (?:\S+ )?постанов|[ув] цих постановах|позивач[аеу]м? |відповідач[аеу]м? |(?:позивач|відповідач|ТОВ|ПАТ|АТ) \S*(?:не )?(?:нада|зверн|подав|уклав|просив)|(?:ТОВ|ПАТ|ПрАТ|ТзОВ) «", re.I)


def place(line, share, arts):
    """Наскільки цей абзац схожий на думку самого суду про статтю, а не на перелік норм, доводи сторони чи обставини справи"""
    if PARTY.search(line) or not 110 <= len(line) <= 2600:
        return 0
    return (
        1 + 1.5 * bool(COURT.search(line)) + 1.5 * bool(SENSE.search(line)) + 0.5 * share
        - 2 * bool(ROUTINE.search(line)) - bool(FACTS.search(line)) - 0.4 * max(0, arts - 2) - 0.5 * line.count("№") - (len(line) > 1300)
    )  # fmt: skip


def shorten(line, at, limit=650):
    """Ціле речення зі згадкою статті й стільки наступних, скільки вміщується; довге речення не ріжемо, а відкидаємо"""
    out, pos, all_ = "", 0, sentences(line)
    for j, x in enumerate(all_):
        pos += len(x) + 1
        if not out and pos <= at:
            continue
        if out and len(out) + len(x) > limit:
            break
        out += (" " if out else "") + x
        after = all_[j + 1 : j + 3]
    if out and any(REJECT.search(x) and OPINION.search(x) for x in after) or RETOLD.search(out) or FACTS.search(out):
        return ""
    out = re.sub(r"^\W*(?:\d{1,3}(?:\.\d{1,3})*\.?\)?\s+)", "", out).strip()
    return out if 110 <= len(out) <= limit + 150 and out[-1:] in ".»)" and out[:1].isupper() and not re.search(r"ОСОБА_|ІНФОРМАЦІЯ_|АДРЕСА_", out) else ""


def count(path, rx, key, known):
    """{(закон, стаття): [згадок у мотивах, [[вага, місце], ...] — до трьох найкращих]}"""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        text = f.read()
    res = {}
    skip = {k for k, (old, new) in NAMESAKES.items() if re.search(old, text) and not re.search(new, text)} | {k for k, new in RENEWED.items() if new not in text}
    lines = own_part(text).split("\n")
    for at, line in enumerate(lines):
        line = clean(line)
        t = norm(line)
        if "ст" not in t:
            continue
        here = []
        for m in rx.finditer(t):
            k = key[m.lastgroup]
            if k in skip:
                continue
            nums = BEFORE.search(t, max(0, m.start() - 160), m.start())
            if not nums or (k in ("cpk", "gpk", "kas") and OLD.match(t, m.end())):
                continue
            here += [(k, n, nums.start()) for n in set(NUMS.findall(nums[1])) if n in known.get(k, ())]
        if not here:
            continue
        value = place(line, at / len(lines), len({x[:2] for x in here}))
        for k, n, where in here:
            x = res.setdefault((k, n), [0, []])
            x[0] += 1
            if value >= 1 and (len(x[1]) < 3 or value > x[1][-1][0]) and (quote := shorten(line, where)):
                x[1] = sorted([*x[1], [round(value, 2), quote]], key=lambda y: -y[0])[:3]
    return res


def stems(text):
    return {stem(w) for w in WORD_RE.findall(plain(text)) if len(w) > 3 and not w[0].isdigit()}


def related(positions, n, article, idf):
    """Яка з позицій про цю статтю: називає її номер або говорить її словами. -1 — жодна"""
    best, at = 0.0, -1
    for i, p in enumerate(positions):
        if re.search(rf"ст(?:ат\S+|\.) (?:\S+ ){{0,4}}?{re.escape(n)}(?![\d-])", norm(p[0])):
            x = 2.0
        else:
            w = stems(p[0])
            x = sum(idf.get(a, 0) for a in w & article) / (sum(idf.get(a, 3) for a in w) or 1)
        if x > best:
            best, at = x, i
    return at if best >= 0.42 else -1


def main():
    texts, sel, base, posdir, out = sys.argv[1:6]
    part, parts = (int(x) for x in sys.argv[6:8]) if len(sys.argv) > 7 else (None, int(os.environ.get("CPU_WORKERS", 4)))
    D = json.load(open(sel, encoding="utf-8"))
    laws = json.load(open(os.path.join(base, "laws.json"), encoding="utf-8"))["laws"]
    known = collections.defaultdict(set)
    for r in json.load(open(os.path.join(base, "a.json"), encoding="utf-8")):
        if r[1]:
            known[laws[r[0]]["k"]].add(r[1])
    by, cnt = D["by"], D["cnt"]
    ids = [str(i) for i in D["top"]]
    rx, key = names(laws)
    if part is not None:  # частина роботи окремим процесом: результат — у файлі
        got = {i: [[*a, *x] for a, x in c.items()] for i in ids[part::parts] if (c := count(os.path.join(texts, f"{i}.txt"), rx, key, known)) is not None}
        return dump(os.path.join(out, f"part{part}.json"), got)
    runs = [subprocess.Popen([sys.executable, __file__, texts, sel, base, posdir, out, str(k), str(parts)]) for k in range(parts)]
    if any(p.wait() for p in runs):
        sys.exit("ERROR: не всі частини пораховано")
    got = {}
    for k in range(parts):
        path = os.path.join(out, f"part{k}.json")
        got |= {i: {(a, n): x for a, n, *x in c} for i, c in json.load(open(path, encoding="utf-8")).items()}
        os.remove(path)
    got = {i: c for i, c in got.items() if c}
    df = collections.Counter(a for c in got.values() for a in c)
    rows = collections.defaultdict(list)
    for i, c in got.items():
        w = {a: (1 + math.log(x[0])) * math.log(len(got) / df[a]) for a, x in c.items() if x[0] > 1}
        top = max(w.values(), default=0)
        for a, x in w.items():
            if top and x / top >= SHARE:
                grand = 1.3 if by[i][3].startswith("Велика") else 1
                # корінь гасить постанови, які цитують тисячами, але з іншого приводу
                rows[a].append([cnt[i] ** 0.7 * (x / top) ** 2 * min(1, c[a][0] / 5) * grand, i])
    # тексти статей — щоб відрізнити позицію саме про статтю
    words, law_text, page = {}, {}, json.load(open(os.path.join(base, "laws.json"), encoding="utf-8"))["page"]
    at = collections.Counter()
    for r in json.load(open(os.path.join(base, "a.json"), encoding="utf-8")):
        k = laws[r[0]]["k"]
        j = at[k]
        at[k] += 1
        if (k, r[1]) in rows:
            with open(os.path.join(base, "t", k, f"{j // page}.json"), encoding="utf-8") as f:
                text = " ".join([r[2], *json.load(f)[j % page][0]])
            words[k, r[1]], law_text[k, r[1]] = stems(text), grams(text)
    positions = {}
    for f in os.listdir(os.path.join(posdir, "p")):
        positions |= json.load(open(os.path.join(posdir, "p", f), encoding="utf-8"))
    often = collections.Counter(a for w in words.values() for a in w)
    idf = {a: math.log(len(words) / n) for a, n in often.items()}
    FULL = 4  # постанови, про які нічого сказати, крім предмета спору, лише доповнюють список до цієї кількості
    files, told = collections.defaultdict(dict), collections.Counter()
    for (key, n), r in rows.items():
        for x in r:
            own = positions.get(x[1], [])
            x.append(related(own, n, words.get((key, n), set()), idf))
            if x[2] >= 0:
                x[0] *= 1.25
            elif own:  # відома іншим: найчастіше її цитують не через цю статтю
                x[0] *= 0.5
            # переказ самої статті нічого не додає: її текст — поруч
            x.append("" if x[2] >= 0 else next((q for _, q in got[x[1]][key, n][1] if len((g := grams(q)) & law_text[key, n]) < 0.55 * len(g)), ""))
        r.sort(key=lambda x: (x[2] >= 0 or bool(x[3]), x[0]), reverse=True)
        best, seen = [], set()
        for _, i, p, quote in r:
            if p < 0 and not quote and len(best) >= FULL:
                break
            if by[i][0] not in seen:  # той самий текст реєстр буває публікує двічі
                seen.add(by[i][0])
                told["позиція" if p >= 0 else "місце" if quote else "предмет"] += len(best) < LIMIT
                best.append([int(i), by[i][0], int(by[i][2]), by[i][3], cnt[i], by[i][1], by[i][4], by[i][5], p, quote])
        files[key][n] = best[:LIMIT]
    num = lambda n: [int(x) for x in n.split("-")]
    for key, x in files.items():
        pages = collections.defaultdict(dict)
        for n in sorted(x, key=num):
            pages[num(n)[0] // PAGE][n] = x[n]
        for p, y in pages.items():
            dump(os.path.join(out, "a", key, f"{p}.json"), y)
    print("показуємо:", dict(told))
    print(f"постанов {len(got)} із {len(ids)}, законів {len(files)}, статей {sum(map(len, files.values()))}")
    for key, x in sorted(files.items(), key=lambda y: -len(y[1])):
        print(f"  {key}: {len(x)}")


if __name__ == "__main__":
    main()
