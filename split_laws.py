#!/usr/bin/env python3
"""
Конституція, кодекси й основні закони за статтями: статичні файли з пошуком без сервера.

Джерело — відкриті дані Верховної Ради (data.rada.gov.ua/laws/show/<номер>.htm, CC BY 4.0). Беремо саме .htm: у .txt надрядкові
номери зливаються («стаття 212-21» стає «21221»). Сервер просить не поспішати (429), тож між запитами — паузи.

Результат (гілка laws):
  laws.json      {generated, shards, page, stop, laws: [{k, id, s, t, d, on, n}]} — ключ, номер у Раді, скорочення, назва, дата редакції, чи чинний, статей
  a.json         [[індекс закону, номер статті ('' — розділ без статей), назва, слів], ...] — порядковий номер рядка = номер у пошуку
  t/<ключ>.json  {first, heads: [[рівень, текст]], h: [[індекси заголовків], ...], a: [якір у тексті Ради, ...], off: [виключені]} — за номером статті в законі
  t/<ключ>/<номер // 10>.json  [[[абзаци], [примітки про зміни]], ...]
  checked.json   {ключ: дата, коли Рада востаннє віддала цей закон}
  i/<шард>.json  {слово: [дельта * 4 + частота 0..3, ...]} — ті самі правила слів, що й у практиці (split_practice.py, src/practice.ts)

Сервер Ради пускає GitHub через раз. Закон, який не завантажився, беремо з попередньої бази (--prev) без змін, а наступного разу
починаємо з тих, що не оновлювалися найдовше.

Запуск: python3 split_laws.py <raw_dir> <out_dir> [--fetch] [--prev <попередня база>]
"""
import argparse
import collections
import datetime
import html
import os
import re
import subprocess
import sys
import time
import urllib.parse

from split_practice import dump, load, norm, stem, WORD_RE

