#Requires -Version 5.1
<#
.SYNOPSIS
    Windows 작업 스케줄러에 토스 OpenAPI 실시간 동기화 작업 2개 등록:
    - PortfolioRebalancer_Hourly : 매시간 15분 (손절·구름신호 감시 + 암호화 대시보드 웹 배포)
    - PortfolioRebalancer_Weekly : 매주 월요일 08:30 (주간 리밸런싱 리포트 발송)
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

$hourlyAction = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$SyncScript`" -Mode monitor" `
    -WorkingDirectory $Root

$hourlyTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date -Hour 0 -Minute 15 -Second 0) `
    -RepetitionInterval (New-TimeSpan -Hours 1) `
    -RepetitionDuration (New-TimeSpan -Days 3650)

$weeklyAction = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$SyncScript`" -Mode weekly" `
    -WorkingDirectory $Root

$weeklyTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At "08:30"

$sundayAction = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$SyncScript`" -Mode sunday-summary" `
    -WorkingDirectory $Root

$sundayTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At "20:00"

$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

Register-ScheduledTask -TaskName "PortfolioRebalancer_Hourly" -Action $hourlyAction -Trigger $hourlyTrigger -Settings $settings -Force | Out-Null
Register-ScheduledTask -TaskName "PortfolioRebalancer_Weekly" -Action $weeklyAction -Trigger $weeklyTrigger -Settings $settings -Force | Out-Null
Register-ScheduledTask -TaskName "PortfolioRebalancer_SundaySummary" -Action $sundayAction -Trigger $sundayTrigger -Settings $settings -Force | Out-Null

Write-Host "[OK] Windows 작업 스케줄러 등록 완료:" -ForegroundColor Green
Write-Host "  - PortfolioRebalancer_Hourly        : 평일(월~금) 매시간 15분 (토·일 자동 무음)"
Write-Host "  - PortfolioRebalancer_SundaySummary : 매주 일요일 20:00 (종합 이슈 브리핑 발송)"
Write-Host "  - PortfolioRebalancer_Weekly        : 매주 월요일 08:30 (주간 리밸런싱 리포트 발송)"
