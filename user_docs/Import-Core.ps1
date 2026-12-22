# Подготовка страниц и безопасное продолжение импорта. Windows PowerShell 5.1 / PowerShell 7.
. (Join-Path $PSScriptRoot 'Drawio.ps1')

function Get-DocumentHash {
    param([Parameter(Mandatory=$true)]$Value)
    if ($Value -is [string]) { $Value = [Text.Encoding]::UTF8.GetBytes($Value) }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash([byte[]]$Value)).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Read-ImportSettings {
    param([string]$Folder)
    try { $cfg = [IO.File]::ReadAllText((Join-Path $Folder 'settings.json')) | ConvertFrom-Json -ErrorAction Stop }
    catch { throw 'Проверьте settings.json. Сохраните настройки в формате JSON в UTF-8.' }
    $git = ([string]$cfg.gitLabProject).Trim().TrimEnd('/')
    if ($git -and ($git -notmatch '^https://[a-zA-Z0-9.\-]+(:[0-9]+)?/[a-zA-Z0-9._/\-]+/[a-zA-Z0-9._\-]+$' -or $git.Contains('/-/'))) {
        throw 'В gitLabProject нужен адрес проекта HTTPS без ветки, логина и пароля.'
    }
    if ($git.EndsWith('.git')) { $git = $git.Substring(0,$git.Length-4) }
    return [pscustomobject]@{
        GitLabProject=$git
        BaseUrl=([string]$cfg.baseUrl).Trim()
        ParentId=([string]$cfg.parentId).Trim()
        PreviewRoot=([string]$cfg.previewRoot).Trim()
    }
}

function Read-ImportFragment {
    param([string]$Value)
    $document = New-Object System.Xml.XmlDocument
    $document.XmlResolver = $null
    if ($Value -match '<!DOCTYPE') { throw 'Неожиданное объявление типа документа в XML.' }

    # Confluence может записать «·» как &middot;. Декодируем только отдельные
    # HTML-сущности за пределами CDATA. XML-сущности обработает сам парсер.
    $entity = '&(?!(?:amp|lt|gt|apos|quot);)[A-Za-z][A-Za-z0-9]{1,39};'
    if ([regex]::IsMatch($Value,$entity)) {
        $Value = [regex]::Replace($Value, '(?s)<!\[CDATA\[.*?\]\]>|<!--.*?-->|<\?.*?\?>|'+$entity, {
            param($part)
            if ($part.Value[0] -ne '&') { return $part.Value }
            $decoded = [Net.WebUtility]::HtmlDecode($part.Value)
            if ($decoded -ceq $part.Value) { throw "Неизвестная HTML-сущность $($part.Value) в разметке страницы." }
            return [Security.SecurityElement]::Escape($decoded)
        })
    }
    $document.LoadXml('<root xmlns:ac="urn:ac" xmlns:ri="urn:ri">'+$Value+'</root>')
    return ,$document
}

function Get-ImportStorageKey {
    param([string]$Value)
    # Только для оборванной записи. Сравниваем разметку и ссылки, игнорируя
    # идентификаторы макросов, порядок их параметров и оформление таблиц.
    $doc = Read-ImportFragment $Value
    foreach ($macro in $doc.GetElementsByTagName('ac:structured-macro')) {
        $macro.RemoveAttribute('ac:macro-id')
        $macro.RemoveAttribute('ac:local-id')
        $params = @($macro.ChildNodes | Where-Object { $_.get_Name() -ceq 'ac:parameter' } |
            Sort-Object { $_.GetAttribute('ac:name') })
        foreach ($param in $params) { [void]$macro.AppendChild($param) }
    }
    foreach ($node in $doc.SelectNodes('//*')) {
        if ($node.get_Name() -in @('table','tbody','tr','th','td')) {
            foreach ($attr in 'class','style','data-layout') { $node.RemoveAttribute($attr) }
        }
        if ($node.Attributes.Count -gt 1) {
            $attrs = @($node.Attributes | Sort-Object { $_.get_Name() })
            foreach ($attr in $attrs) { [void]$node.Attributes.Append($attr) }
        }
    }
    return Get-DocumentHash $doc.OuterXml
}

