import { test, expect, type Page } from '@playwright/test';
import { corpus, mockApi, type Answer, type Call } from './mock-api';

const event = (name: string, data: object) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;

/** The jobs the server knows, by "corpus/kind"; streams replay the same state. */
async function serve(page: Page, jobs: Record<string, string>, answer: (call: Call) => Answer = () => undefined) {
	const streams: string[] = [];
	const calls = await mockApi(page, (call) => {
		const [, id, discover] = call.path.match(/^\/corpus\/([^/]+)\/(discover\/)?job$/) ?? [];
		if (id) {
			const status = jobs[`${id}/${discover ? 'discover' : 'process'}`];
			return status ? { json: { id: 'j', status } } : { status: 404, json: { detail: 'No job' } };
		}
		return answer(call);
	});
	await page.route(/\/stream$/, async (route) => {
		const [, id, discover] = new URL(route.request().url()).pathname.match(/corpus\/([^/]+)\/(discover\/)?stream/)!;
		const key = `${id}/${discover ? 'discover' : 'process'}`;
		streams.push(key);
		const status = jobs[key];
		const body = event('status', { status, stage: discover ? 'folio_mapping' : 'distiller', progress: 40 })
			+ (status === 'processing' ? 'retry: 60000\n\n' : event('complete', { status, total_units: 7, total_tasks: 2, error: null }));
		await route.fulfill({ contentType: 'text/event-stream', body });
	});
	return { calls, streams };
}
const discover = (page: Page) => page.getByRole('button', { name: 'Discover Tasks' });

test('a job started earlier is shown after a reload', async ({ page }, testInfo) => {
	const { streams } = await serve(page, { 'alpha/process': 'processing' });
	await page.goto('/upload');
	await expect(page.getByRole('button', { name: 'Processing...' })).toBeDisabled();
	await expect(page.getByRole('progressbar')).toBeVisible();
	await page.screenshot({ path: testInfo.outputPath('running.png') });
	await page.getByRole('option', { name: /Corpus beta/ }).last().click();
	await expect(page.getByRole('button', { name: 'Process Corpus' })).toBeEnabled();
	await page.getByRole('option', { name: /Corpus alpha/ }).last().click();
	await expect(page.getByRole('button', { name: 'Processing...' })).toBeDisabled();
	expect(new Set(streams)).toEqual(new Set(['alpha/process']));
});

test('a paused job asks for its key after a reload', async ({ page }) => {
	await serve(page, { 'alpha/process': 'needs_credentials' });
	await page.goto('/upload');
	await expect(page.getByText(/paused/i).first()).toBeVisible();
});

test('a processed corpus offers task discovery, and more files', async ({ page }, testInfo) => {
	await serve(page, { 'alpha/process': 'completed' }, (call) =>
		call.path === '/corpora' ? { json: [corpus('alpha'), corpus('beta', { processing_status: 'not_processed' })] } : undefined);
	await page.goto('/upload');
	await expect(discover(page)).toBeEnabled();
	await expect(page.getByRole('button', { name: 'Process Corpus' })).toBeEnabled();
	await page.screenshot({ path: testInfo.outputPath('processed.png') });
	await page.waitForTimeout(1800);
	expect(new URL(page.url()).pathname).toBe('/upload'); // an old success does not leave the page
	await page.getByRole('option', { name: /Corpus beta/ }).last().click();
	await expect(discover(page)).toHaveCount(0);
});

test('a running discovery is shown after a reload', async ({ page }, testInfo) => {
	await serve(page, { 'alpha/process': 'completed', 'alpha/discover': 'processing' });
	await page.goto('/upload');
	await expect(page.getByRole('button', { name: 'Discovering...' })).toBeDisabled();
	await expect(page.getByRole('button', { name: 'Process Corpus' })).toBeDisabled();
	await page.screenshot({ path: testInfo.outputPath('discovering.png') });
});

test('the corpus list counts new files at once', async ({ page }, testInfo) => {
	let count = 1;
	await serve(page, {}, (call) => {
		if (call.path === '/corpora') return { json: [corpus('alpha', { file_count: count, processing_status: 'not_processed' })] };
		if (call.path.endsWith('/upload')) { count = 2; return { json: { uploaded: [], count: 1 } }; }
		return undefined;
	});
	await page.goto('/upload');
	const row = page.getByRole('listbox', { name: 'Corpus list' }).getByRole('option');
	await expect(row).toContainText('1 file');
	await page.locator('input[type=file]').first().setInputFiles(testInfo.file.replace(/[^/]+$/, 'fixtures/matter/notes.md'));
	await expect(row).toContainText('2 files');
});
