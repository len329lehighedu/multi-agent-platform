# Asks Windows which of the installed packages' files Smart App Control would refuse: its own policy, switched to "report only".
# The answer changes as Microsoft gets to know a file, so it is told, not tested. For a throwaway machine (GitHub's) only.
$ErrorActionPreference = "Stop"
function Tell($text) { Write-Host ("::notice title=Smart App Control::" + ($text -replace "%", "%25" -replace "`r?`n", "%0A")) }
$packages = python -c "import numpy, pathlib; print(pathlib.Path(numpy.__file__).parents[1])"
$files = Get-ChildItem $packages -Recurse -Include *.pyd, *.dll
$unsigned = $files | Where-Object { (Get-AuthenticodeSignature $_.FullName).Status -ne "Valid" }
Tell "$($unsigned.Count) of $($files.Count) program files in the packages carry no valid signature"
$policy = Get-ChildItem "$env:windir\schemas\CodeIntegrity\ExamplePolicies" -Filter "SmartAppControl*.xml" | Select-Object -First 1
if (-not $policy) { Tell "This Windows has no Smart App Control policy to try. It has: $((Get-ChildItem "$env:windir\schemas\CodeIntegrity\ExamplePolicies").Name -join ', ')"; exit 0 }
try {
    Copy-Item $policy.FullName sac.xml
    Set-RuleOption -FilePath sac.xml -Option 3    # report only
    Set-RuleOption -FilePath sac.xml -Option 14   # ask Microsoft's reputation service, as Smart App Control does
    Set-CIPolicyIdInfo -FilePath sac.xml -PolicyName "Report" -ResetPolicyID | Out-Null
    $id = ([xml](Get-Content sac.xml)).SiPolicy.PolicyID
    ConvertFrom-CIPolicy -XmlFilePath sac.xml -BinaryFilePath "$pwd\$id.cip" | Out-Null
    appidtel start -mionly
    CiTool --update-policy "$pwd\$id.cip" --json
    Start-Sleep 20
    $since = Get-Date
    # A file nobody has seen before must be refused, or the answer means nothing.
    $known = $files | Where-Object { $_.Name -like "jiter*.pyd" } | Select-Object -First 1
    [IO.File]::WriteAllBytes("$pwd\never_seen.pyd", [IO.File]::ReadAllBytes($known.FullName) + [Guid]::NewGuid().ToByteArray())
    python -c "import ctypes, os; ctypes.PyDLL(os.path.abspath('never_seen.pyd'))"
    python -m module_platform.native
    python -c "import anthropic, openai, jiter, flask, markupsafe, yaml, PIL.Image, contourpy, tornado.speedups, playwright.sync_api, pandas, scipy.special, scipy.spatial, sklearn.ensemble, bokeh.plotting"
    Start-Sleep 15
    $events = Get-WinEvent -FilterHashtable @{ LogName = "Microsoft-Windows-CodeIntegrity/Operational"; StartTime = $since; Id = 3076, 3077 } -ErrorAction SilentlyContinue
    $loaded = $events | ForEach-Object { if ($_.Message -match "attempted to load (\S+)") { $Matches[1] } } | Sort-Object -Unique
    $names = $loaded | Where-Object { $_ -match "site-packages" } | ForEach-Object { ($_ -split "site-packages\\")[1] }
    $control = if ($loaded -match "never_seen") { "yes" } else { "NO, so this answer means nothing" }
    Tell ("Refuses a file nobody has seen: $control`nOf our packages it would refuse $(@($names).Count) of the files that were loaded:`n" + ($names -join "`n") + "`nFirst report: $(@($events)[0].Message)")
} catch { Tell "Could not try it: $_" }
exit 0