function Get-ImportBundle {
    param($Folder,$PreviewRoot,[bool]$Pilot,$GitLabProject)
    $m = [IO.File]::ReadAllText((Join-Path $Folder 'manifest.json')) | ConvertFrom-Json
    $sheets = @{}
    $titles = @{}
    $ids = @{}
    $links = New-Object 'System.Collections.Generic.List[string]'
    $pages = New-Object 'System.Collections.Generic.List[object]'
    $signature = New-Object Text.StringBuilder
    $sourceCount = 0
    $fileCount = 0
    $drawCount = 0
    if (!$GitLabProject) { $GitLabProject = 'https://gitlab.example.invalid/group/platform-installer' }
    foreach ($row in $m.pages) {
        $code = [string]$row.code
        if ($code -notmatch '^(root|[0-9]{2}(-[0-9]{2})?)$' -or $ids[$code] -or $titles[$row.title]) {
            throw "Неверное имя или повтор страницы $code."
        }
        if (($code -eq 'root' -and $row.parent) -or ($code -ne 'root' -and !$ids[$row.parent])) {
            throw "У страницы $code не найден родитель."
        }
        $ids[$code]=$true
        $titles[$row.title]=$true
        $source = [IO.File]::ReadAllText((Join-Path $Folder "pages/$code.xml"))
        if ((Get-DocumentHash $source) -ne $row.bodyHash) { throw "Изменено содержимое страницы $code." }
        $body = $source.Replace('{{gitLabProject}}',$GitLabProject)
        $document = Read-ImportFragment $body
        foreach ($link in $document.GetElementsByTagName('ri:page')) { $links.Add($link.GetAttribute('ri:content-title')) }
        $sourceCount += [regex]::Matches($body,[regex]::Escape($GitLabProject+'/-/blob/master/')).Count
        $drawNames = @([regex]::Matches($body,'<!--DRAWIO:([0-9]{2}/[0-9]{2}-[0-9]{2}[a-z]?\.drawio)-->') | ForEach-Object { $_.Groups[1].Value })
        if (($drawNames -join '|') -cne ($row.sheets -join '|')) { throw "Проверьте порядок схем на странице $code." }
        $files = New-Object 'System.Collections.Generic.List[object]'
        $assets = @($drawNames)
        if ($row.att) {
            if ($row.att -notin @('Summary-Page.patch','Disk-Stats.zip')) { throw "Неизвестный тип вложения на странице $code." }
            $assets += $row.att
        }
        foreach ($asset in $assets) {
            $name = [IO.Path]::GetFileName($asset)
            $data = [IO.File]::ReadAllBytes((Join-Path $Folder "files/$asset"))
            $digest = Get-DocumentHash $data
            if ($digest -ne $m.hashes.$asset) { throw "Изменилось вложение $asset." }
            $isDiagram = $asset.EndsWith('.drawio')
            $mime = 'application/octet-stream'
            if ($name.EndsWith('.zip')) { $mime = 'application/zip' }
            if ($isDiagram) {
                $mime = 'application/vnd.jgraph.mxfile'
                $mx = Read-ImportFragment ([Text.Encoding]::UTF8.GetString($data))
                if ($sheets[$name] -or $mx.GetElementsByTagName('mxGraphModel').Count -ne 1) { throw "Ошибка в схеме $asset." }
                $sheets[$name]=$true
            }
            $files.Add([pscustomobject]@{Name=$name;Mime=$mime;Bytes=$data;Hash=$digest;Diagram=$isDiagram;Path=$asset})
            if ($isDiagram -and $PreviewRoot -and (!$Pilot -or $code -eq '01-06')) {
                $other=Join-Path $PreviewRoot $asset
                $png=[IO.Path]::ChangeExtension($other,'.png')
                if (![IO.File]::Exists($other) -or ![IO.File]::Exists($png) -or (Get-DocumentHash ([IO.File]::ReadAllBytes($other))) -ne $digest) {
                    throw "В каталоге предпросмотра нет совпадающей схемы с изображением для $asset."
                }
                $image=[IO.File]::ReadAllBytes($png)
                if ($image.Length -lt 8 -or [BitConverter]::ToString($image,0,8) -ne '89-50-4E-47-0D-0A-1A-0A') { throw "Неверное изображение для $asset." }
                $files.Add([pscustomobject]@{Name=($name+'.png');Mime='image/png';Bytes=$image;Hash=(Get-DocumentHash $image);Diagram=$false;Path=$png})
            }
        }
        if ($Pilot -and $code -ne '01-06') { continue }
        $title=$row.title
        $parent=$row.parent
        if ($Pilot) {
            $title='Проба импорта Platform Installer · UML'
            if ($PreviewRoot) { $title+=' · с предпросмотром' }
            $parent=$null
            $body='<p><strong>Проверка двух редактируемых схем. Пробная страница не входит в основное дерево.</strong></p>'+
                [regex]::Replace($body,'<ac:link><ri:page[^>]*/><ac:plain-text-link-body><!\[CDATA\[(.*?)\]\]></ac:plain-text-link-body></ac:link>',{
                    param($match)
                    [Security.SecurityElement]::Escape($match.Groups[1].Value)
                })
        }
        [void]$signature.AppendLine("$code|$parent|$title|$(Get-DocumentHash $body)")
        foreach ($f in $files) { [void]$signature.AppendLine($f.Name+'|'+$f.Hash) }
        $drawCount += $drawNames.Count
        $fileCount += $files.Count
        $pages.Add([pscustomobject]@{Code=$code;Parent=$parent;Title=$title;Body=$body;Files=$files.ToArray();DrawCount=$drawNames.Count;Example=$row.att})
    }
    foreach ($target in $links) { if (!$titles[$target]) { throw "Ссылка на отсутствующую страницу $target." } }
    if ($ids.Count -ne 116 -or $sheets.Count -ne 100 -or $sourceCount -ne 1116 -or $links.Count -ne 898) {
        throw 'В комплекте не хватает страниц, схем или ссылок. Распакуйте исходный архив ещё раз.'
    }
    return [pscustomobject]@{Pages=$pages.ToArray();FileCount=$fileCount;DrawCount=$drawCount;Signature=(Get-DocumentHash $signature.ToString())}
}

