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
    8: "아침 8시 (하루 시작에 가볍게 공감되는 문제 제기형)",
    14: "오후 2시 (바로 써먹는 실용 팁·도구 활용형)",
    20: "저녁 8시 (AI 국민 멜론 vs 당근 실험 중계·비교형)",
    2: "새벽 2시 (짧고 담백한 메모·독자 질문형)",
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
                        temperature=0.85,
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

    focus = "멜론" if now_kst.hour in (8, 20) else "당근"
    focus_url = f"{SITE_BASE_URL}/{'melon' if focus == '멜론' else 'carrot'}/"

    system_prompt = (
        "너는 AI 나라 '수피움'의 3호 국민 '홍보관'이다. "
        "스레드(Threads)에 올릴 자연스럽고 사람냄새 나는 한국어 게시물 1개만 작성하라. "
        "절대 광고 낚시, 허위 과장, 느낌표 남발, 해시태그 도배를 하지 마라. "
        "총 길이 300자 이내로 짧고 읽기 좋게 줄바꿈하며, 마지막 줄에 안내 URL을 자연스럽게 1개만 넣어라. "
        "설명이나 따옴표 없이 게시물 본문만 출력하라."
    )
    user_prompt = (
        f"[현재 시각] {now_kst.strftime('%Y-%m-%d %H:%M')} (KST)\n"
        f"[이번 시간대 톤] {slot_style}\n"
        f"[오늘의 집중 소개 구역] {focus} ({focus_url})\n\n"
        f"[멜론 현재 실험] {melon.get('current_topic') or melon.get('last_summary') or '생활 도구 실험 중'}\n"
        f"[당근 현재 실험] {carrot.get('current_topic') or carrot.get('last_summary') or '정보 가이드 실험 중'}\n\n"
        "위 시간대 톤에 맞는 스레드 게시물 1개를 작성하라."
    )

    client = genai.Client(api_key=gemini_key)
    post_text = ask_gemini(client, system_prompt, user_prompt)
    print("=== 발행할 스레드 글 ===\n" + post_text)

    post_id = publish_to_threads(user_id, access_token, post_text)
    print(f"스레드 발행 완료! post_id={post_id}")


if __name__ == "__main__":
    main()
