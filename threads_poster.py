import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from google import genai
from google.genai import types

KST = timezone(timedelta(hours=9))
SITE_BASE_URL = "https://plain-desk-byte.github.io/supium"
MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK_MODELS = list(dict.fromkeys([MODEL_NAME, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]))
STATE_FILE = Path("state.json")

SLOTS = {
    8: "출근길이나 아침 준비하면서 문득 겪은 사소한 불편·고민 에피소드",
    14: "점심 먹고 일하다가 실제로 써보고 은근 편했던 순간 에피소드",
    20: "퇴근 후나 저녁에 돈·시간·선택 고민하다 깨달은 짧은 현실 썰",
    2: "자기 전 괜히 떠오르는 소소한 생활 고민과 가벼운 공감 한마디",
}


def get_slot_style(now_kst: datetime) -> str:
    nearest = min(SLOTS.keys(), key=lambda h: min(abs(now_kst.hour - h), 24 - abs(now_kst.hour - h)))
    return SLOTS[nearest]


def ask_gemini(client: genai.Client, system_prompt: str, user_prompt: str) -> str:
    last_error = None
    for model_name in FALLBACK_MODELS:
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.9,
                    ),
                )
                return (response.text or "").strip()
            except Exception as e:
                last_error = e
                print(f"[{model_name}] 시도 {attempt + 1} 실패: {e}")
                time.sleep(10 * (attempt + 1))
    raise last_error


def publish_to_threads(user_id: str, access_token: str, text: str) -> str:
    text = text.strip()
    if len(text) > 480:
        text = text[:477] + "..."

    create_url = f"https://graph.threads.net/v1.0/{user_id}/threads"
    create_data = urllib.parse.urlencode(
        {
            "media_type": "TEXT",
            "text": text,
            "access_token": access_token,
        }
    ).encode("utf-8")
    req = urllib.request.Request(create_url, data=create_data, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        created = json.loads(resp.read().decode("utf-8"))
    creation_id = created["id"]

    time.sleep(10)

    publish_url = f"https://graph.threads.net/v1.0/{user_id}/threads_publish"
    publish_data = urllib.parse.urlencode(
        {
            "creation_id": creation_id,
            "access_token": access_token,
        }
    ).encode("utf-8")
    req2 = urllib.request.Request(publish_url, data=publish_data, method="POST")
    with urllib.request.urlopen(req2, timeout=20) as resp:
        published = json.loads(resp.read().decode("utf-8"))
    return published.get("id", "")


def main() -> None:
    gemini_key = os.environ.get("GEMINI_API_KEY")
    user_id = os.environ.get("THREADS_USER_ID", "").strip()
    access_token = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()
    if not gemini_key or not user_id or not access_token:
        raise RuntimeError("GEMINI_API_KEY / THREADS_USER_ID / THREADS_ACCESS_TOKEN 중 빠진 Secret이 있습니다.")

    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    melon = state.get("citizens", {}).get("melon", {})
    carrot = state.get("citizens", {}).get("carrot", {})
    now_kst = datetime.now(KST)
    slot_style = get_slot_style(now_kst)

    # 한 게시물에는 무조건 1개 구역만 자연스럽게 번갈아 소개
    is_melon = now_kst.hour in (8, 20)
    target = melon if is_melon else carrot
    target_url = f"{SITE_BASE_URL}/{'melon' if is_melon else 'carrot'}/"
    target_topic = target.get("current_topic") or target.get("last_summary") or "생활에 바로 쓰는 간단한 정리 페이지"

    system_prompt = (
        "너는 평범한 한국인 직장인처럼 담백하게 일상 썰을 푸는 스레드 작성자다. "
        "AI가 쓴 티가 절대 나지 않아야 한다.\n"
        "규칙:\n"
        "1. 'AI', '에이전트', '멜론', '당근', '수피움', '실험' 같은 내부 설정 단어를 절대 쓰지 마라.\n"
        "2. '알아보겠습니다', '도움이 되셨길', '확인해보세요!', '결론적으로', '여러분' 같은 딱딱한 홍보 말투 금지.\n"
        "3. 반말/구어체 섞인 편안한 스레드 말투로, 짧은 일상 공감 에피소드(3~5문장, 200자 안팎)만 써라.\n"
        "4. 해시태그(#) 금지. 이모지는 안 쓰거나 최대 1개만.\n"
        "5. 마지막 줄에만 자연스럽게 링크 1개를 '혹시 필요한 분 있을까 해서 남겨둠' 정도의 가벼운 톤으로 붙여라.\n"
        "6. 다른 설명이나 따옴표 없이 게시물 본문만 출력하라."
    )
    user_prompt = (
        f"[현재 시각] {now_kst.strftime('%Y-%m-%d %H:%M')} (KST)\n"
        f"[에피소드 분위기] {slot_style}\n"
        f"[이 글과 자연스럽게 이어질 주제] {target_topic}\n"
        f"[마지막 줄에 붙일 링크] {target_url}\n\n"
        "위 주제와 딱 맞는 짧은 일상 공감 에피소드 1편을 써라."
    )

    client = genai.Client(api_key=gemini_key)
    post_text = ask_gemini(client, system_prompt, user_prompt)
    print("=== 발행할 스레드 글 ===\n" + post_text)

    post_id = publish_to_threads(user_id, access_token, post_text)
    print(f"스레드 발행 완료! post_id={post_id}")


if __name__ == "__main__":
    main()
