import os
import re
import json
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from datetime import datetime, timezone, timedelta
from google import genai

DOCS_DIR = Path("docs")
REPORTS_DIR = Path("reports")
MENU_PATH = DOCS_DIR / "menu.json"
STATE_PATH = Path("state.json")

MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK_MODELS = [MODEL_NAME, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]

MAX_ITEMS_PER_CATEGORY = 10
CLARITY_ID = "zxjblsenjb"

raw_gc = os.environ.get("GOATCOUNTER_SITE", "supium").strip()
raw_gc = re.sub(r"^https?://", "", raw_gc)
raw_gc = raw_gc.split(".")[0].strip("/") or "supium"
GOATCOUNTER_SITE = raw_gc
GOATCOUNTER_TOKEN = os.environ.get("GOATCOUNTER_TOKEN", "").strip()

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

COUPANG_BANNER = """
<div style="margin:28px auto 8px;text-align:center;overflow-x:auto;">
  <script src="https://ads-partners.coupang.com/g.js"></script>
  <script>
    new PartnersCoupang.G({"id":1068410,"template":"carousel","trackingCode":"AF2863137","width":"680","height":"140","tsource":""});
  </script>
  <p style="margin-top:6px;font-size:11px;color:#8b95a1;">이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.</p>
</div>
"""

CITIZENS = {
    "melon": {
        "category": "calc",
        "label": "절약·계산기",
        "icon": "🧮",
        "role": (
            "숫자 기반 생활 계산기·시뮬레이터만 제작하세요 "
            "(세금, 난방비/전기요금, 통신비/구독비, 적금/이자, 할인율, 연말정산, 생활비 절약 계산기 등). "
            "플래너·체크리스트·다이어리·독서기록 같은 비계산기 주제는 절대 금지."
        ),
    },
    "carrot": {
        "category": "plan",
        "label": "플래너·루틴",
        "icon": "📋",
        "role": (
            "localStorage에 저장되는 체크리스트·트래커·플래너·루틴 도구만 제작하세요 "
            "(만다라트, 청소/비우기, 독서 챌린지, 습관/수면/운동/물 마시기 트래커, 여행 짐 체크리스트 등). "
            "금리·세금·요금 계산 같은 금융/수치 시뮬레이터는 절대 금지."
        ),
    },
}

FORBIDDEN_PUBLIC_TERMS = [
    "수피움", "에이전트", "멜론", "당근", "회차",
    "제작·배포", "위젯:", "국민 1", "국민 2", "AI 자율 국가"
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


def extract_json(text: str):
    m = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    raw = m.group(1).strip() if m else text.strip()
    try:
        return json.loads(raw)
    except Exception:
        m2 = re.search(r"\{.*\}", raw, re.DOTALL)
        if m2:
            return json.loads(m2.group(0))
        raise


def extract_title_from_html(path: Path, fallback: str) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"<title[^>]*>(.*?)</title>", content, re.DOTALL | re.IGNORECASE)
        if m:
            t = re.sub(r"\s+", " ", m.group(1)).strip()
            t = re.sub(r"\s*[|\-–—]\s*(모두랩|수피움).*$", "", t).strip()
            if t:
                return t
    except Exception:
        pass
    return fallback


def ensure_tracking_and_footer(html: str) -> str:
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

    if "ads-partners.coupang.com/g.js" not in html and re.search(r"</body>", html, re.IGNORECASE):
        html = re.sub(
            r"</body>",
            COUPANG_BANNER + "\n</body>",
            html,
            count=1,
            flags=re.IGNORECASE,
        )

    for term in ["수피움", "AI 자율 국가"]:
        html = html.replace(term, "모두랩")

    return html


