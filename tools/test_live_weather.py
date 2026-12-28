"""اختبار تكامل الطقس مع خدمة Open-Meteo الحية (يحتاج اتصالاً بالإنترنت).

الاستخدام:  python tools/test_live_weather.py
لا يغير قاعدة بياناتك: يعمل على نسخة مؤقتة منها، ويحفظ النتائج في live_weather_results.json
"""
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
tmp = tempfile.mkdtemp()
src_db = os.path.join(BASE, "data", "red_yacht.db")
if not os.path.exists(src_db):
    print("شغّل python init_db.py أولاً.")
    sys.exit(1)
shutil.copy(src_db, os.path.join(tmp, "test.db"))
os.environ["DATABASE_PATH"] = os.path.join(tmp, "test.db")
os.environ["WEATHER_MODE"] = "live"

import requests  # noqa: E402
import config  # noqa: E402
from app import app  # noqa: E402
from backend.services import weather_service as W  # noqa: E402

MARINAS = [("Obhur (Jeddah)", 21.7215, 39.098), ("Yanbu", 24.087, 38.052), ("Umluj", 25.024, 37.265)]
results = {"executed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), "tests": []}


def rec(tid, purpose, expected, actual, ok):
    results["tests"].append({"id": tid, "purpose": purpose, "expected": expected, "actual": actual, "passed": bool(ok)})
    print(f"{tid} {'PASS' if ok else 'FAIL'} | {actual}")


for idx, (name, lat, lng) in enumerate(MARINAS, start=1):
    key = W.grid_key(lat, lng)
    glat, glng = [float(x) for x in key.split(",")]
    common = {"latitude": glat, "longitude": glng, "timezone": "UTC", "forecast_days": 7}
    try:
        t0 = time.perf_counter()
        r1 = requests.get(config.WEATHER_FORECAST_URL, timeout=15, params={**common, "hourly": "wind_speed_10m,wind_gusts_10m", "wind_speed_unit": "kn"})
        r2 = requests.get(config.WEATHER_MARINE_URL, timeout=15, params={**common, "hourly": "wave_height"})
        ms = round((time.perf_counter() - t0) * 1000)
        f, m = r1.json(), r2.json()
        waves = m.get("hourly", {}).get("wave_height", [])
        nulls = sum(1 for v in waves if v is None)
        units = f.get("hourly_units", {}).get("wind_speed_10m"), m.get("hourly_units", {}).get("wave_height")
        ok = r1.status_code == 200 and r2.status_code == 200 and units == ("kn", "m") and len(waves) >= 168
        hw = f.get("hourly", {})
        results.setdefault("samples", {})[name] = [
            {"time_utc": hw["time"][i], "wind_kn": hw["wind_speed_10m"][i], "gust_kn": hw["wind_gusts_10m"][i],
             "wave_m": waves[i] if i < len(waves) else None}
            for i in range(0, min(len(hw.get("time", [])), 13), 6)]
        rec(f"LW-{idx}", f"Direct API call for {name} grid point {key}",
            "HTTP 200 for both APIs, units kn and m, 168 hourly values",
            f"HTTP {r1.status_code}/{r2.status_code}, units {units}, {len(waves)} wave values ({nulls} empty), {ms} ms", ok)
        results.setdefault("estimated_waves", {})[name] = {"grid": key, "estimated": nulls, "total": len(waves),
                                                         "note": "empty values are filled by estimate_wave_height()"}
    except requests.RequestException as exc:
        rec(f"LW-{idx}", f"Direct API call for {name}", "Successful connection", f"Connection error: {exc}", False)

with app.app_context():
    lat, lng = MARINAS[0][1], MARINAS[0][2]
    t0 = time.perf_counter(); fc1 = W.get_forecast(lat, lng); ms1 = round((time.perf_counter() - t0) * 1000)
    t0 = time.perf_counter(); fc2 = W.get_forecast(lat, lng); ms2 = round((time.perf_counter() - t0) * 1000)
    rec("LW-INT", "System fetches, stores, and reuses the live forecast",
        "First call source 'live' with at least 72 hours; second call served from cache and faster",
        f"first: source={fc1['source']}, {len(fc1['hours'])} hours, {ms1} ms; second: source={fc2['source']}, {ms2} ms",
        fc1["source"] == "live" and len(fc1["hours"]) >= 72 and fc2["source"] == "live" and ms2 <= ms1)
    start = (datetime.now(timezone.utc) + timedelta(hours=24)).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    end = start + timedelta(hours=3)
    a = W.assess("small", lat, lng, start, end)
    manual = max(max(h["wind"] / 15, h["gust"] / 20, h["wave"] / 1.0) for h in a["hours"]) if a["hours"] else None
    rec("LW-ASSESS", "Safety assessment uses the live values correctly",
        "System max ratio equals the ratio recomputed from the same live hours",
        f"status={a['status']}, system ratio={a['max_ratio']}, recomputed={round(manual, 2) if manual else None}, source={a['source']}",
        a["source"] == "live" and manual is not None and abs(a["max_ratio"] - round(manual, 2)) < 0.01)

out = os.path.join(BASE, "live_weather_results.json")
json.dump(results, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
shutil.rmtree(tmp, ignore_errors=True)
print("\nتم حفظ النتائج في:", out)
print("أرسل هذا الملف لإضافة النتائج إلى التقرير.")
