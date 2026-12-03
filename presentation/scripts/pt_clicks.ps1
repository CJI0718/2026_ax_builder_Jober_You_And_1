# PowerPoint (COM) - capture version.
#  - shapes named c1_*, c2_*, ... appear one group per click (fade). In a group the first shape is On Click,
#    names with "_after" start after the previous one, the rest start with it. Names with "_wipe" wipe in from the left.
#  - embedded videos start by themselves when the slide opens and loop.
# Saves pptx + pdf (pdf shows the final state of every slide).
# usage: powershell -ExecutionPolicy Bypass -File pt_clicks.ps1 <in.pptx> <out.pptx> <out.pdf>
param([string]$In, [string]$Out, [string]$Pdf)
$ErrorActionPreference = "Stop"
$pp = New-Object -ComObject PowerPoint.Application
$pres = $pp.Presentations.Open($In, 0, 0, 0)
foreach ($sl in $pres.Slides) {
  $seq = $sl.TimeLine.MainSequence
  for ($i = $seq.Count; $i -ge 1; $i--) { $seq.Item($i).Delete() }
  for ($j = $sl.TimeLine.InteractiveSequences.Count; $j -ge 1; $j--) {
    $is = $sl.TimeLine.InteractiveSequences.Item($j)
    for ($k = $is.Count; $k -ge 1; $k--) { $is.Item($k).Delete() }
  }
  $groups = @{}
  foreach ($sh in $sl.Shapes) {
    if ($sh.Type -eq 16) {
      $ps = $sh.AnimationSettings.PlaySettings
      $ps.HideWhileNotPlaying = 0
      $ps.RewindMovie = 0
      $ps.LoopUntilStopped = -1
      # msoAnimEffectMediaPlay = 83, AfterPrevious = 3 ("Start: Automatically")
      $null = $seq.AddEffect($sh, 83, 0, 3)
      "slide=$($sl.SlideIndex) video=$($sh.Name) length_ms=$($sh.MediaFormat.Length)"
    }
    if ($sh.Name -match '^c(\d+)_') {
      $n = [int]$Matches[1]
      if (-not $groups.ContainsKey($n)) { $groups[$n] = @() }
      $groups[$n] += ,$sh
    }
  }
  foreach ($n in ($groups.Keys | Sort-Object)) {
    $first = $true
    foreach ($sh in $groups[$n]) {
      # trigger OnPageClick = 1, WithPrevious = 2, AfterPrevious = 3; msoAnimEffectFade = 10, Wipe = 22
      $trig = if ($first) { 1 } elseif ($sh.Name -like '*_after*') { 3 } else { 2 }
      if ($sh.Name -like '*_wipe*') {
        $e = $seq.AddEffect($sh, 22, 0, $trig)
        $e.EffectParameters.Direction = 4   # msoAnimDirectionLeft: from the left
        $e.Timing.Duration = 0.6
      } else {
        $e = $seq.AddEffect($sh, 10, 0, $trig)
        $e.Timing.Duration = 0.3
      }
      $first = $false
    }
    "slide=$($sl.SlideIndex) group=c$n shapes=$($groups[$n].Count)"
  }
}
$pres.SaveAs($Out, 24)
$pres.SaveAs($Pdf, 32)
try { $pres.Close() } catch {}
$pp.Quit()
