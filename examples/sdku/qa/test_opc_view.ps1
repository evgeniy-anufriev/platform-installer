#requires -Version 5.1
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$convert = Join-Path $PSScriptRoot '../tools/ConvertTo-OpcView.ps1'
$dir = [IO.Directory]::CreateDirectory((Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid()))).FullName
$model = Join-Path $dir 'model.xlsx'
$addresses = Join-Path $dir 'addresses.xlsx'
$output = Join-Path $dir 'view.csv'
$bindings = Join-Path $dir 'addressAttrs.tsv'
$report = Join-Path $dir 'view.bindings.csv'

# Only the workbook parts read by the converter are needed for these fixtures.
function Add-Part($zip,$name,$xml) {
    $stream = [IO.StreamWriter]::new($zip.CreateEntry($name).Open())
    try { $stream.Write($xml) } finally { $stream.Dispose() }
}
function New-Workbook($file,$sheets) {
    [IO.File]::Delete($file)
    $zip = [IO.Compression.ZipFile]::Open($file,'Create')
    try {
        $book = @()
        $rels = @()
        foreach ($name in $sheets.Keys) {
            $book += "<sheet name='$name' r:id='$name'/>"
            $rels += "<Relationship Id='$name' Target='worksheets/$name.xml'/>"
            $number = 0
            $rows = foreach ($line in $sheets[$name]) {
                $number++
                $column = 0
                $cells = foreach ($value in $line.Split('|')) {
                    $ref = [string][char](65+$column) + $number
                    $column++
                    if ($value) { "<c r='$ref' t='inlineStr'><is><t>$value</t></is></c>" }
                }
                "<row r='$number'>$($cells -join '')</row>"
            }
            Add-Part $zip "xl/worksheets/$name.xml" "<worksheet><sheetData>$($rows -join '')</sheetData></worksheet>"
        }
        Add-Part $zip 'xl/workbook.xml' "<workbook xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'><sheets>$($book -join '')</sheets></workbook>"
        Add-Part $zip 'xl/_rels/workbook.xml.rels' "<Relationships>$($rels -join '')</Relationships>"
    } finally { $zip.Dispose() }
}
function Read-Tags {
    $tags = [Collections.Generic.Dictionary[string,string]]::new()
    $seen = [Collections.Generic.HashSet[string]]::new()
    foreach ($line in [IO.File]::ReadAllLines($output)) {
        $f = $line.Split([char]9)
        if ($f.Length -ne 8 -or $f[1] -cmatch '[A-Z]|_$') { throw "Invalid OPC row: $line" }
        if ($f[0] -and !$seen.Contains($f[0])) { throw "Missing parent: $line" }
        $path = (@($f[0],$f[1]) | Where-Object { $_ }) -join '.'
        if (!$seen.Add($path)) { throw "Duplicate: $path" }
        if ($f[4] -eq 'T') {
            if ($f[6] -cne 'Output' -or $f[7] -cne 'Boolean') { throw "Invalid tag fields: $line" }
            $tags.Add($path,$f[5])
        }
    }
    return ,$tags
}
try {
    $sheets = [ordered]@{
        objects = @('parent|name|label|type','NPS1__NPS|NPS1_NPS__ZDV_1|Valve|T','|NPS1__NPS|Station|T','|RP1_NPS_RP__|RP|T')
        objectTypes = @('name|label|valueAttrType','|||name|label|valueAttrType','||||||name|label|valueAttrType',
                        'T|Type|FOLDER','|||State_|State|FOLDER','||||||StatusSrc_|Status|BOOL')
    }
    New-Workbook $model $sheets
    & $convert $model $output -Prefix 'AK_.Demo_'
    $tags = Read-Tags
    if ($tags.Count -ne 3 -or $tags['ak.demo.nps_nps1.state.statussrc'] -cne 'NPS1__NPS.State_.StatusSrc_' -or
        $tags['ak.demo.nps_nps1.sw_1.state.statussrc'] -cne 'NPS1_NPS__ZDV_1.State_.StatusSrc_' -or
        !$tags.ContainsKey('ak.demo.rp_rp1.state.statussrc')) { throw 'Incorrect model hierarchy' }

    $rows = @('object|parameter|active|driver|address',
              'ValveInCSPA|.State_.StatusSrc_|true|opcua-client-demo|ns=2;s=AK.DEMO.NPS_NPS1_.SW_1.STATUS,0,1,1(2)')
    $aliases = @{ValveInCSPA='NPS1_NPS__ZDV_1'}
    New-Workbook $addresses @{addressAttrs=$rows}
    $warnings = @()
    & $convert $model $output -AddressWorkbook $addresses -Prefix 'AK.DEMO' -Force -WarningVariable warnings
    if ($warnings.Count -ne 1 -or $warnings[0] -notlike '*ValveInCSPA.State_.StatusSrc_*') {
        throw 'Missing warning for an unmatched CSPA object'
    }
    & $convert $model $output -AddressWorkbook $addresses -ObjectMap $aliases -Prefix 'AK.DEMO' -Force
    $expected = [IO.File]::ReadAllText($output)
    $tags = Read-Tags
    if ($tags.Count -ne 3 -or $tags['ak.demo.nps_nps1.sw_1.status'] -cne 'NPS1_NPS__ZDV_1.State_.StatusSrc_') {
        throw 'Incorrect mapped address or SDKU signal'
    }
    $sheets.addressAttrs = $rows
    New-Workbook $model $sheets
    & $convert $model $output -ObjectMap $aliases -Prefix 'AK.DEMO' -Force
    if ([IO.File]::ReadAllText($output) -cne $expected) { throw 'Embedded and separate maps differ' }

    $sheets.addressAttrs += 'NPS1__NPS|.State_.StatusSrc_|true|opc|ns=2;s=ak.demo.nps_nps1.sw_1.status_,0,1(2)'
    New-Workbook $model $sheets
    try {
        & $convert $model $output -ObjectMap $aliases -Force
        throw 'Expected an address collision'
    } catch { if ($_.Exception.Message -notlike '*Duplicate browse path*') { throw } }
    if ([IO.File]::ReadAllText($output) -cne $expected) { throw 'Collision damaged the previous output' }

    $modelRows = [ordered]@{
        objects = @('parent|name|label|type','|NPS9_NPS___|Station|NPS',
                    'NPS9_NPS___|NPS9_NPS__ZDV_3|Valve 3|ZDV','NPS9_NPS___|NPS9_NPS__ZDV_2|Valve 2|ZDV')
        objectTypes = @('name|label|valueAttrType','|||name|label|valueAttrType','||||||name|label|valueAttrType',
                        'NPS|Station|FOLDER','|||TI|Values|FOLDER','||||||PconnIn|Pressure|DOUBLE',
                        'ZDV|Valve|FOLDER','|||Remont|Repair|FOLDER','||||||Status|Status|INT')
    }
    New-Workbook $model $modelRows
    $data = @('object|parameter|active|driver|reference|direction|connection',
              'NPS9_NPS__ZDV_2|.State.Rem|true|opc|ns=2;s=AK.Demo.NPS_NPS9.SW_3.Remont.Status,0,1(2)|Input|OPCUA_CSPA',
              'NPS9_NPS__KIP_PCONNIN|.TI.Value|true|opc|ns=2;s=ak.demo.nps_nps9.pconnin,0,1(2)|Input|OPCUA_CSPA',
              'NPS9_NPS__KIP_PCONOUT|.TI.Value|true|opc|ns=2;s=ak.demo.nps_nps9.pconnin,0,1(2)|Input|OPCUA_CSPA',
              'NPS9_NPS__ZDV_3|.State.Rem|false|opc|ns=2;s=ak.demo.nps_nps9.sw_3.status|Input|OPCUA_CSPA',
              'NPS9_NPS__ZDV_3|.State.Rem|true|opc|ns=2;s=ak.demo.nps_nps9.sw_3.unknown|Input|OPCUA_CSPA')
    [IO.File]::WriteAllLines($bindings, [string[]]($data -replace '\|',([string][char]9)))
    & $convert $model $output -CspaBindings $bindings -Force
    $audit = @(Import-Csv $report -Delimiter ';')
    $tags = @([IO.File]::ReadAllLines($output) | Where-Object { $_.Split([char]9)[4] -eq 'T' })
    if ($audit.Count -ne 5 -or $tags.Count -ne 2 -or $audit[0].signal -cne 'NPS9_NPS__ZDV_3.Remont.Status' -or
        $audit[0].dataType -ne 'Int32' -or !$audit[0].note -or $audit[1].signal -cne 'NPS9_NPS___.TI.PconnIn' -or
        $audit[1].signal -cne $audit[2].signal -or !$audit[2].note -or $audit[3].status -ne 'inactive' -or
        $audit[4].status -ne 'unconfirmed SDKU attribute or data type') { throw 'Incorrect CSPA address resolution' }
    $modelRows.addressAttrs = @('object|parameter|active|driver|reference',
        'NPS9_NPS__ZDV_2|.Remont.Status|true|opc|ns=2;s=ak.demo.nps_nps9.sw_3.remont.status')
    $modelRows.objectTypes += '|||State|State|FOLDER','||||||Status|State|INT'
    $modelRows.objects += '|LU1_LU___|NPS9 - NPS10|LU','|LU2_LU___|NPS10 - RP7|LU',
        'LU1_LU___|LU1_KP_27__|KP 27|KP','LU1_KP_27__|LU1_LU_27_ZDV_005-2|Valve|ZDV'
    $modelRows.objectTypes += 'LU|Line|FOLDER','KP|Point|FOLDER'
    New-Workbook $model $modelRows
    & $convert $model $output -Prefix AK.DEMO -Force
    $actual=@{}
    foreach ($line in [IO.File]::ReadAllLines($output)) {
        $f=$line.Split([char]9)
        if ($f[4] -eq 'T') { $actual[$f[0]+'.'+$f[1]]=$f[5] }
    }
    if ($actual.Count -ne 7 -or $actual['ak.demo.nps_nps9.sw_2.remont.status'] -cne 'NPS9_NPS__ZDV_2.Remont.Status' -or
        $actual['ak.demo.nps_nps9.sw_3.status'] -cne 'NPS9_NPS__ZDV_3.State.Status' -or
        $actual['ak.demo.mn_nps9rp7.kp_27.sw_005-2.status'] -cne 'LU1_LU_27_ZDV_005-2.State.Status' -or
        $actual['ak.demo.nps_nps9.pconnin'] -cne 'NPS9_NPS___.TI.PconnIn') { throw 'Incorrect built-in SDKU naming' }
    $modelRows.Remove('objectTypes')
    New-Workbook $model $modelRows
    & $convert $model $output -Prefix AK.DEMO -StandardSignals -Force
    $text=[IO.File]::ReadAllText($output)
    if (!$text.Contains("ak.demo.nps_nps9`tpconnout`tpconnout") -or !$text.Contains("NPS9_NPS___.TI.PconnOut`tOutput`tDouble")) {
        throw 'Objects-only preview lost the outgoing pressure'
    }
    Write-Output 'OPC view checks passed.'
} finally {
    foreach ($file in $model,$addresses,$output,$bindings,$report) { [IO.File]::Delete($file) }
    [IO.Directory]::Delete($dir)
}
