// Cloudflare Worker: live Weather Underground KTNALAMO24 for the Alamo page.
// Returns the same JSON shape as data/pws/wu.json (scripts/fetch_wu.py), but live instead of
// whenever GitHub gets around to running the Action.
//
// Setup: Workers & Pages -> Create -> Worker -> paste this -> Deploy.
//        Settings -> Variables and Secrets -> add Secret  WU_API_KEY = <your key>.
//        Optional plain variable WU_STATION (default KTNALAMO24).
// The key stays in Cloudflare; the page never sees it. Responses are cached 5 minutes,
// so WU gets at most ~600 calls/day no matter how often the page is opened (WU limit: 1500/day).

const CACHE_SECONDS = 300;

export default {
  async fetch(request, env, ctx) {
    const cors = {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET, OPTIONS",
      "Content-Type": "application/json",
      "Cache-Control": `public, max-age=${CACHE_SECONDS}`,
    };
    if (request.method === "OPTIONS") return new Response(null, { headers: cors });

    const cache = caches.default;
    const cacheKey = new Request("https://wu-cache.internal/ktnalamo", { method: "GET" });
    const hit = await cache.match(cacheKey);
    if (hit) return hit;

    const key = (env.WU_API_KEY || "").trim();
    const station = (env.WU_STATION || "KTNALAMO24").trim();
    if (!key) return new Response(JSON.stringify({ error: "WU_API_KEY not set" }), { status: 500, headers: cors });

    let data;
    try {
      data = await build(station, key);
    } catch (e) {
      return new Response(JSON.stringify({ error: String(e.message || e) }), { status: 502, headers: cors });
    }
    const resp = new Response(JSON.stringify(data), { headers: cors });
    ctx.waitUntil(cache.put(cacheKey, resp.clone()));
    return resp;
  },
};

async function wu(kind, station, key) {
  const q = new URLSearchParams({ stationId: station, format: "json", units: "e", apiKey: key, numericPrecision: "decimal" });
  const r = await fetch(`https://api.weather.com/v2/pws/observations/${kind}?${q}`, { headers: { "User-Agent": "weather-dashboard (cf worker)" } });
  if (r.status === 204) return { observations: [] };
  if (!r.ok) throw new Error(`WU HTTP ${r.status}`);   // never echo the URL: it holds the key
  return r.json();
}

// precipTotal is the station's running total for its local day (resets at midnight).
// Turn it into rain per hour, slots counted back from now (0 = latest hour). Same logic as fetch_wu.py.
function hourlyRain(obs, nowEpoch) {
  obs = obs.filter(o => o.epoch).sort((a, b) => a.epoch - b.epoch);
  const slots = new Array(48).fill(null);
  let prevTotal = null, prevDay = null;
  for (const o of obs) {
    const total = (o.imperial || {}).precipTotal;
    const day = (o.obsTimeLocal || "").slice(0, 10);
    if (total == null) continue;
    let inc;
    if (prevTotal == null) inc = null;
    else if (day !== prevDay || total < prevTotal - 1e-6) inc = total;
    else inc = total - prevTotal;
    prevTotal = total; prevDay = day;
    const slot = Math.floor((nowEpoch - o.epoch) / 3600);
    if (slot >= 0 && slot < 48 && inc != null) slots[slot] = Math.round(Math.max(0, (slots[slot] || 0) + inc) * 1000) / 1000;
  }
  return slots;
}

async function build(station, key) {
  const now = Date.now() / 1000;
  const [cur, hist] = await Promise.all([wu("current", station, key), wu("hourly/7day", station, key)]);
  const c = (cur.observations || [{}])[0] || {};
  const imp = c.imperial || {};
  const f = v => (v == null ? null : Number(v));
  const current = {
    temp_f: f(imp.temp), humidity: f(c.humidity), wind_mph: f(imp.windSpeed), gust_mph: f(imp.windGust),
    wind_dir_deg: f(c.winddir), pressure_inhg: f(imp.pressure), uv: f(c.uv), dewpoint_f: f(imp.dewpt),
    feels_f: f((imp.temp || 0) >= 70 ? imp.heatIndex : imp.windChill), solar: f(c.solarRadiation), time: c.obsTimeUtc,
  };
  for (const k of Object.keys(current)) if (current[k] == null) delete current[k];
  const hours = hourlyRain(hist.observations || [], now);
  const reported = hours.filter(v => v != null).length;
  const sum = a => Math.round(a.reduce((x, v) => x + (v || 0), 0) * 100) / 100;
  return {
    station, source: "wu-live",
    name: station + (c.neighborhood ? `, ${c.neighborhood}` : ""),
    updated: new Date(now * 1000).toISOString().replace(/\.\d+Z$/, "Z"),
    online: !!c.epoch && now - c.epoch < 3 * 3600,
    hours: reported >= 24 ? hours : null,
    total24: sum(hours.slice(0, 24)), total48: sum(hours),
    today: f(imp.precipTotal), rate: f(imp.precipRate),
    reported_hours: reported, current,
  };
}
