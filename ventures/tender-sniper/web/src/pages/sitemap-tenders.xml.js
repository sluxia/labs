import { collectTenderEntries, renderUrlSetXml } from '../lib/discovery.js';

export function GET({ site }) {
  const xml = renderUrlSetXml(collectTenderEntries(site));
  return new Response(xml, {
    headers: { 'Content-Type': 'application/xml; charset=utf-8' },
  });
}
