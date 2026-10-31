"""
Synthetic account-takeover dataset generator for the FastPath + Aura Graph
Analytics demo.

FastPath embeds a base node's *sequence of events*, weighting recent events more
heavily and measuring time relative to an observation time. This script builds a
retail-banking graph where each Account has a 30-day trail of Events (logins,
password resets, payee additions, transfers, profile changes), each tied to a
Device, an IP address and (for payment events) a Payee.

Hidden in the data are ~2% account takeovers, in three flavours:
  takeover_classic   reset -> attacker device login -> (profile change) ->
                     new payee -> large transfer, all within a few hours
  takeover_nocreds   no reset (stolen credentials): a burst of attacker-device
                     logins -> new payee -> large transfer
  takeover_slowburn  reset, then the attacker waits 1-3 days before cashing out

Two groups of takeovers:
  confirmed  attack finished earlier in the window and the account is labelled
             `confirmed_takeover`. Their observationTime is just after the last
             fraudulent event, so a FastPath embedding captures the lead-up.
  live       attack is happening NOW (observationTime = end of window) and the
             account is still labelled `active`. About half are caught mid-attack,
             before the cash-out transfer. These are the ones the demo finds.

Decoys look like parts of an attack but are legitimate:
  new_phone     password reset + login from a brand-new device
  big_transfer  large transfer to a long-known payee
  new_payee     new payee added, followed by a mid-sized transfer

Attackers reuse a small pool of devices, IPs and mule payees across victims.

Time is measured in hours from the start of a 30-day window (0 .. 720). "Now"
is 720. Event timestamps and observation times share this scale.

Output files (CSV, written to ./data):
  accounts.csv      - accounts, observationTime, label and held-out ground truth
  devices.csv       - device nodes
  ip_addresses.csv  - IP address nodes
  payees.csv        - payee nodes
  events.csv        - one row per event, with the account/device/IP/payee it touches
"""

from pathlib import Path

import numpy as np
import pandas as pd

rng = np.random.default_rng(42)
OUT = Path(__file__).parent / "data"
OUT.mkdir(exist_ok=True)

WINDOW_HOURS = 720.0  # 30 days
NOW = WINDOW_HOURS

N_ACCOUNTS = 2000
N_CONFIRMED = 30
N_LIVE = 12
N_DECOY_NEW_PHONE = 120
N_DECOY_BIG_TRANSFER = 80
N_DECOY_NEW_PAYEE = 100

# attack flavours: (classic, nocreds, slowburn)
CONFIRMED_MIX = ["classic"] * 15 + ["nocreds"] * 8 + ["slowburn"] * 7
LIVE_MIX = ["classic"] * 6 + ["nocreds"] * 3 + ["slowburn"] * 3

N_ATTACKER_DEVICES = 6
N_ATTACKER_IPS = 8
N_MULE_PAYEES = 12
N_SHARED_PAYEES = 600
N_HOME_IPS = 1500
N_MOBILE_IPS = 40

EVENT_TYPES = {
    "LOGIN": 0,
    "PASSWORD_RESET": 1,
    "PAYEE_ADDED": 2,
    "TRANSFER": 3,
    "PROFILE_CHANGE": 4,
}


class Registry:
    """Hands out internal integer ids; real ids are assigned (shuffled) at the end."""

    def __init__(self):
        self.n = 0

    def new(self):
        self.n += 1
        return self.n - 1

    def new_many(self, k):
        return [self.new() for _ in range(k)]


devices, ips, payees = Registry(), Registry(), Registry()

attacker_devices = devices.new_many(N_ATTACKER_DEVICES)
attacker_ips = ips.new_many(N_ATTACKER_IPS)
mule_payees = payees.new_many(N_MULE_PAYEES)
shared_payees = payees.new_many(N_SHARED_PAYEES)
home_ips = ips.new_many(N_HOME_IPS)
mobile_ips = ips.new_many(N_MOBILE_IPS)

