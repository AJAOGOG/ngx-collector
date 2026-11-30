"""One-off probe: show the shape of the CBN NTB data API."""
import json, requests
UA = {"User-Agent": "Mozilla/5.0 (ngx-collector probe)"}
for ep in ["GetAllSecuritiesNTB", "GetAllSecurities"]:
    r = requests.get(f"https://www.cbn.gov.ng/api/{ep}", headers=UA, timeout=60)
    print("EP", ep, r.status_code, r.headers.get("Content-Type"), len(r.text))
    try:
        d = r.json()
    except Exception:
        print("RAW", r.text[:800]); continue
    items = d if isinstance(d, list) else next((v for v in d.values() if isinstance(v, list)), [])
    print("TYPE", type(d).__name__, "ITEMS", len(items), "KEYS", list(d)[:10] if isinstance(d, dict) else "")
    for it in items[:3] + items[-3:]:
        print("ITEM", json.dumps(it)[:600])
