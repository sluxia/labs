import { absUrl, escapeXml, isoDateOnly, loadManifest } from '../lib/discovery.js';

export function GET({ site }) {
  const manifest = loadManifest();
  const lastmod = isoDateOnly(manifest.generated_at);
  const sitemaps = [
    absUrl(site, '/sitemap-pages.xml'),
    absUrl(site, '/sitemap-tenders.xml'),
  ];

  const rows = sitemaps
    .map(
      (loc) =>
        `  <sitemap>\n    <loc>${escapeXml(loc)}</loc>\n    <lastmod>${escapeXml(lastmod)}</lastmod>\n  </sitemap>`
    )
    .join('\n');

  const xml = `<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${rows}\n</sitemapindex>\n`;
  return new Response(xml, {
    headers: { 'Content-Type': 'application/xml; charset=utf-8' },
  });
}
