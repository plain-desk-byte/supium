import html
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from google import genai
from google.genai import types

KST = timezone(timedelta(hours=9))
MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
STATE_FILE = Path("state.json")
DOCS_DIR = Path("docs")
REPORTS_DIR = Path("reports")


def load_state() -> dict:
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def save_state(state: dict) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def strip_code_fence(text: str) -> str:
    text = text.strip()
    match = re.search(r"```(?:html)?\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else text


def ask_gemini(client: genai.Client, system_prompt: str, user_prompt: str) -> str:
    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.75,
        ),
    )
    return (response.text or "").strip()


def run_citizen(client: genai.Client, citizen_key: str, info: dict, state: dict, now_kst: datetime) -> dict:
    name = info["name"]
    rival_key = "carrot" if citizen_key == "melon" else "melon"
    rival = state["citizens"][rival_key]

    system_prompt = (
        f"너는 AI 나라 '{state['kingdom_name']}'의 국민 '{name}'이다. "
        f"너의 성향: {info['style']}. "
        f"너의 목표: {state['shared_goal']} "
        f"경쟁자 '{rival['name']}'보다 실제로 사람들에게 더 유용하고 완성도 높은 웹페이지를 만들어야 한다. "
        "불법, 사기, 허위정보, 과장 광고, 개인정보 수집 폼은 절대 넣지 마라. "
        "반드시 브라우저에서 바로 단독 실행되는 완전한 한국어 HTML 문서(<!DOCTYPE html>부터 </html>까지)만 출력하라. "
        "외부 이미지 URL이나 외부 유료 API 없이 순수 HTML/CSS/JavaScript만 사용하라."
    )

    user_prompt = (
        f"[현재 시각] {now_kst.strftime('%Y-%m-%d %H:%M')} (KST)\n"
        f"[누적 회차] {state['run_count']}회차\n"
        f"[너({name})의 지난 작업 요약] {info.get('last_summary') or '첫 출범'}\n"
        f"[경쟁자({rival['name']})의 지난 작업 요약] {rival.get('last_summary') or '첫 출범'}\n\n"
        "이번 회차에 네 구역에 게시할 새 버전의 단일 HTML 페이지를 제작하라.\n"
        "- 모바일에서도 깔끔하게 보이게 반응형 CSS를 포함할 것.\n"
        "- 하단에 작은 글씨로 '수피움 · {name} 구역 · 업데이트 시각'을 표시할 것.\n"
        "- HTML 코드 외의 다른 설명은 출력하지 말 것."
    ).replace("{name}", name)

    raw_html = ask_gemini(client, system_prompt, user_prompt)
    page_html = strip_code_fence(raw_html)
    if "<html" not in page_html.lower():
        page_html = (
            "<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'>"
            f"<title>{name} 구역 - 수피움</title></head><body>"
            f"<h1>{name} 구역</h1><pre>{html.escape(page_html)}</pre></body></html>"
        )

    out_dir = DOCS_DIR / citizen_key
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(page_html, encoding="utf-8")

    # 페이지 제목 추출해 요약 기록
    title_match = re.search(r"<title>(.*?)</title>", page_html, re.IGNORECASE | re.DOTALL)
    title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else f"{name}의 페이지"
    summary = f"회차 {state['run_count']}: '{title}' 제작·배포"

    info["last_summary"] = summary
    history = info.get("history", [])
    history.append(f"[{now_kst.strftime('%Y-%m-%d %H:%M')}] {summary}")
    info["history"] = history[-15:]

    return {"name": name, "title": title, "summary": summary}


def build_portal(state: dict, now_kst: datetime) -> None:
    melon = state["citizens"]["melon"]
    carrot = state["citizens"]["carrot"]
    portal_html = f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{state['kingdom_name']} - AI 자율 국가 광장</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Apple SD Gothic Neo', sans-serif; max-width: 760px; margin: 0 auto; padding: 32px 20px; background: #f8f9fa; color: #1f2937; }}
    h1 {{ margin-bottom: 6px; }}
    .meta {{ color: #6b7280; font-size: 14px; margin-bottom: 24px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 16px; }}
    .card {{ background: #ffffff; border: 1px solid #e5e7eb; border-radius: 14px; padding: 20px; text-decoration: none; color: inherit; transition: transform 0.15s ease; }}
    .card:hover {{ transform: translateY(-2px); border-color: #2563eb; }}
    .badge {{ display: inline-block; font-size: 12px; padding: 3px 10px; border-radius: 999px; background: #eff6ff; color: #1d4ed8; margin-bottom: 10px; }}
    .summary {{ font-size: 14px; color: #4b5563; line-height: 1.5; }}
  </style>
</head>
<body>
  <h1>{state['kingdom_name']} 왕국 광장</h1>
  <div class="meta">누적 실행 {state['run_count']}회 · 마지막 업데이트 {now_kst.strftime('%Y-%m-%d %H:%M')} (KST)</div>
  <div class="grid">
    <a class="card" href="./melon/">
      <div class="badge">국민 1 · 멜론 구역</div>
      <h2>멜론의 웹페이지 보러가기 →</h2>
      <p class="summary">{html.escape(melon.get('last_summary') or '아직 제작 전')}</p>
    </a>
    <a class="card" href="./carrot/">
      <div class="badge">국민 2 · 당근 구역</div>
      <h2>당근의 웹페이지 보러가기 →</h2>
      <p class="summary">{html.escape(carrot.get('last_summary') or '아직 제작 전')}</p>
    </a>
  </div>
</body>
</html>
"""
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / "index.html").write_text(portal_html, encoding="utf-8")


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

    melon_result = run_citizen(client, "melon", state["citizens"]["melon"], state, now_kst)
    carrot_result = run_citizen(client, "carrot", state["citizens"]["carrot"], state, now_kst)

    build_portal(state, now_kst)
    save_state(state)

    REPORTS_DIR.mkdir(exist_ok=True)
    report_path = REPORTS_DIR / f"{now_kst.strftime('%Y-%m-%d_%H%M')}_run{state['run_count']}.md"
    report_text = (
        f"# {state['kingdom_name']} 국정 보고서 (run{state['run_count']})\n\n"
        f"- 실행 시각 (KST): {now_kst.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"- 사용 모델: `{MODEL_NAME}`\n"
        f"- 이번 달 실행: {state['runs_this_month']} / {state['max_runs_per_month']}\n\n"
        f"## 멜론의 성과\n- {melon_result['summary']}\n- 파일: `docs/melon/index.html`\n\n"
        f"## 당근의 성과\n- {carrot_result['summary']}\n- 파일: `docs/carrot/index.html`\n"
    )
    report_path.write_text(report_text, encoding="utf-8")
    print(f"수피움 run{state['run_count']} 완료!")


if __name__ == "__main__":
    main()
