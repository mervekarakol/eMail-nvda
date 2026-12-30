# "kaynak" klasöründen kurulabilir .nvda-addon dosyası üretir.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$kaynak = Join-Path $PSScriptRoot 'kaynak'
$surum = [regex]::Match([IO.File]::ReadAllText("$kaynak\manifest.ini"), '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value
$hedef = Join-Path $PSScriptRoot "eMail-$surum.nvda-addon"
if (Test-Path -LiteralPath $hedef) { Remove-Item -LiteralPath $hedef }

$zip = [IO.Compression.ZipFile]::Open($hedef, 'Create')
try {
    Get-ChildItem -LiteralPath $kaynak -Recurse -File |
        Where-Object { $_.FullName -notmatch '__pycache__' } |
        ForEach-Object {
            $ad = $_.FullName.Substring($kaynak.Length + 1).Replace('\', '/')
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $_.FullName, $ad)
        }
} finally {
    $zip.Dispose()
}
Write-Output $hedef
