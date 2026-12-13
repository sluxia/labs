import {
  collectStaticPageEntries,
  collectTenderEntries,
  renderUrlSetXml,
} from '../lib/discovery.js';

export function GET({ site }) {
  const entries = [...collectStaticPageEntries(site), ...collectTenderEntries(site)];
  const xml = renderUrlSetXml(entries);
  return new Response(xml, {
    headers: { 'Content-Type': 'application/xml; charset=utf-8' },
  });
}
