param(
    [Parameter(Mandatory = $true)]
    [string]$Path
)

$ErrorActionPreference = 'Stop'
$source = (Get-Item -LiteralPath $Path).FullName
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
$document = $null
$wdActiveEndPageNumber = 3
$wdStyleCaption = -35
$wdStatisticPages = 2
function Update-Kr2Contents($Document) {
    $null = $Document.Fields.Update()
    foreach ($contents in $Document.TablesOfContents) {
        $contents.Update()
        $contents.Range.Font.Name = 'Times New Roman'
        $contents.Range.Font.Size = 14
        $contents.Range.Font.Color = 0
        $contents.Range.Font.Bold = 0
        $contents.Range.Font.Underline = 0
        $contents.Range.ParagraphFormat.FirstLineIndent = 0
        $contents.Range.ParagraphFormat.SpaceBefore = 0
        $contents.Range.ParagraphFormat.SpaceAfter = 0
        $contents.Range.ParagraphFormat.LineSpacingRule = 1
        $contents.Range.ParagraphFormat.KeepWithNext = 0
    }
}
try {
    $document = $word.Documents.Open($source, $false, $false)
    if ($document.TablesOfContents.Count -eq 0 -and $document.Bookmarks.Exists('Kr2Toc')) {
        $null = $document.TablesOfContents.Add($document.Bookmarks.Item('Kr2Toc').Range, $true, 1, 1)
    }
    Update-Kr2Contents $document
    $document.Repaginate()

    $tableIndex = 1
    $parts = 0
    while ($tableIndex -le $document.Tables.Count) {
        $table = $document.Tables.Item($tableIndex)
        $title = [string]$table.Title
        if ($title -notmatch '^Таблица\s+(\S+)') {
            $tableIndex++
            continue
        }
        $number = $Matches[1]
        $table.Rows.AllowBreakAcrossPages = 0
        $first = $document.Range($table.Range.Start, $table.Range.Start)
        $page = $first.Information($wdActiveEndPageNumber)
        $splitBefore = 0
        for ($rowIndex = 2; $rowIndex -le $table.Rows.Count; $rowIndex++) {
            $start = $table.Rows.Item($rowIndex).Range.Start
            $rowStart = $document.Range($start, $start)
            if ($rowStart.Information($wdActiveEndPageNumber) -gt $page) {
                $splitBefore = $rowIndex
                break
            }
        }
        if ($splitBefore -gt 0) {
            if ($splitBefore -eq 2) {
                throw "Строка таблицы $number не помещается на странице вместе с шапкой."
            }
            $headers = @()
            for ($column = 1; $column -le $table.Columns.Count; $column++) {
                $headers += $table.Cell(1, $column).Range.Text -replace '[\r\a]+$', ''
            }
            $continuation = $table.Split($splitBefore)
            $continuation.Title = $title
            $newHeader = $continuation.Rows.Add($continuation.Rows.Item(1))
            for ($column = 1; $column -le $headers.Count; $column++) {
                $continuation.Cell(1, $column).Range.Text = $headers[$column - 1]
            }
            $newHeader.HeadingFormat = -1
            $newHeader.Range.Font.Name = 'Times New Roman'
            $newHeader.Range.Font.Size = 11
            $newHeader.Range.Font.Color = 0
            $newHeader.Range.Font.Bold = -1
            $newHeader.Range.ParagraphFormat.FirstLineIndent = 0
            $newHeader.Range.ParagraphFormat.Alignment = 1
            $newHeader.Range.ParagraphFormat.SpaceBefore = 0
            $newHeader.Range.ParagraphFormat.SpaceAfter = 0
            $newHeader.Range.ParagraphFormat.LineSpacingRule = 0
            $newHeader.Range.ParagraphFormat.KeepWithNext = -1
            $newHeader.Range.ParagraphFormat.KeepTogether = -1
            $continuation.Rows.AllowBreakAcrossPages = 0

            $captionStart = $continuation.Range.Start - 1
            $captionText = "Продолжение таблицы $number"
            $insertion = $document.Range($captionStart, $captionStart)
            $insertion.InsertAfter($captionText)
            $caption = $document.Range($captionStart, $captionStart + $captionText.Length)
            $caption.Style = $document.Styles.Item($wdStyleCaption)
            $caption.Font.Name = 'Times New Roman'
            $caption.Font.Size = 12
            $caption.Font.Bold = 0
            $caption.Font.Color = 0
            $caption.ParagraphFormat.Alignment = 0
            $caption.ParagraphFormat.FirstLineIndent = 0
            $caption.ParagraphFormat.SpaceBefore = 0
            $caption.ParagraphFormat.SpaceAfter = 6
            $caption.ParagraphFormat.LineSpacingRule = 0
            $caption.ParagraphFormat.KeepWithNext = -1
            $caption.ParagraphFormat.KeepTogether = -1
            $caption.ParagraphFormat.PageBreakBefore = -1
            $parts++
            $document.Repaginate()
        }
        $tableIndex++
    }
    Update-Kr2Contents $document
    $document.Repaginate()
    $null = $document.Fields.Update()
    $document.Repaginate()
    $pages = $document.ComputeStatistics($wdStatisticPages)
    foreach ($field in $document.Fields) {
        if (([string]$field.Code.Text).Trim() -match '^NUMPAGES(?:\s|$)') {
            $null = $field.Update()
            if (([string]$field.Result.Text).Trim() -ne [string]$pages) {
                throw "Поле NUMPAGES не совпадает с числом страниц $pages."
            }
        }
    }
    $document.Save()
    $document.Repaginate()
    $pdf = [System.IO.Path]::ChangeExtension($source, '.pdf')
    $document.ExportAsFixedFormat($pdf, 17)
    Write-Output "Обновлено содержание. Страниц $pages, продолжений таблиц $parts."
    Write-Output "Сохранён PDF $pdf"
}
finally {
    $noSave = 0
    try {
        if ($null -ne $document) {
            $document.Close([ref]$noSave)
        }
    }
    finally {
        $word.Quit([ref]$noSave)
    }
}
