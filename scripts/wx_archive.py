#!/usr/bin/env python3
"""
Rolling archive of hourly readings from your Weather Underground station, for the duck log.

Runs in the GitHub Action right after fetch_wu.py. Uses the same WU_API_KEY secret, which is never
written to the site or printed (it is only ever sent to api.weather.com).

WU only returns the last 7 days of hourly history, so each run downloads the archive already published
on the live site, merges the newest 7 days into it, keeps the last DAYS days, and writes it back out.

Writes <out>/wx_hourly.json:
  {station, lat, lon, updated, cols:[...], rows:[[epoch, ...], ...]}   (rows sorted oldest -> newest)
"""
import argparse, json, os, pathlib, sys, time, urllib.error, urllib.parse, urllib.request

STATION = os.environ.get("WU_STATION", "KTNALAMO24").strip() or "KTNALAMO24"
LIVE = os.environ.get("WX_ARCHIVE_URL", "https://crockett-prog.github.io/Weather/data/pws/wx_hourly.json")
DAYS = 400
COLS = ["epoch", "local", "temp_avg", "temp_hi", "temp_lo", "wind_avg", "gust_hi", "dir_avg",
        "hum_avg", "dew_avg", "pres_max", "pres_min", "precip_total"]

def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)

def fetch_json(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "weather-dashboard (github actions)",
                                               "Accept-Encoding": "identity", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        if r.status == 204:
            return {}
        return json.loads(r.read().decode("utf-8"))

def row(o):
    i = o.get("imperial") or {}
    return [o.get("epoch"), (o.get("obsTimeLocal") or "")[:16], i.get("tempAvg"), i.get("tempHigh"), i.get("tempLow"),
            i.get("windspeedAvg"), i.get("windgustHigh"), o.get("winddirAvg"), o.get("humidityAvg"), i.get("dewptAvg"),
            i.get("pressureMax"), i.get("pressureMin"), i.get("precipTotal")]

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="_site/data/pws")
    ap.add_argument("--cache", default=".mapcache")
    args = ap.parse_args(argv)
    out = pathlib.Path(args.out); out.mkdir(parents=True, exist_ok=True)
    cache = pathlib.Path(args.cache); cache.mkdir(parents=True, exist_ok=True)

    # two copies of the archive: the live site and the Actions cache. Merge both so one bad run can't wipe it.
    old, meta = {}, {}
    for name, load in (("site", lambda: fetch_json(LIVE + f"?t={int(time.time())}")),
                       ("cache", lambda: json.loads((cache / "wx_hourly.json").read_text()))):
        try:
            prev = load()
            if prev.get("cols") == COLS:
                for r in prev.get("rows", []):
                    if r and r[0]:
                        old[r[0]] = r
                meta = meta or prev
            log(f"archive: {name} copy loaded")
        except Exception as e:
            log(f"archive: no {name} copy ({type(e).__name__})")
    log(f"archive: {len(old)} hours on hand")

    key = os.environ.get("WU_API_KEY", "").strip()
    lat = lon = None
    if key:
        q = urllib.parse.urlencode({"stationId": STATION, "format": "json", "units": "e", "apiKey": key,
                                    "numericPrecision": "decimal"})
        try:
            obs = fetch_json(f"https://api.weather.com/v2/pws/observations/hourly/7day?{q}").get("observations") or []
            for o in obs:
                if o.get("epoch"):
                    old[o["epoch"]] = row(o)
                    lat, lon = o.get("lat", lat), o.get("lon", lon)
            log(f"archive: merged {len(obs)} hours from {STATION}")
        except urllib.error.HTTPError as e:
            log(f"archive: HTTP {e.code} from Weather Underground")
        except Exception as e:
            log(f"archive: WU failed ({type(e).__name__})")   # never print the URL: it contains the key
    else:
        log("archive: WU_API_KEY secret not set; republishing the old archive only")

    cutoff = time.time() - DAYS * 86400
    rows = sorted((r for e, r in old.items() if e >= cutoff), key=lambda r: r[0])
    data = {"station": STATION, "lat": lat, "lon": lon,
            "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "cols": COLS, "rows": rows}
    if lat is None:
        data["lat"], data["lon"] = meta.get("lat"), meta.get("lon")
    blob = json.dumps(data, separators=(",", ":"))
    (out / "wx_hourly.json").write_text(blob)
    (cache / "wx_hourly.json").write_text(blob)
    log(f"archive: wrote {len(rows)} hours ({rows[0][1] if rows else '-'} to {rows[-1][1] if rows else '-'})")
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:   # the archive must never break the site build
        log(f"archive: unexpected error ({type(e).__name__}); skipped")
        sys.exit(0)
