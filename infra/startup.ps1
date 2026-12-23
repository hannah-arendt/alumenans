# Prepares the Windows test machine. Compute Engine runs this script as the
# SYSTEM account at every boot, so every step leaves alone what is already
# done. The output of the script goes to the serial port of the instance,
# where "gcloud compute instances get-serial-port-output" reads it.

$ErrorActionPreference = "Stop"
# Windows PowerShell draws a progress bar that makes a large download many times slower.
$ProgressPreference = "SilentlyContinue"

# Install-ALumenans is a command for every user of the machine. Windows
# PowerShell loads a module from this folder when one of its commands is first
# called.
$module = Join-Path $env:ProgramFiles "WindowsPowerShell\Modules\ALumenansTest"
New-Item -ItemType Directory -Path $module -Force | Out-Null
Set-Content -Path (Join-Path $module "ALumenansTest.psm1") -Value @'
function Install-ALumenans {
    <#
    .SYNOPSIS
    Downloads a build of ALumenans that CI published, and installs it for the current user.
    .PARAMETER Branch
    The branch whose newest build is installed.
    .PARAMETER Commit
    The full hash of a commit. The build of that commit is installed instead of the newest build of a branch.
    .PARAMETER Interactive
    Shows the installer's own pages. Without this switch the installer runs silently and the program is started when it ends.
    #>
    param(
        [string]$Branch = "main",
        [string]$Commit,
        [switch]$Interactive
    )
    $ErrorActionPreference = "Stop"
    $ProgressPreference = "SilentlyContinue"

    # The instance's metadata names the address of the published builds.
    $metadata = "http://metadata.google.internal/computeMetadata/v1/instance/attributes"
    $builds = Invoke-RestMethod -Uri "$metadata/builds-url" -Headers @{ "Metadata-Flavor" = "Google" }
    $folder = if ($Commit) { "commits/$Commit" } else { "branches/$Branch" }
    $installer = Join-Path $env:TEMP "ALumenans-Setup.exe"
    $response = Invoke-WebRequest -Uri "$builds/$folder/ALumenans-Setup.exe" -OutFile $installer -PassThru -UseBasicParsing
    Write-Host "Downloaded the build of commit $($response.Headers['x-goog-meta-commit']), published $($response.Headers['Last-Modified'])."

    if ($Interactive) {
        Start-Process -FilePath $installer -Wait
        return
    }
    $setup = Start-Process -FilePath $installer -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
    if ($setup.ExitCode -ne 0) { throw "The installer exited with code $($setup.ExitCode)." }
    Start-Process -FilePath (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\ALumenans.lnk")
}
'@

# Windows Server leaves the audio service disabled, and the app plays recordings.
Set-Service -Name Audiosrv -StartupType Automatic
Start-Service -Name Audiosrv

# This policy lets a remote desktop session play the machine's sound on the client.
$policy = "HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services"
if (-not (Test-Path $policy)) { New-Item -Path $policy -Force | Out-Null }
Set-ItemProperty -Path $policy -Name fDisableCam -Value 0 -Type DWord

# The app shows its window with the WebView2 runtime. Windows 10 and 11 come
# with the runtime, and Windows Server may not.
$webview = "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
if (-not (Get-ItemProperty -Path $webview -ErrorAction SilentlyContinue).pv) {
    $bootstrapper = Join-Path $env:TEMP "MicrosoftEdgeWebview2Setup.exe"
    Invoke-WebRequest -Uri "https://go.microsoft.com/fwlink/p/?LinkId=2124703" -OutFile $bootstrapper -UseBasicParsing
    Start-Process -FilePath $bootstrapper -ArgumentList "/silent", "/install" -Wait
}

# Server Manager otherwise opens at every sign-in.
Disable-ScheduledTask -TaskPath "\Microsoft\Windows\Server Manager\" -TaskName ServerManager | Out-Null
