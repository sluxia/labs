import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const SNAPSHOT_URL = process.env.OIT_SNAPSHOT_URL || 'https://openittenders.com/api/public/active-snapshot';
const DATA_ROOT = path.resolve(process.cwd(), '../output/data/v1');
const FRESH_WINDOW_MS = 6 * 60 * 60 * 1000; // 6 hours
const BROWSER_UA =
  'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';

async function fetchSnapshotJson(url) {
  const headers = {
    Accept: 'application/json, text/plain, */*',
    'Accept-Language': 'en-US,en;q=0.9',
    'Cache-Control': 'no-cache',
    Pragma: 'no-cache',
    'User-Agent': BROWSER_UA,
  };

  let fetchErr = '';
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    const res = await fetch(url, { headers, signal: controller.signal });
    clearTimeout(timer);
    if (res.ok) {
      return await res.json();
    }
    fetchErr = `HTTP ${res.status}`;
  } catch (err) {
    fetchErr = String(err?.message || err);
  }

  // Fallback to system curl (OpenSSL TLS stack) if Node undici hits a datacenter WAF/Bot-Fight 403
  try {
    const out = execFileSync(
      'curl',
      [
        '-fsSL',
        '--max-time',
        '20',
        '-H',
        `User-Agent: ${BROWSER_UA}`,
        '-H',
        'Accept: application/json, text/plain, */*',
        '-H',
        'Accept-Language: en-US,en;q=0.9',
        '-H',
        'Cache-Control: no-cache',
        url,
      ],
      { encoding: 'utf-8', maxBuffer: 25 * 1024 * 1024 }
    );
    return JSON.parse(out);
  } catch (curlErr) {
    throw new Error(`fetch failed (${fetchErr}); curl fallback failed (${curlErr?.message || curlErr})`);
  }
}

async function main() {
  if (process.env.SKIP_LIVE_SYNC === '1') {
    console.log('[prebuild] SKIP_LIVE_SYNC=1 — using local snapshot files.');
    return;
  }

  const forceLive = process.env.FORCE_LIVE_SYNC === '1';
  const manifestPath = path.join(DATA_ROOT, 'manifest.json');
  const activePath = path.join(DATA_ROOT, 'active.json');

  if (!forceLive) {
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
    const data = await fetchSnapshotJson(SNAPSHOT_URL);
    if (!data?.ok || !Array.isArray(data.tenders) || data.tenders.length < 20) {
      const msg = '[prebuild] Live snapshot returned too few tenders.';
      if (forceLive) {
        console.error(msg);
        process.exit(1);
      }
      console.warn(`${msg} Keeping local files.`);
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
    if (forceLive) {
      console.error(`[prebuild] FORCE_LIVE_SYNC=1 failed: ${err?.message || err}`);
      process.exit(1);
    }
    console.warn(`[prebuild] Live snapshot fetch skipped (${err?.message || err}); using local files.`);
  }
}

main();
