import os
import re
import json
import time
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from datetime import datetime, timezone, timedelta

from google import genai

SITE_BASE_URL = "https://plain-desk-byte.github.io/supium"
IMAGE_BASE_URL = f"{SITE_BASE_URL}/images"
THREADS_API_BASE = "https://graph.threads.net/v1.0"
DOCS_DIR = Path("docs")

DEFAULT_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK_MODELS = list(dict.fromkeys([DEFAULT_MODEL, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]))

WEEKDAY_KO = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]

PERSONA_RULE = """
[계정 주인 고정 설정 — 절대 위반 금지]
- 너는 현재 혼자 지내는 **미혼·솔로 30대 초반 한국 여성**이야.
- **절대 금지 설정/단어**: 남편, 신랑, 와이프, 배우자, 결혼, 신혼, 시댁, 육아, 아이/애기, 남자친구, 남친, 애인, 연인(본인 연인인 것처럼 말하기 금지).
- 연애/커플/부부 관련 테스트나 주제를 소개할 때도 반드시 **'주변 친구들 얘기 듣다가', '친구 커플한테 보내줬더니', '나중에 써먹으려고'** 같은 제3자/솔로 시점으로만 말해!
""".strip()

IMAGE_CATALOG = {
    "morning": [
        ("morning_1.png", "아침 외출 전 엘리베이터 거울 앞에서 핸드폰으로 얼굴 살짝 가리고 찍은 거울샷"),
        ("morning_2.png", "아침 햇살 들어오는 카페 전신 거울 앞에서 찍은 오프숄더 니트 거울샷"),
        ("morning_3.png", "아침 카페에 앉아 아우터 어깨에 걸치고 찍은 셀카"),
    ],
    "afternoon": [
        ("afternoon_1.png", "오후에 옷 구경하러 들른 밝은 편집샵 전신 거울샷"),
        ("afternoon_2.png", "오후 백화점 라운지 거울 앞에서 핸드폰으로 얼굴 가리고 찍은 거울샷"),
        ("afternoon_3.png", "오후 베이커리 야외 테라스에서 아이스 아메리카노 들고 찍은 셀카"),
    ],
    "evening": [
        ("evening_1.png", "저녁 와인바 앤티크 거울 앞에서 핸드폰으로 얼굴 가리고 찍은 거울샷"),
        ("evening_2.png", "저녁 크리스마스 트리 보이는 로비 거울 앞에서 찍은 전신 거울샷"),
        ("evening_3.png", "저녁 조명 은은한 비스트로 테이블에 앉아 와인 한잔 곁들여 찍은 셀카"),
    ],
    "night": [
        ("night_1.png", "새벽에 씻고 이불 코끝까지 덮고 눈만 내민 침대 셀카"),
        ("night_2.png", "새벽 방 불 꺼두고 잠옷 차림으로 찍은 침실 거울샷"),
        ("night_3.png", "새벽에 편한 맨투맨 입고 소파에 기대 찍은 노메이크업 셀카"),
        ("night_4.png", "새벽에 세수하고 집게핀으로 머리 올린 뒤 찍은 욕실 거울샷"),
        ("night_5.png", "새벽 네이비 잠옷 차림으로 침대 베개에 턱 괴고 엎드린 셀카"),
        ("night_6.png", "새벽에 후드집업 입고 따뜻한 차 머그잔 들고 찍은 테이블 셀카"),
        ("night_7.png", "새벽에 차콜 후드 홈웨어 입고 방 거울 앞에서 핸드폰으로 얼굴 가린 셀카"),
        ("night_8.png", "새벽에 안경 쓰고 이불 덮은 채 침대에 기대 찍은 노메이크업 셀카"),
        ("night_9.png", "새벽에 포근한 니트 담요 어깨에 두르고 침대 옆 바닥에 앉아 찍은 셀카"),
    ],
}


def get_kst_slot_info():
    now_kst = datetime.now(timezone(timedelta(hours=9)))
    h = now_kst.hour
    if 5 <= h <= 10:
        slot_hour, slot_key, slot_label = 8, "morning", "아침"
    elif 11 <= h <= 16:
        slot_hour, slot_key, slot_label = 14, "afternoon", "오후"
    elif 17 <= h <= 22:
        slot_hour, slot_key, slot_label = 20, "evening", "저녁"
    else:
        slot_hour, slot_key, slot_label = 2, "night", "새벽"
    return now_kst, slot_hour, slot_key, slot_label


