import fs from 'node:fs';
import path from 'node:path';

const SNAPSHOT_URL = process.env.OIT_SNAPSHOT_URL || 'https://openittenders.com/api/public/active-snapshot';
const DATA_ROOT = path.resolve(process.cwd(), '../output/data/v1');
const FRESH_WINDOW_MS = 6 * 60 * 60 * 1000; // 6 hours

async function main() {
  if (process.env.SKIP_LIVE_SYNC === '1') {
    console.log('[prebuild] SKIP_LIVE_SYNC=1 — using local snapshot files.');
    return;
  }

  const manifestPath = path.join(DATA_ROOT, 'manifest.json');
  const activePath = path.join(DATA_ROOT, 'active.json');

  if (process.env.FORCE_LIVE_SYNC !== '1') {
    try {
      const localManifest = JSON.parse(fs.readFileSync(manifestPath, 'utf-8'));
      const localActive = JSON.parse(fs.readFileSync(activePath, 'utf-8'));
      const ageMs = Date.now() - Date.parse(localManifest?.generated_at || '');
      const hasDaysRemaining =
        Array.isArray(localActive) &&
        localActive.length >= 20 &&
        localActive.some((t) => typeof t?.days_remaining === 'number');
      if (Number.isFinite(ageMs) && ageMs >= 0 && ageMs < FRESH_WINDOW_MS && hasDaysRemaining) {
        console.log(
          `[prebuild] Local snapshot is already fresh (${Math.round(ageMs / 60000)}m old, ${localActive.length} tenders with days_remaining); skipping remote fetch.`
        );
        return;
      }
    } catch {}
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
    fs.writeFileSync(activePath, JSON.stringify(data.tenders, null, 2) + '\n', 'utf-8');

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
