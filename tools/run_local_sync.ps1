#Requires -Version 5.1
<#
.SYNOPSIS
    내 PC(한국 IP)에서 토스증권 OpenAPI 100% 실시간 시세로
    1) 손절·구름신호 감시 또는 주간 리밸런싱 텔레그램 알림
    2) AES-256 암호화 웹 대시보드(docs/index.html) 생성 및 GitHub Pages 자동 푸시
#>
param(
    [ValidateSet("monitor", "weekly", "sunday-summary", "dashboard-only")]
    [string]$Mode = "monitor",
    [switch]$DryRun,
    [switch]$Force
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$logFile = Join-Path $Root "local_sync.log"
$ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

# 주말(토·일)에는 monitor 매시간 알림·대시보드 푸시 완전 무음 (일요일 20시 sunday-summary만 실행)
$dow = (Get-Date).DayOfWeek
if ($Mode -eq "monitor" -and -not $Force -and ($dow -eq [DayOfWeek]::Saturday -or $dow -eq [DayOfWeek]::Sunday)) {
    Add-Content -Path $logFile -Value "[$ts] SKIP weekend monitor ($dow)" -Encoding utf8
    exit 0
}

# 1. 기존 시크릿 경로 및 환경변수 로드 (값은 절대 출력하지 않음)
$env:PYTHONUTF8 = "1"
$env:GOOGLE_SHEET_ID = "1dR3VPl32XwLGeSIl7nZb4l-UNN11tzRvc8RvIxBMFxM"
$env:GOOGLE_SERVICE_ACCOUNT_FILE = Join-Path $Root "service_account.json"
$env:TOSS_CONFIG_FILE = "C:\Users\PC\.aside\u\0\secrets\toss_openapi.json"
$env:DASHBOARD_URL = "https://salon4021.github.io/portfolio-rebalancer/"

$tgFile = "C:\Users\PC\.aside\u\0\secrets\telegram_bot.json"
if (Test-Path $tgFile) {
    $tg = Get-Content $tgFile -Raw -Encoding utf8 | ConvertFrom-Json
    if ($tg.bot_token) { $env:TELEGRAM_BOT_TOKEN = [string]$tg.bot_token }
    if ($tg.chat_id)   { $env:TELEGRAM_CHAT_ID   = [string]$tg.chat_id }
}

# .env에서 DASHBOARD_PASSWORD 등 추가 로드
$envFile = Join-Path $Root ".env"
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile -Encoding utf8) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
            $k = $matches[1]
            $v = $matches[2].Trim()
            if ($v -and -not (Get-Item "env:$k" -ErrorAction SilentlyContinue).Value) {
                Set-Item "env:$k" -Value $v
            }
        }
    }
}

Add-Content -Path $logFile -Value "[$ts] START mode=$Mode dryRun=$DryRun" -Encoding utf8

# 2. 알림 실행 (monitor / weekly / sunday-summary)
if ($Mode -eq "monitor" -or $Mode -eq "weekly" -or $Mode -eq "sunday-summary") {
    $pyArgs = @("-X", "utf8", "main.py", "--mode", $Mode)
    if ($DryRun) { $pyArgs += "--dry-run" }
    if ($Force -and $Mode -eq "monitor") { $pyArgs += "--force" }
    & python @pyArgs 2>&1 | Tee-Object -FilePath $logFile -Append
    if ($LASTEXITCODE -ne 0) {
        Add-Content -Path $logFile -Value "[$ts] ERROR main.py exit=$LASTEXITCODE" -Encoding utf8
        exit $LASTEXITCODE
    }
}

# 3. 암호화 웹 대시보드 빌드 & GitHub Pages 자동 푸시
if ($env:DASHBOARD_PASSWORD) {
    & python -X utf8 dashboard.py --out docs/index.html --encrypt 2>&1 | Tee-Object -FilePath $logFile -Append
    if ($LASTEXITCODE -eq 0 -and -not $DryRun) {
        git add docs/index.html
        $diff = git diff --cached --name-only
        if ($diff) {
            $commitTs = Get-Date -Format "yyyy-MM-dd HH:mm"
            git commit -m "Auto-update encrypted dashboard ($commitTs KST)" | Out-Null
            git push origin main 2>&1 | Tee-Object -FilePath $logFile -Append
        }
    }
} else {
    Write-Warning "DASHBOARD_PASSWORD가 .env에 설정되지 않아 암호화 웹 대시보드 배포를 건너뛰었습니다."
}

$tsEnd = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Add-Content -Path $logFile -Value "[$tsEnd] DONE mode=$Mode" -Encoding utf8
