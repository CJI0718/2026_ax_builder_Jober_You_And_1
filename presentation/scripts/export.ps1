param([string]$In, [string]$OutDir, [int]$W = 1600)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $OutDir | Out-Null
Get-ChildItem $OutDir -Filter *.png | Remove-Item -Force
$app = New-Object -ComObject PowerPoint.Application
try {
  $p = $app.Presentations.Open($In, $true, $false, $false)
  $h = [int]($W * $p.PageSetup.SlideHeight / $p.PageSetup.SlideWidth)
  $i = 1
  foreach ($s in $p.Slides) {
    $s.Export((Join-Path $OutDir ("s{0:D2}.png" -f $i)), "PNG", $W, $h)
    $i++
  }
  $p.Close()
} finally {
  $app.Quit()
}
"exported $($i-1)"
