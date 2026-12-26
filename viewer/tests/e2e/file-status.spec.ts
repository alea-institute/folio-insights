import { test, expect } from '@playwright/test';
import { corpus, mockApi } from './mock-api';

test('the file list says what the last run did with each file', async ({ page }, testInfo) => {
	const file = (filename: string, status: string, error: string | null = null) =>
		({ filename, size_bytes: 2048, format: filename.split('.').pop(), status, error });
	await page.route('**/*', async (route) => {
		const url = new URL(route.request().url());
		if (url.origin !== 'http://127.0.0.1:4173') return route.abort();
		if (!url.pathname.startsWith('/api/')) return route.continue();
		if (url.pathname.endsWith('/corpora')) {
			return route.fulfill({ json: [{
				id: 'matter', name: 'Matter', file_count: 3, processing_status: 'completed',
				last_processed: '2026-01-02T00:00:00+00:00', created_at: '2026-01-01T00:00:00+00:00',
			}] });
		}
		return route.fulfill({ json: url.pathname.endsWith('/files') ? [
			file('exhibits/contract.docx', 'complete'),
			file('exhibits/scan.pdf', 'error', 'no text could be read'),
			file('new.md', 'pending'),
		] : [] });
	});
	await page.goto('/upload');
	const row = (name: string) => page.getByRole('listitem').filter({ hasText: name });
	await expect(row('contract.docx').getByRole('img', { name: 'Status: Processed' })).toBeAttached();
	await expect(row('scan.pdf').getByRole('img', { name: 'Status: Not read' })).toBeAttached();
	await expect(row('scan.pdf')).toContainText('Not read: no text could be read');
	await expect(row('new.md').getByRole('img', { name: 'Status: Not processed' })).toBeAttached();
	await page.screenshot({ path: testInfo.outputPath('files.png') });
});

test('Remove deletes the file on the server, once confirmed', async ({ page }) => {
	const name = 'smith & co/notes #1.md';
	let status = 409;
	let there = true;
	const calls = await mockApi(page, ({ method, path }) => {
		if (method === 'DELETE') {
			there = status !== 204;
			return { status, json: { detail: 'The corpus is being processed' } };
		}
		if (path.endsWith('/files')) return { json: there ? [{ filename: name, size_bytes: 1, format: 'md' }] : [] };
	});
	await page.goto('/upload');
	const remove = page.getByRole('button', { name: `Remove ${name}` });
	const deletes = () => calls.filter((c) => c.method === 'DELETE').map((c) => c.path);

	await remove.focus();
	await page.keyboard.press('Enter');
	await page.getByRole('button', { name: 'Keep File' }).click();
	expect(deletes()).toEqual([]);

	await remove.focus();
	await page.keyboard.press('Enter');
	const dialog = page.getByRole('alertdialog', { name: `Remove ${name}` });
	await dialog.getByRole('button', { name: 'Remove File' }).click();
	await expect(dialog).toContainText('File not removed. The corpus is being processed.');
	await expect(remove).toBeAttached();

	status = 204;
	await dialog.getByRole('button', { name: 'Remove File' }).click();
	await expect(dialog).toHaveCount(0);
	await expect(page.getByText('No documents yet')).toBeVisible();
	expect(new Set(deletes())).toEqual(new Set(['/corpora/alpha/files/smith%20%26%20co/notes%20%231.md']));
});

for (const [when, state, canProcess] of [
	['a processed corpus', { processing_status: 'completed' }, true],
	['a corpus whose last run failed', { processing_status: 'failed', last_processed: '2026-01-01T00:00:00Z' }, true],
	['a corpus never processed', { processing_status: 'not_processed' }, false],
] as const) {
	test(`with its last file removed, ${when} ${canProcess ? 'can' : 'cannot'} be processed`, async ({ page }) => {
		let there = true;
		await mockApi(page, ({ method, path }) => {
			if (method === 'DELETE') {
				there = false;
				return { status: 204, json: null };
			}
			if (path === '/corpora') return { json: [corpus('alpha', state)] };
			if (path.endsWith('/job')) return { status: 404, json: { detail: 'No job' } };
			if (path.endsWith('/files')) return { json: there ? [{ filename: 'a.md', size_bytes: 1, format: 'md' }] : [] };
		});
		await page.goto('/upload');
		await page.getByRole('button', { name: 'Remove a.md' }).focus();
		await page.keyboard.press('Enter');
		await page.getByRole('button', { name: 'Remove File' }).click();
		await expect(page.getByText('No documents yet')).toBeVisible();
		await expect(page.getByRole('button', { name: 'Process Corpus' })).toBeEnabled({ enabled: canProcess });
	});
}
