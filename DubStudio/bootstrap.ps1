$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$projectRoot = $PSScriptRoot
$runtimeDir = Join-Path $projectRoot "runtime"
$pythonDir = Join-Path $runtimeDir "python"
$pythonExe = Join-Path $pythonDir "python.exe"
$binDir = Join-Path $projectRoot "bin"
$downloads = Join-Path $runtimeDir "downloads"

New-Item -ItemType Directory -Force -Path $runtimeDir, $downloads, $binDir | Out-Null

function Download-File([string]$Url, [string]$Destination) {
    Write-Host "Baixando $Url"
    Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
}

$pythonVersion = "3.12.10"

function Install-PortablePython {
    # Pacote oficial do Python no NuGet: um zip com o Python completo (venv e pip
    # incluídos). Não passa pelo instalador do Windows, então não é afetado por um
    # Python 3.12 já instalado no computador e não registra nada no sistema.
    $package = Join-Path $downloads "python-$pythonVersion.zip"
    $extractDir = Join-Path $downloads "python-nuget"
    Download-File "https://www.nuget.org/api/v2/package/python/$pythonVersion" $package
    if (Test-Path -LiteralPath $extractDir) { Remove-Item -LiteralPath $extractDir -Recurse -Force }
    Expand-Archive -LiteralPath $package -DestinationPath $extractDir -Force
    $tools = Join-Path $extractDir "tools"
    if (-not (Test-Path -LiteralPath (Join-Path $tools "python.exe"))) { throw "python.exe não encontrado no pacote NuGet." }
    if (Test-Path -LiteralPath $pythonDir) { Remove-Item -LiteralPath $pythonDir -Recurse -Force }
    Move-Item -LiteralPath $tools -Destination $pythonDir
    Remove-Item -LiteralPath $extractDir -Recurse -Force
    Remove-Item -LiteralPath $package -Force
}

function Install-PythonWithInstaller {
    # Alternativa: instalador .exe. Ele não faz nada (e sai com código 0) quando a
    # mesma versão já está instalada para o usuário, por isso é só o plano B.
    $pythonInstaller = Join-Path $downloads "python-$pythonVersion-amd64.exe"
    Download-File "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-amd64.exe" $pythonInstaller
    $arguments = @(
        "/quiet", "InstallAllUsers=0", "TargetDir=`"$pythonDir`"", "Include_pip=1",
        "Include_launcher=0", "InstallLauncherAllUsers=0", "PrependPath=0",
        "AssociateFiles=0", "Shortcuts=0", "Include_test=0", "Include_doc=0"
    )
    $process = Start-Process -FilePath $pythonInstaller -ArgumentList $arguments -Wait -PassThru
    Remove-Item -LiteralPath $pythonInstaller -Force -ErrorAction SilentlyContinue
    if ($process.ExitCode -ne 0) { throw "O instalador do Python terminou com o código $($process.ExitCode)." }
}

if (-not (Test-Path -LiteralPath $pythonExe)) {
    Write-Host "[Bootstrap] Baixando Python $pythonVersion portátil (pacote oficial)..."
    try {
        Install-PortablePython
    } catch {
        Write-Host "[Bootstrap] Pacote portátil indisponível ($($_.Exception.Message)); tentando o instalador..."
        Install-PythonWithInstaller
    }
    if (-not (Test-Path -LiteralPath $pythonExe)) {
        throw ("Não foi possível preparar o Python local em $pythonDir. " +
            "Se o Python $pythonVersion já estiver instalado no Windows, verifique a conexão e execute instalar.bat de novo.")
    }
} else {
    Write-Host "[Bootstrap] Python local já está disponível."
}

$ffmpegExe = Join-Path $binDir "ffmpeg.exe"
$ffprobeExe = Join-Path $binDir "ffprobe.exe"
if (-not (Test-Path -LiteralPath $ffmpegExe) -or -not (Test-Path -LiteralPath $ffprobeExe)) {
    Write-Host "[Bootstrap] Baixando FFmpeg Essentials..."
    $ffmpegZip = Join-Path $downloads "ffmpeg-release-essentials.zip"
    $checksumFile = Join-Path $downloads "ffmpeg-release-essentials.zip.sha256"
    Download-File "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" $ffmpegZip
    Download-File "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256" $checksumFile
    $expected = ((Get-Content -LiteralPath $checksumFile -Raw).Trim() -split "\s+")[0].ToLowerInvariant()
    $actual = (Get-FileHash -LiteralPath $ffmpegZip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($expected -ne $actual) { throw "A verificação de segurança do FFmpeg falhou." }
    $extractDir = Join-Path $downloads "ffmpeg-extraido"
    if (Test-Path -LiteralPath $extractDir) { Remove-Item -LiteralPath $extractDir -Recurse -Force }
    Expand-Archive -LiteralPath $ffmpegZip -DestinationPath $extractDir -Force
    $downloadedFfmpeg = Get-ChildItem -LiteralPath $extractDir -Recurse -File -Filter "ffmpeg.exe" | Select-Object -First 1
    $downloadedFfprobe = Get-ChildItem -LiteralPath $extractDir -Recurse -File -Filter "ffprobe.exe" | Select-Object -First 1
    if (-not $downloadedFfmpeg -or -not $downloadedFfprobe) { throw "Executáveis do FFmpeg não encontrados no pacote." }
    Copy-Item -LiteralPath $downloadedFfmpeg.FullName -Destination $ffmpegExe -Force
    Copy-Item -LiteralPath $downloadedFfprobe.FullName -Destination $ffprobeExe -Force
    Remove-Item -LiteralPath $extractDir -Recurse -Force
    Remove-Item -LiteralPath $ffmpegZip, $checksumFile -Force
} else {
    Write-Host "[Bootstrap] FFmpeg local já está disponível."
}

Write-Host "[Bootstrap] Python e FFmpeg prontos dentro do projeto."
