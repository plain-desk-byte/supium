import os
import re
import json
from pathlib import Path
from datetime import datetime, timezone, timedelta
from google import genai

DOCS_DIR = Path("docs")
INDEX_PATH = DOCS_DIR / "index.html"
MENU_PATH = DOCS_DIR / "menu.json"

MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK_MODELS = [MODEL_NAME, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]

CLARITY_ID = "zxjblsenjb"

raw_gc = os.environ.get("GOATCOUNTER_SITE", "supium").strip()
raw_gc = re.sub(r"^https?://", "", raw_gc)
raw_gc = raw_gc.split(".")[0].strip("/") or "supium"
GOATCOUNTER_SITE = raw_gc

TRACKING_SNIPPET = f"""
  <!-- Microsoft Clarity -->
  <script type="text/javascript">
    (function(c,l,a,r,i,t,y){{
        c[a]=c[a]||function(){{(c[a].q=c[a].q||[]).push(arguments)}};
        t=l.createElement(r);t.async=1;t.src="https://www.clarity.ms/tag/"+i;
        y=l.getElementsByTagName(r)[0];y.parentNode.insertBefore(t,y);
    }})(window, document, "clarity", "script", "{CLARITY_ID}");
  </script>
  <!-- GoatCounter -->
  <script data-goatcounter="https://{GOATCOUNTER_SITE}.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>
"""

FORBIDDEN_PUBLIC_TERMS = [
    "수피움", "에이전트", "멜론", "당근", "회차",
    "제작·배포", "위젯:", "국민 1", "국민 2", "AI 자율 국가"
]

MANUAL_TESTS = [
    {
        "title": "밤이 되면 달라지는 나",
        "desc": "불 끄고 나서야 나오는 내 진짜 매력 찾기",
        "url": "test/night-me.html",
        "category": "test",
        "icon": "🔥"
    },
    {
        "title": "2027년 나에게 필요한 '개운 아이템' 테스트",
        "desc": "새해에 채우면 좋은 기운과 나에게 어울리는 아이템",
        "url": "test/lucky-item-2027.html",
        "category": "test",
        "icon": "🧧"
    },
    {
        "title": "내 '야식·폭식' 트리거 긴급 해독기",
        "desc": "밤 10시마다 무너지는 진짜 이유와 죄책감 0% 대체템",
        "url": "test/late-night-snack.html",
        "category": "test",
        "icon": "🌙"
    },
    {
        "title": "내 배우자/연인 '화 풀리는 버튼' 긴급 해독기",
        "desc": "성향별 사과 타이밍과 화해 팁 바로 확인",
        "url": "test/partner-anger.html",
        "category": "test",
        "icon": "💌"
    }
]


def generate_with_fallback(client, prompt: str) -> str:
    last_err = None
    seen = set()
    for model in FALLBACK_MODELS:
        if not model or model in seen:
            continue
        seen.add(model)
        try:
            resp = client.models.generate_content(model=model, contents=prompt)
            if resp and resp.text:
                return resp.text
        except Exception as e:
            last_err = e
            print(f"[warn] model={model} failed: {e}")
    raise RuntimeError(f"All models failed: {last_err}")


