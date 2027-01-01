# Install and run Sagitra on this computer (Windows). Mac and Linux: sagitra.sh
# Works with the PowerShell 5.1 that ships with Windows. ASCII only: 5.1 misreads
# other characters in a file without a byte-order mark.
param(
    [Parameter(Position = 0)][string]$Command = "help",
    [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Rest
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
# Docker Compose prefers these from the shell over the ones saved in .env.
foreach ($name in @("JWT_SECRET", "POSTGRES_PASSWORD", "ORCHESTRATOR_TOKEN", "SANDBOX_TOKEN_SECRET", "SAGITRA_PORT", "EXTRA_TEX_PACKAGES", "COMPOSE_FILE", "COMPOSE_PROJECT_NAME")) {
    Remove-Item "Env:$name" -ErrorAction SilentlyContinue
}
$First = if ($Rest) { $Rest[0] } else { "" }

function Show-Usage {
    Write-Host @"
Usage: local\sagitra.ps1 COMMAND

  install [--with-ollama]   Set up and start. Safe to run again.
                            --with-ollama also runs Ollama inside Docker.
  start | stop              Start or stop. Your work is kept.
  open                      Open Sagitra in the browser.
  status | logs             See what is running, or what went wrong.
  update                    Back up, get the new version, restart.
  backup                    Save projects and database to local\backups.
  restore FILE              Replace everything with a backup.
  uninstall [--delete-data] Remove the app. Your work is kept unless you add
                            --delete-data, which asks first.
"@
}

function Stop-With([string]$Message) {
    Write-Host ""
    Write-Host "Error: $Message" -ForegroundColor Red
    exit 1
}

# Runs docker without letting its progress output (written to stderr) count as a
# PowerShell error. Success is read from the exit code.
function Invoke-Docker([string[]]$DockerArgs, [switch]$Quiet) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        if ($Quiet) { & docker @DockerArgs 2>&1 | Out-Null } else { & docker @DockerArgs | Out-Host }
    } finally { $ErrorActionPreference = $previous }
    return ($LASTEXITCODE -eq 0)
}

function Get-Setting([string]$Name) {
    if (-not (Test-Path .env)) { return "" }
    $line = Get-Content .env | Where-Object { $_ -like "$Name=*" } | Select-Object -Last 1
    if ($line) { return $line.Substring($Name.Length + 1) }
    return ""
}

function Get-Url { "http://localhost:$(Get-Setting 'SAGITRA_PORT')" }

$DockerByHand = "Get Docker Desktop from https://docs.docker.com/get-docker/ and run this again."

# A fresh Docker Desktop is not on the PATH of a window that was already open.
function Update-DockerPath {
    foreach ($dir in @("$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin", "$env:ProgramFiles\Docker\Docker\resources\bin")) {
        if ((Test-Path $dir) -and ($env:Path -notlike "*$dir*")) { $env:Path += ";$dir" }
    }
}

function Test-Wsl {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { return $false }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & wsl.exe --status 2>&1 | Out-Null } finally { $ErrorActionPreference = $previous }
    return ($LASTEXITCODE -eq 0)
}

