"""Precios, gaps y screener propios. Fuente: endpoints publicos no oficiales de Yahoo y Nasdaq Trader."""
import json
import math
import re
import statistics
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

YAHOO = "https://query1.finance.yahoo.com/"
UA = {"User-Agent": "DilutionTracker/1.0 (personal research tool)"}


def day(ts, offset):
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=ts + offset)).date().isoformat()


def history(fetch, ticker, span="5y"):
    sym = urllib.parse.quote(ticker.replace(".", "-"))
    d = json.loads(fetch(f"{YAHOO}v8/finance/chart/{sym}?range={span}&interval=1d&events=split", UA, "Yahoo"))
    r = d["chart"]["result"][0]
    m, off = r["meta"], r["meta"].get("gmtoffset", 0)
    q = r["indicators"]["quote"][0]
    bars = []
    for i, ts in enumerate(r.get("timestamp") or []):
        o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        if None not in (o, h, l, c, v) and o > 0 and l > 0:
            bars.append({"date": day(ts, off), "o": o, "h": h, "l": l, "c": c, "v": v})
    splits = [{"date": day(s["date"], off), "num": s["numerator"], "den": s["denominator"]}
              for s in (r.get("events", {}).get("splits") or {}).values()]
    vols = [b["v"] for b in bars[-21:-1]]
    avg = sum(vols) / len(vols) if vols else None
    return {"bars": bars, "splits": sorted(splits, key=lambda s: s["date"]),
            "quote": {"price": m.get("regularMarketPrice"), "change": m.get("regularMarketChangePercent"),
                      "extended": m.get("fulldayPrice"), "volume": m.get("regularMarketVolume"),
                      "avg_volume": avg, "high52": m.get("fiftyTwoWeekHigh"), "low52": m.get("fiftyTwoWeekLow"),
                      "exchange": m.get("fullExchangeName"),
                      "time": datetime.fromtimestamp(m["regularMarketTime"]).strftime("%Y-%m-%d %H:%M")
                      if m.get("regularMarketTime") else None}}


def rate(fetch, unit):
    """Dolares por unidad de otra moneda."""
    if not re.fullmatch(r"[A-Z]{3}", unit):
        raise ValueError(unit)
    d = json.loads(fetch(f"{YAHOO}v8/finance/chart/{unit}USD=X?range=5d&interval=1d", UA, "Yahoo"))
    return float(d["chart"]["result"][0]["meta"]["regularMarketPrice"])


def extended_price(fetch, ticker):
    """Ultima operacion fuera de horario posterior al cierre, o None."""
    sym = urllib.parse.quote(ticker.replace(".", "-"))
    d = json.loads(fetch(f"{YAHOO}v8/finance/chart/{sym}?range=1d&interval=5m&includePrePost=true", UA, "Yahoo"))
    r = d["chart"]["result"][0]
    closes = r["indicators"]["quote"][0].get("close") or []
    late = [(t, c) for t, c in zip(r.get("timestamp") or [], closes) if c and t > r["meta"]["regularMarketTime"]]
    return late[-1][1] if late else None


def gap_days(hist, min_gap, min_dollars=500_000):
    """Dias con apertura >= min_gap % sobre el cierre previo. Porcentajes medidos desde la apertura."""
    bars, days = hist["bars"], []
    near = {(datetime.fromisoformat(s["date"]) + timedelta(days=k)).date().isoformat()
            for s in hist["splits"] for k in range(-3, 4)}
    for i in range(1, len(bars)):
        p, b = bars[i - 1], bars[i]
        # Por debajo de 0,10 el redondeo a centavos crea gaps falsos; cerca de un split, el ajuste puede fallar.
        if b["date"] in near or p["c"] < 0.10 or b["c"] * b["v"] < min_dollars:
            continue
        gap = (b["o"] / p["c"] - 1) * 100
        if gap < min_gap:
            continue
        prior = [x["v"] for x in bars[max(0, i - 10):i]]
        if gap >= 50 and b["v"] < 2 * sum(prior) / len(prior):
            continue  # gap enorme sin volumen: split que la fuente no ha ajustado
        pct = lambda x: (x / b["o"] - 1) * 100
        nxt = bars[i + 1] if i + 1 < len(bars) and bars[i + 1]["date"] not in near else None
        days.append({"date": b["date"], "gap": round(gap, 2), "open": b["o"], "high": round(pct(b["h"]), 2),
                     "low": round(pct(b["l"]), 2), "close": round(pct(b["c"]), 2), "volume": b["v"],
                     "filled": b["l"] <= p["c"], "next": round((nxt["c"] / b["c"] - 1) * 100, 2) if nxt else None})
    return days


