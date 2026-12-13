# X自動投稿（Python版）2026-12-11
# Make.com＋Claude API の代わりに、このPCの claude コマンド（Claudeの月額プラン）で文章を書き、Buffer API で予約する。
# 題材の選び方・ルールは Make の省エネ版と同じ（build_lean.py が書き出す lean_contents.json を使う）。
#
# 使い方:
#   python autopost.py                 … 今日の実行分（明日の朝・昼・夜の3本）を作って表示・保存するだけ（Bufferには送らない）
#   python autopost.py --post          … 作ってBufferに予約する（本番用。タスクスケジューラから毎日21時に実行）
#   python autopost.py --date 2026-12-20  … 実行日を指定（その翌日の投稿を作る）
#   python autopost.py --channels      … Bufferのチャンネル一覧（channelId の確認用）
# 必要なもの（--post のとき）:
#   buffer_key.txt  … Buffer の APIキー（https://publish.buffer.com/settings/api で作成し、本人がこのファイルに貼る）
#   buffer_channel.txt … X(@katokeikato) の channelId（--channels で確認）
import argparse, datetime, json, os, random, re, shutil, subprocess, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
POSTS = HERE / "posts"
LOG = HERE / "autopost.log"
JST = datetime.timezone(datetime.timedelta(hours=9))
SLOTS = [("1_朝_HTTP2", "朝", 8), ("2_昼_HTTP10", "昼", 13), ("3_夜_HTTP13", "夜", 20)]
MODEL = "sonnet"
SYSTEM = ("あなたはX（旧Twitter）の投稿文を書く担当です。指示に従い、投稿本文だけを出力してください。\n"
          "Xの文字数上限：見出し・本文・出典・URL・ハッシュタグをすべて含めて、日本語で合計130字以内（URLは1つ12字と数える）。"
          "超えそうなら本文を削り、見出し・出典・URL・ハッシュタグは残す。\n"
          "「〜につながる」「〜の時代です」「一緒に盛り上げましょう」のような決まり文句は使わず、具体的に書く。空行は入れない。\n"
          "日本人が普通に話す自然な日本語で書く。「〜できたら有難いです」のような、意味の通りにくい言い回しや取って付けたお礼の言葉は使わない。書いたら読み返して、不自然な文は言い直す。")


def log(msg):
    line = f"{datetime.datetime.now(JST):%Y-%m-%d %H:%M:%S} {msg}"
    print(line)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ---------- 題材の選択（Make の式と同じ計算） ----------
def evaluate(content, D, run_date, angle):
    x = run_date.timetuple().tm_yday
    def rep(m):
        expr = m.group(1)
        if expr.startswith("formatDate(now; 'YYYY-MM-DD')"):
            return run_date.isoformat()
        if expr.startswith("floor(random"):
            return str(angle)
        g = re.match(r"get\(split\('(.*)'; '(.)'\); " + re.escape(D) + r" - floor\(" + re.escape(D)
                     + r" / (\d+)\) \* \d+ \+ 1\)$", expr, re.S)
        if not g:
            raise ValueError("読めない式: " + expr[:80])
        items = g.group(1).split(g.group(2))
        return items[x % int(g.group(3))]
    return re.sub(r"\{\{(.*?)\}\}", rep, content, flags=re.S)


# ---------- X の文字数（日本語は1文字=2、URLは23、上限280） ----------
def x_length(text):
    n = 0
    for part in re.split(r"(https?://\S+)", text):
        if re.match(r"https?://", part):
            n += 23
            continue
        for ch in part:
            o = ord(ch)
            n += 1 if (o <= 0x10FF or 0x2000 <= o <= 0x200D or 0x2010 <= o <= 0x201F or 0x2032 <= o <= 0x2037) else 2
    return n


