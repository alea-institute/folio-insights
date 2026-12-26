import { expect, test } from '@playwright/test';
import { mockApi } from './mock-api';

test('choosing the same file again uploads it again', async ({ page, context }, testInfo) => {
	const uploads: string[] = [];
	await mockApi(page, ({ method, path }) =>
		method === 'POST' && path.endsWith('/upload') ? { status: 500, json: { detail: 'x' } } : undefined);
	page.on('request', (r) => { if (r.method() === 'POST') uploads.push(r.postData() ?? ''); });
	await page.goto('/upload');
	await page.waitForLoadState('networkidle');

	// As the file dialog does it. Playwright's setInputFiles reports a change every time.
	const cdp = await context.newCDPSession(page);
	const files = [testInfo.file.replace(/[^/]+$/, 'fixtures/matter/notes.md')];
	for (const time of [1, 2, 3]) {
		const { root } = await cdp.send('DOM.getDocument');
		const { nodeId } = await cdp.send('DOM.querySelector', { nodeId: root.nodeId, selector: 'input[accept]' });
		await cdp.send('DOM.setFileInputFiles', { nodeId, files });
		await expect.poll(() => uploads.length).toBe(time);
		await expect(page.getByRole('alert')).toContainText('Files not uploaded.');
	}
	expect(uploads.every((body) => body.includes('notes.md'))).toBe(true);
});