# Utilities, landlords and big retailers get paid by many accounts
payee_weights = 1.0 / (rng.permutation(N_SHARED_PAYEES) + 1) ** 0.7
payee_weights /= payee_weights.sum()


# ---------------------------------------------------------------------------
# Event helpers
# ---------------------------------------------------------------------------
def make_event(kind, t, device, ip, payee=None, amount=0.0):
    return {
        "eventType": kind,
        "t": float(t),
        "device": device,
        "ip": ip,
        "payee": payee,
        "amount": float(amount),
    }


def hours_of_day(n):
    """Legit activity clusters in the daytime, with a thin uniform tail."""
    h = rng.normal(14, 4.5, n) % 24
    tail = rng.random(n) < 0.08
    h[tail] = rng.uniform(0, 24, tail.sum())
    return h


def normal_times(rate_per_day, t_end):
    n = rng.poisson(rate_per_day * t_end / 24)
    days = rng.integers(0, int(np.ceil(t_end / 24)), n)
    t = days * 24 + hours_of_day(n)
    return np.sort(t[t < t_end])


def lognormal_amount(median, sigma=0.9, lo=5.0):
    return round(max(lo, float(rng.lognormal(np.log(median), sigma))), 2)


# ---------------------------------------------------------------------------
# Accounts: devices, IPs, known payees
# ---------------------------------------------------------------------------
accounts = []
for i in range(N_ACCOUNTS):
    # ~6% of accounts share their primary device with an earlier account (households)
    if i > 0 and rng.random() < 0.06:
        primary = accounts[int(rng.integers(0, i))]["primary"]
    else:
        primary = devices.new()
    secondary = devices.new() if rng.random() < 0.30 else None
    known_payees = list(
        rng.choice(shared_payees, size=int(rng.integers(2, 6)), replace=False, p=payee_weights)
    )
    accounts.append({
        "accountId": f"A{i:04d}",
        "primary": primary,
        "secondary": secondary,
        "home_ip": home_ips[int(rng.integers(0, N_HOME_IPS))],
        "payees": known_payees,
        "tenureDays": int(rng.integers(30, 3000)),
        "segment": "premium" if rng.random() < 0.15 else "retail",
        "scenario": "normal",
        "events": [],
        "observationTime": NOW,
        "status": "active",
        "attack_mix": None,
    })


def account_ctx(acc):
    """Pick the device and IP a legitimate customer would use for one event."""
    if acc["secondary"] is not None and rng.random() < 0.2:
        dev = acc["secondary"]
    else:
        dev = acc["primary"]
    ip = acc["home_ip"] if rng.random() < 0.7 else mobile_ips[int(rng.integers(0, N_MOBILE_IPS))]
    return dev, ip


# ---------------------------------------------------------------------------
# Scenario assignment
# ---------------------------------------------------------------------------
order = rng.permutation(N_ACCOUNTS)
cursor = 0


def take(k):
    global cursor
    ids = order[cursor:cursor + k]
    cursor += k
    return ids


confirmed_ids = take(N_CONFIRMED)
live_ids = take(N_LIVE)
new_phone_ids = take(N_DECOY_NEW_PHONE)
big_transfer_ids = take(N_DECOY_BIG_TRANSFER)
new_payee_ids = take(N_DECOY_NEW_PAYEE)

SCENARIO_NAMES = {
    "classic": "takeover_classic",
    "nocreds": "takeover_nocreds",
    "slowburn": "takeover_slowburn",
}


