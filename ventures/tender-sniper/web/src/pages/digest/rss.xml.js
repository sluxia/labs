import { absUrl, escapeXml } from '../../lib/discovery.js';
import { loadWeeklyDigests } from '../../lib/digests.js';

function renderDigestHtml(site, digest) {
  const rows = (digest.items || [])
    .map((item) => {
      const link = absUrl(site, `/tender/${item.slug}/`);
      return [
        `<h2>${item.rank}. <a href="${escapeXml(link)}">${escapeXml(item.title)}</a></h2>`,
        `<p><strong>Buyer:</strong> ${escapeXml(item.buyer)} (${escapeXml(item.market)}) | <strong>Budget:</strong> ${escapeXml(item.budget)} | <strong>Deadline:</strong> ${escapeXml(item.deadline)}</p>`,
        `<p>${escapeXml(item.summary)}</p>`,
        `<p><a href="${escapeXml(link)}">Read full qualification brief and official notice link on Open IT Tenders</a></p>`,
      ].join('\n');
    })
    .join('\n');

  const checkerUrl = absUrl(site, '/tools/readiness-check/');
  const trialUrl = absUrl(site, '/#access');
  return [
    `<p>${escapeXml(digest.intro)}</p>`,
    rows,
    `<p>Check how many active public IT contracts align with your markets, revenue band, and certifications using the free <a href="${escapeXml(checkerUrl)}">Public IT Tender Readiness Checker</a>, or <a href="${escapeXml(trialUrl)}">start a 3-day free trial on Open IT Tenders</a>.</p>`,
  ].join('\n');
}

export function GET({ site }) {
  const digests = loadWeeklyDigests().slice(0, 20);
  const siteLink = absUrl(site, '/digest/');
  const selfLink = absUrl(site, '/digest/rss.xml');
  const nowRfc = new Date().toUTCString();

  const itemsXml = digests
    .map((d) => {
      const link = absUrl(site, `/digest/${d.slug}/`);
      const pubDate = new Date(`${d.date}T07:45:00Z`).toUTCString();
      const htmlBody = renderDigestHtml(site, d);
      return [
        '    <item>',
        `      <title>${escapeXml(d.headline)}</title>`,
        `      <link>${escapeXml(link)}</link>`,
        `      <guid isPermaLink="true">${escapeXml(link)}</guid>`,
        `      <pubDate>${escapeXml(pubDate)}</pubDate>`,
        `      <description>${escapeXml(d.intro)}</description>`,
        `      <content:encoded><![CDATA[${htmlBody}]]></content:encoded>`,
        '    </item>',
      ].join('\n');
    })
    .join('\n');

  const xml = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">',
    '  <channel>',
    '    <title>Open IT Tenders — Weekly Public IT Tenders Digest</title>',
    `    <link>${escapeXml(siteLink)}</link>`,
    `    <atom:link href="${escapeXml(selfLink)}" rel="self" type="application/rss+xml" />`,
    '    <description>Weekly Monday roundups of notable public-sector software, cloud, cybersecurity, data, and AI contracts across the UK, Ireland, Australia, Canada, and English-language EU.</description>',
    '    <language>en</language>',
    `    <lastBuildDate>${escapeXml(nowRfc)}</lastBuildDate>`,
    itemsXml,
    '  </channel>',
    '</rss>',
    '',
  ].join('\n');

  return new Response(xml, {
    headers: { 'Content-Type': 'application/rss+xml; charset=utf-8' },
  });
}
