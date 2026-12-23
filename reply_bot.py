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

THREADS_API_BASE = "https://graph.threads.net/v1.0"
REPLIED_FILE = Path("replied_ids.json")
MAX_REPLIES_PER_RUN = 10
POSTS_TO_CHECK = 6

DEFAULT_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK_MODELS = list(dict.fromkeys([DEFAULT_MODEL, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]))


def load_replied_ids() -> set[str]:
    if REPLIED_FILE.exists():
        try:
            data = json.loads(REPLIED_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return set(str(x) for x in data)
        except Exception:
            pass
    return set()


def save_replied_ids(replied: set[str]) -> None:
    # 최근 1000개만 유지
    trimmed = sorted(replied)[-1000:]
    REPLIED_FILE.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")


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


def get_me(access_token):
    me = http_json(
        f"{THREADS_API_BASE}/me",
        method="GET",
        params={"fields": "id,username", "access_token": access_token},
    )
    user_id = str(me.get("id", "")).strip()
    username = str(me.get("username", "")).strip()
    if not user_id:
        raise RuntimeError(f"프로필 조회 실패: {me}")
    return user_id, username


def get_recent_posts(user_id, access_token, limit=POSTS_TO_CHECK):
    res = http_json(
        f"{THREADS_API_BASE}/{user_id}/threads",
        method="GET",
        params={"fields": "id,text,timestamp", "limit": limit, "access_token": access_token},
    )
    return res.get("data", [])


def get_replies(post_id, access_token):
    res = http_json(
        f"{THREADS_API_BASE}/{post_id}/replies",
        method="GET",
        params={
            "fields": "id,text,username,timestamp,is_reply",
            "access_token": access_token,
        },
    )
    return res.get("data", [])


def generate_reply(post_text: str, comment_text: str) -> str:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY 환경변수가 없습니다.")

    client = genai.Client(api_key=api_key)
    prompt = f"""
너는 30대 초반 한국 여성의 친근하고 자연스러운 스레드(Threads) 계정 주인이야.
네가 올린 글에 달린 아래 댓글에 **짧고 사람다운 답글 1개**를 달아줘.

[내가 쓴 원글]
{post_text[:300]}

[상대방 댓글]
{comment_text[:300]}

답글 규칙:
- 상대방이 존댓말을 썼으면 부드러운 존댓말(~요, 감사해요ㅎㅎ), 반말/편한 말투면 자연스러운 존댓말~해요체로 맞춰줘.
- 길이: 1문장~2문장, 공백 포함 15~65자 내외로 아주 짧고 담백하게.
- 인사("안녕하세요")엔 반갑게 짧은 인사, 공감 댓글엔 찰진 공감, 칭찬엔 과하지 않고 담백하게 감사 인사.
- 절대 금지: 링크(URL), 홍보, 과한 플러팅/호감 표현, AI/봇 티 나는 말투, 해시태그, 느낌표 남발.
- 이모지는 0~1개만 (ㅎㅎ, ㅋㅋ 자연스럽게 OK).
- 만약 광고, 스팸, 외부 링크, 욕설, 성희롱, 불쾌하거나 의미 없는 댓글이면 정확히 SKIP 만 출력해.
- 너는 미혼·솔로 30대 초반 한국 여성이야. 남편/결혼/남친/애인/육아 언급 절대 금지.

답글 텍스트(또는 SKIP)만 출력해.
""".strip()

    last_err = None
    for model_name in FALLBACK_MODELS:
        for attempt in range(3):
            try:
                resp = client.models.generate_content(model=model_name, contents=prompt)
                reply = (resp.text or "").strip().strip('"').strip("'")
                if reply:
                    return reply
            except Exception as e:
                last_err = e
                print(f"[WARN] {model_name} attempt {attempt + 1} failed: {e}")
                time.sleep(2 ** attempt)

    raise RuntimeError(f"답글 생성 실패: {last_err}")


def post_reply(user_id, access_token, target_comment_id, reply_text):
    container = http_json(
        f"{THREADS_API_BASE}/{user_id}/threads",
        method="POST",
        data={
            "media_type": "TEXT",
            "text": reply_text,
            "reply_to_id": target_comment_id,
            "access_token": access_token,
        },
    )
    creation_id = container["id"]
    time.sleep(4)
    result = http_json(
        f"{THREADS_API_BASE}/{user_id}/threads_publish",
        method="POST",
        data={"creation_id": creation_id, "access_token": access_token},
    )
    return result


def main():
    access_token = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()
    if not access_token:
        raise RuntimeError("THREADS_ACCESS_TOKEN 환경변수가 없습니다.")

    now_kst = datetime.now(timezone(timedelta(hours=9)))
    print(f"[INFO] reply_bot started at {now_kst.strftime('%Y-%m-%d %H:%M KST')}")

    user_id, my_username = get_me(access_token)
    print(f"[INFO] Logged in as @{my_username} (id={user_id})")

    replied_ids = load_replied_ids()
    posts = get_recent_posts(user_id, access_token, limit=POSTS_TO_CHECK)
    replied_count = 0

    for post in posts:
        if replied_count >= MAX_REPLIES_PER_RUN:
            break
        post_id = str(post.get("id", ""))
        post_text = (post.get("text") or "").strip()
        if not post_id:
            continue

        try:
            replies = get_replies(post_id, access_token)
        except Exception as e:
            print(f"[WARN] 댓글 조회 실패 (post={post_id}): {e}")
            continue

        for r in replies:
            if replied_count >= MAX_REPLIES_PER_RUN:
                break
            rid = str(r.get("id", ""))
            r_user = str(r.get("username", "")).strip()
            r_text = (r.get("text") or "").strip()

            if not rid or rid in replied_ids:
                continue
            # 내 댓글(셀프 답글 포함)은 건너뛰기
            if my_username and r_user.lower() == my_username.lower():
                replied_ids.add(rid)
                continue
            if not r_text or re.search(r"https?://", r_text):
                replied_ids.add(rid)
                continue

            reply_text = generate_reply(post_text, r_text)
            if reply_text.upper() == "SKIP" or "SKIP" == reply_text.strip().upper():
                print(f"[SKIP] @{r_user}: {r_text}")
                replied_ids.add(rid)
                continue

            try:
                res = post_reply(user_id, access_token, rid, reply_text)
                print(f"[REPLIED] @{r_user}: '{r_text}' -> '{reply_text}' (id={res.get('id')})")
                replied_ids.add(rid)
                replied_count += 1
                time.sleep(random.uniform(4, 7))
            except Exception as e:
                print(f"[ERROR] 답글 실패 (comment={rid}): {e}")

    save_replied_ids(replied_ids)
    print(f"[DONE] 이번 실행에서 답글 {replied_count}개 작성 완료.")


if __name__ == "__main__":
    main()