# ---------------------------------------------------------------------------
# Attacks
# ---------------------------------------------------------------------------
def attack_events(variant, t0):
    """Return the attacker's events for one victim, starting at t0 (hours)."""
    dev = int(rng.choice(attacker_devices))
    ip = int(rng.choice(attacker_ips))
    mule = int(rng.choice(mule_payees))
    ev = []
    t = t0

    def big_transfer(t):
        return make_event("TRANSFER", t, dev, ip, mule, round(float(rng.uniform(2000, 9500)), 2))

    if variant == "classic":
        ev.append(make_event("PASSWORD_RESET", t, dev, ip))
        t += rng.uniform(0.05, 0.5)
        ev.append(make_event("LOGIN", t, dev, ip))
        if rng.random() < 0.5:
            t += rng.uniform(0.05, 0.5)
            ev.append(make_event("PROFILE_CHANGE", t, dev, ip))
        t += rng.uniform(0.1, 1.0)
        ev.append(make_event("PAYEE_ADDED", t, dev, ip, mule))
        t += rng.uniform(0.05, 0.8)
        ev.append(big_transfer(t))
        if rng.random() < 0.4:
            t += rng.uniform(0.05, 0.5)
            ev.append(make_event("TRANSFER", t, dev, ip, mule, round(float(rng.uniform(500, 3000)), 2)))

    elif variant == "nocreds":
        for _ in range(int(rng.integers(2, 5))):
            ev.append(make_event("LOGIN", t, dev, ip))
            t += rng.uniform(0.02, 0.3)
        t += rng.uniform(0.1, 1.0)
        ev.append(make_event("PAYEE_ADDED", t, dev, ip, mule))
        t += rng.uniform(0.05, 0.8)
        ev.append(big_transfer(t))

    elif variant == "slowburn":
        ev.append(make_event("PASSWORD_RESET", t, dev, ip))
        t += rng.uniform(2, 10)
        ev.append(make_event("LOGIN", t, dev, ip))  # recon
        t += rng.uniform(24, 72)
        ev.append(make_event("LOGIN", t, dev, ip))
        t += rng.uniform(0.1, 0.8)
        ev.append(make_event("PAYEE_ADDED", t, dev, ip, mule))
        t += rng.uniform(0.05, 0.8)
        ev.append(big_transfer(t))
        if rng.random() < 0.4:
            t += rng.uniform(0.05, 0.5)
            ev.append(make_event("TRANSFER", t, dev, ip, mule, round(float(rng.uniform(500, 3000)), 2)))

    return ev


def attack_span(variant):
    return {"classic": 3.0, "nocreds": 4.0, "slowburn": 85.0}[variant]


# Confirmed takeovers: finished earlier in the window, account frozen afterwards
for idx, variant in zip(confirmed_ids, CONFIRMED_MIX):
    acc = accounts[idx]
    t0 = float(rng.uniform(24, NOW - attack_span(variant) - 30))
    atk = attack_events(variant, t0)
    acc["events"] += atk
    acc["observationTime"] = round(max(e["t"] for e in atk) + 0.5, 2)
    acc["status"] = "confirmed_takeover"
    acc["scenario"] = SCENARIO_NAMES[variant]

