"""Lectura de documentos de la SEC: instrumentos de dilucion y terminos, siempre con la frase original."""
import html
import re
import urllib.parse
from datetime import date, timedelta

PHRASES = {
    "ATM": '"at the market offering"',
    "Warrants": '"warrants to purchase"',
    "Notas convertibles": '"convertible notes"',
    "Línea de capital (ELOC)": '"equity line"',
    "Oferta directa registrada": '"registered direct offering"',
    "Baby shelf (I.B.6)": '"General Instruction I.B.6"',
    "Reverse split": '"reverse stock split"',
    "Lock-up": '"lock-up agreement"',
}


def instruments(sec_json, cik, run=map):
    """Busqueda de texto completo de EDGAR. Dice que la frase aparece, no que el instrumento siga vigente."""
    today = date.today()

    def look(name):
        phrase = PHRASES[name]
        q = urllib.parse.urlencode({"q": phrase, "ciks": f"{cik:010d}", "dateRange": "custom",
                                    "startdt": (today - timedelta(days=730)).isoformat(),
                                    "enddt": today.isoformat()})
        d = sec_json("https://efts.sec.gov/LATEST/search-index?" + q)["hits"]
        hits = []
        for h in sorted(d["hits"], key=lambda h: h["_source"]["file_date"], reverse=True)[:3]:
            acc, name_file = h["_id"].split(":", 1)
            hits.append({"date": h["_source"]["file_date"], "form": h["_source"].get("file_type") or h["_source"]["form"],
                         "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{name_file}"})
        return {"name": name, "count": d["total"]["value"], "hits": hits}
    return list(run(look, PHRASES))


def to_text(raw):
    raw = re.sub(r"(?is)<(script|style|ix:header).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)</(p|div|tr|h\d|li)>|<br\s*/?>", "\n", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw)).replace("\xa0", " ")
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[ \t]+", " ", text))


MONEY = r"\$\s?[\d,]+(?:\.\d+)?(?:\s?(?:million|billion|[MB]\b))?"
TERMS = [
    ("Importe máximo registrado (shelf, ATM u oferta)", re.compile(rf"aggregate offering price of (?:up to )?({MONEY})", re.I)),
    ("Ingresos brutos", re.compile(rf"(?:aggregate )?gross proceeds[^.$]{{0,90}}?({MONEY})", re.I)),
    ("Precio de ejercicio", re.compile(rf"(?:exercise|strike) price (?:of|equal to)[^.$]{{0,40}}?({MONEY})", re.I)),
    ("Precio de conversión", re.compile(rf"conversion price[^.$]{{0,60}}?({MONEY})", re.I)),
    ("Precio de la oferta", re.compile(rf"(?:offering|purchase) price of ({MONEY}) per (?:share|unit)", re.I)),
    ("Warrants", re.compile(r"warrants to purchase (?:up to )?(?:an aggregate of )?(?:up to )?([\d,]{5,}) (?:shares|ordinary)", re.I)),
    ("Acciones ofrecidas", re.compile(r"(?:offering|sale of|issue and sell|resale of)[^.]{0,60}?([\d,]{6,}) shares", re.I)),
    ("Límite baby shelf", re.compile(r"(General Instruction I\.B\.[56])", re.I)),
    ("Agente de venta", re.compile(r"(?:sales agreement|distribution agreement|equity distribution agreement)[^.]{0,60}? with ([A-Z][\w&.,' ]{3,60}?(?:LLC|Inc\.|L\.P\.|Co\.|LP))")),
]


def extract(text, per_term=3):
    out = []
    for label, rx in TERMS:
        seen = set()
        for m in rx.finditer(text):
            value = " ".join(m.group(1).split())
            if value.lower() in seen:
                continue
            if label == "Acciones ofrecidas" and ("based on" in m.group(0).lower()
                                                  or "outstanding" in text[m.end():m.end() + 60].lower()):
                continue  # son las acciones en circulacion, no las ofrecidas
            seen.add(value.lower())
            a, b = max(0, m.start() - 110), min(len(text), m.end() + 110)
            out.append({"term": label, "value": value, "quote": " ".join(text[a:b].split())})
            if len(seen) >= per_term:
                break
    return out


def read_terms(sec_text, filings, limit=8, fetch_all=None):
    picks = [f for f in filings if f["base"] in ("424B5", "424B4", "424B3", "424B1", "S-1", "F-1", "S-3", "F-3")
             or "3.02" in f["items"]][:limit]
    if fetch_all:
        fetch_all([f["url"] for f in picks])
    out = []
    for f in picks:
        row = {k: f[k] for k in ("form", "date", "url")}
        try:
            row["terms"] = extract(to_text(sec_text(f["url"])))
        except Exception as e:
            row["error"] = str(e)
        out.append(row)
    return out
