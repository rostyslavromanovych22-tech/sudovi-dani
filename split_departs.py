#!/usr/bin/env python3
"""
Від яких своїх висновків Верховний Суд відступив.

Відступати від висновку Верховного Суду можуть лише Велика Палата, об'єднана палата й судова палата касаційного суду, тому рішення
звичайних колегій не враховуємо: вони відступ лише переказують або просять про нього. Беремо тільки речення, де суд сам заявляє про
відступ («Велика Палата відступає від висновку…», «вважає за необхідне відступити…»), і лише ті постанови, які в цьому реченні названо
за датою й номером справи та які є в базі. Прохання сторони, доводи колегії, що передала справу, і відмову відступити не рахуємо.

Друге джерело — пізніші рішення ВС: «Велика Палата у постанові від … у справі № … відступила від висновку, викладеного в постанові від …».
Воно доповнює перше там, де сам суд висловився незвично («погоджується з доводами колегії», «відступає від нього»).

Кандидатів дає сам пошуковий індекс (слово «відступ»), тож читаємо не всі тексти, а кожен десятий.

Вхід — бази практики (split_practice.py): meta.json, docs.json, m/, i/<файли зі словом «відступ»>.
Результат (гілка practice-departs):
  d.json       {q: [речення про відступ], b: {id рішення, що відступило: [справа, РРРРММДД, суд, файл]},
                t: {id постанови: [[id рішення, 1 — лише уточнило висновок, номер речення, id рішення, яке про це пише (0 — воно саме)], ...]}}
  seen.json    номери вже прочитаних кандидатів
  told.json    перекази відступів з інших рішень (частина рішень, про які йдеться, може з'явитися в базі пізніше)
  meta.json    {targets, by, seen, generated}

Запуск: python3 split_departs.py <prev_dir> <out_dir> <назва=папка бази>... [--minutes 100] [--texts <папка .rtf.gz>]
"""
import argparse
import collections
import datetime
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

from split_cites import CASE, FILES, SINCE, case_key, doc_case, refs
from split_practice import dump, fetch, load, rtf_text, shard

STEMS = ["відступ", "відступа", "відступаюч", "відступив"]
QUOTE = 420

