"""Datos mas recientes que la base resumida de la SEC: XBRL de los 6-K y acciones citadas en los textos."""
import json
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

import docs

XBRLI = "{http://www.xbrl.org/2003/instance}"
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DATE = rf"(?:{MONTHS}) \d{{1,2}}, ?\d{{4}}"
CLASS = r"(?:(?:of|our|the|its|Company’s|Company's|Class [A-C]|common|ordinary|voting|non-voting|stock|shares?)[ ,]+){0,8}"
TWO = re.compile(rf"([\d,]{{5,}}) {CLASS}(?:shares|stock) and ([\d,]{{3,}}) {CLASS}(?:shares|stock)[^.;]{{0,40}}?outstanding", re.I)
ONE = re.compile(rf"([\d,]{{7,}}) (?:and [\d,]{{5,}} )?{CLASS}(?:shares?|stock)[^.;\d]{{0,60}}?outstanding", re.I)
BAD = re.compile(r"preferred|authorized|warrants?|options?|assum|treasury|underlying|issuable|pro forma|after (?:giving|this)|"
                 r"to be outstanding|weighted|restricted|pre-Reverse|would (?:total|be)|available for|maximum", re.I)
FORMS = ("6-K", "8-K", "424B5", "424B4", "424B3", "424B1", "S-1", "S-3", "F-1", "F-3", "PRE 14A", "DEF 14A", "10-Q", "10-K", "20-F", "F-10", "SUPPL")


def _number(x):
    x = x.strip(",").replace(",", "")
    return int(x) if x.isdigit() else 0


def shares_in(text, filed):
    """[(fecha, acciones, frase)] con fecha explicita o frases del tipo 'a fecha de hoy'."""
    text = re.sub(r"\bs hares\b", "shares", " ".join(text.split()))
    out = []
    rec = re.search(rf"({DATE}) \(the [“\"] ?Record Date", text, re.I)
    for rx in (TWO, ONE):
        for m in rx.finditer(text):
            before, after = text[max(0, m.start() - 170):m.start()], text[m.end():m.end() + 90]
            near = before[-70:].rsplit(". ", 1)[-1]
            if re.search(r"post-(?:Reverse|split)", m.group(0) + after[:40], re.I):
                continue  # cifra prevista tras un split que aun puede no haberse aplicado
            if BAD.search(m.group(0)) or BAD.search(near) or re.match(r"\s*(?:after|immediately after|following)", after):
                continue
            a = re.match(rf"[^.;]{{0,45}}?(?:as of|as at|on|at) ({DATE})", after)
            sentence = before.rsplit(". ", 1)[-1]
            b = re.findall(rf"(?:as of|as at|on|at|through)(?: the (?:record date|close of business)(?: of| on)?)? ({DATE})", sentence, re.I) or re.findall(rf"record date.{{0,90}}? was ({DATE})", sentence, re.I)
            if not (a or b) and rec and re.search(r"\b(?:as of|on|at) the Record Date\b", sentence, re.I):
                b = [rec[1]]
            if a or b:
                raw = a.group(1) if a else b[0]
                when = datetime.strptime(re.sub(r", ?", ", ", raw).title(), "%B %d, %Y").date().isoformat()
            elif re.search(r"date (?:hereof|of this)|immediately following|as of today", before + after, re.I):
                when = filed
            else:
                continue
            n = _number(m.group(1)) + (_number(m.group(2)) if rx is TWO else 0)
            if rx is ONE:
                first = {}  # suma las clases citadas en la misma frase: '6,076,338 Class A ..., y 280,752 Class B'
                for num, kind in re.findall(r"([\d,]{3,}) Class ([A-C])\b", sentence + m.group(0)):
                    first.setdefault(kind, _number(num))
                if len(first) > 1:
                    n = sum(first.values())
                elif re.search(r"Class [B-C]\b", m.group(0)):
                    continue  # solo una clase menor: no es el total
            if when <= filed and n >= 10000:
                quote = text[max(0, m.start() - 100):m.end() + 60]
                out.append((when, n, " ".join(quote.split())))
    # 'As of <fecha>, the registrant had N shares of its Class A ... and M shares of its Class B ... outstanding'
    for m in re.finditer(rf"As of ({DATE}),.{{0,60}}? ([\d,]{{6,}}) shares of (?:its |our |the registrant’s )?Class A.{{0,140}}?(?: and|,) ([\d,]{{3,}}) shares of "
                         r"(?:its |our |the registrant’s )?Class B.{0,100}?outstanding", text, re.I):
        when = datetime.strptime(re.sub(r", ?", ", ", m[1]).title(), "%B %d, %Y").date().isoformat()
        if when <= filed:
            out.append((when, _number(m[2]) + _number(m[3]), m[0][:260]))
    # 'Following the issuance ..., the total number of issued and outstanding shares is N'
    for m in re.finditer(r"total number of (?:issued and outstanding (?:common |ordinary )?shares|(?:common |ordinary )?shares (?:issued and )?outstanding) is ([\d,]{7,})\b", text, re.I):
        out.append((filed, _number(m[1]), text[max(0, m.start() - 100):m.end() + 40]))
    # 'The Registrant had outstanding N shares of Class A ..., and M shares of Class B ... as of <fecha>'
    # 'As of the Record Date, there were N shares of Class A ... and M shares of Class B ... outstanding'
    for m in re.finditer(r"(?:had outstanding|As of the Record Date, (?:there were|we had)) ([\d,]{6,}) shares of (?:our )?Class A.{0,90}? and ([\d,]{3,}) shares of "
                         rf"(?:our )?Class B(?:.{{0,90}}? as of ({DATE}))?", text, re.I):
        raw = m[3] or (rec[1] if rec and "Record" in m[0] else None)
        if raw:
            when = datetime.strptime(re.sub(r", ?", ", ", raw).title(), "%B %d, %Y").date().isoformat()
            if when <= filed:
                out.append((when, _number(m[1]) + _number(m[2]), m[0][:260]))
    # Anuncio de reverse split: 'reduce the number of outstanding shares from approximately 2.6 million to ...' (cifra previa al split)
    for m in re.finditer(r"outstanding (?:ordinary |common )?(?:shares|stock)[^.;]{0,120}? from (?:approximately )?([\d,]+(?:\.\d+)?)( million)?(?: shares)? to (?:approximately )?[\d,.]+\d", text, re.I):
        n = round(float(m[1].replace(",", "")) * (1e6 if m[2] else 1))
        before = text[max(0, m.start() - 300):m.start() + 40]  # solo anuncios: si el split ya paso, la cifra previa no vale
        if n >= 10000 and re.search(r"split|consolidation", before, re.I) and re.search(r"\bwill (?:reduce|decrease)", before[-90:] + m[0], re.I):
            on = re.findall(rf"outstanding as of ({DATE})", before, re.I)
            when = datetime.strptime(re.sub(r", ?", ", ", on[-1]).title(), "%B %d, %Y").date().isoformat() if on else filed
            out.append((min(when, filed), n, m[0][:260]))
    # 'As of <fecha>, the ordinary shares issued and outstanding of X comprised of N Class A ..., M Class B ...'
    for m in re.finditer(rf"As of ({DATE})(?: and ({DATE}))?,[^.]{{0,60}}?shares issued and outstanding[^.]{{0,120}}?"
                         r"(?:comprised|consisted|consisting|composed) of ", text, re.I):
        when = max(datetime.strptime(re.sub(r", ?", ", ", d).title(), "%B %d, %Y").date().isoformat() for d in m.groups() if d)
        first = {}
        for num, kind in re.findall(r"([\d,]{3,}) Class ([A-C]) (?:ordinary|common) shares, par", text[m.end():m.end() + 1200]):
            first.setdefault(kind, _number(num))
        if first and when <= filed and sum(first.values()) >= 10000:
            out.append((when, sum(first.values()), text[m.start():m.end() + 120]))
    return out


