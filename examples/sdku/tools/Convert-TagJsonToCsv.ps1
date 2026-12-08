#requires -Version 5.1
<#
.SYNOPSIS
  Converts a UTF-8 JSON array of SDKU tag values to CSV, one row per tag record.
.EXAMPLE
  .\Convert-TagJsonToCsv.ps1 .\tags.json .\tags.csv
.EXAMPLE
  .\Convert-TagJsonToCsv.ps1 .\tags.json -Delimiter ',' -Force
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position=0)][string]$JsonPath,
    [Parameter(Position=1)][string]$CsvPath,
    [char]$Delimiter = ';',
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.Serialization

$source = (Resolve-Path -LiteralPath $JsonPath).ProviderPath
$target = if ($CsvPath) { $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($CsvPath) }
          else { [IO.Path]::ChangeExtension($source, '.csv') }
if ($target -eq $source) { throw 'Input and output must be different files.' }
if ([IO.File]::Exists($target) -and !$Force) { throw "File already exists: $target. Use -Force to replace it." }
if ($Delimiter -in '"', "`r", "`n") { throw 'Invalid CSV delimiter.' }

function Get-FieldText($node) {
    if ($node.GetAttribute('type') -notin 'array','object') { return $node.InnerText }
    # Keep a structured value in one CSV cell as compact JSON.
    $buffer = [IO.MemoryStream]::new()
    try {
        $json = [Runtime.Serialization.Json.JsonReaderWriterFactory]::CreateJsonWriter($buffer)
        try {
            $json.WriteStartElement('root')
            $json.WriteAttributeString('type',$node.GetAttribute('type'))
            foreach ($child in $node.ChildNodes) { $child.WriteTo($json) }
            $json.WriteEndElement()
            $json.Flush()
            return [Text.Encoding]::UTF8.GetString($buffer.ToArray())
        } finally { $json.Close() }
    } finally { $buffer.Dispose() }
}

$columns = 'tagName','value','date','invalid'
$temp = Join-Path ([IO.Path]::GetDirectoryName($target)) ([IO.Path]::GetRandomFileName())
$count = 0
try {
    $stream = [IO.File]::OpenRead($source)
    try {
        $bom = [byte[]]::new(3)
        if ($stream.Read($bom,0,3) -ne 3 -or $bom[0] -ne 0xef -or $bom[1] -ne 0xbb -or $bom[2] -ne 0xbf) {
            $stream.Position = 0
        }
        # The .NET JSON reader exposes scalar text without converting dates or rounding numbers.
        $reader = [Runtime.Serialization.Json.JsonReaderWriterFactory]::CreateJsonReader($stream,[Xml.XmlDictionaryReaderQuotas]::Max)
        try {
            [void]$reader.MoveToContent()
            if ($reader.GetAttribute('type') -ne 'array') { throw 'Expected a JSON array of tag records.' }
            $reader.ReadStartElement('root')
            $writer = [IO.StreamWriter]::new($temp,$false,[Text.UTF8Encoding]::new($true))
            try {
                $writer.WriteLine(($columns -join $Delimiter))
                $doc = [Xml.XmlDocument]::new()
                $doc.PreserveWhitespace = $true
                while ($reader.MoveToContent() -eq [Xml.XmlNodeType]::Element) {
                    if ($reader.GetAttribute('type') -ne 'object') { throw "Expected an object at record $($count+1)." }
                    $record = $doc.ReadNode($reader)
                    $cells = foreach ($name in $columns) {
                        $field = $record[$name]
                        if ($null -eq $field) { throw "Missing field '$name' in record $($count+1)." }
                        $value = Get-FieldText $field
                        '"' + $value.Replace('"','""') + '"'
                    }
                    $writer.WriteLine(($cells -join $Delimiter))
                    $count++
                }
                $reader.ReadEndElement()
                if ($reader.MoveToContent() -ne [Xml.XmlNodeType]::None) { throw 'Unexpected content after the JSON array.' }
            } finally { $writer.Dispose() }
        } finally { $reader.Close() }
    } finally { $stream.Dispose() }
    if ($Force -and [IO.File]::Exists($target)) { [IO.File]::Replace($temp,$target,[NullString]::Value) }
    else { [IO.File]::Move($temp,$target) }
} finally { if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) } }
Write-Output "Wrote $count records to $target"