SPLIT = re.compile(r"(?<![\s(]ст)(?<![\s(]п)(?<![\s(]ч)(?<![\s(]р)(?<![\s(]м)(?<![\s(]абз)(?<![\s(]див)(?<![\s.][А-ЯІЇЄҐ])[.;]\s+(?=[«\"(]?[А-ЯІЇЄҐ])")
# суд говорить про себе: у Великої Палати — «Велика Палата», у палати касаційного суду — «об'єднана палата», «Верховний Суд», «Суд»
SELF_GRAND = re.compile(r"\bвелика палата\b|\bвп вс\b|\bвона\b", re.I)
SELF_JOINT = re.compile(r"об.єднана палата|судова палата|\bпалата\b|верховний суд\b|\bсуд\b|об.єднаної палати|\bоп \S{3} вс\b|\bвона\b", re.I)
FOREIGN = re.compile(r"касаційн\S+ (?:цивільн|господарськ|адміністративн|кримінальн)\S+ суд|\bк[цгак]с вс\b|колегі\S+ суддів|апеляційн\S+ (?:\S+ )?суд|суд\S* (?:першої|попередн)|об.єднан\S+ палат|судов\S+ палат", re.I)
MUST = r"(?:за (?:необхідне|доцільне|можливе|потрібне)|необхідн\S+|доцільн\S+|потрібн\S+|слід|треба|потреб\S+|підстави|наявн(?:ість|ості) (?:\S+ )?підстав|має|повинн?а|вирішила|дійшла)"
NOW = re.compile(r"(?<!не )\bвідступає\b(?= |,)", re.I)
WILL = re.compile(MUST + r"[^.;]{0,90}?\bвідступ(?:ити|у|лення)\b", re.I)
FROM = re.compile(r"^[^.;]{0,120}?\bвід\s+(?!\d)|^\s*шляхом конкретизації|^\s*:\s*$", re.I)
# «…, від них слід відступити»
FROM_BEFORE = re.compile(r"\bвід (?:них|нього|неї|(?:цих|цього|таких|такого) (?:правов\S+ )?висновк\S+) (?:\S+ ){0,3}$", re.I)
# чужі слова й загальні правила
OTHER = re.compile(
    r"якщо так|якщо ця|якщо вон|у разі,? (?:коли|якщо)|\bпереда(?:є|в|ла|но|н[аоі]|ючи|вши|ння|ч)|скаржни|заявни|касатор|(?:позивач|відповідач|прокур|кредитор|боржник)\S* (?:\S+ )?(?:вваж|зазнач|проси|посила|доводи|наполяг)"
    r"|касаційн\S+ скар|у скарзі|клопотан|вважа(?:в|ла|ли)\b|зазнача(?:в|ла)\b|зазначи(?:в|ла|вши)\b|вказа(?:в|ла|но|вши)\b|послав|поклика|мотивован|мотивува(?:в|ла|ли)(?!льн)|обґрунт\S+ тим|на обґрунтування|просит|на думку|на переконання|бул[оаи] (?:зазначен|вказан)|зазначені підстави|посилається|з доводами|не означає|незалежно від того|^\W*(?:[\d.]+\s*)?вважає"
    r"|аналізу|вважаючи|вбача(?:в|ла|ли)\b|зазнача(?:є|ють) про|відхиля|чи (?:необхідно|потрібно|слід)|(?:^|[.»] )\W*(?:[\d.]+\s*)?необхідність відступ|питання необхідн|з.ясуван|може дійти|\bдоводи\b|вказує|обґрунтован(?:ість|ості)|розгляда(?:є|ючи) (?:питання|підстави)|вирішуючи питання|щодо (?:наявності |питання |необхідності |підстав |можливості |доцільності ){1,3}(?:для )?відступ|питання (?:про|щодо)[^.;]{0,40}відступ|міркуван|відступил"
    r"|частин\S+ (?:першої|другої|третьої|четвертої|п.ятої) статті (?:302|303|346|347|403|404|434)",
    re.I,
)
# «погоджується з доводами колегії суддів щодо наявності підстав для відступу від…»
AGREE = re.compile(r"(?:велика палата|\bвп вс|об.єднана палата|судова палата)[^;]{0,120}?(?<!не )\bпогоджується з[^;]{0,200}?(?:необхідн|наявн|підстав|потреб)[^;]{0,60}відступ\S+$", re.I)
# інше рішення ВС розповідає про відступ
TOLD = re.compile(r"(?:Велика Палата|Великою Палатою|ВП ВС|[Пп]алата|ОП \S{3} ВС)[^;]{0,400}?\bвідступила(?: \S+){0,3}? від (?:\S+ ){0,16}?(?:висновк|позиц|підход)", re.S)
OTHER_TOLD = re.compile(r"скаржни|касатор|заявни|(?:позивач|відповідач|прокур)\S* (?:\S+ )?(?:вваж|зазнач|проси|посила|вказ)|касаційн\S+ скар|на думку|^\W*(?:[\d.]+\s*)?(?:зазнач|вказ|вважа|посила)", re.I)
TOLD_CUT = re.compile(r"\b(?:зазначивши|вказавши|сформулювавши|зазначила|та дійшла|та вказала|та сформулювала|і дійшла|і вказала|і сформулювала|виклавши)\b", re.I)
# «відступає не від рішення, а від висновку», «відступає лише за наявності» — загальні слова
GENERAL = re.compile(r"якщо так|якщо ця|якщо вон|у разі,? (?:коли|якщо)|відступає не від|а не від (?:судов|постанов|конкретн|рішен)|формулюючи відступ|відступ\S* від (?:яких|якого|якої) бул|в обґрунтування необхідн|лише за наявності|може відступ|керується підход|повин(?:ен|на|ні) мати|має мати", re.I)
# суд називає себе й заявляє прямо — решта речення вже не важлива
PLAIN = re.compile(r"(?:велика палата|\bвп вс|об.єднана палата|судова палата)[^;]{0,400}?(?:\bвідступає|\bвважає (?:(?:за )?\S+ )?(?:частково )?відступити|дійшла (?:до )?висновку,? (?:про|що є) (?:необхідність|наявність|потребу|підстав\S*)[^;]{0,60}відступ\S+)$", re.I)
# «рішення про передачу палата мотивувала необхідністю відступити» — це ще не відступ; прибирає й уже записані такі речення
RETOLD = re.compile(r"мотивува(?:в|ла|ли)(?!льн)[^.;]{0,80}відступ", re.I)
# відмова: «підстав для відступу немає», «не вбачає необхідності відступити»
NO = re.compile(
    r"(?:\bне|\bнема\S*|\bвідсутн\S+|\bбез|\bжодн\S+)\s[^.;,]{0,70}(?:відступ|підстав|необхідн|потреб[иу]\b)|(?<!наявність )(?<!наявність достатніх )(?<!наявності )\bпідстав\b|чи (?:є|наявні|існу)",
    re.I,
)
NO_AFTER = re.compile(r"\bнемає\b|\bвідсутн|не вбача|не встанов|не навед|не знаход", re.I)
# іменник «відступ» без присудка — це ще не рішення: «посилання на необхідність відступу»
FIRM = re.compile(r"наявні|існу\S+|\bє (?:\S+ )?підстав|[ву]бача\S+|дійшл|дійшов|доходить|приходить|виника\S+|вважає|свідчить", re.I)
YES = re.compile(r"наявн|(?:є|існують|вбачає) (?:\S+ )?підстав|за (?:необхідне|доцільне|потрібне)|необхідно|\bслід\b|\bтреба\b", re.I)
CUT = re.compile(r"\b(?:натомість|водночас|однак|проте|разом з тим|оскільки|погоджу\S+|підтверджу\S+|узгоджу\S+|з урахуванням|на користь|аналогічн\S+ до|відповідно до (?:висновк|правов)|врахову\S+|яка передбач\S+)", re.I)
BACK = re.compile(r"\bвід (?:якого|якої|яких)\b", re.I)
THIS = re.compile(r"\bвід (?:\S+ ){0,2}?(?:цього|цих|цієї|дан(?:ого|их|ої)|наведен\S+|зазначен\S+|вказан\S+|вищевказан\S+|вищенаведен\S+|вищезазначен\S+|згадан\S+|такого|таких|такої)\b|\b[ув] (?:цих|цій|вказан\S+|зазначен\S+|наведен\S+|згадан\S+|вищевказан\S+|вищезазначен\S+|вищенаведен\S+) (?:\S+ )?(?:постанов|рішенн|справ)|\bвід (?:нього|неї|них)\b", re.I)
MANY = re.compile(r"\b(?:цих|наведених|зазначених|вказаних|вищевказаних|вищенаведених|вищезазначених|згаданих|таких|них)\b", re.I)
CLARIFY = re.compile(r"конкретиз|уточн", re.I)
NUMBER = re.compile(r"\s*((?:\d{1,3}\.)+)")
LIST = re.compile(r"^\s*(?:[-–—•*]|\(?[а-яіїєґ\d]{1,2}[).]|(?:у |в )?постанов)", re.I)


