import { test, expect, type Page } from '@playwright/test';
import { mockApi, task, writes } from './mock-api';

const settle = (page: Page) => page.waitForTimeout(300);

test('Enter on Keep Corpus keeps the corpus', async ({ page }) => {
	const calls = await mockApi(page);
	await page.goto('/upload');
	const opener = page.getByRole('button', { name: 'Delete Corpus alpha' });
	await opener.focus();
	await page.keyboard.press('Enter');
	const dialog = page.getByRole('alertdialog', { name: 'Delete Corpus' });
	await expect(dialog.getByRole('button', { name: 'Keep Corpus' })).toBeFocused();
	await page.keyboard.press('Enter');
	await expect(dialog).toHaveCount(0);
	await settle(page);
	expect(writes(calls)).toEqual([]);
	await expect(opener).toBeFocused();

	await page.keyboard.press('Enter');
	await dialog.getByRole('button', { name: 'Delete Corpus' }).focus();
	await page.keyboard.press('Enter');
	await expect.poll(() => writes(calls)).toEqual(['DELETE /corpora/alpha']);
});

test('Enter in the name field creates one corpus', async ({ page }) => {
	const calls = await mockApi(page);
	await page.goto('/upload');
	await page.getByRole('button', { name: 'New Corpus' }).click();
	await page.getByLabel('Corpus Name').fill('Gamma');
	await page.keyboard.press('Enter');
	await settle(page);
	expect(writes(calls)).toEqual(['POST /corpora']);
});

test('Enter creates one task, of the chosen type; on Cancel it creates none', async ({ page }) => {
	const calls = await mockApi(page);
	await page.goto('/tasks');
	const dialog = page.getByRole('alertdialog', { name: 'New Task' });
	await page.getByRole('button', { name: 'Create new task' }).click();
	await dialog.getByLabel('Task Name').fill('Depositions');
	await dialog.getByRole('button', { name: 'Cancel' }).focus();
	await page.keyboard.press('Enter');
	await expect(dialog).toHaveCount(0);
	await settle(page);
	expect(writes(calls)).toEqual([]);

	await page.getByRole('button', { name: 'Create new task' }).click();
	await dialog.getByRole('radio', { name: 'Procedural' }).focus();
	await page.keyboard.press('Enter');
	await dialog.getByLabel('Task Name').fill('Depositions');
	await page.keyboard.press('Enter');
	await settle(page);
	expect(writes(calls)).toEqual(['POST /corpus/alpha/tasks']);
	expect(calls.find((c) => c.method === 'POST')!.body).toMatchObject({ label: 'Depositions', is_procedural: true });
});

test('Enter on the export dialog\'s close button exports nothing', async ({ page }) => {
	const calls = await mockApi(page, ({ path }) => path.endsWith('/tasks/tree')
		? { json: [task('T1', { review_status: 'approved' })] } : undefined);
	await page.goto('/tasks');
	await expect(page.getByText('Text of T1-1')).toBeAttached();
	await page.keyboard.press('x');
	await page.getByRole('button', { name: 'Close export dialog' }).focus();
	await page.keyboard.press('Enter');
	await expect(page.getByRole('dialog')).toHaveCount(0);
	await settle(page);
	expect(writes(calls)).toEqual([]);
});
