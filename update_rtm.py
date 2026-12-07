"""Daily hourly ERCOT SCED LMP history for DC_L and DC_R (USD/MWh)."""
import argparse
import csv
import logging
import math
import os
import sys
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

NODES = ("DC_L", "DC_R")
COLUMNS = ("Fecha", "Hora", *NODES)
CENTRAL = ZoneInfo("America/Chicago")
OUTPUT = Path(__file__).resolve().parent / "RTM_Historico.csv"
AUTH_URL = ("https://ercotb2c.b2clogin.com/ercotb2c.onmicrosoft.com/"
            "B2C_1_PUBAPI-ROPC-FLOW/oauth2/v2.0/token")
CLIENT_ID = "fec253ea-0d06-4272-a5e6-b478baeecd70"
API_URL = "https://api.ercot.com/api/public-reports/np6-788-cd/lmp_node_zone_hub"


def connect():
    """Authenticate without exposing credentials in URLs or logs."""
    keys = ("ERCOT_USERNAME", "ERCOT_PASSWORD", "ERCOT_SUBSCRIPTION_KEY")
    missing = [key for key in keys if not os.getenv(key)]
    if missing:
        raise ValueError("Missing environment variables: " + ", ".join(missing))
    session = requests.Session()
    retry = Retry(total=4, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=frozenset({"GET"}), respect_retry_after_header=True)
    session.mount("https://", HTTPAdapter(max_retries=retry))
    response = session.post(AUTH_URL, data={
        "username": os.environ[keys[0]], "password": os.environ[keys[1]],
        "grant_type": "password", "scope": f"openid {CLIENT_ID} offline_access",
        "client_id": CLIENT_ID, "response_type": "id_token",
    }, timeout=60)
    response.raise_for_status()
    token = response.json().get("access_token") or response.json().get("id_token")
    if not token:
        raise ValueError("ERCOT authentication did not return a token")
    session.headers.update({"Authorization": f"Bearer {token}",
                            "Ocp-Apim-Subscription-Key": os.environ[keys[2]]})
    return session


def normalize(name):
    return "".join(c.lower() for c in name if c.isalnum())


def decode(payload):
    """Use field names, not column positions; tolerate naming variations."""
    fields = [normalize(field["name"]) for field in payload["fields"]]
    def index(*names):
        for name in names:
            if name in fields:
                return fields.index(name)
        raise ValueError(f"Unexpected API fields: {fields}; expected one of {names}")
    ts = index("scedtimestamp")
    flag = index("repeatedhourflag", "repeathourflag", "dstflag")
    node = index("settlementpoint", "settlementpointname")
    price = index("lmp", "settlementpointprice")
    for row in payload["data"]:
        if len(row) != len(fields):
            raise ValueError("ERCOT row does not match field definitions")
        stamp = datetime.fromisoformat(str(row[ts]).replace("Z", "+00:00"))
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone(CENTRAL).replace(tzinfo=None)
        value = float(row[price])
        if not math.isfinite(value):
            raise ValueError("Non-finite LMP returned by ERCOT")
        repeated = str(row[flag]).strip().lower()
        if repeated in {"true", "y", "1", "yes"}:
            repeated = True
        elif repeated in {"false", "n", "0", "no"}:
            repeated = False
        else:
            raise ValueError("Unknown repeated-hour flag")
        yield stamp, repeated, str(row[node]).strip(), value


def download_day(session, day, node):
    params = {"SCEDTimestampFrom": f"{day}T00:00:00",
              "SCEDTimestampTo": f"{day + timedelta(days=1)}T00:00:00",
              "settlementPoint": node, "page": 1, "size": 1000}
    records = {}
    while True:
        response = session.get(API_URL, params=params, timeout=60)
        response.raise_for_status()
        payload = response.json()
        for stamp, repeated, point, price in decode(payload):
            if point != node:
                raise ValueError(f"Unexpected settlement point: {point}")
            if stamp.date() != day:  # exclude next midnight if API is inclusive
                continue
            key = (stamp, repeated)
            if key in records and records[key] != price:
                raise ValueError(f"Conflicting SCED records for {day} {node}")
            records[key] = price
        meta = payload["_meta"]
        if int(meta["currentPage"]) != params["page"]:
            raise ValueError("Unexpected ERCOT pagination")
        if params["page"] >= int(meta["totalPages"]):
            break
        params["page"] += 1
    if not records:
        raise ValueError(f"No data for {day} {node}")
    return records


def expected_hours(day):
    """Local HE labels, including the 23-hour spring day; fall HE is combined."""
    start = datetime.combine(day, time.min, CENTRAL).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time.min, CENTRAL).astimezone(timezone.utc)
    hours = set()
    while start < end:
        hours.add(start.astimezone(CENTRAL).hour + 1)
        start += timedelta(hours=1)
    return hours


def hourly_prices(records, day, node):
    groups = defaultdict(list)
    for (stamp, _repeated), price in records.items():
        groups[stamp.hour + 1].append(price)
    if set(groups) != expected_hours(day):
        raise ValueError(f"Incomplete hourly coverage for {day} {node}: "
                         f"missing HE {sorted(expected_hours(day) - set(groups))}")
    for hour, values in sorted(groups.items()):
        if len(values) < 10:
            logging.warning("%s %s HE%02d has only %d SCED observations",
                            day, node, hour, len(values))
    return {hour: mean(values) for hour, values in groups.items()}


def fetch_day(session, day):
    prices = {node: hourly_prices(download_day(session, day, node), day, node)
              for node in NODES}
    return {(day.isoformat(), hour): tuple(prices[node][hour] for node in NODES)
            for hour in sorted(expected_hours(day))}


def read_history(path):
    history = {}
    if not path.exists():
        return history
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"CSV must have columns {COLUMNS}")
        for row in reader:
            day = date.fromisoformat(row["Fecha"])
            hour = int(row["Hora"])
            key = (day.isoformat(), hour)
            values = tuple(float(row[node]) for node in NODES)
            if not 1 <= hour <= 24 or not all(map(math.isfinite, values)) or key in history:
                raise ValueError(f"Invalid or duplicate historic row: {key}")
            history[key] = values
    return history


def save_history(path, history):
    """Atomic replacement only after every requested date has been validated."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(COLUMNS)
        for (day, hour), values in sorted(history.items()):
            writer.writerow([day, hour, *(f"{v:.2f}" for v in values)])
    tmp.replace(path)


def update(start, end, path):
    history = read_history(path)
    with connect() as session:
        day = start
        while day <= end:
            daily = fetch_day(session, day)
            # Replace the entire day, including any previously incorrect HE labels.
            history = {k: v for k, v in history.items() if k[0] != day.isoformat()}
            history.update(daily)
            logging.info("%s: %d hourly rows downloaded", day, len(daily))
            day += timedelta(days=1)
    save_history(path, history)
    logging.info("%s: %d total hourly rows", path.name, len(history))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=7, help="Refresh last N completed Texas days")
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    yesterday = datetime.now(CENTRAL).date() - timedelta(days=1)
    end = args.end or yesterday
    start = args.start or end - timedelta(days=args.days - 1)
    if not 1 <= args.days <= 28 or not 0 <= (end - start).days < 28 or end > yesterday:
        parser.error("Use a range of 1–28 completed days")
    update(start, end, args.output)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        main()
    except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
        # Avoid leaking request URLs, bodies, headers, or credentials to CI logs.
        if isinstance(exc, requests.RequestException):
            status = exc.response.status_code if exc.response is not None else "network error"
            logging.error("ERCOT request failed: %s", status)
        else:
            logging.error("Update failed: %s", exc)
        sys.exit(1)
