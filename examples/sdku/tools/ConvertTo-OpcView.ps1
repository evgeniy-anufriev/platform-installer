#requires -Version 5.1
<#
.SYNOPSIS
  Создаёт OPC UA view.csv из листов objects и objectTypes книги XLSX.
.EXAMPLE
  .\ConvertTo-OpcView.ps1 -Workbook .\model.xlsx -Output .\view.csv
.EXAMPLE
  .\ConvertTo-OpcView.ps1 .\model.xlsx .\view.csv -TypeMap @{FLOAT='Float'} -Force
.EXAMPLE
  .\ConvertTo-OpcView.ps1 .\model.xlsx .\view.csv -Prefix 'ak.demo'
.DESCRIPTION
  Адрес сигнала: имя экземпляра + относительный путь атрибута через точку.
  -Prefix создаёт общие папки над объектами (ak.demo → ak → demo).
  Иерархия представления: префикс + цепочка parent из objects + путь атрибута.
  Пустая операция и UPSERT разрешены. Другие операции требуют предварительной
  подготовки актуального снимка. category не задаёт направление сигнала.
  -Direction задаёт направление всех листьев (по умолчанию Output).
  -TypeMap переопределяет отображение valueAttrType в тип восьмого поля.
  Неизвестные типы и нарушенные ссылки останавливают конвертацию.
  Выход: UTF-8 без BOM, TAB, восемь полей, без заголовка.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory,Position=0)][string]$Workbook,
    [Parameter(Position=1)][string]$Output = 'view.csv',
    [ValidateSet('Output','Input','Both')][string]$Direction = 'Output',
    [hashtable]$TypeMap = @{},
    [switch]$Force,
    [string]$Prefix = ''
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$src = (Resolve-Path -LiteralPath $Workbook).ProviderPath
$dst = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
if ($src -eq $dst) { throw 'Входной и выходной файлы совпадают.' }
if ([IO.File]::Exists($dst) -and !$Force) { throw "Файл уже существует: $dst. Для замены укажите -Force." }

function Read-XmlPart($path) {
    $entry = $zip.GetEntry($path)
    if (!$entry) { throw "В XLSX отсутствует $path" }
    $stream = $entry.Open()
    try {
        $xml = [xml]::new()
        $xml.XmlResolver = $null
        $reader = [Xml.XmlReader]::Create($stream, [Xml.XmlReaderSettings]::new())
        try { $xml.Load($reader) } finally { $reader.Dispose() }
        return ,$xml
    } finally { $stream.Dispose() }
}
function Part-Path($target) {
    ([uri]::new([uri]'http://xlsx/xl/workbook.xml', [string]$target)).AbsolutePath.TrimStart('/')
}
function Text-Runs($node) {
    ($node.SelectNodes("./*[local-name()='t'] | ./*[local-name()='r']/*[local-name()='t']") |
        ForEach-Object { $_.InnerText }) -join ''
}
function Sheet-Rows($name) {
    $sheet = $book.SelectSingleNode("//*[local-name()='sheet' and @name='$name']")
    if (!$sheet) { throw "В книге отсутствует лист $name" }
    $id = $sheet.GetAttribute('id','http://schemas.openxmlformats.org/officeDocument/2006/relationships')
    $part = Read-XmlPart (Part-Path $targets[$id])
    foreach ($row in $part.SelectNodes("//*[local-name()='sheetData']/*[local-name()='row']")) {
        $cells = @{}
        foreach ($c in $row.SelectNodes("./*[local-name()='c']")) {
            $col = 0
            foreach ($ch in ([regex]::Match($c.r,'^[A-Z]+').Value).ToCharArray()) {
                $col = 26 * $col + ([int]$ch - 64)
            }
            $v = $c.SelectSingleNode("./*[local-name()='v']")
            $s = if ($c.t -eq 'inlineStr') { Text-Runs $c.is }
                 elseif ($c.t -eq 's') { $strings[[int]$v.InnerText] }
                 elseif ($c.t -eq 'e') { throw "Ошибка Excel: $name!$($c.r)" }
                 elseif ($v) { $v.InnerText }
                 elseif ($c.f) { throw "Нет вычисленного значения формулы: $name!$($c.r)" }
            if ($null -ne $s -and $s -ne '') { $cells[$col] = [string]$s }
        }
        if ($cells.Count) { [pscustomobject]@{ Number=[int]$row.r; Cells=$cells } }
    }
}
function Check-Name([string]$value,$where) {
    if ([string]::IsNullOrWhiteSpace($value) -or $value -match '[.\t\r\n]') {
        throw "Пустое имя или разделитель пути в имени '$value' ($where)"
    }
}
function Check-Operation($value,$where) {
    if ($value -and $value -ne 'UPSERT') { throw "Операция '$value' не поддерживается ($where)" }
}
$zip = [IO.Compression.ZipFile]::OpenRead($src)
try {
    $book = Read-XmlPart 'xl/workbook.xml'
    $rels = Read-XmlPart 'xl/_rels/workbook.xml.rels'
    $targets = @{}
    $strings = @()
    foreach ($rel in $rels.DocumentElement.ChildNodes) {
        $targets[$rel.Id] = $rel.Target
        if ($rel.Type -like '*/sharedStrings') {
            $table = Read-XmlPart (Part-Path $rel.Target)
            $strings = @(foreach ($si in $table.DocumentElement.ChildNodes) { Text-Runs $si })
        }
    }
    $objects = @(Sheet-Rows 'objects')
    $definitions = @(Sheet-Rows 'objectTypes')
} finally { $zip.Dispose() }
if (!$objects.Count -or !$definitions.Count) { throw 'Пустой лист objects или objectTypes.' }
$headers = @{}
foreach ($key in $objects[0].Cells.Keys) { $headers[$objects[0].Cells[$key]] = $key }
foreach ($field in 'parent','name','label','type') {
    if (!$headers.ContainsKey($field)) { throw "В objects нет столбца $field" }
}