def pick_image_for_slot(now_kst, slot_hour, slot_key):
    day_seed = now_kst.date().toordinal()
    outfit_slot_today = [8, 14, 20][day_seed % 3]

    use_photo = False
    if slot_hour == outfit_slot_today:
        use_photo = True
    elif slot_hour == 2 and (day_seed % 2 == 0):
        use_photo = True

    if not use_photo:
        return None, None

    candidates = IMAGE_CATALOG[slot_key]
    filename, scene_desc = candidates[(day_seed // 3) % len(candidates)]
    return f"{IMAGE_BASE_URL}/{filename}", scene_desc


def pick_target_page(zone):
    zone_dir = DOCS_DIR / zone
    if not zone_dir.exists():
        return f"{SITE_BASE_URL}/", "생활에 은근 도움되는 정리 페이지"

    html_files = [
        p for p in zone_dir.glob("*.html")
        if p.name.lower() != "index.html"
    ]
    if not html_files:
        return f"{SITE_BASE_URL}/", "생활에 은근 도움되는 정리 페이지"

    html_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    latest = html_files[0]
    url = f"{SITE_BASE_URL}/{zone}/{urllib.parse.quote(latest.name)}"

    try:
        raw = latest.read_text(encoding="utf-8", errors="ignore")
        title_match = re.search(r"<title>(.*?)</title>", raw, re.IGNORECASE | re.DOTALL)
        title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else latest.stem
        body_text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.IGNORECASE | re.DOTALL)
        body_text = re.sub(r"<[^>]+>", " ", body_text)
        body_text = re.sub(r"\s+", " ", body_text).strip()[:300]
        return url, f"제목: {title}\n요약: {body_text}"
    except Exception:
        return url, latest.stem


def get_day_rule(now_kst, slot_label):
    weekday_idx = now_kst.weekday()
    weekday_name = WEEKDAY_KO[weekday_idx]
    if weekday_idx >= 5:
        return weekday_name, (
            f"\n- 오늘은 **주말({weekday_name})**이야!\n"
            f"- **절대 금지**: 출근, 회사, 업무, 회의, 야근, 퇴근 같은 직장/평일 표현.\n"
            f"- 주말 분위기(늦잠, 주말 외출, 브런치, 카페, 약속, 집에서 딩굴딩굴)로 자연스럽게 써줘."
        )
    return weekday_name, (
        f"\n- 오늘은 **평일({weekday_name})**이야.\n"
        f"- {weekday_name} {slot_label}에 어울리는 자연스러운 일상(출근/점심/퇴근/휴식 등)으로 써줘."
    )


def call_gemini(prompt):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY 환경변수가 없습니다.")

    client = genai.Client(api_key=api_key)
    last_err = None

    for model_name in FALLBACK_MODELS:
        for attempt in range(3):
            try:
                resp = client.models.generate_content(model=model_name, contents=prompt)
                text = (resp.text or "").strip()
                if text:
                    return text
            except Exception as e:
                last_err = e
                print(f"[WARN] {model_name} attempt {attempt + 1} failed: {e}")
                time.sleep(2 ** attempt)

    raise RuntimeError(f"Gemini 텍스트 생성 실패: {last_err}")


def generate_promo_post(now_kst, slot_label, target_url, page_info, scene_desc=None):
    weekday_name, day_rule = get_day_rule(now_kst, slot_label)
    photo_rule = (
        f"\n- 본글에 같이 올라갈 사진 상황: {scene_desc}\n"
        f"- 사진 속 분위기에 자연스럽게 맞는 가벼운 한마디로 시작해."
        if scene_desc else
        "\n- 이번 본글은 사진 없이 텍스트만 올라가는 일상 글이야."
    )

    prompt = f"""
{PERSONA_RULE}

지금은 **{weekday_name} {slot_label}** ({now_kst.strftime('%H:%M')})이고, 하루에 딱 한 번만 내 페이지를 슬쩍 소개하는 시간대야.
조회수를 살리기 위해 **본글(1/2)에는 링크를 절대 넣지 않고**, **셀프 답글(2/2)에만 링크를 다는 구조**로 쓸 거야.

오늘 참고할 페이지 정보:
{page_info}
메인 홈페이지 링크: {target_url}

공통 말투 규칙:
- 짧고 가볍고 사람다운 말투로 써줘 (예: ~잖아, ~거든, ~인 거 있지, ㅠㅠ, ㅋㅋ 자연스럽게 섞기).
- 딱딱한 설명문/에세이/광고 문구 느낌 금지, ~임/~함/~셈/현타 같은 거친 어미 금지.
- 절대 쓰면 안 되는 단어: AI, 에이전트, 멜론, 당근, 수피움, 모두랩, 실험, 프로젝트.
- 해시태그 금지. 이모지는 각 파트당 0~1개만.{day_rule}{photo_rule}

반드시 아래 구분자 형식으로만 출력해:
===MAIN===
(1/2 본글: 공백 포함 140자 내외. 절대 URL/링크 포함 금지! 솔로 여성 시점으로 궁금하게 만들거나 공감되는 이야기로 쓰고 맨 끝에 자연스럽게 '아래 댓글에 정리해뒀어' 느낌 한 줄)
===REPLY===
(2/2 셀프 답글: 공백 포함 60자 내외의 가벼운 한마디 + 마지막 줄에 아래 링크 1개만 그대로 붙이기)
{target_url}
""".strip()

    raw = call_gemini(prompt)
    if "===MAIN===" in raw and "===REPLY===" in raw:
        main_part = raw.split("===MAIN===", 1)[1].split("===REPLY===", 1)[0].strip()
        reply_part = raw.split("===REPLY===", 1)[1].strip()
    else:
        main_part = raw
        reply_part = f"혹시 궁금하면 여기 모아뒀어!\n{target_url}"

    main_part = re.sub(r"https?://\S+", "", main_part).strip()
    if target_url not in reply_part:
        reply_part = f"{reply_part}\n{target_url}"
    return trim_text(main_part, 460), trim_for_threads(reply_part, target_url, 460)


def generate_casual_post(now_kst, slot_label, scene_desc=None):
    weekday_name, day_rule = get_day_rule(now_kst, slot_label)
    photo_rule = (
        f"\n- 같이 올라갈 사진 상황: {scene_desc}\n"
        f"- 사진 속 분위기에 자연스럽게 어울리는 한마디로 써줘."
        if scene_desc else
        "\n- 이번 글은 사진 없이 텍스트만 올라가는 순수 일상 글이야."
    )

    slot_topics = {
        "오후": "점심 메뉴, 오후 카페인 수혈, 나른한 시간대, 날씨, 사소한 쇼핑 고민, 기분 전환 등",
        "저녁": "저녁 메뉴, 혼자 여유롭게 하루 마무리, 요즘 푹 빠진 것, 퇴근/친구 약속/집콕 소소한 기분 등",
        "새벽": "잠 안 오는 새벽 감성, 이불 속 딩굴딩굴, 야식 참는 중, 쓸데없는 생각, 오늘 하루 돌아보기 등",
    }
    topic_hint = slot_topics.get(slot_label, "소소한 일상")

    prompt = f"""
{PERSONA_RULE}

지금은 **{weekday_name} {slot_label}** ({now_kst.strftime('%H:%M')})이야.
이번 글은 **홍보·링크가 전혀 없는 100% 순수 일상글**이야. 목표는 사람들이 공감하고 댓글 달고 싶게 만드는 거야!

소재 힌트: {topic_hint}

작성 규칙:
- 짧고 자연스럽게 2~4줄 (공백 포함 60~140자 내외).
- 말투: ~잖아, ~거든, ~인 거 있지, ㅠㅠ, ㅋㅋ 자연스럽게 섞기 (거친 ~임/~함/~셈/현타 금지).
- 마지막은 가볍게 공감 유도나 짧은 질문으로 끝내기 (예: 다들 오늘 뭐 먹어?, 나만 그래? ㅋㅋ).
- 절대 포함 금지: 링크(URL), 홈페이지/사이트 언급, 홍보, 해시태그, AI/에이전트/멜론/당근/수피움/모두랩/실험/프로젝트.
- 이모지 0~1개만.{day_rule}{photo_rule}

본문 텍스트만 출력해.
""".strip()

    text = call_gemini(prompt)
    text = re.sub(r"https?://\S+", "", text).strip()
    return trim_text(text, 460)


def trim_text(text, limit=460):
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def trim_for_threads(text, target_url, limit=460):
    if len(text) <= limit:
        return text
    suffix = f"\n{target_url}"
    body_limit = max(30, limit - len(suffix))
    body = text.replace(target_url, "").strip()[:body_limit].rstrip()
    return f"{body}{suffix}"


def http_json(url, method="GET", params=None, data=None):
    if params:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{urllib.parse.urlencode(params)}"
    encoded_data = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=encoded_data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} {e.reason} | {err_body}") from e


