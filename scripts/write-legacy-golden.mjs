// Writes tests/fixtures/fp-6.9.0-full.json: the full card (no `variant`) as
// 6.9.0 (c91f84f) renders it. CI checks out without history, so the baseline
// is a committed fixture. Usage, from the repository root:
//   git show c91f84f:ha-frigate-privacy.js > /tmp/fp-690.js
//   TZ=UTC node scripts/write-legacy-golden.mjs /tmp/fp-690.js
import {readFileSync, writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {renderAll} from '../tests/golden-render.mjs';

const sourcePath = process.argv[2];
if (!sourcePath) throw new Error('pass the 6.9.0 card source');
const source = readFileSync(sourcePath, 'utf8');
if (!source.startsWith('/* Frigate Privacy v6.9.0 ')) throw new Error('not the 6.9.0 card');
const cases = await renderAll(source);
const out = {release:'6.9.0', commit:'c91f84f', source_sha256:createHash('sha256').update(source).digest('hex'), cases};
writeFileSync(new URL('../tests/fixtures/fp-6.9.0-full.json', import.meta.url), JSON.stringify(out, null, 1) + '\n');
console.log(Object.keys(cases).join(' '));
