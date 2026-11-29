import { expect, test } from '@playwright/test';
import { mkdir } from 'node:fs/promises';

test('capture app screens for acceptance review', async ({ page, request }, testInfo) => {
  expect((await request.post(`${testInfo.config.metadata.testApiUrl ?? 'http://127.0.0.1:18081'}/__test/reset`)).ok()).toBeTruthy();
  const folder = './playwright-report/screenshots';
  await mkdir(folder, { recursive: true });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
  await page.screenshot({ path: `${folder}/${testInfo.project.name}-01-sign-in.png`, fullPage: true });
  await page.getByLabel('Email', { exact: true }).fill('owner@example.test');
  await page.getByLabel('Password', { exact: true }).fill('Dashboard-test-pass123');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByText('Live updates connected', { exact: true })).toBeVisible();
  await page.screenshot({ path: `${folder}/${testInfo.project.name}-02-monitoring.png`, fullPage: true });
  await page.getByRole('button', { name: /^Incidents \(/ }).click();
  await page.getByRole('button', { name: /#1 · NORTH INTRUSION/ }).click();
  await expect(page.getByRole('heading', { name: 'Camera incident #1', exact: true })).toBeVisible();
  await page.screenshot({ path: `${folder}/${testInfo.project.name}-03-incident.png`, fullPage: true });
  await page.getByRole('button', { name: 'Offer assignment', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Cancel assignment', exact: true })).toBeVisible();
  await page.screenshot({ path: `${folder}/${testInfo.project.name}-04-dispatch.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  for (const name of ['Source', 'Status', 'Severity']) {
    const bounds = await page.getByRole('combobox', { name, exact: true }).boundingBox();
    expect(bounds?.width).toBeGreaterThanOrEqual(150);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: `${folder}/${testInfo.project.name}-05-narrow-dashboard.png`, fullPage: true });
});