def composition(text: str, court: str) -> bool:
    """Чи може цей склад суду відступати від висновку Верховного Суду"""
    if court.startswith("Велика"):
        return True
    head = re.sub(r"\s+", " ", text[:6000]).lower().replace("`", "'").replace("’", "'")
    m = re.search(r"у складі\s*:?\s*(?:суддів\s+)?(.{0,60})", head)
    head = head[: head.find("розглянув")] if "розглянув" in head else head[:2500]
    if re.search(r"\b(?:об'єднана|судова) палата\b", head):  # «Судова палата з розгляду справ щодо податків…: головуючий…»
        return True
    return bool(m) and any(
        re.match(r"(?:суддів )?(?:об'єднаної палати|(?:постійної )?судової палати|\S+ судової палати|палати)", x) for x in re.findall(r"у складі\s*:?\s*(.{0,60})", head)
    )


def sentences(par: str) -> list[str]:
    out, at = [], 0
    for m in SPLIT.finditer(par):
        out.append(par[at : m.start() + 1])
        at = m.end()
    return [*out, par[at:]]


def named(part: str, own: str, dated: dict[str, set[str]]) -> list[str]:
    """Постанови, названі у фразі. Номер без дати приймаємо, якщо в тексті ця справа згадана з однією датою"""
    got = refs(part, own)
    have, mine = {x.split("|")[0] for x in got}, {case_key(x) for x in CASE.findall(own)}
    for c in map(case_key, CASE.findall(part)):
        if c not in have and c not in mine and len(dated.get(c, ())) == 1:
            have.add(c)
            got.append(f"{c}|{next(iter(dated[c]))}")
    return got


