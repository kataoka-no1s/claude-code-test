# Claude Code を動かす開発用コンテナ（Kit の共通部分）。
# 言語ランタイムはチームで追加してください（README の「言語やツールを足す」を参照）。
FROM node:22-bookworm

# git・gh・python3 は Kit の手順とフックに、bubblewrap・socat は Claude Code のサンドボックスに必要です。
RUN mkdir -p -m 755 /etc/apt/keyrings \
 && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/github-cli.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      git gh less procps \
      python3 python3-venv python3-pip \
      bubblewrap socat \
 && rm -rf /var/lib/apt/lists/*

# GitHub の SSH の URL（git@github.com:...）を、コンテナの中だけ HTTPS に読み替える。
# PC でクローンしたリポジトリの接続先が SSH のままでも、コンテナの中から gh の認証で push できる。
# Windows で共有したフォルダは所有者が root に見えるので、/workspace を信頼済みにする。
# Windows の Git が改行を CRLF にしていても、コンテナの git が全ファイルを「変更あり」と見ないようにする。
RUN git config --system url."https://github.com/".insteadOf "git@github.com:" \
 && git config --system --add url."https://github.com/".insteadOf "ssh://git@github.com/" \
 && git config --system --add safe.directory /workspace \
 && git config --system core.autocrlf input

# Claude Code 本体。コンテナのルートは読み取り専用なので、更新はイメージの作り直しで行います。
RUN npm install -g @anthropic-ai/claude-code && npm cache clean --force

# 参加者が外せない設定（managed settings）。権限バイパスのロック、サンドボックスの強制など。
COPY managed-settings.json /etc/claude-code/managed-settings.json

USER node
WORKDIR /workspace
CMD ["sleep", "infinity"]
