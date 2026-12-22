# Локальная проверка импортёра. Все операции API выполняются над данными в памяти.
function Invoke-ImportTests {
    param([Parameter(Mandatory = $true)][string]$Folder)

    function Assert-ImportTest($Condition, [string]$Detail) {
        if (-not $Condition) { throw "Ошибка локальной проверки. $Detail" }
    }
    function ConvertTo-TestStorage([string]$Text) {
        # Confluence может вернуть именованные сущности. Текст примеров внутри CDATA остаётся исходным.
        return [regex]::Replace($Text, '(?s)<!\[CDATA\[.*?\]\]>|[·«»→—]', {
            param($part)
            $s = $part.Value
            if ($s.Length -ne 1) { return $s }
            return $s.Replace('·', '&middot;').Replace('«', '&laquo;').Replace('»', '&raquo;').Replace('→', '&rarr;').Replace('—', '&mdash;')
        })
    }
    function Assert-TestImportFragment {
        $raw = '· «пример» → — &middot; &amp;middot; &#183; <tag>'
        $xml = '<p title="&laquo;А&raquo;">&middot; &laquo;Б&raquo; &rarr; &mdash; &amp;middot; &#183; &#xB7;</p>' +
               '<ac:plain-text-body><![CDATA[' + $raw + ']]></ac:plain-text-body>'
        $doc = Read-ImportFragment $xml
        $node = $doc.GetElementsByTagName('p').Item(0)
        Assert-ImportTest ($node.GetAttribute('title') -ceq '«А»' -and
            $node.InnerText -ceq '· «Б» → — &middot; · ·') 'Неверное или двойное преобразование сущностей.'
        $literal = $doc.GetElementsByTagName('ac:plain-text-body').Item(0)
        Assert-ImportTest ($literal.InnerText -ceq $raw -and $literal.FirstChild.NodeType -eq 'CDATA') 'Изменён пример внутри CDATA.'
        $rejected = $false
        try { $null = Read-ImportFragment '<!DOCTYPE x [<!ENTITY test "literal">]><x>&test;</x>' }
        catch { $rejected = $true }
        Assert-ImportTest $rejected 'Объявление DTD должно отклоняться.'
    }
    function Get-TestPilotRecord([string]$Directory) {
        $journals = @(Get-ChildItem -LiteralPath $Directory -Filter 'state-*.json' -File -ErrorAction Stop)
        Assert-ImportTest ($journals.Count -eq 1) 'Ожидался один журнал пилота.'
        $saved = Get-Content -LiteralPath $journals[0].FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        return $saved.pages.'01-06'
    }
    function Start-TestInterruptedPilot($Arguments, $Api) {
        $Api.Interrupt = 'PUT'
        $Api.Interrupted = $false
        $Api.EncodeStorage = $true
        $stopped = $false
        try { $null = Invoke-DocumentationImport @Arguments -Mode pilot -Client $Api }
        catch {
            if (-not $Api.Interrupted) { throw }
            $stopped = $true
        }
        Assert-ImportTest ($stopped -and $Api.Writes -eq 4 -and $Api.Titles.Count -eq 1 -and $Api.Files.Count -eq 2) 'Ожидался обрыв после записи страницы с двумя схемами.'
        $page = @($Api.Titles.Values)[0]
        $record = Get-TestPilotRecord $Arguments.WorkDir
        Assert-ImportTest ($record.phase -eq 'sending' -and $record.id -eq $page.id -and
            $page.version.number -eq 2) 'После обрыва не сохранён журнал sending.'
        foreach ($entity in '&middot;', '&laquo;', '&raquo;', '&mdash;') {
            Assert-ImportTest ($page.body.storage.value.Contains($entity)) "Не воспроизведено кодирование $entity"
        }
        return $page
    }
    function New-TestConfluence {
        $root = [pscustomobject]@{
            id = '42'; type = 'page'; title = 'Песочница'; status = 'current'
            space = @{key = 'DOC'}; ancestors = @(); version = @{number = 1}
            body = @{storage = @{representation = 'storage'; value = ''}}
            _links = @{base = 'https://test.invalid/confluence'; webui = '/pages/viewpage.action?pageId=42'}
        }
        return @{
            Pages = @{'42' = $root}; Titles = @{}; Files = @{}; Serial = 100
            Calls = 0; Writes = 0; EncodeStorage = $false; Interrupt = ''; Interrupted = $false
        }
    }
    function Add-TestConfluencePage($Database, $Title, $Parent, $Value) {
        Assert-ImportTest (-not $Database.Titles.ContainsKey($Title)) "Повтор заголовка $Title"
        $Database.Serial++
        $key = [string]$Database.Serial
        $ancestors = @($Parent.ancestors) + @(@{id = $Parent.id; title = $Parent.title; type = 'page'; status = 'current'})
        $page = [pscustomobject]@{
            id = $key; title = $Title; type = 'page'; status = 'current'
            space = @{key = 'DOC'}; ancestors = $ancestors; version = @{number = 1}
            body = @{storage = @{representation = 'storage'; value = $Value}}
            _links = @{base = 'https://test.invalid/confluence'; webui = "/pages/viewpage.action?pageId=$key"}
        }
        $Database.Pages[$key] = $page
        $Database.Titles[$Title] = $page
        return $page
    }
    function Register-TestChange($Database, $Operation) {
        $Database.Writes++
        if ($Database.Interrupt -eq $Operation) {
            $Database.Interrupt = ''
            $Database.Interrupted = $true
            throw "Имитация потери ответа после $Operation"
        }
    }
    $fakeRequest = {
        param($client, $method, $path, $payload)
        $client.Calls++
        if ($method -eq 'DOWNLOAD') {
            $prefix = "/download/attachments/$path/"
            Assert-ImportTest ($payload.StartsWith($prefix)) 'Неверная страница при чтении вложения.'
            $name = [uri]::UnescapeDataString($payload.Substring($prefix.Length))
            $item = $client.Files["$path/$name"]
            Assert-ImportTest ($null -ne $item) "Не найдено вложение $name"
            return ,$item.Bytes
        }
        $route = ($path -split '\?', 2)[0].TrimEnd('/')
        if ($method -eq 'GET' -and $route -eq 'settings/systemInfo') {
            return [pscustomobject]@{version = '9.2'; buildNumber = '9999'; deploymentType = 'Data Center'; cloudId = $null}
        }
        if ($method -eq 'GET' -and $route -eq 'content') {
            Assert-ImportTest ($path -match '[?&]spaceKey=DOC(&|$)') 'Проверка заголовка в другом пространстве.'
            Assert-ImportTest ($path -match '[?&]title=([^&]+)') 'В поиске нет заголовка.'
            $title = [uri]::UnescapeDataString($Matches[1].Replace('+', ' '))
            $results = @()
            if ($client.Titles.ContainsKey($title)) { $results = @($client.Titles[$title]) }
            return [pscustomobject]@{results = $results; size = $results.Count; limit = 2; start = 0; _links = @{next = $null}}
        }
        if ($method -eq 'POST' -and $route -eq 'content') {
            $ancestorId = [string](@($payload.ancestors)[-1].id)
            Assert-ImportTest ($client.Pages.ContainsKey($ancestorId)) "Неизвестный родитель $ancestorId"
            Assert-ImportTest ($payload.type -eq 'page' -and $payload.space.key -eq 'DOC' -and
                $payload.body.storage.representation -eq 'storage') 'Некорректный запрос создания страницы.'
            $created = Add-TestConfluencePage $client $payload.title $client.Pages[$ancestorId] $payload.body.storage.value
            Register-TestChange $client 'POST'
            return $created
        }
        if ($method -eq 'UPLOAD' -and $route -match '^content/(\d+)/child/attachment/(\d+)/data$') {
            $item=$client.Files["$($Matches[1])/$($payload.Name)"]
            Assert-ImportTest ($item -and $item.Meta.id -eq $Matches[2]) 'Неверный ID обновляемой схемы.'
            $item.Bytes=$payload.Bytes
            $item.Meta.version.number++
            Register-TestChange $client 'UPDATE'
            return $item.Meta
        }
        if ($route -notmatch '^content/(\d+)(/child/attachment)?$') { throw "Неизвестный адрес $route" }
        $key = [string]$Matches[1]
        $page = $client.Pages[$key]
        Assert-ImportTest ($null -ne $page) "Нет страницы $key"
        if ($route -eq "content/$key") {
            if ($method -eq 'GET') { return $page }
            Assert-ImportTest ($method -eq 'PUT' -and $key -ne '42') 'Изменение родительской страницы.'
            Assert-ImportTest ($payload.version.number -eq ($page.version.number + 1) -and
                $payload.title -ceq $page.title -and $payload.type -eq 'page' -and
                $payload.body.storage.representation -eq 'storage') "Неверная версия или заголовок $key"
            $page.body.storage.value = $payload.body.storage.value
            if ($client.EncodeStorage) { $page.body.storage.value = ConvertTo-TestStorage $page.body.storage.value }
            $page.version.number++
            Register-TestChange $client 'PUT'
            return $page
        }
        if ($method -eq 'GET') {
            $results = @(foreach ($file in $client.Files.Values) {
                if ($file.PageId -eq $key) { $file.Meta }
            })
            return [pscustomobject]@{results = $results; size = $results.Count; limit = 100; start = 0; _links = @{next = $null}}
        }
        Assert-ImportTest ($method -eq 'UPLOAD' -and $key -ne '42') 'Неверный запрос загрузки вложения.'
        $name = $payload.Name
        Assert-ImportTest ($name -and $payload.Bytes.Length -gt 0 -and
            -not $client.Files.ContainsKey("$key/$name")) "Повторное или пустое вложение $name"
        if ($name -like '*.drawio') {
            Assert-ImportTest ($payload.Mime -eq 'application/vnd.jgraph.mxfile') "Неверный MIME для $name"
        }
        $client.Serial++
        $meta = [pscustomobject]@{
            id = [string]$client.Serial; title = $name; type = 'attachment'; status = 'current'
            version = @{number = 1}; extensions = @{fileSize = $payload.Bytes.Length; mediaType = $payload.Mime}
            _links = @{base = 'https://test.invalid/confluence'; download = "/download/attachments/$key/$name"}
        }
        $client.Files["$key/$name"] = @{PageId = $key; Meta = $meta; Bytes = $payload.Bytes}
        Register-TestChange $client 'UPLOAD'
        return [pscustomobject]@{results = @($meta); size = 1}
    }

    $specs = @((Get-Content -LiteralPath (Join-Path $Folder 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json).pages)
    Assert-ImportTest ($specs.Count -eq 116) 'В комплекте ожидается 116 страниц.'
    $parentDir = (Resolve-Path -LiteralPath $env:TEMP -ErrorAction Stop).ProviderPath
    $leaf = 'pi-check-' + [guid]::NewGuid().ToString('N')
    $temp = Join-Path $parentDir $leaf
    $null = New-Item -ItemType Directory -Path $temp -ErrorAction Stop
    try {
        $params = @{
            Folder = $Folder; WorkDir = $temp; Server = 'https://test.invalid/confluence'
            ParentId = '42'; PreviewRoot = ''; Request = $fakeRequest
            ConfirmAction = {param($op) $true}; Logger = {param($text)}
        }
        $mock = New-TestConfluence
        $null = Invoke-DocumentationImport @params -Mode plan -Client $mock
        Assert-ImportTest ($mock.Calls -eq 0) 'Режим plan обратился к API.'
        $null = Invoke-DocumentationImport @params -Mode check -Client $mock
        Assert-ImportTest ($mock.Calls -gt 0 -and $mock.Writes -eq 0) 'Режим check должен только читать данные.'
        Assert-TestImportFragment
        $pilot = Start-TestInterruptedPilot $params $mock
        $beforePilot = $mock.Writes
        $null = Invoke-DocumentationImport @params -Mode pilot -Client $mock
        $record = Get-TestPilotRecord $params.WorkDir
        Assert-ImportTest ($record.phase -eq 'done' -and $record.id -eq $pilot.id -and
            $record.version -eq 2 -and $mock.Writes -eq $beforePilot) 'Неверное восстановление журнала пилота.'
        $null = Invoke-DocumentationImport @params -Mode pilot -Client $mock
        Assert-ImportTest ($mock.Writes -eq $beforePilot -and $mock.Titles.Count -eq 1 -and
            $mock.Files.Count -eq 2 -and $mock.Files.ContainsKey("$($pilot.id)/01-06a.drawio") -and
            $mock.Files.ContainsKey("$($pilot.id)/01-06b.drawio")) 'При продолжении появились дубликаты или пропали схемы.'
        Assert-ImportTest ($pilot.title -notin $specs.title -and $pilot.ancestors[-1].id -eq '42' -and
            ([regex]::Matches($pilot.body.storage.value, 'ac:name="drawio"')).Count -eq 2) 'Проверьте пробную страницу.'
        $mock.EncodeStorage = $false

        # Сохраняем номер версии и оба макроса. Должно обнаруживаться даже изменение одной фразы.
        $edited = New-TestConfluence
        $editParams = $params.Clone()
        $editParams.WorkDir = Join-Path $temp 'edited-pilot'
        $null = New-Item -ItemType Directory -Path $editParams.WorkDir -ErrorAction Stop
        $editedPage = Start-TestInterruptedPilot $editParams $edited
        $changedText = $editedPage.body.storage.value.Replace('Проверка двух редактируемых схем', 'Ручная правка двух схем')
        Assert-ImportTest ($changedText -cne $editedPage.body.storage.value) 'Не удалось подготовить ручную правку.'
        $editedPage.body.storage.value = $changedText
        $beforeEdit = $edited.Writes
        $blocked = $false
        try { $null = Invoke-DocumentationImport @editParams -Mode pilot -Client $edited }
        catch { $blocked = $true }
        $pending = Get-TestPilotRecord $editParams.WorkDir
        Assert-ImportTest ($blocked -and $pending.phase -eq 'sending' -and $edited.Writes -eq $beforeEdit -and
            $editedPage.body.storage.value -ceq $changedText) 'Изменённая страница ошибочно перезаписана или признана завершённой.'
        Write-Host 'Проверены HTML-сущности, CDATA, отказ от DTD, продолжение пробной записи и сохранность ручной правки.'
        Write-Host 'Проверены режимы без записи и пробная страница с двумя схемами.'

        # Пробная страница остаётся в том же пространстве. Режимы 7–9 и 4 используют общий журнал.
        $selection = $params.Clone()
        $selection.Client = $mock
        $testConfirmations = New-Object 'System.Collections.Generic.List[string]'
        $testStopBefore = 'root'
        $selection.ConfirmAction = {
            param($op, $nextPage)
            if ($op -eq 'step') {
                $testConfirmations.Add($nextPage.Code)
                return ($nextPage.Code -ne $testStopBefore)
            }
            $testConfirmations.Add($op)
            return $true
        }
        $beforeCalls = $mock.Calls
        foreach ($invalid in @(@{Mode='page'; Code='03-99'}, @{Mode='section'; Code='07'}, @{Mode='section'; Code='03-04'})) {
            $blocked = $false
            try { $null = Invoke-DocumentationImport @selection @invalid }
            catch { $blocked = $true }
            Assert-ImportTest ($blocked -and $mock.Calls -eq $beforeCalls) "Неверный код $($invalid.Code) нужно отклонять до обращения к серверу."
        }
        $null = Invoke-DocumentationImport @selection -Mode step
        Assert-ImportTest (($testConfirmations -join ',') -eq 'root' -and $mock.Writes -eq $beforePilot) 'Отмена первого шага не должна создавать страницы.'

        $titlesByCode = @{}
        foreach ($spec in $specs) { $titlesByCode[$spec.code] = $spec.title }
        $testConfirmations.Clear()
        $null = Invoke-DocumentationImport @selection -Mode page -Code '03-04'
        $mainRoot = $mock.Titles[$titlesByCode.root]
        $sectionIndex = $mock.Titles[$titlesByCode['03']]
        $article = $mock.Titles[$titlesByCode['03-04']]
        $articleId = $article.id
        Assert-ImportTest (($testConfirmations -join ',') -eq 'page' -and $mock.Titles.Count -eq 4 -and
            $mainRoot.ancestors[-1].id -eq '42' -and $sectionIndex.ancestors[-1].id -eq $mainRoot.id -and
            $article.ancestors[-1].id -eq $sectionIndex.id -and $mainRoot.version.number -eq 2 -and
            $sectionIndex.version.number -eq 2 -and $article.version.number -eq 2) 'Для статьи нужны только корень, раздел и сама статья.'
        Assert-ImportTest ($mock.Files.Count -eq 3 -and $mock.Files.ContainsKey("$articleId/03-04.drawio") -and
            $article.body.storage.value.Contains('ac:name="drawio"') -and $article.body.storage.value.Contains('/-/blob/master/') -and
            $article.body.storage.value.Contains('ri:content-title="' + $titlesByCode['04-04'] + '"')) 'Пропала схема, ссылка на код или переход к ещё не созданной статье.'

        $testConfirmations.Clear()
        $null = Invoke-DocumentationImport @selection -Mode section -Code '03'
        $children = @($specs | Where-Object { $_.parent -eq '03' })
        Assert-ImportTest (($testConfirmations -join ',') -eq 'section' -and $mock.Titles.Count -eq (3 + $children.Count) -and
            $mock.Titles[$article.title].id -eq $articleId -and $article.version.number -eq 2) 'Раздел должен дополнить уже начатый перенос.'
        foreach ($child in $children) {
            $row = $mock.Titles[$child.title]
            Assert-ImportTest ($row.ancestors[-1].id -eq $sectionIndex.id -and $row.version.number -eq 2) "Проверьте статью $($child.code)."
        }
        $beforeRepeat = $mock.Writes
        $null = Invoke-DocumentationImport @selection -Mode page -Code '03-04'
        $null = Invoke-DocumentationImport @selection -Mode section -Code '03'
        Assert-ImportTest ($mock.Writes -eq $beforeRepeat) 'Повторный перенос статьи или раздела изменил данные.'

        $testConfirmations.Clear()
        $testStopBefore = '00-01'
        $null = Invoke-DocumentationImport @selection -Mode step
        Assert-ImportTest (($testConfirmations -join ',') -eq '00,00-01' -and $mock.Writes -eq ($beforeRepeat + 2) -and
            $mock.Titles[$titlesByCode['00']].version.number -eq 2 -and !$mock.Titles.ContainsKey($titlesByCode['00-01'])) 'Следующая страница создана до подтверждения или запрошено подтверждение для готовой.'
        $testConfirmations.Clear()
        $testStopBefore = '00-02'
        $null = Invoke-DocumentationImport @selection -Mode step
        $firstArticle = $mock.Titles[$titlesByCode['00-01']]
        Assert-ImportTest (($testConfirmations -join ',') -eq '00-01,00-02' -and $mock.Writes -eq ($beforeRepeat + 5) -and
            $firstArticle.version.number -eq 2 -and $mock.Files.ContainsKey("$($firstArticle.id)/00-01.drawio") -and
            !$mock.Titles.ContainsKey($titlesByCode['00-02'])) 'Продолжение должно начаться с первой незавершённой страницы.'
        Write-Host 'Проверены перенос статьи и раздела, пошаговое подтверждение, отмена и продолжение.'

        # При создании страница или вложение уже записаны, но ответ до клиента не дошёл.
        foreach ($operation in 'POST','UPLOAD','PUT') {
            $mock.Interrupt = $operation
            $mock.Interrupted = $false
            $stopped = $false
            try { $null = Invoke-DocumentationImport @params -Mode publish -Client $mock }
            catch {
                if (-not $mock.Interrupted) { throw }
                $stopped = $true
            }
            Assert-ImportTest $stopped "Перенос не остановился после обрыва $operation"
        }
        $null = Invoke-DocumentationImport @params -Mode publish -Client $mock
        Assert-ImportTest ($mock.Titles.Count -eq 117 -and $mock.Files.Count -eq 105) 'Не совпало число страниц или вложений с учётом пробы.'
        Assert-ImportTest (@(Get-ChildItem -LiteralPath $temp -Filter 'state-*.json' -File).Count -eq 2 -and
            $mock.Titles[$article.title].id -eq $articleId) 'Ожидались отдельный журнал пробы и общий журнал остальных режимов.'
        $ids = @{}
        $sources = 0
        $links = 0
        $sheets = 0
        foreach ($spec in $specs) {
            $page = $mock.Titles[$spec.title]
            Assert-ImportTest ($null -ne $page) "Нет страницы $($spec.code)"
            $parentKey = if ($spec.parent) { $ids[$spec.parent] } else { '42' }
            Assert-ImportTest ($page.ancestors[-1].id -eq $parentKey) "Неверный родитель $($spec.code)"
            $ids[$spec.code] = $page.id
            $body = $page.body.storage.value
            Assert-ImportTest ($page.version.number -eq 2 -and $body.Length -gt 10 -and
                $body -notmatch '<!--DRAWIO:|PI-IMPORT-') "Не завершена страница $($spec.code)"
            $macros = ([regex]::Matches($body, 'ac:name="drawio"')).Count
            Assert-ImportTest ($macros -eq @($spec.sheets).Count) "Неверное число схем $($spec.code)"
            Assert-ImportTest (([regex]::Matches($body,'ac:name="zoom">1</ac:parameter>')).Count -eq $macros -and
                ([regex]::Matches($body,'ac:name="simple">0</ac:parameter>')).Count -eq $macros) "Масштаб или просмотр схем $($spec.code)"
            foreach ($file in $spec.sheets) {
                $name = ($file -split '/')[-1]
                Assert-ImportTest ($mock.Files.ContainsKey("$($page.id)/$name") -and
                    $body.Contains('ac:name="diagramName">' + $name + '</ac:parameter>')) "Нет привязки схемы $name"
            }
            if ($spec.att) {
                Assert-ImportTest ($mock.Files.ContainsKey("$($page.id)/$($spec.att)")) "Нет вложения $($spec.att)"
            }
            $sheets += $macros
            $sources += ([regex]::Matches($body, '/-/blob/master/')).Count
            $links += ([regex]::Matches($body, '<ri:page\b')).Count
        }
        Assert-ImportTest ($sheets -eq 100 -and $sources -eq 1116 -and $links -eq 898) 'Неверное число макросов или ссылок.'
        $before = $mock.Writes
        $null = Invoke-DocumentationImport @params -Mode publish -Client $mock
        $null = Invoke-DocumentationImport @params -Mode verify -Client $mock
        Assert-ImportTest ($before -eq $mock.Writes) 'При повторном переносе или проверке были изменения.'
        Write-Host 'Проверены 116 страниц, 100 схем, 103 вложения, ссылки, продолжение после трёх обрывов и повторный запуск.'

        # Статья 00-01 создана пошагово до раздела 09. Теперь известны ID всех пяти целевых статей.
        $firstFile=$mock.Files["$($ids['00-01'])/00-01.drawio"]
        $original=$firstFile.Bytes
        $firstFile.Bytes=[byte[]](1,2,3)
        $blocked=$false
        try { $null=Invoke-DocumentationImport @params -Mode links -Code '00-01' -Client $mock }
        catch { $blocked=$true }
        Assert-ImportTest ($blocked -and $before -eq $mock.Writes) 'Заменена изменённая пользователем схема.'
        $firstFile.Bytes=$original
        $cancel=$params.Clone()
        $cancel.ConfirmAction={param($op) $false}
        $null=Invoke-DocumentationImport @cancel -Mode links -Code '00-01' -Client $mock
        Assert-ImportTest ($before -eq $mock.Writes) 'Запись до подтверждения обновления.'
        foreach ($operation in 'UPDATE','PUT') {
            $mock.Interrupt=$operation
            $mock.Interrupted=$false
            try { $null=Invoke-DocumentationImport @params -Mode links -Code '00-01' -Client $mock }
            catch { if (!$mock.Interrupted) { throw } }
            Assert-ImportTest $mock.Interrupted "Ожидался обрыв после $operation."
        }
        $null=Invoke-DocumentationImport @params -Mode links -Code '00-01' -Client $mock
        Assert-ImportTest ($mock.Writes -eq $before+2 -and $firstFile.Meta.version.number -eq 2 -and
            $firstArticle.version.number -eq 3) 'Повторно записан результат обновления схем.'
        $diagram=[xml][Text.Encoding]::UTF8.GetString($firstFile.Bytes)
        $destinations=@('09-01','09-06','09-15','09-16','09-17')
        for ($i=0; $i -lt $destinations.Count; $i++) {
            $link=$params.Server+'/pages/viewpage.action?pageId='+$ids[$destinations[$i]]
            $nodes=$diagram.SelectNodes("//UserObject[@id='n$i' or mxCell[@parent='n$i']]")
            Assert-ImportTest ($nodes.Count -eq 8 -and @($nodes | Where-Object { $_.link -cne $link }).Count -eq 0) "Ошибка перехода в строке $i на схеме 00-01."
        }
        $null=Invoke-DocumentationImport @params -Mode links -Code ALL -Client $mock
        $before=$mock.Writes
        $null=Invoke-DocumentationImport @params -Mode links -Code ALL -Client $mock
        $null=Invoke-DocumentationImport @params -Mode verify -Client $mock
        Assert-ImportTest ($mock.Writes -eq $before) 'Повторное обновление изменило схемы.'
        $hits=0
        foreach ($spec in $specs) {
            foreach ($path in $spec.sheets) {
                $fileName=[IO.Path]::GetFileName($path)
                $key=[IO.Path]::GetFileNameWithoutExtension($path)
                $xml=[xml][Text.Encoding]::UTF8.GetString($mock.Files["$($ids[$spec.code])/$fileName"].Bytes)
                $originalXml=[xml][IO.File]::ReadAllText((Join-Path $Folder "files/$path"))
                $model=$xml.mxfile.diagram.mxGraphModel
                $sourceModel=$originalXml.mxfile.diagram.mxGraphModel
                Assert-ImportTest ([double]$model.pageWidth -eq 0.6*[double]$sourceModel.pageWidth -and
                    [double]$model.root.SelectSingleNode('mxCell[@id="title"]/mxGeometry').width -eq [double]$model.pageWidth -and
                    $model.SelectNodes('//mxCell').Count -eq $sourceModel.SelectNodes('//mxCell').Count) "Размер или состав схемы $key."
                foreach ($entry in $script:ImportDiagramTargets[$key].Split(' ')) {
                    $cells,$target=$entry.Split('=')
                    $article,$section=$target -split '-s',2
                    $expected=$params.Server+'/pages/viewpage.action?pageId='+$ids[$article]
                    foreach ($cell in $cells.Split(',')) {
                        $href=$xml.SelectSingleNode("//UserObject[@id='$cell']").link
                        $ok=if ($section) { $href -and $href.StartsWith($expected+'#') } else { $href -ceq $expected }
                        Assert-ImportTest $ok "Ошибка перехода $key / $cell."
                    }
                    $hits++
                }
            }
        }
        Assert-ImportTest ($hits -eq 581) 'Не все переходы попали в схемы.'
        Write-Host 'Проверены 581 переход в 100 схемах, масштаб 60%, обновление после обрыва и защита правок.'

        # Отдельное дерево без раздела 09. Уменьшение не должно зависеть от наличия ссылок.
        $partial=$params.Clone()
        $partial.Client=New-TestConfluence
        $partial.WorkDir=(New-Item -ItemType Directory -Path (Join-Path $temp 'compact')).FullName
        $null=Invoke-DocumentationImport @partial -Mode page -Code '00-01'
        $start=$partial.Client.Titles[$titlesByCode['00-01']]
        $drawing=$partial.Client.Files["$($start.id)/00-01.drawio"]
        $small=[xml][Text.Encoding]::UTF8.GetString($drawing.Bytes)
        Assert-ImportTest ($small.mxfile.diagram.mxGraphModel.pageWidth -eq '648' -and
            $small.SelectNodes('//UserObject[@link]').Count -eq 0) 'Схема без доступных ссылок должна иметь ширину 648.'
        $callsBefore=$partial.Client.Writes
        $partial.ConfirmAction={param($op) $false}
        $null=Invoke-DocumentationImport @partial -Mode links -Code '00-01' -OfferTargets
        Assert-ImportTest ($partial.Client.Writes -eq $callsBefore) 'Отказ от публикации статей должен сохранять дерево.'
        # Имя корня и статьи уже отличается от manifest.json. Старое имя
        # не должно участвовать ни в поиске, ни в записи существующей страницы.
        $guide=$partial.Client.Titles[$titlesByCode.root]
        $partial.Client.Titles.Remove($guide.title)
        $guide.title='Руководство разработчика'
        $guide.body.storage.value='<p>Текст владельца</p>'
        $guide.version.number++
        $partial.Client.Titles[$guide.title]=$guide
        $partial.Client.Titles.Remove($start.title)
        $start.title='Назначение установщика'
        $start.version.number++
        $partial.Client.Titles[$start.title]=$start
        $start.body.storage.value=$start.body.storage.value.Replace('ri:content-title="Platform Installer V2"','ri:content-title="Руководство разработчика"')
        $null=Invoke-DocumentationImport @partial -Mode page -Code '00-01'
        Assert-ImportTest ($partial.Client.Writes -eq $callsBefore) 'Повторный перенос по ID изменил переименованную страницу.'
        $testConfirmations.Clear()
        $partial.ConfirmAction={param($op) $testConfirmations.Add($op); return $true}
        $null=Invoke-DocumentationImport @partial -Mode links -Code '00-01' -OfferTargets
        $small=[xml][Text.Encoding]::UTF8.GetString($drawing.Bytes)
        Assert-ImportTest (($testConfirmations -join ',') -eq 'targets,links' -and
            $partial.Client.Titles.Count -eq 9 -and $drawing.Meta.version.number -eq 2 -and
            $small.mxfile.diagram.mxGraphModel.pageWidth -eq '648' -and
            $small.SelectNodes('//UserObject[mxCell[@parent="1"]]').Count -eq 5) 'Нужны раздел 09, пять статей и пять переходов без повторного уменьшения.'
        Assert-ImportTest ($guide.title -ceq 'Руководство разработчика' -and $guide.version.number -eq 3 -and
            $guide.body.storage.value -ceq '<p>Текст владельца</p>' -and $start.title -ceq 'Назначение установщика' -and
            $partial.Client.Titles[$titlesByCode['09']].ancestors[-1].id -eq $guide.id -and
            $partial.Client.Titles[$titlesByCode['09-01']].body.storage.value.Contains('ri:content-title="Руководство разработчика"')) 'Не сохранились название, текст корня или связь по ID.'
        $callsBefore=$partial.Client.Writes
        $null=Invoke-DocumentationImport @partial -Mode links -Code '00-01' -OfferTargets
        $null=Invoke-DocumentationImport @partial -Mode page -Code '00-01'
        Assert-ImportTest ($partial.Client.Writes -eq $callsBefore) 'Повторно опубликованы целевые статьи или схема.'
        $oldParent=$start.ancestors[-1].id
        $start.ancestors[-1].id='99999'
        $rejected=$false
        try { $null=Invoke-DocumentationImport @partial -Mode links -Code '00-01' }
        catch { $rejected=$true }
        Assert-ImportTest ($rejected -and $partial.Client.Writes -eq $callsBefore) 'Нельзя обновлять статью, перенесённую под другого родителя.'
        $start.ancestors[-1].id=$oldParent
        Write-Host 'Проверены ширина 648 пикселей, подтверждение пяти статей и поиск переименованных страниц по ID.'

        # Имитация изменения масштаба в Confluence и настоящей правки соседней статьи.
        $notes=New-Object 'System.Collections.Generic.List[string]'
        $refresh=$params.Clone()
        $refresh.Logger={param($line) $notes.Add($line)}
        $originalBody=$firstArticle.body.storage.value
        $firstArticle.body.storage.value=$originalBody.Replace('ac:name="zoom">1<','ac:name="zoom">0.7<')
        $firstArticle.version.number++
        $targetVersion=$firstArticle.version.number+1
        $otherArticle=$mock.Pages[$ids['00-09']]
        $unmodified=$otherArticle.body.storage.value
        $otherArticle.body.storage.value=$unmodified+'<p>Ручная правка читателя</p>'
        $otherArticle.version.number++
        $null=Invoke-DocumentationImport @refresh -Mode links -Code ALL -Client $mock
        Assert-ImportTest ($firstArticle.version.number -eq $targetVersion -and
            $firstArticle.body.storage.value -ceq $originalBody -and $mock.Writes -eq $before+1 -and
            $otherArticle.body.storage.value -ceq ($unmodified+'<p>Ручная правка читателя</p>') -and
            ($notes -join ' ').Contains('[PAGE_CHANGED 00-09') -and ($notes -join ' ').Contains('[SKIPPED]')) 'Не отличили изменение масштаба от изменения текста.'
        $before=$mock.Writes
        $otherArticle.body.storage.value=$unmodified
        $otherArticle.version.number++
        $null=Invoke-DocumentationImport @refresh -Mode links -Code '00-09' -Client $mock
        $null=Invoke-DocumentationImport @params -Mode verify -Client $mock
        Assert-ImportTest ($before -eq $mock.Writes -and ($notes -join ' ').Contains('[JOURNAL 00-09]')) 'Лишняя запись при смене версии без изменения содержимого.'
        Write-Host 'Проверены смена масштаба, сверка версии и пропуск статьи с ручной правкой.'

        $changed = $mock.Titles[$specs[6].title]
        $changed.version.number++
        $changed.body.storage.value = '<p>Правка читателя</p>'
        $blocked = $false
        try { $null = Invoke-DocumentationImport @params -Mode publish -Client $mock }
        catch { $blocked = $true }
        Assert-ImportTest ($blocked -and $before -eq $mock.Writes -and
            $changed.body.storage.value -eq '<p>Правка читателя</p>') 'Не защищена правка после публикации.'

        $other = New-TestConfluence
        $existing = Add-TestConfluencePage $other $specs[0].title $other.Pages['42'] '<p>Внешняя страница</p>'
        $params.WorkDir = Join-Path $temp 'conflict'
        $null = New-Item -ItemType Directory -Path $params.WorkDir -ErrorAction Stop
        $blocked = $false
        try { $null = Invoke-DocumentationImport @params -Mode publish -Client $other }
        catch { $blocked = $true }
        Assert-ImportTest ($blocked -and $other.Calls -gt 0 -and $other.Writes -eq 0 -and
            $existing.body.storage.value -eq '<p>Внешняя страница</p>') 'Не остановлен конфликт с чужой страницей.'
        Write-Host 'Существующие страницы и ручные изменения защищены. Сетевых запросов не было.'
    } finally {
        $resolved = (Resolve-Path -LiteralPath $temp -ErrorAction Stop).ProviderPath
        if (($resolved -eq (Join-Path $parentDir $leaf)) -and ($leaf -match '^pi-check-[0-9a-f]{32}$') -and
            -not ((Get-Item -LiteralPath $resolved -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Remove-Item -LiteralPath $resolved -Recurse -Force -ErrorAction Stop
        }
    }
}
