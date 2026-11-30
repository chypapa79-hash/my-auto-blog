import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from google import genai
from google.genai import errors, types


def get_env(name: str) -> str:
    val = "".join(os.environ.get(name, "").split())
    if not val:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return val


def refresh_access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    data = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    token = payload.get("access_token")
    if not token:
        raise RuntimeError(f"Failed to refresh access token: {payload}")
    return token


def generate_stock_post(gemini_key: str, date_str: str) -> dict:
    client = genai.Client(api_key=gemini_key)
    prompt = f"""
당신은 '스톡파인더'의 수석 금융·증시 애널리스트입니다.
오늘 날짜({date_str}, 한국 시간 기준)를 기준으로 매일 아침 6시에 발행할 글로벌·국내 증시 및 경제 브리핑 블로그 글을 작성하세요.

반드시 아래 JSON 형식으로만 응답하세요 (마크다운 코드블록 없이 순수 JSON만 출력):
{{
  "title": "블로그 글 제목 (날짜와 핵심 시황 키워드 포함, 60자 이내)",
  "labels": ["스톡파인더", "증시브리핑", "경제분석", "시장전망"],
  "image_prompt": "minimalist financial market editorial illustration, stock chart and global economy theme, clean modern corporate style, no text",
  "html_content": "HTML 형식의 본문 (<h2>, <p>, <ul>, <li>, <strong> 태그 활용)"
}}

본문(html_content) 구성 조건:
1. 간밤 미국 증시 및 주요 경제 지표 요약
2. 국내 증시 관전 포인트 및 주목할 섹터
3. 금리·환율·원자재 등 거시경제 변수 체크
4. 오늘 장 대응 전략 및 핵심 체크리스트
5. 말미에 투자 판단은 본인 책임이라는 간결한 면책 문구 포함
"""
    response = None
    last_err = None

    for attempt in range(1, 5):
        try:
            print(f"Calling gemini-3.8-flash (attempt {attempt}/4)...", flush=True)
            response = client.models.generate_content(
                model="gemini-3.8-flash",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.7,
                ),
            )
            break
        except errors.ServerError as e:
            last_err = e
            wait_sec = attempt * 4
            print(f"503 busy (attempt {attempt}/4), retrying in {wait_sec}s...", flush=True)
            time.sleep(wait_sec)

    if response is None:
        raise last_err
        
    raw = (response.text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.startswith("json"):
            raw = raw[4:].strip()
    return json.loads(raw)


def publish_to_blogger(access_token: str, blog_id: str, title: str, html_body: str, labels: list[str]) -> str:
    url = f"[https://www.googleapis.com/blogger/v3/blogs/](https://www.googleapis.com/blogger/v3/blogs/){blog_id}/posts/"
    body = {
        "kind": "blogger#post",
        "blog": {"id": blog_id},
        "title": title,
        "content": html_body,
        "labels": labels,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    return result.get("url", "")


def main():
    print("1. main() started", flush=True)
    kst = timezone(timedelta(hours=9))
    now_kst = datetime.now(kst)
    date_str = now_kst.strftime("%Y-%m-%d")

    gemini_key = get_env("GEMINI_API_KEY")
    blog_id = get_env("BLOGGER_BLOG_ID")
    client_id = get_env("BLOGGER_CLIENT_ID")
    client_secret = get_env("BLOGGER_CLIENT_SECRET")
    refresh_token = get_env("BLOGGER_REFRESH_TOKEN")
    print("2. Secrets loaded", flush=True)

    post_data = generate_stock_post(gemini_key, date_str)
    print(f"3. Gemini generated title: {post_data.get('title')}", flush=True)

    title = post_data["title"]
    labels = post_data.get("labels") or ["스톡파인더", "증시브리핑"]
    image_prompt = post_data.get(
        "image_prompt",
        "modern financial market analysis chart, clean editorial style, no text",
    )
    encoded_prompt = urllib.parse.quote(image_prompt)
    image_url = f"[https://image.pollinations.ai/prompt/](https://image.pollinations.ai/prompt/){encoded_prompt}?width=1200&height=630&nologo=true"

    hero_html = (
        f'<div style="margin-bottom:20px;text-align:center;">'
        f'<img src="{image_url}" alt="{title}" style="max-width:100%;height:auto;border-radius:8px;" />'
        f'</div>\n'
    )
    full_html = hero_html + post_data["html_content"]

    access_token = refresh_access_token(client_id, client_secret, refresh_token)
    print("4. Blogger access_token refreshed", flush=True)

    post_url = publish_to_blogger(access_token, blog_id, title, full_html, labels)
    print(f"5. Published successfully: {title} -> {post_url}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        print(f"HTTP ERROR {e.code} at {e.geturl()}: {err_body}", flush=True)
        raise
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}", flush=True)
        raise