def get_threads_user_id(access_token):
    me = http_json(
        f"{THREADS_API_BASE}/me",
        method="GET",
        params={"fields": "id,username", "access_token": access_token},
    )
    user_id = str(me.get("id", "")).strip()
    if not user_id:
        raise RuntimeError(f"Threads user_id 조회 실패: {me}")
    print(f"[INFO] Authenticated Threads profile: {me.get('username')} (id={user_id})")
    return user_id


def publish_main_post(user_id, access_token, text, image_url=None):
    if image_url:
        try:
            print(f"[INFO] Creating MAIN IMAGE container: {image_url}")
            container = http_json(
                f"{THREADS_API_BASE}/{user_id}/threads",
                method="POST",
                data={
                    "media_type": "IMAGE",
                    "image_url": image_url,
                    "text": text,
                    "is_made_with_ai": "true",
                    "access_token": access_token,
                },
            )
            creation_id = container["id"]
            time.sleep(15)
            result = http_json(
                f"{THREADS_API_BASE}/{user_id}/threads_publish",
                method="POST",
                data={"creation_id": creation_id, "access_token": access_token},
            )
            print(f"[SUCCESS] Published MAIN IMAGE post: {result}")
            return str(result["id"])
        except Exception as e:
            print(f"[WARN] IMAGE post failed, falling back to TEXT main post: {e}")

    container = http_json(
        f"{THREADS_API_BASE}/{user_id}/threads",
        method="POST",
        data={
            "media_type": "TEXT",
            "text": text,
            "access_token": access_token,
        },
    )
    creation_id = container["id"]
    time.sleep(5)
    result = http_json(
        f"{THREADS_API_BASE}/{user_id}/threads_publish",
        method="POST",
        data={"creation_id": creation_id, "access_token": access_token},
    )
    print(f"[SUCCESS] Published MAIN TEXT post: {result}")
    return str(result["id"])


