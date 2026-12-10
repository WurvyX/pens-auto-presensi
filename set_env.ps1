#requires -Version 5.1
<#
  Menulis .env tanpa menampilkan nilai rahasia di layar/history.
  Jalankan:
    powershell -ExecutionPolicy Bypass -File .\set_env.ps1
#>

$ErrorActionPreference = "Stop"
$envFile = Join-Path $PSScriptRoot ".env"

function Read-Plain([string]$prompt) {
    return Read-Host -Prompt $prompt
}

function Read-Hidden([string]$prompt) {
    $secure = Read-Host -Prompt $prompt -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

$username = Read-Plain "PENS_USERNAME (email/username): "
$password = Read-Hidden "PENS_PASSWORD (disembunyikan): "
$token = Read-Hidden "TELEGRAM_TOKEN (disembunyikan): "
$chatId = Read-Plain "TELEGRAM_CHAT_ID (angka): "

if ([string]::IsNullOrWhiteSpace($username) -or
    [string]::IsNullOrWhiteSpace($password) -or
    [string]::IsNullOrWhiteSpace($token) -or
    [string]::IsNullOrWhiteSpace($chatId)) {
    Write-Host "Semua field wajib diisi. .env tidak diubah." -ForegroundColor Red
    exit 1
}

if ($chatId.Trim() -notmatch '^-?\d+$') {
    Write-Host "TELEGRAM_CHAT_ID harus angka." -ForegroundColor Red
    exit 1
}

if ($token -notmatch '^\d+:[A-Za-z0-9_-]{20,}$') {
    Write-Host "TELEGRAM_TOKEN format tidak sesuai (harus <id>:<token>)." -ForegroundColor Red
    exit 1
}

$lines = @(
    "PENS_USERNAME=$username",
    "PENS_PASSWORD=$password",
    "TELEGRAM_TOKEN=$token",
    "TELEGRAM_CHAT_ID=$chatId"
)

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllLines($envFile, $lines, $utf8NoBom)

Write-Host ".env sudah diperbarui (4 variabel). Jangan commit file ini." -ForegroundColor Green