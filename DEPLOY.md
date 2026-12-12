# pan-tools 部署指南

## 架构概览

本项目通过项目根目录的 `docker-compose.yml` 编排 4 个服务，复用同一台服务器上已有的 PostgreSQL 容器：

- **`migrate`**（一次性初始化容器）：启动前执行 `alembic upgrade head`，避免 `api` 与 `worker` 并发迁移冲突。
- **`api`**（FastAPI + Uvicorn，端口 `8010`，仅内网访问）：提供 `/api/*` 接口、网盘/微博/贴吧扫码登录、文件流式上传/下载。
- **`worker`**（Python 后台任务进程）：每 2 秒轮询数据库任务，执行批量转存、批量分享、统计同步、贴吧同步、微博/漫剧发帖。
- **`frontend`**（Nginx + React/Vite 静态构建产物）：托管 SPA 页面，并将 `/api/*` 反向代理至 `api:8010`（已配置 4GB 上传上限与流式传输）。

> [!IMPORTANT]
> **`api` 和 `worker` 均必须保持单实例（单进程 / 单副本）**：
> - `api` 的扫码登录会话（百度/夸克/迅雷/微博/贴吧）与后台上传/下载线程保存在进程内存中，多 worker/多副本会导致扫码轮询失效。
> - `worker` 轮询 `jobs` 表未使用行锁抢占，多副本会导致任务重复执行。

---

## 第一步：将已有 PostgreSQL 容器接入共享 Docker 网络

1. 先查看服务器上 PostgreSQL 容器的名称和当前所在网络：

```bash
docker ps
docker inspect <pg容器名> --format '{{json .NetworkSettings.Networks}}'
```

2. 按实际情况二选一：
   - **情况 A：PostgreSQL 已在某个自定义网络中**（例如 `1panel-network`、`postgres_default`，非默认的 `bridge`）  
     直接记下该网络名，填入根目录 `.env` 的 `DB_DOCKER_NETWORK` 即可。
   - **情况 B：PostgreSQL 仅在默认的 `bridge` 网络中**（默认 `bridge` 不支持容器名 DNS 解析）  
     创建一个自定义网络并将现有 PG 容器热接入（**无需重启 PG 容器**）：

```bash
docker network create pan-db-net
docker network connect pan-db-net <pg容器名>
```

---

## 第二步：配置根目录 `.env`

在项目根目录复制模板并编辑：

```bash
cp .env.example .env
```

重点检查以下字段：

1. **`DB_DOCKER_NETWORK`**：填第一步确认的网络名（如 `pan-db-net`）。
2. **`DATABASE_URL`**：把原开发配置里的公网 IP（如 `120.25.120.61`）改成 **PostgreSQL 容器名**，端口使用容器内部端口 `5432`：
   ```env
   DATABASE_URL=postgresql+psycopg://app_user:<密码>@<pg容器名>:5432/pan
   ```
3. **`COOKIE_FERNET_KEY`**：如果连接的是已有数据库，**必须保持与原加密密钥一致**，否则已绑定的网盘/微博/贴吧 Cookie 无法解密。
4. **`COOKIE_SECURE`**：使用 HTTPS 域名访问时设为 `true`；仅用 HTTP/IP 端口访问时设为 `false`。
5. **`DOUBAO_MODEL` 等变量**：**切勿在值末尾同行写 `# 注释`**（例如 `DOUBAO_MODEL=ep-xxx #2.0 mini`），Docker Compose 的 `env_file` 会把 `#` 及后续内容当作值的一部分。

---

## 第三步：首次启动（注意已有库的 Alembic 版本表）

### 情况 A：新库，或一直使用 Alembic 管理迁移

直接构建并启动即可：

```bash
docker compose up -d --build
```

### 情况 B：已有库此前是通过 `AUTO_CREATE_TABLES=true` 建表的

如果库里表已经存在但还没有 `alembic_version` 表（或版本落后），直接跑 `alembic upgrade head` 可能会报 `relation "users" already exists`。  
可先构建后端镜像并检查当前迁移状态：

```bash
docker compose build migrate
docker compose run --rm migrate alembic current
```

若确认表结构已与最新代码（`027_tieba_accounts`）一致，先标记版本号再启动：

```bash
docker compose run --rm migrate alembic stamp head
docker compose up -d --build
```

---

## 第四步（可选）：接入宿主机 HTTPS 反向代理

如果宿主机已有 Nginx / Caddy / 1Panel / 宝塔 负责域名与 HTTPS：

1. 在 `.env` 中设置 `FRONTEND_BIND_IP=127.0.0.1`、`FRONTEND_PORT=8080`、`COOKIE_SECURE=true`。
2. 宿主机反代配置将流量转发到 `http://127.0.0.1:8080`，并同样放开大文件上传与关闭缓冲：

```nginx
client_max_body_size 4G;

location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_request_buffering off;
    proxy_buffering off;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;
}
```

---

## 常用运维命令

```bash
# 查看各服务状态
docker compose ps

# 查看实时日志
docker compose logs -f api worker frontend

# 拉取代码后重新构建并更新
git pull
docker compose up -d --build
```

> [!NOTE]
> - 微博发帖图片由 `api` 写入、由 `worker` 读取，二者已通过命名卷 `weibo_uploads` 共享 `/app/data/weibo_uploads`。
> - “保存到本地”功能默认写入命名卷 `pan_downloads`（容器内 `/app/downloads`）；如需直接落盘到宿主机指定目录，可将 `docker-compose.yml` 中 `api.volumes` 的 `pan_downloads:/app/downloads` 改为 `/你的宿主机目录:/app/downloads`。
> - 若需要在 Linux 容器中支持贴吧上传 HEIC/HEIF 苹果原图转 JPEG，可在 `backend/Dockerfile` 中额外安装 `ffmpeg` 或在 `pyproject.toml` 中引入 `pillow-heif`。
