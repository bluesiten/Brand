"""
한국어 브랜드 히스토리 작성 — data/history_src.jsonl(다국어 위키백과 원문)을 바탕으로
Claude API가 한국어 히스토리(요약·연대기·본문·대표 아이템·주요 인물)를 정리한다.
- 원문에 없는 내용은 쓰지 않도록 지시하고, 출처 문서 링크를 함께 저장
- 이미 쓴 브랜드는 원문이 바뀌었을 때만 다시 씀 (비용 절약)
결과: data/history/<브랜드키>.json  (사이트가 상세 페이지를 열 때 불러옴)
필요: 저장소 Secrets 의 ANTHROPIC_API_KEY
"""
import hashlib, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
import anthropic

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "history")
MODEL = os.environ.get("HISTORY_MODEL", "claude-haiku-5-5")
LIMIT = int(os.environ.get("LIMIT") or 0)          # 0이면 전체
client = anthropic.Anthropic()
LANG_KO = {"ko": "한국어", "en": "영어", "fr": "프랑스어", "it": "이탈리아어", "de": "독일어", "ja": "일본어",
           "es": "스페인어", "nl": "네덜란드어", "sv": "스웨덴어", "da": "덴마크어", "pt": "포르투갈어", "zh": "중국어"}

SYSTEM = """당신은 패션 매거진의 아카이브 에디터입니다. 주어진 위키백과 원문(여러 언어)만을 근거로
패션 브랜드의 한국어 히스토리를 씁니다.

규칙
- 원문에 있는 사실만 씁니다. 원문에 없는 연도·인물·수치·평가는 절대 만들지 않습니다.
- 원문끼리 다르면 더 구체적인 쪽을 쓰고, 확실하지 않으면 빼세요.
- 외국어 원문은 자연스러운 한국어로 옮깁니다. 문장을 그대로 직역해 늘어놓지 말고 에디터의 문장으로 다시 씁니다.
- 브랜드·인물·지명은 국내에서 통용되는 한글 표기를 쓰고, 처음 나올 때만 괄호 안에 원어를 붙입니다. 예: 코코 샤넬(Coco Chanel)
- 존댓말이 아닌 매거진 평서체(~했다, ~이다)로 씁니다.
- 원문이 짧으면 짧게 씁니다. 분량을 채우려고 일반론을 덧붙이지 않습니다.

반드시 아래 JSON 하나만 출력합니다(코드블록 없이).
{
  "summary": "브랜드를 소개하는 2~3문장",
  "timeline": [{"year": "1910", "text": "그 해에 있었던 일 한 문장"}],
  "story": ["히스토리 본문 문단", "..."],
  "icons": ["대표 아이템·컬렉션·상징 (원문에 있을 때만)"],
  "people": ["인물 이름(원어) — 역할 (원문에 있을 때만)"]
}
timeline은 원문에 연도가 있는 사건만 시간순으로 3~12개, story는 2~6문단입니다.
해당 내용이 원문에 없으면 빈 배열로 둡니다."""


def key_file(k):
    return os.path.join(OUT, re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", k)[:80] + ".json")


def src_hash(r):
    return hashlib.sha1(json.dumps(r["src"], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def prompt(r):
    facts = [f"브랜드: {r['name']}" + (f" ({r['name_en']})" if r.get("name_en") and r["name_en"] != r["name"] else "")]
    for k, label in (("founded", "설립"), ("dissolved", "사라진 해"), ("country", "국가"), ("founder", "창립자"), ("parent", "모회사")):
        v = r.get(k)
        if v:
            facts.append(f"{label}: {', '.join(v) if isinstance(v, list) else v}")
    parts = ["[위키데이터 기본 정보]\n" + "\n".join(facts)]
    for lang, s in r["src"].items():
        parts.append(f"[{LANG_KO.get(lang, lang)} 위키백과 「{s['title']}」]\n{s['text']}")
    return "\n\n".join(parts)


def parse(text):
    text = text.strip()
    text = re.sub(r"^```(json)?|```$", "", text).strip()
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0))


def write(r):
    path = key_file(r["key"])
    h = src_hash(r)
    if os.path.exists(path):
        try:
            if json.load(open(path, encoding="utf-8")).get("h") == h:
                return "skip"
        except Exception:
            pass
    for attempt in range(3):
        try:
            msg = client.messages.create(model=MODEL, max_tokens=3000, system=SYSTEM,
                                         messages=[{"role": "user", "content": prompt(r)}])
            data = parse("".join(b.text for b in msg.content if b.type == "text"))
            out = {
                "h": h, "model": MODEL,
                "summary": str(data.get("summary", "")).strip(),
                "timeline": [{"year": str(t.get("year", "")), "text": str(t.get("text", ""))}
                             for t in data.get("timeline", []) if t.get("text")][:14],
                "story": [str(p).strip() for p in data.get("story", []) if str(p).strip()][:8],
                "icons": [str(x) for x in data.get("icons", [])][:10],
                "people": [str(x) for x in data.get("people", [])][:10],
                "sources": [{"lang": l, "label": f"{LANG_KO.get(l, l)} 위키백과", "title": s["title"], "url": s["url"]}
                            for l, s in r["src"].items()],
            }
            if not out["summary"] and not out["story"]:
                raise ValueError("빈 결과")
            json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
            return "ok"
        except anthropic.RateLimitError:
            time.sleep(20 * (attempt + 1))
        except Exception as e:
            err = e
            time.sleep(3)
    print("  실패:", r["name"], str(err)[:120], flush=True)
    return "fail"


def main():
    os.makedirs(OUT, exist_ok=True)
    rows = [json.loads(l) for l in open(os.path.join(ROOT, "data", "history_src.jsonl"), encoding="utf-8")]
    if LIMIT:
        rows = rows[:LIMIT]
    print(f"대상 {len(rows)}개 (모델 {MODEL})", flush=True)
    stats = {"ok": 0, "skip": 0, "fail": 0}
    with ThreadPoolExecutor(int(os.environ.get("WORKERS", "6"))) as ex:
        for i, res in enumerate(ex.map(write, rows)):
            stats[res] += 1
            if i % 200 == 0:
                print(f"  {i}/{len(rows)} {stats}", flush=True)
    print("완료:", stats)
    if stats["ok"] == 0 and stats["skip"] == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
