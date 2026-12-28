// Makes src/diagrams/mermaid/adwaita-sans.json, Mermaid's `fontTables` entry for Adwaita Sans, by which it measures text
// without the font (src/diagrams/mermaid/SOURCE says from which files). PACKAGE is Mermaid's npm package, unpacked:
//
//   node tools/mermaid_font_table.mjs PACKAGE/dist/font-table/generate.js AdwaitaSans-Regular.ttf \
//     latin-ext,greek,cyrillic > src/diagrams/mermaid/adwaita-sans.json
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const { fontTable } = await import(pathToFileURL(process.argv[2]).href);
const bytes = new Uint8Array(readFileSync(process.argv[3]));
const ranges = process.argv[4] ? process.argv[4].split(',') : [];
const made = fontTable({ regular: { name: 'AdwaitaSans-Regular.ttf', bytes } },
  { family: 'Adwaita Sans', weights: [400, 700], ranges });
process.stderr.write(made.warnings.join('\n') + '\n');
process.stdout.write(JSON.stringify(made.table, null, 2) + '\n');
