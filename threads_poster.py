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

# 하루 3번(8시·14시·20시) 올리고, 테스트 홍보는 아래 시간에만 합니다.
PROMO_SLOT = 14

# 사진은 하루 1장, 한 번 올린 사진은 다시 쓰지 않습니다(threads_state.json의 used_images).
# 저녁(evening)과 밤(night) 사진은 모두 저녁 8시 글에 씁니다.
IMAGE_POOLS = {
    8: [
        ("morning_2.png", "따뜻한 아침 햇살 속 데일리 겨울룩 셀카"),
        ("morning_3.png", "깔끔한 메이크업과 겨울 스커트 코디"),
        ("morning_4.jpg", "아침 욕실 거울 셀카, 회색 니트 가디건"),
        ("morning_5.jpg", "눈발 날리는 흐린 거리, 검정 롱코트"),
    ],
    14: [
        ("afternoon_2.png", "거울 셀카로 찍은 세련된 겨울 스커트 코디"),
    ],
    20: [
        ("evening_2.png", "퇴근/약속 후 감성적인 저녁 데일리룩"),
        ("evening_4.jpg", "와인바 창가 거울 셀카, 화이트 와인 한 잔"),
        ("evening_7.jpg", "방 거울 셀카, 베이지 니트와 편한 반바지"),
        ("evening_8.jpg", "침대에서 이불을 코끝까지 덮은 모습"),
        ("evening_9.jpg", "침대에 앉은 거울 셀카, 흰 티셔츠 홈웨어"),
        ("night_5.png", "편한 홈웨어/민낯 느낌의 아늑한 침실 셀카"),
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
    return 20


# docs/images에 morning_4.png처럼 번호만 이어서 넣으면 자동으로 순서에 들어갑니다(png, jpg).
# 사진에 맞는 설명을 쓰려면 위 IMAGE_POOLS에 한 줄 추가하세요.
IMAGE_DIR = Path("docs/images")
NEW_IMAGE_INFO = {
    8: ("morning", "아침 분위기의 일상 사진"),
    14: ("afternoon", "오후 분위기의 일상 사진"),
    20: ("evening|night", "저녁 분위기의 아늑한 일상 사진"),
}


# 정해진 달에만 쓰는 사진입니다(크리스마스 트리·장식이 보이는 사진은 12월에만).
SEASONAL_IMAGES = {"evening_2.png": (12,)}


def get_image_pool(slot: int, month: int) -> list[tuple[str, str]]:
    pool = [(name, desc) for name, desc in IMAGE_POOLS[slot] if month in SEASONAL_IMAGES.get(name, (month,))]
    known = {name for name, _ in IMAGE_POOLS[slot]}
    prefix, desc = NEW_IMAGE_INFO[slot]
    found = []
    for f in IMAGE_DIR.glob("*_*"):
        m = re.fullmatch(rf"(?:{prefix})_(\d+)\.(png|jpg|jpeg)", f.name)
        if m and f.name not in known:
            found.append((int(m.group(1)), f.name))
    pool += [(name, desc) for _, name in sorted(found)]
    return [(name, desc) for name, desc in pool if (IMAGE_DIR / name).exists()]  # 지운 사진은 건너뜁니다.


def pick_image(slot: int, now: datetime, state: dict) -> tuple[str | None, str]:
    day = (now - timedelta(hours=5)).date()  # 저녁 글이 자정을 넘겨 늦게 올라가도 같은 날로 봅니다.
    used = set(state.get("used_images", []))
    # threads_state.json의 reserved_images에 "날짜 시간대": "파일 이름"을 적으면 그 글에 그 사진을 씁니다.
    reserved = state.get("reserved_images", {}).get(f"{day.isoformat()} {slot}")
    if reserved and reserved not in used and (IMAGE_DIR / reserved).exists():
        desc = {n: d for pool in IMAGE_POOLS.values() for n, d in pool}.get(reserved, NEW_IMAGE_INFO[slot][1])
        return f"{IMAGES_BASE_URL}/{reserved}", desc
    if state.get("last_image_date") == day.isoformat():
        return None, ""
    turn = day.toordinal() % 3
    # 아침·오후·저녁이 돌아가며 사진을 쓰고, 그 시간대에 새 사진이 없으면 다음 시간대가 씁니다.
    for s in ([8, 14, 20] * 2)[turn : turn + 3]:
        fresh = [item for item in get_image_pool(s, day.month) if item[0] not in used]
        if fresh:
            if s != slot:
                return None, ""
            fname, desc = fresh[0]
            return f"{IMAGES_BASE_URL}/{fname}", desc
    return None, ""


def mark_image_used(state: dict, image_url: str | None, now: datetime):
    if not image_url:
        return
    state.setdefault("used_images", []).append(image_url.rsplit("/", 1)[-1])
    state["last_image_date"] = (now - timedelta(hours=5)).date().isoformat()
    save_state(state)
    left = {s: len([n for n, _ in get_image_pool(s, now.month) if n not in state["used_images"]]) for s in (8, 14, 20)}
    print(f"[info] Photos left: morning={left[8]}, afternoon={left[14]}, evening={left[20]}, total={sum(left.values())}")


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
            cm = re.search(r'<meta name="created" content="([^"]+)"', content)
            created = cm.group(1) if cm else ""
            tests.append({"file": f.name, "title": title, "desc": desc, "created": created})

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


def choose_latest_test(tests: list[dict]) -> dict:
    # 가장 최근에 만든 테스트만 홍보합니다. 각 테스트의 <meta name="created"> 날짜(한국 시간)를 비교합니다.
    return max(tests, key=lambda t: t.get("created", ""))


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


def publish_reply_with_retry(user_id: str, text: str, reply_to_id: str) -> str:
    # 링크 댓글이 빠지면 홍보 글이 쓸모없어지므로, 실패하면 간격을 늘려가며 다시 시도합니다.
    for wait in (10, 30, 60, 0):
        try:
            return publish_threads_post(user_id, text, image_url=None, reply_to_id=reply_to_id)
        except Exception as e:
            if not wait:
                raise
            print(f"[warn] Reply failed, retrying in {wait}s: {e}")
            time.sleep(wait)


def sanitize_post(text: str) -> str:
    text = text.strip().strip('"').strip("'")
    for bad in ["수피움", "에이전트", "멜론", "당근"]:
        text = text.replace(bad, "")
    return text.strip()


# 기념일 글감. 매년 같은 날짜는 SPECIAL_DAYS에, 해마다 바뀌는 음력 명절은 LUNAR_DAYS에 적습니다.
SPECIAL_DAYS = {
    "01-01": "새해 첫날 (공휴일)", "02-13": "밸런타인데이 전날", "02-14": "밸런타인데이", "03-01": "삼일절 (공휴일)",
    "03-13": "화이트데이 전날", "03-14": "화이트데이", "04-01": "만우절", "04-14": "블랙데이 (솔로가 짜장면 먹는 날)",
    "05-05": "어린이날 (공휴일)", "05-08": "어버이날", "05-14": "로즈데이", "05-15": "스승의 날", "05-21": "부부의 날",
    "06-06": "현충일 (공휴일)", "06-14": "키스데이", "08-15": "광복절 (공휴일)", "10-03": "개천절 (공휴일)",
    "10-09": "한글날 (공휴일)", "10-31": "핼러윈", "11-10": "빼빼로데이 전날", "11-11": "빼빼로데이",
    "12-24": "크리스마스 이브", "12-25": "크리스마스 (공휴일)", "12-31": "한 해의 마지막 날",
}
LUNAR_DAYS = {
    "2027-02-07": "설날", "2027-02-21": "정월대보름", "2027-05-13": "부처님오신날", "2027-08-08": "칠석", "2027-09-15": "추석",
    "2028-01-27": "설날", "2028-02-10": "정월대보름", "2028-05-02": "부처님오신날", "2028-08-26": "칠석", "2028-10-03": "추석",
    "2029-02-13": "설날", "2029-02-27": "정월대보름", "2029-05-20": "부처님오신날", "2029-08-16": "칠석", "2029-09-22": "추석",
    "2030-02-03": "설날", "2030-02-17": "정월대보름", "2030-05-09": "부처님오신날", "2030-08-05": "칠석", "2030-09-12": "추석",
}
QUIET_DAYS = {"03-01", "06-06", "08-15"}


def special_day_name(now: datetime) -> str:
    lunar = LUNAR_DAYS.get(now.strftime("%Y-%m-%d"))
    if lunar:
        return f"{lunar} (공휴일)" if lunar in ("설날", "추석", "부처님오신날") else lunar
    for offset, word in ((1, "전날"), (-1, "다음 날")):  # 설날·추석은 앞뒤 하루도 연휴
        near = LUNAR_DAYS.get((now + timedelta(days=offset)).strftime("%Y-%m-%d"))
        if near in ("설날", "추석"):
            return f"{near} {word} (공휴일)"
    return SPECIAL_DAYS.get(now.strftime("%m-%d"), "")


def special_day_note() -> str:
    now = datetime.now(KST)
    name = special_day_name(now)
    if not name:
        return ""
    note = f"[오늘의 기념일: {name}]\n글의 주제를 반드시 이 날과 자연스럽게 연결하고, 이 날 이름이나 분위기가 본문에 드러나게 쓰세요."
    if "공휴일" in name:
        note += " 쉬는 날이므로 출근, 퇴근, 회사, 업무 이야기는 쓰지 마세요."
    if now.strftime("%m-%d") in QUIET_DAYS:
        note += " 뜻깊은 날이니 농담이나 연애 이야기와 엮지 말고 차분하게 쓰세요."
    return note


def build_promo_copy(client, test_item: dict, weekday_ko: str, is_weekend: bool, img_desc: str) -> tuple[str, str]:
    weekend_rule = (
        "오늘은 주말입니다. 출근, 회사, 업무, 회의, 야근, 퇴근 같은 직장 단어를 절대 쓰지 마세요."
        if is_weekend
        else "오늘은 평일입니다. 자연스러운 평일 오후 감성으로 쓰세요."
    )
    photo_note = f"함께 올리는 사진 분위기: {img_desc}" if img_desc else "사진 없이 텍스트만 올리는 글입니다."
    test_url = f"{HOME_URL}test/{test_item['file']}"  # 홈이 아니라 소개하는 테스트로 바로 연결

    prompt = f"""당신은 스레드(Threads) 계정 운영자입니다.
오늘 요일: {weekday_ko} 오후 2시
{weekend_rule}
{special_day_note()}
{photo_note}
{PERSONA_RULE}

[오늘 소개할 심리·테스트]
- 제목: {test_item['title']}
- 설명: {test_item['desc']}

[작성 규칙]
- 본글(main_post)에는 절대 URL이나 링크를 넣지 마세요.
- 본글은 진짜 내가 직접 해봤더니 소름 돋게 맞거나 도움됐다는 느낌, OR 친구·지인·직장동료가 해봤는데 잘 맞는다더라는 자연스러운 에피소드로 시작하세요.
- 광고 티 절대 내지 말고, 친구한테 수다 떨듯 3~5줄로 가볍게 작성하세요.
- 연인/배우자 테스트라면 무조건 친구 커플/지인/동료 얘기로 푸세요 (본인은 솔로!).
- 해시태그 0~2개 이내(또는 생략).
- 답글(reply_text)은 본글에 바로 달 셀프 답글로, "여기서 바로 해볼 수 있어요!" 느낌으로 짧게 쓰고 마지막 줄에 정확히 아래 주소 1개만 붙이세요:
{test_url}

반드시 아래 JSON 형식으로만 답하세요:
{{
  "main_post": "본글 내용",
  "reply_text": "셀프 답글 내용 (마지막에 {test_url} 포함)"
}}
"""
    raw = generate_with_fallback(client, prompt)
    data = extract_json(raw)
    main_post = sanitize_post(data.get("main_post", ""))
    main_post = re.sub(r"https?://\S+", "", main_post).strip()

    reply_text = sanitize_post(data.get("reply_text", ""))
    reply_text = re.sub(r"https?://\S+", "", reply_text).strip()
    reply_text = f"{reply_text}\n{test_url}".strip()
    return main_post, reply_text


def build_casual_copy(client, slot: int, weekday_ko: str, is_weekend: bool, img_desc: str) -> str:
    slot_mood = {
        8: "아침 8시 상쾌한 인사·기상·하루 시작 일상",
        14: "오후 2시 나른한 오후·커피·간식·일상 수다",
        20: "저녁 8시 하루 마무리·저녁밥·집에서 쉬는 시간·소소한 생각",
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
{special_day_note()}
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
    state = load_state()

    image_url, img_desc = pick_image(slot, now_kst, state)
    client = genai.Client(api_key=GEMINI_API_KEY)

    print(f"[info] KST={now_kst.strftime('%Y-%m-%d %H:%M')} ({weekday_ko}), slot={slot}, image={'YES' if image_url else 'NO'}")

    if slot == PROMO_SLOT:
        tests = discover_tests()
        chosen = choose_latest_test(tests)
        print(f"[info] Promo test chosen: {chosen['file']} (prev={state.get('last_test')}, total_tests={len(tests)})")

        main_post, reply_text = build_promo_copy(client, chosen, weekday_ko, is_weekend, img_desc)
        main_id = publish_threads_post(user_id, main_post, image_url=image_url)
        print(f"[ok] Published 1/2 promo post: {main_id}")
        mark_image_used(state, image_url, now_kst)

        time.sleep(3)
        reply_id = publish_reply_with_retry(user_id, reply_text, main_id)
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
        mark_image_used(state, image_url, now_kst)


if __name__ == "__main__":
    main()
