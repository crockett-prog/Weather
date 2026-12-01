#!/usr/bin/env python3
"""
Pull your Weather Underground station (KTNALAMO24) for the Alamo page: current conditions + 48 h of rain.

Runs in the GitHub Action. The API key comes from the repo secret WU_API_KEY and is never written to the
site or printed to the log (it is only ever sent to api.weather.com).

Writes <out>/wu.json in the same shape the page already reads for the station:
  {station, name, updated, online, hours:[48 inches, index 0 = latest hour], total24, total48, today, rate,
   reported_hours, current:{temp_f, humidity, wind_mph, gust_mph, wind_dir_deg, pressure_inhg, uv,
   dewpoint_f, feels_f, solar, time}, readings:{...raw imperial values...}}
"""
import argparse, json, os, pathlib, sys, time, urllib.error, urllib.parse, urllib.request

STATION = os.environ.get("WU_STATION", "KTNALAMO24").strip() or "KTNALAMO24"
API = "https://api.weather.com/v2/pws/observations/{kind}"

def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)

def get(kind, key):
    q = urllib.parse.urlencode({"stationId": STATION, "format": "json", "units": "e", "apiKey": key, "numericPrecision": "decimal"})
    req = urllib.request.Request(f"{API.format(kind=kind)}?{q}", headers={"User-Agent": "weather-dashboard (github actions)", "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=30) as r:
        if r.status == 204:          # station has no data for this window
            return {"observations": []}
        return json.loads(r.read().decode("utf-8"))

def hourly_rain(obs, now_epoch):
    """precipTotal is the station's running total for its local day (resets at midnight).
    Turn it into rain per hour, in slots counted back from now (0 = the latest hour)."""
    obs = sorted((o for o in obs if o.get("epoch")), key=lambda o: o["epoch"])
    slots = [None] * 48
    prev_total, prev_day = None, None
    for o in obs:
        total = (o.get("imperial") or {}).get("precipTotal")
        day = (o.get("obsTimeLocal") or "")[:10]
        if total is None:
            continue
        if prev_total is None:
            inc = None                               # first point: no baseline yet
        elif day != prev_day or total < prev_total - 1e-6:
            inc = total                              # new local day: counter restarted at midnight
        else:
            inc = total - prev_total
        prev_total, prev_day = total, day
        slot = int((now_epoch - o["epoch"]) // 3600)
        if 0 <= slot < 48 and inc is not None:
            slots[slot] = round(max(0.0, (slots[slot] or 0) + inc), 3)
    return slots

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="_site/data/pws")
    args = ap.parse_args(argv)
    key = os.environ.get("WU_API_KEY", "").strip()
    if not key:
        log("WU_API_KEY secret not set; skipping Weather Underground")
        return 0
    out = pathlib.Path(args.out); out.mkdir(parents=True, exist_ok=True)
    now = time.time()
    try:
        cur_obs = (get("current", key).get("observations") or [{}])[0]
        hist = get("hourly/7day", key).get("observations") or []
    except urllib.error.HTTPError as e:
        log(f"{STATION}: HTTP {e.code} from Weather Underground" + (" (key rejected or expired)" if e.code in (401, 403) else ""))
        return 0
    except Exception as e:
        log(f"{STATION}: failed ({type(e).__name__})")   # never print the URL: it contains the key
        return 0

    imp = cur_obs.get("imperial") or {}
    obs_epoch = cur_obs.get("epoch") or 0
    def f(v):
        return None if v is None else float(v)
    current = {
        "temp_f": f(imp.get("temp")),
        "humidity": f(cur_obs.get("humidity")),
        "wind_mph": f(imp.get("windSpeed")),
        "gust_mph": f(imp.get("windGust")),
        "wind_dir_deg": f(cur_obs.get("winddir")),
        "pressure_inhg": f(imp.get("pressure")),     # WU reports sea-level pressure, like NWS
        "uv": f(cur_obs.get("uv")),
        "dewpoint_f": f(imp.get("dewpt")),
        "feels_f": f(imp.get("heatIndex") if (imp.get("temp") or 0) >= 70 else imp.get("windChill")),
        "solar": f(cur_obs.get("solarRadiation")),
        "time": cur_obs.get("obsTimeUtc"),
    }
    current = {k: v for k, v in current.items() if v is not None}

    hours = hourly_rain(hist, now)
    reported = sum(v is not None for v in hours)
    # the newest hour may not be in the hourly history yet; today's running total covers it
    data = {
        "station": STATION, "source": "wu",
        "name": f"{STATION}" + (f", {cur_obs.get('neighborhood')}" if cur_obs.get("neighborhood") else ""),
        "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "online": bool(obs_epoch) and (now - obs_epoch) < 3 * 3600,
        "hours": hours if reported >= 24 else None,
        "total24": round(sum(v or 0 for v in hours[:24]), 2),
        "total48": round(sum(v or 0 for v in hours), 2),
        "today": f(imp.get("precipTotal")), "rate": f(imp.get("precipRate")),
        "reported_hours": reported, "current": current,
        "readings": {"imperial": imp, "humidity": cur_obs.get("humidity"), "winddir": cur_obs.get("winddir"),
                     "uv": cur_obs.get("uv"), "solarRadiation": cur_obs.get("solarRadiation"),
                     "qcStatus": cur_obs.get("qcStatus")},
    }
    (out / "wu.json").write_text(json.dumps(data, separators=(",", ":")))
    log(f"{STATION}: {current.get('temp_f')} F, {current.get('humidity')}% RH, wind {current.get('wind_mph')} mph, "
        f"pressure {current.get('pressure_inhg')} in, rain today {data['today']} in, "
        f"48 h {data['total48']} in ({reported} of 48 hours reported), last obs {current.get('time')}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
