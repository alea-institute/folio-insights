import { test, expect } from '@playwright/test';
import { mockApi, writes } from './mock-api';

const decisions = [
	{ by: 'Approve button', act: { button: 'Approve' }, status: 'approved' },
	{ by: 'Reject button', act: { button: 'Reject' }, status: 'rejected' },
	{ by: 'A key', act: { key: 'a' }, status: 'approved' },
	{ by: 'R key', act: { key: 'r' }, status: 'rejected' },
];

for (const { by, act, status } of decisions) {
	test(`the ${by} records its decision in the selected corpus`, async ({ page }) => {
		const calls = await mockApi(page);
		await page.goto('/review');
		await expect(page.getByText('Text of A-1')).toBeVisible();
		if (act.button) await page.getByRole('button', { name: act.button, exact: true }).click();
		else await page.keyboard.press(act.key!);
		await expect.poll(() => writes(calls)).toEqual(['POST /units/A-1/review?corpus=alpha']);
		expect(calls.find((c) => c.method === 'POST')!.body.status).toBe(status);
	});
}

test('an edit and Approve All go to the selected corpus', async ({ page }) => {
	const calls = await mockApi(page);
	await page.goto('/review');
	await expect(page.getByText('Text of A-1')).toBeVisible();
	await page.keyboard.press('e');
	await page.getByRole('textbox', { name: 'Edit knowledge unit text' }).fill('Better text');
	await page.keyboard.press('Control+Enter');
	await expect.poll(() => writes(calls)).toEqual(['POST /units/A-1/review?corpus=alpha']);
	await page.getByRole('button', { name: 'Approve All', exact: true }).click();
	await expect.poll(() => writes(calls)[1]).toBe('POST /units/bulk-approve?corpus=alpha');
});