def extract_html(text: str) -> str:
    m = re.search(r"```html\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    m2 = re.search(r"(<!DOCTYPE html.*</html>)", text, re.DOTALL | re.IGNORECASE)
    if m2:
        return m2.group(1).strip()
    return text.strip()


def ensure_tracking_scripts(html: str) -> str:
    html = re.sub(
        r"<!--\s*Microsoft Clarity\s*-->\s*<script[^>]*>.*?</script>",
        "",
        html,
        flags=re.DOTALL | re.IGNORECASE,
    )
    html = re.sub(
        r"<script[^>]*clarity\.ms/tag/.*?</script>",
        "",
        html,
        flags=re.DOTALL | re.IGNORECASE,
    )
    html = re.sub(
        r"<!--\s*GoatCounter\s*-->\s*<script[^>]*goatcounter[^>]*>.*?</script>",
        "",
        html,
        flags=re.DOTALL | re.IGNORECASE,
    )
    html = re.sub(
        r"<script[^>]*goatcounter[^>]*>.*?</script>",
        "",
        html,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if re.search(r"</head>", html, re.IGNORECASE):
        html = re.sub(
            r"</head>",
            TRACKING_SNIPPET + "\n</head>",
            html,
            count=1,
            flags=re.IGNORECASE,
        )
    return html


def validate_html(html: str) -> tuple[bool, str]:
    if len(html) < 1500:
        return False, "HTML too short"
    low = html.lower()
    if "<html" not in low or "</html>" not in low or "</head>" not in low:
        return False, "Missing core HTML tags"
    if "모두랩" not in html:
        return False, "Missing brand name 모두랩"
    if "menu.json" not in html:
        return False, "Missing menu.json fetch"
    for item in MANUAL_TESTS:
        if item["url"] not in html:
            return False, f"Missing manual test link: {item['url']}"
    if CLARITY_ID not in html:
        return False, "Missing Clarity ID"
    if f"{GOATCOUNTER_SITE}.goatcounter.com" not in html:
        return False, "Missing GoatCounter tracker"
    for term in FORBIDDEN_PUBLIC_TERMS:
        if term in html:
            return False, f"Forbidden internal term found: {term}"
    if "ads-partners.coupang.com/g.js" not in html:
        return False, "Missing Coupang Partners banner"
    return True, "OK"


def main():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")

    menu_preview = "[]"
    if MENU_PATH.exists():
        try:
            menu_preview = MENU_PATH.read_text(encoding="utf-8")[:4000]
        except Exception:
            menu_preview = "[]"

    kst_now = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")

    prompt = f"""당신은 한국 모바일·웹 UI 디자이너입니다.
라이프스타일 유틸리티 허브 '모두랩'의 메인 페이지(docs/index.html)를 토스(Toss) 스타일의 깔끔한 리스트형 아카이브로 리디자인하세요.
오늘 날짜(KST): {kst_now}

[필수 브랜드·문구 규칙]
- 브랜드명: 모두랩 / 부제: 일상 도구 & 리서치
- 절대 금지어(화면에 노출 금지): {", ".join(FORBIDDEN_PUBLIC_TERMS)}
- 상단 고정 탭 4개(모바일 가로 스크롤 가능, sticky): 전체 | 심리·테스트 | 절약·계산기 | 플래너·루틴
- 한국어 Pretendard 폰트 사용, 반응형(모바일 우선), 밝고 산뜻한 여백과 카드/리스트 UI
- 선택적으로 깔끔한 Unsplash 배경/히어로 이미지를 1장 써도 됩니다.

[필수 기능]
1. JavaScript 상수 MANUAL_TESTS에 아래 항목을 고정 포함:
{json.dumps(MANUAL_TESTS, ensure_ascii=False, indent=2)}
2. fetch("menu.json?v=" + Date.now()) 로 메뉴 데이터를 읽어와 리스트에 표시 (배열 형태나 {{items, melon, carrot, tests}} 객체 형태 모두 안전하게 처리).
3. 탭 클릭 시 전체 / 심리·테스트(test/) / 절약·계산기(melon/) / 플래너·루틴(carrot/) 필터링.
4. menu.json이 비어 있으면 melon/, carrot/ 기본 바로가기 표시.
5. 하단 쿠팡 파트너스 배너 코드(변경 금지):
<script src="https://ads-partners.coupang.com/g.js"></script>
<script>new PartnersCoupang.G({{"id":1068410,"template":"carousel","trackingCode":"AF2863137","width":"680","height":"140","tsource":""}});</script>
배너 아래 필수 문구: 이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.
6. footer: © 모두랩
7. 현재 menu.json 참고:
{menu_preview}

[출력 형식]
다른 설명 없이 <!DOCTYPE html>로 시작해서 </html>로 끝나는 단일 HTML 파일 전체만 출력하세요.
"""

    client = genai.Client(api_key=api_key)
    raw = generate_with_fallback(client, prompt)
    html = extract_html(raw)
    html = ensure_tracking_scripts(html)

    ok, reason = validate_html(html)
    if not ok:
        print(f"[skip] Validation failed ({reason}). Keeping existing docs/index.html.")
        return

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_PATH.write_text(html, encoding="utf-8")
    print(f"[ok] Updated {INDEX_PATH} ({len(html)} chars) with Clarity & GoatCounter.")


if __name__ == "__main__":
    main()
