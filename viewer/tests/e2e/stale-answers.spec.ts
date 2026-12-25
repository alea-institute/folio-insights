import { test, expect, type Page } from '@playwright/test';
import { concept, mockApi, task, taskDetail, unit, writes, type Answer, type Call } from './mock-api';

const SLOW = 800;
/** Long enough for the slow answer to arrive after everything else. */
const allAnswered = (page: Page) => page.waitForTimeout(SLOW + 500);
const pick = (page: Page, corpus: string) => page.getByLabel('Corpus selector').selectOption(corpus);

test('a slow answer for the first concept does not replace the second one', async ({ page }) => {
	await mockApi(page, ({ path, query }) => path === '/units' && query.get('concept_iri') === 'A'
		? { json: [unit('A-1')], delay: SLOW } : undefined);
	await page.goto('/review');
	await page.getByText('Concept B').click();
	await allAnswered(page);
	await expect(page.getByRole('heading', { name: 'Concept B' })).toBeAttached();
	await expect(page.locator('.unit-text')).toHaveText(['Text of B-1', 'Text of B-2']);
});

test('a slow source for the first unit does not show beside the second', async ({ page }) => {
	await mockApi(page, ({ path, query }) => path === '/source' && query.get('file') === 'A-1.md'
		? { json: { found: true, file_path: 'A-1.md', section_breadcrumb: '', text: 'Source of A-1.md' }, delay: SLOW }
		: undefined);
	await page.goto('/review');
	await page.getByRole('listitem').filter({ hasText: 'Text of A-2' }).click();
	await allAnswered(page);
	await expect(page.locator('.source-text')).toHaveText('Source of A-2.md');
});

test('Review shows only the selected corpus', async ({ page }) => {
	await mockApi(page, ({ path, query }) => path === '/tree' ? { json: [concept(`${query.get('corpus')}-only`)] } : undefined);
	await page.goto('/review');
	await expect(page.getByRole('heading', { name: 'Concept alpha-only' })).toBeAttached();
	await pick(page, 'beta');
	await expect(page.getByRole('heading', { name: 'Concept beta-only' })).toBeAttached();
	await expect(page.locator('.unit-text')).toHaveText(['Text of beta-only-1', 'Text of beta-only-2']);
});

test('Review shows nothing of the old corpus when the new one cannot load', async ({ page }) => {
	await mockApi(page, ({ query }) => query.get('corpus') === 'beta' ? { status: 500, json: {} } : undefined);
	await page.goto('/review');
	await expect(page.locator('.source-text')).toBeAttached();
	await pick(page, 'beta');
	await expect(page.getByText('No extraction data')).toBeAttached();
	for (const old of ['.tree-node', '.source-text', '.unit-card', '.review-progress']) {
		await expect(page.locator(old)).toHaveCount(0);
	}
});

test('a slow answer for the first task does not show under the second', async ({ page }) => {
	const calls = await mockApi(page, ({ method, path }) => method === 'GET' && path.endsWith('/tasks/T1')
		? { json: taskDetail('T1'), delay: SLOW } : undefined);
	await page.goto('/tasks');
	await page.getByRole('treeitem').filter({ hasText: 'Task T2' }).click();
	await allAnswered(page);
	await expect(page.getByRole('heading', { name: 'Task T2', exact: true })).toBeAttached();
	await page.keyboard.press('r');
	await expect.poll(() => writes(calls)).toEqual(['POST /corpus/alpha/tasks/T2/review']);
});

test('Tasks opens a task of the newly selected corpus', async ({ page }) => {
	const answer = ({ path }: Call): Answer => {
		if (path === '/corpus/beta/tasks/tree') return { json: [task('B1')] };
		if (path.startsWith('/corpus/beta/tasks/T')) return { status: 404, json: {} };
	};
	await mockApi(page, answer);
	await page.goto('/tasks');
	await expect(page.getByRole('heading', { name: 'Task T1', exact: true })).toBeAttached();
	await pick(page, 'beta');
	await expect(page.getByRole('heading', { name: 'Task B1', exact: true })).toBeAttached();
});

test('Upload lists only the selected corpus\'s files', async ({ page }) => {
	await mockApi(page, ({ path }) => path === '/corpora/alpha/files'
		? { json: [{ filename: 'alpha.md', size_bytes: 1, format: 'md' }], delay: SLOW } : undefined);
	await page.goto('/upload');
	await pick(page, 'beta');
	await allAnswered(page);
	await expect(page.getByText('beta.md')).toBeAttached();
	await expect(page.getByText('alpha.md')).toHaveCount(0);
});