function New-ImportDiagram {
    param([string]$Name,[string]$Revision,[switch]$Legacy)
    if ($Revision -notmatch '^[1-9][0-9]*$') { throw "Не удалось выяснить версию вложения $Name." }
    $macro='<ac:structured-macro ac:name="drawio" ac:schema-version="1" ac:macro-id="'+[guid]::NewGuid().ToString()+'">'
    $options=[ordered]@{diagramName=$Name;revision=$Revision;border='true';viewerToolbar='true';fitWindow='false'}
    if (!$Legacy) { $options['zoom']='1'; $options['simple']='0' }
    foreach ($key in $options.Keys) { $macro+='<ac:parameter ac:name="'+$key+'">'+$options[$key]+'</ac:parameter>' }
    return $macro+'</ac:structured-macro>'
}

function Save-ImportState {
    param($Journal,$State)
    $temp=$Journal+'.tmp'
    $json=$State | ConvertTo-Json -Depth 9 -Compress
    [IO.File]::WriteAllText($temp,$json,[Text.UTF8Encoding]::new($false))
    if ([IO.File]::Exists($Journal)) { [IO.File]::Replace($temp,$Journal,($Journal+'.bak')) }
    else { [IO.File]::Move($temp,$Journal) }
}


function Confirm-ImportedLocation {
    param($Row,$Page,$ExpectedParent,$Space,[string]$ExpectedId)
    if ($Row.type -ne 'page' -or ($Row.status -and $Row.status -ne 'current') -or
        !$Row.title -or $Row.space.key -cne $Space -or
        ($ExpectedId -and [string]$Row.id -cne $ExpectedId) -or
        (!$ExpectedId -and $Row.title -cne $Page.Title) -or
        ([string]$Row.id) -notmatch '^[1-9]\d*$' -or !$ExpectedParent -or
        !$Row.ancestors -or ([string]$Row.ancestors[-1].id) -ne ([string]$ExpectedParent)) {
        throw "Проверьте ID, пространство и родителя страницы $($Page.Code)."
    }
}

function Get-CurrentImportLinks {
    param([string]$Body,$Renamed)
    if (!$Renamed.Count) { return $Body }
    # У нативных ссылок Confluence в статье хранится заголовок. Подставляем
    # имя, прочитанное по ID. Подписи ссылок и примеры кода оставляем как есть.
    return [regex]::Replace($Body,'(?s)<!\[CDATA\[.*?\]\]>|(<ri:page\b[^>]*\bri:content-title=")([^"]+)"',{
        param($m)
        if (!$m.Groups[2].Success) { return $m.Value }
        $name=[Net.WebUtility]::HtmlDecode($m.Groups[2].Value)
        if (!$Renamed.ContainsKey($name)) { return $m.Value }
        return $m.Groups[1].Value+[Security.SecurityElement]::Escape($Renamed[$name])+'"'
    })
}

function Confirm-ImportedBody {
    param($Page,[string]$Value,$Versions)
    if (!$Value -or $Value.Contains('PI-IMPORT-') -or $Value.Contains('<!--DRAWIO:')) { throw "Незавершённая страница $($Page.Code)." }
    $doc=Read-ImportFragment $Value
    $macros=@($doc.GetElementsByTagName('ac:structured-macro') | Where-Object { $_.GetAttribute('ac:name') -eq 'drawio' })
    if ($macros.Count -ne $Page.DrawCount) { throw "Число макросов draw.io не совпало на странице $($Page.Code)." }
    $seen=@{}
    foreach ($macro in $macros) {
        $params=@{}
        foreach ($node in $macro.GetElementsByTagName('ac:parameter')) {
            $params[$node.GetAttribute('ac:name')]=[string]$node.InnerText
        }
        $file = [string]$params['diagramName']
        if (!$file -or $seen[$file] -or !$Versions[$file] -or $params['revision'] -ne ([string]$Versions[$file])) {
            throw "Имя схемы или номер версии не совпали на странице $($Page.Code)."
        }
        $seen[$file]=$true
    }
    foreach ($f in $Page.Files) {
        if ($f.Diagram -and !$seen[$f.Name]) { throw "Нет макроса для $($f.Name)." }
    }
    if ($Page.Example -and !$Value.Contains('ri:filename="'+$Page.Example+'"')) { throw "Нет ссылки на вложение $($Page.Example)." }
    foreach ($pattern in @('<ri:page\b','ac:name="code"','<table\b','/-/blob/master/')) {
        if ([regex]::Matches($Value,$pattern).Count -ne [regex]::Matches($Page.Body,$pattern).Count) {
            throw "После записи изменилось число ссылок или блоков на странице $($Page.Code)."
        }
    }
}

