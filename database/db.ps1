# 本机 PostgreSQL 17 控制脚本（D:\pg17 的 zip 版，未注册 Windows 服务）
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File database\db.ps1 status
#   powershell -NoProfile -ExecutionPolicy Bypass -File database\db.ps1 start
#   powershell -NoProfile -ExecutionPolicy Bypass -File database\db.ps1 stop
param([ValidateSet('start', 'stop', 'restart', 'status')][string]$Action = 'status')

$ErrorActionPreference = 'Stop'
$PgRoot = 'D:\pg17\pgsql'
$Data = 'D:\pg17\data'
$Log = 'D:\pg17\logs\server.log'
$pgCtl = Join-Path $PgRoot 'bin\pg_ctl.exe'

function Test-Listening {
    $c = Get-NetTCPConnection -LocalPort 5432 -State Listen -ErrorAction SilentlyContinue
    return [bool]$c
}

function Start-Server {
    if (Test-Listening) { Write-Output '已在运行（5432 监听中）'; return }
    # 必须用 Start-Process 分离启动，否则 pg_ctl 会继承当前控制台句柄而挂住
    Start-Process -FilePath $pgCtl -ArgumentList @('-D', $Data, '-l', $Log, '-w', 'start') -WindowStyle Hidden | Out-Null
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Listening) { Write-Output '启动成功：127.0.0.1:5432'; return }
    }
    Write-Output '启动失败，查看日志：'
    if (Test-Path $Log) { Get-Content $Log -Tail 15 }
}

function Stop-Server {
    if (-not (Test-Listening)) { Write-Output '未在运行'; return }
    & $pgCtl -D $Data -m fast -w stop
}

switch ($Action) {
    'start' { Start-Server }
    'stop' { Stop-Server }
    'restart' { Stop-Server; Start-Server }
    'status' {
        if (Test-Listening) {
            $detail = & $pgCtl -D $Data status 2>$null | Select-Object -First 1
            Write-Output "运行中：127.0.0.1:5432（$detail）"
        }
        else {
            Write-Output '未运行：执行 db.ps1 start 启动'
        }
    }
}
