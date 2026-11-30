# Änderungen gegenüber SPEC.md

Hier steht jede Abweichung von der ursprünglichen SPEC (Stand 30.11.2026), mit Grund.
Bei Widerspruch gilt diese Datei.

---

## 1. Regime-Zuordnung umgedreht (SPEC 5.5) – 30.11.2026

**Grund:** In Krisen steigt die Korrelation der Einzelwerte. Der Index-VIX steigt dann stärker
als VIXEQ, das Verhältnis VIXEQ/VIX und damit der z-Wert **fallen**. Geprüft mit echten Daten:

| Krise | tiefster z-Wert |
|---|---|
| Corona, Feb/März 2020 | −2,73 (27.02.2020) |
| Yen-Carry-Trade, Aug 2024 | −4,02 (05.08.2024) |
| Zölle, Apr 2025 | −2,77 (04.04.2025) |

**Neu (Grenzen an 0 gespiegelt, „concentration“ entfällt):**

| z | Regime | Parameter |
|---|---|---|
| z < −1,5 | systemic | `regime_systemic_below = -1.5` |
| −1,5 ≤ z < −1,0 | elevated | `regime_elevated_below = -1.0` |
| −1,0 ≤ z < 1,0 | normal | |
| z ≥ 1,0 | dispersion | `regime_dispersion_from = 1.0` |

−1,5 entspricht der 1,5σ-Grenze des Regime Detectors (gespiegelt), die übrigen Grenzen sind Annahmen.

## 2. Regime-Glättung (neu) – 30.11.2026

Ein neues Regime gilt erst, wenn es `regime_confirm_days` Handelstage **in Folge** besteht
(Default 5). Bis dahin bleibt das zuletzt bestätigte Regime gültig. Kein Look-ahead: Es werden
nur Tage bis einschließlich t verwendet.

Wirkung (09/2014–11/2026): Regime-Wechsel pro Jahr sinken von ca. 62 (roh) auf ca. 9 (bestätigt).

**Plausibilitätscheck März 2020:** Vom 28.02. bis 23.03.2020 (Kurstief) durchgehend `systemic`.
Vom 24.03. bis 31.03. `elevated`, weil das rollierende 60-Tage-Fenster die Krise dann schon
teilweise im Mittelwert enthält (Eigenschaft des rollierenden z-Werts). Im März ist `systemic`
das häufigste Regime (16 von 22 Handelstagen).

## 3. Ausstieg E3 (SPEC 7) – 30.11.2026

**Alt:** Ab 18 Monaten verkaufen, wenn Regime = Seitwärts (normal/concentration) oder unknown.

**Neu:** Ab `exit_time_limit_months` (18) täglich zum Schlusskurs prüfen:
- Regime in `exit_time_hold_regimes` (Default: nur `systemic`) → **halten**
- sonst (auch `unknown`) → **verkaufen** am nächsten Handelstag zum Open

Gemeint ist das **bestätigte** (geglättete) Regime.

## 4. VIXEQ-Datenquelle (SPEC 4.1) – 30.11.2026

Yahoo liefert für `^VIXEQ` nur wenige Tage. Die Historie wird automatisch von Cboe geladen
(`VIXEQ_History.csv`, nur Schlusskurse, ab 19.06.2014). Yahoo ergänzt die letzten Tage.
Manueller CSV-Upload bleibt als Fallback.

## 5. Sparplan-Baseline präzisiert (SPEC 9.1, 8) – 30.11.2026

- Gleiche Kosten wie die Strategie (`costs.py`): je Rate `fee_per_order` (1 USD) +
  `spread_pct` (0,1 %) vom Ordervolumen. Investiert wird
  `Volumen = (monthly_savings − fee_per_order) / (1 + spread_pct)`.
- Vereinfachung: `^SP500TR` ist ein Index, keine ETF-Kosten (TER) berücksichtigt.
- Kaufkurs: Open von `^SP500TR` (geprüft: echte Open-Werte, seit 2014 nur 4 Tage mit Open = Close).
  Fehlt der Open oder ist er gleich dem Close (Platzhalter bei Yahoo), wird zum Close gekauft.
  Betrifft im Zeitraum 2014–2026 genau einen Kauftag (01.07.2019); wird in der UI angezeigt.
- Max. Drawdown wird auf den Depotwert inkl. laufender Einzahlungen berechnet (wie SPEC 9.2).

## 6. Backtest-Ablauf präzisiert (SPEC 5, 6, 7) – 30.11.2026

Wo die SPEC die Reihenfolge innerhalb eines Tages offen lässt, gilt:

1. Einzahlung am ersten Handelstag des Monats (vor allen Orders)
2. Knock-out-Prüfung offener Tranchen (Tagestief ≤ Basispreis)
3. Ausstiegsregeln (Phase 5: E4)
4. Zyklus-Ende: keine offene Tranche und Tageshoch ≥ eingefrorenes Hoch
5. Einstiege: Stufen nur der Reihe nach (Stufe k erst nach Stufe k−1, auch am selben Tag)
6. Bewertung zum Schlusskurs

- **Ausstiege vor Einstiegen:** Eine heute gekaufte Tranche wird nicht am selben Tag verkauft.
- **KO-Prüfung am Kauftag:** vorsichtig – eine neue Tranche wird sofort mit dem Tagestief
  geprüft (das Tief könnte nach dem Kauf gelegen haben). Entschieden 30.11.2026.
- **Stufe ohne Cash:** Löst eine Stufe aus, obwohl kein Cash da ist, gilt sie als ausgelöst
  (Auslösekurs zählt für B1), es entsteht aber keine Tranche; wird als Ereignis protokolliert.
- **Endbewertung:** Offene Tranchen am letzten Tag zum Schlusskurs, ohne Verkaufskosten
  (gleich wie der Sparplan, der ebenfalls nicht verkauft wird).

---

## Offene Fragen

- **Einstiegs-Filter `regime_blocked_for_entry` (Default `["dispersion"]`):** Nach der Umkehr
  bedeutet `dispersion` jetzt „Einzelwerte laufen auseinander, Index ruhig“ (hoher z-Wert).
  Soll der Einstieg weiterhin in diesem Regime blockiert werden, oder eher in `systemic`?
  → vor Phase 6 klären.
