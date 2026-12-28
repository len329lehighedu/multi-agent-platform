# Makes this Windows computer refuse to load one Python program file. For a throwaway machine (GitHub's) only.
param([Parameter(Mandatory)][string]$Module)
$ErrorActionPreference = "Stop"
function Tell($text) { Write-Host ("::notice title=Blocking a file::" + ("$text" -replace "%", "%25" -replace "`r?`n", "%0A")) }
$file = python -c "import importlib.util, sys; print(importlib.util.find_spec(sys.argv[1]).origin)" $Module
$folder = Split-Path $file
$examples = "$env:windir\schemas\CodeIntegrity\ExamplePolicies"

function Try-Policy($name, $rules) {
    Copy-Item "$examples\AllowAll.xml" allow.xml -Force
    Merge-CIPolicy -PolicyPaths allow.xml -OutputFilePath block.xml -Rules $rules | Out-Null
    Set-RuleOption -FilePath block.xml -Option 0           # programs, not only drivers
    Set-RuleOption -FilePath block.xml -Option 3 -Delete   # refuse, do not only report
    Set-RuleOption -FilePath block.xml -Option 6           # the policy itself is not signed
    Set-RuleOption -FilePath block.xml -Option 16          # no restart
    Set-CIPolicyIdInfo -FilePath block.xml -PolicyName $name -ResetPolicyID | Out-Null
    [xml]$written = Get-Content block.xml
    $id = $written.SiPolicy.PolicyID
    ConvertFrom-CIPolicy -XmlFilePath block.xml -BinaryFilePath "$pwd\$id.cip" | Out-Null
    $answer = CiTool --update-policy "$pwd\$id.cip" --json | Out-String
    Start-Sleep 10
    $said = cmd /c "python -c ""import $Module"" 2>&1" | Select-Object -Last 1
    $events = Get-WinEvent -FilterHashtable @{ LogName = "Microsoft-Windows-CodeIntegrity/Operational" } -MaxEvents 6 -ErrorAction SilentlyContinue | ForEach-Object { "$($_.Id) $($_.Message.Substring(0, [Math]::Min(200, $_.Message.Length)))" }
    Tell "$name ($file)`npolicy ${id}: $answer`nrules: $(($written.SiPolicy.FileRules.ChildNodes | ForEach-Object { $_.OuterXml.Substring(0, [Math]::Min(230, $_.OuterXml.Length)) }) -join "`n")`npython: $said`nevents:`n$($events -join "`n")"
    return "$said" -match "Application Control policy"
}

if (Try-Policy "By hash" (New-CIPolicyRule -Level Hash -DriverFilePath $file -Deny)) { exit 0 }
if (Try-Policy "By path" (New-CIPolicyRule -FilePathRule "$folder\*" -Deny)) { exit 0 }
Write-Host "::error::Windows did not block $Module"
exit 1
