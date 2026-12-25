import { expect, test, type Page } from '@playwright/test';
import { mockApi, task, taskDetail, unit, writes, type Call } from './mock-api';

/** Units and tasks that remember their status, and undo that puts back the one before. */
async function open(page: Page, path: '/review' | '/tasks', undo: object = {}) {
	const status: Record<string, string> = {};
	const log: [string, string][] = [];
	const decide = (id: string, to: string) => {
		log.push([id, status[id] ?? 'unreviewed']);
		status[id] = to;
		return { review_status: to, undo_id: log.length };
	};
	const shown = (id: string) => ({ review_status: status[id] ?? 'unreviewed' });
	const calls = await mockApi(page, (call: Call) => {
		const { method, path: p, body } = call;
		const [, back] = p.match(/^\/corpus\/alpha\/undo\/(\d+)$/) ?? [];
		if (back) {
			if (Object.keys(undo).length) return undo;
			const [id, before] = log[Number(back) - 1];
			status[id] = before;
			return { json: { undone: Number(back) } };
		}
		const [, id] = p.match(/(?:units|tasks)\/([^/]+)\/review$/) ?? [];
		if (id) {
			const made = id.startsWith('T') ? taskDetail(id, decide(id, body.status))
				: unit(id, { ...decide(id, body.status), edited_text: body.edited_text ?? null });
			return { json: made, delay: id === 'A-2' ? 300 : 0 };
		}
		if (p === '/units') return { json: ['A-1', 'A-2'].map((u) => unit(u, shown(u))) };
		if (p.endsWith('/tasks/tree')) return { json: ['T1', 'T2'].map((t) => task(t, shown(t))) };
		if (method === 'GET' && /tasks\/T\d$/.test(p)) return { json: taskDetail(p.slice(-2), shown(p.slice(-2))) };
		return undefined;
	});
	await page.goto(path);
	await expect(page.getByText(path === '/review' ? 'Text of A-1' : 'Text of T1-1', { exact: true })).toBeVisible();
	return calls;
}

const bar = (page: Page) => page.getByRole('group', { name: 'Last decision' });
const card = (page: Page, text: string) => page.getByRole('listitem').filter({ hasText: text });

for (const [name, undo] of [
	['Z', (page: Page) => page.keyboard.press('z')],
	['Ctrl+Z', (page: Page) => page.keyboard.press('Control+z')],
	['the Undo button', (page: Page) => page.getByRole('button', { name: 'Undo' }).click()],
] as const) {
	test(`${name} takes back the last unit decision, then the one before`, async ({ page }) => {
		const calls = await open(page, '/review');
		await page.keyboard.press('a');
		await expect(bar(page)).toContainText('Unit approved');
		await page.keyboard.press('r');
		await expect(bar(page)).toContainText('Unit rejected');
		await undo(page);
		await expect(bar(page)).toContainText('Unit approved');
		await expect(card(page, 'Text of A-1')).toHaveClass(/selected/);
		await undo(page);
		await expect(bar(page)).toHaveCount(0);
		await expect(page.getByText('Undone: Unit approved')).toBeAttached();
		expect(writes(calls).slice(-2)).toEqual(['POST /corpus/alpha/undo/2', 'POST /corpus/alpha/undo/1']);
	});
}

test('Z right after a decision waits for it and takes back that one', async ({ page }) => {
	const calls = await open(page, '/review');
	await page.keyboard.press('a');
	await expect(bar(page)).toBeVisible();
	await page.keyboard.press('j');
	await page.keyboard.press('r'); // its answer takes a while
	await page.keyboard.press('z');
	await expect.poll(() => writes(calls).at(-1)).toBe('POST /corpus/alpha/undo/2');
	await expect(card(page, 'Text of A-2')).toHaveClass(/selected/);
	await expect(bar(page)).toContainText('Unit approved');
});

test('a task decision can be undone, and the page shows the task as it was', async ({ page }) => {
	const calls = await open(page, '/tasks');
	await page.keyboard.press('r');
	await expect(bar(page)).toContainText('Task rejected');
	const loads = calls.filter((c) => c.path.endsWith('/tasks/tree')).length;
	await page.keyboard.press('z');
	await expect(bar(page)).toHaveCount(0);
	await expect.poll(() => calls.filter((c) => c.path.endsWith('/tasks/tree')).length).toBeGreaterThan(loads);
});

test('two quick presses take back two decisions', async ({ page }) => {
	const calls = await open(page, '/review');
	await page.keyboard.press('a');
	await expect(bar(page)).toContainText('Unit approved');
	await page.keyboard.press('r');
	await expect(bar(page)).toContainText('Unit rejected');
	await page.evaluate(() => {
		for (let i = 0; i < 2; i++) window.dispatchEvent(new KeyboardEvent('keydown', { key: 'z' }));
	});
	await expect(bar(page)).toHaveCount(0);
	expect(writes(calls).slice(-2)).toEqual(['POST /corpus/alpha/undo/2', 'POST /corpus/alpha/undo/1']);
});

test('Z in a text field is a letter', async ({ page }) => {
	const calls = await open(page, '/review');
	await page.keyboard.press('a');
	await expect(bar(page)).toBeVisible();
	await page.keyboard.press('e');
	const editor = page.getByRole('textbox', { name: 'Edit knowledge unit text' });
	await editor.fill('');
	await editor.press('z');
	await expect(editor).toHaveValue('z');
	expect(writes(calls)).toHaveLength(1);
});

for (const { status, says, left } of [
	{ status: 409, says: 'Not undone: Unit approved. Something changed since, so nothing was undone.', left: 0 },
	{ status: 0, says: 'Not undone: Unit approved. Could not reach the server.', left: 1 },
]) {
	test(`an undo answered with ${status} says why`, async ({ page }) => {
		await open(page, '/review', { status, json: { detail: 'Something changed since, so nothing was undone' } });
		await page.keyboard.press('a');
		await expect(bar(page)).toBeVisible();
		await page.keyboard.press('z');
		await expect(page.getByRole('alert')).toContainText(says);
		await expect(bar(page)).toHaveCount(left);
	});
}
