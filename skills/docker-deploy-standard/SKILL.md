---
name: docker-deploy-standard
description: >-
  Standardized container deployment and CI/CD delivery architecture for Web apps
  (Backend + Frontend + PostgreSQL + Redis). Use when scaffolding a new project's
  Docker Compose setup, separating source code from production deployment bundles,
  setting up internal/external DB modes, configuring bind-mount persistence,
  Nginx reverse proxy, schema migration CLI, or Gitea/Harbor Tag-release pipelines.
---

# 标准化容器部署与交付规范（Docker Deploy Standard）

本 Skill 沉淀自生产级项目实践，用于为新项目快速搭建**源码与部署包分离、开发与生产一致、内置库/外接库双模式、宿主机目录防误删持久化、以及 Tag 驱动 CI/CD 发布**的标准化部署体系。

---

## 1. 何时使用本 Skill

- 新建 Web 项目，需要搭建标准 `deploy/` 目录、本地 `docker-compose.yml`、初始化脚本与 CI/CD 流水线。
- 改造现有项目，解决 Docker 命名卷容易被 `down -v` 误删、源码直接上生产服务器、内外网/CORS/Cookie 配置混乱等问题。
- 需要跨服务器迁移 PostgreSQL 历史库并平滑升级表结构。

---

## 2. 核心架构原则（实施时必须遵守）

1. **源码与交付物分离**：生产环境不拉源码、不现场编译，只拉取镜像和不含源码的纯部署包（`<app>-deploy-<version>.tar.gz`）。
2. **双模式编排**：
   - **模式 A（内置库 4 容器）**：`deploy/docker-compose.yml`（`postgres` + `redis` + `backend` + `frontend`）。
   - **模式 B（外接库 2 容器）**：`deploy/docker-compose.external.yml`（`backend` + `frontend`）。
3. **宿主机目录直挂持久化**：开发与生产 Compose **统一**挂载 `./data/postgres`、`./data/redis`、`./data/app`、`./logs/`，禁止在主编排中依赖容易被 `docker-compose down -v` 清空的命名卷；同时在 `.gitignore` 中排除 `data/`、`logs/`、`.env`、`.env.*`、`*.dump`。
4. **最小权限运行**：
   - `postgres-init.sh` 创建独立非超管应用账号（如 `<app>`），仅授予 `public` schema 的 `USAGE, CREATE`。
   - `backend` 容器以非 root（`APP_UID:APP_GID`，默认 `1000:1000`）运行。
5. **配置分层与保守默认值**：
   - `.env`（`0600`）：存放端口、仓库前缀、镜像版本、`JWT_SECRET`、数据库与 Redis 密码（由 `init.sh` 自动生成）。
   - `config/backend.env`：存放运行策略开关（如后台定时调度 `SCHEDULING_ENABLED=false`、外部通知硬锁），首次部署/导数阶段默认保守锁定，核对后放开。
   - `REFRESH_COOKIE_SECURE` 生产默认 `true`（HTTPS），仅无域名纯 HTTP IP 临时测试时显式设 `false`。
6. **Nginx 容器内防 502 与大文件放行**：`deploy/config/nginx.conf` 反代后端必须配置 `resolver 127.0.0.11 valid=10s ipv6=off;` + 变量 `set $api backend:<port>; proxy_pass http://$api;`，并设置 `client_max_body_size 520m;`。
7. **独立 Schema CLI**：拆分 `<app>-schema inspect/upgrade` 命令行工具，严禁主服务盲目删表，严禁对运行库执行 `init-empty` / `reset`。

---

## 3. 新项目落地步骤

当为新项目生成标准部署结构时，按以下步骤执行（模板文件位于本 Skill 的 `templates/` 目录）：

### 第 1 步：确定项目占位参数

向项目确认或推断以下参数，然后复制并替换 `templates/` 中的 `{{...}}` 占位符：

