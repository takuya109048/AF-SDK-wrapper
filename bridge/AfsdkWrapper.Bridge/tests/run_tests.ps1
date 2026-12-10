$ErrorActionPreference = "Stop"

$testsDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$bridgeDir = Split-Path -Parent $testsDir
$csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) {
    throw ".NET Framework 4.x コンパイラ (csc.exe) が見つかりません: $csc"
}

$tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("afsdk-bridge-test-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null

try {
    $stubDll = Join-Path $tmpDir "OSIsoft.AFSDK.dll"
    $bridgeDll = Join-Path $tmpDir "AfsdkWrapper.Bridge.dll"
    $testExe = Join-Path $tmpDir "ColumnExtractorTests.exe"

    & $csc /nologo /target:library /optimize+ /warnaserror+ "/out:$stubDll" (Join-Path $testsDir "StubAfsdk.cs")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    & $csc /nologo /target:library /optimize+ /warnaserror+ "/reference:$stubDll" "/out:$bridgeDll" `
        (Join-Path $bridgeDir "ColumnExtractor.cs") `
        (Join-Path $bridgeDir "ParallelBatchFetcher.cs")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    & $csc /nologo /target:exe /optimize+ /warnaserror+ "/reference:$stubDll" "/reference:$bridgeDll" "/out:$testExe" (Join-Path $testsDir "ColumnExtractorTests.cs")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    & $testExe
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    if (Test-Path $tmpDir) {
        Remove-Item -Recurse -Force $tmpDir -ErrorAction SilentlyContinue
    }
}