def gap_stats(hist, min_gap=20):
    bars, days = hist["bars"], gap_days(hist, min_gap)
    out = {"count": len(days), "days": days[::-1][:60], "from": bars[0]["date"] if bars else None}
    if days:
        med = lambda k: statistics.median(d[k] for d in days)
        nx = [d["next"] for d in days if d["next"] is not None]
        out.update(red_n=sum(d["close"] < 0 for d in days), green_n=sum(d["close"] > 0 for d in days),
                   red=100 * sum(d["close"] < 0 for d in days) / len(days),
                   filled=100 * sum(d["filled"] for d in days) / len(days),
                   high=med("high"), low=med("low"), close=med("close"),
                   next_red=100 * sum(x < 0 for x in nx) / len(nx) if nx else None)
    return out


def news(fetch, ticker):
    sym = ticker.replace(".", "-")
    q = urllib.parse.urlencode({"q": sym, "newsCount": 20, "quotesCount": 5})
    d = json.loads(fetch(f"{YAHOO}v1/finance/search?{q}", UA, "Yahoo"))
    info = next((x for x in d.get("quotes", []) if x.get("symbol") == sym), {})
    items = [{"title": n["title"], "publisher": n.get("publisher"), "url": n["link"],
              "time": n.get("providerPublishTime", 0), "others": len(n["relatedTickers"]) - 1}
             for n in d.get("news", []) if sym in (n.get("relatedTickers") or [])]
    items.sort(key=lambda n: -n["time"])
    return {"sector": info.get("sector"), "industry": info.get("industry"), "news": items[:15]}


def overhead(hist, sessions=252, bins=20):
    """Volumen del ultimo ano negociado por encima del precio actual: compradores atrapados que pueden vender."""
    price = hist["quote"]["price"]
    bars = [b for b in hist["bars"][-sessions - 1:-1] if b["v"] > 0]  # sin la ultima sesion
    if not price or len(bars) < 20:
        return None
    lo, hi = math.log(min(b["l"] for b in bars)), math.log(max(b["h"] for b in bars))
    if hi - lo < 0.01:
        return None
    step, vol, above = (hi - lo) / bins, [0.0] * bins, 0.0
    here = math.log(price)
    for b in bars:
        a, z = math.log(b["l"]), math.log(b["h"])
        if z - a < 1e-9:
            vol[min(bins - 1, int((a - lo) / step))] += b["v"]
            above += b["v"] if a > here else 0
            continue
        above += b["v"] * max(0, z - max(a, here)) / (z - a)
        for i in range(max(0, int((a - lo) / step)), min(bins - 1, int((z - lo) / step)) + 1):
            part = min(z, lo + (i + 1) * step) - max(a, lo + i * step)
            vol[i] += b["v"] * max(0, part) / (z - a)
    total = sum(b["v"] for b in bars)
    if not total:
        return None
    rows = [{"low": math.exp(lo + i * step), "high": math.exp(lo + (i + 1) * step), "pct": v / total * 100}
            for i, v in enumerate(vol)]
    pct = above / total * 100
    levels = sorted((r for r in rows if r["low"] > price), key=lambda r: -r["pct"])[:3]
    return {"pct": pct, "level": "Mucho" if pct >= 50 else "Medio" if pct >= 20 else "Poco", "rows": rows,
            "price": price, "levels": sorted(levels, key=lambda r: r["low"]), "sessions": len(bars)}


CATALYSTS = [
    ("Oferta de acciones", r"offering|registered direct|private placement|at-the-market|warrant (?:exercise|inducement)"),
    ("Fusión o compra", r"\bmerger|acqui(?:re|sition)|buyout|takeover|tender offer|business combination"),
    ("FDA o ensayo clínico", r"\bFDA\b|phase [123]|clinical|\btrial|topline|complete response|patients?\b|orphan drug"),
    ("Split o cotización", r"reverse (?:stock )?split|share consolidation|delist|minimum bid|listing (?:rule|requirement)"),
    ("Resultados", r"(?:quarter|year|annual|financial|preliminary) (?:\w+ )?results|earnings|revenue"),
    ("Contrato o acuerdo", r"contract|agreement|partner|collaborat|purchase order|awarded|letter of intent|\bMOU\b"),
    ("IA o cripto", r"\bAI\b|artificial intelligence|bitcoin|crypto|blockchain|token|digital asset"),
]


