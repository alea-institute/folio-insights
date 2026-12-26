import { expect, test } from '@playwright/test';
import { mockApi, task } from './mock-api';

test('the changelog option decides whether the download holds one', async ({ page }) => {
	const calls = await mockApi(page, ({ path }) => {
		if (path.endsWith('/tasks/tree')) return { json: [task('T1', { review_status: 'approved' })] };
		if (path.endsWith('/export/validation')) return { json: { conforms: true, checks: [], markdown: '' } };
	});
	await page.goto('/tasks');
	await expect(page.getByText('Text of T1-1')).toBeAttached();
	await page.keyboard.press('x');
	const dialog = page.getByRole('dialog').filter({ hasText: 'Generate changelog' });
	await dialog.getByRole('checkbox', { name: /Generate changelog/ }).uncheck();
	await dialog.getByRole('button', { name: /^Export/ }).click();
	const bundles = () => calls.filter((c) => c.path.endsWith('/export/bundle')).map((c) => c.body);
	const download = page.waitForEvent('download');
	await dialog.getByRole('button', { name: /^Download/ }).click();
	await download;
	expect(bundles().at(-1)).toEqual({ formats: ['owl', 'ttl'], changelog: false });
});
