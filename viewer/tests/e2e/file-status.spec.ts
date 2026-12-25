import { test, expect } from '@playwright/test';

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