function Install-Docker {
    if ([Environment]::OSVersion.Version.Build -lt 19045) { Stop-With "Docker Desktop needs Windows 10 22H2 or newer. Update Windows and run this again." }
    Write-Host "Docker Desktop is needed and is not installed. This can install it now (about 600 MB)."
    Write-Host "  By saying yes you accept Docker's terms: https://www.docker.com/legal/docker-subscription-service-agreement"
    Write-Host "  It is free for personal use, education and small companies. Larger companies need a paid plan."
    if ((Read-Host "Install Docker Desktop? [y/N]") -notmatch "^(y|yes)$") { Stop-With "Docker is not installed. $DockerByHand" }

    if (-not (Test-Wsl)) {
        Write-Host "Turning on WSL, the part of Windows that Docker runs on. Windows will ask for permission."
        try { $wsl = Start-Process wsl.exe -ArgumentList "--install", "--no-distribution" -Verb RunAs -Wait -PassThru }
        catch { Stop-With "Windows did not allow this. Ask an administrator of this computer to run: wsl --install --no-distribution" }
        if ($wsl.ExitCode -notin @(0, 3010)) { Stop-With "WSL could not be turned on. In PowerShell as administrator, run: wsl --install --no-distribution   Then restart Windows and run this again." }
        Write-Host ""
        Write-Host "Restart Windows now, then run the same install command again. It carries on from here." -ForegroundColor Yellow
        exit 0
    }

    $arch = if ("$env:PROCESSOR_ARCHITECTURE $env:PROCESSOR_ARCHITEW6432" -match "ARM64") { "arm64" } else { "amd64" }
    $dir = Join-Path ([IO.Path]::GetTempPath()) ("sagitra-" + [Guid]::NewGuid())
    New-Item -ItemType Directory $dir | Out-Null
    $problem = ""
    try {
        $file = Join-Path $dir "DockerDesktopInstaller.exe"
        # curl.exe ships with Windows. Invoke-WebRequest is many times slower in 5.1.
        & curl.exe -fL --retry 3 --progress-bar -o $file "https://desktop.docker.com/win/main/$arch/Docker%20Desktop%20Installer.exe"
        if ($LASTEXITCODE -ne 0) { $problem = "Docker Desktop could not be downloaded. Check your internet connection and run this again." }
        else {
            $signature = Get-AuthenticodeSignature $file
            if ($signature.Status -ne "Valid" -or $signature.SignerCertificate.Subject -notmatch 'O="?Docker,? Inc') {
                $problem = "The download is not signed by Docker, so it was not installed. $DockerByHand"
            } else {
                Write-Host "Installing Docker Desktop. This can take a few minutes."
                $setup = Start-Process $file -ArgumentList "install", "--user", "--quiet", "--accept-license" -Wait -PassThru
                if ($setup.ExitCode -notin @(0, 3010)) { $problem = "Docker Desktop could not be installed (code $($setup.ExitCode)). $DockerByHand" }
            }
        }
    } finally { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }
    if ($problem) { Stop-With $problem }
}

function Start-Docker {
    $app = @("$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe", "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $app) { return }
    Write-Host "Starting Docker Desktop. The first time can take a few minutes. If it shows a window, you can skip signing in."
    Start-Process $app
    foreach ($i in 1..100) {
        if (Invoke-Docker @("info") -Quiet) { return }
        Start-Sleep -Seconds 3
    }
}

# For install and start: gets Docker and starts it if needed.
function Initialize-Docker {
    Update-DockerPath
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Install-Docker
        Update-DockerPath
        if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Stop-With "Docker Desktop was installed. Open a new PowerShell window and run the same command again." }
    }
    if (-not (Invoke-Docker @("info") -Quiet)) { Start-Docker }
    Assert-Docker
}

function Assert-Docker {
    Update-DockerPath
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Stop-With "Docker is not installed. $DockerByHand"
    }
    if (-not (Invoke-Docker @("info") -Quiet)) {
        Stop-With "Docker is installed but not running. Open Docker Desktop, wait until it says it is running, then run this again."
    }
    if (-not (Invoke-Docker @("compose", "version") -Quiet)) { Stop-With "This needs Docker Compose v2. Update Docker Desktop." }
}

function Assert-Installed {
    if (-not (Test-Path .env)) { Stop-With "Sagitra is not installed yet. Run .\install.ps1 first." }
}

function Test-PortFree([int]$Port) {
    $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $Port)
    try { $listener.Start(); return $true } catch { return $false } finally { $listener.Stop() }
}

function New-Secret {
    $bytes = New-Object byte[] 32
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $generator.GetBytes($bytes)
    $generator.Dispose()
    return -join ($bytes | ForEach-Object { $_.ToString("x2") })
}

