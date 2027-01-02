#!/usr/bin/env python3
"""
Практика ЄСПЛ так, як її наводить Верховний Суд.

Тексти самих рішень ЄСПЛ не копіюємо: для комерційного використання Суд вимагає письмового дозволу. Беремо
  • відомості про справу з бази HUDOC (назва, заява, дата, статті, висновок) і посилання на український текст там само;
  • висновок ЄСПЛ словами Верховного Суду з відкритих текстів його рішень — лише якщо однаково його наводять щонайменше в трьох різних справах.
"""
import collections
import difflib
import re
import unicodedata

from split_departs import sentences
from split_positions import INTRO, LEAD, LINK, TAG, clean, flat, grams, paragraphs, words

COURT = re.compile(r"ЄСПЛ|Європейськ\S+ суд|(?:Страсбур\S+|Міжнародн\S+) суд|Конвенц", re.I)
NAME = re.compile(r"[«\"“„]{1,2}\s*([^«»\"“”„()]{2,120}? проти (?:[А-ЯІЇЄҐ][а-яіїєґА-ЯІЇЄҐ'.-]+)(?: [А-ЯІЇЄҐа-яіїєґ'-]+){0,3}?)\s*(\(?№ ?\d\)?)?\s*[»\"”“]{1,2}", re.I)
APP = re.compile(r"(?<![\d/])(\d{1,5})/(\d{2})(?![\d/])")
# доводи сторін, обставини самої справи, процесуальні речення й переказ обставин справи ЄСПЛ
BAD = re.compile(
    r"ОСОБА_|АДРЕСА_|ІНФОРМАЦІЯ_|НОМЕР_|\bгрн\b|у (?:цій|даній) справі|скаржни|касатор|касаційн\S+ скар|позивач|відповідач|прокурор\S* (?:вказ|зазнач|посил)|апеляційн\S+ суд|суд\S* (?:першої|попередніх) інстанц|Верховн\S+ Суд|Велик\S+ Палат|колегі|цивільного кодексу|\b(?:ЦК|ГК|ЦПК|ГПК|КАС|КПК|КК) України|Закон\S* України|статт\S+ 17 закону|як джерело права|заявни(?:к|ц)\S* (?:вказ|стверджу|посил)|наведен\S+ (?:вище|доводи)|заявни[кц]|не бачить|^\W*зважаючи|правовим пуризмом|такого графіка|у подальшому до реального|(?:ТОВ|ПАТ|АТ|КП|ДП) [«\"]",
    re.I,
)
START = re.compile(r"^\W*(?:(?:в|у) (?:цьому|такому|зв.язку|вказан|зазначен|наведен|згадан)|(?:при|поряд з|разом (?:з|із)) ц?|це|цей|ця|ці|цього|він|вона|вони|воно|їх|його|її|такий|така|таке|такі|останн|зазначен|вказан|наведен|тому|а |але |або |та |і |й |що |як[аиіе]й? |яких|якого|якої|аналогічн|подібн|відповідно до (?:статті|пункту|частини) \d+\s*$)", re.I)
# «ЄСПЛ у своїй практиці неодноразово зазначав, що …» — далі сама теза
SAYS = re.compile(
    r"^.{0,260}?(?:ЄСПЛ|Європейськ\S+ суд\S*(?: з прав людини)?|Суд)\b[^.;]{0,200}?(?:зазнач\S+|вказ\S+|наголо\S+|підкресл\S+|констат\S+|нагад\S+|дійш\S+ (?:до )?висновк\S+|виснову\S+|вважа\S+|визна(?:в|ла|є)|звер\S+ увагу|роз.ясни\S+|постанов\S+|сформул\S+|виклал|висловив\S*|повтор\S+|встановив|тлумачит\S*|виходить з)[^.;:]{0,120}?(?:,?\s*(?:на те|про те|з того|такого|наступного)?,?\s*(?<![а-яіїєґ])що:?\s+|:\s*)",
    re.I,
)


def key(s: str) -> str:
    """Назва справи для порівняння: без лапок, номера й відмінностей апострофа"""
    s = re.sub(r"\b(?:справ[аиі]|проти російської федерації)\b", lambda m: "проти росії" if "рос" in m[0].lower() else "", clean(s).lower())
    return re.sub(r"[^а-яіїєґa-z0-9]+", " ", s).strip()