def after_offering(text, filed):
    """Venta ya firmada con un banco que compra todo: 'to be outstanding immediately after this offering: N shares'."""
    text = " ".join(text.split())
    m = re.search(r"(?:common|ordinary) (?:shares|stock) to be outstanding (?:immediately )?after (?:this|the) offering:? ([\d,]{7,}) shares", text, re.I)
    if not m or not re.search(r"underwriters? (?:has|have) agreed to purchase|underwriting agreement", text, re.I):
        return []
    if re.search(r"at[- ]the[- ]market offering|best[- ]efforts|Subject to Completion", text[:30000], re.I) \
            or re.search(r"assuming (?:the )?(?:sale|maximum|all|we sell)", text[m.start():m.end() + 200], re.I):
        return []  # no se sabe cuantas se venderan
    return [(filed, _number(m[1]), text[max(0, m.start() - 60):m.end() + 60])]


def quarterly(sec_text, sub, since, limit=3):
    """Informes trimestrales dentro de los 6-K: [(fecha de presentacion, url, texto)]. Se reconocen por el tamano o el fin de mes."""
    r, cik, out, used = sub["filings"]["recent"], int(sub["cik"]), [], 0
    floor = max(since, (date.today() - timedelta(days=270)).isoformat())
    for i, form in enumerate(r["form"]):
        filed, rep = r["filingDate"][i], r["reportDate"][i]
        if filed <= floor or used >= limit:
            break
        if form.split("/")[0] != "6-K" or not (r["size"][i] > 600000 or rep < filed and rep[5:] in ("03-31", "06-30", "09-30", "12-31")):
            continue
        used += 1
        base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{r['accessionNumber'][i].replace('-', '')}/"
        try:
            items = json.loads(sec_text(base + "index.json"))["directory"]["item"]
            for name in [x["name"] for x in items if EXHIBIT.search(x["name"])][:4]:
                out.append((filed, base + name, docs.to_text(sec_text(base + name))))
        except Exception:
            continue  # un documento ilegible no impide leer los demas
    return out


def equity_rows(text, filed, known):
    """Cuadro de patrimonio: 'Balance September 30, 2026 107,616,412'. Solo vale si el mismo cuadro repite la cifra que ya consta."""
    text = " ".join(text.split())
    rows = [(datetime.strptime(re.sub(r", ?", ", ", d).title(), "%B %d, %Y").date().isoformat(), _number(n), q) for q, d, n in
            re.findall(rf"(Balance,? (?:at |as at |as of |- )?({DATE}) ([\d,]{{7,}}))(?![\d,])", text, re.I)]
    if not any(n == known for _, n, _ in rows):
        return []
    top = max(d for d, _, _ in rows)
    last = [n for d, n, _ in rows if d == top]
    best = max(set(last), key=lambda n: (last.count(n), n))  # otra tabla puede repetir una sola clase
    return [next(r for r in rows if r[:2] == (top, best))] if top <= filed else []


def balance_cash(text, filed, known):
    """Caja de un balance trimestral. Solo vale si la columna anterior es exactamente la que ya consta en la SEC.
    known: {valor: (fecha, moneda)}. Devuelve {date, unit, cash, invest} o None."""
    text = " ".join(text.split())
    pair = r"(?: \(?(?:Notes? )?\d{1,2}(?:\([a-z]\))?\)?)? \$? ?([\d,]{3,}) \$? ?([\d,]{3,})(?![\d,])"
    for m in re.finditer(r"\bCash(?: and cash equivalents)?" + pair, text):
        now, prev = _number(m[1]), _number(m[2])
        for value, (when, unit) in known.items():
            scale = 1 if prev == value else 1000 if value >= 1e6 and prev == round(value / 1000) else 0
            if not scale or not now:
                continue
            ends = []
            for name, d in re.findall(rf"({MONTHS}) (\d{{1,2}})\b", text[max(0, m.start() - 500):m.start()]):
                for year in (int(filed[:4]), int(filed[:4]) - 1):
                    try:
                        end = datetime.strptime(f"{name} {d} {year}", "%B %d %Y").date().isoformat()
                    except ValueError:
                        break
                    if end < filed:
                        ends.append(end)
                        break
            if not ends or max(ends) <= when:
                continue
            inv = re.match(r"[^\d]{0,12}?(?:Short-term (?:investments|deposits)|Marketable securities|Term deposits)" + pair, text[m.end():], re.I)
            return {"date": max(ends), "unit": unit, "cash": now * scale, "invest": _number(inv[1]) * scale if inv else 0}
    return None


