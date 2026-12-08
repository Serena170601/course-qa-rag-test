# 本地启动脚本：加载 backend/.env，构建（如缺 jar）并前台运行后端
param(
  [string]$Root = (Join-Path $PSScriptRoot "runtime"),
  [string]$JavaExe = ""
)
$ErrorActionPreference = "Stop"

$backend = Join-Path $Root "backend"
if (-not (Test-Path (Join-Path $backend "pom.xml"))) {
  throw "未找到 $backend。请先把 course-qa-source.zip 解压到 $Root"
}

$envFile = Join-Path $backend ".env"
if (-not (Test-Path $envFile)) {
  Copy-Item (Join-Path $PSScriptRoot ".env.example") $envFile
  Write-Warning "已生成 backend/.env，请填写 EMBEDDING_API_KEY 后重新运行。"
  exit 1
}

Get-Content $envFile -Encoding UTF8 | ForEach-Object {
  $line = $_.Trim()
  if ($line -and -not $line.StartsWith('#')) {
    $idx = $line.IndexOf('=')
    if ($idx -gt 0) {
      [Environment]::SetEnvironmentVariable($line.Substring(0, $idx).Trim(), $line.Substring($idx + 1).Trim(), "Process")
    }
  }
}

if (-not (Get-NetTCPConnection -LocalPort 5432 -State Listen -ErrorAction SilentlyContinue)) {
  Write-Warning "PostgreSQL 未在 5432 监听，请先启动 PostgreSQL 16 并创建 course_qa 数据库（见 README-sut.md）。"
}

if (-not $JavaExe) {
  $JavaExe = if ($env:JAVA_HOME) { Join-Path $env:JAVA_HOME "bin\java.exe" } else { "java" }
}
$jar = Join-Path $backend "target\course-qa-backend-0.1.0.jar"
if (-not (Test-Path $jar)) {
  Write-Host "未找到 jar，执行 mvn -DskipTests package ..."
  Push-Location $backend
  & mvn -q -DskipTests package
  if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Maven 构建失败" }
  Pop-Location
}

Write-Host "后端启动中，健康检查：http://127.0.0.1:8080/api/health （Ctrl+C 停止）"
Set-Location $backend
& $JavaExe -jar $jar
