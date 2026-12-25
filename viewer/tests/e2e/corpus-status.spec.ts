import { test, expect } from '@playwright/test';

const corpora = [
	['processing', 'Processing...'],
	['failed', 'Processing failed'],
	['cancelled', 'Processing cancelled'],
	['needs_credentials', 'Paused: needs your API key'],
	['budget_exhausted', 'Paused: reached its spend cap'],
].map(([status, label]) => ({ status, label }));

test('the corpus list names every job state the API reports', async ({ page }, testInfo) => {
	await page.route('**/*', async (route) => {
		const url = new URL(route.request().url());
		if (url.origin !== 'http://127.0.0.1:4173') return route.abort();
		if (!url.pathname.startsWith('/api/')) return route.continue();
		if (url.pathname.endsWith('/corpora')) {
			return route.fulfill({
				json: corpora.map(({ status }) => ({
					id: status, name: `Corpus ${status}`, file_count: 1, processing_status: status,
					last_processed: null, created_at: '2026-01-01T00:00:00+00:00',
				})),
			});
		}
		return route.fulfill({ json: [] });
	});
	await page.goto('/upload');
	const list = page.getByRole('listbox', { name: 'Corpus list' });
	for (const { status, label } of corpora) {
		await expect(list.getByRole('option').filter({ hasText: `Corpus ${status}` })).toContainText(label);
	}
	await page.screenshot({ path: testInfo.outputPath('corpus-status.png') });
});