STATES = {
    "УКРАЇН": "UKR", "РОСІ": "RUS", "ПОЛЬЩ": "POL", "НІМЕЧ": "DEU", "ГЕРМАНІ": "DEU", "ФРАНЦ": "FRA", "ІТАЛІ": "ITA", "ІСПАНІ": "ESP", "АВСТРІ": "AUT", "БЕЛЬГ": "BEL", "БОЛГАР": "BGR", "РУМУН": "ROU", "МОЛДОВ": "MDA",
    "ТУРЕЧЧ": "TUR", "ГРЕЦ": "GRC", "ФІНЛЯНД": "FIN", "ШВЕЦІ": "SWE", "ШВЕЙЦАР": "CHE", "НІДЕРЛАНД": "NLD", "ІРЛАНД": "IRL", "ІСЛАНД": "ISL", "НОРВЕГ": "NOR", "ДАНІ": "DNK", "ЛАТВІ": "LVA", "ЛИТВ": "LTU", "ЕСТОНІ": "EST",
    "ХОРВАТ": "HRV", "СЛОВЕН": "SVN", "СЛОВАЧЧ": "SVK", "СЛОВАЦЬК": "SVK", "ЧЕСЬК": "CZE", "ЧЕХІ": "CZE", "УГОРЩИН": "HUN", "СЕРБІ": "SRB", "ПОРТУГАЛ": "PRT", "ГРУЗІ": "GEO", "ВІРМЕН": "ARM", "АЗЕРБАЙДЖ": "AZE", "АЛБАН": "ALB",
    "КІПР": "CYP", "МАЛЬТ": "MLT", "ЛЮКСЕМБУРГ": "LUX", "МАКЕДОН": "MKD", "БОСНІ": "BIH", "ЧОРНОГОР": "MNE", "КОРОЛІВСТВ": "GBR", "БРИТАНІ": "GBR", "ЛІХТЕНШТ": "LIE", "САН-МАРИНО": "SMR", "МОНАКО": "MCO",
}  # fmt: skip


def state(name: str) -> str:
    tail = name.upper().rpartition("ПРОТИ ")[2].replace("КОЛИШНЬОЇ ЮГОСЛАВСЬКОЇ ", "")
    return next((c for x, c in STATES.items() if x in tail), "")


LAT = dict(zip("абвгґдеєжзиіїйклмнопрстуфхцчшщьюя", "a b v g g d e e z z i i i i k l m n o p r s t u f h c c s s _ u a".split()))


def skeleton(s: str) -> str:
    """Приголосні назви латиницею — щоб порівняти «Руїс Торіха» з RUIZ TORIJA"""
    s = re.sub(r"\b(?:та інш\S*|і інш\S*|and others|проти .*|v\. .*|case of|affaire|c\. .*)", " ", s.lower())
    s = "".join(LAT.get(c, c) for c in unicodedata.normalize("NFKD", s.replace("й", "і").replace("ї", "і")) if not unicodedata.combining(c))
    for a, b in (("sh", "s"), ("ch", "c"), ("zh", "z"), ("kh", "h"), ("ts", "c"), ("ck", "k"), ("ph", "f"), ("th", "t"), ("w", "v"), ("x", "ks"), ("q", "k"), ("j", "z"), ("g", "h"), ("z", "s"), ("c", "k")):
        s = s.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[^a-z]|[aeiouy]", "", s))


def same_case(name: str, doc: str) -> float:
    """Наскільки українська назва схожа на назву з HUDOC"""
    return difflib.SequenceMatcher(None, skeleton(name), skeleton(doc)).ratio()


def mentions(p: str) -> list[tuple[int, int, str, str]]:
    """Згадки справ ЄСПЛ в абзаці: (початок, кінець, назва, номер заяви або «»)"""
    found = list(NAME.finditer(p))
    out = []
    for n, m in enumerate(found):
        stop = found[n + 1].start() if n + 1 < len(found) else len(p)
        near = p[m.end() : min(stop, m.end() + 200)]
        a = APP.search(near)
        out.append((m.start(), m.end(), clean(m[1]) + (" " + re.sub(r"[()]", "", m[2]) if m[2] else ""), f"{a[1]}/{a[2]}" if a and re.search(r"заяв|№", near[: a.start()]) else ""))
    return out


