# Claude Code + DeepSeek installer bootstrap (ASCII-only for irm|iex)
# Downloads the real installer with proper UTF-8 + BOM handling and runs it.
# Usage:
#   irm https://www.qiaoqiaoyun.com/claude/boot.ps1 | iex
#   & ([scriptblock]::Create((irm https://www.qiaoqiaoyun.com/claude/boot.ps1))) -Force

# All logic wrapped in a function so 'exit' inside this file's body never
# kills the user's interactive PowerShell session when invoked via iex.
function Invoke-ClaudeCodeBootstrap {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    try { chcp 65001 > $null } catch { }
    [Net.ServicePointManager]::SecurityProtocol = `
        [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $url = 'https://www.qiaoqiaoyun.com/claude/install-claude-code.ps1'
    $ts  = [int][double]::Parse((Get-Date -UFormat %s))
    $tmp = Join-Path $env:TEMP 'install-claude-code.ps1'

    Write-Host '[BOOT] Downloading installer (UTF-8 aware)...' -ForegroundColor Yellow
    try {
        (New-Object System.Net.WebClient).DownloadFile("${url}?t=${ts}", $tmp)
    } catch {
        Write-Host "[BOOT] Download failed: $($_.Exception.Message)" -ForegroundColor Red
        return 1
    }

    Write-Host '[BOOT] Launching installer (Start-Process -NoNewWindow)...' -ForegroundColor Yellow
    Write-Host "[BOOT] If you see a prompt asking for DeepSeek API Key," -ForegroundColor DarkGray
    Write-Host "[BOOT] paste it (input is hidden for security) then press Enter." -ForegroundColor DarkGray
    Write-Host ''

    # Use Start-Process -NoNewWindow -Wait instead of '& powershell.exe -File'
    # to reliably inherit the parent console, otherwise Write-Host output from
    # the child process can be swallowed under PS 5.1 + irm|iex nesting.
    $psArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $tmp) + $args
    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $psArgs `
        -NoNewWindow -Wait -PassThru
    $code = $proc.ExitCode

    Write-Host ''
    if ($code -eq 0) {
        Write-Host "[BOOT] Installer finished OK (exit code 0)" -ForegroundColor Green
    } else {
        Write-Host "[BOOT] Installer exited with code $code  (something went wrong)" -ForegroundColor Red
        Write-Host "[BOOT] Tip: most common cause is pressing Enter without pasting the DeepSeek API Key." -ForegroundColor Yellow
        Write-Host "[BOOT]      Get a key first at https://platform.deepseek.com/api_keys" -ForegroundColor Yellow
    }
    return $code
}

$BootCode = Invoke-ClaudeCodeBootstrap @args

# Refresh PATH and ANTHROPIC_* in the caller's PowerShell session so newly
# installed commands (claude, node, git, python) and the DeepSeek env vars
# are immediately usable WITHOUT restarting the shell. Child process changes
# don't propagate back to the parent, so we re-read from the registry here.
if ($BootCode -eq 0) {
    $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path','User')
    foreach ($v in 'ANTHROPIC_BASE_URL','ANTHROPIC_AUTH_TOKEN','ANTHROPIC_MODEL','ANTHROPIC_SMALL_FAST_MODEL') {
        $val = [Environment]::GetEnvironmentVariable($v,'User')
        if ($val) { Set-Item -Path "Env:$v" -Value $val }
    }
    Write-Host '[BOOT] Current session PATH refreshed - you can run "claude" right now.' -ForegroundColor Green
}

# Keep the window open so the user can read the installer's final summary,
# regardless of whether this was launched via iex, a shortcut, or a transient
# PowerShell window. Press any key to dismiss.
Write-Host ''
Write-Host '----------------------------------------------------------' -ForegroundColor Gray
Write-Host 'Press any key to close...                                 ' -ForegroundColor Gray
Write-Host '----------------------------------------------------------' -ForegroundColor Gray
try {
    $null = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown')
} catch {
    try { Read-Host 'Press Enter to continue' | Out-Null } catch { }
}
