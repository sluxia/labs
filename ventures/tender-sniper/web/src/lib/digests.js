import fs from 'node:fs';
import path from 'node:path';

const DIGESTS_DIR = path.resolve(process.cwd(), 'src/data/digests');

export function loadWeeklyDigests() {
  if (!fs.existsSync(DIGESTS_DIR)) return [];
  const files = fs
    .readdirSync(DIGESTS_DIR)
    .filter((f) => f.endsWith('.json'))
    .sort()
    .reverse();

  const digests = [];
  for (const file of files) {
    try {
      const raw = JSON.parse(fs.readFileSync(path.join(DIGESTS_DIR, file), 'utf-8'));
      if (raw && raw.slug && raw.headline) {
        digests.push(raw);
      }
    } catch {
      // skip malformed files
    }
  }
  return digests;
}
