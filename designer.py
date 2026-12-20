import os
import re
import json
import time
from pathlib import Path
from datetime import datetime, timezone, timedelta

from google import genai

DOCS_DIR = Path("docs")
REPORTS_DIR = Path("reports")
MENU_PATH = DOCS_DIR / "menu.json"
INDEX_PATH = DOCS_DIR / "index.html"

DEFAULT_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK_MODELS = list(dict.fromkeys([DEFAULT_MODEL, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]))

GOATCOUNTER_SITE = os.environ.get("GOATCOUNTER_SITE", "").strip()

COUPANG_SEARCH_IFRAME = (
    '<iframe src="https://coupa.ng/crZYB6" width="100%" height="75" '
    'frameborder="0" scrolling="no" referrerpolicy="unsafe-url"></iframe>'
)
COUPANG_BANNER_BLOCK = """
<script src="https://ads-partners.coupang.com/g.js"></script>
<script>
  new PartnersCoupang.G({
    "id": 1068410,
    "template": "carousel",
    "trackingCode": "AF2863137",
    "width": "680",
    "height": "140",
    "tsource": ""
  });
</script>
""".strip()
DISCLOSURE_TEXT = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."

CURATED_HERO_IMAGES = [
    "https://images.unsplash.com/photo-1484480974693-6ca0a78fb36b?auto=format&fit=crop&w=1200&q=80",
    "https://images.unsplash.com/photo-1499750310107-5fef28a66643?auto=format&fit=crop&w=1200&q=80",
    "https://images.unsplash.com/photo-1517245386807-bb43f82c33c4?auto=format&fit=crop&w=1200&q=80",
    "https://images.unsplash.com/photo-1507925921958-8a62f3d1a50d?auto=format&fit=crop&w=1200&q=80",
    "https://images.unsplash.com/photo-1455390582262-044cdead277a?auto=format&fit=crop&w=1200&q=80",
]

FORBIDDEN_WORDS = ["회차", "제작·배포", "위젯:", "국민 1", "국민 2", "멜론", "당근", "AI 자율 국가"]


def inject_tracker(html: str) -> str:
    if not GOATCOUNTER_SITE or "data-goatcounter=" in html:
        return html
    site_slug = GOATCOUNTER_SITE.replace("https://", "").replace("http://", "").split(".")[0]
    script = (
        f'<script data-goatcounter="https://{site_slug}.goatcounter.com/count" '
        'async src="//gc.zgo.at/count.js"></script>'
    )
    if "</head>" in html.lower():
        return re.sub(r"</head>", f"{script}\n</head>", html, count=1, flags=re.IGNORECASE)
    return html + "\n" + script


