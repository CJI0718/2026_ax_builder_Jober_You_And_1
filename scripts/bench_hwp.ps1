# Convert only synthetic tables created by scripts/bench_documents.py or bench_paragraphs.py.
# No source documents, permission registry changes, or existing open windows are used.
param(
    [Parameter(Mandatory=$true)][string]$Folder,
    [switch]$Text,
    [string]$StopFile,
    [int]$Limit = 0
)
$ErrorActionPreference = 'Stop'
$dir = (Resolve-Path -LiteralPath $Folder).Path
$ext = if ($Text) { 'txt' } else { 'html' }
$format = if ($Text) { 'TEXT' } else { 'HTML' }
$files = @(Get-ChildItem -LiteralPath $dir -Filter "paper-*.$ext" -File | Where-Object {
    $_.Name -match '^paper-\d+-\d+-[a-z]+-(normal|net|pending|broken|changed|same|employer|month|payday|nodate)\.(html|txt)$'
} | Sort-Object Name)
if (-not $files.Count) { throw 'No synthetic tables' }
$hwp = New-Object -ComObject HWPFrame.HwpObject
$count = 0
try {
    $hwp.XHwpWindows.Item(0).Visible = $false
    foreach ($item in $files) {
        if ($StopFile -and (Test-Path -LiteralPath $StopFile)) { throw 'STOP' }
        $file = [IO.Path]::ChangeExtension($item.FullName, '.hwp')
        if (Test-Path -LiteralPath $file) { continue }
        $html = [IO.File]::ReadAllText($item.FullName, [Text.Encoding]::UTF8)
        if ($html.Length -gt 50000 -or $html -match '<(?!/?(html|head|body|td|tr|table|br|p|meta|strike|b|u)\b)|href=|src=|url\(') {
            throw 'Expected a synthetic table only'
        }
        # SetTextFile accepts a Unicode string and handles code-page conversion itself.
        $html = $html.Replace('<meta charset="utf-8">', '')
        $hwp.Clear(1)
        if (-not $hwp.SetTextFile($html, $format, '')) { throw 'Table import failed' }
        $data = [Convert]::FromBase64String($hwp.GetTextFile('HWP', ''))
        if ($data.Length -lt 512 -or $data[0] -ne 208) { throw 'Expected HWP 5 OLE file' }
        $stream = [IO.File]::Open($file, [IO.FileMode]::CreateNew)
        try { $stream.Write($data, 0, $data.Length) } finally { $stream.Dispose() }
        $count++
        if ($count % 25 -eq 0 -or $count -eq 1) { Write-Output "$count HWP files $(Get-Date -Format o)" }
        if ($Limit -gt 0 -and $count -ge $Limit) { break }
    }
    Write-Output "Converted $count HWP files"
} finally {
    $hwp.Clear(1)
    $hwp.Quit()
    $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($hwp)
}