SHARDS = 256
PAGE = 10
# ключ: (номери в Раді, скорочення, назва). КУпАП — саме 8073-10: 80731-10 і 80732-10 — архів редакцій до 07.05.2017.
LAWS = {
    "konst": (["254к/96-вр"], "Конституція", "Конституція України"),
    "ck": (["435-15"], "ЦК", "Цивільний кодекс України"),
    "cpk": (["1618-15"], "ЦПК", "Цивільний процесуальний кодекс України"),
    "sk": (["2947-14"], "СК", "Сімейний кодекс України"),
    "gk": (["436-15"], "ГК", "Господарський кодекс України"),
    "gpk": (["1798-12"], "ГПК", "Господарський процесуальний кодекс України"),
    "kuzpb": (["2597-19"], "КУзПБ", "Кодекс України з процедур банкрутства"),
    "kk": (["2341-14"], "КК", "Кримінальний кодекс України"),
    "kpk": (["4651-17"], "КПК", "Кримінальний процесуальний кодекс України"),
    "kupap": (["8073-10"], "КУпАП", "Кодекс України про адміністративні правопорушення"),
    "kas": (["2747-15"], "КАС", "Кодекс адміністративного судочинства України"),
    "kzpp": (["322-08"], "КЗпП", "Кодекс законів про працю України"),
    "zk": (["2768-14"], "ЗК", "Земельний кодекс України"),
    "pk": (["2755-17"], "ПК", "Податковий кодекс України"),
    "mk": (["4495-17"], "МК", "Митний кодекс України"),
    "bk": (["2456-17"], "БК", "Бюджетний кодекс України"),
    "vykon": (["1404-19"], "", "Про виконавче провадження"),
    "zbir": (["3674-17"], "", "Про судовий збір"),
    "advok": (["5076-17"], "", "Про адвокатуру та адвокатську діяльність"),
    "sudoustr": (["1402-19"], "", "Про судоустрій і статус суддів"),
    "notar": (["3425-12"], "", "Про нотаріат"),
    "spozh": (["1023-12"], "", "Про захист прав споживачів"),
    "spozhkred": (["1734-19"], "", "Про споживче кредитування"),
    "ipoteka": (["898-15"], "", "Про іпотеку"),
    "orenda": (["161-14"], "", "Про оренду землі"),
    "reestr": (["1952-15"], "", "Про державну реєстрацію речових прав на нерухоме майно та їх обтяжень"),
    "tov": (["2275-19"], "", "Про товариства з обмеженою та додатковою відповідальністю"),
    "osbb": (["2866-14"], "", "Про об'єднання співвласників багатоквартирного будинку"),
    "vidpust": (["504/96-вр"], "", "Про відпустки"),
    "oplata": (["108/95-вр"], "", "Про оплату праці"),
    "pensii": (["1058-15"], "", "Про загальнообов'язкове державне пенсійне страхування"),
    "sluzhba": (["889-19"], "", "Про державну службу"),
    "mobil": (["3543-12"], "", "Про мобілізаційну підготовку та мобілізацію"),
    "viysk": (["2232-12"], "", "Про військовий обов'язок і військову службу"),
    "sotsviysk": (["2011-12"], "", "Про соціальний і правовий захист військовослужбовців та членів їх сімей"),
    "voien": (["389-19"], "", "Про правовий режим воєнного стану"),
    "vykonav": (["1403-19"], "", "Про органи та осіб, які здійснюють примусове виконання судових рішень і рішень інших органів"),
    "bpd": (["3460-17"], "", "Про безоплатну правничу допомогу"),
    "zvern": (["393/96-вр"], "", "Про звернення громадян"),
    "dostup": (["2939-17"], "", "Про доступ до публічної інформації"),
    "politsiia": (["580-19"], "", "Про Національну поліцію"),
    "koruptsiia": (["1700-18"], "", "Про запобігання корупції"),
    "ruh": (["3353-12"], "", "Про дорожній рух"),
    "mpp": (["2709-15"], "", "Про міжнародне приватне право"),
    "konv": (["995_004"], "ЄКПЛ", "Конвенція про захист прав людини і основоположних свобод"),
    # закони, на які Верховний Суд посилається найчастіше
    "prokur": (["1697-18"], "", "Про прокуратуру"),
    "vykonespl": (["3477-15"], "", "Про виконання рішень та застосування практики Європейського суду з прав людини"),
    "vklady": (["4452-17"], "", "Про систему гарантування вкладів фізичних осіб"),
    "samovr": (["280/97-вр"], "", "Про місцеве самоврядування в Україні"),
    "banky": (["2121-14"], "", "Про банки і банківську діяльність"),
    "pensviysk": (["2262-12"], "", "Про пенсійне забезпечення осіб, звільнених з військової служби, та деяких інших осіб"),
    "bukh": (["996-14"], "", "Про бухгалтерський облік та фінансову звітність в Україні"),
    "mistobud": (["3038-17"], "", "Про регулювання містобудівної діяльності"),
    "zakup": (["922-19"], "", "Про публічні закупівлі"),
    "dytyn": (["2402-14"], "", "Про охорону дитинства"),
    "yurreestr": (["755-15"], "", "Про державну реєстрацію юридичних осіб, фізичних осіб - підприємців та громадських формувань"),
    "chornob": (["796-12"], "", "Про статус і соціальний захист громадян, які постраждали внаслідок Чорнобильської катастрофи"),
    "kadastr": (["3613-17"], "", "Про Державний земельний кадастр"),
    "zemleustr": (["858-15"], "", "Про землеустрій"),
    "zastava": (["2654-12"], "", "Про заставу"),
    "dostupsud": (["3262-15"], "", "Про доступ до судових рішень"),
    "elektr": (["2019-19"], "", "Про ринок електричної енергії"),
    "fermer": (["973-15"], "", "Про фермерське господарство"),
    "at": (["2465-20"], "", "Про акціонерні товариства"),
    "veteran": (["3551-12"], "", "Про статус ветеранів війни, гарантії їх соціального захисту"),
    "pryvzhytlo": (["2482-12"], "", "Про приватизацію державного житлового фонду"),
    "tretey": (["1701-15"], "", "Про третейські суди"),
    "konkur": (["2210-14"], "", "Про захист економічної конкуренції"),
    "info": (["2657-12"], "", "Про інформацію"),
    "avtostrah": (["3720-20"], "", "Про обов'язкове страхування цивільно-правової відповідальності власників наземних транспортних засобів"),
    "orendamaina": (["157-20"], "", "Про оренду державного та комунального майна"),
    "indeks": (["1282-12"], "", "Про індексацію грошових доходів населення"),
    "strah": (["1909-20"], "", "Про страхування"),
    "finposl": (["1953-20"], "", "Про фінансові послуги та фінансові компанії"),
    "nahliad": (["877-16"], "", "Про основні засади державного нагляду (контролю) у сфері господарської діяльності"),
    "edoc": (["851-15"], "", "Про електронні документи та електронний документообіг"),
    "budynok": (["417-19"], "", "Про особливості здійснення права власності у багатоквартирному будинку"),
    "zhkp": (["2189-19"], "", "Про житлово-комунальні послуги"),
    "nasylstvo": (["2229-19"], "", "Про запобігання та протидію домашньому насильству"),
    "sudexp": (["4038-12"], "", "Про судову експертизу"),
    "mediats": (["1875-20"], "", "Про медіацію"),
    "kompens": (["2050-14"], "", "Про компенсацію громадянам втрати частини доходів у зв'язку з порушенням строків їх виплати"),
}
INLINE = {"konst"}  # назв у статей немає: після номера одразу текст