# Docker reads this file. PowerShell 5.1 would write UTF-16 or a byte-order mark.
function Add-EnvLines([string[]]$Lines) {
    $text = ($Lines -join "`n") + "`n"
    [System.IO.File]::AppendAllText((Join-Path $PSScriptRoot ".env"), $text, (New-Object System.Text.UTF8Encoding($false)))
}

# Sandboxes are started by Sagitra, not by compose, so compose does not remove them.
function Remove-Sandboxes {
    foreach ($id in @(& docker ps -aq --filter "name=sagitra-local-sbx-")) { Invoke-Docker @("rm", "-f", $id) -Quiet | Out-Null }
    foreach ($id in @(& docker network ls -q --filter "name=sagitra-local-sbx-net-")) {
        # A stopped container that still belongs to a removed network cannot start again.
        foreach ($name in @("gate", "orchestrator")) { Invoke-Docker @("network", "disconnect", "-f", $id, "sagitra-local-$name-1") -Quiet | Out-Null }
        Invoke-Docker @("network", "rm", "-f", $id) -Quiet | Out-Null
    }
}

function Remove-SandboxVolumes {
    foreach ($name in @(& docker volume ls -q --filter "name=sagitra-local-sbx-")) { Invoke-Docker @("volume", "rm", "-f", $name) -Quiet | Out-Null }
}

function Remove-Images {
    foreach ($name in @("backend", "web", "orchestrator", "sandbox", "voice")) {
        Invoke-Docker @("image", "rm", "sagitra-local-${name}:latest") -Quiet | Out-Null
    }
}

# Adds passwords the settings file does not have yet (installs from before a feature).
function Add-MissingSecrets {
    foreach ($name in @("ORCHESTRATOR_TOKEN", "SANDBOX_TOKEN_SECRET")) {
        if (-not (Get-Setting $name)) { Add-EnvLines @("$name=$(New-Secret)") }
    }
}

# Docker refuses to start a container whose network is gone, for example after
# "docker network prune". Making the containers again fixes that; the data is in volumes.
function Invoke-Up {
    if (Invoke-Docker @("compose", "up", "-d", "--remove-orphans")) { return $true }
    return Invoke-Docker @("compose", "up", "-d", "--remove-orphans", "--force-recreate")
}

function Invoke-Build { return Invoke-Docker @("compose", "--profile", "build", "build") }

# Code projects live in their sandboxes until they are saved.
function Save-CodeProjects {
    if (-not (& docker compose ps -q --status running orchestrator)) { return $true }
    return Invoke-Docker @("compose", "exec", "-T", "orchestrator", "python", "-m", "app.snapshot_all")
}

function Wait-UntilReady {
    Write-Host "Starting" -NoNewline
    for ($i = 0; $i -lt 90; $i++) {
        try {
            Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 "$(Get-Url)/health" | Out-Null
            Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 "$(Get-Url)/settings" | Out-Null
            Write-Host " ready."
            return
        } catch {
            # Restarting again and again means it crashes on start. Waiting will not help.
            $restarts = & docker inspect -f "{{.RestartCount}}" sagitra-local-backend-1
            if ([int]$restarts -ge 3) { break }
            Write-Host "." -NoNewline
            Start-Sleep -Seconds 2
        }
    }
    Write-Host ""
    Invoke-Docker @("compose", "ps") | Out-Null
    Stop-With "Sagitra did not start. Run 'local\sagitra.ps1 logs' to see why."
}

function Open-Browser {
    Start-Process (Get-Url)
    Write-Host "Sagitra is at $(Get-Url)"
}

function Invoke-BackupTool([string]$Action, [string]$Name) {
    return Invoke-Docker @("compose", "run", "--rm", "-T", "--interactive=false", "backup", $Action, $Name)
}

