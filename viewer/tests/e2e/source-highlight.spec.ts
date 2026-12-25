import { test, expect } from '@playwright/test';
import { mockApi } from './mock-api';

test('the highlighted source text is as readable as the text around it', async ({ page }, testInfo) => {
	await mockApi(page);
	await page.goto('/review');
	const mark = page.locator('mark.highlight');
	await expect(mark).toBeVisible();
	await page.screenshot({ path: testInfo.outputPath('highlight.png') });
	const colors = await mark.evaluate((el) =>
		[el, el.parentElement!].map((node) => getComputedStyle(node).color));
	expect(colors[0]).toBe(colors[1]);
});
