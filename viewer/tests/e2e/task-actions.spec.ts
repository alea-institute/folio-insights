import { expect, test, type Page } from '@playwright/test';
import { mockApi, task, taskDetail, writes, type Answer, type Call } from './mock-api';

const tree = [
	task('T1', { children: [task('T1a', { parent_id: 'T1', depth: 1 })] }),
	task('T2'), task('S', { is_task: false }),
];

async function open(page: Page, answer: (call: Call) => Answer = () => undefined) {
	const calls = await mockApi(page, (call) => answer(call) ??
		(call.path.endsWith('/tasks/tree') ? { json: tree }
			: call.path.endsWith('/hierarchy-edit') ? { json: { status: 'ok', undo_id: 7 } } : undefined));
	await page.goto('/tasks');
	await expect(page.getByText('Text of T1-1', { exact: true })).toBeVisible();
	return calls;
}

const heading = (page: Page) => page.locator('.task-label');
const sent = (calls: Call[]) => calls.filter((c) => c.method === 'POST').map((c) => c.body);
const actions = (page: Page) => page.getByRole('toolbar', { name: 'Task actions' });

for (const [name, status] of [['Approve', 'approved'], ['Reject', 'rejected']]) {
	test(`the ${name} button decides the shown task`, async ({ page }) => {
		const calls = await open(page);
		await actions(page).getByRole('button', { name }).click();
		await expect.poll(() => writes(calls)).toEqual(['POST /corpus/alpha/tasks/T1/review']);
		expect(sent(calls)[0]).toMatchObject({ status });
	});
}

for (const { kind, key, title, choose, says } of [
	{ kind: 'merge', key: 'g', title: 'Merge "Task T1"', choose: 'Task T2', says: '"Task T1" merged into "Task T2"' },
	{ kind: 'move', key: 'm', title: 'Move "Task T1"', choose: 'Task T2', says: '"Task T1" moved under "Task T2"' },
]) {
	test(`${key} opens the ${kind} dialog, and the keyboard finishes it`, async ({ page }) => {
		const calls = await open(page);
		await page.keyboard.press(key);
		const dialog = page.getByRole('dialog', { name: title });
		await expect(dialog.getByRole('combobox')).toBeFocused();
		await page.keyboard.type(choose);
		await page.keyboard.press('Tab');
		await page.keyboard.press('Tab');
		await page.keyboard.press('Enter');
		await expect(dialog).toHaveCount(0);
		expect(sent(calls)).toEqual([{ edit_type: kind, source_task_id: 'T1', target_task_id: 'T2' }]);
		await expect(page.getByRole('group', { name: 'Last decision' })).toContainText(says);
		await expect(heading(page)).toHaveText(kind === 'merge' ? 'Task T2' : 'Task T1');
	});

	test(`the ${kind} button opens the dialog, and Escape changes nothing`, async ({ page }) => {
		const calls = await open(page);
		const button = actions(page).getByRole('button', { name: kind === 'merge' ? 'Merge' : 'Move' });
		await button.click();
		await expect(page.getByRole('dialog', { name: title })).toBeVisible();
		await page.keyboard.press('Escape');
		await expect(page.getByRole('dialog')).toHaveCount(0);
		await expect(button).toBeFocused();
		expect(writes(calls)).toEqual([]);
	});
}

test('only places the server accepts are offered', async ({ page }) => {
	await open(page);
	const offered = page.getByRole('dialog').getByRole('option');
	const close = async () => {
		await page.keyboard.press('Escape');
		await expect(page.getByRole('dialog')).toHaveCount(0);
	};
	await page.keyboard.press('m');
	await expect(offered).toHaveText(['Choose task', 'Task T2']); // not itself nor its subtask
	await close();
	await page.keyboard.press('g');
	await expect(offered).toHaveText(['Choose task', 'Task T1 › Task T1a', 'Task T2']);
	await close();
	await page.keyboard.press('j');
	await expect(heading(page)).toHaveText('Task T1a');
	await page.keyboard.press('m');
	await expect(offered).toHaveText(['Choose task', 'Task T2']); // it already is under T1
});

test('a refused merge says why and keeps the task', async ({ page }) => {
	await open(page, ({ path }) => path.endsWith('/hierarchy-edit')
		? { status: 404, json: { detail: "Task 'T2' not found" } } : undefined);
	await page.keyboard.press('g');
	await page.getByRole('combobox', { name: 'Merge into' }).selectOption('T2');
	await page.getByRole('button', { name: 'Merge Task' }).click();
	await expect(page.getByRole('alert')).toContainText("Task not merged. Task 'T2' not found.");
	await expect(heading(page)).toHaveText('Task T1');
	await expect(page.getByRole('group', { name: 'Last decision' })).toHaveCount(0);
});

for (const way of ['the E key', 'the Edit button']) {
	test(`${way} edits the task's name`, async ({ page }) => {
		const names: Record<string, string> = {};
		const calls = await open(page, ({ method, path, body }) => {
			if (method === 'POST') names.T1 = body.edited_label;
			return path.endsWith('/tasks/T1') || path.endsWith('/tasks/T1/review')
				? { json: taskDetail('T1', { label: names.T1 ?? 'Task T1' }) } : undefined;
		});
		if (way === 'the E key') await page.keyboard.press('e');
		else await actions(page).getByRole('button', { name: 'Edit' }).click();
		const name = page.getByRole('textbox', { name: 'Task name' });
		await expect(name).toBeFocused();
		await expect(name).toHaveValue('Task T1');
		await page.keyboard.type('Gather facts');
		await page.keyboard.press('Enter');
		await expect(heading(page)).toHaveText('Gather facts');
		await expect(name).toHaveCount(0);
		expect(sent(calls)).toEqual([{ status: 'edited', edited_label: 'Gather facts' }]);
	});
}

test('Escape and an empty name change nothing', async ({ page }) => {
	const calls = await open(page);
	await page.keyboard.press('e');
	const name = page.getByRole('textbox', { name: 'Task name' });
	await name.fill('  ');
	await expect(page.getByRole('button', { name: 'Save Edit' })).toBeDisabled();
	await name.press('Enter');
	await name.press('Escape');
	await expect(name).toHaveCount(0);
	expect(writes(calls)).toEqual([]);
});

test('a phone user can press every decision', async ({ page }) => {
	test.skip(page.viewportSize()!.width > 700, 'phone only');
	await open(page);
	const buttons = await actions(page).getByRole('button').all();
	expect(buttons).toHaveLength(5);
	for (const button of buttons) {
		expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44);
		await button.click({ trial: true });
	}
});
