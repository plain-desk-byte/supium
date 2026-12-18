import json
import os
import time
import urllib.error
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
    8: "아침에 일어나기 싫어서 찡얼대듯 가볍고 장난스럽게 던지는 톤",
    14: "점심 먹고 나른해서 딴짓하다가 친한 언니·친구한테 수다 떠는 톤",
    20: "저녁에 폰 만지작거리다 꽂혀서 살짝 신나게 말하는 톤",
    2: "새벽에 잠 안 와서 혼잣말처럼 귀엽고 엉뚱하게 툭 남기는 톤",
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
                        temperature=1.0,
                    ),
                )
                return (response.text or "").strip()
            except Exception as e:
                last_error = e
                print(f"[{model_name}] 시도 {attempt + 1} 실패: {e}")
                time.sleep(10 * (attempt + 1))
    raise last_error


def http_json(url: str, data: dict | None = None, method: str = "GET") -> dict:
    encoded = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=encoded, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"[Threads API 오류 {e.code}] URL={url}\n응답={body}")
        raise


def get_threads_user_id(access_token: str, fallback_user_id: str) -> str:
    me_url = f"https://graph.threads.net/v1.0/me?fields=id,username&access_token={urllib.parse.quote(access_token)}"
    try:
        me = http_json(me_url)
        print(f"Threads 계정 확인 완료: username={me.get('username')}, id={me.get('id')}")
        return str(me["id"])
    except Exception:
        if fallback_user_id:
            return fallback_user_id
        raise


def publish_to_threads(user_id: str, access_token: str, text: str) -> str:
    text = text.strip()
    if len(text) > 480:
        text = text[:477] + "..."

    create_url = f"https://graph.threads.net/v1.0/{user_id}/threads"
    created = http_json(
        create_url,
        data={
            "media_type": "TEXT",
            "text": text,
            "access_token": access_token,
        },
        method="POST",
    )
    creation_id = created["id"]
    print(f"컨테이너 생성 완료: {creation_id}")

    time.sleep(10)

    publish_url = f"https://graph.threads.net/v1.0/{user_id}/threads_publish"
    published = http_json(
        publish_url,
        data={
            "creation_id": creation_id,
            "access_token": access_token,
        },
        method="POST",
    )
    return published.get("id", "")


def main() -> None:
    gemini_key = os.environ.get("GEMINI_API_KEY")
    raw_user_id = os.environ.get("THREADS_USER_ID", "").strip()
    access_token = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()
    if not gemini_key or not access_token:
        raise RuntimeError("GEMINI_API_KEY 또는 THREADS_ACCESS_TOKEN이 비어 있습니다.")

    user_id = get_threads_user_id(access_token, raw_user_id)

    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    melon = state.get("citizens", {}).get("melon", {})
    carrot = state.get("citizens", {}).get("carrot", {})
    now_kst = datetime.now(KST)
    slot_style = get_slot_style(now_kst)

    is_melon = now_kst.hour in (8, 20)
    target = melon if is_melon else carrot
    target_url = f"{SITE_BASE_URL}/{'melon' if is_melon else 'carrot'}/"
    target_topic = target.get("current_topic") or target.get("last_summary") or "생활에 바로 쓰는 간단한 정리 페이지"

    system_prompt = (
        "너는 요즘 한국 스레드에서 수다 떨듯 올리는 20대 여성 유저다. "
        "발랄하고 장난스럽지만 억지 애교는 없는, 진짜 여자 친구한테 카톡 보내는 것처럼 자연스러운 말투로 쓴다.\n\n"
        "절대 금지:\n"
        "- 'AI', '에이전트', '멜론', '당근', '수피움', '실험', '프로젝트' 같은 내부 단어\n"
        "- '~임', '~함', '~셈', '현타', '때리다' 같은 투박하거나 남자 말투 같은 어미\n"
        "- '끄적거리다', '문득', '깨달았다', '살펴보다', '확인해보세요', '도움이 되셨길', '결론적으로', '여러분' 같은 딱딱하거나 올드한 말투\n"
        "- 해시태그(#), 따옴표, 이모지 남발(안 쓰거나 딱 1개만)\n"
        "- 긴 문장, 5줄 이상의 설명글\n\n"
        "스타일 규칙:\n"
        "- 총 3~4줄, 100~150자 내외로 짧고 가볍게 끊어서 줄바꿈\n"
        "- '~잖아', '~거든', '~인 거 있지', '~해봤는데', '~더라', '~뭐야 진짜', '아니 근데', 'ㅠㅠ', 'ㅋㅋ' 같은 부드럽고 장난스러운 구어체 사용\n"
        "- 마지막 줄에는 링크 1개만 깔끔하게 붙이기\n"
        "- 설명 없이 본문만 출력\n\n"
        "참고 말투 예시(내용 복붙 금지, 말투·리듬만 참고):\n"
        "예시 1)\n"
        "아니 진짜 이거 나만 이제 알았어?\n"
        "매번 머리로 대충 계산하다가 방금 돌려봤는데 생각보다 차이 커서 소름...ㅋㅋ\n"
        "궁금한 사람 한 번씩 눌러봐 은근 재밌어\n"
        "https://example.com/\n\n"
        "예시 2)\n"
        "아 오늘도 별생각 없이 찾다가 또 여기 들어왔잖아ㅠㅠ\n"
        "이거 만든 사람 누구야 진짜 귀찮음 싹 사라지네\n"
        "필요할 때 보려고 일단 저장해둠\n"
        "https://example.com/"
    )
    user_prompt = (
        f"[시간대 분위기] {slot_style}\n"
        f"[연결할 페이지 주제] {target_topic}\n"
        f"[마지막 줄 링크] {target_url}\n\n"
        "위 주제랑 자연스럽게 이어지는 장난스럽고 귀여운 요즘 스레드 글 1개만 써줘."
    )

    client = genai.Client(api_key=gemini_key)
    post_text = ask_gemini(client, system_prompt, user_prompt)
    print("=== 발행할 스레드 글 ===\n" + post_text)

    post_id = publish_to_threads(user_id, access_token, post_text)
    print(f"스레드 발행 완료! post_id={post_id}")


if __name__ == "__main__":
    main()
