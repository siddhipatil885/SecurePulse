import { expect, test } from '@playwright/test';

test('an owner compares the sample camera trace in Incident Replay', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('Email', { exact: true }).fill('owner@example.test');
  await page.getByLabel('Password', { exact: true }).fill('Dashboard-test-pass123');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await page.getByRole('button', { name: 'Incident Replay', exact: true }).click();
  await page.getByRole('button', { name: 'Run replay' }).click();
  await expect(page.getByText('Default policy: 50% confidence, 3 people.')).toBeVisible();
  await expect(page.getByText('MULTIPLE PERSONS · MEDIUM')).toBeVisible();
  await expect(page.getByText('No rule triggered.').first()).toBeVisible();
});