def balance_shares(text, period):
    """Balance de un informe provisional: 'Common stock, ... 60,712,308 and 6,612,308 shares issued and outstanding'."""
    text = " ".join(text.split())
    for m in re.finditer(r"([\d,]{7,}) and [\d,]{5,} (?:ordinary |common )?shares issued and outstanding", text, re.I):
        near = text[max(0, m.start() - 130):m.start()]
        if re.search(r"common stock|common shares|ordinary shares", near, re.I) and not re.search(r"preferred|preference|Class [A-C]|treasury", near, re.I):
            return [(period, _number(m[1]), " ".join((near[-60:] + m[0]).split()))]
    return []


EXHIBIT = re.compile(r"ex(?:x|h|hibit)?[-_]?(?:99|10)[^/]*\.htm$", re.I)


def latest_shares(sec_text, sub, since, limit=7, known=None, reports=()):
    """La cifra con fecha mas reciente en los documentos presentados despues de `since`."""
    r, cik, found, seen = sub["filings"]["recent"], int(sub["cik"]), [], 0
    for i, form in enumerate(r["form"]):
        filed = r["filingDate"][i]
        if filed <= since or seen >= limit + 3:
            break
        if form.split("/")[0] not in FORMS or not r["primaryDocument"][i]:
            continue
        if seen >= limit and not (form.startswith(("424B", "SUPPL", "F-3", "F-10", "S-1", "S-3")) and filed > (date.today() - timedelta(days=150)).isoformat()):
            continue  # pasado el tope, solo folletos recientes: suelen dar el total de acciones
        seen += 1
        base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{r['accessionNumber'][i].replace('-', '')}/"
        names = [r["primaryDocument"][i].split("/")[-1]]
        try:
            if form.startswith(("6-K", "8-K")):
                items = json.loads(sec_text(base + "index.json"))["directory"]["item"]
                names += [x["name"] for x in items if EXHIBIT.search(x["name"])
                          and x["name"] not in names][:3]
            for name in names:
                text = docs.to_text(sec_text(base + name))
                period = r["reportDate"][i]
                extra = balance_shares(text, period) if form.startswith("6-K") and period and period < filed else []
                if form in ("424B5", "424B4", "424B1"):
                    extra = [x for x in after_offering(text, filed) if not known or 1 <= x[1] / known[1] <= 4]
                for when, n, quote in shares_in(text, filed) + extra:
                    if when > since:
                        found.append({"date": when, "shares": n, "form": form, "filed": filed,
                                      "url": base + name, "quote": quote})
        except Exception:
            continue  # un documento ilegible no impide leer los demas
        if any(f["date"] >= filed for f in found):
            break
    for filed, url, text in reports:
        if not any(f["url"] == url for f in found):
            found += [{"date": when, "shares": n, "form": "6-K", "filed": filed, "url": url, "quote": quote}
                      for when, n, quote in shares_in(text, filed) + (equity_rows(text, filed, known[1]) if known else []) if when > since]
    if known:  # una cifra muy distinta de la portada reciente solo vale si el documento la repite
        old, n = known
        def odd(f):
            gap = (date.fromisoformat(f["date"]) - date.fromisoformat(old)).days
            return gap <= 45 and not 0.25 <= f["shares"] / n <= 4 and sum(g["shares"] == f["shares"] for g in found) < 2
        found = [f for f in found if not odd(f)]
    if not found:
        return None
    top = max(f["date"] for f in found)
    same = [f for f in found if f["date"] == top]
    counts = [f["shares"] for f in same]
    return max(same, key=lambda f: (counts.count(f["shares"]), f["shares"]))


def merge_xbrl(sec_text, sub, facts, limit=2):
    """Anade a `facts` los informes con XBRL que la base resumida aun no incluye (6-K sobre todo)."""
    have = {row.get("accn") for tax in facts.get("facts", {}).values() for tag in tax.values()
            for rows in tag["units"].values() for row in rows}
    r, cik, used = sub["filings"]["recent"], int(sub["cik"]), []
    for i, form in enumerate(r["form"]):
        if len(used) >= limit or r["filingDate"][i] < str(date.today().year - 1):
            break
        acc = r["accessionNumber"][i]
        if not r["isXBRL"][i] or acc in have or form.split("/")[0] not in ("6-K", "10-Q", "10-K", "20-F"):
            continue
        base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
        try:
            names = [x["name"] for x in json.loads(sec_text(base + "index.json"))["directory"]["item"]]
            name = next(n for n in names if n.endswith("_htm.xml"))
            root = ET.fromstring(sec_text(base + name))
        except (StopIteration, ET.ParseError, KeyError, ValueError):
            continue
        except Exception:
            break
        ctx, units = {}, {}
        for c in root.iter(XBRLI + "context"):
            if c.find(f".//{XBRLI}segment") is None and c.find(f".//{XBRLI}scenario") is None:
                p = c.find(XBRLI + "period")
                get = lambda k: (p.findtext(XBRLI + k) or "").strip() or None
                ctx[c.get("id")] = (get("startDate"), get("endDate") or get("instant"))
        for u in root.iter(XBRLI + "unit"):
            units[u.get("id")] = "/".join((m.text or "").split(":")[-1].strip() for m in u.iter(XBRLI + "measure"))
        for el in root:
            m = re.match(r"\{http://[^}]*/(us-gaap|dei|ifrs-full)(?:/[^}]*)?\}(\w+)$", el.tag) \
                or re.match(r"\{https?://xbrl\.ifrs\.org/[^}]*(ifrs-full)\}(\w+)$", el.tag)
            if not m or el.get("contextRef") not in ctx or el.get("unitRef") not in units or not (el.text or "").strip():
                continue
            start, end = ctx[el.get("contextRef")]
            try:
                val = float(el.text)
            except ValueError:
                continue
            row = {"end": end, "val": int(val) if val == int(val) else val, "accn": acc, "form": form, "filed": r["filingDate"][i]}
            if start:
                row["start"] = start
            facts.setdefault("facts", {}).setdefault(m[1], {}).setdefault(m[2], {"units": {}})["units"] \
                .setdefault(units[el.get("unitRef")], []).append(row)
        used.append({"form": form, "date": r["filingDate"][i], "url": base + r["primaryDocument"][i]})
    return used