function Select-ImportPages {
    param($Pages,[string]$Mode,[string]$Code)
    if ($Mode -notin @('page','section')) {
        if ($Code) { throw 'Код страницы можно указать только в режимах page и section.' }
        return $Pages
    }
    $byCode=@{}
    foreach ($item in $Pages) { $byCode[$item.Code]=$item }
    $selected=$byCode[$Code]
    if (!$selected) { throw 'Такого кода нет в оглавлении. Проверьте код страницы или раздела.' }
    if ($Mode -eq 'section' -and $selected.Parent -ne 'root') {
        throw 'Для переноса раздела укажите его двузначный код, например 01.'
    }
    # В оглавлении каждый родитель идёт раньше дочерних страниц.
    $include=@{}
    $item=$selected
    while ($item) {
        $include[$item.Code]=$true
        if (!$item.Parent) { break }
        $item=$byCode[$item.Parent]
    }
    foreach ($item in $Pages) {
        if ($include[$item.Code] -or ($Mode -eq 'section' -and $item.Parent -eq $selected.Code)) {
            $item
        }
    }
}

function Get-ImportPageStatus {
    param($Page,$State,$ParentId,$Space,$Client,$Request,$Expand,$Renamed,[switch]$Verify)
    $code=$Page.Code
    $rec=$State.pages[$code]
    if ($rec.update) { throw "Обновление схемы $code было прервано. Для продолжения выберите пункт 10." }
    if ($rec) {
        # Никогда не заменяем недоступный ID страницей с тем же названием.
        if ($rec.id -notmatch '^[1-9][0-9]*$') { throw "Не удалось прочитать ID страницы $code из журнала." }
        $row=& $Request $Client 'GET' ('content/'+$rec.id+'?expand='+$Expand) $null
        if (!$row) { return @{Phase='missing'} }
    } else {
        $path='content?spaceKey='+[uri]::EscapeDataString($Space)+'&title='+[uri]::EscapeDataString($Page.Title)+'&type=page&status=current&expand='+$Expand+'&limit=2'
        $list=& $Request $Client 'GET' $path $null
        if ($null -eq $list.results) { throw 'Сервер не вернул список страниц.' }
        if ($list.results.Count -eq 0) { return @{Phase='new'} }
        if ($list.results.Count -ne 1) { return @{Phase='blocked'} }
        $row=$list.results[0]
    }
    $body=[string]$row.body.storage.value
    $marker='PI-IMPORT-'+$State.nonce+'-'+$code
    $ownEmpty=($row.version.number -eq 1 -and $body.Contains($marker))
    if (!$rec -and !$ownEmpty) { return @{Phase='blocked'} }
    $ancestor=$ParentId
    if ($Page.Parent) { $ancestor=$State.pages[$Page.Parent].id }
    Confirm-ImportedLocation $row $Page $ancestor $Space $rec.id
    if ($row.title -cne $Page.Title) {
        $Renamed[$Page.Title]=[string]$row.title
        $Page.Title=[string]$row.title
    }
    if (!$rec) {
        $rec=@{id=[string]$row.id;phase='empty'}
        $State.pages[$code]=$rec
    }
    if ($rec.phase -eq 'done') {
        if (!$row.version.number -or [int]$row.version.number -lt [int]$rec.version) { throw "Проверьте версию страницы $code." }
        $bodyHash=Get-DocumentHash $body
        $matchesJournal=($bodyHash -eq $rec.hash)
        if (!$matchesJournal -and $Renamed.Count) {
            # Confluence может сам исправить ссылки после переименования.
            # Подтверждаем, что кроме этих заголовков ничего не изменилось.
            $originalNames=@{}
            foreach ($oldName in $Renamed.Keys) { $originalNames[$Renamed[$oldName]]=$oldName }
            $matchesJournal=((Get-DocumentHash (Get-CurrentImportLinks $body $originalNames)) -eq $rec.hash)
        }
        if (!$matchesJournal) {
            # Изменённое оглавление можно использовать как родителя. Не переписываем
            # его текст и не принимаем правку за проверенное содержимое при verify.
            if (!$Verify -and ($code -eq 'root' -or $Page.Parent -eq 'root')) {
                return @{Phase='done';ParentOnly=$true}
            }
            throw "Страница изменена после переноса. Автоматическая замена отключена. $($Page.Title)"
        }
        return @{Phase='done';Version=$row.version.number;Hash=$bodyHash}
    }
    if ($ownEmpty) { return @{Phase='empty'} }
    if ($rec.phase -ne 'sending' -or $row.version.number -ne 2 -or $rec.sent -notmatch '^[0-9a-f]{64}$') {
        throw "Не удалось однозначно определить результат записи $code. Текущая версия не перезаписана."
    }
    # Сервер уже принял PUT. Оставляем журнал без изменений до сверки страницы и вложений.
    return @{Phase='recover';Hash=(Get-DocumentHash $body)}
}

