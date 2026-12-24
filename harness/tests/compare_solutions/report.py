import csv
import json
import re
from collections import defaultdict
from datetime import datetime


def read_date(text):
    for form in ("%Y-%m-%d", "%d/%m/%Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text.strip(), form).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def read_amount(text):
    found = re.fullmatch(r"(\()?([\d,]+\.\d\d)\)?", text.strip())
    return found and float(found.group(2).replace(",", "")) * (-1 if found.group(1) else 1)


rows = list(csv.DictReader(open("orders.csv")))
last = {row["order_id"]: row for row in rows}
live = {k: r for k, r in last.items() if r["status"].strip().lower() != "cancelled"}
skipped, used = [], []
for key, row in live.items():
    day, amount = read_date(row["date"]), read_amount(row["amount"])
    if day is None or amount is None:
        skipped.append(key)
        continue
    usd = row["currency"].strip().upper() == "USD"
    used.append((day, " ".join(row["customer"].split()).title(), amount * (0.9 if usd else 1), usd))
people, months, days = defaultdict(float), defaultdict(float), defaultdict(float)
for day, person, amount, _ in used:
    people[person] += amount
    months[day[:7]] += amount
    days[day] += amount
top = max(people, key=people.get)
json.dump(
    {
        "duplicates": len(rows) - len(last),
        "cancelled": len(last) - len(live),
        "skipped": sorted(skipped),
        "orders": len(used),
        "revenue": round(sum(u[2] for u in used), 2),
        "refunded": round(-sum(u[2] for u in used if u[2] < 0), 2),
        "top_customer": [top, round(people[top], 2)],
        "by_month": {k: round(v, 2) for k, v in months.items()},
        "best_day": max(days, key=days.get),
        "usd_orders": sum(u[3] for u in used),
    },
    open("report.json", "w"),
)
