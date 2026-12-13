import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const serverPath = path.join(__dirname, 'server.mjs');

const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
});

const client = new Client({ name: 'tender-sniper-test', version: '0.1.0' });
await client.connect(transport);

try {
  const { tools } = await client.listTools();
  const names = tools.map((t) => t.name).sort();
  assert.deepEqual(names, ['get_manifest', 'get_tender_brief', 'list_closing_soon', 'search_tenders']);

  // Verify Phase 1 region schema (UK, EU, AU, CA — no US) and country_code support
  const searchTool = tools.find((t) => t.name === 'search_tenders');
  const closingTool = tools.find((t) => t.name === 'list_closing_soon');
  assert.deepEqual(searchTool.inputSchema.properties.region.enum, ['UK', 'EU', 'AU', 'CA']);
  assert.ok(searchTool.inputSchema.properties.country_code, 'search_tenders should expose country_code');
  assert.deepEqual(closingTool.inputSchema.properties.region.enum, ['UK', 'EU', 'AU', 'CA']);
  assert.ok(closingTool.inputSchema.properties.country_code, 'list_closing_soon should expose country_code');

  const manifestRes = await client.callTool({ name: 'get_manifest', arguments: {} });
  const manifest = JSON.parse(manifestRes.content[0].text);
  assert.equal(manifest.schema_version, '1.0');
  assert.ok(manifest.total_active > 0, 'Expected active tenders in manifest');

  const searchRes = await client.callTool({
    name: 'search_tenders',
    arguments: { region: 'UK', min_budget_eur: 100000, limit: 5 },
  });
  const searchData = JSON.parse(searchRes.content[0].text);
  assert.ok(searchData.returned > 0, 'Expected UK tenders with budget >= 100k EUR');
  assert.ok(searchData.tenders.every((t) => t.region === 'UK' && t.budget.amount_eur >= 100000));

  // Verify country_code filtering on search_tenders and list_closing_soon
  const gbSearchRes = await client.callTool({
    name: 'search_tenders',
    arguments: { country_code: 'GB', limit: 10 },
  });
  assert.ok(!gbSearchRes.isError, 'country_code GB search should not error');
  const gbSearchData = JSON.parse(gbSearchRes.content[0].text);
  assert.ok(gbSearchData.returned > 0, 'Expected GB tenders');
  assert.ok(gbSearchData.tenders.every((t) => t.country_code === 'GB'));

  const gbClosingRes = await client.callTool({
    name: 'list_closing_soon',
    arguments: { country_code: 'GB', max_days: 90, limit: 10 },
  });
  assert.ok(!gbClosingRes.isError, 'country_code GB list_closing_soon should not error');
  const gbClosingData = JSON.parse(gbClosingRes.content[0].text);
  assert.ok(gbClosingData.tenders.every((t) => t.country_code === 'GB'));

  // Verify AU region queries succeed both when live AU tenders exist and when empty
  const auSearchRes = await client.callTool({
    name: 'search_tenders',
    arguments: { region: 'AU', limit: 5 },
  });
  assert.ok(!auSearchRes.isError, 'AU region search should not error');
  const auSearchData = JSON.parse(auSearchRes.content[0].text);
  assert.ok(Array.isArray(auSearchData.tenders), 'AU search should return tenders array');
  assert.ok(auSearchData.tenders.every((t) => t.region === 'AU'), 'All AU search results must have region AU');

  const auClosingRes = await client.callTool({
    name: 'list_closing_soon',
    arguments: { region: 'AU', max_days: 30, limit: 5 },
  });
  assert.ok(!auClosingRes.isError, 'AU region list_closing_soon should not error');
  const auClosingData = JSON.parse(auClosingRes.content[0].text);
  assert.ok(Array.isArray(auClosingData.tenders), 'AU closing_soon should return tenders array');
  assert.ok(auClosingData.tenders.every((t) => t.region === 'AU'), 'All AU closing_soon results must have region AU');

  const firstUid = searchData.tenders[0].uid;
  const briefRes = await client.callTool({ name: 'get_tender_brief', arguments: { identifier: firstUid } });
  const brief = JSON.parse(briefRes.content[0].text);
  assert.equal(brief.uid, firstUid);
  assert.ok(brief.portal_url.startsWith('https://'));

  console.log(
    JSON.stringify(
      {
        status: 'PASS',
        tools: names,
        phase1_regions: searchTool.inputSchema.properties.region.enum,
        manifest_active: manifest.total_active,
        uk_100k_plus_matches: searchData.total_matched,
        gb_matches: gbSearchData.total_matched,
        au_matches: auSearchData.total_matched,
        sample_brief_title: brief.title,
      },
      null,
      2,
    ),
  );
} finally {
  await client.close();
}