def catalyst(items, filings, now=None):
    """Titular reciente propio de la empresa; si no hay, el ultimo documento de la SEC. No prueba la causa."""
    since = (now or time.time()) - 5 * 86400
    for n in items:
        if n["time"] < since or n["others"] > 3:
            continue
        kind = next((k for k, rx in CATALYSTS if re.search(rx, n["title"], re.I)), "Noticia")
        return {"kind": kind, "title": n["title"], "url": n["url"], "source": n["publisher"],
                "date": datetime.fromtimestamp(n["time"]).strftime("%Y-%m-%d")}
    day0 = datetime.fromtimestamp(since).date().isoformat()
    for f in filings or []:
        if f["date"] >= day0:
            return {"kind": "Documento SEC", "title": f"{f['form']} presentado a la SEC", "url": f["url"],
                    "source": "SEC", "date": f["date"]}
    return None


def gap_study(fetch, symbols, progress):
    """Todos los gaps >= 20 % de las smallcaps que cotizan hoy, en 2 anos."""
    names, events, state = list(symbols), [], {"done": 0, "failed": 0}

    def one(t):
        for wait in (0, 3, 10):
            time.sleep(wait)
            try:
                return t, gap_days(history(fetch, t, "2y"), 20)
            except (KeyError, TypeError, IndexError, ValueError):
                return t, None  # sin historico
            except Exception:
                continue
        return t, None
    with ThreadPoolExecutor(6) as pool:
        for t, days in pool.map(one, names):
            state["done"] += 1
            if days is None:
                state["failed"] += 1
            else:
                events += [dict(d, ticker=t) for d in days]
            progress(state["done"], len(names))
    events.sort(key=lambda e: e["date"], reverse=True)
    return {"events": events, "stocks": len(names) - state["failed"], "failed": state["failed"],
            "made": datetime.now().strftime("%Y-%m-%d %H:%M")}


def universe(fetch):
    """Todo Nasdaq, NYSE y NYSE American, sin ETFs ni valores de prueba, warrants, units o derechos."""
    base = "https://www.nasdaqtrader.com/dynamic/SymDir/"
    out = {}
    for name, cat, code, etf, test in (("nasdaqlisted.txt", 2, "QGS", 6, 3), ("otherlisted.txt", 2, "AN", 4, 6)):
        for line in fetch(base + name, UA, "Nasdaq Trader").splitlines()[1:]:
            f = line.split("|")
            if len(f) < 8 or len(f[cat]) != 1 or f[cat] not in code or f[etf] != "N" or f[test] != "N" or not f[0].replace(".", "").isalpha():
                continue
            low = f[1].lower().split(" - ")[-1]
            if any(w in low for w in ("warrant", "right", " unit", "units", "preferred", "notes due")) or \
                    re.search(r"\bfund\b|municipal|income trust|closed.end", low + " " + f[1].lower()):
                continue
            out[f[0].replace(".", "-")] = f[1].split(" - ")[0]
    return out


RATIOS = (2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 35, 40, 45, 50, 60, 70, 75, 80, 90, 100, 120, 125, 150, 200, 250, 300, 500)