HEAD = re.compile(r"(книга|розділ|підрозділ|глава|параграф|§|частина (?:перша|друга|третя)|загальна частина|особлива частина|прикінцеві|перехідні|заключні)", re.I)
LEVEL = [("книга", 0), ("загальна частина", 0), ("особлива частина", 0), ("частина", 0), ("розділ", 1), ("прикінцеві", 0), ("перехідні", 0), ("заключні", 0), ("підрозділ", 2), ("глава", 3), ("параграф", 4), ("§", 4)]
NUM = r"\d+(?:-\d+)*"
ART = re.compile(rf"стаття ({NUM})\s*\.?\s*(.*)", re.I | re.S)
OFF = re.compile(rf"\{{\s*статт(?:ю|і)\s+({NUM}(?:\s*(?:[-–,]|та|і)\s*{NUM})*)\s+(?:виключено|втратил)", re.I)


def nreg_file(raw, nreg):
    return os.path.join(raw, re.sub(r"[^\w-]", "_", nreg) + ".htm")


def fetch(raw, order, minutes=35):
    """Завантажує закони по черзі. Після двох відмов поспіль зупиняється: сервер нас зараз не пускає"""
    os.makedirs(raw, exist_ok=True)
    stop, missed = time.time() + minutes * 60, 0
    for key in order:
        ids, _, title = LAWS[key]
        for nreg in ids:
            path = nreg_file(raw, nreg)
            if os.path.exists(path):
                continue
            url = f"https://data.rada.gov.ua/laws/show/{urllib.parse.quote(nreg)}.htm"
            for wait in (8, 30, 60, 120, 240):
                code = subprocess.run(["curl", "-sL", "-m", "90", "-A", "OpenData", "-o", path + ".t", "-w", "%{http_code}", url], capture_output=True, text=True).stdout
                if code == "200" and b"id=article" in open(path + ".t", "rb").read():
                    os.replace(path + ".t", path)
                    missed = 0
                    time.sleep(8)
                    break
                if time.time() + wait > stop:
                    print("Час вийшов, решта — наступного разу", flush=True)
                    return
                time.sleep(wait)
            else:
                print(f"УВАГА: не завантажилося: {title} ({nreg}), відповідь {code}", flush=True)
                missed += 1
                if missed == 2:
                    return
                break