# «Суд враховує, що, як неодноразово вказував ЄСПЛ, …», «Згідно з практикою ЄСПЛ …» — теза далі
AHEAD = re.compile(
    r"^\W*(?:(?:Верховний )?Суд (?:також )?(?:враховує|зважає|бере до уваги)\S*,? (?:на те, )?що,? )?(?:як (?:\S+ ){0,2}(?:вказував|зазначав|наголошував) (?:ЄСПЛ|Європейськ\S+ суд\S*(?: з прав людини)?)(?: \([^)]*\))?, )"
    r"|^\W*(?:згідно з|відповідно до) (?:\S+ )?практик\S+ (?:ЄСПЛ|Європейськ\S+ суд\S*(?: з прав людини)?)(?: \([^)]*\))?,? "
    r"|^\W*(?:прецедентна |усталена |стала )?практика (?:ЄСПЛ|Європейськ\S+ суд\S*(?: з прав людини)?)(?: \([^)]*\))? виходить з того, що,? ",
    re.I,
)
# зв'язки з попереднім реченням, яких немає в позиціях ВС
GLUE = re.compile(r"^\W*(?:іншими словами|інакше кажучи|до того ж|причому|виходячи з практики ЄСПЛ|у свою чергу|у цьому зв.язку|насамперед),?\s+", re.I)
# про який принцип чи обов'язок мова, було сказано раніше
LOOSE = re.compile(r"^(?:\S+ ){0,4}(?:цього|цьому|цих|цій|цієї|ця|цей|цим) (?:принцип|обов.язк|прав|презумпц|вимог|концепц|виняток)|^\W*(?:воно|він|вона|вони)\b|ця презумпц|^\W*\(…\)|^\W*саме такими|\bзгідно з його\b|статтею 41 Конвенції він", re.I)
# зрозуміло, але гірше: відсилання до неназваного «він», скорочення «(далі — …)»
WEAK = re.compile(r"\b(?:його|її) (?:устален|практик)|\(далі|inter alia|\bst\b", re.I)


def tidy(s: str) -> str:
    s = re.sub(r"^\W*(?:\d{1,3}(?:\.\d{1,3})*\.?\)?\s+)", "", s)
    s = re.sub(r"^.{0,200}?(?:зокрема|також|крім того|отже|так|водночас|разом з тим|при цьому),\s+(?=ЄСПЛ|Європейськ|Суд )", "", s, count=1, flags=re.I)
    s = GLUE.sub("", s, 1)
    s = AHEAD.sub("", AHEAD.sub("", SAYS.sub("", s, 1), 1), 1)
    s = SAYS.sub("", GLUE.sub("", LINK.sub("", INTRO.sub("", s, 1), 1), 1), 1)
    s = TAG.sub(lambda m: "" if re.search(r"проти|рішення|заяв|пункт|\bпп?\. ?\d|див|mutatis|§", m[0], re.I) else m[0], s)
    s = re.sub(r"\s+([.,;:])", r"\1", clean(s)).strip(" ;,–—-.")
    if s.count("«") != s.count("»"):
        s = s.replace("«", "").replace("»", "")
    if s.count('"') % 2:
        s = s.replace('"', "")
    s = s.strip(" ;,–—-.")
    return s[:1].upper() + s[1:] + "." if s else ""


def usable(s: str) -> bool:
    return 80 <= len(s) <= 900 and not BAD.search(s) and not START.match(s) and not LOOSE.search(s) and " проти " not in s and s.count("(") == s.count(")") and not re.search(r"(?::| та| і| що| в| у| від)\.$", s) and not re.match(r"^\W*(?:від \d|рішенн|справ)", s, re.I)


