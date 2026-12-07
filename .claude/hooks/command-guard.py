#!/usr/bin/env python3
"""Claude Code の PreToolUse フック（Bash 用）。

コマンドの意味を判断できない人でも安全に使えるように、Claude がコマンドを
実行する前に中身を見て、次の3通りに振り分けます。

- 取り消せない操作・Kitの方針で使わない操作 … 止める（deny）。理由は Claude に返り、
  Claude が利用者に説明する
- 外に出る操作（GitHubへの送信、外部との通信、パッケージの追加）… 日本語の説明を
  付けて確認を出す（ask）。説明は確認ダイアログに表示される
  ただし GitHub への送信は、コンテナで gh auth login していなければ止めて、
  PC から push するよう案内する（既定では push は人が PC で行う）
- コミット … 止めて、/checkpoint で点検してから人が PC でコミットするよう案内する
  （このKitでは、コミットは人が PC のターミナルで行う）
- それ以外 … 何も出力せず、ふだんの権限の流れに任せる

パターンで見分けるため、完全な壁ではありません。最後の壁はサンドボックスです。
このスクリプトは標準ライブラリだけで動きます（python3 があれば追加のインストールは不要）。
"""

import json
import os
import re
import shlex
import subprocess
import sys

# コマンドの始まりとみなす位置（行頭、区切り記号、サブシェルの中など）
START = r"(?:^|[\s;&|(`{'\"]|\$\()"
# 1つのコマンドの中（次の区切り記号まで）
ARGS = r"[^;&|\n]*"


def rx(pattern):
    return re.compile(START + pattern)


# 止めるもの：（パターン, 何をする操作か）
DENY_RULES = [
    (rx(r"sudo\b"), "管理者権限（sudo）でコマンドを実行する操作"),
    (rx(r"su\s"), "別のユーザー（su）に切り替える操作"),
    (rx(r"rm\b" + ARGS + r"(?:\s-[a-zA-Z]*[rR][a-zA-Z]*|\s--recursive)\b"),
     "フォルダを中身ごと削除する操作（rm -r）"),
    (rx(r"git\s+(?:-\S+\s+)*reset\b" + ARGS + r"--hard"),
     "コミットしていない変更をすべて捨てる操作（git reset --hard）"),
    (rx(r"git\s+(?:-\S+\s+)*clean\b"),
     "Gitの管理外のファイルをまとめて削除する操作（git clean）"),
    (rx(r"git\s+(?:-\S+\s+)*checkout\b" + ARGS + r"\s--(?:\s|$)"),
     "ファイルの変更を捨てる操作（git checkout --）"),
    (rx(r"git\s+(?:-\S+\s+)*checkout\s+\.(?:\s|$)"),
     "ファイルの変更を捨てる操作（git checkout .）"),
    (rx(r"git\s+(?:-\S+\s+)*restore\s(?!" + ARGS + r"--staged)"),
     "ファイルの変更を捨てる操作（git restore）"),
    (rx(r"git\s+(?:-\S+\s+)*branch\b" + ARGS + r"\s-D\b"),
     "マージしていないブランチを強制的に削除する操作（git branch -D）"),
    (rx(r"git\s+(?:-\S+\s+)*stash\s+(?:drop|clear)\b"),
     "退避した変更を捨てる操作（git stash drop / clear）"),
    (rx(r"git\s+(?:-\S+\s+)*push\b" + ARGS + r"(?:--force|\s-f\b|\s\+\S)"),
     "リモートの履歴を上書きする操作（強制push）"),
    (rx(r"(?:ssh|scp|sftp)\b"),
     "SSHでほかのサーバーにつなぐ操作（このKitではGitHubにHTTPSでつなぎます）"),
    (rx(r"gh\s+auth\b"), "GitHubの認証情報を表示・変更する操作（認証は人が行います）"),
    (rx(r"gh\s+(?:secret|ssh-key|gpg-key)\b"), "GitHubの秘密情報や鍵を操作する操作"),
    (rx(r"gh\s+api\b"), "GitHubのAPIを直接呼ぶ操作（何でもできてしまうため）"),
    (rx(r"gh\s+repo\s+(?:delete|edit|rename|archive)\b"),
     "GitHubのリポジトリを削除・変更する操作"),
    (re.compile(r"\.config/gh\b|hosts\.yml\b|\.git-credentials\b"),
     "GitHubの認証情報ファイルに触れる操作"),
    (re.compile(r"\.claude/\.credentials\.json\b"),
     "Claudeのログイン情報ファイルに触れる操作"),
    (rx(r"docker(?:-compose)?(?=\s|$)"),
     "Dockerを操作する操作（このKitではコンテナの中からDockerを使いません）"),
]