def restore(prev, key):
    """Закон із попередньої бази в тому самому вигляді, що його дає parse"""
    index, rows, t = load(prev, "laws.json", {}), load(prev, "a.json", []), load(prev, f"t/{key}.json", None)
    at = next((i for i, x in enumerate(index.get("laws", [])) if x["k"] == key), None)
    if at is None or t is None:
        return None, None
    own = [r for r in rows if r[0] == at]
    body = [x for p in range(0, len(own), PAGE) for x in load(prev, f"t/{key}/{p // PAGE}.json", [])]
    if not len(own) == len(body) == len(t["h"]) == len(t["a"]):
        sys.exit(f"ERROR: попередня база пошкоджена: {key}")
    off = set(t["off"])
    arts = [{"n": r[1], "t": r[2], "h": h, "a": a, "x": x, "c": c, **({"off": 1} if i in off else {})} for i, (r, (x, c), h, a) in enumerate(zip(own, body, t["h"], t["a"]))]
    return index["laws"][at], {"first": t["first"], "heads": t["heads"], "arts": arts}


def clean(s):
    s = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"\n?<br\s*/?>", "\n", s))).replace("\xa0", " ")
    s = "\n".join(re.sub(r"[ \t]+", " ", x).strip() for x in s.split("\n"))
    # надрядковий номер у .htm записано як «212 - 1»; роки («1991 - 1995») не чіпаємо
    s = re.sub(r"(?<![\d.,])(\d{1,4}) - (\d{1,2})(?!\d)", r"\1-\2", s)
    s = re.sub(r"(?<=\d) ([.,;)])", r"\1", s)
    return re.sub(r"\n+", "\n", re.sub(r" ([.,;)}])", r"\1", s)).strip()


class Text(str):
    """Абзац із якорем, за яким його відкриває сайт Ради"""

    def __new__(cls, s, a=None):
        x = super().__new__(cls, s)
        x.a = a or ""
        return x


