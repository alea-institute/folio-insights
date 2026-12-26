import { expect, test } from '@playwright/test';
import { mockApi, writes } from './mock-api';

const failed = { status: 500, json: { detail: 'x' } };

for (const [when, answer] of [
	['while the list loads', { json: [], delay: 4000 }],
	['after the list failed to load', failed],
] as const) {
	test(`no key decides a unit that left the screen ${when}`, async ({ page }) => {
		const calls = await mockApi(page, ({ path, query }) =>
			path === '/units' && query.get('concept_iri') === 'B' ? answer : undefined);
		await page.goto('/review');
		await expect(page.getByText('Text of A-1', { exact: true })).toBeAttached();
		await page.getByRole('treeitem', { name: /Concept B/ }).click();
		await expect(page.getByText('Text of A-1', { exact: true })).toHaveCount(0);
		if (answer === failed) await expect(page.getByRole('alert')).toContainText('Units not loaded. Server error (500). Try again.');
		await page.keyboard.press('a');
		await page.keyboard.press('r');
		await page.waitForTimeout(300);
		expect(writes(calls)).toEqual([]);
	});
}

for (const [path, lost, message] of [
	['/review', '/tree', 'Concepts not loaded.'],
	['/tasks', '/tasks/tree', 'Tasks not loaded.'],
	['/tasks', '/units', 'Units not loaded.'],
]) {
	test(`${path} says so when ${lost} fails, not that there is nothing`, async ({ page }) => {
		await mockApi(page, (call) => call.path.endsWith(lost) ? failed : undefined);
		await page.goto(path);
		await expect(page.getByRole('alert')).toContainText(`${message} Server error (500). Try again.`);
	});
}
