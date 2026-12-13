import { collectStaticPageEntries, renderUrlSetXml } from '../lib/discovery.js';

export function GET({ site }) {
  const xml = renderUrlSetXml(collectStaticPageEntries(site));
  return new Response(xml, {
    headers: { 'Content-Type': 'application/xml; charset=utf-8' },
  });
}
