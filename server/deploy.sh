#!/usr/bin/env bash
# 一脉相传 后端部署脚本（Ubuntu 22.04）
#
# 用法：把整个 server 目录上传到服务器后，在该目录内执行：
#   bash deploy.sh
#
# 可用环境变量覆盖：
#   APP_ROOT=/opt/yimaixiangchuan  PORT=8101
set -euo pipefail

APP_ROOT="${APP_ROOT:-/opt/yimaixiangchuan}"
APP_DIR="$APP_ROOT/server"
PORT="${PORT:-8101}"
SERVICE="yimaixiangchuan"
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ROOT="$(dirname "$SOURCE_DIR")"

echo "==> 安装系统依赖（ffmpeg 用于抽音频，必需）"
sudo apt-get update -qq
sudo apt-get install -y -qq ffmpeg python3-venv rsync >/dev/null

echo "==> 同步代码到 $APP_DIR"
sudo mkdir -p "$APP_ROOT"
sudo chown "$USER":"$USER" "$APP_ROOT"
rsync -a --exclude data --exclude venv --exclude .env "$SOURCE_DIR"/ "$APP_DIR"/
if [ -d "$SOURCE_ROOT/web" ]; then
  rsync -a "$SOURCE_ROOT/web"/ "$APP_ROOT/web"/
  echo "    网页端已同步到 $APP_ROOT/web"
fi

echo "==> 创建虚拟环境并安装依赖"
if [ ! -d "$APP_DIR/venv" ]; then
  python3 -m venv "$APP_DIR/venv"
fi
"$APP_DIR/venv/bin/pip" install -q -i https://pypi.tuna.tsinghua.edu.cn/simple --upgrade pip
"$APP_DIR/venv/bin/pip" install -q -i https://pypi.tuna.tsinghua.edu.cn/simple -r "$APP_DIR/requirements.txt"

echo "==> 初始化环境变量"
if [ ! -f "$APP_DIR/.env" ]; then
  cat > "$APP_DIR/.env" <<'EOF'
# ASR：hy 走腾讯混元 ASR（只接受公网 URL），whisper 走本地模型（1.9GB 内存不推荐）
LABLENS_ASR_PROVIDER=hy
HY_ASR_BASE_URL=https://tokenhub.tencentmaas.com
HY_ASR_API_KEY=
HY_ASR_MODEL=hy-asr-3.0-preview
# ASR 回源拉取音频的公网前缀，需与对外访问地址一致
LABLENS_PUBLIC_BASE=http://<你的服务器IP>:8080

# 结构化用的 LLM（OpenAI 兼容接口）
LABLENS_LLM_BASE_URL=
LABLENS_LLM_API_KEY=
LABLENS_LLM_MODEL=
EOF
  chmod 600 "$APP_DIR/.env"
  echo "    已生成 $APP_DIR/.env，请填入密钥后执行：sudo systemctl restart $SERVICE"
fi

echo "==> 注册 systemd 服务"
sudo tee "/etc/systemd/system/$SERVICE.service" >/dev/null <<EOF
[Unit]
Description=Yimaixiangchuan Backend
After=network.target

[Service]
User=$USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port $PORT
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now "$SERVICE"
sudo systemctl restart "$SERVICE"

sleep 3
echo "==> 健康检查"
if curl -sf "http://127.0.0.1:$PORT/api/health"; then
  echo ""
  echo "部署完成：后端监听 127.0.0.1:$PORT"
else
  echo "健康检查失败，查看日志：journalctl -u $SERVICE -n 80 --no-pager"
  exit 1
fi

cat <<'NGINX'

==> 下一步：nginx 对外暴露（手动执行）

新增一个独立 server 块（不碰现有 vita-demo 站点）：

  sudo tee /etc/nginx/sites-available/yimaixiangchuan >/dev/null <<'CONF'
  server {
      listen 8080;
      server_name _;

      client_max_body_size 200m;
      proxy_read_timeout 300s;

      location / {
          proxy_pass http://127.0.0.1:8101;
          proxy_http_version 1.1;
          proxy_set_header Host $host;
          proxy_set_header X-Real-IP $remote_addr;
          proxy_buffering off;
      }
  }
  CONF

  sudo ln -sf /etc/nginx/sites-available/yimaixiangchuan /etc/nginx/sites-enabled/
  sudo nginx -t && sudo systemctl reload nginx

然后在腾讯云控制台安全组放行 TCP 8080。
访问 http://<你的服务器IP>:8080
NGINX
