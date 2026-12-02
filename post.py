"""Threads 自動投稿スクリプト

posts.csv の「未投稿」の先頭1件を Threads に投稿し、投稿日時を記録する。
GitHub Actions の予約は1時間以上遅れることがあるので、予定の時刻より早めに何回か起動し、
予定の時刻（下）になるまで待ってから投稿する。2回目以降の起動は「本日は投稿済み」でスキップ。
  - 平日（祝日以外）… 6:30 に投稿
  - 土日祝         … 9:00 に投稿
  - 指導員募集（月・木）… 17:00 に投稿

使い方:
  python post.py weekday   # 6:30 の回
  python post.py weekend   # 9:00 の回
  python post.py test      # 曜日に関係なく投稿（手動テスト用）
環境変数:
  THREADS_ACCESS_TOKEN  Threads のアクセストークン（必須）
  DRY_RUN=1             実際には投稿せず内容だけ表示
"""

import csv
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import jpholiday
import requests

import tokens

JST = timezone(timedelta(hours=9))
CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "posts.csv")
API = "https://graph.threads.net/v1.0"
MAX_LEN = 500  # Threads の文字数上限
FIELDS = ["id", "text", "posted_at"]
POST_TIME = {"weekday": (6, 30), "weekend": (9, 0), "recruit": (17, 0)}


def wait_until(slot):
    """予定の時刻より前に起動したときは、その時刻まで待つ。待ったあとの現在時刻を返す。"""
    now = datetime.now(JST)
    if slot in POST_TIME and os.environ.get("DRY_RUN") != "1":
        h, m = POST_TIME[slot]
        target = now.replace(hour=h, minute=m, second=0, microsecond=0)
        wait = (target - now).total_seconds()
        if 0 < wait <= 3 * 3600:
            print(f"{target:%H:%M} まで {int(wait // 60)} 分待ちます")
            sys.stdout.flush()
            time.sleep(wait)
            now = datetime.now(JST)
    return now


def is_offday(d):
    return d.weekday() >= 5 or jpholiday.is_holiday(d)


def load_posts():
    with open(CSV_PATH, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def save_posts(rows):
    with open(CSV_PATH, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})


def publish(text, token):
    r = requests.post(
        f"{API}/me/threads",
        data={"media_type": "TEXT", "text": text, "access_token": token},
        timeout=30,
    )
    if not r.ok:
        print(f"::error::Threads エラー（作成）: {r.status_code} {r.text}")
    r.raise_for_status()
    creation_id = r.json()["id"]
    time.sleep(5)
    r = requests.post(
        f"{API}/me/threads_publish",
        data={"creation_id": creation_id, "access_token": token},
        timeout=30,
    )
    if not r.ok:
        print(f"::error::Threads エラー（公開）: {r.status_code} {r.text}")
    r.raise_for_status()
    return r.json()["id"]


RECRUIT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recruit.csv")
RECRUIT_START = datetime(2026, 11, 23, tzinfo=JST).date()


SEASON_MONTHS = (11, 12, 1, 2, 3)  # この月は、指導員募集に繁忙期の一文を自動で入れる
SEASON_TEXT = "📅 4月の新年度に向けて練習したい人が増えるので、\n1月〜3月はペーパードライバー講習の繁忙期です。"


def add_season(text, day):
    """11月〜3月は「1月〜3月は繁忙期」の一文を「詳しくは」の前に入れる（繁忙期の投稿にはもう書いてあるので入れない）"""
    if day.month not in SEASON_MONTHS or "繁忙期" in text:
        return text
    i = text.find("詳しくは")
    if i < 0:
        i = text.find("まずは")
    return text[:i] + SEASON_TEXT + "\n\n" + text[i:] if i >= 0 else text


def recruit(now, force=False):
    """週2回（月・木）の指導員募集の投稿。recruit.csv の中で、いちばん前に投稿したものから順に回す。"""
    today = now.date()
    if today < RECRUIT_START and not force:
        print(f"指導員募集の投稿は {RECRUIT_START} から開始のためスキップ")
        return
    if not force:
        now = wait_until("recruit")
    with open(RECRUIT_PATH, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if any(r.get("posted_at", "").startswith(today.isoformat()) for r in rows) and not force:
        print("本日は募集を投稿済みのためスキップ")
        return
    post = min(rows, key=lambda r: (r.get("posted_at") or "", int(r["id"])))
    text = add_season(post["text"].strip(), today)
    print(f"指導員募集を投稿します (id={post['id']}):\n{text}\n")
    if os.environ.get("DRY_RUN") == "1":
        print("DRY_RUN のため実際には投稿していません")
        return
    thread_id = publish(text, tokens.get("threads", "THREADS_ACCESS_TOKEN"))
    post["posted_at"] = now.strftime("%Y-%m-%d %H:%M")
    with open(RECRUIT_PATH, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in FIELDS} for r in rows)
    print(f"投稿完了 thread_id={thread_id}")


def main():
    slot = sys.argv[1] if len(sys.argv) > 1 else "test"
    now = datetime.now(JST)
    today = now.date()
    off = is_offday(today)

    if slot in ("recruit", "recruit-test"):
        recruit(now, force=(slot == "recruit-test"))
        return

    if slot == "weekday" and off:
        print(f"{today} は土日祝のため 6:30 の回はスキップ")
        return
    if slot == "weekend" and not off:
        print(f"{today} は平日のため 9:00 の回はスキップ")
        return

    # 投稿済みなら待たずに終わる。まだなら予定の時刻まで待つ
    if slot != "test" and any(r.get("posted_at", "").startswith(today.isoformat()) for r in load_posts()):
        print("本日は投稿済みのためスキップ")
        return
    now = wait_until(slot)

    rows = load_posts()

    # 同じ日に二重投稿しない
    if slot != "test" and any(r.get("posted_at", "").startswith(today.isoformat()) for r in rows):
        print("本日は投稿済みのためスキップ")
        return

    pending = [r for r in rows if not r.get("posted_at", "").strip()]
    if not pending:
        print("::error::投稿ストックが空です。posts.csv に投稿を追加してください")
        sys.exit(1)

    post = pending[0]
    text = post["text"].strip()
    if len(text) > MAX_LEN:
        print(f"::error::id={post['id']} が {len(text)} 文字で上限 {MAX_LEN} を超えています")
        sys.exit(1)

    print(f"投稿します (id={post['id']}):\n{text}\n")

    if os.environ.get("DRY_RUN") == "1":
        token = tokens.get("threads", "THREADS_ACCESS_TOKEN")
        if token:
            r = requests.get(f"{API}/me", params={"fields": "username", "access_token": token}, timeout=30)
            if r.ok:
                print(f"✅ トークン確認OK：@{r.json().get('username')} に投稿できます")
            else:
                print(f"::error::トークンが使えません: {r.text}")
                sys.exit(1)
        print("DRY_RUN のため実際には投稿していません")
        return

    token = tokens.get("threads", "THREADS_ACCESS_TOKEN")
    thread_id = publish(text, token)
    post["posted_at"] = now.strftime("%Y-%m-%d %H:%M")
    save_posts(rows)
    print(f"投稿完了 thread_id={thread_id}")

    remaining = len(pending) - 1
    print(f"残りストック: {remaining} 件")
    if remaining <= 7:
        print(f"::warning::投稿ストック残り {remaining} 件です。追加してください")


if __name__ == "__main__":
    main()
