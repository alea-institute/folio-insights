// @ts-ignore -- the viewer installs no Node types
import { createServer } from 'node:http';
import { expect, test } from '@playwright/test';
import { corpus, mockApi } from './mock-api';

for (const [kind, corpusStatus] of [['process', 'processing'], ['discover', 'completed']]) {
	test(`the ${kind} stream recovers from a dropped connection without repeating its log`, async ({ page }) => {
		// A real stream: a mocked answer cannot stay open.
		let connections = 0;
		const server = createServer((_request: any, response: any) => {
			connections += 1;
			response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Access-Control-Allow-Origin': '*' });
			const entry = { timestamp: '2026-01-01T00:00:00+00:00', stage: 'ingestion', message: 'Read the first file' };
			response.write(`retry: 1500\nevent: status\ndata: {"stage":"ingestion","progress":10}\n\n`);
			response.write(`event: activity\ndata: ${JSON.stringify(entry)}\n\n`);
			if (connections === 1) setTimeout(() => response.end(), 1000);
		});
		await new Promise<void>((done) => server.listen(0, '127.0.0.1', done));
		const { port } = server.address();
		try {
			const job = kind === 'process' ? '/corpus/alpha/job' : '/corpus/alpha/discover/job';
			await mockApi(page, ({ path }) => {
				if (path === '/corpora') return { json: [corpus('alpha', { processing_status: corpusStatus })] };
				if (path === job) return { json: { id: 'j', status: 'processing' } };
				if (path.endsWith('/job')) return { status: 404, json: { detail: 'No job' } };
			});
			await page.route(`http://127.0.0.1:${port}/`, (route) => route.continue());
			await page.addInitScript((url) => {
				const Native = window.EventSource;
				window.EventSource = class extends Native { constructor() { super(url); } } as typeof EventSource;
			}, `http://127.0.0.1:${port}/`);
			await page.goto('/upload');
			const lost = page.getByText('Connection lost. Reconnecting...');
			if (kind === 'process') await expect(lost).toBeVisible();
			await expect.poll(() => connections).toBe(2);
			await expect(lost).toHaveCount(0);
			const activity = page.getByRole('button', { name: /activity/i });
			if ((await activity.getAttribute('aria-expanded')) === 'false') await activity.click();
			await expect(page.getByText('Read the first file')).toHaveCount(1);
			await page.waitForTimeout(300);
			await expect(page.getByText('Read the first file')).toHaveCount(1);
		} finally {
			server.closeAllConnections();
			server.close();
		}
	});
}
