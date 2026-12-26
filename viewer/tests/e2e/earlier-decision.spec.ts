import { expect, test } from '@playwright/test';
import { mockApi, unit } from './mock-api';

const earlier = {
	text: 'Old wording.', status: 'rejected', edited_text: null, note: 'Too broad.',
	reviewed_at: '2026-12-01T10:00:00+00:00',
};

for (const { page: where, path } of [
	{ page: 'review', path: '/review' },
	{ page: 'tasks', path: '/tasks' },
]) {
	test(`a changed unit shows its earlier decision on the ${where} page`, async ({ page }) => {
		await mockApi(page, (call) => {
			const units = [unit('new', { text: 'New wording.', earlier_decision: earlier }), unit('same')];
			return call.path === '/units' || call.path.endsWith('/units') ? { json: units } : undefined;
		});
		await page.goto(path);
		const card = page.getByRole('listitem').filter({ hasText: 'New wording.' });
		const note = card.getByRole('note', { name: 'Earlier decision' });
		await expect(note).toContainText('Source text changed. Earlier decision: Rejected, ');
		await expect(note).toContainText('Old wording.');
		await expect(note).toContainText('Too broad.');
		await expect(page.getByRole('note')).toHaveCount(1);
		if (where === 'review') { // a decision settles it
			await card.getByRole('button', { name: 'Reject' }).click();
			await expect(note).toHaveCount(0);
		}
	});
}
