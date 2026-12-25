import { test, expect } from '@playwright/test';

test('an approved unit shows the text the reviewer edited', async ({ page }) => {
	const unit = {
		id: 'u1', text: 'Machine text', original_span: { start: 0, end: 3, source_file: 'a.md' },
		unit_type: 'principle', source_file: 'a.md', source_section: [], folio_tags: [],
		surprise_score: 0.1, confidence: 0.9, content_hash: 'h', review_status: 'approved',
		edited_text: 'Reviewer text', reviewer_note: '', reviewed_at: null,
	};
	const answers: Record<string, unknown> = {
		'/corpora': [{ id: 'c', name: 'C' }],
		'/tree': [{ iri: 'A', label: 'Concept A', branch: '', unit_count: 1, children: [] }],
		'/units': [unit],
		'/review/stats': { total: 1, approved: 1, by_confidence: { high: 1, medium: 0, low: 0 } },
		'/source': { found: false, file_path: 'a.md', section_breadcrumb: '', text: '' },
	};
	await page.route('**/*', async (route) => {
		const url = new URL(route.request().url());
		if (url.origin !== 'http://127.0.0.1:4173') return route.abort();
		if (!url.pathname.startsWith('/api/')) return route.continue();
		return route.fulfill({ json: answers[url.pathname.replace('/api/v1', '')] ?? [] });
	});
	await page.goto('/review');
	await expect(page.getByRole('listitem')).toContainText('Reviewer text');
	await expect(page.getByText('Machine text')).toHaveCount(0);
});