| 占位符 | 说明 | 示例 |
| :--- | :--- | :--- |
| `{{APP_NAME}}` | 项目短名（小写字母/连字符） | `innovate` |
| `{{APP_DB}}` | 默认数据库名与最小权限角色名 | `innovate` |
| `{{BACKEND_PORT}}` | 后端容器内监听端口 | `8082` |
| `{{HEALTH_PATH}}` | 后端与前端健康检查路径 | `/api/v1/health` |
| `{{HARBOR_HOST}}` | 私有镜像仓库地址 | `dockerhub.shengguanda.com` |
| `{{HARBOR_PROJECT}}` | Harbor 项目名 | `innovate` |

### 第 2 步：生成 `deploy/` 纯部署包目录

从 `templates/deploy/` 复制以下文件到目标项目的 `deploy/` 目录并替换占位符：
- `deploy/docker-compose.yml`（模式 A：4 容器）
- `deploy/docker-compose.external.yml`（模式 B：2 容器）
- `deploy/init.sh`（赋予可执行权限 `chmod +x deploy/init.sh`）
- `deploy/.env.example`
- `deploy/config/backend.env`
- `deploy/config/nginx.conf`
- `deploy/config/postgres-init.sh`（赋予可执行权限）

同时确保 `deploy/config/postgresql.conf`、`deploy/config/redis.conf` 以及定制基础镜像 `deploy/images/{postgres,redis}/Dockerfile`（若需要）就位。

### 第 3 步：生成 CI/CD 流水线

从 `templates/ci/` 复制：
- `.gitea/workflows/ci.yml`：Push 分支仅跑测试与构建校验；Push Tag（`refs/tags/*`）才推送镜像到 Harbor 并发布 Release。
- `scripts/ci-release.sh`：仅打包 `deploy/` 目录下的 `docker-compose.yml`、`docker-compose.external.yml`、`.env.example`、`init.sh`、`config`，生成 `<app>-deploy-<version>.tar.gz` 与 `.sha256` 上传到 Gitea Release。

### 第 4 步：配置 `.gitignore` 与本地开发 `docker-compose.yml`

- 目标项目 `.gitignore` 必须包含：`.env`、`.env.*`（`!.env.example`）、`/data/`、`/logs/`、`*.dump`、`*.log`、`*.pem`、`*.key`。
- 仓库根目录 `docker-compose.yml` 同样采用 `./data/` 和 `./logs/` 宿主机直挂，确保本地测试数据不会因重建容器丢失。

---

## 4. 跨机历史库迁移标准作业（SOP）

```bash
# 1. 老环境导出完整结构与数据（勿加 --data-only）
docker exec <old-pg> sh -c 'pg_dump -Fc -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB}"' > /tmp/prod.dump
docker exec -u 0 <old-app> tar -czf - -C /data attachments > /tmp/attachments.tar.gz

# 2. 新环境停掉后端并确保外部通知/调度处于锁定状态
cd /opt/{{APP_NAME}}
docker-compose stop backend

# 3. 还原数据库并移交表与序列属主给最小权限应用账号
docker exec -i <new-pg> sh -c \
  'pg_restore --clean --if-exists --no-owner --no-privileges -U postgres -d "${POSTGRES_DB:-{{APP_DB}}}"' < /tmp/prod.dump
docker exec -i <new-pg> sh -c 'psql -U postgres -d "${POSTGRES_DB:-{{APP_DB}}}"' <<'EOF'
DO $$ DECLARE r RECORD; BEGIN
  FOR r IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
    EXECUTE format('ALTER TABLE public.%I OWNER TO {{APP_DB}}', r.tablename);
  END LOOP;
  FOR r IN SELECT sequence_name FROM information_schema.sequences WHERE sequence_schema = 'public' LOOP
    EXECUTE format('ALTER SEQUENCE public.%I OWNER TO {{APP_DB}}', r.sequence_name);
  END LOOP;
END $$;
EOF

# 4. 解包附件、升级结构并启动
docker-compose run --rm -T --user 0 --entrypoint sh backend \
  -c 'tar -xzf - -C /data && chown -R 1000:1000 /data/attachments' < /tmp/attachments.tar.gz
docker-compose run --rm backend {{APP_NAME}}-schema upgrade {{APP_DB}}
docker-compose run --rm backend {{APP_NAME}}-schema inspect {{APP_DB}}
docker-compose up -d --wait backend
```
