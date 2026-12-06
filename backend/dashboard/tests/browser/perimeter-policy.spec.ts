import { expect, test } from '@playwright/test';

test.beforeEach(async ({ page, request }, testInfo) => {
  expect((await request.post(`${testInfo.config.metadata.testApiUrl ?? 'http://127.0.0.1:18081'}/__test/reset`)).ok()).toBeTruthy();
  await page.goto('/');
  await page.getByLabel('Email', { exact: true }).fill('owner@example.test');
  await page.getByLabel('Password', { exact: true }).fill('Dashboard-test-pass123');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByText('Live updates connected', { exact: true })).toBeVisible();
});

test('perimeter zones save, reload, clear, and stay within their selected property', async ({ page }) => {
  await page.getByRole('button', { name: 'Perimeter policy', exact: true }).click();
  const input = page.getByLabel('Camera zones', { exact: true });
  const save = page.getByRole('button', { name: 'Save perimeter zones', exact: true });
  await expect(save).toBeEnabled();
  await expect(input).toHaveValue('[]');
  await page.getByRole('button', { name: 'Use example polygon' }).click();
  await save.click();
  await expect(page.getByRole('status').filter({ hasText: 'Perimeter policy saved' })).toBeVisible();
  await page.getByRole('button', { name: 'Live monitoring', exact: true }).click();
  await page.getByRole('button', { name: 'Perimeter policy', exact: true }).click();
  await expect(save).toBeEnabled();
  expect(JSON.parse(await input.inputValue())[0].external_id).toBe('demo-restricted');
  expect(JSON.parse(await input.inputValue())[0].id).toBeUndefined();
  await page.getByRole('button', { name: 'Account menu' }).click();
  await page.getByLabel('Select property').selectOption('2');
  await page.getByRole('button', { name: 'Perimeter policy', exact: true }).click();
  await expect(save).toBeEnabled();
  await expect(input).toHaveValue('[]');
  await page.getByRole('button', { name: 'Account menu' }).click();
  await page.getByLabel('Select property').selectOption('1');
  await page.getByRole('button', { name: 'Perimeter policy', exact: true }).click();
  await expect(save).toBeEnabled();
  expect(JSON.parse(await input.inputValue())).toHaveLength(1);
  await input.fill('[]');
  await save.click();
  await expect(page.getByText('Perimeter policy saved for this camera.', { exact: true })).toBeVisible();
});

test('failed loads cannot overwrite saved zones and invalid edits retain the server policy', async ({ page }) => {
  const path = '**/properties/1/cameras/1/perimeter-zones';
  await page.route(path, route => route.fulfill({ status: 503, json: { error: { message: 'Policy temporarily unavailable' } } }));
  await page.getByRole('button', { name: 'Perimeter policy', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('Policy temporarily unavailable');
  await expect(page.getByRole('button', { name: 'Save perimeter zones', exact: true })).toBeDisabled();
  await page.unroute(path);
  await page.getByRole('button', { name: 'Retry loading perimeter policy' }).click();
  await expect(page.getByRole('button', { name: 'Save perimeter zones', exact: true })).toBeEnabled();
  await page.getByLabel('Camera zones', { exact: true }).fill('not json');
  await page.getByRole('button', { name: 'Save perimeter zones', exact: true }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(page.getByLabel('Camera zones', { exact: true })).toHaveValue('not json');
  await page.getByRole('button', { name: 'Use example polygon' }).click();
  await page.getByRole('button', { name: 'Save perimeter zones', exact: true }).click();
  await expect(page.getByText('Perimeter policy saved for this camera.', { exact: true })).toBeVisible();
});
