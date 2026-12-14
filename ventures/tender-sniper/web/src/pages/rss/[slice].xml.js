import {
  CATEGORY_SLUGS,
  PHASE_1_MARKETS,
  formatCategoryLabel,
  loadActiveTenders,
} from '../../lib/discovery.js';
import { filterTendersByMarket } from '../../lib/tenders.js';
import { renderRssXml } from '../../lib/rss.js';

export function getStaticPaths() {
  const marketPaths = PHASE_1_MARKETS.map((m) => ({
    params: { slice: m.slug },
    props: { kind: 'market', market: m },
  }));
  const catPaths = CATEGORY_SLUGS.map((cat) => ({
    params: { slice: cat },
    props: { kind: 'category', category: cat },
  }));
  return [...marketPaths, ...catPaths];
}

export function GET({ site, params, props }) {
  const all = loadActiveTenders();
  let items = [];
  let title = 'Open IT Tenders';
  let description = 'Active public-sector IT tenders.';

  if (props.kind === 'market') {
    const m = props.market;
    items = filterTendersByMarket(all, m).slice(0, 25);
    title = `Open IT Tenders — ${m.fullName}`;
    description = `Active public-sector software, cloud, cybersecurity, data, and AI tenders in ${m.fullName}.`;
  } else {
    const label = formatCategoryLabel(props.category);
    items = all.filter((t) => (t.taxonomy?.categories || []).includes(props.category)).slice(0, 25);
    title = `Open IT Tenders — ${label}`;
    description = `Active public-sector ${label} tenders across the UK, Ireland, Australia, Canada, and English-language EU.`;
  }

  const xml = renderRssXml({
    site,
    title,
    description,
    selfPath: `/rss/${params.slice}.xml`,
    items,
  });

  return new Response(xml, {
    headers: { 'Content-Type': 'application/rss+xml; charset=utf-8' },
  });
}