def shorten(quote: str, s: str, at: int) -> str:
    """Довге речення починаємо незадовго до самих слів про відступ"""
    if len(quote) <= QUOTE:
        return quote
    at += quote.rfind(s)
    a = quote.find(" ", at - 120) + 1 if at > 160 else 0
    b = quote.rfind(" ", 0, a + QUOTE) if len(quote) > a + QUOTE else len(quote)
    return ("… " if a else "") + quote[a:b].rstrip() + (" …" if b < len(quote) else "")


def claims(before: str, grand: bool, late: bool) -> bool:
    """Чи сам цей склад суду каже про відступ. Якщо суд у реченні не названо — лише в мотивувальній частині"""
    last = lambda r: max((m.start() for m in r.finditer(before)), default=-1)
    me, they = last(SELF_GRAND if grand else SELF_JOINT), last(FOREIGN)
    if me < 0 and re.match(r"[а-яіїєґ]", before) and not before.rstrip().endswith("вважає"):  # уривок речення: хто це каже, невідомо
        return False
    if not grand:
        if re.search(r"колегі\S+ суд\S*[^;]{0,60}$", before, re.I) and not SELF_JOINT.search(before[: re.search(r"колегі", before, re.I).start()]):
            return False
        return me >= 0 and not re.search(r"колегі|апеляційн|першої інстанції", before, re.I) or (me < 0 and they < 0 and late)
    return late if me < 0 and they < 0 else me >= they


def departures(text: str, own: str, grand: bool) -> list[tuple[str, int, str]]:
    """[(«номер|дата» постанови, від якої відступлено, 1 — лише уточнено, речення)]"""
    text = re.sub(r"\bзі справ(?=[иі] №)", "у справ", re.sub(r"(справі )(?=\d+/\d+/\d)", r"\1№ ", text))
    pars = [re.sub(r"\s+", " ", p).strip() for p in text.split("\n")]
    joined: list[str] = []
    for p in filter(None, pars):
        # номер справи часом переноситься в новий абзац: «…від 21 лютого 2020 року у справі» / «№ 182/3593/17…»
        if joined and (p[0] == "№" or re.search(r"(?:справі|справах|№|від|постанові)$", joined[-1])):
            joined[-1] += " " + p
        else:
            joined.append(p)
    pars = joined
    dated = collections.defaultdict(set)
    for x in refs(" ".join(pars), own):
        c, d = x.split("|")
        dated[c].add(d)
    out = {}
    for n, p in enumerate(pars):
        if "відступ" not in p.lower():
            continue
        ss = sentences(p)
        for j, s in enumerate(ss):
            m = NOW.search(s) or WILL.search(s)
            if not m or GENERAL.search(s) or not (FROM.search(s[m.end() :]) or BACK.search(s) or FROM_BEFORE.search(s[: m.start()])):
                continue
            head, tail = s[: m.end()], s[m.end() :]
            if AGREE.search(head):
                if NO.search(tail[:0] or head[-120:]):
                    continue
            elif PLAIN.search(head):
                if re.search(r"\bвідсутн|\bнемає\b|\bне (?:вбач|вважає|знаход|бачить)", head[-160:], re.I):
                    continue
            elif OTHER.search(head) or NO.search(head) or (m.re is WILL and not YES.search(head) and NO_AFTER.search(tail)):
                continue
            if not AGREE.search(head) and not claims(s[: m.start()], grand, m.re is WILL and n > len(pars) * 0.45):
                continue
            cut = CUT.search(tail)
            got = named(tail[: cut.start()] if cut else tail, own, dated)
            if re.search(r"відступ(?:у|лення)$", head, re.I) and not (AGREE.search(head) or PLAIN.search(head) or FIRM.search(head)):
                continue
            quote, item = s, {}  # item — пункт переліку після «…, а саме:», він і є цитатою
            if not got and j == len(ss) - 1 and s.rstrip().endswith(":"):
                k = n + 1
                mine = NUMBER.match(p)
                while k < len(pars) and k <= n + 25 and LIST.match(pars[k]):
                    its = NUMBER.match(pars[k])
                    if mine and its and not its[1].startswith(mine[1]):
                        break  # після «49.2» пішов пункт «50» — перелік закінчився
                    for x in named(pars[k], own, dated):
                        got.append(x)
                        item.setdefault(x, NUMBER.sub("", pars[k], 1).strip())
                    k += 1
            if not got and re.search(r"\bв останній\b", tail):
                got = named(head, own, dated)[-1:]
            if not got and BACK.search(s):
                got = named(s[: m.start()], own, dated)
            # «від цього висновку, викладеного в постанові Верховного Суду України від …» — названо іншу, не з нашої бази
            named_here = re.search(r"постанов\S*[^;]{0,120}? від \d", tail[: cut.start()] if cut else tail)
            if not got and not named_here and (THIS.search(s[m.start() :]) or FROM_BEFORE.search(s[: m.start()])):
                # «відступає від цього висновку»: постанову названо щойно перед цим
                for prev in [s[: m.start()], *reversed(ss[:j]), pars[n - 1] if n else ""][:4]:
                    got = named(prev, own, dated)
                    if len(got) > 1 and s.startswith(prev) and not MANY.search(s):
                        got = []
                    if got:
                        got = got if len(got) == 1 or MANY.search(s[m.start() :]) or re.search(r"\bвід (?:них|цих|таких)\b", s[: m.start()]) else []
                        quote = f"{prev} {s}" if len(prev) < 500 and not s.startswith(prev) else s
                        break
            for x in got:
                old = out.get(x)
                kind = int(bool(CLARIFY.search(s)))
                if not old or old[0] > kind:
                    out[x] = (kind, shorten(item[x], item[x], 0) if x in item else shorten(quote, s, m.start()))
    return [(x, *v) for x, v in out.items()]


