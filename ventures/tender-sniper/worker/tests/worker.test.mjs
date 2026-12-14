import assert from 'node:assert/strict';
import test from 'node:test';
import {
  classifyContractVehicle,
  constantTimeEqual,
  escapeHtml,
  evaluateTenderReadiness,
  hashPassword,
  hmacSha256Hex,
  isSafeWebhookUrl,
  isValidSocialStatus,
  matchTendersForPrefs,
  pickRandomSocialCandidate,
  renderDigestHtml,
  verifyPassword,
} from '../src/index.js';

test('PBKDF2 password hashing and verification', async () => {
  const hash = await hashPassword('CorrectHorseBattery99');
  assert.ok(hash.startsWith('pbkdf2_sha256$100000$'));
  assert.equal(await verifyPassword('CorrectHorseBattery99', hash), true);
  assert.equal(await verifyPassword('WrongPassword', hash), false);
});

test('constantTimeEqual, escapeHtml, hmacSha256Hex, and SSRF webhook guard', async () => {
  assert.equal(constantTimeEqual('abc123', 'abc123'), true);
  assert.equal(constantTimeEqual('abc123', 'abc124'), false);
  assert.equal(escapeHtml('<script>"alert&\'x\'</script>'), '&lt;script&gt;&quot;alert&amp;&#39;x&#39;&lt;/script&gt;');
  const sig = await hmacSha256Hex('secret', 'payload');
  assert.equal(sig.length, 64);
  assert.equal(isSafeWebhookUrl('https://hooks.slack.com/services/T123/B123/xyz'), true);
  assert.equal(isSafeWebhookUrl('http://hooks.slack.com/test'), false);
  assert.equal(isSafeWebhookUrl('https://localhost/hook'), false);
  assert.equal(isSafeWebhookUrl('https://127.0.0.1/hook'), false);
});

test('matchTendersForPrefs enforces timestamp watermark sinceIso', () => {
  const futureDate = new Date(Date.now() + 1000 * 60 * 60 * 24 * 25).toISOString();
  const tenders = [
    {
      uid: 'old-1',
      slug: 'uk-old',
      title: 'Cloud Migration Old',
      summary: 'Already sent yesterday',
      region: 'UK',
      country_code: 'GB',
      first_seen_at: '2026-12-12T06:00:00Z',
      budget: { amount: 250000, currency: 'GBP', amount_eur: 295000 },
      deadline_at: futureDate,
      taxonomy: { categories: ['cloud-infra'] },
      fit_score: 90,
    },
    {
      uid: 'new-1',
      slug: 'uk-new',
      title: 'Cloud & AI Platform Fresh',
      summary: 'Published after watermark',
      region: 'UK',
      country_code: 'GB',
      first_seen_at: '2026-12-13T07:00:00Z',
      budget: { amount: 250000, currency: 'GBP', amount_eur: 295000 },
      deadline_at: futureDate,
      taxonomy: { categories: ['cloud-infra', 'ai-ml'] },
      fit_score: 92,
    },
  ];
  const prefs = { target_markets: ['UK'], categories: ['cloud-infra'], min_value_eur: 100000, min_lead_days: 14 };
  const matched = matchTendersForPrefs(tenders, prefs, '2026-12-13T06:00:00Z');
  assert.deepEqual(matched.map((t) => t.uid), ['new-1']);
});

test('evaluateTenderReadiness detects GO vs NO_GO_BLOCKER against business profile and credentials', () => {
  const futureDate = new Date(Date.now() + 1000 * 60 * 60 * 24 * 25).toISOString();
  const tender = {
    uid: 't-1',
    title: 'Cloud Security Operations Platform (ISO 27001 & Cyber Essentials)',
    summary: 'Direct RFP requiring ISO 27001 and Cyber Essentials.',
    region: 'UK',
    country_code: 'GB',
    budget: { amount: 300000, currency: 'GBP', amount_eur: 354000 },
    deadline_at: futureDate,
  };
  assert.equal(classifyContractVehicle(tender), 'Direct Open Tender (RFP / RFT)');

  const bp = { annual_revenue_band: '2m-10m', entity_countries: ['UK'], open_to_consortium: true };
  const goRes = evaluateTenderReadiness(tender, { min_lead_days: 14 }, bp, [
    { slug: 'iso-27001-information-security', label: 'ISO 27001' },
    { slug: 'cyber-essentials-plus', label: 'Cyber Essentials Plus' },
  ]);
  assert.equal(goRes.verdict, 'GO');
  assert.equal(goRes.missing_credentials.length, 0);

  const blockerRes = evaluateTenderReadiness(tender, { min_lead_days: 14 }, bp, []);
  assert.equal(blockerRes.verdict, 'NO_GO_BLOCKER');
  assert.ok(blockerRes.missing_credentials.includes('ISO 27001'));
});

test('renderDigestHtml uses root domain openittenders.com links (no api subdomain)', () => {
  const html = renderDigestHtml(
    { company_name: 'Acme <Labs>', unsubscribe_token: 'tok123' },
    [
      {
        uid: 't-1',
        slug: 'uk-cloud-1',
        title: 'Cloud & AI Platform',
        region: 'UK',
        country_name: 'United Kingdom',
        buyer: { name: 'Cabinet Office' },
        budget: { amount: 250000, currency: 'GBP' },
        deadline_at: '2027-01-15T12:00:00Z',
      },
    ],
    'https://openittenders.com'
  );
  assert.ok(html.includes('https://openittenders.com/api/unsubscribe?token=tok123'));
  assert.ok(!html.includes('api.openittenders.com'));
});

test('social_status validation and random candidate picker', () => {
  assert.equal(isValidSocialStatus(null), true);
  assert.equal(isValidSocialStatus('pending_review'), true);
  assert.equal(isValidSocialStatus('approved'), true);
  assert.equal(isValidSocialStatus('published'), true);
  assert.equal(isValidSocialStatus('rejected'), true);
  assert.equal(isValidSocialStatus('bogus'), false);

  assert.equal(pickRandomSocialCandidate([]), null);
  const rows = [{ slug: 'a' }, { slug: 'b' }, { slug: 'c' }];
  assert.deepEqual(pickRandomSocialCandidate(rows, () => 0.0), { slug: 'a' });
  assert.deepEqual(pickRandomSocialCandidate(rows, () => 0.99), { slug: 'c' });
});

