#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
mode=${1:-internal}
mkdir -p data
case "$mode" in
    internal) mkdir -p data/redis ;;
    external) ;;
    *) echo '用法: ./init.sh [internal|external]' >&2; exit 2 ;;
esac
mkdir -p logs/nginx backup
chmod 711 data logs
chmod 700 backup
if [ "$mode" = internal ] && [ ! -d data/postgres ]; then
    mkdir -m 711 data/postgres
fi
uid=$(id -u)
gid=$(id -g)
if [ "$uid" = 0 ]; then
    uid=1000
    gid=1000
fi
for dir in data/app data/app/backups data/app/attachments logs/backend; do
    if [ ! -d "$dir" ]; then
        mkdir "$dir"
        chown "$uid:$gid" "$dir"
    fi
done
if [ ! -e .env ]; then
    tmp=$(mktemp .env.XXXXXX)
    trap 'rm -f "$tmp"' EXIT
    while IFS='=' read -r key value; do
        [ -z "$key" ] && continue
        if [ "$mode" = external ]; then
            case "$key" in
                POSTGRES_*) continue ;;
                APP_DB_PASSWORD|REDIS_PASSWORD) continue ;;
            esac
        fi
        case "$key" in
            APP_UID) value=$uid ;;
            APP_GID) value=$gid ;;
            JWT_SECRET)
                if [ "$mode" = external ]; then value=; else value=$(openssl rand -hex 32); fi ;;
            *_PASSWORD) value=$(openssl rand -hex 32) ;;
        esac
        printf '%s=%s\n' "$key" "$value" >> "$tmp"
    done < .env.example
    ln "$tmp" .env
    echo '已生成 .env，请填写镜像前缀、版本和 HTTPS 地址。已有业务部署请恢复原 JWT_SECRET 和加密连接配置。'
fi