# ---------- Directivos, acciones bloqueadas y lineas de capital ----------
WORDS = {"three": 3, "six": 6, "nine": 9, "twelve": 12, "eighteen": 18, "twenty-four": 24}


def group_options(text, group):
    """Opciones que la tabla cuenta como de los directivos pero que aun no son acciones, segun sus notas al pie."""
    start = max(text.rfind("Beneficial Owner", 0, group.start()), text.rfind("Beneficially Owned", 0, group.start()), group.start() - 6000, 0)
    ids = set(re.findall(r"[\d,]{3,} ?\((\d{1,2})\)", text[start:group.start()]))
    own = re.match(r"[^%]{0,60}?[\d,]{4,} ?\((\d{1,2})\)", text[group.end():group.end() + 90])
    notes = {}
    for k, note in re.findall(r"\((\d{1,2})\) ([A-Z].*?)(?= \(\d{1,2}\) [A-Z]|$)", text[group.end():group.end() + 9000]):
        found = re.findall(r"([\d,]{3,}) (?:\w+ ){0,6}?(?:shares|stock)[^.;]{0,90}?(?:may be acquired|issuable|underlying|right to acquire|subject to)"
                           r"|(?:options|warrants) to (?:purchase|acquire) (?:up to )?(?:an aggregate of )?([\d,]{3,})", note, re.I)
        notes.setdefault(k, sum(_number(a or b) for a, b in found))
    if own and notes.get(own[1]):
        return notes[own[1]]
    return sum(notes.get(k, 0) for k in ids)


def group_total(text, m):
    tail = re.split(r"(?<![\d.])(?:5|10) ?% (?:or\b|and\b|benef|share|stock|secur|hold|own)|Five (?:or more |\(5\) )?(?:Percent|%)|Principal|Major |Other |\* ?Less|\(1\)",
                    text[m.end():m.end() + 260], maxsplit=1, flags=re.I)[0]
    return sum(_number(n) for n, _ in re.findall(r"([\d,]{4,})(?: ?\(\d+\))?(?: \*)? ([\d.]+) ?%", tail))


def group_holding(text):
    """Acciones de 'todos los directivos como grupo': suma de cada cifra seguida de su porcentaje."""
    text = " ".join(text.split())
    for m in reversed(list(re.finditer(r"(?:directors|officers)[^.%]{0,60}? as a group", text, re.I))):
        tail = re.split(r"(?<![\d.])(?:5|10) ?% (?:or\b|and\b|benef|share|stock|secur|hold|own)|Five (?:or more |\(5\) )?(?:Percent|%)|Principal|Major |Other |\* ?Less|\(1\)",
                        text[m.end():m.end() + 260], maxsplit=1, flags=re.I)[0]
        rows = re.findall(r"([\d,]{4,})(?: ?\(\d+\))?(?: \*)? ([\d.]+) ?%", tail)
        if rows:
            total = sum(_number(n) for n, _ in rows)
            options = group_options(text, m)
            return (total - options if options < total else total) or None  # un cero suele ser una tabla mal leida
    return None


# ---------- Grandes accionistas (13D y 13G) ----------
def holder_urls(sub, limit=16):
    """(posicion, direccion) de los 13D y 13G recientes. La SEC los pide en formato de datos desde el 18-12-2024."""
    r, cik, out = sub["filings"]["recent"], int(sub["cik"]), []
    for i, form in enumerate(r["form"]):
        if r["filingDate"][i] < "2024-12-18" or len(out) >= limit:
            break
        if form.startswith("SCHEDULE 13") and "primary_doc" in (r["primaryDocument"][i] or ""):
            out.append((i, f"https://www.sec.gov/Archives/edgar/data/{cik}/{r['accessionNumber'][i].replace('-', '')}/primary_doc.xml"))
    return out


def _first(text):
    """El primer numero de una casilla, que a veces trae texto; None si trae varias cifras y no se sabe cual vale."""
    got = re.findall(r"\d[\d,]*(?:\.\d+)?|\.\d+", text)
    return float(got[0].replace(",", "")) if len(got) == 1 else None


def read_holder(xml):
    """Declarantes de un 13D o 13G: nombres y la mayor cifra del grupo, que suele incluir a las demas."""
    def grab(tags):
        return [docs.html.unescape(v).strip() for v in re.findall(rf"<(?:\w+:)?(?:{tags})>([^<]*)<", xml)]
    names, sizes, shares = grab("reportingPersonName"), [], []
    for v in grab("aggregateAmountOwned|reportingPersonBeneficiallyOwnedAggregateNumberOfShares"):
        sizes.append(_first(v) or 0)
    for v in grab("percentOfClass|classPercent"):
        shares.append(_first(v))
    if not names or not sizes:
        return None
    issuer = re.search(r"<(?:\w+:)?issuerC(?:IK|ik)>\s*(\d+)", xml)
    k = max(range(len(sizes)), key=lambda i: sizes[i])
    return {"names": names, "shares": sizes[k], "pct": shares[k] if k < len(shares) else None, "kinds": grab("typeOfReportingPerson"),
            "issuer": int(issuer[1]) if issuer else None}


def _key(name):
    return re.sub(r"[^a-z]", "", re.sub(r"\b(?:l\.?l\.?c|l\.?p|inc|ltd|limited|corp|co|mr|dr|jr|the)\b\.?", "", name.lower()))


def holders(sec_text, sub):
    """La ultima declaracion de cada gran accionista, sin repetir los que declaran juntos."""
    r, seen, out = sub["filings"]["recent"], set(), []
    for i, url in holder_urls(sub):
        try:
            x = read_holder(sec_text(url))
        except Exception:
            continue
        if not x or x["issuer"] and x["issuer"] != int(sub["cik"]):
            continue  # la lista mezcla lo que otros declaran sobre la empresa con lo que ella declara sobre otras
        keys = {_key(n) for n in x["names"]} | {"".join(sorted(re.findall(r"[a-z]{2,}", n.lower()))) for n in x["names"]}
        keys = {k for k in keys if len(k) > 3}
        if not keys & seen and x["shares"] > 0:
            out.append(dict(x, form=r["form"][i], filed=r["filingDate"][i], url=url))
        seen |= keys
    return out


