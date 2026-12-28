"""Dilution Tracker: servidor local, solo biblioteca estandar. Uso: py server.py"""
import gzip
import hashlib
import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import docs
import market
import recent

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
PORT = 8765
KEYS = ("sec_contact",)
TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")

_cache = {}
_lock = threading.Lock()
_last_sec = [0.0]
_sec_pause = [0.0]  # hasta cuando no se pide nada a la SEC tras un aviso de exceso
_missed = threading.local()  # documentos que no se pudieron leer en la ficha en curso


class SourceError(Exception):
    pass


def config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


_flights = {}
_flights_lock = threading.Lock()
_role = threading.local()  # .bg: trabajo de fondo, que cede el paso a lo que pide el usuario
_front = [0.0]  # ultima consulta a la SEC pedida por el usuario
_wanted = [0]  # peticiones del usuario que esperan algo que ya esta en marcha


@contextmanager
def alone(key):
    """Dos peticiones de lo mismo a la vez comparten una sola descarga."""
    with _flights_lock:
        slot = _flights.setdefault(key, [threading.Lock(), 0])
        slot[1] += 1
    try:
        if not slot[0].acquire(blocking=False):
            user = not getattr(_role, "bg", False)
            with _flights_lock:
                _wanted[0] += user
            slot[0].acquire()
            with _flights_lock:
                _wanted[0] -= user
        try:
            yield
        finally:
            slot[0].release()
    finally:
        with _flights_lock:
            slot[1] -= 1
            if not slot[1]:
                _flights.pop(key, None)


def cached(key, ttl, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    with alone(key):
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        value = fn()
        # una ficha a medias se guarda solo un minuto, para rehacerla en cuanto la fuente responda
        late = ttl - 60 if isinstance(value, dict) and value.get("partial") and ttl > 60 else 0
        _cache[key] = (time.time() - late, value)
    if len(_cache) > 1500:  # abierta todo el dia no debe ir llenando la memoria
        for k, v in list(_cache.items()):
            if isinstance(k, tuple) and k[0] != "fx" and time.time() - v[0] > 1800:
                _cache.pop(k, None)
    return value


def together(*jobs):
    """Hace varias lecturas a la vez y devuelve sus resultados en orden. El ritmo hacia la SEC lo sigue marcando _sec_once."""
    bg = getattr(_role, "bg", False)

    def run(fn):
        _role.bg, _missed.n = bg, 0
        try:
            return fn(), None, _missed.n
        except Exception as e:
            return None, e, _missed.n
    with ThreadPoolExecutor(6) as pool:
        done = list(pool.map(run, jobs))
    _missed.n = getattr(_missed, "n", 0) + sum(d[2] for d in done)
    for _, error, _ in done:
        if error:
            raise error
    return [d[0] for d in done]


def prefetch(urls):
    """Deja en disco documentos que se van a leer enseguida. Los fallos se cuentan al leerlos, no aqui."""
    def get(url):
        try:
            sec_doc(url)
        except SourceError:
            pass
    before = getattr(_missed, "n", 0)
    together(*[lambda u=u: get(u) for u in urls])
    _missed.n = before


def fetch(url, headers=None, source=""):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.read().decode("utf-8-sig", "replace")
    except urllib.error.HTTPError as e:
        # No se incluye la URL en el mensaje: puede contener el token.
        detail = ""
        try:
            err = json.loads(e.read().decode("utf-8", "replace")).get("error")
            detail = err.get("message", "") if isinstance(err, dict) else str(err or "")
        except Exception:
            pass
        raise SourceError(f"{source}: HTTP {e.code}. {detail}".strip()) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SourceError(f"{source}: sin conexión ({getattr(e, 'reason', e)})") from None


def sec_text(url):
    contact = config().get("sec_contact", "").strip()
    ua = "DilutionTracker/1.0 " + (contact or "(personal research tool)")
    for attempt in range(3):
        try:
            return _sec_once(url, ua)
        except SourceError as e:
            if attempt == 2 or not re.search(r"HTTP 50\d", str(e)):
                raise
            time.sleep(1 + attempt)


CACHE = HERE / "cache_sec"


def sec_doc(url):
    """Documento ya presentado: no cambia, asi que se guarda en disco y no se vuelve a pedir."""
    f = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".gz")

    def saved():
        try:
            return gzip.decompress(f.read_bytes()).decode("utf-8")
        except (OSError, EOFError):
            return None
    text = saved()
    if text is not None:
        return text
    with alone(url):
        text = saved()  # otra lectura pudo traerlo mientras se esperaba
        if text is not None:
            return text
        try:
            text = sec_text(url)
        except SourceError as e:
            if "HTTP 404" not in str(e):
                _missed.n = getattr(_missed, "n", 0) + 1
            raise
        CACHE.mkdir(exist_ok=True)
        tmp = f.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_bytes(gzip.compress(text.encode("utf-8"), 5))
        tmp.replace(f)
        return text


def _sec_once(url, ua):
    left = _sec_pause[0] - time.time()
    if left > 0:
        raise SourceError(f"SEC: ha pedido una pausa por exceso de consultas. Vuelve a probar en {int(left // 60) + 1} min.")
    if getattr(_role, "bg", False):  # el trabajo de fondo espera a que el usuario no este pidiendo nada
        while time.time() - _front[0] < 1 and not _wanted[0]:
            time.sleep(0.1)
    else:
        _front[0] = time.time()
    with _lock:  # muy por debajo del limite de 10 peticiones/segundo
        wait = 0.13 - (time.time() - _last_sec[0])
        if wait > 0:
            time.sleep(wait)
        _last_sec[0] = time.time()
    try:
        return fetch(url, {"User-Agent": ua}, "SEC")
    except SourceError as e:
        if "HTTP 429" in str(e):
            _sec_pause[0] = time.time() + 600
        raise


def sec_json(url):
    return json.loads(sec_text(url))


# ---------- SEC ----------
def find_cik(ticker):
    if config().get("sec_contact"):
        table = cached("tickers", 86400,
                       lambda: sec_json("https://www.sec.gov/files/company_tickers.json"))
        for row in table.values():
            if row["ticker"].upper() == ticker.replace(".", "-"):
                return int(row["cik_str"])
    data = sec_json("https://efts.sec.gov/LATEST/search-index?keysTyped="
                    + urllib.parse.quote(ticker))
    for hit in data.get("hits", {}).get("hits", []):
        names = hit.get("_source", {}).get("tickers") or ""
        if ticker in re.split(r"[,\s]+", names.upper()):
            return int(hit["_id"])
    raise SourceError(f"SEC: no encuentro el ticker {ticker}")


def fact_rows(facts, tags):
    """Todas las observaciones de las etiquetas dadas, sea cual sea la taxonomia."""
    out = []
    for tax, tag in tags:
        for unit, rows in facts.get("facts", {}).get(tax, {}).get(tag, {}).get("units", {}).items():
            out += [dict(r, unit=unit, tag=tag) for r in rows]
    return [r for r in out if r["end"] <= r.get("filed", "9999")]  # una fecha posterior al propio informe es una errata


def days(r):
    return (date.fromisoformat(r["end"]) - date.fromisoformat(r["start"])).days


def net_income(facts):
    """Resultado neto por trimestre y por ano. El 4o trimestre se deduce: ano menos nueve meses."""
    best = {}
    for tag in (("us-gaap", "NetIncomeLoss"), ("us-gaap", "ProfitLoss"), ("ifrs-full", "ProfitLoss"),
                ("us-gaap", "NetIncomeLossAvailableToCommonStockholdersBasic")):
        rows = {}
        for r in sorted(fact_rows(facts, [tag]), key=lambda r: r["filed"]):
            if r.get("start"):
                rows[(r["start"], r["end"])] = r
        if rows and (not best or max(k[1] for k in rows) > max(k[1] for k in best)):
            best = rows
    if not best:
        return None
    item = lambda r, val=None: {"start": r["start"], "end": r["end"], "val": r["val"] if val is None else val,
                                "unit": r["unit"], "derived": val is not None}
    quarters = {e: item(r) for (s, e), r in best.items() if 80 <= days(r) <= 100}
    annual = {e: item(r) for (s, e), r in best.items() if 350 <= days(r) <= 380}
    for (s, e), r in best.items():
        if 350 <= days(r) <= 380 and e not in quarters:
            nine = [x for (s2, _), x in best.items() if s2 == s and 260 <= days(x) <= 285 and x["unit"] == r["unit"]]
            if nine:
                quarters[e] = dict(item(r, r["val"] - nine[0]["val"]), start=nine[0]["end"])
    # Series abandonadas hace anos no son el resultado actual.
    fresh = lambda d, n: d and max(d) >= (date.today() - timedelta(days=n)).isoformat()
    quarters, annual = quarters if fresh(quarters, 300) else {}, annual if fresh(annual, 650) else {}
    if not quarters and not annual:
        return None
    return {"quarters": [quarters[k] for k in sorted(quarters)][-8:],
            "annual": [annual[k] for k in sorted(annual)][-5:]}


