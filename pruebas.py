"""Control de calidad.  py pruebas.py  -> reglas de lectura (sin internet)
                       py pruebas.py --vivo -> ademas, comprueba tickers reales"""
import sys
import unittest

import docs
import market
import recent


class Lectura(unittest.TestCase):
    def test_suma_clases(self):
        t = "As of the date hereof, the Company had 26,195,398 Class A ordinary shares and 135,073 Class B ordinary shares outstanding."
        self.assertEqual({n for _, n, _ in recent.shares_in(t, "2026-12-02")}, {26330471})

    def test_clases_con_reventa_intercalada(self):
        t = ("As of the date of this prospectus, we had 6,076,338 Class A Ordinary Shares, including 4,319,802 Resale Shares, "
             "and 280,752 Class B Ordinary Shares issued and outstanding.")
        self.assertIn(6357090, {n for _, n, _ in recent.shares_in(t, "2026-12-14")})
        self.assertNotIn(280752, {n for _, n, _ in recent.shares_in(t, "2026-12-14")})

    def test_dos_fechas_toma_la_primera(self):
        t = ("As of June 30, 2026 and December 31, 2025, 26,330,471 and 156,434 ordinary shares were issued and outstanding "
             "with no par value, respectively.")
        self.assertEqual(recent.shares_in(t, "2026-11-04")[0][:2], ("2026-06-30", 26330471))

    def test_ignora_autorizadas_y_proforma(self):
        for t in ("As of June 30, 2026, 300,000,000 shares authorized and outstanding.",
                  "As of June 30, 2026, warrants to purchase 5,000,000 shares of common stock outstanding."):
            self.assertEqual(recent.shares_in(t, "2026-11-04"), [])

    def test_directivos(self):
        g = recent.group_holding
        self.assertEqual(g("Directors and Executive Officers as a Group (7 Persons) 135,073 10.15 % 5% Beneficial Owners Changbin Xia 135,073 10.15 %"), 135073)
        self.assertEqual(g("All officers and directors as a group (Ten persons named above) Class A Shares 50,418 100.00 % 34.55 % "
                           "Ordinary Shares 640,345 6.70 % 4.39 % 5% Security Holders Sunshine 950,502 9.95 %"), 690763)
        self.assertEqual(g("All directors and officers as a group (9 persons) 30,973 178,879 210,852 2.58 % * Less than 1%"), 210852)
        self.assertIsNone(g("All directors and officers as a group — —"))

    def test_bloqueo(self):
        t = ("agreed to sell and issue an aggregate of 25,000,000 ordinary shares of the Company in a private transaction. The shares have "
             "not been registered. Each of the Purchasers also entered into a lock-up agreement, pursuant to which, they agreed not to sell "
             "any Ordinary Shares, for a period of twelve (12) months following the date thereof.")
        k = recent.lockup(t, "2026-05-08")
        self.assertEqual((k["shares"], k["until"]), (25000000, "2027-05-08"))

    def test_linea_de_capital(self):
        e = recent.equity_line
        self.assertEqual(e("On December 1, 2026, the Company entered into a Standby Equity Purchase Agreement. It may sell up to $20,000,000 of shares.")["amount"], "$20,000,000")
        self.assertTrue(e("the Standby Equity Purchase Agreement, dated October 24, 2025, between the Company and Yorkville, was terminated.")["ended"])
        self.assertIsNone(e("the issuance of securities pursuant to an Equity Line of Credit (as defined in this Debenture)"))

    def test_ratio_adr(self):
        r = recent.ads_ratio
        self.assertEqual(r("American depositary shares, each representing three ordinary shares"), 3)
        self.assertEqual(r("American Depositary Shares, each representing fifteen (15) Class A ordinary shares"), 15)
        self.assertIsNone(r("Class A ordinary shares, no par value"))

    def test_acciones_por_salir(self):
        t = ("The number of shares outstanding is based on 8,989,475 shares of common stock outstanding and excludes: "
             "● 51,125 shares of our common stock issuable upon the exercise of outstanding warrants, at an exercise price per share of $6.1125; "
             "● 3,571,429 shares of Common Stock issuable upon the conversion of convertible notes; "
             "● 1,969,559 shares of common stock reserved for issuance under the 2026 Plan; "
             "● the issuance of 75,942,666 shares of our Common Stock pursuant to a Subscription Agreement and options; "
             "● 563,032 shares of common stock issuable upon exercise of stock options. RISK FACTORS")
        self.assertEqual([(r["kind"], r["shares"], r["price"]) for r in recent.pending_supply(t)],
                         [("Warrants", 51125, 6.1125), ("Convertibles", 3571429, None), ("Opciones y RSU", 563032, None)])

    def test_overhead_ajusta_splits(self):
        import server
        hoy = server.date.today().isoformat()
        fin = {"shares_history": [{"date": hoy, "adjusted": 1000}], "ads": None, "line": {
            "amount": "$2,000", "quote": "", "form": "6-K", "filed": hoy, "url": ""}}
        src = {"form": "424B5", "filed": "2026-01-01", "url": "", "rows": [{"kind": "Warrants", "shares": 1000, "price": 1.0, "quote": ""}]}
        r = server.overhead_supply(fin, {}, src, None, 4.0, [{"date": "2026-02-01", "num": 1, "den": 10}])
        self.assertEqual({x["kind"]: (round(x["shares"]), x["price"]) for x in r["rows"]},
                         {"Línea de capital": (500, None), "Warrants": (100, 10.0)})
        self.assertEqual((round(r["pct"]), r["level"], r["rows"][1]["live"]), (60, "Mucho", False))

    def test_caja_suma_inversiones_y_evita_redondeos(self):
        import server
        fila = lambda v: {"units": {"USD": [{"end": "2026-09-30", "val": x, "form": "10-Q", "filed": "2026-11-13"} for x in v]}}
        f = {"facts": {"us-gaap": {"CashAndCashEquivalentsAtCarryingValue": fila([2300000, 2292458]),
                                   "MarketableSecuritiesCurrent": fila([59536000]), "ShortTermInvestments": fila([59536000])}}}
        c = server.analyse_facts(f)["cash"]
        self.assertEqual((c["value"], c["invest"]), (61828458, 59536000))

    def test_acciones_comprised_of(self):
        t = ("As of November 9, 2026 and December 7, 2026, the ordinary shares issued and outstanding of Boqii Holding Limited comprised of "
             "14,288,128 Class A ordinary shares, par value $0.0000001 (including the 6,990,000 Class A ordinary shares issued on November 9, 2026), "
             "81,486 Class B ordinary shares, par value $0.0000001, and 500,000 Class C ordinary shares, par value $0.0000001.")
        self.assertIn(("2026-12-07", 14869614), [x[:2] for x in recent.shares_in(t, "2026-12-08")])

    def test_avisa_si_las_acciones_saltan(self):
        import pathlib
        import tempfile
        import server
        guardado = server.SAVED
        with tempfile.TemporaryDirectory() as d:
            server.SAVED = pathlib.Path(d) / "x.json"
            try:
                ver = lambda n, s=(): server.compare_saved("ZZZ", {"shares_history": [{"adjusted": n}]}, s)
                self.assertIsNone(ver(1000000))
                self.assertIsNone(ver(1100000))
                self.assertIn("1.100.000 a 5.000.000", ver(5000000))
                self.assertIn("5.000.000", ver(5000000))  # sigue visible una semana
            finally:
                server.SAVED = guardado

    def test_estado_detecta_fallos(self):
        import server
        viejo = (market.history, server.sec_text, server.screener)
        def roto(*a, **k):
            raise server.SourceError("sin conexión")
        try:
            server._cache.clear()
            market.history = lambda *a: {"bars": [{"date": "2020-01-01", "c": 1}], "quote": {"price": 1}}
            server.sec_text, server.screener = (lambda u: "{}"), roto
            r = {c["name"]: c["state"] for c in server.health()["checks"]}
        finally:
            market.history, server.sec_text, server.screener = viejo
            server._cache.clear()
        self.assertEqual([r[k] for k in ("Precios", "Scanner", "Documentos", "Cuentas")], ["mal"] * 4)
        self.assertNotEqual(r["Lectura de documentos"], "bien")

    def test_acciones_otros_formatos(self):
        s = lambda t, d: [x[:2] for x in recent.shares_in(t, d)]
        self.assertIn(("2026-10-31", 104158914), s("The Registrant had outstanding 54,228,914 shares of Class A Common Stock, par value $0.0001 per share, and "
                      "49,930,000 shares of Class B Common Stock, par value $0.0001 per share as of October 31, 2026.", "2026-11-12"))
        self.assertIn(("2026-11-09", 104233914), s("as of the close of business on November 9, 2026 (the “Record Date”), will be entitled. As of the Record Date, there were "
                      "54,303,914 shares of Class A common stock and 49,930,000 shares of Class B common stock outstanding", "2026-11-17"))
        self.assertIn(("2026-12-22", 2600000), s("The reverse stock split will reduce the number of outstanding shares of the Company from approximately 2.6 million "
                      "to approximately 701,287, subject to adjustment", "2026-12-22"))
        self.assertEqual(recent.balance_shares("Common stock, no par value, unlimited shares authorized, 60,712,308 and 6,612,308 shares issued and "
                         "outstanding, respectively", "2026-03-31")[0][:2], ("2026-03-31", 60712308))
        self.assertEqual(recent.balance_shares("Preferred stock, 1,000,000 and 1,000,000 shares issued and outstanding", "2026-03-31"), [])

    def test_contraste(self):
        from unittest import mock
        import server
        rows = []
        rep = {"shares_history": [{"adjusted": 100}], "float_est": None, "cash": {"value": 5, "unit": "CNY"}}
        with mock.patch.object(server, "contrasts", lambda: list(rows)), \
                mock.patch.object(server, "save_contrasts", lambda new: rows.__setitem__(slice(None), new)), \
                mock.patch.object(server, "cached", lambda key, ttl, fn: rep):
            server.change_contrasts({"ticker": "zzz", "source": "Dilution Tracker", "shares": 101, "float": 50, "cash": 9})
            self.assertEqual((rows[0]["theirs"], rows[0]["ours"]), ({"shares": 101.0, "float": 50.0}, {"shares": 100, "float": None}))
            self.assertRaises(ValueError, server.change_contrasts, {"ticker": "ZZZ", "source": "Dilution Tracker"})

    def test_no_confunde_planes_ni_splits_pasados(self):
        s = lambda t, d: [x[:2] for x in recent.shares_in(t, d)]
        self.assertEqual(s("As of the date hereof, awards available for awards under the 2022 Plan immediately following the Reverse Stock Split would total "
                           "550,000,000 shares of common stock (based on pre-Reverse Stock Split shares outstanding).", "2026-11-17"), [])
        self.assertEqual(s("The reverse split reduced the number of outstanding shares of common stock from 47,915,334 to approximately 5,323,926", "2026-09-09"), [])
        self.assertIn(("2026-11-03", 47570223), s("As of November 3, 2026, the registrant had 12,570,223 shares of its Class A common stock, par value $0.0001 per "
                      "share (“Class A common stock”) and 35,000,000 shares of its Class B common stock, par value $0.0001 per share outstanding.", "2026-11-04"))
        self.assertIn(("2026-09-29", 125117000), s("The record date for the determination of shareholders entitled to vote at the meeting was September 29, 2026, and "
                      "there were 112,867,000 Class A Ordinary Shares and 12,250,000 Class B Ordinary Shares issued and outstanding.", "2026-10-30"))

    def test_split_entre_cifra_y_documento(self):
        import server
        f = {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2025-09-30", "val": 20500000, "form": "20-F", "filed": "2026-01-30"}]}}}}}
        sp = [{"date": "2026-10-23", "num": 1, "den": 40}]
        doc = lambda n: {"date": "2026-09-29", "shares": n, "form": "6-K", "filed": "2026-10-30", "quote": "x"}
        self.assertEqual(server.analyse_facts(f, sp, doc(125117000))["shares_history"][-1]["adjusted"], 125117000 / 40)
        self.assertEqual(server.analyse_facts(f, sp, doc(600000))["shares_history"][-1]["adjusted"], 600000)  # ya venia ajustada

    def test_informes_extranjeros(self):
        txt = ("CONDENSED INTERIM CONSOLIDATED BALANCE SHEETS September 30, 2026 December 31, 2025 Note $ $ ASSETS Cash and cash equivalents 3 "
               "26,629,648 22,259,937 Short-term investments 4 94,039,284 28,273,349 Marketable")
        self.assertEqual(recent.balance_cash(txt, "2026-11-06", {22259937: ("2025-12-31", "CAD")}),
                         {"date": "2026-09-30", "unit": "CAD", "cash": 26629648, "invest": 94039284})
        self.assertIsNone(recent.balance_cash(txt, "2026-11-06", {22259938: ("2025-12-31", "CAD")}))  # no cuadra: no vale
        miles = "Financial Position As at September 30, As at December 31, 2026 2025 Restated (Note 2) Assets Cash and cash equivalents (Note 4) $ 22,977 $ 53,143 Trade"
        self.assertEqual(recent.balance_cash(miles, "2026-11-10", {53143000: ("2025-12-31", "USD")})["cash"], 22977000)
        s = lambda t, d: [x[:2] for x in recent.shares_in(t, d)]
        self.assertEqual(s("As at the date of this MD&A, the Company has 226,276,171 common shares outstanding. The", "2026-11-06"), [("2026-11-06", 226276171)])
        self.assertIn(("2026-10-31", 139460921), s("As of October 31, 2026, the registrant had 115,490,562 shares of Class A common stock, $0.0001 par value per share, "
                      "outstanding, 23,970,359 shares of Class B common stock, $0.0001 par value per share, outstanding and no shares of Class C", "2026-11-09"))
        self.assertTrue(recent.EXHIBIT.search("exhibit99-2.htm") and recent.EXHIBIT.search("ele-2026x09x30xexx992xmda.htm"))

    def test_venta_firmada(self):
        base = "The underwriters have agreed to purchase the shares. Common shares to be outstanding immediately after this offering: 64,704,474 shares "
        self.assertEqual([x[:2] for x in recent.after_offering(base, "2026-11-24")], [("2026-11-24", 64704474)])
        self.assertEqual(recent.after_offering(base + "assuming the sale of all shares", "2026-11-24"), [])
        self.assertEqual(recent.after_offering("At-the-market offering. " + base, "2026-11-24"), [])

    def test_cuadro_de_patrimonio(self):
        t = "Balance December 31, 2025 79,649,257 106,905,846 41 Balance September 30, 2026 107,616,412 144,367,915 39,104,990 (139,696,411 )"
        self.assertEqual([x[:2] for x in recent.equity_rows(t, "2026-11-16", 79649257)], [("2026-09-30", 107616412)])
        self.assertEqual(recent.equity_rows(t, "2026-11-16", 79649000), [])

    def test_fechas(self):
        import server
        f = {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2026-11-02", "val": 47730257, "form": "10-Q", "filed": "2026-11-06"},
            {"end": "2034-03-05", "val": 52990947, "form": "10-K/A", "filed": "2024-03-27"}]}}}}}
        self.assertEqual(server.analyse_facts(f)["shares_history"][-1]["shares"], 47730257)  # errata de la empresa: 2034
        s = lambda t, d: [x[:2] for x in recent.shares_in(t, d)]
        self.assertIn(("2026-10-12", 12206109), s("As of the record date of October 12, 2026 (the “Record Date”), there were 10,581,066 Class A ordinary shares "
                      "and 1,625,043 Class B ordinary shares outstanding. Holders", "2026-11-02"))
        self.assertIn(("2026-10-22", 243320644), s("Year-to-date through October 22, 2026, the Company had purchased for cancellation 23,088,153 common shares, "
                      "resulting in 243,320,644 common shares outstanding. As", "2026-11-05"))

    def test_ratio_nuevo_y_split_anunciado(self):
        self.assertEqual(recent.ads_ratio("Effective from November 26, 2025, the ratio of ADSs representing the Class A ordinary shares changed from one (1) ADS "
                         "representing one (1) Class A ordinary shares to one (1) ADS representing thirty two thousand and five hundred (32,500) Class A ordinary shares."), 32500)
        self.assertEqual([x[:2] for x in recent.shares_in("As of December 23, 2026 the Company had 3,017,834 s hares of Common Stock outstanding and anticipates having "
                         "approxima tely 603,566 shares of Common Stock outstanding post-Reverse Stock Split. The", "2026-12-23")], [("2026-12-23", 3017834)])

    def test_preferentes_convertibles(self):
        t = ("At the Closing, the Company issued to the stockholders of Vibes (i) 262,380 shares of common stock of the Company, par value $0.0001 per share, and (ii) "
             "1,426,281 shares of Series A-2 Non-Voting Convertible Preferred Stock, par value $0.0001 per share (the “Series A-2 Preferred Stock”), each share of which "
             "will become convertible into 87.5725 shares of Common Stock, subject to approval. The Company agreed to sell an aggregate of 2,458,974 shares (the “PIPE "
             "Securities”) of Series A-1 Non-Voting Convertible Preferred Stock, for an aggregate cash purchase price of approximately $80.0 million (the “Financing”).")
        self.assertEqual({p["series"]: round(p["shares"]) for p in recent.preferred(t)}, {"Series A-2": 124902993, "Series A-1": 215338501})
        self.assertEqual(recent.raise_amount(t)["amount"], 80e6)
        self.assertEqual(recent.new_common(t)["shares"], 262380)
        self.assertIsNone(recent.raise_amount("sold Downs to Racing Centre Inc. (the “Buyer”) for an aggregate purchase price of approximately $13.4 million (CAD 19.1"))
        self.assertEqual(recent.raise_amount("issued 999,999 shares for aggregate consideration of $3,999,998, including aggregate cash proceeds of $2,755,540. Following")["amount"], 2755540)
        self.assertIsNone(recent.raise_amount("The Company may receive up to $20.0 million in gross proceeds upon exercise of the warrants."))

    def test_opciones_de_directivos(self):
        t = ("Name of Beneficial Owner Shares Ann Lee 13,080,566 (2) 25.8 % Bob Ray 4,015,175 (3) 8.1 % All executive officers and directors as a group (2 persons) "
             "17,095,741 (4) 33.0 % Other 5% Stockholders: X 3,120,885 (5) 6.4 % (1) The percentages are based on 48,224,110 shares. (2) Includes 2,501,070 shares of common "
             "stock that may be acquired within 60 days. (3) Includes 1,409,891 shares of common stock that may be acquired within 60 days. (4) Represents shares owned by all. "
             "(5) Includes 304,841 shares of common stock that may be acquired within 60 days.")
        self.assertEqual(recent.group_holding(t), 17095741 - 2501070 - 1409891)

    def test_reventa(self):
        t = ("Resale of up to 4,319,802 Class A Ordinary Shares by the Selling Shareholders. This prospectus relates to the resale of up to 4,319,802 Class A ordinary shares "
             "issued to the Selling Shareholders pursuant to the securities purchase agreements.")
        self.assertEqual(recent.resale(t)["shares"], 4319802)
        self.assertIsNone(recent.resale("the resale of up to 5,000,000 shares of common stock issuable upon exercise of warrants"))

    def test_split_y_junta(self):
        s = lambda t, d: [x[:2] for x in recent.shares_in(t, d)]
        self.assertEqual(s("Based on shares outstanding as of December 16, 2026, the reverse stock split will reduce the outstanding Common Stock from approximately "
                           "57,353,753 shares to approximately 2,294,150 shares. The", "2026-12-18"), [("2026-12-16", 57353753)])
        self.assertEqual(s("holders as of the close of business on November 9, 2026 (the “Record Date”), were entitled to vote. As of the Record Date, there were "
                           "1,350,023 Ordinary Shares issued and outstanding. A total", "2026-11-30"), [("2026-11-09", 1350023)])

    def test_corte_de_la_sec(self):
        import time
        from unittest import mock
        import server
        calls = []

        def busy(*a):
            calls.append(1)
            raise server.SourceError("SEC: HTTP 429.")
        with mock.patch.object(server, "fetch", busy), mock.patch.object(server, "_sec_pause", [0.0]), mock.patch.object(server, "config", dict):
            server._missed.n = 0
            for _ in range(3):  # tras el primer aviso no se insiste
                self.assertRaises(server.SourceError, server.sec_doc, "https://example.test/no-existe")
            self.assertEqual((len(calls), server._missed.n), (1, 3))
        with mock.patch.object(server, "_cache", {}):
            server.cached("a", 1800, lambda: {"partial": True})
            server.cached("b", 1800, lambda: {"partial": False})
            self.assertGreater(time.time() - server._cache["a"][0], 1700)
            self.assertLess(time.time() - server._cache["b"][0], 5)

    def test_sesiones_del_scanner(self):
        import market
        D = 86400
        span = lambda a, b: [[{"start": d * D + a * 3600, "end": d * D + b * 3600}] for d in (20811, 20812)]
        tp = {"pre": span(4, 9), "regular": span(9, 16), "post": span(16, 20)}
        at = lambda d, h: d * D + h * 3600

        def row(price, chg, low, high, vol, bars):
            return {"meta": {"regularMarketPrice": price, "regularMarketChangePercent": chg, "regularMarketTime": at(20811, 16), "gmtoffset": 0,
                             "regularMarketDayLow": low, "regularMarketDayHigh": high, "regularMarketVolume": vol, "tradingPeriods": tp},
                    "timestamp": [at(*b[0]) for b in bars], "indicators": {"quote": [{"close": [b[1] for b in bars]}]}}
        old = [((20811, 5), 1.1), ((20811, 10), 1.9), ((20811, 17), 1.5)]
        x = market.sessions(row(2.0, 100, 1.0, 2.2, 900, old))
        self.assertEqual([round(x[k]["change"]) for k in ("pre", "regular", "post")], [10, 100, -25])
        x = market.sessions(row(2.0, 100, 1.0, 2.2, 900, old + [((20812, 5), 3.0)]))  # el premarket de hoy va sobre el ultimo cierre
        self.assertEqual((round(x["pre"]["change"]), x["pre"]["date"], x["regular"]["date"]), (50, "2026-12-25", "2026-12-24"))
        # split 1:20 en puertas (SRTM): precio reescalado, velas y cierre previo no
        x = market.sessions(row(0.86, 1699.1632, 0.04, 0.045, 4000000, [((20811, 10), 0.0402), ((20811, 17), 0.0409)]))
        self.assertTrue(x["split"])
        self.assertAlmostEqual(x["regular"]["change"], -10.04, 1)
        self.assertEqual(round(x["regular"]["volume"]), 200000)
        # el mismo split al dia siguiente: las velas ya vienen ajustadas y el resto no
        x = market.sessions(row(0.86, 1699.1632, 0.04, 0.045, 4000000, [((20811, 10), 0.80), ((20811, 17), 0.82), ((20812, 5), 0.946)]))
        self.assertAlmostEqual(x["regular"]["change"], -10.04, 1)
        self.assertEqual((round(x["regular"]["volume"]), round(x["pre"]["change"]), round(x["post"]["change"])), (200000, 10, -5))
        # split 1:100 que entra hoy (ADBT): solo las velas estan ajustadas
        x = market.sessions(row(0.0638, -19.6474, 0.0638, 0.077, 2677501, [((20811, 10), 6.5), ((20811, 17), 6.79), ((20812, 5), 7.02)]))
        self.assertEqual([round(x[k]["change"]) for k in ("pre", "regular", "post")], [10, -20, 6])
        self.assertEqual((round(x["regular"]["price"], 2), round(x["regular"]["volume"])), (6.38, 26775))
        part = {"price": 9.0, "base": 0.4, "change": 2150.0, "max": 2400.0}
        self.assertTrue(market.unsplit(part, 25))
        self.assertAlmostEqual(part["change"], -10)
        self.assertFalse(market.unsplit({"price": 9.0, "base": 10.0, "change": -10.0, "max": 0}, 25))

    def test_valor_en_otro_formato_no_tumba_el_scanner(self):
        D, at = 86400, lambda h: 20811 * 86400 + h * 3600
        r = {"meta": {"regularMarketPrice": 2.0, "regularMarketChangePercent": 100, "regularMarketTime": at(16), "gmtoffset": 0,
                      "regularMarketDayLow": 1.0, "regularMarketDayHigh": 2.2, "regularMarketVolume": 900,
                      "tradingPeriods": [[{"start": at(9), "end": at(16)}]]},
             "timestamp": [at(10)], "indicators": {"quote": [{"close": [1.9]}]}}
        x = market.sessions(r)
        self.assertEqual((round(x["regular"]["change"]), "pre" in x), (100, False))

    def test_peticiones_iguales_comparten_descarga(self):
        import threading
        import time
        import server
        calls, got = [], []
        server._cache.clear()

        def slow():
            calls.append(1)
            time.sleep(0.1)
            return {"n": len(calls)}
        ts = [threading.Thread(target=lambda: got.append(server.cached("x", 60, slow)["n"])) for _ in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((len(calls), got, server._flights, server._wanted), (1, [1] * 5, {}, [0]))
        self.assertRaises(ZeroDivisionError, server.cached, "y", 60, lambda: 1 / 0)  # un fallo no deja la puerta cerrada
        self.assertEqual(server.cached("y", 60, lambda: 7), 7)
        server._cache.clear()

    def test_ficha_se_rehace_con_documento_nuevo(self):
        import time
        from unittest import mock
        import server
        sub = lambda n: {"filings": {"recent": {"accessionNumber": [n]}}}
        old = {"partial": False, "cik": 1, "head": "a"}
        for head, age, made in (("a", 300, 0), ("b", 300, 1), ("b", 30, 0)):  # igual, nuevo, y recien mirada
            server._cache.clear()
            server._checked.clear()
            server._cache["/api/sec", "ZZZ"] = (time.time() - age, old)
            with mock.patch.object(server, "sec_json", return_value=sub(head)), \
                    mock.patch.object(server, "sec_report", return_value=dict(old, head=head)) as rep:
                server.sheet("ZZZ")
            self.assertEqual(rep.call_count, made)
        server._cache.clear()
        server._checked.clear()

    TABLA = ("Name of Beneficial Owner Shares Percent Directors and Executive Officers: Ana Ruiz 500,000 5.0 % Luis Mora (1) 300,000 3.0 % "
             "All directors and officers as a group (2 persons) 800,000 8.0 % Other 5% Stockholders: Acme Holdings Ltd (2) 2,000,000 20.0 % "
             "Boreal Capital Management LLC (3) 700,000 7.0 % Zeta Corp (4) 900,000 9.0 % * Less than 1%. (1) Held directly. "
             "(2) Includes 1,200,000 shares of common stock issuable upon exercise of warrants held by Acme. (3) Based on a Schedule 13G. "
             "(4) Zeta Corp is controlled by Mr. Mora, our director. (5) End.")

    def test_demo(self):
        import demo
        page = open("index.html", encoding="utf-8").read()
        for old, _ in demo.SWAP:
            self.assertEqual(page.count(old), 1, old)
        p = {"what": "Accionista: Ana Ruiz", "shares": 5}
        r = demo.anonymous({"float_est": {"parts": [{"what": "Directivos"}, p, {"what": "Accionista: Beta SA"}], "big": [p]}})
        self.assertEqual([x["what"] for x in r["float_est"]["parts"]], ["Directivos", "Accionista: titular 1", "Accionista: titular 2"])

    def test_grandes_accionistas(self):
        import server
        x = recent.table_holders(self.TABLA)
        self.assertEqual([(r["name"].split()[-2], r["shares"], r["options"]) for r in x["rows"]][0], ("Holdings", 800000, 1200000))  # sin los warrants
        own = dict(x, shares=800000, form="DEF 14A", filed="2026-06-01", url="u")
        form = lambda names, n, pct, kind="CO", filed="2026-07-01": {"names": names, "shares": n, "pct": pct, "kinds": [kind], "form": "SCHEDULE 13G", "filed": filed, "url": "v"}
        big = server.big_holders(own, [form(["BlackRock, Inc."], 1500000, 15), form(["Nadir SA"], 600000, 6), form(["Viejo SA"], 600000, 6, filed="2025-01-01"),
                                       form(["Raro SA"], 5000000, 5)], lambda n, f: n, 1e7)
        got = {b["what"][12:]: b["shares"] for b in big}
        # fuera: gestora, fondo pequeno, declaracion superada por la tabla y cifra en otra escala; de Zeta, ligada a un directivo, no queda resto
        self.assertEqual(got, {"Acme Holdings Ltd": 800000, "Nadir SA": 600000})

    def test_formulario_13d(self):
        x = recent.read_holder("<a:issuerCIK>0000012</a:issuerCIK><reportingPersonName>Uno &amp; Co</reportingPersonName><aggregateAmountOwned>1,500.00</aggregateAmountOwned>"
                               "<percentOfClass>Uno - 3.0 Dos - 4.0</percentOfClass><typeOfReportingPerson>CO</typeOfReportingPerson>")
        self.assertEqual((x["names"], x["shares"], x["pct"], x["issuer"]), (["Uno & Co"], 1500.0, None, 12))
        self.assertIsNone(recent.read_holder("<x/>"))

    def test_fichas_que_se_preparan(self):
        import server
        row = lambda t, c, v, p=1.0: {"ticker": t, "regular": {"price": p, "change": c, "volume": v}}
        r = {"state": "closed", "rows": [row("A", 10, 1e6), row("B", 50, 1e6), row("C", 90, 100), row("D", 80, 1e6, 60), row("E", 2, 1e6)]}
        self.assertEqual(server.movers(r), ["B", "A"])
        self.assertEqual(server.movers({"state": "pre", "rows": [{"ticker": "P", "pre": {"price": 1, "change": 9, "bars": 4}}] + r["rows"]}), ["P"])

    def test_sesion_nocturna(self):
        import market
        row = lambda full, late: {"meta": {"regularMarketPrice": 0.78, "regularMarketChangePercent": 4.0, "regularMarketTime": 1798135200, "gmtoffset": -18000,
                                           "regularMarketDayLow": 0.7, "regularMarketDayHigh": 0.8, "fulldayPrice": full, "fulldayChangePercent": late},
                                  "indicators": {"quote": [{}]}}
        self.assertAlmostEqual(market.sessions(row(1.61, 4.0))["night"]["change"], 106.41, 1)
        self.assertNotIn("night", market.sessions(row(0.78, 4.0)))  # sin operaciones nuevas
        self.assertNotIn("night", market.sessions(row(0.9, 20.0)))  # 0,75 x 1,20: es el after hours, no la noche
        clock = {"pre": {"start": 1798448400, "gmtoffset": -18000}}  # lunes 28 a las 4:00
        self.assertTrue(market.night_open(clock, 1798448400 - 600))
        self.assertIsNone(market.night_open(clock, 1798448400 - 9 * 3600))
        self.assertIsNone(market.night_open(clock, 1798448400 + 3600))
        self.assertTrue(market.night_open(clock, 1798448400 + 17 * 3600))  # lunes a las 21:00
        self.assertIsNone(market.night_open(clock, 1798448400 + (4 * 24 + 17) * 3600))  # viernes a las 21:00

    def test_grupo_antes_de_five_percent(self):
        self.assertEqual(recent.group_holding("All directors and executive officers as a group (12 individuals) 9,695,900 (13) 42.41 % Five or more Percent Holders "
                                              "Reza Soltanzadeh (2) 3,160,452 14.72 % Oxus Capital Pte. Ltd. (14) 13,772,119 39.09 %"), 9695900)

    def test_pais_por_codigo(self):
        import server
        at = lambda code, text: server.country({"addresses": {"business": {"stateOrCountry": code, "stateOrCountryDescription": text}}})
        self.assertEqual([at("A6", "Ontario, Canada"), at("F4", "China"), at("K3", "Hong Kong"), at("NJ", "NJ")],
                         ["Canadá", "China", "Hong Kong", "Estados Unidos (NJ)"])
        self.assertEqual(server.country({"addresses": {"business": {"isForeignLocation": 1, "country": "Ontario, Canada"}}}), "Canadá")

    def test_terminos(self):
        d = {x["term"]: x["value"] for x in docs.extract("gross proceeds of approximately $3.6M. at an exercise price of $1.25 per share")}
        self.assertEqual((d["Ingresos brutos"], d["Precio de ejercicio"]), ("$3.6M", "$1.25"))


class Precios(unittest.TestCase):
    def bars(self, *rows):
        return {"splits": [], "bars": [dict(zip(("date", "o", "h", "l", "c", "v"), r)) for r in rows]}

    def test_gap_real(self):
        h = self.bars(("2026-01-05", 1, 1, 1, 1, 1e6), ("2026-01-06", 2, 2.5, 1.4, 1.5, 9e6))
        g = market.gap_days(h, 70)[0]
        self.assertEqual((g["gap"], g["close"], g["filled"]), (100, -25, False))

    def test_split_sin_ajustar_no_es_gap(self):
        h = self.bars(("2026-01-05", 1, 1, 1, 1, 5e6), ("2026-01-06", 20, 21, 19, 20, 3e5))
        self.assertEqual(market.gap_days(h, 70), [])


def vivo():
    import server
    from concurrent.futures import ThreadPoolExecutor

    def one(t):
        try:
            r, q = server.sec_report(t), server.quote_report(t)["quote"]
            h, f, bad = r["shares_history"], r["float_est"], []
            if not h:
                bad.append("sin acciones")
            else:
                n = h[-1]["adjusted"]
                if q["volume"] > 20 * n:
                    bad.append(f"volumen {q['volume'] / n:.0f} veces las acciones")
                if f and not 0 < f["shares"] <= n:
                    bad.append("float imposible")
            if not f:
                bad.append("sin float")
            return t, bad
        except Exception as e:
            return t, [str(e)]
    day = [x for x in server.screener()["rows"] if "regular" in x]
    day.sort(key=lambda x: -x["regular"]["change"])
    names = [x["ticker"] for x in day if x["regular"]["volume"] > 5e5 and 0.2 <= x["regular"]["price"] <= 20][:20]
    with ThreadPoolExecutor(5) as p:
        res = list(p.map(one, ["WNW"] + [n for n in names if n != "WNW"]))
    for t, bad in res:
        print(f"{t:6} {'; '.join(bad) or 'bien'}")
    print(f"{sum(not b for _, b in res)} de {len(res)} sin avisos")


if __name__ == "__main__":
    live = "--vivo" in sys.argv
    if live:
        sys.argv.remove("--vivo")
    ok = unittest.main(exit=False).result.wasSuccessful()
    if live:
        vivo()
    sys.exit(not ok)
