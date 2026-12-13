[CmdletBinding()]
param(
    [switch]$SkipPyInstaller,
    [string]$WixBin
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$distDir = Join-Path $root "dist\PyTermConnect"
$installerDir = Join-Path $root "installer"
$buildDir = Join-Path $root "build\installer"
$wixDir = Join-Path $root "build\wix"

function Resolve-Python {
    $venvPython = Join-Path $root ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython) {
        return $venvPython
    }

    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) {
        return $python.Source
    }

    throw "Python est introuvable. Installez Python ou creez le venv .venv."
}

function Resolve-WixTool {
    param([string]$ToolName)

    if ($WixBin) {
        $tool = Join-Path $WixBin $ToolName
        if (Test-Path -LiteralPath $tool) {
            return $tool
        }
    }

    $command = Get-Command $ToolName -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }

    $localTool = Join-Path $wixDir $ToolName
    if (Test-Path -LiteralPath $localTool) {
        return $localTool
    }

    return $null
}

function Install-WixTools {
    if (-not (Test-Path -LiteralPath $wixDir)) {
        New-Item -ItemType Directory -Path $wixDir | Out-Null
    }

    $archive = Join-Path $wixDir "wix314-binaries.zip"
    $url = "https://github.com/wixtoolset/wix3/releases/download/wix3141rtm/wix314-binaries.zip"

    Write-Host "Telechargement de WiX Toolset..."
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $url -OutFile $archive
    Expand-Archive -LiteralPath $archive -DestinationPath $wixDir -Force
}

if (-not $SkipPyInstaller) {
    $python = Resolve-Python
    Write-Host "Creation de l'executable PyTermConnect..."
    & $python -m PyInstaller --noconfirm --clean --windowed --onefile `
        --name PyTermConnect --paths src `
        --icon src\pytermconnect\assets\logo.ico `
        --add-data "src\pytermconnect\assets\logo.ico;pytermconnect\assets" `
        --hidden-import "_socket" `
        --hidden-import "cryptography" `
        --hidden-import "Pillow" `
        --hidden-import "PyQt5.QtCore" `
        --hidden-import "PySide6.QtCore" `
        src/pytermconnect/__main__.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller a echoue."
    }
}

$exePath = Join-Path $distDir "PyTermConnect.exe"
if (-not (Test-Path -LiteralPath $exePath)) {
    throw "Executable introuvable: $exePath. Lancez le script sans -SkipPyInstaller."
}

$candle = Resolve-WixTool "candle.exe"
$light = Resolve-WixTool "light.exe"
$heat = Resolve-WixTool "heat.exe"

if (-not $candle -or -not $light -or -not $heat) {
    Install-WixTools
    $candle = Resolve-WixTool "candle.exe"
    $light = Resolve-WixTool "light.exe"
    $heat = Resolve-WixTool "heat.exe"
}

if (-not $candle -or -not $light -or -not $heat) {
    throw "WiX Toolset est incomplet."
}

$versionMatch = Select-String -LiteralPath (Join-Path $root "src\pytermconnect\__init__.py") `
    -Pattern '__version__\s*=\s*"([^"]+)"'
$version = $versionMatch.Matches[0].Groups[1].Value
$msiPath = Join-Path $root "dist\PyTermConnect-$version-win64.msi"

if (-not (Test-Path -LiteralPath $buildDir)) {
    New-Item -ItemType Directory -Path $buildDir | Out-Null
}

$filesWxs = Join-Path $buildDir "files.wxs"
$mainWxs = Join-Path $installerDir "PyTermConnect.wxs"

Write-Host "Inventaire des fichiers PyInstaller..."
& $heat dir $distDir -nologo -sfrag -srd -sreg -ag -platform x64 -cg PyTermConnectFiles `
    -dr INSTALLFOLDER -var var.SourceDir -out $filesWxs
if ($LASTEXITCODE -ne 0) {
    throw "heat.exe a echoue."
}

[xml]$filesXml = Get-Content -LiteralPath $filesWxs -Raw
$namespaceManager = New-Object System.Xml.XmlNamespaceManager($filesXml.NameTable)
$namespaceManager.AddNamespace("wix", "http://schemas.microsoft.com/wix/2006/wi")
foreach ($component in $filesXml.SelectNodes("//wix:Component", $namespaceManager)) {
    $component.SetAttribute("Win64", "yes")
}
$socketFile = $filesXml.SelectSingleNode(
    "//wix:File[contains(@Source, '_socket.pyd')]", $namespaceManager
)
if ($null -eq $socketFile) {
    throw "_socket.pyd introuvable dans l'inventaire PyInstaller."
}
$socketComponent = $socketFile.ParentNode
$existingRemove = $socketComponent.SelectSingleNode(
    "wix:RemoveFile[@Id='RemoveSocketPyd']", $namespaceManager
)
if ($null -eq $existingRemove) {
    $removeFile = $filesXml.CreateElement(
        "RemoveFile", $filesXml.DocumentElement.NamespaceURI
    )
    $removeFile.SetAttribute("Id", "RemoveSocketPyd")
    $removeFile.SetAttribute(
        "Directory", $socketFile.ParentNode.ParentNode.GetAttribute("Id")
    )
    $removeFile.SetAttribute("Name", "_socket.pyd")
    $removeFile.SetAttribute("On", "install")
    $socketComponent.AppendChild($removeFile)
}
$filesXml.Save($filesWxs)

Write-Host "Compilation du paquet MSI..."
& $candle -nologo -dSourceDir="$distDir" -dProductVersion="$version" `
    -out "$buildDir\" $mainWxs $filesWxs
if ($LASTEXITCODE -ne 0) {
    throw "candle.exe a echoue."
}

& $light -nologo -ext WixUIExtension -out $msiPath `
    (Join-Path $buildDir "PyTermConnect.wixobj") `
    (Join-Path $buildDir "files.wixobj")
if ($LASTEXITCODE -ne 0) {
    throw "light.exe a echoue."
}

$hash = Get-FileHash -LiteralPath $msiPath -Algorithm SHA256
$checksumPath = "$msiPath.sha256"
$checksumLine = "$($hash.Hash.ToLower())  $(Split-Path -Leaf $msiPath)"
Set-Content -LiteralPath $checksumPath -Value $checksumLine -Encoding ascii

Write-Host "MSI cree: $msiPath"
Write-Host "Somme SHA-256 creee: $checksumPath"