def told(text: str, own: str) -> list[tuple[str, str, int, str]]:
    """[(«номер|дата» рішення, що відступило, «номер|дата» постанови, 1 — лише уточнено, речення)]"""
    out = []
    pars = text.split("\n") if "відступила" in text else []
    for p in pars:
        if "відступила" not in p:
            continue
        for s in sentences(re.sub(r"\s+", " ", p).strip()):
            m = TOLD.search(s)
            if not m or GENERAL.search(s) or re.search(r"\bне відступ|\bчи\b|якщо", s[: m.end()], re.I) or OTHER_TOLD.search(s[: m.end()]):
                continue
            by, tail = refs(s[: m.end()], ""), s[m.end() :]
            cut = min((x.start() for x in (CUT.search(tail), TOLD_CUT.search(tail)) if x), default=len(tail))
            if len(by) != 1:
                continue
            for x in refs(tail[:cut], ""):
                if x != by[0] and x.split("|")[1] < by[0].split("|")[1]:
                    out.append((by[0], x, int(bool(CLARIFY.search(s[: m.end() + cut]))), shorten(s, s, m.start())))
    return out


def read(args):
    raw, own, court = args
    try:
        text = rtf_text(raw)
        return departures(text, own, court.startswith("Велика")) if composition(text, court) else [], told(text, own)
    except Exception:
        return None