def publish_reply_post(user_id, access_token, parent_post_id, reply_text):
    print(f"[INFO] Creating REPLY container for parent={parent_post_id}")
    container = http_json(
        f"{THREADS_API_BASE}/{user_id}/threads",
        method="POST",
        data={
            "media_type": "TEXT",
            "text": reply_text,
            "reply_to_id": parent_post_id,
            "access_token": access_token,
        },
    )
    creation_id = container["id"]
    time.sleep(5)
    result = http_json(
        f"{THREADS_API_BASE}/{user_id}/threads_publish",
        method="POST",
        data={"creation_id": creation_id, "access_token": access_token},
    )
    print(f"[SUCCESS] Published REPLY post: {result}")
    return str(result["id"])


def main():
    access_token = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()
    if not access_token:
        raise RuntimeError("THREADS_ACCESS_TOKEN 환경변수가 없습니다.")

    now_kst, slot_hour, slot_key, slot_label = get_kst_slot_info()
    weekday_name = WEEKDAY_KO[now_kst.weekday()]
    day_type = "주말" if now_kst.weekday() >= 5 else "평일"
    is_promo_slot = (slot_hour == 8)

    image_url, scene_desc = pick_image_for_slot(now_kst, slot_hour, slot_key)
    mode_label = "PROMO (08시)" if is_promo_slot else f"CASUAL ({slot_label})"

    print(f"[INFO] KST={now_kst.strftime('%Y-%m-%d %H:%M')} ({weekday_name}/{day_type}) | mode={mode_label}")
    print(f"[INFO] image_url={image_url or 'NONE (text-only)'}")

    user_id = get_threads_user_id(access_token)

    if is_promo_slot:
        zone = ["melon", "carrot", "test"][now_kst.date().toordinal() % 3]
        _, page_info = pick_target_page(zone)
        target_url = f"{SITE_BASE_URL}/"
        print(f"[INFO] promo zone={zone} | target_url={target_url}")

        main_text, reply_text = generate_promo_post(now_kst, slot_label, target_url, page_info, scene_desc=scene_desc)
        print(f"[INFO] MAIN (1/2):\n{main_text}\n")
        print(f"[INFO] REPLY (2/2):\n{reply_text}\n")

        root_post_id = publish_main_post(user_id, access_token, main_text, image_url=image_url)
        time.sleep(10)
        try:
            publish_reply_post(user_id, access_token, root_post_id, reply_text)
        except Exception as e:
            print(f"[ERROR] 셀프 답글(2/2) 게시 실패! Meta 앱 threads_manage_replies 권한을 확인하세요: {e}")
    else:
        casual_text = generate_casual_post(now_kst, slot_label, scene_desc=scene_desc)
        print(f"[INFO] CASUAL POST:\n{casual_text}\n")
        publish_main_post(user_id, access_token, casual_text, image_url=image_url)


if __name__ == "__main__":
    main()