def sessions(r):
    """Premarket, sesion normal y after hours de un valor, a partir de sus velas de 5 minutos (dos ultimos dias).

    La fuente reescala el ultimo precio cuando hay un split en puertas, pero no las velas ni el cierre previo:
    si el precio cae fuera del rango del dia, manda la ultima vela y todo se pasa a la escala nueva."""
    m = r["meta"]
    price, chg, last = m.get("regularMarketPrice"), m.get("regularMarketChangePercent"), m.get("regularMarketTime")
    if not price or chg is None or chg <= -100 or not last:
        return None
    off = m.get("gmtoffset", 0)
    closes = (r["indicators"]["quote"][0].get("close") or []) if r.get("timestamp") else []
    bars = [(t, c) for t, c in zip(r.get("timestamp") or [], closes) if c]
    tp = m.get("tradingPeriods") or {}
    if isinstance(tp, list):  # a veces la fuente solo da la sesion normal, sin separar por tipo
        tp = {"regular": tp}
    spans = {k: {day(p["start"], off): (p["start"], p["end"]) for g in tp.get(k) or [] for p in g} for k in ("pre", "regular", "post")}

    def cut(kind, date):
        a, b = spans[kind].get(date, (0, 0))
        return [(t, c) for t, c in bars if a <= t < b or kind == "post" and a and t == b]
    date, low, high = day(last, off), m.get("regularMarketDayLow"), m.get("regularMarketDayHigh")
    prev, k, raw = price / (1 + chg / 100), 1.0, price
    split = bool(low and high and not low * 0.8 <= price <= high * 1.25)
    volume, seen = m.get("regularMarketVolume") or 0, cut("regular", date)
    ahead = not split and low and high and seen and not low * 0.8 <= seen[-1][1] <= high * 1.25
    if ahead:  # al reves: solo las velas estan en la escala nueva y todo lo demas pasa a ella
        mid = seen[-1][1] / price
        n = min(RATIOS, key=lambda x: abs(math.log(x / mid)))
        n = n if abs(n / mid - 1) < 0.12 else mid
        price = raw = price * n
        prev, low, high, volume = prev * n, low * n, high * n, volume / n
    if split and not (seen and low * 0.8 <= seen[-1][1] <= high * 1.25):
        # las velas ya estan en la escala nueva; el cierre previo, el rango y el volumen siguen en la antigua
        mid = price / math.sqrt(low * high)
        n = min((x for x in RATIOS if low <= price / x <= high), key=lambda x: abs(math.log(x / mid)), default=mid)
        prev, low, high, volume = prev * n, low * n, high * n, volume / n
    elif split:
        raw = seen[-1][1]
        k = price / raw
        # la ultima vela no es el cierre oficial: si un ratio habitual encaja en el rango del dia, es el bueno
        fits = [n for n in RATIOS if low <= price / n <= high and abs(n / k - 1) < 0.1]
        if fits:
            k = min(fits, key=lambda n: abs(n / k - 1))
            raw = price / k
    split = bool(split or ahead)
    out = {"split": split, "regular": {"date": date, "price": price, "base": prev * k, "change": (raw / prev - 1) * 100,
                                       "volume": volume / k, "time": last,
                                       "max": (high / prev - 1) * 100 if high else None,
                                       "high": high and high * k, "low": low and low * k}}
    # ultimo precio fuera de horario: si no es el del after hours, viene de la sesion nocturna (20:00 a 4:00)
    full, late = m.get("fulldayPrice"), m.get("fulldayChangePercent")
    if full and late is not None and not split and abs(full / price - 1) > 1e-4 and abs(full / (prev * (1 + late / 100)) - 1) > 1e-3:
        out["night"] = {"price": full, "base": price, "change": (full / price - 1) * 100}

    def side(kind, when, base, scale):
        got = cut(kind, when)
        if got and base:
            out[kind] = {"date": when, "price": got[-1][1] * scale, "base": base * scale, "change": (got[-1][1] / base - 1) * 100,
                         "max": (max(c for _, c in got) / base - 1) * 100, "bars": len(got), "time": got[-1][0],
                         "high": max(c for _, c in got) * scale, "low": min(c for _, c in got) * scale}
    later = [d for d in spans["pre"] if d > date]
    if later and cut("pre", max(later)):
        side("pre", max(later), price, 1.0)  # premarket de hoy, sobre el ultimo cierre
    else:
        side("pre", date, prev, k)
    side("post", date, raw, k)
    return out


def split_on(fetch, ticker, date):
    """Factor de precio del split que entro en vigor ese dia, o 1."""
    try:
        sym = urllib.parse.quote(ticker.replace(".", "-"))
        d = json.loads(fetch(f"{YAHOO}v8/finance/chart/{sym}?range=5d&interval=1d&events=split", UA, "Yahoo"))
        r = d["chart"]["result"][0]
        for s in (r.get("events", {}).get("splits") or {}).values():
            if day(s["date"], r["meta"].get("gmtoffset", 0)) == date:
                return s["denominator"] / s["numerator"]
    except Exception:
        pass
    return 1.0


def unsplit(part, factor):
    """Si el cierre previo sigue en la escala de antes del split, lo pasa a la nueva."""
    ratio = part["price"] / part["base"]
    if factor == 1 or abs(math.log(ratio / factor)) >= abs(math.log(ratio)):
        return False
    part["base"] *= factor
    part["change"] = (part["price"] / part["base"] - 1) * 100
    if part["max"] is not None:
        part["max"] = ((1 + part["max"] / 100) / factor - 1) * 100
    return True


CHEAP = 50.0  # por encima de este precio no se piden velas de premarket ni after hours: tardaria el triple


