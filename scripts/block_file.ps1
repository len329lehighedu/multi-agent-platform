# Makes this Windows computer refuse to load one Python program file. For a throwaway machine (GitHub's) only.
param([Parameter(Mandatory)][string]$Module)
$ErrorActionPreference = "Stop"
$file = python -c "import importlib.util, sys; print(importlib.util.find_spec(sys.argv[1]).origin)" $Module
Write-Host "Blocking $file"
$rules = New-CIPolicyRule -Level Hash -DriverFilePath $file -Deny
Copy-Item "$env:windir\schemas\CodeIntegrity\ExamplePolicies\AllowAll.xml" allow.xml
Merge-CIPolicy -PolicyPaths allow.xml -OutputFilePath block.xml -Rules $rules | Out-Null
Set-RuleOption -FilePath block.xml -Option 0           # programs, not only drivers
Set-RuleOption -FilePath block.xml -Option 3 -Delete   # refuse, do not only report
$id = (Set-CIPolicyIdInfo -FilePath block.xml -PolicyName "Block one file" -ResetPolicyID) -replace '.*(\{[^}]+\}).*', '$1'
ConvertFrom-CIPolicy -XmlFilePath block.xml -BinaryFilePath "$id.cip" | Out-Null
CiTool --update-policy "$id.cip" --json
Start-Sleep 5
