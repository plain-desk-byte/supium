import os
import re
import json
import time
import random
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from datetime import datetime, timezone, timedelta
from google import genai

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
THREADS_USER_ID = os.environ.get("THREADS_USER_ID", "").strip()
THREADS_ACCESS_TOKEN = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()

MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK_MODELS = [MODEL_NAME, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]

HOME_URL = "https://plain-desk-byte.github.io/supium/"
IMAGES_BASE_URL = "https://plain-desk-byte.github.io/supium/images"
TEST_DIR = Path("docs/test")
STATE_PATH = Path("threads_state.json")

KST = timezone(timedelta(hours=9))
WEEKDAYS_KO = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]

PERSONA_RULE = """
[작성자 페르소나 - 절대 준수]
- 30대 초반 미혼·솔로 한국 여성.
- 말투: 친근하고 솔직한 반말/해요체 혼용 스레드 감성 (1~4줄로 짧고 읽기 좋게).
- 절대 본인 얘기로 쓰면 안 되는 단어: 남편, 신랑, 와이프, 배우자, 결혼, 신혼, 시댁, 육아, 아이, 애기, 남자친구, 남친, 애인, 연인.
- 연인/배우자 관련 테스트를 소개할 때는 반드시 '친구 커플한테 보내줬더니', '직장동료가 해보더니', '아는 언니 얘기 듣다가'처럼 타인·제3자 시점으로만 쓸 것.
- 절대 노출 금지 내부 단어: 수피움, AI, 에이전트, 멜론, 당근, 국민 1, 국민 2.
"""

FALLBACK_TESTS = [
    {
        "file": "late-night-snack.html",
        "title": "내 '야식·폭식' 트리거 긴급 해독기",
        "desc": "밤 10시마다 무너지는 진짜 이유와 죄책감 0% 대체 간식 찾기",
    },
    {
        "file": "partner-anger.html",
        "title": "내 배우자/연인 '화 풀리는 버튼' 긴급 해독기",
        "desc": "성향별 사과 타이밍과 화해 팁 확인하기",
    },
]

IMAGE_POOLS = {
    8: [
        ("morning_1.png", "외출 전 거울 셀카, 단정한 겨울 스커트 코디"),
        ("morning_2.png", "따뜻한 아침 햇살 속 데일리 겨울룩 셀카"),
        ("morning_3.png", "깔끔한 메이크업과 겨울 스커트 코디"),
    ],
    14: [
        ("afternoon_1.png", "오후 카페 자연광 아래 겨울 데일리룩"),
        ("afternoon_2.png", "거울 셀카로 찍은 세련된 겨울 스커트 코디"),
        ("afternoon_3.png", "산뜻한 오후 분위기의 힙한 겨울룩"),
    ],
    20: [
        ("evening_1.png", "저녁 조명 아래 거울 셀카 겨울 스커트 코디"),
        ("evening_2.png", "퇴근/약속 후 감성적인 저녁 데일리룩"),
        ("evening_3.png", "아늑한 저녁 무드의 여성스러운 겨울 코디"),
    ],
    2: [
        (f"night_{i}.png", "새벽 편한 홈웨어/민낯 느낌의 아늑한 침실 셀카")
        for i in range(1, 10)
    ],
}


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
                return resp.text.strip()
        except Exception as e:
            last_err = e
            print(f"[warn] model={model} failed: {e}")
    raise RuntimeError(f"All models failed: {last_err}")


def extract_json(text: str) -> dict:
    m = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    raw = m.group(1).strip() if m else text.strip()
    try:
        return json.loads(raw)
    except Exception:
        m2 = re.search(r"\{.*\}", raw, re.DOTALL)
        if m2:
            return json.loads(m2.group(0))
        raise


def get_slot(now_kst: datetime) -> int:
    h = now_kst.hour
    if 5 <= h <= 10:
        return 8
    if 11 <= h <= 16:
        return 14
    if 17 <= h <= 22:
        return 20
    return 2