$levels = @()
$opColumn = 0
$headerEnd = 0
foreach ($row in $definitions) {
    $c = $row.Cells
    $triples = @($c.Keys | Where-Object { $c[$_] -eq 'name' -and $c[($_+1)] -eq 'label' -and $c[($_+2)] -eq 'valueAttrType' })
    if (!$triples.Count) { break }
    if ($triples.Count -ne 1) { throw "Неоднозначные заголовки objectTypes, строка $($row.Number)" }
    $levels += $triples[0]
    foreach ($key in $c.Keys) { if ($c[$key] -eq 'OPERATION') { $opColumn = $key } }
    $headerEnd = $row.Number
}
if ($levels.Count -lt 2) { throw 'Нужны заголовки типа и children на отдельных строках objectTypes.' }
$map = @{ BOOL='Boolean'; BOOLEAN='Boolean'; STRING='String'; FLOAT='Double'; DOUBLE='Double'; INT32='Int32'; TIME='Time' }
foreach ($key in $TypeMap.Keys) { $map[$key] = $TypeMap[$key] }
$types = [Collections.Generic.Dictionary[string,object]]::new()
$stack = @{}
foreach ($row in $definitions) {
    if ($row.Number -le $headerEnd) { continue }
    $c = $row.Cells
    Check-Operation $c[$opColumn] "objectTypes:$($row.Number)"
    for ($d=0; $d -lt $levels.Count; $d++) {
        $col = $levels[$d]
        $name = $c[$col]; $label = $c[($col+1)]; $kind = $c[($col+2)]
        if (!$name -and !$kind -and !$label) { continue }
        Check-Name $name "objectTypes:$($row.Number)"
        if (!$kind) { throw "Нет valueAttrType у $name в objectTypes:$($row.Number)" }
        if ($d -eq 0) {
            if ($kind -ne 'FOLDER') { throw "Корень типа $name должен быть FOLDER" }
            $current = [Collections.Generic.List[object]]::new()
            $types.Add($name,$current)
            $stack.Clear()
            $stack[0] = @{Path=''; Folder=$true}
            continue
        }
        $parent = $stack[($d-1)]
        if (!$parent -or !$parent.Folder) { throw "Отсутствует родитель FOLDER в objectTypes:$($row.Number)" }
        $path = if ($parent.Path) { "$($parent.Path).$name" } else { $name }
        $folder = $kind -eq 'FOLDER'
        if (!$folder -and !$map[$kind]) { throw "Неизвестный тип '$kind' в objectTypes:$($row.Number). Укажите -TypeMap." }
        foreach ($deep in @($stack.Keys)) { if ($deep -ge $d) { $stack.Remove($deep) } }
        $stack[$d] = @{Path=$path; Folder=$folder}
        $current.Add(@{Name=$name; Label=$label; Path=$path; Parent=$parent.Path; Folder=$folder; DataType=$map[$kind]})
    }
}