# Live takeovers: happening right now. Half are caught before the cash-out.
live_in_progress = set(rng.choice(live_ids, size=N_LIVE // 2, replace=False).tolist())
for idx, variant in zip(live_ids, LIVE_MIX):
    acc = accounts[idx]
    # shift the attack so its last event lands within ~12h of "now"
    atk = attack_events(variant, 0.0)
    shift = NOW - float(rng.uniform(0.5, 12)) - max(e["t"] for e in atk)
    for e in atk:
        e["t"] += shift
    if idx in live_in_progress:
        # drop the cash-out so the account is mid-attack at observation time
        while atk and atk[-1]["eventType"] == "TRANSFER":
            atk.pop()
    acc["events"] += [e for e in atk if e["t"] < NOW]
    acc["scenario"] = SCENARIO_NAMES[variant]


# ---------------------------------------------------------------------------
# Decoys: legitimate customers who look a little like an attack
# ---------------------------------------------------------------------------
def recent_or_any(lo=24.0, hi=NOW - 1.0):
    """Half of decoys fire in the last 48h so short lookbacks see them too."""
    if rng.random() < 0.5:
        return float(rng.uniform(NOW - 48, hi))
    return float(rng.uniform(lo, hi))


for idx in new_phone_ids:
    acc = accounts[idx]
    acc["scenario"] = "new_phone"
    t = recent_or_any()
    new_dev = devices.new()
    ip = acc["home_ip"] if rng.random() < 0.7 else mobile_ips[int(rng.integers(0, N_MOBILE_IPS))]
    acc["events"].append(make_event("PASSWORD_RESET", t, new_dev, ip))
    t += rng.uniform(0.05, 0.3)
    acc["events"].append(make_event("LOGIN", t, new_dev, ip))
    for _ in range(int(rng.integers(0, 4))):
        t += rng.uniform(1, 30)
        if t < NOW:
            acc["events"].append(make_event("LOGIN", t, new_dev, ip))
    if rng.random() < 0.4:
        t += rng.uniform(0.1, 6)
        if t < NOW:
            acc["events"].append(make_event(
                "TRANSFER", t, new_dev, ip, int(rng.choice(acc["payees"])), lognormal_amount(80)))

for idx in big_transfer_ids:
    acc = accounts[idx]
    acc["scenario"] = "big_transfer"
    t = recent_or_any()
    dev, ip = acc["primary"], acc["home_ip"]
    if rng.random() < 0.3:
        acc["events"].append(make_event("LOGIN", t - rng.uniform(0.02, 0.2), dev, ip))
    acc["events"].append(make_event(
        "TRANSFER", t, dev, ip, int(rng.choice(acc["payees"])), round(float(rng.uniform(2000, 9000)), 2)))

for idx in new_payee_ids:
    acc = accounts[idx]
    acc["scenario"] = "new_payee"
    t = recent_or_any(hi=NOW - 8)
    dev, ip = acc["primary"], acc["home_ip"]
    fresh = int(rng.choice([p for p in shared_payees if p not in acc["payees"]]))
    acc["events"].append(make_event("PAYEE_ADDED", t, dev, ip, fresh))
    t += rng.uniform(0.1, 6)
    acc["events"].append(make_event(
        "TRANSFER", t, dev, ip, fresh, round(float(rng.uniform(500, 3500)), 2)))


# ---------------------------------------------------------------------------
# Everyone's ordinary background activity
# ---------------------------------------------------------------------------
for acc in accounts:
    t_end = acc["observationTime"]

    login_rate = 0.15 + rng.gamma(2.0, 0.22)  # ~0.6 per day on average
    for t in normal_times(login_rate, t_end):
        dev, ip = account_ctx(acc)
        acc["events"].append(make_event("LOGIN", t, dev, ip))

    transfer_rate = rng.gamma(2.0, 0.10)  # ~0.2 per day
    for t in normal_times(transfer_rate, t_end):
        dev, ip = account_ctx(acc)
        acc["events"].append(make_event(
            "TRANSFER", t, dev, ip, int(rng.choice(acc["payees"])), lognormal_amount(120)))

    # legitimately adding a payee, usually paying them soon after
    for _ in range(rng.poisson(0.25)):
        t = float(rng.uniform(0, t_end))
        dev, ip = account_ctx(acc)
        fresh = int(rng.choice(shared_payees, p=payee_weights))
        acc["events"].append(make_event("PAYEE_ADDED", t, dev, ip, fresh))
        if rng.random() < 0.5:
            acc["events"].append(make_event(
                "TRANSFER", t + rng.uniform(0.1, 24), dev, ip, fresh, lognormal_amount(300)))

    # legitimate password reset, followed by a normal login on the same device
    for _ in range(rng.poisson(0.12)):
        t = float(rng.uniform(0, t_end))
        dev, ip = acc["primary"], acc["home_ip"]
        acc["events"].append(make_event("PASSWORD_RESET", t, dev, ip))
        acc["events"].append(make_event("LOGIN", t + rng.uniform(0.05, 0.3), dev, ip))

    for _ in range(rng.poisson(0.06)):
        t = float(rng.uniform(0, t_end))
        dev, ip = account_ctx(acc)
        acc["events"].append(make_event("PROFILE_CHANGE", t, dev, ip))

    # a frozen account has nothing after observationTime; live ones nothing at/after NOW
    acc["events"] = sorted(
        (e for e in acc["events"] if e["t"] < t_end), key=lambda e: e["t"]
    )


# ---------------------------------------------------------------------------
# Real ids (shuffled so ordering never leaks who is an attacker)
# ---------------------------------------------------------------------------
dev_perm = rng.permutation(devices.n)
pay_perm = rng.permutation(payees.n)
ip_ints = rng.choice(np.arange(20 << 24, 200 << 24), size=ips.n, replace=False)


def device_id(i):
    return f"D{dev_perm[i] + 1:05d}"


def payee_id(i):
    return f"PAY{pay_perm[i] + 1:04d}"


def ip_addr(i):
    v = int(ip_ints[i])
    return f"{v >> 24 & 255}.{v >> 16 & 255}.{v >> 8 & 255}.{v & 255}"


# ---------------------------------------------------------------------------
# Write CSVs
# ---------------------------------------------------------------------------
event_rows = []
eid = 0
amount_cap = np.log1p(10000)
for acc in accounts:
    for e in acc["events"]:
        hour = e["t"] % 24
        event_rows.append({
            "eventId": f"E{eid:06d}",
            "accountId": acc["accountId"],
            "eventType": e["eventType"],
            "eventTypeCode": EVENT_TYPES[e["eventType"]],
            "timestamp": round(e["t"], 2),
            "amount": round(e["amount"], 2),
            "amountScaled": round(min(1.0, np.log1p(e["amount"]) / amount_cap), 4),
            "hourSin": round(float(np.sin(2 * np.pi * hour / 24)), 4),
            "hourCos": round(float(np.cos(2 * np.pi * hour / 24)), 4),
            "deviceId": device_id(e["device"]),
            "ipAddress": ip_addr(e["ip"]),
            "payeeId": payee_id(e["payee"]) if e["payee"] is not None else "",
        })
        eid += 1
events_df = pd.DataFrame(event_rows)

accounts_df = pd.DataFrame([{
    "accountId": a["accountId"],
    "tenureDays": a["tenureDays"],
    "segment": a["segment"],
    "observationTime": a["observationTime"],
    "status": a["status"],
    # held-out ground truth, for scoring the demo. Do NOT use as a model input.
    "isTakeover": int(a["scenario"].startswith("takeover")),
    "scenario": a["scenario"],
} for a in accounts])

device_types = rng.choice(["ios", "android", "windows", "macos"], size=devices.n, p=[0.35, 0.35, 0.20, 0.10])
devices_df = pd.DataFrame({
    "deviceId": [device_id(i) for i in range(devices.n)],
    "deviceType": device_types,
}).sort_values("deviceId")

ips_df = pd.DataFrame({"ipAddress": [ip_addr(i) for i in range(ips.n)]}).sort_values("ipAddress")
payees_df = pd.DataFrame({"payeeId": [payee_id(i) for i in range(payees.n)]}).sort_values("payeeId")

# drop context nodes that no event touches, so the graph has no orphans
devices_df = devices_df[devices_df["deviceId"].isin(events_df["deviceId"])]
ips_df = ips_df[ips_df["ipAddress"].isin(events_df["ipAddress"])]
payees_df = payees_df[payees_df["payeeId"].isin(events_df["payeeId"])]

accounts_df.to_csv(OUT / "accounts.csv", index=False)
devices_df.to_csv(OUT / "devices.csv", index=False)
ips_df.to_csv(OUT / "ip_addresses.csv", index=False)
payees_df.to_csv(OUT / "payees.csv", index=False)
events_df.to_csv(OUT / "events.csv", index=False)

print(f"accounts:     {len(accounts_df):>6}")
print(f"devices:      {len(devices_df):>6}")
print(f"ip addresses: {len(ips_df):>6}")
print(f"payees:       {len(payees_df):>6}")
print(f"events:       {len(events_df):>6}")
print()
print(accounts_df["scenario"].value_counts().to_string())
print()
print(events_df["eventType"].value_counts().to_string())
