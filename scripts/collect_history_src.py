"""
브랜드 히스토리 원문 수집 — 여러 언어 위키백과에서 '개요 + 역사 섹션'을 모은다.
한국어·영어에 더해 브랜드 본국어(프랑스어·이탈리아어·독일어·일본어·스페인어 등) 문서도 함께 가져온다.
이 원문은 한국어 히스토리를 새로 쓰는 재료로만 쓰고, 출처(문서 링크)를 함께 기록한다.
결과: data/history_src.jsonl  (한 줄에 브랜드 하나)
"""
import json, os, re, time
from concurrent.futures import ThreadPoolExecutor
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = requests.Session()
S.headers["User-Agent"] = "DS3-brand-archive/0.2 (https://github.com/bluesiten/Brand)"
LANGS = ["ko", "en", "fr", "it", "de", "ja", "es", "nl", "sv", "da", "pt", "zh"]
HIST = re.compile(r"^(history|company history|brand history|background|origins?|early (years|history)|"
                  r"founding|beginnings|corporate history|역사|연혁|기업 연혁|브랜드 역사|histoire|historique|"
                  r"storia|geschichte|unternehmensgeschichte|歴史|沿革|概要|historia|geschiedenis|historik|"
                  r"historie|história|历史|歷史|沿革)$", re.I)
MAX_PER_LANG = 7000


def get(url, params):
    for i in range(4):
        try:
            r = S.get(url, params={**params, "format": "json", "formatversion": 2}, timeout=40)
            if r.status_code == 200:
                return r.json()
        except requests.RequestException:
            pass
        time.sleep(2 * (i + 1))
    return {}


def sitelinks(qids):
    out = {}
    for i in range(0, len(qids), 50):
        part = qids[i:i + 50]
        j = get("https://www.wikidata.org/w/api.php", {"action": "wbgetentities", "ids": "|".join(part),
                                                       "props": "sitelinks"})
        for q, e in (j.get("entities") or {}).items():
            sl = e.get("sitelinks", {}) if isinstance(e, dict) else {}
            out[q] = {l: sl[l + "wiki"]["title"] for l in LANGS if l + "wiki" in sl}
        time.sleep(0.2)
    return out


def sections(text):
    """'== 제목 ==' 기준으로 나눔 → [(단계, 제목, 본문)], 첫 항목은 개요"""
    parts = re.split(r"\n(={2,4})\s*(.+?)\s*\1\n", "\n" + text)
    out = [(1, "_intro", parts[0].strip())]
    for i in range(1, len(parts) - 2, 3):
        out.append((len(parts[i]), parts[i + 1].strip(), parts[i + 2].strip()))
    return out


def extract(lang, title):
    j = get(f"https://{lang}.wikipedia.org/w/api.php",
            {"action": "query", "prop": "extracts", "explaintext": 1, "titles": title, "redirects": 1})
    pages = (j.get("query") or {}).get("pages") or []
    if not pages or not pages[0].get("extract"):
        return None
    secs = sections(pages[0]["extract"])
    intro = secs[0][2]
    hist, level = [], None
    for lv, head, body in secs[1:]:
        if level is not None and lv <= level and not HIST.match(head):
            level = None                       # 역사 섹션이 끝남
        if level is None and HIST.match(head):
            level = lv                         # 역사 섹션 시작 (하위 소제목까지 포함)
        if level is not None and body:
            hist.append(f"[{head}]\n{body}")
    text = intro + ("\n\n" + "\n\n".join(hist) if hist else "")
    # 역사 섹션이 없으면 본문 앞부분(개요 다음 몇 섹션)이라도 담음
    if not hist:
        more = [f"[{h}]\n{b}" for _, h, b in secs[1:4] if b and not re.match(r"(references|external links|see also|참고|각주|외부 링크|같이 보기)", h, re.I)]
        text = intro + ("\n\n" + "\n\n".join(more) if more else "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return {"title": pages[0]["title"], "url": f"https://{lang}.wikipedia.org/wiki/" + pages[0]["title"].replace(" ", "_"),
            "has_history": bool(hist), "text": text[:MAX_PER_LANG]} if len(text) > 80 else None


def main():
    brands = [b for b in json.load(open(os.path.join(ROOT, "data", "brands.json"), encoding="utf-8"))["brands"]
              if b.get("kind") == "브랜드"]
    links = sitelinks([b["id"] for b in brands if b.get("id")])
    print(f"브랜드 {len(brands)}개, 위키백과 문서 보유 {sum(1 for v in links.values() if v)}개", flush=True)

    def work(b):
        sl = dict(links.get(b.get("id"), {}))
        for lang, key in (("ko", "kowiki"), ("en", "enwiki")):
            if lang not in sl and b.get(key):
                sl[lang] = b[key].split("/wiki/")[-1].replace("_", " ")
        # 한국어·영어 + 그 밖의 언어 중 최대 2개 (본국어가 먼저 오도록 LANGS 순서)
        picks = [l for l in ("ko", "en") if l in sl] + [l for l in LANGS[2:] if l in sl][:2]
        src = {}
        for lang in picks:
            e = extract(lang, sl[lang])
            if e:
                src[lang] = e
            time.sleep(0.1)
        if not src:
            return None
        return {"key": b.get("id") or "n-" + b["name"], "name": b["name"], "name_en": b.get("name_en", ""),
                "founded": b.get("founded"), "dissolved": b.get("dissolved"), "country": b.get("country"),
                "founder": b.get("founder"), "parent": b.get("parent"), "website": b.get("website", ""),
                "fame": b.get("fame", 0), "src": src}

    def safe(b):
        try:
            return work(b)
        except Exception as e:
            print("  건너뜀:", b["name"], str(e)[:80], flush=True)
            return None

    with ThreadPoolExecutor(8) as ex:
        rows = [r for r in ex.map(safe, brands) if r]
    rows.sort(key=lambda r: -(r["fame"] or 0))
    with open(os.path.join(ROOT, "data", "history_src.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    hist = sum(1 for r in rows if any(v["has_history"] for v in r["src"].values()))
    chars = sum(len(v["text"]) for r in rows for v in r["src"].values())
    print(f"완료: 원문 확보 {len(rows)}개 브랜드 (역사 섹션 보유 {hist}개), 총 {chars:,}자")


if __name__ == "__main__":
    main()
