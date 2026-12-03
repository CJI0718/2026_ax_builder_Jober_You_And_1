# PowerPoint (COM) - set every embedded video to start automatically, keep last frame, save pptx + pdf,
# then run the slide show and check that the videos actually play.
# usage: powershell -ExecutionPolicy Bypass -File pt_autoplay.ps1 <in.pptx> <out.pptx> <out.pdf>
param([string]$In, [string]$Out, [string]$Pdf)
$ErrorActionPreference = "Stop"
$pp = New-Object -ComObject PowerPoint.Application
$pres = $pp.Presentations.Open($In, 0, 0, 0)
$videos = @()
foreach ($sl in $pres.Slides) {
  $seq = $sl.TimeLine.MainSequence
  for ($i = $seq.Count; $i -ge 1; $i--) { $seq.Item($i).Delete() }
  foreach ($sh in $sl.Shapes) {
    if ($sh.Type -eq 16) {
      $ps = $sh.AnimationSettings.PlaySettings
      $ps.HideWhileNotPlaying = 0
      $ps.RewindMovie = 0
      $ps.LoopUntilStopped = 0
      # msoAnimEffectMediaPlay = 83, msoAnimTriggerAfterPrevious = 3  ("Start: Automatically")
      $null = $seq.AddEffect($sh, 83, 0, 3)
      $videos += ,@($sl.SlideIndex, $sh.Name, $sh.MediaFormat.Length)
    }
  }
  # remove the empty interactive (on-click) sequences python-pptx may leave
  for ($j = $sl.TimeLine.InteractiveSequences.Count; $j -ge 1; $j--) {
    $is = $sl.TimeLine.InteractiveSequences.Item($j)
    for ($k = $is.Count; $k -ge 1; $k--) { $is.Item($k).Delete() }
  }
}
$pres.SaveAs($Out, 24)
$pres.SaveAs($Pdf, 32)
try { $pres.Close() } catch {}
$pres = $pp.Presentations.Open($Out, -1, 0, 0)
foreach ($v in $videos) { "video slide=$($v[0]) name=$($v[1]) length_ms=$($v[2])" }
# play check: start the show on each video slide, wait, read the player position
$set = $pres.SlideShowSettings
$set.ShowType = 1
$win = $set.Run()
foreach ($v in $videos) {
  $win.View.GotoSlide($v[0])
  Start-Sleep -Milliseconds 3500
  $sh = $pres.Slides.Item($v[0]).Shapes.Item($v[1])
  $pos = $win.View.Player($sh.Id).CurrentPosition
  "play slide=$($v[0]) position_ms_after_3.5s=$pos"
}
$win.View.Exit()
try { $pres.Close() } catch {}
$pp.Quit()
