param(
    [string]$AfsdkDll = "",
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"

$bridgeDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $OutDir) {
    $OutDir = Join-Path $bridgeDir "bin\Release"
}

$winDir = if ($env:SystemRoot) { $env:SystemRoot } else { "C:\Windows" }

function Get-AssemblyVersionKey([string]$DllPath) {
    try {
        return [System.Reflection.AssemblyName]::GetAssemblyName($DllPath).Version
    }
    catch {
        return (New-Object System.Version 0, 0, 0, 0)
    }
}

function Resolve-AfsdkDll([string]$Explicit) {
    if ($Explicit) {
        if (-not (Test-Path -LiteralPath $Explicit -PathType Leaf)) {
            throw "指定された OSIsoft.AFSDK.dll が見つかりません: $Explicit"
        }
        return (Resolve-Path -LiteralPath $Explicit).Path
    }
    $candidates = @()
    if ($env:AFSDK_ASSEMBLY_DIR) {
        $candidates += (Join-Path $env:AFSDK_ASSEMBLY_DIR "OSIsoft.AFSDK.dll")
    }
    if ($env:PIHOME64) {
        $candidates += (Join-Path $env:PIHOME64 "AF\PublicAssemblies\4.0\OSIsoft.AFSDK.dll")
    }
    if ($env:PIHOME) {
        $candidates += (Join-Path $env:PIHOME "AF\PublicAssemblies\4.0\OSIsoft.AFSDK.dll")
    }
    $pf86 = ${env:ProgramFiles(x86)}
    if ($pf86) {
        $candidates += (Join-Path $pf86 "PIPC\AF\PublicAssemblies\4.0\OSIsoft.AFSDK.dll")
    }
    if ($env:ProgramFiles) {
        $candidates += (Join-Path $env:ProgramFiles "PIPC\AF\PublicAssemblies\4.0\OSIsoft.AFSDK.dll")
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    $gacRoot = Join-Path $winDir "Microsoft.NET\assembly\GAC_MSIL\OSIsoft.AFSDK"
    if (Test-Path -LiteralPath $gacRoot -PathType Container) {
        $found = Get-ChildItem -LiteralPath $gacRoot -Filter "OSIsoft.AFSDK.dll" -Recurse -File -ErrorAction SilentlyContinue |
            Sort-Object -Property @{ Expression = { Get-AssemblyVersionKey $_.FullName }; Descending = $true }, @{ Expression = { $_.FullName }; Descending = $true } |
            Select-Object -First 1
        if ($found) {
            return $found.FullName
        }
    }
    throw "OSIsoft.AFSDK.dll が見つかりません。環境変数 AFSDK_ASSEMBLY_DIR または -AfsdkDll を指定してください。"
}

$csc = Join-Path $winDir "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $csc -PathType Leaf)) {
    throw ".NET Framework 4.x コンパイラ (csc.exe) が見つかりません: $csc"
}

$afsdkPath = Resolve-AfsdkDll $AfsdkDll
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$outDll = Join-Path $OutDir "AfsdkWrapper.Bridge.dll"
$srcs = @(
    (Join-Path $bridgeDir "ColumnExtractor.cs"),
    (Join-Path $bridgeDir "ParallelBatchFetcher.cs")
)

Write-Host "Building $outDll"
Write-Host "  csc.exe : $csc"
Write-Host "  AFSDK   : $afsdkPath"

& $csc /nologo /codepage:65001 /target:library /optimize+ /warnaserror+ "/reference:$afsdkPath" "/out:$outDll" @srcs
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
Write-Host "Built successfully: $outDll"