$index = [Collections.Generic.Dictionary[string,object]]::new()
$order = [Collections.Generic.List[string]]::new()
foreach ($row in $objects | Select-Object -Skip 1) {
    $c = $row.Cells
    if ($headers.ContainsKey('OPERATION')) { Check-Operation $c[$headers['OPERATION']] "objects:$($row.Number)" }
    $name=$c[$headers['name']]; $type=$c[$headers['type']]
    Check-Name $name "objects:$($row.Number)"
    if (!$type -or !$types.ContainsKey($type)) { throw "Для '$name' отсутствует тип '$type' (objects:$($row.Number))" }
    $index.Add($name,@{Name=$name; Parent=$c[$headers['parent']]; Label=$c[$headers['label']]; Type=$type})
    $order.Add($name)
}
if (!$order.Count) { throw 'В objects нет объектов.' }

function Write-Node($parent,$name,$label,$flag,$signal,$directionField,$dataType) {
    $path = if ($parent) { "$parent.$name" } else { $name }
    if (!$paths.Add($path)) { throw "Повторяющийся путь представления: $path" }
    $fields = @($parent,$name,$label,'Node',$flag,$signal,$directionField,$dataType)
    foreach ($field in $fields) { if ($field -match '[\r\n\t]') { throw "Недопустимый разделитель в поле для $path" } }
    $writer.WriteLine(($fields -join "`t"))
}
$paths = [Collections.Generic.HashSet[string]]::new()
$emitted = [Collections.Generic.Dictionary[string,string]]::new()
$temp = Join-Path ([IO.Path]::GetDirectoryName($dst)) ([IO.Path]::GetRandomFileName())
try {
    $writer = [IO.StreamWriter]::new($temp,$false,[Text.UTF8Encoding]::new($false))
    try {
        $rootPath = ''
        if ($Prefix.Length) {
            foreach ($segment in $Prefix.Split([char]'.')) {
                Check-Name $segment 'Prefix'
                Write-Node $rootPath $segment $segment 'F' '' 'None' ''
                $rootPath = if ($rootPath) { "$rootPath.$segment" } else { $segment }
            }
        }
        foreach ($start in $order) {
            $chain = [Collections.Generic.Stack[string]]::new()
            $visited = [Collections.Generic.HashSet[string]]::new()
            $id = $start
            while ($id -and !$emitted.ContainsKey($id)) {
                if (!$visited.Add($id)) { throw "Цикл parent у '$id'" }
                if (!$index.ContainsKey($id)) { throw "Не найден родитель '$id' объекта '$($chain.Peek())'" }
                $chain.Push($id)
                $id = $index[$id].Parent
            }
            while ($chain.Count) {
                $obj = $index[$chain.Pop()]
                $parent = if ($obj.Parent) { $emitted[$obj.Parent] } else { $rootPath }
                Write-Node $parent $obj.Name $obj.Label 'F' '' 'None' ''
                $base = if ($parent) { "$parent.$($obj.Name)" } else { $obj.Name }
                $emitted.Add($obj.Name,$base)
                foreach ($attr in $types[$obj.Type]) {
                    $branch = if ($attr.Parent) { "$base.$($attr.Parent)" } else { $base }
                    if ($attr.Folder) { Write-Node $branch $attr.Name $attr.Label 'F' '' 'None' '' }
                    else { Write-Node $branch $attr.Name $attr.Label 'T' "$($obj.Name).$($attr.Path)" $Direction $attr.DataType }
                }
            }
        }
    } finally { $writer.Dispose() }
    if ($Force -and [IO.File]::Exists($dst)) { [IO.File]::Replace($temp,$dst,[NullString]::Value) }
    else { [IO.File]::Move($temp,$dst) }
} finally { if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) } }
Write-Output "Записан $dst. Объектов: $($emitted.Count), строк: $($paths.Count)."
