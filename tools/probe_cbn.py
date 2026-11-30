"""One-off probe: find where the CBN Government Securities page loads its data from."""
import re, requests
UA = {"User-Agent": "Mozilla/5.0 (ngx-collector probe)"}
for page in ["https://www.cbn.gov.ng/rates/GovtSecuritiesDrillDown.html", "https://www.cbn.gov.ng/rates/GovtSecurities.html"]:
    r = requests.get(page, headers=UA, timeout=30)
    print("PAGE", page, r.status_code, len(r.text))
    for m in re.findall(r"""(?:src|href)=["']([^"']+\.js[^"']*)""", r.text):
        print("  script", m)
    for m in set(re.findall(r"""["'](/?[A-Za-z0-9_./-]*(?:api|Api|API|json|asmx|ashx|svc)[A-Za-z0-9_./?=&-]*)["']""", r.text)):
        print("  url-ish", m)
    inline = re.findall(r"<script[^>]*>(.*?)</script>", r.text, re.S)
    for s in inline:
        if "ajax" in s or "fetch(" in s or "url" in s.lower():
            print("  INLINE:", s[:3000].replace("\n", " "))
    scripts = re.findall(r"""src=["']([^"']+\.js[^"']*)""", r.text)
    for s in scripts:
        if s.startswith("http") and "cbn.gov.ng" not in s:
            continue
        url = requests.compat.urljoin(page, s)
        try:
            js = requests.get(url, headers=UA, timeout=30).text
        except Exception as e:
            print("  jsfail", url, e); continue
        hits = set(re.findall(r"""["'`]([^"'`]*(?:api|Api|GetAll|Securit|Treasury|NTB)[^"'`]{0,120})["'`]""", js))
        print("  JS", url, len(js), sorted(hits)[:40])
