import { test, expect } from '@playwright/test';
import { mockApi } from './mock-api';

for (const { path, ready, wide, press } of [
	{ path: '/review', ready: 'Text of A-1', wide: '.pane-detail', press: ['Approve', 'Skip', 'Approve All'] },
	{ path: '/tasks', ready: 'Text of T1-1', wide: '.pane-detail', press: ['New Task', 'Approve All'] },
	{ path: '/upload', ready: 'alpha.md', wide: '.upload-main', press: ['Process Corpus', '+ New Corpus'] },
]) {
	test(`${path}: every pane fits the screen and its buttons can be pressed`, async ({ page }, testInfo) => {
		await mockApi(page);
		await page.goto(path);
		await expect(page.getByText(ready, { exact: true })).toBeVisible();
		await page.screenshot({ path: testInfo.outputPath('layout.png') });

		const { width } = page.viewportSize()!;
		const pane = (await page.locator(wide).boundingBox())!;
		expect(pane.width).toBeGreaterThan(Math.min(width, 600) * 0.95);
		expect(pane.x + pane.width).toBeLessThanOrEqual(width + 1);
		expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
		const sideways = await page.locator(`${wide}, .main-content`).evaluateAll((els) =>
			els.map((el) => el.scrollWidth - el.clientWidth));
		expect(Math.max(...sideways)).toBeLessThanOrEqual(0);
		for (const name of press) {
			await page.locator('.main-content button', { hasText: new RegExp(`^\\s*${name.replace('+', '\\+')}\\s*$`) })
				.first().click({ trial: true, timeout: 3000 });
		}
	});
}
