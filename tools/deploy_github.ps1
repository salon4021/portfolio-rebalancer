#Requires -Version 5.1
<#
.SYNOPSIS
    Portfolio Rebalancer — GitHub one-click deploy script
.DESCRIPTION
    Sets up a GitHub repo, registers Actions Secrets, enables GitHub Pages,
    and fires the first workflow run. No secret value is ever printed to the console.
.PARAMETER RepoName
    GitHub repository name (default: portfolio-rebalancer)
.PARAMETER DashboardPassword
    Dashboard password as SecureString. Prompted securely if omitted.
.PARAMETER ServiceAccountPath
    Path to Google service account JSON (default: .\service_account.json)
.PARAMETER TelegramSecretJson
    Path to telegram_bot.json with bot_token and chat_id keys.
.PARAMETER TossSecretJson
    Path to toss_openapi.json with client_id and client_secret keys.
.PARAMETER SheetId
    Google Sheet ID to use.
#>
param(
    [string]$RepoName = "portfolio-rebalancer",
    [System.Security.SecureString]$DashboardPassword,
    [string]$ServiceAccountPath = ".\service_account.json",
    [string]$TelegramSecretJson = "C:\Users\PC\.aside\u\0\secrets\telegram_bot.json",
    [string]$TossSecretJson    = "C:\Users\PC\.aside\u\0\secrets\toss_openapi.json",
    [string]$SheetId           = "1dR3VPl32XwLGeSIl7nZb4l-UNN11tzRvc8RvIxBMFxM"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Continue"

# ── helpers ──────────────────────────────────────────────────────────────────

function Write-Step { param([string]$Msg) Write-Host "`n==> $Msg" -ForegroundColor Cyan }
function Write-Ok   { param([string]$Msg) Write-Host "    [OK] $Msg" -ForegroundColor Green }
function Write-Warn { param([string]$Msg) Write-Host "    [WARN] $Msg" -ForegroundColor Yellow }
function Write-Fail { param([string]$Msg) Write-Host "    [FAIL] $Msg" -ForegroundColor Red }

function Set-GhSecret {
    param([string]$Name, [string]$PlainValue, [string]$Repo)
    # Pass the secret value only through stdin — never echoed to console
    $PlainValue | gh secret set $Name --repo $Repo
    Write-Ok "Secret registered: $Name"
}

function ConvertFrom-SecureStringPlain {
    param([System.Security.SecureString]$Secure)
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try { [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr) }
    finally { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

# ── 1. gh auth status ─────────────────────────────────────────────────────────

Write-Step "1/7  Checking GitHub CLI authentication"
$authCheck = gh auth status 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Fail "gh CLI is not authenticated."
    Write-Host ""
    Write-Host "  Run the following command to log in, then re-run this script:"
    Write-Host "      gh auth login --web" -ForegroundColor Yellow
    exit 1
}
Write-Ok "gh auth OK"

# ── 2. service_account.json ───────────────────────────────────────────────────

Write-Step "2/7  Checking service account file"
$ServiceAccountPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ServiceAccountPath)
if (-not (Test-Path $ServiceAccountPath)) {
    Write-Fail "service_account.json not found at: $ServiceAccountPath"
    Write-Host ""
    Write-Host "  How to get it (3 steps):"
    Write-Host "  1. Open https://console.cloud.google.com/ → IAM & Admin → Service Accounts"
    Write-Host "  2. Create a service account, grant 'Editor' on the target Sheet, then add a JSON key."
    Write-Host "  3. Download the JSON file and place it at: $ServiceAccountPath"
    exit 1
}
Write-Ok "service_account.json found"

# ── 3. Collect parameters ─────────────────────────────────────────────────────

Write-Step "3/7  Collecting parameters"

# Repo name
if (-not $RepoName) {
    $RepoName = Read-Host "  Repository name (default: portfolio-rebalancer)"
    if (-not $RepoName) { $RepoName = "portfolio-rebalancer" }
}

# Dashboard password
if (-not $DashboardPassword) {
    $DashboardPassword = Read-Host "  Dashboard password" -AsSecureString
}

# Telegram credentials
$TelegramBotToken = $null
$TelegramChatId   = $null
if (Test-Path $TelegramSecretJson) {
    $tg = Get-Content $TelegramSecretJson -Raw | ConvertFrom-Json
    $TelegramBotToken = $tg.bot_token
    $TelegramChatId   = [string]$tg.chat_id
    Write-Ok "Telegram credentials loaded from $TelegramSecretJson"
} else {
    Write-Warn "Telegram secret file not found: $TelegramSecretJson"
    $TelegramBotToken = Read-Host "  Telegram bot_token"
    $TelegramChatId   = Read-Host "  Telegram chat_id"
}

# Toss credentials (optional — skip if file absent and user leaves blank)
$TossClientId     = $null
$TossClientSecret = $null
if (Test-Path $TossSecretJson) {
    $toss = Get-Content $TossSecretJson -Raw | ConvertFrom-Json
    $TossClientId     = $toss.client_id
    $TossClientSecret = $toss.client_secret
    Write-Ok "Toss credentials loaded from $TossSecretJson"
} else {
    Write-Warn "Toss secret file not found: $TossSecretJson (optional — press Enter to skip)"
    $TossClientId     = Read-Host "  Toss client_id     (Enter to skip)"
    $TossClientSecret = Read-Host "  Toss client_secret (Enter to skip)"
}

Write-Ok "All parameters collected"

# ── 4. GitHub username ────────────────────────────────────────────────────────

Write-Step "4/7  Resolving GitHub username"
$Owner = gh api user -q .login
if (-not $Owner) {
    Write-Fail "Could not resolve GitHub username."
    exit 1
}
Write-Ok "Owner: $Owner"
$FullRepo = "$Owner/$RepoName"

# ── 5. Push to GitHub ─────────────────────────────────────────────────────────

Write-Step "5/7  Pushing repository to GitHub"
$remotes = @(git remote)
if ($remotes -notcontains "origin") {
    Write-Host "  Remote 'origin' not found — creating public repo and pushing..."
    gh repo create $RepoName --public --source=. --remote=origin --push
    if ($LASTEXITCODE -ne 0) { Write-Fail "gh repo create failed"; exit 1 }
    Write-Ok "Repo created and pushed: https://github.com/$FullRepo"
} else {
    $remoteUrl = git remote get-url origin
    Write-Host "  Remote 'origin' already set to: $remoteUrl"
    git push -u origin main
    if ($LASTEXITCODE -ne 0) { Write-Fail "git push failed"; exit 1 }
    Write-Ok "Pushed to existing remote"
}

# ── 6. Register GitHub Actions Secrets ───────────────────────────────────────

Write-Step "6/7  Registering GitHub Actions Secrets"

$DashboardUrl = "https://$Owner.github.io/$RepoName/"
$ServiceAccountJson = Get-Content $ServiceAccountPath -Raw

Set-GhSecret -Name "GOOGLE_SHEET_ID"            -PlainValue $SheetId              -Repo $FullRepo
Set-GhSecret -Name "GOOGLE_SERVICE_ACCOUNT_JSON" -PlainValue $ServiceAccountJson   -Repo $FullRepo
Set-GhSecret -Name "TELEGRAM_BOT_TOKEN"          -PlainValue $TelegramBotToken     -Repo $FullRepo
Set-GhSecret -Name "TELEGRAM_CHAT_ID"            -PlainValue $TelegramChatId       -Repo $FullRepo
Set-GhSecret -Name "DASHBOARD_PASSWORD"          -PlainValue (ConvertFrom-SecureStringPlain $DashboardPassword) -Repo $FullRepo
Set-GhSecret -Name "DASHBOARD_URL"               -PlainValue $DashboardUrl         -Repo $FullRepo

if ($TossClientId) {
    Set-GhSecret -Name "TOSS_CLIENT_ID"     -PlainValue $TossClientId     -Repo $FullRepo
} else {
    Write-Warn "TOSS_CLIENT_ID skipped (not provided)"
}
if ($TossClientSecret) {
    Set-GhSecret -Name "TOSS_CLIENT_SECRET" -PlainValue $TossClientSecret -Repo $FullRepo
} else {
    Write-Warn "TOSS_CLIENT_SECRET skipped (not provided)"
}

# ── 7. Enable GitHub Pages ────────────────────────────────────────────────────

Write-Step "7/7  Enabling GitHub Pages"
$pagesBody = '{"build_type":"workflow"}'
$tmpFile = [System.IO.Path]::GetTempFileName()
try {
    [System.IO.File]::WriteAllText($tmpFile, $pagesBody, (New-Object System.Text.UTF8Encoding($false)))
    $pagesResult = gh api --method POST "repos/$FullRepo/pages" --input $tmpFile 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "GitHub Pages enabled (workflow-based)"
    } elseif ($pagesResult -match "already enabled|409") {
        Write-Warn "GitHub Pages was already enabled — skipping"
    } else {
        Write-Warn "Pages API response: $pagesResult"
    }
} finally {
    Remove-Item $tmpFile -Force -ErrorAction SilentlyContinue
}

# ── 8. Trigger first workflow run ─────────────────────────────────────────────

Write-Host ""
Write-Host "==> Triggering first workflow run" -ForegroundColor Cyan
$wfResult = gh workflow run monitor_signals.yml --repo $FullRepo 2>&1
if ($LASTEXITCODE -eq 0) {
    Write-Ok "Workflow 'monitor_signals.yml' triggered"
} else {
    Write-Warn "Could not trigger workflow (may not exist yet): $wfResult"
}

# ── Done ──────────────────────────────────────────────────────────────────────

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Deploy complete!" -ForegroundColor Green
Write-Host ""
Write-Host "  Dashboard URL : $DashboardUrl" -ForegroundColor White
Write-Host "  Actions URL   : https://github.com/$FullRepo/actions" -ForegroundColor White
Write-Host "============================================================" -ForegroundColor Green
