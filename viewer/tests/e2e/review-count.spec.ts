import { test, expect } from '@playwright/test';
import { mockApi, unit } from './mock-api';

test('the header counts every reviewed unit', async ({ page }, testInfo) => {
	await mockApi(page, (call) => call.path === '/review/stats'
		? { json: { total: 10, approved: 2, rejected: 3, edited: 1, unreviewed: 4, by_confidence: { high: 10, medium: 0, low: 0 } } }
		: undefined);
	await page.goto('/review');
	await expect(page.getByText('6/10 units reviewed')).toBeVisible();
	await page.screenshot({ path: testInfo.outputPath('count.png') });
});

test('the status filter can show edited units', async ({ page }, testInfo) => {
	await mockApi(page, (call) => call.path.endsWith('/tasks/T1/units')
		? { json: [unit('one'), unit('two', { review_status: 'edited', edited_text: 'Better two' })] }
		: undefined);
	await page.goto('/tasks');
	await expect(page.getByRole('listitem').filter({ hasText: 'Text of one' })).toBeAttached();
	await page.getByRole('group', { name: 'Review status filter' }).getByRole('checkbox', { name: 'Edited' }).click();
	await expect(page.getByRole('listitem').filter({ hasText: 'Better two' })).toBeAttached();
	await expect(page.getByRole('listitem').filter({ hasText: 'Text of one' })).toHaveCount(0);
	await page.screenshot({ path: testInfo.outputPath('edited.png') });
});
