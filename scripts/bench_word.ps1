# Convert only the locally generated synthetic DOCX examples in an isolated Word instance.
param(
    [Parameter(Mandatory=$true)][string]$Folder,
    [Parameter(Mandatory=$true)][string]$Target,
    [int]$Seed = 197253,
    [int]$Start = 0,
    [int]$Count = 1,
    [string[]]$Kinds = @('flat','repeat','moved','continue','wrapped','stacked','cards','groups'),
    [string[]]$Faults = @('normal','net','pending'),
    [switch]$Legacy,
    [string]$StopFile
)
$ErrorActionPreference = 'Stop'
$inputDir = (Resolve-Path -LiteralPath $Folder).Path
if (Test-Path -LiteralPath $Target) { throw 'Choose a new output folder' }
$outputDir = (New-Item -ItemType Directory -Path $Target).FullName
$missing = [Type]::Missing
$word = New-Object -ComObject Word.Application
$total = 0
try {
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $word.AutomationSecurity = 3
    if ($word.Documents.Count -ne 0) { throw 'Expected an isolated instance' }
    for ($i=$Start; $i -lt ($Start+$Count); $i++) {
        foreach ($kind in $Kinds) {
            foreach ($fault in $Faults) {
                if ($StopFile -and (Test-Path -LiteralPath $StopFile)) { throw 'STOP' }
                $name = 'paper-{0}-{1:D4}-{2}-{3}' -f $Seed,$i,$kind,$fault
                if ($name -notmatch '^paper-\d+-\d+-(flat|repeat|moved|continue|wrapped|stacked|cards|groups)-(normal|net|pending)$') {
                    throw 'Only synthetic payroll cases are supported'
                }
                $infile = Join-Path $inputDir "$name.docx"
                $dest = Join-Path $outputDir $name
                if (-not (Test-Path -LiteralPath $infile -PathType Leaf)) { throw 'Missing synthetic input' }
                $doc = $word.Documents.Open($infile, $false, $true, $false)
                try {
                    $doc.RemoveDocumentInformation(99)
                    $doc.SaveAs2("$dest.docx", 16, $false, $missing, $false)
                    $doc.ExportAsFixedFormat("$dest.pdf", 17, $false)
                    if ($Legacy -and $total -eq 0) {
                        $doc.SaveAs2("$dest.doc", 0, $false, $missing, $false)
                    }
                } finally {
                    $doc.Close(0)
                    $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($doc)
                }
                $total++
                if ($total -eq 1 -or $total % 24 -eq 0) { Write-Output "$total DOCX and PDF pairs $(Get-Date -Format o)" }
            }
        }
    }
    Write-Output "Converted $total pairs"
} finally {
    if ($word.Documents.Count -eq 0) { $word.Quit(0) }
    $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($word)
}