def pick_image(slot: int, day_seed: int) -> tuple[str | None, str]:
    outfit_slot = [8, 14, 20][day_seed % 3]
    use_night = (day_seed % 2 == 0)

    if slot == outfit_slot:
        pool = IMAGE_POOLS[slot]
        fname, desc = pool[day_seed % len(pool)]
        return f"{IMAGES_BASE_URL}/{fname}", desc
    if slot == 2 and use_night:
        pool = IMAGE_POOLS[2]
        fname, desc = pool[(day_seed // 2) % len(pool)]
        return f"{IMAGES_BASE_URL}/{fname}", desc
    return None, ""


def discover_tests() -> list[dict]:
    tests = []
    if TEST_DIR.exists():
        for f in sorted(TEST_DIR.glob("*.html")):
            try:
                content = f.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            tm = re.search(r"<title[^>]*>(.*?)</title>", content, re.DOTALL | re.IGNORECASE)
            title = re.sub(r"\s+", " ", tm.group(1)).strip() if tm else f.stem
            title = re.sub(r"\s*[|\-–—]\s*(모두랩|수피움).*$", "", title).strip()

            dm = re.search(
                r'<meta[^>]*name=["\']description["\'][^>]*content=["\'](.*?)["\']',
                content,
                re.DOTALL | re.IGNORECASE,
            )
            desc = re.sub(r"\s+", " ", dm.group(1)).strip() if dm else ""
            # 홍보 글이 테스트 내용 자체로 이야기할 수 있도록 실제 질문과 결과 문구를 함께 읽습니다.
            questions = []
            for part in re.split(r'\bq:\s*(?=")', content)[1:]:
                q = re.match(r'"((?:[^"\\]|\\.)*)"', part)
                options = re.findall(r'\btext:\s*"((?:[^"\\]|\\.)*)"', part)[:4]
                if q:
                    questions.append(f"{q.group(1)} (보기: {', '.join(options)})".replace('\\"', '"'))
            results = re.findall(r'\btagline:\s*"((?:[^"\\]|\\.)*)"', content)
            tests.append({"file": f.name, "title": title, "desc": desc, "questions": questions, "results": results})

    return tests if tests else FALLBACK_TESTS


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"last_test": "", "recent_tests": []}


def save_state(state: dict):
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def choose_test_without_consecutive_repeat(tests: list[dict], state: dict) -> dict:
    last_file = state.get("last_test", "")
    if len(tests) >= 2:
        candidates = [t for t in tests if t["file"] != last_file]
        if candidates:
            recent = state.get("recent_tests", [])
            least_used = sorted(
                candidates,
                key=lambda t: (recent[-10:].count(t["file"]), random.random()),
            )
            return least_used[0]
    return random.choice(tests)


def resolve_user_id() -> str:
    qs = urllib.parse.urlencode({"fields": "id,username", "access_token": THREADS_ACCESS_TOKEN})
    url = f"https://graph.threads.net/v1.0/me?{qs}"
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            uid = str(data.get("id") or "").strip()
            if uid:
                return uid
    except Exception as e:
        print(f"[warn] /me lookup failed, falling back to THREADS_USER_ID: {e}")
    return THREADS_USER_ID


def threads_api_post(path: str, data: dict) -> dict:
    url = f"https://graph.threads.net/v1.0/{path.lstrip('/')}"
    encoded = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Threads API HTTP {e.code}: {body}")


def publish_threads_post(user_id: str, text: str, image_url: str | None = None, reply_to_id: str | None = None) -> str:
    payload = {
        "access_token": THREADS_ACCESS_TOKEN,
        "text": text,
    }
    if reply_to_id:
        payload["reply_to_id"] = reply_to_id
    if image_url:
        payload["media_type"] = "IMAGE"
        payload["image_url"] = image_url
        # 사진은 모두 AI로 만든 이미지라 'AI로 만듦' 표시가 꼭 필요합니다. 지우지 마세요.
        payload["is_made_with_ai"] = "true"
    else:
        payload["media_type"] = "TEXT"

    created = threads_api_post(f"{user_id}/threads", payload)
    creation_id = created.get("id")
    if not creation_id:
        raise RuntimeError(f"Failed to create Threads container: {created}")

    time.sleep(4 if image_url else 2)

    published = threads_api_post(
        f"{user_id}/threads_publish",
        {
            "access_token": THREADS_ACCESS_TOKEN,
            "creation_id": creation_id,
        },
    )
    post_id = published.get("id")
    if not post_id:
        raise RuntimeError(f"Failed to publish Threads post: {published}")
    return post_id


def sanitize_post(text: str) -> str:
    text = text.strip().strip('"').strip("'")
    for bad in ["수피움", "에이전트", "멜론", "당근"]:
        text = text.replace(bad, "")
    return text.strip()


# 홍보 글 첫 줄. 내 사이트를 내가 소개한다는 사실을 밝힙니다. 지우지 마세요.
# 쿠팡 파트너스 문구는 상품 링크가 있는 사이트 안에 표시합니다(스레드 글에는 상품을 언급하지 않습니다).
OWNER_LINE = "내가 만든 심리테스트 올려둘게 ✍️"
# 가상 인물 사진이 붙는 홍보 글에만 추가합니다(공정위 추천보증 심사지침).
VIRTUAL_PERSON_LINE = "(가상인물 포함)"

# 지어낸 후기로 읽힐 수 있는 표현. 하나라도 있으면 기본 문구로 바꿉니다.
FAKE_REVIEW_PATTERN = re.compile(
    r"해\s?봤|해\s?보니|써\s?봤|소름|더니|더라|대박|내 친구|친구가|친구 커플|지인|동료|아는 언니"
)


def build_promo_copy(client, test_item: dict, img_desc: str = "") -> tuple[str, str]:
    photo_note = f"함께 올리는 사진 분위기: {img_desc}" if img_desc else "사진 없이 텍스트만 올리는 글입니다."
    prompt = f"""당신은 스레드(Threads) 계정의 캐릭터입니다: 30대 초반, 솔로, 솔직하고 친근한 말투.
이 캐릭터의 말투로 우리 사이트의 테스트를 소개하는 글을 쓰세요.
{photo_note}

[소개할 테스트]
- 제목: {test_item['title']}
- 설명: {test_item['desc']}
- 실제 질문과 보기: {" / ".join(test_item.get("questions", []))}
- 실제 결과 유형: {" / ".join(test_item.get("results", []))}

[작성 규칙]
- 테스트 자체를 소재로 쓰세요. 위의 실제 질문 하나와 보기를 번호로 적어 댓글로 고르게 하거나, 결과 유형 하나를 골라 "이런 사람 있지?" 하고 말을 거세요.
- 위에 없는 질문이나 결과를 지어내지 마세요.
- 댓글로 자기 답이나 결과를 말하고 싶어지게 끝내세요.
- 절대 금지: 직접 해봤다는 후기, 친구·지인·동료의 반응, 지어낸 경험담, 이용자 수나 정확도 같은 근거 없는 주장.
- 쿠팡이나 상품 이야기는 쓰지 말고, 광고가 아니라고 주장하지도 마세요.
- "내가 만든 테스트"라는 첫 줄이 따로 붙으니 반복하지 마세요.
- 반말과 해요체를 섞은 수다 떠는 말투로 짧게(보기 포함 7줄 이내). URL과 해시태그는 넣지 마세요.
- 본문만 출력하세요.
"""
    body = sanitize_post(generate_with_fallback(client, prompt))
    body = re.sub(r"https?://\S+", "", body).strip()
    if not body or FAKE_REVIEW_PATTERN.search(body):
        print("[info] Promo copy replaced with the default text (review-like wording).")
        body = f"{test_item['title']}\n{test_item['desc']}\n재미로 가볍게 해보세요. 어떤 결과가 나왔는지 댓글로 알려주세요!"

    first_line = f"{VIRTUAL_PERSON_LINE} {OWNER_LINE}" if img_desc else OWNER_LINE
    main_post = f"{first_line}\n\n{body[:380].rstrip()}"
    reply_text = f"테스트는 여기에서 할 수 있어요.\n{HOME_URL}"
    return main_post, reply_text


def build_casual_copy(client, slot: int, weekday_ko: str, is_weekend: bool, img_desc: str) -> str:
    slot_mood = {
        8: "아침 8시 상쾌한 인사·기상·하루 시작 일상",
        14: "오후 2시 나른한 오후·커피·간식·일상 수다",
        2: "새벽 2시 감성·잠 안 오는 밤·소소한 생각",
    }[slot]
    weekend_rule = (
        "오늘은 주말입니다. 출근, 회사, 업무, 회의, 야근, 퇴근 같은 직장 단어를 절대 쓰지 마세요."
        if is_weekend
        else "오늘은 평일입니다. 자연스러운 평일 감성으로 쓰세요."
    )
    photo_note = f"함께 올리는 사진 분위기: {img_desc}" if img_desc else "사진 없이 텍스트만 올리는 글입니다."

    prompt = f"""당신은 스레드(Threads) 계정 운영자입니다.
시간대: {weekday_ko} {slot_mood}
{weekend_rule}
{photo_note}
{PERSONA_RULE}

[작성 규칙]
- 100% 순수 일상 글만 작성하세요.
- URL, 링크, 모두랩, 테스트 홍보, 광고성 문구 절대 금지.
- 댓글을 자연스럽게 달고 싶어지는 가벼운 공감 질문으로 마무리하세요.
- 2~4줄로 짧고 자연스럽게 작성하세요.
- 해시태그 없이 본문만 출력하세요.
"""
    text = generate_with_fallback(client, prompt)
    text = sanitize_post(text)
    text = re.sub(r"https?://\S+", "", text).strip()
    return text


def main():
    if not GEMINI_API_KEY or not THREADS_ACCESS_TOKEN:
        raise RuntimeError("Required secrets (GEMINI_API_KEY, THREADS_ACCESS_TOKEN) are missing")

    user_id = resolve_user_id()
    if not user_id:
        raise RuntimeError("Could not resolve Threads user ID")

    now_kst = datetime.now(KST)
    slot = get_slot(now_kst)
    weekday_idx = now_kst.weekday()
    weekday_ko = WEEKDAYS_KO[weekday_idx]
    is_weekend = weekday_idx >= 5
    day_seed = now_kst.toordinal()

    image_url, img_desc = pick_image(slot, day_seed)
    client = genai.Client(api_key=GEMINI_API_KEY)

    print(f"[info] KST={now_kst.strftime('%Y-%m-%d %H:%M')} ({weekday_ko}), slot={slot}, image={'YES' if image_url else 'NO'}")

    if slot == 20:
        state = load_state()
        tests = discover_tests()
        chosen = choose_test_without_consecutive_repeat(tests, state)
        print(f"[info] Promo test chosen: {chosen['file']} (prev={state.get('last_test')}, total_tests={len(tests)})")

        main_post, reply_text = build_promo_copy(client, chosen, img_desc)
        main_id = publish_threads_post(user_id, main_post, image_url=image_url)
        print(f"[ok] Published 1/2 promo post: {main_id}")

        time.sleep(3)
        reply_id = publish_threads_post(user_id, reply_text, image_url=None, reply_to_id=main_id)
        print(f"[ok] Published 2/2 reply post: {reply_id}")

        state["last_test"] = chosen["file"]
        recent = list(state.get("recent_tests", []))
        recent.append(chosen["file"])
        state["recent_tests"] = recent[-20:]
        state["last_promo_date"] = now_kst.strftime("%Y-%m-%d")
        save_state(state)
    else:
        casual_text = build_casual_copy(client, slot, weekday_ko, is_weekend, img_desc)
        post_id = publish_threads_post(user_id, casual_text, image_url=image_url)
        print(f"[ok] Published casual post (slot={slot}): {post_id}")


if __name__ == "__main__":
    main()
