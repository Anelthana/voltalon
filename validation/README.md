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

The setting "Reserves won (saturation)", on the Data page, limits the reserves the battery obtains. It is 100% by default, because nothing yet shows how far French reserves are saturated: lower it to test the risk. On the 54 tuning days:

| Reserves won | About 1 h | About 2 h |
|---|---|---|
| 100% | 41,400 | 50,900 |
| 30% | 20,200 | 31,500 |
| 10% | 13,200 | 25,100 |
| Real | 34,400 | 42,800 |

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

About 40 minutes the first time. It writes [resultats.json](resultats.json) and the settings shipped with the software. No market data is shipped with the project.

Contains BMRS data © Elexon Limited copyright and database right 2026 ([licence](https://www.elexon.co.uk/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/)). Supported by National Energy SO Open Data ([licence](https://www.neso.energy/data-portal/neso-open-licence)).