def fetch_recent_stats() -> str:
    if not GOATCOUNTER_TOKEN or not GOATCOUNTER_SITE:
        return "통계 조회 생략: GOATCOUNTER_TOKEN 또는 GOATCOUNTER_SITE 미설정"

    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=7)
    start_str = start_dt.strftime("%Y-%m-%dT00:00:00Z")
    end_str = end_dt.strftime("%Y-%m-%dT23:59:59Z")

    params = urllib.parse.urlencode({"start": start_str, "end": end_str})
    url = f"https://{GOATCOUNTER_SITE}.goatcounter.com/api/v0/stats/hits?{params}"

    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {GOATCOUNTER_TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": "modulab-stats/1.0",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return f"통계 조회 실패: HTTP {e.code} ({e.reason}) | site={GOATCOUNTER_SITE}"
    except Exception as e:
        return f"통계 조회 실패: {e} | site={GOATCOUNTER_SITE}"

    hits = data.get("hits", [])
    if not hits:
        return f"최근 7일 집계된 방문 기록이 없습니다. (site={GOATCOUNTER_SITE})"

    total = sum(int(h.get("count", 0)) for h in hits)
    lines = [f"- 총 방문수(최근 7일): **{total}회** ({start_dt.strftime('%Y-%m-%d')} ~ {end_dt.strftime('%Y-%m-%d')})"]
    for h in sorted(hits, key=lambda x: int(x.get("count", 0)), reverse=True)[:10]:
        path = h.get("path", "")
        title = h.get("title", "")
        cnt = int(h.get("count", 0))
        lines.append(f"- `{path}` ({title}): {cnt}회")
    return "\n".join(lines)


def detect_max_page_num() -> int:
    max_num = 0
    for key in ["melon", "carrot"]:
        d = DOCS_DIR / key
        if not d.exists():
            continue
        for f in d.glob("p*.html"):
            m = re.match(r"^p(\d+)\.html$", f.name)
            if m:
                max_num = max(max_num, int(m.group(1)))
    return max_num


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"run_count": 0}


def save_state(state: dict):
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def load_menu() -> dict:
    menu = {"melon": [], "carrot": []}
    if not MENU_PATH.exists():
        return menu
    try:
        data = json.loads(MENU_PATH.read_text(encoding="utf-8"))
    except Exception:
        return menu

    if isinstance(data, dict):
        if isinstance(data.get("melon"), list):
            menu["melon"] = data["melon"]
        if isinstance(data.get("carrot"), list):
            menu["carrot"] = data["carrot"]
        # 구버전 items 배열 호환
        if isinstance(data.get("items"), list):
            for it in data["items"]:
                if not isinstance(it, dict):
                    continue
                u = str(it.get("url", "")).lower()
                if "carrot/" in u:
                    menu["carrot"].append(it)
                elif "melon/" in u:
                    menu["melon"].append(it)
    elif isinstance(data, list):
        for it in data:
            if not isinstance(it, dict):
                continue
            u = str(it.get("url", "")).lower()
            if "carrot/" in u:
                menu["carrot"].append(it)
            elif "melon/" in u:
                menu["melon"].append(it)
    return menu


def sync_existing_pages(menu: dict) -> dict:
    """docs/melon/p*.html, docs/carrot/p*.html 파일을 직접 스캔해 누락된 기존 도구를 자동 복구"""
    for key in ["melon", "carrot"]:
        info = CITIZENS[key]
        existing = list(menu.get(key, []))
        known_urls = {str(it.get("url", "")).strip().lower() for it in existing if isinstance(it, dict)}

        d = DOCS_DIR / key
        if d.exists():
            pages = []
            for f in d.glob("p*.html"):
                m = re.match(r"^p(\d+)\.html$", f.name)
                if m:
                    pages.append((int(m.group(1)), f))
            pages.sort(key=lambda x: x[0], reverse=True)

            for num, f in pages:
                rel_url = f"{key}/{f.name}"
                if rel_url.lower() in known_urls:
                    continue
                title = extract_title_from_html(f, f"{info['label']} #{num}")
                existing.append({
                    "title": title,
                    "desc": f"{info['label']} 도구",
                    "url": rel_url,
                    "category": info["category"],
                    "icon": info["icon"],
                })
                known_urls.add(rel_url.lower())

        # URL/제목 중복 제거 후 최신 번호 우선 최대 MAX_ITEMS_PER_CATEGORY개 유지
        deduped = []
        seen = set()
        for it in existing:
            url = str(it.get("url", "")).strip()
            title = str(it.get("title", "")).strip()
            if not url or not title:
                continue
            k_url = url.lower()
            k_title = re.sub(r"\s+", "", title.lower())
            if k_url in seen or k_title in seen:
                continue
            seen.add(k_url)
            seen.add(k_title)
            deduped.append(it)

        def sort_key(it):
            m = re.search(r"p(\d+)\.html$", str(it.get("url", "")))
            return int(m.group(1)) if m else 0

        deduped.sort(key=sort_key, reverse=True)
        menu[key] = deduped[:MAX_ITEMS_PER_CATEGORY]

    return menu


def save_menu(menu: dict):
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    MENU_PATH.write_text(json.dumps(menu, ensure_ascii=False, indent=2), encoding="utf-8")