GROUP = re.compile(r"(?:directors|officers)[^.%]{0,60}? as a group", re.I)
ROW = re.compile(r"((?:[^\W\d_]|\d+(?=[ A-Z]))[^%*]{2,160}?) ([\d,]{3,})((?: ?\(\d{1,2}\))*) (?:([\d.]+) ?(?:\(\d{1,2}\) ?)?%|\*)")
STOP = set("the and llc ltd inc corp limited company capital partners partner management fund funds holdings holding group entities affiliated with "
           "investments investment certain affiliates trust advisors global international ventures venture master opportunities enterprise enterprises "
           "director officer chief executive president chairman former series class stock shares common beneficial owner owners name address each "
           "stockholders shareholders greater than other five percent principal named directors officers all persons".split())


def _words(name):
    return {w for w in re.findall(r"[^\W\d_]{3,}", name.lower()) if w not in STOP}


def same_holder(a, b):
    """Si dos nombres parecen la misma persona o empresa, con el nombre en cualquier orden."""
    a, b = _words(a), _words(b)
    return bool(a and b) and (len(a & b) >= 2 or (a <= b or b <= a) and max(map(len, a & b), default=0) >= 3)


def alike(a, b):
    """Si dos declaraciones comparten un apellido o marca poco comun."""
    return any(len(w) >= 5 for x in map(_words, a) for y in map(_words, b) for w in x & y)


def cited(names, area):
    """Si la tabla o sus notas nombran a ese accionista."""
    return any(re.search(r"\b" + re.escape(max(w, key=len)), area, re.I) for w in map(_words, names) if w)


def clean_name(name):
    name = re.sub(r"^.*(?:holders|Owned|Class|Beneficial Owners?|affiliated with)\b:?", "", re.sub(r"\s*\(\d+\)", "", " ".join(name.split()))).strip(" ,.;:)-")
    return name[:60] or "sin nombre legible"


def run_by(names, people, notes):
    """Si las notas de la tabla citan a un directivo junto a ese accionista: sus acciones ya van en el total de directivos."""
    last = {w[-1].lower() for w in (re.findall(r"[^\W\d_]{3,}", re.split(r"[,(]| Jr\b", p)[0]) for p in people) if w}  # apellidos
    first = next(reversed(list(GROUP.finditer(notes[:3700]))), None)  # la tabla en si no vincula a nadie
    notes = notes[first.end():] if first else notes
    for name in names:
        words = _words(name)
        if not words:
            continue
        for note in re.split(r"(?=\(\d{1,2}\) [A-Z])", notes):  # solo dentro de la misma nota
            for m in re.finditer(re.escape(max(words, key=len)), note, re.I):
                near = set(re.findall(r"[^\W\d_]{3,}", note[max(0, m.start() - 160):m.end() + 160].lower()))
                if near & (last - words - STOP):
                    return True
    return False


def held_now(n, ids, notes):
    """Acciones que un accionista tiene ya, sin los warrants y conversiones que la tabla suma, segun su nota al pie."""
    for k in reversed(ids):
        m = re.search(rf"\({k}\) ([A-Z].*?)(?= \({int(k) + 1}\) [A-Z]|$)", notes)
        if not m:
            continue
        note, later, now = m[1][:3000], 0, 0
        for x in re.finditer(r"(?<![$\d.,])([\d,]{4,}) (?:(?:Class [A-C]|of|our|the|additional) )*(?:ordinary |common )?(?:shares|stock)([^;]{0,140})|"
                             r"warrants? (?:to (?:purchase|acquire)|exercisable (?:for|into)) (?:up to )?(?:an (?:aggregate|additional) (?:of )?)?([\d,]{4,})", note, re.I):
            if x[3]:
                later += _number(x[3])
            elif re.search(r"issuable|underlying|upon (?:the )?(?:exercise|conversion)|may be acquired|subject to", x[2], re.I):
                later += _number(x[1])
            else:
                now += _number(x[1])
        if later and now < n:  # con limite de ejercicio, la tabla suma solo parte de los warrants
            return max(n - later, now if now >= 1000 else 0)
        return n
    return n


