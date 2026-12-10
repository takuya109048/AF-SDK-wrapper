param(
    [string]$AfsdkDll = "",
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"

$bridgeDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $OutDir) {
    $OutDir = Join-Path $bridgeDir "bin\Release"
}

function Resolve-AfsdkDll([string]$Explicit) {
    if ($Explicit) {
        if (-not (Test-Path $Explicit)) {
            throw "指定された OSIsoft.AFSDK.dll が見つかりません: $Explicit"
        }
        return (Resolve-Path $Explicit).Path
    }
    $candidates = @()
    if ($env:AFSDK_ASSEMBLY_DIR) {
        $candidates += (Join-Path $env:AFSDK_ASSEMBLY_DIR "OSIsoft.AFSDK.dll")
    }
    $candidates += @(
        "C:\Program Files (x86)\PIPC\AF\PublicAssemblies\4.0\OSIsoft.AFSDK.dll",
        "C:\Program Files\PIPC\AF\PublicAssemblies\4.0\OSIsoft.AFSDK.dll"
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) {
            return (Resolve-Path $candidate).Path
        }
    }
    $gacRoot = "C:\Windows\Microsoft.NET\assembly\GAC_MSIL\OSIsoft.AFSDK"
    if (Test-Path $gacRoot) {
        $found = Get-ChildItem $gacRoot -Filter "OSIsoft.AFSDK.dll" -Recurse -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($found) {
            return $found.FullName
        }
    }
    throw "OSIsoft.AFSDK.dll が見つかりません。環境変数 AFSDK_ASSEMBLY_DIR または -AfsdkDll を指定してください。"
}

$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) {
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

& $csc /nologo /target:library /optimize+ /warnaserror+ "/reference:$afsdkPath" "/out:$outDll" @srcs
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
Write-Host "Built successfully: $outDll"
