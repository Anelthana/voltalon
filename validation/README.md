# Validation against real batteries

Voltalon compared with 100 real British batteries (4.3 GW), on 127 days from April to December 2026. No French battery publishes its revenue; in Great Britain it can be rebuilt from public data, one battery at a time.

Three models are compared:

- **Standard**: the model used for every other country.
- **Project**: British mode for a battery with no track record.
- **Existing**: British mode for a battery whose past results are known.

## Results on days never used for tuning

Average revenue in £/MW/year, weighted by power, on 73 days from August to December:

| | Real | Standard | Project |
|---|---|---|---|
| Total | 47,700 | 56,300 | 49,500 |
| Reserves | 17,000 | 42,500 | 15,600 |
| Energy and balancing | 30,700 | 13,800 | 33,900 |
| Real / simulated (95% interval) | | 85% (77 to 92%) | 96% (85 to 108%) |
| Error, one day | | 43% | 52% |
| Error, one battery | | 37% | 33% |

The existing mode was designed after seeing part of these days. It can only be judged on the 27 sealed days it could simulate, out of 40 drawn at random and opened once, after the model was frozen. Real revenue on those days: £51,700.

| 27 sealed days | Existing |
|---|---|
| Total | 47,600 |
| Reserves | 14,700 |
| Energy and balancing | 32,900 |
| Real / simulated (95% interval) | 109% (99 to 119%) |
| Error, one day | 25% |
| Error, one battery | 19% |

**What holds**

- The split between reserves and energy is now realistic. The standard model sold far too much reserve and earned too little on energy; both errors partly cancelled out in its total.
- For a known battery, its own habits are the best predictor: the error for one battery drops to 19%.

**What does not hold**

- The total moves a lot between periods. Real / simulated in project mode: 84% from August to November (26 days), 110% in early December (13 days), 102% on the sealed days (34 days).
- Day by day, the project mode is not better than the standard model. On 3 and 4 December, reserve prices jumped and the model missed most of that revenue.
- The project mode does not tell which battery will do best (correlation of 0.32 between batteries).
- The existing mode needs history, and notices a change of strategy late.

## By group of days

| Group | Days | Real | Standard | Project | Existing | Used to tune |
|---|---|---|---|---|---|---|
| Tuning, April to November | 54 | 40,000 | 47,800 | 42,700 | 38,500 (45 days) | project, existing |
| August to November | 26 | 45,200 | 61,800 | 53,900 | 46,700 | existing |
| 1 to 14 December | 13 | 49,900 | 57,200 | 45,500 | 55,500 | existing |
| Sealed, April to November | 34 | 48,800 | 51,700 | 47,800 | 47,600 (27 days) | none |

Existing covers fewer days in two groups because it needs at least 8 earlier days; real revenue on those days was 39,000 and 51,700.

## How the British modes work

- **Reserves, project**: limited to the share won over the previous 7 days by batteries of the same type. Batteries of about 1 h put about 45% of their power in Dynamic Containment, those of about 2 h only 5%.
- **Energy, project**: simulated trading times 0.75, plus a balancing premium proportional to usable energy and to how much prices move that day. These two numbers were tuned on the revenue of the 54 tuning days.
- **Reserves, existing**: average power this battery won over the previous 7 days, quick and slow reserves included, at the prices of the day. Offers grow slightly when prices rise.
- **Energy, existing**: same shape for all batteries, scaled to each battery's past revenue. In the tests, only days at least a week old are used.

The code is in [voltalon/britannique.py](../voltalon/britannique.py); the script below uses the same functions.

## The saturation setting of the standard model

The setting "Reserves won (saturation)", on the Data page, limits the reserves the battery obtains. It is 100% by default. In France, a cap based on RTE purchases also applies (see below). On the 54 tuning days:

| Reserves won | About 1 h | About 2 h |
|---|---|---|
| 100% | 41,400 | 50,900 |
| 30% | 20,200 | 31,500 |
| 10% | 13,200 | 25,100 |
| Real | 34,400 | 42,800 |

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

- Real revenue = declared schedule at the market index price + balancing payments + deviation from the schedule at the imbalance price + reserves won in the NESO auctions. It is a reconstruction, not the operators' accounts. Pricing all deviations at the market price instead gives 85% for the standard model on the tuning days, against 84%.
- FCR stands for Dynamic Moderation (30 minutes of energy), aFRR for Dynamic Containment (15 minutes, without activation), and the French grid tariff is removed.
- Each battery is simulated with the usable energy measured on its meter, since storage durations are not published in this data.
- Efficiency measured from the meters, auxiliaries included: 85.5%.
- Correction: the first published version missed one hour of metering on 7 days out of 54, which raised real revenue by 0.7%. The ratio of 84% did not change.

## Limits

- Great Britain is not France: no aFRR, but a very active balancing mechanism. The British settings must not be used elsewhere.
- No January to March, and only 13 winter days.
- Only batteries with a complete meter that ran at least 9 days in 10 are kept: 100 out of 163. This probably flatters the real figures.
- The market index is mostly short-term trades. The actual contract prices are not public.
- When Elexon publishes a balancing payment without its volume, the deviation for that half-hour is ignored.

## Run it again

    python validation/grande_bretagne.py

About 40 minutes the first time. For France, `python validation/france.py` takes about a minute and writes [resultats_france.json](resultats_france.json); its data only goes back two months, so results change with the date. It writes [resultats.json](resultats.json) and the settings shipped with the software. No market data is shipped with the project.

Contains BMRS data © Elexon Limited copyright and database right 2026 ([licence](https://www.elexon.co.uk/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/)). Supported by National Energy SO Open Data ([licence](https://www.neso.energy/data-portal/neso-open-licence)).
