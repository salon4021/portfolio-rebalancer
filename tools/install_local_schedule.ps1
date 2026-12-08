#Requires -Version 5.1
<#
.SYNOPSIS
    Aside B(오전 06:20 · 오후 16:00 시황/구름신호)와 중복 없이 공존하는
    Windows 작업 스케줄러 3개 등록 (기존 Hourly/Weekly 중복 작업은 자동 제거):
    - PortfolioRebalancer_WeekdayMorningDash : 월~금 06:25 (무음, 암호화 대시보드만 최신화)
    - PortfolioRebalancer_WeekdayClose       : 월~금 16:05 (마감 손절 감시 + 대시보드 최신화, 구름신호 중복 Off)
    - PortfolioRebalancer_SundaySummary      : 일요일 20:00 (주간 종합 이슈 브리핑 + 대시보드 최신화)
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$SyncScript = Join-Path $Root "tools\run_local_sync.ps1"
$EnvFile = Join-Path $Root ".env"

# .env에 DASHBOARD_PASSWORD가 없으면 1회 입력받아 저장 (콘솔 미출력)
$hasPw = $false
if (Test-Path $EnvFile) {
    $envText = Get-Content $EnvFile -Raw -Encoding utf8
    if ($envText -match '(?m)^DASHBOARD_PASSWORD=.+$') { $hasPw = $true }
}
if (-not $hasPw) {
    $sec = Read-Host "웹 대시보드 암호화 비밀번호 입력 (GitHub Pages와 동일하게)" -AsSecureString
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $plainPw = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr) }
    finally { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if (-not $plainPw) { throw "비밀번호가 비어 있습니다." }
    Add-Content -Path $EnvFile -Value "`nDASHBOARD_PASSWORD=$plainPw" -Encoding utf8
    Write-Host "[OK] .env에 DASHBOARD_PASSWORD 저장 완료 (.gitignore로 보호됨)" -ForegroundColor Green
}

# 기존 중복 스케줄러(매시간 감시, 월요일 08:30 중복 리포트) 정리
foreach ($old in @("PortfolioRebalancer_Hourly", "PortfolioRebalancer_Weekly")) {
    if (Get-ScheduledTask -TaskName $old -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $old -Confirm:$false
        Write-Host "[CLEAN] 기존 중복 작업 제거: $old" -ForegroundColor Yellow
    }
}

$weekdays = @("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

# 1) 월~금 06:25: 텔레그램 무음, 암호화 웹 대시보드만 최신화 (Aside 06:20 오전 브리핑 직후)
$morningAction = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$SyncScript`" -Mode dashboard-only" `
    -WorkingDirectory $Root
$morningTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At "06:25"
Register-ScheduledTask -TaskName "PortfolioRebalancer_WeekdayMorningDash" -Action $morningAction -Trigger $morningTrigger -Settings $settings -Force | Out-Null

# 2) 월~금 16:05: 국내장 마감 직후 손절 감시(구름신호 중복 Off) + 암호화 대시보드 최신화
$closeAction = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$SyncScript`" -Mode monitor" `
    -WorkingDirectory $Root
$closeTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At "16:05"
Register-ScheduledTask -TaskName "PortfolioRebalancer_WeekdayClose" -Action $closeAction -Trigger $closeTrigger -Settings $settings -Force | Out-Null

# 3) 일요일 20:00: 주간 종합 이슈 브리핑 (TAA·손절·리밸런싱·구름신호 이슈 압축) + 대시보드 최신화
$sundayAction = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$SyncScript`" -Mode sunday-summary" `
    -WorkingDirectory $Root
$sundayTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At "20:00"
Register-ScheduledTask -TaskName "PortfolioRebalancer_SundaySummary" -Action $sundayAction -Trigger $sundayTrigger -Settings $settings -Force | Out-Null

Write-Host "[OK] 통합 Windows 작업 스케줄러 등록 완료 (토·일 20시 외 완전 무음):" -ForegroundColor Green
Write-Host "  - PortfolioRebalancer_WeekdayMorningDash : 월~금 06:25 (무음, 웹 대시보드만 최신화)"
Write-Host "  - PortfolioRebalancer_WeekdayClose       : 월~금 16:05 (마감 손절 감시 + 웹 대시보드 최신화)"
Write-Host "  - PortfolioRebalancer_SundaySummary      : 일요일 20:00 (주간 종합 이슈 브리핑 + 웹 대시보드 최신화)"
