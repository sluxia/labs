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
        manifest_active: manifest.total_active,
        uk_100k_plus_matches: searchData.total_matched,
        sample_brief_title: brief.title,
      },
      null,
      2,
    ),
  );
} finally {
  await client.close();
}
