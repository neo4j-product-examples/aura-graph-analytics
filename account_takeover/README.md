# Catching Account Takeovers Mid-Attack with FastPath

A hijacked bank account has a distinctive recent history: a password reset, a login from a new device, a new payee, then a large transfer, often within hours. This example uses **FastPath**, a node embedding algorithm in Aura Graph Analytics, to turn each account's sequence of events into a vector. It then finds accounts that are still active but look like confirmed takeovers did just before they were caught, with no labeled training data and no model to train.

FastPath weights recent events more heavily and measures time relative to each account's observation time, so an attack from three weeks ago and one happening right now can be compared directly.

> FastPath is a preview feature available only in Aura Graph Analytics. Your Aura project needs it enabled.

## What's in this folder

| File | What it is |
|---|---|
| `Account_Takeover.ipynb` | The notebook. Start here. |
| `load.cypher` | Creates the graph in your AuraDB instance from the CSVs. The notebook runs it for you. |
| `generate_dataset.py` | Regenerates the synthetic dataset (seeded, so output is reproducible). |
| `data/*.csv` | Accounts, events, devices, IP addresses and payees. |

## The data

2,000 accounts and about 48,000 events over a 30-day window, with hidden takeovers planted among them:

```
(Account)-[:HAS_EVENT]->(Event)-[:USED_DEVICE]->(Device)
                               -[:FROM_IP]->(IPAddress)
                               -[:TO_PAYEE]->(Payee)
```

- **30 confirmed takeovers** that finished earlier in the month. These are the reference set.
- **12 live takeovers** happening now, still labeled `active`. These are what the notebook tries to find.
- **300 legitimate decoys** that resemble parts of an attack (a new phone, a large transfer, a new payee).

`isTakeover` and `scenario` on each account are held-out ground truth, used only to score the results.

## Running it

1. Install the dependencies with `pip install -r requirements.txt`.
2. Copy `.env.example` to `.env` and fill in your Aura credentials.
3. Open `Account_Takeover.ipynb` and run the cells in order.

`load.cypher` pulls its CSVs from the raw GitHub URLs for this repo's `main` branch. If you are working from a fork or branch, update the URLs at the top of each `LOAD CSV` statement.
