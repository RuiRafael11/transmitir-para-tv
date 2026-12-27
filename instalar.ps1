<#
Instala «Transmitir para a TV» só para o utilizador atual, sem administrador
e sem nada a arrancar com o Windows.
  -Destino      pasta de instalação
  -Ffmpeg       caminho de um ffmpeg.exe já existente (evita a transferência)
  -SemAtalho    não cria o atalho no Ambiente de Trabalho
#>
param(
    [string]$Destino = (Join-Path $env:LOCALAPPDATA 'TransmitirTV'),
    [string]$Ffmpeg = '',
    [switch]$SemAtalho
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$python = $null
try { $python = & python -c "import sys, tkinter; print(sys.executable if sys.version_info >= (3, 9) else '')" } catch { }
if (-not $python) { throw 'Instale primeiro o Python 3.9 ou mais recente (python.org), com a opção «Add to PATH».' }
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'

Write-Host '1/4 Bibliotecas do Python...'
& $python -m pip install --quiet --disable-pip-version-check -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE) { throw 'Não foi possível instalar as bibliotecas do Python.' }

Write-Host '2/4 Ficheiros da ferramenta...'
$src = Join-Path $Destino 'src'; $bin = Join-Path $Destino 'bin'
New-Item -ItemType Directory -Force $src, $bin | Out-Null
Copy-Item (Join-Path $PSScriptRoot 'src\*') $src -Force -Exclude '__pycache__'
Copy-Item (Join-Path $PSScriptRoot 'README.md'), (Join-Path $PSScriptRoot 'LICENSE') $Destino -Force

Write-Host '3/4 Captura de som e ffmpeg...'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $csc /nologo /optimize+ "/out:$(Join-Path $bin 'audiocap.exe')" (Join-Path $src 'audiocap.cs')
if ($LASTEXITCODE) { throw 'Não foi possível compilar o capturador de som.' }

$ffDest = Join-Path $bin 'ffmpeg.exe'
if ($Ffmpeg) {
    Copy-Item $Ffmpeg $ffDest -Force
} elseif (-not (Test-Path $ffDest)) {
    Write-Host '    A transferir o ffmpeg (cerca de 200 MB)...'
    $name = 'ffmpeg-n8.1-latest-win64-gpl-8.1.zip'
    $base = 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest'
    $tmp = Join-Path $env:TEMP ('transmitir-tv-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $tmp | Out-Null
    try {
        $zip = Join-Path $tmp $name; $sums = Join-Path $tmp 'sums.txt'
        Invoke-WebRequest "$base/$name" -OutFile $zip -UseBasicParsing
        Invoke-WebRequest "$base/checksums.sha256" -OutFile $sums -UseBasicParsing
        $line = Get-Content $sums | Where-Object { $_ -match ('\s\*?' + [regex]::Escape($name) + '$') } | Select-Object -First 1
        if (-not $line -or ($line -split '\s+')[0] -ne (Get-FileHash $zip -Algorithm SHA256).Hash) {
            throw 'O ficheiro do ffmpeg não passou na verificação. Tente outra vez.'
        }
        Expand-Archive $zip $tmp
        $exe = Get-ChildItem $tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1
        Copy-Item $exe.FullName $ffDest
        $lic = Get-ChildItem $tmp -Recurse -Filter LICENSE.txt | Select-Object -First 1
        if ($lic) { Copy-Item $lic.FullName (Join-Path $bin 'FFMPEG-LICENSE.txt') -Force }
    } finally {
        Remove-Item $tmp -Recurse -Force -Confirm:$false
    }
}

Write-Host '4/4 Atalho...'
if (-not $SemAtalho) {
    $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut(
        (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Transmitir para a TV.lnk'))
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = '"' + (Join-Path $src 'gui.pyw') + '"'
    $lnk.WorkingDirectory = $Destino
    $lnk.IconLocation = (Join-Path $src 'logo.ico') + ',0'
    $lnk.Description = 'Transmitir o ecrã do PC para a TV'
    $lnk.Save()
}
Write-Host "Pronto. Instalado em $Destino"
