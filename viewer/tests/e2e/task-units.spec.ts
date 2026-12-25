import { test, expect } from '@playwright/test';
import { mockApi, unit, writes } from './mock-api';

test('a group\'s Approve All approves its undecided high-confidence units', async ({ page }) => {
	const status: Record<string, string> = { new: 'unreviewed', no: 'rejected', mine: 'edited', weak: 'unreviewed' };
	const calls = await mockApi(page, ({ path, body }) => {
		if (path.endsWith('/tasks/T1/units')) {
			return { json: Object.entries(status).map(([id, review_status]) =>
				unit(id, { review_status, confidence: id === 'weak' ? 0.4 : 0.9 })) };
		}
		if (path === '/units/bulk-approve') {
			for (const id of body.unit_ids) status[id] = 'approved';
			return { json: { approved_count: body.unit_ids.length, unit_ids: body.unit_ids } };
		}
	});
	await page.goto('/tasks');
	const card = page.getByRole('listitem').filter({ hasText: 'Text of new' });
	await expect(card).toBeAttached();
	await page.getByRole('button', { name: 'Approve All', exact: true }).dispatchEvent('click');

	await expect(page.getByRole('status')).toHaveText('1 unit approved');
	expect(writes(calls)).toEqual(['POST /units/bulk-approve?corpus=alpha']);
	expect(calls.find((c) => c.method === 'POST')!.body.unit_ids).toEqual(['new']);
	await expect(card).toHaveAttribute('style', /highlight-confirmed/);
});

test('a refused group approval is explained', async ({ page }) => {
	await mockApi(page, ({ method }) => method === 'GET' ? undefined : { status: 500, json: {} });
	await page.goto('/tasks');
	await page.getByRole('button', { name: 'Approve All', exact: true }).first().dispatchEvent('click');
	await expect(page.getByRole('alert')).toContainText('Units not approved. Server error (500). Try again.');
});