function Save-Backup([string]$Name) {
    New-Item -ItemType Directory -Force backups | Out-Null
    if (-not (Save-CodeProjects)) { Stop-With "Could not save the running code projects. Nothing was changed." }
    # The app is stopped so the database and the files are from the same moment.
    Invoke-Docker @("compose", "stop", "backend") -Quiet | Out-Null
    $ok = Invoke-BackupTool "save" $Name
    Invoke-Docker @("compose", "start", "backend") -Quiet | Out-Null
    if (-not $ok) { Stop-With "The backup failed. Nothing was changed." }
    Write-Host "Saved local\backups\$Name"
}

function Get-Stamp { Get-Date -Format "yyyyMMdd-HHmmss" }

function Install-Sagitra {
    Initialize-Docker
    $memory = [math]::Floor([double](& docker info --format "{{.MemTotal}}") / 1e9)
    if ($memory -lt 6) { Write-Host "Warning: Docker may use only $memory GB of memory. Sagitra works best with 6 GB or more." }

    if (-not (Test-Path .env)) {
        # These passwords are baked into the data. New ones would lock the old data out.
        if (Invoke-Docker @("volume", "inspect", "sagitra-local_db") -Quiet) {
            Stop-With "Found Sagitra data from an earlier install, but its settings file (local\.env) is gone. Put that file back. If you do not need the old data, run: local\sagitra.ps1 uninstall --delete-data"
        }
        $port = 4680..4689 | Where-Object { Test-PortFree $_ } | Select-Object -First 1
        if (-not $port) { Stop-With "Ports 4680 to 4689 are all in use." }
        Add-EnvLines @(
            "# Written by the installer. Keep this file: your data cannot be opened without it.",
            "SAGITRA_PORT=$port", "POSTGRES_PASSWORD=$(New-Secret)", "JWT_SECRET=$(New-Secret)")
    }
    if ($First -eq "--with-ollama" -and -not (Get-Setting "COMPOSE_PROFILES")) {
        Add-EnvLines @("COMPOSE_PROFILES=ollama", "OLLAMA_URL=http://ollama:11434")
    }

    Add-MissingSecrets

    Write-Host "Building Sagitra. The first time downloads about 5 GB and can take 15 to 30 minutes."
    if (-not (Invoke-Build)) { Stop-With "The build failed. Check your internet connection and free disk space, then run this again." }
    if (-not (Invoke-Up)) { Stop-With "Sagitra could not start. Run 'local\sagitra.ps1 logs' to see why." }
    Wait-UntilReady
    Open-Browser
}

function Update-Sagitra {
    Assert-Docker; Assert-Installed
    if (-not (Get-Command git -ErrorAction SilentlyContinue) -or -not (Test-Path ..\.git)) {
        Stop-With "This copy was not made with git clone, so it cannot update itself. Download the new version over it, then run .\install.ps1"
    }
    Invoke-Docker @("compose", "up", "-d", "db") -Quiet | Out-Null
    Save-Backup "before-update-$(Get-Stamp).tar.gz"
    $ErrorActionPreference = "Continue"
    & git pull --ff-only | Out-Host
    $pulled = $LASTEXITCODE -eq 0
    $ErrorActionPreference = "Stop"
    if (-not $pulled) { Stop-With "Could not get the new version. Sagitra is unchanged and still running." }
    Add-MissingSecrets
    if (-not (Invoke-Build)) { Stop-With "The new version did not build. The old one is still running." }
    if (-not (Invoke-Up)) { Stop-With "The new version could not start. Run 'local\sagitra.ps1 logs' to see why." }
    Wait-UntilReady
    Write-Host "Updated."
}

