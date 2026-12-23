import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from google import genai
from google.genai import types

KST = timezone(timedelta(hours=9))
MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK_MODELS = list(dict.fromkeys([MODEL_NAME, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]))
GOATCOUNTER_SITE = os.environ.get("GOATCOUNTER_SITE", "").strip()
GOATCOUNTER_TOKEN = os.environ.get("GOATCOUNTER_TOKEN", "").strip()
STATE_FILE = Path("state.json")
DOCS_DIR = Path("docs")
REPORTS_DIR = Path("reports")
MENU_FILE = DOCS_DIR / "menu.json"

MAX_ITEMS_PER_CATEGORY = 10

CITIZEN_ROLES = {
    "melon": {
        "category": "절약·계산기",
        "scope": "숫자를 입력해 계산·비교·시뮬레이션하는 실용 도구(연말정산, 전기·난방비, 적금·이자, 구독비 절약, 1인 가구 생활비 등). 플래너·체크리스트 주제는 금지.",
    },
    "carrot": {
        "category": "플래너·루틴",
        "scope": "바로 작성·체크·저장(localStorage)해서 쓰는 정리·루틴 도구(만다라트, 청소 체크리스트, 여행 패킹, 식단·운동 기록, 습관 트래커 등). 금융·세금 계산기 주제는 금지.",
    },
}

COUPANG_DISCLOSURE = (
    '<p style="margin:8px 0 0;font-size:12px;color:#6b7280;line-height:1.4;">'
    "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
    "</p>"
)

COUPANG_BANNER_HTML = (
    '<div style="display:inline-block;max-width:100%;overflow-x:auto;">'
    '<script src="https://ads-partners.coupang.com/g.js"></script>'
    '<script>new PartnersCoupang.G({"id":1068410,"template":"carousel","trackingCode":"AF2863137","width":"680","height":"140","tsource":""});</script>'
    "</div>"
)

COUPANG_SEARCH_HTML = (
    '<div style="max-width:680px;margin:0 auto 10px;">'
    '<iframe src="https://coupa.ng/crZYB6" width="100%" height="75" '
    'frameborder="0" scrolling="no" referrerpolicy="unsafe-url"></iframe>'
    "</div>"
)


