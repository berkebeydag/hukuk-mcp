<#
.SYNOPSIS
  Hukuk MCP tek tık kurulum betiği (Windows - Cursor & Claude Desktop).
.EXAMPLE
  irm https://raw.githubusercontent.com/berkebeydag/hukuk-mcp/main/install.ps1 | iex
#>

param(
    [string]$ApiKey = "",
    [string]$ArchiveUrl = "https://92.5.52.189.nip.io"
)

$ErrorActionPreference = "Stop"

Write-Host "==> Hukuk MCP kurulumu başlıyor..." -ForegroundColor Cyan

# 1. uv kontrolü ve kurulumu
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "==> uv bulunamadı, kuruluyor..." -ForegroundColor Yellow
    irm https://astral.sh/uv/install.ps1 | iex
    $env:Path = "$env:USERPROFILE\.local\bin;$env:USERPROFILE\.cargo\bin;$env:Path"
}

if (-not (Get-Command uvx -ErrorAction SilentlyContinue)) {
    throw "uvx bulunamadı. PowerShell'i kapatıp yeniden açtıktan sonra tekrar deneyin."
}

# 2. İsteğe bağlı API anahtarı
if (-not $ApiKey) {
    $ApiKey = Read-Host "Hızlı arşiv API anahtarı (boş bırakırsanız sadece canlı resmi API kullanılır)"
}

$serverEntry = [ordered]@{
    command = "uvx"
    args    = @("--from", "git+https://github.com/berkebeydag/hukuk-mcp.git", "hukuk-mcp")
}
if ($ApiKey -and $ApiKey.Trim()) {
    $serverEntry["env"] = [ordered]@{
        HUKUK_ARCHIVE_URL     = $ArchiveUrl
        HUKUK_ARCHIVE_API_KEY = $ApiKey.Trim()
    }
}

function Update-McpConfig {
    param([string]$Path, [string]$AppName)
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    $obj = [ordered]@{}
    if (Test-Path $Path) {
        try {
            $raw = Get-Content -Raw -Path $Path -Encoding UTF8
            if ($raw.Trim()) {
                $parsed = $raw | ConvertFrom-Json
                foreach ($p in $parsed.PSObject.Properties) { $obj[$p.Name] = $p.Value }
            }
        } catch {
            Write-Warning "$AppName ayar dosyası okunamadı, yedeklenip yenisi yazılıyor: $Path"
            Copy-Item $Path "$Path.bak" -Force
        }
    }
    $servers = [ordered]@{}
    if ($obj.Contains("mcpServers") -and $obj["mcpServers"]) {
        foreach ($p in $obj["mcpServers"].PSObject.Properties) { $servers[$p.Name] = $p.Value }
    }
    $servers["hukuk"] = $serverEntry
    $obj["mcpServers"] = $servers

    $json = $obj | ConvertTo-Json -Depth 10
    [System.IO.File]::WriteAllText($Path, $json, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "  [OK] $AppName güncellendi: $Path" -ForegroundColor Green
}

# 3. Cursor ve Claude Desktop ayarlarını güncelle
$cursorCfg = Join-Path $env:USERPROFILE ".cursor\mcp.json"
$claudeCfg = Join-Path $env:APPDATA "Claude\claude_desktop_config.json"

Update-McpConfig -Path $cursorCfg -AppName "Cursor"
if (Test-Path (Split-Path -Parent $claudeCfg)) {
    Update-McpConfig -Path $claudeCfg -AppName "Claude Desktop"
}

Write-Host ""
Write-Host "Kurulum tamamlandı! Cursor / Claude Desktop'ı yeniden başlatın." -ForegroundColor Cyan