def analyse_facts(facts, splits=(), extra=None, ratio=None):
    shares = {}
    for r in fact_rows(facts, [("dei", "EntityCommonStockSharesOutstanding")]):
        if r["val"] > 0:
            prev = shares.get(r["end"])
            if not prev or r["filed"] >= prev["filed"]:
                shares[r["end"]] = {"date": r["end"], "shares": r["val"],
                                    "form": r["form"], "filed": r["filed"]}
    if extra:
        shares[extra["date"]] = dict(extra)
    history = [shares[k] for k in sorted(shares)]
    def after(n, day):
        for s in () if ratio else splits:
            if s["date"] > day:
                n *= s["num"] / s["den"]
        return n / (ratio or 1)
    before = None
    for h in history:
        h["adjusted"] = after(h["shares"], h["filed"] if h.get("quote") else h["date"])
        other = after(h["shares"], h["date"])
        # Split entre la fecha de la cifra y la del documento: vale la lectura mas cercana al historial.
        if h.get("quote") and other != h["adjusted"] and before and abs(math.log(other / before)) < abs(math.log(h["adjusted"] / before)):
            h["adjusted"] = other
        before = h["adjusted"]

    cash = fact_rows(facts, [
        ("us-gaap", "CashAndCashEquivalentsAtCarryingValue"),
        ("us-gaap", "Cash"),
        ("us-gaap", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"), ("ifrs-full", "CashAndCashEquivalents")])
    # max() conserva la primera: a igual fecha gana el informe mas nuevo, la cifra sin redondear y la etiqueta mas estricta.
    exact = lambda v: -(len(str(int(v))) - len(str(int(v)).rstrip("0")))
    first = {}
    positive = {r["end"] for r in cash if r["val"] > 0}
    for r in cash:
        if r["val"] <= 0 and r["end"] in positive:
            continue  # un cero junto a otra etiqueta con saldo es un detalle de una nota
        k = (r["end"], r["tag"])
        if k not in first or (r["filed"], exact(r["val"])) > (first[k]["filed"], exact(first[k]["val"])):
            first[k] = r
    cash = max(first.values(), key=lambda r: r["end"], default=None)
    if cash:  # si la cifra es un redondeo del texto, usa la exacta del balance
        near = [r for r in first.values() if r["end"] == cash["end"] and r["unit"] == cash["unit"]
                and abs(r["val"] - cash["val"]) <= 0.1 * abs(cash["val"]) and r["val"] % 1000]
        if near and cash["val"] % 1000 == 0:
            cash = near[0]
    # Inversiones a corto plazo del mismo balance: tambien son dinero disponible.
    invest = [r for r in fact_rows(facts, [
        ("us-gaap", "ShortTermInvestments"), ("us-gaap", "OtherShortTermInvestments"), ("us-gaap", "MarketableSecuritiesCurrent"),
        ("us-gaap", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"), ("us-gaap", "AvailableForSaleSecuritiesCurrent"),
        ("us-gaap", "DebtSecuritiesHeldToMaturityAmortizedCostAfterAllowanceForCreditLossCurrent"),
        ("us-gaap", "HeldToMaturitySecuritiesCurrent"), ("us-gaap", "DebtSecuritiesCurrent"),
        ("ifrs-full", "ShorttermDepositsNotClassifiedAsCashEquivalents"), ("ifrs-full", "CurrentInvestments")])
        if cash and r["end"] == cash["end"] and r["unit"] == cash["unit"] and "start" not in r]
    if cash and not invest:  # sin desglose a corto plazo, el total de valores negociables
        invest = [r for r in fact_rows(facts, [("us-gaap", "MarketableSecurities")])
                  if r["end"] == cash["end"] and r["unit"] == cash["unit"] and "start" not in r]
    if invest:
        new = max(r["filed"] for r in invest)
        # el mayor, no la suma: varias etiquetas pueden describir la misma partida
        extra_cash = max(r["val"] for r in invest if r["filed"] == new)
        cash = dict(cash, val=cash["val"] + extra_cash, invest=extra_cash)

    ocf = [r for r in fact_rows(facts, [
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivities"),
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
        ("ifrs-full", "CashFlowsFromUsedInOperatingActivities")])
        if r.get("start") and days(r) > 60]
    ocf = max(ocf, key=lambda r: (r["end"], days(r)), default=None)

    raised = []
    for label, tag in (("Venta de acciones", "ProceedsFromIssuanceOfCommonStock"),
                       ("Deuda convertible", "ProceedsFromConvertibleDebt"),
                       ("Venta de warrants", "ProceedsFromIssuanceOfWarrants"),
                       ("Ejercicio de warrants", "ProceedsFromWarrantExercises"),
                       ("Colocación privada", "ProceedsFromIssuanceOfPrivatePlacement")):
        rows = [r for r in fact_rows(facts, [("us-gaap", tag)]) if r.get("start") and r["val"]]
        r = max(rows, key=lambda r: (r["end"], days(r)), default=None)
        if r and r["end"] >= (date.today() - timedelta(days=730)).isoformat():
            raised.append({"what": label, "value": r["val"], "unit": r["unit"],
                           "start": r["start"], "end": r["end"], "form": r["form"]})
    fl = max(fact_rows(facts, [("dei", "EntityPublicFloat")]), key=lambda r: r["end"], default=None)

    res = {"net": net_income(facts), "raised": raised, "public_float": {"value": fl["val"], "date": fl["end"]} if fl else None,
           "shares_history": history[-12:], "cash": None, "burn": None, "runway_months": None}
    if cash:
        res["cash"] = {"value": cash["val"], "date": cash["end"], "unit": cash["unit"], "invest": cash.get("invest", 0)}
    if ocf:
        monthly = ocf["val"] / (days(ocf) / 30.44)
        res["burn"] = {"monthly": monthly, "start": ocf["start"], "end": ocf["end"],
                       "unit": ocf["unit"]}
        if cash and monthly < 0 and cash["unit"] == ocf["unit"] and abs((
                date.fromisoformat(cash["end"]) - date.fromisoformat(ocf["end"])).days) <= 300:
            res["runway_months"] = cash["val"] / -monthly
    return res


FORMS = {
    "S-3": "Shelf", "S-3ASR": "Shelf automático", "F-3": "Shelf (extranjera)",
    "F-3ASR": "Shelf automático (extranjera)",
    "S-1": "Registro de oferta o reventa", "F-1": "Registro de oferta o reventa",
    "424B5": "Suplemento de oferta (posible ATM o directa)",
    "424B4": "Prospecto final de oferta", "424B3": "Prospecto (a menudo reventa)",
    "424B1": "Prospecto de oferta", "EFFECT": "Registro declarado efectivo",
    "RW": "Registro retirado", "D": "Colocación privada",
    "NT 10-Q": "Retraso del 10-Q", "NT 10-K": "Retraso del 10-K",
}
ITEMS_8K = {"3.02": "Venta de acciones no registradas", "3.01": "Aviso de incumplimiento de cotización",
            "2.04": "Deuda acelerada", "1.03": "Quiebra o concurso"}


def analyse_filings(sub):
    rec = sub["filings"]["recent"]
    cik = int(sub["cik"])
    out = []
    for i, form in enumerate(rec["form"]):
        base = form[:-2] if form.endswith("/A") else form
        items = [x for x in (rec["items"][i] or "").split(",") if x in ITEMS_8K]
        if base in FORMS:
            what = FORMS[base]
        elif base in ("8-K",) and items:
            what = "; ".join(ITEMS_8K[x] for x in items)
        else:
            continue
        acc = rec["accessionNumber"][i]
        path = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
        out.append({"form": form, "base": base, "items": items, "date": rec["filingDate"][i],
                    "what": what, "url": path + (rec["primaryDocument"][i] or f"{acc}-index.htm")})
    oldest = rec["filingDate"][-1] if rec["filingDate"] else None
    return out, oldest


def latest_filings(sub):
    """Ultimos documentos de cualquier tipo relevante para un movimiento, sin los de directivos."""
    rec, cik, out = sub["filings"]["recent"], int(sub["cik"]), []
    for i, form in enumerate(rec["form"][:40]):
        if form.split("/")[0] in ("8-K", "6-K", "424B5", "424B4", "424B3", "S-1", "S-3", "F-1", "F-3", "10-Q", "10-K",
                                  "20-F", "SCHEDULE 13D", "SC 13D"):
            acc = rec["accessionNumber"][i]
            out.append({"form": form, "date": rec["filingDate"][i], "url":
                        f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
                        + (rec["primaryDocument"][i] or f"{acc}-index.htm")})
    return out[:10]


def signals(filings, fin, oldest, splits=()):
    today = date.today()
    ago = lambda n: (today - timedelta(days=n)).isoformat()
    out = []

    def add(level, title, detail, url=None):
        out.append({"level": level, "title": title, "detail": detail, "url": url})

    def recent(bases, n):
        return [f for f in filings if f["base"] in bases and f["date"] >= ago(n)]

    takedowns = recent(("424B5", "424B4", "424B1"), 180)
    if takedowns:
        add("alta", "Ofertas recientes", f"{len(takedowns)} prospecto(s) de oferta en 180 días; "
            f"el último, {takedowns[0]['form']} del {takedowns[0]['date']}.", takedowns[0]["url"])
    shelf = recent(("S-3", "S-3ASR", "F-3", "F-3ASR"), 3 * 365)
    if shelf:
        add("media", "Shelf posiblemente activo", f"{shelf[0]['form']} del {shelf[0]['date']}. "
            "Los shelfs suelen durar 3 años; comprueba si es efectivo y cuánto queda.", shelf[0]["url"])
    s1 = recent(("S-1", "F-1"), 270)
    if s1:
        add("media", "S-1/F-1 reciente", f"{s1[0]['form']} del {s1[0]['date']}. "
            "Puede ser una oferta nueva o la reventa de acciones y warrants.", s1[0]["url"])
    for code, level, n in (("3.02", "media", 180), ("3.01", "media", 365),
                           ("2.04", "alta", 365), ("1.03", "alta", 365)):
        hits = [f for f in filings if code in f["items"] and f["date"] >= ago(n)]
        if hits:
            add(level, ITEMS_8K[code], f"{len(hits)} 8-K con item {code} en {n} días; "
                f"el último, del {hits[0]['date']}.", hits[0]["url"])
    line = fin.get("line")
    if line:
        add("alta", "Línea de capital", f"Acuerdo para vender acciones poco a poco a un inversor"
            f"{', hasta ' + line['amount'] if line['amount'] else ''}. {line['form']} del {line['filed']}. "
            "Comprueba si sigue vigente.", line["url"])
    late = recent(("NT 10-Q", "NT 10-K"), 180)
    if late:
        add("media", "Informe con retraso", f"{late[0]['form']} del {late[0]['date']}.", late[0]["url"])

    runway = fin["runway_months"]
    if runway is not None:
        end = date.fromisoformat(fin["cash"]["date"])
        left = runway - (today - end).days / 30.44
        text = (f"{runway:.1f} meses de caja contados desde el {end}; "
                f"unos {max(left, 0):.1f} desde hoy si no ha entrado dinero y el gasto sigue igual.")
        if left < 6:
            add("alta", "Poca caja", text)
        elif left < 12:
            add("media", "Caja para menos de un año", text)

    hist = fin["shares_history"]
    if len(hist) > 1 and hist[-1]["date"] >= ago(400):
        last = hist[-1]
        cut = (date.fromisoformat(last["date"]) - timedelta(days=330)).isoformat()
        old = [h for h in hist if h["date"] <= cut]
        if old:
            pct = (last["adjusted"] / old[-1]["adjusted"] - 1) * 100
            if pct >= 20:
                add("alta" if pct >= 50 else "media", "Más acciones en circulación",
                    f"+{pct:.0f}% entre {old[-1]['date']} y {last['date']}, ajustado por splits.")
    for s in splits:
        if s["num"] < s["den"] and s["date"] >= ago(730):
            add("media", "Reverse split", f"{s['num']:g} por {s['den']:g} el {s['date']}.")
    if oldest and oldest > ago(3 * 365):
        add("info", "Historial incompleto", f"Solo se han revisado documentos desde {oldest}; "
            "puede haber un shelf anterior.")
    order = {"alta": 0, "media": 1, "info": 2}
    return sorted(out, key=lambda s: order[s["level"]])


def growth_12m(fin):
    hist = fin["shares_history"]
    if len(hist) < 2 or hist[-1]["date"] < (date.today() - timedelta(days=400)).isoformat():
        return None
    cut = (date.fromisoformat(hist[-1]["date"]) - timedelta(days=330)).isoformat()
    old = [h for h in hist if h["date"] <= cut]
    return (hist[-1]["adjusted"] / old[-1]["adjusted"] - 1) * 100 if old else None


def cash_today(fin, raises):
    """Caja declarada, menos el gasto hasta hoy, mas las ventas de acciones anunciadas despues del balance."""
    cash, burn = fin["cash"], fin["burn"]
    if not cash or cash["unit"] != "USD" or (date.today() - date.fromisoformat(cash["date"])).days > 400:
        return None
    if burn and burn["unit"] != "USD":
        return None
    later = [r for r in raises if r["filed"] > cash["date"]]
    monthly = min(burn["monthly"], 0) if burn else 0  # si genera caja no se da por hecho que siga igual
    gone = (date.today() - date.fromisoformat(cash["date"])).days / 30.44
    value = cash["value"] + monthly * gone + sum(r["amount"] for r in later)
    return {"value": max(value, 0), "spent": -monthly * gone, "raises": later,
            "months": max(value, 0) / -monthly if monthly else None}


def months_left(fin):
    if fin.get("cash_now") and fin["cash_now"]["months"] is not None and fin["runway_months"] is not None:
        return fin["cash_now"]["months"]
    if fin["runway_months"] is None:
        return None
    gone = (date.today() - date.fromisoformat(fin["cash"]["date"])).days / 30.44
    return max(fin["runway_months"] - gone, 0)


def dilution_meter(filings, fin):
    """Puntuacion 0-100 con reglas fijas y visibles. No es una probabilidad."""
    ago = lambda n: (date.today() - timedelta(days=n)).isoformat()
    has = lambda bases, n: any(f["base"] in bases and f["date"] >= ago(n) for f in filings)
    g, left, parts = growth_12m(fin), months_left(fin), []
    pts = 0 if g is None else 40 if g >= 100 else 30 if g >= 50 else 20 if g >= 20 else 8 if g >= 5 else 0
    parts.append({"what": "Aumento de acciones en un año", "points": pts, "max": 40,
                  "detail": "Sin dato" if g is None else f"{g:+.0f}%"})
    offer = has(("424B5", "424B4", "424B1"), 180)
    parts.append({"what": "Oferta en los últimos 6 meses", "points": 20 * offer, "max": 20,
                  "detail": "Sí" if offer else "No"})
    pts = 0 if left is None else 20 if left < 6 else 10 if left < 12 else 0
    parts.append({"what": "Necesidad de dinero", "points": pts, "max": 20,
                  "detail": f"{left:.1f} meses de caja".replace(".", ",") if left is not None
                  else "Genera caja" if fin["burn"] and fin["burn"]["monthly"] >= 0 else "Sin dato"})
    line = fin.get("line")
    shelf = has(("S-3", "S-3ASR", "F-3", "F-3ASR"), 1095) or has(("S-1", "F-1"), 270) or bool(line)
    parts.append({"what": "Registro para vender acciones", "points": 10 * shelf, "max": 10,
                  "detail": "Línea de capital" if line else "Sí" if shelf else "No"})
    priv = any("3.02" in f["items"] and f["date"] >= ago(180) for f in filings)
    parts.append({"what": "Acciones no registradas en 6 meses", "points": 10 * priv, "max": 10,
                  "detail": "Sí" if priv else "No"})
    score = sum(p["points"] for p in parts)
    level = "Mucha" if score >= 55 else "Media" if score >= 25 else "Poca"
    if g is None and level == "Poca":
        level = "Sin datos suficientes"  # sin el dato principal no se puede decir "poca"
    return {"score": score, "level": level,
            "parts": parts, "missing": [p["what"] for p in parts if p["detail"] == "Sin dato"]}


def china_link(sub, cik):
    """Sede en China/Hong Kong/Macao, o filiales chinas citadas en sus propios documentos."""
    where = country(sub) or ""
    if where in ("China", "Hong Kong", "Macao"):
        return {"kind": "sede", "detail": f"Sede declarada a la SEC: {where}."}
    q = urllib.parse.urlencode({"q": '"our PRC subsidiaries"', "ciks": f"{cik:010d}", "dateRange": "custom",
                                "startdt": (date.today() - timedelta(days=1095)).isoformat(),
                                "enddt": date.today().isoformat()})
    try:
        d = sec_json("https://efts.sec.gov/LATEST/search-index?" + q)["hits"]
    except (SourceError, KeyError, ValueError):
        return {"kind": "sin comprobar", "detail": "No se pudo comprobar si tiene filiales en China."}
    if not d["total"]["value"]:
        return None
    h = max(d["hits"], key=lambda h: h["_source"]["file_date"])
    acc, name = h["_id"].split(":", 1)
    return {"kind": "filiales", "detail": f"Sus documentos hablan de filiales propias en China ({d['total']['value']} "
            f"en 3 años; el último, {h['_source']['form']} del {h['_source']['file_date']}).",
            "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{name}"}


SPANISH = {"canada": "Canadá", "united kingdom": "Reino Unido", "japan": "Japón", "malaysia": "Malasia", "singapore": "Singapur",
           "ireland": "Irlanda", "germany": "Alemania", "france": "Francia", "switzerland": "Suiza", "netherlands": "Países Bajos",
           "greece": "Grecia", "cyprus": "Chipre", "taiwan": "Taiwán", "south korea": "Corea del Sur", "korea, republic of": "Corea del Sur",
           "thailand": "Tailandia", "philippines": "Filipinas", "united arab emirates": "Emiratos Árabes", "spain": "España", "italy": "Italia",
           "sweden": "Suecia", "denmark": "Dinamarca", "norway": "Noruega", "finland": "Finlandia", "belgium": "Bélgica", "luxembourg": "Luxemburgo",
           "brazil": "Brasil", "mexico": "México", "south africa": "Sudáfrica", "new zealand": "Nueva Zelanda", "cayman islands": "Islas Caimán",
           "virgin islands, british": "Islas Vírgenes Brit.", "british virgin islands": "Islas Vírgenes Brit.", "turkey": "Turquía", "kazakhstan": "Kazajistán",
           "monaco": "Mónaco", "peru": "Perú", "jordan": "Jordania", "poland": "Polonia", "hungary": "Hungría", "viet nam": "Vietnam", "macao": "Macao", "macau": "Macao"}


def country(sub):
    where = country_raw(sub)
    if (where or "").endswith(", Canada"):
        where = "Canada"  # la provincia sobra
    return SPANISH.get((where or "").lower(), where)


COUNTRIES = HERE / "paises.json"
_country_lock = threading.Lock()


def countries(tickers):
    """Pais de la sede de cada valor segun la SEC. Se guarda 30 dias en disco: cada valor cuesta una consulta."""
    today = date.today()
    with _country_lock:
        try:
            saved = json.loads(COUNTRIES.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
    out, new = {}, {}
    _role.bg = True  # rellena una columna: que no retrase la ficha que se este abriendo
    for t in tickers:
        hit = saved.get(t)
        if hit and hit["day"] >= (today - timedelta(days=30)).isoformat():
            out[t] = hit["country"]
            continue
        try:
            out[t] = country(sec_json(f"https://data.sec.gov/submissions/CIK{find_cik(t):010d}.json"))
            if out[t]:
                new[t] = {"country": out[t], "day": today.isoformat()}
        except (SourceError, KeyError, TypeError, ValueError):
            out[t] = None
    if new:
        with _country_lock:
            try:
                saved = json.loads(COUNTRIES.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
            saved.update(new)
            try:
                tmp = COUNTRIES.with_suffix(".tmp")
                tmp.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
                tmp.replace(COUNTRIES)
            except OSError:
                pass  # se volvera a consultar la proxima vez
    return out


def country_raw(sub):
    a = (sub.get("addresses") or {}).get("business") or {}
    if a.get("isForeignLocation"):
        return a.get("country") or a.get("stateOrCountryDescription") or None
    state = a.get("stateOrCountry") or ""
    if re.search(r"\d", state):  # los estados son dos letras; con cifra es otro pais (A6 Ontario, F4 China, K3 Hong Kong)
        return (a.get("stateOrCountryDescription") or state).split(", ")[-1]
    return f"Estados Unidos ({state})" if state else None


# gestoras de fondos de muchos clientes: su paquete se compra y se vende en el mercado
MANAGERS = re.compile(r"black ?rock|vanguard|state street|ssga|\bfmr\b|fidelity|dimensional fund|geode|t\.? ?rowe|invesco|wellington manag|jpmorgan|"
                      r"morgan stanley|goldman|schwab|northern trust|bank of america|ubs (?:group|ag)|capital (?:research|world|international)|janus|"
                      r"franklin res|royce|citadel|susquehanna|jane street|renaissance tech|two sigma|d\.? ?e\.? shaw|millennium|"
                      r"integrated core|alliancebernstein|barclays|legal & general|charles stanley|mizuho|aqr|van eck|vaneck|sprott asset|mirae|alps adv|federated hermes", re.I)


# un fondo con menos del 10% entra y sale del mercado; a partir de ahi la SEC lo trata como vinculado a la empresa
FUND = re.compile(r"advis|manag|capital|partners|fund|\blp\b|l\.p|investment|securities group|investors", re.I)


def big_holders(owners, filed13, adjust, total):
    """Accionistas con mas del 5% que no son directivos ni gestoras: [{what, shares, form, filed, url}].
    Junta la tabla de la empresa con los 13D y 13G; de cada uno vale la cifra mas reciente."""
    owners = owners or {}
    people, area = owners.get("people") or [], owners.get("notes") or ""
    first = group = adjust(owners["shares"], owners["filed"]) if owners else 0
    table = [dict(x, names=[x["name"]], form=owners["form"], filed=owners["filed"], url=owners["url"]) for x in owners.get("rows") or []]
    seen, picks = [], []
    for x in sorted(table + filed13, key=lambda x: x["filed"], reverse=True):
        if any(recent.same_holder(a, b) for a in x["names"] for y in seen for b in y["names"]):
            continue  # ya contado con una cifra mas nueva
        if x not in table and table and x["filed"] < (date.fromisoformat(owners["filed"]) - timedelta(days=60)).isoformat() \
                and not recent.cited(x["names"], area):
            continue  # la tabla de la empresa es posterior y ya no lo cita
        seen.append(x)
        n = adjust(x["shares"], x["filed"])
        if x["pct"] and n / total * 100 > 1.5 * x["pct"] + 1:
            continue  # la cifra esta en otra escala: un split o un ADR que no se ha podido ajustar
        fund = "IA" in x.get("kinds", ()) or any(FUND.search(a) for a in x["names"])
        if n < (0.1 if fund else 0.045) * total or any(MANAGERS.search(a) for a in x["names"]):
            continue
        if any(recent.same_holder(a, p) for a in x["names"] for p in people) or recent.run_by(x["names"], people, area):
            if n <= group * 1.02:
                continue  # va incluido en el total de directivos
            n, group = n - group, n  # tiene mas de lo que suma ese total: se anade solo la diferencia
        picks.append(dict(x, shares=n))
    out, used = [], first
    for x in sorted(picks, key=lambda x: -x["shares"]):
        n = x["shares"]
        if any(abs(n / y["shares"] - 1) < (0.15 if recent.alike(x["names"], y["who"]) else 0.002) for y in out) or used + n > 0.97 * total or 0.3 * total < n <= first:
            continue  # la misma cifra con otro nombre, o un paquete que ya cuenta el total de directivos
        if n < 0.03 * total:
            continue  # lo que le queda, quitado lo que ya suma el total de directivos, es poco
        used += n
        out.append({"what": "Accionista: " + recent.clean_name(x["names"][0]), "shares": n, "big": True, "who": x["names"], **{k: x[k] for k in ("form", "filed", "url")}})
    return [{k: v for k, v in x.items() if k != "who"} for x in out]


def in_scale(fin, splits):
    """Pasa una cifra declarada en una fecha a las acciones de hoy: ratio del ADR o splits posteriores."""
    def adjust(n, filed):
        if fin["ads"]:
            return n / fin["ads"]
        for s in splits:
            if s["date"] > filed:
                n *= s["num"] / s["den"]
        return n
    return adjust


def tighten(fin, owners, filed13, splits):
    """Resta del float los accionistas con mas del 5%. `wide` guarda el float que solo resta directivos."""
    hist = fin["shares_history"]
    if not hist or hist[-1]["date"] < (date.today() - timedelta(days=400)).isoformat():
        return fin["float_est"]
    est, total = fin["float_est"], hist[-1]["adjusted"]
    table = est and est.get("parts")
    big = big_holders(owners if table else None, filed13, in_scale(fin, splits), total)
    held = sum(x["shares"] for x in big)
    if table:
        left = est["shares"] - held
        if left < 0.02 * total:  # bloqueos, folletos y grandes accionistas se pisan: no se resta dos veces
            return dict(est, wide=est["shares"], big=[])
        return dict(est, shares=left, wide=est["shares"], big=big, parts=est["parts"] + big)
    if est:  # float declarado en dolares: ya descuenta a los controladores, asi que no se suman ambas cosas
        return dict(est, shares=min(est["shares"], total - held), wide=est["shares"], big=big if total - held < est["shares"] else [])
    if held:
        return {"shares": total - held, "date": max(x["filed"] for x in big), "parts": big, "wide": None, "big": big, "partial": True}
    return None


def float_from_owners(fin, owners, locks, splits, resale=None):
    """Acciones en circulacion menos directivos y menos ventas privadas aun bloqueadas."""
    hist = fin["shares_history"]
    if not owners or not hist or hist[-1]["date"] < (date.today() - timedelta(days=400)).isoformat():
        return None

    adjust = in_scale(fin, splits)
    total, parts = hist[-1]["adjusted"], []
    parts.append({"what": "Directivos", "shares": adjust(owners["shares"], owners["filed"]), **{
        k: owners[k] for k in ("form", "filed", "url")}})
    for k in locks:
        if k["filed"] <= hist[-1].get("filed", hist[-1]["date"]):
            parts.append({"what": f"Bloqueadas hasta {k['until']}", "shares": adjust(k["shares"], k["filed"]),
                          "form": k["form"], "filed": k["filed"], "url": k["url"]})
    if resale and not locks and resale["filed"] <= hist[-1].get("filed", hist[-1]["date"]):
        n = adjust(resale["shares"], resale["filed"])
        if n + parts[0]["shares"] < total:
            parts.append({"what": "Inversores privados", "shares": n, "free": resale["form"] == "424B3",
                          **{k: resale[k] for k in ("form", "filed", "url")}})
    est = total - sum(p["shares"] for p in parts)
    if not 0 < est <= total:
        return None
    return {"shares": est, "date": owners["filed"], "parts": parts}


def dollars(text):
    m = re.search(r"([\d.,]*\d)(?: (million|billion))?", text or "")
    return float(m[1].replace(",", "")) * {"million": 1e6, "billion": 1e9}.get(m[2], 1) if m else None


def overhead_supply(fin, facts, listed, unsure, price, splits):
    """Acciones nuevas que pueden salir al mercado, comparadas con las que ya circulan."""
    hist = fin["shares_history"]
    if not hist or hist[-1]["date"] < (date.today() - timedelta(days=400)).isoformat():
        return None

    def factor(filed):
        k = 1 / fin["ads"] if fin["ads"] else 1
        for s in () if fin["ads"] else splits:
            k *= s["num"] / s["den"] if s["date"] > filed else 1
        return k

    def convert(src):
        k = factor(src["filed"])
        return [{**r, "shares": r["shares"] * k, "price": r["price"] / k if r["price"] else None,
                 **{x: src[x] for x in ("form", "filed", "url")}} for r in src["rows"]]
    rows = convert(listed) if listed else []
    if not rows:  # respaldo: total que el informe periodico deja fuera del beneficio por accion
        old = (date.today() - timedelta(days=300)).isoformat()
        a = [r for r in fact_rows(facts, [("us-gaap", "AntidilutiveSecuritiesExcludedFromComputationOfEarningsPerShareAmount")])
             if r["end"] >= old and r["val"] > 0]
        if a:
            r = max(a, key=lambda r: (r["end"], r["val"]))
            rows = [{"kind": "Total del informe", "shares": r["val"] * factor(r["filed"]), "price": None, "form": r["form"],
                     "filed": r["filed"], "url": None, "quote": "Warrants, convertibles y opciones que el informe suma en una sola cifra."}]
    line = fin.get("line")
    top = dollars(line["amount"]) if line else None
    if top and price:
        rows.append({"kind": "Línea de capital", "shares": top / price, "price": None, "quote": line["quote"],
                     **{x: line[x] for x in ("form", "filed", "url")}})
    maybe = []
    for p in fin.get("prefs") or []:
        n = p["shares"] * factor(p["filed"])
        row = {"kind": "Preferentes " + p["series"].replace("Series", "serie"), "shares": n, "price": None, "quote": p["quote"],
               **{x: p[x] for x in ("form", "filed", "url")}}
        if hist[-1]["date"] > p["filed"] and hist[-1]["adjusted"] >= n:
            maybe.append(row)  # el total ya es mayor: pueden haberse convertido
            continue
        rows.append(row)
    maybe += convert(unsure) if unsure and not listed else []
    if not rows:
        return {"shares": None, "pct": None, "level": None, "rows": [], "maybe": maybe}
    total = sum(r["shares"] for r in rows)
    for r in rows:
        r["live"] = None if not r["price"] or not price else r["price"] <= price
    pct = total / hist[-1]["adjusted"] * 100
    return {"shares": total, "pct": pct, "level": "Mucho" if pct >= 50 else "Medio" if pct >= 20 else "Poco",
            "rows": sorted(rows, key=lambda r: -r["shares"]), "maybe": maybe}


def estimate_float(fin, bars):
    """Float en dolares declarado / precio de esa fecha = float en acciones entonces.
    Se supone que las acciones de directivos no cambian y que todo lo emitido despues es float."""
    pf, hist = fin["public_float"], fin["shares_history"]
    if not pf or not hist or not bars or bars[0]["date"] > pf["date"]:
        return None
    if hist[-1]["date"] < (date.today() - timedelta(days=400)).isoformat():
        return None
    when = date.fromisoformat(pf["date"])
    near = min(hist, key=lambda h: abs((date.fromisoformat(h["date"]) - when).days))
    if abs((date.fromisoformat(near["date"]) - when).days) > 120:
        return None
    then = pf["value"] / [b for b in bars if b["date"] <= pf["date"]][-1]["c"]
    if not 0 < then <= near["adjusted"] * 1.05:
        return None
    est = hist[-1]["adjusted"] - max(near["adjusted"] - then, 0)
    return {"shares": est, "date": pf["date"]} if est > 0 else None


def add_cash(facts, reports):
    """Anade a `facts` la caja de los balances trimestrales que la base de la SEC no recoge."""
    rows = [r for r in fact_rows(facts, [("ifrs-full", "CashAndCashEquivalents"), ("us-gaap", "CashAndCashEquivalentsAtCarryingValue")])
            if r["val"] > 0 and r["end"] >= (date.today() - timedelta(days=730)).isoformat()]
    known = {r["val"]: (r["end"], r["unit"]) for r in rows}
    newest = max((r["end"] for r in rows), default="")
    for filed, _, text in reports if known else ():
        b = recent.balance_cash(text, filed, known)
        if b and b["date"] > newest:
            for tag, val in (("CashAndCashEquivalents", b["cash"]), ("CurrentInvestments", b["invest"])):
                if val:
                    facts["facts"].setdefault("ifrs-full", {}).setdefault(tag, {"units": {}})["units"].setdefault(b["unit"], []).append(
                        {"end": b["date"], "val": val, "form": "6-K", "filed": filed})
            return


def head_of(sub):
    return next(iter(sub["filings"]["recent"]["accessionNumber"]), None)


_checked = {}


def sheet(ticker):
    """La ficha guardada, si la empresa no ha presentado nada desde entonces. Se mira cada 2 minutos con una sola consulta."""
    key = ("/api/sec", ticker)
    hit = _cache.get(key)
    if hit and not hit[1]["partial"] and time.time() - hit[0] < 1800 and time.time() - max(hit[0], _checked.get(ticker, 0)) > 120:
        try:
            _checked[ticker] = time.time()
            if head_of(sec_json(f"https://data.sec.gov/submissions/CIK{hit[1]['cik']:010d}.json")) != hit[1]["head"] and _cache.get(key) is hit:
                _cache.pop(key, None)
        except (SourceError, KeyError, TypeError, ValueError):
            pass  # sin respuesta se sigue con la guardada, que caduca igual a los 30 minutos
    return cached(key, 1800, lambda: sec_report(ticker))


def sec_report(ticker):
    _missed.n = 0
    cik = find_cik(ticker)
    sub = sec_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
    warnings, reads = [], bool(config().get("sec_contact"))

    def get_facts():
        try:
            return sec_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"), None
        except SourceError as e:
            return {}, f"Sin datos financieros XBRL. {e}"

    def get_hist():
        try:
            return cached(("hist", ticker), 45, lambda: market.history(fetch, ticker)), None
        except (SourceError, KeyError, TypeError, ValueError, IndexError):
            return {"splits": [], "bars": []}, "Sin historial de precios: las acciones no están ajustadas por splits."

    def get_cover():
        try:
            return recent.annual_cover(sec_doc, sub)
        except SourceError:
            return None

    def get_deals():
        prefetch(recent.deal_urls(sub))
        return recent.deals(sec_doc, sub)

    def get_holders():
        prefetch([url for _, url in recent.holder_urls(sub)])
        return recent.holders(sec_doc, sub)

    def get_supply():
        found = recent.supply(sec_doc, sub)
        return found, None if found else recent.registered(sec_doc, sub)
    # lecturas que no dependen unas de otras, a la vez: esperar a la SEC es casi todo el tiempo de una ficha
    jobs = [get_facts, get_hist, lambda: china_link(sub, cik)]
    if reads:
        jobs += [get_cover, get_deals, get_supply, lambda: recent.ownership(sec_doc, sub), lambda: recent.resales(sec_doc, sub), get_holders]
    (facts, no_facts), (hist, no_hist), china, *read = together(*jobs)
    warnings += [w for w in (no_facts, no_hist) if w]
    splits = hist["splits"]
    cover, ratio, resale = None, None, None
    merged, extra, owners, filed13, deal, listed, unsure = [], None, None, [], {"locks": [], "line": None, "prefs": [], "raises": [], "common": []}, None, None
    if reads:
        cover, deal, (listed, unsure), owners, resale, filed13 = read
        merged = recent.merge_xbrl(sec_doc, sub, facts)
        ends = [x["end"] for x in fact_rows(facts, [("dei", "EntityCommonStockSharesOutstanding")])]
        since = max(ends, default=(cover or {}).get("date") or "2000-01-01")
        last = max((x for x in fact_rows(facts, [("dei", "EntityCommonStockSharesOutstanding")]) if x["val"] > 0),
                   key=lambda x: (x["end"], x["filed"]), default=None)
        reports = []
        if any(f.startswith("6-K") for f in sub["filings"]["recent"]["form"][:60]):
            reports = recent.quarterly(sec_doc, sub, since)
            add_cash(facts, reports)
        extra = recent.latest_shares(sec_doc, sub, since, known=(last["end"], last["val"]) if last else None, reports=reports)
        if not extra and not ends and cover and cover["shares"]:
            extra = {k: cover[k] for k in ("shares", "date", "form", "filed", "url", "quote")}
        if cover and (cover["ads"] or 0) > 1:
            ratio = cover["ads"]
            for x in splits:  # en un ADR, Yahoo anota como split el cambio de ratio
                if x["date"] > cover["filed"]:
                    ratio *= x["den"] / x["num"]
    fin = analyse_facts(facts, splits, extra, ratio)
    if fin["cash"] and fin["cash"]["unit"] != "USD":
        try:
            unit = fin["cash"]["unit"]
            fin["cash"]["usd"] = fin["cash"]["value"] * cached(("fx", unit), 21600, lambda: market.rate(fetch, unit))
        except (SourceError, KeyError, TypeError, ValueError, IndexError):
            pass  # sin cambio de moneda se muestra solo la original
    fin["ads"] = ratio
    fin["shares_source"] = extra
    fin["merged"] = merged
    fin["float_est"] = float_from_owners(fin, owners, deal["locks"], splits, resale) or estimate_float(fin, hist["bars"])
    if fin["float_est"] and not fin["float_est"].get("parts") and fin["float_est"]["shares"] > 0.995 * fin["shares_history"][-1]["adjusted"]:
        fin["float_est"] = None  # la empresa declaro como publico todo su capital: no dice nada del float
    fin["float_est"] = tighten(fin, owners, filed13, splits)
    fin["line"], fin["prefs"] = deal["line"], deal["prefs"]
    fin["cash_now"] = cash_today(fin, deal["raises"])
    last_day = fin["shares_history"][-1]["date"] if fin["shares_history"] else "9999"
    for x in deal["common"]:
        if x["filed"] > last_day and (not extra or x["filed"] > extra["filed"]):
            warnings.append(f"Acciones sin contar: el {x['form']} del {x['filed']} habla de {x['shares']:,} acciones emitidas después del último total ({last_day}). "
                            .replace(",", ".") + "Las reales son más.")
            break
    sale = next((x for x in latest_filings(sub) if x["form"] in ("424B5", "424B4") and x["date"] > last_day), None)
    if sale and not any("sin contar" in w for w in warnings):
        warnings.append(f"Hay un folleto de venta ({sale['form']} del {sale['date']}) posterior al último recuento de acciones ({last_day}): "
                        "puede haber más acciones y más float de lo que ves.")
    fin["supply"] = overhead_supply(fin, facts, listed, unsure, (hist.get("quote") or {}).get("price"), splits)
    if facts and not fin["shares_history"]:
        warnings.append("La SEC no da el total de acciones en este formato; mira la portada del último informe.")
    limit = (date.today() - timedelta(days=200)).isoformat()
    for label, d in (("acciones", fin["shares_history"][-1]["date"] if fin["shares_history"] else None),
                     ("caja", fin["cash"]["date"] if fin["cash"] else None)):
        if d and d < limit:
            warnings.append(f"Dato de {label} antiguo ({d}). Mira informes más recientes en EDGAR.")
    partial = getattr(_missed, "n", 0)
    if partial:
        warnings.insert(0, f"Ficha incompleta: la SEC no ha dejado leer {partial} documento{'s' if partial > 1 else ''}. "
                           "Acciones, float, caja y overhead pueden estar anticuados. Vuelve a cargarla en unos minutos.")
    jump = None if partial else compare_saved(ticker, fin, splits)
    if jump:
        warnings.append(jump)
    filings, oldest = analyse_filings(sub)
    return {"ticker": ticker, "partial": bool(partial), "cik": cik, "name": sub["name"], "sector": sub.get("sicDescription"), "country": country(sub),
            "exchange": ", ".join(x for x in sub.get("exchanges", []) if x),
            "incorporated": sub.get("stateOfIncorporationDescription"),
            "latest": latest_filings(sub), "filings": filings[:60], "signals": signals(filings, fin, oldest, splits),
            "meter": dilution_meter(filings, fin), "months_left": months_left(fin), "growth": growth_12m(fin),
            "china": china, "head": head_of(sub), "warnings": warnings, **fin}


# ---------- Informes ----------
def quote_report(ticker):
    h = cached(("hist", ticker), 45, lambda: market.history(fetch, ticker))
    b = h["bars"]
    split_days = {s["date"] for s in h["splits"]}
    gap = (b[-1]["o"] / b[-2]["c"] - 1) * 100 if len(b) > 1 and b[-1]["date"] not in split_days else None
    return {"quote": h["quote"], "splits": h["splits"], "gap": gap,
            "bars": [[x["date"], x["c"], x["v"]] for x in b[-504:]],
            "gaps": {str(g): market.gap_stats(h, g) for g in (10, 20, 30, 50, 70, 100)},
            "overhead": market.overhead(h)}


def extended_report(ticker):
    return {"price": market.extended_price(fetch, ticker)}


def docs_report(ticker):
    rep = sheet(ticker)

    def build():
        reads = bool(config().get("sec_contact"))
        found, terms = together(lambda: docs.instruments(sec_json, rep["cik"], lambda fn, xs: together(*[lambda x=x: fn(x) for x in xs])),
                                lambda: docs.read_terms(sec_doc, rep["filings"], fetch_all=prefetch) if reads else None)
        return {"instruments": found, "terms": terms}
    return cached(("docs", ticker, rep["head"]), 1800, build)


def news_report(ticker):
    out = market.news(fetch, ticker)
    try:
        latest = sheet(ticker)["latest"]
    except SourceError:
        latest = []
    return dict(out, catalyst=market.catalyst(out["news"], latest))


STUDY = HERE / "gaps_mercado.json"
_study = {"running": False, "done": 0, "total": 0, "error": None}


def run_study():
    def work():
        try:
            def progress(done, total):
                _study.update(done=done, total=total)
            res = market.gap_study(fetch, cached("universe", 86400, lambda: market.universe(fetch)), progress)
            if res["stocks"] < res["failed"]:
                raise SourceError("Yahoo ha rechazado la mayoría de las consultas. Prueba más tarde.")
            STUDY.write_text(json.dumps(res), encoding="utf-8")
        except Exception as e:
            _study["error"] = str(e)
        finally:
            _study["running"] = False
    with _lock:
        if _study["running"]:
            return
        _study.update(running=True, done=0, total=0, error=None)
    threading.Thread(target=work, daemon=True).start()


def study_state():
    data = None
    if not _study["running"] and STUDY.exists():
        data = json.loads(STUDY.read_text(encoding="utf-8"))
    return dict(_study, data=data)


def mini_report(ticker):
    """Resumen por fila del scanner. Cada fuente puede faltar sin tumbar las demas."""
    out = {}
    try:
        q = cached(("/api/quote", ticker), 120, lambda: quote_report(ticker))
        g = q["gaps"]["20"]
        out.update(gap=q["gap"], gaps=g["count"], red=g.get("red_n", 0), green=g.get("green_n", 0),
                   relvol=q["quote"]["volume"] / q["quote"]["avg_volume"] if q["quote"]["avg_volume"] else None)
        price, volume = q["quote"]["price"], q["quote"]["volume"] or 0
        out["trapped"] = q["overhead"] and q["overhead"]["pct"]
    except (SourceError, KeyError, TypeError, ValueError, IndexError):
        price, volume = None, 0
    try:
        s = sheet(ticker)
        h = s["shares_history"]
        fresh = h and h[-1]["date"] >= (date.today() - timedelta(days=400)).isoformat()
        levels = [x["level"] for x in s["signals"]]
        net = s["net"] and (s["net"]["quarters"] or s["net"]["annual"])
        out.update(score=s["meter"]["score"], level=s["meter"]["level"], missing=bool(s["meter"]["missing"]),
                   left=s["months_left"], burns=s["burn"]["monthly"] < 0 if s["burn"] else None,
                   net=net[-1]["val"] if net else None, unit=net[-1]["unit"] if net else None,
                   china=s["china"] and s["china"]["kind"], country=s["country"], sector=s["sector"], high=levels.count("alta"), medium=levels.count("media"),
                   foreign=bool(h) and h[-1]["form"].startswith(("20-F", "40-F")) and not s["ads"],
                   old=bool(h) and h[-1]["date"] < (date.today() - timedelta(days=120)).isoformat(),
                   doubt=s["partial"] or bool(h) and volume > 20 * h[-1]["adjusted"], partial=s["partial"],
                   cap=price * h[-1]["adjusted"] if fresh and price else None,
                   supply=s["supply"] and s["supply"]["pct"], supply_level=s["supply"] and s["supply"]["level"],
                   float=s["float_est"]["shares"] if s["float_est"] else None)
    except (SourceError, KeyError, TypeError, ValueError) as e:
        out["error"] = str(e)
    try:
        if price:
            ext = cached(("/api/extended", ticker), 60, lambda: extended_report(ticker))["price"]
            out["ext"] = (ext / price - 1) * 100 if ext else None
    except (SourceError, KeyError, TypeError, ValueError, IndexError):
        pass
    try:
        out["catalyst"] = cached(("/api/news", ticker), 120, lambda: news_report(ticker))["catalyst"]
    except (SourceError, KeyError, TypeError, ValueError):
        out["catalyst"] = None
        out["news_failed"] = True
    return out


NIGHT = HERE / "noche.json"
_night = {}
_warm_lock = threading.Lock()


def screener_now():
    r = cached("screener", 60, screener)  # dos paginas abiertas comparten la misma lectura del mercado
    if config().get("sec_contact") and _warm_lock.acquire(blocking=False):
        threading.Thread(target=warm, args=(r,), daemon=True).start()
    return r


def movers(r, limit=20):
    """Las que mas suben ahora con los filtros de salida del scanner: son las que se suelen abrir."""
    view = r["state"] if r["state"] != "closed" else "regular"
    good = [x for x in r["rows"] if view in x and 0.01 <= x[view]["price"] <= 20 and x[view]["change"] >= 5
            and (x[view]["volume"] >= 500000 if view == "regular" else x[view].get("bars", 3) >= 3)]
    return [x["ticker"] for x in sorted(good, key=lambda x: -x[view]["change"])[:limit]]


def warm(r):
    """Prepara de fondo esas fichas, de una en una y cediendo el paso a lo que pida el usuario."""
    try:
        _role.bg = True
        for t in movers(r):
            if _sec_pause[0] > time.time():
                break
            try:
                sheet(t)
            except Exception:
                continue  # si falla, se vera el motivo al abrirla
    finally:
        _warm_lock.release()


def screener():
    r = market.scan(fetch, cached("universe", 86400, lambda: market.universe(fetch)), cached("prices", 43200, dict))
    if not _night:
        try:
            _night.update(json.loads(NIGHT.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    if r["state"] == "night":
        _night.clear()
        _night.update(date=r["dates"]["night"], count=r["counts"]["night"], rows={x["ticker"]: x["night"] for x in r["rows"] if "night" in x})
        try:
            tmp = NIGHT.with_suffix(".tmp")
            tmp.write_text(json.dumps(_night), encoding="utf-8")
            tmp.replace(NIGHT)
        except OSError:
            pass  # solo se perderia al reiniciar la app
    elif _night:  # la fuente solo da la sesion nocturna mientras dura: se conserva la ultima leida
        r["dates"]["night"], r["counts"]["night"] = _night["date"], _night["count"]
        for x in r["rows"]:
            if x["ticker"] in _night["rows"]:
                x["night"] = _night["rows"][x["ticker"]]
    return r


# ---------- Vigilancia ----------
SAVED = HERE / "cifras_anteriores.json"
_saved_lock = threading.Lock()


def compare_saved(ticker, fin, splits):
    """Compara las acciones con las de la ultima consulta y avisa si cambian de golpe sin un split."""
    hist = fin["shares_history"]
    if not hist:
        return None
    now, today = hist[-1]["adjusted"], date.today().isoformat()
    with _saved_lock:
        try:
            data = json.loads(SAVED.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        old = data.get(ticker)
        text = old.get("text") if old and old.get("until", "") >= today else None
        if old:
            before = old["shares"]
            for s in splits:
                if s["date"] > old["day"]:
                    before *= s["num"] / s["den"]
            ratio = now / before if before else 1
            if ratio > 1.5 or ratio < 0.67:
                text = (f"Las acciones han pasado de {before:,.0f} a {now:,.0f} desde la lectura del {old['day']}. "
                        .replace(",", ".") + "Puede ser una emisión real o una lectura errónea: compruébalo en el documento.")
        data[ticker] = {"shares": now, "day": today, "text": text,
                        "until": (old or {}).get("until", "") if old and text == old.get("text") else (date.today() + timedelta(days=7)).isoformat()}
        tmp = SAVED.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(SAVED)
        except OSError:
            pass  # archivo ocupado: se guardara en la proxima consulta, sin tumbar la ficha
    return text


# Contraste con las plataformas de pago: el usuario copia lo que ve y se guarda junto a la cifra de la app.
CONTRAST = HERE / "contrastes.json"
SOURCES = ("Dilution Tracker", "Flash Research", "Ask Edgar", "Otra")
FIELDS = ("shares", "float", "cash")


def contrasts():
    try:
        return json.loads(CONTRAST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_contrasts(rows):
    tmp = CONTRAST.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONTRAST)


def change_contrasts(data):
    if "delete" in data:
        with _saved_lock:
            save_contrasts([r for r in contrasts() if r["id"] != data["delete"]])
        return
    ticker, source = str(data.get("ticker", "")).strip().upper(), data.get("source")
    theirs = {k: float(data[k]) for k in FIELDS if isinstance(data.get(k), (int, float)) and 0 < data[k] < 1e15}
    if not TICKER_RE.match(ticker) or source not in SOURCES or not theirs:
        raise ValueError("Pon el ticker y al menos una cifra.")
    s = sheet(ticker)
    cash = s["cash"]
    ours = {"shares": s["shares_history"][-1]["adjusted"] if s["shares_history"] else None,
            # Dilution Tracker solo resta a los directivos; Flash y las demas, tambien a los grandes accionistas
            "float": s["float_est"][("wide" if source == "Dilution Tracker" and s["float_est"].get("wide") else "shares")] if s["float_est"] else None, "cash": (s.get("cash_now") or {}).get("value", cash.get("usd", cash["value"])) if cash else None}
    if cash and cash["unit"] != "USD" and "usd" not in cash:  # en otra moneda no se puede comparar
        theirs.pop("cash", None)
        if not theirs:
            raise ValueError(f"La caja de {ticker} está en {cash['unit']} y no se puede comparar en dólares.")
    with _saved_lock:
        rows = contrasts()
        rows.append({"id": time.time_ns() // 1000000, "day": date.today().isoformat(), "ticker": ticker, "source": source,
                     "theirs": theirs, "ours": {k: ours[k] for k in theirs}})
        save_contrasts(rows)


# Documentos que no cambian y cuya respuesta se comprobo a mano: si el lector deja de acertar, algo se ha roto.
CONTROL = "https://data.sec.gov/submissions/CIK0001787803.json"
CONTROL_DAY, CONTROL_SHARES = "2026-12-02", 26330471


def health():
    """Comprueba en vivo cada fuente. Cada prueba da (estado, detalle) y ninguna tumba a las demas."""
    today = date.today()
    fresh = (today - timedelta(days=5)).isoformat()  # deja margen para fines de semana y festivos

    def prices():
        h = market.history(fetch, "AAPL", "1mo")
        last, q = h["bars"][-1], h["quote"]
        if last["date"] < fresh:
            return "mal", f"El último precio es del {last['date']}."
        if not 0.5 < q["price"] / last["c"] < 2:
            return "mal", "El precio y el gráfico no coinciden."
        return "bien", f"Última sesión: {last['date']}."

    def scanner():
        r = screener_now()
        if not r["rows"] or r["failed"] > r["scanned"] * 0.15:
            return "mal", f"Fallan unos {r['failed']} de {r['scanned']} valores."
        if r["time"][:10] < fresh:
            return "mal", f"La última operación es del {r['time']}."
        return ("aviso" if r["failed"] else "bien"), f"{r['counts']['regular']} de {r['scanned']} valores con datos."

    def filings():
        f = sec_json("https://data.sec.gov/submissions/CIK0000320193.json")["filings"]["recent"]["filingDate"][0]
        ok = f >= (today - timedelta(days=100)).isoformat()
        return ("bien" if ok else "mal"), f"Responde. Último documento de control: {f}."

    def accounts():
        rows = fact_rows(sec_json("https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"),
                         [("us-gaap", "CashAndCashEquivalentsAtCarryingValue")])
        end = max(r["end"] for r in rows)
        ok = end >= (today - timedelta(days=200)).isoformat()
        return ("bien" if ok else "mal"), f"Último balance de control: {end}."

    def reader():
        if not config().get("sec_contact"):
            return "aviso", "Falta el email de contacto en Ajustes: no se pueden leer los documentos."
        r = sec_json(CONTROL)["filings"]["recent"]
        for i, d in enumerate(r["filingDate"]):
            if d == CONTROL_DAY and r["form"][i] in ("6-K", "424B5"):
                url = f"https://www.sec.gov/Archives/edgar/data/1787803/{r['accessionNumber'][i].replace('-', '')}/{r['primaryDocument'][i]}"
                if any(n == CONTROL_SHARES for _, n, _ in recent.shares_in(docs.to_text(sec_text(url)), d)):
                    return "bien", f"Lee {CONTROL_SHARES:,} acciones en el documento de control, como debe.".replace(",", ".", 2)
        return "mal", "No encuentra la cifra conocida en el documento de control."

    def study():
        d = study_state()["data"]
        if not d:
            return "aviso", "Aún no se ha hecho."
        old = (today - date.fromisoformat(d["made"][:10])).days
        return ("aviso" if old > 14 else "bien"), f"Hecho hace {old} días." + (" Conviene actualizarlo." if old > 14 else "")
    out = []
    for name, use, fn in (("Precios", "Yahoo", prices), ("Scanner", "Yahoo y Nasdaq Trader", scanner), ("Documentos", "SEC", filings),
                          ("Cuentas", "SEC", accounts), ("Lectura de documentos", "Prueba con respuesta conocida", reader),
                          ("Estudio de gaps", "Guardado en tu ordenador", study)):
        try:
            state, detail = fn()
        except SourceError as e:
            state, detail = "mal", str(e)
        except Exception as e:
            state, detail = "mal", f"La fuente ha cambiado de formato ({type(e).__name__})."
        out.append({"name": name, "source": use, "state": state, "detail": detail})
    states = [c["state"] for c in out]
    return {"state": "mal" if "mal" in states else "aviso" if "aviso" in states else "bien", "checks": out,
            "time": time.strftime("%Y-%m-%d %H:%M")}


# ---------- HTTP ----------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        """Bloquea que otra web use este servidor (y tus claves)."""
        hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        origin = self.headers.get("Origin")
        site = self.headers.get("Sec-Fetch-Site", "none")
        ok = (self.headers.get("Host") in hosts and site in ("none", "same-origin")
              and (origin is None or origin.removeprefix("http://") in hosts))
        if not ok:
            self.send(403, {"error": "Acceso no permitido"})
        return ok

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/":
            return self.send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if not self.local():
            return
        ticker = urllib.parse.parse_qs(url.query).get("t", [""])[0].strip().upper()
        try:
            if url.path == "/api/config":
                c = config()
                return self.send(200, {k: bool(c.get(k)) for k in KEYS})
            if url.path == "/api/gapstudy":
                return self.send(200, study_state())
            if url.path == "/api/contrasts":
                return self.send(200, {"rows": contrasts(), "sources": SOURCES})
            if url.path == "/api/health":
                return self.send(200, cached("health", 60, health))
            if url.path == "/api/screener":
                return self.send(200, screener_now())
            if url.path == "/api/countries":
                names = [t for t in ticker.split(",") if TICKER_RE.match(t)][:10]
                return self.send(200, countries(names))
            routes = {"/api/sec": (sheet, 0), "/api/quote": (quote_report, 30), "/api/docs": (docs_report, 0),
                      "/api/news": (news_report, 120), "/api/extended": (extended_report, 60), "/api/mini": (mini_report, 120)}
            if url.path not in routes:
                return self.send(404, {"error": "No existe"})
            if not TICKER_RE.match(ticker):
                return self.send(400, {"error": "Ticker no válido"})
            fn, ttl = routes[url.path]
            self.send(200, cached((url.path, ticker), ttl, lambda: fn(ticker)) if ttl else fn(ticker))  # con 0, la funcion lleva su propio guardado
        except SourceError as e:
            self.send(502, {"error": str(e)})
        except ConnectionError:
            pass  # el navegador cerro la pagina antes de recibir la respuesta
        except Exception as e:
            print("Error:", type(e).__name__, e, file=sys.stderr)
            self.send(500, {"error": f"Error interno ({type(e).__name__})"})

    def do_POST(self):
        if not self.local():
            return
        if self.path == "/api/gapstudy":
            run_study()
            return self.send(200, study_state())
        if self.path == "/api/contrasts":
            try:
                change_contrasts(json.loads(self.rfile.read(min(int(self.headers["Content-Length"]), 10000))))
                return self.send(200, {"rows": contrasts(), "sources": SOURCES})
            except SourceError as e:
                return self.send(502, {"error": str(e)})
            except (ValueError, TypeError, AttributeError) as e:
                return self.send(400, {"error": str(e) if type(e) is ValueError else "Datos no válidos"})
        if self.path != "/api/config":
            return self.send(404, {"error": "No existe"})
        try:
            data = json.loads(self.rfile.read(min(int(self.headers["Content-Length"]), 10000)))
            c = config()
            for k in KEYS:
                v = str(data.get(k, "")).strip()
                if v == "-":
                    c.pop(k, None)
                elif v:
                    if not v.isascii() or not v.isprintable():
                        return self.send(400, {"error": f"Caracteres no válidos en {k}"})
                    c[k] = v
            CONFIG.write_text(json.dumps(c, indent=2), encoding="utf-8")
            _cache.clear()
            self.send(200, {k: bool(c.get(k)) for k in KEYS})
        except (ValueError, TypeError, AttributeError):
            self.send(400, {"error": "Datos no válidos"})


if __name__ == "__main__":
    ThreadingHTTPServer.allow_reuse_address = False
    ThreadingHTTPServer.request_queue_size = 128  # el scanner pide muchas filas a la vez
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print(f"El puerto {PORT} ya esta en uso; probablemente la app ya esta abierta.")
        if "--no-browser" not in sys.argv:
            webbrowser.open(f"http://127.0.0.1:{PORT}")
        sys.exit(1)
    print(f"Dilution Tracker en http://127.0.0.1:{PORT}  (Ctrl+C para cerrar)")
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    threading.Thread(target=lambda: screener_now(), daemon=True).start()  # la primera lectura es la mas larga: se adelanta
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
