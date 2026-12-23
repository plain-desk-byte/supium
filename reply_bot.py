import os
import json
import time
import random
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from google import genai

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
THREADS_USER_ID = os.environ.get("THREADS_USER_ID", "").strip()
THREADS_ACCESS_TOKEN = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()

MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
FALLBACK_MODELS = [MODEL_NAME, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]

REPLIED_PATH = Path("replied_ids.json")
MAX_REPLIES_PER_RUN = 10

REPLY_PERSONA_RULE = """
당신은 30대 초반 미혼·솔로 한국 여성 스레드(Threads) 계정 운영자입니다.
답글 규칙:
- 댓글 작성자의 말투(반말/존댓말)와 분위기에 자연스럽게 맞춰 짧고 다정하게 1~2문장으로 답글을 쓰세요.
- 칭찬 댓글에는 과하지 않게 겸손하고 귀엽게 고맙다고 답하세요.
- 절대 본인 얘기로 쓰면 안 되는 단어: 남편, 신랑, 와이프, 배우자, 결혼, 신혼, 시댁, 육아, 아이, 애기, 남자친구, 남친, 애인, 연인.
- 절대 노출 금지 내부 단어: 수피움, AI, 에이전트, 멜론, 당근.
- 광고, 홍보 링크, 스팸, 도배, 불쾌하거나 무례한 성희롱/시비 댓글이면 다른 말 없이 정확히 SKIP 만 출력하세요.
- 해시태그나 URL은 절대 넣지 마세요.
"""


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


def api_get(path: str, params: dict) -> dict:
    params["access_token"] = THREADS_ACCESS_TOKEN
    qs = urllib.parse.urlencode(params)
    url = f"https://graph.threads.net/v1.0/{path.lstrip('/')}?{qs}"
    try:
        with urllib.request.urlopen(url, timeout=25) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"GET {path} HTTP {e.code}: {body}")


def api_post(path: str, data: dict) -> dict:
    data["access_token"] = THREADS_ACCESS_TOKEN
    encoded = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        f"https://graph.threads.net/v1.0/{path.lstrip('/')}",
        data=encoded,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"POST {path} HTTP {e.code}: {body}")


def load_replied() -> set[str]:
    if REPLIED_PATH.exists():
        try:
            data = json.loads(REPLIED_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return set(str(x) for x in data)
        except Exception:
            pass
    return set()


def save_replied(replied: set[str]):
    items = sorted(replied)[-1000:]
    REPLIED_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def reply_to_comment(user_id: str, comment_id: str, text: str) -> str:
    created = api_post(
        f"{user_id}/threads",
        {
            "media_type": "TEXT",
            "text": text,
            "reply_to_id": comment_id,
        },
    )
    creation_id = created.get("id")
    if not creation_id:
        raise RuntimeError(f"No creation id for reply: {created}")
    time.sleep(2)
    published = api_post(
        f"{user_id}/threads_publish",
        {"creation_id": creation_id},
    )
    return published.get("id", "")


def main():
    if not GEMINI_API_KEY or not THREADS_ACCESS_TOKEN:
        raise RuntimeError("Required secrets (GEMINI_API_KEY, THREADS_ACCESS_TOKEN) are missing")

    client = genai.Client(api_key=GEMINI_API_KEY)
    replied = load_replied()

    profile = api_get("me", {"fields": "id,username"})
    user_id = str(profile.get("id") or THREADS_USER_ID).strip()
    my_username = str(profile.get("username", "")).lower()
    if not user_id:
        raise RuntimeError("Could not resolve Threads user ID")

    threads_data = api_get(
        "me/threads",
        {"fields": "id,text,timestamp", "limit": 10},
    )
    posts = threads_data.get("data", [])
    sent_count = 0

    for post in posts:
        if sent_count >= MAX_REPLIES_PER_RUN:
            break
        post_id = str(post.get("id", ""))
        post_text = str(post.get("text", ""))[:300]
        if not post_id:
            continue

        try:
            replies_data = api_get(
                f"{post_id}/replies",
                {"fields": "id,text,username,timestamp,is_reply"},
            )
        except Exception as e:
            print(f"[warn] Could not read replies for {post_id}: {e}")
            continue

        for r in replies_data.get("data", []):
            if sent_count >= MAX_REPLIES_PER_RUN:
                break
            cid = str(r.get("id", ""))
            username = str(r.get("username", "")).lower()
            ctext = str(r.get("text", "")).strip()

            if not cid or cid in replied:
                continue
            if my_username and username == my_username:
                continue
            if not ctext:
                continue
            if "http://" in ctext.lower() or "https://" in ctext.lower():
                replied.add(cid)
                continue

            prompt = f"""{REPLY_PERSONA_RULE}

[내 원글]
{post_text}

[상대 댓글]
{ctext}

답글 본문만 출력하세요 (건너뛰려면 SKIP 만 출력):"""

            try:
                reply_text = generate_with_fallback(client, prompt).strip().strip('"').strip("'")
            except Exception as e:
                print(f"[warn] Gemini reply failed for {cid}: {e}")
                continue

            if not reply_text or reply_text.upper() == "SKIP":
                print(f"[skip] Skipped comment {cid}")
                replied.add(cid)
                continue

            try:
                rid = reply_to_comment(user_id, cid, reply_text)
                print(f"[ok] Replied to {cid} -> {rid}: {reply_text}")
                replied.add(cid)
                sent_count += 1
                time.sleep(random.uniform(4.0, 7.0))
            except Exception as e:
                print(f"[warn] Failed to send reply to {cid}: {e}")

    save_replied(replied)
    print(f"[done] Sent {sent_count} replies this run.")


if __name__ == "__main__":
    main()
