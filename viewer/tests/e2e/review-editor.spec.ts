import { test, expect, type Page } from '@playwright/test';
import { mockApi, unit, writes } from './mock-api';

const editor = (page: Page) => page.getByRole('textbox', { name: 'Edit knowledge unit text' });
const card = (page: Page, id: string) => page.getByRole('listitem').filter({ hasText: `Text of ${id}` });
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true });

async function open(page: Page) {
	const calls = await mockApi(page);
	await page.goto('/review');
	await expect(card(page, 'A-1')).toHaveClass(/selected/);
	return calls;
}

test('the Edit button opens the editor, ready to type', async ({ page }) => {
	await open(page);
	await button(page, 'Edit').click();
	await expect(editor(page)).toBeFocused();
	await expect(editor(page)).toHaveValue('Text of A-1');
});

test('a click or Enter inside the editor keeps the edit', async ({ page }) => {
	const calls = await open(page);
	await page.keyboard.press('e');
	await editor(page).fill('First line');
	await editor(page).click();
	await page.keyboard.press('ControlOrMeta+End');
	await page.keyboard.press('Enter');
	await page.keyboard.type('Second line');
	await expect(editor(page)).toHaveValue('First line\nSecond line');
	expect(writes(calls)).toEqual([]);

	await button(page, 'Save Edit').click();
	await expect(editor(page)).toHaveCount(0);
	expect(calls.find((c) => c.method === 'POST')!.body.edited_text).toBe('First line\nSecond line');
});

test('an unsaved edit waits while the reviewer looks at another unit', async ({ page }, testInfo) => {
	await open(page);
	await page.keyboard.press('e');
	await editor(page).fill('My edit');
	await card(page, 'A-2').click();
	await expect(editor(page)).toHaveCount(0);
	await expect(card(page, 'A-1')).toContainText('Unsaved edit');
	await page.screenshot({ path: testInfo.outputPath('unsaved.png') });

	await card(page, 'A-1').click();
	await button(page, 'Edit').click();
	await expect(editor(page)).toHaveValue('My edit');

	await button(page, 'Discard Edit').click();
	await expect(page.getByText('Unsaved edit')).toHaveCount(0);
	await button(page, 'Edit').click();
	await expect(editor(page)).toHaveValue('Text of A-1');
});

test('the Skip button moves to the next unit', async ({ page }) => {
	const calls = await open(page);
	await button(page, 'Skip').click();
	await expect(card(page, 'A-2')).toHaveClass(/selected/);
	expect(writes(calls)).toEqual([]);
});

test('an edit that could not be saved stays in the editor', async ({ page }) => {
	let fail = true;
	const calls = await mockApi(page, ({ method }) => method === 'POST' && fail ? { status: 500, json: {} } : undefined);
	await page.goto('/review');
	await card(page, 'A-2').click();
	await button(page, 'Edit').click();
	await editor(page).fill('My edit');
	await button(page, 'Save Edit').click();
	await expect(page.getByText('Unit not saved. Try again.')).toBeAttached();
	await expect(editor(page)).toHaveValue('My edit');
	await expect(page.locator('.unit-text')).toHaveText(['Text of A-1', 'Text of A-2']);

	fail = false;
	await button(page, 'Save Edit').click();
	await expect(editor(page)).toHaveCount(0);
	await expect(page.getByText('Unsaved edit')).toHaveCount(0);
	expect(writes(calls)).toHaveLength(2);
});

test('a slow save does not close the editor of the next unit', async ({ page }) => {
	const calls = await mockApi(page, ({ method, path }) => method === 'POST' && path.includes('A-1')
		? { json: unit('A-1', { review_status: 'edited', edited_text: 'First' }), delay: 600 } : undefined);
	await page.goto('/review');
	await button(page, 'Edit').click();
	await editor(page).fill('First');
	await button(page, 'Save Edit').click();
	await expect.poll(() => writes(calls).length).toBe(1);
	await card(page, 'A-2').click();
	await button(page, 'Edit').click();
	await editor(page).fill('Second');
	await expect(page.locator('.unit-text').first()).toHaveText('First');
	await expect(page.getByText('Unsaved edit')).toHaveCount(1);
	await expect(editor(page)).toHaveValue('Second');
});