DENY_MESSAGE = (
    "このコマンドは、Kitの初心者向けの保護（.claude/hooks/command-guard.py）で止めています。"
    "止めた理由：{reasons}。"
    "このコマンドは実行せず、別の書き方での実行も試さないでください。"
    "利用者には、何をしたかったのかと、実行するとどうなるか（取り消せるかどうか）を、"
    "専門用語を使わない日本語で説明してください。"
    "どうしても必要な場合は、主催者かメンバーに相談したうえで、人がターミナルで実行するよう伝えてください。"
)

PACKAGE_ADD = re.compile(
    START + r"(?:npm\s+(?:install|i|add)|yarn\s+add|pnpm\s+(?:add|install|i)|"
    r"pip3?\s+install|python3?\s+-m\s+pip\s+install|uv\s+(?:add|pip\s+install)|"
    r"composer\s+require|cargo\s+add|go\s+get|gem\s+install|bundle\s+add)\b(" + ARGS + r")"
)


def run_git(args):
    try:
        out = subprocess.run(["git"] + args, capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def clean_url(url):
    # URL に埋め込まれた認証情報（user:token@）は表示しない
    return re.sub(r"//[^/@\s]+@", "//", url)


def segment_after(match, command):
    """マッチした位置から、次の区切り記号までの文字列を返す。"""
    rest = command[match.end():]
    return re.split(r"[;&|\n]", rest, maxsplit=1)[0]


def words(text):
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def explain_push(command):
    m = re.search(START + r"git\s+(?:-\S+\s+)*push\b", command)
    if not m:
        return None
    args = [w for w in words(segment_after(m, command)) if not w.startswith("-")]
    branch_now = run_git(["rev-parse", "--abbrev-ref", "HEAD"]) or "（不明）"
    if args:
        remote = args[0]
        branch = args[1] if len(args) > 1 else branch_now
    else:
        upstream = run_git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])
        remote = upstream.split("/", 1)[0] if upstream else "origin"
        branch = branch_now
    url = clean_url(run_git(["remote", "get-url", remote]) or "（不明）")
    warn = ""
    if branch.split(":")[-1] in ("main", "master"):
        warn = "送り先が main です。チームの約束では main には直接送らず、プルリクエストを使います。"
    return (
        "【GitHubへの送信】ブランチ「{b}」のコミットを、{r}（{u}）に送ります。"
        "送ったコードはチームのメンバーが見られるようになります。{w}"
        "送り先がチームのリポジトリでない、またはpushを頼んだ覚えがなければ「No」を選んでください。"
    ).format(b=branch, r=remote, u=url, w=warn)


def explain_curl(command):
    m = re.search(START + r"(curl|wget)\b", command)
    if not m:
        return None
    seg = segment_after(m, command)
    hosts = sorted(set(re.findall(r"https?://([^/\s'\"]+)", seg)))
    where = "、".join(hosts) if hosts else "（コマンドから読み取れません）"
    sending = re.search(r"(?:\s-d\b|\s--data|\s-F\b|\s--form|\s-T\b|\s--upload|-X\s*(?:POST|PUT|PATCH|DELETE)|--post)", seg)
    if sending:
        return (
            "【外部へのデータ送信】インターネット上の {h} にデータを送ります。"
            "送る中身に秘密情報や案件の情報が含まれていないか分からなければ「No」を選んでください。"
        ).format(h=where)
    return (
        "【外部との通信】インターネット上の {h} からデータを取得します。"
        "知らない接続先なら「No」を選び、何のためか聞いてください。"
    ).format(h=where)


def explain_packages(command):
    notes = []
    for m in PACKAGE_ADD.finditer(command):
        names = [w for w in words(m.group(1)) if not w.startswith("-")]
        # requirements.txt や package.json からの一括インストール（名前の指定なし）は対象外
        names = [n for n in names if not n.endswith((".txt", ".toml", ".json", ".lock")) and n not in (".",)]
        if names:
            notes.append(
                "【パッケージの追加】{p} を新しく追加します。"
                "名前がよく似た偽物のパッケージもあります。聞いたことがない名前なら「No」を選び、"
                "何のためのものか聞いてください。".format(p="、".join(names))
            )
    return " ".join(notes) or None


