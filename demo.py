"""Crea docs/index.html: la app entera en un archivo, para verla sin servidor.

Los documentos y cuentas son de la SEC. Los precios, velas y volumenes son INVENTADOS: el historial
se genera aqui y pasa por los mismos calculos que en la app. Uso, con la app cerrada: py demo.py
"""
import json
import math
import random
import re
import time
from datetime import date, timedelta

import market
import server

TICKERS = ("AXNX", "HTCR", "WNW", "JUNS", "BLIN", "DTIL", "ZVRA", "FOSL")
LAST = {"AXNX": 0.62, "HTCR": 0.94, "WNW": 0.31, "JUNS": -0.18, "BLIN": 0.12, "DTIL": 0.23, "ZVRA": -0.07, "FOSL": 0.08}  # ultimo dia
real_history = market.history


def fake_history(fetch, ticker, span="5y"):
    """Historial inventado, siempre igual para cada ticker. Solo los splits son de verdad: hacen falta para ajustar las acciones."""
    splits = real_history(fetch, ticker)["splits"]
    rnd = random.Random("demo-" + ticker)
    end = date.today()
    while end.weekday() > 4:
        end -= timedelta(days=1)
    dates = [end - timedelta(days=i) for i in range(1500, -1, -1)]
    dates = [d for d in dates if d.weekday() < 5]
    level = rnd.uniform(1.5, 7)  # el precio vuelve poco a poco a este nivel
    price, bars = level * 2, []
    for i, d in enumerate(dates):
        last = i == len(dates) - 1
        jump = LAST[ticker] if last else rnd.uniform(0.2, 1.3) if rnd.random() < 0.014 else rnd.gauss(0, 0.012)
        big = abs(jump) > 0.15
        o = price * (1 + jump)
        c = o * (1 + (rnd.gauss(-0.08, 0.13) if big else rnd.gauss(-0.0005, 0.03)))
        c *= math.exp(0.05 * math.log(level / c))
        h, l = max(o, c) * (1 + rnd.uniform(0, 0.25 if big else 0.02)), min(o, c) * (1 - rnd.uniform(0, 0.1 if big else 0.02))
        bars.append({"date": d.isoformat(), "o": o, "h": h, "l": l, "c": c, "v": round(rnd.uniform(3e6, 9e6) if big else rnd.uniform(9e4, 4e5))})
        price = c
    year, now = bars[-252:], bars[-1]
    vols = [b["v"] for b in bars[-21:-1]]
    return {"bars": bars, "splits": splits, "quote": {
        "price": now["c"], "change": (now["c"] / bars[-2]["c"] - 1) * 100, "extended": None, "volume": now["v"], "avg_volume": sum(vols) / len(vols),
        "high52": max(b["h"] for b in year), "low52": min(b["l"] for b in year), "exchange": "", "time": now["date"] + " 16:00"}}


def anonymous(report):
    """Fuera los nombres de accionistas: estan en el documento enlazado, pero la demo no los necesita."""
    names = {}
    est = report.get("float_est") or {}
    for p in (est.get("parts") or []) + (est.get("big") or []):
        if p["what"].startswith("Accionista: ") and not p["what"].startswith("Accionista: titular "):
            p["what"] = "Accionista: " + names.setdefault(p["what"], f"titular {len(names) + 1}")
    return report


def patient(fn, ticker):
    """El buscador de la SEC falla a veces con un error 500 suelto."""
    for wait in (3, 8, 0):
        try:
            return fn(ticker)
        except server.SourceError:
            if not wait:
                raise
            time.sleep(wait)


def screener(quotes, names):
    now = int(time.time())
    rows = []
    for t, h in quotes.items():
        b, base = h["bars"][-1], h["bars"][-2]["c"]
        pc = lambda v: round((v / base - 1) * 100, 2)
        day = {"price": b["c"], "base": base, "change": pc(b["c"]), "volume": b["v"], "time": now, "max": pc(b["h"]), "high": b["h"], "low": b["l"]}
        pre = {"price": b["o"], "base": base, "change": pc(b["o"]), "bars": 9 + len(rows) * 4, "time": now, "max": pc(b["o"] * 1.03), "high": b["o"] * 1.03, "low": base}
        rows.append({"ticker": t, "name": names[t], "split": False, "regular": day, "pre": pre})
    n, day = len(rows), next(iter(quotes.values()))["bars"][-1]["date"]
    return {"rows": rows, "scanned": n, "failed": 0, "dates": {"pre": day, "regular": day}, "counts": {"pre": n, "regular": n, "post": 0, "night": 0},
            "state": "regular", "clock": {}, "read": now, "time": day}


def study(quotes):
    events = [dict(d, ticker=t) for t in quotes for d in server.cached(("/api/quote", t), 9e9, None)["gaps"]["20"]["days"]]
    return {"running": False, "done": 0, "total": 0, "error": None, "data": {
        "events": sorted(events, key=lambda e: e["date"], reverse=True), "stocks": len(quotes), "failed": 0, "made": date.today().isoformat()}}