def table_holders(text):
    """Tabla de participaciones: nombres de los directivos y filas de los demas accionistas con mas del 5%."""
    text = " ".join(text.replace("\u200b", " ").split())
    for m in reversed(list(GROUP.finditer(text))):
        if not re.search(r"[\d,]{4,}[^%]{0,30}%", text[m.end():m.end() + 120]):
            continue
        total = group_total(text, m)
        if not total:
            continue
        before = [(x[1] + x[3], _number(x[2]), float(x[4] or 0)) for x in ROW.finditer(text[max(0, m.start() - 3500):m.start()])]
        tail = text[m.end():m.end() + 2600]
        first = re.search(r"%", tail)
        note = re.search(r"\(1\) [A-Z]|\* ?(?:Less|Represents|Indicates)|_{5}|Unless otherwise", tail[first.end():] if first else "", re.I)
        after = tail[first.end():first.end() + (note.start() if note else 900)] if first else ""
        # de abajo arriba, las filas son de directivos hasta sumar el total del grupo
        people, sizes, added = [], set(), 0
        while before and added < 0.97 * total and before[-1][1] <= total * 1.02:
            name, n, _ = before.pop()
            people.append(name)
            sizes.add(n)
            added += n
            if re.search(r"(?:directors|officers)[^%]{0,60}:|(?:5|five) ?(?:%|percent)|holders", name, re.I):
                break
        rows = before + [(x[1] + x[3], _number(x[2]), float(x[4] or 0)) for x in ROW.finditer(after)]
        rows = [r for r in rows if 4.9 <= r[2] <= 90 and r[1] > 999 and r[1] not in sizes and "as a group" not in r[0]
                and not any(same_holder(r[0], p) for p in people)]
        bases = sorted(n / p for _, n, p in rows + [("", n, p) for _, n, p in before if p > 1])
        mid = bases[len(bases) // 2] if bases else 0
        out = []
        for name, n, pct in rows:
            if 0.6 < n / pct / mid < 1.6 and not any(same_holder(name, o["name"]) or o["shares"] + o["options"] == n for o in out):
                real = held_now(n, re.findall(r"\((\d{1,2})\)", name), text[m.end():m.end() + 14000])
                out.append({"name": re.sub(r"\s*\(\d{1,2}\)", "", name.split(":")[-1]).strip()[-90:], "shares": real, "pct": pct, "options": n - real})
        return {"people": people, "rows": out if sum(o["pct"] for o in out) <= 95 else [], "notes": text[max(0, m.start() - 3500):m.end() + 9000]}
    return {"people": [], "rows": [], "notes": ""}


def lockup(text, filed):
    """Acciones de una venta privada cuyos compradores aceptaron no vender durante un plazo."""
    text = " ".join(text.split())
    if not re.search(r"not been registered|private (?:transaction|placement)|Regulation S\b", text):
        return None
    lock = re.search(r"(?:Purchasers?|Investors?|Subscribers?)[^.]{0,80}lock-?up agreement.{0,420}?(?:period of|for) (?:a period of )?"
                     r"(?:(\w+(?:-\w+)?) )?\(?(\d+)?\)? ?(months?|days?)", text, re.I)
    sold = re.search(r"(?:sell|issue|sold|issued)[^.]{0,60}?(?:aggregate of |total of )?([\d,]{7,}) (?:of )?(?:the Company’s |its )?"
                     r"(?:Class A )?(?:ordinary|common)", text, re.I)
    if not lock or not sold:
        return None
    n = int(lock[2]) if lock[2] else WORDS.get((lock[1] or "").lower())
    if not n:
        return None
    days = n * 30.44 if lock[3].lower().startswith("month") else n
    until = date.fromordinal(date.fromisoformat(filed).toordinal() + round(days)).isoformat()
    return {"shares": _number(sold[1]), "until": until, "quote": text[max(0, sold.start() - 40):sold.end() + 120]}


def preferred(text):
    """Preferentes recien emitidas que se convierten en acciones: [{series, count, ratio, shares, quote}]."""
    text = " ".join(text.split())
    ratios = [(m.start(), float(m[1].replace(",", ""))) for m in re.finditer(
        r"convertible into (?:approximately )?([\d,]*\d(?:\.\d+)?) (?:shares of (?:the Company’s |our )?(?:Class A )?common|(?:Class A )?ordinary shares)", text, re.I)]
    if not ratios:
        return []
    out = {}
    for m in re.finditer(r"([\d,]{4,}) shares (?:\([^)]{0,60}\) )?of (?:the Company’s |our |its )?(?:newly designated )?(Series [A-Z][\w-]*)[^.;]{0,60}?Preferred Stock", text):
        near = text[max(0, m.start() - 420):m.start()]
        if m[2] in out or not re.search(r"\b(?:issued|sold|sell|issue|purchase)\b", near) or re.search(r"authoriz|designat", near[-80:], re.I):
            continue
        after = [r for p, r in ratios if 0 <= p - m.end() <= 400]
        ratio = after[0] if after else ratios[0][1] if len({r for _, r in ratios}) == 1 else None
        if ratio and _number(m[1]):
            out[m[2]] = {"series": m[2], "count": _number(m[1]), "ratio": ratio, "shares": _number(m[1]) * ratio,
                         "quote": text[max(0, m.start() - 60):m.end() + 200]}
    return list(out.values())


def raise_amount(text):
    """Dolares obtenidos en una venta de acciones: el mayor importe bruto citado, sin topes ni ejercicios futuros."""
    text, best = " ".join(text.split()), None
    for m in re.finditer(r"(?:gross proceeds|cash proceeds|(?:aggregate|cash) (?:cash )?purchase price)([^.$;]{0,110}?)(?:US)?\$ ?([\d,]*\d(?:\.\d+)?)( million)?"
                         r"|(?:US)?\$ ?([\d,]*\d(?:\.\d+)?)( million)? (?:in|of) (?:aggregate )?gross proceeds", text, re.I):
        near = text[max(0, m.start() - (130 if m[2] else 45)):m.start()] + (m[1] or "")
        if re.search(r"\bup to\b|\bmaximum\b|if (?:all|the|any)|upon (?:the )?exercise|potential|additional|may receive|per share|Buyer|membership interests?|assets|merger consideration|acquire all|loan|note", near, re.I):
            continue
        v = float((m[2] or m[4]).replace(",", "")) * (1e6 if m[3] or m[5] else 1)
        if 1e5 <= v <= 2e9 and (not best or v > best["amount"]):
            best = {"amount": v, "quote": text[max(0, m.start() - 160):m.end() + 60]}
    return best


def new_common(text):
    """Acciones ordinarias ya entregadas en una operacion, por si el ultimo total aun no las cuenta."""
    text, best = " ".join(text.split()), None
    for m in re.finditer(r"\b(?:the Company|we) (?:issued|sold)\b(?! (?:a|the) (?:press|notice))([^.]{0,260}?)([\d,]{5,}) shares of (?:the Company’s |our |its )?(?:Class A )?common stock", text, re.I):
        if re.search(r"warrant|issuable|up to|option|convert", m[1], re.I):
            continue
        n = _number(m[2])
        if n and (not best or n > best["shares"]):
            best = {"shares": n, "quote": m[0][:300]}
    return best


def resale(text):
    """Acciones ya emitidas a inversores privados que un folleto les permite revender."""
    if re.search(r"prospectus supplement no", text[:6000], re.I):
        return None
    text = " ".join(text[:16000].split())
    m = re.search(r"\bresale[^.]{0,260}?up to (?:an aggregate of )?([\d,]{6,}) (?:Class A )?(?:ordinary shares|common shares|shares of)", text, re.I)
    if not m or re.search(r"issuable|exercise of|conversion of|may (?:be )?issued?|equity purchase|advance", text[m.start():m.end() + 1000], re.I):
        return None
    return {"shares": _number(m[1]), "quote": m[0][:260]}


def resales(sec_text, sub, days=60, limit=3):
    """Solo folletos de los ultimos 60 dias: pasado ese plazo se supone que esas acciones ya circulan."""
    r, cik, tried = sub["filings"]["recent"], int(sub["cik"]), 0
    floor = (date.today() - timedelta(days=days)).isoformat()
    for i, form in enumerate(r["form"]):
        if r["filingDate"][i] < floor or tried >= limit:
            break
        if form.split("/")[0] not in ("424B3", "S-1", "F-1", "S-3", "F-3"):
            continue
        tried += 1
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{r['accessionNumber'][i].replace('-', '')}/{r['primaryDocument'][i]}"
        try:
            x = resale(docs.to_text(sec_text(url)))
        except Exception:
            continue
        if x:
            return dict(x, form=form, filed=r["filingDate"][i], url=url)
    return None


def equity_line(text):
    text = " ".join(text.split())
    kind = r"(?:standby equity purchase agreement|equity line of credit|committed equity (?:facility|financing)|equity purchase agreement)"
    if re.search(kind + r"[^.]{0,220}(?:was|were|been|is) (?:mutually )?terminated|terminat(?:ed|ion of) (?:the |its )?" + kind, text, re.I):
        return {"ended": True}
    m = re.search(r"entered into (?:an? |the )?[^.]{0,60}?" + kind, text, re.I)  # firmado, no solo mencionado
    if not m:
        return None
    amount = re.search(r"up to (?:an aggregate of |a maximum of )?(\$ ?[\d.,]+\d(?: (?:million|billion))?)", text[m.start():m.start() + 2500], re.I)
    a = max(0, m.start() - 120)
    return {"amount": amount[1] if amount else None, "quote": text[a:m.end() + 200]}


def ownership(sec_text, sub, limit=6):
    """Ultima tabla de participaciones de directivos en informe anual, junta o folleto."""
    r, cik, tried = sub["filings"]["recent"], int(sub["cik"]), 0
    for i, form in enumerate(r["form"]):
        if tried >= limit or r["filingDate"][i] < str(date.today().year - 2):
            break
        if form.split("/")[0] not in ("20-F", "10-K", "DEF 14A", "S-1", "F-1", "424B4"):
            continue
        tried += 1
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{r['accessionNumber'][i].replace('-', '')}/{r['primaryDocument'][i]}"
        try:
            text = docs.to_text(sec_text(url))
            n = group_holding(text)
        except Exception:
            continue
        if n is not None:
            return {"shares": n, **table_holders(text), "form": form, "filed": r["filingDate"][i], "url": url}
    return None


def deal_filings(sub, limit=25):
    """(posicion, direccion) de los 6-K / 8-K que lee `deals`."""
    r, cik, tried = sub["filings"]["recent"], int(sub["cik"]), 0
    floor = date.fromordinal(date.today().toordinal() - 400).isoformat()
    for i, form in enumerate(r["form"]):
        if tried >= limit or r["filingDate"][i] < floor:
            break
        base = form.split("/")[0]
        if base not in ("6-K", "8-K") or (base == "8-K" and not re.search(r"1\.01|2\.01|3\.02", r["items"][i] or "")):
            continue
        tried += 1
        yield i, f"https://www.sec.gov/Archives/edgar/data/{cik}/{r['accessionNumber'][i].replace('-', '')}/{r['primaryDocument'][i]}"


def deal_urls(sub):
    return [url for _, url in deal_filings(sub)]


def deals(sec_text, sub, limit=25):
    """Bloqueos vigentes y lineas de capital firmadas en los 6-K / 8-K del ultimo ano largo."""
    r, today = sub["filings"]["recent"], date.today().isoformat()
    locks, line, prefs, raises, common = [], None, [], [], []
    for i, url in deal_filings(sub, limit):
        form = r["form"][i]
        try:
            text = docs.to_text(sec_text(url))
        except Exception:
            continue
        src = {"form": form, "filed": r["filingDate"][i], "url": url}
        prefs += [dict(x, **src) for x in preferred(text) if x["series"] not in {p["series"] for p in prefs}]
        got, new = raise_amount(text), new_common(text)
        # la misma venta se anuncia al firmar y al cerrar: se cuenta una vez
        if got and not any(abs(x["amount"] / got["amount"] - 1) < 0.1 and
                           (date.fromisoformat(x["filed"]) - date.fromisoformat(src["filed"])).days <= 25 for x in raises):
            raises.append(dict(got, **src))
        if new:
            common.append(dict(new, **src))
        lk = lockup(text, r["filingDate"][i])
        if lk and lk["until"] > today and not any(x["shares"] == lk["shares"] for x in locks):
            locks.append(dict(lk, **src))
        if not line:
            el = equity_line(text)
            line = dict(el, **src) if el else None
    return {"locks": locks, "prefs": prefs, "raises": raises, "common": common, "line": None if line and line.get("ended") else line}


NUMBERS = {w: i for i, w in enumerate(("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                                       "sixteen seventeen eighteen nineteen twenty").split(), 1)}
NUMBERS.update({"twenty-five": 25, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "eighty": 80, "one hundred": 100, "hundred": 100})


def ads_ratio(text):
    """Acciones ordinarias que representa cada ADS/ADR segun la portada. None si no cotiza asi."""
    cover = " ".join(text[:40000].split())
    new = re.findall(r"ratio .{0,260}? to one (?:\(1\) )?(?:ADS|American Depositary Share) representing [^().;]{0,90}\((\d[\d,]*)\) (?:Class [A-C] )?(?:ordinary|common)", cover, re.I)
    if new:  # 'the ratio ... changed from one ADS representing one ... to one ADS representing ... (32,500)'
        return _number(new[-1])
    m = re.search(r"(?:American Depositary Shares?|ADSs?)[^.;]{0,60}?(?:each )?(?:ADS )?(?:representing|represents?|evidencing) "
                  r"(?:the right to receive )?(one hundred|[\w,-]+)(?: \((\d[\d,]*)\))? (?:Class [A-C] )?(?:ordinary|common)", cover, re.I)
    if not m:
        return None
    return _number(m[2]) if m[2] else _number(m[1]) or NUMBERS.get(m[1].lower())


def annual_cover(sec_text, sub):
    """Portada del ultimo 20-F: total de acciones y ratio de ADS."""
    r, cik = sub["filings"]["recent"], int(sub["cik"])
    for i, form in enumerate(r["form"]):
        if form not in ("20-F", "20-F/A", "40-F", "40-F/A"):
            continue
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{r['accessionNumber'][i].replace('-', '')}/{r['primaryDocument'][i]}"
        filed, text = r["filingDate"][i], docs.to_text(sec_text(url))
        out = {"ads": ads_ratio(text), "filed": filed, "url": url, "form": form, "shares": None}
        cover = " ".join(text[:40000].split())
        k = re.search(r"indicate the number of outstanding shares.{0,1500}", cover, re.I)
        if k:
            first = {}
            for n, cl in re.findall(r"([\d,]{6,}) (?:shares of )?(?:issued and outstanding )?(?:Class ([A-C]) )?(?:ordinary|common) shares?", k[0], re.I):
                first.setdefault(cl.upper(), _number(n))
            if first:
                out["shares"] = sum(first.values()) if "" not in first else first[""]
                out["date"], out["quote"] = r["reportDate"][i] or filed, k[0][:420]
        return out
    return None


# ---------- Acciones que aun pueden salir ----------
KINDS = (("Prefinanciados", r"pre-?funded"), ("Convertibles", r"conver(?:sion|tible)"),
         ("Warrants", r"warrants?|investment options?"), ("Opciones y RSU", r"options?|restricted stock|RSUs?"))
NOT_YET = re.compile(r"reserved for|available for|(?:shares?|stock) (?:sold|issued) (?:pursuant|to)|have been (?:sold|issued)", re.I)


def pending_supply(text):
    """Lista 'esta cifra excluye' de un folleto: warrants, convertibles y opciones vivos, con su precio."""
    text = " ".join(text.split())
    best = []
    for m in re.finditer(r"outstanding[^•●]{0,400}?(?:exclud(?:es|ing)|do(?:es)? not include|not including)", text, re.I):
        tail = re.split(r"RISK FACTORS|Except as otherwise|Unless otherwise|(?:To|to) the extent that|USE OF PROCEEDS",
                        text[m.end():m.end() + 9000], maxsplit=1)[0]
        rows = []
        for item in re.split(r"[●•▪■]|;|\((?:[ivx]+|[a-z])\)", tail):
            # la partida debe empezar por la cifra: evita notas al pie y parrafos que solo la mencionan
            n = re.match(r"\s*(?:and |up to |an aggregate of |approximately |outstanding [\w -]{0,40}to purchase )*(\d[\d,]*)(?![\d.%]) "
                         r"(?:additional |of our |of |the |Class [A-C] )*(?:shares|ordinary|common|restricted|RSU)", item, re.I)
            if not n or NOT_YET.search(item[:160]) or re.search(r"\bheld by\b", item) or \
                    not re.search(r"issuable|underlying|upon|restricted stock units|RSU", item[:170], re.I):
                continue
            head = item[:200]
            kind = next((k for k, rx in KINDS if re.search(rx, head, re.I)), None)
            if kind == "Prefinanciados" and re.search(r"warrants", re.sub(r"pre-?funded (?:common stock )?warrants", "", head, flags=re.I), re.I):
                kind = "Warrants"  # la misma cifra mezcla varios tipos
            count = _number(n[1])
            if not kind or not count:
                continue
            p = re.search(r"(?:exercise|conversion|purchase) price[^$]{0,60}\$ ?([\d,]+(?:\.\d+)?)", item, re.I)
            rows.append({"kind": kind, "shares": count, "price": float(p[1].replace(",", "")) if p else None,
                         "quote": item.strip()[:260]})
        if len(rows) > len(best):
            best = rows
    return best


def supply(sec_text, sub, limit=4):
    """La lista mas reciente en folletos de los ultimos 18 meses."""
    r, cik, tried = sub["filings"]["recent"], int(sub["cik"]), 0
    floor = date.fromordinal(date.today().toordinal() - 550).isoformat()
    for i, form in enumerate(r["form"]):
        if tried >= limit or r["filingDate"][i] < floor:
            break
        if form.split("/")[0] not in ("424B5", "424B4", "424B3", "424B1", "S-1", "S-3", "F-1", "F-3"):
            continue
        tried += 1
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{r['accessionNumber'][i].replace('-', '')}/{r['primaryDocument'][i]}"
        try:
            rows = pending_supply(docs.to_text(sec_text(url)))
        except Exception:
            continue
        if rows:
            return {"rows": rows, "form": form, "filed": r["filingDate"][i], "url": url}
    return None


def registered(sec_text, sub, limit=3):
    """Acciones que un folleto del ultimo ano registra para un ejercicio o conversion. Pueden haberse emitido ya."""
    r, cik, tried = sub["filings"]["recent"], int(sub["cik"]), 0
    floor = date.fromordinal(date.today().toordinal() - 365).isoformat()
    for i, form in enumerate(r["form"]):
        if tried >= limit or r["filingDate"][i] < floor:
            break
        if form.split("/")[0] not in ("424B5", "424B4", "424B3"):
            continue
        tried += 1
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{r['accessionNumber'][i].replace('-', '')}/{r['primaryDocument'][i]}"
        try:
            text = " ".join(docs.to_text(sec_text(url))[:15000].split())
        except Exception:
            continue
        rows = {}
        for m in re.finditer(r"(?<![$\d.,])(\d[\d,]{4,}) (?:Class [A-C] )?(?:ordinary shares|shares of (?:our )?(?:Class [A-C] )?common stock)"
                             r"[^.;\d]{0,60}issuable[^.;\d]{0,40}upon (?:the )?(?:exercise|conversion) of ([^.;]{0,90})", text, re.I):
            kind = next((k for k, rx in KINDS if re.search(rx, m[0], re.I)), None)
            if kind:
                rows[kind] = {"kind": kind, "shares": max(_number(m[1]), rows.get(kind, {}).get("shares", 0)), "price": None, "quote": m[0][:260]}
        if rows:
            return {"rows": list(rows.values()), "form": form, "filed": r["filingDate"][i], "url": url}
    return None