# ---------- 文章づくり（claude コマンド） ----------
def write_post(prompt):
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("claude コマンドが見つかりません")
    cmd = [exe, "-p", "--model", MODEL, "--tools", "", "--no-session-persistence", "--system-prompt", SYSTEM]
    for attempt in range(3):
        extra = "" if attempt == 0 else "\n\n【追加の条件】前回の案はXの文字数上限を超えました。日本語140字以内（URLは1つ）に収めてください。"
        r = subprocess.run(cmd, input=prompt + extra, capture_output=True, text=True, encoding="utf-8", timeout=600)
        text = re.sub(r"\n\s*\n+", "\n", r.stdout.strip())  # 空行を詰める
        if r.returncode != 0 or not text:
            log(f"claude エラー（{attempt + 1}回目）: {r.stderr.strip()[:300] or text[:300]}")
            time.sleep(30)
            continue
        if x_length(text) <= 280:
            return text
        log(f"文字数オーバー {x_length(text)}/280（{attempt + 1}回目）→ 書き直し")
    raise RuntimeError("3回試しても投稿文を作れませんでした")


# ---------- Buffer API ----------
def buffer(query):
    # キーの置き場所：環境変数 → buffer_key.txt。どちらもなければクラウドの「ネットワークシークレット」が
    # 通信の途中で Authorization ヘッダーを付けるので、ここでは付けずに送る
    kf = HERE / "buffer_key.txt"
    key = os.environ.get("BUFFER_API_KEY") or (kf.read_text(encoding="utf-8").strip() if kf.exists() else "")
    headers = {"Content-Type": "application/json", "User-Agent": "x-autopost"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request("https://api.buffer.com", data=json.dumps({"query": query}).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=60) as res:
        data = json.loads(res.read().decode())
    if data.get("errors"):
        raise RuntimeError("Buffer API エラー: " + json.dumps(data["errors"], ensure_ascii=False)[:300])
    return data["data"]


def list_channels():
    orgs = buffer("query { account { organizations { id name } } }")["account"]["organizations"]
    for o in orgs:
        print("組織:", o["name"], o["id"])
        chs = buffer('query { channels(input: { organizationId: %s }) { id name service } }' % json.dumps(o["id"]))["channels"]
        for c in chs:
            print("  チャンネル:", c["service"], c["name"], "channelId =", c["id"])


def scheduled_times():
    """Buffer に予約済みの投稿の時刻（UTC文字列 'YYYY-MM-DDTHH:MM'）の集合。二重予約を防ぐために使う"""
    try:
        orgs = buffer("query { account { organizations { id } } }")["account"]["organizations"]
        times = set()
        for o in orgs:
            q = ('query { posts(input: { organizationId: %s, filter: { status: [scheduled] } }, first: 50) '
                 '{ edges { node { dueAt } } } }' % json.dumps(o["id"]))
            for e in buffer(q)["posts"]["edges"]:
                if e["node"].get("dueAt"):
                    times.add(e["node"]["dueAt"][:16])
        return times
    except Exception as e:
        log(f"予約済み一覧を取れませんでした（重複チェックなしで続けます）: {e}")
        return set()


def schedule(text, due):
    channel = os.environ.get("BUFFER_CHANNEL_ID") or (HERE / "buffer_channel.txt").read_text(encoding="utf-8").strip()
    due_utc = due.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    q = ("mutation { createPost(input: { text: %s, channelId: %s, schedulingType: automatic, mode: customScheduled, dueAt: %s }) "
         "{ ... on PostActionSuccess { post { id dueAt } } ... on MutationError { message } } }"
         % (json.dumps(text, ensure_ascii=False), json.dumps(channel), json.dumps(due_utc)))
    r = buffer(q)["createPost"]
    if "post" not in r:
        raise RuntimeError("Buffer 予約失敗: " + r.get("message", str(r)))
    return r["post"]["id"]


# ---------- 本体 ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--post", action="store_true", help="Bufferに予約する")
    ap.add_argument("--date", help="実行日 YYYY-MM-DD（その翌日の投稿を作る）。省略時は今日")
    ap.add_argument("--channels", action="store_true", help="Bufferのチャンネル一覧を表示")
    ap.add_argument("--prompts", action="store_true", help="（クラウド用）その日の3本の指示文を prompts/ に書き出すだけ")
    ap.add_argument("--submit", help="（クラウド用）書いた3本のJSON {\"朝\":…,\"昼\":…,\"夜\":…} を確認してBufferに予約")
    a = ap.parse_args()
    if a.channels:
        return list_channels()
    if a.prompts or a.submit:
        return cloud(a)

    run_date = datetime.date.fromisoformat(a.date) if a.date else datetime.datetime.now(JST).date()
    post_date = run_date + datetime.timedelta(days=1)
    lean = json.loads((HERE / "lean_contents.json").read_text(encoding="utf-8"))
    POSTS.mkdir(exist_ok=True)
    out_file = POSTS / f"{post_date}.json"
    done = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {}
    now = datetime.datetime.now(JST)
    taken = scheduled_times() if a.post else set()

    for key, label, hour in SLOTS:
        slot = done.get(label, {})
        due = datetime.datetime.combine(post_date, datetime.time(hour), JST)
        if a.post and (slot.get("buffer_id") or due.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M") in taken):
            log(f"{post_date} {label}: 予約済みのためスキップ")
            continue
        if a.post and due <= now + datetime.timedelta(minutes=10):
            log(f"{post_date} {label}: 予約時刻 {due:%m/%d %H:%M} を過ぎているためスキップ")
            continue
        if not slot.get("text"):
            prompt = evaluate(lean["contents"][key], lean["D"], run_date, random.randint(1, 6))
            slot = {"text": write_post(prompt), "x_length": None}
            slot["x_length"] = x_length(slot["text"])
        if a.post:
            slot["buffer_id"] = schedule(slot["text"], due)
            log(f"{post_date} {label}: Buffer に予約しました（{due:%m/%d %H:%M}、{slot['x_length']}/280）")
        done[label] = slot
        out_file.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n===== {post_date} {label}（{slot['x_length']}/280） =====\n{slot['text']}")
    log(f"{post_date} 分 完了 → {out_file}")


# ---------- クラウドの定期タスク用：文章はクラウドのClaude自身が書く ----------
def cloud(a):
    run_date = datetime.date.fromisoformat(a.date) if a.date else datetime.datetime.now(JST).date()
    post_date = run_date + datetime.timedelta(days=1)
    if a.prompts:
        lean = json.loads((HERE / "lean_contents.json").read_text(encoding="utf-8"))
        (HERE / "prompts").mkdir(exist_ok=True)
        for key, label, hour in SLOTS:
            f = HERE / "prompts" / f"{label}.txt"
            f.write_text(SYSTEM + "\n\n" + evaluate(lean["contents"][key], lean["D"], run_date, random.randint(1, 6)), encoding="utf-8")
            print(f"{post_date} {hour}時（{label}）の指示文: {f}")
        return
    posts = json.loads(Path(a.submit).read_text(encoding="utf-8"))
    over = {k: x_length(t) for k, t in posts.items() if x_length(t) > 280}
    missing = [label for _, label, _ in SLOTS if not posts.get(label, "").strip()]
    if over or missing:
        raise RuntimeError(f"予約していません。文字数オーバー: {over}（上限280）／空の枠: {missing}。直して再実行してください")
    now = datetime.datetime.now(JST)
    taken = scheduled_times()
    for _, label, hour in SLOTS:
        due = datetime.datetime.combine(post_date, datetime.time(hour), JST)
        if due <= now + datetime.timedelta(minutes=10):
            log(f"{post_date} {label}: 予約時刻を過ぎているためスキップ")
            continue
        if due.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M") in taken:
            log(f"{post_date} {label}: {due:%m/%d %H:%M} はすでに予約があるためスキップ")
            continue
        text = re.sub(r"\n\s*\n+", "\n", posts[label].strip())
        pid = schedule(text, due)
        log(f"{post_date} {label}: Buffer に予約しました（{due:%m/%d %H:%M}、{x_length(text)}/280、id {pid}）")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"失敗: {e}")
        sys.exit(1)
