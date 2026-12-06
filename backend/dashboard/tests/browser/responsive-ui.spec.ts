import { expect, test } from '@playwright/test';

for (const viewport of [
  { width: 375, height: 812 }, { width: 768, height: 1024 },
  { width: 1440, height: 1000 }, { width: 812, height: 375 },
]) {
  test(`workspace remains usable at ${viewport.width}x${viewport.height}`, async ({ page, request }, testInfo) => {
    expect((await request.post(`${testInfo.config.metadata.testApiUrl ?? 'http://127.0.0.1:18081'}/__test/reset`)).ok()).toBeTruthy();
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
    expect(await fits()).toBe(true);
    await page.getByLabel('Email', { exact: true }).fill('owner@example.test');
    await page.getByLabel('Password', { exact: true }).fill('Dashboard-test-pass123');
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    const header = page.getByRole('banner');
    await expect(header).toHaveCount(1);
    await expect(header.getByText('SecurePulse', { exact: true })).toBeVisible();
    await expect(header.getByRole('heading', { name: 'North residence' })).toBeVisible();
    await expect(header.getByText('Live updates connected', { exact: true })).toBeVisible();
    await expect(header.getByRole('combobox', { name: 'Language' })).toBeVisible();
    expect(await fits()).toBe(true);
    const menu = header.getByRole('button', { name: 'Account menu' });
    const property = page.getByRole('combobox', { name: 'Select property' });
    await expect(menu).toHaveAttribute('aria-expanded', 'false');
    await expect(property).toBeHidden();
    await menu.press('Enter');
    await expect(property).toBeVisible();
    expect(await fits()).toBe(true);
    await property.press('Escape');
    await expect(menu).toBeFocused();
    await expect(property).toBeHidden();
    await menu.click();
    await page.mouse.click(4, 8);
    await expect(property).toBeHidden();
    await page.screenshot({ path: testInfo.outputPath('monitoring.png'), fullPage: true });
    await page.getByRole('link', { name: 'Skip to workspace' }).focus();
    await expect(page.getByRole('link', { name: 'Skip to workspace' })).toBeInViewport();
    await page.keyboard.press('Enter');
    await expect(page.locator('#workspace-content')).toBeFocused();
    await page.getByRole('button', { name: /^Incidents \(/ }).click();
    await expect(page.getByRole('heading', { name: 'Incident history' })).toBeVisible();
    expect(await fits()).toBe(true);
    await page.getByRole('combobox', { name: 'Source', exact: true }).selectOption('reporter');
    await expect(page.getByText('No incidents match these filters.')).toBeVisible();
  });
}
