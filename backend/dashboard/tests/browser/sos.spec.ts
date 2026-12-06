import { expect, test } from '@playwright/test';
test.beforeEach(async ({ request }, testInfo) => { expect((await request.post(`${testInfo.config.metadata.testApiUrl ?? 'http://127.0.0.1:18081'}/__test/reset`)).ok()).toBeTruthy(); });
test('owner saves shop, sends one-tap SOS, adds evidence and revokes a physical button', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('Email', { exact: true }).fill('owner@example.test');
  await page.getByLabel('Password', { exact: true }).fill('Dashboard-test-pass123');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('button', { name: 'SOS — dispatch to shop' })).toBeDisabled();
  await page.getByRole('button', { name: 'Account menu' }).click();
  await page.getByRole('button', { name: 'Edit shop location' }).click();
  await page.getByLabel('Shop latitude').fill('18.52'); await page.getByLabel('Shop longitude').fill('73.85');
  await page.getByRole('button', { name: 'Save property' }).click();
  const marshalLogin = await page.request.post('/api/v1/auth/login', {
    data: { email: 'marshal@example.test', password: 'Dashboard-test-pass123' },
  });
  expect(marshalLogin.ok()).toBeTruthy();
  const { access_token } = await marshalLogin.json();
  const availability = await page.request.put('/api/v1/dispatch/marshal/availability', {
    headers: { Authorization: `Bearer ${access_token}` },
    data: {
      property_id: 1, on_duty: true, available: true,
      latitude: 18.5201, longitude: 73.8501, accuracy_m: 10, captured_at: new Date().toISOString(),
    },
  });
  expect(availability.ok()).toBeTruthy();
  await page.getByRole('button', { name: 'SOS — dispatch to shop' }).click();
  await expect(page.getByLabel('Emergency SOS')).toContainText('Dispatch status: OFFERED');
  await page.getByLabel('Attach SOS evidence').setInputFiles({ name: 'proof.jpg', mimeType: 'image/jpeg', buffer: Buffer.from([255, 216, 255, 217]) });
  await expect(page.getByLabel('Emergency SOS')).toContainText('Evidence attached to SOS');
  await page.getByText('Physical panic buttons', { exact: true }).click();
  await page.getByRole('button', { name: 'Register panic button' }).click();
  await expect(page.getByLabel('Emergency SOS')).toContainText('It is shown once.');
  await page.getByRole('button', { name: 'Hide credential' }).click();
  await page.getByRole('button', { name: 'Revoke Shop panic button' }).click();
  await expect(page.getByRole('button', { name: 'Revoke Shop panic button' })).toHaveCount(0);
  await page.getByRole('button', { name: /^Incidents/ }).click();
  await expect(page.getByRole('button', { name: /SOS/ }).last()).toBeVisible();
});