SCRIPT = """<script>
const DEMO=__DATA__;
{const t0=DEMO.now;Date.now=()=>t0;}  // la demo se queda en el dia en que se hizo
window.fetch=async(u,o)=>{
  const [p,q]=String(u).split('?'),t=decodeURIComponent((q||'').slice(2)),k=p.slice(5),ok=(d,s=200)=>new Response(JSON.stringify(d),{status:s});
  if(o?.method==='POST')return ok({error:'Es una demo: aquí no se guarda ni se actualiza nada.'},400);
  if(k==='countries')return ok(DEMO.countries);
  if(DEMO.all[k])return ok(DEMO.all[k]);
  const d=DEMO.by[t]?.[k];
  return d?ok(d):ok({error:'La demo solo incluye '+Object.keys(DEMO.by).join(', ')+'. La app completa lee cualquier valor de EE. UU.'},404);
};
</script>
<style>#cfg,#hagain,#runst,#again,#cmp,[data-ch=tv],a[href*="finance.yahoo.com"],a[href*="finviz.com"]{display:none!important}
.demo{background:var(--acc);color:var(--onacc);padding:9px 16px;text-align:center;font-size:14px;line-height:1.4}</style>
"""
BANNER = '<div class="demo"><b>Demo con precios inventados.</b> No reflejan la cotización de estas empresas. Los documentos y las cuentas son de la SEC, a __DAY__. No es asesoramiento financiero.</div>'
# texto de la app -> texto de la demo; si alguno deja de existir, no se crea la demo
SWAP = [
    ("let chart='tv';", "let chart='own';"),
    ("localStorage.getItem('scanFull')==='1'", "localStorage.getItem('scanFull')!=='0'"),
    ("vmin:'500000'", "vmin:'0'"),
    ('<span id="pxt">${esc(x.time)}</span>, hora local<br>', '<span id="pxt">${esc(x.time)}</span>, precio inventado<br>'),
    ("En marcha ahora. Se actualiza solo cada 2 minutos.", "Ejemplo fijo con precios inventados. En la app se actualiza solo cada 2 minutos."),
    ("Yahoo, vía no oficial. Puede llevar retraso.", "Inventado para la demo."),
    ("Sin noticias recientes sobre este valor.", "La demo no incluye noticias."),
    ("smallcaps, últimos dos años.", "empresas de ejemplo con precios inventados."),
    ("<title>JFTC LAB</title>", "<title>JFTC LAB: demo</title>"),
]


def main():
    market.history = fake_history
    market.extended_price = lambda *a: None
    market.news = lambda *a: {"news": []}
    server.compare_saved = lambda *a: None
    quotes, by, names = {}, {}, {}
    for t in TICKERS:
        quotes[t] = fake_history(server.fetch, t)
        server._cache[("hist", t)] = (time.time() + 3600, quotes[t])  # que no caduque mientras se crea la demo
        sec = server.sec_report(t)
        if sec["partial"]:
            raise SystemExit(f"{t}: la SEC no ha dejado leer algún documento. Repítelo en unos minutos.")
        server._cache[("/api/sec", t)] = (time.time(), sec)
        names[t] = sec["name"]
        quote = server.cached(("/api/quote", t), 9e9, lambda: server.quote_report(t))
        by[t] = {"sec": sec, "mini": server.mini_report(t), "docs": patient(server.docs_report, t), "news": server.news_report(t),
                 "extended": {"price": None}, "quote": dict(quote, bars=quote["bars"][-252:])}
        anonymous(sec)
        print(t, sec["name"], "ok")
    check = {"name": "Demo", "source": "Datos fijos", "state": "bien", "detail": "En la app se comprueban aquí los precios, el escáner y la lectura de la SEC."}
    data = {"now": int(time.time() * 1000), "by": by, "countries": server.countries(list(TICKERS)), "all": {
        "screener": screener(quotes, names), "gapstudy": study(quotes), "contrasts": {"rows": [], "sources": []},
        "health": {"state": "bien", "checks": [check], "time": date.today().isoformat()}}}
    page = (server.HERE / "index.html").read_text(encoding="utf-8")
    for a, b in SWAP:
        if page.count(a) != 1:
            raise SystemExit(f"La app ha cambiado y la demo ya no encaja: «{a}»")
        page = page.replace(a, b)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str).replace("<", "\\u003c")
    contact = server.config().get("sec_contact") or ""
    if any(x in text for x in re.findall(r"\S+@\S+", contact)):
        raise SystemExit("Tu email de contacto aparece en los datos: no se crea la demo.")
    page = page.replace("</head>", SCRIPT.replace("__DATA__", text) + "</head>", 1)
    page = re.sub(r"<body[^>]*>", lambda m: m[0] + BANNER.replace("__DAY__", date.today().strftime("%d-%m-%Y")), page, count=1)
    out = server.HERE / "docs" / "index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page, encoding="utf-8")
    print(f"{out} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    main()