function New-ImportPage {
    param($Page,$State,$ParentId,$Space,$Client,$Request,$Journal,$Logger)
    $code=$Page.Code
    $ancestor=$ParentId
    if ($Page.Parent) { $ancestor=$State.pages[$Page.Parent].id }
    if ($ancestor -notmatch '^[1-9][0-9]*$') { throw "Не определён родитель $code." }
    $placeholder='<p>Подготовка документации. PI-IMPORT-'+$State.nonce+'-'+$code+'</p>'
    $create=@{type='page';title=$Page.Title;space=@{key=$Space};ancestors=@(@{id=[string]$ancestor})
        body=@{storage=@{representation='storage';value=$placeholder}}}
    $result=& $Request $Client 'POST' 'content' $create
    if ($result.id -notmatch '^[1-9][0-9]*$') { throw "Не получен ID созданной страницы $code." }
    $State.pages[$code]=@{id=[string]$result.id;phase='empty'}
    Save-ImportState $Journal $State
    & $Logger "Создана страница $code · ID $($result.id)"
}

function Invoke-DocumentationImport {
    param(
        [ValidateSet('plan','check','pilot','publish','verify','page','section','step','links')][string]$Mode,
        [string]$Folder, [string]$WorkDir, [string]$Server, [string]$ParentId, [string]$PreviewRoot,
        $Client, [scriptblock]$Request, [scriptblock]$ConfirmAction, [scriptblock]$Logger,
        [Alias('PageCode','SectionCode')][string]$Code, [switch]$OfferTargets
    )
    $ErrorActionPreference='Stop'
    $repair=($Mode -eq 'links')
    $pilot=($Mode -eq 'pilot' -or ($repair -and $Code -eq 'pilot'))
    $step=($Mode -eq 'step')
    $selective=($Mode -in @('page','section'))
    $writeMode=($pilot -or $step -or $selective -or $Mode -eq 'publish')
    $settings=Read-ImportSettings $Folder
    # Сначала проверяем весь комплект. Обновление схем использует журнал исходного переноса.
    $bundle=Get-ImportBundle $Folder $PreviewRoot $pilot $settings.GitLabProject
    if ($repair) {
        if (!$Code) { throw 'Укажите код статьи, pilot или ALL для всех опубликованных статей.' }
        $pages=@($bundle.Pages | Where-Object { $_.DrawCount -gt 0 -and ($pilot -or $Code -eq 'ALL' -or $_.Code -eq $Code) })
        if (!$pages.Count) { throw 'Такой статьи со схемами нет в комплекте.' }
    } else {
        $pages=@(Select-ImportPages $bundle.Pages $Mode $Code)
    }
    $openCode=$pages[0].Code
    if ($repair) {
        & $Logger 'Проверяю схемы и страницы, на которые ведут переходы.'
    } elseif ($selective) {
        $openCode=$Code
        $drawCount=0
        $fileCount=0
        foreach ($item in $pages) { $drawCount+=$item.DrawCount; $fileCount+=$item.Files.Count }
        & $Logger ("Вместе с родительскими страницами — {0} стр., схем — {1}, вложений — {2}." -f $pages.Count,$drawCount,$fileCount)
    } else {
        & $Logger ("Страниц — {0}, схем — {1}, вложений — {2}." -f $pages.Count,$bundle.DrawCount,$bundle.FileCount)
        if (!$pilot) { & $Logger 'Внутренних ссылок — 898, ссылок на GitLab — 1116.' }
    }
    if ($Mode -eq 'plan') { & $Logger 'Комплект проверен. Сетевых запросов не было.'; return }
    $systemInfo=& $Request $Client 'GET' 'settings/systemInfo' $null
    if ($systemInfo.cloudId -or $systemInfo.deploymentType -match 'cloud') { throw 'Обнаружен Confluence Cloud. Перенос остановлен.' }
    $parentPage=& $Request $Client 'GET' ("content/"+$ParentId+'?expand=space,version') $null
    if ($parentPage.type -ne 'page' -or $parentPage.id -ne $ParentId -or !$parentPage.space.key -or
        ($parentPage.status -and $parentPage.status -ne 'current')) { throw 'Родитель не найден или недоступен.' }
    if ($parentPage._links.base -match '\.atlassian\.net\b') { throw 'Найден адрес Confluence Cloud. Перенос остановлен.' }
    $space=[string]$parentPage.space.key
    $version=([string]$systemInfo.version)
    if (!$version) { $version='версия не сообщена, уточните тип установки до публикации' }
    & $Logger ("Confluence {0} · {1} · {2} (ID {3})" -f $version,$space,$parentPage.title,$ParentId)
    $scope='main'
    if ($pilot) { $scope='pilot'; if ($PreviewRoot) { $scope='pilot-preview' } }
    $target=(Get-DocumentHash "$Server|$space|$ParentId|$scope").Substring(0,20)
    $journal=Join-Path $WorkDir "state-$target.json"
    $state=@{target=$target;signature=$bundle.Signature;nonce=[guid]::NewGuid().ToString('N');pages=@{}}
    if ([IO.File]::Exists($journal)) {
        $saved=[IO.File]::ReadAllText($journal)|ConvertFrom-Json
        if ($saved.target -ne $target -or $saved.signature -ne $bundle.Signature -or !$saved.nonce) {
            throw 'Изменился комплект или параметры переноса. Сверьте настройки и сохранённый журнал.'
        }
        $state.nonce=$saved.nonce
        foreach ($entry in $saved.pages.PSObject.Properties) {
            $rec=$entry.Value
            $record=@{id=[string]$rec.id;phase=$rec.phase;version=$rec.version;hash=$rec.hash;sent=$rec.sent}
            if ($rec.linked) {
                $record.linked=@{}
                foreach ($prop in $rec.linked.PSObject.Properties) { $record.linked[$prop.Name]=[string]$prop.Value }
            }
            if ($rec.update) { $record.update=$rec.update }
            $state.pages[$entry.Name]=$record
        }
    }
    $expand='space,ancestors,version,body.storage'
    $pageMap=$state.pages
    $context=@{State=$state; ParentId=$ParentId; Space=$space; Client=$Client; Request=$Request}
    $renamed=@{}
    $lookup=@{Expand=$expand; Renamed=$renamed; Verify=($Mode -eq 'verify')}
    $statuses=@{}
    if ($repair) {
        $parentTitles=@{}
        foreach ($item in $bundle.Pages) {
            if (($item.Code -eq 'root' -or $item.Parent -eq 'root') -and $pageMap[$item.Code].id) {
                $parentTitles[$pageMap[$item.Code].id]=$item.Title
            }
        }
        $repairArgs=@{Pages=$pages;Server=$Server;Journal=$journal;Logger=$Logger;ConfirmAction=$ConfirmAction;Existing=@{};Renamed=$renamed;ParentTitles=$parentTitles}
        # Подготовка новых статей необязательна. Сбой на этом этапе чтения
        # не мешает уменьшить существующие схемы по их собственным ID.
        try {
            if (!$pilot) {
                $targets=Find-ImportDiagramTargets -Pages $pages -Catalog $bundle.Pages -State $state -Space $space -Client $Client -Request $Request -Logger $Logger
                $repairArgs.Existing=$targets.Existing
                if ($OfferTargets -and $targets.Publish.Count) {
                    if ($pageMap.root.phase -ne 'done') { throw 'В журнале нет подтверждённого корня документации.' }
                    $pages=@($bundle.Pages | Where-Object { $targets.Publish[$_.Code] })
                    foreach ($item in $pages) {
                        $status=Get-ImportPageStatus @context @lookup -Page $item
                        if ($status.Phase -in @('missing','blocked')) { throw "Не удалось подтвердить страницу $($item.Code)." }
                        if ($status.Phase -eq 'done') {
                            & $Logger ("Родитель — {0} (ID {1}). Страница останется без изменений." -f $item.Title,$pageMap[$item.Code].id)
                            continue
                        }
                        $statuses[$item.Code]=$status
                    }
                }
            }
        } catch {
            & $Logger ("[TARGETS_SKIPPED] Создание статей пропущено. {0} Продолжаю проверку схем." -f $_.Exception.Message)
            $statuses.Clear()
        }
        if (!$statuses.Count) {
            Update-ImportDiagrams @context @repairArgs
            return
        }
        $pages=@($pages | Where-Object { $statuses.ContainsKey($_.Code) })
        $selective=$true
        $writeMode=$true
        & $Logger 'Для прямых переходов нужны следующие страницы. Готовые страницы останутся без изменений.'
    }
    if (!$step) {
        $newCount=0
        $doneCount=0
        $toWrite=0
        $blocked=@()
        $missing=@()
        foreach ($page in $pages) {
            if (!$repair) { $statuses[$page.Code]=Get-ImportPageStatus @context @lookup -Page $page }
            $status=$statuses[$page.Code]
            if ($status.ParentOnly) { & $Logger "Оглавление «$($page.Title)» изменено. Сохраняю текущий текст." }
            switch ($status.Phase) {
                'new' {
                    $newCount++
                    if ($Mode -eq 'verify') { $missing+=$page.Title }
                }
                'done' { $doneCount++ }
                'blocked' { $blocked+=$page.Title }
                'missing' { $missing+=$page.Title }
            }
            if ($status.Phase -in @('new','empty')) { $toWrite++ }
            if ($selective) {
                $action=switch ($status.Phase) {
                    'new'     { 'Создать' }
                    'empty'   { 'Продолжить' }
                    'recover' { 'Сверить запись' }
                    'done'    { 'Уже перенесена' }
                    default   { 'Проверить вручную' }
                }
                & $Logger ("{0} — {1}" -f $action,$page.Title)
            }
        }
        if ($blocked.Count) { throw ('В пространстве заняты названия. Запись отменена. '+(($blocked|Select-Object -First 8) -join ' / ')) }
        if ($missing.Count) { throw ('Не найдены ожидаемые страницы. '+(($missing|Select-Object -First 8) -join ' / ')) }
        & $Logger ("Новых страниц — {0}, незавершённых — {1}, готовых — {2}." -f $newCount,($pages.Count-$newCount-$doneCount),$doneCount)
        if ($Mode -eq 'check') { & $Logger 'Родитель и названия проверены без записи. Права записи и макросы проверяются в пробном режиме.'; return }
        if ($writeMode -and $toWrite) {
            & $Logger "Назначение — $Server · $space · $($parentPage.title)"
            if ($PreviewRoot) { & $Logger 'Будут загружены и изображения предпросмотра.' }
            else { & $Logger 'Будут загружены редактируемые схемы без отдельных изображений.' }
            if ($repair) {
                if (!(& $ConfirmAction 'targets')) {
                    & $Logger 'Пропускаю публикацию статей. Использую только доступные переходы.'
                    Update-ImportDiagrams @context @repairArgs
                    return
                }
            } elseif (!(& $ConfirmAction $Mode)) { & $Logger 'Отменено до записи.'; return }
            Save-ImportState $journal $state
            foreach ($page in $pages) {
                if ($statuses[$page.Code].Phase -eq 'new') {
                    New-ImportPage @context -Page $page -Journal $journal -Logger $Logger
                }
            }
        }
    }

    $uploaded=0
    $checkedFiles=0
    $completed=0
    foreach ($page in $pages) {
        $code=$page.Code
        if ($step) {
            # В пошаговом режиме проверяем и создаём только текущую страницу.
            $status=Get-ImportPageStatus @context @lookup -Page $page
            if ($status.Phase -eq 'blocked') { throw "Название занято. Запись отменена. $($page.Title)" }
            if ($status.Phase -eq 'missing') { throw "Не найдена ранее созданная страница $($page.Title)." }
            if ($status.Phase -eq 'done') {
                $completed++
                continue
            }
            if ($status.Phase -in @('new','empty')) {
                & $Logger ("Шаг {0} из {1}. Схем — {2}, вложений — {3}." -f ($completed+1),$pages.Count,$page.DrawCount,$page.Files.Count)
                if (!(& $ConfirmAction $Mode $page)) {
                    & $Logger "Остановлено перед страницей $code. Для продолжения выберите пункт 9."
                    return
                }
                # Сохраняем идентификатор сеанса до первого POST на случай потери ответа.
                Save-ImportState $journal $state
                if ($status.Phase -eq 'new') {
                    New-ImportPage @context -Page $page -Journal $journal -Logger $Logger
                }
            }
        } else {
            $status=$statuses[$code]
            if ($status.ParentOnly) { $completed++; continue }
        }
        $rec=$pageMap[$code]
        if (!$rec -or $rec.id -notmatch '^[1-9][0-9]*$') { throw "Нет журнала для страницы $code." }
        $ancestor=$ParentId
        if ($page.Parent) { $ancestor=$pageMap[$page.Parent].id }
        $recover=($status.Phase -eq 'recover')
        if ($recover) { & $Logger "Страница $code уже записана. Проверяю её и вложения без повторной отправки." }
        $canWrite=($writeMode -and $status.Phase -in @('new','empty'))
        $prefix='content/'+$rec.id
        if ($canWrite) {
            $current=& $Request $Client 'GET' ($prefix+'?expand='+$expand) $null
            Confirm-ImportedLocation $current $page $ancestor $space $rec.id
            if ($current.version.number -ne 1 -or !([string]$current.body.storage.value).Contains('PI-IMPORT-'+$state.nonce+'-'+$code)) {
                throw "Страница $code изменена до загрузки вложений. Запись остановлена."
            }
        }
        $versions=@{}
        $value=Get-CurrentImportLinks $page.Body $renamed
        if ($page.Files.Count) {
            $attPath=$prefix+'/child/attachment'
            $attList=$attPath+'?expand=version&limit=100'
            $attached=& $Request $Client 'GET' $attList $null
            foreach ($file in $page.Files) {
                if ($null -eq $attached.results -or $attached._links.next) {throw "Сервер не вернул полный список вложений $code."}
                $items=@($attached.results|Where-Object { $_.title -ceq $file.Name })
                if (!$items.Count -and $canWrite) {
                    $payload=$file
                    if ($file.Diagram) {
                        $payload=New-LinkedDiagram $file $page $pageMap $Server
                        if ($payload.Missing) { & $Logger "Для $($file.Name) пока нет страниц $($payload.Missing). После их переноса выберите пункт 10." }
                        if (!$rec.linked) { $rec.linked=@{} }
                        $rec.linked[$file.Name]=$payload.Hash
                        Save-ImportState $journal $state
                    }
                    $null=& $Request $Client 'UPLOAD' $attPath $payload
                    $uploaded++
                    $attached=& $Request $Client 'GET' $attList $null
                    $items=@($attached.results|Where-Object { $_.title -ceq $file.Name })
                }
                if ($items.Count -ne 1 -or $items[0].version.number -notmatch '^[1-9][0-9]*$' -or !$items[0]._links.download) {
                    throw "Не получена версия вложения $code / $($file.Name)."
                }
                $item=$items[0]
                $downloaded=& $Request $Client 'DOWNLOAD' $rec.id $item._links.download
                $expected=Get-ImportFileHash $rec $file
                if ($downloaded -isnot [byte[]] -or (Get-DocumentHash $downloaded) -ne $expected) {
                    throw "Вложение отличается от исходного. Перезапись запрещена. $code / $($file.Name)"
                }
                $checkedFiles++
                if ($file.Diagram) {
                    $revision=[string]$item.version.number
                    $versions[$file.Name]=$revision
                    # В старом журнале вложение могло сохраниться до обновления макроса.
                    if ($canWrite -and !$rec.linked) { $rec.linked=@{}; $rec.linked[$file.Name]=$expected }
                    $legacy=($recover -and !$rec.linked)
                    $value=$value.Replace(('<!--DRAWIO:'+$file.Path+'-->'),(New-ImportDiagram $file.Name $revision -Legacy:$legacy))
                }
            }
        }
        if ($canWrite) {
            Confirm-ImportedBody $page $value $versions
            $rec.sent=Get-DocumentHash $value
            $rec.phase='sending'
            Save-ImportState $journal $state
            $update=@{id=$rec.id;type='page';title=$current.title;version=@{number=2;minorEdit=$true}
                body=@{storage=@{representation='storage';value=$value}}}
            $null=& $Request $Client 'PUT' $prefix $update
        }
        $actual=& $Request $Client 'GET' ($prefix+'?expand='+$expand) $null
        Confirm-ImportedLocation $actual $page $ancestor $space $rec.id
        $wanted=if ($canWrite -or $recover) { 2 } elseif ($status.Version) { $status.Version } else { $rec.version }
        if ($actual.version.number -ne $wanted) { throw "При переносе изменилась версия страницы $code." }
        $actualBody=[string]$actual.body.storage.value
        Confirm-ImportedBody $page $actualBody $versions
        $hash=Get-DocumentHash $actualBody
        if ($recover) {
            # До уменьшения геометрии в отправленном макросе оставалось zoom=0.6.
            if ($actualBody.Contains('ac:name="zoom">0.6</ac:parameter>')) {
                $value=$value.Replace('ac:name="zoom">1</ac:parameter>','ac:name="zoom">0.6</ac:parameter>')
            }
            if ($actual.id -ne $rec.id -or $hash -ne $status.Hash -or
                ($hash -ne $rec.sent -and (Get-ImportStorageKey $actualBody) -ne (Get-ImportStorageKey $value))) {
                throw "Содержимое страницы $code отличается от отправленного. Страница и журнал не перезаписаны."
            }
            if (!$writeMode) { & $Logger "Журнал для страницы $code не изменён. Чтобы завершить перенос, повторите режим 4." }
        }
        if ($canWrite -or ($recover -and $writeMode)) {
            $rec.phase='done'
            $rec.version=$actual.version.number
            $rec.hash=$hash
            Save-ImportState $journal $state
        } elseif (!$recover -and ($rec.phase -ne 'done' -or $status.Hash -ne $hash)) { throw "Страница $code изменилась или не перенесена полностью." }
        $completed++
        if ($step) {
            & $Logger ("Готово — {0}. Открыть — {1}/pages/viewpage.action?pageId={2}" -f $page.Title,$Server,$rec.id)
        } elseif ($completed % 10 -eq 0 -or $completed -eq $pages.Count) {
            & $Logger "Проверено страниц $completed из $($pages.Count)."
        }
    }
    & $Logger "Загружено новых вложений — $uploaded, сверено по содержимому — $checkedFiles."
    if ($repair) {
        Update-ImportDiagrams @context @repairArgs
        return
    }
    if ($step) { & $Logger 'Все страницы перенесены. Для полной проверки страниц и вложений выберите пункт 5.' }
    & $Logger ('Открыть — '+$Server+'/pages/viewpage.action?pageId='+$pageMap[$openCode].id)
    if ($pilot) { & $Logger 'Проверьте отображение обеих схем и возможность правки отдельных блоков. Выйдите без сохранения.' }
}