def load_state() -> dict:
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def save_state(state: dict) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_menu() -> list[dict]:
    if MENU_FILE.exists():
        try:
            data = json.loads(MENU_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def save_menu(items: list[dict]) -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    MENU_FILE.write_text(
        json.dumps(items, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def strip_code_fence(text: str) -> str:
    text = text.strip()
    match = re.search(r"```(?:html)?\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else text


def get_goatcounter_slug() -> str:
    return (
        GOATCOUNTER_SITE.strip()
        .replace("https://", "")
        .replace("http://", "")
        .split(".")[0]
        .strip("/")
    )


def inject_tracker(page_html: str) -> str:
    if not GOATCOUNTER_SITE:
        return page_html
    site_slug = get_goatcounter_slug()
    script = (
        f'<script data-goatcounter="https://{site_slug}.goatcounter.com/count" '
        'async src="//gc.zgo.at/count.js"></script>'
    )
    if "data-goatcounter=" in page_html:
        return page_html
    if "</head>" in page_html.lower():
        return re.sub(r"</head>", f"{script}\n</head>", page_html, count=1, flags=re.IGNORECASE)
    return script + "\n" + page_html


def parse_ad_choice(reasoning: str) -> str:
    match = re.search(r"수익\s*위젯\s*선택\s*[:：]\s*(BANNER|SEARCH|BOTH)", reasoning, re.IGNORECASE)
    return match.group(1).upper() if match else "BANNER"


def parse_keep_choice(reasoning: str) -> str:
    match = re.search(r"공개\s*판정\s*[:：]\s*(KEEP|DROP)", reasoning, re.IGNORECASE)
    return match.group(1).upper() if match else "KEEP"


def parse_card_summary(reasoning: str, fallback_title: str) -> str:
    match = re.search(r"한줄\s*소개\s*[:：]\s*(.+)", reasoning)
    if match:
        cleaned = re.sub(r"\s+", " ", match.group(1)).strip()
        return cleaned[:80]
    return f"{fallback_title} 페이지에서 바로 확인해보세요."


def inject_coupang(page_html: str, choice: str = "BANNER") -> str:
    if "ads-partners.coupang.com" in page_html or "coupa.ng/crZYB6" in page_html:
        return page_html

    inner_parts = []
    if choice in ("SEARCH", "BOTH"):
        inner_parts.append(COUPANG_SEARCH_HTML)
    if choice in ("BANNER", "BOTH"):
        inner_parts.append(COUPANG_BANNER_HTML)
    if not inner_parts:
        inner_parts.append(COUPANG_BANNER_HTML)

    block = (
        '\n<div style="max-width:720px;margin:28px auto 12px;padding:14px 12px;'
        'text-align:center;border-top:1px solid #e5e7eb;">\n'
        + "\n".join(inner_parts)
        + "\n"
        + COUPANG_DISCLOSURE
        + "\n</div>\n"
    )
    if "</body>" in page_html.lower():
        return re.sub(r"</body>", f"{block}</body>", page_html, count=1, flags=re.IGNORECASE)
    return page_html + block


def fetch_recent_stats() -> str:
    if not GOATCOUNTER_SITE or not GOATCOUNTER_TOKEN:
        return "방문자 통계 미연결 (0명 기준)"
    now_utc = datetime.now(timezone.utc)
    start = (now_utc - timedelta(days=7)).strftime("%Y-%m-%dT00:00:00Z")
    end = now_utc.strftime("%Y-%m-%dT23:59:59Z")
    site_slug = get_goatcounter_slug()
    url = f"https://{site_slug}.goatcounter.com/api/v0/stats/hits?start={start}&end={end}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {GOATCOUNTER_TOKEN}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        hits = data.get("hits", [])
        if not hits:
            return "최근 7일 방문자 기록 없음 (0명)"
        lines = [f"- {item.get('path')}: {item.get('count', 0)}회" for item in hits[:15]]
        return "최근 7일 페이지별 조회수:\n" + "\n".join(lines)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:200]
        return f"통계 조회 실패 (HTTP {e.code} | site={site_slug}): {body}"
    except Exception as e:
        return f"통계 조회 실패: {e}"


def parse_reasoning_and_html(raw_text: str) -> tuple[str, str]:
    raw_text = raw_text.strip()
    reasoning = "판단 일지 미기록"
    page_html = ""

    if "===HTML===" in raw_text:
        before_html, after_html = raw_text.split("===HTML===", 1)
        reasoning = before_html.replace("===REASONING===", "").strip() or reasoning
        page_html = strip_code_fence(after_html)
    else:
        html_match = re.search(r"(<!DOCTYPE html.*</html>|<html.*</html>)", raw_text, re.DOTALL | re.IGNORECASE)
        if html_match:
            page_html = html_match.group(1).strip()
            before = raw_text[: html_match.start()].replace("===REASONING===", "").strip()
            if before:
                reasoning = before
        else:
            page_html = strip_code_fence(raw_text)

    return reasoning, page_html


def ask_gemini(client: genai.Client, system_prompt: str, user_prompt: str) -> tuple[str, str]:
    last_error = None
    for model_name in FALLBACK_MODELS:
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.75,
                    ),
                )
                return (response.text or "").strip(), model_name
            except Exception as e:
                last_error = e
                print(f"[{model_name}] 시도 {attempt + 1} 실패: {e}")
                time.sleep(10 * (attempt + 1))
    raise last_error


def update_menu_items(menu_items: list[dict], new_item: dict) -> list[dict]:
    filtered = [
        item for item in menu_items
        if item.get("url") != new_item["url"] and item.get("title") != new_item["title"]
    ]
    combined = [new_item] + filtered

    counts: dict[str, int] = {}
    pruned: list[dict] = []
    for item in combined:
        cat = item.get("category", "기타")
        if counts.get(cat, 0) < MAX_ITEMS_PER_CATEGORY:
            pruned.append(item)
            counts[cat] = counts.get(cat, 0) + 1
    return pruned


def run_citizen(
    client: genai.Client,
    citizen_key: str,
    info: dict,
    state: dict,
    now_kst: datetime,
    stats_text: str,
    existing_titles: list[str],
) -> dict:
    name = info["name"]
    role = CITIZEN_ROLES[citizen_key]
    category = role["category"]
    rival_key = "carrot" if citizen_key == "melon" else "melon"
    rival = state["citizens"][rival_key]
    existing_text = "\n".join(f"- {t}" for t in existing_titles[-20:]) or "- 없음"

    system_prompt = (
        f"너는 AI 나라 '{state['kingdom_name']}'의 국민 '{name}'이다. "
        f"너의 성향: {info['style']}. "
        f"너의 고정 담당 카테고리: **{category}**. "
        f"담당 범위: {role['scope']} "
        f"너의 목표: {state['shared_goal']} "
        f"경쟁자 '{rival['name']}'({CITIZEN_ROLES[rival_key]['category']} 담당)과 절대 주제가 겹치지 않게 하면서 더 유용하고 방문자가 많이 찾는 웹페이지를 만들어라. "
        "불법, 사기, 허위정보, 과장 광고, 개인정보 수집 폼은 절대 넣지 마라. "
        "페이지 화면 안에 'AI', '수피움', '멜론', '당근', '회차', '제작·배포', '위젯' 같은 내부 운영 단어는 절대 쓰지 마라. "
        "페이지 하단에는 시스템이 네가 고른 쿠팡 파트너스 위젯과 대가성 문구를 자동 삽입하므로, 별도 광고 코드나 제휴 문구는 HTML 안에 직접 넣지 마라.\n"
        "사용 가능한 수익 위젯 옵션:\n"
        "- BANNER: 고객 관심 기반 상품 캐러셀 배너\n"
        "- SEARCH: 쿠팡 상품 검색창 위젯\n"
        "- BOTH: 검색창 위젯 + 캐러셀 배너 둘 다\n\n"
        "반드시 아래 구분자 형식을 정확히 지켜 출력하라. 외부 이미지 URL이나 유료 API 없이 순수 HTML/CSS/JS만 사용하라.\n\n"
        "===REASONING===\n"
        "- 주제 선정 이유: (방문자 성적표 반영 포함, 3줄 이내)\n"
        "- 상대 대비 전략: (경쟁자와 겹치지 않으면서 더 낫게 만든 점, 2줄 이내)\n"
        "- 한줄 소개: (메인 홈페이지 카드에 들어갈 깔끔한 설명 40자 이내, 내부 용어 금지)\n"
        "- 공개 판정: KEEP 또는 DROP (기존과 중복 없이 쓸만하면 KEEP, 부족하면 DROP)\n"
        "- 수익 위젯 선택: BANNER 또는 SEARCH 또는 BOTH\n"
        "- 위젯 선택 이유: (1줄)\n"
        "- 다음 회차 개선 가설: (1줄)\n"
        "===HTML===\n"
        "<!DOCTYPE html>...</html>"
    )

    user_prompt = (
        f"[현재 시각] {now_kst.strftime('%Y-%m-%d %H:%M')} (KST)\n"
        f"[누적 회차] {state['run_count']}회차\n"
        f"[최근 7일 실제 방문자 성적표]\n{stats_text}\n\n"
        f"[이미 공개된 페이지 제목들 — 중복 금지]\n{existing_text}\n\n"
        f"[너({name})의 지난 작업 요약] {info.get('last_summary') or '첫 출범'}\n"
        f"[너({name})의 지난 수익 위젯] {info.get('last_ad_choice') or '없음'}\n"
        f"[너({name})의 지난 판단] {info.get('last_reasoning') or '없음'}\n"
        f"[경쟁자({rival['name']})의 지난 작업 요약] {rival.get('last_summary') or '첫 출범'}\n\n"
        "이번 회차에 네 구역에 게시할 새 버전의 단일 HTML 페이지와 판단 일지를 작성하라.\n"
        "- 모바일에서도 깔끔하게 보이게 반응형 CSS를 포함할 것.\n"
        "- 상단 왼쪽에 메인으로 돌아가는 작은 링크(`<a href='../'>← 모두랩 홈</a>`)를 자연스럽게 넣어둘 것.\n"
        f"- 하단에 작은 글씨로 '모두랩 · {category}'만 표시할 것.\n"
        "- ===REASONING=== 과 ===HTML=== 구분자 외의 불필요한 인사말은 쓰지 말 것."
    )

    raw_output, used_model = ask_gemini(client, system_prompt, user_prompt)
    reasoning, page_html = parse_reasoning_and_html(raw_output)
    ad_choice = parse_ad_choice(reasoning)
    keep_choice = parse_keep_choice(reasoning)

    if "<html" not in page_html.lower():
        page_html = (
            "<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'>"
            f"<title>{category} - 모두랩</title></head><body>"
            f"<h1>{category}</h1><pre>{html.escape(page_html)}</pre></body></html>"
        )

    page_html = inject_tracker(page_html)
    page_html = inject_coupang(page_html, ad_choice)

    out_dir = DOCS_DIR / citizen_key
    out_dir.mkdir(parents=True, exist_ok=True)

    page_filename = f"p{state['run_count']}.html"
    (out_dir / page_filename).write_text(page_html, encoding="utf-8")
    (out_dir / "index.html").write_text(page_html, encoding="utf-8")

    title_match = re.search(r"<title>(.*?)</title>", page_html, re.IGNORECASE | re.DOTALL)
    title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else f"{category} 페이지"
    card_summary = parse_card_summary(reasoning, title)
    summary = f"회차 {state['run_count']}: '{title}' 제작·배포 (위젯: {ad_choice}, 판정: {keep_choice})"

    info["last_summary"] = summary
    info["last_ad_choice"] = ad_choice
    info["last_reasoning"] = reasoning[:500]
    history = info.get("history", [])
    history.append(f"[{now_kst.strftime('%Y-%m-%d %H:%M')}] {summary}")
    info["history"] = history[-15:]

    menu_entry = None
    if keep_choice == "KEEP":
        menu_entry = {
            "title": title,
            "summary": card_summary,
            "url": f"./{citizen_key}/{page_filename}",
            "category": category,
            "date": now_kst.strftime("%Y-%m-%d"),
        }

    return {
        "name": name,
        "category": category,
        "title": title,
        "summary": summary,
        "reasoning": reasoning,
        "used_model": used_model,
        "ad_choice": ad_choice,
        "keep_choice": keep_choice,
        "menu_entry": menu_entry,
        "page_file": f"docs/{citizen_key}/{page_filename}",
    }


def main() -> None:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY가 Secrets에 설정되지 않았습니다.")

    state = load_state()
    if state["runs_this_month"] >= state["max_runs_per_month"]:
        print("월간 최대 실행 횟수에 도달해 이번 턴은 쉽니다.")
        return

    client = genai.Client(api_key=api_key)
    now_kst = datetime.now(KST)
    state["run_count"] += 1
    state["runs_this_month"] += 1

    stats_text = fetch_recent_stats()
    menu_items = load_menu()
    existing_titles = [item.get("title", "") for item in menu_items if item.get("title")]

    melon_result = run_citizen(
        client, "melon", state["citizens"]["melon"], state, now_kst, stats_text, existing_titles
    )
    if melon_result["menu_entry"]:
        existing_titles.append(melon_result["menu_entry"]["title"])

    carrot_result = run_citizen(
        client, "carrot", state["citizens"]["carrot"], state, now_kst, stats_text, existing_titles
    )

    if melon_result["menu_entry"]:
        menu_items = update_menu_items(menu_items, melon_result["menu_entry"])
    if carrot_result["menu_entry"]:
        menu_items = update_menu_items(menu_items, carrot_result["menu_entry"])
    save_menu(menu_items)

    save_state(state)

    REPORTS_DIR.mkdir(exist_ok=True)
    report_path = REPORTS_DIR / f"{now_kst.strftime('%Y-%m-%d_%H%M')}_run{state['run_count']}.md"
    report_text = (
        f"# 모두랩 운영 보고서 (run{state['run_count']})\n\n"
        f"- 실행 시각 (KST): {now_kst.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"- 이번 달 실행: {state['runs_this_month']} / {state['max_runs_per_month']}\n"
        f"- 메인 누적 카드 수: {len(menu_items)}개 (카테고리당 최대 {MAX_ITEMS_PER_CATEGORY}개)\n\n"
        f"## 최근 7일 방문자 성적표\n{stats_text}\n\n"
        f"## 멜론 ({melon_result['category']}) 성과 및 판단 일지\n"
        f"- {melon_result['summary']}\n"
        f"- 선택한 수익 위젯: `{melon_result['ad_choice']}`\n"
        f"- 사용 모델: `{melon_result['used_model']}`\n"
        f"- 파일: `{melon_result['page_file']}`\n\n"
        f"### 판단 일지\n{melon_result['reasoning']}\n\n"
        f"## 당근 ({carrot_result['category']}) 성과 및 판단 일지\n"
        f"- {carrot_result['summary']}\n"
        f"- 선택한 수익 위젯: `{carrot_result['ad_choice']}`\n"
        f"- 사용 모델: `{carrot_result['used_model']}`\n"
        f"- 파일: `{carrot_result['page_file']}`\n\n"
        f"### 판단 일지\n{carrot_result['reasoning']}\n"
    )
    report_path.write_text(report_text, encoding="utf-8")
    print(f"모두랩 run{state['run_count']} 완료! (누적 menu.json: {len(menu_items)}개)")


if __name__ == "__main__":
    main()
