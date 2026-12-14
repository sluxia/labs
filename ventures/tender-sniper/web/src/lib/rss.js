import { absUrl, escapeXml, formatBudget, formatCategoryLabel } from './discovery.js';

function toRfc2822(dateStr) {
  const d = dateStr ? new Date(dateStr) : new Date();
  if (Number.isNaN(d.getTime())) return new Date().toUTCString();
  return d.toUTCString();
}

export function renderRssXml({ site, title, description, selfPath, items }) {
  const siteLink = absUrl(site, '/');
  const selfLink = absUrl(site, selfPath);
  const nowRfc = new Date().toUTCString();

  const itemXml = items
    .map((t) => {
      const link = `${absUrl(site, `/tender/${t.slug}/`)}?utm_source=rss&utm_medium=feed`;
      const budget = formatBudget(t.budget);
      const buyer = t.buyer?.name || 'Public Authority';
      const country = t.country_name || t.region || '';
      const deadline = t.deadline_at ? `Closing ${t.deadline_at}` : 'See official notice';
      const cats = (t.taxonomy?.categories || []).map(formatCategoryLabel);
      const summary = String(t.summary || '').replace(/\s+/g, ' ').trim();
      const desc = `${buyer} (${country}) | Budget: ${budget} | ${deadline}. ${summary} View the full qualification brief and official notice link on Open IT Tenders.`;
      const catTags = cats.map((c) => `      <category>${escapeXml(c)}</category>`).join('\n');

      return [
        '    <item>',
        `      <title>${escapeXml(t.title)}</title>`,
        `      <link>${escapeXml(link)}</link>`,
        `      <guid isPermaLink="true">${escapeXml(absUrl(site, `/tender/${t.slug}/`))}</guid>`,
        `      <pubDate>${escapeXml(toRfc2822(t.published_at))}</pubDate>`,
        `      <description>${escapeXml(desc)}</description>`,
        catTags,
        '    </item>',
      ]
        .filter(Boolean)
        .join('\n');
    })
    .join('\n');

  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
    '  <channel>',
    `    <title>${escapeXml(title)}</title>`,
    `    <link>${escapeXml(siteLink)}</link>`,
    `    <atom:link href="${escapeXml(selfLink)}" rel="self" type="application/rss+xml" />`,
    `    <description>${escapeXml(description)}</description>`,
    '    <language>en</language>',
    `    <lastBuildDate>${escapeXml(nowRfc)}</lastBuildDate>`,
    '    <ttl>360</ttl>',
    itemXml,
    '  </channel>',
    '</rss>',
    '',
  ].join('\n');
}
