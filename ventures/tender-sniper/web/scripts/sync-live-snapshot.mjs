import fs from 'node:fs';
import path from 'node:path';

const SNAPSHOT_URL = process.env.OIT_SNAPSHOT_URL || 'https://openittenders.com/api/public/active-snapshot';
const DATA_ROOT = path.resolve(process.cwd(), '../output/data/v1');

async function main() {
  if (process.env.SKIP_LIVE_SYNC === '1') {
    console.log('[prebuild] SKIP_LIVE_SYNC=1 — using local snapshot files.');
    return;
  }

  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    const res = await fetch(SNAPSHOT_URL, {
      headers: {
        Accept: 'application/json',
        'User-Agent': 'OpenITTenders-BuildSync/1.0',
      },
      signal: controller.signal,
    });
    clearTimeout(timer);

    if (!res.ok) {
      console.warn(`[prebuild] Live snapshot HTTP ${res.status}; keeping local files.`);
      return;
    }

    const data = await res.json();
    if (!data?.ok || !Array.isArray(data.tenders) || data.tenders.length < 20) {
      console.warn('[prebuild] Live snapshot returned too few tenders; keeping local files.');
      return;
    }

    fs.mkdirSync(DATA_ROOT, { recursive: true });
    fs.writeFileSync(path.join(DATA_ROOT, 'active.json'), JSON.stringify(data.tenders, null, 2) + '\n', 'utf-8');

    const manifestPath = path.join(DATA_ROOT, 'manifest.json');
    let existingManifest = {};
    try {
      existingManifest = JSON.parse(fs.readFileSync(manifestPath, 'utf-8'));
    } catch {}
    const mergedManifest = {
      ...existingManifest,
      ...data.manifest,
    };
    fs.writeFileSync(manifestPath, JSON.stringify(mergedManifest, null, 2) + '\n', 'utf-8');
    console.log(
      `[prebuild] Synced ${data.tenders.length} live D1 tenders (generated_at=${mergedManifest.generated_at}) into output/data/v1/`
    );
  } catch (err) {
    console.warn(`[prebuild] Live snapshot fetch skipped (${err?.message || err}); using local files.`);
  }
}

main();
