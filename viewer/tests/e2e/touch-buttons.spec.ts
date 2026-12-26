import { expect, test } from '@playwright/test';
import { mockApi } from './mock-api';

const names = ['Delete Corpus beta', 'Remove alpha.md'];

test('delete and remove buttons show on hover', async ({ page }) => {
	await mockApi(page);
	await page.goto('/upload');
	for (const name of names) {
		const button = page.getByRole('button', { name });
		await expect(button).toHaveCSS('opacity', '0');
		await button.hover();
		await expect(button).toHaveCSS('opacity', '1');
	}
});

test.describe('on a touch screen', () => {
	test.use({ hasTouch: true, isMobile: true });

	test('delete and remove buttons show without hover, large enough to tap', async ({ page }) => {
		await mockApi(page);
		await page.goto('/upload');
		for (const name of names) {
			const button = page.getByRole('button', { name });
			await expect(button).toHaveCSS('opacity', '1');
			expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44);
		}
	});
});