def load_menu_items():
    if MENU_PATH.exists():
        try:
            data = json.loads(MENU_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except Exception:
            pass
    return [
        {
            "title": "절약·계산기 모음",
            "summary": "연말정산, 생활비 절약 등 바로 써먹는 계산 도구를 모았어요.",
            "url": "./melon/",
            "category": "절약·계산기",
            "date": "업데이트 중",
        },
        {
            "title": "플래너·루틴 아카이브",
            "summary": "새해 목표, 체크리스트처럼 매일 쓰기 좋은 정리 도구를 모았어요.",
            "url": "./carrot/",
            "category": "플래너·루틴",
            "date": "업데이트 중",
        },
    ]


def validate_html(html: str):
    if "<html" not in html.lower() or "</html>" not in html.lower():
        return False, "완성된 HTML 구조가 아님"
    required = ["menu.json", "topTabs", "cardGrid", "coupang", "절약·계산기", "플래너·루틴", DISCLOSURE_TEXT]
    for token in required:
        if token not in html:
            return False, f"필수 요소 누락: {token}"
    for bad in FORBIDDEN_WORDS:
        if bad in html:
            return False, f"금지 문구 포함: {bad}"
    return True, "OK"


def generate_homepage(menu_items, now_kst):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY 환경변수가 없습니다.")

    client = genai.Client(api_key=api_key)
    week_num = now_kst.isocalendar()[1]
    hero_img = CURATED_HERO_IMAGES[week_num % len(CURATED_HERO_IMAGES)]
    menu_preview = json.dumps(menu_items[:12], ensure_ascii=False, indent=2)

    prompt = f"""
너는 한국 감성 라이프스타일 매거진(브런치, 29CM, 토스 느낌)의 수석 웹 디자이너야.
이번 주({now_kst.strftime('%Y-%m-%d')}) '수피움' 메인 홈페이지(`docs/index.html`)를 완전히 세련되고 허접하지 않게 새로 디자인해서 완성된 단일 HTML 파일로 출력해.

반드시 지켜야 할 조건:
1. 상단 고정 헤더(`position: sticky`)에 브랜드명 `수피움`과 가로 스크롤 가능한 탭 바(`id="topTabs"`)를 넣어줘.
   - 탭은 딱 3개 고정: `전체`, `절약·계산기`, `플래너·루틴`
2. 히어로 섹션에 아래 고화질 배경 이미지 URL을 은은한 오버레이나 카드 썸네일 형태로 세련되게 활용해줘:
   `{hero_img}`
   - 감각적인 짧은 헤드라인과 한 줄 소개 포함 (매주 색감·배치 분위기를 신선하게 바꿔도 좋음).
3. 검색 위젯 박스 안에 아래 iframe 코드를 글자 하나 틀리지 말고 그대로 포함해줘:
   {COUPANG_SEARCH_IFRAME}
4. 모아둔 페이지 카드 그리드(`id="cardGrid"`)를 만들고, JS에서 `./menu.json`을 `fetch`해서 카드들을 렌더링해줘.
   - 만약 `menu.json` 불러오기 실패 시 아래 fallback 배열을 써줘:
   {menu_preview}
   - 상단 탭 클릭 시 `category` 값(`절약·계산기`, `플래너·루틴`) 기준으로 필터링되게 해줘.
5. 하단 추천 영역에 아래 쿠팡 파트너스 동적 배너 코드와 필수 대가성 문구를 글자 하나 틀리지 말고 그대로 넣어줘:
   {COUPANG_BANNER_BLOCK}
   문구: {DISCLOSURE_TEXT}
6. 절대 포함 금지 단어: 회차, 제작·배포, 위젯:, 국민 1, 국민 2, 멜론, 당근, AI 자율 국가.
7. 외부 CSS 프레임워크 없이 순수 CSS(Pretendard 웹폰트 CDN 사용 가능) + 반응형 모바일 최적화.

출력 형식:
===NOTE===
(이번 주 디자인 컨셉·색감·배치 변경 이유를 2~3줄로 요약)
===HTML===
(<!DOCTYPE html>로 시작해서 </html>로 끝나는 완전한 HTML만 출력. 마크다운 코드블록 ``` 쓰지 마.)
""".strip()

    last_err = None
    for model_name in FALLBACK_MODELS:
        for attempt in range(3):
            try:
                resp = client.models.generate_content(model=model_name, contents=prompt)
                raw = (resp.text or "").strip()
                if "===HTML===" in raw:
                    note = raw.split("===NOTE===", 1)[1].split("===HTML===", 1)[0].strip() if "===NOTE===" in raw else ""
                    html = raw.split("===HTML===", 1)[1].strip()
                    html = re.sub(r"^```(?:html)?\s*", "", html, flags=re.IGNORECASE)
                    html = re.sub(r"\s*```$", "", html).strip()
                    return note, html
            except Exception as e:
                last_err = e
                print(f"[WARN] {model_name} attempt {attempt + 1} failed: {e}")
                time.sleep(2 ** attempt)

    raise RuntimeError(f"디자이너 HTML 생성 실패: {last_err}")


def main():
    now_kst = datetime.now(timezone(timedelta(hours=9)))
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    menu_items = load_menu_items()
    note, html = generate_homepage(menu_items, now_kst)

    ok, reason = validate_html(html)
    if not ok:
        raise RuntimeError(f"생성된 index.html 안전 검증 실패({reason}) — 기존 홈페이지를 유지합니다.")

    html = inject_tracker(html)
    INDEX_PATH.write_text(html, encoding="utf-8")

    report_path = REPORTS_DIR / f"design_{now_kst.strftime('%Y-%m-%d')}.md"
    report_path.write_text(
        f"# 수피움 메인 디자인 업데이트 ({now_kst.strftime('%Y-%m-%d %H:%M KST')})\n\n{note}\n",
        encoding="utf-8",
    )
    print(f"[SUCCESS] Updated {INDEX_PATH} and saved {report_path}")
    print(f"[NOTE] {note}")


if __name__ == "__main__":
    main()