def blocks(page):
    a = page.index("<div id=article>")
    body = page[a : page.rindex("<hr>")]
    for m in re.finditer(r"<table[^>]*>(.*?)</table>|<p[^>]*>(.*?)</p>", body, re.S):
        if m[1] is not None:
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m[1], re.S):
                cells = [clean(c).replace("\n", " ") for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
                if any(cells):
                    yield Text(" | ".join(cells))
        else:
            t = clean(m[2])
            if t:
                n = re.search(r'<a name="(n\d+)"', m[2])
                yield Text(t, n and n[1])


def level(t):
    low = t.lower()
    return next(v for k, v in LEVEL if low.startswith(k))


def is_head(t):
    if len(t) > 400 or t.endswith((";", ":")) or not HEAD.match(t):
        return False
    first = t.split("\n")[0]
    # «Розділ II», «Глава 13-А НАЗВА», «§ 1. Назва», «ПРИКІНЦЕВІ ПОЛОЖЕННЯ», але не «Частина перша статті 5 …» і не «Розділ III виключено»
    return bool(re.match(r"(?:книга|розділ|підрозділ|глава|параграф|§)\s*(?:[IVXLІХ]+|\d+|перша|друга|третя|четверта|п.ята|шоста)(?:-?[\dА-ЯA-Z]+)?(?=[\s.]|$)", first, re.I) or first.isupper())


def parse(key, pages):
    heads, arts, path, first, cur, top = [], [], [], [], None, 0
    for page in pages:
        started = False
        for t in blocks(page):
            a = t.a
            # «/* … */» — так Рада позначає визнане неконституційним; саме рішення КСУ названо в примітці поруч
            t = re.sub(r"^/\*\s*|\s*\*/$|/\*\s*(?=\{)|(?<=\})\s*\*/", "", t)
            if t in ("", "[ image ]", "***"):
                continue
            t = re.sub(r"(?<![а-яіїєґ])[Cc](?=татт)", "С", t)  # у частині приміток «Cтаттю» — з латинською C
            m = ART.match(t)
            if m and re.match(r"\{.*(?:виключено|втратила)", m[2], re.S):
                arts.append({"n": m[1], "t": "", "h": list(path), "a": a, "x": [], "c": [m[2]], "off": 1})
                started = True
                continue
            if m and cur and (any(x["n"] == m[1] for x in arts) or not cur["n"] and int(m[1].split("-")[0]) > top + 1):
                m = None  # прикінцеві положення цитують тимчасову редакцію статті («Стаття 23 …» у БК): або нові статті інших законів: це їхній текст, а не статті закону
            if m and (key in INLINE or len(t) < 700):
                cur = {"n": m[1], "t": "", "h": list(path), "a": a, "x": [], "c": []}
                rest = m[2].replace("\n", " ").strip()
                if key in INLINE:
                    if rest:
                        cur["x"].append(rest)
                else:
                    # «Стаття 40. {Щодо зупинення дії …} Виселення мешканців» — примітку відділяємо від назви
                    note = re.match(r"(\{[^{}]*\})\s*(.*)", rest)
                    if note:
                        cur["c"].append(note[1])
                        rest = note[2]
                    cur["t"] = rest.rstrip(".")
                arts.append(cur)
                started, top = True, int(m[1].split("-")[0])
                continue
            if is_head(t):
                lv = level(t)
                heads.append([lv, re.sub(r"\s*\n\s*", ". ", t, count=1).replace("\n", " ").replace("..", ".")])
                path = [i for i in path if heads[i][0] < lv] + [len(heads) - 1]
                cur, started = None, True
                continue
            # «{Дію абзацу … зупинено на 2026 рік} Граничний обсяг …» — після примітки йде чинний текст: це абзац, а не історія змін
            if t.startswith("{") and not re.search(r"\w", re.sub(r"\{[^{}]*\}", "", t) if t.count("{") == t.count("}") else ""):
                off = OFF.match(t)
                if off:
                    for n in expand(off[1]):
                        arts.append({"n": n, "t": "", "h": list(path), "a": a, "x": [], "c": [t], "off": 1})
                    continue
                if re.match(r"\{\s*(?:Назв[ау] (?:книг|розділ|підрозділ|глав|параграф)|(?:Книг|Розділ|Підрозділ|Глав|Параграф)\S*\s)", t, re.I):
                    continue  # стосується заголовка, а не попередньої статті
                if cur:
                    cur["c"].append(str(t))
                elif not started:
                    first.append(t)
                continue
            if cur is None:
                if not started:
                    first.append(t)
                    continue
                cur = {"n": "", "t": ". ".join(heads[i][1] for i in (path[-2:] if len(heads[path[-1]][1]) < 15 else path[-1:])) if path else "", "h": list(path), "a": a, "x": [], "c": []}
                arts.append(cur)
            cur["x"].append(t)
    return {"first": first, "heads": heads, "arts": arts}


def expand(s):
    """«212», «5, 7», «33-35» — діапазон; «33-1» — стаття з надрядковим номером"""
    out = []
    for part in re.split(r"\s*(?:,|та|і)\s*", s):
        m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", part)
        if m and int(m[1]) < int(m[2]) < int(m[1]) + 200:
            out += [str(i) for i in range(int(m[1]), int(m[2]) + 1)]
        else:
            out.append(part.replace(" ", ""))
    return out


def words(text):
    return [stem(w) for w in WORD_RE.findall(norm(text)) if (len(w) <= 4 if w[0].isdigit() else len(w) >= 3)]


def articles(d):
    return [x for x in d["arts"] if x["n"] and "off" not in x]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("raw")
    ap.add_argument("out")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--prev", default="", help="попередня база: звідти беремо закони, які не завантажилися")
    a = ap.parse_args()
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    since = load(a.prev, "laws.json", {}).get("generated", "")[:10] if a.prev else ""
    checked = {k: since for k in LAWS} | (load(a.prev, "checked.json", {}) if a.prev else {})
    if a.fetch:
        fetch(a.raw, sorted(LAWS, key=lambda k: checked[k]))
    fresh = [k for k, v in LAWS.items() if all(os.path.exists(nreg_file(a.raw, x)) for x in v[0])]
    # сервер Ради буває віддає сторінку без тексту: такий закон беремо з попередньої бази, а не зупиняємо оновлення решти
    parsed = {}
    for key in fresh:
        try:
            parsed[key] = parse(key, [open(nreg_file(a.raw, x), encoding="utf-8").read() for x in LAWS[key][0]])
        except (ValueError, IndexError, TypeError) as e:
            print(f"УВАГА: {LAWS[key][2]}: сторінку не розібрано ({e})")
            continue
        if len(articles(parsed[key])) < 5:
            print(f"УВАГА: {LAWS[key][2]}: знайдено лише {len(articles(parsed[key]))} статей")
            del parsed[key]
    fresh = [k for k in fresh if k in parsed]
    if a.fetch and not fresh:
        print("Рада не віддала жодного закону: лишається попередня база")
        return
    laws, rows, post = [], [], collections.defaultdict(list)
    for key, (ids, short, title) in LAWS.items():
        if key in fresh:
            pages = [open(nreg_file(a.raw, x), encoding="utf-8").read() for x in ids]
            if any(re.search(r"<title>[^<]*редакції до", p) for p in pages):
                sys.exit(f"ERROR: {title}: це архів старих редакцій, а не чинний текст")
            real_title = html.unescape(re.search(r"<title>([^<]*)", pages[0])[1]).strip()
            if not re.sub(r"\W", "", real_title.lower()).startswith(re.sub(r"\W", "", title.lower())):
                print(f"УВАГА: {key}: у Раді «{real_title}», у нас «{title}»")
            d = parsed[key]
            real = articles(d)
            dates = [re.search(r"Редакція станом на (\d\d)\.(\d\d)\.(\d{4})", p) or re.search(r'name="Dates" content="(\d\d)\.(\d\d)\.(\d{4})', p) for p in pages]
            stan = [re.search(r'name="Stan" content="([^"]*)', p)[1] for p in pages]
            law = {"k": key, "id": ids[0], "s": short, "t": title, "d": max(int(m[3] + m[2] + m[1]) for m in dates), "on": int(all(s.startswith(("Чинн", "Дію відновлено")) for s in stan)), "n": len(real)}
            checked[key] = today
        else:
            law, d = restore(a.prev, key) if a.prev else (None, None)
            if not law:
                # щойно доданий закон не має зупиняти оновлення решти
                print(f"УВАГА: {title}: не завантажилося, а в попередній базі цього закону немає")
                continue
        laws.append(law)
        for x in d["arts"]:
            i = len(rows)
            ws = words(" ".join([x["t"], *x["x"]]))
            rows.append([len(laws) - 1, x["n"], x["t"], len(ws)])
            for w, c in collections.Counter(ws).items():
                post[w].append((i, 0 if c == 1 else 1 if c < 4 else 2 if c < 10 else 3))
        arts = d["arts"]
        dump(os.path.join(a.out, "t", f"{key}.json"), {"first": d["first"], "heads": d["heads"], "h": [x["h"] for x in arts], "a": [x["a"] for x in arts], "off": [i for i, x in enumerate(arts) if "off" in x]})
        for p in range(0, len(arts), PAGE):
            dump(os.path.join(a.out, "t", key, f"{p // PAGE}.json"), [[x["x"], x["c"]] for x in arts[p : p + PAGE]])
    stop = sorted(w for w, p in post.items() if len(p) > len(rows) * 0.45 and w.isalpha())
    by = collections.defaultdict(dict)
    for w, p in post.items():
        if w in stop:
            continue
        h, last, arr = 2166136261, -1, []
        for ch in w:
            h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
        for i, f in p:
            arr.append((i - last) * 4 + f)
            last = i
        by[h % SHARDS][w] = arr
    for s in range(SHARDS):
        dump(os.path.join(a.out, "i", f"{s}.json"), dict(sorted(by[s].items())))
    dump(os.path.join(a.out, "a.json"), rows)
    dump(os.path.join(a.out, "checked.json"), {k: checked[k] for k in LAWS})
    dump(os.path.join(a.out, "laws.json"), {"generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "shards": SHARDS, "page": PAGE, "stop": stop, "laws": laws})
    print(f"свіжих {len(fresh)} із {len(LAWS)}, найдавніша перевірка {min(checked[k] for k in LAWS)}")
    print(f"laws {len(laws)} articles {sum(x['n'] for x in laws)} rows {len(rows)} words {len(post)} stop {len(stop)}")


if __name__ == "__main__":
    main()