ASK_RULES = [
    explain_push,
    lambda c: ("【プルリクエストの作成】GitHubにプルリクエストを作ります。チームのメンバーが見られるようになります。"
               "頼んだ覚えがなければ「No」を選んでください。")
    if re.search(START + r"gh\s+pr\s+create\b", c) else None,
    lambda c: ("【mainへの取り込み】プルリクエストを main に取り込みます。取り消すには手間がかかります。"
               "別のメンバーが差分を確認済みでなければ「No」を選んでください。")
    if re.search(START + r"gh\s+pr\s+merge\b", c) else None,
    lambda c: ("【GitHubへの書き込み】GitHubにコメントや変更を書き込みます。チームのメンバーが見られます。"
               "頼んだ覚えがなければ「No」を選んでください。")
    if re.search(START + r"gh\s+(?:pr|issue)\s+(?:comment|create|close|reopen|edit|review)\b", c)
    and not re.search(START + r"gh\s+pr\s+create\b", c) else None,
    lambda c: ("【GitHubのリポジトリ作成】GitHubに新しいリポジトリを作ります。公開範囲（public / private）に注意してください。"
               "頼んだ覚えがなければ「No」を選んでください。")
    if re.search(START + r"gh\s+repo\s+(?:create|fork)\b", c) else None,
    lambda c: ("【pushの送り先の変更】Gitの送り先（リモート）を追加・変更します。"
               "変更後の送り先がチームのリポジトリか分からなければ「No」を選んでください。")
    if re.search(START + r"git\s+(?:-\S+\s+)*remote\s+(?:add|set-url|rename)\b", c) else None,
    explain_curl,
    explain_packages,
]


# GitHub に書き込む操作（コンテナで GitHub の認証をしていなければ、PC で人が行う）
GITHUB_WRITE = re.compile(
    START + r"(?:git\s+(?:-\S+\s+)*push\b|gh\s+(?:pr|issue|release)\s+"
    r"(?:create|merge|comment|close|reopen|edit|review)\b|gh\s+repo\s+(?:create|fork)\b)"
)

NO_AUTH_MESSAGE = (
    "このコンテナでは GitHub の認証をしていないため、GitHub への送信（push やプルリクエストの作成）はできません。"
    "このKitでは、push は人が自分のPC（Mac / Windows）から、いつもの方法（SSH でもパスワードでも）で行います。"
    "コマンドは実行せず、別の書き方も試さないでください。"
    "利用者には、コミットまで済んでいることと、PC のターミナルでリポジトリのフォルダの中から "
    "git diff で変更を確かめてから git push すること、プルリクエストは GitHub の画面で作れることを、"
    "専門用語を使わない日本語で伝えてください。"
)


# コミット（このKitでは、コミットは人が PC のターミナルで行う）
# git -c user.name=x commit や git -C <フォルダ> commit のように、値を取るオプションも飛ばす
GIT_COMMIT = re.compile(START + r"git\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*commit\b")

COMMIT_MESSAGE = (
    "このKitでは、コミットは人が自分のPC（Mac / Windows）のターミナルで行います。Claude はコミットしません。"
    "コマンドは実行せず、別の書き方も試さないでください。"
    "利用者には、変更が済んでいることと、/checkpoint と入力すると変更を点検して"
    "PC で実行するコミットのコマンドを示せることを、専門用語を使わない日本語で伝えてください。"
)


def github_auth_in_container():
    """コンテナの中で gh auth login 済みか（~/.config/gh/hosts.yml があるか）。"""
    config = os.environ.get("GH_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".config", "gh")
    return os.path.isfile(os.path.join(config, "hosts.yml"))


def decide(command, github_auth=None):
    """(decision, reason) を返す。decision は 'deny'、'ask'、None のいずれか。"""
    denied = [label for pattern, label in DENY_RULES if pattern.search(command)]
    if denied:
        return "deny", DENY_MESSAGE.format(reasons="、".join(dict.fromkeys(denied)))
    if GIT_COMMIT.search(command):
        return "deny", COMMIT_MESSAGE
    if GITHUB_WRITE.search(command):
        if github_auth is None:
            github_auth = github_auth_in_container()
        if not github_auth:
            return "deny", NO_AUTH_MESSAGE
    notes = [n for n in (rule(command) for rule in ASK_RULES) if n]
    if notes:
        return "ask", " ".join(notes)
    return None, None


def main():
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            return
        command = (data.get("tool_input") or {}).get("command") or ""
        decision, reason = decide(command)
    except Exception as exc:  # 点検に失敗したときは、黙って通さず確認に回す
        decision = "ask"
        reason = ("【点検できませんでした】コマンドの点検中にエラーが起きました（{e}）。"
                  "内容が分からなければ「No」を選んでください。").format(e=type(exc).__name__)
    if decision is None:
        return
    json.dump({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
