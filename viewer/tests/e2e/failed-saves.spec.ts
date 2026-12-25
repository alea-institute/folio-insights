import { test, expect, type Page } from '@playwright/test';
import { mockApi, unit, type Answer, type Call } from './mock-api';

const TOKEN = 'Set a valid operator token in Settings (gear icon), then try again.';
/** Refuse every change; answer reads as usual. */
const refuse = (status: number, detail = '') => ({ method }: Call): Answer =>
	method === 'GET' ? undefined : { status, json: { detail } };
const alert = (page: Page, text: string) => page.getByRole('alert').filter({ hasText: text });

async function open(page: Page, path: string, ready: string, answer: (call: Call) => Answer) {
	const calls = await mockApi(page, answer);
	await page.goto(path);
	await expect(page.getByText(ready, { exact: true })).toBeAttached();
	return calls;
}

test('a decision the server refuses is undone and explained', async ({ page }, testInfo) => {
	const calls = await open(page, '/review', 'Text of A-1', refuse(401, 'Operator authentication required.'));
	const reads = () => calls.filter((c) => c.path === '/units').length;
	const before = reads();
	await page.keyboard.press('a');
	await expect(alert(page, `Decision not saved. ${TOKEN}`)).toBeVisible();
	await expect(page.getByRole('status')).toHaveText('');
	await expect(page.locator('.unit-card').first()).not.toHaveAttribute('style', /highlight-confirmed/);
	// It used to reload, without the concept, every unit of the corpus.
	expect(reads()).toBe(before);
	await page.screenshot({ path: testInfo.outputPath('refused.png') });

	await page.getByRole('button', { name: 'Dismiss message' }).click();
	await expect(page.getByText('Decision not saved.')).toHaveCount(0);
});

test('an edit the server refuses stays in the editor', async ({ page }) => {
	await open(page, '/review', 'Text of A-1', refuse(500));
	await page.keyboard.press('e');
	const editor = page.getByRole('textbox', { name: 'Edit knowledge unit text' });
	await editor.fill('My edit');
	await page.keyboard.press('Control+Enter');
	await expect(alert(page, 'Edit not saved. Server error (500). Try again.')).toBeVisible();
	await expect(editor).toHaveValue('My edit');
});

test('a message goes away once a save works', async ({ page }) => {
	let up = false;
	await open(page, '/review', 'Text of A-1', ({ method, path }) =>
		method === 'GET' || up ? (path.endsWith('/review') ? { json: unit('A-1', { review_status: 'approved' }) } : undefined) : { status: 0 });
	await page.keyboard.press('a');
	await expect(alert(page, 'Could not reach the server. Check your connection, then try again.')).toBeVisible();
	up = true;
	await page.keyboard.press('a');
	await expect(page.getByRole('status')).toHaveText('Unit approved');
	await expect(page.getByText('Decision not saved.')).toHaveCount(0);
});

for (const { path, ready, what } of [
	{ path: '/review', ready: 'Text of A-1', what: 'Units not approved.' },
	{ path: '/tasks', ready: 'Text of T1-1', what: 'Tasks not approved.' },
]) {
	test(`${path}: a refused Approve All is explained`, async ({ page }) => {
		await open(page, path, ready, refuse(401));
		await page.keyboard.press('Shift+A');
		await expect(alert(page, `${what} ${TOKEN}`)).toBeVisible();
	});
}

test('a refused task decision or new task is explained', async ({ page }) => {
	await open(page, '/tasks', 'Text of T1-1', refuse(409, 'Another run is writing'));
	await page.keyboard.press('r');
	await expect(alert(page, 'Decision not saved. Another run is writing.')).toBeVisible();

	await page.getByRole('button', { name: 'Create new task' }).click();
	const dialog = page.getByRole('alertdialog', { name: 'New Task' });
	await dialog.getByLabel('Task Name').fill('Depositions');
	await dialog.getByRole('button', { name: 'Create Task' }).click();
	await expect(dialog.getByRole('alert')).toHaveText('Task not created. Another run is writing.');
	await expect(dialog.getByLabel('Task Name')).toHaveValue('Depositions');
});

test('the task totals follow a decision', async ({ page }) => {
	const calls = await open(page, '/tasks', 'Text of T1-1', () => undefined);
	const totals = () => calls.filter((c) => c.path.endsWith('/discovery/stats')).length;
	await page.waitForTimeout(300);
	const before = totals();
	await page.keyboard.press('a');
	await expect.poll(totals).toBeGreaterThan(before);
});

for (const [status, reason] of [
	[409, "Corpus 'Corpus alpha' is in use by job 7."],
	[0, 'Could not reach the server. Check your connection, then try again.'],
] as const) {
	test(`a corpus delete that fails (${status || 'offline'}) keeps its dialog and says why`, async ({ page }, testInfo) => {
		await open(page, '/upload', 'alpha.md', refuse(status, "Corpus 'Corpus alpha' is in use by job 7"));
		await page.getByRole('button', { name: 'Delete Corpus alpha' }).click();
		const dialog = page.getByRole('alertdialog', { name: 'Delete Corpus' });
		await dialog.getByRole('button', { name: 'Delete Corpus' }).click();
		await expect(dialog.getByRole('alert')).toHaveText(`Corpus not deleted. ${reason}`);
		await page.screenshot({ path: testInfo.outputPath('delete.png') });
		await dialog.getByRole('button', { name: 'Keep Corpus' }).click();
		await expect(dialog).toHaveCount(0);
	});
}

test('a refused upload is explained', async ({ page }, testInfo) => {
	await open(page, '/upload', 'alpha.md', refuse(400, "File type '.exe' not supported"));
	await page.locator('input[type=file]').first().setInputFiles(testInfo.file.replace(/[^/]+$/, 'fixtures/matter/notes.md'));
	await expect(alert(page, "Files not uploaded. File type '.exe' not supported.")).toBeVisible();
});
