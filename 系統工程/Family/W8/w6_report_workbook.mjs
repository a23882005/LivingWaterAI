// Write a fresh W6 workbook and export CSV only from the saved workbook.
import fs from 'node:fs/promises';
import { FileBlob, SpreadsheetFile, Workbook } from '@oai/artifact-tool';

const chapters = JSON.parse(await fs.readFile(process.argv[2], 'utf8'));
const workbookPath = 'report_data.xlsx';
const workbook = Workbook.create();
const sheets = chapters.map(([name]) => workbook.worksheets.add(name));

for (const [index, [, rows]] of chapters.entries()) {
  const sheet = sheets[index];
  const width = rows[0].length;
  const lastColumn = String.fromCharCode(64 + width);
  const content = sheet.getRange('A1:' + lastColumn + rows.length);
  content.values = rows;
  content.format.font.name = 'Noto Sans CJK TC';
  content.format.font.size = 10;
  const header = sheet.getRange('A1:' + lastColumn + '1');
  header.format.fill = '#245C50';
  header.format.font.color = '#FFFFFF';
  header.format.rowHeight = 26;
  for (let c = 0; c < width; c++) {
    const letter = String.fromCharCode(65 + c);
    const longest = Math.max(...rows.map((row) => String(row[c] ?? '').length));
    sheet.getRange(letter + ':' + letter).format.columnWidth = Math.min(420, Math.max(100, longest * 9));
  }
}

// Exact source decimals remain visible in the table. Numeric Excel controls
// apply the original sum, target allocation and actual-minus-target rules.
const totalRef = "'" + chapters[3][0] + "'!B2";
const actualRows = chapters[4][1].length - 1;
const targetRows = chapters[6][1].length - 1;
const driftRows = chapters[7][1].length - 1;
const controls = [
  [4, 'F1', '實際試算權重', (row) => '=VALUE(D' + row + ')/VALUE(' + totalRef + ')', 2, actualRows, 0.00000001],
  [6, String.fromCharCode(65 + Math.max(5, chapters[6][1][0].length)) + '1', '目標試算金額TWD', (row) => '=VALUE(C' + row + ')*VALUE(' + totalRef + ')', 3, targetRows, 0.005],
  [7, String.fromCharCode(65 + Math.max(8, chapters[7][1][0].length)) + '1', '漂移試算TWD', (row) => '=VALUE(B' + row + ')-VALUE(C' + row + ')', 6, driftRows, 0.005],
];
for (const [i, colCell, label, formula, sourceCol, count] of controls) {
  const column = colCell[0];
  sheets[i].getRange(colCell).values = [[label]];
  for (let offset = 0; offset < count; offset++) {
    if (chapters[i][1][offset + 1][sourceCol] !== '') {
      sheets[i].getRange(column + (offset + 2)).formulas = [[formula(offset + 2)]];
    }
  }
}
workbook.recalculate();
await (await SpreadsheetFile.exportXlsx(workbook)).save(workbookPath);

const reopened = await SpreadsheetFile.importXlsx(await FileBlob.load(workbookPath));
if (reopened.worksheets.items.map((sheet) => sheet.name).join('\n') !== chapters.map(([name]) => name).join('\n')) {
  throw new Error('W6_XLSX_SHEETS_READBACK');
}
const quote = (value) => '"' + String(value ?? '').replaceAll('"', '""') + '"';
for (const [index, [name, rows]] of chapters.entries()) {
  const sheet = reopened.worksheets.getItem(name);
  const lastColumn = String.fromCharCode(64 + rows[0].length);
  const restored = sheet.getRange('A1:' + lastColumn + rows.length).values;
  if (JSON.stringify(restored.map((row) => row.map((v) => v ?? ''))) !==
      JSON.stringify(rows.map((row) => row.map((v) => v ?? '')))) {
    throw new Error('W6_XLSX_CELL_READBACK ' + name);
  }
  const control = controls.find(([i]) => i === index);
  let exportRows = restored;
  if (control) {
    const [, colCell, label, , sourceCol, count, tolerance] = control;
    const column = colCell[0];
    const results = count ? sheet.getRange(column + '2:' + column + (count + 1)).values.flat() : [];
    if (results.length !== count || results.some((v, i) => {
      const source = restored[i + 1][sourceCol] ?? '';
      return source === '' ? v != null && v !== '' :
        typeof v !== 'number' || !Number.isFinite(v) || Math.abs(v - Number(source)) > tolerance;
    })) {
      throw new Error('W6_XLSX_FORMULA_READBACK ' + name);
    }
    // Append the cached formula result while retaining the exact input decimals.
    exportRows = restored.map((row, i) => [...row, i === 0 ? label : results[i - 1]]);
  }
  const csv = '\uFEFF' + exportRows.map((row) => row.map(quote).join(',')).join('\r\n') + '\r\n';
  await fs.writeFile(String(index).padStart(2, '0') + '.csv', csv, 'utf8');
}
