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

MANUAL_TESTS = [
    {
        "title": "내 배우자·연인 '화 풀리는 버튼' 긴급 해독기",
        "summary": "8문항으로 상대방 성향 한 단어 정의 + 절대 금지어 확인",
        "url": "./test/partner-anger.html",
        "category": "심리·테스트",
        "date": "추천",
    }
]

FORBIDDEN_WORDS = ["수피움", "회차", "제작·배포", "위젯:", "국민 1", "국민 2", "멜론", "당근", "AI 자율 국가"]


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
    auto_items = []
    if MENU_PATH.exists():
        try:
            data = json.loads(MENU_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                auto_items = data
        except Exception:
            pass
    if not auto_items:
        auto_items = [
            {
                "title": "절약·계산기 모음",
                "summary": "연말정산, 생활비 절약 등 바로 써먹는 계산 도구",
                "url": "./melon/",
                "category": "절약·계산기",
                "date": "최신",
            },
            {
                "title": "플래너·루틴 모음",
                "summary": "새해 목표, 체크리스트처럼 매일 쓰기 좋은 정리 도구",
                "url": "./carrot/",
                "category": "플래너·루틴",
                "date": "최신",
            },
        ]
    return MANUAL_TESTS + auto_items


def validate_html(html: str):
    if "<html" not in html.lower() or "</html>" not in html.lower():
        return False, "완성된 HTML 구조가 아님"
    required = [
        "모두랩",
        "menu.json",
        "topTabs",
        "cardGrid",
        "partner-anger.html",
        "심리·테스트",
        "절약·계산기",
        "플래너·루틴",
        "coupang",
        DISCLOSURE_TEXT,
    ]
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
    manual_json = json.dumps(MANUAL_TESTS, ensure_ascii=False, indent=2)
    menu_preview = json.dumps(menu_items[:12], ensure_ascii=False, indent=2)

    prompt = f"""
너는 토스(Toss) / 브런치 감성의 수석 웹 디자이너야.
이번 주({now_kst.strftime('%Y-%m-%d')}) **'모두랩'** 메인 홈페이지(`docs/index.html`)를 모바일에서 한눈에 보기 편하고 세련되게 디자인해서 단일 HTML 파일로 출력해.

반드시 지켜야 할 조건:
1. 상단 고정 헤더(`position: sticky`)에 브랜드명 **`모두랩`**과 가로 스크롤 탭 바(`id="topTabs"`)를 넣어줘.
   - 탭은 딱 4개 고정: `전체`, `심리·테스트`, `절약·계산기`, `플래너·루틴`
2. 상단에 대표 추천 배너 카드로 아래 심리 테스트를 연결해줘:
   - 링크: `./test/partner-anger.html`
   - 제목: `내 배우자·연인 '화 풀리는 버튼' 긴급 해독기`
   - 배경에 아래 고화질 이미지를 은은한 어두운 오버레이로 깔아 세련되게 연출해도 좋음: `{hero_img}`
3. 아카이브 목록(`id="cardGrid"`)은 답답한 큰 카드 대신 **깔끔하고 컴팩트한 리스트형(좌측 카테고리 아이콘 박스 + 가운데 1줄 제목/1줄 설명 + 우측 화살표 ›)**으로 디자인해줘.
   - JS에서 `./menu.json`을 `fetch`한 뒤, 아래 고정 수동 테스트 목록과 합쳐 렌더링해줘:
     `MANUAL_TESTS = {manual_json}`
   - `menu.json` 실패 시 fallback 배열:
     `{menu_preview}`
   - 상단 탭 클릭 시 `category` 기준으로 필터링되게 해줘.
4. 하단 추천 영역에 아래 **쿠팡 검색창 iframe**, **동적 배너 코드**, **대가성 문구**를 글자 하나 틀리지 말고 그대로 포함해줘:
   {COUPANG_SEARCH_IFRAME}
   {COUPANG_BANNER_BLOCK}
   문구: {DISCLOSURE_TEXT}
5. 절대 포함 금지 단어: 수피움, 회차, 제작·배포, 위젯:, 국민 1, 국민 2, 멜론, 당근, AI 자율 국가.
6. 순수 CSS(Pretendard CDN 사용 가능) + 모바일 최적화.

출력 형식:
===NOTE===
(이번 주 모두랩 디자인 컨셉·색감 변경 이유를 2~3줄로 요약)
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
        f"# 모두랩 메인 디자인 업데이트 ({now_kst.strftime('%Y-%m-%d %H:%M KST')})\n\n{note}\n",
        encoding="utf-8",
    )
    print(f"[SUCCESS] Updated {INDEX_PATH} and saved {report_path}")
    print(f"[NOTE] {note}")


if __name__ == "__main__":
    main()