def main():
    if sys.argv[1:] == ["--shards"]:  # з папки бази: які файли індексу потрібні
        n = load(".", "meta.json", None)["shards"]
        print(*sorted({f"/i/{shard(w) % n}.json" for w in STEMS}))
        return
    ap = argparse.ArgumentParser()
    ap.add_argument("prev")
    ap.add_argument("out")
    ap.add_argument("bases", nargs="+", help="назва=папка: cur=b/cur 2025=b/2025")
    ap.add_argument("--minutes", type=float, default=100, help="скільки часу читати нові тексти; решта — наступного разу")
    ap.add_argument("--texts", help="кеш текстів; разом із --cached-only — для перевірки")
    ap.add_argument("--cached-only", action="store_true")
    a = ap.parse_args()

    by_id, by_key, cand = {}, collections.defaultdict(set), {}
    for x in a.bases:
        name, path = x.split("=", 1)
        meta, docs = load(path, "meta.json", None), load(path, "docs.json", None)
        info = [r for p in range(0, meta["n"], meta["page"]) for r in load(path, f"m/{p // meta['page']}.json", [])]
        if not meta["n"] == len(docs["id"]) == len(info):
            sys.exit(f"ERROR: база {name} неповна")
        for i, d, c, r in zip(docs["id"], docs["d"], docs["c"], info):
            by_id.setdefault(i, (r[0], r[3], d, meta["courts"][c]))
            by_key[f"{doc_case(r[0])}|{d}"].add(i)
        for w in STEMS:
            words = load(path, f"i/{shard(w) % meta['shards']}.json", None)
            if words is None:
                sys.exit(f"ERROR: у базі {name} немає файла зі словом «{w}»")
            at = -1
            for v in words.get(w, []):
                at += v >> 2
                i = docs["id"][at]
                cand[i] = max(cand.get(i, 0), v & 3)
    # одна згадка — це або відступлення права вимоги, або переказ; суд, який відступає, пише про це кілька разів
    cand = {i for i, f in cand.items() if f or by_id[i][3].startswith("Велика")}

    done = load(a.prev, "d.json", {"q": [], "t": {}})
    seen = set(load(a.prev, "seen.json", []))
    had = load(a.prev, "meta.json", {}).get("seen", 0)
    if len(seen) != had:
        sys.exit(f"ERROR: попередні дані пошкоджено: {len(seen)} != {had}")
    found = collections.defaultdict(dict)  # постанова -> {рішення, що відступило: (уточнення, речення)}
    for j, rows in done["t"].items():
        for i, kind, q, src in rows:
            if RETOLD.search(done["q"][q]):
                continue
            found[int(j)][i] = (kind, done["q"][q], src)
    later = [tuple(x) for x in load(a.prev, "told.json", [])]  # перекази: рішення, про яке йдеться, може з'явитися в базі пізніше

    todo = sorted(cand - seen, key=lambda i: (not by_id[i][3].startswith("Велика"), -by_id[i][2]))
    cache = lambda i: os.path.join(a.texts, f"{i}.rtf.gz") if a.texts else None
    if a.cached_only:
        todo = [i for i in todo if os.path.exists(cache(i))]
    stop, bad, lost = time.time() + a.minutes * 60, 0, 0
    with ThreadPoolExecutor(int(os.environ.get("NET_WORKERS", 10))) as net, ProcessPoolExecutor(int(os.environ.get("CPU_WORKERS", 4))) as cpu:
        for s in range(0, len(todo), 400):
            if time.time() > stop:
                break
            part = todo[s : s + 400]
            got = [(i, x) for i, x in zip(part, net.map(lambda i: fetch(FILES % by_id[i][1], cache(i)), part)) if x]
            for (i, _), res in zip(got, cpu.map(read, [(x, by_id[i][0], by_id[i][3]) for i, x in got], chunksize=10)):
                if res is None:
                    continue
                seen.add(i)
                own, others = res
                later += [(i, *x) for x in others]
                for key, kind, quote in own:
                    ids = [j for j in by_key.get(key, ()) if j != i and by_id[j][2] < by_id[i][2]]
                    lost += not ids
                    for j in ids:
                        found[j][i] = (kind, quote, 0)
            miss = sum(i not in seen for i in part)
            bad += miss
            if len(part) >= 100 and miss > len(part) / 2:
                print(f"ERROR: не завантажилося {miss} із {len(part)} текстів", flush=True)
                break  # зроблене зберігаємо, решта — наступного разу
    # власні слова суду, який відступив, важливіші за переказ
    same = lambda i: f"{doc_case(by_id[i][0])}|{by_id[i][2]}"
    extra = 0
    for src, by, key, kind, quote in later:
        givers = by_key.get(by, ())
        for j in by_key.get(key, ()):
            if givers and not any(i in by_id and same(i) == by for i in found[j]):
                known = [i for i in givers if any(i in rows for rows in found.values())]
                found[j][max(known or givers)] = (kind, quote, src)
                extra += 1
    if not found:
        sys.exit("ERROR: жодного відступу не знайдено")

    out = {j: sorted(([i, *v] for i, v in found[j].items() if i in by_id and (not v[2] or v[2] in by_id)), key=lambda r: (-by_id[r[0]][2], -r[0])) for j in sorted(found) if j in by_id}
    out = {j: r for j, r in out.items() if r}
    quotes, by = {}, {}  # одне речення часто стосується десятка постанов
    for rows in out.values():
        for x in rows:
            x[2] = quotes.setdefault(x[2], len(quotes))
            for y in filter(None, (x[0], x[3])):
                i = by_id[y]
                by[y] = [i[0], i[2], i[3], i[1]]
    dump(os.path.join(a.out, "d.json"), {"q": list(quotes), "b": by, "t": out})
    dump(os.path.join(a.out, "told.json"), later)
    dump(os.path.join(a.out, "seen.json"), sorted(seen))
    dump(os.path.join(a.out, "meta.json"), {"targets": len(out), "by": len({x[0] for rows in out.values() for x in rows}), "seen": len(seen), "generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")})
    print(f"departs targets {len(out)} told {extra} seen {len(seen)} bad {bad} left {len(cand - seen)} notinbase {lost}")


if __name__ == "__main__":
    main()
