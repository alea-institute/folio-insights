import { test, expect } from '@playwright/test';
import { mockApi } from './mock-api';

const fixture = (spec: string, name: string) => spec.replace(/[^/]+$/, `fixtures/${name}`);

test('a selection with an unsupported file sends the others', async ({ page }, testInfo) => {
	const calls = await mockApi(page);
	await page.goto('/upload');
	const files = ['notes.md', 'photo.jpg'].map((name) => fixture(testInfo.file, `matter/${name}`));
	await page.locator('input[multiple]:not([webkitdirectory])').setInputFiles(files);
	await expect(page.getByRole('alert')).toContainText('1 file skipped: photo.jpg.');
	expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1);
	await page.screenshot({ path: testInfo.outputPath('skipped.png') });
});

test.describe('folder picker', () => {
test.beforeEach(({}, testInfo) => test.skip(testInfo.project.name === 'mobile', 'phone browsers have no folder picker'));

test('a folder upload keeps every source and skips the rest', async ({ page }, testInfo) => {
	const sent: string[] = [];
	await mockApi(page);
	await page.route('**/upload', async (route) => {
		if (route.request().method() !== 'POST') return route.fallback();
		sent.push(...[...route.request().postData()!.matchAll(/filename="([^"]+)"/g)].map((m) => m[1]));
		await route.fulfill({ json: { uploaded: [], count: sent.length } });
	});
	await page.goto('/upload');
	await page.locator('input[webkitdirectory]').setInputFiles(fixture(testInfo.file, 'matter'));
	await expect(page.getByRole('alert')).toContainText('1 file skipped: photo.jpg.');
	expect(sent.sort()).toEqual(['jones - exhibit.md', 'notes.md', 'smith - exhibit.md']);
	await page.screenshot({ path: testInfo.outputPath('folder.png') });
});

test('a folder without a usable source sends nothing', async ({ page }, testInfo) => {
	const calls = await mockApi(page);
	await page.goto('/upload');
	await page.locator('input[webkitdirectory]').setInputFiles(fixture(testInfo.file, 'pictures'));
	await expect(page.getByRole('alert')).toContainText('No files uploaded. 1 file skipped: photo.jpg.');
	expect(calls.filter((c) => c.method === 'POST')).toEqual([]);
});
});

test('a ZIP says which of its files were skipped', async ({ page }, testInfo) => {
	await mockApi(page, ({ method, path }) => method === 'POST' && path.endsWith('/upload')
		? { json: { uploaded: [{ filename: 'notes.md', size: 1 }], count: 1, skipped: ['inner.zip', 'scan.tif'] } } : undefined);
	await page.goto('/upload');
	const files = ['notes.md', 'photo.jpg'].map((name) => fixture(testInfo.file, `matter/${name}`));
	await page.locator('input[multiple]:not([webkitdirectory])').setInputFiles(files);
	await expect(page.getByRole('alert')).toContainText('3 files skipped: photo.jpg, inner.zip, scan.tif.');
});
