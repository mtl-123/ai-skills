#!/usr/bin/env bash
set -euo pipefail

if [[ ${CI_REF:?} != refs/tags/* ]]; then
    echo '发布部署包需要 Git 标签' >&2
    exit 1
fi

version=${CI_REF#refs/tags/}
server_url=${GITEA_SERVER_URL:?}
server_url=${server_url%/}
repository=${GITEA_REPOSITORY:?}
token=${GITEA_TOKEN:?}

work_dir=$(mktemp -d)
trap 'rm -rf "$work_dir"' EXIT

package_name="{{APP_NAME}}-deploy-${version}.tar.gz"
package_path="${work_dir}/${package_name}"
checksum_name="${package_name}.sha256"
checksum_path="${work_dir}/${checksum_name}"

tar -czf "$package_path" -C deploy \
    docker-compose.yml \
    docker-compose.external.yml \
    .env.example \
    init.sh \
    config

(
    cd "$work_dir"
    sha256sum "$package_name" > "$checksum_name"
)

auth_header="Authorization: token ${token}"

extract_release_id() {
    python3 -c 'import json, sys; print(json.load(sys.stdin).get("id", ""))'
}

find_asset_id() {
    python3 -c 'import json, sys
target = sys.argv[1]
for item in json.load(sys.stdin):
    if item.get("name") == target:
        print(item.get("id", ""))
        break
' "$1"
}

upload_release_asset() {
    local release_id=$1 filename=$2 filepath=$3
    local assets_url="${server_url}/api/v1/repos/${repository}/releases/${release_id}/assets"
    local existing_id code resp_file="${work_dir}/asset_resp.txt"

    existing_id=$(curl -fsS -H "$auth_header" "$assets_url" | find_asset_id "$filename" || true)
    if [[ -n $existing_id ]]; then
        curl -fsS -X DELETE -H "$auth_header" "${assets_url}/${existing_id}" >/dev/null
    fi

    code=$(curl -sS -o "$resp_file" -w '%{http_code}' -X POST -H "$auth_header" \
        -F "attachment=@${filepath}" "${assets_url}?name=${filename}")
    if [[ $code != 2* ]]; then
        echo "上传 Gitea 发行版附件失败 (HTTP ${code}): $(cat "$resp_file")" >&2
        exit 1
    fi
    echo "已上传 Gitea 发行版附件: ${filename}"
}

tag_url="${server_url}/api/v1/repos/${repository}/releases/tags/${version}"
release_resp="${work_dir}/release.json"
http_code=$(curl -sS -o "$release_resp" -w '%{http_code}' -H "$auth_header" "$tag_url")

if [[ $http_code == "200" ]]; then
    release_id=$(extract_release_id < "$release_resp")
elif [[ $http_code == "404" ]]; then
    release_notes="### {{APP_NAME}} ${version} 生产纯部署包\n\n- 包含 \`docker-compose.yml\`（内置 4 容器）、\`docker-compose.external.yml\`（外接 2 容器）、\`.env.example\`、\`init.sh\` 与 \`config/\`\n- 下载解压后执行 \`./init.sh internal\` 或 \`./init.sh external\`，填入 \`VERSION=${version}\` 即可启动。"
    payload=$(printf '{"tag_name":"%s","name":"%s","body":"%s","draft":false,"prerelease":false}' \
        "$version" "$version" "$release_notes")
    create_resp="${work_dir}/create_release.json"
    create_code=$(curl -sS -o "$create_resp" -w '%{http_code}' -X POST \
        -H "$auth_header" -H 'Content-Type: application/json' -d "$payload" \
        "${server_url}/api/v1/repos/${repository}/releases")
    if [[ $create_code != 2* ]]; then
        echo "创建 Gitea 发行版失败 (HTTP ${create_code}): $(cat "$create_resp")" >&2
        exit 1
    fi
    release_id=$(extract_release_id < "$create_resp")
else
    echo "查询 Gitea 发行版失败 (HTTP ${http_code}): $(cat "$release_resp")" >&2
    exit 1
fi

upload_release_asset "$release_id" "$package_name" "$package_path"
upload_release_asset "$release_id" "$checksum_name" "$checksum_path"