def night_open(clock, now):
    """Si a esta hora hay sesion nocturna. Va de las 20:00 a las 4:00 de Nueva York, de domingo a jueves por la noche."""
    if not clock:
        return None
    start = clock["pre"]["start"]
    if start - 8 * 3600 <= now < start:
        return start
    ny = datetime.fromtimestamp(now, timezone.utc) + timedelta(seconds=clock["pre"].get("gmtoffset", -18000))
    return now + (28 - ny.hour) * 3600 if start < now and ny.hour >= 20 and ny.weekday() in (6, 0, 1, 2, 3) else None


def scan(fetch, symbols, prices=None):
    """prices: ultimo precio conocido de cada valor; se rellena aqui para que la siguiente lectura sea mas corta."""
    names, prices = list(symbols), {} if prices is None else prices
    cut = lambda group, light: [(group[i:i + 20], light) for i in range(0, len(group), 20)]

    def one(job):
        batch, light = job
        span = "range=1d&interval=1d" if light else "range=2d&interval=5m&includePrePost=true"
        for attempt in range(2):
            try:
                q = urllib.parse.quote(",".join(batch))
                d = json.loads(fetch(f"{YAHOO}v7/finance/spark?symbols={q}&{span}", UA, "Yahoo"))
                return [r["response"][0] for r in d["spark"]["result"] if r.get("response")]
            except Exception:
                time.sleep(0.5)
        return None
    rows, failed, clock = [], 0, None
    with ThreadPoolExecutor(6) as pool:
        unknown = [n for n in names if n not in prices]
        for res in pool.map(one, cut(unknown, True)) if len(unknown) > len(names) / 2 else ():
            for r in res or ():
                prices[r["meta"]["symbol"]] = r["meta"].get("regularMarketPrice") or 0
        jobs = cut([n for n in names if prices.get(n, 0) <= CHEAP], False) + cut([n for n in names if prices.get(n, 0) > CHEAP], True)
        for res in pool.map(one, jobs):
            if res is None:
                failed += 1
                continue
            for r in res:
                clock = clock or r["meta"].get("currentTradingPeriod")
                try:
                    x = sessions(r)
                except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError, AttributeError):  # un valor raro no tumba el scanner
                    x = None
                if x:
                    x.update(ticker=r["meta"]["symbol"], name=symbols.get(r["meta"]["symbol"], ""))
                    rows.append(x)
        # cada vista ensena un solo dia: fuera valores suspendidos o sin operaciones en esa sesion
        dates = {k: max((x[k]["date"] for x in rows if k in x), default=None) for k in ("pre", "regular", "post")}
        for x in rows:
            for k in dates:
                if k in x and x[k]["date"] != dates[k]:
                    del x[k]
        rows = [x for x in rows if any(k in x for k in dates)]
        odd = [(x, k) for x in rows for k in ("pre", "regular") if k in x and not -50 < x[k]["change"] < 80]
        for (x, k), f in zip(odd, pool.map(lambda o: split_on(fetch, o[0]["ticker"], o[0][o[1]]["date"]), odd)):
            if f != 1:
                x["split"] = True
                unsplit(x[k], f)
    for x in rows:  # la respuesta pesa la mitad sin decimales que no se ven
        for k in dates:
            if k in x:
                x[k] = {n: float(f"{v:.6g}") if isinstance(v, float) and n != "volume" else round(v) if n == "volume" else v
                        for n, v in x[k].items() if n != "date"}
    counts = {k: sum(k in x for x in rows) for k in (*dates, "night")}
    now, state = time.time(), "closed"
    dawn = night_open(clock, now)
    if dawn:
        state, dates["night"] = "night", day(dawn, clock["pre"].get("gmtoffset", -18000))
    for x in rows:
        if "night" in x:
            x["night"] = {n: float(f"{v:.6g}") for n, v in x["night"].items()}
            if not dawn:
                del x["night"]
    rows = [x for x in rows if any(k in x and abs(x[k]["change"]) >= 1 for k in (*dates, "night"))]
    for k in ("pre", "regular", "post"):
        if clock and clock[k]["start"] <= now < clock[k]["end"]:
            state = k
    newest = max((x["regular"]["time"] for x in rows if "regular" in x), default=0)
    return {"rows": rows, "scanned": len(names), "failed": failed * 20, "dates": dates, "counts": counts, "state": state,
            "clock": clock and {k: [clock[k]["start"], clock[k]["end"]] for k in ("pre", "regular", "post")},
            "read": now, "time": datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M") if newest else None}
