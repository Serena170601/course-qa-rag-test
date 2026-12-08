#!/usr/bin/env bash
# 本地启动脚本：加载 backend/.env，构建（如缺 jar）并前台运行后端
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${1:-$HERE/runtime}"
BACKEND="$ROOT/backend"

if [ ! -f "$BACKEND/pom.xml" ]; then
  echo "未找到 $BACKEND。请先把 course-qa-source.zip 解压到 $ROOT" >&2
  exit 1
fi

if [ ! -f "$BACKEND/.env" ]; then
  cp "$HERE/.env.example" "$BACKEND/.env"
  echo "已生成 backend/.env，请填写 EMBEDDING_API_KEY 后重新运行。" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1091
. "$BACKEND/.env"
set +a

if ! (echo > /dev/tcp/127.0.0.1/5432) >/dev/null 2>&1; then
  echo "警告：PostgreSQL 未在 5432 监听，请先启动 PostgreSQL 16 并创建 course_qa 数据库（见 README-sut.md）。" >&2
fi

JAR="$BACKEND/target/course-qa-backend-0.1.0.jar"
if [ ! -f "$JAR" ]; then
  echo "未找到 jar，执行 mvn -DskipTests package ..."
  (cd "$BACKEND" && mvn -q -DskipTests package)
fi

echo "后端启动中，健康检查：http://127.0.0.1:8080/api/health （Ctrl+C 停止）"
cd "$BACKEND"
exec "${JAVA_HOME:+$JAVA_HOME/bin/}java" -jar "$JAR"
