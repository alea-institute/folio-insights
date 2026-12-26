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

test('each filter chip shows the units it names', async ({ page }) => {
	const calls = await mockApi(page, ({ path }) => {
		if (path.endsWith('/tasks/T1/units')) {
			return { json: [
				unit('plain', { unit_type: 'advice' }), unit('stray', { is_orphan: true }),
				unit('local', { is_jurisdiction_sensitive: true }), unit('disputed'), unit('settled'),
			] };
		}
		if (path.endsWith('/contradictions')) {
			return { json: [['disputed', null], ['settled', 'keep_both']].map(([id, resolution], i) => ({
				id: i, task_id: 'T1', unit_id_a: id, unit_id_b: 'elsewhere', nli_score: 0.9,
				contradiction_type: 'full', resolution, resolved_text: null, resolver_note: '' })) };
		}
	});
	await page.goto('/tasks');
	const shown = page.locator('.unit-text');
	await expect(shown).toHaveCount(5);
	const chip = (name: string) => page.getByRole('checkbox', { name, exact: true });
	const expectUnits = (...ids: string[]) => expect(shown).toHaveText(ids.map((id) => `Text of ${id}`));

	await chip('Orphans').click();
	await expectUnits('stray');
	await chip('Contradictions').click(); // two flags: units with either
	await expectUnits('stray', 'disputed');
	await chip('Orphans').click();
	await chip('Contradictions').click();
	await chip('Jurisdiction').click();
	await expectUnits('local');
	await chip('Jurisdiction').click();
	await chip('Best Practices').click();
	await expectUnits('plain');
	await expect(page.getByRole('heading', { name: 'Best Practices' })).toBeVisible();

	await chip('Orphans').click();
	await expect(shown).toHaveCount(0);
	await expect(page.getByText('No units match the current filters.')).toBeVisible();
	await chip('Best Practices').click();
	await chip('Citations').click();
	await expect(page.getByText('No units match the current filters.')).toBeVisible();
	expect(writes(calls)).toEqual([]);
});

test('Approve All leaves the units a filter hides alone', async ({ page }) => {
	const calls = await mockApi(page, ({ path, body }) => {
		if (path.endsWith('/tasks/T1/units')) return { json: [unit('stray', { is_orphan: true }), unit('hidden')] };
		if (path === '/units/bulk-approve') return { json: { approved_count: 1, unit_ids: body.unit_ids } };
	});
	await page.goto('/tasks');
	await expect(page.locator('.unit-text')).toHaveCount(2);
	await page.getByRole('checkbox', { name: 'Orphans' }).click();
	await page.getByRole('button', { name: 'Approve All', exact: true }).dispatchEvent('click');
	await expect(page.getByRole('status')).toHaveText('1 unit approved');
	expect(calls.find((c) => c.method === 'POST')!.body.unit_ids).toEqual(['stray']);
});

test('a collapsed group offers no Approve All', async ({ page }) => {
	await mockApi(page);
	await page.goto('/tasks');
	const button = page.getByRole('button', { name: 'Approve All', exact: true });
	await expect(button).toHaveCount(2);
	const heading = page.getByRole('heading', { name: 'Principles' });
	await heading.click();
	await expect(button).toHaveCount(1);
	await heading.click();
	await expect(button).toHaveCount(2);
});

test('Approve All shows on keyboard focus, and Enter or Space approves', async ({ page }) => {
	const calls = await mockApi(page);
	await page.goto('/tasks');
	const heading = page.getByRole('heading', { name: 'Principles' });
	const button = heading.getByRole('button', { name: 'Approve All' });
	await expect(button).toHaveCSS('opacity', '0');
	await heading.focus();
	await expect(button).toHaveCSS('opacity', '1');
	for (const [i, key] of ['Enter', 'Space'].entries()) {
		await page.keyboard.press('Tab');
		await expect(button).toBeFocused();
		await expect(button).toHaveCSS('opacity', '1');
		await page.keyboard.press(key);
		await expect.poll(() => writes(calls).length).toBe(i + 1);
		await expect(page.getByText('Text of T1-1')).toBeVisible(); // the group stays open
		await heading.focus();
	}
	expect(calls.filter((c) => c.method !== 'GET').map((c) => c.path)).toEqual(['/units/bulk-approve', '/units/bulk-approve']);
});

test.describe('on a touch screen', () => {
	test.use({ hasTouch: true, isMobile: true });

	test('Approve All shows without hover and takes a tap', async ({ page }) => {
		const calls = await mockApi(page);
		await page.goto('/tasks');
		const button = page.getByRole('button', { name: 'Approve All', exact: true }).first();
		await expect(button).toHaveCSS('opacity', '1');
		expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(24);
		await button.tap();
		await expect.poll(() => calls.filter((c) => c.method !== 'GET').map((c) => c.path)).toEqual(['/units/bulk-approve']);
	});
});
