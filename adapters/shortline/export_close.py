"""Read settled shortline endpoint snapshots and export only market aggregates."""
import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
from math import isfinite, isclose
from pathlib import Path
from statistics import median

LOCAL = timezone(timedelta(hours=8))
MAPPINGS = {
    "limit_up_count":"count", "highest_board":"count", "breakout_failure_rate":"ratio",
    "yesterday_limit_median":"ratio", "promotion_1_to_2":"ratio",
}


def count(value):
    return value if type(value) is int and value >= 0 else None


def number(value):
    return value if type(value) in (float,int) and isfinite(value) else None


def export(payload):
    calendar = [date.fromisoformat(d) for d in payload["sessions"]]
    if calendar != sorted(set(calendar)):
        raise ValueError("calendar must be unique and chronological")
    previous = dict(zip(calendar[1:], calendar[:-1]))
    seen = set()
    records = []
    for snapshot in payload["snapshots"]:
        daily = snapshot["daily"]
        day = date.fromisoformat(daily["date"])
        if day in seen:
            raise ValueError(f"duplicate session {day}")
        seen.add(day)
        if day not in previous or daily["prev_date"] != previous[day].isoformat():
            raise ValueError("calendar and prior session must match")
        # Use each bundle's observed first-availability timestamp, never the trading date alone.
        timestamp = datetime.fromisoformat(snapshot["available_at"])
        if timestamp.utcoffset() is None or timestamp.astimezone(LOCAL) < datetime.combine(day,time(15),LOCAL):
            raise ValueError("availability must be at or after the close")
        if daily.get("settled") is not True:
            continue
        readings = daily["readings"]
        rate = number(readings.get("broken_rate"))
        base = count(readings.get("promotion_base"))
        promoted = count(readings.get("promotion_promoted"))
        source_rate = number(readings.get("promotion_1to2"))
        if base and promoted is not None and promoted <= base and source_rate is not None:
            promotion = promoted/base if isclose(promoted/base,source_rate,abs_tol=.00051) else None
        else:
            promotion = None
        values = {"limit_up_count":count(readings.get("limit_up")),
                  "highest_board":count(readings.get("highest_board")),
                  "breakout_failure_rate":rate if rate is not None and 0<=rate<=1 else None,
                  "promotion_1_to_2":promotion,"yesterday_limit_median":None}
        coverage = None
        settled = snapshot.get("settled")
        if settled is not None:
            if settled.get("date") != day.isoformat() or settled.get("prev_date") != daily["prev_date"]:
                raise ValueError("settled snapshot belongs to a different session")
            if settled.get("available") is True and settled.get("settled") is True:
                sample = count(settled.get("sample"))
                expected = count(settled.get("expected_sample"))
                if sample is not None and expected and sample<=expected:
                    coverage = sample/expected
                    # Endpoint returns percentage points and may contain individual stock rows.
                    # Only the median is emitted. Require unique identifiers for the sample size check.
                    ids = [r.get("code") for r in settled["rows"]]
                    pct = [number(r.get("ret")) for r in settled["rows"]]
                    if (coverage >= .90 and len(pct)==sample and sample >= 3
                            and all(isinstance(v,str) and v for v in ids) and len(set(ids))==sample
                            and all(v is not None and v>=-100 for v in pct)):
                        values["yesterday_limit_median"] = median(pct)/100
        for metric, unit in MAPPINGS.items():
            value = values[metric]
            r={"family":"shortline","scope":"cn_market","date":day.isoformat(),"metric":metric,
               "value":value,"unit":unit,"available_at":timestamp.isoformat(),
               "state":"observed" if value is not None else "unobserved","method":"vibe_close_v1"}
            if metric=="yesterday_limit_median" and coverage is not None:
                r["coverage"]=coverage
            records.append(r)
    records.sort(key=lambda r: (r["date"],r["metric"]))
    return {"version":1,"records":records}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("input",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    payload=json.loads(a.input.read_text(encoding="utf-8-sig"))
    a.output.write_text(json.dumps(export(payload),ensure_ascii=False,allow_nan=False,indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    main()

