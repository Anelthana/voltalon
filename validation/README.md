# Validation against real batteries

In Great Britain, the revenue of each grid battery can be rebuilt from public data, one day at a time. No French battery publishes its revenue, so France is checked on behaviour only.

Voltalon therefore does two different things:

- **An existing British battery, on a given day: measured.** No model. 164 batteries, any day since 1 April 2025.
- **A project with no track record: simulated.** The model is then judged against the measured revenue of real batteries.

## Measured revenue of one battery on one day

The method follows the one published by [Modo Energy](https://modoenergy.com/benchmarks/methodology/asset/gb), whose index is an industry reference:

| Source | Calculation |
|---|---|
| Market | Declared schedule (PN): the hourly part at the day-ahead price, the rest at the market index price |
| Balancing | Balancing mechanism payments |
| Deviations | (meter - schedule - balancing volume) x imbalance price, leaving out energy delivered as frequency response |
| Reserves | MW won in the NESO auctions x clearing price |
| Capacity market | Yearly contract from the public register x auction price, indexed and spread by month like the official payments. Shown separately |

**Checks** (one-off, 23 December 2026)

- Two programs written separately give the same average revenue for 100 batteries over 258 days: £63,261 and £63,263/MW/year (before the power correction below).
- One battery, 23 November to 22 December 2026, against the split shown by BESScope, Deep Delved Limited ([bess.deepdelved.com](https://bess.deepdelved.com)). Blackhillock 3, £/MW/year: balancing -122,391 in both, each reserve identical, market 179,392 against 178,843, deviations -375 against 1,249.
- 22 of the 25 batteries ranked highest by BESScope over that month could be matched. Capacity market included on both sides, the median gap is £4,300/MW/year, in either direction. It goes from -11,700 to 18,600. The rest comes from different conventions:

  | Difference | Here | BESScope, as its figures suggest | Example |
  |---|---|---|---|
  | Market price | Day-ahead for the hourly part | Average of all exchange trades | Lea Marston 1 to 3 |
  | Days without any activity | Count as zero | Left out of the average | Monk Fryston, Hawthorn Pit |
  | Capacity contract covering several batteries | Shared by power | Shared equally, or given to one battery | Lea Marston 4, Thurrock 1 |
  | Deviations of aggregated units (2__) | Counted | Not counted | Hawthorn Pit |

  With their conventions applied, 17 of the 22 published figures fall between the two ways of pricing the market (as done here, or everything at the short-term price), and the other five are at most £1,100 outside. That range is £2,000 to £19,000 wide, so this explains the gaps without proving every pound.
- Capacity market: for five batteries, the amount matches BESScope to within 0.1% once the contract is shared the same way. The price indexation matches the table published by EMR Settlement.
- Whole fleet, April to October 2026, against the monthly figures published by Modo: market within £0.5k to £9k/MW/year, balancing within £0.2k to £3.4k. Deviations are £3k to £6k lower here. Fleet power (7.55 GW) was inferred from their reserve revenue.

**What it does not count**

- Network charges and private contracts (tolling, floors): not public.
- The capacity market is left out for 52 batteries, mostly aggregated units whose site is not public. For the others, contracts are matched by postcode, by hand. This is the contracted amount: penalties, or payments suspended because a site is late, are not public in this form.
- The actual trades. The schedule is valued at public prices, not at the price each operator obtained.
- Frequency response energy is not published by battery. It is estimated from the deviation itself, within the MW sold.
- Recent days: the meter is published after about 8 days, and Elexon can adjust its figures for a few weeks. The page says when a figure is provisional.
- Declared power is sometimes wrong at Elexon: 25 batteries out of 164 exceed it by more than 10%, or never come within 12% of it. Their fifth highest day is used instead. Lea Marston 4 is declared at 100 MW and never goes above 50.
- Aggregated portfolios without a meter of their own are left out.

## Simulated revenue of a project

Capacity market excluded. Energy = 0.746 x the best possible trading at day-ahead prices + £25.61 per day and per MWh of usable storage. Reserves = what the other batteries of the same type (about 1 h or about 2 h) won that day.

The two numbers come from April to December 2026. The previous winter was downloaded and opened only once the shape of the model was frozen. One change came after: the frozen version relearned its two numbers every day from recent results, which the software cannot do quickly, so they are now fixed. On the last 92 days of the winter, the relearning version gave 113%: too cautious, where the fixed one is too optimistic. The power correction was also made after the test. It raised real revenue and the project model by 3 to 4%, but did not change the 85%.

| £/MW/year | April to December 2026 (tuning) | 15 November 2025 to 31 March 2026 (test) |
|---|---|---|
| Batteries, days | 101, 258 | 89, 137 |
| Real | 65,400 | 39,000 |
| Simulated | 61,600 | 45,900 |
| Real / simulated (95% interval) | 106% (103 to 110%) | **85% (79 to 89%)** |
| Mean error, fleet, one day | 18% | 24% |
| Error, one battery over the period | 28% | 51% |
| Mean error, one battery, one day | 46% | 64% |
| Eight batteries out of ten, real / simulated | 73 to 149% | 34 to 122% |

- On the unseen winter the model was too optimistic by about 15%. It follows good and bad days well (correlation of 0.92), but not which battery does best (0.35).
- **No model tested gives the revenue of one battery on one day.** With the battery's own past results and its known auction results, the mean error on those 92 winter days was still 52% (before the power correction). This is why existing batteries are measured, not simulated.

## The standard model

This is the model used for every other country, here without any cap on reserves:

| £/MW/year | Real | Standard |
|---|---|---|
| April to December 2026, 229 days | 64,000 | 54,900 |
| of which reserves | 15,100 | 40,900 |
| of which energy and balancing | 49,000 | 14,000 |
| Winter, 57 days | 42,200 | 30,000 |

It sells almost three times too much reserve and earns far too little on energy; the two errors partly cancel out. In France, a cap based on RTE purchases limits the first one (see below).

## Correction

Until 23 December 2026, this page said that real batteries earned 96% of the revenue simulated for a project, and 85% for the standard model. Real revenue was then rebuilt differently: everything at the short-term price, and frequency response energy counted as a loss. That gave about £48,000/MW/year, too low compared with industry indices. Those figures are withdrawn.

## France

No French battery publishes its revenue, and nobody publishes the share of reserves supplied by batteries. Two things can still be checked.

**A hard limit.** On average, batteries cannot sell more reserves than RTE buys. In November and December 2026, RTE bought about 580 MW of FCR and 660 to 670 MW of aFRR in each direction, for a fleet of 2,390 MW in mainland France. That is at most 24% of fleet power in FCR and 28% in aFRR, where the model used to allow 30% and 50%. This cap is now the default.

**A measured share.** When RTE activates aFRR, the batteries that supply it change power at the same moment, and éCO2mix records it. Over 52 days (1 November to 22 December 2026), batteries responded with:

| Per MW activated | Up | Down |
|---|---|---|
| Response | 0.32 MW (0.25 to 0.39) | 0.22 MW (0.18 to 0.26) |
| First half of the period | 0.38 | 0.25 |
| Second half | 0.25 | 0.19 |
| Activations taken from another day | -0.04 to 0.04 | -0.03 to 0.03 |

When a known response is added to the data, the method finds it: 0.10, 0.31 and 0.59 for 0.1, 0.3 and 0.6.

éCO2mix shows almost only the batteries connected to the transmission grid. In Auvergne-Rhône-Alpes, where 182 MW are on the distribution grid, it never shows more than 8 MW. The response therefore comes from about 885 MW, not from the whole fleet. Per MW, these batteries appear to deliver 24% of their power in upward aFRR and 17% downward, which is 86% and 59% of the average limit above.

Effect on a 2 h battery, December 2025 to December 2026, one day in five:

| Reserves | €/MW/year |
|---|---|
| No cap | 273,000 |
| RTE purchases (default) | 244,000 |
| Measured share | 216,000 |

**Efficiency.** The same batteries returned 77% of the energy they took, auxiliaries included. In the national registry, the 15 older sites that publish both figures give 74% (median 76%). The default is now 77% instead of 85%.

**Cycles.** These 885 MW (1,464 MWh) made 0.76 cycles a day. The first model made 1.13, because it traded for very small gains. With the measured efficiency, asking for at least 15 €/MWh of gain to discharge, instead of 8, gives about 0.8 (0.77 to 0.80 depending on the calculation). This value was set on these 52 days. Over 2026, a 2 h battery then makes 0.95 cycles a day, against a median of 0.74 for 69 real sites of about 2 h in the registry. Batteries of 1 h or less still cycle too much in the model.

**Reserve offers.** The model used to ask for at least 50% of the expected price and lost almost half of its aFRR offers. It obtained 14% of its power in each direction, against 24% upward and 17% downward for the real batteries. At 25%, it obtains about 20% on average. This value was set on these 52 days.

**Value of energy.** Real revenue is not published, but energy can be valued: aFRR at the price published by RTE, everything else at the day-ahead price.

| k€/MW/year, 52 days | Real, rebuilt | Simulated |
|---|---|---|
| Energy markets | -15.8 | 19.0 |
| aFRR energy | 77.5 | 45.0 |
| Total | 61.7 (28 to 123) | 64.0 |

The total was not used for tuning. Real batteries deliver more aFRR energy than the model and trade less: the two gaps cancel out. The interval is very wide, because a few days of very high prices make most of this revenue.

**Corrections.** Two earlier versions of this section were online on 23 December 2026. The first compared éCO2mix with the whole fleet: it gave 0.34 cycles a day and 147,000 €/MW/year for the measured share, both too low. The second kept an efficiency of 85% and made up for it with a minimum gain of 45 €/MWh.

**What public data cannot settle**

- Actual revenue of French batteries is not public. Behaviour can be checked, not a total in euros.
- The response measures aFRR *energy*, not auctions won, and part of it may be FCR: both follow grid frequency, and no public frequency data was found to separate them. The battery share of FCR is unknown.
- éCO2mix only keeps two months. The French settings rest on November and December 2026 and must be checked again in spring.
- The visible batteries are large and last 1.7 h on average. In the registry, those of 1 h or less cycle less than in the model.

## Method

- Averages are weighted by power. Errors are relative to average real revenue. Intervals come from redrawing whole weeks.
- Only batteries with a complete meter that ran at least 9 days in 10 are kept: 101 out of 164. This probably flatters the real figures.
- Usable storage is measured on the meter, since durations are not published in this data.
- When Elexon publishes a balancing payment without its volume, the deviation for that half-hour is ignored.
- In the standard model, FCR stands for Dynamic Moderation (30 minutes of energy), aFRR for Dynamic Containment (15 minutes, without activation), and the French grid tariff is removed.
- Great Britain is not France: no aFRR, but a very active balancing mechanism. The British settings must not be used elsewhere.

## Run it again

    python validation/grande_bretagne.py
    python validation/capacite.py

About two hours of downloads the first time, then about a minute. The first script writes [resultats.json](resultats.json) and [britannique.json](../voltalon/britannique.json), shipped with the software: settings, battery list, corrected powers and monthly measured revenue. The second, to run again each March and each 1 October, writes [capacite.json](../voltalon/capacite.json): capacity market contracts. The code is in [mesure.py](../voltalon/mesure.py) and [britannique.py](../voltalon/britannique.py).

For France, `python validation/france.py` takes about a minute and writes [resultats_france.json](resultats_france.json); its data only goes back two months, so results change with the date.

Contains BMRS data © Elexon Limited copyright and database right 2026 ([licence](https://www.elexon.co.uk/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/)). Supported by National Energy SO Open Data ([licence](https://www.neso.energy/data-portal/neso-open-licence)). Contains public sector information licensed under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/) (LCCC, ONS). Monthly weighting factors of the capacity market: EMR Settlement Limited.