function Restore-Sagitra {
    Assert-Docker; Assert-Installed
    if (-not $First) { Stop-With "Say which backup: local\sagitra.ps1 restore FILE" }
    $name = Split-Path $First -Leaf
    New-Item -ItemType Directory -Force backups | Out-Null
    if (-not (Test-Path "backups\$name")) {
        if (-not (Test-Path $First)) { Stop-With "No such file: $First" }
        Copy-Item $First "backups\$name"
    }
    Invoke-Docker @("compose", "up", "-d", "db") -Quiet | Out-Null
    if (-not (Invoke-BackupTool "check" $name)) { Stop-With "That file cannot be restored. Nothing was changed." }
    if ((Read-Host "This replaces all current projects with $name. Type yes to go on") -ne "yes") { Stop-With "Cancelled. Nothing was changed." }
    Save-Backup "before-restore-$(Get-Stamp).tar.gz"
    Invoke-Docker @("compose", "stop", "backend", "orchestrator") -Quiet | Out-Null
    # Their folders would win over the restored ones.
    Remove-Sandboxes
    Remove-SandboxVolumes
    if (-not (Invoke-BackupTool "restore" $name)) { Stop-With "The restore did not finish. Your previous data is in local\backups\before-restore-*.tar.gz; restore that file." }
    Invoke-Up | Out-Null
    Wait-UntilReady
    Write-Host "Restored $name. API keys are never in backups, so check Settings."
}

function Uninstall-Sagitra {
    Assert-Docker
    if ($First -ne "--delete-data") {
        Assert-Installed
        Invoke-Docker @("compose", "stop", "orchestrator") -Quiet | Out-Null
        Remove-Sandboxes
        Invoke-Docker @("compose", "--profile", "ollama", "--profile", "tools", "down", "--remove-orphans") | Out-Null
        Remove-Images
        Write-Host "Removed. Your projects are still stored in Docker. Run .\install.ps1 to use them again."
        return
    }
    Write-Host "This permanently deletes every project, the database and your saved keys. Backups in local\backups are kept."
    if ((Read-Host "Type delete to go on") -ne "delete") { Stop-With "Cancelled. Nothing was deleted." }
    # The values are only there because compose will not run without them.
    $env:SAGITRA_PORT = "4680"; $env:POSTGRES_PASSWORD = "x"; $env:JWT_SECRET = "x"
    $env:ORCHESTRATOR_TOKEN = "x"; $env:SANDBOX_TOKEN_SECRET = "x"
    Invoke-Docker @("compose", "stop", "orchestrator") -Quiet | Out-Null
    Remove-Sandboxes
    Invoke-Docker @("compose", "--profile", "ollama", "--profile", "tools", "down", "--volumes", "--remove-orphans") | Out-Null
    Remove-SandboxVolumes
    Remove-Images
    if (Test-Path .env) { Remove-Item .env }
    Write-Host "Everything was deleted."
}

switch ($Command) {
    "install"   { Install-Sagitra }
    "start"     { Assert-Installed; Initialize-Docker; Invoke-Up | Out-Null; Wait-UntilReady; Open-Browser }
    "stop"      { Assert-Docker; Assert-Installed; Save-CodeProjects | Out-Null; Invoke-Docker @("compose", "stop") | Out-Null; Remove-Sandboxes }
    "open"      { Assert-Installed; Open-Browser }
    "status"    { Assert-Docker; Assert-Installed; Invoke-Docker @("compose", "ps") | Out-Null; Write-Host "Address: $(Get-Url)" }
    "logs"      { Assert-Docker; Assert-Installed; Invoke-Docker (@("compose", "logs", "--tail=200") + @($Rest | Where-Object { $_ })) | Out-Null }
    "update"    { Update-Sagitra }
    "backup"    { Assert-Docker; Assert-Installed; Invoke-Docker @("compose", "up", "-d", "db") -Quiet | Out-Null; Save-Backup "sagitra-$(Get-Stamp).tar.gz" }
    "restore"   { Restore-Sagitra }
    "uninstall" { Uninstall-Sagitra }
    "help"      { Show-Usage }
    default     { Show-Usage; exit 2 }
}
exit 0
