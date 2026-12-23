# Voltalon

![Voltalon: what can a grid battery really earn?](docs/banniere.png)

English | [Français](README.fr.md)

Free, open-source software to estimate what a grid-connected battery (BESS) can earn, compare that with real-world figures and calculate its profitability. It runs on your computer, with no account; your data stays there.

The app is available in English and French. It picks the language of your browser, and a button at the top right switches between the two.

> A study tool, with no warranty. Results are simulations, not investment advice. Compared with 100 real British batteries, the standard model heavily overestimates reserves; a corrected model exists for Great Britain only: see [Validation](validation/README.md). No French revenue is public. Independent project, not affiliated with any of the companies and organisations mentioned.

![Market benchmark page: monthly revenue of a typical battery](docs/application.png)

## Getting started

1. Install [Python 3.11 or newer](https://www.python.org/downloads/) (on Windows, tick "Add python.exe to PATH").
2. [Download the project](https://github.com/Anelthana/voltalon/archive/refs/heads/main.zip) and unzip it.
3. Windows: double-click `lancer.bat`. Mac and Linux: `sh lancer.sh`. (*Lancer* is French for *launch*.)

The first launch installs the libraries and loads about 14 months of prices, which takes a few minutes. The app then opens at http://127.0.0.1:8765.

## Pages

| Page | Question it answers |
|---|---|
| Market benchmark | How much does a typical battery earn, month by month? |
| Prices and forecast | How volatile are prices, and what will they be tomorrow? |
| Asset replay | What could this asset have earned over a period? |
| Public comparison | Is Voltalon close to figures published by others? |
| Real batteries | Does Voltalon behave like real French batteries? |
| Great Britain | How much does a British battery earn, as a project or an existing asset? |
| Performance audit | Why is actual revenue below the benchmark? |
| Valuation | IRR, NPV, debt, sensitivities |
| Sizing | Which storage duration? |
| Tolling offers | Which offer is worth the most, over the same horizon? |

The REST API is described at `/docs`, and the MCP server answers at `/mcp`. Endpoints, field names and the source code are in French.

## Where the data comes from

No prices are shipped with the software: each user loads them directly from the sources below, whose terms apply. The code licence does not cover this data.

- **Day-ahead: actual.** Energy-Charts (Fraunhofer ISE), CC BY 4.0, data from Bundesnetzagentur | SMARD.de. Exception: for Spain, private and internal use only.
- **FCR and aFRR capacity in France: actual.** RTE, Services portal, Balancing Capacities page. Reuse is allowed if the source is cited. aFRR has been published continuously since 1 January 2026. RTE publishes in € per MW and per quarter-hour; Voltalon converts to €/MW/h.
- **aFRR energy in France: actual.** RTE, Balancing page: activated volumes and weighted average price, per quarter-hour. The activated share of an offer is the volume activated in France divided by 950 MW, the average of offers over 13 sampled days.
- **French battery fleet: actual.** RTE éCO2mix through ODRÉ, Licence Ouverte 2.0. The feed only keeps about two months; the local history grows with each launch.
- **French reserve volumes and fleet power: actual.** RTE, Services portal; national registry of storage installations through ODRÉ, Licence Ouverte 2.0.
- **Great Britain: actual.** Elexon market prices and NESO reserve auctions, loaded when the page is opened.
- **Modelled**, from adjustable assumptions: intraday and French aFRR capacity before 2026. An import (Data page) replaces them and takes priority over any automatic loading.
- **Solar: modelled** (solar geometry and random cloud cover).

Prices update at every launch (`VOLTALON_HORS_LIGNE=1` turns this off). The RTE interface used is public but undocumented: if it changes, the app carries on with the prices already loaded.

The app shows how much of the revenue depends on modelled prices.

## Method and limits

- One linear programme per day, at quarter-hour resolution (`voltalon/moteur.py`).
- Central: the day before, day-ahead and reserves are chosen on forecasts that only use the past (reserves: average per block over the last 7 days). On the day, actual aFRR activations and intraday readjustment in 4-hour steps, without knowing what comes next. Settled at actual prices.
- Ceiling: prices known in advance, unreachable in practice.
- Cautious: the previous day's prices, no intraday.
- Back to half charge every evening: for 2 h of storage this costs at most 2% of revenue. The battery has no effect on prices.
- aFRR energy is shared in proportion to offers and settled at the average price, only when that price beats day-ahead. The simulation delivers less of it than real batteries: this is cautious.
- The valuation follows a reserve saturation scenario (3, 6 or 12 years, floors of 20, 25 and 40%). Dispatch is re-optimised at each price level. These speeds are assumptions, not forecasts.
- Revenue is gross: the aggregator's fee (15% by default) is only deducted in the valuation.
- Default investment: €620k/MW for 2 h, an order of magnitude published by Solmeria for France.
- Reserve offers: rejected if the market pays less than 25% of the expected price (adjustable). This value roughly reproduces the aFRR delivered by real batteries. Rejected power is re-planned on energy.
- Reserves in France: per MW, a battery cannot sell more than what RTE buys divided by the power of all batteries (national registry). This is an average maximum, not a forecast. The setting "Reserve cap" can remove it, or reduce aFRR to what transmission-connected batteries appear to deliver (24% of their power up, 17% down, late 2026): see [Validation](validation/README.md#france).
- Reserves outside France and Great Britain: excluded until their prices are imported, because no actual price is loaded.
- Default round-trip efficiency: 77%, auxiliaries included, measured on French batteries. The Great Britain mode keeps 85%, measured on British batteries.
- Achievement rate: profitability only counts 80% of simulated revenue. This is the coefficient published by Modo, drawn from the British market, not a French measurement. Our own British comparison gives 84 to 85% for the standard model.
- No actual revenue of a French battery is public. The Real batteries page validates behaviour (charging and discharging times and prices), not revenue.
- Intraday: no free French source that can be reused automatically was found. Nord Pool and EPEX sell the history; JAO's terms forbid collection by robots. The effect is small: removing or doubling the modelled gap between intraday and day-ahead changes revenue by about 2% (76 days from January to October 2026).

## Validation

On 100 real British batteries and 73 days never used for tuning (in £/MW/year):

| | Real | Standard model | Great Britain mode, project |
|---|---|---|---|
| Total | 47,700 | 56,300 | 49,500 |
| Reserves | 17,000 | 42,500 | 15,600 |
| Energy and balancing | 30,700 | 13,800 | 33,900 |

- The standard model, without a reserve cap, overestimates reserves and underestimates energy: its total is only close because these errors partly cancel out.
- The Great Britain mode fixes the split, but the gap changes with the period, and it is not better day by day.
- For an existing battery, a second mode uses its past results: 19% error per battery, on 27 days kept for that single test.

Method, limits and script: [validation/README.md](validation/README.md).

## Tests

    python -m pytest

## Licence

[MIT](LICENSE): anyone can use, modify and redistribute the software, even commercially, as long as the licence notice is kept.

Fixes and ideas are welcome, especially actual battery revenues, even anonymised.
