import { test, expect } from '@playwright/test';
import { mockApi, task } from './mock-api';

test('the Tasks page shows the task tree and units the API returns', async ({ page }, testInfo) => {
	const errors: string[] = [];
	page.on('pageerror', (e) => errors.push(e.message));
	await mockApi(page, ({ path }) => path.endsWith('/tasks/tree') ? { json: [
		task('T1', { review_status: 'approved', children: [
			task('T1a', { review_status: 'rejected', children: [task('T1b', { review_status: 'edited' })] })] }),
		task('T2'),
	] } : undefined);
	await page.goto('/tasks');

	const tree = page.getByRole('tree', { name: 'Task hierarchy tree' });
	await expect(tree.getByText(/^Task T/)).toHaveText(['Task T1', 'Task T1a', 'Task T1b', 'Task T2']);
	const mark = (id: string) => tree.getByRole('treeitem')
		.filter({ has: page.getByText(`Task ${id}`, { exact: true }) }).locator('.review-indicator circle').last();
	for (const [id, fill] of [['T1', 'var(--green)'], ['T1a', 'var(--red)'], ['T1b', 'var(--green)'], ['T2', 'none']]) {
		await expect(mark(id)).toHaveAttribute('fill', fill);
	}

	await expect(page.getByRole('heading', { name: 'Task T1', exact: true })).toBeVisible();
	// The API stores no confidence for a task, so the page must not claim 0%.
	await expect(page.getByTitle('Confidence: 0%')).toHaveCount(0);
	await expect(page.getByRole('heading', { level: 3 })).toHaveText([/Principles\s*\(2\)/, /Pitfalls\s*\(1\)/]);
	await expect(page.getByRole('listitem').filter({ hasText: 'Text of T1-' })).toHaveCount(3);
	await page.screenshot({ path: testInfo.outputPath('tasks.png') });

	await page.keyboard.press('j');
	await expect(page.getByRole('heading', { name: 'Task T1a', exact: true })).toBeVisible();
	expect(errors).toEqual([]);
});
