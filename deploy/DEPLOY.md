# 文枢（PaperForge v2.7.0）服务器一键部署指南（Docker Compose）

## 1. 准备服务器环境

建议配置：Linux（Ubuntu 22.04+），最低 2 核 2G 内存，已安装 Docker 与 Docker Compose 插件。

```bash
curl -fsSL https://get.docker.com | sh
docker compose version
```

## 2. 拉取代码并配置环境变量

```bash
git clone <你的仓库地址> paperforge-web
cd paperforge-web
cp .env.web.example .env.web
```

生成两个强随机安全密钥并填入 `.env.web` 的 `APP_SECRET_KEY` 与 `KEY_ENCRYPTION_SECRET`：

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

同时务必修改：
- `POSTGRES_PASSWORD`：数据库强密码
- `ADMIN_EMAIL` / `ADMIN_PASSWORD` / `ADMIN_USERNAME`：预设管理员（首次启动自动初始化，密码不少于 8 位）
- `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD` / `SMTP_FROM`：邮箱验证码发信服务
- `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`：平台默认大模型（留空时用户仍可开启 BYOK 自有 Key）

> 如果初期尚未配置 SMTP，可临时在 `.env.web` 设置 `REQUIRE_EMAIL_VERIFICATION=false`，配置好后即可在**管理端后台界面**一键开启，无需重启。

## 3. 启动全部服务

```bash
docker compose --env-file .env.web config --quiet
docker compose --env-file .env.web up -d --build
docker compose --env-file .env.web ps
docker compose --env-file .env.web logs -f api worker
```

打开 `http://<服务器公网IP>` 即可访问：
- 使用 `ADMIN_EMAIL` / `ADMIN_PASSWORD` 登录；
- 点击顶栏 **「🛡 管理后台」** 实时调控 **新用户初始赠送额度**、最低启动额度、开放注册开关、邮箱验证码开关，以及给指定用户发放/调整积分。

## 4. 绑定域名与 HTTPS（推荐）

1. 将域名 A 记录解析到服务器公网 IP；
2. 使用 Certbot 申请 Let's Encrypt 证书，把 `fullchain.pem` 和 `privkey.pem` 放到 `./deploy/certs/`；
3. 在 `docker-compose.yml` 中取消 `443:443` 与 `./deploy/certs` 挂载注释；
4. 在 `deploy/nginx.conf` 中取消 HTTPS `server` 块注释并修改 `server_name`；
5. 在 `.env.web` 中将 `COOKIE_SECURE=true`；
6. 重启网关与 API：

```bash
docker compose --env-file .env.web up -d nginx api
```

## 5. 版本升级与命名卷权限迁移（旧版 root 镜像 → UID 10001）

新版本容器以非 root 用户 `paperforge (10001:10001)` 运行。若您是从旧版 `root` 镜像升级，务必先为历史命名卷 `app_blobs` 修正属主，否则上传图片/导出文件可能报权限不足：

```bash
git pull
docker compose --env-file .env.web build api worker
docker compose --env-file .env.web run --rm --user 0 --entrypoint sh api -c "mkdir -p /app/data/uploads /app/data/exports /app/data/figures /app/data/templates && chown -R 10001:10001 /app/data"
docker compose --env-file .env.web up -d
```

## 6. 常用运维命令

```bash
# 查看日志
docker compose --env-file .env.web logs -f api worker nginx

# 命令行手动创建/提权管理员
docker compose --env-file .env.web exec api paperforge create-admin --email admin2@example.com --password YourStrongPassword

# 命令行手动发放积分
docker compose --env-file .env.web exec api paperforge grant-credits --email user@example.com --amount 20000 --reason "活动赠送"

# 数据库备份
docker compose --env-file .env.web exec -T postgres pg_dump -U paperforge paperforge > backup_$(date +%F).sql

# 数据库恢复
cat backup_YYYY-MM-DD.sql | docker compose --env-file .env.web exec -T postgres psql -U paperforge paperforge

# 数据库定时备份脚本（默认保留 7 天）
sh deploy/backup_pg.sh

# 清理过期令牌、验证码、历史任务事件与旧导出文件
docker compose --env-file .env.web exec api paperforge cleanup --days 30 --export-days 7

# 更新版本
git pull
docker compose --env-file .env.web up -d --build
```

## 7. 定时备份与轻量错误告警（v2.7.0）

- **PostgreSQL 每日定时备份**（自动验证 `.sql.gz` 完整性并保留最近 7 天，避免覆盖/误删旧备份）：
  ```bash
  crontab -e
  # 每天凌晨 03:00 执行备份
  0 3 * * * cd /path/to/paperforge-web && sh deploy/backup_pg.sh >> ./backups/backup.log 2>&1
  ```
- **轻量 Webhook 错误告警**（兼容通用 JSON / 飞书 / 钉钉机器人）：在 `.env.web` 中配置 `ALERT_WEBHOOK_URL` 与 `ALERT_COOLDOWN_SECONDS=300`（默认 5 分钟冷却防告警风暴）。启用后，API 未捕获异常、Worker 任务异常与僵死任务恢复将自动推送告警。
- **网关限流生效**：[nginx.conf](nginx.conf) 已内置 `auth_login_zone`（10r/m）与 `auth_code_zone`（5r/m），修改配置后请执行 `docker compose --env-file .env.web up -d --force-recreate nginx` 重载。
