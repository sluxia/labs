import assert from 'node:assert/strict';
import test from 'node:test';
import {
  constantTimeEqual,
  escapeHtml,
  hashPassword,
  matchTendersForPrefs,
  renderDigestHtml,
  verifyPassword,
} from '../src/index.js';

test('PBKDF2 password hashing and verification', async () => {
  const hash = await hashPassword('CorrectHorseBattery99');
  assert.ok(hash.startsWith('pbkdf2_sha256$100000$'));
  assert.equal(await verifyPassword('CorrectHorseBattery99', hash), true);
  assert.equal(await verifyPassword('WrongPassword', hash), false);
  assert.equal(await verifyPassword('CorrectHorseBattery99', 'malformed'), false);
});

test('constantTimeEqual and escapeHtml', () => {
  assert.equal(constantTimeEqual('abc123', 'abc123'), true);
  assert.equal(constantTimeEqual('abc123', 'abc124'), false);
  assert.equal(constantTimeEqual('abc', 'abcd'), false);
  assert.equal(escapeHtml('<script>"alert&\'x\'</script>'), '&lt;script&gt;&quot;alert&amp;&#39;x&#39;&lt;/script&gt;');
});

test('matchTendersForPrefs filters markets, categories, budget, lead time, keywords, and sent deduplication', () => {
  const futureDate = new Date(Date.now() + 1000 * 60 * 60 * 24 * 25).toISOString();
  const soonDate = new Date(Date.now() + 1000 * 60 * 60 * 24 * 3).toISOString();
  const tenders = [
    {
      uid: 't-1',
      slug: 'uk-cloud-1',
      title: 'Cloud Migration & AI Platform',
      summary: 'Kubernetes and LLM workflow delivery',
      region: 'UK',
      country_code: 'GB',
      country_name: 'United Kingdom',
      buyer: { name: 'HM Treasury' },
      budget: { amount: 250000, currency: 'GBP', amount_eur: 295000 },
      deadline_at: futureDate,
      taxonomy: { categories: ['cloud-infra', 'ai-ml'] },
      fit_score: 92,
    },
    {
      uid: 't-2',
      slug: 'uk-too-soon',
      title: 'Urgent Cloud Support',
      summary: 'Cloud helpdesk',
      region: 'UK',
      country_code: 'GB',
      country_name: 'United Kingdom',
      buyer: { name: 'Local Council' },
      budget: { amount: 150000, currency: 'GBP', amount_eur: 175000 },
      deadline_at: soonDate,
      taxonomy: { categories: ['cloud-infra'] },
      fit_score: 88,
    },
    {
      uid: 't-3',
      slug: 'uk-excluded-kw',
      title: 'Legacy SharePoint Intranet Maintenance',
      summary: 'SharePoint support',
      region: 'UK',
      country_code: 'GB',
      country_name: 'United Kingdom',
      buyer: { name: 'Council B' },
      budget: { amount: 300000, currency: 'GBP', amount_eur: 350000 },
      deadline_at: futureDate,
      taxonomy: { categories: ['software-dev'] },
      fit_score: 85,
    },
    {
      uid: 't-4',
      slug: 'au-already-sent',
      title: 'Australian Cloud Platform',
      summary: 'Cloud platform',
      region: 'AU',
      country_code: 'AU',
      country_name: 'Australia',
      buyer: { name: 'Dept of Finance' },
      budget: { amount: 500000, currency: 'AUD', amount_eur: 300000 },
      deadline_at: futureDate,
      taxonomy: { categories: ['cloud-infra'] },
      fit_score: 95,
    },
  ];

  const prefs = {
    target_markets: ['UK', 'AU'],
    categories: ['Cloud & Infra', 'Software Dev'],
    min_value_eur: 100000,
    min_lead_days: 14,
    must_have_keywords: 'cloud',
    exclude_keywords: 'sharepoint',
  };

  const matched = matchTendersForPrefs(tenders, prefs, new Set(['t-4']));
  assert.deepEqual(matched.map((t) => t.uid), ['t-1']);
});

test('renderDigestHtml escapes dynamic content and includes Maria signature and unsubscribe link', () => {
  const html = renderDigestHtml(
    { company_name: 'Acme <Labs>', unsubscribe_token: 'tok123' },
    [
      {
        uid: 't-1',
        slug: 'uk-cloud-1',
        title: 'Cloud <Migration> & AI',
        region: 'UK',
        country_name: 'United Kingdom',
        buyer: { name: 'Cabinet Office' },
        budget: { amount: 250000, currency: 'GBP' },
        deadline_at: '2027-01-15T12:00:00Z',
      },
    ],
    'https://openittenders.com'
  );
  assert.ok(html.includes('Acme &lt;Labs&gt;'));
  assert.ok(html.includes('Cloud &lt;Migration&gt; &amp; AI'));
  assert.ok(html.includes('maria@openittenders.com'));
  assert.ok(html.includes('https://api.openittenders.com/api/unsubscribe?token=tok123'));
});