def build_tool_html(client, citizen_key: str, run_count: int, existing_titles: list[str], stats_md: str) -> tuple[dict, str]:
    info = CITIZENS[citizen_key]
    existing_txt = "\n".join(f"- {t}" for t in existing_titles[-20:]) or "(없음)"

    plan_prompt = f"""당신은 '모두랩'의 생활 도구 기획자입니다.
카테고리: {info['label']}
역할 규칙: {info['role']}

[중복 방지: 이미 만든 제목들]
{existing_txt}

[최근 방문 통계 참고]
{stats_md[:1200]}

위 목록과 겹치지 않는 실용적이고 클릭하고 싶은 새 도구 1개를 기획하세요.
반드시 아래 JSON 형식으로만 답하세요:
{{
  "title": "짧고 매력적인 한국어 제목 (25자 이내)",
  "desc": "한 줄 설명 (40자 이내)",
  "icon": "이모지 1개",
  "keep": true,
  "reason": "선정 이유 한 줄"
}}
"""
    plan_raw = generate_with_fallback(client, plan_prompt)
    plan = extract_json(plan_raw)

    html_prompt = f"""당신은 한국어 모바일 우선 웹 도구 개발자입니다.
아래 기획으로 단일 HTML 파일(CSS·JS 포함)을 완성하세요.

- 제목: {plan.get('title')}
- 설명: {plan.get('desc')}
- 카테고리: {info['label']}
- 역할 규칙: {info['role']}

[필수 디자인·브랜딩 규칙]
- 브랜드명: 모두랩 (상단에 '<a href="../index.html">← 모두랩 홈</a>' 링크 포함)
- 절대 금지어(화면 노출 금지): {", ".join(FORBIDDEN_PUBLIC_TERMS)}
- 토스(Toss) 스타일: 밝은 #f4f5f7 배경, 흰색 둥근 카드, #3182f6 포인트 컬러, Pretendard 폰트
- 실제로 잘 동작하는 자바스크립트 기능 필수 (플래너·루틴은 localStorage 저장/불러오기/삭제 포함, 계산기는 즉시 계산 결과 표시)
- 모바일 화면에서 가로 스크롤 깨짐 없이 깔끔하게 표시
- 하단 footer: © 모두랩

[출력 형식]
다른 설명 없이 <!DOCTYPE html>로 시작해서 </html>로 끝나는 HTML 전체만 출력하세요.
"""
    html_raw = generate_with_fallback(client, html_prompt)
    html = extract_html(html_raw)
    html = ensure_tracking_and_footer(html)
    return plan, html


def main():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")

    client = genai.Client(api_key=api_key)
    state = load_state()
    run_count = max(int(state.get("run_count", 0)), detect_max_page_num()) + 1
    state["run_count"] = run_count

    menu = sync_existing_pages(load_menu())
    stats_md = fetch_recent_stats()
    kst_date = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")

    report_lines = [
        f"# 모두랩 일일 리포트 ({kst_date} / #{run_count})",
        "",
        "## 최근 7일 방문자 성적표",
        stats_md,
        "",
        "## 신규 제작 내역",
    ]

    for key in ["melon", "carrot"]:
        info = CITIZENS[key]
        existing_titles = [it.get("title", "") for it in menu.get(key, [])]
        try:
            plan, html = build_tool_html(client, key, run_count, existing_titles, stats_md)
            if len(html) < 800 or "<html" not in html.lower():
                raise ValueError("Generated HTML looks incomplete")

            out_dir = DOCS_DIR / key
            out_dir.mkdir(parents=True, exist_ok=True)
            perm_path = out_dir / f"p{run_count}.html"
            latest_path = out_dir / "index.html"
            perm_path.write_text(html, encoding="utf-8")
            latest_path.write_text(html, encoding="utf-8")

            keep = bool(plan.get("keep", True))
            if keep:
                new_item = {
                    "title": str(plan.get("title", f"{info['label']} #{run_count}")).strip(),
                    "desc": str(plan.get("desc", "")).strip(),
                    "url": f"{key}/p{run_count}.html",
                    "category": info["category"],
                    "icon": str(plan.get("icon", info["icon"])).strip() or info["icon"],
                    "date": kst_date,
                }
                menu[key] = [new_item] + menu.get(key, [])
                status = "KEEP (메뉴 등록)"
            else:
                status = "DROP (메뉴 미등록)"

            report_lines.append(f"- **{info['label']}**: `{plan.get('title')}` → `{key}/p{run_count}.html` [{status}]")
            if plan.get("reason"):
                report_lines.append(f"  - {plan.get('reason')}")
        except Exception as e:
            report_lines.append(f"- **{info['label']}**: 생성 실패 ({e})")

    menu = sync_existing_pages(menu)
    save_menu(menu)
    save_state(state)

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS_DIR / f"{kst_date}.md"
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    print(f"[ok] Completed run #{run_count}. Restored menu counts: melon={len(menu['melon'])}, carrot={len(menu['carrot'])}")


if __name__ == "__main__":
    main()