def theses(text: str) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """Згадані справи [(назва, заява)] і тези, які рішення наводить рівно з однієї справи ЄСПЛ [(назва, заява, теза)]"""
    cited, out = [], []
    for p in paragraphs(text):
        if " проти " not in p:
            continue
        here = mentions(p)
        cited += [(n, a) for _, _, n, a in here]
        if not here or not COURT.search(p):
            continue
        ss = sentences(p)
        for j, s in enumerate(ss):
            who = mentions(s)
            if len({key(n) for _, _, n, _ in who}) != 1:
                continue
            name, app = who[0][2], next((a for *_, a in who if a), "")
            # 1) «У рішенні у справі «X проти Y» ЄСПЛ зазначив, що Z»
            tail = s[who[-1][1] :]
            m = LEAD.search(tail)
            if m and len(tail) - m.end() > 60:
                t = tail[m.end() :]
                k = j + 1
                while k < len(ss) and t.count("«") > t.count("»") and len(t) < 900:
                    t += " " + ss[k]
                    k += 1
                out.append((name, app, tidy(t)))
                continue
            # 2) «Z (рішення у справі «X проти Y», заява № …)» — посилання в кінці речення
            g = next((g for g in TAG.finditer(s) if g.start() <= who[0][0] < g.end()), None)
            if g and len(s[g.end() :].strip(" .;,»")) < 4:
                head = s[: g.start()]
                if len(head) < 60 and j:  # посилання окремим реченням — теза перед ним
                    head = ss[j - 1] if not mentions(ss[j - 1]) else ""
                out.append((name, app, tidy(head)))
    return cited, [(n, a, t) for n, a, t in out if usable(t)]


def choose(found: list[tuple[int, str, str]], limit: int = 4, least: int = 3) -> list[tuple[str, int, int]]:
    """found: (id рішення, номер справи, теза) → [(теза, id найсвіжішого рішення з нею, у скількох справах)]"""
    exact: dict[str, dict] = {}
    for i, case, t in found:
        r = exact.setdefault(flat(t), {"t": t, "ids": set(), "cases": set()})
        r["ids"].add(i)
        r["cases"].add(case)
    groups: list[dict] = []
    for f, r in sorted(exact.items(), key=lambda x: (-len(x[1]["cases"]), len(x[0]), x[0])):
        g, w = grams(r["t"]), set(words(r["t"]))
        if len(g) < 7:
            continue
        near = next((x for x in groups if len(g & x["g"]) >= 0.5 * min(len(g), len(x["g"])) or len(w & x["w"]) >= 0.65 * min(len(w), len(x["w"]))), None)
        if near:
            near["cases"] |= r["cases"]
            if WEAK.search(near["t"]) and not WEAK.search(r["t"]):
                near.update(t=r["t"], id=max(r["ids"]))
        else:  # представляє групу найуживаніше формулювання
            groups.append({"t": r["t"], "g": g, "w": w, "cases": set(r["cases"]), "id": max(r["ids"])})
    good = sorted((x for x in groups if len(x["cases"]) >= least), key=lambda x: (-len(x["cases"]), x["t"]))
    return [(x["t"], x["id"], len(x["cases"])) for x in good[:limit]]


def similar(a: str, b: str) -> bool:
    """Та сама назва справи в іншому написанні («Руїз Торія» — «Руїс Торіха»), держава однакова"""
    (x, _, _), (y, _, _) = a.partition(" проти "), b.partition(" проти ")
    return state(a) == state(b) and difflib.SequenceMatcher(None, x, y).ratio() >= 0.72


class Cases:
    """Якій справі ЄСПЛ належить згадка. ВС часом помиляється в номері заяви або не пише його, тож номер приймаємо, лише коли він справді належить цій назві"""

    def __init__(self, pairs, known: dict[str, tuple[str, str]], extra: dict[str, str], least: float = 0.5):
        """known: заява → (держава, назва в HUDOC); extra: назва → заява, перевірені вручну"""
        by_app: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        self.total = collections.Counter()
        for n, a in pairs:
            self.total[key(n)] += 1
            if a in known and state(n) in known[a][0] and same_case(n, known[a][1]) >= least:
                by_app[a][key(n)] += 1
        self.owner = {a: c.most_common(1)[0][0] for a, c in by_app.items()}
        self.names = {}  # назва → її заява
        for a, c in sorted(by_app.items(), key=lambda x: sum(x[1].values())):
            for n in c:
                if similar(n, self.owner[a]) and (n not in self.names or c[n] >= by_app[self.names[n]][n]):
                    self.names[n] = a
        self.names.update({key(n): a for n, a in extra.items() if a in known})
        self.cache: dict[str, str | None] = {}

    def find(self, name: str, app: str) -> str | None:
        k = key(name)
        if app in self.owner and similar(k, self.owner[app]):
            return app
        if k not in self.cache:
            hit = self.names.get(k)
            if not hit:
                near = {self.names[x] for x in self.names if similar(k, x) and difflib.SequenceMatcher(None, k, x).ratio() >= 0.9}
                hit = near.pop() if len(near) == 1 else None
            self.cache[k] = hit
        return self.cache[k]
