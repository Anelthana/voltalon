# Validation against real batteries

Voltalon compared with 100 real British batteries (4.3 GW), on 54 days spread from April to November 2026. No French battery publishes its revenue; in Great Britain it can be rebuilt from public data, one battery at a time.

## Results

Average revenue in £/MW/year, weighted by power:

| Batteries | Number | Total, real | Total, Voltalon | Reserves, real | Reserves, Voltalon | Energy and balancing, real | Energy, Voltalon |
|---|---|---|---|---|---|---|---|
| All | 100 | 40,300 | 47,800 | 11,000 | 36,700 | 29,300 | 11,100 |
| About 1 h | 33 | 34,300 | 40,900 | 27,700 | 37,800 | 6,600 | 3,100 |
| About 2 h | 67 | 43,000 | 50,800 | 3,600 | 36,200 | 39,300 | 14,600 |

**What holds**

- Total revenue: the real batteries earned 84% of Voltalon's central case (95% interval over days: 75 to 95%). Pricing all deviations at the market price instead gives 86%. The valuation already counts only 80% of simulated revenue.
- Good and bad days: correlation of 0.80 between days.
- Efficiency: 85.7% measured from the meters, auxiliaries included. The default was lowered from 87 to 85% as a result.

**What does not hold**

- The split is wrong. Voltalon sells far too much reserve and earns too little on energy, so the correct total partly comes from two errors that cancel out.
- Reserves are overestimated because the model assumes that every offer at the market price is taken. In Great Britain the volumes are limited and the batteries compete for them.
- Energy is underestimated because the model has no balancing mechanism and trades less often than real operators.
- One battery alone: 8 in 10 earn between 57 and 114% of the simulated revenue. Correlation between batteries is only 0.40.

## The saturation setting

The setting "Reserves won (saturation)", on the Data page, limits the reserves the battery obtains. It is 100% by default, because nothing yet shows how far French reserves are saturated: lower it to test the risk. On the British sample:

| Reserves won | About 1 h, Voltalon | About 2 h, Voltalon |
|---|---|---|
| 100% | 40,900 | 50,800 |
| 30% | 19,800 | 31,300 |
| 10% | 12,700 | 24,900 |
| Real | 34,300 | 43,000 |

With realistic reserves, Voltalon becomes too low for 2 h batteries, because the balancing revenue is missing. The setting corrects reserves, not energy.

## Method

- Real revenue = declared schedule at the market index price + balancing payments + deviation from the schedule at the imbalance price + reserves won in the NESO auctions. It is a reconstruction, not the operators' accounts.
- Voltalon runs with its default settings and forecasts that only use the past. FCR stands for Dynamic Moderation (30 minutes of energy), aFRR for Dynamic Containment (15 minutes, without activation), and the French grid tariff is removed.
- Each battery is simulated with the usable energy measured on its meter, since storage durations are not published in this data.

## Limits

- Great Britain is not France: no aFRR, but a very active balancing mechanism.
- No winter: April to November only, one day in four.
- Only batteries with a complete meter that ran at least 9 days in 10 are kept: 100 out of 163. This probably flatters the real figures.
- The market index is mostly short-term trades. The actual contract prices are not public.
- When Elexon publishes a balancing payment without its volume, the deviation for that half-hour is ignored.

## Run it again

    python validation/grande_bretagne.py

About 15 minutes the first time. No data is shipped with the project; figures are in [resultats.json](resultats.json).

Contains BMRS data © Elexon Limited copyright and database right 2026 ([licence](https://www.elexon.co.uk/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/)). Supported by National Energy SO Open Data ([licence](https://www.neso.energy/data-portal/neso-open-licence)).
