import { loadActiveTenders } from '../lib/discovery.js';
import { renderRssXml } from '../lib/rss.js';

export function GET({ site }) {
  const tenders = loadActiveTenders().slice(0, 25);
  const xml = renderRssXml({
    site,
    title: 'Open IT Tenders — All English Markets',
    description:
      'Active public-sector software, cloud, cybersecurity, data, and AI tenders across the UK, Ireland, Australia, Canada, and English-language European institutions.',
    selfPath: '/rss.xml',
    items: tenders,
  });
  return new Response(xml, {
    headers: { 'Content-Type': 'application/rss+xml; charset=utf-8' },
  });
}
